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
 replay|audit|ci|check|detail) stage="studies/cn_size/experiments/extreme_$2.py";;
 *) exit 2;;
esac
flock /root/ZachL666 .venv/bin/python -u "$stage" --run "$RUN" --ref results/cn_size/reference/r4_v1 --data research_data/pit_cn_us_20261216 --benchmark research_data/random_pit_weekly_v1 > "$RUN/$2.log" 2>&1
tail -12 "$RUN/$2.log"
