#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
python3 -B -m unittest -v
base="$HOME/.local/share/atlas-miami"
units="$HOME/.config/systemd/user"
mkdir -p "$base" "$units"
ip=${ATLAS_IP:-$(ip -4 route get 1.1.1.1 | awk '{for(i=1;i<NF;i++) if($i=="src") print $(i+1)}' | head -1)}
python3 -c 'import sys,ipaddress; ip=ipaddress.IPv4Address(sys.argv[1]); assert ip.is_private' "$ip"
python3 -B intraday.py report
for f in arena.py madis.py feeds.py intraday.py server4.py board4.html live_low.json live_high.json engine.py miami.py atlas.py dashboard.py high_model.json v2_model.json board.html; do
    install -m 600 "$f" "$base/$f.new"
    mv "$base/$f.new" "$base/$f"
done
install -m 600 board7.html "$base/board4.html.new"
mv "$base/board4.html.new" "$base/board4.html"
if [ ! -s "$base/access" ]; then openssl rand -hex 32 > "$base/access"; fi
if ! openssl x509 -in "$base/cert.pem" -noout -checkip "$ip" 2>/dev/null | grep -q 'does match' || ! openssl x509 -in "$base/cert.pem" -noout -checkend 86400; then
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 365 -subj /CN=zqpi.local -addext "subjectAltName=IP:$ip,DNS:zqpi.local" -keyout "$base/key.pem" -out "$base/cert.pem"
fi
cat > "$units/atlas-dashboard.service" <<EOF
[Unit]
Description=ATLAS private dashboard
[Service]
ExecStart=/usr/bin/python3 -B %h/.local/share/atlas-miami/server4.py $ip
MemoryMax=96M
Restart=on-failure
RestartSec=60
NoNewPrivileges=true
[Install]
WantedBy=default.target
EOF
cat > "$units/atlas-miami.service" <<'EOF'
[Unit]
Description=ATLAS v7 weather sampler
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -B %h/.local/share/atlas-miami/arena.py
TimeoutStartSec=225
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
systemctl --user enable atlas-dashboard.service
systemctl --user restart atlas-dashboard.service
systemctl --user start atlas-miami.service
python3 -B intraday.py report
sleep 2
systemctl --user is-active atlas-dashboard.service
openssl x509 -in "$base/cert.pem" -noout -fingerprint -sha256
echo 'Use the original private link if the key and IP are unchanged.'
echo 'To show your link privately, run sh link4.sh'
