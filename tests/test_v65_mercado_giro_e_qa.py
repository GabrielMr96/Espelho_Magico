"""Testes offline da v6.5: títulos de coluna, destaques internacionais, prosa no Giro e QA unificado."""

from __future__ import annotations

import logging
from pathlib import Path

from espelho_magico import consolidacao, validacao
from espelho_magico.log import _FormatterSemMarkup, escape
from espelho_magico.pipeline import _auditar_e_contar_qa, _formatar_codigos_qa_log


def test_v65_titulo_coluna_newsletter_e_prompt():
    """Títulos genéricos de coluna de newsletter disparam aviso no QA; manchetes factuais passam limpas."""
    md_ruido = (
        "# Fechamento de Caixa #196 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## Pensei no chuveiro\n\n"
        "A Kodak disparou 20,2% ao anunciar a volta do microfilme em Nova York.\n\n"
        "## Drops\n\n"
        "O Banco Central manteve a Selic em 13,75% ao ano nesta quarta-feira.\n"
    )
    achados = consolidacao.encontrar_titulos_coluna_newsletter(md_ruido)
    assert achados == ["Pensei no chuveiro", "Drops"]

    qa_ruido = validacao.auditar_markdown_qa(
        md_ruido,
        nome="Fechamento de Caixa #196",
        idioma="pt",
        programa="Fechamento de Caixa",
    )
    avisos_col = [a for a in qa_ruido["alertas"] if a["codigo"] == "titulo_coluna_newsletter"]
    assert len(avisos_col) == 1
    assert avisos_col[0]["nivel"] == "aviso"

    md_ok = (
        "# Fechamento de Caixa #196 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## Kodak dispara 20,2% ao anunciar volta do microfilme\n\n"
        "A Kodak disparou 20,2% ao anunciar a volta do microfilme em Nova York.\n"
    )
    assert consolidacao.encontrar_titulos_coluna_newsletter(md_ok) == []
    qa_ok = validacao.auditar_markdown_qa(
        md_ok,
        nome="Fechamento de Caixa #196",
        idioma="pt",
        programa="Fechamento de Caixa",
    )
    assert not any(a["codigo"] == "titulo_coluna_newsletter" for a in qa_ok["alertas"])

    prompt_em = Path("espelho_magico/prompts/espelho_magico.md").read_text(encoding="utf-8")
    assert "ex.: `## Hoje eu aprendi`, `## Pensei no chuveiro`" not in prompt_em
    assert "Destaques internacionais" in prompt_em


def test_v65_fechamento_mercado_separa_destaques_internacionais_e_idempotente(caplog):
    """Bloco solto de ações estrangeiras após Em baixa recebe **Destaques internacionais** automaticamente."""
    md_real = (
        "# Fechamento de Caixa #196 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## Fechamento de Mercado\n\n"
        "O Ibovespa subiu 0,70% aos 163.610 pontos.\n\n"
        "- **Ibovespa:** 163.610 pontos (+0,70% no dia).\n\n"
        "**Em alta**\n"
        "- **Tenda:** R\\$ 16,42 (+11,93%), liderando o setor imobiliário.\n\n"
        "**Em baixa**\n"
        "- **Magazine Luiza:** R\\$ 8,55 (-2,95%).\n"
        "- **Vale:** R\\$ 58,20 (-1,20%), com minério de ferro pressionado.\n\n"
        "- **AMD:** alta de 9,30%, impulsionada por exportações de chips para a China.\n"
        "- **Micron:** alta de 7,87% após parceria de US\\$ 8,5 bilhões com a Apple.\n"
        "- **Stellantis:** queda de 9,60% após adiamento de pagamentos.\n"
        "- **Accenture:** queda de 3,02% antes do balanço.\n"
        "- **Rocket Lab:** queda de 5,66% na compra da Iridium.\n"
    )
    with caplog.at_level(logging.INFO):
        out = consolidacao.deduplicar_fechamento_mercado(md_real)

    assert "**Destaques internacionais**\n- **AMD:**" in out
    assert "**Em baixa**\n- **Magazine Luiza:**" in out
    assert "inserido '**Destaques internacionais**'" in caplog.text

    # Idempotência e preservação de Em baixa puro
    out2 = consolidacao.separar_destaques_internacionais_fechamento_mercado(out)
    assert out2.count("**Destaques internacionais**") == 1

    md_apenas_baixa = (
        "# Fechamento de Caixa #197\n\n"
        "## Fechamento de Mercado\n\n"
        "**Em baixa**\n"
        "- **Magazine Luiza:** R\\$ 8,55 (-2,95%).\n"
        "- **Vale:** R\\$ 58,20 (-1,20%).\n"
    )
    assert "**Destaques internacionais**" not in consolidacao.deduplicar_fechamento_mercado(md_apenas_baixa)


def test_v65_giro_paragrafo_corrido_converte_em_bullets_sem_descartar(caplog):
    """Parágrafo corrido útil em Giro Rápido > Tecnologia e IA deve virar bullets '- ' mantendo 100% do conteúdo."""
    md_prosa = (
        "# Fechamento de Caixa #196 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## Kodak dispara 20,2% ao anunciar volta do microfilme\n\n"
        "A Kodak avançou 20,2% em Nova York com foco em preservação física.\n\n"
        "## Giro Rápido\n\n"
        "### Economia\n"
        "- **Copom:** Ata indicou perda de força econômica sem previsão de cortes na Selic.\n\n"
        "### Tecnologia e IA\n\n"
        "A Nvidia lançou novos chips voltados para inferência corporativa em data centers. "
        "Além disso, a companhia prevê entregas ainda neste trimestre. "
        "A OpenAI firmou parceria com universidades europeias para pesquisa em segurança digital.\n"
    )

    with caplog.at_level(logging.INFO):
        limpo = validacao.aplicar_limpeza_estrutural_pos_auditoria(md_prosa, idioma="pt")

    assert "### Tecnologia e IA" in limpo
    assert "- A Nvidia lançou novos chips voltados para inferência corporativa em data centers. Além disso, a companhia prevê entregas ainda neste trimestre." in limpo
    assert "- A OpenAI firmou parceria com universidades europeias para pesquisa em segurança digital." in limpo
    assert validacao.detectar_giro_sem_bullets(limpo) == []
    assert "parágrafo corrido convertido em 2 bullet(s) '- ' (conteúdo preservado)" in caplog.text

    # Enquete dentro do Giro continua sendo removida com log explícito de motivo
    md_enquete_giro = (
        "# Fechamento de Caixa #196\n\n"
        "## Giro Rápido\n\n"
        "### Tecnologia e IA\n"
        "Em pesquisa realizada com os ouvintes, 72% responderam que preferem trabalhar de casa.\n"
        "A Microsoft liberou nova atualização de segurança para o Azure nesta quinta-feira.\n"
    )
    caplog.clear()
    with caplog.at_level(logging.INFO):
        conv, qtd = consolidacao.converter_paragrafos_giro_em_bullets(md_enquete_giro)
    assert qtd == 1
    assert "72% responderam" not in conv
    assert "- A Microsoft liberou nova atualização de segurança para o Azure nesta quinta-feira." in conv
    assert "removido por motivo 'enquete_ou_audiencia'" in caplog.text


def test_v65_log_motivo_limpeza_nao_vazio_e_contagem_qa_unificada():
    """Motivo da limpeza pós-auditoria não some com Rich markup e contagem QA final é única."""
    assert _formatar_codigos_qa_log([]) == "limpeza_estrutural"
    assert _formatar_codigos_qa_log([{"codigo": ""}]) == "limpeza_estrutural"
    cods = _formatar_codigos_qa_log(
        [
            {"codigo": "paragrafo_redundante_secao", "nivel": "aviso"},
            {"codigo": "giro_sem_bullets", "nivel": "erro"},
            {"codigo": "giro_sem_bullets", "nivel": "erro"},
        ]
    )
    assert cods == "giro_sem_bullets, paragrafo_redundante_secao"

    # Antes, `[cods]` em Rich era removido por Text.from_markup(); com parênteses + escape() permanece íntegro.
    msg_log = f"Limpeza pós-auditoria ({escape('Fechamento de Caixa')}): acionada para corrigir ({escape(cods)})."
    fmt = _FormatterSemMarkup("%(message)s")
    rec = logging.LogRecord("espelho_magico", logging.INFO, "", 0, msg_log, (), None)
    texto_final_log = fmt.format(rec)
    assert "giro_sem_bullets, paragrafo_redundante_secao" in texto_final_log
    assert not texto_final_log.endswith("para corrigir .")

    md = (
        "# Fechamento de Caixa #196 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## Pensei no chuveiro\n\n"
        "Texto factual curto sobre a Kodak em 2026.\n"
    )
    qa_res, qtd_erros, qtd_avisos = _auditar_e_contar_qa(
        md,
        nome="Fechamento de Caixa #196",
        idioma="pt",
        programa="Fechamento de Caixa",
        alertas_extra=[{"nivel": "erro", "codigo": "redundancia_interna", "msg": "teste"}],
    )
    assert qtd_erros == sum(1 for a in qa_res["alertas"] if a["nivel"] == "erro") == 1
    assert qtd_avisos == sum(1 for a in qa_res["alertas"] if a["nivel"] == "aviso") >= 1
