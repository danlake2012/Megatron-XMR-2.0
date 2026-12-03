"""WebEngine command deck: local HTML/CSS front end, read-only Python telemetry."""
import json
import math
import os
import subprocess
import sqlite3
import sys
import time
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import QObject, Property, QThreadPool, QTimer, QRunnable, Signal, Slot, Qt, QUrl, QProcess
from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView

from .verus_observer import VerusObserver
from .xelis_observer import XelisObserver
from .xelis_pool import XelisPool
from .verus_telemetry import collect_verus
from .farm import collect, read_config
from .coin_manager import CoinSelection
from .wow_observer import WowObserver
from .wow_price import WowPrice
from .wownero_miner import WowMiner
from .wownero_wallet import ATOMIC as WOW_ATOMIC, mining_wallet_summary
from .zephyr_dialog import Job, ZephyrDialog
from .zephyr_telemetry import ZephyrTelemetry
from .block_alarm import check_rewards, new_block_rewards
from .settings import SettingsDialog
from .nano_observer_tab import ObserverDeck


class WorkerSignals(QObject):
    complete=Signal(object,object,object)
    failed=Signal(str)


class PollWorker(QRunnable):
    def __init__(self,config):
        super().__init__()
        self.config=config
        self.signals=WorkerSignals()

    def run(self):
        try:
            readings,node=collect(self.config["workers"])
            wallet=check_rewards(self.config.get("wallet_rpc",{}))
            self.signals.complete.emit(readings,node,wallet)
        except Exception as exc:
            self.signals.failed.emit(str(exc))


class Bridge(QObject):
    telemetry=Signal(str)
    alarm=Signal(str)
    settingsChanged=Signal(str)
    updateStatus=Signal(str)
    cpuOptimizerStatus=Signal(str)
    coinSelectionChanged=Signal(str)
    zephyrTelemetry=Signal(str)
    xelisTelemetry=Signal(str)
    verusTelemetry=Signal(str)
    wowneroTelemetry=Signal(str)

    def __init__(self,window):
        super().__init__()
        self.window=window
        self.pool_view = None

    @Slot(result=str)
    def coinSelection(self):
        return json.dumps(self.window.coin_selection.public_state())

    @Slot(str)
    def selectCoin(self, ticker):
        selection = self.window.coin_selection
        try:
            selection.select(ticker)
        except ValueError:
            selection.error = "Could not save coin selection. Check local coin preferences."
        except OSError:
            selection.error = "Could not write coin preferences. Previous view kept."
        self.coinSelectionChanged.emit(self.coinSelection())
        if selection.selected == "ZEPH":
            self.window.poll_zephyr()
        elif selection.selected == "WOW":
            self.window.poll_wownero()
        elif selection.selected == "XEL":
            self.window.poll_xelis()
        elif selection.selected == "VRSC":
            self.window.poll_verus()

    @Slot()
    def openP2Pool(self):
        from .p2pool_dialog import P2PoolDialog
        if self.pool_view is None:
            self.pool_view = P2PoolDialog(self.window)
        self.pool_view.show()
        self.pool_view.raise_()
        self.pool_view.activateWindow()

    @Slot()
    def openWowneroSettings(self):
        from .wownero_settings import WowneroSettings
        WowneroSettings(self.window.coin_selection, self.window, self.window.wownero_miner,
                       self.window.config["workers"]).exec()

    @Slot()
    def openZephyrWallet(self):
        self.window.open_zephyr_wallet()

    @Slot()
    def openSettings(self):
        dialog=SettingsDialog(self.window.config,self.window)
        if dialog.exec():
            self.window.config=dialog.config
            self.settingsChanged.emit(json.dumps(self.window.config.get("electricity",{})))
            self.window.poll()

    @Slot()
    def checkUpdate(self):
        self.window.check_update()

    @Slot()
    def installUpdate(self):
        self.window.install_update()

    @Slot()
    def restartToUpdate(self):
        self.window.restart_app()

    @Slot()
    def openFanOptimizer(self):
        self.window.open_fan_optimizer()

    @Slot(result=str)
    def cpuOptimizerWorkers(self):
        return json.dumps([worker["name"] for worker in self.window.config["workers"]])

    @Slot(str)
    def openCpuOptimizer(self, worker):
        self.window.open_cpu_optimizer(worker)

    @Slot()
    def cancelCpuOptimizer(self):
        self.window.cancel_cpu_optimizer()

    @Slot()
    def toggleFullscreen(self):
        if self.window.isFullScreen():
            self.window.showNormal()
        else:
            self.window.showFullScreen()

    @Slot()
    def minimize(self):
        self.window.showMinimized()

    @Slot()
    def closeApp(self):
        self.window.close()


class WebCommandDeck(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MEGATRON XMR 2.0 • WEB COMMAND DECK")
        self.resize(1600,900)
        self.config=read_config()
        self.coin_selection = CoinSelection()
        self.wownero_miner = WowMiner()
        self.wallet_stats = {}
        self.wallet_session = None
        self.reward_since = int(time.time())
        self.wow_price = WowPrice()
        self.reward_poll_at = 0
        self.reward_job = None
        self.xelis_pool = XelisPool()
        self.xelis_job = None
        self.verus_job = None
        self.wownero_job = None
        QApplication.instance().aboutToQuit.connect(self.wownero_miner.terminate_on_exit)
        QApplication.instance().aboutToQuit.connect(self.wownero_miner.lan.close)
        self.zephyr_dialog = None
        self.zephyr_monitor = ZephyrTelemetry()
        self.zephyr_job = None
        self.zephyr_closing = False
        self.repo=Path(__file__).resolve().parent.parent
        self.artwork_watcher=None
        watcher=self.repo/'scripts'/'watch_artwork.py'
        if watcher.is_file():
            try:
                self.artwork_watcher=subprocess.Popen(
                    [sys.executable,str(watcher)],cwd=str(self.repo),
                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL)
            except OSError:
                self.artwork_watcher=None
        self.update_process=None
        self.cpu_optimizer_process = None
        self.cpu_optimizer_stopping = False
        self.close_after_cpu_optimizer = False
        self.update_ready=False
        self.history_path=Path.home()/'.local/share/megatron-xmr2/hashrate-history.sqlite3'
        self.history_path.parent.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(self.history_path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS samples (ts INTEGER PRIMARY KEY, rate REAL NOT NULL, online INTEGER NOT NULL)')
        self.pending=False
        self.active_job=None
        self.pool=QThreadPool.globalInstance()
        self.web=QWebEngineView(self)
        self.setCentralWidget(ObserverDeck(self.web, (self.config.get("wallet_rpc") or {}).get("address", "")))
        self.bridge=Bridge(self)
        self.xelis_observer = XelisObserver()
        self.centralWidget().add_observer(self.xelis_observer, "Xelis Dashboard")
        self.verus_observer = VerusObserver(self.config, self.history_path)
        self.centralWidget().add_observer(self.verus_observer, "Verus Dashboard")
        if self.coin_selection.selected == "VRSC":
            self.centralWidget().setCurrentWidget(self.verus_observer)
        self.bridge.alarm.connect(self.reward_popup)
        self.wow_observer = WowObserver(self.bridge.openWowneroSettings)
        self.centralWidget().add_observer(self.wow_observer, "WOW Observer")
        self.channel=QWebChannel(self.web.page())
        self.channel.registerObject("bridge",self.bridge)
        self.web.page().setWebChannel(self.channel)
        path=Path(__file__).resolve().parent.parent/"web"/"index.html"
        self.web.load(QUrl.fromLocalFile(str(path)))
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(self.config["poll_seconds"]*1000)
        QTimer.singleShot(1200,self.poll)
        QTimer.singleShot(2500,self.check_update)


    def open_fan_optimizer(self):
        script=self.repo/"scripts"/"fan_optimizer.py"
        if not script.is_file():
            self.update_message("error","Fan Optimizer is not installed yet")
            return
        try:
            subprocess.Popen([sys.executable,str(script)],cwd=str(self.repo),
                             stdin=subprocess.DEVNULL,start_new_session=True)
        except OSError as exc:
            self.update_message("error","Fan Optimizer launch failed: "+str(exc)[:120])

    def cpu_optimizer_status(self, state, message):
        self.bridge.cpuOptimizerStatus.emit(json.dumps({"state": state, "message": message}))

    def open_cpu_optimizer(self, worker):
        if self.cpu_optimizer_process is not None:
            return
        script = self.repo / "scripts" / "cpu_optimizer.py"
        if not script.is_file():
            self.cpu_optimizer_status("error", "CPU Optimizer script is missing.")
            return

        if worker not in {"local", "all"} and (
            not worker.isdecimal() or int(worker) >= len(self.config["workers"])
        ):
            self.cpu_optimizer_status("error", "The selected worker is unavailable.")
            return

        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.setWorkingDirectory(str(self.repo))
        self.cpu_optimizer_process = process
        self.cpu_optimizer_stopping = False
        pending = b""

        def read_output(final=False):
            nonlocal pending
            lines = (pending + bytes(process.readAllStandardOutput())).split(b"\n")
            pending = lines.pop()
            if final and pending:
                lines.append(pending)
            for line in lines:
                message = line.decode("utf-8", "replace").strip()
                if message:
                    self.cpu_optimizer_status("output", message)

        def complete(state, message):
            self.cpu_optimizer_process = None
            self.cpu_optimizer_status(state, message)
            process.deleteLater()
            if self.close_after_cpu_optimizer:
                self.close()

        def finished(code, status):
            read_output(final=True)
            if code == 0 and status == QProcess.ExitStatus.NormalExit:
                complete("done", "Measurement complete.")
            elif code == 130 or self.cpu_optimizer_stopping:
                complete("done", "Measurement cancelled.")
            else:
                complete("error", "Optimizer stopped. See the details above.")

        def failed(error):
            if error == QProcess.ProcessError.FailedToStart:
                complete("error", process.errorString())

        def started():
            process.closeWriteChannel()
            if self.cpu_optimizer_stopping:
                process.terminate()

        process.started.connect(started)
        process.readyReadStandardOutput.connect(read_output)
        process.finished.connect(finished)
        process.errorOccurred.connect(failed)
        self.cpu_optimizer_status("start", "Starting CPU measurement…")
        args = ["-u", "-m", "scripts.cpu_optimizer", "--worker", worker]
        if worker == "local":
            if self.coin_selection.selected == "ZEPH":
                args.extend(["--coin", "zephyr"])
            args.extend(["--run", "--live-if-running", "--apply"])
        process.start(sys.executable, args)

    def cancel_cpu_optimizer(self):
        process = self.cpu_optimizer_process
        if process is not None and not self.cpu_optimizer_stopping:
            self.cpu_optimizer_stopping = True
            self.cpu_optimizer_status("stopping", "Stopping the CPU measurement…")
            process.terminate()

    def update_message(self, state, message):
        self.bridge.updateStatus.emit(json.dumps({"state":state,"message":message}))

    def run_git(self, args, callback, program="git", message="Checking repository…"):
        if self.update_process is not None:
            self.update_message("busy","Update operation already running")
            return
        proc=QProcess(self)
        proc.setWorkingDirectory(str(self.repo))
        self.update_process=proc
        self.update_message("busy",message)
        def finished(code, status):
            stdout=bytes(proc.readAllStandardOutput()).decode("utf-8","replace").strip()
            stderr=bytes(proc.readAllStandardError()).decode("utf-8","replace").strip()
            self.update_process=None
            proc.deleteLater()
            callback(code==0, stdout, stderr)
        proc.finished.connect(finished)
        def failed(error):
            if error == QProcess.ProcessError.FailedToStart:
                self.update_process=None
                proc.deleteLater()
                callback(False, "", proc.errorString())
        proc.errorOccurred.connect(failed)
        proc.start(program, args)

    def check_update(self):
        self.run_git(["fetch","--quiet","origin","main"],self._checked_fetch)

    def _checked_fetch(self, ok, out, err):
        if not ok:
            self.update_message("error","Update check failed: "+err[-160:])
            return
        self.run_git(["rev-list","--count","HEAD..origin/main"],self._checked_count)

    def _checked_count(self, ok, out, err):
        if not ok or not out.isdigit():
            self.update_message("error","Cannot determine update status")
            return
        count=int(out)
        self.update_ready=False
        if count==0:
            self.update_message("current","Up to date")
        else:
            self.update_message("available",f"{count} commit(s) available • select UPDATE")

    def install_update(self):
        if self.update_process is not None:
            self.update_message("busy","Update already running")
            return
        self.update_ready=False
        self.run_git(["-m", "megatron_xmr2.update_repo"], self._installed,
                     program=sys.executable, message="Installing update…")

    def _installed(self, ok, out, err):
        if not ok:
            self.update_message("error", "Update stopped: " + (err or out))
        elif out == "current":
            self.update_message("current", "Up to date")
        else:
            self.update_ready=True
            self.update_message("ready", "Update installed • select RESTART TO UPDATE")

    def restart_app(self):
        if self.zephyr_dialog is not None and (
            self.zephyr_dialog.job is not None or self.zephyr_dialog.wallet.connected
        ):
            self.update_message("error", "Lock the Zephyr wallet and finish its operation before restarting.")
            return
        if self.cpu_optimizer_process is not None:
            self.update_message("error", "Cancel the CPU benchmark before restarting.")
            return
        if not self.update_ready:
            self.update_message("error","Install an update before restarting")
            return
        executable=str(self.repo/".venv/bin/python")
        if not Path(executable).exists():
            executable=sys.executable
        started,_=QProcess.startDetached(executable,[str(self.repo/"web_app.py")],str(self.repo))
        if started:
            QApplication.instance().quit()
        else:
            self.update_message("error","Could not launch updated application")

    def open_zephyr_wallet(self):
        if self.zephyr_dialog is None:
            self.zephyr_dialog = ZephyrDialog(self, self.coin_selection)
            self.zephyr_dialog.sessionClosed.connect(self.closed_zephyr_wallet)
            self.zephyr_dialog.confirmedReward.connect(self.bridge.alarm.emit)
        self.zephyr_dialog.show()
        self.zephyr_dialog.raise_()
        self.zephyr_dialog.activateWindow()
        self.zephyr_dialog.diagnostics()

    def closed_zephyr_wallet(self):
        if self.zephyr_closing:
            self.zephyr_dialog = None
            self.close()

    def poll_zephyr(self):
        if self.zephyr_job is not None:
            return
        power = dict(self.config.get("electricity") or {})
        watts = self.coin_selection.zephyr_profile()["watts"]
        job = Job(lambda: self.zephyr_monitor.snapshot(power, watts))
        job.signals.done.connect(self.zephyr_received)
        self.zephyr_job = job
        self.pool.start(job)

    def zephyr_received(self, result, error):
        self.zephyr_job = None
        self.bridge.zephyrTelemetry.emit(json.dumps(result if not error else {"error": error}))

    def reward_popup(self, message):
        box = QMessageBox(QMessageBox.Icon.Information, "MEGATRON • Block reward", message,
                          QMessageBox.StandardButton.Ok, self)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        box.show()
        box.raise_()

    def poll_wow_rewards(self):
        unlock = self.wownero_miner.wallet_unlock
        session = self.wownero_miner.wallet_generation
        if self.wallet_session != session:
            self.wallet_stats = {}
            self.wallet_session = session
            self.reward_poll_at = 0
        if unlock is None or self.reward_job is not None or time.monotonic() < self.reward_poll_at:
            return
        self.reward_poll_at = time.monotonic() + 60
        self.reward_job = Job(lambda: (session, mining_wallet_summary(unlock, self.reward_since)))
        self.reward_job.signals.done.connect(self.wow_rewards_received)
        self.pool.start(self.reward_job)

    def wow_rewards_received(self, result, error):
        self.reward_job = None
        if error:
            self.wallet_stats = {"status": "Wallet update unavailable"}
            self.wow_observer.log_event("ERROR", "Wallet update unavailable")
        elif result[0] == self.wownero_miner.wallet_generation:
            data = result[1]
            self.wow_observer.record_balance(self.wownero_miner.wallet_unlock[0], data["balance"])
            self.wallet_stats = {key: data[key] for key in ("balance", "blocks_today", "blocks", "last_reward", "history")}
            for row in data["alerts"]:
                amount = Decimal(row["amount"]) / WOW_ATOMIC
                self.wow_observer.log_event("REWARD", f"Block {row['height']:,} · {amount:f} WOW · {row['found_by']}")
                self.bridge.alarm.emit(f"Wownero block {row['height']:,} • Found by: {row['found_by']} • {amount:f} WOW")

    def poll_xelis(self):
        if self.xelis_job is None:
            self.xelis_job = Job(lambda: dict(collect_verus(self.config["workers"], xelis=True), pool=self.xelis_pool.read()))
            self.xelis_job.signals.done.connect(self.xelis_received)
            self.pool.start(self.xelis_job)

    def xelis_received(self, readings, error):
        self.xelis_job = None
        self.xelis_observer.update_readings(readings)
        self.bridge.xelisTelemetry.emit(json.dumps(readings or {}))

    def poll_verus(self):
        if self.verus_job is None:
            self.verus_job = Job(lambda: collect_verus(self.config["workers"]))
            self.verus_job.signals.done.connect(self.verus_received)
            self.pool.start(self.verus_job)

    def verus_received(self, readings, error):
        self.verus_job = None
        self.bridge.verusTelemetry.emit(json.dumps(readings or {}))

    def poll_wownero(self):
        if self.wownero_job is not None:
        self.verus_observer.workers(readings)
            return
        def collect_wow():
            data = self.wownero_miner.telemetry(self.config["workers"])
            data["price_quote"] = self.wow_price.current()
            return data

        job = Job(collect_wow)
        job.signals.done.connect(self.wownero_received)
        self.wownero_job = job
        self.pool.start(job)

    def wownero_received(self, result, error):
        self.wownero_job = None
        data = result if not error else {}
        if self.wownero_miner.wallet_unlock is None:
            data["wallet"] = {"status": "Open WOW wallet to view balance and blocks"}
        elif self.wallet_session == self.wownero_miner.wallet_generation:
            data["wallet"] = self.wallet_stats
        if error:
            self.wow_observer.sync_status.setText("Node sync status unavailable")
            self.wow_observer.log_event("ERROR", "Worker telemetry unavailable")
        else:
            names = {w["host"]: w["name"] for w in self.config["workers"]}
            self.wow_observer.record_telemetry(data, names)
        self.bridge.wowneroTelemetry.emit(json.dumps(data))

    def closeEvent(self,event):
        if self.zephyr_dialog is not None and (
            self.zephyr_dialog.job is not None or self.zephyr_dialog.wallet.connected
        ):
            self.zephyr_closing = True
            event.ignore()
            self.zephyr_dialog.shutdown()
            return
        if self.cpu_optimizer_process is not None:
            self.close_after_cpu_optimizer = True
            self.cancel_cpu_optimizer()
            event.ignore()
            return
        if self.artwork_watcher is not None and self.artwork_watcher.poll() is None:
            self.artwork_watcher.terminate()
        super().closeEvent(event)

    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_F11:
            self.bridge.toggleFullscreen()
        elif event.key()==Qt.Key.Key_Escape and self.isFullScreen():
            self.showNormal()
        else:
            super().keyPressEvent(event)

    def poll(self):
        self.poll_wow_rewards()
        if self.coin_selection.selected == "XEL" or self.xelis_observer.isVisible():
            self.poll_xelis()
        if self.coin_selection.selected == "VRSC" or self.verus_observer.isVisible():
            self.poll_verus()
        if self.coin_selection.selected == "ZEPH":
            self.poll_zephyr()
        if self.coin_selection.selected == "WOW" or self.wow_observer.isVisible():
            self.poll_wownero()
        if self.pending:
            return
        self.pending=True
        self.active_job=PollWorker(self.config)
        self.active_job.signals.complete.connect(self.received)
        self.active_job.signals.failed.connect(self.failed)
        self.pool.start(self.active_job)

    def failed(self,message):
        self.pending=False
        self.active_job=None
        self.bridge.telemetry.emit(json.dumps({"error":message,"verified":False}))

    def received(self,readings,node,wallet):
        self.pool_readings = readings
        self.pending=False
        self.active_job=None
        now=time.time()
        active=[r for r in readings if r.is_live(now)]
        total=sum(r.rate for r in active)
        difficulty=node.get("difficulty")
        def odds(seconds):
            if not total or not isinstance(difficulty,(int,float)) or difficulty<=0:
                return None
            probability=-math.expm1(-total*seconds/difficulty)
            return math.ceil(1/probability) if probability>0 else None
        # One observed sample per minute. Averages exclude offline observations;
        # coverage makes gaps explicit rather than pretending 24h/7d/30d were mined.
        summary={}
        # Persist actual observed farm rates; no fabricated historical samples.
        try:
            with sqlite3.connect(self.history_path,timeout=2) as db:
                db.execute("INSERT OR REPLACE INTO samples(ts,rate,online) VALUES(?,?,?)",(int(now)//60*60,total,len(active)))
                db.execute("DELETE FROM samples WHERE ts < ?",(int(now)-31*86400,))
                rows=db.execute("SELECT ts,rate,online FROM samples WHERE ts >= ? ORDER BY ts",(int(now)-86400,)).fetchall()
                for key,days in (("24h",1),("7d",7),("30d",30)):
                    count,avg,first,last=db.execute(
                        "SELECT COUNT(*),AVG(rate),MIN(ts),MAX(ts) FROM samples "
                        "WHERE ts >= ? AND online > 0 AND rate > 0",
                        (int(now)-days*86400,)
                    ).fetchone()
                    summary[key]={"avg":round(avg,1) if avg is not None else None,
                                  "samples":count,
                                  "coverage_pct":round(100*count/(days*1440),1),
                                  "first":first,"last":last}
            history=[{"ts":ts,"rate":rate} for ts,rate,online in rows if online>0]
        except sqlite3.Error:
            history=[]
            summary={}
        payload={"history24":history,"history_summary":summary,"total":total,"online":len(active),"expected":len(readings),
                 "difficulty":difficulty,"height":node.get("height"),
                 "synced":bool(node.get("synchronized")),
                 "odds24":odds(86400),"odds7":odds(604800),
                 "workers":[{"name":r.name,"rate":r.rate if r.is_live(now) else None,
                             "temp":r.temp,"uptime":r.uptime,"online":r.is_live(now)} for r in readings],
                 "electricity":self.config.get("electricity",{})}
        rewards,state=wallet
        payload["wallet_status"]=state
        if rewards is not None:
            try:
                new=new_block_rewards(rewards,self.config.get("wallet_rpc",{}).get("address",""))
                if new:
                    amount=sum(t.get("amount",0) for t in new)/1e12
                    self.bridge.alarm.emit(f"BLOCK REWARD CONFIRMED • {amount:.12f} XMR")
            except (OSError,ValueError) as exc:
                payload["wallet_status"]="ALARM STATE ERROR: "+str(exc)[:80]
        self.bridge.telemetry.emit(json.dumps(payload))


def main():
    app=QApplication(sys.argv)
    from PySide6.QtDBus import QDBusConnection, QDBusInterface
    bus = QDBusConnection.sessionBus()
    service = "org.megatron.CommandDeck"
    if not bus.isConnected():
        QMessageBox.warning(None, "MEGATRON", "Could not connect to the desktop session bus.")
        return
    if not bus.registerService(service):
        QDBusInterface(service, "/Deck", "local.DeckFocus", bus).call("present")
        return
    window = WebCommandDeck()

    from PySide6.QtCore import ClassInfo

    @ClassInfo(**{"D-Bus Interface": "local.DeckFocus"})
    class DeckFocus(QObject):
        @Slot()
        def present(self):
            if window.isMinimized():
                window.showNormal()
            window.raise_()
            window.activateWindow()

    focus = DeckFocus(window)
    bus.registerObject("/Deck", focus, QDBusConnection.RegisterOption.ExportAllSlots)
    window.show()
    sys.exit(app.exec())
