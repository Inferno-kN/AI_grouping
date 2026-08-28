import logging
import re
import time
from app.core.config import Config
from app.schemas.grouping import GroupRequest, GroupResponse, PhraseGroup
from app.services.llm_client import LLMClient


logger = logging.getLogger(__name__)


class PhraseGrouper:
    def __init__(self, config: Config | None = None):
        self.config = config or Config()
        self.llm = LLMClient(self.config)

    async def group(self, request: GroupRequest) -> GroupResponse:
        start = time.time()
        phrases = self._normalize_phrases(request.phrases)

        if len(phrases) < 2:
            return GroupResponse(groups=[], ungrouped=phrases, total=len(phrases))

        try:
            result = await self.llm.generate(phrases, request.method)
            groups = self._build_groups(result, phrases)
            ungrouped = self._find_ungrouped(result, groups, phrases)

            if not groups:
                raise ValueError("LLM response did not contain valid groups")

            logger.info("Grouped %s phrases in %.2fs", len(phrases), time.time() - start)
            return GroupResponse(groups=groups, ungrouped=ungrouped, total=len(phrases), source="llm")
        except Exception as exc:
            logger.exception("LLM grouping failed, using fallback")
            groups, ungrouped = self._fallback_group(phrases, request.method)
            return GroupResponse(groups=groups, ungrouped=ungrouped, total=len(phrases), source="fallback", error=str(exc))

    def _normalize_phrases(self, phrases: list[str]) -> list[str]:
        seen = set()
        normalized = []
        for phrase in phrases:
            clean_phrase = phrase.strip()
            if clean_phrase and clean_phrase not in seen:
                seen.add(clean_phrase)
                normalized.append(clean_phrase)
        return normalized

    def _build_groups(self, result: dict, original_phrases: list[str]) -> list[PhraseGroup]:
        allowed = set(original_phrases)
        groups = []

        for group in result.get("groups", []):
            phrases = [phrase for phrase in group.get("phrases", []) if phrase in allowed]
            if phrases:
                groups.append(PhraseGroup(name=group.get("name") or "Без названия", phrases=phrases))

        return groups

    def _find_ungrouped(
        self,
        result: dict,
        groups: list[PhraseGroup],
        original_phrases: list[str],
    ) -> list[str]:
        grouped = {phrase for group in groups for phrase in group.phrases}
        ungrouped = [phrase for phrase in original_phrases if phrase not in grouped]

        for phrase in result.get("ungrouped", []):
            if phrase in original_phrases and phrase not in ungrouped:
                ungrouped.append(phrase)

        return ungrouped

    def _fallback_group(self, phrases: list[str], method: str) -> tuple[list[PhraseGroup], list[str]]:
        if method == "intent":
            return self._fallback_by_intent(phrases)
        return self._fallback_by_topic_words(phrases)

    def _fallback_by_intent(self, phrases: list[str]) -> tuple[list[PhraseGroup], list[str]]:
        rules = [
            ("Покупка", {"купить", "заказать", "цена", "стоимость", "магазин"}),
            ("Ремонт", {"ремонт", "починка", "починить", "замена", "мастер", "сервисный"}),
            ("Доставка и получение", {"доставка", "курьер", "самовывоз"}),
            ("Выбор и сравнение", {"лучший", "лучшая", "топ", "рейтинг", "отзывы", "сравнение"}),
        ]
        return self._group_by_rules(phrases, rules)

    def _fallback_by_topic_words(self, phrases: list[str]) -> tuple[list[PhraseGroup], list[str]]:
        rules = [
            ("iPhone", {"iphone", "айфон", "apple"}),
            ("Стиральные машины", {"стиральная", "стиралка", "стиралок", "стиральной", "машина", "машину", "машины"}),
            ("Ремонт", {"ремонт", "починка", "замена", "мастер", "сервисный"}),
            ("Доставка", {"доставка", "курьер", "самовывоз"}),
        ]
        return self._group_by_rules(phrases, rules)

    def _group_by_rules(
        self,
        phrases: list[str],
        rules: list[tuple[str, set[str]]],
    ) -> tuple[list[PhraseGroup], list[str]]:
        buckets: dict[str, list[str]] = {name: [] for name, _ in rules}
        used = set()

        for phrase in phrases:
            words = set(re.findall(r"[a-zа-я0-9]+", phrase.lower()))
            for name, markers in rules:
                if words & markers:
                    buckets[name].append(phrase)
                    used.add(phrase)
                    break

        groups = [PhraseGroup(name=name, phrases=items) for name, items in buckets.items() if items]
        ungrouped = [phrase for phrase in phrases if phrase not in used]
        return groups, ungrouped
