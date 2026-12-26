"""Offline multi-provider orchestrator failure-matrix tests.

All provider responses are mocked with httpx.MockTransport; no external
network calls, credentials, or paid usage are involved.
"""

from __future__ import annotations

import json
import threading
from collections import Counter
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from app.services import provider_adapters, provider_orchestrator, provider_service


class _Probe(BaseModel):
    ok: bool
    message: str


@pytest.fixture
def db():
    from app.database import Base, SessionLocal, engine

    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _json_response(body: Any, status: int = 200, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, json=body, headers=headers or {})


def _ok_openai(message: str = "OK") -> dict[str, Any]:
    return {
        "choices": [{"message": {"content": json.dumps({"ok": True, "message": message})}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 5},
    }


def _ok_gemini(message: str = "OK") -> dict[str, Any]:
    return {"candidates": [{"content": {"parts": [{"text": json.dumps({"ok": True, "message": message})}]}}]}


def _install(
    monkeypatch: pytest.MonkeyPatch,
    db: Any,
    handlers: dict[str, Any],
    *,
    priority: list[str] | None = None,
) -> Counter:
    calls: Counter = Counter()

    def _is_configured(_db: Any, provider: str) -> bool:
        return provider in ("ollama", *handlers)

    def _build(_db: Any, provider: str, model: str | None = None, base_url: str | None = None, timeout: float = 60.0):
        def handler(request: httpx.Request) -> httpx.Response:
            calls[provider] += 1
            fn = handlers.get(provider)
            if fn is None:
                return _json_response({"error": {"message": "unconfigured"}}, 503)
            return fn(request)

        transport = httpx.MockTransport(handler)
        common = dict(transport=transport, max_retries=1, retry_backoff=0.001, timeout=2.0)
        if provider == "gemini":
            return provider_adapters.GeminiProvider(api_key="test", base_url="https://generativelanguage.googleapis.com/v1beta", model="gemini-test", **common)
        if provider == "openai":
            return provider_adapters.OpenAIProvider(api_key="test", base_url="https://api.openai.com/v1", model="openai-test", **common)
        if provider == "groq":
            return provider_adapters.GroqProvider(api_key="test", base_url="https://api.groq.com/openai/v1", model="groq-test", **common)
        return provider_adapters.OllamaProvider(model="ollama-test", **common)

    monkeypatch.setattr(provider_service, "is_configured", _is_configured)
    monkeypatch.setattr(provider_service, "build_provider", _build)
    provider_service.update_ai_settings(db, {"routing_mode": "automatic", "priority": priority or ["gemini", "openai", "groq"]})
    provider_orchestrator.save_state(db, provider_orchestrator._default_state())
    if priority:
        provider_orchestrator.set_priority(db, priority)
    return calls


def _run(db: Any, **kwargs: Any) -> Any:
    return provider_orchestrator.orchestrate(
        db, "test_task", "system", "Return JSON", schema=_Probe, max_tokens=100, **kwargs
    )


def test_gemini_success(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {"gemini": lambda r: _json_response(_ok_gemini())})
    res = _run(db)
    assert res.ok and res.provider == "gemini"
    assert calls == Counter({"gemini": 1})
    assert provider_orchestrator.get_state(db)["active_provider"] == "gemini"


def test_gemini_429_temporary_retry_succeeds(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    seq = iter([_json_response({"error": "throttled"}, 429, {"Retry-After": "0"}), _json_response(_ok_gemini())])
    calls = _install(monkeypatch, db, {"gemini": lambda r: next(seq)})
    res = _run(db)
    assert res.ok and res.provider == "gemini"
    assert calls["gemini"] >= 2


def test_gemini_429_temporary_switches_to_openai(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {
        "gemini": lambda r: _json_response({"error": "throttled"}, 429, {"Retry-After": "0"}),
        "openai": lambda r: _json_response(_ok_openai()),
    })
    res = _run(db)
    assert res.ok and res.provider == "openai"
    assert res.meta["priority_index"] == 1
    assert calls["gemini"] == 2 and calls["openai"] == 1
    assert provider_orchestrator.get_state(db)["providers"]["gemini"]["last_error_category"] == "rate_limit_temporary"


def test_gemini_quota_exhaustion_switches_immediately(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {
        "gemini": lambda r: _json_response({"error": {"message": "insufficient_quota / no credits"}}, 429),
        "openai": lambda r: _json_response(_ok_openai()),
    })
    res = _run(db)
    assert res.ok and res.provider == "openai"
    assert calls["gemini"] == 1, "quota exhaustion must not be retried"
    assert provider_orchestrator.get_state(db)["providers"]["gemini"]["last_error_category"] == "quota_exhausted"


def test_gemini_timeout_switches_to_openai(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    def _timeout(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    calls = _install(monkeypatch, db, {
        "gemini": _timeout,
        "openai": lambda r: _json_response(_ok_openai()),
    })
    res = _run(db)
    assert res.ok and res.provider == "openai"
    assert calls["gemini"] >= 1


def test_gemini_500_switches_to_openai(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {
        "gemini": lambda r: _json_response({"error": "server error"}, 500),
        "openai": lambda r: _json_response(_ok_openai()),
    })
    res = _run(db)
    assert res.ok and res.provider == "openai"


def test_gemini_and_openai_unavailable_groq_succeeds(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {
        "gemini": lambda r: _json_response({"error": "down"}, 503),
        "openai": lambda r: _json_response({"error": "down"}, 503),
        "groq": lambda r: _json_response(_ok_openai("from groq")),
    })
    res = _run(db)
    assert res.ok and res.provider == "groq"
    assert res.meta["priority_index"] == 2


def test_all_providers_unavailable_use_deterministic_fallback(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, db, {
        "gemini": lambda r: _json_response({"error": "down"}, 503),
        "openai": lambda r: _json_response({"error": "down"}, 503),
        "groq": lambda r: _json_response({"error": "down"}, 503),
    })
    res = _run(db)
    assert not res.ok and res.provider == "deterministic"
    assert res.meta["fallback_used"] is True
    state = provider_orchestrator.get_state(db)
    assert state["current_provider_selection"] == "deterministic"
    assert state["deterministic_fallback_status"] == "active"


def test_invalid_api_key_disables_provider_and_alerts(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {
        "gemini": lambda r: _json_response({"error": "Invalid API key"}, 401),
        "openai": lambda r: _json_response(_ok_openai()),
    })
    res = _run(db)
    assert res.ok and res.provider == "openai"
    assert calls["gemini"] == 1
    state = provider_orchestrator.get_state(db)
    assert state["providers"]["gemini"]["enabled"] is False
    assert "Administrator action required" in state["providers"]["gemini"]["admin_alert"]


def test_invalid_model_disables_provider_and_alerts(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, db, {
        "gemini": lambda r: _json_response({"error": "model_not_found"}, 404),
        "openai": lambda r: _json_response(_ok_openai()),
    })
    res = _run(db)
    assert res.ok and res.provider == "openai"
    state = provider_orchestrator.get_state(db)
    assert state["providers"]["gemini"]["last_error_category"] == "invalid_model"
    assert state["providers"]["gemini"]["enabled"] is False


def test_malformed_json_retry_once_then_switch(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {
        "gemini": lambda r: httpx.Response(200, text="{not json"),
        "openai": lambda r: _json_response(_ok_openai()),
    })
    res = _run(db)
    assert res.ok and res.provider == "openai"
    assert calls["gemini"] >= 2


def test_schema_invalid_json_retry_once_then_switch(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {
        "gemini": lambda r: _json_response({"unexpected": 1}),
        "openai": lambda r: _json_response(_ok_openai()),
    })
    res = _run(db)
    assert res.ok and res.provider == "openai"
    assert calls["gemini"] >= 2


def test_evidence_validation_failure_rejects_without_backup(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {
        "gemini": lambda r: _json_response(_ok_gemini()),
        "openai": lambda r: _json_response(_ok_openai()),
    })
    res = _run(db, evidence_validator=lambda _structured: False)
    assert not res.ok
    assert res.meta["error_category"] == "evidence_invalid"
    assert calls["openai"] == 0, "backup output must not be blindly accepted"
    assert provider_orchestrator.get_state(db)["deterministic_fallback_status"] == "active_evidence_rejected"


def test_cooldown_skips_provider(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {
        "gemini": lambda r: _json_response({"error": {"message": "quota exceeded"}}, 429),
        "openai": lambda r: _json_response(_ok_openai()),
    })
    _run(db)
    assert calls["gemini"] == 1
    calls2 = _run(db)
    assert calls2.ok and calls2.provider == "openai"
    assert calls["gemini"] == 1, "provider in cooldown must be skipped"


def test_user_cancellation_stops_without_switching(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {
        "gemini": lambda r: _json_response({"error": "down"}, 503),
        "openai": lambda r: _json_response(_ok_openai()),
    })
    res = _run(db, cancel_check=lambda: True)
    assert not res.ok and res.meta.get("cancelled") is True
    assert sum(calls.values()) == 0


def test_concurrent_orchestration_has_no_duplicate_state_writes(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install(monkeypatch, db, {"gemini": lambda r: _json_response(_ok_gemini())})
    from app.database import SessionLocal

    results = []

    def _worker() -> None:
        session = SessionLocal()
        try:
            results.append(_run(session))
        finally:
            session.close()

    threads = [threading.Thread(target=_worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert calls["gemini"] == 4
    assert all(r.ok and r.provider == "gemini" for r in results)
    state = provider_orchestrator.get_state(db)
    assert state["active_provider"] == "gemini"
    assert len(state["failover_history"]) <= provider_orchestrator.MAX_HISTORY
