#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

TEXFILE="${1:-cvpr_latex.tex}"
BASENAME="$(basename "$TEXFILE" .tex)"

echo "=== Compiling $TEXFILE ==="
pdflatex -interaction=nonstopmode "$TEXFILE"
bibtex "$BASENAME"
pdflatex -interaction=nonstopmode "$TEXFILE"
pdflatex -interaction=nonstopmode "$TEXFILE"

echo "=== Cleaning intermediate files ==="
rm -f *.aux *.log *.out *.bbl *.blg *.toc *.lof *.lot *.fls *.fdb_latexmk *.synctex.gz *.brf

echo "=== Done: $BASENAME.pdf ==="
