# Manual Editorial & Operacional — Rede Central do Caos

Guia prático de referência para manter consistência editorial, alta voltagem e zero alucinação nos **10 programas** da rede **Central do Caos** (`@centraldocaos.pod`), gerenciado integralmente via Git nesta pasta modular (`prompts/`).

---

## 1. Arquitetura Modular de Prompts & Roleta de Dinâmicas (PT + EN)

O campo de personalização do **Google NotebookLM (Gemini Notebook)** tem limite rígido de **5.000 caracteres**. Todos os **10 programas** operam hoje com **36 combinações de roleta por programa (`360` prompts totais)** entre **4.164** e **4.443 caracteres** (`<= 4.500`, folga mínima de **57 caracteres** até o teto interno de 4.500 e **557** até o limite de 5.000 do NotebookLM).
- Os **9 programas em português** compartilham um único molde estrutural ([`template_base.txt`](./template_base.txt)) preenchido automaticamente com **13 chaves fixas** declaradas em [`programas.json`](./programas.json) + **3 chaves sorteadas por episódio** vindas de [`dinamicas.json`](./dinamicas.json), sem nenhum texto hardcoded no código Python:
  - Identidade & Personas: `{PROGRAMA}`, `{CLIMA}`, `{HOMEM}`, `{MULHER}`, `{ATRITO_DINAMICA}`
  - Abertura & Pirulitinhos: `{LUTO_ABERTURA}`, `{EXEMPLOS_PIRULITINHOS}` + roleta `{DINAMICA_ABERTURA}`
  - Condução & Quadro Assinatura: `{FOCO_E_RITMO}`, `{TIPO_NOTAS_CURTAS}`, `{ASSINATURA}` + roleta `{DINAMICA_CONDUCAO}`
  - Rigor, Portais Vetados & Fecho: `{RIGOR_FACTUAL}`, `{PORTAIS_VETADOS}`, `{ALVO_FECHO}` + roleta `{DINAMICA_SAIDEIRA}`
- **Roleta de Dinâmicas (`prompts/dinamicas.json` + `historico_dinamicas.json`):**
  - **Abertura (`3`):** `ataque_duplo`, `pergunta_na_lata`, `dado_seco_e_surto`
  - **Condução (`3`):** `atrito_padrao`, `advogado_do_diabo`, `saideira_do_bar` (em mega-edições `> 30 KB`, `saideira_do_bar` recebe peso maior `3x` quando elegível)
  - **Saideira (`4`):** `aposta_de_boteco`, `dilema_de_bar`, `salva_ou_queima`, `conselho_nao_solicitado`
  - O último trio sorteado por programa é salvo em `historico_dinamicas.json` (ignorado no Git), proibindo repetição consecutiva em qualquer slot.
- Para validar **todas as 360 combinações** dos 10 programas sem chaves `{...}` sobrando e **sem mutar** `historico_dinamicas.json`, execute:

```powershell
python orquestrador.py --renderizar-prompts
```

| Programa | Arquivo / Origem | Faixa `(36 combos)` | Folga Mín. | Observação rápida |
| :--- | :--- | :---: | :---: | :--- |
| **Gol Contra** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.215–4.325 | 675 | Corneta de bar pós-rodada, *Troféu Vexame da Rodada* |
| **Pipoca Vencida** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.164–4.274 | 726 | Roteiro/bilheteria, veto *The Direct*, *Hype ou Golpe?* |
| **Controle Quebrado** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.245–4.355 | 645 | Gameplay/monetização, Game Pass, *Hype ou Golpe?* |
| **Hackeando o Problema** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.226–4.336 | 664 | Veto a aula de protocolos/criptografia, *Bullshit Seal* |
| **Alucinação Sintética** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.176–4.286 | 714 | Ganho real vs. hype de IA, *Selo Detector de Bullshit* |
| **Ata de Reunião** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.192–4.302 | 698 | Gestão e teatro corporativo, *Selo Detector de Bullshit* |
| **Diagnóstico Sincero** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.288–4.398 | 602 | Saúde sem jaleco e ressalvas, *Selo Detector de Bullshit* |
| **Fechamento de Caixa** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.288–4.398 | 602 | Bolso/mercado sem economês, *Selo Detector de Bullshit* |
| **Boletim Fora de Ordem** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.240–4.350 | 650 | Brasil/mundo sem panfletagem, *Selo Detector de Bullshit* |
| **The Out of Order Dispatch (EN)** | `podcast_en_the_out_of_order_dispatch.md` + `dinamicas.json` | 4.353–4.443 | 557 | `MALE HOST` cínico+CTA / `FEMALE HOST` prática+`"I'm out!"` |

- O pipeline salva automaticamente o `<Edição>.prompt.txt` renderizado em `temp_prompts/` (configurável via `config.json` e ignorada pelo Git), limpando tudo antes de execuções em lote ou removendo dias anteriores e substituindo apenas o programa atual em execuções avulsas.

> Detalhes granulares de portais vetados por nicho ficam centralizados em [`programas.json`](./programas.json).

---

## 2. Modo de Duração, Faixa de Ouro & Fluxo Best-of-2

- **Modo Oficial Recomendado: `Padrão / Default` para todos os programas.**
  - O modo *Mais curto / Shorter* frequentemente pula notícias inteiras e corta demais o debate.
  - Com a regra explícita de **ritmo enxuto** (poucas trocas afiadas, sem aulas longas nem analogias esticadas), o modo **Padrão** já mantém o episódio objetivo mesmo em pautas densas.
- **Faixa de Ouro do `.md`: `15–28 KB`:**
  - Acima de **`30 KB`** (mega-edições), o risco de 2ª metade acelerada ou *voice-swap* sobe — o orquestrador já aplica automaticamente agrupamento por tema (`##` + `###`), reconciliação de conflitos, conversão de diálogos teatrais em prosa, condensação de catálogos mensais e **compactação factual segura** preservando 100% das notícias e números.
  - Abaixo de **`14 KB`** (ex.: 3–4 matérias), fique atento ao tamanho do `.m4a` gerado: se o áudio passar de **`13 MB` (> 16–17 min)**, provavelmente esticou com palestra — descarte e gere outro take.
- **Fluxo Best-of-2:** gerar 2 takes por programa no NotebookLM neutraliza a variância natural do modelo e permite escolher sempre o melhor take (`8,5–9,5 / 10`).

---

## 3. Régua Editorial da Rede ("Sem Filtro com Critério")

1. **Clima de Mesa de Bar, Abertura, Queda Direta & Fim dos Cacoetes:**
   - **Tom v3.3 (amigos bem-informados no bar/pub):** dois amigos zoando notícias com falas curtas (`zero monólogo 20s+`), humor espontâneo e **sem briga forçada** quando o absurdo for óbvio (riam juntos e divirjam na prática).
   - **Abertura (até 15s):** dinâmica sorteada no slot `{DINAMICA_ABERTURA}` (`ataque_duplo`, `pergunta_na_lata` ou `dado_seco_e_surto`; sem piada com morte real) + vinheta oficial + `"pirulitinhos"` com adjetivo irônico ligado ao tema do dia (exemplos específicos em PT; no Dispatch em EN, **`lollipops` obrigatório** e proibido reciclar *"digital hostages"*).
   - **Queda direta na 1ª notícia & veto a cacoetes de estúdio:** terminou a vinheta, começa direto a 1ª matéria — **zero resumo do episódio**, zero menção a *"mergulho profundo"*, *"nossa missão"*, *"bastidores"*, *"fontes"*, *"aspas"*, e **proibido cacoete de direção** (`"Roda vinheta"`, `"Roda a vinheta"`, `"Solta a vinheta"`, `"Tá valendo"`, `"Gravando"` / EN `"Roll the intro"`, `"Hit the jingle"`, `"Cue the music"`, `"We're live"`, `"Recording"`). Em edições curtas (1–2 pautas), ir direto ao ponto sem esticar ping-pong artificial (nunca cravar suspeita, investigação ou hipótese em aberto como fato confirmado).
   - **Giros, Listas, `salva_ou_queima` & Quizzes (ancorado 100% na fonte):** papo corrido **PROIBIDO numerar ou usar ordinais** (`"1, 2, 3"`, `"Number 1"`, `"fato 1"`, `"primeiro/segundo"`), sem letras A/B/C/D nem meta-linguagem (*"em texto puro"*, *"o que a produção separou"*); **Quiz só existe quando pergunta E resposta estiverem literais na fonte** (proibido inventar da memória); notas opostas nos quadros de 0–10 com **pelo menos 4 pontos de diferença** (nunca iguais nem coladas como 8 e 10 ou 9 e 10). O `.md` final também descarta automaticamente **quadros visuais de newsletter** (*"Real ou IA?"*, *"Spot the AI photo"*), **enquetes/comentários de leitores das próprias newsletters**, **bullets de resumo duplicados no topo**, **sinopses/datas repetidas em `###`** e **premiações gigantes** (`>= 10` categorias condensadas para até `8` principais), preservando notícias reais sobre pesquisas eleitorais/mercado (`Datafolha`, `Pew Research`, `IBGE`).
2. **Rigor, Soberania da Fonte Atual, Denúncias sem Exagero & Tolerância Zero com Menores:**
   - **Soberania absoluta da fonte atual & grounding (`Gol Contra`):** elencos, clubes, técnicos, cargos e donos das fontes de hoje prevalecem sempre sobre memória de anos anteriores (nunca inverter vínculos), reforçado por desambiguação inline `(Clube)` na extração e verificação cirúrgica fail-open com Google Search (`espelho_magico/grounding.py`, desativável via `DESATIVAR_GROUNDING_ENTIDADES=1`). Além disso, no `Gol Contra`, a `Agenda do Dia` é salva por data (`controle_agenda_gol_contra.json`) e cruzada na edição seguinte com a ESPN + busca web em lote (`espelho_magico/agenda_gol.py`, desativável via `DESATIVAR_RESULTADOS_AGENDA=1`), aceitando só placares `encerrado` + `alta` confiança até o teto configurado (`8` complementares).
   - **Fale como gente (blacklist explícita de economês/MBA):** traduzir qualquer sigla ou termo técnico inevitável na hora em 1 frase simples do dia a dia. Banned PT: `"obrigação fiduciária"`, `"hipocrisia endêmica"`, `"risco soberano"`, `"pragmatismo calculista"`, `"eficiência operacional"`, `"alocação de capital"`, `"causalidade"`, `"ecossistema"`, `"relação sobrevivencialista"`, `"mitigar"`, `"precificar"`. Banned EN: `"fiduciary duty"`, `"regulatory capture"`, `"cost-benefit analysis"`, `"return on invested capital"`, `"resource allocation"`, `"systemic fragility"`, `"market efficiency"`, `"deploying capital"`.
   - **Fontes vetadas vs. veículo como assunto:** fidelidade absoluta a números, datas, meses, cargos/modalidades, moedas (`US$` vs. `R$` / `€`) e ressalvas; **nunca citar nomes de portais, sites, bancos ou consultorias como fonte** (`"segundo o portal"`, `"according to WSJ/NYT"`), **MAS obrigatório citar o nome real quando o veículo for o próprio protagonista/assunto da notícia**.
   - **Morte real:** apenas reconhecimento breve e respeitoso — **zero piada, ironia ou gíria debochada** (nunca `"empacotou"`, `"bateu as botas"`, `"foi de arrasta"` / *"kicked the bucket"*, *"croaked"*, *"bit the dust"*), inclusive para bilionários ou figuras públicas.
   - **Zero invenção de gravidade e zero quebra de quarta parede:** em denúncias ou crises, relatar apenas o que está escrito (proibido inventar detalhes ou adjetivos de gravidade ausentes) e **nunca anunciar regras do prompt no ar** (*"não estou imputando crime"* / *"not accusing anyone of a crime"*). Palavrão pesado e natural nas **DUAS vozes**; duplos sentidos devem ser **leves e maliciosos** (nunca agressivos nem grosseiros). **Tolerância zero com menores:** proibido terminantemente qualquer duplo sentido, insinuação ou piada sexual envolvendo crianças, adolescentes, personagens infantis ou atores mirins. **Zero violência sexual ou estupro (inclusive como metáfora, analogia, piada ou duplo sentido)**, **zero ofensa a ouvintes** e **zero difamação ou imputação criminal sem condenação/base no texto**.
3. **Saideira Travada por Gênero Vocal (`[APRESENTADORA (VOZ FEMININA)]`/`[APRESENTADOR (VOZ MASCULINA)]` e `[MALE HOST]`/`[FEMALE HOST]`):**
   - **Zero `Enquete do Dia`, `Daily Poll` ou `Voz dos Ouvintes` vinda de newsletter:** extrator (`espelho_magico.md`), `config.json`, `consolidacao.py` e `validacao.py` bloqueiam e removem enquetes/votações internas e feedback de leitores/produtos das newsletters, enquanto o prompt proíbe inventar mensagens fictícias de ouvintes.
   - **Dinâmica da Saideira (`~30s`, `{DINAMICA_SAIDEIRA}`):** executa o quadro sorteado (`aposta_de_boteco`, `dilema_de_bar`, `salva_ou_queima` sem numeração, ou `conselho_nao_solicitado`) chamando participação nos **comentários do Spotify**.
   - **Fecho exato (trava explícita por gênero vocal — jamais inverter vozes):**
     - PT `[APRESENTADORA (VOZ FEMININA)]` *(zoeira/desconfiada)*: `"Deixem 5 estrelas na porra do Spotify, comentem no episódio e sigam a Central do Caos! {ALVO_FECHO}, vão à merda!"` → `[APRESENTADOR (VOZ MASCULINA)]` *(pé no chão)*: `"Fui!"`
     - EN `[MALE HOST]` *(man's voice = cynical pub friend)*: `"Drop 5 stars on fucking Spotify, leave a comment on the episode, and follow Central do Caos! [culprit of the day in 3rd person], go to hell!"` → `[FEMALE HOST]` *(woman's voice = grounded practical friend)*: `"I'm out!"`

---

## 4. Copys no Chat do Gemini Notebook (Spotify & Reels · Padrão Anti-IA)

As copys (Título + Descrição Spotify, Vídeo Curto 9:16 e Legenda Reels) seguem padrão seco/autoral **sem emojis nos textos, sem enquete/voto, sem cifrão escapado (`R\$` / `\$`) e sem estética de IA**:
- **Spotify (PT):** [`spotify_pt_br_universal.md`](./spotify_pt_br_universal.md) — máx. `95` chars no título (`<Manchete> — <Cast> #<N>`, proibido começar com o nome do cast ou usar `|`), algarismos exatos, prose fluida sem listas nem cifrão escapado (`R$`, nunca `R\$`).
- **Spotify (EN):** [`spotify_en_the_out_of_order_dispatch.md`](./spotify_en_the_out_of_order_dispatch.md) — **Canadian English**, máx. `80` chars no título (`<Headline> (#<N>)`, sem `|`), algarismos exatos, sem mencionar enquete/voto e sem cifrão escapado (`$`/`US$`, nunca `\$`/`US\$`).
- **Reels Vídeo Curto (PT):** [`video_curto_pt_br_universal.md`](./video_curto_pt_br_universal.md) — corte vertical `35s–48s` (máx. `105` palavras), foco em 1 pauta, **anti-shadowban de áudio** (zero palavrão pesado), proteção a menores, arte final 9:16 escura nos últimos `2–3s`.
- **Instagram Reels Legenda (PT):** [`legenda_instagram_pt_br_universal.md`](./legenda_instagram_pt_br_universal.md) — zero emojis, zero `"Corte do..."`, zero enquete, zero `R\$`, linha 1 até `100` chars, `4` hashtags limpas e campo opcional `TEMA DO CORTE:` ao final para amarrar 100% a legenda à pauta do vídeo.

---

## 5. Checklist de QA em 60 Segundos (Antes de Publicar no Spotify)

1. **Abertura (`0:00–0:20`):** nome do programa, nº da edição, dia da semana, data, apelido inédito nos *pirulitinhos* / *lollipops* (obrigatório no Dispatch EN) e **queda direta na 1ª notícia sem resumo/bastidores**.
2. **Meio do episódio:** ritmo enxuto sem aulas longas, zero numeração em giros/rápidas/quizzes, notas com `>= 4` pontos de diferença, **zero nomes de portais/bancos/consultorias** e zero metáforas de violência sexual.
3. **Últimos 60 segundos (Saideira + Fecho):**
   - Zero vazamento de enquete/imparcialidade/comentário de leitores das newsletters e zero mensagens fictícias inventadas?
   - Em morte real: reconhecimento breve e respeitoso sem piada ou gírias debochadas?
   - Na `Saideira`: executou o quadro sorteado (~30s, sem numeração no `salva_ou_queima`) chamando comentários no Spotify?
   - No `Fecho`: em PT, `[APRESENTADORA (VOZ FEMININA)]` soltou o fecho + 5 estrelas + comentário (sem imputação criminal) e `[APRESENTADOR (VOZ MASCULINA)]` fechou só com `"Fui!"`; no *Dispatch* EN, `[MALE HOST]` soltou o fecho + `"go to hell!"` e `[FEMALE HOST]` fechou só com `"I'm out!"`?
   - Zero cacoetes de estúdio (`"Roda vinheta"`, `"Tá valendo"`, `"Roll the intro"`, `"We're live"`) e zero jargão de MBA sem tradução simples?
4. **Vídeo Curto (Reels/Stories):** máx. `105` palavras (`35s–48s`), zero palavrão pesado, zero insinuação sexual com menores, 1 única pauta, arte final `2–3s` em fundo escuro?
