# -*- coding: utf-8 -*-
"""Worker isolado do XTTS-v2.

Roda em um processo separado para o torch/CUDA usar apenas as DLLs dele,
sem conflitar com o cuDNN/cuBLAS do faster-whisper (ctranslate2) no processo principal.
Protocolo: linhas JSON na entrada padrao; respostas com o prefixo @@XTTS@@ na saida padrao.
"""
import os
import sys
import json
import time

BASE = os.path.dirname(os.path.abspath(__file__))

# Remove do PATH as DLLs do pacote nvidia (usadas pelo Whisper) para o torch usar as dele.
_parts = []
for _p in os.environ.get("PATH", "").split(os.pathsep):
    _low = _p.lower()
    if "site-packages" in _low and "nvidia" in _low:
        continue
    _parts.append(_p)
os.environ["PATH"] = os.pathsep.join(_parts)
os.environ.setdefault("COQUI_TOS_AGREED", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

PREFIX = "@@XTTS@@"


def boost_audio(samples, drive=1.0, peak_out=0.88):
    """Normaliza o volume e arredonda so os picos (sem saturar o timbre inteiro).

    Antes usava tanh com drive 2.0, que comprimia/distorcia a voz toda e deixava o som
    'estourado' e áspero. Agora o sinal fica linear até 78% do pico e só os picos
    recebem uma curvatura suave, preservando o timbre natural.
    """
    import numpy as np
    x = np.asarray(samples, dtype=np.float32)
    if x.size == 0:
        return x
    x = x - float(np.mean(x))
    peak = float(np.max(np.abs(x))) or 1.0
    x = x / peak
    thr = 0.78
    ax = np.abs(x)
    over = ax > thr
    if over.any():
        span = 1.0 - thr
        y = x.copy()
        y[over] = np.sign(x[over]) * (thr + span * np.tanh((ax[over] - thr) / span))
        x = y
    return (x * peak_out).astype(np.float32)


def emit(obj):
    try:
        sys.stdout.write(PREFIX + " " + json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except Exception:
        pass


def main():
    model = None
    try:
        import torch
        tlib = os.path.join(os.path.dirname(torch.__file__), "lib")
        if os.path.isdir(tlib):
            try:
                os.add_dll_directory(tlib)
            except Exception:
                pass
        import numpy as np
        import soundfile as sf
        from TTS.api import TTS
        device = "cuda" if torch.cuda.is_available() else "cpu"
        t0 = time.time()
        model = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(device)
        emit({"ready": True, "device": device, "load": round(time.time() - t0, 2)})
    except Exception as e:
        emit({"ready": False, "error": "%s: %s" % (type(e).__name__, e)})
        return

    # cache dos latentes de condicionamento da voz de referencia (evita recalcular a cada frase)
    lat_cache = {}

    def _get_latents(ref):
        key = os.path.abspath(ref)
        if key not in lat_cache:
            xt = model.synthesizer.tts_model
            cfg = xt.config
            def cv(name, default):
                try:
                    return cfg[name]
                except Exception:
                    try:
                        return getattr(cfg, name)
                    except Exception:
                        return default
            try:
                voice = xt.clone_voice(
                    key, None, None,
                    gpt_cond_len=cv("gpt_cond_len", 6),
                    gpt_cond_chunk_len=cv("gpt_cond_chunk_len", 6),
                    max_ref_length=cv("max_ref_len", 30),
                    sound_norm_refs=cv("sound_norm_refs", False),
                )
                lat_cache[key] = (voice["gpt_conditioning_latents"], voice["speaker_embedding"])
            except Exception:
                lat_cache[key] = None
        return lat_cache[key]

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        if req.get("cmd") == "quit":
            break
        rid = req.get("id")
        out = req.get("out")
        try:
            t0 = time.time()
            kwargs = {}
            for k, typ in (("temperature", float), ("length_penalty", float),
                           ("repetition_penalty", float), ("top_k", int), ("top_p", float)):
                if req.get(k) is not None:
                    kwargs[k] = typ(req[k])
            text_in = req.get("text", "")
            speed = float(req.get("speed", 1.03))
            ref = req.get("ref")
            lat = _get_latents(ref) if ref else None
            n_chars = max(1, len(text_in.strip()))
            # limite generoso de duracao: pega loop/gagueira rara do XTTS e tenta de novo
            max_dur = max(3.0, 0.16 * n_chars + 1.2)
            base_temp = kwargs.get("temperature", 0.75)
            a = None
            for attempt in range(3):
                temp = base_temp if attempt == 0 else min(0.86, max(0.72, base_temp + 0.06 * attempt))
                if lat is not None:
                    outs = model.synthesizer.tts_model.inference(
                        text=text_in, language=req.get("lang", "pt"),
                        gpt_cond_latent=lat[0], speaker_embedding=lat[1],
                        temperature=temp,
                        length_penalty=kwargs.get("length_penalty", 1.0),
                        repetition_penalty=kwargs.get("repetition_penalty", 10.0),
                        top_k=kwargs.get("top_k", 50), top_p=kwargs.get("top_p", 0.85),
                        speed=speed, enable_text_splitting=False)
                    wav = outs["wav"]
                else:
                    wav = model.tts(text=text_in, speaker_wav=ref,
                                    language=req.get("lang", "pt"), speed=speed, **kwargs)
                cand = np.asarray(wav, dtype=np.float32)
                dur0 = len(cand) / 24000.0
                a = cand
                if 0.2 <= dur0 <= max_dur:
                    break
            a = boost_audio(a)
            sf.write(out, a, 24000)
            emit({"id": rid, "ok": True, "out": out, "sr": 24000,
                  "dur": round(len(a) / 24000.0, 2), "gen": round(time.time() - t0, 2)})
        except Exception as e:
            emit({"id": rid, "ok": False, "error": "%s: %s" % (type(e).__name__, e)})


if __name__ == "__main__":
    main()
