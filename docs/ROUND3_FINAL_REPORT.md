# Round 3 Final Report — BriefReady

> **SUPERSEDED — historical pre-final Round 3 snapshot (no longer current evidence).**
> Figures and run IDs in this file are older than the fresh final verification
> pass: 237 backend tests passed (0 skipped, incl. opt-in live Ollama and local
> real PostgreSQL 16.2), live API `BR-E2E-20261225T170301Z` 75/75 PASS
> (1206/1206 assertions), browser `BR-UI-20261225T170559Z` 24/24 PASS, local
> PostgreSQL 16.2 verified at Alembic head `f4b2a9c7d1e3` (41 tables), and
> evaluation generated `2026-12-25T17:12:41Z`. For current evidence see
> [`ROUND3_MASTER_REPAIR_FINAL_REPORT.md`](ROUND3_MASTER_REPAIR_FINAL_REPORT.md),
> [`E2E_VALIDATION_REPORT.md`](E2E_VALIDATION_REPORT.md),
> [`ROUND3_EVAL_REPORT.md`](ROUND3_EVAL_REPORT.md), and
> `artifacts/e2e/MASTER_TEST_SUMMARY.md`. A pre-final copy is preserved at
> `artifacts/e2e/history/2026-12-25_round3_partM/docs/ROUND3_FINAL_REPORT.md`.

**Date:** 2026-12-25 (IST) · **Round 2 baseline commit:** `67561413fe974485af6cd52391eceb09f98a4d36` (all Round 3 work is uncommitted on top of it)
**Environment used for the final checks:** Python 3.12.10, Node v26.15.1, npm 11.21.3, Windows 11 (`Windows-11-10.0.26300-SP0`), deterministic engine (`LLM_PROVIDER=none`, `NLI_ENABLED=false`), SQLite.
**Evaluation companion:** [`ROUND3_EVAL_REPORT.md`](./ROUND3_EVAL_REPORT.md) (generated, not hand-edited).

Round 3 adds the three commitments on top of the Round 2 request-to-brief workflow and Project Studio. The stack is unchanged: Next.js 15.5.31 / React 19 / TypeScript / Tailwind 3 / Tiptap / Monaco / lucide-react on the front end; FastAPI / SQLAlchemy 2 / Pydantic v2 / Alembic on Python 3.12 with SQLite default.

---

## 1. What was implemented

### 1.1 Advanced Living Scope Ledger

- **Immutable ledger of client messages:** every request stores its initial message as sequence 1 (`initial_request`) and each later client reply as a new `client_reply` row. There is no edit/delete API for messages; the UI labels every message **Immutable**.
- **Compare against the latest approved baseline without altering it:** posting a reply compares it to the highest approved `Brief` version and stores a `ScopeChangeSet` with per-item proposals. The baseline brief row is untouched until finalization. History records the actor, timestamp, decision, reason and version references.
- **Classification:** `added`, `removed`, `modified`, `unchanged`, `resolved`, `still_unresolved`, `conflict`. Decidable categories are `added`, `removed`, `modified`, `resolved`, `conflict`; informational categories (`unchanged`, `still_unresolved`, and conflict items without a decision) are marked `not_required`.
- **Side-by-side review:** the Scope Changes tab shows the approved-baseline requirement (statement, type, status, exact quote, offsets) beside the proposed requirement (statement, type, status, exact quote, offsets) plus the rationale and evidence-based impact. Offsets are validated against stored source text; baseline items that originated in an earlier reply are resolved against the stored message history rather than mislabelled.
- **Evidence-based impact:** budget and schedule impact are reported as *not estimated* unless the brief actually records a budget/rate card or a delivery baseline to compare against; no budget or schedule numbers are invented. Scope effects describe whether an approved item is added, removed or retained.
- **Decisions:** per-item Accept/Reject (reject requires a non-empty reason, enforced in the UI and by the API with 422), bulk accept/reject for all pending decidable items, and finalization.
- **Finalization:** allowed only when no decidable item is pending and at least one item is accepted. It creates a **new immutable approved Brief version** (next version number, `parent_version`, `source="scope_change"`, `change_set_id`) containing only accepted changes; rejected items stay in the ledger history with their reason and `resulting_version = null`. Finalizing an empty/partly-pending set is rejected.
- **Whole-proposal rejection:** rejects the change set with a required reason, leaves the approved baseline untouched and keeps the proposal in history.
- **Audit:** every step is written to the hash-chained workspace audit (`scope_change_created`, `scope_change_item_decided`, `scope_change_finalized`, `scope_change_rejected`).

**Browser-observed proof** (Sweet Crumbs demo request, approved brief v1 as baseline):

1. Reply *“Please add a customer review page and a blog section. Remove order tracking. Remove the wishlist. The payment provider will be Razorpay. Delivery should be in 25 days.”* produced 16 classified items: 4 accepted, 1 rejected, 11 informational, 5 pending at creation.
2. Rejection controls are disabled while the per-item reason is empty and enabled once a reason is typed. The delivery item was rejected with *“Delivery date still needs confirmation with the client.”*
3. Bulk accept accepted the remaining 4 pending items with a reason; finalize created **approved Brief v2** (`parent_version = 1`, `source = scope_change`, `change_set_id = 8df4cdc2…`). A direct SQLite read confirmed v1 and v2 both exist and are unchanged, v1 has no Round 3 additions and v2 contains *Payment provider: Razorpay*, *Customer reviews*, *Blog section*, does not contain the removed *Order tracking* item, and does not contain the rejected 25-day delivery.
4. A second reply (*“Add a live chat widget for sales questions. Remove the blog section. Delivery should be in 10 days.”*) created a 12-item proposal with 3 pending items. **Reject proposal** moved it to `rejected` with the reason recorded; the baseline stayed **approved Brief v2**, the brief endpoint still returned version 2, and the rejected proposal remained in the list with its decision (`baseline v2`, result `null`). Message history contained 3 immutable messages.
5. Audit chain at the end of the browser session: **50 events, `valid: true`, no broken link**; actions included `scope_change_created` ×2, `scope_change_item_decided` ×5, `scope_change_finalized` ×1, `scope_change_rejected` ×1.

### 1.2 Domain-aware and multilingual intelligence

- **Languages and scripts:** detection distinguishes `en`, `hi` (Devanagari), `mr` (Devanagari), and `mixed` Latin-script code-switched Hinglish, with script/components, romanised flag, confidence and an explicit note. English, Hindi, Marathi and Hinglish deterministic rules are supported; romanised Marathi falls back to English where no vetted template exists and the fallback is flagged.
- **Domain profiles:** 23 domain profiles (web, mobile, SaaS, AI/ML, data engineering, API backend, IoT/embedded, robotics, hardware/software, e-commerce, food delivery, real estate, productivity, business, healthcare, fintech, edtech, ERP, cloud/DevOps, cybersecurity, blockchain, desktop, research) with evidence and a generic fallback. The user can confirm or override the domain (`PATCH /api/requests/{id}/project-profile`); override and confirmation are persisted on the request and included in re-analysis, and the action is audited (`project_profile_confirmed`).
- **Atomic extraction:** coordinated clauses are split into atomic requirements (e.g. actor duties), with conditions, exclusions/negated requests kept out of confirmed scope, and `actor → action → object` metadata attached to requirements. `actor_action` is a boolean flag on the API; the UI shows actor→action pairs and excluded/conditional items in the Language & Domain Intelligence panel.
- **Evidence integrity:** quotes and character offsets always refer to the original source text; translations/rendered questions are stored separately (`source_text`, `translated`, `translation_note`) and never overwrite the source quote. Questions without a vetted template remain English and are explicitly counted.
- **Held-out evaluation:** a 10-brief / 8-reply held-out set (`round3-heldout-v1`, SHA-256 `a05b18a5553bd6d839603a97f875b29304bf0c9812e6b0bcb172652b12bac05b`) is scored against the Round 2 baseline exported from git `HEAD`. The full tables, confusion matrices and honesty notes are in `ROUND3_EVAL_REPORT.md`; key figures are repeated in §2.2.

**Browser-observed proof** (Hinglish request *“Hamare coaching classes ke liye ek school management system chahiye…”*):

- Detected `mixed`, primary Hindi (हिन्दी), Latin script, code-switched Yes, romanised Yes, confidence 70%; note explains that deterministic rules support it and offsets stay on the original text.
- Domain detected **Education technology**; owner changed the select to `edtech`, ticked **I confirm this domain**, and saved. The re-analysis persisted `domain_override = edtech`, `domain_confirmed = true`, displayed “override: edtech · domain confirmed”, and the backend audit recorded `project_profile_confirmed`.
- 4 clarifying questions were rendered in the detected language (mixed), with the rest kept in English and explicitly flagged.
- Actor→action panel listed 5 pairs (Teacher mark→attendance, Teacher upload→results, Student view→results, Admin manage→courses, Admin manage→users) and exclusions listed *Online payments* (“payment”) and *Fee payment* (“fee”).

### 1.3 Secure collaborative workspaces

- **Authentication:** register/login/logout, password strength validation, salted **scrypt** password hashing (PBKDF2-SHA256 verification fallback), server-managed sessions with random 256-bit tokens whose **SHA-256 digest only** is stored, 12-hour session expiry, `briefready_session` cookie (`HttpOnly`, `SameSite` configurable, `Secure` setting for production) and a separate `briefready_csrf` cookie whose value must be echoed in `X-CSRF-Token` on unsafe methods (Bearer-authenticated calls skip CSRF). Logout deletes the server session and clears cookies. Unknown/expired sessions yield 401; the API client emits an unauthorized event and the UI returns to the sign-in screen.
- **Workspaces:** workspaces have an owner and memberships; create/rename workspace, list workspaces, switch workspace. `X-Workspace-Id` / `?workspace_id=` selects the active workspace. Cross-workspace resource access is denied (tenant isolation covered by backend tests and observed with a second workspace returning an empty request list).
- **Roles and permissions:** owner, admin, editor, reviewer, viewer. The authorization pipeline on every protected API is authentication → active membership → workspace/project resolution → permission check, deny by default. Unauthorised calls return 401/403 without leaking resource data. Role rules: owner all; admin all by default but cannot grant owner/admin or modify the owner/other admins; editor can create/edit/propose/comment/studio-edit but cannot approve by default; reviewer can comment/audit and can be granted approvals per project; viewer is strictly read-only and extra grants are ignored.
- **Invitations:** email-bound, role-bound, single-use, expiring (72 h default) invitation links with a one-time raw token (returned only at creation), server-stored SHA-256 digest, revocation and status (`pending`, `accepted`, `revoked`). Registration via an invite link joins the invited workspace with the invited role.
- **Project-level access overrides:** per project and per member: replace the role, add extra grants (`approve_changes`, `edit`, `manage_members`, `manage_project`, `manage_providers`) or deny access. The owner is never restrictable or changeable (API returns 403). Viewer role ignores extra grants. Non-managers can see only their own effective access.
- **Audit chain:** workspace audit stores each event with actor, action, target, timestamp, `seq`, `prev_hash` and `event_hash`; `GET /api/workspaces/{id}/audit` returns the events plus a chain verification (`valid`, `event_count`, `broken_at`, `chain_head`). Access-denied attempts are audited too.
- **UI:** new sign-in/register screen with invite banner and local demo-account chips; top bar shows workspace selector, role badge, Team button and logout; Team panel exposes Members, Invitations, Project access and Audit trail according to permissions; role-aware buttons/inputs across the workspace (New, Analyze, editor read-only mode, Save/Approve, scope reply/decisions, project profile editing, delete).
- **Project-scoped UI gating:** the front end resolves the signed-in user's effective permissions for the selected project from `GET /api/projects/{id}/access`, so project role overrides, grants and denials steer the buttons exactly as the backend policy does. Workspace-level actions (create request, workspace/member administration) remain workspace-level. If the lookup fails, project-scoped actions fail closed.

**Browser-observed proof:**

| Check | Observed result |
| --- | --- |
| Unauthenticated visit | Auth screen shown (`Sign in to BriefReady`); reload restores the session when signed in. |
| Demo owner login | Role badge **Owner**, 18 permissions, 5 seeded members. |
| Workspace switch | Created a second workspace via API; UI selector switched to it (empty requests overview), primary workspace still had 2 requests; API counts with explicit workspace header: secondary 0, primary 2; switched back successfully. |
| Member role change | Demo Viewer → Reviewer → Viewer; toast confirmed each change; owner row has no role select and is locked. |
| Invitation + registration | Created invite link for `round3.editor@example.com` (editor) — raw link shown once; second invite `round3.revoke@example.com` revoked from the UI (status `revoked`). Logged out, opened the invite URL, saw the invite banner with pre-filled email, registered *Round Three Editor*, landed in the workspace with role **Editor** and URL query cleared. |
| Editor gating | Brief editor editable, Save enabled, **Approve disabled**; reply composer enabled; no accept/bulk/finalize controls. Team tabs only Members / Project access / Audit trail; 0 editable role selects; members shown read-only. API with editor session: approve, finalize, decide, invite, role change, project access, delete → **403**; audit → 200. |
| Viewer gating | New disabled, Analyze disabled, profile controls disabled, editor `contenteditable="false"`, Save/Approve disabled, reply input disabled, no decision buttons; Team shows Members / Project access / Audit trail (read-only). API with viewer session: reply, decide, finalize, analyze, profile update → **403**; audit → 200. Effective permissions `["audit.view","view"]`. |
| Project override (grant) | Owner grants `approve_changes` to Demo Reviewer on Sweet Crumbs via UI; API override `{role:null, permissions:["approve_changes"], denied:false}`; reviewer effective permissions include `brief.approve`, `scope.approve`, `studio.approve`. Signed in as Demo Reviewer: **Approve enabled** on Sweet Crumbs, **Approve disabled** on the Coaching request (no override). |
| Project override (viewer ignored) | `PUT` stored `["approve_changes","edit"]` on Demo Viewer; effective permissions remained `["audit.view","view"]`. |
| Project override (deny) | Denied Demo Editor on Sweet Crumbs: `denied: true`, `effective_permissions: []`; cleared afterwards (restored 9 permissions). |
| Owner protection | `PUT` override for the owner → **403** “The workspace owner's access cannot be restricted or changed”; owner still had 18 permissions and no override. |
| Audit trail UI | “Hash chain verified · 50 event(s)”, head hash shown, refresh works; final API verification `valid: true`, `event_count: 50`, `chain_head f092eb6447911be3c7d3f74d7047e2c92b85bcc8f9382e031002ea6ff47856f8`. |

### 1.4 Round 2 continuity

- The request→analysis→brief workflow still works: the Hinglish request was created from **New request**, analysed, domain-confirmed/re-analysed, scope finalised and approved; the demo request already had an approved brief.
- [Project Studio](/studio) was opened in the browser after the Round 3 build: it lists both projects, shows the approved-baseline/SRS/Prompt/Build tabs and made 0 console errors. Backend studio permission checks were extended to the Round 3 policy (studio.edit/studio.approve).

---

## 2. Final verification evidence

### 2.1 Backend test suite

- Command (from `briefready/backend`): `python -m pytest -q --tb=short` (with `PYTHONIOENCODING=utf-8`).
- Result: **exit code 0; 158 tests collected and passed** (72 + 72 + 14 progress dots in the final log `C:\Users\darak\AppData\Local\Temp\opencode\round3_pytest_final.txt`; collection count confirmed with `pytest --collect-only -q` = 158 across 21 test files).
- Final full run was after the last backend code change (response schemas + migration + engine). It covers:
  - Round 2 behaviour (pipeline, quality, brief versions, proposed changes, studio integration, usage, etc.).
  - Round 3 auth/workspaces/permissions/invitations/access/audit (`test_auth_workspaces.py`), scope ledger (`test_scope_changes.py`), security/CSRF/cookie checks (`test_security_round3.py`).
  - Multilingual/domain/actor/exclusion/eval-consistency (`test_multilingual_round3.py`, 15 tests) — including a test that the API preserves Round 3 metadata (`actor`, `action`, `object`, `actor_action`, `exclusion`, `language`, question translation fields) and a test that the stored evaluation JSON matches a fresh recomputation.
  - Alembic migration (`test_migration_round3.py`): real Alembic CLI `upgrade` from Round 2 to head on a temp SQLite database with legacy request/analysis/brief rows, `init_db()` bootstrap (demo workspace backfill, source message, 5 demo users, sample project), `downgrade` to Round 2 keeping rows, and re-upgrade.
- Migration revision: `backend/alembic/versions/7c1d9e4a2b6f_round3_workspaces_scope_studio.py` (revises `eea9aefef66b`), additive columns on requests/projects/briefs plus the new Round 3 tables.

### 2.2 Evaluation (baseline vs updated, same held-out inputs)

- Command: `python -m evaluations.run_round3_eval --baseline-dir "C:\Users\darak\AppData\Local\Temp\opencode\briefready_baseline\backend"` (baseline = Round 2 code exported from git HEAD). Exit 0, `baseline_available: true`, results generated at **2026-12-25T03:32:13.931130+00:00**.
- Report regeneration: `python -m evaluations.render_round3_report` wrote `docs/ROUND3_EVAL_REPORT.md` (18,241 characters) from the results JSON and re-computed the dataset SHA-256: **`a05b18a5553bd6d839603a97f875b29304bf0c9812e6b0bcb172652b12bac05b` — matches the JSON**.
- Dataset counts: 10 brief cases, 8 scope cases, 58 gold requirements, 19 gold actor pairs, 16 gold missing decisions, 5 gold exclusions, 2 gold conditions, 32 gold scope changes.

| Metric | Round 2 baseline | Round 3 pipeline |
| --- | --- | --- |
| Requirement extraction — Precision / Recall / F1 | 0.6486 / 0.4138 / 0.5053 (tp 24, fp 13, fn 34) | **0.8571 / 0.9310 / 0.8926** (tp 54, fp 9, fn 4) |
| Actor → action → object — P / R / F1 | 0.0000 / 0.0000 / 0.0000 (tp 0, fp 0, fn 19) | **0.7037 / 1.0000 / 0.8261** (tp 19, fp 8, fn 0) |
| Missing decisions — P / R / F1 | 0.5000 / 0.6250 / 0.5556 (tp 10, fp 10, fn 6) | **0.4286 / 0.9375 / 0.5882** (tp 15, fp 20, fn 1) |
| Exclusions kept out of confirmed scope | 3 / 5 (2 negated leaks, 0 explicit records) | **5 / 5 (0 leaks, 5 explicit records)** |
| Conditions captured | 0 / 2 | **2 / 2** |
| Evidence quote + offset matches | 47 / 47 (100%) | **108 / 108 (100%)** |
| Conflict detection | 10 / 10 | **10 / 10** |
| Language detection accuracy (brief + reply, 18 cases) | 0.10 (script-level labels; caveat) | **1.00** (18/18: en 7, hi 4, mixed 4, mr 3) |
| Reply language detection (8 replies) | n/a (no reply classifier) | **1.00** (en 3, hi 2, mixed 2, mr 1) |
| Scope change classification — P / R / F1 | n/a (Round 2 had no reply/scope classifier) | **1.0000 / 1.0000 / 1.0000** (tp 32, fp 0, fn 0) |
| Scope evidence quote + offset matches | n/a | **181 / 181 (100%)** |

Per-type, per-status, per-language breakdowns, confusion matrices and per-case error listings are in `ROUND3_EVAL_REPORT.md`.

**Do not over-read these numbers:** the held-out set is small and team-authored (10 briefs, 8 reply/scope cases) and the deterministic rules were developed alongside it. Actor→action precision (0.70) and missing-decision precision (0.43, with 20 false alarms vs the baseline's 10) are the visible quality gaps; missing-decision recall rose to 0.94 but generic payment/currency/refund questions still fire when irrelevant. The baseline language detector emitted only script-level codes, so its 0.10 accuracy is not a like-for-like language-identification comparison.

### 2.3 Frontend checks

Run from `briefready/frontend` after the final frontend edits:

- `npx tsc --noEmit` → **exit 0**.
- `npm run lint` (configured as `tsc --noEmit`) → **exit 0**.
- `npm run build` (Next.js 15.5.31) → **exit 0**, compiled and generated all 6 static pages. Output: `/` 190 kB (297 kB first load), `/studio` 25.8 kB (133 kB first load).

### 2.4 Browser verification setup

- Backend: `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000` with `LLM_PROVIDER=none`, `NLI_ENABLED=false`, `SEED_DEMO_ACCOUNTS=true`, `DATABASE_URL=sqlite:///…/Temp/opencode/briefready_round3_e2e.db` (a dedicated temp database, not the repo database). Log: `…\Temp\opencode\briefready_round3_e2e_backend2.log`.
- Frontend: `npm run start` (production build) on `http://localhost:3000`, `.env.local` → `NEXT_PUBLIC_API_URL=http://localhost:8000`.
- Browser: in-app Chromium via the OpenCode browser tools. No console errors were reported during the final checks.
- No production data or repository database was modified by the browser session. Both dev servers were stopped after verification.

---

## 3. Defects found and fixed during this round of work

1. **API response schemas stripped Round 3 fields.** `RequirementOut`, `QuestionOut` and `LanguageOut` did not declare the new multilingual/extraction metadata and `actor_action` was typed as a string while the engine emits a boolean; serialization raised validation errors or dropped data. Fixed in `backend/app/schemas.py` and locked with an API-level test; `frontend/lib/types.ts` corrected to `actor_action?: boolean`.
2. **Finalize button had no click handler.** Found via inspection of the React props after the browser click produced no request; added `onClick` and audited every other JSX `<button>` for missing handlers.
3. **Conflict/informational items rendered as “Rejected”.** Conflict items are flagged `not_required` without being rejected; the panel now shows an explicit informational/conflict note and renders only actual rejections as rejected.
4. **Project-level overrides did not steer the UI.** `can()` previously used workspace-level permissions only, so a reviewer granted `approve_changes` saw Approve disabled. The workspace now fetches the selected project's effective access and applies `PROJECT_SCOPED_ACTIONS` using the effective project permissions (failing closed), while workspace-level actions keep workspace permissions. Re-verified in the browser for reviewer, editor and viewer.
5. **Baseline evidence label was misleading for reply-sourced requirements.** After v2 became the baseline, quotes originating from an earlier client reply were checked only against the initial request and labelled “see original request text”. The panel now checks the stored immutable messages and labels such matches “matches a stored client reply”.
6. **Evaluator report renderer showed `None` for gold scope categories and omitted the reply-language table.** Fixed the key (`expected`) and added the reply-language detection section; the report was regenerated from the JSON.

---

## 4. Known limitations and unverified items

- **Evaluation scope:** 10-authored briefs and 8 reply cases, deterministic engine only; no human third-party annotation, no confidence intervals, no LLM/NLI-backed numbers. The report states this explicitly.
- **Precision trade-offs:** actor→action precision 0.7037; missing-decision precision 0.4286 with 20 false alarms. Actor extraction and generic question suppression need further work.
- **Deterministic language rules:** lexicon/template based; romanised Marathi questions fall back to English and remain flagged; 14 question templates; no multilingual NLI; negation detection has a narrow window; coordinated-phrase splitting can over-split unusual conjunctions; except for the Hinglish/Hindi examples in tests and the Hinglish UI walkthrough, broad real-world multilingual coverage is not proven.
- **Baseline comparison caveat:** the Round 2 language detector only emitted script-level labels (scored as `other` under the 4-class metric) and had no reply/scope classifier.
- **Database:** the Alembic migration and full test suite ran against SQLite only in this session. The PostgreSQL path was not re-run here (it remains covered only by earlier Round 2 documentation) and should be re-validated before a production Postgres deployment.
- **Production deployment specifics:** the `Secure` cookie flag, cross-site `SameSite=None` configuration and HTTPS-only behaviour were not exercised in a real HTTPS deployment; tests cover the settings and the HTTP local flow used `Secure=false` on localhost.
- **Browser scope:** verification was one Chromium session against a temp SQLite DB with seeded demo accounts. Cross-browser, screen-reader and large-scale performance testing were not performed. Invitation links were copied manually; no email delivery exists. The single-use nature of invitation tokens is verified by backend tests, not by a second browser attempt in the session (the UI flow verified creation, revocation and successful one-time registration).
- **Project Studio:** the `/studio` page loaded and listed projects/tabs without console errors; a full Round 2 Studio build/prompt/SRS generation workflow was not re-driven end-to-end in this Round 3 session (existing Studio integration tests are green).

---

## 5. Reproduce the checks

```powershell
# Backend tests (from briefready/backend)
$env:PYTHONIOENCODING="utf-8"
python -m pytest -q

# Evaluation (baseline backend = Round 2 git HEAD export)
python -m evaluations.run_round3_eval --baseline-dir "<path-to-round2-baseline-backend>"
python -m evaluations.render_round3_report   # regenerates docs/ROUND3_EVAL_REPORT.md

# Run backend locally for the UI
$env:LLM_PROVIDER="none"; $env:NLI_ENABLED="false"; $env:SEED_DEMO_ACCOUNTS="true"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# Frontend (from briefready/frontend)
npm run lint
npm run build
npm run start        # http://localhost:3000  (NEXT_PUBLIC_API_URL=http://localhost:8000)
```

Demo accounts appear only when `SEED_DEMO_ACCOUNTS=true` (owner/admin/editor/reviewer/viewer `@demo.briefready.app`, documented in the UI and backend config). Never enable them in production.

## 6. Main artifacts added or changed

**Backend:** `app/models.py`, `app/schemas.py`, `app/collab_schemas.py`, `app/config.py`, `app/database.py`, `app/main.py`; `app/api/{routes,auth_routes,scope_routes,studio_routes}.py`; `app/services/{access,auth,permissions,audit_log,scope_change,actor_roles,polarity,multilingual,domains,lexicon,bootstrap,...}.py`; `alembic/versions/7c1d9e4a2b6f_round3_workspaces_scope_studio.py`; `evaluations/{run_round3_eval.py,render_round3_report.py,datasets/multilingual_scope_eval.json,results/round3_eval_results.json}`; tests `test_auth_workspaces.py`, `test_scope_changes.py`, `test_security_round3.py`, `test_multilingual_round3.py`, `test_migration_round3.py`.
**Frontend:** `lib/{api,types,studio-api}.ts`; new `components/{AuthScreen,ScopeChangesPanel,TeamPanel,ProjectIntelligencePanel}.tsx`; updated `components/{Workspace,TopBar,BriefEditor}.tsx`.
**Docs:** `docs/ROUND3_EVAL_REPORT.md` (generated), `docs/ROUND3_FINAL_REPORT.md` (this file).
