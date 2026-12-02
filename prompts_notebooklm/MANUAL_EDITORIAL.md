# Manual Editorial & Operacional — Rede Central do Caos

Guia prático de referência para manter consistência editorial, alta voltagem e zero alucinação nos **10 programas** da rede **Central do Caos** (`@centraldocaos.pod`).

---

## 1. Por que separar em Clusters (vs. Prompt Universal)?

O campo de personalização do **Google NotebookLM (Gemini Notebook)** tem limite rígido de **5.000 caracteres**.
- Quando 9 programas muito diferentes disputam espaço no mesmo texto ([`podcast_pt_br_universal.md`](./podcast_pt_br_universal.md), ~4.950 chars), sobra pouco espaço para travas específicas de cada nicho.
- Como cada programa já tem seu próprio caderno separado no NotebookLM, os **3 prompts de cluster PT + 1 EN** dão espaço de sobra para regras cirúrgicas por universo (o que provou resultado direto no *Hackeando #220* `4,8 → 8,7` e no *Pipoca #294* `5,6 → 8,6`).
- **Escolha prática:** prefira os **clusters** para máxima precisão — ou use [`podcast_pt_br_universal.md`](./podcast_pt_br_universal.md) se preferir 1 único Ctrl+C para todos os programas PT (ele carrega todas as travas centrais).

| Cluster | Programas | Prompt Recomendado (Áudio) | DNA & Conflito Central |
| :--- | :--- | :--- | :--- |
| **1. Hard News & Economia** | *Boletim Fora de Ordem*<br>*Fechamento de Caixa* | [`cluster_hard_news_economia.md`](./cluster_hard_news_economia.md) | **Único cluster com choque político-econômico:** Homem pró-mercado/corte de gastos vs. Mulher anti-privilégios/bancos/desigualdade. Micro-quadro *Prêmio Cara de Pau do Dia*. |
| **2. Entretenimento, Games & Esporte** | *Pipoca Vencida*<br>*Controle Quebrado*<br>*Gol Contra* | [`cluster_entretenimento_esporte.md`](./cluster_entretenimento_esporte.md) | **100% fora de política/economia:** corneta de boteco, cinema e lobby gamer. Regra de mandos `A x B`, veto a palestrinha tática, anti-lista-telefônica em catálogos e respeito sóbrio em notícias de luto. |
| **3. Tech, IA, Trabalho & Saúde** | *Alucinação Sintética*<br>*Hackeando o Problema*<br>*Ata de Reunião*<br>*Diagnóstico Sincero* | [`cluster_tech_trabalho_saude.md`](./cluster_tech_trabalho_saude.md) | **Veto absoluto a aulas de faculdade e conselhos médicos:** Homem cético/pragmático vs. Mulher anti-golpe, anti-hype e anti-teatro corporativo. |
| **4. Internacional (EN)** | *The Out of Order Dispatch* | [`podcast_en_the_out_of_order_dispatch.md`](./podcast_en_the_out_of_order_dispatch.md) | Canadian English de *dive bar*, personas alinhadas ao Speaker 1 (Female) / Speaker 2 (Male) do NotebookLM EN e `"Central do Caos"` com âncora de rima (`cows`/`house`). |

---

## 2. Modo de Duração no NotebookLM

- **Modo Oficial Recomendado: `Padrão / Default` para todos os programas.**
  - O modo *Mais curto / Shorter* frequentemente pula notícias inteiras e corta demais o debate.
  - Com a **Regra Anti-Palestra** ativa nos prompts de cluster (esgotados os fatos, solte no máximo 1 tirada rápida e avance), o próprio modo **Padrão** já se autorregula em pautas curtas (ex.: *Hackeando #220* de `8,9 KB` fechou em `08m15s` cobrindo 100% das 3 matérias, sem encher linguiça!).
- **Atenção em Mega-Edições (`> 30 KB`):** rode `python orquestrador.py --auditar` antes de subir e garanta que a curadoria automática de catálogos condensou listas mensais extensas.

---

## 3. Régua Editorial da Rede ("Sem Filtro com Critério")

1. **Cadência Boca-Suja nas DUAS vozes:** Palavrões pesados (`porra`, `caralho`, `merda`, `cacete`, `puta que pariu`, `filho da puta`, `arrombado`) em **praticamente toda matéria** (ao menos 1 a cada 1–2 notícias), alternando entre Homem e Mulher — nunca ficar 2 matérias seguidas ou >3 min comportados.
2. **Limites claros (o que é PROIBIDO):**
   - **Nunca xingar ou rotular o ouvinte** (nem na saudação, nem na `Voz dos Ouvintes`, nem na enquete — vetados `"floquinho"`, `"demente"`, `"milicante"`).
   - **Zero termos de violência sexual** como metáfora (ex.: proibido usar `"estupro"` para juros).
   - **Zero quebra de quarta parede** (`"lendo"`, `"na pauta"`, `"na lista"`, `"provocação"`, `"alternativa"`, `"Suspira"`, `"I'll read, you roast"`).
   - **Zero aspas fabricadas na `Voz dos Ouvintes`:** reproduzir fielmente o sentido real de cada comentário sem inverter a tag `Esquerda`/`Direita`.
3. **Calibragem para Luto & Tragédias Reais:** Em morte de figura lendária ou tragédia com vítimas, segurar a zoeira por 15–30s com respeito seco antes de voltar à acidez na pauta seguinte ou contra autoridades incompetentes.
4. **Enquete Pingue-Pongue & Fecho Atômico:**
   - Pergunta lida ANTES → **pingue-pongue obrigatório** `A → B → A → B` (nunca 1 voz sozinha despejando as 4 escolhas), sem numerar e sem dizer `"opção"`/`"alternativa"`.
   - **Turnos separados de gêneros opostos** nos dois votos (1 escolha única por voz).
   - Após `"vá/vão à merda"` (3ª pessoa, culpado da pauta): **ZERO palavra, moral ou `"porque..."` depois** → a outra voz dispara imediatamente **UM único `"Fui!"`** seco e corta.

---

## 4. Copys Automáticas & Fluxo Diário

O orquestrador gera automaticamente em `copys_prontas/` (ao final de cada extração, ou sob demanda via `python orquestrador.py --so-copy`):
- **Arquivo por episódio:** `copys_prontas/<Programa #N> — Copy.md` (Título + Descrição Spotify + Legenda Reels).
- **Compilado diário único:** `copys_prontas/Copys_<AAAA-MM-DD>.md` — todos os programas do dia em um só arquivo pronto para Ctrl+C / Ctrl+V.

---

## 5. Checklist de QA em 60 Segundos (Antes de Publicar no Spotify)

1. **Abertura (`0:00–0:20`):** nome do programa, nº da edição, dia da semana, data e `"Central do Caos"` limpos (no EN: conferir `"Caos"` rimando com *cows*, sem repetir 2×).
2. **Meio do episódio (check rápido de 10s aos ~70% do áudio):** continua com química e boca-suja ou esfriou?
3. **Últimos 60 segundos (Voz dos Ouvintes + Enquete + Fecho):**
   - Na `Voz dos Ouvintes`: sem inverter críticas e sem xingar ouvintes?
   - Na `Enquete`: pingue-pongue nas 4 escolhas + **duas vozes de gêneros opostos** nos 2 votos?
   - No `Fecho`: 5 estrelas + enquete + `Central do Caos` + `"vá à merda"` em 3ª pessoa + **UM único `"Fui!"`** seco sem moral depois?
4. **Vídeo Curto (Stories/Reels):** cortou os 3s finais do logo `Gemini Notebook`? Sem rostos de políticos? Arte Final no topo com legendas livres embaixo?
