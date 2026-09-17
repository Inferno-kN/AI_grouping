import asyncio
import json
import logging
import re
from typing import Any, Dict

import httpx

from app.core.config import Config
from app.services.prompts import build_object_prompt, build_prompt

logger = logging.getLogger(__name__)


class LLMClient:
    def __init__(self, config: Config):
        self.config = config

    async def generate(self, phrases: list[str], method: str) -> Dict[str, Any]:
        prompt = build_prompt(phrases, method)
        return await self._request_json(prompt, phrases)

    async def extract_objects(self, phrases: list[str]) -> Dict[str, Any]:
        prompt = build_object_prompt(phrases)
        return await self._request_json(prompt, phrases)

    async def _request_json(self, prompt: str, phrases: list[str]) -> Dict[str, Any]:
        for attempt in range(self.config.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.config.timeout) as client:
                    resp = await client.post(
                        self.config.api_url,
                        json=self._build_payload(prompt),
                        headers=self._build_headers(),
                    )
                    resp.raise_for_status()
                    data = resp.json()

                text = self._extract_text(data)
                return self._parse_response(text, phrases)
            except httpx.TimeoutException as exc:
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

    def _build_payload(self, prompt: str) -> Dict[str, Any]:
        if "openai" in self.config.api_url.lower():
            return {
                "model": self.config.model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.3,
            }

        return {
            "model": self.config.model,
            "prompt": prompt,
            "stream": False,
            "temperature": 0.3,
            "format": "json",
            "options": {
                "temperature": 0.2,
            },
        }

    def _build_headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    def _extract_text(self, data: Dict[str, Any]) -> str:
        if "response" in data:
            return str(data["response"])
        if "choices" in data:
            return str(data["choices"][0]["message"]["content"])
        return json.dumps(data, ensure_ascii=False)

    def _parse_response(self, text: str, original_phrases: list[str]) -> Dict[str, Any]:
        try:
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match:
                return json.loads(match.group())
        except json.JSONDecodeError:
            logger.warning("Could not parse LLM response as JSON: %s", text)

        raise ValueError(f"LLM returned invalid JSON: {text[:500]}")
