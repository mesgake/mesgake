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

    # confirma pelo appmanifest da PROPRIA appid (espera aparecer e se manter)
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
    if started:
        # a Steam as vezes cria o manifest e desfaz em seguida (jogo nao liberado/nao comprado): confere de novo
        time.sleep(2.2)
        man2 = _find_manifest(appid)
        dl2 = _downloading_dir(appid)
        if not man2 and not dl2:
            started = False
    if not started:
        others = []
        try:
            for lib in _libraries():
                dld = os.path.join(lib, "steamapps", "downloading")
                if os.path.isdir(dld):
                    for nmd in os.listdir(dld):
                        if nmd.isdigit() and int(nmd) != int(appid):
                            others.append(nmd)
        except Exception:
            pass
        if others:
            return fail("A Steam aceitou o pedido de %s, mas o download do jogo em si nao comecou (ela so preparou arquivos necessarios). "
                        "Provavelmente o jogo nao esta na sua biblioteca ou precisa ser comprado/escolhido primeiro, chefe." % name,
                        {"appid": appid, "name": name, "state": "not_started", "other_downloads": others})
        return fail("Cliquei em Instalar para %s, mas o download nao comecou (a Steam pode ter pedido confirmacao, login ou o jogo nao esta na sua biblioteca)." % name,
                    {"appid": appid, "name": name, "state": "not_started"})
    f = _acf_fields(man2) if man2 else {}
    nm = f.get("name") or name
    try:
        flags = int(f.get("StateFlags") or 0)
    except Exception:
        flags = 0
    if flags == 4:
        return ok("%s baixou e instalou pela Steam, chefe (%s)." % (nm, _fmt_mb(f.get("SizeOnDisk") or f.get("BytesToDownload"))),
                  {"appid": appid, "name": nm, "state": "installed", "manifest": man2})
    total = 0
    for _ in range(6):
        total = f.get("BytesToDownload") or f.get("SizeOnDisk") or 0
        try:
            if float(total or 0) > 0:
                break
        except Exception:
            pass
        time.sleep(0.6)
        f = _acf_fields(_find_manifest(appid) or man2)
        total = f.get("BytesToDownload") or f.get("SizeOnDisk") or 0
    try:
        has_size = float(total or 0) > 0
    except Exception:
        has_size = False
    if has_size:
        msg = "Pronto, chefe: %s (%s) entrou na fila de downloads da Steam." % (nm, _fmt_mb(total))
    else:
        msg = "Pronto, chefe: %s entrou na fila de downloads da Steam." % nm
    return ok(msg, {"appid": appid, "name": nm, "state": "downloading", "manifest": man2, "bytes": total})


def _downloading_appids():
    out = []
    for lib in _libraries():
        dld = os.path.join(lib, "steamapps", "downloading")
        try:
            for nm in os.listdir(dld):
                if nm.isdigit() and nm not in out:
                    out.append(nm)
        except Exception:
            pass
    for lib in _libraries():
        sa = os.path.join(lib, "steamapps")
        try:
            for fn in os.listdir(sa):
                if fn.startswith("appmanifest_") and fn.endswith(".acf"):
                    aid = fn[len("appmanifest_"):-len(".acf")]
                    f = _acf_fields(os.path.join(sa, fn))
                    try:
                        flags = int(f.get("StateFlags") or 0)
                    except Exception:
                        flags = 0
                    if flags not in (0, 4) and aid not in out:
                        out.append(aid)
        except Exception:
            pass
    return out


def _steam_exit_wait():
    try:
        os.startfile("steam://exit")
    except Exception:
        pass
    try:
        import psutil
        for _ in range(14):
            time.sleep(0.8)
            if not any((p.info.get("name") or "").lower() == "steam.exe" for p in psutil.process_iter(["name"])):
                return True
    except Exception:
        pass
    try:
        subprocess.run(["taskkill", "/F", "/IM", "steam.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=CREATE_NO_WINDOW, timeout=10)
    except Exception:
        pass
    time.sleep(2.0)
    return True


def _steam_launch_silent():
    sd = _steam_dir()
    exe = os.path.join(sd, "steam.exe") if sd else ""
    if not exe or not os.path.exists(exe):
        for c in STEAM_EXE_CANDIDATES:
            if os.path.exists(c):
                exe = c
                break
    if exe and os.path.exists(exe):
        try:
            subprocess.Popen([exe, "-silent"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        except Exception:
            try:
                os.startfile(exe)
            except Exception:
                pass


@register("steam_cancel_download", {
    "type": "object",
    "properties": {
        "game": {"type": "string", "description": "Opcional: nome do jogo. Vazio = cancela todos os downloads em andamento."},
        "appid": {"type": "integer", "description": "Opcional: AppID da Steam."},
    },
}, "Cancela um download/instalacao em andamento na Steam (ou todos, se nao informar o jogo). Use para 'cancela o download', 'para de baixar o jogo X na Steam'.")
def steam_cancel_download(game="", appid=None):
    import shutil
    try:
        if appid is not None:
            targets = [str(int(appid))]
        elif str(game or "").strip():
            cands = search_steam_game(game)
            if not cands:
                return fail("Nao encontrei %r na Steam." % game)
            targets = [str(int(_best_match(game, cands)["appid"]))]
        else:
            targets = _downloading_appids()
        if not targets:
            return ok("Nao ha nenhum download em andamento na Steam agora, chefe.", {"canceled": []})
        if not _ensure_steam():
            # Steam fechada: ainda da pra limpar o que estiver pendente
            pass
        plans = []
        for aid in targets:
            man = _find_manifest(aid)
            f = _acf_fields(man) if man else {}
            nm = f.get("name") or ("AppID %s" % aid)
            instdir = f.get("installdir") or ""
            try:
                flags = int(f.get("StateFlags") or 0)
            except Exception:
                flags = 0
            try:
                sizes = float(f.get("SizeOnDisk") or 0)
            except Exception:
                sizes = 0.0
            dl = _downloading_dir(aid)
            if flags == 4 and not dl:
                plans.append({"aid": aid, "name": nm, "skip": True})
                continue
            common_ok = False
            try:
                if man and instdir:
                    sa = os.path.dirname(man)
                    common_ok = os.path.isdir(os.path.join(sa, "common", instdir))
            except Exception:
                common_ok = False
            was_installed = bool(man and sizes > 20.0 * 1024 * 1024 and common_ok)
            # "cancela o download" (sem citar jogo) nao mexe em atualizacoes de apps ja instalados (ex.: Steamworks)
            if appid is None and not str(game or "").strip() and was_installed:
                plans.append({"aid": aid, "name": nm, "skip": True})
                continue
            plans.append({"aid": aid, "name": nm, "skip": False, "man": man, "flags": flags,
                          "instdir": instdir, "was_installed": was_installed})
        act = [p for p in plans if not p["skip"]]
        if not act:
            return ok("Nenhum desses esta baixando agora, chefe.", {"canceled": []})
        _steam_exit_wait()
        canceled = []
        for p in act:
            aid = p["aid"]
            man = p["man"]
            for lib in _libraries():
                sa = os.path.join(lib, "steamapps")
                for d in (os.path.join(sa, "downloading", aid), os.path.join(sa, "shadercache", aid),
                          os.path.join(sa, "temp", aid)):
                    try:
                        if os.path.isdir(d):
                            shutil.rmtree(d, ignore_errors=True)
                    except Exception:
                        pass
            if p["was_installed"] and man and os.path.exists(man):
                try:
                    txt = open(man, "r", encoding="utf-8", errors="replace").read()
                    txt2 = re.sub(r'("StateFlags"\s+")\d+(")', r'\g<1>4\g<2>', txt, count=1)
                    open(man, "w", encoding="utf-8", newline="").write(txt2)
                except Exception:
                    pass
            else:
                try:
                    if man and os.path.exists(man):
                        os.remove(man)
                except Exception:
                    pass
                if p["instdir"]:
                    for lib in _libraries():
                        cd = os.path.join(lib, "steamapps", "common", p["instdir"])
                        try:
                            if os.path.isdir(cd):
                                shutil.rmtree(cd, ignore_errors=True)
                        except Exception:
                            pass
                for lib in _libraries():
                    vdf = os.path.join(lib, "steamapps", "libraryfolders.vdf")
                    try:
                        if os.path.exists(vdf):
                            txt = open(vdf, "r", encoding="utf-8", errors="replace").read()
                            new = "\n".join(ln for ln in txt.splitlines() if ('"%s"' % aid) not in ln)
                            if new != txt:
                                open(vdf, "w", encoding="utf-8", newline="\n").write(new + "\n")
                    except Exception:
                        pass
            canceled.append(p["name"])
        _steam_launch_silent()
        if not canceled:
            return ok("Nao achei nenhum download ativo pra cancelar, chefe.", {"canceled": []})
        return ok("Cancelei o download de %s, chefe." % ", ".join(canceled),
                  {"canceled": canceled, "appids": [p["aid"] for p in act]})
    except Exception as e:
        _log("cancel falhou: %s" % e)
        return fail("Nao consegui cancelar o download: %s" % e)
