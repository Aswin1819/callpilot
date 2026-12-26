"""End-to-end check against the running local stack (scripts/dev.ps1): campaign -> queue -> browser call
with a fake microphone -> outcome -> call review -> compliance log. Never dials anyone.

    python -m callpilot.evals.e2e_local [--gap-scale 2] [--out ../data/e2e/last.json]

Each step prints PASS/FAIL; the exit code is non-zero if any step fails.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .browser_mic import run as run_browser_call

ROOT = Path(__file__).resolve().parents[3]
DEMO_CUSTOMER = "Maria Delgado"  # the browser_mic script speaks her date of birth and ZIP


def _req(method: str, url: str, body: dict | None = None) -> tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, (json.loads(raw) if "json" in ctype else raw)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


class Steps:
    def __init__(self) -> None:
        self.results: list[dict] = []

    def check(self, name: str, ok: bool, detail: Any = "") -> bool:
        self.results.append({"step": name, "ok": bool(ok), "detail": detail})
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail != "" else ""), flush=True)
        return bool(ok)

    @property
    def ok(self) -> bool:
        return all(r["ok"] for r in self.results)


def run(api: str, voice: str, web: str, gap_scale: float, headless: bool, screenshot: Path | None = None) -> dict:
    st = Steps()
    code, body = _req("GET", f"{api}/api/health")
    st.check("API health", code == 200 and body.get("ok"), code)
    code, body = _req("GET", f"{voice}/health")
    st.check("voice server health", code == 200, body.get("llm") if isinstance(body, dict) else code)
    llm = body.get("llm") if isinstance(body, dict) else None
    code, _ = _req("GET", f"{web}/")
    st.check("web dashboard loads", code == 200, code)

    code, camp = _req(
        "POST", f"{api}/api/campaigns", {"name": f"E2E renewal {time.strftime('%H:%M:%S')}", "kind": "renewal_reminder"}
    )
    if not st.check("create a renewal campaign", code == 201, camp.get("id") if code == 201 else camp):
        return {"ok": False, "steps": st.results}
    cid = camp["id"]
    code, detail = _req("GET", f"{api}/api/campaigns/{cid}?enforce_hours=false")
    queue = detail.get("queue", []) if code == 200 else []
    if not any(t["customer"] == DEMO_CUSTOMER for t in queue):
        # The demo customer already has an open renewal task in an earlier campaign (the seed's), and a policy
        # is never queued twice. Run the call in that campaign instead.
        st.check("a second campaign does not queue the demo customer again", True, f"{len(queue)} new tasks")
        _, camps = _req("GET", f"{api}/api/campaigns")
        for c in camps if isinstance(camps, list) else []:
            if c["kind"] != "renewal_reminder" or c["id"] == cid:
                continue
            _, d = _req("GET", f"{api}/api/campaigns/{c['id']}?enforce_hours=false")
            if any(t["customer"] == DEMO_CUSTOMER and t["status"] == "queued" for t in d.get("queue", [])):
                cid = c["id"]
                break
    code, _ = _req("POST", f"{api}/api/campaigns/{cid}/status", {"status": "running"})
    st.check("start the campaign", code == 200)

    code, detail = _req("GET", f"{api}/api/campaigns/{cid}?enforce_hours=false")
    queue = detail.get("queue", []) if code == 200 else []
    st.check(
        "queue built with pre-call gates", len(queue) > 0 and all("gate" in t for t in queue), f"{len(queue)} tasks"
    )
    task = next((t for t in queue if t["customer"] == DEMO_CUSTOMER), None)
    if not st.check(
        "demo customer is queued and allowed", task is not None and task["gate"]["allowed"], task and task["gate"]
    ):
        return {"ok": False, "steps": st.results}
    code, nxt = _req("GET", f"{api}/api/campaigns/{cid}/next-task?enforce_hours=false")
    st.check("dialer picks a next task", code == 200 and nxt.get("task_id") is not None, nxt)

    call = run_browser_call(task["id"], web, api, gap_scale, headless, ROOT / "data" / "browser_mic", screenshot)
    st.check("browser call ends (fake mic, real page)", call.get("ok"), call.get("error", call.get("wall_s")))
    if not call.get("ok"):
        return {"ok": False, "steps": st.results, "call": call}
    st.check("customer verified", call["verified"])
    st.check("outcome is renewed", call["outcome"] == "renewed", call["outcome"])
    st.check("barge-in detected", call["interruptions"] >= 1, call["interruptions"])
    st.check("follow-up link recorded, not sent", any(f["status"] == "stubbed_not_sent" for f in call["follow_ups"]))

    cid_call = call["call_id"]
    code, rev = _req("GET", f"{api}/api/calls/{cid_call}")
    kinds = [e["kind"] for e in rev.get("events", [])] if code == 200 else []
    st.check(
        "call review has transcript and events", code == 200 and rev.get("turns") and kinds, f"{len(kinds)} events"
    )
    st.check("AI disclosure and recording notice logged", {"ai_disclosure", "recording_notice"} <= set(kinds))
    st.check(
        "post-call audit: 0 violations",
        "audit_completed" in kinds and rev.get("violations") == 0,
        rev.get("violations"),
    )
    if rev.get("has_recording"):
        code, wav = _req("GET", f"{api}/api/calls/{cid_call}/recording")
        st.check("recording downloads", code == 200 and isinstance(wav, bytes) and wav[:4] == b"RIFF", code)

    code, events = _req("GET", f"{api}/api/compliance/events?limit=200")
    rows = events if isinstance(events, list) else events.get("events", []) if isinstance(events, dict) else []
    st.check("compliance log shows this call", any(e.get("call_id") == cid_call for e in rows), f"{len(rows)} rows")

    code, detail = _req("GET", f"{api}/api/campaigns/{cid}?enforce_hours=false")
    after = next((t for t in detail.get("queue", []) if t["id"] == task["id"]), {})
    st.check("task closed with the outcome", after.get("outcome") == "renewed", after.get("status"))
    st.check(
        "gate blocks calling the same customer again",
        not after.get("gate", {}).get("allowed", True),
        after.get("gate", {}).get("rule"),
    )
    code, stats = _req("GET", f"{api}/api/stats")
    st.check("dashboard stats respond", code == 200)

    return {
        "ok": st.ok,
        "llm": llm,
        "campaign_id": cid,
        "task_id": task["id"],
        "steps": st.results,
        "call": {k: v for k, v in call.items() if k not in ("timeline",)},
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--api", default="http://localhost:8106")
    ap.add_argument("--voice", default="http://localhost:8206")
    ap.add_argument("--web", default="http://localhost:3106")
    ap.add_argument("--gap-scale", type=float, default=2.0)
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--screenshot", help="save a mid-call screenshot of the live call page here")
    ap.add_argument("--out", default=str(ROOT / "data" / "e2e" / "last.json"))
    a = ap.parse_args()
    res = run(a.api, a.voice, a.web, a.gap_scale, not a.headed, Path(a.screenshot) if a.screenshot else None)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    passed = sum(r["ok"] for r in res["steps"])
    print(f"\n{'E2E PASS' if res['ok'] else 'E2E FAIL'}: {passed}/{len(res['steps'])} steps. Details: {out}")
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
