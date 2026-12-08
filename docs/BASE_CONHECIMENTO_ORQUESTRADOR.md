# Base de Conhecimento do Orquestrador Espelho Mágico

Documento versionado de referência editorial e técnica construído a partir da mineração completa do histórico real armazenado em `resultados_markdown/`, das regras de extração/consolidação/validação e da telemetria de execução do pipeline.

> **Nota sobre escopo:** Os itens marcados como `Pendente` na [Seção 5](#5-roadmap-priorizado-de-melhorias-sugeridas-impacto-vs-esforço) são recomendações documentadas para aprovação futura e ainda não foram implementados no código atual.

---

## 1. Resumo Executivo e Escopo da Mineração

- **Acervo histórico minerado:** **722 arquivos `.md`** (718 edições dos 10 programas ativos + 1 arquivo avulso `Noticias do Canadá Para Brasileiros` + 3 arquivos legados `teste_20260904_*` / `teste_20260905_*`) e **14 arquivos `.prompt.txt` legados**.
- **Telemetria observada (`metricas_execucao.jsonl`):** **30 execuções** registradas com **100% de status `ok`** e **0 avisos** na dupla verificação pós-extração.
  - Tempo por grupo: média de **193,3 s** (mínimo **13,6 s**, máximo **948,1 s** — picos concentrados em mega-edições multi-partes).
  - Modelos predominantes: `3-flash` (15 execuções) e `4-hydrogen` (14 execuções).
- **Evolução histórica vs. estado recente:**
  - Nos 722 arquivos acumulados (que incluem edições anteriores às melhorias v2), os alertas mais comuns no QA estrutural (`auditar_markdown_qa`) eram `sem_enquete_final` (563), `modo_curto` (440), `ordem_secoes` (238), `titulo_en_em_pt` (188) e `citacao_veiculo_parentese` (103).
  - Nas **últimas edições ativas** de cada programa (pós-regras v2, consolidação temática e dupla verificação), a taxa de conformidade estrutural subiu drasticamente: os problemas remanescentes concentram-se em poucos pontos recorrentes de nicho, **mega-edições fragmentadas (`Pipoca Vencida`)**, **tickers B3 não mapeados (`Fechamento de Caixa`)**, **excesso de subtítulos `###` (`Gol Contra`)** e **margem estreita até o teto de 5.000 caracteres do NotebookLM**.

---

## 2. Padrões por Programa (Histórico Completo vs. Últimas 10 Edições)

### 2.1 Tabela Quantitativa Consolidada

| Programa | Edições | Faixa `#` | KB Médio (Hist.) | KB Últ. 10 `[mín–máx]` | Notícias (Hist. / Últ. 10) | `###` Últ. 10 (média / máx) | Última Edição (`KB` · notícias) |
| --- | ---: | --- | ---: | ---: | ---: | ---: | --- |
| **Alucinação Sintética** | 30 | `#63..#92` | 9,5 KB | 9,9 `[8,5–11,7]` | 7,1 / 7,9 | 0,2 / 2 | `#92` (11,5 KB · 8) |
| **Ata de Reunião** | 48 | `#87..#134` | 10,0 KB | 14,6 `[8,5–21,8]` | 6,2 / 10,8 | 2,3 / 6 | `#134` (11,0 KB · 9) |
| **Boletim Fora de Ordem** | 107 | `#235..#341` | 12,2 KB | 12,8 `[8,6–15,4]` | 11,3 / 11,4 | 2,8 / 11 | `#341` (11,3 KB · 8) |
| **Controle Quebrado** | 96 | `#202..#297` | 17,7 KB | 14,1 `[3,5–23,1]` | 11,0 / 9,0 | 2,7 / 10 | `#297` (3,5 KB · 3) |
| **Diagnóstico Sincero** | 29 | `#67..#95` | 7,3 KB | 7,4 `[6,8–8,9]` | 6,3 / 7,2 | 3,8 / 8 | `#95` (7,1 KB · 6) |
| **Fechamento de Caixa** | 73 | `#115..#187` | 9,3 KB | 15,5 `[9,6–23,9]` | 7,0 / 10,2 | 10,3 / 14 | `#187` (11,9 KB · 7) |
| **Gol Contra** | 86 | `#130..#215` | 10,3 KB | 10,6 `[8,0–12,6]` | 8,5 / 8,5 | 16,8 / 30 | `#215` (11,5 KB · 7) |
| **Hackeando o Problema** | 65 | `#159..#223` | 7,8 KB | 9,7 `[2,1–16,5]` | 2,3 / 2,6 | 6,4 / 13 | `#223` (2,1 KB · 1) |
| **Pipoca Vencida** | 96 | `#203..#298` | **30,4 KB** | **38,7 `[19,3–52,2]`** | 18,0 / 21,9 | 16,9 / 47 | `#298` (44,2 KB · 26) |
| **The Out of Order Dispatch** | 88 | `#1..#88` | 8,3 KB | 8,5 `[7,9–9,8]` | 7,4 / 8,2 | 1,5 / 4 | `#88` (7,9 KB · 4) |

### 2.2 Perfil Editorial e Pontos de Atenção por Programa

- **Alucinação Sintética:** Volume estável (~10 KB), todas as edições na faixa enxuta (`< 12 KB`). Nas últimas 10 edições apresentou recorrentemente a seção `## IA por aí` posicionada antes de pautas principais (`ordem_secoes` em 10/10) e histórico de cabeçalhos em inglês herdados do `AiDrops` (`## AI Like a Pro`, `## Drop Like It's Hot`, hoje já traduzidos no pós-processamento).
- **Ata de Reunião:** Após a ativação do pareamento `TechDrops` + `tns business`, o tamanho médio saltou de 10,0 KB para **14,6 KB** (máx. 21,8 KB). Histórico inclui 7 rankings estruturados em `###` e citações parentéticas de veículos (`(Bloomberg)`, `(NeoFeed)`, `(CNBC)`) em 4/10 edições recentes.
- **Boletim Fora de Ordem:** Programa com maior histórico (`#235..#341`, 107 edições), mistura pautas densas com giros (`83/107`) e `Voz dos Ouvintes` (`19/107`). Concentrou o caso extremo de número gigante não formatado (`52!` por extenso em dígitos — 68 algarismos em `#341`) e receitas culinárias eventuais (`#341`).
- **Controle Quebrado:** Média geral de 17,7 KB, com amplitude alta (`2,9 KB` a `31,8 KB` — 7 mega-edições históricas e 11 premiações). Nas últimas 10 edições ficou estável em 14,1 KB com 0 erros de `lista_longa` ou `mega_edicao`, chegando a edições bem curtas (`#297` com 3,5 KB e 3 notícias).
- **Diagnóstico Sincero:** Programa mais enxuto e previsível (`7,4 KB` médios nas últimas 10, 100% `< 12 KB`). Quase sempre inclui giro (`28/29`), eventuais notas/receitas de bem-estar (`#86`) e teasers de pergunta sem resposta (`#94`).
- **Fechamento de Caixa:** Com o pareamento `tns money` + `MoneyDrops`, subiu para **15,5 KB** médios (10,2 notícias e média de **10,3 `###`** por edição). É o principal gerador atual de tickers B3 crus no corpo (`USIM5`, `GOAU4`, `VAMO3`, `MRVE3`, `FLRY3`, `COGN3`, `HAPV3` em **8/10** recentes), citações parentéticas (`6/10`) e listas longas >12 bullets (`4/10`, até 18 bullets em `#184`).
- **Gol Contra:** Tamanho médio constante (~10,6 KB), mas apresenta a maior densidade estrutural de `###` em edições médias: **16,8 `###` em média** nas últimas 10 (pico de **30 `###`** em `#211` e **40 `###`** no histórico), somada a listas com >12 bullets (17 bullets em `#215`), causada por placares da ESPN e agendas com muitos jogos.
- **Hackeando o Problema:** Alta variância entre dias com poucas notícias (`#223` teve **2,1 KB** e apenas 1 matéria; 26/65 `< 6 KB`) e dossiês densos (até 20,5 KB). Frequente presença de subtítulos conversacionais em `###` (`Resumo`, `Entenda`, `Contexto` — 8 ocorrências) e explicações longas de protocolos técnicos.
- **Pipoca Vencida:** Único programa cronicamente em regime de **mega-edição** (**30,4 KB** de média histórica e **38,7 KB** nas últimas 10 edições, chegando a **52,9 KB** e **47 `###`**). Das 96 edições, **49 ultrapassaram 30 KB** (6/10 recentes). Também concentra a maioria das premiações (`14`), catálogos mensais de streaming e casos críticos de latência (até 687–948 s em execuções com múltiplas partes) e duplicação parafraseada entre portais.
- **The Out of Order Dispatch:** Muito enxuto e consistente (**8,5 KB** médios nas últimas 10 edições, faixa `7,9–9,8 KB`, ~8,2 notícias). Os alertas residuais limitam-se a créditos parentéticos ocasionais (`2/10`) e ordem de `Quick Picks` / `Markets` (`5/10`).

---

## 3. Estruturas Problemáticas Recorrentes

1. **Rankings numerados (`1º`, `#1` em `###`):** Recorrentes em `Ata de Reunião` (7 edições) e `Pipoca Vencida` (2). Quando o modelo transforma cada posição em `###`, gera leitura entrecortada; exige regra de ordem crescente/decrescente e agrupamento verbal fluido em áudio.
2. **Premiações extensas (`Awards` / Oscar / Game Awards / Emmy):** Observadas em `Pipoca Vencida` (14 edições) e `Controle Quebrado` (11 edições), chegando a gerar **30–47 `###`** numa única edição. Quebra o ritmo de mesa de bar se virar leitura de lista de indicados sem curadoria.
3. **Receitas culinárias longas:** Ocorrem esporadicamente em blocos de estilo de vida (`Boletim #341`, `Diagnóstico #86`, `Fechamento #181`, `Pipoca #294`, `Ata` x4), com quantidades fracionárias, temperaturas e modo de preparo passo a passo que consomem tempo de áudio sem valor editorial.
4. **Giros e agendas com listas extensas (>12 bullets):** Presentes em `Gol Contra` (listas de 15–17 jogos/placares) e `Fechamento de Caixa` (13–18 indicadores/ações seguidos). Disparam alerta `lista_longa` (43 ocorrências totais) por risco de leitura robótica no TTS.
5. **Voz dos Ouvintes (`## Voz dos Ouvintes` / `## Listener Feedback`):** Presente em `Boletim Fora de Ordem` (19 edições), `Gol Contra` (14) e `Alucinação Sintética` (3). Pontos críticos identificados:
   - Risco de **alucinação completa** da seção quando a newsletter não publicou feedback naquele dia (ex.: edições de segunda ou edições sem retorno da enquete anterior).
   - Risco de **inversão de polaridade** entre críticas da esquerda e da direita quando os rótulos vinham apenas ao final da frase — mitigado com prefixos inequívocos antes das aspas e cálculo automático do percentual `Imparcial` (`100 - Esquerda - Direita`).

---

## 4. Catálogo de Falhas Reais Observadas no Histórico

### 4.1 Ruído Residual de Newsletters e Portais
- **Sintomas reais:** Links e CTAs (`clique aqui` em `Gol Contra #146`), URLs soltas (`Hackeando #217`), blocos/cabeçalhos em inglês herdados (`## AI Like a Pro`, `## Drop Like It's Hot`, `## Quick Picks` em `Alucinação Sintética`), teasers sem fato concreto (`Boletim #337`, `Diagnóstico #94`) e créditos de veículo entre parênteses no fim do parágrafo (`(Bloomberg)`, `(NeoFeed)`, `(InfoMoney)`, `(CNBC)` — **103 ocorrências** no histórico, concentradas em `Fechamento de Caixa`, `The Out of Order Dispatch` e `Ata de Reunião`).
- **Status atual:** Links/imagens, blocos comerciais (`Dropped by`, `FOMO Zero`, `Peak Premium`), cabeçalhos ingleses de drops e maioria dos teasers já são sanitizados em `consolidacao.py` / `validacao.py`; créditos parentéticos no fim de parágrafo continuam apenas como alerta QA.

### 4.2 Duplicações Parafraseadas e Hierarquia `##` / `###`
- **Caso real `Pipoca Vencida #298.md`:** A mesma notícia sobre declarações de Joe Russo acerca de *Vingadores: Doutor Destino* apareceu duas vezes em veículos distintos (*Times* vs. *New York Times*) com títulos diferentes, e a segunda ocorrência acabou aninhada erroneamente como `###` dentro de `## Eu Sou o Rocky é removido de 120 cinemas nos EUA` apenas porque o corpo da matéria de *Rocky* citava *Duna* e *Vingadores* de passagem.
  - **Status atual:** Corrigido em `consolidacao.py` (aninhamento exige compatibilidade de título, não menção secundária de passagem; deduplicação por fato/entidades dentro da mesma seção).
- **Ordem de seções (`ordem_secoes`):** Em `Alucinação Sintética` (`#83..#92`), a seção `## IA por aí` aparece sistematicamente antes de pautas principais em **10/10** edições recentes porque o padrão ainda não está incluído em `_RE_GIRO_OU_NOTAS_CURTAS`.
- **Seções vazias (`h2_vazio`):** 3 ocorrências pontuais no histórico (`Boletim #235`, `Diagnóstico #77`, `Gol Contra #209` com cabeçalho de data órfão).

### 4.3 Números, Tickers, Entidades e Armadilhas de TTS
- **Números gigantes por extenso em dígitos:** Em `Boletim Fora de Ordem #341`, o cálculo de `52!` foi extraído literalmente com **68 dígitos** (`80.658.175.170.943.878.571.660.636.856.403.766.975.289.505.440.883.277.824`), o que trava ou torna ininteligível a leitura por TTS. **Status atual:** Já mitigado por `compactar_numeros_gigantes` em `consolidacao.py`.
- **Tickers B3 crus:** Em `Fechamento de Caixa`, **8 das últimas 10 edições** mantiveram tickers no texto sem expansão para o nome da empresa (`USIM5`, `GOAU4`, `VAMO3`, `MRVE3`, `FLRY3`, `COGN3`, `HAPV3` etc.), pois os códigos não constavam no dicionário `_TICKERS_B3`.
- **Sobrenomes órfãos sem prévia do nome completo e marcas com `+`:** Sobrenomes isolados na abertura de nota já ganharam trava no prompt de extração (`espelho_magico/prompts/espelho_magico.md`), e sufixos como `Disney+` / `Paramount+` já são normalizados para `Plus` em `normalizar_tts`.
- **Símbolos especiais e luto:** Regras recentes nos prompts de podcast travaram o tratamento respeitoso sem gírias em casos de morte real e bloquearam invenção de comentários/enquetes quando `Voz dos Ouvintes` estiver ausente.

### 4.4 Teto de 5.000 Caracteres nos Prompts Renderizados (Resolvido em P0 e Mantido em v3.4)

O NotebookLM impõe limite rígido de **5.000 caracteres** no campo de instruções personalizadas. Após o enxugamento P0 e as evoluções **v3.0–v3.4** (roleta em [`prompts/dinamicas.json`](../prompts/dinamicas.json), tom de mesa de bar anti-MBA, quiz 100% ancorado na fonte, soberania da fonte atual e veto a gravidade inventada/quebra de quarta parede), todos os **360 prompts possíveis** operam entre **4.164** e **4.443 caracteres**, com folga mínima de **557 caracteres** até `5.000` (`57` até o teto interno de `4.500`):

| Programa | Antes (v2.3) | Depois (v3.4 · 36 combos) | Folga Mín. até 5.000 | Status |
| --- | ---: | :---: | ---: | --- |
| **The Out of Order Dispatch** | 4.945 | **4.353–4.443** | 557 chars | Confortável |
| **Fechamento de Caixa** | 4.956 | **4.288–4.398** | 602 chars | Confortável |
| **Diagnóstico Sincero** | 4.910 | **4.288–4.398** | 602 chars | Confortável |
| **Controle Quebrado** | 4.805 | **4.245–4.355** | 645 chars | Confortável |
| **Boletim Fora de Ordem** | 4.934 | **4.240–4.350** | 650 chars | Confortável |
| **Hackeando o Problema** | 4.914 | **4.226–4.336** | 664 chars | Confortável |
| **Gol Contra** | 4.619 | **4.215–4.325** | 675 chars | Confortável |
| **Ata de Reunião** | 4.727 | **4.192–4.302** | 698 chars | Confortável |
| **Alucinação Sintética** | 4.724 | **4.176–4.286** | 714 chars | Confortável |
| **Pipoca Vencida** | 4.776 | **4.164–4.274** | 726 chars | Confortável |

### 4.5 Evolução Estrutural v3.0–v3.4 (Blindagem Anti-Alucinação, Grounding de Entidades & Travas de Fonte)

- **Aposentadoria de `Enquete do Dia` / `Daily Poll` e bloqueio de vazamento de audiência das newsletters (v3.1):** `espelho_magico.md`, `unificacao.md`, `config.json`, `consolidacao.py` (`remover_enquetes_e_feedback_newsletter`) e `validacao.py` descartam 100% de enquetes internas, pesquisas de imparcialidade e feedback de leitores/produtos das newsletters, preservando notícias reais sobre pesquisas (`Datafolha`, `Pew Research`, `IBGE`).
- **Trava explícita de gênero vocal em PT e EN + tolerância zero com menores (v3.1–v3.2):** `[FEMALE HOST]`/`[MALE HOST]` no *Dispatch* EN e `[APRESENTADORA (VOZ FEMININA)]`/`[APRESENTADOR (VOZ MASCULINA)]` em `template_base.txt`, `programas.json` e `dinamicas.json`; veto explícito a duplos sentidos/piadas sexuais envolvendo crianças/adolescentes/atores mirins; rigor em pautas curtas (`1–2` pautas, sem cravar suspeitas) e veto ampliado de fontes (*The Direct*, *Wall Street Journal*, *Semafor*, *UBS*, *Circana*).
- **Enxugamento e desduplicação determinística em `consolidacao.py` (v3.2):** `remover_bullets_resumo_redundantes` (remove bullets repetidos no topo como em *Hackeando #224*), `limpar_sinopses_repetidas_subsecoes` (limpa sinopses/lembretes de estreia repetidos em `###` como em *Vingadores* em *Pipoca #300*) e `condensar_premiacoes_extensas` (condensa cerimônias `>= 10` categorias como *Globo de Ouro 2027* nas `8` principais + resumo compacto mantendo subseções narrativas).
- **Prompts de divulgação Spotify e Reels padrão anti-IA (v3.2):** atualizados [spotify_pt_br_universal.md](../prompts/spotify_pt_br_universal.md), [spotify_en_the_out_of_order_dispatch.md](../prompts/spotify_en_the_out_of_order_dispatch.md), [video_curto_pt_br_universal.md](../prompts/video_curto_pt_br_universal.md) (`35s–48s`, máx. `105` palavras, anti-shadowban) e [legenda_instagram_pt_br_universal.md](../prompts/legenda_instagram_pt_br_universal.md) (zero emojis, zero `"Corte do..."`, zero enquete/voto).
- **Virada de tom v3.3 ("papo de bar, humano, sem jargão de MBA"), alinhamento vocal EN & reconciliação sem falsos positivos (`consolidacao.py`):**
  - Reescrita de [`template_base.txt`](../prompts/template_base.txt), [`programas.json`](../prompts/programas.json), [`dinamicas.json`](../prompts/dinamicas.json) e [`podcast_en_the_out_of_order_dispatch.md`](../prompts/podcast_en_the_out_of_order_dispatch.md) substituindo debate engessado de MBA por conversa ágil de bar (`zero monólogo 20s+`, sem briga forçada), com blacklists explícitas de economês/consultoria em PT e EN, tradução instantânea de siglas/termos técnicos em 1 frase simples (sem exemplos datados no prompt), veto a cacoetes de estúdio (`"Roda vinheta"`, `"Tá valendo"`, `"Roll the intro"`, `"We're live"`) e exceção clara para citar o nome real do veículo quando protagonista/assunto da notícia.
  - Alinhamento do *Dispatch* EN ao comportamento real da engine do NotebookLM: `MALE HOST (man's voice)` como cínico/sarcástico + CTA final/ `"go to hell!"` e `FEMALE HOST (woman's voice)` como prática/pé no chão + `"I'm out!"`.
  - Correção em [`espelho_magico/consolidacao.py`](../espelho_magico/consolidacao.py) (`_parse_valor_metrica` + `_detectar_conflitos_secao`) para nunca emitir nota falsa de divergência (`R$ 5 vs. R$ 7`) em detalhamentos multi-item na mesma frase/subseção nem em contexto fiscal/tributário de `"arrecadação"` (caso real *Boletim Fora de Ordem #343*).
  - Reforço nos prompts de divulgação ([`legenda_instagram_pt_br_universal.md`](../prompts/legenda_instagram_pt_br_universal.md), [`spotify_pt_br_universal.md`](../prompts/spotify_pt_br_universal.md), [`spotify_en_the_out_of_order_dispatch.md`](../prompts/spotify_en_the_out_of_order_dispatch.md)) com trava contra cifrão escapado (`R\$`/`\$`) e campo opcional `TEMA DO CORTE:` para sincronizar a legenda do Reel com o vídeo.
- **Pacote de Blindagem de Entidades, Soberania da Fonte e Grounding Web (`v3.4`):**
  - **Frente 1 (Extração & Unificação):** [`espelho_magico.md`](../espelho_magico/prompts/espelho_magico.md) e [`unificacao.md`](../espelho_magico/prompts/unificacao.md) passam a instruir vínculo explícito `(Time A)` / `(Time B)` na primeira menção e em trocas de lado quando confirmado pela fonte, proibindo chutes sem pista e preservando rigor factual absoluto em denúncias/crises.
  - **Frente 2 (Prompts de Podcast):** [`template_base.txt`](../prompts/template_base.txt) e [`podcast_en_the_out_of_order_dispatch.md`](../prompts/podcast_en_the_out_of_order_dispatch.md) ganham travas de quiz 100% ancorado na fonte, soberania absoluta da fonte atual sobre memória antiga, proibição de inventar detalhes/gravidade em denúncias e veto a quebra de quarta parede (`"não estou imputando crime"`).
  - **Frente 3 (Grounding Cirúrgico com Google Search):** novo módulo [`espelho_magico/grounding.py`](../espelho_magico/grounding.py) integrado ao [`pipeline.py`](../espelho_magico/pipeline.py) e configurável via `grounding_entidades` em [`config.json`](../config.json). Reaproveita `google-genai` com `GoogleSearch()` de forma seletiva (padrão `Gol Contra`), só aciona se houver nomes sem `(Clube)` próximo, exige JSON estrito (`alta`/`media`/`baixa`), injeta apenas vínculos de confiança `alta` deterministicamente em Python sem reescrever texto e opera em modo *fail-open* com kill-switch `DESATIVAR_GROUNDING_ENTIDADES=1`.
- **Ciclo Fechado `Agenda do Dia` -> `RESULTADOS RECENTES` no `Gol Contra` (`v3.5`):**
  - Novo módulo [`espelho_magico/agenda_gol.py`](../espelho_magico/agenda_gol.py) integrado ao [`pipeline.py`](../espelho_magico/pipeline.py) (`_executar_grupo_interno` na coleta de `futebol.coletar_resultados()` e ao salvar o `.md` final) e configurado em `futebol` no [`config.json`](../config.json).
  - **Persistência indexada por data:** extrai confrontos de `## Agenda do Dia` e salva em `controle_agenda_gol_contra.json` (ignorado no `.gitignore`, retenção de `7` dias) no formato `{"YYYY-MM-DD": [{"horario", "competicao", "mandante", "visitante"}]}`.
  - **Resolução em 2 camadas + anti-alucinação:** na edição seguinte (janela `1–3` dias atrás), cruza primeiro contra os placares da ESPN (usando normalização/aliases sem duplicar confrontos) e consulta em lote via `google-genai` (`GoogleSearch()`, timeout `25s`, kill-switch `DESATIVAR_RESULTADOS_AGENDA=1`) apenas as lacunas priorizadas (futebol → decisões/finais → grandes ligas), injetando só placares com `status == "encerrado"` e `confianca == "alta"` até o teto de `8` jogos complementares, agrupados por `### Competição` e em modo *fail-open*.
- **Blindagem pós-auditoria `Gol Contra #217` (`v3.5.1`):**
  - **Grounding de entidades:** corrigido `_selecionar_modelos_grounding` (usa toda a fila Flash + `gemini-flash-latest` e fallback Perplexity com busca online quando todas as chaves Gemini retornam 429, em vez de truncar nos 2 primeiros modelos), ampliada a regex para nomes em fim de frase e sobrenomes CamelCase (`Ramón Sosa.`, `Mike McDaniel`), `max_entidades` elevado para `25`, veto a estádios/clubes e desambiguação aplicada sempre que faltar `(Clube)` explícito (ex.: `Vitor Roque`, `Arthur Dias`).
  - **Enquetes de audiência em `## Aspas do Dia` & integridade numérica:** `filtrar_paragrafos_enquete_audiencia` + `remover_enquetes_e_feedback_newsletter` removem parágrafos de `"enquete com os ouvintes"` / `"consulta ao público"` em qualquer seção, e `_filtrar_para_integridade` descarta esses parágrafos da entrada para impedir re-injeção pela reparação automática.
  - **Deduplicação `##` vs. `## Tour de Manchetes`:** `deduplicar_giros_contra_manchetes` remove subseções `###` e frases duplicadas no tour/giro mantendo apenas fatos novos (como demissões/partidas inéditas).
- **Grounding Resiliente & Zero-Trust contra Vínculo Deduzido (`v3.5.2`):**
  - **Diagnóstico e nova camada primária gratuita (`espelho_magico/grounding.py`):** após `espelho_magico.log` revelar `429 RESOURCE_EXHAUSTED` (cota zero) nas 30 tentativas nativas da tool `GoogleSearch()` e `HTTP 401 insufficient_quota` no fallback Perplexity, `grounding.py` ganhou busca gratuita concorrente no **Google News RSS** (`buscar_manchetes_google_news_rss`) + **Gemini Flash JSON regular** (sem `tools=[GoogleSearch()]`) como Camada A, *early-abort* após o 1º modelo esgotar cota `429` no `GoogleSearch()` e log explícito de status HTTP não-200 no fallback Perplexity.
  - **Auditoria zero-trust de `(Clube)` existente:** `extrair_entidades_ambiguas` passa a extrair também atletas/técnicos que já vieram com `(Clube)` do consolidador (`vinculo_atual`), e `aplicar_vinculos_entidades` (com `confianca == "alta"` via comparação normalizada por `normalizar_time_agenda`) preserva vínculos iguais, **sobrescreve** deterministicamente rótulos errados (ex.: `Vitor Roque (Grêmio)` → `Vitor Roque (Palmeiras)`) emitindo `WARNING` para revisão narrativa e preserva quando a confiança é `media`/`baixa`.
  - **Extração estritamente literal (`espelho_magico.md` + `unificacao.md`):** reforço proibindo explicitamente deduzir `(Clube)` por memória prévia ou inventar consequência causal/tática (*"freou a reação"*, *"dificultou o empate"*) ausente na fonte.
- **Otimização de Cota Gratuita, Grounding/Agenda 100% Gratuitos e Skills Locais (`v3.6` — Bloco A):**
  - **Item 7 (Dev/Ops & isolamento de log):** [`tests/conftest.py`](../tests/conftest.py) isola `config.LOG_PATH` e `.cache_modelos_404.json` para diretório temporário durante o `pytest` (evitando sobrescrever/rotacionar o `espelho_magico.log` de produção), e `.agents/skills/` passa a hospedar 4 skills enxutas versionadas (`diagnosticar-execucao` com script Python tabular pronto, `reverter-edicao-segura`, `validar-release-espelho`, `auditar-md-notebooklm`).
  - **Item 1 (`agenda_gol.py` & `grounding.py` 100% gratuitos):** `USAR_GOOGLE_SEARCH_NATIVO=false` e `USAR_FALLBACK_PERPLEXITY_GROUNDING=false` passam a ser padrão em conta sem billing. Em [`espelho_magico/agenda_gol.py`](../espelho_magico/agenda_gol.py), `resolver_resultados_agenda_anterior_detalhado` passa a tentar primeiro **Camada 0** (`buscar_resultados_espn_multiesporte` nas APIs públicas gratuitas da ESPN para NBA, NFL, NHL, MLB e futebol — `0` tokens LLM) e depois **Camada A** (`buscar_manchetes_confrontos_rss` + `consultar_resultados_agenda_rss_e_gemini` em lote com `Flash-Lite` primeiro, mantendo o gate `status == "encerrado"` + `confianca == "alta"`).
  - **Item 2 (100% Gemini gratuito & corte de RPD):** removido qualquer fallback Groq em [`espelho_magico/llm.py`](../espelho_magico/llm.py) (`ProvedorAlternativo` e `Extrator`), elevado `MAX_CHARS_POR_CHAMADA` de `7.500` para `16.000` em [`espelho_magico/config.py`](../espelho_magico/config.py), limpa a lista `gemini_models` em [`config.json`](../config.json) para 5 modelos Gemini Flash/Flash-Lite validados (`gemini-3-flash-preview`, `gemini-3.5-flash`, `gemini-flash-latest`, `gemini-3.5-flash-lite`, `gemini-flash-lite-latest`) e adicionado cache persistente de modelos `404` com TTL de `24h` (`.cache_modelos_404.json`, ignorado no `.gitignore`).
  - **Item 5 (Âncora temporal, causalidade e faxina de enquete):** removidos os vestígios e funções órfãs de enquete em [`espelho_magico/validacao.py`](../espelho_magico/validacao.py); [`grounding.py`](../espelho_magico/grounding.py) passa a injetar `> **Vínculos confirmados (DD/MM/AAAA):** ...` logo abaixo do `# H1` em linguagem natural (0 tokens extras, sem texto meta) e emite `vinculo_corrigido_revisar_causalidade` no log, QA (`auditar_markdown_qa`) e relatório (`pipeline.py`) quando sobrescreve clube em frase com marcador causal.

---

## 5. Roadmap Priorizado de Melhorias Sugeridas (Impacto vs. Esforço)

| Prioridade | Melhoria Sugerida | Status | Impacto | Esforço | Evidência / Ganho Esperado |
| :---: | --- | :---: | :---: | :---: | --- |
| **P0** | **Enxugar texto redundante em `template_base.txt`, `programas.json` e `podcast_en_the_out_of_order_dispatch.md`** | **Concluído** | Alto | Baixo | Todos os 10 prompts reduzidos para **3.988–4.261 chars** (`739–1.012` chars de folga até 5.000), preservando 100% das travas editoriais. |
| **P0** | **Incluir `IA por aí` em `_RE_GIRO_OU_NOTAS_CURTAS` (`validacao.py`)** | **Concluído** | Médio-Alto | Muito Baixo | Cobertura ampliada para `IA por aí`, `IA pelo mundo`, `Notas rápidas`, `Rapidinhas` etc., eliminando o alerta `ordem_secoes` em **10/10** edições recentes do *Alucinação Sintética*. |
| **P0** | **Expandir mapeamento de tickers B3 (`config.json` + `consolidacao.py`)** | **Concluído** | Alto | Baixo | Mapa externalizado em `config.json` (~160 ações, BDRs e FIIs, cobrindo `USIM5`, `GOAU4`, `VAMO3`, `MRVE3`, `ROXO34`, `MXRF11`) com trava anti-falsos positivos (`HTML5`, `HTTP3`, `MPEG4`). |
| **P1** | **Evoluir `compactar_mega_edicao_detalhado` para mega-edições fragmentadas (`Pipoca Vencida`)** | Pendente | Alto | Médio | Hoje o filtro só compacta seções `>= 1.800 chars` (máx. 8). Em edições com 20–26 notícias médias de 1,2–1,7 KB (`Pipoca #298` = 44,2 KB, 687 s), reduz volume para `< 30 KB` evitando aceleração da 2ª metade do áudio no NotebookLM. |
| **P1** | **Condensação automática de placares/agendas extensos no `Gol Contra`** | Pendente | Alto | Médio | Agrupar por competição em prosa compacta quando passar de 12 itens, reduzindo picos de **30–40 `###`** e listas de **17+ bullets** sem perder placares. |
| **P1** | **Limpar citações parentéticas de veículo no fim de parágrafo (`citacao_veiculo_parentese`)** | **Concluído** | Médio | Baixo-Médio | Lista de portais externalizada em `config.json`; remoção automática antes/depois da pontuação final sem afetar parênteses de anos, siglas (`IPCA`, `EUA`, `AP`) ou moedas. |
| **P2** | **Persistir resumo compacto das últimas pautas de `Ata de Reunião` em arquivo de estado** | **Concluído** | Médio | Médio | Persistido em `historico_pautas.json` (retenção automática de 14 dias), preservando o filtro anti-repetição de sexta-feira mesmo com `resultados_markdown/` vazio. |
| **P2** | **Fallback determinístico para premiações (`Awards`) e receitas longas** | Pendente | Médio | Médio | Compactar categorias secundárias de premiações (30+ `###`) e passos detalhados de culinária quando a extração literal deixar a lista crua no Markdown final. |
| **P2** | **Enriquecer `metricas_execucao.jsonl` com `kb`, `alertas_qa` e `partes`** | Pendente | Médio | Baixo-Médio | Permitir acompanhar evolução de tamanho e latência (picos de 687–948 s) diretamente no painel `--metricas`. |
