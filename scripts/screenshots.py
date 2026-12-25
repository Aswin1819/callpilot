"""Capture README screenshots of the running web UI (scripts/dev.ps1) into docs/images/.

    python scripts/screenshots.py [--web http://localhost:3106] [--call-id 1]

The live mid-call screenshot comes from `python -m callpilot.evals.e2e_local --screenshot ...`.
"""

from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "images"
CHROME = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]
DESKTOP = {"width": 1280, "height": 900}
MOBILE = {"width": 390, "height": 844}


def main() -> None:
    from playwright.sync_api import sync_playwright

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--web", default="http://localhost:3106")
    ap.add_argument("--call-id", type=int, default=1)
    ap.add_argument("--campaign-id", type=int, default=1)
    a = ap.parse_args()
    shots = [
        ("dashboard-light.png", "/", "light", DESKTOP),
        ("dashboard-dark.png", "/", "dark", DESKTOP),
        ("campaign-queue-light.png", f"/campaigns/{a.campaign_id}", "light", DESKTOP),
        ("call-review-light.png", f"/calls/{a.call_id}", "light", DESKTOP),
        ("compliance-dark.png", "/compliance", "dark", DESKTOP),
        ("live-call-mobile-dark.png", "/call/2?enforce_hours=false", "dark", MOBILE),
        ("call-review-mobile-light.png", f"/calls/{a.call_id}", "light", MOBILE),
    ]
    OUT.mkdir(parents=True, exist_ok=True)
    chrome = next((c for c in CHROME if Path(c).exists()), None)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chrome, headless=True)
        for name, path, scheme, viewport in shots:
            ctx = browser.new_context(
                viewport=viewport, color_scheme=scheme, device_scale_factor=1
            )
            page = ctx.new_page()
            page.goto(a.web + path, wait_until="networkidle")
            page.wait_for_timeout(800)
            page.screenshot(path=str(OUT / name))
            ctx.close()
            print("wrote", (OUT / name).relative_to(ROOT))
        browser.close()


if __name__ == "__main__":
    main()
