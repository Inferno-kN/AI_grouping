import asyncio
import json
import logging
import re
from typing import Any, Dict

from openai import APITimeoutError, AsyncOpenAI

from app.core.config import Config
from .prompts import build_object_prompt, build_prompt

logger = logging.getLogger(__name__)


class LLMClient:
    def __init__(self, config: Config):
        self.config = config

    async def generate(self, phrases: list[str], method: str) -> Dict[str, Any]:
        prompt = build_prompt(phrases, method)
        return await self._request_json(prompt)

    async def extract_objects(self, phrases: list[str]) -> Dict[str, Any]:
        prompt = build_object_prompt(phrases)
        return await self._request_json(prompt)

    async def _request_json(self, prompt: str) -> Dict[str, Any]:
        for attempt in range(self.config.max_retries + 1):
            try:
                async with AsyncOpenAI(
                    base_url=self.config.api_url,
                    api_key=self.config.api_key or "ollama",
                    timeout=self.config.timeout,
                    max_retries=0,
                ) as client:
                    response = await client.chat.completions.create(
                        model=self.config.model,
                        messages=[{"role": "user", "content": prompt}],
                        response_format={"type": "json_object"},
                        temperature=0.2,
                    )
                text = response.choices[0].message.content if response.choices else None
                return self._parse_response(text or "")
            except APITimeoutError as exc:
                logger.error("Attempt %s failed: LLM request timed out after %ss", attempt + 1, self.config.timeout)
                if attempt == self.config.max_retries:
                    raise TimeoutError(f"LLM request timed out after {self.config.timeout}s") from exc
                await asyncio.sleep(1)
            except Exception as exc:
                logger.error("Attempt %s failed: %s", attempt + 1, exc)
                if attempt == self.config.max_retries:
                    raise
                await asyncio.sleep(1)

        raise RuntimeError("All retries failed")

    def _parse_response(self, text: str) -> Dict[str, Any]:
        try:
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match:
                return json.loads(match.group())
        except json.JSONDecodeError:
            logger.warning("Could not parse LLM response as JSON: %s", text)

        raise ValueError(f"LLM returned invalid JSON: {text[:500]}")
