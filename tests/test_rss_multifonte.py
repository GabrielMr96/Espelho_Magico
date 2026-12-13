"""Testes offline da evolução multi-fonte RSS, blacklist SEO, watermark 24h, agrupamento pré-LLM e Gol Contra de sábado."""
import datetime
from pathlib import Path
import sys

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from espelho_magico import config
from espelho_magico.web_sources import (
    agrupar_materias_rss_pre_llm,
    aplicar_teto_global_rss,
    eh_lixo_seo_rss,
    filtrar_itens_rss_seo_e_watermark,
    ranquear_e_camadas_rss,
)


def test_feeds_rss_novos_e_gol_contra_sabado_tarde():
    assert config.FONTES_WEB["notícias de segurança"]["urls"] == [
        "https://tecnoblog.net/feed/",
        "https://manualdousuario.net/feed/",
        "https://feeds.feedburner.com/TheHackersNews",
    ]
    assert config.FONTES_WEB["notícias de games"]["urls"] == [
        "https://www.adrenaline.com.br/feed/",
        "https://br.ign.com/feed.xml",
        "https://www.videogameschronicle.com/feed/",
        "https://insider-gaming.com/feed/",
    ]
    assert config.FONTES_WEB["tns sports"]["rss_urls"] == [
        "https://trivela.com.br/feed/",
        "https://ge.globo.com/rss/ge/futebol/",
    ]
    assert config.FONTES_WEB["tns sports"]["rss_urls_sabado"] == [
        "https://trivela.com.br/feed/",
        "https://ge.globo.com/rss/ge/futebol/",
    ]
    assert config.TRIAGEM_EDITORIAL["padrao"]["max_destaques"] == 5
    assert config.TRIAGEM_EDITORIAL["padrao"]["max_giro_items"] == 10
    assert config.TRIAGEM_EDITORIAL["por_programa"]["Gol Contra"]["max_destaques"] == 4
    assert config.TRIAGEM_EDITORIAL["por_programa"]["Gol Contra"]["max_giro_items"] == 12

    sab = datetime.date(2026, 12, 12)
    assert config.programa_elegivel_na_grade("Gol Contra", data=sab, turno="manha")[0] is False
    assert config.programa_elegivel_na_grade("Gol Contra", data=sab, turno="tarde")[0] is True
    assert set(config.listar_programas_na_grade(data=sab, turno="tarde")) == {
        "Gol Contra",
        "Hackeando o Problema",
        "Controle Quebrado",
        "Pipoca Vencida",
    }


def test_blacklist_seo_watermark_24h_e_teto_10_materias():
    for tit in (
        "Guia de mouses Razer",
        "Melhor mouse em 2026",
        "Esquenta 12.12",
        "Promoções de Fim de Ano na PlayStation Store",
        "Ofertas de jogos por menos de R$ 10",
        "Guia de compras: notebooks 2026",
        "Melhores jogos do ano",
        "Onde assistir ao jogo hoje",
        "Review: Elden Ring",
        "O que tem no seu celular hoje",
    ):
        assert eh_lixo_seo_rss("https://site.com/noticia", tit) is True, f"Deveria bloquear: {tit}"
    assert eh_lixo_seo_rss("https://site.com/ofertas/ssd-barato", "SSD") is True
    assert eh_lixo_seo_rss("https://site.com/cupons/amazon", "Cupons") is True
    assert eh_lixo_seo_rss("https://site.com/guias/pc", "Guia de PC") is True
    assert eh_lixo_seo_rss("https://site.com/achados/tech", "Achados") is True
    assert eh_lixo_seo_rss("https://site.com/noticia", "Falha crítica no Chrome afeta milhões") is False

    itens = [
        {"url": "https://site.com/ofertas/1", "assunto": "Promoção", "conteudo_html": "<p>ad</p>"},
        {"url": "https://site.com/ja-lida", "assunto": "Notícia repetida", "conteudo_html": "<p>old</p>"},
    ] + [
        {"url": f"https://site.com/materia-{i}", "assunto": f"Matéria válida número {i}", "conteudo_html": f"<p>Texto {i}</p>"}
        for i in range(1, 15)
    ]

    filtrados, novas = filtrar_itens_rss_seo_e_watermark(
        itens,
        urls_vistas={"https://site.com/ja-lida"},
        max_itens=10,
    )
    assert len(filtrados) == 10
    assert len(novas) == 10
    assert all("ofertas" not in it["url"] and "ja-lida" not in it["url"] for it in filtrados)


def test_agrupamento_pre_llm_funde_mesmo_assunto_de_multiplos_feeds():
    itens = [
        {
            "assunto": "Ataque ransomware paralisa servidores da empresa Acme",
            "url": "https://tecnoblog.net/1",
            "conteudo_html": "<p>Contexto brasileiro sobre o ataque ransomware na Acme.</p>",
        },
        {
            "assunto": "Empresa Acme sofre ataque ransomware e expõe servidores",
            "url": "https://bleepingcomputer.com/2",
            "conteudo_html": "<p>Técnicos detalham CVE-2026-9999 usado contra a Acme.</p>",
        },
        {
            "assunto": "Lançamento de novo console portátil retrô chega ao mercado",
            "url": "https://adrenaline.com.br/3",
            "conteudo_html": "<p>Console custa US$ 199.</p>",
        },
    ]

    agrupados = agrupar_materias_rss_pre_llm(itens)
    assert len(agrupados) == 2
    assert agrupados[0]["fontes_agrupadas"] == 2
    assert "--- FONTE ADICIONAL:" in agrupados[0]["conteudo_html"]
    assert "Contexto brasileiro" in agrupados[0]["conteudo_html"]
    assert "CVE-2026-9999" in agrupados[0]["conteudo_html"]
    assert "console portátil retrô" in agrupados[1]["assunto"].lower()


def test_teto_global_10_blocos_com_4_feeds_e_100_mais_itens():
    itens_100 = []
    dominios = ("adrenaline.com.br", "br.ign.com", "videogameschronicle.com", "insider-gaming.com")
    for idx in range(108):
        dom = dominios[idx % 4]
        itens_100.append({
            "assunto": f"Notícia exclusiva {idx} de {dom}",
            "url": f"https://{dom}/news-{idx}",
            "conteudo_html": f"<p>Corpo {idx}</p>",
            "fontes_agrupadas": 2 if idx in (5, 42) else 1,
        })

    cortados = aplicar_teto_global_rss(itens_100, max_itens=10)
    assert len(cortados) == 10
    # Prioriza os 2 agrupados e distribui os demais entre os 4 feeds (sem monopólio)
    assert sum(1 for c in cortados if c.get("fontes_agrupadas") == 2) == 2
    dominios_presentes = {c["url"].split("/")[2] for c in cortados}
    assert len(dominios_presentes) == 4


def test_fluxo_real_coletar_feed_rss_aplica_blacklist_agrupamento_e_teto_10():
    from espelho_magico.rss_client import coletar_feed_rss

    def _montar_xml(itens_xml):
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
            "<channel><title>Feed</title>"
            + "".join(itens_xml)
            + "</channel></rss>"
        )

    def _item(tit, url, corpo):
        return (
            f"<item><title>{tit}</title><link>{url}</link>"
            "<pubDate>Thu, 10 Dec 2026 14:00:00 +0000</pubDate>"
            f"<content:encoded><![CDATA[<p>{corpo}</p>]]></content:encoded></item>"
        )

    franquias_a = ["Cyberpunk", "Zelda", "Mario", "Halo", "Kratos", "Sonic", "Minecraft", "Fortnite", "Valorant", "Starfield", "Doom", "Metroid"]
    franquias_b = ["Persona", "Metaphor", "Balatro", "Hades", "Hollow", "Silksong", "Control", "Alan", "Returnal", "Astro", "Pikmin", "Splatoon"]

    xml_feed1 = _montar_xml(
        [
            _item("Melhor mouse em 2026", "https://feed1.com/melhor-mouse", "Lixo SEO"),
            _item("Guia de Compra: teclado gamer", "https://feed1.com/guia-teclado", "Lixo SEO"),
            _item("Esquenta 12.12 com descontos", "https://feed1.com/esquenta", "Lixo SEO"),
            _item("Ataque hacker paralisa sistema bancário nacional", "https://feed1.com/ataque", "Contexto feed 1."),
        ]
        + [_item(f"{franquias_a[i]} estreia", f"https://feed1.com/a-{i}", f"Corpo A{i}") for i in range(12)]
    )
    xml_feed2 = _montar_xml(
        [
            _item("Sistema bancário nacional sofre ataque hacker grave", "https://feed2.com/ataque-2", "Detalhes feed 2."),
            _item("Ofertas de jogos por menos de R$ 10", "https://feed2.com/ofertas", "Lixo SEO"),
        ]
        + [_item(f"{franquias_b[i]} vence", f"https://feed2.com/b-{i}", f"Corpo B{i}") for i in range(12)]
    )

    def fake_get(url, **_kwargs):
        txt = xml_feed1 if "feed1.com" in url else xml_feed2
        return type("Resp", (), {"status_code": 200, "text": txt, "content": txt.encode("utf-8")})()

    cfg_rss = {
        "tipo": "rss",
        "urls": ["https://feed1.com/rss", "https://feed2.com/rss"],
        "max_paginas": 1,
        "janela_dias": 2,
    }
    emails = coletar_feed_rss(
        "notícias de games",
        "Controle Quebrado",
        cfg_rss,
        get=fake_get,
        agora=datetime.datetime(2026, 12, 10, 17, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-3))),
    )
    assert len(emails) == 1
    html_out = emails[0]["conteudo_html"]
    assert html_out.count("<article ") == 15
    assert html_out.count("[PRIORIDADE: DESTAQUE — matéria completa]") == 5
    assert html_out.count("[PRIORIDADE: GIRO RÁPIDO — 1 frase seca]") == 10
    assert "Melhor mouse em 2026" not in html_out
    assert "Guia de Compra" not in html_out
    assert "Esquenta 12.12" not in html_out
    assert "Ofertas de jogos" not in html_out
    assert "--- FONTE ADICIONAL:" in html_out
    assert "Detalhes feed 2." in html_out


def test_ranqueamento_camadas_destaques_giro_rapido_e_escopo_hackeando():
    # Filtro de escopo cruzado: games de console bloqueados no Hackeando, liberados no Controle Quebrado
    for tit_game in (
        "Jogos grátis da PlayStation Plus de dezembro",
        "PS Plus recebe clássico de corrida",
        "Xbox Game Pass ganha três indies",
        "Astro Bot vence prêmio de jogo do ano",
        "Nintendo Switch 2 ganha data de lançamento",
    ):
        assert eh_lixo_seo_rss("https://tecnoblog.net/1", tit_game, programa="Hackeando o Problema") is True
        assert eh_lixo_seo_rss("https://adrenaline.com.br/1", tit_game, programa="Controle Quebrado") is False

    # Ranqueamento: multi-fonte no topo, termos quentes acima de enchimento, top 5 DESTAQUE e demais GIRO_RAPIDO truncados
    corpo_longo = "<p>" + ("Texto detalhado sobre o ocorrido. " * 30) + "</p>"
    itens = [
        {"titulo": "Curiosidades e trilha sonora de filme", "conteudo_html": corpo_longo, "fontes_agrupadas": 1},
        {"titulo": "Nota simples de empresa local", "conteudo_html": corpo_longo, "fontes_agrupadas": 1},
        {"titulo": "Nova CVE crítica no Linux e Google", "conteudo_html": corpo_longo, "fontes_agrupadas": 1},
        {"titulo": "OpenAI anuncia modelo de IA", "conteudo_html": corpo_longo, "fontes_agrupadas": 1},
        {"titulo": "Vazamento expõe dados na Anatel", "conteudo_html": corpo_longo, "fontes_agrupadas": 1},
        {"titulo": "Microsoft corrige zero-day", "conteudo_html": corpo_longo, "fontes_agrupadas": 1},
        {"titulo": "Notícia exclusiva de dois feeds", "conteudo_html": corpo_longo, "fontes_agrupadas": 2},
    ]

    ranqueados = ranquear_e_camadas_rss(itens, titulo_base="Hackeando o Problema", max_destaques=5, max_giro_chars=450)
    assert len(ranqueados) == 7
    # Bloco multi-fonte (score >= 10) fica em 1º lugar
    assert ranqueados[0]["titulo"] == "Notícia exclusiva de dois feeds"
    assert ranqueados[0]["prioridade"] == "DESTAQUE"
    assert len(ranqueados[0]["conteudo_html"]) > 800
    # Top 5 são DESTAQUE; os 2 últimos (incluindo enchimento com score -4) são GIRO_RAPIDO truncados
    assert [r["prioridade"] for r in ranqueados] == ["DESTAQUE"] * 5 + ["GIRO_RAPIDO"] * 2
    assert ranqueados[-1]["titulo"] == "Curiosidades e trilha sonora de filme"
    assert len(ranqueados[-1]["conteudo_html"]) <= 465
    assert ranqueados[-1]["conteudo_html"].endswith("...</p>")


def test_ranqueia_antes_do_teto_15_e_vencedores_sobrevivem_como_destaque():
    from espelho_magico.validacao import sanitizar_markdown_estrutural

    corpo = "<p>" + ("Detalhes completos da noticia em questao. " * 20) + "</p>"
    nomes = [
        "Alfa", "Bravo", "Charlie", "Delta", "Eco", "Foxtrot", "Golf", "Hotel", "India", "Juliet",
        "Kilo", "Lima", "Mike", "November", "Oscar", "Papa", "Quebec", "Romeo", "Sierra", "Tango",
        "Uniform", "Victor", "Whiskey", "Xray", "Yankee",
    ]
    itens = [
        {"titulo": f"Estudio {n} confirma novidade interna", "url": f"https://site{i % 4}.com/n-{i}", "conteudo_html": corpo, "fontes_agrupadas": 1}
        for i, n in enumerate(nomes)
    ]
    # Posicao 22 (indice 21): pauta-ancora de premiacao, sem nenhum outro bonus
    itens[21] = {
        "titulo": "Vencedores do The Game Awards 2026 e Jogo do Ano",
        "url": "https://site1.com/vencedores",
        "conteudo_html": corpo,
        "fontes_agrupadas": 1,
    }
    assert len(itens) >= 25

    ranqueados = ranquear_e_camadas_rss(itens, titulo_base="Controle Quebrado")
    assert ranqueados[0]["titulo"].startswith("Vencedores do The Game Awards")
    cortados = aplicar_teto_global_rss(ranqueados, max_itens=15)
    assert len(cortados) == 15
    top5 = cortados[:5]
    assert all(c["prioridade"] == "DESTAQUE" for c in top5)
    assert any(c["titulo"].startswith("Vencedores do The Game Awards") for c in top5)
    assert all(c["prioridade"] == "GIRO_RAPIDO" for c in cortados[5:])
    assert all(len(c["conteudo_html"]) <= 465 for c in cortados[5:])

    # Pos-processamento: heading vazio (### sozinho) e removido
    limpo = sanitizar_markdown_estrutural("## Giro Rapido\n\n###\n\n- Item um com fato.\n")
    assert "###" not in limpo
    assert "- Item um com fato." in limpo
