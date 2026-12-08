"""Regression tests for OCR worker failures and cancellation."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from nonebot_plugin_aawarframe.infrastructure.riven_ocr import RivenOCR
from nonebot_plugin_aawarframe.models.errors import UserInputError


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [RuntimeError("worker exited unexpectedly"), asyncio.TimeoutError()],
)
async def test_recognize_worker_failure_closes_process_and_releases_admission(failure):
    ocr = RivenOCR()
    process = SimpleNamespace(
        returncode=None,
        stdin=SimpleNamespace(write=Mock(), drain=AsyncMock()),
        kill=Mock(),
        wait=AsyncMock(),
    )
    ocr.process = process
    ocr.start = AsyncMock()
    ocr.read = AsyncMock(side_effect=failure)

    with pytest.raises(UserInputError, match="识别服务暂不可用"):
        await ocr.recognize(b"image", lambda rows: rows)

    process.kill.assert_called_once()
    process.wait.assert_awaited_once()
    assert ocr.process is None
    assert ocr.pending == 0


@pytest.mark.asyncio
async def test_recognize_cancellation_closes_worker_and_releases_admission():
    ocr = RivenOCR()
    entered = asyncio.Event()
    process = SimpleNamespace(
        returncode=None,
        stdin=SimpleNamespace(write=Mock(), drain=AsyncMock()),
        kill=Mock(),
        wait=AsyncMock(),
    )
    ocr.process = process
    ocr.start = AsyncMock()

    async def blocked_read():
        entered.set()
        await asyncio.Event().wait()

    ocr.read = blocked_read
    task = asyncio.create_task(ocr.recognize(b"image", lambda rows: rows))
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    process.kill.assert_called_once()
    process.wait.assert_awaited_once()
    assert ocr.process is None
    assert ocr.pending == 0
