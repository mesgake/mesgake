# -*- coding: utf-8 -*-
"""Calculadora segura (avaliacao por ast, sem eval). Adaptada do OpenJarvis (Apache 2.0)."""

import ast
import math
import operator
import re

_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARYOPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_MATH_FUNCS = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "log": math.log,
    "ln": math.log,
    "log10": math.log10,
    "log2": math.log2,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "pi": math.pi,
    "e": math.e,
    "ceil": math.ceil,
    "floor": math.floor,
}


def _eval_node(node):
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        return _BINOPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARYOPS:
        return _UNARYOPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _MATH_FUNCS:
        return _MATH_FUNCS[node.func.id](*[_eval_node(a) for a in node.args])
    if isinstance(node, ast.Name) and node.id in _MATH_FUNCS and isinstance(_MATH_FUNCS[node.id], (int, float)):
        return _MATH_FUNCS[node.id]
    raise ValueError("expressao nao permitida")


def safe_eval(expression):
    """Avalia uma expressao matematica simples. Levanta ValueError se nao for permitida."""
    tree = ast.parse(expression.strip(), mode="eval")
    return _eval_node(tree)


_WORDS = [
    (r"\bdividido por\b", "/"),
    (r"\bvezes\b", "*"),
    (r"\bmultiplicado por\b", "*"),
    (r"\bmais\b", "+"),
    (r"\bmenos\b", "-"),
    (r"\belevado a\b", "**"),
    (r"\belevado ao quadrado\b", "**2"),
    (r"\bao quadrado\b", "**2"),
    (r"\braiz quadrada de\b", "sqrt"),
    (r"\bporcento de\b", "/100*"),
    (r"\bpor cento de\b", "/100*"),
    (r"\bx\b", "*"),
]


def expression_from_speech(text):
    """Converte '15 vezes 23 mais 4' em '15*23+4'. Retorna None se nao parecer uma conta."""
    t = text.lower().replace(",", ".")
    t = re.sub(r"raiz quadrada de\s*([\d.]+)", r"sqrt(\1)", t)
    for pat, rep in _WORDS:
        t = re.sub(pat, " %s " % rep, t)
    t = re.sub(r"\s+", " ", t).strip(" ?!.")
    if not re.fullmatch(r"[0-9\s\.\+\-\*/%()]*|.*", t):
        return None
    if not re.search(r"\d", t):
        return None
    if re.search(r"[a-z]", re.sub(r"\b(sqrt|pi|e)\b", "", t)):
        return None
    return t.replace(" ", "")


def calc_text(text):
    """Resposta falada para uma conta; None se nao for conta."""
    expr = expression_from_speech(text)
    if not expr:
        return None
    try:
        val = safe_eval(expr)
    except Exception:
        return None
    if isinstance(val, float):
        if val.is_integer():
            val = int(val)
        else:
            val = round(val, 4)
    return str(val)
