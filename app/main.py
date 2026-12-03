import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse
from app.api.routes import router
from app.core.config import Config
from app.services.grouper import PhraseGrouper
from app.services.job_store import JobStore
from app.services.job_queue import JobQueue


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("Сервис группировки фраз запущен")
    store = JobStore()
    config = Config()
    if config.worker_count < 1:
        raise ValueError("JOB_WORKERS должен быть не меньше 1")
    grouper = PhraseGrouper(config)
    queue = JobQueue(store, grouper)
    app.state.job_store = store
    app.state.job_queue = queue
    worker_tasks = [
        asyncio.create_task(queue.worker())
        for _ in range(config.worker_count)
    ]
    try:
        yield
    finally:
        for task in worker_tasks:
            task.cancel()

        for task in worker_tasks:
            with suppress(asyncio.CancelledError):
                await task
        print("Сервис группировки фраз остановлен")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Phrase Grouper",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.include_router(router)

    @app.get("/", include_in_schema=False)
    async def workspace():
        return FileResponse(Path(__file__).with_name("workspace.html"))

    return app


app = create_app()
