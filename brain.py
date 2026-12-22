# -*- coding: utf-8 -*-
"""Cérebro local do Jarvis: guarda perguntas/respostas e busca por significado ( embeddings ONNX locais).

- Não gasta tokens: perguntas repetidas ou parecidas são respondidas direto do banco local.
- Aprende sozinho: toda resposta informativa vinda do OpenCode é guardada (texto + mídias).
- Busca semântica: paraphrase-multilingual-MiniLM-L12-v2 (ONNX int8, ~113 MB, roda na CPU em ~6 ms).
"""
import json
import os
import re
import threading
import time
import unicodedata
from difflib import SequenceMatcher

import numpy as np

BASE = os.path.dirname(os.path.abspath(__file__))
BRAIN_FILE = os.path.join(BASE, "brain.json")
MODEL_DIR = os.path.join(BASE, "models", "brain", "minilm")
EMB_DIM = 384

STOP = {
    "o", "a", "os", "as", "um", "uma", "uns", "umas", "de", "do", "da", "dos", "das",
    "em", "no", "na", "nos", "nas", "por", "pelo", "pela", "para", "pra", "com", "sem",
    "e", "ou", "que", "qual", "quais", "quem", "como", "onde", "quando", "porque",
    "me", "mim", "eu", "voce", "você", "senhor", "jarvis", "jarbas", "favor",
    "sobre", "ao", "aos", "à", "às", "se", "ja", "já", "la", "lá", "ai", "aí",
}


def normalize_text(s):
    s = (s or "").lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


class LocalBrain:
    def __init__(self, path=BRAIN_FILE, model_dir=MODEL_DIR, threshold=0.86, max_entries=2000):
        self.path = path
        self.model_dir = model_dir
        self.threshold = float(threshold)
        self.max_entries = int(max_entries)
        self.lock = threading.RLock()
        self.entries = []
        self.by_qn = {}
        self.matrix = None
        self._mat_idx = []
        self._tok = None
        self._sess = None
        self._inputs = []
        self._model_tried = False
        self._model_ok = False
        self.load()

    # ------------------------------------------------------------------ persistencia
    def load(self):
        with self.lock:
            self.entries = []
            self.by_qn = {}
            try:
                if os.path.exists(self.path):
                    with open(self.path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    ents = data.get("entries", []) if isinstance(data, dict) else data
                    for e in ents:
                        if isinstance(e, dict) and e.get("qn") and e.get("a"):
                            self.entries.append(e)
                            self.by_qn[e["qn"]] = e
            except Exception:
                self.entries = []
                self.by_qn = {}
            self._rebuild_matrix()

    def save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "entries": self.entries}, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception:
            pass

    def _rebuild_matrix(self):
        vecs = []
        idxs = []
        for i, e in enumerate(self.entries):
            v = e.get("emb")
            if isinstance(v, list) and len(v) == EMB_DIM:
                vecs.append(v)
                idxs.append(i)
        if vecs:
            m = np.asarray(vecs, dtype=np.float32)
            m = m / (np.linalg.norm(m, axis=1, keepdims=True) + 1e-9)
            self.matrix = m
            self._mat_idx = idxs
        else:
            self.matrix = None
            self._mat_idx = []

    # ------------------------------------------------------------------ modelo
    def warmup(self):
        self._ensure_model()

    def _ensure_model(self):
        if self._model_ok:
            return True
        with self.lock:
            if self._model_ok:
                return True
            if self._model_tried:
                return False
            self._model_tried = True
            try:
                import onnxruntime as ort
                from tokenizers import Tokenizer
                tok = Tokenizer.from_file(os.path.join(self.model_dir, "tokenizer.json"))
                so = ort.SessionOptions()
                so.log_severity_level = 3
                try:
                    so.intra_op_num_threads = 4
                except Exception:
                    pass
                sess = ort.InferenceSession(os.path.join(self.model_dir, "model_quantized.onnx"),
                                            so, providers=["CPUExecutionProvider"])
                self._tok = tok
                self._sess = sess
                self._inputs = [i.name for i in sess.get_inputs()]
                self._model_ok = True
            except Exception:
                self._model_ok = False
            return self._model_ok

    def embed(self, text):
        with self.lock:
            if not self._ensure_model():
                return None
            try:
                enc = self._tok.encode(text)
                ids = np.array([enc.ids], dtype=np.int64)
                mask = np.array([enc.attention_mask], dtype=np.int64)
                feed = {"input_ids": ids, "attention_mask": mask}
                if "token_type_ids" in self._inputs:
                    feed["token_type_ids"] = np.zeros_like(ids)
                out = self._sess.run(None, feed)[0]
                m = mask[..., None].astype(np.float32)
                v = (out * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
                v = v[0].astype(np.float32)
                v = v / (np.linalg.norm(v) + 1e-9)
                return v
            except Exception:
                return None

    # ------------------------------------------------------------------ busca
    def _lex(self, a, b):
        wa = set(a.split()) - STOP
        wb = set(b.split()) - STOP
        if not wa or not wb:
            return 0.0
        j = len(wa & wb) / float(len(wa | wb))
        seq = SequenceMatcher(None, a, b).ratio()
        return max(j, seq)

    def search(self, query):
        qn = normalize_text(query)
        if not qn:
            return None, 0.0
        with self.lock:
            e = self.by_qn.get(qn)
            if e is not None:
                e["hits"] = int(e.get("hits", 0)) + 1
                return e, 1.0
            if not self.entries:
                return None, 0.0
            qv = self.embed(query)
            cand = []
            if qv is not None and self.matrix is not None and len(self._mat_idx):
                sims = self.matrix @ qv
                order = np.argsort(-sims)[:6]
                for k in order:
                    cand.append((self._mat_idx[int(k)], float(sims[int(k)])))
            else:
                tail = self.entries[-600:]
                start = len(self.entries) - len(tail)
                for j, en in enumerate(tail):
                    cand.append((start + j, self._lex(qn, en["qn"])))
                cand.sort(key=lambda x: -x[1])
                cand = cand[:6]
            best_i, best_s = -1, -1.0
            for idx, sim in cand:
                en = self.entries[idx]
                lex = self._lex(qn, en["qn"])
                if sim >= self.threshold or (sim >= 0.78 and lex >= 0.60) or (sim >= 0.65 and lex >= 0.82):
                    if sim > best_s:
                        best_s = sim
                        best_i = idx
            if best_i < 0:
                return None, 0.0
            second = -1.0
            for idx, sim in cand:
                if idx != best_i and sim > second:
                    second = sim
            if best_s < 1.0 and second > 0 and (best_s - second) < 0.02 and best_s < 0.93:
                return None, 0.0
            ent = self.entries[best_i]
            ent["hits"] = int(ent.get("hits", 0)) + 1
            return ent, best_s

    # ------------------------------------------------------------------ aprendizado
    def store(self, query, answer, media=None):
        q = (query or "").strip()
        a = (answer or "").strip()
        qn = normalize_text(q)
        if not qn or not a or len(qn) < 3:
            return False
        with self.lock:
            if self.max_entries > 0 and len(self.entries) >= self.max_entries:
                old_i = min(range(len(self.entries)),
                            key=lambda i: (int(self.entries[i].get("hits", 0)), float(self.entries[i].get("ts", 0))))
                self.entries.pop(old_i)
                self.by_qn = {x["qn"]: x for x in self.entries}
            e = self.by_qn.get(qn)
            v = self.embed(query)
            emb = [round(float(x), 5) for x in v] if v is not None else None
            now = time.time()
            if e is not None:
                e["q"] = q
                e["a"] = a
                e["media"] = media or []
                e["ts"] = now
                if emb is not None:
                    e["emb"] = emb
            else:
                e = {"q": q, "qn": qn, "a": a, "media": media or [], "ts": now, "hits": 0, "emb": emb}
                self.entries.append(e)
                self.by_qn[qn] = e
            self._rebuild_matrix()
            self.save()
            return True

    def clear(self):
        with self.lock:
            n = len(self.entries)
            self.entries = []
            self.by_qn = {}
            self.matrix = None
            self._mat_idx = []
            self.save()
            return n

    def count(self):
        with self.lock:
            return len(self.entries)
