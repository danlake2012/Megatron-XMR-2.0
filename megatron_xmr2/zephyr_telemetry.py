"""Zephyr-only network metrics, estimates, and local hashrate history."""
import math
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from statistics import median

from .farm import local_temp
from .zephyr import ATOMIC, ZEPH_RPC, daemon_info, ready, request, rpc, zephyr_mining_status

PRICE_URL = ("https://api.coingecko.com/api/v3/simple/price?"
             "ids=zephyr-protocol&vs_currencies=usd&include_last_updated_at=true")


def positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def estimates(rate, difficulty, reward, price, watts, tariff):
    daily = rate * 86400 / difficulty if positive(rate) and positive(difficulty) else None
    probabilities = [-math.expm1(-daily * days) if daily is not None else None for days in (1, 7, 30)]
    value = reward * price if positive(reward) and positive(price) else None
    gross = daily * value if daily is not None and value is not None else None
    cost = (watts * tariff * 24 / 1000 if positive(watts) and
            type(tariff) in (int, float) and math.isfinite(tariff) and tariff >= 0 else None)
    return {"probabilities": probabilities, "expected": daily,
            "wait": 1 / daily if daily else None, "block_value": value,
            "gross": gross, "cost": cost,
            "net": gross - cost if gross is not None and cost is not None else None}


class HashrateWindow:
    """Keep a short rolling median for one active thread profile."""
    def __init__(self):
        self.samples = []
        self.profile = None

    def observe(self, active, threads, rate, now):
        if not active or threads != self.profile:
            self.samples.clear()
            self.profile = threads if active else None
        self.samples = [(t, value) for t, value in self.samples if now - t <= 180]
        if not active or type(rate) not in (int, float) or not math.isfinite(rate) or rate < 0:
            return None, 0
        self.samples.append((now, rate))
        return median(value for _, value in self.samples), len(self.samples)


def hashrate_history(history_path, rate, now):
    if not history_path.exists() and not positive(rate):
        return [], {}
    history_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(history_path, timeout=2)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS samples (ts INTEGER PRIMARY KEY, rate REAL NOT NULL)")
        if positive(rate):
            db.execute("INSERT OR REPLACE INTO samples VALUES (?,?)", (int(now)//60*60,rate))
        days = db.execute("SELECT ts,rate FROM samples WHERE ts>=? ORDER BY ts",
                          (int(now)-86400,)).fetchall()
        summary = {}
        for period in (1, 7, 30):
            count, average = db.execute("SELECT COUNT(*),AVG(rate) FROM samples WHERE ts>=?",
                                        (int(now)-period*86400,)).fetchone()
            summary[f"{period}d" if period != 1 else "24h"] = {
                "avg": average, "samples": count, "coverage_pct": round(100*count/(period*1440), 1)
            }
    return [{"ts": ts, "rate": value} for ts, value in days], summary


class ZephyrTelemetry:
    def __init__(self, history_path=None):
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
        self.history_path = history_path or root / "megatron-xmr2/hashrate-history-zeph.sqlite3"
        self.quoted = None
        self.quote_attempt = 0
        self.hashrate = HashrateWindow()

    def price(self, now):
        if now - self.quote_attempt >= 300:
            self.quote_attempt = now
            self.quoted = None
            try:
                quote = request(PRICE_URL).get("zephyr-protocol", {})
                price, ts = quote.get("usd"), quote.get("last_updated_at")
                if positive(price) and positive(ts) and -300 < now - ts <= 3600:
                    self.quoted = price, ts
            except (OSError, ValueError, AttributeError, RuntimeError):
                pass
        if self.quoted and now - self.quoted[1] <= 3600:
            return self.quoted[0]
        return None

    def history(self, rate, now):
        return hashrate_history(self.history_path, rate, now)

    def snapshot(self, electricity, zephyr_power):
        now = time.time()
        node, synced, difficulty, reward, interval = {}, False, None, None, None
        try:
            node = daemon_info()
            synced = ready(node)
            if synced:
                difficulty = node.get("difficulty")
                if node.get("wide_difficulty"):
                    difficulty = int(node["wide_difficulty"], 16)
                interval = node.get("target")
                block = rpc(ZEPH_RPC, "getlastblockheader").get("block_header", {})
                timestamp = block.get("timestamp")
                if (not block.get("orphan_status") and positive(block.get("reward")) and
                        positive(timestamp) and -300 < now - timestamp < 3600):
                    reward = block["reward"] / ATOMIC
        except (OSError, ValueError, RuntimeError, AttributeError):
            pass
        raw_rate, mining = None, {}
        try:
            mining = zephyr_mining_status()
            if mining["active"]:
                raw_rate = mining.get("speed")
        except (OSError, ValueError, RuntimeError):
            pass
        active = mining.get("active", False)
        rate, samples = self.hashrate.observe(active, mining.get("threads_count"), raw_rate, now)
        price = self.price(now) if synced else None
        history, summary = self.history(raw_rate, now)
        values = estimates(rate, difficulty, reward, price, zephyr_power,
                           electricity.get("rate_usd_kwh", 0.1174))
        return {
            **values, "height": node.get("height"), "target_height": node.get("target_height"),
            "synced": synced, "peers": (node.get("incoming_connections_count") or 0) +
            (node.get("outgoing_connections_count") or 0), "rate": rate, "raw_rate": raw_rate, "rate_samples": samples,
            "mining_active": active, "temp": local_temp(),
            "reward": reward, "price": price, "history": history, "summary": summary,
            "difficulty": difficulty if positive(difficulty) else None,
            "interval": interval if positive(interval) else None,
        }


class SyncProgress:
    """Estimate sync speed over recent observed block heights."""
    def __init__(self):
        self.samples = []

    def observe(self, data, now):
        if not data:
            self.samples.clear()
            return None
        height = data.get("height") or 0
        target = data.get("target_height") or 0
        synced = ready(data)
        goal = height if synced else target if target >= height and target > 0 else None
        if self.samples and height < self.samples[-1][1]:
            self.samples.clear()
        self.samples = [(t, h) for t, h in self.samples if t >= now - 60]
        self.samples.append((now, height))
        start, first_height = self.samples[0]
        elapsed = now - start
        speed = (height - first_height) / elapsed if elapsed >= 5 and height > first_height else None
        remaining = goal - height if goal is not None else None
        return {"height": height, "target": goal, "synced": synced, "speed": speed,
                "remaining": remaining,
                "fraction": 1 if synced else height / goal if goal else None,
                "eta": remaining / speed if speed and remaining and not synced else None}
