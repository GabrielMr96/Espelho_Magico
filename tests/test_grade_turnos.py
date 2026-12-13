"""Testes offline de grade semanal, turnos (manha/tarde/todos) e bloqueio de duplicatas no mesmo dia."""
import datetime
import json
from pathlib import Path
import sys

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import orquestrador
from espelho_magico import config
from espelho_magico.pipeline import Opcoes, Pipeline
from espelho_magico.web_sources import buscar_edicoes_faltantes_na_web, programa_ja_gerado_hoje


class _ExtratorDummy:
    def extrair(self, *_a, **_kw):
        return ""


def _email_dummy(assunto, dt_rfc="Thu, 10 Dec 2026 09:00:00 -0300"):
    return {
        "id": None,
        "assunto": assunto,
        "remetente": "news@exemplo.com",
        "data": dt_rfc,
        "conteudo_html": "<p>Conteúdo editorial completo para teste da grade.</p>",
        "eh_html": True,
    }


def test_grade_config_json_completa_e_override_gol_contra_sabado():
    grade = config.GRADE_PROGRAMAS
    esperados = {
        "Boletim Fora de Ordem": ("manha", ["seg", "ter", "qua", "qui", "sex", "sab", "dom"]),
        "Fechamento de Caixa": ("manha", ["seg", "ter", "qua", "qui", "sex"]),
        "The Out of Order Dispatch": ("manha", ["seg", "ter", "qua", "qui", "sex", "sab"]),
        "Gol Contra": ("tarde", ["seg", "ter", "qua", "qui", "sex", "sab"]),
        "Diagnóstico Sincero": ("manha", ["seg", "sex"]),
        "Ata de Reunião": ("manha", ["ter", "qui", "sex"]),
        "Alucinação Sintética": ("manha", ["ter", "qui"]),
        "Hackeando o Problema": ("tarde", ["seg", "ter", "qua", "qui", "sex", "sab", "dom"]),
        "Controle Quebrado": ("tarde", ["seg", "ter", "qua", "qui", "sex", "sab", "dom"]),
        "Pipoca Vencida": ("tarde", ["seg", "ter", "qua", "qui", "sex", "sab", "dom"]),
    }
    assert set(grade.keys()) == set(esperados.keys())
    for nome, (turno, dias) in esperados.items():
        assert grade[nome]["turno"] == turno
        assert grade[nome]["dias_semana"] == dias

    # Gol Contra suporta override futuro por dia da semana (ex.: sábado à tarde)
    grade_sab_tarde = {
        **grade,
        "Gol Contra": {
            "turno": "manha",
            "dias_semana": ["seg", "ter", "qua", "qui", "sex", "sab"],
            "turnos_por_dia": {"sab": "tarde"},
        },
    }
    sab = datetime.date(2026, 12, 12)
    assert config.programa_elegivel_na_grade("Gol Contra", data=sab, turno="manha", grade=grade_sab_tarde)[0] is False
    assert config.programa_elegivel_na_grade("Gol Contra", data=sab, turno="tarde", grade=grade_sab_tarde)[0] is True


def test_deteccao_automatica_turno_por_horario_e_filtro_semanal():
    assert config.detectar_turno_atual(datetime.datetime(2026, 12, 10, 7, 30)) == "manha"
    assert config.detectar_turno_atual(datetime.datetime(2026, 12, 10, 12, 59)) == "manha"
    assert config.detectar_turno_atual(datetime.datetime(2026, 12, 10, 13, 0)) == "tarde"
    assert config.detectar_turno_atual(datetime.datetime(2026, 12, 10, 18, 45)) == "tarde"

    # Sábado (12/12/2026): manhã Boletim + Dispatch Weekend Reader; tarde os 3 da tarde + Gol Contra
    sab = datetime.date(2026, 12, 12)
    assert config.listar_programas_na_grade(data=sab, turno="manha") == [
        "Boletim Fora de Ordem",
        "The Out of Order Dispatch",
    ]
    assert config.listar_programas_na_grade(data=sab, turno="tarde") == [
        "Gol Contra",
        "Hackeando o Problema",
        "Controle Quebrado",
        "Pipoca Vencida",
    ]
    assert config.listar_programas_na_grade(data=sab, turno="todos") == [
        "Boletim Fora de Ordem",
        "The Out of Order Dispatch",
        "Gol Contra",
        "Hackeando o Problema",
        "Controle Quebrado",
        "Pipoca Vencida",
    ]

    # Terça manhã (08/12/2026): inclui Ata e Alucinação; exclui Diagnóstico e programas da tarde (incl. Gol Contra)
    ter = datetime.date(2026, 12, 8)
    ter_manha = config.listar_programas_na_grade(data=ter, turno="manha")
    assert set(ter_manha) == {
        "Boletim Fora de Ordem",
        "Fechamento de Caixa",
        "The Out of Order Dispatch",
        "Ata de Reunião",
        "Alucinação Sintética",
    }
    assert "Gol Contra" in config.listar_programas_na_grade(data=ter, turno="tarde")

    # Quarta manhã (09/12/2026): NÃO inclui Ata, Alucinação, Diagnóstico nem Gol Contra (tarde)
    qua = datetime.date(2026, 12, 9)
    qua_manha = config.listar_programas_na_grade(data=qua, turno="manha")
    assert set(qua_manha) == {
        "Boletim Fora de Ordem",
        "Fechamento de Caixa",
        "The Out of Order Dispatch",
    }
    assert set(config.listar_programas_na_grade(data=qua, turno="tarde")) == {
        "Gol Contra",
        "Hackeando o Problema",
        "Controle Quebrado",
        "Pipoca Vencida",
    }
    assert set(config.listar_programas_na_grade(data=qua, turno="todos")) == {
        "Boletim Fora de Ordem",
        "Fechamento de Caixa",
        "The Out of Order Dispatch",
        "Gol Contra",
        "Hackeando o Problema",
        "Controle Quebrado",
        "Pipoca Vencida",
    }

    # Sexta manhã (11/12/2026): inclui Diagnóstico e Ata, exclui Alucinação e Gol Contra (tarde)
    sex = datetime.date(2026, 12, 11)
    sex_manha = config.listar_programas_na_grade(data=sex, turno="manha")
    assert set(sex_manha) == {
        "Boletim Fora de Ordem",
        "Fechamento de Caixa",
        "The Out of Order Dispatch",
        "Diagnóstico Sincero",
        "Ata de Reunião",
    }
    assert "Gol Contra" in config.listar_programas_na_grade(data=sex, turno="tarde")

    # Domingo (13/12/2026): Gol Contra fica OFF na manhã e na tarde
    dom = datetime.date(2026, 12, 13)
    assert config.programa_elegivel_na_grade("Gol Contra", data=dom, turno="manha")[0] is False
    assert config.programa_elegivel_na_grade("Gol Contra", data=dom, turno="tarde")[0] is False
    assert "Gol Contra" not in config.listar_programas_na_grade(data=dom, turno="todos")


def test_pipeline_filtra_grade_turno_todos_e_bloqueia_duplicata_com_bypass_forcar(tmp_path):
    # Sábado 10h00 (12/12/2026 manhã): e-mails de Boletim (elegível), Fechamento (fora sab), Hackeando (tarde)
    agora_sab_manha = datetime.datetime(2026, 12, 12, 10, 0)
    emails = [
        _email_dummy("the news: edição de sábado", "Sat, 12 Dec 2026 09:00:00 -0300"),
        _email_dummy("tns money: mercados globais", "Sat, 12 Dec 2026 09:05:00 -0300"),
        _email_dummy("moneydrops: resumo", "Sat, 12 Dec 2026 09:10:00 -0300"),
        _email_dummy("notícias de segurança: malware novo", "Sat, 12 Dec 2026 11:00:00 -0300"),
    ]

    pipe = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe.pasta_saida = tmp_path / "out"
    pipe.pasta_historico = tmp_path / "hist"
    pipe.pasta_saida.mkdir()
    pipe.pasta_historico.mkdir()
    pipe._agora_ref = agora_sab_manha
    pipe._hoje_ref = agora_sab_manha.date()

    cfgs = pipe.preparar_grupos([dict(e) for e in emails])
    assert [c.titulo_base for c in cfgs] == ["Boletim Fora de Ordem"]
    ignorados_tit = {t for t, _m in pipe.ignorados_grade}
    assert {"Fechamento de Caixa", "Hackeando o Problema"} <= ignorados_tit

    # Override --turno todos no mesmo sábado inclui Boletim + Hackeando (Fechamento segue fora de sábado)
    pipe_todos = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True, turno="todos"),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe_todos.pasta_saida = tmp_path / "out2"
    pipe_todos.pasta_historico = tmp_path / "hist2"
    pipe_todos.pasta_saida.mkdir()
    pipe_todos.pasta_historico.mkdir()
    pipe_todos._agora_ref = agora_sab_manha
    pipe_todos._hoje_ref = agora_sab_manha.date()

    cfgs_todos = pipe_todos.preparar_grupos([dict(e) for e in emails])
    assert {c.titulo_base for c in cfgs_todos} == {"Boletim Fora de Ordem", "Hackeando o Problema"}

    # Trava anti-duplicata no mesmo dia: Boletim já tem .md gerado hoje em hist -> ignorado sem --forcar
    (pipe.pasta_historico / "Boletim Fora de Ordem #347.md").write_text(
        "# 12 de dezembro de 2026\n\n## Pauta 1\n\nTexto.\n",
        encoding="utf-8",
    )
    cfgs_dup = pipe.preparar_grupos([dict(emails[0])])
    assert cfgs_dup == []
    assert any(t == "Boletim Fora de Ordem" and "--forcar" in m for t, m in pipe.ignorados_grade)

    # Também detecta duplicata via controle_fontes.json ou controle_edicoes.json
    arq_cf = tmp_path / "controle_fontes.json"
    arq_cf.write_text(json.dumps({"the news": {"ultima_data": "2026-12-12", "urls": []}}), encoding="utf-8")
    ja_cf, _ = programa_ja_gerado_hoje("Boletim Fora de Ordem", ["the news"], hoje=agora_sab_manha.date(), caminho_controle_fontes=arq_cf)
    assert ja_cf is True

    arq_ce = tmp_path / "controle_edicoes.json"
    arq_ce.write_text(json.dumps({"Boletim Fora de Ordem": {"numero": 347, "ultima_data": "2026-12-12"}}), encoding="utf-8")
    ja_ce, _ = programa_ja_gerado_hoje("Boletim Fora de Ordem", hoje=agora_sab_manha.date(), caminho_controle_edicoes=arq_ce)
    assert ja_ce is True

    # Bypass com --forcar permite refazer edição de hoje
    pipe_forcar = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True, forcar=True),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe_forcar.pasta_saida = pipe.pasta_saida
    pipe_forcar.pasta_historico = pipe.pasta_historico
    pipe_forcar._agora_ref = agora_sab_manha
    pipe_forcar._hoje_ref = agora_sab_manha.date()
    assert [c.titulo_base for c in pipe_forcar.preparar_grupos([dict(emails[0])])] == ["Boletim Fora de Ordem"]

    # Bypass também com filtro explícito (--grupo Boletim)
    pipe_grupo = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True, grupos=["Boletim"]),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe_grupo.pasta_saida = pipe.pasta_saida
    pipe_grupo.pasta_historico = pipe.pasta_historico
    pipe_grupo._agora_ref = datetime.datetime(2026, 12, 12, 16, 0)  # mesmo à tarde
    pipe_grupo._hoje_ref = agora_sab_manha.date()
    assert [c.titulo_base for c in pipe_grupo.preparar_grupos([dict(emails[0])])] == ["Boletim Fora de Ordem"]


def test_buscar_web_respeita_programas_permitidos_e_cli_turno(tmp_path):
    assert orquestrador.parse_args([]).turno is None
    assert orquestrador.parse_args(["--turno", "manha"]).turno == "manha"
    assert orquestrador.parse_args(["--turno", "tarde"]).turno == "tarde"
    args_todos = orquestrador.parse_args(["--turno", "todos", "--forcar"])
    assert args_todos.turno == "todos" and args_todos.forcar is True
    assert orquestrador.parse_args(["--auditar", "--sem-ui"]).auditar == []
    assert orquestrador.parse_args(["--renderizar-prompts", "--sem-ui"]).renderizar_prompts == []
    assert orquestrador.parse_args(["--pos-producao", "--sem-ui"]).pos_producao is True

    urls_chamadas = []

    def fake_get(url, **_kwargs):
        urls_chamadas.append(url)
        return type("Resp", (), {"status_code": 200, "text": "<html></html>"})()

    fontes_teste = {
        "the news": {"tipo": "beehiiv", "arquivo_url": "https://exemplo.com/thenews"},
        "notícias de segurança": {"tipo": "rss", "urls": ["https://exemplo.com/rss-sec"]},
    }
    buscar_edicoes_faltantes_na_web(
        [],
        pasta_resultados=tmp_path,
        fontes_web=fontes_teste,
        get=fake_get,
        programas_permitidos=["Boletim Fora de Ordem"],
        agora=datetime.datetime(2026, 12, 12, 9, 0),
    )
    assert any("thenews" in u for u in urls_chamadas)
    assert not any("rss-sec" in u for u in urls_chamadas)
