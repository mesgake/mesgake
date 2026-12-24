# -*- coding: utf-8 -*-
"""Linha direta do Jarvis pelo navegador do celular.

- Servidor local (aiohttp) em 127.0.0.1:<porta>, com pagina phone.html e WebSocket /ws.
- Cloudflare Tunnel (cloudflared.exe portatil em tools\\cloudflared) para dar HTTPS gratis
  sem abrir porta no roteador; o link sai em tmp\\phone_url.txt e o QR em tmp\\phone_qr.png.
- Sem cloudflared, sobe apenas local (para teste no proprio PC).
- O audio TTS do Jarvis e desviado para o celular por play_media quando ha chamada ativa.
"""
import asyncio
import atexit
import base64
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
TMP = os.path.join(BASE, "tmp")
LOGS = os.path.join(BASE, "logs")
TOKEN_FILE = os.path.join(TMP, "phone_token.txt")
URL_FILE = os.path.join(TMP, "phone_url.txt")
LOCAL_URL_FILE = os.path.join(TMP, "phone_url_local.txt")
QR_FILE = os.path.join(TMP, "phone_qr.png")
LOG_FILE = os.path.join(LOGS, "phone.log")
CLOUDFLARED_EXE = os.path.join(BASE, "tools", "cloudflared", "cloudflared.exe")
CLOUDFLARED_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"


def _log(msg):
    try:
        os.makedirs(LOGS, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _read_token():
    os.makedirs(TMP, exist_ok=True)
    try:
        tok = open(TOKEN_FILE, "r", encoding="utf-8").read().strip()
        if len(tok) >= 16:
            return tok
    except Exception:
        pass
    tok = secrets.token_urlsafe(18)
    try:
        open(TOKEN_FILE, "w", encoding="utf-8").write(tok)
    except Exception:
        pass
    return tok


def _make_qr(url):
    try:
        import qrcode
        qr = qrcode.QRCode(box_size=9, border=3)
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        img.save(QR_FILE)
        return True
    except Exception as e:
        _log("QR falhou: %s" % e)
        return False


def _kill_old_cloudflared():
    try:
        subprocess.run(["taskkill", "/F", "/IM", "cloudflared.exe"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=8)
    except Exception:
        pass


def _ensure_cloudflared():
    if os.path.exists(CLOUDFLARED_EXE) and os.path.getsize(CLOUDFLARED_EXE) > 5_000_000:
        return CLOUDFLARED_EXE
    os.makedirs(os.path.dirname(CLOUDFLARED_EXE), exist_ok=True)
    part = CLOUDFLARED_EXE + ".part"
    try:
        _log("baixando cloudflared (uso unico, ~55 MB)...")
        req = urllib.request.Request(CLOUDFLARED_URL, headers={"User-Agent": "Jarvis/2.0"})
        with urllib.request.urlopen(req, timeout=90) as r, open(part, "wb") as f:
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
        os.replace(part, CLOUDFLARED_EXE)
        _log("cloudflared baixado")
        return CLOUDFLARED_EXE
    except Exception as e:
        _log("download do cloudflared falhou: %s" % e)
        try:
            if os.path.exists(part):
                os.remove(part)
        except Exception:
            pass
        return None


def _start_cloudflared(port, token, stop_evt):
    exe = _ensure_cloudflared()
    if not exe:
        _log("seguindo sem tunel publico (so local)")
        return None
    _kill_old_cloudflared()
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(
            [exe, "tunnel", "--url", "http://127.0.0.1:%d" % port, "--no-autoupdate"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=flags)
    except Exception as e:
        _log("nao consegui iniciar cloudflared: %s" % e)
        return None

    def _reader():
        found = None
        try:
            for line in proc.stdout:
                if stop_evt.is_set():
                    break
                if not found:
                    m = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", line or "")
                    if m:
                        found = m.group(0)
                        # o DNS do host *.trycloudflare.com leva alguns segundos para propagar; espera antes de mostrar o QR
                        for _ in range(10):
                            if stop_evt.is_set():
                                break
                            time.sleep(0.25)
                        if stop_evt.is_set():
                            break
                        full = found + "/?k=" + token
                        try:
                            with open(URL_FILE, "w", encoding="utf-8") as f:
                                f.write(full)
                        except Exception:
                            pass
                        _make_qr(full)
                        _log("link publico pronto: " + full)
                elif re.search(r"\bERR\b|error|failed", line or "", re.I):
                    _log("cloudflared: " + (line or "").strip()[:200])
        except Exception as e:
            _log("leitor cloudflared: %s" % e)
        _log("cloudflared encerrou (codigo=%s)" % proc.poll())

    threading.Thread(target=_reader, daemon=True, name="cloudflared-log").start()
    return proc


class PhoneServer:
    def __init__(self):
        self.port = 8765
        self.token = ""
        self.clients = {}          # cid -> (ws, asyncio.Queue, loop)
        self._lock = threading.Lock()
        self._proc_locks = {}
        self.loop = None
        self.tunnel_proc = None
        self.stop_evt = threading.Event()
        self.ready = threading.Event()
        self.transcribe_cb = None
        self.command_cb = None
        self.on_call_start = None
        self.on_call_end = None
        self._audio_seq = 0
        self._closed = threading.Event()

    # ------------------------------------------------------------ ciclo de vida
    def start(self, port=8765, cloudflare=True, transcribe_cb=None, command_cb=None,
              on_call_start=None, on_call_end=None):
        os.makedirs(TMP, exist_ok=True)
        for p in (URL_FILE, LOCAL_URL_FILE):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass
        self.port = int(port or 8765)
        self.token = _read_token()
        self.transcribe_cb = transcribe_cb
        self.command_cb = command_cb
        self.on_call_start = on_call_start
        self.on_call_end = on_call_end
        threading.Thread(target=self._run_loop, daemon=True, name="phone-server").start()
        self.ready.wait(4.0)
        local = "http://127.0.0.1:%d/?k=%s" % (self.port, self.token)
        try:
            open(LOCAL_URL_FILE, "w", encoding="utf-8").write(local)
        except Exception:
            pass
        if cloudflare:
            self.tunnel_proc = _start_cloudflared(self.port, self.token, self.stop_evt)
        atexit.register(self.stop)
        return self

    def stop(self):
        if self._closed.is_set():
            return
        self._closed.set()
        self.stop_evt.set()
        try:
            if self.tunnel_proc is not None:
                self.tunnel_proc.terminate()
        except Exception:
            pass
        try:
            if self.loop is not None and self.loop.is_running():
                self.loop.call_soon_threadsafe(self.loop.stop)
        except Exception:
            pass
        _log("servidor do telefone parado")

    def _run_loop(self):
        try:
            asyncio.set_event_loop(asyncio.new_event_loop())
            self.loop = asyncio.get_event_loop()
            self.loop.run_until_complete(self._serve())
        except Exception as e:
            if not self.stop_evt.is_set():
                _log("servidor do telefone falhou: %s" % e)

    async def _serve(self):
        from aiohttp import web
        app = web.Application()
        app.router.add_get("/", self._index)
        app.router.add_get("/health", self._health)
        app.router.add_get("/ws", self._ws)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", self.port)
        await site.start()
        self.ready.set()
        _log("servidor local em 127.0.0.1:%d" % self.port)
        try:
            while not self.stop_evt.is_set():
                await asyncio.sleep(0.5)
        finally:
            try:
                await runner.cleanup()
            except Exception:
                pass

    async def _index(self, request):
        from aiohttp import web
        try:
            with open(os.path.join(BASE, "phone.html"), "r", encoding="utf-8") as f:
                html = f.read()
        except Exception as e:
            return web.Response(status=500, text="phone.html indisponivel: %s" % e)
        return web.Response(text=html, content_type="text/html", charset="utf-8",
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    async def _health(self, request):
        from aiohttp import web
        return web.json_response({"ok": True, "clients": len(self.clients), "port": self.port})

    # ------------------------------------------------------------ websocket
    async def _ws(self, request):
        from aiohttp import web, WSMsgType
        tok = str(request.query.get("k") or "")
        if not self.token or not hmac.compare_digest(tok, self.token):
            return web.Response(status=403, text="Link invalido. Use o QR/link atual do Jarvis.")
        ws = web.WebSocketResponse(max_msg_size=8 * 1024 * 1024, heartbeat=25)
        await ws.prepare(request)
        cid = secrets.token_hex(4)
        q = asyncio.Queue()
        loop = asyncio.get_running_loop()
        with self._lock:
            self.clients[cid] = (ws, q, loop)
            first = (len(self.clients) == 1)
        if first:
            self._trigger(self.on_call_start)
        _log("celular conectado (%d cliente(s))" % len(self.clients))

        async def sender():
            try:
                while True:
                    kind, data = await q.get()
                    if kind == "bin":
                        await ws.send_bytes(data)
                    elif kind == "json":
                        await ws.send_str(json.dumps(data, ensure_ascii=False))
                    elif kind == "close":
                        break
            except Exception:
                pass

        stask = asyncio.create_task(sender())
        self._send_json(cid, {"type": "status", "text": "Conectado. Segure o botao para falar."})
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except Exception:
                        continue
                    if data.get("type") == "audio":
                        asyncio.create_task(self._handle_audio(cid, str(data.get("data") or "")))
                elif msg.type == WSMsgType.ERROR:
                    break
        except Exception as e:
            _log("ws erro: %s" % e)
        finally:
            with self._lock:
                self.clients.pop(cid, None)
                last = (len(self.clients) == 0)
            stask.cancel()
            self._proc_locks.pop(cid, None)
            if last:
                self._trigger(self.on_call_end)
                _log("celular desconectado (chamada encerrada)")
            try:
                await ws.close()
            except Exception:
                pass
        return ws

    def _trigger(self, fn):
        if fn is None:
            return
        try:
            fn()
        except Exception as e:
            _log("callback telefone falhou: %s" % e)

    async def _handle_audio(self, cid, b64):
        lock = self._proc_locks.setdefault(cid, asyncio.Lock())
        async with lock:
            with self._lock:
                present = cid in self.clients
            if not present:
                return
            try:
                pcm = base64.b64decode(b64, validate=True)
            except Exception:
                self._send_json(cid, {"type": "error", "text": "Audio invalido."})
                return
            if len(pcm) < 2 * 16000 * 0.3:
                self._send_json(cid, {"type": "error", "text": "Muito curto. Segure para falar e tente de novo."})
                return
            if len(pcm) > 2 * 16000 * 30:
                self._send_json(cid, {"type": "error", "text": "Audio muito longo (maximo 30 segundos)."})
                return
            self._send_json(cid, {"type": "status", "text": "Transcrevendo..."})
            text = ""
            try:
                if self.transcribe_cb is not None:
                    text = await asyncio.to_thread(self.transcribe_cb, pcm)
            except Exception as e:
                _log("transcricao telefone falhou: %s" % e)
            text = (text or "").strip()
            if not text:
                self._send_json(cid, {"type": "status", "text": "Nao entendi."})
                self._send_json(cid, {"type": "error", "text": "Nao entendi. Segure para falar e tente de novo."})
                return
            _log("telefone disse: %s" % text[:180])
            self._send_json(cid, {"type": "you_said", "text": text})
            self._send_json(cid, {"type": "status", "text": "Pensando..."})
            seq0 = self._audio_seq
            result = None
            try:
                if self.command_cb is not None:
                    result = await asyncio.to_thread(self.command_cb, text)
            except Exception as e:
                _log("comando telefone falhou: %s" % e)
                self._send_json(cid, {"type": "error", "text": "Tive um erro ao executar isso."})
                return
            # se nada foi falado e nao ha tarefa assincrona pendente, destrava o botao do celular
            if self._audio_seq == seq0 and result != "pending":
                self._send_json(cid, {"type": "status", "text": "Feito. Pode falar de novo."})
                self._send_json(cid, {"type": "done"})

    # ------------------------------------------------------------ envio thread-safe
    def _send_json(self, cid, obj):
        with self._lock:
            ent = self.clients.get(cid)
        if not ent:
            return
        _ws, q, loop = ent
        try:
            loop.call_soon_threadsafe(q.put_nowait, ("json", obj))
        except Exception:
            pass

    def broadcast_bytes(self, data):
        self._audio_seq += 1
        with self._lock:
            targets = [(q, loop) for (_ws, q, loop) in self.clients.values()]
        for q, loop in targets:
            try:
                loop.call_soon_threadsafe(q.put_nowait, ("bin", data))
            except Exception:
                pass
        return bool(targets)


_SERVER = None
_SERVER_LOCK = threading.Lock()


def start_phone_server(port=8765, cloudflare=True, transcribe_cb=None, command_cb=None,
                       on_call_start=None, on_call_end=None):
    global _SERVER
    with _SERVER_LOCK:
        if _SERVER is not None:
            return _SERVER
        srv = PhoneServer()
        srv.start(port=port, cloudflare=cloudflare, transcribe_cb=transcribe_cb, command_cb=command_cb,
                  on_call_start=on_call_start, on_call_end=on_call_end)
        _SERVER = srv
        return srv


def remote_call_active():
    s = _SERVER
    if s is None:
        return False
    with s._lock:
        return bool(s.clients)


def remote_play_file(path):
    """Manda um arquivo de audio (TTS do Jarvis) para o celular e espera a duracao dele."""
    s = _SERVER
    if s is None or not remote_call_active():
        return False
    try:
        with open(path, "rb") as f:
            data = f.read()
        if not data:
            return False
        dur = 0.0
        try:
            import soundfile as sf
            info = sf.info(path)
            dur = float(info.frames) / float(info.samplerate or 1)
        except Exception:
            dur = 0.0
        if not s.broadcast_bytes(data):
            return False
        if dur > 0:
            time.sleep(min(dur, 90.0))
        time.sleep(0.12)
        return True
    except Exception as e:
        _log("remote_play_file falhou: %s" % e)
        return False


if __name__ == "__main__":
    # teste rapido: sobe o servidor local com callbacks de eco e mostra o link
    def _tr(pcm):
        return "teste"
    def _cmd(text):
        return None
    srv = start_phone_server(port=8765, cloudflare=("--cloudflare" in sys.argv), transcribe_cb=_tr, command_cb=_cmd)
    print("local:", "http://127.0.0.1:%d/?k=%s" % (srv.port, srv.token))
    print("url file:", URL_FILE)
    while True:
        time.sleep(2)
