#!/usr/bin/env bash
# Recheck a pinned data release locally, then cross-check gaps against other public endpoints.
set -euo pipefail
export OPENBLAS_NUM_THREADS=1 POLARS_MAX_THREADS=2 PYTHONDONTWRITEBYTECODE=1
source_run=${1:?Specify an existing results/btc_usdt/NNN directory}
manifest_sha=${2:?Supply the pinned SHA-256 of SHA256SUMS}
RUN=$(.venv/bin/python -B studies/manage.py new-run btc_usdt)
echo "$RUN"
export TMPDIR="$RUN"
mkdir "$RUN/code"
cp -r studies/btc_usdt/{experiments,validation,README.md} "$RUN/code"
cp studies/manage.py "$RUN/code"
printf '%q ' bash "$0" "$@" > "$RUN/command.txt"
.venv/bin/python -B studies/btc_usdt/validation/verify.py --run "$source_run" --sha256 "$manifest_sha" 2>&1 | tee "$RUN/verify.log"
.venv/bin/python -B studies/btc_usdt/validation/gaps.py --run "$source_run" --output-dir "$RUN" 2>&1 | tee "$RUN/review.log"
