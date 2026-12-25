"""Build docs/guide/callpilot-guide.pdf from callpilot-guide.md.

Steps:
  1. Render diagrams/*.mmd to SVG with the Mermaid CLI (skipped when the CLI is missing
     and the SVG files already exist).
  2. Convert the Markdown to HTML, add a cover page and a table of contents.
  3. Print the HTML to PDF with headless Chrome (Playwright), with page numbers in the footer.
  4. Find the page of every heading with PyMuPDF, write the numbers into the
     table of contents, and print again.

Requirements (Python): markdown, playwright, pymupdf. No browser download: the script uses
an installed Chrome or Edge (set CHROME_PATH to override).
Requirements (diagrams only): Node.js, and `npm install --prefix .tools @mermaid-js/mermaid-cli@11`
with PUPPETEER_SKIP_DOWNLOAD=1.

Run:  python docs/guide/build.py
"""

from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import markdown
import pymupdf as fitz
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
SRC = HERE / "callpilot-guide.md"
OUT_HTML = HERE / "callpilot-guide.html"
OUT_PDF = HERE / "callpilot-guide.pdf"
DIAGRAMS = HERE / "diagrams"

CHROME_CANDIDATES = [
    os.environ.get("CHROME_PATH", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]


def find_chrome() -> str:
    for c in CHROME_CANDIDATES:
        if c and Path(c).exists():
            return c
    sys.exit("No Chrome or Edge found. Set CHROME_PATH.")


def render_diagrams(chrome: str) -> None:
    mmdc = (
        HERE
        / ".tools"
        / "node_modules"
        / ".bin"
        / ("mmdc.cmd" if os.name == "nt" else "mmdc")
    )
    sources = sorted(DIAGRAMS.glob("*.mmd"))
    if not mmdc.exists():
        missing = [s.name for s in sources if not s.with_suffix(".svg").exists()]
        if missing:
            sys.exit(
                f"Mermaid CLI not installed and these diagrams have no SVG: {missing}"
            )
        print("Mermaid CLI not found; using the existing SVG files.")
        return
    env = dict(os.environ, PUPPETEER_EXECUTABLE_PATH=chrome)
    for src in sources:
        out = src.with_suffix(".svg")
        newest = max(
            src.stat().st_mtime, (HERE / "mermaid-config.json").stat().st_mtime
        )
        if out.exists() and out.stat().st_mtime >= newest:
            continue
        print(f"render {src.name}")
        subprocess.run(
            [
                str(mmdc),
                "-i",
                str(src),
                "-o",
                str(out),
                "-c",
                str(HERE / "mermaid-config.json"),
                "-p",
                str(HERE / "puppeteer-config.json"),
                "-b",
                "white",
                "-q",
            ],
            check=True,
            env=env,
            shell=False,
        )


def split_front_matter(text: str) -> tuple[dict, str]:
    meta: dict[str, str] = {}
    if text.startswith("---"):
        _, fm, body = text.split("---", 2)
        for line in fm.strip().splitlines():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip()
        return meta, body
    return meta, text


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def figure_width(src: str) -> str:
    """Draw every diagram at the same scale (75%), so the text is the same size in all of them.
    Diagrams wider than the page shrink to fit (max-width: 100%)."""
    m = re.search(
        r'viewBox="[-\d.]+ [-\d.]+ ([\d.]+) ', (HERE / src).read_text(encoding="utf-8")
    )
    return f"{float(m.group(1)) * 0.75:.0f}px" if m else "100%"


def body_html(md_text: str) -> tuple[str, list[tuple[int, str, str]]]:
    """Return HTML and a list of (level, text, id) for h1/h2."""
    headings: list[tuple[int, str, str]] = []

    def add_ids(m: re.Match) -> str:
        level, text = len(m.group(1)), m.group(2).strip()
        hid = slug(text)
        headings.append((level, text.replace("`", ""), hid))
        return f"{m.group(1)} {text} {{#{hid}}}"

    md_text = re.sub(r"^(#{1,2}) (.+)$", add_ids, md_text, flags=re.MULTILINE)
    h = markdown.markdown(md_text, extensions=["tables", "fenced_code", "attr_list"])
    # Each image becomes a figure with its alt text as the caption.
    h = re.sub(
        r'<p><img alt="([^"]*)" src="([^"]+)"\s*/?></p>',
        lambda m: (
            f'<figure><img src="{m.group(2)}" alt="{m.group(1)}"'
            f' style="width:{figure_width(m.group(2))}">'
            f"<figcaption>{m.group(1)}</figcaption></figure>"
        ),
        h,
    )
    return h, headings


CSS = """
@page { size: A4; margin: 18mm 18mm 20mm 18mm; }
* { box-sizing: border-box; }
html { font-family: "Segoe UI", "Helvetica Neue", Arial, sans-serif; font-size: 10.5pt;
       color: #1f2328; line-height: 1.5; }
body { margin: 0; }
h1 { font-size: 20pt; color: #0b3d5c; margin: 0 0 10pt; padding-bottom: 4pt;
     border-bottom: 2px solid #0b3d5c; break-before: page; }
h2 { font-size: 13.5pt; color: #0b3d5c; margin: 16pt 0 6pt; break-after: avoid; }
h1 + p, h2 + p { margin-top: 4pt; }
p, li { orphans: 3; widows: 3; }
ul { padding-left: 18pt; }
li { margin: 2pt 0; }
code { font-family: Consolas, "Cascadia Mono", monospace; font-size: 9pt;
       background: #f2f4f7; padding: 0 3px; border-radius: 3px; }
pre { background: #f2f4f7; border: 1px solid #d8dee4; border-radius: 4px; padding: 8pt 10pt;
      white-space: pre-wrap; break-inside: avoid; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 10pt; font-size: 9.3pt;
        break-inside: auto; }
tr { break-inside: avoid; }
th, td { border: 1px solid #d0d7de; padding: 4pt 6pt; text-align: left; vertical-align: top; }
th { background: #e8f0f6; }
figure { margin: 10pt 0 14pt; text-align: center; break-inside: avoid; }
figure img { max-width: 100%; max-height: 165mm; object-fit: contain; }
figcaption { font-size: 9pt; color: #57606a; margin-top: 4pt; font-style: italic; }
em { color: #444; }

.cover { height: 255mm; display: flex; flex-direction: column; justify-content: center;
         padding: 0 6mm; }
.cover .kicker { font-size: 11pt; letter-spacing: 2px; text-transform: uppercase; color: #57606a; }
.cover h1.title { font-size: 40pt; border: none; break-before: avoid; margin: 6pt 0 10pt; }
.cover .subtitle { font-size: 15pt; color: #333; max-width: 140mm; }
.cover .bar { width: 60mm; height: 6px; background: #0b3d5c; margin: 18pt 0; }
.cover .note { font-size: 10pt; color: #57606a; margin-top: 40mm; max-width: 150mm; }

.toc { break-before: page; }
.toc h1 { break-before: avoid; }
.toc ol { list-style: none; padding: 0; margin: 0; }
.toc li { display: flex; align-items: baseline; margin: 0; }
.toc li.l1 { font-weight: 600; margin-top: 7pt; }
.toc li.l2 { padding-left: 16pt; font-size: 9.8pt; color: #333; }
.toc li .t { white-space: nowrap; }
.toc li .dots { flex: 1; border-bottom: 1px dotted #9aa4ae; margin: 0 4pt; transform: translateY(-3pt); }
.toc li .p { min-width: 16pt; text-align: right; }
.toc a { color: inherit; text-decoration: none; }
"""

FOOTER = (
    '<div style="width:100%;font-size:8pt;color:#6b7280;font-family:Segoe UI,Arial,sans-serif;'
    'padding:0 18mm;display:flex;justify-content:space-between;">'
    "<span>CallPilot: a learning guide</span>"
    '<span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>'
)


def page_html(meta: dict, body: str, headings: list, pages: dict[str, int]) -> str:
    items = []
    for level, text, hid in headings:
        p = pages.get(hid, "")
        items.append(
            f'<li class="l{level}"><a href="#{hid}"><span class="t">{html.escape(text)}</span></a>'
            f'<span class="dots"></span><span class="p">{p}</span></li>'
        )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(meta.get("title", "Guide"))}</title>
<style>{CSS}</style></head><body>
<section class="cover">
  <div class="kicker">Learning guide</div>
  <h1 class="title">{html.escape(meta.get("title", ""))}</h1>
  <div class="bar"></div>
  <div class="subtitle">{html.escape(meta.get("subtitle", ""))}</div>
  <div class="note">Covers the code in this repository: the voice pipeline, the agent,
  the compliance guardrails, the evals, and how to talk about it in an interview.
  All customers and phone numbers in it are fake. CallPilot never places real calls.</div>
</section>
<section class="toc"><h1>Contents</h1><ol>{"".join(items)}</ol></section>
<main>{body}</main>
</body></html>"""


def print_pdf(chrome: str, html_text: str) -> None:
    OUT_HTML.write_text(html_text, encoding="utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        page.goto(OUT_HTML.as_uri(), wait_until="networkidle")
        page.pdf(
            path=str(OUT_PDF),
            format="A4",
            print_background=True,
            display_header_footer=True,
            header_template="<span></span>",
            footer_template=FOOTER,
            margin={"top": "18mm", "bottom": "20mm", "left": "18mm", "right": "18mm"},
        )
        browser.close()


def heading_pages(headings: list) -> dict[str, int]:
    """Find the first page (after the contents) whose text starts a line with each heading."""
    doc = fitz.open(OUT_PDF)
    texts = [doc[i].get_text() for i in range(len(doc))]
    doc.close()
    norm = [re.sub(r"\s+", "", t) for t in texts]
    # Skip the cover and the contents: the contents end on the page that lists the last heading.
    last = re.sub(r"\s+", "", headings[-1][1])
    toc_end = next(i for i in range(1, len(norm)) if last in norm[i])
    pages: dict[str, int] = {}
    start = toc_end + 1
    for _, text, hid in headings:
        needle = re.sub(r"\s+", "", text)
        for i in range(start, len(norm)):
            if needle in norm[i]:
                pages[hid] = i + 1
                start = i
                break
        else:
            print(f"warning: heading not found in PDF: {text}")
    return pages


def main() -> None:
    chrome = find_chrome()
    render_diagrams(chrome)
    meta, md_text = split_front_matter(SRC.read_text(encoding="utf-8"))
    body, headings = body_html(md_text)

    # Pass 1: placeholder page numbers (same width, so the layout does not move).
    print_pdf(chrome, page_html(meta, body, headings, {h[2]: "00" for h in headings}))
    pages = heading_pages(headings)
    # Pass 2: real page numbers.
    print_pdf(chrome, page_html(meta, body, headings, pages))
    if heading_pages(headings) != pages:
        print("warning: page numbers moved between passes")

    n = len(fitz.open(OUT_PDF))
    print(f"wrote {OUT_PDF} ({n} pages)")
    if "--keep-html" not in sys.argv:
        OUT_HTML.unlink(missing_ok=True)
    cache = HERE / "__pycache__"
    if cache.exists():
        shutil.rmtree(cache)


if __name__ == "__main__":
    main()
