"""Read the Lakeops P2Pool node's local data API."""
import json
import math
import os
import time
from pathlib import Path

from .zephyr import request


def snapshot(directory):
    try:
        node = request("http://127.0.0.1:18081/get_info", timeout=3)
        node_status = "Unavailable"
        if node.get("status") == "OK":
            node_status = "Synced" if node.get("synchronized") else "Syncing"
            node_status += f" · height {node['height']:,}"
    except (OSError, ValueError, KeyError, RuntimeError, TypeError):
        node_status = "Unavailable"

    return {"node": node_status, **stratum_snapshot(directory)}


def stratum_snapshot(directory):
    result = {"stats": {}}
    try:
        path = Path(directory) / "local" / "stratum"
        with path.open() as stream:
            modified = os.fstat(stream.fileno()).st_mtime
            data = json.load(stream)
        if not isinstance(data, dict) or type(data.get("connections")) is not int:
            raise ValueError
        age = time.time() - modified
        if not 0 <= age <= 180:
            result["status"] = "Telemetry stale · last written " + time.strftime("%b %d at %H:%M", time.localtime(modified))
            return result
        for key in ("connections", "hashrate_15m", "total_stratum_shares", "shares_found"):
            value = data.get(key)
            if type(value) in (int, float) and math.isfinite(value) and value >= 0:
                result["stats"][key] = value
        workers = data.get("workers", [])
        if isinstance(workers, list):
            # Local Stratum API encodes endpoint, uptime, difficulty, rate, name.
            result["workers"] = [parts[4] for row in workers if isinstance(row, str)
                                 and len(parts := row.split(",", 4)) == 5]
        result["status"] = "Receiving local pool data"
    except FileNotFoundError:
        result["status"] = "Awaiting P2Pool · select the data API folder of your running node."
    except (OSError, ValueError):
        result["status"] = "Unable to read local/stratum in the selected folder."
    return result
