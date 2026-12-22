#!/usr/bin/env bash
set -euo pipefail
cd /root/ZachL666
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1
export PYTHONPATH="$PWD:$PWD/studies/cn_size/experiments"
RUN="$(realpath -e "$1")"
[[ "$(dirname "$RUN")" == /root/ZachL666/results/cn_size && -f "$RUN/run.json" && -s "$RUN/plan.md" ]]
export TMPDIR="$RUN" XDG_CACHE_HOME="$RUN/cache"
set -o noclobber
case "$2" in
 replay|audit|stats|review|book|report) stage="studies/cn_size/experiments/diversification_$2.py";;
 *) exit 2;;
esac
export SIZE_BATCH="${3:-0}"
LOG="$RUN/$2-$SIZE_BATCH.log"
flock /root/ZachL666 .venv/bin/python -u "$stage" --run "$RUN" --ref results/cn_size/reference/r4_v1 --data research_data/pit_cn_us_20261216 --benchmark research_data/random_pit_weekly_v1 > "$LOG" 2>&1
tail -12 "$LOG"
