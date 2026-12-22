#!/usr/bin/env bash
set -euo pipefail
code=$(dirname "$0")
for task in measure 'stress R4_long' 'stress TW8'; do
    bash "$code/locked.sh" $task
done
