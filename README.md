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
   - Chamadas auxiliares leves (geração de enquete e auditoria estrutural) usam timeout curto (`GEMINI_TIMEOUT_AUX=35s`) para falhar/trocar rápido sem travar o grupo.
5. **Placares Esportivos**: No *Gol Contra*, injeta automaticamente os placares do dia anterior via API pública da ESPN logo abaixo do cabeçalho `# Data`, filtrando por ligas de elite e clubes de destaque.
6. **Dupla Verificação, Curadoria Editorial & Pré-processador TTS**:
   - Valida 11 regras pós-extração com exibição compacta no terminal quando tudo passa (`✔`/`🔧`) e tabela detalhada automaticamente em avisos/falhas ou com `--verbose`;
   - Normaliza marcas (`Disney Plus`, `Paramount Plus`, `MGM Plus`), traduz tickers B3 (`YDUQ3` → `Yduqs`), expande siglas opacas (`NYFCC`, `IFIX`, `RSI`), traduz cabeçalhos ingleses de newsletters PT, remove stubs órfãos, duplas introduções e teasers link-bait (PT e EN), realoca `Em alta`/`Em baixa` e deduplica `Fechamento de Mercado`;
   - Consolida pautas e franquias do mesmo assunto respeitando promoções da Revisão Estrutural, condensa listas gigantes mensais de catálogo de streaming (eliminando listas de 65 títulos), converte tags de `Voz dos Ouvintes` em prefixos inequívocos com cálculo automático de `Imparcial` e exibe no resumo final o **Cluster + modo Padrão** de cada programa (`Cluster 1/2/3/EN`, alertando `⚠ Padrão (mega)` acima de 30 KB).
7. **Publicação, Copys Automáticas & Telemetria**: Salva o `.md` em `resultados_markdown/`, gera automaticamente copys prontas (Título/Descrição Spotify + Legenda Reels) em `copys_prontas/` (individual + compilado diário `Copys_AAAA-MM-DD.md`), grava telemetria em `metricas_execucao.jsonl`, envia/atualiza no Google Drive, marca e-mails como lidos e emite aviso sonoro discreto (`--sem-som`).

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
   python orquestrador.py --so-copy             # gera copys prontas (Spotify + Reels) em copys_prontas/ sob demanda
   python orquestrador.py --so-rss              # roda apenas os 3 programas via RSS (ignora trava das 16:50)
   python orquestrador.py --desfazer "Boletim"  # reverte último registro de controle_fontes.json para reextrair
   python orquestrador.py --sem-copy            # pula a geração automática de copys nesta execução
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
| `.env` | Chaves de API (`GEMINI_API_KEY`, `ALT_*`, `PERPLEXITY_API_KEY`), `IA_PADRAO`, timeouts (`GEMINI_TIMEOUT`, `GEMINI_TIMEOUT_AUX`), circuit breaker (`COOLDOWN_429_SEG`, `COOLDOWN_503_SEG`), retentativas (`MAX_RODADAS`, `BACKOFF_*`, `PAUSA_ANTES_DOWNGRADE`), segunda passagem (`DUPLA_PASSAGEM_REVISAO`), tamanho máximo por chamada (`MAX_CHARS_POR_CHAMADA`), verificação web (`VERIFICAR_FONTES_WEB`), workers paralelos (`MAX_WORKERS`), som (`NOTIFICAR_SOM`), IDs de pasta do Drive, label do Gmail |
| `espelho_magico/prompts/` | Diretrizes de extração literal, tratamento de imagens/tabelas/quizzes para áudio e modo unificação |
| `prompts_notebooklm/` | Prompts universais prontos para copiar e colar no Google NotebookLM (Áudio PT/EN, Vídeo Curto vertical, Legenda de Reels e Título/Descrição Spotify PT/EN) |

## 📁 Estrutura

```
orquestrador.py            # ponto de entrada da CLI (--status, --so-rss, --desfazer, -v...)
config.json                # mapeamentos e configurações de modelos/ligas/feeds
espelho_magico/
├── config.py              # caminhos absolutos e variáveis de ambiente
├── log.py                 # console limpo (Rich), modo --verbose e log rotativo completo
├── gmail_client.py        # autenticação OAuth, busca resiliente e parsing MIME
├── drive_client.py        # upload e atualização sem duplicatas no Drive (retorna file ID)
├── html_cleaner.py        # pré-limpeza HTML → Markdown e filtro de créditos
├── llm.py                 # rotação de chaves, circuit breaker, timeout curto e fallbacks
├── futebol.py             # placares ESPN com validação e controle de datas
├── deduplicacao.py        # remoção de notícias repetidas (URL + título/data-hora)
├── rss_client.py          # coletor RSS nativo com paginação e janela horária
├── consolidacao.py        # datas, sanitização, TTS, curadoria de catálogos/pares e consolidação ###
├── copy_generator.py      # gerador automático de copys Spotify + Reels em copys_prontas/
├── telemetry.py           # telemetria JSONL (metricas_execucao.jsonl) e painel --metricas
├── web_sources.py         # agrupamento, controle_fontes, auto-sync, --desfazer e web/RSS paralelo
├── ui.py                  # painéis Rich, resumo com NotebookLM/Drive/Copy, --status, --auditar e som
├── pipeline.py            # orquestração, cache de partes (.cache_partes) e publicação
├── validacao.py           # dupla verificação das 11 regras, pré-auditoria QA e adaptação para podcast
└── prompts/               # templates de prompts para o Gemini
prompts_notebooklm/        # prompts por cluster editorial, universal, vídeo curto, Reels, Spotify e Manual Editorial
tests/                     # suíte completa de testes unitários (pytest)
```

## 🧪 Testes

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

## 🛠️ Utilitários

* `python validar_chaves.py`: verifica o status e cota das chaves Gemini configuradas no `.env`.
* `python monitora_cota.py`: monitora e avisa com som quando uma cota 429 for restabelecida.
* `python teste_futebol.py`: testa e exibe os placares esportivos de ontem via API da ESPN.
