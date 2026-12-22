# -*- coding: utf-8 -*-
"""Voz do Jarvis via VoiceStudio (VoxCPM2), em localhost.

Se o VoiceStudio estiver desligado ou falhar, falar() devolve None e o Jarvis usa a voz de reserva.
"""
import hashlib
import json
import os
import re
import tempfile

import requests

BASE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(BASE, "config.json")
MAX_CHARS = 600
_CACHE_DIR = os.path.join(tempfile.gettempdir(), "jarvis_voz_cache")


def _cfg():
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            return json.load(f).get("voz", {})
    except Exception:
        return {}


def _partes(texto):
    frases = re.split(r"(?<=[.!?])\s+", texto.strip())
    blocos, atual = [], ""
    for f in frases:
        while len(f) > MAX_CHARS:
            corte = f.rfind(" ", 0, MAX_CHARS)
            corte = corte if corte > 0 else MAX_CHARS
            blocos.append(f[:corte].strip())
            f = f[corte:].strip()
        if len(atual) + len(f) + 1 <= MAX_CHARS:
            atual = (atual + " " + f).strip()
        else:
            if atual:
                blocos.append(atual)
            atual = f
    if atual:
        blocos.append(atual)
    return [b for b in blocos if b]


def _chave(texto, cfg):
    raw = "|".join([texto, str(cfg.get("perfil")), str(cfg.get("modelo")), str(cfg.get("velocidade"))])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def falar(texto):
    """Gera WAV(s) para o texto. Retorna lista de caminhos, ou None se a voz nao estiver disponivel."""
    cfg = _cfg()
    if not cfg.get("habilitada", False) or not texto:
        return None
    url = cfg.get("url", "http://127.0.0.1:3900").rstrip("/")
    timeout = float(cfg.get("timeout_segundos", 30))
    os.makedirs(_CACHE_DIR, exist_ok=True)
    caminhos = []
    try:
        for bloco in _partes(texto):
            arq = os.path.join(_CACHE_DIR, _chave(bloco, cfg) + ".wav")
            if cfg.get("cache_habilitado", True) and os.path.exists(arq):
                caminhos.append(arq)
                continue
            body = {
                "model": cfg.get("modelo", "voxcpm2"),
                "input": bloco,
                "voice": cfg.get("perfil", "default"),
                "response_format": "wav",
                "language": cfg.get("idioma", "pt"),
                "speed": cfg.get("velocidade", 0.96),
            }
            if cfg.get("descricao"):
                body["description"] = cfg["descricao"]
            r = requests.post(url + "/v1/audio/speech", data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                              headers={"Content-Type": "application/json; charset=utf-8"}, timeout=timeout)
            if r.status_code != 200 or not r.headers.get("Content-Type", "").startswith("audio/"):
                return None
            with open(arq, "wb") as f:
                f.write(r.content)
            caminhos.append(arq)
        return caminhos
    except Exception:
        return None
