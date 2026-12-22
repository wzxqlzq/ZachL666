#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/../../.."
R=$(.venv/bin/python -B studies/manage.py new-run cn_live)
echo "$R"
mkdir "$R/tmp"
export TMPDIR="$R/tmp" HOME="$R/tmp" PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 RUFF_CACHE_DIR="$R/tmp/ruff"
cp -R studies/cn_live "$R/source"
printf '%q ' "$0" "$@" >"$R/command.txt"
exec > >(tee "$R/test.log") 2>&1
if [[ "${1:-}" != "--browser" ]]; then
    .venv/bin/ruff check studies/cn_live
    node --check studies/cn_live/web/app.js
    .venv/bin/python -B -m pytest -p no:cacheprovider --basetemp="$R/tmp/tests" -q studies/cn_live/validation
fi
if [[ "${1:-}" == "--browser" || "${1:-}" == "--all" ]]; then
    .venv/bin/python -B -m studies.cn_live.validation.preview
fi
