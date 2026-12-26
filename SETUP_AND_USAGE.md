# BriefReady — Setup, Usage & Operations Guide

> **AI proposes. Evidence validates. Humans approve.**

BriefReady is an evidence-first requirement and scope intelligence platform. Paste a client request, and BriefReady extracts requirements with **exact source quotes and character offsets**, separates confirmed facts from unclear or missing information, flags risks and conflicts, asks clarification questions, generates an approvable scope brief, tracks scope changes, and produces planning documents, an SRS, development prompts and a small testable prototype application in **Project Studio**.

This is the complete guide for downloading, running, testing and customising the project locally.

- **Repository:** <https://github.com/samarthdarak24-cpu/wecodecoders2.0>
- **Frontend:** Next.js 15, React 19, TypeScript, Tailwind CSS, Tiptap, Monaco
- **Backend:** FastAPI, SQLAlchemy, Pydantic, SQLite by default (PostgreSQL supported)
- **AI:** local Ollama by default, optional OpenAI / Google Gemini / Groq / xAI cloud providers, plus an always-available deterministic engine

---

## 1. What you need

| Tool | Version | Required? | Notes |
|---|---|---|---|
| Git | recent | Yes (to clone) | Or download the ZIP from GitHub |
| Python | 3.12+ | Yes | CI uses 3.12 |
| Node.js + npm | 22+ | Yes | Frontend and generated prototype tests use Node |
| Ollama | recent | Optional | Local LLM for AI-assisted extraction/generation |
| Docker Desktop | recent | Optional | PostgreSQL + container path |
| Google Chrome | recent | Optional | Only for Playwright browser checks |

The app works **without any API keys**. If Ollama is not running, BriefReady falls back to its deterministic engine and labels the result honestly instead of pretending an AI model was used.

---

## 2. Quick start (local, SQLite)

### Step 1 — Clone the repository

```bash
git clone https://github.com/samarthdarak24-cpu/wecodecoders2.0.git
cd wecodecoders2.0
```

*(If you downloaded a ZIP, extract it and open a terminal in that folder.)*

### Step 2 — Configure environment files

The real `.env` files are **not** included in the repository because they can contain private keys. Create them from the safe templates:

**Windows PowerShell**

```powershell
Copy-Item backend/.env.example backend/.env
Copy-Item frontend/.env.example frontend/.env.local
```

**macOS / Linux / Git Bash**

```bash
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env.local
```

The defaults are enough for a local SQLite run:

- `backend/.env` → `DATABASE_URL=sqlite:///./briefready.db`, `LLM_PROVIDER=ollama`
- `frontend/.env.local` → `BACKEND_URL=http://127.0.0.1:8000`, `NEXT_PUBLIC_API_URL=` (leave empty)

> Keep `NEXT_PUBLIC_API_URL` empty. The browser calls `/api/*` on the same origin, and the Next.js server forwards it to the server-only `BACKEND_URL`. Never put API keys in `NEXT_PUBLIC_*` variables.

### Step 3 — Start the backend

Open a terminal in `backend/`:

```bash
cd backend
python -m venv .venv
```

Activate the virtual environment:

```powershell
# Windows PowerShell
.venv\Scripts\Activate.ps1
```

```bash
# Git Bash on Windows
source .venv/Scripts/activate

# macOS / Linux
source .venv/bin/activate
```

Install dependencies and start the API:

```bash
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Check that it is alive:

- <http://127.0.0.1:8000/api/health> → `{"status":"ok",...}`
- Interactive API docs: <http://127.0.0.1:8000/docs>

**Run uvicorn from the `backend/` folder.** The `.env` file, the SQLite database (`backend/briefready.db`) and local runtime folders are resolved relative to that directory.

> Use **one worker** (`--workers 1`). Analysis locks, brief-save locking and rate limiters are process-local; multi-worker scaling is not supported.

### Step 4 — Start the frontend

Open a **second terminal** in `frontend/`:

```bash
cd frontend
npm ci
npm run dev
```

Open <http://127.0.0.1:3000>.

For a production-style local run:

```bash
npm run build
npm start
```

### Step 5 — (Optional) Start Ollama for local AI

In another terminal:

```bash
ollama serve
```

First-time model download (in a separate terminal):

```bash
ollama pull qwen3.5:4b
```

If you use a different local model, update `LLM_MODEL` in `backend/.env` and restart the backend. If Ollama is not installed or not running, BriefReady still works with the deterministic rule engine.

### Step 6 — Sign in

Demo accounts are seeded only when `SEED_DEMO_ACCOUNTS=true` (the local default). You can also view them from `GET /api/auth/demo-accounts`.

| Role | Email | Password |
|---|---|---|
| Owner | `owner@demo.briefready.app` | `BriefReady#2026` |
| Admin | `admin@demo.briefready.app` | `BriefReady#2026` |
| Editor | `editor@demo.briefready.app` | `BriefReady#2026` |
| Reviewer | `reviewer@demo.briefready.app` | `BriefReady#2026` |
| Viewer | `viewer@demo.briefready.app` | `BriefReady#2026` |

> These are **local demo credentials only**. Set `SEED_DEMO_ACCOUNTS=false` for any shared or hosted deployment.

---

## 3. Using BriefReady

### A. Request intake and analysis

1. On **Home**, paste a client request (English, Hindi, Marathi, Hinglish, Unicode text and mixed-language requests are supported). You can also use a sample request.
2. Submit it. BriefReady preserves the original text and runs the extraction pipeline.
3. Open the saved request from **Requests → All requests**.

### B. Requirements and evidence

The **Requirements** tab separates items into:

- **Confirmed** — backed by an exact quotation that exists in the original request, with matching start/end character offsets and semantic support.
- **Unclear** — vague, conflicting or not measurable yet.
- **Missing** — decisions the client never supplied; these become questions rather than commitments.

Expand a requirement to inspect the exact quote, source offsets and validation details. Conflict detection is a separate flag/finding, not a fourth requirement status.

### C. Findings, risks and clarification questions

Open the **Findings** panel in the workspace to review:

- **Risk radar** and ambiguities
- **Conflicts** with both supporting quotes
- **Assumption firewall** (what can and cannot enter confirmed scope)
- **Dependencies**
- **Questions** grouped by priority — answer questions inline with **Save answer**; answering updates the linked requirement and brief.

### D. Scope Brief

Open **Scope Brief** to review the generated brief (summary, confirmed scope, open decisions, deliverables, responsibilities, assumptions, risks, questions and approval note).

- Edit sections in the rich editor and click **Save edits**.
- Edits are saved as new brief versions and survive reload/export.
- Click **Approve** to freeze an approved baseline. Older approved versions remain immutable.
- Use **Download brief** to export Markdown or text.

### E. Living Scope Ledger

1. Approve a brief baseline.
2. Open **Scope Changes**.
3. Paste a client follow-up (for example: *“Add QR check-in. Remove the attendance export. Launch date is now 15 March.”*) and choose **Store reply & compare**.
4. Review each proposed change side by side with baseline evidence and exact offsets.
5. **Accept** or **Reject** every pending item, then **Finalize as new brief vN**.
6. The previous version stays untouched, a new immutable version is created, and the decision is recorded in the audit trail.

### F. Project Studio (`/studio`)

Open **Project Studio** from the sidebar. The tabs form one connected workflow:

1. **Plan Mode** — start a planning session, answer open questions, generate a status-tagged plan (`CLIENT_CONFIRMED`, `TEAM_PROPOSED`, `TBD`) and approve an immutable baseline.
2. **SRS Studio** — generate the structured SRS from the approved baseline, inspect validation checks, edit/approve it (approved versions are immutable) and **Export PDF**. Missing facts stay `TBD`.
3. **Prompt Studio** — generate exactly seven versioned developer prompt groups, review/edit, approve each group and **Export PDF**.
4. **App Builder** — create a build plan (no files written), explicitly approve the plan, start the build, inspect generated files and file versions, start the local preview, run requirement tests and export a verified ZIP. **App Builder generates a small Node.js + static HTML template app with working item CRUD — it is not a general-purpose production app generator.**
5. **AI Providers** — view configured providers, test health/structured/streaming responses, view automatic failover status and history, route tasks and configure provider keys (encrypted server-side, masked in the UI).
6. **Test Reports** — inspect test runs and requirement coverage. Requirements without automated checks are shown as `NOT_AUTOMATED`, never `PASS`.

---

## 4. AI providers and automatic failover

BriefReady keeps all provider keys **server-side**. Configure providers in either of these ways:

### Option A — environment keys (`backend/.env`)

Fill only the providers you want to use, then restart the backend:

```dotenv
OPENAI_API_KEY=
OPENAI_BASE_URL=https://api.openai.com/v1

GEMINI_API_KEY=
GEMINI_BASE_URL=https://generativelanguage.googleapis.com/v1beta

GROQ_API_KEY=
GROQ_BASE_URL=https://api.groq.com/openai/v1

XAI_API_KEY=
XAI_BASE_URL=https://api.x.ai/v1
```

### Option B — Studio → AI Providers

Save keys in the UI. They are encrypted at rest using `BRIEFREADY_SECRET_KEY` (or a generated local key file `backend/.briefready_secret_key`, which is git-ignored). The API returns only masked suffixes.

### How routing works

- **Ollama** is the local provider (`LLM_PROVIDER=ollama`, default model `qwen3.5:4b`) and needs no key.
- Cloud providers (**Gemini**, **OpenAI**, **Groq**, **xAI**) are called only when configured and permitted by routing settings.
- The central provider orchestrator stores priority, health, cooldown and failover history in the database. Its default automatic chain is **Gemini → OpenAI → Groq → deterministic fallback**, and the priority/routing can be adjusted in **Project Studio → AI Providers**.
- Temporary rate limits, quota exhaustion, timeouts, bad keys, invalid models and malformed/invalid structured output are classified; retries are bounded; providers switch automatically with cooldown tracking.
- If all AI providers are unavailable, the deterministic engine runs and the UI/audit metadata says so. The app never claims a provider was used when it was not.

Valid model names depend on your provider account. Check availability in **AI Providers → List models / Test** before choosing a model.

---

## 5. Environment reference

### Backend (`backend/.env`)

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./briefready.db` | SQLAlchemy database URL. Use `postgresql+psycopg://…` for PostgreSQL. |
| `LLM_PROVIDER` | `ollama` (example) | `ollama` for the local model; `none` disables the LLM gateway so deterministic extraction runs immediately. |
| `LLM_API_KEY` | `ollama` (example) | Placeholder for local Ollama; real key if using an OpenAI-compatible gateway. |
| `LLM_BASE_URL` | `http://127.0.0.1:11434` | Ollama endpoint. |
| `LLM_MODEL` | `qwen3.5:4b` | Local Ollama model name. |
| `MODEL_NAME` / `MODEL_VERSION` | `deterministic-v1` / `1.0.0` | Recorded in analyses for traceability. |
| `PROMPT_VERSION` | `v2` | Recorded with feedback and evaluations. |
| `MAX_INPUT_CHARS` | `8000` | Request length limit; original text is never silently truncated. |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Allowed browser origins. |
| `NLI_ENABLED` | `true` | Optional cross-encoder semantic support (requires `requirements-nli.txt`); falls back to deterministic checks if unavailable. |
| `BRIEFREADY_SECRET_KEY` | generated local key file | Fernet key for encrypting saved provider credentials. Set explicitly in hosted environments. |
| `SEED_DEMO_ACCOUNTS` | `true` | Seeds the five local demo accounts. Set `false` for shared/hosted use. |
| `COOKIE_SECURE` / `COOKIE_SAMESITE` | `false` / `lax` | Session/CSRF cookie flags. Use `COOKIE_SECURE=true` behind HTTPS. |
| `SESSION_TTL_HOURS` | `12` | Session lifetime. |
| `SESSION_TTL_SECONDS` | unset | Optional override in seconds (takes precedence over hours). |
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` | blank / OpenAI URL | Optional cloud provider. |
| `GEMINI_API_KEY` / `GEMINI_BASE_URL` | blank / Gemini URL | Optional cloud provider. |
| `GROQ_API_KEY` / `GROQ_BASE_URL` | blank / Groq URL | Optional cloud provider. |
| `XAI_API_KEY` / `XAI_BASE_URL` | blank / xAI URL | Optional cloud provider. |
| `GENERATED_PROJECTS_DIR` / `EXPORTS_DIR` | `backend/.generated_projects` / `backend/.exports` | Runtime storage for generated code and ZIP exports (git-ignored). |
| `PREVIEW_TIMEOUT_SECONDS` / `BUILD_TIMEOUT_SECONDS` / `AUTO_FIX_MAX_CYCLES` | `20` / `120` / `3` | Local preview, build timeout and bounded repair limit. |

### Frontend (`frontend/.env.local`)

| Variable | Default | Purpose |
|---|---|---|
| `NEXT_PUBLIC_API_URL` | empty | Leave empty; browser calls relative `/api/*`. |
| `BACKEND_URL` | `http://127.0.0.1:8000` | Server-only upstream origin used by the Next.js `/api/*` proxy route. |

---

## 6. Database and migrations

### SQLite (default)

The default database is `backend/briefready.db`, created automatically in `backend/` on first start. It is listed in `.gitignore` and is **not** part of the repository.

### PostgreSQL

1. Create a database (or use the Docker Compose database below).
2. Set in `backend/.env`:

   ```dotenv
   DATABASE_URL=postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/briefready
   ```

3. From `backend/`, apply Alembic migrations:

   ```bash
   python -m alembic upgrade head
   ```

4. Start the backend with one worker, as shown above.

### Docker Compose (PostgreSQL 16 + backend + frontend)

```bash
cp backend/.env.example backend/.env
docker compose up --build
```

- Frontend: <http://localhost:3000>
- Backend: <http://localhost:8000>
- PostgreSQL: `localhost:5432`

For any shared use, override the local-development database password:

```bash
POSTGRES_PASSWORD=<strong-password> docker compose up --build
```

The backend container runs `alembic upgrade head` and then a single uvicorn worker. The Compose file includes health checks for the database, backend and frontend.

> Docker configuration is included in the repo, but the Docker runtime path was not executed in the original Windows development environment (no Docker daemon was available there). Local SQLite and local PostgreSQL were tested directly.

---

## 7. Running the tests

### Backend

```bash
cd backend
python -m pytest -q
python -m tests.run_cases
```

- `pytest` uses an isolated temporary SQLite database and forces deterministic mode unless you opt into external services.
- By default, 285 tests are collected; a small number of opt-in live tests (Ollama / PostgreSQL) are skipped unless you set `BRIEFREADY_TEST_OLLAMA=1` or `BRIEFREADY_TEST_POSTGRES_URL`.
- `python -m tests.run_cases` runs the labelled 16-case scenario set and writes `docs/test-results.md`.
- Optional byte-compile check: `python -m compileall -q app tests evaluations`.

### Frontend

```bash
cd frontend
npm run lint
npm run build
```

### Optional evaluation scripts

From `backend/`:

```bash
python -m evaluations.run_e2e_spec_checks
python -m evaluations.run_round3_eval --help
python -m evaluations.verify_postgres
```

### Optional Playwright checks

With the backend on `:8000` and the production-style frontend on `:3000`:

```bash
cd frontend
node scripts/proxy_csrf_tests.mjs
node scripts/e2e_browser_verification.mjs
```

These require a local Chrome/Chromium installation and any environment variables documented at the top of each script.

---

## 8. CI/CD pipeline

GitHub Actions workflows live in `.github/workflows/`:

### `ci.yml` — runs on pushes to `main`, pull requests and manual dispatch

1. **Backend (Python 3.12):** installs `backend/requirements.txt`, byte-compiles source, runs `pytest -q` and the labelled scenario cases.
2. **Frontend (Node 22):** runs `npm ci`, TypeScript check (`npm run lint`) and production build (`npm run build`).
3. **Docker:** after both test jobs pass, builds the backend image (`INSTALL_NLI=0` for a fast build) and the frontend image with Buildx caching. Images are built, not pushed.

### `cd.yml` — container image publishing

Triggered by pushing a version tag (`v*`) or manually from the **Actions** tab. It publishes both images to GitHub Container Registry:

- `ghcr.io/<owner>/<repo>-backend:<tag>`
- `ghcr.io/<owner>/<repo>-frontend:<tag>`

Example:

```bash
git tag v1.0.0
git push origin v1.0.0
```

Images use the workflow's built-in `GITHUB_TOKEN` (`packages: write`). No cloud hosting credentials are configured, so automatic deployment to a live public server is intentionally not included. See `render.yaml` and `docs/DEPLOY_RENDER.md` if you want to connect your own hosting account later.

---

## 9. Secrets and repository hygiene

**This repository intentionally does not contain real API keys, secret keys, database files, user sessions or generated user data.**

The following are git-ignored and must stay local:

- `backend/.env`, `frontend/.env.local`
- `backend/.briefready_secret_key`
- `backend/briefready.db` and any other `*.db`
- `backend/.generated_projects/`, `backend/.exports/`, `backend/.preview_logs/`, `backend/.deepeval/`
- runtime/audit evidence directories and logs

To run the project with your own keys, copy `.env.example` and fill in your own values locally. If a key is ever committed or shared publicly, revoke and rotate it immediately.

### Before any hosted/shared deployment

- Set `SEED_DEMO_ACCOUNTS=false`
- Set a strong, persistent `BRIEFREADY_SECRET_KEY`
- Set `COOKIE_SECURE=true` and serve over HTTPS
- Use a strong PostgreSQL password; never reuse the Compose local fallback
- Keep one backend worker (`--workers 1`) unless you replace the process-local locks and rate limiters
- Restrict who can reach the backend; the supported topology is same-origin through the Next.js `/api/*` proxy

---

## 10. Troubleshooting

| Problem | Fix |
|---|---|
| Frontend loads but API calls fail | Make sure the backend is running on `127.0.0.1:8000` and `frontend/.env.local` has `BACKEND_URL=http://127.0.0.1:8000`, then restart `npm run dev`/`npm start`. |
| `Invalid email or password` for demo login | Check `SEED_DEMO_ACCOUNTS=true` in `backend/.env`, restart the backend once, and use the exact demo email/password from section 2. |
| Ollama calls are slow or fail | Confirm `ollama serve` and `ollama pull qwen3.5:4b` (or set `LLM_MODEL` to a model from `ollama list`). BriefReady falls back to deterministic mode when Ollama is unavailable. |
| `alembic` command not found | Run it through Python: `python -m alembic upgrade head` from `backend/`. |
| Port already in use | Stop the other process, or start the backend on another port and update `BACKEND_URL` in `frontend/.env.local`. |
| Windows activation policy blocks `.venv\Scripts\Activate.ps1` | Run `Set-ExecutionPolicy -Scope Process Bypass` in that PowerShell session, or use `source .venv/Scripts/activate` in Git Bash. |
| Build succeeds but preview doesn't start | Generated-app preview requires Node on `PATH` and an available loopback port; check the build events in App Builder. |
| `node --test` missing on old Node | Use Node 22+ (CI uses Node 22). |

---

## 11. Known limitations (honest notes)

- **Hosted deployment is not configured.** The project runs locally/self-hosted; `render.yaml` is a prepared blueprint, not a live service.
- **App Builder is template-based.** It generates a small Node.js + static HTML CRUD prototype, not arbitrary production software. Requirements without automated checks are reported as `NOT_AUTOMATED`.
- **Extraction accuracy varies.** The deterministic engine performs well on explicit statements, but independent synthetic held-out evaluation scored weakly (strict extraction F1 ≈ 0.42 in the documented v2 evaluation). Treat AI output as proposals that require evidence validation and human approval. See `docs/ROUND3_HELDOUT_V2_EVAL_REPORT.md`.
- **Single backend worker only.** Locks and rate limiting are process-local.
- **Local preview is a host subprocess**, filtered environment and loopback port, not a hardened container sandbox.
- **Optional NLI model** needs `backend/requirements-nli.txt` and extra disk/time; without it, labelled deterministic checks are used.
- **Demo accounts are for local evaluation only.**
- **Mac/Linux vs Windows:** Windows CRLF issues are handled by `.gitattributes` for shell scripts. Use the LF line endings supplied by Git.

---

## 12. Documentation map

| Document | What it covers |
|---|---|
| `SETUP_AND_USAGE.md` (this file) | Download, run, configure, test, CI/CD, security and troubleshooting |
| `README.md` | Project overview and quick links |
| `docs/RUNBOOK.md` | Detailed operator runbook and walkthrough |
| `docs/BRIEFREADY_COMPLETE_PROJECT_GUIDE.md` | Architecture, workflows and design detail |
| `docs/SECURITY_AND_RETENTION.md` | Auth, CSRF, isolation, retention and deployment security |
| `docs/DEPLOY_RENDER.md` | Optional Render deployment blueprint |
| `docs/POSTGRESQL_ALEMBIC_VERIFICATION.md` | PostgreSQL/Alembic verification notes |
| `docs/FINAL_RELEASE_READINESS_REPORT.md` (if present) | Release gates, results and blocked items |
| `docs/ROUND3_HELDOUT_V2_EVAL_REPORT.md` | Honest held-out extraction evaluation |
| `audit_scratch/` | Raw audit outputs kept from earlier verification passes (tracked historical files; new scratch files are ignored) |

---

## 13. Golden rules enforced in code

1. Original client text is never modified.
2. No requirement is `Confirmed` without an exact quote found in the source and semantic support.
3. Missing information becomes a question, not a commitment.
4. Only confirmed items enter the deliverables checklist.
5. Contradictions are a separate flag and preserve both quotes.
6. The AI never fills gaps — *"online payment"* never becomes a named payment provider.
7. Exact quote match is not proof of meaning; a separate support check exists.
8. Client text is treated as untrusted data and masked for instructions before extraction.
9. Every finding carries a four-part explanation (what, why, impact, recommended clarification).
10. Human edits and approved versions are preserved by export and versioning.
