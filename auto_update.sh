#!/bin/sh
# Actualizare automată: verifică GitHub și, dacă e ceva nou, repornește aplicația cu noua versiune.
# Se pune o singură dată în cron (vezi GHID_INSTALARE.md): 7 * * * * /home/ubuntu/agentie/auto_update.sh
cd "$(dirname "$0")" || exit 1
git fetch -q origin main || exit 0
if [ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]; then
  git reset -q --hard origin/main
  docker compose up -d --build >> data/update.log 2>&1
  echo "$(date) actualizat la $(git rev-parse --short HEAD)" >> data/update.log
fi
