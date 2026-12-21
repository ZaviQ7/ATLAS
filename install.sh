#!/bin/sh
set -eu
cd "$(dirname "$0")"
python3 -B miami.py report
dest="$HOME/.config/systemd/user"
mkdir -p "$dest"
mkdir -p "$HOME/.local/share/atlas-miami"
install -m 600 miami.py "$HOME/.local/share/atlas-miami/miami.py"
cat > "$dest/atlas-miami.service" <<'EOF'
[Unit]
Description=Miami paper market sampler
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -B %h/.local/share/atlas-miami/miami.py collect
TimeoutStartSec=75
MemoryMax=64M
UMask=0077
StandardOutput=null
StandardError=null
NoNewPrivileges=true
EOF
cat > "$dest/atlas-miami.timer" <<'EOF'
[Unit]
Description=Poll Miami every five minutes
[Timer]
OnStartupSec=30
OnUnitActiveSec=5min
AccuracySec=5s
[Install]
WantedBy=timers.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now atlas-miami.timer
