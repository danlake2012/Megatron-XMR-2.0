"""Coin metadata for the dashboard view."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Coin:
    ticker: str
    name: str
    algorithm: str
    telemetry_available: bool


MONERO = Coin("XMR", "Monero", "RandomX", True)
ZEPHYR = Coin("ZEPH", "Zephyr", "RandomX", True)
WOWNERO = Coin("WOW", "Wownero", "RandomWOW · rx/wow", True)
VERUS = Coin("VRSC", "Verus", "VerusHash 2.2", True)
XELIS = Coin("XEL", "Xelis", "XelisHash v3", True)
COINS = {coin.ticker: coin for coin in (MONERO, ZEPHYR, WOWNERO, VERUS, XELIS)}
