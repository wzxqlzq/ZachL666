#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

if ! command -v uv >/dev/null 2>&1; then
  echo "[ERROR] uv was not found in PATH."
  echo "Install uv first, then run this script again:"
  echo "https://docs.astral.sh/uv/getting-started/installation/"
  exit 1
fi

if [ ! -f "config.json" ]; then
  if [ -f "config.example.json" ]; then
    cp -f "config.example.json" "config.json"
    echo "Created config.json from config.example.json."
  else
    echo "[ERROR] config.example.json was not found."
    exit 1
  fi
fi

if [ ! -f "portfolio.json" ]; then
  if [ -f "portfolio.example.json" ]; then
    cp -f "portfolio.example.json" "portfolio.json"
    echo "Created portfolio.json from portfolio.example.json."
  else
    echo "[ERROR] portfolio.example.json was not found."
    exit 1
  fi
fi

if [ ! -d ".venv" ]; then
  echo "Creating local virtual environment and installing dependencies..."
  uv sync
fi

run_app() {
  echo
  echo "Running: uv run python main.py $*"
  echo
  uv run python main.py "$@"
}

if [ "$#" -gt 0 ]; then
  run_app "$@"
  exit $?
fi

while true; do
  echo
  echo "A-share Turtle Alert"
  echo "===================="
  echo "1. One dry-run scan"
  echo "2. One real alert scan"
  echo "3. Continuous dry-run scan"
  echo "4. Continuous real alert scan"
  echo "5. Scheduled service dry-run"
  echo "6. Scheduled service real alerts"
  echo "0. Exit"
  echo
  read -r -p "Select an option: " choice

  case "$choice" in
    1) run_app --once --dry-run ;;
    2) run_app --once ;;
    3) run_app --loop --interval-seconds 60 --dry-run ;;
    4) run_app --loop --interval-seconds 60 ;;
    5) run_app --service --dry-run ;;
    6) run_app --service ;;
    0) exit 0 ;;
    *) echo "Invalid option." ;;
  esac
done
