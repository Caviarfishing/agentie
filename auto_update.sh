#!/bin/sh
# Actualizare automata: verifica GitHub si, daca e ceva nou, reporneste aplicatia cu noua versiune.
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
cd "$(dirname "$0")" || exit 1
mkdir -p data
git fetch -q origin main || exit 0
if [ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]; then
  git reset -q --hard origin/main
  chmod +x auto_update.sh
  docker compose up -d --build >> data/update.log 2>&1
  echo "$(date) actualizat la $(git rev-parse --short HEAD)" >> data/update.log
fi
