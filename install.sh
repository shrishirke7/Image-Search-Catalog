#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Please run as root or with sudo: sudo bash install.sh" >&2
  exit 1
fi

. /etc/os-release || true
if [[ "${ID:-}" != "ubuntu" && "${ID:-}" != "debian" ]]; then
  echo "Warning: Tested on Ubuntu 22.04/24.04 & Debian 12. Continuing anyway..." >&2
fi

SOURCE_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
INSTALL_DIR="/opt/swarnshilp-catalog"

if [[ -f "$INSTALL_DIR/.env" ]]; then
  echo "Existing Swarnshilp Catalog installation found at $INSTALL_DIR."
  echo "Running update.sh to preserve your existing database, .env, photos, and backups..."
  exec bash "$SOURCE_DIR/update.sh"
fi

echo "==> [1/6] Installing prerequisites..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y ca-certificates curl git openssl python3 tar

echo "==> [2/6] Installing Docker Engine & Docker Compose..."
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  if ! apt-get install -y docker.io docker-compose-v2; then
    echo "Fallback: installing Docker from official get.docker.com script..."
    curl -fsSL https://get.docker.com | sh
  fi
fi
systemctl enable --now docker

echo "==> [3/6] Copying Swarnshilp Catalog files to $INSTALL_DIR..."
mkdir -p "$INSTALL_DIR" "$INSTALL_DIR/uploads" "$INSTALL_DIR/backups" "$INSTALL_DIR/secrets"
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

SERVER_IP="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
SERVER_IP="${SERVER_IP:-127.0.0.1}"
APP_FQDN="${APP_FQDN:-$SERVER_IP}"
SITE_NAME="${SITE_NAME:-jewellery.local}"
HTTP_PORT="${HTTP_PORT:-8948}"
HTTPS_PORT="${HTTPS_PORT:-8949}"
APP_PORT="${APP_PORT:-18100}"
DB_PASSWORD="$(openssl rand -hex 24)"
APP_SECRET="$(openssl rand -hex 48)"
export APP_FQDN SITE_NAME HTTP_PORT HTTPS_PORT APP_PORT DB_PASSWORD APP_SECRET

echo "==> [4/6] Generating secure configuration (.env) & Root CA + HTTPS certificates..."
python3 - "$INSTALL_DIR/.env" <<'PYENV'
import os, sys
keys = ("APP_FQDN", "SITE_NAME", "HTTP_PORT", "HTTPS_PORT", "APP_PORT", "DB_PASSWORD", "APP_SECRET")
def q(v):
    return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"
with open(sys.argv[1], "w", encoding="utf-8") as f:
    for k in keys:
        f.write(f"{k}={q(os.environ[k])}\n")
    f.write("COOKIE_SECURE='false'\n")
    f.write("BACKUP_DIR='/backups'\n")
    f.write("UPLOAD_DIR='/app/uploads'\n")
    f.write("FASTEMBED_CACHE_PATH='/app/model_cache'\n")
    f.write("ENABLE_RESNET_FUSION='true'\n")
    f.write("ENABLE_AKAZE_GEOMETRY='true'\n")
    f.write("TZ='Asia/Kolkata'\n")
PYENV

chmod 600 "$INSTALL_DIR/.env"
chown -R 10001:10001 "$INSTALL_DIR/uploads" "$INSTALL_DIR/backups"
chmod 750 "$INSTALL_DIR/uploads" "$INSTALL_DIR/backups" "$INSTALL_DIR/secrets"

ALL_IPS="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' | grep -v '^127\.' | sort -u || true)"
SAN_LIST="DNS:$APP_FQDN,DNS:localhost,IP:$SERVER_IP,IP:127.0.0.1"
if [[ -n "$SITE_NAME" ]]; then
  case ",$SAN_LIST," in *,"DNS:${SITE_NAME}",*) ;; *) SAN_LIST="${SAN_LIST},DNS:$SITE_NAME,DNS:${SITE_NAME%.local}.local,DNS:${SITE_NAME%.local}" ;; esac
fi
for _ip in $ALL_IPS; do
  case ",$SAN_LIST," in *,"IP:${_ip}",*) ;; *) SAN_LIST="${SAN_LIST},IP:${_ip}" ;; esac
done

# Optional Avahi mDNS for .local resolution on Android/iOS LAN
if command -v apt-get >/dev/null 2>&1; then
  if ! command -v avahi-daemon >/dev/null 2>&1; then
    apt-get install -y avahi-daemon avahi-utils >/dev/null 2>&1 || true
  fi
  systemctl enable --now avahi-daemon >/dev/null 2>&1 || true
fi

if [[ ! -s "$INSTALL_DIR/secrets/ca.crt" || ! -s "$INSTALL_DIR/secrets/ca.key" ]]; then
  openssl req -x509 -nodes -days 3650 -newkey rsa:2048 \
    -keyout "$INSTALL_DIR/secrets/ca.key" \
    -out "$INSTALL_DIR/secrets/ca.crt" \
    -subj "/CN=Swarnshilp Catalog Root CA/O=Swarnshilp Jewellery" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -addext "subjectKeyIdentifier=hash"
fi
chmod 600 "$INSTALL_DIR/secrets/ca.key"
chmod 644 "$INSTALL_DIR/secrets/ca.crt"

if [[ ! -s "$INSTALL_DIR/secrets/nginx.crt" || ! -s "$INSTALL_DIR/secrets/nginx.key" ]]; then
  TMP_CERT_DIR="$(mktemp -d)"
  openssl genrsa -out "$INSTALL_DIR/secrets/nginx.key" 2048
  openssl req -new -key "$INSTALL_DIR/secrets/nginx.key" -out "$TMP_CERT_DIR/server.csr" -subj "/CN=$APP_FQDN/O=Swarnshilp Jewellery"
  cat > "$TMP_CERT_DIR/leaf.ext" <<EOF
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer
subjectAltName=$SAN_LIST
EOF
  openssl x509 -req -in "$TMP_CERT_DIR/server.csr" \
    -CA "$INSTALL_DIR/secrets/ca.crt" -CAkey "$INSTALL_DIR/secrets/ca.key" -CAcreateserial \
    -out "$TMP_CERT_DIR/leaf.crt" -days 825 -sha256 -extfile "$TMP_CERT_DIR/leaf.ext"
  cat "$TMP_CERT_DIR/leaf.crt" "$INSTALL_DIR/secrets/ca.crt" > "$INSTALL_DIR/secrets/nginx.crt"
  rm -rf "$TMP_CERT_DIR" "$INSTALL_DIR/secrets/ca.srl"
fi
chmod 600 "$INSTALL_DIR/secrets/nginx.key"
chmod 644 "$INSTALL_DIR/secrets/nginx.crt"
chmod +x "$INSTALL_DIR"/*.sh 2>/dev/null || true

echo "==> [5/6] Configuring firewall (if UFW active) & building Docker containers (includes AI visual models)..."
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow "${HTTP_PORT}/tcp" >/dev/null 2>&1 || true
  ufw allow "${HTTPS_PORT}/tcp" >/dev/null 2>&1 || true
  echo "Opened UFW ports: ${HTTP_PORT}/tcp, ${HTTPS_PORT}/tcp"
fi

cd "$INSTALL_DIR"
docker compose build app
docker compose up -d

echo "==> [6/6] Enabling automatic daily/weekly/monthly backup timers..."
if [[ -d "$INSTALL_DIR/systemd" ]]; then
  install -m 0644 "$INSTALL_DIR/systemd/swarnshilp-backup@.service" /etc/systemd/system/swarnshilp-backup@.service
  for kind in daily weekly monthly; do
    install -m 0644 "$INSTALL_DIR/systemd/swarnshilp-backup-$kind.timer" "/etc/systemd/system/swarnshilp-backup-$kind.timer"
  done
  systemctl daemon-reload
  systemctl enable --now swarnshilp-backup-daily.timer swarnshilp-backup-weekly.timer swarnshilp-backup-monthly.timer || true
fi

echo
echo "======================================================================"
echo "  Swarnshilp Jewellery Visual Catalog & AI Finder is LIVE!"
echo "======================================================================"
echo "  HTTPS URL (PWA + Camera) : https://$APP_FQDN:$HTTPS_PORT"
echo "  HTTP URL (LAN)           : http://$APP_FQDN:$HTTP_PORT"
echo "  Install Directory        : $INSTALL_DIR"
echo
echo "  Open the HTTPS URL in Chrome/Safari, complete the 1-minute Setup"
echo "  Wizard, and tap 'Install Mobile App' for Android & iPhone PWA!"
echo "======================================================================"
docker compose ps
