"""Local wallet valuation using a public WOW/USD reference quote."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from html import escape
import time
import json

from PySide6.QtWebEngineWidgets import QWebEngineView

from PySide6.QtCore import QUrl, QSettings, QThreadPool, QTimer, Qt, Signal
from PySide6.QtWidgets import QTextEdit, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .wow_price import MAX_AGE, WowPrice
from .zephyr_dialog import Job


class WowObserver(QWidget):
    pop_requested = Signal()

    def __init__(self, open_settings):
        super().__init__()
        self.settings = QSettings("Lakeops", "Megatron")
        self.market = WowPrice()
        self.job = None
        self.quote = None
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setObjectName("wowObserver")
        self.setStyleSheet("#wowObserver {background:#edf2fb} QLabel {color:#233d62} QPushButton {background:white;color:#194aa3;padding:5px 12px}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 6)
        header = QHBoxLayout()
        header.addStretch()
        settings = QPushButton("WOW settings")
        settings.clicked.connect(open_settings)
        header.addWidget(settings)
        self.pop = QPushButton("Pop out")
        self.pop.clicked.connect(self.pop_requested)
        header.addWidget(self.pop)
        layout.addLayout(header)
        self.view = QWebEngineView()
        self.page_ready = False
        self.dashboard = {}
        self.view.loadFinished.connect(self.page_loaded)
        self.view.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1]/"web/wownero.html")))
        layout.addWidget(self.view, 4)
        self.sync_status = QLabel("Waiting for node")
        layout.addWidget(self.sync_status)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        heading = QHBoxLayout()
        heading.addWidget(QLabel("WOWNERO  /  ACTIVITY CONSOLE"))
        heading.addStretch()
        self.follow = QPushButton("Follow live")
        self.follow.setCheckable(True)
        self.follow.setChecked(True)
        heading.addWidget(self.follow)
        layout.addLayout(heading)
        self.console = QTextEdit()
        self.console.setReadOnly(True)
        self.console.setAccessibleName("Wownero activity log")
        self.console.setStyleSheet("background:#020905;color:#7bffa8;border:1px solid #399f74;"
                                   "font-family:monospace;font-size:15px;padding:6px;")
        self.console.document().setMaximumBlockCount(400)
        self.follow.toggled.connect(self.follow_changed)
        layout.addWidget(self.console, 1)
        self.previous_node = None
        self.last_sample = 0
        self.log_event("SYSTEM", "Waiting for Wownero telemetry")
        self.timer = QTimer(self)
        self.timer.setInterval(60000)
        self.timer.timeout.connect(self.refresh)
        self.render()

    def page_loaded(self, ok):
        self.page_ready = ok
        self.render()

    def paint_dashboard(self):
        if self.page_ready:
            self.view.page().runJavaScript("render("+json.dumps(self.dashboard)+")")

    def follow_changed(self, enabled):
        if enabled:
            bar = self.console.verticalScrollBar()
            bar.setValue(bar.maximum())

    def log_event(self, source, message):
        colors = {"NODE": "#69eaff", "WALLET": "#ffe582", "REWARD": "#ffadfa", "ERROR": "#ff9090"}
        color = colors.get(source, "#7bffa8")
        bar = self.console.verticalScrollBar()
        old = bar.value()
        stamp = datetime.now().strftime("%H:%M:%S")
        self.console.append(f'<span style="color:{color}">{stamp} &nbsp; <b>{escape(source)}</b>'
                            f' &nbsp; {escape(message)}</span>')
        bar.setValue(bar.maximum() if self.follow.isChecked() else old)

    def record_telemetry(self, data, names):
        node = data.get("height"), data.get("synced"), data.get("peers")
        height, synced, _ = node
        target = data.get("target") or 0
        if not height:
            text = "Node unavailable"
        elif synced:
            text = f"Node synced · block {height:,}"
        elif target > height:
            percent = (height * 1000 // target) / 10
            text = f"Node syncing · {percent:.1f}% · {height:,} / {target:,}"
        else:
            text = f"Node syncing · block {height:,} · awaiting target"
        self.sync_status.setText(text)
        if node != self.previous_node:
            height, synced, peers = node
            self.log_event("NODE" if height else "ERROR",
                       f"{'Synced' if synced else 'Syncing'} · height {height:,} · {peers} peers"
                       if height else "Wownero daemon unavailable")
            self.previous_node = node
        rows = [("MEGATRON", data.get("local_rate"), data.get("temp"))]
        for worker in data.get("workers", []):
            rows.append((names.get(worker["host"], worker["host"]), worker["rate"], worker["temp"]))
        self.dashboard.update(workers=rows, rate=data.get("rate"), difficulty=data.get("difficulty"),
                              blocks=(data.get("wallet") or {}).get("blocks"),
                              today=(data.get("wallet") or {}).get("blocks_today"))
        self.paint_dashboard()
        if time.monotonic() - self.last_sample < 15:
            return
        self.last_sample = time.monotonic()
        for name, rate, temp in rows:
            text = f"{rate:,.0f} H/s" if rate is not None else "Hashrate unavailable"
            if isinstance(temp, (int, float)):
                text += f" · {temp:.1f} °C"
            self.log_event("WORKER", f"{name} · {text}")

    def record_balance(self, wallet, balance):
        self.log_event("WALLET", f"Verified balance · {balance} WOW")
        self.settings.setValue("wowObserver/lastBalance", [Path(wallet).name, str(balance), str(int(time.time()))])
        self.render()

    def render(self):
        snapshot = self.settings.value("wowObserver/lastBalance")
        price = self.quote and self.quote["usd"] if self.quote and time.time() - self.quote["time"] <= MAX_AGE else None
        balance = Decimal(snapshot[1]) if snapshot else None
        self.dashboard.update(balance=str(balance) if snapshot else None, price=price,
                              usd=float(balance * Decimal(str(price))) if price and snapshot else None)
        self.paint_dashboard()
        status = (f"Last verified balance · {snapshot[0]} · {datetime.fromtimestamp(int(snapshot[2])):%b %d, %I:%M %p}"
                  if snapshot else "Open your existing wallet in WOW settings to show its balance.")
        if price:
            market = self.quote.get("market")
            source = f"Neroswap spot estimate · {market} · thin market" if market else "Neroswap reference price"
            status += f"\n{source} · {datetime.fromtimestamp(self.quote['time']):%b %d, %I:%M %p}"
        self.status.setText(status)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        self.render()
        if self.job is None:
            self.job = Job(self.market.current)
            self.job.signals.done.connect(self.received)
            QThreadPool.globalInstance().start(self.job)

    def received(self, quote, error):
        self.job = None
        self.quote = quote
        self.render()
