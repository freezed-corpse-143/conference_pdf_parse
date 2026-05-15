#!/usr/bin/env python3
"""Extract body text as Markdown from the compiled AAAI PDF.

Reads only the PDF file and produces a cleaned Markdown version of the body text
(before the References section). Handles de-hyphenation, paragraph joining,
section/subsection heading detection, and filtering of figure/table artifacts.

Output file (written to output/):
    body.md – Body text in Markdown

Usage:
    uv run python scripts/extract_markdown.py [pdf_path]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import fitz  # pymupdf

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent
PDF_PATH = PROJECT_ROOT / "neurips_latex.pdf"
OUTPUT_DIR = PROJECT_ROOT / "output"

KNOWN_SECTIONS = [
    "Abstract",
    "Introduction",
    "Related Work",
    "Methodology",
    "Experiments",
    "Conclusion",
    "Acknowledgments",
]


# ===================================================================
# 1. PDF text extraction with artifact filtering
# ===================================================================


def extract_body_text(pdf_path: Path) -> str:
    """Extract body text from PDF, skipping figure/table regions.

    Uses spatial clustering to identify dense figure regions and excludes
    all blocks within them. Returns text up to the References heading.
    """
    doc = fitz.open(str(pdf_path))
    all_texts: list[str] = []

    for page in doc:
        blocks = page.get_text("blocks")
        blocks = [b for b in blocks if len(b[4].strip()) > 2]
        if not blocks:
            continue

        # Spatial clustering: find figure regions (dense clusters of small blocks)
        figure_regions = _find_figure_regions(blocks)

        # Keep only blocks outside figure regions
        filtered = []
        for b in blocks:
            if not _in_any_region(b, figure_regions):
                filtered.append(b)

        if not filtered:
            continue

        blocks = filtered
        x_centers = [(b[0] + b[2]) / 2 for b in blocks]
        x_span = max(x_centers) - min(x_centers)

        if x_span > 150:
            left = [b for b in blocks if (b[0] + b[2]) / 2 < 300]
            right = [b for b in blocks if (b[0] + b[2]) / 2 >= 300]
            left.sort(key=lambda b: b[1])
            right.sort(key=lambda b: b[1])
            for b in left:
                all_texts.append(b[4].strip())
            for b in right:
                all_texts.append(b[4].strip())
        else:
            blocks.sort(key=lambda b: b[1])
            for b in blocks:
                all_texts.append(b[4].strip())

    doc.close()

    full = "\n".join(all_texts)

    # Split at References
    m = re.search(r"(?i)(?:^|\n)references\n", full, re.MULTILINE)
    if not m:
        print("WARNING: Could not find References section — using all text.")
        return full.strip()

    return full[:m.start()].strip()


def _find_figure_regions(blocks) -> list[tuple[float, float, float, float]]:
    """Identify rectangular regions that contain figure/table elements.

    A region is a figure if it contains many small blocks packed closely
    together (high spatial density of text blocks).
    """
    # Step 1: identify candidate "small" blocks (< 3 words, or narrow)
    small_blocks = []
    for b in blocks:
        text = b[4].strip()
        words = text.split()
        bw = b[2] - b[0]
        if len(words) <= 3 and bw < 150:
            small_blocks.append(b)

    if len(small_blocks) < 4:
        return []  # Not enough small blocks on this page

    # Step 2: cluster small blocks by proximity
    # Use a simple grid-based approach: if blocks are within ~20pt of each other
    CLUSTER_GAP = 25
    clusters = []
    for b in small_blocks:
        placed = False
        for cluster in clusters:
            # Check if b is near any block in the cluster
            for cb in cluster:
                if _blocks_nearby(b, cb, CLUSTER_GAP):
                    cluster.append(b)
                    placed = True
                    break
            if placed:
                break
        if not placed:
            clusters.append([b])

    # Step 3: expand clusters to bounding rectangles
    regions = []
    for cluster in clusters:
        if len(cluster) < 4:
            continue
        x0 = min(b[0] for b in cluster) - 10
        y0 = min(b[1] for b in cluster) - 10
        x1 = max(b[2] for b in cluster) + 10
        y1 = max(b[3] for b in cluster) + 10
        regions.append((x0, y0, x1, y1))

    return regions


def _blocks_nearby(b1, b2, gap: float) -> bool:
    """Check if two blocks are spatially close."""
    # Expand b1 by gap in all directions
    bx0, by0 = b1[0] - gap, b1[1] - gap
    bx1, by1 = b1[2] + gap, b1[3] + gap
    # Check overlap with b2
    return not (bx1 < b2[0] or bx0 > b2[2] or by1 < b2[1] or by0 > b2[3])


def _in_any_region(block, regions) -> bool:
    """Check if a block's center falls within any region."""
    cx = (block[0] + block[2]) / 2
    cy = (block[1] + block[3]) / 2
    for rx0, ry0, rx1, ry1 in regions:
        if rx0 <= cx <= rx1 and ry0 <= cy <= ry1:
            return True
    return False


# ===================================================================
# 2. Markdown generation
# ===================================================================


def body_to_markdown(body_text: str) -> str:
    """Convert extracted body text to Markdown."""
    # De-hyphenate line-broken words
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

        # Known sections
        if s in KNOWN_SECTIONS:
            flush()
            level = 2 if s in ("Abstract", "Acknowledgments") else 1
            md.append(f"{'#' * level} {s}")
            md.append("")
            continue

        # Skip artifacts that made it through block filtering
        if _is_line_artifact(s):
            flush()
            continue

        # Subsection detection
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
    # Figure sub-captions
    if re.match(r"^\([a-z]\)", line):
        return True
    # Diagram callouts
    if re.match(r"^(High|Low|Barrier|Sync|Tokens|EOS|Gain|Cost)$", line):
        return True
    if re.match(r"^(Agent|Message)\s+[A-C]$", line):
        return True
    # Author / affiliation lines
    if line in ("Anonymous submission",):
        return True
    # Table data fragments
    if re.match(r"^[\d.]+\s+[\d.]+$", line):
        return True
    return False


def _is_subsection(line: str, md_lines: list[str]) -> bool:
    """Heuristic subsection heading detection."""
    words = line.split()
    if not (2 <= len(words) <= 10):
        return False
    # Allow letters, spaces, dashes, ampersands, slashes, &, etc.
    if not re.match(r"^[A-Z][A-Za-z\s\xe0-\xfc\-/&–—,\d]+$", line):
        return False
    # Must be preceded by blank line
    if md_lines and md_lines[-1] != "":
        return False
    # Exclude lines starting with common prose words
    prose_starters = (
        r"^(The|This|These|Our|In\s|We\s|It\s|To\s|As\s|For\s|By\s|A\s|An\s|"
        r"All|Each|Both|Such|Its|Their|They|Not|Which|When|Where|With|Without|"
        r"From|After|Before|Since|Because|While|Although|Despite|Unless|If|"
        r"No\s|One|Two|Three|Four|Five|Six|Seven|Eight|Nine|Ten|"
        r"Figure|Table|See|Note|Thus|Hence|Therefore|Are|Is|Can|May|"
        r"However|Instead|Rather|Moreover|Furthermore|Finally|First|Second|"
        r"Question|Answer|ImpatientMAD|MAD|S-MAD)\b"
    )
    if re.match(prose_starters, line):
        return False

    # Content words must be mostly title-case
    stops = {"a", "an", "the", "of", "in", "on", "at", "to", "for",
             "by", "with", "and", "or", "nor", "but", "as", "via", "is", "be"}
    content = [w for w in words if w.lower() not in stops]
    if not content:
        return False
    title_count = sum(1 for w in content if w[0].isupper())
    return title_count / len(content) >= 0.5


# ===================================================================
# Main
# ===================================================================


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

    # Quick stats
    para_count = sum(1 for l in body_md.split("\n") if l and not l.startswith("#"))
    heading_count = sum(1 for l in body_md.split("\n") if l.startswith("#"))
    print(f"  {heading_count} headings, ~{para_count} paragraphs")

    print("\nDone.")


if __name__ == "__main__":
    main()
