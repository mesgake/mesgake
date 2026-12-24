# -*- coding: utf-8 -*-
"""Habilidade Steam: acha um jogo na loja e coloca para baixar/instalar no cliente Steam do PC.

Fluxo:
1. Procura o jogo na loja da Steam (API publica storesearch) e escolhe o melhor appid.
2. Se ja esta instalado ou baixando, avisa.
3. Abre `steam://install/<appid>` (o cliente Steam mostra a janela "Instalar").
4. Le a tela por OCR, clica no botao "Instalar" e confirma pelo appmanifest que o download comecou.
"""
import os
import re
import subprocess
import time
import unicodedata

from ._util import ok, fail, register

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.path.join(BASE, "tmp")
STEAM_EXE_CANDIDATES = [r"C:\Program Files (x86)\Steam\steam.exe", r"C:\Program Files\Steam\steam.exe"]
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _log(msg):
    try:
        with open(os.path.join(BASE, "logs", "steam_tool.log"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c)).strip()


def _steam_dir():
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam")
        p = str(winreg.QueryValueEx(k, "SteamPath")[0] or "").replace("/", "\\")
        if p and os.path.exists(p):
            return p
    except Exception:
        pass
    for c in STEAM_EXE_CANDIDATES:
        if os.path.exists(c):
            return os.path.dirname(c)
    return ""


def _steam_running():
    try:
        import psutil
        return any((p.info.get("name") or "").lower() == "steam.exe" for p in psutil.process_iter(["name"]))
    except Exception:
        pass
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq steam.exe"], capture_output=True,
                             creationflags=CREATE_NO_WINDOW, timeout=10).stdout or b""
        return b"steam.exe" in out.lower()
    except Exception:
        return False


def _ensure_steam():
    """Garante o cliente Steam aberto. Devolve True/False."""
    if _steam_running():
        return True
    sd = _steam_dir()
    exe = os.path.join(sd, "steam.exe") if sd else ""
    if not exe or not os.path.exists(exe):
        for c in STEAM_EXE_CANDIDATES:
            if os.path.exists(c):
                exe = c
                break
    if not exe or not os.path.exists(exe):
        return False
    try:
        subprocess.Popen([exe], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=CREATE_NO_WINDOW)
    except Exception:
        try:
            os.startfile(exe)
        except Exception:
            return False
    for _ in range(35):
        time.sleep(1.0)
        if _steam_running():
            break
    time.sleep(8.0)
    return _steam_running()


def _libraries():
    sd = _steam_dir()
    libs = [sd] if sd else []
    if not sd:
        return libs
    vdf = os.path.join(sd, "steamapps", "libraryfolders.vdf")
    try:
        txt = open(vdf, "r", encoding="utf-8", errors="replace").read()
        for m in re.finditer(r'"path"\s*"([^"]+)"', txt):
            p = m.group(1).replace("\\\\", "\\")
            if p and p not in libs and os.path.isdir(p):
                libs.append(p)
    except Exception:
        pass
    return libs


def _find_manifest(appid):
    aid = str(int(appid))
    for lib in _libraries():
        p = os.path.join(lib, "steamapps", "appmanifest_%s.acf" % aid)
        if os.path.exists(p):
            return p
    return ""


def _downloading_dir(appid):
    aid = str(int(appid))
    for lib in _libraries():
        p = os.path.join(lib, "steamapps", "downloading", aid)
        if os.path.isdir(p):
            return p
    return ""


def _acf_fields(path):
    d = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for ln in f:
                m = re.match(r'\s*"([^"]+)"\s+"([^"]*)"', ln)
                if m:
                    d[m.group(1)] = m.group(2)
    except Exception:
        pass
    return d


def _fmt_mb(n):
    try:
        n = float(n or 0)
    except Exception:
        n = 0.0
    if n >= 1024 * 1024 * 1024:
        return "%.1f GB" % (n / (1024.0 * 1024.0 * 1024.0))
    return "%.0f MB" % (n / (1024.0 * 1024.0))


def search_steam_game(game):
    """Busca jogos na loja da Steam. Devolve lista de dicts {appid, name, price}."""
    if requests is None:
        raise RuntimeError("biblioteca requests indisponivel")
    q = str(game or "").strip()
    if not q:
        return []
    r = requests.get("https://store.steampowered.com/api/storesearch/",
                     params={"term": q, "l": "portuguese", "cc": "BR"}, timeout=20,
                     headers={"User-Agent": "Mozilla/5.0 Jarvis/2.0"})
    if r.status_code != 200:
        raise RuntimeError("busca da Steam respondeu %d" % r.status_code)
    try:
        data = r.json()
    except Exception:
        data = {}
    out = []
    for it in (data.get("items") or []):
        try:
            aid = int(it.get("id"))
            nm = str(it.get("name") or "").strip()
            if not aid or not nm:
                continue
            plats = it.get("platforms") or {}
            if plats and not plats.get("windows"):
                continue
            pr = it.get("price") or {}
            price = None
            if pr.get("final") is not None:
                try:
                    price = float(pr.get("final")) / 100.0
                except Exception:
                    price = None
            out.append({"appid": aid, "name": nm, "price": price})
        except Exception:
            continue
    return out


def _best_match(game, cands):
    ng = _norm(game)
    for c in cands:
        if _norm(c["name"]) == ng:
            return c
    for c in cands:
        n = _norm(c["name"])
        if ng and (ng in n or n in ng) and len(ng) >= 3:
            return c
    toks = [t for t in re.split(r"\W+", ng) if len(t) >= 3]
    if toks:
        for c in cands:
            n = _norm(c["name"])
            if all(t in n for t in toks):
                return c
    return cands[0] if cands else None


def _ocr_items(shot):
    from screen_ocr import _get_engine
    eng = _get_engine()
    res = eng(shot)
    txts = list(getattr(res, "txts", None) or [])
    boxes = getattr(res, "boxes", None)
    if boxes is None:
        boxes = []
    items = []
    for box, t in zip(boxes, txts):
        try:
            pts = [(float(p[0]), float(p[1])) for p in box]
        except Exception:
            continue
        if not pts:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        items.append({"t": str(t), "n": _norm(t), "x": int((min(xs) + max(xs)) / 2.0),
                      "y": int((min(ys) + max(ys)) / 2.0), "y0": int(min(ys))})
    return items


def _steam_foreground():
    try:
        import pc_control as pc
        pc.focus_window("Steam")
    except Exception:
        pass


def _wait_install_dialog(timeout=18.0, shot_path=None):
    """Espera a janela 'Instalar' do Steam aparecer e devolve o item do botao Instalar (OCR)."""
    import pc_control as pc
    shot_path = shot_path or os.path.join(TMP, "steam_dialog.png")
    os.makedirs(TMP, exist_ok=True)
    deadline = time.time() + timeout
    tries = 0
    while time.time() < deadline:
        tries += 1
        _steam_foreground()
        time.sleep(0.5)
        try:
            pc.take_screenshot(shot_path)
            items = _ocr_items(shot_path)
        except Exception as e:
            _log("ocr falhou: %s" % e)
            time.sleep(1.2)
            continue
        has_dialog = False
        btn = None
        cancel = None
        for i in items:
            n = i["n"]
            if "criar atalho" in n or "instalar em" in n or "install to" in n or "create desktop" in n:
                has_dialog = True
            if n == "instalar" and i["y"] > 430:
                if btn is None or i["y"] > btn["y"]:
                    btn = i
            if n in ("cancelar", "cancel") and i["y"] > 430:
                cancel = i
        if btn is not None and (has_dialog or cancel is not None):
            return btn, items
        time.sleep(1.2)
    return None, []


def _close_steam_dialog(shot_path=None):
    """Fecha eventual dialogo aberto do Steam (tecla Esc na janela do Steam)."""
    try:
        import pc_control as pc
        _steam_foreground()
        time.sleep(0.4)
        pc.press_key("esc")
    except Exception:
        pass


@register("steam_install_game", {
    "type": "object",
    "properties": {
        "game": {"type": "string", "description": "Nome do jogo (ex.: 'Hollow Knight', 'Counter-Strike 2')."},
        "appid": {"type": "integer", "description": "Opcional: AppID da Steam, se ja souber."},
    },
    "required": ["game"],
}, "Coloca um jogo para BAIXAR/INSTALAR na Steam: procura o jogo na loja, abre a instalacao no cliente Steam, confirma e verifica que o download entrou na fila. Use para 'baixa o jogo X na Steam', 'instala X na steam', 'coloca X pra baixar na steam'.")
def steam_install_game(game="", appid=None):
    try:
        import pc_control as pc
    except Exception as e:
        return fail("Nao consegui carregar o controle do PC: %s" % e)
    if not _ensure_steam():
        return fail("A Steam nao esta aberta e eu nao consegui abrir o cliente Steam neste PC.")
    name = str(game or "").strip()
    try:
        if appid is None:
            if not name:
                return fail("Qual jogo voce quer que eu coloque pra baixar na Steam, chefe?")
            cands = search_steam_game(name)
            if not cands:
                return fail("Nao encontrei nenhum jogo chamado %r na loja da Steam." % name)
            best = _best_match(name, cands)
            appid = int(best["appid"])
            name = best["name"]
        else:
            appid = int(appid)
            if not name:
                name = "AppID %d" % appid
    except Exception as e:
        return fail("Falha ao procurar o jogo na Steam: %s" % e)

    # ja instalado / ja baixando?
    man = _find_manifest(appid)
    if man:
        f = _acf_fields(man)
        nm = f.get("name") or name
        try:
            flags = int(f.get("StateFlags") or 0)
        except Exception:
            flags = 0
        if flags == 4:
            return ok("%s ja esta instalado na Steam, chefe (%s)." % (nm, _fmt_mb(f.get("SizeOnDisk") or f.get("BytesToDownload"))),
                      {"appid": appid, "name": nm, "state": "installed", "manifest": man})
        dl = _downloading_dir(appid)
        bd, bt = f.get("BytesDownloaded"), f.get("BytesToDownload")
        if dl or flags not in (0, 4):
            extra = ""
            try:
                if bt and bd is not None:
                    extra = " (%s de %s baixados)" % (_fmt_mb(bd), _fmt_mb(bt))
            except Exception:
                extra = ""
            return ok("%s ja esta na fila de downloads da Steam, chefe%s." % (nm, extra),
                      {"appid": appid, "name": nm, "state": "downloading", "manifest": man, "flags": flags})

    # abre o dialogo de instalacao do Steam
    try:
        os.startfile("steam://install/%d" % appid)
    except Exception as e:
        return fail("Nao consegui pedir a instalacao pra Steam: %s" % e)
    btn, items = _wait_install_dialog(timeout=18.0)
    if btn is None:
        # pode ser jogo que nao esta na conta: a Steam abre a pagina da loja
        txt = " ".join(i["n"] for i in items)
        if any(k in txt for k in ("adicionar ao carrinho", "comprar", "add to cart", "buy")):
            return fail("A Steam abriu a pagina de %s, mas o jogo nao esta na sua biblioteca — parece que precisa comprar primeiro." % name,
                        {"appid": appid, "name": name, "state": "store_page"})
        _close_steam_dialog()
        return fail("A janela de instalacao de %s nao apareceu na Steam (tente de novo; pode ser que o jogo nao esteja na sua conta)." % name,
                    {"appid": appid, "name": name, "state": "no_dialog"})
    # clica em Instalar
    try:
        _log("clicando Instalar de %s (appid %d) em (%d,%d)" % (name, appid, btn["x"], btn["y"]))
        pc.mouse_click(btn["x"], btn["y"])
    except Exception as e:
        return fail("Achei o botao Instalar mas nao consegui clicar: %s" % e)

    # confirma pelo appmanifest / pasta downloading
    deadline = time.time() + 15.0
    started = False
    man2 = ""
    while time.time() < deadline:
        time.sleep(0.7)
        man2 = _find_manifest(appid)
        if man2 or _downloading_dir(appid):
            started = True
            break
    if not started:
        # dialogo pode ter sumido sem comecar (clique errado?) - se ainda houver botao, tenta mais uma vez
        btn2, _ = _wait_install_dialog(timeout=4.0)
        if btn2 is not None:
            try:
                pc.mouse_click(btn2["x"], btn2["y"])
                for _ in range(10):
                    time.sleep(0.7)
                    man2 = _find_manifest(appid)
                    if man2 or _downloading_dir(appid):
                        started = True
                        break
            except Exception:
                pass
    if not started:
        return fail("Cliquei em Instalar para %s, mas nao confirmei o inicio do download (a Steam pode ter pedido algo ou nao estar logada)." % name,
                    {"appid": appid, "name": name, "state": "not_started"})
    f = _acf_fields(man2) if man2 else {}
    nm = f.get("name") or name
    try:
        flags = int(f.get("StateFlags") or 0)
    except Exception:
        flags = 0
    total = f.get("BytesToDownload") or f.get("SizeOnDisk")
    if flags == 4:
        return ok("%s baixou e instalou pela Steam, chefe (%s)." % (nm, _fmt_mb(f.get("SizeOnDisk") or total)),
                  {"appid": appid, "name": nm, "state": "installed", "manifest": man2})
    msg = "Pronto, chefe: %s (%s) entrou na fila de downloads da Steam." % (nm, _fmt_mb(total))
    return ok(msg, {"appid": appid, "name": nm, "state": "downloading", "manifest": man2, "bytes": total})
