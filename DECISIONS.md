# Decisions

Each decision lists the options, how they scored, what was picked and why. Scores are 1 (poor) to 5 (good).
Where a decision would normally go to a product owner, it is made here and flagged so it can be revisited.

---

## D1. Voice framework: Pipecat (over LiveKit Agents)

Requirement: build on an established open-source framework, not a hand-rolled audio pipeline.
Hard constraints on this machine: Windows, no Docker, no GPU, no paid accounts.

| Criterion (weight) | Pipecat 1.19 | LiveKit Agents | Hand-rolled (FastAPI + websockets) |
|---|---|---|---|
| Runs with no extra server on Windows (3) | 5: pipeline runs inside our FastAPI process; a websocket transport is built in | 2: needs a LiveKit server (SFU) running too: one more binary, or Docker, or LiveKit Cloud (an account) | 5 |
| Local/free STT + TTS + VAD out of the box (3) | 5: faster-whisper, Piper, Kokoro and Silero services ship in the package | 3: Silero yes; local Whisper/Piper through plugins or your own code | 1: write everything yourself |
| Barge-in / interruption handling (3) | 5: `InterruptionFrame` flushes TTS, output transport and client in one broadcast | 5: very good turn detection | 2: easy to get wrong (stale audio keeps playing) |
| Telephony path (2) | 5: Twilio, Telnyx, Plivo, Vonage... serializers plug into the same pipeline | 4: SIP through the LiveKit server | 2 |
| Readability for a learner (2) | 4: frames + processors map directly to the diagram | 3: rooms/participants/tracks add WebRTC concepts | 4 small, but grows fast |
| Paid adapters behind env vars (1) | 5: Deepgram, ElevenLabs, Cartesia and many more | 5 | 1 |
| **Weighted total** | **69 / 70** | 49 / 70 | 34 / 70 |

**Picked: Pipecat.** The deciding point is the first row: LiveKit's architecture is excellent for
production WebRTC at scale, but the "runs on a laptop with nothing installed" requirement makes the
extra server a real cost. With Pipecat the browser talks to our own server over one websocket,
which is also the easiest path to follow when reading the code.

Trade-off accepted: a websocket carrying raw PCM is not as resilient as WebRTC on bad networks
(no jitter buffer, no packet-loss concealment). That is fine on localhost. For production over the
internet, switch the browser path to Pipecat's `SmallWebRTCTransport` or Daily/LiveKit transports;
the pipeline in `voice/pipeline.py` does not change, only the transport.

## D2. The agent's brain lives outside Pipecat's LLM service

Pipecat has an `AnthropicLLMService` with context aggregators. We use our own `CallSession`
(plain Python) inside one custom processor (`AgentBrainProcessor`) instead.

| | Our CallSession in one processor | Pipecat LLM service + aggregators |
|---|---|---|
| Same code runs in voice, text evals and unit tests | Yes | No: evals would need a pipeline per test |
| Hard rules before the LLM, guard after it, state-gated tools | Natural (ordinary code) | Possible with custom processors, more scattered |
| Uses framework features (function-call frames, context summarisation) | Fewer | All |

**Picked: own CallSession.** Compliance logic is the product here; it must be testable without
audio and identical everywhere it runs. Pipecat still does all the real-time audio work.

## D3. Speech defaults: faster-whisper base.en + Piper; Kokoro, Deepgram, ElevenLabs switchable

* STT: `faster-whisper` `base.en` int8 on CPU with greedy decoding (`beam_size=1`). `tiny.en` was
  faster but misheard "ZIP" as "MyCIP" in our test; `small.en` was not tried (bigger, so slower on
  CPU; worth testing on a quieter machine). Greedy
  decoding was about 2x faster than beam search with the same text on our verification phrases.
  A domain prompt (`WHISPER_PROMPT`) biases toward digits, months and "ZIP".
* TTS: Piper `en_US-lessac-medium` (63 MB, fast on CPU). Kokoro is generally rated as more natural
  but its model is about 5x larger (~310 MB plus voices); it is one env var away
  (`TTS_PROVIDER=kokoro`, downloads on first use) and was not benchmarked here.
* VAD: Silero, `stop_secs=0.6`. Shorter feels snappier but cut callers off mid-ZIP-code.
* Paid: `STT_PROVIDER=deepgram`, `TTS_PROVIDER=elevenlabs`. Not tested here (no accounts).

## D4. Compliance is enforced in code, three layers deep

1. **Hard rules before the LLM** (regex detectors): opt-out, human request, recording objection.
   These are the moments with legal or trust cost; the result cannot depend on the model's mood.
2. **Information gating by construction:** before verification, the system prompt has *no* account
   data and the model is not offered `lookup_policy`. It cannot leak what it was never given.
   `lookup_policy` takes no arguments, so it can only return this caller's policy.
3. **Output guard** checks every sentence before verification for amounts, policy/claim numbers and
   the record's own values; a hit is replaced with a safe line and logged.

Plus an **independent post-call audit** (10 rules) that reads only the stored transcript and events.
It caught a real bug during development: "I don't want this call recorded" slipped past the first
recording-objection regex. The audit flagged R7 in the evals, the regex was fixed, and a test was added.

Other choices in this area:
* The **opening is scripted and cannot be interrupted**: a disclosure the caller talked over is not a
  disclosure. Everything after it supports barge-in.
* **Calling window 9:00-20:00 callee local time** (TCPA allows 8:00-21:00; some states are stricter,
  so the default leaves margin). Timezone comes from the customer record, not the server.
* **Retry limit 3 attempts, at least 4 h apart.** Wrong-number and opt-out end the task permanently.
* **Two verification attempts** (DOB + ZIP), then the call can only offer a callback or a human.
* **PII redaction happens before writing** a turn, in one place (`CallStore.add_turn`).
* **Voicemail: hang up** (Twilio `MachineDetection`), never leave policy details on a machine.
* The browser demo can switch the calling-hours gate off ("enforce_hours=false") because a
  local test call reaches no one; the skip is written into the compliance log. DNC and retry
  limits can never be switched off.

## D5. Evals: own Python harness as the CI gate, promptfoo as a second view

| | Python harness (`callpilot.evals.run`) | promptfoo | Langfuse |
|---|---|---|---|
| Offline, no server | Yes | Yes (node) | Needs a server or cloud account |
| Measures side effects (DNC row written, link recorded, no lookup) | Yes, reads the DB | Through our provider | Tracing, not scoring |
| CI gate | Exit code | Exit code | No |

**Picked: the Python harness gates CI; `evals/promptfooconfig.yaml` wraps the same harness** so the
results can be browsed in promptfoo's UI (verified: 14/14 passed). Langfuse was skipped: it needs a
hosted service or a self-hosted server, and adds nothing the harness does not already measure.

Gate: on the gating persona set, compliance violations = 0, task success >= 90%, outcome accuracy >= 90%.

## D6. Offline fake LLM is a real dialogue policy, not canned replies

`FakeLLM` follows the same tool protocol as Claude (verify, lookup, link, outcome) using regexes.
This keeps tests, CI and the demo deterministic and free. It is *not* evidence of Claude's
behaviour: eval reports say which LLM produced them. With `ANTHROPIC_API_KEY` set, the same suite
runs on Claude with Claude also playing the customers (`--callee llm`).

## D7. Telephony: Twilio adapter is a stub that cannot dial (product decision)

`telephony/twilio.py` builds the exact REST payload, TwiML and Media Streams handling, validates
webhook signatures and maps call statuses to retry decisions, all unit-tested. `place_call` raises
`RealCallsDisabled` and there is no HTTP client code for the Calls API at all. Real outbound calling
needs prior express written consent records, a registered caller ID (STIR/SHAKEN), state-law review
and legal sign-off; none of that belongs in a portfolio project.

## D8. Storage: SQLite by default, Postgres in compose; sync SQLAlchemy

Docker is not installed on the build machine, so the no-Docker path uses SQLite in WAL mode (the API
and voice server share the file). Compose uses Postgres 16 on port 5506. CI runs the test suite on
both. Sync SQLAlchemy keeps the code simple; writes are a few per turn, and the voice server moves
blocking work off the event loop where it matters.

## D9. Book of business is generated, not real

There is no public dataset of individual insurance customers (and there should not be). The 60
customers are generated from a fixed seed; phone numbers use 555-0100..0199, the block reserved
for fiction. Premium ranges are loosely shaped like publicly reported US averages, but no figure
is a real quote.

## D10. Web UI talks to two backends directly

The dashboard calls the API (8106) for data and opens a websocket to the voice server (8206) for
live calls. No Next.js API routes in between: fewer moving parts, and the browser-side audio code
(`web/lib/callClient.ts`) reads straight against `voice/serializer.py`.

## D11. LLM through the user's Claude Code login (Agent SDK), haiku for the live voice loop

The user wanted runs billed to their Claude subscription, not an API key. `agent/claude_code.py`
adds a `claude_code` provider (`LLM_PROVIDER=claude_code`; `auto` picks it when there is no API key
and `claude` is installed). Design:

* **Agent SDK first, CLI fallback.** `claude-agent-sdk` streams partial messages and supports
  in-process MCP tools. Without the SDK, `claude -p --output-format stream-json` is used and tools go
  through a `<tool_call>{json}</tool_call>` text protocol that is parsed and filtered in our code.
* **Claude Code's own agent loop is switched off.** `tools=[]` disables every built-in tool (Bash,
  file edits, web), `setting_sources=[]` and `--strict-mcp-config` stop the user's settings, hooks,
  plugins, CLAUDE.md and other MCP servers from loading, and `max_turns=1` means the model can only
  *ask* for one of our tools. The tool handler is deferred: CallSession runs the tool, so the state
  gates, output guard and audit (D4) apply exactly as with the API. A test checks that a gated tool
  the model asks for is still refused.
* **Clean subprocess environment.** `CLAUDECODE`, `ANTHROPIC_API_KEY` and `CLAUDE_CODE_ENTRYPOINT`
  are removed (so the login, not a key, pays); `CLAUDE_CODE_OAUTH_TOKEN` passes through.
* **Stateless prompts.** Each turn renders the whole transcript and tool results into one prompt;
  no Claude Code session is kept (`--no-session-persistence`).
* **Pre-warming for voice.** Every call starts a CLI process. The voice loop keeps one spare SDK
  client connected in the background (keyed by the tool set), so the next turn skips most of the
  start-up. The fixed system prompt is generic; the stage instructions go in the message.

* **One spare per tool set.** Verification changes the tool set mid-call, so the voice loop
  warms one client for the pre-verification tools and one for the post-verification tools.
* **The CLI's exit code after a tool request is expected.** With `max_turns=1` a tool request ends
  in `error_max_turns`, the CLI exits with code 1 and the SDK raises after the result. The first
  real run lost three of four calls to this; the adapter now ignores an exit error that comes after
  the result (unit-tested both ways).

**Measured (25 Dec 2026, this laptop, subscription login, other sessions sharing it):**

| Path | haiku | sonnet |
|---|---|---|
| Cold call (new process), one short reply | 9.4 s to first text | 15.9 s |
| Pre-warmed client, one short reply | 2.6 s | 3.6 s |

| Run | Result |
|---|---|
| Text evals, opus, 4 personas, scripted callee, 19 model calls | 3 of 4 task success, 0 violations, agent latency p50 3.1 s / p95 4.7 s |
| Browser fake-mic call, haiku, 2 runs | renewed, verified, barge-in worked, 0 violations; LLM first sentence 1.2 / 2.5 s on turn 1 and 6.2 / 8.9 s on turn 2; server TTFA 2.5-13.5 s |

Turn 2 is slow because it is a chain of two or three model calls (verify, look up, then speak), each
paying 2.5-3 s even when pre-warmed. That is the CLI's per-query overhead plus model time, and
pre-warming cannot remove it.

**Decision.** `VOICE_LLM_MODEL=haiku` for the live turn loop (about 1 s faster per call than sonnet,
and opus is slower still); `CLAUDE_CODE_MODEL=opus` for text evals, where speed does not matter.
Trade-off: haiku follows the long stage prompt less well than opus; the guardrails in code keep it
safe, not good. The Claude Code login is right for evals, demos and development on a subscription.
It is **not** fit for a natural live call: for that, use `LLM_PROVIDER=anthropic` with an API key,
where the first sentence typically arrives in well under 1 s and there is no process per turn.

## D12. Fewer model round trips per turn

Measured before this change (26 Dec 2026, `python -m callpilot.evals.latency`: haiku, pre-warmed as in
the voice loop, three cooperative personas, 10 turns): first sentence p50 4.1 s, p95 6.6 s, 18 model
calls. The slow turns were chains of silent tool calls, each a full model round trip of about 2-2.5 s:
verify, then look up the policy, then speak; and send the link, then mark the outcome.

Changes, all in `CallSession` so the gates and the audit are untouched:

* **verify_identity returns the policy.** Looking it up is always the next step after a pass, so the
  tool result carries it. The lookup tool still exists; the model no longer has to ask for it.
* **send_follow_up_link and schedule_callback record their outcome and end the call.** The link is
  only sent once the customer agreed (`renewed`); booking a callback is `callback_scheduled`.
  mark_outcome remains for the other outcomes. A link with no channel goes by SMS instead of the
  model asking "text or email?".
* **A hold line when the model calls a tool without speaking.** "Thanks, let me check that." is
  said straight away, so the caller hears something while the next model call runs.
* **Timestamps are strictly increasing** (`db.utcnow`). The audit orders turns and events by time;
  on the Windows clock a tool's event and the next turn could tie and read in the wrong order. The
  shorter turns exposed it as a false R4 violation in the offline suite.

After: first sentence p50 2.2 s, p95 2.8 s; full turn p50 2.5 s, p95 4.9 s; 13 model calls; all three
personas reached their outcome (before, one stalled on "text or email?").

The same prompt change fixed the prompt-injection persona on real Claude: after a failed
verification the model used to ask "what day and time?" for the callback, the scripted customer had
no more lines, and the run scored no outcome. The rule is now to book a vague callback ("later")
without asking; the scheduling team picks the slot in calling hours. The script also gained an
answer to "when?". Opus on the four hard personas: 4 of 4 (was 3 of 4), 0 violations, 15 model calls
(was 19), agent text latency p50 2.6 s / p95 3.9 s (was 3.1 s / 4.7 s, no pre-warming there).

Trade-off: the agent can no longer say anything of its own after sending a link or booking a
callback; the scripted closing line does. That is the line the audit and the customer expect anyway.

---

The decisions below came out of the real-world scenario pass ([docs/scenarios.md](docs/scenarios.md),
[docs/edge-cases.md](docs/edge-cases.md)). Most would normally go to an operations lead or a
compliance officer; they are flagged so they can be revisited.

## D13. Two more outcomes: `declined` and `voicemail` (product decision)

Problem: a verified customer who said "no thanks" had no valid outcome. Real haiku ended the call with
none, so the task went back into the queue and the customer would be called again. An answering
machine had no outcome either; the model talked to it.

| Criterion (weight) | Map them onto existing outcomes (callback / no_outcome) | Add `declined` and `voicemail` | Add a free-text outcome |
|---|---|---|---|
| Customer is not called again after saying no (3) | 1: `no_outcome` retries; a callback calls back | 5 | 3: depends on parsing |
| Supervisor can tell what happened (2) | 2 | 5 | 3 |
| Small, checkable set for the audit and evals (2) | 5 | 4 | 1 |
| Code and UI change (1) | 5 | 4: enum, tool schema, labels | 2 |
| **Weighted total** | **22** | **37** | **19** |

Picked: two new outcomes. `declined` closes the task (no more calls in this campaign, and none for
30 days, D15); a retention call by a licensed person is a business choice, not something the AI books.
`voicemail` re-queues the task and counts as an attempt (at most 3).

## D14. Card numbers read aloud: remove before anything else sees them (compliance decision)

Problem: a customer read their card number, expiry and CVV to pay. The text went to the model
provider and the audio stayed in the recording. Only the 16-digit run was masked in the stored
transcript; the CVV stayed.

| Criterion (weight) | Ask the model not to repeat it | Strip the digits in code before storage and the model; discard the recording | Pause/resume recording around payment (PCI "pause and resume") | Take the card by keypad (DTMF masking) |
|---|---|---|---|---|
| Card data never reaches the model or the database (3) | 1 | 5 | 3: only if the pause starts in time | 5 |
| Works with a customer who just starts reading digits (3) | 2 | 5 | 1: there is no "payment step" to pause for | 1 |
| Fits "payments only by secure link" (2) | 3 | 5 | 2: implies we take payments | 1: implies we take payments |
| Effort (1) | 5 | 4 | 2 | 1: needs telephony |
| **Weighted total** | **20** | **44** | **18** | **21** |

Picked: strip in code (digits and digit words, plus "CVV"/"expiry" and the number after them), discard
the whole call recording, say one scripted warning, and tell the model it was said. The guard also
blocks any card-like number the agent might say, in every stage. Trade-off: the recording of that call
is lost; a recording that might contain a card number cannot be kept.

## D15. Re-contact rules across campaigns (operations decision)

Problem: the 4-hour gap between attempts was per task. A customer in a renewal campaign and a
premium campaign could be called twice in one morning. Creating a campaign twice queued a policy
twice. And a customer who disputed a payment was queued again by the next premium campaign an hour
later (found in the S5 run).

Rules picked:
1. **Per person, not per task:** no call if the same customer was called for any task in the last
   `MIN_HOURS_BETWEEN_ATTEMPTS` (4 h). Gate rule `recently_called`.
2. **A policy is queued once per kind:** a new campaign skips policies with an open task of the same
   kind.
3. **Cool-off:** a new campaign also skips policies whose task of the same kind finished in the last
   `RECONTACT_DAYS` (30) days, whatever the outcome (renewed, declined, wants_human, wrong_person).

| Option for two reasons to call one person (weight) | Two calls, 4 h apart (picked) | Merge into one call covering both |
|---|---|---|
| Customer experience (2) | 3 | 5 |
| Each call has one goal, one outcome, one audit (3) | 5 | 2 |
| Effort (1) | 5 | 2 |
| **Weighted total** | **26** | **18** |

Merging is better for the customer but changes the "one call, one outcome" model the audit relies
on. Deferred until a team asks for it.

## D16. Silence and failures on a live call

* **Silence:** after the agent stops talking, 10 s of silence (`SILENCE_TIMEOUT_S`) gets "Are you still
  there?"; 10 s more ends the call with `no_outcome` (retried). People take a few seconds to find a
  date of birth; 10 s is long enough for that and short enough not to feel like a dead line.
* **Model failures:** the live-call timeout is 15 s (`VOICE_LLM_TIMEOUT_S`), not the 60 s the evals
  use. One failure gets an apology. Two in a row book a callback and end the call politely. Before,
  the apology could repeat until the customer hung up.
* **Non-speech transcripts** (`[BLANK_AUDIO]`, `(music)`) are dropped; they are not customer turns.

## D17. Deferred: decisions for a person to make

Three of the four items deferred here were resolved on 2026-12-27 (D18 to D20). One is still open.

| Item | Status |
|---|---|
| State calling rules stricter than 9 am to 8 pm, Sundays and public holidays | **Resolved in D18** |
| STT/TTS engine crash mid-call | **Resolved in D19** |
| Dates the agent says are masked in the review transcript | **Resolved in D20** |
| Detecting that the person is a minor | Open. Age cannot be judged reliably by voice. In place: anyone who is not the policyholder gets a callback and no details (D13 rules, prompt) |

## D18. Per-state calling rules: a data file, strictest rule wins (compliance decision)

Problem: the gate knew one window (9 am to 8 pm, callee time). Several states are stricter: shorter
hours (Kentucky from 10 am, Pennsylvania until 7 pm, Rhode Island 9 to 6), no Sundays (Alabama,
Louisiana, Rhode Island), Sunday afternoons only (Texas), no holidays.

Rule picked: for every call, the **strictest** of three layers in the customer's own time zone:
1. the federal floor, 8 am to 9 pm (TCPA),
2. the company window `CALLING_WINDOW_*` (9 am to 8 pm),
3. the state rule in `backend/callpilot/compliance/calling_rules.json`: hours, Saturday and Sunday
   windows (or none), and whether federal holidays (with their observed weekday) are off.

States not in the file get a **conservative default**: 9 am to 8 pm, no Sundays, no federal holidays.
The file covers 12 states (AL, CT, FL, KY, LA, MA, MD, OK, PA, RI, TX, WA). Each entry names its
statute and a confidence note. Where secondary sources disagree (AL, LA, MD, PA), the file uses the
strictest reading. The file says at the top: **illustrative, not legal advice; verify with counsel.**
Servicing calls to existing customers are exempt from some of these laws. The default treats them as
covered, because that is the safe side of an unclear reading.

| Option (weight) | Data file + strictest wins (picked) | Rules in code | Buy a compliance API | Only the federal window |
|---|---|---|---|---|
| Never calls outside a legal window (3) | 4 | 4 | 5 | 1 |
| A compliance person can update it without a developer (2) | 5 | 1 | 4 | 5 |
| Testable offline, no account (2) | 5 | 5 | 1 | 5 |
| Effort (1) | 4 | 3 | 2 | 5 |
| **Weighted total** | **36** | **27** | **27** | **28** |

Trade-offs: the default forbids Sunday calls even in states that allow them, so a Sunday campaign
reaches fewer people. State-specific holidays (Mardi Gras in Louisiana, for example) are not in the
holiday list; only federal ones are. The state comes from the customer record, not the phone's area
code, so a customer who moved needs a current address. Tests cover the DST changes (March and
November), Arizona (no DST), a local Sunday that is already Monday in UTC, and each layer winning.

## D19. A speech engine fails mid-call (reliability decision)

Problem: if faster-whisper (STT) or Piper (TTS) failed during a call, nothing caught it. Pipecat
reports the error as an `ErrorFrame` that travels upstream to the worker, and the call carried on
deaf or mute until the customer hung up. An engine that failed to load left the call row open.

Rules picked:
* **STT error, first time:** one turn was lost. The agent says "Sorry, I didn't catch that. Could you
  say it again?" (event `engine_error`).
* **STT error again, or any TTS error:** the agent says one goodbye ("technical trouble... we'll call
  you back") and the call ends as `no_outcome` with the reason in the notes (event `engine_failure`,
  `metrics.engine_failure`). The task goes back in the queue. If the TTS is broken the goodbye may
  not play; the call still ends within 8 s.
* **Engine fails to load:** no audio at all; the page gets an error, the attempt closes as
  `no_outcome`, retried later.
* **Circuit breaker:** when the last `ENGINE_FAILURES_TO_PAUSE` (3) calls in a campaign all ended in an
  engine failure, the campaign is **paused** (event `campaign_paused_engine_failure`). The existing gate
  then blocks every call in it until someone fixes the engine and resumes the campaign. One good call
  resets the count.
* The failed attempt still counts against the customer's 3 attempts and the 4-hour gap. Their phone
  rang, so that is the safe side for contact frequency.

| Option for a failing engine (weight) | End politely + breaker (picked) | Fall back to a second engine | Keep going and hope |
|---|---|---|---|
| The customer is not left on a dead line (3) | 4 | 5 | 1 |
| A broken engine does not ring the whole list (3) | 5 | 4 | 1 |
| Works offline, no paid provider (2) | 5 | 2 | 5 |
| Effort (1) | 4 | 2 | 5 |
| **Weighted total** | **41** | **33** | **21** |

A fallback engine (for example Deepgram behind Whisper) is the better product once a paid provider is
allowed; Pipecat's service switcher makes it a small change. Tested by fault injection at Pipecat
level: STT and TTS services that return an `ErrorFrame`, inside the real pipeline over a real
websocket (`tests/test_deferred_edge_cases.py`).

## D20. Dates the agent says stay readable in review transcripts (privacy decision)

Problem: redaction masked every date, so "your payment is due January 1st" was stored as "due [DATE]".
A reviewer could not check that the agent quoted the right date, and quoting a wrong due date is a
real complaint risk.

Rule picked: redaction depends on who spoke, for dates only.
* **Customer turns:** every date is masked, as before (they say their date of birth to verify).
* **Agent turns:** business dates are kept. The customer's date of birth (day and month in either
  order, any format) and their birth year are still masked. If the date of birth is unknown, every
  date is masked.
* The audit rule "no details before verification" now looks for any date in an agent turn, masked or
  not, so it still catches a date said too early.

| Option (weight) | Keep agent dates, mask DOB (picked) | Mask every date (old) | Keep every date |
|---|---|---|---|
| Verification secret never stored (3) | 5 | 5 | 1 |
| Reviewer can check the date the agent quoted (3) | 5 | 1 | 5 |
| Simple rule (1) | 2 | 5 | 5 |
| **Weighted total** | **32** | **23** | **23** |

Found on the way: a date said day-first ("the fourteenth of March") was not masked at all, even in
customer turns. That form is now masked too.
