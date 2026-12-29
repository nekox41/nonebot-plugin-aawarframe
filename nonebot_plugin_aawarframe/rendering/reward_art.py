"""Resolve illustrated rewards by exact catalogue identity, before Chromium sees HTML."""

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import tempfile
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from time import time

from PIL import Image

from ..grq.normalizer import normalize_name
from ..infrastructure.cache import AsyncTTLCache
from ..models.common import Snapshot

ART_COLUMNS = frozenset(
    (
        "兑换物品",
        "商品",
        "武器",
        "奖励",
        "奖励物品",
        "武器一",
        "武器二",
        "武器三",
        "武器四",
        "武器五",
    )
)
MAX_PER_PAGE = 32
MAX_WEEKLY_ART = 96
MAX_FILE = 24576
MAX_DISK = 384
MAX_AGE = timedelta(days=60).total_seconds()


@lru_cache(maxsize=1)
def starter_images():
    # Only small DE thumbnails explicitly included for non-commercial fan use.
    try:
        data = json.loads(Path(__file__).with_name("starter-art.json").read_text())
        return {
            k: v
            for k, v in data["thumbs"].items()
            if isinstance(k, str) and isinstance(v, str) and 0 < len(v) <= MAX_FILE * 2
        }
    except (OSError, ValueError, TypeError, KeyError):
        return {}


@lru_cache(maxsize=1)
def weekly_images():
    # Separate, source-attributed curated item thumbnails, indexed by exact game name.
    try:
        data = json.loads(Path(__file__).with_name("weekly-art.json").read_text())
        return {
            k: v
            for k, v in data["thumbs"].items()
            if isinstance(k, str) and isinstance(v, str) and 0 < len(v) <= MAX_FILE * 2
        }
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def item_keys(card):
    found = dict(card.art_keys)

    def add(label, key=""):
        if label:
            found.setdefault(label, key or label)

    if card.subscription_notice and card.subscription_notice.kind.value == "riven":
        fields = card.subscription_notice.detail.rsplit(" · ", 2)
        if len(fields) == 3:
            add(fields[0])
    if card.trend_board:
        add(card.trend_board.name)
    if card.market_board and not card.market_board.image:
        add(card.market_board.name)
    if card.riven_values_board:
        add(card.riven_values_board.name)
    if card.riven_market_board:
        add(card.riven_market_board.weapon)
    if card.bounty_detail:
        for job in card.bounty_items:
            for reward in job.rewards:
                add(reward.name)
    if card.relic_board:
        for r in card.relic_board.rewards:
            add(r.name, r.ref)
    if card.parts_board:
        for part in card.parts_board.parts:
            add(part.name)
    if card.trader_board:
        for group in card.trader_board.groups:
            for item in group.items:
                add(item.name)
    if card.operation_board:
        add(card.operation_board.reward)
        for inv in card.operation_board.invasions:
            for name in inv.attacker_rewards + inv.defender_rewards:
                add(name)
    for section in card.sections:
        rows = section.rows
        if section.highlighted_rows:
            rows = [rows[i] for i in section.highlighted_rows if 0 <= i < len(rows)] + rows
        for row in rows:
            for col, val in zip(section.columns, row):
                if col == "可选奖励":
                    for item in val.split(" / "):
                        add(item)
                elif col == "任务 / 可选奖励" and len(row) > 1 and "奖励" in row[1]:
                    for item in val.splitlines():
                        add(item)
                if col in ART_COLUMNS:
                    add(val)
    # The complete Incarnon rotation is 9×5 distinct, known weapons. Other
    # arbitrary pages retain the smaller cap to bound remote image work.
    incarnons = any(
        s.columns == ["轮换周", "武器一", "武器二", "武器三", "武器四", "武器五"]
        for s in card.sections
    )
    limit = MAX_WEEKLY_ART if card.weekly_report else 45 if incarnons else MAX_PER_PAGE
    return list(found.items())[:limit]


def exact_item(grq, key):
    preferred = {
        "Kuva": "/Lotus/Types/Items/MiscItems/Kuva",
        "Forma": "/Lotus/Types/Items/MiscItems/Forma",
        "Melee Riven Mod": "/Lotus/Upgrades/Mods/Randomized/RawMeleeRandomMod",
        "Rifle Riven Mod": "/Lotus/Upgrades/Mods/Randomized/RawRifleRandomMod",
        "Pistol Riven Mod": "/Lotus/Upgrades/Mods/Randomized/RawPistolRandomMod",
        "Zaw Riven Mod": "/Lotus/Upgrades/Mods/Randomized/RawModularMeleeRandomMod",
    }
    if key in preferred:
        resource = grq.get("Items", preferred[key], "game.ref")
        if resource:
            return resource
    if key.startswith("/Lotus/"):
        return grq.get("Items", key, "game.ref")
    index = grq.domains["Items"]
    # "3 × Fieldron" and "Fieldron ×3" are count decoration, not item names.
    key = re.sub(r"^\s*\d+[\d,]*\s*[×x]\s*|\s*[×x]\s*\d+[\d,]*\s*$", "", key)
    ids = index.names.get(normalize_name(key), ())
    if len(ids) == 1:
        return grq.get("Items", next(iter(ids)))
    if len(ids) > 1:
        # Multiple catalogue variants need not be ambiguous visually. Only accept
        # an image shared by all candidates with an image, never pick a near match.
        variants = [grq.get("Items", i) for i in ids]
        with_art = [v for v in variants if v and v.metadata.get("imageName")]
        if with_art and len({v.metadata["imageName"] for v in with_art}) == 1:
            return with_art[0]
    return None


def thumbnail(uri):
    if not uri.startswith(
        ("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,")
    ):
        return b""
    binary = base64.b64decode(uri.partition(",")[2], validate=True)
    with Image.open(io.BytesIO(binary)) as im:
        if im.width * im.height > 8_000_000:
            return b""
        im.thumbnail((112, 112), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.convert("RGBA").save(buf, "WEBP", quality=84, method=4)
    return buf.getvalue() if buf.tell() <= MAX_FILE else b""


class Artwork(dict):
    """A render may use available images while other known assets are being prepared."""

    incomplete = False


class RewardArtwork:
    def __init__(self, grq, images, directory: Path, *, wait_seconds: float | None = None):
        self.grq, self.images, self.directory = grq, images, directory
        self.limit = asyncio.Semaphore(4)
        self.io_lock = asyncio.Lock()
        self.wait_seconds = wait_seconds
        # Preserve a slow fetch+resize+atomic write when an individual page
        # stops waiting. Independent cards requesting the same file join it.
        self.assets = AsyncTTLCache[Snapshot](86400, 0, max_entries=128)
        self.max_pending = 128

    def localize(self, name):
        item = exact_item(self.grq, name)
        return item.name() if item else name

    def _read(self, path):
        try:
            stat = path.stat()
            if time() - stat.st_mtime <= MAX_AGE and 0 < stat.st_size <= MAX_FILE:
                data = path.read_bytes()
                if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
                    return data
        except OSError:
            pass
        return b""

    def _save(self, path, data):
        self.directory.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as f:
            tmp = f.name
            try:
                f.write(data)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
        try:
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)
        entries = sorted(self.directory.glob("*.webp"), key=lambda p: p.stat().st_mtime)
        for old in entries[:-MAX_DISK]:
            old.unlink(missing_ok=True)

    async def _one(self, label, key, result):
        try:
            clean_key = key.strip()
            if re.fullmatch(r"(?:[\d,]+ )?(?:现金(?:匣)?|内融核心)", clean_key):
                clean_key = "Endo" if "内融核心" in clean_key else "Credits"
            direct = (await asyncio.to_thread(weekly_images)).get(clean_key)
            if direct:
                result[label] = "data:image/webp;base64," + direct
                return
            resource = await asyncio.to_thread(exact_item, self.grq, key)
            if (
                key.startswith("/Lotus/")
                and key.casefold().endswith("blueprint")
                and (
                    not resource
                    or resource.metadata.get("imageName", "").lower() in ("", "blueprint.png")
                )
            ):
                from ..localization.relics import blueprint_product

                product = await asyncio.to_thread(blueprint_product, self.grq, key, recipe=resource)
                if product:
                    resource = product
            if not resource and key.endswith("蓝图"):
                # Show the exact underlying part as artwork, never change the blueprint label.
                resource = await asyncio.to_thread(
                    exact_item, self.grq, key.removesuffix("蓝图").strip()
                )
            if not resource and label != key:
                resource = await asyncio.to_thread(exact_item, self.grq, label)
            if resource:
                curated = (await asyncio.to_thread(weekly_images)).get(
                    (getattr(resource, "names", {}) or {}).get("en", "")
                )
                if curated:
                    result[label] = "data:image/webp;base64," + curated
                    return
            filename = resource.metadata.get("imageName") if resource else None
            if not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", filename):
                return
            stock = (await asyncio.to_thread(starter_images)).get(filename)
            if stock:
                result[label] = "data:image/webp;base64," + stock
                return
            path = self.directory / (
                hashlib.sha256(
                    (str(getattr(self.grq, "art_revision", "v1")) + ":" + filename).encode()
                ).hexdigest()
                + ".webp"
            )
            if path not in self.assets.pending and len(self.assets.pending) >= self.max_pending:
                result.incomplete = True
                return
            retry = [86400]

            async def prepare():
                data = await asyncio.to_thread(self._read, path)
                if not data:
                    try:
                        async with self.limit:
                            original = await self.images.get(resource)
                            data = await asyncio.to_thread(thumbnail, original) if original else b""
                    except (OSError, ValueError, TimeoutError, Image.DecompressionBombError):
                        data = b""
                    if data:
                        try:
                            async with self.io_lock:
                                await asyncio.to_thread(self._save, path, data)
                        except OSError:
                            pass
                if not data:
                    # Transport/malformed response: retry shortly, not every
                    # render. Per-origin 404 is separately cached by ItemImages.
                    retry[0] = 45
                return Snapshot(data=bytes(data or b""), source="item-thumbnail")

            raw = (await self.assets.get(path, prepare, ttl=lambda: retry[0])).data
            if raw:
                result[label] = "data:image/webp;base64," + base64.b64encode(raw).decode("ascii")
            else:
                result.incomplete = True
        except (OSError, ValueError, Image.DecompressionBombError):
            return

    async def collect(self, card):
        result = Artwork()
        keys = item_keys(card)
        # Allow an uncached single-item query to finish a normal remote read.
        # Large boards degrade promptly; their in-flight downloads keep warming disk.
        budget = (
            self.wait_seconds if self.wait_seconds is not None else 15.0 if len(keys) <= 4 else 6.0
        )
        try:
            async with asyncio.timeout(budget):
                await asyncio.gather(*(self._one(k, v, result) for k, v in keys))
        except TimeoutError:
            result.incomplete = True
        return result

    async def close(self):
        await self.assets.close()
