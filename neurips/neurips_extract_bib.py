#!/usr/bin/env python3
"""Extract citations and bibliography from a compiled ICML-format PDF.

ICML uses icml2025.sty with natbib author-year citations.
Reference:  Surname, I. I., ... and Surname, I. I. Title. Venue, Year.
Citation:   (Author & Author, Year) or Author et al. (Year)

Output: citations.json, references.json
Usage:  uv run python icml_extract_bib.py [pdf_path]
"""

from __future__ import annotations

import json, re, sys
from collections import OrderedDict
from pathlib import Path
import fitz

PROJECT_ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_ROOT / "output"


def extract_pdf_text(pdf_path: Path) -> str:
    """Two-column aware text extraction."""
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
    m = re.search(r"(?i)(?:^|\n)references\n", full_text, re.MULTILINE)
    if not m:
        raise SystemExit("ERROR: Could not find References section.")
    return full_text[:m.start()].strip(), full_text[m.start():].strip()


def clean_text(text: str) -> str:
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    text = text.replace("\n", " ")
    return re.sub(r" +", " ", text).strip()


def _surname(name: str) -> str:
    """Extract surname from 'Surname, I.' or 'Surname, I. I.'"""
    n = name.strip()
    m = re.match(r"([A-Z][a-z\xe0-\xfc\-']+(?:[ \-][A-Z][a-z\xe0-\xfc\-']+)*),", n)
    return m.group(1) if m else n.split()[-1]


# ===================================================================
# Reference parsing
# ===================================================================


def parse_references(ref_text: str) -> list[dict]:
    """Parse ICML bibliography entries.

    Entry starts: 'Surname, I.' or 'Surname, I. I.'
    Year is at the end of each entry: '..., Year.' or '..., Year'
    """
    cleaned = clean_text(ref_text)
    cleaned = re.sub(r"^References?\s+", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+\d+\s*$", "", cleaned)

    # Entry boundary: "Surname, I." or "Surname, I. I." at start or after ". "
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

        # Year: last 4-digit year in the entry
        year_matches = list(re.finditer(r"\b((?:19|20)\d{2}[a-z]?)\.", raw))
        if not year_matches:
            continue
        year = year_matches[-1].group(1)
        yn = int(re.sub(r"[a-z]$", "", year))
        if yn < 1900 or yn > 2030:
            continue

        # Authors: collect all "Surname, I." patterns
        author_parts = list(re.finditer(
            r"([A-Z][a-z\xe0-\xfc\-']+(?:[ \-][A-Z][a-z\xe0-\xfc\-']+)*, "
            r"[A-Z](?:\.[\-–]?[A-Z])*\.)",
            raw
        ))

        if not author_parts:
            continue

        authors = [a.group(1).strip().rstrip(".") for a in author_parts]

        # Check for "et al." — if present, the author count is > listed
        has_etal = bool(re.search(r"(?:, )?et al\.", raw))
        if has_etal:
            # Don't include "et al." as a separate author
            pass

        first_surname = _surname(authors[0]) if authors else ""

        # Title: between last author (or "et al.") and venue
        title_end_pos = author_parts[-1].end()
        after = raw[title_end_pos:].strip().lstrip(", ")
        # Skip past "et al." if present
        after = re.sub(r"^et al\.\s*,?\s*", "", after)

        title = ""
        # Title ends at period before venue
        m = re.match(
            r"(.+?)\.\s+"
            r"(?:In\s|Proceedings|Journal|Conference|CoRR|arXiv|IJCV|NeurIPS|ICML|ICLR|"
            r"International|European|IEEE|ACM|Transactions|Advances|"
            r"[A-Z][a-z]+\s+\d)",
            after
        )
        if m:
            title = m.group(1).strip()
        else:
            m = re.match(r"(.+?)\.", after)
            if m:
                title = m.group(1).strip()

        entries.append({
            "raw": raw[:300],
            "authors": authors,
            "first_author_surname": first_surname,
            "year": year,
            "title": title,
        })

    return entries


# ===================================================================
# Citation map
# ===================================================================


def build_cite_map_from_refs(ref_entries: list[dict]) -> dict[str, int]:
    """Build citation key -> ref index for ICML format.

    ICML: (Author & Author, Year), (Author et al., Year), Author (Year)
    """
    groups: dict[tuple[str, str], list[tuple[int, dict]]] = {}
    for idx, entry in enumerate(ref_entries):
        surname = entry["first_author_surname"]
        year = entry["year"]
        if not surname or not year:
            continue
        groups.setdefault((surname.lower(), year), []).append((idx, entry))

    cite_map: dict[str, int] = {}
    for (surname, year), group in groups.items():
        def sort_key(item):
            _, e = item
            authors = e.get("authors", [])
            return (authors[0].lower() if authors else "", e.get("title", "").lower())
        group.sort(key=sort_key)

        for li, (ref_idx, entry) in enumerate(group):
            suffix = chr(ord("a") + li) if len(group) > 1 else ""
            authors = entry.get("authors", [])
            num = len(authors)

            if num == 1:
                ap = _surname(authors[0])
            elif num == 2:
                ap = f"{_surname(authors[0])} & {_surname(authors[1])}"
            else:
                ap = f"{_surname(authors[0])} et al."

            # ICML variants (always comma before year)
            for fmt in [
                f"{ap}, {year}{suffix}",
                f"{ap} ({year}{suffix})",
            ]:
                cite_map[fmt.lower()] = ref_idx

    return cite_map


# ===================================================================
# Citation extraction
# ===================================================================


# ICML single citation: "Author & Author, Year" or "Author et al., Year"
_SINGLE = (
    r"[A-Z][a-z\xe0-\xfc\-']+"
    r"(?:\s+(?:&\s+[A-Z][a-z\xe0-\xfc\-']+|et\s+al\.))?"
    r",?\s*\d{4}[a-z]?"
)


def extract_citations(body: str, cite_map: dict[str, int]) -> list[dict]:
    """Find parenthesised ICML citation groups."""
    CITATION_RE = re.compile(rf"\(({_SINGLE}(?:\s*;\s*{_SINGLE})*)\)")
    citations: list[dict] = []

    for m in CITATION_RE.finditer(body):
        raw = m.group(1)
        individual = re.findall(rf"({_SINGLE})", raw)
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

    # Textual citations: "Author & Author (Year)" or "Author et al. (Year)"
    TXT_RE = re.compile(
        rf"({_SINGLE})\s*(?=\()"
    )
    for m in TXT_RE.finditer(body):
        cite_str = m.group(1).strip()
        after = body[m.end():m.end() + 10]
        ym = re.match(r"\((\d{4}[a-z]?)\)", after)
        if ym:
            cite_full = f"{cite_str} ({ym.group(1)})"
            mapped = cite_map.get(cite_full.lower())
            if mapped is not None:
                citations.append({
                    "raw": cite_full,
                    "ref_indices": [mapped],
                    "position": m.start(),
                })

    return citations


# ===================================================================
# Main
# ===================================================================


def main() -> None:
    pdf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT_ROOT / "neurips_latex.pdf"
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print(f"Reading PDF: {pdf_path}")
    full_text = extract_pdf_text(pdf_path)
    body_text, ref_text = split_body_refs(full_text)
    print(f"  Body: {len(body_text)} chars, References: {len(ref_text)} chars")

    print("Parsing references...")
    ref_entries = parse_references(ref_text)
    print(f"  {len(ref_entries)} reference entries parsed")

    if not ref_entries:
        print("  DEBUG: ref_text preview:")
        print(f"  {ref_text[:400]}")
        return

    for i, e in enumerate(ref_entries):
        print(f"  [{i}] {e['first_author_surname']} ({e['year']}): {e['title'][:60]}")

    print("Building citation map...")
    cite_map = build_cite_map_from_refs(ref_entries)
    print(f"  {len(cite_map)} cite-map entries built")

    print("Extracting citations...")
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

    (OUTPUT_DIR / "citations.json").write_text(json.dumps({
        "total_occurrences": len(citations),
        "unique_refs_cited": len(cited_freq),
        "occurrences": [{"raw_text": c["raw"], "ref_indices": c["ref_indices"], "position": c["position"]} for c in citations],
        "cited_ref_frequency": {str(k): v for k, v in cited_freq.items()},
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    print("  Wrote: output/citations.json")

    (OUTPUT_DIR / "references.json").write_text(json.dumps({
        "total": len(ref_entries),
        "entries": [{"index": i, "authors": e["authors"], "year": e["year"], "title": e["title"], "raw": e["raw"][:300]} for i, e in enumerate(ref_entries)],
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    print("  Wrote: output/references.json")

    print(f"\nCited references ({len(cited_freq)} unique):")
    for ref_idx, count in sorted(cited_freq.items(), key=lambda x: -x[1]):
        entry = ref_entries[ref_idx]
        a = entry.get("authors", [])
        print(f"  {count:2d}x [{ref_idx}] {a[0] if a else '?'} ({entry['year']})")

    print("\nDone.")


if __name__ == "__main__":
    main()
