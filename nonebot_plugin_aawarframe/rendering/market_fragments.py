"""Compiled product header/context fragments; never cache orders or account fields here."""

import hashlib
from collections import OrderedDict
from threading import Lock
from types import SimpleNamespace


class MarketFragments:
    def __init__(self, environment):
        self.environment = environment
        self.entries = OrderedDict()
        self.bytes = 0
        self.hits = 0
        self.lock = Lock()

    def get(self, theme, title, board, art):
        # The bounded keys carry immutable identities only, not 5 MB base64 strings.
        image = board.image or ""
        fallback = art.get(board.name, "") if not image else ""
        digest = hashlib.sha256((image or fallback).encode()).digest()
        key = (
            theme,
            title,
            board.name,
            board.rank,
            board.max_rank,
            board.subtype,
            bool(image),
            digest,
        )
        with self.lock:
            if key in self.entries:
                self.hits += 1
                self.entries.move_to_end(key)
                return self.entries[key][0]
            template = self.environment.get_template("market/identity.html").module
            icons = self.environment.get_template("shared/reward_art.html").module
            # Pass only safe public identity fields into the static macros.
            fallback_icon = icons.icon(board.name, SimpleNamespace(artwork={board.name: fallback}))
            obj = SimpleNamespace(
                mast=template.item_mast(title, image, fallback_icon),
                context=template.item_context(
                    title, board.name, board.rank, board.max_rank, board.subtype
                ),
            )
            size = len(obj.mast.encode()) + len(obj.context.encode())
            if size <= 2_000_000:
                self.entries[key] = (obj, size)
                self.bytes += size
                while len(self.entries) > 64 or self.bytes > 8_000_000:
                    _, (_, removed) = self.entries.popitem(last=False)
                    self.bytes -= removed
            return obj
