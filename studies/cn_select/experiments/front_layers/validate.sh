#!/usr/bin/env bash
set -euo pipefail
code=$(dirname "$0")
for group in "UE LE LH LK LB US" "UT LT UH UK UB" "LK_I LK_R LK_IR"; do
    for key in R4_long TW8; do
        last=${group##* }
        until grep -q "^$key $last " "$CN_RUN/replay.log"; do
            if grep -q "Traceback" "$CN_RUN/replay.log"; then exit 1; fi
            sleep 1
        done
        bash "$code/locked.sh" check "$key" $group
    done
done
