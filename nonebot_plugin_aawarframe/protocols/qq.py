"""QQ 官方群通知的原生 Markdown 提及与发送预算。"""

import re
from collections import defaultdict, deque
from time import monotonic

from nonebot.adapters.qq import Message, MessageSegment

_OPENID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
_budget: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def _escape(value: str) -> str:
    # Data from remote providers is text, not QQ syntax or Markdown links.
    return re.sub(r"([\\`*_{}\[\]()<>#+!|])", r"\\\1", value).replace("<", "＜").replace(">", "＞")


def has_valid_member_id(user_id) -> bool:
    user = str(user_id or "").strip()
    return bool(_OPENID.fullmatch(user) and user.lower() not in {"all", "everyone", "0"})


def plain_notice(item) -> str:
    # The adapter's group text serialization does not escape mention-like syntax.
    return "\n".join(
        str(value or "").replace("<", "＜").replace(">", "＞")
        for value in (item.title or "订阅提醒", item.detail)
    )


def group_notice(members, item) -> Message:
    users = dict.fromkeys(str(member.user_id or "").strip() for member in members)
    mentions = " ".join(
        f'<qqbot-at-user id="{user}" />' for user in users if has_valid_member_id(user)
    )
    title = _escape(str(item.title or "订阅提醒"))
    detail = _escape(str(item.detail or ""))
    content = "\n".join(part for part in (title, detail, mentions) if part)
    return Message(MessageSegment.markdown(content))


def reserve_active(bot_id: str, group_id: str) -> None:
    """Conservative per-app and per-target rolling-minute budget, regardless of certification."""
    now = monotonic()
    keys = ((bot_id, ""), (bot_id, group_id))
    for key, limit in zip(keys, (30, 20), strict=True):
        queue = _budget[key]
        while queue and queue[0] <= now - 60:
            queue.popleft()
        if len(queue) >= limit:
            raise RuntimeError("QQ主动推送频控")
    for key in keys:
        _budget[key].append(now)
