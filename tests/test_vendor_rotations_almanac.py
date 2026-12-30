from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from nonebot_plugin_aawarframe.models.common import Card, Section, Snapshot
from nonebot_plugin_aawarframe.models.operations import OperationBoard, OperationTask
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer
from nonebot_plugin_aawarframe.services.vendor_rotations import (
    CODA,
    TENET,
    Revision,
    VendorRotations,
    descendia_offers,
    nata_offers,
    values,
    weekly,
    window,
)
from nonebot_plugin_aawarframe.services.weekly_report import (
    WeeklyReport,
    report_card,
    summarize,
)

MON = datetime(2026, 12, 28, tzinfo=UTC)
NOW = MON + timedelta(days=1)


def source(feature, names, value, batch=0):
    table = (
        "<table><th>"
        + ("Weapon" if feature == "tenet_exchange" else f"Weapon (Batch {'AB'[batch]})")
        + "</th>"
    )
    for name in names:
        table += (
            "<tr><td>{{Weapon|"
            + name
            + "}}</td><td>{{D|Heat}}</td><td>{{ValenceBonusPercentageColor|"
            + str(value)
            + "}}</td></tr>"
        )
    table += "</table>"
    if feature == "tenet_exchange":
        return (
            '<section begin="glast_tenet_melee_timer" />'
            + table
            + '<section end="glast_tenet_melee_timer" />'
        )
    return table


def weekly_data(date="December 28, 2026"):
    names = [
        "Forma",
        "Exilus Warframe Adapter",
        "10,000 Kuva",
        "Orokin Reactor",
        "Pistol Riven Mod",
    ]
    raw = (
        "{{#vardefine:AcrithisObserved|"
        + date
        + "}}"
        + "".join(
            "{{#vardefine:AcrithisItem" + str(i) + "|" + n + "}}" for i, n in enumerate(names, 1)
        )
    )
    cat = "".join(
        "{{AcrithisOffering|match="
        + n
        + "|currency=Pathos Clamp|cost=10"
        + ("|blueprint=t" if n == "Forma" else "")
        + "}}"
        for n in names
    )
    return Revision(NOW, raw), cat


def test_boundaries_and_active_batch_only():
    anchor = datetime(2025, 3, 18, tzinfo=UTC)
    assert window("coda_exchange", anchor)[2] == 0
    assert window("coda_exchange", anchor + timedelta(days=4))[2] == 1
    assert window("acrithis_shop", MON - timedelta(microseconds=1))[1] == MON
    raw = source("coda_exchange", CODA[0], 25, 0) + source("coda_exchange", CODA[1], 60, 1)
    assert set(values(raw, "coda_exchange", 1)) == set(CODA[1])
    assert not values(source("coda_exchange", CODA[1], 61, 1), "coda_exchange", 1)


def test_current_observation_not_page_edit_or_pool():
    r, catalogue = weekly_data()
    assert weekly(r, catalogue, MON, NOW)[0] == ("Forma", 10, True)
    r, _ = weekly_data("December 27, 2026")
    assert not weekly(r, catalogue, MON, NOW)
    r, _ = weekly_data()
    assert not weekly(r, catalogue.replace("match=Forma", "match=Unrelated"), MON, NOW)


async def test_irrelevant_edit_and_rotation_race(monkeypatch):
    feature = "tenet_exchange"
    now = [NOW]
    service = VendorRotations(None, now=lambda: now[0])
    start, end, _ = window(feature, NOW)

    async def query(page, before=None):
        return Revision(
            start - timedelta(seconds=1) if before else NOW,
            source(feature, TENET, 35) + ("edited prose" if not before else ""),
        )

    monkeypatch.setattr(service, "revision", query)
    card = await service.query(feature)
    assert all(r[1:3] == ["—", "—"] for r in card.sections[0].rows)
    await service.close()

    async def current(page, before=None):
        return Revision(
            start - timedelta(seconds=1) if before else NOW,
            source(feature, TENET, 35 if before else 45),
        )

    monkeypatch.setattr(service, "revision", current)
    assert (await service.query(feature)).sections[0].rows[0][2] == "45%"
    now[0] = end
    assert (await service.query(feature)).sections[0].rows[0][2] == "—"
    await service.close()


def test_nata_double_checks_date_price_and_ignores_prior_offerings():
    raw = (
        "{{#vardefine:NatahgasaObserved|December 28, 2026}}"
        "{{#vardefine:NatahgasaItem1|Omni Forma}}{{#vardefine:NatahgasaItem2|Riven Splicer}}"
        "{{#var:NatahgasaItem1}}{{#var:NatahgasaItem2}}"
    )
    body = (
        ";Weekly Rotation - Updated December, 28th\n"
        "{{OfferingsBox|x.png|Omni Forma|Omni Forma|Chips|29000|currency2=Foo|cost2=75}}"
        "{{OfferingsBox|y.png|Riven Splicer|Riven Splicer|Foo|40|currency2=Chips|cost2=25}}"
        "{{PrettyCollapsible/End}}{{OfferingsBox|fake|x|x|x|2}}"
    )
    rows = nata_offers(Revision(NOW, raw), Revision(NOW, body), MON, NOW)
    assert rows == [
        ("Omni Forma", 1, (29000, "Chips"), (75, "Foo")),
        ("Riven Splicer", 1, (40, "Foo"), (25, "Chips")),
    ]
    assert not nata_offers(
        Revision(NOW, raw), Revision(NOW, body.replace("28th", "21st")), MON, NOW
    )
    assert not nata_offers(
        Revision(NOW, raw.replace("Omni Forma", "New")), Revision(NOW, body), MON, NOW
    )


def test_archon_decision_only_and_single_report():
    c = Card(
        title="x",
        source="test",
        operation_board=OperationBoard(
            kind="archon",
            boss="b",
            reward="赤红源力石",
            tasks=[
                OperationTask(number=i, node="区域", mission=m, modifier="固定修正")
                for i, m in enumerate(["歼灭", "防御", "刺杀"], 1)
            ],
        ),
    )
    rows, _ = summarize("执刑官猎杀", c)
    assert rows == [["赤红源力石"], ["歼灭 → 防御"]]
    card = report_card(None, None, NOW)
    assert len(CardRenderer._pages(card)) == 1
    for theme in ("lacuna", "relay", "slice"):
        html = CardRenderer().html(card, theme=theme)
        assert "始源星系周报" in html and "冰封羁绊" not in html
        assert "深红执刑官源力石" in html
    assert "蔚蓝执刑官源力石" in report_card(None, None, MON + timedelta(weeks=1)).text()


def test_descendia_is_rewards_only_and_expires():
    c = report_card(None, None, NOW)
    sec = next(s for s in c.sections if s.title == "沉沦之地")
    assert len([r for r in sec.rows if r[0] == "普通"]) == 8
    assert len([r for r in sec.rows if r[0] == "钢铁"]) == 8
    assert ["普通", "现金", "×90,000"] in sec.rows
    assert all("任务" not in str(row) for row in sec.rows)
    following = report_card(None, None, MON + timedelta(weeks=1))
    section = next(s for s in following.sections if s.title == "沉沦之地")
    assert not section.rows and section.notes


async def test_dispatch_and_source_failure(monkeypatch):
    from nonebot_plugin_aawarframe.commands import router

    class Bad:
        async def fetch(self):
            raise ConnectionError()

    class V:
        async def query(self, k):
            return Card(
                source="test",
                title=k,
                rotation_expiry=MON + timedelta(weeks=1),
                sections=[Section(title="", rows=[["Forma", "1", "10"]])],
            )

        async def natahgasa(self):
            raise ConnectionError()

    service = WeeklyReport(Bad(), V(), now=lambda: NOW)
    runtime = SimpleNamespace(
        weekly_report=service,
        vendors=V(),
        control=SimpleNamespace(
            settings=SimpleNamespace(
                commands=[
                    SimpleNamespace(feature="tenet_exchange", name="信条"),
                ]
            )
        ),
    )
    monkeypatch.setattr(router, "get_runtime", lambda: runtime)

    async def accept(c, r):
        return c

    monkeypatch.setattr(router, "response", accept)
    card = await router.dispatch("weekly_report")
    assert "Forma" in card.text() and "10 苦栓" in card.text()
    assert card.sections[0].notes == ["本周数据暂缺。"]
    assert (await router.dispatch("tenet_exchange", "额外")).extract_plain_text() == "用法：信条"
    assert (await router.dispatch("acrithis_shop")).title == "acrithis_shop"


def test_current_descendia_stage_rewards_not_old_or_fixed_stops():
    raw = """===This Week's Missions (12/28/2026)===
{| class="wikitable"
! colspan="6" |Week Of: 12/28/2026
|-
!#
!Mission Title
!Penance
!Notes
!Normal Reward
!Steel Path Reward
|-
|2
|Phorid
| -
|
|3x 10,000 {{Resource|Credits}} Cache
|{{Resource|Omni Forma}} Blueprint
|}
==Mechanics==
{{Resource|not a current drop}}"""
    offers = descendia_offers(Revision(NOW, raw), MON, NOW)
    assert offers == {2: (("Credits", 30000, False), ("Omni Forma", 1, True))}
    assert not descendia_offers(Revision(NOW, raw.replace("12/28", "12/21", 1)), MON, NOW)
    assert not descendia_offers(
        Revision(NOW, raw.replace("Week Of: 12/28", "Week Of: 12/21")), MON, NOW
    )
    assert not descendia_offers(Revision(MON - timedelta(seconds=1), raw), MON, NOW)


def test_decision_poster_splits_chips_and_keeps_raw_calendar_keys_out():
    from nonebot_plugin_aawarframe.services.weekly_rewards import calendar_rows

    rows = Section(
        title="1. 镜像防御 · 低语者", rows=[["偏差", "带刺钥符", ""], ["精英风险", "重装火炮", ""]]
    )
    c = Card(title="t", source="test", sections=[rows])
    assert summarize("深层科研", c)[0] == [["1. 镜像防御", "偏差：带刺钥符", "精英风险：重装火炮"]]
    data = {
        "KnownCalendarSeasons": [
            {
                "Activation": MON.isoformat(),
                "Expiry": (MON + timedelta(weeks=1)).isoformat(),
                "Days": [
                    {
                        "day": 195,
                        "events": [
                            {
                                "type": "CET_REWARD",
                                "reward": "/Lotus/StoreItems/Types/BoosterPacks/CalendarRivenPack",
                            },
                            {
                                "type": "CET_REWARD",
                                "reward": "/Lotus/StoreItems/Upgrades/Mods/FusionBundles/CircuitSilverSteelPathFusionBundle",
                            },
                        ],
                    }
                ],
            }
        ]
    }
    rows, art = calendar_rows(Snapshot(source="test", data=data), NOW)
    assert (
        rows == [["07.14", "随机裂罅 Mod", "内融核心 ×6,000"]] and art["内融核心 ×6,000"] == "Endo"
    )
    card = report_card(None, None, NOW)
    for theme in ("lacuna", "relay", "slice"):
        html = CardRenderer().html(card, theme=theme)
        assert 'class="atlas-grid"' in html and 'class="route-rack"' in html and "普通路线" in html
        assert "DT_" not in html and "CalendarRivenPack" not in html
