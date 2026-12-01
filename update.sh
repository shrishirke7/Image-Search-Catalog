#!/usr/bin/env bash
set -euo pipefail
if [[ "$(id -u)" -ne 0 ]]; then echo "Run with: sudo bash update.sh" >&2; exit 1; fi

SOURCE_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
INSTALL_DIR="/opt/swarnshilp-catalog"
[[ -f "$INSTALL_DIR/.env" ]] || { echo "No Swarnshilp Catalog installation found at $INSTALL_DIR." >&2; exit 1; }

if [[ "$SOURCE_DIR" != "$INSTALL_DIR" ]]; then
  tar -C "$SOURCE_DIR" \
    --exclude='./.git' \
    --exclude='./.env' \
    --exclude='./secrets' \
    --exclude='./uploads' \
    --exclude='./backups' \
    --exclude='./__pycache__' \
    --exclude='./*.zip' \
    --exclude='./*.tar.gz' \
    -cf - . | tar -C "$INSTALL_DIR" -xf -
fi

chmod +x "$INSTALL_DIR"/*.sh 2>/dev/null || true
cd "$INSTALL_DIR"
bash ./backup.sh manual || true
docker compose build app
docker compose pull web
docker compose up -d
docker compose up -d --force-recreate web
echo "Update complete! Existing .env, PostgreSQL catalog, photos, and backups were preserved."
