# Local setup and run

Everything needed to start Minutes on one machine and sign in. Verified on Windows with
PowerShell on 14 November 2026.

## 1. What you need

* Python 3.12 with the project's `.venv` (already present in `academic-ai-backend`).
* PostgreSQL with the `pgvector` extension, holding the `academic_ai` database.
* Node.js with the frontend's `node_modules` (already present in `audaxity_frontend`).

No Docker, Redis or Celery. The application does not use them, and none was added.

## 2. Environment

The backend reads `.env` in `academic-ai-backend`. `.env.example` lists every variable.
**Never commit the real `.env`, and never put a key in source control.**

The only variable the application cannot start without is `DATABASE_URL`. AI provider
keys are optional: without them the application starts, every non-AI workflow works, and
the AI features report that their provider is unavailable rather than inventing an answer.

## 3. Start it

Four commands, from `M:\Audaxity_backend\academic-ai-backend`:

```powershell
.venv\Scripts\python.exe -m alembic upgrade head
```

```powershell
.venv\Scripts\python.exe -m scripts.seed_demo
```

```powershell
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Then, from `M:\Audaxity_backend\audaxity_frontend`, in a second terminal:

```powershell
npm run dev
```

Open **http://localhost:5173**. The frontend talks to the backend on port 8000, which is
fixed in `app/lib/api/client.ts`, so the backend must be on that port.

## 4. Check it is up

```powershell
curl http://127.0.0.1:8000/api/v1/health/
```

The interactive API documentation is at **http://127.0.0.1:8000/docs**.

To verify the whole system end to end, with the backend running:

```powershell
.venv\Scripts\python.exe -m scripts.smoke_demo --base http://127.0.0.1:8000
```

It exercises institution visibility, the teacher's courses, the student's courses and
dashboard, tenant isolation, scope restriction and failure handling, and prints a pass
or fail for each. It should report **29 passed, 0 failed**.

## 5. Demo accounts

`scripts/seed_demo.py` is idempotent: running it again changes nothing. It creates three
institutions, one per education segment, with clearly labelled synthetic data.

All demo accounts share one password:

```
MinutesDemo!2026
```

**These are local development credentials. Change them before deploying anything.**

| Institution | Role | Email |
| --- | --- | --- |
| Demo Public School (school) | Owner | `principal@demo-school.example` |
| | Teacher | `teacher@demo-school.example` |
| | Students | `student1@demo-school.example` … `student5@…` |
| Demo Competitive Academy (coaching) | Owner | `director@demo-coaching.example` |
| | Faculty | `faculty@demo-coaching.example` |
| | Students | `aspirant1@demo-coaching.example` … `aspirant5@…` |
| Demo State College (college) | Owner | `registrar@demo-college.example` |
| | Faculty | `professor@demo-college.example` |
| | Students | `undergrad1@demo-college.example` … `undergrad5@…` |

The `.example` domain is reserved for documentation and can never be a real address,
which is deliberate: these accounts cannot collide with anyone's mail.

Every demo record is named with a `Demo` prefix or a `demo-` slug, so synthetic data is
obvious both on screen and in the database.

## 6. Running the tests

```powershell
.venv\Scripts\python.exe -m pytest -q
```

```powershell
$env:AUDAXITY_DATABASE_INTEGRATION = "1"; .venv\Scripts\python.exe -m pytest -q
```

The second form additionally runs the opt-in PostgreSQL workflows, which need the
database migrated to head.

Frontend:

```powershell
npm run typecheck
```

```powershell
npm run build
```

## 7. If something goes wrong

**`UndefinedColumn` on a flashcard or course query** — the database is behind the code.
Run `alembic upgrade head`.

**`Missing institution context`** — an institutional route was called without an
institution. Send `X-Institution-Id`, or use a route that carries `institution_id` in
its path.

**Login rejected with "not a valid email address"** — the account uses a reserved TLD
such as `.test` or `.invalid`. The seed repairs its own accounts automatically; a
hand-made account needs a domain the validator accepts.

**The frontend loads but every request fails** — the backend is not on port 8000, or is
not running.

**An AI feature reports its provider is unavailable** — that is the intended behaviour
with no API key configured. Everything else keeps working.
