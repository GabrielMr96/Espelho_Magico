import sqlite3

import orquestrador
from espelho_magico.memoria_editorial import (
    indexar_diretorios_memoria,
    indexar_markdown_memoria,
    injetar_callbacks_memoria_detalhado,
)
from espelho_magico.pipeline import ConfigGrupo, Opcoes, Pipeline, executar_indexar_memoria
from espelho_magico.validacao import (
    _analisar_integridade,
    _numeros,
    aplicar_dupla_verificacao,
    auditar_markdown_qa,
)


def test_memoria_indexacao_idempotente_e_ignora_dry_run_e_estruturais(tmp_path):
    db = tmp_path / "memoria.db"
    pasta_md = tmp_path / "resultados_markdown"
    pasta_dry = pasta_md / "_dry_run"
    pasta_md.mkdir(parents=True)
    pasta_dry.mkdir(parents=True)

    (pasta_md / "Controle Quebrado #280.md").write_text(
        "# Controle Quebrado #280 — quinta-feira, 15 de outubro de 2026\n\n"
        "## GTA VI ganha janela de lançamento na Rockstar Games\n\n"
        "A Rockstar Games confirmou que GTA VI entra na reta final de polimento no PS5 e Xbox Series X em 2026.\n\n"
        "## Agenda do Dia\n\n"
        "- **18h00:** Evento genérico de games sem pauta editorial\n",
        encoding="utf-8",
    )
    (pasta_dry / "Controle Quebrado #281.md").write_text(
        "# Controle Quebrado #281 — sexta-feira, 16 de outubro de 2026\n\n"
        "## Dry-run ignorado de teste\n\nTexto longo suficiente de teste apenas para _dry_run.",
        encoding="utf-8",
    )
    (pasta_md / "notas_soltas.md").write_text("# Documento auxiliar sem numero", encoding="utf-8")

    st1 = indexar_diretorios_memoria([pasta_md], caminho_db=db)
    assert st1["arquivos_lidos"] == 1
    assert st1["secoes_processadas"] == 1
    assert st1["novas"] == 1
    assert st1["total_banco"] == 1

    # Reindexação não duplica registros
    st2 = indexar_diretorios_memoria([pasta_md], caminho_db=db)
    assert st2["arquivos_lidos"] == 1
    assert st2["novas"] == 0
    assert st2["atualizadas"] == 1
    assert st2["total_banco"] == 1

    conn = sqlite3.connect(str(db))
    try:
        titulos = [r[0] for r in conn.execute("SELECT titulo_secao FROM secoes_memoria").fetchall()]
        assert titulos == ["GTA VI ganha janela de lançamento na Rockstar Games"]
    finally:
        conn.close()


def test_memoria_busca_cross_programa_e_bloqueio_termos_genericos(tmp_path):
    db = tmp_path / "memoria_cross.db"

    # Episódios antigos em programas diferentes (outubro/novembro de 2026)
    indexar_markdown_memoria(
        "# Controle Quebrado #280 — quinta-feira, 15 de outubro de 2026\n\n"
        "## GTA VI entra na fase final na Rockstar Games\n\n"
        "A Rockstar Games detalhou orçamento de US$ 2 bilhões e otimizações de GTA VI para consoles.\n\n"
        "## Governo debate imposto sobre jogos no Brasil\n\n"
        "O governo apresentou proposta de tributação no mercado de jogos eletrônicos no Brasil.\n",
        nome_arquivo="Controle Quebrado #280.md",
        caminho_db=db,
    )
    indexar_markdown_memoria(
        "# Alucinação Sintética #195 — segunda-feira, 02 de novembro de 2026\n\n"
        "## OpenAI fecha acordo de US$ 10 bilhões em infraestrutura\n\n"
        "A OpenAI ampliou os servidores dedicados ao ChatGPT para reduzir custos de inferência em 40%.\n",
        nome_arquivo="Alucinação Sintética #195.md",
        caminho_db=db,
    )

    # Nova edição em OUTRO programa semanas depois (dezembro/2026)
    md_novo = (
        "# Ata de Reunião #136 — quarta-feira, 09 de dezembro de 2026\n\n"
        "## Adaptação de GTA VI entra em pauta em Hollywood\n\n"
        "Estúdios sondam a Rockstar Games sobre os direitos de adaptação cinematográfica de GTA VI.\n\n"
        "## OpenAI enfrenta nova disputa de governança corporativa\n\n"
        "Executivos discutem os rumos da OpenAI e o impacto comercial no ChatGPT em 2027.\n\n"
        "## Governo analisa reação do mercado no Brasil sobre IA\n\n"
        "Integrantes do governo comentaram movimentos de mercado sobre uso de IA no Brasil em novo jogo fiscal.\n"
    )
    novo_md, info = injetar_callbacks_memoria_detalhado(md_novo, programa="Ata de Reunião", edicao=136, caminho_db=db)

    assert info["acionado"] is True
    injetados = info["injetados"]
    assert len(injetados) == 2

    assert "> **Memória Central do Caos:** assunto já comentado no Controle Quebrado #280 (15/10/2026) — " in novo_md
    assert "> **Memória Central do Caos:** assunto já comentado no Alucinação Sintética #195 (02/11/2026) — " in novo_md

    # Seção apenas com termos genéricos ("Governo", "mercado", "Brasil", "IA", "jogo") NÃO pode receber callback
    secoes_inj = {item["secao"] for item in injetados}
    assert "Governo analisa reação do mercado no Brasil sobre IA" not in secoes_inj

    # Mesma data (< 1 dia de diferença) NÃO injeta callback
    md_mesmo_dia = (
        "# Pipoca Vencida #302 — quinta-feira, 15 de outubro de 2026\n\n"
        "## GTA VI bate recorde em trailer da Rockstar Games\n\n"
        "O trailer de GTA VI da Rockstar Games superou previsões nas plataformas digitais.\n"
    )
    sem_cb, info_dia = injetar_callbacks_memoria_detalhado(md_mesmo_dia, programa="Pipoca Vencida", edicao=302, caminho_db=db)
    assert info_dia["injetados"] == []
    assert sem_cb == md_mesmo_dia


def test_memoria_limite_maximo_callbacks_e_compatibilidade_validacao(tmp_path):
    db = tmp_path / "memoria_limite.db"

    entidades_teste = [
        ("Nvidia", "Nvidia apresentou arquitetura Blackwell B300 com ganho de 35% de eficiência energética"),
        ("Anthropic", "Anthropic levantou US$ 4 bilhões e expandiu o modelo Claude Enterprise"),
        ("SpaceX", "SpaceX realizou o sexto voo orbital do foguete Starship com pouso recuperado"),
        ("Petrobras", "Petrobras revisou o plano de investimentos para R$ 110 bilhões até 2029"),
        ("Nubank", "Nubank alcançou 105 milhões de clientes após expansão no México"),
    ]
    md_antigo = "# Fechamento de Caixa #150 — terça-feira, 10 de novembro de 2026\n\n" + "\n\n".join(
        f"## Pauta histórica sobre {ent}\n\n{resumo}." for ent, resumo in entidades_teste
    )
    indexar_markdown_memoria(md_antigo, nome_arquivo="Fechamento de Caixa #150.md", caminho_db=db)

    md_hoje = "# Boletim Fora de Ordem #345 — quarta-feira, 09 de dezembro de 2026\n\n" + "\n\n".join(
        f"## Nova movimentação envolvendo {ent}\n\nA {ent} anunciou meta de US$ 15 bilhões em novos contratos globais neste mês."
        for ent, _ in entidades_teste
    )
    md_com_cb, info = injetar_callbacks_memoria_detalhado(md_hoje, programa="Boletim Fora de Ordem", edicao=345, caminho_db=db)

    # Trava global de no máximo 3 callbacks por documento e 1 por seção
    assert len(info["injetados"]) == 3
    assert md_com_cb.count("> **Memória Central do Caos:**") == 3

    # Imunidade numérica em validacao.py (datas 10/11/2026, #150, 35%, 110 bilhões do callback não vazam em _numeros)
    nums_sem = _numeros(md_hoje)
    nums_com = _numeros(md_com_cb)
    assert nums_com == nums_sem

    pct, _, faltantes, _, _ = _analisar_integridade(md_hoje, md_com_cb)
    assert pct == 100
    assert faltantes == {}

    _, rel = aplicar_dupla_verificacao(md_com_cb, entrada=md_hoje, idioma="pt")
    assert not rel.tem_aviso

    qa = auditar_markdown_qa(md_com_cb, nome="Boletim Fora de Ordem #345")
    codigos = {a["codigo"] for a in qa["alertas"]}
    assert "citacao_veiculo_parentese" not in codigos
    assert "grounding_parentese_ou_hifen_quebrado" not in codigos


def test_memoria_integracao_pipeline_sem_memoria_e_cli(tmp_path):
    db = tmp_path / "memoria_pipe.db"

    indexar_markdown_memoria(
        "# Controle Quebrado #280 — quinta-feira, 15 de outubro de 2026\n\n"
        "## Onimusha retorna após hiato de vinte anos na Capcom\n\n"
        "A Capcom revelou o retorno da franquia Onimusha com lançamento previsto para 2026.\n",
        nome_arquivo="Controle Quebrado #280.md",
        caminho_db=db,
    )

    html_src = (
        "<p>A Capcom apresentou novos combates e detalhes inéditos de Onimusha para a imprensa especializada hoje.</p>"
    )
    md_saida_ia = (
        "# 09 de dezembro de 2026\n\n"
        "## Capcom revela novidades sobre Onimusha\n\n"
        + ("A Capcom divulgou mecânicas de combate de Onimusha para os consoles da nova geração em 2026. " * 3)
    )

    class ExtratorFake:
        def extrair(self, _c, _p, **_kw):
            return md_saida_ia

    cfg = ConfigGrupo(
        chave="notícias de games",
        emails=[{
            "id": None,
            "assunto": "notícias de games: quarta",
            "remetente": "x@x.com",
            "data": "Wed, 09 Dec 2026 09:00:00 +0000",
            "conteudo_html": html_src,
            "eh_html": True,
        }],
        titulo_base="Pipoca Vencida",
        nome_final="Pipoca Vencida #305.md",
    )

    # 1) Execução padrão injeta callback da edição antiga e indexa a nova edição #305
    pipe = Pipeline(Opcoes(dry_run=False, interativo=False, sem_ui=True, sem_kit=True), ExtratorFake(), None, None)
    pipe.pasta_saida = tmp_path / "res1"
    pipe.pasta_historico = pipe.pasta_saida
    pipe.caminho_memoria_editorial = db
    pipe.salvar_prompt = False

    res = pipe.executar([cfg])
    assert res[0].status == "ok"
    md_gravado = (pipe.pasta_saida / "Pipoca Vencida #305.md").read_text(encoding="utf-8")
    assert "> **Memória Central do Caos:** assunto já comentado no Controle Quebrado #280 (15/10/2026)" in md_gravado

    conn = sqlite3.connect(str(db))
    try:
        edicoes = {(r[0], r[1]) for r in conn.execute("SELECT programa, edicao FROM secoes_memoria").fetchall()}
        assert ("Pipoca Vencida", 305) in edicoes
    finally:
        conn.close()

    # 2) --sem-memoria desativa a injeção
    pipe_sem = Pipeline(
        Opcoes(dry_run=False, interativo=False, sem_ui=True, sem_kit=True, sem_memoria=True),
        ExtratorFake(),
        None,
        None,
    )
    pipe_sem.pasta_saida = tmp_path / "res2"
    pipe_sem.pasta_historico = pipe_sem.pasta_saida
    pipe_sem.caminho_memoria_editorial = db
    pipe_sem.salvar_prompt = False

    res_sem = pipe_sem.executar([cfg])
    assert res_sem[0].status == "ok"
    md_sem = (pipe_sem.pasta_saida / "Pipoca Vencida #305.md").read_text(encoding="utf-8")
    assert "Memória Central do Caos" not in md_sem

    # 3) CLI --indexar-memoria e --sem-memoria
    args = orquestrador.parse_args(["--indexar-memoria", str(pipe_sem.pasta_saida), "--sem-memoria"])
    assert args.sem_memoria is True
    assert args.indexar_memoria == [str(pipe_sem.pasta_saida)]
    assert executar_indexar_memoria(pastas=[str(pipe_sem.pasta_saida)], caminho_db=db, sem_ui=True) == 0
