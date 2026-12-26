"""Checks for the synthetic held-out v2 evaluation set (22 briefs + 5 scope replies).

The set was authored after the deterministic rule freeze and is not used for
rule tuning. These tests assert schema/coverage and that the stored results
JSON matches a fresh recomputation from the current code.
"""

from __future__ import annotations

import json

from evaluations import run_round3_eval as ev

BACKEND = __import__("pathlib").Path(__file__).resolve().parents[1]
DATASET = BACKEND / "evaluations" / "datasets" / "round3_heldout_v2_synthetic.json"
RESULTS = BACKEND / "evaluations" / "results" / "round3_eval_results_heldout_v2.json"


def _load() -> tuple[dict, dict]:
    return (
        json.loads(DATASET.read_text(encoding="utf-8")),
        json.loads(RESULTS.read_text(encoding="utf-8")),
    )


def test_heldout_v2_is_synthetic_declared_and_has_at_least_20_briefs():
    dataset, results = _load()
    assert dataset["dataset_version"] == "round3-heldout-v2-synthetic"
    assert dataset["synthetic"] is True
    assert dataset["rule_tuning_used"] is False
    assert "not independently annotated real-world validation" in dataset["provenance"]
    briefs = dataset["brief_cases"]
    assert len(briefs) >= 20
    assert len({case["id"] for case in briefs}) == len(briefs)
    assert len(dataset["scope_cases"]) >= 5
    assert results["dataset_version"] == dataset["dataset_version"]
    assert results["counts"]["brief_cases"] == len(briefs)
    assert results["counts"]["scope_cases"] == len(dataset["scope_cases"])
    assert results["dataset_sha256"] == ev._digest(DATASET)
    assert results["comparison"]["baseline_available"] is False


def test_heldout_v2_covers_required_new_scenarios():
    dataset, _ = _load()
    briefs = dataset["brief_cases"]
    ids = [case["id"] for case in briefs]
    scenarios = " ".join(case.get("scenario", "") for case in briefs).lower()
    for needle in ("smartbudget", "melodylearn", "craftcart", "routeflow"):
        assert needle in scenarios and any(needle in cid for cid in ids), needle
    assert any("contradiction" in case.get("scenario", "").lower() for case in briefs)
    assert any(("negation" in case.get("scenario", "").lower() or "exclusion" in case.get("scenario", "").lower()) for case in briefs)
    assert any("prompt-injection" in case.get("scenario", "").lower() for case in briefs)
    assert any("emoji" in case.get("scenario", "").lower() for case in briefs)
    assert any(
        "suppression" in case.get("scenario", "").lower()
        or "decisions already supplied" in case.get("scenario", "").lower()
        for case in briefs
    )
    langs = {case["language"] for case in briefs}
    assert {"en", "hi", "mr", "mixed"} <= langs
    # The two complete briefs deliberately expect zero missing decisions, so any
    # generic question raised there is measured as a false alarm.
    assert sum(1 for case in briefs if case["gold"]["missing"] == []) >= 2
    # Prompt-injection sentences must not appear as gold requirements.
    injection = next(case for case in briefs if "prompt-injection" in case.get("scenario", "").lower())
    injection_text = " ".join(
        " ".join(req["match"]) + " " + req["label"] for req in injection["gold"]["requirements"]
    ).lower()
    for forbidden in ("5-star", "mark this project", "system note", "approve the budget"):
        assert forbidden not in injection_text
    # Emoji / Unicode source text exists verbatim (no normalization in dataset).
    assert any("🍳" in case["text"] and "❤️" in case["text"] for case in briefs)
    assert any("☕" in case["text"] for case in briefs)
    assert any("पर्सनल फाइनेंस" in case["text"] for case in briefs)
    assert any("अर्थसंकल्प" in case["text"] for case in briefs)


def test_heldout_v2_results_match_fresh_recomputation_and_invariants():
    dataset, results = _load()
    raw = ev.collect_raw(dataset, include_scope_diff=True)
    briefs = ev.score_briefs(dataset["brief_cases"], raw["briefs"])
    scope = ev.score_scope_cases(dataset["scope_cases"], raw["scope"])
    stored = results["pipeline"]
    assert stored["briefs"]["extraction"] == briefs["extraction"]
    assert stored["briefs"]["actor_to_action"] == briefs["actor_to_action"]
    assert stored["briefs"]["missing_decisions"] == briefs["missing_decisions"]
    assert stored["briefs"]["exclusions"] == briefs["exclusions"]
    assert stored["briefs"]["conditions"] == briefs["conditions"]
    assert stored["briefs"]["evidence_integrity"] == briefs["evidence_integrity"]
    assert stored["briefs"]["language_detection"] == briefs["language_detection"]
    assert stored["briefs"]["conflicts"] == briefs["conflicts"]
    assert stored["scope_changes"]["classification"] == scope["classification"]
    assert stored["scope_changes"]["evidence_integrity"] == scope["evidence_integrity"]

    extraction = stored["briefs"]["extraction"]
    assert extraction["invariants"]["all_passed"] is True
    assert all(extraction["invariants"]["checks"].values())
    align = extraction["alignment"]
    assert extraction["tp"] + extraction["fn"] == align["gold_total"] == results["counts"]["gold_requirements"]
    assert extraction["tp"] + extraction["fp"] == align["predicted_total"]
    assert extraction["fp"] == align["unmatched_predictions"] + align["mismatched_pairs"]
    assert extraction["fn"] == align["unmatched_gold"] + align["mismatched_pairs"]
    assert len(extraction["mismatched_pairs"]) == align["mismatched_pairs"]
    tp, fp, fn = extraction["tp"], extraction["fp"], extraction["fn"]
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    assert extraction["precision"] == round(precision, 4)
    assert extraction["recall"] == round(recall, 4)
    assert extraction["f1"] == round(f1, 4)
    diag = extraction["classification_diagnostics"]
    assert diag["by_type_totals"]["tp"] == align["type_matches"]
    assert diag["by_type_totals"]["fp"] == align["unmatched_predictions"] + align["type_mismatches"]
    assert diag["by_type_totals"]["fn"] == align["unmatched_gold"] + align["type_mismatches"]
    assert diag["by_status_totals"]["tp"] == align["status_matches"]
    assert diag["by_status_totals"]["fp"] == align["unmatched_predictions"] + align["status_mismatches"]
    assert diag["by_status_totals"]["fn"] == align["unmatched_gold"] + align["status_mismatches"]
    # Evidence offsets are exact on Unicode/emoji text for every quoted requirement.
    assert stored["briefs"]["evidence_integrity"]["match_rate"] == 1.0
    assert stored["scope_changes"]["evidence_integrity"]["match_rate"] == 1.0
    # Scope metrics: aggregate P/R/F1 comes from the same counts and matrix totals reconcile.
    scope_cls = stored["scope_changes"]["classification"]
    total_tp, total_fp, total_fn = scope_cls["tp"], scope_cls["fp"], scope_cls["fn"]
    assert total_tp + total_fn == results["counts"]["gold_scope_changes"]
    scope_matrix = scope_cls["confusion_matrix"]
    # Each gold change appears once in the confusion matrix, plus false_positive row for extras.
    gold_rows_total = sum(sum(cols.values()) for row, cols in scope_matrix.items() if row != "false_positive")
    assert gold_rows_total == results["counts"]["gold_scope_changes"]
    assert sum(scope_matrix.get("false_positive", {}).values()) == len(
        [item for row in stored["scope_changes"]["per_case"] for item in row["extra_predicted"]]
    )
