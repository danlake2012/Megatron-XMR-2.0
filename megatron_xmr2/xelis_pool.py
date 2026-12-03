"""Read address-specific Solo counters from NonceWard's public miner lookup."""
from html.parser import HTMLParser
from pathlib import Path
import json
import math
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class LookupText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, text):
        if text.strip():
            self.parts.append(text.strip())


class XelisPool:
    def __init__(self):
        self.next_check = 0
        self.snapshot = None

    def read(self):
        if time.monotonic() < self.next_check:
            return self.snapshot
        self.next_check = time.monotonic() + 60
        try:
            address = (Path.home()/".local/share/lakeops/xelis/receiving-address").read_text().strip()
            if not re.fullmatch(r"xel:[a-z0-9]+", address):
                raise ValueError("Invalid address")
            query = urlencode({"tab": "miner", "address": address})
            request = Request("https://pool.nonceward.com/xelis?" + query, headers={"User-Agent":"MEGATRON/2"})
            with urlopen(request, timeout=8) as response:
                parser = LookupText()
                parser.feed(response.read(2000000).decode())
            parts = parser.parts
            anchor = parts.index("Your Solo effort")
            section = parts[max(0, anchor-24):anchor]
            counts = section[section.index("Accepted shares")+1].replace(",", "").split("/")
            if len(counts) != 3:
                raise ValueError("Unknown window")
            self.snapshot = dict(shares=int(counts[1]), blocks=int(parts[parts.index("Blocks found", anchor)+1].replace(",", "")))
        except (ValueError, IndexError, OSError):
            self.snapshot = None
        if self.snapshot is not None:
            for label, key in (("Owed (98.5% of matured blocks)", "owed"), ("Total paid", "paid")):
                if label in parts[anchor:]:
                    amount = re.fullmatch(r"([0-9,.]+) XEL", parts[parts.index(label, anchor)+1])
                    if amount:
                        self.snapshot[key] = float(amount[1].replace(",", ""))
            try:
                url = "https://api.coingecko.com/api/v3/simple/price?ids=xelis&vs_currencies=usd&include_last_updated_at=true"
                with urlopen(url, timeout=5) as response:
                    quote = json.load(response)["xelis"]
                if 0 <= time.time()-quote["last_updated_at"] < 3600 and math.isfinite(quote["usd"]) and quote["usd"] > 0:
                    self.snapshot["usd"] = quote["usd"]
                    self.snapshot["quote_time"] = quote["last_updated_at"]
            except (OSError, ValueError, KeyError, TypeError):
                pass
            try:
                request = Request("https://node.xelis.io/json_rpc", data=b'{"jsonrpc":"2.0","id":1,"method":"get_info"}',
                                  headers={"Content-Type": "application/json", "User-Agent": "MEGATRON/2"})
                with urlopen(request, timeout=5) as response:
                    network = json.load(response)["result"]
                    reward = network["miner_reward"]
                    self.snapshot["difficulty"] = int(network["difficulty"])
                self.snapshot["block_xel"] = reward / 100_000_000 * 0.985
            except (OSError, ValueError, KeyError, TypeError):
                pass
        return self.snapshot
