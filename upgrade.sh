#!/bin/sh
set -eu
cd "$(dirname "$0")"
python3 -B -m unittest -v
python3 -B atlas.py report
base="$HOME/.local/share/atlas-miami"
units="$HOME/.config/systemd/user"
mkdir -p "$base" "$units"
for f in miami.py atlas.py v2_model.json; do
    install -m 600 "$f" "$base/$f.new"
    mv "$base/$f.new" "$base/$f"
done
cat > "$units/atlas-miami.service" <<'EOF'
[Unit]
Description=ATLAS v2 Miami and five daily lows
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -B %h/.local/share/atlas-miami/atlas.py collect
TimeoutStartSec=165
MemoryMax=64M
UMask=0077
StandardOutput=null
StandardError=journal
NoNewPrivileges=true
EOF
cat > "$units/atlas-miami.timer" <<'EOF'
[Unit]
Description=Sample ATLAS every five minutes
[Timer]
OnStartupSec=30
OnUnitActiveSec=5min
AccuracySec=5s
[Install]
WantedBy=timers.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now atlas-miami.timer
systemctl --user start atlas-miami.service
python3 -B atlas.py report
