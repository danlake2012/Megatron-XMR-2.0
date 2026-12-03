"""Read-only HashVault wallet and worker telemetry."""
from html import escape
import json
import math
import re
import time

from PySide6.QtCore import QSettings, QThreadPool, QRectF, QDateTime, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QTextBrowser, QLabel, QPushButton, QVBoxLayout, QWidget

from .nano_observer import usd_estimate, xmr_usd_quote
from .zephyr_dialog import Job


def xmr(amount, quote=None):
    return f"{amount / 10**12:.12f}".rstrip("0").rstrip(".") + " XMR · " + usd_estimate(amount / 10**12, quote)


class ThresholdDial(QWidget):
    def __init__(self, caption):
        super().__init__()
        self.caption = caption
        self.setMinimumHeight(108)
        self.set_value(None)

    def set_value(self, fraction):
        self.fraction = fraction
        self.value = "—" if fraction is None else (
            "100%" if fraction >= 1 else f"{math.floor(fraction * 1000) / 10:g}%"
        )
        self.setAccessibleName(f"{self.caption}: {self.value}")
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min(self.width() / 160, self.height() / 108)
        painter.translate((self.width() - 160 * scale) / 2, (self.height() - 108 * scale) / 2)
        painter.scale(scale, scale)
        arc = QRectF(32, 9, 96, 96)
        for color, fraction in (("#345144", 1), ("#f5d078", min(1, self.fraction or 0))):
            painter.setPen(QPen(QColor(color), 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(arc, 205 * 16, -round(230 * 16 * fraction))
        font = self.font()
        for rect, text, size in ((QRectF(0, 32, 160, 40), self.value, 22),
                                 (QRectF(0, 80, 160, 26), self.caption, 14)):
            font.setPixelSize(size)
            painter.setFont(font)
            painter.setPen(QColor("#e4f2e9"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.end()


class HashVaultTab(QWidget):
    pop_requested = Signal()

    def __init__(self, address):
        super().__init__()
        self.address = address
        self.settings = QSettings("Lakeops", "Megatron")
        self.history_key = f"hashvault/{address}/firstActivity"
        self.network = QNetworkAccessManager(self)
        self.pending = set()
        self.quote = self.quote_job = self.last_stats = None
        self.setObjectName("hashvault")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet("""
            QWidget#hashvault {background:#0b2018;}
            QLabel {color:#f1ece0;font-size:18px;}
            QTextBrowser {background:#132e24;color:#f0f7ef;border:1px solid #456754;
                          border-radius:10px;padding:16px;font-size:16px;}
            QPushButton {background:#24523e;color:#fff1c6;border:1px solid #69927a;
                         border-radius:6px;padding:9px 20px;}
            QPushButton:hover {background:#32684f;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(16)
        header = QHBoxLayout()
        title = QLabel("HashVault · Monero")
        title.setStyleSheet("color:#f5d078;font-size:28px;font-weight:bold;")
        header.addWidget(title)
        header.addStretch()
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        header.addWidget(refresh)
        self.pop = QPushButton("Pop out")
        self.pop.clicked.connect(self.pop_requested)
        header.addWidget(self.pop)
        layout.addLayout(header)
        gauges = QHBoxLayout()
        self.confirmed = ThresholdDial("Confirmed")
        self.projected = ThresholdDial("Including pending")
        self.estimate = QLabel("Loading payout estimate…")
        self.estimate.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.estimate.setWordWrap(True)
        gauges.addWidget(self.confirmed, 1)
        gauges.addWidget(self.estimate, 2)
        gauges.addWidget(self.projected, 1)
        layout.addLayout(gauges)
        self.panels = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.panels.setSpacing(16)
        layout.addLayout(self.panels, 1)
        self.sections = {}
        for key, heading in (("stats", "Wallet and payouts"), ("workers", "Workers")):
            column = QVBoxLayout()
            column.addWidget(QLabel(f"<b>{heading}</b>"))
            panel = QTextBrowser()
            panel.setPlainText("Loading…")
            column.addWidget(panel)
            self.panels.addLayout(column, 1)
            self.sections[key] = panel
        self.timer = QTimer(self)
        self.timer.setInterval(60000)
        self.timer.timeout.connect(self.refresh)

    def update_gauges(self, revenue=None):
        if not revenue or not revenue.get("payoutThreshold"):
            self.confirmed.set_value(None)
            self.projected.set_value(None)
            self.estimate.setText("Payout estimate unavailable")
            return
        goal = revenue["payoutThreshold"]
        balance = revenue["confirmedBalance"]
        pending = revenue["unconfirmedBalance"]["collective"]["total"]
        daily = revenue.get("dailyCredited", 0)
        self.confirmed.set_value(balance / goal)
        self.projected.set_value((balance + pending) / goal)
        remaining = goal - balance
        started = self.settings.value(self.history_key, 0, type=int)
        if remaining <= 0:
            message = "Threshold reached · awaiting pool payment"
        elif balance + pending >= goal:
            message = "Threshold covered once pending rewards confirm"
        elif not started or time.time() - started < 86400:
            message = "Gathering the first 24 hours of earnings for an estimate"
        elif daily > 0:
            hours = remaining * 24 / daily
            duration = f"{hours / 24:.1f} days" if hours >= 48 else f"{max(1, math.ceil(hours))} hr"
            message = f"About {duration} to threshold at the last 24h credit rate"
        else:
            message = "Waiting for credited rewards to estimate timing"
        self.estimate.setText(f"{xmr(max(0, remaining), self.quote)} to threshold\n{message}")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.panels.setDirection(QBoxLayout.Direction.TopToBottom if self.width() < 960
                                 else QBoxLayout.Direction.LeftToRight)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def receive_quote(self, quote, error):
        self.quote_job = None
        if quote:
            self.quote = quote
        if self.last_stats:
            self.render("stats", *self.last_stats)

    def refresh(self):
        if self.quote_job is None and (not self.quote or time.time() - self.quote["time"] > 300):
            self.quote_job = Job(xmr_usd_quote)
            self.quote_job.signals.done.connect(self.receive_quote)
            QThreadPool.globalInstance().start(self.quote_job)
        for key, label in self.sections.items():
            if not re.fullmatch(r"[48][1-9A-HJ-NP-Za-km-z]{94}", self.address or ""):
                self.update_gauges()
                label.setPlainText("Configure a primary Monero payout address to view HashVault activity.")
                continue
            if key in self.pending:
                continue
            request = QNetworkRequest(QUrl(f"https://api.hashvault.pro/v3/monero/wallet/{self.address}/{key}"))
            request.setTransferTimeout(12000)
            reply = self.network.get(request)
            self.pending.add(key)
            reply.finished.connect(lambda k=key, r=reply: self.receive(k, r))

    def receive(self, key, reply):
        self.pending.discard(key)
        try:
            if reply.error() != reply.NetworkError.NoError:
                raise ValueError(reply.errorString())
            data = json.loads(bytes(reply.readAll()))
            stamp = QDateTime.currentDateTime().toString("hh:mm:ss")
            self.render(key, data, stamp)
            if key == "stats":
                self.last_stats = (data, stamp)
        except (ValueError, KeyError, TypeError) as error:
            if key == "stats":
                self.last_stats = None
                self.update_gauges()
            self.sections[key].setPlainText(f"HashVault data unavailable · {error}")
        finally:
            reply.deleteLater()

    def render(self, key, data, stamp):
        if key == "stats":
            pool, revenue = data["collective"], data["revenue"]
            rows = [
                ("Confirmed balance", xmr(revenue['confirmedBalance'], self.quote)),
                ("Pending rewards", xmr(revenue['unconfirmedBalance']['collective']['total'], self.quote)),
                ("Payout threshold", xmr(revenue['payoutThreshold'], self.quote)),
                ("Paid to wallet", xmr(revenue['totalPaid'], self.quote)),
                ("Payments sent", str(revenue['totalPaymentsSent'])),
                ("Pool hashrate estimate", f"{pool['hashRate']:,} H/s"),
                ("Valid shares", f"{pool['validShares']:,}"),
            ]
            if pool["validShares"] and not self.settings.contains(self.history_key):
                self.settings.setValue(self.history_key, int(time.time()))
            self.update_gauges(revenue)
            headers = ()
        else:
            headers = ("Worker", "Status", "Pool estimate", "Valid shares")
            rows = [
                (w['name'], "Offline" if w['offline'] else "Online",
                 f"{w['hashRate']:,} H/s", f"{w['validShares']:,}")
                for w in sorted(data["collective"], key=lambda w: (w['offline'], w['name']))
                if w['validShares'] or not w['offline']
            ]
        html = '<table width="100%" cellspacing="0" cellpadding="8">'
        if headers:
            html += "<tr>" + "".join(f'<td bgcolor="#24523e"><b>{h}</b></td>' for h in headers) + "</tr>"
        for index, row in enumerate(rows):
            background = "#18392c" if index % 2 == 0 else "#132e24"
            html += "<tr>" + "".join(
                f'<td bgcolor="{background}">{escape(value)}</td>' for value in row
            ) + "</tr>"
        html += "</table>" if rows else "</table><p>No workers reported yet.</p>"
        self.sections[key].setHtml(html + f'<p style="color:#bed2c4">Updated {stamp}</p>')
