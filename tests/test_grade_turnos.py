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
        "Gol Contra": ("manha", ["seg", "ter", "qua", "qui", "sex", "sab"]),
        "Diagnóstico Sincero": ("manha", ["seg", "sex"]),
        "Ata de Reunião": ("tarde", ["ter", "qui", "sex"]),
        "Alucinação Sintética": ("tarde", ["ter", "qui"]),
        "Hackeando o Problema": ("tarde", ["seg", "ter", "qua", "qui", "sex", "sab", "dom"]),
        "Controle Quebrado": ("tarde", ["seg", "ter", "qua", "qui", "sex", "sab", "dom"]),
        "Pipoca Vencida": ("tarde", ["seg", "ter", "qua", "qui", "sex", "sab", "dom"]),
    }
    assert set(grade.keys()) == set(esperados.keys())
    for nome, (turno, dias) in esperados.items():
        assert grade[nome]["turno"] == turno
        assert grade[nome]["dias_semana"] == dias

    # Gol Contra resolve manha de seg a sex e tarde no sabado via turno_por_dia
    assert grade["Gol Contra"]["turno_por_dia"] == {
        "seg": "manha",
        "ter": "manha",
        "qua": "manha",
        "qui": "manha",
        "sex": "manha",
        "sab": "tarde",
    }
    seg = datetime.date(2026, 12, 14)
    sab = datetime.date(2026, 12, 19)
    assert config.resolver_turno_programa(grade["Gol Contra"], seg) == "manha"
    assert config.resolver_turno_programa(grade["Gol Contra"], sab) == "tarde"
    assert config.programa_elegivel_na_grade("Gol Contra", data=seg, turno="manha")[0] is True
    assert config.programa_elegivel_na_grade("Gol Contra", data=seg, turno="tarde")[0] is False
    assert config.programa_elegivel_na_grade("Gol Contra", data=sab, turno="manha")[0] is False
    assert config.programa_elegivel_na_grade("Gol Contra", data=sab, turno="tarde")[0] is True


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

    # Terça (08/12/2026): manhã tem Boletim, Fechamento, Dispatch e Gol Contra; tarde tem Ata, Alucinação e os 3 RSS
    ter = datetime.date(2026, 12, 8)
    ter_manha = config.listar_programas_na_grade(data=ter, turno="manha")
    assert set(ter_manha) == {
        "Boletim Fora de Ordem",
        "Fechamento de Caixa",
        "The Out of Order Dispatch",
        "Gol Contra",
    }
    ter_tarde = config.listar_programas_na_grade(data=ter, turno="tarde")
    assert set(ter_tarde) == {
        "Ata de Reunião",
        "Alucinação Sintética",
        "Hackeando o Problema",
        "Controle Quebrado",
        "Pipoca Vencida",
    }
    assert "Gol Contra" not in ter_tarde

    # Quarta manhã (09/12/2026): inclui Gol Contra na manhã; NÃO inclui Ata, Alucinação, Diagnóstico nem programas da tarde
    qua = datetime.date(2026, 12, 9)
    qua_manha = config.listar_programas_na_grade(data=qua, turno="manha")
    assert set(qua_manha) == {
        "Boletim Fora de Ordem",
        "Fechamento de Caixa",
        "The Out of Order Dispatch",
        "Gol Contra",
    }
    assert set(config.listar_programas_na_grade(data=qua, turno="tarde")) == {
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

    # Sexta (11/12/2026): Diagnóstico e Gol Contra de manhã; Ata e os 3 RSS à tarde (sem Alucinação)
    sex = datetime.date(2026, 12, 11)
    sex_manha = config.listar_programas_na_grade(data=sex, turno="manha")
    assert set(sex_manha) == {
        "Boletim Fora de Ordem",
        "Fechamento de Caixa",
        "The Out of Order Dispatch",
        "Gol Contra",
        "Diagnóstico Sincero",
    }
    sex_tarde = config.listar_programas_na_grade(data=sex, turno="tarde")
    assert set(sex_tarde) == {
        "Ata de Reunião",
        "Hackeando o Problema",
        "Controle Quebrado",
        "Pipoca Vencida",
    }
    assert "Gol Contra" not in sex_tarde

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


def test_turno_por_dia_retrocompatibilidade_validacao_e_aviso_outro_turno(tmp_path, caplog):
    from espelho_magico.ui import formatar_aviso_emails_outro_turno

    # 1) Gol Contra seg..sex=manha, sab=tarde
    for dia_util in (
        datetime.date(2026, 12, 14),  # seg
        datetime.date(2026, 12, 15),  # ter
        datetime.date(2026, 12, 16),  # qua
        datetime.date(2026, 12, 17),  # qui
        datetime.date(2026, 12, 18),  # sex
    ):
        assert config.resolver_turno_programa(config.GRADE_PROGRAMAS["Gol Contra"], dia_util) == "manha"
    sabado = datetime.date(2026, 12, 19)
    assert config.resolver_turno_programa(config.GRADE_PROGRAMAS["Gol Contra"], sabado) == "tarde"

    # 2) Retrocompatibilidade total para programas apenas com string 'turno' + suporte a 'ambos' + warning em invalido
    cfg_simples = {"turno": "tarde", "dias_semana": ["seg", "sab"]}
    assert config.resolver_turno_programa(cfg_simples, datetime.date(2026, 12, 14)) == "tarde"
    assert config.resolver_turno_programa(cfg_simples, sabado) == "tarde"

    grade_custom = {
        "Prog Ambos": {"turno": "manha", "turno_por_dia": {"sab": "ambos"}, "dias_semana": ["seg", "sab"]},
        "Prog Invalido": {"turno": "manha", "turno_por_dia": {"seg": "madrugada"}, "dias_semana": ["seg"]},
    }
    assert config.programa_elegivel_na_grade("Prog Ambos", data=sabado, turno="manha", grade=grade_custom)[0] is True
    assert config.programa_elegivel_na_grade("Prog Ambos", data=sabado, turno="tarde", grade=grade_custom)[0] is True
    with caplog.at_level("WARNING"):
        avisos = config.validar_grade_programas(grade_custom)
    assert any("madrugada" in a and "Prog Invalido" in a for a in avisos)
    # Valor invalido em turno_por_dia cai seguro no turno padrao 'manha'
    assert config.resolver_turno_programa(grade_custom["Prog Invalido"], datetime.date(2026, 12, 14)) == "manha"

    # 3) Alerta de outro turno reflete o turno efetivo do dia para o Gol Contra
    email_gol_seg = _email_dummy("tns sports: rodada de segunda", "Mon, 14 Dec 2026 07:00:00 -0300")
    pipe_seg_tarde = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True, turno="tarde"),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe_seg_tarde.pasta_saida = tmp_path / "out_seg"
    pipe_seg_tarde.pasta_historico = tmp_path / "hist_seg"
    pipe_seg_tarde.pasta_saida.mkdir()
    pipe_seg_tarde.pasta_historico.mkdir()
    pipe_seg_tarde._agora_ref = datetime.datetime(2026, 12, 14, 15, 0)
    pipe_seg_tarde._hoje_ref = datetime.date(2026, 12, 14)

    assert pipe_seg_tarde.preparar_grupos([email_gol_seg]) == []
    assert len(pipe_seg_tarde.emails_outro_turno) == 1
    assert pipe_seg_tarde.emails_outro_turno[0]["programa"] == "Gol Contra"
    assert pipe_seg_tarde.emails_outro_turno[0]["turno_programa"] == "manha"
    aviso_seg = formatar_aviso_emails_outro_turno(pipe_seg_tarde.emails_outro_turno, label="Espelho_Magico")
    assert "Gol Contra (manha)" in aviso_seg
    assert "--turno manha" in aviso_seg

    email_gol_sab = _email_dummy("tns sports: edição de sábado", "Sat, 19 Dec 2026 09:00:00 -0300")
    pipe_sab_manha = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True, turno="manha"),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe_sab_manha.pasta_saida = tmp_path / "out_sab"
    pipe_sab_manha.pasta_historico = tmp_path / "hist_sab"
    pipe_sab_manha.pasta_saida.mkdir()
    pipe_sab_manha.pasta_historico.mkdir()
    pipe_sab_manha._agora_ref = datetime.datetime(2026, 12, 19, 9, 0)
    pipe_sab_manha._hoje_ref = datetime.date(2026, 12, 19)

    assert pipe_sab_manha.preparar_grupos([email_gol_sab]) == []
    assert len(pipe_sab_manha.emails_outro_turno) == 1
    assert pipe_sab_manha.emails_outro_turno[0]["programa"] == "Gol Contra"
    assert pipe_sab_manha.emails_outro_turno[0]["turno_programa"] == "tarde"
    aviso_sab = formatar_aviso_emails_outro_turno(pipe_sab_manha.emails_outro_turno, label="Espelho_Magico")
    assert "Gol Contra (tarde)" in aviso_sab
    assert "--turno tarde" in aviso_sab
