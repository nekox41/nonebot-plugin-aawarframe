"""OCR status integrity, importability, and diagnostic cache regressions."""

import hashlib
import json
from types import SimpleNamespace

import httpx
import pytest

from nonebot_plugin_aawarframe.admin.server import OCR_MODEL_FILES, inspect_ocr_models


def make_model_fixture(root):
    hashes = {}
    for name in OCR_MODEL_FILES:
        content = (name + "-fixture").encode()
        (root / name).write_bytes(content)
        hashes[name] = hashlib.sha256(content).hexdigest()
    (root / "manifest.json").write_text(
        json.dumps({"version": 1, "files": hashes}),
        encoding="utf-8",
    )


def test_model_integrity_rejects_tampered_and_missing_files(tmp_path):
    make_model_fixture(tmp_path)
    (tmp_path / "rec.onnx").write_bytes(b"tampered")
    (tmp_path / "riven_template_32.json").unlink()

    models, error, ready = inspect_ocr_models(tmp_path)

    assert error is not None
    assert ready is False
    by_name = {item["name"]: item for item in models}
    assert by_name["det.onnx"]["verified"] is True
    assert by_name["rec.onnx"]["exists"] is True
    assert by_name["rec.onnx"]["verified"] is False
    assert by_name["riven_template_32.json"]["exists"] is False
    assert by_name["riven_template_32.json"]["verified"] is False


def test_model_integrity_rejects_missing_or_invalid_manifest(tmp_path):
    make_model_fixture(tmp_path)
    (tmp_path / "manifest.json").write_text("{}", encoding="utf-8")

    models, error, ready = inspect_ocr_models(tmp_path)

    assert error is not None
    assert ready is False
    assert not any(item["verified"] for item in models)


@pytest.mark.asyncio
async def test_ocr_status_caches_environment_but_refreshes_process_state(tmp_path, monkeypatch):
    from nonebot_plugin_aawarframe.admin.server import create_app
    from nonebot_plugin_aawarframe.config import RuntimeConfig

    make_model_fixture(tmp_path)
    monkeypatch.setattr("nonebot_plugin_aawarframe.admin.server.OCR_MODEL_ROOT", tmp_path)
    modules = {
        "PIL": "Pillow",
        "cv2": "opencv-python-headless",
        "numpy": "numpy",
        "rapidocr": "rapidocr",
        "onnxruntime": "onnxruntime",
    }
    dependencies = {
        module: {"package": package, "installed": True, "version": "1.0", "error": None}
        for module, package in modules.items()
    }

    class Child:
        returncode = 0

        async def communicate(self):
            return json.dumps(
                {
                    "python": "3.12.1",
                    "executable": "python",
                    "dependencies": dependencies,
                }
            ).encode(), b""

    calls = []

    async def fake_spawn(*args, **kwargs):
        calls.append(args)
        return Child()

    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.admin.server.asyncio.create_subprocess_exec",
        fake_spawn,
    )
    runtime = SimpleNamespace(
        grq=object(),
        config=RuntimeConfig(),
        ocr=SimpleNamespace(process=None, errors=[]),
    )
    app = create_app(runtime)
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://127.0.0.1",
        headers={"host": "127.0.0.1"},
    ) as client:
        first = await client.get("/api/ocr/status")
        runtime.ocr.process = SimpleNamespace(returncode=None)
        second = await client.get("/api/ocr/status")

    assert first.json()["state"] == "stopped"
    assert second.json()["state"] == "running"
    assert len(calls) == 1
    assert "importlib.import_module" in calls[0][3]


@pytest.mark.asyncio
async def test_ocr_status_is_not_ready_when_dependency_import_fails(tmp_path, monkeypatch):
    from nonebot_plugin_aawarframe.admin.server import create_app
    from nonebot_plugin_aawarframe.config import RuntimeConfig

    make_model_fixture(tmp_path)
    monkeypatch.setattr("nonebot_plugin_aawarframe.admin.server.OCR_MODEL_ROOT", tmp_path)
    dependencies = {
        "PIL": {"package": "Pillow", "installed": True, "version": "1.0", "error": None},
        "cv2": {
            "package": "opencv-python-headless",
            "installed": False,
            "version": "4.0",
            "error": "ImportError: shared library missing",
        },
    }

    class Child:
        returncode = 0

        async def communicate(self):
            return json.dumps(
                {"python": "3.12.1", "executable": "python", "dependencies": dependencies}
            ).encode(), b""

    async def fake_spawn(*args, **kwargs):
        return Child()

    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.admin.server.asyncio.create_subprocess_exec",
        fake_spawn,
    )
    runtime = SimpleNamespace(
        grq=object(),
        config=RuntimeConfig(),
        ocr=SimpleNamespace(process=None, errors=[]),
    )
    app = create_app(runtime)
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://127.0.0.1",
        headers={"host": "127.0.0.1"},
    ) as client:
        response = await client.get("/api/ocr/status")

    data = response.json()
    assert response.status_code == 200
    assert data["ready"] is False
    assert data["dependencies"]["cv2"]["installed"] is False
    assert data["dependencies"]["cv2"]["error"] == "ImportError: shared library missing"
