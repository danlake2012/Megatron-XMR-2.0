"""Read-only HashVault wallet and worker telemetry."""
from html import escape
import json
import re

from PySide6.QtCore import QDateTime, QTimer, QUrl, Qt, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QTextBrowser, QLabel, QPushButton, QVBoxLayout, QWidget


def xmr(amount):
    return f"{amount / 10**12:.12f}".rstrip("0").rstrip(".") + " XMR"


class HashVaultTab(QWidget):
    pop_requested = Signal()

    def __init__(self, address):
        super().__init__()
        self.address = address
        self.network = QNetworkAccessManager(self)
        self.pending = set()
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

    def refresh(self):
        for key, label in self.sections.items():
            if not re.fullmatch(r"[48][1-9A-HJ-NP-Za-km-z]{94}", self.address or ""):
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
            if key == "stats":
                pool, revenue = data["collective"], data["revenue"]
                rows = [
                    ("Confirmed balance", xmr(revenue['confirmedBalance'])),
                    ("Pending rewards", xmr(revenue['unconfirmedBalance']['collective']['total'])),
                    ("Payout threshold", xmr(revenue['payoutThreshold'])),
                    ("Paid to wallet", xmr(revenue['totalPaid'])),
                    ("Payments sent", str(revenue['totalPaymentsSent'])),
                    ("Pool hashrate estimate", f"{pool['hashRate']:,} H/s"),
                    ("Valid shares", f"{pool['validShares']:,}"),
                ]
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
            stamp = QDateTime.currentDateTime().toString("hh:mm:ss")
            self.sections[key].setHtml(html + f'<p style="color:#bed2c4">Updated {stamp}</p>')
        except (ValueError, KeyError, TypeError) as error:
            self.sections[key].setPlainText(f"HashVault data unavailable · {error}")
        finally:
            reply.deleteLater()
