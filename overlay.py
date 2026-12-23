"""Overlay compacto/expansivo do Jarvis.

- Modo compacto (580x176): linha de voz, status e legendas ao vivo enquanto o Jarvis fala.
- Modo info (780x560): expande para mostrar imagem/video + legendas ao vivo quando o Jarvis
  responde pedidos de informacao (marcadores [[MIDIA: caminho_ou_url | titulo]]).
- Some da tela quando ocioso.

Recebe eventos por UDP em 127.0.0.1:50505 (JSON por datagrama):
  {"t":"lvl","w":"jarvis","v":0..1}
  {"t":"state","s":"wake"|"recording"|"thinking"|"speaking"|"listening"}
  {"t":"cap","who":"user"|"jarvis","text":"..."}
  {"t":"cap_live","who":"jarvis","text":"...","full":"...","progress":0..1}
  {"t":"info","title":"...","text":"...","media":[{"kind":"image"|"video","src":"...","title":"..."}]}
  {"t":"layout","m":"compact"|"info"}
  {"t":"reset"} / {"t":"quit"}
"""
import hashlib
import json
import math
import os
import re
import socket
import sys
import threading
import time
import traceback
import urllib.request
from collections import deque

BASE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE, "logs")
MEDIA_CACHE = os.path.join(BASE, "cache", "overlay_media")
PORT = 50505

W, H = 820, 604
CARD_RECT = ((W - 580) // 2, 0, 580, 176)      # (120, 0, 580, 176)
EXP_RECT = ((W - 780) // 2, 0, 780, 560)       # (20, 0, 780, 560)
LISTEN_W, LISTEN_H = 430, 50                   # barrinha discreta de escuta (palavra de ativacao)
N_BARS = 72
def _load_theme():
    """Cor de destaque do overlay vem de tema.json (troque com escolher_cor.cmd). Padrao: azul."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tema.json"), "r", encoding="utf-8") as f:
            d = json.load(f)
        return str(d.get("accent", "#5fd3ff")), str(d.get("soft", "#d6f5ff"))
    except Exception:
        return "#5fd3ff", "#d6f5ff"


LIME, LIME_SOFT = _load_theme()
USER_COL = "#eef4ff"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JarvisOverlay/2.0"

VIDEO_EXT = (".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".ogv")
YT_RE = re.compile(r"(?:youtube\.com/(?:watch\?[^#]*v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})")


def olog(msg):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, "overlay.log"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


try:
    from PySide6.QtCore import Qt, QTimer, QRectF, QPointF
    from PySide6.QtGui import (QPainter, QColor, QFont, QFontMetrics, QPen, QPainterPath,
                               QLinearGradient, QRadialGradient, QImage)
    from PySide6.QtWidgets import QApplication, QWidget
except Exception as e:  # pragma: no cover
    olog("Falha ao importar PySide6: %s" % e)
    raise


def qcolor(hex_str, alpha=255):
    c = QColor(hex_str)
    c.setAlpha(int(max(0, min(255, alpha))))
    return c


def ease_out_cubic(t):
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def ease_in_out(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def lerp(a, b, t):
    return a + (b - a) * t


def youtube_id(src):
    m = YT_RE.search(src or "")
    return m.group(1) if m else None


def resolve_src(src):
    s = (src or "").strip().strip('"').strip("'")
    if s.lower().startswith("file:///"):
        from urllib.parse import unquote
        s = unquote(s[8:])
        if len(s) > 1 and s[1] == ":":
            s = s[0] + ":" + s[2:]
    if os.path.exists(s):
        return "file", s
    for base in (os.path.expanduser("~"), BASE):
        p = os.path.join(base, s)
        if os.path.exists(p):
            return "file", p
    if s.lower().startswith(("http://", "https://")):
        return "url", s
    return "missing", s


def http_get_bytes(url, max_mb=30, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(int(max_mb) * 1024 * 1024 + 1)
    if len(data) > max_mb * 1024 * 1024:
        raise RuntimeError("arquivo grande demais")
    return data


class SpeakButton(QWidget):
    """Botao flutuante INTERROMPER (clicavel) mostrado enquanto o Jarvis fala."""

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Interromper a fala ou cancelar a tarefa em andamento")
        self.hover = False
        self.pressed = False
        self.discreet = False
        self.setFixedSize(124, 30)

    def set_discreet(self, on):
        """Modo discreto (enquanto pensa): pilula pequena e de baixo contraste."""
        on = bool(on)
        if on == self.discreet:
            return
        self.discreet = on
        self.setFixedSize(98, 22) if on else self.setFixedSize(124, 30)
        self.update()

    def enterEvent(self, e):
        self.hover = True
        self.update()

    def leaveEvent(self, e):
        self.hover = False
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.pressed = True
            self.update()
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.sendto(json.dumps({"t": "stop"}).encode("utf-8"), ("127.0.0.1", 50508))
                s.close()
            except Exception:
                pass
            QTimer.singleShot(130, self._after_click)

    def _after_click(self):
        self.pressed = False
        self.clicked = True
        self.hide()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        d = self.discreet
        if self.pressed:
            bg = qcolor("#d6f5ff", 248)
        elif self.hover:
            bg = qcolor("#14314f", 245)
        else:
            bg = qcolor("#08101c", 238)
        p.setPen(QPen(qcolor(LIME, 230 if self.hover else (55 if d else 110)), 1.0))
        p.setBrush(qcolor("#10233a", 240) if self.hover else
                   (qcolor("#0a1322", 150) if d else qcolor("#0a1322", 215)))
        p.drawRoundedRect(r, 10 if d else 13, 10 if d else 13)
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(LIME, 235 if not d else 150))
        ix, iy, isz = (9, 7, 7) if d else (13, 10, 9)
        p.drawRoundedRect(QRectF(ix, iy, isz, isz), 2.0, 2.0)
        f = QFont("Segoe UI", 7 if d else 8)
        p.setFont(f)
        p.setPen(qcolor("#eef6ff", 235 if self.hover else (135 if d else 200)))
        tx = 21 if d else 28
        p.drawText(QRectF(tx, 0, self.width() - tx - 4, self.height()), Qt.AlignVCenter | Qt.AlignLeft, "Interromper")
        p.end()


class StopListenButton(QWidget):
    """Botao PARAR da barrinha discreta de escuta: faz o Jarvis parar de escutar na hora."""

    def __init__(self, on_click=None):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Parar de escutar agora")
        self.on_click = on_click
        self.hover = False
        self.pressed = False
        self.clicked = False
        self.setFixedSize(70, 28)

    def enterEvent(self, e):
        self.hover = True
        self.update()

    def leaveEvent(self, e):
        self.hover = False
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.pressed = True
            self.clicked = True
            self.update()
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.sendto(json.dumps({"t": "stop_listen"}).encode("utf-8"), ("127.0.0.1", 50508))
                s.close()
            except Exception:
                pass
            if self.on_click:
                try:
                    self.on_click()
                except Exception:
                    pass
            QTimer.singleShot(110, self._after_click)

    def _after_click(self):
        self.pressed = False
        self.hide()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        if self.pressed:
            bg = qcolor("#d6f5ff", 248)
        elif self.hover:
            bg = qcolor("#14314f", 245)
        else:
            bg = qcolor("#08101c", 232)
        p.setPen(QPen(qcolor(LIME, 230 if self.hover else 110), 1.0))
        p.setBrush(qcolor("#10233a", 235) if self.hover else qcolor("#0a1322", 215))
        p.drawRoundedRect(r, 13, 13)
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(LIME, 235))
        p.drawRoundedRect(QRectF(11, 9, 9, 9), 2.0, 2.0)
        f = QFont("Segoe UI", 8)
        p.setFont(f)
        p.setPen(qcolor("#eef6ff", 235 if self.hover else 200))
        p.drawText(QRectF(26, 0, self.width() - 30, self.height()), Qt.AlignVCenter | Qt.AlignLeft, "Parar")
        p.end()


class Overlay(QWidget):
    STAGE_ORDER = {"wake": 0, "recording": 1, "thinking": 2, "speaking": 3}

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool |
                            Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setWindowTitle("Jarvis Overlay")

        scr = QApplication.primaryScreen()
        geo = scr.geometry()
        x = geo.x() + (geo.width() - W) // 2
        y = geo.y() + 8
        self.setGeometry(x, y, W, H)

        self.hist = deque([(0.0, None)] * N_BARS, maxlen=N_BARS)
        self.pending = deque(maxlen=6)
        self.markers = []
        self.cap_user = ""
        self.cap_jarvis = ""
        self.cap_active = None
        self.state = "listening"

        self.expanded = False
        self.anim = 0.0
        self.sticky = False
        self.last_activity = time.monotonic()
        self._last_tick = time.monotonic()
        self._lvl_acc = 0.0
        self._fps_t0 = time.monotonic()

        # info / midia
        self.info_mode = False
        self.mode_anim = 0.0
        self.info_title = ""
        self.info_text = ""
        self.media = []
        self.media_images = {}           # idx -> QImage (grade de fotos)
        self.media_status = "empty"      # empty | loading | ok | error
        self.media_token = 0
        self.video_index = -1
        self.video_frame = None          # QImage (video local tocando)
        self.video_seq = 0
        self.video_seen_seq = -1
        self.video_stop = threading.Event()
        self.video_thread = None

        # legendas ao vivo
        self.cap_live = ""
        self.cap_full = ""
        self.cap_progress = 0.0
        self.cap_progress_t = 0.0
        self.last_level = 0.0

        # escuta discreta: barrinha que expande quando o nome "Jarvis" e falado
        self.listen_show = False
        self.listen_anim = 0.0
        self.listen_linger_until = 0.0
        # Indicador compacto exibido enquanto o agente processa uma pergunta.
        self.thinking_show = False
        self.thinking_anim = 0.0
        self.user_level = 0.0

        self._timer_interval = 16
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        try:
            self.sock.bind(("127.0.0.1", PORT))
        except Exception as e:
            olog("Overlay ja rodando? bind falhou: %s" % e)
            QTimer.singleShot(0, QApplication.instance().quit)
            return

        self.btn_stop = SpeakButton()
        self.btn_stop.clicked = False
        self.btn_listen = StopListenButton(on_click=self._cancel_listen_ui)

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(16)
        olog("Overlay v2 iniciado (oculto) em %s" % (self.geometry(),))

    # ------------------------------------------------------------------ estado
    def reset_session(self):
        self.hist = deque([(0.0, None)] * N_BARS, maxlen=N_BARS)
        self.pending.clear()
        self.markers = []
        self.cap_user = ""
        self.cap_jarvis = ""
        self.cap_live = ""
        self.cap_full = ""
        self.cap_progress = 0.0
        self.cap_active = None
        self.last_level = 0.0
        self.listen_show = False
        self.listen_linger_until = 0.0
        self.clear_media()

    def clear_media(self):
        self.media_token += 1
        try:
            self.video_stop.set()
        except Exception:
            pass
        self.video_frame = None
        self.video_index = -1
        self.media_images = {}
        self.media = []
        self.media_status = "empty"
        self.info_mode = False

    def add_marker(self, label, who, stage):
        desired = float(N_BARS - 1)
        if self.markers:
            last = self.markers[-1]
            if last.get("stage", 0) == stage and last["label"] == label:
                self.last_activity = time.monotonic()
                return
            if last["pos"] > desired - 9:
                if stage > last.get("stage", 0):
                    last["label"] = label
                    last["who"] = who
                    last["stage"] = stage
                self.last_activity = time.monotonic()
                return
        self.markers.append({"pos": desired, "label": label, "who": who, "stage": stage})
        if len(self.markers) > 16:
            self.markers = self.markers[-16:]

    def shift_markers(self):
        for m in self.markers:
            m["pos"] -= 1.0
        self.markers = [m for m in self.markers if m["pos"] >= -1.5]

    # ------------------------------------------------------------------ midia (grade holografica)
    def _start_all_media(self):
        self._stop_media_thread()
        self.media_token += 1
        token = self.media_token
        self.media_images = {}
        self.video_frame = None
        self.video_index = -1
        self.media_status = "loading" if self.media else "empty"
        started_video = False
        for idx, item in enumerate(self.media[:4]):
            src = item.get("src", "")
            kind = item.get("kind", "image")
            yid = youtube_id(src)
            if kind == "video" and yid:
                url = "https://img.youtube.com/vi/%s/hqdefault.jpg" % yid
                threading.Thread(target=self._image_worker, args=(url, token, idx), daemon=True).start()
                continue
            how, ref = resolve_src(src)
            if how == "missing":
                continue
            if kind == "video" or (how == "file" and ref.lower().endswith(VIDEO_EXT)):
                if not started_video:
                    started_video = True
                    self.video_index = idx
                    self.video_stop = threading.Event()
                    self.video_thread = threading.Thread(
                        target=self._video_worker, args=(how, ref, token, self.video_stop), daemon=True)
                    self.video_thread.start()
            else:
                threading.Thread(target=self._image_worker,
                                 args=(ref if how == "url" else ("file", ref), token, idx), daemon=True).start()

    def _stop_media_thread(self):
        try:
            self.video_stop.set()
        except Exception:
            pass

    def _image_worker(self, source, token, idx=0):
        try:
            if isinstance(source, tuple) and source[0] == "file":
                img = QImage(source[1])
            else:
                data = http_get_bytes(source, max_mb=30)
                img = QImage()
                img.loadFromData(data)
            if img is None or img.isNull():
                raise RuntimeError("imagem invalida")
            if token == self.media_token:
                self.media_images[int(idx)] = img
                self.media_status = "ok"
        except Exception as e:
            if token == self.media_token:
                olog("midia imagem falhou (%s): %s" % (str(source)[:90], e))

    def _video_worker(self, how, ref, token, stop_evt):
        path = ref
        tmp = None
        try:
            if how == "url":
                os.makedirs(MEDIA_CACHE, exist_ok=True)
                ext = os.path.splitext(ref.split("?")[0])[1].lower()
                if ext not in VIDEO_EXT:
                    ext = ".mp4"
                tmp = os.path.join(MEDIA_CACHE, hashlib.sha1(ref.encode("utf-8")).hexdigest() + ext)
                if not (os.path.exists(tmp) and os.path.getsize(tmp) > 1000):
                    req = urllib.request.Request(ref, headers={"User-Agent": UA, "Accept": "*/*"})
                    with urllib.request.urlopen(req, timeout=20) as r, open(tmp + ".part", "wb") as f:
                        total = 0
                        while True:
                            chunk = r.read(256 * 1024)
                            if not chunk:
                                break
                            f.write(chunk)
                            total += len(chunk)
                            if total > 80 * 1024 * 1024 or stop_evt.is_set() or token != self.media_token:
                                break
                    if os.path.exists(tmp + ".part"):
                        os.replace(tmp + ".part", tmp)
                path = tmp
            import av
            first = True
            while not stop_evt.is_set() and token == self.media_token:
                with av.open(path) as container:
                    if not container.streams.video:
                        raise RuntimeError("sem video")
                    stream = container.streams.video[0]
                    try:
                        stream.thread_type = "AUTO"
                    except Exception:
                        pass
                    for frame in container.decode(stream):
                        if stop_evt.is_set() or token != self.media_token:
                            break
                        t0 = time.monotonic()
                        arr = frame.to_ndarray(format="rgb24")
                        h, w, _ = arr.shape
                        # reduz para caber no painel (max 760 px de largura)
                        if w > 760:
                            import numpy as np
                            step = max(1, w // 760)
                            arr = np.ascontiguousarray(arr[::step, ::step, :])
                            h, w, _ = arr.shape
                        img = QImage(arr.data, w, h, 3 * w, QImage.Format_RGB888).copy()
                        if stop_evt.is_set() or token != self.media_token:
                            break
                        self.video_frame = img
                        self.video_seq += 1
                        if first:
                            first = False
                            self.media_status = "ok"
                        dt = time.monotonic() - t0
                        time.sleep(max(0.0, 1.0 / 25.0 - dt))
                if self.media_status != "ok":
                    self.media_status = "ok"
        except Exception as e:
            if token == self.media_token and self.media_status != "ok":
                self.media_status = "error"
            olog("midia video falhou: %s" % e)
        finally:
            if tmp and os.path.exists(tmp + ".part"):
                try:
                    os.remove(tmp + ".part")
                except Exception:
                    pass

    # ------------------------------------------------------------------ eventos
    def push_level(self, who, v):
        v = max(0.0, min(1.0, float(v)))
        if who == "user":
            # nivel do microfone para a barrinha discreta de escuta
            self.user_level = max(v, self.user_level * 0.6)
            return
        if who != "jarvis" or not self.expanded:
            return
        if v >= 0.08:
            self.last_activity = time.monotonic()
            self.cap_active = "jarvis"
        self.pending.append((v, who))

    def consume_level(self):
        if not self.pending:
            return False
        v, who = self.pending.popleft()
        self.hist.append((v, who))
        self.shift_markers()
        self.last_level = v
        return True

    def on_message(self, msg):
        t = msg.get("t")
        now = time.monotonic()
        if t == "lvl":
            self.push_level(msg.get("w", "user"), msg.get("v", 0.0))
        elif t == "state":
            s = msg.get("s", "")
            self.state = s
            self.thinking_show = (s == "thinking")
            if s in ("wake", "recording", "follow"):
                # palavra de ativacao / gravacao / continuacao: expande a barrinha discreta
                self.listen_show = True
                self.listen_linger_until = 0.0
                self.last_activity = now
                self.btn_listen.clicked = False
                if s == "wake":
                    self.user_level = 0.0
            elif s == "listening":
                self.sticky = False
                self.last_activity = now
                # some suavemente logo depois de terminar de ouvir (sem reabrir apos o TTS)
                if self.listen_show:
                    self.listen_show = False
                    self.listen_linger_until = now + 0.4
            else:
                # pensando / falando / idle: recolhe a barrinha de escuta
                self.listen_show = False
                self.listen_linger_until = 0.0
            if s == "speaking":
                if not self.expanded:
                    self.reset_session()
                    self.expanded = True
                self.sticky = True
                self.last_activity = now
                self.cap_active = "jarvis"
                self.add_marker("Falando", "jarvis", Overlay.STAGE_ORDER.get(s, 0))
        elif t == "layout":
            m = msg.get("m", "compact")
            if m == "compact":
                self.info_mode = False
                self._stop_media_thread()
                self.video_frame = None
                self.video_index = -1
                self.media_images = {}
                self.media = []
                self.media_status = "empty"
            else:
                self.info_mode = True
        elif t == "info":
            u = self.cap_user
            if not self.expanded:
                self.reset_session()
                self.cap_user = u
                self.expanded = True
            self.sticky = True
            self.last_activity = now
            self.cap_active = "jarvis"
            self.info_mode = True
            self.info_title = str(msg.get("title", "") or "")
            self.info_text = str(msg.get("text", "") or "")
            media = msg.get("media") or []
            self.media = [m for m in media if isinstance(m, dict) and m.get("src")][:4]
            self._start_all_media()
            self.add_marker("Falando", "jarvis", Overlay.STAGE_ORDER.get("speaking", 3))
        elif t == "cap":
            who = msg.get("who", "user")
            text = str(msg.get("text", "")).strip()
            if who == "user":
                self.cap_user = text
                return
            if not self.expanded:
                u = self.cap_user
                self.reset_session()
                self.cap_user = u
                self.expanded = True
                self.sticky = True
                self.add_marker("Falando", "jarvis", Overlay.STAGE_ORDER.get("speaking", 3))
            self.cap_jarvis = text
            self.cap_full = text
            self.cap_live = self.cap_live or text
            self.cap_active = "jarvis"
            self.last_activity = now
        elif t == "cap_live":
            text = str(msg.get("text", "") or "").strip()
            full = str(msg.get("full", "") or "").strip()
            pr = msg.get("progress")
            if full:
                self.cap_full = full
                self.cap_jarvis = full
            if text:
                self.cap_live = text
                self.cap_jarvis = self.cap_jarvis or text
            if pr is not None:
                try:
                    self.cap_progress = max(0.0, min(1.0, float(pr)))
                    self.cap_progress_t = now
                except Exception:
                    pass
            self.cap_active = "jarvis"
            self.last_activity = now
        elif t == "reset":
            self.reset_session()
            self.expanded = False
            self.sticky = False
        elif t == "quit":
            QApplication.instance().quit()

    def drain_socket(self):
        for _ in range(160):
            try:
                data, _addr = self.sock.recvfrom(16384)
            except BlockingIOError:
                break
            except Exception:
                break
            try:
                self.on_message(json.loads(data.decode("utf-8", "replace")))
            except Exception:
                olog("msg invalida: %s" % traceback.format_exc().replace("\n", " | "))

    def tick(self):
        self.drain_socket()
        now = time.monotonic()
        dt = min(0.1, max(0.0, now - self._last_tick))
        self._last_tick = now

        # linha de voz a 25 Hz, desenho a ~60 fps
        consumed = False
        self._lvl_acc += dt
        while self.pending and (self._lvl_acc >= 0.040 or len(self.pending) >= 4):
            if len(self.pending) < 4:
                self._lvl_acc -= 0.040
            if not self.consume_level():
                break
            consumed = True
            if self._lvl_acc < 0.040 and len(self.pending) < 4:
                break
        if self._lvl_acc > 0.12:
            self._lvl_acc = 0.0

        # morfose compacto <-> info
        mt = 1.0 if self.info_mode else 0.0
        speed = 4.2
        if self.mode_anim < mt:
            self.mode_anim = min(mt, self.mode_anim + speed * dt)
        elif self.mode_anim > mt:
            self.mode_anim = max(mt, self.mode_anim - speed * dt)

        # recolhe sozinho
        linger = 6.0 if self.info_mode else 1.2
        if self.expanded and not self.sticky and (now - self.last_activity) > linger:
            self.expanded = False
            self.pending.clear()
        target = 1.0 if self.expanded else 0.0
        aspeed = 6.0 if target > self.anim else 5.0
        if self.anim < target:
            self.anim = min(target, self.anim + aspeed * dt)
        elif self.anim > target:
            self.anim = max(target, self.anim - aspeed * dt)

        # barrinha discreta de escuta (expande ao ouvir o nome / gravar / continuar conversa)
        if self.user_level > 0.0:
            self.user_level = max(0.0, self.user_level - dt * 1.1)
        want_listen = self.listen_show or (now < self.listen_linger_until)
        ttarget = 1.0 if self.thinking_show else 0.0
        tspeed = 8.0 if ttarget > self.thinking_anim else 6.5
        if self.thinking_anim < ttarget:
            self.thinking_anim = min(ttarget, self.thinking_anim + tspeed * dt)
        elif self.thinking_anim > ttarget:
            self.thinking_anim = max(ttarget, self.thinking_anim - tspeed * dt)

        ltarget = 1.0 if want_listen else 0.0
        lspeed = 8.0 if ltarget > self.listen_anim else 6.5
        if self.listen_anim < ltarget:
            self.listen_anim = min(ltarget, self.listen_anim + lspeed * dt)
        elif self.listen_anim > ltarget:
            self.listen_anim = max(ltarget, self.listen_anim - lspeed * dt)

        visible = (self.expanded or self.anim > 0.001 or self.listen_anim > 0.001
                   or want_listen or self.thinking_anim > 0.001 or self.thinking_show)
        if visible:
            if not self.isVisible():
                self.show()
            self.update()
        else:
            if self.isVisible():
                self.hide()
                self.reset_session()
                self.mode_anim = 0.0
                self.listen_anim = 0.0
                self.update()

        # timer adaptativo: 60 fps quando algo esta na tela; ~10 fps oculto (quase 0% de CPU)
        interval_ms = 16 if visible else 96
        if interval_ms != self._timer_interval:
            self._timer_interval = interval_ms
            self.timer.setInterval(interval_ms)

        # botao INTERROMPER: aparece clicavel embaixo do painel enquanto o Jarvis fala OU pensa/faz tarefa
        self.btn_stop.set_discreet(self.state == "thinking")
        if self.state not in ("speaking", "thinking") and self.btn_stop.clicked:
            self.btn_stop.clicked = False
        if self.state in ("speaking", "thinking") and visible and not self.btn_stop.clicked:
            if self.anim > 0.001:
                # painel compacto/expandido visivel: botao logo abaixo dele
                m = ease_in_out(self.mode_anim)
                px = lerp(CARD_RECT[0], EXP_RECT[0], m)
                pw = lerp(CARD_RECT[2], EXP_RECT[2], m)
                ph = lerp(CARD_RECT[3], EXP_RECT[3], m)
                gx = int(self.x() + px + pw - self.btn_stop.width())
                gy = int(self.y() + ph + 8)
            else:
                # pensando (capsula pequena no topo, sem painel): botao discreto logo abaixo da capsula
                gx = int(self.x() + (W - self.btn_stop.width()) / 2.0)
                gy = int(self.y() + 3.0 + 40.0 + 7.0)
            if self.btn_stop.pos().x() != gx or self.btn_stop.pos().y() != gy:
                self.btn_stop.move(gx, gy)
            if not self.btn_stop.isVisible():
                self.btn_stop.show()
            self.btn_stop.raise_()
        else:
            if self.btn_stop.isVisible() and not self.btn_stop.pressed:
                self.btn_stop.hide()

        # botao PARAR da barrinha discreta de escuta
        listening = (self.listen_show and self.state in ("wake", "recording", "follow")
                     and self.listen_anim > 0.72 and self.anim < 0.05)
        if not listening and not self.btn_listen.pressed:
            self.btn_listen.clicked = False
        if listening and not self.btn_listen.clicked:
            lx, ly, lw, lh, _le = self._listen_bar_rect()
            gx = int(self.x() + lx + lw - self.btn_listen.width() - 11)
            gy = int(self.y() + ly + (lh - self.btn_listen.height()) / 2.0)
            if self.btn_listen.pos().x() != gx or self.btn_listen.pos().y() != gy:
                self.btn_listen.move(gx, gy)
            if not self.btn_listen.isVisible():
                self.btn_listen.show()
            self.btn_listen.raise_()
        else:
            if self.btn_listen.isVisible() and not self.btn_listen.pressed:
                self.btn_listen.hide()

    def _mouse_over_listen_bar(self):
        """O PARAR so aparece com o mouse sobre a barrinha (evita cancelar a escuta por clique acidental)."""
        from PySide6.QtGui import QCursor
        if not self.underMouse():
            return False
        lx, ly, lw, lh, _le = self._listen_bar_rect()
        pos = self.mapFromGlobal(QCursor.pos())
        return lx <= pos.x() <= lx + lw and ly <= pos.y() <= ly + lh

    def _cancel_listen_ui(self):
        """Feedback imediato ao clicar em PARAR: recolhe a barrinha sem esperar o jarvis."""
        self.listen_show = False
        self.listen_linger_until = 0.0
        if self.anim <= 0.001:
            self.update()

    # ------------------------------------------------------------------ desenho
    def paintEvent(self, event):
        if self.anim <= 0.001:
            if self.thinking_anim > 0.001:
                self._paint_thinking()
            elif self.listen_anim > 0.001:
                self._paint_listen()
            return
        e = ease_out_cubic(self.anim)
        m = ease_in_out(self.mode_anim)
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)

        cx0, cy0, cw0, ch0 = CARD_RECT
        cx1, cy1, cw1, ch1 = EXP_RECT
        x = lerp(cx0, cx1, m)
        y = lerp(cy0, cy1, m)
        w = lerp(cw0, cw1, m)
        h = lerp(ch0, ch1, m)
        radius = lerp(20.0, 24.0, m)

        p.setOpacity(max(0.0, min(1.0, e * 1.25)))
        # leve zoom de entrada
        sc = 0.96 + 0.04 * e
        p.save()
        p.translate(x + w / 2.0, y + h / 2.0)
        p.scale(sc, sc)
        p.translate(-(x + w / 2.0), -(y + h / 2.0))

        rect = QRectF(x, y, w, h)
        # brilho externo suave
        p.setBrush(Qt.NoBrush)
        for i, a in ((7, 10), (4, 18), (2, 28)):
            p.setPen(QPen(qcolor(LIME, a), i * 2 + 1))
            p.drawRoundedRect(rect.adjusted(-i, -i, i, i), radius + i, radius + i)
        # fundo em vidro escuro
        grad = QLinearGradient(x, y, x, y + h)
        grad.setColorAt(0.0, qcolor("#101a2b", 250))
        grad.setColorAt(0.45, qcolor("#08101c", 248))
        grad.setColorAt(1.0, qcolor("#04070d", 250))
        p.setPen(QPen(qcolor("#243750", 220), 1))
        p.setBrush(grad)
        p.drawRoundedRect(rect, radius, radius)
        # linha de luz no topo
        p.setPen(QPen(qcolor(LIME, int(70 + 60 * m)), 1.2))
        p.drawLine(QPointF(x + radius, y + 1.2), QPointF(x + w - radius, y + 1.2))

        # conteudo com clip arredondado
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        p.setClipPath(clip)
        if m < 0.5:
            p.setOpacity(p.opacity() * max(0.0, 1.0 - m * 2.0))
            self._paint_compact(p, x, y, w, h, normal=True)
        else:
            p.setOpacity(p.opacity() * max(0.0, (m - 0.5) * 2.0))
            self._paint_info(p, x, y, w, h)
        p.restore()
        p.restore()
        p.end()

    # ------------------------------------------------------------------ pensamento discreto
    def _paint_thinking(self):
        """Indicador holográfico minimalista enquanto o Jarvis processa uma resposta."""
        t = time.monotonic() - self._fps_t0
        e = ease_out_cubic(self.thinking_anim)

        # Pequena cápsula central, sem texto: três pontos em movimento.
        w, h = 76.0 * (0.45 + 0.55 * e), 40.0
        x, y = (W - w) / 2.0, 3.0
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.setOpacity(max(0.0, min(1.0, e)))

        rect = QRectF(x, y, w, h)
        p.setPen(QPen(qcolor(LIME, 105), 1.0))
        p.setBrush(qcolor("#081321", 238))
        p.drawRoundedRect(rect, h / 2.0, h / 2.0)

        # Brilho discreto no contorno.
        p.setPen(QPen(qcolor(LIME_SOFT, 38), 2.0))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect.adjusted(2.0, 2.0, -2.0, -2.0), h / 2.0, h / 2.0)

        # Pontinhos que sobem e descem em sequência, criando um loading suave.
        cx = x + w / 2.0
        cy = y + h / 2.0
        spacing = 12.0
        for i in range(3):
            phase = t * 5.2 - i * 0.85
            pulse = 0.5 + 0.5 * math.sin(phase)
            radius = 2.8 + 1.5 * pulse
            dot_y = cy - 3.0 * pulse
            alpha = int(105 + 145 * pulse)

            glow = QRadialGradient(QPointF(cx + (i - 1) * spacing, dot_y), radius * 2.8)
            glow.setColorAt(0.0, qcolor(LIME_SOFT, int(alpha * 0.48)))
            glow.setColorAt(1.0, qcolor(LIME, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(cx + (i - 1) * spacing, dot_y), radius * 2.8, radius * 2.8)

            p.setBrush(qcolor(LIME_SOFT, alpha))
            p.drawEllipse(QPointF(cx + (i - 1) * spacing, dot_y), radius, radius)

        p.end()

    # ------------------------------------------------------------------ escuta discreta
    def _listen_bar_rect(self):
        e = ease_out_cubic(self.listen_anim)
        w = LISTEN_W * (0.15 + 0.85 * e)
        h = float(LISTEN_H)
        x = (W - w) / 2.0
        y = 2.0
        return x, y, w, h, e

    def _paint_listen(self):
        t = time.monotonic() - self._fps_t0
        x, y, w, h, e = self._listen_bar_rect()
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        p.setOpacity(max(0.0, min(1.0, e * 1.15)))
        rect = QRectF(x, y, w, h)
        radius = h / 2.0
        # brilho externo bem discreto
        p.setBrush(Qt.NoBrush)
        for i, a in ((4, 10), (2, 16)):
            p.setPen(QPen(qcolor(LIME, int(a * e)), i * 2 + 1))
            p.drawRoundedRect(rect.adjusted(-i, -i, i, i), radius + i, radius + i)
        # vidro escuro azulado
        grad = QLinearGradient(x, y, x, y + h)
        grad.setColorAt(0.0, qcolor("#0e1c2f", 236))
        grad.setColorAt(0.5, qcolor("#081321", 234))
        grad.setColorAt(1.0, qcolor("#050b14", 236))
        p.setPen(QPen(qcolor("#2c4c6e", 215), 1))
        p.setBrush(grad)
        p.drawRoundedRect(rect, radius, radius)
        p.setPen(QPen(qcolor(LIME, int(80 * e)), 1.1))
        p.drawLine(QPointF(x + radius, y + 1.2), QPointF(x + w - radius, y + 1.2))
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        p.setClipPath(clip)
        # orbe pequeno
        self._paint_orb(p, x + 26, y + h / 2.0, 7.6, t)
        # texto curto conforme o momento
        label = {"wake": "Estou ouvindo, chefe", "recording": "Pode falar, chefe",
                 "follow": "Pode continuar, chefe"}.get(self.state, "Ouvindo...")
        f = QFont("Segoe UI Semibold", 9)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 0.8)
        p.setFont(f)
        p.setPen(qcolor("#e8f7ff", 238))
        fm = QFontMetrics(f)
        text_w = max(40.0, w - 216.0)
        p.drawText(QRectF(x + 46, y, text_w, h), Qt.AlignVCenter | Qt.AlignLeft,
                   fm.elidedText(label, Qt.ElideRight, int(text_w)))
        # mini equalizador reage a voz do usuario (reserva os ~82 px da direita para o botao PARAR)
        if e > 0.5:
            n = 13
            bw = 2.6
            gap = 3.0
            total = n * bw + (n - 1) * gap
            bx0 = x + w - 96 - total + 4
            yc = y + h / 2.0
            max_h = 15.0
            energy = min(1.0, 0.10 + self.user_level * 1.55)
            fade = max(0.0, min(1.0, (e - 0.5) * 2.0))
            for i in range(n):
                wob = 0.5 + 0.5 * abs(math.sin(t * 6.8 + i * 0.72))
                v = min(1.0, energy * (0.55 + 0.45 * wob))
                bh = 2.0 + (max_h - 2.0) * v
                pen = QPen(qcolor(LIME, int((95 + 145 * v) * fade)), bw)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                bxx = bx0 + i * (bw + gap) + bw / 2.0
                p.drawLine(QPointF(bxx, yc - bh), QPointF(bxx, yc + bh))
        p.restore()
        p.end()

    # ------------------------------------------------------------------ helpers graficos
    def _paint_orb(self, p, cx, cy, r, t):
        # nucleo luminoso + aneis giratorios (agente)
        sp = 0.75 + 0.55 * self.last_level if self.state == "speaking" else 0.55
        pulse = 1.0 + 0.08 * math.sin(t * 4.6) * (1.0 if self.state in ("speaking", "thinking") else 0.4)
        rg = QRadialGradient(QPointF(cx, cy), r * 1.6)
        rg.setColorAt(0.0, qcolor(LIME_SOFT, 235))
        rg.setColorAt(0.35, qcolor(LIME, 210))
        rg.setColorAt(0.75, qcolor(LIME, 35))
        rg.setColorAt(1.0, qcolor(LIME, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(rg)
        p.drawEllipse(QPointF(cx, cy), r * 1.6 * pulse, r * 1.6 * pulse)
        p.setBrush(qcolor("#0a0b0f", 235))
        p.drawEllipse(QPointF(cx, cy), r * 0.82, r * 0.82)
        p.setBrush(qcolor(LIME_SOFT, 245))
        p.drawEllipse(QPointF(cx, cy), r * 0.42 * pulse, r * 0.42 * pulse)
        # aneis
        for k, (rr, a0, span) in enumerate(((r * 1.18, 0.0, 110.0), (r * 1.18, 180.0, 70.0), (r * 1.42, 0.0, 40.0))):
            pen = QPen(qcolor(LIME if k < 2 else "#8b919a", 190 if k < 2 else 120), 2.0)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            ang = (t * (70.0 if k != 1 else -45.0) + k * 40.0) % 360.0
            p.drawArc(QRectF(cx - rr, cy - rr, rr * 2, rr * 2), int((a0 + ang) * 16), int(span * 16))

    def _paint_header(self, p, x, y, w, t):
        # orb + titulo
        self._paint_orb(p, x + 34, y + 28, 11.0, t)
        f_title = QFont("Segoe UI Semibold", 11)
        f_title.setLetterSpacing(QFont.AbsoluteSpacing, 2.8)
        p.setFont(f_title)
        p.setPen(qcolor("#f2f8ff", 245))
        p.drawText(QRectF(x + 54, y + 14, 230, 18), Qt.AlignVCenter | Qt.AlignLeft, "J.A.R.V.I.S")
        f_sub = QFont("Segoe UI", 7)
        f_sub.setLetterSpacing(QFont.AbsoluteSpacing, 1.6)
        p.setFont(f_sub)
        p.setPen(qcolor("#7fa6cc", 220))
        p.drawText(QRectF(x + 54, y + 31, 220, 13), Qt.AlignVCenter | Qt.AlignLeft, "AGENTE PESSOAL  ·  HOLOGRAMA")
        # pilula de status
        label = {"speaking": "FALANDO", "thinking": "PENSANDO", "listening": "ONLINE",
                 "wake": "ATIVO", "recording": "GRAVANDO"}.get(self.state, "ONLINE")
        if self.info_mode:
            label = "AO VIVO" if self.state == "speaking" else label
        f_pill = QFont("Segoe UI Semibold", 7)
        f_pill.setLetterSpacing(QFont.AbsoluteSpacing, 1.1)
        fm = QFontMetrics(f_pill)
        tw = fm.horizontalAdvance(label)
        pw = tw + 30
        px = x + w - 22 - pw
        py = y + 18
        p.setPen(QPen(qcolor(LIME, 90), 1))
        p.setBrush(qcolor(LIME, 22))
        p.drawRoundedRect(QRectF(px, py, pw, 20), 10, 10)
        # pontinho pulsante
        dot_a = 150 + int(105 * (0.5 + 0.5 * math.sin(t * 5.0)))
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(LIME, dot_a))
        p.drawEllipse(QPointF(px + 11, py + 10), 3.0, 3.0)
        p.setFont(f_pill)
        p.setPen(qcolor(LIME_SOFT, 240))
        p.drawText(QRectF(px + 18, py, pw - 22, 20), Qt.AlignVCenter | Qt.AlignLeft, label)

    def _paint_waveform(self, p, x, y, w, track_h, t):
        track_x = x + 16
        track_w = w - 32
        track_y = y
        wave_x1 = track_x + 56
        wave_x2 = track_x + track_w - 16
        wave_w = wave_x2 - wave_x1
        pitch = wave_w / float(N_BARS)
        yc = track_y + track_h / 2.0
        p.setPen(QPen(qcolor("#34373d", 140), 1))
        p.setBrush(qcolor("#15171c", 235))
        p.drawRoundedRect(QRectF(track_x, track_y, track_w, track_h), track_h / 2.0, track_h / 2.0)
        # icone do Jarvis (raio lime)
        self._paint_logo_jarvis(p, track_x + 28, yc, 12.5)
        # linha de base tracejada
        pen = QPen(qcolor("#4b4f57", 170), 1.2)
        pen.setStyle(Qt.CustomDashLine)
        pen.setDashPattern([2.0, 4.2])
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(wave_x1, yc), QPointF(wave_x1 + wave_w, yc))
        # barras
        max_h = track_h * 0.36
        vals = list(self.hist)
        n = len(vals)
        for i, (v, who) in enumerate(vals):
            if who is None or v < 0.012:
                continue
            bx = wave_x1 + (i + 0.5) * pitch
            frac = i / float(max(1, n - 1))
            col = qcolor(LIME, int(110 + 140 * frac))
            hh = 1.4 + (max_h - 1.4) * (v ** 0.85)
            pen = QPen(col, 2.9)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(bx, yc - hh), QPointF(bx, yc + hh))
        # chips de evento
        chip_f = QFont("Segoe UI Semibold", 7)
        chip_f.setBold(True)
        fm = QFontMetrics(chip_f)
        chip_h = 18
        chip_cy = track_y + track_h - 1
        prev_right = -1e9
        for m in sorted(self.markers, key=lambda mm: mm["pos"]):
            mx = wave_x1 + (max(0.0, min(float(N_BARS - 1), m["pos"])) + 0.5) * pitch
            p.setPen(QPen(qcolor(LIME, 210), 1.5))
            p.drawLine(QPointF(mx, track_y - 3), QPointF(mx, chip_cy + chip_h / 2.0 + 1))
            tw = fm.horizontalAdvance(m["label"])
            cwid = tw + 16
            xc = max(track_x + 10 + cwid / 2.0, min(track_x + track_w - 10 - cwid / 2.0, mx))
            left = xc - cwid / 2.0
            right = xc + cwid / 2.0
            if left < prev_right + 5:
                continue
            prev_right = right
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor(LIME, 240))
            p.drawRoundedRect(QRectF(left, chip_cy - chip_h / 2.0, cwid, chip_h), chip_h / 2.0, chip_h / 2.0)
            p.setFont(chip_f)
            p.setPen(qcolor("#0d0f12", 255))
            p.drawText(QRectF(left, chip_cy - chip_h / 2.0, cwid, chip_h), Qt.AlignCenter, m["label"])

    def _paint_logo_jarvis(self, p, cx, cy, s):
        path = QPainterPath()
        path.moveTo(cx - s * 0.86, cy + s * 0.62)
        path.quadTo(cx - s, cy + s * 0.20, cx - s * 0.55, cy - s * 0.05)
        path.lineTo(cx + s * 0.72, cy - s * 0.72)
        path.quadTo(cx + s * 1.05, cy - s * 0.55, cx + s * 0.72, cy - s * 0.10)
        path.lineTo(cx - s * 0.10, cy + s * 0.55)
        path.quadTo(cx + s * 0.15, cy + s * 0.85, cx - s * 0.86, cy + s * 0.62)
        pen = QPen(qcolor(LIME, 240), 2.4)
        pen.setJoinStyle(Qt.RoundJoin)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    # ------------------------------------------------------------------ compacto
    def _paint_compact(self, p, x, y, w, h, normal=True):
        t = time.monotonic() - self._fps_t0
        self._paint_header(p, x, y, w, t)
        # waveform
        self._paint_waveform(p, x + 10, y + 54, w - 20, 52, t)
        # legendas
        self._paint_captions_compact(p, x, y, w, h)

    def _paint_karaoke(self, p, x, y, w):
        """Legenda que desce acompanhando a fala: o trecho ja falado fica destacado e as linhas sobem."""
        words = self.cap_full.split()
        if not words:
            return
        f = QFont("Segoe UI Semibold", 10)
        fm = QFontMetrics(f)
        maxw = int(w - 44 - 100)
        sp = fm.horizontalAdvance(" ")
        lines, cur, cur_w = [], [], 0
        for i, wd in enumerate(words):
            ww = fm.horizontalAdvance(wd)
            if cur and cur_w + sp + ww > maxw:
                lines.append(cur)
                cur, cur_w = [], 0
            cur_w += (sp if cur else 0) + ww
            cur.append(i)
        if cur:
            lines.append(cur)
        n = len(words)
        target_k = max(0.0, min(1.0, self.cap_progress)) * n
        k = getattr(self, "_kara_k", target_k)
        if abs(target_k - k) > n * 0.3:
            k = target_k
        k += (target_k - k) * 0.4
        self._kara_k = k
        ki = min(n - 1, int(k))
        cur_line = next((li for li, ln in enumerate(lines) if ki in ln), len(lines) - 1)
        pos = getattr(self, "_kara_pos", float(cur_line))
        pos += (cur_line - pos) * 0.3
        self._kara_pos = pos
        line_h = 20
        cy = y + 142
        clip = QRectF(x + 14, y + 110, w - 28, 62)
        p.save()
        p.setClipRect(clip)
        p.setFont(f)
        cur_rect = QRectF(x + 18, cy + (cur_line - pos) * line_h - line_h / 2.0 - 2, w - 36, line_h + 4)
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(LIME, int(26 * max(0.0, 1.0 - abs(cur_line - pos)))))
        p.drawRoundedRect(cur_rect, 8, 8)
        for li in range(max(0, int(pos) - 2), min(len(lines), int(pos) + 4)):
            d = li - pos
            a = max(0.0, 1.0 - abs(d) * 0.55)
            if a <= 0.02:
                continue
            ly = cy + d * line_h - line_h / 2.0
            rect = QRectF(x + 22, ly, maxw, line_h)
            full_txt = " ".join(words[j] for j in lines[li])
            p.setPen(qcolor("#8b919a", int(215 * a)))
            p.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft, full_txt)
            if li == cur_line:
                spoken = " ".join(words[j] for j in lines[li] if j <= ki)
                p.setPen(qcolor(LIME, 245))
                p.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft, spoken)
        p.restore()


    def _paint_captions_compact(self, p, x, y, w, h):
        if self.state == "speaking" and self.cap_full and self.cap_active == "jarvis":
            self._paint_karaoke(p, x, y, w)
            return
        y0 = y + 118
        label_f = QFont("Segoe UI", 8)
        text_f = QFont("Segoe UI", 8)
        text_f_b = QFont("Segoe UI Semibold", 8)
        text_f_b.setBold(True)
        if not (self.cap_user or self.cap_jarvis or self.cap_live):
            hint = {"thinking": "Pensando...", "speaking": "Falando...",
                    "listening": "Ouvindo: diga Jarvis para me chamar",
                    "follow": "Pode falar, chefe. Estou ouvindo agora"}.get(self.state, "Ouvindo: diga Jarvis para me chamar")
            p.setFont(text_f)
            p.setPen(qcolor("#8d929b", 215))
            p.drawText(QRectF(x, y0, w, 34), Qt.AlignHCenter | Qt.AlignVCenter, hint)
            return
        label_x = x + 46
        label_w = 44
        text_x = label_x + label_w + 8
        text_w = x + w - 18 - text_x
        rows = [("Você", self.cap_user, "user"), ("Jarvis", self.cap_live or self.cap_jarvis, "jarvis")]
        seen = getattr(self, "_cap_rows", {})
        for idx, (label, text, who) in enumerate(rows):
            if seen.get(who, (None, 0))[0] != text:
                seen[who] = (text, time.monotonic())
            self._cap_rows = seen
            fa = min(1.0, (time.monotonic() - seen[who][1]) / 0.35)
            ry = y0 + idx * 20 + (1.0 - fa) * 6
            is_active = (self.cap_active == who) and bool(text)
            p.setFont(label_f)
            p.setPen(qcolor(LIME if (who == "jarvis" and is_active) else ("#dfe3e8" if is_active else "#7f858e"),
                            int((240 if is_active else 210) * fa)))
            p.drawText(QRectF(label_x, ry, label_w, 19), Qt.AlignVCenter | Qt.AlignRight, label)
            f = text_f_b if (who == "jarvis" and is_active) else text_f
            p.setFont(f)
            fm = QFontMetrics(f)
            shown = fm.elidedText(text, Qt.ElideRight, int(text_w))
            p.setPen(qcolor("#f4f5f7" if is_active else "#8b919a", int((245 if is_active else 215) * fa)))
            p.drawText(QRectF(text_x, ry, text_w, 19), Qt.AlignVCenter | Qt.AlignLeft, shown)

    # ------------------------------------------------------------------ info
    def _paint_info(self, p, x, y, w, h):
        t = time.monotonic() - self._fps_t0
        self._paint_header(p, x, y, w, t)
        # linha divisoria
        p.setPen(QPen(qcolor("#2a2e36", 180), 1))
        p.drawLine(QPointF(x + 22, y + 58), QPointF(x + w - 22, y + 58))

        # titulo / pergunta
        f_q = QFont("Segoe UI Semibold", 8)
        f_q.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
        p.setFont(f_q)
        p.setPen(qcolor("#9aa0aa", 220))
        fm = QFontMetrics(f_q)
        qtext = fm.elidedText((self.info_title or "INFORMAÇÕES").upper(), Qt.ElideRight, int(w - 54))
        p.drawText(QRectF(x + 26, y + 66, w - 52, 16), Qt.AlignVCenter | Qt.AlignLeft, qtext)

        # area de midia: grade holografica (1..4 fotos/videos)
        mx, my, mw, mh = x + 22, y + 88, w - 44, 292
        mrect = QRectF(mx, my, mw, mh)
        p.save()
        clip0 = QPainterPath()
        clip0.addRoundedRect(mrect, 16, 16)
        p.setClipPath(clip0)
        bg = QLinearGradient(mx, my, mx + mw, my + mh)
        bg.setColorAt(0.0, qcolor("#0b1628", 255))
        bg.setColorAt(1.0, qcolor("#040811", 255))
        p.fillRect(mrect, bg)
        n = len(self.media)
        if n == 0:
            self._paint_agent_visual(p, mrect, t, subtitle="Jarvis está com o senhor")
        else:
            gap = 8.0
            if n == 1:
                tiles = [mrect]
            elif n == 2:
                tw = (mw - gap) / 2.0
                tiles = [QRectF(mx, my, tw, mh), QRectF(mx + tw + gap, my, tw, mh)]
            elif n == 3:
                lw = (mw - gap) * 0.56
                rw = mw - gap - lw
                th = (mh - gap) / 2.0
                tiles = [QRectF(mx, my, lw, mh),
                         QRectF(mx + lw + gap, my, rw, th),
                         QRectF(mx + lw + gap, my + th + gap, rw, th)]
            else:
                tw = (mw - gap) / 2.0
                th = (mh - gap) / 2.0
                tiles = [QRectF(mx, my, tw, th), QRectF(mx + tw + gap, my, tw, th),
                         QRectF(mx, my + th + gap, tw, th), QRectF(mx + tw + gap, my + th + gap, tw, th)]
            for idx, trect in enumerate(tiles):
                if idx >= n:
                    break
                item = self.media[idx] if idx < len(self.media) else {}
                kind = item.get("kind", "image")
                yid = youtube_id(item.get("src", ""))
                is_video = (kind == "video")
                img = None
                if idx == self.video_index and self.video_frame is not None:
                    img = self.video_frame
                elif idx in self.media_images:
                    img = self.media_images[idx]
                p.save()
                clipt = QPainterPath()
                clipt.addRoundedRect(trect, 12, 12)
                p.setClipPath(clipt)
                tbg = QLinearGradient(trect.left(), trect.top(), trect.right(), trect.bottom())
                tbg.setColorAt(0.0, qcolor("#0d1b30", 255))
                tbg.setColorAt(1.0, qcolor("#050b14", 255))
                p.fillRect(trect, tbg)
                if img is not None and not img.isNull():
                    contain = ("weather_card" in str(item.get("src", "")))
                    if contain:
                        self._draw_contain(p, img, trect.adjusted(6, 6, -6, -6))
                    else:
                        self._draw_cover(p, img, trect)
                    sc = QLinearGradient(trect.left(), trect.bottom() - 42, trect.left(), trect.bottom())
                    sc.setColorAt(0.0, qcolor("#000000", 0))
                    sc.setColorAt(1.0, qcolor("#000000", 195))
                    p.fillRect(QRectF(trect.left(), trect.bottom() - 42, trect.width(), 42), sc)
                    title = item.get("title") or ""
                    if title:
                        f_t = QFont("Segoe UI Semibold", 8 if n >= 3 else 9)
                        p.setFont(f_t)
                        p.setPen(qcolor("#eef6ff", 240))
                        p.drawText(QRectF(trect.left() + 8, trect.bottom() - 24, trect.width() - 16, 20),
                                   Qt.AlignVCenter | Qt.AlignLeft,
                                   QFontMetrics(f_t).elidedText(title, Qt.ElideRight, int(trect.width() - 16)))
                else:
                    self._paint_orb(p, trect.center().x(), trect.center().y() - 4, 11.0 if n >= 3 else 18.0, t)
                if is_video:
                    bx, by = trect.center().x(), trect.center().y()
                    pr = 19 if n >= 3 else 27
                    p.setPen(Qt.NoPen)
                    p.setBrush(qcolor("#04070d", 170))
                    p.drawEllipse(QPointF(bx, by), pr, pr)
                    p.setPen(QPen(qcolor(LIME_SOFT, 240), 1.4))
                    p.setBrush(qcolor(LIME, 220))
                    tri = QPainterPath()
                    s = 7.5 if n >= 3 else 10.5
                    tri.moveTo(bx - s * 0.6, by - s)
                    tri.lineTo(bx + s, by)
                    tri.lineTo(bx - s * 0.6, by + s)
                    tri.closeSubpath()
                    p.drawPath(tri)
                # scanlines holograficas sutis
                p.setPen(QPen(qcolor(LIME, 18), 1))
                for sy in range(int(trect.top()) + 3, int(trect.bottom()), 5):
                    p.drawLine(QPointF(trect.left(), sy), QPointF(trect.right(), sy))
                p.restore()
                border_col = LIME if (idx == self.video_index and self.video_frame is not None) else "#2f4d70"
                p.setPen(QPen(qcolor(border_col, 175), 1))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(trect, 12, 12)
        p.restore()
        # cantos holograficos
        p.setPen(QPen(qcolor(LIME, 160), 1.7))
        L = 14
        for (bx0, by0, dx, dy) in ((mx, my, 1, 1), (mx + mw, my, -1, 1), (mx, my + mh, 1, -1), (mx + mw, my + mh, -1, -1)):
            p.drawLine(QPointF(bx0, by0), QPointF(bx0 + dx * L, by0))
            p.drawLine(QPointF(bx0, by0), QPointF(bx0, by0 + dy * L))
        # borda da midia
        p.setPen(QPen(qcolor("#2c4666", 200), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(mrect, 16, 16)

        # painel de legenda ao vivo
        cx2, cy2, cw2, ch2 = x + 22, y + 396, w - 44, 140
        crect = QRectF(cx2, cy2, cw2, ch2)
        p.setPen(QPen(qcolor("#2b3038", 190), 1))
        p.setBrush(qcolor("#101218", 235))
        p.drawRoundedRect(crect, 16, 16)

        # linha voce
        f_lab = QFont("Segoe UI", 8)
        f_lab_b = QFont("Segoe UI Semibold", 8)
        f_lab_b.setBold(True)
        p.setFont(f_lab)
        p.setPen(qcolor("#8b919c", 220))
        p.drawText(QRectF(cx2 + 20, cy2 + 12, 46, 20), Qt.AlignVCenter | Qt.AlignRight, "Você")
        f_ut = QFont("Segoe UI", 9)
        p.setFont(f_ut)
        p.setPen(qcolor("#e3e6ea", 225))
        utext = QFontMetrics(f_ut).elidedText(self.cap_user or "", Qt.ElideRight, int(cw2 - 100))
        p.drawText(QRectF(cx2 + 74, cy2 + 12, cw2 - 96, 20), Qt.AlignVCenter | Qt.AlignLeft, utext)
        p.setPen(QPen(qcolor("#262a31", 180), 1))
        p.drawLine(QPointF(cx2 + 20, cy2 + 38), QPointF(cx2 + cw2 - 20, cy2 + 38))

        # linha jarvis ao vivo
        p.setFont(f_lab_b)
        p.setPen(qcolor(LIME, 240))
        p.drawText(QRectF(cx2 + 16, cy2 + 46, 54, 22), Qt.AlignVCenter | Qt.AlignRight, "Jarvis")
        live = self.cap_live or self.cap_jarvis or self.info_text or ""
        f_live = QFont("Segoe UI Semibold", 12)
        f_live.setBold(True)
        p.setFont(f_live)
        p.setPen(qcolor("#f7f8fa", 250))
        trect = QRectF(cx2 + 78, cy2 + 44, cw2 - 100, 54)
        flags = Qt.TextWordWrap | Qt.AlignVCenter | Qt.AlignLeft
        # limita a 2 linhas
        fm_live = QFontMetrics(f_live)
        words = live.split()
        lines, cur = [], ""
        max_w = int(trect.width())
        for wd in words:
            test = (cur + " " + wd).strip()
            if fm_live.horizontalAdvance(test) <= max_w or not cur:
                cur = test
            else:
                lines.append(cur)
                cur = wd
                if len(lines) == 2:
                    break
        if len(lines) < 2 and cur:
            lines.append(cur)
        if len(lines) == 2:
            rest = " ".join(words[sum(len(l.split()) for l in lines[:-1]) + len(lines[-1].split()):])
        if len(lines) >= 2:
            idx_words = 0
            for li in range(len(lines) - 1):
                idx_words += len(lines[li].split())
            lines = lines[:2]
            if idx_words + len(lines[1].split()) < len(words):
                lines[1] = fm_live.elidedText(lines[1] + " " + " ".join(words[idx_words + len(lines[1].split()):]),
                                              Qt.ElideRight, max_w + 20)
        for li, line in enumerate(lines):
            p.drawText(QRectF(trect.x(), trect.y() + 2 + li * 24, trect.width(), 24),
                       Qt.AlignVCenter | Qt.AlignLeft, line)

        # barra de progresso / equalizador
        bar_x, bar_y, bar_w = cx2 + 20, cy2 + ch2 - 20, cw2 - 40
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor("#262a31", 220))
        p.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, 4), 2, 2)
        prog = max(0.0, min(1.0, self.cap_progress))
        if self.state == "speaking" and prog <= 0.001:
            prog = 0.04
        if prog > 0.001:
            pg = QLinearGradient(bar_x, 0, bar_x + bar_w * prog, 0)
            pg.setColorAt(0.0, qcolor(LIME, 160))
            pg.setColorAt(1.0, qcolor(LIME_SOFT, 245))
            p.setBrush(pg)
            p.drawRoundedRect(QRectF(bar_x, bar_y, max(6.0, bar_w * prog), 4), 2, 2)
        # indicador ao vivo
        if self.state == "speaking":
            p.setFont(QFont("Segoe UI Semibold", 7))
            p.setPen(qcolor(LIME, 210))
            p.drawText(QRectF(cx2 + cw2 - 94, cy2 + 12, 76, 20), Qt.AlignVCenter | Qt.AlignRight, "● AO VIVO")

    def _paint_agent_visual(self, p, rect, t, subtitle=""):
        cx, cy = rect.center().x(), rect.center().y() - 8
        # brilho de fundo
        rg = QRadialGradient(QPointF(cx, cy), rect.width() * 0.55)
        rg.setColorAt(0.0, qcolor(LIME, 26))
        rg.setColorAt(0.5, qcolor(LIME, 10))
        rg.setColorAt(1.0, qcolor(LIME, 0))
        p.fillRect(rect, rg)
        # grade de pontos sutil
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor("#3a3f48", 90))
        for gy in range(int(rect.top() + 22), int(rect.bottom() - 10), 26):
            for gx in range(int(rect.left() + 22), int(rect.right() - 10), 26):
                p.drawEllipse(QPointF(gx, gy), 1.0, 1.0)
        # ondas horizontais animadas
        for k in range(3):
            pen = QPen(qcolor(LIME, 26 + k * 10), 1.0)
            p.setPen(pen)
            path = QPainterPath()
            base_y = cy + 42 + k * 10
            for i in range(0, 60):
                fx = rect.left() + 40 + i * (rect.width() - 80) / 59.0
                fy = base_y + math.sin(i * 0.35 + t * 1.6 + k * 1.2) * 4.0
                if i == 0:
                    path.moveTo(fx, fy)
                else:
                    path.lineTo(fx, fy)
            p.drawPath(path)
        # orb central grande
        self._paint_orb(p, cx, cy, 34.0, t)
        if subtitle:
            f = QFont("Segoe UI", 9)
            p.setFont(f)
            p.setPen(qcolor("#a7adb7", 225))
            p.drawText(QRectF(rect.left(), rect.bottom() - 46, rect.width(), 24), Qt.AlignCenter, subtitle)

    def _draw_cover(self, p, img, target):
        iw, ih = img.width(), img.height()
        if iw <= 0 or ih <= 0:
            return
        tr = target.width() / max(1.0, target.height())
        ir = iw / float(ih)
        if ir > tr:
            sw = ih * tr
            sx = (iw - sw) / 2.0
            sy = 0.0
            sh = float(ih)
        else:
            sh = iw / tr
            sy = (ih - sh) / 2.0
            sx = 0.0
            sw = float(iw)
        p.drawImage(target, img, QRectF(sx, sy, sw, sh))

    def _draw_contain(self, p, img, target):
        iw, ih = img.width(), img.height()
        if iw <= 0 or ih <= 0:
            return
        scale = min(target.width() / float(iw), target.height() / float(ih))
        dw, dh = iw * scale, ih * scale
        dx = target.left() + (target.width() - dw) / 2.0
        dy = target.top() + (target.height() - dh) / 2.0
        p.drawImage(QRectF(dx, dy, dw, dh), img)


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    w = Overlay()
    sys.exit(app.exec())


if __name__ == "__main__":
    try:
        main()
    except Exception:
        olog("Overlay crash: %s" % traceback.format_exc().replace("\n", " | "))
        raise
