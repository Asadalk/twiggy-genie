from contextlib import asynccontextmanager

from fastapi import FastAPI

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

    app.mount("/", mcp_app)  # serves /mcp; explicit routes above take precedence
    return app


app = create_app()
