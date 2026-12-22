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
out=/mnt/data/cn_rollsix/$(basename "$RUN")
"$py" -B -m studies.cn_rollsix.experiments.grid_history_report --base results/cn_rollsix --root "$RUN" --out "$out" > "$RUN/export.log" 2>&1 || { tail -12 "$RUN/export.log"; exit 1; }
tail -5 "$RUN/export.log"
sha256sum "$RUN/SHA256SUMS"
