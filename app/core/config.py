import os
from dataclasses import dataclass
from typing import Optional


@dataclass
class Config:
    api_url: str = os.getenv("LLM_API_URL", "http://localhost:11434/api/generate")
    api_key: Optional[str] = os.getenv("LLM_API_KEY")
    model: str = os.getenv("LLM_MODEL", "llama2")
    timeout: int = int(os.getenv("LLM_TIMEOUT", "180"))
    max_retries: int = int(os.getenv("LLM_MAX_RETRIES", "2"))
    worker_count: int = int(os.getenv("JOB_WORKERS", "3"))
