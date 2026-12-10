"""FIFO dispatch for Market HTTP attempts within one runtime."""

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx


class MarketRequestQueue:
    def __init__(
        self,
        path: Path | None,
        wait_for_slot: Callable[[], Awaitable[None]],
        mark_dispatch: Callable[[], None],
        send: Callable[..., Awaitable[httpx.Response]],
    ):
        self.db = sqlite3.connect(path if path is not None else ":memory:")
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL,
                headers TEXT
            )
        """)
        # Requests from a previous runtime no longer have callers awaiting results.
        with self.db:
            self.db.execute("DELETE FROM requests")
        self.wait_for_slot = wait_for_slot
        self.mark_dispatch = mark_dispatch
        self.send = send
        self.pending: dict[int, asyncio.Future[httpx.Response]] = {}
        self.in_flight: dict[int, asyncio.Task[None]] = {}
        self.worker: asyncio.Task[None] | None = None
        self.closed = False

    async def request(self, url: str, headers: dict[str, str] | None) -> httpx.Response:
        if self.closed:
            raise RuntimeError("Market request queue is closed")
        future = asyncio.get_running_loop().create_future()
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO requests(url, headers) VALUES (?, ?)",
                (url, json.dumps(headers)),
            )
        request_id = cursor.lastrowid
        self.pending[request_id] = future
        if self.worker is None or self.worker.done():
            self.worker = asyncio.create_task(self._run())
        try:
            return await future
        finally:
            self.pending.pop(request_id, None)
            task = self.in_flight.get(request_id)
            if task is None and not self.closed:
                with self.db:
                    self.db.execute("DELETE FROM requests WHERE id = ?", (request_id,))

    async def _run(self) -> None:
        try:
            while self.db.execute("SELECT 1 FROM requests LIMIT 1").fetchone() is not None:
                await self.wait_for_slot()
                with self.db:
                    row = self.db.execute(
                        "SELECT id, url, headers FROM requests ORDER BY id LIMIT 1"
                    ).fetchone()
                    if row is None:
                        return
                    request_id, url, headers = row
                    self.db.execute("DELETE FROM requests WHERE id = ?", (request_id,))
                dispatched = asyncio.Event()
                self.in_flight[request_id] = asyncio.create_task(
                    self._send(
                        request_id, self.pending[request_id], url, json.loads(headers), dispatched
                    )
                )
                await dispatched.wait()
        except Exception as exc:
            for request_id, future in self.pending.items():
                if request_id not in self.in_flight and not future.done():
                    future.set_exception(exc)

    async def _send(
        self,
        request_id: int,
        future: asyncio.Future[httpx.Response],
        url: str,
        headers: dict[str, str] | None,
        dispatched: asyncio.Event,
    ) -> None:
        try:
            if future.cancelled():
                return
            self.mark_dispatch()
            dispatched.set()
            response = await self.send(url, headers=headers)
        except Exception as exc:
            if not future.done():
                future.set_exception(exc)
        else:
            if not future.done():
                future.set_result(response)
        finally:
            dispatched.set()
            self.in_flight.pop(request_id, None)

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        tasks = list(self.in_flight.values())
        if self.worker is not None:
            tasks.append(self.worker)
        for task in tasks:
            task.cancel()
        for future in self.pending.values():
            future.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        with self.db:
            self.db.execute("DELETE FROM requests")
        self.db.close()
