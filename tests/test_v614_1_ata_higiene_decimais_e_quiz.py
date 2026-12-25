# -*- coding: utf-8 -*-
"""Testes offline do hotfix editorial v6.14.1 (Ata #141: despedida, reduplicação, ecossistema, quiz, decimais e teaser)."""

from pathlib import Path

from espelho_magico.consolidacao import (
    corrigir_titulos_gaguejados,
    encontrar_titulos_coluna_newsletter,
    limpar_despedidas_newsletter_prosa,
    normalizar_decimais_ptbr,
    sanear_termos_banidos_prosa,
)
from espelho_magico.prompt_renderer import markdown_contem_quiz, validar_todas_combinacoes_prompts
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import auditar_markdown_qa, detectar_giro_teasers_vazios

ROOT = Path(__file__).resolve().parent.parent


def test_versao_v614_1():
    assert VERSAO_ORQUESTRADOR.startswith(("v6.1", "v7."))


def test_hoje_eu_aprendi_preserva_fato_remove_despedida_e_allowlist_qa():
    md = (
        "# Ata de Reunião #141 — terça-feira, 22 de dezembro de 2026\n\n"
        "## Hoje eu aprendi\n\n"
        "Tirar férias pode diminuir o risco de um acidente cardíaco em 50% para homens e 30% para mulheres. "
        "Portanto, a equipe do Drop vai cuidar do coração e descuidar do fígado durante as próximas semanas "
        "e voltamos com tudo em janeiro, combinado? Se alguma coisa que vá acabar com a humanidade acontecer, "
        "nós viremos te avisar (ou não), do contrário, relaxa e vai curtir!\n"
    )
    limpo = limpar_despedidas_newsletter_prosa(md, idioma="pt")
    assert "Tirar férias pode diminuir o risco de um acidente cardíaco em 50% para homens e 30% para mulheres." in limpo
    assert "equipe do Drop" not in limpo
    assert "voltamos com tudo" not in limpo
    assert "relaxa e vai curtir" not in limpo

    # Trava de segurança: fato com dado objetivo e sem assinatura explícita não é apagado.
    md_fato = "## Mercado\n\nAs vendas cresceram 15% durante as próximas semanas no varejo brasileiro.\n"
    assert "15%" in limpar_despedidas_newsletter_prosa(md_fato, idioma="pt")

    assert encontrar_titulos_coluna_newsletter(limpo, programa="Ata de Reunião") == []
    qa = auditar_markdown_qa(limpo, nome="Ata de Reunião #141.md", idioma="pt", programa="Ata de Reunião")
    assert not any(a["codigo"] == "titulo_coluna_newsletter" for a in qa["alertas"])


def test_corrigir_titulos_gaguejados_preserva_reduplicacoes_idiomaticas():
    md = (
        "## Os mais mais da web tech em 2026\n\n"
        "## Novo novo projeto de de governo\n\n"
        "## Desdobramentos e desdobramentos no STF\n"
    )
    out = corrigir_titulos_gaguejados(md)
    assert "## Os mais mais da web tech em 2026" in out
    assert "## Novo projeto de governo" in out
    assert "## Desdobramentos no STF" in out


def test_sanear_ecossistema_fora_de_aspas_e_isolamento_en():
    frase = (
        'As premiações de ecossistemas mobile e do ecossistema Android cresceram, '
        'mas "ecossistema Android" citado e “ecossistemas” ficam preservados.'
    )
    out_pt = sanear_termos_banidos_prosa(frase, idioma="pt")
    assert "plataformas mobile" in out_pt
    assert "plataforma Android" in out_pt
    assert '"ecossistema Android"' in out_pt
    assert "“ecossistemas”" in out_pt

    # Isolamento EN intacto
    frase_en = "The Android ecossistema grew fast."
    assert sanear_termos_banidos_prosa(frase_en, idioma="en") == frase_en


def test_markdown_contem_quiz_estrutural():
    md_curiosidade = (
        "# Ata de Reunião #141\n\n"
        "## Curiosidade do Dia\n\n"
        "Qual era a maior empresa do mundo no século 17?\n\n"
        "- Banco da Inglaterra\n"
        "- Câmara Portuguesa\n"
        "- Companhia Holandesa das Índias Orientais\n"
        "- Companhia Francesa de Especiarias\n\n"
        "**Resposta:** Companhia Holandesa das Índias Orientais (VOC).\n"
    )
    assert markdown_contem_quiz(md_curiosidade) is True

    md_enquete = (
        "# Ata de Reunião #141\n\n"
        "## Qual seu app favorito?\n\n"
        "- Opção 1\n"
        "- Opção 2\n"
    )
    assert markdown_contem_quiz(md_enquete) is False

    md_comum = "# Ata de Reunião #141\n\n## Mercado\n\nA empresa divulgou lucro recorde no trimestre.\n"
    assert markdown_contem_quiz(md_comum) is False


def test_normalizar_decimais_ptbr_conservador_e_isolado_en():
    md = (
        "Anthropic captou US\\$ 81.3 bilhões (valuation de US\\$ 1.8 trilhão). "
        "SK Hynix US\\$ 26.5 bilhões, ChangXin US\\$ 8.6 bilhões, Cerebras US\\$ 5.55 bilhões. "
        "Boticário R\\$ 38.1 bilhões, fábrica R\\$ 1.8 bilhão, Selic em 13.75%. "
        "Casas Bahia R\\$ 4.47 bilhões. Latência de 0.081 segundo. "
        "Manter 1.000 e 15.500, versão 2.1.5, v6.14, iOS 18.2, Dictionary.com, Cars.com e https://ex.com/a/1.5."
    )
    out = normalizar_decimais_ptbr(md, idioma="pt")
    for esperado in (
        r"US\$ 81,3 bilhões",
        r"US\$ 1,8 trilhão",
        r"US\$ 26,5 bilhões",
        r"US\$ 8,6 bilhões",
        r"US\$ 5,55 bilhões",
        r"R\$ 38,1 bilhões",
        r"R\$ 1,8 bilhão",
        "13,75%",
        r"R\$ 4,47 bilhões",
        "0,081 segundo",
        "1.000",
        "15.500",
        "2.1.5",
        "v6.14",
        "iOS 18.2",
        "Dictionary.com",
        "Cars.com",
        "https://ex.com/a/1.5",
    ):
        assert esperado in out, f"Faltou '{esperado}' em: {out}"

    # Isolamento EN intacto
    en_txt = "Revenue hit $81.3 billion and rates stayed at 13.75%."
    assert normalizar_decimais_ptbr(en_txt, idioma="en") == en_txt


def test_detectar_giro_teasers_vazios_conservador():
    md = (
        "# Ata de Reunião #141\n\n"
        "## Giro Rápido\n\n"
        "### Destaques do Giro\n\n"
        "- **Habilidades de 2026:** Levantamento aponta as competências técnicas mais valorizadas no último ano.\n"
        "- **Estratégia de Elon Musk:** Estudo aplica a teoria dos jogos para analisar a influência do empresário.\n"
        "- **Geopolítica do Petróleo:** Análise visual demonstra a importância crítica do Estreito de Ormuz.\n"
        "- **Erro de Milei:** Postagem programada sobre a Copa do Mundo, esquecida pelo presidente argentino, gera repercussão nas redes sociais.\n"
        "- **Ruptura na Mídia:** Comparação de audiência entre Globo e Casimiro na Copa sinaliza mudança estrutural.\n"
        "- **Imperial Brands:** A fabricante rejeitou proposta de US\\$ 37 bilhões feita pela Altria.\n"
        "- **SAP:** A gigante alemã negocia a compra da Pigment por US\\$ 3 bilhões.\n"
    )
    achados = detectar_giro_teasers_vazios(md)
    assert len(achados) == 5
    assert "Imperial Brands" not in achados
    assert "SAP" not in achados


def test_tetos_prompts_globais_v614_1():
    esp_md = (ROOT / "espelho_magico/prompts/espelho_magico.md").read_text(encoding="utf-8")
    assert len(esp_md) <= 12000

    res = validar_todas_combinacoes_prompts()
    assert len(res) == 10
    for prog, info in res.items():
        assert info["max"] <= 4500, f"{prog} max={info['max']}"
        assert info["max_expandido"] <= 4500, f"{prog} max_expandido={info['max_expandido']}"
        assert info["max_expandido_com_quiz"] <= 4500, f"{prog} max_expandido_com_quiz={info['max_expandido_com_quiz']}"
