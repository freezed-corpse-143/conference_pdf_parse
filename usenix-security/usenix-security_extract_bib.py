#!/usr/bin/env python3
"""Extract citations and bibliography from a compiled ACL-format PDF.

ACL uses natbib author-year citation style (APA-like).
Reference entries in the PDF appear as:
    Author1 and Author2. Year. Title. Venue details.

Output files (written to output/):
    citations.json  – citation occurrences with ref-index links and frequency
    references.json – structured bibliography entries parsed from the PDF

Usage:
    uv run python acl_extract_bib.py [pdf_path]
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


def extract_pdf_text_reading_order(pdf_path: Path) -> str:
    """Extract text from PDF using reading-order text extraction.
    Uses page.get_text('text') which respects the document's reading order.
    """
    doc = fitz.open(str(pdf_path))
    full_text = ""
    for page in doc:
        text = page.get_text("text")
        full_text += text + "\n"
    doc.close()
    return full_text


def split_body_refs(full_text: str) -> tuple[str, str]:
    """Split at the References heading (the one before actual bibliography)."""
    m = re.search(r"(?i)(?:^|\n)references\n", full_text, re.MULTILINE)
    if not m:
        raise SystemExit("ERROR: Could not find References section.")
    return full_text[:m.start()].strip(), full_text[m.start():].strip()


def clean_text(text: str) -> str:
    """De-hyphenate line-broken words, collapse whitespace."""
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    text = text.replace("\n", " ")
    return re.sub(r" +", " ", text).strip()


def _get_last_name(full_name: str) -> str:
    """Extract last name from 'First Last' or 'First Middle Last'."""
    parts = full_name.strip().split()
    return parts[-1] if parts else ""


def parse_references(ref_text: str) -> list[dict]:
    """Parse USENIX/plainnat formatted bibliography entries.

    USENIX uses natbib with plainnat.bst:
      Authors. Title. Venue details, YYYY.

    Entry boundaries: ', YYYY.' followed by a new author name.
    """
    text = ref_text.replace("\n", " ")
    text = re.sub(r" +", " ", text)
    text = re.sub(r"^References?\s+", "", text, flags=re.IGNORECASE)
    # Remove trailing page numbers
    text = re.sub(r"\s+\d+\s*$", "", text)

    # Split on ', (19|20)YY.' followed by author start pattern
    parts = re.split(
        r"(?<=, (?:19|20)\d{2}\.)\s+"
        r"(?=[A-Z][a-z]+\s+(?:[A-Z]\.\s+)?[A-Z][a-z\-])",
        text
    )

    entries: list[dict] = []
    for raw in parts:
        # Extract year (last occurrence in entry)
        ym = re.findall(r", ((?:19|20)\d{2})\.", raw)
        if not ym:
            continue
        year = ym[-1]

        # Find author/title boundary.
        # Authors end at the last "and <Name>." before the title.
        # For single-author: first ". " that's followed by a lowercase word.
        and_match = re.search(r"\band\s+([A-Z].+?)\.\s+", raw)
        if and_match:
            # Last author ends at ". " after "and <Name>"
            author_end = and_match.end() - 2  # back up past ". "
        else:
            # Single author: find first ". " followed by title
            m = re.search(r"\.\s+(?=[a-z])", raw)
            if m:
                author_end = m.start()
            else:
                continue

        author_text = raw[:author_end].strip().rstrip(".")
        after_authors = raw[author_end:].strip().lstrip(". ")

        # Split authors. USENIX format: "Name1, Name2, ... and NameN"
        # Each author: "First [Middle] Last"
        raw_authors = re.split(r",\s+and\s+|\s+and\s+|,\s+", author_text)
        authors = []
        for a in raw_authors:
            sub = a.strip().rstrip(",").rstrip(".")
            if sub and len(sub) > 3 and not re.match(r"^\d+$", sub):
                authors.append(sub)
        # Deduplicate while preserving order
        seen = set()
        authors = [a for a in authors if not (a in seen or seen.add(a))]

        first_surname = _get_last_name(authors[0]) if authors else ""

        # Title: first sentence of after_authors, ending at ". In", ". Journal", etc.
        after_authors = re.sub(r"^et al\.\s*,?\s*", "", after_authors)
        title = ""
        tm = re.match(r"(.+?)\.\s+(?:In\s|Proceedings|Journal|Conference|CoRR|arXiv|IJCV|[A-Z][a-z]+\s+\d)", after_authors)
        if tm:
            title = tm.group(1).strip()
        else:
            # First sentence
            tm = re.match(r"(.+?)\.", after_authors)
            if tm:
                title = tm.group(1).strip()
            else:
                title = after_authors[:120]

        authors_str = ", ".join(a.split()[-1] for a in authors[:3])
        if len(authors) > 3:
            authors_str += " et al."

        entries.append({
            "raw": f"{authors_str} ({year}). {title}"[:300],
            "authors": authors,
            "first_author_surname": first_surname,
            "year": year,
            "title": title,
        })

    return entries


def _find_author_start(text: str) -> str:
    """Find the start of the author block within text.

    Takes everything after the last period that separates venue from authors.
    """
    # Author block starts after a period, with capitalized first name + last name
    parts = re.split(r"\.\s+(?=[A-Z][a-z]+\s+[A-Z][a-z\-'])", text)
    if len(parts) >= 1:
        return parts[-1]
    return text


def _split_acl_authors(author_text: str) -> list[str]:
    """Split ACL author string into individual names.

    Handles: 'Author1, Author2, and AuthorN' and 'Author1 and Author2'
    """
    # Normalize: remove trailing dots from abbreviations, protect initials
    author_text = author_text.strip().rstrip(".")

    # Split by ", and " first (primary separator in ACL)
    parts = re.split(r",\s+and\s+|\s+and\s+", author_text)

    result = []
    for part in parts:
        # Further split by commas (multiple authors without 'and')
        subparts = part.split(", ")
        for sp in subparts:
            sp = sp.strip().rstrip(",").rstrip(".")
            if sp and not re.match(r"^\d+$", sp) and len(sp) > 3:
                result.append(sp)

    return result


def _is_author_start(line: str) -> bool:
    """Check if a line looks like the start of a new author block."""
    return bool(re.match(
        r"^[A-Z][a-z\xe0-\xfc\-']+(?:\s+[A-Z][a-z\xe0-\xfc\-']+)+,\s+[A-Z]",
        line
    ))


def _extract_title(entry_text: str) -> str:
    """Extract paper title from entry text (after year)."""
    # Title typically ends before " In ", "Journal", "Proceedings", etc.
    venue_markers = (
        r"(?:In\s|Proceedings|Journal|Conference|"
        r"[A-Z][a-z]+\s+Press|Computing|arXiv|ACM|IEEE|"
        r"Association|CoRR|Cognitive|Annual|Language|"
        r"Transactions|Advances)"
    )
    m = re.match(r"(.+?)\.\s+" + venue_markers, entry_text)
    if m:
        return m.group(1).strip()
    # Fallback: first sentence
    m = re.match(r"(.+?)\.", entry_text)
    if m:
        return m.group(1).strip()
    return entry_text[:120]


def build_cite_map_from_refs(ref_entries: list[dict]) -> dict[str, int]:
    """Build citation key -> ref index map with disambiguation."""
    groups: dict[tuple[str, str], list[tuple[int, dict]]] = {}
    for idx, entry in enumerate(ref_entries):
        surname = entry["first_author_surname"]
        year = entry["year"]
        if not surname or not year:
            continue
        groups.setdefault((surname.lower(), year), []).append((idx, entry))

    cite_map: dict[str, int] = {}

    for (surname, year), group in groups.items():
        def sort_key(item: tuple[int, dict]) -> tuple[str, str]:
            _, e = item
            authors = e.get("authors", [])
            return (authors[0].lower() if authors else "", e.get("title", "").lower())

        group.sort(key=sort_key)

        for letter_idx, (ref_idx, entry) in enumerate(group):
            suffix = chr(ord("a") + letter_idx) if len(group) > 1 else ""

            authors = entry.get("authors", [])
            if len(authors) == 1:
                author_part = _get_last_name(authors[0])
            elif len(authors) == 2:
                author_part = f"{_get_last_name(authors[0])} and {_get_last_name(authors[1])}"
            else:
                author_part = f"{_get_last_name(authors[0])} et al."

            # Multiple ACL citation forms
            for fmt in [
                f"{author_part}, {year}{suffix}",
                f"{author_part} ({year}{suffix})",
            ]:
                cite_map[fmt.lower()] = ref_idx

    return cite_map


# USENIX/plainnat citation patterns
# Textual: "Author (Year)" or "Author and Author (Year)" or "Author et al. (Year)"
_TEXTUAL_CITE = re.compile(
    r"([A-Z][a-z\xe0-\xfc\-']+(?:\s+(?:and\s+[A-Z][a-z\xe0-\xfc\-']+|et\s+al\.))?)"
    r"\s+\((\d{4}[a-z]?)\)"
)
# Parenthetical: "(Author, Year)" or "(Author and Author, Year)"
_PAREN_CITE = re.compile(
    r"\(([A-Z][a-z\xe0-\xfc\-']+(?:\s+(?:and\s+[A-Z][a-z\xe0-\xfc\-']+|et\s+al\.))?)"
    r"\s*,\s*(\d{4}[a-z]?)\)"
)


def extract_citations(body: str, cite_map: dict[str, int]) -> list[dict]:
    """Find all citation occurrences and link to reference indices."""
    citations: list[dict] = []

    # Textual citations: "Author et al. (Year)" or "Author and Author (Year)"
    for m in _TEXTUAL_CITE.finditer(body):
        author_part = m.group(1).strip()
        year = m.group(2)
        cite_key = f"{author_part}, {year}".lower()
        mapped = cite_map.get(cite_key)
        if mapped is not None:
            citations.append({
                "raw": m.group(0),
                "ref_indices": [mapped],
                "position": m.start(),
            })

    # Parenthetical citations: "(Author, Year)"
    for m in _PAREN_CITE.finditer(body):
        author_part = m.group(1).strip()
        year = m.group(2)
        cite_key = f"{author_part}, {year}".lower()
        mapped = cite_map.get(cite_key)
        if mapped is not None:
            citations.append({
                "raw": m.group(0),
                "ref_indices": [mapped],
                "position": m.start(),
            })

    return citations


def main() -> None:
    pdf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT_ROOT / "usenix-security_latex.pdf"
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print(f"Reading PDF: {pdf_path}")
    full_text = extract_pdf_text_reading_order(pdf_path)
    body_text, ref_text = split_body_refs(full_text)
    print(f"  Body: {len(body_text)} chars, References: {len(ref_text)} chars")

    print("Parsing references from PDF...")
    ref_entries = parse_references(ref_text)
    print(f"  {len(ref_entries)} reference entries parsed")

    if not ref_entries:
        print("  DEBUG: ref_text preview:")
        print(f"  {ref_text[:800]}")
        return

    for i, e in enumerate(ref_entries):
        print(f"  [{i}] {e['first_author_surname']} ({e['year']}): {e['title'][:60]}...")

    print("Building citation map...")
    cite_map = build_cite_map_from_refs(ref_entries)
    print(f"  {len(cite_map)} cite-map entries built")

    print("Extracting citations from body text...")
    body_clean = clean_text(body_text)
    citations = extract_citations(body_clean, cite_map)
    print(f"  {len(citations)} citation groups found")

    cited_freq: OrderedDict[int, int] = OrderedDict()
    for c in citations:
        for idx in c["ref_indices"]:
            if idx is not None:
                cited_freq[idx] = cited_freq.get(idx, 0) + 1

    unresolved = sum(1 for c in citations for idx in c["ref_indices"] if idx is None)
    if unresolved:
        print(f"  WARNING: {unresolved} citation(s) could not be mapped")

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

    print("\nDone. (All data extracted from PDF only.)")


if __name__ == "__main__":
    main()
