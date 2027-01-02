# -*- coding: utf-8 -*-
"""Testes unitários offline do Hotfix v7.3.4-alpha.

Cobre:
1. Parser resiliente do Spotify Copy (1 bloco único `text`, sem cercas, híbrido e 2 blocos legados)
   + retry sem crase tripla aberta;
2. Filtro estatístico/idiomático em `markdown_contem_luto` (PT-BR e EN-CA);
3. Preservação de `@` em projetos técnicos (`SETI@home`, `Folding@home`, `react@19`) sem quebrar `Lum@link`.
"""

from __future__ import annotations

from pathlib import Path

from espelho_magico.consolidacao import normalizar_tts
from espelho_magico.prompt_renderer import markdown_contem_luto
from espelho_magico.spotify_copy import (
    _montar_instrucao_retry_spotify,
    extrair_blocos_spotify,
    gerar_e_salvar_copy_spotify,
    validar_saida_spotify,
)
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR

ROOT = Path(__file__).resolve().parent.parent

_TITULO_PT = "Petrobras fecha contrato de R$ 12 bilhões — Boletim Fora de Ordem #2"
_HTML_PT = (
    "<p>O acordo destrava obras no Nordeste e muda o calendário de 2027.</p>\n\n"
    "<p>Ainda falamos do ajuste fiscal em Brasília e da decisão sobre juros.</p>\n\n"
    '<p>Manda 5 estrelas no Spotify, comenta o que achou e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>'
)
_TITULO_EN = "Ottawa Announces CA$ 4 Billion Rail Upgrade — The Out of Order Dispatch #2"
_HTML_EN = (
    "<p>Commuters wait to see if delays actually drop before the next election.</p>\n\n"
    "<p>Also: US$ 1.2 billion tariff pressure returns for Ontario auto suppliers.</p>\n\n"
    "<p>Drop 5 stars, comment, and follow Central do Caos on Spotify.</p>"
)


def test_v73_4_versao():
    assert VERSAO_ORQUESTRADOR == "v7.3.4-alpha"


def test_v73_4_spotify_parser_todos_os_formatos_e_retry(tmp_path):
    # (1) Bloco único ```text padrão (PT e EN)
    resp_unico_pt = f"```text\n{_TITULO_PT}\n\n{_HTML_PT}\n```"
    assert extrair_blocos_spotify(resp_unico_pt) == (_TITULO_PT, _HTML_PT)
    assert validar_saida_spotify(resp_unico_pt, programa="Boletim Fora de Ordem", numero_edicao=2, idioma="pt")["ok"] is True

    resp_unico_en = f"```text\n{_TITULO_EN}\n\n{_HTML_EN}\n```"
    assert extrair_blocos_spotify(resp_unico_en) == (_TITULO_EN, _HTML_EN)
    assert validar_saida_spotify(resp_unico_en, programa="The Out of Order Dispatch", numero_edicao=2, idioma="en")["ok"] is True

    # (2) Saída sem cercas (Tentativa 1 real do flash-lite) e cerca aberta sem fechar
    resp_sem_cercas = f"{_TITULO_PT}\n\n{_HTML_PT}"
    assert extrair_blocos_spotify(resp_sem_cercas) == (_TITULO_PT, _HTML_PT)
    v_sc = validar_saida_spotify(resp_sem_cercas, programa="Boletim Fora de Ordem", numero_edicao=2, idioma="pt")
    assert v_sc["ok"] is True, v_sc["erros"]

    resp_cerca_aberta = f"```text\n{_TITULO_PT}\n\n{_HTML_PT}"
    assert extrair_blocos_spotify(resp_cerca_aberta) == (_TITULO_PT, _HTML_PT)

    # (3) Híbrido: Título em ```text + `<p>` soltos fora da cerca (Tentativa 2 real que causava bloco_html_ausente)
    resp_hibrido_fora = f"```text\n{_TITULO_PT}\n```\n\n{_HTML_PT}"
    assert extrair_blocos_spotify(resp_hibrido_fora) == (_TITULO_PT, _HTML_PT)
    res_hib = gerar_e_salvar_copy_spotify(
        "# Boletim Fora de Ordem T3 #2\n\n## Petrobras\n\nFato.",
        programa="Boletim Fora de Ordem",
        nome_arquivo_md="Boletim Fora de Ordem T3 #2.md",
        pasta_saida=tmp_path / "hibrido",
        chamador_llm=lambda _c, _p: (resp_hibrido_fora, "gemini-3.5-flash-lite"),
        base_dir=ROOT,
    )
    assert res_hib["sucesso"] is True
    arq_txt = Path(res_hib["caminho"]).read_text(encoding="utf-8")
    assert "```" not in arq_txt
    assert arq_txt.strip().split("\n\n")[0] == _TITULO_PT
    assert len(arq_txt.strip().split("\n\n")) == 4

    # (3b) Híbrido: 2 blocos ```text separados
    resp_dois_text = f"```text\n{_TITULO_PT}\n```\n\n```text\n{_HTML_PT}\n```"
    assert extrair_blocos_spotify(resp_dois_text) == (_TITULO_PT, _HTML_PT)

    # (4) Retrocompatibilidade com 2 blocos legados (```text + ```html)
    resp_legado = f"```text\n{_TITULO_PT}\n```\n\n```html\n{_HTML_PT}\n```"
    assert extrair_blocos_spotify(resp_legado) == (_TITULO_PT, _HTML_PT)
    assert validar_saida_spotify(resp_legado, programa="Boletim Fora de Ordem", numero_edicao=2, idioma="pt")["ok"] is True

    # Entradas inválidas continuam falhando com diagnóstico preciso
    assert extrair_blocos_spotify("sem blocos validos") == (None, None)
    assert extrair_blocos_spotify(f"```text\n{_TITULO_PT}\n```") == (_TITULO_PT, None)

    # Retry não deve conter crase tripla aberta sem fechamento na instrução
    inst_pt = _montar_instrucao_retry_spotify(
        ["bloco_html_ausente"],
        resp_sem_cercas,
        programa="Boletim Fora de Ordem",
        numero_edicao=2,
        eh_en=False,
    )
    assert inst_pt.count("```") % 2 == 0
    assert "`text`" in inst_pt

    inst_en = _montar_instrucao_retry_spotify(
        ["bloco_html_ausente"],
        resp_unico_en,
        programa="The Out of Order Dispatch",
        numero_edicao=2,
        eh_en=True,
    )
    assert inst_en.count("```") % 2 == 0
    assert "`text`" in inst_en


def test_v73_4_markdown_contem_luto_ignora_estatisticas_preserva_obito_real():
    # PT-BR: estatísticas populacionais/epidemiológicas e expressões fixas não disparam luto
    estatisticas_pt = (
        "## Reino Unido aprova lei antifumo\n\n"
        "O governo projeta evitar até 75 mil mortes anuais e reduzir 10 mil mortes por ano "
        "com a nova política de saúde pública. A taxa de mortalidade e o índice de mortes "
        "prematuras devem cair na próxima década. Debate paralelo discute pena de morte.\n"
    )
    assert markdown_contem_luto(estatisticas_pt, idioma="pt") is False

    # EN-CA: estatísticas equivalentes
    estatisticas_en = (
        "## UK Tobacco Bill\n\n"
        "Health officials estimate the ban could prevent 75,000 annual deaths and curb "
        "premature deaths per year, lowering the national death rate. Separately, courts "
        "reviewed death penalty rules and sudden-death overtime changes.\n"
    )
    assert markdown_contem_luto(estatisticas_en, idioma="en") is False

    # Óbitos reais concretos continuam disparando 100%
    assert markdown_contem_luto("A mídia iraniana confirmou a morte de Saeed Jalili.", idioma="pt") is True
    assert markdown_contem_luto("O balanço oficial indica cerca de 20 mortes decorrentes dos ataques.", idioma="pt") is True
    assert markdown_contem_luto("Em Dubai, uma pessoa morreu após destroços atingirem um prédio.", idioma="pt") is True
    assert markdown_contem_luto("Acidente fatal na rodovia deixou feridos.", idioma="pt") is True
    assert markdown_contem_luto("At least 20 deaths were confirmed in the missile strike.", idioma="en") is True

    # Edição mista (estatística + óbito real na mesma edição) DEVE disparar luto
    mista_pt = estatisticas_pt + "\n\n## Ataque no Oriente Médio\n\nUma pessoa morreu no bombardeio.\n"
    assert markdown_contem_luto(mista_pt, idioma="pt") is True
    assert markdown_contem_luto("O atleta morreu de morte súbita durante o treino.", idioma="pt") is True


def test_v73_4_normalizar_tts_preserva_arroba_tecnico_sem_quebrar_lumalink():
    texto = (
        "A comunidade Tokens4Humanity se inspirou no SETI@home, no Folding@home e no Einstein@Home. "
        "A stack usa react@19 e AI@Edge. "
        "Contato: contato@compasa.com.br e @centraldocaos.pod. "
        "Já a marca Lum@link lançou novo aparelho."
    )
    norm = normalizar_tts(texto, idioma="pt")
    assert "SETI@home" in norm
    assert "SETIahome" not in norm
    assert "Folding@home" in norm
    assert "Einstein@Home" in norm
    assert "react@19" in norm
    assert "AI@Edge" in norm
    assert "contato@compasa.com.br" in norm
    assert "@centraldocaos.pod" in norm
    assert "Lumalink" in norm
    assert "Lum@link" not in norm
