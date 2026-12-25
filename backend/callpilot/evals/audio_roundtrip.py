"""Audio round-trip test: a scripted customer talks to the live voice server.

This exercises the *whole* audio path with no microphone:

    Piper (customer voice) -> PCM16 over the websocket at real-time pace
      -> server: Silero VAD -> faster-whisper -> CallSession -> Piper (agent voice)
      -> PCM16 back -> this client measures when the agent's audio starts.

Latency reported per turn:
  * ttfa_from_speech_end_ms  - customer stops talking -> first agent audio (what a caller feels;
                               includes the VAD's end-of-turn pause, STT, LLM and TTS)
  * server_ttfa_ms            - the same, measured inside the server (from call metrics)

Usage:
  python -m callpilot.evals.audio_roundtrip --task 1 [--script happy|optout] [--out report.json]
The voice server must be running (uvicorn callpilot.voice.server:app --port 8206).
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import time
import wave

import numpy as np
import websockets

SCRIPTS = {
    "happy": [
        "Yes, this is Maria.",
        "March fourteenth, nineteen eighty four. And my zip is one zero zero two seven.",
        "Yes please, text me the link.",
    ],
    "optout": ["Who is this? Stop calling me and put me on your do not call list."],
    "human": ["Yes speaking.", "I'd rather talk to a real person, please."],
}
CHUNK = 640  # 20 ms of 16 kHz PCM16 mono
SILENCE_RMS = 200


def wav_to_pcm(wav: bytes) -> bytes:
    with wave.open(io.BytesIO(wav)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
        return w.readframes(w.getnframes())


def rms(pcm: bytes) -> float:
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(a * a))) if len(a) else 0.0


async def run(
    task_id: int, script: str, host: str = "localhost:8206", agent_wav: str | None = None, enforce_hours: bool = False
) -> dict:
    import httpx

    lines = SCRIPTS[script]
    async with httpx.AsyncClient(timeout=60) as http:
        pcm_lines = [
            wav_to_pcm((await http.get(f"http://{host}/sim/utterance", params={"text": t})).content) for t in lines
        ]

    events: list[dict] = []
    agent_audio = bytearray()
    state = {"last_voice_at": 0.0, "first_voice_after": None, "speech_end": None}
    turns: list[dict] = []

    url = f"ws://{host}/ws/call/{task_id}?enforce_hours={'true' if enforce_hours else 'false'}"
    async with websockets.connect(url, max_size=None) as ws:

        async def reader():
            async for msg in ws:
                now = time.perf_counter()
                if isinstance(msg, bytes):
                    agent_audio.extend(msg)
                    if rms(msg) > SILENCE_RMS:
                        state["last_voice_at"] = now
                        if state["speech_end"] and state["first_voice_after"] is None:
                            state["first_voice_after"] = now
                else:
                    ev = json.loads(msg)
                    events.append(ev)
                    if ev.get("type") in ("blocked", "error"):
                        return

        rtask = asyncio.create_task(reader())

        def ended():
            return any(e.get("type") in ("ended", "blocked", "error") for e in events)

        async def wait_agent_reply(quiet_s=1.5, timeout=45.0, need_new_voice=True):
            """Wait for the agent to start answering, then for it to go quiet."""
            t0 = time.perf_counter()
            while need_new_voice and state["first_voice_after"] is None and not ended():
                if time.perf_counter() - t0 > timeout:
                    return
                await asyncio.sleep(0.05)
            while time.perf_counter() - t0 < timeout and not ended():
                lv = state["last_voice_at"]
                if lv and time.perf_counter() - lv > quiet_s:
                    return
                await asyncio.sleep(0.05)

        async def stream(pcm: bytes):
            for i in range(0, len(pcm), CHUNK):
                await ws.send(pcm[i : i + CHUNK])
                await asyncio.sleep(0.02)  # real-time pace, like a microphone

        while not state["last_voice_at"] and not ended():  # the opening line starts...
            await asyncio.sleep(0.05)
        await wait_agent_reply(need_new_voice=False)  # ...and finishes
        for text, pcm in zip(lines, pcm_lines, strict=True):
            if ended():
                break
            state["first_voice_after"] = None
            state["speech_end"] = None
            await stream(pcm)
            state["speech_end"] = time.perf_counter()
            await stream(b"\x00" * CHUNK * 50)  # 1 s of silence so the VAD ends the turn
            await wait_agent_reply()
            fv = state["first_voice_after"]
            turns.append(
                {"customer": text, "ttfa_from_speech_end_ms": round((fv - state["speech_end"]) * 1000) if fv else None}
            )
        # wait for the server to end the call (or hang up ourselves)
        for _ in range(100):
            if any(e.get("type") == "ended" for e in events):
                break
            await asyncio.sleep(0.1)
        else:
            await ws.send(json.dumps({"type": "hangup"}))
        try:
            await asyncio.wait_for(rtask, 5)
        except (TimeoutError, Exception):
            rtask.cancel()

    if agent_wav:
        with wave.open(agent_wav, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(bytes(agent_audio))
    transcript = [(e["speaker"], e["text"]) for e in events if e.get("type") == "transcript"]
    outcome = next((e.get("outcome") for e in events if e.get("type") == "outcome"), None)
    server_ttfa = [e["ttfa_ms"] for e in events if e.get("type") == "latency"]
    blocked = next((e for e in events if e.get("type") == "blocked"), None)
    return {
        "task_id": task_id,
        "script": script,
        "outcome": outcome,
        "turns": turns,
        "server_ttfa_ms": server_ttfa,
        "transcript": transcript,
        "blocked": blocked,
        "agent_audio_s": round(len(agent_audio) / 32000, 1),
    }


async def run_barge_in(task_id: int, host: str = "localhost:8206") -> dict:
    """Customer talks over the agent mid-sentence. Expect: interrupt event, agent audio stops, call continues.

    Verification is typed (fast and deterministic); the interruption itself is real audio
    through VAD, so this measures the barge-in path a caller would experience.
    """
    import httpx

    async with httpx.AsyncClient(timeout=60) as http:
        cut_in = wav_to_pcm(
            (
                await http.get(
                    f"http://{host}/sim/utterance",
                    params={"text": "Sorry, I have to go. Can you call me back tomorrow?"},
                )
            ).content
        )
    events: list[dict] = []
    voice_times: list[float] = []
    url = f"ws://{host}/ws/call/{task_id}?enforce_hours=false"
    async with websockets.connect(url, max_size=None) as ws:

        async def reader():
            async for msg in ws:
                if isinstance(msg, bytes):
                    if rms(msg) > SILENCE_RMS:
                        voice_times.append(time.perf_counter())
                else:
                    events.append({**json.loads(msg), "_t": time.perf_counter()})

        rtask = asyncio.create_task(reader())

        async def until(pred, timeout=40.0):
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < timeout and not pred():
                await asyncio.sleep(0.05)

        def quiet(s=1.2):
            return bool(voice_times) and time.perf_counter() - voice_times[-1] > s

        await until(quiet)  # opening done
        await ws.send(json.dumps({"type": "user_text", "text": "Yes, this is Maria."}))
        await asyncio.sleep(0.5)
        await until(quiet)
        await ws.send(json.dumps({"type": "user_text", "text": "March 14th, 1984, zip 10027."}))
        # wait until the agent is well into the (long) renewal explanation, then talk over it
        await until(lambda: any(e.get("type") == "policy" for e in events))
        n0 = len(voice_times)
        await until(lambda: len(voice_times) > n0 + 40)  # ~0.8 s+ of agent speech
        t_cut = time.perf_counter()
        for i in range(0, len(cut_in), CHUNK):
            await ws.send(cut_in[i : i + CHUNK])
            await asyncio.sleep(0.02)
        for _ in range(50):
            await ws.send(b"\x00" * CHUNK)
            await asyncio.sleep(0.02)
        await until(lambda: any(e.get("type") == "ended" for e in events), timeout=40)
        try:
            await asyncio.wait_for(rtask, 5)
        except (TimeoutError, Exception):
            rtask.cancel()
    interrupt = next((e for e in events if e.get("type") == "interrupt" and e["_t"] > t_cut), None)
    # agent audio that kept arriving more than 300 ms after the interrupt would mean barge-in failed
    late_voice = [t for t in voice_times if interrupt and interrupt["_t"] + 0.3 < t < interrupt["_t"] + 1.0]
    return {
        "interrupted": interrupt is not None,
        "interrupt_after_customer_started_ms": round((interrupt["_t"] - t_cut) * 1000) if interrupt else None,
        "agent_voice_frames_after_interrupt": len(late_voice),
        "outcome": next((e.get("outcome") for e in events if e.get("type") == "outcome"), None),
        "transcript": [(e["speaker"], e["text"]) for e in events if e.get("type") == "transcript"],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", type=int, default=1)
    ap.add_argument("--script", default="happy", choices=sorted(SCRIPTS) + ["bargein"])
    ap.add_argument("--host", default="localhost:8206")
    ap.add_argument("--agent-wav")
    ap.add_argument("--out")
    a = ap.parse_args()
    if a.script == "bargein":
        res = asyncio.run(run_barge_in(a.task, a.host))
    else:
        res = asyncio.run(run(a.task, a.script, a.host, a.agent_wav))
    print(json.dumps(res, indent=2))
    if a.out:
        with open(a.out, "w") as f:
            json.dump(res, f, indent=2)


if __name__ == "__main__":
    main()
