"""Single-screen futuristic chromatic-glass farm command deck."""
import math
import os
import sys
import time
from PySide6.QtCore import Qt, QObject, QRunnable, QThreadPool, QTimer, Signal, QPointF
from PySide6.QtGui import QColor, QPainter, QPen, QLinearGradient, QRadialGradient, QFont
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QMainWindow, QPushButton, QScrollArea, QVBoxLayout, QWidget, QSizePolicy)
from . import VERSION
from .farm import collect, read_config
from .updater import GitUpdate

GREEN="#62ff92"
CYAN="#2ad9ff"
ORANGE="#ff9d38"


class Signals(QObject):
    done=Signal(object, object)
    failed=Signal(str)


class CollectJob(QRunnable):
    def __init__(self, workers):
        super().__init__()
        self.workers=workers
        self.signals=Signals()

    def run(self):
        try:
            self.signals.done.emit(*collect(self.workers))
        except Exception as exc:
            self.signals.failed.emit(str(exc))


class Space(QWidget):
    def paintEvent(self, event):
        p=QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r=self.rect()
        g=QLinearGradient(0,0,max(1,r.width()),max(1,r.height()))
        g.setColorAt(0,QColor("#061d36"))
        g.setColorAt(.5,QColor("#080c20"))
        g.setColorAt(1,QColor("#150a1e"))
        p.fillRect(r,g)
        x,y=r.width()*.53,r.height()*.45
        glow=QRadialGradient(QPointF(x,y),max(1,r.width()*.55))
        glow.setColorAt(0,QColor(30,90,205,65))
        glow.setColorAt(1,QColor(0,0,0,0))
        p.fillRect(r,glow)
        for i in range(90):
            px=(i*977+53)%max(1,r.width())
            py=(i*437+133)%max(1,r.height())
            p.setPen(QPen(QColor(120,198,255,45+(i%5)*17),1))
            p.drawPoint(px,py)
        for j in range(5):
            p.setPen(QPen(QColor(23,173,255,30-j*4),1))
            p.drawEllipse(QPointF(x,y),max(1,r.width()*(.25+j*.07)),max(1,r.height()*(.20+j*.07)))


class Glass(QFrame):
    def __init__(self, accent=CYAN):
        super().__init__()
        self.setObjectName("glass")
        self.setStyleSheet(f"QFrame#glass {{background:rgba(4,13,28,224);border:1px solid {accent};border-radius:15px;}}")
        self.body=QVBoxLayout(self)
        self.body.setContentsMargins(18,13,18,13)
        self.body.setSpacing(8)


class Machine(Glass):
    def __init__(self, name, accent=GREEN):
        super().__init__(accent)
        self.name=name
        header=QHBoxLayout()
        self.title=QLabel(name)
        self.title.setObjectName("machineName")
        self.state=QLabel("● CHECKING")
        self.state.setStyleSheet("color:#fbbf60")
        header.addWidget(self.title)
        header.addStretch()
        header.addWidget(self.state)
        self.body.addLayout(header)
        self.rate=QLabel("— H/s")
        self.rate.setObjectName("workerRate")
        self.body.addWidget(self.rate)
        self.detail=QLabel("Waiting for verified XMRig telemetry…")
        self.detail.setObjectName("muted")
        self.body.addWidget(self.detail)
        self.extra=QLabel("")
        self.extra.setObjectName("muted")
        self.extra.setWordWrap(True)
        self.extra.hide()
        self.body.addWidget(self.extra)
        more=QPushButton("DETAILS ▾")
        more.setObjectName("smallButton")
        more.clicked.connect(lambda: (self.extra.setVisible(not self.extra.isVisible()),more.setText("DETAILS ▴" if self.extra.isVisible() else "DETAILS ▾")))
        self.body.addWidget(more)

    def show_reading(self, reading):
        online=reading.is_live()
        self.state.setText("● HASHING" if online else "● NOT VERIFIED")
        self.state.setStyleSheet("color:#62ff92" if online else "color:#ffb35b")
        self.rate.setText(f"{reading.rate:,.1f} H/s" if online else "— H/s")
        temp=f"{reading.temp:.1f}°C" if reading.temp is not None else "Temp unavailable"
        uptime=f"{reading.uptime//3600}h {(reading.uptime//60)%60}m" if reading.uptime is not None else "Uptime unavailable"
        self.detail.setText(f"{temp}   •   {uptime}")
        timestamp=time.strftime("%H:%M:%S",time.localtime(reading.when)) if reading.when else "None"
        self.extra.setText(f"Host: {reading.host}\nLast verified: {timestamp}\n{reading.error or 'XMRig reporting an active hashrate'}")


class CommandDeck(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MEGATRON XMR 2.0 • COMMAND DECK")
        self.resize(1450,850)
        self.config=read_config()
        self.pool=QThreadPool.globalInstance()
        self.pending=False
        self.updating=False
        self._active_job=None
        self.update_worker=None
        self.update_state="checking"
        self.last_readings=[]
        self.last_node={}
        self.history=[]
        back=Space()
        self.setCentralWidget(back)
        base=QVBoxLayout(back)
        base.setContentsMargins(22,16,22,16)
        base.setSpacing(13)

        top=QHBoxLayout()
        emblem=QLabel("◉")
        emblem.setStyleSheet("font-size:43px;color:#ff9d38;")
        top.addWidget(emblem)
        title=QVBoxLayout()
        heading=QLabel("MEGATRON  XMR  2.0")
        heading.setObjectName("heading")
        title.addWidget(heading)
        subtitle=QLabel("MONERO MINING  •  STARSHIP FARM COMMAND CENTER")
        subtitle.setObjectName("subheading")
        title.addWidget(subtitle)
        top.addLayout(title)
        top.addStretch()
        self.update_label=QLabel("CHECKING GIT…")
        self.update_label.setObjectName("muted")
        top.addWidget(self.update_label)
        self.update_button=QPushButton("UPDATE")
        self.update_button.clicked.connect(lambda: self.check_updates(True))
        self.update_button.setEnabled(False)
        top.addWidget(self.update_button)
        self.restart_button=QPushButton("RESTART TO UPDATE")
        self.restart_button.setEnabled(False)
        self.restart_button.clicked.connect(self.restart_update)
        top.addWidget(self.restart_button)
        base.addLayout(top)

        upper=QHBoxLayout()
        farm=Glass(CYAN)
        farm.body.addWidget(self.small_label("FARM STATUS"))
        self.status=QLabel("CONNECTING…")
        self.status.setObjectName("heroMini")
        farm.body.addWidget(self.status)
        self.node=QLabel("MONERO NODE • CHECKING")
        self.node.setObjectName("muted")
        farm.body.addWidget(self.node)
        upper.addWidget(farm,2)
        total=Glass(GREEN)
        total.body.addWidget(self.small_label("COMBINED LIVE HASHRATE"))
        self.combined=QLabel("— H/s")
        self.combined.setObjectName("heroRate")
        self.combined.setAlignment(Qt.AlignmentFlag.AlignCenter)
        total.body.addWidget(self.combined)
        self.online=QLabel("AWAITING VERIFIED MEASUREMENTS")
        self.online.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.online.setObjectName("muted")
        total.body.addWidget(self.online)
        upper.addWidget(total,4)
        network=Glass(ORANGE)
        network.body.addWidget(self.small_label("MONERO NETWORK"))
        self.height=QLabel("Block height: —")
        self.difficulty=QLabel("Difficulty: —")
        network.body.addWidget(self.height)
        network.body.addWidget(self.difficulty)
        self.odds=QLabel("Daily chance: —")
        self.odds.setObjectName("muted")
        network.body.addWidget(self.odds)
        upper.addWidget(network,2)
        base.addLayout(upper)

        machines=QHBoxLayout()
        self.cards=[]
        for i,name in enumerate(["MEGATRON"]+[w["name"] for w in self.config["workers"]]):
            m=Machine(name)
            self.cards.append(m)
            machines.addWidget(m,1)
        base.addLayout(machines)

        lower=QHBoxLayout()
        chart=Glass(CYAN)
        chart.body.addWidget(self.small_label("LIVE FARM ACTIVITY"))
        self.activity=QLabel("Awaiting fresh readings…")
        self.activity.setObjectName("activity")
        self.activity.setWordWrap(True)
        chart.body.addWidget(self.activity)
        lower.addWidget(chart,3)
        control=Glass(ORANGE)
        control.body.addWidget(self.small_label("MINING COMMAND"))
        self.recover=QPushButton("▶ START / RECOVER FARM")
        self.recover.setObjectName("recover")
        self.recover.setEnabled(False)
        self.recover.setToolTip("Read-only alpha: old app still manages running miners")
        control.body.addWidget(self.recover)
        self.stop=QPushButton("■ STOP ALL MINERS")
        self.stop.setObjectName("stop")
        self.stop.setEnabled(False)
        self.stop.setToolTip("Read-only alpha: farm stop not verified yet")
        control.body.addWidget(self.stop)
        note=QLabel("READ-ONLY PREVIEW • FARM CONTROLS LOCKED\nExisting 0.9.x miners are unaffected.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        control.body.addWidget(note)
        lower.addWidget(control,2)
        base.addLayout(lower)
        self.foot=QLabel(f"MEGATRON XMR {VERSION}  •  LOCAL MODE  •  DATA FROM XMRIG API & MONEROD  •  ORIGINAL APP UNTOUCHED")
        self.foot.setObjectName("muted")
        base.addWidget(self.foot)
        base.addStretch()

        self.setStyleSheet("""
            QWidget {color:#e8f5ff;font-family:'DejaVu Sans';font-size:13px;}
            QLabel#heading {font-size:32px;font-weight:900;color:#ffae58;}
            QLabel#subheading {font-size:12px;color:#35d9ff;letter-spacing:2px;}
            QLabel#machineName {font-size:18px;font-weight:800;color:#eaf8ff;}
            QLabel#workerRate {font-size:28px;font-weight:800;color:#62ff92;}
            QLabel#heroRate {font-size:55px;font-weight:900;color:#62ff92;}
            QLabel#heroMini {font-size:24px;font-weight:800;color:#62ff92;}
            QLabel#muted {color:#9db8c8;}
            QLabel#activity {font-size:16px;color:#7effb5;}
            QPushButton {background:rgba(14,33,58,240);color:#43deff;border:1px solid #219ad1;border-radius:9px;padding:11px;font-weight:bold;}
            QPushButton:hover:enabled {background:#145475;color:white;}
            QPushButton:disabled {color:#76818b;background:rgba(19,27,40,150);border:1px solid #414e60;}
            QPushButton#smallButton {padding:5px;color:#87d9ee;border-color:#265775;}
            QPushButton#recover:enabled {background:#075425;color:#98ffad;border:2px solid #37fc75;}
            QPushButton#stop:enabled {background:#761b2a;color:white;border:2px solid #ff4a6b;}
        """)
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000*self.config["poll_seconds"])
        QTimer.singleShot(0,self.refresh)
        self.update_timer=QTimer(self)
        self.update_timer.timeout.connect(self.check_updates)
        self.update_timer.start(15000)
        QTimer.singleShot(1500,self.check_updates)

    @staticmethod
    def small_label(text):
        label=QLabel(text)
        label.setStyleSheet("font-size:12px;color:#8ed3f2;letter-spacing:1px;font-weight:bold;")
        return label

    def refresh(self):
        if self.pending or self.updating:
            return
        self.pending=True
        task=CollectJob(self.config["workers"])
        self._active_job=task
        task.signals.done.connect(self.received)
        task.signals.failed.connect(self.failed)
        self.pool.start(task)

    def failed(self,error):
        self.pending=False
        self._active_job=None
        self.status.setText("TELEMETRY ERROR")
        self.activity.setText(error)
        self.render([],{})

    def received(self,readings,node):
        self.pending=False
        self._active_job=None
        self.render(readings,node)

    def render(self,readings,node):
        self.last_readings=readings
        self.last_node=node
        now=time.time()
        active=[r for r in readings if r.is_live(now)]
        total=sum(r.rate for r in active)
        count=len(active)
        expected=1+len(self.config["workers"])
        self.combined.setText(f"{total:,.1f} H/s" if active else "— H/s")
        self.online.setText(f"{count}/{expected} VERIFIED HASHING" if count == expected else f"{count}/{expected} VERIFIED • PARTIAL/UNAVAILABLE")
        self.status.setText(f"{count}/{expected} LIVE MINERS")
        self.status.setStyleSheet("color:#62ff92" if count==expected else "color:#ffae58")
        self.node.setText("NODE • SYNCED" if node.get("synchronized") else "NODE • NOT VERIFIED")
        self.height.setText("Block height: {:,}".format(node.get("height",0)) if node.get("height") else "Block height: unavailable")
        difficulty=node.get("difficulty")
        self.difficulty.setText(f"Difficulty: {difficulty:,.0f}" if isinstance(difficulty,(float,int)) else "Difficulty: unavailable")
        daily=-math.expm1(-total*86400/difficulty)*100 if total>0 and isinstance(difficulty,(int,float)) and difficulty>0 else None
        self.odds.setText(f"Daily chance: {daily:.5f}%" if daily is not None else "Daily chance: unavailable")
        for index,card in enumerate(self.cards):
            if index<len(readings):
                card.show_reading(readings[index])
        self.activity.setText("\n".join(f"{'●' if r.is_live(now) else '○'}  {r.name:14}   {r.rate:,.1f} H/s  •  {time.strftime('%H:%M:%S',time.localtime(r.when))}" if r.is_live(now) else f"○  {r.name:14}   NOT VERIFIED  •  {r.error}" for r in readings) or "Waiting for miner telemetry…")
        self.foot.setText(f"MEGATRON XMR {VERSION}  •  UPDATED {time.strftime('%H:%M:%S')}  •  READ-ONLY FARM MONITOR")

    def check_updates(self, apply=False):
        if self.update_state=="ready" or self.update_worker is not None:
            return
        self.update_button.setEnabled(False)
        self.update_worker=GitUpdate(apply,self)
        self.update_worker.result.connect(self.update_result)
        self.update_worker.finished.connect(self.update_finished)
        self.update_worker.start()

    def update_result(self,state,message):
        self.update_state=state
        self.update_label.setText(message)
        color={"current":GREEN,"available":"#c797ff","ready":"#c797ff","error":"#ffb45c"}.get(state,ORANGE)
        self.update_label.setStyleSheet("color:"+color)
        self.update_button.setEnabled(state in ("available","error"))
        self.restart_button.setEnabled(state=="ready")

    def update_finished(self):
        if self.update_worker is not None:
            self.update_worker.deleteLater()
            self.update_worker=None

    def restart_update(self):
        if self.update_state!="ready" or self.update_worker is not None:
            self.update_label.setText("RESTART WAITING • ACTIVE TELEMETRY")
            return
        # Reuse the exact Python interpreter and app entry-point, so the new Git code is loaded.
        root=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        python=sys.executable
        app=os.path.join(root,"app.py")
        try:
            os.execv(python,[python,app])
        except OSError as exc:
            self.update_label.setText("RESTART FAILED: "+str(exc))
