#!/usr/bin/env python3
"""Extract body text as Markdown from a compiled ACL-format PDF.

Reads the PDF file and produces a cleaned Markdown version of the body text
(before the References section). Handles de-hyphenation, paragraph joining,
section/subsection heading detection, and filtering of figure/table artifacts.

ACL papers are single-column with embedded footnotes and figures.

Usage:
    uv run python acl_extract_markdown.py [pdf_path]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import fitz  # pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent
PDF_PATH = PROJECT_ROOT / "usenix-security_latex.pdf"
OUTPUT_DIR = PROJECT_ROOT / "output"

KNOWN_SECTIONS = [
    "Abstract",
    "Introduction",
    "Related Work",
    "Methodology",
    "Experiments",
    "Conclusion",
    "Acknowledgments",
    "Limitations",
    "Ethical Considerations",
]


def extract_body_text(pdf_path: Path) -> str:
    """Extract body text from ACL PDF using reading order, stopping at References."""
    doc = fitz.open(str(pdf_path))
    all_texts: list[str] = []

    for page in doc:
        text = page.get_text("text")
        for line in text.split("\n"):
            line = line.strip()
            if not line:
                continue
            # Skip page numbers
            if re.match(r"^\d+$", line):
                continue
            # Skip line numbers (3-digit)
            if re.match(r"^\d{3}$", line):
                continue
            all_texts.append(line)

    doc.close()
    full = "\n".join(all_texts)

    # Split at the last References heading
    matches = list(re.finditer(r"(?i)(?:^|\n)references\n", full, re.MULTILINE))
    if matches:
        m = matches[-1]
        return full[:m.start()].strip()

    print("WARNING: Could not find References section — using all text.")
    return full.strip()


def body_to_markdown(body_text: str) -> str:
    """Convert extracted body text to Markdown."""
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", body_text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    lines = text.split("\n")
    md: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        nonlocal buf
        if buf:
            para = " ".join(b.strip() for b in buf if b.strip()).strip()
            if para:
                md.append(para)
                md.append("")
            buf.clear()

    for i, line in enumerate(lines):
        s = line.strip()
        if not s:
            flush()
            continue

        if s in KNOWN_SECTIONS:
            flush()
            level = 2 if s in ("Abstract", "Acknowledgments", "Limitations") else 1
            md.append(f"{'#' * level} {s}")
            md.append("")
            continue

        if _is_line_artifact(s):
            flush()
            continue

        if _is_subsection(s, md):
            flush()
            md.append(f"### {s}")
            md.append("")
            continue

        buf.append(s)

    flush()
    return "\n".join(md)


def _is_line_artifact(line: str) -> bool:
    """Filter residual figure/table fragments."""
    if re.match(r"^\([a-z]\)", line):
        return True
    if line in ("Anonymous submission",):
        return True
    if re.match(r"^[\d.]+\s+[\d.]+$", line):
        return True
    return False


def _is_subsection(line: str, md_lines: list[str]) -> bool:
    """Heuristic subsection heading detection."""
    words = line.split()
    if not (2 <= len(words) <= 10):
        return False
    if not re.match(r"^[A-Z][A-Za-z\s\xe0-\xfc\-/&–—,\d]+$", line):
        return False
    if md_lines and md_lines[-1] != "":
        return False

    prose_starters = (
        r"^(The|This|These|Our|In\s|We\s|It\s|To\s|As\s|For\s|By\s|A\s|An\s|"
        r"All|Each|Both|Such|Its|Their|They|Not|Which|When|Where|With|Without|"
        r"From|After|Before|Since|Because|While|Although|Despite|Unless|If|"
        r"No\s|One|Two|Three|Four|Five|Six|Seven|Eight|Nine|Ten|"
        r"Figure|Table|See|Note|Thus|Hence|Therefore|Are|Is|Can|May|"
        r"However|Instead|Rather|Moreover|Furthermore|Finally|First|Second|"
        r"Question|Answer)\b"
    )
    if re.match(prose_starters, line):
        return False

    stops = {"a", "an", "the", "of", "in", "on", "at", "to", "for",
             "by", "with", "and", "or", "nor", "but", "as", "via", "is", "be"}
    content = [w for w in words if w.lower() not in stops]
    if not content:
        return False
    title_count = sum(1 for w in content if w[0].isupper())
    return title_count / len(content) >= 0.5


def main() -> None:
    pdf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else PDF_PATH
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print(f"Reading PDF: {pdf_path}")
    body_text = extract_body_text(pdf_path)
    print(f"  Body text: {len(body_text)} chars")

    print("Generating markdown...")
    body_md = body_to_markdown(body_text)

    out_path = OUTPUT_DIR / "body.md"
    out_path.write_text(body_md, encoding="utf-8")
    print(f"  Wrote: {out_path}")

    para_count = sum(1 for l in body_md.split("\n") if l and not l.startswith("#"))
    heading_count = sum(1 for l in body_md.split("\n") if l.startswith("#"))
    print(f"  {heading_count} headings, ~{para_count} paragraphs")
    print("\nDone.")


if __name__ == "__main__":
    main()
