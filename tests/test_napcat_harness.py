"""Static contract for the manually run NapCat integration harness."""

import ast
from pathlib import Path


def test_napcat_harness_uses_required_fastapi_websocket_driver():
    root = Path(__file__).parent / "napcat"
    source = (root / "bot.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    driver_values = [
        keyword.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "init"
        for keyword in node.keywords
        if keyword.arg == "driver" and isinstance(keyword.value, ast.Constant)
    ]

    assert driver_values == ["~fastapi+~httpx+~websockets"]
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "FastAPI Driver" in readme
    assert "客户端 WebSocket" in readme
