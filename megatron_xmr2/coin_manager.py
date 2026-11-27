"""Persist the selected dashboard view independently from miner settings."""
import json
import os
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from .coin_registry import COINS, MONERO


class CoinSelection:
    def __init__(self, path=None):
        config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        self.path = Path(path) if path is not None else config_home / "megatron-xmr2/coins.json"
        self.selected = MONERO.ticker
        self.error = ""
        try:
            ticker = self._read().get("selected_coin", MONERO.ticker)
            if not isinstance(ticker, str) or ticker not in COINS:
                raise ValueError("Saved coin is unsupported.")
            self.selected = ticker
        except (OSError, ValueError):
            self.error = "Could not read coin preferences. Showing Monero."

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict):
            raise ValueError("Coin preferences must be a JSON object.")
        return data

    def select(self, ticker):
        if not isinstance(ticker, str) or ticker not in COINS:
            raise ValueError("Unsupported coin selection.")
        if ticker == self.selected and not self.error:
            return
        data = self._read()
        data["selected_coin"] = ticker
        self._save(data)
        self.selected = ticker
        self.error = ""

    def zephyr_profile(self):
        try:
            profile = self._read().get("zephyr_profile", {})
        except (OSError, ValueError):
            profile = {}
        if not isinstance(profile, dict):
            profile = {}
        threads = profile.get("threads")
        return {"threads": threads if type(threads) is int and threads > 0 else 14,
                "huge_pages": profile.get("huge_pages") is not False,
                "watts": profile.get("watts")}

    def save_zephyr_profile(self, threads, huge_pages, watts=None):
        if (type(threads) is not int or threads < 1 or type(huge_pages) is not bool
                or (watts is not None and (type(watts) not in (int, float) or not 0 < watts <= 10000))):
            raise ValueError("Invalid Zephyr mining profile.")
        data = self._read()
        data["zephyr_profile"] = {"threads": threads, "huge_pages": huge_pages, "watts": watts}
        self._save(data)

    def wownero_profile(self):
        try:
            profile = self._read().get("wownero_profile", {})
        except (OSError, ValueError):
            profile = {}
        if not isinstance(profile, dict):
            profile = {}
        threads = profile.get("threads")
        watts = profile.get("watts")
        return {
            "threads": threads if type(threads) is int and 1 <= threads <= 1024 else None,
            "watts": watts if type(watts) in (int, float) and 0 < watts <= 10000 else None,
            "software_dir": profile.get("software_dir", "") if isinstance(profile.get("software_dir"), str) else "",
            "data_dir": profile.get("data_dir", "") if isinstance(profile.get("data_dir"), str) else "",
        }

    def save_wownero_profile(self, threads, watts, software_dir, data_dir):
        if threads is not None and (type(threads) is not int or not 1 <= threads <= 1024):
            raise ValueError("Invalid Wownero thread count.")
        if watts is not None and (type(watts) not in (int, float) or not 0 < watts <= 10000):
            raise ValueError("Invalid Wownero system power.")
        paths = [value.strip() for value in (software_dir, data_dir)]
        if any(value and (not Path(value).is_absolute() or "\x00" in value) for value in paths):
            raise ValueError("Enter absolute Wownero paths or leave the fields blank.")
        data = self._read()
        data["wownero_profile"] = dict(threads=threads, watts=watts, software_dir=paths[0], data_dir=paths[1])
        self._save(data)

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                    prefix=".coins-", delete=False) as stream:
                temp = Path(stream.name)
                json.dump(data, stream, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            temp.replace(self.path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def public_state(self):
        return {"selected": self.selected, "coins": [asdict(coin) for coin in COINS.values()],
                "error": self.error}
