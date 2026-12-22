# -*- coding: utf-8 -*-
"""Leitura local de texto na tela (RapidOCR ONNX, português) - sem tokens, sem API."""
import logging
import threading

_engine = None
_lock = threading.Lock()


def _get_engine():
    global _engine
    if _engine is not None:
        return _engine
    with _lock:
        if _engine is not None:
            return _engine
        try:
            logging.getLogger("RapidOCR").setLevel(logging.ERROR)
            logging.getLogger("RapidOCR").propagate = False
        except Exception:
            pass
        from rapidocr import RapidOCR
        _engine = RapidOCR(params={"Rec.lang_type": "pt"})
    return _engine


def ocr_lines(image_path, max_lines=40):
    """Retorna as linhas de texto reconhecidas na imagem (ordem aproximada de cima para baixo)."""
    try:
        eng = _get_engine()
        res = eng(image_path)
        txts = getattr(res, "txts", None)
        if txts is None and isinstance(res, tuple):
            txts = res[1]
        out = []
        seen = set()
        for t in (txts or []):
            s = " ".join(str(t).split()).strip()
            if len(s) < 2 or s in seen:
                continue
            seen.add(s)
            out.append(s)
            if len(out) >= max_lines:
                break
        return out
    except Exception:
        return []


def _norm_txt(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s).lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def ocr_find(image_path, query, min_y=0):
    """Procura um texto na imagem. Retorna (x, y, texto) do centro da palavra/linha encontrada, ou None."""
    try:
        eng = _get_engine()
        res = eng(image_path)
        txts = list(getattr(res, "txts", None) or [])
        boxes = getattr(res, "boxes", None)
        if boxes is None:
            return None
        q = _norm_txt(query).strip()
        if not q:
            return None
        best = None
        for box, txt in zip(boxes, txts):
            t = _norm_txt(txt)
            if q in t or (t and t in q and len(t) >= 4):
                pts = [(float(p[0]), float(p[1])) for p in box]
                x = sum(p[0] for p in pts) / len(pts)
                y = sum(p[1] for p in pts) / len(pts)
                if y < min_y:
                    continue
                score = len(t)
                if best is None or score > best[0]:
                    best = (score, int(x), int(y), str(txt))
        return (best[1], best[2], best[3]) if best else None
    except Exception:
        return None


def ocr_text(image_path, max_lines=40, max_chars=600):
    lines = ocr_lines(image_path, max_lines=max_lines)
    return " | ".join(lines)[:max_chars], lines
