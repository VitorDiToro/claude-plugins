---
id: task-2
title: Plugin qwen-local — delegação ao modelo local
status: In Progress
assignee: []
created_date: '2026-12-01 09:17'
labels: [qwen-local]
dependencies: []
priority: medium
child_of: ''
related_to: []
SP-spec: 'docs/superpowers/specs/2026-12-01-qwen-local-design.md'
SP-plans: ['docs/superpowers/plans/2026-12-01-qwen-local.md']
---

## Description

Why: há um modelo local rodando num `llama-server` nesta máquina (API OpenAI, 128K de contexto).
O Claude Code não consegue colocá-lo na lista `/model` sem passar a conta por um proxy, mas pode
delegar tarefas a ele. Os objetivos, em ordem:

1. Trabalho de segurança em alvos próprios ou autorizados: análise de segurança e de
   infraestrutura, varredura de rede, análise de vulnerabilidades, exame de capturas e de saída
   de ferramentas, análise de amostras locais. As varreduras repetitivas consomem muitos turnos
   do Claude.
2. Economizar o limite de uso do Claude em tarefas de texto (resumos de documentos longos,
   escrita e revisão em PT-BR). Programação continua com o Claude.

Abordagem escolhida: plugin do Claude Code com servidor MCP + skill (opção C). A segurança é por
consentimento e **melhor esforço** (decisão do usuário: manter parsing, assumir risco): para as
ferramentas de rede que o validador reconhece, a execução autônoma só toca alvos dentro de um
escopo único (global, só o usuário edita), com registro de tudo. Fora do escopo ou sob
supervisão, o modelo planeja e o Claude executa pelo Bash com aprovação. O escopo limita a
autonomia do modelo, nunca o usuário. O risco residual (comandos não reconhecidos podem alcançar
a rede) está documentado no spec.

## Acceptance Criteria

- [ ] #1 O plugin instala pelo marketplace `ditoro-plugins` e o Claude Code sobe o servidor MCP sozinho
- [ ] #2 O Claude consegue delegar uma pergunta e o processamento de arquivos grandes ao modelo local
- [ ] #3 A execução autônoma checa o escopo global para as ferramentas de rede conhecidas, protege o host (escrita/sudo) e registra cada comando
- [ ] #4 A skill orienta quando delegar e quando não (programação; ir além do escopo passa pelo usuário)
- [ ] #5 O mesmo servidor MCP funciona no Codex, opencode ou Kilo
- [ ] #6 Testes automáticos cobrem a validação de escopo, de alvo e a proteção do host
- [ ] #7 Nenhum texto do plugin descreve o modelo com rótulos que acionem travas de outros agentes

## Implementation Steps

1. Servidor MCP com as ferramentas de delegação (status, ask, read_files) e de execução autônoma.
2. Validador: escopo em duas camadas, extração de alvo, proteção do host, limites e registro.
3. Skill com as regras de delegação e de segurança.
4. Empacotar como plugin, registrar no marketplace e documentar (bilíngue + outros agentes).
5. Testar no Claude Code e num segundo agente.
