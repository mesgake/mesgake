# -*- coding: utf-8 -*-
import os
import re
import time
import urllib.parse
import urllib.request
from playwright.sync_api import sync_playwright

CDP_URL = os.environ.get("JARVIS_BROWSER_CDP", "http://127.0.0.1:9222")


def _cdp_disponivel(url=CDP_URL, timeout=1.0):
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/json/version", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _com_pagina(fn, url_contains=None, open_url=None):
    if not _cdp_disponivel():
        return {
            "ok": False,
            "detail": (
                "O navegador nao esta aberto com depuracao na porta 9222, chefe. "
                "Abra o navegador usando --remote-debugging-port=9222."
            ),
        }
    try:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(CDP_URL)
            if not browser.contexts:
                return {"ok": False, "detail": "Nao encontrei nenhuma janela aberta no navegador, chefe."}
            ctx = browser.contexts[0]
            page = None
            if url_contains:
                for pg in ctx.pages:
                    if url_contains in (pg.url or ""):
                        page = pg
                        break
            if page is None:
                if open_url:
                    page = ctx.new_page()
                    page.goto(open_url, wait_until="domcontentloaded", timeout=25000)
                else:
                    page = ctx.pages[-1] if ctx.pages else ctx.new_page()
            page.bring_to_front()
            return fn(page)
    except Exception as e:
        return {"ok": False, "detail": f"Erro ao controlar o navegador: {e}"}


def _colocar_tela_cheia(page):
    page.evaluate("""() => {
        const v = document.querySelector('video');
        if (v) {
            if (v.paused && typeof v.play === 'function') {
                v.play().catch(() => {});
            }
            if (typeof v.requestFullscreen === 'function') {
                v.requestFullscreen().catch(() => {});
            }
        }
    }""")
    time.sleep(0.25)
    is_fs = page.evaluate("() => Boolean(document.fullscreenElement || document.webkitFullscreenElement)")
    if not is_fs:
        try:
            page.keyboard.press("f")
        except Exception:
            pass


def abrir_e_assistir(termo, fullscreen=True):
    termo = (termo or "").strip()
    if not termo:
        return {"ok": False, "detail": "Qual video ou anime voce quer assistir, chefe?"}

    def _run(page):
        q_enc = urllib.parse.quote_plus(termo)
        page.goto(f"https://www.youtube.com/results?search_query={q_enc}", wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(1500)

        candidatos = [
            "ytd-video-renderer a#video-title",
            "a#video-title",
            "video",
        ]
        clicou = False
        for sel in candidatos:
            loc = page.locator(sel).first
            if loc.count() > 0:
                try:
                    loc.click(timeout=5000)
                    clicou = True
                    break
                except Exception:
                    continue

        if not clicou:
            return {"ok": False, "detail": f"Abri a busca de {termo}, mas nao consegui clicar no resultado, chefe."}

        try:
            page.wait_for_selector("video", timeout=12000)
        except Exception:
            pass

        page.wait_for_timeout(1200)
        if fullscreen:
            _colocar_tela_cheia(page)
            return {"ok": True, "detail": f"Coloquei {termo} em tela cheia, chefe."}
        return {"ok": True, "detail": f"Abri {termo}, chefe."}

    return _com_pagina(_run)


def controlar_player(acao):
    acao = (acao or "").lower().strip()

    def _run(page):
        if acao in ("tela_cheia", "fullscreen"):
            _colocar_tela_cheia(page)
            return {"ok": True, "detail": "Feito, chefe. Coloquei em tela cheia."}
        if acao in ("pausar", "play", "toggle"):
            page.evaluate("""() => {
                const v = document.querySelector('video');
                if (!v) return;
                if (v.paused) v.play().catch(() => {});
                else v.pause();
            }""")
            return {"ok": True, "detail": "Feito, chefe."}
        if acao in ("proxima", "proximo", "avancar"):
            page.keyboard.press("Shift+n")
            return {"ok": True, "detail": "Proximo, chefe."}
        return {"ok": False, "detail": "Nao reconheci esse comando de player, chefe."}

    return _com_pagina(_run)


def enviar_whatsapp(contato, mensagem):
    contato = (contato or "").strip()
    mensagem = (mensagem or "").strip()
    if not contato or not mensagem:
        return {"ok": False, "detail": "Preciso do nome do contato e da mensagem, chefe."}

    def _run(page):
        page.wait_for_timeout(1500)
        # Procura a caixa de busca de contatos
        busca_seletores = [
            "div[contenteditable='true'][data-tab='3']",
            "div[role='textbox'][title*='Pesquisar']",
            "div[role='textbox'][title*='Search']",
        ]
        busca = None
        for sel in busca_seletores:
            loc = page.locator(sel).first
            if loc.count() > 0:
                busca = loc
                break
        if busca is None:
            return {"ok": False, "detail": "O WhatsApp Web precisa estar logado e carregado, chefe."}

        busca.click()
        page.keyboard.press("Control+a")
        page.keyboard.press("Backspace")
        page.keyboard.type(contato, delay=30)
        page.wait_for_timeout(1200)
        page.keyboard.press("Enter")
        page.wait_for_timeout(800)

        # Caixa de mensagem
        msg_seletores = [
            "div[contenteditable='true'][data-tab='10']",
            "footer div[contenteditable='true']",
        ]
        caixa = None
        for sel in msg_seletores:
            loc = page.locator(sel).first
            if loc.count() > 0:
                caixa = loc
                break
        if caixa is None:
            return {"ok": False, "detail": f"Nao consegui abrir a conversa com {contato} no WhatsApp, chefe."}

        caixa.click()
        page.keyboard.type(mensagem, delay=20)
        page.keyboard.press("Enter")
        return {"ok": True, "detail": f"Mensagem enviada para {contato} no WhatsApp, chefe."}

    return _com_pagina(_run, url_contains="web.whatsapp.com", open_url="https://web.whatsapp.com/")


def enviar_telegram(contato, mensagem):
    contato = (contato or "").strip()
    mensagem = (mensagem or "").strip()
    if not contato or not mensagem:
        return {"ok": False, "detail": "Preciso do nome do contato e da mensagem, chefe."}

    def _run(page):
        page.wait_for_timeout(1500)
        busca = page.locator("input[type='text'], input.input-search-input").first
        if busca.count() == 0:
            return {"ok": False, "detail": "O Telegram Web precisa estar logado e carregado, chefe."}
        busca.click()
        page.keyboard.press("Control+a")
        page.keyboard.type(contato, delay=30)
        page.wait_for_timeout(1200)
        page.keyboard.press("Enter")
        page.wait_for_timeout(800)

        caixa = page.locator("div.input-message-input[contenteditable='true'], div[contenteditable='true']").last
        if caixa.count() == 0:
            return {"ok": False, "detail": f"Nao consegui abrir a conversa com {contato} no Telegram, chefe."}
        caixa.click()
        page.keyboard.type(mensagem, delay=20)
        page.keyboard.press("Enter")
        return {"ok": True, "detail": f"Mensagem enviada para {contato} no Telegram, chefe."}

    return _com_pagina(_run, url_contains="web.telegram.org", open_url="https://web.telegram.org/")


def enviar_discord(canal_ou_pessoa, mensagem):
    canal_ou_pessoa = (canal_ou_pessoa or "").strip()
    mensagem = (mensagem or "").strip()
    if not canal_ou_pessoa or not mensagem:
        return {"ok": False, "detail": "Preciso do canal ou contato e da mensagem, chefe."}

    def _run(page):
        page.wait_for_timeout(1500)
        # Quick switcher do Discord (Ctrl+K)
        page.keyboard.press("Control+k")
        page.wait_for_timeout(500)
        page.keyboard.type(canal_ou_pessoa, delay=30)
        page.wait_for_timeout(900)
        page.keyboard.press("Enter")
        page.wait_for_timeout(800)

        caixa = page.locator("div[role='textbox']").last
        if caixa.count() == 0:
            return {"ok": False, "detail": f"Nao consegui abrir {canal_ou_pessoa} no Discord, chefe."}
        caixa.click()
        page.keyboard.type(mensagem, delay=20)
        page.keyboard.press("Enter")
        return {"ok": True, "detail": f"Mensagem enviada para {canal_ou_pessoa} no Discord, chefe."}

    return _com_pagina(_run, url_contains="discord.com", open_url="https://discord.com/app")


def enviar_mensagem(app, destino, mensagem):
    app_l = (app or "").strip().lower()
    if "whats" in app_l:
        return enviar_whatsapp(destino, mensagem)
    if "tele" in app_l:
        return enviar_telegram(destino, mensagem)
    if "disc" in app_l:
        return enviar_discord(destino, mensagem)
    return {
        "ok": False,
        "detail": f"Ainda nao tenho automacao pronta para {app}, chefe. Use WhatsApp, Telegram ou Discord."
    }
