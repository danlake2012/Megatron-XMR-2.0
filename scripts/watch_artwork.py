#!/usr/bin/env python3
"""Watch ~/Downloads/MEGATRON-Artwork for named replacement images.

Drop a file named exactly like a supported asset into the folder. Once it has
stopped changing, the existing uploader publishes it to GitHub. Successfully
published files move to the 'uploaded' subfolder; failures remain for retry.

This intentionally does not watch all Downloads or guess destinations.
"""
from __future__ import annotations

import argparse
import logging
import shutil
import sys
import time
from pathlib import Path

from upload_artwork import ALLOWED, publish

INBOX = Path.home() / "Downloads" / "MEGATRON-Artwork"
LOG = Path.home() / ".local" / "state" / "megatron-xmr2" / "artwork-watcher.log"


def destination_name(filename: str) -> str | None:
    """Accept exact asset names and explicit -clean replacement variants."""
    if filename in ALLOWED:
        return filename
    stem, dot, extension = filename.rpartition(".")
    if dot and stem.endswith("-clean"):
        candidate = stem[:-6] + "." + extension
        if candidate in ALLOWED:
            return candidate
    return None


def scan(inbox: Path, seen: dict[str, tuple[int, int, int]], attempts: dict[str, float]) -> None:
    for path in inbox.iterdir():
        if not path.is_file() or path.is_symlink() or destination_name(path.name) is None:
            continue
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        signature = (stat.st_size, stat.st_mtime_ns)
        if not stat.st_size or time.time() - stat.st_mtime < 3:
            continue
        previous = seen.get(path.name)
        if previous is None or previous[:2] != signature:
            seen[path.name] = (*signature, 1)
            continue
        seen[path.name] = (*signature, previous[2] + 1)
        if seen[path.name][2] < 2 or time.time() < attempts.get(path.name, 0):
            continue
        try:
            message = publish(path, destination_name(path.name))
            completed = inbox / "uploaded"
            completed.mkdir(exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            target = completed / f"{stamp}-{path.name}"
            i = 1
            while target.exists():
                target = completed / f"{stamp}-{i}-{path.name}"
                i += 1
            shutil.move(str(path), str(target))
            logging.info("%s; archived %s", message, target)
            seen.pop(path.name, None)
            attempts.pop(path.name, None)
        except Exception:
            logging.exception("Upload failed for %s; retrying in 60 seconds", path.name)
            attempts[path.name] = time.time() + 60


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Check inbox once (no daemon)")
    parser.add_argument("--interval", type=float, default=5, help="Poll interval in seconds")
    args = parser.parse_args()
    INBOX.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(LOG), logging.StreamHandler(sys.stdout)])
    logging.info("Watching %s for %s", INBOX, ", ".join(sorted(ALLOWED)))
    seen: dict[str, tuple[int, int, int]] = {}
    attempts: dict[str, float] = {}
    try:
        while True:
            scan(INBOX, seen, attempts)
            if args.once:
                break
            time.sleep(max(1, args.interval))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
