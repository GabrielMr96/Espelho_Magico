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

## 2. Modo de Duração, Faixa de Ouro & Fluxo Best-of-2

- **Modo Oficial Recomendado: `Padrão / Default` para todos os programas.**
  - O modo *Mais curto / Shorter* frequentemente pula notícias inteiras e corta demais o debate.
  - Com a **Regra Anti-Palestra** ativa nos prompts de cluster (esgotados os fatos, solte no máximo 1 tirada rápida e avance), o próprio modo **Padrão** já se autorregula em pautas curtas.
- **Faixa de Ouro do `.md`: `15–28 KB`:**
  - Acima de **`30 KB`** (mega-edições), o risco de 2ª metade acelerada ou *voice-swap* sobe — o orquestrador já aplica automaticamente dedup de rodapés SEO, conversão de diálogos teatrais em prosa, condensação de catálogos mensais (`###`/bullets) e **compactação factual segura** preservando 100% das notícias e números.
  - Abaixo de **`14 KB`** (ex.: 3–4 matérias), fique atento ao tamanho do `.m4a` gerado: se o áudio passar de **`13 MB` (> 16–17 min)**, o NotebookLM provavelmente esticou dando palestra/inventando fatos — descarte e gere outro take.
- **Fluxo Best-of-2:** gerar 2 takes por programa no NotebookLM neutraliza a variância natural do modelo e permite escolher sempre o melhor take (`8,5–9,5 / 10`).

---

## 3. Régua Editorial da Rede ("Sem Filtro com Critério")

1. **Cadência Boca-Suja em CADA Matéria nas DUAS Vozes:** Em **cada matéria** (1ª e 2ª metade), tanto o Homem quanto a Mulher soltam ao menos 1 palavrão pesado (`porra`, `caralho`, `merda`, `cacete`, `puta que pariu`, `filho da puta`, `arrombado`) — jamais deixar Homem ou Mulher `> 3 min` comportado.
2. **Limites claros (o que é PROIBIDO):**
   - **Nunca xingar ou rotular o ouvinte** (nem na saudação, nem na `Voz dos Ouvintes`, nem na enquete — vetados `"floquinho"`, `"demente"`, `"esquizofrenia"`, `"burrice"`).
   - **Zero termos de violência sexual** como metáfora (ex.: proibido usar `"estupro"` para juros).
   - **Zero muletas secas de 1 palavra** (`"Exato."`, `"Exatamente."`, `"Total."`, `"Totalmente."`, `"Com certeza."`, `"Pois é."`, `"Fato."`, `"Sem dúvida."`, `"Pode crer."`, `"Isso."`, `"Clássico."`) e **zero quebra de quarta parede** (`"lendo"`, `"na pauta"`, `"na lista"`, `"provocação"`, `"alternativa"`, `"Suspira"`, `"I'll read, you roast"`).
   - **Zero aspas fabricadas na `Voz dos Ouvintes`:** reproduzir fielmente o sentido real de cada comentário sem inverter a tag `Esquerda`/`Direita`, usando os prefixos anti-inversão do `.md`.
   - **Presunção de inocência e fidelidade negativa:** manter condicional em investigações/rumores (`"suspeito"`, `"investigado"`, `"pode ter"`, `"desconhecido"` / `"não confirmado"`).
3. **Calibragem para Luto & Tragédias Reais:** Em morte de figura lendária ou tragédia com vítimas, troca breve e respeitosa sem ironia (nunca dizer `"X segundos de silêncio"`).
4. **Enquete Pingue-Pongue (4 Passos Inpuláveis) & Fecho Atômico:**
   - **ZERO palavrão na enquete**, sem numerar e sem dizer `"opção"`/`"alternativa"`.
   - **(1) Pergunta completa ANTES** → **(2) Pingue-pongue obrigatório** `A → B → A → B` na ordem exata `1ª→2ª→3ª→4ª` → **(3) 2 VOTOS OBRIGATÓRIOS EM TURNOS SEPARADOS** (`JAMAIS PULEM OS VOTOS!`, gêneros opostos votando diferente) → **(4) FECHO**: `"Deixem 5 estrelas na porra do Spotify, votem na enquete e sigam a Central do Caos!"` + `"[Alvo culpado], vai/vá/vão à merda!"` (3ª pessoa; `"à merda!"` obrigatoriamente as **DUAS ÚLTIMAS PALAVRAS**). Quem falou `"à merda!"` cala a boca → APENAS a outra voz dispara **UM único `"Fui!"`** claro e completo (zero palavra depois).

---

## 4. Copys no Chat do Gemini Notebook (Spotify & Reels)

As copys (Título + Descrição Spotify e Legenda Reels) são geradas diretamente no **chat do Google NotebookLM / Gemini Notebook**, usando os templates prontos desta pasta:
- **Spotify (PT):** [`spotify_pt_br_universal.md`](./spotify_pt_br_universal.md)
- **Spotify (EN):** [`spotify_en_the_out_of_order_dispatch.md`](./spotify_en_the_out_of_order_dispatch.md)
- **Instagram Reels (PT):** [`legenda_instagram_pt_br_universal.md`](./legenda_instagram_pt_br_universal.md)

---

## 5. Checklist de QA em 60 Segundos (Antes de Publicar no Spotify)

1. **Abertura (`0:00–0:20`):** nome do programa, nº da edição, dia da semana, data e `"Central do Caos"` limpos (no EN: conferir `"Caos"` rimando com *cows*, sem repetir 2×).
2. **Meio do episódio (check rápido de 10s aos ~70% do áudio):** continua com química e boca-suja ou esfriou?
3. **Últimos 60 segundos (Voz dos Ouvintes + Enquete + Fecho):**
   - Na `Voz dos Ouvintes`: sem inverter críticas e sem xingar ouvintes?
   - Na `Enquete`: pingue-pongue nas 4 escolhas + **duas vozes de gêneros opostos** nos 2 votos?
   - No `Fecho`: 5 estrelas + enquete + `Central do Caos` + `"vá à merda"` em 3ª pessoa + **UM único `"Fui!"`** seco sem moral depois?
4. **Vídeo Curto (Stories/Reels):** cortou os 3s finais do logo `Gemini Notebook`? Sem rostos de políticos? Arte Final no topo com legendas livres embaixo?
