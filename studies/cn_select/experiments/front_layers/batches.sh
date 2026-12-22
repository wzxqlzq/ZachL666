#!/usr/bin/env bash
set -euo pipefail
code=$(dirname "$0")
for arms in "F016 UE LE LH" "LK LB US" "UT LT UH UK UB" "LK_I LK_R LK_IR"; do
  for key in R4_long TW8; do
    bash "$code/locked.sh" replay "$key" $arms
  done
done
