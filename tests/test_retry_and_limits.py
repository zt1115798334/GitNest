from io import BytesIO

import httpx
import pytest
from PIL import Image

import gitnest.providers.base as provider_base
from gitnest.config import MAX_IMAGE_BYTES
from gitnest.images import validate_image
from gitnest.providers.base import ProviderError
from gitnest.providers.github import GitHubProvider


def _github(handler):
    provider = GitHubProvider("acme", "pics", "main", "token")
    provider.client.close()
    provider.client = httpx.Client(transport=httpx.MockTransport(handler))
    return provider


def test_transient_503_is_retried(monkeypatch):
    monkeypatch.setattr(provider_base.time, "sleep", lambda _: None)
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) < 3:
            return httpx.Response(503, text="upstream connect error")
        return httpx.Response(200, json={"default_branch": "main"})

    provider = _github(handler)
    try:
        response = provider._request("GET", "/repos/acme/pics")
        assert response.json()["default_branch"] == "main"
        assert len(calls) == 3
    finally:
        provider.close()


def test_persistent_503_fails_after_all_attempts(monkeypatch):
    monkeypatch.setattr(provider_base.time, "sleep", lambda _: None)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503, text="upstream connect error")

    provider = _github(handler)
    try:
        with pytest.raises(ProviderError) as error:
            provider._request("GET", "/repos/acme/pics")
        assert error.value.status_code == 503
        assert len(calls) == provider_base.MAX_REQUEST_ATTEMPTS
    finally:
        provider.close()


def test_connection_reset_is_retried(monkeypatch):
    monkeypatch.setattr(provider_base.time, "sleep", lambda _: None)
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ConnectError("connection reset", request=request)
        return httpx.Response(200, json={})

    provider = _github(handler)
    try:
        assert provider._request("GET", "/repos/acme/pics").json() == {}
        assert len(calls) == 2
    finally:
        provider.close()


def test_404_is_not_retried(monkeypatch):
    monkeypatch.setattr(provider_base.time, "sleep", lambda _: None)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(404, json={"message": "Not Found"})

    provider = _github(handler)
    try:
        with pytest.raises(ProviderError) as error:
            provider._request("GET", "/repos/acme/pics")
        assert error.value.status_code == 404
        assert len(calls) == 1
    finally:
        provider.close()


def test_large_camera_photo_is_accepted():
    assert MAX_IMAGE_BYTES >= 100 * 1024 * 1024

    stream = BytesIO()
    Image.new("RGB", (32, 24), "red").save(stream, format="JPEG")
    # Trailing bytes after the JPEG EOI marker are ignored by Pillow, giving a
    # cheap stand-in for a 21 MB+ camera JPEG.
    content = stream.getvalue() + b"\x00" * (25 * 1024 * 1024)
    assert len(content) > 20 * 1024 * 1024

    validate_image(content, "LLP_1669.jpg")


def _gitee(handler):
    from gitnest.providers.gitee import GiteeProvider
    provider = GiteeProvider("acme", "pics", "main", "token")
    provider.client.close()
    provider.client = httpx.Client(transport=httpx.MockTransport(handler))
    return provider


def test_gitee_list_file_response_is_treated_as_missing():
    def handler(request):
        return httpx.Response(200, json=[{"name": "sub", "type": "dir"}])

    provider = _gitee(handler)
    try:
        with pytest.raises(ProviderError) as error:
            provider.get_file("images/a.jpg")
        assert error.value.status_code == 404
        assert "list" not in str(error.value).lower()
    finally:
        provider.close()


def test_gitee_repo_info_list_response_is_reported_clearly():
    def handler(request):
        return httpx.Response(200, json=[{"message": "bad token"}])

    provider = _gitee(handler)
    provider.branch = ""
    try:
        with pytest.raises(ProviderError) as error:
            provider._ensure_branch()
        assert "格式异常" in str(error.value)
    finally:
        provider.close()


def test_gitee_create_uses_post_and_update_uses_put():
    from gitnest.providers.gitee import GiteeProvider
    calls = []

    def handler(request):
        body = request.content.decode("utf-8", "ignore")
        calls.append((request.method, body))
        return httpx.Response(201, json={"content": {}, "commit": {}})

    provider = GiteeProvider("acme", "pics", "main", "token")
    provider.client.close()
    provider.client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        provider.put_file("images/new.jpg", b"x", "create")
        provider.put_file("images/existing.jpg", b"y", "update", sha="abc123")
    finally:
        provider.close()

    assert calls[0][0] == "POST"
    assert "sha=" not in calls[0][1]  # new file must not send sha
    assert calls[1][0] == "PUT"
    assert "sha=abc123" in calls[1][1]  # update sends the existing sha


def test_gitee_list_normalises_null_size():
    from gitnest.providers.gitee import GiteeProvider

    def handler(request):
        return httpx.Response(200, json=[{
            "path": "images/a.jpg", "name": "a.jpg", "size": None,
            "type": "file", "sha": "abc",
        }])

    provider = GiteeProvider("acme", "pics", "master", "token")
    provider.client.close()
    provider.client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        items = provider.list_path("images")
        assert len(items) == 1
        assert items[0].size == 0
    finally:
        provider.close()


def test_format_bytes_handles_none():
    from gitnest.theme import format_bytes
    assert format_bytes(None) == "-- bytes"
    assert format_bytes(2048) == "2,048 bytes"


def test_transport_failure_rebuilds_connection_before_retry(monkeypatch):
    """An SSL/TLS failure must trigger a fresh client for the retry."""
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            # Simulate "EOF occurred in violation of protocol"
            raise httpx.RemoteProtocolError(
                "EOF occurred in violation of protocol (_ssl.c:1082)",
                request=request,
            )
        return httpx.Response(200, json={"ok": True})

    provider = _github(handler)
    monkeypatch.setattr(provider_base.time, "sleep", lambda _: None)
    original_client = provider.client
    try:
        response = provider._request("GET", "/repos/acme/pics")
        assert response.json() == {"ok": True}
        assert len(calls) == 2
        # The client was rebuilt after the TLS failure, not reused.
        assert provider.client is not original_client
    finally:
        provider.close()


def test_client_uses_system_trust_store_not_disabled_verification():
    """Proxy-injected CAs live in the OS store; verification must stay enabled."""
    import ssl
    from gitnest.providers.base import _tls_verification

    verify = _tls_verification()
    assert isinstance(verify, ssl.SSLContext)  # truststore available
    assert verify.verify_mode == ssl.CERT_REQUIRED
    assert verify.check_hostname is True
