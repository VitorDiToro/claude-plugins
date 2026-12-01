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
O objetivo é gastar menos do limite de uso do Claude. O que mais consome tokens hoje é o Claude
lendo logs, saídas longas de comandos e documentação longa local (repositório, man pages, PDF,
LaTeX, coleções de `.md`). O plugin faz o modelo local ler esse material e devolver ao Claude só a
resposta ao que ele procura. Programação continua com o Claude.

2026-12-01: o foco mudou. A primeira versão tinha como objetivo principal trabalho de segurança
(validador de escopo, execução autônoma); o usuário decidiu abandonar essa parte e manter só a
economia de tokens.

Abordagem escolhida: plugin do Claude Code com servidor MCP + skill. A ferramenta principal roda
o comando ela mesma e devolve a resposta do modelo local (escolha do usuário), sem filtrar
comandos (o usuário aceitou o risco). Sem o modelo local no ar, o Claude segue como se o plugin
não existisse.

## Acceptance Criteria

- [ ] #1 O plugin instala pelo marketplace `ditoro-plugins` e o Claude Code sobe o servidor MCP sozinho
- [ ] #2 O Claude roda um comando pelo plugin e recebe só a resposta do modelo local, com o código de saída e o caminho da saída completa
- [ ] #3 O Claude aponta arquivos ou pastas (texto, PDF, LaTeX, `.md`, documentos convertíveis) e recebe só a resposta, sem o conteúdo passar pelo contexto dele
- [ ] #10 O Claude pede um resultado longo (resumo, tradução) e o modelo local o grava direto em arquivo, sem o texto passar pelo Claude
- [ ] #4 Com o modelo local fora do ar, o Claude recebe o que receberia sem o plugin e não precisa rodar o comando de novo
- [ ] #5 A skill orienta quando delegar, quando não (programação; conteúdo já no contexto) e a conferir as linhas citadas antes de agir
- [ ] #6 Um documento de pré-requisitos lista as ferramentas usadas e recomendadas, e o status do plugin mostra o que falta
- [ ] #7 O mesmo servidor MCP funciona no Codex, opencode ou Kilo, com tempos limite altos já documentados
- [ ] #8 Testes automáticos cobrem execução, saída pequena, divisão em partes, conversão de arquivos e o modelo fora do ar
- [ ] #9 Nenhum texto do plugin descreve o modelo com rótulos que acionem travas de outros agentes

## Implementation Steps

1. Remover a parte de segurança do código já feito.
2. Ferramenta que roda o comando e entrega a resposta do modelo local, com registro.
3. Leitura de pastas e de documentos convertíveis, com divisão em partes.
4. Skill com as regras de delegação e de conferência.
5. Empacotar como plugin, documentar pré-requisitos e outros agentes (bilíngue).
6. Testar no Claude Code e num segundo agente.
