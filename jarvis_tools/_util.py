# -*- coding: utf-8 -*-
"""Utilidades e registro das ferramentas (contrato {ok, detail, evidence})."""

_TOOLS = {}


def ok(detail, evidence=None):
    return {"ok": True, "detail": str(detail), "evidence": evidence}


def fail(detail, evidence=None):
    return {"ok": False, "detail": str(detail), "evidence": evidence}


def register(name, schema, description):
    def deco(fn):
        _TOOLS[name] = {"schema": schema, "description": description, "fn": fn}
        return fn
    return deco


def get_tools():
    return _TOOLS


def call_tool(name, args):
    """Chama a ferramenta pelo nome. Retorna o contrato, ou um erro padrao."""
    t = _TOOLS.get(name)
    if not t:
        return fail("Ferramenta desconhecida: %s" % name)
    args = args or {}
    try:
        return t["fn"](**args)
    except TypeError as e:
        return fail("Parametro invalido para %s: %s" % (name, e))
    except Exception as e:  # noqa: BLE001
        return fail("Erro ao executar %s: %s" % (name, e))


def list_schema():
    """Lista de ferramentas no formato do protocolo MCP (tools/list)."""
    out = []
    for name, t in _TOOLS.items():
        out.append({
            "name": name,
            "description": t["description"],
            "inputSchema": t["schema"],
        })
    return out
