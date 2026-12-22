"""Click through the web UI in a real browser (Edge must be installed; no LLM call is needed except --genie).
Checks: the second confirmation survives the page's own refresh and a full page reload.

    uv run --with playwright python scripts/ui_check.py https://your-app.vercel.app [--genie]"""
import sys

import httpx
from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/")


def mcp(tok, name, args):
    r = httpx.post(f"{BASE}/mcp", timeout=30, headers={"Authorization": f"Bearer {tok}", "Accept": "application/json, text/event-stream"},
                   json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}).json()
    return r["result"]["structuredContent"]


with sync_playwright() as p:
    page = p.chromium.launch(channel="msedge").new_page(viewport={"width": 1300, "height": 850})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE)
    page.fill("#form-guest input[name=budget]", "300")
    page.click("#form-guest button[type=submit]")
    page.wait_for_selector("#app:not(.hidden)")
    print("quick demo sign-in ok")
    if "--genie" in sys.argv:                                    # the real thing: ask the LLM for food
        page.fill("#input", "one mysore masala dosa please, any price is fine")
        page.click("#send")
        page.wait_for_selector(".card .ok", timeout=60000)
        page.wait_for_function("!state.busy")
    else:                                                        # same state, built without an LLM
        tok = page.evaluate("state.token")
        mcp(tok, "add_to_cart", {"dish_id": "D0001"})
        pv = mcp(tok, "preview_order", {})
        page.evaluate("""(pv) => { state.history = [{role:'user',content:'dosa'},
            {role:'assistant',confirmation_id:pv.confirmation_id,
             content:'Your order. Shall I place this order? (yes / no)'}]; saveHistory(); previewCard(pv); }""", pv)
    page.click(".card .ok")                                      # first yes
    page.wait_for_function("!state.busy && document.querySelector('#messages').innerText.includes('really want me')", timeout=30000)
    page.wait_for_timeout(1500)                                  # the page refreshes cart + order panels here
    print("first yes: asked again; orders:", page.inner_text("#order-body"))
    page.reload()
    page.wait_for_selector("#app:not(.hidden)")
    assert "really want me" in page.inner_text("#messages"), "chat lost on reload"
    page.fill("#input", "yes")
    page.click("#send")                                          # second yes, after refresh AND reload
    page.wait_for_function("document.querySelector('#order-body .badge')", timeout=30000)
    print("second yes after reload: order", page.inner_text("#order-body .badge"))
    if len(sys.argv) > 2 and sys.argv[-1].endswith(".png"):
        page.screenshot(path=sys.argv[-1])
    assert not errors, errors
    print("no page errors; OK")
