# -*- coding: utf-8 -*-
"""Escolhe a caixa de som (saida da voz) e o microfone do Jarvis. Salva no config.json."""
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(BASE, "config.json")


def pick(title, items):
    print("")
    print(" " + title)
    for i, name in enumerate(items, 1):
        print("  %2d - %s" % (i, name))
    print("   0 - manter o atual / padrao do Windows")
    while True:
        raw = input(" Numero: ").strip()
        if raw in ("", "0"):
            return None
        if raw.isdigit() and 1 <= int(raw) <= len(items):
            return items[int(raw) - 1]
        print("  numero invalido")


def list_outputs():
    import pygame
    from pygame._sdl2 import audio as sa
    os.environ.setdefault("SDL_AUDIODRIVER", "wasapi")
    pygame.mixer.init()
    try:
        return list(sa.get_audio_device_names(False))
    finally:
        pygame.mixer.quit()


def list_inputs():
    import sounddevice as sd
    names = []
    for d in sd.query_devices():
        if d["max_input_channels"] > 0 and d["name"] not in names:
            names.append(d["name"])
    return names


def main():
    with open(CFG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    print("=== Escolha de audio do Jarvis ===")
    print(" Atual: saida=%r  microfone=%r" % (cfg.get("output_device"), cfg.get("input_device")))
    try:
        outs = list_outputs()
    except Exception as e:
        print("Nao consegui listar as caixas de som: %s" % e)
        outs = []
    try:
        ins = list_inputs()
    except Exception as e:
        print("Nao consegui listar os microfones: %s" % e)
        ins = []
    changed = False
    if outs:
        out = pick("Qual caixa de som a voz do Jarvis deve usar?", outs)
        if out is not None:
            cfg["output_device"] = out
            changed = True
    if ins:
        mic = pick("Qual microfone o Jarvis deve ouvir?", ins)
        if mic is not None:
            cfg["input_device"] = mic
            changed = True
    if changed:
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=4)
        print("\n Salvo. Reiniciando o Jarvis...")
    else:
        print("\n Nada alterado.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
