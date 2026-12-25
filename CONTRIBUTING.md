# Contributing to CallPilot

Thanks for helping. A few ground rules keep this project safe and easy to review.

## Non-negotiables

1. **No real phone calls.** Do not add code that sends requests to a telephony provider's
   call-creation API, and do not add real phone numbers anywhere (tests, seeds, docs). Use the
   555-0100..555-0199 fictional block.
2. **No real personal data.** Seeds and fixtures are generated. Never paste real transcripts.
3. **Compliance changes need tests and an eval run.** If you touch `compliance/`, `agent/session.py`,
   `agent/prompts.py` or `agent/tools.py`, add or update tests and run the eval gate.
4. **Secrets stay out of git.** Use `.env` (ignored). Never commit API keys.

## Dev setup

See the Quickstart in `README.md`. Then:

```bash
cd backend
pytest -q
ruff check callpilot tests
python -m callpilot.evals.run       # must print GATE: PASS
cd ../web && npm run lint && npm run build
```

## Pull requests

* Keep PRs small and focused. Explain *why* in the description; link an issue if there is one.
* New behaviour needs a test. A new conversation behaviour usually needs a persona in
  `backend/callpilot/evals/personas.py` too.
* New decisions with real trade-offs get an entry in `DECISIONS.md`.
* Write for a reader who is learning: docstrings that explain intent beat clever code.

## Good first issues

* Per-state calling windows and attempt limits (e.g. Florida).
* Street-address redaction in `compliance/redact.py`.
* A Deepgram streaming STT benchmark in the audio round trip.
* Spanish-language support (prompts, detectors, voices).

## Reporting a compliance bug

If you find a way to make the agent reveal account details before verification, ignore an opt-out,
or skip the disclosure, please open an issue with the transcript (redacted) and the persona or input
that triggered it. Those are the most valuable bugs in this project.
