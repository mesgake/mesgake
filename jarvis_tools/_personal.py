# -*- coding: utf-8 -*-
"""Timers, lembretes, anotacoes e clima. Dados ficam em %APPDATA%\\Jarvis (fora do git)."""
import datetime
import json
import os
import re
import threading
import time
import unicodedata

from ._util import ok, fail, register

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

_NOTIFY = [None]


def set_notifier(fn):
    """O Jarvis registra aqui a funcao que fala o aviso (timer/lembrete disparou)."""
    _NOTIFY[0] = fn


def _notify(msg):
    fn = _NOTIFY[0]
    if fn:
        try:
            fn(msg)
            return
        except Exception:
            pass
    print("[Jarvis]", msg, flush=True)


def _dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "Jarvis")
    os.makedirs(d, exist_ok=True)
    return d


def _load(name, default):
    try:
        with open(os.path.join(_dir(), name), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save(name, data):
    with open(os.path.join(_dir(), name), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s).lower())
    return "".join(c for c in s if not unicodedata.combining(c))


@register("set_timer", {
    "type": "object",
    "properties": {"seconds": {"type": "integer", "minimum": 1}, "label": {"type": "string"}},
    "required": ["seconds"],
}, "Cria um temporizador que avisa depois de alguns segundos. Use para 'timer de dez minutos', 'me avisa em cinco minutos'.")
def set_timer(seconds, label=None):
    seconds = int(seconds)
    if seconds <= 0 or seconds > 24 * 3600:
        return fail("Tempo invalido para o timer.")
    txt = label or "tempo"
    def _fire():
        _notify("Chefe, o timer de %s terminou." % txt)
    t = threading.Timer(seconds, _fire)
    t.daemon = True
    t.start()
    return ok("Timer de %d segundos criado, chefe." % seconds,
              {"seconds": seconds, "label": txt, "fires_at": time.time() + seconds})


def _parse_when(when):
    """Aceita '+2h', '+30min', 'HH:MM', 'amanha HH:MM', 'amanha'. Retorna datetime ou None."""
    w = _norm(when).strip()
    now = datetime.datetime.now()
    m = re.match(r"^\+\s*(\d+)\s*(h|hora|horas|min|minuto|minutos)$", w)
    if m:
        n = int(m.group(1))
        delta = datetime.timedelta(hours=n) if m.group(2).startswith("h") else datetime.timedelta(minutes=n)
        return now + delta
    amanha = w.startswith("amanha")
    m = re.search(r"(\d{1,2})(?::|h)(\d{2})?", w)
    if m or amanha:
        hh = int(m.group(1)) if m else 9
        mm = int(m.group(2) or 0) if m else 0
        if hh > 23 or mm > 59:
            return None
        d = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if amanha:
            d = d + datetime.timedelta(days=1)
        elif d <= now:
            d = d + datetime.timedelta(days=1)
        return d
    return None


@register("add_reminder", {
    "type": "object",
    "properties": {"text": {"type": "string"}, "when": {"type": "string"}},
    "required": ["text", "when"],
}, "Cria um lembrete para uma hora ou data (ex.: 'me lembra de tomar agua as tres da tarde').")
def add_reminder(text, when):
    dt = _parse_when(when)
    if dt is None:
        return fail("Nao entendi o horario '%s'. Diga, por exemplo, 'as 15:00' ou 'daqui a 2 horas'." % when)
    items = _load("lembretes.json", [])
    item = {"text": str(text), "at": dt.isoformat(timespec="minutes"), "done": False}
    items.append(item)
    _save("lembretes.json", items)
    delay = max(1.0, (dt - datetime.datetime.now()).total_seconds())
    def _fire():
        _notify("Chefe, lembrete: %s." % text)
        cur = _load("lembretes.json", [])
        for it in cur:
            if it.get("text") == item["text"] and it.get("at") == item["at"]:
                it["done"] = True
        _save("lembretes.json", cur)
    t = threading.Timer(delay, _fire)
    t.daemon = True
    t.start()
    return ok("Lembrete marcado para %s, chefe." % dt.strftime("%d/%m %H:%M"), item)


@register("take_note", {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
}, "Salva uma anotacao para lembrar depois. Use para 'anota ai comprar cafe'.")
def take_note(text):
    notas = _load("notas.json", [])
    nota = {"text": str(text), "at": datetime.datetime.now().isoformat(timespec="minutes")}
    notas.append(nota)
    _save("notas.json", notas)
    return ok("Anotado, chefe.", nota)


@register("search_notes", {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}, "Busca nas anotacoes salvas. Use para 'o que eu anotei sobre o projeto', 'le minhas anotacoes'.")
def search_notes(query):
    q = _norm(query).strip()
    notas = _load("notas.json", [])
    hits = [n for n in notas if q and q in _norm(n.get("text", ""))]
    if not hits and q in ("", "hoje"):
        hits = notas[-5:]
    if not hits:
        return fail("Nao achei anotacoes sobre %s, chefe." % query, {"hits": []})
    txt = " | ".join(h["text"] for h in hits[-5:])
    return ok("Suas anotacoes: " + txt, {"hits": hits[-5:]})


_WMO = {0: "céu limpo", 1: "quase sem nuvens", 2: "parcialmente nublado", 3: "nublado",
        45: "neblina", 48: "neblina", 51: "garoa fraca", 53: "garoa", 55: "garoa forte",
        61: "chuva fraca", 63: "chuva", 65: "chuva forte", 80: "pancadas de chuva",
        81: "pancadas de chuva", 82: "pancadas fortes", 95: "trovoadas"}


@register("get_weather", {
    "type": "object",
    "properties": {"city": {"type": "string"}},
    "additionalProperties": False,
}, "Mostra o clima atual de uma cidade (ou da localizacao atual se nao informar). Use para 'como esta o tempo', 'vai chover amanha'.")
def get_weather(city=None):
    if requests is None:
        return fail("Clima indisponivel (requests ausente).")
    try:
        if city:
            g = requests.get("https://geocoding-api.open-meteo.com/v1/search",
                             params={"name": city, "count": 1, "language": "pt", "format": "json"}, timeout=10).json()
            res = (g.get("results") or [None])[0]
            if not res:
                return fail("Nao achei a cidade %s." % city)
            lat, lon, nome = res["latitude"], res["longitude"], res.get("name", city)
        else:
            geo = requests.get("https://ipapi.co/json/", timeout=10).json()
            lat, lon, nome = geo["latitude"], geo["longitude"], geo.get("city", "sua cidade")
        w = requests.get("https://api.open-meteo.com/v1/forecast",
                         params={"latitude": lat, "longitude": lon, "current": "temperature_2m,weather_code"},
                         timeout=10).json()["current"]
        cond = _WMO.get(int(w.get("weather_code", 0)), "tempo variavel")
        t = w.get("temperature_2m")
        return ok("Em %s: %s graus, %s." % (nome, round(t), cond),
                  {"city": nome, "temperature": t, "condition": cond, "source": "open-meteo.com"})
    except Exception as e:
        return fail("Nao consegui consultar o clima agora: %s" % e)
