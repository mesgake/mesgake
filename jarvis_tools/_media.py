# -*- coding: utf-8 -*-
"""Gerar imagens (Pollinations free), gerar videos (LTX-Video no HF Space gratis) e editar videos (FFmpeg local)."""
import datetime
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
import urllib.parse

from ._util import ok, fail, register

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

_HOME = os.path.expanduser("~")
_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FFMPEG = os.path.join(_PKG_DIR, "tools", "ffmpeg", "bin", "ffmpeg.exe")
_FFPROBE = os.path.join(_PKG_DIR, "tools", "ffmpeg", "bin", "ffprobe.exe")
_MODELS = os.path.join(_PKG_DIR, "models")
_TMP = os.path.join(_PKG_DIR, "tmp")

IMG_DIR = os.path.join(_HOME, "Pictures", "Geradas")
VID_DIR = os.path.join(_HOME, "Videos", "Gerados")
EDIT_DIR = os.path.join(_HOME, "Videos", "Editados")
_ALLOWED_VIDEO_EXT = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".flv", ".wmv")
_ALLOWED_AUDIO_EXT = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus")


def _now_tag():
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S")


def _slug(text, limit=40):
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return (s[:limit].strip("_") or "midia")


def _unique_path(folder, stem, ext):
    os.makedirs(folder, exist_ok=True)
    base = os.path.join(folder, stem + ext)
    if not os.path.exists(base):
        return base
    for i in range(2, 1000):
        p = os.path.join(folder, "%s_%d%s" % (stem, i, ext))
        if not os.path.exists(p):
            return p
    return os.path.join(folder, "%s_%d%s" % (stem, int(time.time()), ext))


def _ffmpeg_bin():
    if os.path.exists(_FFMPEG):
        return _FFMPEG
    return shutil.which("ffmpeg")


def _ffprobe_bin():
    if os.path.exists(_FFPROBE):
        return _FFPROBE
    return shutil.which("ffprobe")


# ---------------------------------------------------------------------------
# Gerar IMAGENS (Pollinations - gratuito, sem chave; 1 modelo publico "sana")
# ---------------------------------------------------------------------------
@register("generate_image", {
    "type": "object",
    "properties": {
        "prompt": {"type": "string", "description": "Descricao detalhada da imagem (estilo, luz, enquadramento, cenario), em portugues ou ingles."},
        "width": {"type": "integer", "minimum": 128, "maximum": 2048, "description": "Largura final em pixels (padrao 1024)."},
        "height": {"type": "integer", "minimum": 128, "maximum": 2048, "description": "Altura final em pixels (padrao 1024)."},
        "seed": {"type": "integer", "description": "Opcional: semente para variar/repetir a imagem."},
        "filename": {"type": "string", "description": "Opcional: nome do arquivo (sem pasta)."},
        "model": {"type": "string", "description": "Modelo gratuito do Pollinations: 'flux' (padrao, bem melhor) ou 'sana'."},
        "enhance": {"type": "boolean", "description": "Padrao true: traduz/expande o pedido para um prompt detalhado em ingles (muito melhor qualidade). Use false para manter o texto exato."},
    },
    "required": ["prompt"],
}, "Gera uma imagem/foto com IA gratuita (Pollinations Classic, modelo FLUX, sem chave) e salva em Pictures\\Geradas (na pasta do usuario). "
   "A marca d'agua do canto e recortada e a imagem e ajustada para o tamanho pedido. Limite gratuito ~1 imagem a cada 45 s (a ferramenta espera e tenta de novo sozinha). "
   "Para mostrar a imagem no painel do Jarvis, inclua no final da resposta: [[MIDIA: caminho_do_arquivo | titulo curto]].")
def generate_image(prompt, width=1024, height=1024, seed=None, filename=None, model="flux", enhance=True):
    prompt_orig = str(prompt or "").strip()
    prompt = prompt_orig
    if not prompt:
        return fail("Descreva a imagem que voce quer gerar.")
    if requests is None:
        return fail("Biblioteca requests indisponivel.")
    model = str(model or "flux").strip().lower()
    if model not in ("flux", "sana"):
        model = "flux"
    # traduz o pedido para ingles (MyMemory gratis) e detalha o estilo para o FLUX render bem melhor
    if enhance:
        try:
            _src = re.sub(r"\s+", " ", prompt_orig).strip()
            _pt_hint = bool(re.search(r"[ãõáéíóúâêôçÃÕÁÉÍÓÚÂÊÔÇ]|\b(um|uma|de|da|do|com|no|na|para|por|que|correndo|dirigindo|fundo|praia|rua|casa|carro|gato|cachorro|menina|menino|mulher|homem)\b", _src.lower()))
            if _pt_hint:
                _r = requests.get("https://api.mymemory.translated.net/get",
                                  params={"q": _src[:450], "langpair": "pt|en"}, timeout=20,
                                  headers={"User-Agent": "Mozilla/5.0 JarvisMedia/1.0"})
                if _r.status_code == 200:
                    _j = _r.json() if _r.text else {}
                    _t = (((_j.get("responseData") or {}).get("translatedText")) or "").strip()
                    if _t and len(_t) >= 3 and _t.lower() != _src.lower():
                        prompt = _t
            if "motion blur" in prompt.lower():
                prompt = re.sub(r"[,;]?\s*motion blur[^,;]*", "", prompt, flags=re.I).rstrip(" ,;")
            _style = ("sharp focus, clear subject, vivid colors, cinematic lighting, professional composition, "
                      "high resolution")
            _low = prompt.lower()
            if "sharp focus" not in _low and "cinematic lighting" not in _low:
                prompt = prompt.rstrip(" .,") + ", " + _style
        except Exception:
            pass
        if prompt == prompt_orig:
            prompt = prompt_orig.rstrip(" .,")
            if "motion blur" in prompt.lower():
                prompt = re.sub(r"[,;]?\s*motion blur[^,;]*", "", prompt, flags=re.I).rstrip(" ,;")
            prompt = prompt + (", sharp focus, clear subject, vivid colors, cinematic lighting, "
                               "professional composition, high resolution")
    try:
        width = int(width or 1024)
        height = int(height or 1024)
    except Exception:
        width, height = 1024, 1024
    width = max(128, min(2048, width))
    height = max(128, min(2048, height))
    # Pollinations Classic entrega ate 768 no maior lado; pedimos proporcional e ampliamos localmente
    req_w, req_h = width, height
    if max(req_w, req_h) > 768:
        scale = 768.0 / float(max(req_w, req_h))
        req_w = max(64, int(round(req_w * scale / 8.0)) * 8)
        req_h = max(64, int(round(req_h * scale / 8.0)) * 8)
    # limpa termos que fazem o gerador borrar a cena e reforca foco/nitidez
    try:
        _bad = (r"\b(motion blur|blurred|blurry|blur|panning|speed lines?|light trails?|streaks?|"
                r"fast[- ]moving|speeding|racing at high speed|dynamic action shot|action shot)\b")
        prompt = re.sub(_bad, "", prompt, flags=re.I)
        prompt = re.sub(r"\s*,\s*,+", ", ", prompt)
        prompt = re.sub(r"\s{2,}", " ", prompt).strip(" ,;.")
        if enhance:
            _tail = ("sharp focus, crisp details, frozen clear moment, entire main subject clearly visible, "
                     "vivid colors, cinematic lighting, professional composition, high resolution")
            if "sharp focus" not in prompt.lower():
                prompt = prompt.rstrip(" .,") + ", " + _tail
    except Exception:
        pass
    params = {"width": req_w, "height": req_h, "nologo": "true", "model": model}
    if seed is not None:
        try:
            params["seed"] = int(seed)
            _random_seed = False
        except Exception:
            _random_seed = True
    else:
        _random_seed = True
    if _random_seed:
        import random
        params["seed"] = random.randint(1, 2147483646)
    url = "https://image.pollinations.ai/prompt/" + urllib.parse.quote(prompt, safe="")
    data = None
    last_err = ""
    for attempt in range(3):
        try:
            r = requests.get(url, params=params, timeout=120,
                             headers={"User-Agent": "Mozilla/5.0 JarvisMedia/1.0"})
            if r.status_code == 200 and r.content and len(r.content) > 1000:
                data = r.content
                break
            last_err = "HTTP %s" % r.status_code
            if r.status_code == 402 or "FREE_LIMIT" in (r.text or ""):
                last_err = "limite gratuito (1 imagem a cada ~45 s)"
                if attempt < 2:
                    _wait = 46
                    try:
                        import re as _re
                        _m = _re.search(r"Retry after\s+(\d+)", r.text or "")
                        if _m:
                            _wait = min(70, int(_m.group(1)) + 2)
                    except Exception:
                        pass
                    time.sleep(_wait)
                    continue
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(8 + attempt * 10)
                continue
            break
        except Exception as e:
            last_err = str(e)
            time.sleep(5 + attempt * 5)
    if not data:
        return fail("Nao consegui gerar a imagem agora (%s). Tente de novo em instantes." % (last_err or "sem resposta"))
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(data)).convert("RGB")
        # o Pollinations Classic poe a marca no canto inferior direito; recorta a faixa de baixo
        w0, h0 = im.size
        cut = int(h0 * 0.068)
        if cut >= 12 and h0 - cut >= 64:
            im = im.crop((0, 0, w0, h0 - cut))
        # ajusta para a proporcao/tamanho pedidos sem distorcer (cobre e centraliza)
        w1, h1 = im.size
        ratio_t = width / float(height)
        ratio_s = w1 / float(h1)
        if ratio_s > ratio_t:
            nw = max(1, int(round(h1 * ratio_t)))
            left = (w1 - nw) // 2
            im = im.crop((left, 0, left + nw, h1))
        elif ratio_s < ratio_t:
            nh = max(1, int(round(w1 / ratio_t)))
            top = (h1 - nh) // 2
            im = im.crop((0, top, w1, top + nh))
        if im.size != (width, height):
            im = im.resize((width, height), Image.LANCZOS)
        stem = _slug(prompt_orig)
        ext = ".png" if (filename or "").lower().endswith(".png") else ".jpg"
        if filename:
            stem = _slug(filename[:-4] if filename.lower().endswith((".jpg", ".jpeg", ".png")) else filename)
        path = _unique_path(IMG_DIR, "%s_%s" % (stem, _now_tag()), ext)
        im.save(path, "PNG" if ext == ".png" else "JPEG", quality=92)
    except Exception as e:
        return fail("Imagem recebida mas nao consegui salvar: %s" % e)
    return ok("Imagem gerada e salva em %s" % path,
              {"path": path, "width": width, "height": height, "prompt": prompt_orig,
               "enhanced_prompt": prompt if prompt != prompt_orig else None,
               "provider": "pollinations classic (gratuito, sem chave)", "model": model})


# ---------------------------------------------------------------------------
# Gerar VIDEOS (LTX-Video Distilled no HF Space publico/gratuito, via gradio_client)
# ---------------------------------------------------------------------------
@register("generate_video", {
    "type": "object",
    "properties": {
        "prompt": {"type": "string", "description": "Descricao do video (em ingles costuma funcionar melhor)."},
        "duration": {"type": "number", "minimum": 1, "maximum": 8, "description": "Duracao em segundos (padrao 2)."},
        "width": {"type": "integer", "minimum": 256, "maximum": 1280, "description": "Largura (padrao 704; multiplo de 32)."},
        "height": {"type": "integer", "minimum": 256, "maximum": 1280, "description": "Altura (padrao 512; multiplo de 32)."},
        "seed": {"type": "integer", "description": "Semente opcional (padrao aleatoria)."},
        "negative_prompt": {"type": "string", "description": "Opcional: o que evitar."},
        "filename": {"type": "string", "description": "Opcional: nome do arquivo."},
    },
    "required": ["prompt"],
}, "Gera um video curto com IA (LTX-Video no Hugging Face Space gratuito, sem chave; leva ~30-120 s e tem cota anonima diaria) "
   "e salva em Videos\\Gerados (na pasta do usuario). Para mostrar no painel, inclua [[MIDIA: caminho_do_arquivo | titulo curto]].")
def generate_video(prompt, duration=2, width=704, height=512, seed=None, negative_prompt=None, filename=None):
    prompt = str(prompt or "").strip()
    if not prompt:
        return fail("Descreva o video que voce quer gerar.")
    try:
        from gradio_client import Client
    except Exception as e:
        return fail("gradio_client indisponivel para gerar video: %s" % e)
    try:
        duration = max(1.0, min(8.0, float(duration or 2)))
    except Exception:
        duration = 2.0
    try:
        w = int(width or 704)
        h = int(height or 512)
    except Exception:
        w, h = 704, 512
    w = max(256, min(1280, int(round(w / 32.0)) * 32))
    h = max(256, min(1280, int(round(h / 32.0)) * 32))
    neg = str(negative_prompt or "worst quality, inconsistent motion, blurry, jittery, distorted")
    token = os.environ.get("HF_TOKEN") or None
    last_err = ""
    for attempt in range(2):
        try:
            client = Client("Lightricks/ltx-video-distilled", token=token)
            kwargs = dict(
                prompt=prompt, negative_prompt=neg,
                input_image_filepath=None, input_video_filepath=None,
                height_ui=float(h), width_ui=float(w), mode="text-to-video",
                duration_ui=float(duration), ui_frames_to_use=9,
                seed_ui=int(seed) if seed is not None else 42,
                randomize_seed=(seed is None),
                ui_guidance_scale=1.0, improve_texture_flag=True,
                api_name="/text_to_video",
            )
            res = client.predict(**kwargs)
            vid = res[0] if isinstance(res, (tuple, list)) and res else res
            if isinstance(vid, dict):
                vid = vid.get("video") or vid.get("path")
            if not vid or not os.path.exists(str(vid)):
                last_err = "o Space nao devolveu arquivo de video"
                continue
            stem = _slug(filename[:-4] if filename and filename.lower().endswith(".mp4") else (filename or prompt))
            out = _unique_path(VID_DIR, "%s_%s" % (stem, _now_tag()), ".mp4")
            shutil.copyfile(str(vid), out)
            return ok("Video gerado e salvo em %s" % out,
                      {"path": out, "duration": duration, "width": w, "height": h, "prompt": prompt,
                       "provider": "LTX-Video Distilled (HF Space gratuito)"})
        except Exception as e:
            last_err = str(e)
            # cota anonima do ZeroGPU ou fila cheia: avisa com honestidade
            if "quota" in last_err.lower() or "exceeded" in last_err.lower():
                break
            if attempt == 0:
                time.sleep(6)
    if "quota" in (last_err or "").lower() or "exceeded" in (last_err or "").lower():
        return fail("A cota gratuita de GPU do Hugging Face (ZeroGPU) para hoje acabou: cada video pede ~120 s de GPU e a cota anonima e de ~2 min/dia (compartilhada entre os Spaces). "
                    "Ela renova ~24 h depois do primeiro uso. Para aumentar, defina um token gratuito de conta Hugging Face em HF_TOKEN (~5 min/dia). "
                    "Enquanto isso, use generate_image + video_from_images para montar um video local com as fotos (ilimitado) ou tente de novo mais tarde.")
    return fail("Nao consegui gerar o video agora (%s)." % (last_err or "sem resposta"))


# ---------------------------------------------------------------------------
# Montar VIDEO a partir de FOTOS (Ken Burns local com FFmpeg; ilimitado, sem GPU/nuvem)
# ---------------------------------------------------------------------------
@register("video_from_images", {
    "type": "object",
    "properties": {
        "images": {"type": "array", "items": {"type": "string"}, "description": "Lista de caminhos de imagens (ou um unico caminho)."},
        "output_path": {"type": "string", "description": "Opcional: caminho do MP4 final. Padrao: Videos\\Gerados\\<nome>_slideshow_<data>.mp4."},
        "seconds_per_image": {"type": "number", "minimum": 0.5, "maximum": 15, "description": "Tempo de cada foto em segundos (padrao 2.5)."},
        "aspect": {"type": "string", "description": "9:16, 16:9, 1:1, 4:5, 4:3 ou original (padrao 16:9)."},
        "resolution": {"type": "string", "description": "1080p (padrao), 720p, 480p."},
        "fps": {"type": "integer", "description": "FPS (padrao 30)."},
        "motion": {"type": "string", "description": "'kenburns' (padrao, zoom suave), 'zoom_in', 'zoom_out' ou 'none'."},
        "music": {"type": "string", "description": "Opcional: caminho de mp3/wav para trilha sonora em loop."},
        "music_volume_db": {"type": "number", "description": "Volume da trilha em dB (padrao -18)."},
        "title": {"type": "string", "description": "Opcional: nome usado no arquivo quando output_path nao for informado."},
    },
    "required": ["images"],
}, "Monta um video MP4 local a partir de uma ou mais fotos, com movimento suave de camera (Ken Burns), corte para 9:16/16:9/1:1, "
   "resolucao 1080p/720p, trilha sonora opcional. Funciona sempre (CPU/FFmpeg, sem GPU, sem cota, sem chave) - e a alternativa quando "
   "generate_video estiver sem cota diaria. Salva em Videos\\Gerados (na pasta do usuario).")
def video_from_images(images, output_path=None, seconds_per_image=2.5, aspect="16:9", resolution="1080p",
                      fps=30, motion="kenburns", music=None, music_volume_db=-18.0, title="slideshow"):
    ff = _ffmpeg_bin()
    if not ff:
        return fail("FFmpeg nao encontrado no Jarvis.")
    if isinstance(images, str):
        imgs = [images]
    else:
        imgs = list(images or [])
    paths = []
    for p in imgs:
        p = os.path.abspath(os.path.expanduser(str(p or "").strip().strip('"')))
        if p and os.path.isfile(p) and p.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".bmp")):
            paths.append(p)
    if not paths:
        return fail("Nenhuma imagem valida encontrada. Informe caminhos de .jpg/.jpeg/.png/.webp.")
    try:
        spi = max(0.5, min(15.0, float(seconds_per_image or 2.5)))
    except Exception:
        spi = 2.5
    try:
        fps = max(1, int(fps or 30))
    except Exception:
        fps = 30
    aspect = str(aspect or "16:9").strip().lower().replace(" ", "")
    base_h = 1080 if str(resolution).lower() in ("1080", "1080p", "fhd") else (720 if str(resolution).lower() in ("720", "720p", "hd") else 480)
    ratio_map = {"9:16": (9, 16), "16:9": (16, 9), "1:1": (1, 1), "4:5": (4, 5), "4:3": (4, 3), "3:4": (3, 4), "21:9": (21, 9),
                 "vertical": (9, 16), "horizontal": (16, 9), "quadrado": (1, 1)}
    ra, rb = ratio_map.get(aspect, (16, 9))
    if ra >= rb:
        W = int(round(base_h * ra / float(rb)))
        H = base_h
    else:
        H = int(round(base_h * rb / float(ra)))
        W = base_h
    W -= W % 2
    H -= H % 2
    motion = str(motion or "kenburns").strip().lower()
    frames = max(2, int(round(spi * fps)))
    temps = []
    out_dir = VID_DIR
    try:
        if output_path:
            out = os.path.abspath(os.path.expanduser(str(output_path).strip().strip('"')))
            if not out.lower().endswith(".mp4"):
                out += ".mp4"
            os.makedirs(os.path.dirname(out), exist_ok=True)
        else:
            out = _unique_path(out_dir, "%s_%s" % (_slug(title or "slideshow"), _now_tag()), ".mp4")
        os.makedirs(_TMP, exist_ok=True)
        clips = []
        for idx, img in enumerate(paths):
            clip = os.path.join(_TMP, "slide_%s_%d.mp4" % (_now_tag(), idx))
            temps.append(clip)
            # amplia antes para o zoom/pan nao mostrar bordas
            pre = "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,setsar=1" % (W * 2, H * 2, W * 2, H * 2)
            if motion == "none":
                vf = "%s,scale=%d:%d,fps=%d,format=yuv420p" % (pre, W, H, fps)
            else:
                if motion == "zoom_out":
                    z = "max(1.14-0.14*on/%d,1.0)" % max(1, frames - 1)
                elif motion == "zoom_in":
                    z = "min(1.0+0.14*on/%d,1.2)" % max(1, frames - 1)
                else:
                    z = "min(1.0+0.14*on/%d,1.2)" % max(1, frames - 1)
                vf = ("%s,zoompan=z='%s':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=%d:s=%dx%d:fps=%d,format=yuv420p"
                      % (pre, z, frames, W, H, fps))
            cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-loop", "1", "-framerate", str(fps),
                   "-t", "%.2f" % (spi + 0.2), "-i", img, "-vf", vf, "-frames:v", str(frames),
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-an", clip]
            code, o, e = _run(cmd, timeout=600)
            if code != 0 or not os.path.exists(clip) or os.path.getsize(clip) < 500:
                return fail("Falha ao preparar a imagem %d (%s): %s" % (idx + 1, os.path.basename(img), (e or o)[-250:]))
            clips.append(clip)
        lst = os.path.join(_TMP, "slides_%s.txt" % _now_tag())
        temps.append(lst)
        with open(lst, "w", encoding="utf-8") as f:
            for c in clips:
                f.write("file '%s'\n" % c.replace("\\", "/"))
        use_music = None
        if music:
            mp = os.path.abspath(os.path.expanduser(str(music).strip().strip('"')))
            if os.path.isfile(mp):
                use_music = mp
        if use_music:
            cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst,
                   "-stream_loop", "-1", "-i", use_music, "-filter_complex",
                   "[1:a]volume=%.1fdB[a]" % max(-60.0, min(20.0, float(music_volume_db or -18.0))),
                   "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
                   "-shortest", "-movflags", "+faststart", out]
        else:
            cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst,
                   "-c", "copy", "-movflags", "+faststart", out]
        code, o, e = _run(cmd, timeout=600)
        if code != 0 or not os.path.exists(out):
            return fail("Falha ao montar o video: %s" % ((e or o)[-300:]))
        info = _probe(out) or {}
        dur = None
        try:
            dur = round(float((info.get("format") or {}).get("duration")), 2)
        except Exception:
            pass
        return ok("Video montado a partir das fotos e salvo em %s" % out,
                  {"path": out, "width": W, "height": H, "fps": fps, "duration": dur,
                   "images": len(paths), "seconds_per_image": spi, "motion": motion,
                   "music": bool(use_music), "provider": "FFmpeg local (Ken Burns)"})
    except Exception as e:
        return fail("Erro ao montar video das fotos: %s" % e)
    finally:
        for p in temps:
            try:
                if p and os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Editar VIDEOS (FFmpeg local + auto-editor + Whisper local para legendas)
# ---------------------------------------------------------------------------
def _run(args, cwd=None, timeout=1800):
    try:
        r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        return -9, "", "tempo esgotado"
    except Exception as e:
        return -1, "", str(e)


def _probe(path):
    """Retorna dict com streams/duracao via ffprobe (ou None)."""
    fp = _ffprobe_bin()
    if not fp:
        return None
    code, out, err = _run([fp, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path], timeout=60)
    if code != 0:
        return None
    try:
        return json.loads(out)
    except Exception:
        return None


def _detect_silences(path, noise_db=-35.0, min_dur=0.5):
    ff = _ffmpeg_bin()
    code, out, err = _run([ff, "-hide_banner", "-nostats", "-i", path, "-af",
                           "silencedetect=noise=%sdB:d=%s" % (noise_db, min_dur), "-f", "null", "-"], timeout=600)
    text = err or out
    starts = [float(m) for m in re.findall(r"silence_start:\s*([0-9.]+)", text)]
    ends = [float(m) for m in re.findall(r"silence_end:\s*([0-9.]+)", text)]
    return list(zip(starts, ends))


def _fmt_time_srt(sec):
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    if ms >= 1000:
        s += 1
        ms -= 1000
    return "%02d:%02d:%02d,%03d" % (h, m, s, ms)


def _write_srt(segments, path):
    def ts(x):
        return _fmt_time_srt(x)
    lines = []
    idx = 1
    for start, end, text in segments:
        t = re.sub(r"\s+", " ", str(text or "")).strip()
        if not t:
            continue
        lines.append(str(idx))
        lines.append("%s --> %s" % (ts(start), ts(end)))
        lines.append(t)
        lines.append("")
        idx += 1
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return idx > 1


def _auto_subtitles(video_path, srt_path, lang="pt"):
    try:
        from faster_whisper import WhisperModel
    except Exception as e:
        return False, "faster_whisper indisponivel: %s" % e
    try:
        model = WhisperModel("small", device="cpu", compute_type="int8", download_root=_MODELS,
                             cpu_threads=4, num_workers=1, local_files_only=True)
    except Exception:
        try:
            model = WhisperModel("small", device="cpu", compute_type="int8", download_root=_MODELS,
                                 cpu_threads=4, num_workers=1)
        except Exception as e:
            return False, "modelo do Whisper indisponivel: %s" % e
    try:
        segs, info = model.transcribe(video_path, language=lang, beam_size=3, vad_filter=True,
                                      condition_on_previous_text=False, word_timestamps=False)
        segments = []
        for s in segs:
            txt = (s.text or "").strip()
            if txt:
                segments.append((float(s.start), float(s.end), txt))
        if not segments:
            return False, "nenhuma fala detectada para legendar"
        _write_srt(segments, srt_path)
        return True, None
    except Exception as e:
        return False, "falha ao transcrever: %s" % e


@register("edit_video", {
    "type": "object",
    "properties": {
        "input_path": {"type": "string", "description": "Caminho do video original (nao e alterado nem sobrescrito)."},
        "output_path": {"type": "string", "description": "Opcional: caminho do video editado. Padrao: Videos\\Editados (na pasta do usuario)\\<nome>_EDITADO.mp4."},
        "remove_silence": {"type": "boolean", "description": "Cortar pausas/silencio (padrao: false)."},
        "silence_db": {"type": "number", "description": "Limiar de silencio em dB negativos (padrao -35)."},
        "silence_min_seconds": {"type": "number", "description": "Duracao minima do silencio para cortar, em s (padrao 0.5)."},
        "silence_margin_seconds": {"type": "number", "description": "Margem mantida ao redor da fala, em s (padrao 0.2)."},
        "aspect": {"type": "string", "description": "Proporcao: original, 9:16, 16:9, 1:1, 4:5, 3:4, 4:3."},
        "resolution": {"type": "string", "description": "original, 1080p, 720p, 480p (padrao original)."},
        "fps": {"type": "integer", "description": "FPS de saida (padrao 30)."},
        "zoom_jump_cuts": {"type": "boolean", "description": "Efeito de zoom dinamico (jump cuts) pulsando ~5% a cada 2 s."},
        "subtitles": {"type": "string", "description": "'auto' para transcrever e queimar legendas, 'none' (padrao) ou caminho de um arquivo .srt."},
        "music": {"type": "string", "description": "Opcional: caminho de um audio para trilha sonora."},
        "music_volume_db": {"type": "number", "description": "Volume da trilha em relacao a fala (padrao -25 dB)."},
        "trim_start": {"type": "number", "description": "Opcional: cortar do inicio (segundos)."},
        "trim_end": {"type": "number", "description": "Opcional: cortar apos esse tempo (segundos)."},
    },
    "required": ["input_path"],
}, "Edita um video local com FFmpeg (sem abrir editor): corta silencio, reenquadra para 9:16/16:9/1:1, ajusta resolucao/FPS, "
   "legendas automaticas (Whisper local) ou SRT, trilha sonora, zoom dinamico e cortes de inicio/fim. Nunca sobrescreve o original. "
   "Salva em Videos\\Editados (na pasta do usuario) e devolve o caminho final.")
def edit_video(input_path, output_path=None, remove_silence=False, silence_db=-35.0,
               silence_min_seconds=0.5, silence_margin_seconds=0.2, aspect="original",
               resolution="original", fps=30, zoom_jump_cuts=False, subtitles="none",
               music=None, music_volume_db=-25.0, trim_start=None, trim_end=None):
    ff = _ffmpeg_bin()
    if not ff:
        return fail("FFmpeg nao encontrado no Jarvis.")
    src = os.path.abspath(os.path.expanduser(str(input_path or "").strip().strip('"')))
    if not src or not os.path.isfile(src):
        return fail("Arquivo de video nao encontrado: %s" % input_path)
    if not src.lower().endswith(_ALLOWED_VIDEO_EXT):
        return fail("Formato nao suportado para edicao: %s" % os.path.splitext(src)[1])
    probe = _probe(src) or {}
    streams = probe.get("streams") or []
    has_audio = any((s.get("codec_type") == "audio") for s in streams)
    has_video = any((s.get("codec_type") == "video") for s in streams)
    if not has_video:
        return fail("O arquivo nao tem trilha de video.")
    dur_total = None
    try:
        dur_total = float((probe.get("format") or {}).get("duration"))
    except Exception:
        pass
    orig_stem = os.path.splitext(os.path.basename(src))[0]
    if output_path:
        out = os.path.abspath(os.path.expanduser(str(output_path).strip().strip('"')))
        if not out.lower().endswith(".mp4"):
            out += ".mp4"
        if os.path.normcase(out) == os.path.normcase(src):
            return fail("O arquivo de saida nao pode ser o mesmo do original.")
        os.makedirs(os.path.dirname(out), exist_ok=True)
    else:
        out = _unique_path(EDIT_DIR, orig_stem + "_EDITADO", ".mp4")

    temps = []
    try:
        work = src
        # 0) cortes de inicio/fim
        trim_start = float(trim_start) if trim_start not in (None, "") else None
        trim_end = float(trim_end) if trim_end not in (None, "") else None
        # 1) remover silencio (detecta e recorta com margem)
        if remove_silence:
            silences = _detect_silences(work, float(silence_db), float(silence_min_seconds))
            cuts = []
            for a, b in silences:
                if dur_total is not None and a >= dur_total - 0.05:
                    continue
                cuts.append([max(0.0, a - 0.0), min(dur_total or b, b)])
            # mantem margem de fala: expande os cortes de silencio para dentro? na pratica cortamos o silencio
            # deixando `margin` de respiro: comeca o corte margin depois do inicio do silencio (ou no meio se curto)
            keep = []
            prev = 0.0
            for a, b in cuts:
                m = max(0.0, float(silence_margin_seconds))
                start_cut = a + (m / 2.0 if (b - a) > m else 0.0)
                end_cut = b - (m / 2.0 if (b - a) > m else 0.0)
                if end_cut <= start_cut:
                    continue
                if start_cut > prev + 0.02:
                    keep.append((prev, start_cut))
                prev = end_cut
            end_lim = dur_total if dur_total else prev
            if prev < end_lim - 0.02:
                keep.append((prev, end_lim))
            if keep and (len(keep) > 1 or abs(keep[0][0]) > 0.05 or abs(keep[0][1] - (dur_total or keep[0][1])) > 0.05):
                tmp_cut = os.path.join(_TMP, "edit_%s_cut.mp4" % _now_tag())
                os.makedirs(_TMP, exist_ok=True)
                temps.append(tmp_cut)
                fc = []
                cat_labels = []
                for i, (a, b) in enumerate(keep):
                    fc.append("[0:v]trim=start=%.3f:end=%.3f,setpts=PTS-STARTPTS[v%d]" % (a, b, i))
                    cat_labels.append("[v%d]" % i)
                    if has_audio:
                        fc.append("[0:a]atrim=start=%.3f:end=%.3f,asetpts=PTS-STARTPTS[a%d]" % (a, b, i))
                        cat_labels.append("[a%d]" % i)
                if has_audio:
                    fc.append("%sconcat=n=%d:v=1:a=1[vout][aout]" % ("".join(cat_labels), len(keep)))
                    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", work,
                           "-filter_complex", ";".join(fc), "-map", "[vout]", "-map", "[aout]",
                           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                           "-c:a", "aac", "-b:a", "160k", tmp_cut]
                else:
                    fc.append("%sconcat=n=%d:v=1:a=0[vout]" % ("".join(cat_labels), len(keep)))
                    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", work,
                           "-filter_complex", ";".join(fc), "-map", "[vout]",
                           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                           "-an", tmp_cut]
                code, o, e = _run(cmd)
                if code != 0:
                    return fail("Falha ao remover silencio: %s" % (e[-300:] if e else "erro no ffmpeg"))
                work = tmp_cut
                dur_total = None

        # 2) calcula alvo de resolucao/proporcao
        aspect = str(aspect or "original").strip().lower().replace(" ", "")
        resolution = str(resolution or "original").strip().lower()
        base_h = None
        if resolution in ("1080p", "1080"):
            base_h = 1080
        elif resolution in ("720p", "720"):
            base_h = 720
        elif resolution in ("480p", "480"):
            base_h = 480
        aspect_map = {"9:16": (9, 16), "16:9": (16, 9), "1:1": (1, 1), "4:5": (4, 5),
                      "3:4": (3, 4), "4:3": (4, 3), "21:9": (21, 9), "vertical": (9, 16),
                      "horizontal": (16, 9), "quadrado": (1, 1), "square": (1, 1)}
        target = None
        if aspect in aspect_map:
            ra, rb = aspect_map[aspect]
            if base_h is None:
                base_h = 1080
            if ra >= rb:
                w_t = int(round(base_h * ra / float(rb)))
                h_t = base_h
            else:
                h_t = int(round(base_h * rb / float(ra)))
                w_t = base_h
            w_t -= w_t % 2
            h_t -= h_t % 2
            target = (w_t, h_t)
        elif base_h is not None:
            target = (None, base_h)  # mantem proporcao, altura definida

        vf = []
        if target:
            w_t, h_t = target
            if w_t is None:
                vf.append("scale=-2:%d" % h_t)
            else:
                vf.append("scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1" % (w_t, h_t, w_t, h_t))
        if fps:
            try:
                fps = max(1, int(fps))
                vf.append("fps=%d" % fps)
            except Exception:
                pass
        if zoom_jump_cuts:
            # zoom suave pulsando: 1.0 -> 1.06 a cada ~2s (usa as dimensoes do alvo ou do proprio video)
            if target and target[0]:
                w_z, h_z = target
            else:
                vs = next((s for s in streams if s.get("codec_type") == "video"), {})
                w_z = int(vs.get("width") or 1280)
                h_z = int(vs.get("height") or 720)
                w_z -= w_z % 2
                h_z -= h_z % 2
            vf.append("zoompan=z='if(lt(mod(on,60),30),1.0,1.06)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=%dx%d:fps=%d" % (w_z, h_z, fps or 30))
        # legendas
        subs_arg = str(subtitles or "none").strip()
        srt_file = None
        sub_note = None
        if subs_arg and subs_arg.lower() not in ("none", "nao", "false", "0", ""):
            os.makedirs(_TMP, exist_ok=True)
            srt_file = os.path.join(_TMP, "edit_%s.srt" % _now_tag())
            temps.append(srt_file)
            if subs_arg.lower() == "auto":
                ok_sub, msg_sub = _auto_subtitles(work, srt_file, "pt")
                if not ok_sub:
                    sub_note = "sem legendas (%s)" % msg_sub
                    srt_file = None
            else:
                sp = os.path.abspath(os.path.expanduser(subs_arg.strip('"')))
                if os.path.isfile(sp):
                    shutil.copyfile(sp, srt_file)
                else:
                    sub_note = "SRT nao encontrado (%s)" % subs_arg
                    srt_file = None
            if srt_file:
                # roda o ffmpeg com cwd=TMP para usar o nome do srt sem escape de caminho
                base_srt = os.path.basename(srt_file)
                vf.append("subtitles=filename=%s:force_style='Fontname=Arial,Fontsize=16,Bold=1,PrimaryColour=&H0000FFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV=50'" % base_srt)
        # musica
        use_music = None
        if music:
            mp = os.path.abspath(os.path.expanduser(str(music).strip().strip('"')))
            if os.path.isfile(mp):
                use_music = mp
            else:
                sub_note = (sub_note + "; " if sub_note else "") + "musica nao encontrada (%s)" % music
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error"]
        cwd = _TMP if srt_file else None
        if trim_start is not None:
            cmd += ["-ss", str(max(0.0, float(trim_start)))]
        if trim_end is not None:
            st = float(trim_start or 0.0)
            cmd += ["-t", str(max(0.05, float(trim_end) - st))]
        cmd += ["-i", work]
        if use_music:
            cmd += ["-stream_loop", "-1", "-i", use_music]
        fc_parts = []
        if vf:
            fc_parts.append("[0:v]%s[vout]" % ",".join(vf))
        if use_music:
            vol = max(-60.0, min(20.0, float(music_volume_db)))
            if has_audio:
                fc_parts.append("[1:a]volume=%.1fdB[m]" % vol)
                fc_parts.append("[0:a][m]amix=inputs=2:duration=first:dropout_transition=2[aout]")
            else:
                fc_parts.append("[1:a]volume=%.1fdB[aout]" % vol)
        if fc_parts:
            cmd += ["-filter_complex", ";".join(fc_parts)]
            if vf:
                cmd += ["-map", "[vout]"]
            elif has_video:
                cmd += ["-map", "0:v"]
            if use_music or has_audio:
                cmd += ["-map", "[aout]" if use_music else "0:a?"]
            else:
                cmd += ["-an"]
        else:
            if has_audio:
                cmd += ["-map", "0:v", "-map", "0:a"]
            else:
                cmd += ["-an"]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
        if has_audio or use_music:
            cmd += ["-c:a", "aac", "-b:a", "160k", "-shortest"]
        cmd += ["-movflags", "+faststart", out]
        code, o, e = _run(cmd, cwd=cwd)
        if code != 0:
            return fail("Falha ao renderizar o video: %s" % ((e or o or "erro no ffmpeg")[-350:]))
        if not os.path.exists(out) or os.path.getsize(out) < 500:
            return fail("O ffmpeg terminou mas o arquivo final saiu vazio.")
        info = _probe(out) or {}
        dur_out = None
        try:
            dur_out = round(float((info.get("format") or {}).get("duration")), 2)
        except Exception:
            pass
        detail = "Video editado e salvo em %s" % out
        if sub_note:
            detail += " (aviso: %s)" % sub_note
        return ok(detail, {"path": out, "input": src, "duration": dur_out,
                           "remove_silence": bool(remove_silence), "aspect": aspect,
                           "resolution": resolution, "fps": fps,
                           "subtitles": bool(srt_file), "music": bool(use_music)})
    except Exception as e:
        return fail("Erro ao editar video: %s" % e)
    finally:
        for p in temps:
            try:
                if p and os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass
