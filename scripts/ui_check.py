"""Click through the web UI in a real browser (Edge must be installed; no LLM call is needed except --genie).
Checks: the second confirmation survives the page's own refresh and a full page reload; "Try demo", "my usual" and live tracking.

    uv run --with playwright python scripts/ui_check.py https://your-app.vercel.app [--genie]"""
import os
import sys

import httpx
from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/")
BYPASS = {"x-vercel-protection-bypass": k} if (k := os.environ.get("VERCEL_AUTOMATION_BYPASS_SECRET")) else {}


def mcp(tok, name, args):
    r = httpx.post(f"{BASE}/mcp", timeout=30, headers={**BYPASS, "Authorization": f"Bearer {tok}", "Accept": "application/json, text/event-stream"},
                   json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}).json()
    return r["result"]["structuredContent"]


with sync_playwright() as p:
    page = p.chromium.launch(channel="msedge").new_page(viewport={"width": 1300, "height": 850})
    if key := os.environ.get("VERCEL_AUTOMATION_BYPASS_SECRET"):        # a protected Vercel build; never printed
        page.route(f"{BASE}/**", lambda r: r.continue_(headers={**r.request.headers, "x-vercel-protection-bypass": key}))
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

    page.evaluate("""() => { state.history.at(-1).memory = {limit_rupees: null, said: ["I'm allergic to peanuts"],
        rules: {me: {allergens: ['peanut'], diet: 'veg'}}}; saveHistory(); }""")      # as after "I'm allergic to peanuts, vegetarian please"
    assert page.locator("#btn-new").is_visible()
    page.set_viewport_size({"width": 390, "height": 800})           # a phone: the button must be on the screen there too
    b = page.locator("#btn-new").bounding_box()
    assert b["x"] >= 0 and b["x"] + b["width"] <= 390, f"New chat is off the screen on a phone: {b}"
    page.set_viewport_size({"width": 1300, "height": 850})
    page.click("#btn-new")
    assert page.evaluate("state.history.length === 0 && !sessionStorage.getItem('twiggy_chat').includes('peanut')"), "New chat kept a rule"
    page.reload()
    page.wait_for_selector("#app:not(.hidden)")
    assert page.evaluate("state.history.length") == 0
    print("New chat clears the chat's rules, also after a reload")

    page.click("#btn-logout")                                    # ---- V2: demo account, usual, live tracking (no AI call)
    page.click("#btn-demo")
    page.wait_for_selector("#btn-usual", timeout=30000)
    assert "sample data" in page.inner_text("#profile-line")
    print("try demo ok; suggestion:", page.inner_text("#btn-usual"))
    page.wait_for_selector("#suggest-time button", timeout=30000)   # dishes for this time of day: shown, and nothing else happens
    dishes = page.eval_on_selector_all("#suggest-time button", "els => els.map(e => e.innerText)")
    print(page.inner_text("#suggest-time").split(":")[0], dishes)
    assert 1 <= len(dishes) <= 3 and not any(d.startswith("Mysore Masala Dosa") for d in dishes), "the usual is suggested twice"
    assert page.evaluate("state.history.length") == 0 and "Empty" in page.inner_text("#cart-body")
    page.set_viewport_size({"width": 390, "height": 800})
    assert page.evaluate("[...document.querySelectorAll('#suggest button')].every(b => b.getBoundingClientRect().right <= 390)"), "a suggestion is cut off on a phone"
    page.set_viewport_size({"width": 1300, "height": 850})
    page.click("#btn-usual")
    page.wait_for_selector(".card .ok", timeout=30000)
    assert not page.locator("#suggest-time button").first.is_visible(), "suggestions stay in a running chat"
    page.wait_for_function("!state.busy")
    page.click(".card .ok")
    page.wait_for_function("!state.busy && document.querySelector('#messages').innerText.includes('Order placed')", timeout=30000)
    page.wait_for_selector(".msg.update", timeout=60000)         # pushed by the server: nobody asked for it
    print("pushed into the chat:", page.inner_text(".msg.update"))
    n = page.evaluate("state.history.length")
    assert n == 4, f"a status line must not enter the conversation ({n} messages)"
    if "--until-delivered" in sys.argv:
        page.wait_for_function("document.querySelector('#order-body .badge')?.innerText === 'DELIVERED'", timeout=60000)
        got = page.eval_on_selector_all(".msg.update", "els => els.map(e => e.innerText)")
        print(*got, sep="\n")
        assert len(got) == len(set(got)) == 4, got
    page.click("#btn-logout")
    page.click('[data-tab="login"]')
    page.fill("#form-login input[name=email]", "demo@example.com")
    page.fill("#form-login input[name=password]", "twiggy-demo")
    page.click("#form-login button[type=submit]")
    page.wait_for_selector("#btn-usual", timeout=30000)
    assert "Shared demo account" in page.inner_text("#profile-line")
    print("public login ok")
    if len(sys.argv) > 2 and sys.argv[-1].endswith(".png"):
        page.screenshot(path=sys.argv[-1])
    assert not errors, errors
    print("no page errors; OK")
