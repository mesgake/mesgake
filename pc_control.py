# -*- coding: utf-8 -*-
"""Controle local do PC para o Jarvis (sem tokens, sem API): mouse suave, teclado, janelas, volume, tela e UIA."""
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import unicodedata

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

PTR_PORT = 50506
_ptr_sock = None
BASE = os.path.dirname(os.path.abspath(__file__))
TMP = os.path.join(BASE, "tmp")

# ----------------------------------------------------------------------------
# Trava de acoes repetidas (entre threads e entre processos: Jarvis + MCP)
# ----------------------------------------------------------------------------
_ACTION_LOCK = threading.Lock()
_ACTION_LAST = {}
_ACTION_FILE = os.path.join(TMP, "action_debounce.json")


def _debounce_read():
    try:
        with open(_ACTION_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def debounce_action(key, window=1.0):
    """True se a acao pode rodar; False se a mesma acao rodou ha menos de `window` segundos.

    Olha o historico deste processo e o arquivo em tmp/ (compartilhado com o servidor MCP).
    """
    if window <= 0:
        return True
    key = str(key)
    with _ACTION_LOCK:
        now = time.time()
        prev = float(_ACTION_LAST.get(key, 0.0) or 0.0)
        if now - prev < window:
            return False
        data = _debounce_read()
        prev = float(data.get(key, 0.0) or 0.0)
        if now - prev < window:
            return False
        _ACTION_LAST[key] = now
        try:
            os.makedirs(TMP, exist_ok=True)
            data = {k: v for k, v in data.items() if now - float(v or 0.0) < 3600.0}
            data[key] = now
            tmp = _ACTION_FILE + ".%d.tmp" % os.getpid()
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, _ACTION_FILE)
        except Exception:
            pass
        return True


def debounce_forget(key):
    """Desfaz a marca de debounce (usado quando a acao falhou e pode ser tentada de novo)."""
    key = str(key)
    with _ACTION_LOCK:
        _ACTION_LAST.pop(key, None)
        try:
            data = _debounce_read()
            if key in data:
                data.pop(key, None)
                os.makedirs(TMP, exist_ok=True)
                tmp = _ACTION_FILE + ".%d.tmp" % os.getpid()
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                os.replace(tmp, _ACTION_FILE)
        except Exception:
            pass


# ----------------------------------------------------------------------------
# Ponteiro "bonito" (overlay de halo/ripple via UDP)
# ----------------------------------------------------------------------------
def ptr_send(obj):
    global _ptr_sock
    try:
        if _ptr_sock is None:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setblocking(False)
            _ptr_sock = s
        _ptr_sock.sendto(json.dumps(obj).encode("utf-8"), ("127.0.0.1", PTR_PORT))
    except Exception:
        pass


def screen_size():
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def cursor_pos():
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def move_mouse(x, y, duration=0.26):
    w, h = screen_size()
    x = max(0, min(w - 1, int(x)))
    y = max(0, min(h - 1, int(y)))
    sx, sy = cursor_pos()
    if abs(x - sx) + abs(y - sy) < 2:
        user32.SetCursorPos(x, y)
        ptr_send({"t": "move", "x": x, "y": y})
        return x, y
    steps = max(8, int(duration * 60))
    for i in range(1, steps + 1):
        t = i / float(steps)
        e = t * t * (3.0 - 2.0 * t)
        cx = int(round(sx + (x - sx) * e))
        cy = int(round(sy + (y - sy) * e))
        user32.SetCursorPos(cx, cy)
        if i % 2 == 0 or i == steps:
            ptr_send({"t": "move", "x": cx, "y": cy})
        time.sleep(duration / steps)
    ptr_send({"t": "move", "x": x, "y": y})
    return x, y


MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800


def mouse_click(x=None, y=None, button="left", clicks=1, smooth=True):
    if x is not None and y is not None:
        if smooth:
            move_mouse(x, y)
        else:
            user32.SetCursorPos(int(x), int(y))
        ptr_send({"t": "move", "x": int(x), "y": int(y)})
    cx, cy = cursor_pos()
    down, up = (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) if button == "right" else (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)
    for i in range(max(1, int(clicks))):
        ptr_send({"t": "click", "x": cx, "y": cy, "button": button})
        user32.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.03)
        user32.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.08)
    return cx, cy


def scroll(notches):
    user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, int(notches * 120), 0)


# ----------------------------------------------------------------------------
# Teclado
# ----------------------------------------------------------------------------
KEYEVENTF_KEYUP = 0x0002
VK = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "windows": 0x5B,
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "printscreen": 0x2C, "capslock": 0x14,
    "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD,
    "next": 0xB0, "prevtrack": 0xB1, "playpause": 0xB3,
}
for _i in range(1, 13):
    VK["f%d" % _i] = 0x6F + _i

_KEY_ALIASES = {
    "voltar": "left", "direita": "right", "esquerda": "left", "cima": "up", "baixo": "down",
    "entrar": "enter", "enter": "enter", "escapar": "esc", "sair": "esc", "del": "delete",
    "apagar": "backspace", "espaco": "space", "espaço": "space", "tab": "tab",
}


def _vk(name):
    n = unicodedata.normalize("NFKD", str(name).strip().lower())
    n = "".join(c for c in n if not unicodedata.combining(c))
    n = _KEY_ALIASES.get(n, n)
    if n in VK:
        return VK[n]
    if len(n) == 1:
        return ord(n.upper())
    return None


def key_down(vk):
    user32.keybd_event(int(vk), 0, 0, 0)


def key_up(vk):
    user32.keybd_event(int(vk), 0, KEYEVENTF_KEYUP, 0)


def press_key(name, times=1):
    vk = _vk(name)
    if vk is None:
        return False
    for _ in range(max(1, int(times))):
        key_down(vk)
        time.sleep(0.03)
        key_up(vk)
        time.sleep(0.04)
    return True


def hotkey(combo):
    if isinstance(combo, str):
        parts = [p.strip() for p in combo.split("+") if p.strip()]
    else:
        parts = list(combo)
    vks = []
    for p in parts:
        if isinstance(p, int):
            vks.append(p)
        else:
            v = _vk(p)
            if v is not None:
                vks.append(v)
    if not vks:
        return False
    for v in vks:
        key_down(v)
        time.sleep(0.02)
    for v in reversed(vks):
        key_up(v)
        time.sleep(0.02)
    return True


def volume_up(steps=6):
    press_key("volumeup", steps)


def volume_down(steps=6):
    press_key("volumedown", steps)


def mute_toggle():
    press_key("volumemute")


# ----------------------------------------------------------------------------
# Volume GERAL do Windows em porcentagem (Core Audio / pycaw)
# ----------------------------------------------------------------------------
def _system_endpoint():
    from pycaw.pycaw import AudioUtilities
    return AudioUtilities.GetSpeakers().EndpointVolume


def system_volume_get():
    """Estado atual do volume geral: {label, level (0-100), volume (0..1), mute}."""
    try:
        ev = _system_endpoint()
        vol = max(0.0, min(1.0, float(ev.GetMasterVolumeLevelScalar())))
        return {"label": "Windows", "level": int(round(vol * 100)), "volume": vol, "mute": bool(ev.GetMute())}
    except Exception as e:
        debug_volume_error(e)
        return None


def debug_volume_error(e):
    try:
        with open(os.path.join(TMP, "volume_erro.log"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), e))
    except Exception:
        pass


def system_volume_set(level=None, delta=None, mute=None, toggle_mute=False):
    """Ajusta o volume geral do Windows. level 0-100 (absoluto), delta em pontos percentuais, mute/toggle."""
    try:
        ev = _system_endpoint()
    except Exception as e:
        debug_volume_error(e)
        return None
    cur = max(0.0, min(1.0, float(ev.GetMasterVolumeLevelScalar())))
    want_vol = (level is not None) or (delta is not None)
    want_mute = (mute is not None) or bool(toggle_mute)
    if not want_vol and not want_mute:
        return system_volume_get()
    if want_vol:
        if level is not None:
            new_vol = max(0.0, min(1.0, float(level) / 100.0))
        else:
            new_vol = max(0.0, min(1.0, cur + float(delta) / 100.0))
        ev.SetMasterVolumeLevelScalar(float(new_vol), None)
        if new_vol > 0.0:
            ev.SetMute(0, None)
    if want_mute:
        cur_mute = False if (want_vol and level is not None and float(level) > 0) else bool(ev.GetMute())
        if want_vol and delta is not None and level is None:
            cur_mute = bool(ev.GetMute())
        new_mute = (not cur_mute) if toggle_mute else bool(mute)
        ev.SetMute(1 if new_mute else 0, None)
    return system_volume_get()


# ----------------------------------------------------------------------------
# Volume POR APLICATIVO (Windows Core Audio / pycaw): mexe so na sessao do app
# ----------------------------------------------------------------------------
_APP_AUDIO_LABELS = {
    "spotify": ("Spotify", ("spotify.exe",)),
    "discord": ("Discord", ("discord.exe",)),
    "whatsapp": ("WhatsApp", ("whatsapp.exe",)),
    "opera": ("Opera GX", ("opera.exe",)),
    "opera gx": ("Opera GX", ("opera.exe",)),
    "chrome": ("Chrome", ("chrome.exe",)),
    "navegador": ("Navegador", ("opera.exe", "chrome.exe", "msedge.exe", "brave.exe", "firefox.exe")),
    "navegador web": ("Navegador", ("opera.exe", "chrome.exe", "msedge.exe", "brave.exe", "firefox.exe")),
    "edge": ("Edge", ("msedge.exe",)),
}


def _app_audio_key(name):
    q = (name or "spotify").strip().lower()
    for k in sorted(_APP_AUDIO_LABELS.keys(), key=len, reverse=True):
        if k in q:
            return k
    return q


def _all_app_audio_entries():
    """Sessoes de audio de TODOS os dispositivos de saida ativos (o Spotify pode estar em um que nao e o padrao)."""
    from pycaw.pycaw import AudioUtilities, IAudioSessionControl2, AudioSession, AudioDeviceState
    entries = []
    default_id = ""
    try:
        spk = AudioUtilities.GetSpeakers()
        default_id = str(getattr(spk, "id", "") or "")
    except Exception:
        pass
    try:
        devs = AudioUtilities.GetAllDevices()
    except Exception:
        devs = []
    for dev in devs:
        try:
            did = str(getattr(dev, "id", "") or "")
            if not did.lower().startswith("{0.0.0."):
                continue  # so render (saida)
            if getattr(dev, "state", None) != AudioDeviceState.Active:
                continue
            mgr = dev.AudioSessionManager
            enum = mgr.GetSessionEnumerator()
            count = int(enum.GetCount())
            for i in range(count):
                ctl = enum.GetSession(i)
                if ctl is None:
                    continue
                ctl2 = ctl.QueryInterface(IAudioSessionControl2)
                if ctl2 is None:
                    continue
                sess = AudioSession(ctl2)
                entries.append({"sess": sess, "device": str(getattr(dev, "FriendlyName", "") or ""),
                                "device_id": did, "is_default": did == default_id})
        except Exception:
            continue
    return entries


def _app_audio_sessions(name):
    """Lista as sessoes de audio do app (ex.: Spotify.exe) em todos os dispositivos de saida ativos."""
    label, exes = _APP_AUDIO_LABELS.get(_app_audio_key(name), ((name or "").strip().title() or "App", ("%s.exe" % _app_audio_key(name),)))
    try:
        entries = _all_app_audio_entries()
    except Exception as e:
        entries = []
        try:
            from pycaw.pycaw import AudioUtilities
            for sess in AudioUtilities.GetAllSessions():
                entries.append({"sess": sess, "device": "", "device_id": "", "is_default": True})
        except Exception:
            raise RuntimeError("pycaw indisponivel: %s" % e)
    out = []
    for ent in entries:
        try:
            proc = ent["sess"].Process
            if proc is None:
                continue
            nm = (proc.name() or "").lower()
            if any(ex == nm or ex in nm for ex in exes):
                out.append(ent)
        except Exception:
            continue
    return label, out


def _pick_audio_session(entries):
    """Prefere a sessao ativa (tocando); no empate, a do dispositivo padrao."""
    if not entries:
        return None

    def _rank(ent):
        try:
            state = int(getattr(ent["sess"], "State", 0) or 0)
        except Exception:
            state = 0
        return (1 if state == 1 else 0, 1 if ent.get("is_default") else 0)

    return max(entries, key=_rank)


def app_volume_get(name="spotify"):
    """Devolve {label, level (0-100), volume (0..1), mute, process, device} ou None se o app nao tem sessao."""
    label, entries = _app_audio_sessions(name)
    for _ in range(3):
        if entries:
            break
        time.sleep(0.3)
        label, entries = _app_audio_sessions(name)
    ent = _pick_audio_session(entries)
    if ent is None:
        return None
    sess = ent["sess"]
    sv = sess.SimpleAudioVolume
    vol = max(0.0, min(1.0, float(sv.GetMasterVolume())))
    try:
        proc_name = sess.Process.name() if sess.Process else ""
    except Exception:
        proc_name = ""
    return {"app": name, "label": label, "level": int(round(vol * 100)), "volume": vol,
            "mute": bool(sv.GetMute()), "process": proc_name, "sessions": len(entries),
            "device": ent.get("device", "")}


def app_volume_set(name="spotify", level=None, delta=None, mute=None, toggle_mute=False):
    """Ajusta SO o volume do app, em qualquer dispositivo de saida em que ele esteja tocando.

    level 0-100, delta em pontos percentuais, mute bool ou toggle_mute. Devolve o estado novo ou None."""
    label, entries = _app_audio_sessions(name)
    for _ in range(3):
        if entries:
            break
        time.sleep(0.3)
        label, entries = _app_audio_sessions(name)
    if not entries:
        return None
    active_ent = _pick_audio_session(entries)
    sv_active = active_ent["sess"].SimpleAudioVolume
    cur = max(0.0, min(1.0, float(sv_active.GetMasterVolume())))
    want_vol = (level is not None) or (delta is not None)
    want_mute = (mute is not None) or bool(toggle_mute)
    if not want_vol and not want_mute:
        return app_volume_get(name)
    if want_vol:
        if level is not None:
            new_vol = max(0.0, min(1.0, float(level) / 100.0))
        else:
            new_vol = max(0.0, min(1.0, cur + float(delta) / 100.0))
        for ent in entries:
            try:
                sv = ent["sess"].SimpleAudioVolume
                sv.SetMasterVolume(float(new_vol), None)
                if new_vol > 0.0:
                    sv.SetMute(0, None)
            except Exception:
                pass
    if want_mute:
        # le o mute atual da sessao ativa depois de um eventual ajuste de volume acima
        try:
            cur_mute = bool(sv_active.GetMute())
        except Exception:
            cur_mute = False
        new_mute = (not cur_mute) if toggle_mute else bool(mute)
        for ent in entries:
            try:
                ent["sess"].SimpleAudioVolume.SetMute(1 if new_mute else 0, None)
            except Exception:
                pass
    return app_volume_get(name)


def app_audio_peak(name="spotify"):
    """Pico de audio (0..1) da sessao do app; 0 = app 'tocando' mas sem sinal de som de verdade."""
    try:
        from pycaw.pycaw import IAudioMeterInformation
        _, entries = _app_audio_sessions(name)
        best = 0.0
        for ent in entries:
            try:
                sess = ent["sess"]
                ctl = getattr(sess, "_ctl", None) or getattr(sess, "ctl", None)
                if ctl is None:
                    continue
                peak = float(ctl.QueryInterface(IAudioMeterInformation).GetPeakValue())
                if peak > best:
                    best = peak
            except Exception:
                continue
        return best
    except Exception:
        return 0.0


def _media_debounce():
    try:
        return max(0.2, float(os.environ.get("JARVIS_MEDIA_DEBOUNCE", "1.0")))
    except Exception:
        return 1.0


def media_play_pause():
    if not debounce_action("media:playpause", _media_debounce()):
        return False
    return press_key("playpause")


def media_next():
    if not debounce_action("media:next", _media_debounce()):
        return False
    return press_key("next")


def media_prev():
    if not debounce_action("media:prevtrack", _media_debounce()):
        return False
    return press_key("prevtrack")


def _set_clipboard_text(text):
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wt.HGLOBAL
    kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    user32.SetClipboardData.restype = wt.HANDLE
    data = (text + "\0").encode("utf-16-le")
    for _ in range(8):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h)
        user32.SetClipboardData(CF_UNICODETEXT, h)
        return True
    finally:
        user32.CloseClipboard()


def type_text(text):
    if not text:
        return False
    if _set_clipboard_text(text):
        time.sleep(0.06)
        return hotkey("ctrl+v")
    return False


# ----------------------------------------------------------------------------
# Janelas (Win32)
# ----------------------------------------------------------------------------
def _norm(s):
    s = (s or "").lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _win_text(hwnd):
    try:
        n = int(user32.GetWindowTextLengthW(hwnd))
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 2)
        user32.GetWindowTextW(hwnd, buf, n + 2)
        return buf.value.strip()
    except Exception:
        return ""


def _win_app(hwnd):
    try:
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        import psutil
        try:
            return psutil.Process(pid.value).name().replace(".exe", "")
        except Exception:
            return ""
    except Exception:
        return ""


def list_windows():
    res = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)

    def cb(hwnd, lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            title = _win_text(hwnd)
            if not title:
                return True
            try:
                ex = user32.GetWindowLongW(hwnd, -20)
                if ex & 0x00000080:  # tool window
                    return True
            except Exception:
                pass
            res.append({"hwnd": int(hwnd), "title": title, "app": _win_app(hwnd)})
        except Exception:
            pass
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return res


def active_window():
    try:
        hwnd = int(user32.GetForegroundWindow())
        if not hwnd:
            return None
        return {"hwnd": hwnd, "title": _win_text(hwnd), "app": _win_app(hwnd)}
    except Exception:
        return None


def find_window(query=None):
    if query is None:
        a = active_window()
        return a if a and a.get("title") else None
    q = _norm(query)
    if not q:
        return active_window()
    best = None
    best_score = -1
    for w in list_windows():
        t = _norm(w["title"])
        a = _norm(w["app"])
        score = -1
        if q == t or q == a:
            score = 100
        elif q in t:
            score = 80 - min(30, len(t))
        elif q in a:
            score = 60 - min(20, len(a))
        else:
            # todas as palavras do termo aparecem no titulo
            toks = [x for x in q.split() if len(x) > 2]
            if toks and all(x in t for x in toks):
                score = 50
        if score > best_score:
            best_score = score
            best = w
    return best if best_score >= 0 else None


def focus_window(query=None):
    w = find_window(query)
    if not w:
        return None
    hwnd = w["hwnd"]
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        key_down(0x12)  # Alt (ajuda o Windows a permitir trocar o foco)
        time.sleep(0.02)
        try:
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
        key_up(0x12)
        try:
            user32.SwitchToThisWindow(hwnd, True)
        except Exception:
            pass
        time.sleep(0.12)
        return w
    except Exception:
        return None


def maximize_window(query=None):
    w = focus_window(query) if query is not None else None
    hwnd = w["hwnd"] if w else int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return None
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)
        user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
        time.sleep(0.15)
        return {"hwnd": hwnd, "title": _win_text(hwnd), "app": _win_app(hwnd)}
    except Exception:
        return None


def minimize_window(query=None):
    w = focus_window(query) if query is not None else None
    hwnd = w["hwnd"] if w else int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return None
    try:
        title = _win_text(hwnd)
        user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        return {"hwnd": hwnd, "title": title, "app": _win_app(hwnd)}
    except Exception:
        return None


def close_window(query=None):
    w = focus_window(query) if query is not None else None
    hwnd = w["hwnd"] if w else int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return None
    try:
        title = _win_text(hwnd)
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return {"hwnd": hwnd, "title": title, "app": _win_app(hwnd)}
    except Exception:
        return None


def _monitores():
    """Lista de monitores conectados (ordem da esquerda para a direita) com work area e flag de principal."""
    class RECT(ctypes.Structure):
        _fields_ = [("left", wt.LONG), ("top", wt.LONG), ("right", wt.LONG), ("bottom", wt.LONG)]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", RECT), ("rcWork", RECT),
                    ("dwFlags", wt.DWORD), ("szDevice", wt.WCHAR * 32)]

    res = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HMONITOR, wt.HDC, ctypes.POINTER(RECT), wt.LPARAM)

    def cb(hmon, hdc, lprect, lparam):
        try:
            mi = MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcMonitor
                w = mi.rcWork
                res.append({
                    "hmon": int(hmon), "left": int(r.left), "top": int(r.top),
                    "right": int(r.right), "bottom": int(r.bottom),
                    "work": (int(w.left), int(w.top), int(w.right), int(w.bottom)),
                    "primary": bool(mi.dwFlags & 1),
                    "name": mi.szDevice,
                })
        except Exception:
            pass
        return True

    user32.EnumDisplayMonitors(None, None, EnumProc(cb), 0)
    res.sort(key=lambda m: (m["left"], m["top"]))
    return res


def _window_monitor_index(hwnd, mons):
    try:
        MONITOR_DEFAULTTONEAREST = 2
        hm = int(user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST))
        for i, m in enumerate(mons):
            if m["hmon"] == hm:
                return i
    except Exception:
        pass
    try:
        r = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
        for i, m in enumerate(mons):
            if m["left"] <= cx <= m["right"] and m["top"] <= cy <= m["bottom"]:
                return i
    except Exception:
        pass
    return 0


def mover_para_monitor(query=None, alvo="segundo"):
    """Move a janela de um app (ou a janela ativa) para outro monitor, localmente e sem OpenCode.

    alvo: principal/primario/1, segundo/secundario/2, terceiro/3, proximo/proxima/outro, anterior.
    Mantem maximizada se estava maximizada; se nao, mantem o tamanho (limitado ao monitor) e centraliza.
    """
    mons = _monitores()
    if len(mons) < 2:
        return "Só encontrei um monitor conectado, chefe."
    q = _norm(query or "")
    genericos = ("", "esse", "essa", "esse app", "esse aplicativo", "aplicativo", "app",
                 "janela", "essa janela", "ele", "isso", "o app", "o aplicativo")
    w = None
    if q not in genericos:
        w = find_window(query)
        if not w:
            # tenta pelos apelidos/processos conhecidos (ex.: "opera gx" -> app opera)
            terms = list(_CLOSE_ALIASES.get(q, [])) or []
            if q not in terms:
                terms.append(q)
            best = None
            for win in list_windows():
                tn = _norm(win.get("title", ""))
                an = _norm(win.get("app", ""))
                if any(t and (t in tn or t in an or (len(an) >= 4 and an in t)) for t in terms):
                    best = win
                    break
            w = best
    if q in genericos:
        w = active_window()
    if not w or not w.get("hwnd"):
        return "Não achei a janela de %s aberta, chefe." % (query or "nenhum aplicativo")
    hwnd = int(w["hwnd"])
    titulo = w.get("title") or w.get("app") or "aplicativo"
    if "jarvis" in _norm(w.get("app", "")) or "opencode" in _norm(w.get("app", "")):
        return "Não vou mover a janela do Jarvis, chefe."

    a = _norm(alvo or "segundo")
    cur = _window_monitor_index(hwnd, mons)
    if a in ("principal", "primario", "monitor principal", "1", "um", "primeiro", "primeiro monitor"):
        target = next((i for i, m in enumerate(mons) if m["primary"]), 0)
        label = "monitor principal"
    elif a in ("segundo", "segundo monitor", "secundario", "2", "dois", "monitor 2"):
        others = [i for i, m in enumerate(mons) if not m["primary"]] or list(range(len(mons)))
        if not others:
            return "Só encontrei um monitor conectado, chefe."
        target = others[0]
        label = "segundo monitor"
    elif a in ("terceiro", "terceiro monitor", "3", "tres", "monitor 3"):
        if len(mons) < 3:
            return "Só encontrei %d monitores conectados, chefe." % len(mons)
        target = 2
        label = "terceiro monitor"
    elif a in ("anterior", "monitor anterior", "voltar", "volta", "esquerda"):
        target = (cur - 1) % len(mons)
        label = "monitor anterior"
    else:
        # proximo / outro / direita / padrao
        target = (cur + 1) % len(mons)
        label = "próximo monitor"
    if target == cur and a not in ("proximo", "proxima", "outro", "direita"):
        # pediu o monitor em que ja esta: mesmo assim reposiciona/centraliza se estiver fora da area
        pass
    m = mons[target]
    wl, wt_, wr, wb = m["work"]
    ww, wh = max(200, wr - wl), max(150, wb - wt_)
    try:
        maximizada = bool(user32.IsZoomed(hwnd))
        minimizada = bool(user32.IsIconic(hwnd))
        if minimizada:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        if maximizada:
            user32.ShowWindow(hwnd, 9)  # restaura para mover de monitor
        r = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        cw, ch = max(200, int(r.right - r.left)), max(150, int(r.bottom - r.top))
        cw, ch = min(cw, ww), min(ch, wh)
        x = wl + max(0, (ww - cw) // 2)
        y = wt_ + max(0, (wh - ch) // 2)
        SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0004, 0x0010, 0x0040
        user32.SetWindowPos(hwnd, 0, int(x), int(y), int(cw), int(ch),
                            SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW)
        if maximizada:
            user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE no monitor novo
        try:
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
        if a in ("principal", "primario", "monitor principal", "1", "um", "primeiro", "primeiro monitor"):
            return "Feito, chefe. O %s está agora no monitor principal." % titulo[:40]
        if a in ("segundo", "segundo monitor", "secundario", "2", "dois", "monitor 2"):
            return "Feito, chefe. O %s está agora no segundo monitor." % titulo[:40]
        if a in ("anterior", "monitor anterior", "voltar", "volta", "esquerda"):
            return "Feito, chefe. O %s foi para o monitor anterior." % titulo[:40]
        return "Feito, chefe. O %s foi para o %s." % (titulo[:40], label)
    except Exception as e:
        return "Não consegui mover a janela, chefe (%s)." % e


def toggle_fullscreen():
    return press_key("f11")


# ----------------------------------------------------------------------------
# UI Automation: achar botão/controle pelo nome e clicar com o mouse suave
# ----------------------------------------------------------------------------
def click_element(query, window=None, max_nodes=900):
    try:
        import uiautomation as auto
    except Exception:
        return None
    q = _norm(query)
    if not q:
        return None
    w = find_window(window) if window else active_window()
    if not w or not w.get("hwnd"):
        return None
    try:
        root = auto.ControlFromHandle(w["hwnd"])
    except Exception:
        return None
    if root is None:
        return None
    cands = []
    queue = [root]
    seen = 0
    while queue and seen < max_nodes:
        c = queue.pop(0)
        seen += 1
        try:
            name = (c.Name or "").strip()
            if name:
                nn = _norm(name)
                if nn and (q == nn or q in nn):
                    try:
                        off = c.IsOffscreen
                        en = c.IsEnabled
                    except Exception:
                        off, en = True, False
                    if not off and en:
                        r = c.BoundingRectangle
                        rw = int(r.right - r.left)
                        rh = int(r.bottom - r.top)
                        if rw > 0 and rh > 0:
                            score = (0 if q == nn else 1, len(name), -(rw * rh))
                            cands.append((score, name, r))
        except Exception:
            pass
        try:
            ch = c.GetFirstChildControl()
            while ch is not None:
                queue.append(ch)
                ch = ch.GetNextSiblingControl()
        except Exception:
            pass
    if not cands:
        return None
    cands.sort(key=lambda x: x[0])
    _score, name, r = cands[0]
    cx = int((r.left + r.right) / 2)
    cy = int((r.top + r.bottom) / 2)
    mouse_click(cx, cy, "left", 1, smooth=True)
    return name


def screen_text_uia(limit=60):
    """Fallback local: coleta nomes/textos de controles da janela ativa via UI Automation."""
    try:
        import uiautomation as auto
    except Exception:
        return []
    w = active_window()
    if not w:
        return []
    try:
        root = auto.ControlFromHandle(w["hwnd"])
    except Exception:
        return []
    out = []
    queue = [root]
    seen = 0
    while queue and seen < 500 and len(out) < limit:
        c = queue.pop(0)
        seen += 1
        try:
            name = (c.Name or "").strip()
            if name and len(name) > 1:
                out.append(name)
            v = None
            try:
                if c.ControlTypeName in ("EditControl", "DocumentControl"):
                    v = c.GetValuePattern().Value
            except Exception:
                v = None
            if v and v.strip() and v.strip() not in out:
                out.append(v.strip())
        except Exception:
            pass
        try:
            ch = c.GetFirstChildControl()
            while ch is not None:
                queue.append(ch)
                ch = ch.GetNextSiblingControl()
        except Exception:
            pass
    return out


# ----------------------------------------------------------------------------
# Fechar e abrir aplicativos (local, rapido, sem OpenCode)
# ----------------------------------------------------------------------------
_PROTECTED = {
    "python", "pythonw", "explorer", "opencode", "opencode-cli", "opencode-desktop", "opencode-pty",
    "dwm", "csrss", "wininit", "winlogon", "services", "lsass", "smss", "svchost", "searchhost",
    "startmenuexperiencehost", "shellexperiencehost", "textinputhost", "applicationframehost",
    "widgets", "systemsettings", "taskhostw", "runtimebroker", "ctfmon", "audiodg", "conhost",
}
_CLOSE_STOP = {"o", "a", "os", "as", "do", "da", "de", "no", "na", "meu", "minha", "por", "favor",
               "aplicativo", "app", "programa", "janela", "processo", "agora", "ja", "porra", "ai"}
_CLOSE_ALIASES = {
    "fortnite": ["fortnite"],
    "roblox": ["roblox"],
    "epic games": ["epicgameslauncher", "epicgames"],
    "epic": ["epicgameslauncher", "epicgames"],
    "bloco de notas": ["notepad"],
    "bloco": ["notepad"],
    "notepad": ["notepad"],
    "calculadora": ["calculator", "calc"],
    "navegador": ["opera", "chrome", "msedge", "firefox"],
    "opera gx": ["opera"],
    "google chrome": ["chrome"],
    "microsoft edge": ["msedge"],
    "radmin": ["radmin"],
    "radmin vpn": ["radmin"],
    "steam": ["steam"],
    "discord": ["discord"],
    "spotify": ["spotify"],
    "league of legends": ["leagueclient", "league of legends"],
    "lol": ["leagueclient", "league of legends"],
    "valorant": ["valorant"],
    "minecraft": ["minecraft", "javaw"],
    "obs": ["obs64", "obs32"],
    "obs studio": ["obs64", "obs32"],
}


def _kill_pids(pids):
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(int(pid))],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=8)
        except Exception:
            pass


def close_app(query):
    """Fecha um app/janela pelo nome (titulo, executavel ou processo). Retorna lista do que fechou."""
    q = _norm(query)
    if not q:
        return []
    toks = [t for t in q.split() if t not in _CLOSE_STOP and len(t) >= 2]
    if q in _CLOSE_ALIASES:
        terms = list(_CLOSE_ALIASES[q])
    else:
        terms = list(toks) + ([q] if q not in toks else [])
    if not terms:
        return []
    target_pids = set()
    doc_pids = set()
    closed_labels = []
    my_pid = os.getpid()
    doc_apps = {"notepad", "word", "winword", "excel", "powerpnt", "soffice", "wps", "acrord32", "writer", "calc", "wordpad"}
    # 1) janelas cujo titulo/app casa
    for w in list_windows():
        title_n = _norm(w.get("title", ""))
        app_n = _norm(w.get("app", ""))
        if any(t in title_n or t in app_n for t in terms):
            hwnd = w.get("hwnd")
            if not hwnd:
                continue
            try:
                pid = wt.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                pname = _norm(_win_app(hwnd))
                if pname in _PROTECTED or "opencode" in pname or "jarvis" in pname:
                    continue
                target_pids.add(int(pid.value))
                if pname in doc_apps:
                    doc_pids.add(int(pid.value))
                try:
                    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE suave
                except Exception:
                    pass
                closed_labels.append(w.get("title", "")[:40])
            except Exception:
                pass
    # 2) processos cujo nome casa (apps sem janela visivel tambem)
    try:
        import psutil
        for p in psutil.process_iter(["pid", "name"]):
            try:
                pid = int(p.info.get("pid") or 0)
                if pid <= 4 or pid == my_pid:
                    continue
                nm = (p.info.get("name") or "").lower()
                if nm.endswith(".exe"):
                    nm = nm[:-4]
                nn = _norm(nm)
                if not nn or nn in _PROTECTED or "jarvis" in nn or "opencode" in nn or "xtts" in nn or "vision" in nn:
                    continue
                if nn in ("python", "pythonw", "cmd", "powershell", "pwsh", "node", "conhost", "svchost"):
                    continue
                hit = False
                for t in terms:
                    if len(t) < 2:
                        continue
                    if t in nn or (len(nn) >= 4 and nn in t):
                        hit = True
                        break
                if hit:
                    target_pids.add(pid)
                    if nn in doc_apps:
                        doc_pids.add(pid)
                    if nm not in closed_labels:
                        closed_labels.append(nm)
            except Exception:
                pass
    except Exception:
        pass
    if not target_pids and not closed_labels:
        return []
    # da um instante para fechar suave; jogos/apps teimosos sao encerrados a forca
    # editores de documentos (notepad/word/excel) NAO sao mortos a forca para nao perder conteudo nao salvo
    time.sleep(0.45)
    alive = set()
    try:
        import psutil
        for pid in target_pids:
            try:
                if psutil.pid_exists(pid):
                    alive.add(pid)
            except Exception:
                pass
    except Exception:
        alive = set(target_pids)
    alive = alive - doc_pids
    if alive:
        _kill_pids(alive)
    return closed_labels or ["aplicativo"]


_APP_START_CACHE = {"t": 0.0, "apps": None}
_APP_START_FILE = os.path.join(TMP, "start_apps.json")
_APP_URIS = {
    "spotify": "spotify:",
    "discord": "discord://",
    "steam": "steam://open/main",
    "telegram": "tg://",
    "whatsapp": "whatsapp://",
}
_APP_EXES = {
    "opera": "opera.exe", "opera gx": "opera.exe", "chrome": "chrome.exe", "google chrome": "chrome.exe",
    "edge": "msedge.exe", "microsoft edge": "msedge.exe", "bloco de notas": "notepad.exe",
    "notepad": "notepad.exe", "calculadora": "calc.exe", "paint": "mspaint.exe",
    "explorador de arquivos": "explorer.exe", "explorer": "explorer.exe", "cmd": "cmd.exe",
    "powershell": "powershell.exe", "code": "code.cmd", "vscode": "code.cmd",
    "epic games": "epicgameslauncher.exe", "epic": "epicgameslauncher.exe",
    "obs": "obs64.exe", "obs studio": "obs64.exe",
}
_APP_BAD_RE = re.compile(
    r"\b(toca|tocar|coloca|colocar|bota|botar|poe|por|da|dar|play|pausa|pausar|abre|abrir|"
    r"liga|ligar|inicia|iniciar|executa|executar|roda|rodar|musica|musicas|som|playlist|faixa|"
    r"video|filme|serie|episodio|aqui|mim|pra|para|coisa|algo|qualquer|isso|aquilo|ele|ela|"
    r"eles|elas|meu|minha|meus|minhas|seu|sua|teu|tua|um|uma|uns|umas|que|nao|sim|favor|"
    r"agora|depois|tambem|muito|boa|bom|pc|computador)\b", re.I)


def _valid_app_query(q):
    n = _norm(q)
    if not n or len(n) < 3 or len(n) > 40:
        return False
    if len(n.split()) > 5:
        return False
    return not bool(_APP_BAD_RE.search(n))


def _start_apps():
    """Lista de apps do Menu Iniciar (Get-StartApps), em cache por 10 min (arquivo compartilhado)."""
    now = time.time()
    if _APP_START_CACHE["apps"] is not None and now - _APP_START_CACHE["t"] < 600:
        return _APP_START_CACHE["apps"]
    try:
        with open(_APP_START_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if (isinstance(d, dict) and now - float(d.get("t", 0)) < 600
                and isinstance(d.get("apps"), list) and d.get("apps")):
            apps = [tuple(a) for a in d["apps"] if isinstance(a, (list, tuple)) and len(a) == 3]
            if apps:
                _APP_START_CACHE["t"] = float(d.get("t", now))
                _APP_START_CACHE["apps"] = apps
                return apps
    except Exception:
        pass
    apps = []
    ok = False
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                           capture_output=True, timeout=15, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        raw = (r.stdout or b"").decode("utf-8", "replace").strip() or "[]"
        data = json.loads(raw)
        if isinstance(data, dict):
            data = [data]
        apps = [(_norm(d.get("Name") or ""), d.get("Name") or "", d.get("AppID") or "")
                for d in data if isinstance(d, dict) and d.get("AppID")]
        ok = bool(apps)
    except Exception:
        apps = []
    if ok:
        _APP_START_CACHE["t"] = now
        _APP_START_CACHE["apps"] = apps
        try:
            os.makedirs(TMP, exist_ok=True)
            tmp = _APP_START_FILE + ".%d.tmp" % os.getpid()
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"t": now, "apps": apps}, f)
            os.replace(tmp, _APP_START_FILE)
        except Exception:
            pass
        return apps
    return None


def _find_start_app(name):
    apps = _start_apps()
    if not apps:
        return None
    q = _norm(name)
    if len(q) < 3:
        return None
    exact = [a for a in apps if a[0] == q]
    if exact:
        return exact[0]
    starts = [a for a in apps if a[0].startswith(q)]
    if starts:
        return sorted(starts, key=lambda a: len(a[0]))[0]
    words = [a for a in apps if re.search(r"\b" + re.escape(q) + r"\b", a[0])]
    if words:
        return sorted(words, key=lambda a: len(a[0]))[0]
    toks = [t for t in q.split() if len(t) >= 3]
    if len(toks) >= 2:
        hits = [a for a in apps if all(re.search(r"\b" + re.escape(t), a[0]) for t in toks)]
        if hits:
            return sorted(hits, key=lambda a: len(a[0]))[0]
    return None


def _find_exe(name):
    """Caminho real de um executavel conhecido (PATH ou pastas comuns), ou None."""
    n = (name or "").strip().lower()
    if not n:
        return None
    try:
        p = shutil.which(n)
        if p:
            return p
    except Exception:
        pass
    windir = os.environ.get("WINDIR", r"C:\Windows")
    win_paths = {
        "notepad.exe": os.path.join(windir, r"System32\notepad.exe"),
        "calc.exe": os.path.join(windir, r"System32\calc.exe"),
        "mspaint.exe": os.path.join(windir, r"System32\mspaint.exe"),
        "explorer.exe": os.path.join(windir, "explorer.exe"),
        "cmd.exe": os.path.join(windir, r"System32\cmd.exe"),
        "powershell.exe": os.path.join(windir, r"System32\WindowsPowerShell\v1.0\powershell.exe"),
    }
    if n in win_paths:
        return win_paths[n] if os.path.exists(win_paths[n]) else None
    local = os.environ.get("LOCALAPPDATA", "")
    pf = os.environ.get("PROGRAMFILES", "")
    pf86 = os.environ.get("PROGRAMFILES(X86)", "")
    rels = {
        "chrome.exe": [r"Google\Chrome\Application\chrome.exe"],
        "msedge.exe": [r"Microsoft\Edge\Application\msedge.exe"],
        "opera.exe": [r"Programs\Opera GX\opera.exe", r"Programs\Opera\opera.exe",
                      r"Opera GX\opera.exe", r"Opera\opera.exe"],
        "code.cmd": [r"Programs\Microsoft VS Code\bin\code.cmd"],
        "epicgameslauncher.exe": [r"Epic Games\Launcher\EpicGamesLauncher.exe"],
        "obs64.exe": [r"obs-studio\bin\64bit\obs64.exe"],
    }.get(n, [])
    bases = [os.path.join(local, "Programs") if local else "", local, pf, pf86]
    for base in bases:
        if not base:
            continue
        for rel in rels:
            cand = os.path.join(base, rel)
            if os.path.exists(cand):
                return cand
    return None


def launch_app(query, window=None):
    """Abre um aplicativo instalado uma unica vez (trava entre processos).

    1) URIs conhecidas; 2) Menu Iniciar via Get-StartApps (sem teclado);
    3) executaveis conhecidos (so se existirem de verdade); 4) busca no Menu Iniciar
    so como ultimo recurso, quando a lista do Menu Iniciar nao pode ser lida.
    """
    if window is None:
        try:
            window = float(os.environ.get("JARVIS_LAUNCH_DEBOUNCE", "8.0"))
        except Exception:
            window = 8.0
    q = (query or "").strip()
    if not q:
        return False
    low = _norm(q)
    for pre in ("o aplicativo ", "o app ", "o programa ", "aplicativo ", "app ", "programa ", "o ", "a "):
        if low.startswith(pre):
            low = low[len(pre):].strip()
            q = re.sub(r"^(?:o\s+aplicativo|o\s+app|o\s+programa|aplicativo|app|programa|o|a)\s+",
                       "", q, count=1, flags=re.I).strip()
            break
    if not _valid_app_query(low):
        return False
    key = "launch:" + low
    if not debounce_action(key, window):
        return True
    if low in _APP_URIS:
        try:
            os.startfile(_APP_URIS[low])
            return True
        except Exception:
            pass
    apps = _start_apps()
    hit = _find_start_app(low) if apps else None
    if hit:
        try:
            appid = hit[2]
            if "://" in appid:
                os.startfile(appid)
            else:
                subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + appid],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return True
        except Exception:
            pass
    exe = _APP_EXES.get(low)
    if exe:
        exe_path = _find_exe(exe)
        if exe_path:
            try:
                if exe_path.lower().endswith((".cmd", ".bat")):
                    subprocess.Popen(["cmd", "/c", exe_path],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                else:
                    subprocess.Popen([exe_path], cwd=os.path.dirname(exe_path) or None,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                return True
            except Exception:
                pass
    # se a lista do Menu Iniciar foi lida e o app nao esta nela (ou o exe nao existe),
    # nao digita nada na barra de pesquisa
    if apps:
        debounce_forget(key)
        return False
    # fallback universal: Menu Iniciar (Win -> digita o nome -> Enter), uma unica vez
    try:
        press_key("win")
        time.sleep(0.5)
        if not type_text(q):
            press_key("esc")
            debounce_forget(key)
            return False
        time.sleep(0.9)
        press_key("enter")
        time.sleep(0.25)
        return True
    except Exception:
        debounce_forget(key)
        return False


# ----------------------------------------------------------------------------
# Captura de tela
# ----------------------------------------------------------------------------
def take_screenshot(path=None, max_width=None):
    from PIL import ImageGrab
    img = ImageGrab.grab()
    if max_width and img.width > max_width:
        img = img.resize((max_width, int(img.height * max_width / float(img.width))))
    if path is None:
        pics = os.path.join(os.path.expanduser("~"), "Pictures", "Jarvis")
        os.makedirs(pics, exist_ok=True)
        path = os.path.join(pics, "print_%s.png" % time.strftime("%Y%m%d_%H%M%S"))
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path)
    return path
