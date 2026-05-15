#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
TEXFILE="${1:-eurocrypt_latex.tex}"
BASENAME="$(basename "$TEXFILE" .tex)"
echo "=== Compiling $TEXFILE ==="
pdflatex -interaction=nonstopmode "$TEXFILE"
bibtex "$BASENAME"
pdflatex -interaction=nonstopmode "$TEXFILE"
pdflatex -interaction=nonstopmode "$TEXFILE"
echo "=== Cleaning ==="
rm -f *.aux *.log *.out *.bbl *.blg *.fls *.fdb_latexmk
echo "=== Done: $BASENAME.pdf ==="
