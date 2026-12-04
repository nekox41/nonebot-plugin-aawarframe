from datetime import datetime, timezone
from types import SimpleNamespace

import httpx

from nonebot_plugin_aawarframe.admin.server import create_app


class FakeStore:
    def __init__(self):
        self.items = [SimpleNamespace(
            id=7, number=1, bot_id="bot-1", group_id="qq-group:g1",
            user_id="user-1", kind="fissure", label="钢铁裂缝 · 塞德娜",
            created_at=datetime(2026, 12, 4, tzinfo=timezone.utc),
        )]

    def all_active(self):
        return list(self.items)

    def remove(self, subscription_id, bot_id, group_id, user_id):
        before = len(self.items)
        self.items = [item for item in self.items if not (
            item.id == subscription_id and item.bot_id == bot_id
            and item.group_id == group_id and item.user_id == user_id
        )]
        return len(self.items) != before


async def test_admin_subscription_list_and_delete():
    store = FakeStore()
    runtime = SimpleNamespace(grq=SimpleNamespace(), subscriptions=SimpleNamespace(store=store))
    app = create_app(runtime, "long-test-password-12345")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        client.headers["Authorization"] = "Bearer long-test-password-12345"
        response = await client.get("/api/subscriptions")
        assert response.status_code == 200
        assert response.json()["items"][0]["label"] == "钢铁裂缝 · 塞德娜"
        removed = await client.request(
            "DELETE", "/api/subscriptions", json={"subscription_id": 7}
        )
        assert removed.status_code == 200
        assert removed.json()["ok"] is True
        assert (await client.get("/api/subscriptions")).json()["items"] == []
