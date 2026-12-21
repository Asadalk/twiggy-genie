# Twiggy Genie

Commerce API + MCP server + ordering agent for a food-delivery app. Work in progress.

| Item | Status |
|---|---|
| Skeleton: FastAPI app, `/health`, stateless MCP at `/mcp` | 🟡 local only |
| M1–M6 | ⬜ |

## Dev
```
uv sync
uv run pytest
uv run uvicorn twiggy.main:app --reload
```
Copy `.env.example` to `.env` and fill it in.
