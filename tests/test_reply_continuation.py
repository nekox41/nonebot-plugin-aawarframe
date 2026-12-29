from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nonebot_plugin_aawarframe import router
from nonebot_plugin_aawarframe.protocols import continuation
from nonebot_plugin_aawarframe.protocols.message import Message, MessageSegment


@pytest.fixture
def env(monkeypatch):
    cache = continuation.Continuations()
    monkeypatch.setattr(continuation, "cache", cache)
    control = SimpleNamespace(
        group_enabled=lambda *_: True, permits_feature=lambda feature, *_: feature == "market"
    )
    monkeypatch.setattr(router, "get_runtime", lambda: SimpleNamespace(control=control))
    monkeypatch.setattr(
        router, "get_driver", lambda: SimpleNamespace(config=SimpleNamespace(command_start={"/"}))
    )
    bot = SimpleNamespace(type="QQ", self_id="app", send=AsyncMock())

    def event(user="member", group="scope"):
        return SimpleNamespace(group_openid=group, get_user_id=lambda: user, _reply_seq=0)

    return SimpleNamespace(bot=bot, event=event, cache=cache, control=control)


def cards(n):
    return Message(MessageSegment.image(bytes([index])) for index in range(n))


@pytest.mark.asyncio
async def test_passive_continuation_single_use_scope_and_page_budget(env):
    await router.reply(env.bot, env.event(), cards(7), feature="market")
    assert env.bot.send.await_count == 5
    first = env.bot.send.await_args_list
    assert [call.args[1][0].data["content"] for call in first[:4]] == [bytes([i]) for i in range(4)]
    hint = first[-1].args[1].extract_plain_text()
    token = router.continuation_token(hint.split("：")[-1], {"/"})
    assert token is not None
    assert len(env.cache.entries) == 1
    await router.continue_reply(env.bot, env.event(user="other"), token)
    assert env.bot.send.await_args.args[-1] == "续页已失效。"
    assert len(env.cache.entries) == 1
    await router.continue_reply(env.bot, env.event(group="other"), token)
    assert env.bot.send.await_args.args[-1] == "续页已失效。"
    await router.continue_reply(env.bot, env.event(), token)
    rest = env.bot.send.await_args_list[-3:]
    assert [call.args[1][0].data["content"] for call in rest] == [bytes([i]) for i in range(4, 7)]
    assert env.cache.bytes == 0
    await router.continue_reply(env.bot, env.event(), token)
    assert env.bot.send.await_args.args[-1] == "续页已失效。"


@pytest.mark.asyncio
async def test_permission_rechecked_and_ordinary_replies_have_no_continuation(env):
    await router.reply(env.bot, env.event(), cards(2), feature="market")
    assert env.bot.send.await_count == 2
    assert not env.cache.entries
    await router.reply(env.bot, env.event(), cards(6), feature="market")
    token = next(iter(env.cache.entries))
    env.control.permits_feature = lambda *_: False
    await router.continue_reply(env.bot, env.event(), token)
    assert env.bot.send.await_args.args[-1] == "续页已失效。"
    assert env.cache.bytes == 0
    await router.reply(env.bot, env.event(), cards(6), feature="not-allowed")
    assert not env.cache.entries


@pytest.mark.asyncio
async def test_cache_memory_and_ttl(env, monkeypatch):
    monkeypatch.setattr(continuation, "MAX_BYTES", 4000)
    monkeypatch.setattr(continuation, "MAX_ENTRIES", 1)
    pages = router.convert(cards(1), "qq")
    token1 = env.cache.put(("app", "scope", "member"), "market", pages)
    token2 = env.cache.put(("app", "scope", "member"), "market", pages)
    assert token1 not in env.cache.entries and token2 in env.cache.entries
    monkeypatch.setattr(continuation, "monotonic", lambda: env.cache.entries[token2].deadline + 1)
    assert env.cache.take(token2, ("app", "scope", "member"), lambda *_: True) is None
    assert env.cache.bytes == 0
