"""Dockable Xelis dashboard backed by the Command Deck's miner and pool readings."""
import json
from pathlib import Path

from PySide6.QtCore import QUrl, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget
from PySide6.QtWebEngineWidgets import QWebEngineView


class XelisObserver(QWidget):
    pop_requested = Signal()

    def __init__(self):
        super().__init__()
        self.readings = {}
        self.ready = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.setStyleSheet("background:#edf2fb;color:#173564")
        bar = QHBoxLayout()
        bar.addStretch()
        self.pop = QPushButton("Pop out")
        self.pop.clicked.connect(self.pop_requested)
        bar.addWidget(self.pop)
        layout.addLayout(bar)
        self.view = QWebEngineView()
        layout.addWidget(self.view)
        self.view.loadFinished.connect(self.loaded)
        page = Path(__file__).resolve().parents[1] / "web/xelis.html"
        self.view.load(QUrl.fromLocalFile(str(page)))

    def loaded(self, ok):
        self.ready = ok
        self.update_readings(self.readings)

    def update_readings(self, payload):
        self.readings = payload or {}
        if self.ready:
            self.view.page().runJavaScript("render(" + json.dumps(self.readings) + ")")
