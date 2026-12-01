"""Cached public WOW/USD reference quote for the mining summary."""
import json
import math
import time
from datetime import datetime
from urllib.request import Request, urlopen

MAX_AGE = 3600
REFRESH_SECONDS = 300


class WowPrice:
    def __init__(self):
        self.next_check = 0
        self.quote = None

    def current(self):
        if time.monotonic() >= self.next_check:
            self.next_check = time.monotonic() + REFRESH_SECONDS
            try:
                req = Request("https://neroswap.com/api/price/wow", headers={"User-Agent": "Megatron-XMR/2.0"})
                with urlopen(req, timeout=4) as response:
                    data = json.load(response)
                price = float(data["priceUsd"])
                stamps = [datetime.fromisoformat(v["updatedAt"].replace("Z", "+00:00")).timestamp()
                          for v in data["venues"] if v.get("eligible") and v.get("fresh")]
                if (data["symbol"] == "WOW" and math.isfinite(price) and price > 0 and stamps
                        and all(-60 <= time.time() - stamp <= MAX_AGE for stamp in stamps)):
                    self.quote = {"usd": price, "time": min(stamps)}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                pass
        if self.quote and -60 <= time.time() - self.quote["time"] <= MAX_AGE:
            return self.quote
        return None
