#!/bin/sh
# O verificare: dacă pe GitHub e versiune nouă, o aplică imediat.
cd /opt/agentie || exit 0
git fetch -q origin main || exit 0
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] && exit 0
changed=$(git diff --name-only HEAD origin/main)
git reset -q --hard origin/main
if echo "$changed" | grep -qv '^app/'; then
  # s-a schimbat ceva în afară de cod (Dockerfile, pachete, configurare): reconstruiește
  docker compose -p agentie up -d --build agentie caddy updater >> data/update.log 2>&1
else
  # doar codul aplicației: repornire în câteva secunde
  docker compose -p agentie restart agentie >> data/update.log 2>&1
fi
echo "$(date) actualizat la $(git rev-parse --short HEAD)" >> data/update.log
git log -1 --format="%h %s" > data/VERSION
