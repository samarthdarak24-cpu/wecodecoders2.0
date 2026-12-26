"""Live end-to-end checks for the Round 3 DOCX specification.

Starts its OWN temporary BriefReady server (fresh SQLite database, temporary
secret key, generated-projects and export folders, deterministic engine, NLI
disabled) and exercises the real HTTP API. Oracles live in the harness modules
and come from the specification document, never from application code.

Run from ``briefready/backend``:

    python -m evaluations.run_e2e_spec_checks

Results are written to
  backend/evaluations/results/round3_e2e_live_results.json
and copied to
  ../artifacts/e2e/traces/round3_live_api_results.json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from evaluations.e2e_harness import common  # noqa: E402
from evaluations.e2e_harness.common import (  # noqa: E402
    ARTIFACTS,
    RESULTS_DIR,
    RUN_ID,
    RUN_STAMP,
    TEMP_BASE,
    TRACES,
    Server,
    main_api,
    push,
    run_check,
)
from evaluations.e2e_harness.core_checks import (  # noqa: E402
    register_core_checks,
    scenario_check_items,
)
from evaluations.e2e_harness.scope_checks import scope_suite  # noqa: E402
from evaluations.e2e_harness.security_checks import (  # noqa: E402
    auth_suite,
    j_suite,
    workspace_suite,
)
from evaluations.e2e_harness.studio_checks import studio_suite  # noqa: E402


def _git_head() -> dict[str, Any]:
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(REPO), capture_output=True, text=True, timeout=10).stdout.strip()
        status = subprocess.run(["git", "status", "--porcelain"], cwd=str(REPO), capture_output=True, text=True, timeout=10).stdout
        return {"commit": head or None, "dirty": bool(status.strip()), "changed_files": len([l for l in status.splitlines() if l.strip()])}
    except Exception as exc:  # noqa: BLE001
        return {"commit": None, "error": str(exc)}


def _environment() -> dict[str, Any]:
    node = ""
    try:
        node = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:  # noqa: BLE001
        pass
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "node": node,
        "cwd": str(Path.cwd()),
        "run_id": RUN_ID,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "git": _git_head(),
    }


def _summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    groups: dict[str, dict[str, int]] = {}
    for record in results:
        status = record["status"]
        counts[status] = counts.get(status, 0) + 1
        grp = record.get("group") or "OTHER"
        groups.setdefault(grp, {})
        groups[grp][status] = groups[grp].get(status, 0) + 1
    return {
        "total": len(results),
        "by_status": counts,
        "by_group": groups,
        "pass_rate_strict": round(counts.get("PASS", 0) / len(results), 4) if results else 0.0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep-temp", action="store_true", help="keep the temporary run folder after completion")
    parser.add_argument("--out", default="", help="override output JSON path")
    args = parser.parse_args()

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    TRACES.mkdir(parents=True, exist_ok=True)
    root = TEMP_BASE / f"briefready_e2e_{RUN_STAMP}_{uuid.uuid4().hex[:6]}"
    root.mkdir(parents=True, exist_ok=True)
    server = Server(root)
    env = _environment()
    ctx: dict[str, Any] = {
        "run_id": RUN_ID,
        "root": str(root),
        "base": server.base,
        "db_path": str(server.db_path),
        "server": server,
        "repo": str(REPO),
        "results": [],
        "env": env,
    }
    started = time.perf_counter()
    fatal = ""
    print(f"[run] {RUN_ID}  temp root: {root}", flush=True)
    print(f"[run] backend: {server.base}  db: {server.db_path}", flush=True)

    try:
        server.start()
        print(f"[run] server healthy at {server.base}", flush=True)
        main_api(ctx)
        register_core_checks(ctx)
        for cid, title, group, fn in scenario_check_items():
            run_check(ctx, cid, title, group, fn)

        # Studio flow runs before J3/J4 because they inspect its artifacts.
        try:
            studio_suite(ctx)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            print(f"[run] studio suite aborted: {exc}", flush=True)
            ctx["studio_abort"] = f"{type(exc).__name__}: {exc}"

        try:
            scope_suite(ctx)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            print(f"[run] scope suite aborted: {exc}", flush=True)
            ctx["scope_abort"] = f"{type(exc).__name__}: {exc}"

        try:
            auth_suite(ctx)
            workspace_suite(ctx)
            j_suite(ctx)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            print(f"[run] security suite aborted: {exc}", flush=True)
            ctx["security_abort"] = f"{type(exc).__name__}: {exc}"
    except Exception as exc:  # noqa: BLE001
        fatal = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    finally:
        # Stop any preview that is still alive before shutting the server down.
        try:
            studio = ctx.get("studio") or {}
            if studio.get("rid"):
                main_api(ctx).post(f"/api/projects/{studio['rid']}/preview/stop")
        except Exception:  # noqa: BLE001
            pass
        for api in ctx.get("cleanup_apis", []):
            try:
                api.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            main_api(ctx).close()
        except Exception:  # noqa: BLE001
            pass
        log_tail = server.log_tail(4000)
        server.stop()

    results = ctx["results"]
    finished = datetime.now(timezone.utc).isoformat()
    summary = _summary(results)
    payload = {
        "run_id": RUN_ID,
        "generated_at": finished,
        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        "environment": env,
        "server": {
            "base_url": server.base,
            "temp_root": str(root),
            "database": "sqlite (temporary: " + str(server.db_path) + ")",
            "llm_provider": "none",
            "nli_enabled": False,
            "seeded_demo_accounts": True,
            "log_tail": log_tail[-2500:],
        },
        "fatal_error": fatal or None,
        "suite_aborts": {k: ctx[k] for k in ("studio_abort", "scope_abort", "security_abort") if k in ctx},
        "summary": summary,
        "results": results,
    }
    out_path = Path(args.out) if args.out else RESULTS_DIR / "round3_e2e_live_results.json"
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    trace_path = TRACES / "round3_live_api_results.json"
    shutil.copyfile(out_path, trace_path)
    (TRACES / f"round3_live_api_summary_{RUN_STAMP}.json").write_text(
        json.dumps({k: payload[k] for k in ("run_id", "generated_at", "duration_ms", "environment", "summary", "fatal_error", "suite_aborts")}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print("\n===== SUMMARY =====", flush=True)
    print(json.dumps({"run_id": RUN_ID, "total": summary["total"], "by_status": summary["by_status"], "by_group": summary["by_group"]}, indent=2), flush=True)
    failures = [r for r in results if r["status"] == "FAIL"]
    if failures:
        print("\nFAIL records:", flush=True)
        for r in failures:
            print(f"  {r['id']}: {r['failures'][:4]}", flush=True)
    partials = [r for r in results if r["status"] == "PARTIAL"]
    if partials:
        print("\nPARTIAL records:", flush=True)
        for r in partials:
            print(f"  {r['id']}: failures={r['failures'][:3]} note={r['notes'][:160]}", flush=True)
    print(f"\n[run] results: {out_path}", flush=True)
    print(f"[run] trace:   {trace_path}", flush=True)
    print(f"[run] temp:    {root}", flush=True)

    if fatal:
        return 2
    if not args.keep_temp:
        try:
            shutil.rmtree(root, ignore_errors=True)
            print(f"[run] removed temp root {root}", flush=True)
        except Exception:  # noqa: BLE001
            pass
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
