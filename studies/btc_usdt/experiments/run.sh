#!/usr/bin/env bash
# Run from repository root. Only a newly allocated directory is used.
set -euo pipefail
export OPENBLAS_NUM_THREADS=1 POLARS_MAX_THREADS=2 PYTHONDONTWRITEBYTECODE=1
RUN=$(.venv/bin/python -B studies/manage.py new-run btc_usdt)
echo "$RUN"
export TMPDIR="$RUN"
.venv/bin/python -B studies/btc_usdt/experiments/download.py --output-dir "$RUN" "$@" 2>&1 | tee "$RUN/download.log"
