# BriefReady

**Evidence-first AI requirement & scope intelligence platform**

> AI proposes. Evidence validates. Humans approve.

[![CI](https://github.com/samarthdarak24-cpu/wecodecoders2.0/actions/workflows/ci.yml/badge.svg)](https://github.com/samarthdarak24-cpu/wecodecoders2.0/actions/workflows/ci.yml)

BriefReady turns a messy natural-language client request into an evidence-backed requirements brief and a connected planning-to-prototype workflow. Every proposed requirement keeps its exact source quote and character offsets; confirmed facts are separated from unclear and missing information; a human reviews and approves the final brief.

**New here? Read [`SETUP_AND_USAGE.md`](SETUP_AND_USAGE.md) — it has every download, setup, configuration, test and CI/CD instruction.**

---

## What is included

- **Request intake and evidence-first extraction** — confirmed / unclear / missing requirements, exact quotes, start/end offsets, semantic-support checks and substring-safe matching.
- **Ambiguity and risk intelligence** — vague terms, missing decisions, conflicts (both quotes preserved), dependencies, risk radar and a four-part explanation for every finding.
- **Clarification questions** — priority grouping, inline answers, conditional follow-ups and requirement/brief updates.
- **Editable scope brief** — rich-text editor, saved versions, approval with immutable baselines, Markdown/text export.
- **Living Scope Ledger** — immutable client replies, added/removed/modified/unchanged classification, side-by-side evidence, accept/reject decisions, finalisation into a new brief version with prior versions untouched.
- **Authentication, workspaces and roles** — local demo accounts for Owner / Admin / Editor / Reviewer / Viewer, session cookies, CSRF protection, workspace membership and tenant isolation.
- **Project Studio (`/studio`)**
  - **Plan Mode** — one-question-at-a-time planning, status-tagged plan (`CLIENT_CONFIRMED`, `TEAM_PROPOSED`, `TBD`), approvable baseline.
  - **SRS Studio** — structured SRS with validation checks, requirement traceability, approval and real PDF export.
  - **Prompt Studio** — seven versioned project-specific master prompts, approval and PDF export.
  - **App Builder** — plan → approve → build → editable generated files with version history → local preview → requirement tests → verified ZIP export.
  - **AI Providers** — server-side provider configuration, health tests, model listing and automatic failover monitoring.
  - **Test Reports** — automated vs `NOT_AUTOMATED` requirement coverage.
- **Multi-provider AI orchestration** — Ollama (local), OpenAI, Google Gemini, Groq and xAI adapters, automatic failover, cooldowns, health metrics and a clearly labelled deterministic fallback.

---

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 15.5, React 19, TypeScript, Tailwind CSS, Tiptap, Monaco |
| Backend | FastAPI, SQLAlchemy 2, Pydantic 2, Alembic, ReportLab |
| Database | SQLite by default; PostgreSQL 16 via `psycopg` |
| AI | Ollama (`qwen3.5:4b` default) + cloud provider adapters + deterministic engine |
| Auth | Server-side sessions, double-submit CSRF, role/workspace access control |
| CI/CD | GitHub Actions: backend tests, frontend typecheck/build, Docker builds, optional GHCR image publishing |
| Containers | Backend + frontend Dockerfiles and Docker Compose with PostgreSQL 16 |

---

## 30-second local start

```bash
git clone https://github.com/samarthdarak24-cpu/wecodecoders2.0.git
cd wecodecoders2.0
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env.local
```

**Terminal 1 — backend:**

```bash
cd backend
python -m venv .venv
source .venv/Scripts/activate        # Windows Git Bash
# source .venv/bin/activate          # macOS / Linux
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

**Terminal 2 — frontend:**

```bash
cd frontend
npm ci
npm run dev
```

Open <http://127.0.0.1:3000> and sign in with `owner@demo.briefready.app` / `BriefReady#2026` (local demo accounts only).

Optional local AI: install [Ollama](https://ollama.com), run `ollama serve`, then `ollama pull qwen3.5:4b`. Without Ollama the deterministic engine runs and is labelled as such.

Full setup for Windows PowerShell, macOS/Linux, Docker Compose, PostgreSQL, cloud AI providers, tests and troubleshooting: **[`SETUP_AND_USAGE.md`](SETUP_AND_USAGE.md)**.

---

## Testing

```bash
# Backend
cd backend
python -m pytest -q
python -m tests.run_cases
python -m compileall -q app tests evaluations

# Frontend
cd ../frontend
npm run lint
npm run build
```

- Backend suite: 285 tests collected; SQLite-based tests run in deterministic mode, with a small number of opt-in live Ollama/PostgreSQL tests skipped unless enabled.
- `python -m tests.run_cases` runs the labelled 16-case scenario set.
- Browser checks (optional, need local Chrome and running servers): `frontend/scripts/proxy_csrf_tests.mjs`, `frontend/scripts/e2e_browser_verification.mjs`.

---

## CI/CD

| Workflow | Trigger | What it does |
|---|---|---|
| [`.github/workflows/ci.yml`](.github/workflows/ci.yml) | Push to `main`, pull request, manual | Backend compile + `pytest` + scenario cases; frontend `npm ci` + typecheck + production build; Docker image builds for backend and frontend |
| [`.github/workflows/cd.yml`](.github/workflows/cd.yml) | Version tag `v*` or manual | Publishes `ghcr.io/<owner>/<repo>-backend` and `ghcr.io/<owner>/<repo>-frontend` images to GitHub Container Registry |

No automatic deployment to a public host is included because no hosting credentials are bundled. See [`SETUP_AND_USAGE.md`](SETUP_AND_USAGE.md#8-cicd-pipeline) for details.

---

## Repository layout

```text
.
├── .github/workflows/       CI and container publishing pipelines
├── backend/
│   ├── app/                 FastAPI app, models, routes, services, codegen
│   ├── alembic/             Database migrations
│   ├── evaluations/         Datasets, evaluation runners, E2E harness
│   ├── tests/               Pytest suite and regression tests
│   ├── requirements.txt
│   ├── Dockerfile
│   └── .env.example         Safe template (no real keys)
├── frontend/
│   ├── app/                 Next.js app router, /studio, /api proxy route
│   ├── components/          Workspace, editor, panels, Studio panels
│   ├── lib/                 Typed API clients and types
│   ├── scripts/             Optional Playwright/proxy checks
│   ├── Dockerfile
│   └── .env.example
├── docs/                    Architecture, runbook, security, evaluations
├── scripts/                 Seed, cleanup, verification helpers
├── docker-compose.yml       PostgreSQL + backend + frontend
├── render.yaml              Optional Render blueprint (not deployed)
├── SETUP_AND_USAGE.md       Complete setup and usage guide
└── README.md
```

---

## Security and secrets

Real credentials and private runtime data are **not** in this repository:

- `.env`, `.env.local`, `.briefready_secret_key`
- `*.db` (including `backend/briefready.db`)
- generated projects, ZIP exports, preview logs
- local runtime/audit evidence and scratch files

Use `backend/.env.example` and `frontend/.env.example` to create your own local configuration. Never put API keys in `NEXT_PUBLIC_*` variables. For any shared/hosted deployment set `SEED_DEMO_ACCOUNTS=false`, `COOKIE_SECURE=true`, a strong `BRIEFREADY_SECRET_KEY` and a strong PostgreSQL password; see [`docs/SECURITY_AND_RETENTION.md`](docs/SECURITY_AND_RETENTION.md).

---

## Project Studio architecture

```text
Analysed request
  → Project (1:1, lazy) + canonical snapshot
  → Plan Mode session → answers → status-tagged plan → approved ProjectBaseline
  → SRS (structured sections, FR-<CAT>-<NNN> IDs, TBD appendix, traceability) → approved SRS PDF
  → Exactly 7 versioned master prompts → approved prompt PDF
  → Build plan (no files written) → explicit approval → persisted BuildJob + BuildEvent stream
  → Generated files (safe paths, version history) → local preview → requirement tests
  → Verified ZIP export → optional approval-gated deployment (blocked without provider)
```

Key guarantees enforced in code:

- **Plan before code** — no generated files until the build plan is explicitly approved.
- **Approved scope is immutable** — approved SRS/prompt versions reject edits; approved briefs stay unchanged when a new version is finalised.
- **Honest testing** — requirements without automated coverage are `NOT_AUTOMATED`, never `PASS`.
- **Secrets stay server-side** — encrypted at rest; only masked suffixes are returned.
- **Safe generated paths** — absolute paths and `..` traversal are rejected.
- **Verified exports** — ZIPs are validated with `testzip()` and checked against persisted file lists.

---

## Known limitations

- **Hosted/public deployment** is not configured; `render.yaml` is a prepared blueprint only.
- **App Builder is template-based** — it produces a small Node.js + static HTML CRUD prototype, not arbitrary production software.
- **Extraction accuracy varies** — the deterministic engine is strong on explicit statements but held-out synthetic evaluation scored weakly (strict F1 ≈ 0.42 in the documented v2 evaluation). Treat AI output as proposals requiring evidence validation and human approval.
- **Single backend worker only** — locks and rate limiting are process-local.
- **Local preview is a subprocess**, not a hardened sandbox.
- **Demo accounts are for local evaluation only.**

---

## Documentation

| Document | Purpose |
|---|---|
| [`SETUP_AND_USAGE.md`](SETUP_AND_USAGE.md) | Complete setup, usage, configuration, testing, CI/CD, security and troubleshooting |
| [`docs/RUNBOOK.md`](docs/RUNBOOK.md) | Operator runbook and UI walkthrough |
| [`docs/BRIEFREADY_COMPLETE_PROJECT_GUIDE.md`](docs/BRIEFREADY_COMPLETE_PROJECT_GUIDE.md) | Architecture and design guide |
| [`docs/AI_PIPELINE_ARCHITECTURE.md`](docs/AI_PIPELINE_ARCHITECTURE.md) | Extraction pipeline and evidence rules |
| [`docs/SECURITY_AND_RETENTION.md`](docs/SECURITY_AND_RETENTION.md) | Security model and retention notes |
| [`docs/DEPLOY_RENDER.md`](docs/DEPLOY_RENDER.md) | Optional hosted deployment blueprint |
| [`docs/POSTGRESQL_ALEMBIC_VERIFICATION.md`](docs/POSTGRESQL_ALEMBIC_VERIFICATION.md) | PostgreSQL and migration verification |
| [`docs/ROUND3_HELDOUT_V2_EVAL_REPORT.md`](docs/ROUND3_HELDOUT_V2_EVAL_REPORT.md) | Independent synthetic held-out evaluation (including weak scores) |
| [`docs/ROUND3_MASTER_REPAIR_FINAL_REPORT.md`](docs/ROUND3_MASTER_REPAIR_FINAL_REPORT.md) | Repair rounds and verification record |

---

**BriefReady — AI proposes. Evidence validates. Humans approve.**
