# Capas dos Programas — Card Final Fixo de Reels (9:16 · 1080×1920)

Coloque nesta pasta (`assets/capas/`) as artes quadradas de capa de cada programa da **Central do Caos**.

Quando `--pos-producao` processa um Reel (`.mp4`), ele corta a vinheta final do NotebookLM (`--corte-final`) e anexa automaticamente um **end-card dark editorial padronizado de 2,5s (1080×1920)** com:
- Fundo escuro em degradê full-bleed;
- Capa do programa centralizada na metade superior/central;
- Título limpo `[NOME DO PROGRAMA] #[N]` (ou `[NOME DO PROGRAMA]` se o arquivo não trouxer número de edição);
- Subtítulo `"Central do Caos · Ouça no Spotify"` e selo `"link na bio"`;
- **Terço inferior 100% livre** (`y >= 1280`) para legendas nativas e interface do Instagram Reels / YouTube Shorts / TikTok;
- Fade-in/fade-out suave de vídeo e áudio estéreo `44100 Hz` sem desalinhamento AAC.

---

## Nomes de Arquivo Esperados (10 Programas)

Formatos aceitos automaticamente (nesta ordem de prioridade): **`.png`**, **`.jpg`**, **`.jpeg`** ou **`.webp`**.
Resolução recomendada da capa original: **1080×1080 px** ou **1400×1400 px** (1:1).

| Programa | Arquivo esperado em `assets/capas/` |
| :--- | :--- |
| **Boletim Fora de Ordem** | `boletim_fora_de_ordem.png` (ou `.jpg`) |
| **Fechamento de Caixa** | `fechamento_de_caixa.png` (ou `.jpg`) |
| **Gol Contra** | `gol_contra.png` (ou `.jpg`) |
| **The Out of Order Dispatch** | `the_out_of_order_dispatch.png` (ou `.jpg`) |
| **Ata de Reunião** | `ata_de_reuniao.png` (ou `.jpg`) |
| **Alucinação Sintética** | `alucinacao_sintetica.png` (ou `.jpg`) |
| **Diagnóstico Sincero** | `diagnostico_sincero.png` (ou `.jpg`) |
| **Hackeando o Problema** | `hackeando_o_problema.png` (ou `.jpg`) |
| **Pipoca Vencida** | `pipoca_vencida.png` (ou `.jpg`) |
| **Controle Quebrado** | `controle_quebrado.png` (ou `.jpg`) |

---

## Como o Programa e o Número `#N` São Detectados

O pós-processador identifica automaticamente o programa e o número da edição a partir do **nome do arquivo `.mp4`** (ou do metadado `title` do vídeo):
- Exemplos com edição: `Boletim Fora de Ordem #362.mp4`, `gol_contra_233.mp4`, `Pipoca Vencida ed 320.mp4` → renderiza `BOLETIM FORA DE ORDEM #362`.
- Exemplo sem número: `Hackeando o Problema.mp4` → renderiza `HACKEANDO O PROBLEMA`.

## Controles e Fallback Gracioso

- **Fallback seguro:** se a imagem `assets/capas/<slug>.png` (ou `.jpg`) ainda não estiver na pasta, o pipeline **não falha** — apenas registra um aviso informativo e gera o Reel normalmente sem o card de capa.
- **Desativar sob demanda:** passe `--sem-card-final` junto com `--pos-producao` (ou ajuste `"card_final_ativo": false` em `config.json["pos_producao"]`).
- **Trilha curta opcional no card:** se desejar uma assinatura sonora curta de `2,5s` no card final em vez de silêncio limpo, adicione `assets/vinhetas/card_final.mp3` (ou `.wav`/`.m4a`).
