"""A chat of any length works, and old messages can be dropped without forgetting what matters.
Found by the reviewer: after about 30 exchanges every message failed (422), because the page sent everything."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.helpers import mkuser
from tests.test_agent import YES, call, orders, reply, results, say, turn
from twiggy import agent, api
from twiggy.main import create_app
from twiggy.memory import food_rules

pytestmark = pytest.mark.usefixtures("isolated_schema")
APP_JS = (Path(__file__).resolve().parent.parent / "web" / "app.js").read_text(encoding="utf8")
SEND_LAST = 30


def to_send(history):
    """Same rule as toSend() in web/app.js (test_page_trims_like_this_test compares the two)."""
    remembered = max((i for i, m in enumerate(history) if m.get("memory")), default=-1)
    return history[max(0, min(len(history) - SEND_LAST, remembered)):]


def user_says(text):
    return {"role": "user", "content": text}


async def chat(u, history, text, steps=None):
    """One exchange as the page does it. Returns (events, llm)."""
    history.append(user_says(text))
    ev, llm = await turn(u, to_send(history), steps or [[say("Sure.")]] * 3)      # spare replies: Genie may be asked to search first
    for m in history:
        m.pop("memory", None)
    history.append(reply(ev))
    return ev, llm


async def small_talk(u, history, exchanges=40):
    for i in range(exchanges):
        await chat(u, history, f"tell me something nice, number {i}")
        assert len(to_send(history)) <= SEND_LAST


def llm_text(llm):
    return json.dumps([m for m in llm.seen[0] if m["role"] != "system"], ensure_ascii=False)


def test_a_client_that_sends_everything_is_not_refused(isolated_schema, monkeypatch):
    class Hello:
        async def stream(self, messages, tools):
            assert len(messages) <= agent.MAX_HISTORY + 2
            yield "text", "Hello!"
    monkeypatch.setattr(api, "GroqLLM", Hello)
    msgs = [user_says("hello"), {"role": "assistant", "content": "hi"}] * 60 + [user_says("hello")]
    with TestClient(create_app()) as http:
        tok = http.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Pune", "budget": 500}).json()["token"]
        r = http.post("/api/chat", json={"messages": msgs}, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200 and "Hello!" in r.text


async def test_spending_limit_survives_a_long_chat():
    u, h = mkuser("veg"), []
    await chat(u, h, "hi, keep everything under 300rs please")
    await small_talk(u, h)
    assert "300rs" not in json.dumps(to_send(h)[:-1])                                 # the message itself is gone
    ev, _ = await chat(u, h, "one mysore masala dosa", [
        [call("add_to_cart", dish_id="D0001")], [call("preview_order")], [say("ok")]])        # Rs 373
    assert ("preview_order", False, "OVER_REQUEST_BUDGET") in results(ev) and not ev[-1]["preview_shown"]


async def test_limit_can_be_changed_withdrawn_and_ends_with_the_order():
    u, h = mkuser("veg"), []
    await chat(u, h, "under 300")
    await small_talk(u, h, 20)
    ev, _ = await chat(u, h, "actually up to 450")
    assert ev[-1]["memory"]["limit_rupees"] == 450
    await small_talk(u, h, 20)
    ev, _ = await chat(u, h, "one dosa", [[call("add_to_cart", dish_id="D0001")], [say("Here.")]])
    ev, _ = await chat(u, h, "yes")
    assert ev[-1]["order_placed"] and ev[-1]["memory"]["limit_rupees"] is None
    ev, _ = await chat(u, h, "now a biryani")
    assert ev[-1]["memory"]["limit_rupees"] is None
    await chat(u, h, "under 300")
    ev, _ = await chat(u, h, "forget the budget")
    assert ev[-1]["memory"]["limit_rupees"] is None


async def test_allergy_stated_in_the_chat_survives_a_long_chat():
    u, h = mkuser("nonveg"), []
    await chat(u, h, "Hi! I'm allergic to peanuts, and no mushrooms please. What is good?")
    await small_talk(u, h)
    assert "peanuts" not in json.dumps([m["content"] for m in to_send(h)])
    _, llm = await chat(u, h, "order me a chaat")
    text = llm_text(llm)
    assert "allergic to peanuts" in text and "no mushrooms" in text
    assert "allergic to peanuts" not in llm.seen[0][0]["content"]                      # user text never becomes a system message


async def test_later_correction_comes_after_the_first_statement():
    u, h = mkuser("nonveg"), []
    await chat(u, h, "I am allergic to egg")
    await small_talk(u, h, 20)
    await chat(u, h, "I am not allergic to egg any more")
    await small_talk(u, h, 20)
    _, llm = await chat(u, h, "egg curry please")
    text = llm_text(llm)
    assert 0 < text.index("I am allergic to egg") < text.index("I am not allergic to egg any more")


async def test_profile_allergy_is_enforced_whatever_the_history_says():
    u, h = mkuser("nonveg", ["tree_nut"], city="Mumbai"), []
    await small_talk(u, h)
    ev, _ = await chat(u, h, "paneer biryani", [[call("add_to_cart", dish_id="D1700")], [say("Sorry.")]])
    assert results(ev) == [("add_to_cart", False, "ALLERGEN")]


async def test_pending_confirmation_survives_a_long_chat():
    u, h = mkuser("veg"), []
    await small_talk(u, h)
    ev, _ = await chat(u, h, "7 dosas", [[call("add_to_cart", dish_id="D0001", quantity=7)], [say("Here.")]])
    assert ev[-1]["preview_shown"]
    ev, _ = await chat(u, h, "yes")
    assert ev[-1]["text"].endswith(agent.SECOND_QUESTION) and orders(u) == 0
    ev, _ = await chat(u, h, "yes")
    assert ev[-1]["order_placed"] and orders(u) == 1


async def test_a_no_in_a_long_chat_still_cancels():
    u, h = mkuser("veg"), []
    await small_talk(u, h)
    await chat(u, h, "a dosa", [[call("add_to_cart", dish_id="D0001")], [say("Here.")]])
    old = to_send(h)
    await chat(u, h, "no")
    await turn(u, [*old, YES], [])
    assert orders(u) == 0


async def test_messages_that_failed_are_never_trimmed_away():
    """40 failed calls in a row: their texts are in no memory yet, so all of them are still sent."""
    u, h = mkuser("veg"), []
    await chat(u, h, "hello")
    h.append(user_says("I'm allergic to peanuts, and stay under 300"))
    h += [user_says(f"are you there {i}") for i in range(40)]
    ev, llm = await chat(u, h, "a dosa then")
    assert ev[-1]["memory"]["limit_rupees"] == 300 and "allergic to peanuts" in llm_text(llm)


@pytest.mark.parametrize("bad", [None, 7, "x", [], {}, {"limit_rupees": "300", "said": "x"}, {"limit_rupees": True, "said": [1, None, {}]},
                                 {"limit_rupees": -5}, {"limit_rupees": 10**12, "said": ["a" * 9999] * 500}])
async def test_broken_memory_from_a_client_is_harmless(bad):
    u = mkuser("veg")
    ev, _ = await turn(u, [user_says("hi"), {"role": "assistant", "content": "hello", "memory": bad}, user_says("hi")], [[say("Hello.")]])
    mem = ev[-1]["memory"]
    assert mem["limit_rupees"] is None and len(json.dumps(mem)) < 15000


@pytest.mark.parametrize("text,kept", [
    ("I'm allergic to peanuts", True), ("I have a nut allergy", True), ("no peanuts please", True), ("without onion", True), ("I don\u2019t eat egg", True),
    ("I am lactose intolerant", True), ("I'm vegetarian", True), ("something dairy-free", True), ("I can't have gluten", True), ("skip the garlic", True),
    ("no", False), ("no thanks", False), ("a dosa please", False), ("not now", False), ("make it two", False), ("egg curry", False)])
def test_which_sentences_are_remembered(text, kept):
    assert bool(food_rules(text)) is kept


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node (CI has it)")
def test_page_trims_like_this_test():
    """Runs the real toSend() from web/app.js on many histories."""
    cases = [[{"role": "user", "content": str(i), **({"memory": {"said": []}} if i == m else {})} for i in range(n)]
             for n in (0, 1, 29, 30, 31, 61, 100) for m in (-1, 0, 5, n - 31, n - 30, n - 2, n - 1)]
    js = re.search(r"const SEND_LAST.*?\n}\n", APP_JS, re.DOTALL).group()
    js += "console.log(JSON.stringify(JSON.parse(require('fs').readFileSync(0,'utf8')).map(toSend)))"
    out = subprocess.run(["node", "-e", js], input=json.dumps(cases), capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [to_send(c) for c in cases]

