# -*- coding: utf-8 -*-
"""Leitura da tela (OCR local, sem tokens)."""
import os
import time

from ._util import ok, fail, register

try:
    import pc_control as pc
    import screen_ocr
except Exception:  # pragma: no cover
    pc = None
    screen_ocr = None


@register("read_screen", {
    "type": "object",
    "properties": {"question": {"type": "string"}},
    "additionalProperties": False,
}, "Le o que esta escrito na tela (OCR local). Use para 'o que tem na tela', 'le esse erro pra mim', 'o que esta escrito aqui'.")
def read_screen(question=None):
    if pc is None or screen_ocr is None:
        return fail("Leitura de tela indisponivel.")
    shot = os.path.join(os.environ.get("TEMP", "."), "jarvis_read_%d.png" % int(time.time() * 1000))
    try:
        pc.take_screenshot(shot)
        text, lines = screen_ocr.ocr_text(shot, max_lines=40, max_chars=600)
        if not text:
            return fail("Nao encontrei texto na tela.", {"lines": []})
        return ok(text, {"lines": lines})
    except Exception as e:
        return fail("Nao consegui ler a tela: %s" % e)
    finally:
        try:
            os.remove(shot)
        except Exception:
            pass
