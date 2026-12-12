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

## Monitoring

- Health: `GET /api/v1/health/` answers 200 only when the database answers a query. Point an uptime monitor at it.
- Logs: `docker compose -f docker-compose.prod.yml logs -f api`. AI provider failures appear as `[LLMClient]` lines.
- Disk: recordings can be up to 250 MB each, so watch the `uploads` volume.

## Known limits (before scaling past one server)

- **One API process.** Lecture processing runs as in-process background tasks, and the sign-in and AI-request limits count in memory. Running several API processes would need a job queue (for example Redis with RQ or Celery) and a shared store for the limiter.
- **Files on local volumes.** Running several servers needs object storage (S3-compatible) instead.
- **No error tracking** is wired in.
- **AI capacity** is the main operational risk; see prerequisite 4.
- **Data retention:** recordings and transcripts are kept until a course is deleted. Institutions may require a retention period, which is not implemented yet.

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
