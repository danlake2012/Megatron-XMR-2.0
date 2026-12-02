"""Read-only Lakeops tuning advice using existing farm telemetry."""
from statistics import median

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QDoubleSpinBox, QGridLayout, QLabel, QSpinBox, QVBoxLayout, QWidget,
)

# Reference temperatures from this farm's previous mining runs. Owners can
# replace these with steady-state measurements for their cooling and workload.
BASELINES = {"MEGATRON": 78, "OPTIMUS": 60, "DELL 5400": 73, "DELL 5420": 68}
TEMP_MARGIN = 5


class PoolOptimizer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("optimizer")
        self.settings = QSettings("Lakeops", "Megatron")
        self.readings = []
        self.connected = set()
        self.rows = {}
        layout = QVBoxLayout(self)
        hint = QLabel("Enter measured wall watts and each miner’s usual CPU temperature. "
                      "Use the same power measurement method across workers.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)
        layout.addLayout(grid)
        for col, heading in enumerate(("Worker", "H/s", "Wall W", "H/s/W", "CPU °C", "Usual °C", "Thermal status")):
            header = QLabel(heading)
            grid.setColumnMinimumWidth(col, header.sizeHint().width())
            grid.addWidget(header, 0, col)
        for i, (name, normal) in enumerate(BASELINES.items(), 1):
            watts = self.number(name + "/watts", 0, 2000, 0)
            watts.setSpecialValueText("Unset")
            baseline = self.number(name + "/baseline", 1, 110, normal)
            rate, efficiency, temp, status = (QLabel("—") for _ in range(4))
            for col, widget in enumerate((QLabel(name), rate, watts, efficiency, temp, baseline, status)):
                widget.setMinimumHeight(max(30, widget.sizeHint().height()))
                grid.addWidget(widget, i, col)
            grid.setColumnMinimumWidth(6, status.fontMetrics().horizontalAdvance("No live data") + 12)
            self.rows[name] = rate, watts, efficiency, temp, baseline, status
        self.interval = QSpinBox()
        self.interval.setRange(5, 120)
        self.interval.setSuffix(" s")
        self.interval.setValue(self.settings.value("optimizer/shareSeconds", 30, type=int))
        grid.addWidget(QLabel("Target share interval"), 5, 0, 1, 2)
        grid.addWidget(self.interval, 5, 2)
        self.interval.valueChanged.connect(lambda v: self.save("optimizer/shareSeconds", v))
        self.advice = QLabel()
        self.advice.setWordWrap(True)
        layout.addWidget(self.advice)
        info = QLabel("Leave P2Pool automatic difficulty enabled for separate workers. "
                      "A starting difficulty is hashrate × target seconds. Lower Stratum "
                      "difficulty gives more telemetry samples; it does not increase rewards.\n\n"
                      "P2Pool pays eligible shares directly when the sidechain finds a Monero block. "
                      "There is no operator-configurable withdrawal threshold. Compare sidechain "
                      "shares over days and payouts over weeks; short dry spells are normal.")
        info.setWordWrap(True)
        layout.addWidget(info)
        layout.addStretch()
        self.setMinimumWidth(grid.sizeHint().width() + 48)

    def number(self, key, low, high, default):
        box = QDoubleSpinBox()
        box.setRange(low, high)
        box.setDecimals(1)
        key = "optimizer/" + key
        box.setValue(self.settings.value(key, default, type=float))
        box.valueChanged.connect(lambda v: self.save(key, v))
        return box

    def save(self, key, value):
        self.settings.setValue(key, value)
        self.render()

    def update_report(self, readings, connected):
        self.readings = list(readings)
        self.connected = set(connected)
        self.render()

    def render(self):
        live = {r.name: r for r in self.readings
                if r.name in self.connected and r.name in self.rows and r.is_live()}
        deviations = {name: r.temp - self.rows[name][4].value()
                      for name, r in live.items() if r.temp is not None}
        for name, (rate, watts, efficiency, temp, baseline, status) in self.rows.items():
            r = live.get(name)
            rate.setText(f"{r.rate:,.0f}" if r else "—")
            efficiency.setText(f"{r.rate / watts.value():.1f}" if r and watts.value() else "—")
            temp.setText(f"{r.temp:.1f}" if name in deviations else "—")
            label = "No live data"
            if name in deviations:
                peers = [d for n, d in deviations.items() if n != name]
                delta = deviations[name]
                label = "In range"
                if delta >= TEMP_MARGIN:
                    label = "Above usual"
                    if peers and delta - median(peers) >= TEMP_MARGIN:
                        label = "Hot vs peers"
            status.setText(label)
            status.setStyleSheet("color: #ffad66" if label in ("Hot vs peers", "Above usual") else "")
        seconds = self.interval.value()
        total = sum(r.rate for r in live.values())
        if not total:
            self.advice.setText("Waiting for fresh Lakeops worker readings.")
            return
        individual = " · ".join(f"{name} {r.rate * seconds:,.0f}" for name, r in live.items())
        self.advice.setText(f"Reporting {len(live)}/{len(self.rows)} workers at {total:,.0f} H/s. "
                            f"Difficulty for one aggregated connection: {total * seconds:,.0f}. "
                            f"Per-worker starting estimates: {individual}.")
