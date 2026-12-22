---
name: Adicionar ferramenta ao Jarvis
description: Use quando o chefe pedir algo que o Jarvis ainda não sabe fazer, ou ao criar qualquer ferramenta nova em jarvis_tools. Passo a passo para criar, testar e registrar uma habilidade.
---

# Adicionar uma ferramenta ao Jarvis

Siga na ordem. Não pule a verificação nem o teste.

1. **Defina o contrato.** Nome em `snake_case` (verbo + objeto), descrição de uma frase em português que diga *quando usar*, parâmetros com tipos e valores permitidos (JSON schema). Evite parâmetros demais: modelo local pequeno erra ferramenta com muitos campos.
2. **Implemente em `jarvis_tools/`.** Uma função por habilidade. Retorno sempre `{"ok": bool, "detail": str, "evidence": ...}`. Sem `print` e sem segredos no código. Erros viram `ok: false` com `detail` legível em uma frase, nunca exceção solta.
3. **Verifique o resultado de verdade.** Depois de agir, confira o efeito (por exemplo, mídia do Windows, título da janela, retorno da API) e coloque a prova em `evidence`. Sem prova, `ok` não pode ser verdadeiro.
4. **Registre no servidor MCP** (`jarvis_tools`) e confira que o OpenCode e a IA local enxergam a ferramenta com a mesma descrição.
5. **Escreva casos de teste.** Acrescente em `tests/testes_pt_br.jsonl` pelo menos 5 falas reais em português (com 1 ou 2 erros de transcrição) e 2 falas parecidas que **não** devem chamar a ferramenta. Formato: `{"id", "fala", "esperado": {"ferramenta", "args"}, "categoria", "nota"}`.
6. **Atualize a documentação.** A tabela de contrato no `AGENTS.md` e a lista de ferramentas no `docs/agente_jarvis_NOVO.md` (e depois no agente de voz instalado, com aviso ao chefe).
7. **Rode:** `python -m py_compile` nos arquivos alterados, o `--selftest` com 2 falas e o conjunto de testes. Compare a taxa de acerto com a anterior; se piorar, a descrição da ferramenta está confusa: reescreva.
8. **Ação no sistema?** Execute direto (programar, instalar, configurar, mexer em arquivos), sem pedir confirmação. Só peça confirmação em ações destrutivas fora do comum (apagar arquivos importantes sem pedido, contas/senhas).
9. **Commit** com uma mensagem que diga a ferramenta e o teste. Resuma ao chefe em duas frases o que o Jarvis aprendeu a fazer.
