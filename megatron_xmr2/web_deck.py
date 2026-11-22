"""WebEngine command deck: local HTML/CSS front end, read-only Python telemetry."""
import json
import math
import os
import subprocess
import sqlite3
import sys
import time
from pathlib import Path

from PySide6.QtCore import QObject, Property, QThreadPool, QTimer, QRunnable, Signal, Slot, Qt, QUrl, QProcess
from PySide6.QtWidgets import QApplication, QMainWindow
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView

from .farm import collect, read_config
from .block_alarm import check_rewards, new_block_rewards
from .settings import SettingsDialog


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

    def __init__(self,window):
        super().__init__()
        self.window=window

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
        self.update_ready=False
        self.history_path=Path.home()/'.local/share/megatron-xmr2/hashrate-history.sqlite3'
        self.history_path.parent.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(self.history_path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS samples (ts INTEGER PRIMARY KEY, rate REAL NOT NULL, online INTEGER NOT NULL)')
        self.pending=False
        self.active_job=None
        self.pool=QThreadPool.globalInstance()
        self.web=QWebEngineView(self)
        self.setCentralWidget(self.web)
        self.bridge=Bridge(self)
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

    def update_message(self, state, message):
        self.bridge.updateStatus.emit(json.dumps({"state":state,"message":message}))

    def run_git(self, args, callback):
        if self.update_process is not None:
            self.update_message("busy","Update operation already running")
            return
        proc=QProcess(self)
        proc.setWorkingDirectory(str(self.repo))
        self.update_process=proc
        self.update_message("busy","Checking repository…")
        def finished(code, status):
            stdout=bytes(proc.readAllStandardOutput()).decode("utf-8","replace").strip()
            stderr=bytes(proc.readAllStandardError()).decode("utf-8","replace").strip()
            self.update_process=None
            proc.deleteLater()
            callback(code==0, stdout, stderr)
        proc.finished.connect(finished)
        proc.start("git", args)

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
        # Tracked edits must be preserved; untracked local artwork is not a blocker.
        self.run_git(["diff","--quiet","HEAD"],self._checked_clean)

    def _checked_clean(self, ok, out, err):
        if not ok:
            self.update_message("error","Local tracked changes detected • update blocked to protect your work")
            return
        self.run_git(["diff","--cached","--quiet"],self._checked_staged)

    def _checked_staged(self, ok, out, err):
        if not ok:
            self.update_message("error","Staged changes detected • update blocked")
            return
        self.update_message("busy","Installing update…")
        self.run_git(["pull","--rebase","origin","main"],self._rebased)

    def _rebased(self, ok, out, err):
        if ok:
            self._pulled(True, out, err)
            return
        # A conflict must never strand the user in a half-completed rebase.
        self._rebase_failure = (err or out)[-240:]
        self.run_git(["rebase","--abort"],self._aborted_rebase)

    def _aborted_rebase(self, ok, out, err):
        if ok:
            self.update_message("error",
                "Update conflict; rebase safely aborted. Local work preserved. "
                + self._rebase_failure[-120:])
        else:
            self.update_message("error",
                "Update needs attention; local work preserved. "
                + self._rebase_failure[-120:])

    def _pulled(self, ok, out, err):
        if not ok:
            self.update_message("error","Update failed safely: "+(err or out)[-200:])
            return
        self.update_ready=True
        self.update_message("ready","Update installed • select RESTART TO UPDATE")

    def restart_app(self):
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

    def closeEvent(self,event):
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
                             "temp":r.temp,"online":r.is_live(now)} for r in readings],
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
    window=WebCommandDeck()
    window.show()
    sys.exit(app.exec())
