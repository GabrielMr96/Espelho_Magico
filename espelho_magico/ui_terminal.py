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
    from rich.console import Console, Group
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
    from rich.table import Column, Table
    from rich.text import Text

    _RICH_DISPONIVEL = True
except Exception:  # pragma: no cover - fallback defensivo se Rich não estiver disponível
    _RICH_DISPONIVEL = False
    box = None
    Column = None
    Console = None
    Group = None
    Panel = None
    Progress = None
    Table = None
    Text = None

    def _rich_escape(texto):
        return str(texto)


try:
    from .log import console as _log_console
except Exception:  # pragma: no cover
    _log_console = None


VERSAO_ORQUESTRADOR = "v7.3.1-alpha"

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
_RE_EMOJI_PROGRESSO = re.compile(
    "["
    "\U0001F1E0-\U0001FAFF"
    "\u2300-\u23FF"
    "\u2600-\u269F"
    "\u26A0-\u26FF"
    "\u2700-\u2713"
    "\u2715"
    "\u2717-\u27BF"
    "\u2B50\u2B55\uFE0F\u200D"
    "]+",
    flags=re.UNICODE,
)


def _sanitizar_linha_progresso(texto):
    """Garante texto em linha única sem emojis de largura ambígua para o Rich Live no Windows/VS Code."""
    limpo = _RE_EMOJI_PROGRESSO.sub("", str(texto or ""))
    limpo = re.sub(r"[\r\n\t]+", " ", limpo)
    return re.sub(r" {2,}", " ", limpo).strip()


def _criar_progresso_rich(console):
    """Cria `Progress` com coluna de descrição `ratio=1, no_wrap=True, overflow='ellipsis'` e `expand=True`."""
    def _col_fixa():
        return Column(no_wrap=True) if Column is not None else None

    col_desc = Column(ratio=1, no_wrap=True, overflow="ellipsis") if Column is not None else None
    return Progress(
        SpinnerColumn(spinner_name="line", style="cyan", table_column=_col_fixa()),
        TextColumn("{task.description}", table_column=col_desc),
        BarColumn(
            bar_width=20,
            style="dim",
            complete_style="cyan",
            finished_style="green",
            table_column=_col_fixa(),
        ),
        TaskProgressColumn(table_column=_col_fixa()),
        TimeElapsedColumn(table_column=_col_fixa()),
        console=console,
        expand=True,
        refresh_per_second=5,
        transient=False,
    )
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
        base = texto
    else:
        inj = getattr(res, "grounding_injetados", 0) or 0
        corr = getattr(res, "grounding_corrigidos", 0) or 0
        if inj or corr:
            partes = []
            if inj:
                partes.append(f"+{inj}")
            if corr:
                partes.append(f"{corr} corr")
            base = " / ".join(partes)
        else:
            base = "0"
    modelo_gr = str(getattr(res, "grounding_modelo", "") or "").strip()
    if modelo_gr:
        from .ui import encurtar_nome_modelo

        mod_curto = encurtar_nome_modelo(modelo_gr)
        seg_gr = float(getattr(res, "grounding_segundos", 0.0) or 0.0)
        if seg_gr > 0:
            seg_txt = f"{seg_gr:.1f}s".replace(".", ",")
            return f"{base} · {mod_curto} {seg_txt}"
        return f"{base} · {mod_curto}"
    return base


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
            self._progress = _criar_progresso_rich(self.ui.console)
            for cfg in self.configs:
                prog, ed = _separar_programa_edicao(getattr(cfg, "nome_final", "") or getattr(cfg, "titulo_base", ""))
                rotulo = _sanitizar_linha_progresso(f"{prog} {ed}".strip() if ed != "—" else prog)
                self._tarefas[cfg.nome_final] = self._progress.add_task(
                    f"[bold]{_rich_escape(rotulo)}[/bold] [dim]· na fila[/dim]",
                    total=self.total_etapas,
                )
            self._progress.start()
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
        rotulo = _sanitizar_linha_progresso(f"{prog} {ed}".strip() if ed != "—" else prog)
        etapa_limpa = _sanitizar_linha_progresso(etapa)
        detalhe_limpo = _sanitizar_linha_progresso(detalhe)

        with self._lock:
            if self._progress is not None and chave in self._tarefas:
                tid = self._tarefas[chave]
                desc = f"[bold]{_rich_escape(rotulo)}[/bold] [dim]·[/dim] [{cor}]{_rich_escape(etapa_limpa)}[/{cor}]"
                if detalhe_limpo:
                    desc += f" [dim]·[/dim] {detalhe_limpo}"
                kwargs = {"description": desc}
                if passo is not None:
                    kwargs["completed"] = min(max(0, int(passo)), self.total_etapas)
                self._progress.update(tid, **kwargs)
                return

            detalhe_plain = remover_ansi(Text.from_markup(detalhe_limpo).plain if (_RICH_DISPONIVEL and detalhe_limpo) else detalhe_limpo)
            etapa_plain = remover_ansi(etapa_limpa)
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
        icone = {"ok": "✔", "aviso": "!", "erro": "✖"}[nivel] if status != "ignorado" else "--"
        prog, ed = _separar_programa_edicao(chave)
        rotulo = _sanitizar_linha_progresso(f"{prog} {ed}".strip() if ed != "—" else prog)
        resumo_limpo = _sanitizar_linha_progresso(resumo)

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
            self.console = _log_console if (stream is None and _log_console is not None) else Console(file=self._stream)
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

    def construir_cabecalho(self, modo="Extração", total_programas=None, agora=None, detalhes=None, opcoes=None):
        """Constroi o painel único de cabeçalho Rich (ou retorna string se Rich indisponível)."""
        dt = agora or datetime.datetime.now()
        data_txt = dt.strftime("%d/%m/%Y %H:%M:%S")
        fila_txt = (
            f"{int(total_programas)} programa(s) na fila"
            if total_programas is not None
            else "Aguardando coleta"
        )
        linhas_opcoes = []
        badges = []
        if opcoes is not None:
            try:
                from . import config as _cfg

                so_rss = bool(getattr(opcoes, "so_rss", False))
                verbose = bool(getattr(opcoes, "verbose", False))
                urls = getattr(opcoes, "urls", None) or []
                web = (not urls) and bool(getattr(opcoes, "verificar_web", True)) and bool(getattr(_cfg, "VERIFICAR_FONTES_WEB", True))
                if urls:
                    origem = "URL(s) informada(s)"
                elif so_rss:
                    origem = "Feeds RSS oficiais (modo --so-rss)"
                else:
                    origem = "Gmail (não lidos)" + (" + sites & feeds RSS oficiais" if web else "")

                ia = (getattr(opcoes, "ia", "") or getattr(_cfg, "IA_PADRAO", "gemini")).lower()
                if ia != "perplexity":
                    chaves = getattr(_cfg, "GEMINI_API_KEYS", ()) or ()
                    chaves_txt = f" · {len(chaves)} chave(s) com rotação + circuit breaker"
                    modelos = list(getattr(_cfg, "GEMINI_MODELS", ()) or ())
                    if verbose or len(modelos) <= 3:
                        modelos_txt = " → ".join(modelos)
                    else:
                        top3 = " → ".join(modelos[:3])
                        modelos_txt = f"{top3} (+{len(modelos) - 3} fallbacks)"
                else:
                    chaves_txt = ""
                    modelos_txt = ""

                workers = getattr(opcoes, "max_workers", 0) or getattr(_cfg, "MAX_WORKERS", 1)
                max_chars = int(getattr(_cfg, "MAX_CHARS_POR_CHAMADA", 16000))
                pasta = getattr(_cfg, "DRY_RUN_DIR", "") if getattr(opcoes, "dry_run", False) else getattr(_cfg, "RESULTADOS_DIR", "")
                destino = str(pasta) + (" (dry-run: sem Drive e sem marcar e-mails)" if getattr(opcoes, "dry_run", False) else " + Google Drive")

                linhas_opcoes.append(("Origem", origem))
                linhas_opcoes.append(("IA", f"{ia}{chaves_txt}"))
                if modelos_txt:
                    linhas_opcoes.append(("Modelos", modelos_txt))
                linhas_opcoes.append(("Execução", f"até {workers} em paralelo · fatias de {max_chars:,} chars · cache de partes ativo"))
                linhas_opcoes.append(("Saída", destino))

                turno_cfg = (getattr(opcoes, "turno", "") or "").strip().lower()
                if getattr(opcoes, "respeitar_grade", False) or turno_cfg:
                    grupos = getattr(opcoes, "grupos", None) or []
                    if grupos or urls:
                        turno_desc = "bypass (filtro explícito)"
                    else:
                        turno_eff = turno_cfg or _cfg.detectar_turno_atual()
                        turno_desc = f"{turno_eff}" + (" (auto)" if not turno_cfg else "")
                        if getattr(opcoes, "forcar", False):
                            turno_desc += " · --forcar (permite refazer edição de hoje)"
                    linhas_opcoes.append(("Grade", turno_desc))

                if getattr(opcoes, "dry_run", False):
                    badges.append("[DRY-RUN]")
                if so_rss:
                    badges.append("[SÓ RSS]")
                if verbose:
                    badges.append("[VERBOSE]")
            except Exception:
                linhas_opcoes = []

        if not self.modo_rich or Panel is None or Table is None:
            base = f"=== Espelho Mágico {self.versao} | {data_txt} | Modo: {modo} | Fila: {fila_txt} ==="
            if detalhes:
                base += f"\n{detalhes}"
            for k_op, v_op in linhas_opcoes:
                base += f"\n  - {k_op}: {v_op}"
            return base

        grade = Table.grid(padding=(0, 2))
        grade.add_column(style="bold cyan", no_wrap=True)
        grade.add_column()
        grade.add_row("Versão", f"[bold]{_rich_escape(self.versao)}[/bold]  [dim]·[/dim]  {data_txt}")
        grade.add_row("Modo", _rich_escape(modo))
        if opcoes is None or total_programas is not None:
            grade.add_row("Fila", _rich_escape(fila_txt))
        if detalhes:
            grade.add_row("Alvo", _rich_escape(detalhes))
        for k_op, v_op in linhas_opcoes:
            grade.add_row(_rich_escape(k_op), _rich_escape(v_op))
        suf_titulo = (" " + " ".join(f"[yellow]{_rich_escape(b)}[/yellow]" for b in badges)) if badges else ""
        return Panel(
            grade,
            title=f"✨ Espelho Mágico {_rich_escape(self.versao)}{suf_titulo}",
            title_align="left",
            border_style="cyan",
            expand=False,
        )

    def mostrar_cabecalho(self, modo="Extração", total_programas=None, agora=None, detalhes=None, opcoes=None):
        cab = self.construir_cabecalho(
            modo=modo,
            total_programas=total_programas,
            agora=agora,
            detalhes=detalhes,
            opcoes=opcoes,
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

    @contextmanager
    def iniciar_progresso_simples(self, descricao, total=None):
        """Barra de progresso simples (Rich em TTY, texto puro em ``--sem-ui``) com restauração segura."""
        if not self.modo_rich or Progress is None or self.console is None:
            self._escrever_plain(f"[INFO] {descricao}...")

            def _avancar_plain(atual=None, total_itens=None, detalhe=""):
                alvo_tot = total_itens if total_itens is not None else total
                prog_txt = f"{atual}/{alvo_tot}" if (atual is not None and alvo_tot) else (str(atual) if atual is not None else "")
                partes = [p for p in (prog_txt, remover_ansi(detalhe)) if p]
                if partes:
                    self._escrever_plain(f"  - {' · '.join(partes)}")

            yield _avancar_plain
            return

        desc_limpa = _sanitizar_linha_progresso(descricao)
        progresso = _criar_progresso_rich(self.console)
        tid = progresso.add_task(f"[bold cyan]{_rich_escape(desc_limpa)}[/bold cyan]", total=total)
        progresso.start()
        try:
            def _avancar_rich(atual=None, total_itens=None, detalhe=""):
                kwargs = {}
                if total_itens is not None:
                    kwargs["total"] = total_itens
                if atual is not None:
                    kwargs["completed"] = atual
                det_limpo = _sanitizar_linha_progresso(detalhe)
                if det_limpo:
                    kwargs["description"] = (
                        f"[bold cyan]{_rich_escape(desc_limpa)}[/bold cyan] [dim]·[/dim] {_rich_escape(det_limpo)}"
                    )
                progresso.update(tid, **kwargs)

            yield _avancar_rich
        except KeyboardInterrupt:
            self.console.print("[yellow]⚠ Operação interrompida pelo usuário.[/yellow]")
            raise
        finally:
            try:
                progresso.stop()
            except Exception:
                pass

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

    def construir_detalhes_qa_resumo(self, resultados):
        """Constroi bloco compacto detalhando códigos e mensagens de QA para programas com erros/avisos."""
        try:
            itens = []
            tem_erro = False
            for r in sorted(list(resultados or []), key=lambda x: getattr(x, "nome", "")):
                detalhes = list(getattr(r, "qa_detalhes", None) or [])
                if not detalhes:
                    continue
                prog_nome = str(getattr(r, "nome", "") or "Programa")
                for d in detalhes:
                    if isinstance(d, dict):
                        nivel = str(d.get("nivel") or "aviso").lower()
                        cod = str(d.get("codigo") or "").strip()
                        msg = str(d.get("msg") or "").strip()
                    else:
                        nivel = "aviso"
                        cod = ""
                        msg = str(d or "").strip()
                    if not (cod or msg):
                        continue
                    if nivel == "erro":
                        tem_erro = True
                    itens.append((prog_nome, nivel, cod, msg))
            if not itens:
                return None

            if not self.modo_rich or Panel is None:
                linhas = ["=== Detalhes de QA ==="]
                for prog_nome, nivel, cod, msg in itens:
                    rot = "ERRO" if nivel == "erro" else "AVISO"
                    cod_txt = f"{cod}: " if cod else ""
                    linhas.append(f"- {prog_nome} [{rot}] {cod_txt}{msg}")
                return "\n".join(linhas)

            linhas_rich = []
            for prog_nome, nivel, cod, msg in itens:
                if nivel == "erro":
                    cor = "bold red"
                    icone = "✖"
                else:
                    cor = "yellow"
                    icone = "⚠"
                cod_txt = f"[bold]{_rich_escape(cod)}[/bold] — " if cod else ""
                linhas_rich.append(
                    f"[{cor}]{icone}[/{cor}] [bold]{_rich_escape(prog_nome)}[/bold]: "
                    f"{cod_txt}{_rich_escape(msg)}"
                )
            return Panel(
                "\n".join(linhas_rich),
                title="🩺 Detalhes dos avisos/erros de QA",
                title_align="left",
                border_style="red" if tem_erro else "yellow",
                expand=False,
            )
        except Exception:
            return None

    def construir_painel_spotify_resumo(self, resultados):
        """Constroi painel/bloco compacto com os caminhos de copy do Spotify gerados na rodada."""
        try:
            itens = []
            for r in sorted(list(resultados or []), key=lambda x: getattr(x, "nome", "")):
                cam = str(getattr(r, "caminho_spotify", "") or "").strip()
                if not cam:
                    continue
                prog_nome = str(getattr(r, "nome", "") or "Programa")
                itens.append((prog_nome, cam))
            if not itens:
                return None

            if not self.modo_rich or Panel is None:
                linhas = ["=== Copy Spotify pronto (Título + HTML) ==="]
                for prog_nome, cam in itens:
                    linhas.append(f"- {prog_nome}: {cam}")
                return "\n".join(linhas)

            linhas_rich = [
                f"[green]✔[/green] [bold]{_rich_escape(prog_nome)}[/bold]: [cyan]{_rich_escape(cam)}[/cyan]"
                for prog_nome, cam in itens
            ]
            return Panel(
                "\n".join(linhas_rich),
                title="🎧 Copy Spotify pronto (Título + HTML)",
                title_align="left",
                border_style="green",
                expand=False,
            )
        except Exception:
            return None

    def mostrar_resumo_final(self, resultados, total_segundos):
        resumo = self.construir_tabela_resumo_final(resultados, total_segundos)
        det_qa = self.construir_detalhes_qa_resumo(resultados)
        painel_sp = self.construir_painel_spotify_resumo(resultados)
        if self.modo_rich and self.console is not None:
            self.console.print()
            self.console.print(resumo)
            if painel_sp is not None:
                self.console.print(painel_sp)
            if det_qa is not None:
                self.console.print(det_qa)
        else:
            self._escrever_plain(resumo)
            if painel_sp is not None:
                self._escrever_plain(painel_sp)
            if det_qa is not None:
                self._escrever_plain(det_qa)

    def construir_painel_alertas_saude(self, diag):
        """Retorna painel compacto de alertas quando há anomalias, ou ``None`` se tudo saudável."""
        alertas = list((diag or {}).get("alertas") or [])
        if not alertas:
            return None

        tem_critico = any(a.get("severidade") == "critico" for a in alertas)
        if not self.modo_rich or Panel is None:
            linhas = ["=== Alertas de Saúde do Pipeline ==="]
            for a in alertas:
                sev = "CRITICO" if a.get("severidade") == "critico" else "AVISO"
                linhas.append(f"- [{sev}] {a.get('mensagem', '')}")
            return "\n".join(linhas)

        linhas_rich = []
        for a in alertas:
            if a.get("severidade") == "critico":
                prefixo = "[bold red]✖[/bold red]"
            else:
                prefixo = "[yellow]⚠[/yellow]"
            linhas_rich.append(f"{prefixo} {_rich_escape(a.get('mensagem', ''))}")

        return Panel(
            "\n".join(linhas_rich),
            title="🩺 Alertas de Saúde do Pipeline",
            title_align="left",
            border_style="red" if tem_critico else "yellow",
            expand=False,
        )

    def mostrar_alertas_saude(self, diag):
        painel = self.construir_painel_alertas_saude(diag)
        if painel is None:
            return
        if self.modo_rich and self.console is not None:
            self.console.print()
            self.console.print(painel)
        else:
            self._escrever_plain(painel)

    def construir_painel_saude_completo(self, diag):
        """Constroi painel completo do comando ``--saude`` em modo Rich ou plain."""
        info = diag or {}
        alertas = list(info.get("alertas") or [])
        feeds = list(info.get("feeds") or [])
        chaves = list(info.get("chaves") or [])
        oauth = dict(info.get("oauth") or {})
        qa = list(info.get("qa") or [])
        atualizado = info.get("atualizado_em") or "sem registro"

        if not self.modo_rich or Table is None or Panel is None or Group is None:
            linhas = [f"=== Saúde do Pipeline (atualizado em: {atualizado}) ==="]
            if alertas:
                linhas.append("Alertas ativos:")
                for a in alertas:
                    sev = "CRITICO" if a.get("severidade") == "critico" else "AVISO"
                    linhas.append(f"  - [{sev}] {a.get('mensagem', '')}")
            else:
                linhas.append("Alertas: nenhum problema detectado.")

            linhas.append("Feeds RSS:")
            if feeds:
                for f in feeds:
                    dt_item = f.get("data_item_mais_recente") or "—"
                    linhas.append(
                        f"  - {f.get('fonte', '?')}: {f.get('situacao', '?')} | "
                        f"último item={dt_item} | falhas={f.get('falhas_consecutivas', 0)}"
                    )
            else:
                linhas.append("  - (sem registros de feeds RSS ainda)")

            linhas.append("Chaves Gemini (24h):")
            if chaves:
                for c in chaves:
                    linhas.append(
                        f"  - {c.get('chave', '?')}: {c.get('situacao', '?')} | "
                        f"429={c.get('qtd_429', 0)} | timeout={c.get('qtd_timeout', 0)} | "
                        f"fallback={c.get('qtd_fallback', 0)}"
                    )
            else:
                linhas.append("  - (sem eventos de chaves Gemini nas últimas 24h)")

            linhas.append(
                f"OAuth Google: {oauth.get('situacao', 'ok')} | "
                f"falhas_consecutivas={oauth.get('falhas_consecutivas', 0)}"
            )
            if qa:
                linhas.append("QA por programa:")
                for q in qa:
                    linhas.append(
                        f"  - {q.get('programa', '?')}: {q.get('situacao', 'ok')} | "
                        f"erros={q.get('erros_ultimo', 0)} | avisos={q.get('avisos_ultimo', 0)} "
                        f"(recorrência {q.get('recorrencia', '0/0')})"
                    )
            return "\n".join(linhas)

        blocos = []
        painel_alerta = self.construir_painel_alertas_saude(info)
        if painel_alerta is not None:
            blocos.append(painel_alerta)
        else:
            blocos.append(
                Panel(
                    f"[green]✔ Sistema saudável — nenhuma anormalidade detectada.[/green]\n[dim]Última atualização: {_rich_escape(str(atualizado))}[/dim]",
                    title="🩺 Monitor de Saúde Passivo",
                    title_align="left",
                    border_style="green",
                    expand=False,
                )
            )

        tab_feeds = Table(title="Feeds RSS", box=box.ROUNDED, border_style="cyan", expand=False)
        tab_feeds.add_column("Fonte", style="bold")
        tab_feeds.add_column("Status", justify="center")
        tab_feeds.add_column("Último item", justify="center")
        tab_feeds.add_column("Falhas", justify="right")
        tab_feeds.add_column("Detalhe")
        if feeds:
            for f in feeds:
                sit = f.get("situacao", "ok")
                cor_s = "green" if sit == "ok" else ("red" if sit == "erro" else "yellow")
                det = f.get("ultima_mensagem_erro") or (
                    f"HTTP {f.get('ultimo_status_http')}" if f.get("ultimo_status_http") else "—"
                )
                tab_feeds.add_row(
                    _rich_escape(f.get("fonte", "?")),
                    f"[{cor_s}]{_rich_escape(sit.upper())}[/{cor_s}]",
                    _rich_escape(str(f.get("data_item_mais_recente") or "—")),
                    str(f.get("falhas_consecutivas", 0)),
                    _rich_escape(str(det)[:60]),
                )
        else:
            tab_feeds.add_row("[dim]Sem registros ainda[/dim]", "—", "—", "0", "[dim]Execute o pipeline para popular[/dim]")
        blocos.append(tab_feeds)

        tab_chaves = Table(title="Chaves Gemini (últimas 24h)", box=box.ROUNDED, border_style="cyan", expand=False)
        tab_chaves.add_column("Chave", style="bold")
        tab_chaves.add_column("Status", justify="center")
        tab_chaves.add_column("429", justify="right")
        tab_chaves.add_column("Timeout", justify="right")
        tab_chaves.add_column("Fallback", justify="right")
        tab_chaves.add_column("Último sucesso")
        if chaves:
            for c in chaves:
                sit = c.get("situacao", "ok")
                cor_c = "green" if sit == "ok" else ("red" if sit == "critico" else "yellow")
                ult_ok = str(c.get("ultimo_sucesso") or "—")[:19].replace("T", " ")
                tab_chaves.add_row(
                    _rich_escape(c.get("chave", "?")),
                    f"[{cor_c}]{_rich_escape(sit.upper())}[/{cor_c}]",
                    str(c.get("qtd_429", 0)),
                    str(c.get("qtd_timeout", 0)),
                    str(c.get("qtd_fallback", 0)),
                    _rich_escape(ult_ok),
                )
        else:
            tab_chaves.add_row("[dim]Sem eventos 24h[/dim]", "—", "0", "0", "0", "—")
        blocos.append(tab_chaves)

        tab_oauth_qa = Table(title="OAuth Google & QA Recorrente", box=box.ROUNDED, border_style="cyan", expand=False)
        tab_oauth_qa.add_column("Componente / Programa", style="bold")
        tab_oauth_qa.add_column("Status", justify="center")
        tab_oauth_qa.add_column("Resumo")
        oauth_sit = oauth.get("situacao", "ok")
        cor_o = "green" if oauth_sit == "ok" else "red"
        oauth_det = (
            f"Falhas consecutivas: {oauth.get('falhas_consecutivas', 0)}"
            if oauth.get("falhas_consecutivas", 0)
            else f"Último sucesso: {str(oauth.get('ultimo_sucesso') or '—')[:19].replace('T', ' ')}"
        )
        tab_oauth_qa.add_row("Google OAuth", f"[{cor_o}]{oauth_sit.upper()}[/{cor_o}]", _rich_escape(oauth_det))
        for q in qa:
            sit_q = q.get("situacao", "ok")
            cor_q = "green" if sit_q == "ok" else ("red" if sit_q == "critico" else "yellow")
            ed_txt = f"#{q['ultima_edicao']}" if q.get("ultima_edicao") is not None else "—"
            tab_oauth_qa.add_row(
                _rich_escape(q.get("programa", "?")),
                f"[{cor_q}]{sit_q.upper()}[/{cor_q}]",
                f"{ed_txt} · erros={q.get('erros_ultimo', 0)}, avisos={q.get('avisos_ultimo', 0)} ({q.get('recorrencia', '0/0')})",
            )
        blocos.append(tab_oauth_qa)
        return Group(*blocos)

    def mostrar_painel_saude_completo(self, diag):
        painel = self.construir_painel_saude_completo(diag)
        if self.modo_rich and self.console is not None:
            self.console.print()
            self.console.print(painel)
        else:
            self._escrever_plain(painel)

    def selecionar_arquivos_pos_producao(self, candidatos, input_fn=input):
        """Exibe menu rápido (Rich em TTY ou lista plain) para selecionar takes de hoje em Downloads."""
        from .pos_producao import classificar_midia, parsear_selecao_menu

        lista = list(candidatos or [])
        if not lista:
            return []

        if self.modo_rich and Table is not None and self.console is not None:
            tab = Table(title="🎬 Takes novos de hoje em Downloads", box=box.ROUNDED, border_style="cyan", expand=False)
            tab.add_column("#", justify="right", style="bold cyan", no_wrap=True)
            tab.add_column("Tipo", justify="center", no_wrap=True)
            tab.add_column("Arquivo", style="bold")
            tab.add_column("Tamanho", justify="right", no_wrap=True)
            tab.add_column("Modificado", justify="center", no_wrap=True)
            for idx, arq in enumerate(lista, start=1):
                tipo = (classificar_midia(arq) or "?").upper()
                try:
                    st = arq.stat()
                    tam_mb = f"{st.st_size / (1024 * 1024):.1f} MB"
                    hora = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%H:%M")
                except Exception:
                    tam_mb, hora = "—", "—"
                tab.add_row(str(idx), tipo, _rich_escape(arq.name), tam_mb, hora)
            self.console.print()
            self.console.print(tab)
            self.console.print("[dim]Digite os números separados por vírgula/faixa (ex.: 1,3 ou 1-2), 'todos', ou Enter para cancelar.[/dim]")
        else:
            self._escrever_plain("=== Takes novos de hoje em Downloads ===")
            for idx, arq in enumerate(lista, start=1):
                tipo = (classificar_midia(arq) or "?").upper()
                try:
                    st = arq.stat()
                    tam_mb = f"{st.st_size / (1024 * 1024):.1f} MB"
                    hora = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%H:%M")
                except Exception:
                    tam_mb, hora = "—", "—"
                self._escrever_plain(f"  [{idx}] [{tipo}] {arq.name} ({tam_mb} · {hora})")
            self._escrever_plain("Digite os números (ex.: 1,3 ou 1-2), 'todos', ou Enter para cancelar:")

        try:
            resp = input_fn("Seleção: ")
        except EOFError:
            return []
        indices = parsear_selecao_menu(resp, len(lista))
        return [lista[i] for i in indices]
