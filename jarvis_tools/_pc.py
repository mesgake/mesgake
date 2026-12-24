# -*- coding: utf-8 -*-
"""Ferramentas de PC deterministicas (midia, volume, apps, status do sistema)."""
import os

from ._util import ok, fail, register

try:
    import pc_control as pc
except Exception:  # pragma: no cover
    pc = None


def _pc():
    if pc is None:
        raise RuntimeError("pc_control indisponivel")
    return pc


@register("media_control", {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["play", "pause", "toggle", "next", "previous", "now_playing"]}
    },
    "required": ["action"],
}, "Controla a reproducao de musica/video: dar play, pausar, proxima faixa, voltar, ou ver o que esta tocando. Use para 'pausa a musica', 'proxima', 'que musica e essa'.")
def media_control(action):
    try:
        p = _pc()
        if action == "play":
            p.media_play_pause()
            return ok("Play acionado.", {"key": "playpause"})
        if action == "pause":
            p.media_play_pause()
            return ok("Pausa acionada.", {"key": "playpause"})
        if action == "toggle":
            p.media_play_pause()
            return ok("Play/pausa alternado.", {"key": "playpause"})
        if action == "next":
            p.media_next()
            return ok("Proxima faixa.", {"key": "next"})
        if action == "previous":
            p.media_prev()
            return ok("Faixa anterior.", {"key": "prevtrack"})
        if action == "now_playing":
            return fail("Leitura da faixa atual ainda nao implementada (falta SMTC).")
        return fail("Acao de midia desconhecida: %s" % action)
    except Exception as e:
        return fail("Nao consegui controlar a midia: %s" % e)


@register("set_volume", {
    "type": "object",
    "properties": {
        "level": {"type": "integer", "minimum": 0, "maximum": 100},
        "delta": {"type": "integer"},
        "mute": {"type": "boolean"},
        "toggle_mute": {"type": "boolean"},
    },
    "additionalProperties": False,
}, "Ajusta o volume GERAL do Windows: level 0-100 para um valor exato ('volume em 40%'), delta em pontos percentuais ('aumenta 10', 'diminui 15'), mute=true/false ('muta o som', 'tira o mudo') ou toggle_mute=true. Para um app so (ex.: Spotify) use app_volume.")
def set_volume(level=None, delta=None, mute=None, toggle_mute=False):
    try:
        p = _pc()
        info = p.system_volume_set(level=level, delta=delta, mute=mute, toggle_mute=bool(toggle_mute))
        if not info:
            return fail("Nao consegui acessar o volume geral do Windows.")
        _ov_notify({"t": "vol", "app": "Windows", "level": float(info.get("volume", 0.0)),
                    "muted": bool(info.get("mute"))})
        if info.get("mute"):
            return ok("Som do Windows no mudo (volume em %d%%)." % info.get("level", 0), info)
        if mute is False:
            return ok("Som do Windows de volta, em %d%%." % info.get("level", 0), info)
        if delta is not None and int(delta) == 0 and level is None:
            return ok("Nada a mudar no volume.", {"delta": 0})
        return ok("Volume do Windows em %d%%." % info.get("level", 0), info)
    except Exception as e:
        return fail("Nao consegui ajustar o volume: %s" % e)


def _ov_notify(obj):
    """Avisa o overlay (UDP local) para mostrar uma animacao; nunca falha a ferramenta por isso."""
    try:
        import json
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.sendto(json.dumps(obj, ensure_ascii=False).encode("utf-8"), ("127.0.0.1", 50505))
        finally:
            s.close()
    except Exception:
        pass


def _volume_detail(info, delta=None):
    label = info.get("label") or "App"
    if info.get("mute"):
        return "%s no mudo (volume em %d%%)." % (label, info.get("level", 0))
    if delta is not None and delta < 0:
        return "%s em %d%%." % (label, info.get("level", 0))
    if delta is not None and delta > 0:
        return "%s em %d%%." % (label, info.get("level", 0))
    return "%s com volume em %d%%." % (label, info.get("level", 0))


@register("app_volume", {
    "type": "object",
    "properties": {
        "app": {"type": "string"},
        "level": {"type": "integer", "minimum": 0, "maximum": 100},
        "delta": {"type": "integer"},
        "mute": {"type": "boolean"},
        "toggle_mute": {"type": "boolean"},
    },
    "required": ["app"],
}, "Ajusta o volume SO de um aplicativo, sem mudar o volume geral do PC. Ex.: 'abaixa o Spotify' (app='spotify', delta=-10), 'deixa o Spotify em 30%' (level=30), 'muta o Spotify' (mute=true), 'desmuta o Spotify' (mute=false). Apps: spotify, discord, whatsapp, navegador.")
def app_volume(app="spotify", level=None, delta=None, mute=None, toggle_mute=False):
    try:
        p = _pc()
        name = str(app or "spotify")
        if delta is not None and level is None and mute is None and not toggle_mute and int(delta) == 0:
            return ok("Nada a mudar no volume do app.", {"delta": 0})
        info = p.app_volume_set(name, level=level, delta=delta, mute=mute, toggle_mute=bool(toggle_mute))
        if not info:
            return fail("Nao achei %s aberto ou tocando agora; o volume por app precisa de uma sessao de audio ativa." % name.title())
        _ov_notify({"t": "vol", "app": info.get("label") or name.title(),
                    "level": float(info.get("volume", 0.0)), "muted": bool(info.get("mute"))})
        return ok(_volume_detail(info, delta), info)
    except Exception as e:
        return fail("Nao consegui ajustar o volume so do app: %s" % e)


@register("open_app", {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
}, "Abre um programa instalado ou site conhecido pelo nome. Use para 'abre o Chrome', 'abre o bloco de notas', 'abre o Discord'.")
def open_app(name):
    try:
        p = _pc()
        if p.launch_app(str(name)):
            return ok("Abri %s." % name, {"app": name, "launched": True})
        return fail("Nao encontrei %s para abrir." % name, {"app": name, "launched": False})
    except Exception as e:
        return fail("Nao consegui abrir %s: %s" % (name, e))


@register("close_app", {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
}, "Fecha um programa que esta aberto, pelo nome. Use para 'fecha o Spotify', 'fecha o Discord'.")
def close_app(name):
    try:
        p = _pc()
        if p.close_app(str(name)):
            return ok("Fechei %s." % name, {"app": name, "closed": True})
        return fail("Nao achei %s aberto." % name, {"app": name, "closed": False})
    except Exception as e:
        return fail("Nao consegui fechar %s: %s" % (name, e))


def _gpu_nvidia():
    try:
        import subprocess
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5).stdout.strip()
        if not out:
            return None
        parts = [x.strip() for x in out.split(",")]
        return {
            "name": parts[0],
            "temperature": parts[1],
            "utilization": parts[2],
            "memory_used": parts[3],
            "memory_total": parts[4],
        }
    except Exception:
        return None


@register("system_status", {
    "type": "object",
    "properties": {"what": {"type": "string", "enum": ["cpu", "ram", "gpu", "disk", "battery"]}},
    "required": ["what"],
}, "Le o estado do PC: uso de CPU, memoria, GPU, espaco em disco ou bateria. Use para 'quanta memoria em uso', 'como esta a temperatura da placa de video'.")
def system_status(what):
    try:
        import psutil
        if what == "cpu":
            v = psutil.cpu_percent(interval=0.1)
            return ok("CPU em uso: %d%%." % int(v), {"cpu_percent": v})
        if what == "ram":
            m = psutil.virtual_memory()
            return ok("Memoria: %d%% em uso (%d de %d GB)." % (m.percent, m.used // 2**30, m.total // 2**30),
                      {"percent": m.percent, "used": m.used, "total": m.total})
        if what == "gpu":
            g = _gpu_nvidia()
            if g:
                return ok("GPU: %s, %s%% em uso, %sC." % (g["name"], g["utilization"], g["temperature"]), g)
            return fail("Nao consegui ler a GPU (nvidia-smi indisponivel).")
        if what == "disk":
            d = psutil.disk_usage("C:\\")
            return ok("Disco C: %d%% cheio (%d GB livres de %d GB)." % (d.percent, d.free // 2**30, d.total // 2**30),
                      {"percent": d.percent, "free": d.free, "total": d.total})
        if what == "battery":
            b = psutil.sensors_battery()
            if b is None:
                return fail("Sem bateria (desktop ou sensor indisponivel).")
            return ok("Bateria em %d%%%s." % (b.percent, " (carregando)" if b.power_plugged else ""),
                      {"percent": b.percent, "plugged": b.power_plugged})
        return fail("Status desconhecido: %s" % what)
    except Exception as e:
        return fail("Nao consegui ler o status: %s" % e)
