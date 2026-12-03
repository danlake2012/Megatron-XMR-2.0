"""Local wallet valuation using a public WOW/USD reference quote."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import time

from PySide6.QtCore import QSettings, QThreadPool, QTimer, Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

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
            #wowObserver {background:#0b2018;}
            QLabel {color:#e0efe5;font-size:17px;}
            QLabel[metric="true"] {background:#16372a;color:#ffe3a0;border-radius:8px;
                padding:16px;font-size:24px;font-weight:bold;}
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
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch()
        self.timer = QTimer(self)
        self.timer.setInterval(60000)
        self.timer.timeout.connect(self.refresh)
        self.render()

    def record_balance(self, wallet, balance):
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
