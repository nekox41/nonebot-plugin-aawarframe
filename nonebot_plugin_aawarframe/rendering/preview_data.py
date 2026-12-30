"""固定的 WebUI 预览数据；不依赖机器人命令、网络请求或运行时缓存。"""

from datetime import datetime, timedelta, timezone

from ..commands.help import directory_hint
from ..models.arbitration import ArbitrationBoard, ArbitrationEntry
from ..models.bounties import BountyDisplay, BountyReward
from ..models.common import (
    Card,
    CycleDisplay,
    FissureDisplay,
    RivenAnalysisEntry,
    Section,
    SubscriptionKind,
    SubscriptionNotice,
)
from ..models.market import MarketBoard, MarketUser, Order
from ..models.operations import InvasionDisplay, OperationBoard, OperationTask
from ..models.relics import PartRelics, PartsBoard, RelicBoard, RelicReference, RelicReward
from ..models.riven_market import RivenListing, RivenMarketBoard
from ..models.riven_values import RivenAttribute, RivenValuesBoard
from ..models.trend import TrendBoard, TrendPeriod, TrendPoint
from ..models.void_trader import TraderBoard, TraderGroup, TraderItem
from .viewmodels import (
    FISSURE_TIERS,
    FissureMode,
    FissureRowViewModel,
    FissuresCard,
    FissureSingleMode,
    FissuresOverviewViewModel,
    FissuresSingleViewModel,
    fissure_group_view,
    fissure_row_view,
)

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
LATER = datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc)

# Preview keys are not separate chat commands. Normal shares the fissures template.
FISSURE_PREVIEW_MODES: dict[str, FissureMode] = {
    "fissures": "all",
    "normal_fissures": "normal",
    "steel_fissures": "steel",
    "railjack_fissures": "railjack",
}


def _card(title: str, **values) -> Card:
    return Card(title=title, source="AaWarframe · WebUI 固定预览数据", fetched_at=NOW, **values)


def _sample_fissure(
    tier: str, node: str, region: str, mission: str, faction: str, minutes: int
) -> tuple[FissureDisplay, FissureRowViewModel]:
    expiry = NOW + timedelta(minutes=minutes)
    item = FissureDisplay(
        tier=FISSURE_TIERS[tier][1],
        tier_key=tier,
        node=node,
        planet=region,
        mission=mission,
        faction=faction,
        remaining=f"{minutes} 分钟",
        remaining_short=f"{minutes // 60:02d}:{minutes % 60:02d}:00"
        if minutes >= 60
        else f"{minutes:02d}:00",
        expiry=expiry,
        urgent=minutes <= 5,
    )
    row = fissure_row_view(item, NOW, activation=expiry - timedelta(minutes=90))
    assert row is not None
    return item, row


def _preview_fissures(mode: FissureMode) -> FissuresCard:
    # Deliberately synthetic and fixed: three urgency bands, both Tau regions,
    # long region names, and an odd number of railjack rows for the 2+1 layout.
    samples: dict[FissureSingleMode, list[tuple[str, str, str, str, str, int]]] = {
        "normal": [
            ("VoidT1", "Hepit", "虚空", "捕获", "堕落者", 6),
            ("VoidT2", "Ares", "火星", "破坏", "克隆尼", 14),
            ("VoidT3", "Everest", "地球", "挖掘", "克隆尼", 75),
            ("VoidT6", "熔城", "熔城", "生存", "Tau", 24),
        ],
        "steel": [
            ("VoidT1", "Ukko", "虚空", "捕获", "堕落者", 12),
            ("VoidT4", "Hydron", "塞德娜", "防御", "克隆尼", 7),
            ("VoidT5", "Taveuni", "赤毒要塞", "生存", "克隆尼", 42),
            ("VoidT6", "佩里塔", "佩里塔", "歼灭", "Tau", 18),
        ],
        "railjack": [
            ("VoidT1", "Sover Strait", "地球比邻星域", "前哨战", "克隆尼", 8),
            ("VoidT2", "Bifrost Echo", "金星比邻星域", "挥发", "科普斯", 20),
            ("VoidT4", "R-9 Cloud", "面纱比邻星域", "奥菲斯", "Sentient", 54),
        ],
    }
    pairs = {
        group_mode: [_sample_fissure(*entry) for entry in entries]
        for group_mode, entries in samples.items()
    }
    groups = {
        group_mode: fissure_group_view(group_mode, [row for _, row in entries])
        for group_mode, entries in pairs.items()
    }
    if mode == "all":
        vm = FissuresOverviewViewModel(
            normal=groups["normal"], steel=groups["steel"], railjack=groups["railjack"]
        )
        items = [item for entries in pairs.values() for item, _ in entries]
        title = "虚空裂缝"
    else:
        vm = FissuresSingleViewModel(mode=mode, group=groups[mode])
        items = [item for item, _ in pairs[mode]]
        title = groups[mode].title
    return FissuresCard(
        title=title,
        source="AaWarframe · WebUI 固定预览数据",
        fetched_at=NOW,
        fissure_mode=mode,
        fissure_items=items,
        item_total=len(items),
        fissures_vm=vm,
    )


def _bounty(index: int = 1, *, challenge: bool = False) -> BountyDisplay:
    return BountyDisplay(
        index=index,
        name="夜灵平原赏金" if not challenge else "钢铁之路挑战",
        kind="常规" if not challenge else "挑战",
        min_level=40 if challenge else 20,
        max_level=60 if challenge else 40,
        stages=5,
        standing=10000,
        mastery=10,
        rotation="A",
        rewards=[
            BountyReward(name="稀有部件蓝图", quantity=1, chances=[0.25, 0.2, 0.15, 0.1, 0.05])
        ],
        task_pools=[["解放营地", "破坏补给"], ["防御无人机", "刺杀目标"]],
        node="希图斯",
        mission="解放营地",
        faction="Grineer",
        objectives=["完成目标并撤离", "保护赏金目标"],
        ally="Konzu",
        chemistry=100,
    )


PREVIEW_CARDS: dict[str, Card] = {
    "vendor_rotations": _card(
        "信条兑换",
        vendor_kind="tenet_exchange",
        rotation_expiry=LATER,
        sections=[
            Section(
                title="",
                columns=["武器", "元素", "加成", "堕落全息密钥"],
                rows=[
                    ["信条·铁晶磁轨炮", "磁力", "36.4%", "40"],
                    ["信条·格里高利", "辐射", "44.9%", "40"],
                ],
            )
        ],
    ),
    "weekly_report": _card(
        "始源星系周报",
        weekly_report=True,
        rotation_expiry=LATER,
        sections=[
            Section(title="执刑官猎杀", rows=[["琥珀执刑官源力石"], ["歼灭 → 防御"]]),
            Section(title="言录使商店", rows=[["Forma 蓝图", "×1", "10 苦栓"]]),
        ],
    ),
    "card": _card(
        "通用信息卡片",
        sections=[
            Section(
                title="预览数据",
                columns=["项目", "内容"],
                rows=[["运行状态", "正常"], ["版本", "0.24.7"]],
            )
        ],
    ),
    "cycles": _card(
        "环境周期",
        cycle_items=[
            CycleDisplay(
                name="夜灵平野",
                region="cetus",
                state="白天",
                next_state="黑夜",
                remaining="12 分钟",
                remaining_short="12:00",
                expiry=LATER,
                tone="day",
            ),
            CycleDisplay(
                name="奥布山谷",
                region="vallis",
                state="温暖",
                next_state="寒冷",
                remaining="18 分钟",
                remaining_short="18:00",
                expiry=LATER,
                tone="warm",
            ),
            CycleDisplay(
                name="魔胎之境",
                region="cambion",
                state="Fass",
                next_state="Vome",
                remaining="9 分钟",
                remaining_short="09:00",
                expiry=LATER,
                tone="warm",
            ),
            CycleDisplay(
                name="双衍王境",
                region="duviri",
                state="悲伤",
                next_state="恐惧",
                remaining="28 分钟",
                remaining_short="28:00",
                expiry=LATER,
                tone="cold",
            ),
            CycleDisplay(
                name="地球",
                region="earth",
                state="黑夜",
                next_state="白天",
                remaining="34 分钟",
                remaining_short="34:00",
                expiry=LATER,
                tone="night",
            ),
        ],
    ),
    "fissures": _preview_fissures("all"),
    "arbitration": _card(
        "仲裁排期",
        arbitration_board=ArbitrationBoard(
            current=True,
            entries=[
                ArbitrationEntry(
                    node_id="SolNode1",
                    node="Everest",
                    planet="地球",
                    mission="挖掘",
                    faction="Grineer",
                    time=NOW,
                    remaining="42 分钟",
                    label="当前",
                    grade="A",
                    vitus_per_minute=1.5,
                ),
                ArbitrationEntry(
                    node_id="SolNode2",
                    node="Hydron",
                    planet="塞德娜",
                    mission="防御",
                    faction="Grineer",
                    time=LATER,
                    remaining="",
                    grade="B",
                    vitus_per_minute=1.2,
                ),
            ],
        ),
    ),
    "market": _card(
        "压迫点 Prime",
        market_board=MarketBoard(
            name="压迫点 Prime",
            image="",
            rank=8,
            max_rank=10,
            sell=[
                Order(
                    id="sell-1",
                    type="sell",
                    platinum=120,
                    quantity=2,
                    per_trade=1,
                    visible=True,
                    updatedAt=NOW,
                    user=MarketUser.model_validate(
                        {"ingameName": "TennoSeller", "status": "ingame", "platform": "pc"}
                    ),
                )
            ],
            buy=[
                Order(
                    id="buy-1",
                    type="buy",
                    platinum=95,
                    quantity=1,
                    perTrade=1,
                    visible=True,
                    updatedAt=NOW,
                    user=MarketUser.model_validate(
                        {"ingameName": "TennoBuyer", "status": "online", "platform": "pc"}
                    ),
                )
            ],
        ),
    ),
    "sortie": _card(
        "每日突击",
        operation_board=OperationBoard(
            kind="sortie",
            boss="突击首领",
            faction="Grineer",
            reward="裂罅破解器",
            tone="gold",
            expiry=LATER,
            remaining="6 小时",
            tasks=[
                OperationTask(
                    number=1,
                    mission="歼灭",
                    node="土星 · 卡西尼",
                    planet="土星",
                    modifier="敌人等级提升",
                ),
                OperationTask(
                    number=2, mission="防御", node="木星 · 卡梅里亚", planet="木星", modifier=""
                ),
            ],
        ),
    ),
    "archon": _card(
        "执刑官猎杀",
        operation_board=OperationBoard(
            kind="archon",
            boss="执刑官 Amar",
            faction="Sentient",
            reward="赤色执刑官碎片",
            tone="red",
            expiry=LATER,
            remaining="6 小时",
            tasks=[
                OperationTask(
                    number=1, mission="破坏", node="地球 · 森林", planet="地球", modifier=""
                ),
                OperationTask(
                    number=2,
                    mission="刺杀",
                    node="地球 · 森林",
                    planet="地球",
                    modifier="执刑官战斗",
                ),
            ],
        ),
    ),
    "invasions": _card(
        "入侵任务",
        operation_board=OperationBoard(
            kind="invasions",
            invasions=[
                InvasionDisplay(
                    node="Ceres · Draco",
                    planet="谷神星",
                    mission_type="生存",
                    attacker="Grineer",
                    defender="Corpus",
                    attacker_percent=62.5,
                    defender_percent=37.5,
                    attacker_rewards=["Forma 蓝图"],
                    defender_rewards=["Orokin 电池"],
                ),
            ],
        ),
    ),
    "parts": _card(
        "Prime 部件来源",
        parts_board=PartsBoard(
            parts=[
                PartRelics(
                    name="Saryn Prime 机体",
                    quantity=1,
                    relics=[
                        RelicReference(name="古纪 A1", rarity="common", vaulted=False),
                        RelicReference(name="中纪 B2", rarity="rare", vaulted=True),
                    ],
                ),
            ]
        ),
    ),
    "relics": _card(
        "古纪 A1 遗物奖励",
        relic_board=RelicBoard(
            name="古纪 A1",
            vaulted=False,
            rewards=[
                RelicReward(
                    ref="A1", name="Prime 部件蓝图", chances=[25.33, 11, 2, 0.33], price=18.5
                ),
                RelicReward(
                    ref="A1",
                    name="Forma 蓝图",
                    chances=[25.33, 11, 2, 0.33],
                    price=None,
                    price_status="不可交易",
                ),
            ],
        ),
    ),
    "trend": _card(
        "压迫点 Prime 成交趋势",
        trend_board=TrendBoard(
            name="压迫点 Prime",
            rank=8,
            max_rank=10,
            subtype="",
            periods=[
                TrendPeriod(
                    title="近 7 天",
                    volume=128,
                    average=42.5,
                    points=[
                        TrendPoint(
                            time=datetime(2026, 11, 14, tzinfo=timezone.utc), volume=12, price=40.0
                        ),
                        TrendPoint(
                            time=datetime(2026, 11, 17, tzinfo=timezone.utc), volume=18, price=43.0
                        ),
                        TrendPoint(time=NOW, volume=21, price=42.5),
                    ],
                ),
            ],
        ),
    ),
    "riven_analysis": _card(
        "科林斯",
        analysis_mode=True,
        analysis_entries=[
            RivenAnalysisEntry(
                name="伤害",
                actual="+188.9%",
                mean="+185.3%",
                delta="+1.94%",
                grade="B",
                positive=True,
                favorable=True,
            ),
            RivenAnalysisEntry(
                name="暴击几率",
                actual="+97.1%",
                mean="+101.3%",
                delta="-4.15%",
                grade="E",
                positive=True,
                favorable=False,
            ),
            RivenAnalysisEntry(
                name="多重射击",
                actual="+136.8%",
                mean="+134.7%",
                delta="+1.56%",
                grade="B",
                positive=True,
                favorable=True,
            ),
            RivenAnalysisEntry(
                name="对 Infested 的伤害",
                actual="×0.58",
                mean="×0.59",
                delta="+2.44%",
                grade="D",
                positive=False,
                favorable=False,
            ),
        ],
        sections=[
            Section(
                title="8级",
                columns=["词条", "识别数值", "基准数值", "偏离数值", "预估评级"],
                rows=[
                    ["伤害", "+188.9%", "+185.3%", "+1.94%", "B"],
                    ["暴击几率", "+97.1%", "+101.3%", "-4.15%", "E"],
                    ["多重射击", "+136.8%", "+134.7%", "+1.56%", "B"],
                    ["对 Infested 的伤害", "×0.58", "×0.59", "+2.44%", "D"],
                ],
            )
        ],
    ),
    "attributes": _card(
        "紫卡词条缩写",
        attribute_rows=[
            ("MS", "多重射击"),
            ("CC", "暴击几率"),
            ("CD", "暴击伤害"),
            ("元素", "元素伤害"),
        ],
    ),
    "commands": _card(
        "AaWarframe 命令列表",
        command_hint=directory_hint("帮助"),
        command_names=[
            "平原",
            "裂缝",
            "仲裁",
            "紫卡排行",
            "钢精",
            "wm",
            "遗物",
        ],
    ),
    "riven_market": _card(
        "伯斯顿 Prime 紫卡市场",
        riven_market_board=RivenMarketBoard(
            weapon="伯斯顿 Prime",
            positive_filter="多重射击",
            negative_filter="无负面",
            listings=[
                RivenListing(
                    seller="TennoSeller",
                    status="在线",
                    price=350,
                    price_type="议价",
                    rank=8,
                    mastery=20,
                    rolls=12,
                    positives=["多重射击 +120%", "暴击几率 +95%"],
                    negatives=[],
                ),
            ],
        ),
    ),
    "riven_values": _card(
        "伯斯顿 Prime 紫卡数值",
        riven_values_board=RivenValuesBoard(
            layout="2+1",
            name="伯斯顿 Prime",
            weapon_class="步枪",
            variants=["伯斯顿", "伯斯顿 Prime"],
            ordinary=[
                RivenAttribute(name="多重射击", positive="基准 ×1.00", negative="—"),
                RivenAttribute(name="暴击几率", positive="基准 ×1.00", negative="—"),
            ],
            spliced=[RivenAttribute(name="伤害", positive="基准 ×1.00", negative="—")],
        ),
    ),
    "void_trader": _card(
        "虚空商人货单",
        trader_board=TraderBoard(
            location="中继站 · 水星",
            time=LATER,
            message="",
            groups=[
                TraderGroup(
                    name="武器",
                    items=[TraderItem(name="棱晶·葛拉卡达", ducats=500, credits=300000)],
                ),
                TraderGroup(
                    name="Mod", items=[TraderItem(name="压迫点 Prime", ducats=350, credits=150000)]
                ),
            ],
        ),
    ),
    "weekly": _card(
        "每周轮换",
        weekly_mode=True,
        rotation_expiry=LATER,
        sections=[
            Section(
                title="每周奖励",
                columns=["周次", "奖励", "数量"],
                rows=[["本周", "赤毒", "1000"], ["下周", "内融核心", "50"]],
                highlighted_rows=[0],
            )
        ],
    ),
    "nightwave": _card(
        "午夜电波挑战",
        nightwave_mode=True,
        sections=[
            Section(title="每日挑战", rows=[["完成任务", "完成 3 场任务", "1000", "2 天", "每日"]]),
            Section(
                title="每周挑战", rows=[["精英周常", "完成 5 场中断任务", "7000", "5 天", "精英"]]
            ),
        ],
    ),
    "archimedea": _card(
        "深层科研轮换",
        archimedea_mode=True,
        archimedea_activation=NOW,
        archimedea_expiry=LATER,
        archimedea_remaining="6 小时",
        sections=[
            Section(
                title="偏差条件",
                rows=[
                    ["偏差", "敌人强化", "敌人造成的伤害提高。"],
                    ["精英风险", "能量枯竭", "能量恢复速度降低。"],
                ],
            )
        ],
    ),
    "bounties": _card(
        "夜灵平原赏金",
        bounty_mode=True,
        bounty_detail=True,
        bounty_expiry=LATER,
        bounty_remaining="6 小时",
        bounty_items=[_bounty()],
    ),
    "challenge_bounties": _card(
        "挑战赏金",
        bounty_challenge_mode=True,
        bounty_detail=True,
        bounty_expiry=LATER,
        bounty_remaining="6 小时",
        bounty_items=[_bounty(challenge=True)],
    ),
}


for kind, title, detail in (
    (SubscriptionKind.CETUS_NIGHT, "夜灵平野", "还有 14 分 37 秒进入黑夜"),
    (SubscriptionKind.FISSURE, "发现钢铁裂缝", "中纪 · 塞德娜 / Hydron · 防御 · 02:00 结束"),
    (
        SubscriptionKind.ARBITRATION,
        "S 级仲裁将在15分钟后开始",
        "S 级 · 挖掘 · 地球 / Everest · 11-21 02:00 开始",
    ),
    (
        SubscriptionKind.BOUNTY,
        "扎里曼高效赏金已出现",
        "扎里曼赏金 5 · 歼灭 · 图瓦尔共振区 · 消灭指定目标 · 11-21 02:00 结束",
    ),
    (
        SubscriptionKind.AYA,
        "地球平原阿耶速刷任务已出现",
        "帐篷 A：解放营地；帐篷 B：破坏补给 · 本轮 02:00 结束",
    ),
    (
        SubscriptionKind.MARKET_USER,
        "出现更低价的新卖单",
        "你订阅的川流不息 Prime（0 级）出现了比【Tenno】的售价 50 白金更低的订单，价格为 40 白金。",
    ),
    (SubscriptionKind.RIVEN, "发现低于价格上限的紫卡", "伯斯顿 Prime · 150 白金 · TennoSeller"),
):
    PREVIEW_CARDS[f"subscription_{kind.value}"] = _card(
        title,
        subscription_notice=SubscriptionNotice(
            kind=kind,
            detail=detail,
            event_at=LATER,
            riven_positive_filters=["多重射击", "暴击伤害"]
            if kind == SubscriptionKind.RIVEN
            else [],
            riven_negative_filter="任意负面词条" if kind == SubscriptionKind.RIVEN else None,
        ),
    )


def get_preview_card(feature: str) -> Card:
    """Return an isolated Card instance for a stable, offline feature preview."""
    if feature == "riven_ranking":
        # Dedicated offline preview, intentionally not an extra template kind.
        rows = [
            ["1", "陶瓷匕首", "650", "625", "56"],
            ["2", "托里德", "620", "598", "87"],
            ["3", "拉托", "480", "470", "32"],
            ["4", "伯斯顿", "415", "400", "55"],
            ["5", "拉特昂", "390", "372", "42"],
            ["6", "海克", "318", "309", "19"],
            ["7", "食人女魔", "280", "275", "25"],
            ["8", "卡拉克", "249", "230", "16"],
            ["9", "索玛", "220", "212", "18"],
            ["10", "格拉姆", "189", "180", "12"],
        ]
        card = _card(
            "未洗紫卡中位价排行",
            sections=[
                Section(
                    title="PC 周成交 · 白金",
                    columns=["排名", "武器", "中位价↓", "均价", "热度（相对）"],
                    rows=rows,
                )
            ],
            page_number=1,
            total_pages=12,
        )
    elif feature in FISSURE_PREVIEW_MODES:
        # Keep the typed VM; validating it as the base Card would discard it.
        return _preview_fissures(FISSURE_PREVIEW_MODES[feature])
    else:
        if feature not in PREVIEW_CARDS:
            raise KeyError(feature)
        card = PREVIEW_CARDS[feature].model_copy(deep=True)
    return Card.model_validate(card.model_dump(mode="python", by_alias=True))
