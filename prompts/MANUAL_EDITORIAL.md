# Manual Editorial & Operacional — Rede Central do Caos

Guia prático de referência para manter consistência editorial, alta voltagem e zero alucinação nos **10 programas** da rede **Central do Caos** (`@centraldocaos.pod`), **100% sincronizado com a pasta `Prompts - Central do Caos` no Google Drive**.

---

## 1. Arquitetura Modular de Prompts (PT + EN)

O campo de personalização do **Google NotebookLM (Gemini Notebook)** tem limite rígido de **5.000 caracteres**. Todos os 10 prompts renderizados operam hoje entre **4.231** e **4.491 caracteres** (`<= 4.500`, com folga mínima de **509 caracteres** até o teto).
- Os **9 programas em português** compartilham um único molde estrutural ([`template_base.txt`](./template_base.txt)) preenchido automaticamente com **13 chaves** declaradas na configuração externa [`programas.json`](./programas.json), sem nenhum texto hardcoded no código Python:
  - Identidade & Personas: `{PROGRAMA}`, `{CLIMA}`, `{HOMEM}`, `{MULHER}`, `{ATRITO_DINAMICA}`
  - Abertura & Pirulitinhos: `{LUTO_ABERTURA}`, `{EXEMPLOS_PIRULITINHOS}`
  - Condução & Quadro Assinatura: `{FOCO_E_RITMO}`, `{TIPO_NOTAS_CURTAS}`, `{ASSINATURA}`
  - Rigor, Portais Vetados & Fecho: `{RIGOR_FACTUAL}`, `{PORTAIS_VETADOS}`, `{ALVO_FECHO}`
- Para validar ou inspecionar todos os prompts renderizados sem chaves `{...}` sobrando, execute:

```powershell
python orquestrador.py --renderizar-prompts
```

- Além disso, o pipeline salva automaticamente o arquivo `.prompt.txt` renderizado na pasta temporária dedicada (`temp_prompts/`, configurável via `config.json` e ignorada pelo Git), limpando tudo antes de execuções em lote ou removendo dias anteriores e substituindo apenas o programa atual em execuções avulsas.

| Programa | Arquivo / Origem do Prompt | Foco, Portais Vetados & Quadro Assinatura |
| :--- | :--- | :--- |
| **Gol Contra** | `template_base.txt` + `programas.json` | Corneta pós-rodada, mandos `A x B`, agenda > 12 jogos, **portais:** *ge, UOL, ESPN, Lance!, CNN, Bloomberg*, quadro ***Troféu Vexame da Rodada***. |
| **Pipoca Vencida** | `template_base.txt` + `programas.json` | Roteiro, direção, bilheteria vs. orçamento, catálogos > 8 títulos, **portais:** *The Wrap, Variety, Deadline, Omelete, IGN, O Vício, Bloomberg*, quadro ***Hype ou Golpe?*** (`>= 4` pts de diferença). |
| **Controle Quebrado** | `template_base.txt` + `programas.json` | Gameplay, FPS, hitbox, bug, monetização, listas Game Pass/PS Plus, **portais:** *IGN, Bloomberg, Kotaku, Eurogamer, Voxel, The Enemy, Canaltech*, quadro ***Hype ou Golpe?*** (`>= 4` pts de diferença). |
| **Hackeando o Problema** | `template_base.txt` + `programas.json` | Impacto prático de tech e cibersegurança **sem aula longa de protocolos (PCI, RSA, criptografia, nuvem)**, **portais:** *Tecnoblog, Canaltech, Olhar Digital, Bloomberg, The Verge, TechCrunch*, quadro ***Selo Detector de Bullshit*** (`>= 4` pts de diferença). |
| **Alucinação Sintética** | `template_base.txt` + `programas.json` | Ganho real vs. promessa inflada de IA sem aula técnica, **portais:** *Tecnoblog, Canaltech, Bloomberg, The Verge, TechCrunch, The Information*, quadro ***Selo Detector de Bullshit*** (`>= 4` pts de diferença). |
| **Ata de Reunião** | `template_base.txt` + `programas.json` | Mercado de trabalho, gestão e teatro corporativo, **portais:** *Bloomberg, Valor, Exame, InfoMoney, Wall Street Journal, TechCrunch*, quadro ***Selo Detector de Bullshit*** (`>= 4` pts de diferença). |
| **Diagnóstico Sincero** | `template_base.txt` + `programas.json` | Saúde sem jaleco nem conselho médico (ressalvas em células/animais/amostras pequenas/correlação vs. causa), **portais:** *g1, UOL, VivaBem, Folha, BBC, Metrópoles, Bloomberg*, quadro ***Selo Detector de Bullshit*** (`>= 4` pts de diferença). |
| **Fechamento de Caixa** | `template_base.txt` + `programas.json` | Bolso, mercado, juros, câmbio e balanços sem recomendação, notas/indicadores em giro contínuo, **portais:** *Bloomberg, Valor, InfoMoney, Brazil Journal, Reuters, Estadão*, quadro ***Selo Detector de Bullshit*** (`>= 4` pts de diferença). |
| **Boletim Fora de Ordem** | `template_base.txt` + `programas.json` | Brasil e mundo sem panfletagem, veto a culpa antes de condenação, **portais:** *g1, Folha, Estadão, UOL, CNN, Bloomberg, Reuters*, quadro ***Selo Detector de Bullshit*** (`>= 4` pts de diferença). |
| **The Out of Order Dispatch (EN)** | [`podcast_en_the_out_of_order_dispatch.md`](./podcast_en_the_out_of_order_dispatch.md) | After-hours dive bar (US/CA/Global), apelido inédito ligado à manchete (zero *"digital hostages"*), **outlets:** *Bloomberg, Reuters, NYT, Toronto Star, Globe and Mail, IGN*, quadro ***Bullshit Detector Seal*** (`>= 4` pts apart), `[WOMAN]`/`[MAN]` lock + `"I'm out!"`. |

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
   - **Abertura (até 15s):** 1 provocação curta de cada (máx. 10 palavras; sem piada com morte real) + vinheta oficial + `"pirulitinhos"` com adjetivo irônico ligado ao tema do dia (exemplos específicos em PT; no Dispatch em EN, proibido reciclar *"digital hostages"*).
   - **Queda direta na 1ª notícia:** terminou a vinheta, começa direto a 1ª matéria — **zero resumo do episódio**, zero menção a *"mergulho profundo"*, *"nossa missão"*, *"bastidores"*, *"fontes"* ou *"aspas"*.
   - **Giros, Listas & Quizzes:** papo corrido **sem ler números de ordem nem letras A/B/C/D**; notas opostas nos quadros de 0–10 com **pelo menos 4 pontos de diferença** (nunca iguais nem coladas como 8 e 10 ou 9 e 10).
2. **Rigor, Respeito em Morte Real & Palavrão Bilateral:**
   - Fidelidade absoluta a números, datas, meses, profissões/cargos/modalidades, moedas (`US$` vs. `R$` / `€`) e ressalvas; **nunca citar nomes de portais ou sites**.
   - **Morte real:** apenas reconhecimento breve e respeitoso — **zero piada, ironia ou gíria debochada** (nunca `"empacotou"`, `"bateu as botas"`, `"foi de arrasta"` / *"kicked the bucket"*, *"croaked"*, *"bit the dust"*), mesmo para bilionários, executivos ou figuras públicas.
   - Palavrão pesado e natural nas **DUAS vozes** na 1ª e na 2ª metade; **zero violência sexual**, **zero ofensa a ouvintes** e **zero difamação ou imputação criminal sem condenação/base no texto** (nunca acusar nem rotular ninguém de *pedofilia*, *estupro*, *nazismo* ou *assassinato* em provocações, comentários ou no fecho `"vão à merda!"` / `"go to hell!"`).
3. **Saideira Travada por Voz (`[MULHER]`/`[HOMEM]` e `[WOMAN]`/`[MAN]`):**
   - **`Voz dos Ouvintes`:** rebater apenas o argumento com respeito — **jamais xingar, ironizar ou rotular quem comentou** (zero *"arrombado"*, *"imbecil"* ou *"iludido"*). Se **NÃO** houver seção/comentários de ouvintes no roteiro, é **PROIBIDO inventar ou simular mensagens fictícias** — pular direto para a enquete.
   - **Enquete:** apenas a Mulher lê a pergunta inteira e comenta a escolha inicial; alternam lendo só o texto puro das alternativas (**proibido usar números ou ordinais**: *"opção 1/2/3/4"*, *"primeira"*, *"segunda"*, *"terceira"*, *"quarta"*, *"a próxima"*, *"a última"*); votos diferentes em **1 frase curta cada**.
   - **Fecho exato (jamais inverter vozes):** Mulher dispara as 5 estrelas no Spotify + enquete + Central do Caos + alvo culpado em 3ª pessoa (`"vão à merda!"` / `"go to hell!"`); Homem encerra seco com `"Fui!"` / `"I'm out!"`.

---

## 4. Copys no Chat do Gemini Notebook (Spotify & Reels)

As copys (Título + Descrição Spotify e Legenda Reels) são geradas diretamente no **chat do Google NotebookLM / Gemini Notebook**, usando os templates prontos desta pasta:
- **Spotify (PT):** [`spotify_pt_br_universal.md`](./spotify_pt_br_universal.md)
- **Spotify (EN):** [`spotify_en_the_out_of_order_dispatch.md`](./spotify_en_the_out_of_order_dispatch.md)
- **Instagram Reels (PT):** [`legenda_instagram_pt_br_universal.md`](./legenda_instagram_pt_br_universal.md)

---

## 5. Checklist de QA em 60 Segundos (Antes de Publicar no Spotify)

1. **Abertura (`0:00–0:20`):** nome do programa, nº da edição, dia da semana, data, apelido inédito nos *pirulitinhos* e **queda direta na 1ª notícia sem resumo/bastidores**.
2. **Meio do episódio:** ritmo enxuto sem aulas longas, notas com `>= 4` pontos de diferença, **zero nomes de portais/sites** e palavrão natural nas duas vozes até o fim.
3. **Últimos 60 segundos (Voz dos Ouvintes + Enquete + Fecho):**
   - Na `Voz dos Ouvintes`: sem xingar/rotular ouvintes — e sem inventar mensagens fictícias caso a seção não exista no `.md`?
   - Em morte real: reconhecimento breve e respeitoso sem piada ou gírias debochadas?
   - Na `Enquete`: Mulher leu a pergunta, zero números/ordinais nas 4 alternativas, dois votos diferentes de 1 frase?
   - No `Fecho`: `[MULHER]` soltou o fecho oficial sem imputação criminal/difamatória no alvo e `[HOMEM]` encerrou apenas com `"Fui!"` (ou `"I'm out!"`)?
4. **Vídeo Curto (Stories/Reels):** cortou os 3s finais do logo `Gemini Notebook`? Sem rostos de políticos? Arte Final no topo com legendas livres embaixo?
