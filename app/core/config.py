import os
from dataclasses import dataclass
from typing import Optional


def llm_base_url() -> str:
    url = os.getenv("LLM_BASE_URL") or os.getenv("LLM_API_URL") or "http://localhost:11434/v1"
    url = url.rstrip("/")
    if url.endswith("/api/generate"):
        return url.removesuffix("/api/generate") + "/v1"
    return url.removesuffix("/chat/completions")


@dataclass
class Config:
    api_url: str = llm_base_url()
    api_key: Optional[str] = os.getenv("LLM_API_KEY")
    model: str = os.getenv("LLM_MODEL", "llama2")
    timeout: int = int(os.getenv("LLM_TIMEOUT", "180"))
    max_retries: int = int(os.getenv("LLM_MAX_RETRIES", "2"))
    worker_count: int = int(os.getenv("JOB_WORKERS", "3"))
