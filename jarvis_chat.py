# -*- coding: utf-8 -*-
"""Chat com o Jarvis pelo CMD / terminal, usando a instancia que ja esta rodando.

Uso:
    chat_jarvis.bat                  -> chat interativo
    chat_jarvis.bat "que horas sao"  -> pergunta unica e sai

Durante uma tarefa longa, Ctrl+C cancela a tarefa (nao encerra o Jarvis).
"""
import json
import os
import socket
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
CHAT_DIR = os.path.join(BASE, "tmp", "chat")
CTRL_PORT = 50508
os.makedirs(CHAT_DIR, exist_ok=True)


def _udp(msg):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(1.0)
    try:
        s.sendto(json.dumps(msg).encode("utf-8"), ("127.0.0.1", CTRL_PORT))
    finally:
        s.close()


def jarvis_online():
    """Ping via UDP 50508 para saber se o Jarvis esta rodando."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(1.5)
    port = s.getsockname()[1]
    try:
        _udp({"t": "ping", "reply": port})
        s.recvfrom(256)
        return True
    except Exception:
        return False
    finally:
        s.close()


def ask(text, one_shot=False):
    cid = "%d_%d" % (time.time_ns(), os.getpid())
    req = os.path.join(CHAT_DIR, "req_%s.json" % cid)
    res = os.path.join(CHAT_DIR, "res_%s.json" % cid)
    tmp = req + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"id": cid, "text": text}, f, ensure_ascii=False)
    os.replace(tmp, req)

    shown = 0
    try:
        while True:
            if os.path.exists(res):
                try:
                    with open(res, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except Exception:
                    data = None
                if data is not None:
                    lines = [str(x).strip() for x in (data.get("lines") or []) if str(x).strip()]
                    for line in lines[shown:]:
                        print("Jarvis: %s" % line, flush=True)
                    shown = len(lines)
                    if data.get("done"):
                        return
            time.sleep(0.15)
    except KeyboardInterrupt:
        _udp({"t": "stop"})
        print("\n[Cancelado pelo terminal]", flush=True)
        # da um tempo para o Jarvis finalizar a resposta de cancelamento
        end = time.time() + 3.0
        while time.time() < end:
            if os.path.exists(res):
                try:
                    with open(res, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    lines = [str(x).strip() for x in (data.get("lines") or []) if str(x).strip()]
                    for line in lines[shown:]:
                        print("Jarvis: %s" % line, flush=True)
                    if data.get("done"):
                        return
                except Exception:
                    pass
            time.sleep(0.15)
    finally:
        try:
            os.remove(res)
        except Exception:
            pass


def main():
    args = [a for a in sys.argv[1:] if a.strip()]
    if not jarvis_online():
        print("Jarvis nao esta respondendo. Rode start_jarvis.bat antes de usar o chat.", file=sys.stderr)
        return 1
    if args:
        ask(" ".join(args), one_shot=True)
        return 0

    print("=" * 64)
    print("  JARVIS - CHAT NO TERMINAL")
    print("  Digite 'sair' para encerrar | 'cancelar' para parar uma tarefa")
    print("  Ctrl+C durante uma tarefa tambem cancela (nao fecha o Jarvis)")
    print("=" * 64)
    while True:
        try:
            text = input("\nVoce> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nAte logo, chefe!")
            return 0
        if not text:
            continue
        if text.lower() in ("sair", "exit", "quit", "tchau"):
            print("Ate logo, chefe!")
            return 0
        ask(text)


if __name__ == "__main__":
    raise SystemExit(main())
