from abc import ABC, abstractmethod
from dataclasses import dataclass
import ssl
import time

import httpx


def _tls_verification():
    """Use the OS trust store so locally-installed proxy/CA certificates work.

    Corporate proxies and tools such as Clash/Fiddler inject a self-signed CA
    into the system store. Python's bundled certifi does not include it, which
    produces CERTIFICATE_VERIFY_FAILED. truststore keeps verification enabled
    while trusting those user-installed roots.
    """
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        return True  # fall back to httpx/certifi defaults

class ProviderError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code

@dataclass(slots=True)
class RemoteFile:
    path: str
    name: str
    size: int = 0
    sha: str | None = None
    download_url: str | None = None
    type: str = "file"

# Transient upstream/proxy failures and connection resets are common on both
# GitHub and Gitee. Retry them a few times with exponential backoff instead of
# failing the whole file immediately; 4xx errors are never retried.
RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_REQUEST_ATTEMPTS = 4


def request_with_retry(
    client: httpx.Client, method: str, url: str, *, reconnect=None, **kwargs
) -> httpx.Response:
    """Issue an HTTP request, retrying transient failures with backoff.

    A TLS failure (e.g. "EOF occurred in violation of protocol") can leave a
    stale keep-alive connection in the pool. When ``reconnect`` is supplied,
    it is called before each retry to return a fresh client so the next
    attempt uses a new socket instead of the broken one.
    """
    response = None
    transport_failed = False
    for attempt in range(MAX_REQUEST_ATTEMPTS):
        try:
            response = client.request(method, url, **kwargs)
            if response.status_code not in RETRYABLE_STATUSES:
                return response
        except httpx.TransportError:
            if attempt == MAX_REQUEST_ATTEMPTS - 1:
                raise
            transport_failed = True
        if attempt < MAX_REQUEST_ATTEMPTS - 1:
            time.sleep(min(0.5 * (2 ** attempt), 4.0))
            if transport_failed and reconnect is not None:
                fresh = reconnect()
                if fresh is not None:
                    client = fresh
                transport_failed = False
    return response


class GitProvider(ABC):
    def __init__(self, owner: str, repo: str, branch: str, token: str):
        self.owner, self.repo, self.branch, self.token = owner, repo, branch, token
        self.client = self._new_client()

    @staticmethod
    def _new_client() -> httpx.Client:
        return httpx.Client(
            timeout=httpx.Timeout(60, connect=15),
            follow_redirects=True,
            verify=_tls_verification(),
        )

    def reset_connection(self) -> httpx.Client:
        """Drop possibly-stale connections after a network/TLS failure.

        A custom transport (e.g. httpx.MockTransport) has no real socket pool,
        so reuse it as-is. A real HTTP transport is replaced wholesale to get
        a brand-new connection pool.
        """
        old = self.client
        transport = getattr(old, "_transport", None)
        if transport is not None and not isinstance(transport, httpx.HTTPTransport):
            # Custom transport: keep using it and do not close it, otherwise the
            # replacement client would share a closed transport.
            fresh = httpx.Client(
                transport=transport,
                timeout=httpx.Timeout(60, connect=15),
                follow_redirects=True,
            )
            self.client = fresh
            return fresh
        fresh = self._new_client()
        self.client = fresh
        try:
            old.close()
        except Exception:
            pass
        return fresh

    def close(self) -> None:
        self.client.close()

    @abstractmethod
    def list_path(self, path: str = "") -> list[RemoteFile]: ...
    @abstractmethod
    def get_file(self, path: str) -> tuple[bytes, str | None]: ...
    @abstractmethod
    def put_file(self, path: str, content: bytes, message: str, sha: str | None = None) -> dict: ...
    @abstractmethod
    def test_connection(self) -> None: ...

    def list_images(self, base_path: str) -> list[RemoteFile]:
        from gitnest.images import is_image_path, safe_remote_path
        root = safe_remote_path(base_path) if base_path.strip("/") else ""
        pending = [root]
        found: list[RemoteFile] = []
        visited: set[str] = set()
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            try:
                children = self.list_path(current)
            except ProviderError as exc:
                # The configured image root may not exist yet in a new repository.
                # Repository and branch access are validated separately by test_connection().
                if exc.status_code == 404 and current == root:
                    continue
                raise
            for item in children:
                if item.type == "dir":
                    pending.append(item.path)
                elif is_image_path(item.path):
                    found.append(item)
        return sorted(found, key=lambda x: x.path.casefold())
