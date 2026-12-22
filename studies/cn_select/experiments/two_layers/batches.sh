#!/usr/bin/env bash
set -euo pipefail
code=$(dirname "$0")
for arms in "LB G111110 G111110_I G111110_Q G111110_IQ" "G111101 G011101 G101101 G110101 G111001" "G111111 G111100 G000000 G101110"; do
  for key in R4_long TW8; do
    bash "$code/locked.sh" "${1:-replay}" "$key" $arms
  done
done
