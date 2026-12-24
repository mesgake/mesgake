# -*- coding: utf-8 -*-
"""Ferramenta check_messages: le mensagens nao lidas de WhatsApp Web, Instagram Direct e Discord."""
from ._util import ok, fail, register


@register("check_messages", {
    "type": "object",
    "properties": {
        "apps": {"type": "string"},
    },
}, "Le as mensagens NAO LIDAS do chefe no WhatsApp Web, Instagram Direct e/ou Discord (pelo Opera GX logado, sem abrir as conversas). Use para 'olha minhas mensagens', 'tem mensagem nova no zap?', 'checa meu instagram', 'mensagens do discord'. apps opcional: 'whatsapp', 'instagram', 'discord' ou 'todos'.")
def check_messages(apps=None):
    try:
        import message_center as mc
        res = mc.check_unread(apps or None)
    except Exception as e:
        return fail("Nao consegui olhar as mensagens: %s" % e)
    summary = (res or {}).get("summary") or "Nao consegui olhar as mensagens agora."
    if not (res or {}).get("ok"):
        return fail(summary, res)
    return ok(summary, res)
