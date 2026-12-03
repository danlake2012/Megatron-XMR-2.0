"""Read-only HashVault wallet and worker telemetry."""
import json
import re

from PySide6.QtCore import QDateTime, QTimer, QUrl, Qt
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget


def xmr(amount):
    return f"{amount / 10**12:.12f}".rstrip("0").rstrip(".") + " XMR"


class HashVaultTab(QWidget):
    def __init__(self, address):
        super().__init__()
        self.address = address
        self.network = QNetworkAccessManager(self)
        self.pending = set()
        self.setObjectName("hashvault")
        self.setStyleSheet("QWidget#hashvault {background:#0b2018;} QLabel {color:#e4f2e9;font-size:16px;}"
                           " QPushButton {background:#214432;color:#fff0c3;padding:8px;}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        title = QLabel("HashVault · Monero")
        title.setStyleSheet("color:#f5d078;font-size:24px;font-weight:bold;")
        layout.addWidget(title)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        layout.addWidget(refresh, alignment=Qt.AlignmentFlag.AlignLeft)
        self.sections = {}
        for key, heading in (("stats", "Wallet and payouts"), ("workers", "Workers")):
            layout.addWidget(QLabel(f"<b>{heading}</b>"))
            label = QLabel("Loading…")
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)
            self.sections[key] = label
        layout.addStretch()
        self.timer = QTimer(self)
        self.timer.setInterval(60000)
        self.timer.timeout.connect(self.refresh)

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
                label.setText("Configure a primary Monero payout address to view HashVault activity.")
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
                lines = [
                    f"Confirmed balance   {xmr(revenue['confirmedBalance'])}",
                    f"Pending rewards   {xmr(revenue['unconfirmedBalance']['collective']['total'])}",
                    f"Payout threshold   {xmr(revenue['payoutThreshold'])}",
                    f"Paid to wallet   {xmr(revenue['totalPaid'])}   ·   {revenue['totalPaymentsSent']} payments",
                    f"Pool estimate   {pool['hashRate']:,} H/s   ·   {pool['validShares']:,} valid shares",
                ]
            else:
                lines = [
                    f"{w['name']}   ·   {'Offline' if w['offline'] else 'Online'}   ·   "
                    f"{w['hashRate']:,} H/s   ·   {w['validShares']:,} valid shares"
                    for w in sorted(data["collective"], key=lambda w: (w['offline'], w['name']))
                    if w['validShares'] or not w['offline']
                ] or ["No workers reported yet."]
            lines.append("Updated " + QDateTime.currentDateTime().toString("hh:mm:ss"))
            self.sections[key].setText("\n".join(lines))
        except (ValueError, KeyError, TypeError) as error:
            self.sections[key].setText(f"HashVault data unavailable · {error}")
        finally:
            reply.deleteLater()
