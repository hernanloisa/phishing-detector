"""Builds docs/tfi/informe.pdf from docs/tfi/informe.md (TFI stage 12).

pandoc turns the Markdown into one self-contained HTML page (images embedded,
numbered sections, table of contents) and headless Chromium prints it to PDF
with page numbers. Nothing to install by hand beyond uv:

  make phishing-informe

The first time, Chromium has to be downloaded once:

  uv run --with playwright==1.63.0 playwright install chromium
"""
from __future__ import annotations

import sys
from pathlib import Path

import pypandoc
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs" / "tfi" / "informe.md"
TARGET = ROOT / "docs" / "tfi" / "informe.pdf"
HTML = ROOT / "docs" / "tfi" / "informe.html"

CSS = """
@page { size: A4; margin: 22mm 20mm 20mm 20mm; }
html { font-size: 10.5pt; }
body { font-family: "DejaVu Serif", "Liberation Serif", Georgia, serif; line-height: 1.45;
       color: #1a1a1a; max-width: none; margin: 0; padding: 0; }
h1, h2, h3, #TOC, header { font-family: "DejaVu Sans", "Liberation Sans", Arial, sans-serif; }
h1 { font-size: 1.55rem; margin: 0 0 .6rem; padding-bottom: .25rem; border-bottom: 2px solid #3b5b8c;
     color: #23395d; break-before: page; }
h2 { font-size: 1.2rem; margin: 1.2rem 0 .4rem; color: #23395d; break-after: avoid; }
h3 { font-size: 1.05rem; margin: 1rem 0 .3rem; break-after: avoid; }
p, li { text-align: justify; hyphens: auto; }
code { font-family: "DejaVu Sans Mono", "Liberation Mono", monospace; font-size: .86em;
       background: #f1f3f6; padding: 0 .2em; border-radius: 3px; }
table { border-collapse: collapse; width: 100%; margin: .6rem 0 1rem; font-size: .88rem;
        break-inside: avoid; }
th, td { border: 1px solid #c9d1dc; padding: .3rem .45rem; vertical-align: top; text-align: left; }
th { background: #e8edf4; }
tr:nth-child(even) td { background: #fafbfc; }
figure { margin: .8rem 0 1.1rem; text-align: center; break-inside: avoid; }
figure img { max-width: 100%; max-height: 200mm; border: 1px solid #d5dbe3; }
figcaption { font-size: .85rem; color: #555; margin-top: .3rem; font-style: italic; }
a { color: #2a5599; text-decoration: none; word-break: break-all; }
header#title-block-header { text-align: center; padding-top: 70mm; break-after: page; }
header .title { font-size: 2rem; color: #23395d; border: none; margin-bottom: .8rem; break-before: avoid; }
header .subtitle { font-size: 1.15rem; color: #444; margin-bottom: 3rem; }
header .author { font-size: 1.2rem; margin-bottom: .3rem; }
header .date { font-size: 1rem; color: #555; }
nav#TOC { break-after: page; }
nav#TOC ul { list-style: none; padding-left: 1.1rem; }
nav#TOC > ul { padding-left: 0; }
nav#TOC li { text-align: left; margin: .15rem 0; }
nav#TOC a { color: #1a1a1a; }
.header-section-number { color: #3b5b8c; margin-right: .4em; }
pre { font-family: "DejaVu Sans Mono", "Liberation Mono", monospace; font-size: .78rem;
      background: #f4f6f9; border: 1px solid #dde3ea; border-radius: 4px; padding: .5rem .7rem;
      white-space: pre-wrap; word-break: break-word; break-inside: avoid; line-height: 1.35; }
pre code { background: none; padding: 0; font-size: inherit; }
"""


def build_html() -> None:
    css_file = HTML.with_suffix(".css")
    css_file.write_text(CSS, encoding="utf-8")
    try:
        pypandoc.convert_file(
            str(SOURCE), "html5", outputfile=str(HTML),
            extra_args=[
                "--standalone", "--embed-resources", f"--css={css_file}",
                "--toc", "--toc-depth=2", "--number-sections",
                f"--resource-path={SOURCE.parent}",
                "--metadata=toc-title:Índice",
            ],
        )
    finally:
        css_file.unlink(missing_ok=True)


def print_pdf() -> None:
    footer = ('<div style="width:100%;font-size:8px;color:#777;padding:0 20mm;'
              'font-family:Arial,sans-serif;display:flex;justify-content:space-between">'
              '<span>Detector de dominios de phishing — TFI</span>'
              '<span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>')
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(HTML.as_uri(), wait_until="load")
        page.pdf(path=str(TARGET), format="A4", print_background=True,
                 display_header_footer=True, header_template="<div></div>", footer_template=footer,
                 margin={"top": "22mm", "bottom": "20mm", "left": "20mm", "right": "20mm"})
        browser.close()


def main() -> None:
    if not SOURCE.exists():
        sys.exit(f"not found: {SOURCE}")
    build_html()
    try:
        print_pdf()
    finally:
        HTML.unlink(missing_ok=True)
    print(f"{TARGET.relative_to(ROOT)}: {TARGET.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
