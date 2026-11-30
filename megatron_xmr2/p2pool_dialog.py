import subprocess
from pathlib import Path

from PySide6.QtCore import QSettings, QThreadPool, QTimer
from PySide6.QtWidgets import QDialog, QFileDialog, QFormLayout, QLabel, QPushButton, QTabWidget, QVBoxLayout, QWidget, QTextBrowser, QScrollArea

from .pool_optimizer import PoolOptimizer
from .p2pool import snapshot
from .zephyr_dialog import Job


class P2PoolDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("MEGATRON • Lakeops P2Pool")
        area = self.screen().availableGeometry()
        self.resize(min(900, int(area.width() * .9)), min(590, int(area.height() * .85)))
        self.setSizeGripEnabled(True)
        self.setStyleSheet("""
            QDialog, QTabWidget::pane, QScrollArea, QWidget#optimizer, QWidget#poolStatusPage {
                background: #081c2a; color: #d5edf4;
            }
            QLabel, QTextBrowser { color: #d5edf4; }
            QTabBar::tab, QPushButton, QSpinBox, QDoubleSpinBox, QTextBrowser {
                background: #103044; color: #d5edf4; padding: 5px;
                border: 1px solid #396073; border-radius: 3px;
            }
            QTabBar::tab:selected, QPushButton:hover { background: #14506a; }
            QSpinBox:focus, QDoubleSpinBox:focus { border-color: #53d9ef; }
        """)
        self.settings = QSettings("Lakeops", "Megatron")
        default = Path.home() / ".local/share/megatron-xmr2/p2pool"
        self.directory = self.settings.value("p2pool/dataRoot", str(default), type=str)
        self.job = None
        tabs = QTabWidget()
        QVBoxLayout(self).addWidget(tabs)
        pool = QWidget()
        pool.setObjectName("poolStatusPage")
        layout = QVBoxLayout(pool)
        tabs.addTab(pool, "Pool")
        self.optimizer = PoolOptimizer()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.optimizer)
        tabs.addTab(scroll, "Private Pool Optimizer")
        checklist = QTextBrowser()
        guide = Path(__file__).resolve().parents[1] / "profiles/lakeops/README.md"
        try:
            checklist.setMarkdown(guide.read_text())
        except OSError:
            checklist.setPlainText("Local setup guide unavailable.")
        tabs.addTab(checklist, "Linux checklist")
        self.start_button = QPushButton("Start Pool")
        self.start_button.clicked.connect(self.start_pool)
        layout.addWidget(self.start_button)
        self.start_status = QLabel()
        self.start_status.setWordWrap(True)
        layout.addWidget(self.start_status)
        self.start_job = None
        self.status = QLabel("Checking local pool…")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        form = QFormLayout()
        self.fields = {}
        for key, title in (("node", "Monero node"), ("connections", "Stratum connections"),
                           ("hashrate_15m", "Pool-side estimate · 15 min"),
                           ("total_stratum_shares", "Stratum shares"),
                           ("shares_found", "P2Pool sidechain shares found")):
            self.fields[key] = QLabel("—")
            form.addRow(title, self.fields[key])
        layout.addLayout(form)
        self.folder = QPushButton("Choose data API folder…")
        self.folder.setToolTip(self.directory)
        self.folder.clicked.connect(self.choose_directory)
        layout.addWidget(self.folder)
        self.timer = QTimer(self)
        self.timer.setInterval(10000)
        self.timer.timeout.connect(self.refresh)

    def start_pool(self):
        self.start_button.setEnabled(False)
        self.start_status.setText("Starting Lakeops and its four workers…")

        def start():
            workers = ["lakeops-worker@" + name + ".service" for name in
                       ("megatron", "dell5400", "dell5420", "optimus")]
            for units in (["megatron-xmr-node.service"], ["lakeops-p2pool.service"], workers):
                proc = subprocess.run(["systemctl", "--user", "start", *units],
                                      capture_output=True, text=True, timeout=120)
                if proc.returncode:
                    raise RuntimeError(proc.stderr.strip() or "Service startup failed")
            return "Startup requested. Watch Stratum connections for all four workers."

        self.start_job = Job(start)
        self.start_job.signals.done.connect(self.start_finished)
        QThreadPool.globalInstance().start(self.start_job)

    def start_finished(self, result, error):
        self.start_job = None
        self.start_button.setEnabled(True)
        self.start_status.setText(str(error or result))
        self.refresh()

    def choose_directory(self):
        directory = QFileDialog.getExistingDirectory(self, "Select P2Pool data API folder", self.directory)
        if directory:
            self.directory = directory
            self.settings.setValue("p2pool/dataRoot", directory)
            self.folder.setToolTip(directory)
            self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()
        self.refresh()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        if self.job is not None:
            return
        directory = self.directory
        self.job = Job(lambda: (directory, snapshot(directory)))
        self.job.signals.done.connect(self.received)
        QThreadPool.globalInstance().start(self.job)

    def received(self, result, error):
        self.job = None
        if result and result[0] != self.directory:
            self.refresh()
            return
        data = result[1] if result else {}
        self.optimizer.update_report(getattr(self.parent(), "pool_readings", []), data.get("workers", []))
        self.status.setText(data.get("status", "Telemetry unavailable"))
        self.fields["node"].setText(data.get("node", "Unavailable"))
        for key, field in self.fields.items():
            if key == "node":
                continue
            value = data.get("stats", {}).get(key)
            field.setText("—" if value is None else f"{value:,.0f}" + (" H/s" if key == "hashrate_15m" else ""))
