# Jarvis do MesGake — assistente de voz para Windows 11 (pt-BR)

Um assistente pessoal de voz, em português do Brasil, que **ouve o Windows, controla o PC de verdade e conversa** usando modelos de IA locais e o OpenCode como cérebro.

- Palavra de ativação **"Jarvis"** (aceita variações como *Jarbas*, *Jarves*, *Jervis*) e conversa contínua depois da resposta.
- **Voz humana de verdade:** XTTS-v2 local (clonagem zero-shot com referência limpa `ref_rogerio_clean.wav`), com pausas suavizadas e volume sem distorção. Reservas: Canora (pt-BR), Kokoro, Edge TTS e SAPI do Windows.
- **Cérebro:** OpenCode (agente `jarvis`) para conversa, programação e automação; IA local (Ollama/qwen2.5) como reserva; cérebro local com respostas aprendidas (busca semântica). Comandos simples (abrir/fechar apps, volume, mídia, janelas, mouse/teclado, prints, cálculos, hora, bom dia) são resolvidos localmente, sem gastar tokens.
- **Visão da tela:** OCR local em português + SmolVLM para descrever cenas.
- **Painel flutuante (overlay)** holográfico com legendas ao vivo, mídia da resposta, botão **INTERROMPER** e barrinha de escuta.
- **Bom dia completo:** toca música no Spotify, fala o clima (Open-Meteo) e as principais notícias (RSS), com fotos/vídeos no painel.
- **Modo jogo automático:** ao detectar um jogo, fala "Modo gamer ativado, chefe!" e pausa o Jarvis para liberar CPU/VRAM; volta sozinho quando o jogo fecha.
- **Microfone resiliente:** detecta mic parado, congelado ou zerado e reabre sozinho; ignora a própria voz enquanto fala.
- **Privacidade:** chaves e tokens ficam fora do repositório (em `%APPDATA%\Jarvis\` ou em arquivos do OpenCode). Memória pessoal (`brain.json`, `memoria.md`, `contexto_recente.json`) vem com modelos vazios.

> Requisitos: Windows 11 64 bits, Python 3.12 e, para a experiência completa com voz XTTS-v2, uma GPU NVIDIA com pelo menos ~6 GB de VRAM (testado em RTX 3060 12 GB). Sem GPU o Jarvis funciona com vozes alternativas (Edge/Kokoro/Canora/SAPI, conforme disponibilidade).

## Instalação rápida

```bat
git clone https://github.com/mesgake/mesgake.git Jarvis
cd Jarvis
instalar.bat
```

O `instalar.bat` cria o `.venv`, instala o `requirements.txt` e, se houver GPU NVIDIA, instala o PyTorch com CUDA 12.4. Também dá para fazer manualmente:

```bat
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pip install torch==2.6.0 torchaudio --index-url https://download.pytorch.org/whl/cu124
```

Depois:

1. `escolher_audio.cmd` — escolhe microfone e alto-falante (teste com `testar_mic.bat`).
2. Instale/configure o [OpenCode](https://opencode.ai) (seção abaixo) para o cérebro na nuvem. Sem ele, os comandos locais e a IA local continuam funcionando.
3. `start_jarvis.bat` — inicia em segundo plano; `stop_jarvis.bat` para; `status_jarvis.bat` mostra os processos e o log.

Na primeira vez, o Whisper (`large-v3-turbo` para GPU) e o XTTS-v2 são baixados automaticamente para `models/` e `%LOCALAPPDATA%\tts`. O worker do XTTS leva ~18 s para carregar em segundo plano; o Jarvis já começa a ouvir em ~4 s.

## Voz

Configuração padrão no `config.json`:

| Ajuste | Valor | Observação |
|---|---|---|
| `tts_engine` | `xtts` | `canora`, `kokoro`, `edge` ou `sapi` como alternativa |
| `xtts_speaker_wav` | `ref_rogerio_clean.wav` | referência limpa em `models/xtts/` (LibriVox, domínio público) |
| `xtts_speed` | `1.03` | velocidade da fala |
| `xtts_temperature` | `0.65` | variação/expressividade |
| `xtts_stream` | `false` | sintetiza a resposta inteira de uma vez (entonação contínua) |

- A resposta inteira é sintetizada em uma chamada só; `_smooth_tts_audio` mede silêncio por RMS em quadros de 10 ms, corta ruído baixo das pontas, encurta pausas internas longas (mais de 320 ms → ~200 ms) com micro crossfade e aplica fade de 14 ms. Resultado: leitura contínua, sem pausas longas e sem cliques.
- O volume do XTTS normaliza o áudio e limita suavemente só os picos (curva `tanh` acima de 78% do pico, saída 0.88), preservando o timbre — sem a saturação que deixava a voz "estourada".
- Outras referências incluídas: `ref_rafael_clean.wav`, `ref_rogerio.wav`, `ref_rafael.wav`. Para usar sua própria voz, coloque um `.wav` limpo (10–12 s, uma pessoa falando) em `models/xtts/` e ajuste `xtts_speaker_wav`.
- Reserve engines: Canora Portuguese (`models/canora/`), Kokoro ONNX (`models/kokoro/`), Edge TTS `pt-BR-AntonioNeural` (online) e SAPI.

## Configuração do OpenCode (cérebro na nuvem)

O Jarvis chama o OpenCode CLI com o agente `jarvis` a partir da pasta do usuário. Para configurar:

1. Instale o OpenCode (app desktop) e faça login, ou tenha o `opencode` no PATH.
2. Copie o agente de voz:
   ```powershell
   New-Item -ItemType Directory -Force "$env:USERPROFILE\.config\opencode\agents" | Out-Null
   Copy-Item ".opencode\agents\jarvis.md" "$env:USERPROFILE\.config\opencode\agents\jarvis.md"
   ```
3. Copie `opencode.json` para `%USERPROFILE%\.config\opencode\opencode.json` e troque `SEU_USUARIO` pelo seu nome de usuário do Windows (os caminhos do MCP `jarvis_tools` e do agente também usam esse caminho).
4. Ajuste `opencode_models` no `config.json` se quiser outros modelos/provedores. O padrão público usa os modelos gratuitos do OpenCode (`opencode/*-free`), que não precisam de chave.
5. Opcional — NVIDIA NIM (grátis, rápido): adicione o provedor no `opencode.json` e guarde a chave **fora do repositório**:

```json
"nim": {
  "name": "NVIDIA NIM",
  "package": "@opencode/ai/providers/openai-compatible",
  "settings": {
    "baseURL": "https://integrate.api.nvidia.com/v1",
    "apiKey": "{file:C:/Users/SEU_USUARIO/.config/opencode/nvidia.key}"
  },
  "discovery": { "format": "openai" },
  "models": {
    "nvidia/nemotron-3.5-super-vl-120b-a12b": { "name": "Nemotron 3.5 Super VL" }
  }
}
```

e coloque `"nim/nvidia/nemotron-3.5-super-vl-120b-a12b"` no início de `opencode_models`.

## Modelos opcionais

O essencial (Whisper + XTTS-v2) é baixado automaticamente. Estes recursos são opcionais e não vão no repositório por causa do tamanho:

- **Kokoro (voz local de reserva):** `models/kokoro/kokoro-v1.0.onnx` e `voices-v1.0.bin`.
- **Canora Portuguese:** `models/canora/` (modelo ONNX, `voices/rafael.bin`, eSpeak NG).
- **Cérebro local (embeddings):** `models/brain/minilm/` (paraphrase-multilingual-MiniLM-L12-v2 em ONNX int8, ~113 MB).
- **Visão (SmolVLM-500M):** baixado do Hugging Face na primeira execução (`HuggingFaceTB/SmolVLM-500M-Instruct`).

Sem eles o Jarvis continua funcionando com fallbacks (Kokoro/Canora/Edge/SAPI, respostas sem cérebro local, OCR/UIA sem SmolVLM).

## Uso

- Diga **"Jarvis"** seguido do pedido (ex.: *"Jarvis, abre o bloco de notas"*, *"Jarvis, que horas são?"*, *"Jarvis, pausa a música"*).
- Depois da resposta ele continua ouvindo por alguns segundos (conversa contínua), sem precisar repetir o nome.
- Comandos locais incluem abrir/fechar apps e sites, volume, mídia, janelas, mouse/teclado, print, cálculos, timers/lembretes/notas, clima, leitura da tela, modo gamer.
- O restante vai para o OpenCode, que usa as ferramentas do PC (`jarvis_tools` via MCP), a web e o terminal.
- Ajustes principais em `config.json`: dispositivo de entrada/saída, sensibilidade do microfone, motor de voz, modelos do OpenCode, cérebro local, controle do PC, visão, bom dia, modo jogo. Veja os comentários no próprio `config.json` e no código.

## Arquivos do projeto

- `jarvis.py` — programa principal (escuta, Whisper, roteamento, OpenCode, TTS, mídia, bom dia).
- `xtts_worker.py` — worker isolado do XTTS-v2 na GPU (processo separado para não conflitar com o Whisper).
- `jarvis_supervisor.py` — mantém o Jarvis vivo e faz o modo jogo automático.
- `vram_release.py` — libera/mede a VRAM ao entrar no modo jogo (encerra runner do Ollama se preciso).
- `overlay.py` / `pointer_overlay.py` — painel flutuante e halo do ponteiro.
- `pc_control.py` — mouse, teclado, janelas, volume, UI Automation, screenshot.
- `brain.py` — cérebro local (Q&A com embeddings ONNX).
- `browser_control.py` — controle do navegador via CDP (assistir/vídeo, play/pause, tela cheia, mensagens web).
- `vision_worker.py`, `screen_ocr.py` — visão local (SmolVLM + OCR).
- `jarvis_tools/` — ferramentas MCP do PC (mídia, Spotify, apps, tela, timers, notas, clima).
- `jarvis_mcp.py` — servidor MCP que expõe `jarvis_tools` ao OpenCode.
- `lembretes_agendados.py` — lembretes por horário (fala pelo Jarvis no momento configurado).
- `voz_voicestudio.py` — integração opcional com VoxCPM2 local (desligada por padrão).
- `config.json`, `opencode.json`, `.opencode/agents/jarvis.md` — configuração e agente de voz.
- `models/xtts/` — referências de voz (as demais pastas de modelos são baixadas/opcionais).
- `tests/` — conjunto de testes em português para avaliar roteamento.
- `start_jarvis.bat`, `stop_jarvis.bat`, `status_jarvis.bat`, `instalar.bat`, `escolher_audio.cmd`, `escolher_cor.cmd`, `testar_mic.bat`.

## Segurança e privacidade

- Segredos (chaves de API, tokens do Spotify) ficam em `%APPDATA%\Jarvis\` ou em `%USERPROFILE%\.config\opencode\`, **nunca** no repositório.
- Seu histórico pessoal (respostas aprendidas em `brain.json`, `memoria.md`, `contexto_recente.json`, `state.json`) fica na sua máquina; o `.gitignore` cobre arquivos temporários, logs, cache, `.venv` e modelos.
- O agente de voz tem permissões para proteger a pasta do Jarvis e a configuração do OpenCode contra alterações feitas pela própria IA.

## Créditos e licença

Código sob licença MIT (veja `LICENSE`). XTTS-v2/coqui-tts usa a Coqui Public Model License (uso não comercial); as vozes de referência em `models/xtts/*.wav` são trechos de LibriVox (domínio público). Whisper, Kokoro, Canora, Edge TTS, OpenCode e demais bibliotecas seguem suas próprias licenças.
