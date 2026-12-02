# Prompts para Podcasts, Vídeos Curtos & Copys (Central do Caos)

Esta pasta reúne os prompts oficiais, os **prompts especializados por cluster editorial** e o [`MANUAL_EDITORIAL.md`](./MANUAL_EDITORIAL.md) da rede **Central do Caos** (`@centraldocaos.pod`), integrados ao **Espelho Mágico**.

## Como funciona

Todos os arquivos `.md` gerados pelo **Espelho Mágico** trazem automaticamente na **linha 1 (`#`)** o nome do programa, o número da edição, o dia da semana e a data:

```markdown
# Controle Quebrado #293 — terça-feira, 1 de dezembro de 2026
# The Out of Order Dispatch #84 — Tuesday, December 1, 2026
```

Graças a isso, **você não precisa editar o nome do programa nem a edição no prompt**: basta copiar o prompt do cluster correspondente (todos com `< 5.000` caracteres, dentro do limite do Google NotebookLM).

## Prompts de Áudio (por Cluster Editorial — Recomendado)

| Arquivo | Cluster / Idioma | Programas atendidos |
| :--- | :--- | :--- |
| [`cluster_hard_news_economia.md`](./cluster_hard_news_economia.md) | **Cluster 1 — Hard News & Economia** (PT) | *Boletim Fora de Ordem* · *Fechamento de Caixa* |
| [`cluster_entretenimento_esporte.md`](./cluster_entretenimento_esporte.md) | **Cluster 2 — Entretenimento, Games & Esporte** (PT) | *Pipoca Vencida* · *Controle Quebrado* · *Gol Contra* |
| [`cluster_tech_trabalho_saude.md`](./cluster_tech_trabalho_saude.md) | **Cluster 3 — Tech, IA, Trabalho & Saúde** (PT) | *Alucinação Sintética* · *Hackeando o Problema* · *Ata de Reunião* · *Diagnóstico Sincero* |
| [`podcast_en_the_out_of_order_dispatch.md`](./podcast_en_the_out_of_order_dispatch.md) | **Cluster 4 — Internacional** (EN) | *The Out of Order Dispatch* |
| [`podcast_pt_br_universal.md`](./podcast_pt_br_universal.md) | **Universal PT** *(alternativa única)* | Todos os 9 programas em Português em um único Ctrl+C |

## Vídeo Curto, Copys Automáticas & Manual

| Arquivo | Uso | Observação |
| :--- | :--- | :--- |
| [`video_curto_pt_br_universal.md`](./video_curto_pt_br_universal.md) | **Vídeo curto 9:16 (~48–56s)** (Video Overview) | Charges full-bleed sem rostos de políticos + Arte Final no topo com terço inferior livre para legendas |
| [`spotify_pt_br_universal.md`](./spotify_pt_br_universal.md) | **Título e descrição Spotify** (PT) | Usado automaticamente pelo orquestrador em `copys_prontas/` (ou no chat do NotebookLM) |
| [`spotify_en_the_out_of_order_dispatch.md`](./spotify_en_the_out_of_order_dispatch.md) | **Spotify title & description** (EN) | Usado automaticamente pelo orquestrador em `copys_prontas/` (ou no chat do NotebookLM) |
| [`legenda_instagram_pt_br_universal.md`](./legenda_instagram_pt_br_universal.md) | **Legenda para Instagram Reels** (PT) | Usado automaticamente pelo orquestrador em `copys_prontas/` (ou no chat do NotebookLM) |
| [`MANUAL_EDITORIAL.md`](./MANUAL_EDITORIAL.md) | **Manual Editorial & Checklist QA 60s** | Régua de voltagem, limites do *Sem Filtro*, regra dos 12 KB e revisão rápida pré-Spotify |

## Regra de Ouro dos 12 KB (Duração no NotebookLM)

| Tamanho do `.md` | Indicador do Orquestrador | Modo no NotebookLM |
| :--- | :--- | :--- |
| **`< 12 KB`** | `⚡ Mais curto` | **OBRIGATÓRIO: Mais curto / Shorter (~10 min)** |
| **`12 KB – 30 KB`** | `Padrão` | **Padrão / Default (~14–15 min)** |
| **`> 30 KB`** | `⚠ Padrão (mega)` | **Padrão** (rode `python orquestrador.py --auditar` antes) |
