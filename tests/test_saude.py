from datetime import datetime, timedelta, timezone
import io
import json
from types import SimpleNamespace

import pytest
from google.genai.errors import APIError
from rich.console import Console

import orquestrador
from espelho_magico import config
from espelho_magico.llm import GerenciadorGemini
from espelho_magico.pipeline import executar_saude
from espelho_magico.rss_client import coletar_feed_rss
from espelho_magico.saude import (
    carregar_saude,
    diagnosticar_saude,
    registrar_evento_chave_gemini,
    registrar_feed_rss,
    registrar_oauth,
    registrar_qa_programa,
)
from espelho_magico.ui_terminal import UITerminal


def test_saude_arquivo_inexistente_e_corrompido_inicializa_sem_quebrar(tmp_path):
    arq = tmp_path / "saude_inexistente.json"
    estado = carregar_saude(arq)
    assert estado["feeds_rss"] == {}
    assert estado["chaves_gemini"] == {}
    assert estado["oauth"]["falhas_consecutivas"] == 0

    diag = diagnosticar_saude(arq)
    assert diag["saudavel"] is True
    assert diag["alertas"] == []
    assert not arq.exists()  # leitura passiva não deve criar arquivo em branco

    # JSON corrompido não quebra leitura e permite recuperação automática na próxima escrita
    arq.write_text("{json invalidando tudo", encoding="utf-8")
    diag_corrompido = diagnosticar_saude(arq)
    assert diag_corrompido["saudavel"] is True

    registrar_feed_rss("Tecnoblog", "https://tecnoblog.net/feed/", sucesso=True, status_http=200, caminho=arq)
    dados_salvos = json.loads(arq.read_text(encoding="utf-8"))
    assert "https://tecnoblog.net/feed/" in dados_salvos["feeds_rss"]


def test_saude_rss_congelado_falha_consecutiva_e_recuperacao_via_coletor(tmp_path):
    arq = tmp_path / "saude_rss.json"
    agora = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)

    # Feed congelado (> 3 dias sem item novo)
    registrar_feed_rss(
        "Canaltech",
        "https://canaltech.com.br/rss/",
        sucesso=True,
        status_http=200,
        data_item_mais_recente="2026-12-04",
        caminho=arq,
        agora=agora,
    )
    diag = diagnosticar_saude(arq, agora=agora)
    assert diag["saudavel"] is False
    assert any(a["categoria"] == "RSS" and a["severidade"] == "aviso" and "5 dias" in a["mensagem"] for a in diag["alertas"])

    # Feed com 2 falhas consecutivas via coletar_feed_rss
    xml_ok = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Teste</title>
      <item>
        <title>Noticia recente RSS</title>
        <link>https://exemplo.com/rss/1</link>
        <pubDate>Wed, 09 Dec 2026 11:00:00 -0300</pubDate>
        <description>Corpo completo da noticia de teste para o feed RSS.</description>
      </item>
    </channel></rss>"""

    class RespFake:
        def __init__(self, status_code, text=""):
            self.status_code = status_code
            self.text = text
            self.content = text.encode("utf-8")

    cfg_rss = {"urls": ["https://exemplo.com/feed/"], "max_paginas": 1, "janela_dias": 4}
    assert coletar_feed_rss("ex", "Fonte Exemplo", cfg_rss, get=lambda *a, **kw: RespFake(503), agora=agora) == []
    assert coletar_feed_rss("ex", "Fonte Exemplo", cfg_rss, get=lambda *a, **kw: RespFake(503), agora=agora) == []

    diag_err = diagnosticar_saude(agora=agora)
    feeds_err = {f["fonte"]: f for f in diag_err["feeds"]}
    assert feeds_err["Fonte Exemplo"]["situacao"] == "erro"
    assert feeds_err["Fonte Exemplo"]["falhas_consecutivas"] == 2
    assert any(a["categoria"] == "RSS" and a["severidade"] == "critico" and "HTTP 503" in a["mensagem"] for a in diag_err["alertas"])

    # Recuperação após 200 OK
    coletados = coletar_feed_rss("ex", "Fonte Exemplo", cfg_rss, get=lambda *a, **kw: RespFake(200, xml_ok), agora=agora)
    assert len(coletados) == 1
    diag_rec = diagnosticar_saude(agora=agora)
    feeds_rec = {f["fonte"]: f for f in diag_rec["feeds"]}
    assert feeds_rec["Fonte Exemplo"]["situacao"] == "ok"
    assert feeds_rec["Fonte Exemplo"]["falhas_consecutivas"] == 0
    assert feeds_rec["Fonte Exemplo"]["data_item_mais_recente"] == "2026-12-09"


def test_saude_chaves_gemini_429_timeout_fallback_e_segredo_nao_vazado(tmp_path, monkeypatch):
    arq = tmp_path / "saude_gemini.json"
    agora = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)

    # Evento antigo (> 24h) deve ser podado
    registrar_evento_chave_gemini(1, "429", modelo="gemini-3-flash-preview", caminho=arq, agora=agora - timedelta(hours=30))
    # 3x 429 dentro de 24h + 1 timeout + 1 fallback
    for i in range(3):
        registrar_evento_chave_gemini(1, "429", modelo="gemini-3-flash-preview", caminho=arq, agora=agora - timedelta(minutes=i + 1))
    registrar_evento_chave_gemini(1, "timeout", modelo="gemini-3-flash-preview", caminho=arq, agora=agora - timedelta(minutes=5))
    registrar_evento_chave_gemini(1, "fallback", modelo="gemini-3.5-flash-lite", caminho=arq, agora=agora - timedelta(minutes=2))

    diag = diagnosticar_saude(arq, agora=agora)
    assert diag["saudavel"] is False
    ch1 = {c["chave"]: c for c in diag["chaves"]}["chave_1"]
    assert ch1["qtd_429"] == 3
    assert ch1["qtd_timeout"] == 1
    assert ch1["qtd_fallback"] == 1
    assert any(a["categoria"] == "Gemini" and "3x 429" in a["mensagem"] for a in diag["alertas"])

    # Integração com GerenciadorGemini real garantindo zero vazamento de API key
    segredo = "AIzaSyChaveUltraSecretaParaTesteDeSaude999"

    class _FakeModels429:
        def generate_content(self, **kwargs):
            raise APIError(429, {"error": {"message": "Quota exceeded"}})

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            self.models = _FakeModels429()

    ger = GerenciadorGemini(
        api_keys=[segredo],
        modelos=["gemini-3-flash-preview", "gemini-3.5-flash-lite"],
        client_factory=lambda _k: _FakeClient(),
        timeout=5,
        sleep=lambda s: None,
    )
    with pytest.raises(Exception):
        ger.gerar("conteudo", "prompt", "gemini-3-flash-preview")

    conteudo_raw = config.SAUDE_RUNTIME_PATH.read_text(encoding="utf-8")
    assert segredo not in conteudo_raw
    assert "chave_1" in conteudo_raw


def test_saude_oauth_e_qa_recorrente(tmp_path):
    arq = tmp_path / "saude_oauth_qa.json"
    registrar_oauth(False, erro="invalid_grant", caminho=arq)
    diag = diagnosticar_saude(arq)
    assert diag["oauth"]["situacao"] == "erro"
    assert any(a["categoria"] == "OAuth" and "invalid_grant" in a["mensagem"] for a in diag["alertas"])

    registrar_oauth(True, caminho=arq)
    assert diagnosticar_saude(arq)["oauth"]["situacao"] == "ok"

    # QA com avisos em 2 execuções recentes dispara alerta recorrente
    registrar_qa_programa("Boletim Fora de Ordem", edicao=344, erros=0, avisos=1, detalhes=["[aviso] lista_longa"], caminho=arq)
    registrar_qa_programa("Boletim Fora de Ordem", edicao=345, erros=0, avisos=2, detalhes=["[aviso] lista_longa"], caminho=arq)
    diag_qa = diagnosticar_saude(arq)
    assert any(a["categoria"] == "QA" and a["severidade"] == "aviso" and "avisos recorrentes" in a["mensagem"] for a in diag_qa["alertas"])

    # Erro no QA dispara alerta crítico imediato
    registrar_qa_programa("Gol Contra", edicao=219, erros=1, avisos=0, detalhes=["[erro] h2_duplicado"], caminho=arq)
    diag_err = diagnosticar_saude(arq)
    assert any(a["categoria"] == "QA" and a["severidade"] == "critico" and "Gol Contra" in a["mensagem"] for a in diag_err["alertas"])


def test_saude_renderizacao_rich_plain_e_cli(tmp_path, capsys):
    arq = tmp_path / "saude_ui.json"
    agora = datetime(2026, 12, 9, 15, 30, tzinfo=timezone.utc)

    # 1) Saudável -> painel automático do fim da rodada NÃO polui a tela
    cons = Console(file=io.StringIO(), record=True, width=140, force_terminal=True, color_system="truecolor")
    ui_rich = UITerminal(console=cons, modo_rich=True)
    buf = io.StringIO()
    ui_plain = UITerminal(sem_ui=True, stream=buf)

    diag_ok = diagnosticar_saude(arq, agora=agora)
    ui_rich.mostrar_alertas_saude(diag_ok)
    ui_plain.mostrar_alertas_saude(diag_ok)
    assert cons.export_text().strip() == ""
    assert buf.getvalue().strip() == ""

    # 2) Com alertas -> painel automático aparece em Rich e em plain (sem ANSI)
    registrar_feed_rss("Tecnoblog", "https://tecnoblog.net/feed/", sucesso=False, status_http=502, erro="HTTP 502", caminho=arq, agora=agora)
    registrar_feed_rss("Tecnoblog", "https://tecnoblog.net/feed/", sucesso=False, status_http=502, erro="HTTP 502", caminho=arq, agora=agora)
    registrar_evento_chave_gemini(2, "429", modelo="gemini-3-flash-preview", caminho=arq, agora=agora)
    registrar_evento_chave_gemini(2, "429", modelo="gemini-3-flash-preview", caminho=arq, agora=agora)
    registrar_evento_chave_gemini(2, "429", modelo="gemini-3-flash-preview", caminho=arq, agora=agora)

    diag_ruins = diagnosticar_saude(arq, agora=agora)
    ui_rich.mostrar_alertas_saude(diag_ruins)
    ui_rich.mostrar_painel_saude_completo(diag_ruins)
    saida_rich = cons.export_text()
    assert "Alertas de Saúde" in saida_rich
    assert "Tecnoblog" in saida_rich
    assert "chave_2" in saida_rich
    assert "Chaves Gemini" in saida_rich

    ui_plain.mostrar_alertas_saude(diag_ruins)
    ui_plain.mostrar_painel_saude_completo(diag_ruins)
    saida_plain = buf.getvalue()
    assert "\x1b[" not in saida_plain
    assert "=== Alertas de Saúde do Pipeline ===" in saida_plain
    assert "Tecnoblog" in saida_plain
    assert "chave_2" in saida_plain
    assert "429=3" in saida_plain

    # 3) CLI --saude --sem-ui e parser
    capsys.readouterr()
    assert orquestrador.parse_args(["--saude"]).saude is True
    assert orquestrador.parse_args([]).saude is False
    assert executar_saude(caminho=arq, sem_ui=True) == 0
    stdout_exec = capsys.readouterr().out
    assert "\x1b[" not in stdout_exec
    assert "=== Saúde do Pipeline" in stdout_exec

    assert orquestrador.main(["--saude", "--sem-ui"]) == 0
    stdout_cli = capsys.readouterr().out
    assert "\x1b[" not in stdout_cli
    assert "Saúde do Pipeline" in stdout_cli
