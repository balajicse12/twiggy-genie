# Architecture

```
Browser (static/index.html)        Claude Desktop / Cursor / Inspector / test harness
        |  POST /api/chat (SSE)                 |  POST /mcp  (Streamable HTTP + bearer token)
        v                                       v
   agent.py (Genie loop + guard)         mcp_server.py (8 tools, auth wrapper)
        |   calls the same tools in-process     |
        +------------------+--------------------+
                           v
                     commerce.py   <- ALL business rules and safety checks live here
                           v
                   SQL database (SQLite locally, Postgres online)
```
`app.py` (FastAPI) also exposes the same functions as plain REST endpoints under `/api`.

## Why this shape

- **Rules in one place.** Every entry point (REST, MCP, Genie) ends up in `commerce.py`, so a
  guardrail cannot be bypassed by choosing a different door.
- **Why the confirmation id lives in code.** An LLM can be tricked or simply skip a step. The
  id is created by `preview_order`, stored with a hash of the cart, valid for 5 minutes and
  usable once. `place_order` checks all of that, so an order without a real preview is
  impossible no matter what the model says.
- **Ask versus act.** The prompt tells Genie to ask one question when a request is ambiguous
  and to act when it is clear. Waiting for the user's "yes" is enforced separately in
  `agent.guard_and_run`: `place_order` is refused unless `preview_order` happened in an earlier
  user turn, and any cart change invalidates the preview. Above Rs 2000 a second turn is needed.
- **Prompt injection.** `get_menu` and search never return restaurant descriptions. The system
  prompt also says tool output is data. The code removal is the real defence.
- **Order simulator.** Status is computed from time since the order was placed (ACCEPTED after
  15 s, PREPARING 45 s, OUT_FOR_DELIVERY 120 s, DELIVERED 240 s, divided by `SIM_SPEED`).
  No background worker, so it works on a sleeping free host.
- **ETA** = dish prep minutes + travel minutes. Travel = straight-line distance from the user's
  location (or the city centre if no address coordinates) at 20 km/h, i.e. 3 minutes per km.
- **Genie uses the MCP tool definitions in-process** (same functions and schemas) instead of
  making HTTP calls to itself.
- **LLM access** goes through an OpenAI-compatible client, so the provider and model are
  settings, not code.

## Data model

`restaurants`, `dishes` (loaded from the dataset by `load_data.py`), `users` (profile: diet,
allergens, city, budget; password stored as salted PBKDF2; one bearer token per user),
`cart_items`, `confirmations`, `orders` (items stored as JSON, total, ETA, created time).
Every cart row, confirmation and order has a `user_id`, and every query filters on it.

## Known limits (honest list)

- "Closed" uses the dataset's `is_open` flag. Opening hours (some run past midnight) are not
  evaluated.
- Bearer tokens are stored as plain text in the database (they are random, but hashing them
  would be better). No rate limiting. `/api/eval/token` is open because the contest requires it.
- Chat history is kept in server memory, so a restart or a sleep resets conversations
  (carts and orders are in the database and survive).
- The high-value and preview rules prove the user *had a turn* to answer; they cannot prove the
  user's words meant yes. That judgement is the model's.
- Straight-line distance, not road distance.
- Not built: preference memory, live order push (SSE), voice, Hinglish, group orders.

