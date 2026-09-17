from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class GroupRequest(BaseModel):
    phrases: List[str] = Field(min_length=1)
    method: Literal["semantic", "topic"] = "semantic"


class PhraseItem(BaseModel):
    text: str
    frequency: Optional[int] = None


class PhraseGroup(BaseModel):
    name: str
    phrases: List[PhraseItem] = Field(default_factory=list)


class GroupResponse(BaseModel):
    groups: List[PhraseGroup] = Field(default_factory=list)
    ungrouped: List[PhraseItem] = Field(default_factory=list)
    total: int
    source: Literal["llm", "fallback"] = "llm"
    error: Optional[str] = None