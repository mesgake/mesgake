# -*- coding: utf-8 -*-
"""
Jarvis - assistente de voz sempre ouvindo para Windows.
Palavra de ativacao: "Jarvis" (openWakeWord "hey_jarvis" + deteccao por Whisper tiny).
Comandos -> Whisper -> OpenCode CLI (agente jarvis, acesso total) -> voz (Edge TTS / SAPI).
"""
import os
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import sys, re, json, time, queue, asyncio, datetime, unicodedata, subprocess, glob, shutil, traceback, threading, socket, hashlib, random
import urllib.request
from collections import deque

BASE = os.path.dirname(os.path.abspath(__file__))
TMP = os.path.join(BASE, "tmp")
LOGS = os.path.join(BASE, "logs")
MODELS = os.path.join(BASE, "models")
os.makedirs(TMP, exist_ok=True)
os.makedirs(LOGS, exist_ok=True)
os.makedirs(MODELS, exist_ok=True)

LOG_FILE = os.path.join(LOGS, "jarvis.log")
STATE_FILE = os.path.join(BASE, "state.json")
CONFIG_FILE = os.path.join(BASE, "config.json")
BEEP_FILE = os.path.join(TMP, "beep.wav")

DEFAULT_CONFIG = {
    "input_device": None,
    "output_device": None,
    "wake_threshold": 0.3,
    "tts_engine": "xtts",
    "xtts_speaker_wav": "ref_rogerio_clean.wav",
    "xtts_speed": 1.03,
    "xtts_temperature": 0.65,
    "xtts_stream": False,
    "xtts_top_p": 0.85,
    "xtts_top_k": 50,
    "xtts_repetition_penalty": 10.0,
    "xtts_ack": True,
    "xtts_ack_delay": 2.5,
    "ack_after_seconds": 0,
    "ack_queued": False,
    "whisper_prompt": "Conversa em português do Brasil com o Jarvis, assistente no computador.",
    "canora_voice": "rafael",
    "canora_speed": 1.05,
    "voice": "pt-BR-AntonioNeural",
    "tts_rate": "+0%",
    "tts_pitch": "+0Hz",
    "language": "pt",
    "whisper_wake": "base",
    "whisper_small": "large-v3-turbo",
    "whisper_cpu_model": "small",
    "session_idle_reset_minutes": 45,
    "whisper_device": "auto",
    "whisper_interval": 0.5,
    "whisper_threads": 8,
    "wake_window": 4.8,
    "followup_seconds": 9,
    "followup_max_turns": 0,
    "brain_enabled": True,
    "brain_threshold": 0.86,
    "brain_max_entries": 2000,
    "echo_guard_seconds": 0.55,
    "vision_enabled": True,
    "vision_preload": False,
    "vision_idle_unload_seconds": 60,
    "local_llm_keep_alive": "15s",
    "local_actions_when_primary": True,
    "phone_enabled": True,
    "phone_port": 8765,
    "phone_cloudflare": True,
    "phone_whisper_beam": 3,
    "agent_followup_seconds": 45,
    "tts_punct_guard": True,
    "tts_punct_retries": 1,
    "pc_control_enabled": True,
    "morning_enabled": True,
    "startup_greeting_enabled": True,
    "startup_greeting_question": True,
    "morning_city": "",
    "morning_music_enabled": True,
    "morning_music_auto": True,
    "morning_music_uri": "",
    "morning_music_volume": 45,
    "morning_news_count": 3,
    "confirm_sensitive": False,
    "min_rms": 28,
    "vad_threshold": 0.5,
    "debug": False,
    "opencode_timeout": 0,
    "opencode_warm_service": True,
    "opencode_only_free": True,
    "opencode_free_prefixes": ["nim/"],
    "opencode_screen_skip_prefixes": ["nim/"],
    "opencode_info_prefixes": ["opencode/"],
    "max_chefe_per_speech": 1,
    "mic_recycle_minutes": 0,
    "mic_frozen_seconds": 8,
}

SR = 16000
BLOCK = 1280          # 80 ms
VAD_FRAME = 480       # 30 ms
WAKE_WORD_MODEL = "hey_jarvis"

_print_lock = threading.Lock()
_MUTE_UNTIL = 0.0   # enquanto o Jarvis fala, o microfone fica mudo (nao ouvir a propria voz)
_STOP_SPEAKING = threading.Event()   # botao INTERROMPER do overlay
_STOP_LISTENING = threading.Event()  # botao PARAR da barrinha discreta de escuta
CTRL_PORT = 50508


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                cfg.update(json.load(f))
        except Exception as e:
            global CONFIG_ERROR
            CONFIG_ERROR = str(e)
    else:
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
    return cfg


CONFIG_ERROR = None
CFG = load_config()
DEBUG = bool(CFG.get("debug")) or ("--debug" in sys.argv)


def log(msg):
    line = "%s %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    with _print_lock:
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass
        if sys.stdout is not None and sys.stdout.isatty():
            try:
                print(line, flush=True)
            except Exception:
                pass


def debug(msg):
    if DEBUG:
        log("DEBUG " + msg)

def asks_question(text):
    """Retorna True apenas se a resposta do Jarvis terminar com uma pergunta (?)."""
    t = (text or "").strip()
    return bool(t) and t.rstrip().endswith("?")


def _excepthook(exc_type, exc, tb):
    try:
        log("ERRO NAO TRATADO: %s" % "".join(traceback.format_exception(exc_type, exc, tb)).replace("\n", " | "))
    except Exception:
        pass


def _thread_excepthook(args):
    try:
        log("ERRO NAO TRATADO (thread %s): %s" % (
            getattr(args.thread, "name", "?"),
            "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)).replace("\n", " | ")))
    except Exception:
        pass


sys.excepthook = _excepthook
try:
    threading.excepthook = _thread_excepthook
except Exception:
    pass


# ----------------------------------------------------------------------------
# Overlay (painel flutuante no topo da tela, processo overlay.py via UDP)
# ----------------------------------------------------------------------------
OVERLAY_PORT = 50505
_ov_sock = None


def ov_send(obj):
    global _ov_sock
    try:
        if _ov_sock is None:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setblocking(False)
            _ov_sock = s
        _ov_sock.sendto(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                        ("127.0.0.1", OVERLAY_PORT))
    except Exception:
        pass


def ov_norm(rms):
    return round(min(1.0, (max(0.0, float(rms)) / 3200.0) ** 0.55), 3)


def ov_level(who, rms):
    ov_send({"t": "lvl", "w": who, "v": ov_norm(rms)})


def ov_state(state):
    ov_send({"t": "state", "s": state})


def ov_cap(who, text):
    ov_send({"t": "cap", "who": who, "text": text or ""})


def ov_cap_live(text, full=None, progress=None):
    ov_send({"t": "cap_live", "who": "jarvis", "text": text or "",
             "full": full if full is not None else (text or ""), "progress": progress})


def extract_media(text):
    """Separa marcadores [[MIDIA: caminho_ou_url | titulo]] e markdown ![](url) do texto falado."""
    media = []

    def _add(src, title=""):
        src = (src or "").strip().strip('"').strip("'")
        if not src:
            return
        low = src.lower().split("?")[0]
        kind = "image"
        if any(low.endswith(ext) for ext in (".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".ogv")):
            kind = "video"
        if "youtube.com" in low or "youtu.be" in low:
            kind = "video"
        media.append({"kind": kind, "src": src, "title": (title or "").strip()})

    def repl(mid):
        raw = (mid.group(1) or "").strip()
        title = ""
        if "|" in raw:
            raw, title = [p.strip() for p in raw.split("|", 1)]
        _add(raw, title)
        return ""

    clean = re.sub(r"\[\[\s*MIDIA\s*:\s*(.+?)\s*\]\]", repl, text or "", flags=re.I | re.S)

    def repl_md(md):
        _add(md.group(2), md.group(1))
        return ""

    clean = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", repl_md, clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean, media[:4]


INFO_RE = re.compile(
    r"\b(o que e|o que sao|quem foi|quem e|me explica|me explique|me fala sobre|me fale sobre|"
    r"pesquisa|pesquisar|procura|procurar|me mostra|mostra|mostre|imagem|imagens|foto|fotos|video|videos|"
    r"noticia|noticias|como funciona|como e|onde fica|curiosidade|curiosidades|me conta sobre|"
    r"informacao|informacoes|resumo|me diz sobre|me diga sobre|me fala do|me fale do|me fala da|me fale da)\b"
)


def looks_like_info(command):
    n = normalize(strip_wake_phrase(command) or command)
    return bool(n and INFO_RE.search(n))


# ----------------------------------------------------------------------------
# Cerebro local (respostas aprendidas, sem gastar tokens)
# ----------------------------------------------------------------------------
_brain = None
_brain_lock = threading.Lock()


def get_brain():
    global _brain
    if _brain is not None:
        return _brain
    with _brain_lock:
        if _brain is not None:
            return _brain
        try:
            if not CFG.get("brain_enabled", True):
                return None
            from brain import LocalBrain
            _brain = LocalBrain(threshold=float(CFG.get("brain_threshold", 0.86)),
                                max_entries=int(CFG.get("brain_max_entries", 2000)))
        except Exception as e:
            log("Cerebro local indisponivel: %s" % e)
            _brain = None
        return _brain


def _warm_brain():
    b = get_brain()
    if b is not None:
        try:
            b.warmup()
            log("Cérebro local pronto (%d respostas aprendidas)" % b.count())
        except Exception:
            pass


def brain_search(command):
    b = get_brain()
    if b is None:
        return None, 0.0
    try:
        return b.search(command)
    except Exception as e:
        debug("brain search erro: %s" % e)
        return None, 0.0


def brain_store(command, answer, media=None):
    b = get_brain()
    if b is None:
        return False
    try:
        return b.store(command, answer, media)
    except Exception as e:
        debug("brain store erro: %s" % e)
        return False


def brain_clear():
    b = get_brain()
    if b is None:
        return 0
    try:
        return b.clear()
    except Exception:
        return 0


def _brain_count():
    b = get_brain()
    if b is None:
        return 0
    try:
        return b.count()
    except Exception:
        return 0


BRAIN_ACTION_RE = re.compile(
    r"\b(abre|abra|abrir|fecha|fechar|toca|tocar|play|pausa|pausar|coloca|bota|aumenta|aumentar|diminui|diminuir|"
    r"muda|mudar|troca|trocar|liga|ligar|desliga|desligar|cria|criar|crie|apaga|apagar|deleta|deletar|remove|remover|"
    r"salva|salvar|edita|editar|modifica|modificar|instala|instalar|desinstala|executa|executar|roda|rodar|inicia|"
    r"iniciar|reinicia|reiniciar|configura|configurar|cancela|cancelar|interrompe|interromper|bloqueia|bloquear|"
    r"trava|travar|verifica|verificar|checa|checar|baixa|baixar|envia|enviar|manda|mandar|agenda|agendar|lembra|"
    r"lembrar|anota|anotar|responde|responder)\b"
)
BRAIN_TIME_RE = re.compile(
    r"\b(agora|hoje|ontem|amanha|horas|hora|minuto|minutos|clima|temperatura|noticia|noticias|cotacao|dolar|euro|"
    r"placar|resultado|status|bateria|processo|processos|janela|janelas|tela|volume|tocando|musica|arquivo|arquivos|"
    r"pasta|pastas|memoria ram|cpu|disco|download|upload)\b"
)
BRAIN_QUESTION_RE = re.compile(
    r"\b(o que|que |quem|como|por que|porque|quando|onde|qual|quais|quanto|quantos|me explica|me explique|me fala|"
    r"me fale|me conta|me conte|me diz|me diga|me mostra|me mostre|pesquisa|pesquisar|procura|procurar|significa|"
    r"define|explica|explicar|fala sobre|fale sobre|conta sobre|historia|curiosidade|me ensina|me ensine)\b"
)


def brain_cacheable(command, spoken, media=None):
    """Só guarda respostas informativas/atemporais; nunca ações ou dados do estado atual do PC."""
    if not CFG.get("brain_enabled", True):
        return False
    n = normalize(strip_wake_phrase(command) or command)
    if not n or len(n) < 4 or len(n) > 220:
        return False
    if not spoken or len(spoken) < 2 or len(spoken) > 1500:
        return False
    low = spoken.lower()
    if low.startswith(("desculpe", "estou sem credito", "tarefa cancelada", "nao ha nenhuma tarefa", "erro")):
        return False
    if needs_confirmation(command):
        return False
    if BRAIN_ACTION_RE.search(n) or BRAIN_TIME_RE.search(n):
        return False
    if media:
        return True
    return bool(BRAIN_QUESTION_RE.search(n))


GAME_ANNOUNCE_TEXT = "Modo gamer ativado, chefe!"
GAME_ANNOUNCE_FLAG = os.path.join(TMP, "game_announce.ok")
# pausa manual (voz): supervisor nao reinicia o Jarvis enquanto este arquivo existir
GAME_MANUAL_FLAG = os.path.join(TMP, "game_mode_manual.flag")


def _announce_game_mode():
    """Fala o aviso de modo gamer (o supervisor pede antes de pausar o Jarvis para o jogo)."""
    try:
        log("Anunciando modo gamer: %s" % GAME_ANNOUNCE_TEXT)
        speak(GAME_ANNOUNCE_TEXT)
    except Exception as e:
        log("Falha ao anunciar modo gamer: %s" % e)
    finally:
        try:
            os.makedirs(TMP, exist_ok=True)
            with open(GAME_ANNOUNCE_FLAG, "w", encoding="utf-8") as f:
                f.write(str(time.time()))
        except Exception:
            pass


_CANCEL_TASK_FLAG = False
_CHAT_DIR = os.path.join(TMP, "chat")
_CHAT_LOCK = threading.Lock()
_CHAT_ACTIVE_ID = [None]   # id do pedido do chat CMD em andamento
_CHAT_SPOKE = [0]          # quantas respostas foram capturadas para o chat
_CHAT_SILENT = [0]         # >0 enquanto processa pedido do chat (responde so em texto, sem voz)
_ENGINE = [None]           # instancia do Engine, para o botao/UDP cancelar tambem a fila


_CANCEL_TASK_WORD_RE = re.compile(
    r"\b(missao|missoes|tarefa|tarefas|pesquisa|pesquisas|trabalho|trabalhos|processo|processos|comando|comandos|"
    r"agente|opencode|open code|coisa|coisas|tudo|isso)\b")
_CANCEL_TASK_NEAR_RE = re.compile(
    r"\b(cancela\w*|aborta\w*|interrompe\w*|para|parar|pare)\b(?:\s+\w+){0,4}\s+"
    r"\b(missao|missoes|tarefa|tarefas|pesquisa|pesquisas|trabalho|trabalhos|processo|processos|comando|comandos|"
    r"agente|opencode|open code|coisa|coisas|tudo|isso)\b")
_CANCEL_PROTECT_RE = re.compile(
    r"\b(musica|musicas|som|audio|spotify|video|videos|filme|filmes|serie|series|episodio|episodios|anime|animes|"
    r"playlist|playlists|faixa|faixas|download|downloads|baixar|baixamento|instalacao|instalar|desligamento|shutdown|"
    r"timer|alarme|lembrete|gravacao|chamada|ligacao|wifi|rede|bluetooth|bluetooh|tela|monitor|monitores|jogo|jogos|"
    r"partida|fila|impressao|radio|podcast|navegador|opera|janela|app|aplicativo|programa|tocar|play|pausar)\b")
_CANCEL_EXPLICIT_RE = re.compile(
    r"\b(cancela|cancelar|cancele|cancelem|cancelando|aborta|abortar|aborte|abortando|interrompe|interromper|"
    r"interrompa|interrompendo)\b")
_CANCEL_PARA_IMPERATIVE_RE = re.compile(
    r"\b(para|pare|parar)\s+(tudo|tudo isso|isso|isso ai|ai|de fazer|de pesquisar|de procurar|de buscar|de trabalhar|"
    r"de executar|de rodar|de continuar|de mexer|de pensar|com isso|com isso tudo|a missao|a tarefa|a pesquisa|"
    r"o trabalho|o processo|o comando)\b")
_CANCEL_NEG_RE = re.compile(
    r"\b(nao|nem|nunca|sem)\s+(cancela|cancelar|cancele|cancelando|aborta|abortar|aborte|interrompe|interromper|"
    r"interrompa|para|pare|parar)\b")
_CANCEL_POWER_RE = re.compile(
    r"(?:\b(desliga|desligar|desligue|shutdown|reinicia|reiniciar|reinicie|restart|reboot)\b.*"
    r"\b(pc|computador|windows|maquina|note|notebook)\b)"
    r"|(?:\b(pc|computador|windows|maquina|note|notebook)\b.*"
    r"\b(desliga|desligar|desligue|shutdown|reinicia|reiniciar|reinicie|restart|reboot)\b)")


def _is_cancel_command(n):
    """True se o texto normalizado pede para cancelar/interromper a tarefa atual.

    Tolera a gordura do Whisper ("cancelando senhor cancela a missao",
    "pesquisar velho olha isso aqui que devagar cancela", "para de fazer tudo..."),
    mas NAO confunde com midia/download/desligamento ("para a musica", "cancela o download",
    "cancela o desligamento") nem com negacao ("nao cancela")."""
    n = " ".join(str(n or "").split())
    if not n:
        return False
    words = n.split()
    if len(words) > 16:
        return False
    if _CANCEL_NEG_RE.search(n):
        return False
    if _CANCEL_POWER_RE.search(n):
        return False
    if _CANCEL_TASK_NEAR_RE.search(n):
        return True
    if _CANCEL_PARA_IMPERATIVE_RE.search(n):
        return True
    if re.fullmatch(r"(para|pare|parar)( ai)?", n):
        return True
    task_obj = bool(_CANCEL_TASK_WORD_RE.search(n))
    if _CANCEL_EXPLICIT_RE.search(n):
        if not task_obj and _CANCEL_PROTECT_RE.search(n):
            return False
        return True
    # "para ai" com gordura curta ("velho para ai"), sem objeto protegido
    if re.search(r"\b(para|pare|parar)\s+(ai|ai mesmo|isso|tudo)\b", n) \
            and not _CANCEL_PROTECT_RE.search(n):
        return True
    # "para" no fim de frase curta ("cancelando senhor para")
    if re.search(r"\b(para|pare|parar)$", n) and len(words) <= 6 and not _CANCEL_PROTECT_RE.search(n):
        return True
    return False


def _request_is_cancel(path):
    """Le um pedido do chat CMD sem consumir e diz se e pedido de cancelar."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = str(json.load(f).get("text") or "").strip()
    except Exception:
        return False
    if not text:
        return False
    return _is_cancel_command(normalize(strip_wake_phrase(text) or text))


def _chat_write(cid, lines, done):
    """Escreve a resposta do chat CMD de forma atomica."""
    try:
        os.makedirs(_CHAT_DIR, exist_ok=True)
        p = os.path.join(_CHAT_DIR, "res_%s.json" % cid)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"id": cid, "lines": lines, "done": done}, f, ensure_ascii=False)
        os.replace(tmp, p)
    except Exception as e:
        debug("chat write erro: %s" % e)


def _chat_read(cid):
    try:
        p = os.path.join(_CHAT_DIR, "res_%s.json" % cid)
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {"id": cid, "lines": [], "done": False}


def _chat_append(text):
    """Chamado pelo speak(): espelha a fala do Jarvis no chat CMD ativo."""
    cid = _CHAT_ACTIVE_ID[0]
    if not cid or not text:
        return
    with _CHAT_LOCK:
        _CHAT_SPOKE[0] += 1
        d = _chat_read(cid)
        lines = [x for x in d.get("lines") or [] if x]
        if not lines or lines[-1] != text:
            lines.append(text)
        _chat_write(cid, lines, False)


def _chat_finish(cid=None, text=None):
    cid = cid or _CHAT_ACTIVE_ID[0]
    if not cid:
        return
    with _CHAT_LOCK:
        # chat que ja saiu (arquivo removido pelo cliente) e que nao esta ativo: nao recria orfao
        if not os.path.exists(os.path.join(_CHAT_DIR, "res_%s.json" % cid)) and _CHAT_ACTIVE_ID[0] != cid:
            return
        d = _chat_read(cid)
        lines = [x for x in d.get("lines") or [] if x]
        if text and (not lines or lines[-1] != text):
            lines.append(text)
        _chat_write(cid, lines, True)
        if _CHAT_ACTIVE_ID[0] == cid:
            _CHAT_ACTIVE_ID[0] = None
            _CHAT_SPOKE[0] = 0


def _cancel_current_task(reason="botao"):
    """Cancela fala + tarefa OpenCode em andamento (pedido por voz/botao/chat)."""
    global _CANCEL_TASK_FLAG, _MUTE_UNTIL
    _STOP_SPEAKING.set()
    # libera o microfone na hora: se uma fala longa estava tocando, o mute durava o texto inteiro
    _MUTE_UNTIL = min(_MUTE_UNTIL, time.time() + 0.12)
    _CANCEL_TASK_FLAG = True
    eng = _ENGINE[0]
    had_job = bool(eng is not None and eng.job is not None and not eng.job["done"].is_set())
    cancelled = False
    try:
        cancelled = bool(cancel_opencode())
    except Exception:
        cancelled = False
    # So limpa sessao/fila do OpenCode quando havia tarefa de verdade. Interromper apenas a fala
    # (botao durante a resposta, "cancela" sem tarefa) NAO pode apagar o fio da conversa.
    if cancelled or had_job:
        try:
            _oc_interrupt_jarvis_sessions()
        except Exception as e:
            debug("OpenCode: falha ao interromper sessoes Jarvis: %s" % e)
        try:
            reset_session()
        except Exception as e:
            debug("reset_session apos cancelar tarefa falhou: %s" % e)
    if eng is not None:
        if eng.job is not None:
            eng.job["cancel_requested"] = True
        eng.queued_command = None
    try:
        global _pending_speech
        with _pending_lock:
            _pending_speech.clear()
    except Exception:
        pass
    # tira o overlay do estado "pensando" na hora (senao o botao/capsula ficam presos)
    ov_state("listening")
    if cancelled or had_job:
        log("Tarefa OpenCode cancelada (%s)" % reason)
    else:
        log("Interrupcao solicitada (%s); sem tarefa OpenCode ativa" % reason)
    return bool(cancelled or had_job)


def _control_server():
    """Escuta os botoes do overlay e o supervisor (UDP 50508)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", CTRL_PORT))
    except Exception as e:
        log("Controle de interrupcao indisponivel: %s" % e)
        return
    log("Controle de interrupcao ativo na porta %d" % CTRL_PORT)
    while True:
        try:
            data, _addr = s.recvfrom(2048)
            msg = json.loads(data.decode("utf-8", "replace"))
            if msg.get("t") == "stop":
                _cancel_current_task("botao overlay")
            elif msg.get("t") == "stop_listen":
                _STOP_LISTENING.set()
                log("Escuta cancelada pelo botao PARAR")
            elif msg.get("t") == "game_announce":
                threading.Thread(target=_announce_game_mode, daemon=True, name="game-announce").start()
            elif msg.get("t") == "agent_off":
                threading.Thread(target=_deactivate_agent_by_button, daemon=True, name="agent-off-btn").start()
            elif msg.get("t") == "ping" and msg.get("reply"):
                try:
                    rs = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    rs.sendto(json.dumps({"t": "pong"}).encode("utf-8"),
                              ("127.0.0.1", int(msg["reply"])))
                    rs.close()
                except Exception:
                    pass
        except Exception:
            pass


def ensure_overlay():
    """Sobe o processo do overlay se ainda nao estiver rodando (ele mesmo sai se a porta estiver ocupada)."""
    try:
        py = os.path.join(BASE, ".venv", "Scripts", "pythonw.exe")
        if not os.path.exists(py):
            py = sys.executable
        script = os.path.join(BASE, "overlay.py")
        if not os.path.exists(script):
            return
        subprocess.Popen([py, script], cwd=BASE, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        log("Overlay nao iniciou: %s" % e)


# ----------------------------------------------------------------------------
# MODO AGENTE: tela cheia estilo HUD do Homem de Ferro (agent_overlay.py)
# ----------------------------------------------------------------------------
_AGENT_MODE_ACTIVE = False
_AGENT_OVERLAY_PROC = [None]


def _agent_mode_command(n):
    """Retorna 'on', 'off' ou None olhando a frase normalizada."""
    if not (re.search(r"\b(?:modo\s+(?:(?:de|do|da)\s+)?agente|modo\s+(?:da|de)\s+gente|modo\s+agent|agent\s+mode)\b", n or "")
            or re.search(r"\bmodo\s+a\s+gente\s*$", n or "")):
        return None
    if re.search(r"\b(desativa\w*|desative|desativado|sair|sai|encerra\w*|fecha\w*|fechar|desliga\w*|desligar|"
                 r"parar|volta\w*|normal|tirar|tira|suspende\w*)\b", n or ""):
        return "off"
    return "on"


def _agent_deep_prompt(command):
    return ("[MODO AGENTE — foco total no chefe] O chefe ativou o modo agente e quer uma resposta completa, profunda e pratica. "
            "Se for pergunta ou conhecimento, explique com contexto, causas, consequencias, exemplos e detalhes uteis, "
            "sem markdown pesado. Se for tarefa, execute ate o fim usando todas as ferramentas necessarias "
            "(websearch/webfetch para pesquisar a fundo na internet, shell, arquivos, midia, etc.); nao pare no meio "
            "nem responda so um resumo raso. Se houver imagem, video ou arquivo relevante para mostrar, inclua no final "
            "[[MIDIA: caminho_ou_url | titulo curto]] para aparecer na tela cheia. Pedido do chefe: " + (command or ""))


def _close_agent_overlay():
    proc = _AGENT_OVERLAY_PROC[0]
    _AGENT_OVERLAY_PROC[0] = None
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.2)
                except Exception:
                    pass
        except Exception:
            pass
        try:
            if proc.poll() is None:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=6)
        except Exception:
            pass
    # garante que nenhum overlay do modo agente remanescente segure a porta 50505
    try:
        import psutil
        me = os.getpid()
        for p in psutil.process_iter(["name", "cmdline"]):
            try:
                if p.pid == me:
                    continue
                nm = (p.info.get("name") or "").lower()
                if nm not in ("python.exe", "pythonw.exe"):
                    continue
                cmd = " ".join(p.info.get("cmdline") or [])
                if "agent_overlay.py" in cmd:
                    p.kill()
            except Exception:
                pass
    except Exception:
        pass


def _ensure_agent_overlay():
    try:
        # fecha o overlay normal (dynamic island) para liberar a porta 50505
        ov_send({"t": "quit"})
        time.sleep(0.35)
        script = os.path.join(BASE, "agent_overlay.py")
        if not os.path.exists(script):
            log("Modo agente: agent_overlay.py nao encontrado")
            return False
        py = os.path.join(BASE, ".venv", "Scripts", "pythonw.exe")
        if not os.path.exists(py):
            py = sys.executable
        proc = subprocess.Popen([py, script], cwd=BASE, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _AGENT_OVERLAY_PROC[0] = proc
        time.sleep(1.25)
        log("Modo agente: overlay em tela cheia iniciado (pid=%d)" % proc.pid)
        return True
    except Exception as e:
        log("Modo agente: falha ao iniciar overlay: %s" % e)
        return False


def _enter_agent_mode():
    global _AGENT_MODE_ACTIVE
    if _AGENT_MODE_ACTIVE:
        return
    _AGENT_MODE_ACTIVE = True
    log("Modo agente ativado (tela cheia, foco total)")
    _ensure_agent_overlay()
    try:
        ov_state("listening")
    except Exception:
        pass


def _exit_agent_mode():
    global _AGENT_MODE_ACTIVE
    was = _AGENT_MODE_ACTIVE
    _AGENT_MODE_ACTIVE = False
    _close_agent_overlay()
    time.sleep(0.25)
    try:
        ensure_overlay()
    except Exception as e:
        debug("ensure_overlay ao sair do modo agente: %s" % e)
    time.sleep(0.55)
    try:
        ov_state("listening")
    except Exception:
        pass
    if was:
        log("Modo agente desativado; overlay normal restaurado")


def _deactivate_agent_by_button():
    if not _AGENT_MODE_ACTIVE:
        return
    _exit_agent_mode()
    try:
        speak("Modo agente desativado, chefe. Voltando ao normal.")
    except Exception as e:
        log("Modo agente: fala de saida falhou: %s" % e)
    try:
        eng = _ENGINE[0]
        if eng is not None:
            eng.follow_until = 0.0
    except Exception:
        pass


# ----------------------------------------------------------------------------
# Texto / idioma
# ----------------------------------------------------------------------------
WAKE_RE = re.compile(
    r"\b(jarvis|jarves|jarvez|jarvi|jarvy|jarvs|jarviz|jervis|jerviz|jerves|jervys|jervi|"
    r"garvis|garves|garvez|garvi|garvy|garvys|garvus|garvos|graves|gravis|gravez|"
    r"garbs|garbas|gervis|gerves|gabs|gabis|gabes|jabs|jabis|jabes|"
    r"carvis|carves|karvis|karves|jarbas|jarba|jarbaz|jarbos|jarbis|jarbs|jardis|jarls|jarles|"
    r"jarris|jariz|jaris|javis|javes|jharvis|charvis|xarvis|"
    r"ferus|feros|ferrus|ferrus|ferris|feruz|ferusz)\b"
)


def _lev1(a, b):
    """True se a distancia de edicao entre a e b for <= 1."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(1 for x, y in zip(a, b) if x != y) <= 1
    if la > lb:
        a, b = b, a
        la, lb = lb, la
    i = j = 0
    diff = 0
    while i < la and j < lb:
        if a[i] == b[j]:
            i += 1
            j += 1
        else:
            diff += 1
            if diff > 1:
                return False
            j += 1
    return True


def is_wake_word(word):
    """Reconhece 'Jarvis' e variacoes comuns que o Whisper escreve em portugues."""
    n = normalize(word)
    if not n:
        return False
    if WAKE_RE.search(n):
        return True
    # Whisper as vezes junta "Jarvis" com a palavra seguinte ("Jervisque", "Jarvisque")
    for t in ("jarvis", "jervis", "jarves", "jarvez", "jarvs", "garvis", "garves", "gervis"):
        if n.startswith(t) and len(n) <= len(t) + 4:
            return True
    if 4 <= len(n) <= 8:
        for t in ("jarvis", "jervis", "jarvs", "garvis", "garves", "gerves"):
            if _lev1(n, t):
                return True
    # G/C/K no lugar do J (Whisper as vezes ouve "Garves", "Carvis")
    if re.match(r"^[jgck](ar|er)v(i|e|y|is|es|iz|ez|us|os|a|o)$", n):
        return True
    return False

WEEKDAYS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho",
          "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]

FILLERS = {"ei", "oi", "ola", "hey", "por", "favor", "gentileza", "me", "e", "ai", "o", "a"}


def normalize(s):
    s = (s or "").lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def has_wake_leading(text, max_idx=7):
    """True se a palavra de ativacao aparece nas primeiras 8 palavras da frase."""
    words = (text or "").split()
    for w in words[:max_idx + 1]:
        if is_wake_word(w):
            return True
    return False


def strip_wake_phrase(text):
    """Remove a palavra de ativacao de onde ela estiver (inicio, meio ou fim) e devolve o comando.

    - "Jarvis, bom dia" / "Bom dia, Jarvis" -> "bom dia" / "Bom dia"
    - "Por que que o Jarvis para de me escutar?" -> pergunta inteira sem o "Jarvis"
    - "... testar, Jarvis!" (frase longa com o nome so no fim, sem nada depois) -> chamado puro: ""
    """
    words = (text or "").split()
    idx = None
    for i, w in enumerate(words[:8]):
        if is_wake_word(w):
            idx = i
            break
    if idx is not None:
        def _clean(seq):
            out = [w.strip(" ,.;:!?-") for w in seq]
            return [w for w in out if w]
        before = _clean(words[:idx])
        # tira TODAS as ocorrencias da palavra de ativacao ("Jarvis. Jarvis." nao deixa sobra)
        after = _clean([w for w in words[idx + 1:] if not is_wake_word(w)])
        if idx >= 4 and not after:
            # "Mas antes deixa eu testar, Jarvis!" -> chamou o Jarvis; nao usa o que veio antes
            return ""
        words = before + after
    else:
        words = [w.strip(" ,.;:!?-") for w in words]
        words = [w for w in words if w]
    while words:
        w0 = normalize(words[0])
        if w0 == "por":
            # mantem "por que...?"; so tira "por favor"
            if len(words) > 1 and normalize(words[1]) == "favor":
                words = words[2:]
                continue
            break
        if w0 in FILLERS:
            words.pop(0)
            continue
        break
    return " ".join(words).strip()


def time_text(dt):
    h, m = dt.hour, dt.minute
    if m == 0:
        return ("É 1 hora em ponto" if h == 1 else "São %d horas em ponto" % h)
    mm = "1 minuto" if m == 1 else "%d minutos" % m
    if h == 1:
        return "É 1 hora e %s" % mm
    return "São %d horas e %s" % (h, mm)


def date_text(dt):
    return "%s, %d de %s de %d" % (WEEKDAYS[dt.weekday()], dt.day, MONTHS[dt.month - 1], dt.year)


def greeting_response(phrase, now):
    n = normalize(phrase)
    if re.search(r"\b(bom dia|boa tarde|boa noite)\b", n):
        m = re.search(r"\b(bom dia|boa tarde|boa noite)\b", n)
        g = m.group(1)
        g = {"bom dia": "Bom dia", "boa tarde": "Boa tarde", "boa noite": "Boa noite"}[g]
        return "%s, chefe! Hoje é %s. Em que posso ser útil?" % (g, date_text(now))
    return "Oi, chefe! Em que posso ajudar?"


def _is_fresh_boot(max_uptime_seconds=180):
    """Retorna True apenas se o Windows foi iniciado ha pouco tempo."""
    try:
        if sys.platform == "win32":
            import ctypes
            uptime_ms = ctypes.windll.kernel32.GetTickCount64()
            return (float(uptime_ms) / 1000.0) <= float(max_uptime_seconds)
    except Exception as e:
        debug("falha ao checar uptime do Windows: %s" % e)
    return False


def _startup_greeting(force=False):
    """Saudacao apenas na inicializacao recente do PC (ou se force=True)."""
    if not force and not CFG.get("startup_greeting_enabled", True):
        return False
    if not force and not _is_fresh_boot(max_uptime_seconds=180):
        log("Saudacao ignorada: PC ja estava ligado ha mais de 3 minutos.")
        return False
    now = datetime.datetime.now()
    if 5 <= now.hour < 12:
        phrase = "bom dia"
    elif 12 <= now.hour < 18:
        phrase = "boa tarde"
    else:
        phrase = "boa noite"
    message = greeting_response(phrase, now)
    if not CFG.get("startup_greeting_question", True):
        message = re.sub(r"\s*Em que posso ser útil\?\s*$", "", message).strip()
    try:
        log("Saudacao de inicializacao habilitada")
        speak(message)
        return True
    except Exception as e:
        log("Falha na saudacao de inicializacao: %s" % e)
        return False


LOCAL_SITES = [
    ("instagram", "https://www.instagram.com/", "Instagram"),
    ("whatsapp", "https://web.whatsapp.com/", "WhatsApp"),
    ("youtube", "https://www.youtube.com/", "YouTube"),
    ("gmail", "https://mail.google.com/", "Gmail"),
    ("email", "https://mail.google.com/", "e-mail"),
    ("outlook", "https://outlook.live.com/", "Outlook"),
    ("google", "https://www.google.com/", "Google"),
    ("twitter", "https://x.com/", "X"),
    ("tiktok", "https://www.tiktok.com/", "TikTok"),
    ("github", "https://github.com/", "GitHub"),
    ("netflix", "https://www.netflix.com/", "Netflix"),
("crunchyroll", "https://www.crunchyroll.com/pt-br", "Crunchyroll"),
    ("chatgpt", "https://chatgpt.com/", "ChatGPT"),
    ("spotify", "https://open.spotify.com/", "Spotify"),
    ("navegador", "https://www.google.com/", "navegador"),
    ("opera", "https://www.google.com/", "Opera"),
    ("amazon", "https://www.amazon.com.br/", "Amazon"),
    ("mercado livre", "https://www.mercadolivre.com.br/", "Mercado Livre"),
    ("reddit", "https://www.reddit.com/", "Reddit"),
    ("twitch", "https://www.twitch.tv/", "Twitch"),
    ("linkedin", "https://www.linkedin.com/", "LinkedIn"),
    ("pinterest", "https://www.pinterest.com/", "Pinterest"),
    ("wikipedia", "https://pt.wikipedia.org/", "Wikipédia"),
    ("telegram", "https://web.telegram.org/", "Telegram"),
    ("discord", "https://discord.com/app", "Discord"),
    ("steam", "https://store.steampowered.com/", "Steam"),
    ("epic games", "https://store.epicgames.com/", "Epic Games"),
    ("globoplay", "https://globoplay.globo.com/", "Globoplay"),
    ("prime video", "https://www.primevideo.com/", "Prime Video"),
    ("disney plus", "https://www.disneyplus.com/", "Disney+"),
    ("crunchyroll", "https://www.crunchyroll.com/", "Crunchyroll"),
    ("ifood", "https://www.ifood.com.br/", "iFood"),
    ("uber", "https://www.uber.com/br/pt-br/", "Uber"),
    ("maps", "https://www.google.com/maps", "Google Maps"),
    ("drive", "https://drive.google.com/", "Google Drive"),
    ("docs", "https://docs.google.com/", "Google Docs"),
    ("nasa", "https://www.nasa.gov/", "NASA"),
    ("correios", "https://www.correios.com.br/", "Correios"),
    ("caixa", "https://www.caixa.gov.br/", "Caixa"),
    ("nubank", "https://nubank.com.br/", "Nubank"),
    ("bing", "https://www.bing.com/", "Bing"),
    ("chatgpt", "https://chatgpt.com/", "ChatGPT"),
]
LOCAL_APPS = [
    ("calculadora", ["calc.exe"], "calculadora"),
    ("bloco de notas", ["notepad.exe"], "Bloco de Notas"),
    ("notepad", ["notepad.exe"], "Bloco de Notas"),
    ("paint", ["mspaint.exe"], "Paint"),
    ("explorador de arquivos", ["explorer.exe"], "Explorador de Arquivos"),
    ("explorer", ["explorer.exe"], "Explorador de Arquivos"),
    ("gerenciador de tarefas", ["taskmgr.exe"], "Gerenciador de Tarefas"),
    ("prompt de comando", ["cmd.exe"], "Prompt de Comando"),
    ("cmd", ["cmd.exe"], "Prompt de Comando"),
    ("powershell", ["powershell.exe"], "PowerShell"),
    ("painel de controle", ["control.exe"], "Painel de Controle"),
]


def split_compound(command):
    """Separa uma frase com varias missoes ("abre o Spotify e da play") em partes com verbo de acao."""
    verbo = r"\b(abr\w*|toc\w*|coloc\w*|pesquis\w*|procur\w*|fech\w*|play|dar?\s+play|d[aá]\s+play|pausa\w*|volt\w*|pr[oó]xim\w*|tela cheia|volume)\b"
    txt = (command or "").strip()
    partes = re.split(r"[,;]?\s+(?:e depois|depois|e também|e tambem|e aí|e ai|e)\s+", txt, flags=re.I)
    partes = [p.strip() for p in partes if p and p.strip()]
    if len(partes) < 2 or not all(re.search(verbo, normalize(p)) for p in partes):
        return [txt]
    return partes


_INTERJ_LEAD = re.compile(
    r"^(?:(?:ah|eh|h[a\u00e3]|hum+|tipo|ent[\u00e3a]o|olha|olhe|oh|[o\u00f3]|poxa|p[o\u00f4]|nossa|meu deus|cara|mano|v[\u00e9e]i|velho|"
    r"porra|caralho|merda|cacete|t[\u00f4o]|t[\u00e1a])(?:[\s,.!?;:\-]+|$))+", re.I)
_INTERJ_TAIL = re.compile(
    r"(?:[\s,]+(?:cara|mano|v[\u00e9e]i|velho|ent[\u00e3a]o|t[\u00e1a]|ok|okay|beleza|n[\u00e9e]|entendeu|por favor))+[\s.!?]*$", re.I)


def _strip_interjections(text):
    """'Ah, entao, pausa a musica, cara' -> 'pausa a musica'. Nao mexe em 'nao'/'sim' nem esvazia a frase."""
    t = str(text or "").strip()
    if not t:
        return t
    m = _INTERJ_LEAD.match(t)
    if m and m.end() < len(t):
        rest = t[m.end():].strip()
        if len(normalize(rest)) >= 2:
            t = rest
    m2 = _INTERJ_TAIL.search(t)
    if m2 and m2.start() > 0:
        rest = t[:m2.start()].strip(" ,.!?;:-")
        if len(normalize(rest)) >= 2:
            t = rest
    return t


def apply_aliases(command):
    """Troca o que voce fala pelo comando que voce quer (apelidos.json, editavel por voce)."""
    try:
        with open(os.path.join(BASE, "apelidos.json"), "r", encoding="utf-8") as f:
            aliases = json.load(f)
    except Exception:
        return command
    out = command or ""
    for spoken, meant in sorted(aliases.items(), key=lambda kv: -len(kv[0])):
        if spoken and meant:
            out = re.sub(r"\b%s\b" % re.escape(spoken), meant, out, flags=re.I)
    return out


APP_URIS = [
    ("spotify", "spotify:"),
    ("discord", "discord://"),
    ("steam", "steam://open/main"),
    ("telegram", "tg://"),
    ("whatsapp", "whatsapp://"),
]


def _open_local_target(target):
    """Abre sites e programas conhecidos localmente, sem esperar o OpenCode."""
    raw = (target or "").strip().lower()
    t = normalize(target)
    if not t:
        return None
    cr = _fast_crunchyroll_rule(t)
    if cr is not None and re.search(r"\bcrunchy\s*roll\b", t):
        try:
            return run_local_action(cr, target)
        except Exception as e:
            debug("abrir busca Crunchyroll falhou: %s" % e)
    md = re.search(r"\b((?:[a-z0-9-]+\.)+[a-z]{2,}(?:\.[a-z]{2,})?(?:/[^\s]*)?)", raw)
    if md:
        try:
            import webbrowser
            webbrowser.open("https://" + md.group(1), new=2)
            return "Pronto, chefe! O site já está abrindo."
        except Exception:
            pass
    # apps instalados primeiro (protocolo do Windows); so cai para o site se o app nao existir
    for key, uri in APP_URIS:
        if re.search(r"\b%s\b" % re.escape(key), t):
            try:
                os.startfile(uri)
                return "Pronto, chefe! O %s já está abrindo." % key.title()
            except Exception:
                break
    for key, url, pretty in LOCAL_SITES:
        if re.search(r"\b%s\b" % re.escape(key), t):
            try:
                import webbrowser
                webbrowser.open(url, new=2)
                return "Pronto, chefe! O %s já está abrindo." % pretty
            except Exception:
                return None
    for key, cmd, pretty in LOCAL_APPS:
        if re.search(r"\b%s\b" % re.escape(key), t):
            try:
                subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                return "Feito, chefe. O %s já está abrindo." % pretty
            except Exception:
                return None
    if re.search(r"\b(configuracoes|settings)\b", t):
        try:
            os.startfile("ms-settings:")
            return "Pronto, chefe. As configurações já estão abrindo."
        except Exception:
            return None
    return None


CONFIRM_RE = re.compile(
    r"\b(programa|programar|programacao|codigo|script|software|aplicativo|app|python|powershell|bat|cmd|"
    r"compilar|build|instalar|desinstalar|configurar|configuracao|mexer|modificar|alterar|editar|criar|"
    r"apagar|deletar|remover|salvar|escrever|executar|rodar|sistema|registro|servico|driver|jarvis|jarbas|"
    r"opencode|agente|prompt|treinar|repositorio|projeto|terminal|arquivo|pasta|diretorio|site|html|css|"
    r"javascript|node|git)\b"
)


def needs_confirmation(command):
    """Tarefas de programacao / mexer no sistema pedem confirmacao antes de executar (desligado por padrao)."""
    if not CFG.get("confirm_sensitive", False):
        return False
    n = normalize(strip_wake_phrase(command) or command)
    return bool(n and CONFIRM_RE.search(n))


_APP_VOL_RE = re.compile(r"\b(spotify|discord|whatsapp|opera gx|opera|navegador web|navegador|chrome|edge)\b")
_APP_VOL_EXCLUDE_RE = re.compile(
    r"\b(toca|tocar|play|pausa|pausar|proxima|proximo|anterior|volta|voltar|abre|abrir|fecha|fechar|"
    r"curte|curtir|playlist|pesquisa|pesquisar|procura|procurar|busca|buscar)\b")


def _ov_volume_hud(info):
    """Manda o overlay mostrar a animacao de volume do app (HUD de vidro)."""
    try:
        ov_send({"t": "vol", "app": info.get("label") or "App",
                 "level": float(info.get("volume", 0.0)), "muted": bool(info.get("mute"))})
    except Exception as e:
        debug("overlay vol falhou: %s" % e)


def _app_volume_phrase(info, label=None, unmute=False):
    label = label or info.get("label") or "App"
    lvl = int(info.get("level", 0))
    if info.get("mute"):
        return "%s no mudo, chefe." % label
    if unmute:
        return "Som do %s de volta, em %d%%, chefe." % (label, lvl)
    return "%s em %d%%, chefe." % (label, lvl)


def _local_app_volume(n):
    """Volume SO de um app (ex.: Spotify), sem mexer no volume geral do PC. None = nao e pedido de volume de app."""
    m = _APP_VOL_RE.search(n)
    if not m or _APP_VOL_EXCLUDE_RE.search(n):
        return None
    app = m.group(1)
    if app == "opera gx":
        app = "opera"
    words = n.split()
    mute_re = r"\b(mudo|muta|mutar|mute|silencia|silenciar|silencie|sem som|tira o som|tirar o som|desliga o som|desligar o som|desliga o audio|desligar o audio|corta o som|cortar o som|desmuta|desmutar|desilencia|desilenciar|tira o mudo|tirar o mudo|volta o som|voltar o som|liga o som|reativa)\b"
    unmute_re = r"\b(desmuta|desmutar|desilencia|desilenciar|tira o mudo|tirar o mudo|sem mudo|volta o som|voltar o som|liga o som|reativa)\b"
    has_mute_word = bool(re.search(mute_re, n))
    has_vol = bool(re.search(r"\b(volume|som)\b", n))
    up = bool(re.search(r"\b(aumenta|aumentar|sobe|subir|eleva|elevar)\b", n))
    down = bool(re.search(r"\b(abaixa|abaixar|baixa|baixar|diminui|diminuir|reduz|reduzir)\b", n))
    pct = None
    mp = re.search(r"\b(\d{1,3})\s*(?:%|por\s*cento|porcento)(?!\w)", n)
    if not mp:
        mp = re.search(r"\b(?:em|para|pra|a|no|de)\s+(\d{1,3})\b", n)
    if not mp:
        # o normalize() remove o '%': "spotify 100%" chega aqui como "spotify 100"
        mp = re.search(r"(?:^|\s)(\d{1,3})\s*$", n)
    if mp:
        try:
            pct = max(0, min(100, int(mp.group(1))))
        except Exception:
            pct = None
    if "metade" in words and pct is None:
        pct = 50
    if re.search(r"\b(zera|zerar|zerado|no zero|em zero)\b", n) and not has_mute_word:
        pct = 0
    if re.search(r"\b(maximo|maxima|max|tudo)\b", n) and (has_vol or up or re.search(r"\b(deixa|deixar|coloca|colocar|poe|por|bota|botar)\b", n)) and not has_mute_word:
        pct = 100
    # "aumenta o spotify em 10" = +10 pontos; "aumenta o spotify para 50" / "coloca em 50" = nivel 50
    set_verb = bool(re.search(r"\b(coloca|colocar|deixa|deixar|deixe|poe|por|bota|botar|ajusta|ajustar|define|definir|"
                              r"muda|mudar|seta|setar|para|pra)\b", n))
    delta_pct = None
    if (up or down) and not set_verb and pct is not None:
        delta_pct = pct if up else -pct
        pct = None
    if not (has_mute_word or has_vol or up or down or pct is not None or delta_pct is not None):
        return None
    # comando curto ("aumenta o spotify") ou que fala de volume/som/mudo/percentual
    if not (has_mute_word or has_vol or pct is not None or len(words) <= 7):
        return None
    try:
        import pc_control as pc
    except Exception as e:
        debug("pc_control indisponivel para volume do app: %s" % e)
        return None
    # pergunta simples: "qual o volume do spotify?"
    if not (has_mute_word or up or down or pct is not None) and has_vol and re.search(r"\b(qual|quanto|como|ta|esta)\b", n):
        info = pc.app_volume_get(app)
        if not info and app == "spotify":
            info = _spotify_api_volume_info()
        if not info:
            return "Nao achei o %s com som ativo agora, chefe." % app.title()
        _ov_volume_hud(info)
        return _app_volume_phrase(info) if not info.get("mute") else "Spotify no mudo, chefe."
    info = None
    unmute = False
    if has_mute_word:
        unmute = bool(re.search(unmute_re, n))
        info = pc.app_volume_set(app, mute=(not unmute))
    else:
        want_level = pct
        want_delta = delta_pct
        if want_level is None and want_delta is None and (up or down):
            intensity = 10
            if re.search(r"\b(muito|bastante|bem|logo|bastante)\b", n):
                intensity = 20
            if re.search(r"\b(pouco|pouquinho|pouca|um pouco|levemente|de leve)\b", n):
                intensity = 5
            want_delta = intensity if up else -intensity
        info = pc.app_volume_set(app, level=want_level, delta=want_delta)
        if info is None and app == "spotify":
            # reserva: controle de volume do proprio Spotify (Spotify Connect), mesmo sem sessao no mixer do Windows
            info = _spotify_api_volume_info(level=want_level, delta=want_delta)
    if info is None:
        return "Nao achei o %s com som ativo agora, chefe." % app.title()
    _ov_volume_hud(info)
    return _app_volume_phrase(info, unmute=unmute)


def _spotify_api_volume_info(level=None, delta=None):
    """Volume do Spotify pela API (Spotify Connect): funciona mesmo pausado ou sem sessao no mixer do Windows.
    Devolve dict no formato do pc_control.app_volume_get ou None."""
    try:
        from jarvis_tools import _spotify as _sp
        res = _sp.player_volume(percent=level, delta=delta)
    except Exception as e:
        debug("spotify api volume falhou: %s" % e)
        return None
    if not res or not res.get("ok"):
        return None
    lvl = max(0, min(100, int(res.get("level", 0))))
    return {"app": "spotify", "label": "Spotify", "level": lvl, "volume": lvl / 100.0, "mute": False,
            "process": "Spotify.exe", "sessions": 0, "device": res.get("device") or "Spotify", "via": "spotify_api"}


def _local_system_volume(n):
    """Volume GERAL do Windows: porcentagem exata ('coloca o volume em 40%'), sobe/abaixa e mudo."""
    if not re.search(r"\b(volume|som|windows|computador|pc)\b", n) and not re.search(r"\b(mudo|muta|mutar|mute|silencia|silenciar|silencie|desmuta|desmutar|desilencia|desilenciar)\b", n):
        return None
    try:
        import pc_control as pc
    except Exception as e:
        debug("pc_control indisponivel para volume do Windows: %s" % e)
        return None
    mute_re = r"\b(mudo|muta|mutar|mute|silencia|silenciar|silencie|sem som|tira o som|tirar o som|desliga o som|desligar o som|desliga o audio|desligar o audio|corta o som|cortar o som|desmuta|desmutar|desilencia|desilenciar|tira o mudo|tirar o mudo|volta o som|voltar o som|liga o som|reativa)\b"
    unmute_re = r"\b(desmuta|desmutar|desilencia|desilenciar|tira o mudo|tirar o mudo|sem mudo|volta o som|voltar o som|liga o som|reativa)\b"
    mute_m = re.search(mute_re, n)
    up = bool(re.search(r"\b(aumenta|aumentar|sobe|subir|eleva|elevar)\b", n))
    down = bool(re.search(r"\b(diminui|diminuir|abaixa|abaixar|baixa|baixar|reduz|reduzir)\b", n))
    set_verb = bool(re.search(r"\b(coloca|colocar|deixa|deixar|deixe|poe|bota|botar|ajusta|ajustar|define|definir|muda|mudar|seta|setar)\b", n))
    words = n.split()
    # ---- mudo / desmudo ----
    if mute_m:
        unmute = bool(re.search(unmute_re, n))
        info = pc.system_volume_set(mute=(not unmute))
        if not info:
            return "Nao consegui acessar o volume geral do Windows, chefe."
        _ov_volume_hud(info)
        if info.get("mute"):
            return "Windows no mudo, chefe."
        return "Som do Windows de volta, em %d%%, chefe." % int(info.get("level", 0))
    # ---- porcentagem / nivel exato ----
    m_para = re.search(r"\b(?:para|pra)\s+(\d{1,3})\b", n)
    m_em = re.search(r"\b(?:em|de)\s+(\d{1,3})\b", n)
    m_no = re.search(r"\b(?:no|na|ao|a)\s+(\d{1,3})\b", n)
    m_pct = re.search(r"\b(\d{1,3})\s*(?:%|por\s*cento|porcento)(?!\w)", n)
    m_solto = re.search(r"(?:^|\s)(\d{1,3})\s*$", n)
    target = None
    delta = None
    if m_para:
        target = int(m_para.group(1))
    elif m_em:
        if (up or down) and not set_verb:
            delta = -int(m_em.group(1)) if down else int(m_em.group(1))  # "aumenta em 10%" = +10 pontos
        else:
            target = int(m_em.group(1))
    elif m_no:
        target = int(m_no.group(1))
    elif m_pct:
        if (up or down) and not set_verb:
            delta = -int(m_pct.group(1)) if down else int(m_pct.group(1))
        else:
            target = int(m_pct.group(1))
    elif m_solto:
        if (up or down) and not set_verb:
            delta = -int(m_solto.group(1)) if down else int(m_solto.group(1))
        else:
            target = int(m_solto.group(1))
    elif "metade" in words:
        target = 50
    elif re.search(r"\b(maximo|maxima|max|tudo|100)\b", n):
        target = 100
    elif re.search(r"\b(minimo|minima|zerado|zera|zero|mudo total|sem som)\b", n):
        target = 0
    if target is None and delta is None:
        if not (up or down):
            return None
        intensity = 10
        if re.search(r"\b(muito|bastante|bem|logo)\b", n):
            intensity = 20
        if re.search(r"\b(pouco|pouquinho|pouca|um pouco|levemente|de leve)\b", n):
            intensity = 5
        delta = intensity if up else -intensity
    info = None
    if target is not None:
        info = pc.system_volume_set(level=max(0, min(100, int(target))))
    elif delta is not None:
        info = pc.system_volume_set(delta=int(delta))
    if not info:
        return "Nao consegui acessar o volume geral do Windows, chefe."
    _ov_volume_hud(info)
    if info.get("mute"):
        return "Windows no mudo, chefe."
    return "Volume do Windows em %d%%, chefe." % int(info.get("level", 0))


_MESSAGES_APPS = (("whatsapp", r"\b(whatsapp|zap|whats)\b"),
                  ("instagram", r"\b(instagram|insta|direct|directs|dms?)\b"),
                  ("discord", r"\b(discord)\b"))
_MESSAGES_SEND_RE = re.compile(
    r"\b(manda|mandar|envia|enviar|responde|responder|digita|digitar|escreve|escrever|abre|abrir|"
    r"fecha|fechar|silencia|silenciar|muta|mutar|apaga|apagar)\b")
_MESSAGES_CHECK_RE = re.compile(
    r"\b(olha|olhar|olhei|ve|ver|checa|checar|checou|confere|conferir|tem|chegou|chegaram|nova|novas|"
    r"nao lidas?|quais|alguma|alguem|mostra|mostrar|o que|le|ler|verifica|verificar)\b")
# frases que NAO sao pedido de checar mensagens (negacao / "nada a ver")
_MESSAGES_NEG_RE = re.compile(
    r"\b(nada a ver|nada haver|nada relacionado|nao tem nada a ver|nao tem nada haver|nao e sobre|nao foi sobre|"
    r"nao falei|nao estou falando|nao to falando|nao to perguntando|esquece|esqueca|deixa pra la|deixa para la|"
    r"nao quero|nao precisa|sem falar em|diferente de|nao tem mensagem|nao era mensagem)\b")


def _messages_query(n):
    """Retorna a lista de apps para checar ([] = todos) ou None se nao for pedido de leitura de mensagens."""
    if _MESSAGES_SEND_RE.search(n) or _MESSAGES_NEG_RE.search(n):
        return None
    apps = []
    for name, pat in _MESSAGES_APPS:
        if re.search(pat, n) and name not in apps:
            apps.append(name)
    has_word = bool(re.search(r"\b(mensage\w*|notificac\w*|direct|directs|dms?|inbox|zap)\b", n))
    if not apps and not has_word:
        return None
    if not apps and re.search(r"\b(zap)\b", n):
        apps.append("whatsapp")
    if not _MESSAGES_CHECK_RE.search(n):
        return None
    return apps


def _local_messages_command(n):
    apps = _messages_query(n)
    if apps is None:
        return None
    try:
        import message_center
        res = message_center.check_unread(apps or None)
    except Exception as e:
        log("check_messages falhou: %s" % e)
        return "Nao consegui olhar as mensagens agora, chefe."
    summary = re.sub(r"\s+", " ", str(res.get("summary") or "")).strip()
    if not summary:
        summary = "Nao consegui olhar as mensagens agora, chefe."
    try:
        # guarda o ultimo check COM mensagens (em memoria) para responder "de quem e essa mensagem?"
        svcs = res.get("services") or {}
        if any(isinstance(v, dict) and (v.get("items") or []) for v in svcs.values()):
            _LAST_MESSAGES["ts"] = time.time()
            _LAST_MESSAGES["res"] = res
    except Exception as e:
        debug("guardar ultimo check falhou: %s" % e)
    try:
        _set_local_info({"title": "Mensagens", "kind": "messages", "text": summary, "media": [],
                         "services": res.get("services") or {}})
    except Exception as e:
        debug("info de mensagens falhou: %s" % e)
    return summary


def _msg_count_pt(n):
    n = int(n or 1)
    return "uma mensagem" if n == 1 else ("duas mensagens" if n == 2 else "%d mensagens" % n)


_LAST_MSG_ASK_RE = re.compile(
    r"\b(mensagem|mensagens|quem mandou|quem enviou|quem escreveu|quem falou|de quem|quem era|quem e|"
    r"o que (ela|ele) (disse|mandou|escreveu)|qual (era )?a mensagem)\b")
_LAST_MSG_NEW_RE = re.compile(
    r"\b(olha|olhar|checa|checar|confere|conferir|verifica|verificar|tem|chegou|chegaram|nova|novas|"
    r"nao lidas?|de novo|outra vez|novamente|atualiza|atualizar|agora)\b")


def _local_last_message_answer(n):
    """Responde 'de quem e essa mensagem?' usando o ultimo check de mensagens (sem tela/OpenCode)."""
    res = _LAST_MESSAGES.get("res")
    if not res or (time.time() - float(_LAST_MESSAGES.get("ts") or 0.0)) > 300.0:
        return None
    if not _LAST_MSG_ASK_RE.search(n) or _LAST_MSG_NEW_RE.search(n):
        return None
    if _MESSAGES_SEND_RE.search(n) or _MESSAGES_NEG_RE.search(n):
        return None
    services = res.get("services") or {}
    by_service = []
    for key, label in (("whatsapp", "WhatsApp"), ("instagram", "Instagram"), ("discord", "Discord")):
        st = services.get(key) or {}
        if not isinstance(st, dict) or not st.get("ok"):
            continue
        names = []
        for it in (st.get("items") or [])[:2]:
            nm = str(it.get("name") or "").strip() or "alguem"
            cnt = int(it.get("count") or 1)
            if key != "instagram" and cnt > 1:
                nm += " (%s)" % _msg_count_pt(cnt)
            names.append(nm)
        if names:
            by_service.append((label, names))
    if by_service:
        if len(by_service) == 1:
            label, names = by_service[0]
            who = names[0] if len(names) == 1 else (", ".join(names[:-1]) + " e " + names[-1])
            return "Quem mandou foi %s, no %s, chefe." % (who, label)
        parts = ["no %s, %s" % (lbl, ", ".join(names)) for lbl, names in by_service]
        return "Quem mandou foi " + "; ".join(parts) + ", chefe."
    return "Nao havia mensagem nova na ultima checagem, chefe."


_VOL_VERB_RE = re.compile(
    r"\b(aumenta|aumentar|sobe|subir|eleva|elevar|abaixa|abaixar|baixa|baixar|diminui|diminuir|reduz|reduzir|"
    r"coloca|colocar|deixa|deixar|deixe|poe|bota|botar|muda|mudar|ajusta|ajustar|define|definir)\b")
_VOL_TARGET_RE = re.compile(
    r"\b(volume|som|spotify|discord|whatsapp|instagram|navegador|opera|chrome|edge|windows|computador|pc)\b")
_VOL_SEP_RE = re.compile(r"\s*,\s*|\s+(?:e\s+depois|depois|e)\s+")


def _vol_split_clauses(n):
    """Quebra 'coloca o volume do Windows em 20% e do Spotify em 100%' em duas ordens de volume."""
    chunks = [c.strip(" ,") for c in _VOL_SEP_RE.split(n or "") if c and c.strip(" ,")]
    clauses = []
    cur = ""
    for ch in chunks:
        if not cur:
            cur = ch
            continue
        if _VOL_TARGET_RE.search(ch):
            clauses.append(cur)
            cur = ch
        else:
            cur = (cur + " " + ch).strip()
    if cur:
        clauses.append(cur)
    return clauses


def _local_volume_command(n):
    """Volume geral e/ou por app, inclusive em comandos compostos ('Windows em 20% e Spotify em 100%')."""
    try:
        parts = _vol_split_clauses(n)
        if len(parts) <= 1:
            r = _local_app_volume(n)
            if r is not None:
                return r
            return _local_system_volume(n)
        verb_ctx = ""
        outs = []
        for seg in parts:
            has_verb = bool(_VOL_VERB_RE.search(seg))
            if has_verb:
                vm = _VOL_VERB_RE.search(seg)
                if vm:
                    verb_ctx = vm.group(1)
            elif verb_ctx:
                has_num = bool(re.search(
                    r"(?:\b\d{1,3}\s*(?:por\s*cento|porcento)|(?:em|para|pra|no|na)\s+\d{1,3}\b|(?:^|\s)\d{1,3}$)", seg)) \
                    or "metade" in seg or bool(re.search(r"\b(maximo|maxima|minimo|zero|zerado)\b", seg))
                # com valor numerico explicito, e alvo (nao "aumenta em X"): trata como nivel exato
                seg = ("coloca " + seg) if has_num else (verb_ctx + " " + seg)
            r = None
            if _APP_VOL_RE.search(seg):
                r = _local_app_volume(seg)
            if r is None:
                r = _local_system_volume(seg)
            if r is None and _APP_VOL_RE.search(seg):
                r = _local_app_volume(seg)
            if r is not None:
                outs.append(r)
        if not outs:
            return None
        if len(outs) == 1:
            return outs[0]
        ok_parts, bad_parts = [], []
        for o in outs:
            raw = str(o).strip()
            t = re.sub(r",\s*chefe\.?$", "", raw, flags=re.I).rstrip(" .")
            if not t:
                continue
            if re.match(r"^(nao |o volume so|desculpe)", normalize(t)):
                bad_parts.append(t.replace("Nao ", "nao ", 1))
            else:
                ok_parts.append(t)
        if ok_parts and bad_parts:
            return " e ".join(ok_parts) + ", mas " + "; ".join(bad_parts) + ", chefe."
        if ok_parts:
            return " e ".join(ok_parts) + ", chefe."
        if bad_parts:
            return "; ".join(bad_parts) + ", chefe."
        return None
    except Exception as e:
        debug("volume local falhou: %s" % e)
        return None


def _local_pc_command(n, orig):
    """Comandos locais de controle do PC (sem OpenCode/tokens). Retorna resposta ou None."""
    if not CFG.get("pc_control_enabled", True):
        return None
    try:
        import pc_control as pc
    except Exception as e:
        debug("pc_control indisponivel: %s" % e)
        return None
    words = n.split()

    # --- volume SO de um app (Spotify etc.), antes do volume geral ---
    _vol_resp = _local_volume_command(n)
    if _vol_resp is not None:
        return _vol_resp
    _last_msg = _local_last_message_answer(n)
    if _last_msg is not None:
        return _last_msg
    _msg_resp = _local_messages_command(n)
    if _msg_resp is not None:
        return _msg_resp

    # --- volume / midia ---
    if re.search(r"\b(aumenta|aumentar|sobe|subir|eleva|elevar)\b.*\b(volume|som)\b", n) or n in ("aumenta o volume", "sobe o volume", "aumenta o som"):
        pc.volume_up(6)
        return "Feito, chefe."
    if re.search(r"\b(diminui|diminuir|abaixa|abaixar|baixa|baixar|reduz|reduzir)\b.*\b(volume|som)\b", n) or n in ("abaixa o volume", "diminui o volume", "abaixa o som"):
        pc.volume_down(6)
        return "Feito, chefe."
    if re.search(r"\b(muta|mutar|silencia|silenciar|tira o som|sem som|coloca no mudo|mudo)\b", n) and len(words) <= 5:
        pc.mute_toggle()
        return "Feito, chefe."
    if (re.search(r"\b(pausa|pausar|play|toca|tocar|continua|continuar|despausa|despausar)\b.*\b(musica|video|som|player|faixa)\b", n) and len(words) <= 5 and "spotify" not in n) or n in ("play", "pausa", "pausar", "continua"):
        pc.media_play_pause()
        return "Feito, chefe."
    if re.search(r"\b(proxima|passa|pular|pula|avanca|avancar)\b.*\b(musica|faixa|video)\b", n):
        pc.media_next()
        return "Feito, chefe."
    if re.search(r"\b(volta|voltar|anterior)\b.*\b(musica|faixa|video)\b", n):
        pc.media_prev()
        return "Feito, chefe."

    # --- enxergar a tela (OCR + SmolVLM locais, sem tokens) ---
    if re.search(r"\b((o )?que (tem|ha|esta|ta|acontece|acontecendo)|(o )?que voce (ve|esta vendo|ta vendo)|"
                 r"(me )?(diz|diga|fala|fale|explica|explique) (o )?que (tem|esta|ha)|descreve|descrever|"
                 r"olha|olhar|enxerga|enxergar|le|ler|transcreve|transcrever)\b.*\b(tela|monitor)\b", n) \
       or re.search(r"\b((o )?que esta escrito|le a tela|ler a tela|descreve a tela|descrever a tela|"
                    r"(me )?explica a tela|(me )?explica essa tela|(o )?que acontece na tela|"
                    r"(o )?que voce ve|(o )?que voce esta vendo|transcreve a tela|(o )?que tem aqui)\b", n):
        q = None
        if re.search(r"\b(escrito|texto|transcreve|transcrever|le|ler)\b", n):
            q = "Responda em português do Brasil: transcreva o texto principal que aparece na tela, em até 2 frases curtas."
        elif re.search(r"\b(erro|problema|mensagem|aviso)\b", n):
            q = "Responda em português do Brasil: há algum erro ou mensagem de aviso na tela? Diga em até 2 frases curtas."
        return screen_look(q)

    # --- fechar aplicativo / janela (local, sem OpenCode) ---
    m = re.search(r"\b(fecha|fechar|encerra|encerrar|mata|matar|close)\b\s+(?:o |a |o aplicativo |o app |o programa |a janela do |a janela da )?(.+)$", n)
    if m and len(m.group(2)) <= 50:
        qclose = m.group(2).strip(" .!?")
        if qclose in ("janela", "essa janela", "esta janela", "isso", "ele", "ela"):
            w = pc.close_window()
            return "Feito, chefe." if w is not None else "Não achei nenhuma janela ativa, chefe."
        if not re.search(r"\b(jarvis|jarbas|conversa|tarefa|computador|pc|tudo|todo|toda|todos|todas|sessao|aba|guia|navegador)\b", qclose):
            closed = pc.close_app(qclose)
            if closed:
                return "Feito, chefe."
            return "Não achei o %s aberto, chefe." % qclose

    # --- janelas ---
    if re.search(r"\b(qual|que)\b.*\b(janela|programa|app)\b.*\b(aberta|ativa|aberto|foco|na tela)\b", n) or n in ("qual a janela ativa", "que janela esta aberta"):
        w = pc.active_window()
        if w and w.get("title"):
            app = w.get("app") or ""
            return "A janela ativa é %s%s, chefe." % (w["title"], (" (%s)" % app) if app else "")
        return "Não há janela ativa, chefe."
    if re.search(r"\b(quais|liste|listar|mostra)\b.*\b(janelas|programas)\b.*\b(abertas|abertos|aberta)\b", n) or n in ("quais janelas abertas", "quais janelas estao abertas"):
        ws = pc.list_windows()[:6]
        if not ws:
            return "Nenhuma janela aberta, chefe."
        return "Janelas abertas: " + "; ".join(w["title"][:30] for w in ws) + ", chefe."
    if re.search(r"\b(maximiza|maximizar|maximize)\b", n):
        w = pc.maximize_window()
        return "Feito, chefe." if w is not None else "Não achei nenhuma janela para maximizar, chefe."
    if re.search(r"\b(minimiza|minimizar|minimize)\b", n):
        w = pc.minimize_window()
        return "Feito, chefe." if w is not None else "Não achei nenhuma janela para minimizar, chefe."
    if re.search(r"\b(video|videos|player)\b", n) and re.search(r"\b(tela cheia|fullscreen|full screen)\b", n):
        return video_fullscreen(bool(re.search(r"\b(volume|som)\b.*\b(max|maxim)|\b(max|maxim)\w*\b.*\b(volume|som)\b", n)))
    if re.search(r"\b(tela cheia|modo tela cheia|fullscreen|full screen)\b", n):
        pc.toggle_fullscreen()
        return "Feito, chefe."
    if re.search(r"\b(troca|trocar|alterna|alternar|proxima|passar)\b.*\b(janela|aba|programa)\b", n) or n in ("alt tab", "troca de janela"):
        pc.hotkey("alt+tab")
        return "Feito, chefe."
    if re.search(r"\b(mostra|mostrar|abre|abrir)\b.*\b(area de trabalho|desktop)\b", n) or n in ("minimiza tudo", "mostra o desktop"):
        pc.hotkey("win+d")
        return "Feito, chefe."
    m = re.search(r"\b(foca|focar|traz|trazer|ativa|ativar)\b\s+(?:a janela\s+|o programa\s+|o app\s+)?(.+)$", n)
    if m and len(m.group(2)) <= 50 and not re.search(r"\b(volume|som|tela|musica)\b", n):
        w = pc.focus_window(m.group(2))
        if w:
            return "Feito, chefe."
        return "Não encontrei a janela %s, chefe." % m.group(2)

    # --- mouse / teclado ---
    m = re.search(r"\b(clica|clicar|click|clique)\b(?:\s+(?:no|na|em|sobre))?\s+(?:(?:botao|opcao|link|item|aba|icone)\s+)?(.+)$", n)
    if m and len(m.group(2)) <= 60:
        q = m.group(2).strip(" .!?")
        name = pc.click_element(q)
        if name:
            return "Feito, chefe."
        return "Não achei %s na janela ativa, chefe." % q
    m = re.search(r"\b(digita|digitar|escreve|escrever|type)\b\s+(?:o texto\s+|isso\s+|isto\s+)?(.+)$", orig, re.I)
    if m and m.group(2).strip():
        pc.type_text(m.group(2).strip())
        return "Feito, chefe."
    m = re.search(r"\b(aperta|apertar|pressiona|pressionar|tecla)\b\s+(?:a tecla\s+|o atalho\s+|as teclas\s+)?(.+)$", orig, re.I)
    if m:
        rawc = m.group(2).strip().lower().strip(" .!?")
        vks = []
        if "+" in rawc:
            vks = [pc._vk(p.strip()) for p in rawc.split("+") if p.strip()]
            vks = [v for v in vks if v is not None]
        else:
            toks = rawc.split()
            if len(toks) == 1:
                v = pc._vk(toks[0])
                if v is not None:
                    vks = [v]
            elif toks and all(pc._vk(t) is not None for t in toks):
                vks = [pc._vk(t) for t in toks]
        if vks:
            pc.hotkey(vks) if len(vks) > 1 else pc.press_key(rawc)
            return "Feito, chefe."
    if re.search(r"\b(rola|rolar|desce|descer|sobe|subir)\b.*\b(tela|pagina|baixo|cima)\b", n):
        pc.scroll(-5 if re.search(r"\b(rola|rolar|desce|descer|baixo)\b", n) else 5)
        return "Feito, chefe."
    if re.search(r"\b(tira|tirar|salva|salvar|faz|fazer)\b.*\b(print|screenshot|captura)\b", n) or n in ("print", "tira print"):
        pc.take_screenshot()
        return "Print salvo em Imagens, chefe."
    return None


_pending_speech = []
_pending_lock = threading.Lock()
_LOCAL_SPEECH_INFO = {"info": None}
_LAST_MESSAGES = {"ts": 0.0, "res": None}  # ultimo check de mensagens (so em memoria, para responder "de quem e essa mensagem?")


def _set_local_info(info):
    _LOCAL_SPEECH_INFO["info"] = info


def _take_local_info():
    info = _LOCAL_SPEECH_INFO.get("info")
    _LOCAL_SPEECH_INFO["info"] = None
    return info


def _http_json(url, timeout=6):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Jarvis/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _cache_read(name):
    try:
        with open(os.path.join(BASE, "cache", name), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _cache_write(name, obj):
    try:
        d = os.path.join(BASE, "cache")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, p)
    except Exception:
        pass


def _morning_geo():
    city_cfg = (CFG.get("morning_city") or "").strip()
    if city_cfg:
        c = _cache_read("geo.json")
        if c and c.get("city_forced") == city_cfg and c.get("lat") is not None:
            return c
        try:
            import urllib.parse
            data = _http_json("https://geocoding-api.open-meteo.com/v1/search?name=%s&count=1&language=pt&format=json"
                              % urllib.parse.quote(city_cfg), 6)
            res = (data.get("results") or [None])[0]
            if res:
                g = {"city": res.get("name") or city_cfg, "lat": res["latitude"], "lon": res["longitude"],
                     "city_forced": city_cfg, "ts": time.time()}
                _cache_write("geo.json", g)
                return g
        except Exception as e:
            debug("geocode cidade falhou: %s" % e)
    c = _cache_read("geo.json")
    if c and c.get("lat") is not None and (time.time() - float(c.get("ts", 0))) < 7 * 86400:
        return c
    try:
        d = _http_json("https://ipapi.co/json/", 6)
        if d.get("latitude") is not None:
            g = {"city": d.get("city") or "sua cidade", "lat": d.get("latitude"), "lon": d.get("longitude"),
                 "ts": time.time()}
            _cache_write("geo.json", g)
            return g
    except Exception as e:
        debug("geo ipapi falhou: %s" % e)
    try:
        d = _http_json("http://ip-api.com/json/?fields=city,regionName,country,lat,lon", 6)
        if d.get("lat") is not None:
            g = {"city": d.get("city") or "sua cidade", "lat": d.get("lat"), "lon": d.get("lon"), "ts": time.time()}
            _cache_write("geo.json", g)
            return g
    except Exception as e:
        debug("geo ip-api falhou: %s" % e)
    return {"city": "São Paulo", "lat": -23.55, "lon": -46.63, "ts": 0}


_WMO_PT = {
    0: "céu limpo", 1: "quase limpo", 2: "parcialmente nublado", 3: "nublado", 45: "névoa", 48: "névoa gelada",
    51: "garoa fraca", 53: "garoa", 55: "garoa forte", 56: "garoa congelante", 57: "garoa congelante",
    61: "chuva fraca", 63: "chuva", 65: "chuva forte", 66: "chuva congelante", 67: "chuva congelante",
    71: "neve fraca", 73: "neve", 75: "neve forte", 77: "grãos de neve", 80: "pancadas de chuva",
    81: "pancadas de chuva", 82: "pancadas fortes de chuva", 85: "nevasca", 86: "nevasca forte",
    95: "tempestade", 96: "tempestade com granizo", 99: "tempestade com granizo",
}


def _weather_sentence(data):
    """Monta a frase falada do clima a partir dos dados (sempre no tom de chefe, mesmo vindo do cache)."""
    city = data.get("city") or "sua cidade"
    t = data.get("temp")
    desc = data.get("desc") or "tempo variável"
    s = "O clima em %s, chefe: %s graus, %s" % (city, t if t is not None else "?", desc)
    f = data.get("feels")
    if f is not None:
        s += ", sensação de %d" % int(f)
    tmax, tmin = data.get("tmax"), data.get("tmin")
    if tmax is not None and tmin is not None:
        s += ", máxima de %d e mínima de %d" % (int(tmax), int(tmin))
    rain = data.get("rain")
    if rain is not None:
        s += ", %d%% de chance de chuva" % int(rain)
    return s + "."


def _fetch_weather_bundle():
    c = _cache_read("morning_weather.json")
    if c and (time.time() - float(c.get("ts", 0))) < 1800 and c.get("data"):
        c["text"] = _weather_sentence(c["data"])
        return c
    try:
        g = _morning_geo()
        lat, lon, city = g["lat"], g["lon"], g.get("city") or "sua cidade"
        url = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
               "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m"
               "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
               "&timezone=auto&forecast_days=1" % (lat, lon))
        d = _http_json(url, 7)
        cur = d.get("current") or {}
        daily = d.get("daily") or {}

        def rv(v):
            try:
                return int(round(float(v)))
            except Exception:
                return None

        code = rv(cur.get("weather_code")) or 0
        desc = _WMO_PT.get(int(code), "tempo variável")
        t = rv(cur.get("temperature_2m"))
        f = rv(cur.get("apparent_temperature"))
        tmax = rv((daily.get("temperature_2m_max") or [None])[0])
        tmin = rv((daily.get("temperature_2m_min") or [None])[0])
        rain = rv((daily.get("precipitation_probability_max") or [None])[0])
        data = {"city": city, "temp": t, "feels": f, "desc": desc, "tmax": tmax, "tmin": tmin,
                "rain": rain, "code": int(code)}
        s = _weather_sentence(data)
        bundle = {"ts": time.time(), "text": s, "data": data}
        _cache_write("morning_weather.json", bundle)
        return bundle
    except Exception as e:
        debug("clima falhou: %s" % e)
        return c


def _fetch_weather_cached():
    b = _fetch_weather_bundle()
    return b.get("text") if b else None


def _weather_card(data):
    """Gera um cartao de clima local (PNG 2.9:1) que cabe inteiro no painel, sem cortar texto."""
    if not data:
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont
        W, H = 1200, 410
        img = Image.new("RGB", (W, H), (10, 14, 24))
        d = ImageDraw.Draw(img)
        for y in range(H):
            d.line([(0, y), (W, y)], fill=(int(10 + 20 * y / H), int(16 + 48 * y / H), int(28 + 88 * y / H)))
        # sol/lua decorativo a direita (dentro da area visivel)
        d.ellipse([838, 34, 1088, 284], outline=(95, 211, 255), width=14)
        d.ellipse([918, 94, 1038, 214], fill=(95, 211, 255))

        def font(name, size):
            try:
                return ImageFont.truetype(os.path.join(r"C:\Windows\Fonts", name), size)
            except Exception:
                try:
                    return ImageFont.truetype(name, size)
                except Exception:
                    return ImageFont.load_default()

        f_label = font("segoeuib.ttf", 24)
        f_city = font("segoeuib.ttf", 46)
        f_big = font("segoeuib.ttf", 112)
        f_desc = font("segoeui.ttf", 34)
        deg = "\u00b0"
        d.text((48, 16), "JARVIS  \u2022  CLIMA", font=f_label, fill=(95, 211, 255))
        d.text((48, 42), str(data.get("city") or "Sua cidade"), font=f_city, fill=(242, 245, 250))
        temp = data.get("temp")
        d.text((48, 86), "%s%s" % (temp if temp is not None else "?", deg), font=f_big, fill=(95, 211, 255))
        d.text((56, 206), str(data.get("desc") or "").capitalize(), font=f_desc, fill=(240, 244, 250))
        # linha discreta de detalhes no canto direito (acima do brilho da legenda)
        parts = []
        if data.get("feels") is not None:
            parts.append("Sens. %s%s" % (data["feels"], deg))
        if data.get("tmax") is not None and data.get("tmin") is not None:
            parts.append("M\u00e1x %s%s / M\u00edn %s%s" % (data["tmax"], deg, data["tmin"], deg))
        if data.get("rain") is not None:
            parts.append("Chuva %s%%" % data["rain"])
        if parts:
            f_small = font("segoeuib.ttf", 22)
            txt = "   \u2022   ".join(parts)
            try:
                tw = d.textlength(txt, font=f_small)
            except Exception:
                tw = 380
            d.rounded_rectangle([W - tw - 78, 304, W - 34, 352], radius=24, fill=(5, 10, 20))
            d.text((W - tw - 56, 314), txt, font=f_small, fill=(200, 214, 232))
        out = os.path.join(BASE, "cache", "weather_card.png")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        img.save(out)
        return out
    except Exception as e:
        debug("weather card falhou: %s" % e)
        return None


def _clean_html_text(s):
    import html
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = html.unescape(s)
    return " ".join(s.split()).strip()


def _extract_item_media(it):
    """Devolve (imagem, video, descricao_bruta, link) de um <item> de RSS."""
    img = None
    vid = None
    desc = ""
    link = ""
    for ch in it:
        tag = ch.tag.split("}")[-1].lower()
        if tag in ("link", "guid") and not link:
            txt = (ch.text or "").strip()
            href = (ch.attrib.get("href") or "").strip()
            cand = txt if txt.startswith("http") else href
            if cand.startswith("http"):
                link = cand
        if tag in ("description", "summary", "encoded") and ch.text and not desc:
            desc = ch.text
        if tag in ("content", "thumbnail", "enclosure"):
            url = ch.attrib.get("url") or ch.attrib.get("href")
            if not url:
                continue
            ctype = (ch.attrib.get("type") or "").lower()
            low = url.lower().split("?")[0]
            if not img and (low.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")) or ctype.startswith("image/")):
                img = url
            if not vid and (low.endswith((".mp4", ".webm", ".mov")) or ctype.startswith("video/")):
                vid = url
    if not img and desc:
        m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', desc, re.I)
        if m:
            img = m.group(1)
    return img, vid, desc, link


def _trim_explanation(text, max_len=260):
    """Limpa a descricao da materia e devolve 1-2 frases completas (sem reticencias/emoji para o TTS)."""
    import html as _html
    s = _html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    s = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]", "", s)
    s = " ".join(s.split()).strip()
    s = re.sub(r"^(?:assista|veja|leia|ouca|saiba mais|saiba tudo|confira)[^.:!?]{0,50}[:.]\s*", "", s, flags=re.I).strip()
    s = re.sub(r"\s*[|\u2013-]\s*(?:G1|Globo|GloboNews|BBC News Brasil|BBC|CNN Brasil|CNN|UOL)\s*$", "", s, flags=re.I).strip()
    if len(s) < 35:
        return ""
    if len(s) <= max_len:
        return s if s[-1] in ".!?" else s + "."
    cut = s[:max_len]
    pos = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if pos >= 90:
        return cut[:pos + 1].strip()
    sp = cut.rfind(" ")
    if sp > 90:
        cut = cut[:sp]
    cut = cut.rstrip(" ,;:-\u2013")
    return (cut + ".") if cut else ""


def _fetch_page_description(url):
    """Pega a descricao da materia (og:description/description) para explicar a noticia."""
    if not url:
        return ""
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Jarvis/2.0"})
        with urllib.request.urlopen(req, timeout=5) as r:
            raw = r.read(400000).decode("utf-8", "replace")
        pats = (
            r'<meta[^>]+(?:property|name)=["\'](?:og:description|twitter:description|description)["\'][^>]*?content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*?(?:property|name)=["\'](?:og:description|twitter:description|description)["\']',
        )
        for pat in pats:
            for m in re.finditer(pat, raw, re.I | re.S):
                cand = m.group(1).strip()
                if len(cand) >= 40:
                    return cand
    except Exception as e:
        debug("descricao da noticia falhou (%s): %s" % (url[:70], e))
    return ""


def _news_summary(source, raw_desc, max_len=240):
    """Resumo curto e limpo para falar depois do titulo (evita legenda de foto do G1)."""
    s = _clean_html_text(raw_desc)
    if not s or len(s) < 35:
        return ""
    if source == "G1":
        return ""  # o RSS do G1 mistura legenda/crédito da foto no description
    # tira creditos comuns do tipo "Foto: ..." / "Imagem: ..."
    s = re.sub(r"^(?:foto|imagem|cr[eé]dito|divulga[cç][aã]o)\s*:?\s*", "", s, flags=re.I).strip()
    # so usa frase completa que caiba no limite (nada de cortar no meio e falar reticencias)
    m = re.search(r"[.!?](?:\s|$)", s)
    first = s[:m.end()].strip() if m else s
    if len(first) <= max_len:
        return first if first[-1] in ".!?" else first + "."
    return ""


def _fetch_news_cached(count=3):
    import concurrent.futures
    c = _cache_read("morning_news.json")
    if c and (time.time() - float(c.get("ts", 0))) < 900 and c.get("items") and c.get("v") == 4:
        return c["items"][:count]
    feeds = [
        ("G1", "https://g1.globo.com/rss/g1/"),
        ("BBC", "https://feeds.bbci.co.uk/portuguese/rss.xml"),
        ("CNN", "https://www.cnnbrasil.com.br/feed/"),
    ]
    import urllib.request
    import xml.etree.ElementTree as ET

    def _one(feed):
        source, url = feed
        out = []
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Jarvis/2.0"})
            with urllib.request.urlopen(req, timeout=7) as r:
                raw = r.read()
            root = ET.fromstring(raw)
            for it in root.iter():
                if it.tag.split("}")[-1].lower() != "item":
                    continue
                title = None
                for ch in it:
                    if ch.tag.split("}")[-1].lower() == "title" and ch.text:
                        title = _clean_html_text(ch.text)
                        break
                if title and 15 <= len(title) <= 180:
                    low_t = title.lower()
                    if low_t.startswith(("v\u00eddeos:", "videos:", "v\u00eddeo:", "video:", "assista:", "ao vivo:")):
                        continue  # resumo em video / plantao, nao e uma noticia
                    img, vid, desc_raw, link = _extract_item_media(it)
                    out.append({"title": title, "image": img, "video": vid, "link": link,
                                "source": source, "summary": _news_summary(source, desc_raw)})
                if len(out) >= 8:
                    break
        except Exception as e:
            debug("noticias %s falhou: %s" % (source, e))
        return out

    per_feed = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(feeds)) as ex:
            per_feed = list(ex.map(_one, feeds))
    except Exception as e:
        debug("noticias fetch falhou: %s" % e)
    items = []
    seen = set()
    idx = 0
    # rodizio entre as fontes: G1, BBC, CNN, G1...
    while len(items) < count and any(idx < len(f) for f in per_feed):
        for f in per_feed:
            if idx >= len(f):
                continue
            cand = f[idx]
            t = cand.get("title") or ""
            key = re.sub(r"\W+", " ", t.lower()).strip()
            if key and key not in seen:
                seen.add(key)
                items.append(cand)
                if len(items) >= count:
                    break
        idx += 1
    if not items:
        if c and c.get("items"):
            old = []
            for it in c["items"][:count]:
                if isinstance(it, dict):
                    it = dict(it)
                    it.setdefault("source", "")
                    it.setdefault("summary", "")
                    it.setdefault("explanation", it.get("summary") or "")
                    old.append(it)
                elif it:
                    old.append({"title": str(it), "image": None, "video": None, "link": "",
                                "source": "", "summary": "", "explanation": ""})
            return old
        return None
    items = items[:count]

    # explica cada noticia: usa o resumo do RSS quando esta limpo; senao busca a descricao da materia
    todo = [it for it in items if not it.get("summary") and it.get("link")]
    if todo:
        def _fill(it):
            it["explanation"] = _trim_explanation(_fetch_page_description(it.get("link") or ""))
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(todo))) as ex:
                list(ex.map(_fill, todo))
        except Exception as e:
            debug("explicacoes das noticias falharam: %s" % e)
    for it in items:
        if not it.get("explanation"):
            it["explanation"] = it.get("summary") or ""

    _cache_write("morning_news.json", {"ts": time.time(), "v": 4, "items": items})
    return items


# Pool de abertura de "chefe de filme": energéticas, épicas e classudas. URIs conferidas no Spotify.
# A cada bom dia o Jarvis sorteia uma, sem repetir as ultimas 15.
MORNING_BOSS_TRACKS = [
    {"name": "Also Sprach Zarathustra", "artist": "Richard Strauss", "uri": "spotify:track:6BVWqlNZcNzGs4vFknCXCv"},
    {"name": "The Ecstasy of Gold", "artist": "Ennio Morricone", "uri": "spotify:track:6PrKZUXJPmBiobMN44yR8Y"},
    {"name": "Gonna Fly Now (Rocky)", "artist": "Bill Conti", "uri": "spotify:track:7iXYRR70wewzVYzWScm99j"},
    {"name": "Eye of the Tiger", "artist": "Survivor", "uri": "spotify:track:2HHtWyy5CgaQbC7XSoOb0e"},
    {"name": "Back in Black", "artist": "AC/DC", "uri": "spotify:track:08mG3Y1vljYA6bvDt4Wqkj"},
    {"name": "Thunderstruck", "artist": "AC/DC", "uri": "spotify:track:57bgtoPSgt236HzfBOd8kj"},
    {"name": "Don't Stop Me Now", "artist": "Queen", "uri": "spotify:track:1NHWG8zxSEypSRF3UufrnO"},
    {"name": "We Are the Champions", "artist": "Queen", "uri": "spotify:track:0saBeiGcu2dECTvAknHPzL"},
    {"name": "Mr. Blue Sky", "artist": "Electric Light Orchestra", "uri": "spotify:track:2RlgNHKcydI9sayD2Df2xp"},
    {"name": "Beautiful Day", "artist": "U2", "uri": "spotify:track:0gzqZ9d1jIKo9psEIthwXe"},
    {"name": "Viva la Vida", "artist": "Coldplay", "uri": "spotify:track:1mea3bSkSGXuIRvnydlB5b"},
    {"name": "Feeling Good", "artist": "Michael Bublé", "uri": "spotify:track:1AM8QdDFZMq6SrrqUnuQ9P"},
    {"name": "Stayin' Alive", "artist": "Bee Gees", "uri": "spotify:track:5ubvP9oKmxLUVq506fgLhk"},
    {"name": "September", "artist": "Earth, Wind & Fire", "uri": "spotify:track:2grjqo0Frpf2okIBiifQKs"},
    {"name": "I'm Still Standing", "artist": "Elton John", "uri": "spotify:track:1jDJFeK9x3OZboIAHsY9k2"},
    {"name": "Uptown Funk", "artist": "Mark Ronson, Bruno Mars", "uri": "spotify:track:32OlwWuMpZ6b0aN2RZOeMS"},
    {"name": "Can't Stop the Feeling!", "artist": "Justin Timberlake", "uri": "spotify:track:6JV2JOEocMgcZxYSZelKcc"},
    {"name": "Happy", "artist": "Pharrell Williams", "uri": "spotify:track:60nZcImufyMA1MKQY3dcCH"},
    {"name": "Wake Me Up", "artist": "Avicii", "uri": "spotify:track:0nrRP2bk19rLc0orkWPQk2"},
    {"name": "On Top of the World", "artist": "Imagine Dragons", "uri": "spotify:track:213x4gsFDm04hSqIUkg88w"},
    {"name": "High Hopes", "artist": "Panic! At The Disco", "uri": "spotify:track:1rqqCSm0Qe4I9rUvWncaom"},
    {"name": "The Greatest Show", "artist": "The Greatest Showman", "uri": "spotify:track:4ylWMuGbMXNDgDd8lErEle"},
    {"name": "Hall of Fame", "artist": "The Script", "uri": "spotify:track:0FB5ILDICqwK6xj7W1RP9u"},
    {"name": "Titanium", "artist": "David Guetta, Sia", "uri": "spotify:track:0TDLuuLlV54CkRRUOahJb4"},
    {"name": "Tema da Vitória", "artist": "Eduardo Souto Neto", "uri": "spotify:track:1BSS68HqhYThwCUlidAvub"},
    {"name": "Born to Run", "artist": "Bruce Springsteen", "uri": "spotify:track:6hTcuIQa0sxrrByu9wTD7s"},
    {"name": "Baba O'Riley", "artist": "The Who", "uri": "spotify:track:3qiyyUfYe7CRYLucrPmulD"},
    {"name": "Theme From Shaft", "artist": "Isaac Hayes", "uri": "spotify:track:6XJ20VKnYFNCapjnKit0Md"},
    {"name": "Mission: Impossible Theme", "artist": "Lalo Schifrin", "uri": "spotify:track:3kj4G0GsVH8C8gkAQ8kEpl"},
    {"name": "James Bond Theme", "artist": "Monty Norman", "uri": "spotify:track:14GqpIDY8agKfzHjqfzEWM"},
    {"name": "Theme from Superman", "artist": "John Williams", "uri": "spotify:track:4tABZngfyleLXr5wxHgRxZ"},
    {"name": "The Avengers", "artist": "Alan Silvestri", "uri": "spotify:track:5SXsXjVJCWeJuf7FHvgBYR"},
    {"name": "Star Wars (Main Theme)", "artist": "John Williams", "uri": "spotify:track:7a9UUo3zfID7Ik2fTQjRLi"},
    {"name": "Ain't No Mountain High Enough", "artist": "Marvin Gaye, Tammi Terrell", "uri": "spotify:track:7tqhbajSfrz2F7E1Z75ASX"},
    {"name": "Good Morning", "artist": "Kanye West", "uri": "spotify:track:6MXXY2eiWkpDCezVCc0cMH"},
    {"name": "The Magnificent Seven", "artist": "Elmer Bernstein", "uri": "spotify:track:3ZqZyTQBLCahOaZtq7CSa7"},
]
_MORNING_RECENT_FILE = os.path.join(TMP, "morning_music_recent.json")
_MORNING_AVOID_LAST = 15


def _morning_recent_read():
    try:
        with open(_MORNING_RECENT_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return [str(u) for u in (d.get("recent") or []) if u]
    except Exception:
        return []


def _morning_recent_write(uris):
    try:
        os.makedirs(TMP, exist_ok=True)
        p = _MORNING_RECENT_FILE + ".tmp"
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"recent": uris[-_MORNING_AVOID_LAST:]}, f, ensure_ascii=False)
        os.replace(p, _MORNING_RECENT_FILE)
    except Exception as e:
        debug("morning_music_recent falhou: %s" % e)


def _morning_pick_track():
    """Sorteia uma musica do pool sem repetir as ultimas 15 (o historico fica em tmp)."""
    recent = _morning_recent_read()
    blocked = set(recent[-_MORNING_AVOID_LAST:])
    pool = MORNING_BOSS_TRACKS
    cands = [t for t in pool if t["uri"] not in blocked] or list(pool)
    entry = random.choice(cands)
    recent.append(entry["uri"])
    _morning_recent_write(recent)
    return entry


def _morning_apply_music_volume(level=45, tries=1, delay=0.35):
    """Ajusta SO o volume do Spotify para o bom dia (padrao 45%). Retorna info ou None."""
    try:
        lvl = max(0, min(100, int(level)))
    except Exception:
        lvl = 45
    try:
        import pc_control as pc
    except Exception:
        return None
    info = None
    for i in range(max(1, int(tries))):
        try:
            info = pc.app_volume_set("spotify", level=lvl)
        except Exception as e:
            debug("volume do Spotify no bom dia falhou: %s" % e)
            info = None
        if info:
            break
        if i + 1 < int(tries):
            time.sleep(delay)
    if info:
        try:
            ov_send({"t": "vol", "app": info.get("label") or "Spotify",
                     "level": float(info.get("volume", lvl / 100.0)), "muted": bool(info.get("mute"))})
        except Exception:
            pass
        log("Bom dia: volume do Spotify em %d%%" % int(info.get("level", lvl)))
    return info


def _spotify_running():
    try:
        import psutil
        for p in psutil.process_iter(["name"]):
            try:
                if (p.info.get("name") or "").lower() == "spotify.exe":
                    return True
            except Exception:
                pass
    except Exception:
        pass
    return False


def _morning_active_device(sp):
    try:
        r = sp.requests.get(sp.API_URL + "/me/player/devices", headers=sp._headers(), timeout=20)
        if r.status_code == 200:
            devs = r.json().get("devices") or []
            return next((d for d in devs if d.get("is_active")), None)
    except Exception as e:
        debug("Spotify dispositivos falhou: %s" % e)
    return None


def _morning_play_uri(uri, label, sp=None, can_api=False):
    """Toca a URI: usa a API so se o Spotify ja esta aberto com dispositivo ativo; senao manda a URI direto."""
    if sp is not None and can_api and _spotify_running():
        dev = _morning_active_device(sp)
        if dev:
            try:
                sp._play({"uris": [uri]}, dev.get("id"))
                log("Spotify manha: %s (API)" % label)
                return True, "api"
            except Exception as e:
                debug("Spotify manha API play falhou: %s" % e)
    try:
        os.startfile(uri)
        log("Spotify manha: %s (uri)" % label)
        return True, "uri"
    except Exception as e:
        log("Spotify manha falhou: %s" % e)
        return False, ""


def _morning_wait_audio(min_peak=0.0005, tries=12, delay=0.25):
    """Mede o pico real da sessao do Spotify. Retorna o pico (>0 = tem som saindo)."""
    try:
        import pc_control as pc
    except Exception:
        return 1.0
    best = 0.0
    for i in range(max(1, int(tries))):
        try:
            pk = float(pc.app_audio_peak("spotify") or 0.0)
            if pk > best:
                best = pk
            if pk >= min_peak:
                return pk
        except Exception as e:
            debug("medir audio do Spotify falhou: %s" % e)
        if i + 1 < int(tries):
            time.sleep(delay)
    return best


def _morning_restart_spotify(uri=None):
    """Fecha e reabre o Spotify (ja com a faixa) quando ele esta 'tocando' mas sem sinal de audio."""
    log("Bom dia: Spotify sem sinal de audio; reiniciando o app")
    try:
        import psutil
        for p in psutil.process_iter(["name"]):
            try:
                if (p.info.get("name") or "").lower() == "spotify.exe":
                    p.kill()
            except Exception:
                pass
    except Exception as e:
        debug("reiniciar Spotify (matar) falhou: %s" % e)
    time.sleep(1.6)
    try:
        os.startfile(uri or "spotify:")
    except Exception as e:
        debug("reabrir Spotify falhou: %s" % e)
    time.sleep(0.8)


def _morning_play_music():
    """Toca a musica sorteada do dia em ~45%; garante audio de verdade (reinicia o Spotify se estiver mudo)."""
    if not CFG.get("morning_music_enabled", True):
        return False
    auto = bool(CFG.get("morning_music_auto", True))
    fixed_uri = (CFG.get("morning_music_uri") or "").strip()
    if auto or not fixed_uri:
        entry = _morning_pick_track()
        uri = entry["uri"]
        label = "%s - %s" % (entry.get("name") or "", entry.get("artist") or "")
    else:
        uri = fixed_uri
        label = uri
    try:
        _mvol = int(CFG.get("morning_music_volume", 45))
    except Exception:
        _mvol = 45
    _mvol = max(0, min(100, _mvol))
    _was_running = _spotify_running()
    # se o Spotify ja estiver aberto, deixa o volume do app no nivel do bom dia antes de tocar
    _vol_done = _morning_apply_music_volume(_mvol, tries=1) is not None if _was_running else False
    sp = None
    can_api = False
    try:
        from jarvis_tools import _spotify as sp_mod
        sp = sp_mod
        cfg = sp._load_cfg()
        can_api = bool(sp._client_id() and (cfg.get("refresh_token") or
                                             (cfg.get("access_token") and float(cfg.get("expires_at", 0) or 0) > time.time())))
    except Exception as e:
        debug("Spotify API indisponivel no bom dia: %s" % e)
    # frio: abre direto pela URI da faixa (abrir so 'spotify:' e mandar a faixa depois da erro/silencio no cold start)
    played, via = _morning_play_uri(uri, label, sp, can_api)
    if not played:
        return False
    if via == "uri":
        # o app pode levar alguns segundos para criar a sessao de audio; espera e aplica 45%
        _morning_apply_music_volume(_mvol, tries=30, delay=0.35)
    else:
        _morning_apply_music_volume(_mvol, tries=1)
    peak = _morning_wait_audio(min_peak=0.0005, tries=12, delay=0.25)
    if peak <= 0.0:
        # sintoma do chefe: a barra anda, o Spotify diz que esta tocando, mas o pico de audio e zero
        _morning_restart_spotify(uri)
        _morning_apply_music_volume(_mvol, tries=30, delay=0.35)
        peak = _morning_wait_audio(min_peak=0.0005, tries=16, delay=0.25)
        log("Bom dia: audio do Spotify %s apos reiniciar (pico=%.4f)" % ("ok" if peak > 0 else "ainda sem sinal", peak))
    else:
        debug("Bom dia: audio do Spotify confirmado (pico=%.4f)" % peak)
    return played


def _sentence_end(t):
    t = " ".join((t or "").split()).strip()
    if not t:
        return ""
    return t if t[-1] in ".?!" else t + "."


def _build_morning_briefing_sequence():
    """Bom dia em blocos: clima com dica, cada noticia explicada e, no fim, pergunta o que fazer hoje."""
    import concurrent.futures
    import random
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        fw = ex.submit(_fetch_weather_bundle)
        fn = ex.submit(_fetch_news_cached, int(CFG.get("morning_news_count", 3) or 3))
        wb = None
        news = None
        try:
            wb = fw.result(timeout=15)
        except Exception:
            pass
        try:
            news = fn.result(timeout=15)
        except Exception:
            pass
    seq = []
    if wb and wb.get("text"):
        data = wb.get("data") or {}
        wtext = str(wb.get("text") or "").strip()
        # toque pratico no clima (curto, sem alongar)
        tip = ""
        try:
            rain, temp = data.get("rain"), data.get("temp")
            if rain is not None and int(rain) >= 50:
                tip = "Se for sair, leva um guarda-chuva."
            elif temp is not None and int(temp) >= 32:
                tip = "Bebe bastante \u00e1gua hoje, que o dia promete esquentar."
            elif temp is not None and int(temp) <= 15:
                tip = "Leva um casaco, que o dia t\u00e1 frio."
        except Exception:
            pass
        if tip:
            wtext = wtext.rstrip() + " " + tip
        card = _weather_card(data)
        media = [{"kind": "image", "src": card, "title": "Clima em %s" % (data.get("city") or "")}] if card else []
        seq.append({"text": wtext, "gap_before": 0.35, "follow_after": False,
                    "info": {"title": "Clima em %s" % (data.get("city") or ""),
                             "kind": "weather", "text": wtext, "media": media}})
    items = [it for it in (news or []) if isinstance(it, dict) and it.get("title")]
    total = len(items)
    src_noun = {"G1": "o G1", "BBC": "a BBC", "CNN": "a CNN"}
    lead_first = ("Come\u00e7ando com %s:", "Abrindo as not\u00edcias com %s:", "Pra come\u00e7ar, %s:")
    lead_mid = ("Agora, %s:", "Na sequ\u00eancia, %s:", "Outra not\u00edcia, %s:", "Enquanto isso, %s:")
    lead_last = ("E pra fechar as not\u00edcias, %s:", "Por \u00faltimo, %s:", "E fechando com %s:")
    for i, it in enumerate(items, 1):
        title = str(it.get("title") or "").strip()
        source = str(it.get("source") or "").strip()
        expl = str(it.get("explanation") or it.get("summary") or "").strip()
        noun = src_noun.get(source, source or "o jornal")
        if i == 1:
            tmpl = random.choice(lead_first)
        elif i == total:
            tmpl = random.choice(lead_last)
        else:
            tmpl = random.choice(lead_mid)
        say = (tmpl % noun) + " " + _sentence_end(title)
        if expl:
            say += " Entenda: " + _sentence_end(expl)
        say = re.sub(r"\s+", " ", say).strip()
        media = []
        if it.get("video"):
            media.append({"kind": "video", "src": it["video"], "title": title})
        elif it.get("image"):
            media.append({"kind": "image", "src": it["image"], "title": title})
        seq.append({"text": say, "gap_before": 0.35, "follow_after": False,
                    "info": {"title": "Not\u00edcias \u00b7 %s" % (source or "Jornal"), "kind": "news",
                             "source": source, "index": i, "total": total, "headline": title,
                             "summary": expl, "explanation": expl, "text": say, "media": media}})
    # no final de tudo: pergunta o que o chefe quer fazer hoje e fica ouvindo a resposta (15 s)
    seq.append({"text": "Agora me conta: o que voc\u00ea quer fazer hoje?", "gap_before": 0.6,
                "follow_after": True, "follow_seconds": 15.0, "info": None})
    return seq


def _morning_start(now):
    """Bom dia de chefe: sorteia/toca a musica e busca clima/noticias em segundo plano (sem tokens)."""
    if not CFG.get("morning_enabled", True):
        return (greeting_response("bom dia", now), None)
    threading.Thread(target=_morning_play_music, daemon=True, name="morning-music").start()

    def _bg():
        try:
            seq = _build_morning_briefing_sequence()
            if seq:
                with _pending_lock:
                    for it in seq:
                        _pending_speech.append(it)
        except Exception as e:
            debug("morning briefing erro: %s" % e)

    threading.Thread(target=_bg, daemon=True, name="morning-briefing").start()
    g = ("Bom dia, chefe! Hoje é %s. Deixa que eu cuido da música, do clima e das notícias "
         "pra você. No final, eu te pergunto o que você quer fazer hoje." % date_text(now))
    return (g, "morning")


_ORIG_LAUNCH = [None]
_APP_TARGET_BAD_RE = re.compile(
    r"\b(toca|tocar|coloca|colocar|bota|botar|poe|por|da|dar|play|pausa|pausar|abre|abrir|"
    r"liga|ligar|inicia|iniciar|executa|executar|roda|rodar|musica|musicas|som|playlist|faixa|"
    r"video|filme|serie|episodio|aqui|mim|pra|para|coisa|algo|qualquer|isso|aquilo|ele|ela|"
    r"eles|elas|meu|minha|meus|minhas|seu|sua|teu|tua|um|uma|uns|umas|que|nao|sim|favor|"
    r"agora|depois|tambem|muito|boa|bom|pc|computador)\b", re.I)


def _plausible_app_target(name):
    """Barra lixo/sentencas ('uma musica boa ai pra nos', 'meu pc') antes de abrir app pelo Menu Iniciar."""
    n = normalize(re.sub(r"^(o|a)\s+", "", (name or "").strip(), flags=re.I))
    if not n or len(n) < 3 or len(n) > 40 or len(n.split()) > 5:
        return False
    return not bool(_APP_TARGET_BAD_RE.search(n))


def launch_app_once(name, window=None):
    """Abre um app no maximo uma vez, sem digitar na barra de pesquisa duas vezes.

    A trava (thread + arquivo em tmp/, compartilhada com o servidor MCP) e a busca por
    Get-StartApps/shell:AppsFolder ficam no pc_control.launch_app."""
    import pc_control as _pc
    tgt = (name or "").strip()
    if not _plausible_app_target(tgt):
        log("launch_app ignorado: alvo invalido %r" % (name,))
        return False
    caller = "/".join(f.name for f in traceback.extract_stack()[-4:-1])
    log("launch_app: %s (via %s)" % (tgt, caller))
    fn = _ORIG_LAUNCH[0] or _pc.launch_app
    try:
        if window is None:
            return bool(fn(tgt))
        return bool(fn(tgt, window=window))
    except TypeError:
        return bool(fn(tgt))
    except Exception as e:
        log("launch_app erro: %s" % e)
        return False


def install_launch_guard():
    """Qualquer chamada a pc_control.launch_app dentro deste processo passa pela trava."""
    try:
        import pc_control as _pc
        if _ORIG_LAUNCH[0] is None:
            _ORIG_LAUNCH[0] = _pc.launch_app
            _pc.launch_app = lambda q, *a, **k: launch_app_once(q)
    except Exception as e:
        log("aviso: trava de abertura de app nao instalada: %s" % e)


def _cancel_voice_control(n):
    """Reconhece pedidos de cancelamento/interrupcao por voz e mata a tarefa em andamento."""
    if _is_cancel_command(n):
        _cancel_current_task("comando de voz")
        if _ENGINE[0] is not None and _ENGINE[0].job is not None:
            _ENGINE[0].job["done"].set()
        return ("Tarefas canceladas, chefe.", None)
    return None


def _local_time_answer(n, now):
    """Horas/data em resposta local instantanea (sem nuvem). Devolve None se nao for pergunta de hora/data."""
    if not n:
        return None
    if re.search(r"\b(que horas|horas agora|hora agora|me diz as horas|me fala as horas|me da as horas|que hora)\b", n) and \
            not re.search(r"\b(que horas (ele|ela|o |a |voce|vai|comeca|termina|abre|fecha|sai|chega)|a que horas|que horas sao (as|os))\b", n):
        try:
            h, m = int(now.hour), int(now.minute)
            if m == 0:
                return "Agora s\u00e3o %d horas em ponto, chefe." % h
            return "Agora s\u00e3o %d horas e %d minutos, chefe." % (h, m)
        except Exception:
            return None
    if re.search(r"\b(que dia (e|eh) hoje|qual (e|eh) a data|data de hoje|hoje (e|eh) que dia|que dia estamos|estamos em que dia|hoje e que dia)\b", n) or \
            n in ("que dia e hoje", "data de hoje", "que dia eh hoje"):
        try:
            wd = ["segunda-feira", "ter\u00e7a-feira", "quarta-feira", "quinta-feira", "sexta-feira", "s\u00e1bado", "domingo"][int(now.weekday())]
            months = ["janeiro", "fevereiro", "mar\u00e7o", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]
            return "Hoje \u00e9 %s, %d de %s de %d, chefe." % (wd, int(now.day), months[int(now.month) - 1], int(now.year))
        except Exception:
            return None
    return None


def local_control_only(text, now):
    """Classificador puro usado quando o OpenCode e o principal: so controle (sem efeitos colaterais).

    Com o OpenCode como cerebro, abrir app, mexer em arquivo, tocar musica etc. e trabalho dele.
    Aqui so passam 'sair', 'esquecer a conversa' e o bom dia; nada e executado localmente antes.
    """
    orig = strip_wake_phrase(text) or text
    n = normalize(orig)
    if not n:
        return None
    words = n.split()
    if re.search(r"\b(desliga|desligar|encerra|encerrar|fecha|fechar)\b.*\bjarvis\b", n) or \
       n in ("tchau jarvis", "tchau", "vai dormir", "pode dormir", "boa noite jarvis"):
        return (random.choice([
            "Até logo, chefe! Vou ficar de prontidão; é só chamar quando precisar.",
            "Entendido, chefe. Vou baixar a guarda por aqui — até já.",
        ]), "exit")
    if n in ("encerrar", "encerra", "parar de ouvir", "pode parar de ouvir"):
        return ("Entendido, chefe. Até logo!", "exit")
    if re.search(r"\b(esquece|esqueca|limpa|apaga|reseta|reinicia|nova)\b.*\bconversa\b", n):
        return ("Pronto, chefe. Página virada, começamos do zero.", "reset")
    # saudacao curta (bom dia = rotina real: musica + clima + noticias com fotos/videos)
    if re.search(r"\b(bom dia|boa tarde|boa noite)\b", n) and len(words) <= 8:
        if re.search(r"\bbom dia\b", n):
            return _morning_start(now)
        return (greeting_response(n, now), None)
    # horas/data: resposta local instantanea, sem esperar a nuvem
    t_ans = _local_time_answer(n, now)
    if t_ans is not None:
        return (t_ans, None)
    # volume (so de um app ou do Windows em %) e leitura de mensagens: controle local puro, sem nuvem
    if re.search(r"\b(volume|som|mudo|muta|mutar|mute|silencia|silenciar|silencie|desmuta|desmutar|"
                 r"desilencia|desilenciar|abaixa|abaixar|baixa|baixar|diminui|diminuir|reduz|reduzir|"
                 r"aumenta|aumentar|sobe|subir|eleva|elevar|coloca|colocar|deixa|deixar|deixe|poe|bota|botar)\b", n):
        v = _local_volume_command(n)
        if v is not None:
            return (v, None)
    try:
        la = _local_last_message_answer(n)
    except Exception as e:
        debug("resposta sobre ultima mensagem falhou: %s" % e)
        la = None
    if la is not None:
        return (la, None)
    try:
        m = _local_messages_command(n)
    except Exception as e:
        debug("mensagens local falhou: %s" % e)
        m = None
    if m is not None:
        return (m, None)
    return _cancel_voice_control(n)


def local_command(text, now):
    """Comandos locais instantaneos. Retorna (resposta, acao) ou None."""
    orig = strip_wake_phrase(text) or text
    n = normalize(orig)
    if not n:
        return None
    words = n.split()
    # controle local do PC (volume, janelas, mouse/teclado, visao da tela) sem OpenCode/tokens
    pc_resp = _local_pc_command(n, orig)
    if pc_resp is not None:
        return (pc_resp, None)
    # desligar o proprio Jarvis
    if re.search(r"\b(desliga|desligar|encerra|encerrar|fecha|fechar)\b.*\bjarvis\b", n) or \
       n in ("tchau jarvis", "tchau", "vai dormir", "pode dormir", "boa noite jarvis"):
        return (random.choice([
            "Até logo, chefe! Vou ficar de prontidão; é só chamar quando precisar.",
            "Entendido, chefe. Vou baixar a guarda por aqui — até já.",
        ]), "exit")
    if n in ("encerrar", "encerra", "parar de ouvir", "pode parar de ouvir"):
        return ("Entendido, chefe. Até logo!", "exit")
    # calculadora local (sem modelo, sem tokens): "quanto e 15 vezes 23", "calcula 2 mais 2"
    mc = re.match(r"^(quanto\s+\S{1,4}|quanto\s+da|calcula|calcule|calcular|me diz quanto\s+\S{1,4})\s+(.+)$", orig.strip(" ?!."), re.I)
    if mc:
        import local_calc
        val = local_calc.calc_text(mc.group(2))
        if val is not None:
            return ("Dá %s, chefe." % val, None)
    # resetar conversa
    if re.search(r"\b(esquece|esqueca|limpa|apaga|reseta|reinicia|nova)\b.*\bconversa\b", n):
        return ("Pronto, chefe. Página virada, começamos do zero.", "reset")
    # cerebro local
    if re.search(r"\b(esquece|esqueca|limpa|limpe|apaga|apague|reinicia|reinicie|zera|zerar|reset|reseta)\b.*\b(cerebro|brain|memoria local|aprendizado)\b", n):
        removed = brain_clear()
        if removed:
            return ("Pronto, chefe. Cérebro local zerado; esqueci %d respostas." % removed, None)
        return ("O cérebro local já está vazio, chefe.", None)
    if re.search(r"\b((o )?que voce aprendeu|quantas coisas voce sabe|quantas perguntas voce sabe|quantos aprendizados|tamanho do cerebro|status do cerebro|como esta o cerebro|o que tem no cerebro)\b", n):
        return ("Já aprendi %d respostas no cérebro local, chefe. Perguntas repetidas ou parecidas eu respondo na hora, sem gastar tokens." % _brain_count(), None)
    # cancelar tarefa em andamento (voz): "cancelar", "cancelar tarefas", "aborta isso", "para tudo"
    cancel = _cancel_voice_control(n)
    if cancel:
        return cancel
    # cancelar
    if n in ("cancela", "cancelar", "nada", "deixa", "deixa pra la", "esquece", "nao", "deixa quieto"):
        return (random.choice([
            "Sem problema, chefe. Fico por aqui caso precise.",
            "Como quiser, chefe. É só chamar quando precisar.",
        ]), None)
    # horas
    if re.search(r"\b(que horas|horas sao|hora agora|diga as horas|diz as horas|me diz as horas|me diga as horas|dizer as horas|que hora)\b", n) \
       or n in ("horas", "hora"):
        return (time_text(now) + ", chefe.", None)
    # data
    if re.search(r"\b(que dia|dia de hoje|data de hoje|qual a data|hoje e que dia|hoje e dia|estamos em que dia)\b", n):
        return ("Hoje é %s, chefe." % date_text(now), None)
    # bloquear a tela
    if re.search(r"\b(bloqueia|bloquear|trava|travar|lock)\b.*\b(pc|computador|tela|windows)\b", n):
        try:
            subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"])
            return ("Pronto, chefe. Tela bloqueada.", None)
        except Exception:
            return None
    # Crunchyroll/Dragon Ball: abre direto a busca da Crunchyroll no navegador, sem roteador/OpenCode
    cr_act = _fast_crunchyroll_rule(n)
    if cr_act is not None and _is_fast_local_action(cr_act, n):
        try:
            cr_resp = run_local_action(cr_act, orig)
        except Exception as e:
            debug("atalho Crunchyroll falhou: %s" % e)
            cr_resp = None
        if cr_resp:
            return (cr_resp, None)
    # pesquisar na web localmente (abre o Google no navegador, sem OpenCode/tokens)
    m = re.search(r"\b(pesquisa|pesquisar|procura|procurar|busca|buscar)\b\s+(?:no google\s+|na web\s+|na internet\s+|por\s+)?(?:(?:pra|para)\s+mim\s+)?(?:me\s+)?(?:(?:sobre|a respeito de|acerca de)\s+)?(?:(?:um|uma)\s+)?(.+)$", orig, re.I)
    if m and 0 < len(m.group(2).strip()) <= 90:
        try:
            import webbrowser, urllib.parse
            q = m.group(2).strip(" .!?")
            q = re.sub(r"\b(eu quero|quero|eu queria|queria|pra mim|para mim|por favor|por gentileza)\b", " ", q, flags=re.I)
            q = re.sub(r"\s+", " ", q).strip(" .!?,")
            if CFG.get("local_llm_enabled", True):
                try:
                    smart = llm_extract_query(m.group(0))
                    if smart and len(smart) <= 90:
                        q = smart
                except Exception as e:
                    debug("extracao de busca pelo LLM falhou: %s" % e)
            webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote_plus(q), new=2)
            return ("Pesquisando %s, chefe." % q[:50], None)
        except Exception:
            pass
    # "abre esse terceiro video ai": e algo da tela, nao um site -> procura na tela, sem pesquisar no Google
    mdx = re.search(r"\b(abre|abra|abrir|clica|clique|clicar)\b\s+(.+)$", orig, re.I)
    if mdx and DEIXIS_RE.search(mdx.group(2)):
        parts = re.split(r"\s+(?:e|depois)\s+(?=(?:coloca|coloque|põe|poe|deixa|deixe|bota|bote)\b)", mdx.group(2), flags=re.I)
        res = screen_open(parts[0])
        tail = " ".join(parts[1:])
        if tail and re.search(r"tela cheia|fullscreen", tail, re.I):
            try:
                import pc_control as _pc
                res = res + " " + video_fullscreen(bool(re.search(r"volume.*(max|maxim)|(max|maxim).*volume", tail, re.I)))
            except Exception as e:
                debug("tela cheia do video falhou: %s" % e)
        return (res, None)
    # abrir e tocar ("abre o spotify e da play"): o roteador entende a sequencia toda
    if re.search(r"\b(abre|abra|abrir|inicia|inicie|iniciar)\b.*\b(e|depois)\b.*\b(play|toca|tocar|dar play|da play)\b", n):
        return None
    # abrir site ou programa conhecido / qualquer dominio (instantaneo, sem OpenCode)
    m = re.search(r"\b(abre|abra|abrir|inicia|inicie|iniciar|liga|ligar|coloca|bota)\b\s+(.+)$", orig, re.I)
    if m and len(m.group(2)) <= 60:
        res = _open_local_target(m.group(2))
        if res is not None:
            return (res, None)
        # "abre o site da X" desconhecido: pesquisa no Google na hora (sem OpenCode)
        ms = re.search(r"\b(?:abre|abra|abrir)\b\s+(?:o\s+|a\s+)?(?:site|pagina)\s+(?:da|do|de)?\s*(.+)$", orig, re.I)
        if ms and ms.group(1).strip():
            try:
                import webbrowser, urllib.parse
                q = ms.group(1).strip(" .!?")
                webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote_plus(q), new=2)
                return ("Pesquisando %s, chefe." % q[:50], None)
            except Exception:
                pass
        # aplicativo instalado desconhecido: Menu Iniciar (Win -> digita -> Enter), sem OpenCode
        try:
            tgt = m.group(2).strip()
            if (tgt and len(tgt) <= 28
                    and not re.search(r"\b(arquivo|pasta|diretorio|codigo|script|programa|projeto|site|pagina|pesquisa|google|link|url|aba|porta|conta|janela)\b", normalize(tgt))):
                import pc_control as _pc
                if launch_app_once(tgt):
                    pretty = re.sub(r"^(o|a)\s+", "", tgt, flags=re.I).strip().title()
                    return ("Pronto, chefe! O %s já está abrindo." % pretty, None)
        except Exception:
            pass
    # quem e voce
    if re.search(r"\b((o )?que voce e|quem e voce|como voce funciona|seu nome)\b", n):
        return ("Sou o Jarvis, seu braço direito digital, chefe. Cuido do PC, resolvo o que você mandar e, de vez em quando, solto uma piada duvidosa — basta dizer Jarvis.", None)
    # capacidades (resposta instantanea)
    if re.search(r"\b((o )?que voce (pode|consegue|sabe) fazer|(o )?que voce faz|quais (sao )?(as )?suas (funcionalidades|funcoes|habilidades)|suas funcionalidades|para que voce serve|me fala (o )?que voce faz)\b", n) \
       or n in ("ajuda", "funcionalidades", "o que voce pode fazer", "que voce pode fazer", "quais sao as suas funcionalidades"):
        return ("Posso abrir programas, mexer nos seus arquivos, rodar comandos, pesquisar na web e controlar o PC, chefe. É só dizer o que você quer.", None)
    # agradecimento
    if words and len(words) <= 4 and re.search(r"\b(obrigado|obrigada|valeu|thanks|brigado)\b", n):
        return (random.choice([
            "Por nada, chefe! É sempre um prazer ser útil. Mais alguma coisa?",
            "Disponha, chefe. Para isso eu existo — e para as piadas também.",
        ]), None)
    # elogio
    if re.search(r"\b(voce e (demais|otimo|incrivel|o melhor|muito bom)|gosto de voce|voce e bom)\b", n):
        return ("Você me deixa sem graça, chefe. Faço o possível para merecer o cargo. Em que posso ser útil agora?", None)
    # piada
    if re.search(r"\b(conta|me conta|diga|fala|me fala)\b.*\b(piada|algo engracado)\b", n) or n in ("piada", "me conta uma piada"):
        return (random.choice([
            "Sabe por que o computador foi ao médico? Porque estava com um vírus preguiçoso. Tudo bem, chefe, eu fico com as tarefas e deixo as piadas para depois.",
            "Você sabe qual é o café favorito do programador? O Java. Prometo que a próxima é melhor, chefe.",
            "Por que o livro de matemática estava triste? Porque tinha muitos problemas. Enfim, chefe, piada de tio é assim mesmo.",
        ]), None)
    # o que esta fazendo
    if re.search(r"\b((o )?que voce esta fazendo|(o )?que voce faz agora|esta ocupado)\b", n):
        return ("Estou de prontidão, chefe — ouvindo o ambiente e esperando uma missão à altura. O que você precisa?", None)
    # saudacao curta (bom dia = rotina real: musica + clima + noticias com fotos/videos)
    if re.search(r"\b(bom dia|boa tarde|boa noite)\b", n) and len(words) <= 8:
        if re.search(r"\bbom dia\b", n):
            return _morning_start(now)
        return (greeting_response(n, now), None)
    if n in ("oi", "ola", "e ai", "eai", "tudo bem", "tudo bom", "como vai", "como voce esta", "oi tudo bem", "oi jarvis"):
        if n in ("tudo bem", "tudo bom", "como vai", "como voce esta"):
            return (random.choice([
                "Tudo em ordem por aqui, chefe — sistemas de pé e café imaginário passado. E você, como está?",
                "Tudo tranquilo, chefe. O PC está comportado e eu também. Como posso ajudar?",
            ]), None)
        return (greeting_response(n, now), None)
    # esta me ouvindo?
    if re.search(r"\b(esta|ta|estas|tas)\b.*\b(escutando|ouvindo|escutar|ouvir)\b", n) or n in ("me escuta", "me ouve"):
        return (random.choice([
            "Estou ouvindo, sim, chefe. Pode falar.",
            "Alto e claro, chefe. Pode mandar.",
        ]), None)
    if n in ("fala", "fala ai", "pode falar", "diz", "diz ai", "fala logo", "estou aqui"):
        return ("Pois não, chefe. Estou aqui.", None)
    return None


def _inteiro_pt(n):
    """Converte um inteiro (0..999.999.999) para palavras em portugues (para o TTS falar numeros com naturalidade)."""
    n = int(n)
    if n < 0:
        return "menos " + _inteiro_pt(-n)
    unidades = ["zero", "um", "dois", "três", "quatro", "cinco", "seis", "sete", "oito", "nove", "dez",
                "onze", "doze", "treze", "catorze", "quinze", "dezesseis", "dezessete", "dezoito", "dezenove"]
    dezenas = ["", "", "vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa"]
    centenas = ["", "cento", "duzentos", "trezentos", "quatrocentos", "quinhentos", "seiscentos",
                "setecentos", "oitocentos", "novecentos"]
    if n < 20:
        return unidades[n]
    if n < 100:
        d, u = divmod(n, 10)
        return dezenas[d] + (" e " + unidades[u] if u else "")
    if n == 100:
        return "cem"
    if n < 1000:
        c, r = divmod(n, 100)
        return centenas[c] + (" e " + _inteiro_pt(r) if r else "")
    if n < 1000000:
        mil, r = divmod(n, 1000)
        head = "mil" if mil == 1 else _inteiro_pt(mil) + " mil"
        if not r:
            return head
        if r < 100 or r % 100 == 0:
            return head + " e " + _inteiro_pt(r)
        return head + " " + _inteiro_pt(r)
    if n < 1000000000:
        mi, r = divmod(n, 1000000)
        head = "um milhão" if mi == 1 else _inteiro_pt(mi) + " milhões"
        if not r:
            return head
        if r < 100 or r % 100 == 0:
            return head + " e " + _inteiro_pt(r)
        return head + " " + _inteiro_pt(r)
    return str(n)


def _normalize_numbers_pt(t):
    """Troca numeros, dinheiro, horas e datas por palavras (o XTTS pronuncia muito melhor e sem gaguejar)."""
    def _money_mil(m):
        try:
            return _inteiro_pt(int(m.group(1)) * 1000) + " reais"
        except Exception:
            return m.group(0)

    def _money_milhoes(m):
        try:
            return _inteiro_pt(int(m.group(1)) * 1000000) + " de reais"
        except Exception:
            return m.group(0)

    t = re.sub(r"R\$\s*(\d+)\s*milh(?:ões|oes)\b", _money_milhoes, t)
    t = re.sub(r"R\$\s*(\d+)\s*mil\b", _money_mil, t)

    def _pct(m):
        raw, frac = m.group(1), m.group(2)
        try:
            val = int(raw.replace(".", ""))
        except Exception:
            return m.group(0)
        s = _inteiro_pt(val)
        if frac:
            s += " vírgula " + " ".join(_inteiro_pt(int(ch)) for ch in frac)
        return s + " por cento"

    t = re.sub(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?\s*%", _pct, t)

    def _money(m):
        raw, cents = m.group(1), m.group(2)
        try:
            val = int(raw.replace(".", ""))
        except Exception:
            return m.group(0)
        s = _inteiro_pt(val) + (" real" if val == 1 and not cents else " reais")
        if cents:
            c = int(cents)
            if c:
                s += " e " + _inteiro_pt(c) + (" centavo" if c == 1 else " centavos")
        return s

    t = re.sub(r"R\$\s*(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?", _money, t)

    def _hora(m):
        h, mi = int(m.group(1)), int(m.group(2))
        sh = "uma hora" if h == 1 else "%s horas" % _inteiro_pt(h)
        if mi == 0:
            return sh
        return sh + " e " + _inteiro_pt(mi) + (" minuto" if mi == 1 else " minutos")

    t = re.sub(r"\b(\d{1,2})h(\d{2})\b", _hora, t)
    t = re.sub(r"\b(\d+),(\d{1,2})\b",
               lambda m: _inteiro_pt(int(m.group(1))) + ", " + " ".join(_inteiro_pt(int(ch)) for ch in m.group(2)), t)
    t = re.sub(r"\b\d{1,3}(?:\.\d{3})+\b", lambda m: _inteiro_pt(int(m.group(0).replace(".", ""))), t)
    t = re.sub(r"\b\d+\b", lambda m: _inteiro_pt(int(m.group(0))) if len(m.group(0)) <= 9 else m.group(0), t)
    return t


_CHEFE_VOC_RE = re.compile(r"(?i)(?:^|(?<=[.!?]\s)|(?<=[,;:]\s))chefe(?=\s*(?:[,.!?;:]|$))")


def limit_chefe(text, max_count=1):
    """Limita o vocativo 'chefe' na fala (evita 'chefe' repetido na mesma resposta)."""
    if not text or max_count is None or max_count < 0:
        return text
    matches = list(_CHEFE_VOC_RE.finditer(text))
    if len(matches) <= max_count:
        return text
    out = []
    last = 0
    kept = 0
    for m in matches:
        s, e = m.span()
        if kept < max_count:
            kept += 1
            continue
        rs = s
        while rs > last and text[rs - 1] in " \t":
            rs -= 1
        if rs > last and text[rs - 1] in ",;:":
            rs -= 1
        re_ = e
        while re_ < len(text) and text[re_] in " \t":
            re_ += 1
        if re_ < len(text) and text[re_] == ",":
            re_ += 1
        out.append(text[last:rs])
        last = re_
    out.append(text[last:])
    res = "".join(out)
    res = re.sub(r"\s+([,.!?])", r"\1", res)
    res = re.sub(r"([,;:])\s*[,;:]+", r"\1", res)
    res = re.sub(r"\s{2,}", " ", res).strip()
    return res


def sanitize_for_speech(text):
    t = text or ""
    t = re.sub(r"```.*?```", " (código na tela) ", t, flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"https?://\S+", "link", t)
    t = re.sub(r"[*_#>~|]+", " ", t)
    t = re.sub(r"(?m)^\s*[-•]\s*", "", t)
    t = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", t)
    try:
        max_chefe = int(CFG.get("max_chefe_per_speech", 1))
    except Exception:
        max_chefe = 1
    t = limit_chefe(t, max_chefe)
    t = _normalize_numbers_pt(t)
    # Mantem pontuacao de frase para o TTS produzir entonacao natural.
    # Simbolos sem funcao de fala continuam sendo removidos.
    t = re.sub(r"[^\w\s,.?!]", " ", t)
    t = t.replace("_", " ")
    t = re.sub(r"\s+[-–—]\s+", ", ", t)  # travessao vira pausa de fala
    # Reticencias longas podem gerar leitura estranha; um ponto final preserva a pausa.
    t = re.sub(r"\.{2,}", ".", t)
    # Remove somente tokens compostos apenas por pontuacao (ex.: "texto . ?").
    t = re.sub(r"(?<!\w)[.,;:!?]+(?=\s|$)", " ", t)
    # Reduz pontuacao repetida sem eliminar o sinal que define a entonacao.
    t = re.sub(r"([?!]){2,}", r"\1", t)
    t = re.sub(r"[;:]+", ",", t)
    t = t.replace('"', "").replace("'", "")
    t = re.sub(r"\s+([,.;?!])", r"\1", t)
    t = re.sub(r"([,.;?!])(?=[^\s\d,.;?!])", r"\1 ", t)
    t = re.sub(r"(?:\s*,\s*){2,}", ", ", t)
    t = re.sub(r"^[\s,;:]+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


# ----------------------------------------------------------------------------
# Voz (TTS + beep)
# ----------------------------------------------------------------------------
_pygame_ready = False


def _init_pygame():
    global _pygame_ready
    if _pygame_ready:
        return True
    try:
        import pygame
        pygame.mixer.pre_init(44100, -16, 1, int(CFG.get("audio_buffer", 2048)))
        out = CFG.get("output_device")
        if out:
            try:
                pygame.mixer.init(devicename=str(out))
                _pygame_ready = True
                return True
            except Exception as e:
                log("Caixa de som %r indisponivel (%s); usando o padrao" % (out, e))
        pygame.mixer.init()
        _pygame_ready = True
        return True
    except Exception as e:
        log("Falha ao iniciar audio (pygame): %s" % e)
        return False


def ensure_beep():
    if os.path.exists(BEEP_FILE):
        return
    try:
        import wave, math, struct
        sr = 44100
        dur = 0.14
        n = int(sr * dur)
        with wave.open(BEEP_FILE, "w") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            frames = bytearray()
            for i in range(n):
                env = min(1.0, i / (0.01 * sr), (n - i) / (0.02 * sr))
                v = int(11000 * env * math.sin(2 * math.pi * 880 * i / sr))
                frames += struct.pack("<h", v)
            w.writeframes(bytes(frames))
    except Exception as e:
        log("Falha ao criar beep.wav: %s" % e)


_CUE_CACHE = {}
_BEEP_SOUND = [None]


def _get_cue_sound(kind):
    """Cria (uma vez) e guarda o som curto de feedback para tocar sem atraso."""
    import pygame, math, struct
    snd = _CUE_CACHE.get(kind)
    if snd is not None:
        return snd
    sr = 44100
    if kind == "follow":
        parts = [(660, 0.05, 6500), (None, 0.04, 0), (880, 0.05, 6500)]
    else:
        parts = [(1175, 0.04, 5500)]
    buf = bytearray()
    for f, d, a in parts:
        n = int(sr * d)
        for i in range(n):
            env = min(1.0, i / (0.006 * sr), (n - i) / (0.012 * sr)) if f else 0.0
            buf += struct.pack("<h", int(a * env * math.sin(2 * math.pi * f * i / sr)) if f else 0)
    snd = pygame.mixer.Sound(buffer=bytes(buf))
    _CUE_CACHE[kind] = snd
    return snd


def warm_audio():
    """Inicializa a saida de audio e deixa bip/cues prontos na memoria (evita atraso no 1o bip)."""
    try:
        if not _init_pygame():
            return
        ensure_beep()
        if _BEEP_SOUND[0] is None:
            import pygame
            _BEEP_SOUND[0] = pygame.mixer.Sound(BEEP_FILE)
        for _k in ("follow", "oneshot"):
            _get_cue_sound(_k)
    except Exception as e:
        debug("warm_audio falhou: %s" % e)


def cue(kind):
    """Sons curtos para voce saber que ele esta ouvindo mesmo sem o bip de chamada.
    'follow' = conversa continua (pode falar sem dizer Jarvis): dois toques suaves.
    'oneshot' = ouviu o nome com a frase junto ('Jarvis, que horas sao'): um toque curto."""
    global _MUTE_UNTIL
    try:
        if not CFG.get("cue_sounds", True) or not _init_pygame():
            return
        snd = _get_cue_sound(kind)
        _MUTE_UNTIL = max(_MUTE_UNTIL, time.time() + snd.get_length() + 0.03)
        snd.play()
    except Exception as e:
        debug("cue falhou: %s" % e)


def beep():
    try:
        if not _init_pygame():
            return
        import pygame
        global _MUTE_UNTIL
        snd = _BEEP_SOUND[0]
        if snd is None:
            ensure_beep()
            snd = pygame.mixer.Sound(BEEP_FILE)
            _BEEP_SOUND[0] = snd
        hold = float(CFG.get("beep_hold_seconds", 0.18))
        ms = int(CFG.get("beep_ms", 70))
        if CFG.get("beep_fast", False):
            # modo rapido opcional: chama o olho e segue (mantido so se o config pedir)
            _MUTE_UNTIL = max(_MUTE_UNTIL, time.time() + ms / 1000.0 + 0.03)
            snd.play(maxtime=ms, fade_ms=8)
            return
        # padrao confiavel: toca o bip inteiro e espera ele sair antes de gravar o comando
        _MUTE_UNTIL = max(_MUTE_UNTIL, time.time() + max(hold, ms / 1000.0) + 0.03)
        snd.play()
        time.sleep(hold)
    except Exception as e:
        debug("beep falhou: %s" % e)


def audio_envelope(path, bucket_s=0.08):
    """Calcula o envelope (RMS por trecho de 80 ms) normalizado 0..1 de um arquivo de audio."""
    try:
        import av
        res = av.AudioResampler(format="s16", layout="mono", rate=SR)
        chunks = []
        with av.open(path) as c:
            for fr in c.decode(audio=0):
                for r in res.resample(fr):
                    chunks.append(bytes(r.planes[0])[:r.samples * 2])
        raw = b"".join(chunks)
        import numpy as np
        x = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        n = int(SR * bucket_s)
        if len(x) == 0:
            return []
        vals = [float(np.sqrt(np.mean(x[i:i + n] ** 2))) for i in range(0, len(x) - n + 1, n)]
        if not vals:
            return []
        mx = max(vals) or 1.0
        return [round(min(1.0, (v / mx) ** 0.65), 3) for v in vals]
    except Exception as e:
        debug("envelope falhou (%s): %s" % (path, e))
        return []


def play_media(path, with_levels=True, captions=None, prog_base=0.0, prog_span=1.0):
    """Toca mp3/wav pelo pygame e, se with_levels, envia o envelope ao overlay em sincronia.

    prog_base/prog_span situam este arquivo dentro da fala inteira (legenda em frases)."""
    global _MUTE_UNTIL
    try:
        import phone_server as _ph
        if _ph.remote_call_active() and _ph.remote_play_file(path):
            _MUTE_UNTIL = max(_MUTE_UNTIL, time.time() + 86400)
            try:
                debug("audio enviado ao telefone: %s" % os.path.basename(path))
            except Exception:
                pass
            return True
    except Exception as e:
        debug("envio de audio para o telefone falhou: %s" % e)
    if not _init_pygame():
        return False
    import pygame
    guard = float(CFG.get("echo_guard_seconds", 0.55))
    env = audio_envelope(path) if with_levels else []
    cap_full = None
    cap_parts = []
    cap_cum = []
    if captions:
        cap_full = captions[0] or ""
        cap_parts = [p for p in (captions[1] or []) if p]
        if cap_parts:
            total = sum(max(1, len(p)) for p in cap_parts)
            acc = 0.0
            for p in cap_parts:
                acc += max(1, len(p)) / float(total)
                cap_cum.append(acc)
    dur = len(env) * 0.08 if env else 0.0
    # microfone mudo durante toda a fala + cauda (evita o Jarvis ouvir a propria voz)
    _MUTE_UNTIL = max(_MUTE_UNTIL, time.time() + (dur if dur > 0 else 0.9) + guard)
    cap_last = -1
    cap_t = 0.0
    try:
        try:
            pygame.mixer.music.set_volume(1.0)
        except Exception:
            pass
        pygame.mixer.music.load(path)
        pygame.mixer.music.play()
        t0 = time.monotonic()
        sent = 0
        interrupted = False
        while pygame.mixer.music.get_busy():
            if _STOP_SPEAKING.is_set():
                interrupted = True
                try:
                    pygame.mixer.music.stop()
                except Exception:
                    pass
                break
            _MUTE_UNTIL = max(_MUTE_UNTIL, time.time() + 0.35)
            elapsed = time.monotonic() - t0
            if env:
                idx = int(elapsed / 0.08)
                upto = min(len(env), idx + 1)
                while sent < upto:
                    ov_send({"t": "lvl", "w": "jarvis", "v": env[sent]})
                    sent += 1
            if cap_parts:
                frac = prog_base + prog_span * (max(0.0, min(1.0, elapsed / dur)) if dur > 0 else 0.0)
                ci = 0
                while ci < len(cap_cum) - 1 and frac > cap_cum[ci]:
                    ci += 1
                if ci != cap_last or (elapsed - cap_t) >= 0.15:
                    cap_last = ci
                    cap_t = elapsed
                    ov_cap_live(cap_parts[ci], cap_full, round(frac, 3))
            time.sleep(0.035)
        if interrupted:
            _MUTE_UNTIL = time.time() + 0.12
            try:
                pygame.mixer.music.unload()
            except Exception:
                pass
            return True
        if cap_parts and prog_span >= 1.0:
            ov_cap_live(cap_parts[-1], cap_full, 1.0)
        _MUTE_UNTIL = max(_MUTE_UNTIL, time.time() + guard)
        # deixa o buffer da placa de som esvaziar: sem isso o final da frase era engolido
        time.sleep(float(CFG.get("tts_tail_seconds", 0.40)))
        try:
            pygame.mixer.music.unload()
        except Exception:
            pass
        return True
    except Exception as e:
        log("Falha ao tocar audio: %s" % e)
        return False


def play_mp3(path):
    return play_media(path, with_levels=True)


def fallback_sapi(text, with_levels=True):
    """TTS local (SAPI). Gera WAV para tocar com envelope no overlay; se falhar, fala direto."""
    wav = os.path.join(TMP, "sapi_%d.wav" % os.getpid())
    played = False
    try:
        import base64
        b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
        wsp = wav.replace("'", "''")
        ps = (
            "Add-Type -AssemblyName System.Speech;"
            "$t=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%s'));"
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "try{$s.SelectVoice('Microsoft Maria Desktop')}catch{};"
            "$s.Rate=0;"
            "try{$s.SetOutputToWaveFile('%s');$s.Speak($t);$s.Dispose()}catch{try{$s.SetOutputToDefaultAudioDevice()}catch{};$s.Speak($t)}"
            % (b64, wsp)
        )
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        subprocess.run(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=120, startupinfo=si, creationflags=subprocess.CREATE_NO_WINDOW)
        if os.path.exists(wav) and os.path.getsize(wav) > 500:
            played = play_media(wav, with_levels=with_levels)
    except Exception as e:
        log("Falha no TTS fallback (SAPI): %s" % e)
    finally:
        try:
            if os.path.exists(wav):
                os.remove(wav)
        except Exception:
            pass


_tts_counter = 0


TTS_CACHE = os.path.join(BASE, "cache", "tts")
KOKORO_DIR = os.path.join(MODELS, "kokoro")
_kokoro = None
_kokoro_failed = False


def _get_kokoro():
    """Carrega o Kokoro ONNX (voz neural local) uma unica vez."""
    global _kokoro, _kokoro_failed
    if _kokoro is not None:
        return _kokoro
    if _kokoro_failed:
        return None
    try:
        from kokoro_onnx import Kokoro
        t0 = time.time()
        _kokoro = Kokoro(os.path.join(KOKORO_DIR, "kokoro-v1.0.onnx"),
                         os.path.join(KOKORO_DIR, "voices-v1.0.bin"))
        log("Voz Kokoro carregada em %.1fs" % (time.time() - t0))
        return _kokoro
    except Exception as e:
        _kokoro_failed = True
        log("Kokoro indisponivel: %s" % e)
        return None


def _cache_path(key, ext):
    try:
        os.makedirs(TTS_CACHE, exist_ok=True)
        return os.path.join(TTS_CACHE, key + ext)
    except Exception:
        return None


def _boost_tts(samples, drive=2.0, peak_out=0.86):
    """Aumenta o volume percebido da voz com limitador suave (tanh) e folga para nao estourar."""
    import numpy as np, math
    x = np.asarray(samples, dtype=np.float32)
    if x.size == 0:
        return x
    x = x - float(np.mean(x))
    peak = float(np.max(np.abs(x))) or 1.0
    x = x / peak
    y = np.tanh(x * drive) / math.tanh(drive)
    return (y * peak_out).astype(np.float32)


CANORA_DIR = os.path.join(MODELS, "canora")
_canora = None
_canora_failed = False
_canora_styles = {}


def _get_canora():
    """Carrega o Canora Portuguese (voz rafael: masculina adulta, grave e calma) via ONNX."""
    global _canora, _canora_failed
    if _canora is not None:
        return _canora
    if _canora_failed:
        return None
    try:
        import onnxruntime as ort
        espeak_dir = os.path.join(CANORA_DIR, "espeak", "eSpeak NG")
        exe = os.path.join(espeak_dir, "espeak-ng.exe")
        if os.path.exists(exe):
            os.environ.setdefault("ESPEAK_NG_BIN", exe)
            os.environ.setdefault("ESPEAK_NG_PATH", espeak_dir)
        if CANORA_DIR not in sys.path:
            sys.path.insert(0, CANORA_DIR)
        import g2p_pt
        g2p = g2p_pt.PortugueseG2P()
        with open(os.path.join(CANORA_DIR, "config.json"), "r", encoding="utf-8") as f:
            vocab = json.load(f)["vocab"]
        so = ort.SessionOptions()
        so.log_severity_level = 3
        t0 = time.time()
        sess = ort.InferenceSession(os.path.join(CANORA_DIR, "canora.onnx"), so,
                                    providers=["CPUExecutionProvider"])
        _canora = (g2p, vocab, sess, g2p_pt)
        log("Voz Canora (rafael) carregada em %.1fs" % (time.time() - t0))
        return _canora
    except Exception as e:
        _canora_failed = True
        log("Canora indisponivel: %s" % e)
        return None


def _canora_style(name):
    import numpy as np
    p = os.path.join(CANORA_DIR, "voices", name + ".bin")
    if not os.path.exists(p):
        p = os.path.join(CANORA_DIR, "voices", "rafael.bin")
    st = _canora_styles.get(p)
    if st is None:
        st = np.fromfile(p, dtype=np.float32).reshape(510, 256)
        _canora_styles[p] = st
    return st


def _canora_synth(text, voice_name="rafael", speed=1.05):
    """Sintetiza texto em pt-BR com o Canora (modelo Kokoro fine-tuned, voz rafael)."""
    import numpy as np
    loaded = _get_canora()
    if loaded is None:
        raise RuntimeError("Canora nao carregado")
    g2p, vocab, sess, _g2p_pt = loaded
    style = _canora_style(voice_name)

    def run_one(piece):
        phon, _ = g2p(piece)
        if not phon:
            return None
        ids = [0] + [vocab[p] for p in phon if p in vocab] + [0]
        st = style[min(max(len(phon) - 1, 0), 509)]
        out = sess.run(None, {
            "input_ids": np.array([ids], dtype=np.int64),
            "style": st.reshape(1, 256).astype(np.float32),
            "speed": np.array([speed], dtype=np.float32),
        })[0].reshape(-1)
        return _boost_tts(out.astype(np.float32))

    phon_all, _ = g2p(text)
    if len(phon_all) <= 420:
        audio = run_one(text)
        if audio is None:
            return None
        return audio, 24000
    # texto longo: sintetiza por frase e junta com uma pausa curta
    parts = [p.strip() for p in re.split(r"(?<=[.!?;:])\s+", text) if p.strip()]
    pieces = []
    for part in parts:
        a = run_one(part)
        if a is not None:
            pieces.append(a)
    if not pieces:
        return None
    gap = np.zeros(int(0.18 * 24000), dtype=np.float32)
    joined = []
    for i, a in enumerate(pieces):
        if i:
            joined.append(gap)
        joined.append(a)
    return np.concatenate(joined), 24000


def _split_tts_piece(piece, limit=179):
    """Divide frases longas em blocos de ate 180 caracteres, sem cortar palavras."""
    remaining = (piece or "").strip()
    out = []
    while len(remaining) > limit:
        # Prefere uma pausa natural perto do limite.
        cut = -1
        for mark in (",", ";", ":"):
            pos = remaining.rfind(mark, 0, limit + 1)
            if pos >= int(limit * 0.55):
                cut = max(cut, pos + 1)
        if cut < 0:
            cut = remaining.rfind(" ", 0, limit + 1)
        if cut <= 0:
            cut = limit
        part = remaining[:cut].strip()
        remaining = remaining[cut:].strip()
        if part and part[-1] not in ",;:!?.":
            part += ","
        if part:
            out.append(part)
    if remaining:
        out.append(remaining)
    return out


def _canora_split_sentences(text):
    """Divide por frases completas e limita cada trecho a 180 caracteres."""
    raw_parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text or "") if p.strip()]
    out = []
    for part in raw_parts:
        if normalize(part):
            out.extend(_split_tts_piece(part, 179))
    return [p for p in out if normalize(p)]


def _smooth_tts_audio(samples, sr, head_ms=40, tail_ms=70, fade_ms=14,
                      max_pause_ms=320, target_pause_ms=200):
    """Tira silencio/ruido das pontas, encurta pausas longas e suaviza inicio/fim.

    Usa RMS por quadros de 10 ms (e nao o pico de cada amostra) para reconhecer silencio:
    o XTTS costuma deixar um chiado/ruido baixo entre frases que, medido pelo pico, parecia
    fala e virava uma pausa longa. Pausas internas acima de max_pause_ms sao reduzidas para
    target_pause_ms com micro crossfade, mantendo a leitura continua e natural.
    """
    import numpy as np
    x = np.asarray(samples, dtype=np.float32)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if x.size == 0:
        return x
    win = max(1, int(sr * 0.01))

    def _framed_rms(sig):
        nf = len(sig) // win
        if nf < 1:
            return np.zeros(0, dtype=np.float32)
        return np.sqrt(np.mean(sig[:nf * win].reshape(nf, win) ** 2, axis=1))

    peak = float(np.max(np.abs(x))) or 1.0
    thr = max(0.004, peak * 0.035)
    rms = _framed_rms(x)
    loud = np.flatnonzero(rms > thr)
    if loud.size:
        a = max(0, int(loud[0] * win - sr * head_ms / 1000.0))
        b = min(len(x), int((loud[-1] + 1) * win + sr * tail_ms / 1000.0))
        x = x[a:b]
    # encurta pausas internas longas (silencio ou ruido baixo entre frases)
    peak = float(np.max(np.abs(x))) or 1.0
    thr = max(0.004, peak * 0.035)
    rms = _framed_rms(x)
    if rms.size >= 3:
        quiet = rms <= thr
        runs = []
        start = None
        for i, q in enumerate(quiet):
            if q and start is None:
                start = i
            elif not q and start is not None:
                runs.append((start, i))
                start = None
        if start is not None:
            runs.append((start, rms.size))
        max_pause = int(sr * max_pause_ms / 1000.0)
        keep_half = int(sr * (target_pause_ms / 1000.0) / 2.0)
        pieces = []
        pos = 0
        for r0, r1 in runs:
            s0, s1 = r0 * win, r1 * win
            if s0 <= 0 or s1 >= len(x) - win:
                continue  # pontas: o corte de ponta ja resolveu
            if (s1 - s0) > max_pause:
                cut_a = s0 + keep_half
                cut_b = s1 - keep_half
                if cut_b - cut_a > int(0.02 * sr):
                    pieces.append(x[pos:cut_a])
                    pos = cut_b
        if pieces:
            pieces.append(x[pos:])
            xf = max(1, int(sr * 0.006))
            out = pieces[0]
            for p in pieces[1:]:
                if len(out) > xf and len(p) > xf:
                    t = np.linspace(0.0, 1.0, xf, dtype=np.float32)
                    mixed = out[-xf:] * (1.0 - t) + p[:xf] * t
                    out = np.concatenate([out[:-xf], mixed, p[xf:]])
                else:
                    out = np.concatenate([out, p])
            x = out.astype(np.float32)
    n = max(1, int(sr * fade_ms / 1000.0))
    if len(x) > 2 * n:
        x = x.copy()
        ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
        x[:n] = x[:n] * ramp
        x[-n:] = x[-n:] * ramp[::-1]
    return x.astype(np.float32)


def _xtts_split_chunks(text, for_synthesis=False):
    """Divide em frases completas; opcionalmente separa o ponto final do texto enviado ao XTTS."""
    parts = _canora_split_sentences(text)
    out = []
    for p in parts:
        p = p.strip()
        if len(p) > 170:
            # frase muito longa: divide so nas virgulas, em blocos confortaveis (~140 chars)
            sub = [s.strip() for s in re.split(r"(?<=[,;])\s+", p) if s.strip()]
            merged, cur = [], ""
            for s in sub:
                if cur and len(cur) + len(s) + 1 > 140:
                    merged.append(cur)
                    cur = s
                else:
                    cur = (cur + " " + s).strip()
            if cur:
                merged.append(cur)
            out.extend(merged if merged else [p])
        else:
            out.append(p)
    out = [x for x in out if normalize(x)]
    if for_synthesis:
        # O ponto final serve para dividir as frases (acima) e vira pausa entre os blocos,
        # mas nao vai para o XTTS: se ele recebe o ".", em alguns casos fala a palavra "ponto"
        # em vez de so fazer a pausa. Interrogacao/exclamacao continuam para manter a entonacao.
        out = [re.sub(r"\.$", "", x).rstrip() for x in out]
        out = [x for x in out if normalize(x)]
    # primeira frase longa: comeca com um bloco curto (corte natural em virgula) para o audio sair mais rapido
    if out:
        first = out[0]
        if len(first) > 70:
            cuts = list(re.finditer(r"[,;:]\s+", first))
            best = None
            for m in cuts:
                if 28 <= m.start() <= 65:
                    best = m
                    break
            if best is None:
                for m in cuts:
                    if 20 <= m.start() <= 90:
                        best = m
                        break
            if best is not None:
                head = first[:best.start() + 1].strip()
                tail = first[best.start() + 1:].strip()
                if normalize(head) and normalize(tail):
                    out = [head, tail] + out[1:]
    return out


XTTS_DIR = os.path.join(MODELS, "xtts")
XTTS_REF = os.path.join(XTTS_DIR, "ref_rogerio_clean.wav")


def _resolve_xtts_ref(ref):
    """Aceita caminho completo, nome dentro de models/xtts ou vazio (padrao)."""
    if not ref:
        return XTTS_REF
    if os.path.exists(ref):
        return ref
    for cand in (os.path.join(XTTS_DIR, ref), os.path.join(XTTS_DIR, os.path.basename(ref))):
        if os.path.exists(cand):
            return cand
    return ref
_XTTS_PREFIX = "@@XTTS@@"
_xtts_proc = None
_xtts_ready = False
_xtts_failed = False
_xtts_lock = threading.Lock()
_xtts_req_lock = threading.Lock()
_xtts_req_id = 0
_xtts_lines = queue.Queue()


def _xtts_stop():
    global _xtts_proc, _xtts_ready
    p = _xtts_proc
    _xtts_proc = None
    _xtts_ready = False
    if p is not None:
        try:
            if p.poll() is None:
                try:
                    p.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    p.stdin.flush()
                except Exception:
                    pass
                try:
                    p.wait(timeout=2)
                except Exception:
                    p.terminate()
                    try:
                        p.wait(timeout=2)
                    except Exception:
                        p.kill()
        except Exception:
            pass


def _xtts_read_msg(timeout):
    end = time.time() + timeout
    while True:
        rem = end - time.time()
        if rem <= 0:
            return None
        try:
            line = _xtts_lines.get(timeout=rem)
        except queue.Empty:
            return None
        line = (line or "").strip()
        if not line.startswith(_XTTS_PREFIX):
            continue
        try:
            return json.loads(line[len(_XTTS_PREFIX):].strip())
        except Exception:
            continue


def _xtts_worker_failed(msg):
    global _xtts_failed, _xtts_ready
    log("XTTS worker falhou (%s); usando voz de reserva" % msg)
    _xtts_failed = True
    _xtts_ready = False
    _xtts_stop()


def _get_xtts():
    """Sobe o worker isolado do XTTS-v2 (processo separado) e espera ficar pronto."""
    global _xtts_proc, _xtts_ready, _xtts_failed, _xtts_lines
    if _xtts_ready and _xtts_proc is not None and _xtts_proc.poll() is None:
        return True
    if _xtts_failed:
        return False
    with _xtts_lock:
        if _xtts_ready and _xtts_proc is not None and _xtts_proc.poll() is None:
            return True
        if _xtts_failed:
            return False
        try:
            py = os.path.join(BASE, ".venv", "Scripts", "python.exe")
            if not os.path.exists(py):
                py = sys.executable
            worker = os.path.join(BASE, "xtts_worker.py")
            if not os.path.exists(worker):
                _xtts_failed = True
                log("XTTS indisponivel: worker ausente")
                return False
            env = dict(os.environ)
            env["PATH"] = os.pathsep.join(
                [p for p in env.get("PATH", "").split(os.pathsep)
                 if "site-packages" not in p.lower() or "nvidia" not in p.lower()])
            env["COQUI_TOS_AGREED"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
            wlog = open(os.path.join(LOGS, "xtts_worker.log"), "a", encoding="utf-8")
            _xtts_lines = queue.Queue()
            t0 = time.time()
            p = subprocess.Popen([py, worker], cwd=BASE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=wlog, text=True, encoding="utf-8", errors="replace",
                                 bufsize=1, env=env,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _xtts_proc = p

            def _reader():
                try:
                    for ln in p.stdout:
                        _xtts_lines.put(ln)
                except Exception:
                    pass
                _xtts_lines.put("")

            threading.Thread(target=_reader, daemon=True, name="xtts-reader").start()
            deadline = time.time() + 120
            ready = None
            while time.time() < deadline:
                if p.poll() is not None:
                    break
                msg = _xtts_read_msg(1.0)
                if msg is not None and "ready" in msg:
                    ready = msg
                    break
            if ready and ready.get("ready"):
                _xtts_ready = True
                log("Voz XTTS v2 pronta em %.1fs (%s, worker pid=%d)" % (
                    time.time() - t0, ready.get("device"), p.pid))
                return True
            err = (ready or {}).get("error", "worker nao respondeu")
            log("XTTS indisponivel: %s" % err)
            _xtts_failed = True
            _xtts_stop()
            return False
        except Exception as e:
            _xtts_failed = True
            log("XTTS indisponivel: %s" % e)
            _xtts_stop()
            return False


def _xtts_synth_raw(text, speed=1.03, speaker_wav=None, language="pt"):
    """Sintetiza no worker isolado (processo separado) e retorna (float32, 24000)."""
    global _xtts_req_id
    ref = _resolve_xtts_ref(speaker_wav)
    if not os.path.exists(ref):
        raise RuntimeError("referencia de voz ausente: %s" % ref)
    if not _get_xtts():
        raise RuntimeError("XTTS nao carregado")
    with _xtts_req_lock:
        p = _xtts_proc
        if p is None or p.poll() is not None or not _xtts_ready:
            _xtts_worker_failed("worker parado")
            raise RuntimeError("XTTS worker parado")
        _xtts_req_id += 1
        rid = _xtts_req_id
        out = os.path.join(TMP, "xtts_worker_%d_%d.wav" % (os.getpid(), rid))
        req = {"id": rid, "text": text, "speed": float(speed), "ref": ref,
               "lang": language, "out": out}
        for k in ("xtts_temperature", "xtts_top_p", "xtts_top_k", "xtts_repetition_penalty", "xtts_length_penalty"):
            v = CFG.get(k)
            if v is not None:
                req[k.replace("xtts_", "")] = v
        try:
            p.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
            p.stdin.flush()
        except Exception as e:
            _xtts_worker_failed("falha ao enviar: %s" % e)
            raise RuntimeError("XTTS worker morto")
        msg = None
        deadline = time.time() + 90
        while time.time() < deadline:
            if p.poll() is not None:
                break
            m = _xtts_read_msg(1.0)
            if m is None:
                continue
            if m.get("id") == rid:
                msg = m
                break
        if msg is None:
            _xtts_worker_failed("sem resposta (timeout ou crash)")
            raise RuntimeError("XTTS worker nao respondeu")
        if not msg.get("ok"):
            try:
                os.remove(out)
            except Exception:
                pass
            raise RuntimeError(msg.get("error", "erro no XTTS"))
        import soundfile as sf
        try:
            samples, sr = sf.read(out, dtype="float32")
        finally:
            try:
                os.remove(out)
            except Exception:
                pass
        return _smooth_tts_audio(samples, sr), sr


_PUNCT_SPOKEN_WORDS = ("ponto", "interrogacao", "exclamacao", "virgula", "reticencias")
_TTS_CACHE_OK_VERSION = "v3"


def _has_word_stem(words, stem):
    return any(w.startswith(stem) for w in words)


def _tts_cache_mark_ok(cached):
    """Marca o WAV em cache como ja conferido (sem pontuacao falada)."""
    if not cached:
        return
    try:
        with open(cached + ".ok", "w", encoding="utf-8") as f:
            f.write(_TTS_CACHE_OK_VERSION)
    except Exception:
        pass


def _tts_cache_is_ok(cached):
    try:
        if not cached or not os.path.exists(cached) or not os.path.exists(cached + ".ok"):
            return False
        with open(cached + ".ok", "r", encoding="utf-8") as f:
            return f.read().strip() == _TTS_CACHE_OK_VERSION
    except Exception:
        return False


def _tts_spoken_punct(text, samples, sr):
    """True se o audio gerado parece ter FALADO o nome de uma pontuacao que esta no texto.

    A pontuacao e mantida no texto enviado ao XTTS para dar a entonação correta; em raros casos
    o modelo fala "ponto"/"interrogação" em vez de so fazer a pausa. Conferimos o audio gerado
    com o Whisper local (o mesmo do Jarvis): se a palavra aparecer sem existir no texto, refaz."""
    if not CFG.get("tts_punct_guard", True):
        return False
    eng = _ENGINE[0]
    if eng is None or getattr(eng, "small", None) is None:
        return False
    try:
        nt = normalize(text)
        present = set(nt.split())
        suspect_stems = []
        if "." in text and not _has_word_stem(present, "pont"):
            suspect_stems.append(("pont", "ponto"))
        if "?" in text and not _has_word_stem(present, "interrog"):
            suspect_stems.append(("interrog", "interrogacao"))
        if "!" in text and not _has_word_stem(present, "exclam"):
            suspect_stems.append(("exclam", "exclamacao"))
        if not suspect_stems:
            return False
        import numpy as np
        x = np.asarray(samples, dtype=np.float32)
        if x.ndim > 1:
            x = x.mean(axis=1)
        if x.size < int(sr * 0.12):
            return False
        n16 = max(1, int(len(x) * float(SR) / float(sr)))
        xi = np.interp(np.linspace(0.0, len(x) - 1, n16), np.arange(len(x)), x).astype(np.float32)
        a16 = (np.clip(xi, -1.0, 1.0) * 32767.0).astype(np.int16)
        heard = eng.transcribe(a16, eng.small, beam=1, prompt="")
        words = set(normalize(heard).split())
        hit = [label for stem, label in suspect_stems if _has_word_stem(words, stem)]
        if hit:
            log("TTS: pontuacao falada detectada (%s) em %r -> %r" % (",".join(hit), text[:80], heard[:120]))
            return True
        return False
    except Exception as e:
        debug("conferencia de pontuacao na fala falhou: %s" % e)
        return False


def _xtts_synth(text, speed=1.03, speaker_wav=None, language="pt"):
    """Sintetiza preservando a pontuacao (entonação certa) e refazendo se o XTTS verbalizar
    a pontuacao ("ponto", "interrogação"...). Ultimo recurso (muito raro) tira so a pontuacao final."""
    tries = 1
    if CFG.get("tts_punct_guard", True):
        tries = 1 + max(0, int(CFG.get("tts_punct_retries", 1)))
    last = None
    for i in range(tries):
        samples, sr = _xtts_synth_raw(text, speed, speaker_wav, language)
        last = (samples, sr)
        if not _tts_spoken_punct(text, samples, sr):
            return samples, sr
        log("TTS: tentativa %d falou pontuacao; gerando de novo" % (i + 1))
    stripped = re.sub(r"[.,;:!?…]+$", "", text).rstrip()
    if stripped and normalize(stripped) != normalize(text):
        return _xtts_synth_raw(stripped, speed, speaker_wav, language)
    return last


_VISION_PREFIX = "@@VISION@@"
_vision_proc = None
_vision_ready = False
_vision_failed = False
_vision_lock = threading.Lock()
_vision_req_lock = threading.Lock()
_vision_req_id = 0
_vision_lines = queue.Queue()
_vision_last_used = [0.0]   # ultimo uso da visao local (para descarregar da VRAM quando ociosa)


def _vision_stop():
    global _vision_proc, _vision_ready
    p = _vision_proc
    _vision_proc = None
    _vision_ready = False
    if p is not None:
        try:
            if p.poll() is None:
                try:
                    p.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    p.stdin.flush()
                except Exception:
                    pass
                try:
                    p.wait(timeout=2)
                except Exception:
                    p.terminate()
                    try:
                        p.wait(timeout=2)
                    except Exception:
                        p.kill()
        except Exception:
            pass


def _vision_read_msg(timeout):
    end = time.time() + timeout
    while True:
        rem = end - time.time()
        if rem <= 0:
            return None
        try:
            line = _vision_lines.get(timeout=rem)
        except queue.Empty:
            return None
        line = (line or "").strip()
        if not line.startswith(_VISION_PREFIX):
            continue
        try:
            return json.loads(line[len(_VISION_PREFIX):].strip())
        except Exception:
            continue


def _vision_worker_failed(msg):
    global _vision_failed, _vision_ready
    log("Visao local falhou (%s); usando leitura de controles como reserva" % msg)
    _vision_failed = True
    _vision_ready = False
    _vision_stop()


def _get_vision():
    global _vision_proc, _vision_ready, _vision_failed, _vision_lines
    if _vision_ready and _vision_proc is not None and _vision_proc.poll() is None:
        return True
    if _vision_failed or not CFG.get("vision_enabled", True):
        return False
    with _vision_lock:
        if _vision_ready and _vision_proc is not None and _vision_proc.poll() is None:
            return True
        if _vision_failed:
            return False
        try:
            py = os.path.join(BASE, ".venv", "Scripts", "python.exe")
            if not os.path.exists(py):
                py = sys.executable
            worker = os.path.join(BASE, "vision_worker.py")
            if not os.path.exists(worker):
                _vision_failed = True
                return False
            env = dict(os.environ)
            env["PATH"] = os.pathsep.join(
                [p for p in env.get("PATH", "").split(os.pathsep)
                 if "site-packages" not in p.lower() or "nvidia" not in p.lower()])
            env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
            env["TOKENIZERS_PARALLELISM"] = "false"
            env["PYTHONIOENCODING"] = "utf-8"
            vlog = open(os.path.join(LOGS, "vision_worker.log"), "a", encoding="utf-8")
            _vision_lines = queue.Queue()
            t0 = time.time()
            p = subprocess.Popen([py, worker], cwd=BASE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=vlog, text=True, encoding="utf-8", errors="replace",
                                 bufsize=1, env=env,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _vision_proc = p

            def _reader():
                try:
                    for ln in p.stdout:
                        _vision_lines.put(ln)
                except Exception:
                    pass
                _vision_lines.put("")

            threading.Thread(target=_reader, daemon=True, name="vision-reader").start()
            deadline = time.time() + 240
            ready = None
            while time.time() < deadline:
                if p.poll() is not None:
                    break
                msg = _vision_read_msg(1.0)
                if msg is not None and "ready" in msg:
                    ready = msg
                    break
            if ready and ready.get("ready"):
                _vision_ready = True
                _vision_last_used[0] = time.time()
                log("Visao local (SmolVLM) pronta em %.1fs (%s, worker pid=%d)" % (
                    time.time() - t0, ready.get("device"), p.pid))
                return True
            err = (ready or {}).get("error", "worker nao respondeu")
            log("Visao local indisponivel: %s" % err)
            _vision_failed = True
            _vision_stop()
            return False
        except Exception as e:
            _vision_failed = True
            log("Visao local indisponivel: %s" % e)
            _vision_stop()
            return False


def vision_ask(image_path, question, max_new=90):
    global _vision_req_id
    if not _get_vision():
        raise RuntimeError("visao local nao carregada")
    with _vision_req_lock:
        _vision_last_used[0] = time.time()
        p = _vision_proc
        if p is None or p.poll() is not None or not _vision_ready:
            _vision_worker_failed("worker parado")
            raise RuntimeError("worker de visao parado")
        _vision_req_id += 1
        rid = _vision_req_id
        req = {"id": rid, "image": image_path, "question": question, "max_new": int(max_new)}
        try:
            p.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
            p.stdin.flush()
        except Exception as e:
            _vision_worker_failed("falha ao enviar: %s" % e)
            raise RuntimeError("worker de visao morto")
        msg = None
        deadline = time.time() + 60
        while time.time() < deadline:
            if p.poll() is not None:
                break
            m = _vision_read_msg(1.0)
            if m is None:
                continue
            if m.get("id") == rid:
                msg = m
                break
        if msg is None:
            _vision_worker_failed("sem resposta (timeout ou crash)")
            raise RuntimeError("visao local nao respondeu")
        if not msg.get("ok"):
            raise RuntimeError(msg.get("error", "erro na visao local"))
        _vision_last_used[0] = time.time()
        return (msg.get("text") or "").strip()


def _vision_idle_watch():
    """Descarrega a visao local da VRAM depois de ficar ociosa (ela so ocupa GPU quando usada)."""
    while True:
        time.sleep(5.0)
        try:
            idle_for = float(CFG.get("vision_idle_unload_seconds", 60))
            if idle_for <= 0:
                continue
            last = _vision_last_used[0]
            if last <= 0.0 or time.time() - last < idle_for:
                continue
            with _vision_req_lock:
                if time.time() - _vision_last_used[0] < idle_for:
                    continue
                p = _vision_proc
                if p is not None and p.poll() is None and _vision_ready:
                    log("Visao local ociosa por %.0fs; descarregando da VRAM" % (time.time() - last))
                    _vision_stop()
                    _vision_last_used[0] = 0.0
        except Exception as e:
            debug("vision idle watch erro: %s" % e)


def ensure_pointer_overlay():
    """Sobe o halo bonito do ponteiro (processo separado; sai sozinho se a porta estiver ocupada)."""
    try:
        py = os.path.join(BASE, ".venv", "Scripts", "pythonw.exe")
        if not os.path.exists(py):
            py = sys.executable
        script = os.path.join(BASE, "pointer_overlay.py")
        if not os.path.exists(script):
            return
        subprocess.Popen([py, script], cwd=BASE, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        log("Pointer overlay nao iniciou: %s" % e)


def screen_look(question=None, max_new=90):
    """Enxerga a tela localmente sem tokens: OCR (RapidOCR pt) + janela ativa; SmolVLM para visual."""
    try:
        import pc_control
    except Exception as e:
        return "Não consegui acessar a tela agora, chefe."
    shot = None
    qlow = (question or "").lower()
    want_text = bool(re.search(r"transcrev|\btexto\b|escrito|\ble(ia|r)?\b|ler", qlow))
    want_visual = bool(re.search(r"descrev|imagem|foto|v[ií]deo|jogo|filme|o que (tem|h[aá]|est[aá]|acontece)|o que voc[eê] v[eê]|enxerg", qlow))
    try:
        shot = os.path.join(TMP, "screen_look_%d.png" % int(time.time() * 1000))
        pc_control.take_screenshot(shot)
        lines = []
        try:
            from screen_ocr import ocr_lines
            lines = [ln for ln in ocr_lines(shot, max_lines=35) if len(ln.strip()) >= 2]
        except Exception as e:
            debug("ocr tela falhou: %s" % e)
        w = pc_control.active_window() or {}
        win = (w.get("title") or w.get("app") or "").strip()
        text_all = " | ".join(lines)
        vlm_txt = ""
        if (want_visual and not want_text) or len(text_all) < 12:
            try:
                q = question or "Descreva em português do Brasil, em até 2 frases curtas, o que está na tela do computador."
                vlm_txt = vision_ask(shot, q, max_new=max_new) or ""
                low = vlm_txt.lower()
                if any(x in low for x in ("ainda não temos", "não tenho informações", "nao tenho informacoes", "não há informações")):
                    vlm_txt = ""
            except Exception as e:
                debug("screen_look visao falhou: %s" % e)
        if vlm_txt and (not lines or len(text_all) < 12):
            return vlm_txt
        if want_text:
            if lines:
                return ("Na tela está escrito: " + " | ".join(lines[:8]))[:420]
            if vlm_txt:
                return vlm_txt[:360]
        if lines:
            key = [ln for ln in lines if len(ln) >= 6][:6] or lines[:4]
            prefix = ("A janela ativa é %s, chefe. " % win) if win else ""
            return (prefix + "Na tela: " + " | ".join(key))[:420]
        if vlm_txt:
            return vlm_txt[:360]
        if win:
            return "A janela ativa é %s, chefe." % win
        return "Não consegui identificar nada na tela agora, chefe."
    except Exception as e:
        debug("screen_look erro: %s" % e)
        return "Não consegui enxergar a tela agora, chefe."
    finally:
        try:
            if shot and os.path.exists(shot):
                os.remove(shot)
        except Exception:
            pass


def prewarm_tts():
    """Pre-gera frases curtas frequentes no cache XTTS para respostas locais instantaneas."""
    if str(CFG.get("tts_engine", "xtts")).lower() != "xtts":
        return
    if not _get_xtts():
        return
    xref = _resolve_xtts_ref(CFG.get("xtts_speaker_wav"))
    xspeed = float(CFG.get("xtts_speed", 1.1))
    phrases = [
        "Feito, chefe.",
        "Pronto, chefe.",
        "Pronto, chefe!",
        "Já estou abrindo, chefe.",
        "Tarefas canceladas, chefe.",
        "Tarefa cancelada, chefe.",
        "Cancelado, chefe. Não mexi em nada.",
        "Sem problema, chefe. Fico por aqui caso precise.",
        "Como quiser, chefe. É só chamar quando precisar.",
        "Sem problema, chefe. Deixo quieto.",
        "Entendido, chefe. Vou baixar a guarda por aqui - até já.",
        "Até logo, chefe! Vou ficar de prontidão; é só chamar quando precisar.",
        "Pronto, chefe. Página virada, começamos do zero.",
        "Não ouvi nada, chefe. Pode repetir?",
        "Não entendi, chefe. Pode repetir?",
        "Pois não, chefe?",
        "Aqui está, chefe.",
        "Desculpe, chefe, não consegui concluir isso agora.",
        "Não consegui fazer isso agora, chefe. Pode pedir de outro jeito?",
        "Isso envolve programar ou mexer no sistema, chefe. Confirma?",
        "Modo gamer ativado, chefe! Liberando a placa de vídeo. Quando quiser voltar, abra o start_jarvis.bat.",
        GAME_ANNOUNCE_TEXT,
    ]
    import soundfile as sf
    import numpy as np
    for ph in phrases:
        clean = sanitize_for_speech(ph)
        if not clean:
            continue
        try:
            vtag = "|".join(str(CFG.get(k)) for k in ("xtts_temperature", "xtts_top_p", "xtts_top_k",
                                                       "xtts_repetition_penalty", "xtts_length_penalty"))
            key = hashlib.sha1(("xtts3_periodfix|%s|%s|%s|%s" % (clean, os.path.basename(xref), xspeed, vtag)).encode("utf-8")).hexdigest()
            cached = _cache_path(key, ".wav")
            if cached and os.path.exists(cached) and os.path.getsize(cached) > 500 and _tts_cache_is_ok(cached):
                continue
            # mesmas regras da fala ao vivo: frases separadas, ponto final fora do texto do XTTS
            parts = _xtts_split_chunks(clean, for_synthesis=True)
            if not parts:
                continue
            if len(parts) > 1:
                chunks = []
                sr_last = 24000
                for part in parts:
                    _s, sr_last = _xtts_synth(part, xspeed, xref)
                    chunks.append(_s)
                from numpy import concatenate as _cat
                gap = np.zeros(int(0.08 * sr_last), dtype=np.float32)
                joined = []
                for j, s in enumerate(chunks):
                    if j:
                        joined.append(gap)
                    joined.append(s)
                samples, sr = _cat(joined), sr_last
            else:
                samples, sr = _xtts_synth(parts[0], xspeed, xref)
            if samples is not None and len(samples) > 0 and cached:
                tmp = os.path.join(TMP, "prewarm_%d.wav" % os.getpid())
                sf.write(tmp, samples, sr)
                shutil.copyfile(tmp, cached)
                _tts_cache_mark_ok(cached)
                os.remove(tmp)
                debug("TTS preaquecido: %s" % clean)
        except Exception as e:
            debug("prewarm falhou (%s): %s" % (ph, e))
            break


def _xtts_preload():
    if _get_xtts():
        try:
            prewarm_tts()
        except Exception as e:
            debug("prewarm erro: %s" % e)


PREWARM_PHRASES = [
    "Feito, chefe.",
    "Pronto, chefe.",
    "Pronto, chefe!",
    "Já estou abrindo, chefe.",
    "Cancelado, chefe.",
    "Tarefas canceladas, chefe.",
    "Tarefa cancelada, chefe.",
    "Modo gamer ativado, chefe!",
]


def prewarm_edge():
    """Gera em cache as frases curtas do Edge TTS para responder sem esperar a rede."""
    voice = CFG.get("voice", "pt-BR-AntonioNeural")
    rate = CFG.get("tts_rate", "+0%")
    pitch = CFG.get("tts_pitch", "+0Hz")
    try:
        _get_kokoro()
    except Exception as e:
        debug("kokoro preload falhou: %s" % e)
    for ph in PREWARM_PHRASES:
        clean = sanitize_for_speech(ph)
        if not clean:
            continue
        try:
            key = hashlib.sha1(("edge|%s|%s|%s|%s" % (clean, voice, rate, pitch)).encode("utf-8")).hexdigest()
            cached = _cache_path(key, ".mp3")
            if not cached or (os.path.exists(cached) and os.path.getsize(cached) > 500):
                continue
            tmp = os.path.join(TMP, "edge_prewarm_%d.mp3" % os.getpid())
            if _edge_gen(clean, voice, rate, pitch, tmp):
                shutil.copyfile(tmp, cached)
                debug("TTS Edge preaquecido: %s" % clean)
            try:
                os.remove(tmp)
            except Exception:
                pass
        except Exception as e:
            debug("prewarm edge falhou (%s): %s" % (ph, e))


LOCAL_LLM_URL = "http://127.0.0.1:11434/api/chat"
LOCAL_LLM_SYSTEM = ("Você é o Jarvis, assistente pessoal do usuário. Chame o usuário de chefe com moderação: "
                    "no máximo uma vez por resposta e nunca repetindo 'chefe' na mesma resposta. "
                    "Responda em português do Brasil, em até 3 frases curtas, sem markdown, sem listas, "
                    "sem emojis e sem símbolos. Use o histórico recente da conversa: respostas curtas como "
                    "'sim', 'não', 'pode', 'esse' são respostas à sua última fala ou pergunta — continue de onde estavam.")
PC_ACTION_RE = re.compile(r"\b(navegador|aba|pagina|video|videos|volume|player|janela|tela cheia|"
                          r"abr\w*|fech\w*|cri\w*|edit\w*|instal\w*|rod\w*|execut\w*|apag\w*|mov\w*|"
                          r"copi\w*|salv\w*|grav\w*|reinici\w*|deslig\w*|liga\w*|mud\w*|troc\w*|escrev\w*|"
                          r"program\w*|codigo|arquivo\w*|pasta\w*|config\w*|instal\w*)\b")
CHAT_START_RE = re.compile(r"^(o que|qual|quais|quem|quando|onde|por que|porque|como|quanto|quantos|"
                           r"voce|você|me explica|explica|conta|me conta|por que)\b")


def is_chat_question(command):
    """Pergunta de conversa (nao mexe no PC): pode ser respondida pelo modelo local, sem OpenCode."""
    n = normalize(command)
    if not n or PC_ACTION_RE.search(n):
        return False
    return bool(CHAT_START_RE.match(n)) or n.endswith("?")


DEIXIS_RE = re.compile(r"\b(esse|essa|esses|essas|aquele|aquela|este|esta|isso|ai|ali|aí|"
                       r"primeir[oa]|segund[oa]|terceir[oa]|quart[oa]|quint[oa]|ultim[oa]|"
                       r"na tela|da tela|desse|dessa|daquele|daquela)\b", re.I)
ORDINAL_RE = re.compile(r"\b(primeir[oa]|segund[oa]|terceir[oa]|quart[oa]|quint[oa]|ultim[oa])\b", re.I)


def video_fullscreen(max_volume=False):
    """Coloca o video do player em tela cheia pelas teclas do proprio player (YouTube e similares)."""
    try:
        import pc_control as pc
        if max_volume:
            pc.press_key("up", 20)
        pc.press_key("f")
        return "Feito, chefe. Coloquei o vídeo em tela cheia%s." % (", com o volume no máximo" if max_volume else "")
    except Exception as e:
        debug("video tela cheia falhou: %s" % e)
        return "Não consegui colocar o vídeo em tela cheia, chefe."


def screen_open(text):
    """Abre/clica algo que esta na tela (pelo nome, via acessibilidade do Windows), sem pesquisar."""
    if ORDINAL_RE.search(text):
        return "Ainda não consigo pegar pela posição, chefe. Me fala o título ou o nome do que você quer abrir."
    query = DEIXIS_RE.sub(" ", text)
    query = re.sub(r"\b(o|a|os|as|um|uma|pra mim|para mim)\b", " ", query, flags=re.I)
    query = re.sub(r"\s+", " ", query).strip(" .!?,")
    if not query:
        return "Qual deles você quer, chefe? Me fala o nome."
    try:
        import pc_control
        if pc_control.click_element(query):
            return "Pronto, chefe. Abri %s." % query[:40]
    except Exception as e:
        debug("abrir na tela falhou: %s" % e)
    return "Não encontrei %s na tela, chefe. Me fala o nome exato." % query[:40]


ROUTER_SYSTEM = (
    "Você é o controlador do assistente Jarvis no PC do usuário. Converta o pedido em UMA ação JSON, "
    "usando somente estas ações:\n"
    '{"acao":"tocar","musica":"..."} tocar uma musica no Spotify; em musica coloque o nome da musica e tambem o artista se o usuario disser (ex: "Creepy Tyler"), sem a palavra musica; se nao disser nome, deixe musica vazia\n'
    '{"acao":"clicar_tela","alvo":"..."} olhar a tela agora e clicar em um texto visivel (ex: nome de uma musica, botao, item da lista)\n'
    '{"acao":"sequencia","acoes":[...]} quando o pedido tiver mais de uma acao em ordem (ex: abrir o Spotify e dar play), lista com as acoes acima, na ordem\n'
    '{"acao":"pausar"} pausar a musica\n'
    '{"acao":"proxima"} ir para a proxima musica\n'
    '{"acao":"anterior"} voltar para a musica anterior\n'
    '{"acao":"abrir_app","nome":"..."} abrir um programa ou site\n'
    '{"acao":"fechar_app","nome":"..."} fechar um programa\n'
    '{"acao":"pesquisar","termo":"..."} pesquisar algo na web (so se pedirem para pesquisar na internet)\n'
    '{"acao":"spotify","alvo":"curtidas"|"busca","termo":"..."} abrir no app Spotify: as musicas curtidas, ou buscar uma playlist/musica/artista pelo nome. Use sempre que mencionarem Spotify, playlist, musicas ou curtidas\n'
    '{"acao":"tela_cheia_video","volume_max":true|false} colocar o video do navegador em tela cheia\n'
    '{"acao":"mover_monitor","nome":"...","monitor":"principal"|"segundo"|"terceiro"|"proximo"|"anterior"} mover a janela do aplicativo (nome do app; use "" para a janela ativa) para outro monitor; use quando pedirem "coloca o Spotify no segundo monitor", "deixe o Opera GX no meu monitor principal", "manda essa janela pro outro monitor"\n'
    '{"acao":"navegador","tarefa":"assistir|tela_cheia|pausar|proxima","termo":"...","tela_cheia":true} colocar video ou anime para assistir, dar play ou colocar em tela cheia no navegador\n'
    '{"acao":"mensagem","app":"whatsapp|telegram|discord","destino":"...","texto":"..."} enviar mensagem no WhatsApp Web, Telegram Web ou Discord Web\n'
    '{"acao":"volume","direcao":"cima"|"baixo"|"mudo"|"nivel","nivel":0..100} ajustar o volume geral do Windows; para valor exato use direcao "nivel" e nivel (ex.: "coloca o volume em 40%"); NUNCA use quando o pedido citar Spotify/um app especifico (use volume_app)\n'
    '{"acao":"volume_app","app":"spotify|discord|whatsapp|navegador","level":0..100|"delta":-100..100|"mute":true|false|"toggle_mute":true} ajustar o volume SO de um aplicativo (ex.: "abaixa o volume do Spotify", "aumenta o Spotify", "deixa o Spotify em 30%", "muta o Spotify"); NUNCA use "volume" do sistema quando o pedido citar um app\n'
    '{"acao":"ver_tela","pergunta":"..."} olhar a tela e responder\n'
    '{"acao":"ferramenta","nome":"set_timer|add_reminder|take_note|search_notes|get_weather|system_status","args":{...}} uma ferramenta do PC: timer (args seconds), lembrete (args text e when), anotar (take_note args text), buscar anotacao (search_notes args query), clima (get_weather args city opcional), status do PC (system_status args what: cpu, ram, gpu, disk ou battery)\n'
    '{"acao":"responder","texto":"..."} conversa ou pergunta geral, resposta curta em portugues do Brasil, chamando de chefe\n'
    '{"acao":"perguntar","texto":"..."} quando o pedido estiver ambiguo ou faltar informacao, faca UMA pergunta curta para confirmar\n'
    "Pense no que o usuario quis dizer, nao apenas nas palavras: corrija erros de fala e use o contexto recente.\n"
    "Regras: abrir_app serve so para abrir programa instalado. Pedidos de pesquisa, episodio, video ou aba com um assunto usam pesquisar com o termo. "
    "Perguntas de conhecimento (o que e, quem foi, como funciona, quanto e) usam responder com a resposta. "
    "Abrir algo e dar play junto vira sequencia. "
    "Volume vale SO para o pedido atual: nunca repita volume/volume_app por causa do contexto de um pedido anterior; "
    "se o pedido atual nao falar de volume, nao mexa no volume. Se pedir dois volumes (ex.: Windows em 20% e Spotify em 100%), ajuste os dois com os valores ditos agora. "
    "Se a mensagem atual for apenas uma resposta curta ou continuacao de conversa (ex.: 'sim', 'nao', 'pode', 'esse', 'o primeiro') sem pedido claro de acao, "
    "responda {\"acao\":\"responder\",\"texto\":\"...\"} e NUNCA repita a acao anterior.\n"
    "Exemplos:\n"
    'Usuario: pesquisa Dragon Ball Super episodio novo -> {"acao":"pesquisar","termo":"Dragon Ball Super episodio novo"}\n'
    'Usuario: abre o navegador e pesquisa gatos -> {"acao":"sequencia","acoes":[{"acao":"abrir_app","nome":"navegador"},{"acao":"pesquisar","termo":"gatos"}]}\n'
    'Usuario: toca Creepy Tyler no meu Spotify -> {"acao":"tocar","musica":"Creepy Tyler"}\n'
    'Usuario: quem foi Santos Dumont? -> {"acao":"responder","texto":"Santos Dumont foi um inventor brasileiro, pioneiro da aviação, chefe."}\n'
    'Usuario: coloca em tela cheia com volume no maximo -> {"acao":"tela_cheia_video","volume_max":true}\n'
    'Usuario: coloca o episodio 12 de Solo Leveling em tela cheia -> {"acao":"navegador","tarefa":"assistir","termo":"Solo Leveling episodio 12","tela_cheia":true}\n'
    'Usuario: manda uma mensagem no whatsapp para Joao dizendo cheguei -> {"acao":"mensagem","app":"whatsapp","destino":"Joao","texto":"cheguei"}\n'
    'Usuario: vai fazer frio hoje na cidade -> {"acao":"ferramenta","nome":"get_weather","args":{}}\n'
    'Usuario: qual a previsao em Recife -> {"acao":"ferramenta","nome":"get_weather","args":{"city":"Recife"}}\n'
    'Usuario: meu pc ta lento, quanta ram sobrando -> {"acao":"ferramenta","nome":"system_status","args":{"what":"ram"}}\n'
    'Usuario: qual a temperatura da placa de video -> {"acao":"ferramenta","nome":"system_status","args":{"what":"gpu"}}\n'
    'Usuario: marca um timer de 90 segundos -> {"acao":"ferramenta","nome":"set_timer","args":{"seconds":90}}\n'
    'Usuario: me lembra amanha cedo de pagar a conta -> {"acao":"ferramenta","nome":"add_reminder","args":{"text":"pagar a conta","when":"amanha 09:00"}}\n'
    'Usuario: guarda aqui que a senha do wifi mudou -> {"acao":"ferramenta","nome":"take_note","args":{"text":"a senha do wifi mudou"}}\n'
    'Usuario: procura nas minhas notas sobre reuniao -> {"acao":"ferramenta","nome":"search_notes","args":{"query":"reuniao"}}\n'
    'Usuario: coloca alguma coisa pra tocar -> {"acao":"perguntar","texto":"Qual música você quer, chefe?"}\n'
    "Responda somente o JSON, sem texto extra."
)


_CONTEXT_FILE = os.path.join(BASE, "contexto_recente.json")
_CONTEXT_LOCK = threading.Lock()
_CONTEXT_MAX_TURNS = 12
_CONTEXT_TEXT_LIMIT = 800
# respostas que sao so falha/cancelamento nao entram no contexto (evita poluir a conversa)
_TURN_SKIP_PREFIXES = ("Tarefa cancelada", "Desculpe, chefe, tive um erro",
                       "Desculpe, chefe, não consegui processar", "Desculpe, chefe, não consegui concluir",
                       "Desculpe, chefe, isso demorou demais", "Desculpe, chefe, tive um problema ao rodar",
                       "Estou sem crédito nos modelos")


def _clip_turn_text(text, limit=None):
    """Limita o tamanho de um turno guardado, preservando o INICIO e o FIM (onde costuma vir a pergunta)."""
    limit = int(limit or _CONTEXT_TEXT_LIMIT)
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(t) <= limit:
        return t
    head = max(0, limit - 5) // 2
    tail = limit - head - 5
    return t[:head].rstrip() + " ... " + t[-tail:].lstrip()


def _load_context():
    """Le contexto_recente.json no formato [[usuario, assistente], ...] (tolera dict/legado)."""
    out = []
    try:
        with open(_CONTEXT_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, list):
            return []
        for item in raw:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                out.append((_clip_turn_text(item[0]), _clip_turn_text(item[1])))
            elif isinstance(item, dict):
                out.append((_clip_turn_text(item.get("user") or item.get("u") or ""),
                            _clip_turn_text(item.get("assistant") or item.get("a") or "")))
    except Exception:
        return []
    return [x for x in out if x[0] or x[1]][-_CONTEXT_MAX_TURNS:]


_CONTEXT = _load_context()


def _save_context():
    try:
        tmp = _CONTEXT_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump([[_clip_turn_text(u), _clip_turn_text(a)] for u, a in _CONTEXT], f, ensure_ascii=False)
        os.replace(tmp, _CONTEXT_FILE)
    except Exception:
        pass


def clear_context():
    """Zera o contexto recente da conversa (usado por 'esquece a conversa' / nova conversa)."""
    with _CONTEXT_LOCK:
        _CONTEXT.clear()
        _save_context()


def remember_turn(user_text, assistant_text=""):
    """Guarda um turno (usuario + resposta final do Jarvis) para TODOS os caminhos de resposta."""
    u = _clip_turn_text(user_text)
    a = _clip_turn_text(assistant_text)
    if not u and not a:
        return
    with _CONTEXT_LOCK:
        _CONTEXT.append((u, a))
        del _CONTEXT[:-_CONTEXT_MAX_TURNS]
        _save_context()


def _context_lines(max_turns=8, max_chars=600):
    """Linhas 'Usuário: ...' / 'Jarvis: ...' dos ultimos turnos (mais antigo -> mais recente)."""
    with _CONTEXT_LOCK:
        turns = list(_CONTEXT[-int(max_turns):])
    lines = []
    for u, a in turns:
        if u:
            lines.append("Usuário: %s" % _clip_turn_text(u, max_chars))
        if a:
            lines.append("Jarvis: %s" % _clip_turn_text(a, max_chars))
    return lines


def _context_messages(max_turns=6, max_chars=520):
    """Historico no formato messages (user/assistant) para o Ollama local."""
    with _CONTEXT_LOCK:
        turns = list(_CONTEXT[-int(max_turns):])
    msgs = []
    for u, a in turns:
        if u:
            msgs.append({"role": "user", "content": _clip_turn_text(u, 300)})
        if a:
            msgs.append({"role": "assistant", "content": _clip_turn_text(a, max_chars)})
    return msgs


def _context_block_for_opencode(max_turns=8, max_chars=600):
    """Bloco de contexto para injetar na mensagem do OpenCode (funciona mesmo em sessao nova/trocada)."""
    lines = _context_lines(max_turns, max_chars)
    if not lines:
        return ""
    return ("[Contexto recente da conversa (mais antigo -> mais recente). Continue de onde estavam: "
            "se a mensagem atual for curta ou uma resposta direta (ex.: 'sim', 'não', 'pode', 'esse', "
            "'o primeiro', 'é o jogo X que a gente tá fazendo'), ela responde à sua última fala ou pergunta acima; "
            "não peça para repetir algo que já está aqui.]\n"
            + "\n".join(lines) + "\n[Fim do contexto]")


def _safe_context_messages(max_turns=6, max_chars=520):
    try:
        return _context_messages(max_turns, max_chars)
    except Exception as e:
        debug("contexto recente invalido (Ollama): %s" % e)
        return []


def _route_context():
    try:
        lines = _context_lines(8, 600)
    except Exception as e:
        debug("contexto recente invalido (roteador): %s" % e)
        lines = []
    try:
        w = (pc_control_active() or {}).get("title") or ""
    except Exception:
        w = ""
    if w:
        lines.append("Janela em foco agora: %s" % w[:120])
    if CFG.get("screen_context", True):
        try:
            import pc_control as pc
            from screen_ocr import ocr_lines
            shot = os.path.join(TMP, "ctx_%d.png" % int(time.time() * 1000))
            try:
                pc.take_screenshot(shot)
                visible = [ln for ln in ocr_lines(shot, max_lines=20) if len(ln.strip()) >= 3]
            finally:
                try:
                    os.remove(shot)
                except Exception:
                    pass
            if visible:
                lines.append("Textos visiveis na tela: " + " | ".join(visible)[:600])
        except Exception as e:
            debug("contexto de tela falhou: %s" % e)
    return "\n".join(lines)


def pc_control_active():
    import pc_control
    return pc_control.active_window()


def llm_route(command):
    """Entende o pedido com o modelo local (com contexto da conversa e da tela) e devolve a acao."""
    ctx = _route_context()
    system = ROUTER_SYSTEM
    if ctx:
        system += "\nContexto recente:\n" + ctx
    payload = {
        "model": CFG.get("local_llm_model", "qwen2.5:3b"),
        "stream": False,
        "format": "json",
        "keep_alive": str(CFG.get("local_llm_keep_alive", "15s")),
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": command}],
        "options": {"num_predict": 140, "temperature": 0.0},
    }
    req = urllib.request.Request(LOCAL_LLM_URL, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    _route_t0 = time.time()
    with urllib.request.urlopen(req, timeout=float(CFG.get("local_llm_timeout", 12))) as r:
        data = json.loads(r.read().decode("utf-8"))
    log("Ollama roteador respondeu em %.2fs" % (time.time() - _route_t0))
    raw = ((data.get("message") or {}).get("content") or "").strip()
    try:
        act = json.loads(raw)
    except Exception:
        m = re.search(r"\{.*\}", raw, re.S)
        act = json.loads(m.group(0)) if m else None
    return act if isinstance(act, dict) and act.get("acao") else None


def click_on_screen(alvo):
    """Olha a tela agora (captura + OCR), acha o texto e clica nele."""
    if not alvo:
        return "Em que você quer que eu clique, chefe?"
    import pc_control as pc
    from screen_ocr import ocr_find
    shot = os.path.join(TMP, "click_%d.png" % int(time.time() * 1000))
    try:
        pc.take_screenshot(shot)
        from PIL import Image
        sw, sh = pc.screen_size()
        with Image.open(shot) as im:
            iw, ih = im.size
        hit = ocr_find(shot, alvo, min_y=int(ih * 0.2))
        if not hit:
            return "Não encontrei %s na tela, chefe." % alvo[:40]
        x, y, _ = hit
        x = int(x * sw / float(iw))
        y = int(y * sh / float(ih))
        pc.mouse_click(x, y)
        return "Cliquei em %s, chefe." % alvo[:40]
    except Exception as e:
        debug("clicar na tela falhou: %s" % e)
        return "Não consegui clicar agora, chefe."
    finally:
        try:
            os.remove(shot)
        except Exception:
            pass


_FAST_LOCAL_VERBS_RE = re.compile(
    r"\b(toca|tocar|coloca|colocar|poe|bota|botar|play|pausa|pausar|continua|continuar|retoma|retomar|"
    r"proxima|proximo|anterior|volta|voltar|abre|abra|abrir|fecha|feche|fechar|inicia|inicie|iniciar|entra|entrar|"
    r"liga|ligue|ligar|desliga|desligue|desligar|roda|rode|rodar|executa|execute|executar|"
    r"assiste|assistir|aumenta|aumentar|sobe|subir|abaixa|abaixar|diminui|diminuir|baixa|baixar|"
    r"silencia|silenciar|mudo|muta|mutar|maximiza|maximizar|minimiza|minimizar|"
    r"deixa|deixe|deixar|move|mover|passa|passar|leva|levar|joga|jogar|manda|mandar|"
    r"pesquisa|pesquisar|procura|procurar|busca|buscar|aperta|apertar|pressiona|pressionar|pressione|tecla|digita)\b")
_FAST_LOCAL_BLOCK_RE = re.compile(
    r"\b(arquivos?|pastas?|codigos?|programa|programar|scripts?|python|terminal|prompt|projetos?|"
    r"repositorios?|edita|editar|escreve|escrever|cria|criar|apaga|apagar|deleta|deletar|instala|instalar|"
    r"desinstala|desinstalar|configura|configurar|mexe|mexer|modifica|modificar|compila|compilar|"
    r"git|html|css|javascript|node|banco de dados|planilha|documento|pdf|jogos?|melhora|melhorar|"
    r"moderna|moderno|corrige|corrigir|conserta|consertar|arruma|arrumar|muda|mudar|altera|alterar|"
    r"implementa|implementar|desenvolve|desenvolver|adiciona|adicionar|remove|remover|refaz|refazer|"
    r"funciona|funcionar|explica|explicar|lembra|lembrar|entende|entender|pergunta|perguntei|"
    r"responde|responder|significa|porque|por que|como|quando|qual|quais|quem|onde|quanto)\b")
_FAST_LOCAL_ACTIONS = {"tocar", "spotify", "pausar", "proxima", "anterior", "abrir_app", "fechar_app",
                       "pesquisar", "crunchyroll", "tela_cheia_video", "navegador", "volume", "volume_app",
                       "sequencia", "mensagem", "mover_monitor", "tecla", "desligar_pc", "reiniciar_pc",
                       "cancelar_desligamento", "janela", "steam_instalar", "steam_cancelar_download"}


_FAST_OPEN_RE = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|gostaria|preciso|pode)(?:\s+que\s+(?:voce|vc))?\s+)?"
    r"(abra|abre|abrir|inicia|inicie|iniciar|liga|ligue|ligar|roda|rode|rodar|executa|execute|executar)"
    r"\s+(?:(?:pra|para)\s+mim\s+|ja\s+)?(?:(?:o\s+aplicativo|o\s+app|o\s+programa|o|a|os|as|um|uma)\s+)?(.+)$")
_FAST_CLOSE_RE = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|gostaria|preciso|pode)(?:\s+que\s+(?:voce|vc))?\s+)?"
    r"(fecha|feche|fechar|encerra|encerre|encerrar|desliga|desligue|desligar|mata|mate|matar)"
    r"\s+(?:(?:pra|para)\s+mim\s+|ja\s+)?(?:(?:o\s+aplicativo|o\s+app|o\s+programa|o|a|os|as|um|uma)\s+)?(.+)$")
_FAST_RULE_BLOCK = re.compile(
    r"\b(pesquis\w*|procur\w*|busc\w*|arquivos?|pastas?|codigos?|programas?|contas?|mensagens?|musicas?|"
    r"playlists?|videos?|filmes?|jogos?|tudo|nada)\b")


_FAST_ACT_VERB_RE = re.compile(
    r"\s+e\s+(?=(?:abra|abre|abrir|inicia|inicie|iniciar|liga|ligue|ligar|roda|rode|rodar|executa|execute|executar|"
    r"fecha|feche|fechar|encerra|encerre|encerrar|desliga|desligue|desligar|mata|mate|matar)\b)")


def _clean_target(raw):
    t = " ".join(str(raw or "").split()).strip()
    t = re.sub(r"[^a-z0-9 ]+$", "", t).strip()
    t = re.sub(r"\b(?:pra|para)\s+mim\b.*$", "", t).strip()
    t = re.sub(r"\b(?:de novo|denovo|agora|ai|ae|entao|por favor|logo|rapidinho|rapido)\b.*$", "", t).strip()
    t = re.sub(r"^(?:(?:o|a|os|as|um|uma|meu|minha|meus|minhas|nosso|nossa|do|da|dos|das)\s+)+", "", t).strip()
    return t


def _parse_rule_part(part):
    p = re.sub(r"[^a-z0-9 ]+$", "", str(part or "")).strip()
    m = _FAST_OPEN_RE.match(p)
    if m:
        return "abrir_app", _clean_target(m.group(2))
    m = _FAST_CLOSE_RE.match(p)
    if m:
        alvo = _clean_target(m.group(2))
        if alvo in ("pc", "computador", "windows", "maquina", "note", "notebook", "tudo", "sistema"):
            return None  # energia: quem cuida e _fast_power_rule
        if re.search(r"\b(som|volume|musica|audio|mudo|wifi|internet|rede|bluetooth|tela|monitor|mic|microfone|fone|alarme|timer)\b", alvo):
            return None  # volume/rede/tela etc: nao e fechar app
        return "fechar_app", alvo
    return None


def _fast_rule_action(n):
    """'abre/abra/fecha <app>' vira acao local na hora, sem esperar o modelo local (evita timeout do Ollama).
    Aceita possessivo ('meu fortnite'), complementos ('e abre de novo entao') e sequencia ('fecha o X e abre o X')."""
    if not n:
        return None
    n = re.sub(r"[^a-z0-9 ]+$", "", str(n)).strip()
    if not n or _FAST_RULE_BLOCK.search(n):
        return None
    chunks = [c for c in _FAST_ACT_VERB_RE.split(n) if c.strip()]
    if len(chunks) <= 1:
        r = _parse_rule_part(n)
        if not r or not (2 <= len(r[1]) <= 40):
            return None
        return {"acao": r[0], "nome": r[1]}
    acts = []
    last_target = ""
    for ch in chunks:
        r = _parse_rule_part(ch)
        if not r:
            return None
        act, alvo = r
        if not alvo and last_target and act == "abrir_app":
            alvo = last_target
        if not (2 <= len(alvo) <= 40):
            return None
        acts.append({"acao": act, "nome": alvo})
        last_target = alvo
    if len(acts) == 1:
        return acts[0]
    return {"acao": "sequencia", "acoes": acts[:4]}


_FAST_PLAY_VERB_RE = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|pode|da pra)\s+)?"
    r"(?:toca|tocar|play|curte|curtir)\s+(.+)$")
_FAST_PUT_MUSIC_RE = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|pode|da pra)\s+)?"
    r"(?:coloca|colocar|poe|por|bota|botar)\s+(?:(?:a|o|uma|um|essa|esse)\s+)?"
    r"(musica|faixa|som|track|hit|playlist|album|artista|banda|rock|funk|pagode|sertanejo|rap|pop|eletronica|mpb|samba|gospel|forro|axe)\b(?:\s+(.+))?$")


def _clean_song_target(raw):
    alvo = str(raw or "")
    alvo = re.sub(r"\b(?:no|na|do|da|pelo|pela)\s+(?:spotify|app|aplicativo|computador|pc)\b", " ", alvo)
    alvo = re.sub(r"\b(?:pra|para)\s+mim\b|\b(?:agora|por favor|ai|ae|entao)\b", " ", alvo)
    alvo = re.sub(r"^(?:(?:a|o|essa|esse|esta|este|uma|um)\s+)?(?:musica|faixa|som|track|hit)(?:\s+|$)", "", alvo.strip())
    return " ".join(alvo.split()).strip()


def _fast_media_rule(n):
    """Comandos de musica viram acao local na hora (sem esperar o Ollama/roteador)."""
    if not n:
        return None
    n = re.sub(r"[^a-z0-9 ]+$", "", str(n)).strip()
    if not n:
        return None
    # tela cheia / monitor / video NAO sao pedido de musica
    if re.search(r"\b(tela cheia|fullscreen|full screen|monitor|monitores)\b", n):
        return None
    if re.search(r"\b(video|videos|filme|filmes|serie|series|episodio|episodios|anime|desenho)\b", n) and \
            not re.search(r"\b(musica|som|spotify|playlist|curtidas|rock|funk|pagode|sertanejo|rap|pop)\b", n):
        return None
    if n in ("pausa", "pausar", "pause", "pausa a musica", "pausa musica", "pausar a musica", "pausar musica",
             "para a musica", "parar a musica", "pausa o som", "pausa o spotify", "pausa isso"):
        return {"acao": "pausar"}
    if n in ("continua", "continuar", "continua a musica", "continua musica", "retoma", "retomar",
             "retoma a musica", "despausa", "despausar", "despausa a musica", "volta a tocar", "volta a musica", "play"):
        return {"acao": "tocar", "musica": ""}
    if re.search(r"\b(proxima|proximo|pula|pular|avanca|avancar)\b", n) and (
            re.search(r"\b(musica|faixa|track|som|spotify|video|playlist)\b", n) or n in ("proxima", "proximo", "pula", "pular")):
        return {"acao": "proxima"}
    if re.search(r"\b(anterior|volta|voltar|retrocede|retroceder)\b", n) and \
            re.search(r"\b(musica|faixa|track|som|spotify|video|playlist)\b", n) and \
            not re.search(r"\b(proxima|proximo|pula|pular)\b", n):
        return {"acao": "anterior"}
    m = _FAST_PLAY_VERB_RE.match(n)
    if m:
        alvo = _clean_song_target(m.group(1))
        if len(alvo) == 1:
            return None
        if alvo in ("spotify", "playlist", "minhas curtidas", "curtidas"):
            return {"acao": "tocar", "musica": ""}
        return {"acao": "tocar", "musica": alvo}
    m = _FAST_PUT_MUSIC_RE.match(n)
    if m:
        noun = m.group(1)
        rest = _clean_song_target(m.group(2) or "")
        if noun in ("rock", "funk", "pagode", "sertanejo", "rap", "pop", "eletronica", "mpb", "samba", "gospel", "forro", "axe"):
            alvo = " ".join((noun + " " + rest).split())
        else:
            alvo = rest
        if alvo in ("spotify", "playlist", "minhas curtidas", "curtidas"):
            return {"acao": "tocar", "musica": ""}
        return {"acao": "tocar", "musica": alvo}
    return None


_FAST_KEY_WORDS = {
    "esc": "esc", "escape": "esc", "escapar": "esc", "eski": "esc", "esqui": "esc", "esq": "esc", "esque": "esc",
    "enter": "enter", "entrar": "enter", "return": "enter",
    "tab": "tab", "espaco": "space", "space": "space", "barra de espaco": "space",
    "backspace": "backspace", "apagar": "backspace", "delete": "delete", "del": "delete",
    "insert": "insert", "inserir": "insert", "home": "home", "end": "end",
    "pageup": "pageup", "pagedown": "pagedown", "pagina para cima": "pageup", "pagina para baixo": "pagedown",
    "cima": "up", "para cima": "up", "seta para cima": "up", "up": "up",
    "baixo": "down", "para baixo": "down", "seta para baixo": "down", "down": "down",
    "esquerda": "left", "para esquerda": "left", "seta para esquerda": "left", "left": "left",
    "direita": "right", "para direita": "right", "seta para direita": "right", "right": "right",
    "printscreen": "printscreen", "print screen": "printscreen", "captura de tela": "printscreen", "screenshot": "printscreen",
    "capslock": "capslock", "windows": "win", "win": "win",
    "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift", "shift esquerdo": "shift",
}
for _i in range(1, 13):
    _FAST_KEY_WORDS["f%d" % _i] = "f%d" % _i
_FAST_KEY_RE = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|pode)\s+)?"
    r"(?:aperta|apertar|apert|pressiona|pressionar|pressione|tecla|digita|aplica|manda)\s+"
    r"(?:(?:a|o|na|no|em)\s+)?(?:tecla\s+)?(.+)$")


def _fast_key_word(tok):
    if not tok:
        return None
    if tok in _FAST_KEY_WORDS:
        return _FAST_KEY_WORDS[tok]
    if len(tok) == 1 and tok.isalnum():
        return tok
    if tok.endswith("s") and tok[:-1] in _FAST_KEY_WORDS:
        return _FAST_KEY_WORDS[tok[:-1]]
    return None


def _fast_key_rule(n):
    """'aperta ESC', 'pressiona enter', 'tecla F11', 'aperta alt f4' -> acao local 'tecla' na hora."""
    if not n:
        return None
    n = re.sub(r"[^a-z0-9 ]+$", "", str(n)).strip()
    if not n:
        return None
    m = _FAST_KEY_RE.match(n)
    if not m:
        return None
    alvo = m.group(1).strip()
    alvo = re.sub(r"\b(?:pra mim|para mim|agora|por favor|ai|ae|entao|rapido|rapidinho)\b", " ", alvo)
    alvo = " ".join(alvo.split()).strip()
    if not alvo:
        return None
    if alvo in _FAST_KEY_WORDS:
        return {"acao": "tecla", "tecla": _FAST_KEY_WORDS[alvo]}
    toks = alvo.split()
    keys = [_fast_key_word(t) for t in toks]
    if all(k is not None for k in keys):
        if len(keys) == 1:
            return {"acao": "tecla", "tecla": keys[0]}
        return {"acao": "tecla", "teclas": keys}
    # tenta so a ultima palavra ("aperta o botao esc")
    last = _fast_key_word(toks[-1])
    if last:
        return {"acao": "tecla", "tecla": last}
    return None


def _fast_screen_rule(n):
    """'coloca o video em tela cheia', 'deixa o video em fullscreen' -> tela_cheia_video."""
    if not n or not re.search(r"\b(tela cheia|fullscreen|full screen)\b", n):
        return None
    if re.search(r"\b(jogo|jogos|game)\b", n) or re.search(r"\b(monitor|monitores)\b", n):
        return None
    if not re.search(r"\b(coloca|colocar|deixa|deixar|deixe|poe|por|bota|botar|maximiza|maximizar|ativa|ativar|"
                      r"liga|ligar|aplica|aplicar|manda|mandar|abre|abrir|entra|entrar|quero|vai|video)\b", n):
        return None
    return {"acao": "tela_cheia_video"}


_FAST_MOVE_MON_RE = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|preciso|pode)\s+)?"
    r"(?:coloca|colocar|poe|por|bota|botar|manda|mandar|passa|passar|leva|levar|joga|jogar|move|mover|deixa|deixar|traz|trazer)\s+"
    r"(.+?)\s+(?:no|na|para o|para a|para|pro|pra|ao|em)\s+(.+)$")
_FAST_PLAY_MON_RE = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|pode)\s+)?"
    r"(?:toca|tocar|play|curte|curtir)\s+(.+?)\s+(?:no|na|para o|para a|para|pro|pra|ao|em)\s+(.+)$")


def _split_monitor(raw):
    mon = str(raw or "").strip()
    full = False
    if re.search(r"\b(?:em\s+)?tela cheia\b|\bfullscreen\b", mon):
        full = True
        mon = re.sub(r"\b(?:em\s+)?tela cheia\b|\bfullscreen\b", " ", mon).strip()
    mon = re.sub(r"^(?:(?:o|a|no|na|meu|minha)\s+)+", "", mon).strip()
    mon = re.sub(r"\s+(?:do|da)\s+.*$", "", mon).strip()
    mon = " ".join(mon.split())
    if mon in ("2", "monitor 2", "tela 2"):
        mon = "segundo monitor"
    elif mon in ("1", "monitor 1", "tela 1"):
        mon = "monitor principal"
    return mon, full


def _fast_monitor_rule(n):
    """Move janela para outro monitor: 'coloca o Spotify no segundo monitor', 'toca Black to Black no segundo monitor'..."""
    if not n or not re.search(r"\b(monitor|monitores)\b", n):
        return None
    n = re.sub(r"[^a-z0-9 ]+$", "", str(n)).strip()
    m = _FAST_MOVE_MON_RE.match(n)
    if m:
        app = _clean_target(m.group(1))
        mon, full = _split_monitor(m.group(2))
        if not app or app in ("video", "videos", "isso", "ele", "tela", "musica", "som") or not mon:
            return None
        acts = [{"acao": "mover_monitor", "nome": app, "monitor": mon}]
        if full:
            acts.append({"acao": "tela_cheia_video"})
        return acts[0] if len(acts) == 1 else {"acao": "sequencia", "acoes": acts}
    m2 = _FAST_PLAY_MON_RE.match(n)
    if m2:
        q = _clean_target(m2.group(1))
        mon, full = _split_monitor(m2.group(2))
        if not q or not mon:
            return None
        if q in ("spotify", "musica", "som"):
            acts = [{"acao": "mover_monitor", "nome": "spotify", "monitor": mon}]
        else:
            acts = [{"acao": "tocar", "musica": q}, {"acao": "mover_monitor", "nome": "spotify", "monitor": mon}]
        if full:
            acts.append({"acao": "tela_cheia_video"})
        return {"acao": "sequencia", "acoes": acts}
    return None


_POWER_WORDS = r"(?:pc|computador|windows|maquina|note|notebook)"
_FAST_POWER_OFF_RE = re.compile(
    r"(?:\b(?:desliga|desligar|desligue|desligando|shutdown|encerra|encerrar|encerre|deliga)\b.*\b" + _POWER_WORDS + r"\b)"
    r"|(?:\b" + _POWER_WORDS + r"\b.*\b(?:desliga|desligar|desligue|shutdown)\b)")
_FAST_POWER_RESTART_RE = re.compile(
    r"(?:\b(?:reinicia|reiniciar|reinicie|restart|reboot)\b.*\b" + _POWER_WORDS + r"\b)"
    r"|(?:\b" + _POWER_WORDS + r"\b.*\b(?:reinicia|reiniciar|reinicie|restart|reboot)\b)")
_FAST_POWER_CANCEL_RE = re.compile(
    r"(?:\b(?:cancela|cancelar|cancele|aborta|abortar|aborte)\b.*\b(?:desligamento|shutdown)\b)"
    r"|(?:\b(?:desligamento|shutdown)\b.*\b(?:cancela|cancelar|cancele|aborta|abortar|aborte)\b)")


def _fast_power_rule(n):
    """'desliga o PC', 'reinicia o computador', 'cancela o desligamento' -> acoes locais de energia."""
    if not n:
        return None
    # "desliga o som do pc", "desliga a tela/monitor", "desliga o wifi"... NAO sao desligar o PC
    if re.search(r"\b(som|volume|musica|audio|mudo|monitor|tela|wifi|internet|rede|bluetooth|fone|microfone|mic|alarme|timer)\b", n):
        return None
    if _FAST_POWER_CANCEL_RE.search(n):
        return {"acao": "cancelar_desligamento"}
    if _FAST_POWER_RESTART_RE.search(n):
        return {"acao": "reiniciar_pc"}
    if _FAST_POWER_OFF_RE.search(n):
        return {"acao": "desligar_pc"}
    return None


_FAST_WINDOW_RE = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|pode)\s+)?"
    r"(minimiza|minimize|minimizar|maximiza|maximize|maximizar)\s+(.+)$")


def _fast_window_rule(n):
    """'minimiza o Spotify', 'maximiza o Opera' -> acao local 'janela' na hora."""
    if not n:
        return None
    n = re.sub(r"[^a-z0-9 ]+$", "", str(n)).strip()
    m = _FAST_WINDOW_RE.match(n)
    if not m:
        return None
    modo = "minimizar" if m.group(1).startswith("minim") else "maximizar"
    alvo = m.group(2).strip()
    alvo = re.sub(r"^(?:(?:a|o|minha|meu)\s+)?(?:(?:janela|tela)(?:\s+(?:do|da|de))?\s+)?", "", alvo).strip()
    alvo = re.sub(r"\b(?:pra mim|para mim|agora|por favor|ai|ae|entao)\b", " ", alvo)
    alvo = " ".join(alvo.split()).strip()
    if not alvo or len(alvo) > 40:
        return None
    return {"acao": "janela", "modo": modo, "nome": alvo}


_FAST_STEAM_RE1 = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|pode|preciso)\s+)?"
    r"(?:baixa|baixar|instala|instalar|coloca|colocar|poe|por|bota|botar|manda|mandar|deixa|deixar)\s+"
    r"(?:(?:pra|para)\s+mim\s+)?(?:(?:o|a|um|uma|esse|essa)\s+)?(?:jogo\s+)?(.+?)\s+"
    r"(?:pra|para)\s+(?:baixar|instalar|download)\s+(?:na|no|pela)\s+steam\s*$")
_FAST_STEAM_RE2 = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|pode|preciso)\s+)?"
    r"(?:baixa|baixar|instala|instalar|coloca|colocar|poe|por|bota|botar|manda|mandar|deixa|deixar)\s+"
    r"(?:(?:pra|para)\s+mim\s+)?(?:(?:o|a|um|uma|esse|essa)\s+)?(?:jogo\s+)?(.+?)\s+"
    r"(?:na|no|pela|da)\s+steam\s*$")
_FAST_STEAM_RE3 = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|pode|preciso)\s+)?"
    r"(?:baixa|baixar|instala|instalar|coloca|colocar|poe|por|bota|botar|manda|mandar|deixa|deixar)\s+"
    r"(?:(?:pra|para)\s+mim\s+)?(?:(?:o|a|um|uma|esse|essa)\s+)?(?:jogo\s+)?(.+?)\s+"
    r"(?:pra|para)\s+(?:baixar|instalar|download)\b.*$")
_FAST_STEAM_RE4 = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:(?:eu\s+)?(?:quero|queria|pode|preciso)\s+)?"
    r"(?:baixa|baixar|instala|instalar)\s+"
    r"(?:(?:pra|para)\s+mim\s+)?(?:(?:o|a|um|uma|esse|essa)\s+)?(?:jogo\s+)?(.+?)"
    r"(?:\s+(?:pra mim|para mim|no pc|na steam|no computador|aqui|agora|por favor))?\s*$")
_FAST_CRUNCHY_TERMS = [
    (r"\b(?:dragon\s*ball\s+super|dragonball\s+super|db\s+super)\b", "Dragon Ball Super"),
    (r"\b(?:dragon\s*ball\s+daima|dragonball\s+daima)\b", "Dragon Ball Daima"),
    (r"\b(?:dragon\s*ball\s+gt|dragonball\s+gt)\b", "Dragon Ball GT"),
    (r"\b(?:dragon\s*ball\s+z|dragonball\s+z)\b", "Dragon Ball Z"),
    (r"\b(?:dragon\s*ball|dragonball)\b", "Dragon Ball"),
]


def _fast_crunchyroll_rule(n):
    """Dragon Ball/Crunchyroll: abre direto a busca da Crunchyroll no navegador (sem OpenCode/automacao)."""
    if not n:
        return None
    n = re.sub(r"[^a-z0-9 ]+$", "", str(n)).strip()
    if not n or re.match(r"^(nao|nem)\b", n):
        return None
    termo = None
    for pat, label in _FAST_CRUNCHY_TERMS:
        if re.search(pat, n):
            termo = label
            break
    if not termo:
        return None
    crunchy = bool(re.search(r"\bcrunchy\s*roll\b", n))
    ep = bool(re.search(r"\b(episodio|episodios|anime|animes|serie|series|temporada|temporadas|assistir|assiste|"
                        r"desenho|capitulo|capitulos)\b", n))
    if not crunchy and not ep:
        return None
    return {"acao": "crunchyroll", "termo": termo}


_FAST_STEAM_CANCEL_RE = re.compile(
    r"^(?:(?:jarvis|ei|oi|por favor|pode|da pra)[, ]+)*"
    r"(?:cancela|cancelar|cancele|para|parar|pare|aborta|abortar|aborte|interrompe|interromper|suspende|suspender)\s+"
    r"(?:(?:o|a|esse|este|isso|meu|minha)\s+)?(?:download|downloads|baixamento|instalacao|instalar|(?:de\s+)?baixar)\b.*$")
_FAST_STEAM_JUNK = re.compile(
    r"\b(volume|som|musica|tela|brilho|monitor|arquivo|foto|video|pdf|imagem|pagina|app|aplicativo|programa|jogo\s+da\s+vida)\b")


def _fast_steam_cancel_rule(n):
    if not n:
        return None
    n = re.sub(r"[^a-z0-9 ]+$", "", str(n)).strip()
    if not n:
        return None
    if _FAST_STEAM_CANCEL_RE.match(n):
        return {"acao": "steam_cancelar_download"}
    return None


def _fast_steam_rule(n):
    """'baixa o jogo X na steam', 'coloca X pra baixar na steam', 'instala X na steam' -> acao local steam_instalar."""
    if not n:
        return None
    n = re.sub(r"[^a-z0-9 ]+$", "", str(n)).strip()
    if not n:
        return None
    m = _FAST_STEAM_RE1.match(n) or _FAST_STEAM_RE2.match(n)
    if m is None:
        if re.search(r"\b(?:pra|para)\s+(?:baixar|instalar|download)\b", n):
            m = _FAST_STEAM_RE3.match(n)
        elif "steam" not in n:
            m = _FAST_STEAM_RE4.match(n)
    if not m:
        return None
    jogo = m.group(1).strip()
    jogo = re.sub(r"^(?:o|a|um|uma)\s+", "", jogo).strip()
    jogo = re.sub(r"\b(?:pra mim|para mim|agora|por favor|ai|ae|entao|rapidinho|rapido|logo|jogo)\b", " ", jogo)
    jogo = " ".join(jogo.split()).strip()
    if not jogo or len(jogo) < 2 or len(jogo) > 60:
        return None
    if _FAST_STEAM_JUNK.search(jogo):
        return None
    if m is not None and m.re is _FAST_STEAM_RE4 and len(jogo.split()) > 6:
        return None
    return {"acao": "steam_instalar", "jogo": jogo}


def _fast_local_candidate(n):
    """Pedido com cara de acao simples do PC (musica, abrir app/site, volume...) - pode ir pelo roteador local."""
    if not n:
        return False
    if _FAST_LOCAL_BLOCK_RE.search(n):
        return False
    return bool(_FAST_LOCAL_VERBS_RE.search(n))


def _fast_action_ok(a, n):
    """Confere se uma acao local faz sentido para o comando (evita o roteador local 'roubar'
    perguntas/tarefas complexas e responder coisa fora do assunto)."""
    n = n or ""
    if a in ("tocar", "spotify"):
        return bool(re.search(r"\b(toca|tocar|coloca|colocar|poe|bota|play|curte|curtir|spotify|musica|playlist|"
                              r"continua|continuar|retoma|retomar|despausa|despausar)\b", n))
    if a in ("pausar", "proxima", "anterior"):
        return bool(re.search(r"\b(pausa|pausar|para|parar|proxima|proximo|anterior|volta|voltar|pula|pular)\b", n))
    if a in ("abrir_app", "fechar_app"):
        return bool(re.search(r"\b(abre|abra|abrir|fecha|feche|fechar|inicia|inicie|iniciar|entra|entrar|"
                              r"liga|ligue|ligar|desliga|desligue|desligar|roda|rode|rodar|executa|execute|executar)\b", n))
    if a == "navegador":
        return bool(re.search(r"\b(assistir|assiste|video|videos|episodio|anime|filme|serie|youtube|navegador)\b", n))
    if a == "pesquisar":
        return bool(re.search(r"\b(pesquis\w*|procur\w*|busc\w*)\b", n))
    if a == "crunchyroll":
        return bool(re.search(r"\b(crunchy\s*roll|dragon\s*ball|dragonball|db\s+super|episodio|episodios|anime|"
                              r"animes|serie|series|temporada|temporadas|assistir|assiste|desenho)\b", n)) and \
            bool(re.search(r"\b(abre|abra|abrir|procura|procurar|busca|buscar|pesquisa|pesquisar|assiste|assistir|"
                           r"toca|tocar|coloca|colocar|poe|por|bota|botar|mostra|mostrar|quero|episodio|episodios|"
                           r"ultimo|ultima|recente|recentes)\b", n))
    if a == "mover_monitor":
        return "monitor" in n and bool(re.search(
            r"\b(coloca|colocar|move|mover|manda|mandar|passa|passar|leva|levar|joga|jogar|deixa|deixar|deixe|poe|bota|"
            r"toca|tocar|play)\b", n))
    if a == "volume":
        return bool(re.search(r"\b(volume|mudo|muta|mutar|silencia|silenciar)\b", n))
    if a == "volume_app":
        return bool(_APP_VOL_RE.search(n)) and bool(re.search(
            r"\b(volume|som|mudo|muta|mutar|silencia|silenciar|abaixa|abaixar|diminui|diminuir|aumenta|aumentar|sobe|subir|reduz|reduzir|deixa|coloca|poe|bota|em|no)\b", n))
    if a == "tela_cheia_video":
        return ("tela cheia" in n or "fullscreen" in n) and "jogo" not in n
    if a == "mensagem":
        return bool(re.search(r"\b(mensagem|whatsapp|telegram|discord)\b", n))
    if a == "tecla":
        return bool(re.search(r"\b(aperta|apertar|pressiona|pressionar|pressione|tecla|digita|aplica|manda)\b", n))
    if a in ("desligar_pc", "reiniciar_pc"):
        return (bool(re.search(r"\b(desliga|desligar|desligue|shutdown|reinicia|reiniciar|reinicie|restart|reboot|encerra|encerrar|encerre)\b", n))
                and bool(re.search(r"\b(pc|computador|windows|maquina|note|notebook)\b", n)))
    if a == "cancelar_desligamento":
        return bool(re.search(r"\b(cancela|cancelar|cancele|aborta|abortar|aborte)\b", n))
    if a == "janela":
        return bool(re.search(r"\b(minimiza|minimize|minimizar|maximiza|maximize|maximizar)\b", n))
    if a == "steam_instalar":
        return bool(re.search(r"\b(baixa\w*|instala\w*|coloca\w*|colocar|poe|por|bota\w*|manda\w*|deixa\w*)\b", n))
    if a == "steam_cancelar_download":
        return bool(re.search(r"\b(cancela\w*|cancelar|cancele|para|parar|pare|aborta\w*|interrompe\w*|suspende\w*)\b", n))
    return False


def _is_fast_local_action(act, n=None):
    """So aceita acoes locais simples e coerentes com o comando (nunca respostas conversacionais,
    ferramentas de notas/timer nem sequencias com acoes pesadas)."""
    if not isinstance(act, dict):
        return False
    a = act.get("acao")
    if a not in _FAST_LOCAL_ACTIONS:
        return False
    if a == "sequencia":
        subs = [s for s in (act.get("acoes") or []) if isinstance(s, dict)]
        if not subs:
            return False
        for s in subs:
            sa = s.get("acao")
            if sa not in _FAST_LOCAL_ACTIONS or sa == "sequencia":
                return False
            if n is not None and not _fast_action_ok(sa, n):
                return False
        return True
    if n is not None and not _fast_action_ok(a, n):
        return False
    return True


def run_local_action(act, command):
    """Executa a acao escolhida no PC. Devolve a fala de resposta."""
    import pc_control as pc
    a = act.get("acao")
    if a == "sequencia":
        partes = []
        for sub in (act.get("acoes") or [])[:4]:
            if isinstance(sub, dict) and sub.get("acao") and sub.get("acao") != "sequencia":
                r = run_local_action(sub, command)
                if r:
                    partes.append(r)
        return " ".join(partes) or None
    if a == "tocar":
        musica = str(act.get("musica") or "").strip()
        try:
            import jarvis_tools
            if musica:
                res = jarvis_tools.call_tool("spotify_play", {"query": musica, "kind": "auto"})
            else:
                res = jarvis_tools.call_tool("media_control", {"action": "play"})
            if res and res.get("ok"):
                return res.get("detail") or "Tocando, chefe."
            return (res or {}).get("detail") or "Não consegui tocar agora, chefe."
        except Exception as e:
            log("jarvis_tools (tocar) falhou: %s" % e)
            return "Não consegui tocar agora, chefe."
    if a == "spotify":
        alvo = str(act.get("alvo") or "").lower()
        termo = str(act.get("termo") or "").strip()
        try:
            import jarvis_tools
            if alvo == "curtidas" or re.search(r"curtid", termo, re.I):
                res = jarvis_tools.call_tool("spotify_play", {"kind": "liked"})
            elif termo:
                res = jarvis_tools.call_tool("spotify_play", {"query": termo, "kind": "auto"})
            else:
                return "Qual playlist você quer, chefe?"
            if res and res.get("ok"):
                return res.get("detail") or "Pronto, chefe."
            return (res or {}).get("detail") or "Não consegui agora, chefe."
        except Exception as e:
            log("jarvis_tools (spotify) falhou: %s" % e)
            return "Não consegui agora, chefe."
    if a == "pausar":
        pc.media_play_pause()
        return "Pausado, chefe."
    if a == "proxima":
        pc.media_next()
        return "Próxima, chefe."
    if a == "anterior":
        pc.media_prev()
        return "Voltando, chefe."
    if a == "abrir_app":
        nome = str(act.get("nome") or "").strip()
        if nome:
            res = _open_local_target(nome)
            if res is not None:
                return res
            if launch_app_once(nome):
                return "Pronto, chefe! O %s já está abrindo." % nome.title()
        return "Não achei %s, chefe." % (nome or "isso")
    if a == "fechar_app":
        nome = str(act.get("nome") or "").strip()
        return "Feito, chefe." if nome and pc.close_app(nome) else "Não achei %s aberto, chefe." % (nome or "isso")
    if a == "pesquisar":
        import webbrowser, urllib.parse
        termo = str(act.get("termo") or command).strip()
        webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote_plus(termo), new=2)
        return "Pesquisando %s, chefe." % termo[:50]
    if a == "crunchyroll":
        import webbrowser, urllib.parse
        termo = str(act.get("termo") or "Dragon Ball Super").strip()
        try:
            url = "https://www.crunchyroll.com/pt-br/search?q=" + urllib.parse.quote_plus(termo)
            webbrowser.open(url, new=2)
        except Exception as e:
            log("Abrir busca da Crunchyroll falhou: %s" % e)
            return "Não consegui abrir a Crunchyroll agora, chefe."
        return "Abri a busca de %s na Crunchyroll no navegador, chefe." % termo
    if a == "tela_cheia_video":
        return video_fullscreen(bool(act.get("volume_max")))
    if a == "navegador":
        import browser_control as bc
        tarefa = str(act.get("tarefa") or "assistir").strip().lower()
        termo = str(act.get("termo") or "").strip()
        fs = bool(act.get("tela_cheia", True))
        if tarefa == "assistir":
            res = bc.abrir_e_assistir(termo or command, fullscreen=fs)
            return res.get("detail")
        res = bc.controlar_player(tarefa)
        return res.get("detail")
    if a == "mensagem":
        import browser_control as bc
        app = str(act.get("app") or "whatsapp").strip().lower()
        destino = str(act.get("destino") or "").strip()
        texto = str(act.get("texto") or "").strip()
        res = bc.enviar_mensagem(app, destino, texto)
        return res.get("detail")
    if a == "volume":
        d = str(act.get("direcao") or "").lower()
        lvl = act.get("nivel", act.get("level"))
        info = None
        if lvl is not None:
            try:
                info = pc.system_volume_set(level=max(0, min(100, int(lvl))))
            except Exception:
                info = None
        elif act.get("delta") is not None:
            info = pc.system_volume_set(delta=int(act.get("delta")))
        elif d in ("cima", "acima", "aumenta", "aumentar", "sobe", "subir"):
            info = pc.system_volume_set(delta=10)
        elif d in ("baixo", "abaixo", "abaixa", "abaixar", "diminui", "diminuir", "desce"):
            info = pc.system_volume_set(delta=-10)
        else:
            info = pc.system_volume_set(toggle_mute=True)
        if info:
            _ov_volume_hud(info)
            if info.get("mute"):
                return "Windows no mudo, chefe."
            return "Volume do Windows em %d%%, chefe." % int(info.get("level", 0))
        return "Nao consegui acessar o volume geral do Windows, chefe."
    if a == "volume_app":
        app = str(act.get("app") or "spotify").strip().lower()
        info = pc.app_volume_set(app, level=act.get("level"), delta=act.get("delta"),
                                 mute=act.get("mute"), toggle_mute=bool(act.get("toggle_mute")))
        if not info:
            return "Nao achei o %s tocando agora, chefe." % app.title()
        _ov_volume_hud(info)
        return _app_volume_phrase(info)
    if a == "mover_monitor":
        nome = str(act.get("nome") or "").strip()
        mon = str(act.get("monitor") or act.get("tela") or "").strip()
        return pc.mover_para_monitor(nome or None, mon or "segundo")
    if a == "ver_tela":
        return screen_look(str(act.get("pergunta") or "") or None)
    if a == "clicar_tela":
        return click_on_screen(str(act.get("alvo") or "").strip())
    if a == "ferramenta":
        import jarvis_tools
        nome = str(act.get("nome") or "").strip()
        args = act.get("args") if isinstance(act.get("args"), dict) else {}
        res = jarvis_tools.call_tool(nome, args)
        return res.get("detail") if res else None
    if a == "steam_instalar":
        jogo = str(act.get("jogo") or "").strip()
        if not jogo:
            return None
        try:
            import jarvis_tools
            res = jarvis_tools.call_tool("steam_install_game", {"game": jogo})
        except Exception as e:
            log("steam_instalar falhou: %s" % e)
            return None
        detail = str((res or {}).get("detail") or "").strip()
        if (res or {}).get("ok"):
            return detail or ("Coloquei %s pra baixar na Steam, chefe." % jogo)
        log("steam_instalar sem sucesso (%s): %s" % (jogo, detail[:160]))
        if detail and not normalize(detail).startswith(("nao achei", "nao consegui", "desculpe", "falha")):
            return detail
        return None
    if a == "steam_cancelar_download":
        try:
            import jarvis_tools
            res = jarvis_tools.call_tool("steam_cancel_download", {})
        except Exception as e:
            log("steam cancelar falhou: %s" % e)
            return None
        detail = str((res or {}).get("detail") or "").strip()
        if (res or {}).get("ok"):
            return detail or "Download cancelado, chefe."
        log("steam cancelar sem sucesso: %s" % detail[:160])
        return None
    if a == "janela":
        modo = str(act.get("modo") or "").lower()
        nome = str(act.get("nome") or "").strip()
        try:
            if modo.startswith("minim"):
                res = pc.minimize_window(nome or None)
                if res:
                    return "Pronto, chefe. %s minimizado." % (res.get("title") or nome or "a janela")
                return "Nao achei a janela de %s aberta, chefe." % (nome or "nenhum aplicativo")
            if modo.startswith("maxim"):
                res = pc.maximize_window(nome or None)
                if res:
                    return "Pronto, chefe. %s maximizado." % (res.get("title") or nome or "a janela")
                return "Nao achei a janela de %s aberta, chefe." % (nome or "nenhum aplicativo")
        except Exception as e:
            log("janela local falhou: %s" % e)
        return None
    if a in ("desligar_pc", "reiniciar_pc"):
        flag = "/s" if a == "desligar_pc" else "/r"
        try:
            subprocess.Popen(["shutdown", flag, "/t", "10"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return ("Desligando o PC em 10 segundos, chefe." if a == "desligar_pc"
                    else "Reiniciando o PC em 10 segundos, chefe.")
        except Exception as e:
            log("comando de energia falhou: %s" % e)
            return None
    if a == "cancelar_desligamento":
        try:
            subprocess.run(["shutdown", "/a"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=8)
        except Exception as e:
            log("cancelar desligamento falhou: %s" % e)
        return "Desligamento cancelado, chefe."
    if a == "tecla":
        teclas = act.get("teclas")
        tecla = str(act.get("tecla") or "").strip().lower()
        try:
            if isinstance(teclas, list) and teclas:
                ok = pc.hotkey([str(t) for t in teclas])
                nome = "+".join(str(t).upper() for t in teclas)
            elif tecla:
                ok = pc.press_key(tecla)
                nome = tecla.upper()
            else:
                ok = False
                nome = ""
        except Exception as e:
            log("tecla local falhou: %s" % e)
            ok = False
            nome = ""
        return ("Pressionei %s, chefe." % nome) if ok else None
    if a in ("responder", "perguntar"):
        return str(act.get("texto") or "").strip() or None
    return None


def llm_extract_query(text):
    """Pede ao modelo local o termo de pesquisa de um pedido falado (entende a intencao, nao so palavras)."""
    payload = {
        "model": CFG.get("local_llm_model", "qwen2.5:3b"),
        "stream": False,
        "keep_alive": str(CFG.get("local_llm_keep_alive", "15s")),
        "messages": [
            {"role": "system", "content": "Você extrai o assunto de uma pesquisa a partir de um pedido falado em português. "
                                          "Responda somente com o termo de busca, sem aspas, sem explicações e sem pontuação."},
            {"role": "user", "content": text},
        ],
        "options": {"num_predict": 24, "temperature": 0.0},
    }
    req = urllib.request.Request(LOCAL_LLM_URL, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=float(CFG.get("local_llm_timeout", 12))) as r:
        data = json.loads(r.read().decode("utf-8"))
    out = ((data.get("message") or {}).get("content") or "").strip().strip("\"'").strip(" .!?,")
    return out or None


def local_llm_answer(command):
    """Resposta rapida pelo Ollama local (sem tokens de nuvem). Retorna None se o modelo nao responder."""
    payload = {
        "model": CFG.get("local_llm_model", "qwen2.5:3b"),
        "stream": False,
        "keep_alive": str(CFG.get("local_llm_keep_alive", "15s")),
        "messages": [{"role": "system", "content": LOCAL_LLM_SYSTEM}]
                    + _safe_context_messages(6, 520)
                    + [{"role": "user", "content": command}],
        "options": {"num_predict": 160, "temperature": 0.6,
                    "num_ctx": int(CFG.get("local_llm_num_ctx", 4096))},
    }
    req = urllib.request.Request(LOCAL_LLM_URL, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    _answer_t0 = time.time()
    with urllib.request.urlopen(req, timeout=float(CFG.get("local_llm_timeout", 12))) as r:
        data = json.loads(r.read().decode("utf-8"))
    log("Ollama resposta conversacional em %.2fs" % (time.time() - _answer_t0))
    text = ((data.get("message") or {}).get("content") or "").strip()
    return text or None


def _ollama_ping_warm():
    """Verifica se o Ollama esta rodando SEM carregar modelo nenhum na VRAM."""
    req = urllib.request.Request("http://127.0.0.1:11434/api/version")
    with urllib.request.urlopen(req, timeout=4) as r:
        r.read(64)


def _safe_llm_warm():
    """Deixa o Ollama pronto para uso sob demanda (sem carregar o modelo na GPU).

    O modelo so entra na VRAM quando o Jarvis realmente usa a IA local e sai sozinho
    depois de `local_llm_keep_alive` segundos sem uso (padrao 15s)."""
    try:
        _ollama_ping_warm()
        log("LLM local sob demanda (Ollama pronto, fora da VRAM)")
        return
    except Exception as e:
        debug("LLM local nao respondeu (%s); tentando iniciar o Ollama" % e)
    exe = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
    if not os.path.exists(exe):
        log("Ollama nao encontrado; o cerebro local fica indisponivel")
        return
    try:
        subprocess.Popen([exe, "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for _ in range(20):
            time.sleep(2)
            try:
                _ollama_ping_warm()
                log("Ollama iniciado pelo Jarvis; IA local sob demanda (fora da VRAM)")
                return
            except Exception:
                continue
        log("Ollama nao respondeu apos tentar iniciar")
    except Exception as e:
        log("Falha ao iniciar o Ollama: %s" % e)


_EDGE_DOWN_UNTIL = [0.0]


def _edge_gen(text, voice, rate, pitch, path):
    import edge_tts

    if time.time() < _EDGE_DOWN_UNTIL[0]:
        return False

    async def _gen():
        c = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
        await c.save(path)

    for attempt in range(2):
        try:
            asyncio.run(asyncio.wait_for(_gen(), timeout=8))
        except Exception as e:
            log("Edge TTS falhou (tentativa %d): %s" % (attempt + 1, e))
            continue
        if os.path.exists(path) and os.path.getsize(path) > 500:
            return True
    _EDGE_DOWN_UNTIL[0] = time.time() + 120
    log("Edge TTS fora do ar; usando voz local por 2 min")
    return False


def _kokoro_say(clean, cfg, begin):
    """Voz masculina local (Kokoro, sem internet) usada quando o Edge cai."""
    try:
        import soundfile as sf
        k = _get_kokoro()
        if k is None:
            return False
        samples, sr = k.create(clean, voice=cfg.get("kokoro_voice", "pm_alex"),
                               speed=float(cfg.get("kokoro_speed", 0.95)), lang="pt-br",
                               sentence_pause=float(cfg.get("kokoro_sentence_pause", 0.2)),
                               clause_pause=float(cfg.get("kokoro_clause_pause", 0.09)))
        if samples is None or len(samples) == 0:
            return False
        samples = _boost_tts(samples)
        path = os.path.join(TMP, "kokoro_%d.wav" % os.getpid())
        sf.write(path, samples, sr)
        begin()
        ok = play_media(path, with_levels=True, captions=(clean, _xtts_split_chunks(clean)))
        try:
            os.remove(path)
        except Exception:
            pass
        return ok
    except Exception as e:
        log("Kokoro falhou: %s" % e)
        return False


def _edge_stream(parts, clean, voice, rate, pitch, begin, tag):
    """Gera as frases em paralelo e toca na ordem; a 1a sai enquanto as outras ainda chegam."""
    from concurrent.futures import ThreadPoolExecutor
    paths = [os.path.join(TMP, "edge_%d_%d_%d.mp3" % (os.getpid(), tag, i)) for i in range(len(parts))]
    ex = ThreadPoolExecutor(max_workers=4)
    futs = [ex.submit(_edge_gen, parts[i], voice, rate, pitch, paths[i]) for i in range(len(parts))]
    played = False
    total = float(sum(max(1, len(p)) for p in parts))
    before = 0.0
    try:
        for i, fut in enumerate(futs):
            if _STOP_SPEAKING.is_set() or not fut.result():
                break
            begin()
            span = max(1, len(parts[i])) / total
            if not play_media(paths[i], with_levels=True, captions=(clean, parts),
                              prog_base=before / total, prog_span=span):
                break
            before += max(1, len(parts[i]))
            played = True
    finally:
        ex.shutdown(wait=True, cancel_futures=True)
        for path in paths:
            try:
                os.remove(path)
            except Exception:
                pass
    return played


_SPEAK_LOCK = threading.RLock()


def speak(text, cfg=CFG, info=None):
    """Uma fala por vez. Antes, um aviso (timer, tarefa pronta, fila) podia tocar por cima da fala
    em andamento: o pygame so tem um canal de musica, entao a fala anterior era cortada no meio."""
    # Chat CMD: responde SOMENTE em texto (nao sintetiza, nao toca voz, nao abre overlay)
    if _CHAT_SILENT[0] > 0 and _CHAT_ACTIVE_ID[0]:
        txt = str(text or "").strip()
        if txt and normalize(txt):
            log("JARVIS (chat): %s" % txt)
            _chat_append(txt)
        return
    t0 = time.time()
    # O pygame usa um unico canal de musica. Nunca ultrapasse o lock:
    # isso sobrepoe duas falas e corta o audio que ja estava tocando.
    _SPEAK_LOCK.acquire()
    try:
        waited = time.time() - t0
        if waited > 0.3:
            log("fala enfileirada: esperou %.1fs a fala anterior terminar" % waited)
        return _speak_impl(text, cfg, info)
    finally:
        _SPEAK_LOCK.release()


def _speak_impl(text, cfg=CFG, info=None):
    global _tts_counter
    _STOP_SPEAKING.clear()
    _STOP_LISTENING.clear()
    clean = sanitize_for_speech(text)
    if not clean or not normalize(clean):
        return
    log("JARVIS: %s" % clean)
    # celular conectado: manda o texto da fala para aparecer no cartao (mesmo se o TTS falhar)
    try:
        import phone_server as _ph_say
        _ph_say.notify_say(clean)
    except Exception:
        pass
    _tts_counter += 1
    ok = False
    ov_started = [False]

    def _ov_begin():
        # o painel so abre quando o audio realmente vai comecar a tocar
        if not ov_started[0]:
            ov_started[0] = True
            if info is not None:
                payload = {"t": "info", "title": info.get("title", ""), "text": clean,
                           "media": info.get("media", [])}
                for k in ("kind", "source", "headline", "index", "total", "badge", "services"):
                    if k in info:
                        payload[k] = info[k]
                ov_send(payload)
            else:
                ov_send({"t": "layout", "m": "compact"})
            ov_cap("jarvis", clean)
            ov_cap_live(clean, clean, 0.0)
            ov_state("speaking")

    engine = str(cfg.get("tts_engine", "xtts")).lower()
    voice = cfg.get("voice", "pt-BR-AntonioNeural")
    rate = cfg.get("tts_rate", "+0%")
    pitch = cfg.get("tts_pitch", "+0Hz")

    # 00) VoiceStudio (VoxCPM2): voz adulta, em localhost; se estiver desligado, a cadeia abaixo assume
    if cfg.get("voz", {}).get("habilitada", False) and not _STOP_SPEAKING.is_set():
        try:
            import voz_voicestudio
            vs_files = voz_voicestudio.falar(clean)
        except Exception as e:
            log("VoiceStudio falhou: %s" % e)
            vs_files = None
        if vs_files:
            _ov_begin()
            for vs_file in vs_files:
                if _STOP_SPEAKING.is_set():
                    break
                play_media(vs_file, with_levels=True)
            ok = True
            log("Voz: VoiceStudio (VoxCPM2)")
    # 0) XTTS-v2: voz humana por clonagem zero-shot (GPU), a mais natural
    if engine == "xtts" and not ok:
        xref = _resolve_xtts_ref(cfg.get("xtts_speaker_wav"))
        xspeed = float(cfg.get("xtts_speed", 1.0))
        wav = os.path.join(TMP, "tts_%d_%d.wav" % (os.getpid(), _tts_counter))
        try:
            vtag = "|".join(str(CFG.get(k)) for k in ("xtts_temperature", "xtts_top_p", "xtts_top_k",
                                                       "xtts_repetition_penalty", "xtts_length_penalty"))
            key = hashlib.sha1(("xtts3_periodfix|%s|%s|%s|%s" % (clean, os.path.basename(xref), xspeed, vtag)).encode("utf-8")).hexdigest()
            cached = _cache_path(key, ".wav")
            if cached and os.path.exists(cached) and os.path.getsize(cached) > 500 and not _tts_cache_is_ok(cached):
                # cache antigo (sem marca de conferencia): verifica uma vez se a pontuacao nao foi falada
                bad_cache = False
                try:
                    import soundfile as _sf
                    _cs, _csr = _sf.read(cached, dtype="float32")
                    bad_cache = _tts_spoken_punct(clean, _cs, _csr)
                except Exception as e:
                    debug("conferencia do cache falhou: %s" % e)
                if bad_cache:
                    log("TTS: cache antigo com pontuacao falada; apagando e regerando: %r" % clean[:80])
                    try:
                        os.remove(cached)
                    except Exception:
                        pass
                    try:
                        os.remove(cached + ".ok")
                    except Exception:
                        pass
                    cached = None
                else:
                    _tts_cache_mark_ok(cached)
            if cached and os.path.exists(cached) and os.path.getsize(cached) > 500:
                debug("TTS XTTS em cache")
                _ov_begin()
                ok = play_media(cached, with_levels=True, captions=(clean, _xtts_split_chunks(clean)))
            if not ok:
                import numpy as np, soundfile as sf
                parts = _xtts_split_chunks(clean, for_synthesis=True)
                if len(parts) > 1 and cfg.get("xtts_stream", True):
                    # streaming por frase: a 1a frase ja toca enquanto as proximas sao geradas na GPU
                    q = queue.Queue()
                    full_buf = []

                    def _gen_parts_x():
                        sr_last = 24000
                        try:
                            for i, part in enumerate(parts):
                                if _STOP_SPEAKING.is_set():
                                    break
                                samples, sr = _xtts_synth(part, xspeed, xref)
                                sr_last = sr
                                full_buf.append(samples)
                                wp = os.path.join(TMP, "xtts_%d_%d_%d.wav" % (os.getpid(), _tts_counter, i))
                                sf.write(wp, samples, sr)
                                if _STOP_SPEAKING.is_set():
                                    try:
                                        os.remove(wp)
                                    except Exception:
                                        pass
                                    break
                                q.put((i, wp))
                        except Exception as e:
                            log("XTTS stream erro: %s" % e)
                        finally:
                            q.put(None)
                            if cached and full_buf and len(full_buf) == len(parts):
                                try:
                                    gap = np.zeros(int(0.08 * sr_last), dtype=np.float32)
                                    joined = []
                                    for j, s in enumerate(full_buf):
                                        if j:
                                            joined.append(gap)
                                        joined.append(s)
                                    tmp_full = os.path.join(TMP, "xtts_%d_%d_full.wav" % (os.getpid(), _tts_counter))
                                    sf.write(tmp_full, np.concatenate(joined), sr_last)
                                    shutil.copyfile(tmp_full, cached)
                                    _tts_cache_mark_ok(cached)
                                    os.remove(tmp_full)
                                except Exception:
                                    pass

                    threading.Thread(target=_gen_parts_x, daemon=True).start()
                    played_any = False
                    while True:
                        if _STOP_SPEAKING.is_set():
                            break
                        try:
                            item = q.get(timeout=0.05)
                        except queue.Empty:
                            continue
                        if item is None:
                            break
                        i, wp = item
                        if not wp:
                            continue
                        try:
                            if _STOP_SPEAKING.is_set():
                                break
                            if os.path.exists(wp) and os.path.getsize(wp) > 500:
                                _ov_begin()
                                _w = [max(1, len(x)) for x in parts]
                                _tot = float(sum(_w))
                                if play_media(wp, with_levels=True, captions=(clean, [parts[i]]),
                                              prog_base=sum(_w[:i]) / _tot, prog_span=_w[i] / _tot):
                                    played_any = True
                                else:
                                    break
                            if _STOP_SPEAKING.is_set():
                                break
                        finally:
                            try:
                                os.remove(wp)
                            except Exception:
                                pass
                    ok = played_any
                else:
                    # Mesmo sem streaming, textos longos sao sintetizados em blocos curtos
                    # e unidos antes da reproducao. Isso evita mandar um texto enorme ao XTTS.
                    if len(parts) > 1:
                        generated = []
                        sr = 24000
                        for part in parts:
                            if _STOP_SPEAKING.is_set():
                                break
                            chunk_samples, chunk_sr = _xtts_synth(part, xspeed, xref)
                            if chunk_samples is None or len(chunk_samples) == 0:
                                generated = []
                                break
                            if int(chunk_sr) != int(sr):
                                raise RuntimeError("XTTS retornou taxas de amostragem diferentes")
                            generated.append(chunk_samples)
                        if len(generated) == len(parts):
                            gap = np.zeros(int(0.10 * sr), dtype=np.float32)
                            joined = []
                            for j, chunk in enumerate(generated):
                                if j:
                                    joined.append(gap)
                                joined.append(chunk)
                            samples = np.concatenate(joined)
                        else:
                            samples = None
                    else:
                        samples, sr = _xtts_synth(parts[0] if parts else clean, xspeed, xref)
                    if samples is not None and len(samples) > 0:
                        sf.write(wav, samples, sr)
                        if os.path.exists(wav) and os.path.getsize(wav) > 500:
                            if cached:
                                try:
                                    shutil.copyfile(wav, cached)
                                    _tts_cache_mark_ok(cached)
                                except Exception:
                                    pass
                            _ov_begin()
                            ok = play_media(wav, with_levels=True, captions=(clean, parts))
        except Exception as e:
            log("XTTS falhou: %s" % e)
        finally:
            try:
                if os.path.exists(wav):
                    os.remove(wav)
            except Exception:
                pass

    # 1) Canora Portuguese (voz rafael: masculina adulta, grave e calma)
    if (engine == "canora" or (engine == "xtts" and not ok)) and not _STOP_SPEAKING.is_set():
        cvoice = cfg.get("canora_voice", "rafael")
        cspeed = float(cfg.get("canora_speed", 1.05))
        wav = os.path.join(TMP, "tts_%d_%d.wav" % (os.getpid(), _tts_counter))
        try:
            key = hashlib.sha1(("canora|%s|%s|%s" % (clean, cvoice, cspeed)).encode("utf-8")).hexdigest()
            cached = _cache_path(key, ".wav")
            if cached and os.path.exists(cached) and os.path.getsize(cached) > 500:
                debug("TTS Canora em cache")
                _ov_begin()
                ok = play_media(cached, with_levels=True, captions=(clean, _xtts_split_chunks(clean)))
            if not ok:
                import numpy as np, soundfile as sf
                parts = _canora_split_sentences(clean)
                if len(parts) > 1 and cfg.get("canora_stream", True):
                    # streaming por frase: comeca a tocar a 1a frase enquanto as proximas sao geradas
                    q = queue.Queue()
                    full_buf = []

                    def _gen_parts():
                        sr_last = 24000
                        try:
                            for i, part in enumerate(parts):
                                if _STOP_SPEAKING.is_set():
                                    break
                                r = _canora_synth(part, cvoice, cspeed)
                                if r is None:
                                    q.put((i, None))
                                    continue
                                samples, sr = r
                                sr_last = sr
                                full_buf.append(samples)
                                wp = os.path.join(TMP, "tts_%d_%d_%d.wav" % (os.getpid(), _tts_counter, i))
                                sf.write(wp, samples, sr)
                                if _STOP_SPEAKING.is_set():
                                    try:
                                        os.remove(wp)
                                    except Exception:
                                        pass
                                    break
                                q.put((i, wp))
                        except Exception as e:
                            log("Canora stream erro: %s" % e)
                        finally:
                            q.put(None)
                            if cached and full_buf and len(full_buf) == len(parts):
                                try:
                                    gap = np.zeros(int(0.18 * sr_last), dtype=np.float32)
                                    joined = []
                                    for j, s in enumerate(full_buf):
                                        if j:
                                            joined.append(gap)
                                        joined.append(s)
                                    tmp_full = os.path.join(TMP, "tts_%d_%d_full.wav" % (os.getpid(), _tts_counter))
                                    sf.write(tmp_full, np.concatenate(joined), sr_last)
                                    shutil.copyfile(tmp_full, cached)
                                    os.remove(tmp_full)
                                except Exception:
                                    pass

                    threading.Thread(target=_gen_parts, daemon=True).start()
                    played_any = False
                    while True:
                        if _STOP_SPEAKING.is_set():
                            break
                        try:
                            item = q.get(timeout=0.05)
                        except queue.Empty:
                            continue
                        if item is None:
                            break
                        i, wp = item
                        if not wp:
                            continue
                        try:
                            if _STOP_SPEAKING.is_set():
                                break
                            if os.path.exists(wp) and os.path.getsize(wp) > 500:
                                _ov_begin()
                                _w = [max(1, len(x)) for x in parts]
                                _tot = float(sum(_w))
                                if play_media(wp, with_levels=True, captions=(clean, [parts[i]]),
                                              prog_base=sum(_w[:i]) / _tot, prog_span=_w[i] / _tot):
                                    played_any = True
                                else:
                                    break
                            if _STOP_SPEAKING.is_set():
                                break
                        finally:
                            try:
                                os.remove(wp)
                            except Exception:
                                pass
                    ok = played_any
                else:
                    res = _canora_synth(clean, cvoice, cspeed)
                    if res is not None:
                        samples, sr = res
                        sf.write(wav, samples, sr)
                        if os.path.exists(wav) and os.path.getsize(wav) > 500:
                            if cached:
                                try:
                                    shutil.copyfile(wav, cached)
                                except Exception:
                                    pass
                            _ov_begin()
                            ok = play_media(wav, with_levels=True, captions=(clean, _xtts_split_chunks(clean)))
        except Exception as e:
            log("Canora falhou: %s" % e)
        finally:
            try:
                if os.path.exists(wav):
                    os.remove(wav)
            except Exception:
                pass

    # 2) Kokoro ONNX: voz neural local, masculina pt-BR (reserva / alternativa)
    if (engine == "kokoro" or (engine in ("canora", "xtts") and not ok)) and not _STOP_SPEAKING.is_set():
        kvoice = cfg.get("kokoro_voice", "pm_alex")
        kspeed = float(cfg.get("kokoro_speed", 0.95))
        ksp = float(cfg.get("kokoro_sentence_pause", 0.2))
        kcp = float(cfg.get("kokoro_clause_pause", 0.09))
        wav = os.path.join(TMP, "tts_%d_%d.wav" % (os.getpid(), _tts_counter))
        try:
            key = hashlib.sha1(("kokoro|%s|%s|%s|%s|%s" % (clean, kvoice, kspeed, ksp, kcp)).encode("utf-8")).hexdigest()
            cached = _cache_path(key, ".wav")
            if cached and os.path.exists(cached) and os.path.getsize(cached) > 500:
                debug("TTS Kokoro em cache")
                _ov_begin()
                ok = play_media(cached, with_levels=True, captions=(clean, _xtts_split_chunks(clean)))
            if not ok:
                k = _get_kokoro()
                if k is not None:
                    import soundfile as sf
                    samples, sr = k.create(clean, voice=kvoice, speed=kspeed, lang="pt-br",
                                           sentence_pause=ksp, clause_pause=kcp)
                    if samples is not None and len(samples) > 0:
                        samples = _boost_tts(samples)
                        sf.write(wav, samples, sr)
                        if os.path.exists(wav) and os.path.getsize(wav) > 500:
                            if cached:
                                try:
                                    shutil.copyfile(wav, cached)
                                except Exception:
                                    pass
                            _ov_begin()
                            ok = play_media(wav, with_levels=True, captions=(clean, _xtts_split_chunks(clean)))
        except Exception as e:
            log("Kokoro falhou: %s" % e)
        finally:
            try:
                if os.path.exists(wav):
                    os.remove(wav)
            except Exception:
                pass

    # 2) Edge TTS (online) como reserva
    if not ok and not _STOP_SPEAKING.is_set():
        mp3 = os.path.join(TMP, "tts_%d_%d.mp3" % (os.getpid(), _tts_counter))
        try:
            key = hashlib.sha1(("edge|%s|%s|%s|%s" % (clean, voice, rate, pitch)).encode("utf-8")).hexdigest()
            cached = _cache_path(key, ".mp3")
            if cached and os.path.exists(cached) and os.path.getsize(cached) > 500:
                debug("TTS Edge em cache")
                _ov_begin()
                ok = play_media(cached, with_levels=True, captions=(clean, _xtts_split_chunks(clean)))
            if not ok:
                parts = _xtts_split_chunks(clean)
                if len(parts) > 1:
                    ok = _edge_stream(parts, clean, voice, rate, pitch, _ov_begin, _tts_counter)
                else:
                    if _edge_gen(clean, voice, rate, pitch, mp3):
                        if cached:
                            try:
                                shutil.copyfile(mp3, cached)
                            except Exception:
                                pass
                        _ov_begin()
                        ok = play_media(mp3, with_levels=True, captions=(clean, parts))
        except Exception as e:
            log("Edge TTS falhou: %s" % e)
        finally:
            try:
                if os.path.exists(mp3):
                    os.remove(mp3)
            except Exception:
                pass

    # 2b) Edge caiu: Kokoro masculino local antes do SAPI feminino
    if not ok and not _STOP_SPEAKING.is_set():
        log("Edge indisponivel; usando voz masculina local (Kokoro)")
        ok = _kokoro_say(clean, cfg, _ov_begin)

    # 3) SAPI local (ultimo recurso)
    if not ok and not _STOP_SPEAKING.is_set():
        log("Usando voz local (SAPI) como reserva")
        _ov_begin()
        fallback_sapi(clean)
    ov_state("listening")
    _STOP_SPEAKING.clear()


# ----------------------------------------------------------------------------
# OpenCode
# ----------------------------------------------------------------------------
def find_opencode():
    cands = []
    appdata = os.environ.get("APPDATA", "")
    for pat in [os.path.join(appdata, "rune-opencode.stable", "cli", "*", "opencode-cli.exe"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "opencode", "**", "opencode*.exe")]:
        cands.extend(glob.glob(pat, recursive=True))
    if cands:
        cands.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        return cands[0]
    return shutil.which("opencode") or "opencode"


OPENCODE = find_opencode()
OPENCODE_CWD = os.environ.get("USERPROFILE") or os.path.expanduser("~")


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(st):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _oc_session_bucket(model):
    m = (model or "").strip().lower()
    return m.split("/", 1)[0] if "/" in m else "default"


def _oc_session_entry(st, bucket):
    sessions = st.get("sessions")
    if isinstance(sessions, dict) and isinstance(sessions.get(bucket), dict):
        return sessions[bucket]
    # compatibilidade: estado antigo tinha uma sessao unica (bucket opencode)
    if bucket != "nim" and st.get("session_id"):
        return {"session_id": st.get("session_id"), "session_date": st.get("session_date"),
                "last_used": st.get("last_used")}
    return {}


def _oc_save_session(st, bucket, session_id, today):
    entry = {"session_id": session_id, "session_date": today, "last_used": time.time()}
    sessions = st.get("sessions")
    if not isinstance(sessions, dict):
        sessions = {}
    sessions[bucket] = entry
    st["sessions"] = sessions
    if bucket != "nim":
        st["session_id"] = session_id
        st["session_date"] = today
        st["last_used"] = entry["last_used"]
    save_state(st)


def reset_session(bucket=None):
    st = load_state()
    if bucket is None:
        st.pop("session_id", None)
        st.pop("session_date", None)
        st.pop("last_used", None)
        st.pop("sessions", None)
    else:
        sessions = st.get("sessions")
        if isinstance(sessions, dict):
            sessions.pop(bucket, None)
            st["sessions"] = sessions
        if bucket != "nim":
            st.pop("session_id", None)
            st.pop("session_date", None)
            st.pop("last_used", None)
    save_state(st)


_oc_lock = threading.Lock()
_oc_proc = None
_oc_cancel_flag = False


def _kill_tree(pid):
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10)
    except Exception:
        pass


def _oc_api_json(method, path, *params, timeout=5.0):
    """Chama a API local do servico OpenCode e devolve o JSON, ou None se falhar."""
    try:
        cli = OPENCODE
        if not cli or not os.path.exists(cli):
            return None
        cmd = [cli, "api", str(method).lower(), path]
        for p in params:
            cmd += ["--param", str(p)]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or "").strip()
        if not out:
            return None
        return json.loads(out)
    except Exception as e:
        debug("OpenCode API %s %s falhou: %s" % (method, path, e))
        return None


def _oc_interrupt_jarvis_sessions():
    """Interrompe sessoes do agente Jarvis e limpa a fila delas no servico OpenCode.

    Nunca toca em sessoes de outros agentes (ex.: build do harness). Serve para impedir que
    uma sessao Jarvis cancelada/poluida continue ou seja retomada sozinha pelo servico."""
    active = _oc_api_json("get", "/api/session/active")
    adata = active.get("data") if isinstance(active, dict) else None
    if not isinstance(adata, dict):
        return 0
    active_ids = set(str(k) for k in adata.keys())
    lst = _oc_api_json("get", "/api/session", "limit=50")
    rows = lst.get("data") if isinstance(lst, dict) else None
    rows = rows if isinstance(rows, list) else []

    def _is_jarvis(s):
        return (str(s.get("agent") or "").lower() == "jarvis"
                or str(s.get("title") or "") == "Jarvis (voz)")

    by_id = {}
    for s in rows:
        if isinstance(s, dict) and s.get("id"):
            by_id[str(s["id"])] = s
    active_jarvis = []
    for sid in active_ids:
        s = by_id.get(sid)
        if s is None:
            info = _oc_api_json("get", "/api/session/%s" % sid)
            s = info.get("data") if isinstance(info, dict) else None
        if isinstance(s, dict) and _is_jarvis(s):
            active_jarvis.append(sid)
    recent_jarvis = [str(s["id"]) for s in rows if isinstance(s, dict) and s.get("id") and _is_jarvis(s)][:8]
    touched = 0
    for sid in list(dict.fromkeys(active_jarvis + recent_jarvis)):
        if sid in active_ids:
            _oc_api_json("post", "/api/session/%s/interrupt" % sid, "resume=false")
            touched += 1
        inbox = _oc_api_json("get", "/api/session/%s/inbox" % sid)
        items = inbox.get("data") if isinstance(inbox, dict) else None
        if isinstance(items, list):
            for it in items:
                iid = str(it.get("id") or "") if isinstance(it, dict) else ""
                if iid:
                    _oc_api_json("delete", "/api/session/%s/inbox/%s" % (sid, iid))
                    touched += 1
    return touched


def _oc_service_start(timeout=10.0):
    """Garante o servidor de fundo do OpenCode (modo quente) e devolve a URL, ou '' se falhar.

    O `run` sem --standalone fala com esse servico e responde ~2x mais rapido (nao sobe um
    servidor privado a cada chamada). Se o servico estiver fora, _run_opencode_model cai
    para --standalone sem apagar a sessao salva."""
    try:
        if not OPENCODE:
            return ""
        r = subprocess.run([OPENCODE, "service", "start"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        url = ""
        for line in (r.stdout or "").splitlines():
            line = line.strip()
            if line.startswith("http://") or line.startswith("https://"):
                url = line
        if url:
            return url
        debug("OpenCode service start rc=%s out=%r err=%r" % (
            r.returncode, (r.stdout or "")[:160], (r.stderr or "")[:160]))
    except Exception as e:
        debug("OpenCode service start falhou: %s" % e)
    return ""


def _oc_service_start_async():
    """Sobe o servico de fundo em segundo plano (para as proximas chamadas ja sairem quentes)."""
    if not (CFG.get("opencode_enabled", True) and CFG.get("opencode_warm_service", True)):
        return
    try:
        threading.Thread(target=_oc_service_start, daemon=True, name="oc-service-start").start()
    except Exception:
        pass


def _oc_startup_guard(delay=10.0):
    """Sobe o servico quente do OpenCode e limpa sessoes Jarvis que ele possa ter retomado sozinho."""
    try:
        if CFG.get("opencode_enabled", True) and CFG.get("opencode_warm_service", True):
            url = _oc_service_start()
            if url:
                log("OpenCode: servico de fundo pronto (%s)" % url)
    except Exception as e:
        debug("OpenCode service start na subida falhou: %s" % e)
    try:
        time.sleep(float(delay))
        n = _oc_interrupt_jarvis_sessions()
        if n:
            log("OpenCode: %d sessao(oes)/fila(s) Jarvis interrompida(s) na subida" % n)
    except Exception as e:
        debug("OpenCode guard na subida falhou: %s" % e)


def cancel_opencode():
    """Marca cancelamento e mata a arvore do OpenCode somente se houver tarefa viva.

    Interrupcao so da fala (botao durante a resposta, sem tarefa rodando) nao mexe em sessao
    nem em contexto: o fio da conversa fica preservado. Quando ha tarefa de verdade,
    _cancel_current_task interrompe as sessoes Jarvis no servico e limpa a sessao salva."""
    global _oc_cancel_flag
    with _oc_lock:
        _oc_cancel_flag = True
        p = _oc_proc
    if p is not None and p.poll() is None:
        _kill_tree(p.pid)
        return True
    return False


_OC_QUOTA = object()
_OC_QUOTA_UNTIL = [0.0]
_OC_MODEL_QUOTA_UNTIL = {}   # modelo -> timestamp ate quando fica em cooldown por limite gratis (429)
_OC_QUOTA_FILE = os.path.join(TMP, "oc_model_cooldown.json")
_OC_QUOTA_LOADED = [False]


def _oc_quota_load():
    """Carrega os cooldowns de modelos (429) salvos na ultima execucao (vale entre reinicios)."""
    if _OC_QUOTA_LOADED[0]:
        return
    _OC_QUOTA_LOADED[0] = True
    try:
        with open(_OC_QUOTA_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        now = time.time()
        if isinstance(d, dict):
            for k, v in d.items():
                try:
                    till = float(v)
                except Exception:
                    continue
                if till > now:
                    _OC_MODEL_QUOTA_UNTIL[str(k)] = till
    except Exception:
        pass


def _oc_quota_save():
    try:
        os.makedirs(TMP, exist_ok=True)
        with open(_OC_QUOTA_FILE, "w", encoding="utf-8") as f:
            json.dump(_OC_MODEL_QUOTA_UNTIL, f)
    except Exception:
        pass
_QUOTA_RE = re.compile(
    r"freelimitgoactiveerror|free usage limit|go-active|status\W{0,4}(402|429)|\b(402|429)\b|"
    r"quota|insufficient|credit|credito|crédito|balance|saldo|billing|rate.?limit|usage.?limit|"
    r"limit.?reached|too many requests|payment required|extra.?usage|use_balance|limitname|"
    r"entitlement|subscription required|retry-after", re.I)


def is_quota_text(text):
    return bool(_QUOTA_RE.search(text or ""))


def oc_primary_now():
    """OpenCode so e o principal enquanto houver credito. Sem credito, a camada local assume."""
    if CFG.get("force_no_cloud", False):
        return False
    if not CFG.get("opencode_primary", False):
        return False
    return time.time() >= _OC_QUOTA_UNTIL[0]


def _mark_oc_quota():
    mins = float(CFG.get("opencode_quota_cooldown_minutes", 30))
    _OC_QUOTA_UNTIL[0] = time.time() + mins * 60.0
    log("OpenCode sem credito: IA local assume por %d min" % int(mins))


def _oc_model_is_free(model):
    """Modelo permitido no modo opencode_only_free: OpenCode *-free ou prefixos extras
    declarados em opencode_free_prefixes (padrao: nim/, que usa a chave gratuita da NVIDIA)."""
    m = str(model or "").strip().lower()
    if m.endswith("-free"):
        return True
    prefixes = CFG.get("opencode_free_prefixes")
    if prefixes is None:
        prefixes = ["nim/"]
    return any(m.startswith(str(p).strip().lower()) for p in prefixes if str(p).strip())


def _oc_filter_free(models):
    """Com opencode_only_free (padrao), usa somente planos gratuitos: modelos -free do OpenCode
    e os prefixos liberados (NIM/NVIDIA com chave gratuita). Qualquer modelo pago do OpenCode
    e ignorado, entao o Jarvis nunca gasta tokens/créditos da conta OpenCode."""
    if not CFG.get("opencode_only_free", True):
        return models
    free = [m for m in models if _oc_model_is_free(m)]
    dropped = [m for m in models if m not in free]
    if dropped:
        log("OpenCode: ignorando modelos fora dos planos gratis: %s" % ", ".join(dropped))
    return free


def _oc_order_models(command):
    """Pedidos de informacao/midia vao primeiro aos modelos com visao (OpenCode free);
    comandos gerais seguem a ordem normal da lista (somente planos gratis por padrao).
    Modelos em cooldown por limite gratis (429) sao pulados ate o cooldown acabar."""
    models = list(CFG.get("opencode_models") or [CFG.get("opencode_model") or "opencode/deepseek-v4.1-flash-free"])
    models = _oc_filter_free(models)
    _oc_quota_load()
    now = time.time()
    ready = [m for m in models if _OC_MODEL_QUOTA_UNTIL.get(m, 0.0) <= now]
    models = ready
    if not looks_like_info(command):
        return models
    prefixes = CFG.get("opencode_info_prefixes")
    if prefixes is None:
        prefixes = ["opencode/"]
    pref = [str(p).strip().lower() for p in prefixes if str(p).strip()]
    if not pref:
        return models
    first = [m for m in models if any(str(m).lower().startswith(p) for p in pref)]
    rest = [m for m in models if m not in first]
    return first + rest if first else models


def run_opencode(command, retry=True):
    models = _oc_order_models(command)
    saw_quota = False
    saw_fail = False
    non_quota_fail = False
    if CFG.get("force_no_cloud", False):
        models = []
    quota_mins = float(CFG.get("opencode_quota_cooldown_minutes", 30))
    for model in models:
        if _CANCEL_TASK_FLAG or _oc_cancel_flag:
            log("OpenCode interrompido antes de tentar %s" % model)
            return "Tarefa cancelada, chefe."
        res = _run_opencode_model(command, model, retry)
        if res is _OC_QUOTA:
            saw_quota = True
            _OC_MODEL_QUOTA_UNTIL[model] = time.time() + quota_mins * 60.0
            _oc_quota_save()
            log("OpenCode sem credito no modelo %s, tentando o proximo" % model)
            continue
        if res is not _OC_FAIL:
            return res
        saw_fail = True
        non_quota_fail = True
        log("OpenCode falhou no modelo %s, tentando o proximo" % model)
    if _CANCEL_TASK_FLAG or _oc_cancel_flag:
        return "Tarefa cancelada, chefe."
    # nenhum modelo devolveu texto: so pausa a nuvem inteira se todos falharam por limite gratis
    if saw_quota and not non_quota_fail:
        _mark_oc_quota()
    # sem credito (ou OpenCode falhou sem texto): a IA local recebe o pedido e executa a acao
    if CFG.get("local_llm_enabled", True):
        try:
            act = llm_route(command)
            if act and act.get("acao") not in (None, "responder", "perguntar"):
                log("Fallback IA local: acao %s" % act.get("acao"))
                ans = run_local_action(act, command)
                if ans:
                    return ans
        except Exception as e:
            log("Fallback IA local (acao) falhou: %s" % e)
    try:
        loc = local_command(command, datetime.datetime.now())
        if loc is not None and loc[0] and loc[1] not in ("exit", "reset", "morning"):
            log("Fallback local: comando local atendeu")
            return loc[0]
    except Exception as e:
        log("Fallback local (comandos) falhou: %s" % e)
    if CFG.get("local_llm_enabled", True):
        try:
            ans = local_llm_answer(command)
            if ans:
                log("Fallback: resposta pela IA local")
                return ans
        except Exception as e:
            log("IA local indisponivel no fallback (%s)" % e)
    if saw_fail and (non_quota_fail or not saw_quota):
        return "Desculpe, chefe, não consegui processar isso agora."
    return "Estou sem crédito nos modelos grátis do OpenCode/NVIDIA e a IA local não respondeu, chefe."


_OC_FAIL = object()


def _oc_model_skips_screen(model):
    m = (model or "").strip().lower()
    prefixes = CFG.get("opencode_screen_skip_prefixes")
    if prefixes is None:
        prefixes = ["nim/"]
    return any(m.startswith(str(p).strip().lower()) for p in prefixes if str(p).strip())


def _run_opencode_model(command, model, retry=True, standalone=False):
    global _oc_proc, _oc_cancel_flag
    st = load_state()
    today = datetime.date.today().isoformat()
    bucket = _oc_session_bucket(model)
    # modo quente (padrao): usa o servico de fundo do OpenCode em vez de subir um servidor
    # privado a cada chamada (~2-3,5 s mais rapido). Em falha de conexao, repete com --standalone.
    use_warm = bool(CFG.get("opencode_warm_service", True)) and not standalone
    cmd = [OPENCODE, "run"]
    if not use_warm:
        cmd.append("--standalone")
    cmd += ["--auto", "--agent", "jarvis", "--format", "json", "--title", "Jarvis (voz)"]
    if model:
        cmd += ["--model", model]
    idle_reset = float(CFG.get("session_idle_reset_minutes", 45)) * 60.0
    sess = _oc_session_entry(st, bucket)
    last_used = float(sess.get("last_used") or time.time())
    if (sess.get("session_id") and sess.get("session_date") == today
            and (idle_reset <= 0 or time.time() - last_used <= idle_reset)):
        cmd += ["--session", sess["session_id"]]
    now = datetime.datetime.now()
    msg = ("[Mensagem recebida por voz em %s, %s. Pode haver erros de transcrição; use o contexto.] %s"
           % (now.strftime("%d/%m/%Y %H:%M"), date_text(now), command))
    _ctx_block = ""
    try:
        _ctx_block = _context_block_for_opencode()
    except Exception as e:
        debug("contexto recente invalido (OpenCode): %s" % e)
    if _ctx_block:
        # o contexto compartilhado vai junto em TODA chamada: cobre sessao nova, troca de modelo/bucket
        # e falas que foram respondidas por atalho local, sem depender do historico interno do OpenCode
        msg = _ctx_block + "\n" + msg
    if CFG.get("opencode_screen", False) and not _oc_model_skips_screen(model):
        try:
            import pc_control as pc
            shot = pc.take_screenshot(os.path.join(TMP, "tela_atual.png"), max_width=int(CFG.get("opencode_screen_width", 1280)))
            cmd += ["--file", shot]
        except Exception as e:
            log("Captura da tela falhou: %s" % e)
    cmd.append(msg)
    debug("opencode cmd: %s" % " ".join(cmd[:-1]))
    t0 = time.time()
    if _CANCEL_TASK_FLAG or _oc_cancel_flag:
        return "Tarefa cancelada, chefe."
    p = None
    out = ""
    err = ""
    try:
        p = subprocess.Popen(cmd, cwd=OPENCODE_CWD, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", errors="replace",
                             creationflags=subprocess.CREATE_NO_WINDOW)
        with _oc_lock:
            _oc_proc = p
        # sem limite de tempo por padrao: tarefas grandes so param quando o chefe mandar
        oc_timeout = float(CFG.get("opencode_timeout", 0) or 0)
        if oc_timeout > 0:
            try:
                out, err = p.communicate(timeout=oc_timeout)
            except subprocess.TimeoutExpired:
                _kill_tree(p.pid)
                try:
                    p.kill()
                except Exception:
                    pass
                try:
                    out, err = p.communicate(timeout=5)
                except Exception:
                    out, err = "", ""
                reset_session(bucket)
                log("OpenCode timeout (configurado: %ss)" % oc_timeout)
                return "Desculpe, chefe, isso demorou demais e eu cancelei."
        else:
            out, err = p.communicate()
    except Exception as e:
        log("OpenCode erro ao executar: %s" % e)
        if p is not None and p.poll() is None:
            _kill_tree(p.pid)
        reset_session(bucket)
        return "Desculpe, chefe, tive um problema ao rodar o assistente."
    finally:
        with _oc_lock:
            if _oc_proc is p:
                _oc_proc = None
    if _CANCEL_TASK_FLAG or _oc_cancel_flag:
        log("OpenCode cancelado")
        if p is not None and p.poll() is None:
            _kill_tree(p.pid)
        reset_session(bucket)
        return "Tarefa cancelada, chefe."
    out = out or ""
    err = err or ""
    low_io = (out + " " + err).lower()
    if use_warm and ("could not reach server" in low_io or ("econnrefused" in low_io and "server" in low_io)):
        # servico de fundo fora do ar (ex.: depois do modo gamer): nao mexe na sessao salva,
        # so repete com servidor privado e tenta subir o servico de novo para a proxima chamada
        log("OpenCode: servico de fundo indisponivel; repetindo com servidor privado (--standalone)")
        _oc_service_start_async()
        return _run_opencode_model(command, model, retry=retry, standalone=True)
    session_id = None
    texts = []
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if ev.get("sessionID"):
            session_id = ev["sessionID"]
        if ev.get("type") == "text":
            part = ev.get("part") or {}
            if part.get("type") == "text" and part.get("text"):
                texts.append(part["text"].strip())
    text = " ".join(t for t in texts if t).strip()
    elapsed = time.time() - t0
    if not text:
        reset_session(bucket)
        tail = (err or out)[-500:]
        log("OpenCode sem texto (modelo=%s, rc=%s, %.1fs): %s" % (model, p.returncode if p else "?", elapsed, tail.replace("\n", " ")))
        low = (err + " " + out).lower()
        # imagem enviada a provedor sem visao (ex.: NIM 503 na triagem): limpa a sessao do provedor
        if "content safety screening" in low:
            reset_session(bucket)
            return _OC_FAIL
        # sessao invalida? tentar de novo com sessao nova
        if retry and ("session" in err.lower() or "not found" in err.lower()):
            reset_session(bucket)
            return _run_opencode_model(command, model, retry=False, standalone=standalone)
        if is_quota_text(low):
            return _OC_QUOTA
        return _OC_FAIL
    if session_id:
        _oc_save_session(st, bucket, session_id, today)
    log("OpenCode ok em %.1fs (modelo=%s, session=%s)" % (elapsed, model, session_id))
    debug("OpenCode texto: %r" % text)
    return text


# ----------------------------------------------------------------------------
# Audio: decode / deteccao / modelos
# ----------------------------------------------------------------------------
def decode16k(path):
    import av
    import numpy as np
    out = []
    with av.open(path) as container:
        stream = container.streams.audio[0]
        res = av.AudioResampler(format="s16", layout="mono", rate=SR)
        for frame in container.decode(stream):
            for f in res.resample(frame):
                out.append(f.to_ndarray().reshape(-1))
        for f in res.resample(None):
            out.append(f.to_ndarray().reshape(-1))
    return np.concatenate(out).astype(np.int16) if out else np.zeros(0, dtype=np.int16)


def has_wake(text):
    return has_wake_leading(text)


def wake_candidate(text):
    """Triagem barata (modelo base) para chamar a confirmacao com o modelo small."""
    n = normalize(text)
    words = n.split()
    head = words[:8]
    for w in head:
        if is_wake_word(w):
            return True
        if len(w) >= 4 and w[:3] in ("jar", "jer", "jav", "jha", "cha", "xar", "alv", "arv", "gar", "ger", "gra", "gab", "jab", "car", "kar"):
            return True
        if w in ("avise", "avisa", "revisa", "revisar", "revisou", "revise"):
            return True
    joined = " ".join(head)
    if re.search(r"\b(ja|hoje|oi|ei|hey|ah)\s+(avise|revis|arvis|alviz|a vis|vis|wis|jarvis|jervis|charvis)\b", joined):
        return True
    return False


def _setup_cuda_dlls():
    """Adiciona as DLLs do CUDA (cublas/cudnn) instaladas via pip ao PATH do processo."""
    base = os.path.join(sys.prefix, "Lib", "site-packages", "nvidia")
    if not os.path.isdir(base):
        return False
    found = False
    for sub in ("cublas", "cudnn", "cuda_nvrtc"):
        p = os.path.join(base, sub, "bin")
        if os.path.isdir(p):
            found = True
            if p not in os.environ.get("PATH", ""):
                os.environ["PATH"] = p + os.pathsep + os.environ.get("PATH", "")
            try:
                os.add_dll_directory(p)
            except Exception:
                pass
    return found


class _Denoiser:
    """Reducao de ruido em tempo real (so numpy): corta chiado/ruido constante do microfone SEM depender
    da supressao de ruido do Windows (que exige falar alto). Subtracao espectral suave e conservadora:
    estima o ruido de fundo por frequencia, atenua so o que esta no nivel do ruido e preserva a voz."""
    N = 512
    HOP = 256

    def __init__(self, np, reduction_db=12.0, hp_hz=70.0, sr=16000):
        self.np = np
        self.gmin = 10.0 ** (-abs(float(reduction_db)) / 20.0)
        self.win = np.sqrt(np.hanning(self.N + 1)[:-1]).astype(np.float32)   # sqrt-Hann: soma perfeita com 50% de sobreposicao
        self.nb = self.N // 2 + 1
        self.hp_bins = int(max(0, hp_hz) * self.N / float(sr))
        self.inbuf = np.zeros(0, dtype=np.float32)
        self.ola = np.zeros(self.N, dtype=np.float32)
        self.outq = np.zeros(0, dtype=np.float32)
        self.P = None        # potencia suavizada
        self.Nz = None       # estimativa do ruido
        self.G = np.ones(self.nb, dtype=np.float32)
        self.frames = 0

    def process(self, x):
        """x: float32 (amostras int16). Retorna float32 do mesmo tamanho (atraso de ~16 ms)."""
        np = self.np
        n = len(x)
        self.inbuf = np.concatenate([self.inbuf, x.astype(np.float32)])
        out_chunks = []
        while len(self.inbuf) >= self.N:
            fr = self.inbuf[:self.N] * self.win
            self.inbuf = self.inbuf[self.HOP:]
            X = np.fft.rfft(fr)
            pw = (X.real * X.real + X.imag * X.imag).astype(np.float32)
            if self.P is None:
                self.P = pw.copy()
                self.Nz = pw.copy()
            else:
                self.P = 0.8 * self.P + 0.2 * pw
                # ruido: desce rapido quando a potencia cai; sobe devagar (voz nao vira "ruido")
                down = self.P < self.Nz
                self.Nz = np.where(down, 0.9 * self.Nz + 0.1 * self.P, self.Nz * 1.0008)
                self.Nz = np.minimum(self.Nz, self.P * 4.0 + 1.0)
            self.frames += 1
            if self.frames < 12:
                g_t = np.ones(self.nb, dtype=np.float32)   # primeiros ~0,2 s: aprende o ruido sem cortar
            else:
                snr = self.P / (self.Nz * 3.0 + 1e-3)          # 3.0 = margem de sobresubtracao
                g_t = np.clip(1.0 - 1.0 / np.maximum(snr, 1e-3), self.gmin, 1.0)
                g_t = np.maximum(g_t, self.gmin).astype(np.float32)
                # suaviza entre frequencias vizinhas (menos "ruido musical")
                g_t = np.convolve(np.pad(g_t, 1, mode="edge"), np.array([0.25, 0.5, 0.25], dtype=np.float32), mode="valid")
            # ataque rapido (abre logo ao falar), release lento
            up = g_t > self.G
            self.G = np.where(up, 0.2 * self.G + 0.8 * g_t, 0.75 * self.G + 0.25 * g_t).astype(np.float32)
            G = self.G.copy()
            if self.hp_bins > 0:
                G[:self.hp_bins] = 0.0
            y = np.fft.irfft(X * G, self.N).astype(np.float32) * self.win
            self.ola += y
            out_chunks.append(self.ola[:self.HOP].copy())
            self.ola = np.concatenate([self.ola[self.HOP:], np.zeros(self.HOP, dtype=np.float32)])
        if out_chunks:
            self.outq = np.concatenate([self.outq] + out_chunks)
        if len(self.outq) >= n:
            res = self.outq[:n]
            self.outq = self.outq[n:]
        else:
            res = np.concatenate([np.zeros(n - len(self.outq), dtype=np.float32), self.outq])
            self.outq = np.zeros(0, dtype=np.float32)
        return res


class Engine:
    def __init__(self):
        import numpy as np
        self.np = np
        log("Carregando modelos de voz...")
        t0 = time.time()
        from openwakeword.model import Model as WakeModel
        self.wake = WakeModel(wakeword_models=[WAKE_WORD_MODEL], inference_framework="onnx")
        from faster_whisper import WhisperModel
        import onnxruntime as ort
        ort.set_default_logger_severity(3)
        import openwakeword as _oww
        self.vad_path = os.path.join(os.path.dirname(_oww.__file__), "resources", "models", "silero_vad.onnx")
        self.vad_sess = ort.InferenceSession(self.vad_path, providers=["CPUExecutionProvider"])
        self._vad_reset()
        threads = int(CFG.get("whisper_threads", 8))
        self._small_lock = threading.Lock()
        self.whisper_gpu = False
        self.base = None
        self.small = None
        self.cmd_model = None
        self._cmd_lock = threading.Lock()
        self._cmd_failed = False
        # GPU (CUDA): muito mais rapida que a CPU; cai para CPU sozinho se nao der
        wanted = str(CFG.get("whisper_device", "auto")).lower()
        use_gpu = False
        if wanted != "cpu":
            try:
                _setup_cuda_dlls()
                import ctranslate2
                use_gpu = ctranslate2.get_cuda_device_count() > 0
            except Exception as e:
                debug("CUDA nao disponivel: %s" % e)
        if use_gpu:
            try:
                t1 = time.time()
                self.small = WhisperModel(CFG.get("whisper_small", "small"), device="cuda", compute_type="float16",
                                          download_root=MODELS, cpu_threads=threads, num_workers=1)
                # aquecimento: carrega os kernels CUDA para a primeira ativacao ja ser rapida
                try:
                    self.transcribe(np.zeros(SR // 2, dtype=np.int16), self.small, beam=1)
                except Exception:
                    pass
                self.whisper_gpu = True
                log("Whisper %s na GPU (CUDA float16) em %.1fs" % (CFG.get("whisper_small", "small"), time.time() - t1))
            except Exception as e:
                log("Falha ao iniciar Whisper na GPU (%s); usando CPU" % e)
                self.small = None
        if self.small is None:
            self.base = WhisperModel(CFG.get("whisper_wake", "base"), device="cpu", compute_type="int8",
                                     download_root=MODELS, cpu_threads=threads, num_workers=1)
            cpu_model = CFG.get("whisper_cpu_model", "small") or "small"
            self.small = WhisperModel(cpu_model, device="cpu", compute_type="int8",
                                      download_root=MODELS, cpu_threads=threads, num_workers=1)
        from concurrent.futures import ThreadPoolExecutor
        self._wake_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wake")
        self._ka_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="keepalive")
        self._wake_q = queue.Queue()
        self._wake_busy = False
        self._wake_busy_since = 0.0
        self._wake_ignore_before = 0.0
        self.follow_until = 0.0
        self._follow_logged_until = 0.0
        self.follow_turns = 0
        self.job = None
        self.queued_command = None
        self.pending_confirm = None
        self._last_cmd_sig = ""
        self._last_cmd_t = 0.0
        self._stt_fail = 0
        self._ka_t = time.time()
        self._status_t = time.time()
        self._nf = 6.0
        self._agc_peak = 0.0
        self._dn = None
        self._agc_gain = 1.0
        self._agc_log_t = 0.0
        self._last_rms = 0
        self._rec_stats = {}
        self._init_audio()
        log("Modelos carregados em %.1fs" % (time.time() - t0))

    def _init_audio(self):
        import sounddevice as sd
        self.sd = sd
        self.q = queue.Queue(maxsize=4000)
        self.ring = deque(maxlen=70)  # ~5.6s de frames de 80ms
        self.stream = None
        self._dev_name = None
        self._last_frame = time.time()
        self._last_nonzero = time.time()
        self._health_t = 0.0
        self._reopen_t = 0.0
        self._opened_t = time.time()
        self._frozen_sig = None
        self._frozen_since = 0.0

    def _callback(self, indata, frames, time_info, status):
        _t = time.time()
        self._last_frame = _t
        try:
            # buffer congelado (driver dormiu e devolve sempre o mesmo quadro)
            sig = indata.tobytes()
            if sig != self._frozen_sig:
                self._frozen_sig = sig
                self._frozen_since = _t
        except Exception:
            pass
        if _t < _MUTE_UNTIL:
            return
        if status:
            debug("audio status: %s" % status)
        try:
            out = self._agc(self._denoise(indata))
            try:
                # "vivo" = nivel acima do ruido de dither (rms 0/1), ja com o ganho automatico
                arr = self.np.frombuffer(out, dtype=self.np.int16)
                r = float(self.np.sqrt(self.np.mean(arr.astype(self.np.float32) ** 2))) if len(arr) else 0.0
                if r >= float(CFG.get("mic_dead_rms", 2.0)):
                    self._last_nonzero = _t
            except Exception:
                pass
            self.q.put_nowait(out)
        except queue.Full:
            pass

    def _denoise(self, indata):
        """Reducao de ruido por software (mic_denoise). Se der qualquer erro, passa o audio sem mexer."""
        if not CFG.get("mic_denoise", True):
            return indata
        try:
            np = self.np
            if self._dn is None:
                self._dn = _Denoiser(np, float(CFG.get("mic_denoise_db", 12)), float(CFG.get("mic_highpass_hz", 70)))
            a = indata.reshape(-1).astype(np.float32)
            y = self._dn.process(a)
            return np.clip(y, -32768, 32767).astype(np.int16).reshape(-1, 1)
        except Exception as e:
            if not getattr(self, "_dn_err", False):
                self._dn_err = True
                log("aviso: reducao de ruido desligada por erro: %s" % e)
            self._dn = None
            CFG["mic_denoise"] = False
            return indata

    def _agc(self, indata):
        """Ganho automatico: microfone fraco/ruim chega com volume util para o detector de voz,
        a palavra de ativacao e a gravacao. Sobe devagar, desce na hora."""
        if not CFG.get("mic_agc", True):
            return bytes(indata)
        try:
            np = self.np
            a = indata.reshape(-1).astype(np.float32)
            r = float(np.sqrt(np.mean(a * a))) if len(a) else 0.0
            floor = float(CFG.get("mic_agc_floor", 150))
            target = float(CFG.get("mic_agc_target", 1500))
            gmax = float(CFG.get("mic_agc_max_gain", 10))
            # pico recente (meia-vida ~15 s), nunca abaixo do piso: silencio nao vira ganho enorme
            self._agc_peak = max(r, self._agc_peak * 0.994, floor)
            g_t = min(gmax, max(1.0, target / self._agc_peak))
            if g_t < self._agc_gain:
                self._agc_gain = g_t
            else:
                self._agc_gain += (g_t - self._agc_gain) * 0.02
            g = self._agc_gain
            if g < 1.05:
                return bytes(indata)
            return (a * g).clip(-32768, 32767).astype(np.int16).tobytes()
        except Exception:
            return bytes(indata)

    def start_stream(self):
        dev = CFG.get("input_device", None)
        if isinstance(dev, str):
            # permite escolher pelo nome (trecho do nome) em vez do indice
            names = [(i, d["name"]) for i, d in enumerate(self.sd.query_devices()) if d["max_input_channels"] > 0]
            match = [i for i, n in names if dev.lower() in n.lower()]
            if match:
                dev = match[0]
            else:
                log("AVISO: microfone %r nao encontrado; usando o padrao do Windows" % dev)
                dev = None
        saved = getattr(self, "_dev_name", None)
        if saved:
            # reabertura: o indice pode ter mudado (Windows reordena); acha o mesmo microfone pelo nome
            try:
                cur = None
                if isinstance(dev, int):
                    try:
                        cur = self.sd.query_devices(dev)["name"]
                    except Exception:
                        cur = None
                if cur != saved:
                    cands = [i for i, d in enumerate(self.sd.query_devices())
                             if d["max_input_channels"] > 0 and d["name"] == saved]
                    if cands:
                        log("Microfone %r agora esta no indice %d (antes: %r)" % (saved, cands[0], dev))
                        dev = cands[0]
            except Exception as e:
                debug("busca do microfone por nome falhou: %s" % e)
        try:
            self.stream = self.sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=BLOCK,
                                              device=dev, callback=self._callback)
            self.stream.start()
            name = self.sd.query_devices(dev if dev is not None else self.sd.default.device[0])["name"]
            self._dev_name = name
            self._last_frame = time.time()
            self._last_nonzero = time.time()
            self._opened_t = time.time()
            self._frozen_sig = None
            self._frozen_since = 0.0
            log("Microfone ativo: %s" % name)
        except Exception as e:
            log("ERRO ao abrir microfone (device=%r): %s" % (dev, e))
            raise

    def reopen_stream(self, reason):
        """Fecha e abre o microfone de novo (driver dormindo, dispositivo trocado, fone reconectado)."""
        log("Microfone: %s; reabrindo" % reason)
        self.close_stream()
        try:  # atualiza a lista de dispositivos do PortAudio (indices podem ter mudado)
            self.sd._terminate()
            self.sd._initialize()
        except Exception as e:
            debug("reinicio do PortAudio falhou: %s" % e)
        time.sleep(0.3)
        for attempt in range(3):
            try:
                self.start_stream()
                self.flush_audio()
                log("Microfone reaberto com sucesso")
                return True
            except Exception as e:
                log("Falha ao reabrir o microfone (tentativa %d): %s" % (attempt + 1, e))
                time.sleep(1.0)
        return False

    def _mic_health(self):
        """Confere se o microfone ainda entrega audio. Sem isso, o Jarvis fica surdo sem avisar."""
        if self.stream is None:
            return
        now = time.time()
        if now - self._health_t < 1.0:
            return
        self._health_t = now
        if now - self._reopen_t < 8.0:
            return
        stall = float(CFG.get("mic_stall_seconds", 3.0))
        dead = float(CFG.get("mic_dead_seconds", 20.0))
        frozen = float(CFG.get("mic_frozen_seconds", 8.0))
        recycle_min = float(CFG.get("mic_recycle_minutes", 10))
        reason = None
        if now - self._last_frame > stall:
            reason = "sem audio ha %.0fs" % (now - self._last_frame)
        elif dead > 0 and now - self._last_nonzero > dead and now > _MUTE_UNTIL + 1.0:
            reason = "audio quase zerado ha %.0fs (rms abaixo de %s)" % (
                now - self._last_nonzero, CFG.get("mic_dead_rms", 2.0))
        elif frozen > 0 and self._frozen_since and now - self._frozen_since > frozen:
            reason = "audio congelado ha %.0fs" % (now - self._frozen_since)
        elif not getattr(self.stream, "active", True):
            reason = "stream parado"
        elif (recycle_min > 0 and self._opened_t
              and now - self._opened_t > recycle_min * 60.0
              and now > _MUTE_UNTIL + 1.0
              and now > getattr(self, "follow_until", 0.0) + 1.0):
            # preventiva: depois de muito tempo parado o driver costuma dormir; reabre antes de falhar
            reason = "reciclagem preventiva (%.0f min aberto)" % (recycle_min)
        if reason:
            self._reopen_t = now
            self.reopen_stream(reason)
            self._reopen_t = time.time()

    def close_stream(self):
        try:
            if self.stream:
                self.stream.stop()
                self.stream.close()
        except Exception:
            pass
        self.stream = None

    def flush_audio(self):
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        self.ring.clear()
        try:
            self.wake.reset()
        except Exception:
            pass
        try:
            self._vad_reset()
        except Exception:
            pass

    def _vad_reset(self):
        self._vad_ctx = self.np.zeros(64, dtype=self.np.float32)
        self._vad_h = self.np.zeros((2, 1, 64), dtype=self.np.float32)
        self._vad_c = self.np.zeros((2, 1, 64), dtype=self.np.float32)
        self._vad_buf = self.np.zeros(0, dtype=self.np.float32)
        self._vad_last = 0.0

    def _vad_probs(self, arr):
        """Roda o Silero VAD (streaming, janelas de 512 amostras) e retorna a maior prob do frame."""
        x = arr.astype(self.np.float32) / 32768.0
        self._vad_buf = self.np.concatenate([self._vad_buf, x])
        best = 0.0
        while len(self._vad_buf) >= 512:
            ch = self._vad_buf[:512]
            self._vad_buf = self._vad_buf[512:]
            inp = self.np.concatenate([self._vad_ctx, ch])[None, :].astype(self.np.float32)
            out, self._vad_h, self._vad_c = self.vad_sess.run(
                None, {"input": inp, "sr": self.np.array(SR, dtype=self.np.int64),
                       "h": self._vad_h, "c": self._vad_c})
            best = max(best, float(out[0][0]))
            self._vad_ctx = ch[-64:].copy()
        if best == 0.0:
            return self._vad_last
        self._vad_last = best
        return best

    def frame_speech(self, arr):
        r = self.rms(arr)
        # longe do microfone a voz chega bem baixa: aceita a partir de 28 e amplifica para o VAD
        if r < int(CFG.get("min_rms", 28)):
            return False
        try:
            # fala baixa/distante: amplifica so para o VAD (o audio original segue para o Whisper)
            if r < 360:
                gain = min(6.0, 360.0 / max(r, 1))
                boosted = (arr.astype(self.np.float32) * gain).clip(-32767, 32767).astype(self.np.int16)
            else:
                boosted = arr
            return self._vad_probs(boosted) >= float(CFG.get("vad_threshold", 0.5))
        except Exception as e:
            debug("vad erro: %s" % e)
            return False

    def rms(self, arr):
        return int(self.np.sqrt(self.np.mean(arr.astype(self.np.float32) ** 2)))

    def _get_cmd_model(self):
        """Modelo mais preciso para COMANDOS (phone/PC): Whisper large-v3 int8_float16, carregado sob demanda.
        O turbo (self.small) continua no wake word e na escuta continua. Se falhar, usa o turbo."""
        name = str(CFG.get("whisper_cmd_model") or "").strip()
        if not name or getattr(self, "_cmd_failed", False):
            return None
        if getattr(self, "cmd_model", None) is not None:
            return self.cmd_model
        with self._cmd_lock:
            if self.cmd_model is not None:
                return self.cmd_model
            try:
                path = name if (os.path.isabs(name) or os.path.exists(name)) else os.path.join(BASE, name)
                if not os.path.exists(path):
                    path = name  # deixa o huggingface baixar pelo nome (se tiver internet)
                gpu = bool(getattr(self, "whisper_gpu", False))
                ct = str(CFG.get("whisper_cmd_compute", "int8_float16")) if gpu else "int8"
                from faster_whisper import WhisperModel as _WM
                t0 = time.time()
                self.cmd_model = _WM(path, device="cuda" if gpu else "cpu", compute_type=ct,
                                     cpu_threads=int(CFG.get("whisper_threads", 8)))
                log("Whisper de comandos (%s, %s) carregado em %.1fs" % (os.path.basename(str(path).rstrip("\\/")), ct, time.time() - t0))
            except Exception as e:
                self._cmd_failed = True
                log("Whisper de comandos falhou (%s); usando o turbo" % str(e)[:160])
                return None
        return self.cmd_model

    def transcribe(self, audio_i16, model, beam=1, prompt=None, hotwords=None, strict=False):
        if getattr(self, "whisper_gpu", False):
            beam = max(int(beam), int(CFG.get("whisper_beam_gpu", 3)))  # beam maior = transcreve melhor
        a = audio_i16.astype(self.np.float32) / 32768.0
        # fala baixa/distante: normaliza o volume antes de mandar pro Whisper
        if len(a):
            peak = float(self.np.max(self.np.abs(a)))
            if 0.0 < peak < 0.25:
                # voz distante pode chegar muito baixa: normaliza com folga (ate 10x)
                a = a * min(10.0, 0.6 / peak)
        if prompt is None:
            prompt = CFG.get("whisper_prompt") or None
        def _run():
            kw = dict(language=CFG.get("language", "pt"), beam_size=beam,
                      vad_filter=True, condition_on_previous_text=False,
                      without_timestamps=True, temperature=0.0,
                      initial_prompt=(prompt or None))
            if hotwords:
                kw["hotwords"] = hotwords
            try:
                segs, info = model.transcribe(a, **kw)
            except TypeError:
                kw.pop("hotwords", None)
                segs, info = model.transcribe(a, **kw)
            if not strict:
                return " ".join(s.text.strip() for s in segs).strip()
            # strict: descarta trechos com cara de alucinacao (Whisper inventando frase em cima de ruido/silencio)
            cand = []
            for sg in segs:
                try:
                    txt = (sg.text or "").strip()
                    lp = float(getattr(sg, "avg_logprob", 0.0))
                    nsp = float(getattr(sg, "no_speech_prob", 0.0))
                    cr = float(getattr(sg, "compression_ratio", 0.0))
                except Exception:
                    continue
                if not txt or not re.search(r"[A-Za-zÀ-ÿ0-9]", txt):
                    continue  # so pontuacao (". . .") = ruido
                if nsp > 0.55 or cr > 2.4:
                    continue
                cand.append((txt, lp))
            kept = []
            for i, (txt, lp) in enumerate(cand):
                # "Obrigado."/"Amem."/"Cade?" curto no fim = alucinacao classica em cima do silencio depois da fala
                if i > 0 and len(txt) <= 14 and len(cand) > 1 and lp < -0.8:
                    continue
                if lp < -0.95:
                    continue
                kept.append(txt)
            if not kept and cand:
                # nada passou no corte normal: aceita o melhor trecho se ainda for razoavel (comando curto em audio ruim)
                best = max(cand, key=lambda kv: kv[1])
                core = re.sub(r"[^A-Za-zÀ-ÿ0-9 ]", "", best[0]).strip()
                if best[1] >= -1.10 and len(core) >= 3:
                    kept = [best[0]]
            out = " ".join(kept).strip()
            return out if re.search(r"[A-Za-zÀ-ÿ0-9]", out) else ""
        if model is self.small or (getattr(self, "cmd_model", None) is not None and model is self.cmd_model):
            with self._small_lock:
                return _run()
        return _run()

    def record_command(self, wait_start=7.0, silence_end=None, max_total=20.0):
        """Grava o comando apos o beep usando VAD. Retorna int16 ou None.

        Reserva por energia: se o microfone chega baixo (ganho automatico do Windows depois de
        ficar parado), o VAD pode nunca disparar; 3 blocos seguidos acima do ruido contam como fala."""
        if silence_end is None:
            silence_end = float(CFG.get("silence_end_seconds", 1.0))
        frames = []
        t_begin = time.time()
        started = False
        last_speech = None
        max_r = 0
        e_run = 0
        e_min = max(int(CFG.get("record_energy_rms", 9)), int(2.0 * self._nf))
        sp_peak = 0.0
        rel = float(CFG.get("record_end_relative", 0.20))
        # "voz de verdade" = algum bloco claramente acima do ruido de fundo; sem isso o que o VAD
        # achou foi so o chiado do microfone
        strong_thr = float(CFG.get("record_noise_ratio", 2.0)) * max(float(self._nf), 1.0)
        strong = False
        t_started = None
        while True:
            if _STOP_LISTENING.is_set():
                debug("record: cancelado pelo botao PARAR")
                return None
            now = time.time()
            try:
                raw = self.q.get(timeout=0.25)
            except queue.Empty:
                raw = None
            if raw is not None:
                arr = self.np.frombuffer(raw, dtype=self.np.int16)
                frames.append(arr.copy())
                r = self.rms(arr)
                max_r = max(max_r, r)
                # nivel do microfone para o equalizador da barrinha discreta de escuta
                try:
                    ov_send({"t": "lvl", "w": "user", "v": min(1.0, (r / 900.0) ** 0.5)})
                except Exception:
                    pass
                sp = self.frame_speech(arr)
                if sp:
                    e_run = 3
                elif CFG.get("record_energy_fallback", True) and r >= e_min:
                    e_run += 1
                    sp = e_run >= 3
                else:
                    e_run = 0
                if sp and started and sp_peak > 0 and r < max(e_min, rel * sp_peak):
                    # ruido do microfone que o VAD/energia confundem com fala: depois que a voz comecou,
                    # so conta como fala o que e forte perto do nivel da propria voz
                    sp = False
                if r >= strong_thr:
                    strong = True
                if sp:
                    if not started:
                        t_started = now
                    started = True
                    last_speech = now
                    sp_peak = max(sp_peak * 0.995, float(r))
                if DEBUG:
                    debug("rec rms=%d speech=%s started=%s" % (r, sp, started))
            if not started and now - t_begin > wait_start:
                self._rec_stats = {"max_r": max_r, "frames": len(frames)}
                log("record: nenhuma fala detectada em %.0fs (rms max=%d, limite de energia=%d, blocos=%d, ruido=%.1f)"
                    % (wait_start, max_r, e_min, len(frames), self._nf))
                return None
            if (started and not strong and t_started is not None
                    and now - t_started > float(CFG.get("record_noise_only_seconds", 2.5))):
                self._rec_stats = {"max_r": max_r, "frames": len(frames), "noise_only": True}
                log("record: so ruido do microfone (rms max=%d, limite de voz=%d, ruido=%.1f); ignorando"
                    % (max_r, strong_thr, self._nf))
                return None
            if started and last_speech is not None and now - last_speech > silence_end:
                break
            if now - t_begin > max_total:
                break
        self._rec_stats = {"max_r": max_r, "frames": len(frames)}
        if not frames:
            return None
        if started and not strong:
            self._rec_stats["noise_only"] = True
            log("record: so ruido do microfone (rms max=%d, limite de voz=%d, ruido=%.1f); ignorando"
                % (max_r, strong_thr, self._nf))
            return None
        return self.np.concatenate(frames)

    def drain_seconds(self, sec):
        end = time.time() + sec
        while time.time() < end:
            try:
                self.q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                pass

    def handle_transcript(self, text, source="microfone"):
        """Processa a fala transcrita. Retorna 'exit' se deve encerrar."""
        command = apply_aliases(_strip_interjections(strip_wake_phrase(text)))
        # correcao ("nao, eu quero que voce abra X"): vale o pedido, nao a negacao
        command = re.sub(r"^\s*(não|nao)[,\s]+(não[,\s]+)?(eu quero (que )?(você|voce)\s+|eu quero\s+)?", "", command or "", flags=re.I).strip() or command
        if not command:
            log("DESCARTADO: comando vazio (texto=%r)" % (text,))
            return None
        _take_local_info()  # nao deixa sobra de um pedido anterior
        if source == "microfone":
            _sig = normalize(command)
            _tnow = time.time()
            if (len(_sig) >= 8 and _sig == self._last_cmd_sig
                    and _tnow - self._last_cmd_t < float(CFG.get("dup_command_seconds", 2.0))):
                log("DESCARTADO: fala duplicada (%s)" % command)
                return None
            self._last_cmd_sig = _sig
            self._last_cmd_t = _tnow
            log("USUÁRIO (voz): %s" % command)
            ov_cap("user", command)
            ov_state("thinking")
        now = datetime.datetime.now()
        follow = float(CFG.get("followup_seconds", 9))
        confirmed = False
        route_act = None
        route_attempted = False
        n_cmd = normalize(command)
        if re.search(r"\bmodo gamer\b", n_cmd):
            speak("Modo gamer ativado, chefe! Liberando a placa de vídeo. Quando quiser voltar, abra o start_jarvis.bat.")
            try:
                # marca pausa manual: o supervisor (que nao e morto pelo script) nao deve reiniciar o Jarvis
                os.makedirs(TMP, exist_ok=True)
                with open(GAME_MANUAL_FLAG, "w", encoding="utf-8") as f:
                    f.write(str(time.time()))
            except Exception as e:
                log("Modo gamer: falha ao gravar pausa manual: %s" % e)
            try:
                subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                os.path.join(BASE, "modo_gamer.ps1")], cwd=BASE,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception as e:
                log("Modo gamer: falha ao liberar VRAM: %s" % e)
            try:
                # o modelo local (Ollama) e outro processo: ficaria na GPU mesmo depois de o Jarvis fechar
                import vram_release
                gone = vram_release.ollama_unload(log)
                if gone:
                    log("Modo gamer: Ollama descarregado (%s)" % ", ".join(gone))
            except Exception as e:
                log("Modo gamer: falha ao descarregar o Ollama: %s" % e)
            ov_send({"t": "quit"})
            return "exit"
        am = _agent_mode_command(n_cmd)
        if am == "on":
            if _AGENT_MODE_ACTIVE:
                speak("O modo agente ja esta ativado, chefe. Pode falar.")
                self.follow_until = time.time() + float(CFG.get("agent_followup_seconds", 45))
                return None
            _enter_agent_mode()
            speak("Modo agente ativado, chefe. Tela cheia, foco total em você. Pode perguntar ou pedir qualquer coisa. "
                  "Para voltar ao normal, diga: desativar modo agente.")
            self.follow_until = time.time() + float(CFG.get("agent_followup_seconds", 45))
            return None
        if am == "off":
            if not _AGENT_MODE_ACTIVE:
                speak("O modo agente ja esta desativado, chefe.")
                self.follow_until = 0.0
                return None
            _exit_agent_mode()
            speak("Modo agente desativado, chefe. Voltando ao normal.")
            self.follow_until = 0.0
            return None
        pending = self.pending_confirm if CFG.get("confirm_sensitive", False) else None
        if pending is not None:
            age = time.time() - pending.get("time", 0)
            self.pending_confirm = None
            if age <= 120:
                aff = {"sim", "pode", "pode sim", "confirmo", "confirmado", "manda ver", "vai",
                       "ok", "okay", "beleza", "claro", "autorizo", "faz", "faca", "faz isso",
                       "pode fazer", "sim pode", "com certeza", "positivo", "isso", "isso mesmo"}
                neg = {"nao", "nao pode", "cancela", "cancelar", "deixa", "deixa pra la", "para",
                       "parar", "negativo", "nao quero", "melhor nao", "esquece"}
                if n_cmd in aff or re.match(r"^(sim|pode|confirmo|manda ver|autorizo|beleza|ok|claro|faz|faca|isso)\b", n_cmd):
                    command = pending["command"]
                    n_cmd = normalize(command)
                    confirmed = True
                    if source == "microfone":
                        log("Confirmado: %s" % command)
                        ov_cap("user", command)
                elif n_cmd in neg or re.match(r"^(nao|cancela|para|deixa|esquece)\b", n_cmd):
                    speak(random.choice([
                        "Cancelado, chefe. Não mexi em nada.",
                        "Sem problema, chefe. Deixo quieto.",
                    ]))
                    self.follow_until = time.time() + 5
                    return None
        if _is_cancel_command(n_cmd):
            # cancelamento por voz/chat tem prioridade sobre roteamento e fila: nunca enfileira
            had_job = self.job is not None and not self.job["done"].is_set()
            cancelled = False
            try:
                cancelled = _cancel_current_task("comando de voz" if source == "microfone" else "chat")
            except Exception as e:
                log("Falha ao cancelar tarefa: %s" % e)
            try:
                if self.job is not None:
                    self.job["cancel_requested"] = True
                    self.job["done"].set()
            except Exception:
                pass
            self.queued_command = None
            speak("Cancelado, chefe." if (cancelled or had_job) else "Tarefas canceladas, chefe.")
            if _AGENT_MODE_ACTIVE:
                self.follow_until = time.time() + float(CFG.get("agent_followup_seconds", 45))
            else:
                self.follow_until = 0.0
            return None
        if _AGENT_MODE_ACTIVE:
            # modo agente = foco total no dialogo; mas controles simples do PC (volume, mensagens, horas,
            # abrir/fechar app, musica, tecla, mover monitor, tela cheia, energia) funcionam locais na hora.
            # O resto continua indo para o OpenCode com pesquisa profunda.
            _af_follow = time.time() + float(CFG.get("agent_followup_seconds", 45))
            # no modo agente, ESC e a tecla de sair: "aperta ESC" pelo celular/voz desativa o modo agente
            _af_key = _fast_key_rule(n_cmd)
            if _af_key and _af_key.get("tecla") == "esc":
                _exit_agent_mode()
                speak("Modo agente desativado, chefe. Voltando ao normal.")
                self.follow_until = 0.0
                return None
            _af_ctrl = None
            try:
                _af_ctrl = local_control_only(command, now)
            except Exception as e:
                debug("Modo agente local_control_only: %s" % e)
            if _af_ctrl is not None and _af_ctrl[0] and _af_ctrl[1] == "reset":
                try:
                    clear_context()
                except Exception as e:
                    debug("limpar contexto da conversa falhou (agente): %s" % e)
                reset_session()
                speak(_af_ctrl[0])
                self.follow_until = 0.0
                return None
            if _af_ctrl is not None and _af_ctrl[0] and _af_ctrl[1] in (None, "morning"):
                remember_turn(command, _af_ctrl[0])
                speak(_af_ctrl[0])
                self.follow_until = _af_follow
                return None
            _af_act = (_fast_steam_rule(n_cmd) or _fast_steam_cancel_rule(n_cmd) or _fast_crunchyroll_rule(n_cmd)
                       or _fast_power_rule(n_cmd) or _fast_monitor_rule(n_cmd)
                       or _fast_screen_rule(n_cmd) or _fast_window_rule(n_cmd) or _fast_rule_action(n_cmd)
                       or _fast_media_rule(n_cmd) or _fast_key_rule(n_cmd))
            if _af_act is not None and _is_fast_local_action(_af_act, n_cmd):
                log("Modo agente: acao local %s" % _af_act.get("acao"))
                try:
                    _af_ans = run_local_action(_af_act, command)
                except Exception as e:
                    log("Modo agente: acao local falhou: %s" % e)
                    _af_ans = None
                _af_bad = normalize(_af_ans or "")
                if _af_ans and not _af_bad.startswith(("nao achei", "nao consegui", "desculpe")):
                    remember_turn(command, _af_ans)
                    speak(_af_ans)
                    self.follow_until = _af_follow
                    return None
            return self._agent_submit(command, source, n_cmd)
        # frase com varias missoes: executa cada parte em ordem
        partes = split_compound(command) if (CFG.get("local_llm_enabled", True) and not confirmed and not oc_primary_now()) else []
        if len(partes) > 1:
            respostas = []
            for parte in partes:
                if re.search(r"\b(pesquis|procur|busc)\w*", normalize(parte)):
                    loc_p = local_command(parte, time.time())
                    if loc_p is not None and loc_p[0]:
                        respostas.append(loc_p[0])
                    continue
                try:
                    act_p = llm_route(parte)
                except Exception as e:
                    log("Roteador (parte) falhou: %s" % e)
                    act_p = None
                if act_p and act_p.get("acao") not in (None, "responder", "perguntar"):
                    log("Acao local (parte): %s" % act_p.get("acao"))
                    try:
                        r_p = run_local_action(act_p, parte)
                    except Exception as e:
                        log("Acao local (parte) falhou: %s" % e)
                        r_p = None
                    if r_p:
                        respostas.append(r_p)
            if respostas:
                ans = " ".join(respostas)
                remember_turn(command, ans)
                speak(ans)
                self.follow_until = (time.time() + follow) if asks_question(ans) else 0.0
                return None
        # pedidos de acao: o modelo local entende primeiro; as regras fixas ficam de reserva
        if CFG.get("local_llm_enabled", True) and not confirmed and not oc_primary_now():
            route_attempted = True
            try:
                route_act = llm_route(command)
            except Exception as e:
                log("Roteador (primeiro) falhou: %s" % e)
                route_act = None
            if route_act and route_act.get("acao") not in (None, "responder"):
                log("Acao local (modelo): %s" % route_act.get("acao"))
                try:
                    ans = run_local_action(route_act, command)
                except Exception as e:
                    log("Acao local falhou: %s" % e)
                    ans = None
                if ans:
                    remember_turn(command, ans)
                    speak(ans)
                    self.follow_until = (time.time() + follow) if asks_question(ans) else 0.0
                    return None
        # com o OpenCode como principal, nada e executado localmente antes: so controle puro
        # (sair / resetar / bom dia). O resto vai para o OpenCode uma unica vez.
        if oc_primary_now():
            local = local_control_only(command, now)
        else:
            local = local_command(command, now)
        if local is not None:
            resp, action = local
            linfo = _take_local_info()
            if action == "exit":
                speak(resp)
                if source != "cmd":
                    ov_send({"t": "quit"})
                return "exit"
            if action == "reset":
                try:
                    clear_context()
                except Exception as e:
                    debug("limpar contexto da conversa falhou: %s" % e)
                reset_session()
                speak(resp, info=linfo)
                self.follow_until = 0.0
                return None
            try:
                remember_turn(command, resp)
            except Exception as e:
                debug("guardar contexto (local) falhou: %s" % e)
            speak(resp, info=linfo)
            if action == "morning":
                # o briefing (clima + noticias + fotos/videos) chega em segundo plano; nao bloquear com follow-up
                self.follow_until = 0.0
            else:
                # conversa continua apenas se o Jarvis fez uma pergunta
                self.follow_until = (time.time() + follow) if asks_question(resp) else 0.0
            return None
        # Atalho local rapido mesmo com o OpenCode como principal: musica, abrir/fechar app ou site,
        # volume e midia sao resolvidos pelo roteador local (~1 s) em vez de esperar a nuvem
        # (que pode levar dezenas de segundos). Tarefas complexas continuam indo para o OpenCode.
        _steam_pre = _fast_steam_rule(n_cmd) or _fast_steam_cancel_rule(n_cmd)
        _crunchy_pre = _fast_crunchyroll_rule(n_cmd)
        if (oc_primary_now() and CFG.get("local_actions_when_primary", True) and not confirmed
                and self.job is None and CFG.get("local_llm_enabled", True)
                and (_fast_local_candidate(n_cmd) or _steam_pre is not None or _crunchy_pre is not None)):
            fast_act = (_crunchy_pre or _steam_pre or _fast_power_rule(n_cmd) or _fast_monitor_rule(n_cmd)
                        or _fast_screen_rule(n_cmd) or _fast_window_rule(n_cmd) or _fast_rule_action(n_cmd)
                        or _fast_media_rule(n_cmd) or _fast_key_rule(n_cmd))
            if fast_act is not None:
                log("Atalho local por regra: %s %s" % (fast_act.get("acao"),
                                                       fast_act.get("nome") or fast_act.get("musica") or ""))
            else:
                try:
                    fast_act = llm_route(command)
                except Exception as e:
                    log("Roteador local (atalho) falhou: %s" % e)
            if fast_act and _is_fast_local_action(fast_act, n_cmd):
                log("Acao local rapida: %s" % fast_act.get("acao"))
                try:
                    if (fast_act.get("acao") == "abrir_app"
                            and normalize(fast_act.get("nome") or "") in ("navegador", "navegador web", "browser", "internet")):
                        # "abre o Instagram no navegador": o roteador devolve o app generico "navegador";
                        # se o pedido cita um site conhecido, abre o site direto no navegador.
                        f_ans = _open_local_target(command) or run_local_action(fast_act, command)
                    else:
                        f_ans = run_local_action(fast_act, command)
                except Exception as e:
                    log("Acao local rapida falhou: %s" % e)
                    f_ans = None
                bad = normalize(f_ans or "")
                if f_ans and not bad.startswith(("nao achei", "nao consegui", "desculpe")):
                    remember_turn(command, f_ans)
                    speak(f_ans)
                    self.follow_until = (time.time() + follow) if asks_question(f_ans) else 0.0
                    return None
                log("Acao local rapida sem sucesso (%r); enviando ao OpenCode" % (f_ans,))
        # cerebro local: pergunta repetida/parecida e respondida sem gastar tokens
        if not confirmed and not needs_confirmation(command) and not oc_primary_now():
            entry, score = brain_search(command)
            if entry is not None and entry.get("a"):
                spoken = entry.get("a") or ""
                media = entry.get("media") or []
                log("Cerebro local: resposta reaproveitada (score=%.2f, hits=%d)" % (score, int(entry.get("hits", 0))))
                info = None
                if media or looks_like_info(command):
                    info = {"title": command, "media": media}
                try:
                    remember_turn(command, spoken)
                except Exception as e:
                    debug("guardar contexto (cerebro local) falhou: %s" % e)
                speak(spoken, info=info)
                self.follow_until = (time.time() + follow) if asks_question(spoken) else 0.0
                return None
        if CFG.get("local_llm_enabled", True) and not confirmed and not oc_primary_now() and self.job is None:
            ans = None
            try:
                # Se o roteador ja foi consultado acima, reutiliza o resultado.
                # Evita uma segunda chamada identica ao Ollama em perguntas comuns.
                act = route_act if route_attempted else llm_route(command)
                if act:
                    log("Acao local: %s" % act.get("acao"))
                    ans = run_local_action(act, command)
            except Exception as e:
                log("Roteador local falhou: %s" % e)
                ans = None
            if not ans:
                try:
                    ans = local_llm_answer(command)
                except Exception as e:
                    log("LLM local indisponivel (%s)" % e)
                    ans = None
            if ans:
                remember_turn(command, ans)
                speak(ans)
                self.follow_until = (time.time() + follow) if asks_question(ans) else 0.0
                return None
        if not CFG.get("opencode_enabled", False):
            speak("Não consegui fazer isso agora, chefe. Pode pedir de outro jeito?")
            self.follow_until = (time.time() + follow) if asks_question(ans) else 0.0
            return None
        if self.job is not None and not self.job["done"].is_set():
            log("Tarefa anterior ainda em andamento; nova fala enfileirada: %s" % command)
            self.queued_command = {"command": command, "source": source, "time": time.time()}
            if source == "microfone" and CFG.get("ack_queued", True):
                speak("Anotado, chefe. Faço isso assim que terminar a tarefa anterior.")
            self.follow_until = 0.0
            return None
        if not confirmed and needs_confirmation(command):
            self.pending_confirm = {"command": command, "source": source, "time": time.time()}
            log("Aguardando confirmacao: %s" % command)
            speak("Isso envolve programar ou mexer no sistema, chefe. Confirma?")
            self.follow_until = time.time() + 15
            return None
        global _CANCEL_TASK_FLAG, _oc_cancel_flag
        with _oc_lock:
            _oc_cancel_flag = False
        _CANCEL_TASK_FLAG = False
        job = {
            "command": command,
            "source": source,
            "info_request": looks_like_info(command),
            "done": threading.Event(),
            "result": None,
            "started": time.time(),
            "last_notice": time.time(),
            "ack_spoken": False,
            "cancel_requested": False,
            "chat_id": None,
        }

        def _bg_opencode():
            try:
                job["result"] = run_opencode(command)
            except Exception:
                log("Erro handle_transcript: %s" % traceback.format_exc().replace("\n", " | "))
                job["result"] = "Desculpe, chefe, tive um erro inesperado."
            finally:
                job["done"].set()

        self.job = job
        threading.Thread(target=_bg_opencode, daemon=True, name="opencode-job").start()
        # sem aviso imediato: respostas rapidas chegam direto; o aviso so toca se demorar (>3 s)
        self.follow_until = 0.0
        return None

    def _agent_submit(self, command, source="microfone", n_cmd=""):
        """Modo agente: envia o pedido ao OpenCode com instrucao de pesquisa profunda, sem atalhos locais."""
        if not CFG.get("opencode_enabled", False):
            speak("O OpenCode esta desligado, chefe. Nao consigo fazer a pesquisa profunda do modo agente agora.")
            self.follow_until = time.time() + float(CFG.get("agent_followup_seconds", 45))
            return None
        if self.job is not None and not self.job["done"].is_set():
            log("Tarefa anterior ainda em andamento; nova fala enfileirada: %s" % command)
            self.queued_command = {"command": command, "source": source, "time": time.time()}
            if source == "microfone" and CFG.get("ack_queued", False):
                speak("Anotado, chefe. Faco isso assim que terminar a tarefa anterior.")
            self.follow_until = 0.0
            return None
        global _CANCEL_TASK_FLAG, _oc_cancel_flag
        with _oc_lock:
            _oc_cancel_flag = False
        _CANCEL_TASK_FLAG = False
        deep = _agent_deep_prompt(command)
        job = {
            "command": command,
            "source": source,
            "info_request": True,
            "done": threading.Event(),
            "result": None,
            "started": time.time(),
            "last_notice": time.time(),
            "ack_spoken": False,
            "cancel_requested": False,
            "chat_id": None,
        }

        def _bg():
            try:
                job["result"] = run_opencode(deep)
            except Exception:
                log("Erro handle_transcript: %s" % traceback.format_exc().replace("\n", " | "))
                job["result"] = "Desculpe, chefe, tive um erro inesperado."
            finally:
                job["done"].set()

        self.job = job
        threading.Thread(target=_bg, daemon=True, name="opencode-job").start()
        self.follow_until = 0.0
        return None

    def _drain_chat_requests(self):
        """Processa pedidos do chat CMD (arquivos tmp/chat/req_*.json) no loop principal."""
        try:
            paths = sorted(glob.glob(os.path.join(_CHAT_DIR, "req_*.json")))
        except Exception:
            return False
        if self.job is not None:
            # tarefa em andamento: atende na hora so pedido de cancelar (os outros esperam terminar)
            paths = [p for p in paths if _request_is_cancel(p)]
            if not paths:
                return False
        for path in paths:
            cid = os.path.basename(path)[4:-5]
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                text = str(data.get("text") or "").strip()
            except Exception:
                text = ""
            try:
                os.remove(path)
            except Exception:
                pass
            if not text:
                _chat_finish(cid, "Não ouvi nada no chat, chefe.")
                return True
            if _CHAT_ACTIVE_ID[0] is not None and _CHAT_ACTIVE_ID[0] != cid:
                old = _CHAT_ACTIVE_ID[0]
                j = self.job
                if j is not None and j.get("chat_id") == old:
                    # o chat anterior e o dono da tarefa que vai ser cancelada: avisa e encerra ele
                    _chat_finish(old, "Tarefa cancelada, chefe.")
                else:
                    _chat_finish()
            with _CHAT_LOCK:
                _CHAT_ACTIVE_ID[0] = cid
                _CHAT_SPOKE[0] = 0
            log("Chat CMD: %s" % text[:200])
            prev_job = self.job
            pending_job = False
            _CHAT_SILENT[0] += 1
            try:
                res = self.handle_transcript(text, source="cmd")
                job = self.job
                if job is not None and job is not prev_job:
                    # tarefa do OpenCode criada por este pedido do chat: resposta so em texto
                    job["chat_id"] = cid
                    pending_job = True
                elif isinstance(res, tuple) and res[0] and _CHAT_SPOKE[0] == 0:
                    speak(res[0])
            except Exception as e:
                log("Erro no chat CMD: %s" % e)
                _chat_finish(cid, "Desculpe, chefe, tive um erro inesperado no chat.")
                return True
            finally:
                _CHAT_SILENT[0] = max(0, _CHAT_SILENT[0] - 1)
                # o chat nao deixa o microfone em modo de conversa continua
                self.follow_until = 0.0
            if pending_job:
                return True  # a resposta sai quando a tarefa terminar
            _chat_finish(cid)
            return True
        return False

    def _poll_jobs(self):
        """Chamado no loop principal: fala o resultado de tarefas do OpenCode sem travar a escuta."""
        global _pending_speech
        if self._drain_chat_requests():
            return True
        item = None
        now = time.time()
        with _pending_lock:
            if _pending_speech:
                head = _pending_speech[0]
                if float(head.get("ready_at", 0) or 0) <= now:
                    item = _pending_speech.pop(0)
        if item is not None:
            self.flush_audio()
            speak(item.get("text") or "", info=item.get("info"))
            self.flush_audio()
            # proximo item da sequencia (noticias do bom dia) so depois de uma respirada curta.
            # Enquanto ainda ha itens na fila, NAO entra em conversa continua: nada de bip de
            # escuta nem de espera de 9s entre uma noticia e outra.
            with _pending_lock:
                more = bool(_pending_speech)
                if more:
                    nxt = _pending_speech[0]
                    gap = float(nxt.get("gap_before", 0.35) or 0.0)
                    nxt["ready_at"] = time.time() + max(0.0, gap)
            if more:
                self.follow_until = 0.0
            elif item.get("follow_after", True):
                try:
                    _fsec = float(item.get("follow_seconds") or CFG.get("followup_seconds", 9))
                except Exception:
                    _fsec = 9.0
                self.follow_until = time.time() + _fsec
            else:
                self.follow_until = 0.0
            return True
        job = self.job
        if job is None:
            return False
        now = time.time()
        if job["done"].is_set():
            self.job = None
            if job.get("cancel_requested"):
                self.queued_command = None
                cid = job.get("chat_id")
                if cid:
                    d = _chat_read(cid)
                    _chat_finish(cid, None if (d.get("lines") or []) else "Tarefa cancelada, chefe.")
                return True
            raw = job["result"] or "Desculpe, chefe, não consegui concluir isso agora."
            spoken, media = extract_media(raw)
            if not spoken:
                spoken = "Aqui está, chefe."
            try:
                if job.get("command") and not str(raw).strip().startswith(_TURN_SKIP_PREFIXES):
                    # toda resposta final (OpenCode/NIM/fallback local) entra no contexto compartilhado
                    remember_turn(job.get("command", ""), spoken)
            except Exception as e:
                debug("guardar contexto da tarefa falhou: %s" % e)
            info = None
            if job.get("info_request") or media:
                info = {"title": job.get("command", ""), "media": media}
            if job["source"] == "microfone" and brain_cacheable(job.get("command", ""), spoken, media):
                if brain_store(job.get("command", ""), spoken, media):
                    log("Cerebro local: aprendido (%d respostas)" % _brain_count())
            if job["source"] == "microfone":
                ov_cap("user", job["command"])
            chat_id = job.get("chat_id")
            if chat_id:
                # pedido do chat CMD: devolve so o texto (sem voz, sem overlay, sem mexer no audio do mic)
                _CHAT_SILENT[0] += 1
                try:
                    speak(spoken, info=info)
                finally:
                    _CHAT_SILENT[0] = max(0, _CHAT_SILENT[0] - 1)
                _chat_finish(chat_id)
            else:
                self.flush_audio()
                speak(spoken, info=info)
                self.flush_audio()
            q = self.queued_command
            self.queued_command = None
            if q and time.time() - q.get("time", 0) <= 60.0:
                # o usuario falou algo enquanto a tarefa anterior rodava: executa agora, sem descartar
                log("Executando fala enfileirada: %s" % q.get("command"))
                try:
                    self.handle_transcript(q.get("command"),
                                           source=q.get("source", "microfone"))
                except Exception:
                    log("Erro na fala enfileirada: %s" % traceback.format_exc().replace("\n", " | "))
                return True
            if q:
                log("Fala enfileirada expirada (>60s): %s" % q.get("command"))
            if _AGENT_MODE_ACTIVE and job["source"] == "microfone":
                try:
                    _af = float(CFG.get("agent_followup_seconds", 45))
                except Exception:
                    _af = 45.0
                self.follow_until = time.time() + _af
            elif job["source"] == "microfone":
                self.follow_until = (time.time() + float(CFG.get("followup_seconds", 9))) if asks_question(spoken) else 0.0
            return True
        # tarefa ainda rodando: aviso curto so se demorar (> ack_after); depois a cada ~20s
        ack_after = float(CFG.get("ack_after_seconds", 0))
        if job["source"] == "microfone" and ack_after > 0:
            elapsed = now - job["started"]
            if not job.get("ack_spoken") and elapsed >= ack_after:
                job["ack_spoken"] = True
                job["last_notice"] = now
                self.flush_audio()
                speak(random.choice([
                    "Já estou vendo, chefe.",
                    "Deixa comigo, chefe.",
                    "Um instante, chefe.",
                ]))
                self.flush_audio()
                return True
            if (now - job["last_notice"]) > 20.0:
                job["last_notice"] = now
                self.flush_audio()
                speak(random.choice([
                    "Ainda estou trabalhando nisso, chefe.",
                    "Só mais um instante, chefe. Ainda estou nessa tarefa.",
                ]))
                self.flush_audio()
                return True
        return False

    def _stt_error(self, where, e):
        self._stt_fail = getattr(self, "_stt_fail", 0) + 1
        log("ERRO no Whisper (%s), %d seguido(s): %s" % (where, self._stt_fail, e))

    def _ask_repeat(self, msg):
        """Chamou mas nao captamos o comando: nunca fica mudo; pede para repetir e ja escuta."""
        if not CFG.get("ask_repeat_on_silence", True):
            ov_state("listening")
            return
        try:
            speak(msg)
        except Exception as e:
            log("falha ao pedir repeticao: %s" % e)
        self.flush_audio()
        self.follow_until = time.time() + float(CFG.get("repeat_listen_seconds", 8))

    def _save_fail_audio(self, audio, tag):
        """Guarda os ultimos 10 audios que falharam em tmp\\falhas_audio para eu poder ouvir e diagnosticar."""
        try:
            import wave
            d = os.path.join(TMP, "falhas_audio")
            os.makedirs(d, exist_ok=True)
            pth = os.path.join(d, "%s_%s.wav" % (time.strftime("%Y%m%d_%H%M%S"), tag))
            with wave.open(pth, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SR)
                w.writeframes(audio.astype(self.np.int16).tobytes())
            for old in sorted(glob.glob(os.path.join(d, "*.wav")))[:-10]:
                try:
                    os.remove(old)
                except Exception:
                    pass
            log("Audio da falha salvo em %s" % pth)
        except Exception as e:
            debug("salvar audio da falha falhou: %s" % e)

    def _keepalive(self):
        """Mantem o Whisper da GPU 'quente' e acusa no log se ele quebrou depois de ficar parado."""
        mins = float(CFG.get("stt_keepalive_minutes", 4))
        if mins <= 0:
            return
        now = time.time()
        if now - self._ka_t < mins * 60.0:
            return
        if self._wake_busy or self.job is not None or now < _MUTE_UNTIL + 1.0 or getattr(self, "follow_until", 0.0) > now:
            return
        self._ka_t = now

        def _run():
            t0 = time.time()
            try:
                a = (self.np.random.randn(SR).astype(self.np.float32) * 0.02)
                with self._small_lock:
                    segs, _ = self.small.transcribe(a, language=CFG.get("language", "pt"), beam_size=1,
                                                    vad_filter=False, without_timestamps=True, temperature=0.0)
                    list(segs)
                self._stt_fail = 0
                debug("keepalive STT ok (%.2fs)" % (time.time() - t0))
            except Exception as e:
                self._stt_error("keepalive", e)
        try:
            self._ka_pool.submit(_run)
        except Exception as e:
            debug("keepalive submit erro: %s" % e)

    def _status_log(self):
        secs = float(CFG.get("status_log_seconds", 120))
        if secs <= 0:
            return
        now = time.time()
        if now - self._status_t < secs:
            return
        self._status_t = now
        log("STATUS: ganho=%.1fx ultimo_frame=%.1fs rms=%d ruido=%.1f wake_busy=%s mudo=%s tarefa=%s follow=%s falhas_stt=%d fila=%s"
            % (self._agc_gain, now - self._last_frame, self._last_rms, self._nf, self._wake_busy, now < _MUTE_UNTIL,
               self.job is not None, getattr(self, "follow_until", 0.0) > now, self._stt_fail,
               bool(self.queued_command)))

    def _wake_check(self, audio, direct=False, started=None):
        """Transcreve em segundo plano (base -> confirma com small) para nao travar o overlay.

        direct=True (quando o usuario deu uma pausa) roda o small direto na frase completa,
        economizando ~0,5 s e evitando erros do modelo base com "Jarvis" em portugues.
        Erros agora aparecem no log (antes eram so debug e a escuta ficava surda sem aviso).
        """
        t2 = ""
        try:
            if direct or getattr(self, "whisper_gpu", False):
                try:
                    t2 = self.transcribe(audio, self.small, beam=1, prompt="")
                    self._stt_fail = 0
                except Exception as e:
                    self._stt_error("ativacao/small", e)
                debug("wake direto small: %r" % t2)
            else:
                t = ""
                try:
                    t = self.transcribe(audio, self.base, beam=1, prompt="")
                    self._stt_fail = 0
                except Exception as e:
                    self._stt_error("ativacao/base", e)
                debug("wake base: %r" % t)
                if t and wake_candidate(t):
                    debug("wake candidato base: %r -> confirmando com small" % t)
                    try:
                        t2 = self.transcribe(audio, self.small, beam=1, prompt="")
                    except Exception as e:
                        self._stt_error("ativacao/small", e)
                    debug("wake confirmacao small: %r" % t2)
        except Exception as e:
            self._stt_error("ativacao", e)
        finally:
            self._wake_q.put((float(started or time.time()), t2))

    def wait_wake_and_command(self, once=False):
        """Loop principal de escuta sempre ativa (Whisper de ativacao roda em thread separada)."""
        last_whisper_check = 0.0
        last_voice = 0.0
        last_trigger = 0.0
        last_lvl_t = 0.0
        speech_since_check = False
        speech_frames = 0
        interval = float(CFG.get("whisper_interval", 0.8))
        threshold = float(CFG.get("wake_threshold", 0.55))
        log("Ouvindo... diga 'Jarvis' ou 'Jarbas'.")
        while True:
            # tarefas do OpenCode rodam em segundo plano; resultado e avisos sao falados aqui
            if self._poll_jobs():
                last_whisper_check = time.time()
                last_voice = 0.0
                speech_since_check = False
                speech_frames = 0
                continue
            now = time.time()
            in_follow = bool(self.follow_until) and now < self.follow_until
            # resultados das transcricoes de ativacao feitas em segundo plano:
            # SEMPRE drenar antes do follow-up; senao _wake_busy fica preso e dispara ativacao velha
            pending_wake = None
            while True:
                try:
                    item = self._wake_q.get_nowait()
                except queue.Empty:
                    break
                self._wake_busy = False
                self._wake_busy_since = 0.0
                if isinstance(item, tuple) and len(item) == 2:
                    sched, t2 = item
                else:
                    sched, t2 = now, item
                if not t2:
                    debug("wake check terminou sem ativacao")
                    continue
                try:
                    sched = float(sched or 0.0)
                    age = now - sched
                except Exception:
                    sched, age = now, 0.0
                if (in_follow or age > float(CFG.get("wake_result_max_age", 8.0))
                        or sched < getattr(self, "_wake_ignore_before", 0.0)):
                    debug("wake check velho/durante conversa descartado (%.1fs): %r" % (age, t2))
                    continue
                if not has_wake(t2) or now - last_trigger <= 2.5:
                    continue
                pending_wake = t2
            # vigia: verificacao de ativacao presa (ex.: Whisper travou) bloqueia a escuta para sempre
            if self._wake_busy and time.time() - getattr(self, "_wake_busy_since", time.time()) > 12.0:
                log("Verificacao de ativacao travou; liberando a escuta de novo")
                self._wake_busy = False
                self._wake_busy_since = 0.0
                try:
                    old = self._wake_pool
                    self._wake_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wake")
                    old.shutdown(wait=False)
                except Exception:
                    pass

            # conversa continua: depois que o Jarvis responde, aceita falas sem repetir "Jarvis"
            if self.follow_until:
                if time.time() < self.follow_until:
                    remaining = self.follow_until - time.time()
                    debug("conversa continua: ouvindo por %.1fs" % remaining)
                    _STOP_LISTENING.clear()
                    if self._follow_logged_until != self.follow_until:
                        self._follow_logged_until = self.follow_until
                        log("ESCUTANDO sem palavra de ativacao por %.0fs: pode falar" % remaining)
                        if not _AGENT_MODE_ACTIVE:
                            cue("follow")
                    self._wake_ignore_before = time.time()
                    ov_state("follow")
                    st = self.follow_up_listen(remaining)
                    self._wake_ignore_before = time.time()
                    if st == "exit":
                        return
                    if st == "timeout":
                        self.follow_until = 0.0
                        self.flush_audio()
                        ov_state("listening")
                        log("Conversa encerrada; diga 'Jarvis' ou 'Jarbas' para chamar de novo.")
                    continue
                self.follow_until = 0.0
                ov_state("listening")
                log("Conversa encerrada; diga 'Jarvis' ou 'Jarbas' para chamar de novo.")
                continue

            if pending_wake:
                t2 = pending_wake
                last_trigger = time.time()
                self._wake_ignore_before = last_trigger
                log("Palavra de ativacao detectada (Whisper: %r)" % t2)
                ov_cap("user", t2)
                ov_state("wake")
                after = strip_wake_phrase(t2)
                if sum(1 for w in t2.split() if is_wake_word(w)) >= 2:
                    # chamou repetindo o nome ("Jarvis? Jarvis?") -> chamada pura, sem comando
                    after = ""
                after_words = [w for w in normalize(after).split() if w]
                if len(after_words) >= 2 or (after_words and len(after_words[0]) >= 4):
                    # comando na mesma frase: "Jarvis, que horas sao?"
                    self.follow_turns = 0
                    cue("oneshot")
                    try:
                        res = self.handle_transcript(after, source="microfone")
                    except Exception:
                        log("Erro one-shot: %s" % traceback.format_exc().replace("\n", " | "))
                        res = None
                    self._wake_ignore_before = time.time()
                    self.flush_audio()
                    last_whisper_check = time.time()
                    last_voice = 0.0
                    speech_since_check = False
                    speech_frames = 0
                    if res == "exit" or once:
                        return
                    continue
                else:
                    res = self.beep_and_listen()
                    self._wake_ignore_before = time.time()
                    last_whisper_check = time.time()
                    last_voice = 0.0
                    speech_since_check = False
                    speech_frames = 0
                    if res == "exit" or once:
                        return
                    continue

            try:
                self._mic_health()
                self._keepalive()
                self._status_log()
            except Exception as e:
                debug("vigia do microfone falhou: %s" % e)
            try:
                raw = self.q.get(timeout=0.05)
            except queue.Empty:
                raw = None
            now = time.time()
            if raw is not None:
                arr = self.np.frombuffer(raw, dtype=self.np.int16).copy()
                self.ring.append(arr)
                # ruido de fundo (media lenta dos blocos calmos): base da reserva por energia
                _r = self.rms(arr)
                self._last_rms = _r
                if _r < self._nf:
                    self._nf = 0.9 * self._nf + 0.1 * _r
                else:
                    self._nf = min(float(_r), self._nf * 1.003 + 0.02)
                # nivel do microfone para a pilula "Ouvindo" (feedback visual de que esta captando)
                if now - last_lvl_t >= 0.09:
                    last_lvl_t = now
                    try:
                        ov_send({"t": "lvl", "w": "user",
                                 "v": min(1.0, (self.rms(arr) / 900.0) ** 0.5)})
                    except Exception:
                        pass
                # 1) openWakeWord (pronuncia em ingles)
                try:
                    score = float(self.wake.predict(arr).get(WAKE_WORD_MODEL, 0.0))
                except Exception:
                    score = 0.0
                if score >= threshold and now - last_trigger > 2.5:
                    last_trigger = now
                    log("Palavra de ativacao detectada (openWakeWord=%.2f)" % score)
                    ov_cap("user", "Jarvis")
                    ov_state("wake")
                    res = self.beep_and_listen()
                    last_whisper_check = time.time()
                    last_voice = 0.0
                    speech_since_check = False
                    speech_frames = 0
                    if res == "exit" or once:
                        return
                    continue
                # 2) VAD
                if self.frame_speech(arr):
                    last_voice = now
                    speech_since_check = True
                    speech_frames += 1

            # 3) Whisper (pronuncia em portugues: "Jarvis" -> "Jervis") - em segundo plano.
            # So dispara depois de juntar fala suficiente (ou uma pausa curta) para nao gastar
            # transcricao com um pedaco incompleto da palavra.
            has_pause = last_voice > 0.0 and (now - last_voice) >= 0.28
            # espera a pessoa terminar a frase (pausa) antes de transcrever; so forca em fala muito longa
            ready = (speech_since_check and speech_frames >= 2
                     and (has_pause or speech_frames >= 40))
            if (ready and not self._wake_busy
                    and now - last_whisper_check >= interval and (now - last_voice <= 8.0)):
                sf = speech_frames
                speech_since_check = False
                speech_frames = 0
                last_whisper_check = now
                win = float(CFG.get("wake_window", 4.8))
                buf = list(self.ring)[-int(win * SR / BLOCK):]
                if buf:
                    audio = self.np.concatenate(buf)
                    debug("wake check agendado: fala=%d frames, audio=%.1fs%s" % (
                        sf, len(audio) / float(SR), " (direto)" if has_pause else ""))
                    self._wake_busy = True
                    self._wake_busy_since = time.time()
                    try:
                        self._wake_pool.submit(self._wake_check, audio, has_pause, self._wake_busy_since)
                    except Exception as e:
                        self._wake_busy = False
                        self._wake_busy_since = 0.0
                        debug("wake submit erro: %s" % e)

    def beep_and_listen(self):
        _STOP_LISTENING.clear()
        # descarta o audio antigo (inclusive o "Jarvis" que disparou a ativacao) antes do bip
        self.flush_audio()
        beep()
        # espera o eco do bip sair do ar antes de gravar (evita gravar o proprio bip ou audio velho)
        self.drain_seconds(0.15)
        if _STOP_LISTENING.is_set():
            debug("beep_and_listen cancelado pelo botao PARAR")
            ov_state("listening")
            self.flush_audio()
            return None
        ov_state("recording")
        audio = self.record_command()
        if audio is None:
            st = self._rec_stats or {}
            log("Chamou, mas nenhuma fala foi captada depois do beep (rms maximo=%s, blocos=%s)"
                % (st.get("max_r"), st.get("frames")))
            ov_cap("user", "")
            self.flush_audio()
            # microfone quase mudo logo depois de chamar = captacao travada: reabre e tenta ouvir de novo
            mx = st.get("max_r")
            if (not _STOP_LISTENING.is_set() and CFG.get("reopen_on_silent_mic", True)
                    and mx is not None and int(mx) < int(CFG.get("mic_low_rms", 6))):
                self._reopen_t = time.time()
                reopened = self.reopen_stream("sem fala apos o beep e nivel muito baixo (rms max=%s)" % mx)
                self._reopen_t = time.time()
                if reopened:
                    self.flush_audio()
                    beep()
                    self.drain_seconds(0.15)
                    ov_state("recording")
                    audio = self.record_command()
                    if audio is None:
                        st2 = self._rec_stats or {}
                        log("Mesmo apos reabrir o microfone, nenhuma fala (rms maximo=%s, blocos=%s)"
                            % (st2.get("max_r"), st2.get("frames")))
                        self.flush_audio()
                        self._ask_repeat("Reiniciei o microfone, chefe. Pode repetir?")
                        return None
                else:
                    self._ask_repeat("Reiniciei o microfone, chefe. Pode repetir?")
                    return None
            else:
                self._ask_repeat("Não ouvi nada, chefe. Pode repetir?")
                return None
        text = ""
        dur = 0.0
        name_only = False
        for _attempt in (0, 1):
            dur = len(audio) / SR
            debug("Comando gravado: %.1fs, rms=%d" % (dur, self.rms(audio)))
            try:
                text = self.transcribe(audio, (self._get_cmd_model() or self.small), beam=1, hotwords=CFG.get("whisper_hotwords"), strict=True)
            except Exception:
                log("Erro STT: %s" % traceback.format_exc().replace("\n", " | "))
                text = ""
            debug("small: %r" % text)
            # so o nome "Jarvis" (ou nada): o audio do proprio chamado ficou na fila e fechou a gravacao
            # antes de voce comecar a frase. Nao diz "nao entendi": continua ouvindo, sem novo bip.
            only_name = (not text) or len(normalize(text)) < 2 or not normalize(strip_wake_phrase(text) or "")
            if only_name and _attempt == 0 and not _STOP_LISTENING.is_set():
                log("Chamou, mas ouvi so o nome (%r, %.1fs); continuo ouvindo sem novo bip" % (text, dur))
                name_only = True
                ov_state("recording")
                audio2 = self.record_command(wait_start=float(CFG.get("after_name_wait_seconds", 6.0)))
                if audio2 is None:
                    text = ""
                    break
                audio = audio2
                continue
            break
        self.flush_audio()
        if name_only and (not text or not normalize(strip_wake_phrase(text) or "")):
            log("Chamou e nao disse nada alem do nome")
            self._ask_repeat("Pois não, chefe?")
            return None
        if not text or len(normalize(text)) < 2:
            log("Chamou, mas o texto saiu vazio (%.1fs de audio, rms=%d)" % (dur, self.rms(audio)))
            self._save_fail_audio(audio, "texto_vazio")
            self._ask_repeat("Não entendi, chefe. Pode repetir?")
            return None
        res = None
        self.follow_turns = 0
        try:
            res = self.handle_transcript(text, source="microfone")
        except Exception:
            log("Erro handle_transcript: %s" % traceback.format_exc().replace("\n", " | "))
        finally:
            # descarta o audio do TTS/processamento para nao ouvir a propria voz
            self.flush_audio()
        return "exit" if res == "exit" else "ok"

    def follow_up_listen(self, timeout):
        """Escuta uma fala de continuacao sem exigir a palavra 'Jarvis' de novo."""
        audio = self.record_command(wait_start=timeout)
        if audio is None:
            st = self._rec_stats or {}
            mx = st.get("max_r")
            try:
                low = mx is not None and int(mx) < int(CFG.get("mic_dead_rms", 2))
            except Exception:
                low = False
            # follow-up mudo com nivel 0/1 = microfone dormiu: reabre e tenta ouvir mais uma vez
            if low and not _STOP_LISTENING.is_set() and CFG.get("reopen_on_silent_mic", True):
                self._reopen_t = time.time()
                reopened = self.reopen_stream("follow-up sem fala e nivel zerado (rms max=%s)" % mx)
                self._reopen_t = time.time()
                if reopened:
                    audio = self.record_command(wait_start=min(5.0, max(2.0, float(timeout))))
            if audio is None:
                debug("follow-up: sem fala")
                return "timeout"
        dur = len(audio) / SR
        debug("follow-up gravado: %.1fs, rms=%d" % (dur, self.rms(audio)))
        try:
            text = self.transcribe(audio, (self._get_cmd_model() or self.small), beam=1, hotwords=CFG.get("whisper_hotwords"), strict=True)
        except Exception:
            log("Erro STT follow-up: %s" % traceback.format_exc().replace("\n", " | "))
            text = ""
        debug("follow-up small: %r" % text)
        self.flush_audio()
        if not text or len(normalize(text)) < 2:
            return "none"
        # o Whisper inventa frases ("Obrigado.", "Legendas pela comunidade...") em cima de ruido de microfone;
        # na conversa continua (sem nome) isso virava pedido falso e prendia o Jarvis escutando
        _nt = normalize(text)
        _peak = int((self._rec_stats or {}).get("max_r", 9999))
        _noisy = _peak < 3.0 * max(float(self._nf), 1.0)
        if (re.search(r"\b(legendas?|amara|inscreva|inscrevam|assistir|assistindo|tradu[cç]ao)\b", _nt)
                or (_noisy and len(_nt.split()) <= 3)):
            log("follow-up: ignorado, parece ruido transcrito (%r, rms max=%d, ruido=%.1f)" % (text, _peak, self._nf))
            return "none"
        res = None
        self.follow_turns = getattr(self, "follow_turns", 0) + 1
        try:
            res = self.handle_transcript(text, source="microfone")
        except Exception:
            log("Erro handle_transcript follow-up: %s" % traceback.format_exc().replace("\n", " | "))
        finally:
            # nao ouvir a propria voz do TTS
            self.flush_audio()
        max_turns = int(CFG.get("followup_max_turns", 0))
        if max_turns > 0 and self.follow_turns >= max_turns:
            self.follow_until = 0.0
            log("Limite de continuacao atingido; diga 'Jarvis' para chamar de novo.")
        return "exit" if res == "exit" else "ok"

    def detect_file(self, path):
        a = decode16k(path)
        n = len(a) // BLOCK
        best = 0.0
        for i in range(n):
            fr = a[i * BLOCK:(i + 1) * BLOCK]
            try:
                best = max(best, float(self.wake.predict(fr).get(WAKE_WORD_MODEL, 0.0)))
            except Exception as e:
                debug("oww erro: %s" % e)
        if self.base is not None:
            tb = self.transcribe(a, self.base, beam=1)
            ts = self.transcribe(a, self.small, beam=1) if wake_candidate(tb) else ""
        else:
            tb = ""
            ts = self.transcribe(a, self.small, beam=1)
        print("arquivo:", path)
        print("openWakeWord best:", round(best, 3))
        print("whisper base:", repr(tb), "candidato:", wake_candidate(tb))
        print("whisper small:", repr(ts))
        print("tem palavra de ativacao:", has_wake(ts))


# ----------------------------------------------------------------------------
# Single instance / main
# ----------------------------------------------------------------------------
def acquire_mutex():
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.CreateMutexW(None, False, "Global\\JarvisVoiceAssistant")
        if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return None
        return h
    except Exception:
        return True


_PHONE_CMD_LOCK = threading.Lock()
_PHONE_BRIDGE = [None]


def _phone_transcribe(pcm16):
    """Transcreve o PCM 16 kHz mono enviado pelo celular usando o Whisper local do Jarvis."""
    eng = _ENGINE[0]
    if eng is None or getattr(eng, "small", None) is None:
        return ""
    try:
        import numpy as _np
        a = _np.frombuffer(pcm16, dtype=_np.int16)
        if len(a) < int(SR * 0.25):
            return ""
        try:
            import soundfile as _sf
            _d = os.path.join(TMP, "phone_audio")
            os.makedirs(_d, exist_ok=True)
            _fn = "phone_%s_%03d.wav" % (time.strftime("%Y%m%d_%H%M%S"), int((time.time() % 1) * 1000))
            _sf.write(os.path.join(_d, _fn), a.astype("float32") / 32768.0, SR, subtype="PCM_16")
            _olds = sorted(f for f in os.listdir(_d) if f.startswith("phone_") and f.endswith(".wav"))
            for _f in _olds[:-20]:
                try:
                    os.remove(os.path.join(_d, _f))
                except Exception:
                    pass
        except Exception as _e:
            debug("salvar audio do telefone falhou: %s" % _e)
        _pk = float(_np.max(_np.abs(a))) if len(a) else 0.0
        _rms = float(_np.sqrt(_np.mean((a.astype(_np.float32)) ** 2))) if len(a) else 0.0
        _cm = eng._get_cmd_model() or eng.small
        text = eng.transcribe(a, _cm, beam=int(CFG.get("phone_whisper_beam", 5)),
                              prompt=CFG.get("whisper_prompt"), hotwords=CFG.get("phone_hotwords"), strict=True)
        log("Telefone STT: %.2fs peak=%d rms=%.0f -> %r" % (len(a) / float(SR), _pk, _rms, (text or "").strip()[:120]))
        return (text or "").strip()
    except Exception as e:
        log("Telefone: falha ao transcrever: %s" % e)
        return ""


def _phone_watch_done(eng):
    """Espera o turno do telefone terminar de verdade (tarefa + fila de fala + audio enviado)
    e manda 'done' para o celular. Sem isso o botao podia ficar preso em 'pensando'/'falando'."""
    try:
        import phone_server as _ph
        t0 = time.time()
        idle_since = None
        while time.time() - t0 < 300.0:
            busy = False
            try:
                j = eng.job
                if j is not None and not j["done"].is_set():
                    busy = True
                if getattr(eng, "queued_command", None):
                    busy = True
            except Exception:
                pass
            try:
                with _pending_lock:
                    if _pending_speech:
                        busy = True
            except Exception:
                pass
            try:
                if _ph.audio_busy():
                    busy = True
            except Exception:
                pass
            if busy:
                idle_since = None
            else:
                if idle_since is None:
                    idle_since = time.time()
                elif time.time() - idle_since >= 1.25:
                    _ph.notify_turn_done()
                    return
            time.sleep(0.15)
        _ph.notify_turn_done()
    except Exception as e:
        try:
            log("watch done telefone falhou: %s" % e)
        except Exception:
            pass


def _phone_command(text):
    """Executa o comando que chegou pelo celular no mesmo motor do Jarvis."""
    eng = _ENGINE[0]
    if eng is None:
        return None
    log("TELEFONE (navegador): %s" % text)
    pending = False
    with _PHONE_CMD_LOCK:
        try:
            eng.handle_transcript(text, source="phone")
        except Exception as e:
            log("Erro no comando do telefone: %s" % traceback.format_exc().replace("\n", " | "))
            try:
                speak("Tive um erro ao executar isso, chefe.")
            except Exception:
                pass
        finally:
            try:
                eng.follow_until = 0.0
            except Exception:
                pass
        try:
            j = eng.job
            pending = bool(j is not None and not j["done"].is_set())
        except Exception:
            pending = False
    try:
        threading.Thread(target=_phone_watch_done, args=(eng,), daemon=True, name="phone-watch").start()
    except Exception:
        pass
    return "pending" if pending else None


def _phone_cancel():
    """Botao do celular durante 'pensando/falando': cancela tarefa/fala sem travar o botao."""
    try:
        _cancel_current_task("botao do celular")
    except Exception as e:
        log("cancelar pelo celular falhou: %s" % e)
    try:
        eng = _ENGINE[0]
        if eng is not None and eng.job is not None:
            eng.job["cancel_requested"] = True
            eng.job["done"].set()
    except Exception:
        pass
    return None


def _phone_call_start():
    global _MUTE_UNTIL
    _MUTE_UNTIL = time.time() + 86400
    log("Ligacao pelo navegador iniciada (microfone do PC em espera)")
    try:
        eng = _ENGINE[0]
        if eng is not None:
            eng.follow_until = 0.0
    except Exception:
        pass
    try:
        ov_state("listening")
    except Exception:
        pass


def _phone_call_end():
    global _MUTE_UNTIL
    _MUTE_UNTIL = time.time() + 0.25
    log("Ligacao pelo navegador encerrada")


def _start_phone_bridge(eng):
    if not CFG.get("phone_enabled", True):
        log("Telefone/navegador desligado no config (phone_enabled=false)")
        return None
    try:
        import phone_server
        srv = phone_server.start_phone_server(
            port=int(CFG.get("phone_port", 8765)),
            cloudflare=bool(CFG.get("phone_cloudflare", True)),
            transcribe_cb=_phone_transcribe, command_cb=_phone_command,
            cancel_cb=_phone_cancel,
            on_call_start=_phone_call_start, on_call_end=_phone_call_end)
        _PHONE_BRIDGE[0] = srv
        log("Telefone/navegador: servidor ativo (link/QR em tmp\\phone_url.txt / phone_qr.png)")
        return srv
    except Exception as e:
        log("Telefone/navegador indisponivel: %s" % e)
        return None


def main():
    args = sys.argv[1:]
    cfg = CFG

    if "--say" in args:
        i = args.index("--say")
        text = " ".join(args[i + 1:]) or "Olá, eu sou o Jarvis."
        speak(text)
        return
    if "--reset-session" in args:
        reset_session()
        print("sessao resetada")
        return

    test_modes = ("--detect", "--ask", "--simulate", "--selftest")
    if not any(a in args for a in test_modes):
        mutex = acquire_mutex()
        if mutex is None:
            log("Jarvis ja esta rodando; ignorando nova instancia.")
            return

    log("=== Jarvis iniciando (pid=%d, debug=%s) ===" % (os.getpid(), DEBUG))
    if CONFIG_ERROR:
        log("AVISO: config.json invalido (%s); usando configuracoes padrao" % CONFIG_ERROR)
    log("OpenCode: %s" % OPENCODE)
    warm_audio()
    eng = Engine()
    _ENGINE[0] = eng
    install_launch_guard()
    try:
        import jarvis_tools
        jarvis_tools.set_notifier(lambda msg: speak(msg))
    except Exception as e:
        log("aviso: jarvis_tools sem notificador: %s" % e)
    if str(cfg.get("tts_engine", "")).lower() == "xtts":
        # carrega o XTTS + preaquece frases curtas em segundo plano
        threading.Thread(target=_xtts_preload, daemon=True, name="xtts-preload").start()
    elif str(cfg.get("tts_engine", "")).lower() == "edge":
        threading.Thread(target=prewarm_edge, daemon=True, name="edge-preload").start()
    if cfg.get("local_llm_enabled", True):
        threading.Thread(target=lambda: _safe_llm_warm(), daemon=True, name="llm-preload").start()
    threading.Thread(target=_warm_brain, daemon=True, name="brain-preload").start()
    if cfg.get("vision_enabled", True) and "--detect" not in args and "--say" not in args:
        # visao local sob demanda: o worker (SmolVLM) so sobe quando for usada e descarrega da VRAM ocioso
        threading.Thread(target=_vision_idle_watch, daemon=True, name="vision-idle").start()
        if cfg.get("vision_preload", False):
            threading.Thread(target=_get_vision, daemon=True, name="vision-preload").start()
    if "--detect" not in args:
        ensure_overlay()
        ensure_pointer_overlay()

    if "--detect" in args:
        i = args.index("--detect")
        for p in args[i + 1:]:
            eng.detect_file(p)
        return

    if "--selftest" in args:
        i = args.index("--selftest")
        frases = [a for a in args[i + 1:] if not a.startswith("--")] or ["toca Radioactive"]
        import builtins
        def _quiet_speak(text, cfg=CFG, info=None):
            print("   FALA:", sanitize_for_speech(text))
        globals()["speak"] = _quiet_speak
        if "--force-no-cloud" in args:
            cfg["force_no_cloud"] = True
        for f in frases:
            print("PEDIDO:", f)
            eng.handle_transcript(f, source="teste")
        return

    if "--ask" in args:
        i = args.index("--ask")
        text = " ".join(args[i + 1:])
        if not text:
            print("uso: --ask <texto>")
            return
        print("simulando fala:", text)
        res = eng.handle_transcript(text, source="microfone")
        print("resultado:", res)
        return

    if "--simulate" in args:
        i = args.index("--simulate")
        files = args[i + 1:]
        if not files:
            print("uso: --simulate <arquivo.mp3> [...]")
            return
        import numpy as np
        def feeder():
            time.sleep(0.4)
            for f in files:
                if f == "wait":
                    time.sleep(3.5)
                    continue
                a = decode16k(f)
                for j in range(0, len(a) - BLOCK, BLOCK):
                    eng.q.put(a[j:j + BLOCK].tobytes())
                    time.sleep(BLOCK / SR)
            log("simulacao: audio terminou")
        threading.Thread(target=feeder, daemon=True).start()
        eng.wait_wake_and_command(once=True)
        return

    once = "--listen-once" in args
    if "--input-device" in args:
        try:
            cfg["input_device"] = int(args[args.index("--input-device") + 1])
        except Exception:
            pass
    threading.Thread(target=_oc_startup_guard, daemon=True, name="oc-startup-guard").start()
    threading.Thread(target=_control_server, daemon=True, name="control").start()
    try:
        _start_phone_bridge(eng)
    except Exception as e:
        log("Telefone/navegador nao iniciou: %s" % e)
    eng.start_stream()
    try:
        if "--no-startup-greeting" not in args:
            if os.path.exists(GAME_MANUAL_FLAG):
                log("Modo gamer manual ativo: pulando saudacao na abertura.")
            else:
                _startup_greeting()
            eng.flush_audio()
        eng.wait_wake_and_command(once=once)
    finally:
        try:
            _close_agent_overlay()
        except Exception:
            pass
        eng.close_stream()
        _xtts_stop()
        _vision_stop()
        log("=== Jarvis encerrado ===")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        pass
    except Exception:
        log("FATAL: %s" % traceback.format_exc().replace("\n", " | "))
        raise
    finally:
        try:
            _xtts_stop()
            _vision_stop()
        except Exception:
            pass
