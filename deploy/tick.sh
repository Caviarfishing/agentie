#!/bin/sh
# O verificare: dacă pe GitHub e versiune nouă, o aplică — dar nu în mijlocul unui montaj
# (așteaptă până termină agentul, cel mult 25 de minute).
cd /opt/agentie || exit 0
git fetch -q origin main || exit 0
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] && exit 0
if [ -f data/busy ] && [ -n "$(find data/busy -mmin -25 2>/dev/null)" ]; then
  exit 0
fi
changed=$(git diff --name-only HEAD origin/main)
git reset -q --hard origin/main
if echo "$changed" | grep -qv '^app/'; then
  # s-a schimbat ceva în afară de cod (Dockerfile, pachete, configurare): reconstruiește
  docker compose -p agentie up -d --build --no-deps agentie caddy >> data/update.log 2>&1
  if echo "$changed" | grep -q '^docker-compose.yml$'; then
    # actualizatorul nu se poate înlocui singur: o face un container ajutător, separat
    docker run -d --rm -v /var/run/docker.sock:/var/run/docker.sock -v /opt/agentie:/opt/agentie -w /opt/agentie \
      docker:cli sh -c "sleep 5; docker compose -p agentie up -d --no-deps updater" >> data/update.log 2>&1
  fi
else
  # doar codul aplicației: repornire în câteva secunde
  docker compose -p agentie restart agentie >> data/update.log 2>&1
fi
echo "$(date) actualizat la $(git rev-parse --short HEAD)" >> data/update.log
git log -1 --format="%h %s" > data/VERSION
