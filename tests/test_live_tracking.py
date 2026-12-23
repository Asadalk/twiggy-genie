"""G3: status changes are pushed over one stream, in order, once each, only to the owner of the order."""
import json
import time

import httpx
import pytest

from tests.helpers import mkuser, sql
from tests.test_mcp_e2e import base_url  # noqa: F401 - fixture
from tests.test_usual import DOSA, past
from twiggy import api, auth, lifecycle
from twiggy.config import settings
from twiggy.db import connect

pytestmark = pytest.mark.usefixtures("isolated_schema")


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(api, "STREAM_CHECK_SECONDS", 0.05)


def ordered():
    u = mkuser()
    past(u, DOSA)
    with connect() as c:
        return u, auth.issue_token(c, u["id"], "web"), str(c.execute("SELECT id FROM orders WHERE user_id=%s", (u["id"],)).fetchone()["id"])


def age(oid, share):
    """Pretend that this share of the promised delivery time has passed."""
    sql("update orders set placed_at = now() - make_interval(secs => eta_minutes * %s * %s) where id=%s", settings.sim_seconds_per_min, share, oid)


def stream(base, tok, oid, on_event=lambda ev: None):
    out = []
    with httpx.stream("GET", f"{base}/api/orders/{oid}/events", headers={"Authorization": f"Bearer {tok}"}, timeout=20) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line.startswith("data:"):
                out.append(json.loads(line[5:]))
                on_event(out[-1])
    return out


def test_every_stage_once_and_in_order(base_url):  # noqa: F811
    _, tok, oid = ordered()
    nxt = {"PLACED": 0.1, "ACCEPTED": 0.29, "PREPARING": 0.9, "OUT_FOR_DELIVERY": 1.1}

    def advance(ev):
        time.sleep(0.15)                             # several checks without a change: nothing may be repeated
        if ev["order"]["status"] in nxt:
            age(oid, nxt[ev["order"]["status"]])
    got = stream(base_url, tok, oid, advance)
    assert [e["order"]["status"] for e in got] == list(lifecycle.STAGES)
    assert "delivered" in got[-1]["text"] and all(got[0]["order"]["restaurant_name"] in e["text"] for e in got)


def test_a_cancel_from_somewhere_else_is_pushed_and_ends_the_stream(base_url):  # noqa: F811
    _, tok, oid = ordered()
    got = stream(base_url, tok, "latest", lambda ev: ev["order"]["status"] == "PLACED" and sql(
        "update orders set cancelled_at=now(), status='CANCELLED' where id=%s", oid))
    assert [e["order"]["status"] for e in got] == ["PLACED", "CANCELLED"]


def test_other_users_and_strangers_get_nothing(base_url):  # noqa: F811
    _, _, oid = ordered()
    _, other, _ = ordered()
    url = f"{base_url}/api/orders/{oid}/events"
    assert httpx.get(url).status_code == 401
    r = httpx.get(url, headers={"Authorization": f"Bearer {other}"})
    assert r.status_code == 404 and oid not in r.text


def test_the_stream_is_closed_after_its_time_limit(base_url, monkeypatch):  # noqa: F811
    monkeypatch.setattr(api, "STREAM_SECONDS", 0.3)
    _, tok, oid = ordered()
    t = time.monotonic()
    assert [e["order"]["status"] for e in stream(base_url, tok, oid)] == ["PLACED"]
    assert time.monotonic() - t < 5


def test_watching_an_order_does_not_fill_the_audit_log(base_url, monkeypatch):  # noqa: F811
    monkeypatch.setattr(api, "STREAM_SECONDS", 0.3)
    u, tok, oid = ordered()
    n = "select count(*) n from tool_audit where user_id=%s"
    before = sql(n, u["id"])[0]["n"]
    stream(base_url, tok, oid)
    assert sql(n, u["id"])[0]["n"] == before


@pytest.mark.parametrize("status", [*lifecycle.STAGES, "CANCELLED"])
def test_every_status_has_a_text(status):
    assert "Dosa House" in lifecycle.status_text(status, "Dosa House", 5)
