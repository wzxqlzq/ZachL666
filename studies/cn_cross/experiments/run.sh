#!/usr/bin/env bash
# Launch from the main repository root. The advisory lock limits peak RAM.
set -eu
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MALLOC_ARENA_MAX=2
py=.venv/bin/python
run=$("$py" studies/manage.py new-run cn_cross)
echo "$run"
mkdir "$run/tmp"
export TMPDIR="$run/tmp"
cp studies/cn_cross/README.md "$run/plan.md"
export RUN="$run"
run_step() {
    logfile=$1
    shift
    if ! flock "$PWD" "$py" -u -m "$@" >"$run/$logfile.log" 2>&1; then
        tail -20 "$run/$logfile.log"
        exit 1
    fi
    tail -1 "$run/$logfile.log"
}
run_step dataset vnpy_research.datasets verify
run_step replay studies.cn_cross.experiments.replay research_data/pit_cn_us_20261216 "$run"
cp -R studies/cn_cross/validation "$run/source/"
run_step metrics studies.cn_cross.validation.metrics "$run"
run_step audit studies.cn_cross.validation.audit "$run"
