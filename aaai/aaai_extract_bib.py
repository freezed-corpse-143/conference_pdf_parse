#!/usr/bin/env python3
"""Extract citations and bibliography purely from the compiled AAAI PDF.

Reads only the PDF file (no .bib / .tex access). The pipeline:
1. Extract text from PDF (two-column aware).
2. Split body text from the References section.
3. Parse each formatted reference entry to extract authors, year, title, venue.
4. Build a citation-key map from the parsed references (with disambiguation suffixes).
5. Find all natbib author-year citation groups in the body and link to references.

Output files (written to output/):
    citations.json  – citation occurrences with ref-index links and frequency
    references.json – structured bibliography entries parsed from the PDF

Usage:
    uv run python scripts/extract_bib.py [pdf_path]
"""

from __future__ import annotations

import json
import re
import sys
from collections import OrderedDict
from pathlib import Path

import fitz  # pymupdf

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_ROOT / "output"


# ===================================================================
# 1. PDF text extraction (two-column aware)
# ===================================================================


def extract_pdf_text(pdf_path: Path) -> str:
    """Extract text from PDF, separating two-column pages left-then-right."""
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
    """Return (body_text, ref_text) split at the References heading."""
    m = re.search(r"(?i)(?:^|\n)references\n", full_text, re.MULTILINE)
    if not m:
        raise SystemExit("ERROR: Could not find References section in PDF text.")
    return full_text[:m.start()].strip(), full_text[m.start():].strip()


# ===================================================================
# 2. Text cleaning
# ===================================================================


def clean_text(text: str) -> str:
    """De-hyphenate line-broken words, collapse whitespace."""
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    text = text.replace("\n", " ")
    return re.sub(r" +", " ", text).strip()


# ===================================================================
# 3. Parse reference entries from PDF References section
# ===================================================================


def _parse_author_surname(author_str: str) -> str:
    """Extract surname from a formatted author string like 'Liu, T.' or 'Berg-Kirkpatrick, T.'"""
    a = author_str.strip()
    if "," in a:
        return a.split(",")[0].strip()
    return a.split()[-1].strip()


def parse_references(ref_text: str) -> list[dict]:
    """Parse formatted bibliography entries from the PDF References section.

    Each entry in the PDF starts with:
        Author1, I.; Author2, I.; ... Year. Title. Venue details.

    Returns list of dicts with keys: authors, year, title, first_author_surname, raw
    """
    cleaned = clean_text(ref_text)
    cleaned = re.sub(r"^References\s+", "", cleaned)

    # Entry boundary: "Surname, I.", "Surname, I.-I.", "Surname, I. I."
    # Matches: "Cao, W.", "Chan, C.-M.", "Berg-Kirkpatrick, T.", "Al-Onaizan, Y."
    ENTRY_START = (
        r"(?:^|(?<=\.\s))"
        r"([A-Z][a-z\xe0-\xfc\-']+(?:[ \-][A-Z][a-z\xe0-\xfc\-']+)*, "
        r"[A-Z](?:\.[\-–]?[A-Z])*\.[,;\s])"
    )

    starts = list(re.finditer(ENTRY_START, cleaned))
    entries: list[dict] = []

    for i, m in enumerate(starts):
        start = m.start()
        end = starts[i + 1].start() if i + 1 < len(starts) else len(cleaned)
        raw = cleaned[start:end].strip()

        # Parse authors: everything before the first occurrence of " Year. "
        year_m = re.search(r"\b(\d{4}[a-z]?)\.\s", raw)
        year = year_m.group(1) if year_m else ""

        # Authors are the text before " Year."
        author_text = ""
        if year_m:
            pre_year = raw[:year_m.start()]
            # Authors end at the period before the year
            # Pattern: "Author1, I.; Author2, I.; and Author3, I."
            author_m = re.match(
                r"(.+?(?:[A-Z]\.[A-Z]?\.|(?<!\.[A-Z])\.))$", pre_year
            )
            if author_m:
                author_text = author_m.group(1).strip().rstrip(".")
            else:
                author_text = pre_year.strip().rstrip(".")

        # Extract individual author names
        # Split on "; " or " and " to get individual authors
        raw_authors = re.split(r";\s*|\s+and\s+", author_text)
        authors = [a.strip().rstrip(",").rstrip(".") for a in raw_authors if a.strip()]

        # First-author surname for citation mapping
        first_surname = _parse_author_surname(authors[0]) if authors else ""

        # Title: between "Year. " and " In " or "Proceedings " or end
        title = ""
        if year_m:
            after = raw[year_m.end():]
            title_m = re.match(r"(.+?)\s+(?:In\s|Proceedings\s|\d)", after)
            if not title_m:
                title_m = re.match(r"(.+?)\.[\s,]*[A-Z]", after)
            if title_m:
                title = title_m.group(1).strip().rstrip(".")

        entries.append({
            "raw": raw,
            "authors": authors,
            "first_author_surname": first_surname,
            "year": year,
            "title": title,
        })

    return entries


# ===================================================================
# 4. Build citation map from parsed references
# ===================================================================


def build_cite_map_from_refs(ref_entries: list[dict]) -> dict[str, int]:
    """Build 'Author Year[suffix]' -> ref index map.

    Same disambiguation logic as bibtex:
    - Group refs by (first-author-surname, year)
    - Sort by full first-author string, then title
    - Assign a, b, c... suffixes when multiple entries share (surname, year)

    Returns {rendered_citation_lowercased: ref_index}
    """
    # Group by (surname, year)
    groups: dict[tuple[str, str], list[tuple[int, dict]]] = {}
    for idx, entry in enumerate(ref_entries):
        surname = entry["first_author_surname"]
        year = entry["year"]
        if not surname or not year:
            continue
        groups.setdefault((surname.lower(), year), []).append((idx, entry))

    cite_map: dict[str, int] = {}

    for (surname, year), group in groups.items():
        # Sort by first-author full name then title
        def sort_key(item: tuple[int, dict]) -> tuple[str, str]:
            _, e = item
            authors = e.get("authors", [])
            first_full = authors[0] if authors else ""
            return (first_full.lower(), e.get("title", "").lower())

        group.sort(key=sort_key)

        for letter_idx, (ref_idx, entry) in enumerate(group):
            suffix = chr(ord("a") + letter_idx) if len(group) > 1 else ""

            # Rendered form: "Surname et al. Year[suffix]"
            authors = entry.get("authors", [])
            if len(authors) == 1:
                author_part = _parse_author_surname(authors[0])
            elif len(authors) == 2:
                author_part = f"{_parse_author_surname(authors[0])} and {_parse_author_surname(authors[1])}"
            else:
                author_part = f"{_parse_author_surname(authors[0])} et al."

            rendered = f"{author_part} {year}{suffix}"
            cite_map[rendered.lower()] = ref_idx

    return cite_map


# ===================================================================
# 5. Citation extraction from body text
# ===================================================================


# Individual author-year reference pattern
_SINGLE = (
    r"[A-Z][a-z\xe0-\xfc\-']+(?:\s+(?:et\s+al\.?|and\s+[A-Z][a-z\xe0-\xfc\-']+))?"
    r"(?:\s*,\s*[A-Z][a-z\xe0-\xfc\-']+(?:\s+(?:et\s+al\.?|and\s+[A-Z][a-z\xe0-\xfc\-']+))?)*"
    r"\s+\d{4}[a-z]?"
)

CITATION_RE = re.compile(rf"\(({_SINGLE}(?:\s*;\s*{_SINGLE})*)\)")
SINGLE_CITE_RE = re.compile(rf"({_SINGLE})")


def extract_citations(body: str, cite_map: dict[str, int]) -> list[dict]:
    """Find all parenthesised citation groups and link to reference indices."""
    citations: list[dict] = []
    for m in CITATION_RE.finditer(body):
        raw = m.group(1)
        individual = SINGLE_CITE_RE.findall(raw)
        ref_indices: list[int | None] = []
        for cite_str in individual:
            cite_clean = cite_str.strip().rstrip(",").rstrip(";")
            mapped = cite_map.get(cite_clean.lower())
            ref_indices.append(mapped)
        citations.append({
            "raw": f"({raw})",
            "ref_indices": ref_indices,
            "position": m.start(),
        })
    return citations


# ===================================================================
# Main
# ===================================================================


def main() -> None:
    pdf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT_ROOT / "aaai2026.pdf"

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # -- Extract text from PDF only --
    print(f"Reading PDF: {pdf_path}")
    full_text = extract_pdf_text(pdf_path)
    body_text, ref_text = split_body_refs(full_text)
    print(f"  Body: {len(body_text)} chars, References: {len(ref_text)} chars")

    # -- Parse references from the PDF (no .bib file) --
    print("Parsing references from PDF...")
    ref_entries = parse_references(ref_text)
    print(f"  {len(ref_entries)} reference entries parsed")

    # -- Build citation map from parsed references --
    cite_map = build_cite_map_from_refs(ref_entries)
    print(f"  {len(cite_map)} cite-map entries built from PDF references")

    # -- Extract citations from body --
    print("Extracting citations from body text...")
    body_clean = clean_text(body_text)
    citations = extract_citations(body_clean, cite_map)
    print(f"  {len(citations)} citation groups found")

    # Frequency count
    cited_freq: OrderedDict[int, int] = OrderedDict()
    for c in citations:
        for idx in c["ref_indices"]:
            if idx is not None:
                cited_freq[idx] = cited_freq.get(idx, 0) + 1

    unresolved = sum(1 for c in citations for idx in c["ref_indices"] if idx is None)
    if unresolved:
        print(f"  WARNING: {unresolved} citation(s) could not be mapped to a reference")

    # -- Write citations.json --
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

    # -- Write references.json --
    (OUTPUT_DIR / "references.json").write_text(
        json.dumps({
            "total": len(ref_entries),
            "entries": [
                {
                    "index": i,
                    "authors": e["authors"],
                    "year": e["year"],
                    "title": e["title"],
                    "raw": e["raw"][:300],
                }
                for i, e in enumerate(ref_entries)
            ],
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print("  Wrote: output/references.json")

    # Summary
    print(f"\nCited references ({len(cited_freq)} unique):")
    for ref_idx, count in sorted(cited_freq.items(), key=lambda x: -x[1]):
        entry = ref_entries[ref_idx]
        authors_str = entry.get("authors", [])
        short = f"{authors_str[0] if authors_str else '?'} ({entry['year']})"
        print(f"  {count:2d}x [{ref_idx:2d}] {short}")

    print("\nDone. (All data extracted from PDF only; no .bib or .tex files used.)")


if __name__ == "__main__":
    main()
