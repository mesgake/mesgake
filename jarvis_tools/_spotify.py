# -*- coding: utf-8 -*-
"""Spotify via Web API (OAuth PKCE), guardando tokens fora do repositorio.

Client ID e tokens ficam em %APPDATA%\\Jarvis\\spotify.json (nunca no git).
"""
import base64
import hashlib
import json
import os
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

from ._util import ok, fail, register

REDIRECT_URI = "http://127.0.0.1:8888/callback"
REDIRECT_PORT = 8888
SCOPES = "user-modify-playback-state user-read-playback-state user-read-currently-playing"
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API_URL = "https://api.spotify.com/v1"

try:
    import requests
except Exception:  # pragma: no cover
    requests = None


def _cfg_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "Jarvis")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "spotify.json")


def _load_cfg():
    try:
        with open(_cfg_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cfg(cfg):
    try:
        with open(_cfg_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception as e:
        raise RuntimeError("nao consegui salvar o token: %s" % e)


def _client_id():
    cid = os.environ.get("SPOTIFY_CLIENT_ID") or _load_cfg().get("client_id")
    return cid


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _pkce():
    verifier = secrets.token_urlsafe(64)
    challenge = _b64url(hashlib.sha256(verifier.encode("utf-8")).digest())
    return verifier, challenge


class _CallbackHandler(BaseHTTPRequestHandler):
    code = None
    error = None

    def do_GET(self):
        if self.path.startswith("/callback"):
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            import urllib.parse
            params = urllib.parse.parse_qs(q)
            _CallbackHandler.code = params.get("code", [None])[0]
            _CallbackHandler.error = params.get("error", [None])[0]
            body = b"<html><body><h3>Jarvis conectado ao Spotify!</h3><p>Pode fechar esta aba.</p></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a):
        pass


def _login():
    if requests is None:
        raise RuntimeError("biblioteca requests indisponivel")
    cid = _client_id()
    if not cid:
        raise RuntimeError("Client ID do Spotify nao configurado")
    _CallbackHandler.code = None
    _CallbackHandler.error = None
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(16)
    params = {
        "client_id": cid,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
        "state": state,
    }
    import urllib.parse
    url = AUTH_URL + "?" + urllib.parse.urlencode(params)
    srv = HTTPServer(("127.0.0.1", REDIRECT_PORT), _CallbackHandler)
    th = threading.Thread(target=srv.handle_request, daemon=True)
    th.start()
    webbrowser.open(url)
    deadline = time.time() + 180
    while _CallbackHandler.code is None and _CallbackHandler.error is None and time.time() < deadline:
        time.sleep(0.2)
    srv.server_close()
    if _CallbackHandler.error:
        raise RuntimeError("autorizacao negada: %s" % _CallbackHandler.error)
    if not _CallbackHandler.code:
        raise RuntimeError("tempo esgotado esperando o login no navegador")
    data = {
        "grant_type": "authorization_code",
        "code": _CallbackHandler.code,
        "redirect_uri": REDIRECT_URI,
        "client_id": cid,
        "code_verifier": verifier,
    }
    r = requests.post(TOKEN_URL, data=data, timeout=30)
    if r.status_code != 200:
        raise RuntimeError("erro ao trocar o codigo (%d): %s" % (r.status_code, r.text[:200]))
    tok = r.json()
    _store_tokens(tok)


def _store_tokens(tok):
    cfg = _load_cfg()
    cfg["access_token"] = tok.get("access_token")
    cfg["refresh_token"] = tok.get("refresh_token", cfg.get("refresh_token"))
    cfg["expires_at"] = time.time() + float(tok.get("expires_in", 3600)) - 30
    _save_cfg(cfg)


def _token():
    """Devolve um access_token valido, renovando se preciso; se nao houver, faz login."""
    cfg = _load_cfg()
    if cfg.get("access_token") and cfg.get("expires_at", 0) > time.time():
        return cfg["access_token"]
    if cfg.get("refresh_token"):
        cid = _client_id()
        try:
            r = requests.post(TOKEN_URL, data={
                "grant_type": "refresh_token",
                "refresh_token": cfg["refresh_token"],
                "client_id": cid,
            }, timeout=30)
            if r.status_code == 200:
                _store_tokens(r.json())
                return _load_cfg()["access_token"]
        except Exception:
            pass
    _login()
    return _load_cfg().get("access_token")


def _headers():
    return {"Authorization": "Bearer %s" % _token()}


def _search_best(query, type_):
    r = requests.get(API_URL + "/search",
                     headers=_headers(),
                     params={"q": query, "type": type_, "limit": 10},
                     timeout=30)
    if r.status_code != 200:
        raise RuntimeError("busca falhou (%d)" % r.status_code)
    j = r.json()
    key = type_ + "s"
    items = (j.get(key) or {}).get("items") or []
    # primeiro resultado (relevancia do Spotify, respeita o gosto regional do usuario)
    return items[0] if items else None


def _ensure_device():
    r = requests.get(API_URL + "/me/player/devices", headers=_headers(), timeout=30)
    if r.status_code != 200:
        return None
    devs = r.json().get("devices") or []
    active = next((d for d in devs if d.get("is_active")), None)
    return active or (devs[0] if devs else None)


def _play(body, device_id=None):
    url = API_URL + "/me/player/play"
    if device_id:
        url += "?device_id=%s" % device_id
    r = requests.put(url, headers=_headers(), json=body, timeout=30)
    if r.status_code in (200, 204):
        return True
    if r.status_code == 404:
        raise RuntimeError("nenhum dispositivo ativo; abra o Spotify no PC")
    raise RuntimeError("nao consegui tocar (%d)" % r.status_code)


def _currently_playing():
    r = requests.get(API_URL + "/me/player/currently-playing", headers=_headers(), timeout=30)
    if r.status_code != 200 or not r.content:
        return None
    try:
        j = r.json()
    except Exception:
        return None
    item = j.get("item") or {}
    return {
        "track": item.get("name"),
        "artists": ", ".join(a.get("name", "") for a in item.get("artists") or []),
        "is_playing": bool(j.get("is_playing")),
    }


@register("spotify_play", {
    "type": "object",
    "properties": {
        "query": {"type": "string"},
        "kind": {"type": "string", "enum": ["track", "artist", "album", "playlist", "liked", "auto"]},
    },
}, "Toca uma musica, artista, album, playlist ou as curtidas no Spotify. Use para 'toca Radioactive', 'toca Creep do Radiohead', 'toca minhas curtidas'.")
def spotify_play(query=None, kind="auto"):
    if requests is None:
        return fail("Spotify indisponivel (biblioteca requests ausente).")
    try:
        kind = kind or "auto"
        dev = _ensure_device()
        if dev is None:
            # tenta abrir o app e espera o dispositivo aparecer
            try:
                import pc_control as pc
                pc.launch_app("spotify")
            except Exception:
                pass
            for _ in range(20):
                time.sleep(0.5)
                dev = _ensure_device()
                if dev:
                    break
        if dev is None:
            return fail("Nao encontrei nenhum dispositivo do Spotify. Abra o Spotify no PC, chefe.")

        if kind == "liked":
            r = requests.get(API_URL + "/me/tracks", headers=_headers(),
                             params={"limit": 50}, timeout=30)
            if r.status_code != 200:
                return fail("Nao consegui ler as curtidas (%d)." % r.status_code)
            uris = [it["track"]["uri"] for it in r.json().get("items") or [] if it.get("track", {}).get("uri")]
            if not uris:
                return fail("Voce ainda nao tem musicas curtidas, chefe.")
            _play({"uris": uris}, dev.get("id"))
            return ok("Tocando as musicas curtidas, chefe.", {"count": len(uris)})

        type_ = {"track": "track", "artist": "artist", "album": "album", "playlist": "playlist",
                 "auto": "track"}.get(kind, "track")
        item = _search_best(query, type_)
        if item is None:
            return fail("Nao encontrei %s no Spotify, chefe." % (query or "isso"), {"query": query})

        if type_ == "track":
            body = {"uris": [item["uri"]]}
        else:
            body = {"context_uri": item["uri"]}
        _play(body, dev.get("id"))

        # confirma de verdade
        time.sleep(1.5)
        now = _currently_playing()
        if now:
            if not now.get("is_playing"):
                _play(body, dev.get("id"))
                time.sleep(1.0)
                now = _currently_playing()
            return ok("Tocando %s, chefe." % (now.get("track") or (query or "a musica")),
                      {"track": now.get("track"), "artists": now.get("artists"), "is_playing": now.get("is_playing")})
        return ok("Mandei tocar %s, chefe." % (item.get("name") or query),
                  {"item": item.get("name"), "uri": item.get("uri")})
    except Exception as e:
        return fail("Spotify: %s" % e)
