---
id: task-1
title: Integração do task-trail com plugins de terceiros
status: To Do
assignee: []
created_date: '2026-11-27 15:59'
labels: [task-trail]
dependencies: []
priority: low
child_of: ''
related_to: []
SP-spec: ''
SP-plans: []
---

## Description

Why: o `task-trail` foi pensado para trabalhar junto ao Superpowers. Na primeira versão ele só
**tolera a ausência** do Superpowers (os campos `SP-*` ficam vazios ou apontam para a spec/plano
que o projeto usar), sem reconhecer outros plugins de fluxo. Queremos que ele possa se integrar a
plugins de terceiros parecidos, detectando se estão instalados, de um jeito que contribuições por
PR sejam fáceis de fazer e de manter integradas ao projeto.

Hipótese inicial (a validar na análise): detectar o plugin pelas skills que o agente vê
disponíveis na sessão, em vez de ler arquivos internos de instalação do Claude Code; e descrever
cada integração num arquivo próprio da skill (como detectar, que momentos do fluxo atualizam a
task, que campos preencher), para que um PR de integração seja um arquivo novo e uma linha numa
tabela.

Open: os campos `SP-spec`/`SP-plans` devem ganhar nomes neutros (ex.: `spec`/`plans`)? Isso
afeta backlogs existentes e leitores do formato, como o Task Viewer.
Open: o que fazer quando mais de um plugin de fluxo estiver instalado ao mesmo tempo.
Open: que teste uma integração precisa passar para ser aceita (subagente do
`superpowers:writing-skills`?).

## Acceptance Criteria

- [ ] #1 Existe uma decisão registrada sobre como o `task-trail` detecta um plugin de fluxo instalado
- [ ] #2 Existe uma decisão registrada sobre onde e em que formato cada integração é descrita
- [ ] #3 A decisão sobre os nomes dos campos `SP-*` está registrada, com o impacto em backlogs existentes
- [ ] #4 A documentação do plugin explica como contribuir uma nova integração por PR
- [ ] #5 A integração com o Superpowers segue o mesmo formato das demais

## Implementation Steps

TBD — needs analysis
