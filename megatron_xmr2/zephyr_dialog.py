"""Native controls so wallet credentials never cross Qt WebChannel."""
import datetime
import os
import time
from decimal import Decimal

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QMessageBox, QProgressBar, QPushButton, QSpinBox, QTabWidget, QTableWidget,
    QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)

from .zephyr import (ATOMIC, WALLET_LOCKED, ZEPHYR_MINER, ZEPHYR_NODE, MiningControls, WalletSession,
                     daemon_info, find_wallet, ready, wallet_in_use, zephyr_console)
from .zephyr_telemetry import SyncProgress


class JobSignals(QObject):
    done = Signal(object, str)


class Job(QRunnable):
    def __init__(self, action):
        super().__init__()
        self.action = action
        self.signals = JobSignals()

    def run(self):
        try:
            result = self.action()
        except Exception as error:
            self.signals.done.emit(None, str(error))
        else:
            self.signals.done.emit(result, "")
        finally:
            self.action = None


def daemon_text(data):
    if data is None:
        return "Zephyr daemon unavailable"
    height = data.get("height")
    target = max(data.get("target_height") or 0, height or 0)
    percent = "100%" if ready(data) else (
        f"{height / target:.2%}" if height and target > height else "unknown progress"
    )
    peers = (data.get("incoming_connections_count") or 0) + (data.get("outgoing_connections_count") or 0)
    return f"{'Synced' if ready(data) else 'Unsynced'} · height {height or '—'} · {percent} · {peers} peers"


class ZephyrDialog(QDialog):
    sessionClosed = Signal()
    confirmedReward = Signal(str)

    def __init__(self, parent, selection, controls=None):
        super().__init__(parent)
        self.setWindowTitle("MEGATRON • ZEPHYR WALLET & MINING")
        self.resize(760, 570)
        self.selection = selection
        self.controls = controls or MiningControls()
        self.wallet = WalletSession()
        self.wallet_data = None
        self.job = None
        self.exit_after_job = False
        self.lock_when_done = False
        self.buttons = []
        self.sync = SyncProgress()
        self.sync_job = None
        self.sync_timer = QTimer(self)
        self.sync_timer.setInterval(3000)
        self.sync_timer.timeout.connect(self.poll_sync)
        self.setStyleSheet("""
            QDialog,QWidget {background:#07192a;color:#d8f5ff;}
            QLineEdit,QSpinBox,QTableWidget,QTextEdit {background:#0a243a;color:#d8f5ff;
                border:1px solid #277c98;border-radius:4px;padding:4px;}
            QPushButton {background:#123751;color:#a6efff;border:1px solid #35859e;
                border-radius:5px;padding:8px;}
            QPushButton:disabled {color:#748894;border-color:#344959;}
            QLabel {color:#b8eafa;} QHeaderView::section {background:#123751;color:#d8f5ff;padding:5px;}
            QTabBar::tab {padding:8px;background:#102e43;} QTabBar::tab:selected {background:#1a4760;}
        """)
        layout = QVBoxLayout(self)
        self.sync_title = QLabel("ZEPHYR BLOCKCHAIN SYNC")
        self.sync_title.setStyleSheet("font-weight:bold;color:#73eaff")
        layout.addWidget(self.sync_title)
        self.sync_bar = QProgressBar()
        self.sync_bar.setRange(0, 10_000)
        self.sync_bar.setValue(0)
        self.sync_bar.setFormat("Waiting for daemon…")
        self.sync_bar.setStyleSheet("""
            QProgressBar {border:1px solid #277c98;border-radius:6px;
                background:#0a243a;color:#e5fbff;text-align:center;min-height:19px;}
            QProgressBar::chunk {background:#146a7b;border-radius:4px;}
        """)
        layout.addWidget(self.sync_bar)
        self.sync_detail = QLabel("Reading local node…")
        self.sync_detail.setWordWrap(True)
        layout.addWidget(self.sync_detail)
        tabs = QTabWidget(self)
        layout.addWidget(tabs)
        self.status = QLabel("Ready")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        wallet_page = QWidget()
        wallet_layout = QVBoxLayout(wallet_page)
        self.wallet_status = QLabel("Wallet locked")
        self.daemon = QLabel("Checking daemon…")
        wallet_layout.addWidget(self.wallet_status)
        wallet_layout.addWidget(self.daemon)
        form = QFormLayout()
        self.address = QLineEdit()
        self.address.setReadOnly(True)
        self.balance = QLabel("—")
        self.unlocked = QLabel("—")
        form.addRow("Public receiving address", self.address)
        form.addRow("Confirmed balance", self.balance)
        form.addRow("Unlocked balance", self.unlocked)
        wallet_layout.addLayout(form)
        row = QHBoxLayout()
        self.add_button(row, "Unlock wallet…", self.unlock)
        self.add_button(row, "Lock wallet", self.lock)
        self.add_button(row, "Refresh wallet", self.refresh_wallet)
        wallet_layout.addLayout(row)
        self.transactions = QTableWidget(0, 5)
        self.transactions.setHorizontalHeaderLabels(["Time", "Type", "Amount", "Height", "Transaction ID"])
        self.transactions.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.transactions.horizontalHeader().setStretchLastSection(True)
        wallet_layout.addWidget(self.transactions)
        tabs.addTab(wallet_page, "Wallet")

        mining_page = QWidget()
        mining = QVBoxLayout(mining_page)
        mining.addWidget(QLabel("Built-in Zephyr solo miner · 127.0.0.1:17767 · RandomX"))
        profile = self.selection.zephyr_profile()
        fields = QFormLayout()
        self.threads = QSpinBox()
        self.threads.setRange(1, len(os.sched_getaffinity(0)))
        self.threads.setValue(profile["threads"])
        self.huge = QCheckBox("Enable huge-page allocation")
        self.huge.setChecked(profile["huge_pages"])
        self.huge.setEnabled(False)
        self.huge.setToolTip("The Zephyr daemon manages memory allocation.")
        fields.addRow("Zephyr CPU threads", self.threads)
        fields.addRow("", self.huge)
        self.watts = QDoubleSpinBox()
        self.watts.setRange(0, 10000)
        self.watts.setSuffix(" W")
        self.watts.setSpecialValueText("Unknown")
        if type(profile["watts"]) in (int, float):
            self.watts.setValue(profile["watts"])
        fields.addRow("Measured local system power", self.watts)
        mining.addLayout(fields)
        self.add_button(mining, "Save Zephyr profile", self.save_profile)
        self.add_button(mining, "Prepare Zephyr · stop local Monero…", self.prepare)
        self.add_button(mining, "Start Zephyr mining…", self.start_zephyr)
        self.add_button(mining, "Stop Zephyr miner…", lambda: self.confirm(
            "Stop the local Zephyr miner?", self.controls.stop_zephyr))
        self.add_button(mining, "Resume local Monero…", lambda: self.confirm(
            "Start the existing local Monero miner?", self.controls.start_monero))
        mining.addStretch()
        tabs.addTab(mining_page, "Mining")

        daemon_page = QWidget()
        daemon_layout = QVBoxLayout(daemon_page)
        self.daemon_mirror = QLabel("Checking daemon…")
        daemon_layout.addWidget(self.daemon_mirror)
        self.add_button(daemon_layout, "Start Zephyr daemon…", lambda: self.confirm(
            "Start Zephyr with its existing blockchain directory?", self.controls.start_daemon))
        self.add_button(daemon_layout, "Stop Zephyr daemon…", lambda: self.confirm(
            "Stop the local Zephyr daemon?", self.controls.stop_daemon))
        self.add_button(daemon_layout, "Start Monero daemon…", lambda: self.confirm(
            "Start the existing Monero daemon service?", lambda: self.controls.monero_node(True)))
        self.add_button(daemon_layout, "Stop Monero daemon…", lambda: self.confirm(
            "Stop the existing Monero daemon service?", lambda: self.controls.monero_node(False)))
        self.add_button(daemon_layout, "Diagnostics", self.diagnostics)
        self.report = QTextEdit()
        self.report.setReadOnly(True)
        daemon_layout.addWidget(self.report)
        tabs.addTab(daemon_page, "Daemons & diagnostics")

    def add_button(self, layout, label, action):
        button = QPushButton(label)
        button.clicked.connect(action)
        layout.addWidget(button)
        self.buttons.append(button)

    def submit(self, action, receive):
        if self.job is not None:
            return
        job = Job(action)
        job.signals.done.connect(self.finish)
        self.receive = receive
        self.job = job
        for button in self.buttons:
            button.setEnabled(False)
        self.status.setText("Working…")
        QThreadPool.globalInstance().start(job)

    def finish(self, result, error):
        self.job = None
        for button in self.buttons:
            button.setEnabled(True)
        if self.exit_after_job:
            self.finish_shutdown()
            return
        if self.lock_when_done:
            self.lock_when_done = False
            if self.wallet.connected:
                self.lock()
            else:
                self.show_wallet(None)
            return
        if error:
            self.status.setText(error)
            self.wallet_status.setText("Wallet RPC connected" if self.wallet.connected else "Wallet locked")
        else:
            self.receive(result)

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_timer.start()
        self.poll_sync()

    def hideEvent(self, event):
        self.sync_timer.stop()
        super().hideEvent(event)

    def poll_sync(self):
        if self.sync_job is not None:
            return
        job = Job(daemon_info)
        job.signals.done.connect(self.receive_sync)
        self.sync_job = job
        QThreadPool.globalInstance().start(job)

    def receive_sync(self, data, error):
        self.sync_job = None
        self.set_daemon(None if error else data)

    def set_daemon(self, data):
        text = daemon_text(data)
        self.daemon.setText(text)
        self.daemon_mirror.setText(text)
        state = self.sync.observe(data, time.monotonic())
        if state is None:
            self.sync_bar.setValue(0)
            self.sync_bar.setFormat("Daemon offline")
            self.sync_detail.setText("Start the Zephyr daemon to resume syncing.")
            return
        fraction, height, target = state["fraction"], state["height"], state["target"]
        self.sync_bar.setValue(int(fraction * 10_000) if fraction is not None else 0)
        self.sync_bar.setFormat(f"{fraction:.2%}" if fraction is not None else "Waiting for network height")
        if state["synced"]:
            self.sync_detail.setText(f"{height:,} blocks · synchronized")
            return
        counts = f"{height:,} / {target:,} blocks · {state['remaining']:,} remaining" if target else f"{height:,} blocks"
        speed, eta = state["speed"], state["eta"]
        if eta is not None:
            minutes = max(1, int(eta / 60 + .5))
            hours, minutes = divmod(minutes, 60)
            duration = f"{hours}h {minutes:02d}m" if hours else f"{minutes} min"
            self.sync_detail.setText(f"{counts} · {speed:,.1f} blocks/s · about {duration} left")
        else:
            self.sync_detail.setText(f"{counts} · waiting for enough sync progress to estimate time")

    def unlock(self):
        if self.wallet.connected:
            self.refresh_wallet()
            return
        def preflight():
            if wallet_in_use(find_wallet()):
                raise RuntimeError(WALLET_LOCKED)

        self.submit(preflight, self.prompt_for_password)

    def prompt_for_password(self, _):
        password, accepted = QInputDialog.getText(self, "Unlock existing Zephyr wallet",
                                                   "Wallet password", QLineEdit.EchoMode.Password)
        if accepted:
            self.submit(lambda: self.wallet.unlock(password), self.show_wallet)
        else:
            self.status.setText("Wallet remains locked.")

    def refresh_wallet(self):
        if self.wallet.connected:
            self.submit(lambda: self.wallet.snapshot(refresh=True), self.show_wallet)
        else:
            self.diagnostics()

    def lock(self):
        self.submit(self.wallet.close, lambda _: self.show_wallet(None))

    def show_wallet(self, data):
        self.wallet_data = data
        self.wallet_status.setText(f"Wallet connected · scanned height {data['height'] or '—'}"
                                   if data else "Wallet locked")
        self.address.setText(data["address"] if data else "")
        balances = data.get("balances") if data else None
        for index, label in enumerate((self.balance, self.unlocked)):
            label.setText(" · ".join(f"{Decimal(values[index]) / ATOMIC:f} {asset}"
                                    for asset, values in balances.items()) if balances is not None else "—")
        if data and "node" in data:
            self.set_daemon(data["node"])
        transfers = (data["transfers"] or []) if data else []
        self.transactions.setRowCount(len(transfers))
        for index, entry in enumerate(transfers):
            timestamp = entry["timestamp"]
            date = (datetime.datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
                    if timestamp else "—")
            amount = str(Decimal(entry["amount"]) / ATOMIC) if type(entry["amount"]) is int else "—"
            for column, value in enumerate((date, entry["type"] or entry["direction"],
                                            f"{amount} {entry['asset_type'] or ''}",
                                            entry["height"] or "—", entry["txid"] or "—")):
                self.transactions.setItem(index, column, QTableWidgetItem(str(value)))
        self.status.setText(" ".join(data.get("warnings", [])) or "Wallet refreshed."
                            if data else "Wallet locked.")
        if data and data.get("new_reward"):
            self.confirmedReward.emit(f"ZEPHYR BLOCK REWARD CONFIRMED • {Decimal(data['new_reward']) / ATOMIC:f} ZEPH")

    def save_profile(self):
        try:
            self.selection.save_zephyr_profile(self.threads.value(), self.huge.isChecked(), self.watts.value() or None)
        except (OSError, ValueError):
            self.status.setText("Could not save the Zephyr mining profile.")
        else:
            self.status.setText("Zephyr mining profile saved.")

    def confirm(self, question, action):
        if QMessageBox.question(self, "Confirm local operation", question) == QMessageBox.StandardButton.Yes:
            self.submit(action, self.action_done)

    def prepare(self):
        address = self.wallet_data["address"] if self.wallet_data else None
        if not address or not self.wallet.connected:
            self.status.setText("Unlock the existing Zephyr wallet first.")
            return
        self.submit(lambda: self.controls.validate_zephyr(address), lambda _: self.confirm(
            "Zephyr is ready. Stop the local MEGATRON Monero miner? The Dell miners will keep running.",
            lambda: self.controls.stop_monero(address)))

    def start_zephyr(self):
        address = self.wallet_data["address"] if self.wallet_data else None
        if not address or not self.wallet.connected:
            self.status.setText("Unlock the existing Zephyr wallet first.")
            return
        threads, huge_pages = self.threads.value(), self.huge.isChecked()
        self.confirm(f"Start local Zephyr solo mining with {threads} CPU threads?",
                     lambda: self.controls.start_zephyr(address, threads, huge_pages))

    def action_done(self, message):
        self.status.setText(message)

    def diagnostics(self):
        def report():
            try:
                data = daemon_info()
            except (OSError, RuntimeError, ValueError):
                data = None
            try:
                wallet = find_wallet()
                wallet_found = "in use by another session" if wallet_in_use(wallet) and not self.wallet.connected else "found"
            except (OSError, RuntimeError):
                wallet_found = "unavailable"
            logs = [zephyr_console(service) for service in (ZEPHYR_NODE, ZEPHYR_MINER)]
            return data, wallet_found, logs
        def render(result):
            data, wallet_found, logs = result
            self.set_daemon(data)
            self.report.setPlainText(
                f"{daemon_text(data)}\nLoopback daemon: 127.0.0.1:17767\n"
                f"Existing wallet pair: {wallet_found}\n"
                f"Authenticated wallet session: {'active' if self.wallet.connected else 'locked'}\n"
                f"\nDAEMON CONSOLE\n{logs[0]}\n\nMINER CONSOLE\n{logs[1]}"
            )
            self.status.setText("Diagnostics refreshed.")
        self.submit(report, render)

    def reject(self):
        if self.job is not None:
            self.lock_when_done = True
        elif self.wallet.connected:
            self.lock()
        super().reject()

    def finish_shutdown(self):
        if self.job is not None:
            return
        if self.wallet.connected:
            self.submit(self.wallet.close, lambda _: self.show_wallet(None))
        else:
            self.sessionClosed.emit()

    def shutdown(self):
        self.exit_after_job = True
        self.finish_shutdown()
