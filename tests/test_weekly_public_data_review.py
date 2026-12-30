"""Independent evidence/UTC-boundary regression for the shared weekly poster."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone

import pytest

from nonebot_plugin_aawarframe.models.common import Card, Section, Snapshot
from nonebot_plugin_aawarframe.models.operations import OperationBoard, OperationTask
from nonebot_plugin_aawarframe.services import (
    archimedea,
    circuit,
    nightwave,
    operations,
    weekly_report,
)
from nonebot_plugin_aawarframe.services.vendor_rotations import window
from nonebot_plugin_aawarframe.services.weekly import week_bounds
from nonebot_plugin_aawarframe.services.weekly_rewards import descent_rows

MONDAY = datetime(2026, 12, 28, tzinfo=UTC)
END = MONDAY + timedelta(days=7)
NOW = MONDAY + timedelta(days=1)


def dated(**fields):
    return {"Activation": MONDAY.isoformat(), "Expiry": END.isoformat(), **fields}


def weekly_task(path, **changes):
    return dated(Challenge=path, **changes)


def source_card(name, rows):
    return Card(
        title=name,
        source="fixture",
        fetched_at=NOW,
        rotation_expiry=END,
        sections=[Section(title="本周", rows=rows)],
    )


@pytest.fixture
def public_snapshot(monkeypatch):
    """Current schedule shapes from DE, with minimal deterministic translation maps."""
    mission_ids = ["MT_EXTERMINATION", "MT_DEFENSE", "MT_ASSASSINATION"]
    modes = [
        {"type": "CD_NORMAL", "deviation": "Public", "risks": ["PublicRisk"]},
        {"type": "CD_HARD", "deviation": "Public", "risks": ["PublicRisk", "EliteRisk"]},
    ]
    missions = [
        {"missionType": m, "faction": "FC_MITW", "difficulties": modes} for m in mission_ids
    ]
    raw_missions = [
        {"missionType": m, "node": "Node", "modifierType": "never-share"} for m in mission_ids
    ]
    root = "/Lotus/Types/Challenges/Seasons/"
    variable = [
        root + suffix
        for suffix in ("Weekly/Alpha", "Weekly/Beta", "WeeklyHard/Gamma", "WeeklyHard/Delta")
    ]
    permanent = root + "Weekly/SeasonWeeklyPermanentKillEnemies"
    hidden_daily = root + "Weekly/IsDailyFlagged"
    overlap = root + "Weekly/LastWeek"
    previous_week = weekly_task(overlap)
    previous_week["Activation"] = (MONDAY - timedelta(days=7)).isoformat()
    challenges = [weekly_task(path) for path in variable + [permanent]]
    challenges += [weekly_task(hidden_daily, Daily=True), previous_week]
    nodes = {"MT_EXTERMINATION": "歼灭", "MT_DEFENSE": "防御", "MT_ASSASSINATION": "刺杀"}

    def translate(key):
        if key.endswith("_Desc"):
            return "条件说明"
        return nodes.get(key, "公共条件" if "/Conquest/" in key else "低语者")

    monkeypatch.setattr(
        operations,
        "load_mapping",
        lambda _: {
            "bosses": {"boss": {"name": "执刑官", "faction": "FC_MITW"}},
            "shards": {"boss": {"name": "深红执刑官源力石", "tone": "red"}},
            "modifiers": {},
        },
    )
    monkeypatch.setattr(operations, "node_info", lambda _: {"name": "节点"})
    monkeypatch.setattr(operations, "translate", translate)
    monkeypatch.setattr(archimedea, "load_mapping", lambda _: {})
    monkeypatch.setattr(archimedea, "translate", translate)
    monkeypatch.setattr(circuit, "weapon_name", lambda name: name)
    translations = {
        name.lower(): {
            "name": name.rsplit("/", 1)[-1],
            "description": "目标",
            "required": 1,
            "standing": 4500,
        }
        for name in variable + [permanent, hidden_daily, overlap]
    }
    monkeypatch.setattr(nightwave, "load_mapping", lambda _: translations)
    monkeypatch.setattr(
        weekly_report, "build_steel_path", lambda snap, now: source_card("钢精", [["Forma", "100"]])
    )
    rewards = [
        {
            "Reward": f"/Lotus/StoreItems/Types/Items/MiscItems/{name}",
            "ItemCount": 1,
            "PointThreshold": threshold,
            "RewardClaimed": True,
        }
        for threshold, name in [
            (500, "Kuva"),
            (1000, "UncommonFusionBundle"),
            (1500, "SyndicateTeamHealTotem"),
            (2000, "GenericLensOstronBlueprint"),
        ]
    ]
    days = [
        {
            "day": day,
            "events": [
                {"type": "CET_REWARD", "reward": "/Lotus/StoreItems/" + key}
                for key in ["ArchonCrystalNira", "CalendarVosforPack"]
            ],
        }
        for day in [7, 22, 38, 51, 71, 83]
    ]
    return Snapshot(
        fetched_at=NOW,
        source="fixture",
        data={
            "Time": NOW.timestamp(),
            "LiteSorties": [dated(Boss="boss", Missions=raw_missions)],
            "Conquests": [
                dated(Type=kind, Missions=deepcopy(missions), Variables=["secret-private-build"])
                for kind in ("CT_HEX", "CT_LAB")
            ],
            "EndlessXpSchedule": [
                dated(
                    CategoryChoices=[
                        {"Category": "EXC_NORMAL", "Choices": ["Nekros", "Valkyr", "Oberon"]},
                        {
                            "Category": "EXC_HARD",
                            "Choices": ["Vectis", "Stug", "Ballistica", "Destreza", "Obex"],
                        },
                    ]
                )
            ],
            "KnownCalendarSeasons": [dated(Season="CST_SPRING", Days=days)],
            "WeeklyVaultBonusRewards": [
                {"WeekCount": 673, "BonusRegion": "/DeepSpace", "Rewards": []},
                {"WeekCount": 672, "BonusRegion": "/DeepSpace", "Rewards": rewards},
            ],
            "SeasonInfo": {"ActiveChallenges": challenges},
        },
    )


def assembled(snapshot):
    shop = source_card("言录使", [["Forma", "1", "10"]])
    nata = source_card("娜塔喀萨", [["Forma", "", "100 金币"]])
    desc = (END, [["普通", "Forma", ""], ["钢铁", "现金", "×10"]], {}, True)
    return weekly_report.report_card(snapshot, shop, NOW, nata, desc)


def section(card, title):
    return next(s for s in card.sections if s.title == title)


def test_utc_monday_not_east_asia_local_midnight():
    bj = timezone(timedelta(hours=8))
    assert week_bounds(datetime(2026, 12, 28, 7, 59, 59, tzinfo=bj))[1] == MONDAY
    assert week_bounds(datetime(2026, 12, 28, 8, 0, tzinfo=bj)) == (MONDAY, END)
    assert window("acrithis_shop", MONDAY - timedelta(microseconds=1))[1] == MONDAY


def test_complete_shared_week_keeps_only_actual_changeable_public_data(public_snapshot):
    card = assembled(public_snapshot)
    assert card.render_cache_until == END
    assert all(s.rows and not s.notes for s in card.sections)
    nightly = section(card, "午夜电波")
    assert {r[0] for r in nightly.rows} == {"Alpha", "Beta", "Gamma", "Delta"}
    clan = section(card, "氏族周奖励")
    assert len(clan.rows) == 5 and clan.rows[1][0] == "赤毒"
    assert len(section(card, "双衍王境回廊").rows) == 8
    assert section(card, "执刑官猎杀").rows == [["深红执刑官源力石"], ["歼灭 → 防御"]]
    calendar = section(card, "1999 日历")
    assert len(calendar.rows) == 6
    assert all(r[1:] == ["琥珀执刑官源力石", "荧尘 ×200"] for r in calendar.rows)
    assert "RewardClaimed" not in card.text() and "secret-private-build" not in card.text()


@pytest.mark.parametrize(
    "title,field,erase",
    [
        ("执刑官猎杀", "LiteSorties", lambda d: d[0]["Missions"].__setitem__(0, {})),
        ("深层科研", "Conquests", lambda d: d[1]["Missions"][0]["difficulties"].pop()),
        (
            "双衍王境回廊",
            "EndlessXpSchedule",
            lambda d: d[0]["CategoryChoices"][1]["Choices"].pop(),
        ),
        ("氏族周奖励", "WeeklyVaultBonusRewards", lambda d: d[1]["Rewards"].pop()),
        ("1999 日历", "KnownCalendarSeasons", lambda d: d[0]["Days"][0]["events"].pop()),
        ("午夜电波", "SeasonInfo", lambda d: d["ActiveChallenges"].pop(0)),
    ],
)
def test_single_missing_public_item_never_freezes_week(public_snapshot, title, field, erase):
    data = deepcopy(public_snapshot.data)
    erase(data[field])
    card = assembled(public_snapshot.model_copy(update={"data": data}))
    selected = section(card, title)
    assert selected.rows and selected.notes
    assert card.render_cache_until <= NOW + timedelta(minutes=3)
    if title == "执刑官猎杀":
        assert selected.rows[1][0] == "任务暂缺 → 防御"


@pytest.mark.parametrize("state", ["last-week", "missing-time", "future-week"])
def test_refetched_old_or_unanchored_snapshot_cannot_be_new_week(public_snapshot, state):
    data = deepcopy(public_snapshot.data)
    if state == "missing-time":
        data.pop("Time")
    else:
        data["Time"] = (
            MONDAY + (-timedelta(seconds=1) if state == "last-week" else timedelta(days=7))
        ).timestamp()
    card = assembled(public_snapshot.model_copy(update={"fetched_at": NOW, "data": data}))
    assert not section(card, "氏族周奖励").rows
    assert not section(card, "执刑官猎杀").rows
    assert section(card, "鸟三商店").rows and section(card, "言录使商店").rows


def test_overlap_is_not_evidence_of_this_week(public_snapshot):
    data = deepcopy(public_snapshot.data)
    data["KnownCalendarSeasons"][0]["Activation"] = (MONDAY - timedelta(days=7)).isoformat()
    result = assembled(public_snapshot.model_copy(update={"data": data}))
    assert not section(result, "1999 日历").rows
    assert section(result, "氏族周奖励").rows


def test_partial_descendia_uses_whole_dated_pair_not_mixed_totals():
    incomplete = {2: (("Credits", 123, False), ("Omni Forma", 1, True))}
    both, _ = descent_rows(MONDAY, incomplete, lambda n: n)
    assert ["普通", "现金", "×90,000"] in both and ["普通", "现金", "×123"] not in both
    assert len([r for r in both if r[0] == "普通"]) == 8
    assert len([r for r in both if r[0] == "钢铁"]) == 8
    following, _ = descent_rows(END, incomplete, lambda n: n)
    assert following == [["普通", "现金", "×123"], ["钢铁", "全能 Forma 蓝图", ""]]
    verified, _ = descent_rows(MONDAY, incomplete, lambda n: n, complete=True)
    assert verified == following


def test_missing_archon_reward_is_not_a_shard_mission_title():
    card = Card(
        source="fixture",
        title="执刑官",
        operation_board=OperationBoard(
            kind="archon", tasks=[OperationTask(number=2, node="x", mission="防御")]
        ),
    )
    rows, art = weekly_report.summarize("执刑官猎杀", card)
    assert rows == [["源力石类型暂缺"], ["任务暂缺 → 防御"]] and not art


def test_previous_edition_format_cannot_bypass_completeness(public_snapshot, tmp_path):
    import json

    service = weekly_report.WeeklyReport(None, None, now=lambda: NOW, directory=tmp_path)
    card = assembled(public_snapshot)
    # In v4 a partially parsed title could still be written with a full-week TTL.
    card.sections[1].rows.pop()
    edition = {
        "version": 4,
        "complete_until": END.isoformat(),
        "card": card.model_dump(mode="json"),
    }
    path = tmp_path / "edition.json"
    path.write_text(json.dumps(edition))
    assert service._stored(MONDAY, END, NOW) is None


def test_same_week_stale_snapshot_displays_real_remaining_rewards_not_full_cache(public_snapshot):
    card = assembled(public_snapshot.model_copy(update={"stale": True}))
    assert section(card, "氏族周奖励").rows
    assert section(card, "氏族周奖励").notes == ["暂用本周缓存。"]
    assert card.render_cache_until <= NOW + timedelta(minutes=3)


def test_reported_claim_counts_are_per_route_and_not_inferred_from_unique_items(monkeypatch):
    from nonebot_plugin_aawarframe.services.weekly_rewards import (
        DESCENDIA_REPORTS,
        descent_evidence_status,
    )

    partial = weekly_report.report_card(None, None, NOW)
    expected_note = "钢铁路线：有 1 份奖励未核实。"
    assert section(partial, "沉沦之地").notes == [expected_note]
    assert partial.render_cache_until <= NOW + timedelta(minutes=3)
    assert descent_evidence_status(END) == (False, "")
    # A complete dated summary needs no floor mapping, and the next verifiable
    # source supersedes the week-specific note rather than permanently pinning it.
    record = DESCENDIA_REPORTS[MONDAY.date().isoformat()]
    monkeypatch.setitem(record, "coverage", ((10, 10), (10, 10)))
    assert not section(weekly_report.report_card(None, None, NOW), "沉沦之地").notes
    override = (END, [["普通", "现金", "×100"], ["钢铁", "赤毒", "×20"]], {}, True, "")
    assert not section(
        weekly_report.report_card(None, None, NOW, descent_rewards=override), "沉沦之地"
    ).notes
