#!/usr/bin/env python3
"""Extract citations and bibliography from a compiled CVPR-format PDF.

CVPR uses numeric natbib citations: [1], [2,3], [1-5], [1,3,5].
Reference entries are numbered and follow IEEE format:
  [1] A. Author, B. Author, and C. Author, "Title," in Proceedings, year.

Output files (written to output/):
    citations.json  – citation occurrences with ref-index links
    references.json – structured bibliography entries

Usage:
    uv run python cvpr_extract_bib.py [pdf_path]
"""

from __future__ import annotations

import json
import re
import sys
from collections import OrderedDict
from pathlib import Path

import fitz  # pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_ROOT / "output"


def extract_pdf_text(pdf_path: Path) -> str:
    """Two-column aware text extraction from CVPR PDF."""
    doc = fitz.open(str(pdf_path))
    all_texts: list[str] = []

    for page in doc:
        blocks = page.get_text("blocks")
        blocks = [b for b in blocks if len(b[4].strip()) > 2]
        if not blocks:
            continue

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
    return "\n".join(all_texts)


def split_body_refs(full_text: str) -> tuple[str, str]:
    """Split at the References heading."""
    m = re.search(r"(?i)(?:^|\n)references\n", full_text, re.MULTILINE)
    if not m:
        raise SystemExit("ERROR: Could not find References section.")
    return full_text[:m.start()].strip(), full_text[m.start():].strip()


def clean_text(text: str) -> str:
    """De-hyphenate, collapse whitespace."""
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    text = text.replace("\n", " ")
    return re.sub(r" +", " ", text).strip()


def _get_last_name(full_name: str) -> str:
    """Extract last name from 'A. Last' or 'First Last'."""
    parts = full_name.strip().split()
    # Skip initials like "A." or "A.-B."
    for p in reversed(parts):
        if not re.match(r"^[A-Z]\.?$|^[A-Z]\.[A-Z]\.?$|^[A-Z]-[A-Z]\.?$", p):
            return p
    return parts[-1] if parts else ""


def parse_references(ref_text: str) -> list[dict]:
    """Parse CVPR-formatted numbered bibliography entries from PDF.

    CVPR uses ieeenat_fullname.bst which outputs full author names:
        [1] Author1, Author2, and Author3. Title text. In Venue, year.
        [2] A. Author, ... Title. Journal, vol. X, pp. Y-Z, year.
    """
    cleaned = clean_text(ref_text)
    cleaned = re.sub(r"^References\s+", "", cleaned)

    # Entry boundary: [number] at start
    ENTRY_START = re.compile(r"\[(\d+)\]\s+")

    matches = list(ENTRY_START.finditer(cleaned))
    entries: list[dict] = []

    for i, m in enumerate(matches):
        ref_num = int(m.group(1))
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(cleaned)
        raw = cleaned[start:end].strip()

        # Extract year: last 4-digit number in the entry
        year = ""
        year_matches = list(re.finditer(r"\b(\d{4})\b", raw))
        if year_matches:
            year = year_matches[-1].group(1)

        # Split authors from rest.
        # ACM format: "Authors. YYYY. Title. Venue."
        # CVPR/IEEE format: "Authors. Title. Venue, YYYY."
        # Try ACM-style ". YYYY. " separator first
        acm_m = re.search(r"\.\s+(\d{4})\.\s+", raw)
        cvpr_end = re.search(
            r"\.\s+(?=[a-z])"
            r"|\.\s+(?=(?:In\s|Proceedings|Journal|Conference|International|"
            r"European|Transactions|Advances|IEEE|ACM|CoRR|arXiv))",
            raw
        )

        author_text = ""
        after_authors = raw
        year = ""

        if acm_m:
            # ACM format: authors end at ". YYYY."
            author_text = raw[:acm_m.start()].strip().rstrip(".")
            year = acm_m.group(1)
            after_authors = raw[acm_m.end():].strip()
        elif cvpr_end:
            author_text = raw[:cvpr_end.start()].strip().rstrip(".")
            after_authors = raw[cvpr_end.start():].strip().lstrip(".")

        # Year: if not found via ACM pattern, use last 4-digit year
        if not year:
            year_matches = list(re.finditer(r"\b(\d{4})\b", raw))
            if year_matches:
                year = year_matches[-1].group(1)

        # Split authors
        raw_authors = re.split(r",\s+and\s+|,\s+(?=[A-Z])|\s+and\s+", author_text)
        authors = [a.strip().rstrip(",").rstrip(".") for a in raw_authors if a.strip()]

        first_surname = _get_last_name(authors[0]) if authors else ""

        # Title: first sentence of after_authors
        title = ""
        title_end = re.search(
            r"\.\s+(?:In\s|Proceedings|Journal|Conference|International|"
            r"European|Transactions|Advances|IEEE|ACM|CoRR|arXiv)",
            after_authors
        )
        if title_end:
            title = after_authors[:title_end.start()].strip()
        else:
            tm = re.match(r"(.+?)\.", after_authors)
            if tm:
                title = tm.group(1).strip()

        entries.append({
            "index": ref_num,
            "raw": raw[:300],
            "authors": authors,
            "first_author_surname": first_surname,
            "year": year,
            "title": title,
        })

    return entries


def extract_citations(body: str, ref_count: int) -> list[dict]:
    """Find all numeric citation brackets in body text.

    Matches: [1], [2,3], [1-5], [1,3,5], [1, 2, 3]
    """
    # Match bracketed numbers with optional spaces
    CITATION_RE = re.compile(r"\[((?:\d+(?:\s*[-–]\s*\d+)?\s*[,;]?\s*)+)\]")

    citations: list[dict] = []
    for m in CITATION_RE.finditer(body):
        raw = m.group(1)
        # Parse individual numbers and ranges
        ref_indices: list[int] = []
        # Split on commas
        parts = re.split(r"\s*[,;]\s*", raw)
        for part in parts:
            part = part.strip()
            range_m = re.match(r"(\d+)\s*[-–]\s*(\d+)", part)
            if range_m:
                lo, hi = int(range_m.group(1)), int(range_m.group(2))
                ref_indices.extend(range(lo, hi + 1))
            else:
                try:
                    ref_indices.append(int(part))
                except ValueError:
                    pass

        # Filter valid indices
        valid = [idx for idx in ref_indices if 1 <= idx <= ref_count]

        citations.append({
            "raw": f"[{raw}]",
            "ref_indices": valid,
            "position": m.start(),
        })

    return citations


def main() -> None:
    pdf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT_ROOT / "cvpr_latex.pdf"
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print(f"Reading PDF: {pdf_path}")
    full_text = extract_pdf_text(pdf_path)
    body_text, ref_text = split_body_refs(full_text)
    print(f"  Body: {len(body_text)} chars, References: {len(ref_text)} chars")

    print("Parsing references from PDF...")
    ref_entries = parse_references(ref_text)
    print(f"  {len(ref_entries)} reference entries parsed")

    if not ref_entries:
        print("  DEBUG: ref_text preview:")
        print(f"  {ref_text[:400]}")
        return

    for i, e in enumerate(ref_entries):
        print(f"  [{e['index']}] {e['first_author_surname']} ({e['year']}): {e['title'][:50]}...")

    print("Extracting citations from body text...")
    body_clean = clean_text(body_text)
    citations = extract_citations(body_clean, len(ref_entries))
    print(f"  {len(citations)} citation groups found")

    # Frequency
    cited_freq: OrderedDict[int, int] = OrderedDict()
    for c in citations:
        for idx in c["ref_indices"]:
            cited_freq[idx - 1] = cited_freq.get(idx - 1, 0) + 1  # zero-indexed

    unresolved = sum(1 for c in citations for idx in c["ref_indices"] if idx > len(ref_entries))
    if unresolved:
        print(f"  WARNING: {unresolved} citation(s) reference out of range")

    # Write citations.json
    (OUTPUT_DIR / "citations.json").write_text(
        json.dumps({
            "total_occurrences": len(citations),
            "unique_refs_cited": len(cited_freq),
            "occurrences": [
                {
                    "raw_text": c["raw"],
                    "ref_indices": c["ref_indices"],
                    "position": c["position"],
                }
                for c in citations
            ],
            "cited_ref_frequency": {str(k): v for k, v in cited_freq.items()},
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print("  Wrote: output/citations.json")

    # Write references.json
    (OUTPUT_DIR / "references.json").write_text(
        json.dumps({
            "total": len(ref_entries),
            "entries": [
                {
                    "index": e["index"],
                    "authors": e["authors"],
                    "year": e["year"],
                    "title": e["title"],
                    "raw": e["raw"][:300],
                }
                for e in ref_entries
            ],
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print("  Wrote: output/references.json")

    print(f"\nCited references ({len(cited_freq)} unique):")
    for ref_idx, count in sorted(cited_freq.items(), key=lambda x: -x[1]):
        entry = ref_entries[ref_idx]
        authors_str = entry.get("authors", [])
        short = f"{authors_str[0] if authors_str else '?'} ({entry['year']})"
        print(f"  {count:2d}x [{ref_idx + 1}] {short}")

    print("\nDone.")


if __name__ == "__main__":
    main()
