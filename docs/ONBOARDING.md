# Getting a second person running

Everything here was run on a Windows machine with PowerShell. It takes about
twenty minutes, most of it waiting for installs.

## Read this first: the repository has no data in it

A clone gives you the **application**, not the **database**. Every account,
course, syllabus and note lives in PostgreSQL on whichever machine created it,
and none of that is in git — deliberately. Notes are a teacher's work and a
student's revision material, so a database dump of real usage is not something
that belongs in a repository that anyone with read access can clone.

So the `@dryrun.example` accounts — the Design and Analysis of Algorithms
course, its eight modules, its approved notes — **do not exist on a fresh
checkout**. They were built on one machine, through the product's own API, over
the course of the dry run written up in [the dry run report](DRY_RUN_BCSE204L.md).

What you can have instead, in order of how much work it is:

| | What you get | What it costs |
| --- | --- | --- |
| **Seed it** (below) | Three institutions, courses, a confirmed syllabus, an approved plan, real notes | Twenty minutes. No API credits — the seeds call no model |
| **A database dump** | Exactly the dry-run data, DAA course included | Someone has to produce and hand over the dump |
| **Deploy it** | One instance you both sign in to | A server, a managed database, and the API keys below |

The seeded data is not a lesser copy of the dry-run data. It is a different and
in some ways better demonstration: it covers a school, a coaching academy and a
college, and it deliberately includes a course that is *behind*, which is the
state the oversight dashboard exists to show and which the dry-run course never
reached.

## What you need installed

- **Python 3.12** — the backend is on 3.12.14.
- **Node 20+** for the frontend.
- **Docker Desktop**, for PostgreSQL. You can use your own PostgreSQL 18 instead,
  but the migrations run `CREATE EXTENSION vector` and pgvector has no Windows
  installer — it needs an MSVC build against the server headers. The compose file
  uses an image with it already compiled, which is why it exists.

## The database

From `academic-ai-backend`:

```powershell
$env:AUDAXITY_DB_PASSWORD = 'choose-a-dev-password'
```

```powershell
docker compose -f docker-compose.dev.yml up -d
```

It listens on **5433**, not 5432, so it sits beside any PostgreSQL you already
have rather than fighting it for the port. It is bound to localhost only.

## The backend

```powershell
python -m venv .venv; .\.venv\Scripts\pip.exe install -r requirements.txt
```

Copy `.env.example` to `.env` and fill it in. Three entries matter to get
started:

- `DATABASE_URL` — `postgresql://audaxity:<your-password>@127.0.0.1:5433/audaxity`.
  Use **127.0.0.1, not localhost**. On Windows `localhost` resolves to `::1` as
  well, the port is published on IPv4 only, and libpq tries `::1` first with no
  timeout set. That measured 130 seconds per connection against 0.04 for the
  IPv4 literal — every query appears to hang rather than fail.
- `JWT_SECRET_KEY` — any long random string. Yours, not shared.
- `GEMINI_API_KEY` and `GROQ_API_KEY` — **your own keys.** Without them the app
  runs and the seeded data is fully browsable, but anything that calls a model
  (parsing a syllabus, writing notes, the AI tutor) will fail. Never copy
  someone else's key into your `.env`.

Then:

```powershell
.\.venv\Scripts\alembic.exe upgrade head
```

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

`http://127.0.0.1:8000/docs` should now list the API.

## The data

Each of these is idempotent — it looks every row up before creating it, never
deletes, and never touches a row it did not create. Running one twice changes
nothing the second time, so re-running after a failure is safe.

```powershell
.\.venv\Scripts\python.exe -m scripts.seed_demo
```

```powershell
.\.venv\Scripts\python.exe -m scripts.seed_teaching_demo
```

```powershell
.\.venv\Scripts\python.exe -m scripts.seed_jee_physics
```

```powershell
.\.venv\Scripts\python.exe -m scripts.seed_delivery_demo
```

```powershell
.\.venv\Scripts\python.exe -m scripts.seed_student_progress_demo
```

```powershell
.\.venv\Scripts\python.exe -m scripts.seed_daa_demo
```

In order: the three institutions and their people; a confirmed syllabus with an
approved plan and a class that already has a teaching PDF and a deck; a physics
course in good order; and a chemistry course that is genuinely behind, so the
oversight dashboard has something to find. The next adds sample practice by the five
demo college students, and a head of department, so the Students page has results to show.
It counts practice from the last 14 days, so run it close to a demonstration.
The last adds Design and Analysis of Algorithms, three weeks into its term: nine recorded
classes with notes, one of them waiting for the teacher's approval. Its dates are counted
back from the day it is first run.

**The accounts these create**, all with the password printed by `seed_demo` when
it finishes (`MinutesDemo!2026` — demo data, not a secret, and it exists only on
your own machine):

| Role | Email |
| --- | --- |
| School principal | `principal@demo-school.example` |
| School teacher | `teacher@demo-school.example` |
| Coaching director | `director@demo-coaching.example` |
| Coaching faculty | `faculty@demo-coaching.example` |
| College registrar | `registrar@demo-college.example` |
| College head of department | `hod@demo-college.example` |
| College teacher, course in progress | `kavya@demo-college.example` |
| College professor | `professor@demo-college.example` |

Start as the **college professor** to see a course, its plan and its notes, and
as the **registrar** for the delivery dashboard with every teacher on it.

## The frontend

From `academic-ai-frontend`, in a second terminal:

```powershell
npm install; Copy-Item .env.example .env.local
```

```powershell
npm run dev
```

It serves on `http://localhost:5173` and expects the API on 127.0.0.1:8000,
which `.env.example` already points at.

One warning from experience: the production build's bundler is a native binary
that needs real memory. On a 16 GB machine with the API, the dev server and a
browser open it has failed to allocate partway through and exited with a bare
`memory allocation of N bytes failed`. Nothing is wrong with the code — close
something and run it again.

## If you want the dry-run data specifically

It has to be copied from the machine that has it. On that machine the database
is a normal PostgreSQL 18 install on 5432, not the compose container, so the
dump runs against it directly — substitute your own database name and user:

```powershell
& "C:\Program Files\PostgreSQL\18\bin\pg_dump.exe" -h 127.0.0.1 -p 5432 -U postgres -d audaxity -Fc -f .\audaxity.dump
```

That file contains real notes and a password hash for every account. Hand it
over directly; do not commit it, and do not put it anywhere with a link that
outlives the handover.

Restoring it on the other machine, against an **empty** database created by the
steps above. If that machine used the compose file, its database is on 5433 with
the user `audaxity`:

```powershell
& "C:\Program Files\PostgreSQL\18\bin\pg_restore.exe" -h 127.0.0.1 -p 5433 -U audaxity -d audaxity --clean --if-exists .\audaxity.dump
```

`--clean` drops what it is replacing. Run it only against a database you are
willing to lose, never one with work on it.

The dump carries the accounts with it, so after a restore you sign in with the
`@dryrun.example` addresses and their password — not the seeded demo ones above.
