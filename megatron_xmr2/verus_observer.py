"""Read-only VerusFarm balances and local credit history."""
from concurrent.futures import ThreadPoolExecutor
import json
import math
import re
import sqlite3
import time
from pathlib import Path
from urllib.request import Request, urlopen

from PySide6.QtCore import QThreadPool, QTimer, QUrl, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget
from PySide6.QtWebEngineWidgets import QWebEngineView

from .zephyr_dialog import Job

COINS = {"verus": "VRSC", "chips": "CHIPS", "varrr": "vARRR", "vdex": "vDEX"}


def payout_address(config):
    address = config.get("verusfarm_address", "")
    if re.fullmatch(r"R[1-9A-HJ-NP-Za-km-z]{33}", address):
        return address
    for proc in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = proc.read_bytes().decode().split("\0")
            if "stratum+tcp://verus.farm:9999" in args:
                address = args[args.index("-u") + 1].split(".")[0]
                if re.fullmatch(r"R[1-9A-HJ-NP-Za-km-z]{33}", address):
                    return address
        except (OSError, UnicodeError, ValueError, IndexError):
            continue
    raise ValueError("Waiting for a configured VerusFarm payout address")


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "MEGATRON/2"}), timeout=30) as response:
        return json.load(response)


RESERVES = {
    "VRSC": "i5w5MuNik5NtLcYmNzcvaoixooEebB6MGV",
    "CHIPS": "iJ3WZocnjG9ufv7GKUA4LijQno5gTMb7tP",
    "vARRR": "iExBJfZYK7KREDpuhj6PzZBzqMAKaFg7d2",
    "vDEX": "iHog9UCTrn95qpUBFCZ7kKz7qWdMA8MQ6N",
}


def bridge_ratio(coin):
    request = Request("https://api.verus.services",
                      data=json.dumps({"method": "getcurrency", "params": ["Bridge." + coin]}).encode(),
                      headers={"Content-Type": "application/json", "User-Agent": "MEGATRON/2"})
    try:
        with urlopen(request, timeout=10) as response:
            state = json.load(response)["result"]["bestcurrencystate"]
        reserves = {r["currencyid"]: r["priceinreserve"] for r in state["reservecurrencies"]}
        ratio = reserves[RESERVES["VRSC"]] / reserves[RESERVES[coin]]
        if math.isfinite(ratio) and ratio > 0:
            return ratio
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        pass
    return None


def earnings(config, path):
    address = payout_address(config)
    data = fetch("https://verus.farm/api/worker_balances?" + address)
    if not isinstance(data, list):
        raise ValueError("Invalid pool response")
    now = int(time.time())
    rows = {}
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS verus_credit(wallet TEXT, coin TEXT, ts INTEGER, total REAL, PRIMARY KEY(wallet,coin,ts))")
        for item in data:
            coin = COINS.get(item["name"].lower())
            if not coin:
                continue
            balance, paid = float(item["totalBalance"]), float(item["totalPaid"])
            if not all(math.isfinite(n) and n >= 0 for n in (balance, paid)):
                continue
            total = balance + paid
            db.execute("INSERT OR REPLACE INTO verus_credit VALUES(?,?,?,?)", (address, coin, now, total))
            base, ts = db.execute("SELECT total,ts FROM verus_credit WHERE wallet=? AND coin=? AND ts>=? ORDER BY ts LIMIT 1", (address, coin, now-86400)).fetchone()
            hours = (now-ts)/3600
            gain = total-base
            rows[coin] = dict(balance=balance, paid=paid, hours=hours,
                              actual=gain if hours>=23.95 and gain>=0 else None,
                              daily=gain*24/hours if hours>=1 and gain>=0 else None)
        db.execute("DELETE FROM verus_credit WHERE ts<?", (now-2*86400,))
    price = None
    try:
        quote = fetch("https://api.coingecko.com/api/v3/simple/price?ids=verus-coin&vs_currencies=usd&include_last_updated_at=true")["verus-coin"]
        if 0 <= time.time()-quote["last_updated_at"] < 3600 and quote["usd"] > 0:
            price = quote["usd"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    prices = {}
    if price is not None:
        prices["VRSC"] = price
        with ThreadPoolExecutor(max_workers=3) as executor:
            sidechains = ["CHIPS", "vARRR", "vDEX"]
            for coin, ratio in zip(sidechains, executor.map(bridge_ratio, sidechains)):
                if ratio is not None:
                    prices[coin] = price * ratio
    return dict(coins=rows, prices=prices, ts=now)


class VerusObserver(QWidget):
    pop_requested = Signal()

    def __init__(self, config, history):
        super().__init__()
        self.config, self.history = config, history
        self.job = None
        self.state = {}
        self.ready = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.setStyleSheet("background:#edf2fb;color:#173564")
        bar = QHBoxLayout()
        bar.addStretch()
        self.pop = QPushButton("Pop out")
        self.pop.clicked.connect(self.pop_requested)
        bar.addWidget(self.pop)
        layout.addLayout(bar)
        self.view = QWebEngineView()
        layout.addWidget(self.view)
        self.view.loadFinished.connect(self.loaded)
        self.view.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1]/"web/verus.html")))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(120000)
        self.refresh()

    def loaded(self, ok):
        self.ready = ok
        self.paint_data()

    def workers(self, rows):
        self.state["workers"] = rows or {}
        self.paint_data()

    def refresh(self):
        if self.job is None:
            self.job = Job(lambda: earnings(self.config, self.history))
            self.job.signals.done.connect(self.received)
            QThreadPool.globalInstance().start(self.job)

    def received(self, result, error):
        self.job = None
        if result:
            self.state["pool"] = result
        self.state["error"] = bool(error)
        self.paint_data()

    def paint_data(self):
        if self.ready:
            self.view.page().runJavaScript("render("+json.dumps(self.state)+")")
