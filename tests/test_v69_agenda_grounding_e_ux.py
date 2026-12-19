"""Testes offline da v6.9: promoção de clubes, agenda multi-dia, grounding de ligas, unificação automática e UX terminal."""

import datetime
import io
from types import SimpleNamespace

from rich.console import Console

import orquestrador
from espelho_magico import config
from espelho_magico.consolidacao import promover_subsecoes_desconexas
from espelho_magico.grounding import _eh_vinculo_generico_bloqueado, remover_rotulos_genericos_entidades
from espelho_magico.notificacao import montar_resumo_notificacao, notificar_conclusao_rodada
from espelho_magico.pipeline import ConfigGrupo, Opcoes, Pipeline, ResultadoGrupo
from espelho_magico.ui import painel_status, tabela_plano
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR, UITerminal
from espelho_magico.validacao import auditar_markdown_qa, detectar_agenda_sem_dia_semana


def test_promove_h3_cruzeiro_sob_flamengo_com_mencoes_cruzadas():
    md = (
        "## STJ determina que Flamengo pague R\\$ 11 milhões em impostos por contratação de Gerson\n\n"
        "A 2ª turma do Superior Tribunal de Justiça decidiu que o Flamengo deve recolher IRRF pela "
        "compra do meia Gerson junto ao Olympique de Marselha.\n\n"
        "O jogador, pivô da disputa tributária entre os clubes, atualmente defende o Cruzeiro.\n\n"
        "### Cruzeiro detalha estratégia para vencer concorrência por Zé Lucas e Gabriel Pec\n\n"
        "O diretor executivo do Cruzeiro, Bruno Spindel, explicou os bastidores das contratações "
        "de Zé Lucas e Gabriel Pec após superar propostas concorrentes de Flamengo e Bahia.\n\n"
        "Segundo o dirigente, o projeto esportivo pesou mais do que ofertas financeiras maiores.\n"
    )
    resultado = promover_subsecoes_desconexas(md)
    linhas = [ln.strip() for ln in resultado.splitlines()]
    assert "## Cruzeiro detalha estratégia para vencer concorrência por Zé Lucas e Gabriel Pec" in linhas
    assert "### Cruzeiro detalha estratégia para vencer concorrência por Zé Lucas e Gabriel Pec" not in linhas


def test_auditoria_detecta_agenda_sem_dia_semana_e_aceita_agenda_completa():
    md_ruido = (
        "# Gol Contra #226 — sexta-feira, 18 de dezembro de 2026\n\n"
        "## Agenda Esportiva\n\n"
        "### Sexta-feira\n\n"
        "- **16h30** — Bundesliga: Bayern x Werder Bremen\n\n"
        "### Futebol Internacional\n\n"
        "- **12h00** — Premier League: Manchester City x Hull City\n\n"
        "### Manhã\n\n"
        "- **11h00** — NBB: Franca x Cearense\n\n"
        "### Tarde\n\n"
        "- **15h00** — NFL: Bengals x Panthers\n\n"
        "### Noite\n\n"
        "- **22h00** — NBA: Pistons x Celtics\n"
    )
    achados = detectar_agenda_sem_dia_semana(md_ruido)
    assert "Manhã" in achados
    assert "Futebol Internacional" in achados

    qa = auditar_markdown_qa(md_ruido, nome="Gol Contra #226", programa="Gol Contra")
    cods = [a["codigo"] for a in qa["alertas"]]
    assert "agenda_sem_dia_semana" in cods

    md_ok = (
        "# Gol Contra #226 — sexta-feira, 18 de dezembro de 2026\n\n"
        "## Agenda Esportiva\n\n"
        "### Sexta-feira (18/12)\n\n"
        "- **16h30** — Bundesliga: Bayern x Werder Bremen\n\n"
        "### Sábado (19/12) — Futebol Internacional\n\n"
        "- **12h00** — Premier League: Manchester City x Hull City\n\n"
        "### Domingo (20/12) — Manhã\n\n"
        "- **11h00** — NBB: Franca x Cearense\n\n"
        "### Domingo (20/12) — Tarde\n\n"
        "- **15h00** — NFL: Bengals x Panthers\n"
    )
    assert detectar_agenda_sem_dia_semana(md_ok) == []
    qa_ok = auditar_markdown_qa(md_ok, nome="Gol Contra #226", programa="Gol Contra")
    assert "agenda_sem_dia_semana" not in [a["codigo"] for a in qa_ok["alertas"]]


def test_grounding_bloqueia_rotulos_genericos_de_competicao_e_liga():
    for rot in ("Competição de Futebol", "Competição da UEFA", "World Surf League", "Liga de Futebol"):
        assert _eh_vinculo_generico_bloqueado(rot) is True

    md = (
        "> **Vínculos confirmados (18/12/2026):** Amanda Vettorazzo (Câmara Municipal de São Paulo) · "
        "Conference League (Competição da UEFA) · Tolu Arokodare (Ajax) · "
        "Supercopa de Juniores (Competição de Futebol) · Gabriel Medina (World Surf League).\n\n"
        "O Getafe avançou na Conference League (Competição da UEFA) após vencer o Ajax. "
        "Já Gabriel Medina (World Surf League) busca o tetra diante de Ethan Ewing (World Surf League)."
    )
    limpo, removidos = remover_rotulos_genericos_entidades(md)
    assert "(Competição da UEFA)" not in limpo
    assert "(Competição de Futebol)" not in limpo
    assert "(World Surf League)" not in limpo
    assert "Amanda Vettorazzo (Câmara Municipal de São Paulo)" in limpo
    assert "Tolu Arokodare (Ajax)" in limpo
    assert len(removidos) >= 4


def test_unificacao_automatica_e_flags_cli(monkeypatch):
    args_padrao = orquestrador.parse_args([])
    assert args_padrao.unificar is None
    assert args_padrao.perguntar_unificacao is False

    args_perg = orquestrador.parse_args(["--perguntar-unificacao"])
    assert args_perg.perguntar_unificacao is True

    emails = [{"id": "1"}, {"id": "2"}]
    monkeypatch.setattr(config, "UNIFICAR_AUTOMATICO", True)
    pipe_auto = Pipeline(Opcoes(dry_run=True, unificar="auto", interativo=True), extrator=None, drive_service=None, gmail_service=None)
    chamou_pergunta = []
    pipe_auto._perguntar = lambda msg: chamou_pergunta.append(msg) or "n"
    assert pipe_auto._decidir_unificar("Boletim Fora de Ordem", emails) is True
    assert chamou_pergunta == []

    pipe_perg = Pipeline(Opcoes(dry_run=True, unificar="perguntar", interativo=True), extrator=None, drive_service=None, gmail_service=None)
    pipe_perg._perguntar = lambda msg: chamou_pergunta.append(msg) or "n"
    assert pipe_perg._decidir_unificar("Boletim Fora de Ordem", emails) is False
    assert len(chamou_pergunta) == 1

    pipe_nao = Pipeline(Opcoes(dry_run=True, unificar="nao", interativo=True), extrator=None, drive_service=None, gmail_service=None)
    assert pipe_nao._decidir_unificar("Boletim Fora de Ordem", emails) is False


def test_ux_banner_unico_idioma_ascii_detalhes_qa_e_notificacao(monkeypatch, tmp_path):
    assert VERSAO_ORQUESTRADOR.startswith("v")

    cons = Console(record=True, width=160, force_terminal=True, color_system="truecolor")
    ui = UITerminal(console=cons, modo_rich=True)
    ui.mostrar_cabecalho(modo="Dry-Run", opcoes=Opcoes(dry_run=True, verbose=True))

    res = [
        ResultadoGrupo(
            nome="Gol Contra #226",
            status="ok",
            mensagem="✅ Gol Contra #226 gerado com sucesso!",
            resumo="Gerado e enviado ao Drive",
            segundos=75.0,
            fontes=2,
            grounding_resumo="+2",
            qa_erros=0,
            qa_avisos=1,
            tem_aviso=True,
            qa_detalhes=[
                {
                    "nivel": "aviso",
                    "codigo": "agenda_sem_dia_semana",
                    "msg": "Agenda Esportiva com subtítulo(s) ### sem dia da semana explícito: Manhã, Tarde",
                }
            ],
        )
    ]
    ui.mostrar_resumo_final(res, total_segundos=75.0)
    txt_rich = cons.export_text()
    assert VERSAO_ORQUESTRADOR in txt_rich
    assert "Origem" in txt_rich
    assert "Detalhes dos avisos/erros de QA" in txt_rich
    assert "agenda_sem_dia_semana" in txt_rich

    buf = io.StringIO()
    ui_plain = UITerminal(stream=buf, sem_ui=True)
    ui_plain.mostrar_resumo_final(res, total_segundos=75.0)
    txt_plain = buf.getvalue()
    assert "=== Detalhes de QA ===" in txt_plain
    assert "agenda_sem_dia_semana" in txt_plain

    cfgs = [
        ConfigGrupo(chave="the news", emails=[{"id": "1", "data": ""}], titulo_base="Boletim Fora de Ordem", nome_final="Boletim Fora de Ordem #353.md"),
        ConfigGrupo(chave="peak", emails=[{"id": "2", "data": ""}], titulo_base="The Out of Order Dispatch", nome_final="The Out of Order Dispatch #99.md"),
    ]
    cons_plan = Console(record=True, width=160, force_terminal=True)
    cons_plan.print(tabela_plano(cfgs))
    cons_plan.print(painel_status(pasta_resultados=tmp_path, caminho_controle_fontes=tmp_path / "cf.json", caminho_controle_noticias=tmp_path / "cn.db", caminho_controle_edicoes=tmp_path / "ce.json", token_path=tmp_path / "tok.json", cache_partes_dir=tmp_path / "cache", agora=datetime.datetime(2026, 12, 18, 9, 0)))
    txt_plan = cons_plan.export_text()
    assert "[PT-BR]" in txt_plan
    assert "[EN]" in txt_plan
    assert "🇧🇷" not in txt_plan
    assert "🇬🇧" not in txt_plan

    tit, msg = montar_resumo_notificacao(res, 75.0)
    assert "Concluído" in tit
    assert "Gol Contra #226" in msg
    assert "0 erro(s)/1 aviso(s)" in msg
    assert "1m15s" in msg

    chamados = []
    monkeypatch.setattr("espelho_magico.notificacao.enviar_notificacao_windows", lambda t, m: chamados.append((t, m)) or True)
    assert notificar_conclusao_rodada(res, 75.0, opcoes=Opcoes(sem_ui=True, dry_run=False)) is False
    assert notificar_conclusao_rodada(res, 75.0, opcoes=Opcoes(sem_ui=False, dry_run=True)) is False
    assert notificar_conclusao_rodada(res, 75.0, opcoes=Opcoes(sem_ui=False, dry_run=False)) is True
    assert len(chamados) == 1
