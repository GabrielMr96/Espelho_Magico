# Backlog do Orquestrador Espelho Mágico

> **Regra de governança:** A cada release ou hotfix, os itens resolvidos devem ser movidos para a seção `Concluídos` com a versão e data, e qualquer novo bug encontrado em produção entra aqui com novo ID `BL-XXX` antes de virar gambiarra pontual.

**Legenda de status:** `[ ] Pendente` · `[~] Em andamento` · `[x] Concluído — vX.Y.Z`

---

## P0 — Operacional / Virada `01/01/2027`

- [~] **BL-001** — As 11 capas novas (Neo-Pulp 2027, `*.jpeg` curtos incluindo fallback `central.jpeg`) já estão em `assets/capas/` com suporte nativo via aliases curtos em `pos_producao.py` (`v7.3.1-alpha`); resta apenas virar o campo de temporada no painel do Spotify (`T3` nos 9 programas PT-BR, `S2` no `The Out of Order Dispatch`) em `01/01/2027`.
- [~] **BL-002** — Estreia **`T3 #1`** validada ao vivo em `01/01/2027` nos programas ativos do dia e **`T3 #2`** do `Boletim Fora de Ordem` executada em `02/01/2027` (`QA 0/0`); Onda 3 (`BL-012`) entregue em código na **`v7.4.0`** (`10/10` programas em `v7` com fallback `v6.x` preservado) — resta apenas validação ao vivo dos programas alternados (`Alucinação Sintética`, `Diagnóstico Sincero`, `Ata de Reunião`) e da 1ª rodada em produção da Onda 3.

---

## P1 — Bugs de raiz flagrados em produção (`28/12`–`31/12`)

*(Todos os itens P1 foram resolvidos em código até a `v7.4.0` — acompanhe na seção `Concluídos` abaixo.)*

---

## P2 — Arquitetura / Pós-estabilização (`v7.5.0+`)

- [ ] **BL-013 (Modularização de `consolidacao.py`)** — Extrair `texto_utils.py` e aposentar o legado `v6.x` somente após `3–5` dias de produção com `10/10` programas em `v7` e `0` fallbacks.
- [ ] **BL-014 (Capas por temporada no `pos_producao.py`)** — Suporte opcional a subpastas de temporada (`assets/capas/t3/`, `assets/capas/s2/`) para transições futuras sem sobrescrever capas no meio do ano.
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
- [x] **Pacote `v7.3.3-alpha` (Spotify Copy limpo/P2/anti-repetição/ordinais + micro-fixes `31/12`–`01/01`)** — Concluído em `01/01/2027` — `v7.3.3-alpha`: `.spotify.txt` sem cercas nem `===` com `\n\n`, teto P2 `<= 300` (tolerância `<= 330`), trava de valor repetido Título↔P1, correção de falso positivo de `"segundo"`/`"um"`/`"uma"`, remoção de `"respeito frio"` e rótulos de dinâmica vazáveis, `edicao_enxuta >= 3.5 KB`, proteção de `cross-tenant`/`multi-tenant`, guias `How to Watch`/`Where to Stream` fora de `(game puro)`, resgate de resultado/placar sobre prévia em `triagem_lote.py` e bloqueio de publi disfarçado de dólares/conta global.
- [x] **Hotfix `v7.3.4-alpha` (Spotify `bloco_html_ausente`, falso positivo de luto em estatísticas e `SETI@home`)** — Concluído em `02/01/2027` — `v7.3.4-alpha`: parser `extrair_blocos_spotify` resiliente a bloco único `text`, saída sem cercas, cerca aberta, formato híbrido (título cercado + `<p>` fora/2º bloco) e legado de 2 blocos (`text` + `html`), mais retry sem crase tripla aberta e prompts Spotify PT/EN `<= 1.950` chars; `markdown_contem_luto` (PT e EN) passa a mascarar estatísticas populacionais/epidemiológicas (`"75 mil mortes anuais"`, taxas, projeções, `"pena de morte"`) preservando 100% dos óbitos reais; `_normalizar_padroes_pronuncia_tts` preserva `@` em nomes técnicos/projetos (`SETI@home`, `Folding@home`, `react@19`, siglas `@palavra`) mantendo `Lum@link` → `Lumalink`.
- [x] **BL-005 (Subtítulos genéricos de continuidade travados sob o pai)** — Concluído em `02/01/2027` — `v7.4.0`: `subtitulos_continuidade_nao_promover` em `config.json`, `renderizador_v7.py` e `_eh_subsecao_analitica` (`consolidacao.py`).
- [x] **BL-006 (Unificação `D-1 + D` com âncora soberana e proteção contra falso merge)** — Concluído em `02/01/2027` — `v7.4.0`: metadados `fonte`/`data_origem`/`papel` em `pipeline.py`, `fundir_edicoes_estruturadas_v7` com `_ENTIDADES_GENERICAS_NAO_FUNDIR` (bloqueia colisão isolada em `Trump`/`Lula`/`EUA`/`Brasil`/`China`/`ONU`), prevalência de `D` sobre preliminares de `D-1` e `ancorar_referencias_temporais_dia_anterior` pós-render.
- [x] **BL-007 (Quiz / `Fake Headline Detector` `1..10` + poda de `Quick Picks`/`Giro` vazio)** — Concluído em `02/01/2027` — `v7.4.0`: `QuizV7` (`numerado`, até `10` opções, gabarito obrigatório sem link/imagem), deduplicação contra `materias[]`/`subsecoes[]`, ampliação de `padroes_bullets_ocos` e omissão da seção quando vazia.
- [x] **BL-008 (Promoção `### Runner-up:` e trava estrita `US$`/`CA$` no EN)** — Concluído em `02/01/2027` — `v7.4.0`: promoção automática de `Runner-up:` para `##`, validação `(?<![A-Z])\$\s*\d` + retry corretivo e fallback contextual `normalizar_moeda_solta_edicao_v7_en`.
- [x] **BL-011 (Aliases de empresas B3 no `Fechamento`)** — Concluído em `02/01/2027` — `v7.4.0`: `aliases_empresas_b3` em `config.json` + `aplicar_aliases_empresas_b3` (`Bravo` → `Brava Energia`, preservando `Rio Bravo`/`Johnny Bravo`).
- [x] **BL-012 (Onda 3 no `extrator_v7.py` + fatiamento `> 22k` — `10/10` programas em `v7`)** — Concluído em `02/01/2027` — `v7.4.0`: `Boletim Fora de Ordem`, `Fechamento de Caixa` e `The Out of Order Dispatch` (EN-CA com prompt dedicado) migrados para `v7` com bloco `mercado` opcional e fallback `v6.x` 100% preservado.
- [x] **BL-016 (Tempo verbal em retrospectivas na `v7`)** — Concluído em `02/01/2027` — `v7.4.0`: regra nos prompts PT/EN + `ancorar_verbos_futuro_datas_passadas_v7` convertendo futuro de datas já passadas para pretérito.
- [x] **BL-018 (Filtro *evergreen* sem fato concreto no Giro `v7`)** — Concluído em `02/01/2027` — `v7.4.0`: `_eh_bullet_evergreen_ou_teaser_v7` (PT e EN) preservando apenas notas com número concreto ou ação noticiosa real.
- [x] **BL-022 (`lista_longa` em `Fechamento de Mercado`)** — Concluído em `02/01/2027` — `v7.4.0`: `FechamentoMercadoV7` renderizado em `### Índices`, `### Câmbio e Criptoativos`, `### Commodities e Agronegócio`, `### Em alta`, `### Em baixa` e `### Destaques internacionais` com fatiamento `<= 6` bullets por subbloco (e `## Markets` plano `<= 6` / em inglês `> 6` no Dispatch).
