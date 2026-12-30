"""Validated node-level snapshots of the public arbitration leaderboard.

Only node-level facts are retained; no individual run or player data.
"""

import json
import logging
import math
from datetime import date
from pathlib import Path
from typing import NamedTuple

logger = logging.getLogger(__name__)

SOURCE = "https://arbi.wf.wiki/leaderboard"
SNAPSHOT_DATE = date(2026, 12, 30)
GRADES = {"S", "A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "D-", "F"}


class Ranking(NamedTuple):
    mission_type: str
    grade: str
    vitus_per_hour: float
    observed_on: date


# User-supplied leaderboard export, 2026-12-30 (80 unique nodes, 10 mission categories).
# Each node uses its highest full-state expected Vitus/hour with the matching grade.
# Exact node IDs and canonical mission types checked against the offline catalogue.
BUILTIN = {
    "ClanNode0": Ranking("MT_DEFENSE", "A+", 731.2, SNAPSHOT_DATE),
    "ClanNode1": Ranking("MT_SURVIVAL", "S", 1390.3, SNAPSHOT_DATE),
    "ClanNode10": Ranking("MT_EVACUATION", "F", 315.1, SNAPSHOT_DATE),
    "ClanNode11": Ranking("MT_SURVIVAL", "S", 1272.0, SNAPSHOT_DATE),
    "ClanNode12": Ranking("MT_EVACUATION", "F", 282.9, SNAPSHOT_DATE),
    "ClanNode13": Ranking("MT_SURVIVAL", "S", 1348.6, SNAPSHOT_DATE),
    "ClanNode14": Ranking("MT_SURVIVAL", "S", 1588.5, SNAPSHOT_DATE),
    "ClanNode15": Ranking("MT_DEFENSE", "A-", 550.6, SNAPSHOT_DATE),
    "ClanNode16": Ranking("MT_ARTIFACT", "S", 1562.4, SNAPSHOT_DATE),
    "ClanNode17": Ranking("MT_SURVIVAL", "S", 1310.3, SNAPSHOT_DATE),
    "ClanNode18": Ranking("MT_DEFENSE", "A+", 725.3, SNAPSHOT_DATE),
    "ClanNode19": Ranking("MT_SURVIVAL", "S", 1024.2, SNAPSHOT_DATE),
    "ClanNode2": Ranking("MT_DEFENSE", "A+", 774.6, SNAPSHOT_DATE),
    "ClanNode20": Ranking("MT_EVACUATION", "F", 35.8, SNAPSHOT_DATE),
    "ClanNode21": Ranking("MT_SURVIVAL", "S", 1135.8, SNAPSHOT_DATE),
    "ClanNode22": Ranking("MT_DEFENSE", "A+", 779.1, SNAPSHOT_DATE),
    "ClanNode23": Ranking("MT_SURVIVAL", "S", 1400.0, SNAPSHOT_DATE),
    "ClanNode24": Ranking("MT_DEFENSE", "A+", 741.0, SNAPSHOT_DATE),
    "ClanNode25": Ranking("MT_EXCAVATE", "F", 225.9, SNAPSHOT_DATE),
    "ClanNode4": Ranking("MT_DEFENSE", "S", 848.0, SNAPSHOT_DATE),
    "ClanNode5": Ranking("MT_SURVIVAL", "A+", 742.6, SNAPSHOT_DATE),
    "ClanNode6": Ranking("MT_DEFENSE", "A+", 756.6, SNAPSHOT_DATE),
    "ClanNode8": Ranking("MT_DEFENSE", "A+", 780.5, SNAPSHOT_DATE),
    "ClanNode9": Ranking("MT_SURVIVAL", "S", 1257.4, SNAPSHOT_DATE),
    "SettlementNode11": Ranking("MT_DEFENSE", "A", 647.2, SNAPSHOT_DATE),
    "SettlementNode3": Ranking("MT_SURVIVAL", "S", 1148.6, SNAPSHOT_DATE),
    "SolNode100": Ranking("MT_SURVIVAL", "S", 805.6, SNAPSHOT_DATE),
    "SolNode106": Ranking("MT_TERRITORY", "S", 1040.8, SNAPSHOT_DATE),
    "SolNode118": Ranking("MT_ARTIFACT", "S", 1427.1, SNAPSHOT_DATE),
    "SolNode122": Ranking("MT_DEFENSE", "A", 699.6, SNAPSHOT_DATE),
    "SolNode123": Ranking("MT_SURVIVAL", "S", 1042.0, SNAPSHOT_DATE),
    "SolNode125": Ranking("MT_DEFENSE", "A+", 746.4, SNAPSHOT_DATE),
    "SolNode130": Ranking("MT_DEFENSE", "A-", 558.2, SNAPSHOT_DATE),
    "SolNode146": Ranking("MT_SURVIVAL", "S", 1133.9, SNAPSHOT_DATE),
    "SolNode147": Ranking("MT_TERRITORY", "S", 873.6, SNAPSHOT_DATE),
    "SolNode149": Ranking("MT_DEFENSE", "A+", 756.7, SNAPSHOT_DATE),
    "SolNode164": Ranking("MT_DEFENSE", "A+", 752.3, SNAPSHOT_DATE),
    "SolNode166": Ranking("MT_SURVIVAL", "S", 1225.6, SNAPSHOT_DATE),
    "SolNode167": Ranking("MT_PURIFY", "S", 1521.3, SNAPSHOT_DATE),
    "SolNode17": Ranking("MT_DEFENSE", "A", 687.3, SNAPSHOT_DATE),
    "SolNode172": Ranking("MT_TERRITORY", "S", 1303.3, SNAPSHOT_DATE),
    "SolNode177": Ranking("MT_ARTIFACT", "S", 1781.7, SNAPSHOT_DATE),
    "SolNode18": Ranking("MT_TERRITORY", "F", 369.5, SNAPSHOT_DATE),
    "SolNode185": Ranking("MT_TERRITORY", "F", 289.9, SNAPSHOT_DATE),
    "SolNode187": Ranking("MT_SURVIVAL", "S", 1092.5, SNAPSHOT_DATE),
    "SolNode195": Ranking("MT_DEFENSE", "A+", 706.5, SNAPSHOT_DATE),
    "SolNode211": Ranking("MT_TERRITORY", "A+", 725.3, SNAPSHOT_DATE),
    "SolNode212": Ranking("MT_DEFENSE", "A", 673.0, SNAPSHOT_DATE),
    "SolNode216": Ranking("MT_EXCAVATE", "F", 101.0, SNAPSHOT_DATE),
    "SolNode22": Ranking("MT_DEFENSE", "A", 638.7, SNAPSHOT_DATE),
    "SolNode224": Ranking("MT_TERRITORY", "S", 804.3, SNAPSHOT_DATE),
    "SolNode23": Ranking("MT_TERRITORY", "S", 1163.9, SNAPSHOT_DATE),
    "SolNode230": Ranking("MT_CORRUPTION", "A-", 574.7, SNAPSHOT_DATE),
    "SolNode25": Ranking("MT_TERRITORY", "S", 1240.4, SNAPSHOT_DATE),
    "SolNode26": Ranking("MT_DEFENSE", "A+", 705.3, SNAPSHOT_DATE),
    "SolNode30": Ranking("MT_ARTIFACT", "A", 686.8, SNAPSHOT_DATE),
    "SolNode302": Ranking("MT_SURVIVAL", "S", 943.1, SNAPSHOT_DATE),
    "SolNode305": Ranking("MT_DEFENSE", "A", 655.6, SNAPSHOT_DATE),
    "SolNode308": Ranking("MT_ARTIFACT", "S", 1170.1, SNAPSHOT_DATE),
    "SolNode39": Ranking("MT_EXCAVATE", "F", 236.1, SNAPSHOT_DATE),
    "SolNode402": Ranking("MT_DEFENSE", "A", 673.6, SNAPSHOT_DATE),
    "SolNode405": Ranking("MT_SURVIVAL", "S", 1565.5, SNAPSHOT_DATE),
    "SolNode408": Ranking("MT_DEFENSE", "A", 685.8, SNAPSHOT_DATE),
    "SolNode409": Ranking("MT_SURVIVAL", "S", 1557.6, SNAPSHOT_DATE),
    "SolNode412": Ranking("MT_TERRITORY", "A+", 707.2, SNAPSHOT_DATE),
    "SolNode42": Ranking("MT_DEFENSE", "A+", 702.1, SNAPSHOT_DATE),
    "SolNode43": Ranking("MT_TERRITORY", "F", 468.1, SNAPSHOT_DATE),
    "SolNode450": Ranking("MT_DEFENSE", "S", 1632.1, SNAPSHOT_DATE),
    "SolNode46": Ranking("MT_DEFENSE", "A+", 750.5, SNAPSHOT_DATE),
    "SolNode64": Ranking("MT_TERRITORY", "S", 1173.9, SNAPSHOT_DATE),
    "SolNode707": Ranking("MT_DEFENSE", "A+", 702.7, SNAPSHOT_DATE),
    "SolNode711": Ranking("MT_SURVIVAL", "S", 1745.2, SNAPSHOT_DATE),
    "SolNode718": Ranking("MT_ALCHEMY", "A-", 562.3, SNAPSHOT_DATE),
    "SolNode719": Ranking("MT_DEFENSE", "S", 1078.5, SNAPSHOT_DATE),
    "SolNode72": Ranking("MT_DEFENSE", "A", 642.5, SNAPSHOT_DATE),
    "SolNode81": Ranking("MT_SURVIVAL", "S", 1165.7, SNAPSHOT_DATE),
    "SolNode85": Ranking("MT_TERRITORY", "A-", 572.4, SNAPSHOT_DATE),
    "SolNode87": Ranking("MT_ARTIFACT", "S", 1135.4, SNAPSHOT_DATE),
    "SolNode94": Ranking("MT_SURVIVAL", "S", 1507.6, SNAPSHOT_DATE),
    "SolNode96": Ranking("MT_SURVIVAL", "S", 1257.5, SNAPSHOT_DATE),
}

# The underlying game export classifies these two nodes as MT_DEFENSE;
# the verified leaderboard identifies their actual subtype as Mirror Defense.
MIRROR_DEFENSE_NODES = frozenset({"SolNode450", "SolNode719"})


def read_rankings(path: Path, nodes: dict) -> dict[str, Ranking]:
    """Read an explicitly provided, sanitized source snapshot (no network IO)."""
    result = dict(BUILTIN)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if set(data) != {"source", "metric", "observed_on", "entries"}:
                raise ValueError("unexpected snapshot fields")
            if data["source"] != SOURCE or data["metric"] != "best_full_state_vitus_per_hour":
                raise ValueError("unknown metric or data source")
            observed = date.fromisoformat(data["observed_on"])
            updated = {}
            for row in data["entries"]:
                if set(row) != {"node_id", "mission_type", "grade", "vitus_per_hour"}:
                    raise ValueError("unexpected ranking fields")
                key, mission, grade, rate = (
                    row["node_id"],
                    row["mission_type"],
                    row["grade"],
                    row["vitus_per_hour"],
                )
                if (
                    key in updated
                    or key not in nodes
                    or nodes[key].get("arbitration") is None
                    or nodes[key].get("missionType") != mission
                    or grade not in GRADES
                    or isinstance(rate, bool)
                    or not isinstance(rate, (int, float))
                    or not math.isfinite(rate)
                    or rate < 0
                ):
                    raise ValueError("invalid or duplicate node, mission, grade or rate")
                updated[key] = Ranking(mission, grade, float(rate), observed)
            for key, ranking in updated.items():
                if key not in result or ranking.observed_on >= result[key].observed_on:
                    result[key] = ranking
        except (ValueError, TypeError, KeyError, OSError, OverflowError):
            logger.warning("仲裁排行榜快照无效，保留内置已核实记录")
    return {
        key: ranking
        for key, ranking in result.items()
        if key in nodes
        and nodes[key].get("arbitration") is not None
        and nodes[key].get("missionType") == ranking.mission_type
    }


def ranking_stats(ranking: Ranking | None) -> dict:
    if ranking is None:
        return {
            "grade": "F",
            "vitus_per_minute": None,
            "vitus_per_hour": None,
            "rating_source": "unmeasured",
        }
    return {
        "grade": ranking.grade,
        "vitus_per_minute": ranking.vitus_per_hour / 60,
        "vitus_per_hour": ranking.vitus_per_hour,
        "rating_source": SOURCE,
        "observed_on": ranking.observed_on.isoformat(),
    }


def mirror_defense_name(node_id: str, mission_type: str | None, fallback: str) -> str:
    if node_id in MIRROR_DEFENSE_NODES and mission_type == "MT_DEFENSE":
        return "镜像防御"
    return fallback
