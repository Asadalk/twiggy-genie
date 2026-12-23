"""Smoke test any deployed Twiggy: token -> MCP tools -> order -> cancel.
Usage: uv run python scripts/live_smoke.py https://your-app.vercel.app"""
import asyncio
import os
import sys
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


# only for a protected Vercel build; never printed
BYPASS = {"x-vercel-protection-bypass": k} if (k := os.environ.get("VERCEL_AUTOMATION_BYPASS_SECRET")) else {}


async def main(base: str) -> int:
    t0 = time.time()
    async with httpx.AsyncClient(timeout=30, headers=BYPASS) as http:
        r = await http.post(f"{base}/api/eval/token", json={
            "diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500})
    r.raise_for_status()
    hdr = {**BYPASS, "Authorization": f"Bearer {r.json()['token']}"}
    print(f"token ok ({time.time() - t0:.1f}s)")
    async with streamablehttp_client(f"{base}/mcp", headers=hdr) as (rd, wr, _), ClientSession(rd, wr) as s:
        await s.initialize()
        names = sorted(t.name for t in (await s.list_tools()).tools)
        print("tools:", names)

        async def call(name, **a):
            t = time.time()
            res = await s.call_tool(name, a)
            print(f"  {name:20} {'ERR' if res.isError else 'ok '} {time.time() - t:.1f}s")
            return res
        res = await call("search_restaurants", max_price_rupees=300, limit=3)
        dish = res.structuredContent["restaurants"][0]["matching_dishes"][0]
        await call("add_to_cart", dish_id=dish["id"])
        bad = await call("place_order", confirmation_id="cf_fake")
        assert bad.isError, "place_order without a real confirmation must fail"
        pv = (await call("preview_order")).structuredContent
        order = (await call("place_order", confirmation_id=pv["confirmation_id"])).structuredContent
        print("order", order["status"], order["total_paise"], "paise")
        await call("track_order")
        await call("cancel_order", order_id=order["order_id"])
    print(f"ALL OK in {time.time() - t0:.1f}s")
    return 0

if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1].rstrip("/"))))
