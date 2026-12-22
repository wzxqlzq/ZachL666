#!/usr/bin/env bash
# Explicit source account only. A failed run never becomes the next account.
set -Ceuo pipefail
cd "$(dirname "$0")/../.."
if [[ $# -lt 1 || ( "$1" != "--check" && ! "$1" =~ ^[0-9]{3,}$ ) ]]; then
    echo '请指定上一次成功生成的账户编号。可选参数为 --day YYYY-MM-DD 和 --verified-csv 已核验行情文件。' >&2
    exit 2
fi
if [[ "$1" == "--check" ]]; then
    args=(--check)
else
    args=(--previous "$1")
fi
shift
py=.venv/bin/python
RUN=$("$py" -B studies/manage.py new-run portable_selection)
echo "$RUN"
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MALLOC_ARENA_MAX=2 PYTHONDONTWRITEBYTECODE=1
flock "$PWD" "$py" -B -m vnpy_research.datasets verify >"$RUN/dataset.log" 2>&1
.venv/bin/python -B -m pytest -q -p no:cacheprovider --basetemp="$RUN/tmp/tests" studies/portable_selection/validation >"$RUN/tests.log" 2>&1 || { tail -n 18 "$RUN/tests.log";exit 1; }
tail -n 2 "$RUN/tests.log"
"$py" -B -u -m studies.portable_selection.experiments.paper_session "$RUN" results/portable_selection research_data/pit_cn_us_20261216 "${args[@]}" "$@" 2>&1 | tee "$RUN/main.log"
cat "$RUN/收盘.md"
