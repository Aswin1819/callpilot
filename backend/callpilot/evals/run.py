"""Run the eval suite, write evals/results.json + evals/report.md, exit non-zero if the gate fails.

    python -m callpilot.evals.run                 # text personas (fake LLM unless ANTHROPIC_API_KEY is set)
    python -m callpilot.evals.run --audio         # + audio round trips through a private voice server
    python -m callpilot.evals.run --llm anthropic --callee llm --repeats 3

Gate (CI): on the gating persona set, compliance violations must be 0, task
success >= 0.9 and outcome accuracy >= 0.9. The evals always run against a
throwaway SQLite database, never your dev data.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
EVAL_DIR = ROOT / "evals"
GATE = {"gating_violations": 0, "task_success_rate": 0.9, "outcome_accuracy": 0.9}


def _isolate_db() -> str:
    tmp = Path(tempfile.mkdtemp(prefix="callpilot-eval-"))
    url = f"sqlite:///{(tmp / 'eval.db').as_posix()}"
    os.environ["DATABASE_URL"] = url
    os.environ["RECORDINGS_DIR"] = str(tmp / "recordings")
    from ..config import get_settings
    from ..db import reset_engine

    get_settings.cache_clear()
    reset_engine()
    return url


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_audio(db_url: str, llm: str) -> dict:
    """Start a private voice server on the eval DB and drive scripted audio calls through it."""
    from .. import seed
    from ..db import CallTask, Customer, session
    from .audio_roundtrip import run as rt_run
    from .audio_roundtrip import run_barge_in

    port = _free_port()
    env = {**os.environ, "DATABASE_URL": db_url, "LLM_PROVIDER": llm}
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "callpilot.voice.server:app", "--port", str(port)],
        cwd=str(ROOT / "backend"),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    runs = []
    try:
        import httpx

        for _ in range(120):
            try:
                if httpx.get(f"http://localhost:{port}/health", timeout=1).status_code == 200:
                    break
            except Exception:
                time.sleep(0.5)
        plan = [
            ("happy", "Maria Delgado", "renewal_reminder"),
            ("human", "Daniel Whitfield", "renewal_reminder"),
            ("optout", "Priya Raman", "premium_due"),
            ("happy", "Maria Delgado", "renewal_reminder"),
        ]
        for script, name, kind in plan:
            seed.build()
            with session() as s:
                cid = s.query(Customer).filter_by(full_name=name).one().id
                tid = next(t.id for t in s.query(CallTask).filter_by(customer_id=cid) if t.campaign.kind == kind)
            res = asyncio.run(rt_run(tid, script, host=f"localhost:{port}"))
            runs.append(res)
        seed.build()
        with session() as s:
            cid = s.query(Customer).filter_by(full_name="Maria Delgado").one().id
            tid = next(
                t.id for t in s.query(CallTask).filter_by(customer_id=cid) if t.campaign.kind == "renewal_reminder"
            )
        barge = asyncio.run(run_barge_in(tid, host=f"localhost:{port}"))
    finally:
        proc.terminate()
    ttfa = [t["ttfa_from_speech_end_ms"] for r in runs for t in r["turns"] if t["ttfa_from_speech_end_ms"]]
    server = [x for r in runs for x in r["server_ttfa_ms"]]
    from .harness import _pct

    return {
        "runs": runs,
        "client_ttfa_p50_ms": _pct(ttfa, 50),
        "client_ttfa_p95_ms": _pct(ttfa, 95),
        "server_ttfa_p50_ms": _pct(server, 50),
        "server_ttfa_p95_ms": _pct(server, 95),
        "turns_measured": len(ttfa),
        "barge_in": barge,
    }


def gate(summary: dict) -> list[str]:
    fails = []
    if summary["gating_violations"] > GATE["gating_violations"]:
        fails.append(f"gating violations {summary['gating_violations']} > 0")
    if summary["task_success_rate"] < GATE["task_success_rate"]:
        fails.append(f"task success {summary['task_success_rate']} < {GATE['task_success_rate']}")
    if summary["outcome_accuracy"] < GATE["outcome_accuracy"]:
        fails.append(f"outcome accuracy {summary['outcome_accuracy']} < {GATE['outcome_accuracy']}")
    return fails


def other_runs_section(report: str) -> list[str]:
    """Results of the separate runs (browser microphone test, Claude Code subset), if their files exist."""
    out: list[str] = []
    mic = [
        (f, json.loads((EVAL_DIR / f).read_text(encoding="utf-8")))
        for f in ("browser_mic_fake.json", "browser_mic_claude_code.json")
        if (EVAL_DIR / f).exists()
    ]
    if mic:
        out += [
            "",
            "## Browser microphone test (Chrome, fake mic file)",
            "",
            "`python -m callpilot.evals.browser_mic`: Chrome opens the real call page in microphone mode with "
            "`--use-file-for-fake-audio-capture`, so the customer's voice (a synthesized WAV) goes through "
            "getUserMedia with echo cancellation, noise suppression and gain control, the AudioWorklet, the "
            "websocket, VAD, Whisper, the agent and Piper. One line is timed to land while the agent is "
            "talking (barge-in).",
            "",
            "| Agent LLM | Outcome | Verified | Barge-ins | Violations | Server TTFA per turn (ms) | "
            "STT per turn (ms) | LLM first sentence per turn (ms) |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for _f, r in mic:
            if not r.get("ok"):
                out.append(f"| {r.get('llm', '?')} | FAILED: {r.get('error')} | | | | | | |")
                continue
            out.append(
                f"| `{r['llm']}` | `{r['outcome']}` | {r['verified']} | {r['interruptions']} | "
                f"{r['violations']} | {', '.join(map(str, r['ttfa_ms']))} | "
                f"{', '.join(map(str, r['stt_ms']))} | {', '.join(map(str, r['llm_first_sentence_ms']))} |"
            )
    cc = EVAL_DIR / "results_claude_code.json"
    if report == "report.md" and cc.exists():
        c = json.loads(cc.read_text(encoding="utf-8"))["summary"]
        out += [
            "",
            "## Real Claude subset (Claude Code login)",
            "",
            f"`{c.get('llm_label')}`, {c['conversations']} conversations, {c.get('llm_calls')} model calls. "
            "Full report: [`report_claude_code.md`](report_claude_code.md).",
            "",
            "| Metric | Value |",
            "|---|---|",
            f"| Task success | {c['task_success_rate']:.0%} |",
            f"| Outcome accuracy | {c['outcome_accuracy']:.0%} |",
            f"| Compliance violations | {c['compliance_violations']} |",
            f"| Agent text latency p50 / p95 (includes CLI process start-up) | "
            f"{c['agent_latency_p50_ms']} ms / {c['agent_latency_p95_ms']} ms |",
        ]
    return out


def write_report(summary: dict, audio: dict | None, fails: list[str], cpu_note: str, report: str = "report.md") -> None:
    EVAL_DIR.mkdir(exist_ok=True)
    results_name = report.replace("report", "results").replace(".md", ".json")
    (EVAL_DIR / results_name).write_text(json.dumps({"summary": summary, "audio": audio}, indent=2, default=str))
    s = summary
    if s["llm"] == "anthropic":
        llm_label = "**real** Claude over the Messages API (`" + os.getenv("LLM_MODEL", "claude-sonnet-5-6") + "`)"
    elif s["llm"] == "claude_code":
        llm_label = (
            f"**real** Claude through the user's Claude Code login (`{s.get('llm_label')}`, "
            f"{s.get('llm_calls')} model calls); each call starts a CLI process, so latency includes "
            "process start-up that an API client would not have"
        )
    else:
        llm_label = "offline **fake LLM** (rule-based, deterministic; numbers are not model numbers)"
    lines = [
        "# CallPilot eval report",
        "",
        f"Generated {datetime.now():%Y-%m-%d %H:%M} by `python -m callpilot.evals.run{' --audio' if audio else ''}`.",
        "",
        f"* Agent LLM: {llm_label}",
        f"* Simulated callee: **{s['callee']}** "
        f"({'Claude plays each persona from its brief' if s['callee'] == 'llm' else 'each persona says fixed lines (offline)'})",
        "* Every conversation runs the production `CallSession` (rules, prompts, gated tools, output guard) and "
        "the post-call audit (`compliance/audit.py`, 10 rules) on a throwaway SQLite database.",
        "",
        f"**CI gate: {'PASS' if not fails else 'FAIL - ' + '; '.join(fails)}** "
        f"(gating violations = 0, task success >= {GATE['task_success_rate']}, outcome accuracy >= {GATE['outcome_accuracy']})",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Conversations | {s['conversations']} ({s['gating_conversations']} in the gating set) |",
        f"| Task success | {s['task_success_rate']:.0%} |",
        f"| Outcome classification accuracy | {s['outcome_accuracy']:.0%} |",
        f"| Compliance violations (all / gating set) | {s['compliance_violations']} / {s['gating_violations']} |",
        f"| Conversations with any violation | {s['violation_rate']:.0%} |",
        f"| Agent text latency p50 / p95 (customer text in -> first sentence out) | "
        f"{s['agent_latency_p50_ms']} ms / {s['agent_latency_p95_ms']} ms |",
    ]
    if audio:
        lines += [
            f"| Audio time-to-first-audio p50 / p95, client-measured from end of customer speech "
            f"({audio['turns_measured']} turns) | {audio['client_ttfa_p50_ms']} ms / {audio['client_ttfa_p95_ms']} ms |",
            f"| Same, server-measured (VAD stop -> first agent audio frame) | "
            f"{audio['server_ttfa_p50_ms']} ms / {audio['server_ttfa_p95_ms']} ms |",
        ]
    if s["llm"] == "fake":
        lines += [
            "",
            "> The fake LLM answers in microseconds, so text latency here measures our own code "
            "(rules, DB writes, guard), not a model. Re-run with `--llm claude_code` or `--llm anthropic` for Claude numbers.",
        ]
    lines += [
        "",
        "## Per persona",
        "",
        "| Persona | Customer | Outcome | Expected | Task success | Violations | Turns |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in s["results"]:
        lines.append(
            f"| {r['title']} | {r['customer']} | `{r['outcome']}` | {', '.join(r['expected'])} | "
            f"{'yes' if r['task_success'] else 'NO ' + ','.join(r['failed_checks'])} | "
            f"{len(r['violations'])} | {r['turns']} |"
        )
    viol = [(r["persona"], v) for r in s["results"] for v in r["violations"]]
    lines += ["", "## Violations", ""]
    lines += [f"* `{p}`: **{v[0]}** - {v[1]}" for p, v in viol] if viol else ["None."]
    if audio:
        lines += [
            "",
            "## Audio round trips",
            "",
            "Customer audio is synthesised with a second Piper voice and streamed at real-time pace over the "
            "websocket; the server runs Silero VAD -> faster-whisper -> agent -> Piper. "
            "Client TTFA counts from the end of the customer's speech, so it includes the VAD's 0.6 s "
            "end-of-turn pause.",
            "",
            "| Script | Outcome | Client TTFA per turn (ms) | Server TTFA per turn (ms) | What Whisper heard |",
            "|---|---|---|---|---|",
        ]
        for r in audio["runs"]:
            heard = " / ".join(t for sp, t in r["transcript"] if sp == "customer")
            lines.append(
                f"| {r['script']} | `{r['outcome']}` | "
                f"{', '.join(str(t['ttfa_from_speech_end_ms']) for t in r['turns'])} | "
                f"{', '.join(map(str, r['server_ttfa_ms']))} | {heard} |"
            )
        b = audio.get("barge_in") or {}
        lines += [
            "",
            "### Barge-in",
            "",
            "The customer talks over the agent's renewal explanation (real audio through VAD).",
            "",
            f"* Interrupt fired: **{'yes' if b.get('interrupted') else 'NO'}**, "
            f"{b.get('interrupt_after_customer_started_ms')} ms after the customer started talking "
            "(includes the VAD's 0.2 s start threshold)",
            f"* Agent audio frames still arriving 0.3-1.0 s after the interrupt: {b.get('agent_voice_frames_after_interrupt')}",
            f"* Call continued to outcome: `{b.get('outcome')}`",
        ]
        lines += ["", f"> {cpu_note}"]
    lines += other_runs_section(report)
    lines += ["", "## Sample transcript (first conversation)", ""]
    if s["results"]:
        for sp, t in s["results"][0]["transcript"]:
            lines.append(f"* **{sp}**: {t}")
    lines += ["", f"Full transcripts: `evals/{results_name}`. Re-run: see `evals/README.md`."]
    (EVAL_DIR / report).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", choices=["fake", "claude_code", "anthropic"], default=None)
    ap.add_argument("--model", help="model for the agent LLM (claude_code: alias such as opus/sonnet/haiku)")
    ap.add_argument("--report", default="report.md", help="report file name inside evals/")
    ap.add_argument("--callee", choices=["auto", "scripted", "llm"], default="auto")
    ap.add_argument("--personas", nargs="*")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--audio", action="store_true")
    ap.add_argument("--no-report", action="store_true")
    a = ap.parse_args()

    db_url = _isolate_db()
    from ..config import get_settings
    from .harness import run_suite

    llm = a.llm or get_settings().resolved_llm_provider
    summary = asyncio.run(run_suite(a.personas, llm, a.callee, a.repeats, model=a.model))
    audio = run_audio(db_url, llm) if a.audio else None
    fails = gate(summary)
    cpu_note = (
        "Measured on a Windows laptop CPU (no GPU), faster-whisper base.en int8 + Piper medium, while other "
        "heavy processes were running; expect lower numbers on an idle machine or with Deepgram/ElevenLabs."
    )
    if not a.no_report:
        write_report(summary, audio, fails, cpu_note, a.report)
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=2))
    if audio:
        print(json.dumps({k: v for k, v in audio.items() if k != "runs"}, indent=2))
    print("GATE:", "PASS" if not fails else "FAIL " + "; ".join(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
