# -*- coding: utf-8 -*-
"""Supervisor do Jarvis: mantem o jarvis.py rodando, reinicia se cair e entra em MODO JOGO.

MODO JOGO (game_mode_enabled, padrao True):
- Detecta jogo em tela cheia (ou jogo conhecido com janela aberta, janela ou tela cheia).
- Enquanto ha jogo rodando, PAUSA o Jarvis: encerra o processo principal e seus workers
  (Whisper/XTTS/SmolVLM/overlay/pointer), liberando ~5 GB de VRAM e a CPU. Fica so este
  supervisor leve (~10 MB, sem GPU) checando a cada `game_mode_poll_seconds` (padrao 2,5 s).
- Quando o jogo fecha, sobe o Jarvis de novo automaticamente.

Se o jarvis.py sair normalmente (ex.: "desliga o Jarvis"), o supervisor tambem encerra.
"""
import ctypes
from ctypes import wintypes
import datetime
import json
import os
import re
import socket
import subprocess
import sys
import time

try:
    import psutil
except Exception:
    psutil = None

BASE = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(BASE, "logs")
MANUAL_FLAG = os.path.join(BASE, "tmp", "game_mode_manual.flag")
os.makedirs(LOGS, exist_ok=True)
SUP_LOG = os.path.join(LOGS, "supervisor.log")
ERR_LOG = os.path.join(LOGS, "jarvis_stderr.log")
CONFIG_FILE = os.path.join(BASE, "config.json")
PY = os.path.join(BASE, ".venv", "Scripts", "python.exe")
if not os.path.exists(PY):
    PY = sys.executable
JARVIS = os.path.join(BASE, "jarvis.py")
STANDBY_SERVER = os.path.join(BASE, "phone_standby.py")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BELOW_NORMAL_PRIORITY_CLASS = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)

# ---------------------------------------------------------------------------
# Deteccao de jogo (foreground em tela cheia + nomes conhecidos para janela)
# ---------------------------------------------------------------------------
NON_GAME_EXE = {
    "explorer.exe", "dwm.exe", "shellhost.exe", "shellexperiencehost.exe",
    "startmenuexperiencehost.exe", "searchhost.exe", "searchapp.exe",
    "textinputhost.exe", "applicationframehost.exe", "lockapp.exe", "systemsettings.exe",
    "python.exe", "pythonw.exe", "py.exe", "javaw.exe",  # jarvis/overlays/scripts (jogos em Java sao pegos em tela cheia)
    "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "vivaldi.exe", "iexplore.exe",
    "vlc.exe", "mpv.exe", "wmplayer.exe", "spotify.exe", "video.ui.exe", "music.ui.exe", "photos.exe",
    "powerpnt.exe", "winword.exe", "excel.exe", "notepad.exe", "acrord32.exe",
    "discord.exe", "telegram.exe", "whatsapp.exe", "zoom.exe", "teams.exe", "ms-teams.exe",
    "code.exe", "opencode.exe", "opencode-cli.exe", "opencode-desktop.exe",
    "windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "openconsole.exe",
    "nvidia overlay.exe", "nvidia broadcast.exe", "nvidia app.exe", "wallpaper64.exe", "wallpaper32.exe",
    "wallpaperui.exe", "wallpaper32.exe",
    "everything.exe", "taskmgr.exe", "mmc.exe", "regedit.exe",
    # launchers/handlers/estudio que NAO sao o jogo em si (ficam abertos em segundo plano depois de fechar)
    "fortnitelauncher.exe", "epicgameslauncher.exe", "epicwebhelper.exe",
    "robloxplayerlauncher.exe", "robloxcrashhandler.exe", "robloxstudiobeta.exe", "robloxstudio.exe",
    "steam.exe", "steamwebhelper.exe", "battle.net.exe", "riotclient.exe", "riotclientservices.exe",
    "ubisoftconnect.exe", "upc.exe", "eadesktop.exe", "goggalaxy.exe",
}

# Padroes (substring do nome do .exe) de jogos/emuladores conhecidos: pausa mesmo em janela
GAME_EXE_HINTS = (
    "fortnite", "roblox", "minecraft", "shipping", "funkin", "fnf", "psych engine", "psych",
    "fnaf", "five nights", "gta", "fivem", "rdr2", "cs2", "counter-strike", "valorant",
    "league of legends", "rocketleague", "r5apex", "apex", "dota2", "overwatch", "freefire",
    "genshin", "wuthering", "eldenring", "cyberpunk", "witcher", "stardew", "terraria",
    "amongus", "fallguys", "brawlhalla", "cuphead", "hollow_knight", "celeste", "hades",
    "pcsx2", "rpcs3", "cemu", "yuzu", "ryujinx", "dolphin", "ppsspp", "retroarch", "melonds",
    "citra", "xenia", "duckstation", "emulationstation",
)

_user32 = getattr(ctypes, "windll", None)
if _user32 is not None:
    _user32 = _user32.user32
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromWindow.restype = wintypes.HANDLE
    _user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def slog(msg):
    try:
        with open(SUP_LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def read_config():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return {}


def _cfg_lists(cfg):
    hints = list(GAME_EXE_HINTS)
    for x in (cfg.get("game_mode_extra_exe") or []):
        x = str(x).strip().lower()
        if x:
            hints.append(x)
    exclude = set(NON_GAME_EXE)
    for x in (cfg.get("game_mode_exclude") or []):
        x = str(x).strip().lower()
        if x:
            exclude.add(x if x.endswith(".exe") else x + ".exe")
    return tuple(hints), exclude


def _proc_name(pid):
    try:
        return psutil.Process(pid).name().lower()
    except Exception:
        return ""


def _window_title(hwnd):
    try:
        buf = ctypes.create_unicode_buffer(256)
        _user32.GetWindowTextW(hwnd, buf, 256)
        return buf.value.strip()
    except Exception:
        return ""


def _pid_alive(pid, name):
    if not pid or psutil is None:
        return False
    try:
        p = psutil.Process(pid)
        return p.is_running() and p.name().lower() == name
    except Exception:
        return False


def _fullscreen_game_window(cfg):
    """Procura qualquer janela visivel em tela cheia (primeiro plano ou nao) de um app que nao seja da lista de nao-jogos."""
    if _user32 is None or psutil is None:
        return None
    _hints, exclude = _cfg_lists(cfg)
    found = []

    def _cb(hwnd, _lparam):
        try:
            if not _user32.IsWindowVisible(hwnd) or _user32.IsIconic(hwnd):
                return True
            rect = wintypes.RECT()
            if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            if (rect.right - rect.left) < 200 or (rect.bottom - rect.top) < 150:
                return True
            hmon = _user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            if not hmon:
                return True
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            if not _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                return True
            m = mi.rcMonitor
            if not (rect.left <= m.left + 2 and rect.top <= m.top + 2
                    and rect.right >= m.right - 2 and rect.bottom >= m.bottom - 2):
                return True
            pid = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not pid.value:
                return True
            name = _proc_name(pid.value)
            if not name or name in exclude:
                return True
            found.append((pid.value, name, _window_title(hwnd)))
            return False
        except Exception:
            return True

    try:
        _user32.EnumWindows(_WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return found[0] if found else None


def _window_state(pid):
    """Janela do processo: 'visible' (aberta na tela), 'iconic' (minimizada) ou 'none' (sem janela).
    Processo que ficou vivo em segundo plano depois de fechar a janela (ex.: Roblox) da 'none'."""
    state = {"v": "none"}

    def _cb(hwnd, _lparam):
        try:
            p = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
            if p.value != pid or not _user32.IsWindowVisible(hwnd):
                return True
            r = wintypes.RECT()
            if not _user32.GetWindowRect(hwnd, ctypes.byref(r)):
                return True
            if (r.right - r.left) < 200 or (r.bottom - r.top) < 150:
                return True
            if _user32.IsIconic(hwnd):
                if state["v"] == "none":
                    state["v"] = "iconic"
                return True
            state["v"] = "visible"
            return False
        except Exception:
            return True

    try:
        _user32.EnumWindows(_WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return state["v"]


def _windowed_known_game(cfg):
    """Jogo/emulador conhecido com janela aberta (normal, tela cheia ou minimizada).
    Ignora launchers e processos que continuam vivos sem janela depois de fechar o jogo."""
    if psutil is None or _user32 is None:
        return None
    hints, exclude = _cfg_lists(cfg)
    try:
        for p in psutil.process_iter(["pid", "name"]):
            name = (p.info.get("name") or "").lower()
            if not name or name in exclude:
                continue
            if any(h in name for h in hints):
                pid = p.info["pid"]
                if _window_state(pid) != "none":
                    return (pid, name, "")
    except Exception:
        pass
    return None


_active_game = {"pid": None, "name": None}


def game_running(cfg):
    """Retorna descricao do jogo ativo (ou None). Mantem o modo jogo enquanto o processo detectado
    viver E ainda tiver janela (minimizada conta; janela fechada com processo pendurado encerra)."""
    if _active_game["pid"]:
        pid0, name0 = _active_game["pid"], _active_game["name"]
        if _pid_alive(pid0, name0) and _window_state(pid0) != "none":
            return "%s (pid %d)" % (name0, pid0)
        try:
            slog("jogo %s (pid %s) fechou a janela/encerrou; saindo do modo jogo" % (name0, pid0))
        except Exception:
            pass
        _active_game["pid"] = None
        _active_game["name"] = None
    info = _fullscreen_game_window(cfg) or _windowed_known_game(cfg)
    if info:
        pid, name, _title = info
        _active_game["pid"] = pid
        _active_game["name"] = name
        return "%s (pid %d)" % (name, pid)
    return None


def announce_game_mode(timeout=4.0):
    """Pede ao Jarvis para falar 'Modo gamer ativado, chefe.' e espera o audio terminar antes de pausar."""
    flag = os.path.join(BASE, "tmp", "game_announce.ok")
    try:
        if os.path.exists(flag):
            os.remove(flag)
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(json.dumps({"t": "game_announce"}).encode("utf-8"), ("127.0.0.1", 50508))
        s.close()
    except Exception as e:
        slog("aviso de modo gamer nao enviado: %s" % e)
        return False
    end = time.time() + timeout
    while time.time() < end:
        if os.path.exists(flag):
            time.sleep(0.12)  # deixa o ultimo trecho do audio sair
            return True
        time.sleep(0.05)
    slog("aviso de modo gamer sem confirmacao em %.1fs; pausando mesmo assim" % timeout)
    return False


def free_vram():
    """Descarrega o modelo do Ollama e libera a VRAM que o Jarvis ocupa (modo_gamer.ps1)."""
    try:
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        os.path.join(BASE, "modo_gamer.ps1")], cwd=BASE,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        slog("VRAM liberada para o jogo")
    except Exception as e:
        slog("falha ao liberar VRAM: %s" % e)


_HELPER_RE = re.compile(
    r"(?:^|[\\/\s\"'])(jarvis\.py|xtts_worker\.py|vision_worker\.py|overlay\.py|pointer_overlay\.py|voz_voicestudio\.py)(?:[\s\"']|$)",
    re.I)


def _jarvis_helper_pids(root_pid):
    """PIDs dos workers do proprio Jarvis (e do CLI do OpenCode), SEM incluir apps/jogos
    que eles tenham aberto (Spotify, jogo, navegador etc.)."""
    pids = []
    if psutil is None:
        return pids
    try:
        root = psutil.Process(root_pid)
        for ch in root.children(recursive=True):
            try:
                nm = (ch.name() or "").lower()
                cmd = " ".join(ch.cmdline() or [])
                if nm in ("python.exe", "pythonw.exe", "py.exe") and _HELPER_RE.search(cmd):
                    pids.append(ch.pid)
                elif nm.startswith("opencode-cli"):
                    # mata so o proprio processo do CLI/daemon do OpenCode; os filhos dele
                    # (o jogo/Spotify que o agente abriu) nao sao tocados
                    pids.append(ch.pid)
            except Exception:
                pass
    except Exception:
        pass
    # workers primeiro, depois o principal
    return pids


def stop_jarvis_tree(proc):
    """Encerra o Jarvis e os workers dele de forma SELETIVA.

    Antes usava `taskkill /F /T /PID jarvis`, que matava TODA a arvore de descendentes:
    se o OpenCode (ou o proprio Jarvis) tinha aberto o Spotify ou o jogo, esses apps eram
    filhos do processo e morriam junto - era por isso que o "modo gamer" fechava tudo.
    Agora so morrem: o processo principal e os workers python do Jarvis (scripts conhecidos)
    e o CLI do OpenCode; jogos, Spotify, navegadores ou qualquer outro app aberto ficam."""
    for pid in _jarvis_helper_pids(proc.pid):
        try:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=CREATE_NO_WINDOW, timeout=6)
        except Exception:
            pass
    try:
        subprocess.run(["taskkill", "/F", "/PID", str(proc.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=CREATE_NO_WINDOW, timeout=8)
    except Exception:
        pass
    try:
        proc.wait(timeout=4)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


_standby_proc = {"proc": None}


def start_standby_server():
    """Sobe a pagina de espera (modo gamer) na porta do celular para o link fixo nao dar tela branca / 502."""
    cfg = read_config()
    if not cfg.get("phone_enabled", True):
        return
    p = _standby_proc.get("proc")
    if p is not None and p.poll() is None:
        return
    if not os.path.exists(STANDBY_SERVER):
        return
    try:
        p = subprocess.Popen([PY, STANDBY_SERVER], cwd=BASE, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=CREATE_NO_WINDOW)
        _standby_proc["proc"] = p
        slog("pagina de espera do celular ativa (pid=%d) durante o modo jogo" % p.pid)
    except Exception as e:
        slog("falha ao subir pagina de espera do celular: %s" % e)


def stop_standby_server():
    """Encerra a pagina de espera para o Jarvis voltar a usar a porta do celular."""
    p = _standby_proc.get("proc")
    _standby_proc["proc"] = None
    if p is not None and p.poll() is None:
        try:
            p.terminate()
            p.wait(timeout=2)
        except Exception:
            try:
                subprocess.run(["taskkill", "/F", "/PID", str(p.pid)], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, timeout=6)
            except Exception:
                pass
    try:
        for q in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                nm = (q.info.get("name") or "").lower()
                cmd = " ".join(q.info.get("cmdline") or [])
                if nm in ("python.exe", "pythonw.exe") and "phone_standby.py" in cmd:
                    q.kill()
            except Exception:
                pass
    except Exception:
        pass
    time.sleep(0.35)


def main():
    starts = []
    while True:
        if os.path.exists(MANUAL_FLAG):
            slog("modo gamer manual ativo; supervisor encerrando (abra start_jarvis.bat para voltar)")
            return
        cfg = read_config()
        poll = 2.5
        try:
            poll = max(1.0, min(10.0, float(cfg.get("game_mode_poll_seconds", 2.5))))
        except Exception:
            pass
        # 1) se ha jogo rodando, nem sobe o Jarvis: espera o jogo fechar
        if cfg.get("game_mode_enabled", True):
            g = game_running(cfg)
            if g:
                slog("modo jogo ativo (%s); Jarvis pausado (0 GPU/CPU)" % g)
                start_standby_server()
                while True:
                    time.sleep(poll)
                    cfg = read_config()
                    if not cfg.get("game_mode_enabled", True):
                        slog("modo jogo desativado no config; retomando Jarvis")
                        break
                    if not game_running(cfg):
                        slog("jogo encerrado; retomando Jarvis")
                        break
                stop_standby_server()
                continue

        stop_standby_server()
        t0 = time.time()
        err = open(ERR_LOG, "a", encoding="utf-8", errors="replace")
        err.write("\n--- inicio %s ---\n" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        err.flush()
        try:
            proc = subprocess.Popen([PY, JARVIS], cwd=BASE, stdin=subprocess.DEVNULL,
                                    stdout=err, stderr=err,
                                    creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS)
        except Exception as e:
            slog("falha ao iniciar jarvis.py: %s" % e)
            err.close()
            time.sleep(5)
            continue
        slog("jarvis.py iniciado (pid=%d, prioridade abaixo do normal)" % proc.pid)

        code = None
        paused_for_game = False
        while True:
            try:
                code = proc.wait(timeout=poll)
                break
            except subprocess.TimeoutExpired:
                pass
            cfg = read_config()
            if not cfg.get("game_mode_enabled", True):
                continue
            try:
                poll = max(1.0, min(10.0, float(cfg.get("game_mode_poll_seconds", 2.5))))
            except Exception:
                poll = 2.5
            g = game_running(cfg)
            if g:
                slog("jogo detectado (%s); anunciando modo gamer e pausando Jarvis para liberar GPU/CPU" % g)
                announced = announce_game_mode()
                slog("modo gamer anunciado: %s; pausando Jarvis" % ("ok" if announced else "sem confirmacao"))
                stop_jarvis_tree(proc)
                free_vram()
                try:
                    code = proc.wait(timeout=3)
                except Exception:
                    code = proc.poll()
                paused_for_game = True
                break

        err.close()
        elapsed = time.time() - t0
        if paused_for_game:
            slog("jarvis.py pausado para jogo (codigo=%s, durou %.1fs); aguardando o jogo fechar" % (code, elapsed))
            start_standby_server()
            continue
        if os.path.exists(MANUAL_FLAG):
            slog("jarvis.py terminou (codigo=%s, durou %.1fs); modo gamer manual ativo, supervisor encerrando" % (code, elapsed))
            return
        slog("jarvis.py terminou (codigo=%s, durou %.1fs)" % (code, elapsed))
        if code == 0:
            slog("saida normal; supervisor encerrando")
            return
        # nao reinicia em loop infinito: no maximo 5 reinicios em 60s
        now = time.time()
        starts = [t for t in starts if now - t < 60]
        starts.append(now)
        if len(starts) > 5:
            slog("muitas falhas seguidas; supervisor aguardando 30s")
            time.sleep(30)
            starts = []
        else:
            time.sleep(2.5)


_stop_jarvis_tree_original = stop_jarvis_tree


def stop_jarvis_tree(proc):
    """Encerra o Jarvis e, em seguida, garante que a VRAM dele foi liberada (Ollama incluso) e registra quanto."""
    _stop_jarvis_tree_original(proc)
    try:
        import vram_release
        vram_release.liberar(slog, BASE)
    except Exception as e:
        slog("liberacao de VRAM falhou: %s" % e)


if __name__ == "__main__":
    main()
