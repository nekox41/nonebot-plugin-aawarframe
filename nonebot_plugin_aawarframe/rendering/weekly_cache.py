"""A bounded atomic JPEG cache for public weekly editions only; never store QQ events."""

import hashlib
from pathlib import Path

from PIL import Image

from ..infrastructure.atomic_file import write_atomic

MAX = 20_000_000


class WeeklyImages:
    def __init__(self, directory):
        self.directory = Path(directory) if directory is not None else None

    def path(self, until, theme, key):
        return self.directory / f"{until:%Y%m%d}-{theme}-{key}.jpg"

    def read(self, until, theme, key):
        if self.directory is None:
            return None
        p = self.path(until, theme, key)
        try:
            n = p.stat().st_size
            if not 10 < n < MAX:
                return None
            # Reject interrupted/corrupt files and old render dimensions without launching a browser.
            raw = p.read_bytes()
            if raw[:2] != b"\xff\xd8" or raw[-2:] != b"\xff\xd9":
                return None
            with Image.open(p) as im:
                if im.format != "JPEG" or im.width != 1800 or not 0 < im.height < 32_000:
                    return None
                im.verify()
            return raw
        except (OSError, ValueError):
            return None

    def save(self, until, theme, key, raw):
        if self.directory is None or not 10 < len(raw) < MAX:
            return
        try:
            p = self.path(until, theme, key)
            write_atomic(p, raw)
            # Each theme retains only the newest content revision, and old weeks disappear.
            for old in self.directory.glob("*.jpg"):
                if not old.name.startswith(f"{until:%Y%m%d}-") or (
                    old.name.startswith(f"{until:%Y%m%d}-{theme}-") and old != p
                ):
                    old.unlink(missing_ok=True)
        except OSError:
            pass


def art_fingerprint(root):
    digest = hashlib.sha256()
    for name in ("starter-art.json", "weekly-art.json"):
        p = root / name
        if p.is_file():
            digest.update(p.read_bytes())
    return digest.digest()
