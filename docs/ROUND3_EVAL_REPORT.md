# Round 3 Evaluation Report — Domain-aware, Multilingual & Scope-change Intelligence

> **Generated file.** Produced by `python -m evaluations.render_round3_report` from
> `backend/evaluations/results/round3_eval_results.json`. Do not edit the numbers by hand;
> re-run the evaluation runner after any application change.

## Run provenance

- **Results generated at:** `2026-12-25T19:18:57.580903+00:00`
- **Dataset version:** `round3-heldout-v1` (10 brief cases, 8 scope cases)
- **Dataset file:** `backend/evaluations/datasets/multilingual_scope_eval.json`
- **Dataset SHA-256 (computed by this renderer):** `a05b18a5553bd6d839603a97f875b29304bf0c9812e6b0bcb172652b12bac05b`
- **SHA-256 recorded in results JSON:** `a05b18a5553bd6d839603a97f875b29304bf0c9812e6b0bcb172652b12bac05b` — matches
- **Execution mode:** `deterministic (LLM_PROVIDER=none, NLI_ENABLED=false)`
- **Environment:** Python 3.12.10 on Windows-11-10.0.26300-SP0
- **Baseline:** git HEAD (Round 2) exported tree executed with --raw-output
- **Runner:** `python -m evaluations.run_round3_eval --dataset <dataset> --output <results.json>` (add `--baseline-dir <exported git HEAD backend>` for a baseline comparison)

## Dataset provenance and honesty notes

- The dataset (`multilingual_scope_eval.json`) is a **synthetic held-out set** authored after the deterministic rule set was frozen and not used for rule tuning. The rules and gold labels were written by the same team and the briefs are invented product scenarios, not real client messages. It is not an independently annotated benchmark and synthetic results are not real-world validation.
- Provenance note recorded in the dataset: Authored by the BriefReady team for Round 3 evaluation. Sentences are not copied from the unit tests. The set is held out from the automated test suite, but it was written and reviewed by the same team, so it is an authored held-out set, not an independently annotated corpus.
- Labels are short match keys (for example `product listings`, `wishlist`, `payment provider`). A gold expectation matches a predicted requirement when the key appears in its statement or quote, and greedy one-to-one matching is applied. Paraphrases that avoid the key would be counted as misses.
- Round 3 gold corrections made during authoring: payment-provider lines in five scope cases were labelled `resolved` (they answer the baseline's open payment-provider decision) rather than `added`. Scope gold therefore reflects the *relation to the Round 2 baseline*, not mere presence in the reply.
- **Baseline caveat:** the baseline is the Round 2 code exported from git `HEAD` and executed on the same inputs with the same deterministic settings. Round 2 had **no automatic reply/scope classifier** (not applicable: Round 2 had no automatic reply/scope classifier), and its language detector emitted only script-level labels, so the baseline's language accuracy is reported under the same 4-class metric but is **not a like-for-like comparison** of language identification quality.
- Evidence integrity is structural: the evaluator checks that the slice `original_text[start_char:end_char]` equals the stored quote on the case's source text. A 100% rate proves quotes and offsets are faithful to the original text; it does not prove the semantic link between quote and requirement.

## Aggregate comparison — Round 2 baseline vs Round 3 pipeline

Same inputs, same deterministic settings (`LLM_PROVIDER=none`, `NLI_ENABLED=false`), same scorer.

| Metric | Round 2 baseline (git HEAD) | Round 3 pipeline | Change |
| --- | --- | --- | --- |
| Requirement extraction — Precision | 0.5676 | 0.9655 | +0.3979 |
| Requirement extraction — Recall | 0.3621 | 0.9655 | +0.6034 |
| Requirement extraction — F1 | 0.4421 | 0.9655 | +0.5234 |
| Requirement extraction — TP / FP / FN | 21 / 16 / 37 | 56 / 2 / 2 | — |
| Actor → action → object — Precision | 0.0000 | 0.7600 | +0.7600 |
| Actor → action → object — Recall | 0.0000 | 1.0000 | +1.0000 |
| Actor → action → object — F1 | 0.0000 | 0.8636 | +0.8636 |
| Actor → action — TP / FP / FN | 0 / 0 / 19 | 19 / 6 / 0 | — |
| Missing decisions — Precision | 0.5000 | 0.8421 | +0.3421 |
| Missing decisions — Recall | 0.6250 | 1.0000 | +0.3750 |
| Missing decisions — F1 | 0.5556 | 0.9143 | +0.3587 |
| Missing decisions — TP / FP (false alarms) / FN | 10 / 10 / 6 | 16 / 3 / 0 | — |
| Exclusions kept out of confirmed scope | 3 / 5 | 5 / 5 | — |
| Exclusions with explicit exclusion record | 0 / 5 | 5 / 5 | — |
| Negated requirements leaked as confirmed (errors) | 2 | 0 | lower is better |
| Conditions captured | 0 / 2 | 2 / 2 | — |
| Evidence quote + offset matches | 47 / 47 | 108 / 108 | — |
| Evidence match rate | 100.0% | 100.0% | — |
| Conflict detection accuracy | 100.0% (10/10) | 100.0% (10/10) | — |
| Language detection accuracy (4 classes; see caveat) | 10.0% | 100.0% | +0.9000 |
| Scope change classification — Precision / Recall / F1 | n/a (no classifier) | 1.0000 / 1.0000 / 1.0000 | — |
| Scope evidence quote + offset matches | n/a | 198 / 198 | — |

Counts: `brief_cases` = 10, `scope_cases` = 8, `gold_requirements` = 58, `gold_actor_pairs` = 19, `gold_missing_decisions` = 16, `gold_exclusions` = 5, `gold_conditions` = 2, `gold_scope_changes` = 32.

### What the numbers do and do not show

- Requirement extraction (strict: type and status must both match) is `0.9655` (tp 56, fp 2, fn 2) versus `0.4421` for the baseline (tp 21, fp 16, fn 37). False positives fell from 16 to 2 while false negatives fell from 37 to 2. A strict FP/FN pair can be either an over-extraction/miss or a topic-matched requirement with the wrong type or status; the alignment table below separates those causes, and every case is listed at the end of this report.
- Actor→action accuracy: baseline tp 0 / fp 0 / fn 19 → updated tp 19 / fp 6 / fn 0. Recall is 1.0000 but precision is only 0.7600: the extractor infers customer actions (for example “Customer creates item”, “Customer pays online”) that the gold labels do not list. Treat actor→action output as suggestions that need review, not as gold-quality roles.
- Missing decisions: recall improved from 0.6250 (tp 10, fn 6) to 1.0000 (tp 16, fn 0), but precision is 0.8421 with 3 false alarms. The Round 2 question bank still asks generic domain questions (payments, currencies, delivery) even when irrelevant to a brief; those count as false alarms. The higher recall is therefore accompanied by a real precision cost.
- Exclusions: baseline leaked 2 negated requirement(s) into confirmed scope and produced 0 explicit exclusion records; updated leaks 0 and records 5.
- Conditions: baseline captured 0 / 2; updated captured 2 / 2.
- The scope classifier scored TP/FP/FN 32/0/0 on these 8 authored scope cases (precision 1.0000, recall 1.0000). This is small, deterministic and authored by the team; it should not be read as evidence of open-world accuracy.

## Requirement extraction: strict headline and alignment diagnostics

- **Scoring semantics:** Strict extraction: a topic-matched gold/prediction pair is a true positive only when BOTH requirement type and status equal the gold labels. A mismatched pair counts once as a false positive and once as a false negative (in addition to unmatched predictions and unmatched gold items). Precision, recall and F1 are computed only from these counts; a zero denominator yields 0.0.
- **Arithmetic invariants:** `all_passed` = `True` (checks are stored in the JSON under `pipeline.briefs.extraction.invariants.checks`; the runner raises instead of writing results if any check fails).

| Alignment quantity (Round 3 pipeline) | Value |
| --- | --- |
| Aligned topic pairs (gold matched to a prediction) | 58 |
| — exact (type and status both equal gold) | 56 |
| — mismatched (wrong type and/or status; each = 1 strict FP + 1 strict FN) | 2 |
| — of which type matches / mismatches | 56 / 2 |
| — of which status matches / mismatches | 58 / 0 |
| Unmatched predictions (over-extractions; 1 strict FP each) | 0 |
| Unmatched gold items (misses; 1 strict FN each) | 0 |
| Gold total (aligned + unmatched gold) | 58 |
| Predicted total (aligned + unmatched predictions) | 58 |
| Strict headline TP / FP / FN | 56 / 2 / 2 |

- **Type classification on aligned pairs:** totals TP / FP / FN = `56 / 2 / 2`. This diagnostic asks how often an aligned requirement's type is right; it is not the strict headline.
- **Status classification on aligned pairs:** totals TP / FP / FN = `58 / 0 / 0`. Likewise a diagnostic: a requirement can have the right status and the wrong type, which the strict headline still counts as an FP and an FN.

### Topic-matched requirements whose type or status differs from gold (Round 3 pipeline)

| Case | Gold item | Gold type / status | Predicted type / status | Predicted statement |
| --- | --- | --- | --- | --- |
| ho-en-education-02 | School management system | project_type / confirmed | feature / confirmed | School management system for a CBSE school |
| ho-mixed-retail-09 | Order tracking | feature / confirmed | deliverable / confirmed | Order management (order tracking) |

## Requirement extraction by type and status (Round 3 pipeline; classification diagnostics on aligned pairs)

| Type | TP | FP | FN | Precision | Recall | F1 |
| --- | --- | --- | --- | --- | --- | --- |
| acceptance_criterion | 2 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| constraint | 3 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| date | 9 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| deliverable | 2 | 1 | 0 | 0.6667 | 1.0000 | 0.8000 |
| feature | 31 | 1 | 1 | 0.9688 | 0.9688 | 0.9688 |
| project_type | 9 | 0 | 1 | 1.0000 | 0.9000 | 0.9474 |

| Status | TP | FP | FN | Precision | Recall | F1 |
| --- | --- | --- | --- | --- | --- | --- |
| confirmed | 54 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| unclear | 4 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |

- Diagnostic semantics: Diagnostics only, not the headline metric. Computed on the same topic-aligned pairs: a class gets a true positive when the gold label equals the predicted label, a false positive when a different gold label was predicted as this class (or the prediction was unmatched), and a false negative when a gold item of this class was predicted as another class (or missed). Sums therefore reconcile with the alignment totals, not with the strict headline TP/FP/FN.

## Requirement extraction by language (Round 3 pipeline vs baseline)

| Language | Base TP | Base FP | Base FN | Base F1 | Cases | TP | FP | FN | Precision | Recall | F1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| en | 14 | 7 | 10 | 0.6222 | 4 | 23 | 1 | 1 | 0.9583 | 0.9583 | 0.9583 |
| hi | 2 | 1 | 10 | 0.2667 | 2 | 12 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| mixed | 4 | 7 | 7 | 0.3636 | 2 | 10 | 1 | 1 | 0.9091 | 0.9091 | 0.9091 |
| mr | 1 | 1 | 10 | 0.1538 | 2 | 11 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |

Language codes: `en` = English, `hi` = Hindi (Devanagari), `mr` = Marathi (Devanagari), `mixed` = Latin-script code-switched Hinglish (with Hindi primary; Marathi romanised replies are also `mixed`).

## Confusion matrices

### Brief language detection (Round 3, 4 classes)

| Gold \ Predicted | en | hi | mixed | mr | Total |
| --- | --- | --- | --- | --- | --- |
| en | 7 | 0 | 0 | 0 | 7 |
| hi | 0 | 4 | 0 | 0 | 4 |
| mixed | 0 | 0 | 4 | 0 | 4 |
| mr | 0 | 0 | 0 | 3 | 3 |

### Brief + reply language detection combined (Round 3)

| Gold \ Predicted | en | hi | mixed | mr | Total |
| --- | --- | --- | --- | --- | --- |
| en | 7 | 0 | 0 | 0 | 7 |
| hi | 0 | 4 | 0 | 0 | 4 |
| mixed | 0 | 0 | 4 | 0 | 4 |
| mr | 0 | 0 | 0 | 3 | 3 |

### Reply language detection (Round 3, 8 held-out replies)

Accuracy: **100.0%**

| Gold \ Predicted | en | hi | mixed | mr | Total |
| --- | --- | --- | --- | --- | --- |
| en | 3 | 0 | 0 | 0 | 3 |
| hi | 0 | 2 | 0 | 0 | 2 |
| mixed | 0 | 0 | 2 | 0 | 2 |
| mr | 0 | 0 | 0 | 1 | 1 |

### Brief language detection — Round 2 baseline (script-level labels scored against the same 4-class gold; caveat above)

| Gold \ Predicted | other | hi | Total |
| --- | --- | --- | --- |
| en | 4 | 0 | 4 |
| hi | 1 | 1 | 2 |
| mixed | 2 | 0 | 2 |
| mr | 2 | 0 | 2 |

### Requirement type confusion (Round 3; aligned pairs only; `false_positive` row = unmatched predictions, `missed` column = unmatched gold items)

| Gold \ Predicted | acceptance_criterion | constraint | date | deliverable | feature | project_type | Total |
| --- | --- | --- | --- | --- | --- | --- | --- |
| acceptance_criterion | 2 | 0 | 0 | 0 | 0 | 0 | 2 |
| constraint | 0 | 3 | 0 | 0 | 0 | 0 | 3 |
| date | 0 | 0 | 9 | 0 | 0 | 0 | 9 |
| deliverable | 0 | 0 | 0 | 2 | 0 | 0 | 2 |
| feature | 0 | 0 | 0 | 1 | 31 | 0 | 32 |
| project_type | 0 | 0 | 0 | 0 | 1 | 9 | 10 |

### Requirement status confusion (Round 3; aligned pairs only)

| Gold \ Predicted | confirmed | unclear | Total |
| --- | --- | --- | --- |
| confirmed | 54 | 0 | 54 |
| unclear | 0 | 4 | 4 |

### Scope change classification by category (Round 3)

| Category | TP | FP | FN | Precision | Recall | F1 |
| --- | --- | --- | --- | --- | --- | --- |
| added | 11 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| conflict | 1 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| modified | 5 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| removed | 7 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| resolved | 8 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |

### Scope category confusion (Round 3)

| Gold \ Predicted | added | conflict | modified | removed | resolved | Total |
| --- | --- | --- | --- | --- | --- | --- |
| added | 11 | 0 | 0 | 0 | 0 | 11 |
| conflict | 0 | 1 | 0 | 0 | 0 | 1 |
| modified | 0 | 0 | 5 | 0 | 0 | 5 |
| removed | 0 | 0 | 0 | 7 | 0 | 7 |
| resolved | 0 | 0 | 0 | 0 | 8 | 8 |

## Per-case brief results (Round 3)

| Case | Gold lang | Pred lang | Strict Req TP/FP/FN | Actor TP/FP/FN | Missing TP/FP/FN | Excl kept | Cond | Quotes valid | Conflict ok |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ho-en-retail-01 | en | en | 9/0/0 | 0/4/0 | 1/1/0 | 1/1 | — | 14/14 | yes |
| ho-en-education-02 | en | en | 4/1/1 | 6/0/0 | 0/1/0 | 1/1 | 1/1 | 16/16 | yes |
| ho-en-hospitality-03 | en | en | 5/0/0 | 1/0/0 | 1/1/0 | — | 1/1 | 6/6 | yes |
| ho-en-conflict-04 | en | en | 5/0/0 | 0/1/0 | 3/0/0 | — | — | 6/6 | yes |
| ho-hi-retail-05 | hi | hi | 7/0/0 | 0/0/0 | 2/0/0 | — | — | 7/7 | yes |
| ho-hi-education-06 | hi | hi | 5/0/0 | 4/0/0 | 1/0/0 | 1/1 | — | 16/16 | yes |
| ho-mr-retail-07 | mr | mr | 6/0/0 | 0/0/0 | 2/0/0 | — | — | 6/6 | yes |
| ho-mr-education-08 | mr | mr | 5/0/0 | 2/0/0 | 1/0/0 | 1/1 | — | 11/11 | yes |
| ho-mixed-retail-09 | mixed | mixed | 5/1/1 | 1/1/0 | 4/0/0 | — | — | 10/10 | yes |
| ho-mixed-education-10 | mixed | mixed | 5/0/0 | 5/0/0 | 1/0/0 | 1/1 | — | 16/16 | yes |

Per-case `Req TP/FP/FN` is the strict count. A topic-matched requirement with the wrong type or status appears as one FP and one FN; the detail rows below and the JSON `mismatched_pairs` field identify which of the two errors applies.
### Per-case extraction errors and actor errors (derived from the results JSON)

**ho-en-retail-01** (`en`)

- extra actor→action: Customer — view → products “Customer views products (Shoppers can browse products)”
- extra actor→action: Customer — create → item “Customer creates item (add items to the shopping cart)”
- extra actor→action: Customer — pay → online “Customer pays online”
- extra actor→action: Customer — create → users “Customer creates users (customers must create an account before ordering)”
- missing-decision false alarms (1): “What are the delivery and shipping requirements”

**ho-en-education-02** (`en`)

- topic-matched but type/status mismatch (strict FP + FN): gold `School management system` (`project_type` / `confirmed`) vs predicted “School management system for a CBSE school” (`feature` / `confirmed`)
- missing-decision false alarms (1): “Which notification channel(s) should be used (in-app, email, SMS, push)”

**ho-en-hospitality-03** (`en`)

- missing-decision false alarms (1): “Who provides product and menu descriptions and content”

**ho-en-conflict-04** (`en`)

- extra actor→action: Customer — pay → online “Customer pays online (Customers should be able to pay online)”

**ho-mixed-retail-09** (`mixed`)

- topic-matched but type/status mismatch (strict FP + FN): gold `Order tracking` (`feature` / `confirmed`) vs predicted “Order management (order tracking)” (`deliverable` / `confirmed`)
- extra actor→action: Customer — view → products “Customer views products (products browse karein)”

## Per-case scope results (Round 3)

| Case | Gold lang | Reply pred lang | Gold changes | Predicted categories | Gold categories | Evidence valid |
| --- | --- | --- | --- | --- | --- | --- |
| ho-scope-en-01 | en | en | 5 | added×2, modified×1, removed×1, resolved×1, still_unresolved×1, unchanged×7 | added×2, modified×1, removed×1, resolved×1 | 30/30 |
| ho-scope-en-02 | en | en | 3 | added×1, conflict×1, resolved×1, unchanged×7 | added×1, conflict×1, resolved×1 | 20/20 |
| ho-scope-en-03 | en | en | 6 | added×2, modified×1, removed×2, resolved×1, still_unresolved×1, unchanged×6 | added×2, modified×1, removed×2, resolved×1 | 32/32 |
| ho-scope-hi-01 | hi | hi | 5 | added×2, modified×1, removed×1, resolved×1, still_unresolved×1, unchanged×6 | added×2, modified×1, removed×1, resolved×1 | 28/28 |
| ho-scope-hi-02 | hi | hi | 2 | added×1, resolved×1, unchanged×7 | added×1, resolved×1 | 18/18 |
| ho-scope-mr-01 | mr | mr | 4 | added×1, modified×1, removed×1, resolved×1, still_unresolved×1, unchanged×6 | added×1, modified×1, removed×1, resolved×1 | 26/26 |
| ho-scope-mixed-01 | mixed | mixed | 4 | added×1, modified×1, removed×1, resolved×1, still_unresolved×1, unchanged×6 | added×1, modified×1, removed×1, resolved×1 | 26/26 |
| ho-scope-mixed-02 | mixed | mixed | 3 | added×1, removed×1, resolved×1, still_unresolved×2, unchanged×4 | added×1, removed×1, resolved×1 | 18/18 |

Scope scoring is one-to-one greedy matching of gold changes to predicted items whose baseline/proposed statements or quotes contain the gold key, preferring the expected category. `gold` and `all_items` in the JSON carry the full lists.

## Evaluation design (from the results JSON)

- **extraction_pool:** Non-missing, non-exclusion, non-responsibility requirements (project types, features, deliverables, dates, constraints, acceptance criteria). Responsibilities and actor duties are scored separately by the actor-to-action metric.
- **matching:** Greedy one-to-one topic match: a gold item matches the first unused predicted item whose statement or quote contains any gold match key. Strict extraction then requires predicted type AND status to equal the gold labels; a mismatched pair is one FP and one FN. Type/status classification tables are diagnostics on aligned pairs with their own invariants.
- **scope_matching:** A gold scope change matches a predicted change item when any key appears in baseline/proposed statement or quote; the item with the expected category is preferred.
- **baseline:** Round 2 code exported from git HEAD and run on the same brief and reply inputs. Round 2 had no automatic reply/scope classifier, so scope classification has no baseline column.

## Known limitations of this evaluation

- Small team-authored dataset (10 briefs, 8 reply/scope cases); confidence intervals are wide and the rules were developed alongside the dataset. It is synthetic and not real-world validation.
- Deterministic engine only (`LLM_PROVIDER=none`, `NLI_ENABLED=false`); results do not measure an LLM-backed or NLI-backed path.
- The baseline language detector is a Round 2 script-level detector evaluated under a 4-class metric; its accuracy is shown for reference only.
- Actor→action precision is 0.7600 and missing-decision precision is 0.8421: the extractor infers some actor actions the gold does not list and raises some generic missing-decision questions that are not relevant; the report exposes both as false positives.
- The headline requirement-extraction score is strict: both type and status must match the gold label. The by-type and by-status tables are diagnostics on aligned pairs and have different denominators; compare each only with its own totals in the JSON, not with the strict headline.
- Scope classification is exact on authored cases; subtle removals, partial modifications and multi-turn conversations are not stressed by 8 cases.
- Evaluation is offline and does not cover HTTP authorization, CSRF, workspace isolation or the UI; those are covered by the backend test suite, the migration test and the browser verification recorded in `ROUND3_FINAL_REPORT.md`.
