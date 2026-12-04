"""Persistent Wiki page-index and local fuzzy-search behavior."""

import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nonebot_plugin_aawarframe.models.wiki import OpenSearchResponse
from nonebot_plugin_aawarframe.services.wiki import WikiService


def reply(keyword, title, description="页面描述", url=None):
    return OpenSearchResponse.model_validate([
        keyword,
        [title],
        [description],
        [url or "https://warframe.huijiwiki.com/wiki/" + title],
    ]).to_result()


@pytest.mark.asyncio
async def test_raw_wiki_keywords_are_not_rewritten_to_game_item_names(tmp_path):
    provider = SimpleNamespace(search=AsyncMock(side_effect=lambda q: SimpleNamespace(
        data=reply(q, q),
    )))
    service = WikiService(provider, tmp_path / "wiki.sqlite3")
    try:
        for key in ("预言神密", "赋能消磁", "卓越者"):
            assert (await service.search(key)).entries[0].title == key
        assert [call.args[0] for call in provider.search.await_args_list] == [
            "预言神密", "赋能消磁", "卓越者",
        ]
    finally:
        service.close()


@pytest.mark.asyncio
async def test_cache_survives_restart_and_reuses_pages_without_keyword_table(tmp_path):
    path = tmp_path / "wiki.sqlite3"
    raw = OpenSearchResponse.model_validate([
        "伯斯顿", ["伯斯顿", "伯斯顿Prime", "伯斯顿灵化之源"],
        ["a", "b", "c"],
        [
            "https://warframe.huijiwiki.com/wiki/a",
            "https://warframe.huijiwiki.com/wiki/b",
            "https://warframe.huijiwiki.com/wiki/c",
        ],
    ]).to_result()
    provider = SimpleNamespace(search=AsyncMock(return_value=SimpleNamespace(data=raw)))
    first = WikiService(provider, path)
    assert len((await first.search("未命中种子词")).entries) == 3
    first.close()

    second = WikiService(provider, path)
    try:
        result = await second.search("伯斯顿")
        assert result.entries[0].title == "伯斯顿"
        assert {entry.title for entry in result.entries} == {
            "伯斯顿", "伯斯顿Prime", "伯斯顿灵化之源",
        }
        assert provider.search.await_count == 1
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT COUNT(*) FROM wiki_pages").fetchone()[0] == 3
            assert db.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='wiki_keys'"
            ).fetchone()[0] == 0
    finally:
        second.close()


@pytest.mark.asyncio
async def test_local_search_prefers_exact_then_prefix_then_contains(tmp_path):
    pages = OpenSearchResponse.model_validate([
        "seed",
        ["Prime伯斯顿", "伯斯顿灵化之源", "伯斯顿"],
        ["d", "c", "a"],
        [
            "https://warframe.huijiwiki.com/wiki/d",
            "https://warframe.huijiwiki.com/wiki/c",
            "https://warframe.huijiwiki.com/wiki/a",
        ],
    ]).to_result()
    provider = SimpleNamespace(search=AsyncMock(return_value=SimpleNamespace(data=pages)))
    service = WikiService(provider, tmp_path / "wiki.sqlite3")
    try:
        await service.search("seed")
        result = await service.search("伯斯顿")
        assert [entry.title for entry in result.entries] == [
            "伯斯顿", "伯斯顿灵化之源", "Prime伯斯顿",
        ]
        provider.search.assert_awaited_once_with("seed")
    finally:
        service.close()


@pytest.mark.asyncio
async def test_like_wildcards_are_treated_as_literal_characters(tmp_path):
    pages = OpenSearchResponse.model_validate([
        "seed",
        ["100% Damage", "100x Damage", "100_Ammo"],
        ["a", "b", "c"],
        [
            "https://warframe.huijiwiki.com/wiki/a",
            "https://warframe.huijiwiki.com/wiki/b",
            "https://warframe.huijiwiki.com/wiki/c",
        ],
    ]).to_result()
    provider = SimpleNamespace(search=AsyncMock(return_value=SimpleNamespace(data=pages)))
    service = WikiService(provider, tmp_path / "wiki.sqlite3")
    try:
        await service.search("seed")
        percent = await service.search("100%")
        underscore = await service.search("100_")
        assert [entry.title for entry in percent.entries] == ["100% Damage"]
        assert [entry.title for entry in underscore.entries] == ["100_Ammo"]
        provider.search.assert_awaited_once_with("seed")
    finally:
        service.close()


@pytest.mark.asyncio
async def test_same_page_url_is_updated_instead_of_duplicated(tmp_path):
    url = "https://warframe.huijiwiki.com/wiki/shared"
    provider = SimpleNamespace(search=AsyncMock(side_effect=[
        SimpleNamespace(data=reply("seed-one", "共享页面", "旧描述", url)),
        SimpleNamespace(data=reply("seed-two", "共享页面", "新描述", url)),
    ]))
    path = tmp_path / "wiki.sqlite3"
    service = WikiService(provider, path)
    try:
        await service.search("seed-one")
        await service.search("seed-two")
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT COUNT(*) FROM wiki_pages").fetchone()[0] == 1
            assert db.execute(
                "SELECT page_description FROM wiki_pages WHERE page_url = ?", (url,)
            ).fetchone()[0] == "新描述"
    finally:
        service.close()


@pytest.mark.asyncio
async def test_empty_results_and_upstream_errors_are_not_saved(tmp_path):
    path = tmp_path / "wiki.sqlite3"
    blank = OpenSearchResponse.model_validate(["不存在", [], [], []]).to_result()
    provider = SimpleNamespace(search=AsyncMock(return_value=SimpleNamespace(data=blank)))
    service = WikiService(provider, path)
    try:
        await service.search("不存在")
        await service.search("不存在")
        assert provider.search.await_count == 2
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT COUNT(*) FROM wiki_pages").fetchone()[0] == 0
        provider.search.side_effect = OSError("Wiki unavailable")
        with pytest.raises(OSError):
            await service.search("错误关键词")
    finally:
        service.close()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM wiki_pages").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_legacy_keyword_table_is_removed_without_losing_pages(tmp_path):
    path = tmp_path / "wiki.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript(
            """
            CREATE TABLE wiki_pages (
                id INTEGER PRIMARY KEY,
                page_name TEXT NOT NULL,
                page_description TEXT NOT NULL,
                page_url TEXT NOT NULL UNIQUE
            );
            CREATE TABLE wiki_keys (
                keyword TEXT NOT NULL,
                page_id INTEGER NOT NULL REFERENCES wiki_pages(id),
                position INTEGER NOT NULL,
                PRIMARY KEY (keyword, position)
            );
            INSERT INTO wiki_pages(page_name, page_description, page_url)
            VALUES ('伯斯顿', '旧缓存', 'https://warframe.huijiwiki.com/wiki/a');
            INSERT INTO wiki_keys(keyword, page_id, position) VALUES ('伯斯顿', 1, 0);
            """
        )
    provider = SimpleNamespace(search=AsyncMock())
    service = WikiService(provider, path)
    try:
        result = await service.search("伯斯顿")
        assert result.entries[0].title == "伯斯顿"
        provider.search.assert_not_awaited()
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT COUNT(*) FROM wiki_pages").fetchone()[0] == 1
            assert db.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='wiki_keys'"
            ).fetchone()[0] == 0
    finally:
        service.close()
