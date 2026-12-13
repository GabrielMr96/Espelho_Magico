# Prompts Modulares de Podcast, Vídeo Curto & Copys (Central do Caos)

Esta pasta centraliza todos os prompts e guias editoriais da rede **Central do Caos** (`@centraldocaos.pod`), integrados ao **Espelho Mágico** sem hardcoding no código Python.

## Como funciona o Sistema Modular + Roleta (9 Programas PT + 1 EN)

O **Espelho Mágico** renderiza automaticamente o prompt exato de cada programa (todas as **36 combinações × 10 programas = `360` prompts** ficam entre **3.943** e **4.329 caracteres**, abaixo de `4.500` para respeitar com folga o limite de `5.000` do NotebookLM) combinando:

- [`template_base.txt`](./template_base.txt) — molde único com **13 chaves fixas** + **3 slots dinâmicos** (`{DINAMICA_ABERTURA}`, `{DINAMICA_CONDUCAO}`, `{DINAMICA_SAIDEIRA}`).
- [`programas.json`](./programas.json) — módulos específicos de cada um dos 9 programas em português (exemplos de *pirulitinhos*, regras de foco, notas com diferença mínima de 4 pontos, portais/sites vetados por nicho e alvo do fecho) e o ponteiro externo para a edição em inglês.
- [`dinamicas.json`](./dinamicas.json) — roleta externa de variação diária (PT e EN) com `3` módulos de abertura × `3` de condução × `4` de saideira (`36` combinações). O sorteio evita repetição consecutiva gravando o último trio em `historico_dinamicas.json` (ignorado no Git) e prioriza `saideira_do_bar` em mega-edições (`> 30 KB`).
- Ao gerar qualquer edição, o orquestrador valida zero `{...}` pendente e salva `<Edição>.prompt.txt` na pasta temporária dedicada (`temp_prompts/`, configurável via `config.json` e ignorada pelo Git), limpando os anteriores automaticamente em lote ou substituindo apenas o dia/programa no modo avulso.

```powershell
python orquestrador.py --renderizar-prompts
```

O comando `--renderizar-prompts` valida todas as `360` combinações (`min–max` chars e `0` chaves pendentes) **sem mutar** `historico_dinamicas.json`.

## Inventário desta Pasta

| Arquivo | Uso | Observação |
| :--- | :--- | :--- |
| [`template_base.txt`](./template_base.txt) | **Template base (PT)** | Estrutura oficial dos 9 programas PT (trava `VOZ FEMININA`/`VOZ MASCULINA`, proteção a menores, roleta 3 slots, CTA Spotify) |
| [`programas.json`](./programas.json) | **Configuração por programa** | Parâmetros das 13 chaves fixas dos 9 programas PT + mapeamento do prompt EN em `prompts_externos` |
| [`dinamicas.json`](./dinamicas.json) | **Roleta de dinâmicas (PT + EN)** | `3` aberturas × `3` conduções × `4` saideiras com trava de gênero (`APRESENTADORA`/`APRESENTADOR` e `FEMALE HOST`/`MALE HOST`) |
| [`podcast_en_the_out_of_order_dispatch.md`](./podcast_en_the_out_of_order_dispatch.md) | **Podcast Internacional (EN)** | Prompt de *The Out of Order Dispatch* (`FEMALE HOST`/`MALE HOST`, `lollipops`, proteção a menores, `"I'm out!"`) |
| [`video_curto_pt_br_universal.md`](./video_curto_pt_br_universal.md) | **Vídeo curto 9:16 (`35s–48s`)** | Prompt do Video Overview (1 pauta, máx. 105 palavras, anti-shadowban sem palavrão pesado, arte final `2–3s`) |
| [`video_youtube_boletim_fora_de_ordem.txt`](./video_youtube_boletim_fora_de_ordem.txt) | **Vídeo explicativo YouTube (Boletim)** | Prompt validado para vídeo explicativo dark editorial/graphic novel do *Boletim Fora de Ordem* |
| [`template_video_youtube.txt`](./template_video_youtube.txt) | **Template YouTube (futuros programas)** | Molde parametrizado (`{PROGRAMA}`, `{FOCO_EDITORIAL_YT}`, `{ASSINATURA_YT}`, etc.) sem impactar `--renderizar-prompts` |
| [`spotify_pt_br_universal.md`](./spotify_pt_br_universal.md) | **Título e descrição Spotify (PT)** | Padrão anti-IA sem emojis/listas/enquete (`<= 95` chars no título) |
| [`spotify_en_the_out_of_order_dispatch.md`](./spotify_en_the_out_of_order_dispatch.md) | **Spotify title & description (EN)** | Canadian English, zero emojis/polls/pipes (`<= 80` chars title) |
| [`legenda_instagram_pt_br_universal.md`](./legenda_instagram_pt_br_universal.md) | **Legenda para Instagram Reels (PT)** | Padrão seco sem emojis, sem `"Corte do..."` e `4` hashtags anti-shadowban |
| [`MANUAL_EDITORIAL.md`](./MANUAL_EDITORIAL.md) | **Manual Editorial & Checklist QA 60s** | Régua editorial, tabela das 13 chaves/programas, faixa de ouro (`15–28 KB`) e QA pré-Spotify |
