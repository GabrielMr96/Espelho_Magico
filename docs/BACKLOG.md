# Backlog do Orquestrador Espelho Mágico

> **Regra de governança:** A cada release ou hotfix, os itens resolvidos devem ser movidos para a seção `Concluídos` com a versão e data, e qualquer novo bug encontrado em produção entra aqui com novo ID `BL-XXX` antes de virar gambiarra pontual.

**Legenda de status:** `[ ] Pendente` · `[~] Em andamento` · `[x] Concluído — vX.Y.Z`

---

## P0 — Operacional / Virada `01/01/2027`

- [ ] **BL-001** — Subir as 11 capas novas (Neo-Pulp 2027) em `assets/capas/` na virada de `01/01/2027` e virar o campo de temporada no painel do Spotify (`T3` nos 9 programas PT-BR, `S2` no `The Out of Order Dispatch`).
- [ ] **BL-002** — Validar estreia em produção da Onda 2 restante (`Ata de Reunião` e `Alucinação Sintética`) + virada automática `T3 #1` / `S2 #1` em `01/01/2027`.

---

## P1 — Bugs de raiz flagrados em produção (`28/12`–`29/12`)

- [ ] **BL-003 (QA / Auto-reparo temporal)** — No `Fechamento #203`, o QA acertou 3 erros de `contradicao_temporal` (`2024` no lugar de `2026` em Euro, Ouro e Milho), mas o auto-reparo foi rejeitado pela trava anti-omissão (`omitiu número(s): 2024`). A trava deve isentar números explicitamente apontados como incorretos em `contradicao_temporal`.
- [ ] **BL-004 (QA falso positivo D-1 no Fechamento)** — No `Fechamento #203` (terça `29/12`), o QA marcou `contradicao_temporal` por dizer `"O Ibovespa encerrou a segunda-feira"`. Em edições matinais do `Fechamento de Caixa`, o último pregão fechado é legitimamente o dia útil anterior (`D-1`).
- [ ] **BL-005 (Hierarquia promovendo `###` de continuação)** — No `Fechamento #203`, `### Destaques nacionais e globais` (continuação da matéria de M&A) foi promovido para `##` por `interseção=0.00`. Impedir promoção de subcabeçalhos genéricos de continuidade (`Destaques nacionais e globais`, `Reações internacionais`, `Impacto no mercado`, etc.).
- [ ] **BL-006 (Unificação `D-1 Noite` + `D` com contradição temporal/duplicata)** — No `Boletim #364`, unificar `28/12 Noite` + `29/12` colou dois relatos sobrepostos da capa de Cuba (`"madrugada de hoje"` + `"prepara carta"` seguidos de `"madrugada de ontem"` + `"publicou carta"`). Ancorar referências relativas na data da edição final e fundir o mesmo evento sem repetir parágrafos.
- [ ] **BL-007 (Poda de `Quick Picks` / `Giro` clickbait sem dado concreto)** — No `Dispatch #108`, os 7 bullets de `## Quick Picks` passaram como teaser sem fato/número (ex.: *"one specific, seemingly outdated item in a hotel room"*, PIB/água de IA sem valor). Endurecer detector de bullet teaser/clickbait sem dado verificável e remover a seção se ficar vazia.
- [ ] **BL-008 (Promoção `### Runner-up:` e prefixo `US$`/`CA$` no EN)** — No `Dispatch #108`, `### Runner-up: Tinned Fish` seguiu preso como `###` sob `Physical Media` e `\$1 billion` saiu sem prefixo `US$`.
- [ ] **BL-009 (Resiliência de `p1_acima_120_chars` no `spotify_copy.py`)** — No `Fechamento #203`, o copy inteiro foi descartado por 3 caracteres no P1 (`123/120`). Reforçar instrução no retry com contagem exata de caracteres excedidos e avaliar fallback/corte seguro para não desperdiçar copy válido por excesso mínimo.
- [ ] **BL-010 (Saneamento de termos banidos em títulos `##`)** — No `Controle Quebrado #321`, `"ecossistema"` escapou dentro do título `##` (hoje o saneamento limpa só a prosa).
- [ ] **BL-011 (Aliases de empresas B3 no `Fechamento`)** — No `Fechamento #203`, `Brava Energia` saiu grafado como `Bravo`. Adicionar mapa de normalização de nomes/tickers da B3.

---

## P2 — Arquitetura / Pós-virada

- [ ] **BL-012 (Onda 3 no `extrator_v7.py` + fatiamento `>18k`)** — Migrar `Boletim Fora de Ordem`, `Fechamento de Caixa` e `The Out of Order Dispatch` para `v7` (resolve pela raiz boa parte do legado `v6.x`) com suporte estruturado para indicadores/bolsas e EN-CA, seguido de aposentadoria do legado `v6.x`.
- [ ] **BL-013 (Modularização de `consolidacao.py`)** — Extrair `texto_utils.py` para reduzir o tamanho do módulo (~11k linhas).
- [ ] **BL-014 (Capas por temporada no `pos_producao.py`)** — Suporte opcional a subpastas de temporada (`assets/capas/t3/`, `assets/capas/s2/`) para transições futuras sem sobrescrever capas no meio do ano.
- [ ] **BL-015 (Blindagem de direção de prompt no áudio)** — Revisar trechos que o NotebookLM ocasionalmente lê literalmente no ar (`"Corte seco pro giro rápido"`, `"respeito frio agora"`) e reforçar trava contra `"mecânica"`.

---

## Concluídos

*(vazio por enquanto — a cada versão futura, mover os IDs resolvidos para cá com a tag da versão e data).*
