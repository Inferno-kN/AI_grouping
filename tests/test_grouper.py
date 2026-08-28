import pytest
from app.schemas.grouping import GroupRequest
from app.services.grouper import PhraseGrouper


class FakeLLMClient:
    async def generate(self, phrases: list[str], method: str) -> dict:
        return {
            "groups": [
                {
                    "name": "Телефоны",
                    "phrases": ["купить айфон", "цена iphone", "лишняя фраза"],
                }
            ],
            "ungrouped": ["ремонт стиральной машины"],
        }


@pytest.mark.asyncio
async def test_group_filters_llm_phrases_outside_original_input():
    grouper = PhraseGrouper()
    grouper.llm = FakeLLMClient()

    response = await grouper.group(
        GroupRequest(
            phrases=["купить айфон", "цена iphone", "ремонт стиральной машины"],
            method="semantic",
        )
    )

    assert response.total == 3
    assert response.groups[0].name == "Телефоны"
    assert response.groups[0].phrases == ["купить айфон", "цена iphone"]
    assert response.ungrouped == ["ремонт стиральной машины"]


@pytest.mark.asyncio
async def test_group_normalizes_empty_and_duplicate_phrases():
    grouper = PhraseGrouper()

    response = await grouper.group(
        GroupRequest(
            phrases=[" купить айфон ", "купить айфон", "   "],
            method="semantic",
        )
    )

    assert response.total == 1
    assert response.groups == []
    assert response.ungrouped == ["купить айфон"]
