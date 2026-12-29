# 作用：展示本周与下周氏族奖励、积分门槛和双倍区域。
# 编写日期：2026-11-11
# 作者：Aameow

import re
from datetime import UTC, datetime

from ..models.common import DataStatus, Section, Snapshot, utcnow
from ..models.worldstate import VaultWeek
from ..worldstate.parsers.common import records
from .common import finish
from .weekly import item_name, week_bounds, weekly_card
from .weekly_rewards import clan_region_name

ENDO_BUNDLE = "/Lotus/StoreItems/Upgrades/Mods/FusionBundles/UncommonFusionBundle"


def build_clan(snapshot: Snapshot, now: datetime | None = None):
    now = now or utcnow()
    card = weekly_card(snapshot, "氏族每周奖励", now)
    start, _ = week_bounds(now)
    current_week = (start - datetime(2014, 2, 10, tzinfo=UTC)).days // 7
    weeks, warnings = records(snapshot.data, "WeeklyVaultBonusRewards", VaultWeek)
    if warnings:
        card.notes.append("部分氏族奖励暂时无法显示。")
    for index in (0, 1):
        matching = [week for week in weeks if week.week == current_week + index]
        if len(matching) != 1:
            title = "本周" if index == 0 else "下周"
            card.sections.append(Section(title=title, notes=[f"{title}奖励尚未公布。"]))
            if index == 0:
                card.status = DataStatus.EMPTY
            continue
        week = matching[0]
        region = clan_region_name(week.region)
        section = Section(
            title=f"{'本周' if index == 0 else '下周'} · 双倍区域 {region}",
            columns=["奖励", "数量", "所需积分"],
        )
        for reward in week.rewards:
            count = reward.count
            name = item_name(reward.reward)
            credits = re.search(r"/Credits/(\d+)Credits$", reward.reward)
            if credits:
                name, count = "现金", count * int(credits.group(1))
            elif reward.reward == ENDO_BUNDLE:
                name, count = "Endo", count * 50
            section.rows.append(
                [
                    name,
                    f"{count:,}",
                    f"{reward.threshold:,}" if reward.threshold is not None else "—",
                ]
            )
        card.sections.append(section)
    return finish(card)
