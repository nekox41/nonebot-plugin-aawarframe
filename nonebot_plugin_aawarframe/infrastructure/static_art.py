"""Bounded disk storage for public game/item assets. Not for HTTP responses in general."""

import base64
import hashlib
from pathlib import Path
from time import time
from urllib.parse import urlsplit

from .atomic_file import write_atomic

MAX_IMAGE = 4_000_000
MAX_BYTES = 96 * 1024 * 1024
MAX_FILES = 512
AGE = 60 * 86400


def mime(raw):
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw[:3] == b"\xff\xd8\xff" and raw[-2:] == b"\xff\xd9":
        return "image/jpeg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return ""


def public_asset(url):
    u = urlsplit(url)
    if u.scheme != "https" or u.query or u.fragment or u.username or u.password:
        return False
    return (
        (u.netloc == "cdn.warframestat.us" and u.path.startswith("/img/"))
        or (u.netloc == "warframe.market" and u.path.startswith("/static/assets/"))
        or u.netloc == "raw.githubusercontent.com"
        and u.path.startswith("/WFCD/warframe-items/")
    )


def uri(raw, kind):
    return "data:" + kind + ";base64," + base64.b64encode(raw).decode("ascii")


class PublicArtDisk:
    def __init__(self, path=None, revision="art-v1"):
        self.path = Path(path) if path is not None else None
        self.revision = revision

    def key(self, uid, url):
        return hashlib.sha256((self.revision + "\x00" + uid + "\x00" + url).encode()).hexdigest()

    def read(self, key):
        if not self.path:
            return ""
        p = self.path / (key + ".asset")
        try:
            st = p.stat()
            if not 8 < st.st_size <= MAX_IMAGE or time() - st.st_mtime > AGE:
                return ""
            raw = p.read_bytes()
            kind = mime(raw)
            return uri(raw, kind) if kind else ""
        except OSError:
            return ""

    def save(self, key, raw, kind):
        if not self.path or not 8 < len(raw) <= MAX_IMAGE or mime(raw) != kind:
            return
        try:
            write_atomic(self.path / (key + ".asset"), raw)
            entries = sorted(
                ((p.stat().st_mtime, p.stat().st_size, p) for p in self.path.glob("*.asset")),
                reverse=True,
            )
            total = 0
            for i, (mt, size, path) in enumerate(entries):
                total += size
                if i >= MAX_FILES or total > MAX_BYTES or time() - mt > AGE:
                    path.unlink(missing_ok=True)
        except OSError:
            pass
