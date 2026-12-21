from fastapi.testclient import TestClient

from twiggy.main import create_app


def test_health():
    with TestClient(create_app()) as c:
        assert c.get("/health").json() == {"ok": True}


def test_mcp_initialize_and_list_tools():
    hdr = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    with TestClient(create_app()) as c:
        r = c.post("/mcp", headers=hdr, json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "t", "version": "0"}}})
        assert r.status_code == 200, r.text
        r = c.post("/mcp", headers=hdr, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = [t["name"] for t in r.json()["result"]["tools"]]
        assert "search_restaurants" in names


def test_root_landing_page():
    with TestClient(create_app()) as c:
        r = c.get("/")
        assert r.status_code == 200 and "Twiggy" in r.text
