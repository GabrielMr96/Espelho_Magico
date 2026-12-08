import datetime
import io
import json
import os
import time
from types import SimpleNamespace

from google.genai import types
from google.genai.errors import APIError
from rich.console import Console

import orquestrador
from espelho_magico import config
from espelho_magico.drive_client import upload_para_drive
from espelho_magico.llm import Extrator, FalhaExtracao, GerenciadorGemini
from espelho_magico.pipeline import (
    ConfigGrupo,
    ItemStandBy,
    Opcoes,
    Pipeline,
    ResultadoGrupo,
    _limpar_cache_partes_antigo,
    buscar_edicoes_faltantes_na_web,
    desfazer_controle_fonte,
    registrar_fontes_processadas,
    sincronizar_controle_fontes_com_local,
)
from espelho_magico.ui import (
    dica_notebooklm,
    formatar_modelo_resumo,
    painel_configuracao,
    painel_standby,
    painel_status,
    renderizar_verificacao_se_preciso,
    tabela_resumo,
)
from espelho_magico.validacao import AVISO, CORRIGIDO, OK, RelatorioValidacao

_FUSO_BRT = datetime.timezone(datetime.timedelta(hours=-3))


def _render_rich(obj, width=160):
    buf = io.StringIO()
    Console(file=buf, force_terminal=False, width=width).print(obj)
    return buf.getvalue()


def _resposta_fake(texto):
    cand = SimpleNamespace(finish_reason=types.FinishReason.STOP)
    return SimpleNamespace(text=texto, candidates=[cand])


def _api_error(codigo, msg="erro"):
    return APIError(codigo, {"error": {"message": msg, "code": codigo}}, None)


class _ClienteFake:
    def __init__(self, nome, acao):
        self.nome = nome
        self._acao = acao
        self.chamadas = []
        self.models = self

    def generate_content(self, model, contents, config):
        self.chamadas.append(model)
        res = self._acao(self.nome, model)
        if isinstance(res, Exception):
            raise res
        return _resposta_fake(res)


# --- Pacote 2: Circuit Breaker, timeout curto e telemetria -------------------

def test_circuit_breaker_429_pula_chave_em_cooldown_e_reativa_apos_expirar():
    relogio = [100.0]

    def acao(chave, modelo):
        if chave == "k1" and relogio[0] < 150.0:
            raise _api_error(429, "RESOURCE_EXHAUSTED")
        return f"ok:{chave}:{modelo}"

    c1 = _ClienteFake("k1", acao)
    c2 = _ClienteFake("k2", acao)
    mapa = {"k1": c1, "k2": c2}

    g = GerenciadorGemini(
        api_keys=["k1", "k2"],
        modelos=["gemini-3.6-flash"],
        sleep=lambda _: None,
        clock=lambda: relogio[0],
        client_factory=lambda k: mapa[k],
        cooldown_429=60,
        cooldown_503=90,
    )
    # _proxima_chave começa em 1 (k2) e depois 0 (k1). Ajusta índice inicial para tentar k1 primeiro.
    g._indice = 1

    # 1ª chamada: tenta k1 (429 -> cooldown 60s), alterna para k2 (ok)
    assert g.extrair("doc1", "prompt") == "ok:k2:gemini-3.6-flash"
    assert len(c1.chamadas) == 1
    assert len(c2.chamadas) == 1

    # 2ª chamada (5s depois): mesmo que a rotação apontasse k1, k1 está em cooldown -> vai direto em k2!
    relogio[0] = 105.0
    g._indice = 1
    assert g.extrair("doc2", "prompt") == "ok:k2:gemini-3.6-flash"
    assert len(c1.chamadas) == 1  # k1 NÃO foi chamada novamente!
    assert len(c2.chamadas) == 2

    # 3ª chamada (após 61s): cooldown expirou -> volta a usar k1 normalmente!
    relogio[0] = 165.0
    g._indice = 1
    assert g.extrair("doc3", "prompt") == "ok:k1:gemini-3.6-flash"
    assert len(c1.chamadas) == 2


def test_circuit_breaker_503_duas_consecutivas_ativa_cooldown_modelo():
    relogio = [10.0]
    chamadas_m1 = [0]

    def acao(_chave, modelo):
        if modelo == "gemini-4-hydrogen":
            chamadas_m1[0] += 1
            if relogio[0] < 100.0:
                raise _api_error(503, "UNAVAILABLE")
            return "ok:m1-recuperado"
        return "ok:m2"

    cliente = _ClienteFake("k1", acao)
    g = GerenciadorGemini(
        api_keys=["k1"],
        modelos=["gemini-4-hydrogen", "gemini-3.6-flash"],
        sleep=lambda _: None,
        clock=lambda: relogio[0],
        client_factory=lambda _: cliente,
        pausa_antes_downgrade=0,
        cooldown_503=90,
    )

    # Chamada 1: m1 dá 503 (1ª falha -> ainda não entra em cooldown), cai em m2
    assert g.extrair("d1", "p") == "ok:m2"
    assert chamadas_m1[0] == 1

    # Chamada 2: m1 dá 503 de novo (2ª consecutiva -> entra em cooldown de 90s), cai em m2
    relogio[0] = 20.0
    assert g.extrair("d2", "p") == "ok:m2"
    assert chamadas_m1[0] == 2

    # Chamada 3 (30s depois): m1 está em cooldown -> pulado sem desperdiçar HTTP!
    relogio[0] = 50.0
    assert g.extrair("d3", "p") == "ok:m2"
    assert chamadas_m1[0] == 2  # zero chamadas extras em m1!

    # Chamada 4 (após 90s de cooldown): m1 volta a ser tentado e se recupera!
    relogio[0] = 115.0
    assert g.extrair("d4", "p") == "ok:m1-recuperado"
    assert chamadas_m1[0] == 3


def test_telemetria_callback_e_timeout_override_chamadas_auxiliares(tmp_path):
    eventos = []
    chamadas_timeout = []

    class GeminiMock:
        def __init__(self):
            self._cb = None
            self._usados = []
            self.n = 0

        def definir_callback_evento(self, cb):
            self._cb = cb

        def resetar_modelos_usados(self):
            self._usados = []

        def obter_modelos_usados(self):
            return list(self._usados)

        def extrair(self, conteudo, prompt, **kw):
            chamadas_timeout.append(kw.get("timeout_override"))
            self.n += 1
            if self._cb:
                self._cb("tentando", modelo="gemini-3.6-flash", chave=1, total_chaves=1)
                self._cb("ok", modelo="gemini-3.6-flash")
            self._usados.append("gemini-3.6-flash")
            if self.n == 1:
                return (
                    "# 28 de novembro de 2026\n\n"
                    "## Nova descoberta científica\n\n"
                    + ("Texto completo da matéria com muitos detalhes interessantes para o programa. " * 6)
                    + "\n\n## Segunda descoberta científica\n\nMais detalhes relevantes para a edição.\n"
                )
            return '{"anexar_ao_anterior": [], "remover_secoes_comerciais": [], "promover_subtitulos": []}'

    gm = GeminiMock()
    ext = Extrator(gemini=gm, alternativo=None, ia_padrao="gemini")
    ext.definir_callback_evento(lambda ev, **d: eventos.append(ev))
    ext.extrair("x", "y")
    assert "tentando" in eventos and "ok" in eventos
    gm.n = 0
    chamadas_timeout.clear()

    pipe = Pipeline(Opcoes(dry_run=True, max_workers=1), extrator=ext, drive_service=None, gmail_service=None)
    pipe.pasta_saida = tmp_path
    cfg = ConfigGrupo(
        chave="aidrops",
        emails=[
            {
                "id": None,
                "assunto": "aidrops: teste 1",
                "remetente": "aidrops",
                "data": "Sat, 28 Nov 2026 09:00:00 +0000",
                "conteudo_html": "<p>" + ("Texto completo da matéria com muitos detalhes interessantes para o programa. " * 6) + "</p>",
                "eh_html": True,
            },
            {
                "id": None,
                "assunto": "aidrops: teste 2",
                "remetente": "aidrops",
                "data": "Sat, 28 Nov 2026 10:00:00 +0000",
                "conteudo_html": "<p>" + ("Segunda matéria relevante para testar auditoria estrutural em lote unificado. " * 4) + "</p>",
                "eh_html": True,
            },
        ],
        titulo_base="Alucinação Sintética",
        nome_final="Alucinação Sintética #225.md",
        unificar=True,
    )
    res = pipe.executar([cfg])
    assert res[0].status == "dry"
    assert "3.6-flash" in res[0].modelo
    # 1ª chamada (extração principal) sem timeout_override; 2ª chamada (auditoria estrutural auxiliar) com GEMINI_TIMEOUT_AUX (35s)
    assert chamadas_timeout[0] is None
    assert chamadas_timeout[1] == config.GEMINI_TIMEOUT_AUX


# --- Pacote 2: Verificação web paralela + 2ª onda de pares + --so-rss --------

def test_buscar_web_paralelo_preserva_ordem_e_faz_onda2_para_par(tmp_path):
    archive_tb = '<html><body><a href="/newsletter/business/24-11-2026">24/11/2026</a></body></html>'
    post_tb = "<html><body><h1>24/11/2026</h1><p>Matéria principal de negócios de 24/11/2026.</p></body></html>"
    archive_td = '<html><body><a href="/p/edicao-segunda">Edição Segunda</a></body></html>'
    post_td = (
        '<html><head><meta property="article:published_time" content="2026-11-23T09:00:00.000Z"/></head>'
        "<body><h1>Edição Segunda</h1><p>Conteúdo exclusivo de techdrops na segunda-feira.</p></body></html>"
    )
    paginas = {
        "https://thenews.com.br/newsletter/business": archive_tb,
        "https://thenews.com.br/newsletter/business/24-11-2026": post_tb,
        "https://www.techdrops.com.br/archive": archive_td,
        "https://www.techdrops.com.br/p/edicao-segunda": post_td,
    }

    class Resp:
        def __init__(self, text, status_code=200):
            self.text = text
            self.status_code = status_code

        def raise_for_status(self):
            pass

    def fake_get(url, headers=None, timeout=20):
        base = url.split("?")[0]
        if base in paginas:
            return Resp(paginas[base])
        return Resp("", status_code=404)

    # Controle local já está em 23/11 para techdrops (sem URL salva) -> na onda 1 só tns business (24/11) é mais novo.
    # Quando tns business (terça 24/11) volta na onda 1, a onda 2 descobre que techdrops de segunda (23/11) é necessário!
    ctrl_fontes = tmp_path / "controle_fontes.json"
    ctrl_fontes.write_text(
        json.dumps({
            "techdrops": {"ultima_data": "2026-11-23", "urls": []},
            "tns business": {"ultima_data": "2026-11-20", "urls": []},
        }),
        encoding="utf-8",
    )
    fontes = {
        "techdrops": {"tipo": "beehiiv", "arquivo_url": "https://www.techdrops.com.br/archive"},
        "tns business": {"tipo": "thenews", "arquivo_url": "https://thenews.com.br/newsletter/business"},
    }
    mapa = {"techdrops": "Ata de Reunião", "tns business": "Ata de Reunião"}
    pares = [{
        "titulo": "Ata de Reunião",
        "fontes": ["tns business", "techdrops"],
        "regras_pareamento": [
            {"fonte": "tns business", "dias": [1, 3], "aguarda": "techdrops", "delta_dias": -1},
        ],
    }]

    recuperados = buscar_edicoes_faltantes_na_web(
        [],
        pasta_resultados=tmp_path,
        fontes_web=fontes,
        mapeamento=mapa,
        pares_fontes=pares,
        get=fake_get,
        caminho_controle_fontes=ctrl_fontes,
        max_workers_web=4,
    )
    # Ordem determinística preservada (techdrops primeiro, depois tns business) e onda 2 puxou techdrops!
    assert [r["fonte_chave"] for r in recuperados] == ["techdrops", "tns business"]


def test_buscar_web_so_rss_ignora_sites_e_bypassa_janela_horaria(tmp_path):
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
        "<channel><title>Games</title><item>"
        "<title>Novo Halo</title><link>https://ovicio.com.br/novo-halo/</link>"
        "<pubDate>Sat, 28 Nov 2026 12:00:00 +0000</pubDate>"
        "<content:encoded><![CDATA[<p>Detalhes do novo jogo.</p>]]></content:encoded>"
        "</item></channel></rss>"
    )
    urls_chamadas = []

    class Resp:
        status_code = 200
        text = xml
        content = xml.encode("utf-8")

        def raise_for_status(self):
            pass

    def fake_get(url, headers=None, timeout=20):
        urls_chamadas.append(url)
        return Resp()

    fontes = {
        "the news": {"tipo": "beehiiv", "arquivo_url": "https://thenewscc.beehiiv.com/archive"},
        "notícias de games": {
            "tipo": "rss",
            "urls": ["https://ovicio.com.br/category/games/feed/"],
            "hora_minima": "16:50",
            "max_paginas": 1,
            "janela_dias": 4,
            "max_por_dia": 1,
        },
    }
    mapa = {"the news": "Boletim Fora de Ordem", "notícias de games": "Controle Quebrado"}
    ctrl_fontes = tmp_path / "controle_fontes.json"
    ctrl_fontes.write_text(json.dumps({"notícias de games": {"ultima_data": "2026-11-28", "urls": []}}), encoding="utf-8")

    itens = buscar_edicoes_faltantes_na_web(
        [],
        pasta_resultados=tmp_path,
        fontes_web=fontes,
        mapeamento=mapa,
        get=fake_get,
        caminho_controle_fontes=ctrl_fontes,
        caminho_controle_noticias=tmp_path / "controle_noticias.json",
        agora=datetime.datetime(2026, 11, 28, 10, 0, tzinfo=_FUSO_BRT),
        so_rss=True,
    )
    assert len(itens) == 1
    assert itens[0]["origem"] == "rss"
    assert all("beehiiv" not in u for u in urls_chamadas)


# --- Pacote 3: Auto-sync controle_fontes, --desfazer e cache de partes -------

def test_auto_sync_controle_fontes_retrocede_quando_md_mais_recente_eh_apagado(tmp_path):
    (tmp_path / "Alucinação Sintética #224.md").write_text(
        "# Alucinação Sintética #224 — quinta-feira, 26 de novembro de 2026\n\n## Pauta\n",
        encoding="utf-8",
    )
    ctrl_path = tmp_path / "controle_fontes.json"
    registrar_fontes_processadas(
        [
            {"fonte_chave": "aidrops", "data": "Thu, 26 Nov 2026 12:00:00 +0000", "url": "https://www.aidrops.com.br/p/post-26"},
            {"fonte_chave": "aidrops", "data": "Sat, 28 Nov 2026 12:00:00 +0000", "url": "https://www.aidrops.com.br/p/post-28"},
        ],
        caminho=ctrl_path,
    )
    # Também adiciona uma fonte sem nenhum .md local -> NÃO deve ser tocada!
    dados_ini = json.loads(ctrl_path.read_text(encoding="utf-8"))
    dados_ini["peak"] = {"ultima_data": "2026-11-28", "urls": ["https://readthepeak.com/x"]}
    ctrl_path.write_text(json.dumps(dados_ini), encoding="utf-8")

    ajustes = sincronizar_controle_fontes_com_local(
        tmp_path,
        caminho_controle_fontes=ctrl_path,
        mapeamento={"aidrops": "Alucinação Sintética", "peak": "The Out of Order Dispatch"},
    )
    assert len(ajustes) == 1
    assert ajustes[0][0] == "aidrops"
    assert ajustes[0][3] == datetime.date(2026, 11, 26)

    dados_fim = json.loads(ctrl_path.read_text(encoding="utf-8"))
    assert dados_fim["aidrops"]["ultima_data"] == "2026-11-26"
    assert dados_fim["aidrops"]["urls"] == ["https://www.aidrops.com.br/p/post-26"]
    assert dados_fim["peak"]["ultima_data"] == "2026-11-28"  # intocado pois não há .md local


def test_desfazer_controle_fonte_remove_ultima_url_e_retrocede_data(tmp_path):
    ctrl_path = tmp_path / "controle_fontes.json"
    registrar_fontes_processadas(
        [
            {"fonte_chave": "the news", "data": "Fri, 27 Nov 2026 09:00:00 +0000", "url": "https://thenewscc.beehiiv.com/p/27-11"},
            {"fonte_chave": "the news", "data": "Sat, 28 Nov 2026 09:00:00 +0000", "url": "https://thenewscc.beehiiv.com/p/28-11"},
        ],
        caminho=ctrl_path,
    )
    res = desfazer_controle_fonte(
        "Boletim",
        pasta_resultados=tmp_path,
        caminho_controle_fontes=ctrl_path,
        mapeamento={"the news": "Boletim Fora de Ordem"},
    )
    assert len(res) == 1
    assert res[0]["data_anterior"] == "2026-11-28"
    assert res[0]["data_nova"] == "2026-11-27"
    assert res[0]["urls_removidas"] == ["https://thenewscc.beehiiv.com/p/28-11"]


def test_checkpoint_cache_partes_retoma_parte_ja_extraida_e_limpa_ao_concluir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MAX_CHARS_POR_CHAMADA", 900)
    monkeypatch.setattr(config, "DUPLA_PASSAGEM_REVISAO", False)
    monkeypatch.setattr("espelho_magico.pipeline.time.sleep", lambda _: None)

    bloco_a = "## Notícia Um\n\n" + ("Conteúdo longo da primeira notícia com detalhes relevantes. " * 12)
    bloco_b = "## Notícia Dois\n\n" + ("Conteúdo longo da segunda notícia com mais números e fatos. " * 12)
    conteudo = f"<documento_entrada>\n{bloco_a}\n\n{bloco_b}\n</documento_entrada>"

    chamadas = []

    class ExtratorFalhaNaParte2:
        def extrair(self, c, _p):
            chamadas.append(c)
            if len(chamadas) == 1:
                return "# 28 de novembro de 2026\n\n## Notícia Um\n\nResumo literal da parte 1."
            raise FalhaExtracao("503 na parte 2")

    pipe1 = Pipeline(Opcoes(dry_run=True), extrator=ExtratorFalhaNaParte2(), drive_service=None, gmail_service=None)
    pipe1.pasta_cache_partes = tmp_path / ".cache_partes"
    assert pipe1._extrair(conteudo, "PROMPT", "Teste") is None
    assert len(chamadas) == 2
    arquivos_cache = list(pipe1.pasta_cache_partes.glob("*.json"))
    assert len(arquivos_cache) == 1  # parte 1 salva em cache!

    # 2ª tentativa: parte 1 vem do cache, IA só é chamada para a parte 2!
    chamadas_run2 = []

    class ExtratorSucessoParte2:
        def extrair(self, c, _p):
            chamadas_run2.append(c)
            return "# 28 de novembro de 2026\n\n## Notícia Dois\n\nResumo literal da parte 2."

    pipe2 = Pipeline(Opcoes(dry_run=True), extrator=ExtratorSucessoParte2(), drive_service=None, gmail_service=None)
    pipe2.pasta_cache_partes = tmp_path / ".cache_partes"
    texto_final = pipe2._extrair(conteudo, "PROMPT", "Teste")
    assert len(chamadas_run2) == 1
    assert "Notícia Dois" in chamadas_run2[0]
    assert "Notícia Um" in texto_final and "Notícia Dois" in texto_final
    assert list(pipe2.pasta_cache_partes.glob("*.json")) == []  # cache removido após sucesso!


def test_limpar_cache_partes_antigo_remove_expirados(tmp_path):
    antigo = tmp_path / "antigo.json"
    recente = tmp_path / "recente.json"
    antigo.write_text("{}", encoding="utf-8")
    recente.write_text("{}", encoding="utf-8")
    tempo_velho = time.time() - (72 * 3600)
    os.utime(antigo, (tempo_velho, tempo_velho))

    removidos = _limpar_cache_partes_antigo(tmp_path, horas=48)
    assert removidos == 1
    assert not antigo.exists()
    assert recente.exists()


# --- Pacote 1: Drive file_id, UI limpa, resumo completo, --status e CLI ------

def test_upload_para_drive_retornar_id():
    class _Exec:
        def __init__(self, payload):
            self.payload = payload

        def execute(self, **_kw):
            return self.payload

    class _Files:
        def list(self, **_kw):
            return _Exec({"files": []})

        def create(self, **_kw):
            return _Exec({"id": "DRIVE_FILE_999"})

    service = SimpleNamespace(files=lambda: _Files())
    tmp_md = config.BASE_DIR / "README.md"
    assert upload_para_drive(service, tmp_md, "Teste #1.md", retornar_id=True) == "DRIVE_FILE_999"
    assert upload_para_drive(service, tmp_md, "Teste #1.md") is True


def test_ui_resumo_subsecoes_notebooklm_modelo_e_drive_link():
    assert "enxuto" in dica_notebooklm(8 * 1024)
    assert "Padrão" in dica_notebooklm(15 * 1024)
    assert "3.6-flash" in formatar_modelo_resumo(["gemini-3.6-flash"])
    assert "⬇" in formatar_modelo_resumo(["gemini-3.5-flash-lite"])
    assert "✨" in formatar_modelo_resumo(["gemini-3.6-flash"], houve_revisao=True)

    res = [
        ResultadoGrupo(
            nome="Pipoca Vencida #291",
            status="ok",
            mensagem="✅ ok",
            resumo="Gerado e enviado ao Drive",
            segundos=45.0,
            noticias=12,
            subsecoes=4,
            modelo="3.6-flash",
            verificacao="11 ✔",
            caracteres=18 * 1024,
            drive_id="ABC123XYZ",
        ),
        ResultadoGrupo(
            nome="Hackeando o Problema #289",
            status="ok",
            mensagem="✅ ok",
            resumo="Gerado e enviado ao Drive",
            segundos=20.0,
            noticias=3,
            modelo="4-hydrogen",
            verificacao="10 ✔ · 1 🔧",
            caracteres=6 * 1024,
        ),
    ]
    saida = _render_rich(tabela_resumo(res, 65.0), width=200)
    assert "12 (+4 sub)" in saida
    assert "NotebookLM" in saida
    assert "Padrão" in saida
    assert "enxuto" in saida
    assert "Cluster 3" in saida
    assert "3.6-flash" in saida
    assert "Drive ↗" in saida
    assert "15 notícia(s) (+4 sub)" in saida


def test_ui_standby_unificado_verificacao_compacta_e_status(tmp_path):
    # Stand by unificado (pares + RSS)
    par = ItemStandBy(
        titulo_base="Fechamento de Caixa",
        fonte_recebida="tns money",
        data_recebida=datetime.date(2026, 11, 26),
        aguardando="moneydrops",
        data_esperada=datetime.date(2026, 11, 26),
        expira_em=datetime.date(2026, 11, 27),
    )
    rss = [
        {"chave": "notícias de games", "titulo": "Controle Quebrado", "motivo": "hora", "hora_minima": "16:50", "data": datetime.date(2026, 11, 28)},
        {"chave": "notícias de entretenimento", "titulo": "Pipoca Vencida", "motivo": "diario", "hora_minima": "", "data": datetime.date(2026, 11, 28)},
    ]
    txt_sb = _render_rich(painel_standby([par], rss_standby=rss))
    assert "Fechamento de Caixa" in txt_sb
    assert "Controle Quebrado" in txt_sb and "16:50" in txt_sb
    assert "Pipoca Vencida" in txt_sb and "já extraído hoje" in txt_sb

    # Verificação compacta vs detalhada
    rel_ok = RelatorioValidacao()
    rel_ok.add("Cabeçalho", OK, "ok")
    rel_ok.add("Enquete", CORRIGIDO, "criada")
    assert renderizar_verificacao_se_preciso(rel_ok, "Teste #1", verbose=False) is None
    assert renderizar_verificacao_se_preciso(rel_ok, "Teste #1", verbose=True) is not None

    rel_aviso = RelatorioValidacao()
    rel_aviso.add("Integridade", AVISO, "faltou dado")
    assert renderizar_verificacao_se_preciso(rel_aviso, "Teste #1", verbose=False) is not None

    # Painel de configuração compacto vs verbose
    cfg_normal = _render_rich(painel_configuracao(Opcoes(verbose=False)))
    assert "fallbacks)" in cfg_normal
    cfg_verb = _render_rich(painel_configuracao(Opcoes(verbose=True)))
    assert "[VERBOSE]" in cfg_verb
    assert "gemini-flash-lite-latest" in cfg_verb

    # Painel --status
    (tmp_path / "Boletim Fora de Ordem #333.md").write_text(
        "# Boletim Fora de Ordem #333 — sábado, 28 de novembro de 2026\n", encoding="utf-8"
    )
    ctrl_not = tmp_path / "controle_noticias.json"
    ctrl_not.write_text(json.dumps({"notícias de games": {"urls": ["u1", "u2"]}}), encoding="utf-8")
    tok = tmp_path / "token.json"
    tok.write_text(json.dumps({"refresh_token": "abc"}), encoding="utf-8")

    txt_status = _render_rich(
        painel_status(
            pasta_resultados=tmp_path,
            caminho_controle_fontes=tmp_path / "controle_fontes.json",
            caminho_controle_noticias=ctrl_not,
            token_path=tok,
            cache_partes_dir=tmp_path / ".cache_partes",
            agora=datetime.datetime(2026, 11, 28, 14, 0, tzinfo=_FUSO_BRT),
        ),
        width=180,
    )
    assert "Boletim Fora de Ordem" in txt_status and "#333" in txt_status
    assert "Controle Quebrado" in txt_status and "2 URLs" in txt_status
    assert "Aguardando 16:50" in txt_status
    assert "OAuth ativo" in txt_status


def test_cli_novas_flags():
    args = orquestrador.parse_args(["--status", "--so-rss", "--desfazer", "Boletim", "-v", "--sem-som"])
    assert args.status is True
    assert args.so_rss is True
    assert args.desfazer == ["Boletim"]
    assert args.verbose is True
    assert args.sem_som is True


# --- Correções pós-auditoria (30/11) -----------------------------------------

def test_auxiliar_bloqueia_auto_split_em_504_preservando_json():
    """Chamada com permitir_auto_divisao=False deve pular para o próximo modelo em 504 em vez de fatiar o JSON."""
    chamadas = []

    def acao(_chave, modelo):
        chamadas.append(modelo)
        if modelo == "gemini-3-flash-preview":
            raise _api_error(504, "DEADLINE_EXCEEDED")
        return '{"anexar_ao_anterior": [], "remover_secoes_comerciais": [], "promover_subtitulos": []}'

    cliente = _ClienteFake("k1", acao)
    g = GerenciadorGemini(
        api_keys=["k1"],
        modelos=["gemini-3-flash-preview", "gemini-3.5-flash"],
        sleep=lambda _: None,
        client_factory=lambda _: cliente,
        pausa_antes_downgrade=0,
    )
    payload_longo = ("## Seção de exemplo\n\n" + ("Texto editorial grande. " * 25) + "\n\n") * 10
    assert len(payload_longo) > 4500

    res = g.extrair(payload_longo, "JSON", permitir_auto_divisao=False)
    assert res.startswith("{")
    assert chamadas == ["gemini-3-flash-preview", "gemini-3.5-flash"]


def test_consolidacao_nao_funde_filmes_distintos_por_bilheteria_e_normaliza_tts():
    from espelho_magico.consolidacao import (
        consolidar_secoes_mesmo_assunto_detalhado,
        sanitizar_markdown_final,
    )

    md = (
        "# 29 de novembro de 2026\n\n"
        "## Jogos Vorazes: Amanhecer na Colheita supera US$ 400 milhões na bilheteria global\n\n"
        "Jogos Vorazes somou U$ 431,7 milhões na bilheteria global com orçamento de U$ 150 milhões e "
        "faturamento forte no feriado de Ação de Graças em cartaz nos cinemas.\n\n"
        "## Ebenezer e os Fantasmas do Natal, com Johnny Depp, supera US$ 100 milhões na bilheteria global\n\n"
        "Ebenezer estrelado por Johnny Depp ultrapassou U$ 100 milhões na bilheteria global com orçamento "
        "de U$ 38 milhões sem marketing e boa margem de lucro na Paramount+.\n\n"
        "## Cara-de-Barro supera bilheteria global de Supergirl\n\n"
        "Cara-de-Barro alcançou U$ 130 milhões na bilheteria global com orçamento de U$ 40 milhões, "
        "disponível em breve no Disney+ segundo o GamesRadar+.\n"
    )
    sanitizado = sanitizar_markdown_final(md, consolidar=False)
    assert "Disney Plus" in sanitizado and "Disney+" not in sanitizado
    assert "GamesRadar Plus" in sanitizado and "GamesRadar+" not in sanitizado
    assert "Paramount Plus" in sanitizado and "Paramount+" not in sanitizado
    assert "US$ 431,7" in sanitizado and "U$ 431,7" not in sanitizado

    consolidado, info = consolidar_secoes_mesmo_assunto_detalhado(sanitizado)
    assert info["secoes_concatenadas"] == []
    assert "## Jogos Vorazes:" in consolidado
    assert "## Ebenezer e os Fantasmas do Natal" in consolidado
    assert "## Cara-de-Barro supera bilheteria global de Supergirl" in consolidado


def test_validacao_remove_bullets_teaser_sem_fato_no_giro():
    from espelho_magico.validacao import remover_ruido_residual

    md = (
        "# 30 de novembro de 2026\n\n"
        "## Giro de Notícias\n\n"
        "- **Surto de Mpox:** A Mpox dispara e novembro tem mais casos do que todos os outros meses juntos.\n"
        "- **Câncer de Próstata:** “Eu preciso fazer o toque retal?” Entenda as novas diretrizes brasileiras de rastreamento de câncer de próstata.\n"
        "- **Saúde Anal:** Hemorroidas ou câncer anal? Saiba quais são as diferenças entre as duas condições e quando procurar um médico.\n"
        "- **Ministério da Saúde:** Alexandre Padilha será mantido no cargo.\n"
    )
    limpo, removidos = remover_ruido_residual(md)
    assert removidos == 2
    assert "Surto de Mpox" in limpo
    assert "Alexandre Padilha" in limpo
    assert "toque retal" not in limpo
    assert "Hemorroidas ou câncer anal" not in limpo


def test_gemini_aplica_thinking_level_low_e_fallback_automatico_em_400():
    configs_recebidas = []

    class ClienteThinking:
        def __init__(self):
            self.models = self

        def generate_content(self, model, contents, config):
            tcfg = getattr(config, "thinking_config", None)
            configs_recebidas.append((model, tcfg))
            if model == "gemini-legado" and tcfg is not None:
                raise _api_error(400, "Thinking level LOW is not supported for this model.")
            return _resposta_fake("ok")

    g = GerenciadorGemini(
        api_keys=["k1"],
        modelos=["gemini-3-flash-preview", "gemini-legado", "gemma-4-31b-it"],
        sleep=lambda _: None,
        client_factory=lambda _: ClienteThinking(),
        thinking_level="LOW",
    )
    assert g.gerar("a", "p", "gemini-3-flash-preview") == "ok"
    assert configs_recebidas[-1][1] is not None

    # Modelo Gemma não envia thinking_config
    assert g.gerar("a", "p", "gemma-4-31b-it") == "ok"
    assert configs_recebidas[-1][1] is None

    # Modelo que rejeita thinking com 400 faz fallback automático e memoriza
    assert g.gerar("a", "p", "gemini-legado") == "ok"
    assert "gemini-legado" in g._modelos_sem_thinking
    assert configs_recebidas[-1][1] is None


def test_log_path_isolado_no_pytest_e_script_diagnostico_execucao(tmp_path):
    import importlib.util
    from espelho_magico import config

    # Fixture de conftest garante isolamento de LOG_PATH fora da raiz
    assert config.LOG_PATH.resolve() != (config.BASE_DIR / "espelho_magico.log").resolve()

    # Verifica funcionamento do script pronto da skill diagnosticar-execucao
    script_path = config.BASE_DIR / ".agents/skills/diagnosticar-execucao/scripts/diagnosticar_execucao.py"
    assert script_path.exists()
    spec = importlib.util.spec_from_file_location("diagnosticar_execucao", script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    (tmp_path / "espelho_magico.log").write_text(
        "2026-12-08 11:26:21,399 - INFO - grupo_0 - ┃ Gol Contra #217 › ▶ Iniciando Gol Contra #217.md (1 e-mail(s))\n"
        "2026-12-08 11:26:21,403 - INFO - grupo_0 - ┃ Gol Contra #217 › ➜ Processando com gemini-3-flash-preview (Chave 1/3)...\n"
        "2026-12-08 11:26:35,000 - INFO - grupo_0 - ┃ Gol Contra #217 › 🔎 Grounding de entidades (Gol Contra, rss_gemini:gemini-3.5-flash-lite): Flaco López -> (Palmeiras)\n"
        "2026-12-08 11:26:36,000 - INFO - grupo_0 - ┃ Gol Contra #217 › 💾 Salvo: Gol Contra #217.md (9,000 caracteres)\n",
        encoding="utf-8",
    )
    (tmp_path / "metricas_execucao.jsonl").write_text(
        '{"data":"2026-12-08","programa":"Gol Contra","status":"ok","segundos":42.5,"caracteres":9000,"modelo":"3-flash","verificacao":"8 ✔"}\n',
        encoding="utf-8",
    )
    execs = mod.coletar_execucoes_log(tmp_path)
    assert len(execs) == 1
    assert execs[0]["ctx"] == "Gol Contra #217"
    assert execs[0]["chamadas"] == 1
    assert execs[0]["provedor_grounding"] == "rss_gemini:gemini-3.5-flash-lite"
    assert mod.main(["--raiz", str(tmp_path), "--limite", "5"]) == 0


