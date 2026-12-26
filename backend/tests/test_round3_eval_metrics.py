"""Regression tests for the canonical (strict) Round 3 extraction metric.

The original scorer reported headline TP/FP/FN from topic alignment while the
per-type/per-status tables used multiclass classification accounting, so the
headline could show FP=0 / FN=0 while the diagnostics showed errors. The
canonical scorer now reports strict counts (type AND status must both match),
keeps classification tables as separately labelled diagnostics, and checks
arithmetic invariants on every run.
"""

from __future__ import annotations

from evaluations import run_round3_eval as ev


def _gold(req_id: str, label: str, req_type: str, req_status: str, needle: str) -> dict:
    return {
        "id": req_id,
        "label": label,
        "type": req_type,
        "status": req_status,
        "match": [needle],
    }


def _case() -> dict:
    return {
        "id": "synthetic-strict-1",
        "language": "en",
        "text": "Export a PDF report and build an admin dashboard.",
        "gold": {
            "requirements": [
                _gold("g1", "PDF export", "feature", "confirmed", "export a pdf"),
                _gold("g2", "Admin dashboard", "deliverable", "confirmed", "admin dashboard"),
            ],
            "actors": [],
            "missing": [],
            "exclusions": [],
            "conditions": [],
            "conflict_expected": False,
        },
    }


def _raw() -> dict:
    quote_one = "Export a PDF report"
    return {
        "synthetic-strict-1": {
            "language": {"code": "en", "primary": "en", "mixed_language": False, "romanized": False},
            "requirements": [
                # Topic matches g1 but the type is wrong (deliverable vs feature).
                {
                    "statement": "Export a PDF report",
                    "quote": quote_one,
                    "type": "deliverable",
                    "status": "confirmed",
                    "start_char": 0,
                    "end_char": len(quote_one),
                },
                # Extra prediction with no gold match.
                {
                    "statement": "Send a weekly newsletter",
                    "quote": "",
                    "type": "feature",
                    "status": "confirmed",
                },
            ],
            "has_conflict_finding": False,
            "questions": [],
        }
    }


def test_topic_matched_type_mismatch_and_extra_prediction_lower_strict_scores():
    raw = _raw()
    result = ev.score_briefs([_case()], raw)
    extraction = result["extraction"]

    # g1 is a topic match but wrong type -> 1 strict FP + 1 strict FN.
    # g2 is never predicted -> 1 strict FN.
    # Extra prediction -> 1 strict FP.
    assert (extraction["tp"], extraction["fp"], extraction["fn"]) == (0, 2, 2)
    assert extraction["precision"] == 0.0
    assert extraction["recall"] == 0.0
    assert extraction["f1"] == 0.0
    assert extraction["false_positives"] == 2
    assert extraction["false_negatives"] == 2

    alignment = extraction["alignment"]
    assert alignment == {
        "aligned_pairs": 1,
        "exact_matches": 0,
        "mismatched_pairs": 1,
        "type_matches": 0,
        "type_mismatches": 1,
        "status_matches": 1,
        "status_mismatches": 0,
        "unmatched_predictions": 1,
        "unmatched_gold": 1,
        "gold_total": 2,
        "predicted_total": 2,
    }
    assert extraction["mismatched_pairs"][0]["gold_label"] == "PDF export"
    assert extraction["mismatched_pairs"][0]["predicted_type"] == "deliverable"
    assert extraction["mismatched_pairs"][0]["type_match"] is False
    assert extraction["mismatched_pairs"][0]["status_match"] is True
    assert extraction["invariants"]["all_passed"] is True
    assert all(extraction["invariants"]["checks"].values())

    diag = extraction["classification_diagnostics"]
    # Type diagnostic: feature gets FN for the gold g1 + FN for missed g2? No:
    # g2 is deliverable, so feature FN=1; deliverable FP=1 (wrong prediction)
    # and deliverable FN=1 (missed g2); feature FP=1 (extra prediction).
    assert diag["by_type_totals"] == {"tp": 0, "fp": 2, "fn": 2}
    # Status diagnostic: the aligned pair has the right status (TP=1), the
    # unmatched gold adds FN=1 and the extra prediction adds FP=1.
    assert diag["by_status_totals"] == {"tp": 1, "fp": 1, "fn": 1}
    assert diag["by_type_totals"]["tp"] == alignment["type_matches"]
    assert diag["by_type_totals"]["fp"] == alignment["unmatched_predictions"] + alignment["type_mismatches"]
    assert diag["by_type_totals"]["fn"] == alignment["unmatched_gold"] + alignment["type_mismatches"]
    assert diag["by_status_totals"]["tp"] == alignment["status_matches"]
    assert diag["by_status_totals"]["fp"] == alignment["unmatched_predictions"] + alignment["status_mismatches"]
    assert diag["by_status_totals"]["fn"] == alignment["unmatched_gold"] + alignment["status_mismatches"]

    per_case = result["per_case"][0]
    assert (per_case["tp"], per_case["fp"], per_case["fn"]) == (0, 2, 2)
    assert len(per_case["mismatched_pairs"]) == 1
    assert len(per_case["extra_predicted"]) == 1
    assert len(per_case["missed_gold"]) == 1
    assert "pairs" not in per_case  # internal alignment tuples are not published


def test_exact_type_and_status_match_is_true_positive():
    raw = _raw()
    reqs = raw["synthetic-strict-1"]["requirements"]
    reqs[0]["type"] = "feature"
    # Drop the extra prediction and add the missing gold dashboard item.
    reqs.pop(1)
    text = _case()["text"]
    quote_two = "admin dashboard"
    start_two = text.index(quote_two)
    reqs.append(
        {
            "statement": "Admin dashboard",
            "quote": quote_two,
            "type": "deliverable",
            "status": "confirmed",
            "start_char": start_two,
            "end_char": start_two + len(quote_two),
        }
    )
    result = ev.score_briefs([_case()], raw)
    extraction = result["extraction"]
    assert (extraction["tp"], extraction["fp"], extraction["fn"]) == (2, 0, 0)
    assert extraction["precision"] == 1.0
    assert extraction["recall"] == 1.0
    assert extraction["f1"] == 1.0
    assert extraction["alignment"]["mismatched_pairs"] == 0
    assert extraction["invariants"]["all_passed"] is True


def test_pair_mismatching_both_type_and_status_counts_once_in_headline():
    raw = _raw()
    reqs = raw["synthetic-strict-1"]["requirements"]
    reqs[0]["status"] = "unclear"  # type AND status now both differ from gold
    result = ev.score_briefs([_case()], raw)
    extraction = result["extraction"]
    alignment = extraction["alignment"]
    assert alignment["mismatched_pairs"] == 1
    assert alignment["type_mismatches"] == 1
    assert alignment["status_mismatches"] == 1
    # Headline: one mismatched pair counts once (not twice) as FP and once as FN.
    assert (extraction["tp"], extraction["fp"], extraction["fn"]) == (0, 2, 2)
    assert extraction["invariants"]["all_passed"] is True
    diag = extraction["classification_diagnostics"]
    # Diagnostics sum each dimension independently.
    assert diag["by_type_totals"] == {"tp": 0, "fp": 2, "fn": 2}
    assert diag["by_status_totals"] == {"tp": 0, "fp": 2, "fn": 2}


def test_zero_denominator_reports_zero_not_crash():
    assert ev._prf(0, 0, 0) == {
        "tp": 0, "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0,
    }
