#!/usr/bin/env bash
set -Ceuo pipefail
py=.venv/bin/python
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 POLARS_MAX_THREADS=2
RUN=$("$py" -B studies/manage.py new-run cn_rollsix)
printf '%s\n' "$RUN"
mkdir "$RUN/tmp"
export HOME="$RUN/tmp" TMPDIR="$RUN/tmp" XDG_CACHE_HOME="$RUN/tmp" MPLCONFIGDIR="$RUN/tmp/mpl"
cp -r studies/cn_rollsix "$RUN/source"
git rev-parse HEAD > "$RUN/commit.txt"
printf '%q ' "$0" "$@" > "$RUN/command.txt"
ref=results/cn_rollsix/reference
common=(--market CN --symbol 601288.SSE --data research_data/pit_cn_us_20261216 --db research_data/offline_20261217/cn/ashare_pit.duckdb --root "$RUN" --rules "$ref/source_v1/rules.py" --zero-slip-commission 0.000084 --bars "$ref/abc_decade_v1/sh.601288_30m.csv" --fine "$ref/abc_decade_v1/sh.601288_5m.csv" --warmup 2017-01-01 --start 2017-01-03 --end 2026-12-16)
"$py" -B -m vnpy_research.datasets verify > "$RUN/dataset.log" 2>&1
"$py" -B -m pytest -q -p no:cacheprovider --basetemp="$RUN/tmp/tests" studies/cn_rollsix/validation > "$RUN/tests.log" 2>&1 || { tail -15 "$RUN/tests.log"; exit 1; }
export ATR_TASK="${1:-paths}"
"$py" -B -u -m studies.cn_rollsix.experiments.atr_paths "${common[@]}" > "$RUN/main.log" 2>&1 || { tail -22 "$RUN/main.log"; exit 1; }
tail -4 "$RUN/main.log"
sha256sum "$RUN/SHA256SUMS"
