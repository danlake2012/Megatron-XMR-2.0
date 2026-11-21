"""WebEngine command deck: local HTML/CSS front end, read-only Python telemetry."""
import json
import math
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QObject, Property, QThreadPool, QTimer, QRunnable, Signal, Slot, Qt, QUrl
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
        payload={"total":total,"online":len(active),"expected":len(readings),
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
