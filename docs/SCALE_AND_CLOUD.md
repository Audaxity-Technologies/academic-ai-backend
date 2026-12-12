# Scale and cloud: one institution of 1,250 people

Written for a concrete target — **200 teachers, 1,000 students, 50 heads of
department** in one institution — and grounded in measurements taken against this
code on 2026-12-12, not in estimates.

## What was measured

One uvicorn worker, PostgreSQL on the same machine, the heaviest student page
(`GET /student/dashboard`, which fans out to courses, notes, flashcards, mastery
and upcoming dates).

| Concurrent requests | Throughput | p50 latency | Worst | Errors |
| --- | --- | --- | --- | --- |
| 1 (warm) | — | **0.05 s** | — | 0 |
| 10 | 11.6 rps | 0.81 s | 0.86 s | 0 |
| 50 | **25.9 rps** | 1.38 s | 1.92 s | 0 |
| 100 | 20.7 rps | 2.82 s | 4.78 s | 0 |

Read for read: a single request is fast (50 ms), the process saturates at about
**25 requests per second**, and past that latency grows while throughput falls.
Nothing errored — the connection pool held — so the failure mode is slowness,
not refusal.

The revision sheet, which is the most expensive thing a student reads, served in
**14–27 ms**. The database is not the problem at this size.

## What that means for 1,250 people

The arithmetic that matters is **peak concurrency**, not headcount. Take the
worst realistic minute: a class ends, 40 students open the app at once while
their teacher uploads the recording, and three HODs are looking at delivery.

- **Browsing traffic is comfortably within reach.** Even at 20% of 1,250 users
  active in the same hour and a request every 30 seconds each, that is roughly
  8 rps against a 25 rps ceiling. One worker survives an ordinary day.
- **It does not survive a burst.** Results day, a timetable change, or the first
  ten minutes after a popular lecture is published will put 100+ requests in
  flight, and the measurement above says that is a 3–5 second page. Users read
  that as broken.

So the honest answer is: **one worker is enough for the average and not for the
peak, and this code cannot currently run more than one worker.** Three things
make that true, and all three are fixable.

### 1. Lecture processing runs inside the API process

`lecture_processing.run_lecture_processing` is a FastAPI background task. At
this institution's size, 200 teachers finishing afternoon classes means dozens
of transcriptions and note generations starting within the same ten minutes,
**in the same process that serves every page**. Transcription is CPU-bound; it
will starve the request loop. A server restart during that window loses the
in-flight lectures (the code now reclaims them and tells the teacher to submit
again, which is correct but is not the same as finishing the work).

**Fix:** move processing to a worker process — Redis plus RQ is the smallest
thing that works here, Celery if you want retries and scheduling. The API then
only enqueues, and workers scale independently of web traffic. This is the
single largest piece of work on the list and everything else waits behind it.

### 2. The rate limiters count in memory

Sign-in attempt limits and the per-person AI allowance are per-process
dictionaries. Run two API processes and a user gets two allowances, and an
attacker gets two sign-in budgets. **Fix:** move both counters to Redis — the
same Redis the job queue needs.

### 3. The connection pool is the default

`create_engine` is called with `pool_pre_ping` and nothing else, so SQLAlchemy's
defaults apply: 5 connections, 10 overflow. That held at 100 concurrent requests
because each request is short, but it is not a setting anyone chose. With four
workers it becomes 60 connections against PostgreSQL's default `max_connections`
of 100 — close enough to matter. **Fix:** set `pool_size` and `max_overflow`
explicitly, and put PgBouncer in front once there is more than one worker.

### What does *not* need fixing

The queries. Nothing measured here was slow, there was no N+1 blow-up on the
dashboard, and the revision sheet — which assembles four lectures' notes — came
back in 20 ms. Do not spend time on database optimisation; spend it on the three
items above.

## AI capacity is the real constraint

This is where the institution's size bites hardest, and no amount of hosting
fixes it.

Per teaching day at this size, assume 200 lectures recorded, each needing
transcription, note generation and syllabus alignment, plus 1,000 students with
a tutor each. That is thousands of model calls a day against what is currently
**one free Gemini key with one free Groq key as fallback**. Gemini was over quota
for six days this month and every AI feature in the product failed together,
with no degraded mode.

Before any institution of this size is onboarded:

- A paid tier with a quota that matches 200 lectures a day, and a measured cost
  per lecture so the per-student price can be set from evidence.
- A second provider that is actually independent, not a second free tier.
- A queue that holds work when the provider is down rather than failing it, so
  an outage delays notes instead of losing them.

## Moving to the cloud

Everything needed to deploy already exists in this repository — `Dockerfile`,
`docker-compose.prod.yml`, `deploy/Caddyfile` and `DEPLOYMENT.md`. **None of it
has ever been run**, because the image was never built for lack of disk space.
That is the first task, and it must happen on a machine that is not a laptop.

### The smallest honest production setup

| Piece | What it is | Why |
| --- | --- | --- |
| App server | One VM, 4 vCPU / 8 GB | Runs the API container and Caddy |
| Worker | One VM, 4 vCPU / 8 GB | Runs lecture processing; sized separately because it is CPU-bound |
| Database | **Managed PostgreSQL**, not a container | Backups, point-in-time recovery and failover you do not have to write |
| Object storage | S3 or equivalent | `uploads/` and `outputs/` are on local disk today; two servers cannot share a local disk |
| Redis | Managed, small | Job queue and the shared rate limiters |

Any of AWS, GCP, Azure or DigitalOcean will do this. DigitalOcean is the
cheapest to reason about; AWS is the one an Indian institution's procurement
team will recognise. **Pick on data residency first** — for schools, the data
must sit in an Indian region (`ap-south-1` on AWS, `asia-south1` on GCP).

### The order to do it in

1. **Build and run the image somewhere that is not this laptop.** Nothing below
   is meaningful until the container has started once.
2. **Move file storage off local disk.** Recordings and generated PDFs go to
   object storage; the database keeps pointing at them by key. This is a
   prerequisite for a second server, not an optimisation.
3. **Stand up staging** with the managed database, restore a backup into it, and
   run the migrations there first. Staging exists so that step 5 is not the first
   time a migration meets real data.
4. **Extract the job queue and the limiters to Redis.** Only now can you run
   more than one API process.
5. **Cut production over**, with a tested restore, an uptime check on
   `/api/v1/health/` and error tracking wired in before the first real user.

### Load testing, before any of it

The measurements at the top of this document were taken against one laptop
worker with a 38-user database. They are a floor, not a forecast. Before
onboarding 1,250 people:

- **Seed a realistic database** — 1,250 users, 200 courses, a term of lectures
  and notes each. Query plans change when a table stops fitting in memory, and
  nothing in this project has been run against a large table.
- **Load-test against staging, not a laptop**, with k6 or Locust, modelling the
  worst minute rather than the average: 100 students opening a course at once
  while 20 teachers upload recordings.
- **Test the failure you expect**: pull the AI provider's key mid-test and watch
  what the queue and the UI do.

## Where this leaves the product

The engineering under this is sound — 626 backend tests pass, measurement
refuses to overclaim, the tutor answers from the teacher's own notes and cites
them. What is missing before an institution of this size signs is not
performance work:

- **Invite-and-accept enrolment.** Adding a student by email today confirms
  whether that address has an account and returns the person's name.
- **Account deletion, data export and a retention policy.** None exist. You
  record classrooms containing minors; the DPDP Act requires verifiable parental
  consent and a route to erasure.
- **Consent at the point of recording.** Nobody in the room is asked.
- **Onboarding and billing.** Any signed-in user can create an institution and
  become its owner. There is no plan, no verification, no payment.
- **CI.** 650 tests nobody is obliged to run.
- **Error tracking.** Request ids exist and reach the logs, which is the hard
  half; they go nowhere a human will look.
