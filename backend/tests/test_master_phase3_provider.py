"""Phase 3 provider reliability tests: bounded retries, timeouts, honest
malformed-output failures and bounded streaming.

All offline tests use local threaded fake HTTP servers on 127.0.0.1 with an
ephemeral port; no external network or real provider keys are used.  The live
Ollama smoke test runs only when BRIEFREADY_TEST_OLLAMA=1.
"""

from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.services import llm_gateway, provider_service
from app.services.provider_adapters import OllamaProvider, ProviderRequestError


class Probe(BaseModel):
    ok: bool
    message: str


# ---------------------------------------------------------------------------
# Local threaded fake HTTP server
# ---------------------------------------------------------------------------


class FakeLLMServer:
    """Threaded local HTTP server driven by a responder callback.

    The responder receives (request_index_1_based, method, path, payload) and
    returns a dict:
      status: int (default 200)
      body: dict/list/str/bytes (default b"")
      chunks: optional list of (delay_seconds, str|bytes) for streaming/stalls
      delay: optional seconds to sleep before sending headers
      content_type: str
    """

    def __init__(self, responder: Callable[[int, str, str, Any], dict[str, Any] | None]) -> None:
        self.responder = responder
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _respond(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length) if length > 0 else b""
                payload: Any = None
                if raw:
                    try:
                        payload = json.loads(raw.decode("utf-8"))
                    except ValueError:
                        payload = raw.decode("utf-8", "replace")
                with outer._lock:
                    outer.requests.append({"method": self.command, "path": self.path, "payload": payload})
                    index = len(outer.requests)
                spec = outer.responder(index, self.command, self.path, payload)
                if spec is None:
                    return
                delay = float(spec.get("delay", 0.0) or 0.0)
                if delay > 0:
                    time.sleep(delay)
                status = int(spec.get("status", 200))
                chunks = spec.get("chunks")
                if chunks is None:
                    body = spec.get("body", b"")
                    if isinstance(body, (dict, list)):
                        body = json.dumps(body)
                    if isinstance(body, str):
                        body = body.encode("utf-8")
                    chunks = [(0.0, body)]
                encoded: list[tuple[float, bytes]] = [
                    (float(d), c.encode("utf-8") if isinstance(c, str) else c) for d, c in chunks
                ]
                total = sum(len(c) for _, c in encoded)
                self.send_response(status)
                self.send_header("Content-Type", str(spec.get("content_type", "application/json")))
                self.send_header("Content-Length", str(total))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    for chunk_delay, chunk in encoded:
                        if chunk_delay > 0:
                            time.sleep(chunk_delay)
                        if chunk:
                            self.wfile.write(chunk)
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

            do_GET = _respond
            do_POST = _respond

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.httpd.block_on_close = False
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "FakeLLMServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2.0)


def _ollama_generate_body(response_text: str, **extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "response": response_text,
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 4,
        "eval_count": 2,
    }
    data.update(extra)
    return data


def _provider(server: FakeLLMServer, **kwargs: Any) -> OllamaProvider:
    defaults: dict[str, Any] = {
        "base_url": server.base_url,
        "model": "fake-ollama",
        "timeout": 2.0,
        "max_retries": 2,
        "retry_backoff": 0.01,
    }
    defaults.update(kwargs)
    return OllamaProvider(**defaults)


# ---------------------------------------------------------------------------
# (a) request timeout -> structured failure
# ---------------------------------------------------------------------------


def test_request_timeout_returns_structured_failure():
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"delay": 1.0, "body": _ollama_generate_body('{"ok": true, "message": "late"}')}

    with FakeLLMServer(responder) as server:
        provider = _provider(server, timeout=0.15, max_retries=1, retry_backoff=0.01)
        started = time.monotonic()
        result = provider.generate_structured("probe", "sys", "prompt", Probe)
        elapsed = time.monotonic() - started

    assert result.ok is False
    assert result.structured is None
    assert result.retryable is True
    assert result.attempts == 2
    assert "timed out" in result.error.lower()
    assert len(server.requests) == 2
    # Generous wall-clock ceilings: these assertions catch hangs and runaway
    # retries, while allowing for a loaded CI machine (standalone runs finish
    # the timeout case in ~0.4 s and the 429 retry in ~0.3 s).
    assert elapsed < 4.0, f"timeout handling took too long: {elapsed:.2f}s"


# ---------------------------------------------------------------------------
# (b) 429 then success -> retry occurred and succeeded
# ---------------------------------------------------------------------------


def test_429_then_success_retries_and_returns_structured_output():
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        if index == 1:
            return {"status": 429, "body": {"error": "rate limited"}}
        return {"body": _ollama_generate_body('{"ok": true, "message": "retry works"}')}

    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        started = time.monotonic()
        result = provider.generate_structured("probe", "sys", "prompt", Probe)
        elapsed = time.monotonic() - started

    assert result.ok is True, result.error
    assert result.structured == {"ok": True, "message": "retry works"}
    assert result.attempts == 2
    assert result.error == ""
    assert len(server.requests) == 2
    assert elapsed < 4.0, f"retry backoff not short/bounded: {elapsed:.2f}s"


# ---------------------------------------------------------------------------
# (c) persistent 429 -> structured failure without hanging
# ---------------------------------------------------------------------------


def test_persistent_429_returns_structured_failure_with_bounded_attempts(monkeypatch):
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"status": 429, "body": {"error": "still rate limited"}}

    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        started = time.monotonic()
        result = provider.generate_structured("probe", "sys", "prompt", Probe)
        elapsed = time.monotonic() - started
        direct_requests = len(server.requests)
        monkeypatch.setattr(provider_service, "build_provider", lambda *a, **k: provider)
        endpoint_result = provider_service.test_provider(None, "ollama", "structured")  # type: ignore[arg-type]

    assert result.ok is False
    assert result.structured is None
    assert result.retryable is True
    assert result.attempts == 3
    assert "429" in result.error and "rate limited" in result.error
    assert direct_requests == 3
    # The explicit endpoint test performs its own bounded 3-attempt call with
    # the same fake provider instance.
    assert len(server.requests) == 6
    assert elapsed < 6.0, f"persistent 429 took too long: {elapsed:.2f}s"
    assert endpoint_result["ok"] is False
    assert endpoint_result["mode"] == "structured"
    assert endpoint_result["attempts"] == 3
    assert endpoint_result["retryable"] is True
    assert endpoint_result["latency_ms"] >= 0


# ---------------------------------------------------------------------------
# (d) 500 -> structured failure; 401/403 never retried
# ---------------------------------------------------------------------------


def test_500_returns_structured_failure():
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"status": 500, "body": {"error": "internal boom"}}

    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        started = time.monotonic()
        result = provider.generate_structured("probe", "sys", "prompt", Probe)
        elapsed = time.monotonic() - started

    assert result.ok is False
    assert result.structured is None
    assert result.retryable is True
    assert result.attempts == 3
    assert "500" in result.error
    assert len(server.requests) == 3
    # Three bounded HTTP attempts: allows for slow local CI networking while
    # still far below any unbounded/hanging path.
    assert elapsed < 6.0, f"500 retry path took too long: {elapsed:.2f}s"


@pytest.mark.parametrize("status", [401, 403])
def test_auth_errors_are_never_retried(status: int):
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"status": status, "body": {"error": "bad credentials"}}

    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        result = provider.generate_structured("probe", "sys", "prompt", Probe)

    assert result.ok is False
    assert result.structured is None
    assert result.attempts == 1
    assert result.retryable is False
    assert len(server.requests) == 1
    assert str(status) in result.error


# ---------------------------------------------------------------------------
# (e) malformed / truncated structured output -> honest structured failure
# ---------------------------------------------------------------------------


def test_truncated_structured_output_is_structured_failure_not_success():
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {
            "body": _ollama_generate_body(
                '{"ok": true, "message": "cut off mid str', done_reason="length"
            )
        }

    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        result = provider.generate_structured("probe", "sys", "prompt", Probe)

    assert result.ok is False
    assert result.structured is None
    assert result.retryable is True
    assert "truncated" in result.error.lower() or "malformed" in result.error.lower()
    assert result.meta.get("parse_error") is True


def test_garbage_structured_output_is_structured_failure():
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"body": _ollama_generate_body("this is not json at all")}

    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        result = provider.generate_structured("probe", "sys", "prompt", Probe)

    assert result.ok is False
    assert result.structured is None
    assert "malformed" in result.error.lower() or "non-json" in result.error.lower()
    assert result.meta.get("parse_error") is True


def test_fenced_complete_json_is_safely_extracted():
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        text = 'Here is the object:\n```json\n{"ok": true, "message": "fenced ok"}\n```\nDone.'
        return {"body": _ollama_generate_body(text)}

    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        result = provider.generate_structured("probe", "sys", "prompt", Probe)

    assert result.ok is True, result.error
    assert result.structured == {"ok": True, "message": "fenced ok"}
    assert result.meta.get("parse_error") is None


def test_malformed_json_response_body_is_structured_failure():
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"body": '{"response": "unterminated'}

    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        result = provider.generate_structured("probe", "sys", "prompt", Probe)

    assert result.ok is False
    assert result.structured is None
    assert result.retryable is False
    assert "malformed" in result.error.lower()


# ---------------------------------------------------------------------------
# (f) bounded streaming: success, HTTP error, stall and malformed stream
# ---------------------------------------------------------------------------


def test_streaming_success_yields_content_and_provider_test_reports_it(monkeypatch):
    stream_body = (
        '{"response": "Stream ", "done": false}\n'
        '{"response": "works", "done": true, "done_reason": "stop"}\n'
    )

    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"body": stream_body, "content_type": "application/x-ndjson"}

    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        chunks = list(provider.stream("probe", "sys", "prompt"))
        monkeypatch.setattr(provider_service, "build_provider", lambda *a, **k: provider)
        endpoint_result = provider_service.test_provider(None, "ollama", "stream")  # type: ignore[arg-type]

    assert chunks == ["Stream ", "works"]
    assert endpoint_result["ok"] is True, endpoint_result
    assert endpoint_result["mode"] == "stream"
    assert endpoint_result["text"] == "Stream works"
    assert endpoint_result["error"] == ""
    assert endpoint_result["latency_ms"] >= 0
    assert endpoint_result["attempts"] >= 1


def test_streaming_http_error_returns_structured_failure(monkeypatch):
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"status": 500, "body": {"error": "stream backend down"}}

    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        started = time.monotonic()
        with pytest.raises(ProviderRequestError) as err:
            list(provider.stream("probe", "sys", "prompt"))
        elapsed = time.monotonic() - started
        monkeypatch.setattr(provider_service, "build_provider", lambda *a, **k: provider)
        endpoint_result = provider_service.test_provider(None, "ollama", "stream")  # type: ignore[arg-type]

    assert "500" in str(err.value)
    assert err.value.attempts == 3
    assert len(server.requests) == 6  # 3 attempts per stream call
    assert elapsed < 6.0, f"stream retry path took too long: {elapsed:.2f}s"
    assert endpoint_result["ok"] is False
    assert endpoint_result["text"] == ""
    assert "500" in endpoint_result["error"]
    assert endpoint_result["attempts"] == 3
    assert endpoint_result["retryable"] is True


def test_stalled_stream_is_bounded_by_timeout_not_frozen():
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {
            "content_type": "application/x-ndjson",
            "chunks": [
                (0.0, '{"response": "partial ", "done": false}\n'),
                (5.0, '{"response": "late", "done": true}\n'),
            ],
        }

    with FakeLLMServer(responder) as server:
        provider = _provider(server, timeout=0.25, max_retries=0, max_stream_seconds=1.5)
        collected: list[str] = []
        started = time.monotonic()
        with pytest.raises(ProviderRequestError) as err:
            for chunk in provider.stream("probe", "sys", "prompt"):
                collected.append(chunk)
        elapsed = time.monotonic() - started

    assert collected == ["partial "]
    assert "timed out" in str(err.value).lower()
    assert elapsed < 1.5, f"stalled stream not bounded: {elapsed:.2f}s"


def test_malformed_stream_without_content_raises_structured_error():
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"body": "not-json-line\n<<<garbage>>>\n", "content_type": "application/x-ndjson"}

    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        with pytest.raises(ProviderRequestError) as err:
            list(provider.stream("probe", "sys", "prompt"))

    assert "malformed" in str(err.value).lower()
    assert err.value.attempts == 1


# ---------------------------------------------------------------------------
# API endpoint shape against a fake provider (offline)
# ---------------------------------------------------------------------------


def test_provider_test_endpoint_reports_structured_failure_without_fake_success(monkeypatch):
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"status": 503, "body": {"error": "unavailable"}}

    from app.database import init_db
    from app.main import app
    from app.api import studio_routes

    init_db()
    with FakeLLMServer(responder) as server:
        provider = _provider(server)
        monkeypatch.setattr(provider_service, "build_provider", lambda *a, **k: provider)
        studio_routes._TEST_HITS.clear()
        try:
            with TestClient(app) as client:
                response = client.post("/api/ai/providers/ollama/test", json={"mode": "structured"})
        finally:
            studio_routes._TEST_HITS.clear()

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "ollama"
    assert body["mode"] == "structured"
    assert body["ok"] is False
    assert body["structured"] is None
    assert body["attempts"] == 3
    assert body["retryable"] is True
    assert "503" in body["error"]


# ---------------------------------------------------------------------------
# Gateway reliability (llm_gateway direct path, offline fake server)
# ---------------------------------------------------------------------------


class _FakeSettings:
    def __init__(self, base_url: str) -> None:
        self.llm_provider = "ollama"
        self.llm_base_url = base_url
        self.llm_model = "fake-model"
        self.llm_api_key = ""
        self.model_version = "1.0.0"
        self.prompt_version = "v2"


def test_gateway_ollama_retries_429_then_parses_structured(monkeypatch):
    from app.database import init_db

    init_db()

    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        if index == 1:
            return {"status": 429, "body": {"error": "busy"}}
        return {"body": _ollama_generate_body('{"ok": true, "message": "gateway ok"}')}

    with FakeLLMServer(responder) as server:
        settings = _FakeSettings(server.base_url)
        monkeypatch.setattr(llm_gateway, "get_settings", lambda: settings)
        monkeypatch.setattr(llm_gateway, "_REQUEST_RETRY_BACKOFF_SECONDS", 0.01)
        result = llm_gateway.call_llm("sys", "user prompt", Probe)

    assert result is not None
    assert result.ok is True and result.message == "gateway ok"
    assert llm_gateway.get_last_call_meta()["attempts"] == 2
    assert len(server.requests) == 2


def test_gateway_ollama_never_retries_auth_errors(monkeypatch):
    from app.database import init_db

    init_db()

    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"status": 401, "body": {"error": "unauthorized"}}

    with FakeLLMServer(responder) as server:
        settings = _FakeSettings(server.base_url)
        monkeypatch.setattr(llm_gateway, "get_settings", lambda: settings)
        monkeypatch.setattr(llm_gateway, "_REQUEST_RETRY_BACKOFF_SECONDS", 0.01)
        started = time.monotonic()
        result = llm_gateway.call_llm("sys", "user prompt", Probe)
        elapsed = time.monotonic() - started

    assert result is None
    assert llm_gateway.get_last_call_meta()["attempts"] == 1
    assert len(server.requests) == 1
    assert elapsed < 1.0


def test_gateway_ollama_malformed_structured_output_returns_none(monkeypatch):
    from app.database import init_db

    init_db()
    calls = {"n": 0}

    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        calls["n"] = index
        return {"body": _ollama_generate_body('{"ok": true, "message": "trunc')}

    with FakeLLMServer(responder) as server:
        settings = _FakeSettings(server.base_url)
        monkeypatch.setattr(llm_gateway, "get_settings", lambda: settings)
        result = llm_gateway.call_llm("sys", "user prompt", Probe)

    assert result is None
    assert calls["n"] == 2  # JSON-schema attempt then JSON-mode fallback, both invalid
    meta = llm_gateway.get_last_call_meta()
    assert meta["structured_output"] == "not_called"
    assert meta["fallback_used"] is True
    assert meta["fallback_reason"] == "invalid_output"
    assert meta["latency_ms"] >= 0.0


def test_gateway_fallback_metadata_for_disabled_unavailable_and_server_error(monkeypatch):
    from app.database import init_db

    init_db()

    class _Disabled:
        llm_provider = "none"
        llm_base_url = ""
        llm_model = "none"
        llm_api_key = ""
        model_version = "1.0.0"
        prompt_version = "v2"

    monkeypatch.setattr(llm_gateway, "get_settings", lambda: _Disabled())
    assert llm_gateway.call_llm("sys", "user", Probe) is None
    meta = llm_gateway.get_last_call_meta()
    assert meta["fallback_used"] is True and meta["fallback_reason"] == "provider_disabled"
    assert meta["routed"] is False and meta["attempts"] == 0
    assert meta["latency_ms"] >= 0.0

    class _MissingBase:
        llm_provider = "ollama"
        llm_base_url = ""
        llm_model = "qwen3.5:4b"
        llm_api_key = ""
        model_version = "1.0.0"
        prompt_version = "v2"

    monkeypatch.setattr(llm_gateway, "get_settings", lambda: _MissingBase())
    assert llm_gateway.call_llm("sys", "user", Probe) is None
    meta = llm_gateway.get_last_call_meta()
    assert meta["fallback_used"] is True and meta["fallback_reason"] == "missing_base_url"

    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"status": 503, "body": {"error": "overloaded"}}

    with FakeLLMServer(responder) as server:
        settings = _FakeSettings(server.base_url)
        monkeypatch.setattr(llm_gateway, "get_settings", lambda: settings)
        monkeypatch.setattr(llm_gateway, "_REQUEST_RETRY_BACKOFF_SECONDS", 0.01)
        assert llm_gateway.call_llm("sys", "user prompt", Probe) is None
    meta = llm_gateway.get_last_call_meta()
    assert meta["fallback_used"] is True and meta["fallback_reason"] == "server_error"
    assert meta["structured_output"] == "not_called"
    assert meta["attempts"] >= 2
    assert meta["latency_ms"] >= 0.0


def test_gateway_fallback_metadata_for_timeout(monkeypatch):
    from app.database import init_db

    init_db()

    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"delay": 0.6, "body": _ollama_generate_body('{"ok": true, "message": "late"}')}

    with FakeLLMServer(responder) as server:
        settings = _FakeSettings(server.base_url)
        settings.timeout = 0.15
        monkeypatch.setattr(llm_gateway, "get_settings", lambda: settings)
        monkeypatch.setattr(llm_gateway, "_OLLAMA_REQUEST_TIMEOUT", 0.15)
        monkeypatch.setattr(llm_gateway, "_REQUEST_RETRY_BACKOFF_SECONDS", 0.01)
        assert llm_gateway.call_llm("sys", "user prompt", Probe) is None
    meta = llm_gateway.get_last_call_meta()
    assert meta["fallback_used"] is True and meta["fallback_reason"] == "timeout"
    assert meta["latency_ms"] >= 0.0


def test_unavailable_host_returns_controlled_failure_and_fallback_metadata(monkeypatch):
    import socket

    from app.database import init_db

    init_db()
    # Reserve and immediately close a local port so connections are refused.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    settings = _FakeSettings(f"http://127.0.0.1:{port}")
    monkeypatch.setattr(llm_gateway, "get_settings", lambda: settings)
    monkeypatch.setattr(llm_gateway, "_REQUEST_RETRY_BACKOFF_SECONDS", 0.01)
    monkeypatch.setattr(llm_gateway, "_REQUEST_MAX_RETRIES", 0)
    assert llm_gateway.call_llm("sys", "user prompt", Probe) is None
    meta = llm_gateway.get_last_call_meta()
    assert meta["structured_output"] == "not_called"
    assert meta["fallback_used"] is True
    assert meta["fallback_reason"] in {"network_error", "timeout"}, meta
    assert meta["attempts"] >= 1

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port2 = sock.getsockname()[1]
    provider = OllamaProvider(base_url=f"http://127.0.0.1:{port2}", model="fake", timeout=0.2, max_retries=0, retry_backoff=0.01)
    result = provider.generate_structured("probe", "sys", "prompt", Probe)
    assert result.ok is False and result.structured is None
    assert result.error and result.attempts >= 1


def test_empty_provider_content_is_structured_failure():
    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"body": _ollama_generate_body("")}

    with FakeLLMServer(responder) as server:
        provider = _provider(server, max_retries=0)
        result = provider.generate_structured("probe", "sys", "prompt", Probe)
        assert result.ok is False and result.structured is None
        assert result.text == ""


def test_invalid_utf8_response_body_is_structured_failure(monkeypatch):
    from app.database import init_db

    init_db()
    invalid_body = b'{"response": "\xff\xfe broken", "done": true}'

    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"body": invalid_body}

    with FakeLLMServer(responder) as server:
        provider = _provider(server, max_retries=0)
        result = provider.generate_structured("probe", "sys", "prompt", Probe)
        assert result.ok is False and result.structured is None
        assert result.error
        settings = _FakeSettings(server.base_url)
        monkeypatch.setattr(llm_gateway, "get_settings", lambda: settings)
        monkeypatch.setattr(llm_gateway, "_REQUEST_RETRY_BACKOFF_SECONDS", 0.01)
        assert llm_gateway.call_llm("sys", "user prompt", Probe) is None
    meta = llm_gateway.get_last_call_meta()
    assert meta["fallback_used"] is True
    assert meta["fallback_reason"] in {"malformed_response", "provider_error"}, meta


def test_oversized_llm_output_is_rejected_and_marks_deterministic_fallback(monkeypatch):
    from app.database import init_db

    init_db()
    oversized_quote = "A" * 701
    oversized_payload = {
        "requirements": [
            {
                "statement": "Export a PDF report",
                "type": "feature",
                "quote": oversized_quote,
                "confidence": 0.9,
            }
        ]
    }

    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"body": _ollama_generate_body(json.dumps(oversized_payload))}

    with FakeLLMServer(responder) as server:
        settings = _FakeSettings(server.base_url)
        monkeypatch.setattr(llm_gateway, "get_settings", lambda: settings)
        proposals = llm_gateway.extract("Export a PDF report.")
    assert proposals is None
    meta = llm_gateway.get_last_call_meta()
    assert meta["structured_output"] == "json_schema"
    assert meta["accepted"] == 0 and meta["rejected"] >= 1
    assert meta["fallback_used"] is True and meta["fallback_reason"] == "invalid_proposals"

    many_payload = {
        "requirements": [
            {"statement": f"Feature {i}", "type": "feature", "quote": "x" * 3, "confidence": 0.8}
            for i in range(26)
        ]
    }

    def responder_many(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"body": _ollama_generate_body(json.dumps(many_payload))}

    with FakeLLMServer(responder_many) as server:
        settings = _FakeSettings(server.base_url)
        monkeypatch.setattr(llm_gateway, "get_settings", lambda: settings)
        proposals = llm_gateway.extract("xxx")
    assert proposals is None
    meta = llm_gateway.get_last_call_meta()
    assert meta["fallback_used"] is True and meta["fallback_reason"] == "oversized_output"
    assert meta["accepted"] == 0 and meta["rejected"] == 26


def test_extractor_marks_fallback_when_all_llm_proposals_fail_grounding(monkeypatch):
    """A syntactically valid JSON proposal with an invented quote is rejected."""
    from app.database import init_db
    from app.services import extractor

    init_db()
    fabricated_payload = {
        "requirements": [
            {
                "statement": "Fabricated capability",
                "type": "feature",
                "quote": "This sentence is not in the client text.",
                "confidence": 0.9,
            }
        ]
    }

    def responder(index: int, method: str, path: str, payload: Any) -> dict[str, Any]:
        return {"body": _ollama_generate_body(json.dumps(fabricated_payload))}

    with FakeLLMServer(responder) as server:
        settings = _FakeSettings(server.base_url)
        monkeypatch.setattr(llm_gateway, "get_settings", lambda: settings)
        proposals = extractor.extract_with_llm(
            "We need a library website.",
            [{"text": "We need a library website.", "start": 0, "end": 27}],
        )
    assert proposals is None
    meta = llm_gateway.get_last_call_meta()
    assert meta["accepted"] == 1  # passed item schema, then failed quote grounding
    assert meta["fallback_used"] is True and meta["fallback_reason"] == "ungrounded_or_filtered"


# ---------------------------------------------------------------------------
# Live local Ollama smoke test (skipped unless explicitly enabled)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("BRIEFREADY_TEST_OLLAMA") != "1",
    reason="Set BRIEFREADY_TEST_OLLAMA=1 to run the live local Ollama provider test",
)
def test_live_ollama_structured_and_stream_endpoint(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("LLM_MODEL", "qwen3.5:4b")
    monkeypatch.setenv("LLM_API_KEY", "")
    for key in ("OPENAI_API_KEY", "XAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(key, "")

    from app.api import studio_routes
    from app.config import get_settings
    from app.database import init_db
    from app.main import app

    get_settings.cache_clear()
    init_db()
    try:
        with TestClient(app) as client:
            studio_routes._TEST_HITS.clear()
            structured_resp = client.post("/api/ai/providers/ollama/test", json={"mode": "structured"})
            print(f"LIVE_OLLAMA_STRUCTURED status={structured_resp.status_code} body={structured_resp.text}")
            assert structured_resp.status_code == 200, structured_resp.text
            structured = structured_resp.json()
            assert structured.get("provider") == "ollama"
            assert structured.get("model") == "qwen3.5:4b"
            assert structured.get("mode") == "structured"
            assert structured.get("ok") is True, structured
            parsed = structured.get("structured")
            assert isinstance(parsed, dict), structured
            assert {"ok", "message"} <= set(parsed.keys()), parsed
            assert parsed["ok"] is True, parsed
            assert isinstance(parsed["message"], str) and parsed["message"].strip(), parsed
            assert float(structured.get("latency_ms") or 0) > 0
            assert int(structured.get("attempts") or 0) >= 1

            studio_routes._TEST_HITS.clear()
            stream_resp = client.post("/api/ai/providers/ollama/test", json={"mode": "stream"})
            print(f"LIVE_OLLAMA_STREAM status={stream_resp.status_code} body={stream_resp.text}")
            assert stream_resp.status_code == 200, stream_resp.text
            streamed = stream_resp.json()
            assert streamed.get("provider") == "ollama"
            assert streamed.get("model") == "qwen3.5:4b"
            assert streamed.get("mode") == "stream"
            assert streamed.get("ok") is True, streamed
            assert isinstance(streamed.get("text"), str) and streamed["text"].strip(), streamed
            assert float(streamed.get("latency_ms") or 0) > 0
            assert int(streamed.get("attempts") or 0) >= 1
    finally:
        studio_routes._TEST_HITS.clear()
        get_settings.cache_clear()


@pytest.mark.skipif(
    os.environ.get("BRIEFREADY_TEST_OLLAMA") != "1",
    reason="Set BRIEFREADY_TEST_OLLAMA=1 to run the live local Ollama full-path test",
)
def test_live_ollama_full_analysis_workflow(monkeypatch):
    """Complete live-provider path through the real HTTP API with local Ollama.

    Request -> live structured extraction -> deterministic grounding/status/
    questions -> answer persistence -> draft brief recomposition -> manual edit
    -> Markdown/TXT export. Records engine/model/structured-output/fallback
    metadata, latency, IDs and export hashes; never logs prompt text or secrets.
    """
    import hashlib
    from pathlib import Path

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("LLM_MODEL", "qwen3.5:4b")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("NLI_ENABLED", "false")
    for key in ("OPENAI_API_KEY", "XAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(key, "")

    from app.config import get_settings
    from app.database import init_db
    from app.main import app

    get_settings.cache_clear()
    init_db()
    text = (
        "PeakPulse is a clinic booking website ☕ with a public contact page. "
        "Patients book appointments online and receive an SMS reminder 24 hours before the visit. "
        "Staff update the doctor timetable. The budget is Rs 40,000 and launch is within 6 weeks. "
        "We do not want online payments."
    )
    started = time.monotonic()
    evidence: dict[str, Any] = {
        "provider": "ollama",
        "model": "qwen3.5:4b",
        "mode": "live_provider_full_path",
        "started_unix": time.time(),
    }
    try:
        with TestClient(app) as client:
            created = client.post(
                "/api/requests",
                json={"title": "Live provider PeakPulse probe", "client_name": "Asha", "text": text},
            )
            assert created.status_code == 201, created.text
            request_id = created.json()["id"]
            assert created.json()["original_text"] == text

            analyze_started = time.monotonic()
            analysed_resp = client.post(f"/api/requests/{request_id}/analyze")
            analyze_ms = round((time.monotonic() - analyze_started) * 1000, 1)
            assert analysed_resp.status_code == 200, analysed_resp.text
            analysis = analysed_resp.json()
            analysis_id = analysis["id"]
            assert client.get(f"/api/requests/{request_id}").json()["original_text"] == text

            assert "ollama/qwen3.5:4b" in analysis["engine"], analysis["engine"]
            meta = analysis["analysis_metadata"]
            llm = meta["llm"]
            assert meta["llm_provider"] == "ollama" and meta["llm_model"] == "qwen3.5:4b"
            assert llm["provider"] == "ollama"
            assert llm["structured_output"] in {"json_schema", "json_mode", "router_json"}, llm
            assert llm["fallback_used"] is False, llm
            assert float(llm["latency_ms"]) > 0, llm
            assert int(llm["attempts"]) >= 1
            assert int(llm["accepted"]) >= 0 and int(llm["accepted"]) <= 15
            assert meta["nli"]["enabled"] is False

            requirements = analysis["requirements"]
            assert requirements, "deterministic + LLM analysis returned no requirements"
            checked_quotes = 0
            for req in requirements:
                if req.get("status") == "missing" or not req.get("quote"):
                    continue
                quote = req["quote"]
                start, end = req.get("start_char"), req.get("end_char")
                assert isinstance(start, int) and isinstance(end, int)
                assert text[start:end] == quote, (req.get("statement"), start, end)
                checked_quotes += 1
            assert checked_quotes > 0

            questions = analysis.get("questions") or []
            assert questions, "expected clarification questions for the clinic brief"
            target = next((q for q in questions if q.get("status") != "retired"), questions[0])
            before_brief = client.get(f"/api/requests/{request_id}/brief").json()
            answered = client.patch(
                f"/api/requests/{request_id}/questions/{target['id']}",
                json={"answer": "Yes"},
            )
            assert answered.status_code == 200, answered.text
            assert answered.json()["answer"] == "Yes"
            assert answered.json()["answer_history"], "answer history not persisted"
            after_brief = client.get(f"/api/requests/{request_id}/brief").json()
            assert after_brief["version"] == before_brief["version"] + 1
            assert after_brief["parent_version"] == before_brief["version"]
            assert after_brief["source"] == "question_answers"
            assert after_brief["approved"] is False

            # Manual edit of the recomposed draft, then export both formats.
            edited_content = dict(after_brief["content"])
            edited_content["approval_note"] = (edited_content.get("approval_note") or "") + "\nLive provider E2E manual edit."
            saved = client.patch(
                f"/api/requests/{request_id}/brief",
                json={"content": edited_content, "base_version": after_brief["version"]},
            )
            assert saved.status_code == 200, saved.text
            final_brief = saved.json()
            assert final_brief["version"] == after_brief["version"] + 1
            assert "Live provider E2E manual edit." in client.get(f"/api/requests/{request_id}/brief").json()["content"]["approval_note"]
            md = client.get(f"/api/requests/{request_id}/export?format=md")
            txt = client.get(f"/api/requests/{request_id}/export?format=txt")
            assert md.status_code == 200 and "Live provider E2E manual edit." in md.text
            assert txt.status_code == 200 and "Live provider E2E manual edit." in txt.text
            assert client.get(f"/api/requests/{request_id}").json()["original_text"] == text

            evidence.update(
                {
                    "request_id": request_id,
                    "analysis_id": analysis_id,
                    "engine": analysis["engine"],
                    "analysis_latency_ms": analyze_ms,
                    "llm_metadata": llm,
                    "nli_enabled": bool(meta["nli"].get("enabled")),
                    "requirements": len(requirements),
                    "quotes_verified_exact": checked_quotes,
                    "questions": len(questions),
                    "answered_question_id": target["id"],
                    "brief_versions": {
                        "before": before_brief["version"],
                        "after_answer": after_brief["version"],
                        "after_edit": final_brief["version"],
                    },
                    "export_markdown_sha256": hashlib.sha256(md.content).hexdigest(),
                    "export_text_sha256": hashlib.sha256(txt.content).hexdigest(),
                    "total_latency_ms": round((time.monotonic() - started) * 1000, 1),
                    "status": "PASS",
                }
            )
            print("LIVE_OLLAMA_FULL_PATH " + json.dumps(evidence, ensure_ascii=False))
    except Exception as exc:
        evidence.update(
            {
                "status": "FAIL",
                "error_type": type(exc).__name__,
                "total_latency_ms": round((time.monotonic() - started) * 1000, 1),
            }
        )
        raise
    finally:
        evidence_path = os.environ.get("BRIEFREADY_LIVE_EVIDENCE_PATH")
        if evidence_path:
            target = Path(evidence_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        get_settings.cache_clear()
