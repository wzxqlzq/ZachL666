#!/usr/bin/env bash
set -Ceuo pipefail
py=.venv/bin/python
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 POLARS_MAX_THREADS=2
RUN=$("$py" -B studies/manage.py new-run cn_rollsix)
printf '%s\n' "$RUN"
mkdir "$RUN/tmp"
export HOME="$RUN/tmp" TMPDIR="$RUN/tmp" XDG_CACHE_HOME="$RUN/tmp" MPLCONFIGDIR="$RUN/tmp/mpl"
cp -r studies/cn_rollsix "$RUN/source"
out=/mnt/data/cn_rollsix/$(basename "$RUN")
"$py" -B -m vnpy_research.datasets verify > "$RUN/dataset.log" 2>&1
"$py" -B -m pytest -q -p no:cacheprovider --basetemp="$RUN/tmp/tests" studies/cn_rollsix/validation > "$RUN/tests.log" 2>&1 || { tail -15 "$RUN/tests.log"; exit 1; }
"$py" -B -u -m studies.cn_rollsix.experiments.positive_report \
  --base results/cn_rollsix --root "$RUN" --out "$out" \
  > "$RUN/export.log" 2>&1 || { tail -12 "$RUN/export.log"; exit 1; }
tail -3 "$RUN/export.log"
