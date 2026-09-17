import asyncio
from app.schemas.grouping import GroupRequest
from app.services.grouper import PhraseGrouper
from app.services.job_store import JobStore


class JobQueue:
    def __init__(self, store: JobStore, grouper: PhraseGrouper):
        self.queue: asyncio.Queue[tuple[str, GroupRequest]] = asyncio.Queue()
        self.store = store
        self.grouper = grouper


    async def worker(self) -> None:
        while True:
            job_id, request = await self.queue.get()
            try:
                self.store.mark_running(job_id)
                result = await self.grouper.group(request)
                self.store.mark_completed(job_id, result)
            except Exception as e:
                self.store.mark_failed(job_id, str(e))
            finally:
                self.queue.task_done()


    async def enqueue(self, job_id: str, request: GroupRequest) -> None:
        await self.queue.put((job_id, request))