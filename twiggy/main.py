import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from twiggy.api import router
from twiggy.mcp_server import BearerAuth, build_mcp

logging.basicConfig(level=logging.INFO, format="%(message)s")
WEB = Path(__file__).resolve().parent.parent / "web"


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

    @app.get("/", response_class=FileResponse, include_in_schema=False)
    def root() -> FileResponse:
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=WEB), name="static")

    # Only /mcp is guarded by BearerAuth; every other path falls through to normal routing.
    app.mount("/", BearerAuth(mcp_app))
    return app


app = create_app()
