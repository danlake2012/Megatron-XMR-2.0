#!/usr/bin/env python3
"""Install the approved cockpit art from the earlier self-contained preview HTML.

Usage: python3 scripts/install_reference_art.py ~/Downloads/Megatron-XMR-2.0-preview.html
Does not modify miners or existing app.
"""
import base64
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
candidates = [Path(arg).expanduser() for arg in sys.argv[1:]]
if not candidates:
    candidates = list((Path.home() / "Downloads").glob("*Megatron*preview*.html"))
    candidates += list((Path.home() / "Downloads").glob("reference.png"))
if not candidates:
    sys.exit("Missing artwork. Download the approved preview HTML and pass its path as an argument.")
source = next((p for p in candidates if p.is_file()), None)
if source is None:
    sys.exit("Preview file not found: " + ", ".join(map(str, candidates)))
if source.suffix.lower() == ".png":
    payload = source.read_bytes()
else:
    html = source.read_text(encoding="utf-8")
    match = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", html)
    if not match:
        sys.exit("No embedded PNG found in preview HTML")
    payload = base64.b64decode(match.group(1), validate=True)
if not payload.startswith(b"\x89PNG\r\n\x1a\n"):
    sys.exit("Source is not a valid PNG")
target = root / "assets" / "command-deck-reference.png"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_bytes(payload)
print(f"Installed approved cockpit reference: {target} ({len(payload):,} bytes)")
print("Restart the experimental WebEngine app to see the new layout.")
