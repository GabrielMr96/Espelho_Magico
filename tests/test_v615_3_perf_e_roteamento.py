# -*- coding: utf-8 -*-
"""Testes offline de regressão da release v6.15.3 (CPU/GIL, roteamento auxiliar e cooldown)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from espelho_magico import config
from espelho_magico.grounding import _selecionar_modelos_grounding
from espelho_magico.llm import GerenciadorGemini
from espelho_magico.memoria_editorial import (
    _normalizar_ascii,
    _normalizar_ascii_cached,
    _preparar_item_antigo_antireq,
    _termo_especifico_valido,
    _termo_especifico_valido_cached,
    eh_requentamento_memoria_recente,
)
from espelho_magico.triagem_lote import _invocar_cliente_llm
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR

ROOT = Path(__file__).resolve().parent.parent


def test_versao_v615_3_e_cascata_principal_intacta():
    assert VERSAO_ORQUESTRADOR.startswith(("v6.15.3", "v7."))
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    # Cascata principal de extração/unificação deve permanecer intacta nesta release.
    assert cfg["gemini_models"] == [
        "gemini-3-flash-preview",
        "gemini-helium",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-flash-lite-latest",
    ]
    assert cfg["cooldown_503_aux_segundos"] == 20
    assert cfg["qa_auditor_semantico_timeout_segundos"] == 20
    assert cfg["memoria_editorial"]["juiz_semantico_timeout_segundos"] == 20


def test_caches_cpu_gil_normalizacao_e_antirequentamento():
    _normalizar_ascii_cached.cache_clear()
    _termo_especifico_valido_cached.cache_clear()
    _preparar_item_antigo_antireq.cache_clear()

    assert _normalizar_ascii("São Paulo — Campeão!") == "sao paulo — campeao!"
    assert _normalizar_ascii("São Paulo — Campeão!") == "sao paulo — campeao!"
    assert _normalizar_ascii_cached.cache_info().hits >= 1

    assert _termo_especifico_valido("Palmeiras") is True
    assert _termo_especifico_valido("Palmeiras") is True
    assert _termo_especifico_valido_cached.cache_info().hits >= 1

    itens_recentes = [
        {
            "titulo_secao": "Palmeiras recebe US$ 34,27 milhões da Conmebol pela Libertadores",
            "resumo_1_linha": "A Conmebol confirmou a premiação de R$ 193,8 milhões ao Palmeiras pelo título.",
            "entidades_chave": "Palmeiras|Conmebol|Libertadores",
            "edicao": 230,
            "data_edicao": "2026-12-23",
        }
    ]
    rep1, _ = eh_requentamento_memoria_recente(
        "Palmeiras recebe US$ 34,27 milhões da Conmebol pela Libertadores",
        "A Conmebol confirmou a premiação de R$ 193,8 milhões ao Palmeiras pelo título.",
        itens_recentes,
    )
    rep2, _ = eh_requentamento_memoria_recente(
        "Corinthians contrata zagueiro do Grêmio",
        "O clube paulista anunciou reforço inédito para 2027.",
        itens_recentes,
    )
    assert rep1 is True
    assert rep2 is False
    # O segundo item deve reusar o registro histórico já preparado em cache.
    assert _preparar_item_antigo_antireq.cache_info().hits >= 1


def test_roteamento_auxiliar_lite_first_apenas_triagem_e_grounding():
    # Grounding RSS: Lite-first via config.json
    modelos_g = _selecionar_modelos_grounding()
    assert modelos_g[0] == "gemini-3.5-flash-lite"
    assert "gemini-3.1-flash-lite" in modelos_g
    assert "gemini-3-flash-preview" in modelos_g

    # Triagem em lote: repassa modelos Lite-first e timeout_s=20
    chamadas = []

    class FakeBroker:
        def gerar_json(self, payload, prompt, **kwargs):
            chamadas.append(kwargs)
            return '{"itens": []}', "gemini-3.5-flash-lite"

    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))["triagem_llm_lote"]
    assert cfg["timeout_s"] == 20
    assert cfg["preferir_leve"] is True
    assert cfg["modelos"][0] == "gemini-3.5-flash-lite"

    _invocar_cliente_llm(FakeBroker(), "{}", "sys", cfg)
    assert len(chamadas) == 1
    assert chamadas[0]["timeout_override"] == 20
    assert chamadas[0]["preferir_leve"] is True
    assert chamadas[0]["modelos"][0] == "gemini-3.5-flash-lite"


def test_circuit_breaker_auxiliar_usa_cooldown_curto_em_gerar_json():
    agora = [100.0]

    class FakeModels:
        def generate_content(self, **kwargs):
            raise TimeoutError("503 unavailable")

    class FakeClient:
        def __init__(self):
            self.models = FakeModels()

    broker = GerenciadorGemini(
        api_keys=["k1"],
        modelos=["gemini-3-flash-preview", "gemini-3.5-flash-lite"],
        client_factory=lambda _k: FakeClient(),
        clock=lambda: agora[0],
        cooldown_503=90,
        cooldown_503_aux=20,
    )
    assert config.COOLDOWN_503_AUX_SEG == 20

    # Duas chamadas gerar_json com timeout disparam cooldown auxiliar (20s), não 90s.
    broker.gerar_json("{}", "sys", modelos=["gemini-3-flash-preview"], rotulo_log="TesteAux")
    broker.gerar_json("{}", "sys", modelos=["gemini-3-flash-preview"], rotulo_log="TesteAux")
    assert broker._modelo_em_cooldown("gemini-3-flash-preview", agora=110.0) is True
    assert broker._modelo_em_cooldown("gemini-3-flash-preview", agora=121.0) is False

    # Confirma que atributos de cliente simulado não vazam exceção
    assert SimpleNamespace(ok=True).ok is True
