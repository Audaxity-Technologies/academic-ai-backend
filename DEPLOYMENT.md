# Deploying Audaxity

This guide covers running Audaxity on one Linux server with Docker: database, API, website and HTTPS. It assumes a few hundred users at one or a few institutions. Larger deployments need the changes listed under "Known limits".

## What you need first (external prerequisites)

These need someone with access to accounts, billing or DNS. None of them can be done from the code.

| # | Prerequisite | Why |
|---|---|---|
| 1 | A Linux server: 4+ CPU cores, 16 GB RAM, 60 GB disk, Docker Engine with Compose v2 | Speech-to-text (Whisper) and embeddings run on the CPU. Each lecture takes a few minutes. |
| 2 | Two DNS names pointing at the server, for example `app.example.org` (website) and `api.example.org` (API) | Caddy issues HTTPS certificates for both automatically. |
| 3 | Ports 80 and 443 open to the internet | Certificate issuance and HTTPS traffic. |
| 4 | **An AI provider with enough paid capacity**: a Groq key (GPT-OSS 120B, the content-generation baseline) on a paid tier, and optionally a Gemini key as a fallback | On free tiers the daily token budget runs out during normal use. Every AI feature (notes, syllabus extraction, plans, materials, tutor) then fails with an "AI unavailable" message. This is the most likely cause of a bad first week. |
| 5 | Off-server backup storage, for example an S3 bucket or another machine | For database and file backups (see below). |
| 6 | An error-monitoring or log service, if wanted (Sentry, Better Stack…) | Not wired in yet. Today logs go to `docker compose logs`. |
| 7 | **An email-sending service** that speaks SMTP (SendGrid, Amazon SES, Postmark, Mailgun, Google Workspace, a university relay), with the sending domain verified | "Forgot your password?" emails a reset link. Without it, people who forget their password need a link from their institution's owner or administrator, and independent teachers and students have no way back in. |
| 8 | A privacy policy and data-processing agreement for institutions | Lecture recordings and student questions are personal data, and transcripts are sent to the AI provider. |

## First deployment

1. Copy both repositories onto the server side by side: `academic-ai-backend/` and `academic-ai-frontend/`.
2. In `academic-ai-backend/`, copy `.env.production.example` to `.env.production` and fill it in. Generate secrets with the commands shown in that file. Never commit `.env.production`.
3. Build and start the database:
   ```
   docker compose -f docker-compose.prod.yml --env-file .env.production up -d db
   ```
4. Create the schema:
   ```
   docker compose -f docker-compose.prod.yml --env-file .env.production run --rm api alembic upgrade head
   ```
5. Start everything:
   ```
   docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
   ```
6. Check that the API is up:
   ```
   curl https://api.example.org/api/v1/health/
   ```
   It should answer `{"status":"healthy",…,"database":"ok"}`. It answers 503 when the database is unreachable.
7. Open `https://app.example.org`, create a teacher account, and walk one course through: syllabus, plan, record a lecture, approve the notes, then sign in as a student and ask a question.

The first lecture and the first syllabus confirmation are slow because the Whisper and embedding models download on first use. They are then cached on the `model_cache` volume.

**Do not** run `scripts/seed_demo.py` on a production database. It creates demo accounts with a shared password.

## Settings the API refuses to start without

The API stops at start-up, with a message in the logs, if:
- `JWT_SECRET_KEY` is missing, a placeholder, or shorter than 32 characters. With a known secret, anyone could forge a sign-in.
- `CORS_ORIGINS` contains `*`.

`CORS_ORIGINS` is set from `SITE_DOMAIN` by the compose file.

## Other settings (optional, with their defaults)

| Setting | Default | What it does |
|---|---|---|
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 60 | Lifetime of a sign-in token. The website renews it while it is open. |
| `SESSION_MAX_HOURS` | 12 | Renewals stop this long after the password was typed; then the person signs in again. |
| `AI_REQUESTS_PER_WINDOW` / `AI_WINDOW_MINUTES` | 40 / 10 | Per-person allowance on AI requests (tutor, flashcards, practice exams, voice). Beyond it the API answers 429. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_SECURITY` | empty, 587, empty, empty, empty, `starttls` | Outgoing email for password reset links. `SMTP_SECURITY` is `starttls` (port 587), `ssl` (port 465) or `none` (a local relay only). Email is off while `SMTP_HOST` or `SMTP_FROM` is empty. |
| `RESET_LINK_MINUTES` / `ADMIN_RESET_LINK_HOURS` | 60 / 72 | How long an emailed reset link lasts, and one an institution administrator issues. Every link works once. |
| `REDIS_URL` | empty | Where the sign-in limit, the AI allowance, in-flight lecture claims and the lecture queue live. Empty keeps all four in the API process's own memory, which allows only one API process. See **Running more than one process**. |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | 10 / 10 | Database connections, **per process**. Multiply by the number of API and worker processes and compare with PostgreSQL's `max_connections`. |
| `RETENTION_RECORDING_DAYS` / `RETENTION_DEBUG_DAYS` | 90 / 90 | How long a finished lecture's recording and working folder are kept. `0` keeps them forever. See **Personal data**. |
| `LOG_LEVEL` | INFO | Every log line carries the request id; an unexpected error tells the user a reference that matches it. |

Sign-in attempts are limited to 5 wrong passwords per email, or 30 per address, in 15 minutes.

`PUBLIC_APP_URL` (the website's address, used in reset links) is set from `SITE_DOMAIN` by the compose file.

## Password recovery

There are two ways back into an account:

- **By email.** "Forgot your password?" on the sign-in page emails a link that works once and lasts 60 minutes. It needs the SMTP settings above. Requests are limited to 3 per email and 20 per address in 15 minutes, and the answer never says whether an address has an account.
- **From an institution.** An owner or administrator opens Teaching delivery, enters a member's email under "Reset a member's password", and passes the link on in person or through a channel they trust. It lasts 72 hours and works once. It works only for plain members: an owner or administrator of any institution resets by email, so that an administrator in one institution cannot take over an account that runs another. Each issued link is logged with who issued it and for whom.

Setting a new password signs the account out everywhere and makes every earlier reset link stop working.

## Updating

```
git pull                      # in both repositories
docker compose -f docker-compose.prod.yml --env-file .env.production build
docker compose -f docker-compose.prod.yml --env-file .env.production run --rm api alembic upgrade head
docker compose -f docker-compose.prod.yml --env-file .env.production up -d
```

Take a database backup before running migrations. Read new migration files before applying them: this project keeps migrations additive, and a migration that drops or rewrites data needs a plan.

Restarting the API while a lecture is being processed leaves that lecture "Making notes". The next time it is viewed it is marked as interrupted, and the teacher can press **Try again**. Restart outside teaching hours where possible.

## Backups and recovery

What must be backed up:
- **Database** (`pgdata` volume): accounts, courses, notes, plans, conversations.
- **Files**: `uploads` (recordings, syllabi, question papers) and `outputs` (note PDFs, generated slides). The database points at these files, so a database restored without them gives broken downloads.

`debug_outputs`, `syllabus_output` and `model_cache` can be rebuilt and need no backup. `debug_outputs` holds intermediate transcripts, so treat it as personal data.

Nightly example (run from cron on the server and copy the results off the server):

```
docker compose -f docker-compose.prod.yml exec -T db pg_dump -U audaxity -Fc audaxity > backup-$(date +%F).dump
docker run --rm -v academic-ai-backend_uploads:/u -v academic-ai-backend_outputs:/o -v "$PWD":/b alpine tar czf /b/files-$(date +%F).tgz /u /o
```

To restore, stop the API, run `pg_restore --clean --if-exists -d audaxity` into the `db` container, untar the files into the two volumes, and start the API again. **Test a restore on a spare machine before relying on the backups.**

## Personal data: export, deletion and retention

Three obligations, and all three are now in the product rather than in a policy
document nobody can enforce.

**Export.** `GET /api/v1/users/me/export` returns everything held about the
signed-in person as one JSON file — account, courses, saved items, flashcards
and their review history, study goals, what the system concluded about their
understanding, and every tutor conversation. It is on the Profile page as
**Download my data**.

**Deletion.** `DELETE /api/v1/users/me`, asking for the password again, erases
the account and everything personal to it. It **refuses, by name**, while the
account still owns courses: deleting a teacher then would take their lectures
and notes away from the students revising from them. Hand the course over or
delete it first.

**Retention.** Recordings and the intermediate working folders expire:

```bash
python scripts/purge_expired_media.py --dry-run   # what would go
python scripts/purge_expired_media.py             # do it
```

Run it nightly on the machine that holds the files. The windows are
`RETENTION_RECORDING_DAYS` and `RETENTION_DEBUG_DAYS` (90 days each by default;
`0` keeps that kind forever). Only *finished* lectures are purged — a failed one
keeps its recording, because retry rebuilds the notes from it — and notes are
never touched. **Run `--dry-run` first on a real installation**: the first run
deletes the only copy of every old lecture's audio, and the count tells you
whether someone typed 9 instead of 90.

## Monitoring

- Health: `GET /api/v1/health/` answers 200 only when the database answers a query. Point an uptime monitor at it.
- Logs: `docker compose -f docker-compose.prod.yml logs -f api`. AI provider failures appear as `[LLMClient]` lines.
- Disk: recordings can be up to 250 MB each, so watch the `uploads` volume.

## Running the API without the models

The default install puts everything on one machine, which is right for the single
server this guide describes. A split deployment — a small hosted API with the heavy
work on another machine — installs two different sets instead.

```
pip install -e "."            an API process: no models
pip install -e ".[ai]"        the AI worker: faster-whisper, BGE, Docling
pip install -e ".[ai,gpu]"    the same, on a host with an NVIDIA GPU
pip install -e ".[ai,voice]"  …and the local lecture voice
```

Why bother: measured on this project, the full set installs **3,695 MB** and the API
set **269 MB**. The difference is PyTorch, CTranslate2, Docling's layout model and the
CUDA runtime, none of which an API process ever loads. A 512 MB host cannot hold the
first number.

This works because every heavy import in the codebase is made inside the function that
needs it, so an API process starts and serves all 180 routes with none of them
installed. What changes is what happens when a request genuinely needs an embedding:

| Flow | Without the models |
|---|---|
| Course search, AI tutor | **Keeps working**, on keyword search alone. Answers are less good; nobody sees an error. |
| Confirming a syllabus | **503**, naming the AI worker. The draft is untouched and can be confirmed once the worker is back. |
| Preparing course search (indexing) | **503**, same reason. |
| Uploading a question paper | Succeeds. The questions are extracted and saved; the syllabus matching is skipped with a warning on the paper. |
| Transcribing a lecture | Done by the worker, which has the models. Unaffected. |

None of this applies once the hosted providers below are configured: then embeddings
come from Cloudflare and every row above works normally.

The embedding model is never substituted. Stored vectors are 384-dimensional BGE, and
a vector from a different model would be quietly meaningless against them, so the only
answers on offer are the real model or an honest refusal.

`AUDAXITY_SKIP_MODEL_WARMUP=1` belongs on any API process that does not install the
models: without it the start-up warm-up thread tries to load one that is not there,
logs the failure and gives up, which is harmless but misleading in the logs.

## Running the AI on hosted models (no worker)

The free Render deployment (`render.yaml`) runs without any machine holding the
models. Three settings move the heavy steps to hosted services, and the API does them
itself instead of queueing them:

| Setting | Value on Render | What it does |
|---|---|---|
| `TRANSCRIPTION_PROVIDER` | `groq` | Lecture audio goes to Groq's `whisper-large-v3` (`GROQ_LECTURE_STT_MODEL`). The recording is decoded with PyAV, cut at pauses into pieces of about eight minutes (15 MB each, under the free tier's 25 MB limit) and sent as 16 kHz mono WAV. Timestamps are measured from the start of the recording, as before. |
| `EMBEDDING_PROVIDER` | `cloudflare` | Embeddings come from Cloudflare Workers AI, running the same `BAAI/bge-small-en-v1.5` with CLS pooling. Measured against the local model: equal to four decimal places, so stored vectors stay valid and nothing is re-embedded. Needs `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_AI_TOKEN` (an API token with only "Workers AI: Read"). |
| `LECTURE_JOBS` | `in_process` | Lectures are made inside the API even though `REDIS_URL` is set for shared limits. Without it they would wait in a queue no worker reads. |

Syllabus files need no setting: on a host without Docling, PDFs are read with
PyMuPDF's text and table reader and Word files with a built-in reader. Scanned PDFs
still need OCR, which this host does not have.

All three default to `auto`, which keeps the local models wherever they are installed,
so a laptop with the `ai` group behaves exactly as before. To go back to the worker on
Render, set them to `auto`, `auto`, `queue` and run `scripts/worker.py`. The tag
`local-worker-baseline` marks the code from before this path existed.

What this costs:

- **Classroom audio leaves your infrastructure.** Recordings go to Groq and note text
  to Cloudflare. The consent notice and the institution's data agreement must say so.
- **Free quotas.** Groq limits audio per day and Cloudflare allows 10,000 "neurons" a
  day. When Cloudflare runs out, search and the tutor fall back to keywords and
  confirming a syllabus asks to try again; when Groq runs out, the lecture fails with
  an "AI unavailable" message and can be resubmitted.
- **A restart mid-lecture** loses that run; the lecture is marked interrupted and can
  be resubmitted, as with any in-process job.

## Known limits (before scaling past one server)

- **Files on local volumes.** Running several servers needs object storage (S3-compatible) instead. This is the remaining blocker to a second *machine*: the API and the worker both read and write `uploads` and `outputs`, so today they must share a disk.
- **No error tracking** is wired in.
- **AI capacity** is the main operational risk; see prerequisite 4.

## Running more than one process

Set `REDIS_URL` and the four things that have to be shared — the sign-in limit,
the per-person AI allowance, the guard against the same lecture being submitted
twice, and the queue of lectures waiting for notes — move out of each process's
memory and into Redis. `docker-compose.prod.yml` does this for you: it includes a
`redis` service and a `worker` service, and sets `REDIS_URL` on both the API and
the worker.

Leave `REDIS_URL` unset and nothing changes from how this project has always
worked: one API process that makes the notes itself, which is right for a laptop
and for a single small installation.

**With Redis configured:**

- The API only enqueues a submitted lecture; `scripts/worker.py` does the work.
  Transcription stops competing with serving pages.
- Several API processes are safe. `--workers N` on uvicorn, or `--scale api=N`.
  Before this, two workers meant two sign-in budgets and two AI allowances.
- Workers scale separately: `docker compose -f docker-compose.prod.yml --scale worker=3 up -d`.
  Lecture processing is the CPU-bound half and deserves its own sizing.
- Watch the queue with `rq info --url $REDIS_URL`.

**What it does not change.** A worker killed mid-lecture still leaves that
lecture `processing`, and the API still reclaims it and tells the teacher it was
interrupted — the queue makes the work survive a *website* restart, not a worker
crash. And if Redis is unreachable when a lecture is submitted, the API processes
it in-process rather than losing it: a degraded deployment beats a lost class.

**Connection pool.** `DB_POOL_SIZE` (10) and `DB_MAX_OVERFLOW` (10) are per
process. Four API processes plus three workers is up to 140 connections against
PostgreSQL's default `max_connections` of 100 — raise one or lower the other, or
put PgBouncer in front.

## Pre-launch checklist

- [ ] Server meets the sizing above, Docker installed, ports 80/443 open
- [ ] DNS for both names points at the server
- [ ] `.env.production` filled, secrets generated freshly, file readable only by the deploy user
- [ ] Paid AI provider capacity confirmed (Groq paid tier, optionally Gemini)
- [ ] SMTP settings filled; "Forgot your password?" tested with a real inbox (check the spam folder too)
- [ ] `alembic upgrade head` applied
- [ ] `https://api…/api/v1/health/` healthy, `https://app…` loads with a valid certificate
- [ ] One full teacher journey and one student journey done on the live site
- [ ] Nightly backups running and copied off the server; one restore tested
- [ ] Uptime monitor on the health URL
- [ ] No demo seed data in the production database
- [ ] Privacy policy and institution agreement in place
