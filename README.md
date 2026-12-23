# Jarvis do MesGake — assistente de voz para Windows 11 (pt-BR)

Assistente pessoal de voz em **português do Brasil** que ouve seu microfone, entende comandos, controla o PC e conversa de forma natural. Ele roda localmente no Windows, usa Whisper para transcrição, XTTS-v2 para voz clonada, e pode usar o [OpenCode](https://opencode.ai) como “cérebro” para tarefas mais inteligentes.

> Diga **“Jarvis”** + o que você quer. Ex.: *“Jarvis, abre o Spotify”*, *“Jarvis, que horas são?”*, *“Jarvis, pausa a música”*.

## O que ele faz

- **Ativação por voz**: palavra “Jarvis” (aceita variações como Jarbas/Jarves/Jervis) + conversa contínua por alguns segundos depois da resposta.
- **Voz natural (XTTS-v2 local)**: clonagem zero-shot com referência limpa (`models/xtts/ref_rogerio_clean.wav`), volume suave (sem estourar) e pausas ajustadas para leitura contínua. Reservas: Canora (pt-BR), Kokoro, Edge TTS e SAPI do Windows.
- **Comandos locais (rápidos, sem gastar token)**: abrir/fechar apps e sites, volume, mídia (play/pause/próxima), janelas, mouse/teclado, print, cálculos, hora/data, timers/lembretes/notas, clima, leitura da tela, modo gamer.
- **Cérebro na nuvem (opcional)**: OpenCode com agente `jarvis` para conversa, programação, automação e uso de ferramentas do PC (MCP `jarvis_tools`).
- **IA local de reserva (opcional)**: Ollama (`qwen2.5:7b` por padrão) quando a nuvem não responde — só carrega o modelo na VRAM quando é usada de verdade e descarrega após ~15 s ocioso.
- **Cérebro local aprendido**: respostas repetidas/parecidas podem ser respondidas do banco local (`brain.json`) sem custo.
- **Visão da tela**: OCR local em português + SmolVLM para descrever o que está na tela (o SmolVLM sobe sob demanda e libera a VRAM após ~60 s sem uso).
- **Mover janela entre monitores na hora (sem nuvem)**: “coloca o Spotify no segundo monitor”, “deixe o Opera GX no meu monitor principal”, “manda essa janela pro outro monitor” — usa Win32 direto (~0,5-1 s), mantendo maximizado se estava.
- **Painel flutuante (overlay)**: status, legendas ao vivo, mídia, botão **INTERROMPER** (também visível enquanto pensa/faz tarefa) e indicador de escuta.
- **Cancelar a qualquer hora**: diga *“cancelar”*, *“cancelar tarefas”*, *“para tudo”*, *“aborta isso”* ou clique em **INTERROMPER** — ele mata a tarefa em andamento e descarta a fila. **Sem limite de tempo**: tarefas grandes só param quando você mandar (`opencode_timeout: 0`).
- **Chat pelo CMD/terminal**: rode `chat_jarvis.bat` para conversar por texto com o Jarvis já em execução (ou `chat_jarvis.bat "que horas são"` para uma pergunta única). **A resposta sai só em texto** (sem voz, sem overlay e sem interferir no microfone), mas os pedidos são executados; `Ctrl+C` ou digitar `cancelar` cancela a tarefa em andamento sem fechar o assistente.
- **Bom dia**: fala clima e notícias, pode tocar música no Spotify.
- **Modo jogo automático**: detecta jogo, avisa “Modo gamer ativado, chefe!”, pausa o Jarvis e libera VRAM/CPU; volta quando o jogo fecha.
- **Navegador (CDP)**: controlar vídeo/play/pause/tela cheia e enviar mensagens em WhatsApp/Telegram/Discord Web (com navegador aberto em modo depuração).
- **Lembretes agendados**: avisos por horário.
- **Privacidade**: chaves/tokens ficam fora do repo (`%APPDATA%\Jarvis\` / `%USERPROFILE%\.config\opencode\`). Memória pessoal vem vazia na versão pública.

## O que você precisa

### Obrigatório
- **Windows 11 64 bits**
- **Python 3.12** instalado (https://www.python.org/downloads/) — marque **“Add python.exe to PATH”** no instalador.  
  Conferir:
  ```bat
  py -3.12 --version
  ```
- **Git** (para clonar): https://git-scm.com/download/win
- **Microfone e alto-falante/fone** funcionando

### Recomendado (para o modo completo)
- **GPU NVIDIA com ~6 GB+ de VRAM** (testado em RTX 3060 12 GB) + driver NVIDIA atualizado.  
  Permite rodar XTTS-v2 e Whisper na GPU (muito mais rápido). Sem GPU, o Jarvis funciona com vozes reservas (Edge/Kokoro/Canora/SAPI) e Whisper menor/CPU.
- **OpenCode** (cérebro na nuvem/agente): https://opencode.ai
- **Ollama** (reserva local, opcional): https://ollama.com — depois baixe o modelo:
  ```bat
  ollama pull qwen2.5:7b
  ```

### Opcional
- **Spotify** (desktop/app logado) para tocar músicas por comando.
- **Google Chrome ou Edge** com depuração remota para o controle de navegador:
  ```bat
  "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222
  ```
- **Chave NVIDIA NIM** (opcional, grátis) se quiser usar modelos NIM no OpenCode (veja abaixo).

## Instalação (passo a passo)

### 1) Clonar o projeto
```bat
git clone https://github.com/mesgake/mesgake.git Jarvis
cd Jarvis
```

### 2) Instalar dependências
```bat
instalar.bat
```
O `instalar.bat` faz:
- cria o ambiente virtual `.venv` (Python 3.12);
- instala `requirements.txt`;
- se detectar GPU NVIDIA (`nvidia-smi`), instala PyTorch CUDA 12.4 (`torch 2.6.0 + torchaudio`).

<details>
<summary>Instalação manual (alternativa)</summary>

```bat
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pip install torch==2.6.0 torchaudio --index-url https://download.pytorch.org/whl/cu124
```
</details>

### 3) Escolher microfone e saída de áudio
```bat
escolher_audio.cmd
```
Teste o microfone:
```bat
testar_mic.bat
```

### 4) Configurar o OpenCode (recomendado)
O Jarvis chama o OpenCode CLI com o agente `jarvis`. Sem isso, comandos locais ainda funcionam, mas a conversa/automação inteligente fica limitada.

1. Instale e faça login no OpenCode (app/CLI).
2. Copie o agente de voz para a pasta do OpenCode:
   ```powershell
   New-Item -ItemType Directory -Force "$env:USERPROFILE\.config\opencode\agents" | Out-Null
   Copy-Item ".opencode\agents\jarvis.md" "$env:USERPROFILE\.config\opencode\agents\jarvis.md"
   ```
3. Copie `opencode.json` para `%USERPROFILE%\.config\opencode\opencode.json`.
4. **Edite** o `opencode.json` copiado e troque `SEU_USUARIO` pelo seu usuário do Windows (caminhos do MCP `jarvis_tools`).
5. (Opcional) Ajuste `opencode_models` no `config.json` com os modelos que você tem. O padrão usa só modelos gratuitos do OpenCode (`opencode/*-free`) e `opencode_only_free: true` bloqueia qualquer modelo pago. Se configurar um provedor gratuito próprio (ex.: `nim/...` com sua chave NVIDIA), adicione o prefixo em `opencode_free_prefixes` e o modelo no fim de `opencode_models` — ele entra como reserva antes da IA local.

<details>
<summary>Opcional: usar NVIDIA NIM no OpenCode</summary>

No `opencode.json` do OpenCode, adicione o provedor e guarde a chave **fora do repositório** (ex.: `%USERPROFILE%\.config\opencode\nvidia.key`):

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

Depois coloque o modelo no início de `opencode_models` no `config.json`.
</details>

### 5) Iniciar
```bat
start_jarvis.bat
```
- Para parar: `stop_jarvis.bat`
- Para ver status/log: `status_jarvis.bat`
- Trocar cor do overlay: `escolher_cor.cmd`

Na primeira execução, o Whisper e o XTTS-v2 podem ser baixados automaticamente (pode demorar). O Jarvis costuma começar a ouvir em poucos segundos; o XTTS termina de carregar em segundo plano.

## Como usar

- Diga **“Jarvis”** e o pedido na mesma frase ou logo depois.
- Depois da resposta, ele continua ouvindo por alguns segundos (sem repetir “Jarvis”).
- Exemplos:
  - “Jarvis, abre o bloco de notas”
  - “Jarvis, que horas são?”
  - “Jarvis, aumenta o volume”
  - “Jarvis, pausa a música” / “próxima”
  - “Jarvis, como está o clima em São Paulo?”
  - “Jarvis, lê o que está na tela”
  - “Jarvis, me lembra de beber água em 10 minutos”
  - “Jarvis, toca [nome da música] no Spotify”

## Configuração (`config.json`)

Edite `config.json` para ajustar o comportamento. Principais opções:

| Chave | O que faz | Padrão |
|---|---|---|
| `input_device` / `output_device` | Microfone/saída (use `escolher_audio.cmd`) | `null` (padrão do Windows) |
| `tts_engine` | Motor de voz: `xtts`, `canora`, `kokoro`, `edge`, `sapi` | `xtts` |
| `xtts_speaker_wav` | Referência de voz (em `models/xtts/`) | `ref_rogerio_clean.wav` |
| `xtts_speed` / `xtts_temperature` | Velocidade/expressividade da voz | `1.03` / `0.65` |
| `xtts_stream` | `true` = streaming por frases (começa a falar antes); `false` = fala inteira | `true` |
| `ack_after_seconds` | Aviso falado de espera em tarefas demoradas (`0` = desligado, padrão) | `0` |
| `tts_punct_guard` / `tts_punct_retries` | Mantém a pontuação para a entonação e refaz se o XTTS falar o nome da pontuação | `true` / `1` |
| `local_actions_when_primary` | Ações simples do PC (música, abrir app/site, volume) pelo roteador local rápido mesmo com OpenCode principal | `true` |
| `wake_threshold` / `min_rms` / `vad_threshold` | Sensibilidade da ativação/microfone | ajustar se não ouvir ou ativar demais |
| `whisper_small` / `whisper_device` | Modelo Whisper e dispositivo (`auto`/`cuda`/`cpu`) | `large-v3-turbo` / `auto` |
| `opencode_enabled` / `opencode_models` | Usar OpenCode e lista de modelos (fallback em ordem) | habilitado |
| `local_llm_enabled` / `local_llm_model` | Fallback local via Ollama | `qwen2.5:7b` |
| `local_llm_keep_alive` | Tempo na VRAM após usar o Ollama (depois descarrega) | `15s` |
| `brain_enabled` | Respostas aprendidas locais | `true` |
| `morning_enabled` / `morning_city` | Bom dia (clima/notícias) e cidade | habilitado |
| `game_mode_enabled` | Pausar Jarvis ao detectar jogo | `true` |
| `vision_enabled` | Visão/OCR da tela (SmolVLM sob demanda) | `true` |
| `vision_preload` / `vision_idle_unload_seconds` | Pré-carregar visão / tempo ocioso até liberar VRAM | `false` / `60` |
| `pc_control_enabled` | Controle do PC (mouse/teclado/janelas) | `true` |
| `debug` | Logs detalhados em `logs/` | `true` |

## Voz (detalhes)

- O XTTS roda em um worker separado na GPU (`xtts_worker.py`) para não brigar com o Whisper.
- A referência padrão é `models/xtts/ref_rogerio_clean.wav` (trecho LibriVox, domínio público, limpa de pausas/ruído).
- Outras referências incluídas: `ref_rafael_clean.wav`, `ref_rogerio.wav`, `ref_rafael.wav`.
- **Usar sua própria voz**: coloque um `.wav` limpo (10–15 s, uma pessoa falando, sem música/ruído) em `models/xtts/` e aponte `xtts_speaker_wav` para o nome do arquivo.
- O áudio passa por normalização + limitador suave (só picos) para não distorcer.

## Modelos e downloads

| Componente | O que é | Como obtém |
|---|---|---|
| Whisper (`large-v3-turbo`) | Transcrição de voz | Baixa automaticamente no primeiro uso (`models/`) |
| XTTS-v2 | Voz clonada | Baixa automaticamente (`%LOCALAPPDATA%\tts`) |
| Kokoro / Canora | Vozes locais de reserva (opcional) | Colocar em `models/kokoro/` e `models/canora/` |
| SmolVLM-500M | Visão da tela (opcional) | Baixa do Hugging Face na primeira execução |
| Embeddings do cérebro | Busca semântica local (opcional) | `models/brain/minilm/` |
| Ollama `qwen2.5:7b` | LLM local reserva (opcional) | `ollama pull qwen2.5:7b` |

## Estrutura do projeto

```text
.
├─ jarvis.py                 # núcleo: escuta, Whisper, roteamento, TTS, ações
├─ xtts_worker.py            # worker XTTS-v2 na GPU (processo separado)
├─ jarvis_supervisor.py      # mantém o Jarvis vivo + modo jogo
├─ vram_release.py           # libera/mede VRAM no modo jogo (Ollama)
├─ overlay.py                # painel flutuante (status/legendas/mídia)
├─ pointer_overlay.py        # halo do ponteiro
├─ pc_control.py             # mouse, teclado, janelas, volume, UIA, screenshot
├─ browser_control.py        # controle do navegador via CDP (vídeo/mensagens)
├─ screen_ocr.py             # OCR local da tela
├─ vision_worker.py          # visão local (SmolVLM)
├─ brain.py                  # cérebro local (Q&A com embeddings ONNX)
├─ local_calc.py             # cálculos locais
├─ jarvis_tools/             # ferramentas MCP (Spotify, apps, tela, timers, clima...)
├─ jarvis_mcp.py             # servidor MCP que expõe jarvis_tools ao OpenCode
├─ lembretes_agendados.py    # lembretes por horário
├─ voz_voicestudio.py        # integração opcional VoxCPM2 (desligada por padrão)
├─ .opencode/agents/jarvis.md# agente de voz (copiar para o OpenCode)
├─ config.json               # configuração
├─ opencode.json             # exemplo de config MCP para o OpenCode
├─ instalar.bat / start_jarvis.bat / stop_jarvis.bat / status_jarvis.bat
├─ chat_jarvis.bat / jarvis_chat.py # chat com o Jarvis pelo CMD/terminal
├─ escolher_audio.cmd / testar_mic.bat / escolher_cor.cmd
├─ models/xtts/              # referências de voz (.wav)
└─ tests/                    # testes do roteador/comportamento
```

## Solução de problemas

- **Não ativa com “Jarvis”**: rode `escolher_audio.cmd`, confirme o microfone certo em `config.json`, teste com `testar_mic.bat`, ajuste `wake_threshold`/`min_rms`/`vad_threshold`.
- **Ativa sozinho / pega ruído**: aumente `min_rms` ou `wake_threshold`; verifique o microfone padrão do Windows.
- **Sem voz / voz falhando**: confira `tts_engine` no `config.json`; XTTS precisa de dependências/GPU compatível (ou use `edge`/`sapi` como teste). Veja `logs/`.
- **OpenCode não responde**: confirme que o `opencode` está instalado/logado e que você copiou `jarvis.md` e o `opencode.json` (com `SEU_USUARIO` ajustado).
- **Ollama não responde**: abra o Ollama e rode `ollama pull qwen2.5:7b`.
- **Controle do navegador não funciona**: abra Chrome/Edge com `--remote-debugging-port=9222`.
- **Lento na primeira vez**: normal (download/carregamento de modelos). Depois fica mais rápido.

Logs: `logs/jarvis.log` e `logs/supervisor.log`.

## Segurança e privacidade

- **Nunca** versione chaves/tokens. Guarde em `%APPDATA%\Jarvis\` ou `%USERPROFILE%\.config\opencode\`.
- `brain.json`, `memoria.md`, `contexto_recente.json` e `state.json` são dados pessoais locais (no público vêm vazios/ignorados).
- O agente de voz é configurado para não mexer na própria pasta do Jarvis/config do OpenCode.

## Créditos e licença

- Código: **MIT** (veja `LICENSE`).
- XTTS-v2 / coqui-tts: Coqui Public Model License (CPML) — **uso não comercial** (confira a licença do modelo).
- Vozes de referência em `models/xtts/*.wav`: trechos LibriVox (domínio público).
- Whisper/faster-whisper, Kokoro, Canora, Edge TTS, OpenCode, PySide6 e demais libs: licenças próprias.

---

## Prompt para uma IA instalar/configurar por você

Copie e cole o prompt abaixo no ChatGPT/Copilot/OpenCode (ou outra IA com acesso ao seu PC/terminal). Ajuste os campos no final:

```text
Você está no meu Windows 11. Quero instalar e configurar o projeto “Jarvis do MesGake” (assistente de voz em pt-BR) que eu já clonei/baixei nesta pasta.

Faça passo a passo, explicando o que está fazendo, e NÃO exponha nem versione segredos (chaves/tokens devem ficar em %APPDATA%\Jarvis ou %USERPROFILE%\.config\opencode).

1) Confirme os pré-requisitos:
   - Python 3.12 instalado (py -3.12 --version). Se não tiver, me avise.
   - Se houver GPU NVIDIA (nvidia-smi), use instalação com CUDA.
2) Crie o .venv em Python 3.12 e instale as dependências do requirements.txt.
   - Se houver NVIDIA, instale torch==2.6.0 torchaudio pelo índice https://download.pytorch.org/whl/cu124.
3) Me ajude a configurar config.json:
   - definir input_device/output_device (rode escolher_audio.cmd ou liste dispositivos).
   - manter tts_engine=xtts (ou sugerir edge/sapi se meu PC não tiver GPU).
   - ajustar morning_city e outras preferências que eu pedir.
4) Configure o OpenCode (se eu tiver instalado):
   - copiar .opencode/agents/jarvis.md para %USERPROFILE%\.config\opencode\agents\jarvis.md
   - copiar opencode.json para %USERPROFILE%\.config\opencode\opencode.json
   - substituir SEU_USUARIO pelo meu usuário real do Windows nos caminhos.
   - NÃO colocar chaves no repositório; se eu quiser NVIDIA NIM, colocar a chave em %USERPROFILE%\.config\opencode\nvidia.key e referenciar por {file:...}.
5) (Opcional) Se eu usar Ollama, verifique se está rodando e puxe qwen2.5:7b.
6) Inicie com start_jarvis.bat, verifique status_jarvis.bat/logs e me diga como testar (“Jarvis, que horas são?”).
7) Se der erro, leia logs/jarvis.log e corrija. Não apague meus arquivos pessoais.

Meu usuário do Windows é: [PREENCHA AQUI]
Quero voz: [xtts/canora/kokoro/edge/sapi]
Tenho GPU NVIDIA? [sim/não]
Quero configurar OpenCode agora? [sim/não]
```

## Mídia: gerar fotos/vídeos e editar vídeos

Ferramentas opcionais do `jarvis_tools` (o agente do OpenCode as usa automaticamente quando você pedir):

- **`generate_image`** — gera foto/imagem grátis e sem chave (Pollinations Classic). Salva em `Pictures\Geradas`; o agente devolve `[[MIDIA: caminho | título]]` para o painel mostrar a imagem.
- **`generate_video`** — gera vídeo curto com IA grátis (LTX-Video Distilled no Hugging Face Space `Lightricks/ltx-video-distilled`, via `gradio_client`, sem chave; 1 a 8 s, padrão 2 s; ~10-120 s; cota anônima diária). Salva em `Videos\Gerados`.
- **`edit_video`** — edita vídeos localmente com FFmpeg: remove silêncio, reenquadra em 9:16/16:9/1:1/4:5 etc., ajusta resolução (1080p/720p/480p) e FPS, legendas automáticas (Whisper local) ou SRT, trilha sonora, zoom dinâmico e cortes de início/fim. Nunca sobrescreve o original; salva em `Videos\Editados\<nome>_EDITADO.mp4`.
- **Qualidade e cota:** `generate_image` usa o modelo **FLUX** do Pollinations Classic, recorta a marca d'água e ajusta a proporção; limite grátis ~1 imagem a cada 45 s (espera e repete sozinho). Para vídeo, se a cota anônima diária do ZeroGPU (~2 min/dia) acabar, use **`video_from_images`** (Ken Burns local via FFmpeg, ilimitado, sem GPU) ou defina `HF_TOKEN` de uma conta HF grátis (~5 min/dia).
- **Para funcionar:** instale o `gradio_client` (`pip install -r requirements.txt`) e tenha o **FFmpeg** disponível — coloque `ffmpeg.exe` e `ffprobe.exe` em `tools\ffmpeg\bin\` na pasta do Jarvis (veja https://www.gyan.dev/ffmpeg/builds/ , build essentials) ou instale no PATH (`winget install Gyan.FFmpeg`). Sem FFmpeg, `edit_video` avisa; imagem e vídeo continuam funcionando.
