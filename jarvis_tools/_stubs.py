# -*- coding: utf-8 -*-
"""Stubs honestos das ferramentas ainda nao implementadas.

Cada stub devolve `ok: False` com um `detail` claro, em vez de fingir.
"""
from ._util import fail, register


@register("web_search", {
    "type": "object",
    "properties": {
        "query": {"type": "string"},
        "summarize": {"type": "boolean"},
    },
    "required": ["query"],
}, "Pesquisa na web e devolve um resumo curto com a fonte. Use para preco, cotacao, noticia, placar, clima atual. Nunca responda esses dados de memoria.")
def web_search(query, summarize=True):
    return fail("Pesquisa na web com resumo ainda nao implementada.")
