#!/usr/bin/env bash
# Membuat akun broker dengan sandi acak. Di VPS jalankan sebagai root. Sandi hanya tampil sekali.
set -euo pipefail
cd "$(dirname "$0")"

if [ -e passwd ]; then
  echo "broker/passwd sudah ada. Untuk mengganti semua sandi:"
  echo "rm passwd && bash buat-akun.sh && docker compose up -d --force-recreate"
  exit 1
fi

polos=$(for akun in master backend; do echo "$akun:$(openssl rand -hex 16)"; done)
hash=$(docker run --rm -i --entrypoint sh eclipse-mosquitto:2.1.4-alpine \
  -c 'umask 077; cat > /tmp/p; mosquitto_passwd -U /tmp/p >&2 && cat /tmp/p' <<< "$polos")

umask 077
echo "$hash" > passwd
# Broker berjalan sebagai uid 1883, jadi berkasnya harus milik uid itu.
if [ "$(uname -s)" = Linux ]; then
  chown 1883:1883 passwd || { rm -f passwd; exit 1; }
fi
echo "$polos"
