# -*- coding: utf-8 -*-
"""Le mensagens nao lidas de WhatsApp Web, Instagram Direct e Discord usando o Opera GX (CDP 9222).

- Nao abre conversas: le so a lista de conversas (nao marca mensagens como lidas no WhatsApp/Instagram).
- Nao guarda conteudo de mensagens em disco/repositorio.
- Usa o perfil ja logado do Opera GX; o navegador precisa estar com --remote-debugging-port=9222.
"""
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request

CDP_URL = os.environ.get("JARVIS_BROWSER_CDP", "http://127.0.0.1:9222")
_LOCK = threading.RLock()
SERVICE_LABELS = {"whatsapp": "WhatsApp", "instagram": "Instagram", "discord": "Discord"}


def _log(msg):
    try:
        base = os.path.dirname(os.path.abspath(__file__))
        d = os.path.join(base, "logs")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "messages.log"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _cdp_ok(timeout=1.2):
    try:
        with urllib.request.urlopen(CDP_URL.rstrip("/") + "/json/version", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _opera_path():
    cands = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Opera GX", "opera.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Opera", "opera.exe"),
        os.path.join(os.environ.get("PROGRAMFILES", ""), "Opera", "opera.exe"),
        os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Opera", "opera.exe"),
    ]
    for p in cands:
        if p and os.path.exists(p):
            return p
    return None


def _opera_running():
    try:
        import psutil
        for p in psutil.process_iter(["name"]):
            if (p.info.get("name") or "").lower() == "opera.exe":
                return True
        return False
    except Exception:
        return False


def ensure_browser():
    """Garante o CDP 9222. Se o Opera GX estiver fechado, abre com controle remoto. Retorna (ok, erro)."""
    if _cdp_ok():
        return True, ""
    if _opera_running():
        for _ in range(8):
            time.sleep(0.5)
            if _cdp_ok():
                return True, ""
        return False, ("O Opera GX esta aberto sem a porta de controle 9222. Feche-o e abra pelo "
                       "atalho normal do Opera GX (Desktop/taskbar) ou pelo abrir_navegador_jarvis.bat "
                       "para eu conseguir ler as mensagens.")
    exe = _opera_path()
    if not exe:
        return False, "Nao achei o Opera GX instalado para abrir o navegador das mensagens."
    try:
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([exe, "--remote-debugging-port=9222", "--remote-allow-origins=*", "--no-first-run"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags)
    except Exception as e:
        return False, "Nao consegui abrir o Opera GX: %s" % e
    for _ in range(30):
        time.sleep(0.5)
        if _cdp_ok():
            return True, ""
    return False, "O Opera GX abriu mas a porta de controle 9222 nao respondeu."


def _find_page(ctx, part):
    for pg in list(ctx.pages):
        try:
            if part in (pg.url or ""):
                return pg
        except Exception:
            pass
    return None


def _open_page(browser, ctx, part, url):
    pg = _find_page(ctx, part)
    if pg is not None:
        return pg, False
    # cria a aba (uma vez por servico; depois ela fica aberta em segundo plano e e reaproveitada)
    pg = ctx.new_page()
    pg.goto(url, wait_until="domcontentloaded", timeout=45000)
    return pg, True


def _wait_js(page, js, timeout=16.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            v = page.evaluate(js)
            last = v
            if v:
                return True
        except Exception as e:
            last = str(e)
        time.sleep(0.35)
    _log("timeout esperando pagina: %s" % str(last)[:160])
    return False


JS_WA = r"""() => {
  const rows = [...document.querySelectorAll('#pane-side [role="row"]')];
  const out = [];
  for (const r of rows) {
    const unreadEl = r.querySelector('[data-testid="icon-unread-count"], span[aria-label*="não lida" i], span[aria-label*="unread" i], [aria-label*="mensagens não lidas" i]');
    const labels = [...r.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label') || '').filter(Boolean);
    const unreadLabel = labels.find(x => /não lida|unread/i.test(x)) || '';
    if (!unreadEl && !unreadLabel) continue;
    let lines = (r.innerText || '').split('\n').map(x => x.replace(/[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]/g, '').trim()).filter(Boolean);
    lines = lines.filter(x => !/^(?:\d+\s+)?mensagens?\s+não lidas?$/i.test(x) && !/^unread/i.test(x));
    // ignora o canal oficial de novidades do proprio WhatsApp (nao e uma conversa do chefe)
    if (/^whatsapp$/i.test((lines[0] || '').trim()) && lines.some(x => /^novidade\s*:/i.test(x))) continue;
    if (lines.some(x => /^novidade\s*:.*muse/i.test(x))) continue;
    let count = null;
    const src = unreadLabel || (unreadEl ? ((unreadEl.getAttribute('aria-label') || '') + ' ' + (unreadEl.innerText || '')) : '');
    const m = src.match(/(\d+)/);
    if (m) count = parseInt(m[1], 10);
    if (count === null) {
      const last = lines[lines.length - 1];
      if (/^\d+$/.test(last) && parseInt(last, 10) <= 999) { count = parseInt(last, 10); lines.pop(); }
    } else {
      const last = lines[lines.length - 1];
      if (/^\d+$/.test(last) && parseInt(last, 10) === count) lines.pop();
    }
    out.push({name: lines[0] || '', time: lines[1] || '', preview: lines.slice(2).join(' ').trim(), count: count || 1});
  }
  const seen = new Set();
  return out.filter(x => x.name && !seen.has(x.name) && seen.add(x.name));
}"""

JS_IG = r"""() => {
  const rows = [];
  for (const b of document.querySelectorAll('div[role="button"]')) {
    const raw = (b.innerText || '').trim();
    if (!raw || raw.length > 500) continue;
    const lines = raw.split('\n').map(x => x.trim()).filter(Boolean);
    if (lines.length < 3) continue;
    if (!lines.some(x => /^Não lid[oa]s?$/i.test(x))) continue;
    const idxTime = lines.findIndex(x => /^(\d+\s*(min|h|d|sem)|\d+\s*(minutos?|horas?|dias?|semanas?)|agora)$/i.test(x));
    const endPrev = (idxTime > 1) ? idxTime : Math.max(1, lines.length - 1);
    const preview = lines.slice(1, endPrev).filter(x => x !== '·').join(' ').trim();
    rows.push({name: lines[0], preview, time: idxTime >= 0 ? lines[idxTime] : '', count: 1});
  }
  const seen = new Set();
  return rows.filter(x => x.name && !seen.has(x.name + '|' + x.preview) && seen.add(x.name + '|' + x.preview));
}"""

JS_DC = r"""() => {
  const dms = [];
  for (const a of document.querySelectorAll('a[href^="/channels/@me/"]')) {
    const href = a.getAttribute('href') || '';
    if (!/^\/channels\/@me\/\d+/.test(href)) continue;
    const aria = a.getAttribute('aria-label') || '';
    const txt = a.innerText || '';
    const html = a.outerHTML || '';
    const ariaUnread = [...a.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label') || '')
      .filter(x => /não lida|nao lida|unread|menção|mencao|nova/i.test(x));
    const hidden = [...a.querySelectorAll('[class*="hiddenVisually"]')].map(e => (e.innerText || '').trim()).filter(Boolean);
    const hasUnreadClass = /unread/i.test([...a.querySelectorAll('*')].map(e => (e.className || '').toString()).join(' '));
    const badges = [...a.querySelectorAll('*')].filter(e => /^\d{1,5}\+?$/.test((e.innerText || '').trim()) && /numberBadge|mentionBadge|unread|pill/i.test((e.className || '').toString()));
    const hiddenUnread = hidden.some(x => /não lida|nao lida|unread|menção|mencao|nova/i.test(x));
    const ariaMatch = /não lida|nao lida|unread|menção|mencao|nova/i.test(aria) || ariaUnread.length > 0;
    if (!(hasUnreadClass || badges.length || hiddenUnread || ariaMatch)) continue;
    const name = aria.split(' (mensagem')[0].trim();
    let lines = txt.split('\n').map(x => x.trim()).filter(Boolean);
    lines = lines.filter(x => x && x !== name && !/^Tag do servidor/i.test(x) && !/^\((mensagem|Offline|Disponível|Online|Em voz|Não perturbar)/i.test(x));
    let count = 1;
    const bt = (badges[0] ? badges[0].innerText : '').trim();
    if (/^\d+/.test(bt)) count = parseInt(bt, 10);
    const allText = (ariaUnread.join(' ') + ' ' + hidden.join(' ') + ' ' + txt);
    const cm = allText.match(/(\d+)\s*(?:menção|menções|nova|novas|mensagem|mensagens)/i);
    if (cm) count = parseInt(cm[1], 10);
    dms.push({name, preview: lines.slice(0, 2).join(' ').slice(0, 180), time: '', count: count || 1});
  }
  const servers = [];
  for (const el of document.querySelectorAll('div[role="treeitem"][data-list-item-id^="guildsnav___"]')) {
    const hidden = [...el.querySelectorAll('[class*="hiddenVisually"]')].map(e => (e.innerText || '').trim()).filter(Boolean).join(' ');
    const label = hidden || el.getAttribute('aria-label') || '';
    if (!/menção|menções|mencao|menciones|não lida|nao lida|unread/i.test(label)) continue;
    let name = '';
    try {
      const holder = el.closest('[data-dnd-name]');
      if (holder) name = holder.getAttribute('data-dnd-name') || '';
    } catch (e) {}
    if (!name) {
      try { name = (el.querySelector('[data-dnd-name]') || {}).getAttribute ? (el.querySelector('[data-dnd-name]').getAttribute('data-dnd-name') || '') : ''; } catch (e) {}
    }
    const cm = label.match(/^([\d.]+)\s*(?:menção|menções|mencao)/i);
    const count = cm ? parseInt(cm[1].replace(/\./g, ''), 10) : 1;
    const isMention = /menção|menções|mencao/i.test(label);
    servers.push({name: name || 'Servidor', count: count || 1, preview: (isMention ? (count === 1 ? '1 menção' : count + ' menções') : 'Mensagens não lidas'), time: ''});
  }
  const seen = new Set();
  return {
    dms: dms.filter(x => x.name && !seen.has(x.name) && seen.add(x.name)),
    servers: servers.filter(x => !seen.has('srv|' + x.name) && seen.add('srv|' + x.name)),
  };
}"""


def _read_whatsapp(browser, ctx):
    pg, opened = _open_page(browser, ctx, "web.whatsapp.com", "https://web.whatsapp.com/")
    if pg is None:
        return {"ok": False, "items": [], "error": "Nao consegui abrir o WhatsApp Web."}
    if not _wait_js(pg, "() => !!document.querySelector('#pane-side')", 16 if opened else 5):
        body = ""
        try:
            body = (pg.evaluate("() => document.body ? document.body.innerText.slice(0, 400) : ''") or "").lower()
        except Exception:
            pass
        if "escaneie" in body or "qr" in body or "conectar" in body or opened:
            return {"ok": False, "items": [], "error": "WhatsApp Web parece desconectado (precisa ler o QR Code)."}
        return {"ok": False, "items": [], "error": "Nao consegui carregar a lista de conversas do WhatsApp Web."}
    try:
        items = pg.evaluate(JS_WA) or []
    except Exception as e:
        return {"ok": False, "items": [], "error": "Falha ao ler o WhatsApp: %s" % str(e)[:120]}
    for it in items:
        it["name"] = str(it.get("name") or "")[:60]
        it["preview"] = re.sub(r"\s+", " ", str(it.get("preview") or ""))[:160]
    return {"ok": True, "items": items, "error": ""}


def _read_instagram(browser, ctx):
    pg, opened = _open_page(browser, ctx, "instagram.com/direct", "https://www.instagram.com/direct/inbox/")
    if pg is None:
        return {"ok": False, "items": [], "error": "Nao consegui abrir o Instagram Direct."}
    ok = _wait_js(pg, "() => { const b = document.body ? document.body.innerText : ''; return /[Mm]ensagens|Messages/.test(b) && !document.querySelector('input[name=\"username\"]') && document.querySelectorAll('div[role=\"button\"]').length > 4; }", 18 if opened else 6)
    if not ok:
        try:
            logged = pg.evaluate("() => !!document.querySelector('input[name=\"username\"]') || /Entrar no Instagram|Log in to Instagram/i.test(document.body ? document.body.innerText.slice(0, 3000) : '')")
        except Exception:
            logged = False
        if logged or opened:
            return {"ok": False, "items": [], "error": "Instagram Direct parece desconectado (precisa fazer login)."}
        return {"ok": False, "items": [], "error": "Nao consegui carregar o Instagram Direct."}
    try:
        items = pg.evaluate(JS_IG) or []
    except Exception as e:
        return {"ok": False, "items": [], "error": "Falha ao ler o Instagram: %s" % str(e)[:120]}
    for it in items:
        it["name"] = str(it.get("name") or "")[:60]
        it["preview"] = re.sub(r"\s+", " ", str(it.get("preview") or ""))[:160]
    return {"ok": True, "items": items, "error": ""}


def _read_discord(browser, ctx):
    pg, opened = _open_page(browser, ctx, "discord.com/channels/@me", "https://discord.com/channels/@me")
    if pg is None:
        return {"ok": False, "items": [], "servers": [], "error": "Nao consegui abrir o Discord."}
    ok = _wait_js(pg, "() => document.querySelectorAll('a[href^=\"/channels/@me/\"]').length > 0 || document.querySelectorAll('[data-list-item-id^=\"guildsnav___\"]').length > 0", 20 if opened else 6)
    if not ok:
        try:
            logged = pg.evaluate("() => !!document.querySelector('input[name=\"email\"]') || /Entrar|Log In/i.test(document.body ? document.body.innerText.slice(0, 1500) : '')")
        except Exception:
            logged = False
        if logged or opened:
            return {"ok": False, "items": [], "servers": [], "error": "Discord parece desconectado (precisa fazer login)."}
        return {"ok": False, "items": [], "servers": [], "error": "Nao consegui carregar o Discord."}
    try:
        data = pg.evaluate(JS_DC) or {}
    except Exception as e:
        return {"ok": False, "items": [], "servers": [], "error": "Falha ao ler o Discord: %s" % str(e)[:120]}
    dms = data.get("dms") or []
    servers = data.get("servers") or []
    for it in dms:
        it["name"] = str(it.get("name") or "")[:60]
        it["preview"] = re.sub(r"\s+", " ", str(it.get("preview") or ""))[:160]
    for it in servers:
        it["name"] = str(it.get("name") or "")[:60]
        it["preview"] = re.sub(r"\s+", " ", str(it.get("preview") or ""))[:100]
    return {"ok": True, "items": dms, "servers": servers, "error": ""}


def _plural(n, s, p=None):
    return s if int(n) == 1 else (p or s + "s")


def _msgs(n):
    n = int(n or 1)
    if n == 1:
        return "uma mensagem"
    if n == 2:
        return "duas mensagens"
    return "%d mensagens" % n


def _mans(n):
    n = int(n or 1)
    if n == 1:
        return "uma men\u00e7\u00e3o"
    if n == 2:
        return "duas men\u00e7\u00f5es"
    return "%d men\u00e7\u00f5es" % n


def _join_items(items, limit=3):
    parts = []
    for it in items[:limit]:
        name = it.get("name") or "Alguem"
        prev = (it.get("preview") or "").strip()
        cnt = it.get("count") or 1
        if prev:
            if it.get("_kind") == "ig":
                parts.append("%s: %s" % (name, prev))
            else:
                parts.append("%s, %s: %s" % (name, _msgs(cnt), prev))
        else:
            parts.append("%s, %s" % (name, _msgs(cnt)))
    extra = len(items) - limit
    if extra > 0:
        parts.append("e mais %d" % extra)
    return "; ".join(parts)


def _build_summary(services):
    labels = SERVICE_LABELS
    blocks = []
    any_ok = False
    any_unread = False
    for key in ("whatsapp", "instagram", "discord"):
        if key not in services:
            continue
        st = services.get(key) or {"ok": False, "error": "Nao verifiquei."}
        if not st.get("ok"):
            blocks.append("%s: nao consegui olhar agora (%s)" % (labels[key], st.get("error") or "sem resposta"))
            continue
        any_ok = True
        items = st.get("items") or []
        servers = st.get("servers") or []
        if key in ("whatsapp", "instagram"):
            for it in items:
                it["_kind"] = "ig" if key == "instagram" else "dm"
            if items:
                any_unread = True
                blocks.append("%s: %s." % (labels[key], _join_items(items, 3)))
        else:
            segs = []
            if items:
                any_unread = True
                for it in items:
                    it["_kind"] = "dm"
                segs.append(_join_items(items, 3))
            if servers:
                any_unread = True
                # muitos servidores viram so barulho: fala o total e destaca a maior contagem
                big = max(servers, key=lambda s: int(s.get("count") or 1))
                segs.append("men\u00e7\u00f5es em %d %s (a maior no servidor %s, com %s)" % (
                    len(servers), _plural(len(servers), "servidor", "servidores"),
                    big.get("name") or "Servidor", _mans(int(big.get("count") or 1))))
            if segs:
                blocks.append("%s: %s." % (labels[key], "; ".join(segs)))
    # remove detalhe tecnico do WhatsApp/Instagram quando tudo vazio
    ok_blocks = [b for b in blocks if "nao consegui" not in b]
    if not blocks:
        return "Nenhuma mensagem nova, chefe."
    if not any_unread and any_ok:
        clean = [labels[k] for k in ("whatsapp", "instagram", "discord") if k in services and (services.get(k) or {}).get("ok")]
        head = "Nenhuma mensagem nova no %s." % (", ".join(clean[:-1]) + " nem " + clean[-1] if len(clean) > 1 else clean[0]) if clean else "Nenhuma mensagem nova."
        bad = [b for b in blocks if "nao consegui" in b]
        return re.sub(r"\.{2,}", ".", " ".join([head] + bad)).strip()
    return re.sub(r"\.{2,}", ".", " ".join(blocks)).strip().replace(".;", ";").replace(".;", ";")


def check_unread(apps=None):
    """Le as mensagens nao lidas. apps: None/'todos' ou lista com whatsapp, instagram, discord."""
    if isinstance(apps, str):
        apps = [a.strip().lower() for a in re.split(r"[,;/ ]+", apps) if a.strip()]
    aliases = {"whats": "whatsapp", "zap": "whatsapp", "whatsapp": "whatsapp",
               "insta": "instagram", "instagram": "instagram", "direct": "instagram", "ig": "instagram",
               "discord": "discord", "dc": "discord"}
    want = ["whatsapp", "instagram", "discord"]
    if apps:
        picked = []
        for a in apps:
            k = aliases.get(str(a).strip().lower())
            if k and k not in picked:
                picked.append(k)
        if picked:
            want = picked
    services = {}
    with _LOCK:
        ok, err = ensure_browser()
        if not ok:
            for k in want:
                services[k] = {"ok": False, "items": [], "servers": [], "error": err}
            summary = "Nao consegui olhar as mensagens: %s" % err
            return {"ok": False, "services": services, "summary": summary, "error": err, "ts": time.time()}
        try:
            from playwright.sync_api import sync_playwright
        except Exception as e:
            for k in want:
                services[k] = {"ok": False, "items": [], "servers": [], "error": "playwright indisponivel: %s" % e}
            return {"ok": False, "services": services, "summary": "Nao consegui olhar as mensagens: playwright indisponivel.", "error": str(e), "ts": time.time()}
        try:
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(CDP_URL)
                ctx = browser.contexts[0] if browser.contexts else browser.new_context()
                fns = {"whatsapp": _read_whatsapp, "instagram": _read_instagram, "discord": _read_discord}
                for k in want:
                    t0 = time.time()
                    try:
                        services[k] = fns[k](browser, ctx)
                    except Exception as e:
                        services[k] = {"ok": False, "items": [], "servers": [], "error": "erro: %s" % str(e)[:120]}
                    _log("%s: ok=%s itens=%d servidores=%d erro=%s (%.1fs)" % (
                        k, services[k].get("ok"), len(services[k].get("items") or []),
                        len(services[k].get("servers") or []), services[k].get("error") or "-", time.time() - t0))
                try:
                    browser.close()
                except Exception:
                    pass
        except Exception as e:
            err = "falha ao conectar no navegador: %s" % str(e)[:160]
            _log(err)
            for k in want:
                services.setdefault(k, {"ok": False, "items": [], "servers": [], "error": err})
    summary = _build_summary(services)
    return {"ok": any((services.get(k) or {}).get("ok") for k in want), "services": services,
            "summary": summary, "error": "", "ts": time.time()}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    import json
    res = check_unread(sys.argv[1:] or None)
    print(json.dumps(res, ensure_ascii=False, indent=1))
