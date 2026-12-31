"""Testes automatizados (100% offline) da release v6.11."""
import datetime
from types import SimpleNamespace

from rich.console import Console

from espelho_magico import config
from espelho_magico.consolidacao import agrupar_giro_extenso_deterministico
from espelho_magico.grounding import (
    _eh_parentese_protegido_nao_vinculo,
    _selecionar_modelos_grounding,
    aplicar_vinculos_entidades,
    consultar_vinculos_rss_e_gemini,
    enriquecer_vinculos_entidades_detalhado,
    podar_vinculos_fantasmas_ancora,
    tem_evidencia_vinculo_nas_manchetes,
)
from espelho_magico.llm import GerenciadorGemini
from espelho_magico.memoria_editorial import obter_drive_id_edicao, registrar_drive_id_edicao
from espelho_magico.pipeline import ResultadoGrupo, executar_auditar
from espelho_magico.telemetry import carregar_metricas, painel_metricas, registrar_metrica
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR, _formatar_grounding_celula
from espelho_magico.validacao import auditar_prompt_edicao_qa


def _render_rich(obj):
    con = Console(width=160, force_terminal=False, color_system=None)
    with con.capture() as cap:
        con.print(obj)
    return cap.get()


def test_versao_orquestrador_v611():
    assert VERSAO_ORQUESTRADOR.startswith(("v6.", "v7."))


# --- Cadeia Gemini + Fail-fast em 503/504/timeout ----------------------------


def test_gerar_json_preserva_helium_e_fail_fast_503():
    chamadas = []

    class _FakeModels:
        def __init__(self, idx):
            self.idx = idx

        def generate_content(self, model, contents, config):
            chamadas.append((self.idx, model))
            if model == "gemini-helium":
                err = RuntimeError("503 UNAVAILABLE: This model is currently experiencing high demand.")
                err.code = 503
                raise err
            return SimpleNamespace(text='{"ok": true}')

    def _factory(key):
        idx = int(key.split("-")[-1])
        return SimpleNamespace(models=_FakeModels(idx))

    mgr = GerenciadorGemini(
        ["key-1", "key-2", "key-3"],
        ["gemini-helium", "gemini-3-flash-preview"],
        timeout=10,
        client_factory=_factory,
    )
    stats = {}
    txt, mod = mgr.gerar_json(
        "payload",
        "sistema",
        modelos=["gemini-helium", "gemini-3-flash-preview"],
        preferir_leve=False,
        estatisticas_out=stats,
    )
    assert txt == '{"ok": true}'
    assert mod == "gemini-3-flash-preview"
    # Fail-fast: apenas 1 tentativa em gemini-helium (não queimou key-2/key-3 no mesmo modelo sobrecarregado).
    assert sum(1 for _, m in chamadas if m == "gemini-helium") == 1
    assert stats["fallbacks_503"] == 1
    assert stats["modelo_usado"] == "gemini-3-flash-preview"


def test_gerar_json_rotaciona_chaves_em_429():
    chamadas = []

    class _FakeModels:
        def __init__(self, idx):
            self.idx = idx

        def generate_content(self, model, contents, config):
            chamadas.append((self.idx, model))
            if len(chamadas) == 1:
                err = RuntimeError("429 RESOURCE_EXHAUSTED quota")
                err.code = 429
                raise err
            return SimpleNamespace(text='{"ok": true}')

    def _factory(key):
        idx = int(key.split("-")[-1])
        return SimpleNamespace(models=_FakeModels(idx))

    mgr = GerenciadorGemini(
        ["key-1", "key-2"],
        ["gemini-helium"],
        timeout=10,
        client_factory=_factory,
    )
    stats = {}
    txt, mod = mgr.gerar_json(
        "payload",
        "sistema",
        modelos=["gemini-helium"],
        preferir_leve=False,
        estatisticas_out=stats,
    )
    assert txt == '{"ok": true}'
    assert mod == "gemini-helium"
    assert len(chamadas) == 2
    assert stats["fallbacks_429"] == 1


def test_selecionar_modelos_grounding_preserva_helium():
    lista_padrao = _selecionar_modelos_grounding()
    assert "gemini-helium" in lista_padrao
    assert lista_padrao[0] == config.GROUNDING_ENTIDADES_MODELO
    # Override explícito deve respeitar a ordem solicitada.
    lista_ovr = _selecionar_modelos_grounding(["gemini-3-flash-preview", "gemini-helium", "gemini-3.5-flash-lite"])
    assert lista_ovr == ["gemini-3-flash-preview", "gemini-helium", "gemini-3.5-flash-lite"]


# --- Item 1: Agrupamento determinístico no Giro Rápido -----------------------


def test_agrupar_giro_extenso_gol_contra_preserva_ordem_e_dominio():
    md = (
        "# Gol Contra #228 — sábado, 19 de dezembro de 2026\n\n"
        "## Giro Rápido\n\n"
        "- **Flamengo:** anunciou renovação de contrato do zagueiro titular.\n"
        "- **Palmeiras:** acertou amistoso de pré-temporada no interior paulista.\n"
        "- **Corinthians:** fechou patrocínio máster para a próxima temporada.\n"
        "- **Santos:** confirmou retorno de dois jovens da base ao elenco.\n"
        "- **NBA:** Celtics venceram os Bucks por 118 a 110 fora de casa.\n"
        "- **UFC:** lutador brasileiro venceu por nocaute no segundo round.\n"
        "- **F1:** equipe apresentou novo carro para os testes de inverno.\n"
        "- **Surf:** etapa decisiva da WSL acontece neste domingo no Havaí.\n"
    )
    # v7.3.1-alpha (BL-017): até 12 bullets o Giro permanece plano; acima de 12 (ou com max_bullets_sem_h3=6) agrupa.
    out_flat, stats_flat = agrupar_giro_extenso_deterministico(md, programa="Gol Contra", idioma="pt")
    assert stats_flat["secoes_agrupadas"] == 0
    out, stats = agrupar_giro_extenso_deterministico(md, programa="Gol Contra", idioma="pt", max_bullets_bloco=6)
    assert stats["secoes_agrupadas"] == 1
    assert "### Futebol Brasileiro" in out
    assert "### Outras Modalidades" in out
    # Nunca vaza rótulos fora do domínio esportivo.
    assert "Política" not in out
    assert "Economia" not in out
    # Ordem editorial 100% preservada.
    bullets = [ln for ln in out.splitlines() if ln.startswith("- **")]
    assert [b.split(":")[0] for b in bullets] == [
        "- **Flamengo",
        "- **Palmeiras",
        "- **Corinthians",
        "- **Santos",
        "- **NBA",
        "- **UFC",
        "- **F1",
        "- **Surf",
    ]


def test_agrupar_giro_noop_quando_ja_dividido_em_blocos_curtos():
    md = (
        "# Gol Contra #228 — sábado, 19 de dezembro de 2026\n\n"
        "## Giro Rápido\n\n"
        "### Futebol Brasileiro\n\n"
        "- **Flamengo:** nota 1.\n"
        "- **Palmeiras:** nota 2.\n"
        "- **Vasco:** nota 3.\n\n"
        "### Futebol Internacional\n\n"
        "- **PSG:** nota 4.\n"
        "- **Real Madrid:** nota 5.\n"
    )
    out, stats = agrupar_giro_extenso_deterministico(md, programa="Gol Contra", idioma="pt")
    assert out == md
    assert stats["secoes_agrupadas"] == 0


def test_agrupar_giro_en_usa_subtitulos_em_ingles():
    itens = "\n".join(
        f"- **Story {i}:** Concrete market update number {i} on stocks and Fed rates."
        for i in range(1, 9)
    )
    md = f"# The Out of Order Dispatch #101 — Saturday, December 19, 2026\n\n## Quick Picks\n\n{itens}\n"
    out_flat, stats_flat = agrupar_giro_extenso_deterministico(md, programa="The Out of Order Dispatch", idioma="en")
    assert stats_flat["secoes_agrupadas"] == 0
    out, stats = agrupar_giro_extenso_deterministico(
        md, programa="The Out of Order Dispatch", idioma="en", max_bullets_bloco=6
    )
    assert stats["secoes_agrupadas"] == 1
    assert "### Markets & Business" in out
    assert "Outros Destaques" not in out


# --- Item 2: Auditoria de temp_prompts no --auditar --------------------------


def test_auditar_prompt_edicao_qa_valido_e_falhas():
    md_pt = "# Gol Contra #228 — sábado, 19 de dezembro de 2026\n\n## Pauta\n\nTexto factual.\n"
    prompt_ok = (
        "Você grava o Gol Contra #228 neste sábado, 19 de dezembro de 2026.\n"
        "[APRESENTADORA (VOZ FEMININA)]: Fala.\n"
        "[APRESENTADOR (VOZ MASCULINA)]: Responde.\n"
        "Siga a Central do Caos no Spotify.\n"
    )
    assert auditar_prompt_edicao_qa(prompt_ok, nome_edicao="Gol Contra #228", md_texto=md_pt) == []

    prompt_ruim = (
        "Você grava o Boletim #999 neste [dia da semana], [data]. {RESIDUO} <div>x</div> R\\$ 10 ```code```\n"
        "[MALE HOST]: leak\n"
    )
    alertas = auditar_prompt_edicao_qa(
        prompt_ruim,
        nome_edicao="Gol Contra #228",
        md_texto=md_pt,
        limite_chars=40,
    )
    codigos = {a["codigo"] for a in alertas}
    assert "prompt_placeholder_vinheta" in codigos
    assert "prompt_acima_limite" in codigos
    assert "prompt_paridade_md" in codigos
    assert "prompt_residuo_template" in codigos
    assert "prompt_vazamento_idioma" in codigos
    assert "prompt_trava_vocal_ausente" in codigos


def test_executar_auditar_integra_prompt_temp(tmp_path):
    pasta_res = tmp_path / "resultados_markdown"
    pasta_pr = tmp_path / "temp_prompts"
    pasta_res.mkdir()
    pasta_pr.mkdir()
    (pasta_res / "Gol Contra #228.md").write_text(
        "# Gol Contra #228 — sábado, 19 de dezembro de 2026\n\n"
        "## Palmeiras fecha contratação\n\n"
        "O clube confirmou acerto com o reforço por três temporadas.\n",
        encoding="utf-8",
    )
    (pasta_pr / "Gol Contra #228.prompt.txt").write_text(
        "Edição [nº] do Gol Contra!\n[APRESENTADORA (VOZ FEMININA)]\n[APRESENTADOR (VOZ MASCULINA)]\n",
        encoding="utf-8",
    )
    rc = executar_auditar(pasta_resultados=pasta_res, pasta_prompts=pasta_pr, sem_ui=True)
    assert rc == 2


# --- Item 3: Cache drive_id no SQLite ----------------------------------------


def test_cache_drive_id_sqlite_upsert_e_consulta(tmp_path):
    db = tmp_path / "memoria_test.db"
    assert registrar_drive_id_edicao("Gol Contra", 228, "id-inicial", data_iso="2026-12-19", nome_arquivo="Gol Contra #228.md", caminho_db=db)
    assert obter_drive_id_edicao("Gol Contra", 228, caminho_db=db) == "id-inicial"
    assert registrar_drive_id_edicao("Gol Contra", 228, "id-atualizado", caminho_db=db)
    assert obter_drive_id_edicao("Gol Contra", 228, caminho_db=db) == "id-atualizado"
    assert obter_drive_id_edicao("Gol Contra", 999, caminho_db=db) == ""


# --- Item 4: Poda de cargos redundantes na âncora ----------------------------


def test_podar_vinculos_remove_cargo_redundante_da_ancora():
    md = (
        "# Boletim Fora de Ordem #355 — sábado, 19 de dezembro de 2026\n\n"
        "> **Vínculos confirmados (19/12/2026):** Marco Rubio (Secretário de Estado dos EUA).\n\n"
        "## Diplomacia\n\n"
        "O secretário de Estado dos EUA, Marco Rubio, afirmou que as conversas continuam.\n"
    )
    limpo, removidos = podar_vinculos_fantasmas_ancora(md)
    assert removidos == ["Marco Rubio (Secretário de Estado dos EUA)"]
    assert "Vínculos confirmados" not in limpo


# --- Item 5: Telemetria de Grounding -----------------------------------------


def test_telemetria_grounding_ui_e_metricas(tmp_path):
    res = ResultadoGrupo(
        nome="Gol Contra #228",
        status="ok",
        mensagem="ok",
        segundos=45.0,
        caracteres=16000,
        modelo="3-flash",
        grounding_injetados=2,
        grounding_corrigidos=0,
        grounding_resumo="+2",
        grounding_modelo="gemini-helium",
        grounding_segundos=3.2,
        grounding_candidatos=8,
        grounding_descartados_evidencia=1,
        grounding_fallbacks_429=1,
    )
    assert _formatar_grounding_celula(res) == "+2 · helium 3,2s"

    arq = tmp_path / "metricas.jsonl"
    reg = registrar_metrica(res, caminho=arq, agora=datetime.datetime(2026, 12, 19, 10, 0))
    assert reg["grounding_modelo"] == "gemini-helium"
    assert reg["grounding_descartados_evidencia"] == 1
    assert reg["grounding_fallbacks_429"] == 1
    lidos = carregar_metricas(dias=7, caminho=arq, hoje=datetime.date(2026, 12, 19))
    assert len(lidos) == 1
    painel_txt = _render_rich(painel_metricas(dias=7, caminho=arq, hoje=datetime.date(2026, 12, 19)))
    assert "Grounding: modelo gemini-helium" in painel_txt
    assert "1 descartado(s) s/ evidência" in painel_txt


def test_enriquecer_vinculos_retorna_telemetria(monkeypatch):
    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)
    md = (
        "# Gol Contra #228 — sábado, 19 de dezembro de 2026\n\n"
        "## Mercado da bola\n\n"
        "O atacante Gabriel Jesus voltou aos treinos nesta semana.\n"
    )
    _, info = enriquecer_vinculos_entidades_detalhado(
        md,
        programa="Gol Contra",
        usar_cache=False,
        consultor=lambda cands, **kw: [{"nome": "Gabriel Jesus", "vinculo": "Arsenal", "confianca": "alta"}],
    )
    assert info["candidatos_qtd"] >= 1
    assert info["injetados_qtd"] == 1
    assert isinstance(info["segundos"], float)
    assert "descartados_evidencia" in info
    assert "fallbacks_429" in info


# --- Item 6: Posições esportivas protegidas + trava de evidência RSS ---------


def test_posicoes_esportivas_parenteses_protegidos_sem_alerta():
    for pos in ("goleiro", "zagueiro", "meia", "atacante", "volante", "contra", "pênalti"):
        assert _eh_parentese_protegido_nao_vinculo(pos, "Weverton") is True

    md = (
        "# Gol Contra #228 — sábado, 19 de dezembro de 2026\n\n"
        "## Palmeiras\n\n"
        "Weverton (goleiro) e Gustavo Gómez (zagueiro) falaram após a derrota.\n"
    )
    novo, det = aplicar_vinculos_entidades(
        md,
        [{"nome": "Weverton", "vinculo": "Palmeiras", "confianca": "alta"}],
    )
    assert "Weverton (goleiro)" in novo
    assert det["alertas_causalidade"] == []
    assert det["corrigidos"] == []


def test_trava_evidencia_descarta_contaminacao_cruzada_rss():
    assert tem_evidencia_vinculo_nas_manchetes("Barcelona", ["Raphinha brilha pelo Barcelona na Champions"]) is True
    assert tem_evidencia_vinculo_nas_manchetes("Barcelona", ["Gabriel Jesus volta a treinar no Arsenal"]) is False
    assert tem_evidencia_vinculo_nas_manchetes("PSG", ["Luis Enrique comanda o Paris Saint-Germain"]) is True

    class _FakeBroker:
        def gerar_json(self, *args, **kwargs):
            return (
                '{"entidades": ['
                '{"nome": "Gabriel Jesus", "vinculo": "Barcelona", "confianca": "alta"}, '
                '{"nome": "Raphinha", "vinculo": "Barcelona", "confianca": "alta"}'
                ']}',
                "gemini-helium",
            )

    def _fake_rss(nome, _url, _timeout=10):
        if "Gabriel" in str(nome):
            xml = "<rss><channel><item><title>Gabriel Jesus faz gol pelo Arsenal</title><pubDate>Fri, 18 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>"
        else:
            xml = "<rss><channel><item><title>Raphinha marca pelo Barcelona</title><pubDate>Fri, 18 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>"
        return SimpleNamespace(status_code=200, text=xml)

    tel = {}
    itens, prov = consultar_vinculos_rss_e_gemini(
        [{"nome": "Gabriel Jesus"}, {"nome": "Raphinha"}],
        data_edicao="19/12/2026",
        rss_fetcher=_fake_rss,
        gerenciador_gemini=_FakeBroker(),
        telemetria_out=tel,
    )
    nomes_ok = [i["nome"] for i in itens]
    assert "Raphinha" in nomes_ok
    assert "Gabriel Jesus" not in nomes_ok
    assert tel["descartados_evidencia"] == 1
    assert tel["modelo_usado"] == "gemini-helium"
    assert "gemini-helium" in prov
