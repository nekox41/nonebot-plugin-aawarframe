from io import BytesIO
from urllib.error import HTTPError

import pytest

from scripts import build_resources


class Response(BytesIO):
    headers = {"Content-Length": "4"}


def test_resource_seed_retries_transient_cdn_failure(monkeypatch, tmp_path):
    calls = []

    def open_resource(request, timeout):
        calls.append(request.full_url)
        if len(calls) == 1:
            raise HTTPError(request.full_url, 503, "temporary", {}, None)
        return Response(b"seed")

    monkeypatch.setattr(build_resources, "urlopen", open_resource)
    monkeypatch.setattr(build_resources.time, "sleep", lambda delay: None)
    target = tmp_path / "seed.json"
    build_resources.download("https://example.invalid/seed", target)
    assert len(calls) == 2 and target.read_bytes() == b"seed"


def test_resource_seed_permission_failure_does_not_retry(monkeypatch, tmp_path):
    calls = []

    def forbidden(request, timeout):
        calls.append(request.full_url)
        raise HTTPError(request.full_url, 403, "forbidden", {}, None)

    monkeypatch.setattr(build_resources, "urlopen", forbidden)
    target = tmp_path / "seed.json"
    with pytest.raises(HTTPError):
        build_resources.download("https://example.invalid/seed", target)
    assert len(calls) == 1 and not target.exists()
