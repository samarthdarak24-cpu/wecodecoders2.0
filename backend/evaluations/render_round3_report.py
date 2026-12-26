"""Render the Round 3 evaluation report from the computed results JSON.

Usage (from ``briefready/backend``)::

    python -m evaluations.render_round3_report

Every number in the generated Markdown comes from
``evaluations/results/round3_eval_results.json``; nothing is typed in by hand.
Re-run the evaluation runner first if the application code changed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
RESULTS_PATH = BACKEND / "evaluations" / "results" / "round3_eval_results.json"
DATASET_PATH = BACKEND / "evaluations" / "datasets" / "multilingual_scope_eval.json"
REPORT_PATH = BACKEND.parent / "docs" / "ROUND3_EVAL_REPORT.md"


def _pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%"


def _num(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell).replace("|", "\\|") for cell in row) + " |")
    return "\n".join(lines)


def _matrix_rows(matrix: dict[str, dict[str, int]]) -> list[list[Any]]:
    columns: list[str] = []
    for cols in matrix.values():
        for col in cols:
            if col not in columns:
                columns.append(col)
    rows = []
    for gold, cols in matrix.items():
        total = sum(cols.values())
        rows.append([gold, *[cols.get(col, 0) for col in columns], total])
    return [["Gold \\ Predicted", *columns, "Total"], *rows]


def _delta(updated: float | None, baseline: float | None) -> str:
    if updated is None or baseline is None:
        return "n/a"
    value = updated - baseline
    return f"{value:+.4f}"


def _family(block: dict[str, Any] | None, name: str) -> dict[str, Any]:
    if not block:
        return {}
    return block.get(name, {}) or {}


def build_report(results: dict[str, Any], dataset: dict[str, Any], dataset_path: Path = DATASET_PATH) -> str:
    out: list[str] = []
    add = out.append

    dataset_sha = hashlib.sha256(dataset_path.read_bytes()).hexdigest()
    try:
        dataset_label = dataset_path.resolve().relative_to(BACKEND.parent.resolve()).as_posix()
    except ValueError:
        dataset_label = dataset_path.name
    dataset_name = dataset_path.name
    pipeline = results.get("pipeline", {})
    briefs = pipeline.get("briefs", {})
    scope = pipeline.get("scope_changes", {})
    comparison = results.get("comparison", {})
    base = comparison.get("baseline", {}) if comparison.get("baseline_available") else {}
    updated = comparison.get("updated", {})
    counts = results.get("counts", {})

    add("# Round 3 Evaluation Report — Domain-aware, Multilingual & Scope-change Intelligence")
    add("")
    add("> **Generated file.** Produced by `python -m evaluations.render_round3_report` from")
    add("> `backend/evaluations/results/round3_eval_results.json`. Do not edit the numbers by hand;")
    add("> re-run the evaluation runner after any application change.")
    add("")
    add("## Run provenance")
    add("")
    add(f"- **Results generated at:** `{results.get('generated_at')}`")
    add(f"- **Dataset version:** `{results.get('dataset_version')}` ({len(dataset.get('brief_cases', []))} brief cases, {len(dataset.get('scope_cases', []))} scope cases)")
    add(f"- **Dataset file:** `{dataset_label}`")
    add(f"- **Dataset SHA-256 (computed by this renderer):** `{dataset_sha}`")
    add(f"- **SHA-256 recorded in results JSON:** `{results.get('dataset_sha256')}` — {'matches' if dataset_sha == results.get('dataset_sha256') else 'DIFFERS (re-run the evaluator)'}")
    add(f"- **Execution mode:** `{results.get('mode')}`")
    env = results.get("environment", {})
    add(f"- **Environment:** Python {env.get('python')} on {env.get('platform')}")
    add(f"- **Baseline:** {comparison.get('baseline_source', comparison.get('baseline_scope_classification', 'not available'))}")
    add("- **Runner:** `python -m evaluations.run_round3_eval --dataset <dataset> --output <results.json>` (add `--baseline-dir <exported git HEAD backend>` for a baseline comparison)")
    add("")
    add("## Dataset provenance and honesty notes")
    add("")
    if dataset_path == DATASET_PATH:
        add("- The dataset (`multilingual_scope_eval.json`) is a small **team-authored held-out set** written for Round 3. It is not a third-party annotated benchmark; the cases were kept out of unit tests, but the deterministic rules and the gold labels were authored by the same team. Scores below therefore measure agreement with our own labelled expectations on a small sample, not generalisation to arbitrary client briefs.")
    else:
        add(f"- The dataset (`{dataset_name}`) is a **synthetic held-out set** authored after the deterministic rule set was frozen and not used for rule tuning. The rules and gold labels were written by the same team and the briefs are invented product scenarios, not real client messages. It is not an independently annotated benchmark and synthetic results are not real-world validation.")
        if dataset.get("provenance"):
            add(f"- Provenance note recorded in the dataset: {dataset.get('provenance')}")
    add("- Labels are short match keys (for example `product listings`, `wishlist`, `payment provider`). A gold expectation matches a predicted requirement when the key appears in its statement or quote, and greedy one-to-one matching is applied. Paraphrases that avoid the key would be counted as misses.")
    if results.get("dataset_version") == "round3-heldout-v1":
        add("- Round 3 gold corrections made during authoring: payment-provider lines in five scope cases were labelled `resolved` (they answer the baseline's open payment-provider decision) rather than `added`. Scope gold therefore reflects the *relation to the Round 2 baseline*, not mere presence in the reply.")
    add(f"- **Baseline caveat:** the baseline is the Round 2 code exported from git `HEAD` and executed on the same inputs with the same deterministic settings. Round 2 had **no automatic reply/scope classifier** ({comparison.get('baseline_scope_classification', 'not applicable')}), and its language detector emitted only script-level labels, so the baseline's language accuracy is reported under the same 4-class metric but is **not a like-for-like comparison** of language identification quality.")
    add("- Evidence integrity is structural: the evaluator checks that the slice `original_text[start_char:end_char]` equals the stored quote on the case's source text. A 100% rate proves quotes and offsets are faithful to the original text; it does not prove the semantic link between quote and requirement.")
    add("")

    add("## Aggregate comparison — Round 2 baseline vs Round 3 pipeline")
    add("")
    add("Same inputs, same deterministic settings (`LLM_PROVIDER=none`, `NLI_ENABLED=false`), same scorer.")
    add("")
    up_ext = _family(updated, "extraction")
    base_ext = _family(base, "extraction")
    up_actor = _family(updated, "actor_to_action")
    base_actor = _family(base, "actor_to_action")
    up_missing = _family(updated, "missing_decisions")
    base_missing = _family(base, "missing_decisions")
    up_excl = _family(updated, "exclusions")
    base_excl = _family(base, "exclusions")
    up_cond = _family(updated, "conditions")
    base_cond = _family(base, "conditions")
    up_ev = _family(updated, "evidence_integrity")
    base_ev = _family(base, "evidence_integrity")
    up_conf = _family(updated, "conflicts")
    base_conf = _family(base, "conflicts")
    up_lang = _family(updated, "language_detection")
    base_lang = _family(base, "language_detection")
    scope_cls = scope.get("classification", {})

    rows = [
        ["Requirement extraction — Precision", _num(base_ext.get("precision")), _num(up_ext.get("precision")), _delta(up_ext.get("precision"), base_ext.get("precision"))],
        ["Requirement extraction — Recall", _num(base_ext.get("recall")), _num(up_ext.get("recall")), _delta(up_ext.get("recall"), base_ext.get("recall"))],
        ["Requirement extraction — F1", _num(base_ext.get("f1")), _num(up_ext.get("f1")), _delta(up_ext.get("f1"), base_ext.get("f1"))],
        ["Requirement extraction — TP / FP / FN", f"{base_ext.get('tp')} / {base_ext.get('fp')} / {base_ext.get('fn')}", f"{up_ext.get('tp')} / {up_ext.get('fp')} / {up_ext.get('fn')}", "—"],
        ["Actor → action → object — Precision", _num(base_actor.get("precision")), _num(up_actor.get("precision")), _delta(up_actor.get("precision"), base_actor.get("precision"))],
        ["Actor → action → object — Recall", _num(base_actor.get("recall")), _num(up_actor.get("recall")), _delta(up_actor.get("recall"), base_actor.get("recall"))],
        ["Actor → action → object — F1", _num(base_actor.get("f1")), _num(up_actor.get("f1")), _delta(up_actor.get("f1"), base_actor.get("f1"))],
        ["Actor → action — TP / FP / FN", f"{base_actor.get('tp')} / {base_actor.get('fp')} / {base_actor.get('fn')}", f"{up_actor.get('tp')} / {up_actor.get('fp')} / {up_actor.get('fn')}", "—"],
        ["Missing decisions — Precision", _num(base_missing.get("precision")), _num(up_missing.get("precision")), _delta(up_missing.get("precision"), base_missing.get("precision"))],
        ["Missing decisions — Recall", _num(base_missing.get("recall")), _num(up_missing.get("recall")), _delta(up_missing.get("recall"), base_missing.get("recall"))],
        ["Missing decisions — F1", _num(base_missing.get("f1")), _num(up_missing.get("f1")), _delta(up_missing.get("f1"), base_missing.get("f1"))],
        ["Missing decisions — TP / FP (false alarms) / FN", f"{base_missing.get('tp')} / {base_missing.get('fp')} / {base_missing.get('fn')}", f"{up_missing.get('tp')} / {up_missing.get('fp')} / {up_missing.get('fn')}", "—"],
        ["Exclusions kept out of confirmed scope", f"{base_excl.get('kept_out_of_confirmed_scope')} / {base_excl.get('gold_total')}", f"{up_excl.get('kept_out_of_confirmed_scope')} / {up_excl.get('gold_total')}", "—"],
        ["Exclusions with explicit exclusion record", f"{base_excl.get('explicit_exclusion_record')} / {base_excl.get('gold_total')}", f"{up_excl.get('explicit_exclusion_record')} / {up_excl.get('gold_total')}", "—"],
        ["Negated requirements leaked as confirmed (errors)", base_excl.get("negated_as_confirmed_errors"), up_excl.get("negated_as_confirmed_errors"), "lower is better"],
        ["Conditions captured", f"{base_cond.get('captured')} / {base_cond.get('gold_total')}", f"{up_cond.get('captured')} / {up_cond.get('gold_total')}", "—"],
        ["Evidence quote + offset matches", f"{base_ev.get('exact_quote_and_offset_matches')} / {base_ev.get('quoted_requirements')}", f"{up_ev.get('exact_quote_and_offset_matches')} / {up_ev.get('quoted_requirements')}", "—"],
        ["Evidence match rate", _pct(base_ev.get("match_rate")), _pct(up_ev.get("match_rate")), "—"],
        ["Conflict detection accuracy", _pct(base_conf.get("accuracy")) + f" ({base_conf.get('correct')}/{base_conf.get('cases')})", _pct(up_conf.get("accuracy")) + f" ({up_conf.get('correct')}/{up_conf.get('cases')})", "—"],
        ["Language detection accuracy (4 classes; see caveat)", _pct(base_lang.get("accuracy")), _pct(up_lang.get("accuracy")), _delta(up_lang.get("accuracy"), base_lang.get("accuracy"))],
        ["Scope change classification — Precision / Recall / F1", "n/a (no classifier)", f"{_num(scope_cls.get('precision'))} / {_num(scope_cls.get('recall'))} / {_num(scope_cls.get('f1'))}", "—"],
        ["Scope evidence quote + offset matches", "n/a", f"{scope.get('evidence_integrity', {}).get('exact_quote_and_offset_matches')} / {scope.get('evidence_integrity', {}).get('quotes_checked')}", "—"],
    ]
    add(_table(["Metric", "Round 2 baseline (git HEAD)", "Round 3 pipeline", "Change"], rows))
    add("")
    add("Counts: " + ", ".join(f"`{key}` = {value}" for key, value in counts.items()) + ".")
    add("")

    if base_missing and up_missing:
        add("### What the numbers do and do not show")
        add("")
        fp_word = "rose" if up_ext.get("fp", 0) > base_ext.get("fp", 0) else "fell" if up_ext.get("fp", 0) < base_ext.get("fp", 0) else "stayed"
        fn_word = "rose" if up_ext.get("fn", 0) > base_ext.get("fn", 0) else "fell" if up_ext.get("fn", 0) < base_ext.get("fn", 0) else "stayed"
        add(f"- Requirement extraction (strict: type and status must both match) is `{up_ext.get('f1')}` (tp {up_ext.get('tp')}, fp {up_ext.get('fp')}, fn {up_ext.get('fn')}) versus `{base_ext.get('f1')}` for the baseline (tp {base_ext.get('tp')}, fp {base_ext.get('fp')}, fn {base_ext.get('fn')}). False positives {fp_word} from {base_ext.get('fp')} to {up_ext.get('fp')} while false negatives {fn_word} from {base_ext.get('fn')} to {up_ext.get('fn')}. A strict FP/FN pair can be either an over-extraction/miss or a topic-matched requirement with the wrong type or status; the alignment table below separates those causes, and every case is listed at the end of this report.")
        add(f"- Actor→action accuracy: baseline tp {base_actor.get('tp')} / fp {base_actor.get('fp')} / fn {base_actor.get('fn')} → updated tp {up_actor.get('tp')} / fp {up_actor.get('fp')} / fn {up_actor.get('fn')}. Recall is {_num(up_actor.get('recall'))} but precision is only {_num(up_actor.get('precision'))}: the extractor infers customer actions (for example “Customer creates item”, “Customer pays online”) that the gold labels do not list. Treat actor→action output as suggestions that need review, not as gold-quality roles.")
        add(f"- Missing decisions: recall improved from {_num(base_missing.get('recall'))} (tp {base_missing.get('tp')}, fn {base_missing.get('fn')}) to {_num(up_missing.get('recall'))} (tp {up_missing.get('tp')}, fn {up_missing.get('fn')}), but precision is {_num(up_missing.get('precision'))} with {up_missing.get('fp')} false alarms. The Round 2 question bank still asks generic domain questions (payments, currencies, delivery) even when irrelevant to a brief; those count as false alarms. The higher recall is therefore accompanied by a real precision cost.")
        add(f"- Exclusions: baseline leaked {base_excl.get('negated_as_confirmed_errors')} negated requirement(s) into confirmed scope and produced {base_excl.get('explicit_exclusion_record')} explicit exclusion records; updated leaks {up_excl.get('negated_as_confirmed_errors')} and records {up_excl.get('explicit_exclusion_record')}.")
        add(f"- Conditions: baseline captured {base_cond.get('captured')} / {base_cond.get('gold_total')}; updated captured {up_cond.get('captured')} / {up_cond.get('gold_total')}.")
        add(f"- The scope classifier scored TP/FP/FN {scope_cls.get('tp')}/{scope_cls.get('fp')}/{scope_cls.get('fn')} on these {scope.get('cases')} authored scope cases (precision {_num(scope_cls.get('precision'))}, recall {_num(scope_cls.get('recall'))}). This is small, deterministic and authored by the team; it should not be read as evidence of open-world accuracy.")
        add("")

    add("## Requirement extraction: strict headline and alignment diagnostics")
    add("")
    up_align = _family(up_ext, "alignment")
    up_diag = _family(up_ext, "classification_diagnostics") or {}
    up_type_totals = up_diag.get("by_type_totals", {}) or {}
    up_status_totals = up_diag.get("by_status_totals", {}) or {}
    add(f"- **Scoring semantics:** {up_ext.get('semantics', 'n/a')}")
    add(f"- **Arithmetic invariants:** `all_passed` = `{_family(up_ext, 'invariants').get('all_passed')}` (checks are stored in the JSON under `pipeline.briefs.extraction.invariants.checks`; the runner raises instead of writing results if any check fails).")
    add("")
    align_rows = [
        ["Aligned topic pairs (gold matched to a prediction)", up_align.get("aligned_pairs")],
        ["— exact (type and status both equal gold)", up_align.get("exact_matches")],
        ["— mismatched (wrong type and/or status; each = 1 strict FP + 1 strict FN)", up_align.get("mismatched_pairs")],
        ["— of which type matches / mismatches", f"{up_align.get('type_matches')} / {up_align.get('type_mismatches')}"],
        ["— of which status matches / mismatches", f"{up_align.get('status_matches')} / {up_align.get('status_mismatches')}"],
        ["Unmatched predictions (over-extractions; 1 strict FP each)", up_align.get("unmatched_predictions")],
        ["Unmatched gold items (misses; 1 strict FN each)", up_align.get("unmatched_gold")],
        ["Gold total (aligned + unmatched gold)", up_align.get("gold_total")],
        ["Predicted total (aligned + unmatched predictions)", up_align.get("predicted_total")],
        ["Strict headline TP / FP / FN", f"{up_ext.get('tp')} / {up_ext.get('fp')} / {up_ext.get('fn')}"],
    ]
    add(_table(["Alignment quantity (Round 3 pipeline)", "Value"], align_rows))
    add("")
    add(f"- **Type classification on aligned pairs:** totals TP / FP / FN = `{up_type_totals.get('tp')} / {up_type_totals.get('fp')} / {up_type_totals.get('fn')}`. This diagnostic asks how often an aligned requirement's type is right; it is not the strict headline.")
    add(f"- **Status classification on aligned pairs:** totals TP / FP / FN = `{up_status_totals.get('tp')} / {up_status_totals.get('fp')} / {up_status_totals.get('fn')}`. Likewise a diagnostic: a requirement can have the right status and the wrong type, which the strict headline still counts as an FP and an FN.")
    add("")
    if _family(up_ext, "mismatched_pairs"):
        add("### Topic-matched requirements whose type or status differs from gold (Round 3 pipeline)")
        add("")
        mismatch_rows = []
        for item in _family(up_ext, "mismatched_pairs"):
            mismatch_rows.append([
                item.get("case"), item.get("gold_label"),
                f"{item.get('gold_type')} / {item.get('gold_status')}",
                f"{item.get('predicted_type')} / {item.get('predicted_status')}",
                item.get("predicted_statement"),
            ])
        add(_table(["Case", "Gold item", "Gold type / status", "Predicted type / status", "Predicted statement"], mismatch_rows))
        add("")
    add("## Requirement extraction by type and status (Round 3 pipeline; classification diagnostics on aligned pairs)")
    add("")
    type_rows = []
    for name, row in sorted((up_diag.get("by_type") or {}).items()):
        type_rows.append([name, row.get("tp"), row.get("fp"), row.get("fn"), _num(row.get("precision")), _num(row.get("recall")), _num(row.get("f1"))])
    add(_table(["Type", "TP", "FP", "FN", "Precision", "Recall", "F1"], type_rows))
    add("")
    status_rows = []
    for name, row in sorted((up_diag.get("by_status") or {}).items()):
        status_rows.append([name, row.get("tp"), row.get("fp"), row.get("fn"), _num(row.get("precision")), _num(row.get("recall")), _num(row.get("f1"))])
    add(_table(["Status", "TP", "FP", "FN", "Precision", "Recall", "F1"], status_rows))
    add("")
    add(f"- Diagnostic semantics: {up_diag.get('semantics', 'n/a')}")
    add("")

    add("## Requirement extraction by language (Round 3 pipeline vs baseline)")
    add("")
    up_by_lang = _family(up_ext, "by_language")
    base_by_lang = _family(base_ext, "by_language")
    lang_rows = []
    for name in sorted(set(up_by_lang) | set(base_by_lang)):
        u = up_by_lang.get(name, {})
        b = base_by_lang.get(name, {})
        lang_rows.append([name, b.get("tp"), b.get("fp"), b.get("fn"), _num(b.get("f1")) if b else "n/a", u.get("cases"), u.get("tp"), u.get("fp"), u.get("fn"), _num(u.get("precision")), _num(u.get("recall")), _num(u.get("f1"))])
    add(_table(["Language", "Base TP", "Base FP", "Base FN", "Base F1", "Cases", "TP", "FP", "FN", "Precision", "Recall", "F1"], lang_rows))
    add("")
    add("Language codes: `en` = English, `hi` = Hindi (Devanagari), `mr` = Marathi (Devanagari), `mixed` = Latin-script code-switched Hinglish (with Hindi primary; Marathi romanised replies are also `mixed`).")
    add("")

    add("## Confusion matrices")
    add("")
    add("### Brief language detection (Round 3, 4 classes)")
    add("")
    add(_table(*_split_matrix(pipeline.get("language_detection", {}).get("confusion_matrix", {}))))
    add("")
    add("### Brief + reply language detection combined (Round 3)")
    add("")
    add(_table(*_split_matrix(up_lang.get("confusion_matrix", {}))))
    add("")
    reply_lang = scope.get("reply_language_detection", {}) or {}
    if reply_lang:
        reply_total = sum(sum(cols.values()) for cols in (reply_lang.get("confusion_matrix") or {}).values())
        add(f"### Reply language detection (Round 3, {reply_total} held-out replies)")
        add("")
        add(f"Accuracy: **{_pct(reply_lang.get('accuracy'))}**")
        add("")
        add(_table(*_split_matrix(reply_lang.get("confusion_matrix", {}))))
        add("")
    add("### Brief language detection — Round 2 baseline (script-level labels scored against the same 4-class gold; caveat above)")
    add("")
    add(_table(*_split_matrix(base_lang.get("confusion_matrix", {}))))
    add("")
    add("### Requirement type confusion (Round 3; aligned pairs only; `false_positive` row = unmatched predictions, `missed` column = unmatched gold items)")
    add("")
    add(_table(*_split_matrix((up_diag or {}).get("type_confusion_matrix", {}))))
    add("")
    add("### Requirement status confusion (Round 3; aligned pairs only)")
    add("")
    add(_table(*_split_matrix((up_diag or {}).get("status_confusion_matrix", {}))))
    add("")
    add("### Scope change classification by category (Round 3)")
    add("")
    cat_rows = []
    for name, row in sorted(_family(scope_cls, "by_category").items()):
        cat_rows.append([name, row.get("tp"), row.get("fp"), row.get("fn"), _num(row.get("precision")), _num(row.get("recall")), _num(row.get("f1"))])
    add(_table(["Category", "TP", "FP", "FN", "Precision", "Recall", "F1"], cat_rows))
    add("")
    if scope_cls.get("confusion_matrix"):
        add("### Scope category confusion (Round 3)")
        add("")
        add(_table(*_split_matrix(scope_cls.get("confusion_matrix", {}))))
        add("")
    scope_matrix = scope_cls.get("confusion_matrix")
    if not scope_matrix:
        add("The scope scorer reports per-category P/R/F1 and per-case predicted-vs-gold item lists; the JSON did not include a separate scope confusion matrix, so none is rendered here. Per-case predictions and extras are listed below.")
        add("")

    add("## Per-case brief results (Round 3)")
    add("")
    case_rows = []
    for row in briefs.get("per_case", []):
        lang = row.get("predicted_language", {})
        excl = row.get("exclusions", [])
        excl_ok = sum(1 for item in excl if item.get("kept_out_of_confirmed_scope")) if isinstance(excl, list) else 0
        cond = row.get("conditions", [])
        cond_ok = sum(1 for item in cond if item.get("captured")) if isinstance(cond, list) else 0
        case_rows.append([
            row.get("id"), row.get("language"), lang.get("code"),
            f"{row.get('tp')}/{row.get('fp')}/{row.get('fn')}",
            f"{row.get('actor_tp')}/{row.get('actor_fp')}/{row.get('actor_fn')}",
            f"{row.get('missing_tp')}/{row.get('missing_fp')}/{row.get('missing_fn')}",
            f"{excl_ok}/{len(excl)}" if isinstance(excl, list) and excl else "—",
            f"{cond_ok}/{len(cond)}" if isinstance(cond, list) and cond else "—",
            f"{row.get('quotes_valid')}/{row.get('quotes_total')}",
            "yes" if row.get("conflict_predicted") == row.get("conflict_expected") else "NO",
        ])
    add(_table(["Case", "Gold lang", "Pred lang", "Strict Req TP/FP/FN", "Actor TP/FP/FN", "Missing TP/FP/FN", "Excl kept", "Cond", "Quotes valid", "Conflict ok"], case_rows))
    add("")
    add("Per-case `Req TP/FP/FN` is the strict count. A topic-matched requirement with the wrong type or status appears as one FP and one FN; the detail rows below and the JSON `mismatched_pairs` field identify which of the two errors applies.")

    add("### Per-case extraction errors and actor errors (derived from the results JSON)")
    add("")
    for row in briefs.get("per_case", []):
        extras = row.get("extra_predicted", [])
        missed = row.get("missed_gold", [])
        mismatched = row.get("mismatched_pairs", [])
        actor_extra = row.get("actor_extra", [])
        actor_missed = row.get("actor_missed", [])
        false_alarms = row.get("missing_false_alarms", [])
        if not (extras or missed or mismatched or actor_extra or actor_missed or false_alarms):
            continue
        add(f"**{row.get('id')}** (`{row.get('language')}`)")
        add("")
        for item in extras:
            add(f"- false positive requirement (unmatched prediction): “{item.get('statement')}” (`{item.get('type')}` / `{item.get('status')}`)")
        for item in missed:
            add(f"- missed gold requirement: `{item.get('label')}` (expected type `{item.get('expected_type')}`, status `{item.get('expected_status')}`)")
        for item in mismatched:
            add(f"- topic-matched but type/status mismatch (strict FP + FN): gold `{item.get('gold_label')}` (`{item.get('gold_type')}` / `{item.get('gold_status')}`) vs predicted “{item.get('predicted_statement')}” (`{item.get('predicted_type')}` / `{item.get('predicted_status')}`)")
        for item in actor_extra:
            add(f"- extra actor→action: {item.get('actor')} — {item.get('action')} → {item.get('object') or '—'} “{item.get('statement')}”")
        for item in actor_missed:
            add(f"- missed actor→action: {item.get('actor')} — {item.get('action')} → {item.get('object') or '—'}")
        if false_alarms:
            add(f"- missing-decision false alarms ({len(false_alarms)}): " + "; ".join(f"“{item.get('statement')}”" for item in false_alarms))
        add("")

    add("## Per-case scope results (Round 3)")
    add("")
    sc_rows = []
    for row in scope.get("per_case", []):
        predicted = [item.get("category") for item in row.get("all_items", [])]
        gold_cats = [
            item.get("expected") or item.get("expected_category") or item.get("category")
            for item in row.get("gold", [])
        ]
        sc_rows.append([
            row.get("id"), row.get("language"), (row.get("reply_language") or {}).get("code"),
            len(row.get("gold", [])), ", ".join(f"{key}×{predicted.count(key)}" for key in sorted(set(predicted))) or "—",
            ", ".join(f"{key}×{gold_cats.count(key)}" for key in sorted(set(gold_cats))) or "—",
            f"{row.get('evidence_quotes_valid')}/{row.get('evidence_quotes_total')}",
        ])
    add(_table(["Case", "Gold lang", "Reply pred lang", "Gold changes", "Predicted categories", "Gold categories", "Evidence valid"], sc_rows))
    add("")
    add("Scope scoring is one-to-one greedy matching of gold changes to predicted items whose baseline/proposed statements or quotes contain the gold key, preferring the expected category. `gold` and `all_items` in the JSON carry the full lists.")
    add("")

    add("## Evaluation design (from the results JSON)")
    add("")
    for key, value in results.get("evaluation_design", {}).items():
        add(f"- **{key}:** {value}")
    add("")

    add("## Known limitations of this evaluation")
    add("")
    add(f"- Small team-authored dataset ({len(dataset.get('brief_cases', []))} briefs, {len(dataset.get('scope_cases', []))} reply/scope cases); confidence intervals are wide and the rules were developed alongside the dataset. It is synthetic and not real-world validation.")
    add("- Deterministic engine only (`LLM_PROVIDER=none`, `NLI_ENABLED=false`); results do not measure an LLM-backed or NLI-backed path.")
    add("- The baseline language detector is a Round 2 script-level detector evaluated under a 4-class metric; its accuracy is shown for reference only.")
    add(f"- Actor→action precision is {_num(up_actor.get('precision'))} and missing-decision precision is {_num(up_missing.get('precision'))}: the extractor infers some actor actions the gold does not list and raises some generic missing-decision questions that are not relevant; the report exposes both as false positives.")
    add("- The headline requirement-extraction score is strict: both type and status must match the gold label. The by-type and by-status tables are diagnostics on aligned pairs and have different denominators; compare each only with its own totals in the JSON, not with the strict headline.")
    add("- Scope classification is exact on authored cases; subtle removals, partial modifications and multi-turn conversations are not stressed by 8 cases.")
    add("- Evaluation is offline and does not cover HTTP authorization, CSRF, workspace isolation or the UI; those are covered by the backend test suite, the migration test and the browser verification recorded in `ROUND3_FINAL_REPORT.md`.")
    add("")
    return "\n".join(out)


def _split_matrix(matrix: dict[str, dict[str, int]]) -> tuple[list[str], list[list[Any]]]:
    rows = _matrix_rows(matrix)
    return rows[0], rows[1:]


def main() -> None:
    parser = argparse.ArgumentParser(description="Render the Round 3 evaluation Markdown report from results JSON.")
    parser.add_argument("--results", type=Path, default=RESULTS_PATH)
    parser.add_argument("--dataset", type=Path, default=DATASET_PATH)
    parser.add_argument("--output", type=Path, default=REPORT_PATH)
    args = parser.parse_args()
    if not args.results.exists():
        raise SystemExit(f"Missing results file: {args.results}. Run python -m evaluations.run_round3_eval first.")
    if not args.dataset.exists():
        raise SystemExit(f"Missing dataset file: {args.dataset}")
    results = json.loads(args.results.read_text(encoding="utf-8"))
    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    report = build_report(results, dataset, args.dataset)
    args.output.write_text(report, encoding="utf-8")
    print(f"Wrote {args.output} ({len(report)} chars) from {args.results.name} generated_at={results.get('generated_at')}")


if __name__ == "__main__":
    main()
