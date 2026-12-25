"""End-to-end test of the browser call page in microphone mode, with no human.

Chrome is started with a fake microphone that plays a WAV file we synthesize
(the simulated customer's voice, Piper "ryan"). So the whole real path runs:
Chrome getUserMedia (with echo cancellation, noise suppression and gain
control) -> AudioWorklet -> websocket -> VAD -> Whisper -> agent -> Piper ->
browser playback. One customer line is timed to land while the agent is
speaking, to test barge-in.

The timeline is open loop: Chrome plays the file from the moment the
microphone opens, whatever the agent does. The gaps are generous; use
--gap-scale to stretch them for a slower LLM.

Needs the three dev servers running (scripts/dev.ps1) and an installed
Chrome or Edge. It never dials a phone.

    python -m callpilot.evals.browser_mic --task 1 --out ../evals/browser_mic.json
"""

from __future__ import annotations

import argparse
import io
import json
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

from ..voice.server import synth_customer_wav

CHROME = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]

RATE = 48000

# (seconds after the microphone opens, what the customer says, why)
# The agent's opening (AI disclosure + recording notice + "am I speaking with...")
# takes about 10 s and cannot be interrupted.
SCRIPT = [
    (13.0, "Yes, this is Maria.", "answer the identity question"),
    (25.0, "March fourteenth, nineteen eighty four. And my zip is one zero zero two seven.", "verify"),
    # Lands about 5 s after the verification answer ends: the agent is then
    # in the middle of explaining the renewal, so this is a barge-in.
    (None, "Sorry, can you just text me the link?", "barge-in while the agent explains"),
]
BARGE_DELAY_S = 5.0
TAIL_S = 25.0


def _pcm(text: str) -> np.ndarray:
    with wave.open(io.BytesIO(synth_customer_wav(text, rate=RATE))) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def build_wav(path: Path, gap_scale: float = 1.0) -> list[dict]:
    """Write the customer track and return the timeline (start/end seconds of each line)."""
    pieces: list[tuple[float, np.ndarray]] = []
    timeline = []
    prev_end = 0.0
    for start, text, why in SCRIPT:
        audio = _pcm(text)
        if start is None:
            start = prev_end + BARGE_DELAY_S * gap_scale
        else:
            start *= gap_scale
            start = max(start, prev_end + 1.0)
        end = start + len(audio) / RATE
        pieces.append((start, audio))
        timeline.append({"start_s": round(start, 2), "end_s": round(end, 2), "text": text, "why": why})
        prev_end = end
    total = np.zeros(int((prev_end + TAIL_S) * RATE), dtype=np.int16)
    for start, audio in pieces:
        i = int(start * RATE)
        total[i : i + len(audio)] = audio
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(total.tobytes())
    return timeline


def _get(url: str):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read())


def run(
    task_id: int,
    web: str,
    api: str,
    gap_scale: float,
    headless: bool,
    wav_dir: Path,
    screenshot: Path | None = None,
) -> dict:
    from playwright.sync_api import sync_playwright

    chrome = next((c for c in CHROME if Path(c).exists()), None)
    if not chrome:
        raise SystemExit("No Chrome or Edge found.")
    wav_dir.mkdir(parents=True, exist_ok=True)
    wav = wav_dir / "customer_mic.wav"
    timeline = build_wav(wav, gap_scale)
    before = _get(f"{api}/api/calls?limit=1")
    last_id = before[0]["id"] if before else 0

    args = [
        "--use-fake-ui-for-media-stream",  # auto-allow the mic prompt
        "--use-fake-device-for-media-stream",  # fake devices instead of real ones
        f"--use-file-for-fake-audio-capture={wav}%noloop",
        "--autoplay-policy=no-user-gesture-required",
    ]
    t0 = time.time()
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chrome, headless=headless, args=args)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(f"{web}/call/{task_id}?enforce_hours=false", wait_until="networkidle")
        page.get_by_role("tab", name="Microphone").click()
        page.get_by_role("button", name="Start call").click()
        call = None
        deadline = time.time() + timeline[-1]["end_s"] + 60 * gap_scale
        shot_at = t0 + timeline[-1]["start_s"] - 1  # mid-call, just before the barge-in line
        while time.time() < deadline:
            time.sleep(2)
            if screenshot and time.time() >= shot_at:
                screenshot.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(screenshot))
                screenshot = None
            rows = _get(f"{api}/api/calls?limit=1")
            if rows and rows[0]["id"] > last_id and rows[0]["state"] == "ended":
                call = rows[0]
                break
        page_text = page.inner_text("main")[:1500] if not call else ""
        browser.close()
    if not call:
        return {"ok": False, "error": "call did not end in time", "page": page_text, "timeline": timeline}
    detail = _get(f"{api}/api/calls/{call['id']}")
    m = detail.get("metrics", {})
    return {
        "ok": True,
        "call_id": call["id"],
        "wall_s": round(time.time() - t0, 1),
        "outcome": detail["outcome"],
        "verified": detail["verified"],
        "violations": detail["violations"],
        "interruptions": m.get("interruptions"),
        "llm": m.get("llm"),
        "ttfa_ms": m.get("ttfa_ms"),
        "ttfa_p50_ms": m.get("ttfa_p50_ms"),
        "ttfa_p95_ms": m.get("ttfa_p95_ms"),
        "stt_ms": m.get("stt_ms"),
        "llm_first_sentence_ms": m.get("llm_first_sentence_ms"),
        "turns": [(t["speaker"], t["text"], t["interrupted"]) for t in detail["turns"]],
        "follow_ups": detail["follow_ups"],
        "timeline": timeline,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--task", type=int, default=1)
    ap.add_argument("--web", default="http://localhost:3106")
    ap.add_argument("--api", default="http://localhost:8106")
    ap.add_argument("--gap-scale", type=float, default=1.0)
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--screenshot", help="save a mid-call screenshot of the page here")
    ap.add_argument("--wav-dir", default=str(Path(__file__).resolve().parents[3] / "data" / "browser_mic"))
    ap.add_argument("--out")
    a = ap.parse_args()
    res = run(
        a.task, a.web, a.api, a.gap_scale, not a.headed, Path(a.wav_dir), Path(a.screenshot) if a.screenshot else None
    )
    text = json.dumps(res, indent=2)
    print(text)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
