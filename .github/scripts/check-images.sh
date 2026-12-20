#!/usr/bin/env bash
# R-8: screen content must never leak into the repo. Images may live only in
# assets/ and bench/fixtures/ (and docs/ for diagrams drawn by hand).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
bad=$(git ls-files -co --exclude-standard \
  | grep -Ei '\.(png|jpe?g|gif|webp|heic|bmp|tiff?|mov|mp4)$' \
  | grep -Ev '^(assets/|bench/fixtures/|docs/)' || true)
if [[ -n "$bad" ]]; then
  echo "Images found outside assets/, bench/fixtures/ and docs/ (R-8):"
  echo "$bad"
  exit 1
fi
echo "check-images: ok"
