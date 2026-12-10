# 作用：验证统一物品目录、交易筛选与 JSON 映射迁移。
# 编写日期：2026-11-13
# 作者：Aameow

import gzip
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from nonebot_plugin_aawarframe.admin.server import create_app
from nonebot_plugin_aawarframe.grq import GameResourceQuery, configure_grq
from nonebot_plugin_aawarframe.models.common import Snapshot
from nonebot_plugin_aawarframe.models.wiki import OpenSearchResponse
from nonebot_plugin_aawarframe.services.wiki import WikiService

BURSTON = "/Lotus/Weapons/Tenno/Rifle/BurstRifle"


@pytest.fixture(scope="module")
def grq(tmp_path_factory, test_assets_root):
    from nonebot_plugin_aawarframe.localization.resources import configure_resources

    if test_assets_root is not None:
        configure_resources(test_assets_root)
    query = GameResourceQuery(tmp_path_factory.mktemp("unified") / "registry.sqlite3")
    yield query
    query.close()
    configure_grq(None)


def test_unified_items_and_shared_aliases(grq, test_assets_root):
    assert "Market" not in grq.domains
    assert len(grq.domains["Items"].resources) >= 20000
    indexed_slugs = {
        resource.identifiers["market.slug"] for resource in grq.market_index.resources.values()
    }
    assert len(indexed_slugs) == len(grq.market_index.resources)
    with gzip.open(test_assets_root / "grq/market.json.gz", "rt", encoding="utf-8") as source:
        catalog = json.load(source)["resources"]
    assert indexed_slugs == {row["identifiers"]["market.slug"] for row in catalog}
    saryn = grq.search("Items", "Saryn").resource
    assert not saryn.metadata.get("market_tradable")
    grq.add_alias(saryn.id, "毒妈")
    assert grq.search("Items", "毒妈").resource.id == saryn.id
    product = grq.search_market("毒妈").resource
    assert product.identifiers["market.slug"] == "saryn_prime_set"
    assert product.metadata["market_tradable"]
    assert grq.get("Items", "saryn_prime_set", "market.slug").id == product.id
    burston = {grq.get("Items", item).names.get("en") for item in grq.item_family("burston")}
    assert {"Burston", "Burston Prime"} <= burston
    braton = {
        grq.get("Items", item).names.get("en", "").casefold() for item in grq.item_family("braton")
    }
    assert {"braton", "braton prime", "mk1-braton"} <= braton
    grq.add_alias(BURSTON, "统一武器别名")
    assert grq.search("Riven", "统一武器别名").resource.id == "burston"
    assert (
        grq.search_market("统一武器别名").resource.identifiers["market.slug"] == "burston_prime_set"
    )
    with pytest.raises(ValueError, match="其他物品"):
        grq.add_alias(BURSTON, "毒妈")
    grq.delete_alias(BURSTON, "统一武器别名")
    assert "统一武器别名" not in grq.market_index.names
    assert "统一武器别名" not in grq.domains["Riven"].names


async def test_translate_item_command(grq, monkeypatch):
    from nonebot_plugin_aawarframe.admin.control import Control
    from nonebot_plugin_aawarframe.commands import router

    control = Control(grq)
    monkeypatch.setattr(router, "get_runtime", lambda: SimpleNamespace(grq=grq))
    for query, expected in (
        ("魔导修复", "Magus Repair"),
        ("魔导修", "Magus Repair"),
        ("MagusRepair", "魔导修复"),
        ("MagusRepar", "魔导修复"),
        ("Nano Spores", "纳米孢子"),
        ("magus repair", "魔导修复"),
    ):
        route = control.route(f"翻译 {query}", {"/"}, "123")
        assert route == ("translate", query)
        message = await router.dispatch(*route)
        assert message.extract_plain_text() == expected

    unknown = await router.dispatch("translate", "not-a-warframe-item")
    assert "未找到" in unknown.extract_plain_text()


async def test_wiki_preserves_base_item_and_unknown_input(grq):
    configure_grq(grq)
    provider = SimpleNamespace(
        search=AsyncMock(
            return_value=Snapshot(
                data=OpenSearchResponse.model_validate(
                    ["毒妈", ["毒妈"], ["简介"], ["https://warframe.huijiwiki.com/wiki/test"]]
                ).to_result(),
                source="test",
            )
        )
    )
    service = WikiService(provider)
    try:
        await service.search("毒妈")
        provider.search.assert_awaited_with("毒妈")
        await service.search("未知资料XYZ")
        provider.search.assert_awaited_with("未知资料XYZ")
    finally:
        service.close()


def test_json_mappings_and_queries_use_no_sql(grq):
    queries = []
    grq.db.set_trace_callback(queries.append)
    table = "/Lotus/Types/Game/MissionDecks/DeimosMissionRewards/TierATableARewards"
    assert len(grq.mapping("bounty_drops.json")[table]) == 4
    assert grq.get("Node", "SolNode1")
    assert grq.mapping("earth_bounty_locations.json")["locations"][0]["Jobs"][0]["name"]
    assert grq.get("Riven", "boar").metadata["weapon_type"] == "shotgun"
    grq.search_market("毒妈")
    grq.search("Items", "伯斯顿")
    grq.db.set_trace_callback(None)
    assert queries == []
    tables = {r[0] for r in grq.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {
        "item_catalog",
        "item_aliases",
        "item_overrides",
        "catalog_meta",
        "settings",
        "items",
        "aliases",
        "market_products",
        "market_aliases",
    }


async def test_removed_admin_features_are_not_exposed(grq):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(SimpleNamespace(grq=grq))),
        base_url="http://127.0.0.1",
    ) as client:
        dashboard = (await client.get("/api/status")).json()
        assert dashboard["ok"] and dashboard["resource_count"] >= 20000
        assert any(item["name"] == "Market" for item in dashboard["resources"])
        subscriptions = await client.get("/api/subscriptions")
        assert subscriptions.status_code == 200
        assert subscriptions.json() == {"items": [], "total": 0}
        for endpoint in (
            "items",
            "aliases",
            "arbitration/nodes",
            "previews",
            "previews/capture",
            "previews/template",
            "control",
            "editor/files",
            "editor/file",
            "editor/schema",
        ):
            assert (await client.get("/api/" + endpoint)).status_code == 404
        assert "img-src 'self' data:" in (await client.get("/")).headers["content-security-policy"]


def test_old_aliases_and_mapping_changes_are_preserved(grq, tmp_path):
    path = tmp_path / "registry.sqlite3"
    saryn = grq.search("Items", "Saryn").resource
    node = grq.get("Node", "SolNode1")
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE grq_resources(domain TEXT,id TEXT,source TEXT,payload TEXT,version TEXT,updated_at TEXT);
        CREATE TABLE grq_overrides(domain TEXT,id TEXT,patch TEXT,revision INTEGER);
        CREATE TABLE grq_aliases(domain TEXT,id TEXT,name TEXT,enabled INTEGER);
    """)
    db.executemany(
        "INSERT INTO grq_resources VALUES(?,?,?,?,?,?)",
        [
            ("Items", saryn.id, "wfcd", saryn.model_dump_json(), "old", "2026-11-13"),
            (
                "Node",
                node.id,
                "json:ExportRegions_zh.json",
                node.model_dump_json(),
                "old",
                "2026-11-13",
            ),
        ],
    )
    db.execute(
        "INSERT INTO grq_overrides VALUES(?,?,?,1)",
        ("Node", node.id, json.dumps({"names": {"zh-hans": "人工节点名称"}})),
    )
    db.execute("INSERT INTO grq_aliases VALUES(?,?,?,1)", ("Items", saryn.id, "迁移后的毒妈"))
    db.commit()
    db.close()
    query = GameResourceQuery(path)
    assert (
        query.search_market("迁移后的毒妈").resource.identifiers["market.slug"] == "saryn_prime_set"
    )
    assert query.get("Node", node.id).name() == "人工节点名称"
    assert (
        json.loads((tmp_path / "mappings/ExportRegions_zh.json").read_text())[node.id]["name"]
        == "人工节点名称"
    )
    assert path.with_name("registry.pre-unified-items.sqlite3").exists()
    query.close()


async def test_admin_webui_mounts_on_plain_http(grq, tmp_path):
    from fastapi import FastAPI

    from nonebot_plugin_aawarframe.admin.server import register_webui

    driver = SimpleNamespace(
        type="fastapi",
        server_app=FastAPI(),
        config=SimpleNamespace(host="127.0.0.1", port=8087),
    )
    runtime = SimpleNamespace(
        grq=grq,
        renderer=None,
        config=SimpleNamespace(aawarframe_cache_dir=tmp_path),
    )

    register_webui(driver, runtime)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=driver.server_app),
        base_url="http://127.0.0.1:8087",
    ) as client:
        response = await client.get("/aawarframe/")

    assert response.status_code == 200
    assert "Aa Warframe" in response.text


def test_multi_setting_write_is_atomic_on_revision_conflict(grq):
    assert grq.write_setting("atomic_test_a", {"value": 1}, 0) == 1

    with pytest.raises(ValueError, match="配置已修改"):
        grq.write_settings(
            {
                "atomic_test_a": {"value": 2},
                "atomic_test_b": {"value": 3},
            },
            {"atomic_test_a": 0, "atomic_test_b": 0},
        )

    assert grq.read_setting("atomic_test_a", None) == ({"value": 1}, 1)
    assert grq.read_setting("atomic_test_b", None) == (None, 0)
