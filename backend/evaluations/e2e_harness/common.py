"""Shared infrastructure for the live Round 3 E2E specification harness.

The harness starts its own BriefReady server on a free port with a fresh SQLite
database under a temporary run folder, then drives the real HTTP API with
httpx. Oracles live in the check modules and are copied from the specification.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import traceback
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

BACKEND = Path(__file__).resolve().parents[2]
REPO = BACKEND.parent
ARTIFACTS = REPO / "artifacts" / "e2e"
TRACES = ARTIFACTS / "traces"
RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"
TEMP_BASE = Path(os.environ.get("BRIEFREADY_E2E_TMP", r"C:\Users\darak\AppData\Local\Temp\opencode"))
RUN_STAMP = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
RUN_ID = f"BR-E2E-{RUN_STAMP}"
PASSWORD = "StrongPass#2026x1"

BRIEF = (
    "We need an e-commerce website with product listings, shopping cart, online payments and order tracking. "
    "Customers can log in and register. Delivery within 20 days. Budget is Rs 50,000."
)

SMARTBUDGET = (
    "I want to build a personal finance application for salaried employees. Users should be able to record "
    "their income and daily expenses, organize spending into categories, set monthly budgets, track savings "
    "goals and view monthly spending charts. Users should also be able to export their financial reports. "
    "The application should be simple, secure and easy to use on mobile devices."
)
MELODYLEARN = (
    "Build a music learning application for beginners who want to learn guitar and keyboard. Students should "
    "be able to browse lessons, watch or listen to lesson media, save their favourite lessons, track their "
    "daily practice sessions and see their learning progress. Teachers should be able to upload lessons and "
    "organize them by instrument and difficulty level. The application should work well on mobile devices."
)
CRAFTCART = (
    "Create an online shopping platform for handmade products from small local sellers. Customers should be "
    "able to browse products, view product details, add items to a shopping cart, place orders and track "
    "delivery. Sellers should be able to add products, update prices and manage stock. Administrators should "
    "be able to manage sellers and orders. The platform should initially serve customers in Maharashtra."
)
ROUTEFLOW = (
    "Build a delivery management platform for a local delivery business. Customers should be able to create "
    "delivery requests and track their parcels. Dispatchers should assign deliveries to drivers. Drivers "
    "should be able to view assigned deliveries, update delivery status and record successful deliveries. "
    "Administrators should have an overview of all deliveries and driver activity. The system should help "
    "reduce delivery time."
)
HIN_001 = (
    "मुझे beginners के लिए guitar सीखने वाला app चाहिए। Students lessons देख सकें, daily practice time track कर सकें "
    "और teachers नए lessons upload कर सकें। App mobile पर अच्छा चलना चाहिए।"
)
MAR_001 = (
    "मला स्थानिक डिलिव्हरी व्यवसायासाठी डिलिव्हरी मॅनेजमेंट प्लॅटफॉर्म तयार करायचा आहे. ग्राहक डिलिव्हरी विनंती तयार करू "
    "शकतील आणि पार्सलचा मागोवा घेऊ शकतील. डिस्पॅचर डिलिव्हरी ड्रायव्हर्सना नियुक्त करतील. ड्रायव्हर्स डिलिव्हरीची स्थिती "
    "अपडेट करू शकतील आणि डिलिव्हरी पूर्ण झाल्याची नोंद करू शकतील."
)
MIX_001 = (
    "Mujhe ek online learning app chahiye jahan students courses browse kar sakein, lessons complete karein, "
    "aur teachers apna course content upload kar sakein. Admin users aur courses manage karega."
)
H4_COORDINATED = (
    "Build an attendance and results management system where teachers mark attendance, students view their "
    "results and administrators manage academic records."
)


# ---------------------------------------------------------------------------
# Result accumulation
# ---------------------------------------------------------------------------


@dataclass
class Ck:
    """Small assertion accumulator with explicit PARTIAL / NOT_IMPLEMENTED hooks."""

    passed: int = 0
    total: int = 0
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    forced: str | None = None

    def ok(self, condition: Any, label: str, detail: Any = None) -> bool:
        self.total += 1
        if condition:
            self.passed += 1
            return True
        self.failures.append(label if detail is None else f"{label} [{str(detail)[:300]}]")
        return False

    def eq(self, actual: Any, expected: Any, label: str, detail: Any = None) -> bool:
        info = f"actual={str(actual)[:200]!r} expected={str(expected)[:200]!r}"
        if detail is not None:
            info += f" detail={str(detail)[:300]}"
        return self.ok(actual == expected, label, info)

    def note(self, text: str) -> None:
        self.notes.append(text)


def push(ctx: dict[str, Any], cid: str, title: str, group: str, ck: Ck, started: float, **extra: Any) -> dict[str, Any]:
    if ck.failures:
        status = "FAIL" if ck.passed == 0 else "PARTIAL"
    elif ck.forced:
        status = ck.forced
    else:
        status = "PASS"
    record = {
        "id": cid,
        "title": title,
        "group": group,
        "status": status,
        "assertions_passed": ck.passed,
        "assertions_total": ck.total,
        "failures": ck.failures,
        "notes": " ".join(ck.notes),
        "evidence": ck.data,
        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
    }
    record.update(extra)
    ctx["results"].append(record)
    flag = {"PASS": "PASS", "FAIL": "FAIL", "PARTIAL": "PART", "BLOCKED": "BLCK", "NOT_IMPLEMENTED": "NIMP", "NOT_AUTOMATED": "NAUT"}.get(status, status)
    print(f"[{flag}] {cid:<11} {ck.passed}/{ck.total}  {title}" + (f"  failures={ck.failures[:2]}" if ck.failures else (f"  note={ck.notes[0][:90]}" if ck.notes else "")), flush=True)
    return record


def run_check(ctx: dict[str, Any], cid: str, title: str, group: str, fn: Any) -> None:
    started = time.perf_counter()
    ck = Ck()
    try:
        fn(ctx, ck)
    except Exception as exc:  # noqa: BLE001 - a check raising is a real failure
        ck.failures.append(f"exception: {type(exc).__name__}: {exc}")
        ck.data["traceback"] = traceback.format_exc()[-1500:]
    push(ctx, cid, title, group, ck, started)


# ---------------------------------------------------------------------------
# Server process
# ---------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Server:
    def __init__(self, root: Path, extra_env: dict[str, str] | None = None):
        self.root = root
        self.extra_env = dict(extra_env or {})
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.db_path = root / "briefready_e2e.db"
        self.log_path = root / "server.log"
        self.proc: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        env = os.environ.copy()
        for key in ("OPENAI_API_KEY", "XAI_API_KEY", "GEMINI_API_KEY", "LLM_API_KEY", "DEPLOY_TARGET_URL", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            env.pop(key, None)
        env.update(
            {
                "DATABASE_URL": "sqlite:///" + self.db_path.as_posix(),
                "SECRET_KEY_FILE": str(self.root / "secret.key"),
                "GENERATED_PROJECTS_DIR": str(self.root / "generated_projects"),
                "EXPORTS_DIR": str(self.root / "exports"),
                "LLM_PROVIDER": "none",
                # Analysis stays deterministic (LLM_PROVIDER=none); the local
                # Ollama base URL/model only serve explicit provider test calls.
                "LLM_MODEL": "qwen3.5:4b",
                "LLM_BASE_URL": "http://127.0.0.1:11434",
                "NLI_ENABLED": "false",
                "SEED_DEMO_ACCOUNTS": "true",
                "CORS_ORIGINS": "http://localhost:3000,http://127.0.0.1:3000",
                "PREVIEW_TIMEOUT_SECONDS": "20",
                "BUILD_TIMEOUT_SECONDS": "120",
                "PYTHONIOENCODING": "utf-8",
                "PYTHONPATH": str(BACKEND),
            }
        )
        # Dedicated secondary servers (e.g. short session TTL or low burst
        # limits) pass explicit env overrides; the main harness server never
        # uses these.
        env.update({str(k): str(v) for k, v in self.extra_env.items()})
        log = open(self.log_path, "wb")
        self._log_handle = log
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=str(BACKEND),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 45
        last_error = ""
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                last_error = f"server exited with {self.proc.returncode}"
                break
            try:
                resp = httpx.get(f"{self.base}/api/health", timeout=1.5)
                if resp.status_code == 200:
                    return
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)
            time.sleep(0.25)
        raise RuntimeError(f"BriefReady server did not become healthy: {last_error}\n{self.log_tail()}")

    def log_tail(self, chars: int = 1500) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-chars:]
        except OSError:
            return ""

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        try:
            self._log_handle.close()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# HTTP client wrapper with cookie + CSRF + workspace header handling
# ---------------------------------------------------------------------------


class Api:
    def __init__(self, base: str, workspace_id: str | None = None, name: str = "client"):
        self.base = base
        self.workspace_id = workspace_id
        self.name = name
        self.http = httpx.Client(base_url=base, timeout=90.0)

    def headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"X-CSRF-Token": self.http.cookies.get("briefready_csrf") or ""}
        if self.workspace_id:
            headers["X-Workspace-Id"] = self.workspace_id
        if extra:
            headers.update(extra)
        return headers

    def request(self, method: str, path: str, payload: Any = None, headers: dict[str, str] | None = None) -> httpx.Response:
        kwargs: dict[str, Any] = {"headers": self.headers(headers)}
        if payload is not None:
            kwargs["json"] = payload
        return self.http.request(method, path, **kwargs)

    def get(self, path: str, headers: dict[str, str] | None = None) -> httpx.Response:
        return self.request("GET", path, headers=headers)

    def post(self, path: str, payload: Any = None, headers: dict[str, str] | None = None) -> httpx.Response:
        return self.request("POST", path, payload, headers)

    def patch(self, path: str, payload: Any = None, headers: dict[str, str] | None = None) -> httpx.Response:
        return self.request("PATCH", path, payload, headers)

    def put(self, path: str, payload: Any = None, headers: dict[str, str] | None = None) -> httpx.Response:
        return self.request("PUT", path, payload, headers)

    def delete(self, path: str, headers: dict[str, str] | None = None) -> httpx.Response:
        return self.request("DELETE", path, headers=headers)

    def close(self) -> None:
        self.http.close()


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@test.local"


def register(base: str, prefix: str = "user", name: str = "E2E User", invite_token: str | None = None, password: str = PASSWORD, email: str | None = None) -> tuple[Api, dict[str, Any], str]:
    api = Api(base)
    email = email or _email(prefix)
    payload: dict[str, Any] = {"email": email, "password": password, "name": name}
    if invite_token:
        payload["invite_token"] = invite_token
    resp = api.post("/api/auth/register", payload)
    if resp.status_code != 200:
        raise AssertionError(f"register failed {resp.status_code}: {resp.text[:400]}")
    body = resp.json()
    api.workspace_id = body["workspace"]["id"]
    api.name = prefix
    return api, body, email


def login(base: str, email: str, password: str = PASSWORD) -> tuple[Api, httpx.Response]:
    api = Api(base)
    resp = api.post("/api/auth/login", {"email": email, "password": password})
    if resp.status_code == 200:
        api.workspace_id = resp.json()["workspace"]["id"]
    return api, resp


# ---------------------------------------------------------------------------
# Response / analysis helpers
# ---------------------------------------------------------------------------


def by_status(analysis: dict[str, Any], status: str) -> list[dict[str, Any]]:
    return [r for r in analysis.get("requirements", []) if r.get("status") == status and not r.get("exclusion")]


def texts(reqs: list[dict[str, Any]], *fields: str) -> str:
    keys = fields or ("statement", "quote")
    return " | ".join(str(r.get(k) or "").lower() for r in reqs for k in keys)


def role_names(analysis: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for role in analysis.get("roles", []) or []:
        name = role.get("role") or role.get("name") or role.get("label") if isinstance(role, dict) else str(role)
        if name:
            names.add(str(name))
    return names


def offset_audit(text: str, reqs: list[dict[str, Any]]) -> tuple[int, list[str]]:
    checked = 0
    problems: list[str] = []
    for req in reqs:
        start, end, quote = req.get("start_char"), req.get("end_char"), req.get("quote")
        if isinstance(start, int) and isinstance(end, int) and start >= 0 and end > start and quote:
            checked += 1
            actual = text[start:end]
            if actual != quote:
                problems.append(f"{req.get('statement')!r}: {actual!r} != {quote!r}")
    return checked, problems


def create_request(api: Api, title: str, text: str, client_name: str = "E2E Client") -> str:
    resp = api.post("/api/requests", {"title": title, "client_name": client_name, "text": text})
    assert resp.status_code == 201, f"create request {resp.status_code}: {resp.text[:400]}"
    return resp.json()["id"]


def analyze_request(api: Api, request_id: str) -> dict[str, Any]:
    resp = api.post(f"/api/requests/{request_id}/analyze")
    assert resp.status_code == 200, f"analyze {resp.status_code}: {resp.text[:400]}"
    return resp.json()


def create_and_analyze(api: Api, title: str, text: str, client_name: str = "E2E Client") -> tuple[str, dict[str, Any]]:
    rid = create_request(api, title, text, client_name)
    return rid, analyze_request(api, rid)


def main_api(ctx: dict[str, Any]) -> Api:
    if "main_api" not in ctx:
        api, body, email = register(ctx["base"], "e2e-owner", "E2E Owner")
        ctx["main_api"] = api
        ctx["main_email"] = email
        ctx["main_me"] = body
    return ctx["main_api"]


def scenario(ctx: dict[str, Any], name: str) -> dict[str, Any]:
    cache = ctx.setdefault("scenario_cache", {})
    if name in cache:
        return cache[name]
    texts_map = {"SmartBudget": SMARTBUDGET, "MelodyLearn": MELODYLEARN, "CraftCart": CRAFTCART, "RouteFlow": ROUTEFLOW}
    rid, analysis = create_and_analyze(main_api(ctx), name, texts_map[name], "Asha (client)")
    cache[name] = {"rid": rid, "analysis": analysis, "text": texts_map[name]}
    return cache[name]


def db_query(ctx: dict[str, Any], sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    import sqlite3

    con = sqlite3.connect(ctx["db_path"])
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()
