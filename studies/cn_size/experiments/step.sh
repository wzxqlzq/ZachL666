#!/usr/bin/env bash
set -euo pipefail
cd /root/ZachL666
RUN="$(realpath -e "$1")"
[[ "$(dirname "$RUN")" == /root/ZachL666/results/cn_size && -f "$RUN/run.json" ]]
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1
export TMPDIR="$RUN" PYTHONPATH="$PWD:$PWD/studies/cn_size/experiments"
export XDG_CACHE_HOME="$RUN/cache"
case "$2" in
 replay|analyze|report|digest_run) src="experiments/$2.py";;
 verify) src="validation/verify.py";;
 *) exit 2;;
esac
set -o noclobber
flock /root/ZachL666 .venv/bin/python -u "studies/cn_size/$src" --run "$RUN" --ref results/cn_size/reference/r4_v1 --data research_data/pit_cn_us_20261216 --benchmark research_data/random_pit_weekly_v1 > "$RUN/$2.log" 2>&1
tail -8 "$RUN/$2.log"
