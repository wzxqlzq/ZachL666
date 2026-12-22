#!/usr/bin/env bash
set -Ceuo pipefail
py=.venv/bin/python
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 POLARS_MAX_THREADS=2
RUN=$("$py" -B studies/manage.py new-run cn_rollsix)
printf '%s\n' "$RUN"
mkdir "$RUN/tmp"
export HOME="$RUN/tmp" TMPDIR="$RUN/tmp" XDG_CACHE_HOME="$RUN/tmp" MPLCONFIGDIR="$RUN/tmp/mpl"
cp -r studies/cn_rollsix "$RUN/source"

case "${1:?recent or early}" in
 recent) baseline=018; window=abc_v1; warm=2022-10-01; start=2023-01-01; end=2025-12-31 ;;
 early) baseline=020; window=abc_early_v1; warm=2020-01-01; start=2020-03-01; end=2022-12-31 ;;
 *) exit 2 ;;
esac
printf '%q ' "$0" "$@" > "$RUN/command.txt"
"$py" -B -m vnpy_research.datasets verify > "$RUN/dataset.log" 2>&1
"$py" -B -m pytest -q -p no:cacheprovider --basetemp="$RUN/tmp/tests" studies/cn_rollsix/validation > "$RUN/tests.log" 2>&1
"$py" -B -u -m studies.cn_rollsix.experiments.adaptive_replay "results/cn_rollsix/$baseline" "${2:?panel, extra, dense or mix}" "${3:-0}" "${4:-}" \
  --root "$RUN" --market CN --symbol 601288.SSE --data research_data/pit_cn_us_20261216 --db research_data/offline_20261217/cn/ashare_pit.duckdb --rules results/cn_rollsix/reference/source_v1/rules.py --zero-slip-commission 0.000084 \
  --warmup "$warm" --start "$start" --end "$end" \
  --bars "results/cn_rollsix/reference/$window/sh.601288_30m.csv" \
  --fine "results/cn_rollsix/reference/$window/sh.601288_5m.csv" > "$RUN/main.log" 2>&1
cat "$RUN/tests.log"
sha256sum "$RUN/SHA256SUMS"
