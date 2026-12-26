"""Provider-neutral LLM adapters.

Every adapter normalises results into ``ProviderResult``.  Network errors are
returned as structured failures instead of raised, so the router can report
provider-specific problems and decide whether fallback is allowed.

Reliability rules shared by every adapter:
* every HTTP request has an explicit timeout (connect/read/write/pool);
* HTTP 429, 5xx and transient network/timeout errors are retried a bounded
  number of times with short exponential backoff; 401/403 (and other 4xx)
  authentication/request errors are never retried;
* malformed or truncated structured-output JSON is reported as a structured
  failure (never coerced into ok=True); a complete JSON object wrapped in
  prose/code fences is safely extracted;
* streaming is bounded both per-read (timeout) and in total duration/chunks,
  and retries only happen before any line has been consumed.
"""

from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Iterator
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ValidationError

RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
DEFAULT_MAX_RETRIES = 2
DEFAULT_RETRY_BACKOFF = 0.2
MAX_RETRY_BACKOFF = 1.0
DEFAULT_MAX_STREAM_SECONDS = 45.0
DEFAULT_MAX_STREAM_CHUNKS = 1000


def _is_loopback_url(url: str) -> bool:
    """True for local provider endpoints that must never go through a proxy."""
    host = (urlparse(url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"} or host.startswith("127.")


class ProviderRequestError(RuntimeError):
    """Normalised transport/HTTP failure carrying retry metadata."""

    def __init__(
        self,
        message: str,
        *,
        attempts: int = 1,
        retryable: bool = False,
        status_code: int | None = None,
        error_type: str = "ProviderError",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.attempts = attempts
        self.retryable = retryable
        self.status_code = status_code
        self.error_type = error_type

    def __str__(self) -> str:
        return self.message


@dataclass
class ProviderResult:
    provider: str
    model: str
    task_type: str = ""
    ok: bool = False
    text: str = ""
    structured: dict[str, Any] | None = None
    finish_reason: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    request_id: str = ""
    retryable: bool = False
    capability_used: str = "text"
    error: str = ""
    attempts: int = 0
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "task_type": self.task_type,
            "ok": self.ok,
            "text": self.text,
            "structured": self.structured,
            "finish_reason": self.finish_reason,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "latency_ms": round(self.latency_ms, 2),
            "request_id": self.request_id,
            "retryable": self.retryable,
            "capability_used": self.capability_used,
            "error": self.error,
            "attempts": self.attempts,
            "meta": self.meta,
        }


def _schema_dict(schema: type[BaseModel] | dict[str, Any]) -> dict[str, Any]:
    if isinstance(schema, dict):
        return schema
    return schema.model_json_schema()


def _parse_json(text: str) -> dict[str, Any] | None:
    """Extract the first complete JSON object from model output.

    Surrounding prose or markdown fences are harmless because decoding starts
    at each ``{`` candidate.  Truncated/incomplete JSON never parses and
    returns ``None`` so callers report an honest structured failure.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    decoder = json.JSONDecoder()
    idx = text.find("{")
    inspected = 0
    while idx >= 0 and inspected < 25:
        try:
            parsed, _end = decoder.raw_decode(text, idx)
        except (ValueError, json.JSONDecodeError):
            parsed = None
        if isinstance(parsed, dict):
            return parsed
        idx = text.find("{", idx + 1)
        inspected += 1
    return None


def _validate_structured_text(
    text: str, schema: type[BaseModel] | dict[str, Any], finish_reason: str = ""
) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
    if not isinstance(text, str) or not text.strip():
        return None, "Provider returned empty structured output", {
            "finish_reason": finish_reason, "raw_chars": 0, "parse_error": True,
        }
    parsed = _parse_json(text)
    if parsed is None:
        truncated = finish_reason.lower() in {"length", "max_tokens", "max_output_tokens"}
        if truncated:
            error = f"Provider output was truncated before a complete JSON object (finish_reason={finish_reason})"
        else:
            error = "Provider returned malformed or incomplete JSON output"
        return None, error, {
            "finish_reason": finish_reason,
            "raw_chars": len(text),
            "raw_preview": text[:160],
            "parse_error": True,
        }
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        try:
            schema.model_validate(parsed)
        except ValidationError as exc:
            return None, f"Schema validation failed: {exc.errors()[:2]}", {
                "finish_reason": finish_reason,
                "raw_chars": len(text),
                "schema_error": True,
            }
    return parsed, "", {"finish_reason": finish_reason, "raw_chars": len(text)}


class LLMProvider:
    name = "base"
    local = False

    def __init__(
        self,
        api_key: str = "",
        base_url: str = "",
        model: str = "",
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
        max_retries: int = DEFAULT_MAX_RETRIES,
        retry_backoff: float = DEFAULT_RETRY_BACKOFF,
        max_stream_seconds: float = DEFAULT_MAX_STREAM_SECONDS,
        max_stream_chunks: int = DEFAULT_MAX_STREAM_CHUNKS,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = max(0.05, float(timeout))
        self.transport = transport
        self.max_retries = max(0, min(int(max_retries), 5))
        self.retry_backoff = max(0.0, float(retry_backoff))
        self.max_stream_seconds = max(0.05, float(max_stream_seconds))
        self.max_stream_chunks = max(1, int(max_stream_chunks))

    def capabilities(self) -> dict[str, bool]:
        return {"structured": False, "streaming": False, "models": False}

    def _client(self, timeout: float | None = None) -> httpx.Client:
        # Local Ollama endpoints must bypass HTTP(S)_PROXY/ALL_PROXY settings;
        # corporate proxies otherwise add latency or break loopback calls.
        kwargs: dict[str, Any] = {
            "timeout": timeout if timeout is not None else self.timeout,
            "transport": self.transport,
        }
        if _is_loopback_url(self.base_url):
            kwargs["trust_env"] = False
        return httpx.Client(**kwargs)

    def _backoff_delay(self, retry_number: int) -> float:
        base = min(self.retry_backoff * (2 ** max(0, retry_number - 1)), MAX_RETRY_BACKOFF)
        return base + random.uniform(0.0, base * 0.25)

    @staticmethod
    def _retry_after_delay(response: httpx.Response, cap: float = 10.0) -> float | None:
        """Honour HTTP Retry-After (seconds or HTTP-date) within a safe cap."""
        value = response.headers.get("Retry-After")
        if not value:
            return None
        value = value.strip()
        try:
            seconds = float(value)
        except ValueError:
            try:
                when = parsedate_to_datetime(value)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                seconds = (when - datetime.now(timezone.utc)).total_seconds()
            except Exception:  # noqa: BLE001 - malformed header is ignored
                return None
        if seconds < 0:
            return 0.0
        return min(seconds, cap)

    def _classify_exception(self, exc: Exception, attempts: int) -> ProviderRequestError:
        if isinstance(exc, ProviderRequestError):
            return exc
        if isinstance(exc, httpx.TimeoutException):
            return ProviderRequestError(
                f"Request timed out after {self.timeout:g}s ({type(exc).__name__})",
                attempts=attempts,
                retryable=True,
                error_type=type(exc).__name__,
            )
        if isinstance(exc, (httpx.ConnectError, httpx.NetworkError, httpx.TransportError)):
            return ProviderRequestError(
                f"{type(exc).__name__}: {exc}",
                attempts=attempts,
                retryable=True,
                error_type=type(exc).__name__,
            )
        if isinstance(exc, httpx.HTTPError):
            return ProviderRequestError(
                f"{type(exc).__name__}: {exc}",
                attempts=attempts,
                retryable=False,
                error_type=type(exc).__name__,
            )
        if isinstance(exc, (ValueError, json.JSONDecodeError)):
            return ProviderRequestError(
                f"Malformed provider response: {type(exc).__name__}: {exc}",
                attempts=attempts,
                retryable=False,
                error_type=type(exc).__name__,
            )
        return ProviderRequestError(
            f"{type(exc).__name__}: {exc}",
            attempts=attempts,
            retryable=False,
            error_type=type(exc).__name__,
        )

    def _error(
        self,
        task: str,
        exc: Exception,
        started: float,
        retryable: bool | None = None,
        attempts: int = 1,
        capability_used: str | None = None,
    ) -> ProviderResult:
        if isinstance(exc, ProviderRequestError):
            retry = exc.retryable if retryable is None else retryable
            error = exc.message
            attempts = max(attempts, exc.attempts)
            meta: dict[str, Any] = {"attempts": attempts}
            if exc.status_code is not None:
                meta["status_code"] = exc.status_code
        else:
            retry = retryable if retryable is not None else isinstance(
                exc, (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError, httpx.TransportError)
            )
            error = f"{type(exc).__name__}: {exc}"
            meta = {"attempts": attempts}
        return ProviderResult(
            provider=self.name,
            model=self.model,
            task_type=task,
            ok=False,
            latency_ms=(time.monotonic() - started) * 1000,
            retryable=retry,
            error=error,
            attempts=attempts,
            capability_used=capability_used or ("text"),
            meta=meta,
        )

    def _response_error(self, response: httpx.Response, attempts: int) -> ProviderRequestError:
        status = int(response.status_code)
        snippet = ""
        try:
            if not response.is_stream_consumed:
                response.read()
            snippet = response.text[:200].strip()
        except Exception:  # noqa: BLE001 - body snippet is best effort only
            snippet = ""
        retryable = status in RETRYABLE_STATUS_CODES or status >= 500
        message = f"HTTP {status}" + (f": {snippet}" if snippet else "")
        return ProviderRequestError(
            message,
            attempts=attempts,
            retryable=retryable,
            status_code=status,
            error_type="HTTPStatusError",
        )

    def _request(
        self,
        method: str,
        url: str,
        *,
        json_payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[httpx.Response, int]:
        """Perform a bounded-retry HTTP request with explicit timeout."""
        last_error: ProviderRequestError | None = None
        retry_after: float | None = None
        for attempt in range(self.max_retries + 1):
            attempts = attempt + 1
            if attempt:
                delay = retry_after or self._backoff_delay(attempt)
                if delay:
                    time.sleep(delay)
                retry_after = None
            try:
                with self._client() as client:
                    response = client.request(
                        method, url, json=json_payload, headers=headers, timeout=self.timeout
                    )
            except Exception as exc:  # noqa: BLE001 - normalised below
                error = self._classify_exception(exc, attempts)
                if error.retryable and attempt < self.max_retries:
                    last_error = error
                    continue
                raise error from exc
            status = int(response.status_code)
            if status in RETRYABLE_STATUS_CODES or status >= 500:
                last_error = self._response_error(response, attempts)
                quota_exhausted = status == 429 and any(
                    marker in last_error.message.lower()
                    for marker in ("quota", "insufficient_quota", "no credits", "billing", "exhausted")
                )
                if attempt < self.max_retries and not quota_exhausted:
                    if status in {429, 503}:
                        retry_after = self._retry_after_delay(response)
                    continue
                raise last_error
            if status >= 400:
                # Includes 401/403 authentication failures: never retried.
                raise self._response_error(response, attempts)
            return response, attempts
        raise last_error or ProviderRequestError("Provider request failed", attempts=max(1, self.max_retries + 1))

    def _response_json(self, response: httpx.Response, attempts: int) -> dict[str, Any]:
        try:
            data = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise ProviderRequestError(
                "Provider returned a malformed JSON response body",
                attempts=attempts,
                retryable=False,
                status_code=int(response.status_code),
                error_type="MalformedResponseError",
            ) from exc
        if not isinstance(data, dict):
            raise ProviderRequestError(
                "Provider returned a non-object JSON response body",
                attempts=attempts,
                retryable=False,
                status_code=int(response.status_code),
                error_type="MalformedResponseError",
            )
        return data

    def _structured_result(
        self,
        *,
        task: str,
        text: str,
        schema: type[BaseModel] | dict[str, Any],
        started: float,
        attempts: int,
        capability: str,
        finish_reason: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
        request_id: str = "",
        model: str | None = None,
    ) -> ProviderResult:
        parsed, error, parse_meta = _validate_structured_text(text, schema, finish_reason)
        meta = {"attempts": attempts, **parse_meta}
        if error:
            return ProviderResult(
                provider=self.name,
                model=model or self.model,
                task_type=task,
                ok=False,
                text=text,
                finish_reason=finish_reason,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=(time.monotonic() - started) * 1000,
                request_id=request_id,
                retryable=True,
                capability_used=capability,
                error=error,
                attempts=attempts,
                meta=meta,
            )
        return ProviderResult(
            provider=self.name,
            model=model or self.model,
            task_type=task,
            ok=True,
            text=text,
            structured=parsed,
            finish_reason=finish_reason,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=(time.monotonic() - started) * 1000,
            request_id=request_id,
            capability_used=capability,
            attempts=attempts,
            meta=meta,
        )

    def _iter_stream_lines(
        self,
        url: str,
        *,
        payload: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> Iterator[tuple[str, int]]:
        """Yield non-empty lines from a bounded streamed POST.

        Retries (429/5xx/transient network errors) happen only before the first
        line has been consumed.  Once any line has been yielded, later errors
        are raised so callers never silently treat a partial stream as success.
        Total duration and line count are capped so a stream cannot hang.
        """
        deadline = time.monotonic() + self.max_stream_seconds
        stream_timeout = min(self.timeout, self.max_stream_seconds)
        attempts = 0
        yielded = 0
        while True:
            attempts += 1
            try:
                with self._client(timeout=stream_timeout) as client:
                    with client.stream(
                        "POST", url, json=payload, headers=headers, timeout=stream_timeout
                    ) as response:
                        status = int(response.status_code)
                        if status >= 400:
                            raise self._response_error(response, attempts)
                        for line in response.iter_lines():
                            if time.monotonic() > deadline:
                                raise ProviderRequestError(
                                    f"Stream exceeded maximum duration of {self.max_stream_seconds:g}s",
                                    attempts=attempts,
                                    retryable=False,
                                    error_type="StreamTimeoutError",
                                )
                            if not line:
                                continue
                            yielded += 1
                            yield line, attempts
                            if yielded >= self.max_stream_chunks:
                                return
                return
            except ProviderRequestError as exc:
                error = exc
            except Exception as exc:  # noqa: BLE001 - normalised below
                error = self._classify_exception(exc, attempts)
            if error.retryable and yielded == 0 and attempts <= self.max_retries:
                delay = self._backoff_delay(attempts)
                if delay:
                    time.sleep(delay)
                continue
            raise error

    def generate(self, task: str, system: str, prompt: str, **kwargs: Any) -> ProviderResult:
        raise NotImplementedError

    def stream(self, task: str, system: str, prompt: str, **kwargs: Any) -> Iterator[str]:
        raise NotImplementedError

    def generate_structured(
        self, task: str, system: str, prompt: str, schema: type[BaseModel] | dict[str, Any], **kwargs: Any
    ) -> ProviderResult:
        raise NotImplementedError

    def health_check(self) -> ProviderResult:
        raise NotImplementedError

    def list_models(self) -> list[str]:
        return []


class OllamaProvider(LLMProvider):
    name = "ollama"
    local = True

    def __init__(self, base_url: str = "http://127.0.0.1:11434", model: str = "qwen3.5:4b", **kwargs: Any) -> None:
        super().__init__(api_key="", base_url=base_url or "http://127.0.0.1:11434", model=model, **kwargs)

    def capabilities(self) -> dict[str, bool]:
        return {"structured": True, "streaming": True, "models": True}

    def _payload(self, system: str, prompt: str, structured: bool, schema: Any = None, **kwargs: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "system": system,
            "prompt": prompt,
            "stream": False,
            "keep_alive": "10m",
            "options": {
                "temperature": kwargs.get("temperature", 0.0),
                "num_predict": kwargs.get("max_tokens", 1200),
            },
        }
        if structured:
            payload["format"] = _schema_dict(schema) if schema is not None else "json"
        return payload

    def generate(self, task: str, system: str, prompt: str, **kwargs: Any) -> ProviderResult:
        started = time.monotonic()
        attempts = 1
        try:
            response, attempts = self._request(
                "POST", f"{self.base_url}/api/generate", json_payload=self._payload(system, prompt, False, **kwargs)
            )
            data = self._response_json(response, attempts)
            return ProviderResult(
                provider=self.name,
                model=self.model,
                task_type=task,
                ok=True,
                text=str(data.get("response", "")),
                finish_reason=str(data.get("done_reason", "stop") or "stop"),
                input_tokens=int(data.get("prompt_eval_count", 0) or 0),
                output_tokens=int(data.get("eval_count", 0) or 0),
                latency_ms=(time.monotonic() - started) * 1000,
                capability_used="text",
                attempts=attempts,
                meta={"attempts": attempts},
            )
        except Exception as exc:  # noqa: BLE001 - normalised into ProviderResult
            return self._error(task, exc, started, attempts=attempts)

    def generate_structured(
        self, task: str, system: str, prompt: str, schema: type[BaseModel] | dict[str, Any], **kwargs: Any
    ) -> ProviderResult:
        started = time.monotonic()
        attempts = 1
        try:
            response, attempts = self._request(
                "POST",
                f"{self.base_url}/api/generate",
                json_payload=self._payload(system, prompt, True, schema, **kwargs),
            )
            data = self._response_json(response, attempts)
            return self._structured_result(
                task=task,
                text=str(data.get("response", "")),
                schema=schema,
                started=started,
                attempts=attempts,
                capability="json_schema",
                finish_reason=str(data.get("done_reason", "stop") or "stop"),
                input_tokens=int(data.get("prompt_eval_count", 0) or 0),
                output_tokens=int(data.get("eval_count", 0) or 0),
            )
        except Exception as exc:  # noqa: BLE001
            return self._error(task, exc, started, attempts=attempts, capability_used="json_schema")

    def stream(self, task: str, system: str, prompt: str, **kwargs: Any) -> Iterator[str]:
        payload = self._payload(system, prompt, False, **kwargs)
        payload["stream"] = True
        emitted = 0
        attempts_seen = 0
        malformed = 0
        for line, attempts in self._iter_stream_lines(f"{self.base_url}/api/generate", payload=payload):
            attempts_seen = attempts
            try:
                chunk = json.loads(line)
            except json.JSONDecodeError:
                malformed += 1
                continue
            if not isinstance(chunk, dict):
                malformed += 1
                continue
            text = chunk.get("response", "")
            if text:
                emitted += 1
                yield str(text)
            if chunk.get("done") is True and str(chunk.get("done_reason") or "") == "length" and emitted == 0:
                raise ProviderRequestError(
                    "Provider stream ended without content (done_reason=length)",
                    attempts=max(1, attempts_seen),
                    retryable=True,
                    error_type="EmptyStreamError",
                )
        if emitted == 0:
            reason = "Provider stream returned malformed data" if malformed else "Provider stream returned no content"
            raise ProviderRequestError(
                reason,
                attempts=max(1, attempts_seen),
                retryable=malformed > 0,
                error_type="EmptyStreamError",
            )

    def health_check(self) -> ProviderResult:
        started = time.monotonic()
        attempts = 1
        try:
            response, attempts = self._request("GET", f"{self.base_url}/api/tags")
            data = self._response_json(response, attempts)
            models = [str(item.get("name", "")) for item in data.get("models", []) if item.get("name")]
            available = self.model in models
            return ProviderResult(
                provider=self.name,
                model=self.model,
                task_type="health",
                ok=available,
                text="Ollama reachable" if available else "Ollama reachable but configured model is not installed",
                latency_ms=(time.monotonic() - started) * 1000,
                capability_used="health",
                error="" if available else f"Model {self.model} not found; available: {', '.join(models[:8])}",
                attempts=attempts,
                meta={"models": models, "attempts": attempts},
            )
        except Exception as exc:  # noqa: BLE001
            return self._error("health", exc, started, attempts=attempts, capability_used="health")

    def list_models(self) -> list[str]:
        response, attempts = self._request("GET", f"{self.base_url}/api/tags")
        data = self._response_json(response, attempts)
        return [str(item.get("name", "")) for item in data.get("models", []) if item.get("name")]


class OpenAICompatibleProvider(LLMProvider):
    name = "openai"
    local = False

    def capabilities(self) -> dict[str, bool]:
        return {"structured": True, "streaming": True, "models": True}

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def _payload(self, system: str, prompt: str, structured: bool, **kwargs: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "temperature": kwargs.get("temperature", 0.0),
            "max_tokens": kwargs.get("max_tokens", 1200),
        }
        if structured:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def generate(self, task: str, system: str, prompt: str, **kwargs: Any) -> ProviderResult:
        started = time.monotonic()
        attempts = 1
        try:
            response, attempts = self._request(
                "POST",
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json_payload=self._payload(system, prompt, False, **kwargs),
            )
            data = self._response_json(response, attempts)
            choice = (data.get("choices") or [{}])[0]
            usage = data.get("usage") or {}
            return ProviderResult(
                provider=self.name,
                model=str(data.get("model") or self.model),
                task_type=task,
                ok=True,
                text=str((choice.get("message") or {}).get("content") or ""),
                finish_reason=str(choice.get("finish_reason") or ""),
                input_tokens=int(usage.get("prompt_tokens", 0) or 0),
                output_tokens=int(usage.get("completion_tokens", 0) or 0),
                latency_ms=(time.monotonic() - started) * 1000,
                request_id=str(data.get("id") or ""),
                capability_used="text",
                attempts=attempts,
                meta={"attempts": attempts},
            )
        except Exception as exc:  # noqa: BLE001
            return self._error(task, exc, started, attempts=attempts)

    def generate_structured(
        self, task: str, system: str, prompt: str, schema: type[BaseModel] | dict[str, Any], **kwargs: Any
    ) -> ProviderResult:
        started = time.monotonic()
        attempts = 1
        try:
            response, attempts = self._request(
                "POST",
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json_payload=self._payload(system, prompt, True, **kwargs),
            )
            data = self._response_json(response, attempts)
            choice = (data.get("choices") or [{}])[0]
            text = str((choice.get("message") or {}).get("content") or "")
            usage = data.get("usage") or {}
            return self._structured_result(
                task=task,
                text=text,
                schema=schema,
                started=started,
                attempts=attempts,
                capability="json_object",
                finish_reason=str(choice.get("finish_reason") or ""),
                input_tokens=int(usage.get("prompt_tokens", 0) or 0),
                output_tokens=int(usage.get("completion_tokens", 0) or 0),
                request_id=str(data.get("id") or ""),
                model=str(data.get("model") or self.model),
            )
        except Exception as exc:  # noqa: BLE001
            return self._error(task, exc, started, attempts=attempts, capability_used="json_object")

    def stream(self, task: str, system: str, prompt: str, **kwargs: Any) -> Iterator[str]:
        payload = self._payload(system, prompt, False, **kwargs)
        payload["stream"] = True
        emitted = 0
        attempts_seen = 0
        malformed = 0
        for line, attempts in self._iter_stream_lines(
            f"{self.base_url}/chat/completions", payload=payload, headers=self._headers()
        ):
            attempts_seen = attempts
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                malformed += 1
                continue
            if not isinstance(chunk, dict):
                malformed += 1
                continue
            delta = ((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content")
            if delta:
                emitted += 1
                yield str(delta)
        if emitted == 0:
            reason = "Provider stream returned malformed data" if malformed else "Provider stream returned no content"
            raise ProviderRequestError(
                reason,
                attempts=max(1, attempts_seen),
                retryable=malformed > 0,
                error_type="EmptyStreamError",
            )

    def health_check(self) -> ProviderResult:
        started = time.monotonic()
        attempts = 1
        try:
            response, attempts = self._request("GET", f"{self.base_url}/models", headers=self._headers())
            data = self._response_json(response, attempts)
            models = [str(item.get("id", "")) for item in data.get("data", []) if item.get("id")]
            available = self.model in models if models else True
            return ProviderResult(
                provider=self.name,
                model=self.model,
                task_type="health",
                ok=available,
                text="Provider reachable" if available else "Provider reachable but configured model is not listed",
                latency_ms=(time.monotonic() - started) * 1000,
                capability_used="health",
                error="" if available else f"Model {self.model} not listed; available: {', '.join(models[:8])}",
                attempts=attempts,
                meta={"models": models, "attempts": attempts},
            )
        except Exception as exc:  # noqa: BLE001
            return self._error("health", exc, started, attempts=attempts, capability_used="health")

    def list_models(self) -> list[str]:
        response, attempts = self._request("GET", f"{self.base_url}/models", headers=self._headers())
        data = self._response_json(response, attempts)
        return [str(item.get("id", "")) for item in data.get("data", []) if item.get("id")]


class OpenAIProvider(OpenAICompatibleProvider):
    name = "openai"

    def __init__(
        self,
        api_key: str = "",
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        **kwargs: Any,
    ) -> None:
        super().__init__(api_key=api_key, base_url=base_url or "https://api.openai.com/v1", model=model, **kwargs)


class XAIProvider(OpenAICompatibleProvider):
    name = "xai"

    def __init__(
        self,
        api_key: str = "",
        base_url: str = "https://api.x.ai/v1",
        model: str = "grok-4",
        **kwargs: Any,
    ) -> None:
        super().__init__(api_key=api_key, base_url=base_url or "https://api.x.ai/v1", model=model, **kwargs)


class GroqProvider(OpenAICompatibleProvider):
    name = "groq"

    def __init__(
        self,
        api_key: str = "",
        base_url: str = "https://api.groq.com/openai/v1",
        model: str = "qwen/qwen3.8-27b",
        **kwargs: Any,
    ) -> None:
        super().__init__(
            api_key=api_key,
            base_url=base_url or "https://api.groq.com/openai/v1",
            model=model,
            **kwargs,
        )


class GeminiProvider(LLMProvider):
    name = "gemini"
    local = False

    def capabilities(self) -> dict[str, bool]:
        return {"structured": True, "streaming": True, "models": True}

    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}

    def _payload(self, system: str, prompt: str, structured: bool, schema: Any = None, **kwargs: Any) -> dict[str, Any]:
        config: dict[str, Any] = {
            "temperature": kwargs.get("temperature", 0.0),
            "maxOutputTokens": kwargs.get("max_tokens", 1200),
        }
        if structured:
            config["responseMimeType"] = "application/json"
            if schema is not None:
                config["responseSchema"] = _schema_dict(schema)
        return {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": config,
        }

    @staticmethod
    def _text_from(data: dict[str, Any]) -> str:
        candidates = data.get("candidates") or []
        if not candidates:
            return ""
        parts = ((candidates[0].get("content") or {}).get("parts") or [])
        return "".join(str(part.get("text") or "") for part in parts)

    def generate(self, task: str, system: str, prompt: str, **kwargs: Any) -> ProviderResult:
        started = time.monotonic()
        attempts = 1
        try:
            response, attempts = self._request(
                "POST",
                f"{self.base_url}/models/{self.model}:generateContent",
                headers=self._headers(),
                json_payload=self._payload(system, prompt, False, **kwargs),
            )
            data = self._response_json(response, attempts)
            usage = data.get("usageMetadata") or {}
            candidate = (data.get("candidates") or [{}])[0]
            return ProviderResult(
                provider=self.name,
                model=str(data.get("modelVersion") or self.model),
                task_type=task,
                ok=True,
                text=self._text_from(data),
                finish_reason=str(candidate.get("finishReason") or ""),
                input_tokens=int(usage.get("promptTokenCount", 0) or 0),
                output_tokens=int(usage.get("candidatesTokenCount", 0) or 0),
                latency_ms=(time.monotonic() - started) * 1000,
                request_id=str(data.get("responseId") or ""),
                capability_used="text",
                attempts=attempts,
                meta={"attempts": attempts},
            )
        except Exception as exc:  # noqa: BLE001
            return self._error(task, exc, started, attempts=attempts)

    def generate_structured(
        self, task: str, system: str, prompt: str, schema: type[BaseModel] | dict[str, Any], **kwargs: Any
    ) -> ProviderResult:
        started = time.monotonic()
        attempts = 1
        try:
            response, attempts = self._request(
                "POST",
                f"{self.base_url}/models/{self.model}:generateContent",
                headers=self._headers(),
                json_payload=self._payload(system, prompt, True, schema, **kwargs),
            )
            data = self._response_json(response, attempts)
            text = self._text_from(data)
            usage = data.get("usageMetadata") or {}
            candidate = (data.get("candidates") or [{}])[0]
            return self._structured_result(
                task=task,
                text=text,
                schema=schema,
                started=started,
                attempts=attempts,
                capability="json_schema",
                finish_reason=str(candidate.get("finishReason") or ""),
                input_tokens=int(usage.get("promptTokenCount", 0) or 0),
                output_tokens=int(usage.get("candidatesTokenCount", 0) or 0),
                request_id=str(data.get("responseId") or ""),
                model=str(data.get("modelVersion") or self.model),
            )
        except Exception as exc:  # noqa: BLE001
            return self._error(task, exc, started, attempts=attempts, capability_used="json_schema")

    def stream(self, task: str, system: str, prompt: str, **kwargs: Any) -> Iterator[str]:
        payload = self._payload(system, prompt, False, **kwargs)
        emitted = 0
        attempts_seen = 0
        malformed = 0
        for line, attempts in self._iter_stream_lines(
            f"{self.base_url}/models/{self.model}:streamGenerateContent?alt=sse",
            payload=payload,
            headers=self._headers(),
        ):
            attempts_seen = attempts
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                malformed += 1
                continue
            if not isinstance(chunk, dict):
                malformed += 1
                continue
            text = self._text_from(chunk)
            if text:
                emitted += 1
                yield text
        if emitted == 0:
            reason = "Provider stream returned malformed data" if malformed else "Provider stream returned no content"
            raise ProviderRequestError(
                reason,
                attempts=max(1, attempts_seen),
                retryable=malformed > 0,
                error_type="EmptyStreamError",
            )

    def health_check(self) -> ProviderResult:
        started = time.monotonic()
        attempts = 1
        try:
            response, attempts = self._request("GET", f"{self.base_url}/models", headers=self._headers())
            data = self._response_json(response, attempts)
            models = [str(item.get("name", "")).split("/")[-1] for item in data.get("models", []) if item.get("name")]
            available = self.model in models if models else True
            return ProviderResult(
                provider=self.name,
                model=self.model,
                task_type="health",
                ok=available,
                text="Gemini reachable" if available else "Gemini reachable but configured model is not listed",
                latency_ms=(time.monotonic() - started) * 1000,
                capability_used="health",
                error="" if available else f"Model {self.model} not listed; available: {', '.join(models[:8])}",
                attempts=attempts,
                meta={"models": models, "attempts": attempts},
            )
        except Exception as exc:  # noqa: BLE001
            return self._error("health", exc, started, attempts=attempts, capability_used="health")

    def list_models(self) -> list[str]:
        response, attempts = self._request("GET", f"{self.base_url}/models", headers=self._headers())
        data = self._response_json(response, attempts)
        return [str(item.get("name", "")).split("/")[-1] for item in data.get("models", []) if item.get("name")]
