"""Round 3 held-out evaluation runner (Improvement 2 + scope classification).

Usage (from backend/):

    python -m evaluations.run_round3_eval
    python -m evaluations.run_round3_eval --baseline-dir <path to pre-change checkout>
    python -m evaluations.run_round3_eval --raw-output <file>   # internal: emit raw predictions

The deterministic pipeline is used (LLM_PROVIDER=none, NLI_ENABLED=false) so
the numbers are reproducible. Every metric in the output JSON is computed from
the predictions produced in that run; nothing is hard-coded or estimated.

The pre-change baseline is obtained by exporting the Round 2 commit
(``git archive HEAD backend``) to a directory and passing ``--baseline-dir``.
The same runner is executed there in ``--raw-output`` mode and scored with the
same functions. Round 2 had no automatic reply/scope classifier, so scope
classification has no baseline column (reported as not applicable).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

os.environ["LLM_PROVIDER"] = "none"
os.environ["NLI_ENABLED"] = "false"
os.environ.setdefault("LLM_API_KEY", "")
os.environ.setdefault("LLM_BASE_URL", "")

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
DATASET = HERE / "datasets" / "multilingual_scope_eval.json"
RESULTS = HERE / "results"
RAW_FIELDS = (
    "id", "statement", "quote", "type", "status", "category", "start_char", "end_char",
    "actor", "action", "object", "actor_action", "condition", "exclusion", "polarity", "original_type",
)
SCOPE_CHANGE_CATEGORIES = ("added", "removed", "modified", "resolved", "conflict")
ACTOR_ALIASES = {"administrator": "admin", "shopper": "customer", "member": "user"}
ACTION_SYNONYMS = {
    "mark": {"mark", "record", "enter"},
    "upload": {"upload", "publish", "post", "share"},
    "view": {"view", "see", "check", "browse", "access", "download"},
    "manage": {"manage", "administer", "handle", "control", "oversee"},
    "create": {"create", "add", "make", "build", "develop"},
    "update": {"update", "edit", "modify"},
    "delete": {"delete", "remove"},
    "approve": {"approve", "verify", "confirm"},
    "pay": {"pay"},
    "login": {"login"},
    "register": {"register"},
}


# ---------------------------------------------------------------------------
# Raw prediction collection
# ---------------------------------------------------------------------------


def _trim_requirement(req: dict[str, Any]) -> dict[str, Any]:
    return {field: req.get(field) for field in RAW_FIELDS if req.get(field) not in (None, "", [], {})}


def _raw_analysis(analyze, text: str, title: str) -> dict[str, Any]:
    result = analyze(text, title, "Client")
    lang = result.get("language", {}) or {}
    return {
        "language": {
            "code": lang.get("code"),
            "primary": lang.get("primary"),
            "mixed_language": bool(lang.get("mixed_language")),
            "romanized": bool(lang.get("romanized")),
        },
        "requirements": [_trim_requirement(req) for req in result.get("requirements", [])],
        "has_conflict_finding": any(f.get("type") == "conflict" for f in result.get("findings", [])),
        "questions": [
            {"text": q.get("text"), "language": q.get("language"), "translated": q.get("translated")}
            for q in result.get("questions", [])
        ],
    }


def collect_raw(data: dict[str, Any], include_scope_diff: bool = True) -> dict[str, Any]:
    from app.services.pipeline import analyze

    raw: dict[str, Any] = {"briefs": {}, "scope": {}}
    for case in data["brief_cases"]:
        raw["briefs"][case["id"]] = _raw_analysis(analyze, case["text"], case["id"])
    if include_scope_diff:
        from app.services import scope_change

    for case in data["scope_cases"]:
        baseline = analyze(case["brief"], case["title"], "Client")
        reply = analyze(case["reply"], case["title"], "Client")
        entry: dict[str, Any] = {"reply": _raw_analysis(analyze, case["reply"], case["title"])}
        if include_scope_diff:
            items = scope_change.diff_against_baseline(
                {"requirements": baseline.get("requirements", [])}, reply, case["reply"]
            )
            entry["items"] = [
                {
                    "category": item.get("category"),
                    "area": item.get("area"),
                    "baseline_statement": item.get("baseline_statement"),
                    "proposed_statement": item.get("proposed_statement"),
                    "baseline_quote": item.get("baseline_quote"),
                    "proposed_quote": item.get("proposed_quote"),
                    "baseline_start_char": item.get("baseline_start_char"),
                    "baseline_end_char": item.get("baseline_end_char"),
                    "proposed_start_char": item.get("proposed_start_char"),
                    "proposed_end_char": item.get("proposed_end_char"),
                    "evidence": [
                        {
                            "side": e.get("side"),
                            "quote": e.get("quote"),
                            "start_char": e.get("start_char"),
                            "end_char": e.get("end_char"),
                        }
                        for e in item.get("evidence", [])
                    ],
                    "decidable": item.get("decidable"),
                    "decision": item.get("decision"),
                }
                for item in items
            ]
        raw["scope"][case["id"]] = entry
    return raw


# ---------------------------------------------------------------------------
# Metric helpers
# ---------------------------------------------------------------------------


def _prf(tp: int, fp: int, fn: int) -> dict[str, Any]:
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4),
    }


def _hit(needles: list[str] | tuple[str, ...], text: str) -> bool:
    lowered = (text or "").lower()
    return any(str(needle).lower() in lowered for needle in needles)


def _req_text(req: dict[str, Any]) -> str:
    return f"{req.get('statement') or ''} {req.get('quote') or ''}"


def _is_actor_duty(req: dict[str, Any]) -> bool:
    # Responsibilities (role summaries, actor->action duties) are scored by the
    # dedicated actor-to-action metric, not by the scope-extraction pool.
    return req.get("type") == "responsibility" or bool(req.get("actor_action"))


def _norm_actor(actor: str | None) -> str:
    value = (actor or "").strip().lower()
    value = ACTOR_ALIASES.get(value, value)
    return value.rstrip("s") if value.endswith("s") and value not in {"admin"} else value


def _actions_match(gold: str, pred: str) -> bool:
    gold_n, pred_n = (gold or "").lower(), (pred or "").lower()
    return gold_n == pred_n or pred_n in ACTION_SYNONYMS.get(gold_n, {gold_n})


def _map_language(code: Any, allowed: tuple[str, ...] = ("en", "hi", "mr", "mixed")) -> str:
    value = str(code or "und")
    return value if value in allowed else "other"


# ---------------------------------------------------------------------------
# Scoring: brief understanding
# ---------------------------------------------------------------------------


def _score_brief_case(case: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    gold = case["gold"]
    reqs = raw.get("requirements", [])
    pool = [
        req for req in reqs
        if req.get("status") != "missing"
        and not req.get("exclusion")
        and not _is_actor_duty(req)
    ]
    used: set[int] = set()
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    missed_gold: list[dict[str, Any]] = []
    for gold_item in gold.get("requirements", []):
        matched_index = None
        for index, req in enumerate(pool):
            if index in used:
                continue
            if _hit(gold_item["match"], _req_text(req)):
                matched_index = index
                break
        if matched_index is None:
            missed_gold.append({"id": gold_item["id"], "label": gold_item["label"],
                                "expected_type": gold_item["type"], "expected_status": gold_item["status"]})
        else:
            used.add(matched_index)
            pairs.append((gold_item, pool[matched_index]))
    extra_predicted = [
        {"statement": req.get("statement"), "type": req.get("type"), "status": req.get("status")}
        for index, req in enumerate(pool) if index not in used
    ]

    # Actor -> action pairs
    pred_actors = [
        req for req in reqs
        if req.get("actor") and req.get("action") and not req.get("exclusion") and req.get("status") != "missing"
    ]
    used_actor: set[int] = set()
    actor_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    missed_actors: list[dict[str, Any]] = []
    for gold_actor in gold.get("actors", []):
        match_index = None
        for index, req in enumerate(pred_actors):
            if index in used_actor:
                continue
            object_text = f"{req.get('object') or ''} {req.get('statement') or ''} {req.get('quote') or ''}"
            if (
                _norm_actor(req.get("actor")) == _norm_actor(gold_actor["actor"])
                and _actions_match(gold_actor["action"], req.get("action", ""))
                and _hit(gold_actor["match"], object_text)
            ):
                match_index = index
                break
        if match_index is None:
            missed_actors.append(gold_actor)
        else:
            used_actor.add(match_index)
            actor_pairs.append((gold_actor, pred_actors[match_index]))
    actor_extra = [
        {"actor": req.get("actor"), "action": req.get("action"), "object": req.get("object"),
         "statement": req.get("statement")}
        for index, req in enumerate(pred_actors) if index not in used_actor
    ]

    # Missing decisions
    pred_missing = [req for req in reqs if req.get("status") == "missing"]
    used_missing: set[int] = set()
    missing_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    missed_decisions: list[dict[str, Any]] = []
    for gold_missing in gold.get("missing", []):
        hit_index = None
        for index, req in enumerate(pred_missing):
            if index in used_missing:
                continue
            if _hit(gold_missing["match"], _req_text(req)):
                hit_index = index
                break
        if hit_index is None:
            missed_decisions.append(gold_missing)
        else:
            used_missing.add(hit_index)
            missing_pairs.append((gold_missing, pred_missing[hit_index]))
    missing_false_alarms = [
        {"statement": req.get("statement")}
        for index, req in enumerate(pred_missing) if index not in used_missing
    ]

    # Exclusions: a gold exclusion fails if any positive confirmed scope item matches it.
    exclusions = []
    for gold_exclusion in gold.get("exclusions", []):
        needles = gold_exclusion["match"]
        positives = [
            req for req in reqs
            if req.get("status") == "confirmed" and not req.get("exclusion") and _hit(needles, _req_text(req))
        ]
        explicit = [
            req for req in reqs
            if req.get("exclusion") and _hit(needles, _req_text(req))
        ]
        exclusions.append(
            {
                "label": gold_exclusion["label"],
                "kept_out_of_confirmed_scope": not positives,
                "explicit_exclusion_record": bool(explicit),
                "positive_leaks": [req.get("statement") for req in positives],
            }
        )

    # Conditions
    conditions = []
    for gold_condition in gold.get("conditions", []):
        needles = gold_condition["match"]
        found = any(
            req.get("status") != "missing"
            and _hit(needles, f"{req.get('condition') or ''} {_req_text(req)}")
            for req in reqs
        )
        conditions.append({"label": gold_condition["label"], "captured": found})

    # Evidence integrity over every quoted requirement
    text = case["text"]
    quotes = []
    for req in reqs:
        if req.get("status") == "missing":
            continue
        quote, start, end = req.get("quote"), req.get("start_char"), req.get("end_char")
        if not quote:
            quotes.append({"statement": req.get("statement"), "has_quote": False, "valid": False})
            continue
        valid = (
            isinstance(start, int) and isinstance(end, int)
            and 0 <= start < end <= len(text) and text[start:end] == quote
        )
        quotes.append({"statement": req.get("statement"), "has_quote": True, "valid": valid,
                       "quote": quote, "start_char": start, "end_char": end})

    mismatch_details: list[dict[str, Any]] = []
    type_matches = status_matches = 0
    for gold_item, req in pairs:
        gold_type = str(gold_item.get("type") or "unknown")
        gold_status = str(gold_item.get("status") or "unknown")
        pred_type = str(req.get("type") or "unknown")
        pred_status = str(req.get("status") or "unknown")
        type_match = gold_type == pred_type
        status_match = gold_status == pred_status
        type_matches += int(type_match)
        status_matches += int(status_match)
        if not (type_match and status_match):
            mismatch_details.append(
                {
                    "gold_id": gold_item.get("id"),
                    "gold_label": gold_item.get("label"),
                    "gold_type": gold_type,
                    "gold_status": gold_status,
                    "predicted_type": pred_type,
                    "predicted_status": pred_status,
                    "predicted_statement": req.get("statement"),
                    "type_match": type_match,
                    "status_match": status_match,
                }
            )
    aligned_pairs = len(pairs)
    mismatched_pairs = len(mismatch_details)
    exact_matches = aligned_pairs - mismatched_pairs
    # Canonical strict extraction counts: a topic-matched pair is a TP only
    # when both its type and its status equal the gold labels. Any mismatched
    # pair counts once as a false positive and once as a false negative, on top
    # of the unmatched predictions and unmatched gold items respectively.
    strict_tp = exact_matches
    strict_fp = len(extra_predicted) + mismatched_pairs
    strict_fn = len(missed_gold) + mismatched_pairs
    alignment = {
        "aligned_pairs": aligned_pairs,
        "exact_matches": exact_matches,
        "mismatched_pairs": mismatched_pairs,
        "type_matches": type_matches,
        "type_mismatches": aligned_pairs - type_matches,
        "status_matches": status_matches,
        "status_mismatches": aligned_pairs - status_matches,
        "unmatched_predictions": len(extra_predicted),
        "unmatched_gold": len(missed_gold),
        "gold_total": aligned_pairs + len(missed_gold),
        "predicted_total": aligned_pairs + len(extra_predicted),
    }

    conflict_expected = bool(gold.get("conflict_expected", False))
    conflict_predicted = bool(raw.get("has_conflict_finding", False))

    return {
        "id": case["id"],
        "language": case["language"],
        "predicted_language": raw.get("language", {}),
        "pairs": [(g["type"], g["status"], p.get("type"), p.get("status")) for g, p in pairs],
        "alignment": alignment,
        "mismatched_pairs": mismatch_details,
        "tp": strict_tp,
        "fp": strict_fp,
        "fn": strict_fn,
        "extra_predicted": extra_predicted,
        "missed_gold": missed_gold,
        "actor_tp": len(actor_pairs),
        "actor_fp": len(actor_extra),
        "actor_fn": len(missed_actors),
        "actor_extra": actor_extra,
        "actor_missed": [
            {"actor": a["actor"], "action": a["action"], "object": a.get("object"), "label": a["label"]}
            for a in missed_actors
        ],
        "missing_tp": len(missing_pairs),
        "missing_fp": len(missing_false_alarms),
        "missing_fn": len(missed_decisions),
        "missing_false_alarms": missing_false_alarms,
        "missing_missed": [m["label"] for m in missed_decisions],
        "exclusions": exclusions,
        "conditions": conditions,
        "quotes_total": len(quotes),
        "quotes_valid": sum(1 for q in quotes if q["valid"]),
        "quote_failures": [q for q in quotes if not q["valid"]],
        "conflict_expected": conflict_expected,
        "conflict_predicted": conflict_predicted,
        "questions": raw.get("questions", []),
    }


def score_briefs(cases: list[dict[str, Any]], raw_briefs: dict[str, Any]) -> dict[str, Any]:
    case_results = [_score_brief_case(case, raw_briefs.get(case["id"], {})) for case in cases]

    tp = sum(r["tp"] for r in case_results)
    fp = sum(r["fp"] for r in case_results)
    fn = sum(r["fn"] for r in case_results)

    # Alignment totals: subjects behind the strict canonical counts.
    alignment_keys = (
        "aligned_pairs", "exact_matches", "mismatched_pairs", "type_matches",
        "type_mismatches", "status_matches", "status_mismatches", "unmatched_predictions",
        "unmatched_gold", "gold_total", "predicted_total",
    )
    alignment = {
        key: sum(r["alignment"][key] for r in case_results) for key in alignment_keys
    }
    mismatch_details = [
        {"case": r["id"], **item}
        for r in case_results
        for item in r["mismatched_pairs"]
    ]

    # Separately labelled classification diagnostics on topic-aligned pairs.
    # These answer "when a requirement is aligned, how often is its type/status
    # right?" They are NOT the headline metric: headline extraction is strict
    # and requires both type and status to match. Each diagnostics table has its
    # own explicit arithmetic invariants below.
    status_types: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    type_types: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    status_confusion: dict[str, Counter] = defaultdict(Counter)
    type_confusion: dict[str, Counter] = defaultdict(Counter)
    for result in case_results:
        for gold_type, gold_status, pred_type, pred_status in result["pairs"]:
            pred_status = pred_status or "unknown"
            pred_type = pred_type or "unknown"
            status_confusion[gold_status][pred_status] += 1
            type_confusion[gold_type][pred_type] += 1
            for cls in {gold_status, pred_status}:
                if gold_status == cls and pred_status == cls:
                    status_types[cls]["tp"] += 1
                elif pred_status == cls and gold_status != cls:
                    status_types[cls]["fp"] += 1
                elif gold_status == cls and pred_status != cls:
                    status_types[cls]["fn"] += 1
            for cls in {gold_type, pred_type}:
                if gold_type == cls and pred_type == cls:
                    type_types[cls]["tp"] += 1
                elif pred_type == cls and gold_type != cls:
                    type_types[cls]["fp"] += 1
                elif gold_type == cls and pred_type != cls:
                    type_types[cls]["fn"] += 1
        for item in result["missed_gold"]:
            status_confusion[item["expected_status"]]["missed"] += 1
            type_confusion[item["expected_type"]]["missed"] += 1
            status_types[item["expected_status"]]["fn"] += 1
            type_types[item["expected_type"]]["fn"] += 1
        for item in result["extra_predicted"]:
            pred_status = item.get("status") or "unknown"
            pred_type = item.get("type") or "unknown"
            status_confusion["false_positive"][pred_status] += 1
            type_confusion["false_positive"][pred_type] += 1
            status_types[pred_status]["fp"] += 1
            type_types[pred_type]["fp"] += 1

    by_language: dict[str, dict[str, Any]] = {}
    for language in sorted({r["language"] for r in case_results}):
        rows = [r for r in case_results if r["language"] == language]
        by_language[language] = {
            "cases": len(rows),
            **_prf(sum(r["tp"] for r in rows), sum(r["fp"] for r in rows), sum(r["fn"] for r in rows)),
        }

    # Language detection (briefs)
    lang_confusion: dict[str, Counter] = defaultdict(Counter)
    for case, result in zip(cases, case_results):
        lang_confusion[case["language"]][_map_language(result["predicted_language"].get("code"))] += 1

    actor_tp = sum(r["actor_tp"] for r in case_results)
    actor_fp = sum(r["actor_fp"] for r in case_results)
    actor_fn = sum(r["actor_fn"] for r in case_results)
    missing_tp = sum(r["missing_tp"] for r in case_results)
    missing_fp = sum(r["missing_fp"] for r in case_results)
    missing_fn = sum(r["missing_fn"] for r in case_results)
    quotes_total = sum(r["quotes_total"] for r in case_results)
    quotes_valid = sum(r["quotes_valid"] for r in case_results)
    exclusions = [e for r in case_results for e in r["exclusions"]]
    conditions = [c for r in case_results for c in r["conditions"]]
    conflict_correct = sum(1 for r in case_results if r["conflict_expected"] == r["conflict_predicted"])

    def _matrix(rows: dict[str, Counter]) -> dict[str, dict[str, int]]:
        return {row: dict(sorted(cols.items())) for row, cols in sorted(rows.items())}

    def _sum_rows(rows: dict[str, dict[str, int]]) -> dict[str, int]:
        return {
            key: sum(row.get(key, 0) for row in rows.values())
            for key in ("tp", "fp", "fn")
        }

    by_type = {cls: _prf(**counts) for cls, counts in sorted(type_types.items())}
    by_status = {cls: _prf(**counts) for cls, counts in sorted(status_types.items())}
    by_type_totals = _sum_rows(by_type)
    by_status_totals = _sum_rows(by_status)
    headline = _prf(tp, fp, fn)

    # Arithmetic invariants, checked on every scoring run so the JSON can never
    # silently publish numbers that do not add up.
    invariant_checks = {
        "headline_prf_match_counts": all(
            [
                headline["precision"] == round(tp / (tp + fp), 4) if (tp + fp) else headline["precision"] == 0.0,
                headline["recall"] == round(tp / (tp + fn), 4) if (tp + fn) else headline["recall"] == 0.0,
                headline["f1"] == (
                    round(2 * tp / (2 * tp + fp + fn), 4) if (2 * tp + fp + fn) else 0.0
                ),
            ]
        ),
        "headline_tp_plus_fn_equals_gold_total": tp + fn == alignment["gold_total"],
        "headline_tp_plus_fp_equals_predicted_total": tp + fp == alignment["predicted_total"],
        "headline_tp_equals_aligned_exact_matches": tp == alignment["exact_matches"],
        "headline_fp_equals_unmatched_plus_mismatched": fp
        == alignment["unmatched_predictions"] + alignment["mismatched_pairs"],
        "headline_fn_equals_unmatched_plus_mismatched": fn
        == alignment["unmatched_gold"] + alignment["mismatched_pairs"],
        "aligned_pairs_equals_exact_plus_mismatched": alignment["aligned_pairs"]
        == alignment["exact_matches"] + alignment["mismatched_pairs"],
        "aligned_pairs_equals_unmatched_predicted_diff": alignment["predicted_total"]
        - alignment["unmatched_predictions"] == alignment["aligned_pairs"],
        "aligned_pairs_equals_unmatched_gold_diff": alignment["gold_total"]
        - alignment["unmatched_gold"] == alignment["aligned_pairs"],
        "mismatch_partition_type_status": alignment["mismatched_pairs"] == len(
            [item for item in mismatch_details if not item["type_match"] or not item["status_match"]]
        ),
        "type_alignment_partition": alignment["type_matches"] + alignment["type_mismatches"]
        == alignment["aligned_pairs"],
        "status_alignment_partition": alignment["status_matches"] + alignment["status_mismatches"]
        == alignment["aligned_pairs"],
        "by_language_sums_match_headline": all(
            sum(row.get(key, 0) for row in by_language.values()) == value
            for key, value in (("tp", tp), ("fp", fp), ("fn", fn))
        ),
        "by_type_diagnostics_sum_to_alignment": all(
            [
                by_type_totals["tp"] == alignment["type_matches"],
                by_type_totals["fp"] == alignment["unmatched_predictions"] + alignment["type_mismatches"],
                by_type_totals["fn"] == alignment["unmatched_gold"] + alignment["type_mismatches"],
            ]
        ),
        "by_status_diagnostics_sum_to_alignment": all(
            [
                by_status_totals["tp"] == alignment["status_matches"],
                by_status_totals["fp"] == alignment["unmatched_predictions"] + alignment["status_mismatches"],
                by_status_totals["fn"] == alignment["unmatched_gold"] + alignment["status_mismatches"],
            ]
        ),
        "confusion_matrix_totals_reconcile": (
            sum(sum(cols.values()) for cols in type_confusion.values())
            == alignment["gold_total"] + alignment["unmatched_predictions"]
            and sum(sum(cols.values()) for cols in status_confusion.values())
            == alignment["gold_total"] + alignment["unmatched_predictions"]
        ),
    }
    if not all(invariant_checks.values()):
        failed = [name for name, ok in invariant_checks.items() if not ok]
        raise AssertionError(f"Extraction metric invariants failed: {failed}")

    extraction = {
        "semantics": (
            "Strict extraction: a topic-matched gold/prediction pair is a true positive only when "
            "BOTH requirement type and status equal the gold labels. A mismatched pair counts once as "
            "a false positive and once as a false negative (in addition to unmatched predictions and "
            "unmatched gold items). Precision, recall and F1 are computed only from these counts; "
            "a zero denominator yields 0.0."
        ),
        **headline,
        "false_positives": fp,
        "false_negatives": fn,
        "by_language": by_language,
        "alignment": alignment,
        "mismatched_pairs": mismatch_details,
        "classification_diagnostics": {
            "semantics": (
                "Diagnostics only, not the headline metric. Computed on the same topic-aligned pairs: "
                "a class gets a true positive when the gold label equals the predicted label, a false "
                "positive when a different gold label was predicted as this class (or the prediction "
                "was unmatched), and a false negative when a gold item of this class was predicted as "
                "another class (or missed). Sums therefore reconcile with the alignment totals, not "
                "with the strict headline TP/FP/FN."
            ),
            "by_type": by_type,
            "by_status": by_status,
            "by_type_totals": by_type_totals,
            "by_status_totals": by_status_totals,
            "type_confusion_matrix": _matrix(type_confusion),
            "status_confusion_matrix": _matrix(status_confusion),
        },
        "invariants": {
            "checks": invariant_checks,
            "all_passed": all(invariant_checks.values()),
        },
    }

    return {
        "cases": len(case_results),
        "extraction": extraction,
        "actor_to_action": {
            **_prf(actor_tp, actor_fp, actor_fn),
            "accuracy_recall": round(actor_tp / (actor_tp + actor_fn), 4) if (actor_tp + actor_fn) else 0.0,
        },
        "missing_decisions": {
            **_prf(missing_tp, missing_fp, missing_fn),
            "false_alarms": missing_fp,
            "missed": missing_fn,
        },
        "exclusions": {
            "gold_total": len(exclusions),
            "kept_out_of_confirmed_scope": sum(1 for e in exclusions if e["kept_out_of_confirmed_scope"]),
            "explicit_exclusion_record": sum(1 for e in exclusions if e["explicit_exclusion_record"]),
            "negated_as_confirmed_errors": sum(1 for e in exclusions if not e["kept_out_of_confirmed_scope"]),
            "digits": exclusions,
            "details": exclusions,
        },
        "conditions": {
            "gold_total": len(conditions),
            "captured": sum(1 for c in conditions if c["captured"]),
            "recall": round(sum(1 for c in conditions if c["captured"]) / len(conditions), 4) if conditions else 0.0,
            "details": conditions,
        },
        "evidence_integrity": {
            "quoted_requirements": quotes_total,
            "exact_quote_and_offset_matches": quotes_valid,
            "match_rate": round(quotes_valid / quotes_total, 4) if quotes_total else 0.0,
        },
        "language_detection": {
            "accuracy": round(
                sum(1 for case, r in zip(cases, case_results)
                    if _map_language(r["predicted_language"].get("code")) == case["language"]) / len(cases), 4
            ) if cases else 0.0,
            "confusion_matrix": _matrix(lang_confusion),
        },
        "conflicts": {
            "cases": len(case_results),
            "correct": conflict_correct,
            "accuracy": round(conflict_correct / len(case_results), 4) if case_results else 0.0,
        },
        "per_case": [
            {key: value for key, value in r.items() if key not in {"pairs"}}
            for r in case_results
        ],
    }


# ---------------------------------------------------------------------------
# Scoring: scope-change classification
# ---------------------------------------------------------------------------


def _scope_candidate(item: dict[str, Any]) -> str:
    return " ".join(
        str(item.get(key) or "")
        for key in ("baseline_statement", "proposed_statement", "baseline_quote", "proposed_quote")
    ).lower()


def score_scope_cases(cases: list[dict[str, Any]], raw_scope: dict[str, Any]) -> dict[str, Any]:
    case_results = []
    category_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    confusion: dict[str, Counter] = defaultdict(Counter)
    language_rows: list[dict[str, Any]] = []
    quote_total = quote_valid = 0
    quote_failures: list[dict[str, Any]] = []
    total_tp = total_fp = total_fn = 0

    for case in cases:
        entry = raw_scope.get(case["id"], {})
        items = entry.get("items", [])
        changes = [item for item in items if item.get("category") in SCOPE_CHANGE_CATEGORIES]
        used: set[int] = set()
        gold_rows: list[dict[str, Any]] = []
        for gold_change in case["gold_changes"]:
            needle = gold_change["match"]
            matching = [i for i, item in enumerate(changes) if _hit(needle, _scope_candidate(item))]
            chosen = next((i for i in matching if changes[i]["category"] == gold_change["category"]), None)
            if chosen is None and matching:
                chosen = matching[0]
            if chosen is None:
                predicted = "missed"
            else:
                used.add(chosen)
                predicted = changes[chosen]["category"]
            gold_rows.append(
                {
                    "label": gold_change["label"],
                    "expected": gold_change["category"],
                    "predicted": predicted,
                    "needle": needle,
                }
            )
            confusion[gold_change["category"]][predicted] += 1
        extra = [
            {"category": item["category"], "statement": item.get("proposed_statement") or item.get("baseline_statement")}
            for index, item in enumerate(changes) if index not in used
        ]
        for item in extra:
            confusion["false_positive"][item["category"]] += 1

        for gold_row in gold_rows:
            expected, predicted = gold_row["expected"], gold_row["predicted"]
            for cls in {expected, predicted} - {"missed"}:
                if expected == cls and predicted == cls:
                    category_counts[cls]["tp"] += 1
                elif predicted == cls and expected != cls:
                    category_counts[cls]["fp"] += 1
                elif expected == cls and predicted != cls:
                    category_counts[cls]["fn"] += 1
                if cls == "missed":
                    continue
        for item in extra:
            category_counts[item["category"]]["fp"] += 1

        # Evidence/offset integrity for the reply and baseline texts.
        case_quotes = case_valid = 0
        for item in items:
            checks: list[tuple[str, str, Any, Any]] = []
            if item.get("proposed_quote"):
                checks.append(("reply", item["proposed_quote"], item.get("proposed_start_char"), item.get("proposed_end_char")))
            if item.get("baseline_quote"):
                checks.append(("baseline", item["baseline_quote"], item.get("baseline_start_char"), item.get("baseline_end_char")))
            for evidence in item.get("evidence", []):
                if evidence.get("quote"):
                    checks.append((evidence.get("side"), evidence["quote"], evidence.get("start_char"), evidence.get("end_char")))
            for side, quote, start, end in checks:
                text = case["reply"] if side == "reply" else case["brief"]
                case_quotes += 1
                valid = (
                    isinstance(start, int) and isinstance(end, int)
                    and 0 <= start < end <= len(text) and text[start:end] == quote
                )
                if valid:
                    case_valid += 1
                else:
                    quote_failures.append(
                        {"case": case["id"], "side": side, "quote": quote, "start_char": start, "end_char": end}
                    )
        quote_total += case_quotes
        quote_valid += case_valid

        reply_lang = entry.get("reply", {}).get("language", {}).get("code")
        language_rows.append({"language": case["language"], "predicted": _map_language(reply_lang)})
        tp = sum(1 for row in gold_rows if row["expected"] == row["predicted"])
        total_tp += tp
        total_fp += len(extra) + sum(1 for row in gold_rows if row["predicted"] != "missed" and row["predicted"] != row["expected"])
        total_fn += sum(1 for row in gold_rows if row["predicted"] != row["expected"])
        case_results.append(
            {
                "id": case["id"],
                "language": case["language"],
                "reply_language": entry.get("reply", {}).get("language", {}),
                "gold": gold_rows,
                "extra_predicted": extra,
                "all_items": [
                    {"category": item.get("category"), "baseline": item.get("baseline_statement"),
                     "proposed": item.get("proposed_statement")}
                    for item in items
                ],
                "evidence_quotes_total": case_quotes,
                "evidence_quotes_valid": case_valid,
            }
        )

    lang_confusion: dict[str, Counter] = defaultdict(Counter)
    for row in language_rows:
        lang_confusion[row["language"]][row["predicted"]] += 1

    def _matrix(rows: dict[str, Counter]) -> dict[str, dict[str, int]]:
        return {row: dict(sorted(cols.items())) for row, cols in sorted(rows.items())}

    return {
        "cases": len(case_results),
        "classification": {
            **_prf(total_tp, total_fp, total_fn),
            "by_category": {cls: _prf(**counts) for cls, counts in sorted(category_counts.items())},
            "confusion_matrix": _matrix(confusion),
        },
        "evidence_integrity": {
            "quotes_checked": quote_total,
            "exact_quote_and_offset_matches": quote_valid,
            "match_rate": round(quote_valid / quote_total, 4) if quote_total else 0.0,
            "failures": quote_failures[:30],
        },
        "reply_language_detection": {
            "accuracy": round(
                sum(1 for row in language_rows if row["language"] == row["predicted"]) / len(language_rows), 4
            ) if language_rows else 0.0,
            "confusion_matrix": _matrix(lang_confusion),
        },
        "per_case": case_results,
    }


# ---------------------------------------------------------------------------
# Baseline (pre-change Round 2 code) execution
# ---------------------------------------------------------------------------


def run_baseline_raw(baseline_dir: Path, dataset_path: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        out_path = Path(tmp) / "baseline_raw.json"
        # Run a copy of this runner from an empty temp directory with the
        # baseline tree on PYTHONPATH, so ``import app`` resolves to the
        # pre-change code and never to the current working tree.
        runner_copy = Path(tmp) / "_round3_baseline_runner.py"
        shutil.copyfile(Path(__file__).resolve(), runner_copy)
        env = dict(os.environ)
        env.update(
            {
                "LLM_PROVIDER": "none",
                "NLI_ENABLED": "false",
                "LLM_API_KEY": "",
                "LLM_BASE_URL": "",
                "OPENAI_API_KEY": "",
                "PYTHONPATH": str(baseline_dir),
                "PYTHONIOENCODING": "utf-8",
            }
        )
        env.pop("DATABASE_URL", None)
        completed = subprocess.run(
            [
                sys.executable, str(runner_copy),
                "--dataset", str(dataset_path), "--raw-output", str(out_path),
            ],
            cwd=str(baseline_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=900,
            encoding="utf-8",
            errors="replace",
        )
        if completed.returncode != 0 or not out_path.exists():
            raise RuntimeError(
                f"Baseline run failed ({completed.returncode}): {completed.stderr[-2000:]}"
            )
        return json.loads(out_path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def _digest(path: Path) -> str:
    # Hash canonical LF bytes so Windows CRLF checkouts produce the same digest
    # as Linux checkouts and CI.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--baseline-dir", type=Path, default=None)
    parser.add_argument("--raw-output", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=RESULTS / "round3_eval_results.json")
    args = parser.parse_args()

    data = json.loads(args.dataset.read_text(encoding="utf-8"))
    if args.raw_output is not None:
        raw = collect_raw(data, include_scope_diff=False)
        args.raw_output.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
        return

    raw = collect_raw(data, include_scope_diff=True)
    brief_metrics = score_briefs(data["brief_cases"], raw["briefs"])
    scope_metrics = score_scope_cases(data["scope_cases"], raw["scope"])

    # Combined language detection across briefs + scope replies.
    combined_confusion: dict[str, Counter] = defaultdict(Counter)
    combined_total = combined_correct = 0
    for source, id_key in ((raw["briefs"], None), (raw["scope"], None)):
        for case in data["brief_cases"] if source is raw["briefs"] else data["scope_cases"]:
            predicted = source[case["id"]].get("language", {}).get("code") if source is raw["briefs"] else source[case["id"]].get("reply", {}).get("language", {}).get("code")
            mapped = _map_language(predicted)
            combined_confusion[case["language"]][mapped] += 1
            combined_total += 1
            combined_correct += int(mapped == case["language"])
    language_combined = {
        "cases": combined_total,
        "accuracy": round(combined_correct / combined_total, 4) if combined_total else 0.0,
        "confusion_matrix": {k: dict(sorted(v.items())) for k, v in sorted(combined_confusion.items())},
    }

    results: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset_version": data["dataset_version"],
        "dataset_file": str(args.dataset),
        "dataset_sha256": _digest(args.dataset),
        "mode": "deterministic (LLM_PROVIDER=none, NLI_ENABLED=false)",
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
        "counts": {
            "brief_cases": len(data["brief_cases"]),
            "scope_cases": len(data["scope_cases"]),
            "gold_requirements": sum(len(c["gold"]["requirements"]) for c in data["brief_cases"]),
            "gold_actor_pairs": sum(len(c["gold"]["actors"]) for c in data["brief_cases"]),
            "gold_missing_decisions": sum(len(c["gold"]["missing"]) for c in data["brief_cases"]),
            "gold_exclusions": sum(len(c["gold"]["exclusions"]) for c in data["brief_cases"]),
            "gold_conditions": sum(len(c["gold"]["conditions"]) for c in data["brief_cases"]),
            "gold_scope_changes": sum(len(c["gold_changes"]) for c in data["scope_cases"]),
        },
        "pipeline": {
            "language_detection": language_combined,
            "briefs": brief_metrics,
            "scope_changes": scope_metrics,
        },
        "comparison": {"baseline_available": False},
        "evaluation_design": {
            "extraction_pool": "Non-missing, non-exclusion, non-responsibility requirements (project types, features, deliverables, dates, constraints, acceptance criteria). Responsibilities and actor duties are scored separately by the actor-to-action metric.",
            "matching": "Greedy one-to-one topic match: a gold item matches the first unused predicted item whose statement or quote contains any gold match key. Strict extraction then requires predicted type AND status to equal the gold labels; a mismatched pair is one FP and one FN. Type/status classification tables are diagnostics on aligned pairs with their own invariants.",
            "scope_matching": "A gold scope change matches a predicted change item when any key appears in baseline/proposed statement or quote; the item with the expected category is preferred.",
            "baseline": "Round 2 code exported from git HEAD and run on the same brief and reply inputs. Round 2 had no automatic reply/scope classifier, so scope classification has no baseline column.",
        },
    }

    if args.baseline_dir is not None:
        baseline_raw = run_baseline_raw(args.baseline_dir, args.dataset)
        baseline_briefs = score_briefs(data["brief_cases"], baseline_raw["briefs"])
        baseline_lang_confusion: dict[str, Counter] = defaultdict(Counter)
        for case in data["brief_cases"]:
            code = baseline_raw["briefs"].get(case["id"], {}).get("language", {}).get("code")
            baseline_lang_confusion[case["language"]][_map_language(code)] += 1
        results["comparison"] = {
            "baseline_available": True,
            "baseline_source": "git HEAD (Round 2) exported tree executed with --raw-output",
            "baseline_scope_classification": "not applicable: Round 2 had no automatic reply/scope classifier",
            "baseline": {
                "language_detection": {
                    "accuracy": baseline_briefs["language_detection"]["accuracy"],
                    "confusion_matrix": {k: dict(sorted(v.items())) for k, v in sorted(baseline_lang_confusion.items())},
                },
                "extraction": {
                    key: baseline_briefs["extraction"][key]
                    for key in (
                        "tp", "fp", "fn", "precision", "recall", "f1", "by_language",
                        "alignment", "mismatched_pairs", "classification_diagnostics",
                        "invariants", "semantics",
                    )
                },
                "actor_to_action": baseline_briefs["actor_to_action"],
                "missing_decisions": baseline_briefs["missing_decisions"],
                "exclusions": baseline_briefs["exclusions"],
                "conditions": baseline_briefs["conditions"],
                "evidence_integrity": baseline_briefs["evidence_integrity"],
                "conflicts": baseline_briefs["conflicts"],
                "per_case": baseline_briefs["per_case"],
            },
            "updated": {
                "language_detection": language_combined,
                "extraction": {
                    key: brief_metrics["extraction"][key]
                    for key in (
                        "tp", "fp", "fn", "precision", "recall", "f1", "by_language",
                        "alignment", "mismatched_pairs", "classification_diagnostics",
                        "invariants", "semantics",
                    )
                },
                "actor_to_action": brief_metrics["actor_to_action"],
                "missing_decisions": brief_metrics["missing_decisions"],
                "exclusions": brief_metrics["exclusions"],
                "conditions": brief_metrics["conditions"],
                "evidence_integrity": brief_metrics["evidence_integrity"],
                "conflicts": brief_metrics["conflicts"],
            },
        }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        "output": str(args.output),
        "counts": results["counts"],
        "language_detection": language_combined,
        "extraction": {k: brief_metrics["extraction"][k] for k in ("tp", "fp", "fn", "precision", "recall", "f1")},
        "actor_to_action": brief_metrics["actor_to_action"],
        "missing_decisions": brief_metrics["missing_decisions"],
        "exclusions": {k: brief_metrics["exclusions"][k] for k in ("gold_total", "kept_out_of_confirmed_scope", "explicit_exclusion_record", "negated_as_confirmed_errors")},
        "conditions": {k: brief_metrics["conditions"][k] for k in ("gold_total", "captured", "recall")},
        "evidence_integrity": brief_metrics["evidence_integrity"],
        "conflicts": brief_metrics["conflicts"],
        "scope_classification": {k: scope_metrics["classification"][k] for k in ("tp", "fp", "fn", "precision", "recall", "f1")},
        "scope_evidence": {k: scope_metrics["evidence_integrity"][k] for k in ("quotes_checked", "exact_quote_and_offset_matches", "match_rate")},
        "reply_language_detection": {"accuracy": scope_metrics["reply_language_detection"]["accuracy"]},
        "baseline_available": bool(results["comparison"].get("baseline_available")),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
