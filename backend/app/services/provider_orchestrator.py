"""Central multi-provider orchestrator with automatic failover.

Priority order (configurable, stored persistently in AppSetting):
    Gemini -> OpenAI -> Groq -> deterministic fallback

Error policy (never switch on every error):
    429 temporary rate limit        bounded retry (honour Retry-After), then switch
    429 quota / billing exhausted   switch immediately + cooldown
    500 / 502 / 503                 bounded retry, then switch
    timeout / network               bounded retry, then switch
    401 / 403 invalid key           disable provider + administrator alert, switch
    404 invalid model               configuration error + administrator alert, switch
    malformed / schema-invalid      retry once, then switch
    user cancellation               stop immediately; never switch
    evidence validation failure     reject unsupported output; do NOT accept backup output

Health and failover state live in the database so multiple workers share them.
No API key, secret, or raw provider error header is ever written to state.
"""

from __future__ import annotations

import random
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from pydantic import BaseModel

from app.config import get_settings
from app.services import provider_service

PRIORITY: tuple[str, ...] = ("gemini", "openai", "groq")
DETERMINISTIC = "deterministic"
STATE_KEY = "orchestrator_state"
MAX_HISTORY = 60

ERROR_RATE_LIMIT = "rate_limit_temporary"
ERROR_QUOTA = "quota_exhausted"
ERROR_AUTH = "auth_error"
ERROR_MODEL = "invalid_model"
ERROR_SERVER = "server_error"
ERROR_TIMEOUT = "timeout"
ERROR_NETWORK = "network_error"
ERROR_MALFORMED = "malformed_output"
ERROR_SCHEMA = "schema_invalid"
ERROR_EVIDENCE = "evidence_invalid"
ERROR_CANCELLED = "user_cancelled"
ERROR_UNKNOWN = "provider_error"

COOLDOWN_SECONDS: dict[str, int] = {
    ERROR_QUOTA: 300,
    ERROR_RATE_LIMIT: 45,
    ERROR_SERVER: 20,
    ERROR_TIMEOUT: 15,
    ERROR_NETWORK: 15,
    ERROR_MALFORMED: 10,
    ERROR_SCHEMA: 10,
    ERROR_MODEL: 3600,
    ERROR_AUTH: 3600,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _default_state() -> dict[str, Any]:
    return {
        "priority": list(PRIORITY),
        "providers": {
            name: {
                "availability": "unknown",
                "enabled": True,
                "request_count": 0,
                "successes": 0,
                "failures": 0,
                "latency_ms_last": 0.0,
                "latency_ms_avg": 0.0,
                "last_error_category": "",
                "last_error": "",
                "cooldown_until": "",
                "fallback_count": 0,
                "admin_alert": "",
            }
            for name in PRIORITY
        },
        "active_provider": "",
        "current_provider_selection": "",
        "deterministic_fallback_status": "standby",
        "failover_history": [],
        "updated_at": "",
    }


def get_state(db: Any) -> dict[str, Any]:
    raw = provider_service._get_setting(db, STATE_KEY)
    state = _default_state()
    for key, value in raw.items():
        if key == "providers" and isinstance(value, dict):
            for name, metrics in value.items():
                if name in state["providers"] and isinstance(metrics, dict):
                    state["providers"][name].update(metrics)
        else:
            state[key] = value
    if not isinstance(state.get("priority"), list) or not state["priority"]:
        state["priority"] = list(PRIORITY)
    state["priority"] = [p for p in state["priority"] if p in PRIORITY] + [
        p for p in PRIORITY if p not in state.get("priority", [])
    ]
    return state


def save_state(db: Any, state: dict[str, Any]) -> None:
    state["updated_at"] = _now().isoformat()
    provider_service._set_setting(db, STATE_KEY, state)


def set_priority(db: Any, priority: list[str]) -> dict[str, Any]:
    state = get_state(db)
    cleaned = [p for p in priority if p in PRIORITY]
    if cleaned:
        state["priority"] = cleaned + [p for p in PRIORITY if p not in cleaned]
        save_state(db, state)
    return state


def classify_error(result: Any = None, *, cancelled: bool = False, evidence_invalid: bool = False) -> str:
    """Normalise a provider failure to a stable, actionable category."""
    if cancelled:
        return ERROR_CANCELLED
    if evidence_invalid:
        return ERROR_EVIDENCE
    meta = getattr(result, "meta", None) or {}
    status = meta.get("status_code")
    if status is None and isinstance(getattr(result, "error", ""), str):
        import re

        m = re.search(r"\bHTTP\s+(\d{3})\b", result.error)
        if m:
            status = int(m.group(1))
    error_text = str(getattr(result, "error", "") or "").lower()
    if status == 401 or status == 403 or "invalid api key" in error_text or "incorrect api key" in error_text or "unauthorized" in error_text:
        return ERROR_AUTH
    if status == 404 or "model_not_found" in error_text or "model does not exist" in error_text or "no longer available" in error_text:
        return ERROR_MODEL
    if status == 429 or "429" in error_text:
        if any(s in error_text for s in ("quota", "insufficient_quota", "no credits", "billing", "exhausted")):
            return ERROR_QUOTA
        return ERROR_RATE_LIMIT
    if isinstance(status, int) and 500 <= status <= 599:
        return ERROR_SERVER
    if "timeout" in error_text or "timed out" in error_text:
        return ERROR_TIMEOUT
    if "connecterror" in error_text or "networkerror" in error_text or "transport" in error_text:
        return ERROR_NETWORK
    if "malformed" in error_text or "jsondecode" in error_text or "truncated" in error_text:
        return ERROR_MALFORMED
    if "validationerror" in error_text or "schema" in error_text or "empty structured output" in error_text:
        return ERROR_SCHEMA
    return ERROR_UNKNOWN


def _should_retry_same(category: str, attempt: int) -> bool:
    """One bounded retry inside the orchestrator for malformed/schema failures."""
    return category in {ERROR_MALFORMED, ERROR_SCHEMA} and attempt == 0


def _update_metrics(state: dict[str, Any], name: str, *, ok: bool, latency_ms: float, category: str, error: str) -> None:
    rec = state["providers"].setdefault(name, _default_state()["providers"][name])
    rec["request_count"] = int(rec.get("request_count", 0)) + 1
    rec["successes"] = int(rec.get("successes", 0)) + int(ok)
    rec["failures"] = int(rec.get("failures", 0)) + int(not ok)
    rec["latency_ms_last"] = round(latency_ms, 2)
    total = max(1, int(rec["request_count"]))
    rec["latency_ms_avg"] = round(
        (float(rec.get("latency_ms_avg", 0.0)) * (total - 1) + latency_ms) / total, 2
    )
    rec["last_error_category"] = "" if ok else category
    rec["last_error"] = "" if ok else error[:220]
    rec["availability"] = "healthy" if ok else ("disabled" if category in {ERROR_AUTH, ERROR_MODEL} else "degraded")
    if not ok and category in {ERROR_AUTH, ERROR_MODEL}:
        rec["enabled"] = False
        rec["admin_alert"] = f"Administrator action required: {category} on {name}"
        rec["cooldown_until"] = (_now() + timedelta(seconds=COOLDOWN_SECONDS[category])).isoformat()
    elif not ok and category in COOLDOWN_SECONDS:
        rec["cooldown_until"] = (_now() + timedelta(seconds=COOLDOWN_SECONDS[category])).isoformat()
    elif ok:
        rec["cooldown_until"] = ""
        rec["admin_alert"] = ""


def _in_cooldown(rec: dict[str, Any]) -> bool:
    until = rec.get("cooldown_until") or ""
    if not until:
        return False
    try:
        return _now() < datetime.fromisoformat(until)
    except ValueError:
        return False


def orchestrate(
    db: Any,
    task: str,
    system: str,
    prompt: str,
    schema: type[BaseModel] | None = None,
    max_tokens: int = 1200,
    allow_fallback: bool = True,
    cancel_check: Callable[[], bool] | None = None,
    evidence_validator: Callable[[dict[str, Any]], bool] | None = None,
) -> Any:
    """Run the priority chain once and return the winning ProviderResult."""
    from app.services.provider_adapters import ProviderResult

    state = get_state(db)
    ai_settings = provider_service.get_ai_settings(db)
    enabled_settings = ai_settings.get("enabled") or {}
    priority = state["priority"]
    started_total = time.monotonic()
    history = state.setdefault("failover_history", [])
    event_log: list[dict[str, Any]] = []

    if cancel_check and cancel_check():
        res = ProviderResult(provider="cancelled", model="", task_type=task, ok=False,
                             error="User cancelled the request", meta={"cancelled": True, "orchestrator": True})
        return res

    def _record_event(name: str, category: str, latency_ms: float, action: str, error: str = "") -> None:
        entry = {
            "at": _now().isoformat(),
            "provider": name,
            "error_category": category,
            "latency_ms": round(latency_ms, 2),
            "action": action,
            "error": error[:180],
        }
        history.append(entry)
        event_log.append(entry)
        if len(history) > MAX_HISTORY:
            del history[:-MAX_HISTORY]

    for index, name in enumerate(priority):
        rec = state["providers"].setdefault(name, _default_state()["providers"][name])
        if not enabled_settings.get(name, True) or not rec.get("enabled", True):
            _record_event(name, ERROR_AUTH if rec.get("admin_alert") else "disabled", 0.0, "skipped_disabled")
            continue
        if not provider_service.is_configured(db, name):
            _record_event(name, "not_configured", 0.0, "skipped_unconfigured")
            continue
        if _in_cooldown(rec):
            _record_event(name, rec.get("last_error_category", "cooldown"), 0.0, "skipped_cooldown")
            continue

        model = provider_service._default_model(name, ai_settings)
        instance = provider_service.build_provider(db, name, model=model)
        result: Any = None
        for attempt in range(2):
            if cancel_check and cancel_check():
                _record_event(name, ERROR_CANCELLED, 0.0, "stopped_cancelled")
                _update_metrics(state, name, ok=False, latency_ms=0.0, category=ERROR_CANCELLED, error="user cancelled")
                save_state(db, state)
                return ProviderResult(provider="cancelled", model=model, task_type=task, ok=False,
                                      error="User cancelled the request", meta={"cancelled": True, "orchestrator": True})
            t0 = time.monotonic()
            try:
                result = (
                    instance.generate_structured(task, system, prompt, schema, max_tokens=max_tokens)
                    if schema is not None
                    else instance.generate(task, system, prompt, max_tokens=max_tokens)
                )
            except Exception as exc:  # noqa: BLE001 - always convert to structured failure
                result = ProviderResult(provider=name, model=model, task_type=task, ok=False,
                                        error=f"{type(exc).__name__}: {exc}",
                                        latency_ms=(time.monotonic() - t0) * 1000,
                                        attempts=1)
            latency_ms = float(result.latency_ms or (time.monotonic() - t0) * 1000)
            if result.ok and evidence_validator is not None and not evidence_validator(result.structured or {}):
                # Evidence rejected: never accept a blind backup result.
                result.ok = False
                result.error = "Evidence validation rejected unsupported provider output"
                result.retryable = False
                category = ERROR_EVIDENCE
                _update_metrics(state, name, ok=False, latency_ms=latency_ms, category=category, error=result.error)
                _record_event(name, category, latency_ms, "rejected_evidence", result.error)
                result.meta.update({"orchestrator": True, "error_category": category, "failover_history": event_log})
                state["deterministic_fallback_status"] = "active_evidence_rejected"
                save_state(db, state)
                return result
            category = "" if result.ok else classify_error(result)
            if result.ok:
                _update_metrics(state, name, ok=True, latency_ms=latency_ms, category="", error="")
                state["active_provider"] = name
                state["current_provider_selection"] = name
                state["deterministic_fallback_status"] = "standby"
                result.meta.update({
                    "orchestrator": True,
                    "priority": priority,
                    "priority_index": index,
                    "failover_from": [e["provider"] for e in event_log if e["action"] == "failed_over"],
                    "failover_history": event_log,
                    "total_latency_ms": round((time.monotonic() - started_total) * 1000, 2),
                })
                if event_log:
                    _record_event(name, "", latency_ms, "recovered")
                save_state(db, state)
                return result
            _update_metrics(state, name, ok=False, latency_ms=latency_ms, category=category, error=result.error)
            if category == ERROR_CANCELLED:
                _record_event(name, category, latency_ms, "stopped_cancelled", result.error)
                save_state(db, state)
                return result
            if category == ERROR_EVIDENCE:
                _record_event(name, category, latency_ms, "rejected_evidence", result.error)
                save_state(db, state)
                return result
            if _should_retry_same(category, attempt):
                time.sleep(0.1 + random.uniform(0, 0.05))
                continue
            action = "failed_over" if index + 1 < len(priority) else "all_providers_failed"
            _record_event(name, category, latency_ms, action, result.error)
            result.meta.update({"orchestrator": True, "error_category": category})
            break

    # All providers exhausted -> deterministic fallback, clearly labelled.
    state["active_provider"] = ""
    state["current_provider_selection"] = DETERMINISTIC
    state["deterministic_fallback_status"] = "active" if allow_fallback else "disabled"
    for name in priority:
        state["providers"].setdefault(name, _default_state()["providers"][name])["fallback_count"] = (
            int(state["providers"][name].get("fallback_count", 0)) + 1
        )
    save_state(db, state)
    return ProviderResult(
        provider=DETERMINISTIC,
        model="deterministic-v1",
        task_type=task,
        ok=False,
        error="All configured AI providers failed; deterministic rules used",
        latency_ms=(time.monotonic() - started_total) * 1000,
        meta={
            "orchestrator": True,
            "fallback_used": True,
            "deterministic": True,
            "failover_history": event_log,
            "total_latency_ms": round((time.monotonic() - started_total) * 1000, 2),
        },
    )
