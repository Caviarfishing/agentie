#!/bin/sh
# Repara actualizarea automata pe un server deja instalat (Ubuntu fara cron): timer systemd la 10 minute.
cat > /etc/systemd/system/agentie-update.service <<'U'
[Unit]
Description=Actualizare Agent Caviar din GitHub
After=network-online.target docker.service
[Service]
Type=oneshot
ExecStart=/opt/agentie/auto_update.sh
U
cat > /etc/systemd/system/agentie-update.timer <<'U'
[Unit]
Description=Verifica actualizari Agent Caviar la 10 minute
[Timer]
OnBootSec=2min
OnUnitActiveSec=10min
[Install]
WantedBy=timers.target
U
chmod +x /opt/agentie/auto_update.sh
systemctl daemon-reload
systemctl enable --now agentie-update.timer
cd /opt/agentie && docker compose up -d --build && echo "GATA - Agent Caviar actualizat"
