"""Capture the real Card inputs used by the WebUI rendering templates."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from ..commands.parsing import help_command_names
from ..localization.riven_attributes import attributes
from ..models.common import Card
from ..models.market import MarketQuery
from ..models.riven_market import RivenMarketQuery
from .preview_data import FISSURE_PREVIEW_MODES


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _card_payload(runtime, feature: str, card: Card, arguments: str = "") -> dict:
    renderer = runtime.renderer
    context = renderer.template_context(card)
    renderer_input = card.model_dump(mode="json", by_alias=True)
    vm = context.get("vm")
    template_context = {
        "card": renderer_input,
        "vm": vm.model_dump(mode="json", by_alias=True) if vm is not None else None,
        "theme": context.get("theme"),
        "market_summary": context.get("market_summary"),
        "page": context.get("page"),
        "total": context.get("total"),
        "trend_charts": [
            [period.model_dump(mode="json"), chart]
            for period, chart in context.get("trend_charts", [])
        ],
    }
    return {
        "schema_version": 1,
        "feature": feature,
        "capture_mode": "live",
        "captured_at": _now(),
        "template": renderer._template_name(card),
        "source": card.source,
        "fetched_at": card.fetched_at.isoformat(),
        "status": card.status.value,
        "stale": card.stale,
        "arguments": arguments,
        "renderer_input": renderer_input,
        "template_context": template_context,
    }


async def capture_live_previews(runtime) -> dict[str, dict]:
    """Fetch each supported feature independently; one upstream failure never aborts the ZIP."""
    jobs = {}

    def add(feature: str, factory, arguments: str = ""):
        jobs[feature] = (factory, arguments)

    def world(feature: str, command: str | None = None):
        query = command or feature
        add(feature, lambda: runtime.world.query(query), query)

    # Real preview exports follow the same parameterized query as chat. These
    # are live values; the fixed offline previews cover deterministic Tau and
    # urgency cases even when the relevant tasks are absent in this rotation.
    fissure_arguments = {
        "all": "裂缝",
        "normal": "裂缝 普通",
        "steel": "裂缝 钢铁",
        "railjack": "裂缝 九重天",
    }
    for feature, mode in FISSURE_PREVIEW_MODES.items():
        add(
            feature,
            lambda view=mode: runtime.world.query("fissures", fissure_mode=view),
            fissure_arguments[mode],
        )

    # Every call below follows the existing command/service data path.
    for feature in (
        "sortie",
        "archon",
        "invasions",
        "nightwave",
        "deep",
        "temporal",
        "bounties",
        "venus_bounties",
        "deimos_bounties",
        "sanctum_bounties",
        "zariman_bounties",
        "hex_bounties",
        "calendar",
        "steel_path",
        "circuit",
        "incarnons",
        "clan",
        "plains",
        "cetus",
        "vallis",
        "cambion",
        "duviri",
    ):
        world(feature)

    # Stable aliases matching the WebUI preview catalog identifiers.
    world("cycles", "plains")
    world("weekly", "steel_path")
    world("archimedea", "deep")
    world("challenge_bounties", "sanctum_bounties")

    add("arbitration", lambda: _arbitration(runtime), "")
    add("void_trader", lambda: runtime.trader.query(), "")
    if hasattr(runtime, "vendors"):
        for name in ("tenet_exchange", "coda_exchange", "acrithis_shop"):
            add(name, lambda feature=name: runtime.vendors.query(feature))
    if hasattr(runtime, "weekly_report"):
        add("weekly_report", runtime.weekly_report.query)

    # Resolve one actual tradable Market catalog entry, then reuse it for
    # orders and sales statistics so the generated files are reproducible.
    market_query = None
    market_selection_error = None
    try:
        catalog = await runtime.market_provider.catalog()
        item = next(
            (entry for entry in catalog.data if entry.slug == "primed_flow" and entry.tradable),
            None,
        )
        item = item or next(
            (entry for entry in catalog.data if entry.tradable and entry.slug), None
        )
        if item is None:
            raise RuntimeError("Warframe Market 目录中没有可交易物品")
        market_query = MarketQuery(name=item.name())
    except Exception as exc:
        market_selection_error = exc

    if market_query is not None:
        add("market", lambda: runtime.market.query(market_query), market_query.name)
        add("trend", lambda: runtime.trend.query(market_query), market_query.name)
    else:
        add("market", lambda: _raise(market_selection_error), "")
        add("trend", lambda: _raise(market_selection_error), "")

    add("parts", lambda: runtime.relics.parts("Saryn Prime"), "Saryn Prime")
    add("relics", lambda: runtime.relics.relic("Lith A1"), "Lith A1")
    add(
        "riven_market",
        lambda: runtime.riven_market.query(RivenMarketQuery(weapon="Braton Prime")),
        "Braton Prime",
    )
    add("riven_values", lambda: _riven_values(runtime), "Braton Prime")
    add("riven_ranking", lambda: runtime.rivens.ranking(1, "median"), "page=1 sort=median")
    add(
        "rolled_riven_ranking",
        lambda: runtime.rivens.ranking(1, "median", rerolled=True),
        "page=1 sort=median",
    )
    add("riven_statistics", lambda: runtime.rivens.statistics("Braton Prime"), "Braton Prime")
    add("attributes", lambda: _attributes_card(), "")
    add("commands", lambda: _commands_card(runtime), "")

    # A genuine OCR result needs a user-provided image; Wiki is plain text,
    # not a Card HTML rendering. Do not fabricate either input.
    skipped = {
        "riven_analysis": "需要用户实际上传的紫卡截图；不能用伪造图片生成真实识别结果。",
        "wiki": "Wiki 搜索返回文本结果，不使用 Card HTML 图片模板。",
        "card": "通用卡片是模板演示组件，没有独立的数据获取功能。",
    }

    semaphore = asyncio.Semaphore(2)

    async def run(feature: str, factory, arguments: str) -> tuple[str, dict]:
        async with semaphore:
            try:
                card = await factory()
                if not isinstance(card, Card):
                    raise TypeError(f"服务返回 {type(card).__name__}，不是 Card")
                # Pydantic serialization and trend-chart generation are synchronous
                # CPU work; do not run them on the event loop.
                payload = await asyncio.to_thread(_card_payload, runtime, feature, card, arguments)
                return feature, payload
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                return feature, {
                    "schema_version": 1,
                    "feature": feature,
                    "capture_mode": "live",
                    "captured_at": _now(),
                    "status": "error",
                    "error": {"type": type(exc).__name__, "message": str(exc)[:500]},
                    "arguments": arguments,
                }

    results = await asyncio.gather(
        *(run(feature, factory, arguments) for feature, (factory, arguments) in jobs.items())
    )
    payloads = dict(results)
    for feature, reason in skipped.items():
        payloads[feature] = {
            "schema_version": 1,
            "feature": feature,
            "capture_mode": "skipped",
            "captured_at": _now(),
            "status": "skipped",
            "reason": reason,
        }
    return payloads


async def _arbitration(runtime) -> Card:
    return runtime.arbitration.query("arbitration")


async def _riven_values(runtime) -> Card:
    return runtime.riven_values.query("Braton Prime")


async def _attributes_card() -> Card:
    rows = [
        (" / ".join([item["short"], *item.get("short_aliases", [])]), item["name"])
        for item in attributes().values()
    ]
    return Card(title="紫卡词条", source="本地词条映射", attribute_rows=rows)


async def _commands_card(runtime) -> Card:
    names = help_command_names(runtime.control.settings.commands)
    return Card(title="帮助", source="当前命令配置", command_names=names)


async def _raise(error):
    raise error
