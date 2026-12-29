"""Resource limits for passive Riven OCR for QQ official messages."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nonebot_plugin_aawarframe import router
from nonebot_plugin_aawarframe.infrastructure.riven_ocr import MAX_ANALYSES, RivenOCR
from nonebot_plugin_aawarframe.models.errors import UserInputError


@pytest.mark.asyncio
async def test_passive_admission_uses_atomic_shared_lower_limit():
    ocr = RivenOCR()
    limit = max(1, MAX_ANALYSES // 2)
    gate = asyncio.Event()
    full = asyncio.Event()

    async def work():
        async with ocr.admission(max_pending=limit):
            if ocr.pending == limit:
                full.set()
            await gate.wait()

    tasks = [asyncio.create_task(work()) for _ in range(limit)]
    try:
        await asyncio.wait_for(full.wait(), 1)
        assert ocr.pending == limit
        with pytest.raises(UserInputError):
            async with ocr.admission(max_pending=limit):
                pass
    finally:
        gate.set()
        await asyncio.gather(*tasks)
    assert ocr.pending == 0


@pytest.mark.asyncio
async def test_qq_passive_ignores_quoted_images_and_failed_downloads(monkeypatch):
    bot = SimpleNamespace(type="QQ")

    def image(url):
        return SimpleNamespace(type="image", data={"url": url})

    event = SimpleNamespace(
        get_message=lambda: [
            SimpleNamespace(type="text", data={"text": "hello"}),
            image("https://gchat.qpic.cn/failed"),
            image("https://gchat.qpic.cn/next"),
            image("https://gchat.qpic.cn/exceeds-count"),
        ],
        get_reply_message=lambda: [image("https://gchat.qpic.cn/quoted")],
    )
    monkeypatch.setattr(router, "MAX_PASSIVE_IMAGES", 2)
    monkeypatch.setattr(router, "MAX_PASSIVE_IMAGE_BYTES", 5)
    download = AsyncMock(side_effect=[None, b"1234"])
    monkeypatch.setattr("nonebot_plugin_aawarframe.media_qq.download_image", download)
    assert await router.read_message_images(bot, event) == [b"1234"]
    assert [call.args[0] for call in download.await_args_list] == [
        "https://gchat.qpic.cn/failed",
        "https://gchat.qpic.cn/next",
    ]


@pytest.mark.asyncio
async def test_qq_passive_extraction_caps_image_count_and_total_bytes(monkeypatch):
    bot = SimpleNamespace(type="QQ")
    segments = [
        SimpleNamespace(type="image", data={"url": f"https://gchat.qpic.cn/{index}"})
        for index in range(4)
    ]
    event = SimpleNamespace(get_message=lambda: segments)
    monkeypatch.setattr(router, "MAX_PASSIVE_IMAGES", 3)
    monkeypatch.setattr(router, "MAX_PASSIVE_IMAGE_BYTES", 5)
    download = AsyncMock(side_effect=[b"1234", b"5678", b"90"])
    monkeypatch.setattr("nonebot_plugin_aawarframe.media_qq.download_image", download)

    images = await router.read_message_images(bot, event)

    assert images == [b"1234"]
    assert download.await_count == 2


@pytest.mark.asyncio
async def test_qq_passive_extraction_never_downloads_more_than_image_limit(monkeypatch):
    bot = SimpleNamespace(type="QQ")
    segments = [
        SimpleNamespace(type="image", data={"url": f"https://gchat.qpic.cn/{index}"})
        for index in range(5)
    ]
    event = SimpleNamespace(get_message=lambda: segments)
    monkeypatch.setattr(router, "MAX_PASSIVE_IMAGES", 2)
    monkeypatch.setattr(router, "MAX_PASSIVE_IMAGE_BYTES", 100)
    download = AsyncMock(side_effect=[b"a", b"b", b"c"])
    monkeypatch.setattr("nonebot_plugin_aawarframe.media_qq.download_image", download)

    images = await router.read_message_images(bot, event)

    assert images == [b"a", b"b"]
    assert download.await_count == 2
