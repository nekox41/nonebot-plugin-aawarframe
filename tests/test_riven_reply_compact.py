"""Ordinary ranking replies expose data, not recurring methodology notes."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nonebot_plugin_aawarframe.models.rivens import RivenRecord, RivenSnapshot
from nonebot_plugin_aawarframe.services.rivens import RivenService


@pytest.mark.asyncio
async def test_ranking_keeps_all_numeric_fields_without_routine_notes(monkeypatch):
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.services.rivens.riven_name",
        lambda compatibility, item_type: compatibility or item_type,
    )
    data = [
        RivenRecord(
            itemType="rifle",
            compatibility="武器甲",
            rerolled=False,
            avg=30,
            median=25,
            min=10,
            max=50,
            pop=10,
        )
    ]
    snapshot = RivenSnapshot(
        data=data, source="fixture", source_updated_at=datetime.now(timezone.utc)
    )
    service = RivenService(SimpleNamespace(fetch=AsyncMock(return_value=snapshot)))
    card = await service.ranking()
    assert card.notes == []
    assert card.sections[0].title == "PC 周成交 · 白金"
    assert card.sections[0].columns == ["排名", "武器", "中位价↓", "均价", "热度（相对）"]
    assert card.sections[0].rows == [["1", "武器甲", "25", "30", "10"]]
    assert card.text().count("未洗") == 1
    assert "第 1/1 页" in card.text()
    service.provider.fetch.return_value = snapshot.model_copy(update={"skipped_records": 2})
    assert "已跳过 2 条格式异常的记录。" in (await service.ranking()).notes


def test_ranking_preview_alias_matches_compact_reply():
    from nonebot_plugin_aawarframe.rendering.preview_data import get_preview_card

    card = get_preview_card("riven_ranking")
    assert card.title == "未洗紫卡中位价排行"
    assert card.notes == []
    assert card.page_number == 1 and card.total_pages == 12
    assert len(card.sections[0].rows) == 10
    assert card.sections[0].columns == ["排名", "武器", "中位价↓", "均价", "热度（相对）"]
