"""Read-only data from the Nano P2Pool Observer API."""

import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import urlopen

ORIGIN = "https://nano.p2pool.observer"
WALLET = re.compile(r"[48][1-9A-HJ-NP-Za-km-z]{94}")


def get(path):
    with urlopen(f"{ORIGIN}/api/{path}", timeout=8) as response:
        return json.load(response)


def snapshot(address):
    if not WALLET.fullmatch(address):
        raise ValueError("Enter a 95-character Monero primary address or subaddress.")

    with ThreadPoolExecutor(max_workers=6) as pool:
        pool_request = pool.submit(get, "pool_info")
        try:
            miner = get(f"miner_info/{address}?shareEstimates")
        except HTTPError as error:
            if error.code != 404:
                raise
            miner = {}
        chain = pool_request.result()
        side = chain["sidechain"]
        nominal_window = side["max_window_size"]
        windows_per_day = math.ceil(86400 / (nominal_window * side["block_time"]))
        depth = nominal_window * windows_per_day
        miner_id = miner.get("id")
        paths = {
            "positions": f"side_blocks_in_window/{miner_id}?from={side['height']}&window={depth}&noMiner&noMainStatus&noUncles",
            "shares": f"side_blocks?limit=50&miner={miner_id}",
            "orphans": f"side_blocks?limit=10&miner={miner_id}&inclusion=0",
            "blocks": f"found_blocks?limit=10&miner={miner_id}",
            "payouts": f"payouts/{miner_id}?from_timestamp={int(time.time()) - 14 * 86400}",
            "sweeps": f"sweeps/{miner_id}?limit=5",
        }
        lists = dict.fromkeys(paths, [])
        if miner_id:
            requests = {key: pool.submit(get, path) for key, path in paths.items()}
            for key, request in requests.items():
                try:
                    value = request.result()
                    lists[key] = value if isinstance(value, list) else None
                except (OSError, ValueError):
                    lists[key] = None

    return {"miner": miner, "chain": chain, "depth": depth, **lists}


def weights(shares, tip, depth, penalty):
    active = {share["template_id"]: share for share in shares if tip - depth < share["side_height"] <= tip}
    blocks = uncles = weight = 0
    for share in shares:
        parent = share.get("uncle_of")
        included = share["template_id"] in active
        difficulty = share["difficulty"]
        if parent and parent != "0" * 64:
            deduction = difficulty * penalty // 100
            if parent in active:
                weight += deduction
            if included:
                uncles += 1
                weight += difficulty - deduction
        elif included:
            blocks += 1
            weight += difficulty
    return blocks, uncles, weight
