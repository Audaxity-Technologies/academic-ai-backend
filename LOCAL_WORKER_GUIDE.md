# Running the AI worker on a laptop

The worker is the half of Minutes that thinks. It transcribes lectures, writes notes,
embeds passages and aligns them to a syllabus. It is not deployed to Render and cannot
be: it needs faster-whisper, BGE and Docling, which are 3.4 GB installed and would not
fit in a free instance's memory even idle.

So it runs on a machine you own. It reaches the same Upstash queue and the same Upstash
Blob bucket as the hosted API, which is the whole reason the split works: the two
processes never talk directly and neither needs to know where the other is.

```
   browser ──→ minutes-web (CDN)
                   │
                   ↓
            minutes-api (Render, no models)
             │           │
             │           └──→ Upstash Blob  ←──┐
             └──→ Upstash Redis (queue)  ←──┐  │
                                            │  │
                                      this laptop
                                   (models, GPU optional)
```

## Install

```powershell
git clone https://github.com/Audaxity-Technologies/academic-ai-backend
cd academic-ai-backend
python -m venv .venv
.venv\Scripts\pip install -e ".[ai]"
```

Add `voice` for the local lecture voice (`".[ai,voice]"`, another 327 MB), and `gpu`
for the CUDA runtime if the machine has an NVIDIA card (`".[ai,gpu]"`). On a CPU-only
machine the `gpu` group is a gigabyte of nothing — leave it out.

The first run downloads the model weights from Hugging Face, roughly 1.5 GB, and that
download is the slowest part of the first lecture. To get it over with before a demo:

```powershell
.venv\Scripts\python -c "from app.rag.embeddings import warm_embedding_model; warm_embedding_model()"
```

## Configure

Copy `.env.worker.example` to `.env` and fill it in. The worker needs exactly four
things from the cloud, and deliberately nothing else:

| Setting | Same value as the API's |
|---|---|
| `DATABASE_URL` | yes — the same Supabase pooler URL |
| `REDIS_URL` | yes — the same Upstash queue |
| `UPSTASH_BLOB_TOKEN` | yes — the same bucket |
| `STORAGE_BACKEND` | `upstash_blob` |

And one of its own:

| Setting | Value | Why |
|---|---|---|
| `AUDAXITY_SKIP_MODEL_WARMUP` | `0` | the opposite of the API: load the model at boot, so the first lecture does not pay for it |

There is no concurrency setting. `scripts/worker.py` is a plain RQ worker and takes one
job at a time by design; running two lectures at once means running two processes.

`.env.worker.example` deliberately omits `CORS_ORIGINS`, `PUBLIC_APP_URL` and the SMTP
settings. The worker serves no HTTP and sends no mail, so giving it those credentials
would widen what a compromised laptop could reach for no benefit. This is the brief's
"each component should receive only the credentials it needs", made concrete.

## Run

```powershell
.venv\Scripts\python scripts\worker.py
```

It logs the queue it is listening on and then one line per job. Leave it running; it
reconnects on its own if the network drops.

## Checking it is actually working

Queue a lecture from the web app, then watch:

- **The worker's own log** — the job appearing, the transcription, then the note.
- **The lecture's status in the app** — queued → processing → ready.
- **Nothing in the API's log.** The API's part is over once the job is queued, and
  seeing transcription work there would mean the models got installed on Render after
  all.

If a lecture stays `queued` and the worker log stays silent, the two are not looking at
the same queue: check that `REDIS_URL` is byte-identical in both places, TLS
(`rediss://`) included.

## What stops when the laptop is off

Nothing breaks; a set of features report themselves unavailable, which is the behaviour
the split was designed to produce rather than a failure to apologise for.

| Flow | Laptop off |
|---|---|
| Signing in, browsing courses, reading notes | unaffected |
| Uploading a lecture | succeeds, and waits in the queue |
| Course search, AI tutor | answers on keyword search alone |
| Confirming a syllabus, preparing search | 503, naming the AI worker |

Queued lectures are picked up when the worker comes back. Nothing is lost by closing
the lid, only delayed.

## Don't

- **Don't point it at the production database while testing changes to it.** It writes
  notes, embeddings and alignments; a half-finished migration on the laptop's branch
  will write rows the hosted API cannot read.
- **Don't run two workers against one queue on one machine** unless it has the memory
  for two copies of the models. They each load their own, and a machine that swaps is
  slower than one worker was. Two workers on two machines is fine — that is what the
  shared queue is for.
- **Don't process real lectures or student records** on a personal laptop without the
  institutional permission, participant consent and data-handling arrangements that
  requires. The demo data is synthetic on purpose.
