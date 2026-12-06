# Prompts Modulares de Podcast, Vídeo Curto & Copys (Central do Caos)

Esta pasta centraliza todos os prompts e guias editoriais da rede **Central do Caos** (`@centraldocaos.pod`), integrados ao **Espelho Mágico** sem hardcoding no código Python e sincronizados com os 10 Google Docs da pasta **"Prompts - Central do Caos"**.

## Como funciona o Sistema Modular (9 Programas PT + 1 EN)

O **Espelho Mágico** renderiza automaticamente o prompt exato de cada programa combinando:

- [`template_base.txt`](./template_base.txt) — molde único com as **13 chaves** modulares (`{PROGRAMA}`, `{CLIMA}`, `{HOMEM}`, `{MULHER}`, `{ATRITO_DINAMICA}`, `{LUTO_ABERTURA}`, `{EXEMPLOS_PIRULITINHOS}`, `{FOCO_E_RITMO}`, `{TIPO_NOTAS_CURTAS}`, `{ASSINATURA}`, `{RIGOR_FACTUAL}`, `{PORTAIS_VETADOS}`, `{ALVO_FECHO}`).
- [`programas.json`](./programas.json) — módulos específicos de cada um dos 9 programas em português (exemplos de *pirulitinhos*, regras de foco, notas com diferença mínima de 4 pontos, portais/sites vetados por nicho e alvo do fecho) e o ponteiro externo para a edição em inglês.
- Ao gerar qualquer edição, o orquestrador valida que zero `{...}` ficou sem substituição e salva `<Edição>.prompt.txt` na pasta temporária dedicada (`temp_prompts/`, configurável via `config.json` e ignorada pelo Git), limpando os anteriores automaticamente em lote ou substituindo apenas o dia/programa no modo avulso.

```powershell
python orquestrador.py --renderizar-prompts
```

## Inventário desta Pasta

| Arquivo | Uso | Observação |
| :--- | :--- | :--- |
| [`template_base.txt`](./template_base.txt) | **Template base (PT)** | Estrutura oficial dos 9 programas PT (queda direta, ritmo enxuto, notas `>= 4` pts, `[MULHER]`/`[HOMEM]`) |
| [`programas.json`](./programas.json) | **Configuração por programa** | Parâmetros das 13 chaves dos 9 programas PT + mapeamento do prompt EN em `prompts_externos` |
| [`podcast_en_the_out_of_order_dispatch.md`](./podcast_en_the_out_of_order_dispatch.md) | **Podcast Internacional (EN)** | Prompt completo de *The Out of Order Dispatch* (*Bullshit Detector Seal*, `[WOMAN]`/`[MAN]`, `"I'm out!"`) |
| [`video_curto_pt_br_universal.md`](./video_curto_pt_br_universal.md) | **Vídeo curto 9:16 (~48–56s)** | Prompt do Video Overview (charges full-bleed e terço inferior livre para legendas) |
| [`spotify_pt_br_universal.md`](./spotify_pt_br_universal.md) | **Título e descrição Spotify (PT)** | Copiar e colar no chat do NotebookLM / Gemini Notebook |
| [`spotify_en_the_out_of_order_dispatch.md`](./spotify_en_the_out_of_order_dispatch.md) | **Spotify title & description (EN)** | Copy & paste in the NotebookLM / Gemini Notebook chat |
| [`legenda_instagram_pt_br_universal.md`](./legenda_instagram_pt_br_universal.md) | **Legenda para Instagram Reels (PT)** | Copiar e colar no chat do NotebookLM / Gemini Notebook |
| [`MANUAL_EDITORIAL.md`](./MANUAL_EDITORIAL.md) | **Manual Editorial & Checklist QA 60s** | Régua editorial, tabela das 13 chaves/programas, faixa de ouro (`15–28 KB`) e QA pré-Spotify |
