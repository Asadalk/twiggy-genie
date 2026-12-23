import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from twiggy.api import router
from twiggy.errors import internal_error
from twiggy.mcp_server import BearerAuth, build_mcp
from twiggy.trace import RequestTrace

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
    app.add_middleware(RequestTrace)
    app.include_router(router)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": internal_error(request.url.path, exc).as_dict()}, status_code=500)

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
