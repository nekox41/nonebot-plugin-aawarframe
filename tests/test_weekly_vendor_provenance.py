"""A date alone is not evidence that a weekly vendor or reward table is complete."""

from datetime import UTC, datetime, timedelta

import pytest

from nonebot_plugin_aawarframe.services.vendor_rotations import (
    Revision,
    VendorRotations,
    _descendia_report,
    nata_offers,
    weekly,
)
from nonebot_plugin_aawarframe.services.weekly_rewards import DESCENDIA_REPORTS

MON = datetime(2027, 1, 4, tzinfo=UTC)
NOW = MON + timedelta(days=1)


def nata_fixture():
    source = (
        "{{#vardefine:NatahgasaObserved|January 4, 2027}}"
        "{{#vardefine:NatahgasaItem1|Omni Forma}}"
        "{{#vardefine:NatahgasaItem2|5 X 20,000 Kuva}}"
        "{{#var:NatahgasaItem1}}{{#var:NatahgasaItem2}}"
    )
    prices = (
        ";Weekly Rotation - Updated January, 4th\n"
        "{{OfferingsBox|x.png|Omni Forma|Omni Forma|Chips|20|currency2=Foo|cost2=10}}"
        "{{OfferingsBox|y.png|Kuva|5 X 20000 Kuva|Foo|7|currency2=Chips|cost2=5}}"
        "{{PrettyCollapsible/End}}"
    )
    return source, prices


def test_nata_requires_independently_declared_slots_and_both_prices():
    source, prices = nata_fixture()
    assert nata_offers(Revision(NOW, source), Revision(NOW, prices), MON, NOW) == [
        ("Omni Forma", 1, (20, "Chips"), (10, "Foo")),
        ("Kuva", 100000, (7, "Foo"), (5, "Chips")),
    ]
    for bad in (
        source.replace("{{#vardefine:NatahgasaItem2|5 X 20,000 Kuva}}", ""),
        source.replace("5 X 20,000 Kuva", "Omni Forma"),
        source.replace("{{#var:NatahgasaItem2}}", ""),
        source.replace("January 4", "January 5"),
        source + "{{#vardefine:NatahgasaItem2|5 X 20,000 Kuva}}",
    ):
        assert nata_offers(Revision(NOW, bad), Revision(NOW, prices), MON, NOW) == []
    duplicate = prices.replace("|y.png|Kuva|5 X 20000 Kuva|", "|y.png|Omni Forma|Omni Forma|")
    for bad in (
        prices.replace("|cost2=10", ""),
        duplicate,
        prices.replace("|currency2=Foo", "|currency2=Chips"),
        prices.replace("|cost2=10", "|cost2=10|cost2=11"),
        prices.replace("January, 4th", "January, 5th"),
        prices.replace("5 X 20000 Kuva", "X Kuva"),
    ):
        assert nata_offers(Revision(NOW, source), Revision(NOW, bad), MON, NOW) == []


def test_single_row_is_never_a_complete_nata_inventory():
    source, prices = nata_fixture()
    source = source.replace("{{#vardefine:NatahgasaItem2|5 X 20,000 Kuva}}", "").replace(
        "{{#var:NatahgasaItem2}}", ""
    )
    prices = prices.replace(
        "{{OfferingsBox|y.png|Kuva|5 X 20000 Kuva|Foo|7|currency2=Chips|cost2=5}}", ""
    )
    assert nata_offers(Revision(NOW, source), Revision(NOW, prices), MON, NOW) == []


def test_acrithis_selected_quote_duplicates_are_not_last_write_wins():
    names = ["A", "B", "C", "D", "E"]
    observed = "{{#vardefine:AcrithisObserved|January 4, 2027}}" + "".join(
        "{{#vardefine:AcrithisItem%d|%s}}" % (i, name) for i, name in enumerate(names, 1)
    )
    catalogue = "".join(
        "{{AcrithisOffering|match=%s|currency=Pathos Clamp|cost=5}}" % name for name in names
    )
    assert len(weekly(Revision(NOW, observed), catalogue, MON, NOW)) == 5
    duplicate = "{{AcrithisOffering|match=A|currency=Pathos Clamp|cost=6}}"
    assert weekly(Revision(NOW, observed), catalogue + duplicate, MON, NOW) == []
    assert weekly(Revision(NOW, observed), catalogue + "<!--" + duplicate + "-->", MON, NOW)


def descendia_fixture():
    start = """===This Week's Missions (1/4/2027)===
{| class="wikitable"
! colspan="6" |Week Of: 1/4/2027
|-
!#
!Mission Title
!Penance
!Notes
!Normal Reward
!Steel Path Reward
"""
    # Blank non-reward floors are only harmless when the independent reward-slot
    # description confirms that those floors don't carry a weekly reward.
    reward_floors = {2, 4, 6, 9, 11, 13, 16, 18, 20, 21}
    floors = [
        f"|-\n|{floor}\n|mission\n|\n|\n|"
        + (
            "50x {{Resource|Vosfor}}\n|{{Resource|Omni Forma}} Blueprint\n"
            if floor in reward_floors
            else "\n|\n"
        )
        for floor in range(1, 22)
    ]
    end = """|}
==Mechanics==
The Tower of Hell has 21 floors, called '''Infernums'''.
==Rewards==
*Normal:
**Infernums 2, 4, 9, 11, 16, and 18:
***{{Resource|Never copied from a pool}}
**Infernums 6 and 13:
***{{Arcane|Unreported Arcane}}
**Infernum 20:
***{{Resource|Other Possible Reward}}
**Infernum 21:
***{{Resource|Forma}} Blueprint
*[[The Steel Path]]:
**Infernums 2, 4, 6, 9, 11, 13, 16, 18, 20, and 21:
***{{Resource|Other Possible Reward}}
==Notes==
"""
    return start, floors, end


def test_descendia_complete_requires_all_expected_floors_and_both_routes():
    start, rows, end = descendia_fixture()
    content = start + "".join(rows) + end
    full = _descendia_report(Revision(NOW, content), MON, NOW)
    assert full.complete and len(full.floors) == 10
    assert full.floors[2] == (("Vosfor", 50, False), ("Omni Forma", 1, True))
    assert "Never copied" not in str(full.floors)
    for raw in (
        content.replace(rows[1], ""),
        content.replace(rows[1], rows[1].replace("{{Resource|Omni Forma}} Blueprint", "")),
        content.replace(rows[1], rows[1].replace("{{Resource|Omni Forma}}", "[[Unknown]]")),
        content.replace(rows[0], ""),
        content.replace(rows[1], rows[1] * 2),
        content.split("==Rewards==")[0],
    ):
        report = _descendia_report(Revision(NOW, raw), MON, NOW)
        assert report.floors and not report.complete
        assert 20 in report.floors
    duplicate = _descendia_report(Revision(NOW, content.replace(rows[1], rows[1] * 2)), MON, NOW)
    assert 2 not in duplicate.floors
    extra = content.replace("Week Of: 1/4/2027", "Week Of: 12/28/2026")
    assert not _descendia_report(Revision(NOW, extra), MON, NOW).floors


@pytest.mark.asyncio
async def test_descendia_recent_complete_cache_cannot_pin_on_partial_or_network_failure(
    monkeypatch,
):
    start, rows, end = descendia_fixture()
    service = VendorRotations(None, now=lambda: NOW)
    clock, current = [0.0], [start + "".join(rows) + end]
    service.cache.clock = lambda: clock[0]

    async def revision(page):
        if current[0] is None:
            raise ConnectionError("temporary offline")
        return Revision(NOW, current[0])

    monkeypatch.setattr(service, "revision", revision)
    # A dated community summary must not replace a complete official table,
    # even when that official table is temporarily served from a stale cache.
    monkeypatch.setitem(
        DESCENDIA_REPORTS,
        MON.date().isoformat(),
        {"normal": [("Credits", 1, False)], "steel": [("Credits", 2, False)]},
    )
    output = await service.descendia()
    assert output[3]
    assert ["普通", "荧尘", "×500"] in output[1]
    clock[0] = 301
    current[0] = current[0].replace(rows[1], "")
    stale = await service.descendia()
    assert not stale[3] and stale[1] == output[1]
    clock[0] = 302
    current[0] = None
    lost = await service.descendia()
    assert not lost[3] and lost[1] == output[1]
    clock[0] = 1801
    lost = await service.descendia()
    assert not lost[3] and lost[1] == [["普通", "现金", ""], ["钢铁", "现金", "×2"]]
    await service.close()


@pytest.mark.asyncio
async def test_nata_crossing_reset_cannot_leak_old_prices(monkeypatch):
    source, prices = nata_fixture()
    now = [NOW]
    service = VendorRotations(None, now=lambda: now[0])

    async def revision(page):
        now[0] = MON + timedelta(weeks=1)
        return Revision(NOW, source if "Current" in page else prices)

    monkeypatch.setattr(service, "revision", revision)
    card = await service.natahgasa()
    assert not card.sections[0].rows
    assert card.rotation_expiry == MON + timedelta(weeks=2)
    assert card.notes and card.render_cache_until <= now[0] + timedelta(minutes=3)
    await service.close()


@pytest.mark.asyncio
async def test_nata_truncated_source_uses_only_bounded_stale_same_week(monkeypatch):
    original, prices = nata_fixture()
    source = [original]
    clock = [0.0]
    service = VendorRotations(None, now=lambda: NOW)
    service.cache.clock = lambda: clock[0]

    async def revision(page):
        return Revision(NOW, source[0] if "Current" in page else prices)

    monkeypatch.setattr(service, "revision", revision)
    full = await service.natahgasa()
    assert len(full.sections[0].rows) == 2 and not full.stale
    source[0] = original.replace("{{#vardefine:NatahgasaItem2|5 X 20,000 Kuva}}", "")
    clock[0] = 301
    stale = await service.natahgasa()
    assert stale.stale and stale.sections[0].rows == full.sections[0].rows
    assert stale.render_cache_until <= NOW + timedelta(minutes=3)
    clock[0] = 1801
    empty = await service.natahgasa()
    assert not empty.sections[0].rows and empty.notes
    assert empty.render_cache_until <= NOW + timedelta(minutes=3)
    await service.close()
