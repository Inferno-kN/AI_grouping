from app.schemas.jobs import JobResponse
from uuid import uuid4
from app.schemas.grouping import GroupResponse


class JobStore:
    def __init__(self):
        self.jobs: dict[str, JobResponse] = {}


    def create_job(self) -> JobResponse:
        new_id = str(uuid4())
        job = JobResponse(id=new_id, status='queued')
        self.jobs[new_id] = job
        return job


    def get_job(self, job_id: str) -> JobResponse | None:
        task = self.jobs.get(job_id)
        return task


    def mark_running(self, job_id: str) -> None:
        task = self.get_job(job_id)
        if task is None:
            raise KeyError(job_id)
        task.status = 'running'


    def mark_completed(self, job_id: str, result: GroupResponse) -> None:
        task = self.get_job(job_id)
        if task is None:
            raise KeyError(job_id)
        task.result = result
        task.error = None
        task.status = 'completed'


    def mark_failed(self, job_id: str, error: str) -> None:
        task = self.get_job(job_id)
        if task is None:
            raise KeyError(job_id)
        task.result = None
        task.error = error
        task.status = 'failed'