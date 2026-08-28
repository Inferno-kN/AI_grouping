from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("Phrase Grouper Service started")
    yield
    print("Phrase Grouper Service stopped")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Phrase Grouper",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.include_router(router)
    return app


app = create_app()
