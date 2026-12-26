"""Turn latency with the production voice setup, over text.

The voice pipeline uses the ``claude_code`` provider with pre-warmed CLI processes
(``voice/pipeline.py``); the persona eval (``run.py``) does not pre-warm, so its
latencies include a process start on every model call. This script measures what a
caller waits for in the browser, minus speech-to-text and text-to-speech: from the
customer's words arriving to the agent's first sentence, and to the end of the turn.

    python -m callpilot.evals.latency                      # haiku, three cooperative personas
    python -m callpilot.evals.latency --model sonnet cooperative

Uses real Claude through the Claude Code login (subscription usage: about 13 model calls).
Runs on a throwaway SQLite database.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time

from .run import _isolate_db


def _pct(xs: list[float], p: int) -> float:
    xs = sorted(xs)
    k = (len(xs) - 1) * p / 100
    f = int(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


async def _one(persona_id: str, model: str, verbose: bool) -> tuple[list[float], list[float], str, int]:
    from .. import seed
    from ..agent.claude_code import ClaudeCodeLLM
    from ..agent.session import CallSession
    from ..agent.store import CallStore
    from ..agent.tools import tools_for
    from ..campaigns import service
    from . import harness as H

    p = H.BY_ID[persona_id]
    seed.build()
    start = service.start_call(H._task_for(p.customer, p.kind), "simulated", enforce_hours=False)
    llm = ClaudeCodeLLM(model=model, prewarm=True)
    llm.warm_up(tools_for(False, False), tools_for(True, False))  # as voice/pipeline.py does
    await asyncio.sleep(4)  # the greeting is playing while the spare processes start
    sess = CallSession(start.ctx, llm, CallStore(start.call_id, start.ctx.task_id))
    callee = H.ScriptedCallee(p, H.persona_facts(start.ctx))
    agent_text, first, full = sess.start(), [], []
    try:
        while not sess.ended:
            said = await callee.reply(agent_text)
            if said is None:
                break
            t0 = time.perf_counter()
            out, f = [], None
            async for sentence in sess.respond(said):
                f = f if f is not None else (time.perf_counter() - t0) * 1000
                out.append(sentence)
            full.append((time.perf_counter() - t0) * 1000)
            first.append(f if f is not None else full[-1])
            agent_text = " ".join(out)
            if verbose:
                print(f"  {persona_id}: first {first[-1]:.0f} ms, full {full[-1]:.0f} ms | {agent_text[:80]!r}")
    finally:
        await llm.aclose()
        sess.hang_up()
    return first, full, sess.outcome or "no_outcome", llm.calls


async def main_async(personas: list[str], model: str, verbose: bool) -> dict:
    _isolate_db()
    first: list[float] = []
    full: list[float] = []
    calls = 0
    outcomes = {}
    for pid in personas:
        f, u, outcome, c = await _one(pid, model, verbose)
        first += f
        full += u
        calls += c
        outcomes[pid] = outcome
    return {
        "model": f"claude_code:{model} (pre-warmed)",
        "turns": len(first),
        "llm_calls": calls,
        "outcomes": outcomes,
        "first_sentence_p50_ms": round(_pct(first, 50)),
        "first_sentence_p95_ms": round(_pct(first, 95)),
        "full_turn_p50_ms": round(_pct(full, 50)),
        "full_turn_p95_ms": round(_pct(full, 95)),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("personas", nargs="*", default=["cooperative", "claim_docs", "robot_question"])
    ap.add_argument("--model", default="haiku")
    ap.add_argument("-q", "--quiet", action="store_true")
    a = ap.parse_args()
    print(json.dumps(asyncio.run(main_async(a.personas, a.model, not a.quiet)), indent=2))


if __name__ == "__main__":
    main()
