"""Download the free local speech models (about 260 MB) into ./models.

    faster-whisper base.en  (STT, ~140 MB)   from Hugging Face (Systran)
    Piper en_US-lessac-medium (agent voice) and en_US-ryan-medium (simulated customer), ~60 MB each

Idempotent: skips what is already there. Run from the repo root or anywhere:
    python scripts/download_models.py
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS = Path(os.getenv("MODELS_DIR", ROOT / "models"))


def main() -> int:
    from faster_whisper import download_model
    from piper_tts.download_voices import download_voice

    (MODELS / "piper").mkdir(parents=True, exist_ok=True)
    (MODELS / "whisper").mkdir(parents=True, exist_ok=True)
    for voice in ("en_US-lessac-medium", "en_US-ryan-medium"):
        if not (MODELS / "piper" / f"{voice}.onnx").exists():
            print(f"downloading Piper voice {voice} ...")
            download_voice(voice, MODELS / "piper")
    whisper = os.getenv("WHISPER_MODEL", "base.en")
    print(f"ensuring faster-whisper {whisper} ...")
    print(download_model(whisper, cache_dir=str(MODELS / "whisper")))
    print("models ready in", MODELS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
