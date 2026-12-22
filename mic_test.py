"""Teste de microfones do Jarvis.

Mostra em tempo real o volume captado por cada microfone de entrada.
Fale normalmente ("Jarvis, que horas sao?") durante o teste e veja qual
barra se mexe. No final, os indices recomendados sao listados.

Uso:  .venv\\Scripts\\python.exe mic_test.py [segundos]
"""
import sys
import time
import threading
import numpy as np
import sounddevice as sd

DUR = float(sys.argv[1]) if len(sys.argv) > 1 else 15.0
SR = 16000
BLOCK = 1280


def main():
    devs = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and "Mapeador" not in d["name"] and "Sound Mapper" not in d["name"]:
            devs.append((i, d["name"]))
    streams = {}
    levels = {}
    peaks = {}
    lock = threading.Lock()

    def make_cb(idx):
        def cb(indata, frames, t, status):
            x = np.frombuffer(bytes(indata), dtype=np.int16).astype(np.float32)
            rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
            with lock:
                levels[idx] = levels.get(idx, 0.0) * 0.6 + rms * 0.4
                if rms > peaks.get(idx, 0.0):
                    peaks[idx] = rms
        return cb

    for i, name in devs:
        try:
            s = sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=BLOCK,
                               device=i, callback=make_cb(i))
            s.start()
            streams[i] = s
        except Exception as e:
            print("nao abriu [%d] %s: %s" % (i, name, e))

    default_in = sd.default.device[0]
    print("\nFale algo perto do microfone (ex.: 'Jarvis, que horas sao?').")
    print("Teste de %d segundos. '#' = volume captado agora.\n" % DUR)
    t0 = time.time()
    try:
        while time.time() - t0 < DUR:
            time.sleep(0.25)
            lines = []
            with lock:
                for i, name in devs:
                    if i not in streams:
                        continue
                    lv = levels.get(i, 0.0)
                    bars = int(min(40, lv / 40.0))
                    mark = "*" if i == default_in else " "
                    lines.append("%s [%2d] %-34s |%s| %5.0f" % (mark, i, name[:34], "#" * bars + " " * (40 - bars), lv))
            sys.stdout.write("\x1b[H\x1b[2J" + "\n".join(lines) + "\n")
            sys.stdout.flush()
    finally:
        for s in streams.values():
            try:
                s.stop()
                s.close()
            except Exception:
                pass

    print("\n=== Resultado (pico de volume captado) ===")
    ranked = sorted(streams.keys(), key=lambda i: peaks.get(i, 0.0), reverse=True)
    for i in ranked:
        name = dict(devs)[i]
        p = peaks.get(i, 0.0)
        status = "BOM" if p >= 300 else ("baixo" if p >= 120 else "sem som")
        print("[%2d] %-36s pico=%6.0f  %s" % (i, name[:36], p, status))
    if ranked:
        best = ranked[0]
        print("\nMelhor agora: indice %d (%s)" % (best, dict(devs)[best]))
        print("Coloque em config.json:  \"input_device\": %d" % best)


if __name__ == "__main__":
    main()
