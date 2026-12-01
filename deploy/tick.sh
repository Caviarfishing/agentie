#!/bin/sh
# O verificare: dacă pe GitHub e versiune nouă, o aplică imediat.
cd /opt/agentie || exit 0
git fetch -q origin main || exit 0
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] && exit 0
old_compose=$(git rev-parse HEAD:docker-compose.yml)
git reset -q --hard origin/main
docker compose -p agentie up -d --build agentie caddy >> data/update.log 2>&1
echo "$(date) actualizat la $(git rev-parse --short HEAD)" >> data/update.log
# dacă s-a schimbat și actualizatorul, îl repornește un container ajutător (nu se poate reporni singur)
if [ "$old_compose" != "$(git rev-parse HEAD:docker-compose.yml)" ]; then
  docker run -d --rm -v /var/run/docker.sock:/var/run/docker.sock -v /opt/agentie:/opt/agentie -w /opt/agentie \
    docker:cli docker compose -p agentie up -d updater >> data/update.log 2>&1
fi
