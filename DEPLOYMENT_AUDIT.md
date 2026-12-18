# Deployment audit — Minutes, Phase 1 low-cost cloud

Audited 16 December 2026 against `academic-ai-backend` at `9a27089` and
`academic-ai-frontend` at `c56b281`, both pulled clean from `main`.

This audit covers migrating to the hybrid target (Render + Supabase + Upstash + R2 +
a laptop AI worker). It is written against what the repositories actually contain, not
the stack described in the brief. Where the two differ, the code wins and the
difference is called out.

## 1. Current architecture

The application is **already deployable**, but to a different shape than the target:
one Linux server running Docker Compose. `DEPLOYMENT.md`, `Dockerfile`,
`docker-compose.prod.yml` and `deploy/Caddyfile` are present and coherent.

```
                    ┌──────────── one Linux host ────────────┐
  browser ── 443 ──▶│ Caddy ──┬──▶ web   (React Router, SSR) │
                    │         └──▶ api   (FastAPI, 1 worker) │
                    │              worker (RQ, lecture notes)│
                    │              db    (pgvector/pg18)     │
                    │              redis (queue + limits)    │
                    │   volumes: pgdata redisdata uploads    │
                    │            outputs model_cache         │
                    └────────────────────────────────────────┘
```

Scale of the thing being moved: **43,179 lines** of Python across 280 modules, 36 ORM
models, 35 Alembic revisions, and a React Router 8 frontend.

## 2. Actual technology stack

| Brief assumed | Actually in the repository |
|---|---|
| React frontend | React 19 + **React Router 8 in SSR mode** (`ssr: true`), Vite 7, Tailwind 4. Not a plain SPA. |
| FastAPI backend | ✔ FastAPI, `app.main:app`, single uvicorn worker, `--proxy-headers` |
| PostgreSQL | ✔ `pgvector/pgvector:pg18` in compose; SQLAlchemy 2 + Alembic |
| pgvector | ✔ `Vector(384)`, cosine distance, `app/rag/`, `app/ai/syllabus/` |
| Redis for background tasks | ✔ **RQ** (not Celery), `app/services/job_queue.py`, `scripts/worker.py`. **Optional**: with `REDIS_URL` empty everything runs in-process. |
| faster-whisper Base | ✔ `app/ai/speech/`, CTranslate2, CPU |
| BGE-small | ✔ `BAAI/bge-small-en-v1.5`, 384 dims, `app/rag/embeddings.py` |
| Gemini + Groq | ✔ `app/ai/llm/llm_client.py`, Gemini primary → Groq → Ollama fallback |
| Gemini TTS | ✖ Not Gemini. Local **Kokoro-82M** in the optional `voice` extra, with browser speech synthesis as fallback. |
| Wikimedia Commons | Present via education resources (OpenAlex/Crossref configured) |
| Local file storage | ✔ and this is the central blocker — see §3.1 |

Not in the brief but present and relevant: a full **institution tenancy model**
(`app/services/institution_scope.py`) with campus/department/group scoping applied in
SQL before `LIMIT`/`COUNT`; password reset over SMTP; per-person AI allowances; media
retention purging; a syllabus-alignment evaluation suite.

## 3. Deployment blockers

### 3.1 Local filesystem — the blocker that gates everything (critical)

There is **no storage abstraction**. Three directories are written and read directly:

| Path | Written by | Read by | Contents |
|---|---|---|---|
| `uploads/` | API (`lectures/router.py:125`, `syllabus/router.py`, `question_papers.py:38`) | worker, download endpoints | lecture audio, syllabi, question papers |
| `outputs/` | worker + API (`lecture_pipeline.py:58,69`, `notes/router.py:162`) | download endpoints | notes PDF/HTML, decks |
| `debug_outputs/` | worker | retry, diagnostics | transcripts, chunk JSON, working files |

Two independent reasons this cannot survive the target architecture:

1. **Render's filesystem is ephemeral.** Anything written is lost on deploy, restart or
   wake-from-sleep. A teacher's notes PDF would 404 the next morning.
2. **The API and the worker are no longer on the same machine.** Today they share
   Docker volumes. In the target the worker is a laptop. A path written by one is
   meaningless to the other — this breaks even while Render is awake.

Every one of those call sites needs to go through a storage interface with local and R2
backends. This is the largest single code change in the migration.

### 3.2 Memory — Render free is 512 MB (critical)

`pyproject.toml` installs, in one dependency set: `sentence-transformers` (pulls
PyTorch), `faster-whisper` (CTranslate2), `docling`, `pymupdf`, **and**
`nvidia-cublas-cu12` + `nvidia-cudnn-cu12`. The CUDA wheels alone are over a gigabyte
and are useless on a CPU host.

Worse, `app/main.py` deliberately **warms the embedding model in a daemon thread at
boot** (a good fix for the single-server case: it moved a 16.7 s first load out of the
teacher's confirm request). On Render that warm-up would consume the instance's whole
memory budget before the first request arrives.

Needed: split dependency sets (lightweight API vs full worker),
`AUDAXITY_SKIP_MODEL_WARMUP=1` on Render, and a check that no API-path import pulls
`sentence_transformers` eagerly. Module-level heavy imports are already absent — the
code imports them inside functions — so the split is feasible without restructuring.

### 3.3 Frontend is SSR, the brief assumes a static SPA (decision required)

`react-router.config.ts` sets `ssr: true`; the build emits `build/client` **and**
`build/server`, and `npm start` runs `react-router-serve`. A Render **Static Site**
cannot host this. Two options:

- **SPA mode** (`ssr: false`, publish `build/client`, rewrite `/*` → `/index.html`):
  genuinely free and matches the brief, at the cost of first-paint speed and any
  loader-side rendering. Needs a check that no route depends on server-only loaders.
- **Node Web Service** on Render free: keeps SSR, but the site then sleeps like the API
  and consumes a second free instance.

### 3.4 Supabase connection mode (decision with a code consequence)

pgvector is available on Supabase Free. Two connection paths matter:

- **Direct** (`:5432`) — full Postgres, but IPv6-only on new projects unless the IPv4
  add-on is enabled, which Render free may not reach.
- **Session/transaction pooler** (`:6543`) — IPv4-reachable, but transaction mode
  forbids prepared statements, so psycopg needs `prepare_threshold=None`, and advisory
  locks or `LISTEN/NOTIFY` do not survive it.

The code uses `with_for_update()` in several services (lecture claiming, syllabus
confirm, study plans). Row locks are fine in transaction mode as long as they stay
inside one transaction — they do — but this needs verifying against the real pooler
rather than assumed.

Supabase Free also **pauses a project after 7 days of inactivity**, which for a demo
environment means the first visitor after a quiet week waits for a restore.

### 3.5 Upstash + RQ command budget (feasible, needs measuring)

RQ is compatible with Upstash over `rediss://`, but RQ workers idle on `BLPOP`. Each
blocking call is one command against the free monthly allowance (500k). At a 10-second
block that is ~8,600/day ≈ 260k/month from one idle worker, before heartbeats and job
traffic. It fits, but only with the block interval tuned and a single worker. The brief
forbids keep-alive polling, and this is adjacent: the worker must idle cheaply.

### 3.6 Smaller blockers

| Blocker | Detail |
|---|---|
| Health endpoints | `/api/v1/health/` exists and checks the database. The brief asks for `/health` (liveness, no I/O) and `/ready`. Easy addition; Render's health check should point at the cheap one. |
| Hardcoded hosts | Only three, all benign: Ollama at `localhost:11434` (fallback provider, absent in cloud), and the CORS/`PUBLIC_APP_URL` defaults, which are already environment-driven. The frontend already reads `VITE_API_URL` with a `127.0.0.1:8000` fallback. |
| Cold start | Render free sleeps after ~15 minutes; the first request then waits ~50 s. The frontend's API client needs a timeout and an honest "waking up" state rather than a failure. |
| SMTP | Render free blocks outbound SMTP. Password reset would silently stop working. The code already degrades honestly when `SMTP_HOST` is empty, so the demo can ship with email off — but that must be a decision, not an accident. |
| Demo data | `scripts/seed_demo.py` and friends create synthetic institutions and courses. The local database holds real-looking course data; it must **not** be uploaded. |
| `.env` hygiene | `.env` is present locally and git-ignored; `.env.example` and `.env.production.example` exist. No secrets found committed in the working tree (a history scan is still owed before the repo is shared). |

## 4. Required code changes

Ordered by dependency. Items 1–3 are prerequisites for a working cloud deployment.

1. **Storage abstraction** (`app/services/storage.py`, new): `put`, `get`, `signed_url`,
   `delete`, `exists`, with `local` and `r2` backends chosen by `STORAGE_BACKEND`. Then
   migrate the five call sites in §3.1 plus the download endpoints in
   `notes/router.py` and `question_papers.py`. Object keys stored in Postgres;
   institution-scoped key prefixes; signed URLs issued only after the existing
   permission checks pass.
2. **Dependency split**: `requirements-api.txt` (FastAPI, SQLAlchemy, psycopg,
   pgvector, redis, rq, reportlab, pymupdf — no torch, no whisper, no docling, no
   nvidia wheels) and `requirements-worker.txt` (everything). The API must not import
   `sentence_transformers` or `faster_whisper` on any served path.
3. **Worker-mediated embeddings**: `app/rag/embeddings.py` is used by search and
   syllabus confirmation. With the model out of the API, those paths must either enqueue
   or report an honest "AI worker offline" state. This is the one place where the
   brief's architecture changes *behaviour*, not just deployment.
4. **Job lifecycle hardening**: statuses already exist for lectures. Add heartbeat,
   stale-claim recovery and an admin-visible worker status, per §14 of the brief.
5. **Health/readiness split**, CORS origins for the Render and custom domains, and
   `FORWARDED_ALLOW_IPS` for Render's proxy.
6. **Frontend**: SPA-or-SSR decision, `VITE_API_URL` wired in Render, cold-start
   handling, and direct-to-R2 upload for recordings so a 100 MB file does not transit
   the free instance.

## 5. Security risks

Good news first: the hard parts are already done — argon2 password hashing, JWT with a
start-up guard against placeholder secrets, CORS that refuses `*`, per-institution row
scoping enforced in SQL, sign-in throttling, per-person AI allowances, path-traversal
checks on the existing download endpoints, and media retention purging.

What the migration introduces or leaves open:

| Risk | Mitigation required before going public |
|---|---|
| R2 objects reachable without authorisation | Private bucket; signed URLs minted only after the existing ownership checks; short expiry; CORS limited to the site origin |
| Cross-tenant object access via guessed keys | Key prefix includes institution and course; authorisation checked server-side, never inferred from the key |
| Secrets in the repository history | Scan history before the GitHub repo is shared; rotate anything found. Not yet done. |
| Supabase service-role key leaking into the frontend | The frontend never talks to Supabase; only the API holds the connection string. Keep it that way — do not adopt Supabase Auth. |
| Public registration on a demo | Decide whether sign-up stays open; the brief asks for it to be restricted |
| Error detail leakage | Request-id error envelope already in place; verify no stack traces escape in the Render config |
| Laptop worker credentials | Worker `.env` holds database, Redis and R2 credentials. Outbound-only, never a listening port. |

## 6. Expected cloud resource requirements

| Service | Plan | Fits? |
|---|---|---|
| Render Web Service (API) | Free, 512 MB | Only after §3.2. Sleeps after 15 min. |
| Render Static Site (frontend) | Free | Yes, after the SPA decision |
| Supabase Postgres | Free, 500 MB | Yes for a demo. 36 tables, embeddings are 384-dim `vector` — a few thousand topics is kilobytes. Pauses after 7 days idle. |
| Upstash Redis | Free, 500k cmd/month | Yes with a tuned block interval and one worker |
| Cloudflare R2 | Standard, 10 GB free | Yes. Audio dominates: 90 min ≈ 80 MB at the current limits, so retention matters. |
| Laptop | — | Whisper base + BGE on CPU; one job at a time |

## 7. Files that need modification

New: `app/services/storage.py`, `app/api/v1/health` additions, `render.yaml`,
`requirements-api.txt`, `requirements-worker.txt`, `.env.cloud.example`,
`.env.worker.example`, `DEPLOYMENT_PLAN.md`, `LOCAL_WORKER_GUIDE.md`,
`SECURITY_CHECKLIST.md`, `COST_TRACKING.md`, `ROLLBACK_GUIDE.md`.

Modified: `app/api/v1/lectures/router.py`, `app/api/v1/syllabus/router.py`,
`app/api/v1/question_papers.py`, `app/api/v1/notes/router.py`,
`app/ai/pipeline/lecture_pipeline.py`, `app/core/config.py`, `app/main.py`,
`app/services/job_queue.py`, `scripts/worker.py`, `pyproject.toml`; frontend
`react-router.config.ts`, `app/lib/api/client.ts`, upload components.

Unchanged on purpose: every model, every service's business logic, the AI pipeline
itself, the institution scoping, and the existing single-server deployment path.

## 8. Migration and rollback plan

**Migration** follows the brief's phases, with the storage abstraction pulled forward
because everything else depends on it: branch → storage abstraction + dependency split
(local mode still passing tests) → cloud resources → Alembic against Supabase → seed
synthetic data → API to Render → frontend to Render → laptop worker → custom domains →
end-to-end tests.

**Rollback** is cheap by construction, and this is the main argument for doing it in
this order:

- The single-server Compose deployment is untouched and remains the fallback. Nothing in
  this migration deletes it.
- `STORAGE_BACKEND=local` restores filesystem behaviour in one environment variable.
- `REDIS_URL=` empty restores in-process queueing.
- `DATABASE_URL` pointed back at local Postgres restores the local database, which is
  never written to by the cloud deployment.
- The work happens on a `deployment/option-a` branch; `main` keeps working throughout.

**Preserved**: the local database is read-only in this exercise and is never uploaded;
the working localhost setup keeps running; no existing API contract changes.

## 9. What this audit does not yet establish

Stated so it is not mistaken for verified:

- Whether the Supabase pooler accepts this schema and its row locks — needs a real
  connection, not an assumption.
- Whether the API fits in 512 MB after the dependency split — needs measuring.
- Whether SPA mode breaks any route that relies on a server loader.
- Whether the repository's git history is clean of secrets.
- Actual Upstash command consumption under a real job.
