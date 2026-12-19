"""Testes offline abrangentes das melhorias v4.6 na Central do Caos (7 frentes)."""
import datetime
import json
from pathlib import Path
import sqlite3
import sys

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import orquestrador
from espelho_magico import config
from espelho_magico.consolidacao import (
    aplicar_cabecalho_edicao,
    deduplicar_giros_contra_manchetes,
    escapar_cifroes_moeda_markdown,
    normalizar_e_deduplicar_giro,
    normalizar_tts,
    remover_itens_fora_de_escopo,
    remover_subsecoes_h3_vazias_ou_duplicadas,
    sanitizar_markdown_final,
    validar_e_corrigir_datas_calendario,
)
from espelho_magico.grounding import (
    aplicar_vinculos_entidades,
    extrair_entidades_ambiguas,
    inserir_ancora_vinculos_topo,
)
from espelho_magico.memoria_editorial import (
    SCORE_MINIMO_CALLBACK,
    deduplicar_contra_ultimos_episodios,
    formatar_callback_memoria,
    indexar_markdown_memoria,
    injetar_callbacks_memoria_detalhado,
)
from espelho_magico.pipeline import Opcoes, Pipeline
from espelho_magico.prompt_renderer import (
    carregar_config_programas,
    listar_combinacoes_dinamicas,
    renderizar_prompt_programa,
)
from espelho_magico.validacao import auditar_markdown_qa, sanitizar_markdown_estrutural, validar_roteiro_md
from espelho_magico.web_sources import (
    agrupar_emails,
    eh_fora_de_escopo_programa,
    eh_lixo_seo_rss,
    eh_peak_weekend_reader,
)


class _ExtratorDummy:
    def extrair(self, *_a, **_kw):
        return ""


def test_area1_dispatch_sabado_e_peak_weekend_reader_configuravel(tmp_path):
    assert "sab" in config.GRADE_PROGRAMAS["The Out of Order Dispatch"]["dias_semana"]

    email_wr = {
        "id": None,
        "assunto": "📈 The Peak Weekend Reader",
        "remetente": "daily@newsletter.readthepeak.com",
        "data": "Sat, 12 Dec 2026 08:00:00 -0300",
        "conteudo_html": "<h1>Weekend Reader</h1><p>Canada business brief.</p>",
        "eh_html": True,
    }
    email_wr_sem_rem = {
        "id": None,
        "assunto": "📈 The Peak Weekend Reader",
        "remetente": "desconhecido@exemplo.com",
        "data": "Sat, 12 Dec 2026 08:00:00 -0300",
        "conteudo_html": "<p>Test</p>",
        "eh_html": True,
    }
    assert eh_peak_weekend_reader(email_wr) is True
    assert eh_peak_weekend_reader(email_wr_sem_rem) is True
    assert list(agrupar_emails([email_wr], config.MAPEAMENTO_PREFIXOS).keys()) == ["peak"]
    assert list(agrupar_emails([email_wr_sem_rem], config.MAPEAMENTO_PREFIXOS).keys()) == ["peak"]

    agora_sab = datetime.datetime(2026, 12, 12, 9, 30)
    pipe_ok = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True, weekend_reader="sim"),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe_ok.pasta_saida = tmp_path / "out1"
    pipe_ok.pasta_historico = tmp_path / "hist1"
    pipe_ok.pasta_saida.mkdir()
    pipe_ok.pasta_historico.mkdir()
    pipe_ok._agora_ref = agora_sab
    pipe_ok._hoje_ref = agora_sab.date()
    grupos_ok = pipe_ok.preparar_grupos([dict(email_wr)])
    assert [g.titulo_base for g in grupos_ok] == ["The Out of Order Dispatch"]

    pipe_nao = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True, weekend_reader="nao"),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe_nao.pasta_saida = tmp_path / "out2"
    pipe_nao.pasta_historico = tmp_path / "hist2"
    pipe_nao.pasta_saida.mkdir()
    pipe_nao.pasta_historico.mkdir()
    pipe_nao._agora_ref = agora_sab
    pipe_nao._hoje_ref = agora_sab.date()
    grupos_nao = pipe_nao.preparar_grupos([dict(email_wr)])
    assert grupos_nao == []
    assert any(
        t == "The Out of Order Dispatch" and "Weekend Reader" in m
        for t, m in pipe_nao.ignorados_grade
    )

    args = orquestrador.parse_args(["--weekend-reader", "nao"])
    assert args.weekend_reader == "nao"


def test_area2_blindagem_escopo_antigames_e_esportes():
    # Anti-games em Hackeando o Problema
    assert eh_fora_de_escopo_programa(
        "Vencedores do The Game Awards 2026 e GOTY",
        programa="Hackeando o Problema",
    )[0] is True
    assert eh_fora_de_escopo_programa(
        "Rockstar revela novidades de GTA 6 e remake de KOTOR pela Saber Interactive",
        programa="Hackeando o Problema",
    )[0] is True
    assert eh_fora_de_escopo_programa(
        "Vulnerabilidade crítica CVE-2026-9999 afeta jogadores de GTA 6 com malware",
        programa="Hackeando o Problema",
    )[0] is False

    # Anti-games em Pipoca Vencida (bloqueia pauta de jogo puro, mantém adaptação audiovisual)
    assert eh_fora_de_escopo_programa(
        "Crystal Dynamics e Saber Interactive atualizam remake de jogo KOTOR e The Witcher",
        programa="Pipoca Vencida",
    )[0] is True
    assert eh_fora_de_escopo_programa(
        "TGA 2026 premia jogos do ano no The Game Awards",
        programa="Pipoca Vencida",
    )[0] is True
    assert eh_fora_de_escopo_programa(
        "Série de The Witcher na Netflix confirma nova temporada e elenco",
        programa="Pipoca Vencida",
    )[0] is False
    assert eh_lixo_seo_rss(
        "https://exemplo.com/kotor-tga",
        "KOTOR ganha novidades no TGA",
        programa="Pipoca Vencida",
    ) is True

    # Filtro esportivo estrito no Gol Contra
    assert eh_fora_de_escopo_programa(
        "Associação de Alzheimer divulga campanha nacional",
        programa="Gol Contra",
    )[0] is True
    assert eh_fora_de_escopo_programa(
        "Lula e FHC debatem reforma tributária no Senado Federal",
        programa="Gol Contra",
    )[0] is True
    assert eh_fora_de_escopo_programa(
        "Palmeiras e Flamengo decidem título do Brasileirão no Maracanã",
        programa="Gol Contra",
    )[0] is False

    # Pós-processamento remove seção/bullet fora de escopo mantendo matéria legítima
    md_gc = (
        "# 12 de dezembro de 2026\n\n"
        "## Palmeiras vence clássico no Brasileirão\n\n"
        "Vitória sólida garante vantagem na tabela.\n\n"
        "## Associação de Alzheimer lança boletim de saúde\n\n"
        "A entidade divulgou novos cuidados para idosos.\n\n"
        "## Giro Rápido\n\n"
        "- Lula e FHC participaram de seminário sobre política nacional.\n"
        "- Corinthians acerta contratação de atacante argentino para a Libertadores.\n"
    )
    limpo_gc, rem_gc = remover_itens_fora_de_escopo(md_gc, programa="Gol Contra")
    assert "Palmeiras vence clássico" in limpo_gc
    assert "Corinthians acerta contratação" in limpo_gc
    assert "Associação de Alzheimer" not in limpo_gc
    assert "Lula e FHC" not in limpo_gc
    assert len(rem_gc) == 2


def test_area3_dedup_giro_h3_horarios_e_ultimos_dois_episodios(tmp_path):
    # 1) Padronização '- ' vs '* ', deduplicação contra ##/### (Ajuste Fiscal, Netflix/Copa, IIS2Bleed, Big Walk),
    # remoção de ### vazio/duplicado e de marcação solta de horário de redação
    md_baguncado = (
        "# 12 de dezembro de 2026\n\n"
        "## Falha crítica IIS2Bleed afeta servidores\n\n"
        "Pesquisadores detalharam a brecha IIS2Bleed (atualizações das 18h50) no servidor.\n\n"
        "### Correção emergencial\n\n"
        "A Microsoft liberou patch emergencial para conter o problema.\n\n"
        "### Correção emergencial\n\n"
        "A Microsoft liberou patch emergencial para conter o problema ainda hoje.\n\n"
        "### Subtópico fantasma\n\n"
        "## Planos econômicos do governo\n\n"
        "### Ajuste Fiscal avança no Congresso\n\n"
        "Equipe detalha corte de gastos no Ajuste Fiscal.\n\n"
        "## Netflix anuncia direitos da Copa do Mundo\n\n"
        "Acordo inclui jogos da Copa em 2027.\n\n"
        "## Giro Rápido\n\n"
        "- Ajuste Fiscal prevê novo corte de despesas no Congresso.\n"
        "* Netflix transmite jogos da Copa após acordo inédito.\n"
        "- Falha IIS2Bleed expõe servidores web corporativos.\n"
        "* Novo sistema operacional recebe atualização mensal.\n"
        "- Novo sistema operacional recebe atualização mensal.\n"
    )
    norm_g, st_g = normalizar_e_deduplicar_giro(md_baguncado)
    assert st_g["bullets_padronizados"] == 2
    assert st_g["duplicados_removidos"] >= 1
    assert "\n* " not in norm_g

    dedup = sanitizar_markdown_final(md_baguncado, consolidar=True, idioma="pt")
    assert "atualizações das 18h50" not in dedup
    assert "Subtópico fantasma" not in dedup
    assert dedup.count("### Correção emergencial") == 1
    assert "Ajuste Fiscal prevê novo corte" not in dedup
    assert "Netflix transmite jogos da Copa" not in dedup
    assert "Falha IIS2Bleed expõe" not in dedup
    assert dedup.count("Novo sistema operacional recebe atualização mensal") == 1

    # 2) Deduplicação contra últimos 2 episódios do mesmo programa (ex.: KOTOR/Lost Order no mesmo dia)
    db = tmp_path / "mem_ep.db"
    indexar_markdown_memoria(
        "# Controle Quebrado #302 — sábado, 12 de dezembro de 2026\n\n"
        "## Star Wars KOTOR Remake e Lost Order movimentam o evento\n\n"
        "A Saber Interactive confirmou novidades para Star Wars KOTOR Remake e o projeto Lost Order em 2027.\n",
        nome_arquivo="Controle Quebrado #302.md",
        programa="Controle Quebrado",
        edicao=302,
        data_iso="2026-12-12",
        caminho_db=db,
    )
    md_mesmo_dia_tarde = (
        "# Controle Quebrado #303 — sábado, 12 de dezembro de 2026\n\n"
        "## Star Wars KOTOR Remake e Lost Order voltam aos holofotes\n\n"
        "A Saber Interactive comentou o desenvolvimento de Star Wars KOTOR Remake e Lost Order previstos para 2027.\n\n"
        "## Resident Evil ganha novo modo cooperativo\n\n"
        "A Capcom anunciou modo cooperativo gratuito para até quatro jogadores em março.\n"
    )
    dedup_ep, info_ep = deduplicar_contra_ultimos_episodios(
        md_mesmo_dia_tarde,
        programa="Controle Quebrado",
        edicao_atual=303,
        limite_episodios=2,
        caminho_db=db,
    )
    assert info_ep["removidos"]
    assert "KOTOR Remake" not in dedup_ep
    assert "## Resident Evil ganha novo modo cooperativo" in dedup_ep


def test_area4_vinculos_sem_partidos_e_validacao_calendario_datas():
    # 1) Grounding não lista partidos isolados (ex.: Partido Liberal) e preserva pessoa com cargo/partido
    md_pol = (
        "# Boletim Fora de Ordem #348 — sexta-feira, 11 de dezembro de 2026\n\n"
        "## Senado vota projeto\n\n"
        "O Partido Liberal (PL) articulou votos enquanto o presidente do Senado, Davi Alcolumbre, abriu a sessão.\n"
    )
    cands = extrair_entidades_ambiguas(md_pol, perfil="politica_macro")
    nomes_cands = [c["nome"] for c in cands]
    assert "Partido Liberal" not in nomes_cands
    assert "Davi Alcolumbre" in nomes_cands

    out_app, _ = aplicar_vinculos_entidades(
        md_pol,
        [
            {"nome": "Partido Liberal", "vinculo": "Partido político", "confianca": "alta"},
            {"nome": "Davi Alcolumbre", "vinculo": "Senador da República — União Brasil", "confianca": "alta"},
        ],
    )
    assert "Davi Alcolumbre (Senador da República — União Brasil)" in out_app
    assert "Partido Liberal (Partido político)" not in out_app

    anc = inserir_ancora_vinculos_topo(
        out_app,
        [
            ("Partido Liberal", "PL"),
            ("Davi Alcolumbre", "Senador da República — União Brasil"),
        ],
        data_referencia="11 de dezembro de 2026",
    )
    assert "Partido Liberal ·" not in anc
    assert "Davi Alcolumbre (Senador da República — União Brasil)" in anc

    # 2) Validação determinística de dia da semana vs. data real do calendário
    # 11/12/2026 é sexta-feira; 10/12/2026 é quinta-feira
    md_data_errada = (
        "# Boletim Fora de Ordem #348 — quinta-feira, 11 de dezembro de 2026\n\n"
        "## Congresso\n\n"
        "A votação ficou para quinta-feira, 11 de dezembro de 2026, após acordo fechado na quarta-feira, 10 de dezembro.\n"
    )
    corrigido, inc = validar_e_corrigir_datas_calendario(md_data_errada, idioma="pt", corrigir=True)
    assert len(inc) == 3
    assert "# Boletim Fora de Ordem #348 — sexta-feira, 11 de dezembro de 2026" in corrigido
    assert "ficou para sexta-feira, 11 de dezembro de 2026" in corrigido
    assert "fechado na quinta-feira, 10 de dezembro" in corrigido

    h1_fix = aplicar_cabecalho_edicao(
        "# Boletim Fora de Ordem #348 — quinta-feira, 11 de dezembro de 2026\n\nCorpo.",
        "Boletim Fora de Ordem #348.md",
        idioma="pt",
    )
    assert h1_fix.startswith("# Boletim Fora de Ordem #348 — sexta-feira, 11 de dezembro de 2026")


def test_area5_memoria_sanitiza_imagem_giro_rapido_e_threshold(tmp_path):
    assert SCORE_MINIMO_CALLBACK >= 4.5
    db = tmp_path / "mem_faxina.db"

    indexar_markdown_memoria(
        "# Controle Quebrado #300 — terça-feira, 8 de dezembro de 2026\n\n"
        "## Final Fantasy VII ganha atualização para PS5\n\n"
        "[Descrição da Imagem: Captura de tela promocional com personagens em Midgar.] "
        "A Square Enix lançou pacote gráfico de Final Fantasy VII para PS5 e Nintendo Switch.\n\n"
        "## Giro Rápido\n\n"
        "- Lost Order e outros jogos independentes ganham espaço na feira anual.\n",
        nome_arquivo="Controle Quebrado #300.md",
        caminho_db=db,
    )

    # Giro Rápido NÃO pode ser indexado em secoes_memoria
    with sqlite3.connect(str(db)) as conn:
        tits = [r[0] for r in conn.execute("SELECT titulo_secao FROM secoes_memoria").fetchall()]
        resumos = [r[0] for r in conn.execute("SELECT resumo_1_linha FROM secoes_memoria").fetchall()]
    assert "Giro Rápido" not in tits
    assert all("Descrição da Imagem" not in r for r in resumos)

    # Registro legado com marcador de imagem continua higienizado ao formatar callback
    cb_limpo = formatar_callback_memoria({
        "programa": "Controle Quebrado",
        "edicao": 300,
        "data_iso": "2026-12-08",
        "titulo_secao": "Final Fantasy VII",
        "resumo_1_linha": "[Descrição da Imagem: Tela azul] Novo trailer confirmado",
    })
    assert "Descrição da Imagem" not in cb_limpo
    assert "Novo trailer confirmado" in cb_limpo

    # Lost Order NÃO puxa Final Fantasy VII da memória
    md_lost = (
        "# Controle Quebrado #304 — sábado, 12 de dezembro de 2026\n\n"
        "## Lost Order revela gameplay inédito de RPG\n\n"
        "A Cygames apresentou Lost Order com lançamento previsto para PS5 e plataformas atuais.\n"
    )
    out_mem, info_mem = injetar_callbacks_memoria_detalhado(
        md_lost,
        programa="Controle Quebrado",
        edicao=304,
        caminho_db=db,
    )
    assert info_mem["injetados"] == []
    assert "Final Fantasy VII" not in out_mem


def test_area6_prompts_travas_tts_e_pipeline_budget():
    cfg = carregar_config_programas()
    combos_pt = listar_combinacoes_dinamicas("pt")
    combos_en = listar_combinacoes_dinamicas("en")

    for prog in [*cfg["programas"].keys(), *cfg["prompts_externos"].keys()]:
        combos = combos_en if prog in cfg["prompts_externos"] else combos_pt
        for _ids, textos in combos:
            txt = renderizar_prompt_programa(prog, dinamicas_forcadas=textos, persistir_dinamicas=False)
            assert len(txt) <= 4500, f"{prog} excedeu 4500 chars ({len(txt)})"
            assert "{" not in txt and "}" not in txt
            if prog == "The Out of Order Dispatch":
                assert "Stance lock:" in txt
                assert "4-point rule" in txt and "gap recorded" in txt and "our metric" in txt
            else:
                assert "Coerência no bloco:" in txt
                assert "nossa métrica" in txt and "pergunta literal" in txt and "diferença de X pontos" in txt

    # Normalização TTS: Lum@link, quad-curvas e backslashes sem tocar em emails/@handle/codigo
    bruto_tts = (
        "O novo aparelho da Lum@link traz tela quad-curvas, custa R\\$ 3.500 (contato@compasa.com.br, @centraldocaos.pod).\n"
        "`Lum@link quad-curvas R$ 10`"
    )
    norm_tts = normalizar_tts(bruto_tts, idioma="pt")
    assert "Lumalink" in norm_tts
    assert "quad curvas" in norm_tts
    assert "contato@compasa.com.br" in norm_tts
    assert "@centraldocaos.pod" in norm_tts
    assert "`Lum@link quad-curvas R$ 10`" in norm_tts

    esc = escapar_cifroes_moeda_markdown(norm_tts)
    assert r"R\$ 3.500" in esc
    assert "\\\\$" not in esc
    assert escapar_cifroes_moeda_markdown(r"Custa R\\$ 500 e R\ $ 200") == r"Custa R\$ 500 e R\$ 200"


def test_area7_validar_roteiro_md_e_pipeline_dry_run_offline(tmp_path):
    md_sujo = (
        "# Hackeando o Problema #230 — quinta-feira, 11 de dezembro de 2026\n\n"
        "## Falha crítica afeta roteadores domésticos\n\n"
        "> **Memória Central do Caos:** assunto já comentado no Boletim #340 (01/12/2026) — [Descrição da Imagem: print] Ataque atingiu empresas.\n\n"
        "A vulnerabilidade permite acesso remoto sem autenticação.\n\n"
        "### Detalhes técnicos\n\n"
        "## Rockstar mostra GTA 6 no TGA\n\n"
        "Novas imagens de GTA 6 foram exibidas no The Game Awards.\n\n"
        "## Giro Rápido\n\n"
        "- Roteadores domésticos falhos precisam de patch imediato.\n"
        "* Outro alerta de segurança envolve credenciais vazadas.\n"
        "* Outro alerta de segurança envolve credenciais vazadas.\n"
    )

    validado, qa = validar_roteiro_md(
        md_sujo,
        programa="Hackeando o Problema",
        nome="Hackeando o Problema #230",
        idioma="pt",
        auto_corrigir=True,
    )
    assert "sexta-feira, 11 de dezembro de 2026" in validado
    assert "### Detalhes técnicos" not in validado
    assert "Rockstar mostra GTA 6" not in validado
    assert "[Descrição da Imagem:" not in validado
    assert "\n* " not in validado
    assert validado.count("Outro alerta de segurança envolve credenciais vazadas") == 1
    assert len(qa["correcoes_aplicadas"]) >= 3
    assert all(a["codigo"] not in ("h3_vazio", "data_dia_semana_inconsistente", "descricao_imagem_memoria", "termo_fora_de_escopo") for a in qa["alertas"])

    # Sanitizar estrutural também limpa ### vazios sem chamar LLM
    assert "### Vazio" not in sanitizar_markdown_estrutural("# H1\n\n## Titulo\n\nTexto.\n\n### Vazio\n")

    # Teste ponta a ponta do Pipeline em dry-run totalmente offline em tmp_path
    class ExtratorSimulado:
        def extrair(self, *_a, **_kw):
            return (
                "# 11 de dezembro de 2026\n\n"
                "## Golpe usa marca Lum@link e telas quad-curvas\n\n"
                "O esquema cobra R$ 1.200 em falsas cobranças por SMS na sexta-feira, 11 de dezembro de 2026.\n\n"
                "## Giro Rápido\n\n"
                "* Crystal Dynamics revela trailer de jogo no The Game Awards.\n"
                "- Patch corrige brecha grave em servidores Linux (atualizações das 18h50).\n"
            )

    pipe = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, sem_som=True, sem_memoria=True),
        ExtratorSimulado(),
        None,
        None,
    )
    pipe.pasta_saida = tmp_path / "dry"
    pipe.pasta_historico = tmp_path / "hist"
    pipe.pasta_prompts_temp = tmp_path / "prompts_tmp"
    pipe.pasta_saida.mkdir()
    pipe.pasta_historico.mkdir()

    from espelho_magico.pipeline import ConfigGrupo

    cfg = ConfigGrupo(
        chave="notícias de segurança",
        emails=[{
            "id": None,
            "assunto": "notícias de segurança (11/12/2026)",
            "remetente": "notícias de segurança",
            "data": "Fri, 11 Dec 2026 17:00:00 -0300",
            "conteudo_html": "<p>Golpe usa marca Lum@link por R$ 1.200.</p><p>Patch corrige Linux.</p>",
            "eh_html": True,
        }],
        titulo_base="Hackeando o Problema",
        nome_final="Hackeando o Problema #231.md",
    )
    res = pipe.executar([cfg])
    assert res[0].status == "dry"
    md_final = (pipe.pasta_saida / "Hackeando o Problema #231.md").read_text(encoding="utf-8")
    assert "Lumalink" in md_final
    assert "quad curvas" in md_final
    assert r"R\$ 1.200" in md_final
    assert "Crystal Dynamics" not in md_final
    assert "atualizações das 18h50" not in md_final
    assert "Patch corrige brecha grave em servidores Linux" in md_final


def test_triagem_editorial_dois_niveis_parametrizavel_e_log_estruturado(caplog):
    import logging
    from email.utils import format_datetime
    from espelho_magico.consolidacao import limitar_itens_giro_markdown
    from espelho_magico.rss_client import coletar_feed_rss
    from espelho_magico.web_sources import triar_noticias_dois_niveis

    cfg_gol = config.obter_config_triagem("Gol Contra")
    assert cfg_gol["max_destaques"] == 4
    assert cfg_gol["max_giro_items"] == 12
    assert cfg_gol["paragrafos_destaque"] == "2-3"

    cfg_padrao = config.obter_config_triagem("Hackeando o Problema")
    assert cfg_padrao["max_destaques"] == 5
    assert cfg_padrao["max_giro_items"] == 10

    itens = [
        {"titulo": "Guia de compra: melhores chuteiras de 2026", "url": "https://ex.com/guia-chuteiras", "resumo": "Compre agora em oferta."},
        {"titulo": "Associação de Alzheimer faz campanha com Lula e FHC", "url": "https://ex.com/saude-politica", "resumo": "Ação fora de esportes."},
        {"titulo": "Flamengo vence Palmeiras por 2 x 1 no Brasileirão com gol aos 44", "url": "https://ex.com/fla-pal", "resumo": "Público de 65 mil no Maracanã pela Série A."},
        {"titulo": "Flamengo vence Palmeiras por 2 x 1 no Brasileirão com gol aos 44", "url": "https://ex.com/fla-pal-dup", "resumo": "Cópia idêntica de URL duplicada."},
        {"titulo": "Corinthians fecha contratação de atacante argentino para Libertadores", "url": "https://ex.com/corinthians", "resumo": "Contrato de três temporadas divulgado hoje."},
        {"titulo": "Real Madrid avança na Champions League após vitória sobre Bayern", "url": "https://ex.com/real-bayern", "resumo": "Placar agregado de 4 x 2 nas quartas."},
        {"titulo": "Seleção Brasileira convoca zagueiro do Botafogo para amistosos", "url": "https://ex.com/selecao", "resumo": "Lista sai na sexta-feira na CBF."},
        {"titulo": "Grêmio renova contrato com lateral esquerdo por duas temporadas", "url": "https://ex.com/gremio", "resumo": "Acordo anunciado no CT."},
        {"titulo": "Bahia acerta empréstimo de meia uruguaio até dezembro", "url": "https://ex.com/bahia", "resumo": "Jogador já treina em Salvador."},
        {"titulo": "Fortaleza amplia estádio para receber público recorde na Sul-Americana", "url": "https://ex.com/fortaleza", "resumo": "Obras terminam no próximo mês."},
        {"titulo": "Atlético-MG define lista de relacionados para clássico estadual", "url": "https://ex.com/galo", "resumo": "Treinador confirma retorno de volante."},
        {"titulo": "Santos vence duelo da Série B com dois gols de falta", "url": "https://ex.com/santos", "resumo": "Equipe lidera o returno."},
    ]

    with caplog.at_level(logging.INFO, logger="espelho_magico"):
        triados, resumo = triar_noticias_dois_niveis(
            itens,
            titulo_base="Gol Contra",
            max_destaques=3,
            max_giro_items=4,
            max_giro_chars=180,
        )

    assert resumo["total_extraido"] == len(itens)
    assert resumo["descartados_ruido"] >= 1
    assert resumo["descartados_escopo"] >= 1
    assert resumo["descartados_duplicatas"] >= 1
    assert resumo["destaques"] == 3
    assert resumo["giro"] == 4
    assert len(triados) == 7
    destaques = [it for it in triados if it["prioridade"] == "DESTAQUE"]
    giros = [it for it in triados if it["prioridade"] == "GIRO_RAPIDO"]
    assert len(destaques) == 3
    assert len(giros) == 4
    assert all(len(it.get("resumo", "")) <= 180 for it in giros)
    assert not ({it["titulo"] for it in destaques} & {it["titulo"] for it in giros})

    msg_logs = "\n".join(r.getMessage() for r in caplog.records)
    assert "[Triagem 2 Níveis · Gol Contra]" in msg_logs
    assert "extraídos=" in msg_logs
    assert "descartados=" in msg_logs
    assert "destaques=3/3" in msg_logs
    assert "giro=4/4" in msg_logs

    # Integração com coletar_feed_rss + limitar_itens_giro_markdown + validar_roteiro_md
    pub_agora = format_datetime(datetime.datetime.now(datetime.timezone.utc))
    rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Esporte Teste</title>
  <item><title>Vasco derrota Fluminense no Maracanã</title><link>https://esporte.ex/vasco-flu</link><pubDate>{pub_agora}</pubDate><description>Vitória por 2 x 0 no clássico carioca.</description></item>
  <item><title>Cruzeiro anuncia reforço para o meio-campo</title><link>https://esporte.ex/cruzeiro</link><pubDate>{pub_agora}</pubDate><description>Volante assina até 2028.</description></item>
  <item><title>Internacional ganha fora de casa pelo Brasileirão</title><link>https://esporte.ex/inter</link><pubDate>{pub_agora}</pubDate><description>Resultado garante vaga no G-4.</description></item>
  <item><title>Melhores ofertas de TVs para assistir aos jogos</title><link>https://esporte.ex/ofertas-tv</link><pubDate>{pub_agora}</pubDate><description>Descontos hoje.</description></item>
</channel></rss>"""

    class _RespRSS:
        status_code = 200
        text = rss_xml
        content = rss_xml.encode("utf-8")
        headers = {}

        def raise_for_status(self):
            return None

    coletados = coletar_feed_rss(
        "tns sports",
        "Gol Contra",
        {
            "urls": ["https://esporte.ex/feed"],
            "janela_dias": 2,
            "max_destaques": 2,
            "max_giro_items": 1,
        },
        get=lambda *_a, **_kw: _RespRSS(),
    )
    assert len(coletados) == 1
    assert coletados[0]["origem"] == "rss"
    assert coletados[0]["triagem_resumo"]["destaques"] == 2
    assert coletados[0]["triagem_resumo"]["giro"] == 1
    assert "Melhores ofertas de TVs" not in coletados[0]["conteudo_html"]

    md_giro_grande = (
        "# 11 de dezembro de 2026\n\n"
        "## Flamengo vence Palmeiras no Maracanã\n\n"
        "O Flamengo derrotou o Palmeiras por 2 x 1 diante de 65 mil torcedores.\n\n"
        "Na segunda etapa, o time controlou o meio-campo e confirmou os três pontos.\n\n"
        "## Giro Rápido\n\n"
        "* Flamengo vence Palmeiras no Maracanã.\n"
        "- Nota A sobre transferência na Série A.\n"
        "- Nota B sobre renovação contratual.\n"
        "- Nota C sobre convocação da seleção.\n"
    )
    md_limitado, removidos = limitar_itens_giro_markdown(md_giro_grande, programa="Gol Contra", max_giro_items=2)
    assert removidos >= 1
    assert md_limitado.count("\n- ") <= 2
    md_validado, _qa = validar_roteiro_md(md_limitado, programa="Gol Contra")
    assert "## Flamengo vence Palmeiras no Maracanã" in md_validado
    assert md_validado.count("\n* ") == 0

    temas_14 = [
        "- Botafogo vence clássico carioca no Brasileirão.",
        "- Corinthians contrata meia argentino para a Libertadores.",
        "- Real Madrid elimina Bayern na Champions League.",
        "- Bahia empresta atacante uruguaio até dezembro.",
        "- Fortaleza conclui reforma do gramado no Castelão.",
        "- Santos goleia adversário fora na Série B.",
        "- Cruzeiro anuncia técnico português nesta quinta.",
        "- Grêmio renova vínculo com zagueiro titular.",
        "- Internacional vende lateral para clube espanhol.",
        "- Vasco define escalação com três volantes.",
        "- Fluminense fecha patrocínio máster recorde.",
        "- Atlético-MG inaugura setor popular no estádio.",
        "- Arsenal empata dérbi londrino na Premier League.",
        "- Seleção feminina convoca jogadoras para amistosos.",
    ]
    bullets_14 = "\n".join(temas_14)
    md_14 = (
        "# 11 de dezembro de 2026\n\n"
        "## Flamengo vence Palmeiras no Maracanã\n\n"
        "O Flamengo derrotou o Palmeiras por 2 x 1 diante de 65 mil torcedores.\n\n"
        f"## Giro Rápido\n\n{bullets_14}\n"
    )
    md_12, qa_12 = validar_roteiro_md(md_14, programa="Gol Contra")
    assert md_12.count("\n- ") == 12
    assert any("teto_giro_removidos=2" in c for c in qa_12["correcoes_aplicadas"])


def test_gol_contra_independente_no_turno_tarde_com_e_sem_email(tmp_path, monkeypatch, caplog):
    import logging
    from email.utils import format_datetime
    from espelho_magico import futebol
    from espelho_magico.web_sources import buscar_edicoes_faltantes_na_web

    pub_agora = format_datetime(datetime.datetime.now(datetime.timezone.utc))
    rss_trivela = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Trivela</title>
  <item><title>Botafogo vence clássico no Brasileirão e assume liderança</title><link>https://trivela.test/botafogo</link><pubDate>{pub_agora}</pubDate><description>Vitória por 3 x 1 no Nilton Santos garante liderança isolada.</description></item>
  <item><title>Associação de Alzheimer divulga nota com Lula e FHC</title><link>https://trivela.test/nota-politica</link><pubDate>{pub_agora}</pubDate><description>Comunicado institucional fora de esportes.</description></item>
  <item><title>São Paulo encaminha venda de atacante para clube inglês</title><link>https://trivela.test/sao-paulo</link><pubDate>{pub_agora}</pubDate><description>Negociação gira em torno de 18 milhões de euros.</description></item>
</channel></rss>"""

    class _Resp:
        def __init__(self, xml_txt):
            self.status_code = 200
            self.text = xml_txt
            self.content = xml_txt.encode("utf-8")
            self.headers = {}

        def raise_for_status(self):
            return None

    class _ExtratorGolDummy:
        def extrair(self, conteudo, _prompt, **_kw):
            titulo_pauta = "Botafogo vence clássico e lidera" if "Botafogo" in conteudo else "Rodada do Futebol"
            return (
                "# Edição Esportiva\n\n"
                f"## {titulo_pauta}\n\n"
                "O Botafogo venceu por 3 x 1 no Nilton Santos e assumiu a liderança do campeonato.\n\n"
                "## Giro Rápido\n\n"
                "- São Paulo encaminha venda de atacante por 18 milhões de euros.\n"
                "- Nota institucional sobre Associação de Alzheimer com Lula e FHC.\n"
            )

    monkeypatch.setattr(
        futebol,
        "coletar_resultados",
        lambda *_a, **_kw: ("## RESULTADOS RECENTES\n### Brasileirão\n- Botafogo 3 x 1 Fluminense\n", []),
    )

    fontes_gol = {
        "tns sports": {
            "tipo": "thenews",
            "arquivo_url": "https://thenews.com.br/newsletter/sports",
            "rss_urls": ["https://trivela.test/feed/"],
            "max_paginas": 1,
            "janela_dias": 2,
        }
    }
    mapa_gol = {"tns sports": "Gol Contra"}

    # Cenário 1: Sábado à tarde SEM e-mail tns sports -> gera normalmente via somente RSS/ESPN
    itens_sem_email = buscar_edicoes_faltantes_na_web(
        emails_atuais=[],
        pasta_resultados=tmp_path / "hist1",
        fontes_web=fontes_gol,
        mapeamento=mapa_gol,
        get=lambda url, **_kw: _Resp(rss_trivela if "trivela" in url else "<html></html>"),
        caminho_controle_fontes=tmp_path / "cf1.json",
        agora=datetime.datetime(2026, 12, 12, 16, 0),
    )
    assert len(itens_sem_email) == 1
    assert itens_sem_email[0]["origem"] == "rss"
    assert "Associação de Alzheimer" not in itens_sem_email[0]["conteudo_html"]

    pipe_sab = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, sem_som=True, sem_memoria=True, respeitar_grade=True, turno="tarde"),
        _ExtratorGolDummy(),
        None,
        None,
    )
    pipe_sab.pasta_saida = tmp_path / "dry_sab"
    pipe_sab.pasta_historico = tmp_path / "hist1"
    pipe_sab.pasta_prompts_temp = tmp_path / "prompts1"
    pipe_sab.pasta_saida.mkdir()
    pipe_sab.pasta_historico.mkdir()
    pipe_sab._agora_ref = datetime.datetime(2026, 12, 12, 16, 0)  # sábado 16h00
    pipe_sab._hoje_ref = pipe_sab._agora_ref.date()

    with caplog.at_level(logging.INFO, logger="espelho_magico"):
        cfgs_sab = pipe_sab.preparar_grupos(itens_sem_email)
    assert len(cfgs_sab) == 1
    assert cfgs_sab[0].titulo_base == "Gol Contra"
    assert cfgs_sab[0].origem_montagem == "somente RSS/ESPN (sem email tns sports)"
    assert any("Origem da montagem: somente RSS/ESPN (sem email tns sports)" in r.getMessage() for r in caplog.records)

    res_sab = pipe_sab.executar(cfgs_sab)
    assert res_sab[0].status == "dry"
    md_sab = (pipe_sab.pasta_saida / cfgs_sab[0].nome_final).read_text(encoding="utf-8")
    assert "Botafogo" in md_sab
    assert "Associação de Alzheimer" not in md_sab

    # Cenário 2: Sexta de manhã COM e-mail tns sports -> unifica email + RSS/ESPN automaticamente
    caplog.clear()
    email_tns = {
        "id": None,
        "assunto": "tns sports: rodada decisiva",
        "remetente": "the champs <thechamps@thenewscc.com.br>",
        "data": "Fri, 11 Dec 2026 07:00:00 -0300",
        "conteudo_html": "<p>Resumo matinal da Champions League e Copa do Brasil.</p>",
        "eh_html": True,
    }
    recuperados_com_email = buscar_edicoes_faltantes_na_web(
        emails_atuais=[dict(email_tns)],
        pasta_resultados=tmp_path / "hist2",
        fontes_web=fontes_gol,
        mapeamento=mapa_gol,
        get=lambda url, **_kw: _Resp(rss_trivela if "trivela" in url else "<html></html>"),
        caminho_controle_fontes=tmp_path / "cf2.json",
    )
    assert any(it.get("origem") == "rss" for it in recuperados_com_email)

    pipe_sex = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, sem_som=True, sem_memoria=True, respeitar_grade=True, turno="manha"),
        _ExtratorGolDummy(),
        None,
        None,
    )
    pipe_sex.pasta_saida = tmp_path / "dry_sex"
    pipe_sex.pasta_historico = tmp_path / "hist2"
    pipe_sex.pasta_prompts_temp = tmp_path / "prompts2"
    pipe_sex.pasta_saida.mkdir()
    pipe_sex.pasta_historico.mkdir()
    pipe_sex._agora_ref = datetime.datetime(2026, 12, 11, 9, 0)  # sexta 09h00 (turno manha)
    pipe_sex._hoje_ref = pipe_sex._agora_ref.date()

    with caplog.at_level(logging.INFO, logger="espelho_magico"):
        cfgs_sex = pipe_sex.preparar_grupos([dict(email_tns), *recuperados_com_email])
    assert len(cfgs_sex) == 1
    assert cfgs_sex[0].titulo_base == "Gol Contra"
    assert cfgs_sex[0].unificar is True
    assert cfgs_sex[0].origem_montagem == "email + RSS/ESPN"
    assert any("Origem da montagem: email + RSS/ESPN" in r.getMessage() for r in caplog.records)

    # Cenário 3: Domingo -> Gol Contra OFF (não entra na fila da tarde)
    pipe_dom = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, sem_som=True, sem_memoria=True, respeitar_grade=True, turno="tarde"),
        _ExtratorGolDummy(),
        None,
        None,
    )
    pipe_dom.pasta_saida = tmp_path / "dry_dom"
    pipe_dom.pasta_historico = tmp_path / "hist3"
    pipe_dom.pasta_saida.mkdir()
    pipe_dom.pasta_historico.mkdir()
    pipe_dom._agora_ref = datetime.datetime(2026, 12, 13, 16, 0)  # domingo 16h00
    pipe_dom._hoje_ref = pipe_dom._agora_ref.date()
    assert pipe_dom.preparar_grupos(itens_sem_email) == []


def test_v47_frente1_bloqueio_paises_agencias_e_protecao_parenteses_nao_vinculo(monkeypatch):
    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)
    monkeypatch.setattr(config, "GROUNDING_PRESERVAR_VINCULO_TEXTO", False)

    md_gol = (
        "# Gol Contra #221 — 12 de dezembro de 2026\n\n"
        "## Amistosos e Jogos\n\n"
        "Na agenda de seleções: Coreia do Norte (Neo Química Arena), El Salvador (Mané Garrincha), "
        "Filipinas (28/06) e Camarões (03/07). Além disso, Vitor Roque (Grêmio) marcou pelo Brasil.\n"
    )
    cands_esp = extrair_entidades_ambiguas(md_gol, perfil="esportes")
    nomes_esp = [c["nome"] for c in cands_esp]
    for proibido in ("Coreia do Norte", "El Salvador", "Filipinas", "Camarões"):
        assert proibido not in nomes_esp
    assert "Vitor Roque" in nomes_esp

    # Mesmo que um consultor problemático tente devolver falsos vínculos, aplicar_vinculos_entidades preserva tudo
    out_inj, det = aplicar_vinculos_entidades(
        md_gol,
        [
            {"nome": "Coreia do Norte", "vinculo": "Seleção", "confianca": "alta"},
            {"nome": "El Salvador", "vinculo": "CONCACAF", "confianca": "alta"},
            {"nome": "Filipinas", "vinculo": "AFC", "confianca": "alta"},
            {"nome": "Camarões", "vinculo": "CAF", "confianca": "alta"},
            {"nome": "Vitor Roque", "vinculo": "Palmeiras", "confianca": "alta"},
        ],
    )
    assert "Coreia do Norte (Neo Química Arena)" in out_inj
    assert "El Salvador (Mané Garrincha)" in out_inj
    assert "Filipinas (28/06)" in out_inj
    assert "Camarões (03/07)" in out_inj
    assert "Vitor Roque (Palmeiras)" in out_inj
    assert "Vitor Roque (Grêmio)" not in out_inj

    # Garante também proteção direta de parêntese de data/estádio mesmo para nome de atleta
    md_atleta_par = "# Gol Contra #221\n\n## Copa\n\nNeymar (28/06) e Neymar Jr (Neo Química Arena) jogam.\n"
    out_ap, det_ap = aplicar_vinculos_entidades(
        md_atleta_par,
        [
            {"nome": "Neymar Jr", "vinculo": "Santos", "confianca": "alta"},
            {"nome": "Neymar", "vinculo": "Santos", "confianca": "alta"},
        ],
    )
    assert "Neymar (28/06)" in out_ap
    assert "Neymar Jr (Neo Química Arena)" in out_ap
    assert len(det_ap["ignorados_parentese_protegido"]) == 2

    # Agência governamental / inteligência nunca entra como candidato pessoa
    md_csis = (
        "# The Out of Order Dispatch #94 — December 12, 2026\n\n"
        "## Security\n\n"
        "The Canadian Security Intelligence Service (CSIS) and CSIS warned Parliament today.\n"
    )
    assert extrair_entidades_ambiguas(md_csis, perfil="politica_macro") == []
    out_csis, _ = aplicar_vinculos_entidades(
        md_csis,
        [
            {"nome": "CSIS", "vinculo": "Agência do Canadá", "confianca": "alta"},
            {"nome": "Canadian Security Intelligence Service", "vinculo": "Agência de Inteligência do Canadá", "confianca": "alta"},
        ],
    )
    assert "Agência" not in out_csis
    assert "Canadian Security Intelligence Service (CSIS)" in out_csis


def test_v47_frente2_filtro_pubdate_rss_e_prompt_nativo_ingles():
    from types import SimpleNamespace
    from espelho_magico.agenda_gol import buscar_manchetes_confrontos_rss
    from espelho_magico.grounding import (
        buscar_manchetes_google_news_rss,
        consultar_vinculos_gemini_search,
    )

    xml_grounding = """<?xml version="1.0" encoding="UTF-8"?>
    <rss><channel>
      <item>
        <title>John Doe deixa o clube antigo em 2024 - Portal</title>
        <pubDate>Wed, 10 Jan 2024 12:00:00 +0000</pubDate>
      </item>
      <item>
        <title>John Doe assume cargo atual como Minister of Finance - Reuters</title>
        <pubDate>Wed, 10 Dec 2026 15:00:00 +0000</pubDate>
      </item>
    </rss></channel>""".replace("</rss></channel>", "</channel></rss>")

    manch = buscar_manchetes_google_news_rss(
        ["John Doe"],
        perfil="politica_macro",
        idioma="en",
        data_referencia="2026-12-12",
        max_dias=90,
        fetcher=lambda *_a, **_kw: SimpleNamespace(status_code=200, text=xml_grounding),
    )
    assert len(manch["John Doe"]) == 1
    assert manch["John Doe"][0].startswith("[2026-12-10] ")
    assert "2024" not in manch["John Doe"][0]

    chamadas = []

    class FakeModelsEN:
        def generate_content(self, model, contents, config):
            chamadas.append((model, contents[0], getattr(config, "system_instruction", "")))
            return SimpleNamespace(
                text=json.dumps({"entidades": [{"nome": "John Doe", "vinculo": "Minister of Finance", "confianca": "alta"}]})
            )

    itens, prov = consultar_vinculos_gemini_search(
        [{"nome": "John Doe", "trecho": "Finance Minister John Doe spoke."}],
        data_edicao="December 12, 2026",
        perfil="politica_macro",
        idioma="en",
        api_keys=["k-en"],
        modelos=["gemini-3.5-flash-lite"],
        client_factory=lambda _k: SimpleNamespace(models=FakeModelsEN()),
        rss_fetcher=lambda *_a, **_kw: SimpleNamespace(status_code=200, text=xml_grounding),
        retornar_meta=True,
    )
    assert itens == [{"nome": "John Doe", "vinculo": "Minister of Finance", "confianca": "alta"}]
    assert prov == "rss_gemini:gemini-3.5-flash-lite"
    assert len(chamadas) == 1
    _m, prompt_user, sys_inst = chamadas[0]
    assert "[2026-12-10] John Doe assume cargo atual" in prompt_user
    assert "2024" not in prompt_user
    assert "Respond strictly in English" in sys_inst
    assert "Você é um verificador" not in sys_inst
    assert "Senador da República" not in sys_inst

    # Filtro <pubDate> no agenda_gol descartando confronto antigo
    xml_agenda = """<?xml version="1.0" encoding="UTF-8"?>
    <rss><channel>
      <item>
        <title>Flamengo 1 x 0 Vasco em jogo antigo de 2024</title>
        <pubDate>Thu, 15 Feb 2024 22:00:00 +0000</pubDate>
      </item>
      <item>
        <title>Flamengo 3 x 1 Vasco pelo Brasileirao - GE</title>
        <pubDate>Thu, 10 Dec 2026 23:00:00 +0000</pubDate>
      </item>
    </channel></rss>"""
    manch_ag = buscar_manchetes_confrontos_rss(
        [{"mandante": "Flamengo", "visitante": "Vasco"}],
        data_agenda=datetime.date(2026, 12, 10),
        max_dias=7,
        fetcher=lambda *_a, **_kw: SimpleNamespace(status_code=200, text=xml_agenda),
    )
    assert len(manch_ag["Flamengo x Vasco"]) == 1
    assert manch_ag["Flamengo x Vasco"][0].startswith("[2026-12-10] ")
    assert "2024" not in manch_ag["Flamengo x Vasco"][0]


def test_v47_frente3_broker_gerenciador_gemini_e_cache_ttl(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from espelho_magico.agenda_gol import consultar_resultados_agenda_web
    from espelho_magico.grounding import enriquecer_vinculos_entidades_detalhado
    from espelho_magico.llm import GerenciadorGemini

    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)
    chamadas_broker = []

    class FakeModelsBroker:
        def generate_content(self, model, contents, config):
            chamadas_broker.append((model, contents[0]))
            return SimpleNamespace(
                text=json.dumps({"entidades": [{"nome": "Abel Ferreira", "vinculo": "Palmeiras", "confianca": "alta"}]})
            )

    broker = GerenciadorGemini(
        ["chave-1", "chave-2"],
        ["gemini-3-flash-preview", "gemini-3.5-flash-lite"],
        client_factory=lambda _k: SimpleNamespace(models=FakeModelsBroker()),
        caminho_cache_404=tmp_path / "c404.json",
    )

    rss_calls = 0

    def fake_rss_ent(nome, _url, _to):
        nonlocal rss_calls
        rss_calls += 1
        xml = f'<rss><channel><item><title>{nome} renova com Palmeiras</title><pubDate>Fri, 11 Dec 2026 12:00:00 +0000</pubDate></item></channel></rss>'
        return SimpleNamespace(status_code=200, text=xml)

    md_in = "# 12 de dezembro de 2026\n\n## Brasileirão\n\nO técnico Abel Ferreira elogiou o elenco.\n"
    cache_path = tmp_path / "cache_grounding.json"
    t0 = 1_800_000_000.0

    # 1ª execução: cache miss -> chama broker GerenciadorGemini e grava cache
    out1, info1 = enriquecer_vinculos_entidades_detalhado(
        md_in,
        programa="Gol Contra",
        data_referencia="12 de dezembro de 2026",
        gerenciador_gemini=broker,
        rss_fetcher=fake_rss_ent,
        caminho_cache=cache_path,
        ttl_cache_horas=48,
        agora_epoch=t0,
        ativo=True,
    )
    assert "Abel Ferreira (Palmeiras)" in out1
    assert info1["cache_hits"] == 0
    assert info1["cache_misses"] == 1
    assert info1["provedor_usado"].startswith("rss_gemini:")
    assert chamadas_broker[0][0] == "gemini-helium"  # v6.11: grounding_entidades.modelo não é mais filtrado por 'flash'
    assert rss_calls == 1
    assert cache_path.exists()

    # 2ª execução dentro do TTL: cache hit -> zero chamadas RSS/LLM
    out2, info2 = enriquecer_vinculos_entidades_detalhado(
        md_in,
        programa="Gol Contra",
        data_referencia="12 de dezembro de 2026",
        gerenciador_gemini=broker,
        rss_fetcher=fake_rss_ent,
        caminho_cache=cache_path,
        ttl_cache_horas=48,
        agora_epoch=t0 + 3600,
        ativo=True,
    )
    assert "Abel Ferreira (Palmeiras)" in out2
    assert info2["cache_hits"] == 1
    assert info2["cache_misses"] == 0
    assert info2["provedor_usado"] == "cache"
    assert len(chamadas_broker) == 1
    assert rss_calls == 1

    # 3ª execução após expirar TTL (49h): novo miss -> chama broker novamente
    out3, info3 = enriquecer_vinculos_entidades_detalhado(
        md_in,
        programa="Gol Contra",
        data_referencia="12 de dezembro de 2026",
        gerenciador_gemini=broker,
        rss_fetcher=fake_rss_ent,
        caminho_cache=cache_path,
        ttl_cache_horas=48,
        agora_epoch=t0 + (49 * 3600),
        ativo=True,
    )
    assert "Abel Ferreira (Palmeiras)" in out3
    assert info3["cache_hits"] == 0
    assert info3["cache_misses"] == 1
    assert len(chamadas_broker) == 2

    # Roteamento de agenda_gol pelo mesmo broker GerenciadorGemini
    chamadas_ag = []

    class FakeModelsAgenda:
        def generate_content(self, model, contents, config):
            chamadas_ag.append(model)
            return SimpleNamespace(
                text=json.dumps({
                    "resultados": [{"mandante": "Botafogo", "visitante": "Bahia", "placar": "2 x 0", "status": "encerrado", "confianca": "alta"}]
                })
            )

    broker_ag = GerenciadorGemini(
        ["k1"],
        ["gemini-3-flash-preview", "gemini-3.5-flash-lite"],
        client_factory=lambda _k: SimpleNamespace(models=FakeModelsAgenda()),
        caminho_cache_404=tmp_path / "c404_ag.json",
    )
    itens_ag, prov_ag = consultar_resultados_agenda_web(
        [{"competicao": "Brasileirão", "mandante": "Botafogo", "visitante": "Bahia"}],
        datetime.date(2026, 12, 11),
        gerenciador_gemini=broker_ag,
        rss_fetcher=lambda *_a, **_kw: SimpleNamespace(
            status_code=200,
            text='<rss><channel><item><title>Botafogo 2 x 0 Bahia</title><pubDate>Fri, 11 Dec 2026 23:00:00 +0000</pubDate></item></channel></rss>',
        ),
        retornar_meta=True,
    )
    assert len(itens_ag) == 1
    assert prov_ag == "rss_gemini:gemini-3.5-flash-lite"
    assert chamadas_ag == ["gemini-3.5-flash-lite"]


def test_v47_frente4_saude_poda_feeds_aposentados_e_zera_falso_alerta(tmp_path):
    from email.utils import format_datetime
    from espelho_magico.rss_client import coletar_feed_rss
    from espelho_magico.saude import carregar_saude, diagnosticar_saude, registrar_feed_rss

    arq_saude = tmp_path / "saude_teste.json"
    dt_antiga = datetime.datetime(2026, 12, 9, 15, 0, tzinfo=datetime.timezone.utc)
    dt_hoje = datetime.datetime(2026, 12, 13, 18, 0, tzinfo=datetime.timezone.utc)

    # Semeia exatamente o cenário real que causou o falso alerta: feeds antigos aposentados de 09/12
    registrar_feed_rss(
        "Controle Quebrado",
        "https://ovicio.com.br/category/games/feed/",
        sucesso=True,
        status_http=200,
        data_item_mais_recente="2026-12-09",
        caminho=arq_saude,
        agora=dt_antiga,
    )
    registrar_feed_rss(
        "Hackeando o Problema",
        "https://tecnoblog.net/tema/seguranca-e-privacidade/feed/",
        sucesso=True,
        status_http=200,
        data_item_mais_recente="2026-12-09",
        caminho=arq_saude,
        agora=dt_antiga,
    )
    registrar_feed_rss(
        "Hackeando o Problema",
        "https://www.bleepingcomputer.com/feed/",
        sucesso=False,
        status_http=403,
        erro="HTTP 403",
        caminho=arq_saude,
        agora=dt_antiga,
    )
    registrar_feed_rss(
        "Controle Quebrado",
        "https://www.adrenaline.com.br/feed/",
        sucesso=True,
        status_http=200,
        data_item_mais_recente="2026-12-13",
        caminho=arq_saude,
        agora=dt_hoje,
    )

    # Mesmo antes de nova coleta, diagnosticar_saude deve ignorar as URLs aposentadas fora do config.json
    diag_imediato = diagnosticar_saude(arq_saude, agora=dt_hoje)
    assert diag_imediato["saudavel"] is True
    assert not any("sem item novo" in a["mensagem"] for a in diag_imediato["alertas"])

    # Coleta real em Hackeando o Problema deve atualizar data_item_mais_recente e podar URLs aposentadas
    pub_hoje = format_datetime(dt_hoje)
    xml_tech = f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Tecnoblog</title>
      <item>
        <title>Falha crítica em servidores Linux ganha atualização de emergência</title>
        <link>https://tecnoblog.net/noticias/falha-linux-2026</link>
        <pubDate>{pub_hoje}</pubDate>
        <description>Correção já disponível para administradores de rede.</description>
      </item>
    </channel></rss>"""

    class _RespOK:
        status_code = 200
        text = xml_tech
        content = xml_tech.encode("utf-8")

    # Redireciona SAUDE_RUNTIME_PATH via arquivo criado anteriormente: usa coletar_feed_rss no padrão e valida estado
    config.SAUDE_RUNTIME_PATH = arq_saude
    coletados = coletar_feed_rss(
        "notícias de segurança",
        "Hackeando o Problema",
        {
            "urls": ["https://tecnoblog.net/feed/"],
            "max_paginas": 1,
            "janela_dias": 4,
        },
        get=lambda *_a, **_kw: _RespOK(),
        agora=dt_hoje,
    )
    assert len(coletados) == 1
    estado_pos = carregar_saude(arq_saude)
    assert "https://tecnoblog.net/tema/seguranca-e-privacidade/feed/" not in estado_pos["feeds_rss"]
    assert "https://www.bleepingcomputer.com/feed/" not in estado_pos["feeds_rss"]
    assert estado_pos["feeds_rss"]["https://tecnoblog.net/feed/"]["data_item_mais_recente"] == "2026-12-13"

    diag_final = diagnosticar_saude(arq_saude, agora=dt_hoje)
    assert diag_final["saudavel"] is True
    assert diag_final["alertas"] == []


def test_v47_frente5_normalizar_tts_roda_apos_callbacks_memoria(tmp_path):
    db_path = tmp_path / "memoria.db"
    md_antigo = (
        "# 5 de dezembro de 2026\n\n"
        "## Lumalink apresenta protótipo dobrável na MWC de Barcelona\n\n"
        "A fabricante Lum@link revelou protótipo com telas quad-curvas durante a feira MWC.\n"
    )
    assert indexar_markdown_memoria(
        md_antigo,
        programa="Hackeando o Problema",
        edicao=220,
        data_iso="2026-12-05",
        caminho_db=db_path,
    )

    class _ExtratorCallbackDummy:
        def extrair(self, *_a, **_kw):
            return (
                "# 12 de dezembro de 2026\n\n"
                "## Lumalink lança versão final de protótipo dobrável no Brasil\n\n"
                "Após exibir o conceito na MWC de Barcelona, a companhia confirmou as especificações comerciais "
                "do aparelho no mercado brasileiro, com bateria de silício-carbono de 6.000 mAh, carregamento de 80W "
                "e novo modem integrado ao preço sugerido de R$ 8.500.\n"
            )

    pipe = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, sem_som=True, sem_memoria=False),
        _ExtratorCallbackDummy(),
        None,
        None,
    )
    pipe.pasta_saida = tmp_path / "dry"
    pipe.pasta_historico = tmp_path / "hist"
    pipe.pasta_prompts_temp = tmp_path / "prompts_tmp"
    pipe.caminho_memoria_editorial = db_path
    pipe.pasta_saida.mkdir()
    pipe.pasta_historico.mkdir()

    from espelho_magico.pipeline import ConfigGrupo

    cfg = ConfigGrupo(
        chave="notícias de segurança",
        emails=[{
            "id": None,
            "assunto": "notícias de segurança (12/12/2026)",
            "remetente": "notícias de segurança",
            "data": "Sat, 12 Dec 2026 17:00:00 -0300",
            "conteudo_html": "<p>Lumalink lança versão final de protótipo dobrável no Brasil.</p>",
            "eh_html": True,
        }],
        titulo_base="Hackeando o Problema",
        nome_final="Hackeando o Problema #232.md",
    )
    res = pipe.executar([cfg])
    assert res[0].status == "dry"
    md_final = (pipe.pasta_saida / "Hackeando o Problema #232.md").read_text(encoding="utf-8")
    assert "Memória Central do Caos:" in md_final
    assert "Lum@link" not in md_final
    assert "quad-curvas" not in md_final
    assert "Lumalink" in md_final
    assert "quad curvas" in md_final


def test_v48_frente1_memoria_bloqueia_marcas_amplas_e_termos_genericos(tmp_path):
    db_path = tmp_path / "memoria.db"
    episodios = [
        (
            "Hackeando o Problema",
            220,
            "2026-12-01",
            "## Falha no Microsoft Defender afeta servidores Windows\n\n"
            "O módulo corporativo do Microsoft Defender apresentou erro de atualização em servidores Windows.",
        ),
        (
            "Hackeando o Problema",
            221,
            "2026-12-02",
            "## Queda global do Outlook derruba acesso corporativo\n\n"
            "Uma falha de rede na Microsoft tirou o Outlook do ar em vários países.",
        ),
        (
            "Hackeando o Problema",
            222,
            "2026-12-03",
            "## Extensão Claude Code ganha integração no Google Chrome\n\n"
            "A extensão Claude Code passou a oferecer revisão inline dentro do navegador Chrome.",
        ),
        (
            "Pipoca Vencida",
            295,
            "2026-12-04",
            "## Filme do Besouro Azul tem futuro reavaliado no Universo DC\n\n"
            "Estúdio analisa continuidade de Besouro Azul dentro dos próximos projetos do Universo DC.",
        ),
        (
            "Hackeando o Problema",
            223,
            "2026-12-05",
            "## Backdoor ShadowWraith ataca roteadores corporativos\n\n"
            "Pesquisadores identificaram o backdoor ShadowWraith explorando roteadores antigos sem patch.",
        ),
    ]
    for prog, ed, dt, corpo in episodios:
        md = f"# {prog} #{ed}\n\n{corpo}\n"
        indexar_markdown_memoria(
            md,
            nome_arquivo=f"{prog} #{ed}.md",
            programa=prog,
            edicao=ed,
            data_iso=dt,
            caminho_db=db_path,
        )

    # Casos que só compartilham marcas amplas / SO / categoria devem ser BLOQUEADOS (0 injeções)
    falsos_positivos = [
        (
            "Hackeando o Problema",
            230,
            "## Bug de wallpaper no Windows 11 incomoda usuários da Microsoft\n\n"
            "Atualização de papel de parede no Windows causou tela preta temporária após patch da Microsoft.",
        ),
        (
            "Hackeando o Problema",
            231,
            "## Extensão WalletLink aplica fraude bancária no Google Chrome\n\n"
            "Golpistas publicaram extensão maliciosa WalletLink na loja do Chrome para roubar credenciais bancárias.",
        ),
        (
            "Pipoca Vencida",
            306,
            "## Homem do Amanhã define rumos do Universo DC nos cinemas\n\n"
            "James Gunn detalhou cronograma de Homem do Amanhã como capítulo central do Universo DC.",
        ),
    ]
    for prog, ed, corpo in falsos_positivos:
        _, det = injetar_callbacks_memoria_detalhado(
            f"# {prog} #{ed}\n\n{corpo}\n",
            programa=prog,
            edicao=ed,
            data_iso="2026-12-12",
            caminho_db=db_path,
        )
        assert det["injetados"] == [], f"Falso positivo injetado em {prog} #{ed}: {det}"

    # Match específico real (ShadowWraith) DEVE injetar apenas ShadowWraith, nunca Outlook/Defender
    md_sw = (
        "# Hackeando o Problema #232\n\n"
        "## Nova campanha do backdoor ShadowWraith mira empresas na Microsoft e Windows\n\n"
        "Operadores do backdoor ShadowWraith ampliaram ataques contra redes Windows corporativas.\n"
    )
    md_out, det_sw = injetar_callbacks_memoria_detalhado(
        md_sw,
        programa="Hackeando o Problema",
        edicao=232,
        data_iso="2026-12-12",
        caminho_db=db_path,
    )
    assert len(det_sw["injetados"]) == 1
    assert "ShadowWraith" in md_out
    assert "Outlook" not in md_out
    assert "Defender" not in md_out


def test_v48_frente2_controle_quebrado_bloqueia_guias_e_detonados():
    from espelho_magico.web_sources import triar_noticias_dois_niveis

    guias = [
        ("Como pescar peixes raros no novo RPG de mundo aberto", "https://portal.com/noticias/peixes"),
        ("Onde achar todas as estátuas secretas na fase final", "https://portal.com/noticias/estatuas"),
        ("Melhores builds de mago para vencer chefes no endgame", "https://portal.com/noticias/builds"),
        ("Detonado completo do capítulo final com todos os chefes", "https://portal.com/noticias/detonado"),
        ("Silent Hill walkthrough: how to unlock all endings", "https://portal.com/noticias/walkthrough"),
        ("Dicas iniciais para começar bem no modo sobrevivência", "https://portal.com/guia/dicas-iniciais"),
        ("Como desbloquear a armadura lendária no Ato 3", "https://portal.com/noticias/armadura"),
    ]
    for tit, url in guias:
        bloq, motivo = eh_fora_de_escopo_programa(tit, url=url, programa="Controle Quebrado")
        assert bloq is True, f"Deveria bloquear guia '{tit}'"
        assert motivo == "guia_detonado_controle_quebrado"

    noticias_reais = [
        ("GTA 6 ganha data oficial de lançamento e novo trailer inédito", "https://www.adrenaline.com.br/noticias/gta-6"),
        ("Nintendo anuncia Switch 2 com preço oficial e janela de estreia", "https://br.ign.com/nintendo-switch-2"),
        ("Estúdio de Hollow Knight confirma expansão gratuita para consoles", "https://insider-gaming.com/hollow-knight"),
    ]
    for tit, url in noticias_reais:
        bloq, _ = eh_fora_de_escopo_programa(tit, url=url, programa="Controle Quebrado")
        assert bloq is False, f"Não deveria bloquear notícia real '{tit}'"

    itens = [
        {
            "titulo": tit,
            "url": url,
            "conteudo_html": f"<p>{tit} com detalhes completos.</p>",
            "fontes_agrupadas": 1,
        }
        for tit, url in (guias + noticias_reais)
    ]
    selecionados, resumo_triagem = triar_noticias_dois_niveis(itens, titulo_base="Controle Quebrado")
    assert resumo_triagem["descartados_escopo"] == len(guias)
    titulos_aprovados = [it["titulo"] for it in selecionados]
    assert len(titulos_aprovados) == len(noticias_reais)
    for tit, _ in noticias_reais:
        assert tit in titulos_aprovados


def test_v48_frente3_pos_producao_loudnorm_2pass_fade_atomico_e_lote(tmp_path):
    from types import SimpleNamespace
    import pytest
    from espelho_magico.pos_producao import (
        _mover_arquivo_com_retry,
        executar_lote_pos_producao,
        parsear_duracao_stderr_ffmpeg,
        parsear_loudnorm_json,
        processar_podcast,
    )

    stderr_ok = (
        "size=N/A time=00:02:50.00 bitrate=N/A speed=42.1x\n"
        '[Parsed_loudnorm_1 @ 000001] {\n'
        '  "input_i" : "-20.50",\n'
        '  "input_tp" : "-2.10",\n'
        '  "input_lra" : "6.40",\n'
        '  "input_thresh" : "-31.20",\n'
        '  "target_offset" : "0.15"\n'
        "}\n"
    )
    med = parsear_loudnorm_json(stderr_ok)
    assert med == {
        "measured_I": "-20.50",
        "measured_TP": "-2.10",
        "measured_LRA": "6.40",
        "measured_thresh": "-31.20",
        "offset": "0.15",
    }
    assert parsear_duracao_stderr_ffmpeg(stderr_ok) == pytest.approx(170.0)
    assert parsear_loudnorm_json('{"input_i": "-inf", "input_tp": "-inf"}') is None
    assert parsear_loudnorm_json("sem json") is None

    # Prepara episódio + trilha ambiente para validar 2-pass linear + st_out = 170.0 - 2.0 = 168.000
    pasta_assets = tmp_path / "assets"
    pasta_trilhas = pasta_assets / "trilhas_podcast"
    pasta_trilhas.mkdir(parents=True)
    (pasta_trilhas / "ambiente.mp3").write_bytes(b"trilha")

    ep1 = tmp_path / "episodio_1.mp3"
    ep1.write_bytes(b"audio1")
    pasta_out = tmp_path / "saida_podcasts"

    comandos_exec = []

    def fake_run(cmd, **_kw):
        comandos_exec.append(list(cmd))
        bin_name = Path(cmd[0]).name.lower()
        if "ffprobe" in bin_name:
            return SimpleNamespace(returncode=0, stdout="180.0\n", stderr="")
        if "-f" in cmd and "null" in cmd:
            return SimpleNamespace(returncode=0, stdout="", stderr=stderr_ok)
        Path(cmd[-1]).parent.mkdir(parents=True, exist_ok=True)
        Path(cmd[-1]).write_bytes(b"mp3-final")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    res = processar_podcast(
        ep1,
        pasta_out,
        {
            "assets_dir": pasta_assets,
            "vinheta_abertura": None,
            "vinheta_fecho": None,
            "trilhas_podcast": [pasta_trilhas / "ambiente.mp3"],
        },
        run_fn=fake_run,
        sleep_fn=lambda _s: None,
    )
    assert res["loudnorm_2pass"] is True
    assert res["duracao_pos_silenceremove"] == pytest.approx(170.0)
    assert (pasta_out / "episodio_1_pronto.mp3").exists()
    assert not list(pasta_out.glob("*.tmp*"))

    cmd_encode = next(c for c in comandos_exec if "-f" not in c and "-filter_complex" in c)
    fc = cmd_encode[cmd_encode.index("-filter_complex") + 1]
    assert "measured_I=-20.50" in fc
    assert "linear=true" in fc
    assert "afade=t=out:st=168.000:d=2.0" in fc
    assert "st=178.000" not in fc

    # Escrita atômica com retry sob PermissionError transitório
    orig_tmp = tmp_path / "arq.tmp.mp3"
    orig_tmp.write_bytes(b"conteudo-seguro")
    dest_final = tmp_path / "arq_final.mp3"
    tentativas = {"n": 0}

    def flaky_replace(src, dst):
        tentativas["n"] += 1
        if tentativas["n"] < 3:
            raise PermissionError("bloqueio antivirus")
        Path(src).replace(dst)

    _mover_arquivo_com_retry(orig_tmp, dest_final, tentativas=4, sleep_fn=lambda _s: None, replace_fn=flaky_replace)
    assert tentativas["n"] == 3
    assert dest_final.exists()
    assert not orig_tmp.exists()

    # Lote paralelo (max_workers=2) com lock thread-safe no registro JSON
    ep2 = tmp_path / "episodio_2.mp3"
    ep2.write_bytes(b"audio2")
    reg_json = tmp_path / "pos_proc.json"
    resumo_lote = executar_lote_pos_producao(
        [ep1, ep2],
        pasta_saida_base=tmp_path / "prontos",
        assets_dir=pasta_assets,
        caminho_registro=reg_json,
        ffmpeg_bin="ffmpeg",
        ffprobe_bin="ffprobe",
        run_fn=fake_run,
        which_fn=lambda b: b,
        max_workers=2,
        sleep_fn=lambda _s: None,
    )
    assert resumo_lote["podcasts_ok"] == 2
    assert resumo_lote["erros"] == []
    dados_reg = json.loads(reg_json.read_text(encoding="utf-8"))
    assert len(dados_reg["arquivos"]) == 2


def test_v48_frente4_rss_session_paginacao_condicional_e_pagina_repetida():
    from espelho_magico.rss_client import coletar_feed_rss, criar_sessao_rss, feed_suporta_paginacao

    assert feed_suporta_paginacao("https://feeds.feedburner.com/TheHackersNews") is False
    assert feed_suporta_paginacao("https://br.ign.com/feed.xml") is False
    assert feed_suporta_paginacao("https://ge.globo.com/rss/ge/futebol/") is False
    assert feed_suporta_paginacao("https://portal.com/rss/noticias.xml") is False
    assert feed_suporta_paginacao("https://tecnoblog.net/feed/", {"paginar": False}) is False
    assert feed_suporta_paginacao("https://tecnoblog.net/feed/") is True

    sess = criar_sessao_rss(user_agent="AgenteTeste/1.0", max_retries=4, backoff_factor=0.5)
    assert sess.headers.get("User-Agent") == "AgenteTeste/1.0"
    assert "Accept-Language" in sess.headers
    adapter = sess.get_adapter("https://tecnoblog.net/feed/")
    assert adapter.max_retries.total == 4
    assert 429 in adapter.max_retries.status_forcelist

    xml_thn = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<rss version=\"2.0\"><channel><title>THN</title>"
        "<item><title>Zero-day crítico no Linux recebe patch</title>"
        "<link>https://thehackernews.com/zero-day-linux</link>"
        "<pubDate>Sat, 12 Dec 2026 12:00:00 -0300</pubDate>"
        "<description>Detalhes técnicos da correção.</description></item>"
        "</channel></rss>"
    )
    xml_tb = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<rss version=\"2.0\"><channel><title>Tecnoblog</title>"
        "<item><title>Anatel aprova nova regra de espectro</title>"
        "<link>https://tecnoblog.net/anatel-espectro</link>"
        "<pubDate>Sat, 12 Dec 2026 11:00:00 -0300</pubDate>"
        "<description>Regulamento entra em vigor.</description></item>"
        "</channel></rss>"
    )

    urls_chamadas = []

    def fake_get(url, **_kw):
        urls_chamadas.append(url)
        txt = xml_thn if "feedburner.com" in url else xml_tb
        return type("Resp", (), {"status_code": 200, "text": txt, "content": txt.encode("utf-8")})()

    emails = coletar_feed_rss(
        "notícias de segurança",
        "Hackeando o Problema",
        {
            "tipo": "rss",
            "urls": [
                "https://feeds.feedburner.com/TheHackersNews",
                "https://tecnoblog.net/feed/",
            ],
            "max_paginas": 3,
            "janela_dias": 2,
        },
        get=fake_get,
        agora=datetime.datetime(2026, 12, 12, 16, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-3))),
    )
    assert len(emails) == 1
    assert not any("TheHackersNews?paged=" in u for u in urls_chamadas)
    assert "https://tecnoblog.net/feed/?paged=2" in urls_chamadas
    assert not any("paged=3" in u for u in urls_chamadas)


def test_v49_frente1_migracao_idempotente_controle_noticias_para_sqlite(tmp_path):
    from espelho_magico.deduplicacao import carregar_historico_noticias, normalizar_chave_noticia, normalizar_chave_url
    from espelho_magico.memoria_editorial import carregar_noticias_processadas_sqlite, migrar_controle_noticias_para_sqlite

    ctrl_json = tmp_path / "controle_noticias.json"
    db_path = tmp_path / "memoria.db"
    dados_legado = {
        "notícias de segurança": {
            "inicializado": True,
            "itens": [
                {
                    "titulo": "Falha zero-day no roteador",
                    "data_hora": "10/12/2026 às 14:30",
                    "chave": normalizar_chave_noticia("Falha zero-day no roteador", "10/12/2026 às 14:30"),
                    "url": "https://tecnoblog.net/noticias/roteador/?utm_source=rss",
                }
            ],
            "urls": [
                "https://tecnoblog.net/noticias/roteador/",
                "https://manualdousuario.net/avulsa-historica/",
            ],
        }
    }
    ctrl_json.write_text(json.dumps(dados_legado, ensure_ascii=False), encoding="utf-8")

    vistos, boot, init_agora = carregar_historico_noticias(
        "notícias de segurança",
        "Hackeando o Problema",
        caminho_controle=ctrl_json,
        caminho_db=db_path,
    )
    assert init_agora is False
    assert boot == []
    assert not ctrl_json.exists()
    assert (tmp_path / "controle_noticias.json.bak").exists()
    assert normalizar_chave_noticia("Falha zero-day no roteador", "10/12/2026 às 14:30") in vistos
    assert normalizar_chave_url("https://tecnoblog.net/noticias/roteador") in vistos
    assert normalizar_chave_url("https://manualdousuario.net/avulsa-historica") in vistos

    linhas_1, init_1 = carregar_noticias_processadas_sqlite("notícias de segurança", caminho_db=db_path)
    assert init_1 is True
    qtd_1 = len(linhas_1)
    assert qtd_1 == 2

    # 2ª rodada idempotente mesmo se o JSON reaparecer com os mesmos dados -> 0 duplicatas
    ctrl_json.write_text(json.dumps(dados_legado, ensure_ascii=False), encoding="utf-8")
    res_mig_2 = migrar_controle_noticias_para_sqlite(caminho_json=ctrl_json, caminho_db=db_path)
    assert res_mig_2["migrado"] is True
    assert res_mig_2["importados"] == 0
    linhas_2, _ = carregar_noticias_processadas_sqlite("notícias de segurança", caminho_db=db_path)
    assert len(linhas_2) == qtd_1


def test_v49_frente1_expurgo_automatico_retencao_rss(tmp_path, caplog, monkeypatch):
    from espelho_magico.memoria_editorial import (
        carregar_noticias_processadas_sqlite,
        salvar_noticias_processadas_sqlite,
    )
    from espelho_magico.rss_client import coletar_feed_rss

    monkeypatch.setattr(config, "RSS_RETENCAO_DIAS", 60)
    db_path = tmp_path / "memoria_ttl.db"
    agora_ref = datetime.datetime(
        2026, 12, 12, 16, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-3))
    )

    salvar_noticias_processadas_sqlite(
        "notícias de games",
        [
            {
                "chave": "noticia antiga 75d|28/09/2026 10:00",
                "url": "https://portal.com/antiga-75d",
                "titulo": "Notícia antiga 75d",
                "data_hora": "28/09/2026 às 10:00",
                "processado_em": "2026-09-28T13:00:00+00:00",
            },
            {
                "chave": "noticia recente 5d|07/12/2026 10:00",
                "url": "https://portal.com/recente-5d",
                "titulo": "Notícia recente 5d",
                "data_hora": "07/12/2026 às 10:00",
                "processado_em": "2026-12-07T13:00:00+00:00",
            },
        ],
        caminho_db=db_path,
        agora=agora_ref,
    )

    xml_vazio = '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Games</title></channel></rss>'
    caplog.clear()
    with caplog.at_level("INFO"):
        coletar_feed_rss(
            "notícias de games",
            "Controle Quebrado",
            {"tipo": "rss", "urls": ["https://portal.com/feed.xml"], "max_paginas": 1, "janela_dias": 2},
            get=lambda *_a, **_kw: type(
                "Resp", (), {"status_code": 200, "text": xml_vazio, "content": xml_vazio.encode("utf-8"), "headers": {}}
            )(),
            agora=agora_ref,
            caminho_db=db_path,
        )

    linhas, _ = carregar_noticias_processadas_sqlite("notícias de games", caminho_db=db_path)
    urls_restantes = {it["url"] for it in linhas}
    assert "https://portal.com/recente-5d" in urls_restantes
    assert "https://portal.com/antiga-75d" not in urls_restantes
    assert any("Expurgo automático (60d): 1 registro(s) antigo(s) removido(s)" in rec.message for rec in caplog.records)


def test_v49_frente2_conditional_get_etag_last_modified_304_e_saude(tmp_path, caplog, monkeypatch):
    from espelho_magico import rss_client
    from espelho_magico.memoria_editorial import obter_cache_http_rss
    from espelho_magico.saude import diagnosticar_saude, registrar_feed_rss

    db_path = tmp_path / "memoria_304.db"
    feed_url = "https://tecnoblog.net/feed/"
    xml_feed = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<rss version=\"2.0\"><channel><title>Tecnoblog</title>"
        "<item><title>Notícia publicada há 5 dias</title>"
        "<link>https://tecnoblog.net/antiga-5d</link>"
        "<pubDate>Mon, 07 Dec 2026 10:00:00 -0300</pubDate>"
        "<description>Corpo completo da matéria de teste.</description></item>"
        "</channel></rss>"
    )

    dt_1 = datetime.datetime(2026, 12, 8, 17, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-3)))
    rss_client.coletar_feed_rss(
        "notícias de segurança",
        "Hackeando o Problema",
        {"tipo": "rss", "urls": [feed_url], "max_paginas": 1, "janela_dias": 2},
        get=lambda *_a, **_kw: type(
            "Resp",
            (),
            {
                "status_code": 200,
                "text": xml_feed,
                "content": xml_feed.encode("utf-8"),
                "headers": {
                    "ETag": '"tb-etag-v1"',
                    "Last-Modified": "Mon, 07 Dec 2026 13:00:00 GMT",
                },
            },
        )(),
        agora=dt_1,
        caminho_db=db_path,
    )

    cache_salvo = obter_cache_http_rss(feed_url, caminho_db=db_path)
    assert cache_salvo == {"etag": '"tb-etag-v1"', "last_modified": "Mon, 07 Dec 2026 13:00:00 GMT"}

    # Simula item antigo (> 3 dias) em saude_runtime antes de receber HTTP 304 no dia 12/12
    registrar_feed_rss(
        "Hackeando o Problema",
        feed_url,
        sucesso=True,
        status_http=200,
        data_item_mais_recente="2026-12-07",
        agora=dt_1,
        urls_ativas_programa=[feed_url],
    )

    headers_enviados = []

    def fake_get_304(_url, headers=None, **_kw):
        headers_enviados.append(dict(headers or {}))
        return type("Resp304", (), {"status_code": 304, "headers": {}, "content": b"", "text": ""})()

    monkeypatch.setattr(
        rss_client,
        "parsear_feed_rss",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("parsear_feed_rss não pode rodar no 304")),
    )

    dt_2 = datetime.datetime(2026, 12, 12, 17, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-3)))
    caplog.clear()
    with caplog.at_level("INFO"):
        res_304 = rss_client.coletar_feed_rss(
            "notícias de segurança",
            "Hackeando o Problema",
            {"tipo": "rss", "urls": [feed_url], "max_paginas": 2, "janela_dias": 2},
            get=fake_get_304,
            agora=dt_2,
            caminho_db=db_path,
        )

    assert res_304 == []
    assert len(headers_enviados) == 1
    assert headers_enviados[0].get("If-None-Match") == '"tb-etag-v1"'
    assert headers_enviados[0].get("If-Modified-Since") == "Mon, 07 Dec 2026 13:00:00 GMT"
    assert any("[RSS · 304 Not Modified]" in rec.message for rec in caplog.records)

    diag = diagnosticar_saude(
        agora=dt_2.astimezone(datetime.timezone.utc),
        urls_ativas_por_programa={"hackeando o problema": {feed_url.rstrip("/")}},
    )
    assert diag["alertas"] == []
    assert diag["feeds"][0]["ultimo_status_http"] == 304
    assert diag["feeds"][0]["situacao"] == "ok"


def test_v49_frente3_espelho_runtime_dir_com_e_sem_env(tmp_path):
    sem_env = config.resolver_caminhos_runtime(env={}, base_dir=tmp_path)
    assert sem_env["RUNTIME_DIR"] == tmp_path
    assert sem_env["MEMORIA_EDITORIAL_PATH"] == tmp_path / "memoria_editorial.db"
    assert sem_env["CONTROLE_EDICOES_PATH"] == tmp_path / "controle_edicoes.json"
    assert sem_env["SAUDE_RUNTIME_PATH"] == tmp_path / "saude_runtime.json"

    rt_custom = tmp_path / "runtime_fora_onedrive" / "estado"
    assert not rt_custom.exists()
    com_env = config.resolver_caminhos_runtime(
        env={"ESPELHO_RUNTIME_DIR": str(rt_custom)},
        base_dir=tmp_path,
    )
    assert rt_custom.exists()
    assert com_env["RUNTIME_DIR"] == rt_custom
    chaves_runtime = (
        "LOG_PATH",
        "CACHE_PARTES_DIR",
        "CACHE_MODELOS_404_PATH",
        "GROUNDING_CACHE_PATH",
        "METRICAS_PATH",
        "SAUDE_RUNTIME_PATH",
        "MEMORIA_EDITORIAL_PATH",
        "POS_PRODUCAO_PROCESSADOS_PATH",
        "CONTROLE_GOL_PATH",
        "CONTROLE_AGENDA_GOL_PATH",
        "CONTROLE_NOTICIAS_PATH",
        "CONTROLE_FONTES_PATH",
        "CONTROLE_EDICOES_PATH",
        "HISTORICO_PAUTAS_PATH",
        "HISTORICO_DINAMICAS_PATH",
    )
    for k in chaves_runtime:
        assert com_env[k].parent == rt_custom, f"{k} deveria estar sob ESPELHO_RUNTIME_DIR: {com_env[k]}"


def test_v50_frente1_propagacao_idioma_en_e_qa_vazamento_pt():
    from espelho_magico.validacao import _reparar_integridade_com_ia

    prompts_recebidos = []

    class CapturaExtrator:
        def extrair(self, _conteudo, prompt, **_kwargs):
            prompts_recebidos.append(prompt)
            return "# December 12, 2026\n\n## Story\n\nClean English text."

    pipe = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, sem_memoria=True),
        CapturaExtrator(),
        None,
        None,
    )
    prompt_uni_en = pipe._montar_prompt(
        "peak",
        unificar=True,
        contexto_edicao_anterior="Prior story summary.",
        idioma="en",
    )
    assert "<unification_mode>" in prompt_uni_en
    assert "<avoid_prior_edition_repetition>" in prompt_uni_en
    assert "Output MUST be 100% English" in prompt_uni_en
    assert "<modo_unificacao>" not in prompt_uni_en

    conteudo_grande = "<metadados>\n[Date]\n</metadados>\n\n<documento_entrada>\n" + ("Paragraph sentence here.\n\n" * 900) + "</documento_entrada>"
    pipe._extrair(conteudo_grande, "BASE_EN", "Dispatch", idioma="en")
    assert prompts_recebidos
    assert all("<part_mode>" in p and "100% English" in p for p in prompts_recebidos)
    assert all("<modo_parte>" not in p for p in prompts_recebidos)

    # _reparar_integridade_com_ia deve enviar instrução e XML 100% em inglês quando idioma == "en"
    rep_prompts = []

    def fake_rep(conteudo, instrucao):
        rep_prompts.append((conteudo, instrucao))
        return "# December 12, 2026\n\n## Guinness Pour\n\nSales hit 350 to 400 pints a month at $12 each."

    md_draft = "# December 12, 2026\n\n## Guinness Pour\n\nSales surged across Toronto pubs."
    entrada_src = "At Civil Works, Nick Kennedy sells 350 to 400 pints a month at $12 each."
    _reparar_integridade_com_ia(md_draft, entrada_src, "en", fake_rep)
    assert rep_prompts
    cont_en, inst_en = rep_prompts[0]
    assert "<current_draft>" in cont_en and "<source_excerpts>" in cont_en
    assert "<rascunho_atual>" not in cont_en
    assert "Output MUST be 100% English" in inst_en

    # Detector QA simétrico acusa PT-BR em episódio EN e NÃO dá falso positivo em Próspera/Québec/Café
    md_vazado = (
        "# December 12, 2026\n\n"
        "## Libertarian Enclaves in the Caribbean\n\n"
        "Próspera (Honduras) continues to operate alongside Café Uven in Stockholm and Québec initiatives.\n\n"
        "## Guinness Economics\n\n"
        "A Guinness é a única cerveja de pressão no bar Civil Works, vendendo 350 pints por mês.\n\n"
        "**Polêmica da salada de lagosta:** Nicky Hilton reclamou de uma babá cujo prato custava 40 dólares.\n"
    )
    qa_res = auditar_markdown_qa(md_vazado, nome="The Out of Order Dispatch #94", idioma="en")
    erros_pt = [a for a in qa_res["alertas"] if a["codigo"] == "vazamento_portugues_en"]
    assert len(erros_pt) == 1 and erros_pt[0]["nivel"] == "erro"

    md_en_limpo = (
        "# December 12, 2026\n\n"
        "## Libertarian Enclaves in the Caribbean\n\n"
        "Próspera (Honduras) continues to operate alongside Café Uven in Stockholm and Québec startups.\n"
    )
    qa_limpo = auditar_markdown_qa(md_en_limpo, nome="The Out of Order Dispatch #94", idioma="en")
    assert not any(a["codigo"] == "vazamento_portugues_en" for a in qa_limpo["alertas"])

    # Reparo automático em inglês via validar_roteiro_md
    def fake_rep_linhas(payload, instrucao):
        assert "100% English" in instrucao
        import re as _re

        blocos = list(_re.finditer(r"(<<<LN_\d+>>>)\s*\n([^\n]*)", payload))
        resp = []
        for mb in blocos:
            marc, linha_txt = mb.group(1), mb.group(2)
            if "cerveja" in linha_txt:
                resp.append(f"{marc}\nGuinness is the sole draft beer at Civil Works, selling 350 pints per month.")
            elif "salada" in linha_txt:
                resp.append(
                    f"{marc}\n- **Lobster Salad Controversy:** Nicky Hilton complained about a nanny ordering a \\$40 dish."
                )
        return "\n".join(resp)

    md_corr, qa_corr = validar_roteiro_md(
        md_vazado,
        programa="The Out of Order Dispatch",
        nome="The Out of Order Dispatch #94",
        idioma="en",
        auto_corrigir=True,
        reparar=fake_rep_linhas,
    )
    assert "cerveja de pressão" not in md_corr
    assert "Polêmica da salada" not in md_corr
    assert "Lobster Salad Controversy" in md_corr
    assert not any(a["codigo"] == "vazamento_portugues_en" for a in qa_corr["alertas"])


def test_v50_frente2_grounding_bloqueia_rotulos_genericos_e_preserva_pessoas(monkeypatch):
    from espelho_magico.grounding import remover_rotulos_genericos_entidades

    monkeypatch.setattr(config, "GROUNDING_VINCULOS_GENERICOS_EXTRAS", ["holding"])

    md_orig = (
        "# December 12, 2026\n\n"
        "## Quick Picks\n\n"
        "- **Brampton Plant:** Unifor and Stellantis (Company) reached a deal.\n"
        "- **Conservative Resignation:** Michael Kram (MP for Regina-Wascana) stepped down.\n"
        "- **Amazon Labour Complaint:** Unifor (Union) filed against Amazon (Company).\n"
        "- **Women’s World Cup:** Canada’s women’s soccer team (Team) faces Italy.\n"
        "- **MrBeast Analysis:** Study of 105 videos from MrBeast (YouTube Channel).\n"
        "- **Social Media:** Punch at Ichikawa City Zoo (Japan) died.\n"
        "- **Corp Note:** Alphabet (Holding) reported earnings.\n"
    )

    md_limpo, removidos = remover_rotulos_genericos_entidades(md_orig)
    assert "(Company)" not in md_limpo
    assert "(Union)" not in md_limpo
    assert "(Team)" not in md_limpo
    assert "(YouTube Channel)" not in md_limpo
    assert "(Holding)" not in md_limpo
    assert "Stellantis reached" in md_limpo
    assert "Michael Kram (MP for Regina-Wascana)" in md_limpo
    assert "Ichikawa City Zoo (Japan)" in md_limpo
    assert len(removidos) == 6

    md_aplic, det = aplicar_vinculos_entidades(
        "Unifor and Stellantis reached a deal, while Michael Kram resigned.",
        [
            {"nome": "Stellantis", "vinculo": "Company", "confianca": "alta"},
            {"nome": "Unifor", "vinculo": "Labour Union", "confianca": "alta"},
            {"nome": "Michael Kram", "vinculo": "MP for Regina-Wascana", "confianca": "alta"},
        ],
    )
    assert "Stellantis (Company)" not in md_aplic
    assert "Unifor (Labour Union)" not in md_aplic
    assert "Michael Kram (MP for Regina-Wascana)" in md_aplic
    assert len(det["ignorados_vinculo_invalido"]) == 2


def test_v50_frente3_promocao_h3_desconexo_e_normalizacao_quick_picks():
    from espelho_magico.consolidacao import realinhar_subsecoes_desalinhadas_detalhado

    md_aninhado = (
        "# December 12, 2026\n\n"
        "## The Economics of the Perfect Pour\n\n"
        "Guinness sales rose 7.7% in 2026 across Canada despite tight restaurant margins.\n\n"
        "### Entertainment Highlights of 2026\n\n"
        "- **Film:** *A. Rimbaud*, directed by Patrick Wang.\n"
        "- **Podcasts:** *Remember Shuffle* released a seven-part series in 2024 on the 2008 financial crisis.\n\n"
        "### Trivia: Fake Headline Detector\n\n"
        "- Belgian Prince’s dog kidnapping foiled.\n\n"
        "**Answer:** The dog headline is fake.\n\n"
        "## Quick Picks\n\n"
        "### Sports and Culture\n\n"
        "- **Senior Spaces:** Cafe Uven requires patrons aged 55 or older.\n\n"
        "**Lobster Salad Controversy:** Nicky Hilton complained about a \\$40 salad.\n\n"
        "**Podcast of the Year:** *Remember Shuffle* stands out for its 2024 series on the 2008 financial crisis.\n"
    )

    realinhado, info_r = realinhar_subsecoes_desalinhadas_detalhado(md_aninhado)
    assert "## Entertainment Highlights of 2026" in realinhado
    assert "## Trivia: Fake Headline Detector" in realinhado
    assert "### Entertainment Highlights of 2026" not in realinhado
    assert "### Trivia: Fake Headline Detector" not in realinhado
    assert len(info_r["promovidas"]) == 2

    norm, st_g = normalizar_e_deduplicar_giro(realinhado)
    assert "- **Lobster Salad Controversy:**" in norm
    assert st_g["bullets_padronizados"] >= 2

    final = deduplicar_giros_contra_manchetes(norm)
    assert "- **Lobster Salad Controversy:**" in final
    assert "Podcast of the Year" not in final
    assert final.count("Remember Shuffle") == 1


def test_v51_frente1_prompts_sem_metalinguagem_e_trava_anti_jargao():
    from espelho_magico.prompt_renderer import renderizar_todos_programas

    todos = renderizar_todos_programas(incluir_externos=True)
    assert len(todos) == 10
    for nome, txt in todos.items():
        assert len(txt) <= 4500, f"{nome} excedeu 4500 chars ({len(txt)})"
        assert "{" not in txt and "}" not in txt
        if nome == "The Out of Order Dispatch":
            assert "at least 4 points apart" not in txt
            assert "answer are literal" not in txt
            assert 'NEVER verbalize script/rubric rules on air or say "literal answer", "literal question", "our metric", "X-point gap"' in txt
        else:
            assert "pelo menos 4 pontos de diferença" not in txt
            assert "pergunta E resposta literais na fonte" not in txt
            assert 'nunca verbalizem regras de roteiro/rubrica nem falem "resposta literal", "pergunta literal", "texto literal da notícia", "dinâmica exata do quiz", "nossa métrica" ou "diferença de X pontos"' in txt


def test_v51_frente2_cluster_evento_prioridade_temporal_e_anti_eco_giro():
    from espelho_magico.web_sources import clusterizar_eventos_por_recencia

    itens = [
        {
            "titulo": "Brasil cai no grupo da Itália na Copa do Mundo Feminina 2027",
            "url": "https://ge.globo.com/copa-feminina-09h",
            "data_pub": datetime.datetime(2026, 12, 12, 9, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-3))),
            "conteudo_html": "<p>Sorteio inicial às 9h sem estádios definidos.</p>",
        },
        {
            "titulo": "Copa do Mundo Feminina 2027: jogos do Brasil em São Paulo e Brasília",
            "url": "https://trivela.com.br/copa-feminina-12h",
            "data_pub": datetime.datetime(2026, 12, 12, 12, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-3))),
            "conteudo_html": "<p>Atualização das 12h antes da confirmação final dos horários.</p>",
        },
        {
            "titulo": "Tabela oficial da Copa do Mundo Feminina 2027 coloca Brasil na Neo Química Arena",
            "url": "https://ge.globo.com/copa-feminina-16h",
            "data_pub": datetime.datetime(2026, 12, 12, 16, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-3))),
            "conteudo_html": "<p>FIFA oficializou às 16h a tabela completa e os estádios da Copa Feminina 2027.</p>",
        },
        {
            "titulo": "Flamengo contrata novo lateral direito para a próxima temporada",
            "url": "https://trivela.com.br/flamengo-lateral",
            "data_pub": datetime.datetime(2026, 12, 12, 15, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-3))),
            "conteudo_html": "<p>Acordo fechado por três temporadas.</p>",
        },
    ]

    clusterizados, stats = clusterizar_eventos_por_recencia(itens, limiar=0.45)
    assert stats["descartados_antigos"] == 2
    assert len(clusterizados) == 2
    assert any("Neo Química Arena" in it["titulo"] for it in clusterizados)
    assert any("Flamengo contrata" in it["titulo"] for it in clusterizados)
    assert all("9h" not in it["conteudo_html"] and "12h" not in it["conteudo_html"] for it in clusterizados)

    # Trava anti-eco no Giro Rápido
    md_eco = (
        "# Gol Contra #221 — Sábado, 12 de dezembro de 2026\n\n"
        "## Copa do Mundo Feminina 2027 no Brasil\n\n"
        "A seleção feminina estreia na Neo Química Arena sob comando de Arthur Elias contra Camarões e Itália. "
        "Jogos da seleção também passarão pelo Mané Garrincha, com Arthur Elias destacando preparação na Neo Química Arena.\n\n"
        "## Giro Rápido\n\n"
        "- Abertura da Copa Feminina 2027 será disputada na Neo Química Arena.\n"
        "- Seleção estreia contra Camarões pelo grupo da Copa Feminina em 2027.\n"
        "- Mané Garrincha recebe partidas da Copa do Mundo Feminina com Arthur Elias.\n"
        "- Flamengo anuncia contratação de lateral direito até 2029.\n"
    )
    sem_eco = deduplicar_giros_contra_manchetes(md_eco)
    assert "Neo Química Arena" in sem_eco.split("## Giro Rápido")[0]
    bloco_giro = sem_eco.split("## Giro Rápido")[1]
    assert "Flamengo anuncia" in bloco_giro
    assert "Copa Feminina" not in bloco_giro
    assert "Camarões" not in bloco_giro
    assert "Mané Garrincha" not in bloco_giro


def test_v51_frente3_validador_lista_numerada_quebrada():
    from espelho_magico.validacao import detectar_listas_numeradas_quebradas

    md_quebrado = (
        "# Pipoca Vencida #305 — Sábado, 12 de dezembro de 2026\n\n"
        "## Top 10 Animes Mais Assistidos\n\n"
        "- **1. Frieren:** liderança na semana.\n"
        "- **2. Dandadan:** subiu duas posições.\n"
        "- **3. Solo Leveling:** mantém audiência alta.\n"
        "- **4. Jujutsu Kaisen:** segue no top 5.\n"
        "- **5. One Piece:** arco em alta.\n"
        "- **7. Chainsaw Man:** retorno em destaque.\n"
        "- **8. Spy x Family:** estreia de nova temporada.\n"
        "- **9. Bleach:** reta final do arco.\n"
        "- **10. Demon Slayer:** fecha a lista.\n\n"
        "## Segundo Ranking\n\n"
        "1. Primeiro filme.\n"
        "2. Segundo filme.\n"
        "3. Terceiro filme.\n"
        "3. Quarto filme duplicado.\n"
    )
    quebras = detectar_listas_numeradas_quebradas(md_quebrado)
    assert len(quebras) == 2
    assert quebras[0]["secao"] == "Top 10 Animes Mais Assistidos"
    assert quebras[0]["faltantes"] == [6]
    assert quebras[1]["secao"] == "Segundo Ranking"
    assert quebras[1]["duplicados"] == [3]

    qa = auditar_markdown_qa(md_quebrado, nome="Pipoca Vencida #305", idioma="pt")
    alertas_num = [a for a in qa["alertas"] if a["codigo"] == "lista_numerada_quebrada"]
    assert len(alertas_num) == 2
    assert "faltando [6]" in alertas_num[0]["msg"]
    assert "duplicado(s) [3]" in alertas_num[1]["msg"]

    _, qa_rot = validar_roteiro_md(md_quebrado, programa="Pipoca Vencida", nome="Pipoca Vencida #305", idioma="pt")
    assert any("lista_numerada_quebrada" in w for w in qa_rot["warnings_roteiro"])

    md_continuo = (
        "# Pipoca Vencida #306 — Domingo, 13 de dezembro de 2026\n\n"
        "## Ranking Contínuo\n\n"
        "- **1. Um**\n- **2. Dois**\n- **3. Três**\n- **4. Quatro**\n- **5. Cinco**\n"
        "- **6. Seis**\n- **7. Sete**\n- **8. Oito**\n- **9. Nove**\n- **10. Dez**\n"
    )
    assert detectar_listas_numeradas_quebradas(md_continuo) == []
    qa_ok = auditar_markdown_qa(md_continuo, nome="Pipoca Vencida #306", idioma="pt")
    assert not any(a["codigo"] == "lista_numerada_quebrada" for a in qa_ok["alertas"])


def test_v51_frente4_aviso_email_nao_lido_outro_turno(caplog, monkeypatch):
    from espelho_magico.ui import formatar_aviso_emails_outro_turno, painel_emails_outro_turno

    marcados = []

    class FakeGmailSpy:
        def users(self):
            return self

        def messages(self):
            return self

        def modify(self, **_kw):
            marcados.append(_kw)
            return self

        def execute(self):
            return {}

    monkeypatch.setattr(config, "GMAIL_LABEL", "Espelho_Magico")
    agora_tarde = datetime.datetime(2026, 12, 12, 16, 0)  # sábado tarde -> Dispatch pertence à manhã
    pipe = Pipeline(
        Opcoes(dry_run=False, interativo=False, sem_ui=True, respeitar_grade=True, sem_memoria=True),
        _ExtratorDummy(),
        None,
        FakeGmailSpy(),
    )
    pipe._agora_ref = agora_tarde
    pipe._hoje_ref = agora_tarde.date()

    emails_lidos = [
        {
            "id": "gmail-dispatch-95",
            "assunto": "📈 The Peak Weekend Reader",
            "remetente": "daily@newsletter.readthepeak.com",
            "data": "Sat, 12 Dec 2026 09:00:00 -0300",
            "conteudo_html": "<p>Canadian business story details.</p>",
            "eh_html": True,
        }
    ]

    caplog.clear()
    with caplog.at_level("WARNING"):
        configs = pipe.preparar_grupos(emails_lidos)

    assert configs == []
    assert len(pipe.emails_outro_turno) == 1
    assert pipe.emails_outro_turno[0]["programa"] == "The Out of Order Dispatch"
    assert pipe.emails_outro_turno[0]["turno_programa"] == "manha"
    assert pipe.emails_outro_turno[0]["qtd_emails"] == 1
    assert marcados == []  # nunca altera nem marca e-mail como lido

    aviso_esperado = formatar_aviso_emails_outro_turno(pipe.emails_outro_turno, label="Espelho_Magico")
    assert "1 e-mail(s) não lido(s) no marcador Espelho_Magico pertence(m) a outro turno: The Out of Order Dispatch (manha) — rode com --turno manha para processar" in aviso_esperado
    assert any(aviso_esperado in rec.message for rec in caplog.records)
    painel = painel_emails_outro_turno(pipe.emails_outro_turno, label="Espelho_Magico")
    assert painel is not None



