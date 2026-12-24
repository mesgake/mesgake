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

W, H = 920, 700
CARD_RECT = ((W - 580) // 2, 0, 580, 176)
EXP_RECT = ((W - 780) // 2, 0, 780, 560)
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
    from PySide6.QtGui import (QPainter, QColor, QFont, QFontMetrics, QPen, QPainterPath, QBrush,
                               QLinearGradient, QRadialGradient, QConicalGradient, QImage)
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
    """Botao flutuante INTERROMPER em vidro liquido (mesmo estilo do Dynamic Island)."""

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
        self.setFixedSize(144, 40)

    def set_discreet(self, on):
        on = bool(on)
        if on == self.discreet:
            return
        self.discreet = on
        self.setFixedSize(116, 30) if on else self.setFixedSize(144, 40)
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
        t = time.monotonic()
        d = self.discreet
        w, h = self.width(), self.height()
        m = 5.0
        body = QRectF(m, m + (0 if not d else 1), w - 2 * m, h - 2 * m - (0 if not d else 2))
        rad = body.height() / 2.0
        pink = "#ff6487"
        a = 1.0 if not d else 0.78
        # halo suave (mais forte no hover)
        halo = 0.42 + (0.30 if self.hover else 0.0) + (0.18 if self.pressed else 0.0)
        for ew, al in ((4.0, 26), (2.0, 46), (1.0, 24)):
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(qcolor(pink, int(al * a * (1.0 + halo))), ew))
            p.drawRoundedRect(body.adjusted(-ew * 0.35, -ew * 0.35, ew * 0.35, ew * 0.35), rad, rad)
        # corpo de vidro escuro
        if self.pressed:
            p.setBrush(qcolor(LIME_SOFT, 248))
        else:
            g = QLinearGradient(body.x(), body.y(), body.x(), body.bottom())
            g.setColorAt(0.0, qcolor("#161b2e" if self.hover else "#0d1324", int((250 if self.hover else 236) * a)))
            g.setColorAt(0.55, qcolor("#0b0e1c" if self.hover else "#070b16", int((250 if self.hover else 232) * a)))
            g.setColorAt(1.0, qcolor("#170d18" if self.hover else "#0b0710", int((250 if self.hover else 224) * a)))
            p.setBrush(g)
        if self.pressed:
            pen = QPen(qcolor("#ffffff", 220), 1.0)
        else:
            bg = QLinearGradient(body.x(), body.y(), body.right(), body.bottom())
            bg.setColorAt(0.0, qcolor(pink, int((245 if self.hover else (130 if d else 190)) * a)))
            bg.setColorAt(0.5, qcolor("#ffd0dc", int((235 if self.hover else 80) * a)))
            bg.setColorAt(1.0, qcolor(LIME, int((235 if self.hover else (100 if d else 165)) * a)))
            pen = QPen(QBrush(bg), 1.15)
        p.setPen(pen)
        p.drawRoundedRect(body, rad, rad)
        # linhas de vidro (topo)
        if not self.pressed:
            p.setPen(QPen(qcolor("#ffffff", int((42 if self.hover else 20) * a)), 1.0))
            p.drawLine(QPointF(body.x() + rad, body.y() + 1.2), QPointF(body.right() - rad, body.y() + 1.2))
        # icone: bolinha de stop com brilho
        ix, iy = body.x() + (13 if not d else 12), body.center().y()
        isz = 7.5 if not d else 6.0
        if not self.pressed:
            gg = QRadialGradient(QPointF(ix, iy), isz * 2.2)
            gg.setColorAt(0.0, qcolor(pink, int((150 if self.hover else 80) * a)))
            gg.setColorAt(1.0, qcolor(pink, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(gg)
            p.drawEllipse(QPointF(ix, iy), isz * 2.2, isz * 2.2)
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor("#041018" if self.pressed else (LIME_SOFT if self.hover else pink), int(245 * a)))
        p.drawRoundedRect(QRectF(ix - isz / 2.0, iy - isz / 2.0, isz, isz), 2.3, 2.3)
        # texto
        f = QFont("Segoe UI Semibold", 8 if not d else 7)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 0.3)
        p.setFont(f)
        if self.pressed:
            p.setPen(qcolor("#031019", 245))
        else:
            p.setPen(qcolor("#f7fbff", int((248 if self.hover else (150 if d else 226)) * a)))
        tx = body.x() + (22 if not d else 20)
        p.drawText(QRectF(tx, body.y(), body.width() - (tx - body.x()) - 6, body.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, "Interromper")
        p.end()


class StopListenButton(QWidget):
    """Botao PARAR dentro da pill de escuta, em vidro liquido."""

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
        self.setFixedSize(86, 34)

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
        w, h = self.width(), self.height()
        body = QRectF(5.0, 4.0, w - 10.0, h - 8.0)
        rad = body.height() / 2.0
        if self.hover:
            for ew, al in ((4.0, 34), (2.0, 52)):
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(qcolor(LIME_SOFT, al), ew))
                p.drawRoundedRect(body.adjusted(-ew * 0.35, -ew * 0.35, ew * 0.35, ew * 0.35), rad, rad)
        if self.pressed:
            p.setBrush(qcolor(LIME_SOFT, 245))
            p.setPen(QPen(qcolor("#ffffff", 220), 1.0))
        else:
            g = QLinearGradient(body.x(), body.y(), body.x(), body.bottom())
            g.setColorAt(0.0, qcolor("#121c30" if self.hover else "#0b1322", 235 if self.hover else 175))
            g.setColorAt(1.0, qcolor("#060b14", 245 if self.hover else 200))
            p.setBrush(g)
            bg = QLinearGradient(body.x(), body.y(), body.right(), body.bottom())
            bg.setColorAt(0.0, qcolor(LIME, 215 if self.hover else 115))
            bg.setColorAt(1.0, qcolor("#a78bfa", 205 if self.hover else 95))
            p.setPen(QPen(QBrush(bg), 1.0))
        p.drawRoundedRect(body, rad, rad)
        # icone de bloquinho de stop (quadradinho) + texto
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor("#041018" if self.pressed else (LIME_SOFT if self.hover else LIME), 238))
        p.drawRoundedRect(QRectF(body.x() + 13, body.center().y() - 3.2, 6.4, 6.4), 1.8, 1.8)
        f = QFont("Segoe UI Semibold", 7.5)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 0.4)
        p.setFont(f)
        p.setPen(qcolor("#031019", 245) if self.pressed else qcolor("#eef7ff", 245 if self.hover else 210))
        p.drawText(QRectF(body.x() + 25, body.y(), body.width() - 25, body.height()), Qt.AlignVCenter | Qt.AlignLeft, "Parar")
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
        self.info_kind = ""
        self.info_source = ""
        self.info_headline = ""
        self.info_index = 0
        self.info_total = 0
        self.info_services = {}
        self.info_anim_t0 = -10.0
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

        # --- Dynamic Island (morfose liquida / animacoes ao vivo ~60 fps) ---
        self._i_w = 430.0
        self._i_wv = 0.0
        self._i_h = 58.0
        self._i_hv = 0.0
        self._media_cycle = 0.0
        self._media_idx = 0
        self._media_prev = None
        self._media_fade = 1.0
        self._cap_seen = ""
        self._cap_t = 0.0
        self._level_smooth = 0.0

        # HUD de volume por aplicativo (Spotify etc.)
        self.vol_app = "Spotify"
        self.vol_target = 1.0
        self.vol_disp = 1.0
        self.vol_muted = False
        self.vol_show_until = 0.0
        self.vol_anim = 0.0
        self.vol_spawn = -10.0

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
        self.info_kind = ""
        self.info_source = ""
        self.info_headline = ""
        self.info_index = 0
        self.info_total = 0
        self.info_services = {}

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
            self.info_kind = str(msg.get("kind", "") or "")
            self.info_source = str(msg.get("source", "") or "")
            self.info_headline = str(msg.get("headline", "") or "")
            self.info_services = msg.get("services") if isinstance(msg.get("services"), dict) else {}
            try:
                self.info_index = int(msg.get("index") or 0)
            except Exception:
                self.info_index = 0
            try:
                self.info_total = int(msg.get("total") or 0)
            except Exception:
                self.info_total = 0
            self.info_anim_t0 = now - self._fps_t0
            self._media_cycle = 0.0
            self._media_idx = 0
            self._media_fade = 1.0
            self._media_prev = None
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
        elif t == "vol":
            self.vol_app = str(msg.get("app") or "Spotify").strip() or "Spotify"
            try:
                self.vol_target = max(0.0, min(1.0, float(msg.get("level", 0.0))))
            except Exception:
                self.vol_target = 0.0
            self.vol_muted = bool(msg.get("muted", False))
            self.vol_show_until = now + 3.6
            self.vol_spawn = now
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
        dt = min(0.05, max(0.0, now - self._last_tick))
        self._last_tick = now

        # linha de voz a 25 Hz, desenho a 60 fps (PreciseTimer)
        self._lvl_acc += dt
        while self.pending and (self._lvl_acc >= 0.040 or len(self.pending) >= 4):
            if len(self.pending) < 4:
                self._lvl_acc -= 0.040
            if not self.consume_level():
                break
            if self._lvl_acc < 0.040 and len(self.pending) < 4:
                break
        if self._lvl_acc > 0.12:
            self._lvl_acc = 0.0

        # morfose info
        mt = 1.0 if self.info_mode else 0.0
        speed = 4.6
        if self.mode_anim < mt:
            self.mode_anim = min(mt, self.mode_anim + speed * dt)
        elif self.mode_anim > mt:
            self.mode_anim = max(mt, self.mode_anim - speed * dt)

        # recolhe sozinho
        linger = 6.5 if self.info_mode else 1.6
        if self.expanded and not self.sticky and (now - self.last_activity) > linger:
            self.expanded = False
            self.pending.clear()
        target = 1.0 if self.expanded else 0.0
        aspeed = 6.5 if target > self.anim else 5.5
        if self.anim < target:
            self.anim = min(target, self.anim + aspeed * dt)
        elif self.anim > target:
            self.anim = max(target, self.anim - aspeed * dt)

        if self.user_level > 0.0:
            self.user_level = max(0.0, self.user_level - dt * 1.15)
        ttarget = 1.0 if self.thinking_show else 0.0
        tspeed = 9.0 if ttarget > self.thinking_anim else 7.0
        if self.thinking_anim < ttarget:
            self.thinking_anim = min(ttarget, self.thinking_anim + tspeed * dt)
        elif self.thinking_anim > ttarget:
            self.thinking_anim = max(ttarget, self.thinking_anim - tspeed * dt)
        want_listen = self.listen_show or (now < self.listen_linger_until)
        ltarget = 1.0 if want_listen else 0.0
        lspeed = 9.0 if ltarget > self.listen_anim else 7.0
        if self.listen_anim < ltarget:
            self.listen_anim = min(ltarget, self.listen_anim + lspeed * dt)
        elif self.listen_anim > ltarget:
            self.listen_anim = max(ltarget, self.listen_anim - lspeed * dt)

        # HUD de volume do app: aparece, o nivel desliza suave e some sozinho
        vtarget = 1.0 if now < self.vol_show_until else 0.0
        vspeed = 8.5 if vtarget > self.vol_anim else 5.0
        if self.vol_anim < vtarget:
            self.vol_anim = min(vtarget, self.vol_anim + vspeed * dt)
        elif self.vol_anim > vtarget:
            self.vol_anim = max(vtarget, self.vol_anim - vspeed * dt)
        self.vol_disp += (self.vol_target - self.vol_disp) * min(1.0, dt * 7.5)

        visible = (self.expanded or self.anim > 0.001 or self.listen_anim > 0.001
                   or want_listen or self.thinking_anim > 0.001 or self.thinking_show
                   or self.vol_anim > 0.001)

        # ---- alvo da pildora/card (Dynamic Island) ----
        if self.anim > 0.01:
            if self.info_mode:
                tw, th = 860.0, (520.0 if (self.media or self.info_kind in ("news", "messages")) else 356.0)
            else:
                tw, th = 680.0, 176.0
        elif self.thinking_anim > 0.01:
            tw, th = 244.0, 58.0
        elif self.listen_anim > 0.01:
            tw, th = 470.0, 58.0
        else:
            tw, th = 430.0, 58.0
        k, damp = 230.0, 23.0
        self._i_wv += ((tw - self._i_w) * k - self._i_wv * damp) * dt
        self._i_w += self._i_wv * dt
        self._i_hv += ((th - self._i_h) * k - self._i_hv * damp) * dt
        self._i_h += self._i_hv * dt
        self._i_w = max(150.0, min(float(W) - 14.0, self._i_w))
        self._i_h = max(48.0, min(float(H) - 12.0, self._i_h))

        # carrossel de midia na info (troca a cada ~4.6 s com crossfade suave)
        if self.info_mode and self.media_images:
            self._media_cycle += dt
            keys = sorted(self.media_images.keys())
            if self._media_idx not in self.media_images:
                self._media_idx = keys[0]
                self._media_fade = 1.0
            if len(keys) > 1 and self._media_cycle >= 4.6:
                self._media_cycle = 0.0
                try:
                    pos = keys.index(self._media_idx)
                except ValueError:
                    pos = 0
                self._media_prev = self.media_images.get(self._media_idx)
                self._media_idx = keys[(pos + 1) % len(keys)]
                self._media_fade = 0.0
            if self._media_fade < 1.0:
                self._media_fade = min(1.0, self._media_fade + dt / 0.55)

        cap_now = self.cap_live or self.cap_jarvis or ""
        if cap_now != self._cap_seen:
            self._cap_seen = cap_now
            self._cap_t = now
        self._level_smooth = max(self.last_level, self._level_smooth * 0.86)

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

        # 60 fps quando visivel; ~10 fps oculto (quase 0% CPU)
        interval_ms = 16 if visible else 96
        if interval_ms != self._timer_interval:
            self._timer_interval = interval_ms
            self.timer.setInterval(interval_ms)

        rx, ry, rw, rh, rr = self._island_rect()

        # botao INTERROMPER: embaixo do card (falando) ou discretinho abaixo da capsula (pensando)
        self.btn_stop.set_discreet(self.state == "thinking")
        if self.state not in ("speaking", "thinking") and self.btn_stop.clicked:
            self.btn_stop.clicked = False
        if self.state in ("speaking", "thinking") and visible and not self.btn_stop.clicked:
            gx = int(self.x() + rx + (rw - self.btn_stop.width()) / 2.0)
            gy = int(self.y() + ry + rh + 6)
            if self.btn_stop.pos().x() != gx or self.btn_stop.pos().y() != gy:
                self.btn_stop.move(gx, gy)
            if not self.btn_stop.isVisible():
                self.btn_stop.show()
            self.btn_stop.raise_()
        else:
            if self.btn_stop.isVisible() and not self.btn_stop.pressed:
                self.btn_stop.hide()

        # botao PARAR dentro da pill de escuta (direita)
        listening = (self.listen_show and self.state in ("wake", "recording", "follow")
                     and self.listen_anim > 0.72 and self.anim < 0.05)
        if not listening and not self.btn_listen.pressed:
            self.btn_listen.clicked = False
        if listening and not self.btn_listen.clicked:
            gx = int(self.x() + rx + rw - self.btn_listen.width() - 14)
            gy = int(self.y() + ry + (rh - self.btn_listen.height()) / 2.0)
            if self.btn_listen.pos().x() != gx or self.btn_listen.pos().y() != gy:
                self.btn_listen.move(gx, gy)
            if not self.btn_listen.isVisible():
                self.btn_listen.show()
            self.btn_listen.raise_()
        else:
            if self.btn_listen.isVisible() and not self.btn_listen.pressed:
                self.btn_listen.hide()

    def _island_rect(self):
        w = max(120.0, min(float(W) - 12.0, self._i_w))
        h = max(48.0, min(float(H) - 10.0, self._i_h))
        x = (W - w) / 2.0
        y = 4.0
        r = min(h / 2.0, 30.0)
        return x, y, w, h, r

    def _mouse_over_listen_bar(self):
        """O PARAR so aparece com o mouse sobre a pill (evita cancelar a escuta por clique acidental)."""
        from PySide6.QtGui import QCursor
        if not self.underMouse():
            return False
        rx, ry, rw, rh, _rr = self._island_rect()
        pos = self.mapFromGlobal(QCursor.pos())
        return rx <= pos.x() <= rx + rw and ry <= pos.y() <= ry + rh

    def _cancel_listen_ui(self):
        """Feedback imediato ao clicar em PARAR: recolhe a barrinha sem esperar o jarvis."""
        self.listen_show = False
        self.listen_linger_until = 0.0
        if self.anim <= 0.001:
            self.update()

    # ------------------------------------------------------------------ desenho
    def paintEvent(self, event):
        if (self.anim <= 0.001 and self.thinking_anim <= 0.001 and self.listen_anim <= 0.001
                and self.vol_anim <= 0.001):
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        t = time.monotonic() - self._fps_t0
        x, y, w, h, r = self._island_rect()
        rect = QRectF(x, y, w, h)
        if self.anim > 0.01 and self.anim >= max(self.thinking_anim, self.listen_anim):
            a = max(0.0, min(1.0, self.anim * 1.15))
            if self.info_mode:
                self._paint_island_info(p, rect, t, a)
            else:
                self._paint_island_speaking(p, rect, t, a)
        elif self.thinking_anim > 0.01:
            self._paint_island_thinking(p, rect, t, max(0.0, min(1.0, self.thinking_anim * 1.15)))
        elif self.listen_anim > 0.01:
            self._paint_island_listen(p, rect, t, max(0.0, min(1.0, self.listen_anim * 1.15)))
        elif self.vol_anim > 0.001:
            self._paint_volume_hud(p, t, max(0.0, min(1.0, self.vol_anim)))
        p.end()

    # ================================================================== Dynamic Island
    def _paint_volume_hud(self, p, t, a):
        """HUD de vidro do volume SO do app (ex.: Spotify): icone, barra que desliza e porcentagem."""
        e = ease_out_cubic(max(0.0, min(1.0, a)))
        w, h = 480.0, 58.0
        x = (W - w) / 2.0
        y = 4.0 - (1.0 - e) * 8.0
        rect = QRectF(x, y, w, h)
        self._island_shell(p, rect, t, e, "vol")
        p.setOpacity(e)
        muted = bool(self.vol_muted)
        disp = max(0.0, min(1.0, float(self.vol_disp)))
        pct = int(round(disp * 100.0))
        # esfera do app (verde Spotify) com nota musical desenhada
        cx, cy, rr = x + 34.0, y + 29.0, 15.5
        icon_col = "#5b6b66" if muted else "#1ed760"
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(icon_col, 245))
        p.drawEllipse(QPointF(cx, cy), rr, rr)
        # pulso de entrada ao redor do icone
        age = t - (self.vol_spawn - self._fps_t0)
        if 0.0 <= age < 0.65:
            k = age / 0.65
            pen = QPen(qcolor("#1ed760", int(150 * (1.0 - k) * e)), 2.0)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), rr + 2.0 + k * 18.0, rr + 2.0 + k * 18.0)
        # nota musical branca
        p.setPen(qcolor("#f4fff8", 250 if not muted else 150))
        f_note = QFont("Segoe UI Symbol", 15)
        f_note.setBold(True)
        p.setFont(f_note)
        p.drawText(QRectF(cx - 13, cy - 15, 26, 30), Qt.AlignCenter, "\u266b")
        # nome do app + subtitulo
        f_app = QFont("Segoe UI Semibold", 11)
        p.setFont(f_app)
        p.setPen(qcolor("#f4f9ff", int(242 * e)))
        p.drawText(QRectF(x + 58, y + 9, w - 150, 20), Qt.AlignVCenter | Qt.AlignLeft, self.vol_app[:24])
        f_sub = QFont("Segoe UI Semibold", 7)
        f_sub.setLetterSpacing(QFont.AbsoluteSpacing, 1.5)
        p.setFont(f_sub)
        p.setPen(qcolor("#ff8fa3" if muted else LIME_SOFT, int((225 if muted else 170) * e)))
        p.drawText(QRectF(x + 59, y + 27, w - 170, 14), Qt.AlignVCenter | Qt.AlignLeft,
                   "NO MUDO" if muted else "VOLUME DO APP")
        # barra de volume
        bx, by, bw, bh = x + 58.0, y + 39.0, w - 58.0 - 112.0, 7.0
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor("#ffffff", int(30 * e)))
        p.drawRoundedRect(QRectF(bx, by, bw, bh), 3.5, 3.5)
        fill_w = max(0.0, min(bw, bw * disp))
        if fill_w > 0.5:
            g = QLinearGradient(bx, 0, bx + max(8.0, fill_w), 0)
            if muted:
                g.setColorAt(0.0, qcolor("#7b8798", int(210 * e)))
                g.setColorAt(1.0, qcolor("#aab3c5", int(210 * e)))
            else:
                g.setColorAt(0.0, qcolor("#1ed760", int(245 * e)))
                g.setColorAt(0.55, qcolor("#5fe3b0", int(245 * e)))
                g.setColorAt(1.0, qcolor(LIME_SOFT, int(250 * e)))
            p.setBrush(g)
            p.drawRoundedRect(QRectF(bx, by, fill_w, bh), 3.5, 3.5)
            # knob (bolinha) na ponta da barra
            if not muted:
                kx = bx + fill_w
                p.setBrush(qcolor("#f6fffb", int(245 * e)))
                p.setPen(QPen(qcolor("#1ed760", int(235 * e)), 1.6))
                p.drawEllipse(QPointF(kx, by + bh / 2.0), 5.0, 5.0)
            else:
                # tracinho de mudo no meio da barra
                p.setPen(QPen(qcolor("#ffffff", int(160 * e)), 1.6))
                p.drawLine(QPointF(bx + bw * 0.5 - 4, by + bh / 2.0), QPointF(bx + bw * 0.5 + 4, by + bh / 2.0))
        # porcentagem (ou MUDO) a direita
        if muted:
            f_pct = QFont("Segoe UI Semibold", 10)
            f_pct.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
            p.setFont(f_pct)
            p.setPen(qcolor("#aab3c5", int(235 * e)))
            p.drawText(QRectF(x + w - 104, y + 31, 84, 24), Qt.AlignVCenter | Qt.AlignRight, "MUDO")
        else:
            f_pct = QFont("Segoe UI Semibold", 16)
            p.setFont(f_pct)
            p.setPen(qcolor("#f4f9ff", int(242 * e)))
            p.drawText(QRectF(x + w - 104, y + 29, 84, 26), Qt.AlignVCenter | Qt.AlignRight, "%d%%" % pct)
        p.setOpacity(1.0)

    def _wrap_lines(self, text, font, max_w, max_lines):
        fm = QFontMetrics(font)
        words = str(text or "").split()
        lines, cur = [], ""
        i = 0
        while i < len(words):
            w0 = words[i]
            test = (cur + " " + w0).strip()
            if fm.horizontalAdvance(test) <= max_w:
                cur = test
                i += 1
                continue
            if cur:
                lines.append(cur)
                cur = ""
                if len(lines) >= max_lines:
                    break
                continue
            # palavra sozinha maior que a linha: corta na força
            cut = w0
            while len(cut) > 1 and fm.horizontalAdvance(cut + "…") > max_w:
                cut = cut[:-1]
            lines.append(cut + ("…" if len(cut) < len(w0) else ""))
            i += 1
            if len(lines) >= max_lines:
                break
        if cur:
            if len(lines) < max_lines:
                lines.append(cur)
            else:
                lines[-1] = fm.elidedText(lines[-1] + " " + cur, Qt.ElideRight, max_w)
        if len(lines) == max_lines and i < len(words):
            lines[-1] = fm.elidedText(lines[-1] + " …", Qt.ElideRight, max_w)
        return lines[:max_lines]

    def _island_shell(self, p, rect, t, a, mode="speak"):
        x, y, w, h, r = rect.x(), rect.y(), rect.width(), rect.height(), min(rect.height() / 2.0, 30.0)
        rr = QRectF(x, y, w, h)
        # halos externos (profundidade)
        p.setBrush(Qt.NoBrush)
        glow = [(10, 7), (6, 11), (3, 17), (1.5, 26)]
        for ew, al in glow:
            p.setPen(QPen(qcolor(LIME, int(al * a)), ew))
            p.drawRoundedRect(rr.adjusted(-ew, -ew, ew, ew), min(r + ew, h / 2.0 + ew), min(r + ew, h / 2.0 + ew))
        # corpo de vidro escuro
        grad = QLinearGradient(x, y, x, y + h)
        grad.setColorAt(0.0, qcolor("#10182b", 250))
        grad.setColorAt(0.48, qcolor("#070c18", 252))
        grad.setColorAt(1.0, qcolor("#02040a", 252))
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(rr, r, r)

        # conteudo interno com clip
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(rr, r, r)
        p.setClipPath(clip)
        # aurora liquida (blobs coloridos se movendo)
        blobs = ((LIME, 0.23, 0.62, 0.0, 72), ("#8b5cf6", 0.31, 0.60, 2.1, 58),
                 ("#ff5fa2", 0.19, 0.52, 4.2, 40), ("#22d3ee", 0.17, 0.48, 5.7, 34))
        for col, sp, radf, ph, al in blobs:
            cx = x + w * (0.5 + 0.36 * math.sin(t * sp + ph))
            cy = y + h * (0.5 + 0.34 * math.cos(t * sp * 0.83 + ph * 1.4))
            rad = max(w, h) * radf * (0.88 + 0.12 * math.sin(t * 0.37 + ph))
            g = QRadialGradient(QPointF(cx, cy), max(20.0, rad))
            g.setColorAt(0.0, qcolor(col, int(al * a)))
            g.setColorAt(0.45, qcolor(col, int(al * 0.38 * a)))
            g.setColorAt(1.0, qcolor(col, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawRect(rr)
        # micro particulas flutuantes
        for i in range(20):
            px = x + ((i * 73.17 + t * (5.0 + (i % 5) * 2.2)) % max(1.0, w))
            py = y + (0.5 + 0.5 * math.sin(t * (0.45 + (i % 4) * 0.11) + i * 1.9)) * max(1.0, h - 12) + 6
            al = int((16 + 26 * (0.5 + 0.5 * math.sin(t * 1.4 + i * 0.9))) * a)
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor(LIME_SOFT, al))
            p.drawEllipse(QPointF(px, py), 1.1, 1.1)
        # brilho de vidro no topo
        hl = QLinearGradient(x, y, x, y + min(h * 0.55, 70))
        hl.setColorAt(0.0, qcolor("#ffffff", int(26 * a)))
        hl.setColorAt(1.0, qcolor("#ffffff", 0))
        p.setPen(Qt.NoPen)
        p.setBrush(hl)
        p.drawRoundedRect(QRectF(x + 1, y + 1, w - 2, min(h * 0.55, 70)), r, r)
        p.restore()

        # borda viva conica girando
        cone = QConicalGradient(QPointF(x + w / 2.0, y + h / 2.0), (t * 46.0) % 360.0)
        cone.setColorAt(0.0, qcolor(LIME, int(205 * a)))
        cone.setColorAt(0.16, qcolor("#ffffff", int(88 * a)))
        cone.setColorAt(0.34, qcolor("#8b5cf6", int(150 * a)))
        cone.setColorAt(0.52, qcolor(LIME, int(42 * a)))
        cone.setColorAt(0.74, qcolor("#ff5fa2", int(112 * a)))
        cone.setColorAt(1.0, qcolor(LIME, int(205 * a)))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QBrush(cone), 1.5))
        p.drawRoundedRect(rr.adjusted(0.7, 0.7, -0.7, -0.7), max(2.0, r - 0.7), max(2.0, r - 0.7))
        # linha de luz superior
        p.setPen(QPen(qcolor("#ffffff", int(38 * a)), 1.0))
        p.drawLine(QPointF(x + r, y + 1.4), QPointF(x + w - r, y + 1.4))

    def _levels(self, n, t, energy=1.0):
        vals = []
        hv = [v for v, _w in list(self.hist)[-max(12, n * 2):]]
        lvl = max(self.last_level, self._level_smooth)
        for i in range(n):
            base = 0.0
            if hv:
                base = hv[min(len(hv) - 1, int(i * len(hv) / float(n)))]
            wave = 0.5 + 0.5 * math.sin(t * 7.0 - i * 0.62)
            wave2 = 0.5 + 0.5 * math.sin(t * 3.1 + i * 0.33)
            v = max(0.06, min(1.0, (base * 0.72 + lvl * 0.38 + 0.16 * wave + 0.06 * wave2) * energy))
            vals.append(v)
        return vals

    def _draw_eq(self, p, x, y, w, h, vals, a, glow=True):
        n = len(vals)
        if n <= 0:
            return
        bw = max(2.4, min(4.4, w / float(n) * 0.55))
        gap = (w - n * bw) / float(max(1, n - 1)) if n > 1 else 0.0
        yc = y + h / 2.0
        for i, v in enumerate(vals):
            bh = max(2.4, (h * 0.5) * (v ** 0.85))
            bx = x + i * (bw + gap) + bw / 2.0
            col = LIME if i % 4 else "#a78bfa"
            if glow:
                pen = QPen(qcolor(col, int(46 * a)), bw + 4.0)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.drawLine(QPointF(bx, yc - bh), QPointF(bx, yc + bh))
            pen = QPen(qcolor(col, int(238 * a)), bw)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(bx, yc - bh), QPointF(bx, yc + bh))

    def _draw_orb_avatar(self, p, cx, cy, rr, t, a, energy=0.6):
        p.setPen(Qt.NoPen)
        for k, (f, al) in enumerate(((2.2, 16), (1.55, 30), (1.18, 55))):
            g = QRadialGradient(QPointF(cx, cy), rr * f)
            g.setColorAt(0.0, qcolor(LIME, int(al * a)))
            g.setColorAt(0.55, qcolor(LIME, int(al * 0.35 * a)))
            g.setColorAt(1.0, qcolor(LIME, 0))
            p.setBrush(g)
            p.drawEllipse(QPointF(cx, cy), rr * f, rr * f)
        # anel giratorio
        for k, (rad, span, spd, col, al) in enumerate(((1.18, 120, 65, LIME, 220), (1.18, 58, -42, "#a78bfa", 190),
                                                        (1.42, 40, 95, "#ffffff", 110))):
            pen = QPen(qcolor(col, int(al * a)), max(1.4, rr * 0.09))
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            ang = (t * spd + k * 130) % 360.0
            p.drawArc(QRectF(cx - rr * rad, cy - rr * rad, rr * rad * 2, rr * rad * 2), int(ang * 16), int(span * 16))
        # nucleo de vidro
        g = QRadialGradient(QPointF(cx - rr * 0.25, cy - rr * 0.3), rr * 1.4)
        g.setColorAt(0.0, qcolor(LIME_SOFT, int(245 * a)))
        g.setColorAt(0.45, qcolor(LIME, int(210 * a)))
        g.setColorAt(1.0, qcolor("#0b2740", int(245 * a)))
        p.setPen(QPen(qcolor(LIME_SOFT, int(120 * a)), 1.0))
        p.setBrush(g)
        p.drawEllipse(QPointF(cx, cy), rr * 0.78, rr * 0.78)
        # pulso interno
        pu = 0.5 + 0.5 * math.sin(t * 3.8)
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor("#ffffff", int((120 + 90 * pu) * a)))
        p.drawEllipse(QPointF(cx - rr * 0.18, cy - rr * 0.2), rr * (0.18 + 0.04 * pu), rr * (0.18 + 0.04 * pu))

    def _paint_island_listen(self, p, rect, t, a):
        self._island_shell(p, rect, t, a, "listen")
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        cy = y + h / 2.0
        p.setOpacity(a)
        self._draw_orb_avatar(p, x + 36, cy, 14.5, t, a, self.user_level)
        state = self.state if self.state in ("wake", "recording", "follow") else "listening"
        label = {"wake": "Estou ouvindo, chefe", "recording": "Pode falar, chefe",
                 "follow": "Pode continuar, chefe"}.get(state, "Ouvindo...")
        f0 = QFont("Segoe UI Semibold", 8)
        f0.setLetterSpacing(QFont.AbsoluteSpacing, 2.3)
        p.setFont(f0)
        p.setPen(qcolor(LIME_SOFT, int(180 * a)))
        p.drawText(QRectF(x + 62, y + 10, w - 180, 14), Qt.AlignVCenter | Qt.AlignLeft, "J.A.R.V.I.S")
        f1 = QFont("Segoe UI Semibold", 11)
        p.setFont(f1)
        p.setPen(qcolor("#f2f8ff", int(245 * a)))
        p.drawText(QRectF(x + 62, y + 24, w - 186, 24), Qt.AlignVCenter | Qt.AlignLeft, label)
        # mini equalizador do microfone (reage a voz do usuario)
        eq_w = 96.0
        eq_x = x + w - 132.0 - eq_w
        vals = []
        for i in range(14):
            lvl = min(1.0, 0.10 + self.user_level * 1.6)
            wob = 0.5 + 0.5 * math.sin(t * 9.0 + i * 0.85)
            vals.append(max(0.06, min(1.0, lvl * (0.45 + 0.55 * wob))))
        self._draw_eq(p, eq_x, cy - 13, eq_w, 26, vals, a)
        # brilho varredura
        sx = x + ((t * 90.0) % (w + 160)) - 80
        sweep = QLinearGradient(sx, y, sx + 80, y)
        sweep.setColorAt(0.0, qcolor("#ffffff", 0))
        sweep.setColorAt(0.5, qcolor("#ffffff", int(12 * a)))
        sweep.setColorAt(1.0, qcolor("#ffffff", 0))
        p.setPen(Qt.NoPen)
        p.setBrush(sweep)
        path = QPainterPath()
        path.addRoundedRect(rect, min(h / 2.0, 30), min(h / 2.0, 30))
        p.setClipPath(path)
        p.drawRect(QRectF(x, y, w, h))
        p.setClipping(False)
        p.setOpacity(1.0)

    def _paint_island_thinking(self, p, rect, t, a):
        self._island_shell(p, rect, t, a, "think")
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        cy = y + h / 2.0
        cy2 = y + h / 2.0
        p.setOpacity(a)
        # anel giratorio + tres pontos liquidos
        rad = 14.0
        cx = x + 36
        for k, (rr, span, spd, col) in enumerate(((1.2, 120, 95, LIME), (1.2, 55, -65, "#a78bfa"))):
            pen = QPen(qcolor(col, int(205 * a)), 2.0)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            ang = (t * spd + k * 140) % 360.0
            p.drawArc(QRectF(cx - rad * rr, cy2 - rad * rr, rad * rr * 2, rad * rr * 2), int(ang * 16), int(span * 16))
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(LIME_SOFT, int(230 * a)))
        p.drawEllipse(QPointF(cx, cy2), 4.2, 4.2)
        for i in range(3):
            ph = t * 5.4 - i * 0.9
            pu = 0.5 + 0.5 * math.sin(ph)
            dx = x + 76 + i * 17
            dy = cy + math.sin(ph * 1.15) * 4.2 - 1.5
            rg = 3.2 + 1.7 * pu
            glow = QRadialGradient(QPointF(dx, dy), rg * 3.0)
            glow.setColorAt(0.0, qcolor(LIME_SOFT, int(70 * pu * a)))
            glow.setColorAt(1.0, qcolor(LIME, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(dx, dy), rg * 3.0, rg * 3.0)
            p.setBrush(qcolor(LIME_SOFT if i == 1 else LIME, int((120 + 130 * pu) * a)))
            p.drawEllipse(QPointF(dx, dy), rg, rg)
        # texto discreto
        f = QFont("Segoe UI Semibold", 8)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 1.7)
        p.setFont(f)
        p.setPen(qcolor(LIME_SOFT, int(150 * a)))
        p.drawText(QRectF(x + 134, y, w - 148, h), Qt.AlignVCenter | Qt.AlignLeft, "PENSANDO")
        p.setOpacity(1.0)

    def _paint_island_speaking(self, p, rect, t, a):
        self._island_shell(p, rect, t, a, "speak")
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        p.setOpacity(a)
        # avatar a esquerda
        cy = y + h / 2.0 - 4
        self._draw_orb_avatar(p, x + 76, cy, 42.0, t, a, self._level_smooth)
        # header
        f0 = QFont("Segoe UI Semibold", 8)
        f0.setLetterSpacing(QFont.AbsoluteSpacing, 2.4)
        p.setFont(f0)
        p.setPen(qcolor(LIME_SOFT, int(205 * a)))
        p.drawText(QRectF(x + 140, y + 18, 220, 16), Qt.AlignVCenter | Qt.AlignLeft, "J.A.R.V.I.S")
        dot_a = 140 + int(105 * (0.5 + 0.5 * math.sin(t * 5.4)))
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(LIME, int(dot_a * a)))
        p.drawEllipse(QPointF(x + 238, y + 26), 3.2, 3.2)
        f1 = QFont("Segoe UI Semibold", 7)
        f1.setLetterSpacing(QFont.AbsoluteSpacing, 1.5)
        p.setFont(f1)
        p.setPen(qcolor(LIME, int(220 * a)))
        p.drawText(QRectF(x + 247, y + 18, 90, 16), Qt.AlignVCenter | Qt.AlignLeft, "AO VIVO")
        # legenda ao vivo (2 linhas)
        cap = (self.cap_live or self.cap_jarvis or "").strip()
        f2 = QFont("Segoe UI Semibold", 13)
        lines = self._wrap_lines(cap, f2, w - 312, 2)
        age = time.monotonic() - self._cap_t
        ca = min(1.0, age / 0.22)
        p.setFont(f2)
        p.setPen(qcolor("#f4f9ff", int(245 * a * ca)))
        ty = y + 44
        fm = QFontMetrics(f2)
        lh = fm.height() + 3
        for ln in lines:
            p.drawText(QRectF(x + 140, ty, w - 312, lh), Qt.AlignVCenter | Qt.AlignLeft, ln)
            ty += lh
        if not lines:
            p.setPen(qcolor(LIME_SOFT, int(160 * a)))
            p.drawText(QRectF(x + 140, y + 44, w - 312, 24), Qt.AlignVCenter | Qt.AlignLeft, "...")
        # equalizador a direita
        eq_w = 116.0
        eq_x = x + w - eq_w - 32
        vals = self._levels(22, t, 1.0)
        self._draw_eq(p, eq_x, y + 40, eq_w, 64, vals, a)
        # rotulo pequeno abaixo do eq
        f3 = QFont("Segoe UI Semibold", 7)
        f3.setLetterSpacing(QFont.AbsoluteSpacing, 1.6)
        p.setFont(f3)
        p.setPen(qcolor(LIME_SOFT, int(115 * a)))
        p.drawText(QRectF(eq_x, y + 108, eq_w, 14), Qt.AlignCenter, "VOZ  JARVIS")
        # barra de progresso
        pb_x, pb_y, pb_w = x + 140, y + h - 24, w - 182
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor("#ffffff", int(22 * a)))
        p.drawRoundedRect(QRectF(pb_x, pb_y, pb_w, 4), 2, 2)
        prog = max(0.0, min(1.0, self.cap_progress))
        if prog <= 0.001:
            # indeterminada: brilho correndo
            seg_w = 110.0
            sx = pb_x + ((t * 170.0) % (pb_w + seg_w)) - seg_w
            gx = QLinearGradient(sx, 0, sx + seg_w, 0)
            gx.setColorAt(0.0, qcolor(LIME, 0))
            gx.setColorAt(0.5, qcolor(LIME_SOFT, int(200 * a)))
            gx.setColorAt(1.0, qcolor(LIME, 0))
            p.setBrush(gx)
            p.drawRoundedRect(QRectF(max(pb_x, sx), pb_y, min(seg_w, pb_x + pb_w - max(pb_x, sx)), 4), 2, 2)
        else:
            gx = QLinearGradient(pb_x, 0, pb_x + pb_w, 0)
            gx.setColorAt(0.0, qcolor(LIME, int(235 * a)))
            gx.setColorAt(1.0, qcolor("#a78bfa", int(235 * a)))
            p.setBrush(gx)
            p.drawRoundedRect(QRectF(pb_x, pb_y, max(6.0, pb_w * prog), 4), 2, 2)
        p.setOpacity(1.0)

    def _draw_image_cover(self, p, img, target, r, zoom=1.0, dx=0.0, dy=0.0, opacity=1.0):
        if img is None or img.isNull():
            return
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(target, r, r)
        p.setClipPath(clip)
        iw, ih = img.width(), img.height()
        tw, th = target.width(), target.height()
        if iw <= 0 or ih <= 0 or tw <= 1 or th <= 1:
            p.restore()
            return
        scale = max(tw / iw, th / ih) * max(1.0, zoom)
        sw = min(float(iw), tw / scale)
        sh = min(float(ih), th / scale)
        sx = max(0.0, min(iw - sw, (iw - sw) / 2.0 + dx * (iw - sw) / 2.0))
        sy = max(0.0, min(ih - sh, (ih - sh) / 2.0 + dy * (ih - sh) / 2.0))
        if opacity < 1.0:
            p.setOpacity(p.opacity() * max(0.0, opacity))
        p.drawImage(target, img, QRectF(sx, sy, sw, sh))
        p.restore()

    @staticmethod
    def _is_server_row(it, servers):
        try:
            return any(s is it or (s.get("name") == it.get("name") and s.get("preview") == it.get("preview")) for s in (servers or []))
        except Exception:
            return False

    def _draw_news_backdrop(self, p, mrect, t, a, enter=1.0):
        """Fundo animado de telejornal para noticia sem imagem (grade, brilhos, aneis e faixa)."""
        x, y, w, h = mrect.x(), mrect.y(), mrect.width(), mrect.height()
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(mrect, 22, 22)
        p.setClipPath(clip)
        # base em gradiente que respira devagar
        g = QLinearGradient(x, y, x + w, y + h)
        g.setColorAt(0.0, qcolor("#071426", 255))
        g.setColorAt(0.45, qcolor("#0d1c3d", 255))
        g.setColorAt(1.0, qcolor("#1b0f3a", 255))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawRect(mrect)
        # blobs de luz passeando
        for k, (col, sx, sy, rad, alpha) in enumerate((
                (LIME, 0.22, 0.34, 0.62, 58), ("#8b5cf6", 0.78, 0.42, 0.58, 66),
                ("#ff5fa2", 0.55, 0.88, 0.42, 34))):
            cx = x + w * (sx + 0.08 * math.sin(t * (0.35 + k * 0.11) + k * 1.7))
            cy = y + h * (sy + 0.07 * math.cos(t * (0.28 + k * 0.09) + k * 0.9))
            rg = QRadialGradient(QPointF(cx, cy), max(w, h) * rad)
            rg.setColorAt(0.0, qcolor(col, int(alpha * a)))
            rg.setColorAt(0.55, qcolor(col, int(alpha * 0.32 * a)))
            rg.setColorAt(1.0, qcolor(col, 0))
            p.setBrush(rg)
            p.drawRect(mrect)
        # grade diagonal bem discreta (vidro de estudio)
        p.setPen(QPen(qcolor("#ffffff", int(11 * a)), 1.0))
        gap = 46.0
        off = (t * 16.0) % gap
        k = -h
        while k < w + gap:
            p.drawLine(QPointF(x + k + off, y + h), QPointF(x + k + off + h * 0.62, y))
            k += gap
        # aneis concentricos pulsando ao redor de um "sol" de luz
        ox, oy = x + w * 0.76, y + h * 0.44
        for j in range(4):
            rr = 34.0 + j * 30.0 + 7.0 * math.sin(t * 1.3 + j * 0.9)
            col = LIME if j % 2 == 0 else "#a78bfa"
            pen = QPen(qcolor(col, int((120 - j * 24) * a)), 1.6)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            ang = (t * (26 + j * 17) * (1 if j % 2 == 0 else -1)) % 360
            p.drawArc(QRectF(ox - rr, oy - rr, rr * 2, rr * 2), int(ang * 16), int((110 + j * 28) * 16))
        p.setPen(Qt.NoPen)
        gl = QRadialGradient(QPointF(ox, oy), 74.0)
        gl.setColorAt(0.0, qcolor(LIME, int(150 * a)))
        gl.setColorAt(0.45, qcolor("#8b5cf6", int(80 * a)))
        gl.setColorAt(1.0, qcolor("#8b5cf6", 0))
        p.setBrush(gl)
        p.drawEllipse(QPointF(ox, oy), 74.0, 74.0)
        p.setBrush(qcolor("#f4fbff", int(225 * a)))
        p.drawEllipse(QPointF(ox, oy), 9.0 + 1.8 * math.sin(t * 3.2), 9.0 + 1.8 * math.sin(t * 3.2))
        # "ticker" de linhas na base esquerda
        for j in range(3):
            ly = y + h - 96 + j * 13
            lw = w * (0.42 - j * 0.09) + 18.0 * math.sin(t * 1.1 + j)
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor("#ffffff", int((34 - j * 8) * a)))
            p.drawRoundedRect(QRectF(x + 26, ly, max(30.0, lw), 5), 2.5, 2.5)
        # varredura diagonal de luz na entrada
        if enter < 1.0:
            bx = x - 180 + (w + 360) * enter
            band = QLinearGradient(bx, y, bx + 210, y + h)
            band.setColorAt(0.0, qcolor("#ffffff", 0))
            band.setColorAt(0.5, qcolor("#ffffff", int(90 * (1.0 - enter * 0.55) * a)))
            band.setColorAt(1.0, qcolor("#ffffff", 0))
            p.setPen(Qt.NoPen)
            p.setBrush(band)
            p.drawRect(QRectF(bx, y, 210, h))
        p.restore()

    def _paint_messages_info(self, p, rect, t, a):
        """Cartao de mensagens nao lidas: 3 colunas (WhatsApp, Instagram, Discord) com entrada animada."""
        self._island_shell(p, rect, t, a, "info")
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        p.setOpacity(a)
        # cabecalho no mesmo estilo do cartao de info
        self._draw_orb_avatar(p, x + 46, y + 36, 14.0, t, a, 0.6)
        title = (self.info_title or "Mensagens").strip()
        f_title = QFont("Segoe UI Semibold", 11)
        tlines = self._wrap_lines(title, f_title, w - 300, 1)
        p.setFont(f_title)
        p.setPen(qcolor("#f4f9ff", int(242 * a)))
        p.drawText(QRectF(x + 70, y + 17, w - 300, 20), Qt.AlignVCenter | Qt.AlignLeft, tlines[0] if tlines else "Mensagens")
        f_sub = QFont("Segoe UI Semibold", 7)
        f_sub.setLetterSpacing(QFont.AbsoluteSpacing, 1.7)
        p.setFont(f_sub)
        dot_a = 135 + int(110 * (0.5 + 0.5 * math.sin(t * 5.2)))
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(LIME, int(dot_a * a)))
        p.drawEllipse(QPointF(x + 76, y + 47), 3.0, 3.0)
        p.setPen(qcolor(LIME, int(215 * a)))
        p.drawText(QRectF(x + 85, y + 38, 130, 16), Qt.AlignVCenter | Qt.AlignLeft, "AO VIVO")
        p.setPen(qcolor(LIME_SOFT, int(120 * a)))
        p.drawText(QRectF(x + 140, y + 38, 170, 16), Qt.AlignVCenter | Qt.AlignLeft, "MENSAGEIRO")
        fh = QFont("Segoe UI Semibold", 10)
        p.setFont(fh)
        p.setPen(qcolor("#eaf6ff", int(215 * a)))
        p.drawText(QRectF(x + w - 118, y + 18, 86, 20), Qt.AlignVCenter | Qt.AlignRight, time.strftime("%H:%M"))
        p.drawText(QRectF(x + w - 118, y + 36, 86, 14), Qt.AlignVCenter | Qt.AlignRight, time.strftime("%d/%m"))
        vals_h = self._levels(10, t, 0.85)
        self._draw_eq(p, x + w - 232, y + 22, 92, 28, vals_h, a, glow=False)

        age = max(0.0, t - float(self.info_anim_t0 or -10.0))
        services = self.info_services if isinstance(self.info_services, dict) else {}
        specs = (("whatsapp", "WhatsApp", "#25d366", "W"),
                 ("instagram", "Instagram", "#f0508a", "I"),
                 ("discord", "Discord", "#7b8cff", "D"))
        gap = 12.0
        margin = 24.0
        cw = (w - 2.0 * margin - gap * 2.0) / 3.0
        top = y + 68.0
        ch = h - 68.0 - 54.0
        for idx, (key, label, color, glyph) in enumerate(specs):
            st = services.get(key) or {}
            ce = ease_out_cubic(max(0.0, min(1.0, (age - idx * 0.11) / 0.50)))
            cx = x + margin + idx * (cw + gap)
            cy = top + (1.0 - ce) * 18.0
            p.save()
            p.setOpacity(max(0.0, min(1.0, a * (0.15 + 0.85 * ce))))
            card = QRectF(cx, cy, cw, ch)
            bg = QLinearGradient(cx, cy, cx, cy + ch)
            bg.setColorAt(0.0, qcolor("#111d35", 238))
            bg.setColorAt(0.5, qcolor("#0a1326", 238))
            bg.setColorAt(1.0, qcolor("#040811", 240))
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(card, 20, 20)
            # brilho colorido do servico no topo
            rg = QRadialGradient(QPointF(cx + cw * 0.86, cy + 8), cw * 0.92)
            rg.setColorAt(0.0, qcolor(color, int(62 * a)))
            rg.setColorAt(0.5, qcolor(color, int(18 * a)))
            rg.setColorAt(1.0, qcolor(color, 0))
            p.setBrush(rg)
            p.drawRoundedRect(card, 20, 20)
            # borda de vidro
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(qcolor("#ffffff", int(26 * a)), 1.0))
            p.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), 19.5, 19.5)

            items = list(st.get("items") or [])
            servers = list(st.get("servers") or []) if key == "discord" else []
            if key == "discord":
                all_rows = items[:3] + servers
                total = len(items) + len(servers)
                sub_txt = ("%d com novidade" % total) if total == 1 else ("%d com novidades" % total if total > 1 else "Tudo em dia")
                if total == 1:
                    sub_txt = "1 com novidade"
            else:
                all_rows = items
                total = sum(int(it.get("count") or 1) for it in items)
                sub_txt = ("1 não lida" if total == 1 else ("%d não lidas" % total if total > 1 else "Tudo em dia"))
            if not st:
                sub_txt = "Não verifiquei"
            elif not st.get("ok"):
                sub_txt = "Não deu pra olhar"
            rows = all_rows[:3]

            # icone do servico + nome + subtitulo
            icx, icy = cx + 32.0, cy + 31.0
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor(color, int(240 * a)))
            p.drawEllipse(QPointF(icx, icy), 15.0, 15.0)
            f_ic = QFont("Segoe UI Semibold", 9)
            p.setFont(f_ic)
            p.setPen(qcolor("#061019", int(245 * a)))
            p.drawText(QRectF(icx - 14, icy - 14, 28, 28), Qt.AlignCenter, glyph)
            f_lbl = QFont("Segoe UI Semibold", 10)
            p.setFont(f_lbl)
            p.setPen(qcolor("#f5faff", int(242 * a)))
            p.drawText(QRectF(cx + 54, cy + 14, cw - 96, 20), Qt.AlignVCenter | Qt.AlignLeft, label)
            f_s = QFont("Segoe UI Semibold", 7)
            p.setFont(f_s)
            p.setPen(qcolor(color if (st and st.get("ok") and total > 0) else "#93a3ba", int(225 * a)))
            p.drawText(QRectF(cx + 54, cy + 32, cw - 66, 16), Qt.AlignVCenter | Qt.AlignLeft, sub_txt)
            # pilula de contagem
            if st and st.get("ok") and total > 0:
                badge_txt = str(total) if total < 1000 else ("%dk" % (total // 1000))
                fb = QFont("Segoe UI Semibold", 8)
                p.setFont(fb)
                fm_b = QFontMetrics(fb)
                bw = max(24.0, fm_b.horizontalAdvance(badge_txt) + 15.0)
                brect = QRectF(cx + cw - bw - 14, cy + 17, bw, 22)
                pulse = 0.5 + 0.5 * math.sin(t * 4.2 + idx)
                p.setPen(Qt.NoPen)
                p.setBrush(qcolor(color, int((205 + 35 * pulse) * a)))
                p.drawRoundedRect(brect, 11, 11)
                p.setPen(qcolor("#061019", int(250 * a)))
                p.drawText(brect, Qt.AlignCenter, badge_txt)

            # estado vazio / erro
            if not st or not st.get("ok"):
                msg = "Não verifiquei" if not st else (str(st.get("error") or "Não consegui olhar agora."))
                err_lines = self._wrap_lines(msg, QFont("Segoe UI", 8), cw - 42, 4)
                ecx, ecy = cx + cw / 2.0, cy + 164.0
                p.setPen(QPen(qcolor("#ff8fa3", int(190 * a)), 1.8))
                p.setBrush(qcolor("#ff8fa3", int(26 * a)))
                p.drawEllipse(QPointF(ecx, ecy), 22.0, 22.0)
                f_ex = QFont("Segoe UI Semibold", 17)
                p.setFont(f_ex)
                p.setPen(qcolor("#ffb3c1", int(235 * a)))
                p.drawText(QRectF(ecx - 20, ecy - 22, 40, 40), Qt.AlignCenter, "!")
                f_er = QFont("Segoe UI", 8)
                p.setFont(f_er)
                p.setPen(qcolor("#c9d5e6", int(220 * a)))
                ey = ecy + 34.0
                for ln in err_lines:
                    p.drawText(QRectF(cx + 18, ey, cw - 36, 18), Qt.AlignHCenter | Qt.AlignVCenter, ln)
                    ey += 17.0
            elif not rows:
                # tudo em dia: selinho de check desenhado
                ecx, ecy = cx + cw / 2.0, cy + 166.0
                p.setPen(Qt.NoPen)
                p.setBrush(qcolor(color, int(30 * a)))
                p.drawEllipse(QPointF(ecx, ecy), 33.0 + 2.0 * math.sin(t * 2.2 + idx), 33.0 + 2.0 * math.sin(t * 2.2 + idx))
                p.setBrush(qcolor(color, int(225 * a)))
                p.drawEllipse(QPointF(ecx, ecy), 24.0, 24.0)
                pen = QPen(qcolor("#061019", int(250 * a)), 3.2)
                pen.setCapStyle(Qt.RoundCap)
                pen.setJoinStyle(Qt.RoundJoin)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                path = QPainterPath()
                path.moveTo(ecx - 10.5, ecy + 0.5)
                path.lineTo(ecx - 2.5, ecy + 8.5)
                path.lineTo(ecx + 11.0, ecy - 6.5)
                p.drawPath(path)
                f_ok = QFont("Segoe UI Semibold", 10)
                p.setFont(f_ok)
                p.setPen(qcolor("#dfe9f7", int(225 * a)))
                p.drawText(QRectF(cx + 12, ecy + 44, cw - 24, 22), Qt.AlignCenter, "Tudo em dia")
            else:
                row_top = cy + 62.0
                row_h = 92.0
                row_gap = 8.0
                for ri, it in enumerate(rows):
                    re = ease_out_cubic(max(0.0, min(1.0, (age - idx * 0.11 - 0.17 - ri * 0.09) / 0.42)))
                    if re <= 0.0:
                        continue
                    rx = cx + 12.0
                    ry = row_top + ri * (row_h + row_gap) + (1.0 - re) * 12.0
                    rw = cw - 24.0
                    p.save()
                    p.setOpacity(max(0.0, min(1.0, a * (0.15 + 0.85 * ce) * re)))
                    rr = QRectF(rx, ry, rw, row_h)
                    p.setPen(Qt.NoPen)
                    p.setBrush(qcolor("#ffffff", 14))
                    p.drawRoundedRect(rr, 14, 14)
                    p.setBrush(qcolor(color, 230))
                    p.drawRoundedRect(QRectF(rx, ry + 16, 3.0, row_h - 32), 1.5, 1.5)
                    # avatar com a inicial
                    acx, acy = rx + 33.0, ry + 29.0
                    p.setPen(Qt.NoPen)
                    p.setBrush(qcolor(color, 225))
                    p.drawEllipse(QPointF(acx, acy), 16.0, 16.0)
                    nm = str(it.get("name") or "?").strip()
                    initial = (nm[:1] or "?").upper()
                    f_av = QFont("Segoe UI Semibold", 10)
                    p.setFont(f_av)
                    p.setPen(qcolor("#061019", 245))
                    p.drawText(QRectF(acx - 15, acy - 15, 30, 30), Qt.AlignCenter, initial)
                    # nome + hora/contagem
                    tag = str(it.get("time") or "").strip()
                    cnt = int(it.get("count") or 1)
                    if key == "discord" and self._is_server_row(it, servers) and cnt > 1:
                        tag = "x%d" % cnt if cnt < 1000 else ("%dk" % (cnt // 1000))
                    elif not tag and cnt > 1:
                        tag = "x%d" % cnt
                    tag_w = 0.0
                    if tag:
                        f_tag = QFont("Segoe UI Semibold", 7)
                        p.setFont(f_tag)
                        tag_w = min(rw - 92.0, QFontMetrics(f_tag).horizontalAdvance(tag) + 2.0)
                        p.setPen(qcolor(color, int(225 * a)))
                        p.drawText(QRectF(rx + rw - tag_w - 10, ry + 11, tag_w, 16), Qt.AlignVCenter | Qt.AlignRight, tag)
                    f_nm = QFont("Segoe UI Semibold", 9)
                    p.setFont(f_nm)
                    fm_nm = QFontMetrics(f_nm)
                    name_w = max(30.0, rw - 66.0 - tag_w - (8.0 if tag else 0.0))
                    p.setPen(qcolor("#f3f9ff", int(242 * a)))
                    p.drawText(QRectF(rx + 56, ry + 9, name_w, 20), Qt.AlignVCenter | Qt.AlignLeft,
                               fm_nm.elidedText(nm, Qt.ElideRight, int(name_w)))
                    # previa (2 linhas)
                    pv = str(it.get("preview") or "").strip() or "Nova mensagem"
                    f_pv = QFont("Segoe UI", 8)
                    plines = self._wrap_lines(pv, f_pv, rw - 68, 2)
                    p.setFont(f_pv)
                    p.setPen(qcolor("#c9d6e8", int(222 * a)))
                    py = ry + 33.0
                    for ln in plines:
                        p.drawText(QRectF(rx + 56, py, rw - 66, 18), Qt.AlignVCenter | Qt.AlignLeft, ln)
                        py += 17.0
                    p.restore()
                extra = len(all_rows) - 3
                if extra > 0:
                    f_more = QFont("Segoe UI Semibold", 7)
                    p.setFont(f_more)
                    p.setPen(qcolor(color, int(220 * a)))
                    p.drawText(QRectF(cx + 16, cy + ch - 28, cw - 32, 18), Qt.AlignVCenter | Qt.AlignLeft,
                               "+ %d outra%s" % (extra, "s" if extra > 1 else ""))
            p.restore()

        # rodape: equalizador + faixa de progresso
        fy = y + h - 30.0
        vals_f = self._levels(36, t, 0.9)
        self._draw_eq(p, x + 30, fy - 9, 220, 20, vals_f, a, glow=False)
        f_ft = QFont("Segoe UI Semibold", 7)
        f_ft.setLetterSpacing(QFont.AbsoluteSpacing, 1.6)
        p.setFont(f_ft)
        p.setPen(qcolor(LIME_SOFT, int(170 * a)))
        p.drawText(QRectF(x + 262, fy - 9, 200, 18), Qt.AlignVCenter | Qt.AlignLeft, "NÃO LIDAS AGORA")
        pb_x, pb_w = x + 462.0, w - 462.0 - 32.0
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor("#ffffff", int(24 * a)))
        p.drawRoundedRect(QRectF(pb_x, fy - 2, pb_w, 4), 2, 2)
        seg_w = 130.0
        sx = pb_x + ((t * 180.0) % (pb_w + seg_w)) - seg_w
        gx = QLinearGradient(sx, 0, sx + seg_w, 0)
        gx.setColorAt(0.0, qcolor(LIME, 0))
        gx.setColorAt(0.5, qcolor(LIME_SOFT, int(215 * a)))
        gx.setColorAt(1.0, qcolor(LIME, 0))
        p.setBrush(gx)
        x0 = max(pb_x, sx)
        p.drawRoundedRect(QRectF(x0, fy - 2, max(4.0, min(seg_w, pb_x + pb_w - x0)), 4), 2, 2)
        p.setOpacity(1.0)

    def _paint_island_info(self, p, rect, t, a):
        if self.info_kind == "messages":
            self._paint_messages_info(p, rect, t, a)
            return
        self._island_shell(p, rect, t, a, "info")
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        p.setOpacity(a)
        is_news = (self.info_kind == "news")
        has_media = bool(self.media) or is_news
        info_age = max(0.0, t - float(self.info_anim_t0 or -10.0))
        info_enter = ease_out_cubic(max(0.0, min(1.0, info_age / 0.62)))
        # cabecalho
        self._draw_orb_avatar(p, x + 46, y + 36, 14.0, t, a, 0.5)
        title = (self.info_title or self.cap_user or "J.A.R.V.I.S").strip()
        f_title = QFont("Segoe UI Semibold", 11)
        lines = self._wrap_lines(title, f_title, w - 280, 1)
        p.setFont(f_title)
        p.setPen(qcolor("#f4f9ff", int(242 * a)))
        p.drawText(QRectF(x + 70, y + 17, w - 300, 20), Qt.AlignVCenter | Qt.AlignLeft, lines[0] if lines else "J.A.R.V.I.S")
        f_sub = QFont("Segoe UI Semibold", 7)
        f_sub.setLetterSpacing(QFont.AbsoluteSpacing, 1.7)
        p.setFont(f_sub)
        dot_a = 135 + int(110 * (0.5 + 0.5 * math.sin(t * 5.2)))
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(LIME, int(dot_a * a)))
        p.drawEllipse(QPointF(x + 76, y + 47), 3.0, 3.0)
        p.setPen(qcolor(LIME, int(215 * a)))
        p.drawText(QRectF(x + 85, y + 38, 130, 16), Qt.AlignVCenter | Qt.AlignLeft, "AO VIVO")
        p.setPen(qcolor(LIME_SOFT, int(105 * a)))
        p.drawText(QRectF(x + 140, y + 38, 160, 16), Qt.AlignVCenter | Qt.AlignLeft, "J.A.R.V.I.S")
        # hora a direita + mini equalizador
        fh = QFont("Segoe UI Semibold", 10)
        p.setFont(fh)
        p.setPen(qcolor("#eaf6ff", int(215 * a)))
        p.drawText(QRectF(x + w - 118, y + 18, 86, 20), Qt.AlignVCenter | Qt.AlignRight, time.strftime("%H:%M"))
        p.drawText(QRectF(x + w - 118, y + 36, 86, 14), Qt.AlignVCenter | Qt.AlignRight, time.strftime("%d/%m"))
        vals_h = self._levels(10, t, 0.85)
        self._draw_eq(p, x + w - 232, y + 22, 92, 28, vals_h, a, glow=False)

        if has_media:
            # area de midia (hero) - desliza e aparece suavemente a cada novo item
            mx, my, mw, mh = x + 26, y + 68, w - 52, 276
            mrect = QRectF(mx, my, mw, mh)
            p.save()
            p.setOpacity(max(0.0, a * (0.22 + 0.78 * info_enter)))
            p.translate(0.0, (1.0 - info_enter) * 20.0)
            # fundo placeholder premium
            g0 = QLinearGradient(mx, my, mx + mw, my + mh)
            g0.setColorAt(0.0, qcolor("#0b1a33", 235))
            g0.setColorAt(0.5, qcolor("#101126", 240))
            g0.setColorAt(1.0, qcolor("#05070f", 245))
            p.setPen(Qt.NoPen)
            p.setBrush(g0)
            p.drawRoundedRect(mrect, 22, 22)
            img = None
            prev = None
            if self.video_index >= 0 and self.video_frame is not None and not self.video_frame.isNull() and self.video_index == self._media_idx:
                img = self.video_frame
            elif self.media_images:
                if self._media_idx not in self.media_images:
                    self._media_idx = sorted(self.media_images.keys())[0]
                img = self.media_images.get(self._media_idx)
                if self._media_fade < 1.0:
                    prev = self._media_prev
            zoom = 1.045 + 0.035 * math.sin(t * 0.23)
            dx = 0.32 * math.sin(t * 0.17)
            if prev is not None:
                self._draw_image_cover(p, prev, mrect, 22, zoom, dx, 0.15 * math.cos(t * 0.2), 1.0)
            if img is not None:
                op = 1.0 if prev is None else max(0.0, min(1.0, self._media_fade))
                self._draw_image_cover(p, img, mrect, 22, zoom, dx, 0.15 * math.cos(t * 0.2), op)
            elif is_news:
                self._draw_news_backdrop(p, mrect, t, a, info_enter)
            else:
                # placeholder animado enquanto carrega
                cx, cyy = mrect.x() + mrect.width() / 2.0, mrect.y() + mrect.height() / 2.0
                for k in range(3):
                    rr = 26 + k * 20 + 6 * math.sin(t * 1.8 + k)
                    pen = QPen(qcolor(LIME if k % 2 == 0 else "#a78bfa", int((130 - k * 30) * a)), 2.0)
                    pen.setCapStyle(Qt.RoundCap)
                    p.setPen(pen)
                    p.setBrush(Qt.NoBrush)
                    ang = (t * (60 + k * 35) * (1 if k % 2 == 0 else -1)) % 360
                    p.drawArc(QRectF(cx - rr, cyy - rr, rr * 2, rr * 2), int(ang * 16), int((110 + k * 25) * 16))
                f = QFont("Segoe UI Semibold", 10)
                p.setFont(f)
                p.setPen(qcolor(LIME_SOFT, int(170 * a)))
                p.drawText(QRectF(mrect.x(), cyy + 46, mrect.width(), 24), Qt.AlignCenter, "Carregando mídia...")
            # scrim inferior + titulo da midia
            scrim = QLinearGradient(mx, my + mh - 96, mx, my + mh)
            scrim.setColorAt(0.0, qcolor("#02040a", 0))
            scrim.setColorAt(0.55, qcolor("#02040a", int(150 * a)))
            scrim.setColorAt(1.0, qcolor("#02040a", int(225 * a)))
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(mrect, 22, 22)
            p.setClipPath(clip)
            p.setPen(Qt.NoPen)
            p.setBrush(scrim)
            p.drawRect(QRectF(mx, my + mh - 96, mw, 96))
            # varredura de brilho
            swx = mx + ((t * 120.0) % (mw + 180)) - 90
            sg = QLinearGradient(swx, my, swx + 110, my + mh)
            sg.setColorAt(0.0, qcolor("#ffffff", 0))
            sg.setColorAt(0.5, qcolor("#ffffff", int(14 * a)))
            sg.setColorAt(1.0, qcolor("#ffffff", 0))
            p.setBrush(sg)
            p.drawRect(mrect)
            p.restore()
            # badge do item (NOTICIA i/N, CLIMA ou tipo de midia) + chip da fonte
            cur_item = self.media[0] if self.media and len(self.media) == 1 else None
            idx_now = self._media_idx
            kind = "VÍDEO" if (self.video_index >= 0 and idx_now == self.video_index) else "IMAGEM"
            badge_txt = kind
            if is_news:
                idx_show = max(1, int(self.info_index or 1))
                tot_show = max(idx_show, int(self.info_total or 1))
                badge_txt = "NOTÍCIA %d/%d" % (idx_show, tot_show)
            elif self.info_kind == "weather":
                badge_txt = "CLIMA"
            f_badge = QFont("Segoe UI Semibold", 7)
            f_badge.setLetterSpacing(QFont.AbsoluteSpacing, 1.4)
            p.setFont(f_badge)
            fm_b = QFontMetrics(f_badge)
            bw = fm_b.horizontalAdvance(badge_txt) + 34
            badge = QRectF(mx + 16, my + 16, bw, 24)
            p.setPen(QPen(qcolor(LIME, int(120 * a)), 1.0))
            p.setBrush(qcolor("#04070e", int(185 * a)))
            p.drawRoundedRect(badge, 12, 12)
            p.setPen(Qt.NoPen)
            # ponto vermelho pulsando para noticia (ao vivo); demais usam a cor do tema
            if is_news:
                pulse = 0.55 + 0.45 * math.sin(t * 6.0)
                p.setBrush(qcolor("#ff5d73", int((150 + 105 * pulse) * a)))
            else:
                p.setBrush(qcolor(LIME, int(225 * a)))
            p.drawEllipse(QPointF(badge.x() + 13, badge.y() + 12), 3.2, 3.2)
            p.setPen(qcolor("#eef8ff", int(232 * a)))
            p.drawText(badge.adjusted(21, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, badge_txt)
            if is_news and self.info_source:
                f_src = QFont("Segoe UI Semibold", 8)
                f_src.setLetterSpacing(QFont.AbsoluteSpacing, 0.8)
                p.setFont(f_src)
                fm_s = QFontMetrics(f_src)
                src_txt = self.info_source.upper()
                sw = fm_s.horizontalAdvance(src_txt) + 30
                srect = QRectF(mx + mw - 16 - sw, my + 16, sw, 24)
                p.setPen(QPen(qcolor("#ffffff", int(58 * a)), 1.0))
                p.setBrush(qcolor("#04070e", int(185 * a)))
                p.drawRoundedRect(srect, 12, 12)
                p.setPen(Qt.NoPen)
                p.setBrush(qcolor(LIME, int(225 * a)))
                p.drawEllipse(QPointF(srect.x() + 12, srect.y() + 12), 2.6, 2.6)
                p.setPen(qcolor("#f2f9ff", int(235 * a)))
                p.drawText(srect.adjusted(19, 0, -6, 0), Qt.AlignVCenter | Qt.AlignLeft, src_txt)
            # titulo da midia / legenda inferior
            mtitle = ""
            try:
                if idx_now in self.media_images or idx_now < len(self.media):
                    pass
            except Exception:
                pass
            if self.media and isinstance(self.media[0], dict):
                # titulo do item atual quando houver
                item_idx = min(idx_now, len(self.media) - 1) if isinstance(idx_now, int) else 0
                try:
                    cur_item = self.media[item_idx]
                    if isinstance(cur_item, dict):
                        mtitle = str(cur_item.get("title") or "").strip()
                except Exception:
                    mtitle = ""
            if is_news and self.info_headline:
                mtitle = self.info_headline
            if not mtitle:
                mtitle = title
            f_mt = QFont("Segoe UI Semibold", 11)
            mlines = self._wrap_lines(mtitle, f_mt, mw - 48, 1)
            p.setFont(f_mt)
            p.setPen(qcolor("#f5faff", int(238 * a)))
            p.drawText(QRectF(mx + 18, my + mh - 38, mw - 130, 24), Qt.AlignVCenter | Qt.AlignLeft, mlines[0] if mlines else "")
            # dots de carrossel / progresso das noticias
            if is_news:
                n_dots = max(1, int(self.info_total or 1))
                active_dot = max(0, int(self.info_index or 1) - 1)
            else:
                n_dots = max(1, min(4, len(self.media_images) or len(self.media)))
                active_dot = (self._media_idx if isinstance(self._media_idx, int) else 0) % n_dots
            if n_dots > 1:
                widths = [18 if k == active_dot % n_dots else 6 for k in range(n_dots)]
                total_w = sum(widths) + (n_dots - 1) * 6
                dx0 = mx + mw - 18 - total_w
                for k in range(n_dots):
                    active = (k == active_dot % n_dots)
                    p.setPen(Qt.NoPen)
                    if is_news and active:
                        p.setBrush(qcolor(LIME_SOFT, int(238 * a)))
                    else:
                        p.setBrush(qcolor(LIME_SOFT if active else "#ffffff", int((230 if active else 92) * a)))
                    p.drawRoundedRect(QRectF(dx0, my + mh - 27, widths[k], 4), 2, 2)
                    dx0 += widths[k] + 6
            # brilho de entrada de cada noticia (faixa diagonal atravessando a midia)
            if is_news and info_age < 0.95:
                tr = ease_out_cubic(max(0.0, min(1.0, info_age / 0.9)))
                bx = mx - 170 + (mw + 340) * tr
                p.save()
                clip2 = QPainterPath()
                clip2.addRoundedRect(mrect, 22, 22)
                p.setClipPath(clip2)
                band = QLinearGradient(bx, my, bx + 150, my + mh)
                band.setColorAt(0.0, qcolor("#ffffff", 0))
                band.setColorAt(0.5, qcolor("#ffffff", int(78 * (1.0 - tr * 0.6) * a)))
                band.setColorAt(1.0, qcolor("#ffffff", 0))
                p.setPen(Qt.NoPen)
                p.setBrush(band)
                p.drawRect(QRectF(bx, my, 150, mh))
                p.restore()
            # borda luminosa da midia
            cone2 = QConicalGradient(QPointF(mx + mw / 2.0, my + mh / 2.0), (t * 38.0) % 360.0)
            cone2.setColorAt(0.0, qcolor(LIME, int(190 * a)))
            cone2.setColorAt(0.3, qcolor("#ffffff", int(70 * a)))
            cone2.setColorAt(0.6, qcolor("#a78bfa", int(150 * a)))
            cone2.setColorAt(1.0, qcolor(LIME, int(190 * a)))
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QBrush(cone2), 1.2))
            p.drawRoundedRect(mrect.adjusted(0.6, 0.6, -0.6, -0.6), 21.6, 21.6)

            # legenda ao vivo abaixo da midia
            cap = (self.cap_live or self.info_text or self.cap_jarvis or "").strip()
            f_cap = QFont("Segoe UI Semibold", 12)
            clines = self._wrap_lines(cap, f_cap, w - 60, 2)
            p.setFont(f_cap)
            p.setPen(qcolor("#eef6ff", int(232 * a)))
            cy_txt = my + mh + 16
            fm_c = QFontMetrics(f_cap)
            for ln in clines:
                p.drawText(QRectF(x + 30, cy_txt, w - 60, fm_c.height() + 4), Qt.AlignVCenter | Qt.AlignLeft, ln)
                cy_txt += fm_c.height() + 3
            # rodape: waveform + progresso
            fy = y + h - 30
            vals_f = self._levels(46, t, 0.95)
            self._draw_eq(p, x + 30, fy - 9, 300, 20, vals_f, a, glow=False)
            pb_x, pb_w = x + 352, w - 352 - 32
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor("#ffffff", int(24 * a)))
            p.drawRoundedRect(QRectF(pb_x, fy - 2, pb_w, 4), 2, 2)
            prog = max(0.0, min(1.0, self.cap_progress))
            if prog <= 0.001:
                seg_w = 120.0
                sx = pb_x + ((t * 175.0) % (pb_w + seg_w)) - seg_w
                gx = QLinearGradient(sx, 0, sx + seg_w, 0)
                gx.setColorAt(0.0, qcolor(LIME, 0))
                gx.setColorAt(0.5, qcolor(LIME_SOFT, int(205 * a)))
                gx.setColorAt(1.0, qcolor(LIME, 0))
                p.setBrush(gx)
                x0 = max(pb_x, sx)
                p.drawRoundedRect(QRectF(x0, fy - 2, max(4.0, min(seg_w, pb_x + pb_w - x0)), 4), 2, 2)
            else:
                gx = QLinearGradient(pb_x, 0, pb_x + pb_w, 0)
                gx.setColorAt(0.0, qcolor(LIME, int(240 * a)))
                gx.setColorAt(1.0, qcolor("#a78bfa", int(240 * a)))
                p.setBrush(gx)
                p.drawRoundedRect(QRectF(pb_x, fy - 2, max(6.0, pb_w * prog), 4), 2, 2)
            p.restore()
            p.setOpacity(a)
        else:
            # info sem midia: texto grande com anel/orbe decorativo e animacoes
            text = (self.info_text or self.cap_live or self.cap_jarvis or "").strip()
            f_big = QFont("Segoe UI Semibold", 18)
            lines = self._wrap_lines(text, f_big, w - 150, 4)
            fm_b = QFontMetrics(f_big)
            total_h = len(lines) * (fm_b.height() + 5)
            ty = y + 74 + max(0.0, (190.0 - total_h) / 2.0)
            p.setFont(f_big)
            # barra de destaque a esquerda do texto
            p.setPen(Qt.NoPen)
            gb = QLinearGradient(x + 34, y + 68, x + 34, y + 268)
            gb.setColorAt(0.0, qcolor(LIME, int(235 * a)))
            gb.setColorAt(1.0, qcolor("#a78bfa", int(180 * a)))
            p.setBrush(gb)
            p.drawRoundedRect(QRectF(x + 32, y + 72, 4, 190), 2, 2)
            p.setPen(qcolor("#f6fbff", int(242 * a)))
            for ln in lines:
                p.drawText(QRectF(x + 52, ty, w - 88, fm_b.height() + 4), Qt.AlignVCenter | Qt.AlignLeft, ln)
                ty += fm_b.height() + 5
            # waveform + progresso
            fy = y + h - 38
            vals_f = self._levels(40, t, 1.0)
            self._draw_eq(p, x + 34, fy - 10, 320, 22, vals_f, a, glow=True)
            pb_x, pb_w = x + 380, w - 380 - 34
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor("#ffffff", int(24 * a)))
            p.drawRoundedRect(QRectF(pb_x, fy, pb_w, 4), 2, 2)
            prog = max(0.0, min(1.0, self.cap_progress))
            if prog <= 0.001:
                seg_w = 130.0
                sx = pb_x + ((t * 180.0) % (pb_w + seg_w)) - seg_w
                gx = QLinearGradient(sx, 0, sx + seg_w, 0)
                gx.setColorAt(0.0, qcolor(LIME, 0))
                gx.setColorAt(0.5, qcolor(LIME_SOFT, int(205 * a)))
                gx.setColorAt(1.0, qcolor(LIME, 0))
                p.setBrush(gx)
                x0 = max(pb_x, sx)
                p.drawRoundedRect(QRectF(x0, fy, max(4.0, min(seg_w, pb_x + pb_w - x0)), 4), 2, 2)
            else:
                gx = QLinearGradient(pb_x, 0, pb_x + pb_w, 0)
                gx.setColorAt(0.0, qcolor(LIME, int(240 * a)))
                gx.setColorAt(1.0, qcolor("#a78bfa", int(240 * a)))
                p.setBrush(gx)
                p.drawRoundedRect(QRectF(pb_x, fy, max(6.0, pb_w * prog), 4), 2, 2)
        p.setOpacity(1.0)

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
