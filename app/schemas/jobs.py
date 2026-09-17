from typing import Literal
from pydantic import BaseModel
from app.schemas.grouping import GroupResponse


class JobCreatedResponse(BaseModel):
    id: str
    status: Literal['queued', 'running', 'completed', 'failed']


class JobResponse(BaseModel):
    id: str
    status: Literal['queued', 'running', 'completed', 'failed']
    result: GroupResponse | None = None
    error: str | None = None