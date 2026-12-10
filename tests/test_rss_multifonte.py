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
    eh_lixo_seo_rss,
    filtrar_itens_rss_seo_e_watermark,
)


def test_feeds_rss_novos_e_gol_contra_sabado_tarde():
    assert config.FONTES_WEB["notícias de segurança"]["urls"] == [
        "https://tecnoblog.net/feed/",
        "https://manualdousuario.net/feed/",
        "https://www.bleepingcomputer.com/feed/",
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
    assert eh_lixo_seo_rss("https://site.com/ofertas/ssd-barato", "SSD em promoção") is True
    assert eh_lixo_seo_rss("https://site.com/cupons/amazon", "Cupons") is True
    assert eh_lixo_seo_rss("https://site.com/guias/pc", "Guia de PC") is True
    assert eh_lixo_seo_rss("https://site.com/noticia", "Guia de compras: notebooks 2026") is True
    assert eh_lixo_seo_rss("https://site.com/noticia", "Melhores jogos do ano") is True
    assert eh_lixo_seo_rss("https://site.com/noticia", "Onde assistir ao jogo hoje") is True
    assert eh_lixo_seo_rss("https://site.com/noticia", "Review: Elden Ring") is True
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
