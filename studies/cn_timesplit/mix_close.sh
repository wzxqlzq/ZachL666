#!/usr/bin/env bash
# Manual simulation only. Each accepted run continues one designated close.
set -Ceuo pipefail
cd "$(dirname "$0")/../.."
[[ $# -eq 2 && "$1" =~ ^[0-9]{3,}$ && "$2" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]
py=.venv/bin/python
R=$("$py" -B studies/manage.py new-run cn_timesplit)
echo "$R"
mkdir "$R/tmp" "$R/source"
export TMPDIR="$R/tmp" HOME="$R/tmp" OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
cp studies/cn_timesplit/experiments/mix_*.py studies/cn_timesplit/mix_close.sh "$R/source/"
"$py" -B -m studies.cn_timesplit.experiments.mix_paper "$R" "$1" "$2" > "$R/main.log" 2>&1 || { tail -18 "$R/main.log";exit 1; }
cat "$R/main.log"
