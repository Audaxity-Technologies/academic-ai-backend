# Minutes: production readiness review (31 December 2026)

This review covers the backend (`academic-ai-backend`) and the web app
(`audaxity_frontend`) on branch `deployment/option-a`, as they are meant to run
on the free hosted stack in `render.yaml`:
- Render web services for the API and the web app.
- Supabase Postgres.
- Upstash Redis and Blob.
- Groq Whisper for transcription, Cloudflare Workers AI for embeddings, and
  Gemini with Groq for text.

Everything marked "fixed" below has a test that was run. Nothing here has been
checked on Render itself yet, because the deployment is still waiting on
account steps (end of this document).

## Verdict

**Ready for a supervised pilot with synthetic or consented data. Not yet ready
for unsupervised use by an institution.**

The serious problems the audit found are fixed: a tenant boundary, a crash,
login limits that could be bypassed, and memory and connection exhaustion.
What remains falls into three groups:
- Hardening that matters at scale, rather than for a pilot.
- Two decisions only you can make: email verification, and the cost settings
  that change output.
- Running it once for real on the hosted stack.

## What the audit found and what was done

### Security

| Finding | Severity | Status |
| --- | --- | --- |
| Any user could create an institution and adopt any independent course by its id. That gave them its notes and locked its students out. | Critical | **Fixed.** An independent course can be adopted only into an institution its teacher actively belongs to (`institution_academic_service.attach_course`). |
| Per-address sign-in and password-reset limits read the left-most `X-Forwarded-For` entry. The caller writes that entry, so a script could change its apparent address on every attempt. | High | **Fixed.** The limits read the entry Render's proxy appended (`app/core/client_address.py`, `TRUSTED_PROXY_HOPS=1` in `render.yaml`). |
| Email matching was case-sensitive. `PROF@uni.edu` could register next to `prof@uni.edu` and claim invitations sent to the other. | High | **Fixed.** Lookups are case-insensitive, new addresses are stored in lower case, and migration `y1f2a3b4c5d6` adds a unique index on `lower(email)`. The migration refuses to run if duplicates already exist. None exist in the local databases. |
| Ten teacher AI routes had no AI allowance: lecture upload, transcript, retry, regenerate, syllabus parse, split again, realign, mapping retry, plan proposal and class materials. One account could spend the whole provider quota. | High | **Fixed.** All ten spend the per-person allowance. |
| An invitation sent before a suspension could let the suspended member back in. | Medium | **Fixed.** Only an invitation sent after the suspension restores membership. |
| `/docs` and `/openapi.json` were public in production. | Low | **Fixed.** They are off on Render (`PUBLIC_API_DOCS=0`). |
| Links in note pictures and slide credits were used without checking the scheme. KaTeX's `trust` was left at its default. | Low | **Fixed.** Only `https://` links render as links, and KaTeX `trust:false` is pinned. |
| The student dashboard route did not check the role. | Low | **Fixed.** It is wrapped in `RequireRole`. |
| There is no email verification, so someone can register an invitee's address before the invitee does. | Medium | **Open: your decision.** It needs working email on the hosted stack. The pilot can go ahead without it, as long as invitations are sent only to people you know. |
| A known email address can be locked out for 15 minutes by five wrong passwords. | Low | **Open.** This is accepted for the pilot. The alternative, a CAPTCHA or proof-of-work, costs more than it saves at this size. |
| The session token is kept in `localStorage`, and there is no Content-Security-Policy. | Medium | **Open.** A CSP header on the static site is the next step. Moving the token to an httpOnly cookie means changing CORS and CSRF handling and should get its own change. |
| Dependencies | — | Frontend `npm audit`: 0 high, 4 moderate, all in dev tools. Backend: bandit finds nothing at high severity and high confidence. `pip-audit` runs in CI and reports what it finds there. |

### Reliability and performance

| Finding | Status |
| --- | --- |
| Search, the study companion and past-paper answers crashed on Render. The reranker was enabled by default, but its library is not installed there. | **Fixed.** The reranker is used only when it is both enabled and installed. |
| A recording (up to 250 MB) was read wholly into memory before upload. The instance has 512 MB. | **Fixed.** Uploads stream from disk. |
| Background lecture jobs held a database connection through minutes of transcription and AI calls. With a five-connection pool, two lectures and a tutor question blocked the whole site. | **Fixed.** The connection is released before the AI work starts, in both the audio path and the transcript path. |
| A model call had no time limit. On a host with no local model server, it also tried Ollama on localhost before giving up. | **Fixed.** Every call has a 180 s ceiling (`LLM_REQUEST_TIMEOUT`), and the local fallback is off on Render (`LLM_LOCAL_FALLBACK=0`). |
| Pages that wait on background work asked at a fixed pace, even from hidden tabs. | **Fixed.** Checks back off from 3 s to 30 s and pause while the tab is hidden. One failed check no longer ends a lecture's wait. |
| The logo was a 2.3 MB PNG on every page. | **Fixed.** It is now a 1.8 kB WebP. First-visit JavaScript is 395 kB, and CI fails the build above 450 kB. |
| Syllabus alignment locks the lecture row (`FOR UPDATE`) for the whole alignment. | Open. This is harmless while one alignment runs at a time. |
| The course index is rebuilt inside the request that needs it, and BM25 keeps its corpus in an `lru_cache`. | Open. This is fine at pilot size. Move it to a job once courses have hundreds of lectures. |
| The student dashboard makes about 30 queries and writes notifications on GET. | Open. It is measured and acceptable for now; it is the first place to look if pages feel slow. |
| `tutor_live` makes synchronous database calls inside async code. | Open. It only matters with many simultaneous voice sessions. |

### Architecture

- **There are two answer paths**, `rag/service` and `tutor_service`, and two
  lecture pipelines (audio and transcript). They have drifted apart before:
  the reranker crash only reached one of the paths. Merging them is the
  largest structural clean-up left.
- **In-process jobs disappear with the instance.** On the free plan the API
  sleeps after 15 minutes without traffic, and a deploy restarts it. A lecture
  being processed at that moment stays "processing" until the existing
  orphan check (`reclaim_if_orphaned`) marks it failed, and the teacher
  presses Retry. That is acceptable for a pilot. A paid worker, or the Redis
  queue that already exists, removes the problem.
- **`debug_outputs` are written to the instance's own disk**, which does not
  survive a restart. Nothing reads them back, so nothing breaks. Turn them off
  or move them to Blob before relying on them for debugging production.

## Automated testing and CI

Both repositories run their checks on every push to `main` or
`deployment/**`, and on every pull request.

**Backend** (`.github/workflows/tests.yml`) has three jobs:
- **unit**: the whole pytest suite, with no database.
- **postgres**: a fresh pgvector Postgres 17. It runs `alembic upgrade head`
  from empty, then the suite again with the real-database tests switched on.
  Those tests run inside rolled-back transactions.
- **security**: `pip-audit` and `bandit`.

**Frontend** (`.github/workflows/checks.yml`): type check, vitest, a
production build, the 450 kB first-visit budget, and `npm audit` at high
severity.

The postgres job does **not** run `alembic check`. It was tried, and it
reports 15 differences between the models and the migrations. All 15 are
index names and partial indexes that the migrations create and the models
don't declare; none is a missing table or column. Making the models declare
them is a separate tidy-up, and `alembic check` can be added after that.

That job found a real-database test that had stopped matching the product: it
still added students directly, from before students had to accept an
invitation, and it recorded without the class notice. The test has been
brought up to date and passes.

## Onboarding and product analytics

**Onboarding.** `GET /api/v1/onboarding` works out each person's next steps
from what they have actually done, for teachers, students and institution
administrators. A step ticks itself when the thing happens, wherever it was
done. The checklist shows on each role's home page until everything is done
or the person hides it.

**Analytics.**
- The browser reports page views, onboarding clicks and errors shown to
  `POST /api/v1/events`.
- The server accepts only names and properties from a fixed list, replaces ids
  in paths with `:id`, and stores the person as a keyed hash rather than their
  id.
- Events carry no free text, content or email.
- A browser that sends Do Not Track or Global Privacy Control sends nothing.
- Events are deleted after 180 days by the existing purge script.

**The summary.** `GET /api/v1/product-analytics/summary` gives:
- People active over a day, a week and the period.
- Daily active people, the most-used screens, and errors by kind.
- Two funnels computed from the product's own records:
  - Teachers: signed up → course → confirmed syllabus → lecture → notes →
    first student.
  - Students: signed up → joined → asked the tutor → practice test.

The whole platform is visible only to platform administrators. An
institution's owner or administrators can see their own institution's usage.

There is no screen for the summary yet: it is an API that returns JSON. A
small dashboard on top of it is a sensible next step once there is pilot
traffic to look at.

## What deployment still waits on (your steps)

1. A Supabase project on the new account. Its **Transaction pooler**
   connection string goes into Render as `DATABASE_URL`.
2. Render's GitHub app needs access to `academic-ai-frontend`. The blueprint
   plan failed because Render could not see that repository's branch.
3. A Cloudflare API token with **Workers AI: Read**, plus the account id.
4. Typing the secrets into Render yourself: Groq, Gemini, Cloudflare, Upstash,
   the database URL and the JWT secret.
5. Checking Groq's audio limits for your account against the number of lecture
   hours you expect in the pilot.

After that, the blueprint is planned again and the URLs in `render.yaml` are
pointed at the `onrender.com` addresses until DNS is set up.
