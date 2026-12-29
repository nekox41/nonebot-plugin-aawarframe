"""Bounded atomic JPEG storage for complete public weekly editions only."""

import hashlib
import io
import re
import threading
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from ..infrastructure.atomic_file import write_atomic
from ..services.public_weeklies import PUBLIC_WEEKLY_FEATURES

MAX = 20_000_000
_THEMES = frozenset({"lacuna", "relay", "slice"})
_KEY = re.compile(r"[0-9a-f]{64}")
_OLD_REPORT = re.compile(r"\d{8}-(lacuna|relay|slice)-[0-9a-f]{64}\.jpg")


def _valid_jpeg(raw: bytes, width: int) -> bool:
    if not 10 < len(raw) < MAX or raw[:2] != b"\xff\xd8" or raw[-2:] != b"\xff\xd9":
        return False
    try:
        with Image.open(io.BytesIO(raw)) as im:
            if im.format != "JPEG" or im.width != width or not 0 < im.height < 32_000:
                return False
            im.verify()
        return True
    except (OSError, ValueError, Image.DecompressionBombError):
        return False


class WeeklyImages:
    def __init__(self, directory: Path | None):
        self.directory = Path(directory) if directory is not None else None
        self._write_lock = threading.Lock()

    def path(
        self, until: datetime, theme: str, key: str, *, feature: str = "weekly_report"
    ) -> Path:
        if (
            self.directory is None
            or until.tzinfo is None
            or feature not in PUBLIC_WEEKLY_FEATURES
            or theme not in _THEMES
            or not _KEY.fullmatch(key)
        ):
            raise ValueError("Invalid public weekly image key")
        return self.directory / f"{feature}-{until.astimezone(UTC):%Y%m%d}-{theme}-{key}.jpg"

    @staticmethod
    def _width(feature: str, width: int | None) -> int:
        expected = 1800 if feature == "weekly_report" else 1200
        if width is not None and width != expected:
            raise ValueError("Invalid public weekly image width")
        return expected

    def read(
        self,
        until: datetime,
        theme: str,
        key: str,
        *,
        feature: str = "weekly_report",
        width: int | None = None,
    ) -> bytes | None:
        if self.directory is None:
            return None
        try:
            p = self.path(until, theme, key, feature=feature)
            expected = self._width(feature, width)
            if not 10 < p.stat().st_size < MAX:
                return None
            raw = p.read_bytes()
            return raw if _valid_jpeg(raw, expected) else None
        except (OSError, ValueError):
            return None

    def save(
        self,
        until: datetime,
        theme: str,
        key: str,
        raw: bytes,
        *,
        feature: str = "weekly_report",
        width: int | None = None,
    ) -> None:
        if self.directory is None:
            return
        try:
            p = self.path(until, theme, key, feature=feature)
            if not _valid_jpeg(raw, self._width(feature, width)):
                return
            date = until.astimezone(UTC).strftime("%Y%m%d")
            with self._write_lock:
                write_atomic(p, raw)
                # A successful new edition may replace this feature's older
                # weeks, but never another feature or current-week theme.
                for old in self.directory.glob(f"{feature}-*.jpg"):
                    suffix = old.name.removeprefix(feature + "-")
                    old_date, _, remainder = suffix.partition("-")
                    if (
                        old_date.isdecimal()
                        and len(old_date) == 8
                        and (
                            old_date < date
                            or (old_date == date and remainder.startswith(theme + "-") and old != p)
                        )
                    ):
                        old.unlink(missing_ok=True)
                if feature == "weekly_report":
                    # Pre-namespace cache files belong only to the old report.
                    for old in self.directory.glob("*.jpg"):
                        if _OLD_REPORT.fullmatch(old.name):
                            old.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


def art_fingerprint(root: Path) -> bytes:
    digest = hashlib.sha256()
    for name in ("starter-art.json", "weekly-art.json"):
        p = root / name
        if p.is_file():
            digest.update(p.read_bytes())
    return digest.digest()
