"""Launch the HTML/CSS command deck, installing approved local artwork if available."""
from pathlib import Path
import subprocess
import sys


def install_artwork_if_available():
    root = Path(__file__).resolve().parent
    target = root / "assets" / "command-deck-reference.png"
    if target.is_file() and target.stat().st_size > 100_000:
        return
    downloads = Path.home() / "Downloads"
    candidates = sorted(downloads.glob("*Megatron*preview*.html"), key=lambda p: p.stat().st_mtime, reverse=True)
    candidates += sorted(downloads.glob("*Megatron*preview*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        print("Cockpit artwork not installed; place the approved preview HTML in ~/Downloads.", file=sys.stderr)
        return
    installer = root / "scripts" / "install_reference_art.py"
    for candidate in candidates:
        result = subprocess.run([sys.executable, str(installer), str(candidate)], capture_output=True, text=True)
        if result.returncode == 0:
            print(result.stdout.strip())
            return
    print("Could not extract cockpit artwork from local previews.", file=sys.stderr)


if __name__ == "__main__":
    install_artwork_if_available()
    from megatron_xmr2.web_deck import main
    main()
