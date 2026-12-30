"""Maintainer-confirmed nickname regressions: translation, identity and WM."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nonebot_plugin_aawarframe.commands import router
from nonebot_plugin_aawarframe.commands.control import Control
from nonebot_plugin_aawarframe.grq import GameResourceQuery, configure_grq
from nonebot_plugin_aawarframe.grq.warframe_aliases import (
    confirmed_warframe_aliases,
    warframe_aliases_by_id,
)
from nonebot_plugin_aawarframe.models.common import Snapshot
from nonebot_plugin_aawarframe.models.errors import UserInputError
from nonebot_plugin_aawarframe.models.market import Item, MarketQuery
from nonebot_plugin_aawarframe.services.market import MarketService
from nonebot_plugin_aawarframe.services.translation import translate_item


@pytest.fixture(scope="module")
def registry(tmp_path_factory, test_assets_root):
    from nonebot_plugin_aawarframe.localization.resources import configure_resources

    if test_assets_root is not None:
        configure_resources(test_assets_root)
    db = GameResourceQuery(tmp_path_factory.mktemp("warframe-aliases") / "registry.sqlite3")
    configure_grq(db)
    yield db
    configure_grq(None)
    db.close()


def test_confirmed_list_exact_base_and_existing_prime_versions(registry):
    pairs = confirmed_warframe_aliases()
    assert len(pairs) == 66 and len({name for _, name in pairs}) == 62
    # These potentially ambiguous community terms were expressly confirmed by
    # the maintainer. Never substitute an older community nickname list.
    assert dict(pairs)["猫甲"] == "Khora"
    assert dict(pairs)["冰男"] == "Frost"
    assert dict(pairs)["电男"] == "Volt"
    assert dict(pairs)["冰妹"] == "Narin"
    for alias, english in pairs:
        result = registry.search("Items", alias)
        assert result.exact and result.resource.names["en"] == english, alias
        assert result.resource.metadata["category"] == "Warframes"
        assert translate_item(alias) == english, alias
        # Existing exact official-English Market projections must also be
        # reachable from the new confirmed nickname, at the same priority.
        market = registry.search_market(english)
        if market.exact:
            alias_market = registry.search_market(alias)
            assert alias_market.exact
            assert {r.id for r in alias_market.candidates} == {r.id for r in market.candidates}
        prime = registry.search("Items", english + " Prime")
        if prime.exact and prime.resource and prime.resource.metadata.get("isPrime"):
            for styled in (alias + "P", alias + " p", alias + " Prime"):
                candidate = registry.search("Items", styled)
                assert candidate.exact and candidate.resource.id == prime.resource.id, styled
                assert translate_item(styled) == english + " Prime"
            prime_market = registry.search_market(english + " Prime")
            if prime_market.exact:
                assert {r.id for r in registry.search_market(alias + "P").candidates} == {
                    r.id for r in prime_market.candidates
                }
    # User aliases are index-only: no mutation of the user-owned alias table.
    assert registry.db.execute("SELECT COUNT(*) FROM aliases").fetchone()[0] == 0


def test_prime_only_from_unique_verified_variant():
    result = warframe_aliases_by_id(
        [
            ("saryn", "Saryn", False),
            ("saryn_prime", "Saryn Prime", True),
            ("fake_nova", "Nova Prime", False),
            ("nova", "Nova", False),
            ("frost1", "Frost", False),
            ("frost2", "Frost", False),
        ]
    )
    assert result["saryn"] == ("毒妈",)
    assert {"毒妈P", "毒妈 Prime"} == set(result["saryn_prime"])
    assert result["nova"] == ("诺娃",)
    assert "fake_nova" not in result and "frost1" not in result


def test_market_short_names_return_verified_product_and_never_fuzzy_fallback(registry):
    for alias, slug in (
        ("毒妈", "saryn_prime_set"),
        ("毒妈P", "saryn_prime_set"),
        ("冰男", "frost_prime_set"),
        ("电男", "volt_prime_set"),
        ("诺娃", "nova_prime_set"),
        ("猴子", "wukong_prime_set"),
        ("DJ", "octavia_prime_set"),
    ):
        result = registry.search_market(alias)
        assert result.exact and result.resource.identifiers["market.slug"] == slug
    frost = registry.search_market("冰男").resource.id
    # Even if the active market catalogue contains other frames, a nickname
    # whose verified product is not available must not produce fuzzy hits.
    assert registry.search_market("毒妈", {frost}).status == "not_found"
    assert registry.search_market("毒妈P", {frost}).status == "not_found"
    assert registry.search_market("毒妈 Prime", {frost}).status == "not_found"


async def test_real_translation_command_and_wm_resolver_after_catalog_sync(registry, monkeypatch):
    control = Control()
    monkeypatch.setattr(router, "get_runtime", lambda: SimpleNamespace(grq=registry))
    for alias, expected in (
        ("毒妈", "Saryn"),
        ("毒妈P", "Saryn Prime"),
        ("09", "Cyte-09"),
        ("DJ", "Octavia"),
    ):
        route = control.route("翻译 " + alias, {""}, "abc")
        message = await router.dispatch(*route)
        assert message.extract_plain_text() == expected
    # Exercise the actual ItemResolver → registry.sync_market → MarketService
    # entry. Use observed package identities, not a guessed slug-to-game path.
    target = registry.search_market("毒妈").resource
    item = Item(
        id="test-saryn-set",
        slug=target.identifiers["market.slug"],
        gameRef=target.identifiers["game.ref"],
        i18n={"en": {"name": "Saryn Prime Set"}},
    )
    provider = SimpleNamespace(
        catalog=AsyncMock(return_value=Snapshot(data=[item], source="fixture")),
        item=AsyncMock(return_value=Snapshot(data=item, source="fixture")),
    )
    service = MarketService(provider)
    for alias in ("毒妈", "毒妈P", "毒妈 Prime"):
        _, result, _ = await service.resolve_item(MarketQuery(name=alias))
        assert result.data.slug == "saryn_prime_set"
        provider.item.assert_awaited_with("saryn_prime_set")
    with pytest.raises(UserInputError, match="未找到匹配物品"):
        await service.resolve_item(MarketQuery(name="冰男"))
    assert not registry.db.execute("SELECT 1 FROM aliases LIMIT 1").fetchone()
    assert "毒妈" not in registry._base[registry.search("Items", "毒妈").resource.id].aliases
