"""Talk to the MCP server like a real AI client.
Usage:  python try_mcp.py http://127.0.0.1:8000"""
import asyncio, sys
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"


async def main():
    token = httpx.post(f"{BASE}/api/eval/token", json={
        "diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}).json()["token"]
    print("Test token:", token[:10] + "...\n")
    async with streamablehttp_client(f"{BASE}/mcp", headers={"Authorization": f"Bearer {token}"}) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            print("TOOLS:", [t.name for t in tools.tools])
            print("place_order input schema keys:", list(tools.tools[5].inputSchema["properties"]))
            print("has output schema:", all(t.outputSchema for t in tools.tools), "\n")
            res = await s.call_tool("search_restaurants", {"max_price": 300, "min_spice": 3, "max_eta_minutes": 45})
            first = res.structuredContent["restaurants"][0]
            dish = first["top_dishes"][0]
            print("Search found", len(res.structuredContent["restaurants"]), "restaurants. Best:",
                  first["name"], "->", dish["name"], "Rs", dish["price"])
            res = await s.call_tool("place_order", {"confirmation_id": "CONF-fake"})
            print("place_order with fake id ->", res.isError, res.content[0].text)
            await s.call_tool("add_to_cart", {"dish_id": dish["dish_id"], "quantity": 2})
            prev = await s.call_tool("preview_order", {})
            cid = prev.structuredContent["confirmation_id"]
            print("Preview:", cid, "total", prev.structuredContent["cart"]["total"])
            res = await s.call_tool("place_order", {"confirmation_id": cid})
            print("Placed:", res.structuredContent["order_id"], res.structuredContent["status"])
    bad = httpx.post(f"{BASE}/mcp", headers={"Authorization": "Bearer wrong"}, json={})
    print("\nWrong token ->", bad.status_code)

asyncio.run(main())

