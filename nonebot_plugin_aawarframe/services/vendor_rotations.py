"""Reported vendor inventories. Never derive a random valence roll from the clock."""

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from ..infrastructure.cache import AsyncTTLCache
from ..models.common import Card, Section, Snapshot, utcnow
from .weekly_rewards import descent_evidence_status, descent_rows, vendor_name

log = logging.getLogger(__name__)
API = "https://wiki.warframe.com/api.php"
FEATURES = {
    "tenet_exchange": "信条兑换",
    "coda_exchange": "终幕兑换",
    "acrithis_shop": "言录使商店",
}
PAGES = {
    "tenet_exchange": "Tenet Weapons",
    "coda_exchange": "Coda Weapons",
    "acrithis_shop": "Acrithis/Current Offerings",
}
TENET = tuple("Tenet " + n for n in ("Ferrox", "Grigori", "Livia", "Exec", "Agendus"))
CODA = (
    tuple("Coda " + n for n in ("Catabolyst", "Hema", "Mire", "Motovore", "Pox", "Sporothrix"))
    + ("Dual Coda Torxica",),
    tuple(
        "Coda " + n
        for n in ("Bassocyst", "Bubonico", "Caustacyst", "Hirudo", "Pathocyst", "Synapse", "Tysis")
    ),
)
ELEMENT = {
    "Heat": "火焰",
    "Cold": "冰冻",
    "Electricity": "电击",
    "Toxin": "毒素",
    "Impact": "冲击",
    "Magnetic": "磁力",
    "Radiation": "辐射",
}
TABLE = re.compile(r"<table\b[^>]*>(.*?)</table>", re.I | re.S)
ROW = re.compile(
    r"<tr>\s*<td>\s*(?:\{\{Weapon\|([^{}|]+)\}\}|([^<{}]+?))\s*</td>\s*"
    r"<td>\s*\{\{D\|([A-Za-z]+)\}\}\s*</td>\s*"
    r"<td>\s*\{\{ValenceBonusPercentageColor\|(\d{1,2}(?:\.\d{1,2})?)\}\}\s*</td>\s*</tr>",
    re.I | re.S,
)
OBSERVED = re.compile(r"\{\{#vardefine:Acrithis(Observed|Item[1-5])\|([^{}|]+)\}\}")
OFFER = re.compile(r"\{\{AcrithisOffering\|([^{}]+)\}\}", re.I)


@dataclass(frozen=True)
class Revision:
    timestamp: datetime
    content: str


def window(feature, now):
    now = now.astimezone(UTC)
    if feature == "acrithis_shop":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
            days=now.weekday()
        )
        return start, start + timedelta(weeks=1), 0
    anchor = (
        datetime(2015, 12, 3, tzinfo=UTC)
        if feature == "tenet_exchange"
        else datetime(2025, 3, 18, tzinfo=UTC)
    )
    span = timedelta(days=4)
    number = (now - anchor) // span
    start = anchor + number * span
    return start, start + span, number % 2


def values(content, feature, batch):
    if feature == "tenet_exchange":
        section = re.search(
            r'<section begin="glast_tenet_melee_timer"\s*/>(.*?)<section end="glast_tenet_melee_timer"\s*/>',
            content,
            re.S,
        )
        content = section[1] if section else ""
        heading = "<th>Weapon</th>"
        names = TENET
    else:
        heading = f"<th>Weapon (Batch {'AB'[batch]})</th>"
        names = CODA[batch]
    tables = [t for t in TABLE.findall(content) if heading in t]
    out = {}
    if len(tables) == 1:
        for template_name, plain_name, element, value in ROW.findall(tables[0]):
            name = (template_name or plain_name).strip()
            if name in names and element in ELEMENT and 25 <= float(value) <= 60:
                if name in out:
                    return {}
                out[name] = (ELEMENT[element], f"{float(value):g}%")
    return out


def weekly(revision, catalogue, start, now):
    # No locale-sensitive strptime: production servers may not use an English locale.
    months = "January February March April May June July August September October November December".split()
    matches = OBSERVED.findall(re.sub(r"<!--.*?-->", "", revision.content, flags=re.S))
    fields = {k: v.strip() for k, v in matches}
    if len(matches) != 6 or len(fields) != 6 or not start <= revision.timestamp <= now:
        return []
    date = re.fullmatch(r"([A-Za-z]+) (\d{1,2}), (\d{4})", fields["Observed"])
    if not date or date[1] not in months:
        return []
    try:
        observed = datetime(int(date[3]), months.index(date[1]) + 1, int(date[2]), tzinfo=UTC)
    except ValueError:
        return []
    if not start <= observed <= min(now, revision.timestamp):
        return []
    selected = [fields[f"Item{i}"] for i in range(1, 6)]
    if len(set(selected)) != 5 or any(not name for name in selected):
        return []
    prices, seen = {}, set()
    for body in OFFER.findall(re.sub(r"<!--.*?-->", "", catalogue, flags=re.S)):
        pairs = [f.split("=", 1) for f in body.split("|") if "=" in f]
        args = {k.strip(): v.strip() for k, v in pairs}
        key, cost = args.get("match"), args.get("cost", "")
        if key not in selected:
            continue
        if key in seen or len(pairs) != len(args):
            return []
        seen.add(key)
        if args.get("currency") == "Pathos Clamp" and cost.isdecimal() and 0 < int(cost) < 10000:
            prices[key] = (int(cost), args.get("blueprint") == "t")
    if not all(n in prices for n in selected):
        return []
    return [(n, *prices[n]) for n in selected]


def nata_offers(current, catalogue, start, now):
    # Independent dated reports must agree on the whole inventory. Derive its size
    # from the transclusion's declared slots, not a permanent nine-item assumption.
    if not (start <= current.timestamp <= now and start <= catalogue.timestamp <= now):
        return []
    content = re.sub(r"<!--.*?-->", "", current.content, flags=re.S)
    body = re.sub(r"<!--.*?-->", "", catalogue.content, flags=re.S)
    observed = re.findall(r"\{\{#vardefine:NatahgasaObserved\|([^{}]+)\}\}", content)
    if len(observed) != 1:
        return []
    months = "January February March April May June July August September October November December".split()
    valid = {
        f"{months[d.month - 1]} {d.day}, {d.year}": d
        for d in (start + timedelta(days=i) for i in range(7))
        if d <= min(current.timestamp, catalogue.timestamp, now)
    }
    day = valid.get(observed[0].strip())
    if day is None:
        return []
    keys = re.findall(r"\{\{#vardefine:NatahgasaItem(\d+)\|([^{}]+)\}\}", content)
    declared = {int(k) for k in re.findall(r"\{\{#var:NatahgasaItem(\d+)\}\}", content)}
    labels = {int(k): v.strip().replace(",", "") for k, v in keys}
    if (
        len(keys) != len(labels)
        or not 2 <= len(declared) <= 32
        or declared != set(range(1, len(declared) + 1))
        or set(labels) != declared
        or len({label.casefold() for label in labels.values()}) != len(labels)
        or any(not label for label in labels.values())
    ):
        return []
    parts = re.findall(
        r";Weekly Rotation\s*[-–]\s*Updated\s+(\w+),?\s+(\d+)(?:st|nd|rd|th)?(.*?)\{\{PrettyCollapsible/End\}\}",
        body,
        re.S | re.I,
    )
    if len(parts) != 1:
        return []
    month, date, section = parts[0]
    if month.casefold() != months[day.month - 1].casefold() or int(date) != day.day:
        return []

    def count(raw):
        v = raw.strip().replace(",", "")
        return int(v) if v.isdecimal() and 0 < int(v) <= 10000000 else None

    offers = {}
    boxes = re.findall(r"\{\{OfferingsBox\|([^{}]+)\}\}", section)
    if len(boxes) != len(declared) or len(re.findall(r"\{\{OfferingsBox\|", section)) != len(boxes):
        return []
    for box in boxes:
        fields = [f.strip() for f in box.split("|")]
        if len(fields) < 7:
            return []
        _, name, display, currency, cost, *extras = fields
        entries = [x.split("=", 1) for x in extras if "=" in x]
        extra = {k.strip(): v.strip() for k, v in entries}
        if len(entries) != len(extra):
            return []
        a, b = count(cost), count(extra.get("cost2", ""))
        other = extra.get("currency2", "")
        label = display.replace(",", "")
        if (
            not name
            or not label
            or not currency
            or not other
            or currency.casefold() == other.casefold()
            or not a
            or not b
        ):
            return []
        if label in offers:
            return []
        if name == "Vosfor Cache" and label == "5 X Vosfor Cache":
            amount = 5
        elif name == "Kuva" and label == "5 X 20000 Kuva":
            amount = 100000
        elif name == label:
            amount = 1
        else:
            # An unfamiliar pack format is not evidence of a count of one.
            return []
        offers[label] = (name, amount, (a, currency), (b, other))
    if set(offers) != set(labels.values()):
        return []
    return [offers[labels[i]] for i in sorted(declared)]


Reward = tuple[str, int, bool]


@dataclass(frozen=True)
class DatedDescendia:
    floors: dict[int, tuple[Reward | None, Reward | None]]
    complete: bool = False


def _descendia_reward_floors(content):
    """Read the advertised reward-bearing floor indices, not the possible reward items."""
    body = re.search(r"^==Rewards==\s*(.*?)(?=^==[^=]|\Z)", content, re.M | re.S)
    mechanics = re.search(r"has (\d+) floors, called '''Infernums'''", content)
    if not body or not mechanics:
        return None
    total = int(mechanics[1])
    if not 1 <= total <= 100:
        return None
    modes = re.findall(
        r"^\*(Normal|\[\[The Steel Path\]\]):\s*(.*?)(?=^\*[^*]|\Z)",
        body[1],
        re.M | re.S,
    )
    expected = {}
    for mode, block in modes:
        if mode in expected:
            return None
        matches = re.findall(r"^\*\*Infernums? ([\d, ]+(?:and [\d, ]+)?)\s*:", block, re.M)
        numbers = [int(v) for line in matches for v in re.findall(r"\d+", line)]
        if (
            not numbers
            or len(set(numbers)) != len(numbers)
            or not all(1 <= v <= total for v in numbers)
        ):
            return None
        expected[mode] = set(numbers)
    if set(expected) != {"Normal", "[[The Steel Path]]"}:
        return None
    return total, expected["Normal"], expected["[[The Steel Path]]"]


def _descendia_reward(cell):
    # Preserve explicit counts, blueprint identity and durations. Unknown notation stays missing.
    duration = ""
    if m := re.match(r"^(\d{1,2} Day)\s+", cell.strip(), re.I):
        duration, cell = m[1] + " ", cell.strip()[m.end() :]
    match = re.fullmatch(
        r"(?:(\d{1,3})[x×]\s+)?(?:(\d[\d,]*)\s+)?"
        r"\{\{(?:Resource|Arcane|Mod|M|Weapon)\|([^|{}<>\n]{1,95})\}\}"
        r"(?:\s+(Blueprint|Cache))?",
        cell.strip(),
        re.I,
    )
    if not match:
        return None
    name = duration + match[3].strip()
    if not name:
        return None
    count = int(match[1] or 1) * int((match[2] or "1").replace(",", ""))
    if not 1 <= count <= 10_000_000:
        return None
    return name, count, (match[4] or "").lower() == "blueprint"


def _descendia_report(revision, start, now):
    """Keep corroborated dated floor entries even when the source is incomplete."""
    empty = DatedDescendia({})
    if not start <= revision.timestamp <= now:
        return empty
    content = re.sub(r"<!--.*?-->", "", revision.content, flags=re.S)
    dates = {f"{start.month}/{start.day}/{start.year}", start.strftime("%m/%d/%Y")}
    blocks = re.findall(
        r"^===This Week's Missions \(([^)]+)\)===\s*(.*?)(?=^==|\Z)",
        content,
        re.M | re.S,
    )
    if len(blocks) != 1 or blocks[0][0] not in dates:
        return empty
    tables = re.findall(r"^\{\|[^\n]*\n(.*?)^\|\}", blocks[0][1], re.M | re.S)
    if len(tables) != 1:
        return empty
    parts = re.split(r"^\|-\s*$", tables[0], flags=re.M)
    when = re.search(r"Week Of:\s*(\d+/\d+/\d+)", parts[0])
    if not when or when[1] not in dates or len(parts) < 3:
        return empty
    headings = [v[1:].strip() for v in parts[1].strip().splitlines() if v.startswith("!")]
    if headings != ["#", "Mission Title", "Penance", "Notes", "Normal Reward", "Steel Path Reward"]:
        return empty
    rules = _descendia_reward_floors(content)
    total = rules[0] if rules else 21
    result = {}
    seen, ambiguous = set(), set()
    invalid = False
    for line in parts[2:]:
        cells = [v[1:].strip() for v in line.strip().splitlines() if v.startswith("|")]
        if len(cells) != 6 or not (number := cells[0].strip("'")).isdecimal():
            invalid = True
            continue
        floor = int(number)
        if not 1 <= floor <= total:
            invalid = True
            continue
        if floor in seen:
            ambiguous.add(floor)
            invalid = True
            continue
        seen.add(floor)
        pair = _descendia_reward(cells[-2]), _descendia_reward(cells[-1])
        if any(value and parsed is None for value, parsed in zip(cells[-2:], pair)):
            invalid = True
        if any(pair):
            result[floor] = pair
    for floor in ambiguous:
        result.pop(floor, None)
    complete = (
        rules is not None
        and not invalid
        and seen == set(range(1, total + 1))
        and all(
            {floor for floor, pair in result.items() if pair[side] is not None} == rules[side + 1]
            for side in (0, 1)
        )
    )
    return DatedDescendia(result, complete)


def descendia_offers(revision, start, now):
    return _descendia_report(revision, start, now).floors


class VendorRotations:
    def __init__(self, http, localize=lambda name: name, now=utcnow):
        self.http, self.localize, self.now = http, localize, now
        self.cache = AsyncTTLCache[Snapshot](300, 1800, max_entries=16)
        self.history = AsyncTTLCache[Snapshot](86400, 86400, max_entries=16)

    async def revision(self, page, before=None):
        args = dict(
            action="query",
            prop="revisions",
            rvprop="timestamp|content",
            rvslots="main",
            rvlimit="1",
            titles=page,
            format="json",
            formatversion="2",
        )
        if before:
            args.update(rvstart=before.isoformat(), rvdir="older")
        data = await self.http.get_json(API + "?" + urlencode(args))
        (row,) = data["query"]["pages"]
        (rev,) = row["revisions"]
        if row["title"] != page:
            raise ValueError("Unexpected vendor page")
        return Revision(datetime.fromisoformat(rev["timestamp"]), rev["slots"]["main"]["content"])

    async def _previous(self, page, start):
        async def load():
            return Snapshot(
                data=await self.revision(page, start - timedelta(seconds=1)), source=page
            )

        return (await self.history.get((page, start), load)).data

    async def _load(self, feature, now, start, batch):
        page = PAGES[feature]
        if feature == "acrithis_shop":
            current, catalogue = await asyncio.gather(
                self.revision(page), self.revision("Acrithis")
            )
            return weekly(current, catalogue.content, start, now)
        current, previous = await asyncio.gather(self.revision(page), self._previous(page, start))
        if not previous.timestamp < start <= current.timestamp <= now:
            return {}
        old, new = (values(r.content, feature, batch) for r in (previous, current))
        # Only verified changes to THIS table/row count, not a fresh page timestamp.
        return {name: roll for name, roll in new.items() if name in old and old[name] != roll}

    async def query(self, feature):
        now = self.now()
        start, end, batch = window(feature, now)

        async def fetch():
            async with asyncio.timeout(10):
                return Snapshot(
                    data=await self._load(feature, self.now(), start, batch), source=PAGES[feature]
                )

        try:
            snap = await self.cache.get((feature, start), fetch)
            data, stale = snap.data, snap.stale
        except Exception:
            log.warning("Community vendor data temporarily unavailable: %s", feature, exc_info=True)
            data, stale = None, False
        after = self.now()
        if after >= end:
            # Never present the previous rotation, even if it expired in flight.
            start, end, batch = window(feature, after)
            data, stale = None, False
        art = {}
        notes = []
        if feature == "acrithis_shop":
            section = Section(title="", columns=["兑换物品", "数量", "苦栓"])
            for name, cost, blueprint in data or []:
                base = "Kuva" if name == "10,000 Kuva" else name
                label = self.localize(base) + (" 蓝图" if blueprint else "")
                art[label] = base
                section.rows.append([label, "10,000" if name == "10,000 Kuva" else "1", str(cost)])
            if not section.rows:
                notes = ["本周货单尚未核实。"]
        else:
            tenet = feature == "tenet_exchange"
            names = TENET if tenet else CODA[batch]
            section = Section(
                title="",
                columns=["武器", "元素", "加成", "堕落全息密钥" if tenet else "活体心肌细胞"],
            )
            for name in names:
                label = self.localize(name)
                art[label] = name
                element, value = (data or {}).get(name, ("—", "—"))
                section.rows.append([label, element, value, "40" if tenet else "10"])
            section.rows.sort(key=lambda r: -float(r[2][:-1]) if r[2].endswith("%") else 1)
            if len(data or {}) != len(names):
                notes = ["未核实的本轮加成以「—」表示。"]
        return Card(
            title=FEATURES[feature],
            source="Warframe Wiki",
            vendor_kind=feature,
            rotation_expiry=end,
            render_cache_until=min(end, after + timedelta(minutes=5)),
            fetched_at=after,
            sections=[section],
            notes=notes,
            art_keys=art,
            stale=stale,
        )

    async def natahgasa(self):
        now = self.now()
        start, end, _ = window("acrithis_shop", now)

        async def load():
            async with asyncio.timeout(10):
                current, catalogue = await asyncio.gather(
                    self.revision("Natahgasa/Current Offerings"), self.revision("Natahgasa")
                )
                rows = nata_offers(current, catalogue, start, self.now())
                if not rows:
                    raise ValueError("Current vendor inventory is not independently complete")
                return Snapshot(data=rows, source="Natahgasa")

        try:
            snap = await self.cache.get(("natahgasa", start), load)
            offers, stale = snap.data, snap.stale
        except Exception:
            log.warning("Current Natahgasa inventory unavailable", exc_info=True)
            offers, stale = [], False
        after = self.now()
        if after >= end:
            _, end, _ = window("acrithis_shop", after)
            offers, stale = [], False
        labels, art = [], {}
        for name, amount, first, second in offers:
            translated = vendor_name(name, self.localize)
            price = " + ".join(
                f"{n:,} {self.localize(currency)}" for n, currency in [first, second]
            )
            amount = amount * 200 if name == "Vosfor Cache" else amount
            art[translated] = "Vosfor" if name == "Vosfor Cache" else name
            labels.append([translated, f"×{amount:,}" if amount > 1 else "", price])
        return Card(
            title="娜塔喀萨",
            source="Warframe Wiki",
            rotation_expiry=end,
            render_cache_until=min(end, after + timedelta(minutes=3 if stale or not labels else 5)),
            sections=[Section(title="", rows=labels)],
            notes=[] if labels else ["本周货单尚未核实。"],
            art_keys=art,
            stale=stale,
        )

    async def descendia(self):
        now = self.now()
        start, end, _ = window("acrithis_shop", now)
        lifetime = [60]

        async def load():
            async with asyncio.timeout(10):
                revision = await self.revision("The Descendia")
                report = _descendia_report(revision, start, self.now())
            # Don't replace a verified same-week table with a truncated update.
            prior = self.cache.entries.get(("descendia_rewards", start))
            if (
                not report.complete
                and prior
                and prior[2].data.complete
                and self.cache.clock() - prior[0] <= self.cache.max_age
            ):
                raise ValueError("Current reward table has become incomplete")
            if report.complete:
                lifetime[0] = 300
            return Snapshot(data=report, source="The Descendia")

        try:
            snap = await self.cache.get(("descendia_rewards", start), load, ttl=lambda: lifetime[0])
            report, stale = snap.data, snap.stale
        except Exception:
            log.warning("Dated Descendia reward report unavailable", exc_info=True)
            report, stale = DatedDescendia({}), False
        if self.now() >= end:
            return None
        complete = report.complete and not stale
        rows, art = descent_rows(start, report.floors, self.localize, complete=report.complete)
        # A dated aggregate may be complete without assigning each award to a floor.
        notice = ""
        if not report.complete:
            complete, notice = descent_evidence_status(start)
        return end, rows, art, complete, notice

    async def close(self):
        await asyncio.gather(self.cache.close(), self.history.close())
