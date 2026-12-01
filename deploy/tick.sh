#!/bin/sh
# O verificare: dacă pe GitHub e versiune nouă, o aplică imediat.
cd /opt/agentie || exit 0
git fetch -q origin main || exit 0
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] && exit 0
old_compose=$(git rev-parse HEAD:docker-compose.yml)
git reset -q --hard origin/main
docker compose -p agentie up -d --build agentie caddy updater >> data/update.log 2>&1
echo "$(date) actualizat la $(git rev-parse --short HEAD)" >> data/update.log
