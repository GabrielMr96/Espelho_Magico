# ADR / Roadmap — Extração Estruturada JSON → Markdown Determinístico (v7.0)

> **Status:** Em produção (`v7.4.0`, **10/10** programas migrados — Onda 3 concluída em código; fallback `v6.x` preservado em observação antes de `BL-013`)
> **Princípio:** Zero *big-bang*. Migração incremental atrás de flag, preservando o pipeline `v6.x` como fallback e o isolamento bidirecional 100% do `The Out of Order Dispatch` (EN).

---

## 1. Motivação (Por que sair do Markdown livre)

Hoje o LLM emite Markdown livre diretamente (`espelho_magico.md`), o que gera classes recorrentes de defeito que exigem dezenas de heurísticas regex em `consolidacao.py` (~9.500 linhas):
- Hierarquia quebrada (`###` desconexo sob `##` de outro clube/tema, `##` vazio).
- Bullets colados na mesma linha, listas com `> 6` bullets seguidos ou fatiadas por linhas em branco.
- Recaps genéricos no `Giro Rápido`, `## Giro Rápido` vazio ou segunda seção de Giro.
- Formatação inconsistente (cifrões `US$`/`R$`, decimais EN `7.0` em PT-BR, `*M*A*S*H*`, atribuições de portais vetados).
- Vazamentos de quiz/enquete/despedida de newsletter misturados na prosa.

Com o contrato [`schemas/edicao_extracao.schema.json`](../schemas/edicao_extracao.schema.json) (JSON Schema Draft 2020-12):
1. O LLM preenche apenas **dados estruturados** (`secoes[]`, `quiz`, `giro[]`, `agenda[]`).
2. Um **sanitizador de objetos** (em vez de regex sobre Markdown cru) valida hierarquia, entidades, duplicatas e isolamento PT↔EN.
3. Um **renderizador Python determinístico** gera o `.md` final garantindo por construção: H1 único (sem tag `[TS]\d+` no H1 interno na virada de temporada), zero `##`/`###` vazios, `Giro Rápido` sempre em bullets atômicos (lista plana sem `###` genéricos até `12` bullets, subdividida apenas acima de `12`), cifrões sem escape (`$`/`R$`/`US$`, conforme `escapar_cifroes_moeda_markdown_saida: false`), siglas protegidas (`M\*A\*S\*H`), decimais PT-BR e `Agenda Esportiva` com dia explícito.

---

## 2. Arquitetura Alvo

```
Fontes (Gmail / RSS / Web)
   │
   ▼
Filtros determinísticos duros (SEO/comercial/paywall)
   │
   ▼
Triagem semântica em lote (v6.15 · triagem_lote.py)
   │  └─ escopo_ok, evergreen, evento_key, dono_sugerido, destaque_score
   ▼
Arbitragem PT-BR (EN isolado) + Enriquecimento de complementos
   │
   ▼
Extração Estruturada JSON (flag --extracao-json / config.json["extracao_estruturada_v7"])
   │  └─ Validação estrita contra schemas/edicao_extracao.schema.json
   ▼
Sanitização de Objetos (dedup, aliases PT-BR, decimais, termos banidos, callback_ref)
   │
   ▼
Renderizador Determinístico Python (.md final garantido por construção)
   │
   ▼
Auditoria QA (validacao.py) + Memória SQLite + Google Drive
```

---

## 3. Rollout Incremental (Sem Big-Bang)

Ativação controlada por flag CLI (`--extracao-json`) e chave `config.json["extracao_estruturada_v7"]`:

| Fase | Escopo | Status / Critério de Saída |
| :--- | :--- | :--- |
| **Onda 1 (`v7.0-alpha`)** | `Pipoca Vencida`, `Controle Quebrado`, `Hackeando o Problema` | **Em produção** (`v7.3.1-alpha`, schema OpenAPI inline via `extrator_v7.py` + `renderizador_v7.py`). |
| **Onda 2 (`v7.1-alpha`)** | `Gol Contra`, `Ata de Reunião`, `Alucinação Sintética`, `Diagnóstico Sincero` | **Em produção** (`v7.3.1-alpha`; `Ata de Reunião #143` validada `QA 0/0`; `Alucinação Sintética` aguarda retorno do feed `AiDrops`). |
| **Onda 3 (`v7.4.0`, `BL-012`)** | `Fechamento de Caixa`, `Boletim Fora de Ordem` e `The Out of Order Dispatch` (EN isolado) | **Concluída em código (`v7.4.0`)** — bloco tipado `mercado`, fatiamento `> 22k` com fusão segura `D-1 + D`, `Quiz`/`Fake Headline Detector` `1..10`, prompt EN-CA com trava `CA$`/`US$` e fallback `v6.x` preservado. |

---

## 4. Aposentadoria de Blocos/Regexes em `consolidacao.py` por Fase

| Bloco / Função atual em `consolidacao.py` | Quando aposentar | Substituído por |
| :--- | :--- | :--- |
| `descolar_e_reorganizar_giro`, `normalizar_e_deduplicar_giro`, `agrupar_giro_extenso_deterministico` | **v7.0-beta** | Renderizador de `giro[]` (já nasce atômico, único e fatiado em `4–5` itens). |
| `remover_secoes_vazias`, `remover_subsecoes_h3_vazias_ou_duplicadas`, `remover_secoes_metatexto_e_vazias` | **v7.0-beta** | Filtro simples `if sec.paragrafos or sec.listas or sec.placares` no renderizador. |
| `promover_subsecoes_desconexas`, `realocar_paragrafos_orfaos_clube` | **v7.2** | `secoes[]` tipadas com `entidades[]` e `nivel` explícito por item. |
| `condensar_listas_longas_materia`, `converter_listas_numeradas_opinativas_em_bullets`, `normalizar_rankings_h3_em_bullets` | **v7.2** | Renderizador de `listas[]` e `transferencias[]` com teto parametrizado. |
| `escapar_cifroes_moeda_markdown`, `proteger_asteriscos_internos_markdown` | **Mantidos como utilitários de escape** | Aplicados apenas no estágio final de serialização do renderizador. |
| `sanear_mecanismo_prosa`, `aplicar_aliases_titulos_ptbr`, `normalizar_decimais_ptbr`, `limpar_atribuicao_portais_vetados` | **Mantidos (rodando sobre strings de campos estruturados)** | Sem risco de quebrar títulos `#`, blocos de código ou Markdown. |

---

## 5. Decisões Arquiteturais Explícitas (Fora da v6.15)

1. **Deduplicação semântica vetorial futura (somente se Triagem em Lote `#2` + Extração Estruturada `#3` não bastarem):**
   - Utilizar **API de embeddings do Gemini + armazenamento de vetores em coluna `BLOB` no próprio SQLite (`memoria_editorial.db`)**, com similaridade cosseno em Python puro.
   - **Proibido** adicionar PyTorch, `sentence-transformers`, `bge-m3` ou `sqlite-vec` ao projeto (para não inchar o ambiente nem degradar sincronização no OneDrive).
2. **Editor-Chefe LLM (`#4`):**
   - Avaliado **somente após a v7.0** estabilizar em produção.
   - Quando adotado, será restrito a um contrato de **diff gramatical cirúrgico** (`replace_span` de concordância/acentuação, ex.: `"a obrigaram"` → `"a obrigou"`, `"sera"` → `"será"`), **nunca** reescrevendo prosa livre nem alterando números, placares ou entidades.
