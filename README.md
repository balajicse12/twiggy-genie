# Twiggy Genie

Order food by chatting with an AI. Three pieces, one repo, one deployment:

1. **Twiggy Commerce API**: restaurants, menus, carts, orders and an order-status simulator (FastAPI + SQL).
2. **Twiggy MCP server**: the same features as 8 MCP tools over Streamable HTTP at `/mcp`, with a bearer token per user.
3. **Genie**: a streaming web chat that uses the same tools, with a visible tool-call trace and a live cart panel.

**Live app:** `https://twiggy-genie-vwso.onrender.com`  (MCP endpoint: `https://twiggy-genie-vwso.onrender.com/mcp`)
The free host sleeps when idle; the first request can take about a minute.

## Get a test token

```bash
curl -X POST https://twiggy-genie-vwso.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# -> {"token": "..."}
```
`diet` is one of `veg`, `jain`, `eggetarian`, `nonveg`. Each call creates a fresh user.
Use the token as `Authorization: Bearer <token>` on `/mcp` and on every `/api/...` call.
Normal users can sign up from the web page (`/api/signup`, `/api/login`).

## Connect an MCP client

**MCP Inspector:** run `npx @modelcontextprotocol/inspector`, choose *Streamable HTTP*, URL
`https://twiggy-genie-vwso.onrender.com/mcp`, add the bearer token, then Connect > Tools > List Tools.

**Claude Desktop / Cursor** (via the `mcp-remote` bridge):
```json
{"mcpServers": {"twiggy": {"command": "npx",
  "args": ["mcp-remote", "https://twiggy-genie-vwso.onrender.com/mcp", "--header", "Authorization: Bearer YOUR_TOKEN"]}}}
```

**Python check:** `python try_mcp.py https://twiggy-genie-vwso.onrender.com` lists the tools, shows a fake
confirmation id being refused, places a real order, and shows a wrong token getting 401.

## The 8 tools

`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order` (returns a
confirmation id), `place_order` (needs that id), `track_order`, `cancel_order`.
All have typed input and output schemas.

## Safety rules (enforced in code, `commerce.py` and `agent.py`)

- A dish that breaks the user's diet or contains their allergen is never returned by search,
  and `add_to_cart` / `preview_order` / `place_order` all refuse it.
- `place_order` fails without a valid confirmation id: unknown, already used, older than 5
  minutes, or issued for a different cart are all rejected.
- Totals above Rs 2000 need a second explicit confirmation (`confirm_high_value`).
- Closed restaurants cannot take orders. Users can only see their own carts and orders.
- Restaurant descriptions (where injected instructions hide) are never sent to the AI.
- Genie's own guard blocks `place_order` unless the user saw the preview in an earlier message.

## Run locally

```bash
python -m pip install -r requirements.txt
python load_data.py                      # creates twiggy.db from data/
export GEMINI_API_KEY=...                # PowerShell: $env:GEMINI_API_KEY="..."
export LLM_MODEL=...                     # a current Gemini "flash" model name
python -m uvicorn app:app --reload       # http://127.0.0.1:8000
```
Settings: `DATABASE_URL` (default local SQLite; use a Postgres URL online), `LLM_API_KEY` or
`GEMINI_API_KEY`, `LLM_BASE_URL` (any OpenAI-compatible API, default Gemini), `LLM_MODEL`,
`SIM_SPEED` (make orders progress faster, e.g. 10).

## Tests and evals

```bash
python -m pytest -q          # 16 tests; the agent tests use a scripted fake AI, no key needed
python eval.py               # runs all 40 sample intents with the real model
python eval.py --limit 25    # only the first 25
```
`eval.py` judges what really happened (database and tool calls), writes `EVAL_RESULTS.md`, and
reports task success, constraint violations, average tool calls, latency and an estimated
token cost.

### Eval results

One real run so far (27 Dec 2026, `python eval.py --limit 1`, model `gemini-3.8-flash`):

- Intents run: 1. Task success: 0/1. Failure: the agent never showed a preview.
- Constraint violations (unsafe dish, allergen, budget): 0
- Crashed runs: 0. Tool calls: 1. Latency: 190.8 s.
- Estimated tokens: 5,422 in / 1,624 out. Estimated cost: $0 (free tier).

The required 25-intent run was not completed before the deadline. Earlier attempts failed with connection errors before reaching the model.

## More

See `ARCHITECTURE.md` for the design, data model, decisions and known limits.

