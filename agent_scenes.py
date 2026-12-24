# -*- coding: utf-8 -*-
"""Cenas animadas do MODO AGENTE.

Cada resposta do Jarvis ganha uma ilustracao animada (esquematica, estilo HUD)
que representa visualmente o tema da resposta: buraco negro, espaco, tecnologia,
dinheiro, saude, ciencia, natureza, musica, comida, viagem, veiculos, games,
esportes, noticias ou um diagrama conceitual com as palavras-chave da resposta.
"""
import math
import random
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QFontMetrics,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF,
                           QRadialGradient)

CY = "#5fd3ff"
CY2 = "#a9edff"
CY3 = "#2f8cff"
DIM = "#6f9bbd"
WHITE = "#eef9ff"
RED = "#ff5d73"
GREEN = "#54f2b0"
GOLD = "#ffd166"
PURPLE = "#a78bfa"
PINK = "#ff7ac8"

_SCENE_GLOW = {
    "blackhole": "#ffb347",
    "space": "#4f8cff",
    "tech": "#38d6ff",
    "money": "#54f2b0",
    "health": "#ff6b8a",
    "science": "#9b8cff",
    "nature": "#5ff2a8",
    "music": "#c084fc",
    "food": "#ffb86b",
    "travel": "#4fd1ff",
    "vehicles": "#ff8a5c",
    "games": "#a78bfa",
    "sports": "#54f2b0",
    "news": "#ffd166",
    "concept": "#5fd3ff",
}


# ----------------------------------------------------------------------------- utilidades
def qc(h, a=255):
    c = QColor(h)
    c.setAlpha(int(max(0, min(255, a))))
    return c


def ease(t):
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _stars(p, x, y, w, h, t, n=90, seed=7):
    rnd = random.Random(seed)
    p.setPen(Qt.NoPen)
    for i in range(n):
        sx = x + rnd.random() * w
        sy = y + rnd.random() * h
        base = rnd.random()
        sz = 0.6 + base * 1.7
        al = int(55 + 165 * (0.5 + 0.5 * math.sin(t * (0.7 + base * 1.9) + i * 1.7)))
        p.setBrush(qc(CY2 if i % 3 else WHITE, al))
        p.drawEllipse(QPointF(sx, sy), sz, sz)


def _grid(p, x, y, w, h, t, alpha=12, step=48.0):
    p.setPen(QPen(qc(CY, alpha), 1.0))
    off = (t * 8.0) % step
    gx = x - step + off
    while gx < x + w:
        p.drawLine(QPointF(gx, y), QPointF(gx, y + h))
        gx += step
    gy = y - step + off
    while gy < y + h:
        p.drawLine(QPointF(x, gy), QPointF(x + w, gy))
        gy += step


def _tag(ov, p, x, y, text, col=CY2, size=8.0):
    f = ov._font(size, True, "Consolas", 0.6)
    p.setFont(f)
    fm = QFontMetrics(f)
    tw = fm.horizontalAdvance(text) + 20
    r = QRectF(x, y, tw, 22)
    p.setPen(QPen(qc(col, 95), 1.0))
    p.setBrush(qc("#03101f", 190))
    p.drawRoundedRect(r, 6, 6)
    p.setPen(qc(col, 230))
    p.drawText(r, Qt.AlignCenter, text)
    return tw


def _chips(ov, p, x, y, words, max_w):
    f = ov._font(8, True, "Consolas", 0.8)
    p.setFont(f)
    fm = QFontMetrics(f)
    cx = x
    for wd in words:
        tw = fm.horizontalAdvance(wd) + 20
        if cx + tw > x + max_w:
            break
        r = QRectF(cx, y, tw, 21)
        p.setPen(QPen(qc(CY, 95), 1.0))
        p.setBrush(qc("#04182a", 190))
        p.drawRoundedRect(r, 10.5, 10.5)
        p.setPen(qc(CY2, 225))
        p.drawText(r, Qt.AlignCenter, wd)
        cx += tw + 6


def _glow_dot(p, cx, cy, r, col, alpha=230, halo=3.2):
    rg = QRadialGradient(QPointF(cx, cy), r * halo)
    rg.setColorAt(0.0, qc(col, alpha))
    rg.setColorAt(0.35, qc(col, int(alpha * 0.45)))
    rg.setColorAt(1.0, qc(col, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(rg)
    p.drawEllipse(QPointF(cx, cy), r * halo, r * halo)
    p.setBrush(qc("#ffffff", alpha))
    p.drawEllipse(QPointF(cx, cy), r * 0.55, r * 0.55)


def _cloud(p, cx, cy, s, col, alpha=200):
    p.setPen(Qt.NoPen)
    p.setBrush(qc(col, alpha))
    for dx, dy, r in ((-0.9, 0.15, 0.42), (-0.35, -0.18, 0.55), (0.28, -0.08, 0.5), (0.85, 0.16, 0.38), (0.0, 0.22, 0.5)):
        p.drawEllipse(QPointF(cx + dx * s, cy + dy * s), r * s, r * s)


def _poly_point(pts, dist):
    """Ponto a uma distancia 'dist' ao longo de uma polilinha."""
    rem = max(0.0, dist)
    for i in range(len(pts) - 1):
        ax, ay = pts[i]
        bx, by = pts[i + 1]
        seg = math.hypot(bx - ax, by - ay)
        if seg <= 0.001:
            continue
        if rem <= seg:
            k = rem / seg
            return ax + (bx - ax) * k, ay + (by - ay) * k
        rem -= seg
    return pts[-1]


def _poly_len(pts):
    return sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1))


def _bez(p0, p1, p2, p3, u):
    v = 1.0 - u
    return (v * v * v * p0[0] + 3 * v * v * u * p1[0] + 3 * v * u * u * p2[0] + u * u * u * p3[0],
            v * v * v * p0[1] + 3 * v * v * u * p1[1] + 3 * v * u * u * p2[1] + u * u * u * p3[1])


# ----------------------------------------------------------------------------- cenas
def scene_blackhole(ov, p, x, y, w, h, t, age):
    _stars(p, x, y, w, h, t, 120, 11)
    cx, cy = x + w * 0.5, y + h * 0.49
    R = min(w, h) * 0.16

    # jatos polares
    for sgn in (-1, 1):
        jg = QLinearGradient(cx, cy + sgn * R * 0.9, cx, cy + sgn * R * 3.5)
        jg.setColorAt(0.0, qc("#c9f6ff", 115))
        jg.setColorAt(0.45, qc(CY, 48))
        jg.setColorAt(1.0, qc(CY, 0))
        wob = 1.0 + 0.2 * math.sin(t * 2.4 + (0 if sgn > 0 else 1.3))
        p.setPen(Qt.NoPen)
        p.setBrush(jg)
        p.drawPolygon(QPolygonF([
            QPointF(cx - R * 0.30, cy + sgn * R * 0.92),
            QPointF(cx + R * 0.30, cy + sgn * R * 0.92),
            QPointF(cx + R * 0.95 * wob, cy + sgn * R * 3.5),
            QPointF(cx - R * 0.95 * wob, cy + sgn * R * 3.5),
        ]))

    # halo quente
    hg = QRadialGradient(QPointF(cx, cy), R * 3.5)
    hg.setColorAt(0.0, qc("#ffe0ad", 80))
    hg.setColorAt(0.32, qc(GOLD, 34))
    hg.setColorAt(0.62, qc(CY3, 20))
    hg.setColorAt(1.0, qc(CY3, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(hg)
    p.drawEllipse(QPointF(cx, cy), R * 3.5, R * 3.5)

    # disco de acrecao inclinado
    p.save()
    p.translate(cx, cy)
    p.rotate(-15.0)
    for k, (m, al, wd, col) in enumerate((
            (3.55, 50, 1.2, GOLD), (2.95, 95, 2.0, "#ffb347"), (2.38, 140, 2.8, PINK), (1.86, 175, 3.2, "#ffe2b0"))):
        pen = QPen(qc(col, al), wd)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0, 0), R * m, R * m * 0.27)
    for k in range(5):
        rad = R * (1.86 + k * 0.36)
        a0 = (t * (95 - k * 15) + k * 72) % 360
        pen = QPen(qc("#fff3dc", 200 - k * 24), 2.4 - k * 0.25)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(QRectF(-rad, -rad * 0.27, rad * 2, rad * 0.54), int(a0 * 16), int((84 - k * 10) * 16))
    # materia espiralando para dentro
    p.setPen(Qt.NoPen)
    for i in range(48):
        ph = (t * 0.17 + i * 0.137) % 1.0
        rad = R * (1.75 + 2.25 * (1.0 - ph))
        ang = i * 2.4 + ph * ph * 8.5
        px, py = math.cos(ang) * rad, math.sin(ang) * rad * 0.27
        al = int(35 + 200 * ph)
        sz = 1.1 + 1.9 * ph
        p.setBrush(qc("#ffe9c4" if i % 2 else CY2, al))
        p.drawEllipse(QPointF(px, py), sz, sz)
    p.restore()

    # anel de lente gravitacional (arcos em volta)
    for sgn, base in ((1, 195), (-1, 15)):
        pen = QPen(qc("#ffe8c2", 165 + 40 * math.sin(t * 1.8 + sgn)), 3.0)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(cx - R * 1.22, cy - R * 1.22, R * 2.44, R * 2.44),
                  int((base + 8 * math.sin(t * 1.2)) * 16), int(150 * 16))

    # esfera negra
    bg = QRadialGradient(QPointF(cx - R * 0.22, cy - R * 0.24), R * 1.25)
    bg.setColorAt(0.0, qc("#0b1a33", 255))
    bg.setColorAt(0.65, qc("#02050d", 255))
    bg.setColorAt(1.0, qc("#000000", 255))
    p.setPen(QPen(qc("#ffe9c4", 225), 2.2))
    p.setBrush(bg)
    p.drawEllipse(QPointF(cx, cy), R, R)
    p.setPen(QPen(qc("#fff6e0", 185), 1.2))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(cx, cy), R * 1.07, R * 1.07)

    # anotacoes
    _tag(ov, p, x + 22, y + 26, "HORIZONTE DE EVENTOS", "#ffd9a0")
    _tag(ov, p, x + w - 214, y + 26, "DISCO DE ACREÇÃO", PINK)
    yy = y + h - 78
    p.setFont(ov._font(8.5, False))
    p.setPen(qc("#ffd9a0", 215))
    p.drawText(QRectF(x + 24, yy, 300, 18), Qt.AlignVCenter | Qt.AlignLeft,
               "GRAVIDADE TÃO INTENSA QUE NEM A LUZ ESCAPA")


def scene_space(ov, p, x, y, w, h, t, age):
    _stars(p, x, y, w, h, t, 150, 21)
    cx, cy = x + w * 0.58, y + h * 0.50
    R = min(w, h) * 0.20
    # planeta
    p.save()
    clip = QPainterPath()
    clip.addEllipse(QRectF(cx - R, cy - R, R * 2, R * 2))
    p.setClipPath(clip)
    pg = QRadialGradient(QPointF(cx - R * 0.35, cy - R * 0.4), R * 1.9)
    pg.setColorAt(0.0, qc("#9fe8ff", 250))
    pg.setColorAt(0.35, qc("#2f86e8", 240))
    pg.setColorAt(0.75, qc("#123a8a", 245))
    pg.setColorAt(1.0, qc("#061233", 255))
    p.setPen(Qt.NoPen)
    p.setBrush(pg)
    p.drawRect(QRectF(cx - R, cy - R, R * 2, R * 2))
    # faixas/continentes girando
    rnd = random.Random(5)
    for i in range(9):
        bx = cx - R + ((rnd.random() * R * 2 + t * 16) % (R * 2))
        by = cy - R * 0.75 + i * R * 0.19
        p.setBrush(qc("#bff3ff", 34 + (i % 3) * 14))
        p.drawEllipse(QPointF(bx, by), R * (0.3 + rnd.random() * 0.4), R * 0.07)
    for i in range(7):
        bx = cx - R + ((rnd.random() * R * 2 + t * 9 + 90) % (R * 2))
        by = cy - R * 0.7 + i * R * 0.22
        p.setBrush(qc("#0a2a66", 80))
        p.drawEllipse(QPointF(bx, by), R * (0.22 + rnd.random() * 0.3), R * 0.055)
    p.restore()
    # atmosfera
    p.setPen(QPen(qc(CY2, 175), 2.0))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(cx, cy), R, R)
    ag = QRadialGradient(QPointF(cx - R * 0.3, cy - R * 0.35), R * 1.55)
    ag.setColorAt(0.0, QColor(255, 255, 255, 55))
    ag.setColorAt(0.45, qc(CY, 0))
    ag.setColorAt(1.0, qc(CY, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(ag)
    p.drawEllipse(QPointF(cx, cy), R * 1.12, R * 1.12)

    # aneis
    p.save()
    p.translate(cx, cy)
    p.rotate(-18.0)
    for k, (m, al, wd) in enumerate(((1.75, 150, 3.2), (1.95, 105, 2.0), (2.12, 65, 1.4))):
        pen = QPen(qc(GOLD if k == 0 else CY2, al), wd)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(-R * m, -R * m * 0.28, R * m * 2, R * m * 0.56), 10 * 16, 160 * 16)
        p.drawArc(QRectF(-R * m, -R * m * 0.28, R * m * 2, R * m * 0.56), 190 * 16, 160 * 16)
    p.restore()

    # lua em orbita
    oa = t * 0.55
    ox, oy = cx + math.cos(oa) * R * 2.7, cy + math.sin(oa) * R * 0.9
    p.setPen(QPen(qc(CY, 60), 1.0))
    pen = QPen(qc(CY, 55), 1.0)
    pen.setDashPattern([4, 6])
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(cx, cy), R * 2.7, R * 0.9)
    mg = QRadialGradient(QPointF(ox - 4, oy - 4), R * 0.42)
    mg.setColorAt(0.0, qc("#f2f8ff", 245))
    mg.setColorAt(0.6, qc("#9fb4cc", 235))
    mg.setColorAt(1.0, qc("#3a4a63", 235))
    p.setPen(Qt.NoPen)
    p.setBrush(mg)
    p.drawEllipse(QPointF(ox, oy), R * 0.2, R * 0.2)

    # foguete cruzando a cena
    prog = (t * 0.075) % 1.0
    rx = x + w * (0.08 + 0.34 * ((prog + 0.35) % 1.0))
    ry = y + h * (0.72 - 0.24 * math.sin(((prog + 0.35) % 1.0) * math.pi))
    ang = -0.55 + 0.5 * math.cos(((prog + 0.35) % 1.0) * math.pi)
    p.save()
    p.translate(rx, ry)
    p.rotate(math.degrees(ang))
    fl = 16 + 9 * math.sin(t * 30.0)
    fg = QLinearGradient(-30, 0, -8, 0)
    fg.setColorAt(0.0, qc(GOLD, 0))
    fg.setColorAt(0.5, qc(GOLD, 220))
    fg.setColorAt(1.0, qc("#fff6d6", 250))
    p.setPen(Qt.NoPen)
    p.setBrush(fg)
    p.drawPolygon(QPolygonF([QPointF(-12, -4), QPointF(-12 - fl, 0), QPointF(-12, 4)]))
    p.setBrush(qc("#dfe9f5", 245))
    p.setPen(QPen(qc(CY2, 220), 1.2))
    p.drawPolygon(QPolygonF([QPointF(-12, -5), QPointF(8, -5), QPointF(18, 0), QPointF(8, 5), QPointF(-12, 5)]))
    p.setBrush(qc(RED, 230))
    p.drawPolygon(QPolygonF([QPointF(-12, -5), QPointF(-18, -11), QPointF(-8, -5)]))
    p.drawPolygon(QPolygonF([QPointF(-12, 5), QPointF(-18, 11), QPointF(-8, 5)]))
    p.setBrush(qc(CY3, 245))
    p.drawEllipse(QPointF(4, 0), 3.0, 3.0)
    p.restore()

    _tag(ov, p, x + 22, y + 26, "SISTEMA PLANETÁRIO", CY2)
    _tag(ov, p, x + w - 190, y + 26, "ÓRBITA ATIVA", GOLD)


def scene_tech(ov, p, x, y, w, h, t, age):
    _grid(p, x, y, w, h, t, 16, 38.0)
    cx, cy = x + w * 0.5, y + h * 0.5
    cs = min(w, h) * 0.25
    half = cs / 2.0

    # trilhas de circuito saindo do chip
    pins = []
    for k in range(3):
        off = -half * 0.55 + k * half * 0.55
        pins += [((cx + off, cy - half), (cx + off, cy - half - 58 - k * 14), (cx + off - 60 - k * 20, cy - half - 58 - k * 14), (cx + off - 60 - k * 20, y + 8)),
                 ((cx + off, cy + half), (cx + off, cy + half + 58 + k * 14), (cx + off + 60 + k * 20, cy + half + 58 + k * 14), (cx + off + 60 + k * 20, y + h - 8)),
                 ((cx - half, cy + off), (cx - half - 58 - k * 14, cy + off), (cx - half - 58 - k * 14, cy + off + 60 + k * 20), (x + 8, cy + off + 60 + k * 20)),
                 ((cx + half, cy + off), (cx + half + 58 + k * 14, cy + off), (cx + half + 58 + k * 14, cy + off - 60 - k * 20), (x + w - 8, cy + off - 60 - k * 20))]
    for idx, pts in enumerate(pins):
        poly = QPolygonF([QPointF(px, py) for px, py in pts])
        p.setPen(QPen(qc(CY, 70), 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(poly)
        # pulsos correndo pela trilha
        L = _poly_len(pts)
        for j in range(2):
            d = ((t * 95.0 + idx * 53.0 + j * L / 2.0) % L)
            px, py = _poly_point(pts, d)
            _glow_dot(p, px, py, 3.2, CY2 if j == 0 else PURPLE, 235, 3.0)

    # chip central
    chip = QRectF(cx - half, cy - half, cs, cs)
    cg = QLinearGradient(chip.x(), chip.y(), chip.x(), chip.bottom())
    cg.setColorAt(0.0, qc("#0c2c4a", 250))
    cg.setColorAt(1.0, qc("#041424", 250))
    p.setPen(QPen(qc(CY2, 210), 2.0))
    p.setBrush(cg)
    p.drawRoundedRect(chip, 12, 12)
    # pinos
    p.setPen(QPen(qc(CY2, 190), 2.6))
    n = 7
    for i in range(n):
        u = (i + 0.5) / n
        xx = chip.x() + cs * u
        yy = chip.y() + cs * u
        p.drawLine(QPointF(xx, chip.y() - 12), QPointF(xx, chip.y()))
        p.drawLine(QPointF(xx, chip.bottom()), QPointF(xx, chip.bottom() + 12))
        p.drawLine(QPointF(chip.x() - 12, yy), QPointF(chip.x(), yy))
        p.drawLine(QPointF(chip.right(), yy), QPointF(chip.right() + 12, yy))
    # nucleo pulsante
    pulse = 0.5 + 0.5 * math.sin(t * 4.2)
    rg = QRadialGradient(QPointF(cx, cy), cs * 0.52)
    rg.setColorAt(0.0, qc("#d7fbff", 235))
    rg.setColorAt(0.35, qc(CY, 150 + 70 * pulse))
    rg.setColorAt(1.0, qc(CY3, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(rg)
    p.drawEllipse(QPointF(cx, cy), cs * 0.52, cs * 0.52)
    p.setFont(ov._font(max(15.0, cs * 0.19), True, "Consolas", 2.0))
    p.setPen(qc("#f2fdff", 245))
    p.drawText(chip.adjusted(0, -4, 0, -4), Qt.AlignCenter, "IA")
    p.setFont(ov._font(7.0, True, "Consolas", 1.2))
    p.setPen(qc(CY2, 215))
    p.drawText(chip.adjusted(0, cs * 0.30, 0, 0), Qt.AlignCenter, "PROCESSANDO")

    # coluna de codigo a esquerda
    code = QRectF(x + 26, y + 62, min(220.0, w * 0.22), h - 118)
    p.setPen(QPen(qc(CY, 70), 1.0))
    p.setBrush(qc("#03101f", 205))
    p.drawRoundedRect(code, 8, 8)
    for k, col in enumerate((RED, GOLD, GREEN)):
        p.setPen(Qt.NoPen)
        p.setBrush(qc(col, 220))
        p.drawEllipse(QPointF(code.x() + 14 + k * 13, code.y() + 13), 3.2, 3.2)
    rnd = random.Random(9)
    fcode = ov._font(7.5, False, "Consolas", 0.4)
    p.setFont(fcode)
    scroll = (t * 14.0) % 22.0
    ly = code.y() + 30 - scroll
    for i in range(16):
        yy = ly + i * 22.0
        if yy < code.y() + 26 or yy > code.bottom() - 8:
            continue
        indent = rnd.randint(0, 3) * 12
        wl = 50 + rnd.randint(0, 90)
        col = (CY, GREEN, PURPLE, GOLD, CY2)[i % 5]
        p.setPen(qc(col, 165))
        p.drawRoundedRect(QRectF(code.x() + 14 + indent, yy, min(wl, code.width() - 28 - indent), 6), 3, 3)
        p.setPen(qc(DIM, 110))
        p.drawRect(QRectF(code.x() + 14, yy + 12, 16, 3))

    # binario/stream a direita
    rnd2 = random.Random(31)
    fbin = ov._font(8.5, True, "Consolas", 0.8)
    p.setFont(fbin)
    bx = x + w - 104
    for col in range(3):
        speed = 22 + col * 9
        for row in range(11):
            yy = y + 44 + ((row * 30 + t * speed) % (h - 74))
            bit = "1" if (rnd2.random() + int(t * 1.4) + row + col) % 2 > 0.5 else "0"
            p.setPen(qc(CY2 if (row + col) % 4 == 0 else DIM, 90 + (row % 5) * 26))
            p.drawText(QRectF(bx + col * 26, yy, 22, 16), Qt.AlignCenter, bit)

    _tag(ov, p, x + 22, y + 26, "CIRCUITO NEURAL", CY2)
    _tag(ov, p, x + w - 250, y + 26, "TECNOLOGIA · SISTEMAS", GREEN)


def scene_money(ov, p, x, y, w, h, t, age):
    _grid(p, x, y, w, h, t, 10, 52.0)
    gx0, gy0 = x + 70, y + 56
    gw, gh = w * 0.60, h - 130
    # eixos
    p.setPen(QPen(qc(CY, 60), 1.0))
    for i in range(5):
        yy = gy0 + gh * i / 4.0
        p.drawLine(QPointF(gx0, yy), QPointF(gx0 + gw, yy))
    p.setPen(QPen(qc(CY, 110), 1.2))
    p.drawLine(QPointF(gx0, gy0), QPointF(gx0, gy0 + gh))
    p.drawLine(QPointF(gx0, gy0 + gh), QPointF(gx0 + gw, gy0 + gh))

    # candles animados
    rnd = random.Random(17 + int(getattr(ov, "topic_t0", 0.0) // 3))
    n = 14
    cw = gw / n
    vals = []
    v = 0.42
    for i in range(n):
        v = max(0.12, min(0.9, v + (rnd.random() - 0.44) * 0.2))
        vals.append(v)
    pts = []
    for i in range(n):
        e = ease(max(0.0, min(1.0, (age - i * 0.045) / 0.45)))
        v0 = vals[i - 1] if i > 0 else 0.35
        top = max(v0, vals[i]) + 0.05 + rnd.random() * 0.04
        bot = min(v0, vals[i]) - 0.03 - rnd.random() * 0.03
        up = vals[i] >= v0
        col = GREEN if up else RED
        cx = gx0 + cw * (i + 0.5)
        y_top = gy0 + gh * (1.0 - (0.5 + (top - 0.5) * e))
        y_bot = gy0 + gh * (1.0 - (0.5 + (bot - 0.5) * e))
        body = QRectF(cx - cw * 0.24, y_top, cw * 0.48, max(3.0, y_bot - y_top))
        wpen = QPen(qc(col, 190), 1.2)
        p.setPen(wpen)
        p.drawLine(QPointF(cx, y_top - 10 * e), QPointF(cx, y_top))
        p.drawLine(QPointF(cx, y_bot), QPointF(cx, y_bot + 10 * e))
        p.setPen(QPen(qc(col, 230), 1.0))
        p.setBrush(qc(col, 150 if up else 165))
        p.drawRoundedRect(body, 2, 2)
        pts.append(QPointF(cx, gy0 + gh * (1.0 - (0.5 + (vals[i] - 0.5) * e))))
    if len(pts) > 1:
        path = QPainterPath()
        path.moveTo(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(qc("#eaffff", 95), 7.0))
        p.drawPath(path)
        p.setPen(QPen(qc(CY2, 240), 2.4))
        p.drawPath(path)
        for pt in pts[-3:]:
            _glow_dot(p, pt.x(), pt.y(), 3.4, CY2, 240)

    # moeda girando
    mx, my = x + w * 0.82, y + h * 0.40
    mr = min(w, h) * 0.13
    spin = abs(math.cos(t * 1.5))
    rg = QRadialGradient(QPointF(mx, my), mr * 2.6)
    rg.setColorAt(0.0, qc(GOLD, 80))
    rg.setColorAt(1.0, qc(GOLD, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(rg)
    p.drawEllipse(QPointF(mx, my), mr * 2.6, mr * 2.6)
    p.setPen(QPen(qc("#ffe9a8", 230), 2.2))
    p.setBrush(Qt.NoBrush)
    for k in range(3):
        p.drawEllipse(QPointF(mx + 7 + k * 5, my), max(2.0, mr * spin), mr)
    coin = QRectF(mx - mr * spin, my - mr, mr * 2 * spin, mr * 2)
    cg = QLinearGradient(coin.x(), coin.y(), coin.x(), coin.bottom())
    cg.setColorAt(0.0, qc("#fff3c4", 250))
    cg.setColorAt(0.45, qc(GOLD, 245))
    cg.setColorAt(1.0, qc("#b8791a", 245))
    p.setPen(QPen(qc("#8a5a10", 220), 1.4))
    p.setBrush(cg)
    p.drawEllipse(QPointF(mx, my), max(2.0, mr * spin), mr)
    if spin > 0.35:
        p.setFont(ov._font(int(mr * 1.25), True))
        p.setPen(qc("#3a2606", 230))
        p.drawText(coin, Qt.AlignCenter, "$")
    # seta de alta
    ay = y + h * 0.70
    p.setPen(QPen(qc(GREEN, 225), 2.0))
    p.setBrush(qc(GREEN, 40))
    p.drawPolygon(QPolygonF([QPointF(mx - 26, ay + 22), QPointF(mx - 6, ay + 22), QPointF(mx + 6, ay), QPointF(mx + 26, ay),
                             QPointF(mx + 4, ay + 40), QPointF(mx - 26, ay + 40)]))

    p.setFont(ov._font(9.0, True, "Consolas", 1.2))
    p.setPen(qc(GREEN, 230))
    p.drawText(QRectF(mx - 80, my + mr + 16, 160, 20), Qt.AlignCenter, "MERCADO EM ALTA")

    _tag(ov, p, x + 22, y + 26, "ECONOMIA · FINANÇAS", GREEN)
    _tag(ov, p, x + w - 190, y + 26, "ANÁLISE DE DADOS", CY2)


def _heart_path(cx, cy, s):
    path = QPainterPath()
    path.moveTo(cx, cy + s * 0.9)
    path.cubicTo(cx - s * 1.55, cy - s * 0.08, cx - s * 0.72, cy - s * 1.12, cx, cy - s * 0.38)
    path.cubicTo(cx + s * 0.72, cy - s * 1.12, cx + s * 1.55, cy - s * 0.08, cx, cy + s * 0.9)
    return path


def scene_health(ov, p, x, y, w, h, t, age):
    _grid(p, x, y, w, h, t, 10, 46.0)
    # coracao pulsando
    hx, hy = x + w * 0.27, y + h * 0.44
    beat = math.exp(-((t * 1.35) % 1.0) * 6.0)
    hs = min(w, h) * 0.105 * (1.0 + 0.10 * beat)
    rg = QRadialGradient(QPointF(hx, hy), hs * 3.4)
    rg.setColorAt(0.0, qc(RED, 85 + 70 * beat))
    rg.setColorAt(0.5, qc(PINK, 26))
    rg.setColorAt(1.0, qc(PINK, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(rg)
    p.drawEllipse(QPointF(hx, hy), hs * 3.4, hs * 3.4)
    hp = _heart_path(hx, hy, hs)
    hg = QRadialGradient(QPointF(hx - hs * 0.35, hy - hs * 0.35), hs * 1.7)
    hg.setColorAt(0.0, qc("#ffc2cf", 250))
    hg.setColorAt(0.4, qc(RED, 245))
    hg.setColorAt(1.0, qc("#9c1f3d", 245))
    p.setPen(QPen(qc("#ffd7df", 235), 2.0))
    p.setBrush(hg)
    p.drawPath(hp)

    # ECG rolando
    ex, ey, ew, eh = x + 40, y + h * 0.72, w - 80, h * 0.2
    p.setPen(QPen(qc(CY, 70), 1.0))
    p.setBrush(qc("#03101f", 185))
    p.drawRoundedRect(QRectF(ex, ey, ew, eh), 8, 8)
    path = QPainterPath()
    phase = (t * 1.35) % 1.0
    n = int(ew / 3)
    for i in range(n):
        u = i / max(1, n - 1)
        d = abs(u - phase)
        d = min(d, 1.0 - d)
        spike = 0.0
        if d < 0.045:
            spike = 1.0 - d / 0.045
        elif d < 0.09:
            spike = -0.25 * (1.0 - (d - 0.045) / 0.045)
        base = 0.5 + 0.06 * math.sin(u * 26.0 + t * 3.0)
        py = ey + eh * (0.5 - base + 0.5) - spike * eh * 0.40
        px = ex + u * ew
        if i == 0:
            path.moveTo(px, py)
        else:
            path.lineTo(px, py)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(qc(GREEN, 85), 5.0))
    p.drawPath(path)
    p.setPen(QPen(qc("#c9ffe8", 240), 1.8))
    p.drawPath(path)
    p.setFont(ov._font(9.0, True, "Consolas", 1.0))
    p.setPen(qc(GREEN, 230))
    p.drawText(QRectF(ex + 12, ey + 8, 160, 18), Qt.AlignVCenter | Qt.AlignLeft,
               "BATIMENTOS  %d BPM" % (68 + int(6 * beat)))

    # DNA em dupla helice
    dx = x + w * 0.80
    top, bot = y + h * 0.16, y + h * 0.84
    amp = min(w, h) * 0.085
    segs = 34
    pts_a, pts_b = [], []
    for i in range(segs + 1):
        f = i / segs
        yy = top + (bot - top) * f
        ph = t * 1.3 + f * math.pi * 3.2
        pts_a.append(QPointF(dx + math.sin(ph) * amp, yy))
        pts_b.append(QPointF(dx - math.sin(ph) * amp, yy))
    for i in range(segs):
        f = i / segs
        ph = t * 1.3 + f * math.pi * 3.2
        depth = abs(math.cos(ph))
        p.setPen(QPen(qc(PURPLE, 95 + 110 * depth), 1.3))
        p.drawLine(pts_a[i], pts_b[i])
    for pts, col in ((pts_a, CY2), (pts_b, PINK)):
        path = QPainterPath()
        path.moveTo(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(qc(col, 235), 3.0))
        p.drawPath(path)
    for i in range(0, segs + 1, 3):
        _glow_dot(p, pts_a[i].x(), pts_a[i].y(), 2.4, CY2, 220, 2.8)

    _tag(ov, p, x + 22, y + 26, "SAÚDE · CORPO HUMANO", "#ffb3c2")
    _tag(ov, p, x + w - 190, y + 26, "SINAIS VITAIS", GREEN)


def scene_science(ov, p, x, y, w, h, t, age):
    _grid(p, x, y, w, h, t, 12, 44.0)
    # atomo
    ax, ay = x + w * 0.27, y + h * 0.50
    ar = min(w, h) * 0.26
    glow = QRadialGradient(QPointF(ax, ay), ar * 1.25)
    glow.setColorAt(0.0, qc(PURPLE, 85))
    glow.setColorAt(1.0, qc(PURPLE, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(glow)
    p.drawEllipse(QPointF(ax, ay), ar * 1.25, ar * 1.25)
    for k, (rot, col, spd) in enumerate(((0, CY2, 1.0), (60, PINK, -0.8), (-60, GOLD, 0.7))):
        p.save()
        p.translate(ax, ay)
        p.rotate(rot)
        pen = QPen(qc(col, 165), 1.6)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0, 0), ar, ar * 0.36)
        a = t * 2.3 * spd + k * 2.1
        _glow_dot(p, math.cos(a) * ar, math.sin(a) * ar * 0.36, 5.4, col, 250, 2.6)
        p.restore()
    ng = QRadialGradient(QPointF(ax - 4, ay - 4), ar * 0.22)
    ng.setColorAt(0.0, qc("#fff0f0", 250))
    ng.setColorAt(0.5, qc(RED, 245))
    ng.setColorAt(1.0, qc("#9c1f3d", 245))
    p.setPen(Qt.NoPen)
    p.setBrush(ng)
    p.drawEllipse(QPointF(ax, ay), ar * 0.16, ar * 0.16)

    # frasco com liquido borbulhando
    fx, fy = x + w * 0.60, y + h * 0.70
    fw, fh = min(w, h) * 0.10, min(w, h) * 0.34
    flask = QPainterPath()
    flask.moveTo(fx - fw * 0.22, fy - fh)
    flask.lineTo(fx - fw * 0.22, fy - fh * 0.55)
    flask.lineTo(fx - fw * 0.95, fy)
    flask.lineTo(fx + fw * 0.95, fy)
    flask.lineTo(fx + fw * 0.22, fy - fh * 0.55)
    flask.lineTo(fx + fw * 0.22, fy - fh)
    p.setPen(QPen(qc(CY2, 210), 2.0))
    p.setBrush(qc("#061a30", 190))
    p.drawPath(flask)
    # liquido
    p.save()
    p.setClipPath(flask)
    lvl = fy - fh * 0.30 + 4 * math.sin(t * 3.0)
    lg = QLinearGradient(0, lvl, 0, fy)
    lg.setColorAt(0.0, qc(GREEN, 205))
    lg.setColorAt(1.0, qc(CY3, 225))
    p.setPen(Qt.NoPen)
    p.setBrush(lg)
    p.drawRect(QRectF(fx - fw * 1.1, lvl, fw * 2.2, fy - lvl + 4))
    for k in range(7):
        ph = (t * 0.55 + k * 0.19) % 1.0
        bx = fx + math.sin(k * 2.7 + t * 2.2) * fw * 0.55
        by = fy - (fy - lvl) * ph
        p.setBrush(qc("#d8ffe9", int(180 * (1.0 - ph))))
        p.drawEllipse(QPointF(bx, by), 2.4 + (k % 3), 2.4 + (k % 3))
    p.restore()
    p.setPen(QPen(qc(CY2, 230), 4.0))
    p.drawLine(QPointF(fx - fw * 0.30, fy - fh), QPointF(fx + fw * 0.30, fy - fh))

    # molecula hexagonos
    mx, my = x + w * 0.84, y + h * 0.36
    mr = min(w, h) * 0.075
    p.save()
    p.translate(mx, my)
    p.rotate(t * 18.0)
    nodes = []
    for k in range(6):
        a = k * math.pi / 3.0
        nodes.append(QPointF(math.cos(a) * mr, math.sin(a) * mr))
    p.setPen(QPen(qc(CY, 175), 2.0))
    p.setBrush(Qt.NoBrush)
    for k in range(6):
        p.drawLine(nodes[k], nodes[(k + 1) % 6])
    for k, nd in enumerate(nodes):
        p.setPen(QPen(qc(CY2, 230), 1.4))
        p.setBrush(qc(CY if k % 2 else PURPLE, 235))
        p.drawEllipse(nd, 5.2, 5.2)
    p.restore()

    # formulas flutuando
    p.setFont(ov._font(14, True, "Consolas", 1.0))
    for k, (txt, fxp, fyp, col) in enumerate((("E = mc²", 0.42, 0.22, CY2), ("H₂O", 0.70, 0.20, GREEN),
                                              ("F = m·a", 0.44, 0.86, GOLD))):
        p.setPen(qc(col, 175 + 55 * math.sin(t * 2.0 + k)))
        p.drawText(QRectF(x + w * fxp, y + h * fyp + 5 * math.sin(t * 1.4 + k), 140, 24),
                   Qt.AlignVCenter | Qt.AlignLeft, txt)

    _tag(ov, p, x + 22, y + 26, "CIÊNCIA · DESCOBERTA", "#c9c0ff")
    _tag(ov, p, x + w - 190, y + 26, "EXPERIMENTO ATIVO", CY2)


def scene_nature(ov, p, x, y, w, h, t, age):
    # ceu
    sg = QLinearGradient(x, y, x, y + h)
    sg.setColorAt(0.0, qc("#07213a", 0))
    sg.setColorAt(0.6, qc("#0a3350", 90))
    sg.setColorAt(1.0, qc("#04182a", 160))
    p.fillRect(QRectF(x, y, w, h), sg)

    # sol
    sx, sy = x + w * 0.80, y + h * 0.25
    sr = min(w, h) * 0.085
    rg = QRadialGradient(QPointF(sx, sy), sr * 3.2)
    rg.setColorAt(0.0, qc("#fff3c4", 120))
    rg.setColorAt(0.4, qc(GOLD, 50))
    rg.setColorAt(1.0, qc(GOLD, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(rg)
    p.drawEllipse(QPointF(sx, sy), sr * 3.2, sr * 3.2)
    p.setBrush(qc("#ffe28a", 245))
    p.drawEllipse(QPointF(sx, sy), sr, sr)
    p.setPen(QPen(qc(GOLD, 190), 2.0))
    for k in range(14):
        a = k * math.pi / 7.0 + t * 0.25
        r1, r2 = sr * 1.25, sr * (1.55 + 0.12 * math.sin(t * 3 + k))
        p.drawLine(QPointF(sx + math.cos(a) * r1, sy + math.sin(a) * r1),
                   QPointF(sx + math.cos(a) * r2, sy + math.sin(a) * r2))

    # nuvens e chuva
    _cloud(p, x + w * 0.24 + 14 * math.sin(t * 0.4), y + h * 0.22, min(w, h) * 0.075, "#bfe6ff", 190)
    _cloud(p, x + w * 0.42 + 10 * math.sin(t * 0.33 + 1.2), y + h * 0.15, min(w, h) * 0.055, "#9fd0f0", 150)
    p.setPen(QPen(qc(CY2, 165), 1.5))
    for k in range(16):
        ph = (t * 0.85 + k * 0.137) % 1.0
        rx = x + w * 0.24 + (k - 8) * 11.0 + 18 * math.sin(t * 0.4)
        ry = y + h * 0.28 + ph * h * 0.26
        p.drawLine(QPointF(rx, ry), QPointF(rx - 3, ry + 11))

    # montanhas
    base = y + h * 0.86
    for pts, c1, c2 in (
            ([(x, base), (x + w * 0.14, y + h * 0.46), (x + w * 0.27, base)], "#1b4f78", "#0b243c"),
            ([(x + w * 0.18, base), (x + w * 0.36, y + h * 0.36), (x + w * 0.56, base)], "#23628f", "#0d2c48"),
            ([(x + w * 0.50, base), (x + w * 0.63, y + h * 0.52), (x + w * 0.78, base)], "#184468", "#0a2136")):
        mg = QLinearGradient(0, min(pt[1] for pt in pts), 0, base)
        mg.setColorAt(0.0, qc(c1, 230))
        mg.setColorAt(1.0, qc(c2, 240))
        p.setPen(QPen(qc(CY2, 80), 1.2))
        p.setBrush(mg)
        p.drawPolygon(QPolygonF([QPointF(px, py) for px, py in pts]))
    # neve nos topos
    p.setPen(Qt.NoPen)
    p.setBrush(qc("#e9fbff", 215))
    p.drawPolygon(QPolygonF([QPointF(x + w * 0.36, y + h * 0.36), QPointF(x + w * 0.335, y + h * 0.44),
                             QPointF(x + w * 0.355, y + h * 0.425), QPointF(x + w * 0.372, y + h * 0.45),
                             QPointF(x + w * 0.39, y + h * 0.43)]))

    # arvore balancando
    tx, ty = x + w * 0.14, base + 6
    sway = 5 * math.sin(t * 1.2)
    p.setPen(QPen(qc("#8a5a2a", 240), 7.0))
    p.drawLine(QPointF(tx, ty), QPointF(tx + sway * 0.4, ty - h * 0.14))
    for k, (dx, dy, rr) in enumerate(((-22, -h * 0.18, 26), (20, -h * 0.20, 28), (0, -h * 0.27, 32), (-4, -h * 0.13, 24))):
        p.setPen(Qt.NoPen)
        p.setBrush(qc("#1f8f68" if k % 2 else "#2bb37f", 225))
        p.drawEllipse(QPointF(tx + dx + sway, ty + dy), rr, rr * 0.85)

    # ondas do mar
    for k in range(2):
        path = QPainterPath()
        yy0 = y + h * (0.80 + k * 0.075)
        path.moveTo(x, yy0)
        for i in range(1, 41):
            u = i / 40.0
            px = x + u * w
            py = yy0 + 7 * math.sin(u * 18.0 + t * (2.4 - k * 0.6) + k * 1.8)
            path.lineTo(px, py)
        path.lineTo(x + w, y + h)
        path.lineTo(x, y + h)
        path.closeSubpath()
        p.setPen(QPen(qc(CY2, 150 - k * 40), 1.6))
        p.setBrush(qc("#0a3f6e" if k == 0 else "#062b4d", 150))
        p.drawPath(path)

    # passaros
    p.setPen(QPen(qc("#e9fbff", 185), 1.6))
    for k in range(3):
        bx = x + w * (0.47 + 0.05 * k) + ((t * 26 + k * 40) % 200)
        by = y + h * (0.30 + 0.04 * k) + 4 * math.sin(t * 3 + k)
        fl = 5 + 2 * math.sin(t * 6 + k)
        p.drawLine(QPointF(bx - 8, by - fl), QPointF(bx, by))
        p.drawLine(QPointF(bx, by), QPointF(bx + 8, by - fl))

    _tag(ov, p, x + 22, y + 26, "NATUREZA · MEIO AMBIENTE", "#b9ffe0")
    _tag(ov, p, x + w - 170, y + 26, "CLIMA AO VIVO", GOLD)


def scene_music(ov, p, x, y, w, h, t, age):
    _grid(p, x, y, w, h, t, 8, 56.0)
    # vinil
    vx, vy = x + w * 0.30, y + h * 0.50
    vr = min(w, h) * 0.30
    rg = QRadialGradient(QPointF(vx, vy), vr * 1.7)
    rg.setColorAt(0.0, qc(PURPLE, 70))
    rg.setColorAt(1.0, qc(PURPLE, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(rg)
    p.drawEllipse(QPointF(vx, vy), vr * 1.7, vr * 1.7)
    vg = QRadialGradient(QPointF(vx - vr * 0.3, vy - vr * 0.3), vr * 1.6)
    vg.setColorAt(0.0, qc("#2a3550", 250))
    vg.setColorAt(0.6, qc("#0b1120", 250))
    vg.setColorAt(1.0, qc("#04060d", 250))
    p.setPen(QPen(qc(CY, 175), 2.2))
    p.setBrush(vg)
    p.drawEllipse(QPointF(vx, vy), vr, vr)
    for k in range(7):
        rr = vr * (0.42 + k * 0.078)
        p.setPen(QPen(qc("#8fb4d9", 46 + k * 7), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(vx, vy), rr, rr)
    # brilho girando
    p.save()
    p.translate(vx, vy)
    p.rotate((t * 70.0) % 360.0)
    cone = QConicalGradient(QPointF(0, 0), 0)
    cone.setColorAt(0.0, qc("#ffffff", 70))
    cone.setColorAt(0.12, qc("#ffffff", 0))
    cone.setColorAt(0.5, qc(PINK, 26))
    cone.setColorAt(0.62, qc("#ffffff", 0))
    cone.setColorAt(1.0, qc("#ffffff", 70))
    p.setPen(Qt.NoPen)
    p.setBrush(cone)
    p.drawEllipse(QPointF(0, 0), vr * 0.98, vr * 0.98)
    p.restore()
    # selo central
    lr = vr * 0.27
    p.setPen(QPen(qc(CY2, 210), 1.6))
    p.setBrush(qc(PINK, 235))
    p.drawEllipse(QPointF(vx, vy), lr, lr)
    p.setFont(ov._font(int(lr * 0.40), True, "Consolas", 0.4))
    p.setPen(qc("#2a0a22", 235))
    p.drawText(QRectF(vx - lr, vy - lr * 0.72, lr * 2, lr * 0.62), Qt.AlignCenter, "JARVIS")
    p.setPen(Qt.NoPen)
    p.setBrush(qc("#02060d", 255))
    p.drawEllipse(QPointF(vx, vy), lr * 0.16, lr * 0.16)

    # equalizador
    ex, ey = x + w * 0.54, y + h * 0.62
    ew, eh = w * 0.40, h * 0.48
    bars = 22
    gap = ew / bars
    levels = list(getattr(ov, "levels", []) or [0.1])
    for i in range(bars):
        if levels:
            lv = levels[min(len(levels) - 1, int(i / bars * len(levels)))]
        else:
            lv = 0.1
        hh = eh * max(0.10, min(1.0, 0.26 + 0.70 * lv + 0.20 * abs(math.sin(t * 3.2 + i * 0.62))))
        bw = gap * 0.56
        bx = ex + i * gap
        by = ey + eh - hh
        g = QLinearGradient(0, by, 0, ey + eh)
        g.setColorAt(0.0, qc("#f0e4ff", 240))
        g.setColorAt(0.35, qc(PINK, 230))
        g.setColorAt(0.75, qc(PURPLE, 220))
        g.setColorAt(1.0, qc(CY3, 180))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(QRectF(bx, by, bw, hh), bw / 2.0, bw / 2.0)
    p.setPen(QPen(qc(CY, 70), 1.2))
    p.drawLine(QPointF(ex, ey + eh + 6), QPointF(ex + ew, ey + eh + 6))

    # notas musicais subindo
    p.setFont(ov._font(18, True, "Segoe UI Symbol"))
    for k in range(4):
        ph = (t * 0.22 + k * 0.25) % 1.0
        nx = x + w * (0.44 + 0.10 * k) + 16 * math.sin(ph * 6.0 + k)
        ny = y + h * 0.76 - ph * h * 0.56
        p.setPen(qc((CY2, PINK, GOLD, PURPLE)[k], int(220 * (1.0 - ph) ** 0.8)))
        p.drawText(QRectF(nx, ny, 30, 30), Qt.AlignCenter, "♪" if k % 2 == 0 else "♫")

    _tag(ov, p, x + 22, y + 26, "MÚSICA · SOM", "#e2c8ff")
    _tag(ov, p, x + w - 190, y + 26, "ONDA SONORA", PINK)


def scene_food(ov, p, x, y, w, h, t, age):
    _grid(p, x, y, w, h, t, 8, 50.0)
    cx, cy = x + w * 0.5, y + h * 0.62
    pw = min(w * 0.42, 380.0)
    # prato
    pg = QRadialGradient(QPointF(cx - pw * 0.2, cy - 20), pw * 1.3)
    pg.setColorAt(0.0, qc("#e9f6ff", 245))
    pg.setColorAt(0.55, qc("#9fc0dc", 235))
    pg.setColorAt(1.0, qc("#34506b", 240))
    p.setPen(QPen(qc(CY2, 200), 2.0))
    p.setBrush(pg)
    p.drawEllipse(QPointF(cx, cy), pw, pw * 0.26)
    p.setPen(QPen(qc("#5d7c99", 190), 1.6))
    p.setBrush(qc("#0c2238", 235))
    p.drawEllipse(QPointF(cx, cy - 3), pw * 0.72, pw * 0.17)
    # dome (cloche) com brilho
    dw, dh = pw * 0.62, pw * 0.36
    dome = QPainterPath()
    dome.moveTo(cx - dw, cy - 6)
    dome.cubicTo(cx - dw, cy - 6 - dh * 1.35, cx + dw, cy - 6 - dh * 1.35, cx + dw, cy - 6)
    dome.closeSubpath()
    lift = 3.0 + 2.0 * math.sin(t * 1.8)
    p.save()
    p.translate(0, -lift)
    dg = QLinearGradient(cx - dw, 0, cx + dw, 0)
    dg.setColorAt(0.0, qc("#1d5c8f", 225))
    dg.setColorAt(0.3, qc("#d9f5ff", 200))
    dg.setColorAt(0.5, qc("#7fc8ef", 170))
    dg.setColorAt(0.8, qc("#2a74a8", 200))
    dg.setColorAt(1.0, qc("#123e63", 225))
    p.setPen(QPen(qc(CY2, 225), 2.2))
    p.setBrush(dg)
    p.drawPath(dome)
    p.setPen(QPen(qc(CY2, 230), 2.0))
    p.drawLine(QPointF(cx - dw * 1.06, cy - 6), QPointF(cx + dw * 1.06, cy - 6))
    p.setPen(Qt.NoPen)
    p.setBrush(qc("#e9fbff", 220))
    p.drawEllipse(QPointF(cx, cy - 6 - dh * 1.18), 9.0, 9.0)
    # reflexo no dome
    pen = QPen(qc("#ffffff", 120), 5.0)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(cx - dw * 0.72, cy - 6 - dh * 1.02, dw * 1.44, dh * 1.8), 118 * 16, 52 * 16)
    p.restore()
    # vapor
    for k in range(3):
        path = QPainterPath()
        bx = cx - 42 + k * 42
        for i in range(24):
            u = i / 23.0
            yy = cy - dh * 0.9 - u * 120.0
            xx = bx + math.sin(u * 7.0 - t * 2.6 + k * 1.7) * (8 + 12 * u)
            if i == 0:
                path.moveTo(xx, yy)
            else:
                path.lineTo(xx, yy)
        pen = QPen(qc("#e9fbff", int(120 * (0.6 + 0.4 * math.sin(t * 2 + k)))), 3.0)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
    # garfo e faca
    for sgn in (-1, 1):
        gx = cx + sgn * (pw + 52)
        p.setPen(QPen(qc("#cfe6f8", 225), 4.0))
        p.drawLine(QPointF(gx, cy - pw * 0.42), QPointF(gx, cy + pw * 0.40))
        if sgn < 0:
            for k in (-1, 0, 1):
                p.setPen(QPen(qc("#cfe6f8", 225), 3.0))
                p.drawLine(QPointF(gx + k * 8, cy - pw * 0.42), QPointF(gx + k * 8, cy - pw * 0.58))
        else:
            blade = QPainterPath()
            blade.moveTo(gx, cy - pw * 0.58)
            blade.cubicTo(gx + 16, cy - pw * 0.40, gx + 12, cy - pw * 0.10, gx, cy - pw * 0.02)
            blade.closeSubpath()
            p.setPen(QPen(qc("#cfe6f8", 225), 2.0))
            p.setBrush(qc("#dff2ff", 200))
            p.drawPath(blade)
    # brilhos
    for k in range(6):
        ph = (t * 0.5 + k * 0.19) % 1.0
        sx = cx - pw * 0.8 + ((k * 97) % 100) / 100.0 * pw * 1.6
        sy = cy - 40 - ph * 120
        _glow_dot(p, sx, sy, 1.8, GOLD, int(200 * (1.0 - ph)), 3.0)

    _tag(ov, p, x + 22, y + 26, "GASTRONOMIA · SABORES", "#ffd2a1")
    _tag(ov, p, x + w - 190, y + 26, "RECEITA NA TELA", GOLD)


def scene_travel(ov, p, x, y, w, h, t, age):
    _stars(p, x, y, w, h, t, 60, 41)
    cx, cy = x + w * 0.38, y + h * 0.50
    R = min(w, h) * 0.33
    # globo
    gg = QRadialGradient(QPointF(cx - R * 0.35, cy - R * 0.38), R * 1.7)
    gg.setColorAt(0.0, qc("#8fe2ff", 245))
    gg.setColorAt(0.45, qc("#2378d8", 240))
    gg.setColorAt(1.0, qc("#061a44", 250))
    p.setPen(QPen(qc(CY2, 215), 2.2))
    p.setBrush(gg)
    p.drawEllipse(QPointF(cx, cy), R, R)
    p.save()
    clip = QPainterPath()
    clip.addEllipse(QRectF(cx - R, cy - R, R * 2, R * 2))
    p.setClipPath(clip)
    # meridianos girando
    for k in range(1, 6):
        ph = t * 0.4 + k * 0.55
        mw = abs(math.cos(ph)) * R
        pen = QPen(qc("#c7f4ff", 95), 1.2)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(cx, cy), max(1.0, mw), R)
    for k in range(-3, 4):
        yy = cy + R * math.sin(k * math.pi / 8.0)
        rx = math.sqrt(max(1.0, R * R - (yy - cy) ** 2))
        p.setPen(QPen(qc("#c7f4ff", 80), 1.1))
        p.drawEllipse(QPointF(cx, yy), rx, max(2.0, R * 0.07))
    # continentes estilizados
    rnd = random.Random(13)
    for k in range(9):
        ax = cx - R + ((rnd.random() * R * 2 + t * 20.0) % (R * 2))
        ay = cy - R * 0.7 + k * R * 0.17
        p.setPen(Qt.NoPen)
        p.setBrush(qc("#9ff0c9", 105))
        p.drawEllipse(QPointF(ax, ay), R * (0.16 + rnd.random() * 0.2), R * 0.065)
    p.restore()
    # rota com aviao
    a0 = (cx - R * 0.25, cy - R * 0.35)
    a1 = (cx + R * 0.10, cy - R * 1.30)
    a2 = (cx + R * 1.30, cy - R * 0.45)
    a3 = (cx + R * 0.58, cy + R * 0.30)
    path = QPainterPath()
    path.moveTo(a0[0], a0[1])
    path.cubicTo(a1[0], a1[1], a2[0], a2[1], a3[0], a3[1])
    pen = QPen(qc(GOLD, 225), 2.4)
    pen.setDashPattern([7, 5])
    pen.setDashOffset(-t * 26.0)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    # pins
    for (px, py), col, lbl in ((a0, CY2, "ORIGEM"), (a3, GREEN, "DESTINO")):
        pulse = 0.5 + 0.5 * math.sin(t * 3.4)
        rg = QRadialGradient(QPointF(px, py), 26 + 10 * pulse)
        rg.setColorAt(0.0, qc(col, 150))
        rg.setColorAt(1.0, qc(col, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(rg)
        p.drawEllipse(QPointF(px, py), 26 + 10 * pulse, 26 + 10 * pulse)
        _glow_dot(p, px, py, 5.2, col, 245, 2.4)
        _tag(ov, p, px + 14, py - 12, lbl, col, 7.5)
    # aviao andando pela rota
    u = (t * 0.11) % 1.0
    bx, by = _bez(a0, a1, a2, a3, u)
    bx2, by2 = _bez(a0, a1, a2, a3, min(1.0, u + 0.01))
    ang = math.degrees(math.atan2(by2 - by, bx2 - bx))
    p.save()
    p.translate(bx, by)
    p.rotate(ang)
    _glow_dot(p, 0, 0, 5.0, GOLD, 200, 2.8)
    p.setPen(QPen(qc("#fff6dc", 250), 1.4))
    p.setBrush(qc("#ffe9b0", 250))
    p.drawPolygon(QPolygonF([QPointF(14, 0), QPointF(-8, -8), QPointF(-3, 0), QPointF(-8, 8)]))
    p.restore()

    # bussola decorativa
    kx, ky = x + w * 0.86, y + h * 0.24
    kr = min(w, h) * 0.07
    p.setPen(QPen(qc(CY, 110), 1.4))
    p.setBrush(qc("#03101f", 170))
    p.drawEllipse(QPointF(kx, ky), kr, kr)
    for k in range(4):
        a = k * math.pi / 2.0 + t * 0.6
        p.setPen(QPen(qc(CY2 if k == 0 else DIM, 210), 2.0))
        p.drawLine(QPointF(kx - math.cos(a) * kr * 0.78, ky - math.sin(a) * kr * 0.78),
                   QPointF(kx + math.cos(a) * kr * 0.78, ky + math.sin(a) * kr * 0.78))
    p.setFont(ov._font(8.0, True, "Consolas", 1.2))
    p.setPen(qc(CY2, 215))
    p.drawText(QRectF(kx - 40, ky + kr + 8, 80, 16), Qt.AlignCenter, "ROTA GLOBAL")

    _tag(ov, p, x + 22, y + 26, "MUNDO · GEOGRAFIA", "#b8ecff")
    _tag(ov, p, x + w - 190, y + 26, "DESTINO TRAÇADO", GOLD)


def scene_vehicles(ov, p, x, y, w, h, t, age):
    _grid(p, x, y, w, h, t, 9, 50.0)
    # velocimetro
    sx, sy = x + w * 0.30, y + h * 0.56
    sr = min(w, h) * 0.34
    g = QRadialGradient(QPointF(sx, sy), sr * 1.5)
    g.setColorAt(0.0, qc("#ff9a5c", 70))
    g.setColorAt(1.0, qc("#ff9a5c", 0))
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawEllipse(QPointF(sx, sy), sr * 1.5, sr * 1.5)
    # arco de fundo
    p.setPen(QPen(qc("#0a2540", 240), 18.0))
    p.drawArc(QRectF(sx - sr, sy - sr, sr * 2, sr * 2), 210 * 16, -240 * 16)
    # faixa de velocidade (verde->amarelo->vermelho)
    steps = 40
    for i in range(steps):
        a0 = 210 - 240 * (i / steps)
        span = 240 / steps
        col = GREEN if i < steps * 0.5 else (GOLD if i < steps * 0.78 else RED)
        pen = QPen(qc(col, 205), 12.0)
        p.setPen(pen)
        p.drawArc(QRectF(sx - sr * 0.88, sy - sr * 0.88, sr * 1.76, sr * 1.76), int(a0 * 16), int(-span * 16))
    # ticks
    for i in range(13):
        a = math.radians(210 - i * 20)
        r1, r2 = sr * 0.70, sr * 0.82
        p.setPen(QPen(qc(CY2, 200), 2.2 if i % 2 == 0 else 1.2))
        p.drawLine(QPointF(sx + math.cos(a) * r1, sy - math.sin(a) * r1),
                   QPointF(sx + math.cos(a) * r2, sy - math.sin(a) * r2))
    # agulha
    frac = 0.62 + 0.30 * math.sin(t * 1.1)
    ang = math.radians(210 - 240 * frac)
    p.setPen(QPen(qc("#ffdfe4", 255), 4.0))
    p.drawLine(QPointF(sx - math.cos(ang) * sr * 0.14, sy + math.sin(ang) * sr * 0.14),
               QPointF(sx + math.cos(ang) * sr * 0.72, sy - math.sin(ang) * sr * 0.72))
    _glow_dot(p, sx, sy, 7.0, RED, 250, 2.6)
    p.setFont(ov._font(24, True, "Consolas", 1.0))
    p.setPen(qc("#fff3ea", 245))
    p.drawText(QRectF(sx - 100, sy + sr * 0.30, 200, 34), Qt.AlignCenter, "%d" % int(80 + 190 * frac))
    p.setFont(ov._font(8.0, True, "Consolas", 1.6))
    p.setPen(qc("#ffb08a", 220))
    p.drawText(QRectF(sx - 100, sy + sr * 0.30 + 36, 200, 16), Qt.AlignCenter, "KM/H · ACELERAÇÃO")

    # carro esportivo desenhado
    cx, cy = x + w * 0.72, y + h * 0.62
    cs = min(w * 0.24, 250.0)
    bounce = 2.6 * math.sin(t * 9.0)
    # linhas de velocidade
    for k in range(7):
        ph = (t * 2.2 + k * 0.19) % 1.0
        ly = cy - cs * 0.18 + k * 13
        lx = cx + cs * 0.55 - ph * cs * 1.8
        ll = cs * (0.25 + 0.15 * ((k * 37) % 10) / 10.0)
        p.setPen(QPen(qc(CY2, int(150 * (1.0 - ph))), 2.0))
        p.drawLine(QPointF(lx, ly), QPointF(lx - ll, ly))
    p.save()
    p.translate(cx, cy + bounce)
    body = QPainterPath()
    body.moveTo(-cs * 0.62, cs * 0.10)
    body.cubicTo(-cs * 0.60, -cs * 0.06, -cs * 0.30, -cs * 0.10, -cs * 0.22, -cs * 0.10)
    body.cubicTo(-cs * 0.14, -cs * 0.36, cs * 0.10, -cs * 0.38, cs * 0.22, -cs * 0.10)
    body.cubicTo(cs * 0.42, -cs * 0.08, cs * 0.60, 0.0, cs * 0.62, cs * 0.10)
    body.lineTo(cs * 0.58, cs * 0.22)
    body.lineTo(-cs * 0.58, cs * 0.22)
    body.closeSubpath()
    cg = QLinearGradient(0, -cs * 0.38, 0, cs * 0.24)
    cg.setColorAt(0.0, qc("#ffd2b0", 245))
    cg.setColorAt(0.25, qc("#ff7a45", 245))
    cg.setColorAt(1.0, qc("#7a1f0e", 245))
    p.setPen(QPen(qc("#ffe1cc", 230), 2.0))
    p.setBrush(cg)
    p.drawPath(body)
    # vidro
    win = QPainterPath()
    win.moveTo(-cs * 0.16, -cs * 0.14)
    win.cubicTo(-cs * 0.08, -cs * 0.32, cs * 0.08, -cs * 0.33, cs * 0.17, -cs * 0.14)
    win.closeSubpath()
    p.setBrush(qc("#0a2a44", 235))
    p.setPen(QPen(qc(CY2, 190), 1.4))
    p.drawPath(win)
    # farol
    p.setPen(Qt.NoPen)
    p.setBrush(qc("#fff6d6", 250))
    p.drawEllipse(QPointF(cs * 0.55, cs * 0.03), 7.0, 4.0)
    # rodas girando
    for wx in (-cs * 0.36, cs * 0.36):
        p.setPen(QPen(qc("#e6f4ff", 235), 2.4))
        p.setBrush(qc("#050b14", 250))
        p.drawEllipse(QPointF(wx, cs * 0.22), cs * 0.105, cs * 0.105)
        a = t * 12.0
        for k in range(3):
            aa = a + k * math.pi / 3.0
            p.setPen(QPen(qc("#9fd8ff", 190), 1.6))
            p.drawLine(QPointF(wx - math.cos(aa) * cs * 0.085, cs * 0.22 - math.sin(aa) * cs * 0.085),
                       QPointF(wx + math.cos(aa) * cs * 0.085, cs * 0.22 + math.sin(aa) * cs * 0.085))
    p.restore()

    _tag(ov, p, x + 22, y + 26, "VELOCIDADE · MOTORES", "#ffc2a1")
    _tag(ov, p, x + w - 190, y + 26, "TELEMETRIA", CY2)


def scene_games(ov, p, x, y, w, h, t, age):
    _grid(p, x, y, w, h, t, 14, 36.0)
    cx, cy = x + w * 0.5, y + h * 0.52
    gw = min(w * 0.44, 400.0)
    gh = gw * 0.48
    # controles flutuando (pixels)
    rnd = random.Random(23)
    for k in range(12):
        px = x + rnd.random() * w
        py = y + ((rnd.random() * h + t * (12 + k * 3)) % h)
        sz = 6 + (k % 4) * 4
        p.setPen(Qt.NoPen)
        p.setBrush(qc((CY, PURPLE, PINK, GOLD, GREEN)[k % 5], 55 + (k % 3) * 25))
        p.drawRect(QRectF(px, py, sz, sz))
    # cabo
    path = QPainterPath()
    path.moveTo(cx, cy - gh * 0.35)
    path.cubicTo(cx + 20, cy - gh * 1.1, cx + gw * 0.6, cy - gh * 0.9, cx + gw * 0.7, cy - gh * 1.6)
    p.setPen(QPen(qc(CY, 150), 3.0))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    # corpo do controle
    body = QPainterPath()
    body.addRoundedRect(QRectF(cx - gw * 0.5, cy - gh * 0.42, gw, gh * 0.84), gh * 0.42, gh * 0.42)
    body.addEllipse(QPointF(cx - gw * 0.36, cy + gh * 0.38), gh * 0.30, gh * 0.42)
    body.addEllipse(QPointF(cx + gw * 0.36, cy + gh * 0.38), gh * 0.30, gh * 0.42)
    body = body.simplified()
    bg = QLinearGradient(0, cy - gh * 0.5, 0, cy + gh * 0.8)
    bg.setColorAt(0.0, qc("#2a3f6e", 250))
    bg.setColorAt(0.5, qc("#131e3a", 250))
    bg.setColorAt(1.0, qc("#080f20", 250))
    p.setPen(QPen(qc(CY2, 205), 2.2))
    p.setBrush(bg)
    p.drawPath(body)
    # brilho superior
    p.setPen(QPen(qc("#bfe9ff", 80), 2.0))
    p.drawLine(QPointF(cx - gw * 0.30, cy - gh * 0.30), QPointF(cx - gw * 0.08, cy - gh * 0.34))
    # dpad
    dx, dy = cx - gw * 0.26, cy - gh * 0.02
    ds = gh * 0.20
    p.setPen(Qt.NoPen)
    p.setBrush(qc("#0a1426", 250))
    p.drawRoundedRect(QRectF(dx - ds, dy - ds * 0.36, ds * 2, ds * 0.72), 4, 4)
    p.drawRoundedRect(QRectF(dx - ds * 0.36, dy - ds, ds * 0.72, ds * 2), 4, 4)
    p.setPen(QPen(qc(CY, 130), 1.2))
    p.setBrush(qc("#24395f", 240))
    p.drawRoundedRect(QRectF(dx - ds * 0.9, dy - ds * 0.30, ds * 1.8, ds * 0.60), 3, 3)
    p.drawRoundedRect(QRectF(dx - ds * 0.30, dy - ds * 0.9, ds * 0.60, ds * 1.8), 3, 3)
    # botoes ABXY pulsando em sequencia
    bx, by = cx + gw * 0.26, cy - gh * 0.04
    bw = gh * 0.40
    seq = int(t * 2.4) % 4
    for k, (ax, ay, col, lbl) in enumerate(((0, -bw, GOLD, "Y"), (bw, 0, RED, "B"), (0, bw, GREEN, "A"), (-bw, 0, CY, "X"))):
        on = (k == seq)
        cxx, cyy = bx + ax, by + ay
        if on:
            _glow_dot(p, cxx, cyy, bw * 0.62, col, 190, 2.2)
        p.setPen(QPen(qc(col, 230), 1.4))
        p.setBrush(qc(col, 235 if on else 170))
        p.drawEllipse(QPointF(cxx, cyy), bw * 0.44, bw * 0.44)
        p.setFont(ov._font(int(bw * 0.52), True, "Consolas"))
        p.setPen(qc("#06101f", 235))
        p.drawText(QRectF(cxx - bw * 0.44, cyy - bw * 0.44, bw * 0.88, bw * 0.88), Qt.AlignCenter, lbl)
    # botoes centrais
    p.setPen(Qt.NoPen)
    p.setBrush(qc(DIM, 190))
    p.drawRoundedRect(QRectF(cx - 20, cy - 14, 16, 9), 4, 4)
    p.drawRoundedRect(QRectF(cx + 4, cy - 14, 16, 9), 4, 4)
    p.setFont(ov._font(8.0, True, "Consolas", 1.6))
    p.setPen(qc(CY2, 220))
    p.drawText(QRectF(cx - 80, cy - 4, 160, 16), Qt.AlignCenter, "PLAYER 1 · PRONTO")
    # brilho de acao
    for k in range(5):
        ang = -0.9 + k * 0.45
        aa = t * 1.2 + ang
        _glow_dot(p, cx + gw * 0.62 + math.cos(aa) * 26, cy - gh * 0.55 + math.sin(aa) * 16, 2.0, PINK, 150, 2.6)

    _tag(ov, p, x + 22, y + 26, "GAMES · MUNDO DIGITAL", "#d6c8ff")
    _tag(ov, p, x + w - 170, y + 26, "PRESS START", GREEN)


def _soccer_ball(p, cx, cy, r, rot, col="#f2f8ff"):
    p.save()
    p.translate(cx, cy)
    p.rotate(rot)
    p.setPen(QPen(qc("#0b1a2e", 220), 1.4))
    p.setBrush(qc(col, 245))
    p.drawEllipse(QPointF(0, 0), r, r)
    p.setPen(Qt.NoPen)
    p.setBrush(qc("#0b1a2e", 235))
    # pentagono central
    pts = []
    for k in range(5):
        a = -math.pi / 2 + k * 2 * math.pi / 5
        pts.append(QPointF(math.cos(a) * r * 0.34, math.sin(a) * r * 0.34))
    p.drawPolygon(QPolygonF(pts))
    # patches externos
    for k in range(5):
        a = -math.pi / 2 + k * 2 * math.pi / 5 + math.pi / 5
        px, py = math.cos(a) * r * 0.72, math.sin(a) * r * 0.72
        p.save()
        p.translate(px, py)
        p.rotate(math.degrees(a))
        p.drawPolygon(QPolygonF([QPointF(-r * 0.15, -r * 0.08), QPointF(r * 0.15, -r * 0.08),
                                 QPointF(r * 0.11, r * 0.14), QPointF(-r * 0.11, r * 0.14)]))
        p.restore()
    p.restore()


def scene_sports(ov, p, x, y, w, h, t, age):
    # campo em perspectiva
    fg = QLinearGradient(0, y + h * 0.38, 0, y + h)
    fg.setColorAt(0.0, qc("#0c4a3a", 235))
    fg.setColorAt(1.0, qc("#062a22", 245))
    p.setPen(Qt.NoPen)
    p.setBrush(fg)
    p.drawRect(QRectF(x, y + h * 0.38, w, h * 0.62))
    # linhas do campo
    p.setPen(QPen(qc("#c9ffe8", 120), 1.6))
    p.drawLine(QPointF(x, y + h * 0.62), QPointF(x + w, y + h * 0.62))
    p.drawEllipse(QPointF(x + w * 0.5, y + h * 0.62), w * 0.16, h * 0.12)
    p.drawLine(QPointF(x + w * 0.5, y + h * 0.38), QPointF(x + w * 0.5, y + h))
    # arquibancada ao fundo
    for k in range(3):
        yy = y + h * 0.30 + k * 10
        p.setPen(QPen(qc(CY, 30 + k * 10), 1.0))
        p.drawLine(QPointF(x + 20, yy), QPointF(x + w - 20, yy))
    for k in range(40):
        rnd = ((k * 37) % 100) / 100.0
        p.setPen(Qt.NoPen)
        p.setBrush(qc((CY, PINK, GOLD, GREEN)[k % 4], int(120 + 80 * math.sin(t * 3 + k))))
        p.drawEllipse(QPointF(x + 30 + rnd * (w - 60), y + h * 0.30 + (k % 3) * 10), 2.2, 2.2)

    # trajetoria da bola
    p0 = (x + w * 0.10, y + h * 0.86)
    p1 = (x + w * 0.30, y + h * 0.05)
    p2 = (x + w * 0.72, y + h * 0.05)
    p3 = (x + w * 0.88, y + h * 0.66)
    path = QPainterPath()
    path.moveTo(p0[0], p0[1])
    path.cubicTo(p1[0], p1[1], p2[0], p2[1], p3[0], p3[1])
    pen = QPen(qc(GOLD, 150), 2.0)
    pen.setDashPattern([6, 7])
    pen.setDashOffset(-t * 30.0)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    u = (t * 0.30) % 1.0
    bx, by = _bez(p0, p1, p2, p3, u)
    br = min(w, h) * 0.068
    # rastro
    for k in range(1, 7):
        uu = max(0.0, u - k * 0.022)
        tx, ty = _bez(p0, p1, p2, p3, uu)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(CY2, int(90 - k * 12)))
        rr = br * (1.0 - k * 0.11)
        p.drawEllipse(QPointF(tx, ty), rr, rr)
    _soccer_ball(p, bx, by, br, t * 260.0)

    # placar
    sx, sy = x + w * 0.5 - 110, y + 20
    p.setPen(QPen(qc(GOLD, 150), 1.4))
    p.setBrush(qc("#03101f", 220))
    p.drawRoundedRect(QRectF(sx, sy, 220, 46), 10, 10)
    p.setFont(ov._font(9.0, True, "Consolas", 1.8))
    p.setPen(qc(DIM, 220))
    p.drawText(QRectF(sx, sy + 5, 220, 14), Qt.AlignCenter, "PLACAR AO VIVO")
    p.setFont(ov._font(18, True, "Consolas", 2.0))
    p.setPen(qc("#f4fdff", 245))
    p.drawText(QRectF(sx, sy + 17, 220, 26), Qt.AlignCenter, "2  ×  1")

    _tag(ov, p, x + 22, y + h - 50, "ESPORTES · COMPETIÇÃO", "#c9ffe8")
    _tag(ov, p, x + w - 210, y + h - 50, "JOGO EM ANDAMENTO", GOLD)


def scene_news(ov, p, x, y, w, h, t, age):
    _grid(p, x, y, w, h, t, 10, 46.0)
    # torre de transmissao
    tx, ty = x + w * 0.24, y + h * 0.82
    th = h * 0.56
    p.setPen(QPen(qc(CY2, 220), 2.6))
    p.drawLine(QPointF(tx, ty), QPointF(tx, ty - th))
    for k in range(7):
        f0 = k / 7.0
        f1 = (k + 1) / 7.0
        w0 = 4 + f0 * 34
        w1 = 4 + f1 * 34
        yy0, yy1 = ty - th * (0.30 + f0 * 0.70), ty - th * (0.30 + f1 * 0.70)
        p.setPen(QPen(qc(CY, 150), 1.5))
        p.drawLine(QPointF(tx - w0, yy0), QPointF(tx + w1, yy1))
        p.drawLine(QPointF(tx + w0, yy0), QPointF(tx - w1, yy1))
        p.drawLine(QPointF(tx - w1, yy1), QPointF(tx + w1, yy1))
    # ondas de radio
    ax, ay = tx, ty - th
    for k in range(4):
        ph = (t * 0.55 + k * 0.25) % 1.0
        rr = 26 + ph * 170
        al = int(215 * (1.0 - ph))
        pen = QPen(qc(GOLD if k % 2 else CY2, al), 2.4)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(ax - rr, ay - rr, rr * 2, rr * 2), 30 * 16, 60 * 16)
        p.drawArc(QRectF(ax - rr, ay - rr, rr * 2, rr * 2), 150 * 16, 60 * 16)
    # luz vermelha no topo
    beat = 0.5 + 0.5 * math.sin(t * 6.0)
    _glow_dot(p, ax, ay, 4.5, RED, 220 + 35 * beat, 3.4)

    # jornal/cartao de noticia
    nx, ny = x + w * 0.44, y + h * 0.20
    nw, nh = w * 0.50, h * 0.64
    ng = QLinearGradient(nx, ny, nx, ny + nh)
    ng.setColorAt(0.0, qc("#0c2f52", 240))
    ng.setColorAt(1.0, qc("#05182c", 240))
    p.setPen(QPen(qc(CY2, 190), 1.8))
    p.setBrush(ng)
    p.drawRoundedRect(QRectF(nx, ny, nw, nh), 10, 10)
    p.setFont(ov._font(11, True, spacing=2.4))
    p.setPen(qc(GOLD, 235))
    p.drawText(QRectF(nx + 18, ny + 12, nw - 36, 22), Qt.AlignVCenter | Qt.AlignLeft, "JORNAL JARVIS  ·  AO VIVO")
    p.setPen(QPen(qc(CY, 80), 1.0))
    p.drawLine(QPointF(nx + 18, ny + 38), QPointF(nx + nw - 18, ny + 38))
    # manchete
    he = ease(max(0.0, min(1.0, age / 0.8)))
    p.setFont(ov._font(17, True))
    p.setPen(qc("#f4fdff", int(240 * he)))
    p.drawText(QRectF(nx + 18, ny + 48, nw - 36, 28), Qt.AlignVCenter | Qt.AlignLeft, "ÚLTIMA HORA")
    p.setFont(ov._font(9.5, False))
    p.setPen(qc(CY2, int(220 * he)))
    p.drawText(QRectF(nx + 18, ny + 78, nw - 36, 18), Qt.AlignVCenter | Qt.AlignLeft,
               "Informação verificada e explicada em tempo real")
    # bloco de imagem
    ix, iy, iw, ih = nx + 18, ny + 104, nw - 36, nh * 0.34
    ig = QLinearGradient(ix, iy, ix + iw, iy + ih)
    ig.setColorAt(0.0, qc("#1d5f95", 235))
    ig.setColorAt(0.5, qc("#2f8cff", 220))
    ig.setColorAt(1.0, qc("#0a2b52", 235))
    p.setPen(QPen(qc(CY, 110), 1.2))
    p.setBrush(ig)
    p.drawRoundedRect(QRectF(ix, iy, iw, ih), 8, 8)
    # grafico de barras dentro do bloco
    p.setPen(Qt.NoPen)
    for k in range(9):
        bh = ih * (0.22 + 0.55 * abs(math.sin(t * 1.4 + k * 0.7)))
        p.setBrush(qc(CY2 if k % 2 else GOLD, 150))
        p.drawRoundedRect(QRectF(ix + 18 + k * (iw - 36) / 9.0, iy + ih - 14 - bh, (iw - 36) / 9.0 * 0.56, bh), 3, 3)
    # linhas de texto animadas
    rnd = random.Random(29)
    ly = iy + ih + 18
    for k in range(4):
        e = ease(max(0.0, min(1.0, (age - 0.35 - k * 0.12) / 0.5)))
        lw = (nw - 36) * (0.55 + 0.42 * rnd.random()) * e
        p.setPen(Qt.NoPen)
        p.setBrush(qc("#bfe6ff" if k == 0 else DIM, 130 if k == 0 else 90))
        p.drawRoundedRect(QRectF(nx + 18, ly, lw, 8), 4, 4)
        ly += 20.0

    # ticker na base do cenario
    tyy = y + h - 46
    p.fillRect(QRectF(x, tyy, w, 26), qc("#03101f", 220))
    p.setPen(QPen(qc(GOLD, 100), 1.0))
    p.drawLine(QPointF(x, tyy), QPointF(x + w, tyy))
    ticker = "NOTÍCIA  ●  URGENTE  ●  VERIFICADO  ●  EXPLICADO  ●  ATUALIZADO  ●  "
    f = ov._font(9.0, True, "Consolas", 1.4)
    p.setFont(f)
    fm = QFontMetrics(f)
    tw = fm.horizontalAdvance(ticker)
    off = (t * 70.0) % tw
    p.save()
    p.setClipRect(QRectF(x, tyy, w, 26))
    p.setPen(qc(GOLD, 220))
    for k in range(-1, int(w / max(1, tw)) + 2):
        p.drawText(QRectF(x - off + k * tw, tyy, tw, 26), Qt.AlignVCenter | Qt.AlignLeft, ticker)
    p.restore()


def scene_concept(ov, p, x, y, w, h, t, age):
    _grid(p, x, y, w, h, t, 14, 42.0)
    cx, cy = x + w * 0.5, y + h * 0.48
    R = min(w, h) * 0.20
    # brilho
    rg = QRadialGradient(QPointF(cx, cy), R * 3.4)
    c0 = _SCENE_GLOW.get(getattr(ov, "topic_scene", "concept"), CY)
    rg.setColorAt(0.0, qc(c0, 82))
    rg.setColorAt(0.45, qc(CY3, 30))
    rg.setColorAt(1.0, qc(CY3, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(rg)
    p.drawEllipse(QPointF(cx, cy), R * 3.4, R * 3.4)

    kws = list(getattr(ov, "topic_keywords", []) or [])
    while len(kws) < 4:
        kws.append(("ANÁLISE", "SÍNTESE", "CONTEXTO", "RESPOSTA")[len(kws)])
    kws = kws[:5]
    orbit = R * 2.15
    # aneis
    for k, (m, al, spd, dash) in enumerate(((2.55, 70, 26, None), (2.15, 120, -34, None), (1.72, 80, 48, (4, 6)))):
        rr = R * m
        pen = QPen(qc(CY if k != 1 else PURPLE, al), 1.5)
        if dash:
            pen.setDashPattern(list(dash))
            pen.setDashOffset(-t * 20.0)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(cx, cy), rr, rr)
        pen2 = QPen(qc(CY2 if k != 1 else PINK, 200 - k * 30), 2.8)
        pen2.setCapStyle(Qt.RoundCap)
        p.setPen(pen2)
        a0 = (t * spd + k * 110) % 360
        p.drawArc(QRectF(cx - rr, cy - rr, rr * 2, rr * 2), int(a0 * 16), int((70 - k * 12) * 16))

    # nucleo pulsante
    pulse = 0.5 + 0.5 * math.sin(t * 3.0)
    for k in range(3):
        rr = R * (0.55 + k * 0.22) + 6 * pulse
        p.setPen(QPen(qc(CY2, 120 - k * 30), 1.8))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(cx, cy), rr, rr)
    cg = QRadialGradient(QPointF(cx - R * 0.22, cy - R * 0.24), R * 0.95)
    cg.setColorAt(0.0, qc("#f0fdff", 250))
    cg.setColorAt(0.32, qc(CY2, 240))
    cg.setColorAt(0.7, qc(c0, 225))
    cg.setColorAt(1.0, qc(CY3, 220))
    p.setPen(QPen(qc(CY2, 210), 2.0))
    p.setBrush(cg)
    p.drawEllipse(QPointF(cx, cy), R * 0.5, R * 0.5)
    p.setFont(ov._font(int(R * 0.30), True, "Consolas", 1.4))
    p.setPen(qc("#02101f", 230))
    p.drawText(QRectF(cx - R * 0.5, cy - R * 0.5, R, R), Qt.AlignCenter, "IA")

    # nos com palavras-chave orbitando
    n = len(kws)
    cols = (CY2, GOLD, PINK, GREEN, PURPLE)
    f = ov._font(8.5, True, "Consolas", 0.8)
    fm = QFontMetrics(f)
    for i, word in enumerate(kws):
        a = -math.pi / 2 + i * 2 * math.pi / n + t * 0.16
        nx = cx + math.cos(a) * orbit
        ny = cy + math.sin(a) * orbit * 0.86
        col = cols[i % len(cols)]
        # linha do centro ate o no
        lg = QLinearGradient(cx, cy, nx, ny)
        lg.setColorAt(0.0, qc(col, 0))
        lg.setColorAt(1.0, qc(col, 150))
        p.setPen(QPen(QBrush(lg), 1.4))
        p.drawLine(QPointF(cx + math.cos(a) * R * 0.5, cy + math.sin(a) * R * 0.5),
                   QPointF(nx - math.cos(a) * 26, ny - math.sin(a) * 26))
        _glow_dot(p, nx, ny, 4.2, col, 235, 2.8)
        tw = min(fm.horizontalAdvance(word) + 20, orbit * 1.3)
        rect = QRectF(nx - tw / 2.0, ny - 12, tw, 24)
        p.setPen(QPen(qc(col, 160), 1.2))
        p.setBrush(qc("#03101f", 215))
        p.drawRoundedRect(rect, 12, 12)
        p.setFont(f)
        p.setPen(qc(col, 240))
        label = fm.elidedText(str(word), Qt.ElideRight, int(tw - 16))
        p.drawText(rect, Qt.AlignCenter, label)

    # selo do tema
    title = " ".join(str(getattr(ov, "topic_title", "") or "").split())
    if title:
        p.setFont(ov._font(10.0, True, spacing=0.6))
        p.setPen(qc("#e9fbff", 225))
        p.drawText(QRectF(x + 30, y + h - 92, w - 60, 20), Qt.AlignCenter,
                   QFontMetrics(p.font()).elidedText(title, Qt.ElideRight, int(w - 70)))


_SCENES = {
    "blackhole": scene_blackhole,
    "space": scene_space,
    "tech": scene_tech,
    "money": scene_money,
    "health": scene_health,
    "science": scene_science,
    "nature": scene_nature,
    "music": scene_music,
    "food": scene_food,
    "travel": scene_travel,
    "vehicles": scene_vehicles,
    "games": scene_games,
    "sports": scene_sports,
    "news": scene_news,
    "concept": scene_concept,
}


def draw(ov, p, rect, t):
    """Desenha o palco animado do tema (chamado por AgentOverlay._draw_topic_stage)."""
    label = ov.topic_label or "VISUALIZAÇÃO DO TEMA"
    scene = ov.topic_scene or "concept"
    ov._panel(p, rect, label, title_right="ANIMAÇÃO AO VIVO")
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    ix, iy, iw, ih = x + 12.0, y + 42.0, w - 24.0, h - 54.0
    r = QRectF(ix, iy, iw, ih)
    age = max(0.0, time.monotonic() - float(getattr(ov, "topic_t0", 0.0)))
    enter = ease(min(1.0, age / 0.55))

    p.save()
    clip = QPainterPath()
    clip.addRoundedRect(r, 12, 12)
    p.setClipPath(clip)
    bg = QLinearGradient(ix, iy, ix, iy + ih)
    bg.setColorAt(0.0, qc("#041428", 248))
    bg.setColorAt(0.55, qc("#020d1c", 248))
    bg.setColorAt(1.0, qc("#01060f", 252))
    p.fillRect(r, bg)
    glow_col = _SCENE_GLOW.get(scene, CY)
    rg = QRadialGradient(QPointF(ix + iw * 0.5, iy + ih * 0.48), max(iw, ih) * 0.62)
    rg.setColorAt(0.0, qc(glow_col, 40))
    rg.setColorAt(0.5, qc(CY3, 14))
    rg.setColorAt(1.0, qc("#000000", 0))
    p.fillRect(r, rg)
    _grid(p, ix, iy, iw, ih, t, 12, 48.0)

    p.save()
    p.setOpacity(enter)
    try:
        _SCENES.get(scene, scene_concept)(ov, p, ix, iy, iw, ih, t, age)
    finally:
        p.restore()

    # scanline
    sy = iy + ((t * 72.0) % (ih + 90.0)) - 45.0
    sg = QLinearGradient(0, sy - 36, 0, sy + 36)
    sg.setColorAt(0.0, qc(CY, 0))
    sg.setColorAt(0.5, qc(CY, 16))
    sg.setColorAt(1.0, qc(CY, 0))
    p.fillRect(QRectF(ix, sy - 36, iw, 72), sg)

    # cantos HUD
    p.setPen(QPen(qc(CY2, 150), 1.6))
    bl = 20.0
    for px, py, sx, sy2 in ((ix + 10, iy + 10, 1, 1), (ix + iw - 10, iy + 10, -1, 1),
                            (ix + 10, iy + ih - 10, 1, -1), (ix + iw - 10, iy + ih - 10, -1, -1)):
        p.drawLine(QPointF(px, py), QPointF(px + bl * sx, py))
        p.drawLine(QPointF(px, py), QPointF(px, py + bl * sy2))

    # rodape interno com palavras-chave
    kws = list(getattr(ov, "topic_keywords", []) or [])
    if kws:
        fg = QLinearGradient(0, iy + ih - 46, 0, iy + ih)
        fg.setColorAt(0.0, qc("#01060f", 0))
        fg.setColorAt(1.0, qc("#01060f", 225))
        p.fillRect(QRectF(ix, iy + ih - 46, iw, 46), fg)
        _chips(ov, p, ix + 16, iy + ih - 31, kws, iw - 32)
    # selo ao vivo no canto superior direito do cenario
    p.setFont(ov._font(7.5, True, "Consolas", 1.2))
    p.setPen(qc(DIM, 190))
    pulse = 0.5 + 0.5 * math.sin(t * 4.0)
    p.setPen(Qt.NoPen)
    p.setBrush(qc(GREEN, 150 + 100 * pulse))
    p.drawEllipse(QPointF(ix + iw - 128, iy + 17), 3.0, 3.0)
    p.setPen(qc(DIM, 190))
    p.drawText(QRectF(ix + iw - 120, iy + 8, 112, 18), Qt.AlignVCenter | Qt.AlignRight, "ILUSTRAÇÃO AO VIVO")
    p.restore()

    # moldura viva
    cone = QConicalGradient(QPointF(r.center()), (t * 30.0) % 360.0)
    cone.setColorAt(0.0, qc(CY, 190))
    cone.setColorAt(0.2, QColor(255, 255, 255, 60))
    cone.setColorAt(0.5, qc(CY3, 140))
    cone.setColorAt(0.8, qc(glow_col, 60))
    cone.setColorAt(1.0, qc(CY, 190))
    p.setPen(QPen(QBrush(cone), 1.6))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(r, 12, 12)
