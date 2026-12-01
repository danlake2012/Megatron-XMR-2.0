"""Single-screen futuristic chromatic-glass farm command deck."""
import math
import os
import sys
import time
from PySide6.QtCore import Qt, QObject, QRunnable, QThreadPool, QTimer, Signal, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QLinearGradient, QRadialGradient, QFont, QPainterPath, QFontMetrics, QKeySequence, QShortcut, QPixmap, QPolygonF
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QMainWindow, QPushButton, QScrollArea, QVBoxLayout, QWidget, QSizePolicy)
from . import VERSION
from .farm import collect, read_config
from .updater import GitUpdate
from .block_alarm import check_rewards, new_block_rewards
from .settings import SettingsDialog
from .nano_observer_tab import ObserverDeck
from PySide6.QtWidgets import QMessageBox
import subprocess
import wave
import array
from pathlib import Path
from shutil import which

GREEN="#62ff92"
CYAN="#2ad9ff"
ORANGE="#ff9d38"


class Signals(QObject):
    done=Signal(object, object, object)
    failed=Signal(str)


class CollectJob(QRunnable):
    def __init__(self, workers, wallet):
        super().__init__()
        self.workers=workers
        self.wallet=wallet
        self.signals=Signals()

    def run(self):
        try:
            readings,node=collect(self.workers)
            wallet=check_rewards(self.wallet)
            self.signals.done.emit(readings,node,wallet)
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



class HoloCore(QWidget):
    """Animated centerpiece, drawn with Qt rather than a static image."""
    def __init__(self):
        super().__init__()
        self.setMinimumSize(360, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.rate=0.0
        self.active=0
        self.expected=3
        self.phase=0
        self.samples=[]
        self.coin_art=QPixmap(str(Path(__file__).resolve().parent.parent/"assets"/"coin-front.png"))
        self.tick=QTimer(self)
        self.tick.timeout.connect(self.animate)
        self.tick.start(55)

    def animate(self):
        self.phase=(self.phase+0.011)%(math.pi*2)
        self.update()

    def ingest(self, rate, active, expected):
        self.rate=rate
        self.active=active
        self.expected=expected
        self.samples.append(rate)
        self.samples=self.samples[-100:]
        self.update()

    @staticmethod
    def coin_clip_path(radius):
        path=QPainterPath()
        path.addEllipse(QPointF(0,0),radius,radius)
        return path

    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w,h=self.width(),self.height()
        cx,cy=w*.5,h*.49
        r=min(w*.31,h*.39)
        p.setPen(Qt.PenStyle.NoPen)
        bloom=QRadialGradient(QPointF(cx,cy),r*1.9)
        bloom.setColorAt(0,QColor(13,156,213,80))
        bloom.setColorAt(.55,QColor(16,81,165,32))
        bloom.setColorAt(1,QColor(0,0,0,0))
        p.setBrush(bloom)
        p.drawEllipse(QPointF(cx,cy),r*1.9,r*1.9)
        for j in range(4):
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(29,205,246,150-j*29),2 if j==0 else 1))
            p.drawEllipse(QPointF(cx,cy),r*(.70+j*.14),r*(.70+j*.14)*.72)
        p.save()
        p.translate(cx,cy)
        p.rotate(self.phase*180/math.pi*9)
        for j in range(72):
            a=2*math.pi*j/72
            outer=r*1.10
            inner=r*(1.01 if j%6 else .94)
            p.setPen(QPen(QColor(55,225,250,170 if j%6==0 else 58),2 if j%6==0 else 1))
            p.drawLine(QPointF(math.cos(a)*inner,math.sin(a)*inner*.72),QPointF(math.cos(a)*outer,math.sin(a)*outer*.72))
        p.restore()
        p.save()
        p.translate(cx,cy)
        p.rotate(-self.phase*180/math.pi*14)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for j in range(3):
            p.setPen(QPen(QColor(99,255,172,160-j*40),3))
            p.drawArc(int(-r*.88),int(-r*.88),int(r*1.76),int(r*1.76),int((25+j*115)*16),int(53*16))
        p.restore()
        # Coin spins about its vertical axis. Artwork can be dropped into assets/coin-front.png;
        # without it, render a native vector Monero emblem on the rotating coin.
        coin_radius=r*.60
        turn=self.phase*1.8
        face_width=max(.055,abs(math.cos(turn)))
        front=math.cos(turn)>=0
        coin_glow=QColor("#5affae") if self.active==self.expected else QColor("#ffb45a")
        p.save()
        p.translate(cx,cy)
        p.setPen(Qt.PenStyle.NoPen)
        shadow=QRadialGradient(QPointF(0,0),coin_radius*1.65)
        shadow.setColorAt(0,QColor(20,204,236,75))
        shadow.setColorAt(1,QColor(0,0,0,0))
        p.setBrush(shadow)
        p.drawEllipse(QPointF(0,0),coin_radius*1.55,coin_radius*1.55)
        p.scale(face_width,1)
        # The side profile is drawn before the face for a metallic depth effect.
        p.setBrush(QColor("#714a21"))
        p.setPen(QPen(QColor("#f6be69"),3))
        p.drawEllipse(QPointF(coin_radius*.09,0),coin_radius,coin_radius)
        metal=QLinearGradient(-coin_radius,-coin_radius,coin_radius,coin_radius)
        metal.setColorAt(0,QColor("#fff4c4"))
        metal.setColorAt(.24,QColor("#d99a44"))
        metal.setColorAt(.54,QColor("#744321"))
        metal.setColorAt(.8,QColor("#efc17b"))
        metal.setColorAt(1,QColor("#8a5129"))
        p.setBrush(metal)
        p.setPen(QPen(coin_glow,3))
        p.drawEllipse(QPointF(0,0),coin_radius,coin_radius)
        p.setBrush(QColor("#091a30"))
        p.setPen(QPen(QColor("#f6d19a"),3))
        p.drawEllipse(QPointF(0,0),coin_radius*.86,coin_radius*.86)
        if front and not self.coin_art.isNull():
            p.setClipPath(self.coin_clip_path(coin_radius*.84))
            p.drawPixmap(QRectF(-coin_radius*.84,-coin_radius*.84,coin_radius*1.68,coin_radius*1.68),self.coin_art,self.coin_art.rect().toRectF())
            p.setClipping(False)
        else:
            # Monero's M mark: orange upper field, white chevron, dark lower field.
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#f26822") if front else QColor("#bd8c49"))
            p.drawPie(QRectF(-coin_radius*.78,-coin_radius*.78,coin_radius*1.56,coin_radius*1.56),0,180*16)
            p.setBrush(QColor("#ffffff") if front else QColor("#e2c99b"))
            shape=QPolygonF([QPointF(-coin_radius*.67,coin_radius*.30),
                QPointF(-coin_radius*.67,-coin_radius*.22),
                QPointF(-coin_radius*.32,-coin_radius*.22),
                QPointF(0,coin_radius*.11),
                QPointF(coin_radius*.32,-coin_radius*.22),
                QPointF(coin_radius*.67,-coin_radius*.22),
                QPointF(coin_radius*.67,coin_radius*.30),
                QPointF(coin_radius*.30,coin_radius*.30),
                QPointF(0,coin_radius*.59),
                QPointF(-coin_radius*.30,coin_radius*.30)])
            p.drawPolygon(shape)
        p.restore()
        # Keep the hashrate below the coin, never obscured by rotating artwork.
        def center_text(text, ypos, target_width, point_size, color, weight=QFont.Weight.Bold):
            font=QFont("DejaVu Sans",point_size,weight)
            while font.pointSize()>9 and QFontMetrics(font).horizontalAdvance(text)>target_width:
                font.setPointSize(font.pointSize()-1)
            p.setFont(font)
            p.setPen(QColor(color))
            rect=QRectF(cx-target_width/2,ypos,target_width,point_size*1.8)
            p.drawText(rect,Qt.AlignmentFlag.AlignHCenter|Qt.AlignmentFlag.AlignVCenter,text)
        center_text("TOTAL FARM HASHRATE",h*.82,w*.75,10,"#8cecff")
        center_text(f"{self.rate/1000:,.2f} KH/s",h*.85,w*.78,25,"#78ffb0",QFont.Weight.Black)
        center_text(f"{self.active}/{self.expected} VERIFIED MINERS",h*.93,w*.8,10,"#d1faff")
        if len(self.samples)>1:
            p.setPen(QPen(QColor(71,229,253,155),2))
            bottom=h-19
            span=max(1,max(self.samples)-min(self.samples))
            lo=min(self.samples)
            points=[QPointF(15+i*(w-30)/max(1,len(self.samples)-1),bottom-26*(v-lo)/span) for i,v in enumerate(self.samples)]
            for a,b in zip(points,points[1:]):
                p.drawLine(a,b)
        p.end()

class Glass(QFrame):
    def __init__(self, accent=CYAN):
        super().__init__()
        self.setObjectName("glass")
        self.setStyleSheet(f"QFrame#glass {{background:rgba(3,13,31,195);border:1px solid {accent};border-radius:18px;}}")
        self.body=QVBoxLayout(self)
        self.body.setContentsMargins(17,12,17,12)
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
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self._drag_origin=None
        self.resize(1510,890)
        self.config=read_config()
        self.pool=QThreadPool.globalInstance()
        self.pending=False
        self.updating=False
        self._active_job=None
        self.update_worker=None
        self.update_state="checking"
        self.last_readings=[]
        self.last_node={}
        self.alarm_process=None
        self.alarm_active=False
        self.history=[]
        back=Space()
        self.setCentralWidget(back)
        base=QVBoxLayout(back)
        base.setContentsMargins(26,20,26,20)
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
        settings_button=QPushButton("⚙ SETTINGS")
        settings_button.setToolTip("Wallet and electricity configuration")
        settings_button.clicked.connect(self.open_settings)
        top.addWidget(settings_button)
        self.update_button=QPushButton("UPDATE")
        self.update_button.clicked.connect(lambda: self.check_updates(True))
        self.update_button.setEnabled(False)
        top.addWidget(self.update_button)
        self.restart_button=QPushButton("RESTART TO UPDATE")
        self.restart_button.setEnabled(False)
        self.restart_button.clicked.connect(self.restart_update)
        top.addWidget(self.restart_button)
        self.minimize_button=QPushButton("—")
        self.minimize_button.setObjectName("windowControl")
        self.minimize_button.setToolTip("Minimize window")
        self.minimize_button.clicked.connect(self.showMinimized)
        top.addWidget(self.minimize_button)
        self.fullscreen_button=QPushButton("⛶")
        self.fullscreen_button.setObjectName("windowControl")
        self.fullscreen_button.setToolTip("Full screen / Restore (F11)")
        self.fullscreen_button.clicked.connect(self.toggle_fullscreen)
        top.addWidget(self.fullscreen_button)
        self.close_button=QPushButton("×")
        self.close_button.setObjectName("windowControl")
        self.close_button.setToolTip("Close dashboard; miners continue running")
        self.close_button.clicked.connect(self.close)
        top.addWidget(self.close_button)
        self.fullscreen_shortcut=QShortcut(QKeySequence("F11"),self)
        self.fullscreen_shortcut.activated.connect(self.toggle_fullscreen)
        self.escape_shortcut=QShortcut(QKeySequence("Escape"),self)
        self.escape_shortcut.activated.connect(self.leave_fullscreen)
        base.addLayout(top)
        command_page=QWidget()
        base.addWidget(ObserverDeck(command_page, (self.config.get("wallet_rpc") or {}).get("address", "")), 1)
        base=QVBoxLayout(command_page)
        base.setContentsMargins(0, 0, 0, 0)
        base.setSpacing(13)


        # Bridge instrumentation: compact side telemetry and a dominant animated core.
        bridge=QHBoxLayout()
        bridge.setSpacing(13)
        left=QVBoxLayout()
        left.setSpacing(12)
        farm=Glass(CYAN)
        farm.body.addWidget(self.small_label("FARM LINK  /  OPERATIONS"))
        self.status=QLabel("CONNECTING…")
        self.status.setObjectName("heroMini")
        farm.body.addWidget(self.status)
        self.node=QLabel("MONERO NODE • CHECKING")
        self.node.setObjectName("muted")
        farm.body.addWidget(self.node)
        left.addWidget(farm)
        network=Glass(ORANGE)
        network.body.addWidget(self.small_label("BLOCKCHAIN TELEMETRY"))
        self.height=QLabel("Block height: —")
        self.difficulty=QLabel("Difficulty: —")
        network.body.addWidget(self.height)
        network.body.addWidget(self.difficulty)
        self.odds=QLabel("Daily chance: —")
        self.odds.setObjectName("muted")
        network.body.addWidget(self.odds)
        self.odds_week=QLabel("7-day chance: —")
        self.odds_week.setObjectName("muted")
        network.body.addWidget(self.odds_week)
        left.addWidget(network)
        electric=Glass(CYAN)
        electric.body.addWidget(self.small_label("ELECTRICITY  /  FARM COST"))
        self.electric_label=QLabel("Power draw not configured")
        self.electric_label.setObjectName("muted")
        electric.body.addWidget(self.electric_label)
        left.addWidget(electric)
        alarm=Glass(ORANGE)
        alarm.body.addWidget(self.small_label("◈ BLOCK REWARD ALARM"))
        self.alarm_label=QLabel("CHECKING WALLET RPC…")
        self.alarm_label.setObjectName("muted")
        self.alarm_label.setWordWrap(True)
        alarm.body.addWidget(self.alarm_label)
        row=QHBoxLayout()
        self.test_alarm_button=QPushButton("TEST ALARM")
        self.test_alarm_button.setObjectName("smallButton")
        self.test_alarm_button.clicked.connect(lambda: self.play_alarm("TEST ALARM • NO BLOCK FOUND"))
        row.addWidget(self.test_alarm_button)
        self.silence_button=QPushButton("SILENCE")
        self.silence_button.setObjectName("smallButton")
        self.silence_button.clicked.connect(self.silence_alarm)
        row.addWidget(self.silence_button)
        alarm.body.addLayout(row)
        left.addWidget(alarm)
        # Use the otherwise empty port-side bay for compact live system instrumentation.
        signal=Glass(CYAN)
        signal.body.addWidget(self.small_label("ARRAY SIGNAL / STATUS"))
        self.array_signal=QLabel("AWAITING FIRST TELEMETRY")
        self.array_signal.setObjectName("muted")
        self.array_signal.setWordWrap(True)
        signal.body.addWidget(self.array_signal)
        self.array_time=QLabel("LAST SCAN  —")
        self.array_time.setObjectName("muted")
        signal.body.addWidget(self.array_time)
        left.addWidget(signal)
        left.addStretch()
        bridge.addLayout(left,2)

        centerpiece=Glass(CYAN)
        centerpiece.body.addWidget(self.small_label("◈  QUANTUM FARM ARRAY   /   LIVE TELEMETRY"))
        self.core=HoloCore()
        centerpiece.body.addWidget(self.core,1)
        self.combined=QLabel("— H/s")
        self.combined.hide()
        self.online=QLabel("AWAITING VERIFIED MEASUREMENTS")
        self.online.setObjectName("muted")
        self.online.setAlignment(Qt.AlignmentFlag.AlignCenter)
        centerpiece.body.addWidget(self.online)
        bridge.addWidget(centerpiece,5)

        right=QVBoxLayout()
        right.setSpacing(9)
        self.cards=[]
        for name in ["MEGATRON"]+[w["name"] for w in self.config["workers"]]:
            m=Machine(name)
            self.cards.append(m)
            right.addWidget(m)
        right.addStretch()
        bridge.addLayout(right,3)
        base.addLayout(bridge,1)

        bottom=QHBoxLayout()
        bottom.setSpacing(13)
        activity=Glass(CYAN)
        activity.body.addWidget(self.small_label("◈  LIVE FARM ACTIVITY  /  OBSERVED SIGNAL"))
        self.activity=QLabel("Awaiting fresh readings…")
        self.activity.setObjectName("activity")
        self.activity.setWordWrap(True)
        self.activity.setMinimumHeight(84)
        activity.body.addWidget(self.activity)
        bottom.addWidget(activity,5)
        control=Glass(ORANGE)
        control.body.addWidget(self.small_label("COMMAND INTERFACE"))
        self.recover=QPushButton("▶ START / RECOVER FARM")
        self.recover.setObjectName("recover")
        self.recover.setEnabled(False)
        self.recover.setToolTip("Read-only alpha: original app manages miners")
        control.body.addWidget(self.recover)
        self.stop=QPushButton("■ STOP ALL MINERS")
        self.stop.setObjectName("stop")
        self.stop.setEnabled(False)
        self.stop.setToolTip("Read-only alpha: controls pending verification")
        control.body.addWidget(self.stop)
        note=QLabel("READ-ONLY PREVIEW  •  CONTROLS LOCKED")
        note.setObjectName("muted")
        control.body.addWidget(note)
        bottom.addWidget(control,2)
        base.addLayout(bottom)
        self.foot=QLabel(f"MEGATRON XMR {VERSION}  •  LOCAL MODE  •  DATA FROM XMRIG API & MONEROD  •  ORIGINAL APP UNTOUCHED")
        self.foot.setObjectName("muted")
        base.addWidget(self.foot)
        base.addStretch()

        self.setStyleSheet("""
            QWidget {color:#e8f5ff;font-family:'DejaVu Sans';font-size:13px;}
            QLabel#heading {font-size:29px;font-weight:900;color:#ffae58;}
            QLabel#subheading {font-size:12px;color:#35d9ff;letter-spacing:2px;}
            QLabel#machineName {font-size:18px;font-weight:800;color:#eaf8ff;}
            QLabel#workerRate {font-size:23px;font-weight:800;color:#62ff92;}
            QLabel#heroRate {font-size:55px;font-weight:900;color:#62ff92;}
            QLabel#heroMini {font-size:24px;font-weight:800;color:#62ff92;}
            QLabel#muted {color:#9db8c8;}
            QLabel#activity {font-size:14px;color:#7effb5;}
            QPushButton {background:rgba(14,33,58,240);color:#43deff;border:1px solid #219ad1;border-radius:9px;padding:11px;font-weight:bold;}
            QPushButton:hover:enabled {background:#145475;color:white;}
            QPushButton:disabled {color:#76818b;background:rgba(19,27,40,150);border:1px solid #414e60;}
            QPushButton#windowControl {min-width:22px;max-width:26px;padding:5px;border-color:#1c6687;color:#b4d8e9;}
            QPushButton#windowControl {min-width:28px;max-width:30px;padding:7px;border:1px solid #23658c;color:#c8eefa;}\n            QPushButton#smallButton {padding:5px;color:#87d9ee;border-color:#265775;}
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

    def silence_alarm(self):
        self.alarm_active=False
        if self.alarm_process is not None and self.alarm_process.poll() is None:
            self.alarm_process.terminate()
        self.alarm_process=None
        if hasattr(self,"alarm_timer"):
            self.alarm_timer.stop()
        self.alarm_label.setText("ALARM SILENCED")

    @staticmethod
    def siren_file():
        folder=Path.home()/".local/share/megatron-xmr2"
        folder.mkdir(parents=True,exist_ok=True)
        target=folder/"block-siren.wav"
        if target.exists() and target.stat().st_size>50000:
            return target
        sample_rate=16000
        duration=4
        samples=array.array("h")
        phase=0.0
        for index in range(sample_rate*duration):
            t=index/sample_rate
            frequency=460+390*(0.5-0.5*math.cos(2*math.pi*t/1.6))
            phase+=2*math.pi*frequency/sample_rate
            ramp=min(1.0,t/0.08,(duration-t)/0.12)
            value=math.sin(phase)+0.24*math.sin(2*phase)
            samples.append(int(17000*max(0,ramp)*value))
        with wave.open(str(target),"wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(sample_rate)
            audio.writeframes(samples.tobytes())
        return target

    def alarm_audio_cycle(self):
        if not self.alarm_active:
            return
        if self.alarm_process is not None and self.alarm_process.poll() is None:
            return
        try:
            sound=self.siren_file()
            if which("paplay"):
                command=["paplay",str(sound)]
            elif which("aplay"):
                command=["aplay","-q",str(sound)]
            elif which("ffplay"):
                command=["ffplay","-nodisp","-autoexit","-loglevel","error",str(sound)]
            else:
                self.alarm_label.setText(self.alarm_message+" | AUDIO UNAVAILABLE: install pulseaudio-utils or alsa-utils")
                self.alarm_timer.stop()
                return
            self.alarm_process=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            QTimer.singleShot(650,self.verify_alarm_audio)
        except (OSError,ValueError) as exc:
            self.alarm_label.setText(self.alarm_message+" | AUDIO ERROR: "+str(exc)[:100])
            self.alarm_timer.stop()

    def verify_alarm_audio(self):
        if not self.alarm_active or self.alarm_process is None:
            return
        result=self.alarm_process.poll()
        if result is not None and result!=0:
            detail=(self.alarm_process.stderr.read().decode(errors="replace") if self.alarm_process.stderr else "").strip()
            self.alarm_label.setText(self.alarm_message+" | AUDIO FAILED: "+(detail[:100] or str(result)))
            self.alarm_timer.stop()

    def play_alarm(self,message):
        self.silence_alarm()
        self.alarm_active=True
        self.alarm_message=message
        self.alarm_label.setText(message+" • SIREN ACTIVE")
        self.alarm_label.setStyleSheet("color:#ffae58;font-weight:900;")
        if not hasattr(self,"alarm_timer"):
            self.alarm_timer=QTimer(self)
            self.alarm_timer.setInterval(4200)
            self.alarm_timer.timeout.connect(self.alarm_audio_cycle)
        self.alarm_audio_cycle()
        if self.alarm_active and not self.alarm_timer.isActive():
            self.alarm_timer.start()

    def open_settings(self):
        dialog=SettingsDialog(self.config,self)
        if dialog.exec():
            self.config=dialog.config
            self.timer.setInterval(1000*self.config["poll_seconds"])
            self.render(self.last_readings,self.last_node)
            self.refresh()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def leave_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()

    def mouseDoubleClickEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton and event.position().y()<75:
            self.toggle_fullscreen()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton and event.position().y()<90:
            self._drag_origin=event.globalPosition().toPoint()-self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if self._drag_origin is not None and event.buttons() & Qt.MouseButton.LeftButton and not self.isMaximized():
            self.move(event.globalPosition().toPoint()-self._drag_origin)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        self._drag_origin=None
        super().mouseReleaseEvent(event)

    @staticmethod
    def small_label(text):
        label=QLabel(text)
        label.setStyleSheet("font-size:12px;color:#8ed3f2;letter-spacing:1px;font-weight:bold;")
        return label

    def refresh(self):
        if self.pending or self.updating:
            return
        self.pending=True
        task=CollectJob(self.config["workers"],self.config.get("wallet_rpc",{}))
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

    def received(self,readings,node,wallet_result):
        self.pending=False
        self._active_job=None
        self.render(readings,node)
        rewards,state=wallet_result
        self.alarm_label.setText(state)
        if rewards is not None:
            try:
                found=new_block_rewards(rewards,self.config.get("wallet_rpc",{}).get("address",""))
                if found:
                    amount=sum(t.get("amount",0) for t in found)/1e12
                    self.play_alarm(f"BLOCK REWARD CONFIRMED • {amount:.12f} XMR")
            except (OSError,ValueError) as exc:
                self.alarm_label.setText("ALARM STATE ERROR: "+str(exc)[:80])
        if self.alarm_active and not self.alarm_label.text().startswith(self.alarm_message+" | AUDIO"):
            self.alarm_label.setText(self.alarm_message+" • SIREN ACTIVE")

    def render(self,readings,node):
        self.last_readings=readings
        self.last_node=node
        now=time.time()
        active=[r for r in readings if r.is_live(now)]
        total=sum(r.rate for r in active)
        count=len(active)
        expected=1+len(self.config["workers"])
        self.combined.setText(f"{total:,.1f} H/s" if active else "— H/s")
        self.core.ingest(total,count,expected)
        self.array_signal.setText(f"{count} LIVE LINKS  /  {expected} CONFIGURED\\nXMRIG API • SSH • MONEROD")
        self.array_time.setText("LAST SCAN  "+time.strftime("%H:%M:%S"))
        self.online.setText(f"{count}/{expected} VERIFIED HASHING" if count == expected else f"{count}/{expected} VERIFIED • PARTIAL/UNAVAILABLE")
        self.status.setText(f"{count}/{expected} LIVE MINERS")
        self.status.setStyleSheet("color:#62ff92" if count==expected else "color:#ffae58")
        self.node.setText("NODE • SYNCED" if node.get("synchronized") else "NODE • NOT VERIFIED")
        self.height.setText("Block height: {:,}".format(node.get("height",0)) if node.get("height") else "Block height: unavailable")
        difficulty=node.get("difficulty")
        self.difficulty.setText(f"Difficulty: {difficulty:,.0f}" if isinstance(difficulty,(float,int)) else "Difficulty: unavailable")
        daily=-math.expm1(-total*86400/difficulty)*100 if total>0 and isinstance(difficulty,(int,float)) and difficulty>0 else None
        self.odds.setText(f"24-hour chance: 1 in {math.ceil(1/(daily/100)):,}" if daily is not None and daily>0 else "24-hour chance: unavailable")
        weekly=-math.expm1(-total*604800/difficulty)*100 if total>0 and isinstance(difficulty,(int,float)) and difficulty>0 else None
        self.odds_week.setText(f"7-day chance: 1 in {math.ceil(1/(weekly/100)):,}" if weekly is not None and weekly>0 else "7-day chance: unavailable")
        power=self.config.get("electricity") or {}
        watts=float(power.get("farm_watts",0) or 0)
        rate=float(power.get("rate_usd_kwh",0.1174))
        self.electric_label.setText(f"{watts:,.0f} W  •  ${watts*24/1000*rate:.2f}/day  •  ${watts*24*30/1000*rate:.2f}/30d (estimated)" if watts>0 else "Set measured farm watts in ⚙ SETTINGS")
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
