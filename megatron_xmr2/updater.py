"""Two-step, fast-forward-only updater isolated to the XMR 2.0 Git repository."""
import os
import subprocess
from pathlib import Path
from PySide6.QtCore import QThread, Signal


class GitUpdate(QThread):
    result = Signal(str, str)

    def __init__(self, apply=False, parent=None):
        super().__init__(parent)
        self.apply = apply

    def run(self):
        root = Path(__file__).resolve().parents[1]
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=5"}

        def git(*args):
            p = subprocess.run(["git", *args], cwd=root, env=env, text=True, capture_output=True, timeout=25)
            if p.returncode:
                raise RuntimeError((p.stderr or p.stdout).strip()[:180])
            return p.stdout.strip()

        try:
            if git("branch", "--show-current") != "main":
                raise RuntimeError("Updates only supported on main")
            if git("status", "--porcelain"):
                raise RuntimeError("Local changes detected; update blocked")
            origin = git("remote", "get-url", "origin")
            if not (origin.endswith("danlake2012/Megatron-XMR-2.0.git") or origin.endswith("danlake2012/Megatron-XMR-2.0")):
                raise RuntimeError("Unexpected Git remote")
            git("fetch", "origin", "main")
            old, new = git("rev-parse", "HEAD"), git("rev-parse", "origin/main")
            if old == new:
                self.result.emit("current", "UP TO DATE")
                return
            if git("merge-base", old, new) != old:
                raise RuntimeError("Branch diverged — automatic merge refused")
            if self.apply:
                git("merge", "--ff-only", "origin/main")
                self.result.emit("ready", "UPDATE INSTALLED • RESTART TO UPDATE")
            else:
                self.result.emit("available", "UPDATE AVAILABLE")
        except Exception as exc:
            self.result.emit("error", "UPDATE UNAVAILABLE • " + str(exc)[:140])
