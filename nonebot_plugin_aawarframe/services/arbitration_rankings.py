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


# User-supplied public leaderboard screenshot, 2026-12-30, all dates.
# The mission view selects each node's best run by full-state expected Vitus/hour.
# IDs verified against the offline ExportRegions catalogue; incomplete rows omitted.
BUILTIN = {
    "SolNode711": Ranking("MT_SURVIVAL", "S", 1745.2, SNAPSHOT_DATE),  # Terrorem
    "ClanNode14": Ranking("MT_SURVIVAL", "S", 1588.5, SNAPSHOT_DATE),  # Amarna
    "SolNode405": Ranking("MT_SURVIVAL", "S", 1565.5, SNAPSHOT_DATE),  # Ani
    "SolNode409": Ranking("MT_SURVIVAL", "S", 1557.6, SNAPSHOT_DATE),  # Mot
    "SolNode94": Ranking("MT_SURVIVAL", "S", 1507.6, SNAPSHOT_DATE),  # Apollodorus
    "ClanNode23": Ranking("MT_SURVIVAL", "S", 1400.0, SNAPSHOT_DATE),  # Gabii
    "ClanNode1": Ranking("MT_SURVIVAL", "S", 1390.3, SNAPSHOT_DATE),  # Malva
    "ClanNode13": Ranking("MT_SURVIVAL", "S", 1348.6, SNAPSHOT_DATE),  # Piscinas
    "ClanNode17": Ranking("MT_SURVIVAL", "S", 1310.3, SNAPSHOT_DATE),  # Assur
}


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
