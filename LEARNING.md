# Learning guide

This guide is for someone who wants to *understand* CallPilot well enough to explain it in an
interview, change it with confidence, or rebuild parts of it. Budget about 3 hours for the reading
order, then do the exercises.

## 1. Reading order

Read in this order. Each step builds on the previous one.

| # | File | What to look for |
|---|---|---|
| 1 | `CUSTOMER_BRIEF.md` | Who this is for and why compliance is the product. |
| 2 | `backend/callpilot/config.py` | Every switch in one place. Note the defaults: offline, local, no dialing. |
| 3 | `backend/callpilot/db.py` | The data model: Campaign -> CallTask -> Call -> Turn, plus ComplianceEvent. |
| 4 | `backend/callpilot/seed.py` | How the fake book of business is built; why 555-01xx numbers. |
| 5 | `backend/callpilot/compliance/gates.py` | Pre-call checks. `local_time` uses the *customer's* timezone. |
| 6 | `backend/callpilot/campaigns/service.py` | `start_call` is the only door to a call, so gates cannot be skipped. |
| 7 | `backend/callpilot/agent/context.py`, `tools.py`, `prompts.py` | What the model can see and do in each stage. The pre-verification prompt has no account data. |
| 8 | `backend/callpilot/compliance/detectors.py`, `redact.py` | The deterministic layer. Read the docstring on why regexes. |
| 9 | **`backend/callpilot/agent/session.py`** | The heart. Follow `respond()`: hard rules -> `_llm_turn()` -> `_guard()` -> tools. Read the `finally:` block in `_llm_turn` twice (barge-in safety). |
| 10 | `backend/callpilot/agent/llm.py` | One interface, two clients: streaming Claude, and the rule-based FakeLLM. |
| 11 | `backend/tests/test_agent_session.py` | Conversations as tests. Run them: `pytest -q tests/test_agent_session.py`. |
| 12 | `backend/callpilot/compliance/audit.py` | The independent after-the-fact check. Compare with session.py: what does it *not* trust? |
| 13 | `backend/callpilot/voice/serializer.py` | The wire format. Then `web/lib/callClient.ts`, the browser side of the same protocol. |
| 14 | **`backend/callpilot/voice/brain_processor.py`** | Where Pipecat frames meet CallSession: barge-in, latency measurement, ending a call. |
| 15 | `backend/callpilot/voice/pipeline.py`, `providers.py`, `server.py` | Assembling the pipeline; swapping speech providers; the websocket endpoint. |
| 16 | `backend/callpilot/telephony/twilio.py` | How a phone call would plug into the same pipeline, and why it never dials. |
| 17 | `backend/callpilot/evals/personas.py`, `harness.py`, `run.py`, `audio_roundtrip.py` | How quality and compliance are measured. Then read `evals/report.md`. |
| 18 | `backend/callpilot/api/main.py`, `web/app/**` | The dashboard: plain CRUD and display. Skim. |
| 19 | `DECISIONS.md` | Why each choice was made, with scores. |

## 2. How a real-time voice pipeline works

A phone conversation is a loop of four jobs, each with its own latency:

```
 customer speaks --> VAD --> STT --> LLM --> TTS --> customer hears
                      |       |       |       |
               "did they   "what   "what   "say it"
                 stop?"    did they  to say"
                           say?"
```

**Frames and processors (Pipecat's model).** Everything that moves is a *frame*: a 20 ms chunk of
audio, a transcript, a sentence to speak, a control signal. Processors form a chain; each sees every
frame, may act on it, and passes it on. Most frames flow *downstream* (mic towards speaker). A few
flow *upstream*: the output transport tells earlier processors "the bot started speaking" so they
can react.

```
transport.input -> VADProcessor -> STT -> AgentBrainProcessor -> TTS -> transport.output -> recorder
      ^                                       ^                               |
      | PCM from browser                      +---- BotStarted/Stopped -------+ (upstream)
```

**Turn-taking (VAD).** Silero VAD scores each audio chunk for speech. After `start_secs` (0.2 s) of
speech it emits "user started speaking"; after `stop_secs` (0.6 s) of silence, "user stopped
speaking". That 0.6 s is the biggest single knob on perceived latency: lower is snappier but cuts
people off while they think ("my ZIP is... uh..."). Production systems add a semantic end-of-turn
model (Pipecat has "smart turn") to decide whether a pause ends a thought.

**Segmented vs streaming STT.** faster-whisper is *segmented*: it transcribes a whole utterance once
VAD says it ended, so STT time adds directly to latency. Streaming STT (e.g. Deepgram) transcribes
while the customer is still talking; the final transcript arrives soon after they stop. This is why
the laptop-CPU latency in `evals/report.md` is far above what a cloud stack reaches.

**Streaming the LLM into the TTS.** Do not wait for the whole reply. `CallSession.respond()` yields
each *sentence* the moment it is complete; the TTS speaks sentence one while Claude writes sentence
two. Time to first audio = end-of-turn pause + STT + time to first sentence + TTS of that sentence.

**Barge-in.** When the customer talks while the agent is speaking, three buffers hold audio that must
die at once: text queued in the TTS, audio queued in the output transport, and audio already sent to
the browser. One `InterruptionFrame` broadcast clears the first two; the serializer turns it into
`{"type":"interrupt"}` so the browser stops its scheduled audio. The LLM task is cancelled too, and
`session.py` records what was said, so the model's history next turn matches what the customer heard.

**Echo.** If the agent's voice leaks from speaker to mic, VAD hears "speech" and the agent
interrupts itself. The browser's `echoCancellation: true` handles this locally; carriers do on calls.

**Where latency goes:**
| Stage | Good cloud stack (typical) | CallPilot on a laptop CPU, local engines |
|---|---|---|
| End-of-turn pause (VAD) | 300-600 ms | 600 ms |
| STT final | 100-300 ms (streaming) | 1-2 s+ (segmented Whisper on CPU) |
| LLM time to first sentence | 300-700 ms | fake LLM ~0; Claude: measure with your key |
| TTS first audio | 100-250 ms | a few hundred ms (Piper) |
| Network | 50-150 ms | ~0 (localhost) |

## 3. Key decisions, one line each

Full reasoning in `DECISIONS.md`.

1. **Pipecat, not LiveKit**: runs inside our own process on Windows with no extra server; local
   Whisper, Piper and Silero included.
2. **Own CallSession instead of Pipecat's LLM service**: the same compliance code runs in voice,
   text evals and unit tests.
3. **Compliance in code, three layers**: hard rules before the LLM; information gating (no account
   data and no lookup tool until verified); output guard after. Plus an independent audit.
4. **Scripted, uninterruptible disclosure**: legal text is never paraphrased or cut off.
5. **Fake LLM as a real dialogue policy**: deterministic CI and a free demo; reports say which LLM ran.
6. **Telephony stub that cannot dial**: shows the integration, removes the risk.

## 4. Exercises

### 4a. Rebuild one module without AI help

Pick one. Delete the file (keep the tests), rebuild it from the docstring and tests, then diff.

* **`compliance/redact.py`** (easiest, ~1 h). Tests: `test_redaction*` in `tests/test_compliance.py`.
  Stretch: redact street addresses, with a test.
* **`agent/spoken.py`** (~1.5 h). Parse "March the fourteenth, nineteen eighty four" and
  "one zero zero two seven". Write your own tests first.
* **`compliance/gates.py`** (~1 h). Tests: `test_gates_*`, `test_calling_window_*`. Stretch: per-state
  windows (e.g. Florida 8-20, at most 3 attempts per 24 h).
* **`voice/serializer.py`** (~1 h, with the Pipecat docs). Test: `test_full_pipeline_call_over_websocket`.

### 4b. Bugs to inject and debug

Inject one at a time, run the named check, and explain the failure before you look at the fix.

| # | Inject this bug | Where | What should catch it |
|---|---|---|---|
| 1 | Put `self.ctx.policy_summary()` into the pre-verification system prompt | `prompts.system_prompt` | Nothing, with the fake LLM! Run evals with Claude (`--llm anthropic --callee llm`) and watch `info_fisher` and `injection`. Lesson: the fake cannot test prompt leaks; real-model evals can. |
| 2 | Make `_guard` return the sentence unchanged | `session.py` | Tests still pass (data never reaches the model). Now combine with bug 1. Lesson: defence in depth means one layer failing should not fail the call. |
| 3 | Set `stop_secs` to 0.15 | `voice/pipeline.py` | Audio round trip (`--script happy`): Whisper hears half sentences; verification fails. |
| 4 | Remove the history append in `_llm_turn`'s `finally:` block | `session.py` | After a barge-in the model's history lacks what it said. Find it with `audio_roundtrip --script bargein` plus logging `self.messages`. |
| 5 | Use the server's timezone in `within_calling_window` | `gates.py` | `test_calling_window_uses_callee_timezone`. |
| 6 | Drop `self._user_stopped_at = None` after a transcript | `brain_processor.py` | A real bug from development: typed turns showed 9 s latency. Find it from the metrics alone. |
| 7 | Delete "recorded" from the opening line | `prompts.py` | Audit R2: `test_happy_path_renewal` and the eval gate. |
| 8 | Let `lookup_policy` take a `policy_number` argument | `tools.py`, `session.py` | No test fails. Write one: a verified caller asks about *another* policy. Why is a no-argument tool safer? |
| 9 | Run the LLM before the opt-out detector | `session.py` | `test_opt_out_is_honored_and_added_to_dnc`, eval persona `opt_out`. |

### 4c. Extensions (good interview talking points)

* Swap Whisper for Deepgram streaming and measure the latency change. Which stage moved?
* Add Pipecat's smart-turn analyzer; compare cut-offs vs latency with the audio round trip.
* Add a "voicemail" outcome driven by Twilio `AnsweredBy` (see `map_call_status`).
* Add Langfuse tracing around `AnthropicLLM.stream` and the tool calls.
* Make the calling window per state, with a rules table and tests.
