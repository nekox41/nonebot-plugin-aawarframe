# 作用：验证仲裁边界、北京时间排期、类型筛选和人工记录持久化。
# 编写日期：2026-11-14
# 作者：Aameow

import copy
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from nonebot_plugin_aawarframe.initialization.nodes import parse_schedule
from nonebot_plugin_aawarframe.localization.resources import raw_mapping
from nonebot_plugin_aawarframe.models.errors import UserInputError
from nonebot_plugin_aawarframe.services.arbitration import BEIJING, ArbitrationService

NOW = datetime(2026, 11, 14, 9, 30, tzinfo=timezone.utc)


@pytest.fixture
def service(tmp_path):
    nodes = raw_mapping("ExportRegions_zh.json")
    grq = SimpleNamespace(mapping=lambda _: copy.deepcopy(nodes))
    return ArbitrationService(grq, tmp_path)


def test_current_next_and_hour_rollover(service):
    board = service.query("arbitration", now=NOW).arbitration_board
    assert len(board.entries) == 2
    assert board.entries[0].time.timestamp() <= NOW.timestamp() < board.entries[1].time.timestamp()
    assert all(r.mission and r.faction for r in board.entries)
    next_board = service.query("arbitration", now=board.entries[1].time).arbitration_board
    assert next_board.entries[0].node_id == board.entries[1].node_id


def test_today_uses_beijing_day(service):
    now = datetime(2026, 11, 14, 17, tzinfo=timezone.utc)
    entries = service.query("today_arbitration", now=now).arbitration_board.entries
    assert len(entries) == 24
    assert [r.time.astimezone(BEIJING).hour for r in entries] == list(range(24))
    assert all(r.time.astimezone(BEIJING).date() == now.astimezone(BEIJING).date() for r in entries)


def test_filtered_and_s_tier_are_next_ten(service):
    survival = service.query("arbitration", "生存", NOW).arbitration_board.entries
    assert len(survival) == 10 and all(r.mission == "生存" and r.time > NOW for r in survival)
    efficient = service.query("efficient_arbitration", now=NOW).arbitration_board.entries
    assert len(efficient) == 10 and all(
        r.grade == "S" and r.vitus_per_hour is not None and r.vitus_per_hour > 0 for r in efficient
    )
    with pytest.raises(UserInputError):
        service.query("arbitration", "不存在的类型", NOW)
    with pytest.raises(UserInputError):
        service.query("today_arbitration", "参数", NOW)


def test_legacy_manual_records_are_not_used_or_deleted(service):
    legacy = service.path.with_name("arbitration_overrides.json")
    legacy.parent.mkdir(parents=True, exist_ok=True)
    contents = '{"ClanNode3":{"grade":"S","vitus_per_minute":10}}'
    legacy.write_text(contents)
    again = ArbitrationService(service.grq, service.path.parents[1])
    assert again.stats_for("ClanNode3")["grade"] == "F"
    assert again.stats_for("ClanNode3")["vitus_per_hour"] is None
    assert legacy.read_text() == contents


def test_schedule_rejects_gaps_and_duplicates():
    with pytest.raises(ValueError):
        parse_schedule("3600,SolNode1\n10800,SolNode2")
    with pytest.raises(ValueError):
        parse_schedule("3600,SolNode1\n3600,SolNode2")


def test_public_snapshot_exact_rate_and_unmeasured_fallback(service):
    from nonebot_plugin_aawarframe.initialization.arbitration_rankings import BUILTIN

    assert len(BUILTIN) == 80
    assert len(service.rankings) == 80
    assert len(service.list_nodes()) == 88
    for key, ranking in BUILTIN.items():
        assert service.stats_for(key) == {
            "grade": ranking.grade,
            "vitus_per_hour": ranking.vitus_per_hour,
            "vitus_per_minute": ranking.vitus_per_hour / 60,
            "rating_source": "https://arbi.wf.wiki/leaderboard",
            "observed_on": "2026-12-30",
        }
    assert service.stats_for("SolNode711")["vitus_per_hour"] == 1745.2
    assert service.stats_for("SolNode43")["grade"] == "F"
    assert service.stats_for("SolNode43")["vitus_per_hour"] == 468.1
    missing = {
        "ClanNode3",
        "ClanNode7",
        "SolNode101",
        "SolNode16",
        "SolNode232",
        "SolNode233",
        "SolNode309",
        "SolNode6",
    }
    assert {
        key
        for key, node in service.nodes.items()
        if node.get("arbitration") is not None and key not in service.rankings
    } == missing
    for key in missing:
        assert service.stats_for(key) == {
            "grade": "F",
            "vitus_per_minute": None,
            "vitus_per_hour": None,
            "rating_source": "unmeasured",
        }


def test_mirror_defense_is_distinct_from_regular_defense(service):
    entries = service.query("arbitration", "镜像防御", NOW).arbitration_board.entries
    assert entries and all(e.mission == "镜像防御" for e in entries)
    assert {e.node_id for e in entries} <= {"SolNode450", "SolNode719"}
    regular = service.query("arbitration", "防御", NOW).arbitration_board.entries
    assert regular and all(e.mission == "防御" for e in regular)


def test_sanitized_snapshot_import_rejects_mismatched_mission(service):
    from nonebot_plugin_aawarframe.initialization.arbitration_rankings import SOURCE, read_rankings

    path = service.path
    path.parent.mkdir(parents=True, exist_ok=True)
    snapshot = {
        "source": SOURCE,
        "metric": "best_full_state_vitus_per_hour",
        "observed_on": "2027-01-01",
        "entries": [
            {
                "node_id": "SolNode711",
                "mission_type": "MT_SURVIVAL",
                "grade": "A-",
                "vitus_per_hour": 999.9,
            }
        ],
    }
    path.write_text(json.dumps(snapshot))
    assert read_rankings(path, service.nodes)["SolNode711"].vitus_per_hour == 999.9
    snapshot["entries"][0]["mission_type"] = "MT_DEFENSE"
    path.write_text(json.dumps(snapshot))
    assert read_rankings(path, service.nodes)["SolNode711"].vitus_per_hour == 1745.2
