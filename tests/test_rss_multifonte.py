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
    assert config.FONTES_WEB["tns sports"]["rss_urls_sabado"] == [
        "https://trivela.com.br/feed/",
        "https://ge.globo.com/rss/ge/futebol/",
    ]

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
    assert html_out.count("<article ") == 24
    assert "Melhor mouse em 2026" not in html_out
    assert "Guia de Compra" not in html_out
    assert "Esquenta 12.12" not in html_out
    assert "Ofertas de jogos" not in html_out
    assert "--- FONTE ADICIONAL:" in html_out
    assert "Detalhes feed 2." in html_out
