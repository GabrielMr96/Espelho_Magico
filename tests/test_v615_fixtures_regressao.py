# -*- coding: utf-8 -*-
"""Testes de regressão offline baseados em fixtures reais (tests/fixtures_episodios/)."""

import json
from pathlib import Path
from types import SimpleNamespace

from espelho_magico.consolidacao import (
    condensar_listas_longas_materia,
    corrigir_titulos_gaguejados,
    deduplicar_giros_contra_manchetes,
    limpar_despedidas_newsletter_prosa,
    normalizar_decimais_ptbr,
    promover_subsecoes_desconexas,
)
from espelho_magico.memoria_editorial import (
    deduplicar_contra_ultimos_episodios,
    eh_requentamento_memoria_recente,
    indexar_markdown_memoria,
)
from espelho_magico.pipeline import arbitrar_conflitos_rss_ptbr
from espelho_magico.prompt_renderer import markdown_contem_quiz
from espelho_magico.validacao import auditar_markdown_qa, detectar_requentamento_edicao_recente

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures_episodios"


def _carregar_fixture(nome: str) -> dict:
    return json.loads((FIXTURES_DIR / f"{nome}.json").read_text(encoding="utf-8"))


def test_fixture_sony_314_315(tmp_path):
    fx = _carregar_fixture("sony_314_315")
    db = tmp_path / "sony.db"
    ant = fx["edicao_anterior"]
    atu = fx["edicao_atual"]
    indexar_markdown_memoria(
        ant["markdown"],
        nome_arquivo=ant["nome_arquivo"],
        programa=fx["programa"],
        edicao=ant["edicao"],
        data_iso=ant["data_iso"],
        caminho_db=db,
    )
    limpo, info = deduplicar_contra_ultimos_episodios(
        atu["markdown"], programa=fx["programa"], edicao_atual=atu["edicao"], caminho_db=db
    )
    assert len(info["removidos"]) == 1
    assert "reembolso de consumidores" not in limpo
    assert "PS6" in limpo

    bul_novo = fx["bullet_atualizacao_legitima"]
    rep, _ = eh_requentamento_memoria_recente(
        bul_novo,
        bul_novo,
        [{
            "edicao": ant["edicao"],
            "data_iso": ant["data_iso"],
            "titulo_secao": "Sony é desobrigada de repassar reembolsos de tarifas a consumidores",
            "entidades_chave": "Sony | PlayStation Store",
            "resumo_1_linha": "Um juiz federal dos Estados Unidos decidiu que a Sony não precisa reembolsar clientes após a anulação de tarifas de importação.",
        }],
    )
    assert rep is False


def test_fixture_storm_3429_237_238(tmp_path):
    fx = _carregar_fixture("storm_3429_237_238")
    db = tmp_path / "storm.db"
    ant = fx["edicao_anterior"]
    indexar_markdown_memoria(
        ant["markdown"],
        nome_arquivo=ant["nome_arquivo"],
        programa=fx["programa"],
        edicao=ant["edicao"],
        data_iso=ant["data_iso"],
        caminho_db=db,
    )
    val = fx["edicao_continuacao_valida"]
    assert detectar_requentamento_edicao_recente(
        val["markdown"], programa=fx["programa"], nome=val["nome_arquivo"], caminho_db=db
    ) == []

    cop = fx["edicao_copia_pura"]
    achados = detectar_requentamento_edicao_recente(
        cop["markdown"], programa=fx["programa"], nome=cop["nome_arquivo"], caminho_db=db
    )
    assert len(achados) >= 1


def test_fixture_zelda_arbitragem():
    fx = _carregar_fixture("zelda_arbitragem")
    c_filme = fx["caso_filme_enriquecer"]
    cfg_ctrl = SimpleNamespace(
        chave="controle_quebrado",
        titulo_base="Controle Quebrado",
        emails=[{"origem": "rss", "conteudo_html": c_filme["controle_html"]}],
    )
    cfg_pipoca = SimpleNamespace(
        chave="pipoca_vencida",
        titulo_base="Pipoca Vencida",
        emails=[{"origem": "rss", "conteudo_html": c_filme["pipoca_html"]}],
    )
    res1 = arbitrar_conflitos_rss_ptbr([cfg_ctrl, cfg_pipoca])
    assert res1["conflitos"] == 1
    assert res1["removidos"][0]["dono"] == c_filme["dono_esperado"]
    assert res1["enriquecidos"] == 1
    assert "[Complemento editorial]" in cfg_pipoca.emails[0]["conteudo_html"]

    c_game = fx["caso_game_puro"]
    cg1 = SimpleNamespace(
        chave="controle_quebrado",
        titulo_base="Controle Quebrado",
        emails=[{"origem": "rss", "conteudo_html": c_game["controle_html"]}],
    )
    cg2 = SimpleNamespace(
        chave="pipoca_vencida",
        titulo_base="Pipoca Vencida",
        emails=[{"origem": "rss", "conteudo_html": c_game["pipoca_html"]}],
    )
    res2 = arbitrar_conflitos_rss_ptbr([cg1, cg2])
    assert res2["conflitos"] == 1
    assert res2["removidos"][0]["dono"] == c_game["dono_esperado"]


def test_fixture_alucinacao_97_recaps():
    fx = _carregar_fixture("alucinacao_97_recaps")
    limpo = deduplicar_giros_contra_manchetes(fx["markdown"])
    for rem in fx["remover"]:
        assert rem not in limpo
    for pres in fx["preservar"]:
        assert pres in limpo
    assert "### " not in limpo


def test_fixture_gol_contra_229_hierarquia():
    fx = _carregar_fixture("gol_contra_229_hierarquia")
    cond, info = condensar_listas_longas_materia(fx["markdown_lista_fatiada"], idioma="pt")
    assert info["listas_condensadas"] >= 1
    itens = [ln for ln in cond.splitlines() if ln.startswith("- ") and "Demais itens" not in ln]
    assert len(itens) == 8

    hier = promover_subsecoes_desconexas(fx["markdown_hierarquia"])
    for esperado in (
        "## Manchester City busca reforços para lateral e ataque",
        "## Estratégia do Liverpool",
        "## Planejamento do Chelsea",
    ):
        assert esperado in hier

    qa = auditar_markdown_qa(fx["markdown_autoconfronto"], nome="Gol Contra #229", idioma="pt", programa="Gol Contra")
    assert any(a.get("codigo") == "autoconfronto_suspeito" for a in qa.get("alertas", []))


def test_fixture_ata_141_higiene():
    fx = _carregar_fixture("ata_141_higiene")
    limpo_h = limpar_despedidas_newsletter_prosa(fx["markdown_hoje_aprendi"], idioma="pt")
    assert "50% para homens e 30% para mulheres" in limpo_h
    assert "equipe do Drop" not in limpo_h
    assert "voltamos com tudo" not in limpo_h

    limpo_red = corrigir_titulos_gaguejados(fx["markdown_reduplicacao"])
    assert "mais mais" in limpo_red
    assert "de de" not in limpo_red

    limpo_dec = normalizar_decimais_ptbr(fx["markdown_decimais"], idioma="pt")
    assert "CVSS de 7,0" in limpo_dec
    assert "US$ 1,5 bilhão" in limpo_dec
    assert "1.1.26110.10" in limpo_dec

    assert markdown_contem_quiz(fx["markdown_quiz"]) is True
