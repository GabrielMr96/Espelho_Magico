"""Testes offline da v6.8: promoção de ### sob marca ampla e blindagem de escopo cinema/trailer no Controle Quebrado."""

from espelho_magico.consolidacao import promover_subsecoes_desconexas
from espelho_magico.web_sources import eh_fora_de_escopo_programa


def test_promove_h3_quando_unico_vinculo_entre_titulos_eh_marca_ampla_google():
    md = (
        "## Google pagará US\\$ 1 bilhão e lançará busca sem IA para escolas\n\n"
        "O Google firmou um acordo de US\\$ 1 bilhão com a FTC para criar uma versão sem IA do buscador "
        "destinada a instituições de ensino, além de responder sobre o chatbot Gemini com menores.\n\n"
        "### Google libera Gemini para dispositivos Nest e Home no Brasil\n\n"
        "O Google iniciou a distribuição da inteligência artificial Gemini para caixas de som e telas "
        "inteligentes Google Home e Nest em território brasileiro.\n\n"
        "A atualização chega em acesso antecipado ao Nest Mini e Nest Hub.\n"
    )
    resultado = promover_subsecoes_desconexas(md)
    assert "## Google libera Gemini para dispositivos Nest e Home no Brasil" in resultado
    assert "### Google libera Gemini para dispositivos Nest e Home no Brasil" not in resultado


def test_nao_promove_h3_do_mesmo_assunto_sob_google():
    md = (
        "## Google pagará US\\$ 1 bilhão e lançará busca sem IA para escolas\n\n"
        "O acordo trata de regras de busca sem IA no ensino básico dos Estados Unidos.\n\n"
        "### Impacto nas escolas públicas dos EUA\n\n"
        "Administradores de redes municipais passarão a escolher quais séries escolares terão acesso "
        "ao Modo IA e aos resumos automáticos no buscador ao longo dos próximos meses.\n\n"
        "Organizações de pais pressionaram pela mudança no sistema público de ensino.\n"
    )
    resultado = promover_subsecoes_desconexas(md)
    linhas = [ln.strip() for ln in resultado.splitlines()]
    assert "### Impacto nas escolas públicas dos EUA" in linhas
    assert "## Impacto nas escolas públicas dos EUA" not in linhas


def test_nao_promove_h3_com_referencia_anaforica_no_titulo():
    md = (
        "## Google pagará US\\$ 1 bilhão e lançará busca sem IA para escolas\n\n"
        "A decisão envolveu multa de US\\$ 1 bilhão em processo federal.\n\n"
        "### Google recorre da decisão judicial\n\n"
        "Advogados da companhia protocolaram recurso contestando parte das obrigações técnicas.\n\n"
        "O tribunal federal ainda deve analisar o pedido antes do prazo final.\n"
    )
    resultado = promover_subsecoes_desconexas(md)
    linhas = [ln.strip() for ln in resultado.splitlines()]
    assert "### Google recorre da decisão judicial" in linhas
    assert "## Google recorre da decisão judicial" not in linhas


def test_preserva_ranking_e_giro_rapido_na_promocao_h3():
    md = (
        "## Top 10 da Steam na semana\n\n"
        "Confira os jogos mais vendidos na plataforma da Valve nesta semana.\n\n"
        "### Do primeiro ao quinto lugar\n\n"
        "- **Counter-Strike 2**\n"
        "- **Path of Exile 2**\n\n"
        "## Giro Rápido\n\n"
        "### Tecnologia e IA\n\n"
        "- **OpenAI:** Novo recurso de cotas entrou em vigor nesta semana.\n"
    )
    resultado = promover_subsecoes_desconexas(md)
    linhas = [ln.strip() for ln in resultado.splitlines()]
    assert "### Do primeiro ao quinto lugar" in linhas
    assert "### Tecnologia e IA" in linhas
    assert "## Tecnologia e IA" not in linhas


def test_controle_quebrado_bloqueia_narnia_e_trailers_de_cinema_sem_palavra_filme():
    bloq_narnia, mot_narnia = eh_fora_de_escopo_programa(
        'Nárnia: "O Sobrinho do Mago" ganha novas imagens do segundo trailer',
        url="https://br.ign.com/narnia/12345/news/narnia-ganha-imagens-segundo-trailer",
        corpo="As imagens inéditas mostram o elenco da adaptação dirigida por Greta Gerwig.",
        programa="Controle Quebrado",
    )
    assert bloq_narnia is True
    assert mot_narnia == "fora_escopo_cinema_anime_controle_quebrado"

    bloq_sem_filme, mot_sem_filme = eh_fora_de_escopo_programa(
        "A Odisseia ganha segundo trailer e teaser oficial",
        url="https://br.ign.com/a-odisseia/99999/news/a-odisseia-segundo-trailer",
        corpo="O novo épico de Christopher Nolan recebeu prévia inédita hoje.",
        programa="Controle Quebrado",
    )
    assert bloq_sem_filme is True
    assert mot_sem_filme == "fora_escopo_cinema_anime_controle_quebrado"


def test_controle_quebrado_preserva_trailers_de_videogames_reais():
    casos_games = [
        (
            "Tainted Grail: A King Foretold Reveal Trailer Released",
            "https://insider-gaming.com/tainted-grail-a-king-foretold-reveal-trailer-released/",
            "O RPG de ação recebeu seu primeiro trailer de revelação para PC e consoles.",
        ),
        (
            "Path of Exile 2 ganha trailer de lançamento",
            "https://www.adrenaline.com.br/games/path-of-exile-2-trailer-lancamento/",
            "A Grinding Gear Games divulgou o trailer antes da estreia nos servidores.",
        ),
        (
            "GTA 6 ganha segundo trailer para PS5 e Xbox",
            "https://www.videogameschronicle.com/news/gta-6-second-trailer-ps5-xbox/",
            "A Rockstar apresentou novas cenas de jogabilidade do jogo.",
        ),
    ]
    for titulo, url, corpo in casos_games:
        bloqueado, motivo = eh_fora_de_escopo_programa(
            titulo,
            url=url,
            corpo=corpo,
            programa="Controle Quebrado",
        )
        assert bloqueado is False, f"Falso positivo inesperado para {titulo!r}: {motivo}"
