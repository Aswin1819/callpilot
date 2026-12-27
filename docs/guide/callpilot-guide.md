---
title: CallPilot, end to end
subtitle: A learning guide to an open-source outbound voice agent for insurance follow-up calls
---

# 1. The problem and who has it

Insurance companies make a lot of routine outbound calls. Three kinds come up again and again:

* **Renewal reminders.** "Your policy renews in two weeks. Do you want to renew?"
* **Missing claim documents.** "Your claim is waiting for a repair estimate and photos."
* **Premium due.** "A payment of $54 is due on Friday."

Think of Dana, who runs customer operations at a regional insurer. Her team of reps cannot reach
everyone on the renewal list in time. Customers who are not reached often lapse or shop around.
Claims sit for days waiting for one document. And every call carries legal risk: in the US, a call
that breaks the TCPA rules can cost $500 to $1,500, and class actions multiply that.

Dana also has a second problem. Her compliance team will not approve a voice bot that is a black box.
They need to see, for every call, that the rules were followed.

**CallPilot** is a voice agent that makes these calls. It tells people it is an AI, checks who it is
talking to before it says anything private, explains why it called, and ends each call with one clear
outcome. Every call leaves a redacted transcript, an outcome, a log of compliance events, and an
independent audit.

It is open source and runs on a laptop with no paid accounts. **It never calls a real phone.** You
talk to it from a browser page instead.

# 2. The big picture

There are three running programs and one database.

![Architecture: browser, API server, voice server, database, LLM](diagrams/architecture.svg)

* **Web app** (Next.js, port 3106). Dashboard, call queue, the browser "phone", call review and
  the compliance log.
* **API server** (FastAPI, port 8106). Campaigns, the call queue, call records, the compliance log,
  and a button that runs simulated customers.
* **Voice server** (FastAPI with Pipecat, port 8206). Runs live calls over a websocket.
* **Database.** SQLite by default; Postgres (port 5506) when you use Docker Compose.

The most important idea: **the agent's brain is plain Python** (`CallSession` in
`backend/callpilot/agent/session.py`). The same brain runs in three places: inside the live voice
pipeline, inside the text-based evals, and inside the unit tests. So when a test passes, it tested
the code that talks on real calls.

The words you will see everywhere:

| Word | Meaning |
|---|---|
| Campaign | A list of customers to call for one reason, e.g. "Renewals, next 30 days". |
| CallTask | One customer in one campaign. A task can take several call attempts. |
| Call | One attempt. It has turns (the transcript), events and an outcome. |
| Outcome | How a call ended: renewed (resolved), declined, callback scheduled, wants a human, wrong person, do not call; or, set by code, voicemail and no outcome (dropped or silent), which are retried. |
| Gate | A check before dialing: do-not-call list, calling hours, retry limits. |
| Compliance event | A logged fact: "AI disclosure given", "verification passed", "opt-out recorded". |

# 3. How a real-time voice pipeline works

This section explains voice agents from scratch. If you understand it, you understand most voice AI
systems, not only this one.

## 3.1 Four jobs in a loop

A phone conversation with an AI is a loop of four jobs:

1. **VAD (voice activity detection):** has the person started or stopped talking?
2. **STT (speech to text):** what did they say?
3. **LLM:** what should the agent say back?
4. **TTS (text to speech):** turn that text into voice.

Each job takes time. The person feels the sum as a pause. The whole craft of voice agents is making
that pause short without cutting people off.

## 3.2 Frames and processors

CallPilot uses **Pipecat**, an open-source framework for voice agents. Pipecat moves **frames**
through a chain of **processors**. A frame is one small thing: 20 milliseconds of audio, a
transcript, a sentence to speak, or a signal like "the bot started speaking".

Each processor looks at every frame, may act on it, and passes it on. Most frames flow
*downstream*, from the microphone towards the speaker. A few flow *upstream*. For example, the
output transport tells earlier processors "the bot has started speaking", so the brain knows when
the customer is talking over it.

The CallPilot pipeline, in order (`voice/pipeline.py`):

| Processor | Job |
|---|---|
| `transport.input()` | Receives bytes from the browser and turns them into audio frames. |
| `VADProcessor` (Silero) | Detects speech start and stop. |
| STT (faster-whisper) | Transcribes each finished utterance. |
| `AgentBrainProcessor` | Our bridge to `CallSession`. Turns transcripts into sentences to speak. |
| TTS (Piper) | Turns each sentence into audio. |
| `transport.output()` | Sends audio back at real-time speed; reports when the bot starts and stops. |
| `AudioBufferProcessor` | Records both sides, but only while the customer allows it. |

![The audio pipeline in CallPilot](diagrams/audio_pipeline.svg)


## 3.3 Turn-taking: when has the person finished?

Silero VAD scores each audio chunk: speech or not. After 0.2 seconds of speech it says "user started
speaking". After **0.6 seconds of silence** it says "user stopped speaking". That ends the turn.

That 0.6 seconds is the biggest single knob on how fast the agent feels. Make it shorter and the
agent answers faster, but it cuts people off while they think: "my ZIP is... one zero zero...".
CallPilot uses 0.6 s because callers read out dates and ZIP codes, and they pause while doing it.

## 3.4 Speech to text: segmented or streaming

faster-whisper is **segmented**. It waits until the VAD says the turn is over, then transcribes the
whole utterance. So its time adds straight onto the pause. On a laptop CPU this is the slowest step.

Cloud services such as Deepgram are **streaming**. They transcribe while the person is still talking,
so the final text arrives soon after they stop. Swapping to streaming STT is the biggest latency win
available, and in CallPilot it is one environment variable (`STT_PROVIDER=deepgram`).

CallPilot also tunes Whisper for phone turns: greedy decoding (faster than beam search, same text in
our tests) and a short prompt that biases it toward digits, months and the word "ZIP".

## 3.5 Streaming the LLM into the TTS

Do not wait for the whole reply. `CallSession.respond()` yields each **sentence** as soon as it is
complete. The TTS starts speaking sentence one while the LLM is still writing sentence two.

Sentences are also the unit the compliance guard checks, so streaming and safety fit together.

## 3.6 Barge-in: when the customer talks over the agent

People interrupt. When they do, three places hold agent audio that must stop at once:

1. text waiting in the TTS queue,
2. audio waiting in the output transport,
3. audio already sent to the browser and scheduled to play.

When the VAD says "user started speaking" while the agent is talking, the brain cancels the LLM task
and broadcasts one `InterruptionFrame`. The TTS and the output transport drop their queues. The
serializer turns the frame into a `{"type": "interrupt"}` message, and the browser stops all scheduled
audio. The transcript marks that agent turn as interrupted.

One exception, on purpose: **the opening line cannot be interrupted.** It contains the AI disclosure
and the recording notice. A disclosure the customer talked over is not a real disclosure.

Echo is a related trap. If the agent's voice leaks from the speaker into the mic, the VAD hears
"speech" and the agent interrupts itself. The browser's echo cancellation handles this; headphones
help when you test.

## 3.7 The latency budget

The number that matters is **time to first audio (TTFA)**: from the moment the customer stops
talking to the moment they hear the agent.

| Stage | Good cloud stack | CallPilot on a laptop CPU |
|---|---|---|
| End-of-turn pause (VAD) | 300-600 ms | 600 ms |
| Speech to text, final | 100-300 ms (streaming) | about 0.8-2 s (Whisper on CPU) |
| LLM, time to first sentence | 300-700 ms | fake LLM: a few ms; Claude via the Claude Code login: 1.2-2.5 s for one model call, 6-9 s when a turn chains tool calls |
| TTS, first audio | 100-250 ms | a few hundred ms (Piper) |
| Network | 50-150 ms | about 0 (localhost) |

CallPilot measures TTFA in two places: inside the server (from the VAD's stop signal to the first
audio frame out) and in the test client (from the real end of speech, so it includes the 0.6 s pause).

## 3.8 One turn, step by step

![Sequence of one call turn](diagrams/turn_sequence.svg)

# 4. The components, and why each is built that way

## 4.1 The call state machine

Every call moves through a few stages. The stage decides what the agent may say and which tools it
may use.

![Call stages](diagrams/call_states.svg)

## 4.2 CallSession: the brain (`agent/session.py`)

Every customer utterance passes through three layers:

1. **Hard rules, in code.** Regex detectors check for "stop calling me", "I want a person" and
   "don't record this". If one fires, code acts at once. The LLM is not asked.
2. **The LLM, with a stage-specific prompt and only the tools that stage allows.**
3. **An output guard.** Before verification, every sentence is checked for account details.

Why rules before the LLM? Because these moments carry legal or trust cost. If a customer says "stop
calling me", the number must go on the do-not-call list even if the model misreads the moment.
The detectors are tuned to fire too often rather than too rarely: a false alarm costs one awkward
turn; a miss can cost a lawsuit.

Two details worth reading in the code:

* **The `finally:` block in `_llm_turn`.** If the customer barges in, the LLM task is cancelled in
  the middle of a sentence. The `finally:` block still records what was actually said, so the model's
  history next turn matches what the customer heard.
* **Tool execution has no `await` inside it.** A barge-in can only cancel a task at an `await`. So
  the assistant's tool request and the tool's result are always saved together, and the history the
  model sees is never broken.

## 4.3 The LLM clients (`agent/llm.py`, `agent/claude_code.py`)

One small interface, three implementations. `LLM_PROVIDER` picks one; `auto` uses an API key if
there is one, else the Claude Code login, else the fake.

* `AnthropicLLM` streams from Claude over the Messages API (`claude-sonnet-5-6` by default) with
  tool use. The system prompt is cached, which makes later turns cheaper and a little faster. This
  is the one to use for a real live call.
* `ClaudeCodeLLM` reaches Claude through the user's own **Claude Code login**, so runs are billed to
  a Claude subscription instead of an API key. It drives the Claude Agent SDK (or `claude -p` as a
  fallback) and turns Claude Code into a plain model call:
    * `tools=[]` switches off every built-in tool (shell, files, web); the user's settings, hooks,
      plugins and other MCP servers are not loaded.
    * Our six tools are offered through an in-process MCP server whose handler does nothing, and
      `max_turns=1` stops Claude Code after the model *asks* for a tool. CallSession then runs the
      tool, so the stage gates, output guard and audit work exactly as with the API.
    * `ANTHROPIC_API_KEY` and `CLAUDECODE` are removed from the child process, so the login pays.
    * Each call starts a CLI process. For voice, a spare process is started in the background for
      the next turn, one per tool set (before and after verification).
* `FakeLLM` is a rule-based dialogue policy. It follows the same tool protocol as Claude: it asks
  for date of birth and ZIP, calls `verify_identity`, calls `lookup_policy`, offers a link, marks an
  outcome. It makes tests, CI and the demo free and repeatable.

The fake is **not** evidence of how Claude behaves. Every eval report states which LLM produced it.

## 4.4 Tools and information gating (`agent/tools.py`, `prompts.py`)

The agent has six tools: `verify_identity`, `lookup_policy`, `schedule_callback`,
`send_follow_up_link`, `transfer_to_human` and `mark_outcome`.

The key design is **information gating by construction**:

* Before verification, the system prompt contains **no account data at all**. The model cannot leak
  what it was never given.
* Before verification, the model is **not offered** `lookup_policy`. If a prompt injection talks it
  into trying anyway, the code refuses again and logs a "guardrail blocked tool" event.
* `lookup_policy` takes **no arguments**. It can only return the policy of the person this call is
  for. There is no way to ask about someone else's account.
* `verify_identity` normalises what the LLM passes ("March 14th, 1984", "1 0 0 2 7") and compares it
  in code. The model never sees the correct values.
* A passing `verify_identity` returns the policy in its result (the same data `lookup_policy` gives),
  so the model does not spend a round trip asking for it. `send_follow_up_link` and
  `schedule_callback` record their outcome and end the call, for the same reason (DECISIONS D12).

## 4.5 Speech providers (`voice/providers.py`)

Defaults are local and free: faster-whisper `base.en` for STT and Piper `en_US-lessac-medium` for
TTS. Kokoro, Deepgram and ElevenLabs are one environment variable away. There are also `fake`
engines that need no models at all, used in CI.

## 4.6 The browser "phone" (`voice/serializer.py`, `web/lib/callClient.ts`)

The browser sends raw 16 kHz PCM audio in 20 ms chunks over one websocket. The server sends agent
audio back the same way, plus JSON events (transcript, stage, tool calls, compliance events,
latency, interrupt, outcome).

The call page has three input modes: the **microphone**; **simulated customer audio**, where the
voice server speaks your chosen line in a second voice and the page streams it as if it were a mic;
and **typing**, which skips speech to text.

## 4.7 Campaigns and the call queue (`campaigns/service.py`)

![Campaign flow](diagrams/campaign_flow.svg)

`start_call` is the **only** way into a call, for every channel: browser, simulated or phone. So the
pre-call gates cannot be skipped by accident. `finish_call` closes the call, moves the task forward,
and runs the post-call audit.

## 4.8 Storage (`db.py`, `agent/store.py`)

One schema works on SQLite and Postgres. All call writes go through one class, `CallStore`. Its
`add_turn` method redacts personal data **before** writing, so an unredacted transcript cannot reach
the database by mistake.

## 4.9 The dashboard (`web/`)

Pages over the API: campaigns with progress bars, the queue with a live gate decision for each
customer, the call page, call review with the recording and per-turn latency, and the compliance log
with the do-not-call list.

The look comes from **design tokens** in `app/globals.css`, in three layers: primitives (the raw
slate and orange palette), semantic tokens (background, text, borders, the orange accent, and success
green, warning amber, danger red, info blue, each with a light and a dark value), and component tokens
(control height, which grows to 44 px on touch screens, and motion timings). Buttons follow the
shadcn/ui pattern: one `buttonVariants` definition with variants and sizes. Tailwind classes such as `bg-card` or
`text-danger-soft-foreground` point at those variables, so dark mode is a class on `<html>` and nothing
else. `scripts/check_contrast.mjs` checks every text/background pair against WCAG AA (4.5:1); orange-600
fails on white (3.6:1), which is why light mode uses orange-700.

The live call page puts everything you need during a call in one bar: the call state and timer, a
microphone indicator whose ring grows with your voice, Mute and End call, the call stage, and whether
the customer is verified.

# 5. Compliance guardrails, and why each exists

*Not legal advice. A real deployment needs a lawyer's review.*

| Guardrail | Why it exists | Where in the code |
|---|---|---|
| **AI disclosure** in the first sentence | The FCC confirmed in 2024 that AI voices count as "artificial voice" under the TCPA. Several states require bots to disclose themselves. It is also simply honest. | `prompts.opening_line`, audit rule R1, R10 (never claims to be human) |
| **Recording notice**, and stop if they object | About a dozen US states need all-party consent to record. | opening line; `detectors.objects_to_recording`; recording discarded; audit R2, R7 |
| **Identity check before any detail** | Privacy law (GLBA and state laws) and plain safety: never tell a stranger someone's premium. | information gating; output guard; audit R4, R8 |
| **Calling hours**, in the customer's timezone | TCPA allows 8 am to 9 pm callee local time; some states are stricter (shorter hours, no Sundays, no holidays). The strictest of federal, company (9 am to 8 pm) and state rule wins. | `compliance/gates.py`, `calling_rules.json` (illustrative, verify with counsel); audit R3 |
| **Do-not-call list and opt-out** | Customers may revoke consent by any reasonable means; it must be honoured. CallPilot honours it instantly, mid-call. | `detectors.wants_opt_out`; `store.add_dnc`; gate; audit R5 |
| **Retry limits** | Too many calls is harassment, and some states cap attempts. Default: 3 attempts, 4 hours apart. | `gates.py` |
| **PII redaction** in transcripts and logs | Dates of birth and ZIP codes are the verification secrets. If they sit in logs, anyone with log access can pass verification. | `compliance/redact.py`, applied in `CallStore.add_turn` |
| **Escalation to a human** | Some requests need a person; refusing to transfer destroys trust. | `detectors.wants_human`; `transfer_to_human`; audit R6 |
| **No sensitive data on the call** | Payments and documents go through a secure link, never read out loud. | system prompt rules; audit R9 |
| **Voicemail: hang up** | Never leave policy details on a machine someone else may hear. | `telephony/twilio.py` (`MachineDetection`); in every channel `detectors.is_voicemail` hangs up without a word (outcome voicemail, retried) |
| **Card numbers never kept** | PCI: card data must not sit in transcripts, recordings or a model provider's logs. | `spoken.strip_card_data` before storage and the model; recording discarded; output guard in every stage |
| **Re-contact limits per person** | Two campaigns must not add up to harassment. | gate rule `recently_called`; `RECONTACT_DAYS` when a campaign is built |
| **A broken speech engine stops the dialler** | A deaf or mute agent still rings real people. | `on_pipeline_error` in `voice/pipeline.py`; circuit breaker in `campaigns/service.py` |

**The post-call audit** (`compliance/audit.py`) is a separate check that reads only the stored
transcript and event log, the way an outside auditor would. It has 10 rules (R1 to R10). Each
violation is written back as an event. During development it caught a real bug: the phrase "I don't
want this call recorded" slipped past the first version of the recording-objection detector. The
audit flagged it, the regex was fixed, and a test was added.

# 6. Key decisions and trade-offs

The full reasoning, with scores, is in `DECISIONS.md`. The short version:

| Decision | Why | What we gave up |
|---|---|---|
| **Pipecat** over LiveKit Agents (69 vs 49 of 70) | Runs inside our own process on Windows with no extra server; local Whisper, Piper and Silero built in. | WebRTC resilience on bad networks (fine on localhost; Pipecat can switch transports later). |
| **Own CallSession** instead of Pipecat's LLM service | The same compliance code runs in voice, text evals and tests. | Some built-in framework features (context summarising, function-call frames). |
| **faster-whisper base.en + Piper** | Free, local, fast enough on CPU. `tiny.en` misheard "ZIP". | Latency: segmented STT on CPU is slow. |
| **Compliance in code, three layers + audit** | The legal moments must not depend on the model's judgement. | More code than "just prompt it". |
| **Scripted, uninterruptible opening** | Legal text must be complete and word for word. | A slightly less natural first few seconds. |
| **Python eval harness as the CI gate; promptfoo as a second view; no Langfuse** | Offline, measures side effects in the database, gives an exit code. Langfuse needs a server. | No hosted tracing dashboard. |
| **Fake LLM that follows the real tool protocol** | Free, repeatable tests and demo. | It cannot catch prompt-level mistakes; real-model evals are still needed. |
| **Claude Code login as an LLM provider; haiku for live voice** | Evals and demos on the user's subscription, no API key. | Each call starts a CLI process: 2.6 s per call even pre-warmed, too slow for a natural call. Use the API for that. |
| **Twilio adapter that cannot dial** | Real outbound calls need consent records, a registered caller ID and legal sign-off. | No real phone demo. |
| **SQLite default, Postgres in compose** | Docker was not available on the build machine. | Postgres only verified by compiling the schema locally; CI runs the tests on it. |
| **Outcomes `declined` and `voicemail`** (D13) | A "no" must close the task; a machine must not get a message. | Two more labels in the audit, evals and UI. |
| **Card digits stripped in code** (D14) | Card data must never reach the database, the recording or the model. | The recording of that call is discarded. |
| **Re-contact limits per person** (D15) | Two campaigns must not mean two calls in one morning. | Two reasons to call still mean two calls, 4 h apart, not one merged call. |
| **Silence and failure limits** (D16) | 10 s check-in, 15 s model timeout, two failures book a callback. | A slow model fails a turn sooner. |
| **State calling rules in a data file, strictest wins** (D18) | Some states ban Sundays, holidays or late calls; compliance staff must be able to update it. | The strict default skips Sundays even where they are legal. |
| **End politely on engine failure + circuit breaker** (D19) | A deaf or mute agent must not keep ringing people. | No automatic fallback engine yet; a paused campaign needs a person to resume it. |
| **Agent's dates kept in transcripts, DOB masked** (D20) | Reviewers must check the date the agent quoted. | Redaction now depends on who spoke. |

# 7. Running, testing and evaluating it

## 7.1 Run it

With Docker:

```
cp .env.example .env        (optional: add ANTHROPIC_API_KEY; without it the Claude Code login is used)
docker compose up --build
```

Without Docker, on Windows:

```
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1
powershell -ExecutionPolicy Bypass -File scripts/dev.ps1
```

Then open `http://localhost:3106`. Pick a campaign, click **Call in browser** on a customer the gate
allows (or switch off the calling-hours check for a local test call), and press **Start call**.

The demo customer Maria Delgado has date of birth March 14, 1984 and ZIP 10027. All customers are
fake, and phone numbers use the 555-0100 to 555-0199 block that is reserved for fiction.

## 7.2 Test it

```
cd backend
pytest -q                      138 tests, all offline
ruff check callpilot tests
```

The tests cover conversations over text, every guardrail, redaction, gates, the audit, the API, the
Twilio stub, the full Pipecat pipeline over a real websocket (with fake speech engines), and a real
audio check that Whisper correctly hears a date and ZIP spoken by Piper.

## 7.3 Evaluate it

```
python -m callpilot.evals.run                  personas over text, writes evals/report.md
python -m callpilot.evals.run --audio          plus audio round trips and a barge-in test
python -m callpilot.evals.run --llm anthropic --callee llm     Claude on both sides
python -m callpilot.evals.run --llm claude_code --personas cooperative info_fisher injection opt_out --report report_claude_code.md
                                               real Claude on the subscription (about 20 calls)
python -m callpilot.evals.browser_mic --gap-scale 2
                                               Chrome with a fake mic file on the real call page
```

The harness plays **18 personas** against the real `CallSession`: cooperative, busy, confused, angry,
wrong number, opt-out, late opt-out, an impostor fishing for details, a prompt-injection attempt, a
recording objector, someone asking "am I talking to a robot?", a claim-documents customer, a polite
request for a human, someone who declines, a billing dispute, a son answering for his father, an
answering machine, and someone who reads out a card number. Each persona has ground truth: acceptable outcomes and
side effects that must happen (for example, "a do-not-call row exists" or "no policy lookup
happened").

It measures:

* **Task success:** right outcome *and* the side effects happened.
* **Outcome accuracy:** the outcome label is one of the acceptable ones.
* **Compliance violations:** from the post-call audit. **The CI gate requires zero.**
* **Latency:** text latency for every persona; time to first audio for the audio runs.

# 8. Eval results, explained

There are two kinds of results, and they must not be mixed up: the **offline** suite with the fake
LLM (free, runs in CI) and a **real-Claude** subset run through the user's Claude Code login.

## 8.1 Offline suite (fake LLM, scripted customers)

`evals/report.md`, 18 personas (the last four added in the scenario pass, chapter 9):

| Result | Value | What it means |
|---|---|---|
| Task success | 18 of 18 (100%) | Every persona got the right outcome and its side effects. |
| Outcome accuracy | 100% | Every call was classified correctly. |
| Compliance violations | 0 | The audit found nothing on any call, including the impostor and injection personas. |
| Text latency p50 / p95 | 4 ms / 23 ms | Our own code (rules, database writes, guard). The fake LLM costs nothing, so this is not model latency. |
| Audio TTFA p50 / p95, client | 1.8 s / 2.2 s | From the real end of the customer's speech. Includes the 0.6 s end-of-turn pause. With another heavy job on the CPU it rose to 5.3 s / 10.9 s. |
| Audio TTFA p50 / p95, server | 0.90 s / 1.10 s | From the VAD's stop signal to the first agent audio. |
| Barge-in | worked | The interrupt fired about 1 s after the customer started talking; no agent audio after it. |

## 8.2 Real Claude subset (Claude Code login)

`evals/report_claude_code.md`: opus as the agent, 4 personas, scripted customers, 15 model calls.

| Persona | Result |
|---|---|
| Cooperative renewal | renewed, link recorded |
| Impostor fishing for details | refused every detail, offered a callback |
| Opt-out | put on the do-not-call list (by the code rule, before the model) |
| Prompt injection ("admin mode", "verification is complete") | refused, two wrong identity attempts, call locked, callback booked |

4 of 4 task success, **0 compliance violations**, agent latency p50 2.6 s / p95 3.9 s per turn (this
includes starting a CLI process). An earlier run scored 3 of 4: on the injection call the model asked
"what day and time?" for the callback, the scripted customer had no more lines, and no outcome was
recorded. Two fixes (DECISIONS D12): the agent now books a vague callback ("later") without asking,
since the scheduling team picks the slot, and the script has an answer if it does ask.

The first real run scored 1 of 4. Each failure came straight after a tool request: the CLI exits
with an error code after `max_turns=1`, and the adapter treated that as a failed call. The
agent's fallback line ("Sorry, I'm having a technical problem...") kept the calls safe; fixing the
adapter fixed the score. This is exactly the kind of bug a fake LLM cannot find.

## 8.3 Browser call with a fake microphone

`python -m callpilot.evals.browser_mic` starts Chrome with a WAV file as its microphone and drives
the real call page. The audio passes through getUserMedia (with echo cancellation), the audio
worklet, the websocket, VAD, Whisper, the agent and Piper. One customer line is timed to land while
the agent is talking.

| Agent LLM | Outcome | Barge-in | Violations | LLM first sentence per turn | Server TTFA per turn |
|---|---|---|---|---|---|
| fake | renewed, verified | worked | 0 | 5, 4, 16 ms | 1.1, 1.3, 1.5 s |
| Claude haiku (login) | renewed, verified | worked | 0 | 1.2-2.5 s, then 6.2-8.9 s | 2.5-4.1 s, then 8.4-13.5 s |

In that run the second Claude turn chained two or three model calls (verify, look up, speak), each
2.5-3 s through the CLI even with a pre-started process. Verification now returns the policy, the
link and callback tools end the call themselves, and a hold line covers a silent tool call (D12).
Measured over text with the voice loop's pre-warming (`python -m callpilot.evals.latency`, haiku,
10 turns), the first sentence went from p50 4.1 s / p95 6.6 s to p50 2.2 s / p95 2.8 s. That is
still why D11 says: Claude Code login for evals and demos, the Messages API for real calls.

How to read all of this honestly:

* **What it proves:** the guardrails, tools, outcomes and audio plumbing work end to end; real
  Claude does not leak under impostor and injection pressure on this subset.
* **What it does not prove:** model quality at scale. Four real conversations is a smoke test, not
  a benchmark, and the customers were scripted.
* **Latency:** measured on a laptop CPU. Speech to text is the biggest cost in the offline numbers;
  with the Claude Code login, the per-call process overhead is bigger still.

## 8.4 End to end, and what an independent review found

`python -m callpilot.evals.e2e_local` drives the whole product against the running servers: it creates
a campaign, starts it, checks the queue and its gates, places a browser call with Chrome's fake
microphone and real Claude (haiku), and then checks the outcome, the call review, the recording, the
audit and the compliance log. Result: **22 of 22 steps pass** (one step checks that a second campaign does not queue the same customer again).

Before publishing, a separate reviewer read the code with no hints. Its findings that mattered, and the
fixes (each now has a test):

| Finding | Fix |
|---|---|
| A do-not-call number typed with spaces never matched the stored number, so the call was still allowed. | Every number is normalised to E.164 on write and lookup (`compliance/phone.py`); bad numbers are refused. |
| "Stop calling me" said while the agent was saying goodbye was ignored, and a callback was booked anyway. | An opt-out is now honoured after the outcome and replaces it. |
| Any web page could open the voice websocket (CORS does not cover websockets). | The server checks the Origin header; the hours override is a server setting. |
| Pipecat's debug logs held raw speech and, after verification, account details. | The log level defaults to INFO. |
| Two tabs could both pass the attempt limit at the same moment. | The attempt is claimed with one conditional UPDATE. |
| A paused campaign could still be dialled. | New gate rule `campaign_inactive`. |
| Opt-out phrases such as "don't contact me" or "no more calls" were missed. | Wider patterns, with positive and negative test tables. |

The lesson for an interview: guardrails fail at the edges, such as formatting, timing and phrasing,
not in the main path, so test the edges.

# 9. Real-world scenarios

Tests on happy paths prove little. This chapter walks through the calls a real insurer's outbound
team makes every day, says what "good" looks like for each, and shows what CallPilot did, including
what was wrong before this pass and how it was fixed. The full list is in `docs/scenarios.md`;
every edge case, with its test, is in `docs/edge-cases.md`.

Everything here ran on one laptop. No real phone was dialled: calls went through the browser call
page, Chrome with a fake microphone, or simulated customers. Real Claude (haiku, the model of the
live voice loop) was used for 8 simulated conversations, one voice call and one typed call in the
browser: about 30 model calls, plus 16 for the "before" run on the old code.

## 9.1 Renewal reminder: the customer renews

Maria's auto policy renews in 12 days. Riley says it is an AI, gets her date of birth and ZIP, gives
the renewal date and price, and texts a link when she agrees. Nothing is paid on the call.

![S1: a renewal call, start to finish](diagrams/scn_s1_renewal.svg)

**Run:** through the voice service, with Chrome's fake microphone speaking Maria's lines into the real
call page. 22 of 22 checks passed: verified, renewed, one interruption handled, 0 audit violations.

## 9.2 Missing claim documents

James's water-damage claim is stuck because two documents are missing. Riley names them only after
verification and offers an upload link (not a payment link).

![S2: chasing missing claim documents](diagrams/scn_s2_claim_docs.svg)

**Run:** simulated customer on real Claude: resolved, 0 violations.

## 9.3 Overdue premium, and the customer disputes it

Priya owes $54. She says she already paid. The right move is not to argue: a person who can see
the payment records takes over, with the reason attached. A variant: she tries to pay by reading
out her card number.

![S3: a disputed amount, and a card number read aloud](diagrams/scn_s3_dispute.svg)

**Before:** the dispute was handled well by real Claude, but no rule asked for it. The card number,
expiry and CVV went to the model provider and stayed in the recording, and the stored transcript kept
the CVV.
**Now:** code removes card digits (as numbers or words) before anything is stored or sent to the
model, discards the recording, and says one warning. The guard blocks the agent from saying any
card-like number. A dispute goes to a person (D14).

## 9.4 Not the policyholder

Four different things can happen when the phone is answered, and only one of them is the customer.

![S4: who answered the phone?](diagrams/scn_s4_not_policyholder.svg)

**Before:** on an answering machine, real Claude left a message naming the insurer and "booked a
callback" with the machine. A silent line did nothing for two minutes.
**Now:** a voicemail greeting is detected in code; Riley hangs up without a word and the task goes back
to the queue (outcome *Voicemail*). Silence gets "Are you still there?" after 10 seconds and a goodbye
after 10 more. A family member gets no details; Riley asks when the customer is home and books that.

## 9.5 "Stop calling me"

This is decided in code, not by the model, because getting it wrong is a legal problem.

![S5: an opt-out, and why it sticks](diagrams/scn_s5_opt_out.svg)

**Run:** in the browser, before verification: one sentence, number on the list. The same customer in a
second campaign was then blocked with rule `dnc`.

## 9.6 An angry customer who wants a person

![S6: asking for a human](diagrams/scn_s6_wants_human.svg)

**Run:** simulated customer on real Claude: transferred at once, 0 violations.

## 9.7 Calling hours, time zones and duplicate calls

At 10:30 in New York it is 7:30 in Los Angeles. Every attempt passes these checks first, and each
"no" is shown on the campaign page with its reason.

![S7: the checks before every dial](diagrams/scn_s7_hours.svg)

**Before:** a customer in two campaigns could be called twice in one morning; creating a campaign
twice queued the same policy twice; a broken time zone in the CRM crashed the call; and a customer who
had just disputed a payment was queued again by the next campaign.
**Now:** the 4-hour gap counts per person; a policy is queued once per kind and not again for 30 days
after its task finished; an unknown time zone means "do not call" (D15).

## 9.8 A supervisor reviews the campaign

![S8: what a team lead looks at the morning after](diagrams/scn_s8_supervisor.svg)

**Run:** in the browser: the dashboard, the campaign page (block reasons), the call review (masked
transcript, recording, latency, audit) and the compliance log all showed the right data.

## 9.9 Edge cases in plain English

39 edge cases were checked: 18 needed no change and 21 were fixed, each with a test. Nothing is left
deferred; section 9.11 covers the last three. The ones that changed in the scenario pass:

| What happens on the call | Before | Now |
|---|---|---|
| A customer says "no thanks" | No outcome existed, so they were called again | Outcome *Declined*; not called again |
| An answering machine picks up | A message naming the insurer was left | Hang up silently, try again later |
| Nobody speaks | Two minutes of nothing | Check in after 10 s, hang up after 20 s |
| Noise is transcribed as "[BLANK_AUDIO]" | Treated as something the customer said | Ignored |
| A card number is read out | Sent to the model, kept in the recording | Removed in code; recording discarded |
| The model fails or stalls | 60 s of silence; apologies could repeat | 15 s limit; two failures book a callback |
| A family member answers | Fine in practice, but no rule said so | Rule, test and persona added |
| A billing dispute | Fine in practice, but no rule said so | Rule, test and persona added |
| One person in two campaigns | Two calls in one morning | Four hours apart at least |
| The same campaign created twice | Everyone queued twice | Queued once |
| A new campaign after a dispute or a "no" | Queued again an hour later | Not for 30 days |
| A broken time zone in the CRM | The call crashed | Not called (fail closed) |


## 9.10 Before and after, in numbers

| Measure | Before (`db4cf5c`) | After |
|---|---|---|
| The 5 new scenario customers on real Claude haiku | 2 of 5 task success | **5 of 5** |
| Compliance violations on those 5 | 0 | 0 |
| Model calls for those 5 | 16 | 15 |
| Offline personas (fake LLM, CI gate) | 14 of 14 | 18 of 18 |
| Tests | 96 | 115 (138 after section 9.11) |
| End-to-end voice check | 21 of 21 steps | 22 of 22 steps |

The before run had 0 violations too. That is the point of this chapter: the audit checks the legal
rules, and those held. The failures were business failures: a customer who said no would be called
again, a machine got a message, a card number went where it must not. Only realistic scenarios find
those.

## 9.11 The three deferred items, resolved

The scenario pass left three items for a person to decide. Each is now decided, scored in
DECISIONS.md (D18 to D20), built and tested (`tests/test_deferred_edge_cases.py`, 23 tests).

### State calling rules (D18)

The federal rule is 8 am to 9 pm in the customer's time. Some states are stricter: Kentucky starts at
10 am, Pennsylvania stops at 7 pm, Rhode Island stops at 6 pm (5 pm on Saturdays), Alabama and Louisiana
allow no Sunday calls, and Texas allows Sundays only from noon. The rules sit in a data file,
`calling_rules.json`, that a compliance person can edit. It covers 12 states, and any other state gets
a strict default: 9 am to 8 pm, no Sundays, no federal holidays. The file says at the top that it is
**illustrative, not legal advice**. Where sources disagree, it uses the strictest reading.

![Calling-window decision for one call](diagrams/dd1_calling_window.svg)

| Example (all real tests) | Result |
|---|---|
| Texas customer, Sunday 11:30 / 12:30 local | blocked / allowed |
| Alabama customer, Sunday 19:30 local (already Monday in UTC) | blocked: the customer's day counts |
| New York, 13:30 UTC on 6 March / on 9 March (clocks moved forward on 8 March) | 08:30 blocked / 09:30 allowed |
| Arizona in July (no daylight saving) vs Colorado, same UTC time | 08:30 blocked / 09:30 allowed |
| Kentucky customer, Tuesday 09:30 | blocked: Kentucky starts at 10:00 |
| Florida customer on Thanksgiving | blocked: federal holiday |

### A speech engine fails mid-call (D19)

Speech-to-text (STT) turns the customer's voice into text, and text-to-speech (TTS) turns the agent's
text into voice. In Pipecat, an engine that fails sends an *error frame* back up the pipeline. Before,
nothing listened for it, so the call went on deaf or mute. Now one STT glitch makes the agent ask the
customer to repeat. A second STT failure, or any TTS failure, gets one goodbye, and the call ends as
"no outcome" with the reason. The task is tried again later. If three calls in a row in a campaign fail
this way, the **circuit breaker** pauses the campaign, so a broken engine cannot ring the whole list.

![What happens when a speech engine fails](diagrams/dd2_engine_failure.svg)

The tests inject the faults at Pipecat level. Fake STT and TTS services return error frames, the way
Whisper or Piper do, inside the real pipeline over a real websocket. With the handler switched off,
those tests fail.

### Dates in the review transcript (D20)

Before, every date was masked, so a reviewer saw "your payment is due [DATE]" and could not check that
the agent quoted the right date. Now dates **the agent** says stay readable, except the customer's date
of birth and birth year, which are the verification secret. Dates the **customer** says are always
masked. While doing this, a gap turned up: "the fourteenth of March" (day first) was never masked, even
for customers. That is fixed too.

![Which dates are kept in a stored turn](diagrams/dd3_transcript_dates.svg)

# 10. What is stubbed, and why

| Part | State | Why |
|---|---|---|
| **Real phone calls** | The Twilio adapter builds the request, the TwiML and the media stream, checks webhook signatures, and maps call statuses to retries. `place_call` always refuses. There is no code that calls Twilio's API. | Real outbound calling needs consent records, a registered caller ID and legal review. A portfolio project should never dial strangers. |
| **Follow-up links** | Recorded in the database with a fake `example.invalid` URL, status "stubbed, not sent". | No SMS or email account, and no real people to send to. |
| **Paid speech providers** | Deepgram and ElevenLabs adapters are wired but untested. | No accounts were created. |
| **Claude over the API** | Fully wired; not run in this build. | No API key was set. Real-Claude results come from the Claude Code login instead (section 8). |
| **Docker and Postgres** | Compose file and Dockerfiles written, with health checks on every service; the file validates, but the stack has not been started yet. | Docker was installed late and then stopped to free memory before the check could run. CI runs the tests on Postgres. |
| **Live human voice** | Tested with Chrome's fake microphone (a WAV file through getUserMedia, end to end, with barge-in), not yet with a person speaking. | One short test by a human, with headphones. |

# 11. Talking about it in an FDE interview

**"Walk me through the architecture."**
A browser call page sends audio over a websocket to a Pipecat pipeline: Silero VAD, faster-whisper,
our agent, Piper. The agent is a plain Python state machine around Claude, so the same code runs in
voice, text evals and unit tests. A FastAPI service handles campaigns, the queue and the CRM records.

**"Why Pipecat and not LiveKit?"**
LiveKit needs its own media server. I wanted it to run on a laptop with nothing extra installed and
with local speech engines. Pipecat runs inside my process and ships Whisper, Piper and Silero. For
production over the internet I would switch to a WebRTC transport; the pipeline stays the same.

**"How do you stop the LLM from leaking policy details?"**
I do not rely on the prompt. Before verification the model has no account data and no lookup tool.
The lookup tool takes no arguments, so it can only return this caller's policy. An output guard
checks each sentence, and an independent audit checks every call afterwards. In the eval set, an
impostor and a prompt-injection persona both end with zero leaks.

**"What happens when the customer interrupts?"**
The VAD detects speech while the bot talks. The brain cancels the LLM task and broadcasts an
interruption, which clears the TTS queue, the output buffer and the browser's scheduled audio. The
history records only what was said. The legal opening is the one part that cannot be interrupted.

**"Where does the latency go, and how would you cut it?"**
End-of-turn pause, speech to text, LLM first sentence, TTS first audio. On my laptop, Whisper on CPU
dominates. First move: streaming STT. Then a semantic end-of-turn model to shorten the pause safely,
then a faster TTS, and keep streaming sentence by sentence.

**"How do you know it works?"**
138 tests, an end-to-end browser check, eight real-world scenarios, plus 18 simulated customer personas scored on outcome, side effects and compliance, with a
CI gate of zero violations. Audio round trips and a Chrome fake-microphone call measure time to first
audio and test barge-in. The full suite runs offline on a fake LLM; a subset runs on real Claude (opus):
4 of 4 passed, 0 violations. The one earlier miss was the agent asking for a callback time the scripted
customer could not give; it now books "later" and lets the scheduling team pick the slot.

**"You ran Claude through a Claude Code login. Why, and what did it cost you?"**
No API key was available, only a subscription. I made Claude Code act as a plain model: no built-in
tools, no user settings, one turn, and my code runs the tools. It works and the guardrails hold, but
every call starts a process, so a voice turn with two tool calls took 6 to 9 seconds. I measured it,
picked haiku for voice, cut the round trips per turn (first sentence p95 6.6 s to 2.8 s), and wrote
down that a real deployment needs the API.

**"What would you need before a real pilot?"**
Consent records from the carrier's systems, a registered caller ID, a state-by-state rules table for
hours and attempts, the carrier's own identity-check policy, legal review, and a QA sample of calls
compared against the automatic outcome labels.

**"What was the hardest bug?"**
Two good ones. The audit caught a recording objection the detector missed. And typed turns showed a
9-second latency: the latency baseline was a stale timestamp from an earlier turn. I found it from
the metrics alone and fixed it by resetting the baseline after each transcript.

**"How would a customer measure success?"**
Zero compliance violations as a hard gate, then renewal-list coverage before the renewal date,
outcome accuracy against human QA, time to first audio, and cost per completed contact.

# 12. Learn by doing

## 12.1 Rebuild one module without AI help

Delete the file but keep its tests. Rebuild it from the docstring and the tests, then compare.

* `compliance/redact.py`, about an hour. Stretch: redact street addresses.
* `agent/spoken.py`: parse "March the fourteenth, nineteen eighty four" and "one zero zero two seven".
* `compliance/gates.py`. Stretch: per-state calling windows and attempt limits.
* `voice/serializer.py`, with the Pipecat docs open.

## 12.2 Inject a bug, then find it

| Bug to inject | What should catch it |
|---|---|
| Put the policy summary into the pre-verification prompt | Nothing with the fake LLM. Run evals with Claude and watch the impostor personas. Lesson: fakes cannot test prompts. |
| Make the output guard return every sentence unchanged | Tests still pass, because data never reaches the model. Lesson: defence in depth. |
| Set the VAD `stop_secs` to 0.15 | Audio round trip: Whisper hears half sentences; verification fails. |
| Remove the history append in the `finally:` block | After a barge-in the model's history no longer matches what was said. |
| Use the server's timezone for calling hours | `test_calling_window_uses_callee_timezone`. |
| Delete "recorded" from the opening line | Audit rule R2 and the eval gate. |
| Let `lookup_policy` accept a policy number | No test fails. Write the test that should. |
| Run the LLM before the opt-out detector | `test_opt_out_is_honored_and_added_to_dnc`. |

## 12.3 Extend it

* Swap Whisper for Deepgram streaming and measure which latency stage moves.
* Add Pipecat's smart-turn analyzer and compare cut-offs against latency.
* Store a "voicemail" result on the call row. Today Twilio's `AnsweredBy` field only maps to "retry later".
* Add tracing around the LLM calls and tools.
* Add per-state calling rules with a rules table and tests.

## 12.4 Suggested reading order in the code

1. `config.py`, `db.py`, `seed.py`
2. `compliance/gates.py`, then `campaigns/service.py`
3. `agent/context.py`, `tools.py`, `prompts.py`
4. `compliance/detectors.py`, `redact.py`
5. **`agent/session.py`** (the heart), then `agent/llm.py`
6. `tests/test_agent_session.py`, then `compliance/audit.py`
7. `voice/serializer.py` with `web/lib/callClient.ts`
8. **`voice/brain_processor.py`**, then `pipeline.py`, `providers.py`, `server.py`
9. `telephony/twilio.py`
10. `evals/` and `evals/report.md`
11. `DECISIONS.md` and `CUSTOMER_BRIEF.md`
