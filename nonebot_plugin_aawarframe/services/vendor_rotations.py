"""Reported vendor inventories. Never derive a random valence roll from the clock."""

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from ..infrastructure.cache import AsyncTTLCache
from ..models.common import Card, Section, Snapshot, utcnow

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
    matches = OBSERVED.findall(revision.content)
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
    prices = {}
    for body in OFFER.findall(catalogue):
        args = dict(f.split("=", 1) for f in body.split("|") if "=" in f)
        key, cost = args.get("match"), args.get("cost", "")
        if (
            key
            and args.get("currency") == "Pathos Clamp"
            and cost.isdecimal()
            and 0 < int(cost) < 10000
        ):
            prices[key] = (int(cost), args.get("blueprint") == "t")
    selected = [fields[f"Item{i}"] for i in range(1, 6)]
    if len(set(selected)) != 5 or not all(n in prices for n in selected):
        return []
    return [(n, *prices[n]) for n in selected]


def nata_offers(current, catalogue, start, now):
    # Independent dated item list + the current (not previously-offered) price table.
    if not (start <= current.timestamp <= now and start <= catalogue.timestamp <= now):
        return []
    observed = re.findall(r"\{\{#vardefine:NatahgasaObserved\|([^{}]+)\}\}", current.content)
    if len(observed) != 1:
        return []
    months = "January February March April May June July August September October November December".split()
    valid = {
        f"{months[d.month - 1]} {d.day}, {d.year}"
        for d in (start + timedelta(days=i) for i in range(7))
        if d <= min(current.timestamp, now)
    }
    if observed[0] not in valid:
        return []
    keys = re.findall(r"\{\{#vardefine:NatahgasaItem(\d+)\|([^{}]+)\}\}", current.content)
    labels = {int(k): v.strip().replace(",", "") for k, v in keys}
    if (
        len(keys) != len(labels)
        or set(labels) != set(range(1, len(labels) + 1))
        or not 1 <= len(labels) <= 16
    ):
        return []
    # The main page also carries old pools; require an explicit current-week date.
    part = re.search(
        r";Weekly Rotation\s*[-–]\s*Updated\s+(\w+),?\s+(\d+)(?:st|nd|rd|th)?(.*?)\{\{PrettyCollapsible/End\}\}",
        catalogue.content,
        re.S | re.I,
    )
    if not part or not any(s.startswith(f"{part[1]} {int(part[2])},") for s in valid):
        return []
    offers = {}
    for body in re.findall(r"\{\{OfferingsBox\|([^{}]+)\}\}", part[3]):
        fields = body.split("|")
        if len(fields) < 7:
            continue
        _, name, display, currency, cost, *extras = fields
        extra = dict(x.split("=", 1) for x in extras if "=" in x)

        def count(raw):
            v = raw.replace(",", "")
            return int(v) if v.isdecimal() and 0 < int(v) <= 10000000 else None

        a, b = count(cost), count(extra.get("cost2", ""))
        if not a or not b or not extra.get("currency2"):
            continue
        amount = (
            100000
            if name == "Kuva" and display.replace(",", "") == "5 X 20000 Kuva"
            else 5
            if display == "5 X Vosfor Cache"
            else 1
        )
        offers[display.replace(",", "")] = (name, amount, (a, currency), (b, extra["currency2"]))
    return (
        [offers[labels[i]] for i in sorted(labels) if labels[i] in offers]
        if all(x in offers for x in labels.values())
        else []
    )


def descendia_offers(revision, start, now):
    """Read only the explicitly dated current table; never interpret the possible reward pool."""
    if not start <= revision.timestamp <= now:
        return {}
    dates = {f"{start.month}/{start.day}/{start.year}", start.strftime("%m/%d/%Y")}
    blocks = re.findall(
        r"^===This Week's Missions \(([^)]+)\)===\s*(.*?)(?=^==|\Z)",
        revision.content,
        re.M | re.S,
    )
    if len(blocks) != 1 or blocks[0][0] not in dates:
        return {}
    table = re.search(r"^\{\|[^\n]*\n(.*?)^\|\}", blocks[0][1], re.M | re.S)
    if not table:
        return {}
    parts = re.split(r"^\|-\s*$", table[1], flags=re.M)
    when = re.search(r"Week Of:\s*(\d+/\d+/\d+)", parts[0])
    if not when or when[1] not in dates or len(parts) < 3:
        return {}
    headings = [v[1:].strip() for v in parts[1].strip().splitlines() if v.startswith("!")]
    if headings != ["#", "Mission Title", "Penance", "Notes", "Normal Reward", "Steel Path Reward"]:
        return {}

    def reward(cell):
        # Keep the item, explicit amount and blueprint distinction. Unknown markup is not rendered.
        match = re.fullmatch(
            r"(?:(\d{1,3})[x×]\s+)?(?:(\d[\d,]*)\s+)?"
            r"\{\{(?:Resource|Arcane|Mod|Weapon)\|([^|{}<>\n]{1,95})\}\}"
            r"(?:\s+(Blueprint|Cache))?",
            cell.strip(),
            re.I,
        )
        if not match:
            return None
        name = match[3].strip()
        if not name:
            return None
        count = int(match[1] or 1) * int((match[2] or "1").replace(",", ""))
        if not 1 <= count <= 10_000_000:
            return None
        return name, count, (match[4] or "").lower() == "blueprint"

    result = {}
    seen = set()
    for line in parts[2:]:
        cells = [v[1:].strip() for v in line.strip().splitlines() if v.startswith("|")]
        if len(cells) != 6 or not (number := cells[0].strip("'")).isdecimal():
            return {}
        floor = int(number)
        if not 1 <= floor <= 21 or floor in seen:
            return {}
        seen.add(floor)
        pair = reward(cells[-2]), reward(cells[-1])
        if any(pair):
            result[floor] = pair
    return result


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
                return Snapshot(data=rows, source="Natahgasa")

        snap = await self.cache.get(("natahgasa", start), load)
        labels, art = [], {}
        for name, amount, first, second in snap.data:
            translated = self.localize(name)
            art[translated] = name
            price = " + ".join(
                f"{n:,} {self.localize(currency)}" for n, currency in [first, second]
            )
            labels.append([translated if amount == 1 else f"{translated} ×{amount:,}", price])
            art[labels[-1][0]] = name
        return Card(
            title="娜塔喀萨",
            source="Warframe Wiki",
            rotation_expiry=end,
            sections=[Section(title="", rows=labels)],
            art_keys=art,
            stale=snap.stale,
        )

    async def descendia(self):
        now = self.now()
        start, end, _ = window("acrithis_shop", now)

        async def load():
            revision = await self.revision("The Descendia")
            return Snapshot(
                data=descendia_offers(revision, start, self.now()), source="The Descendia"
            )

        result = await self.cache.get(("descendia_rewards", start), load)
        if self.now() >= end:
            return None
        rendered, art = {}, {}
        for floor, pair in result.data.items():
            cells = []
            for mode, entry in zip(("普通", "钢铁"), pair):
                if entry:
                    name, count, blueprint = entry
                    item = self.localize(name) + (" 蓝图" if blueprint else "")
                    label = item + (f" ×{count:,}" if count > 1 else "")
                    art[mode + "：" + label] = name
                    cells.append(mode + "：" + label)
            rendered[floor] = cells
        return end, rendered, art

    async def close(self):
        await asyncio.gather(self.cache.close(), self.history.close())
