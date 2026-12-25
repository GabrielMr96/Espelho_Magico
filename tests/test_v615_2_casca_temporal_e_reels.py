# -*- coding: utf-8 -*-
"""Testes offline de regressão do hotfix estrutural v6.15.2."""

from pathlib import Path

from espelho_magico.consolidacao import (
    ancorar_referencias_temporais_dia_anterior,
    aplicar_aliases_titulos_ptbr,
    colapsar_h3_geograficos_auxiliares,
    normalizar_e_deduplicar_giro,
    remover_cargos_obsoletos_entidades,
    remover_frase_vazada_outra_manchete,
    remover_secoes_casca_vazia,
    remover_tag_entidade_redundante_na_frase,
    sanear_mecanismo_prosa,
)
from espelho_magico.grounding import (
    _eh_cargo_obsoleto_para_entidade,
    aplicar_vinculos_entidades,
)
from espelho_magico.pipeline import _filtrar_emails_errata_atrasados
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import PROMPT_REESTRUTURACAO_LISTA, auditar_markdown_qa

ROOT = Path(__file__).resolve().parent.parent


def test_versao_v615_2():
    assert VERSAO_ORQUESTRADOR.startswith(("v6.15", "v7."))


def test_casca_vazia_promove_h3_e_preserva_estruturais():
    md_en = """# The Out of Order Dispatch #104 — Thursday, December 24, 2026

## Canadian Economic and Diplomatic Updates

### Diplomatic Outpost Strike

A Canadian diplomatic outpost in Ukraine was damaged by Russian strikes.

## Quick Picks

### Top Quick Picks

- **Telus:** CEO presented a turnaround plan.
"""
    qa_antes = auditar_markdown_qa(md_en, nome="The Out of Order Dispatch #104.md", idioma="en")
    assert any(a["codigo"] == "secao_casca_vazia" for a in qa_antes["alertas"])

    limpo = remover_secoes_casca_vazia(md_en)
    assert "## Canadian Economic and Diplomatic Updates" not in limpo
    assert "## Diplomatic Outpost Strike" in limpo
    assert "## Quick Picks" in limpo
    assert "### Top Quick Picks" in limpo


def test_colapsar_h3_geograficos_e_prompt_reestruturacao():
    md = """# Gol Contra #231 — quinta-feira, 24 de dezembro de 2026

## Conmebol divulga premiação de R$ 193 milhões ao Palmeiras

A entidade divulgou os valores finais.

**Prêmios por país (Libertadores e Sul-Americana):**

### Potências do Futebol Sul-Americano

- **Brasil:** US$ 94,685 milhões.
- **Argentina:** US$ 65,11 milhões.

### Países Andinos e do Pacífico

- **Colômbia:** US$ 24,38 milhões.

### Cone Sul e Demais Países

- **Uruguai:** US$ 16,68 milhões.
"""
    limpo = colapsar_h3_geograficos_auxiliares(md)
    assert "Potências do Futebol Sul-Americano" not in limpo
    assert "Países Andinos e do Pacífico" not in limpo
    assert "Cone Sul e Demais Países" not in limpo
    assert "Brasil:" in limpo and "Uruguai:" in limpo
    assert "Potências do Futebol Sul-Americano" in PROMPT_REESTRUTURACAO_LISTA["pt"]
    assert "geographic/thematic" in PROMPT_REESTRUTURACAO_LISTA["en"]


def test_remover_frase_vazada_outra_manchete():
    md = """# Gol Contra #231 — quinta-feira, 24 de dezembro de 2026

## Conmebol divulga premiação de R$ 193 milhões ao Palmeiras por título da Libertadores

O Palmeiras arrecadou R$ 361 milhões em premiações na temporada de 2026. No mercado de transferências, o clube informou que trará um atacante da Tanzânia para período de testes e descartou a venda de Vitor Roque (Palmeiras), manifestando a intenção de recuperar o atleta tecnicamente.

## Palmeiras mantém Vitor Roque e investe em promessas internacionais e da base

O Palmeiras definiu que não negociará o atacante Vitor Roque para 2027. Além disso, o clube trará o atacante tanzaniano Juma Abushiri para um período de testes em fevereiro.
"""
    limpo = remover_frase_vazada_outra_manchete(md)
    bloco_conmebol = limpo.split("## Palmeiras mantém Vitor Roque")[0]
    assert "atacante da Tanzânia" not in bloco_conmebol
    assert "R$ 361 milhões" in bloco_conmebol
    assert "Juma Abushiri" in limpo


def test_cargo_obsoleto_e_tag_redundante_na_frase():
    txt_mc = "Mark Carney (Special Envoy) condemned drone strikes."
    assert remover_cargos_obsoletos_entidades(txt_mc) == "Mark Carney condemned drone strikes."
    assert _eh_cargo_obsoleto_para_entidade("Mark Carney", "Special Envoy") is True
    assert _eh_cargo_obsoleto_para_entidade("Mark Carney", "Prime Minister of Canada") is False

    md_gr = "## Diplomacy\n\nMark Carney condemned the strikes."
    out_gr, _ = aplicar_vinculos_entidades(
        md_gr,
        [{"nome": "Mark Carney", "vinculo": "Special Envoy", "confianca": "alta"}],
    )
    assert "(Special Envoy)" not in out_gr

    md_red = (
        "## Palmeiras mantém Vitor Roque\n\n"
        "O Palmeiras definiu que não negociará o atacante Vitor Roque (Palmeiras) para 2027."
    )
    limpo_red = remover_tag_entidade_redundante_na_frase(md_red)
    assert "Vitor Roque (Palmeiras)" not in limpo_red
    assert "atacante Vitor Roque para 2027" in limpo_red

    # Grounding também não reinjeta `(Palmeiras)` quando já está explícito no título e período.
    md_red_limpo = "## Palmeiras mantém Vitor Roque\n\nO Palmeiras não negociará Vitor Roque para 2027."
    out_red, _ = aplicar_vinculos_entidades(
        md_red_limpo,
        [{"nome": "Vitor Roque", "vinculo": "Palmeiras", "confianca": "alta"}],
    )
    assert "Vitor Roque (Palmeiras)" not in out_red


def test_ancora_temporal_d1_e_backlog_leve():
    md_bol = """# Boletim Fora de Ordem #359 — quinta-feira, 24 de dezembro de 2026

## Rio de Janeiro sanciona taxa diária para turistas

O prefeito sancionou hoje a criação da taxa. A lei, publicada nesta quarta-feira, entrará em vigor em 2027.

## Superlua atinge auge nesta quarta-feira

O Observatório informou que a noite de hoje apresenta a maior superlua desde 2019.

## Onda de calor atinge o Brasil

Entre hoje e amanhã, os termômetros devem ultrapassar os 35 °C.
"""
    out_t = ancorar_referencias_temporais_dia_anterior(md_bol)
    assert "sancionou ontem" in out_t
    assert "na quarta-feira, 23 de dezembro" in out_t
    assert "## Superlua atingiu auge na quarta-feira, 23 de dezembro" in out_t
    assert "a noite de ontem apresentou" in out_t
    assert "Entre hoje e amanhã" in out_t

    assert aplicar_aliases_titulos_ptbr("O filme A Lenda de Zelda estreia em 2027.", idioma="pt") == (
        "O filme The Legend of Zelda estreia em 2027."
    )
    assert sanear_mecanismo_prosa("A falha atingiu múltiplos tenants na nuvem.", idioma="pt") == (
        "A falha atingiu múltiplos locatários na nuvem."
    )
    # EN nunca sofre substituição PT-BR (isolamento bidirecional).
    assert sanear_mecanismo_prosa("Multiple cloud tenants were impacted.", idioma="en") == (
        "Multiple cloud tenants were impacted."
    )

    md_giro = "## Giro Rápido\n\n- Cinema: Novo trailer confirmado.\n- **Streaming** — Série renovada.\n"
    out_giro, _ = normalizar_e_deduplicar_giro(md_giro)
    assert "- **Cinema:** Novo trailer confirmado." in out_giro
    assert "- **Streaming:** Série renovada." in out_giro


def test_trava_errata_atrasada_d1(tmp_path: Path):
    import json

    ctrl = tmp_path / "controle_edicoes.json"
    ctrl.write_text(
        json.dumps({"Gol Contra": {"numero": 230, "data": "2026-12-23"}}),
        encoding="utf-8",
    )
    emails = [
        {
            "origem": "gmail",
            "assunto": "calma, aqui estão os gols!",
            "data": "Tue, 22 Dec 2026 10:07:00 -0300",
            "conteudo_html": "<p>reenvio da edição anterior</p>",
        },
        {
            "origem": "gmail",
            "assunto": "a guerra parou para um jogo de futebol!",
            "data": "Thu, 24 Dec 2026 09:07:00 -0300",
            "conteudo_html": "<p>matéria inédita de hoje</p>",
        },
    ]
    filtrados, n_desc = _filtrar_emails_errata_atrasados(
        emails,
        titulo_base="Gol Contra",
        caminho_controle_edicoes=ctrl,
    )
    assert n_desc == 1
    assert len(filtrados) == 1
    assert "guerra parou" in filtrados[0]["assunto"]


def test_travas_novas_prompts_reels_instagram_e_unificacao():
    ig = (ROOT / "prompts" / "legenda_instagram_pt_br_universal.md").read_text(encoding="utf-8")
    reels = (ROOT / "prompts" / "video_curto_pt_br_universal.md").read_text(encoding="utf-8")
    unif = (ROOT / "espelho_magico" / "prompts" / "unificacao.md").read_text(encoding="utf-8")

    assert "1ª manchete `##` do episódio" in ig
    assert "contrapontos numéricos" in ig

    assert "atribuição nominal obrigatória" in reels
    assert "nunca infle escala, objeto ou cronologia" in reels.lower() or "custeio de aeronaves" in reels
    assert "1ª manchete (`##`)" in reels
    assert "por suspeita de" in reels and "em investigação" in reels

    assert "nesta <dia_d-1>" in unif
    assert "às HHh de hoje" in unif
