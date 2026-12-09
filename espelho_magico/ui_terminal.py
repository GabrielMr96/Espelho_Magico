"""Camada dedicada de interface visual de terminal (Rich com fallback plain).

Gerencia cabeçalho de execução, painel ao vivo das 7 etapas por programa e
tabela-resumo final em `rich.table.Table`, com detecção automática de TTY,
desativação explícita via `--sem-ui` / `NO_COLOR=1` e restauração segura do
cursor/tela em caso de `KeyboardInterrupt` ou exceção.
"""
import datetime
import io
import os
import re
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

try:
    from rich import box
    from rich.console import Console
    from rich.markup import escape as _rich_escape
    from rich.panel import Panel
    from rich.progress import (
        BarColumn,
        Progress,
        SpinnerColumn,
        TaskProgressColumn,
        TextColumn,
        TimeElapsedColumn,
    )
    from rich.table import Table
    from rich.text import Text

    _RICH_DISPONIVEL = True
except Exception:  # pragma: no cover - fallback defensivo se Rich não estiver disponível
    _RICH_DISPONIVEL = False
    box = None
    Console = None
    Panel = None
    Progress = None
    Table = None
    Text = None

    def _rich_escape(texto):
        return str(texto)


VERSAO_ORQUESTRADOR = "v3.8"

ETAPAS_UI_NOMES = (
    "Coleta/Fontes",
    "Pré-limpeza HTML",
    "Extração LLM",
    "Consolidação & Realinhamento",
    "Grounding de Entidades",
    "Validação & QA",
    "Gravação do .md",
)
ETAPAS_UI = len(ETAPAS_UI_NOMES)

_RE_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CORES_NIVEL = {
    "ok": "green",
    "aviso": "yellow",
    "erro": "red",
    "info": "cyan",
    "dim": "dim",
}
_ICONE_NIVEL = {
    "ok": "✔",
    "aviso": "⚠",
    "erro": "✖",
    "info": "•",
}


def remover_ansi(texto):
    """Remove códigos de escape ANSI mantendo texto puro."""
    return _RE_ANSI.sub("", str(texto or ""))


def garantir_utf8_windows():
    """Garante codificação UTF-8 nos streams padrão no Windows/PowerShell sem quebrar redirecionamentos."""
    for stream in (sys.stdout, sys.stderr):
        try:
            enc = getattr(stream, "encoding", None)
            if stream is not None and hasattr(stream, "reconfigure") and (not enc or enc.lower() != "utf-8"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            continue


def detectar_modo_rich(sem_ui=False, stream=None, forcar_rich=None):
    """Decide se o modo Rich interativo deve ser ativado neste ambiente."""
    if sem_ui or not _RICH_DISPONIVEL:
        return False
    if os.environ.get("NO_COLOR", "").strip():
        return False
    if forcar_rich is not None:
        return bool(forcar_rich)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    alvo = stream if stream is not None else sys.stdout
    try:
        return bool(hasattr(alvo, "isatty") and alvo.isatty())
    except Exception:
        return False


def _separar_programa_edicao(nome):
    """Divide `'Programa #123'` em `('Programa', '#123')`; fallback para `('Programa', '—')`."""
    bruto = Path(str(nome or "")).stem.strip()
    if not bruto:
        return "—", "—"
    m = re.match(r"^(.*?)\s+(#\d+)\s*$", bruto)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return bruto, "—"


def _formatar_tempo_curto(segundos):
    if not segundos:
        return "—"
    seg = max(0, int(round(segundos)))
    if seg >= 60:
        return f"{seg // 60}m{seg % 60:02d}s"
    return f"{seg}s"


def _formatar_grounding_celula(res):
    texto = getattr(res, "grounding_resumo", "") or ""
    if texto and texto != "—":
        return texto
    inj = getattr(res, "grounding_injetados", 0) or 0
    corr = getattr(res, "grounding_corrigidos", 0) or 0
    if inj or corr:
        partes = []
        if inj:
            partes.append(f"+{inj}")
        if corr:
            partes.append(f"{corr} corr")
        return " / ".join(partes)
    return "0"


def _formatar_qa_celula(res):
    erros = getattr(res, "qa_erros", None)
    avisos = getattr(res, "qa_avisos", None)
    status = (getattr(res, "status", "") or "").lower()
    if erros is not None and avisos is not None and (
        erros > 0 or avisos > 0 or getattr(res, "caracteres", 0) > 0 or status in ("ok", "dry", "parcial")
    ):
        return f"{erros}/{avisos}"
    if getattr(res, "verificacao", ""):
        return "0/1" if getattr(res, "tem_aviso", False) else "0/0"
    return "—"


class PainelProgresso:
    """Controlador thread-safe de progresso por programa (Rich Live no TTY ou texto puro em fallback)."""

    def __init__(self, ui, configs, total_etapas=ETAPAS_UI):
        self.ui = ui
        self.configs = list(configs or [])
        self.total_etapas = max(1, int(total_etapas or ETAPAS_UI))
        self._lock = threading.Lock()
        self._progress = None
        self._tarefas = {}
        self._ultimo_plain = {}
        self._ativo = False

    def __enter__(self):
        if self.ui.modo_rich and Progress is not None:
            self._progress = Progress(
                SpinnerColumn(style="cyan"),
                TextColumn("{task.description}"),
                BarColumn(bar_width=20, style="dim", complete_style="cyan", finished_style="green"),
                TaskProgressColumn(),
                TimeElapsedColumn(),
                console=self.ui.console,
                transient=False,
            )
            self._progress.start()
            for cfg in self.configs:
                prog, ed = _separar_programa_edicao(getattr(cfg, "nome_final", "") or getattr(cfg, "titulo_base", ""))
                rotulo = f"{prog} {ed}".strip() if ed != "—" else prog
                self._tarefas[cfg.nome_final] = self._progress.add_task(
                    f"[bold]{_rich_escape(rotulo)}[/bold] [dim]· na fila[/dim]",
                    total=self.total_etapas,
                )
        self._ativo = True
        return self

    def __exit__(self, exc_type, exc, tb):
        self._ativo = False
        if self._progress is not None:
            try:
                self._progress.stop()
            except Exception:
                pass
            finally:
                try:
                    self.ui.console.show_cursor(True)
                except Exception:
                    pass
                self._progress = None
        if exc_type is KeyboardInterrupt:
            self.ui.mostrar_evento("Execução interrompida pelo usuário (Ctrl+C).", nivel="aviso")
        return False

    def atualizar_etapa(self, chave, etapa, detalhe="", passo=None, nivel="info"):
        """Atualiza etapa atual, detalhe e barra de progresso de um programa."""
        cor = _CORES_NIVEL.get(nivel, "cyan")
        prog, ed = _separar_programa_edicao(chave)
        rotulo = f"{prog} {ed}".strip() if ed != "—" else prog
        detalhe_limpo = str(detalhe or "").strip()

        with self._lock:
            if self._progress is not None and chave in self._tarefas:
                tid = self._tarefas[chave]
                desc = f"[bold]{_rich_escape(rotulo)}[/bold] [dim]·[/dim] [{cor}]{_rich_escape(etapa)}[/{cor}]"
                if detalhe_limpo:
                    desc += f" [dim]·[/dim] {detalhe_limpo}"
                kwargs = {"description": desc}
                if passo is not None:
                    kwargs["completed"] = min(max(0, int(passo)), self.total_etapas)
                self._progress.update(tid, **kwargs)
                return

            detalhe_plain = remover_ansi(Text.from_markup(detalhe_limpo).plain if (_RICH_DISPONIVEL and detalhe_limpo) else detalhe_limpo)
            etapa_plain = remover_ansi(etapa)
            assinatura = (etapa_plain, detalhe_plain)
            if self._ultimo_plain.get(chave) == assinatura:
                return
            self._ultimo_plain[chave] = assinatura
            linha = f"[{rotulo}] {etapa_plain}"
            if detalhe_plain:
                linha += f": {detalhe_plain}"
            self.ui._escrever_plain(linha)

    def concluir(self, chave, resumo="", status="ok"):
        """Finaliza a tarefa do programa no painel com ícone e cor por status."""
        nivel = "ok" if status in ("ok", "dry") else ("erro" if status == "erro" else "aviso")
        cor = _CORES_NIVEL[nivel]
        icone = _ICONE_NIVEL[nivel] if status != "ignorado" else "⏭"
        prog, ed = _separar_programa_edicao(chave)
        rotulo = f"{prog} {ed}".strip() if ed != "—" else prog
        resumo_limpo = str(resumo or "").strip()

        with self._lock:
            if self._progress is not None and chave in self._tarefas:
                tid = self._tarefas[chave]
                desc = f"[bold]{_rich_escape(rotulo)}[/bold] [dim]·[/dim] [{cor}]{icone} {_rich_escape(resumo_limpo or status)}[/{cor}]"
                self._progress.update(tid, description=desc, completed=self.total_etapas)
                self._progress.stop_task(tid)
                return

            resumo_plain = remover_ansi(Text.from_markup(resumo_limpo).plain if (_RICH_DISPONIVEL and resumo_limpo) else resumo_limpo)
            self.ui._escrever_plain(f"[{rotulo}] {icone} {resumo_plain or status}")


class UITerminal:
    """Facade de exibição no terminal com modo Rich (TTY) e fallback plain limpo."""

    def __init__(self, modo_rich=None, sem_ui=False, console=None, stream=None, versao=VERSAO_ORQUESTRADOR):
        garantir_utf8_windows()
        self.versao = versao
        self._stream = stream if stream is not None else sys.stdout
        if console is not None and not sem_ui and not os.environ.get("NO_COLOR", "").strip():
            self.modo_rich = True if modo_rich is None else bool(modo_rich)
        else:
            self.modo_rich = detectar_modo_rich(sem_ui=sem_ui, stream=self._stream, forcar_rich=modo_rich)

        if console is not None:
            self.console = console
        elif self.modo_rich and Console is not None:
            self.console = Console(file=self._stream, soft_wrap=True)
        else:
            self.console = None

    def _escrever_plain(self, texto):
        linha = remover_ansi(texto)
        try:
            self._stream.write(linha + "\n")
            if hasattr(self._stream, "flush"):
                self._stream.flush()
        except Exception:
            print(linha)

    def _renderizar_plain(self, obj, largura=120):
        if Console is None:
            return remover_ansi(str(obj))
        buf = io.StringIO()
        cons_tmp = Console(file=buf, no_color=True, force_terminal=False, width=largura, legacy_windows=False)
        cons_tmp.print(obj)
        return remover_ansi(buf.getvalue()).rstrip("\r\n")

    def construir_cabecalho(self, modo="Extração", total_programas=None, agora=None, detalhes=None):
        """Constroi o painel de cabeçalho Rich (ou retorna string se Rich indisponível)."""
        dt = agora or datetime.datetime.now()
        data_txt = dt.strftime("%d/%m/%Y %H:%M:%S")
        fila_txt = (
            f"{int(total_programas)} programa(s) na fila"
            if total_programas is not None
            else "Aguardando coleta"
        )
        if not self.modo_rich or Panel is None or Table is None:
            base = f"=== Espelho Mágico {self.versao} | {data_txt} | Modo: {modo} | Fila: {fila_txt} ==="
            if detalhes:
                base += f"\n{detalhes}"
            return base

        grade = Table.grid(padding=(0, 2))
        grade.add_column(style="bold cyan", no_wrap=True)
        grade.add_column()
        grade.add_row("Versão", f"[bold]{_rich_escape(self.versao)}[/bold]  [dim]·[/dim]  {data_txt}")
        grade.add_row("Modo", _rich_escape(modo))
        grade.add_row("Fila", _rich_escape(fila_txt))
        if detalhes:
            grade.add_row("Alvo", _rich_escape(detalhes))
        return Panel(
            grade,
            title="✨ Espelho Mágico",
            title_align="left",
            border_style="cyan",
            expand=False,
        )

    def mostrar_cabecalho(self, modo="Extração", total_programas=None, agora=None, detalhes=None):
        cab = self.construir_cabecalho(
            modo=modo,
            total_programas=total_programas,
            agora=agora,
            detalhes=detalhes,
        )
        if self.modo_rich and self.console is not None:
            self.console.print()
            self.console.print(cab)
        else:
            self._escrever_plain(cab)

    def mostrar_regra(self, titulo):
        if self.modo_rich and self.console is not None:
            self.console.rule(f"[bold cyan]{_rich_escape(titulo)}[/bold cyan]")
        else:
            self._escrever_plain(f"--- {titulo} ---")

    def mostrar_evento(self, mensagem, nivel="info"):
        cor = _CORES_NIVEL.get(nivel, "cyan")
        icone = _ICONE_NIVEL.get(nivel, "•")
        if self.modo_rich and self.console is not None:
            self.console.print(f"[{cor}]{icone} {_rich_escape(mensagem)}[/{cor}]")
        else:
            rotulo = {"ok": "OK", "aviso": "AVISO", "erro": "ERRO", "info": "INFO"}.get(nivel, "INFO")
            self._escrever_plain(f"[{rotulo}] {mensagem}")

    def mostrar_renderable(self, obj, fallback_texto=""):
        if obj is None:
            return
        if self.modo_rich and self.console is not None:
            self.console.print(obj)
        elif fallback_texto:
            self._escrever_plain(fallback_texto)
        else:
            self._escrever_plain(self._renderizar_plain(obj))

    @contextmanager
    def iniciar_execucao_programas(self, configs, total_etapas=ETAPAS_UI):
        painel = PainelProgresso(self, configs, total_etapas=total_etapas)
        with painel:
            yield painel

    def construir_tabela_resumo_final(self, resultados, total_segundos):
        """Monta a tabela resumo de execução com as 7 colunas operacionais."""
        lista = sorted(list(resultados or []), key=lambda r: getattr(r, "nome", ""))
        tempo_total_txt = _formatar_tempo_curto(total_segundos)
        if not self.modo_rich or Table is None:
            linhas = [
                f"=== Resumo da Execução ({len(lista)} programa(s) · Tempo total: {tempo_total_txt}) ===",
                "Programa | Edição | Fontes | Grounding | QA (Erros/Avisos) | Tempo | Status",
            ]
            for r in lista:
                prog, ed = _separar_programa_edicao(getattr(r, "nome", ""))
                fontes = str(getattr(r, "fontes", 0) or "—")
                gr = _formatar_grounding_celula(r)
                qa = _formatar_qa_celula(r)
                tmp = _formatar_tempo_curto(getattr(r, "segundos", 0))
                st = (getattr(r, "status", "") or "").upper()
                res_txt = getattr(r, "resumo", "") or getattr(r, "mensagem", "")
                linhas.append(f"{prog} | {ed} | {fontes} | {gr} | {qa} | {tmp} | {st} ({res_txt})")
            return "\n".join(linhas)

        tabela = Table(
            title="📊 Resumo da execução",
            title_justify="left",
            title_style="bold cyan",
            box=box.ROUNDED,
            border_style="cyan",
            expand=False,
        )
        tabela.add_column("Programa", style="bold")
        tabela.add_column("Edição", justify="right", no_wrap=True)
        tabela.add_column("Fontes", justify="center", no_wrap=True)
        tabela.add_column("Grounding", justify="center", no_wrap=True)
        tabela.add_column("QA (Erros/Avisos)", justify="center", no_wrap=True)
        tabela.add_column("Tempo", justify="right", no_wrap=True)
        tabela.add_column("Status")

        for r in lista:
            prog, ed = _separar_programa_edicao(getattr(r, "nome", ""))
            fontes = getattr(r, "fontes", 0) or 0
            fontes_txt = str(fontes) if fontes else "—"
            gr_txt = _formatar_grounding_celula(r)
            qa_raw = _formatar_qa_celula(r)
            qa_erros = getattr(r, "qa_erros", 0) or 0
            qa_avisos = getattr(r, "qa_avisos", 0) or 0
            if qa_raw == "—":
                qa_fmt = "[dim]—[/dim]"
            elif qa_erros > 0:
                qa_fmt = f"[bold red]{qa_raw}[/bold red]"
            elif qa_avisos > 0 or getattr(r, "tem_aviso", False):
                qa_fmt = f"[yellow]{qa_raw}[/yellow]"
            else:
                qa_fmt = f"[green]{qa_raw}[/green]"

            status_raw = (getattr(r, "status", "") or "ok").lower()
            cor = {"ok": "green", "dry": "green", "parcial": "yellow", "ignorado": "yellow", "erro": "red"}.get(status_raw, "white")
            icone = _ICONE_NIVEL.get("ok" if status_raw in ("ok", "dry") else ("erro" if status_raw == "erro" else "aviso"), "•")
            if status_raw == "ignorado":
                icone = "⏭"
            res_txt = getattr(r, "resumo", "") or getattr(r, "mensagem", "") or status_raw
            status_fmt = f"[{cor}]{icone} {_rich_escape(res_txt)}[/{cor}]"
            drive_id = getattr(r, "drive_id", "") or ""
            if drive_id:
                url_drive = f"https://drive.google.com/file/d/{drive_id}/view"
                status_fmt += f" [link={url_drive}][bold cyan]Drive ↗[/bold cyan][/link]"

            tabela.add_row(
                _rich_escape(prog),
                _rich_escape(ed),
                fontes_txt,
                _rich_escape(gr_txt),
                qa_fmt,
                _formatar_tempo_curto(getattr(r, "segundos", 0)),
                status_fmt,
            )

        tabela.caption = f"⏱ Tempo total da rodada: {tempo_total_txt} · {len(lista)} programa(s)"
        tabela.caption_justify = "left"
        return tabela

    def mostrar_resumo_final(self, resultados, total_segundos):
        resumo = self.construir_tabela_resumo_final(resultados, total_segundos)
        if self.modo_rich and self.console is not None:
            self.console.print()
            self.console.print(resumo)
        else:
            self._escrever_plain(resumo)
