"""The page's side of live tracking, run in Node with a fake page: no duplicates, never inside a reply, never in the history."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

JS = (Path(__file__).parent.parent / "web" / "app.js").read_text(encoding="utf8")
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node (CI has it)")


def run(body: str):
    code = re.search(r'const FINAL = .*?(?=/\* -+ profile dialog)', JS, re.DOTALL)[0]
    js = """const said = [], shown = []; const state = { busy: false, token: "t", live: null, waiting: [], history: [], poll: null };
    const STAGES = []; const $ = () => null, esc = String, inr = String; const api = async () => { throw new Error("x"); };
    const bot = (t, c) => said.push(t); globalThis.fetch = () => new Promise(() => {});
    """ + code.replace("function renderOrder(o) {", "function renderOrder(o) { shown.push(o.status); return;") + """
    const ev = (s) => ({ type: "status", text: "now " + s, order: { order_id: "a", status: s } });
    const out = (() => { """ + body + """ })(); console.log(JSON.stringify(out)); process.exit(0);"""
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


def test_each_change_is_said_once_also_after_a_reconnect():
    assert run("""follow(ev("PLACED").order); const l = state.live;
        for (const s of ["PLACED", "ACCEPTED", "ACCEPTED", "PREPARING", "PREPARING"]) onStatus(l, ev(s)); return said;""") == ["now ACCEPTED", "now PREPARING"]


def test_a_change_during_a_reply_waits_for_its_end():
    assert run("""follow(ev("PLACED").order); state.busy = true; onStatus(state.live, ev("ACCEPTED")); const during = said.length;
        state.busy = false; sayWaiting(); sayWaiting(); return [during, said, state.history];""") == [0, ["now ACCEPTED"], []]


def test_a_finished_order_is_not_followed_and_a_cancel_in_this_chat_is_not_repeated():
    assert run("""follow(ev("DELIVERED").order); const a = state.live;
        follow(ev("PLACED").order); follow(ev("CANCELLED").order); return [a, state.live, said];""") == [None, None, []]


def test_a_new_order_replaces_the_followed_one():
    assert run("""follow(ev("PLACED").order); const old = state.live; follow({ order_id: "b", status: "PLACED" });
        return [old.abort.signal.aborted, state.live.id];""") == [True, "b"]
