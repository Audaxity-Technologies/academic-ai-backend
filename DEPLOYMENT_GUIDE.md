# Deploying Minutes to Render

The free-tier demo deployment: a static frontend, an API that sleeps, a hosted
Postgres, and an AI worker that stays on a laptop. Everything in this guide is driven
by [`render.yaml`](render.yaml); read that file alongside this one, since it carries
the reasoning for each setting and this carries the steps.

For the single-server Docker deployment, which is still supported and is the rollback
path, see [DEPLOYMENT.md](DEPLOYMENT.md).

## What is already provisioned

| Piece | Where | Identifier |
|---|---|---|
| Postgres + pgvector | Supabase, `ap-south-1` | project `minutes-demo`, ref `ggmqqibzcsyjhqalnyup` |
| Queue | Upstash Redis, `ap-southeast-1` | `minutes-demo` |
| Object storage | Upstash Blob (private bucket) | `audaxity-minutes-demo` |
| Blueprint | Render, Manan's workspace | `minutes-demo`, `exs-dchdfonlot8c73c2iscg` |

All on free plans. The Supabase project reported **$0/month** when created. Nothing is
on a paid plan and nothing needs a card.

The database is still **empty**. The schema is applied by `alembic upgrade head` in the
API's start command, on the first successful deploy — not by hand, so Alembic stays the
one authority on what the schema is.

## Step 1 — let Render see the frontend repository

The blueprint's first plan failed with exactly one error:

```
services[1].branch: branch deployment/option-a could not be found
```

The branch exists — Render cannot read that repository. Its Git credentials cover
`academic-ai-backend`, which is how it read `render.yaml`, but not
`academic-ai-frontend`.

Grant it, in the Render dashboard under
**Account Settings → Git Deployment Credentials**, by giving the Render GitHub App
access to `Audaxity-Technologies/academic-ai-frontend` as well. Then re-plan the
blueprint.

## Step 2 — collect the four secrets

The blueprint marks these `sync: false`, so Render asks for them and they never enter
a repository, a build log or a chat window. Set them on the service's **Environment**
page, or supply them when approving the sync.

`JWT_SECRET_KEY` is **not** in this list: Render generates it and nobody ever sees it.

### `DATABASE_URL`

```
postgresql://postgres.ggmqqibzcsyjhqalnyup:<DB-PASSWORD>@<POOLER-HOST>:6543/postgres
```

- Take `<POOLER-HOST>` from Supabase → **Connect** → *Transaction pooler*. Copy it
  rather than typing it: the regional prefix changes between projects.
- `<DB-PASSWORD>` is the project's database password. It was generated when the
  project was created and nobody holds it, so reset it in Supabase →
  **Settings → Database → Reset database password** and paste the new one straight
  into Render.
- Port **6543**, and the username is the pooler form `postgres.<project-ref>`. The
  direct host (`db.<ref>.supabase.co:5432`) resolves to IPv6 only on the free tier and
  Render cannot reach it.
- Leave the scheme as plain `postgresql://`. See the note in `render.yaml` before
  changing it.

### `UPSTASH_BLOB_TOKEN`

Upstash console → Blob → bucket `audaxity-minutes-demo` → the read-write token. The
bucket is private and stays private; the API signs short-lived URLs (read 5 minutes,
write 10) and authorises the reader before signing.

### `REDIS_URL`

Upstash console → Redis → `minutes-demo` → the `rediss://` URL, with TLS. Without it
the API still serves; lectures simply stay queued until the worker and the queue are
both present.

### `GROQ_API_KEY` and `GEMINI_API_KEY`

The tutor and note generation. Absent, those features report themselves unavailable
rather than failing oddly, so the demo still stands up without them.

## Step 3 — approve the sync

Re-plan, read the plan, then approve it — in the dashboard if you are setting the
secrets there. Expect the **first deploy to fail** if you approve before the values
are set: the API stops at start-up when `JWT_SECRET_KEY` is unusable or the database
is unreachable, which is the intended behaviour. Set the values, then redeploy.

Watch for these in the first deploy's log, in order:

1. `uv pip install --system -r pyproject.toml` resolving ~71 packages and **no**
   `torch` — if PyTorch appears, the wrong dependency group is being installed and
   the service will run out of memory.
2. `alembic upgrade head` creating 51 tables and ending at revision `x0e1f2a3b4c5`.
3. `Uvicorn running on http://0.0.0.0:<port>`.
4. The health check at `/api/v1/health/` going green.

## Step 4 — the custom domains

In Render, add `api.audaxity.in` to **minutes-api** and `minutes.audaxity.in` to
**minutes-web**. Render then gives a target for each. Add them at Hostinger as `CNAME`
records.

Touch nothing else in that zone. The `MX` and `TXT` records belong to Zoho and
removing one silently stops the company's mail.

## Step 5 — the AI worker

The worker is not on Render and cannot be: it needs the models, which are 3.4 GB that
no free instance can hold. It runs on a laptop, reads the same Upstash queue and
writes to the same bucket. See [LOCAL_WORKER_GUIDE.md](LOCAL_WORKER_GUIDE.md).

Until it is running, the deployment is honest about what it cannot do rather than
broken: uploads succeed and queue, search answers on keywords alone, and confirming a
syllabus returns a 503 that names the worker. See DEPLOYMENT.md, "Running the API
without the models", for the full table.

## What the free tier actually costs

The API sleeps after 15 minutes without traffic and takes roughly 50 seconds to wake,
so the first visitor after a quiet night waits. **Do not** add a pinger to keep it
awake: it is against the spirit of the tier, and the brief forbids it. If the wait is
unacceptable for a live demo, the honest fix is to open the page a minute before, or
to pay for an instance that does not sleep.

The frontend is static, so it never sleeps. Only data arrives late.
