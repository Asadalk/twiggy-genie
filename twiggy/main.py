from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from twiggy.mcp_server import build_mcp


def create_app() -> FastAPI:
    mcp = build_mcp()
    mcp_app = mcp.streamable_http_app()  # creates the session manager

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="Twiggy", lifespan=lifespan)

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def root() -> str:
        return (
            "<h1>Twiggy</h1><p>Commerce API + MCP server. Genie web UI coming.</p>"
            "<ul><li><a href='/health'>/health</a></li>"
            "<li><a href='/docs'>/docs</a> (API)</li>"
            "<li>MCP endpoint: POST /mcp (Streamable HTTP, bearer token)</li></ul>"
        )

    app.mount("/", mcp_app)  # serves /mcp; explicit routes above take precedence
    return app


app = create_app()
