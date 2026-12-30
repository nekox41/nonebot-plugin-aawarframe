import hashlib
import io
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image

from nonebot_plugin_aawarframe.models.common import Card, DataStatus, Section, Snapshot
from nonebot_plugin_aawarframe.models.operations import OperationBoard, OperationTask
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer
from nonebot_plugin_aawarframe.rendering.weekly_cache import WeeklyImages
from nonebot_plugin_aawarframe.services.archimedea import PREFIX, build_archimedea, modifier_row
from nonebot_plugin_aawarframe.services.clan import build_clan
from nonebot_plugin_aawarframe.services.public_weeklies import (
    PUBLIC_WEEKLY_FEATURES,
    classify,
    feature_key,
)
from nonebot_plugin_aawarframe.services.steel_path import build_steel_path
from nonebot_plugin_aawarframe.services.weekly import week_bounds
from nonebot_plugin_aawarframe.services.weekly_rewards import clan_region_name

NOW = datetime(2026, 12, 30, 1, tzinfo=UTC)
START, END = week_bounds(NOW)


def sample(feature: str) -> Card:
    shared = {
        "source": "public snapshot",
        "fetched_at": NOW,
        "render_cache_until": END,
        "rotation_expiry": END,
    }
    if feature == "weekly_report":
        return Card(
            title="周报",
            weekly_report=True,
            sections=[
                Section(title="沉沦之地", rows=[["普通", "赋能", ""]]),
                Section(title="娜塔喀萨商店", rows=[["Forma", "", "1 声望"]]),
                Section(title="氏族周奖励", rows=[["夜灵晶体蓝图", "", "2,000"]]),
            ],
            **shared,
        )
    if feature == "archon":
        return Card(
            title="执刑官猎杀",
            operation_board=OperationBoard(
                kind="archon",
                boss="尼拉",
                reward="琥珀执刑官源力石",
                expiry=END,
                remaining="4天 06:59",
                tasks=[OperationTask(number=i, mission="救援", node="节点") for i in range(1, 4)],
            ),
            **shared,
        )
    if feature in {"deep", "temporal"}:
        return Card(
            title="深层科研" if feature == "deep" else "时光科研",
            archimedea_mode=True,
            archimedea_activation=START,
            archimedea_expiry=END,
            archimedea_remaining="4天 06:59",
            sections=[
                *[
                    Section(title=f"{i}. 救援 · 并存者", rows=[["风险", "条件", "说明"]])
                    for i in range(1, 4)
                ],
                Section(
                    title="个人变量",
                    rows=[["个人", f"条件 {i}", "说明"] for i in range(4)],
                ),
            ],
            **shared,
        )
    if feature == "acrithis_shop":
        return Card(
            title="言录使商店",
            vendor_kind=feature,
            sections=[Section(title="", rows=[[f"物品 {i}", "1", "5"] for i in range(5)])],
            **(shared | {"render_cache_until": NOW + timedelta(minutes=5)}),
        )
    if feature == "circuit":
        return Card(
            title="无尽回廊 · 每周奖励",
            weekly_mode=True,
            sections=[
                Section(
                    title=title,
                    rows=[["本周", "甲 / 乙 / 丙"], ["下周", "丁 / 戊 / 己"]],
                )
                for title in ("普通回廊", "钢铁回廊")
            ],
            **shared,
        )
    if feature == "incarnons":
        return Card(
            title="灵化武器 · 周轮换",
            weekly_mode=True,
            sections=[
                Section(
                    title="每周灵化武器",
                    highlighted_rows=[1],
                    rows=[[f"第 {i} 周", "甲", "乙", "丙", "丁", "戊"] for i in range(1, 10)],
                )
            ],
            **shared,
        )
    if feature == "clan":
        return Card(
            title="氏族每周奖励",
            weekly_mode=True,
            sections=[
                Section(
                    title=f"{when} · 双倍区域 地球",
                    rows=[[f"奖励 {i}", "5", str(100 * i)] for i in range(1, 5)],
                )
                for when in ("本周", "下周")
            ],
            **shared,
        )
    if feature == "calendar":
        return Card(
            title="1999 每周日历 · 夏季",
            weekly_mode=True,
            sections=[Section(title="7 月", rows=[["07-05", "任务", "击杀敌人"]])],
            **shared,
        )
    assert feature == "steel_path"
    return build_steel_path(Snapshot(data={}, source="fixed rotation", fetched_at=NOW), NOW)


@pytest.mark.parametrize("feature", sorted(PUBLIC_WEEKLY_FEATURES))
def test_all_current_public_weekly_editions_classify(feature):
    card = sample(feature)
    assert feature_key(card) == feature
    edition = classify(card, NOW)
    assert edition and edition.feature == feature
    assert edition.expiry == END
    assert edition.width == (1800 if feature == "weekly_report" else 1200)
    assert edition.card.render_cache_until == END
    assert edition.card.rotation_expiry == END
    assert edition.card.fetched_at == card.fetched_at
    assert edition.card is not card


@pytest.mark.parametrize("feature", sorted(PUBLIC_WEEKLY_FEATURES))
def test_stale_partial_and_expired_editions_are_not_eligible(feature):
    card = sample(feature)
    assert classify(card.model_copy(update={"stale": True}), NOW) is None
    assert classify(card.model_copy(update={"notes": ["部分数据暂缺。"]}), NOW) is None
    assert classify(card.model_copy(update={"status": DataStatus.EMPTY}), NOW) is None
    assert (
        classify(card.model_copy(update={"fetched_at": START - timedelta(seconds=1)}), NOW) is None
    )
    assert classify(card.model_copy(update={"fetched_at": NOW + timedelta(seconds=1)}), NOW) is None
    assert classify(card, END) is None


def test_public_classification_rejects_mixed_daily_or_partial_features():
    card = sample("calendar")
    card.sections[0].rows[0][2] = "任务说明暂缺：unknown"
    assert feature_key(card) == "calendar" and classify(card, NOW) is None
    card = sample("weekly_report")
    card.render_cache_until = NOW + timedelta(minutes=3)
    assert classify(card, NOW) is None
    card = sample("weekly_report")
    card.nightwave_mode = True
    assert feature_key(card) is None
    card = sample("archon")
    card.operation_board.kind = "sortie"
    assert feature_key(card) is None
    card = sample("acrithis_shop")
    card.vendor_kind = "tenet_exchange"
    assert feature_key(card) is None
    card = sample("deep")
    card.archimedea_activation = None
    assert classify(card, NOW) is None
    card = sample("deep")
    card.sections[-1].rows.clear()
    card.sections[-1].notes = ["本期无个人变量。"]
    assert classify(card, NOW) is None
    card = sample("clan")
    card.sections.pop()
    assert classify(card, NOW) is None
    card = sample("circuit")
    card.sections[1].rows[1][1] = "下期轮换暂时无法确认"
    assert classify(card, NOW) is None


@pytest.mark.parametrize("feature", ["archon", "deep", "temporal"])
def test_weekly_projection_uses_absolute_refresh_not_rolling_duration(feature):
    card = sample(feature)
    edition = classify(card, NOW)
    assert edition
    original = card.operation_board.remaining if card.operation_board else card.archimedea_remaining
    renderer = CardRenderer()
    html = renderer.html(edition.card)
    assert original and original not in html
    assert (END + timedelta(hours=8)).strftime("%m-%d %H:%M") in html
    assert (
        card.operation_board.remaining == original
        if card.operation_board
        else card.archimedea_remaining == original
    )


def key(name):
    return hashlib.sha256(name.encode()).hexdigest()


def jpeg(width, color="white"):
    out = io.BytesIO()
    Image.new("RGB", (width, 32), color).save(out, "JPEG")
    return out.getvalue()


def test_weekly_files_are_namespaced_by_feature_theme_utc_week_and_content(tmp_path):
    storage = WeeklyImages(tmp_path)
    archon = jpeg(1200)
    deep = jpeg(1200, "red")
    report = jpeg(1800)
    storage.save(END, "lacuna", key("a"), archon, feature="archon", width=1200)
    storage.save(END, "relay", key("a"), archon, feature="archon")
    storage.save(END, "lacuna", key("a"), deep, feature="deep")
    storage.save(END, "lacuna", key("a"), report)
    assert storage.read(END, "lacuna", key("a"), feature="archon") == archon
    assert storage.read(END, "lacuna", key("a"), feature="deep") == deep
    assert storage.read(END, "lacuna", key("a")) == report
    assert storage.read(END, "lacuna", key("a"), feature="archon", width=1800) is None
    storage.save(END, "lacuna", key("b"), deep, feature="archon")
    assert storage.read(END, "lacuna", key("a"), feature="archon") is None
    assert storage.read(END, "relay", key("a"), feature="archon") == archon
    assert storage.read(END, "lacuna", key("b"), feature="archon") == deep
    assert storage.read(END, "lacuna", key("a"), feature="deep") == deep
    new_end = END + timedelta(days=7)
    storage.save(new_end, "lacuna", key("c"), archon, feature="archon")
    assert storage.read(END, "lacuna", key("b"), feature="archon") is None
    assert storage.read(END, "relay", key("a"), feature="archon") is None
    assert storage.read(END, "lacuna", key("a"), feature="deep") == deep
    assert storage.read(END, "lacuna", key("a")) == report
    assert WeeklyImages(tmp_path).read(new_end, "lacuna", key("c"), feature="archon") == archon


def test_weekly_files_reject_bad_dimensions_corruption_and_invalid_namespace(tmp_path):
    storage = WeeklyImages(tmp_path)
    storage.save(END, "lacuna", key("a"), jpeg(1800), feature="archon")
    storage.save(END, "lacuna", key("a"), jpeg(1200), feature="nightwave")
    storage.save(END, "lacuna", "../bad", jpeg(1200), feature="archon")
    assert not list(tmp_path.glob("*.jpg"))
    storage.save(END, "lacuna", key("a"), jpeg(1200), feature="archon")
    storage.path(END, "lacuna", key("a"), feature="archon").write_bytes(b"not a jpeg")
    assert storage.read(END, "lacuna", key("a"), feature="archon") is None


def test_clan_week_number_does_not_label_previous_or_future_as_current():
    week = (START - datetime(2014, 2, 10, tzinfo=UTC)).days // 7

    def data_for(offset):
        return {
            "WeekCount": week + offset,
            "BonusRegion": "UnknownRegion",
            "Rewards": [
                {
                    "Reward": "/Lotus/StoreItems/Upgrades/Mods/FusionBundles/UncommonFusionBundle",
                    "ItemCount": 10 + offset,
                    "PointThreshold": 500,
                }
            ],
        }

    snapshot = Snapshot(
        data={"WeeklyVaultBonusRewards": [data_for(1), data_for(-1), data_for(0)]},
        source="fixture",
        fetched_at=NOW,
    )
    card = build_clan(snapshot, NOW)
    assert card.sections[0].rows[0][:2] == ["Endo", "500"]
    assert card.sections[1].rows[0][:2] == ["Endo", "550"]
    snapshot.data["WeeklyVaultBonusRewards"].pop()
    card = build_clan(snapshot, NOW)
    assert card.status == DataStatus.EMPTY
    assert not card.sections[0].rows
    assert card.sections[1].rows[0][:2] == ["Endo", "550"]
    assert classify(card, NOW) is None


def test_new_range_modifier_uses_verified_patch_fallback_only_when_missing(monkeypatch):
    key = PREFIX + "PersonalMod_RangeDebuff"
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.services.archimedea.translate", lambda value: value
    )
    assert modifier_row("个人", key, "RangeDebuff") == ["个人", "咫尺之限", "技能范围降低 50%。"]
    # A future published game-language update supersedes the patch fallback.
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.services.archimedea.translate",
        lambda value: "新正式描述" if value.endswith("_Desc") else "新正式名称",
    )
    assert modifier_row("个人", key, "RangeDebuff") == ["个人", "新正式名称", "新正式描述"]


def test_actual_lab_defense_variant_and_clan_region_share_chinese_mapping():
    raw = {
        "Activation": START.isoformat(),
        "Expiry": END.isoformat(),
        "Type": "CT_LAB",
        "Missions": [
            {
                "missionType": "MT_DEFENSE",
                "faction": "FC_MITW",
                "difficulties": [
                    {"type": "CD_NORMAL", "deviation": "HarshWords", "risks": ["Deflectors"]},
                ],
            }
        ],
        "Variables": ["RangeDebuff"],
    }
    snapshot = Snapshot(data={"Conquests": [raw]}, source="public fixture", fetched_at=NOW)
    card = build_archimedea(snapshot, "CT_LAB", NOW)
    assert card.sections[0].title.startswith("1. 镜像防御 · ")
    assert card.sections[-1].rows[0] == ["个人", "咫尺之限", "技能范围降低 50%。"]
    raw["Type"] = "CT_HEX"
    temporal = build_archimedea(snapshot, "CT_HEX", NOW)
    assert temporal.sections[0].title.startswith("1. 防御 · ")
    assert clan_region_name("/Lotus/Language/Locations/DeepSpace") == "面纱比邻星"
