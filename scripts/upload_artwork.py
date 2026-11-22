#!/usr/bin/env python3
"""Import a generated MEGATRON image and publish it to GitHub safely.

Run with no arguments for a graphical file picker, or:
    python3 scripts/upload_artwork.py /path/to/image.png --asset dell-5420.webp
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
ALLOWED = {
    "dell-5400.webp", "dell-5420.webp", "megatron-rgb.webp",
    "command-deck-clean.png",
}


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(["git", *args], cwd=ROOT, text=True,
                            capture_output=True, check=False)
    if check and result.returncode:
        raise RuntimeError(
            f"git {' '.join(args)} failed:\n{result.stderr or result.stdout}"
        )
    return result


def choose_gui() -> tuple[Path, str] | None:
    import tkinter as tk
    from tkinter import filedialog, simpledialog
    root = tk.Tk()
    root.withdraw()
    source = filedialog.askopenfilename(
        title="Select replacement MEGATRON artwork",
        filetypes=[("Images", "*.png *.webp"), ("All files", "*.*")],
    )
    if not source:
        root.destroy()
        return None
    choices = "\n".join(sorted(ALLOWED))
    asset = simpledialog.askstring(
        "Choose destination", f"Enter exact asset filename:\n{choices}",
        initialvalue=Path(source).name, parent=root,
    )
    root.destroy()
    if not asset:
        return None
    return Path(source), asset.strip()


def synchronize() -> None:
    """Rebase local commits safely; never reset or discard user files."""
    result = git("pull", "--rebase", "origin", "main", check=False)
    if result.returncode == 0:
        return
    # Leave no half-finished rebase behind if a conflict occurs.
    if git("rev-parse", "-q", "--verify", "REBASE_HEAD", check=False).returncode == 0:
        git("rebase", "--abort", check=False)
    raise RuntimeError(
        "Could not synchronize Git history safely. Local work was preserved. "
        + (result.stderr or result.stdout)[-500:]
    )


def publish(source: Path, asset: str) -> str:
    if asset not in ALLOWED:
        raise ValueError(f"Unknown asset '{asset}'. Choose one of: {', '.join(sorted(ALLOWED))}")
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.suffix.lower() not in {".png", ".webp"}:
        raise ValueError("Select a PNG or WebP image")
    if source.suffix.lower() != Path(asset).suffix.lower():
        raise ValueError("Source and destination formats differ. Convert the image first.")
    if git("branch", "--show-current").stdout.strip() != "main":
        raise RuntimeError("Switch to the main branch before publishing artwork.")
    # Avoid rebasing over unrelated tracked edits or an existing rebase.
    if git("status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise RuntimeError("Tracked working-tree changes exist. Commit or stash them first.")
    if git("rev-parse", "--verify", "HEAD").returncode:
        raise RuntimeError("Repository is not initialized.")

    git("fetch", "origin", "main")
    # Sync before touching files, so a conflict cannot strand a new image commit.
    synchronize()
    ASSETS.mkdir(parents=True, exist_ok=True)
    destination = ASSETS / asset
    if source.resolve() != destination.resolve():
        shutil.copy2(source, destination)
    relative = f"assets/{asset}"
    git("add", "--", relative)
    if not git("diff", "--cached", "--quiet", "--", relative, check=False).returncode:
        git("commit", "-m", f"Update artwork: {asset}", "--", relative)
        git("push", "origin", "main")
        return f"Uploaded {relative} to GitHub successfully."
    return f"{relative} is unchanged; nothing to upload."


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", nargs="?", type=Path, help="PNG/WebP file to import")
    parser.add_argument("--asset", choices=sorted(ALLOWED), help="Destination filename")
    args = parser.parse_args()
    gui = args.image is None
    try:
        if gui:
            picked = choose_gui()
            if picked is None:
                return 0
            source, asset = picked
        else:
            if not args.asset:
                parser.error("--asset is required when passing an image path")
            source, asset = args.image, args.asset
        result = publish(source, asset)
        print(result)
        if gui:
            from tkinter import messagebox
            messagebox.showinfo("MEGATRON Artwork Uploader", result)
        return 0
    except Exception as exc:
        print(f"Upload failed: {exc}", file=sys.stderr)
        if gui:
            try:
                from tkinter import messagebox
                messagebox.showerror("MEGATRON Artwork Uploader", str(exc))
            except ImportError:
                pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
