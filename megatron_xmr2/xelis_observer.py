"""Dockable, read-only Xelis mining telemetry."""
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)


class XelisObserver(QWidget):
    pop_requested = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("xelDashboard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet("""
            QWidget#xelDashboard {background:#0c2224}
            QLabel {color:#d1ebe5;font-size:16px}
            QLabel#title {font-size:26px;font-weight:bold;color:#75f3be}
            QLabel#metric {font-size:22px;color:white;font-weight:bold}
            QFrame#panel {background:#173336;border:1px solid #325451;border-radius:8px}
            QPushButton {background:#24594c;color:white;border-radius:5px;padding:8px 16px}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        header = QHBoxLayout()
        title = QLabel("Xelis · NonceWard Solo")
        title.setObjectName("title")
        header.addWidget(title)
        header.addStretch()
        self.pop = QPushButton("Pop out")
        self.pop.clicked.connect(self.pop_requested)
        header.addWidget(self.pop)
        layout.addLayout(header)
        panel = QFrame()
        panel.setObjectName("panel")
        stats = QGridLayout(panel)
        self.metrics = []
        for col, label in enumerate(("Farm hashrate", "Pool shares · last hour", "Solo blocks found")):
            stats.addWidget(QLabel(label), 0, col)
            value = QLabel("—")
            value.setObjectName("metric")
            stats.addWidget(value, 1, col)
            self.metrics.append(value)
        self.values = []
        for col, label in enumerate(("Current XEL price", "Estimated per solo block", "Pool owed / total paid")):
            stats.addWidget(QLabel(label), 2, col)
            value = QLabel("—")
            stats.addWidget(value, 3, col)
            self.values.append(value)
        layout.addWidget(panel)
        self.grid = QGridLayout()
        for col, label in enumerate(("Worker", "Hashrate", "CPU temperature")):
            self.grid.addWidget(QLabel(label), 0, col)
        layout.addLayout(self.grid)
        self.rows = {}
        self.status = QLabel("Waiting for worker and pool readings")
        layout.addWidget(self.status)
        layout.addStretch()

    def update_readings(self, payload):
        workers = {k: v for k, v in (payload or {}).items() if k != "pool"}
        for name in workers:
            if name not in self.rows:
                cells = [QLabel(name), QLabel(), QLabel()]
                for col, cell in enumerate(cells):
                    self.grid.addWidget(cell, len(self.rows)+1, col)
                self.rows[name] = cells
        reporting = [v for v in workers.values() if v is not None]
        pool = (payload or {}).get("pool") or {}
        self.metrics[0].setText(f"{sum(v['khs'] for v in reporting):.2f} kH/s" if reporting else "—")
        for metric, key in zip(self.metrics[1:], ("shares", "blocks")):
            metric.setText(f"{pool[key]:,}" if key in pool else "—")
        price = pool.get("usd")
        def valuation(key):
            amount = pool.get(key)
            if amount is None:
                return "—"
            usd = "USD unavailable" if price is None else f"${amount*price:,.4f}"
            return f"{amount:.8f}".rstrip("0").rstrip(".") + f" XEL · {usd}"
        quoted = datetime.fromtimestamp(pool["quote_time"]).strftime("%H:%M") if price is not None else ""
        self.values[0].setText(f"${price:.5f} · {quoted}" if price is not None else "Quote unavailable")
        self.values[1].setText(valuation("block_xel"))
        self.values[2].setText(valuation("owed") + " / " + valuation("paid"))
        for name, (_, speed, temp) in self.rows.items():
            row = workers.get(name)
            speed.setText(f"{row['khs']:.2f} kH/s" if row else "No reading")
            temp.setText(f"{row['temp']:.1f} °C" if row and row.get("temp") is not None else "—")
        self.status.setText(f"{len(reporting)} workers reporting" + ("" if pool else " · Pool counters unavailable"))
