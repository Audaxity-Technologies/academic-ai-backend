# Minutes: where the money goes, and what to cut (31 December 2026)

Prices change. The per-unit prices and the monthly model are in
`docs/costing/Minutes_API_costs.xlsx`. This note covers *what* drives the
spending and what can be cut, so it stays true when prices move.

## Infrastructure

The pilot stack in `render.yaml` costs nothing per month:
- Render free web services.
- Supabase free.
- Upstash Redis and Blob free.
- Groq, Cloudflare Workers AI and Gemini free tiers.

The price of free shows up in three places:

| Limit | Effect | When to pay |
| --- | --- | --- |
| The Render free API sleeps after 15 minutes idle, and the first request takes about a minute to wake it. | The first person each morning waits. A lecture being processed when it sleeps or restarts has to be retried. | When a teacher is relying on it day to day. The smallest paid instance removes both. |
| Supabase free: a 500 MB database, few connections, and the project pauses after a week without activity. | The pool is set to 5. Recordings live in Blob, not the database, so 500 MB covers a long pilot. | When the database passes about 300 MB, or the pause starts getting in the way. |
| Free AI tiers have per-minute and per-day limits. | Lecture processing queues behind rate limits rather than failing. The AI allowance keeps one person from using it all. | When a day's lectures stop fitting in a day. |

The infrastructure changes in this audit avoid paying early:
- Streaming uploads keep the 512 MB instance from running out of memory.
- Releasing database connections during AI work makes the five-connection
  pool enough.
- Polling that backs off and pauses in hidden tabs keeps idle tabs from
  costing requests.
- The 2.3 MB logo became 1.8 kB.

No keep-alive pings have been added, and none should be.

## AI inference

A 50-minute lecture uses roughly **80,000 input tokens and 17,000 output
tokens** of text generation, plus its transcription (Groq Whisper large-v3)
and embeddings (Cloudflare, free).

**Syllabus alignment is about 70% of the text tokens.** It reads the
transcript in 1,800-character windows with 200 characters of overlap, and
sends each window to the verifier with its candidate topics. That is about 28
verifier calls for a typical lecture.

Cuts, in order of size:

1. **Wider alignment windows**: `SYLLABUS_CHUNK_SIZE=6000` with an overlap of
   400. This means about 8 calls instead of 28, and roughly 3× fewer alignment
   tokens: around half of all the text spending per lecture. It is one
   setting, with no code change.
   **It is not switched on**, because it changes what alignment finds. The
   verifier sees more topics at once and may mark coverage differently. Run
   the alignment evaluation at both sizes first, and switch only if coverage
   agreement stays where it is. That keeps to the rule of not changing
   production behaviour just to improve a metric.
2. **Skip realignment when nothing changed.** "Realign course" runs every
   lecture again. Skipping lectures whose transcript and active syllabus
   version are unchanged costs nothing in quality. It is a small change and
   the next one worth making.
3. **Use a smaller model for verification and announcements.** Both are
   classification-shaped work. As with item 1, measure before switching: the
   evaluation set already exists.
4. **Cap Gemini's thinking budget.** Thinking tokens are billed as output and
   are currently uncapped. A fixed budget for note writing, and a smaller one
   for verification, limits the worst case without changing typical output.
5. **Keep a usage ledger.** The client already reads token usage from each
   response (`llm_client.usage_from`). Writing it to a table by feature and
   course turns this estimate into a measurement. It is the cheapest way to
   find the next cut.

Already in place:
- Hosted Whisper and embeddings, instead of a paid always-on worker.
- No AI call in ordinary unit tests.
- A per-person AI allowance, now also on the ten teacher routes that lacked
  it.
- A ceiling on every model call.
- No local-model retries on the hosted stack.

What was deliberately **not** cut: the transcription model (large-v3, not
turbo) and the note-writing model. You decided earlier that accent accuracy,
latency and note quality are not to be traded for cost.
