# -*- coding: utf-8 -*-
"""Halo/ripple bonito do ponteiro do Jarvis (janela pequena, transparente e click-through).

Recebe UDP em 127.0.0.1:50506:
  {"t":"move","x":..,"y":..}
  {"t":"click","x":..,"y":..,"button":"left"}
  {"t":"quit"}
"""
import json
import os
import socket
import sys
import time
import traceback

BASE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE, "logs")
PORT = 50506
S = 200
LIME = "#5fd3ff"


def plog(msg):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, "pointer.log"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


from PySide6.QtCore import Qt, QTimer, QPointF, QRectF
from PySide6.QtGui import QPainter, QColor, QPen, QRadialGradient, QPainterPath
from PySide6.QtWidgets import QApplication, QWidget


def qcolor(h, a=255):
    c = QColor(h)
    c.setAlpha(int(max(0, min(255, a))))
    return c


class PointerOverlay(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool |
                            Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setWindowTitle("Jarvis Pointer")
        self.resize(S, S)
        self.cx = 0
        self.cy = 0
        self.ripples = []
        self.last_event = 0.0
        self.t0 = time.monotonic()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        try:
            self.sock.bind(("127.0.0.1", PORT))
        except Exception as e:
            plog("Pointer ja rodando? %s" % e)
            QTimer.singleShot(0, QApplication.instance().quit)
            return
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(16)
        plog("Pointer overlay iniciado")

    def show_at(self, x, y):
        self.cx, self.cy = int(x), int(y)
        self.move(self.cx - S // 2, self.cy - S // 2)
        if not self.isVisible():
            self.show()
            try:
                self.raise_()
            except Exception:
                pass

    def on_msg(self, m):
        t = m.get("t")
        now = time.monotonic()
        if t == "move":
            self.show_at(m.get("x", self.cx), m.get("y", self.cy))
            self.last_event = now
        elif t == "click":
            x = int(m.get("x", self.cx))
            y = int(m.get("y", self.cy))
            self.show_at(x, y)
            self.ripples.append({"x": x, "y": y, "t": now, "button": m.get("button", "left")})
            if len(self.ripples) > 8:
                self.ripples = self.ripples[-8:]
            self.last_event = now
        elif t == "quit":
            QApplication.instance().quit()

    def drain(self):
        for _ in range(60):
            try:
                data, _a = self.sock.recvfrom(4096)
            except BlockingIOError:
                break
            except Exception:
                break
            try:
                self.on_msg(json.loads(data.decode("utf-8", "replace")))
            except Exception:
                pass

    def tick(self):
        self.drain()
        now = time.monotonic()
        self.ripples = [r for r in self.ripples if (now - r["t"]) < 0.65]
        if self.ripples or (now - self.last_event) < 0.75:
            self.update()
        else:
            if self.isVisible():
                self.hide()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing)
        ox = self.x()
        oy = self.y()
        now = time.monotonic()
        # halo suave no ponteiro
        if (now - self.last_event) < 0.75:
            fade = max(0.0, min(1.0, 1.0 - (now - self.last_event) / 0.75))
            lx = self.cx - ox
            ly = self.cy - oy
            rg = QRadialGradient(QPointF(lx, ly), 46)
            rg.setColorAt(0.0, qcolor(LIME, 60 * fade))
            rg.setColorAt(0.45, qcolor(LIME, 26 * fade))
            rg.setColorAt(1.0, qcolor(LIME, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(rg)
            p.drawEllipse(QPointF(lx, ly), 46, 46)
            pen = QPen(qcolor(LIME, 170 * fade), 2.0)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(lx, ly), 17, 17)
            p.setPen(QPen(qcolor("#ffffff", 230 * fade), 1.5))
            p.drawEllipse(QPointF(lx, ly), 2.2, 2.2)
        # ondas de clique
        for r in self.ripples:
            age = now - r["t"]
            if age < 0 or age > 0.65:
                continue
            f = age / 0.65
            e = 1.0 - (1.0 - f) ** 2
            rad = 12 + 40 * e
            a = int(235 * (1.0 - f) ** 1.3)
            col = LIME if r.get("button", "left") != "right" else "#ffcf6b"
            p.setPen(QPen(qcolor(col, a), 2.6))
            p.setBrush(Qt.NoBrush)
            offx = r["x"] - ox
            offy = r["y"] - oy
            p.drawEllipse(QPointF(offx, offy), rad, rad)
            if f < 0.5:
                p.setPen(QPen(qcolor("#ffffff", int(a * 0.65)), 1.4))
                p.drawEllipse(QPointF(offx, offy), rad * 0.55, rad * 0.55)
        p.end()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    w = PointerOverlay()
    sys.exit(app.exec())


if __name__ == "__main__":
    try:
        main()
    except Exception:
        plog("Pointer crash: %s" % traceback.format_exc().replace("\n", " | "))
        raise
