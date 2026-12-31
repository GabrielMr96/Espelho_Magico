# Backlog do Orquestrador Espelho Mágico

> **Regra de governança:** A cada release ou hotfix, os itens resolvidos devem ser movidos para a seção `Concluídos` com a versão e data, e qualquer novo bug encontrado em produção entra aqui com novo ID `BL-XXX` antes de virar gambiarra pontual.

**Legenda de status:** `[ ] Pendente` · `[~] Em andamento` · `[x] Concluído — vX.Y.Z`

---

## P0 — Operacional / Virada `01/01/2027`

- [~] **BL-001** — As 11 capas novas (Neo-Pulp 2027, `*.jpeg` curtos incluindo fallback `central.jpeg`) já estão em `assets/capas/` com suporte nativo via aliases curtos em `pos_producao.py` (`v7.3.1-alpha`); resta apenas virar o campo de temporada no painel do Spotify (`T3` nos 9 programas PT-BR, `S2` no `The Out of Order Dispatch`) em `01/01/2027`.
- [~] **BL-002** — Validar estreia em produção da Onda 2 restante (`Ata de Reunião #143` validada com `QA 0/0` em `29/12/2026`, restando apenas `Alucinação Sintética`) + virada automática `T3 #1` / `S2 #1` em `01/01/2027`.

---

## P1 — Bugs de raiz flagrados em produção (`28/12`–`31/12`)

- [ ] **BL-005 (Hierarquia promovendo `###` de continuação)** — No `Fechamento #203`, `### Destaques nacionais e globais` (continuação da matéria de M&A) foi promovido para `##` por `interseção=0.00`. Impedir promoção de subcabeçalhos genéricos de continuidade (`Destaques nacionais e globais`, `Reações internacionais`, `Impacto no mercado`, etc.).
- [ ] **BL-006 (Unificação `D-1 Noite` + `D` com contradição temporal/duplicata)** — No `Boletim #364`, unificar `28/12 Noite` + `29/12` colou dois relatos sobrepostos da capa de Cuba (`"madrugada de hoje"` + `"prepara carta"` seguidos de `"madrugada de ontem"` + `"publicou carta"`); no `Boletim #365` (`29/12 Noite` + `30/12`), repetiu dois blocos da sessão da ONU/Cuba, deixou um `### Outros fatos marcantes do período` órfão dentro da matéria de Cuba e preservou tempo relativo da noite anterior (`"hoje"`/`"ontem"` na nota da Magalu); no `Boletim #366` (`31/12`, `v6.x`), repetiu bloco de estatais na unificação e preservou tempo relativo `"hoje"` em Kering/Diógenes. Ancorar referências relativas na data da edição final e fundir o mesmo evento sem repetir parágrafos.
- [ ] **BL-007 (Poda de `Quick Picks` / `Giro` clickbait sem dado concreto)** — No `Dispatch #108`, os 7 bullets de `## Quick Picks` passaram como teaser sem fato/número (ex.: *"one specific, seemingly outdated item in a hotel room"*, PIB/água de IA sem valor); no `Dispatch #110` (`31/12`, `v6.x`), `Quick Picks` saiu 100% duplicado e `Fake Headline Detector` veio sem numeração `1..10` explícita. Endurecer detector de bullet teaser/clickbait sem dado verificável e remover a seção se ficar vazia.
- [ ] **BL-008 (Promoção `### Runner-up:` e prefixo `US$`/`CA$` no EN)** — No `Dispatch #108`, `### Runner-up: Tinned Fish` seguiu preso como `###` sob `Physical Media` e `\$1 billion` saiu sem prefixo `US$`; no `Dispatch #109`, `### Runner-up: South Korea's "Dopamine Sites"` também permaneceu como `###` embaixo de outra matéria e valores `\$52 bi`/`\$1 bi`/`\$6.4 bi` saíram sem prefixo `US$`/`CA$`.
- [ ] **BL-011 (Aliases de empresas B3 no `Fechamento`)** — No `Fechamento #203`, `Brava Energia` saiu grafado como `Bravo`. Adicionar mapa de normalização de nomes/tickers da B3.

---

## P2 — Arquitetura / Pós-virada

- [ ] **BL-012 (Onda 3 no `extrator_v7.py` + fatiamento `>18k`)** — Migrar `Boletim Fora de Ordem`, `Fechamento de Caixa` e `The Out of Order Dispatch` para `v7` (resolve pela raiz boa parte do legado `v6.x`, incluindo `Boletim #366` estatais/`"hoje"`, `Fechamento #205` e `Dispatch #110` `Quick Picks` duplicado / `Fake Headline Detector` `1..10` / callback falso do `#109`) com suporte estruturado para indicadores/bolsas e EN-CA, seguido de aposentadoria do legado `v6.x`.
- [ ] **BL-013 (Modularização de `consolidacao.py`)** — Extrair `texto_utils.py` para reduzir o tamanho do módulo (~11k linhas).
- [ ] **BL-014 (Capas por temporada no `pos_producao.py`)** — Suporte opcional a subpastas de temporada (`assets/capas/t3/`, `assets/capas/s2/`) para transições futuras sem sobrescrever capas no meio do ano.
- [ ] **BL-016 (Tempo verbal em retrospectivas na `v7`)** — Na `Ata de Reunião #143` (`29/12`), o bloco da Apple preservou futuro de notícia antiga (*"Tim Cook deixará o cargo em setembro de 2026"*), induzindo os hosts a lerem no presente/futuro. Ancorar verbos de datas já passadas no pretérito em edições de retrospectiva.
- [ ] **BL-018 (Bullet *evergreen* sem fato concreto no Giro RSS `v7`)** — No `Hackeando o Problema #244`, o bullet de `Data Centers` passou sem número nem evento específico (texto genérico sobre aumento de energia por IA). Endurecer filtro *evergreen* / fato concreto também nos itens do Giro.
- [ ] **BL-022 (`lista_longa` em `Fechamento de Mercado`)** — No `Fechamento #204`, `## Fechamento de Mercado` gerou 18 bullets seguidos (aviso de QA). Subdividir deterministicamente em `### Índices`, `### Câmbio e Criptoativos` e `### Commodities e Agronegócio`.
- [ ] **BL-026 (Camada 3 — Expansão assistida e segura de dinâmicas sob demanda)** — Criar CLI/script offline (`scripts/sugerir_dinamicas.py` / skill local) para sugerir novas variações em `dinamicas.json` respeitando `prompts_higiene` (`BANIDO`/`BANNED`), travas vocais obrigatórias, paridade 1:1 com `config.json` e validação `check_budgets.py` em memória antes de qualquer `--aplicar` (zero mutação automática por LLM durante a extração em produção).

---

## Concluídos

- [x] **BL-025 (Rota web de `tns better work` migrada de `thejobs.com.br` para `thenews.com.br/newsletter/jobs`)** — Concluído em `30/12/2026` (hotfix cirúrgico pré-virada): corrigido `HTTP 404` em `https://thejobs.com.br/archive` atualizando `config.json` (`tipo: "thenews"`, `arquivo_url: "https://thenews.com.br/newsletter/jobs"`) e `_SLUG_URL_PARA_PREFIXO` em `espelho_magico/web_sources.py`. Em `31/12/2026` (`v7.3.1-alpha`), polling web desativado (`fontes_web` e `fontes_sem_restricao_turno`) mantendo apenas `"tns better work": "Ata de Reunião"` em `mapeamento_prefixos` caso retorne via Gmail.
- [x] **BL-003 (QA / Auto-reparo temporal)** — Concluído em `31/12/2026` — `v7.3.1-alpha`: trava anti-omissão em `validacao.py` agora isenta números citados explicitamente nas mensagens de `contradicao_temporal` / `futuro_para_data_passada` e anos `19xx`/`20xx`.
- [x] **BL-004 (QA falso positivo D-1 no Fechamento)** — Concluído em `31/12/2026` — `v7.3.1-alpha`: `_PROMPT_AUDITOR_SEMANTICO` (PT e EN) reconhece explicitamente o pregão do dia útil anterior (`D-1`) como válido em recaps matinais do `Fechamento de Caixa`.
- [x] **BL-009 (Resiliência de `p1_acima_120_chars` no `spotify_copy.py`)** — Concluído em `31/12/2026` — `v7.3.1-alpha`: retry informa o excesso exato de caracteres do P1; pós-retry aceita tolerância rígida `<= 135` chars (com `WARNING` no log) combinável com o fallback determinístico do P3 (sem truncar frases por regex).
- [x] **BL-010 (Saneamento de termos banidos em todos os headings `##`/`###` e plurais)** — Concluído em `31/12/2026` — `v7.3.1-alpha`: `sanear_mecanismo_prosa` e `sanear_bastidores_prosa` passam a sanear também cabeçalhos `#`/`##`/`###` (preservando prefixos `#` e aspas literais) e são reaplicados ao final de `auto_reparar_qa_cirurgico`.
- [x] **BL-015 (Blindagem de direção de prompt e identidade no áudio/vídeo curto)** — Concluído em `31/12/2026` — `v7.3.1-alpha`: removidos `"corte seco"` (`template_base.txt`) e `"bomb question"` (`config.json` + `prompts/dinamicas.json`, paridade 1:1); adicionadas em `prompts/video_curto_pt_br_universal.md` trava contra conta mental de frações de pena/tempo e trava do nome exato do programa no CTA.
- [x] **BL-017 (Achatar `###` genéricos no Giro `<= 12` bullets)** — Concluído em `31/12/2026` — `v7.3.1-alpha`: `giro_max_bullets_sem_h3` elevado para `12`, alinhando `renderizador_v7.py`, `consolidacao.py`, `validacao.py` (`encontrar_blocos_lista_extensa`) e `pipeline.py` (`reestruturar_listas_extensas_detalhado`, `min_bullets=13`) e expandindo rótulos genéricos de `###` em Giro.
- [x] **BL-019 (Placares D-2 vazando no `Gol Contra`)** — Concluído em `31/12/2026` — `v7.3.1-alpha`: `formatar_resultados` em `futebol.py` passa a aplicar `_data_brt_evento(evento, data) != data`.
- [x] **BL-020 (Grounding duplicando clube na frase)** — Concluído em `31/12/2026` — `v7.3.1-alpha`: `grounding.py` e `consolidacao.py` bloqueiam/limpam vínculo redundante de clube ou núcleo composto (`Red Bull Bragantino` ↔ `Bragantino`, `Bayern de Munique` ↔ `Bayern`) já presente na mesma frase, mesmo quando ausente do `##`.
- [x] **BL-021 (Callback falso por título genérico + seção `Estatísticas e Curiosidades` oca + autopromo `31/12`)** — Concluído em `31/12/2026` — `v7.3.1-alpha`: títulos genéricos (`Estatísticas e Curiosidades`, `Curiosidades`, `estatisticas`, `by the numbers`, `a year in numbers`) bloqueados em `memoria_editorial.py` e `config.json`, exigência de `>= 1` entidade específica compartilhada na seção ancorada, remoção de seções `Estatísticas e Curiosidades` ocas (só referências a gráfico) e bloqueio de autopromo `THE PAPER`, `the news MONEY`, `The Peak's Hot or Not` e `Year-End News Quiz`.
- [x] **BL-023 (Escape `US\$` / `R\$` vazando no Markdown)** — Concluído em `31/12/2026` — `v7.3.1-alpha`: `escapar_cifroes_moeda_markdown_saida: false` em `config.json` e `desescapar_cifroes_moeda_markdown` preservando cercas de código e `_numeros` em `validacao.py`.
- [x] **BL-024 (Falso positivo no `escopo_rss` do `Pipoca Vencida`)** — Concluído em `31/12/2026` — `v7.3.1-alpha`: `_RE_AUDIOVISUAL_EXCECAO` ampliada (`TV Ratings`, `Honors`, `Awards`, `Nielsen`, `Broadcast`) e trava em `eh_fora_de_escopo_programa` evitando classificar manchetes de TV/premiações sem console/jogo como `(game puro)`.
