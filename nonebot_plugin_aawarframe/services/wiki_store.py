"""Persistent local index of HuijiWiki pages."""

import sqlite3
import threading
from pathlib import Path

from ..models.wiki import WIKI_RESULT_LIMIT, WikiEntry, WikiSearchResult


class WikiStore:
    def __init__(self, path: Path | None = None):
        if path is not None:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(
            str(path) if path is not None else ":memory:",
            check_same_thread=False,
        )
        self.db.execute("PRAGMA foreign_keys = ON")
        if path is not None:
            self.db.execute("PRAGMA journal_mode = WAL")
            path.chmod(0o600)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS wiki_pages (
                id INTEGER PRIMARY KEY,
                page_name TEXT NOT NULL,
                page_description TEXT NOT NULL,
                page_url TEXT NOT NULL UNIQUE
            );
            DROP TABLE IF EXISTS wiki_keys;
            """
        )

    @staticmethod
    def _escape_like(value: str) -> str:
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def search(self, keyword: str, limit: int = WIKI_RESULT_LIMIT) -> WikiSearchResult | None:
        keyword = keyword.strip()
        if not keyword:
            return None

        escaped = self._escape_like(keyword)
        with self.lock:
            rows = self.db.execute(
                """
                SELECT page_name, page_description, page_url
                FROM wiki_pages
                WHERE page_name LIKE ? ESCAPE '\\'
                ORDER BY
                    CASE
                        WHEN page_name = ? THEN 0
                        WHEN page_name LIKE ? ESCAPE '\\' THEN 1
                        ELSE 2
                    END,
                    page_name COLLATE NOCASE,
                    page_url
                LIMIT ?
                """,
                (f"%{escaped}%", keyword, f"{escaped}%", min(limit, WIKI_RESULT_LIMIT)),
            ).fetchall()

        if not rows:
            return None
        return WikiSearchResult(
            query=keyword,
            entries=[
                WikiEntry(title=title, description=description, url=url)
                for title, description, url in rows
            ],
        )

    def put(self, entries: list[WikiEntry]) -> None:
        if not entries:
            return
        with self.lock, self.db:
            self.db.executemany(
                """
                INSERT INTO wiki_pages(page_name, page_description, page_url)
                VALUES (?, ?, ?)
                ON CONFLICT(page_url) DO UPDATE SET
                    page_name=excluded.page_name,
                    page_description=excluded.page_description
                """,
                [
                    (entry.title, entry.description, str(entry.url))
                    for entry in entries
                ],
            )

    def close(self) -> None:
        with self.lock:
            self.db.close()
