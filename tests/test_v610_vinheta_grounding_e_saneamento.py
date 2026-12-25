"""Testes offline da v6.10: vinheta real, grounding (Helium/mês-ano/preservação/redundância) e saneamento."""

import datetime

from espelho_magico import config
from espelho_magico.agenda_gol import consolidar_bloco_resultados_recentes
from espelho_magico.consolidacao import (
    _eh_secao_estrutural_preservar_h3,
    _eh_subsecao_analitica,
    deduplicar_giros_contra_manchetes,
    promover_subsecoes_desconexas,
)
from espelho_magico.grounding import (
    _selecionar_modelos_grounding,
    aplicar_vinculos_entidades,
    buscar_manchetes_google_news_rss,
)
from espelho_magico.memoria_editorial import eh_requentamento_memoria_recente
from espelho_magico.prompt_renderer import (
    encontrar_placeholders_vinheta,
    renderizar_prompt_programa,
)
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import (
    detectar_futuro_data_passada,
    detectar_subsecoes_desconexas,
    detectar_titulos_coluna_newsletter,
)
from espelho_magico.web_sources import eh_fora_de_escopo_programa


def test_versao_orquestrador_v610():
    assert VERSAO_ORQUESTRADOR.startswith(("v6.", "v7."))


def test_vinheta_real_pt_br_e_en_sem_placeholders():
    dt = datetime.date(2026, 12, 18)

    pt = renderizar_prompt_programa(
        "Diagnóstico Sincero",
        numero_edicao=99,
        data_ref=dt,
        emitir_log=False,
    )
    assert "edição 99, sexta-feira, 18 de dezembro de 2026" in pt
    assert encontrar_placeholders_vinheta(pt) == []
    assert len(pt) <= 4500

    en = renderizar_prompt_programa(
        "The Out of Order Dispatch",
        numero_edicao=99,
        data_ref=dt,
        emitir_log=False,
    )
    assert "edition 99, Friday, December 18, 2026" in en
    assert encontrar_placeholders_vinheta(en) == []
    assert len(en) <= 4500


def test_grounding_helium_query_mes_ano_preserva_vinculo_e_remove_redundancia():
    # 1) Prioriza modelo leve configurado (v6.15.3: Lite-first no grounding RSS)
    assert config.GROUNDING_ENTIDADES_MODELO == "gemini-3.5-flash-lite"
    modelos_ord = _selecionar_modelos_grounding()
    assert modelos_ord[0] == "gemini-3.5-flash-lite"

    # 2) Query Google News RSS inclui mês/ano atual
    urls_capturadas = []

    def fake_fetcher(nome, url, timeout):
        urls_capturadas.append(url)
        return "<rss><channel></channel></rss>"

    buscar_manchetes_google_news_rss(
        ["Weverton"],
        fetcher=fake_fetcher,
        perfil="esportes",
        idioma="pt",
        data_referencia=datetime.date(2026, 12, 18),
    )
    assert urls_capturadas
    assert "dezembro" in urls_capturadas[0].lower() and "2026" in urls_capturadas[0]

    urls_en = []

    def fake_fetcher_en(nome, url, timeout):
        urls_en.append(url)
        return "<rss><channel></channel></rss>"

    buscar_manchetes_google_news_rss(
        ["Mark Carney"],
        fetcher=fake_fetcher_en,
        perfil="politica_macro",
        idioma="en",
        data_referencia=datetime.date(2026, 12, 18),
    )
    assert urls_en
    assert "december" in urls_en[0].lower() and "2026" in urls_en[0]

    # 3a) Conflito contextual em seção de clube único descarta vínculo da web e preserva o texto
    md_wev = "## Grêmio vence clássico\n\nO goleiro Weverton (Grêmio) fez três defesas difíceis."
    md_out, det = aplicar_vinculos_entidades(
        md_wev,
        [{"nome": "Weverton", "vinculo": "Palmeiras", "confianca": "alta"}],
    )
    assert "Weverton (Grêmio)" in md_out
    assert "Weverton (Palmeiras)" not in md_out
    assert det["ignorados_conflito_contextual"]

    # 3b) Mesmo quando ambos os clubes aparecem na seção, nunca sobrescreve vínculo já explícito no texto
    md_wev_2 = "## Palmeiras e Grêmio empatam\n\nO goleiro Weverton (Grêmio) fez três defesas difíceis."
    md_out_2, det_2 = aplicar_vinculos_entidades(
        md_wev_2,
        [{"nome": "Weverton", "vinculo": "Palmeiras", "confianca": "alta"}],
    )
    assert "Weverton (Grêmio)" in md_out_2
    assert "Weverton (Palmeiras)" not in md_out_2
    assert det_2["alertas_causalidade"]

    # 4) Ignora carimbo redundante de cargo já descrito imediatamente na própria frase
    md_red = (
        "## The Peak Editorial Expansion\n\n"
        "Launching next year, travel writer Andrew John Virtue Dobson will lead this series."
    )
    md_red_out, det_red = aplicar_vinculos_entidades(
        md_red,
        [{"nome": "Andrew John Virtue Dobson", "vinculo": "Travel Writer", "confianca": "alta"}],
    )
    assert "(Travel Writer)" not in md_red_out
    assert "Andrew John Virtue Dobson" in det_red["ignorados_ja_explicitos"]


def test_rodapes_proibidos_marcas_ia_wrappers_e_subsecao_analitica():
    md_rodape = (
        "# Ata de Reunião #140 — sábado, 19 de dezembro de 2026\n\n"
        "## Sobre o TheDrops\n\nTexto institucional.\n"
    )
    assert detectar_titulos_coluna_newsletter(md_rodape)

    for marca in ("gemini", "chatgpt", "claude", "copilot"):
        assert marca in [m.lower() for m in config.CONSOLIDACAO_MARCAS_AMPLAS_PROMOCAO_H3]

    assert _eh_secao_estrutural_preservar_h3("The Peak Editorial Expansion") is True
    md_peak = (
        "## The Peak Editorial Expansion\n\n"
        "Overview of the new columns coming next year.\n\n"
        "### Next Stop\n\n"
        "A weekly look at emerging cities and how business travelers adapt to new remote hubs.\n\n"
        "More announcements will follow in January.\n\n"
        "### Roaming Plan\n\n"
        "A travel column examining the underlying economic and consumer trends driving global tourism.\n\n"
        "It launches early next year.\n"
    )
    peak_out = promover_subsecoes_desconexas(md_peak)
    linhas_peak = [ln.strip() for ln in peak_out.splitlines()]
    assert "### Next Stop" in linhas_peak
    assert "### Roaming Plan" in linhas_peak

    assert _eh_subsecao_analitica("Os melhores desempenhos") is True
    md_abel = (
        "## Raio-x de Abel Ferreira no Palmeiras\n\n"
        "Análise da temporada do treinador no clube paulista.\n\n"
        "### Os melhores desempenhos\n\n"
        "O time somou sua melhor sequência defensiva contra rivais diretos.\n"
    )
    assert detectar_subsecoes_desconexas(md_abel) == []


def test_futuro_data_passada_ignora_passado_e_cancelamentos():
    md_ok = (
        "# Pipoca Vencida #312 — sábado, 19 de dezembro de 2026\n\n"
        "## Produção adiada\n\n"
        "A estreia estava prevista para novembro de 2026, mas foi cancelada pelos estúdios.\n"
    )
    assert detectar_futuro_data_passada(md_ok) == []


def test_escopo_controle_quebrado_permite_noticia_sobre_finais():
    bloq_ok, mot_ok = eh_fora_de_escopo_programa(
        "The Witcher 4 não vai ignorar os finais de seu antecessor",
        url="https://br.ign.com/the-witcher-4/1234/news/the-witcher-4-nao-vai-ignorar-todos-os-finais",
        corpo="A CD Projekt Red confirmou que o RPG vai respeitar todos os finais possíveis da trilogia.",
        programa="Controle Quebrado",
    )
    assert bloq_ok is False, f"Falso positivo inesperado: {mot_ok}"

    bloq_guia, _ = eh_fora_de_escopo_programa(
        "Guia: como desbloquear todos os finais de The Witcher 3",
        url="https://br.ign.com/the-witcher-3/guia/todos-os-finais",
        corpo="Passo a passo completo para liberar todos os finais possíveis.",
        programa="Controle Quebrado",
    )
    assert bloq_guia is True


def test_consolidar_resultados_normaliza_aliases_german_bundesliga_e_italian_serie_a():
    md = (
        "## RESULTADOS RECENTES (18/12/2026)\n\n"
        "### German Bundesliga\n\n"
        "- Bayern de Munique 3 x 1 Werder Bremen\n\n"
        "### Bundesliga\n\n"
        "- Bayern de Munique 3 x 1 Werder Bremen\n\n"
        "### Italian Serie A\n\n"
        "- Lecce 0 x 2 Inter de Milão\n\n"
        "### Serie A\n\n"
        "- Lecce 0 x 2 Inter de Milão\n"
    )
    consolidado = consolidar_bloco_resultados_recentes(md)
    assert consolidado.count("### Bundesliga") == 1
    assert "### German Bundesliga" not in consolidado
    assert consolidado.count("### Serie A") == 1
    assert "### Italian Serie A" not in consolidado
    assert consolidado.count("Bayern de Munique 3 x 1 Werder Bremen") == 1
    assert consolidado.count("Lecce 0 x 2 Inter de Milão") == 1


def test_poda_giro_cuba_e_dedup_bilingue_leanne():
    md_bol = (
        "# Boletim Fora de Ordem #354 — sábado, 19 de dezembro de 2026\n\n"
        "## EUA preparam operação militar em Cuba\n\n"
        "O Pentágono realiza planejamento militar de alto nível para uma possível ação em Cuba.\n\n"
        "## Giro de Notícias\n\n"
        "- **Geopolítica:** O Pentágono planeja uma possível operação militar em Cuba, dependendo de aval do governo Trump, conforme fontes da CNN.\n"
        "- **Economia:** Inflação no setor de serviços desacelerou em novembro.\n"
    )
    podado = deduplicar_giros_contra_manchetes(md_bol)
    assert "operação militar em Cuba, dependendo de aval" not in podado
    assert "Inflação no setor de serviços desacelerou em novembro." in podado

    itens_recentes = [
        {
            "origem": "secao",
            "edicao": 311,
            "data_iso": "2026-12-18",
            "titulo_secao": "'Leanne' Canceled at Netflix After Two Seasons",
            "resumo_1_linha": "Netflix canceled the comedy series Leanne starring Leanne Morgan.",
            "entidades_chave": "Leanne|Netflix",
        }
    ]
    eh_dup, _ = eh_requentamento_memoria_recente(
        "Leanne",
        "Netflix cancela a comédia Leanne após duas temporadas.",
        itens_recentes,
    )
    assert eh_dup is True
