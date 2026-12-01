"""Local instruments for the Nano payout window."""
from .nano_observer import usd_estimate

import math
import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget


class PayoutGauges(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(155)
        self.setAccessibleName("Nano payout eligibility and next share expiry estimate")
        self.quote = None
        self.received = None
        self.share_count = None
        self.payout = None
        self.remaining = self.duration = self.block_wait = 0
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(self.update)
        self.clock.start()

    def set_snapshot(self, data, counts=None):
        self.quote = data.get("usd_quote") if data else None
        self.received = time.monotonic()
        self.share_count = self.payout = None
        self.remaining = self.duration = self.block_wait = 0
        if data and counts is not None:
            side, main = data["chain"]["sidechain"], data["chain"]["mainchain"]
            window, tip, interval = side["window_size"], side["height"], side["block_time"]
            active = [row["side_height"] for row in data["positions"] if tip-window < row["side_height"] <= tip]
            self.share_count = counts[0] + counts[1]
            if side["window"]["weight"]:
                self.payout = counts[2] / side["window"]["weight"] * main["base_reward"] / 1e12
            if active and interval > 0 and side["difficulty"] > 0:
                self.duration = window * interval
                self.remaining = (min(active) + window - tip) * interval
                self.block_wait = main["next_difficulty"] * interval / side["difficulty"]
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#0c241b"))
        scale = min(self.width()/630, self.height()/155)
        p.translate((self.width()-630*scale)/2, (self.height()-155*scale)/2)
        p.scale(scale, scale)
        def label(x,y,w,h,value,size,color):
            font = QFont(self.font())
            font.setPixelSize(size)
            font.setBold(size >= 16)
            p.setFont(font)
            p.setPen(QColor(color))
            p.drawText(QRectF(x,y,w,h), Qt.AlignmentFlag.AlignCenter, value)
        def gauge(x, fraction, value, title):
            arc = QRectF(x+24,28,118,118)
            for color, span in (("#345144",1),("#efc76b",fraction)):
                p.setPen(QPen(QColor(color),8,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
                p.drawArc(arc,205*16,-round(230*16*span))
            label(x,63,166,32,value,21,"#f9e4aa")
            label(x-12,116,190,28,title,13,"#c7dfcf")
        elapsed = time.monotonic()-self.received if self.received is not None else 0
        fresh = self.share_count is not None and elapsed < 180
        seconds = max(0,int(self.remaining-elapsed))
        timing = fresh and seconds > 0 and self.block_wait > 0
        odds = -math.expm1(-seconds/self.block_wait) if timing else 0
        gauge(8, seconds/self.duration if timing else 0,
              f"{seconds//3600}:{seconds//60%60:02}:{seconds%60:02}" if timing else "—", "Until oldest share expires (est.)")
        gauge(455,odds,f"{odds:.0%}" if timing else "—","Block chance before expiry")
        status = ("Eligible for payout" if self.share_count else "Waiting for a share") if fresh else "Awaiting fresh data"
        label(170,18,290,35,status,23,"#a6e7b7")
        label(170,55,290,29,f"{self.share_count} active shares" if fresh else "—",16,"#e1eee4")
        value = f"{self.payout:.6f} XMR · {usd_estimate(self.payout, self.quote)}" if fresh and self.payout is not None else "—"
        label(170,87,290,30,value,16,"#f9d886")
        label(170,122,290,21,"Estimated if Nano finds a block now",13,"#c7dfcf")
        p.end()
