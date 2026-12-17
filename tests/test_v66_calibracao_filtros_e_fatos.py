"""Testes offline da v6.6: pesquisa-enquete, memória esportiva, sujeitos genéricos no Giro, podcasts e placar ESPN."""

from __future__ import annotations

from espelho_magico import consolidacao, memoria_editorial, validacao


def test_v66_barra_pesquisa_enquete_preservando_datafolha():
    """Remove 'Pesquisa: ...' sem instituto real e com sinais de enquete, preservando pesquisa Datafolha."""
    md = (
        "# Gol Contra #225 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## Pesquisa: O nível de paixão do torcedor brasileiro\n\n"
        "Uma enquete recente revelou como anda o sentimento do público com o futebol. "
        "A maioria, 44,5%, afirma ter paixão altíssima, 25% interesse médio e 10,1% baixo.\n\n"
        "## Pesquisa: Datafolha aponta liderança da Seleção na preferência nacional\n\n"
        "Levantamento do Datafolha mostrou que 54% dos torcedores entrevistados acompanham os jogos com regularidade.\n"
    )
    achados = consolidacao.encontrar_secoes_enquete_vazadas(md)
    assert achados == ["Pesquisa: O nível de paixão do torcedor brasileiro"]

    limpo = consolidacao.remover_secoes_enquete_audiencia(md)
    assert "O nível de paixão do torcedor brasileiro" not in limpo
    assert "## Pesquisa: Datafolha aponta liderança da Seleção na preferência nacional" in limpo

    qa = validacao.auditar_markdown_qa(limpo, nome="Gol Contra #225", idioma="pt", programa="Gol Contra")
    assert not any(a["codigo"] == "secao_enquete_vazada" for a in qa["alertas"])


def test_v66_memoria_nao_mata_desfechos_esportivos_e_mantem_bloqueio_harman(tmp_path):
    """Prévia de D-1/D-2 libera título do PSG e punição de Vitor Roque, mantendo bloqueio de requentamento real."""
    db = tmp_path / "mem_v66.db"
    memoria_editorial.indexar_markdown_memoria(
        "# Gol Contra #224 — quarta-feira, 16 de dezembro de 2026\n\n"
        "## PSG encara Mamelodi Sundowns pela semifinal do Intercontinental\n\n"
        "O PSG entra em campo nesta semana no Catar buscando avançar à decisão do torneio internacional.\n\n"
        "## Vitor Roque aguarda julgamento no STJD após final da Copa do Brasil\n\n"
        "O julgamento de Vitor Roque pelo artigo 254 foi marcado para quinta-feira após adiamento dos relatores.\n",
        nome_arquivo="Gol Contra #224.md",
        programa="Gol Contra",
        edicao=224,
        data_iso="2026-12-16",
        caminho_db=db,
    )
    memoria_editorial.indexar_markdown_memoria(
        "# Hackeando o Problema #232 — terça-feira, 15 de dezembro de 2026\n\n"
        "## Brasil responde por dois terços das vendas globais da JBL Boombox, diz Harman\n\n"
        "Em evento em São Paulo, o diretor Ken Weimer destacou o mercado brasileiro para a caixa de som.\n",
        nome_arquivo="Hackeando o Problema #232.md",
        programa="Hackeando o Problema",
        edicao=232,
        data_iso="2026-12-15",
        caminho_db=db,
    )

    itens_gol = memoria_editorial.obter_itens_recentes_programa(
        "Gol Contra", dias=3, edicao_excluir=225, caminho_db=db, data_referencia="2026-12-17"
    )
    rep_psg, _ = memoria_editorial.eh_requentamento_memoria_recente(
        "PSG cumpre missão crucial com título do Intercontinental no Catar",
        "O clube francês venceu o Mamelodi Sundowns por 2 a 0 e conquistou o bicampeonato mundial.",
        itens_gol,
    )
    assert rep_psg is False

    rep_vitor, _ = memoria_editorial.eh_requentamento_memoria_recente(
        "Vitor Roque é punido com suspensão de quatro jogos pelo STJD",
        "O atacante do Palmeiras recebeu gancho após análise da expulsão na final.",
        itens_gol,
    )
    assert rep_vitor is False

    itens_hack = memoria_editorial.obter_itens_recentes_programa(
        "Hackeando o Problema", dias=3, edicao_excluir=233, caminho_db=db, data_referencia="2026-12-16"
    )
    rep_harman, _ = memoria_editorial.eh_requentamento_memoria_recente(
        "Harman revela peso do Brasil nas vendas globais da JBL Boombox",
        "Ken Weimer, diretor de go-to-market da Harman, afirmou que o Brasil é responsável por dois terços das vendas globais da JBL Boombox.",
        itens_hack,
    )
    assert rep_harman is True


def test_v66_poda_giro_ignora_ligas_e_entidades_genericas_mas_poda_duplicata_real():
    """Bullets distintos sobre NBA/Fifa no Giro sobrevivem quando manchetes citam Luka Doncic ou Corinthians."""
    md = (
        "# Gol Contra #225 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## Luka Doncic quebra recorde de Kobe Bryant na NBA\n\n"
        "Luka Doncic marcou 31 pontos apenas no primeiro quarto na NBA, superando a marca de 30 pontos de Kobe Bryant.\n\n"
        "## Corinthians quita dívida com comissão de Vítor Pereira e cumpre regras da Fifa\n\n"
        "O Corinthians quitou dívida de R\\$ 5,8 milhões e aguarda a Fifa retirar os bloqueios em seu sistema.\n\n"
        "## Giro Rápido\n\n"
        "- **NBA:** A liga encaminhou a expansão de 30 para 32 franquias e estuda novas sedes em Seattle e Las Vegas.\n"
        "- **Copa do Mundo 2030:** A Fifa anunciou novas sedes comemorativas na América do Sul e Europa.\n"
        "- **Luka Doncic:** O esloveno anotou 31 pontos em um quarto e superou o recorde de Kobe Bryant na NBA.\n"
    )
    out = consolidacao.deduplicar_giros_contra_manchetes(md)
    assert "A liga encaminhou a expansão de 30 para 32 franquias" in out
    assert "**Copa do Mundo 2030:** A Fifa anunciou novas sedes" in out
    assert "O esloveno anotou 31 pontos em um quarto" not in out


def test_v66_limpa_atribuicao_podcasts_terceiros_para_fato_direto():
    """Remove prefixos promocionais de podcasts terceiros em bullets mantendo sujeito e fato esportivo."""
    md = (
        "# Gol Contra #225 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## Giro Rápido\n\n"
        "- **NFL:** O podcast Primeira Descida destacou a atuação de Josh Allen na vitória do Buffalo Bills, que reverteu uma desvantagem de 17 pontos contra o Denver Broncos na Semana 14.\n"
    )
    limpo = consolidacao.sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    assert "Primeira Descida" not in limpo
    assert "- **NFL:** Josh Allen comandou a vitória do Buffalo Bills" in limpo


def test_v66_detecta_conflito_clube_placar_contra_resultados_espn():
    """Acusa aviso conflito_placar_clube quando o corpo associa placar da ESPN a outro time ausente da linha oficial."""
    md_conflito = (
        "# Gol Contra #225 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## RESULTADOS RECENTES (16/12/2026)\n\n"
        "### 23h30 NBA\n\n"
        "- Minnesota Timberwolves 118 x 121 Los Angeles Lakers\n\n"
        "## Luka Doncic quebra recorde de Kobe Bryant na NBA\n\n"
        "Durante a vitória do Dallas Mavericks por 121 a 118 contra o Minnesota Timberwolves, Luka Doncic estabeleceu um novo recorde.\n"
    )
    conflitos = validacao.detectar_conflito_placar_clube(md_conflito)
    assert len(conflitos) == 1
    assert "Dallas Mavericks" in conflitos[0]

    qa_conflito = validacao.auditar_markdown_qa(
        md_conflito, nome="Gol Contra #225", idioma="pt", programa="Gol Contra"
    )
    avisos_pl = [a for a in qa_conflito["alertas"] if a["codigo"] == "conflito_placar_clube"]
    assert len(avisos_pl) == 1
    assert avisos_pl[0]["nivel"] == "aviso"

    md_correto = md_conflito.replace("Dallas Mavericks", "Los Angeles Lakers")
    assert validacao.detectar_conflito_placar_clube(md_correto) == []
    qa_ok = validacao.auditar_markdown_qa(
        md_correto, nome="Gol Contra #225", idioma="pt", programa="Gol Contra"
    )
    assert not any(a["codigo"] == "conflito_placar_clube" for a in qa_ok["alertas"])
