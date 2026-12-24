# -*- coding: utf-8 -*-
"""Overlay de TELA CHEIA do MODO AGENTE do Jarvis (estilo HUD holografico do Homem de Ferro).

- Roda como processo separado, em tela cheia no monitor principal.
- Recebe os mesmos eventos UDP (porta 50505) do overlay normal: state, cap, cap_live, info, lvl, layout, reset, quit.
- Mostra conversa, fala ao vivo, estado (ouvindo/pensando/falando), midia (imagem/video), paineis e animacoes.
- ESC ou o botao "SAIR DO MODO AGENTE" avisa o Jarvis (UDP 50508) para voltar ao modo normal.
"""
import json
import math
import os
import queue
import re
import socket
import sys
import threading
import time
import traceback
import unicodedata
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QFontMetrics, QImage,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QPolygonF, QRadialGradient)
from PySide6.QtWidgets import QApplication, QWidget

BASE = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(BASE, "logs")
MEDIA_CACHE = os.path.join(BASE, "cache", "overlay_media")
PORT = 50505
CTRL_PORT = 50508

try:
    import overlay as _ov
    qcolor = _ov.qcolor
    ease_out_cubic = _ov.ease_out_cubic
    resolve_src = _ov.resolve_src
    http_get_bytes = _ov.http_get_bytes
    youtube_id = _ov.youtube_id
    VIDEO_EXT = _ov.VIDEO_EXT
except Exception:  # pragma: no cover
    VIDEO_EXT = (".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".ogv")

    def qcolor(hex_str, alpha=255):
        c = QColor(hex_str)
        c.setAlpha(int(max(0, min(255, alpha))))
        return c

    def ease_out_cubic(t):
        t = max(0.0, min(1.0, t))
        return 1.0 - (1.0 - t) ** 3

    def youtube_id(src):
        import re
        m = re.search(r"(?:youtube\.com/(?:watch\?[^#]*v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})", src or "")
        return m.group(1) if m else None

    def resolve_src(src):
        s = (src or "").strip().strip('"').strip("'")
        if os.path.exists(s):
            return "file", s
        if s.lower().startswith(("http://", "https://")):
            return "url", s
        return "missing", s

    def http_get_bytes(url, max_mb=30, timeout=15):
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Jarvis/2.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(int(max_mb) * 1024 * 1024 + 1)


CY = "#5fd3ff"
CY2 = "#a9edff"
CY3 = "#2f8cff"
DIM = "#6f9bbd"
WHITE = "#eef9ff"
RED = "#ff5d73"
GREEN = "#54f2b0"
GOLD = "#ffd166"
BG0 = "#020812"
BG1 = "#04162a"
BG2 = "#020711"


def alog(msg):
    try:
        os.makedirs(LOGS, exist_ok=True)
        with open(os.path.join(LOGS, "agent_overlay.log"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def wrap_lines(text, font, max_w, max_lines=3):
    fm = QFontMetrics(font)
    words = str(text or "").split()
    lines, cur, i = [], "", 0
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
        cut = w0
        while len(cut) > 1 and fm.horizontalAdvance(cut + "…") > max_w:
            cut = cut[:-1]
        lines.append(cut + ("…" if len(cut) < len(w0) else ""))
        i += 1
        if len(lines) >= max_lines:
            break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(lines) == max_lines and i < len(words):
        lines[-1] = fm.elidedText(lines[-1] + " " + " ".join(words[i:]), Qt.ElideRight, max_w)
    return lines or [""]


TOPIC_LABELS = {
    "blackhole": "ESPAÇO · BURACO NEGRO",
    "space": "ESPAÇO · COSMOS",
    "tech": "TECNOLOGIA · SISTEMAS",
    "money": "ECONOMIA · FINANÇAS",
    "health": "SAÚDE · CORPO HUMANO",
    "science": "CIÊNCIA · DESCOBERTA",
    "nature": "NATUREZA · MEIO AMBIENTE",
    "music": "MÚSICA · SOM",
    "food": "GASTRONOMIA · SABORES",
    "travel": "MUNDO · GEOGRAFIA",
    "vehicles": "VELOCIDADE · MOTORES",
    "games": "GAMES · MUNDO DIGITAL",
    "sports": "ESPORTES · COMPETIÇÃO",
    "news": "NOTÍCIAS · ATUALIDADES",
    "concept": "CONCEITO · VISUALIZAÇÃO",
}

_TOPIC_RULES = (
    ("tech", r"codigo|programa\w*|python|javascript|\bhtml\b|\bcss\b|computador|internet|inteligencia artificial|\bia\b|\brobo\w*|software|aplicativo|\bapp\b|\bsite\b|github|opencode|tecnologia|algoritmo|hacker|digital|celular|windows|volume|arquivo\w*|pasta|servidor|\bapi\b|banco de dados|senha|login|download|upload|rede|wifi|bluetooth|notebook|placa de video|\bgpu\b|\bcpu\b|memoria ram"),
    ("money", r"dinheiro|dolar|euro|\breal\b|bitcoin|cripto\w*|economia|mercado|investimento|empresa|negocio|preco|salario|imposto|bolsa|financ\w*|lucro|inflacao|\bpix\b|banco|cartao|renda|venda|compra|barato|caro"),
    ("health", r"saude|doenca|virus|bacteria|cerebro|coracao|medico|remedio|\bdor\b|sangue|epilepsia|convulsao|neuronio|vacina|cancer|diabetes|hospital|corpo humano|dna|remedio|cirurgia|sintoma|ansiedade|depressao|sono|dieta|exercicio"),
    ("science", r"ciencia|fisica|quimica|matematica|equacao|atomo|molecula|energia|eletron|gravidade|teoria|experimento|pesquisa|estudo|cientista|calculo|numero|por cento|formula|elemento|reacao|velocidade da luz|espaco-tempo"),
    ("nature", r"clima|temperatura|chuva|sol|nuvem|tempestade|floresta|arvore|planta|flor|\bmar\b|oceano|praia|\brio\b|montanha|animal|cachorro|gato|passaro|peixe|natureza|terra|meio ambiente|reciclagem|tempo|previsao|vento|calor|frio"),
    ("music", r"musica|spotify|playlist|cancao|banda|cantor|album|audio|som|ritmo|guitarra|piano|bateria|vinil|fone|rock|pop|samba|funk|melodia|acorde"),
    ("food", r"comida|receita|cozinhar|prato|restaurante|pizza|hamburguer|cafe|bolo|pao|carne|fruta|jantar|almoco|lanche|bebida|sabor|tempero|queijo|chocolate|sobremesa"),
    ("travel", r"viagem|viajar|pais|cidade|mapa|turismo|hotel|voo|passagem|destino|estrada|mundo|geografia|capital|europa|brasil|estado|continente|fronteira|aeroporto"),
    ("vehicles", r"formula 1|formula um|\bcarro\w*|caminhao|\bmoto\w*|corrida|velocidade|motor|veiculo|aviao|navio|trem|piloto|pneu|aceleracao|drift"),
    ("games", r"jogo\w*|videogame|gamer|\bgame\b|fortnite|roblox|mario|playstation|xbox|steam|console|fase|personagem|nivel|pixel|rpg|minecraft"),
    ("sports", r"futebol|basquete|esporte|time|campeonato|copa|olimpiada|treino|academia|\bgol\b|placar|jogador|partida|corrida|atletismo|natacao"),
    ("news", r"noticia|jornal|politica|governo|presidente|eleicao|\blei\b|justica|manchete|senador|deputado|ministro|reforma|projeto de lei"),
)


def _norm_text(s):
    t = unicodedata.normalize("NFD", str(s or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def _topic_for(text, title=""):
    n = _norm_text((title or "") + " " + (text or ""))
    if re.search(r"buraco\w* negro|horizonte de eventos|espaguetific|singularidade|disco de acrecao|accretion", n):
        return "blackhole"
    if re.search(r"\bespaco\b|universo|galaxia|estrela\w*|planeta\w*|sistema solar|marte|jupiter|saturno|\blua\b|nasa|astronauta|foguete|cosmos|orbita|cometa|asteroide|eclipse|nebulosa|buraco negro|via lactea|telescopio|big bang", n):
        return "space"
    best, best_score = "concept", 0
    for key, pat in _TOPIC_RULES:
        score = len(re.findall(pat, n))
        if score > best_score:
            best, best_score = key, score
    return best


_STOP_WORDS = set(("para", "como", "porque", "quando", "onde", "entre", "sobre", "depois", "antes", "muito",
                   "pouco", "tambem", "ainda", "assim", "mais", "menos", "isso", "isto", "aquilo", "esse",
                   "essa", "este", "esta", "aquele", "aquela", "voce", "voces", "chefe", "jarvis", "pode",
                   "podem", "fazer", "coisa", "coisas", "tudo", "todo", "toda", "todos", "todas", "outro",
                   "outra", "outros", "outras", "porque", "entao", "agora", "hoje", "ontem", "amanha",
                   "meu", "minha", "seu", "sua", "nosso", "nossa", "ele", "ela", "eles", "elas", "com",
                   "sem", "uma", "uns", "umas", "dos", "das", "pelo", "pela", "que", "nao", "sim", "sao",
                   "era", "foi", "ser", "estar", "tem", "ter", "sido", "cada", "qual", "quais", "muito",
                   "grande", "pequeno", "novo", "nova", "primeiro", "segunda", "parte", "tipo", "forma"))


def _topic_keywords(text, limit=4):
    raw = re.sub(r"[^\wÀ-ÿ-]+", " ", str(text or ""))
    raw = str(text or "")
    words = re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9-]{3,}", raw)
    out = []
    seen = set()
    for w in words:
        nw = _norm_text(w)
        if nw in _STOP_WORDS or len(nw) < 4:
            continue
        if nw in seen:
            continue
        seen.add(nw)
        out.append(w.upper())
        if len(out) >= limit:
            break
    return out



class AgentOverlay(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("J.A.R.V.I.S. · Modo Agente")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setFocusPolicy(Qt.StrongFocus)
        scr = QApplication.primaryScreen()
        self.geo = scr.geometry() if scr else None
        if self.geo is not None:
            self.setGeometry(self.geo)
        self.W, self.H = (self.geo.width(), self.geo.height()) if self.geo else (1920, 1080)
        self.t0 = time.monotonic()
        self._last_tick = self.t0
        self.intro_t0 = time.monotonic()
        self.intro_total = 3.45
        self._intro_shown = False
        self._bg = None
        self.exit_rect = QRectF(0, 0, 0, 0)
        self._exiting = False

        self.state = "listening"
        self.levels = deque([0.04] * 56, maxlen=56)
        self.history = []
        self.current_jarvis_text = ""
        self.live_text = ""
        self.live_progress = 0.0
        self.live_t0 = -10.0
        self.last_user_t = -10.0

        # midia
        self.media_items = []
        self.media_images = {}
        self.media_titles = []
        self.media_kind = ""
        self.media_title = ""
        self.media_token = 0
        self.media_idx = 0
        self.media_prev = None
        self.media_fade = 1.0
        self.media_cycle = 0.0
        self.media_t0 = -10.0
        self.video_index = -1
        self.video_frame = None
        self.video_stop = threading.Event()
        self.video_thread = None
        self.media_status = "empty"
        self.topic_scene = ""
        self.topic_label = ""
        self.topic_title = ""
        self.topic_keywords = []
        self.topic_text = ""
        self.topic_t0 = -10.0

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        bound = False
        for _ in range(40):
            try:
                self.sock.bind(("127.0.0.1", PORT))
                bound = True
                break
            except Exception:
                time.sleep(0.1)
        self.sock_good = bound
        if not bound:
            alog("porta %d ocupada; overlay agente encerrando" % PORT)
            QTimer.singleShot(0, QApplication.instance().quit)
            return

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(33)
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        alog("agent overlay iniciado em %sx%s" % (self.W, self.H))

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._intro_shown:
            self._intro_shown = True
            self.intro_t0 = time.monotonic()

    # ------------------------------------------------------------------ fundo cache
    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.W, self.H = self.width(), self.height()
        self._bg = None

    def _build_bg(self):
        pm = QPixmap(self.W, self.H)
        g = QLinearGradient(0, 0, 0, self.H)
        g.setColorAt(0.0, QColor("#020a17"))
        g.setColorAt(0.42, QColor("#04162d"))
        g.setColorAt(0.78, QColor("#031124"))
        g.setColorAt(1.0, QColor("#01060e"))
        p = QPainter(pm)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.fillRect(0, 0, self.W, self.H, g)
        # brilho central/horizonte
        rg = QRadialGradient(QPointF(self.W * 0.5, self.H * 0.42), self.W * 0.58)
        rg.setColorAt(0.0, QColor(24, 112, 210, 115))
        rg.setColorAt(0.35, QColor(12, 62, 140, 70))
        rg.setColorAt(1.0, QColor(2, 8, 18, 0))
        p.fillRect(0, 0, self.W, self.H, rg)
        # grade tecnica
        p.setPen(QPen(QColor(95, 211, 255, 18), 1))
        step = max(48, self.W // 40)
        for x in range(0, self.W + step, step):
            p.drawLine(x, 0, x, self.H)
        for y in range(0, self.H + step, step):
            p.drawLine(0, y, self.W, y)
        # perspectiva no chao
        hy = self.H * 0.78
        p.setPen(QPen(QColor(70, 170, 255, 52), 1))
        for i in range(-18, 19):
            x2 = self.W * 0.5 + i * self.W * 0.065
            p.drawLine(int(self.W * 0.5 + i * 20), int(hy), int(x2), self.H)
        for k in range(12):
            yy = hy + (self.H - hy) * (k / 11.0) ** 1.7
            p.setPen(QPen(QColor(70, 170, 255, 26 + k * 2), 1))
            p.drawLine(0, int(yy), self.W, int(yy))
        # skyline holografico
        import random as _rnd
        rnd = _rnd.Random(42)
        bx = 0
        base_y = int(self.H * 0.78)
        while bx < self.W:
            bw = rnd.randint(int(self.W * 0.026), int(self.W * 0.058))
            bh = rnd.randint(int(self.H * 0.06), int(self.H * 0.24))
            top = base_y - bh
            sg = QLinearGradient(0, top, 0, base_y)
            sg.setColorAt(0.0, QColor(16, 62, 112, 105))
            sg.setColorAt(1.0, QColor(2, 9, 20, 190))
            p.setPen(QPen(QColor(80, 180, 255, 28), 1))
            p.setBrush(sg)
            p.drawRect(bx, top, bw, bh + 24)
            # janelas
            p.setPen(Qt.NoPen)
            for wy in range(top + 10, base_y - 4, 14):
                for wx in range(bx + 5, bx + bw - 4, 9):
                    if rnd.random() < 0.28:
                        p.setBrush(QColor(95, 211, 255, rnd.randint(18, 68)))
                        p.drawRect(wx, wy, 3, 5)
            bx += bw + rnd.randint(2, 9)
        p.end()
        return pm

    # ------------------------------------------------------------------ rede / eventos
    def drain_socket(self):
        for _ in range(240):
            try:
                data, _addr = self.sock.recvfrom(16384)
            except BlockingIOError:
                break
            except Exception:
                break
            try:
                self.on_message(json.loads(data.decode("utf-8", "replace")))
            except Exception:
                alog("msg invalida: %s" % traceback.format_exc().replace("\n", " | "))

    def add_bubble(self, role, text):
        text = " ".join(str(text or "").split()).strip()
        if not text:
            return False
        recent = self.history[-3:]
        if role == "user":
            if any(b["role"] == "user" and b["text"] == text for b in recent):
                return False
            self.last_user_t = time.monotonic()
        else:
            if any(b["role"] == "jarvis" and b["text"] == text for b in recent):
                return False
        self.history.append({"role": role, "text": text, "t0": time.monotonic(),
                             "time": time.strftime("%H:%M")})
        if len(self.history) > 60:
            self.history = self.history[-60:]
        return True

    def _apply_topic(self, text, title=""):
        raw = " ".join(str(text or "").split())
        if len(raw) < 6:
            return
        scene = _topic_for(raw, title)
        if scene == self.topic_scene and raw == self.topic_text:
            return
        self.topic_scene = scene
        self.topic_label = TOPIC_LABELS.get(scene, "VISUALIZAÇÃO DO TEMA")
        ttl = " ".join(str(title or "").split())
        if not ttl or ttl.lower() in ("mensagens", "notícias", "noticias"):
            ttl = raw[:78] + ("…" if len(raw) > 78 else "")
        self.topic_title = ttl
        self.topic_keywords = _topic_keywords(raw, 4)
        self.topic_text = raw
        self.topic_t0 = time.monotonic()

    def on_message(self, msg):
        t = msg.get("t")
        now = time.monotonic()
        if t == "lvl":
            try:
                v = max(0.0, min(1.0, float(msg.get("v", 0.0))))
                self.levels.append(v)
            except Exception:
                pass
        elif t == "state":
            s = str(msg.get("s") or "listening")
            self.state = s
            if s == "speaking":
                self.live_t0 = now
        elif t == "cap":
            who = msg.get("who", "user")
            text = " ".join(str(msg.get("text") or "").split())
            if who == "user":
                self.add_bubble("user", text)
                self.current_jarvis_text = ""
                self.live_progress = 0.0
            else:
                self.add_bubble("jarvis", text)
                self.current_jarvis_text = text
                self.live_text = text
                self.live_t0 = now
                self._apply_topic(text, "")
        elif t == "cap_live":
            text = " ".join(str(msg.get("text") or "").split())
            full = " ".join(str(msg.get("full") or text).split())
            if full and full != self.current_jarvis_text:
                self.add_bubble("jarvis", full)
                self.current_jarvis_text = full
                self.live_t0 = now
            if full:
                self.live_text = full
                self._apply_topic(full, "")
            try:
                pr = msg.get("progress")
                if pr is not None:
                    self.live_progress = max(0.0, min(1.0, float(pr)))
            except Exception:
                pass
        elif t == "info":
            title = str(msg.get("title") or "").strip()
            text = " ".join(str(msg.get("text") or "").split())
            if text:
                self.add_bubble("jarvis", text)
                self.current_jarvis_text = text
                self.live_text = text
                self.live_t0 = now
            self._apply_topic(text, title)
            media = msg.get("media") or []
            self.set_media(media if isinstance(media, list) else [], title)
            self.live_progress = 0.0
        elif t == "layout":
            if str(msg.get("m") or "compact") == "compact":
                self.set_media([], "")
        elif t == "reset":
            self.live_text = ""
            self.current_jarvis_text = ""
            self.live_progress = 0.0
            self.state = "listening"
            self.topic_scene = ""
            self.topic_label = ""
            self.topic_title = ""
            self.topic_keywords = []
            self.topic_text = ""
            self.set_media([], "")
        elif t in ("quit", "agent_off"):
            self.timer.stop()
            QApplication.instance().quit()

    # ------------------------------------------------------------------ midia
    def set_media(self, media, title=""):
        media = [m for m in (media or []) if isinstance(m, dict) and m.get("src")][:4]
        if not media:
            self.media_token += 1
            try:
                self.video_stop.set()
            except Exception:
                pass
            self.media_items = []
            self.media_images = {}
            self.media_titles = []
            self.media_kind = ""
            self.media_title = ""
            self.video_frame = None
            self.video_index = -1
            self.media_status = "empty"
            self.media_prev = None
            self.media_fade = 1.0
            return
        self.media_token += 1
        token = self.media_token
        try:
            self.video_stop.set()
        except Exception:
            pass
        self.media_items = media
        self.media_images = {}
        self.media_titles = [str(m.get("title") or title or "") for m in media]
        self.media_title = str(title or self.media_titles[0] or "")
        self.media_kind = str(media[0].get("kind") or "image")
        self.media_idx = 0
        self.media_prev = None
        self.media_fade = 1.0
        self.media_cycle = 0.0
        self.media_t0 = time.monotonic()
        self.video_frame = None
        self.video_index = -1
        self.media_status = "loading"
        started_video = False
        for idx, item in enumerate(media):
            src = str(item.get("src") or "")
            kind = str(item.get("kind") or "image")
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
                    self.video_thread = threading.Thread(target=self._video_worker,
                                                         args=(how, ref, token, self.video_stop), daemon=True)
                    self.video_thread.start()
            else:
                threading.Thread(target=self._image_worker,
                                 args=((ref if how == "url" else ("file", ref)), token, idx), daemon=True).start()

    def _image_worker(self, source, token, idx):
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
                if self.media_status != "ok":
                    self.media_status = "ok"
        except Exception as e:
            if token == self.media_token:
                alog("imagem falhou (%s): %s" % (str(source)[:80], e))

    def _video_worker(self, how, ref, token, stop_evt):
        path = ref
        try:
            if how == "url":
                os.makedirs(MEDIA_CACHE, exist_ok=True)
                import hashlib
                ext = os.path.splitext(ref.split("?")[0])[1].lower()
                if ext not in VIDEO_EXT:
                    ext = ".mp4"
                tmp = os.path.join(MEDIA_CACHE, hashlib.sha1(ref.encode("utf-8")).hexdigest() + ext)
                if not (os.path.exists(tmp) and os.path.getsize(tmp) > 1000):
                    import urllib.request
                    req = urllib.request.Request(ref, headers={"User-Agent": "Mozilla/5.0 Jarvis/2.0", "Accept": "*/*"})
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
                        if w > 1280:
                            import numpy as np
                            step = max(1, w // 1280)
                            arr = np.ascontiguousarray(arr[::step, ::step, :])
                            h, w, _ = arr.shape
                        img = QImage(arr.data, w, h, 3 * w, QImage.Format_RGB888).copy()
                        if stop_evt.is_set() or token != self.media_token:
                            break
                        self.video_frame = img
                        if self.media_status != "ok":
                            self.media_status = "ok"
                        dt = time.monotonic() - t0
                        time.sleep(max(0.0, 1.0 / 25.0 - dt))
                if self.media_status != "ok":
                    self.media_status = "ok"
        except Exception as e:
            if token == self.media_token and self.media_status != "ok":
                self.media_status = "error"
            alog("video falhou: %s" % e)

    # ------------------------------------------------------------------ loop
    def tick(self):
        self.drain_socket()
        now = time.monotonic()
        dt = min(0.08, max(0.0, now - self._last_tick))
        self._last_tick = now
        # niveis decaem quando sem evento
        self.levels.append(max(0.0, self.levels[-1] * 0.82))
        if self.media_items and self.media_kind == "video" and self.video_index == 0 and self.video_frame is None:
            pass
        if self.media_items:
            self.media_cycle += dt
            keys = sorted(self.media_images.keys())
            if self.media_idx not in self.media_images and self.video_frame is None and keys:
                self.media_idx = keys[0]
                self.media_prev = None
                self.media_fade = 1.0
            if len(keys) > 1 and self.media_cycle >= 6.0 and self.video_index < 0:
                self.media_cycle = 0.0
                try:
                    pos = keys.index(self.media_idx)
                except Exception:
                    pos = 0
                self.media_prev = self.media_images.get(self.media_idx)
                self.media_idx = keys[(pos + 1) % len(keys)]
                self.media_fade = 0.0
            if self.media_fade < 1.0:
                self.media_fade = min(1.0, self.media_fade + dt / 0.55)
        self.update()

    def _intro_skip(self):
        if (time.monotonic() - self.intro_t0) < self.intro_total:
            self.intro_t0 = time.monotonic() - self.intro_total - 1.0
            self.update()
            return True
        return False

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Escape:
            self._request_exit()
            return
        if self._intro_skip():
            return
        super().keyPressEvent(ev)

    def mousePressEvent(self, ev):
        if self._intro_skip():
            return
        if self.exit_rect.contains(ev.position()):
            self._request_exit()
            return
        super().mousePressEvent(ev)

    def _request_exit(self):
        if self._exiting:
            return
        self._exiting = True
        alog("saida solicitada pelo overlay")
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.sendto(json.dumps({"t": "agent_off", "reason": "overlay"}).encode("utf-8"), ("127.0.0.1", CTRL_PORT))
            s.close()
        except Exception:
            pass
        QTimer.singleShot(900, QApplication.instance().quit)

    # ------------------------------------------------------------------ desenho
    def _font(self, size, bold=False, family="Segoe UI", spacing=0.0):
        f = QFont(family, int(size))
        f.setBold(bool(bold))
        if spacing:
            f.setLetterSpacing(QFont.AbsoluteSpacing, float(spacing))
        return f

    def _panel(self, p, rect, title=None, accent=CY, alpha=235, title_right=None):
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        r = 10.0
        path = QPainterPath()
        # cantos cortados estilo HUD
        path.moveTo(x, y)
        path.lineTo(x + w - 16, y)
        path.lineTo(x + w, y + 16)
        path.lineTo(x + w, y + h)
        path.lineTo(x + 16, y + h)
        path.lineTo(x, y + h - 16)
        path.closeSubpath()
        g = QLinearGradient(x, y, x, y + h)
        g.setColorAt(0.0, qcolor("#071c33", alpha))
        g.setColorAt(0.55, qcolor("#041326", alpha))
        g.setColorAt(1.0, qcolor("#020b18", alpha))
        p.setPen(QPen(qcolor(accent, 78), 1.2))
        p.setBrush(g)
        p.drawPath(path)
        # linha de destaque superior/inferior
        p.setPen(QPen(qcolor(accent, 190), 1.6))
        p.drawLine(QPointF(x + 14, y + 1), QPointF(x + 74, y + 1))
        p.setPen(QPen(qcolor(accent, 115), 1.2))
        p.drawLine(QPointF(x + w - 84, y + h - 1), QPointF(x + w - 14, y + h - 1))
        if title:
            p.setFont(self._font(8.5, True, spacing=1.4))
            fm_t = QFontMetrics(p.font())
            tw = max(36.0, w - (188.0 if title_right else 30.0))
            p.setPen(qcolor(CY2, 225))
            p.drawText(QRectF(x + 16, y + 9, tw, 20), Qt.AlignVCenter | Qt.AlignLeft,
                       fm_t.elidedText(title, Qt.ElideRight, int(tw)))
            if title_right:
                p.setFont(self._font(7.5, False, "Consolas", 0.6))
                p.setPen(qcolor(DIM, 195))
                p.drawText(QRectF(x + w - 172, y + 9, 158, 20), Qt.AlignVCenter | Qt.AlignRight,
                           QFontMetrics(p.font()).elidedText(str(title_right), Qt.ElideRight, 154))
            p.setPen(QPen(qcolor(accent, 34), 1.0))
            p.drawLine(QPointF(x + 14, y + 32), QPointF(x + w - 14, y + 32))

    def _wave(self, p, x, y, w, h, alpha=220, bars=42, active_boost=1.0):
        vals = list(self.levels)
        n = len(vals)
        gap = max(2.0, w / (bars * 4.0))
        bw = (w - (bars - 1) * gap) / bars
        speaking = self.state in ("speaking", "recording", "thinking", "wake")
        for i in range(bars):
            idx = min(n - 1, int(i / max(1, bars - 1) * (n - 1)))
            base = vals[idx] if speaking else 0.06 + 0.05 * (0.5 + 0.5 * math.sin(i * 0.7 + time.monotonic() * 2.0))
            v = max(0.04, min(1.0, base * (1.35 if speaking else 0.7) * active_boost))
            bh = max(2.0, h * (0.16 + 0.84 * v))
            bx = x + i * (bw + gap)
            by = y + (h - bh) / 2.0
            g = QLinearGradient(0, by, 0, by + bh)
            g.setColorAt(0.0, qcolor(CY2, alpha))
            g.setColorAt(0.55, qcolor(CY, int(alpha * 0.85)))
            g.setColorAt(1.0, qcolor(CY3, int(alpha * 0.35)))
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(QRectF(bx, by, bw, bh), max(1.0, bw / 2.0), max(1.0, bw / 2.0))

    def paintEvent(self, ev):
        if not self.sock_good:
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        intro_age = max(0.0, time.monotonic() - self.intro_t0)
        reveal = ease_out_cubic(max(0.0, min(1.0, (intro_age - (self.intro_total - 1.05)) / 0.95)))
        if reveal <= 0.001:
            p.fillRect(self.rect(), QColor("#01050c"))
            self._draw_intro(p, intro_age, 1.0)
            p.end()
            return
        if reveal < 0.999:
            p.setOpacity(reveal)
        if self._bg is None or self._bg.width() != self.W or self._bg.height() != self.H:
            self._bg = self._build_bg()
        p.drawPixmap(0, 0, self._bg)
        t = time.monotonic() - self.t0

        W, H = float(self.W), float(self.H)
        margin = max(18.0, W * 0.014)
        gap = 14.0
        top_h = 72.0
        bottom_h = 40.0
        ctop = top_h + 12.0
        cbottom = H - bottom_h - 10.0
        left_w = max(210.0, min(276.0, W * 0.145))
        right_w = max(330.0, min(440.0, W * 0.232))
        left_r = QRectF(margin, ctop, left_w, cbottom - ctop)
        right_r = QRectF(W - margin - right_w, ctop, right_w, cbottom - ctop)
        cx0 = left_r.right() + gap
        cx1 = right_r.left() - gap
        cw = max(320.0, cx1 - cx0)

        self._draw_topbar(p, W, H, t)
        self._draw_left(p, left_r, t)
        self._draw_right(p, right_r, t)
        self._draw_center(p, cx0, ctop, cw, cbottom - ctop, t)
        self._draw_bottom(p, W, H, t)
        # linha de scan global
        sy = (t * 46.0) % H
        sg = QLinearGradient(0, sy - 40, 0, sy + 40)
        sg.setColorAt(0.0, QColor(95, 211, 255, 0))
        sg.setColorAt(0.5, QColor(95, 211, 255, 18))
        sg.setColorAt(1.0, QColor(95, 211, 255, 0))
        p.fillRect(0, int(sy - 40), int(W), 80, sg)
        if reveal < 0.999:
            p.setOpacity(1.0)
            self._draw_intro(p, intro_age, 1.0 - reveal)
        p.end()

    # ------------------------------------------------------------------ introducao animada (boot)
    def _draw_intro(self, p, age, alpha):
        alpha = max(0.0, min(1.0, float(alpha)))
        if alpha <= 0.001:
            return
        W, H = float(self.W), float(self.H)
        p.save()
        p.setOpacity(alpha)
        # fundo de boot (azul profundo -> preto) com brilho central
        bg = QLinearGradient(0, 0, 0, H)
        bg.setColorAt(0.0, QColor("#01040b"))
        bg.setColorAt(0.45, QColor("#031326"))
        bg.setColorAt(1.0, QColor("#01040a"))
        p.fillRect(QRectF(0, 0, W, H), bg)
        cx, cy = W * 0.5, H * 0.455
        R = min(W, H) * 0.155
        rg = QRadialGradient(QPointF(cx, cy), R * 4.2)
        rg.setColorAt(0.0, qcolor("#37b8ff", 85))
        rg.setColorAt(0.3, qcolor("#145fc4", 40))
        rg.setColorAt(1.0, qcolor("#041326", 0))
        p.fillRect(QRectF(0, 0, W, H), rg)
        # grade de fundo
        p.setPen(QPen(qcolor(CY, 14), 1.0))
        step = max(52, int(W / 34))
        for gx in range(0, int(W) + step, step):
            p.drawLine(gx, 0, gx, int(H))
        for gy in range(0, int(H) + step, step):
            p.drawLine(0, gy, int(W), gy)
        p.setPen(QPen(qcolor(CY, 30), 1.0))
        # horizonte/anel de chao
        p.drawEllipse(QPointF(cx, cy + R * 2.15), R * 3.4, R * 0.55)
        p.drawEllipse(QPointF(cx, cy + R * 2.15), R * 2.5, R * 0.4)

        prog = ease_out_cubic(max(0.0, min(1.0, age / 2.15)))
        # aneis externos sendo desenhados
        for k, (mult, wid, al, speed, sweep) in enumerate((
                (2.25, 1.4, 95, 36, 220), (1.88, 2.0, 135, -28, 250), (1.55, 1.3, 100, 44, 280))):
            rr = R * mult
            pen = QPen(qcolor(CY if k != 1 else CY2, int(al * min(1.0, age / 0.5 + 0.2))), wid)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            span = int(sweep * prog * 16)
            start = int((age * speed + k * 80) * 16)
            p.drawArc(QRectF(cx - rr, cy - rr, rr * 2, rr * 2), start, -span)
            p.drawArc(QRectF(cx - rr, cy - rr, rr * 2, rr * 2), start + 180 * 16, -span)
        # ticks ao redor
        if age > 0.15:
            p.setPen(QPen(qcolor(CY2, int(125 * min(1.0, (age - 0.15) / 0.5))), 1.2))
            for i in range(96):
                ang = i / 96.0 * math.pi * 2.0 + age * 0.05
                r1 = R * 2.38
                r2 = r1 + (9 if i % 8 == 0 else 4)
                p.drawLine(QPointF(cx + math.cos(ang) * r1, cy + math.sin(ang) * r1),
                           QPointF(cx + math.cos(ang) * r2, cy + math.sin(ang) * r2))
        # orbe central crescendo
        orb_e = ease_out_cubic(max(0.0, min(1.0, (age - 0.15) / 1.25)))
        rr_orb = R * (0.18 + 0.82 * orb_e)
        if orb_e > 0.01:
            glow = QRadialGradient(QPointF(cx, cy), rr_orb * 2.6)
            glow.setColorAt(0.0, qcolor("#8de9ff", int(130 * orb_e)))
            glow.setColorAt(0.35, qcolor("#2f8cff", int(65 * orb_e)))
            glow.setColorAt(1.0, qcolor("#0a2b70", 0))
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(cx, cy), rr_orb * 2.6, rr_orb * 2.6)
            og = QRadialGradient(QPointF(cx - rr_orb * 0.3, cy - rr_orb * 0.34), rr_orb * 1.4)
            og.setColorAt(0.0, qcolor("#effdff", int(250 * orb_e)))
            og.setColorAt(0.25, qcolor("#7fe4ff", int(240 * orb_e)))
            og.setColorAt(0.55, qcolor("#1979e8", int(225 * orb_e)))
            og.setColorAt(1.0, qcolor("#04153a", int(235 * orb_e)))
            p.setPen(QPen(qcolor(CY2, int(190 * orb_e)), 1.8))
            p.setBrush(og)
            p.drawEllipse(QPointF(cx, cy), rr_orb, rr_orb)
            # arcos internos girando
            p.setBrush(Qt.NoBrush)
            for k in range(3):
                pen = QPen(qcolor("#e8fdff", int(120 * orb_e)), 1.3)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                a0 = (age * (70 + k * 30) * (1 if k % 2 == 0 else -1) + k * 110) % 360
                p.drawArc(QRectF(cx - rr_orb, cy - rr_orb, rr_orb * 2, rr_orb * 2), int(a0 * 16), int((78 - k * 12) * 16))
            # linha de luz horizontal
            lw = rr_orb * (2.6 + 0.25 * math.sin(age * 5.0))
            lg = QLinearGradient(cx - lw, 0, cx + lw, 0)
            lg.setColorAt(0.0, qcolor(CY2, 0))
            lg.setColorAt(0.5, qcolor("#eaffff", int(190 * orb_e)))
            lg.setColorAt(1.0, qcolor(CY2, 0))
            p.setPen(QPen(QBrush(lg), 1.8))
            p.drawLine(QPointF(cx - lw, cy), QPointF(cx + lw, cy))
            # faisca vertical
            lgv = QLinearGradient(0, cy - rr_orb * 1.5, 0, cy + rr_orb * 1.5)
            lgv.setColorAt(0.0, qcolor(CY, 0))
            lgv.setColorAt(0.5, qcolor("#eaffff", int(110 * orb_e)))
            lgv.setColorAt(1.0, qcolor(CY, 0))
            p.setPen(QPen(QBrush(lgv), 1.2))
            p.drawLine(QPointF(cx, cy - rr_orb * 1.5), QPointF(cx, cy + rr_orb * 1.5))
        # particulas
        for i in range(34):
            ang = age * (0.25 + (i % 5) * 0.07) + i * 1.37
            rad = R * (1.7 + 1.9 * ((i * 37 % 100) / 100.0)) * (0.5 + 0.5 * prog)
            px = cx + math.cos(ang) * rad
            py = cy + math.sin(ang) * rad * 0.52
            al = int((40 + 140 * (0.5 + 0.5 * math.sin(age * 2.5 + i))) * prog)
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor(CY2 if i % 3 else "#a78bfa", al))
            p.drawEllipse(QPointF(px, py), 1.5 + (i % 3) * 0.5, 1.5 + (i % 3) * 0.5)

        # titulo J.A.R.V.I.S. (aparece cedo, com espacamento abrindo)
        title_e = ease_out_cubic(max(0.0, min(1.0, age / 0.65)))
        p.setFont(self._font(32, True, spacing=6.0 + 4.0 * (1.0 - title_e)))
        p.setPen(qcolor("#f4fdff", int(245 * title_e)))
        p.drawText(QRectF(cx - 420, cy - R * 2.95, 840, 44), Qt.AlignCenter, "J.A.R.V.I.S.")
        p.setFont(self._font(9, True, spacing=3.2))
        p.setPen(qcolor(CY, int(205 * title_e)))
        p.drawText(QRectF(cx - 420, cy - R * 2.95 + 42, 840, 20), Qt.AlignCenter,
                   "JUST A RATHER VERY INTELLIGENT SYSTEM")
        # linha decorativa
        if title_e > 0.1:
            lw = R * 2.8 * title_e
            lg = QLinearGradient(cx - lw, 0, cx + lw, 0)
            lg.setColorAt(0.0, qcolor(CY, 0))
            lg.setColorAt(0.5, qcolor(CY2, int(170 * title_e)))
            lg.setColorAt(1.0, qcolor(CY, 0))
            p.setPen(QPen(QBrush(lg), 1.2))
            p.drawLine(QPointF(cx - lw, cy - R * 2.95 + 68), QPointF(cx + lw, cy - R * 2.95 + 68))

        # MODO AGENTE (revela no meio do boot)
        ma_e = ease_out_cubic(max(0.0, min(1.0, (age - 0.85) / 0.65)))
        if ma_e > 0.01:
            p.setFont(self._font(21, True, spacing=7.0))
            p.setPen(qcolor("#f2fcff", int(242 * ma_e)))
            p.drawText(QRectF(cx - 500, cy + R * 2.3, 1000, 34), Qt.AlignCenter, "MODO AGENTE")
            p.setFont(self._font(8.5, True, spacing=2.4))
            p.setPen(qcolor(CY, int(218 * ma_e)))
            p.drawText(QRectF(cx - 560, cy + R * 2.3 + 34, 1120, 18), Qt.AlignCenter,
                       "FOCO TOTAL NO CHEFE   ·   PESQUISA PROFUNDA   ·   INTERFACE EM TELA CHEIA")
            p.setPen(QPen(qcolor(CY, int(70 * ma_e)), 1.0))
            p.drawLine(QPointF(cx - 300 * ma_e, cy + R * 2.3 - 10), QPointF(cx + 300 * ma_e, cy + R * 2.3 - 10))

        # log de boot (maquina de escrever)
        log_lines = (
            (0.18, "INICIALIZANDO NÚCLEO HOLOGRÁFICO"),
            (0.55, "SINCRONIZANDO SENSORES E MEMÓRIA"),
            (0.92, "CARREGANDO PROTOCOLO MODO AGENTE"),
            (1.29, "ATIVANDO INTERFACE EM TELA CHEIA"),
            (1.66, "FOCO TOTAL NO CHEFE: ONLINE"),
        )
        lx = cx - min(390.0, W * 0.32)
        ly = H * 0.705
        f_log = self._font(10.5, False, "Consolas", 0.4)
        fm_log = QFontMetrics(f_log)
        for t_start, label in log_lines:
            if age < t_start:
                continue
            typed = int(max(0, min(len(label), (age - t_start) / 0.018)))
            done = typed >= len(label)
            a = min(1.0, (age - t_start) / 0.16)
            p.setFont(f_log)
            p.setPen(qcolor(CY2 if done else CY, int((215 if done else 170) * a)))
            prefix = "› "
            text = prefix + label[:typed] + ("█" if (not done and int(age * 8) % 2 == 0) else "")
            p.drawText(QRectF(lx, ly, 760, 18), Qt.AlignVCenter | Qt.AlignLeft, text)
            if done:
                p.setPen(qcolor(GREEN, int(205 * a)))
                p.drawText(QRectF(lx + 650, ly, 120, 18), Qt.AlignVCenter | Qt.AlignRight, "[ OK ]")
            ly += 21.0

        # barra de progresso
        bar_e = ease_out_cubic(max(0.0, min(1.0, (age - 0.15) / 2.0)))
        bw = min(640.0, W * 0.52)
        bx, by = cx - bw / 2.0, H * 0.925
        p.setFont(self._font(8, True, spacing=2.0))
        p.setPen(qcolor(DIM, 205))
        p.drawText(QRectF(bx, by - 24, bw, 16), Qt.AlignVCenter | Qt.AlignLeft, "CARREGANDO MODO AGENTE")
        p.setPen(qcolor(CY2, 220))
        p.drawText(QRectF(bx, by - 24, bw, 16), Qt.AlignVCenter | Qt.AlignRight, "%d%%" % int(bar_e * 100))
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor("#ffffff", 22))
        p.drawRoundedRect(QRectF(bx, by, bw, 5), 2.5, 2.5)
        if bar_e > 0.005:
            fg = QLinearGradient(bx, 0, bx + bw, 0)
            fg.setColorAt(0.0, qcolor("#2f8cff", 235))
            fg.setColorAt(0.55, qcolor(CY, 245))
            fg.setColorAt(1.0, qcolor("#d9fbff", 250))
            p.setBrush(fg)
            fh = 5.0 + 1.2 * math.sin(age * 6.0)
            p.drawRoundedRect(QRectF(bx, by - 0.6 * (fh - 5.0), bw * bar_e, fh), fh / 2.0, fh / 2.0)
            p.setBrush(qcolor("#ffffff", 235))
            p.drawEllipse(QPointF(bx + bw * bar_e, by + 2.5), 4.5, 4.5)
        # brilho que atravessa a barra
        if bar_e > 0.02:
            sw = 90.0
            sx = bx + ((age * 260.0) % (bw * bar_e + sw)) - sw
            sg2 = QLinearGradient(sx, 0, sx + sw, 0)
            sg2.setColorAt(0.0, QColor(255, 255, 255, 0))
            sg2.setColorAt(0.5, QColor(255, 255, 255, 120))
            sg2.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(sg2)
            p.save()
            cl = QPainterPath()
            cl.addRoundedRect(QRectF(bx, by - 1, max(2.0, bw * bar_e), 7), 3.5, 3.5)
            p.setClipPath(cl)
            p.drawRect(QRectF(sx, by - 1, sw, 7))
            p.restore()

        # rodape de boot + decoracoes de canto
        p.setFont(self._font(7.5, True, spacing=1.8))
        p.setPen(qcolor(DIM, 165))
        p.drawText(QRectF(28, 22, 520, 16), Qt.AlignVCenter | Qt.AlignLeft, "J.A.R.V.I.S.  //  SYSTEM BOOT SEQUENCE")
        p.drawText(QRectF(W - 430, H - 34, 402, 16), Qt.AlignVCenter | Qt.AlignRight,
                   "CLIQUE OU PRESSIONE QUALQUER TECLA PARA PULAR")
        p.setPen(QPen(qcolor(CY, 110), 1.5))
        for px, py, sx, sy in ((22, 22, 1, 1), (W - 22, 22, -1, 1), (22, H - 22, 1, -1), (W - 22, H - 22, -1, -1)):
            p.drawLine(QPointF(px, py), QPointF(px + 24 * sx, py))
            p.drawLine(QPointF(px, py), QPointF(px, py + 24 * sy))
        # clarão final antes do reveal
        if age > 1.85:
            fl = max(0.0, 1.0 - abs(age - 2.15) / 0.42)
            if fl > 0.001:
                fg2 = QRadialGradient(QPointF(cx, cy), R * 4.5)
                fg2.setColorAt(0.0, qcolor("#bff5ff", int(95 * fl)))
                fg2.setColorAt(0.45, qcolor("#2f8cff", int(38 * fl)))
                fg2.setColorAt(1.0, qcolor("#2f8cff", 0))
                p.setPen(Qt.NoPen)
                p.setBrush(fg2)
                p.drawRect(QRectF(0, 0, W, H))
        p.restore()

    # ------------------------------------------------------------------ topo
    def _draw_topbar(self, p, W, H, t):
        h = 66.0
        # brilho da linha
        p.setPen(QPen(qcolor(CY, 90), 1.2))
        p.drawLine(QPointF(18, h), QPointF(W - 18, h))
        lg = QLinearGradient(0, h - 1, W, h - 1)
        lg.setColorAt(0.0, QColor(95, 211, 255, 0))
        lg.setColorAt(0.5, QColor(95, 211, 255, 125))
        lg.setColorAt(1.0, QColor(95, 211, 255, 0))
        p.setPen(QPen(QBrush(lg), 2.0))
        p.drawLine(QPointF(0, h), QPointF(W, h))
        # logo
        cx, cy = 48.0, 34.0
        for rr, al in ((26, 70), (19, 110)):
            p.setPen(QPen(qcolor(CY, al), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), rr, rr)
        ang = t * 48.0
        p.setPen(QPen(qcolor(CY2, 190), 1.4))
        for k in range(3):
            p.drawArc(QRectF(cx - 22, cy - 22, 44, 44), int((ang + k * 120) * 16), int(74 * 16))
        rg = QRadialGradient(QPointF(cx, cy), 12)
        rg.setColorAt(0.0, QColor(255, 255, 255, 255))
        rg.setColorAt(0.45, qcolor(CY, 245))
        rg.setColorAt(1.0, qcolor(CY3, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(rg)
        p.drawEllipse(QPointF(cx, cy), 12, 12)
        # nome
        p.setFont(self._font(21, True, spacing=3.0))
        p.setPen(qcolor("#f2fbff", 248))
        p.drawText(QRectF(86, 12, 280, 30), Qt.AlignVCenter | Qt.AlignLeft, "J.A.R.V.I.S.")
        p.setFont(self._font(8, True, spacing=1.9))
        p.setPen(qcolor(CY, 200))
        p.drawText(QRectF(88, 40, 320, 16), Qt.AlignVCenter | Qt.AlignLeft, "MODO AGENTE  ·  FOCO TOTAL NO CHEFE")
        # relogio central
        now = time.localtime()
        p.setFont(self._font(26, True, "Consolas", 1.2))
        p.setPen(qcolor("#f2fcff", 245))
        p.drawText(QRectF(W * 0.5 - 130, 8, 260, 32), Qt.AlignCenter, time.strftime("%H:%M:%S", now))
        p.setFont(self._font(8, False, "Consolas", 1.2))
        p.setPen(qcolor(DIM, 210))
        try:
            import datetime as _dt
            dtxt = _dt.datetime.now().strftime("%a, %d %b %Y").upper()
        except Exception:
            dtxt = time.strftime("%d/%m/%Y")
        p.drawText(QRectF(W * 0.5 - 200, 40, 400, 16), Qt.AlignCenter, dtxt)
        # chips a direita
        bx = W - 270.0
        chips = (("SISTEMA ONLINE", GREEN), ("OPENCODE FREE", CY), ("MIC ATIVO", CY))
        p.setFont(self._font(8, True, spacing=1.0))
        for label, col in chips:
            fm = QFontMetrics(p.font())
            tw = fm.horizontalAdvance(label) + 30
            bx -= tw + 8
            rr = QRectF(bx, 20, tw, 26)
            p.setPen(QPen(qcolor(col, 95), 1.0))
            p.setBrush(qcolor("#04182a", 190))
            p.drawRoundedRect(rr, 13, 13)
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor(col, 235))
            bl = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(t * 4.5 + bx * 0.01))
            p.drawEllipse(QPointF(bx + 12, 33), 3.0, 3.0)
            p.setPen(qcolor("#dff5ff", 230))
            p.drawText(rr.adjusted(20, 0, -6, 0), Qt.AlignVCenter | Qt.AlignLeft, label)
        # botao sair
        er = QRectF(W - 215.0, 54.0, 195.0, 12.0)
        self.exit_rect = QRectF(W - 232.0, 10.0, 214.0, 34.0)
        p.setFont(self._font(8, True, spacing=1.2))
        p.setPen(qcolor(RED, 205))
        p.drawText(self.exit_rect, Qt.AlignVCenter | Qt.AlignRight, "SAIR DO MODO AGENTE  ·  ESC")
        p.setPen(Qt.NoPen)

    # ------------------------------------------------------------------ lateral esquerda
    def _draw_left(self, p, rect, t):
        self._panel(p, rect, "CONTROLE", title_right="J.A.R.V.I.S. OS")
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        # navegacao
        items = (("◈", "Visão geral", False), ("✉", "Mensagens", False), ("♫", "Música", False),
                 ("◉", "Sistema", False), ("⬡", "Dispositivos", False), ("✦", "Pesquisa profunda", False),
                 ("⚙", "Configurações", False), ("◎", "Modo Agente", True))
        iy = y + 46.0
        p.setFont(self._font(11, False))
        for i, (ico, label, active) in enumerate(items):
            rr = QRectF(x + 12, iy, w - 24, 34)
            if active:
                gg = QLinearGradient(rr.x(), 0, rr.right(), 0)
                gg.setColorAt(0.0, qcolor(CY, 92))
                gg.setColorAt(0.6, qcolor(CY, 26))
                gg.setColorAt(1.0, qcolor(CY, 0))
                p.setPen(QPen(qcolor(CY, 130), 1.0))
                p.setBrush(gg)
                p.drawRoundedRect(rr, 6, 6)
                p.setPen(Qt.NoPen)
                p.setBrush(qcolor(CY2, 240))
                p.drawRoundedRect(QRectF(x + 10, iy + 6, 3, 22), 2, 2)
            p.setFont(self._font(11, active, "Segoe UI Symbol"))
            p.setPen(qcolor(CY2 if active else DIM, 235 if active else 155))
            p.drawText(QRectF(x + 24, iy, 24, 34), Qt.AlignVCenter | Qt.AlignCenter, ico)
            p.setFont(self._font(10, active))
            p.setPen(qcolor(WHITE if active else "#9cc0d9", 235 if active else 170))
            p.drawText(QRectF(x + 50, iy, w - 70, 34), Qt.AlignVCenter | Qt.AlignLeft, label)
            iy += 38.0
        # separador
        p.setPen(QPen(qcolor(CY, 45), 1.0))
        p.drawLine(QPointF(x + 16, iy + 6), QPointF(x + w - 16, iy + 6))
        # telemetria
        ty = iy + 20.0
        p.setFont(self._font(8, True, spacing=1.4))
        p.setPen(qcolor(CY2, 205))
        p.drawText(QRectF(x + 16, ty, w - 32, 18), Qt.AlignVCenter | Qt.AlignLeft, "TELEMETRIA DO SISTEMA")
        ty += 24.0
        tele = (("CPU", 0.46 + 0.11 * math.sin(t * 0.9), "46%", CY),
                ("MEMÓRIA", 0.62 + 0.04 * math.sin(t * 0.4 + 1), "62%", CY3),
                ("REDE", 0.74 + 0.14 * math.sin(t * 1.3 + 2), "74%", GREEN),
                ("GPU", 0.36 + 0.18 * math.sin(t * 0.7 + 0.6), "36%", GOLD))
        for name, val, _lbl, col in tele:
            val = max(0.05, min(1.0, val))
            p.setFont(self._font(8, True, spacing=1.0))
            p.setPen(qcolor(DIM, 210))
            p.drawText(QRectF(x + 16, ty, 64, 18), Qt.AlignVCenter | Qt.AlignLeft, name)
            bar = QRectF(x + 82, ty + 6, w - 140, 6)
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor("#ffffff", 22))
            p.drawRoundedRect(bar, 3, 3)
            gg = QLinearGradient(bar.x(), 0, bar.right(), 0)
            gg.setColorAt(0.0, qcolor(col, 200))
            gg.setColorAt(1.0, qcolor(CY2, 235))
            p.setBrush(gg)
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), bar.width() * val, bar.height()), 3, 3)
            p.setFont(self._font(9, True, "Consolas", 0.5))
            p.setPen(qcolor("#e8f8ff", 225))
            p.drawText(QRectF(x + w - 52, ty, 36, 18), Qt.AlignVCenter | Qt.AlignRight, "%d%%" % int(val * 100))
            ty += 28.0
        # grafico decorativo
        gy = ty + 6.0
        gh = max(90.0, (y + h) - gy - 86.0)
        gr = QRectF(x + 14, gy, w - 28, gh)
        p.setPen(QPen(qcolor(CY, 26), 1.0))
        p.setBrush(qcolor("#020c1a", 150))
        p.drawRoundedRect(gr, 6, 6)
        p.setFont(self._font(7, True, spacing=1.0))
        p.setPen(qcolor(DIM, 185))
        p.drawText(QRectF(gr.x() + 8, gr.y() + 4, gr.width() - 16, 14), Qt.AlignVCenter | Qt.AlignLeft, "ATIVIDADE NEURAL")
        # grafico de linha
        pts = []
        for i in range(28):
            vx = gr.x() + 8 + (gr.width() - 16) * i / 27.0
            vy = gr.y() + gr.height() * 0.72 - (0.16 + 0.18 * math.sin(i * 0.55 + t * 1.5) + 0.08 * math.sin(i * 1.3 + t * 2.2)) * gr.height() * 0.62
            pts.append(QPointF(vx, vy))
        path = QPainterPath()
        path.moveTo(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(qcolor(CY, 185), 1.6))
        p.drawPath(path)
        # area preenchida
        area = QPainterPath(path)
        area.lineTo(pts[-1].x(), gr.bottom() - 6)
        area.lineTo(pts[0].x(), gr.bottom() - 6)
        area.closeSubpath()
        ag = QLinearGradient(0, gr.top(), 0, gr.bottom())
        ag.setColorAt(0.0, qcolor(CY, 55))
        ag.setColorAt(1.0, qcolor(CY, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(ag)
        p.drawPath(area)
        # mini cartao inferior
        cy2 = y + h - 70.0
        p.setFont(self._font(8, True, spacing=1.4))
        p.setPen(qcolor(CY2, 205))
        p.drawText(QRectF(x + 16, cy2, w - 32, 16), Qt.AlignVCenter | Qt.AlignLeft, "NÚCLEO DE PROCESSAMENTO")
        p.setFont(self._font(9, False))
        p.setPen(qcolor(DIM, 200))
        p.drawText(QRectF(x + 16, cy2 + 18, w - 32, 16), Qt.AlignVCenter | Qt.AlignLeft, "OpenCode + Ferramentas + Pesquisa")
        p.setFont(self._font(8, True, "Consolas", 0.6))
        p.setPen(qcolor(GREEN, 225))
        p.drawText(QRectF(x + 16, cy2 + 36, w - 32, 16), Qt.AlignVCenter | Qt.AlignLeft, "● OPERACIONAL  ·  100%")

    # ------------------------------------------------------------------ lateral direita (chat)
    def _draw_right(self, p, rect, t):
        state = self.state
        self._panel(p, rect, "CHAT COM JARVIS", title_right=("AO VIVO" if state in ("speaking", "recording") else state.upper()))
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        # topo do chat: saudacao e waveform
        tx = x + 18.0
        ty = y + 48.0
        p.setFont(self._font(16, True))
        p.setPen(qcolor("#f0fbff", 238))
        p.drawText(QRectF(tx, ty, w - 36, 28), Qt.AlignVCenter | Qt.AlignLeft, "Olá, chefe.")
        p.setFont(self._font(8, True, spacing=1.4))
        p.setPen(qcolor(CY, 200))
        p.drawText(QRectF(tx, ty + 28, w - 36, 16), Qt.AlignVCenter | Qt.AlignLeft, "FOCO TOTAL  ·  PODE PERGUNTAR QUALQUER COISA")
        wy = ty + 52.0
        self._wave(p, tx, wy, w - 36, 34, alpha=205, bars=48, active_boost=1.0)
        p.setPen(QPen(qcolor(CY, 34), 1.0))
        p.drawLine(QPointF(x + 16, wy + 44), QPointF(x + w - 16, wy + 44))
        # area de mensagens
        chat_top = wy + 54.0
        chat_bot = y + h - 132.0
        avail_h = max(80.0, chat_bot - chat_top)
        f_msg = self._font(11.5, False)
        f_lbl = self._font(7.5, True, spacing=1.2)
        fm = QFontMetrics(f_msg)
        max_text_w = w - 76.0
        now = time.monotonic()

        def _bubble_height(b):
            lines = wrap_lines(b["text"], f_msg, max_text_w, 4)
            return 26.0 + len(lines) * (fm.height() + 1.0) + 12.0

        # pega as mensagens mais recentes que cabem
        chosen = []
        used = 0.0
        for b in reversed(self.history):
            bh = _bubble_height(b)
            if used + bh > avail_h and chosen:
                break
            chosen.append((b, bh))
            used += bh + 8.0
            if len(chosen) >= 12:
                break
        chosen.reverse()
        if not chosen:
            p.setFont(self._font(10, False))
            p.setPen(qcolor(DIM, 190))
            p.drawText(QRectF(x + 22, chat_top + 18, w - 44, 80), Qt.AlignLeft | Qt.AlignTop,
                       "Diga “Jarvis” ou fale direto após uma resposta.\nO que você quiser: eu pesquiso, explico e faço.")
        cy = chat_top + max(0.0, avail_h - used)
        for b, bh in chosen:
            age = now - float(b.get("t0") or 0.0)
            e = ease_out_cubic(max(0.0, min(1.0, age / 0.35)))
            yy = cy + (1.0 - e) * 10.0
            is_user = (b["role"] == "user")
            bw = w - 44.0
            bx = x + 22.0
            if is_user:
                bx = x + 22.0 + 34.0
                bw = w - 44.0 - 34.0
            rectb = QRectF(bx, yy, bw, bh)
            p.setOpacity(max(0.0, min(1.0, 0.2 + 0.8 * e)))
            bg = QLinearGradient(bx, yy, bx + bw, yy + bh)
            if is_user:
                bg.setColorAt(0.0, qcolor("#17466b", 170))
                bg.setColorAt(1.0, qcolor("#0b233c", 165))
                pen = QPen(qcolor(CY, 80), 1.0)
            else:
                bg.setColorAt(0.0, qcolor("#07203a", 188))
                bg.setColorAt(1.0, qcolor("#030f1f", 180))
                pen = QPen(qcolor(CY, 55), 1.0)
            p.setPen(pen)
            p.setBrush(bg)
            p.drawRoundedRect(rectb, 9, 9)
            # tarja lateral
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor(CY2 if is_user else CY, 200))
            p.drawRoundedRect(QRectF(rectb.x(), rectb.y() + 10, 2.5, bh - 20), 1.5, 1.5)
            # cabecalho
            p.setFont(f_lbl)
            p.setPen(qcolor(CY2 if is_user else CY, 225))
            p.drawText(QRectF(rectb.x() + 12, rectb.y() + 6, 150, 14), Qt.AlignVCenter | Qt.AlignLeft,
                       ("VOCÊ" if is_user else "J.A.R.V.I.S."))
            p.setFont(self._font(7.5, False, "Consolas"))
            p.setPen(qcolor(DIM, 185))
            p.drawText(QRectF(rectb.right() - 70, rectb.y() + 6, 58, 14), Qt.AlignVCenter | Qt.AlignRight,
                       b.get("time") or "")
            # texto
            p.setFont(f_msg)
            p.setPen(qcolor(WHITE, 235 if not is_user else 218))
            lines = wrap_lines(b["text"], f_msg, max_text_w, 4)
            ly = rectb.y() + 24.0
            for ln in lines:
                p.drawText(QRectF(rectb.x() + 12, ly, max_text_w, fm.height() + 2), Qt.AlignVCenter | Qt.AlignLeft, ln)
                ly += fm.height() + 1.0
            p.setOpacity(1.0)
            cy += bh + 8.0

        # parte inferior: cartao de status do modo agente
        py = y + h - 120.0
        pr = QRectF(x + 14, py, w - 28, 106)
        p.setPen(QPen(qcolor(CY, 48), 1.0))
        p.setBrush(qcolor("#031326", 185))
        p.drawRoundedRect(pr, 8, 8)
        p.setFont(self._font(8, True, spacing=1.4))
        p.setPen(qcolor(CY2, 215))
        p.drawText(QRectF(pr.x() + 12, pr.y() + 8, pr.width() - 24, 16), Qt.AlignVCenter | Qt.AlignLeft, "MODO AGENTE · CAPACIDADES ATIVAS")
        rows = (("◆ FOCO TOTAL NO DIÁLOGO", CY), ("◆ PESQUISA PROFUNDA NA WEB", CY), ("◆ QUALQUER TAREFA NO PC", GREEN),
                ("◆ IMAGENS E VÍDEOS NA TELA", CY))
        ry = pr.y() + 27.0
        p.setFont(self._font(8, False))
        for txt, col in rows:
            p.setPen(qcolor(col, 210))
            p.drawText(QRectF(pr.x() + 14, ry, pr.width() - 28, 16), Qt.AlignVCenter | Qt.AlignLeft, txt)
            ry += 16.5

    # ------------------------------------------------------------------ centro
    def _draw_center(self, p, x0, y0, w, h, t):
        # faixa superior de cartoes
        strip_h = 64.0
        cards = (("MODO AGENTE", "ATIVO", GREEN), ("FOCO", "DIÁLOGO TOTAL", CY),
                 ("PESQUISA", "PROFUNDA", CY), ("SESSÃO", "TEMPO REAL", CY))
        gap = 10.0
        cw = (w - gap * 3) / 4.0
        for i, (lbl, val, col) in enumerate(cards):
            rr = QRectF(x0 + i * (cw + gap), y0, cw, strip_h)
            self._panel(p, rr)
            p.setFont(self._font(7.5, True, spacing=1.2))
            p.setPen(qcolor(DIM, 200))
            p.drawText(QRectF(rr.x() + 13, rr.y() + 8, rr.width() - 24, 14), Qt.AlignVCenter | Qt.AlignLeft, lbl)
            p.setFont(self._font(11.5, True))
            p.setPen(qcolor(col, 240))
            p.drawText(QRectF(rr.x() + 13, rr.y() + 24, rr.width() - 24, 22), Qt.AlignVCenter | Qt.AlignLeft, val)
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor(col, 220))
            pulse = 0.55 + 0.45 * math.sin(t * 3.2 + i)
            p.drawEllipse(QPointF(rr.right() - 18, rr.y() + 18), 3.0, 3.0)

        live_h = 148.0
        main_top = y0 + strip_h + 12.0
        live_top = y0 + h - live_h
        main_h = max(160.0, live_top - 12.0 - main_top)
        has_media = bool(self.media_items)
        stage_r = QRectF(x0, main_top, w, main_h)
        if has_media:
            self._draw_media(p, stage_r, t)
        elif self.topic_scene:
            self._draw_topic_stage(p, stage_r, t)
        else:
            self._draw_globe_stage(p, stage_r, t)
        self._draw_live(p, QRectF(x0, live_top, w, live_h), t)

    def _draw_globe_stage(self, p, rect, t):
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        cx, cy = x + w * 0.5, y + h * 0.46
        R = min(w * 0.22, h * 0.40, 232.0)
        # brilho de fundo
        rg = QRadialGradient(QPointF(cx, cy), R * 1.9)
        rg.setColorAt(0.0, qcolor("#2f9cff", 62))
        rg.setColorAt(0.45, qcolor("#1761c8", 26))
        rg.setColorAt(1.0, qcolor("#0a2c66", 0))
        p.setPen(Qt.NoPen)
        p.setBrush(rg)
        p.drawEllipse(QPointF(cx, cy), R * 1.9, R * 1.9)
        # aneis externos
        for idx, (mult, al, wid, dash) in enumerate(((1.46, 80, 1.4, None), (1.33, 120, 1.8, None), (1.2, 70, 1.2, (5, 7)))):
            pen = QPen(qcolor(CY, al), wid)
            if dash:
                pen.setDashPattern(list(dash))
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), R * mult, R * mult)
        # ticks ao redor
        p.setPen(QPen(qcolor(CY2, 120), 1.15))
        for i in range(96):
            ang = (i / 96.0) * math.pi * 2.0 + t * 0.05
            r1 = R * 1.48
            r2 = r1 + (8 if i % 8 == 0 else 4)
            p.drawLine(QPointF(cx + math.cos(ang) * r1, cy + math.sin(ang) * r1),
                       QPointF(cx + math.cos(ang) * r2, cy + math.sin(ang) * r2))
        # arcos giratorios
        for k in range(4):
            pen = QPen(qcolor(CY if k % 2 == 0 else "#7fb8ff", 180 - k * 28), 2.2 - k * 0.25)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            a0 = (t * (34 if k % 2 == 0 else -26) * (1 + k * 0.2) + k * 95) % 360
            p.drawArc(QRectF(cx - R * 1.33, cy - R * 1.33, R * 2.66, R * 2.66), int(a0 * 16), int((64 + k * 10) * 16))
        # globo
        gg = QRadialGradient(QPointF(cx - R * 0.28, cy - R * 0.32), R * 1.35)
        gg.setColorAt(0.0, qcolor("#d8fbff", 250))
        gg.setColorAt(0.14, qcolor("#7fe3ff", 235))
        gg.setColorAt(0.4, qcolor("#2385ea", 220))
        gg.setColorAt(0.72, qcolor("#0c3a95", 210))
        gg.setColorAt(1.0, qcolor("#031129", 235))
        p.setPen(QPen(qcolor(CY2, 190), 2.0))
        p.setBrush(gg)
        p.drawEllipse(QPointF(cx, cy), R, R)
        # continentes/linhas do globo (clip circular)
        p.save()
        clip = QPainterPath()
        clip.addEllipse(QRectF(cx - R, cy - R, R * 2, R * 2))
        p.setClipPath(clip)
        p.setPen(QPen(qcolor("#bff4ff", 85), 1.2))
        # meridianos
        for k in range(1, 7):
            mw = R * math.cos(k * math.pi / 7.0)
            if mw > 2:
                p.drawEllipse(QPointF(cx, cy), abs(mw), R)
        p.setPen(QPen(qcolor("#c8f7ff", 75), 1.1))
        for k in range(-3, 4):
            yy = cy + R * math.sin(k * math.pi / 8.0)
            rx = math.sqrt(max(1.0, R * R - (yy - cy) ** 2))
            p.drawEllipse(QPointF(cx, yy), rx, max(3.0, R * 0.075))
        # brilho girante / continentes estilizados
        for k in range(7):
            ang = t * 0.16 + k * 0.95
            px = cx + math.cos(ang) * R * 0.55
            py = cy + math.sin(ang * 1.3 + k) * R * 0.4
            rg2 = QRadialGradient(QPointF(px, py), R * 0.3)
            rg2.setColorAt(0.0, qcolor("#e6fcff", 120))
            rg2.setColorAt(0.55, qcolor("#66d8ff", 50))
            rg2.setColorAt(1.0, qcolor("#2f9cff", 0))
            p.setPen(Qt.NoPen)
            p.setBrush(rg2)
            p.drawEllipse(QPointF(px, py), R * 0.3, R * 0.24)
        # linha de varredura dentro do globo
        ang = (t * 0.55) % (math.pi * 2)
        p.setPen(QPen(qcolor("#e9fdff", 115), 1.8))
        p.drawLine(QPointF(cx, cy), QPointF(cx + math.cos(ang) * R, cy + math.sin(ang) * R))
        p.restore()
        # reflexo superior
        hg = QRadialGradient(QPointF(cx - R * 0.3, cy - R * 0.42), R * 0.55)
        hg.setColorAt(0.0, QColor(255, 255, 255, 105))
        hg.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(hg)
        p.drawEllipse(QPointF(cx - R * 0.28, cy - R * 0.38), R * 0.54, R * 0.38)
        # particulas orbitando
        for i in range(26):
            sp = 0.35 + (i % 5) * 0.09
            a = t * sp + i * 1.73
            rad = R * (1.1 + 0.5 * ((i % 4) / 3.0))
            px = cx + math.cos(a) * rad
            py = cy + math.sin(a) * rad * 0.42
            al = 80 + int(100 * (0.5 + 0.5 * math.sin(t * 2.0 + i)))
            p.setBrush(qcolor(CY2, al))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(px, py), 1.7, 1.7)
        # cartoes laterais dentro do palco
        card_w = min(188.0, max(128.0, w * 0.205))
        self._mini_card(p, QRectF(x + 4, y + 18, card_w, 112), "ATIVIDADE",
                        (("PROCESSANDO", "dados em tempo real"), ("PESQUISA", "web + arquivos"), ("RESPOSTA", "voz + tela")))
        self._mini_card(p, QRectF(x + w - card_w - 4, y + 18, card_w, 112), "SISTEMA",
                        (("FOCO", "100% no chefe"), ("MEMÓRIA", "ativa"), ("REDE", "protegida")))
        self._mini_card(p, QRectF(x + 4, y + h - 126, card_w, 102), "SESSÃO",
                        (("MODO", "agente"), ("IDIOMA", "pt-BR"), ("ÁUDIO", "tempo real")))
        self._mini_card(p, QRectF(x + w - card_w - 4, y + h - 126, card_w, 102), "NÚCLEO",
                        (("ESTADO", "online"), ("MODELO", "OpenCode free"), ("VOZ", "XTTS v2")))
        # legenda central (dentro do palco, acima do painel ao vivo)
        p.setFont(self._font(18, True, spacing=3.8))
        p.setPen(qcolor("#f4fdff", 235))
        p.drawText(QRectF(cx - 240, y + h - 88, 480, 28), Qt.AlignCenter, "J.A.R.V.I.S.")
        p.setFont(self._font(7.5, True, spacing=2.0))
        p.setPen(qcolor(CY, 200))
        p.drawText(QRectF(cx - 280, y + h - 60, 560, 16), Qt.AlignCenter,
                   "INTELIGÊNCIA HOLOGRÁFICA  ·  MODO AGENTE")

    def _draw_topic_stage(self, p, rect, t):
        try:
            import agent_scenes
            agent_scenes.draw(self, p, rect, t)
        except Exception:
            alog("cena do tema falhou: %s" % traceback.format_exc().replace("\n", " | "))
            self._draw_globe_stage(p, rect, t)

    def _mini_card(self, p, rect, title, rows):
        self._panel(p, rect, title, alpha=205)
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        yy = y + 38.0
        for lbl, val in rows:
            f1 = self._font(7, True, spacing=0.8)
            p.setFont(f1)
            p.setPen(qcolor(DIM, 185))
            p.drawText(QRectF(x + 11, yy, w - 22, 12), Qt.AlignVCenter | Qt.AlignLeft, lbl)
            f2 = self._font(9, False)
            p.setFont(f2)
            p.setPen(qcolor(WHITE, 218))
            p.drawText(QRectF(x + 11, yy + 10, w - 22, 17), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetrics(f2).elidedText(val, Qt.ElideRight, int(w - 22)))
            yy += 24.0

    def _draw_media(self, p, rect, t):
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        self._panel(p, rect, "VISUALIZAÇÃO", title_right=("VÍDEO" if self.media_kind == "video" else "IMAGEM"))
        mx, my = x + 16.0, y + 44.0
        mw, mh = w - 32.0, h - 60.0
        mr = QRectF(mx, my, mw, mh)
        age = max(0.0, time.monotonic() - self.media_t0)
        enter = ease_out_cubic(max(0.0, min(1.0, age / 0.6)))
        # fundo
        bg = QLinearGradient(mx, my, mx, my + mh)
        bg.setColorAt(0.0, qcolor("#061a30", 230))
        bg.setColorAt(1.0, qcolor("#020812", 240))
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(mr, 12, 12)
        # imagem/video atual
        img = None
        prev = None
        if self.video_index == self.media_idx and self.video_frame is not None and not self.video_frame.isNull():
            img = self.video_frame
        elif self.media_idx in self.media_images:
            img = self.media_images.get(self.media_idx)
            if self.media_fade < 1.0:
                prev = self.media_prev
        if img is None and self.media_images:
            idx = sorted(self.media_images.keys())[0]
            self.media_idx = idx
            img = self.media_images.get(idx)
        # clip
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(mr.adjusted(1, 1, -1, -1), 11, 11)
        p.setClipPath(clip)
        if img is None:
            # placeholder animado
            cx, cy = mr.x() + mr.width() / 2.0, mr.y() + mr.height() / 2.0
            for k in range(3):
                rr = 30 + k * 24 + 6 * math.sin(t * 1.8 + k)
                p.setPen(QPen(qcolor(CY if k % 2 == 0 else "#a78bfa", int((140 - k * 30))), 2.0))
                p.setBrush(Qt.NoBrush)
                ang = (t * (55 + k * 30) * (1 if k % 2 == 0 else -1)) % 360
                p.drawArc(QRectF(cx - rr, cy - rr, rr * 2, rr * 2), int(ang * 16), int(90 * 16))
            p.setFont(self._font(11, True, spacing=1.5))
            p.setPen(qcolor(CY2, 190))
            p.drawText(QRectF(mr.x(), cy + 38, mr.width(), 24), Qt.AlignCenter, "CARREGANDO VISUALIZAÇÃO...")
        else:
            self._draw_cover(p, img, mr, 12.0, zoom=1.02 + 0.025 * math.sin(t * 0.35), opacity=enter)
            if prev is not None and self.media_fade < 1.0 and not prev.isNull():
                self._draw_cover(p, prev, mr, 12.0, 1.02, opacity=max(0.0, 1.0 - self.media_fade))
        # scrim inferior + titulo
        scrim = QLinearGradient(0, mr.bottom() - 110, 0, mr.bottom())
        scrim.setColorAt(0.0, QColor(2, 7, 16, 0))
        scrim.setColorAt(1.0, QColor(2, 7, 16, 235))
        p.setPen(Qt.NoPen)
        p.setBrush(scrim)
        p.drawRect(QRectF(mr.x(), mr.bottom() - 110, mr.width(), 110))
        title = self.media_title or (self.media_titles[self.media_idx] if self.media_idx < len(self.media_titles) else "")
        if title:
            p.setFont(self._font(15, True))
            p.setPen(qcolor("#f3fcff", 240))
            p.drawText(QRectF(mr.x() + 22, mr.bottom() - 64, mr.width() - 44, 26), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetrics(p.font()).elidedText(title, Qt.ElideRight, int(mr.width() - 44)))
        # selo
        p.setFont(self._font(8, True, spacing=1.4))
        p.setPen(qcolor(CY2, 220))
        p.drawText(QRectF(mr.x() + 22, mr.bottom() - 34, mr.width() - 44, 18), Qt.AlignVCenter | Qt.AlignLeft,
                   "● VISUALIZAÇÃO EM TEMPO REAL")
        p.restore()
        # borda viva
        cone = QConicalGradient(QPointF(mr.center()), (t * 34) % 360)
        cone.setColorAt(0.0, qcolor(CY, 200))
        cone.setColorAt(0.22, QColor(255, 255, 255, 70))
        cone.setColorAt(0.5, qcolor("#4f8cff", 160))
        cone.setColorAt(0.78, qcolor(CY, 40))
        cone.setColorAt(1.0, qcolor(CY, 200))
        p.setPen(QPen(QBrush(cone), 1.8))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(mr, 12, 12)

    def _draw_cover(self, p, img, rect, radius=10.0, zoom=1.0, opacity=1.0):
        if img is None or img.isNull():
            return
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        p.setClipPath(clip)
        p.setOpacity(max(0.0, min(1.0, opacity)))
        iw, ih = img.width(), img.height()
        rw, rh = rect.width(), rect.height()
        scale = max(rw / max(1, iw), rh / max(1, ih)) * zoom
        sw, sh = rw / scale, rh / scale
        sx, sy = (iw - sw) / 2.0, (ih - sh) / 2.0
        p.drawImage(rect, img, QRectF(sx, sy, sw, sh))
        p.restore()

    # ------------------------------------------------------------------ legenda ao vivo
    def _draw_live(self, p, rect, t):
        self._panel(p, rect, "TRANSMISSÃO AO VIVO",
                    title_right={"speaking": "JARVIS FALANDO", "recording": "CAPTANDO VOZ",
                                 "thinking": "PROCESSANDO", "wake": "CAPTANDO VOZ",
                                 "connecting": "CONECTANDO"}.get(self.state, "CANAL ABERTO"))
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        st_txt = {"listening": "Ouvindo você, chefe", "wake": "Pode falar", "recording": "Ouvindo você...",
                  "thinking": "Analisando e pesquisando...", "speaking": "Respondendo"}.get(self.state, self.state)
        if self.state == "thinking":
            st_txt = "Pensando" + "." * (1 + int(t * 3) % 3)
        if self.state == "connecting":
            st_txt = "Conectando" + "." * (1 + int(t * 3) % 3)
        text = self.live_text.strip()
        if not text:
            text = "Pode falar, chefe. Estou com foco total em você." if self.state not in ("thinking",) else "Processando seu pedido..."
        p.setFont(self._font(9, True, spacing=1.6))
        p.setPen(qcolor(CY, 220))
        p.drawText(QRectF(x + 20, y + 40, w - 40, 18), Qt.AlignVCenter | Qt.AlignLeft, st_txt.upper())
        f_live = self._font(14, True)
        lines = wrap_lines(text, f_live, w - 56, 2)
        p.setFont(f_live)
        p.setPen(qcolor("#f4fdff", 240))
        ly = y + 62.0
        fm = QFontMetrics(f_live)
        for ln in lines:
            p.drawText(QRectF(x + 22, ly, w - 50, fm.height() + 1), Qt.AlignVCenter | Qt.AlignLeft, ln)
            ly += fm.height() + 1.0
        # waveform inferior
        wy = y + h - 26.0
        self._wave(p, x + 22, wy, w - 150, 22, alpha=225, bars=70, active_boost=1.0)
        # barra de progresso
        prog = max(0.0, min(1.0, self.live_progress if self.state == "speaking" else 0.0))
        bx, bw = x + w - 118.0, 92.0
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor("#ffffff", 28))
        p.drawRoundedRect(QRectF(bx, wy + 9, bw, 4), 2, 2)
        if prog <= 0.001:
            seg = 32.0
            sx = bx + ((t * 130.0) % (bw + seg)) - seg
            gg = QLinearGradient(sx, 0, sx + seg, 0)
            gg.setColorAt(0.0, qcolor(CY, 0))
            gg.setColorAt(0.5, qcolor(CY2, 225))
            gg.setColorAt(1.0, qcolor(CY, 0))
            p.setBrush(gg)
            x0 = max(bx, sx)
            p.drawRoundedRect(QRectF(x0, wy + 8, max(4.0, min(seg, bx + bw - x0)), 4), 2, 2)
        else:
            gg = QLinearGradient(bx, 0, bx + bw, 0)
            gg.setColorAt(0.0, qcolor(CY, 235))
            gg.setColorAt(1.0, qcolor("#a78bfa", 235))
            p.setBrush(gg)
            p.drawRoundedRect(QRectF(bx, wy + 8, max(5.0, bw * prog), 4), 2, 2)

    # ------------------------------------------------------------------ rodape
    def _draw_bottom(self, p, W, H, t):
        y = H - 34.0
        p.setPen(QPen(qcolor(CY, 34), 1.0))
        p.drawLine(QPointF(18, y - 8), QPointF(W - 18, y - 8))
        items = (("MIC", "ATIVO", GREEN), ("VOZ", "XTTS V2", CY), ("MODELO", "OPENCODE FREE", CY),
                 ("MODO", "AGENTE · FOCO TOTAL", CY2), ("INTERFACE", "HUD HOLOGRÁFICA", CY))
        x = 26.0
        p.setFont(self._font(7.5, True, spacing=1.2))
        for k, (a, b, col) in enumerate(items):
            p.setPen(qcolor(DIM, 185))
            p.drawText(QRectF(x, y, 140, 18), Qt.AlignVCenter | Qt.AlignLeft, a)
            wa = QFontMetrics(p.font()).horizontalAdvance(a) + 7
            p.setPen(qcolor(col, 225))
            p.drawText(QRectF(x + wa, y, 190, 18), Qt.AlignVCenter | Qt.AlignLeft, b)
            x += wa + QFontMetrics(p.font()).horizontalAdvance(b) + 34
            if x > W - 210:
                break
        p.setFont(self._font(7.5, True, spacing=1.0))
        p.setPen(qcolor(DIM, 190))
        p.drawText(QRectF(W - 260, y, 244, 18), Qt.AlignVCenter | Qt.AlignRight,
                   "ESC / BOTÃO  ·  SAIR DO MODO AGENTE")


def main():
    app = QApplication(sys.argv)
    w = AgentOverlay()
    if w.sock_good:
        w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
