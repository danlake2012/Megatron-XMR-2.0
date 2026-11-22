#!/usr/bin/env python3
"""Install a user-local FAN OPTIMIZER desktop launcher; no administrator access."""
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
launcher = root / "scripts" / "fan_optimizer.py"
icon = root / "assets" / "fan-optimizer.svg"
if not launcher.is_file() or not icon.is_file():
    raise SystemExit("Missing Fan Optimizer script or icon")
applications = Path.home() / ".local/share/applications"
applications.mkdir(parents=True, exist_ok=True)
target = applications / "megatron-fan-optimizer.desktop"
target.write_text(
    "[Desktop Entry]\n"
    "Type=Application\n"
    "Name=FAN OPTIMIZER\n"
    "Comment=MEGATRON CPU cooling A/B test recorder\n"
    f"Exec={sys.executable} {launcher}\n"
    f"Path={root}\n"
    f"Icon={icon}\n"
    "Terminal=false\n"
    "Categories=Utility;System;\n"
    "StartupNotify=true\n",
    encoding="utf-8",
)
target.chmod(0o755)
print(f"Desktop launcher installed: {target}")
