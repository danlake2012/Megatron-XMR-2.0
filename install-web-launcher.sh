#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/megatron-xmr-2-web.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Megatron XMR 2.0 Web Preview
Comment=Experimental cinematic command deck
Exec=$root/.venv/bin/python $root/web_app.py
Path=$root
Icon=$root/assets/monero.svg
Terminal=false
Categories=Utility;
EOF
chmod +x "$HOME/.local/share/applications/megatron-xmr-2-web.desktop"
echo "Web preview desktop launcher installed. Original app unchanged."
