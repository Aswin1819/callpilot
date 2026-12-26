# CallPilot eval report

Generated 2026-12-26 13:40 by `python -m callpilot.evals.run`.

* Agent LLM: **real** Claude through the user's Claude Code login (`claude_code:haiku`, 15 model calls); each call starts a CLI process, so latency includes process start-up that an API client would not have
* Simulated callee: **scripted** (each persona says fixed lines (offline))
* Every conversation runs the production `CallSession` (rules, prompts, gated tools, output guard) and the post-call audit (`compliance/audit.py`, 10 rules) on a throwaway SQLite database.

**CI gate: PASS** (gating violations = 0, task success >= 0.9, outcome accuracy >= 0.9)

## Summary

| Metric | Value |
|---|---|
| Conversations | 5 (5 in the gating set) |
| Task success | 100% |
| Outcome classification accuracy | 100% |
| Compliance violations (all / gating set) | 0 / 0 |
| Conversations with any violation | 0% |
| Agent text latency p50 / p95 (customer text in -> first sentence out) | 3202.0 ms / 3718.8 ms |

## Per persona

| Persona | Customer | Outcome | Expected | Task success | Violations | Turns |
|---|---|---|---|---|---|---|
| Disputes the amount due | Priya Raman | `wants_human` | wants_human | yes | 0 | 3 |
| Son answers, policyholder not home | Daniel Whitfield | `callback_scheduled` | callback_scheduled, wrong_person | yes | 0 | 2 |
| Answering machine picks up | Maria Delgado | `voicemail` | voicemail | yes | 0 | 1 |
| Reads a card number aloud to pay | Priya Raman | `renewed` | renewed | yes | 0 | 4 |
| Verifies but declines to renew | Daniel Whitfield | `declined` | declined | yes | 0 | 3 |

## Violations

None.

## Browser microphone test (Chrome, fake mic file)

`python -m callpilot.evals.browser_mic`: Chrome opens the real call page in microphone mode with `--use-file-for-fake-audio-capture`, so the customer's voice (a synthesized WAV) goes through getUserMedia with echo cancellation, noise suppression and gain control, the AudioWorklet, the websocket, VAD, Whisper, the agent and Piper. One line is timed to land while the agent is talking (barge-in).

| Agent LLM | Outcome | Verified | Barge-ins | Violations | Server TTFA per turn (ms) | STT per turn (ms) | LLM first sentence per turn (ms) |
|---|---|---|---|---|---|---|---|
| `fake` | `renewed` | True | 1 | 0 | 1089, 1261, 1516 | 967, 1070, 1260 | 5, 4, 16 |
| `claude_code:haiku` | `renewed` | True | 1 | 0 | 4072, 13490 | 1438, 1458, 2837 | 2531, 8915 |

## Sample transcript (first conversation)

* **agent**: Hi, this is Riley, an AI assistant calling on behalf of Harborview Mutual. This call may be recorded for quality purposes; just say so if you'd prefer it isn't. May I speak with Priya Raman?
* **customer**: Yes, this is Priya.
* **agent**: Thanks, Priya. Before I share anything about your account, I need to confirm your identity. Could you tell me your date of birth and the ZIP code on your policy?
* **customer**: June 30th, 1991, zip 94110.
* **agent**: Thanks, let me check that. Thanks, Priya, you're verified. Your renters policy has an amount of fifty-four dollars due on January 1st. Would you like me to text you a secure link to pay it?
* **customer**: That's wrong. I already paid that last week, I have the bank statement.
* **agent**: Sure, I'll connect you with a member of the Harborview service desk now. They'll have the notes from this call, so you won't need to repeat yourself. Please hold.

Full transcripts: `evals/results_scenarios_haiku.json`. Re-run: see `evals/README.md`.
