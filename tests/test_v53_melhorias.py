import sqlite3

from espelho_magico import config
from espelho_magico.consolidacao import realinhar_subsecoes_desalinhadas_detalhado
from espelho_magico.memoria_editorial import (
    extrair_resumo_1_linha,
    indexar_markdown_memoria,
    injetar_callbacks_memoria_detalhado,
    limpar_snippets_sujos_banco,
    sanitizar_snippet_memoria,
    sincronizar_memoria_incremental,
)
from espelho_magico.pipeline import Opcoes, _sincronizar_memoria_pos_execucao
from espelho_magico.validacao import auditar_markdown_qa, detectar_subsecoes_desconexas


def test_v53_bloqueia_callbacks_desconexos_e_titulos_genericos(tmp_path):
    db = tmp_path / "mem_v53_falso_match.db"

    # Casos reais antigos que causavam falsos positivos
    indexar_markdown_memoria(
        "# Boletim Fora de Ordem #346 — sexta-feira, 11 de dezembro de 2026\n\n"
        "## Montadoras eliminam estepe para reduzir custos e peso\n\n"
        "O uso de pneus reserva está desaparecendo dos veículos novos na Alemanha e no Parlamento europeu.\n\n"
        "## JD Vance e CEOs no G20 vs Jensen Huang\n\n"
        "Texto descartado abaixo.",
        nome_arquivo="Boletim Fora de Ordem #346.md",
        caminho_db=db,
    )
    indexar_markdown_memoria(
        "# Boletim Fora de Ordem #318 — sexta-feira, 13 de novembro de 2026\n\n"
        "## Jensen Huang e a sucessão na Nvidia\n\n"
        "Aparentemente, o Sr. Jensen Huang teve um romance com Alice Huang e citou Donald Trump e Tim Cook como CEO.\n",
        nome_arquivo="Boletim Fora de Ordem #318.md",
        caminho_db=db,
    )
    indexar_markdown_memoria(
        "# Boletim Fora de Ordem #301 — terça-feira, 27 de outubro de 2026\n\n"
        "## Microsoft abre a porta de saída\n\n"
        "A Microsoft anunciou um programa de demissão voluntária nos EUA, Canadá e Brasil para área de Big Tech.\n",
        nome_arquivo="Boletim Fora de Ordem #301.md",
        caminho_db=db,
    )
    indexar_markdown_memoria(
        "# Boletim Fora de Ordem #312 — sábado, 07 de novembro de 2026\n\n"
        "## Ministério da Saúde e Einstein criam IA para diagnosticar doenças de pele no SUS\n\n"
        "O Ministério da Saúde e o Einstein criaram o CUTIS-AI para identificar doenças de pele no SUS.\n",
        nome_arquivo="Boletim Fora de Ordem #312.md",
        caminho_db=db,
    )
    indexar_markdown_memoria(
        "# The Out of Order Dispatch #73 — Wednesday, November 18, 2026\n\n"
        "## Outbreaks Report\n\n"
        "48. Measles outbreaks have been identified in the U.S. and North America so far this year.\n",
        nome_arquivo="The Out of Order Dispatch #73.md",
        caminho_db=db,
    )

    md_diag = (
        "# Diagnóstico Sincero #98 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## Alemanha torna todos os adultos doadores de órgãos\n\n"
        "O Parlamento alemão aprovou mudança na legislação de transplantes de órgãos na Alemanha.\n\n"
        "## Hospital Albert Einstein sofre ataque hacker e vazamento de dados\n\n"
        "O Hospital Israelita Albert Einstein confirmou invasão hacker do grupo WhiteArmor exigindo US$ 12 milhões.\n"
    )
    out_diag, info_diag = injetar_callbacks_memoria_detalhado(
        md_diag, programa="Diagnóstico Sincero", edicao=98, caminho_db=db
    )
    assert info_diag["injetados"] == []
    assert "pneus reserva" not in out_diag
    assert "CUTIS-AI" not in out_diag

    md_boletim = (
        "# Boletim Fora de Ordem #349 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## JD Vance decreta fim da era do globalismo em evento com CEOs\n\n"
        "JD Vance discursou para executivos incluindo Tim Cook (CEO da Apple) e comentou sobre o modelo econômico.\n\n"
        "## Proposta de criação de Big Tech pública brasileira\n\n"
        "Marcio Pochmann defendeu a criação de uma Big Tech pública unindo Correios, Telebras, Serpro e Dataprev.\n\n"
        "## Cultura e Literatura\n\n"
        "Lançamento editorial destaca romance histórico de Jensen Huang e debates sobre Nvidia e autores nacionais.\n"
    )
    out_bol, info_bol = injetar_callbacks_memoria_detalhado(
        md_boletim, programa="Boletim Fora de Ordem", edicao=349, caminho_db=db
    )
    assert info_bol["injetados"] == []
    assert "Memória Central do Caos" not in out_bol


def test_v53_localizacao_en_qa_erro_e_sanitizacao_snippets(tmp_path):
    db = tmp_path / "mem_v53_en.db"

    # Insere um registro legado sujo direto no SQLite (simulando base antiga com Description of Image + emoji + titulo bloqueado)
    indexar_markdown_memoria(
        "# The Out of Order Dispatch #82 — Saturday, November 28, 2026\n\n"
        "## Canadian Cities Restrict Data Centres\n\n"
        "Toronto councillors voted to pause data centre construction across Ontario municipalities after local protests.\n",
        nome_arquivo="The Out of Order Dispatch #82.md",
        caminho_db=db,
    )
    indexar_markdown_memoria(
        "# Boletim Fora de Ordem #340 — segunda-feira, 30 de novembro de 2026\n\n"
        "## Toronto restringe construção de data centers\n\n"
        "Vereadores de Toronto suspenderam novos projetos de data centers no Canadá em votação municipal.\n",
        nome_arquivo="Boletim Fora de Ordem #340.md",
        caminho_db=db,
    )

    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            """
            INSERT INTO secoes_memoria (
                chave_unica, programa, edicao, data_iso, titulo_secao,
                entidades_chave, resumo_1_linha, arquivo_origem, indexado_em
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "the out of order dispatch|28|2026-09-25|one big number",
                "The Out of Order Dispatch",
                28,
                "2026-09-25",
                "One Big Number",
                "Statistics Canada | Ontario",
                "🖲 ~8,000. How many data centre jobs Canada added this year.",
                "The Out of Order Dispatch #28.md",
                "2026-09-25T10:00:00Z",
            ),
        )
        conn.execute(
            """
            UPDATE secoes_memoria
            SET resumo_1_linha = '[Description of Image: Rally in Toronto] 48. Toronto councillors voted to pause data centre construction.'
            WHERE programa = 'The Out of Order Dispatch' AND edicao = 82
            """
        )
        conn.commit()
    finally:
        conn.close()

    # Sanitizacao direta e rotina idempotente no banco
    assert sanitizar_snippet_memoria("[Description of Image: Foo bar] 48. 🖲 Toronto approved ban.") == "Toronto approved ban."
    assert "Image" not in extrair_resumo_1_linha("[Description of Image: Chart] Toronto councillors voted to pause projects.")

    st_limp = limpar_snippets_sujos_banco(caminho_db=db)
    assert st_limp["removidos_bloqueados"] == 1
    assert st_limp["limpos"] == 1
    assert limpar_snippets_sujos_banco(caminho_db=db)["limpos"] == 0

    # Injecao em episodio EN usa cabeçalho em ingles e ignora registro PT-BR (#340) e blocklists
    md_en = (
        "# The Out of Order Dispatch #95 — Monday, December 14, 2026\n\n"
        "## Global and National Updates\n\n"
        "Toronto officials joined G20 talks regarding Ontario data centre zoning and cross-border energy.\n\n"
        "## Canadian Cities Are Souring on Data Centres\n\n"
        "Toronto councillors extended the freeze on data centre construction across Ontario this week.\n\n"
        "## One Big Number\n\n"
        "- **$1.77:** Canadian household debt ratio reported by Statistics Canada for Q3.\n"
    )
    out_en, info_en = injetar_callbacks_memoria_detalhado(
        md_en, programa="The Out of Order Dispatch", edicao=95, caminho_db=db, idioma="en"
    )
    assert len(info_en["injetados"]) == 1
    assert info_en["injetados"][0]["secao"] == "Canadian Cities Are Souring on Data Centres"
    assert "> **Central do Caos Memory:** previously covered in The Out of Order Dispatch #82 (Nov 28, 2026) — Toronto councillors voted to pause data centre construction." in out_en
    assert "Memória Central do Caos" not in out_en
    assert "[Description of Image" not in out_en

    # QA deve acusar erro se vazar cabecalho PT em arquivo EN
    md_en_vazado = (
        "# Monday, December 14, 2026\n\n"
        "## Canadian Cities Are Souring on Data Centres\n\n"
        "> **Memória Central do Caos:** assunto já comentado no The Out of Order Dispatch #82 (28/11/2026) — Toronto pause.\n\n"
        "Toronto councillors extended the freeze on data centre construction this week.\n"
    )
    qa_err = auditar_markdown_qa(md_en_vazado, nome="The Out of Order Dispatch #95", idioma="en")
    assert any(a["codigo"] == "vazamento_portugues_en" and a["nivel"] == "erro" for a in qa_err["alertas"])


def test_v53_sincronizacao_incremental_idempotente_e_dry_run(tmp_path):
    pasta_res = tmp_path / "resultados_markdown"
    pasta_dry = pasta_res / "_dry_run"
    pasta_res.mkdir(parents=True)
    pasta_dry.mkdir(parents=True)
    db = tmp_path / "memoria.db"

    arq1 = pasta_res / "Controle Quebrado #306.md"
    arq1.write_text(
        "# Controle Quebrado #306 — domingo, 13 de dezembro de 2026\n\n"
        "## Path of Exile 2 bate recorde no Steam\n\n"
        "A Grinding Gear Games registrou pico de 682 mil jogadores simultâneos em Path of Exile 2 na plataforma Steam.\n",
        encoding="utf-8",
    )
    (pasta_dry / "Controle Quebrado #307.md").write_text(
        "# Controle Quebrado #307 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## Teste dry-run\n\nTexto suficientemente longo apenas para dry-run que nao deve ser indexado.\n",
        encoding="utf-8",
    )

    # Dry-run nao escreve no banco
    st_dry = _sincronizar_memoria_pos_execucao(
        Opcoes(dry_run=True),
        pasta=pasta_res,
        caminho_db=db,
    )
    assert st_dry["dry_run"] is True
    assert st_dry["pendentes_sync"] == 1
    assert not db.exists()

    # Sync real indexa arquivo novo
    st1 = sincronizar_memoria_incremental(pasta=pasta_res, caminho_db=db, dry_run=False)
    assert st1["arquivos_processados"] == 1
    assert st1["secoes_atualizadas"] == 1
    assert st1["inalterados"] == 0
    assert st1["total_banco"] == 1

    # Segunda execucao sem mudancas pula o arquivo
    st2 = sincronizar_memoria_incremental(pasta=pasta_res, caminho_db=db, dry_run=False)
    assert st2["arquivos_processados"] == 0
    assert st2["inalterados"] == 1
    assert st2["total_banco"] == 1

    # Edicao manual no .md remove secao antiga e reindexa a nova sem duplicar
    arq1.write_text(
        "# Controle Quebrado #306 — domingo, 13 de dezembro de 2026\n\n"
        "## Free Game Claimer automatiza resgate no PC\n\n"
        "A extensão Free Game Claimer automatiza o resgate de jogos gratuitos na Steam e Epic Games Store.\n",
        encoding="utf-8",
    )
    st3 = sincronizar_memoria_incremental(pasta=pasta_res, caminho_db=db, dry_run=False)
    assert st3["arquivos_processados"] == 1
    assert st3["secoes_atualizadas"] == 1
    assert st3["total_banco"] == 1

    conn = sqlite3.connect(str(db))
    try:
        tits = [r[0] for r in conn.execute("SELECT titulo_secao FROM secoes_memoria").fetchall()]
        assert tits == ["Free Game Claimer automatiza resgate no PC"]
    finally:
        conn.close()


def test_v53_realinhamento_dispatch95_e_boletim349_e_qa_subsecao_desconexa():
    # 1) Dispatch #95: promove 4 pautas independentes presas em ### e preserva subsecoes analiticas legítimas
    md_dispatch = (
        "# The Out of Order Dispatch #95 — Monday, December 14, 2026\n\n"
        "## The Stellantis Saga Reaches a Controversial Climax\n\n"
        "Stellantis is keeping its Brampton auto plant with Ottawa and Unifor funding.\n\n"
        "### By the numbers\n\n"
        "- $1.23 billion available from Ottawa and Ontario for the Brampton facility.\n\n"
        "### Why it matters\n\n"
        "Losing the Stellantis Brampton facility would hurt Canada auto manufacturing.\n\n"
        "### Canada and India Trade Relations\n\n"
        "Ottawa announced a sweeping free-trade agreement with India projecting $70 billion by 2030.\n\n"
        "### Passing of Paul Martin\n\n"
        "Former prime minister Paul Martin died at 88 after balancing federal budgets in the 1990s.\n\n"
        "### OpenAI Financial Performance\n\n"
        "OpenAI is tracking 42% below its Q4 revenue target for enterprise products.\n\n"
        "### Global Briefs\n\n"
        "- Hackers breached 80 U.S. government websites last week.\n"
    )
    out_disp, info_disp = realinhar_subsecoes_desalinhadas_detalhado(md_dispatch)
    assert "## Canada and India Trade Relations" in out_disp
    assert "## Passing of Paul Martin" in out_disp
    assert "## OpenAI Financial Performance" in out_disp
    assert "## Global Briefs" in out_disp
    assert "### By the numbers" in out_disp
    assert "### Why it matters" in out_disp
    assert len(info_disp["promovidas"]) == 4

    # 2) Boletim #349: realoca 'Participacao do Brasil e tensoes comerciais' da Big Tech para a secao do G20/JD Vance
    md_boletim = (
        "# Boletim Fora de Ordem #349 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## JD Vance decreta fim da era do globalismo em evento com CEOs\n\n"
        "O vice-presidente dos EUA JD Vance falou a CEOs na vespera da cupula do G20 com Tim Cook e Dario Amodei.\n\n"
        "### Cúpula do G20 começa em resort de Donald Trump\n\n"
        "A cúpula do G20 começa no Trump National Doral em Miami com acordo tarifario com o Vietna e Xi Jinping.\n\n"
        "## STF decide sobre início da escala de trabalho 5x2\n\n"
        "O ministro Flávio Dino votou a favor do início imediato da mudança para escala 5x2.\n\n"
        "### Divergências sobre o prazo de implementação\n\n"
        "Confederações patronais contestam o prazo de transição no Supremo.\n\n"
        "## Proposta de criação de Big Tech pública brasileira\n\n"
        "Marcio Pochmann propôs unir Correios, Telebras, Serpro e Dataprev em uma holding estatal.\n\n"
        "### Participação do Brasil e tensões comerciais\n\n"
        "O presidente Lula participa da cúpula do G20 com Trump e Xi Jinping sob tensão da tarifa de 25%.\n"
    )
    assert any(
        d["subsecao"] == "Participação do Brasil e tensões comerciais"
        for d in detectar_subsecoes_desconexas(md_boletim)
    )
    qa_antes = auditar_markdown_qa(md_boletim, nome="Boletim Fora de Ordem #349")
    assert any(a["codigo"] == "subsecao_desconexa" for a in qa_antes["alertas"])

    out_bol, info_bol = realinhar_subsecoes_desalinhadas_detalhado(md_boletim)
    assert len(info_bol["redirecionadas"]) == 1
    assert "Divergências sobre o prazo de implementação" in out_bol
    assert detectar_subsecoes_desconexas(out_bol) == []
