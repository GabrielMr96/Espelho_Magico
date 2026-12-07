# Manual Editorial & Operacional — Rede Central do Caos

Guia prático de referência para manter consistência editorial, alta voltagem e zero alucinação nos **10 programas** da rede **Central do Caos** (`@centraldocaos.pod`), gerenciado integralmente via Git nesta pasta modular (`prompts/`).

---

## 1. Arquitetura Modular de Prompts & Roleta de Dinâmicas (PT + EN)

O campo de personalização do **Google NotebookLM (Gemini Notebook)** tem limite rígido de **5.000 caracteres**. Todos os **10 programas** operam hoje com **36 combinações de roleta por programa (`360` prompts totais)** entre **3.857** e **4.364 caracteres** (`<= 4.500`, folga mínima de **636 caracteres** até o teto).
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
| **Gol Contra** | `template_base.txt` + `programas.json` + `dinamicas.json` | 3.887–4.110 | 890 | Corneta pós-rodada, *Troféu Vexame da Rodada* |
| **Pipoca Vencida** | `template_base.txt` + `programas.json` + `dinamicas.json` | 3.943–4.166 | 834 | Roteiro/bilheteria, *Hype ou Golpe?* (`>= 4` pts) |
| **Controle Quebrado** | `template_base.txt` + `programas.json` + `dinamicas.json` | 3.982–4.205 | 795 | Gameplay/monetização, Game Pass, *Hype ou Golpe?* |
| **Hackeando o Problema** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.064–4.287 | 713 | Veto a aula de PCI/RSA/criptografia, *Bullshit Seal* |
| **Alucinação Sintética** | `template_base.txt` + `programas.json` + `dinamicas.json` | 3.881–4.104 | 896 | Ganho real vs. hype de IA, *Selo Detector de Bullshit* |
| **Ata de Reunião** | `template_base.txt` + `programas.json` + `dinamicas.json` | 3.905–4.128 | 872 | Gestão e teatro corporativo, *Selo Detector de Bullshit* |
| **Diagnóstico Sincero** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.039–4.262 | 738 | Saúde sem jaleco e ressalvas, *Selo Detector de Bullshit* |
| **Fechamento de Caixa** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.124–4.347 | 653 | Bolso/mercado sem recomendação, *Selo Detector de Bullshit* |
| **Boletim Fora de Ordem** | `template_base.txt` + `programas.json` + `dinamicas.json` | 4.141–4.364 | 636 | Brasil/mundo sem panfletagem, *Selo Detector de Bullshit* |
| **The Out of Order Dispatch (EN)** | `podcast_en_the_out_of_order_dispatch.md` + `dinamicas.json` | 3.857–3.963 | 1.037 | Trava `FEMALE HOST`/`MALE HOST`, `lollipops`, sem *Daily Poll* |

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

1. **Abertura, Queda Direta & Ritmo Enxuto:**
   - **Abertura (até 15s):** dinâmica sorteada no slot `{DINAMICA_ABERTURA}` (`ataque_duplo`, `pergunta_na_lata` ou `dado_seco_e_surto`; sem piada com morte real) + vinheta oficial + `"pirulitinhos"` com adjetivo irônico ligado ao tema do dia (exemplos específicos em PT; no Dispatch em EN, **`lollipops` obrigatório** e proibido reciclar *"digital hostages"*).
   - **Queda direta na 1ª notícia:** terminou a vinheta, começa direto a 1ª matéria — **zero resumo do episódio**, zero menção a *"mergulho profundo"*, *"nossa missão"*, *"bastidores"*, *"fontes"* ou *"aspas"*. Condução segue a dinâmica sorteada (`{DINAMICA_CONDUCAO}`).
   - **Giros, Listas, `salva_ou_queima` & Quizzes (sem Enquete do Dia):** papo corrido **PROIBIDO numerar ou usar ordinais** (`"1, 2, 3"`, `"Number 1"`, `"fato 1"`, `"primeiro/segundo"`), sem letras A/B/C/D nem meta-linguagem (*"em texto puro"*, *"o que a produção separou"*); notas opostas nos quadros de 0–10 com **pelo menos 4 pontos de diferença** (nunca iguais nem coladas como 8 e 10 ou 9 e 10). O `.md` final também descarta automaticamente **quadros visuais de newsletter** (*"Real ou IA?"*, *"Spot the AI photo"*) e **enquetes/comentários de leitores das próprias newsletters** (imparcialidade, livro, votações internas), preservando notícias jornalísticas reais sobre pesquisas eleitorais/mercado (`Datafolha`, `Pew Research`, `IBGE`).
2. **Rigor, Respeito em Morte Real & Palavrão Bilateral:**
   - Fidelidade absoluta a números, datas, meses, profissões/cargos/modalidades, moedas (`US$` vs. `R$` / `€`) e ressalvas; **nunca citar nomes de portais, sites, bancos ou consultorias como fonte** (*Wall Street Journal, Bloomberg, Reuters, NYT, Semafor, UBS, Circana* etc.).
   - **Morte real:** apenas reconhecimento breve e respeitoso — **zero piada, ironia ou gíria debochada** (nunca `"empacotou"`, `"bateu as botas"`, `"foi de arrasta"` / *"kicked the bucket"*, *"croaked"*, *"bit the dust"*), inclusive para bilionários ou figuras públicas.
   - Palavrão pesado e natural nas **DUAS vozes** na 1ª e na 2ª metade; duplos sentidos devem ser **leves e maliciosos** (nunca agressivos nem grosseiros). **Zero violência sexual ou estupro (proibido inclusive como metáfora, analogia, piada ou duplo sentido)**, **zero ofensa a ouvintes** e **zero difamação ou imputação criminal sem condenação/base no texto** (nunca acusar nem rotular ninguém de *pedofilia*, *estupro*, *nazismo* ou *assassinato* em falas ou fecho).
3. **Saideira Travada por Gênero Vocal (`[MULHER]`/`[HOMEM]` e `[FEMALE HOST]`/`[MALE HOST]`):**
   - **Zero `Enquete do Dia`, `Daily Poll` ou `Voz dos Ouvintes` vinda de newsletter:** extrator (`espelho_magico.md`), `config.json`, `consolidacao.py` e `validacao.py` bloqueiam e removem enquetes/votações internas e feedback de leitores/produtos das newsletters, enquanto o prompt proíbe inventar mensagens fictícias de ouvintes.
   - **Dinâmica da Saideira (`~30s`, `{DINAMICA_SAIDEIRA}`):** executa o quadro sorteado (`aposta_de_boteco`, `dilema_de_bar`, `salva_ou_queima` sem numeração, ou `conselho_nao_solicitado`) chamando participação nos **comentários do Spotify**.
   - **Fecho exato (trava explícita por gênero vocal — jamais inverter vozes):**
     - PT `[MULHER]`: `"Deixem 5 estrelas na porra do Spotify, comentem no episódio e sigam a Central do Caos! {ALVO_FECHO}, vão à merda!"` → `[HOMEM]: "Fui!"`
     - EN `[FEMALE HOST]` *(woman's voice = sharp cynic)*: `"Drop 5 stars on fucking Spotify, leave a comment on the episode, and follow Central do Caos! [culprit of the day in 3rd person], go to hell!"` → `[MALE HOST]` *(man's voice = pragmatic pro-market)*: `"I'm out!"`

---

## 4. Copys no Chat do Gemini Notebook (Spotify & Reels)

As copys (Título + Descrição Spotify e Legenda Reels) são geradas diretamente no **chat do Google NotebookLM / Gemini Notebook**, usando os templates prontos desta pasta:
- **Spotify (PT):** [`spotify_pt_br_universal.md`](./spotify_pt_br_universal.md)
- **Spotify (EN):** [`spotify_en_the_out_of_order_dispatch.md`](./spotify_en_the_out_of_order_dispatch.md)
- **Instagram Reels (PT):** [`legenda_instagram_pt_br_universal.md`](./legenda_instagram_pt_br_universal.md)

---

## 5. Checklist de QA em 60 Segundos (Antes de Publicar no Spotify)

1. **Abertura (`0:00–0:20`):** nome do programa, nº da edição, dia da semana, data, apelido inédito nos *pirulitinhos* / *lollipops* (obrigatório no Dispatch EN) e **queda direta na 1ª notícia sem resumo/bastidores**.
2. **Meio do episódio:** ritmo enxuto sem aulas longas, zero numeração em giros/rápidas/quizzes, notas com `>= 4` pontos de diferença, **zero nomes de portais/bancos/consultorias** e zero metáforas de violência sexual.
3. **Últimos 60 segundos (Saideira + Fecho):**
   - Zero vazamento de enquete/imparcialidade/comentário de leitores das newsletters e zero mensagens fictícias inventadas?
   - Em morte real: reconhecimento breve e respeitoso sem piada ou gírias debochadas?
   - Na `Saideira`: executou o quadro sorteado (~30s, sem numeração no `salva_ou_queima`) chamando comentários no Spotify?
   - No `Fecho`: `[MULHER]` / `[FEMALE HOST]` soltou o fecho oficial pedindo 5 estrelas + comentário no episódio (sem imputação criminal/difamatória no alvo) e `[HOMEM]` / `[MALE HOST]` encerrou apenas com `"Fui!"` (ou `"I'm out!"`) sem inversão de vozes?
4. **Vídeo Curto (Stories/Reels):** cortou os 3s finais do logo `Gemini Notebook`? Sem rostos de políticos? Arte Final no topo com legendas livres embaixo?
