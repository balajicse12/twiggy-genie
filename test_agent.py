"""Tests the agent's SAFETY GUARD with a scripted fake LLM (no API key needed)."""
import asyncio, os, subprocess, sys
os.environ["DATABASE_URL"] = "sqlite:///test_agent.db"
subprocess.run([sys.executable, "load_data.py"], check=True, capture_output=True)

import agent
import commerce as c

c.setup()


def scripted(*replies):
    """Fake LLM: each reply is ("say", text) or ("call", name, args)."""
    it = iter(replies)

    async def step(messages, tools):
        r = next(it)
        if r[0] == "say":
            yield ("text", r[1]); yield ("calls", [])
        else:
            yield ("calls", [{"id": "", "name": r[1], "args": __import__("json").dumps(r[2]), "extra": None}])
    return step


def collect(user, session, text, step):
    async def go():
        return [e async for e in agent.run_turn(user, session, text, step)]
    return asyncio.run(go())


def setup_user():
    token = c.create_user(f"a{os.urandom(3).hex()}@t.io", "pw", {"diet": "nonveg", "city": "Pune"})
    user = c.user_by_token(token)
    dish = c.q("""SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id
                  WHERE r.city='Pune' AND r.is_open LIMIT 1""")[0]["id"]
    return user, dish


def result_of(events, name):
    return [e for e in events if e["type"] == "tool_result" and e["name"] == name]


def test_place_order_is_blocked_in_the_same_turn_as_preview():
    user, dish = setup_user(); s = agent.Session()
    ev = collect(user, s, "order it", scripted(
        ("call", "add_to_cart", {"dish_id": dish}), ("call", "preview_order", {}),
        ("call", "place_order", {"confirmation_id": "CONF-x"}), ("say", "done")))
    assert result_of(ev, "place_order")[0]["ok"] is False
    assert "BLOCKED" in result_of(ev, "place_order")[0]["preview"]
    assert c.q("SELECT COUNT(*) n FROM orders WHERE user_id=:u", u=user["id"])[0]["n"] == 0


def test_order_goes_through_after_the_user_says_yes_in_a_later_turn():
    user, dish = setup_user(); s = agent.Session()
    collect(user, s, "order it", scripted(("call", "add_to_cart", {"dish_id": dish}),
                                          ("call", "preview_order", {}), ("say", "Shall I place it?")))
    cid = [m for m in s.messages if m["role"] == "tool"][-1]["content"]
    import json; cid = json.loads(cid)["confirmation_id"]
    ev = collect(user, s, "yes", scripted(("call", "place_order", {"confirmation_id": cid}), ("say", "Placed!")))
    assert result_of(ev, "place_order")[0]["ok"] is True


def test_changing_the_cart_makes_the_old_preview_stale():
    user, dish = setup_user(); s = agent.Session()
    collect(user, s, "order", scripted(("call", "add_to_cart", {"dish_id": dish}),
                                       ("call", "preview_order", {}), ("say", "ok?")))
    ev = collect(user, s, "make it two", scripted(("call", "add_to_cart", {"dish_id": dish}),
                                                  ("call", "place_order", {"confirmation_id": "CONF-old"}), ("say", "x")))
    assert "BLOCKED" in result_of(ev, "place_order")[0]["preview"]


def test_text_is_streamed_and_unknown_tools_are_refused():
    user, _ = setup_user(); s = agent.Session()
    ev = collect(user, s, "hi", scripted(("call", "delete_everything", {}), ("say", "Hello")))
    assert result_of(ev, "delete_everything")[0]["ok"] is False
    assert any(e["type"] == "text" and e["delta"] == "Hello" for e in ev) and ev[-1]["type"] == "done"

