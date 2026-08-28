from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class GroupRequest(BaseModel):
    phrases: List[str] = Field(min_length=1)
    method: Literal["semantic", "topic", "intent"] = "semantic"


class PhraseGroup(BaseModel):
    name: str
    phrases: List[str]


class GroupResponse(BaseModel):
    groups: List[PhraseGroup]
    ungrouped: List[str] = []
    total: int
    source: Literal["llm", "fallback"] = "llm"
    error: Optional[str] = None
