#!/usr/bin/env bash
# From the project root. Extra flags (e.g. --daily-atr) override defaults.
set -Ceuo pipefail
py=.venv/bin/python
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 POLARS_MAX_THREADS=2
RUN=$("$py" -B studies/manage.py new-run cn_rollsix)
printf '%s\n' "$RUN"
mkdir "$RUN/tmp"
export HOME="$RUN/tmp" TMPDIR="$RUN/tmp" XDG_CACHE_HOME="$RUN/tmp" MPLCONFIGDIR="$RUN/tmp/mpl"
cp -r studies/cn_rollsix "$RUN/source"
printf '%q ' "$0" "$@" > "$RUN/command.txt"
"$py" -B -m vnpy_research.datasets verify > "$RUN/dataset.log" 2>&1
"$py" -B -m pytest -q -p no:cacheprovider --basetemp="$RUN/tmp/tests" studies/cn_rollsix/validation > "$RUN/tests.log" 2>&1
"$py" -B -u -m studies.cn_rollsix.experiments.run \
  --market CN --root "$RUN" --symbol 601288.SSE --warmup 2022-10-01 \
  --start 2023-01-01 --end 2025-12-31 --data research_data/pit_cn_us_20261216 \
  --db research_data/offline_20261217/cn/ashare_pit.duckdb \
  --bars results/cn_rollsix/reference/abc_v1/sh.601288_30m.csv \
  --fine results/cn_rollsix/reference/abc_v1/sh.601288_5m.csv \
  --rules results/cn_rollsix/reference/source_v1/rules.py "$@" > "$RUN/main.log" 2>&1
cat "$RUN/tests.log" "$RUN/main.log"
