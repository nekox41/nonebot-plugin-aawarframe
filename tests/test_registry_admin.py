# 作用：验证统一物品目录、交易筛选、JSON 映射迁移和简化后的别名接口。
# 编写日期：2026-11-13
# 作者：Aameow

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


def test_unified_items_and_shared_aliases(grq):
    assert "Market" not in grq.domains
    assert len(grq.domains["Items"].resources) >= 20000
    assert len(grq.market_index.resources) == 3893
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
    braton = {grq.get("Items", item).names.get("en", "").casefold()
              for item in grq.item_family("braton")}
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


async def test_wiki_preserves_base_item_and_unknown_input(grq):
    configure_grq(grq)
    provider = SimpleNamespace(
        search=AsyncMock(return_value=Snapshot(data=OpenSearchResponse.model_validate(["毒妈", ["毒妈"], ["简介"], ["https://warframe.huijiwiki.com/wiki/test"]]).to_result(), source="test"))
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
        "item_catalog", "item_aliases", "item_overrides", "catalog_meta", "settings",
        "items", "aliases", "market_products", "market_aliases",
    }


async def test_alias_api_is_accessible_without_login_and_removed_admin_endpoints(grq):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=create_app(SimpleNamespace(grq=grq))
        ),
        base_url="http://127.0.0.1",
    ) as client:
        favicon = await client.get("/favicon.svg")
        assert favicon.status_code == 200
        assert favicon.headers["content-type"].startswith("image/svg+xml")
        assert "<svg" in favicon.text and "Aa Warframe" in favicon.text
        result = (await client.get("/api/items", params={"q": "伯斯顿"})).json()
        assert any(r["id"] == BURSTON for r in result["items"])
        payload = {"item_id": BURSTON, "alias": "页面选择物品别名"}
        assert (await client.post("/api/aliases", json=payload)).status_code == 200
        assert any(
            r["alias"] == payload["alias"]
            for r in (await client.get("/api/aliases")).json()["items"]
        )
        assert (await client.request("DELETE", "/api/aliases", json=payload)).status_code == 200
        dashboard = (await client.get("/api/status")).json()
        assert dashboard["ok"] and dashboard["resource_count"] >= 20000
        assert dashboard["alias_count"] >= 0
        assert any(item["name"] == "Market" for item in dashboard["resources"])
        assert (await client.get("/api/previews")).json()["items"]
        assert (await client.post("/api/previews", json={"template": "unknown"})).status_code == 404
        for endpoint in ("domains", "resources", "settings", "review", "export"):
            assert (await client.get("/api/" + endpoint)).status_code == 404
        policy = (await client.get("/")).headers["content-security-policy"]
        assert "img-src 'self' data:" in policy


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


def test_preview_catalog_has_fixed_complete_cards():
    from pathlib import Path

    from nonebot_plugin_aawarframe.admin.server import PREVIEW_CATALOG
    from nonebot_plugin_aawarframe.rendering.preview_data import get_preview_card
    from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer

    features = {item[0] for item in PREVIEW_CATALOG}
    assert len(features) == 23
    cards = {feature: get_preview_card(feature) for feature in features}
    assert len({card.title for card in cards.values()}) == len(features)
    assert all(card.source.startswith("AaWarframe") for card in cards.values())

    renderer = CardRenderer()
    for feature, card in cards.items():
        source = renderer.template_source(card)
        rendered = renderer.html(card)
        assert "<!doctype html>" in source.lower(), feature
        assert "{% extends" not in source and "{% block " not in source, feature
        assert "<html" in rendered.lower() and "<style>" in rendered, feature
        assert renderer._feature_name(card) == feature, feature


async def test_preview_api_uses_fixed_card_and_returns_three_render_stages(grq, tmp_path):
    from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer

    renderer = CardRenderer()
    renderer.render = AsyncMock(return_value=[b"webp-preview"])
    app = create_app(
        SimpleNamespace(
            grq=grq,
            renderer=renderer,
            config=SimpleNamespace(aawarframe_cache_dir=tmp_path / "cache"),
        ),
        tmp_path / "admin" / "overrides",
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
        response = await client.post("/api/previews", json={"template": "sortie"})
        assert response.status_code == 200
        data = response.json()
        assert "<!doctype html>" in data["raw_template"].lower()
        assert "{% extends" not in data["raw_template"]
        assert "突击首领" in data["rendered_html"]
        assert "<style>" in data["rendered_html"]
        assert data["html_template"] == "sortie/default.html"
        assert data["images"] == ["d2VicC1wcmV2aWV3"]
        renderer.render.assert_awaited_once()
    await renderer.close()


async def test_feature_template_api_edits_only_selected_feature(grq, tmp_path):
    from nonebot_plugin_aawarframe.rendering.preview_data import get_preview_card
    from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer

    renderer = CardRenderer()
    override_dir = tmp_path / "admin" / "overrides"
    runtime = SimpleNamespace(
        grq=grq,
        renderer=renderer,
        config=SimpleNamespace(aawarframe_cache_dir=tmp_path / "cache"),
    )
    app = create_app(runtime, override_dir)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        # 每个功能只读取自己的完整模板。
        original = await client.get(
            "/api/previews/template",
            params={"feature": "cycles", "template": "default.html"},
        )
        assert original.status_code == 200
        data = original.json()
        assert data["feature"] == "cycles"
        assert "<!doctype html>" in data["content"].lower()
        assert data["revision"]

        # 保存必须携带当前 revision，且模板只能属于当前功能目录。
        edited = data["content"] + "\\n<!-- cycles-template-test -->"
        saved = await client.put(
            "/api/previews/template",
            json={
                "feature": "cycles",
                "template": "default.html",
                "content": edited,
                "revision": data["revision"],
            },
        )
        assert saved.status_code == 200
        assert "cycles-template-test" in renderer.html(get_preview_card("cycles"))
        assert "cycles-template-test" not in renderer.html(get_preview_card("fissures"))

        stale = await client.put(
            "/api/previews/template",
            json={
                "feature": "cycles",
                "template": "default.html",
                "content": edited,
                "revision": data["revision"],
            },
        )
        assert stale.status_code == 409

        # 新模板创建在功能目录下，并可被该功能选择。
        created = await client.post(
            "/api/previews/template",
            json={
                "feature": "cycles",
                "template": "compact.html",
                "content": "<!doctype html><html><head><style>body{color:rgb(1,2,3)}</style></head><body>{{ card.title }}</body></html>",
            },
        )
        assert created.status_code == 200
        options = (await client.get("/api/previews")).json()["html_options"]
        assert any(item["id"] == "cycles/compact.html" for item in options["cycles"])
        assert not any(item["id"] == "cycles/compact.html" for item in options["fissures"])

        selected = await client.put(
            "/api/previews/selection",
            json={"feature": "cycles", "html_template": "cycles/compact.html"},
        )
        assert selected.status_code == 200
        assert renderer._template_name(get_preview_card("cycles")) == "cycles/compact.html"

        # 不允许跨目录路径或覆盖不存在的模板。
        traversal = await client.post(
            "/api/previews/template",
            json={
                "feature": "cycles",
                "template": "../fissures/evil.html",
                "content": "<html></html>",
            },
        )
        assert traversal.status_code == 422

    await renderer.close()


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
