"""Bounded retry on transient network errors in the asset downloaders.

Network-free: fake openers and a fake ``sleep`` record the backoff delays.
"""

from __future__ import annotations

import hashlib
import http.client
import io
import socket
import ssl
import urllib.error
from pathlib import Path

import pytest

from rule_engine import fetch_assets
from rule_engine.fetch_assets import (
    InsecureURLError,
    PackPinError,
    _download_no_pin,
    _download_verified,
)

URL = "https://example.invalid/pack.zip"
PAYLOAD = b"pack-bytes" * 100
PIN = {"sha256": hashlib.sha256(PAYLOAD).hexdigest(), "size": len(PAYLOAD)}


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class _Opener:
    """Raises each queued error in turn, then serves ``payload``."""

    def __init__(self, errors, payload=PAYLOAD):
        self.errors = list(errors)
        self.payload = payload
        self.calls = 0

    def open(self, req, timeout=None):  # noqa: A003
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return _Resp(self.payload)


def _http(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(URL, code, "x", None, None)  # type: ignore[arg-type]


def _run(tmp_path: Path, opener, delays):
    return _download_verified(
        URL, PIN, tmp_path, provider="azure", opener=opener, sleep=delays.append
    )


def test_success_after_transient_failures(tmp_path, capsys):
    op = _Opener(
        [urllib.error.URLError(OSError(101, "Network is unreachable")), _http(503), _http(429)]
    )
    delays: list[float] = []
    out = _run(tmp_path, op, delays)
    assert out.read_bytes() == PAYLOAD
    assert op.calls == 4
    assert delays == [5.0, 15.0, 45.0]
    err = capsys.readouterr().err
    assert "[azure] transient error, retrying (attempt 1/4" in err
    assert "attempt 3/4" in err


@pytest.mark.parametrize(
    "exc",
    [
        ConnectionResetError("reset"),
        TimeoutError("t"),
        socket.gaierror("dns"),
        ssl.SSLError("eof"),
        http.client.RemoteDisconnected("closed"),
    ],
)
def test_other_transient_types_retry(tmp_path, exc):
    op = _Opener([exc])
    delays: list[float] = []
    _run(tmp_path, op, delays)
    assert op.calls == 2 and delays == [5.0]


def test_gives_up_with_original_error(tmp_path):
    errs = [urllib.error.URLError(OSError(101, "Network is unreachable")) for _ in range(4)]
    op = _Opener(errs)
    delays: list[float] = []
    with pytest.raises(urllib.error.URLError) as ei:
        _run(tmp_path, op, delays)
    assert ei.value is errs[-1]
    assert op.calls == 4
    assert delays == [5.0, 15.0, 45.0]
    assert sum(delays) < 90
    assert list(tmp_path.iterdir()) == []  # no stray .part file


@pytest.mark.parametrize("code", [400, 403, 404])
def test_no_retry_on_http_4xx(tmp_path, code):
    op = _Opener([_http(code)])
    delays: list[float] = []
    with pytest.raises(urllib.error.HTTPError):
        _run(tmp_path, op, delays)
    assert op.calls == 1 and delays == []


def test_no_retry_on_hash_mismatch(tmp_path):
    op = _Opener([], payload=b"tampered")
    delays: list[float] = []
    with pytest.raises(PackPinError):
        _run(tmp_path, op, delays)
    assert op.calls == 1 and delays == []


def test_no_retry_on_insecure_redirect_or_url(tmp_path):
    op = _Opener([InsecureURLError("http://x")])
    delays: list[float] = []
    with pytest.raises(InsecureURLError):
        _run(tmp_path, op, delays)
    assert op.calls == 1 and delays == []
    with pytest.raises(InsecureURLError):
        _download_verified("http://example.invalid/p.zip", PIN, tmp_path, opener=_Opener([]))


def test_mid_stream_failure_restarts_clean(tmp_path):
    class _Flaky(_Opener):
        def open(self, req, timeout=None):  # noqa: A003
            self.calls += 1
            if self.calls == 1:
                r = _Resp(PAYLOAD[:50])
                real = r.read
                state = {"n": 0}

                def read(n=-1):
                    state["n"] += 1
                    if state["n"] == 2:
                        raise ConnectionResetError("mid-stream")
                    return real(n)

                r.read = read  # type: ignore[method-assign]
                return r
            return _Resp(PAYLOAD)

    op = _Flaky([])
    delays: list[float] = []
    out = _run(tmp_path, op, delays)
    assert out.read_bytes() == PAYLOAD  # digest/size not polluted by the partial read
    assert delays == [5.0]


def test_no_pin_download_retries(tmp_path):
    op = _Opener([_http(502)])
    delays: list[float] = []
    p = _download_no_pin(URL, tmp_path, opener=op, sleep=delays.append)
    assert p.read_bytes() == PAYLOAD and delays == [5.0]


def test_no_pin_download_no_retry_on_404(tmp_path):
    op = _Opener([_http(404)])
    with pytest.raises(urllib.error.HTTPError):
        _download_no_pin(URL, tmp_path, opener=op, sleep=lambda s: None)
    assert op.calls == 1
    assert list(tmp_path.iterdir()) == []


def test_defaults_unchanged():
    assert fetch_assets.RETRY_ATTEMPTS == 4
    assert fetch_assets.RETRY_BASE_DELAY == 5.0
