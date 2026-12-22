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
    },
    "additionalProperties": False,
}, "Ajusta o volume do sistema: aumenta, diminui ou muda o mudo. Use para 'aumenta o volume', 'abaixa o volume', 'muta o som'.")
def set_volume(level=None, delta=None, mute=None):
    try:
        p = _pc()
        if mute is not None:
            p.mute_toggle()
            return ok("Mudo alternado.", {"mute": bool(mute)})
        if delta is not None:
            if delta == 0:
                return ok("Nada a mudar no volume.", {"delta": 0})
            steps = max(1, min(50, int(round(abs(delta) / 10.0))))
            if delta > 0:
                p.volume_up(steps)
                return ok("Volume aumentado.", {"steps": steps})
            p.volume_down(steps)
            return ok("Volume reduzido.", {"steps": steps})
        if level is not None:
            return fail("Volume absoluto ainda nao implementado; use 'aumenta' ou 'diminui'.")
        return fail("Informe level, delta ou mute.")
    except Exception as e:
        return fail("Nao consegui ajustar o volume: %s" % e)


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
