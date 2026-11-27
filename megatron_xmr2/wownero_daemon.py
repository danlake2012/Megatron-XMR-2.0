"""Wownero node operations scoped to the app's own user service."""
import os
import subprocess
from pathlib import Path

from .wownero_wallet import TOOLS, WOW_DAEMON
from .zephyr import action_lock, port_open, request, wait_until

UNIT = "megatron-wownero-node.service"
URL = "http://" + WOW_DAEMON


def call(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=55)
    if result.returncode:
        raise RuntimeError("The Wownero service operation failed. Check the daemon console.")
    return result.stdout.strip()


def managed():
    return call("systemctl", "--user", "show", UNIT, "-p", "ActiveState", "--value") in {
        "active", "activating", "reloading"
    }


def info():
    data = request(URL + "/get_info")
    if data.get("nettype") != "mainnet" or data.get("status") != "OK":
        raise RuntimeError("The Wownero node did not report mainnet status.")
    return data


def status():
    try:
        data = info()
    except (OSError, RuntimeError, ValueError):
        return "Wownero daemon unavailable."
    height = data.get("height") or 0
    target = data.get("target_height") or 0
    synced = data.get("synchronized") is True and height > 1 and not data.get("untrusted")
    peers = (data.get("incoming_connections_count") or 0) + (data.get("outgoing_connections_count") or 0)
    progress = "100%" if synced else f"{height / target:.2%}" if target > height else "unknown progress"
    blocks = f"{height:,}/{target:,} blocks" if target > height else f"height {height:,}"
    return f"{'Synced' if synced else 'Unsynced'} · {blocks} · {progress} · {peers} peers"


def start(profile):
    binary = (Path(profile["software_dir"]) if profile["software_dir"] else TOOLS) / "wownerod"
    path = Path(profile["data_dir"]) if profile["data_dir"] else Path.home() / ".wownero"
    with action_lock():
        if managed() or any(port_open(port) for port in (34567, 34568, 34569)):
            raise RuntimeError("Wownero is already running or one of its local ports is occupied.")
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise RuntimeError("The Wownero daemon executable was not found.")
        call("systemd-run", "--user", "--quiet", "--collect", "--unit", UNIT,
             "--property=Restart=no", "--property=TimeoutStopSec=45s", "--",
             str(binary), "--non-interactive", "--data-dir", str(path),
             "--rpc-bind-ip", "127.0.0.1", "--rpc-bind-port", "34568")
        try:
            wait_until(lambda: port_open(34568), 25)
            info()
        except (OSError, RuntimeError, ValueError):
            call("systemctl", "--user", "stop", UNIT)
            raise
    return status()


def manage(action):
    if action not in {"stop", "restart"}:
        raise ValueError("Unknown daemon action.")
    with action_lock():
        if not managed():
            raise RuntimeError("MEGATRON can manage only the Wownero daemon it started.")
        if port_open(18090) or port_open(34571):
            raise RuntimeError("Stop the Wownero miner before stopping or restarting its node.")
        call("systemctl", "--user", action, UNIT)
        wait_until(lambda: port_open(34568) == (action == "restart"), 25)
    return status() if action == "restart" else "Wownero daemon stopped."


def logs():
    lines = call("journalctl", "--user", "-u", UNIT, "-n", "25", "--no-pager", "-o", "cat").splitlines()
    return "\n".join(line[:240] for line in lines
                     if not any(word in line.lower() for word in ("password", "spendkey", "seed", "mnemonic"))) or "No daemon console entries yet."
