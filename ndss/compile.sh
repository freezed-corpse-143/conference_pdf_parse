#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
TEXFILE="${1:-ndss_latex.tex}"
BASENAME="$(basename "$TEXFILE" .tex)"
pdflatex -interaction=nonstopmode "$TEXFILE" && bibtex "$BASENAME" && pdflatex -interaction=nonstopmode "$TEXFILE" && pdflatex -interaction=nonstopmode "$TEXFILE"
rm -f *.aux *.log *.out *.bbl *.blg *.fls *.fdb_latexmk
echo "Done: $BASENAME.pdf"
