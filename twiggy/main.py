import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from twiggy.api import router
from twiggy.mcp_server import BearerAuth, build_mcp

logging.basicConfig(level=logging.INFO, format="%(message)s")


def create_app() -> FastAPI:
    mcp = build_mcp()
    mcp_app = mcp.streamable_http_app()  # creates the session manager

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="Twiggy", lifespan=lifespan)
    app.include_router(router)

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def root() -> str:
        return (
            "<h1>Twiggy</h1><p>Commerce API + MCP server. Genie web UI coming.</p>"
            "<ul><li><a href='/health'>/health</a></li>"
            "<li><a href='/docs'>/docs</a> (REST API)</li>"
            "<li>Get a test token: POST /api/eval/token</li>"
            "<li>MCP endpoint: POST /mcp (Streamable HTTP, bearer token)</li></ul>"
        )

    # Only /mcp is guarded by BearerAuth; every other path falls through to normal routing.
    app.mount("/", BearerAuth(mcp_app))
    return app


app = create_app()
