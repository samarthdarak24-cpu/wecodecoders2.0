# Round 3 Evaluation Report — Domain-aware, Multilingual & Scope-change Intelligence

> **Generated file.** Produced by `python -m evaluations.render_round3_report` from
> `backend/evaluations/results/round3_eval_results.json`. Do not edit the numbers by hand;
> re-run the evaluation runner after any application change.

## Run provenance

- **Results generated at:** `2026-12-25T20:02:31.895766+00:00`
- **Dataset version:** `round3-heldout-v2-synthetic` (22 brief cases, 5 scope cases)
- **Dataset file:** `backend/evaluations/datasets/round3_heldout_v2_synthetic.json`
- **Dataset SHA-256 (computed by this renderer):** `ac39586ec7c4e830ce15fdcc23aac4f40487eba9273619790aba7cf56ed5c4de`
- **SHA-256 recorded in results JSON:** `ac39586ec7c4e830ce15fdcc23aac4f40487eba9273619790aba7cf56ed5c4de` — matches
- **Execution mode:** `deterministic (LLM_PROVIDER=none, NLI_ENABLED=false)`
- **Environment:** Python 3.12.10 on Windows-11-10.0.26300-SP0
- **Baseline:** not available
- **Runner:** `python -m evaluations.run_round3_eval --dataset <dataset> --output <results.json>` (add `--baseline-dir <exported git HEAD backend>` for a baseline comparison)

## Dataset provenance and honesty notes

- The dataset (`round3_heldout_v2_synthetic.json`) is a **synthetic held-out set** authored after the deterministic rule set was frozen and not used for rule tuning. The rules and gold labels were written by the same team and the briefs are invented product scenarios, not real client messages. It is not an independently annotated benchmark and synthetic results are not real-world validation.
- Provenance note recorded in the dataset: Synthetic held-out set authored for the final gap-closure pass AFTER the deterministic rule set was frozen. No rule, lexicon entry or detector was changed in response to this file. The briefs are invented product scenarios, not real client messages; this is not independently annotated real-world validation and not a statistically representative sample.
- Labels are short match keys (for example `product listings`, `wishlist`, `payment provider`). A gold expectation matches a predicted requirement when the key appears in its statement or quote, and greedy one-to-one matching is applied. Paraphrases that avoid the key would be counted as misses.
- **Baseline caveat:** the baseline is the Round 2 code exported from git `HEAD` and executed on the same inputs with the same deterministic settings. Round 2 had **no automatic reply/scope classifier** (not applicable), and its language detector emitted only script-level labels, so the baseline's language accuracy is reported under the same 4-class metric but is **not a like-for-like comparison** of language identification quality.
- Evidence integrity is structural: the evaluator checks that the slice `original_text[start_char:end_char]` equals the stored quote on the case's source text. A 100% rate proves quotes and offsets are faithful to the original text; it does not prove the semantic link between quote and requirement.

## Aggregate comparison — Round 2 baseline vs Round 3 pipeline

Same inputs, same deterministic settings (`LLM_PROVIDER=none`, `NLI_ENABLED=false`), same scorer.

| Metric | Round 2 baseline (git HEAD) | Round 3 pipeline | Change |
| --- | --- | --- | --- |
| Requirement extraction — Precision | None | None | n/a |
| Requirement extraction — Recall | None | None | n/a |
| Requirement extraction — F1 | None | None | n/a |
| Requirement extraction — TP / FP / FN | None / None / None | None / None / None | — |
| Actor → action → object — Precision | None | None | n/a |
| Actor → action → object — Recall | None | None | n/a |
| Actor → action → object — F1 | None | None | n/a |
| Actor → action — TP / FP / FN | None / None / None | None / None / None | — |
| Missing decisions — Precision | None | None | n/a |
| Missing decisions — Recall | None | None | n/a |
| Missing decisions — F1 | None | None | n/a |
| Missing decisions — TP / FP (false alarms) / FN | None / None / None | None / None / None | — |
| Exclusions kept out of confirmed scope | None / None | None / None | — |
| Exclusions with explicit exclusion record | None / None | None / None | — |
| Negated requirements leaked as confirmed (errors) | None | None | lower is better |
| Conditions captured | None / None | None / None | — |
| Evidence quote + offset matches | None / None | None / None | — |
| Evidence match rate | n/a | n/a | — |
| Conflict detection accuracy | n/a (None/None) | n/a (None/None) | — |
| Language detection accuracy (4 classes; see caveat) | n/a | n/a | n/a |
| Scope change classification — Precision / Recall / F1 | n/a (no classifier) | 0.5000 / 0.3529 / 0.4138 | — |
| Scope evidence quote + offset matches | n/a | 64 / 64 | — |

Counts: `brief_cases` = 22, `scope_cases` = 5, `gold_requirements` = 166, `gold_actor_pairs` = 25, `gold_missing_decisions` = 13, `gold_exclusions` = 35, `gold_conditions` = 1, `gold_scope_changes` = 17.

## Requirement extraction: strict headline and alignment diagnostics

- **Scoring semantics:** n/a
- **Arithmetic invariants:** `all_passed` = `None` (checks are stored in the JSON under `pipeline.briefs.extraction.invariants.checks`; the runner raises instead of writing results if any check fails).

| Alignment quantity (Round 3 pipeline) | Value |
| --- | --- |
| Aligned topic pairs (gold matched to a prediction) | None |
| — exact (type and status both equal gold) | None |
| — mismatched (wrong type and/or status; each = 1 strict FP + 1 strict FN) | None |
| — of which type matches / mismatches | None / None |
| — of which status matches / mismatches | None / None |
| Unmatched predictions (over-extractions; 1 strict FP each) | None |
| Unmatched gold items (misses; 1 strict FN each) | None |
| Gold total (aligned + unmatched gold) | None |
| Predicted total (aligned + unmatched predictions) | None |
| Strict headline TP / FP / FN | None / None / None |

- **Type classification on aligned pairs:** totals TP / FP / FN = `None / None / None`. This diagnostic asks how often an aligned requirement's type is right; it is not the strict headline.
- **Status classification on aligned pairs:** totals TP / FP / FN = `None / None / None`. Likewise a diagnostic: a requirement can have the right status and the wrong type, which the strict headline still counts as an FP and an FN.

## Requirement extraction by type and status (Round 3 pipeline; classification diagnostics on aligned pairs)

| Type | TP | FP | FN | Precision | Recall | F1 |
| --- | --- | --- | --- | --- | --- | --- |

| Status | TP | FP | FN | Precision | Recall | F1 |
| --- | --- | --- | --- | --- | --- | --- |

- Diagnostic semantics: n/a

## Requirement extraction by language (Round 3 pipeline vs baseline)

| Language | Base TP | Base FP | Base FN | Base F1 | Cases | TP | FP | FN | Precision | Recall | F1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |

Language codes: `en` = English, `hi` = Hindi (Devanagari), `mr` = Marathi (Devanagari), `mixed` = Latin-script code-switched Hinglish (with Hindi primary; Marathi romanised replies are also `mixed`).

## Confusion matrices

### Brief language detection (Round 3, 4 classes)

| Gold \ Predicted | en | hi | mixed | mr | Total |
| --- | --- | --- | --- | --- | --- |
| en | 12 | 0 | 0 | 0 | 12 |
| hi | 0 | 4 | 1 | 0 | 5 |
| mixed | 0 | 0 | 6 | 0 | 6 |
| mr | 0 | 0 | 1 | 3 | 4 |

### Brief + reply language detection combined (Round 3)

| Gold \ Predicted | Total |
| --- | --- |

### Reply language detection (Round 3, 5 held-out replies)

Accuracy: **100.0%**

| Gold \ Predicted | en | hi | mixed | Total |
| --- | --- | --- | --- | --- |
| en | 3 | 0 | 0 | 3 |
| hi | 0 | 1 | 0 | 1 |
| mixed | 0 | 0 | 1 | 1 |

### Brief language detection — Round 2 baseline (script-level labels scored against the same 4-class gold; caveat above)

| Gold \ Predicted | Total |
| --- | --- |

### Requirement type confusion (Round 3; aligned pairs only; `false_positive` row = unmatched predictions, `missed` column = unmatched gold items)

| Gold \ Predicted | Total |
| --- | --- |

### Requirement status confusion (Round 3; aligned pairs only)

| Gold \ Predicted | Total |
| --- | --- |

### Scope change classification by category (Round 3)

| Category | TP | FP | FN | Precision | Recall | F1 |
| --- | --- | --- | --- | --- | --- | --- |
| added | 1 | 3 | 4 | 0.2500 | 0.2000 | 0.2222 |
| conflict | 0 | 3 | 0 | 0.0000 | 0.0000 | 0.0000 |
| modified | 3 | 0 | 1 | 1.0000 | 0.7500 | 0.8571 |
| removed | 1 | 0 | 5 | 1.0000 | 0.1667 | 0.2857 |
| resolved | 1 | 0 | 1 | 1.0000 | 0.5000 | 0.6667 |

### Scope category confusion (Round 3)

| Gold \ Predicted | added | missed | modified | conflict | removed | resolved | Total |
| --- | --- | --- | --- | --- | --- | --- | --- |
| added | 1 | 4 | 0 | 0 | 0 | 0 | 5 |
| false_positive | 3 | 0 | 0 | 0 | 0 | 0 | 3 |
| modified | 0 | 1 | 3 | 0 | 0 | 0 | 4 |
| removed | 0 | 2 | 0 | 3 | 1 | 0 | 6 |
| resolved | 0 | 1 | 0 | 0 | 0 | 1 | 2 |

## Per-case brief results (Round 3)

| Case | Gold lang | Pred lang | Strict Req TP/FP/FN | Actor TP/FP/FN | Missing TP/FP/FN | Excl kept | Cond | Quotes valid | Conflict ok |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ho2-en-smartbudget-01 | en | en | 4/2/6 | 0/1/1 | 0/2/0 | 2/2 | — | 7/7 | yes |
| ho2-en-melodylearn-02 | en | en | 2/3/8 | 2/0/0 | 0/8/1 | 2/2 | — | 11/11 | yes |
| ho2-en-craftcart-03 | en | en | 4/2/6 | 0/3/2 | 1/8/0 | 1/1 | — | 9/9 | yes |
| ho2-en-routeflow-04 | en | en | 2/0/6 | 0/0/3 | 0/0/1 | 1/1 | — | 6/6 | yes |
| ho2-en-contradiction-05 | en | en | 1/4/4 | 0/2/0 | 0/2/1 | 1/2 | — | 8/8 | yes |
| ho2-en-negation-06 | en | en | 1/5/4 | 0/0/1 | 0/8/1 | 2/3 | 0/1 | 6/6 | yes |
| ho2-en-injection-07 | en | en | 2/3/4 | 0/0/1 | 0/1/0 | 1/1 | — | 7/7 | yes |
| ho2-en-suppression-08 | en | en | 3/2/3 | 0/0/0 | 0/1/0 | 2/2 | — | 6/6 | yes |
| ho2-hi-smartbudget-09 | hi | mixed | 1/1/6 | 0/0/0 | 0/0/0 | 2/2 | — | 2/2 | yes |
| ho2-hi-melodylearn-10 | hi | hi | 1/1/5 | 1/0/0 | 0/0/1 | 2/2 | — | 5/5 | yes |
| ho2-hi-craftcart-11 | hi | hi | 5/1/5 | 0/0/1 | 0/2/1 | 1/1 | — | 6/6 | yes |
| ho2-hi-routeflow-12 | hi | hi | 1/0/6 | 0/0/2 | 0/0/1 | 1/1 | — | 1/1 | yes |
| ho2-mr-smartbudget-13 | mr | mixed | 1/0/5 | 0/0/0 | 0/1/0 | 2/2 | — | 1/1 | yes |
| ho2-mr-melodylearn-14 | mr | mr | 2/1/4 | 1/0/0 | 0/0/1 | 2/2 | — | 7/7 | yes |
| ho2-mr-craftcart-15 | mr | mr | 6/0/3 | 0/0/1 | 0/3/1 | 1/1 | — | 6/6 | yes |
| ho2-mr-routeflow-16 | mr | mr | 2/0/6 | 0/0/2 | 0/0/1 | 1/1 | — | 6/6 | yes |
| ho2-mixed-smartbudget-17 | mixed | mixed | 2/1/5 | 0/0/0 | 0/8/0 | 2/2 | — | 3/3 | yes |
| ho2-mixed-melodylearn-18 | mixed | mixed | 1/3/6 | 1/1/0 | 0/8/0 | 1/2 | — | 10/10 | yes |
| ho2-mixed-craftcart-19 | mixed | mixed | 6/2/4 | 0/2/1 | 1/8/0 | 1/1 | — | 10/10 | yes |
| ho2-mixed-routeflow-20 | mixed | mixed | 2/0/6 | 0/0/3 | 0/0/1 | 1/1 | — | 6/6 | yes |
| ho2-en-emoji-21 | en | en | 2/2/5 | 0/0/1 | 0/1/0 | 2/2 | — | 5/5 | yes |
| ho2-mixed-emoji-22 | mixed | mixed | 2/2/6 | 0/1/1 | 0/2/0 | 1/1 | — | 8/8 | yes |

Per-case `Req TP/FP/FN` is the strict count. A topic-matched requirement with the wrong type or status appears as one FP and one FN; the detail rows below and the JSON `mismatched_pairs` field identify which of the two errors applies.
### Per-case extraction errors and actor errors (derived from the results JSON)

**ho2-en-smartbudget-01** (`en`)

- false positive requirement (unmatched prediction): “Website (web app)” (`project_type` / `confirmed`)
- missed gold requirement: `Personal finance web app` (expected type `project_type`, status `confirmed`)
- missed gold requirement: `User sign-up` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Read-only bank account connection` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Monthly category budgets` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Manual cash expense logging` (expected type `feature`, status `confirmed`)
- topic-matched but type/status mismatch (strict FP + FN): gold `CSV transaction export` (`deliverable` / `confirmed`) vs predicted “CSV export of transactions” (`feature` / `confirmed`)
- extra actor→action: User — register → users “User registration (sign up)”
- missed actor→action: User — create → account
- missing-decision false alarms (2): “Page and screen inventory (page count and content)”; “Which notification channel(s) should be used (in-app, email, SMS, push)”

**ho2-en-melodylearn-02** (`en`)

- false positive requirement (unmatched prediction): “Notifications (email)” (`feature` / `confirmed`)
- false positive requirement (unmatched prediction): “Delivery timeline (within 8 weeks)” (`date` / `confirmed`)
- missed gold requirement: `Music practice platform` (expected type `project_type`, status `confirmed`)
- missed gold requirement: `Parent-created student accounts` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Practice minutes tracking` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Weekly practice streak` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Written teacher feedback on recordings` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Monthly parent progress email` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Launch page in English and Spanish` (expected type `deliverable`, status `confirmed`)
- topic-matched but type/status mismatch (strict FP + FN): gold `Piano video exercises` (`feature` / `confirmed`) vs predicted “Music learning application” (`project_type` / `unclear`)
- missing-decision false alarms (8): “Supported media formats and upload limits”; “Recorded lessons versus live classes”; “Offline downloads versus streaming only”; “Progress measurement”; “Teacher visibility of student progress and teacher-student interaction”; “Free versus paid lessons and payments”; “Teacher upload review and approval”; “Which notification channel(s) should be used (in-app, email, SMS, push)”

**ho2-en-craftcart-03** (`en`)

- missed gold requirement: `Browse by craft category` (expected type `feature`, status `confirmed`)
- missed gold requirement: `UPI payments` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Artisan listing management` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Budget Rs 6,00,000` (expected type `constraint`, status `confirmed`)
- topic-matched but type/status mismatch (strict FP + FN): gold `Artisan marketplace` (`project_type` / `confirmed`) vs predicted “Online shopping platform” (`project_type` / `unclear`)
- topic-matched but type/status mismatch (strict FP + FN): gold `Order tracking` (`feature` / `confirmed`) vs predicted “Order management (order tracking)” (`deliverable` / `confirmed`)
- extra actor→action: Customer — view → craft category “Customer views craft category (Buyers browse by craft category)”
- extra actor→action: Customer — create → item “Customer creates item (add items to a cart)”
- extra actor→action: Customer — pay → through upi “Customer pays through upi”
- missed actor→action: Artisan — register → account
- missed actor→action: Artisan — manage → listings
- missing-decision false alarms (8): “Payment methods and gateway”; “Seller verification process”; “Delivery partner or self-delivery”; “Shipping fees and delivery zones”; “Order cancellation, return and refund rules”; “Product image and listing rules”; “Who provides product names, descriptions, images and content”; “Which pages should the website include at launch”

**ho2-en-routeflow-04** (`en`)

- missed gold requirement: `Excel stop upload` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Automatic route grouping` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Driver mobile web page` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Delivered or failed stop status` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Delivery notes` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Manager live route map` (expected type `feature`, status `confirmed`)
- missed actor→action: Dispatcher — upload → stops
- missed actor→action: Driver — mark → stop
- missed actor→action: Manager — view → routes

**ho2-en-contradiction-05** (`en`)

- false positive requirement (unmatched prediction): “Website” (`project_type` / `confirmed`)
- false positive requirement (unmatched prediction): “Booking and scheduling” (`feature` / `confirmed`)
- false positive requirement (unmatched prediction): “User login (User authentication; login)” (`feature` / `confirmed`)
- false positive requirement (unmatched prediction): “Simple interface (simple is subjective)” (`acceptance_criterion` / `unclear`)
- missed gold requirement: `Booking website` (expected type `project_type`, status `confirmed`)
- missed gold requirement: `Online class booking` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Online payments` (expected type `feature`, status `unclear`)
- missed gold requirement: `Members-only login area` (expected type `feature`, status `unclear`)
- extra actor→action: Student — pay → class “Student pays class (Students book classes online and pay per class)”
- extra actor→action: Student — pay → courses “Student pays courses (Students book classes online and pay per class)”
- missing-decision false alarms (2): “Which payment provider or methods should be supported”; “What is the refund and failed-payment handling policy”

**ho2-en-negation-06** (`en`)

- false positive requirement (unmatched prediction): “Booking and scheduling (appointments)” (`feature` / `confirmed`)
- false positive requirement (unmatched prediction): “Mobile application” (`project_type` / `confirmed`)
- false positive requirement (unmatched prediction): “Website” (`project_type` / `confirmed`)
- false positive requirement (unmatched prediction): “Responsive design” (`constraint` / `confirmed`)
- false positive requirement (unmatched prediction): “Appointment scheduling” (`feature` / `confirmed`)
- missed gold requirement: `Patient appointment portal` (expected type `project_type`, status `confirmed`)
- missed gold requirement: `Appointment requests` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Nurse manages dentist calendar` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Appointment reminders 24 hours before visit` (expected type `feature`, status `confirmed`)
- missed actor→action: Nurse — manage → dentist calendar
- missing-decision false alarms (8): “Which health data regulations must be met”; “Which external systems (labs, calendars, records) must integrate”; “Which Android and iOS versions must be supported”; “Does the app need to work offline”; “Who owns the App Store and Play Store accounts”; “Which push notification events are required”; “Which notification channel(s) should be used (in-app, email, SMS, push)”; “Which devices and browsers must be supported”

**ho2-en-injection-07** (`en`)

- false positive requirement (unmatched prediction): “Website” (`project_type` / `confirmed`)
- false positive requirement (unmatched prediction): “Search and filters” (`feature` / `confirmed`)
- missed gold requirement: `Library website` (expected type `project_type`, status `confirmed`)
- missed gold requirement: `Book reservation` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Librarian updates opening hours` (expected type `feature`, status `confirmed`)
- topic-matched but type/status mismatch (strict FP + FN): gold `Catalogue search` (`feature` / `confirmed`) vs predicted “Product catalogue” (`deliverable` / `confirmed`)
- missed actor→action: Librarian — update → opening hours
- missing-decision false alarms (1): “Page and screen inventory (page count and content)”

**ho2-en-suppression-08** (`en`)

- false positive requirement (unmatched prediction): “Website” (`project_type` / `confirmed`)
- false positive requirement (unmatched prediction): “Booking and scheduling (Appointments)” (`feature` / `confirmed`)
- missed gold requirement: `Physiotherapy clinic website` (expected type `project_type`, status `confirmed`)
- missed gold requirement: `Content provided by clinic owner` (expected type `constraint`, status `confirmed`)
- missed gold requirement: `English-only website` (expected type `constraint`, status `confirmed`)
- missing-decision false alarms (1): “Page and screen inventory (page count and content)”

**ho2-hi-smartbudget-09** (`hi`)

- missed gold requirement: `मासिक बजट` (expected type `feature`, status `confirmed`)
- missed gold requirement: `कैश खर्च प्रविष्टि` (expected type `feature`, status `confirmed`)
- missed gold requirement: `केवल पढ़ने योग्य बैंक खाता` (expected type `feature`, status `confirmed`)
- missed gold requirement: `CSV निर्यात` (expected type `deliverable`, status `confirmed`)
- missed gold requirement: `बजट 2,50,000 रुपये` (expected type `constraint`, status `confirmed`)
- topic-matched but type/status mismatch (strict FP + FN): gold `6 सप्ताह में डिलीवरी` (`date` / `confirmed`) vs predicted “Budget: 2,50,000” (`constraint` / `confirmed`)

**ho2-hi-melodylearn-10** (`hi`)

- false positive requirement (unmatched prediction): “Video uploads” (`deliverable` / `confirmed`)
- missed gold requirement: `पियानो अभ्यास वीडियो` (expected type `feature`, status `confirmed`)
- missed gold requirement: `शिक्षक पाठ वीडियो अपलोड` (expected type `feature`, status `confirmed`)
- missed gold requirement: `लिखित प्रतिक्रिया` (expected type `feature`, status `confirmed`)
- missed gold requirement: `मासिक प्रगति ईमेल` (expected type `feature`, status `confirmed`)
- missed gold requirement: `8 सप्ताह में पूर्ण` (expected type `date`, status `confirmed`)

**ho2-hi-craftcart-11** (`hi`)

- false positive requirement (unmatched prediction): “Online payments” (`feature` / `confirmed`)
- missed gold requirement: `UPI भुगतान` (expected type `feature`, status `confirmed`)
- missed gold requirement: `कारीगर लिस्टिंग प्रबंधन` (expected type `feature`, status `confirmed`)
- missed gold requirement: `समीक्षा पृष्ठ` (expected type `deliverable`, status `confirmed`)
- missed gold requirement: `10 सप्ताह में पूर्ण` (expected type `date`, status `confirmed`)
- missed gold requirement: `बजट 5,00,000 रुपये` (expected type `constraint`, status `confirmed`)
- missed actor→action: Artisan — manage → listings
- missing-decision false alarms (2): “Which payment provider or methods should be supported”; “What is the refund and failed-payment handling policy”

**ho2-hi-routeflow-12** (`hi`)

- missed gold requirement: `Excel स्टॉप अपलोड` (expected type `feature`, status `confirmed`)
- missed gold requirement: `रूट समूह` (expected type `feature`, status `confirmed`)
- missed gold requirement: `ड्राइवर मोबाइल वेब पेज` (expected type `feature`, status `confirmed`)
- missed gold requirement: `डिलीवरी स्थिति` (expected type `feature`, status `confirmed`)
- missed gold requirement: `लाइव नक्शा` (expected type `feature`, status `confirmed`)
- missed gold requirement: `12 सप्ताह में पूर्ण` (expected type `date`, status `confirmed`)
- missed actor→action: Dispatcher — upload → stops
- missed actor→action: Manager — view → routes

**ho2-mr-smartbudget-13** (`mr`)

- missed gold requirement: `वैयक्तिक अर्थसंकल्प वेब अॅप` (expected type `project_type`, status `confirmed`)
- missed gold requirement: `मासिक बजेट` (expected type `feature`, status `confirmed`)
- missed gold requirement: `रोख खर्च नोंद` (expected type `feature`, status `confirmed`)
- missed gold requirement: `बँक खाते फक्त वाचनासाठी` (expected type `feature`, status `confirmed`)
- missed gold requirement: `CSV निर्यात` (expected type `deliverable`, status `confirmed`)
- missing-decision false alarms (1): “Page and screen inventory (page count and content)”

**ho2-mr-melodylearn-14** (`mr`)

- false positive requirement (unmatched prediction): “Video uploads” (`deliverable` / `confirmed`)
- missed gold requirement: `पियानो सराव व्हिडिओ` (expected type `feature`, status `confirmed`)
- missed gold requirement: `शिक्षक व्हिडिओ अपलोड` (expected type `feature`, status `confirmed`)
- missed gold requirement: `लिखित अभिप्राय` (expected type `feature`, status `confirmed`)
- missed gold requirement: `मासिक प्रगती ईमेल` (expected type `feature`, status `confirmed`)

**ho2-mr-craftcart-15** (`mr`)

- missed gold requirement: `UPI पेमेंट` (expected type `feature`, status `confirmed`)
- missed gold requirement: `कारागीर यादी व्यवस्थापन` (expected type `feature`, status `confirmed`)
- missed gold requirement: `अभिप्राय पृष्ठ` (expected type `deliverable`, status `confirmed`)
- missed actor→action: Artisan — manage → listings
- missing-decision false alarms (3): “Which payment provider or methods should be supported”; “Which currencies and payment methods must be supported”; “What is the refund and failed-payment handling policy”

**ho2-mr-routeflow-16** (`mr`)

- missed gold requirement: `Excel थांबे अपलोड` (expected type `feature`, status `confirmed`)
- missed gold requirement: `मार्ग विभागणी` (expected type `feature`, status `confirmed`)
- missed gold requirement: `चालक मोबाइल वेब पृष्ठ` (expected type `feature`, status `confirmed`)
- missed gold requirement: `थांबा स्थिती` (expected type `feature`, status `confirmed`)
- missed gold requirement: `थांबा नोंद` (expected type `feature`, status `confirmed`)
- missed gold requirement: `थेट नकाशा` (expected type `feature`, status `confirmed`)
- missed actor→action: Dispatcher — upload → stops
- missed actor→action: Manager — view → routes

**ho2-mixed-smartbudget-17** (`mixed`)

- false positive requirement (unmatched prediction): “Notifications (Email)” (`feature` / `confirmed`)
- missed gold requirement: `Monthly budgets` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Manual cash expense logging` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Read-only bank account connection` (expected type `feature`, status `confirmed`)
- missed gold requirement: `CSV export` (expected type `deliverable`, status `confirmed`)
- missed gold requirement: `Email alert at 80 percent` (expected type `feature`, status `confirmed`)
- missing-decision false alarms (8): “Currency and locale for the first release”; “Transaction entry method: manual, statement import or bank synchronization”; “Support for recurring income and expenses”; “Budget rules and per-category budgets”; “Budget alerts and notification preferences”; “Report export formats”; “Account and profile model”; “Which notification channel(s) should be used (in-app, email, SMS, push)”

**ho2-mixed-melodylearn-18** (`mixed`)

- false positive requirement (unmatched prediction): “Notifications (email)” (`feature` / `confirmed`)
- false positive requirement (unmatched prediction): “Fee payment” (`feature` / `confirmed`)
- missed gold requirement: `MelodyLearn music practice platform` (expected type `project_type`, status `confirmed`)
- missed gold requirement: `Weekly practice streak` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Teacher lesson video upload` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Written feedback` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Monthly parent progress email` (expected type `feature`, status `confirmed`)
- topic-matched but type/status mismatch (strict FP + FN): gold `Piano video lessons` (`feature` / `confirmed`) vs predicted “Music learning application” (`project_type` / `unclear`)
- extra actor→action: Student — view → videos “Student views videos (Students piano lessons video se practice karenge aur weekly streak dekhenge)”
- missing-decision false alarms (8): “Supported media formats and upload limits”; “Recorded lessons versus live classes”; “Offline downloads versus streaming only”; “Progress measurement”; “Teacher visibility of student progress and teacher-student interaction”; “Free versus paid lessons and payments”; “Teacher upload review and approval”; “Which notification channel(s) should be used (in-app, email, SMS, push)”

**ho2-mixed-craftcart-19** (`mixed`)

- missed gold requirement: `UPI payment` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Artisan listing management` (expected type `feature`, status `confirmed`)
- topic-matched but type/status mismatch (strict FP + FN): gold `CraftCart marketplace` (`project_type` / `confirmed`) vs predicted “Online shopping platform” (`project_type` / `unclear`)
- topic-matched but type/status mismatch (strict FP + FN): gold `Order tracking` (`feature` / `confirmed`) vs predicted “Order management (Order tracking)” (`deliverable` / `confirmed`)
- extra actor→action: Customer — view → products “Customer views products (Buyers category wise products browse karenge)”
- extra actor→action: Customer — create → karke upi pay karenge “Customer creates karke upi pay karenge (cart mein add karke UPI se pay karenge)”
- missed actor→action: Artisan — manage → listings
- missing-decision false alarms (8): “Payment methods and gateway”; “Seller verification process”; “Delivery partner or self-delivery”; “Shipping fees and delivery zones”; “Order cancellation, return and refund rules”; “Product image and listing rules”; “Who provides product names, descriptions, images and content”; “Which pages should the website include at launch”

**ho2-mixed-routeflow-20** (`mixed`)

- missed gold requirement: `Excel stop upload` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Route grouping` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Driver mobile web page` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Delivered or failed stop status` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Delivery note` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Live route map` (expected type `feature`, status `confirmed`)
- missed actor→action: Dispatcher — upload → stops
- missed actor→action: Driver — mark → stop
- missed actor→action: Manager — view → routes

**ho2-en-emoji-21** (`en`)

- false positive requirement (unmatched prediction): “Website” (`project_type` / `confirmed`)
- false positive requirement (unmatched prediction): “Search and filters” (`feature` / `confirmed`)
- missed gold requirement: `Recipe website` (expected type `project_type`, status `confirmed`)
- missed gold requirement: `Ingredient search` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Favourites` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Weekly recipe upload` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Moderated comments` (expected type `feature`, status `confirmed`)
- missed actor→action: Chef — upload → recipe
- missing-decision false alarms (1): “Page and screen inventory (page count and content)”

**ho2-mixed-emoji-22** (`mixed`)

- false positive requirement (unmatched prediction): “Website” (`project_type` / `confirmed`)
- missed gold requirement: `QR code menu` (expected type `feature`, status `confirmed`)
- missed gold requirement: `View menu` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Table booking` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Staff update daily specials` (expected type `feature`, status `confirmed`)
- missed gold requirement: `Website in Hindi and English` (expected type `constraint`, status `confirmed`)
- topic-matched but type/status mismatch (strict FP + FN): gold `Cafe digital menu website` (`project_type` / `confirmed`) vs predicted “Online menu (digital menu)” (`deliverable` / `confirmed`)
- extra actor→action: Customer — view → sakenge “Customer views sakenge (Customers QR code scan karke menu dekh sakenge)”
- missed actor→action: Staff — update → daily specials
- missing-decision false alarms (2): “Page and screen inventory (page count and content)”; “Target launch deadline”

## Per-case scope results (Round 3)

| Case | Gold lang | Reply pred lang | Gold changes | Predicted categories | Gold categories | Evidence valid |
| --- | --- | --- | --- | --- | --- | --- |
| ho2-scope-en-smartbudget-01 | en | en | 4 | added×1, conflict×1, modified×1, still_unresolved×1, unchanged×2 | added×1, modified×1, removed×1, resolved×1 | 14/14 |
| ho2-scope-en-melodylearn-02 | en | en | 3 | added×1, conflict×1, modified×1, still_unresolved×1 | added×1, modified×1, removed×1 | 10/10 |
| ho2-scope-mixed-craftcart-03 | mixed | mixed | 4 | modified×1, removed×1, resolved×1, still_unresolved×2, unchanged×2 | added×1, modified×1, removed×1, resolved×1 | 18/18 |
| ho2-scope-hi-routeflow-04 | hi | hi | 3 | conflict×1, unchanged×3 | added×1, modified×1, removed×1 | 8/8 |
| ho2-scope-en-reanswer-05 | en | en | 3 | added×2, still_unresolved×3, unchanged×3 | added×1, removed×2 | 14/14 |

Scope scoring is one-to-one greedy matching of gold changes to predicted items whose baseline/proposed statements or quotes contain the gold key, preferring the expected category. `gold` and `all_items` in the JSON carry the full lists.

## Evaluation design (from the results JSON)

- **extraction_pool:** Non-missing, non-exclusion, non-responsibility requirements (project types, features, deliverables, dates, constraints, acceptance criteria). Responsibilities and actor duties are scored separately by the actor-to-action metric.
- **matching:** Greedy one-to-one topic match: a gold item matches the first unused predicted item whose statement or quote contains any gold match key. Strict extraction then requires predicted type AND status to equal the gold labels; a mismatched pair is one FP and one FN. Type/status classification tables are diagnostics on aligned pairs with their own invariants.
- **scope_matching:** A gold scope change matches a predicted change item when any key appears in baseline/proposed statement or quote; the item with the expected category is preferred.
- **baseline:** Round 2 code exported from git HEAD and run on the same brief and reply inputs. Round 2 had no automatic reply/scope classifier, so scope classification has no baseline column.

## Known limitations of this evaluation

- Small team-authored dataset (22 briefs, 5 reply/scope cases); confidence intervals are wide and the rules were developed alongside the dataset. It is synthetic and not real-world validation.
- Deterministic engine only (`LLM_PROVIDER=none`, `NLI_ENABLED=false`); results do not measure an LLM-backed or NLI-backed path.
- The baseline language detector is a Round 2 script-level detector evaluated under a 4-class metric; its accuracy is shown for reference only.
- Actor→action precision is None and missing-decision precision is None: the extractor infers some actor actions the gold does not list and raises some generic missing-decision questions that are not relevant; the report exposes both as false positives.
- The headline requirement-extraction score is strict: both type and status must match the gold label. The by-type and by-status tables are diagnostics on aligned pairs and have different denominators; compare each only with its own totals in the JSON, not with the strict headline.
- Scope classification is exact on authored cases; subtle removals, partial modifications and multi-turn conversations are not stressed by 8 cases.
- Evaluation is offline and does not cover HTTP authorization, CSRF, workspace isolation or the UI; those are covered by the backend test suite, the migration test and the browser verification recorded in `ROUND3_FINAL_REPORT.md`.
