# AGENTS.md: regras do projeto Jarvis (leia antes de qualquer tarefa)

Este arquivo fica na raiz do projeto `Jarvis` e vale para toda sessão de desenvolvimento do OpenCode nesta pasta. O dono é o usuário ("o chefe"). Fale com ele em português do Brasil, de forma direta.

## O que é o projeto

Assistente de voz para Windows 11 (Python 3.12; GPU NVIDIA recomendada para XTTS e Whisper). Fluxo: palavra de ativação ("Jarvis") → Whisper → comandos locais → cérebro (OpenCode na nuvem; IA local quando o crédito acaba) → voz (XTTS-v2, com Kokoro, Edge e SAPI de reserva) → overlay.

Arquivos principais (procure por nome de função, os números de linha mudam):
- `jarvis.py`: loop de escuta, roteamento (`local_command`, `llm_route`, `run_local_action`, `handle_transcript`), chamada ao OpenCode (`run_opencode`), fallback para a IA local (`is_quota_text`, `oc_primary_now`), vigia do microfone (`_mic_health`).
- `pc_control.py`: mouse, teclado, janelas, UI Automation (`click_element`), apps, mídia.
- `brain.py`: cache de respostas. `overlay.py`: interface. `jarvis_supervisor.py`: modo jogo.
- `config.json`: configuração. `memoria.md`: preferências do chefe (mantido pelo próprio Jarvis).
- `.opencode/agents/jarvis.md`: instruções do **agente de voz** (o que roda quando o chefe fala). Ele é copiado para `%USERPROFILE%\.config\opencode\agents\jarvis.md`, e é essa cópia global que de fato roda.

## Regras de ouro (não negociáveis)

1. **Nunca diga que fez sem ter feito e conferido.** Toda ação devolve `ok` e uma evidência. Se não deu para conferir, diga isso.
2. **Se não souber ou faltar dado, pergunte** em uma frase curta, em vez de chutar.
3. **Interprete pelo sentido.** A transcrição por voz erra ("radio ativa" = Radioactive).
4. Fala do Jarvis: curta (1 frase para ação, até 3 para conversa), em português do Brasil, "chefe", sem markdown, listas, links ou emojis.
5. Programar, instalar, configurar ou mexer no sistema **executa direto, sem pedir confirmação** (o chefe pediu). Só ações destrutivas fora do comum (apagar arquivos importantes sem pedido, contas/senhas) pedem confirmação.
6. **Nunca commite segredos** (tokens, Client IDs, chaves, `.env`). Use variáveis de ambiente ou `%APPDATA%\Jarvis\`.
7. Não quebre o que funciona: fallback para a IA local, vigia do microfone, modo jogo, bom dia, voz.
8. Latência: comando simples em menos de 1,5 s; resposta da IA local em menos de uns 6 s. VRAM dividida com Whisper e XTTS.

## Escada de capacidade

- **Nível 0:** comandos determinísticos, sem IA (volume, pausar, abrir e fechar app, timers).
- **Nível 1:** IA local com ferramentas. **Toda ação** precisa funcionar aqui.
- **Nível 2:** nuvem (OpenCode), para raciocínio pesado e programar, enquanto houver crédito.
- Sem crédito, o nível 1 assume sozinho. Se o pedido realmente precisar da nuvem, o Jarvis avisa com honestidade, faz a parte possível e guarda o resto numa lista de pendências.
- A opção `force_no_cloud: true` no `config.json` desliga o nível 2, para testar tudo sem nuvem.

## Histórico: o bug do fallback (não repita)

Quando o crédito do OpenCode acabou, o Jarvis não caiu para a IA local. Causas: `opencode_primary: true` pulava toda a camada local; o fallback só disparava para textos de erro exatos; e o fallback era só um chat sem ferramentas. Foi corrigido com `is_quota_text`, `oc_primary_now()` e o fallback em `run_opencode`. Qualquer mudança nessa área precisa passar pelo teste "OpenCode sempre falha + `force_no_cloud: true`". O texto real do erro do OpenCode Go ainda precisa ser confirmado no `logs\jarvis.log`.

## Contrato das ferramentas (`jarvis_tools/`, expostas por servidor MCP)

Toda ferramenta devolve `{"ok": bool, "detail": str, "evidence": ...}`. Se a lista abaixo mudar durante a Fase 0, atualize também o `tests/testes_pt_br.jsonl` e o `docs/agente_jarvis_NOVO.md`.

| Ferramenta | Parâmetros |
|---|---|
| `spotify_play` | `query` (texto), `kind`: `track` \| `artist` \| `album` \| `playlist` \| `liked` \| `auto` (padrão) |
| `media_control` | `action`: `play` \| `pause` \| `toggle` \| `next` \| `previous` \| `now_playing` |
| `set_volume` | `level` (0 a 100) ou `delta` (inteiro) ou `mute` (booleano) |
| `open_app`, `close_app` | `name` |
| `web_search` | `query`, `summarize` (padrão verdadeiro; devolve resumo e fontes) |
| `get_weather` | `city` (opcional; padrão: cidade detectada) |
| `set_timer` | `seconds`, `label` (opcional) |
| `add_reminder` | `text`, `when` (hora, "amanhã", "+2h"...) |
| `take_note`, `search_notes` | `text` / `query` |
| `read_screen` | `question` (opcional) |
| `system_status` | `what`: `cpu` \| `ram` \| `gpu` \| `disk` \| `battery` |

Pedidos que não são ferramenta: conversa e conhecimento estável (`none`), pergunta de esclarecimento (`perguntar`), ação sensível (`confirmar`).

## Comandos úteis

- Compilar: `python -m py_compile jarvis.py pc_control.py`
- Teste por texto, sem voz (a criar na Fase 1): `python jarvis.py --selftest "toca Radioactive"`
- Avaliar um modelo local no conjunto de testes: `tests/testes_pt_br.jsonl` (uma linha por caso; campos `fala`, `esperado.ferramenta`, `esperado.args`, `categoria`, `nota`). Meça: acerto da ferramenta, acerto dos argumentos, quanto chamou ferramenta à toa (categoria `conversa_sem_ferramenta`), latência e VRAM.
- Parar e ligar: `stop_jarvis.bat` e `start_jarvis.bat`. Logs em `logs\jarvis.log`.

## O que NÃO fazer

- Não reescreva o `jarvis.py` inteiro. Extraia por partes e teste a cada passo.
- Não instale o OpenJarvis no `.venv` do Jarvis (conflito de versões). Use um venv separado.
- Não mude `opencode_primary`, o modelo da nuvem ou as permissões do agente de voz sem avisar o chefe.
- Não instale habilidades de terceiros sem ler o código e avisar o chefe.
- Não marque uma tarefa como pronta sem compilar, rodar o teste e fazer um commit.
- O agente de voz **não pode** editar a pasta do Jarvis nem `.config\opencode`. Esta sessão de desenvolvimento pode, e deve fazer commit antes e depois de cada etapa.

## Definição de pronto

Compila, passa no `--selftest`, não aumenta a latência dos comandos simples, funciona com `force_no_cloud: true`, não deixa segredo no repositório (`git grep`), e o chefe recebeu um resumo curto do que mudou.
