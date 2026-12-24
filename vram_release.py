# -*- coding: utf-8 -*-
"""Libera a VRAM que o Jarvis usa e CONFERE no log quanto sobrou.

Por que existe: o modo gamer encerra o Jarvis e os filhos dele, mas o modelo local (Ollama, qwen2.5:7b)
roda em outro processo e fica na GPU por mais 30 min (keep_alive). Este modulo:
  1. mata processos orfaos do Jarvis (xtts_worker, vision_worker, overlay...);
  2. descarrega TODOS os modelos do Ollama (keep_alive=0) e, se o runner continuar vivo, encerra o runner;
  3. mede a VRAM antes/depois com nvidia-smi e escreve o resultado no log.
Nao depende do resto do Jarvis (so biblioteca padrao; psutil e opcional)."""
import json
import os
import subprocess
import time
import urllib.request

OLLAMA = "http://127.0.0.1:11434"
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_JARVIS_SCRIPTS = ("jarvis.py", "xtts_worker.py", "vision_worker.py", "overlay.py", "pointer_overlay.py", "voz_voicestudio")


def _smi(args):
    try:
        r = subprocess.run(["nvidia-smi"] + args, capture_output=True, text=True, timeout=8,
                           stdin=subprocess.DEVNULL, creationflags=_NOWIN)
        return r.stdout if r.returncode == 0 else None
    except Exception:
        return None


def vram_used_mb():
    """(usada, total) em MB da GPU 0, ou None se nao houver nvidia-smi."""
    out = _smi(["--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"])
    if not out:
        return None
    try:
        a, b = out.strip().splitlines()[0].split(",")
        return int(a.strip()), int(b.strip())
    except Exception:
        return None


def vram_apps():
    """[(pid, nome, MB)] dos processos que usam a GPU (no Windows o MB pode vir 'N/A' -> 0)."""
    out = _smi(["--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"])
    res = []
    for ln in (out or "").splitlines():
        p = [x.strip() for x in ln.split(",")]
        if len(p) >= 3:
            try:
                mb = int(p[2])
            except Exception:
                mb = 0
            try:
                res.append((int(p[0]), os.path.basename(p[1]), mb))
            except Exception:
                pass
    return res


def _http(path, payload=None, timeout=4):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(OLLAMA + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace") or "{}")


def ollama_unload(log=print):
    """Descarrega todos os modelos carregados no Ollama. Retorna a lista de nomes descarregados."""
    done = []
    try:
        models = _http("/api/ps").get("models") or []
    except Exception:
        return done  # Ollama desligado: nada a liberar
    for m in models:
        name = m.get("name") or m.get("model")
        if not name:
            continue
        try:
            _http("/api/generate", {"model": name, "keep_alive": 0, "prompt": "", "stream": False})
            done.append(name)
        except Exception as e:
            log("modo gamer: nao consegui descarregar %s do Ollama: %s" % (name, e))
    return done


def _ollama_loaded():
    try:
        return bool(_http("/api/ps", timeout=2).get("models"))
    except Exception:
        return False


def _procs():
    try:
        import psutil
        return psutil
    except Exception:
        return None


def kill_orphans(base, log=print):
    """Encerra processos do Jarvis que sobraram (filhos que nao morreram com o taskkill /T)."""
    ps = _procs()
    if ps is None:
        return 0
    n = 0
    me = os.getpid()
    base_l = os.path.normcase(os.path.abspath(base))
    for p in ps.process_iter(["pid", "name", "cmdline"]):
        try:
            if p.info["pid"] == me:
                continue
            cmd = " ".join(p.info.get("cmdline") or []).lower()
            if base_l.lower() in cmd and any(s in cmd for s in _JARVIS_SCRIPTS) and "jarvis_supervisor" not in cmd:
                log("modo gamer: encerrando processo orfao do Jarvis pid=%d (%s)" % (p.info["pid"], (p.info.get("name") or "")))
                p.kill()
                n += 1
        except Exception:
            pass
    return n


def kill_ollama_runner(log=print):
    """Se o modelo ainda estiver carregado, encerra o 'runner' (o Ollama recria sozinho quando precisar)."""
    ps = _procs()
    if ps is None:
        return 0
    n = 0
    for p in ps.process_iter(["pid", "name", "cmdline"]):
        try:
            nm = (p.info.get("name") or "").lower()
            cmd = " ".join(p.info.get("cmdline") or []).lower()
            # o Ollama moderno usa 'llama-server.exe' (dentro da pasta Ollama) e nao 'ollama runner'
            is_ollama_runner = (
                "ollama_llama_server" in nm or nm == "ollama runner" or "ollama-runner" in nm
                or (("llama-server" in nm or "llama_server" in nm or "llama-server.exe" in cmd)
                    and ("ollama" in cmd or "\\ollama\\" in cmd or "/ollama/" in cmd))
            )
            if is_ollama_runner:
                log("modo gamer: encerrando runner do Ollama pid=%d (%s)" % (p.info["pid"], nm))
                p.kill()
                n += 1
        except Exception:
            pass
    return n


def liberar(log=print, base=None, wait=8.0):
    """Libera a VRAM do Jarvis e confere. Retorna MB liberados (ou None se nao deu para medir)."""
    before = vram_used_mb()
    if base:
        kill_orphans(base, log)
    unloaded = ollama_unload(log)
    if unloaded:
        log("modo gamer: Ollama descarregado (%s)" % ", ".join(unloaded))
    # espera o Ollama soltar o modelo; se continuar carregado, derruba o runner
    t0 = time.time()
    killed_runner = False
    while time.time() - t0 < wait:
        time.sleep(0.7)
        if not _ollama_loaded():
            break
        if not killed_runner and time.time() - t0 > 3.0:
            kill_ollama_runner(log)
            killed_runner = True
    time.sleep(1.0)
    after = vram_used_mb()
    if not before or not after:
        log("modo gamer: nvidia-smi indisponivel; nao consegui medir a VRAM")
        return None
    freed = before[0] - after[0]
    log("modo gamer: VRAM antes=%d MB, depois=%d MB de %d MB (liberou %d MB)" % (before[0], after[0], after[1], freed))
    rest = [a for a in vram_apps() if a[2] > 100 or a[2] == 0]
    mine = [a for a in rest if any(k in a[1].lower() for k in ("python", "ollama", "ctranslate"))]
    if mine:
        log("modo gamer: ainda usando a GPU: " + ", ".join("%s(pid %d%s)" % (a[1], a[0], ", %d MB" % a[2] if a[2] else "") for a in mine[:6]))
    return freed
