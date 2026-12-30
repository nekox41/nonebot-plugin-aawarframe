"""Blueprint labels are derived from exact inventory IDs, never translated by resemblance."""

from types import SimpleNamespace

from nonebot_plugin_aawarframe.grq import Resource
from nonebot_plugin_aawarframe.localization.relics import (
    RelicIndex,
    blueprint_product,
    relic_reward_name,
)
from nonebot_plugin_aawarframe.models.relics import RelicReference
from nonebot_plugin_aawarframe.services.relics import RelicService


def test_component_blueprints_localize_but_keep_ref_slug_and_quantities(monkeypatch):
    ref = "/Lotus/Types/Recipes/SomePrimeHelmetBlueprint"
    component = Resource(
        id="component",
        names={"en": "Saryn Prime Neuroptics", "zh-hans": "Saryn Prime头部神经光元"},
    )
    store = {ref.removesuffix("Blueprint") + "Component": component}
    grq = SimpleNamespace(get=lambda domain, key, kind: store.get(key))
    monkeypatch.setattr("nonebot_plugin_aawarframe.localization.relics.get_grq", lambda: grq)
    item = {
        "name": "Saryn Prime Neuroptics Blueprint",
        "uniqueName": ref,
        "warframeMarket": {"urlName": "saryn_prime_neuroptics_blueprint"},
    }
    reward = RelicIndex().rewards({"qualities": {"Intact": [{"chance": 11, "item": item}]}})[0]
    assert reward.name == "Saryn Prime头部神经光元 蓝图"
    assert reward.ref == ref and reward.slug == "saryn_prime_neuroptics_blueprint"
    assert reward.quantity == 1 and reward.chances == [11, None, None, None]


def test_recipe_product_requires_corroborated_name_and_unambiguous_parent():
    forma = Resource(id="forma", names={"en": "Forma", "zh-hans": "Forma"})
    other = Resource(id="other", names={"en": "Forma Carrier", "zh-hans": "其他物品"})
    recipe = Resource(
        id="recipe",
        names={"en": "Forma Blueprint"},
        metadata={"parentUniqueNames": ["wrong", "forma"]},
    )
    store = {"wrong": other, "forma": forma}
    grq = SimpleNamespace(get=lambda domain, key, kind: store.get(key))
    ref = "/Lotus/Types/Recipes/Components/FormaBlueprint"
    assert relic_reward_name(grq, ref, "Forma Blueprint", recipe) == "Forma 蓝图"
    recipe_zh = recipe.model_copy(update={"names": {"zh-hans": "目录内的自定义中文名"}})
    assert relic_reward_name(grq, ref, "Forma Blueprint", recipe_zh) == "目录内的自定义中文名"

    store["second"] = forma.model_copy(update={"id": "different-product"})
    recipe.metadata["parentUniqueNames"].append("second")
    assert blueprint_product(grq, ref, recipe=recipe) is None
    assert relic_reward_name(grq, ref, "Forma Blueprint", recipe) == "Forma Blueprint"
    assert relic_reward_name(grq, "not-a-blueprint", "Unknown", None) == "Unknown"


def test_parts_display_preserves_blueprint_identity_and_real_relic_source(monkeypatch):
    recipe_ref = "/Lotus/Types/Recipes/SarynPrimeHelmetBlueprint"
    component_ref = recipe_ref.removesuffix("Blueprint") + "Component"
    component = Resource(
        id=component_ref,
        identifiers={"game.ref": component_ref},
        names={"en": "Saryn Prime Neuroptics", "zh-hans": "Saryn Prime头部神经光元"},
    )
    grq = SimpleNamespace(get=lambda domain, key, kind: component if key == component_ref else None)
    monkeypatch.setattr("nonebot_plugin_aawarframe.services.relics.get_grq", lambda: grq)
    source = RelicReference(name="古纪 A1", rarity="uncommon", vaulted=True)
    service = RelicService(None)
    service.index = SimpleNamespace(
        item=lambda query: component,
        canonical=lambda ref: "reward-key",
        reward_items={
            "reward-key": {"name": "Saryn Prime Neuroptics Blueprint", "uniqueName": recipe_ref}
        },
        reverse={"reward-key": {"litha1": source}},
        relics={"litha1": {"code": "A1", "era": 0}},
    )
    card = service.part_card("Saryn Prime头部神经光元")
    part = card.parts_board.parts[0]
    assert part.name == "Saryn Prime头部神经光元 蓝图"
    assert part.quantity == 1 and part.relics == [source]
    assert card.art_keys == {part.name: recipe_ref}


def test_non_relic_crafting_recipe_uses_catalog_parent_name(monkeypatch):
    parent_ref = "/Lotus/Types/Items/MiscItems/OrokinCell"
    recipe_ref = "/Lotus/Types/Recipes/Components/OrokinCellResourceBlueprint"
    parent = Resource(id=parent_ref, names={"en": "Orokin Cell", "zh-hans": "奥罗金电池"})
    recipe = Resource(
        id=recipe_ref,
        names={"en": "Orokin Cell Blueprint"},
        metadata={"category": "Components", "parentUniqueNames": [parent_ref]},
    )
    store = {parent_ref: parent, recipe_ref: recipe}
    grq = SimpleNamespace(get=lambda domain, key, kind: store.get(key))
    monkeypatch.setattr("nonebot_plugin_aawarframe.services.relics.get_grq", lambda: grq)
    service = RelicService(None)
    service.index = SimpleNamespace(
        item=lambda query: recipe, canonical=lambda ref: ref, reverse={}
    )
    card = service.part_card("奥罗金电池 蓝图")
    assert card.parts_board.parts[0].name == "奥罗金电池 蓝图"
    assert card.parts_board.parts[0].relics == []
    assert card.art_keys == {"奥罗金电池 蓝图": recipe_ref}
