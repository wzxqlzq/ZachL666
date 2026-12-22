#!/usr/bin/env bash
set -euo pipefail
cd /root/ZachL666
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1
.venv/bin/python studies/manage.py verify cn_size
RUN="$(.venv/bin/python studies/manage.py new-run cn_size)"
printf 'cn_size %s\n' "$RUN"
cp studies/cn_size/experiments/refill_plan.md "$RUN/plan.md"
export TMPDIR="$RUN" XDG_CACHE_HOME="$RUN/cache"
flock /root/ZachL666 .venv/bin/python -m vnpy_research.datasets verify > "$RUN/datasets.log" 2>&1
bash studies/cn_size/experiments/refill_step.sh "$RUN" replay
bash studies/cn_size/experiments/refill_step.sh "$RUN" audit
bash studies/cn_size/experiments/refill_step.sh "$RUN" stats
bash studies/cn_size/experiments/refill_step.sh "$RUN" book
