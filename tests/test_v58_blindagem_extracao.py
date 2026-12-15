"""Testes offline de regressão para a blindagem v5.8 (extração, pós-processamento, memória e QA)."""
import json

from espelho_magico import consolidacao, memoria_editorial, validacao


def test_v58_detecta_e_remove_secao_metatexto_placeholder():
    md = (
        "# 15 de dezembro de 2026\n\n"
        "## Como o agentic commerce vai mexer com as vendas em 2027?\n\n"
        "(Seção iniciada na fonte para análise de tendências futuras de comércio automatizado por agentes de IA).\n\n"
        "## Nvidia muda modelo de negócio e passa a alugar chips\n\n"
        "Jensen Huang, CEO da Nvidia, apresentou o novo modelo de locação de sistemas completos para nuvem.\n"
    )
    achados = validacao.detectar_secoes_metatexto(md)
    assert len(achados) == 1
    assert "agentic commerce" in achados[0].lower()

    qa = validacao.auditar_markdown_qa(md, nome="Ata de Reunião #138", idioma="pt", programa="Ata de Reunião")
    cods = {a["codigo"]: a["nivel"] for a in qa["alertas"]}
    assert cods.get("secao_metatexto") == "erro"

    limpo = consolidacao.remover_secoes_metatexto_e_vazias(md)
    assert "agentic commerce" not in limpo
    assert "Seção iniciada na fonte" not in limpo
    assert "## Nvidia muda modelo de negócio" in limpo
    assert validacao.detectar_secoes_metatexto(limpo) == []


def test_v58_unifica_ativos_duplicados_em_alta_em_baixa():
    md = (
        "# 15 de dezembro de 2026\n\n"
        "## Fechamento de Mercado\n\n"
        "- **Ibovespa:** fechou aos 128.400 pontos (+0,65%).\n\n"
        "### Em alta\n\n"
        "- **Minerva:** alta de 4,20%, cotada a R$ 6,10.\n"
        "- **Hapvida:** subiu 3,15% após revisão de margem.\n\n"
        "### Em alta\n\n"
        "- **Minerva (BEEF3):** avançou 4,20% impulsionada por exportações para a China.\n"
        "- **Vale (VALE3):** +1,85% acompanhando o minério de ferro.\n"
    )
    dups = consolidacao.encontrar_ativos_mercado_duplicados(md)
    assert any("minerva" in d.lower() for d in dups)

    qa = validacao.auditar_markdown_qa(md, nome="Fechamento de Caixa #194", idioma="pt", programa="Fechamento de Caixa")
    cods = {a["codigo"]: a["nivel"] for a in qa["alertas"]}
    assert cods.get("ativo_mercado_duplicado") == "erro"

    limpo = consolidacao.deduplicar_fechamento_mercado(md)
    assert limpo.count("### Em alta") == 1
    assert limpo.lower().count("minerva") == 1
    assert "6,10" in limpo
    assert "4,20%" in limpo
    assert "exportações para a China" in limpo
    assert "Hapvida" in limpo
    assert "Vale" in limpo
    assert validacao.detectar_ativos_mercado_duplicados(limpo) == []


def test_v58_filtra_bullets_ocos_e_deduplica_notas_tematicas():
    md = (
        "# 15 de dezembro de 2026\n\n"
        "## Nvidia muda modelo de negócio e passa a alugar chips\n\n"
        "Jensen Huang, CEO da Nvidia, anunciou em depoimento fechado ao Congresso americano a transição para locação de sistemas completos de chips aos provedores de nuvem sem abrir mão da propriedade do hardware.\n\n"
        "## Tecnologia e IA\n\n"
        "- **Nvidia:** A companhia vai passar a alugar sistemas completos de chips para nuvem segundo Jensen Huang.\n"
        "- **Perplexity:** A startup alcançou uma avaliação de US$ 35 bilhões em nova rodada com apoio da Nvidia.\n"
        "- **Guia de Compras:** Confira a lista completa e veja os detalhes no link.\n"
    )
    bullets_ocos = validacao.detectar_bullets_ocos(md)
    assert len(bullets_ocos) == 1
    assert "Confira a lista" in bullets_ocos[0]

    ecos = consolidacao.encontrar_giros_requentando_manchetes(md)
    assert len(ecos) == 1
    assert "Nvidia" in ecos[0]

    limpo = consolidacao.sanitizar_markdown_final(md, consolidar=True, idioma="pt")
    assert "Confira a lista completa" not in limpo
    assert "A startup alcançou uma avaliação de US$ 35 bilhões" in limpo
    assert "**Nvidia:** A companhia vai passar" not in limpo


def test_v58_detecta_vazamento_in_year_no_pt_sem_falso_positivo():
    md_vaz = (
        "# 15 de dezembro de 2026\n\n"
        "## História do mercado financeiro\n\n"
        "O banco foi fundado originalmente in 1976 para financiar projetos industriais no sul do país.\n"
    )
    vaz = validacao._detectar_vazamento_ingles_pt(md_vaz)
    assert any("1976" in v for v in vaz)

    md_ok = (
        "# 15 de dezembro de 2026\n\n"
        "## Rede profissional lança recurso\n\n"
        'Em evento oficial, a empresa citou a obra "Made in 1976" e destacou dados do LinkedIn 2026 no Brasil.\n'
    )
    assert validacao._detectar_vazamento_ingles_pt(md_ok) == []


def test_v58_guarda_contradicao_memoria_suprime_renuncia_conflitante(tmp_path):
    db = tmp_path / "memoria_v58.db"
    md_antigo = (
        "# 12 de novembro de 2026\n\n"
        "## Crise na cúpula da Nvidia\n\n"
        "Jensen Huang renunciou ao cargo de CEO da Nvidia após investigação interna no conselho de administração.\n"
    )
    memoria_editorial.indexar_markdown_memoria(
        md_antigo, programa="Ata de Reunião", edicao=124, data_iso="2026-11-12", caminho_db=db
    )

    md_atual = (
        "# 15 de dezembro de 2026\n\n"
        "## Nvidia muda modelo de negócio e passa a alugar chips\n\n"
        "Jensen Huang, CEO da Nvidia, anunciou em depoimento ao Congresso que a empresa vai alugar hardware completo.\n"
    )

    def mock_juiz(payload_str, _prompt):
        dados = json.loads(payload_str)
        julg = [{"indice": p["indice"], "aprovado": True, "motivo": "mesma empresa"} for p in dados["pares"]]
        return json.dumps({"julgamentos": julg}, ensure_ascii=False), "gemini-3-flash-preview"

    out_md, info = memoria_editorial.injetar_callbacks_memoria_detalhado(
        md_atual,
        programa="Ata de Reunião",
        edicao=138,
        data_iso="2026-12-15",
        caminho_db=db,
        idioma="pt",
        chamador_json=mock_juiz,
        usar_juiz_semantico=True,
    )
    assert info["injetados"] == []
    assert len(info["suprimidos_contradicao"]) == 1
    assert "Ata de Reunião" in info["suprimidos_contradicao"][0]["origem_programa"]
    assert "renunciou" not in out_md

    # Transição cronológica (antigo ativo -> atual renunciou) e retorno ao cargo não devem ser bloqueados:
    assert (
        memoria_editorial.detectar_contradicao_memoria_secao(
            texto_secao="Jensen Huang renunciou ao cargo de CEO da Nvidia nesta semana.",
            texto_memoria="Jensen Huang, CEO da Nvidia, apresentou nova arquitetura.",
            titulo_secao="Saída na Nvidia",
        )
        is None
    )
    assert (
        memoria_editorial.detectar_contradicao_memoria_secao(
            texto_secao="Jensen Huang reassumiu como CEO da Nvidia após acordo com acionistas.",
            texto_memoria="Jensen Huang renunciou ao cargo de CEO da Nvidia em novembro.",
            titulo_secao="Retorno na Nvidia",
        )
        is None
    )


def test_v58_limpeza_pos_auditoria_uma_passagem_zera_erros():
    md_sujo = (
        "# 15 de dezembro de 2026\n\n"
        "## Como o agentic commerce vai mexer com as vendas em 2027?\n\n"
        "(Seção iniciada na fonte para análise de tendências futuras de comércio automatizado por agentes de IA).\n\n"
        "## Nvidia muda modelo de negócio e passa a alugar chips\n\n"
        "> **Memória Central do Caos:** assunto já comentado no Ata de Reunião #124 (12/11/2026) — Jensen Huang renunciou ao cargo de CEO da Nvidia.\n\n"
        "Jensen Huang, CEO da Nvidia, anunciou novo modelo de locação de chips.\n\n"
        "## Fechamento de Mercado\n\n"
        "### Em alta\n\n"
        "- **Minerva:** +4,2%, cotada a R$ 6,10.\n\n"
        "### Em alta\n\n"
        "- **Minerva (BEEF3):** alta de 4,2% com forte volume de exportação.\n\n"
        "## Giro Rápido\n\n"
        "- **Guia:** Confira os detalhes no link.\n"
        "- **Ticketmaster:** Concluiu a aquisição da Bilheteria Digital por R$ 150 milhões.\n"
    )
    qa_antes = validacao.auditar_markdown_qa(md_sujo, nome="Ata de Reunião #138", idioma="pt", programa="Ata de Reunião")
    cods_antes = {a["codigo"] for a in qa_antes["alertas"]}
    assert {"secao_metatexto", "memoria_contraditoria", "ativo_mercado_duplicado", "bullet_oco_sem_fato"}.issubset(cods_antes)

    limpo = validacao.aplicar_limpeza_estrutural_pos_auditoria(md_sujo, idioma="pt")
    qa_depois = validacao.auditar_markdown_qa(limpo, nome="Ata de Reunião #138", idioma="pt", programa="Ata de Reunião")
    erros_depois = [a for a in qa_depois["alertas"] if a.get("nivel") == "erro"]
    assert erros_depois == []
    assert "Ticketmaster" in limpo
    assert "Bilheteria Digital" in limpo
    assert "6,10" in limpo
