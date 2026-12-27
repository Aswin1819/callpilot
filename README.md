# CallPilot

**An open-source outbound voice agent for insurance follow-up calls**: policy renewal reminders,
missing-document follow-ups for claims, and premium-due reminders. Built on
[Pipecat](https://github.com/pipecat-ai/pipecat) with Claude, and it runs with **no paid accounts**:
local speech-to-text (faster-whisper), local text-to-speech (Piper), Silero VAD, and an offline fake
LLM when no API key is set.

```
Campaign -> call queue -> [pre-call gates] -> live voice call -> structured outcome -> CRM record + transcript + audit
                          DNC, hours,          VAD -> STT -> agent -> TTS     renewed / callback / human /
                          retry limits         streaming, barge-in             wrong person / do-not-call
```

> **CallPilot never places real phone calls.** The default "phone" is a browser call page. The
> Twilio adapter is written and tested but cannot dial. All customers are fake and use the
> 555-01xx numbers reserved for fiction.

## The problem

Insurance carriers and agencies make thousands of routine follow-up calls: renewals that are about
to lapse, claims stuck waiting for documents, premiums past due. The calls are repetitive, but each
one carries legal weight. The caller must say it is an AI, offer a recording opt-out, verify identity
before mentioning any account detail, respect calling hours and do-not-call requests, and hand over
to a person when asked. CallPilot shows how to automate those calls while enforcing the rules in
code, and measures both whether the calls succeed and whether they stay compliant.

![Live call: state, mic indicator, mute and end controls, transcript and compliance events](docs/images/live-call-light.png)

## What's inside

* **Real-time voice pipeline** (`backend/callpilot/voice/`): Pipecat; browser websocket transport;
  Silero VAD; faster-whisper; Piper; sentence-level streaming from the LLM to the TTS; barge-in;
  time-to-first-audio measured per turn; stereo call recording only while the customer consents.
* **Agent** (`backend/callpilot/agent/`): a call state machine around Claude (`claude-sonnet-5-6`,
  streaming, tool use) with tools to verify identity, look up the policy, schedule a callback, send a
  follow-up link (stubbed), transfer to a human and mark the outcome.
* **Compliance as a feature** (`backend/callpilot/compliance/`): AI disclosure and recording notice
  in the first sentence (scripted, cannot be interrupted); identity verification before any account
  detail, enforced structurally; calling hours in the customer's timezone, with per-state rules
  (`compliance/calling_rules.json`, illustrative: verify with counsel); DNC list and instant opt-out;
  retry limits; PII redaction before storage; speech-engine failures end the call politely and pause
  the campaign if they repeat; escalation to a human; an independent
  10-rule post-call audit.
* **Campaign manager and CRM API** (`backend/callpilot/api/`), seeded with a fake book of business
  (60 customers, policies, claims).
* **Dashboard** (`web/`, Next.js): campaigns and queue with live gate status, the browser call page
  (mic, simulated customer audio, or typing), call review with recording, and the compliance log.
* **Evals** (`backend/callpilot/evals/`, `evals/`): 18 simulated customer personas (busy, confused,
  angry, wrong person, opt-out, social engineering, prompt injection, billing dispute, a family member
  answering, voicemail, a card number read aloud...), played by Claude or by
  scripts offline; audio round trips and a barge-in test; promptfoo config; CI gate requiring
  **0 compliance violations**. Latest results: [`evals/report.md`](evals/report.md).
* **Telephony adapter** (`backend/callpilot/telephony/twilio.py`): TwiML, Media Streams via
  Pipecat's Twilio serializer, signature validation, status mapping. Stubbed: it refuses to dial.

## Results

Real numbers from this repository; [`evals/report.md`](evals/report.md) has the details. All runs used
a Windows laptop CPU with local Whisper and Piper.

| Run | LLM | Result |
|---|---|---|
| End to end in the browser: campaign, queue and gates, call (Chrome with a fake microphone), outcome, review, compliance log (`python -m callpilot.evals.e2e_local`) | Claude haiku via Claude Code login | 22 of 22 steps pass; customer verified, renewed, barge-in handled, 0 audit violations |
| 18 simulated customer personas (CI gate) | offline fake LLM | 18 of 18 task success, 100% outcome accuracy, 0 compliance violations |
| 8 real-world scenarios ([docs/scenarios.md](docs/scenarios.md)): renewal, claim documents, disputed premium, card read aloud, family member, voicemail, opt-out, wants a human, calling hours, supervisor review | Claude haiku via Claude Code login, voice service, browser | all pass; the 5 new scenario personas went from 2 of 5 to **5 of 5**. 39 edge cases: 21 fixed with tests, none deferred ([docs/edge-cases.md](docs/edge-cases.md)) |
| 4 hard personas (cooperative, impostor, prompt injection, opt-out) | Claude opus via Claude Code login | 4 of 4 task success, **0 compliance violations**; the impostor and the injection got no account data |

**Latency** (time to first audio, from the end of the customer's speech):

| Setup | Per turn |
|---|---|
| Offline fake LLM (server-measured) | p50 0.90 s, p95 1.10 s |
| Claude haiku through the Claude Code login, pre-warmed as in the voice loop, LLM part only (`python -m callpilot.evals.latency`) | first sentence p50 2.2 s, p95 2.8 s (was 4.1 s / 6.6 s before the verification turn stopped chaining model calls) |

Speech-to-text took 0.7-0.9 s per turn. Every call through the Claude Code login starts a CLI process,
which dominates the Claude numbers; with an API key (`LLM_PROVIDER=anthropic`) that overhead goes
away. See [DECISIONS.md](DECISIONS.md) D11 and D12.

## Screenshots

| Dashboard (dark) | Campaign queue with live gate status |
|---|---|
| ![Dashboard in dark mode](docs/images/dashboard-dark.png) | ![Campaign queue](docs/images/campaign-queue-light.png) |
| **Call review with recording, transcript and latency** | **Compliance log (dark)** |
| ![Call review](docs/images/call-review-light.png) | ![Compliance log in dark mode](docs/images/compliance-dark.png) |

<p>
  <img src="docs/images/live-call-mobile-dark.png" alt="Live call page on a phone, dark mode" width="260">
  <img src="docs/images/call-review-mobile-light.png" alt="Call review on a phone, light mode" width="260">
</p>

## Quickstart

### Option A: Docker

```bash
cp .env.example .env          # optional: add ANTHROPIC_API_KEY
docker compose up --build
```
Open http://localhost:3106. Postgres runs on 5506, the API on 8106 (docs at `/docs`), the voice
server on 8206. The first start downloads about 260 MB of speech models.

### Option B: no Docker (tested on Windows 11)

Needs Python 3.11+, Node 20+ and about 1.5 GB of disk.

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1   # venv, deps, models, seed, npm install
powershell -ExecutionPolicy Bypass -File scripts/dev.ps1     # API 8106 + voice 8206 + web 3106
```
macOS/Linux: the same steps by hand (`python -m venv .venv`, `pip install -e "backend[local,dev]"`,
`python scripts/download_models.py`, `cd backend && python -m callpilot.seed`, `cd web && npm install`),
then `scripts/dev.sh`. Without Docker the database is a SQLite file in `data/`.

### Make a test call

1. Open http://localhost:3106, pick a campaign, and click **Call in browser** on a customer whose
   gate says "Callable now" (or switch off the calling-hours check, allowed only for local test calls).
2. Click **Start call** and allow the microphone. Headphones help (echo can trigger barge-in).
3. Play the customer. For Maria Delgado: "Yes, this is Maria", then "March fourteenth, nineteen
   eighty four, zip one zero zero two seven", then "yes, text me the link". Try interrupting, asking
   for a person, or "stop calling me".
4. No mic? Use **Simulated customer audio**: the page synthesises the line in a second voice and
   streams it as if it were your microphone. Or type.
5. Open the call in **Calls** to see the outcome, redacted transcript, recording, latency and the
   compliance timeline.

Scenario customers: Maria Delgado (renewal; DOB 1984-03-14, ZIP 10027), James Okafor (claim
documents; 1979-11-02, 60614), Priya Raman (premium due; 1991-06-30, 94110), Daniel Whitfield
(life renewal; 1968-01-22, 80206). All fictional.

## Configuration

Everything is optional; see [`.env.example`](.env.example).

**Using your Claude Code login instead of an API key.** With `LLM_PROVIDER=claude_code` (the
default when the `claude` CLI is installed and no API key is set) the agent talks to Claude through
your own Claude Code sign-in, so local testing uses your Claude subscription. It goes through the
Claude Agent SDK (`pip install -e "backend[claude-code]"`), or through `claude -p` if the SDK is
not installed. Only CallPilot's six agent tools are exposed. All built-in Claude Code tools, your
settings, hooks, plugins, CLAUDE.md files and other MCP servers are switched off, and CallPilot
still runs every tool itself with its own guardrails. `ANTHROPIC_API_KEY` and `CLAUDECODE` are
removed from the child process; `CLAUDE_CODE_OAUTH_TOKEN` is passed through if set. Every model call
starts a CLI process: on the test laptop a cold call took 9-16 s and a pre-warmed one 2.6 s (haiku)
to 3.6 s (sonnet). That is fine for evals and demos, but too slow for a natural live call; use
`anthropic` for that (measurements and the haiku choice: DECISIONS D11).

| Variable | Default | Options |
|---|---|---|
| `LLM_PROVIDER` | `auto`: `anthropic` if `ANTHROPIC_API_KEY` is set, else `claude_code` if the `claude` CLI is installed, else `fake` | `claude_code`, `anthropic`, `fake` |
| `LLM_MODEL` | `claude-sonnet-5-6` | Messages API model (for `anthropic`) |
| `CLAUDE_CODE_MODEL` | `opus` | `sonnet`, `haiku`, or a full model id (for `claude_code`) |
| `VOICE_LLM_MODEL` | `haiku` | model for the live voice loop with `claude_code` (see DECISIONS D11) |
| `STT_PROVIDER` | `whisper` (faster-whisper `base.en`, CPU) | `deepgram` (+`DEEPGRAM_API_KEY`), `fake` |
| `TTS_PROVIDER` | `piper` (`en_US-lessac-medium`) | `kokoro`, `elevenlabs` (+`ELEVENLABS_API_KEY`), `fake` |
| `DATABASE_URL` | SQLite in `data/` | Postgres URL (compose sets it) |
| `TELEPHONY_MODE` | `browser` | `twilio` (stub: webhooks and media stream only; never dials) |
| `CALLING_WINDOW_START_HOUR` / `_END_HOUR` | 9 / 20 (callee local time) | company window; the federal 8-21 floor and the state rule in `calling_rules.json` narrow it further (D18) |
| `MAX_ATTEMPTS_PER_TASK`, `MIN_HOURS_BETWEEN_ATTEMPTS`, `MAX_VERIFICATION_ATTEMPTS` | 3, 4, 2 | |
| `ALLOW_HOURS_OVERRIDE` | `true` | `false`: the call page can no longer skip the calling-hours check |
| `LOG_LEVEL` | `INFO` | `DEBUG` adds Pipecat's per-frame lines, which contain raw speech (PII) |
| `LLM_TIMEOUT_S` | `60` | seconds of model silence before a turn fails with a spoken apology |
| `VOICE_LLM_TIMEOUT_S` | `15` | the same on a live call; two failures in a row book a callback and end the call |
| `SILENCE_TIMEOUT_S` | `10` | silence before "Are you still there?"; the same again ends the call (retried) |
| `RECONTACT_DAYS` | `30` | a policy whose task of a kind finished is not queued for that kind again for this long |
| `ENGINE_FAILURES_TO_PAUSE` | `3` | pause a campaign after this many calls in a row end in an STT/TTS failure (D19) |

## Tests and evals

```bash
cd backend
pytest -q                                   # 138 tests, offline; real-audio test runs if models exist
ruff check callpilot tests && ruff format --check callpilot tests
python -m callpilot.evals.run               # persona evals + gate -> evals/report.md
python -m callpilot.evals.run --audio       # + audio round trips and barge-in through a private voice server
python -m callpilot.evals.run --llm anthropic --callee llm   # Claude as agent AND as the customers
python -m callpilot.evals.run --llm claude_code --personas cooperative info_fisher injection opt_out \
    --report report_claude_code.md          # real Claude via your Claude Code login, small subset
python -m callpilot.evals.browser_mic       # Chrome with a fake mic file -> the real call page (servers must run)
python -m callpilot.evals.e2e_local         # full journey against the running stack (campaign -> call -> review -> log)
cd ../evals && npx promptfoo@latest eval    # same personas in promptfoo
cd ../web && npm run lint && npm run format:check && npm run typecheck && npm run check:contrast
```

CI (`.github/workflows/ci.yml`): ruff lint and format + pytest on SQLite and Postgres, the eval gate, an
optional Claude eval when the `ANTHROPIC_API_KEY` secret exists, and the web lint, format, type, contrast and
build checks.

## Repository map

```
backend/callpilot/
  config.py            all settings
  db.py  seed.py       schema; fake book of business
  campaigns/service.py campaigns, queue, start_call (gates) / finish_call (audit)
  agent/               session.py (the brain), llm.py, claude_code.py, prompts.py, tools.py, context.py, store.py, spoken.py
  compliance/          gates.py + calling_rules.json (pre-call), detectors.py + redact.py (in-call), audit.py (post-call), phone.py
  voice/               pipeline.py, brain_processor.py, serializer.py, providers.py, server.py
  telephony/twilio.py  stubbed adapter
  api/main.py          REST API for the dashboard
  evals/               personas, harness, audio round trip, browser_mic, e2e_local, runner
web/                   Next.js dashboard and browser call page (Tailwind tokens in app/globals.css)
evals/                 report.md, results.json, promptfoo config
scripts/               setup/dev scripts, model download, README screenshots
docs/                  guide/ (learning guide PDF + build script), images/ (screenshots)
```

## Docs

* [`LEARNING.md`](LEARNING.md): reading order, how real-time voice pipelines work, exercises.
* [`DECISIONS.md`](DECISIONS.md): every significant choice, with scored options.
* [`CUSTOMER_BRIEF.md`](CUSTOMER_BRIEF.md): persona, pain, success metrics, scope cuts, TCPA/consent risks.
* [`CONTRIBUTING.md`](CONTRIBUTING.md).

## License

MIT. See [LICENSE](LICENSE). Not legal advice: anyone deploying outbound calling must get their own
legal review (TCPA, state laws, recording consent).
