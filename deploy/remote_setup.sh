#!/usr/bin/env bash
set -euo pipefail

if [ -f /tmp/sutton_media.tar.gz ]; then
  tar -xzf /tmp/sutton_media.tar.gz -C /opt/sutton/data
  rm -f /tmp/sutton_media.tar.gz
fi

if [ ! -s /opt/sutton/deploy/.env ] || ! grep -Eq '^SUTTON_SECRET_KEY=[A-Za-z0-9]{32,}$' /opt/sutton/deploy/.env; then
  secret=$(python3 -c "import secrets; print(secrets.token_hex(32))")
  printf "SUTTON_SECRET_KEY=%s\n" "$secret" > /opt/sutton/deploy/.env
  chmod 600 /opt/sutton/deploy/.env
fi

echo "MEDIA_COUNT=$(find /opt/sutton/data/media -type f | wc -l)"
cd /opt/sutton/deploy
docker compose --env-file /opt/sutton/deploy/.env up -d --build
docker compose --env-file /opt/sutton/deploy/.env ps
