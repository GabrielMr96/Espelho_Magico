# Orquestrador Espelho Mágico 🧙‍♂️

Automação que lê newsletters do Gmail (marcador `Espelho_Magico`), arranca o lixo (anúncios, patrocínios, CTAs, rodapés e créditos fotográficos) e converte o puro suco da informação em Markdown rigorosamente estruturado e limpo para injeção no NotebookLM. Os arquivos são salvos localmente e sincronizados com o Google Drive.

## 🔄 Fluxo de Processamento

1. **Busca Resiliente no Gmail + Dupla Verificação Web Paralela + Feeds RSS Nativos**:
   - Busca e-mails **não lidos** no marcador configurado (`Espelho_Magico`), com pacing e backoff automático para respeitar limites do Google Cloud (Rate Limit 403).
   - Verifica em paralelo (`ThreadPoolExecutor`) nos arquivos públicos dos sites oficiais (`the news`, `tns money`, `MoneyDrops`, `tns health`, `tns sports`, `tns business`, `TechDrops`, `tns better work`, `aidrops` e `peak`) se alguma edição não chegou no Gmail, com **auto-sincronização** de `controle_fontes.json` caso o último `.md` local tenha sido apagado manualmente.
   - Para **Hackeando o Problema** (Tecnoblog Segurança), **Pipoca Vencida** (O Vício Filmes + Séries + Streaming) e **Controle Quebrado** (O Vício Games), lê os feeds RSS diretamente com **paginação automática** (`?paged=N`), deduplicação dupla (URL canônica + título/data-hora em `controle_noticias.json`), janela horária configurável (`hora_minima: "16:50"`) e trava de 1 edição/dia (bypass via `--so-rss`, `--grupo` ou `--forcar-pares`).
   - Também permite extração avulsa diretamente via `--url <link>`.
2. **Agrupamento Inteligente + Pares com Stand By Unificado**: Agrupa mensagens por newsletter (mapeamento em `config.json`), calcula a numeração sequencial da próxima edição e concatena automaticamente pares configurados (`tns money` + `MoneyDrops` em ter/qui no *Fechamento de Caixa*; `TechDrops` seg/qua + `tns business` ter/qui no *Ata de Reunião*, com *stand by* automático até o par chegar, `tns better work` independente e filtro anti-repetição na edição de sexta do `TechDrops`). No *Boletim Fora de Ordem*, se apenas a edição noturna (`the news NIGHT`) estiver presente sem a manhã seguinte, pergunta se deseja extrair sozinha ou aguardar em *stand by*.
3. **Pré-limpeza HTML → Markdown**: Converte tabelas de layout para blocos enxutos, preserva linhas de tabelas de dados (cotações/mercados), remove menus/rodapés web (`<nav>`, `<footer>`, `<aside>`), blocos de "Leia mais sobre..." e créditos fotográficos puros (`Manoella Mello | Globo`, `Fortune | Getty Images`), economizando até 90% dos tokens antes do envio à IA.
4. **Extração Literal com IA (Circuit Breaker, Cache de Partes e Segunda Passagem Seletiva)**:
   - Extrai o conteúdo sem resumir ou parafrasear usando o Gemini (`gemini-4-hydrogen` como prioridade no tier gratuito), com rotação de chaves, **Circuit Breaker / Cooldown** automático (evita insistir em chave com `429` por 60s ou modelo instável em `503`/`504` por 90s), pausa curta de retentativa no tier principal (`PAUSA_ANTES_DOWNGRADE`) antes de baixar para modelos `lite`/`gemma`, e fallback para provedor alternativo `ALT_*` ou Perplexity com busca web desativada.
   - Entradas extensas são fatiadas preventivamente priorizando fronteiras de artigos datados de feed e categorias de newsletter (`MAX_CHARS_POR_CHAMADA`), com **checkpointing local** em `.cache_partes/` (se uma parte falhar no meio, a próxima execução retoma exatamente de onde parou) e auto-divisão binária reativa em caso de `504` ou `413`.
   - Chamadas auxiliares leves (auditoria estrutural e revisão) usam timeout curto (`GEMINI_TIMEOUT_AUX=35s`; `60s` para compactação de seções `>= 4 KB`) para falhar/trocar rápido sem travar o grupo.
5. **Placares Esportivos**: No *Gol Contra*, injeta automaticamente os placares do dia anterior via API pública da ESPN logo abaixo do cabeçalho `# Data`, filtrando por ligas de elite e clubes de destaque.
6. **Dupla Verificação, Curadoria Editorial, Compactação Factual & Pré-processador TTS**:
   - Valida as regras pós-extração com exibição compacta no terminal quando tudo passa (`✔`/`🔧`) e tabela detalhada automaticamente em avisos/falhas ou com `--verbose`;
   - Descarta **quadros puramente visuais de newsletters** (*"Real ou IA?"*, *"Adivinhe qual imagem foi feita por IA"*, *"Spot the AI photo"*) sem afetar notícias reais sobre modelos de imagem/vídeo, e remove qualquer resquício de `Enquete do Dia` / `Daily Poll`;
   - Normaliza marcas e siglas para TTS (`Disney Plus`, `Paramount Plus`, `MGM Plus`, `Zul Plus`, `Universo DC`, `ESET`, `Xbox`), traduz tickers B3 (`YDUQ3` → `Yduqs`, `AZZA3` → `Azzas 2154`, etc.), expande siglas opacas (`NYFCC`, `IFIX`, `RSI`, `HPMA`), traduz cabeçalhos ingleses de newsletters PT, limpa referências a portais fonte, remove stubs órfãos, duplas introduções, rodapés SEO repetidos de franquia e teasers link-bait (PT e EN), converte transcrições longas de diálogos de cena/roteiro em prosa jornalística, realoca `Em alta`/`Em baixa` e deduplica `Fechamento de Mercado`;
   - Consolida pautas e franquias do mesmo assunto respeitando promoções da Revisão Estrutural (sem roubar `###` irmãos), condensa listas mensais extensas de streaming e cinema (`###` por obra), executa **compactação factual segura** de seções extensas apenas em mega-edições (`> 30 KB`, preservando 100% das notícias, subtítulos `###` e números), converte tags de `Voz dos Ouvintes` em prefixos anti-inversão com cálculo automático de `Imparcial` e exibe no resumo final o **Cluster + modo Padrão** de cada programa (`Cluster 1/2/3/EN`).
7. **Publicação, Roleta de Dinâmicas & Telemetria**: Salva o `.md` na pasta de trabalho temporária `resultados_markdown/` (limpa automaticamente a cada execução — todos os `.md` anteriores no modo lote, ou dias anteriores + programa atual no modo avulso, enquanto a numeração `#N` continua versionada em `controle_edicoes.json` e o histórico anti-repetição de 14 dias do *Ata de Reunião* fica salvo em `historico_pautas.json`), sorteia as 3 dinâmicas anti-repetição (`prompts/dinamicas.json` + `historico_dinamicas.json`, com peso extra para `saideira_do_bar` em mega-edições `> 30 KB`), renderiza o prompt do podcast em `temp_prompts/` (`3.946–4.423` chars), grava telemetria em `metricas_execucao.jsonl`, envia/atualiza no Google Drive, marca e-mails como lidos e emite aviso sonoro discreto (`--sem-som`).

## 🚀 Como rodar

1. **Ambiente**
   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. **Chaves e credenciais**
   * Copie `.env.example` para `.env` e preencha ao menos `GEMINI_API_KEY` (uma ou mais chaves separadas por vírgula para rotação).
   * Coloque o `credentials.json` (OAuth do Google Cloud com APIs Gmail e Drive habilitadas) na raiz ou na pasta indicada por `ESPELHO_SECRETS_DIR`. O `token.json` é gerado automaticamente no primeiro login via navegador.

3. **Execução**
   ```powershell
   python orquestrador.py                       # modo normal (dashboard limpo + Gmail + sites & RSS em paralelo)
   python orquestrador.py --status              # painel instantâneo do estado local de todos os 10 programas
   python orquestrador.py --auditar             # pré-auditoria QA nos MDs de hoje (ou passe filtros/caminhos)
   python orquestrador.py --metricas            # telemetria histórica de tempo, KB, modelos e avisos (últimos 30d)
   python orquestrador.py --so-rss              # roda apenas os 3 programas via RSS (ignora trava das 16:50)
   python orquestrador.py --desfazer "Boletim"  # reverte último registro de controle_fontes.json para reextrair
   python orquestrador.py --dry-run -v          # simulação com logs detalhados de modelos/tentativas no terminal
   python orquestrador.py --grupo "the news"    # filtra apenas um grupo específico
   python orquestrador.py --unificar sim        # mescla 2+ e-mails do mesmo grupo sem perguntar
   python orquestrador.py --url "https://..."   # extrai diretamente a partir do link de uma edição online
   python orquestrador.py --sem-web             # consulta apenas o Gmail, desativando a verificação nos sites
   python orquestrador.py --forcar-pares        # ignora o stand by dos pares e extrai o que já chegou
   python orquestrador.py --ia alt              # usa o provedor alternativo configurado no .env nesta execução
   python orquestrador.py --sem-interacao       # para execução automatizada (Agendador de Tarefas)
   python orquestrador.py --sem-som             # silencia o aviso sonoro ao concluir
   python orquestrador.py --help                # opções disponíveis
   ```

## ⚙️ Configuração

| Onde | O quê |
| --- | --- |
| `config.json` | Mapeamento de prefixos → títulos, arquivos públicos e feeds RSS (`fontes_web`), diretrizes específicas por fonte (`dicas_por_prefixo`), idioma (`prefixos_ingles`), deduplicação por título + data/hora (`prefixos_deduplicar_noticias`), ordem de modelos Gemini e filtros de ligas/clubes |
| `.env` | Chaves de API (`GEMINI_API_KEY`, `ALT_*`, `PERPLEXITY_API_KEY`), `IA_PADRAO`, timeouts (`GEMINI_TIMEOUT`, `GEMINI_TIMEOUT_AUX`), circuit breaker (`COOLDOWN_429_SEG`, `COOLDOWN_503_SEG`), retentativas (`MAX_RODADAS`, `BACKOFF_*`, `PAUSA_ANTES_DOWNGRADE`), segunda passagem (`DUPLA_PASSAGEM_REVISAO`), compactação de mega-edições (`COMPACTAR_MEGA_EDICAO*`, `CONDENSAR_CATALOGO_MAX_ITENS`), tamanho máximo por chamada (`MAX_CHARS_POR_CHAMADA`), verificação web (`VERIFICAR_FONTES_WEB`), workers paralelos (`MAX_WORKERS`), som (`NOTIFICAR_SOM`), pasta segura de credenciais (`ESPELHO_SECRETS_DIR`), IDs de pasta do Drive, label do Gmail |
| `espelho_magico/prompts/` | Diretrizes de extração literal, tratamento de imagens/tabelas/quizzes/diálogos para áudio e modo unificação |
| `prompts/` | Sistema modular de prompts (`template_base.txt` + `programas.json` para os 9 programas PT + `dinamicas.json` para roleta PT/EN), prompt EN (*The Out of Order Dispatch*), Vídeo Curto vertical, Legenda de Reels, Título/Descrição Spotify PT/EN e `MANUAL_EDITORIAL.md` |

## 📁 Estrutura

```
orquestrador.py            # ponto de entrada da CLI (--status, --so-rss, --renderizar-prompts, --desfazer, -v...)
config.json                # mapeamentos, aliases de placares, entidades guarda-chuva, modelos/ligas/feeds
espelho_magico/
├── config.py              # caminhos absolutos e variáveis de ambiente
├── log.py                 # console limpo (Rich), modo --verbose e log rotativo completo
├── gmail_client.py        # autenticação OAuth, busca resiliente e parsing MIME
├── drive_client.py        # upload e atualização sem duplicatas no Drive (retorna file ID)
├── html_cleaner.py        # pré-limpeza HTML → Markdown e filtro de créditos
├── llm.py                 # rotação de chaves, circuit breaker, timeout curto e fallbacks
├── futebol.py             # placares ESPN com validação e controle de datas
├── deduplicacao.py        # remoção de notícias repetidas (URL + título/data-hora)
├── consolidacao.py        # datas, sanitização, TTS, curadoria, consolidação ### e reconciliação de conflitos
├── prompt_renderer.py     # renderização modular e validação estrita de prompts por programa
├── telemetry.py           # telemetria JSONL (metricas_execucao.jsonl) e painel --metricas
├── web_sources.py         # agrupamento, controle_fontes, auto-sync, --desfazer e web/RSS paralelo
├── ui.py                  # painéis Rich, resumo com NotebookLM/Drive, --status, --auditar e som
├── pipeline.py            # orquestração, cache de partes (.cache_partes), pastas temporárias e publicação
├── validacao.py           # dupla verificação, pré-auditoria QA, ordem padrão e adaptação para podcast
└── prompts/               # templates de prompts para extração e consolidação com Gemini
docs/                      # base de conhecimento do orquestrador (BASE_CONHECIMENTO_ORQUESTRADOR.md)
prompts/                   # template_base.txt, programas.json, dinamicas.json, prompt EN, vídeo curto, Reels, Spotify e Manual Editorial
scripts/                   # utilitários avulsos de diagnóstico (chaves Gemini, cota 429 e placares ESPN)
tests/                     # suíte completa de testes unitários (pytest)
```

## 🧪 Testes

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

## 🛠️ Utilitários

* `python scripts/validar_chaves.py`: verifica o status e cota das chaves Gemini configuradas no `.env`.
* `python scripts/monitora_cota.py`: monitora e avisa com som quando uma cota 429 for restabelecida.
* `python scripts/teste_futebol.py`: testa e exibe os placares esportivos de ontem via API da ESPN.
