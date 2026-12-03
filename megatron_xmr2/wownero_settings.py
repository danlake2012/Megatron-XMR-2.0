"""Native Wownero mining controls and wallet settings."""
from decimal import Decimal
import os
from pathlib import Path

from PySide6.QtCore import QThreadPool, Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QPushButton,
    QMenu, QMessageBox, QSpinBox, QTextEdit, QVBoxLayout, QWidget,
)
from . import wownero_daemon
from .wownero_lan import WORKERS
from .wownero_miner import WowMiner
from .wownero_wallet import ATOMIC, create_wallet, read_wallet, target_path, wallet_files
from .zephyr_dialog import Job


class WowneroSettings(QDialog):
    def __init__(self, selection, parent=None, miner=None, workers=()):
        super().__init__(parent)
        self.selection = selection
        self.workers = workers
        self.job = None
        self.miner = miner or WowMiner()
        self.action_buttons = []
        self.setWindowTitle("MEGATRON • WOWNERO SETTINGS")
        self.setMinimumWidth(530)
        self.setStyleSheet("""
            QDialog {background:#07192a;color:#d8f5ff;}
            QLabel {color:#b8eafa;}
            QLineEdit,QSpinBox,QDoubleSpinBox,QPushButton {
                background:#123751;color:#d8f5ff;border:1px solid #35859e;
                border-radius:5px;padding:6px;
            }
        """)
        profile = selection.wownero_profile()
        layout = QVBoxLayout(self)
        header = QLabel("RandomWOW · rx/wow · local daemon 127.0.0.1:34568")
        layout.addWidget(header)
        note = QLabel("Solo mining requires a synced Wownero node and a full wallet.")
        note.setWordWrap(True)
        layout.addWidget(note)
        fields = QFormLayout()
        self.software = QLineEdit(profile["software_dir"])
        self.software.setPlaceholderText("Optional absolute path to verified Wownero binaries")
        self.data_dir = QLineEdit(profile["data_dir"])
        self.data_dir.setPlaceholderText("Default Wownero blockchain directory")
        self.threads = QSpinBox()
        self.threads.setRange(0, len(os.sched_getaffinity(0)))
        self.threads.setSpecialValueText("Not set")
        self.threads.setValue(profile["threads"] or 0)
        self.watts = QDoubleSpinBox()
        self.watts.setRange(0, 10000)
        self.watts.setSpecialValueText("Unknown")
        self.watts.setSuffix(" W")
        self.watts.setValue(profile["watts"] or 0)
        fields.addRow("CPU threads", self.threads)
        layout.addLayout(fields)

        self.advanced = QWidget()
        advanced_fields = QFormLayout(self.advanced)
        advanced_fields.addRow("Wownero software directory", self.software)
        advanced_fields.addRow("Wownero blockchain directory", self.data_dir)
        advanced_fields.addRow("Measured system power", self.watts)
        self.advanced.hide()
        layout.addWidget(self.advanced)

        mining_controls = QHBoxLayout()
        self.wallet_button = self.add_action(mining_controls, "Open wallet…", self.wallet_action)
        self.add_action(mining_controls, "Start all miners", self.start_all)
        self.mine_button = self.add_action(mining_controls, "Start solo mining…", self.toggle_mining)
        layout.addLayout(mining_controls)
        self.worker_buttons = []
        row = QHBoxLayout()
        for worker in self.workers:
            if worker["host"] not in WORKERS:
                continue
            button = self.add_action(row, worker["name"], lambda checked=False, w=worker: self.toggle_worker(w))
            self.worker_buttons.append((worker, button))
        layout.addLayout(row)

        node_controls = QHBoxLayout()
        self.add_action(node_controls, "Start daemon", self.start_daemon)
        self.add_action(node_controls, "Refresh status", self.node_status)
        more = QPushButton("More")
        menu = QMenu(more)
        for label, action in (
            ("Change wallet…", self.open_wallet),
            ("Create wallet…", self.create),
            ("Refresh wallet balance", self.refresh_wallet),
            ("Lock wallet", self.lock_wallet),
            ("Restart miner…", lambda: self.mining_action(True)),
            ("Miner console", self.miner_console),
            ("Stop daemon…", lambda: self.change_daemon("stop")),
            ("Restart daemon…", lambda: self.change_daemon("restart")),
            ("Daemon logs", self.node_logs),
            ("Advanced settings", lambda: self.advanced.setVisible(self.advanced.isHidden())),
        ):
            menu.addAction(label, action)
        more.setMenu(menu)
        self.action_buttons.append(more)
        node_controls.addWidget(more)
        layout.addLayout(node_controls)
        self.status = QLabel("Wallet unlocked for this session." if self.miner.wallet_unlock else "Choose an action.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        self.action_buttons.append(buttons.button(QDialogButtonBox.StandardButton.Save))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.update_controls()

    def add_action(self, layout, label, action):
        button = QPushButton(label)
        button.clicked.connect(action)
        layout.addWidget(button)
        self.action_buttons.append(button)
        return button

    def update_controls(self):
        self.wallet_button.setText("Wallet balance" if self.miner.wallet_unlock else "Open wallet…")
        self.mine_button.setText("Stop miner…" if self.miner.active() else "Start solo mining…")
        for worker, button in self.worker_buttons:
            action = "Stop" if self.miner.lan.running(worker) else "Start"
            button.setText(f"{action} {worker['name']}")

    def wallet_action(self):
        if self.miner.wallet_unlock:
            self.refresh_wallet()
            return
        default_wallet = Path.home() / "Megatron-wownero"
        if all(path.is_file() and not path.is_symlink() for path in wallet_files(default_wallet)):
            self.unlock_for_read(default_wallet)
        else:
            self.open_wallet()

    def toggle_mining(self):
        if self.miner.active():
            self.stop_miner()
        else:
            self.mining_action(False)

    def lock_wallet(self):
        self.miner.lock_wallet()
        self.update_controls()
        self.status.setText("Wallet locked.")

    def run(self, action, receive):
        if self.job is not None:
            return
        self.receive = receive
        self.job = Job(action)
        self.job.signals.done.connect(self.finish)
        for button in self.action_buttons:
            button.setEnabled(False)
        self.status.setText("Working…")
        QThreadPool.globalInstance().start(self.job)

    def finish(self, result, error):
        self.job = None
        for button in self.action_buttons:
            button.setEnabled(True)
        receive, self.receive = self.receive, None
        if error:
            self.status.setText(error)
        else:
            receive(result)
        self.update_controls()

    def reject(self):
        if self.job is None:
            super().reject()

    def create(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose where to save the new wallet", str(Path.home()))
        if not folder:
            return
        name, accepted = QInputDialog.getText(self, "Name the new wallet", "Wallet name")
        if not accepted:
            return
        try:
            target = target_path(folder, name.strip())
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return
        password, accepted = QInputDialog.getText(self, "Protect the new wallet",
                                                   "New wallet password", QLineEdit.EchoMode.Password)
        if not accepted or not password:
            self.status.setText("Wallet creation cancelled.")
            return
        repeated, accepted = QInputDialog.getText(self, "Confirm wallet password",
                                                   "Re-enter the password", QLineEdit.EchoMode.Password)
        if not accepted or password != repeated:
            self.status.setText("Passwords did not match. No wallet was saved.")
            return
        software = self.software.text().strip()
        self.run(lambda: create_wallet(target, password, software),
                 lambda pending: self.confirm_backup(pending, password, software))

    def confirm_backup(self, pending, password, software):
        dialog = QDialog(self)
        dialog.setWindowTitle("Back up your Wownero recovery phrase")
        dialog.resize(590, 235)
        layout = QVBoxLayout(dialog)
        reminder = QLabel("Write the words down in order and keep them offline. Anyone with these words can spend from the wallet.")
        reminder.setWordWrap(True)
        layout.addWidget(reminder)
        phrase = QLabel(pending.phrase)
        phrase.setTextFormat(Qt.TextFormat.PlainText)
        phrase.setWordWrap(True)
        layout.addWidget(phrase)
        confirmed = QCheckBox("I saved the recovery phrase in a safe place")
        layout.addWidget(confirmed)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                   QDialogButtonBox.StandardButton.Cancel)
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        save.setEnabled(False)
        confirmed.toggled.connect(save.setEnabled)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                self.status.setText("Wallet creation cancelled. No wallet was saved.")
                return
            pending.commit()
            self.miner.wallet_unlock = (pending.target, password, software)
            self.status.setText(f"Wallet saved as {pending.target.name} and unlocked for this session.")
        except OSError as error:
            self.status.setText(f"Could not save the wallet: {error}")
        finally:
            phrase.clear()
            pending.close()

    def open_wallet(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open an existing Wownero wallet")
        if path:
            wallet = Path(path)
            self.unlock_for_read(wallet.with_suffix("") if wallet.suffix == ".keys" else wallet)

    def refresh_wallet(self):
        if self.miner.wallet_unlock is None:
            self.status.setText("Open an existing wallet first.")
            return
        wallet, password, software = self.miner.wallet_unlock
        self.run(lambda: read_wallet(wallet, password, software, refresh=True), self.show_wallet)

    def unlock_for_read(self, wallet):
        password, accepted = QInputDialog.getText(self, "Open Wownero wallet",
                                                   "Wallet password", QLineEdit.EchoMode.Password)
        if not accepted:
            return
        software = self.software.text().strip()

        def show(data):
            self.miner.wallet_unlock = (wallet, password, software)
            self.show_wallet(data)

        self.run(lambda: read_wallet(wallet, password, software), show)

    def show_wallet(self, data):
        dialog = QDialog(self)
        dialog.setWindowTitle("Wownero wallet snapshot")
        dialog.resize(650, 400)
        layout = QVBoxLayout(dialog)
        address = QLineEdit(data["address"])
        address.setReadOnly(True)
        layout.addWidget(QLabel("Public receiving address"))
        layout.addWidget(address)
        confirmed = Decimal(data["balance"]) / ATOMIC
        observer = getattr(self.parent(), "wow_observer", None)
        if observer and self.miner.wallet_unlock:
            observer.record_balance(self.miner.wallet_unlock[0], confirmed)
        unlocked = Decimal(data["unlocked"]) / ATOMIC
        layout.addWidget(QLabel(f"Balance {confirmed:f} WOW · unlocked {unlocked:f} WOW · scanned height {data['height'] or '—'}"))
        history = QTextEdit()
        history.setReadOnly(True)
        rows = data["transfers"]
        history.setPlainText("\n".join(
            f"{row['type'] or row['direction']} · "
            f"{Decimal(row['amount'] or 0) / ATOMIC:f} WOW · "
            f"height {row['height'] or '—'} · {row['txid'] or '—'}"
            for row in (rows or ())
        ) or ("History unavailable." if rows is None else "No transactions in the saved wallet."))
        layout.addWidget(history)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        self.status.setText(" ".join(data["warnings"]) or "Wallet unlocked for this MEGATRON session.")
        dialog.exec()

    def toggle_worker(self, worker):
        lan = self.miner.lan
        if lan.running(worker):
            self.run(lambda: lan.stop_worker(worker), self.status.setText)
        elif lan.active():
            self.run(lambda: lan.connect_worker(worker), self.status.setText)
        elif self.miner.wallet_unlock is None:
            self.status.setText("Open your WOW wallet to start the mining proxy.")
        else:
            wallet, password, software = self.miner.wallet_unlock
            self.run(lambda: self.miner.start_dells(wallet, password, software, [worker]), self.status.setText)

    def start_all(self):
        threads = self.threads.value()
        unlock = self.miner.wallet_unlock
        self.run(lambda: self.miner.start_all(unlock, threads, self.workers), self.status.setText)
        self.status.setText("Starting missing Wownero miners…")

    def mining_action(self, restart):
        if self.miner.wallet_unlock is None:
            self.status.setText("Open the Wownero wallet you want to mine to first.")
            return
        threads = self.threads.value()
        if not threads:
            self.status.setText("Choose a CPU thread count for Wownero.")
            return
        action = "Restart" if restart else "Start"
        if QMessageBox.question(self, "Wownero solo mining", f"{action} Wownero solo mining on this computer with {threads} threads?") != QMessageBox.StandardButton.Yes:
            return
        wallet, password, software = self.miner.wallet_unlock
        self.run(lambda: self.miner.start(wallet, password, software, threads, restart), self.status.setText)

    def stop_miner(self):
        if QMessageBox.question(self, "Wownero solo mining", "Stop this app’s Wownero miner?") == QMessageBox.StandardButton.Yes:
            self.run(self.miner.stop, self.status.setText)

    def miner_console(self):
        self.run(self.miner_report, lambda text: self.show_console("Wownero miner console", text))

    def miner_report(self):
        data = self.miner.summary()
        text = self.miner.console()
        if data is not None:
            rates = data.get("hashrate", {}).get("total") or []
            shown = rates[1] if len(rates) > 1 and rates[1] is not None else rates[0] if rates else None
            results = data.get("results") or {}
            report = (f"RandomWOW rx/wow · {shown:,.0f} H/s" if shown is not None else "RandomWOW rx/wow")
            text = (f"{report}\nUptime: {data.get('uptime', '—')} s · "
                    f"accepted work: {results.get('shares_good', '—')} · "
                    f"total work: {results.get('shares_total', '—')}\n\n{text}")
        return text

    def show_console(self, title, text):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(680, 360)
        layout = QVBoxLayout(dialog)
        console = QTextEdit()
        console.setReadOnly(True)
        console.setPlainText(text)
        layout.addWidget(console)
        dialog.exec()

    def node_status(self):
        self.run(wownero_daemon.status, self.status.setText)

    def node_logs(self):
        self.run(wownero_daemon.logs, lambda text: self.show_console("Wownero daemon console", text))

    def start_daemon(self):
        profile = {"software_dir": self.software.text().strip(),
                   "data_dir": self.data_dir.text().strip()}
        if any(value and not Path(value).is_absolute() for value in profile.values()):
            self.status.setText("Enter absolute Wownero paths or leave them blank.")
            return
        self.run(lambda: wownero_daemon.start(profile), self.status.setText)

    def change_daemon(self, action):
        if QMessageBox.question(self, "Wownero daemon", f"{action.title()} the app-managed Wownero daemon?") == QMessageBox.StandardButton.Yes:
            self.run(lambda: wownero_daemon.manage(action), self.status.setText)

    def save(self):
        try:
            self.selection.save_wownero_profile(self.threads.value() or None, self.watts.value() or None,
                                                self.software.text(), self.data_dir.text())
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Wownero preferences", str(error))
        else:
            self.accept()
