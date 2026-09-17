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
    assert [item.text for item in response.groups[0].phrases] == ["купить айфон", "цена iphone"]
    assert [item.text for item in response.ungrouped] == ["ремонт стиральной машины"]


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
    assert [item.text for item in response.ungrouped] == ["купить айфон"]


@pytest.mark.asyncio
async def test_group_keeps_frequency_after_llm_grouping():
    grouper = PhraseGrouper()
    grouper.llm = FakeLLMClient()

    response = await grouper.group(
        GroupRequest(
            phrases=["купить айфон  1200", "цена iphone\t900", "ремонт стиральной машины  300"],
            method="semantic",
        )
    )

    grouped_items = response.groups[0].phrases
    ungrouped_items = response.ungrouped

    assert grouped_items[0].text == "купить айфон"
    assert grouped_items[0].frequency == 1200
    assert grouped_items[1].text == "цена iphone"
    assert grouped_items[1].frequency == 900
    assert ungrouped_items[0].text == "ремонт стиральной машины"
    assert ungrouped_items[0].frequency == 300
