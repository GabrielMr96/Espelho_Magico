import datetime
import io
import logging
import re
from logging.handlers import RotatingFileHandler
from types import SimpleNamespace

import pytest
from rich.console import Console
from rich.table import Table

import orquestrador
from espelho_magico.log import _FormatterSemMarkup, console as log_console
from espelho_magico.pipeline import ResultadoGrupo
from espelho_magico.ui_terminal import (
    ETAPAS_UI_NOMES,
    VERSAO_ORQUESTRADOR,
    UITerminal,
    _sanitizar_linha_progresso,
    detectar_modo_rich,
)


def test_ui_terminal_modo_rich_cabecalho_etapas_e_tabela_final():
    cons = Console(record=True, width=160, force_terminal=True, color_system="truecolor")
    ui = UITerminal(console=cons, modo_rich=True)
    assert ui.modo_rich is True

    agora = datetime.datetime(2026, 12, 9, 14, 50, 0)
    ui.mostrar_cabecalho(modo="Extração", total_programas=2, agora=agora, detalhes="Boletim, Gol Contra")

    configs = [
        SimpleNamespace(nome_final="Boletim Fora de Ordem #345.md", titulo_base="Boletim Fora de Ordem"),
        SimpleNamespace(nome_final="Gol Contra #219.md", titulo_base="Gol Contra"),
    ]
    with ui.iniciar_execucao_programas(configs) as prog:
        for idx, nome_etapa in enumerate(ETAPAS_UI_NOMES):
            prog.atualizar_etapa(
                "Boletim Fora de Ordem #345.md",
                nome_etapa,
                detalhe="3.5-flash" if idx == 2 else "ok",
                passo=idx,
                nivel="aviso" if idx == 2 else "info",
            )
        prog.concluir("Boletim Fora de Ordem #345.md", resumo="concluído · 12,4 KB", status="ok")
        prog.concluir("Gol Contra #219.md", resumo="falha na IA", status="erro")

    resultados = [
        ResultadoGrupo(
            nome="Boletim Fora de Ordem #345",
            status="ok",
            mensagem="✅ Boletim Fora de Ordem #345 gerado",
            resumo="Gerado e enviado ao Drive",
            segundos=42.0,
            noticias=9,
            caracteres=12 * 1024,
            fontes=2,
            grounding_injetados=2,
            grounding_corrigidos=1,
            grounding_resumo="+2 / 1 corr",
            qa_erros=0,
            qa_avisos=1,
            tem_aviso=True,
            drive_id="abc123",
            kit_status="ok",
        ),
        ResultadoGrupo(
            nome="Gol Contra #219",
            status="erro",
            mensagem="❌ Falha",
            resumo="Erro na IA",
            segundos=10.0,
            fontes=1,
            grounding_resumo="0",
            qa_erros=1,
            qa_avisos=0,
            tem_aviso=True,
        ),
    ]
    tabela = ui.construir_tabela_resumo_final(resultados, total_segundos=65.0)
    assert isinstance(tabela, Table)
    colunas = [c.header for c in tabela.columns]
    assert colunas == ["Programa", "Edição", "Fontes", "Grounding", "QA (Erros/Avisos)", "Tempo", "Status"]
    ui.mostrar_resumo_final(resultados, total_segundos=65.0)

    texto_saida = cons.export_text()
    assert VERSAO_ORQUESTRADOR in texto_saida
    assert "09/12/2026 14:50:00" in texto_saida
    assert "2 programa(s) na fila" in texto_saida
    assert "Boletim Fora de Ordem" in texto_saida
    assert "#345" in texto_saida
    assert "+2 / 1 corr" in texto_saida
    assert "0/1" in texto_saida
    assert "Gol Contra" in texto_saida
    assert "#219" in texto_saida
    assert "1m05s" in texto_saida
    assert "Kit OK" in re.sub(r"[│\s]+", " ", texto_saida)

    # Em KeyboardInterrupt, Progress encerra de forma limpa e emite aviso sem travar o terminal
    with pytest.raises(KeyboardInterrupt):
        with ui.iniciar_execucao_programas(configs[:1]):
            raise KeyboardInterrupt()
    assert "interrompida pelo usuário" in cons.export_text()


def test_ui_terminal_fallback_plain_non_tty_sem_ui_e_no_color(monkeypatch):
    # 1) Non-TTY automático
    buf = io.StringIO()
    assert detectar_modo_rich(stream=buf) is False
    ui_plain = UITerminal(stream=buf)
    assert ui_plain.modo_rich is False

    ui_plain.mostrar_cabecalho(modo="Auditoria (--auditar)", total_programas=1)
    configs = [SimpleNamespace(nome_final="Ata de Reunião #136.md", titulo_base="Ata de Reunião")]
    with ui_plain.iniciar_execucao_programas(configs) as prog:
        for idx, etapa in enumerate(ETAPAS_UI_NOMES):
            prog.atualizar_etapa("Ata de Reunião #136.md", etapa, detalhe=f"passo {idx}", passo=idx)
        prog.concluir("Ata de Reunião #136.md", resumo="concluído · 15,0 KB", status="ok")

    res = [
        ResultadoGrupo(
            nome="Ata de Reunião #136",
            status="ok",
            mensagem="✅ ok",
            resumo="Gerado",
            segundos=18.0,
            fontes=2,
            grounding_resumo="+1",
            qa_erros=0,
            qa_avisos=0,
            kit_status="pulado",
        )
    ]
    ui_plain.mostrar_resumo_final(res, total_segundos=18.0)

    saida = buf.getvalue()
    assert "\x1b[" not in saida
    assert f"Espelho Mágico {VERSAO_ORQUESTRADOR}" in saida
    assert "Coleta/Fontes" in saida
    assert "Pré-limpeza HTML" in saida
    assert "Extração LLM" in saida
    assert "Gravação do .md" in saida
    assert "Kit de Publicação" in saida
    assert "Ata de Reunião | #136 | 2 | +1 | 0/0 | 18s" in saida
    assert "Kit: Pulado" in saida

    # 2) NO_COLOR=1 e --sem-ui / --plain sempre desabilitam Rich mesmo quando forcar_rich=True ou TTY
    monkeypatch.setenv("NO_COLOR", "1")
    assert detectar_modo_rich(forcar_rich=True) is False
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert detectar_modo_rich(sem_ui=True, forcar_rich=True) is False

    assert orquestrador.parse_args(["--sem-ui"]).sem_ui is True
    assert orquestrador.parse_args(["--plain"]).sem_ui is True
    assert orquestrador.parse_args([]).sem_ui is False


def test_log_arquivo_sem_ansi_nem_markup_rich(tmp_path):
    arq_log = tmp_path / "espelho_sem_ansi.log"
    handler = RotatingFileHandler(arq_log, maxBytes=100_000, backupCount=1, encoding="utf-8")
    handler.setFormatter(_FormatterSemMarkup("%(asctime)s - %(levelname)s - %(message)s"))

    log_teste = logging.getLogger("teste_ui_sem_ansi")
    log_teste.handlers.clear()
    log_teste.propagate = False
    log_teste.setLevel(logging.INFO)
    log_teste.addHandler(handler)
    try:
        log_teste.info("[bold green]✔ Boletim #345 salvo[/bold green] \x1b[32mOK ANSI\x1b[0m \x1b[1;33mAVISO\x1b[0m")
    finally:
        handler.close()
        log_teste.removeHandler(handler)

    conteudo = arq_log.read_text(encoding="utf-8")
    assert "\x1b[" not in conteudo
    assert "[bold green]" not in conteudo
    assert "✔ Boletim #345 salvo OK ANSI AVISO" in conteudo


def test_painel_progresso_anti_wrap_rich_pre_registro_e_sanitizacao_emojis():
    from rich.progress import BarColumn, SpinnerColumn, TextColumn

    # Sem console/stream explícito em modo_rich, reutiliza exatamente o log.console do RichHandler
    ui_compartilhada = UITerminal(modo_rich=True)
    assert ui_compartilhada.console is log_console

    cons = Console(file=io.StringIO(), record=True, width=60, force_terminal=True, color_system="truecolor")
    ui = UITerminal(console=cons, modo_rich=True)
    configs = [
        SimpleNamespace(nome_final="Pipoca Vencida #303.md", titulo_base="Pipoca Vencida"),
        SimpleNamespace(nome_final="The Out of Order Dispatch #92.md", titulo_base="The Out of Order Dispatch"),
    ]

    with ui.iniciar_execucao_programas(configs) as prog:
        pr = prog._progress
        assert pr is not None
        assert pr.expand is True
        assert 4 <= pr.live.refresh_per_second <= 6
        assert len(pr.tasks) == 2  # Todas as tasks já pré-registradas antes do trabalho das threads

        spin_col = next(c for c in pr.columns if isinstance(c, SpinnerColumn))
        desc_col = next(c for c in pr.columns if isinstance(c, TextColumn))
        bar_col = next(c for c in pr.columns if isinstance(c, BarColumn))

        table_col_desc = desc_col.get_table_column()
        assert table_col_desc.no_wrap is True
        assert table_col_desc.overflow == "ellipsis"
        assert table_col_desc.ratio == 1
        assert bar_col.bar_width == 20
        assert spin_col.spinner.name == "line"

        prog.atualizar_etapa(
            "The Out of Order Dispatch #92.md",
            "Extração LLM",
            detalhe="🔄 2ª passagem · ⏳ aguardando 21s ☁ texto longo\ncom quebra",
            passo=2,
            nivel="aviso",
        )
        desc_salva = pr.tasks[1].description
        assert "🔄" not in desc_salva
        assert "⏳" not in desc_salva
        assert "☁" not in desc_salva
        assert "\n" not in desc_salva

    # Garantir sanitização direta preservando acentos
    limpo = _sanitizar_linha_progresso("🔄 2ª pass. · ⏳ aguardando 15s\n☁ enviando ao Drive")
    assert limpo == "2ª pass. · aguardando 15s enviando ao Drive"
