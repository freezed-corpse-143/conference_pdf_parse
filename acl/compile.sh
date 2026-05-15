#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

TEXFILE="${1:-acl_latex.tex}"

echo "=== Compiling $TEXFILE ==="

# First pass: generate .aux, .bbl
pdflatex -interaction=nonstopmode "$TEXFILE"
bibtex "${TEXFILE%.tex}"
pdflatex -interaction=nonstopmode "$TEXFILE"
pdflatex -interaction=nonstopmode "$TEXFILE"

echo "=== Cleaning intermediate files ==="
rm -f *.aux *.log *.out *.bbl *.blg *.toc *.lof *.lot *.fls *.fdb_latexmk *.synctex.gz

echo "=== Done: $(basename "$TEXFILE" .tex).pdf ==="
