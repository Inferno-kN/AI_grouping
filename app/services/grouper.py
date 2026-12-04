import logging
import re
import time
from app.core.config import Config
from app.schemas.grouping import GroupRequest, GroupResponse, PhraseGroup, PhraseItem
from app.integrations.llm.client import LLMClient


logger = logging.getLogger(__name__)


class PhraseGrouper:
    def __init__(self, config: Config | None = None):
        self.config = config or Config()
        self.llm = LLMClient(self.config)


    async def group(self, request: GroupRequest) -> GroupResponse:
        start = time.time()
        phrase_items = self._normalize_phrases(request.phrases)
        clean_phrases = [item.text for item in phrase_items]

        if len(phrase_items) < 2:
            return GroupResponse(groups=[], ungrouped=phrase_items, total=len(phrase_items))

        try:
            if request.method == "topic":
                object_result = await self.llm.extract_objects(clean_phrases)
                groups = self._build_groups_by_object(object_result, phrase_items)
                result = {"ungrouped": []}
            else:
                result = await self.llm.generate(clean_phrases, request.method)
                groups = self._build_groups(result, phrase_items)

            ungrouped = self._find_ungrouped(result, groups, phrase_items)

            if not groups:
                raise ValueError("LLM response did not contain valid groups")

            logger.info("Grouped %s phrases in %.2fs", len(phrase_items), time.time() - start)
            return GroupResponse(groups=groups, ungrouped=ungrouped, total=len(phrase_items), source="llm")
        except Exception as exc:
            logger.exception("LLM grouping failed, using fallback")
            groups, ungrouped = self._fallback_group(phrase_items, request.method)
            return GroupResponse(groups=groups, ungrouped=ungrouped, total=len(phrase_items), source="fallback", error=str(exc))


    def _normalize_phrases(self, phrases: list[str]) -> list[PhraseItem]:
        seen = set()
        normalized = []

        for raw_phrase in phrases:
            item = self._parse_phrase(raw_phrase)

            if not item.text:
                continue

            if item.text in seen:
                continue

            seen.add(item.text)
            normalized.append(item)

        return normalized


    def _build_groups(self, result: dict, original_phrases: list[PhraseItem]) -> list[PhraseGroup]:
        phrase_by_text = {item.text: item for item in original_phrases}
        used = set()
        groups = []

        for group in result.get("groups", []):
            phrases = []
            for phrase in group.get("phrases", []):
                if phrase not in phrase_by_text or phrase in used:
                    continue
                phrases.append(phrase_by_text[phrase])
                used.add(phrase)

            if phrases:
                groups.append(PhraseGroup(name=group.get("name") or "Без названия", phrases=phrases))

        return groups


    def _build_groups_by_object(self, result: dict, original_phrases: list[PhraseItem]) -> list[PhraseGroup]:
        buckets: dict[str, list[PhraseItem]] = {}
        used = set()

        for item in result.get("items", []):
            phrase_id = item.get("id")
            object_name = str(item.get("object") or "").strip()

            if not isinstance(phrase_id, int) or not object_name:
                continue
            if phrase_id < 1 or phrase_id > len(original_phrases) or phrase_id in used:
                continue

            buckets.setdefault(object_name, []).append(original_phrases[phrase_id - 1])
            used.add(phrase_id)

        return [PhraseGroup(name=name, phrases=phrases) for name, phrases in buckets.items()]


    def _find_ungrouped(
        self,
        result: dict,
        groups: list[PhraseGroup],
        original_phrases: list[PhraseItem],
    ) -> list[PhraseItem]:
        phrase_by_text = {item.text: item for item in original_phrases}
        grouped = {phrase.text for group in groups for phrase in group.phrases}
        ungrouped = [item for item in original_phrases if item.text not in grouped]
        ungrouped_texts = {item.text for item in ungrouped}

        for phrase in result.get("ungrouped", []):
            if phrase in phrase_by_text and phrase not in ungrouped_texts:
                ungrouped.append(phrase_by_text[phrase])
                ungrouped_texts.add(phrase)

        return ungrouped


    def _fallback_group(self, phrases: list[PhraseItem], method: str) -> tuple[list[PhraseGroup], list[PhraseItem]]:
        return self._fallback_by_topic_words(phrases)


    def _fallback_by_topic_words(self, phrases: list[PhraseItem]) -> tuple[list[PhraseGroup], list[PhraseItem]]:
        rules = [
            ("iPhone", {"iphone", "айфон", "apple"}),
            ("Стиральные машины", {"стиральная", "стиралка", "стиралок", "стиральной", "машина", "машину", "машины"}),
            ("Ремонт", {"ремонт", "починка", "замена", "мастер", "сервисный"}),
            ("Доставка", {"доставка", "курьер", "самовывоз"}),
        ]
        return self._group_by_rules(phrases, rules)


    def _group_by_rules(
        self,
        phrases: list[PhraseItem],
        rules: list[tuple[str, set[str]]],
    ) -> tuple[list[PhraseGroup], list[PhraseItem]]:
        buckets: dict[str, list[PhraseItem]] = {name: [] for name, _ in rules}
        used = set()

        for phrase in phrases:
            words = set(re.findall(r"[a-zа-я0-9]+", phrase.text.lower()))
            for name, markers in rules:
                if words & markers:
                    buckets[name].append(phrase)
                    used.add(phrase.text)
                    break

        groups = [PhraseGroup(name=name, phrases=items) for name, items in buckets.items() if items]
        ungrouped = [phrase for phrase in phrases if phrase.text not in used]
        return groups, ungrouped


    def _parse_phrase(self, raw_phrase: str) -> PhraseItem:
        clean_phrase = raw_phrase.strip()
        match = re.match(r"^(?P<text>.+?)(?:\t| {2,})(?P<frequency>\d+)$", clean_phrase)

        if match:
            return PhraseItem(
                text=match.group("text").strip(),
                frequency=int(match.group("frequency")),
            )

        return PhraseItem(text=clean_phrase)
