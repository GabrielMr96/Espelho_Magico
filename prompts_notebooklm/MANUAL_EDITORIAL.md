# Manual Editorial & Operacional — Rede Central do Caos

Guia prático de referência para manter consistência editorial, alta voltagem e zero alucinação nos **10 programas** da rede **Central do Caos** (`@centraldocaos.pod`).

---

## 1. Por que separar em Clusters (vs. Prompt Universal)?

O campo de personalização do **Google NotebookLM (Gemini Notebook)** tem limite rígido de **5.000 caracteres**.
- Quando 9 programas muito diferentes disputam espaço no mesmo texto ([`podcast_pt_br_universal.md`](./podcast_pt_br_universal.md), ~4.950 chars), sobra pouco espaço para travas específicas de cada nicho.
- Como cada programa já tem seu próprio caderno separado no NotebookLM, os **3 prompts de cluster PT + 1 EN** dão espaço de sobra para regras cirúrgicas por universo (o que provou resultado direto no *Hackeando #220* `4,8 → 8,7` e no *Pipoca #294* `5,6 → 8,6`).
- **Escolha prática:** prefira os **clusters** para máxima precisão — ou use [`podcast_pt_br_universal.md`](./podcast_pt_br_universal.md) se preferir 1 único Ctrl+C para todos os programas PT (ele carrega todas as travas centrais).

| Cluster | Programas | Prompt Recomendado (Áudio · **v2.2.1**) | DNA, Conflito & Quadro Assinatura (~20s) |
| :--- | :--- | :--- | :--- |
| **1. Hard News & Economia** | *Boletim Fora de Ordem*<br>*Fechamento de Caixa* | [`cluster_hard_news_economia.md`](./cluster_hard_news_economia.md) | **Único cluster com choque político-econômico:** Homem pró-mercado vs. Mulher anti-privilégios/bancos. Fechamento de Mercado *"Quem Lucrou vs. Quem Sangrou"* + quadro ***Prêmio Cara de Pau do Dia***. |
| **2. Entretenimento, Games & Esporte** | *Pipoca Vencida*<br>*Controle Quebrado*<br>*Gol Contra* | [`cluster_entretenimento_esporte.md`](./cluster_entretenimento_esporte.md) | **100% fora de política/economia:** corneta de boteco, cinema e lobby gamer. Regra de mandos `A x B`, anti-catálogo telefônico e quadros ***Hype ou Golpe?*** (nota 0–10) e ***Troféu Vexame da Rodada***. |
| **3. Tech, IA, Trabalho & Saúde** | *Alucinação Sintética*<br>*Hackeando o Problema*<br>*Ata de Reunião*<br>*Diagnóstico Sincero* | [`cluster_tech_trabalho_saude.md`](./cluster_tech_trabalho_saude.md) | **Veto a aulas de faculdade e conselhos médicos:** Homem cético pragmático vs. Mulher anti-golpe/anti-hype + quadro ***Selo Detector de Bullshit*** (nota 0–10). |
| **4. Internacional (EN)** | *The Out of Order Dispatch* | [`podcast_en_the_out_of_order_dispatch.md`](./podcast_en_the_out_of_order_dispatch.md) | Canadian English de *dive bar*, Host 1 Female / Host 2 Male lock, `"Central do Caos"` rimando com `cows`/`house` + quadro ***Peak Bullshit Award*** (nota 0–10). |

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

1. **Arquitetura v2.2.1 (3 Atos + Atrito Obrigatório + Boca-Suja Bilateral Simétrica):**
   - **Regra anti-vazamento (v2.2.1, 03/12):** o NotebookLM fala em voz alta qualquer rótulo chamativo do prompt ("rajada rápida", "quadro assinatura", "leitura limpa", "duelo relâmpago") e copia metáforas dos moldes para o programa errado ("estúdio" no futebol, "bola na rede" no cinema). Por isso os prompts descrevem **comportamentos** em vez de dar **nomes** às etapas, trazem uma lista explícita de palavras proibidas no ar e travam a enquete com cada voz dizendo a própria escolha.
   - **Ato 1 (Cold Open + Vinheta travada nos nomes oficiais):** 2 frases-soco + vinheta com dia da semana e data + saudação `"pirulitinhos ..."`.
   - **Ato 2 (Duas Velocidades + Momento Assinatura):** matérias principais em atrito real (nunca concordar em coro) + ritmo seco sem anunciar (`15–20s`/item) nos giros/notas curtas + 1 momento assinatura (~20s, sem chamá-lo de quadro) por episódio usando só fatos da fonte.
   - **Cadência Boca-Suja Simétrica:** **AMBOS** (Homem e Mulher) soltam palavrões pesados naturais na 1ª e na 2ª metade (ninguém fica `> 3 min` comportado).
2. **Limites claros:**
   - **Nunca xingar ou rotular o ouvinte** (nem na saudação, nem na `Voz dos Ouvintes`, nem na enquete) e **zero termos de violência sexual** como metáfora.
   - **Zero concordância seca de 1 palavra** e **zero quebra de quarta parede** (sem mencionar roteiro, texto, pilha de fontes, gráfico ou regras no ar).
   - **Presunção de inocência e fidelidade negativa:** manter ressalvas exatas (`"suspeito"`, `"investigado"`, `"alega"`, `"pode"`, `"existe o risco"`, `"sem ameaça imediata"`, `"ataque lento demais na prática"`, `"testado só em células"`).
3. **Calibragem para Luto & Tragédias Reais:** breve reconhecimento respeitoso antes de comentar a trajetória ou criticar autoridades.
4. **Ato 3 — Saideira (Enquete + Fecho Marca Registrada):**
   - Entrada direta sem anunciar nada: a Mulher faz a pergunta completa → pingue-pongue `H→M→H→M` das 4 escolhas na ordem exata, cada voz dizendo a **sua** escolha inteira (nunca uma voz diz duas seguidas; sem número, "opção" nem "primeira/segunda") → **2 votos diferentes em turnos separados, 1 frase-soco cada** → **Fecho no molde literal:** `"Deixem 5 estrelas na porra do Spotify, votem na enquete e sigam a Central do Caos! [Alvo culpado em 3ª pessoa], vão à merda!"` → quem falou cala a boca → só a outra voz dispara o único `"Fui!"` seco.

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
