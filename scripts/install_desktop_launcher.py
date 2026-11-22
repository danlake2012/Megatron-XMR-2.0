#!/usr/bin/env python3
"""Install a per-user launcher for the experimental web command deck."""
from pathlib import Path
import os
import stat

root = Path(__file__).resolve().parents[1]
apps = Path.home() / ".local/share/applications"
apps.mkdir(parents=True, exist_ok=True)
desktop = apps / "megatron-xmr-2-web.desktop"
python = root / ".venv/bin/python"
if not python.exists():
    python = Path("/usr/bin/python3")
icon_candidates = [
    root / "assets/command-deck-reference.png",
    root / "assets/command-deck-background.png",
]
icon = next((p for p in icon_candidates if p.is_file()), None)
def esc(s):
    return str(s).replace("\\", "\\\\").replace(" ", "\\ ")
entry = """[Desktop Entry]
Version=1.0
Type=Application
Name=MEGATRON XMR 2.0 Web Command Deck
Comment=Monero mining web command deck
Exec={python} {script}
Path={cwd}
Terminal=false
Categories=Utility;System;
StartupNotify=true
""".format(python=esc(python), script=esc(root / "web_app.py"), cwd=str(root))
if icon:
    entry += f"Icon={icon}\n"
desktop.write_text(entry, encoding="utf-8")
desktop.chmod(desktop.stat().st_mode | stat.S_IXUSR)
print(f"Installed desktop launcher: {desktop}")
print("Find 'MEGATRON XMR 2.0 Web Command Deck' in the application menu.")
