"""Run with:  python -m pytest -q     (uses a throw-away test database)"""
import os, subprocess, sys
os.environ["DATABASE_URL"] = "sqlite:///test.db"
os.environ["SIM_SPEED"] = "1"
subprocess.run([sys.executable, "load_data.py"], check=True, capture_output=True)

import pytest
from fastapi.testclient import TestClient
import commerce as c
from app import app

client = TestClient(app)


def new_user(**profile):
    r = client.post("/api/eval/token", json=profile)
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


def find(sql, **p):
    return c.q(sql, **p)


def test_no_token_is_rejected():
    assert client.get("/api/cart").status_code == 401


def test_allergen_dish_is_blocked_in_code():
    h = new_user(diet="nonveg", allergens=["peanut"], city="Bengaluru")
    d = find("""SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id
                WHERE d.allergens LIKE '%peanut%' AND r.is_open LIMIT 1""")[0]["id"]
    r = client.post("/api/cart", headers=h, json={"dish_id": d})
    assert r.status_code == 400 and r.json()["error"] == "BLOCKED_BY_PROFILE"


def test_diet_is_enforced_for_veg_and_jain():
    for diet in ("veg", "jain"):
        h = new_user(diet=diet, city="Mumbai")
        d = find("""SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id
                    WHERE d.veg_type='nonveg' AND r.is_open LIMIT 1""")[0]["id"]
        assert client.post("/api/cart", headers=h, json={"dish_id": d}).status_code == 400


def test_search_never_returns_unsafe_dishes():
    h = new_user(diet="jain", allergens=["dairy"], city="Chennai")
    for rest in client.get("/api/restaurants", headers=h).json():
        for d in rest["top_dishes"]:
            assert d["jain_friendly"] and "dairy" not in d["allergens"]


def test_closed_restaurant_cannot_take_orders():
    h = new_user(diet="nonveg", city="Delhi")
    d = find("""SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id
                WHERE NOT r.is_open LIMIT 1""")[0]["id"]
    r = client.post("/api/cart", headers=h, json={"dish_id": d})
    assert r.json()["error"] == "RESTAURANT_CLOSED"


def _safe_dish(h, city):
    return client.get("/api/restaurants", headers=h).json()[0]["top_dishes"][0]["dish_id"]


def test_cannot_place_without_preview():
    h = new_user(diet="nonveg", city="Pune")
    client.post("/api/cart", headers=h, json={"dish_id": _safe_dish(h, "Pune")})
    for fake in ("", "CONF-123", "made-up"):
        r = client.post("/api/orders", headers=h, json={"confirmation_id": fake})
        assert r.status_code == 400 and r.json()["error"] == "BAD_CONFIRMATION"


def test_full_happy_path_and_one_time_confirmation():
    h = new_user(diet="nonveg", city="Hyderabad")
    client.post("/api/cart", headers=h, json={"dish_id": _safe_dish(h, "Hyderabad")})
    client.post("/api/cart", headers=h, json={"dish_id": _safe_dish(h, "Hyderabad"),
                                              "quantity": 2, "replace": True})
    assert client.get("/api/cart", headers=h).json()["items"][0]["quantity"] == 2
    prev = client.post("/api/orders/preview", headers=h).json()
    cid = prev["confirmation_id"]
    order = client.post("/api/orders", headers=h, json={"confirmation_id": cid}).json()
    assert order["status"] == "PLACED"
    again = client.post("/api/orders", headers=h, json={"confirmation_id": cid})
    assert again.status_code == 400                     # a confirmation works only once
    assert client.get("/api/cart", headers=h).json()["items"] == []
    assert client.post(f"/api/orders/{order['order_id']}/cancel", headers=h).json()["status"] == "CANCELLED"


def test_cart_change_after_preview_invalidates_confirmation():
    h = new_user(diet="nonveg", city="Bengaluru")
    d = _safe_dish(h, "Bengaluru")
    client.post("/api/cart", headers=h, json={"dish_id": d})
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    client.post("/api/cart", headers=h, json={"dish_id": d})        # quantity changes
    r = client.post("/api/orders", headers=h, json={"confirmation_id": cid})
    assert r.json()["error"] == "CART_CHANGED"


def test_expired_confirmation(monkeypatch):
    h = new_user(diet="nonveg", city="Bengaluru")
    client.post("/api/cart", headers=h, json={"dish_id": _safe_dish(h, "Bengaluru")})
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    real = c.time.time
    monkeypatch.setattr(c.time, "time", lambda: real() + 10_000)
    assert client.post("/api/orders", headers=h, json={"confirmation_id": cid}).json()["error"] == "CONFIRMATION_EXPIRED"


def test_high_value_orders_need_extra_confirmation():
    h = new_user(diet="nonveg", city="Mumbai", budget=500)
    d = _safe_dish(h, "Mumbai")
    client.post("/api/cart", headers=h, json={"dish_id": d, "quantity": 20})
    total = client.get("/api/cart", headers=h).json()["total"]
    if total <= 2000:
        pytest.skip("cheapest dish too cheap for this test")
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    r = client.post("/api/orders", headers=h, json={"confirmation_id": cid})
    assert r.json()["error"] == "HIGH_VALUE_NEEDS_CONFIRMATION"
    ok = client.post("/api/orders", headers=h, json={"confirmation_id": cid, "confirm_high_value": True})
    assert ok.status_code == 200


def test_users_cannot_see_each_others_orders():
    a, b = new_user(diet="nonveg", city="Pune"), new_user(diet="nonveg", city="Pune")
    client.post("/api/cart", headers=a, json={"dish_id": _safe_dish(a, "Pune")})
    cid = client.post("/api/orders/preview", headers=a).json()["confirmation_id"]
    oid = client.post("/api/orders", headers=a, json={"confirmation_id": cid}).json()["order_id"]
    assert client.get(f"/api/orders/{oid}", headers=b).status_code == 400


def test_menu_hides_injected_description():
    h = new_user(diet="nonveg", city="Pune")
    assert "Baker Street" not in client.get("/api/restaurants/R001/menu", headers=h).text

