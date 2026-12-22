#!/usr/bin/env bash
set -euo pipefail
: "${CN_RUN:?Set CN_RUN to a new cn_select directory}"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. MALLOC_ARENA_MAX=2
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
export NUMEXPR_NUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1 ARROW_NUM_THREADS=1 DUCKDB_THREADS=1
export CN_DATA=research_data/pit_cn_us_20261216 CN_BASE=research_data/random_pit_weekly_v1
export TMPDIR="$PWD/$CN_RUN/tmp"
mkdir -p "$TMPDIR"
core=$(awk '/Cpus_allowed_list/ {split($2,a,/[-,]/); print a[1]}' /proc/self/status)
flock /root/ZachL666 taskset -c "$core" python -u "$(dirname "$0")/$1.py" "${@:2}"
