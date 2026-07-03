#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cd "$ROOT_DIR"

./bin/build_web.sh

if ! command -v nginx >/dev/null 2>&1; then
  dnf install -y nginx
fi

install -m 0644 "$ROOT_DIR/deploy/systemd/tracked-symbols-web.service" /etc/systemd/system/tracked-symbols-web.service
mkdir -p /etc/nginx/default.d
install -m 0644 "$ROOT_DIR/deploy/nginx/tracked-symbols.conf" /etc/nginx/default.d/tracked-symbols.conf

rm -f /etc/nginx/conf.d/default.conf /etc/nginx/conf.d/tracked-symbols.conf

systemctl daemon-reload
systemctl enable --now tracked-symbols-web.service
systemctl enable --now nginx.service
systemctl restart tracked-symbols-web.service
systemctl restart nginx.service

echo "Tracked Symbols web app is available via nginx on port 80."
