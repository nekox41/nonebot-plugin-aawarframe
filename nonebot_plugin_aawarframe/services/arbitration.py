# Desc: 查询仲裁排期与经核实的节点评级、生息效率。
# Date: 2026-11-14
# Author: Aameow

import bisect
import gzip
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..initialization.arbitration_rankings import mirror_defense_name, ranking_stats, read_rankings
from ..initialization.nodes import parse_schedule
from ..localization.resources import ASSETS
from ..models.arbitration import ArbitrationBoard, ArbitrationEntry
from ..models.common import Card, utcnow
from ..models.errors import UserInputError

BEIJING = timezone(timedelta(hours=8))


class ArbitrationService:
    def __init__(self, grq, directory):
        self.path = Path(directory) / "mappings/arbitration_rankings.json"
        self.grq = grq
        grq.arbitration = self
        self.nodes = {
            key: {
                **node,
                "missionName": mirror_defense_name(
                    key, node.get("missionType"), node["missionName"]
                ),
            }
            for key, node in grq.mapping("ExportRegions_zh.json").items()
        }
        with gzip.open(ASSETS / "arbitrations.csv.gz", "rt", encoding="utf-8") as stream:
            self.schedule = parse_schedule(stream.read())
        self._node_ids = {id(v): k for k, v in self.nodes.items()}
        self.stamps = [r[0] for r in self.schedule]
        self.rankings = read_rankings(self.path, self.nodes)

    def list_nodes(self):
        return [
            {**node, "id": key, "arbitration": self.stats_for(key)}
            for key, node in self.nodes.items()
            if node.get("arbitration") is not None
        ]

    def query(self, feature, argument="", now=None):
        now = now or utcnow()
        stamp = int(now.timestamp())
        index = bisect.bisect_right(self.stamps, stamp) - 1
        if index < 0 or stamp >= self.stamps[-1] + 3600:
            raise UserInputError("当前时间超出仲裁时间表范围，请更新资源数据。")
        board = ArbitrationBoard()
        title = "仲裁"
        if feature == "arbitration" and not argument.strip():
            rows = self.schedule[index : index + 2]
            board.current = True
        elif feature == "today_arbitration":
            if argument.strip():
                raise UserInputError("用法：仲裁 今日")
            title = "今日仲裁"
            day = now.astimezone(BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)
            start, end = int(day.timestamp()), int((day + timedelta(days=1)).timestamp())
            rows = self.schedule[
                bisect.bisect_left(self.stamps, start) : bisect.bisect_left(self.stamps, end)
            ]
            if len(rows) != 24:
                raise UserInputError("今天的仲裁时间表不完整，请更新资源数据。")
        else:
            if feature == "efficient_arbitration":
                if argument.strip():
                    raise UserInputError("用法：仲裁 高效")
                title = "高效仲裁"

                def predicate(node):
                    return self._stats(node)["grade"] == "S"
            else:
                query = argument.strip()
                matches = {
                    n["missionType"]
                    for n in self.nodes.values()
                    if query in {n["missionType"], n["missionName"]}
                }
                synonyms = {
                    "资源回收": "MT_PURIFY",
                    "回收": "MT_PURIFY",
                    "转换": "MT_ALCHEMY",
                    "覆涌": "MT_VOID_CASCADE",
                    "洪流": "MT_CORRUPTION",
                }
                if query in synonyms:
                    matches = {synonyms[query]}
                if not matches:
                    raise UserInputError(
                        "未找到此任务类型。用法：仲裁 / 仲裁 今日 / 仲裁 高效 / 仲裁 任务类型（如 生存、防御、中断）。"
                    )
                title = "仲裁 · " + query

                def predicate(node):
                    if query in {"防御", "镜像防御"}:
                        return node["missionName"] == query
                    return node["missionType"] in matches

            rows = []
            for row in self.schedule[index + 1 :]:
                node = self.nodes[row[1]]
                if predicate(node):
                    rows.append(row)
                if len(rows) == 10:
                    break
        for i, (start, key) in enumerate(rows):
            node = self.nodes[key]
            end = datetime.fromtimestamp(start + 3600, timezone.utc)
            remaining = max(0, math.ceil((end - now).total_seconds()))
            remaining = math.ceil(remaining / 10) * 10
            stats = self.stats_for(key)
            board.entries.append(
                ArbitrationEntry(
                    node_id=key,
                    node=node["name"],
                    planet=node["systemName"],
                    mission=node["missionName"],
                    faction=node.get("factionName") or node.get("faction") or "无派系",
                    time=datetime.fromtimestamp(start, timezone.utc),
                    remaining=f"{remaining // 60}分{remaining % 60:02d}秒",
                    label=("当前" if i == 0 else "下一场") if board.current else "",
                    grade=stats["grade"],
                    vitus_per_minute=stats["vitus_per_minute"],
                    vitus_per_hour=stats["vitus_per_hour"],
                    rating_source=stats["rating_source"],
                )
            )
        notes = []
        if not board.current and feature != "today_arbitration" and len(rows) < 10:
            notes.append(f"时间表剩余符合条件的任务只有 {len(rows)} 个。")
        card = Card(
            title=title,
            source="https://browse.wf/arbys.txt",
            fetched_at=now,
            arbitration_board=board,
            notes=notes,
        )
        if board.current and rows:
            card.render_cache_until = datetime.fromtimestamp(rows[0][0] + 3600, timezone.utc)
        return card

    def stats_for(self, key):
        if self.nodes[key]["arbitration"] is None:
            return None
        return ranking_stats(self.rankings.get(key))

    def _stats(self, node):
        return self.stats_for(self._node_ids[id(node)])
