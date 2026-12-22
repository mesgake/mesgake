"""Sonda temporaria: mede o volume (RMS) de cada microfone candidato a cada 0,5s."""
import os, sys, time, threading
import numpy as np
import sounddevice as sd

DUR = float(sys.argv[1]) if len(sys.argv) > 1 else 90.0
DEVICES = [1, 2, 3, 4, 5]
SR, BLOCK = 16000, 1280
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "mic_probe.log")

last = {d: 0.0 for d in DEVICES}
peak = {d: 0.0 for d in DEVICES}
lock = threading.Lock()
streams = []

def make_cb(dev):
    def cb(indata, frames, t, status):
        x = np.frombuffer(bytes(indata), dtype=np.int16).astype(np.float32)
        r = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
        with lock:
            last[dev] = r
            if r > peak[dev]:
                peak[dev] = r
    return cb

for d in DEVICES:
    try:
        s = sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=BLOCK, device=d, callback=make_cb(d))
        s.start(); streams.append(s)
    except Exception as e:
        with open(OUT, "a", encoding="utf-8") as f:
            f.write("ERR dev %d: %s\n" % (d, e))

t0 = time.time()
try:
    with open(OUT, "a", encoding="utf-8", errors="replace", buffering=1) as f:
        f.write("=== probe start %s dur %.0fs\n" % (time.strftime("%H:%M:%S"), DUR))
        while time.time() - t0 < DUR:
            time.sleep(0.5)
            with lock:
                parts = ["%d=%3.0f/%3.0f" % (d, last[d], peak[d]) for d in DEVICES]
                for d in DEVICES:
                    peak[d] = 0.0
            f.write("%s t=%5.1f  %s\n" % (time.strftime("%H:%M:%S"), time.time() - t0, "  ".join(parts)))
finally:
    for s in streams:
        try:
            s.stop(); s.close()
        except Exception:
            pass
