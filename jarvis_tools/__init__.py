# -*- coding: utf-8 -*-
"""jarvis_tools: pacote unico de habilidades do Jarvis.

Cada habilidade e uma funcao que devolve o contrato:
    {"ok": bool, "detail": str, "evidence": <qualquer coisa>}

Regra de ouro: `ok` so pode ser True quando a acao foi executada E ha evidencia.
Ferramentas ainda nao implementadas devolvem `ok: False` com um `detail` honesto.
"""
import os
import sys

# Garante que pc_control / screen_ocr (na pasta do projeto) sejam importaveis
# mesmo quando o pacote roda num processo separado (ex.: servidor MCP).
_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

from ._util import ok, fail, get_tools, register, call_tool, list_schema  # noqa: E402,F401

# Popula o registro importando as ferramentas de cada modulo.
from . import _pc as _pc_mod  # noqa: E402,F401
from . import _screen as _screen_mod  # noqa: E402,F401
from . import _spotify as _spotify_mod  # noqa: E402,F401
from . import _personal as _personal_mod  # noqa: E402,F401
from . import _media as _media_mod  # noqa: E402,F401
from . import _messages as _messages_mod  # noqa: E402,F401
from . import _steam as _steam_mod  # noqa: E402,F401
from ._personal import set_notifier  # noqa: E402,F401
from . import _stubs as _stubs_mod  # noqa: E402,F401

TOOLS = get_tools()

__all__ = ["ok", "fail", "TOOLS", "call_tool", "register"]
