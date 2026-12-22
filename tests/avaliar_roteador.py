# -*- coding: utf-8 -*-
"""Mede o roteador local (llm_route) contra tests/testes_pt_br.jsonl.

Uso: python tests/avaliar_roteador.py [--model qwen2.5:7b]
Nao executa acoes: so compara a acao escolhida com a esperada.
"""
import json
import os
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

# mapa: ferramenta esperada (contrato) -> acao do roteador atual (ROUTER_SYSTEM)
MAP = {
    "spotify_play": {"tocar", "spotify"},
    "media_control": {"pausar", "proxima", "anterior", "tocar"},
    "set_volume": {"volume"},
    "open_app": {"abrir_app"},
    "close_app": {"fechar_app"},
    "web_search": {"pesquisar"},
    "read_screen": {"ver_tela", "clicar_tela"},
    "system_status": set(),
    "get_weather": set(),
    "set_timer": set(),
    "add_reminder": set(),
    "take_note": set(),
    "search_notes": set(),
    "none": {"responder", None},
    "perguntar": {"perguntar"},
    "confirmar": set(),
}


def main():
    import jarvis as J
    if "--model" in sys.argv:
        J.CFG["local_llm_model"] = sys.argv[sys.argv.index("--model") + 1]
    casos = [json.loads(l) for l in open(os.path.join(HERE, "testes_pt_br.jsonl"), encoding="utf-8") if l.strip()]
    por_cat = defaultdict(lambda: [0, 0])
    acertos = 0
    lat = []
    for c in casos:
        t0 = time.time()
        try:
            act = J.llm_route(c["fala"]) or {}
        except Exception as e:
            act = {"acao": "erro", "erro": str(e)}
        lat.append(time.time() - t0)
        esperado = c["esperado"]["ferramenta"]
        obtido = act.get("acao")
        if obtido == "ferramenta":
            obtido = act.get("nome")
            ok = obtido == esperado
        else:
            ok = obtido in MAP.get(esperado, set()) if esperado in MAP else False
        if esperado == "confirmar":
            ok = False  # confirmacao ainda nao existe no roteador
        acertos += ok
        por_cat[c["categoria"]][0] += ok
        por_cat[c["categoria"]][1] += 1
        print("%s %3d %-28s esperado=%-14s obtido=%s" % ("OK " if ok else "ERR", c["id"], c["fala"][:28], esperado, obtido))
    print("\nTOTAL: %d/%d (%.0f%%)  latencia media %.2fs" % (acertos, len(casos), 100.0 * acertos / len(casos), sum(lat) / len(lat)))
    for cat, (a, n) in sorted(por_cat.items()):
        print("  %-24s %d/%d" % (cat, a, n))


if __name__ == "__main__":
    main()
