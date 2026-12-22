# -*- coding: utf-8 -*-
"""Servidor MCP (stdio) que expoe as ferramentas do jarvis_tools ao OpenCode.

Protocolo MCP legado (JSON-RPC 2.0, uma mensagem por linha no stdio).
Metodos implementados: initialize, notifications/initialized, tools/list, tools/call, ping.
"""
import contextlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# stdout e o canal JSON-RPC do MCP: sempre UTF-8 (evita UnicodeEncodeError no cp1252)
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import jarvis_tools as jt  # noqa: E402

SERVER_NAME = "jarvis_tools"
SERVER_VERSION = "0.1.0"


def _send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _error(req_id, code, message):
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _handle(msg):
    method = msg.get("method")
    req_id = msg.get("id")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2025-11-25",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }

    if method == "notifications/initialized":
        return None  # notificacao: nao responde

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": jt.list_schema()},
        }

    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        # bibliotecas (ex.: RapidOCR) podem imprimir logs; nunca no stdout do protocolo
        with contextlib.redirect_stdout(sys.stderr):
            res = jt.call_tool(name, args)
        is_error = not res.get("ok", False)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
                "isError": is_error,
            },
        }

    return _error(req_id, -32601, "Metodo nao suportado: %s" % method)


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        out = _handle(msg)
        if out is not None:
            _send(out)


if __name__ == "__main__":
    main()
