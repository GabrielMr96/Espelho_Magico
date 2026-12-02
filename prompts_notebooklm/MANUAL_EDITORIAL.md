# Manual Editorial & Operacional — Rede Central do Caos

Guia prático de referência para manter consistência editorial, alta voltagem e zero alucinação nos **10 programas** da rede **Central do Caos** (`@centraldocaos.pod`).

---

## 1. Mapa de Clusters → Programas → Prompts

Para escapar do teto apertado de 5.000 caracteres do Google NotebookLM e dar identidade própria a cada nicho, os 10 programas são organizados em **4 clusters editoriais**:

| Cluster | Programas | Prompt Recomendado (Áudio) | DNA & Conflito Central |
| :--- | :--- | :--- | :--- |
| **1. Hard News & Economia** | *Boletim Fora de Ordem*<br>*Fechamento de Caixa* | [`cluster_hard_news_economia.md`](./cluster_hard_news_economia.md) | **Único cluster com choque político-econômico:** Homem pró-mercado/corte de gastos vs. Mulher anti-privilégios/bancos/desigualdade. Micro-quadro *Prêmio Cara de Pau do Dia*. |
| **2. Entretenimento, Games & Esporte** | *Pipoca Vencida*<br>*Controle Quebrado*<br>*Gol Contra* | [`cluster_entretenimento_esporte.md`](./cluster_entretenimento_esporte.md) | **100% fora de política/economia:** corneta de boteco, cinema e lobby gamer. Regra de mandos `A x B`, veto a palestrinha tática, anti-lista-telefônica em catálogos e respeito sóbrio em notícias de luto. |
| **3. Tech, IA, Trabalho & Saúde** | *Alucinação Sintética*<br>*Hackeando o Problema*<br>*Ata de Reunião*<br>*Diagnóstico Sincero* | [`cluster_tech_trabalho_saude.md`](./cluster_tech_trabalho_saude.md) | **Veto absoluto a aulas de faculdade e conselhos médicos:** Homem cético/pragmático vs. Mulher anti-golpe, anti-hype e anti-teatro corporativo. |
| **4. Internacional (EN)** | *The Out of Order Dispatch* | [`podcast_en_the_out_of_order_dispatch.md`](./podcast_en_the_out_of_order_dispatch.md) | Canadian English de *dive bar*, *Gender Lock* rígido (Homem direita/livre mercado vs. Mulher esquerda/anti-monopólio) e `"Central do Caos"` pronunciado uma única vez por menção (`Sen-trahl doo Cowss`). |

> **Alternativa única PT:** [`podcast_pt_br_universal.md`](./podcast_pt_br_universal.md) continua 100% atualizado caso queira usar um único Ctrl+C para todos os programas em português.

---

## 2. Regra de Ouro dos 12 KB (Duração no NotebookLM)

A auditoria histórica comprovou que o maior causador isolado de alucinações e queda de ritmo é gerar pautas curtas em modo longo:

| Tamanho do `.md` | Indicador no Terminal | Modo Obrigatório no NotebookLM | O Que Acontece se Ignorar |
| :--- | :--- | :--- | :--- |
| **`< 12 KB`** | `⚡ Mais curto` (amarelo) | **Mais curto / Shorter (~10 min)** | O modelo inventa palestras técnicas/táticas, esfria a 2ª metade para debate PG e distorce números. |
| **`12 KB – 30 KB`** | `Padrão` (verde) | **Padrão / Default (~14–15 min)** | Faixa ideal: ritmo elétrico, cobertura na ordem e bloco final sem pressa. |
| **`> 30 KB`** | `⚠ Padrão (mega)` (vermelho) | **Padrão** (após curadoria automática de catálogos) | Risco de 2ª metade acelerada; rode `python orquestrador.py --auditar` antes de subir. |

---

## 3. Régua Editorial da Rede ("Sem Filtro com Critério")

1. **Voltagem simétrica nas 2 metades e nas 2 vozes:** Palavrões pesados (`porra`, `caralho`, `merda`, `cacete`, `puta que pariu`, `filho da puta`, `arrombado`) precisam estar vivos tanto no **Homem** quanto na **Mulher**, na abertura, no miolo/2ª metade e no fecho — nunca deixar mais de 3 minutos seguidos em modo "analista comportado".
2. **Limites claros (o que é PROIBIDO):**
   - **Nunca xingar o ouvinte** (nem na saudação `"pirulitinhos..."` nem na provocação da enquete).
   - **Zero termos de violência sexual** como metáfora (ex.: proibido chamar juros altos de `"estupro"`).
   - **Zero quebra de quarta parede** (`"no documento"`, `"na lista"`, `"escuta a provocação"`, `"regra da casa: mandante na esquerda"`).
3. **Calibragem para Luto & Tragédias Reais:** Em morte de figura querida (ex.: ator lendário) ou tragédia com vítimas (enchentes, guerra), segurar o deboche por 15–30s com respeito seco antes de voltar à acidez na pauta seguinte ou contra autoridades incompetentes.
4. **Enquete & Fecho travados:**
   - Nunca numerar nem dizer `"opção"` (nem na apresentação, nem ao votar).
   - **Turnos separados de gêneros opostos** nos dois votos (impede a mesma voz votar 2×).
   - Mandar à merda apenas empresa/governo/órgão/figura culpada em 3ª pessoa → encerrar com **UMA única voz dizendo `"Fui!"`** seco, sem frase-resumo depois e sem eco duplo.

---

## 4. Copys Automáticas & Fluxo Diário

O orquestrador agora gera automaticamente em `copys_prontas/` (ao final de cada extração, ou sob demanda via `python orquestrador.py --so-copy`):
- **Arquivo por episódio:** `copys_prontas/<Programa #N> — Copy.md` (Título + Descrição Spotify + Legenda Reels).
- **Compilado diário único:** `copys_prontas/Copys_<AAAA-MM-DD>.md` — todos os programas do dia em um só arquivo pronto para Ctrl+C / Ctrl+V no Spotify for Creators e Instagram.

---

## 5. Checklist de QA em 60 Segundos (Antes de Publicar no Spotify)

1. **Antes do NotebookLM:** rode `python orquestrador.py --auditar` se quiser validar rapidamente se há `< 12 KB` (`⚡ Mais curto`), `> 30 KB` ou qualquer alerta estrutural.
2. **Duração do áudio gerado:** bate com a faixa do `.md`? (Se `.md < 10 KB` gerou áudio `> 14 min`, **rejeite e regenere em `Mais curto`**!)
3. **Abertura (`0:00–0:20`):** nome do programa, nº da edição, dia da semana, data e `"Central do Caos"` limpos (no EN: conferir se não gaguejou o nome da rede 2×).
4. **Últimos 60 segundos (Enquete + Fecho):**
   - Pergunta lida antes das escolhas?
   - **Duas vozes de gêneros opostos** deram votos diferentes?
   - Pediu 5 estrelas + enquete + `Central do Caos` + `"vá à merda"` em 3ª pessoa + `"Fui!"` limpo?
5. **Vídeo Curto (Stories/Reels):** cortou os 3s finais do logo `Gemini Notebook`? Sem rostos de políticos? Arte Final no topo com legendas livres embaixo?
