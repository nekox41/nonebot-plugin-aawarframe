"""Background preparation of public, globally shared weekly cards (no QQ delivery)."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from typing import Protocol

from ..models.common import Card, utcnow
from .public_weeklies import PUBLIC_WEEKLY_FEATURES, classify, feature_key, previewable_partial
from .weekly import week_bounds

logger = logging.getLogger(__name__)

# After the official Monday UTC reset, allow the upstream time to refresh.
RESET_GRACE_SECONDS = 60
RETRY_DELAYS = (120, 240, 480, 960, 1920, 3840, 7680)
ATTEMPT_TIMEOUT = 120.0
CLOCK_RECHECK_SECONDS = 3600
FEATURES = tuple(
    sorted(PUBLIC_WEEKLY_FEATURES, key=lambda feature: (feature != "weekly_report", feature))
)


class PrewarmRenderer(Protocol):
    async def __call__(self, card: Card, *, theme: str) -> bool: ...


class WeeklyPrewarm:
    def __init__(
        self,
        query: Callable[[str], Awaitable[Card]],
        render: PrewarmRenderer,
        theme: Callable[[], str],
        *,
        enabled: bool = True,
        themes: Sequence[str] = (),
        now: Callable[[], datetime] = utcnow,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.query = query
        self.render = render
        self.theme = theme
        self.now = now
        self.sleep = sleep
        self.enabled = enabled
        self.themes = self.resolve_themes(themes)
        self.task: asyncio.Task[None] | None = None
        self.started = False
        self.changed = asyncio.Event()
        self.week: datetime | None = None
        self.completed: set[tuple[str, str]] = set()
        self.failures: dict[tuple[str, str], tuple[int, datetime]] = {}

    def resolve_themes(self, themes: Sequence[str]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(themes or (self.theme(),)))

    def configure(self, *, enabled: bool, themes: Sequence[str]) -> None:
        selected = self.resolve_themes(themes)
        if (enabled, selected) == (self.enabled, self.themes):
            return
        self.enabled, self.themes = enabled, selected
        self.changed.set()
        if not enabled and self.task is not None:
            self.task.cancel()
        elif self.started:
            self.ensure_task()

    def ensure_task(self) -> None:
        if self.enabled and (self.task is None or self.task.done()):
            self.task = asyncio.create_task(self.run(), name="aawf-weekly-prewarm")
            self.task.add_done_callback(self.task_finished)

    def task_finished(self, task: asyncio.Task[None]) -> None:
        if self.task is not task:
            return
        self.task = None
        if task.cancelled():
            # Settings may have been re-enabled while a cancelled task was
            # unwinding. Start the replacement only after the old task exits.
            if self.started and self.enabled:
                self.ensure_task()
        elif (error := task.exception()) is not None:
            logger.error("周常预热调度器停止：%s", type(error).__name__)

    def start(self) -> None:
        self.started = True
        self.ensure_task()

    async def close(self) -> None:
        self.started = False
        task = self.task
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self.task is task:
                self.task = None

    async def wait_until(self, target: datetime) -> None:
        # Calendar time remains authoritative if the host clock changes.
        # A settings update also wakes next-week waits and retry backoffs.
        while (
            not self.changed.is_set() and (remaining := (target - self.now()).total_seconds()) > 0
        ):
            sleeper = asyncio.create_task(self.sleep(min(remaining, CLOCK_RECHECK_SECONDS)))
            changed = asyncio.create_task(self.changed.wait())
            try:
                done, _ = await asyncio.wait(
                    (sleeper, changed), return_when=asyncio.FIRST_COMPLETED
                )
                if sleeper in done:
                    await sleeper
            finally:
                for task in (sleeper, changed):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(sleeper, changed, return_exceptions=True)

    def within_week(self, start: datetime, end: datetime) -> bool:
        return start <= self.now() < end

    async def prepare(self, feature: str, start: datetime, end: datetime, theme: str) -> bool:
        if feature not in PUBLIC_WEEKLY_FEATURES or not self.within_week(start, end):
            return False
        try:
            async with asyncio.timeout(ATTEMPT_TIMEOUT):
                card = await self.query(feature)
                if not self.within_week(start, end):
                    return False
                current = self.now()
                edition = classify(card, current)
                if edition is None:
                    # Current-week public partial data can still be useful to
                    # first queries. Briefly warm it, never count it as a full
                    # edition or stop the remaining retry budget.
                    if feature_key(card) == feature and previewable_partial(card, current):
                        await self.render(card, theme=theme)
                    return False
                if edition.feature != feature or edition.expiry != end:
                    return False
                # Normal query and render caches; no global theme change or
                # construction of QQ messages.
                if not await self.render(edition.card, theme=theme):
                    return False
                return self.within_week(start, end)
        except Exception as exc:
            # Isolate unavailable sources and do not disclose request credentials.
            logger.warning("周常图片预热失败：%s (%s)", feature, type(exc).__name__)
            return False

    def begin_week(self, start: datetime) -> None:
        if self.week != start:
            self.week = start
            self.completed.clear()
            self.failures.clear()

    async def warm_week(self, start: datetime, end: datetime, themes: Sequence[str]) -> None:
        self.begin_week(start)
        # One serial job per theme/feature. Successful or exhausted jobs are not
        # scheduled again if unrelated settings are saved during this week.
        keys = [(theme, feature) for theme in themes for feature in FEATURES]
        maximum = len(RETRY_DELAYS) + 1
        while self.enabled and not self.changed.is_set() and self.within_week(start, end):
            now = self.now()
            pending = [
                key
                for key in keys
                if key not in self.completed and self.failures.get(key, (0, now))[0] < maximum
            ]
            if not pending:
                return
            due = [key for key in pending if self.failures.get(key, (0, now))[1] <= now]
            if not due:
                await self.wait_until(min(end, *(self.failures[key][1] for key in pending)))
                continue
            for key in due:
                if not self.enabled or self.changed.is_set() or not self.within_week(start, end):
                    return
                theme, feature = key
                complete = await self.prepare(feature, start, end, theme)
                if not self.within_week(start, end):
                    return
                if complete:
                    self.completed.add(key)
                    self.failures.pop(key, None)
                    continue
                attempts = self.failures.get(key, (0, now))[0] + 1
                if attempts >= maximum:
                    logger.info("本周预热重试已结束，仍可按需查询：%s (%s)", feature, theme)
                    next_attempt = end
                else:
                    next_attempt = self.now() + timedelta(seconds=RETRY_DELAYS[attempts - 1])
                self.failures[key] = (attempts, next_attempt)

    async def run(self) -> None:
        grace = timedelta(seconds=RESET_GRACE_SECONDS)
        while self.enabled:
            self.changed.clear()
            start, end = week_bounds(self.now())
            if self.now() < start + grace:
                await self.wait_until(start + grace)
                continue
            await self.warm_week(start, end, self.themes)
            await self.wait_until(end + grace)
