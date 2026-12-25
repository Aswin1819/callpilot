"""promptfoo custom provider: each test case is one persona conversation.

promptfoo calls ``call_api(prompt, options, context)``; the "prompt" is the persona
id. We run the production agent against that persona (backend/callpilot/evals/
harness.py) on a throwaway database and return the scored result as JSON, which the
assertions in promptfooconfig.yaml check.
"""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
_tmp = Path(tempfile.mkdtemp(prefix="callpilot-pf-"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(_tmp / 'pf.db').as_posix()}")


def call_api(prompt, options, context):
    from callpilot.evals.harness import run_suite

    persona_id = (context.get("vars", {}) or {}).get("persona") or prompt.strip()
    summary = asyncio.run(run_suite([persona_id], None, os.getenv("CALLEE", "auto")))
    r = summary["results"][0]
    r.pop("transcript", None)
    return {"output": json.dumps(r)}
