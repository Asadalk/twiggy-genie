"""The page's "New chat", run in Node with a fake page: it is the only way to clear food rules said in the chat, so it must really do it."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).parent.parent / "web"
JS = (WEB / "app.js").read_text(encoding="utf8")
node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node (CI has it)")


def run(body: str):
    code = re.search(r"function dropChat\(\).*?(?=function logout)", JS, re.DOTALL)[0] + re.search(r"const SEND_LAST = .*?(?=/\* -+ side panels)", JS, re.DOTALL)[0]
    save = re.search(r"^const saveHistory = .*$", JS, re.MULTILINE)[0]
    js = """
    const store = {}; globalThis.sessionStorage = { setItem: (k, v) => { store[k] = v; } };
    const el = () => ({ classList: { add() {}, remove() {} }, dataset: {}, append() {}, remove() {}, focus() {}, value: "", innerHTML: "", disabled: false });
    const els = {}, $ = (q) => els[q] ??= el(); globalThis.document = { createElement: el };
    const box = el, scroll = () => {}, user = () => {}, md = String, staleCards = () => {}, toolEl = el, toolDone = () => {}, renderCart = () => {}, previewCard = () => {};
    const said = [], bot = (t) => { said.push(t); return el(); }, sayWaiting = () => {}, refreshCart = async () => {}, refreshOrder = async () => {}, suggestUsual = async () => {}, suggestTime = async () => {};
    const RULES = { said: ["I'm allergic to peanuts"], limit_rupees: 300, rules: { me: { allergens: ["peanut"], diet: "veg" } } };
    const state = { me: { id: "u" }, token: "t", busy: false, history: [{ role: "user", content: "I'm allergic to peanuts" }, { role: "assistant", content: "ok", memory: RULES }] };
    const bodies = []; let answer;                                    // answer() lets the server's reply arrive
    globalThis.fetch = (url, o) => { bodies.push(JSON.parse(o.body).messages); return new Promise((ok) => { answer = () => ok({ ok: true, status: 200, body: { getReader: () => {
        let n = 0; return { read: async () => n++ ? { done: true } : { value: new TextEncoder().encode("data: " + JSON.stringify({ type: "done", text: "old reply", memory: RULES }) + "\\n\\n") } }; } } }); }); };
    const tick = () => new Promise((r) => setTimeout(r, 5));
    """ + save + code + "(async () => {" + body + "})().then((r) => { console.log(JSON.stringify(r)); process.exit(0); });"
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True, encoding="utf8").stdout)


@node
def test_new_chat_sends_nothing_of_the_old_one():
    r = run("""newChat(); const saved = JSON.parse(store.twiggy_chat).history; send("a snack"); return { saved, sent: bodies[0], said };""")
    assert r["saved"] == [] and r["sent"] == [{"role": "user", "content": "a snack"}]
    assert "profile still applies" in r["said"][0]


@node
def test_a_reply_that_is_still_coming_does_not_bring_the_rules_back():
    r = run("""send("a dosa"); const old = answer; newChat(); send("a snack"); const mine = answer;
        old(); await tick(); const during = [state.busy, state.history.length]; mine(); await tick();
        return { during, second: bodies[1], roles: state.history.map((m) => m.role), saved: JSON.parse(store.twiggy_chat).history.length };""")
    assert r["during"] == [True, 1]                       # the old reply neither enters the new chat nor unlocks it
    assert r["second"] == [{"role": "user", "content": "a snack"}]
    assert r["roles"] == ["user", "assistant"] and r["saved"] == 2


@node
def test_a_normal_exchange_still_carries_the_rules():
    r = run("""send("a dosa"); answer(); await tick(); send("and a snack"); return [bodies[1].filter((m) => m.memory).length, state.history.length];""")
    assert r == [1, 5]


def test_the_button_stands_out():
    html = (WEB / "index.html").read_text(encoding="utf8")
    assert re.search(r'<button id="btn-new" class="primary"[^>]*>\+ New chat</button>', html)
