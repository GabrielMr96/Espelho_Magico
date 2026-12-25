# -*- coding: utf-8 -*-
"""Testes offline da v6.15: triagem semântica em lote, contrato v7.0 e guardrails check_budgets."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

from scripts.check_budgets import executar_check_budgets

from espelho_magico.pipeline import (
    aplicar_triagem_lote_rss_configs,
    arbitrar_conflitos_rss_ptbr,
)
from espelho_magico.triagem_lote import (
    aplicar_triagem_lote_itens,
    classificar_lote_triagem,
)
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR

ROOT = Path(__file__).resolve().parent.parent


def test_versao_v615():
    assert VERSAO_ORQUESTRADOR.startswith(("v6.15", "v7."))


def test_triagem_parse_valido_fence_strip_e_cache_sha256(tmp_path):
    chamadas = []

    def fake_llm(payload_json, _prompt_sistema):
        chamadas.append(json.loads(payload_json))
        resp = {
            "itens": [
                {
                    "id": "i1",
                    "escopo_ok": True,
                    "motivo_escopo": "",
                    "evergreen": False,
                    "evento_key": "Zelda Movie Trailer!",
                    "dono_sugerido": "Pipoca Vencida",
                    "destaque_score": 9,
                    "complemento_util": False,
                }
            ]
        }
        return "```json\n" + json.dumps(resp, ensure_ascii=False) + "\n```"

    cfg = {"diretorio_cache": str(tmp_path / "cache"), "usar_cache": True, "ativo": True}
    itens = [{"id": "i1", "titulo": "Trailer de Zelda", "lead": "Primeiro trailer do filme.", "data": "2026-12-22"}]

    r1 = classificar_lote_triagem("Controle Quebrado", itens, idioma="pt", cliente_llm=fake_llm, cfg=cfg)
    assert r1.fallback_acionado is False
    assert r1.chamadas_llm == 1
    assert r1.cache_hits == 0
    assert r1.classificacoes["i1"].evento_key == "zelda-movie-trailer"
    assert r1.classificacoes["i1"].destaque_score == 9
    assert r1.classificacoes["i1"].dono_sugerido == "Pipoca Vencida"

    # Segunda chamada idêntica vem 100% do cache SHA-256 sem chamar LLM.
    r2 = classificar_lote_triagem("Controle Quebrado", itens, idioma="pt", cliente_llm=fake_llm, cfg=cfg)
    assert r2.fallback_acionado is False
    assert r2.chamadas_llm == 0
    assert r2.cache_hits == 1
    assert len(chamadas) == 1


def test_triagem_rejeita_id_inventado_e_truncado_com_fallback(tmp_path):
    cfg = {"diretorio_cache": str(tmp_path / "cache"), "usar_cache": True, "ativo": True}
    itens = [
        {"id": "a", "titulo": "Notícia A", "lead": "Lead A"},
        {"id": "b", "titulo": "Notícia B", "lead": "Lead B"},
    ]

    # ID inventado.
    def llm_inventado(_p, _s):
        return json.dumps({
            "itens": [
                {"id": "a", "escopo_ok": True, "motivo_escopo": "", "evergreen": False, "evento_key": "ev-a", "dono_sugerido": None, "destaque_score": 5, "complemento_util": False},
                {"id": "fantasma", "escopo_ok": True, "motivo_escopo": "", "evergreen": False, "evento_key": "ev-x", "dono_sugerido": None, "destaque_score": 5, "complemento_util": False},
            ]
        })

    r1 = classificar_lote_triagem("Hackeando o Problema", itens, cliente_llm=llm_inventado, cfg=cfg)
    assert r1.fallback_acionado is True
    assert r1.motivo_fallback == "json_invalido"
    assert r1.classificacoes == {}

    # JSON truncado (falta 'b').
    def llm_truncado(_p, _s):
        return json.dumps({
            "itens": [
                {"id": "a", "escopo_ok": True, "motivo_escopo": "", "evergreen": False, "evento_key": "ev-a", "dono_sugerido": None, "destaque_score": 5, "complemento_util": False},
            ]
        })

    r2 = classificar_lote_triagem("Hackeando o Problema", itens, cliente_llm=llm_truncado, cfg=cfg)
    assert r2.fallback_acionado is True
    assert r2.motivo_fallback == "json_invalido"

    # Exceção de rede/timeout também aciona fallback limpo.
    def llm_timeout(_p, _s):
        raise TimeoutError("timeout simulado")

    r3 = classificar_lote_triagem("Hackeando o Problema", itens, cliente_llm=llm_timeout, cfg=cfg)
    assert r3.fallback_acionado is True
    assert r3.motivo_fallback == "erro_llm"


def test_triagem_descarte_escopo_evergreen_e_preserva_ata_alucinacao(tmp_path):
    cfg = {"diretorio_cache": str(tmp_path / "cache"), "usar_cache": False, "ativo": True}
    itens = [
        {"id": "1", "titulo": "Tutorial genérico de IA", "texto": "Guia atemporal."},
        {"id": "2", "titulo": "Jogo de futebol no estádio", "texto": "Esporte puro."},
        {"id": "3", "titulo": "Patch corrige CVE-2026-9999", "texto": "Falha crítica."},
    ]

    def fake_llm(_p, _s):
        return json.dumps({
            "itens": [
                {"id": "1", "escopo_ok": True, "motivo_escopo": "", "evergreen": True, "evento_key": "tutorial-ia", "dono_sugerido": None, "destaque_score": 3, "complemento_util": False},
                {"id": "2", "escopo_ok": False, "motivo_escopo": "esporte puro fora do escopo", "evergreen": False, "evento_key": "jogo-futebol", "dono_sugerido": None, "destaque_score": 2, "complemento_util": False},
                {"id": "3", "escopo_ok": True, "motivo_escopo": "", "evergreen": False, "evento_key": "cve-2026-9999", "dono_sugerido": None, "destaque_score": 9, "complemento_util": False},
            ]
        })

    # Em Hackeando o Problema: descarta evergreen (1) e escopo (2), preserva CVE (3).
    out_hack, st_hack = aplicar_triagem_lote_itens("Hackeando o Problema", itens, cliente_llm=fake_llm, cfg=cfg)
    assert [x["id"] for x in out_hack] == ["3"]
    assert st_hack["descartados_evergreen"] == 1
    assert st_hack["descartados_escopo"] == 1

    # Em Ata de Reunião e Alucinação Sintética: evergreen NÃO é descartado!
    for prog_protegido in ("Ata de Reunião", "Alucinação Sintética"):
        out_p, st_p = aplicar_triagem_lote_itens(prog_protegido, itens, cliente_llm=fake_llm, cfg=cfg)
        assert "1" in [x["id"] for x in out_p]
        assert st_p["descartados_evergreen"] == 0


def test_triagem_agrupamento_evento_e_isolamento_en(tmp_path):
    cfg = {"diretorio_cache": str(tmp_path / "cache"), "usar_cache": False, "ativo": True}
    itens = [
        {"id": "a", "titulo": "Zelda Trailer Curto", "conteudo_html": "<p>Teaser.</p>"},
        {"id": "b", "titulo": "Zelda Easter Eggs", "conteudo_html": "<p>Lista detalhada com 15 easter eggs.</p>"},
    ]

    def llm_agrup(_p, _s):
        return json.dumps({
            "itens": [
                {"id": "a", "escopo_ok": True, "motivo_escopo": "", "evergreen": False, "evento_key": "zelda-trailer", "dono_sugerido": "Pipoca Vencida", "destaque_score": 8, "complemento_util": False},
                {"id": "b", "escopo_ok": True, "motivo_escopo": "", "evergreen": False, "evento_key": "zelda-trailer", "dono_sugerido": "Pipoca Vencida", "destaque_score": 6, "complemento_util": True},
            ]
        })

    out, st = aplicar_triagem_lote_itens("Pipoca Vencida", itens, cliente_llm=llm_agrup, cfg=cfg, max_destaques=2)
    assert len(out) == 1
    assert st["agrupados_evento"] == 1
    assert "[Complemento editorial]" in out[0]["conteudo_html"]
    assert "15 easter eggs" in out[0]["conteudo_html"]

    # Isolamento EN: mesmo se o LLM sugerir programa PT-BR, é forçado para None.
    res_en = classificar_lote_triagem("The Out of Order Dispatch", itens, idioma="en", cliente_llm=llm_agrup, cfg=cfg)
    assert all(c.dono_sugerido is None for c in res_en.classificacoes.values())


def test_integracao_triagem_lote_rss_e_arbitragem(tmp_path):
    html_ctrl = (
        "<article><p>[PRIORIDADE: GIRO RÁPIDO]</p><h2>Zelda adaptação ganha trailer</h2><p>Teaser do filme live-action.</p></article>"
        "<hr/><article><p>[PRIORIDADE: DESTAQUE]</p><h2>Patch de jogo indie</h2><p>Correção.</p></article>"
    )
    html_pipoca = (
        "<article><p>[PRIORIDADE: GIRO RÁPIDO]</p><h2>Trailer oficial de Zelda</h2><p>Novo longa nos cinemas.</p></article>"
        "<hr/><article><p>[PRIORIDADE: DESTAQUE]</p><h2>Bilheteria do fim de semana</h2><p>Estreia forte.</p></article>"
    )
    cfg_ctrl = SimpleNamespace(chave="controle_quebrado", titulo_base="Controle Quebrado", emails=[{"origem": "rss", "conteudo_html": html_ctrl}])
    cfg_pip = SimpleNamespace(chave="pipoca_vencida", titulo_base="Pipoca Vencida", emails=[{"origem": "rss", "conteudo_html": html_pipoca}])

    def llm_pipe(payload_json, _s):
        dados = json.loads(payload_json)
        out_itens = []
        for it in dados["itens"]:
            if "Zelda" in it["titulo"]:
                out_itens.append({
                    "id": it["id"], "escopo_ok": True, "motivo_escopo": "", "evergreen": False,
                    "evento_key": "zelda-filme-trailer", "dono_sugerido": "Pipoca Vencida",
                    "destaque_score": 8, "complemento_util": False,
                })
            elif "Patch" in it["titulo"]:
                out_itens.append({
                    "id": it["id"], "escopo_ok": True, "motivo_escopo": "", "evergreen": False,
                    "evento_key": "patch-jogo-indie", "dono_sugerido": None,
                    "destaque_score": 7, "complemento_util": False,
                })
            else:
                out_itens.append({
                    "id": it["id"], "escopo_ok": True, "motivo_escopo": "", "evergreen": False,
                    "evento_key": "bilheteria-cinema-fim-semana", "dono_sugerido": None,
                    "destaque_score": 7, "complemento_util": False,
                })
        return json.dumps({"itens": out_itens})

    res_tl = aplicar_triagem_lote_rss_configs(
        [cfg_ctrl, cfg_pip],
        cliente_llm=llm_pipe,
        cfg_triagem={"diretorio_cache": str(tmp_path / "cache"), "usar_cache": False},
    )
    assert res_tl["programas"] == 2
    assert 'data-evento-key="zelda-filme-trailer"' in cfg_ctrl.emails[0]["conteudo_html"]
    assert 'data-dono-sugerido="Pipoca Vencida"' in cfg_pip.emails[0]["conteudo_html"]

    res_arb = arbitrar_conflitos_rss_ptbr([cfg_ctrl, cfg_pip])
    assert res_arb["conflitos"] == 1
    assert res_arb["removidos"][0]["dono"] == "Pipoca Vencida"


def test_contrato_schema_v7_e_adr():
    schema_path = ROOT / "schemas" / "edicao_extracao.schema.json"
    adr_path = ROOT / "docs" / "PLANO_EXTRACAO_ESTRUTURADA_V7.md"
    assert schema_path.is_file()
    assert adr_path.is_file()

    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    for campo in ("versao_schema", "data_cabecalho", "materias", "giro_rapido"):
        assert campo in schema["required"]
        assert campo in schema["properties"]
    mat_props = schema["properties"]["materias"]["items"]["properties"]
    assert "subsecoes" in mat_props
    assert "agenda" in schema["properties"] and "quiz" in schema["properties"]
    adr_txt = adr_path.read_text(encoding="utf-8")
    assert "BLOB" in adr_txt and "sqlite-vec" in adr_txt and "Editor-Chefe" in adr_txt


def test_check_budgets_ok_e_estouro_tmp(tmp_path):
    codigo, linhas = executar_check_budgets(ROOT)
    assert codigo == 0, "\n".join(linhas)

    # Simula estouro de orçamento em diretório temporário isolado.
    (tmp_path / "espelho_magico" / "prompts").mkdir(parents=True)
    for nome in ("espelho_magico.md", "espelho_magico_en.md", "unificacao.md", "unificacao_en.md", "triagem_lote.md"):
        (tmp_path / "espelho_magico" / "prompts" / nome).write_text("ok", encoding="utf-8")
    (tmp_path / "espelho_magico" / "prompts" / "espelho_magico.md").write_text("x" * 12050, encoding="utf-8")
    shutil.copytree(ROOT / "prompts", tmp_path / "prompts")
    shutil.copy2(ROOT / "config.json", tmp_path / "config.json")

    codigo_fail, linhas_fail = executar_check_budgets(tmp_path)
    assert codigo_fail != 0
    assert any("espelho_magico.md" in ln and "FALHA" in ln for ln in linhas_fail)
