# -*- coding: utf-8 -*-
import datetime
import json
import os
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
ARQUIVO = os.path.join(BASE, "lembretes_horarios.json")
JARVIS_SCRIPT = os.path.join(BASE, "jarvis-v3.py")


def _carregar():
    if not os.path.exists(ARQUIVO):
        exemplo = [
            {
                "id": "exemplo_1",
                "hora": "08:00",
                "mensagem": "Bom dia, chefe! Hora de revisar suas tarefas de hoje.",
                "ativo": False,
            }
        ]
        with open(ARQUIVO, "w", encoding="utf-8") as f:
            json.dump(exemplo, f, ensure_ascii=False, indent=2)
        return exemplo
    try:
        with open(ARQUIVO, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _falar(texto):
    try:
        py = os.path.join(BASE, ".venv", "Scripts", "python.exe")
        if not os.path.exists(py):
            py = sys.executable
        subprocess.Popen(
            [py, JARVIS_SCRIPT, "--say", texto],
            cwd=BASE,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as e:
        print("Erro ao chamar Jarvis --say:", e)


def main():
    print("Agendador de lembretes ativo. Editavel em:", ARQUIVO)
    disparados_hoje = set()
    ultimo_dia = datetime.date.today()

    while True:
        agora = datetime.datetime.now()
        if agora.date() != ultimo_dia:
            disparados_hoje.clear()
            ultimo_dia = agora.date()

        hora_atual = agora.strftime("%H:%M")
        lembretes = _carregar()
        for item in lembretes:
            if not item.get("ativo", True):
                continue
            lid = item.get("id") or f"{item.get('hora')}_{item.get('mensagem')}"
            if item.get("hora") == hora_atual and lid not in disparados_hoje:
                msg = str(item.get("mensagem") or "").strip()
                if msg:
                    print(f"[{hora_atual}] Disparando lembrete: {msg}")
                    _falar(msg)
                disparados_hoje.add(lid)

        time.sleep(20)


if __name__ == "__main__":
    main()
