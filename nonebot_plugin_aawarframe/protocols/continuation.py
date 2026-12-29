"""Short-lived, one-use QQ passive reply continuations (in memory only)."""

import asyncio
import secrets
from collections import OrderedDict
from dataclasses import dataclass
from time import monotonic

TTL = 180
MAX_ENTRIES = 16
MAX_BYTES = 32 * 1024 * 1024


def _size(pages):
    total = 0
    for page in pages:
        for segment in page:
            total += 1024
            total += sum(
                len(value)
                if isinstance(value, bytes)
                else len(value.encode())
                if isinstance(value, str)
                else 1024
                for value in segment.data.values()
            )
    return total


@dataclass
class Entry:
    scope: tuple
    feature: str
    pages: list
    deadline: float
    size: int


class Continuations:
    def __init__(self):
        self.entries: OrderedDict[str, Entry] = OrderedDict()
        self.bytes = 0

    def drop(self, token):
        entry = self.entries.pop(token, None)
        if entry:
            self.bytes -= entry.size
        return entry

    def put(self, scope, feature, pages):
        size = _size(pages)
        if not pages or size > MAX_BYTES or not feature:
            return None
        while self.entries and (self.bytes + size > MAX_BYTES or len(self.entries) >= MAX_ENTRIES):
            self.drop(next(iter(self.entries)))
        token = secrets.token_urlsafe(9)
        self.entries[token] = Entry(scope, feature, pages, monotonic() + TTL, size)
        self.bytes += size
        asyncio.get_running_loop().call_later(TTL, self.drop, token)
        return token

    def take(self, token, scope, permits):
        entry = self.entries.get(token)
        if not entry:
            return None
        if entry.deadline <= monotonic():
            self.drop(token)
            return None
        # Another user's attempt cannot invalidate a legitimate continuation.
        if entry.scope != scope:
            return None
        if not permits(entry.feature):
            self.drop(token)
            return None
        return self.drop(token)


cache = Continuations()
