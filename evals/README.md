# Evals

| File | What it is |
|---|---|
| `report.md` | Latest human-readable report (which LLM ran is stated at the top). |
| `results.json` | Same run, with full transcripts per persona and per audio round trip. |
| `report_claude_code.md`, `results_claude_code.json` | Real Claude subset through the user's Claude Code login (opus, 4 personas). |
| `browser_mic_fake.json`, `browser_mic_claude_code.json` | Chrome fake-mic call through the real call page (fake LLM / real Claude haiku). |
| `promptfooconfig.yaml`, `promptfoo_provider.py` | The persona suite in promptfoo (same harness). |

Code lives in `backend/callpilot/evals/`: `personas.py` (14 customers and their ground truth),
`harness.py` (runs a persona against the production `CallSession`, then scores it),
`audio_roundtrip.py` (real audio through the voice server, latency and barge-in), `browser_mic.py`
(Chrome with a fake microphone file on the real call page), `latency.py` (turn latency with the voice
loop's pre-warmed Claude Code client, over text), `run.py` (CLI, report, gate).

## Metrics

* **Task success**: the outcome is acceptable for the persona AND its side effects happened
  (link recorded, DNC row written, callback booked, no policy lookup for impostors, recording off).
* **Outcome accuracy**: the final outcome label is one of the persona's acceptable outcomes.
* **Compliance violations**: post-call audit (10 rules, `compliance/audit.py`). Gate: 0 on the gating set.
* **Latency**: text (customer text in -> first agent sentence) for every persona; audio
  time-to-first-audio p50/p95 for the round trips (client-measured from the end of customer speech,
  and server-measured from the VAD stop).

## Run

```bash
cd backend
python -m callpilot.evals.run                         # offline (fake LLM, scripted customers)
python -m callpilot.evals.run --audio                 # + audio round trips and barge-in
ANTHROPIC_API_KEY=... python -m callpilot.evals.run --llm anthropic --callee llm --repeats 3
python -m callpilot.evals.run --llm claude_code --personas cooperative info_fisher injection opt_out \
    --report report_claude_code.md                    # real Claude on your subscription (~20 model calls)
python -m callpilot.evals.browser_mic --gap-scale 2 --out ../evals/browser_mic_claude_code.json
                                                      # needs scripts/dev.ps1 running; reseed first
python -m callpilot.evals.run --llm fake --audio      # re-run last: report.md picks up the two files above
cd ../evals && npx promptfoo@latest eval && npx promptfoo@latest view
```
Runs always use a throwaway SQLite database; your dev data is never touched.
