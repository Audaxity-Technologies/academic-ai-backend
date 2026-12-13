# Talking to the tutor: where the seconds go

Measured on 2026-12-13 against the running stack, same key, same course, same
voice. Every number here is from a real request, not an estimate.

## What it was

| Stage | Before |
| --- | --- |
| Speech to text (Groq Whisper turbo) | 5.1 – 6.3 s |
| Answer (Groq `gpt-oss-120b`, retrieval included) | 1.6 – 2.8 s |
| First spoken part (Gemini TTS) | **49 – 54 s** |
| **To first sound** | **~57 s** |

Fifty-seven seconds. A student asks a question out loud and waits the better
part of a minute before the tutor says anything. Nobody asks a second question.

## What was actually wrong

**The text-to-speech model.** Same text, same voice, same key:

| Model | First call | Second |
| --- | --- | --- |
| `gemini-3.8-flash-tts` | 5.3 s | 4.9 s |
| `gemini-3.8-flash-lite-tts` | 4.9 s | 3.7 s |
| `gemini-3.1-flash-tts-preview` | **47.6 s** | **44.7 s** |

The preview model cost a flat ~48 seconds *whatever the text*: twenty characters
took 47.5 s and forty-eight took 48.0 s. A fixed cost that does not move with the
work is queueing, not synthesis — the preview model is simply not served at
conversational speed. The generally-available model is the same voices at a tenth
of the wait, and is now the default.

**A new HTTPS client per question.** `GroqWhisper.transcribe` built a `Groq()`
on every call, throwing away the connection pool and paying for a fresh TLS
handshake to a server a continent away, inside the gap the student is sitting
through. One cached client now.

## What it is

| Stage | After | Range | Runs |
| --- | --- | --- | --- |
| Speech to text | **1.2 s** | 0.9 – 1.8 s | 2 |
| Answer | **1.5 s** | 1.0 – 2.1 s | 4 |
| First spoken part | **~5 s** | 4.9 – 6.8 s | 5 |
| **To first sound** | **~8 s** | | |

Seven times faster. Usable, and still not real-time.

### A caveat on the speech figure, because it is not a clean number

Later runs of the same measurement returned in 0.2–0.7 s, which is impossible —
nothing synthesises three seconds of audio in two hundred milliseconds across a
continent. They were **503s**: the quota had run out, and the route was failing
fast rather than speaking.

```
ClientError 429 RESOURCE_EXHAUSTED — You exceeded your current quota
```

Thirty-odd measurement calls exhausted the free tier's text-to-speech allowance
for the day. The successful figures above are from before that point, and the
8–11 s readings in between were throttling rather than synthesis.

Two things follow, and the second is the important one.

The first is methodological: **time a speech call together with its status
code.** A fast failure and a fast success look identical on a stopwatch, and the
frontend's own fallback to the device voice means a student might not notice
either — they would simply hear a robotic voice and assume that is the product.

The second is commercial. A handful of measurements emptied the day's quota.
Forty students in a pilot, each asking a few spoken questions, would do the same
inside the first lesson — and the tutor's voice would quietly degrade to the
browser's for everyone. **Voice is not pilot-ready on a free key**, independently
of how fast it is, and the cost per spoken answer needs measuring on a paid tier
before anyone promises an institution a talking tutor.

## What is already right, and was not the problem

- **Parts are prefetched.** `createServerSpeaker` fetches part *n+1* while part
  *n* is playing, so only the first part is ever waited for. Longer parts earn
  their keep: 165 characters yields 11.6 s of audio in 5.8 s, so playback stays
  comfortably ahead once it starts.
- **The device voice is the fallback.** If the natural voice fails, the browser
  speaks the whole answer immediately rather than leaving silence.
- **Repeats are free.** Synthesised parts are cached in memory: the same text
  came back in 15 ms.

## Why ~8 s is the floor for this design, and what real-time needs

Three HTTP request/response round trips, strictly in order: the recording cannot
be transcribed until the student stops speaking, the answer cannot start until
the transcript exists, and the voice cannot start until the answer does. Each
leg's latency is paid in full, one after another.

Two things would move it, in order of effect:

**1. Stream the answer (medium).** The answer is generated whole and sent whole:
time-to-first-byte equals total time, so the student sees nothing for 1.5 s and
then everything at once. Streaming tokens would put the first words on screen in
roughly 0.4 s and — more usefully — let the first sentence go to the voice while
the rest is still being written, overlapping two of the three legs. The catch is
that the tutor's model returns a JSON object carrying the answer *and* its
citations, so streaming means either incrementally parsing partial JSON or
changing the response protocol, and the citations are not worth risking for a
second.

**2. The Live API — built, and measured below.** `gemini-4-live`,
`gemini-3.8-live` and the native-audio models are on this key already. They take
audio in and give audio out over a single WebSocket, with the course material as
a system instruction and the student able to interrupt mid-sentence. That
collapses all three legs into one streaming connection and is what "feels
real-time" actually means — sub-second, barge-in, no turn-taking lag.

It is a different architecture, not a tuning exercise: a WebSocket endpoint,
session lifetime and cost control, retrieval moved to the start of the session
rather than per question, and a fallback to this request/response path for
browsers and networks that cannot hold the socket. The per-person AI allowance
would need rethinking too, since a live session is not a countable request.

## Notes for whoever tunes this next

- `GEMINI_TTS_MODEL` and `GROQ_STT_MODEL` are environment variables. The lite TTS
  model is about a second faster than the default and was not made the default
  because the comparison was latency only — nobody has listened to both.
- **Watch the status, not just the clock.** A 503 from an exhausted quota
  returns in 0.2 s and looks like the fastest call of the day.
- **Cold start is real.** The first answer after a server restart took 34.6 s,
  against 1.0–2.1 s warm. That is the first student of the day's experience, and
  it is worth a deliberate warm-up before a pilot rather than a surprise.
- Measure with real browser audio, not a WAV. These numbers used a 226 KB
  uncompressed WAV; the browser sends webm/opus roughly ten times smaller, so
  the transcription figure here is pessimistic.

---

# The live tutor, measured

Built on 2026-12-13 (`app/api/v1/tutor_live.py`, `app/services/tutor_live.py`,
`app/lib/live-tutor.ts`) and held against the real service, speaking a real
question into a real session on the demo physics course.

```
student stopped speaking at 6.31s
FIRST SOUND 0.00s after the student stopped speaking
turn complete at 20.31s, 14.1s of audio received
```

Twice, consistently. **The tutor starts speaking as the student stops** — the
model's voice-activity detection ends the turn and begins generating during the
trailing silence, so the first audio frame arrives before the student has
noticed they finished.

And it answered from the teacher's notes, naming the class:

> *"That is right. In your torque and angular acceleration class, you learned
> that torque is to rotation what force is to translation. The most important
> part is choosing your axis correctly and getting the sign right."*

For comparison, the same question through the request/response path:

| | To first sound |
| --- | --- |
| Before any of this work | ~57 s |
| After the TTS model fix | ~8 s |
| **Live session** | **~0 s** |

## What the design does, and why

- **The token is the first frame, not a query parameter.** A browser cannot set
  an Authorization header on a WebSocket, and a token in the URL is written into
  every access log and proxy trace it passes. Nothing is accepted on the socket
  until that frame has been checked by the same function HTTP uses —
  `authenticate_token`, shared rather than copied, so the password-stamp and
  inactive-account checks cannot drift apart.
- **Refusals are indistinguishable.** A bad token, a course that is not yours
  and a course that does not exist all close with 1008 and one sentence, exactly
  as they do over HTTP.
- **The briefing is approved notes only**, in teaching order, capped at 24k
  characters, and a course that overflows is reported as `partial` rather than
  silently truncated — a tutor briefed on half a course while claiming the whole
  of it is the failure mode worth preventing.
- **One session per person, a 15-minute ceiling, 90 seconds of silence ends it.**
  A live socket is a meter running; a forgotten tab must not run it all night.
- **Interruption is relayed and acted on.** When the student talks over the
  answer the server sends `interrupted` and the browser drops everything already
  queued. Without that the tutor keeps talking over them for several seconds,
  which is precisely what makes a voice assistant feel like a machine.

## Still to do

- **Retrieval as a tool call.** The briefing is the whole grounding today, so a
  course larger than the budget is served a prefix of itself. The Live API
  supports tool calls; `search_course_material` is the right shape, and it also
  restores per-answer citations.
- **The conversation is not saved.** Transcripts reach the student's screen and
  nowhere else. A spoken question that produced a good explanation ought to be
  in their notes afterwards.
- **Cost per minute is unmeasured.** The per-request AI allowance does not apply
  to a session, and nothing yet counts what a live minute costs. That number is
  needed before this is offered to an institution, not after.
