from pathlib import Path

from espelho_magico import config
from espelho_magico.memoria_editorial import (
    extrair_resumo_1_linha,
    formatar_callback_memoria,
    indexar_markdown_memoria,
    injetar_callbacks_memoria_detalhado,
)
from espelho_magico.validacao import auditar_markdown_qa, validar_roteiro_md
from espelho_magico.web_sources import eh_fora_de_escopo_programa, eh_lixo_seo_rss


def test_prompts_video_youtube_existem_e_validos():
    p_boletim = Path(config.BASE_DIR) / "prompts" / "video_youtube_boletim_fora_de_ordem.txt"
    p_tmpl = Path(config.BASE_DIR) / "prompts" / "template_video_youtube.txt"

    assert p_boletim.exists()
    assert p_tmpl.exists()

    txt = p_boletim.read_text(encoding="utf-8")
    assert "{" not in txt and "}" not in txt
    assert "US$ vs. R$" in txt
    assert "US\\$" not in txt and "R\\$" not in txt
    for secao in (
        "ESTILO VISUAL (100% DARK EDITORIAL / GRAPHIC NOVEL):",
        "ABERTURA (ATÉ 15s):",
        "CONDUÇÃO E NARRAÇÃO (100% EM ORDEM):",
        "RIGOR, LINGUAGEM E ANTI-JARGÃO:",
        "SAIDEIRA E FECHO YOUTUBE (ATÉ 30s):",
    ):
        assert secao in txt

    tmpl = p_tmpl.read_text(encoding="utf-8")
    for chave in ("{PROGRAMA}", "{FOCO_EDITORIAL_YT}", "{EXEMPLOS_PIRULITINHOS}", "{ASSINATURA_YT}", "{PORTAIS_VETADOS}", "{ALVO_FECHO}"):
        assert chave in tmpl


def test_memoria_resumo_nao_trunca_em_preposicao_nem_forca_ponto():
    # Frase completa ate 280 chars nao e cortada
    frase_214 = (
        "Durante a Path of Exile 2 World Tour, que teve uma apresentação em São Paulo, "
        "a imprensa pôde testar por um dia inteiro duas novas classes do RPG de ação "
        "desenvolvido pela Grinding Gear Games: o Duelista e o Sombra."
    )
    resumo = extrair_resumo_1_linha(frase_214)
    assert "Grinding Gear Games: o Duelista e o Sombra" in resumo
    assert not resumo.endswith("...")

    # Quando exceder o teto, nunca termina em preposicao/artigo/verbo solto nem cola '.'
    frase_longa = (
        "Durante o evento especial da desenvolvedora realizado no centro de convenções "
        "internacional de São Paulo nesta semana de anúncios importantes para a imprensa "
        "especializada brasileira e latino-americana no setor."
    )
    res_curto = extrair_resumo_1_linha(frase_longa, limite=100)
    assert res_curto.endswith("...")
    sem_ret = res_curto[:-3].strip().lower()
    ultima = sem_ret.rsplit(" ", 1)[-1]
    assert ultima not in {"de", "da", "do", "para", "pela", "pelo", "com", "em", "a", "o", "e", "que"}

    # Registro legado ja truncado no banco ('desenvolvido pela.', 'a receber.', 'ciclo de.')
    for legado, esperado_ausente in (
        ("duas novas classes do RPG de ação desenvolvido pela...", "pela."),
        ("clientes passariam a receber.", "receber."),
        ("monitorou NPCs durante um ciclo de.", "ciclo de."),
    ):
        cb = formatar_callback_memoria(
            {
                "programa": "Controle Quebrado",
                "edicao": 296,
                "data_iso": "2026-12-04",
                "resumo_1_linha": legado,
            }
        )
        assert esperado_ausente not in cb.lower()
        assert cb.endswith("...*")


def test_memoria_bloqueia_callbacks_cross_programa_forcados(tmp_path):
    db = tmp_path / "mem_cross_v52.db"

    indexar_markdown_memoria(
        "# Boletim Fora de Ordem #340 — segunda-feira, 30 de novembro de 2026\n\n"
        "## BYD acelera produção de elétricos no Brasil\n\n"
        "A BYD ampliou sua fábrica automotiva no Brasil e projetou novos modelos híbridos no mercado.\n",
        nome_arquivo="Boletim Fora de Ordem #340.md",
        caminho_db=db,
    )
    indexar_markdown_memoria(
        "# Pipoca Vencida #305 — sábado, 12 de dezembro de 2026\n\n"
        "## Netflix divulga ranking global de audiência de anime em novembro\n\n"
        "A Netflix apresentou o ranking global de produções de anime no Japão e no cinema.\n",
        nome_arquivo="Pipoca Vencida #305.md",
        caminho_db=db,
    )

    md_hoje = (
        "# The Out of Order Dispatch #95 — domingo, 13 de dezembro de 2026\n\n"
        "## Nicky Hilton comenta conta de salada de lagosta em hotel\n\n"
        "Nicky Hilton viralizou após comentar o preço da salada de lagosta e o mercado de luxo no Brasil.\n\n"
        "## Reflexões de Ethan Hawke e Hayao Miyazaki sobre cinema e animação\n\n"
        "O ator Ethan Hawke comentou um roteiro dos anos 90 enquanto Hayao Miyazaki falou de animação e anime no Japão.\n"
    )
    md_out, info = injetar_callbacks_memoria_detalhado(
        md_hoje,
        programa="Controle Quebrado",
        edicao=306,
        caminho_db=db,
    )
    assert info["injetados"] == []
    assert "Memória Central do Caos" not in md_out


def test_qa_detecta_memoria_callback_truncado():
    md_ruim = (
        "# Controle Quebrado #306 — domingo, 13 de dezembro de 2026\n\n"
        "## Path of Exile 2 bate recorde no Steam\n\n"
        "> **Memória Central do Caos:** assunto já comentado no Controle Quebrado #296 (04/12/2026) — "
        "Imprensa testou duas novas classes do RPG de ação desenvolvido pela.\n\n"
        "O jogo atingiu mais de 682.000 jogadores simultâneos na plataforma Steam neste lançamento.\n"
    )
    qa = auditar_markdown_qa(md_ruim, nome="Controle Quebrado #306")
    codigos = {a["codigo"] for a in qa["alertas"]}
    assert "memoria_callback_truncado" in codigos

    _, qa_rot = validar_roteiro_md(md_ruim, nome="Controle Quebrado #306", programa="Controle Quebrado")
    assert any(w.startswith("memoria_callback_truncado:") for w in qa_rot["warnings_roteiro"])


def test_controle_quebrado_bloqueia_detonado_e_cinema_anime_puro():
    # Detonados e guias de missao devem ser barrados no Controle Quebrado
    guia_en = eh_fora_de_escopo_programa(
        "Should You Help Mattia in GTA 6? VC Baby Mission, Explained",
        url="https://insider-gaming.com/should-you-help-mattia-in-gta-6-vc-baby",
        programa="Controle Quebrado",
    )
    assert guia_en == (True, "guia_detonado_controle_quebrado")

    guia_pt = eh_fora_de_escopo_programa(
        "Missão VC Baby e o dilema de Mattia em GTA 6",
        corpo="No quinto capítulo de Grand Theft Auto 6, a decisão de ajudar ou não Mattia impacta a missão.",
        programa="Controle Quebrado",
    )
    assert guia_pt == (True, "guia_detonado_controle_quebrado")

    for tit in (
        "Como desbloquear todas as armas secretas no capítulo final",
        "Como pescar peixes lendários no lago do mapa",
        "Onde encontrar todos os colecionáveis da campanha",
    ):
        assert eh_lixo_seo_rss("https://site.com/post", tit, programa="Controle Quebrado") is True

    # Materias puras de cinema/TV/anime devem ser barradas no Controle Quebrado
    for tit, url, corpo in (
        (
            "Ethan Hawke ainda se arrepende de ter recusado sucesso dos anos 90",
            "https://br.ign.com/ethan-hawke/158378/roteiro-rodovia-texas",
            "O ator comentou que jogou o roteiro fora.",
        ),
        (
            "Hayao Miyazaki, do Studio Ghibli: visão pessimista sobre o mundo",
            "https://br.ign.com/hayao-miyazaki/158375/studio-ghibli",
            "O cineasta e diretor de animação Meu Vizinho Totoro comentou sobre crianças.",
        ),
        (
            "Novo anime produzido quase integralmente por IA revive série dos anos 90",
            "https://portal.com/anime-ia-anos-90",
            "A animação feita por inteligência artificial estreia em streaming.",
        ),
        (
            "Slam Dunk causa revolta e governo de Kamakura instala banheiros públicos",
            "https://br.ign.com/slam-dunk/158377/banheiros-publicos",
            "Fãs do anime causaram transtornos em travessia de trem no Japão.",
        ),
        (
            "Sonic Races Chuck in The Angry Birds Movie 3 Teaser",
            "https://insider-gaming.com/sonic-cameo-angry-birds-movie-3-release-date",
            "Novo teaser de Angry Birds Movie 3 mostra interação entre Sonic e Chuck.",
        ),
    ):
        assert eh_fora_de_escopo_programa(tit, url=url, corpo=corpo, programa="Controle Quebrado") == (
            True,
            "fora_escopo_cinema_anime_controle_quebrado",
        )

    # Noticias reais de games continuam passando normalmente
    for tit, url, corpo in (
        (
            "Path of Exile 2 atinge marca histórica de 682 mil jogadores no Steam",
            "https://www.adrenaline.com.br/games/path-of-exile-2-lancamento-1-0/",
            "O RPG de ação da Grinding Gear Games superou recordes no PC e consoles.",
        ),
        (
            "Eiji Aonuma relembra início de carreira na Nintendo com Zelda",
            "https://www.videogameschronicle.com/news/zelda-aonuma/",
            "O produtor de The Legend of Zelda falou sobre gameplay e desenvolvimento.",
        ),
    ):
        assert eh_fora_de_escopo_programa(tit, url=url, corpo=corpo, programa="Controle Quebrado") == (False, "")
