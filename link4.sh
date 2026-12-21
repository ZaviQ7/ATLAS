#!/bin/sh
set -eu
ip=$(awk '/^ExecStart=/{print $NF}' "$HOME/.config/systemd/user/atlas-dashboard.service")
printf 'Keep secret https://%s:8765/#%s\n' "$ip" "$(cat "$HOME/.local/share/atlas-miami/access")"
