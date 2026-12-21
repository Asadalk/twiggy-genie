from fastapi.testclient import TestClient

from twiggy.main import create_app


def test_health():
    with TestClient(create_app()) as c:
        assert c.get("/health").json() == {"ok": True}


def test_mcp_rejects_anonymous_requests():
    hdr = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    with TestClient(create_app()) as c:
        r = c.post("/mcp", headers=hdr, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r.status_code == 401 and "Bearer" in r.headers["www-authenticate"]


def test_root_landing_page():
    with TestClient(create_app()) as c:
        r = c.get("/")
        assert r.status_code == 200 and "Twiggy" in r.text
