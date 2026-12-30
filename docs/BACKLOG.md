# Backlog do Orquestrador Espelho Mágico

> **Regra de governança:** A cada release ou hotfix, os itens resolvidos devem ser movidos para a seção `Concluídos` com a versão e data, e qualquer novo bug encontrado em produção entra aqui com novo ID `BL-XXX` antes de virar gambiarra pontual.

**Legenda de status:** `[ ] Pendente` · `[~] Em andamento` · `[x] Concluído — vX.Y.Z`

---

## P0 — Operacional / Virada `01/01/2027`

- [ ] **BL-001** — Subir as 11 capas novas (Neo-Pulp 2027) em `assets/capas/` na virada de `01/01/2027` e virar o campo de temporada no painel do Spotify (`T3` nos 9 programas PT-BR, `S2` no `The Out of Order Dispatch`).
- [~] **BL-002** — Validar estreia em produção da Onda 2 restante (`Ata de Reunião #143` validada com `QA 0/0` em `29/12/2026`, restando apenas `Alucinação Sintética`) + virada automática `T3 #1` / `S2 #1` em `01/01/2027`.

---

## P1 — Bugs de raiz flagrados em produção (`28/12`–`30/12`)

- [ ] **BL-003 (QA / Auto-reparo temporal)** — No `Fechamento #203`, o QA acertou 3 erros de `contradicao_temporal` (`2024` no lugar de `2026` em Euro, Ouro e Milho), mas o auto-reparo foi rejeitado pela trava anti-omissão (`omitiu número(s): 2024`). A trava deve isentar números explicitamente apontados como incorretos em `contradicao_temporal`.
- [ ] **BL-004 (QA falso positivo D-1 no Fechamento)** — No `Fechamento #203` (terça `29/12`), o QA marcou `contradicao_temporal` por dizer `"O Ibovespa encerrou a segunda-feira"`. Em edições matinais do `Fechamento de Caixa`, o último pregão fechado é legitimamente o dia útil anterior (`D-1`).
- [ ] **BL-005 (Hierarquia promovendo `###` de continuação)** — No `Fechamento #203`, `### Destaques nacionais e globais` (continuação da matéria de M&A) foi promovido para `##` por `interseção=0.00`. Impedir promoção de subcabeçalhos genéricos de continuidade (`Destaques nacionais e globais`, `Reações internacionais`, `Impacto no mercado`, etc.).
- [ ] **BL-006 (Unificação `D-1 Noite` + `D` com contradição temporal/duplicata)** — No `Boletim #364`, unificar `28/12 Noite` + `29/12` colou dois relatos sobrepostos da capa de Cuba (`"madrugada de hoje"` + `"prepara carta"` seguidos de `"madrugada de ontem"` + `"publicou carta"`); no `Boletim #365` (`29/12 Noite` + `30/12`), repetiu dois blocos da sessão da ONU/Cuba, deixou um `### Outros fatos marcantes do período` órfão dentro da matéria de Cuba e preservou tempo relativo da noite anterior (`"hoje"`/`"ontem"` na nota da Magalu). Ancorar referências relativas na data da edição final e fundir o mesmo evento sem repetir parágrafos.
- [ ] **BL-007 (Poda de `Quick Picks` / `Giro` clickbait sem dado concreto)** — No `Dispatch #108`, os 7 bullets de `## Quick Picks` passaram como teaser sem fato/número (ex.: *"one specific, seemingly outdated item in a hotel room"*, PIB/água de IA sem valor). Endurecer detector de bullet teaser/clickbait sem dado verificável e remover a seção se ficar vazia.
- [ ] **BL-008 (Promoção `### Runner-up:` e prefixo `US$`/`CA$` no EN)** — No `Dispatch #108`, `### Runner-up: Tinned Fish` seguiu preso como `###` sob `Physical Media` e `\$1 billion` saiu sem prefixo `US$`; no `Dispatch #109`, `### Runner-up: South Korea's "Dopamine Sites"` também permaneceu como `###` embaixo de outra matéria e valores `\$52 bi`/`\$1 bi`/`\$6.4 bi` saíram sem prefixo `US$`/`CA$`.
- [ ] **BL-009 (Resiliência de `p1_acima_120_chars` no `spotify_copy.py`)** — No `Fechamento #203`, o copy inteiro foi descartado por 3 caracteres no P1 (`123/120`). Reforçar instrução no retry com contagem exata de caracteres excedidos e avaliar fallback/corte seguro para não desperdiçar copy válido por excesso mínimo.
- [ ] **BL-010 (Saneamento de termos banidos em todos os headings `##`/`###` e plurais na prosa)** — Além de `"ecossistema"` em `##` (`Controle Quebrado #321`), `"bastidores"` escapou em `### Regras rígidas de sigilo e relatos de bastidores` no `Controle Quebrado #322` mesmo após ser substituído na prosa, e o plural `"mecânicas"` furou o saneamento na prosa do `Controle Quebrado #323` (*"mecânicas de decoração de interiores"*). Estender a limpeza para todos os cabeçalhos `##`/`###` e flexões plurais.
- [ ] **BL-011 (Aliases de empresas B3 no `Fechamento`)** — No `Fechamento #203`, `Brava Energia` saiu grafado como `Bravo`. Adicionar mapa de normalização de nomes/tickers da B3.

---

## P2 — Arquitetura / Pós-virada

- [ ] **BL-012 (Onda 3 no `extrator_v7.py` + fatiamento `>18k`)** — Migrar `Boletim Fora de Ordem`, `Fechamento de Caixa` e `The Out of Order Dispatch` para `v7` (resolve pela raiz boa parte do legado `v6.x`) com suporte estruturado para indicadores/bolsas e EN-CA, seguido de aposentadoria do legado `v6.x`.
- [ ] **BL-013 (Modularização de `consolidacao.py`)** — Extrair `texto_utils.py` para reduzir o tamanho do módulo (~11k linhas).
- [ ] **BL-014 (Capas por temporada no `pos_producao.py`)** — Suporte opcional a subpastas de temporada (`assets/capas/t3/`, `assets/capas/s2/`) para transições futuras sem sobrescrever capas no meio do ano.
- [ ] **BL-015 (Blindagem de direção de prompt e identidade no áudio/vídeo curto)** — Revisar trechos que o NotebookLM ocasionalmente lê literalmente no ar (`"Corte seco"` / `"Cortando seco"` no `Gol Contra #235`, `"Corte seco pro giro rápido"`, `"respeito frio agora"`, `"bomb question"` no `Dispatch #108`), reforçar trava contra `"mecânica"` e blindar o fecho dos cortes curtos (o 1º corte curto do `Boletim #365` errou o nome do programa no encerramento, falando `"Mercado, edição 365"` em vez de `"Boletim Fora de Ordem"`).
- [ ] **BL-016 (Tempo verbal em retrospectivas na `v7`)** — Na `Ata de Reunião #143` (`29/12`), o bloco da Apple preservou futuro de notícia antiga (*"Tim Cook deixará o cargo em setembro de 2026"*), induzindo os hosts a lerem no presente/futuro. Ancorar verbos de datas já passadas no pretérito em edições de retrospectiva.
- [ ] **BL-017 (Achatar `###` genéricos no Giro independentemente da contagem/programa)** — Na `Ata de Reunião #143`, `### Mais Notas de Negócios` escapou porque o Giro fechou com 10 bullets (`> 9`); na rodada de `30/12`, subtítulos amplos/genéricos (`### Negócios e Mercado`, `### Tecnologia e Segurança`, `### Inteligência Artificial`) também continuaram escapando no Giro de `Fechamento #204`, `Hackeando #245` (7 itens) e `Pipoca #323`. Remover `###` genéricos no Giro independentemente da contagem.
- [ ] **BL-018 (Bullet *evergreen* sem fato concreto no Giro RSS `v7`)** — No `Hackeando o Problema #244`, o bullet de `Data Centers` passou sem número nem evento específico (texto genérico sobre aumento de energia por IA). Endurecer filtro *evergreen* / fato concreto também nos itens do Giro.
- [ ] **BL-019 (Placares D-2 vazando no `Gol Contra`)** — No `Gol Contra #236` (`30/12`), `## RESULTADOS RECENTES (29/12/2026)` mesclou os 3 jogos de `29/12` com os 3 jogos de `28/12` já lidos no `#235` (`Porto`, `Celtics`, `Nuggets`). Filtrar estritamente pela data-alvo.
- [ ] **BL-020 (Grounding duplicando clube na frase)** — No `Gol Contra #236`, o Grounding injetou `(Clube)` redundante em frases que já citavam o time (ex.: `Manuel Neuer (Bayern de Munique), do Bayern de Munique`). Checar presença do clube na sentença/janela local antes de injetar.
- [ ] **BL-021 (Callback falso por título genérico e âncora deslocada)** — No `Fechamento #204`, `## Estatísticas e Curiosidades` puxou callback desconexo do `Boletim #358` só pela palavra `"Curiosidades"`; no `Hackeando #245`, o callback da `#243` (`Umber Finch`) ancorou na 2ª matéria em vez da 1ª. Ignorar termos genéricos no matcher de memória e validar sobreposição de entidades.
- [ ] **BL-022 (`lista_longa` em `Fechamento de Mercado`)** — No `Fechamento #204`, `## Fechamento de Mercado` gerou 18 bullets seguidos (aviso de QA). Subdividir deterministicamente em `### Índices`, `### Câmbio e Criptoativos` e `### Commodities e Agronegócio`.
- [ ] **BL-023 (Escape `US\$` / `R\$` vazando no Markdown)** — `US\$` vazou nos `.md` do `Hackeando #245`, `Pipoca #323` e `Controle #323`. Adicionar saneamento pós-IA para desescapar `\$` → `$`.
- [ ] **BL-024 (Falso positivo no `escopo_rss` do `Pipoca Vencida`)** — `"TV Ratings: Kennedy Center Honors Rise in Return to Sunday Berth"` foi barrado como `(game puro)`. Revisar regex/termos de games no filtro de escopo do `Pipoca Vencida`.

---

## Concluídos

- [x] **BL-025 (Rota web de `tns better work` migrada de `thejobs.com.br` para `thenews.com.br/newsletter/jobs`)** — Concluído em `30/12/2026` (hotfix cirúrgico pré-virada): corrigido `HTTP 404` em `https://thejobs.com.br/archive` atualizando `config.json` (`tipo: "thenews"`, `arquivo_url: "https://thenews.com.br/newsletter/jobs"`) e `_SLUG_URL_PARA_PREFIXO` em `espelho_magico/web_sources.py`. Confirmado que a última edição publicada de `tns better work` no portal é `#280` (`18/05/2026`), `techdrops` encerrou 2026 em `21/12/2026` e `tns business` publicou ontem (`29/12/2026`, já extraída na `Ata #143`).
