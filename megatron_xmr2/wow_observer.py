"""Local wallet valuation using a public WOW/USD reference quote."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from html import escape
import time

from PySide6.QtCore import QSettings, QThreadPool, QTimer, Qt, Signal
from PySide6.QtWidgets import QTextEdit, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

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
        self.setStyleSheet("""
            #wowObserver {background:#020a08;}
            QLabel {color:#e0efe5;font-size:17px;}
            QLabel[metric="true"] {background:#071c16;color:#ffe3a0;border-radius:8px;
                border:1px solid #399f74;padding:10px;font-size:24px;font-weight:bold;}
            QPushButton {background:#24523e;color:#fff1c6;padding:8px 16px;border-radius:5px;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        header = QHBoxLayout()
        title = QLabel("Wownero · Wallet")
        title.setStyleSheet("color:#f5d078;font-size:28px;font-weight:bold;")
        header.addWidget(title)
        header.addStretch()
        settings = QPushButton("WOW settings")
        settings.clicked.connect(open_settings)
        header.addWidget(settings)
        self.pop = QPushButton("Pop out")
        self.pop.clicked.connect(self.pop_requested)
        header.addWidget(self.pop)
        layout.addLayout(header)
        grid = QGridLayout()
        layout.addLayout(grid)
        self.values = []
        for row, caption in enumerate(("Wallet balance", "Estimated value in USD", "Market price per WOW")):
            grid.addWidget(QLabel(caption), row, 0)
            value = QLabel("—")
            value.setProperty("metric", True)
            grid.addWidget(value, row, 1)
            self.values.append(value)
        self.sync_status = QLabel("Node sync · awaiting update")
        self.sync_status.setWordWrap(True)
        grid.addWidget(self.sync_status, 0, 2)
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
        if time.monotonic() - self.last_sample < 15:
            return
        self.last_sample = time.monotonic()
        rows = [("MEGATRON", data.get("local_rate"), data.get("temp"))]
        for worker in data.get("workers", []):
            rows.append((names.get(worker["host"], worker["host"]), worker["rate"], worker["temp"]))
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
        self.values[0].setText(f"{balance:,f} WOW" if snapshot else "Awaiting wallet")
        self.values[1].setText(f"≈ ${balance * Decimal(str(price)):,.2f}" if price and snapshot else "—")
        self.values[2].setText(f"${price:,.6f}" if price else "Unavailable")
        status = (f"Last verified balance · {snapshot[0]} · {datetime.fromtimestamp(int(snapshot[2])):%b %d, %I:%M %p}"
                  if snapshot else "Open your existing wallet in WOW settings to show its balance.")
        if price:
            status += f"\nNeroswap reference price · {datetime.fromtimestamp(self.quote['time']):%b %d, %I:%M %p}"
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
