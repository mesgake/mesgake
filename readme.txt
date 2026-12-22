JARVIS - ASSISTENTE DE VOZ PARA WINDOWS (pt-BR)
=================================================

Assistente de voz que ouve "Jarvis", entende por Whisper, executa comandos
locais no PC e conversa usando o OpenCode (com IA local de reserva). Fala com
voz XTTS-v2 local (referencia ref_rogerio_clean.wav), com Kokoro, Canora,
Edge TTS e SAPI como reserva. Detalhes completos no README.md.

REQUISITOS
- Windows 11 64 bits
- Python 3.12
- GPU NVIDIA recomendada (XTTS-v2 + Whisper na GPU; ~6 GB de VRAM)

INSTALACAO RAPIDA
1) Clone o repositorio:
   git clone https://github.com/mesgake/mesgake.git Jarvis
   cd Jarvis
2) Rode:
   instalar.bat
   (cria o .venv, instala requirements.txt e PyTorch CUDA quando ha GPU NVIDIA)
3) Escolha microfone/alto-falante:
   escolher_audio.cmd
4) Configure o OpenCode (opcional para o cerebro na nuvem):
   - copie .opencode\agents\jarvis.md para %USERPROFILE%\.config\opencode\agents\
   - copie opencode.json para %USERPROFILE%\.config\opencode\opencode.json
     e troque SEU_USUARIO pelo seu usuario do Windows
5) Inicie:
   start_jarvis.bat
   e diga "Jarvis" seguido do pedido.

CONTROLE
- start_jarvis.bat  -> inicia em segundo plano
- stop_jarvis.bat   -> para o Jarvis
- status_jarvis.bat -> processos e ultimas linhas do log
- testar_mic.bat / escolher_audio.cmd / escolher_cor.cmd

PRIVACIDADE
- Chaves e tokens ficam fora do repositorio (%APPDATA%\Jarvis e
  %USERPROFILE%\.config\opencode).
- brain.json, memoria.md e contexto_recente.json vem vazios na versao publica.

LICENCA
- Codigo sob MIT (LICENSE). XTTS-v2/coqui-tts: Coqui Public Model License
  (uso nao comercial). Vozes de referencia: LibriVox (dominio publico).
