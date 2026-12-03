"""Megatron's dockable Nano Observer dashboard."""

from datetime import datetime
from html import escape
from pathlib import Path
import time

from PySide6.QtCore import QSettings, QThreadPool, QTimer, QUrl, Qt, QObject, QRunnable, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QPushButton, QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
)

from .p2pool import stratum_snapshot
from .hashvault_tab import HashVaultTab
from .nano_gauges import PayoutGauges
from .nano_observer import SIDECHAIN, ORIGIN, WALLET, snapshot, usd_estimate, weights


def link(path, title):
    return f'<a href="{escape(ORIGIN + path, quote=True)}">{escape(str(title))}</a>'


def number(value):
    return f"{value:,}" if value is not None else "—"


def xmr(value):
    return f"{value / 10**12:.12f}".rstrip("0").rstrip(".") + " XMR"


def hashrate(value):
    for scale, unit in ((1e9, "GH/s"), (1e6, "MH/s"), (1e3, "kH/s"), (1, "H/s")):
        if value >= scale or scale == 1:
            return f"{value / scale:,.2f} {unit}"


def when(timestamp):
    return datetime.fromtimestamp(timestamp).strftime("%b %d, %H:%M:%S") if timestamp else "—"


def relative(timestamp):
    if not timestamp:
        return "—"
    minutes = max(0, (int(time.time()) - timestamp) // 60)
    days, minutes = divmod(minutes, 1440)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days}d {hours}h ago"
    if hours:
        return f"{hours}h {minutes}m ago"
    return f"{minutes}m ago"


def software(row):
    version = row.get("software_version", 0)
    if not version:
        return "—"
    name = "P2Pool" if row.get("software_id") == 0 else f"Software {row.get('software_id')}"
    return f"{name} {version >> 16}.{(version >> 8) & 255}.{version & 255}"


def is_uncle(row):
    return bool(row.get("uncle_of") and row["uncle_of"] != "0" * 64)


def table(headers, rows):
    if rows is None:
        return "<p>This section is temporarily unavailable. Refresh to retry.</p>"
    if not rows:
        return "<p>No records reported.</p>"
    head = "".join(f"<th>{escape(header)}</th>" for header in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f'<table width="100%" cellspacing="2" cellpadding="7"><tr>{head}</tr>{body}</table>'


class Signals(QObject):
    finished = Signal(str, object, str)


class Fetch(QRunnable):
    def __init__(self, address):
        super().__init__()
        self.address = address
        self.signals = Signals()

    def run(self):
        try:
            data = snapshot(self.address)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.signals.finished.emit(self.address, None, str(error))
        else:
            self.signals.finished.emit(self.address, data, "")


class ObserverTab(QWidget):
    pop_requested = Signal()

    def __init__(self, address):
        super().__init__()
        self.setObjectName("observer")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet("""
            QWidget#observer {background:#0b2018;}
            QWidget#observer QLabel, QWidget#observer QCheckBox {color:#e4f2e9;}
            QWidget#observer QLineEdit, QWidget#observer QComboBox, QWidget#observer QDoubleSpinBox,
            QWidget#observer QTextBrowser {background:#10281e;color:#f1f8ec;border:1px solid #44664d;padding:6px;}
            QWidget#observer QPushButton {background:#214432;color:#fff0c3;border:1px solid #63805e;
                padding:7px 11px;border-radius:5px;}
            QWidget#observer QPushButton:hover {background:#315d40;}
            QWidget#observer QPushButton:disabled {color:#a1ada2;}
            QWidget#observer QTabBar::tab {background:#163426;color:#c7dccc;padding:8px 15px;}
            QWidget#observer QTabBar::tab:selected {background:#345438;color:white;}
        """)
        self.data = None
        self.loaded_address = ""
        self.job = None
        layout = QVBoxLayout(self)
        title = QLabel(f"{SIDECHAIN} P2Pool Observer")
        title.setStyleSheet("font-size:24px;font-weight:bold;color:#f5d078;")
        layout.addWidget(title)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        toolbar = QHBoxLayout()
        layout.addLayout(toolbar)
        self.address = QLineEdit(address)
        self.address.setPlaceholderText("Enter a Monero payout address")
        self.address.setAccessibleName("Monero payout address")
        self.address.returnPressed.connect(self.refresh)
        toolbar.addWidget(self.address, 1)
        copy = QPushButton("Copy address")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.address.text().strip()))
        toolbar.addWidget(copy)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        toolbar.addWidget(self.refresh_button)
        self.auto = QCheckBox("Auto-refresh")
        self.auto.setToolTip("Refresh every 60 seconds while the dashboard is visible")
        self.auto.setChecked(True)
        toolbar.addWidget(self.auto)
        self.pop = QPushButton("Pop out")
        self.pop.clicked.connect(self.pop_requested)
        toolbar.addWidget(self.pop)
        self.status = QLabel("Open this tab to load the Observer data.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.farm = QLabel()
        self.farm.setWordWrap(True)
        self.farm.setTextFormat(Qt.TextFormat.PlainText)
        self.farm.setStyleSheet("background:#163426;color:#f5d078;padding:8px;font-weight:bold;")
        layout.addWidget(self.farm)

        self.gauges = PayoutGauges()
        layout.addWidget(self.gauges)
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(lambda index: self.gauges.setVisible(index == 0))
        self.views = {}
        for name in ("Overview", "Shares", "Payouts", "Blocks found", "Likely sweeps"):
            view = QTextBrowser()
            view.setOpenLinks(False)
            view.anchorClicked.connect(QDesktopServices.openUrl)
            self.views[name] = view
            self.tabs.addTab(view, name)
        layout.addWidget(self.tabs, 1)

        effort = QHBoxLayout()
        effort.addWidget(QLabel("Local hashrate for effort"))
        self.rate = QDoubleSpinBox()
        self.rate.setAccessibleName("Local hashrate")
        self.rate.setRange(0, 1e9)
        self.rate.setSpecialValueText("Use estimate")
        self.rate.valueChanged.connect(self.render)
        effort.addWidget(self.rate)
        self.unit = QComboBox()
        for label, scale in (("H/s", 1), ("kH/s", 1000), ("MH/s", 10**6), ("GH/s", 10**9)):
            self.unit.addItem(label, scale)
        self.unit.setCurrentIndex(1)
        self.unit.currentIndexChanged.connect(self.render)
        effort.addWidget(self.unit)
        effort.addStretch()
        open_source = QPushButton("Open original Observer")
        open_source.clicked.connect(self.open_source)
        effort.addWidget(open_source)
        layout.addLayout(effort)
        self.timer = QTimer(self)
        self.timer.setInterval(60000)
        self.timer.timeout.connect(self.auto_refresh)
        self.timer.start()

    def update_farm(self):
        default = Path.home() / ".local/share/megatron-xmr2/p2pool"
        directory = QSettings("Lakeops", "Megatron").value("p2pool/dataRoot", str(default), type=str)
        local = stratum_snapshot(directory)
        stats = local["stats"]
        if not stats:
            self.farm.setText("Lakeops farm · " + local["status"])
            return
        rate = stats.get("hashrate_15m")
        self.farm.setText(
            f"Lakeops farm · {number(stats.get('connections'))} connections · "
            f"{hashrate(rate) if rate is not None else '—'} (15 min estimate) · "
            f"{number(stats.get('total_stratum_shares'))} accepted Stratum shares this session"
        )

    def showEvent(self, event):
        super().showEvent(event)
        self.update_farm()
        if self.data is None and self.address.text().strip():
            self.refresh()

    def open_source(self):
        address = self.address.text().strip()
        if WALLET.fullmatch(address):
            QDesktopServices.openUrl(QUrl(f"{ORIGIN}/miner/{address}?refresh"))

    def auto_refresh(self):
        if self.isVisible() and self.auto.isChecked() and self.address.text().strip() and self.address.text().strip() == self.loaded_address:
            self.refresh()

    def refresh(self):
        self.update_farm()
        if self.job:
            return
        address = self.address.text().strip()
        if not WALLET.fullmatch(address):
            self.status.setText("Enter a 95-character Monero primary address or subaddress.")
            return
        if address != self.loaded_address:
            self.data = None
            self.gauges.set_snapshot(None)
            for view in self.views.values():
                view.clear()
        self.loaded_address = address
        self.refresh_button.setEnabled(False)
        self.status.setText(f"Refreshing {SIDECHAIN} Observer data…")
        self.job = Fetch(address)
        self.job.signals.finished.connect(self.receive)
        QThreadPool.globalInstance().start(self.job)

    def receive(self, address, data, error):
        self.job = None
        self.refresh_button.setEnabled(True)
        if error:
            prefix = "Refresh failed. Showing the last successful update." if self.data else "Could not load Observer data."
            self.status.setText(f"{prefix} {error}")
            return
        self.data = data
        side = data["chain"]["sidechain"]
        counts = weights(data["positions"], side["height"], side["window_size"], side["uncle_penalty"]) if data["positions"] is not None else None
        self.gauges.set_snapshot(data, counts)
        unavailable = [name for name in ("positions", "shares", "orphans", "blocks", "payouts", "sweeps") if data[name] is None]
        status = f"Updated {when(time.time())} · {SIDECHAIN} P2Pool"
        if unavailable:
            status += " · Some sections are temporarily unavailable"
        self.status.setText(status)
        self.render()

    def display(self, name, html):
        view = self.views[name]
        position = view.verticalScrollBar().value()
        view.setHtml(
            '<style>body{color:#e2eee4;font-size:14px;} h1,h2{color:#ecca77;} '
            'a{color:#a0ecc0;} th{background:#294a36;color:#ffe2a0;} td{background:#193525;}</style>' + html
        )
        view.verticalScrollBar().setValue(position)

    def render(self, *_):
        if self.data is None:
            return
        data = self.data
        address = self.loaded_address
        miner = data["miner"]
        pool = data["chain"]
        side, main = pool["sidechain"], pool["mainchain"]
        tip, depth, window = side["height"], data["depth"], side["window_size"]
        positions = data["positions"]
        estimated_rate = 0
        stats = "<p>Current and daily estimates are temporarily unavailable.</p>"
        if positions is not None:
            totals = [weights(positions, tip, size, side["uncle_penalty"]) for size in (window, depth)]
            total_weight = side["window"]["weight"]
            daily_weight = total_weight * side["block_time"] * depth // window
            if total_weight and daily_weight:
                estimated_rate = side["difficulty"] * totals[1][2] // daily_weight
                rows = []
                for index, (period, (blocks, uncles, weight)) in enumerate(zip(("Payout window", "Daily estimate"), totals)):
                    daily_denominator = 4 * total_weight * side["max_window_size"] / window
                    denominator = daily_denominator if index else total_weight
                    ratio = weight / denominator
                    reward_weight = total_weight if index == 0 else daily_weight
                    reward = weight * main["base_reward"] // total_weight if index == 0 else reward_weight * (weight * main["base_reward"] // reward_weight) // main["next_difficulty"]
                    if not totals[0][2]:
                        reward = 0
                    rows.append((period, number(blocks), number(uncles), hashrate(ratio * side["difficulty"] / side["block_time"]), f"{ratio:.3%}", f"{xmr(reward)} · {usd_estimate(reward / 1e12, data.get('usd_quote'))}"))
                stats = table(("Period", "Shares", "Uncles", "Share-based hashrate", "Pool share", "Estimated reward"), rows)

        quote = data.get("usd_quote")
        if quote:
            stats += f'<p>USD estimates use CoinGecko · ${quote["price"]:,.2f}/XMR · {when(quote["time"])}</p>'

        counts = miner.get("shares", [])
        historical = "—"
        if len(counts) > 1:
            historical = f'About {number(counts[1]["shares"])} shares, {number(counts[1]["uncles"])} uncles, {number(counts[0]["shares"])} orphans'
        wallet_info = f'<p><b>Payout address</b> · {escape(address)}</p>'
        if miner.get("address") and miner["address"] != address:
            wallet_info += f'<p><b>Derived P2Pool address</b> · {escape(str(miner["address"]))}</p>'
        if miner.get("alias"):
            wallet_info += f'<p><b>Miner alias</b> · {escape(str(miner["alias"]))} (user supplied)</p>'
        if address.startswith("4"):
            options = f"/miner-options/{address}"
            wallet_info += f'<p>{link(options + "#mineralias", "Change miner alias")} · {link(options + "#webhooks", "Configure webhooks")}</p>'
        tip_info = f'<p>Last share · <b>{relative(miner.get("last_share_timestamp"))}</b> · {when(miner.get("last_share_timestamp"))}<br>Lifetime estimate · {historical}<br>P2Pool height · {number(tip)} &nbsp; | &nbsp; Window · {number(window)} blocks</p>'
        release = pool.get("versions", {}).get("p2pool", {}).get("version", "")
        shares = data["shares"]
        latest_software = software(shares[0]) if shares else ""
        if latest_software and latest_software != "—":
            tip_info += f'<p>Last share software · {latest_software} &nbsp; | &nbsp; Current P2Pool release · {escape(release or "—")}</p>'
        if not miner.get("last_share_timestamp"):
            tip_info += f'<p>No shares have been reported for this wallet. {link("/miner/" + address, "Open average share time and connectivity tools")}</p>'
        self.display("Overview", f"<p>When {SIDECHAIN} finds a Monero block, every eligible share earns a portion. "
                     "When the oldest share expires, younger shares can still earn.</p>"
                     f"{stats}<h2>Wallet overview</h2>{wallet_info}{tip_info}")
        self.show_history(data, address, self.rate.value() * self.unit.currentData() or estimated_rate)

    def show_history(self, data, address, rate):
        def share_table(shares):
            rows = None if shares is None else []
            for index, share in enumerate(shares or []):
                share_id = share["template_id"]
                difficulty = share["difficulty"]
                effort = "—"
                if rate and difficulty and index + 1 < len(shares) and share["inclusion"] != 0:
                    seconds = max(0, share["timestamp"] - shares[index + 1]["timestamp"])
                    effort = f"{rate * seconds / difficulty:.1%}"
                uncle_penalty = data["chain"]["sidechain"]["uncle_penalty"]
                kind = "Share"
                valuation = "100%"
                weight = difficulty
                if share["inclusion"] == 0:
                    kind, valuation, weight = "Orphan", "0%", 0
                elif is_uncle(share):
                    kind, valuation = "Uncle", f"{100 - uncle_penalty}%"
                    weight -= difficulty * uncle_penalty // 100
                elif uncles := share.get("uncles"):
                    valuation += f" + {uncle_penalty}% of {len(uncles)} uncle(s)"
                    weight += sum(uncle["difficulty"] * uncle_penalty // 100 for uncle in uncles)
                rows.append((
                    link(f"/share/{share_id}", number(share["side_height"])),
                    link(f"/share/{share_id}", share_id[:12]),
                    link(f"/api/redirect/block/{share['main_height']}", number(share["main_height"])),
                    f'{relative(share["timestamp"])}<br>{when(share["timestamp"])}',
                    effort, escape(str(data["miner"].get("alias") or "This wallet")), software(share),
                    number(weight), valuation, kind,
                ))
            return table(("P2Pool height", "Share ID", "Monero height", "Time", "Effort", "Found by",
                          "Software", "Weight", "Valuation", "Type"), rows)

        self.display("Shares", f'<h2>Recent shares</h2>{share_table(data["shares"])}'
                     f'<h2>Recent orphaned shares</h2>{share_table(data["orphans"])}')

        payouts = data["payouts"]
        proof_suffix = f"?address={address}" if address.startswith("8") else ""
        rows = None if payouts is None else [
            (link(f"/api/redirect/block/{p['main_height']}", number(p["main_height"])),
             link(f"/share/{p['template_id']}", number(p["side_height"])),
             f'{relative(p["timestamp"])}<br>{when(p["timestamp"])}',
             xmr(p["coinbase_reward"]), number(p["global_output_index"]),
             link(f"/transaction-lookup?txid={p['coinbase_id']}", p["coinbase_id"][:12]),
             link(f"/proof/{p['main_id']}/{p['coinbase_output_index']}{proof_suffix}",
                  f'Proof #{p["coinbase_output_index"]}')) for p in payouts[:10]
        ]
        self.display("Payouts", "<h2>Recent payouts</h2>" + table(
            ("Monero height", "P2Pool height", "Time", "Reward", "Output index", "Coinbase", "Payout proof"), rows
        ) + f'<p>{link("/payouts/" + address, "View full payout history")}</p>')

        blocks = data["blocks"]
        rows = None if blocks is None else [
            (link(f"/api/redirect/block/{b['main_block']['height']}", number(b["main_block"]["height"])),
             link(f"/share/{b['main_block']['side_template_id']}", number(b["side_height"])),
             f'{relative(b["main_block"]["timestamp"])}<br>{when(b["main_block"]["timestamp"])}',
             number(b.get("transaction_count")), xmr(b["main_block"]["reward"]),
             number(b.get("window_outputs")),
             link(f"/api/redirect/transaction/{b['main_block']['coinbase_id']}", b["main_block"]["coinbase_id"][:12]),
             escape(b["main_block"].get("coinbase_private_key", "—"))) for b in blocks
        ]
        self.display("Blocks found", "<h2>Recent Monero blocks found</h2>" + table(
            ("Monero height", "P2Pool height", "Time", "Transactions", "Block reward", "Outputs", "Coinbase", "Coinbase proof key"), rows
        ) + f'<p>{link("/blocks?miner=" + address, "View all found blocks")}</p>')

        sweeps = data["sweeps"]
        rows = None if sweeps is None else [
            (link(f"/transaction-lookup?txid={s['id']}", s["id"][:12]),
             f'{relative(s["timestamp"])}<br>{when(s["timestamp"])}', "This wallet",
             number(s["input_decoy_count"]), f'{s["input_count"]} / {len(s.get("global_output_indices", []))}',
             *(f'{number(s.get(stem + "_count"))} ({s.get(stem + "_ratio", 0):.1%})'
               for stem in ("miner", "other_miners", "no_miner")),
             xmr(s["value"])) for s in sweeps
        ]
        self.display("Likely sweeps", "<h2>Recent likely sweeps</h2>" + table(
            ("Transaction", "Time", "Likely owner", "Decoys per input", "Inputs / outputs", "Self decoys",
             "Other miner decoys", "Unknown decoys", "Coinbase value"), rows
        ) + f'<p>{link("/sweeps?miner=" + address, "View sweep history")}</p>')


class ObserverWindow(QMainWindow):
    redock = Signal()

    def closeEvent(self, event):
        self.redock.emit()
        super().closeEvent(event)


class ObserverDeck(QTabWidget):
    """Move one dashboard between the main tabs and a separate native window."""

    def __init__(self, main_page, address):
        super().__init__()
        self.setStyleSheet("""
            QTabWidget::pane {border:0;}
            QTabBar::tab {background:#18382a;color:#d4e7d8;padding:8px 16px;}
            QTabBar::tab:selected {background:#33583c;color:#fff;}
        """)
        self.addTab(main_page, "Command Deck")
        self.add_observer(HashVaultTab(address), "HashVault Observer")
        self.add_observer(ObserverTab(address), f"{SIDECHAIN} Observer")

    def add_observer(self, page, title):
        self.addTab(page, title)
        dock = ObserverDock(self, page, title)
        page.pop_requested.connect(dock.toggle_observer)


class ObserverDock(QObject):
    def __init__(self, deck, page, title):
        super().__init__(deck)
        self.deck = deck
        self.observer = page
        self.title = title
        self.placeholder = QWidget(deck)
        self.placeholder.hide()
        self.placeholder.setObjectName("observerPlaceholder")
        self.placeholder.setStyleSheet("QWidget#observerPlaceholder {background:#0b2018;}")
        self.placeholder.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout(self.placeholder)
        notice = QLabel(f"The {self.title} is open in a separate window.")
        notice.setStyleSheet("color:#deeada;")
        layout.addWidget(notice)
        recall = QPushButton("Bring back to Megatron")
        recall.clicked.connect(self.toggle_observer)
        layout.addWidget(recall, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        self.detached = None

    def toggle_observer(self):
        if self.detached is not None:
            self.detached.close()
            return
        index = self.deck.indexOf(self.observer)
        self.deck.removeTab(index)
        self.deck.insertTab(index, self.placeholder, self.title)
        self.deck.setCurrentIndex(0)
        self.detached = ObserverWindow(self.deck.window(), Qt.WindowType.Window)
        self.detached.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.detached.setWindowTitle(f"Megatron XMR 2.0 · {self.title}")
        self.detached.setCentralWidget(self.observer)
        self.detached.redock.connect(self.redock)
        self.observer.pop.setText("Dock in Megatron")
        current_screen = self.deck.window().screen()
        target = next((screen for screen in QApplication.screens() if screen != current_screen), current_screen)
        if target:
            self.detached.setScreen(target)
            area = target.availableGeometry()
            self.detached.resize(min(1320, area.width()), min(880, area.height()))
            self.detached.move(area.center() - self.detached.rect().center())
        # QStackedWidget explicitly hides a removed page. Reparenting alone
        # leaves it hidden even after its new top-level window is shown.
        self.observer.show()
        self.detached.show()

    def redock(self):
        window = self.detached
        self.detached = None
        index = self.deck.indexOf(self.placeholder)
        self.deck.removeTab(index)
        self.deck.insertTab(index, window.takeCentralWidget(), self.title)
        self.observer.pop.setText("Pop out")
        self.deck.setCurrentWidget(self.observer)
