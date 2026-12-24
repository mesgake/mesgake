# -*- coding: utf-8 -*-
"""Pagina de espera da linha direta do celular durante o MODO GAMER.

O supervisor sobe este servidor leve (sem GPU) na mesma porta do celular (phone_port)
quando pausa o jarvis.py para liberar o PC para o jogo. Assim o link fixo do celular
nunca fica com tela branca / 502: mostra "MODO GAMER ATIVO" e recarrega sozinho quando
o Jarvis voltar. Quando o jogo fecha, o supervisor encerra este processo e o Jarvis
sobe de novo com a linha direta normal.
"""
import asyncio
import json
import os

from aiohttp import web

BASE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(BASE, "config.json")
PORT = 8765
try:
    with open(CFG, "r", encoding="utf-8-sig") as f:
        PORT = int(json.load(f).get("phone_port", 8765) or 8765)
except Exception:
    pass

PAGE = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#020812">
<title>J.A.R.V.I.S. · Modo Gamer</title>
<style>
  :root { --cy:#5fd3ff; --cy2:#a9edff; --gold:#ffd166; --red:#ff5d73; --green:#54f2b0; --dim:#6f9bbd; }
  * { box-sizing:border-box; margin:0; padding:0; -webkit-tap-highlight-color:transparent; }
  html, body { min-height:100%; }
  body {
    font-family:'Segoe UI', system-ui, -apple-system, sans-serif; color:#eef9ff; background:#01050c;
    background-image:
      radial-gradient(ellipse at 50% 28%, rgba(255,150,60,.16), transparent 55%),
      radial-gradient(ellipse at 50% 100%, rgba(10,40,90,.50), transparent 62%),
      linear-gradient(180deg, #020a17 0%, #04162d 45%, #020711 100%);
    min-height:100vh; display:flex; align-items:center; justify-content:center; padding:20px; overflow-x:hidden;
  }
  body::before {
    content:''; position:fixed; inset:0; pointer-events:none; opacity:.5;
    background-image:linear-gradient(rgba(95,211,255,.06) 1px, transparent 1px), linear-gradient(90deg, rgba(95,211,255,.06) 1px, transparent 1px);
    background-size:44px 44px;
    -webkit-mask-image:linear-gradient(180deg, #000 0%, transparent 72%); mask-image:linear-gradient(180deg, #000 0%, transparent 72%);
  }
  @keyframes scan { 0% { transform:translateY(-160px); } 100% { transform:translateY(110vh); } }
  body::after {
    content:''; position:fixed; inset:0; pointer-events:none; height:140px;
    background:linear-gradient(180deg, transparent 0%, rgba(255,180,90,.06) 50%, transparent 100%);
    animation:scan 6s linear infinite;
  }
  .wrap { position:relative; width:100%; max-width:420px; z-index:2; text-align:center; }
  .ring { width:128px; height:128px; margin:0 auto 16px; position:relative; }
  .ring svg { width:100%; height:100%; display:block; animation:spin 9s linear infinite; }
  .ring .core {
    position:absolute; inset:44px; border-radius:50%;
    background:radial-gradient(circle at 38% 34%, #fff6e0 0%, #ffd166 32%, #ff8a3c 68%, #7a2d08 100%);
    box-shadow:0 0 24px rgba(255,170,80,.85), 0 0 52px rgba(255,120,40,.45), inset 0 0 12px rgba(255,255,255,.35);
    animation:pulse 2.2s ease-in-out infinite;
  }
  @keyframes spin { to { transform:rotate(360deg); } }
  @keyframes pulse { 0%,100% { transform:scale(1); opacity:.95; } 50% { transform:scale(1.07); opacity:1; } }
  h1 { font-size:23px; font-weight:800; letter-spacing:4px; text-shadow:0 0 18px rgba(255,180,90,.4); }
  .sub { margin-top:6px; font:700 9px/1.5 Consolas, monospace; letter-spacing:2.4px; color:var(--gold); }
  .card {
    position:relative; margin-top:18px; padding:22px 18px 20px; border-radius:14px; text-align:left;
    background:linear-gradient(180deg, rgba(7,28,51,.88), rgba(3,15,30,.94));
    border:1px solid rgba(255,190,100,.34);
    box-shadow:0 18px 50px rgba(0,0,0,.55), inset 0 1px 0 rgba(169,237,255,.10);
    backdrop-filter:blur(8px);
  }
  .card::before, .card::after { content:''; position:absolute; width:24px; height:24px; border:2px solid var(--gold); opacity:.75; pointer-events:none; }
  .card::before { top:-1px; left:-1px; border-right:none; border-bottom:none; border-radius:14px 0 0 0; }
  .card::after { bottom:-1px; right:-1px; border-left:none; border-top:none; border-radius:0 0 14px 0; }
  .tag { display:inline-flex; align-items:center; gap:7px; font:700 9px/1 Consolas, monospace; letter-spacing:1.8px; color:var(--gold); }
  .dot { width:8px; height:8px; border-radius:50%; background:var(--gold); box-shadow:0 0 10px var(--gold); animation:blink 1.4s ease-in-out infinite; }
  @keyframes blink { 50% { opacity:.3; } }
  .card h2 { margin:12px 0 8px; font-size:19px; line-height:1.3; font-weight:800; }
  .card p { font-size:13.5px; line-height:1.55; color:#b9d8ee; margin-bottom:8px; }
  .card p b { color:#f2fcff; }
  .bars { display:flex; gap:5px; align-items:flex-end; height:28px; margin:14px 0 12px; }
  .bars i { flex:1; border-radius:3px; background:linear-gradient(180deg, #ffe6b0, #ffb347); animation:bar 1.1s ease-in-out infinite; opacity:.85; }
  @keyframes bar { 0%,100% { height:22%; } 50% { height:100%; } }
  .btn {
    width:100%; margin-top:10px; padding:14px 16px; cursor:pointer; border-radius:10px;
    font:800 11px/1 Consolas, monospace; letter-spacing:2px; color:#1e0f02;
    background:linear-gradient(180deg, #fff0c9 0%, #ffd166 40%, #ff9a3c 100%);
    border:1px solid rgba(255,235,190,.85);
    box-shadow:0 0 22px rgba(255,170,80,.32), inset 0 1px 0 rgba(255,255,255,.6);
  }
  .btn:active { transform:scale(.985); }
  .foot { margin-top:14px; font:700 8px/1.6 Consolas, monospace; letter-spacing:1.8px; color:rgba(111,155,189,.75); }
  .foot b { color:var(--cy); }
  .pulse-line { margin-top:12px; font:700 8px/1 Consolas, monospace; letter-spacing:1.4px; color:var(--dim); text-align:center; }
</style>
</head>
<body>
<div class="wrap">
  <div class="ring" aria-hidden="true">
    <svg viewBox="0 0 100 100" fill="none">
      <circle cx="50" cy="50" r="46" stroke="rgba(255,209,102,.32)" stroke-width="1.4"/>
      <circle cx="50" cy="50" r="39" stroke="rgba(255,209,102,.85)" stroke-width="2" stroke-dasharray="46 26"/>
      <circle cx="50" cy="50" r="31" stroke="rgba(255,170,80,.9)" stroke-width="1.8" stroke-dasharray="20 14"/>
      <circle cx="50" cy="50" r="24" stroke="rgba(95,211,255,.5)" stroke-width="1.2" stroke-dasharray="4 6"/>
      <g stroke="rgba(255,209,102,.55)" stroke-width="1">
        <line x1="50" y1="1" x2="50" y2="8"/><line x1="50" y1="92" x2="50" y2="99"/>
        <line x1="1" y1="50" x2="8" y2="50"/><line x1="92" y1="50" x2="99" y2="50"/>
      </g>
    </svg>
    <div class="core"></div>
  </div>
  <h1>J.A.R.V.I.S.</h1>
  <div class="sub">MODO GAMER ATIVO · SISTEMA EM ESPERA</div>

  <div class="card">
    <div class="tag"><span class="dot"></span>JARVIS PAUSADO PARA O JOGO</div>
    <h2>Foco total no jogo agora, chefe.</h2>
    <p>Pausei o Jarvis para <b>liberar o PC e a placa de vídeo</b> enquanto você joga. Nada quebrou — o link continua o mesmo.</p>
    <p>Quando o jogo fechar, eu <b>volto sozinho</b> e esta página recarrega automaticamente.</p>
    <div class="bars" aria-hidden="true">
      <i style="animation-delay:-.9s"></i><i style="animation-delay:-.7s"></i><i style="animation-delay:-.5s"></i>
      <i style="animation-delay:-.3s"></i><i style="animation-delay:-.1s"></i><i style="animation-delay:-.8s"></i>
      <i style="animation-delay:-.6s"></i><i style="animation-delay:-.4s"></i><i style="animation-delay:-.2s"></i>
      <i style="animation-delay:-.95s"></i><i style="animation-delay:-.75s"></i><i style="animation-delay:-.55s"></i>
    </div>
    <button class="btn" type="button" onclick="location.reload()">JA FEZ O JOGAR? TENTAR DE NOVO</button>
    <div class="pulse-line" id="hint">VERIFICANDO AUTOMATICAMENTE...</div>
  </div>
  <div class="foot">J.A.R.V.I.S. · <b>MOBILE LINK</b> · VOLTA ASSIM QUE O JOGO FECHAR</div>
</div>
<script>
(function () {
  var hint = document.getElementById('hint');
  var tries = 0;
  function check() {
    tries++;
    fetch('/health', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (j) {
      if (j && j.standby === false) { location.reload(); return; }
      if (hint) hint.textContent = 'AINDA EM MODO GAMER · VERIFICANDO DE NOVO (' + tries + ')';
    }).catch(function () {
      // servidor de espera saiu: o Jarvis provavelmente ja esta voltando
      location.reload();
    });
  }
  setInterval(check, 3500);
  setInterval(function () { location.reload(); }, 15000);
})();
</script>
</body>
</html>
"""


async def _index(request):
    return web.Response(text=PAGE, content_type="text/html", charset="utf-8",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "Referrer-Policy": "no-referrer"})


async def _health(request):
    return web.json_response({"ok": True, "standby": True, "mode": "game", "clients": 0})


async def _busy(request):
    return web.json_response({"ok": False, "standby": True, "error": "game_mode"}, status=503)


def _make_app():
    app = web.Application()
    app.router.add_get("/", _index)
    app.router.add_get("/login", _index)
    app.router.add_get("/health", _health)
    app.router.add_get("/ws", _busy)
    app.router.add_post("/login", _busy)
    app.router.add_post("/logout", _busy)
    return app


async def _serve():
    app = _make_app()
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    started = False
    for _ in range(50):
        site = web.TCPSite(runner, "127.0.0.1", PORT)
        try:
            await site.start()
            started = True
            break
        except OSError:
            await asyncio.sleep(0.4)
    if not started:
        await runner.cleanup()
        return
    try:
        while True:
            await asyncio.sleep(1.0)
    finally:
        try:
            await runner.cleanup()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        pass
