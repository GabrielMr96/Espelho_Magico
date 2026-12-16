from espelho_magico.consolidacao import promover_subsecoes_desconexas
from espelho_magico.memoria_editorial import (
    deduplicar_contra_ultimos_episodios,
    eh_requentamento_memoria_recente,
    indexar_markdown_memoria,
    obter_itens_recentes_programa,
)
from espelho_magico.validacao import auditar_markdown_qa
from espelho_magico.web_sources import eh_fora_de_escopo_programa, triar_noticias_dois_niveis


def test_v63_escopo_rss_controle_quebrado_hardware_e_games_vs_cinema():
    """Calibração de escopo deve liberar games/hardware real e seguir barrando cinema/série/anime."""
    permitidos = [
        (
            "8BitDo lança teclado e mouse Riviera inspirados em estética retrô",
            "https://www.adrenaline.com.br/perifericos/8bitdo-riviera/",
            "Os novos teclado e mouse sem fio trazem switches mecânicos e bateria recarregável.",
        ),
        (
            "Geekom revela primeiro mini PC com AMD Ryzen 500, uma APU Zen 6 da série AI Max",
            "https://www.adrenaline.com.br/hardware/geekom-mini-pc-ryzen-apu-zen6/",
            "O mini PC focado em jogos e IA usa processador Ryzen da série AI Max.",
        ),
        (
            "Ator de Saros cogita nunca mais trabalhar com games após experiência difícil",
            "https://br.ign.com/saros/ator-cogita-nunca-mais-trabalhar-com-games",
            "O intérprete falou sobre captura de movimento no novo título para PS5.",
        ),
        (
            "The Witcher 4 vai ter Geralt, mas você não vai poder jogar como ele",
            "https://www.adrenaline.com.br/games/the-witcher-4-geralt-nao-jogavel/",
            "A CD Projekt RED explicou que Ciri será a protagonista jogável do RPG.",
        ),
        (
            "Tainted Grail: A King Foretold Reveal Trailer Released",
            "https://insider-gaming.com/tainted-grail-a-king-foretold-reveal-trailer/",
            "The new reveal trailer showcases dark fantasy combat and RPG mechanics on PC.",
        ),
    ]
    for tit, url, corpo in permitidos:
        bloq, mot = eh_fora_de_escopo_programa(tit, url=url, corpo=corpo, programa="Controle Quebrado")
        assert not bloq, f"Não deveria bloquear '{tit}' ({mot})"

    barrados = [
        (
            "Vingadores: Doutor Destino ganha nova prévia e estreia nos cinemas em dezembro",
            "https://www.ovicio.com.br/vingadores-doutor-destino-nos-cinemas/",
            "Longa-metragem da Marvel chega aos cinemas com elenco estelar.",
        ),
        (
            "Duna: Parte Três recebe trailer do filme e data de estreia nos cinemas",
            "https://br.ign.com/movies/duna-parte-tres-trailer-do-filme",
            "O filme de ficção científica promete dominar a bilheteria mundial.",
        ),
        (
            "Star Trek: Voyager ganha nova temporada e especial de streaming",
            "https://br.ign.com/tv/star-trek-voyager-nova-temporada",
            "A série de TV clássica comemora aniversário com novos episódios.",
        ),
    ]
    for tit, url, corpo in barrados:
        bloq, mot = eh_fora_de_escopo_programa(tit, url=url, corpo=corpo, programa="Controle Quebrado")
        assert bloq is True, f"Deveria bloquear '{tit}'"
        assert mot == "fora_escopo_cinema_anime_controle_quebrado"


def test_v63_promove_unico_h3_tematico_desconexo_preservando_ranking_e_estruturais():
    """Um único `###` desconexo de tecnologia/bullets sob matéria de GTA 6 sobe para `##`."""
    md = (
        "# Controle Quebrado #309 — quarta-feira, 16 de dezembro de 2026\n\n"
        "## Avenged Sevenfold comenta veto de Kerry King na trilha de GTA 6\n\n"
        "O vocalista do Avenged Sevenfold comentou sobre a curadoria musical de Grand Theft Auto 6.\n\n"
        "### Tecnologia e Windows\n\n"
        "- **Memória CUDIMM:** Nova tecnologia de memória surge no mercado.\n"
        "- **Airra Labs:** Empresa propõe reinvenção do mouse com scroll horizontal.\n"
        "- **NVIDIA:** Anunciou tecnologia que usa redes 5G e 6G para IA.\n\n"
        "## Ranking de vendas da Steam no Brasil\n\n"
        "Confira os jogos mais vendidos na plataforma:\n\n"
        "### Os líderes do ranking\n\n"
        "* **EA SPORTS FC 27**\n"
        "* **Dead by Daylight**\n\n"
        "### Do sexto ao décimo lugar\n\n"
        "* **Hollow Knight: Silksong**\n"
        "* **Cyberpunk 2077**\n"
    )

    out = promover_subsecoes_desconexas(md)
    assert "### Tecnologia e Windows" not in out
    assert "## Tecnologia e Windows" in out
    assert "## Avenged Sevenfold comenta veto de Kerry King na trilha de GTA 6" in out
    assert "### Os líderes do ranking" in out
    assert "### Do sexto ao décimo lugar" in out


def test_v63_antirequentamento_bloqueia_repeticao_recente_e_libera_atualizacao_real(tmp_path, caplog):
    """Repetições D-1 (Harman/JBL Boombox) são barradas, mas atualizações reais (Rotten Tomatoes/Wall Street) passam."""
    db = tmp_path / "memoria_editorial.db"

    indexar_markdown_memoria(
        "# Hackeando o Problema #232 — terça-feira, 15 de dezembro de 2026\n\n"
        "## GitLab corrige falha crítica em servidores\n\n"
        "Atualização emergencial corrige vulnerabilidade de execução remota de código.\n\n"
        "## Giro Rápido\n\n"
        "### Mercado, Indústria e Governo\n\n"
        "- **Harman:** Ken Weimer, diretor de go-to-market da empresa, afirmou que o Brasil é responsável por "
        "provavelmente dois terços das vendas globais da caixa de som JBL Boombox.\n",
        nome_arquivo="Hackeando o Problema #232.md",
        programa="Hackeando o Problema",
        edicao=232,
        data_iso="2026-12-15",
        caminho_db=db,
    )
    indexar_markdown_memoria(
        "# Pipoca Vencida #308 — terça-feira, 15 de dezembro de 2026\n\n"
        "## Vingadores: Doutor Destino recebe primeiras reações positivas\n\n"
        "Críticos presentes na prévia de Los Angeles elogiaram o ritmo e o visual do longa da Marvel.\n",
        nome_arquivo="Pipoca Vencida #308.md",
        programa="Pipoca Vencida",
        edicao=308,
        data_iso="2026-12-15",
        caminho_db=db,
    )

    # 1) Triagem RSS bloqueia requentamento D-1 da Harman/JBL Boombox com log dup_memoria_recente
    itens_hack = [
        {
            "titulo": "Harman revela peso do Brasil nas vendas globais da JBL Boombox",
            "url": "https://tecnoblog.net/noticias/harman-jbl-boombox-brasil/",
            "conteudo_html": (
                "<p>Ken Weimer, diretor de go-to-market da Harman, afirmou que o Brasil é responsável por "
                "provavelmente dois terços das vendas globais da caixa de som JBL Boombox.</p>"
            ),
        },
        {
            "titulo": "Google lança Gemini Titanium para cibersegurança defensiva",
            "url": "https://tecnoblog.net/noticias/google-gemini-titanium/",
            "conteudo_html": "<p>O Google DeepMind apresentou o Gemini Titanium para detecção de falhas no Chromium.</p>",
        },
    ]
    with caplog.at_level("INFO", logger="espelho_magico"):
        selecionados_h, resumo_h = triar_noticias_dois_niveis(
            itens_hack,
            titulo_base="Hackeando o Problema",
            caminho_memoria=db,
            data_referencia="2026-12-16",
        )
    assert resumo_h["descartados_memoria_recente"] == 1
    assert any("dup_memoria_recente" in rec.message for rec in caplog.records)
    assert [it["titulo"] for it in selecionados_h] == ["Google lança Gemini Titanium para cibersegurança defensiva"]

    # 2) Triagem RSS libera atualização real de Vingadores: Doutor Destino (Rotten Tomatoes + Wall Street + Disney)
    itens_pipoca = [
        {
            "titulo": "Vingadores: Doutor Destino estreia com 62% no Rotten Tomatoes e derruba ações da Disney em Wall Street",
            "url": "https://variety.com/2026/film/news/avengers-doomsday-rotten-tomatoes-disney-stock/",
            "conteudo_html": (
                "<p>Após a estreia das críticas no Rotten Tomatoes com 62% de aprovação, as ações da Disney "
                "recuaram 3,4% em Wall Street nesta quarta-feira.</p>"
            ),
        },
    ]
    selecionados_p, resumo_p = triar_noticias_dois_niveis(
        itens_pipoca,
        titulo_base="Pipoca Vencida",
        caminho_memoria=db,
        data_referencia="2026-12-16",
    )
    assert resumo_p["descartados_memoria_recente"] == 0
    assert len(selecionados_p) == 1

    # 3) Mesma obra (GTA 6) em notícia completamente distinta (Avenged Sevenfold / Kerry King) NÃO pode dar falso positivo
    indexar_markdown_memoria(
        "# Controle Quebrado #308 — terça-feira, 15 de dezembro de 2026\n\n"
        "## IA poderia recriar GTA 6 em poucos meses, afirma COO da Epic Games\n\n"
        "O executivo Daniel Vogel disse que ferramentas generativas auxiliam grandes produções.\n",
        nome_arquivo="Controle Quebrado #308.md",
        programa="Controle Quebrado",
        edicao=308,
        data_iso="2026-12-15",
        caminho_db=db,
    )
    itens_cq = obter_itens_recentes_programa("Controle Quebrado", dias=3, edicao_excluir=309, caminho_db=db, data_referencia="2026-12-16")
    rep_gta_distinta, _ = eh_requentamento_memoria_recente(
        "Avenged Sevenfold comenta veto de Kerry King na trilha de GTA 6",
        "O vocalista do Avenged Sevenfold comentou sobre a curadoria de estação de rádio em Grand Theft Auto 6 (GTA 6).",
        itens_cq,
    )
    assert rep_gta_distinta is False

    # 4) Pós-processamento + QA também detectam requentamento no Giro de Hackeando #233 se vazar
    md_vazado = (
        "# Hackeando o Problema #233 — quarta-feira, 16 de dezembro de 2026\n\n"
        "## Google lança Gemini Titanium\n\n"
        "O Google apresentou o Gemini Titanium com testes positivos em segurança defensiva.\n\n"
        "## Giro Rápido\n\n"
        "- **Harman:** Ken Weimer afirmou que o Brasil responde por dois terços das vendas globais da JBL Boombox.\n"
        "- **Redis:** Contas no GitHub foram comprometidas em ataque à cadeia de suprimentos.\n"
    )
    itens_rec = obter_itens_recentes_programa("Hackeando o Problema", dias=3, caminho_db=db, data_referencia="2026-12-16")
    rep, _ = eh_requentamento_memoria_recente(
        "Harman",
        "Ken Weimer afirmou que o Brasil responde por dois terços das vendas globais da JBL Boombox.",
        itens_rec,
    )
    assert rep is True

    md_dedup, info_dedup = deduplicar_contra_ultimos_episodios(
        md_vazado,
        programa="Hackeando o Problema",
        edicao_atual=233,
        caminho_db=db,
        dias_recentes=3,
    )
    assert "Harman" not in md_dedup
    assert "Redis" in md_dedup
    assert info_dedup["removidos"]

    # Validador QA aponta requentamento_edicao_recente quando configurado para apontar no DB de teste
    from espelho_magico.validacao import detectar_requentamento_edicao_recente

    achados_qa = detectar_requentamento_edicao_recente(
        md_vazado,
        programa="Hackeando o Problema",
        nome="Hackeando o Problema #233",
        caminho_db=db,
    )
    assert any("Harman" in a for a in achados_qa)
    qa_limpo = auditar_markdown_qa(md_dedup, programa="Hackeando o Problema", nome="Hackeando o Problema #233")
    assert all(a["nivel"] != "erro" for a in qa_limpo["alertas"])
