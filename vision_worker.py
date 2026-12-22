# -*- coding: utf-8 -*-
"""Worker isolado de visao local (SmolVLM-500M-Instruct) para o Jarvis enxergar a tela sem gastar tokens.

Processo separado (CUDA do torch isolado do Whisper/ctranslate2).
Protocolo: JSON por linha no stdin; respostas com prefixo @@VISION@@ no stdout.
  {"id":1,"image":"C:/.../tela.png","question":"...","max_new":80}
"""
import os
import sys
import json
import time

BASE = os.path.dirname(os.path.abspath(__file__))

# PATH sem as DLLs do pacote nvidia (usadas pelo ctranslate2/Whisper)
_parts = []
for _p in os.environ.get("PATH", "").split(os.pathsep):
    _low = _p.lower()
    if "site-packages" in _low and "nvidia" in _low:
        continue
    _parts.append(_p)
os.environ["PATH"] = os.pathsep.join(_parts)
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

PREFIX = "@@VISION@@"
MODEL_NAME = os.environ.get("JARVIS_VLM", "HuggingFaceTB/SmolVLM-500M-Instruct")


def emit(obj):
    try:
        sys.stdout.write(PREFIX + " " + json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except Exception:
        pass


def main():
    try:
        import torch
        tlib = os.path.join(os.path.dirname(torch.__file__), "lib")
        if os.path.isdir(tlib):
            try:
                os.add_dll_directory(tlib)
            except Exception:
                pass
        from PIL import Image
        from transformers import AutoProcessor, AutoModelForImageTextToText
        device = "cuda" if torch.cuda.is_available() else "cpu"
        t0 = time.time()
        proc = AutoProcessor.from_pretrained(MODEL_NAME)
        dtype = torch.float16 if device == "cuda" else torch.float32
        model = AutoModelForImageTextToText.from_pretrained(MODEL_NAME, dtype=dtype).to(device).eval()
        emit({"ready": True, "device": device, "load": round(time.time() - t0, 2), "model": MODEL_NAME})
    except Exception as e:
        emit({"ready": False, "error": "%s: %s" % (type(e).__name__, e)})
        return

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
        try:
            t0 = time.time()
            img = Image.open(req.get("image")).convert("RGB")
            if img.width > 1024:
                img = img.resize((1024, int(img.height * 1024 / float(img.width))))
            q = req.get("question") or "Descreva o que está na tela em português do Brasil."
            messages = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": q}]}]
            prompt = proc.apply_chat_template(messages, add_generation_prompt=True)
            inputs = proc(text=prompt, images=[img], return_tensors="pt").to(device)
            with torch.inference_mode():
                out = model.generate(**inputs, max_new_tokens=int(req.get("max_new", 90)), do_sample=False)
            n_in = inputs["input_ids"].shape[1]
            ans = proc.batch_decode(out[:, n_in:], skip_special_tokens=True)[0].strip()
            ans = " ".join(ans.split())
            emit({"id": rid, "ok": True, "text": ans, "secs": round(time.time() - t0, 2)})
            del inputs, out
            try:
                if device == "cuda":
                    torch.cuda.empty_cache()
            except Exception:
                pass
        except Exception as e:
            emit({"id": rid, "ok": False, "error": "%s: %s" % (type(e).__name__, e)})


if __name__ == "__main__":
    main()
