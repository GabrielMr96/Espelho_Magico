"""Componentes visuais do terminal (Rich): painéis, tabelas, status e notificação sonora."""
import datetime
import email.utils
import json
import sys
from collections import Counter
from pathlib import Path

from rich import box
from rich.panel import Panel
from rich.table import Table

from . import config
from .consolidacao import extrair_data_de_texto
from .deduplicacao import contar_urls_controle_noticias
from .llm import modelo_eh_inferior
from .log import escape
from .rss_client import janela_horaria_liberada
from .ui_terminal import VERSAO_ORQUESTRADOR
from .validacao import renderizar_relatorio
from .web_sources import (
    _FUSO_BRT,
    carregar_controle_fontes,
    maior_edicao_existente,
    ultima_data_extraida_local,
)

_ICONE_STATUS = {"ok": "✅", "parcial": "⚠️", "erro": "❌", "ignorado": "⏭️", "dry": "🧪"}
_LIMITE_NOTEBOOKLM_CURTO = 12 * 1024  # < 12 KB -> Padrão (enxuto); >= 12 KB -> Padrão
_LIMITE_NOTEBOOKLM_MEGA = 30 * 1024   # > 30 KB -> Mega-edição (risco de 2ª metade acelerada)

_CLUSTERS_PROGRAMA = (
    (("boletim fora de ordem", "fechamento de caixa"), "Cluster 1"),
    (("pipoca vencida", "controle quebrado", "gol contra"), "Cluster 2"),
    (("alucinação sintética", "alucinacao sintetica", "hackeando o problema", "ata de reunião", "ata de reuniao", "diagnóstico sincero", "diagnostico sincero"), "Cluster 3"),
    (("out of order dispatch", "dispatch"), "EN"),
)


def identificar_cluster_programa(nome):
    """Retorna o rótulo do prompt de cluster correspondente ao programa (ex.: 'Cluster 1', 'Cluster 2', 'Cluster 3', 'EN')."""
    low = (nome or "").strip().lower()
    if not low:
        return ""
    for prefixos, rotulo in _CLUSTERS_PROGRAMA:
        if any(p in low for p in prefixos):
            return rotulo
    return ""


def formatar_kb(caracteres):
    """Formata contagem de caracteres/bytes aproximada em KB com vírgula decimal."""
    return f"{caracteres / 1024:.1f} KB".replace(".", ",")


def dica_notebooklm(caracteres, nome=""):
    """Indica o prompt de cluster e o modo Padrão/Default no NotebookLM conforme o programa e o volume."""
    if not caracteres:
        return "—"
    cluster = identificar_cluster_programa(nome)
    modo_base = "Default" if cluster == "EN" else "Padrão"
    prefixo = f"[bold]{cluster}[/bold] · " if cluster else ""
    if caracteres < _LIMITE_NOTEBOOKLM_CURTO:
        return f"{prefixo}[cyan]{modo_base} (enxuto)[/cyan]"
    if caracteres > _LIMITE_NOTEBOOKLM_MEGA:
        return f"{prefixo}[bold red]⚠ {modo_base} (mega)[/bold red]"
    return f"{prefixo}[green]{modo_base}[/green]"


def encurtar_nome_modelo(modelo):
    """Compacta o nome do modelo para caber com folga na barra de progresso e na tabela resumo."""
    if not modelo:
        return ""
    m = modelo.strip()
    if m.startswith("gemini-"):
        m = m[len("gemini-"):]
    m = m.replace("-preview", "").replace("-latest", "")
    return m


def formatar_modelo_resumo(modelos_usados, houve_revisao=False):
    """Resume qual modelo fechou a extração de um programa (ex.: '3.6-flash', '3.5-flash-lite ⬇', '3.6-flash ✨')."""
    if not modelos_usados:
        return "—"
    contagem = Counter(modelos_usados)
    principal, _ = contagem.most_common(1)[0]
    curto = encurtar_nome_modelo(principal)
    if houve_revisao and not modelo_eh_inferior(principal):
        return f"[cyan]{escape(curto)} ✨[/cyan]"
    if modelo_eh_inferior(principal):
        return f"[yellow]{escape(curto)} ⬇[/yellow]"
    return f"[dim]{escape(curto)}[/dim]"


def resumo_datas_grupo(emails):
    """Formata as datas das edições de um grupo em ordem cronológica (ex.: '17/11 Noite, 18/11')."""
    if not emails:
        return "—"
    rotulos = []
    for item in emails:
        dt = None
        if item.get("data"):
            try:
                dt = email.utils.parsedate_to_datetime(item["data"])
            except Exception:
                dt = None
        assunto = (item.get("assunto") or "").lower()
        if dt is not None:
            sufixo = " Noite" if ("night" in assunto or "noite" in assunto or dt.hour >= 17) else ""
            rotulos.append(f"{dt.day:02d}/{dt.month:02d}{sufixo}")
        else:
            d = extrair_data_de_texto(item.get("assunto", ""))
            rotulos.append(f"{d.day:02d}/{d.month:02d}" if d else "—")
    vistos = list(dict.fromkeys(rotulos))
    return ", ".join(vistos[:3]) + ("…" if len(vistos) > 3 else "")


def painel_configuracao(opcoes):
    grade = Table.grid(padding=(0, 2))
    grade.add_column(style="bold cyan", no_wrap=True)
    grade.add_column()

    so_rss = bool(getattr(opcoes, "so_rss", False))
    verbose = bool(getattr(opcoes, "verbose", False))
    web = not opcoes.urls and opcoes.verificar_web and config.VERIFICAR_FONTES_WEB
    if opcoes.urls:
        origem = "URL(s) informada(s)"
    elif so_rss:
        origem = "Feeds RSS oficiais (modo --so-rss)"
    else:
        origem = "Gmail (não lidos)" + (" + sites & feeds RSS oficiais" if web else "")
    grade.add_row("📥 Origem", origem)

    ia = (opcoes.ia or config.IA_PADRAO).lower()
    if ia != "perplexity":
        chaves_txt = f" · {len(config.GEMINI_API_KEYS)} chave(s) com rotação + circuit breaker"
    else:
        chaves_txt = ""
    grade.add_row("🤖 IA", f"{ia}{chaves_txt}")

    if ia != "perplexity":
        modelos = list(config.GEMINI_MODELS)
        if verbose or len(modelos) <= 3:
            modelos_txt = " → ".join(modelos)
        else:
            top3 = " → ".join(modelos[:3])
            modelos_txt = f"{top3} [dim](+{len(modelos) - 3} fallbacks)[/dim]"
        grade.add_row("🧠 Modelos", modelos_txt)

    workers = opcoes.max_workers or config.MAX_WORKERS
    grade.add_row(
        "⚙  Execução",
        f"até {workers} em paralelo · fatias de {config.MAX_CHARS_POR_CHAMADA:,} chars · cache de partes ativo",
    )
    pasta = config.DRY_RUN_DIR if opcoes.dry_run else config.RESULTADOS_DIR
    destino = str(pasta) + ("  [yellow](dry-run: sem Drive e sem marcar e-mails)[/yellow]" if opcoes.dry_run else "  + Google Drive")
    grade.add_row("💾 Saída", destino)
    if opcoes.grupos:
        grade.add_row("🎯 Filtro", ", ".join(opcoes.grupos))
    turno_cfg = (getattr(opcoes, "turno", "") or "").strip().lower()
    if getattr(opcoes, "respeitar_grade", False) or turno_cfg:
        if opcoes.grupos or opcoes.urls:
            turno_desc = "bypass (filtro explícito)"
        else:
            turno_eff = turno_cfg or config.detectar_turno_atual()
            turno_desc = f"{turno_eff}" + (" (auto)" if not turno_cfg else "")
            if getattr(opcoes, "forcar", False):
                turno_desc += " · --forcar (permite refazer edição de hoje)"
        grade.add_row("🗓  Grade", turno_desc)

    badges = []
    if opcoes.dry_run:
        badges.append("[yellow][DRY-RUN][/yellow]")
    if so_rss:
        badges.append("[cyan][SÓ RSS][/cyan]")
    if verbose:
        badges.append("[magenta][VERBOSE][/magenta]")
    sufixo_titulo = (" " + " ".join(badges)) if badges else ""
    return Panel(grade, title=f"✨ Espelho Mágico {VERSAO_ORQUESTRADOR}{sufixo_titulo}", title_align="left", border_style="cyan", expand=False)


def painel_standby(itens_standby, rss_standby=None):
    """Painel unificado de Stand By: pares de newsletters, NIGHT sozinha e feeds RSS."""
    linhas = []
    for item in (itens_standby or []):
        linhas.append(
            f"⏸ [bold]{escape(item.titulo_base)}[/bold]: chegou [cyan]{escape(item.fonte_recebida)}[/cyan] "
            f"({item.data_recebida:%d/%m}), aguardando [cyan]{escape(item.aguardando)}[/cyan] ({item.data_esperada:%d/%m}) "
            f"[dim]· libera em {item.expira_em:%d/%m} ou com --forcar-pares[/dim]"
        )

    rss_hora = [r for r in (rss_standby or []) if r.get("motivo") == "hora"]
    rss_diario = [r for r in (rss_standby or []) if r.get("motivo") == "diario"]
    rss_obrig = [r for r in (rss_standby or []) if r.get("motivo") == "fonte_obrigatoria"]
    for r in rss_obrig:
        tit_ob = escape(r.get("titulo") or "")
        ag_ob = escape(r.get("aguardando") or "fonte principal")
        linhas.append(
            f"⏸ [bold]{tit_ob}[/bold]: aguardando fonte obrigatória [cyan]{ag_ob}[/cyan] (Gmail ou site) "
            f"— RSS adiado [dim]· use --forcar-pares, --so-rss ou --grupo para liberar[/dim]"
        )
    if rss_hora:
        nomes = ", ".join(escape(r["titulo"]) for r in rss_hora)
        hora_ref = escape(rss_hora[0].get("hora_minima") or "16:50")
        linhas.append(
            f"📡 [bold]RSS ({nomes})[/bold]: aguardando janela das [cyan]{hora_ref}[/cyan] "
            f"[dim]· use --so-rss ou --grupo para antecipar[/dim]"
        )
    if rss_diario:
        nomes = ", ".join(escape(r["titulo"]) for r in rss_diario)
        data_ref = rss_diario[0].get("data")
        data_txt = f" ({data_ref:%d/%m})" if data_ref else ""
        linhas.append(
            f"📡 [bold]RSS ({nomes})[/bold]: já extraído hoje{data_txt} — acumulando para amanhã "
            f"[dim]· use --so-rss para forçar[/dim]"
        )

    return Panel("\n".join(linhas), title="⏸ Em stand by", title_align="left", border_style="yellow", expand=False)


def formatar_aviso_emails_outro_turno(retidos, label=None):
    """Formata aviso claro listando e-mails não lidos no Gmail filtrados por pertencerem a outro turno."""
    if not retidos:
        return ""
    lbl = (label or getattr(config, "GMAIL_LABEL", "Espelho_Magico") or "Espelho_Magico").strip()
    agrup = {}
    total = 0
    for item in retidos:
        prog = str(item.get("programa") or "").strip()
        turno_p = str(item.get("turno_programa") or "").strip() or "outro turno"
        qtd = max(1, int(item.get("qtd_emails") or 1))
        total += qtd
        chave = (prog, turno_p)
        agrup[chave] = agrup.get(chave, 0) + qtd
    lista_txt = ", ".join(f"{prog} ({turno})" for prog, turno in agrup)
    turnos_dist = {turno for _, turno in agrup if turno in ("manha", "tarde")}
    sugerido = next(iter(turnos_dist)) if len(turnos_dist) == 1 else "todos"
    return (
        f"⚠ {total} e-mail(s) não lido(s) no marcador {lbl} pertence(m) a outro turno: "
        f"{lista_txt} — rode com --turno {sugerido} para processar"
    )


def painel_emails_outro_turno(retidos, label=None):
    """Painel Rich amarelo destacando e-mails não lidos retidos na caixa por pertencerem a outro turno."""
    msg = formatar_aviso_emails_outro_turno(retidos, label=label)
    return Panel(
        f"[yellow]{escape(msg)}[/yellow]",
        title="🗓 E-mail(s) não lido(s) em outro turno",
        title_align="left",
        border_style="yellow",
        expand=False,
    )


def tabela_plano(configs):
    tabela = Table(
        title="🗂  Plano de extração",
        title_justify="left",
        title_style="bold cyan",
        box=box.ROUNDED,
        border_style="cyan",
        expand=False,
    )
    tabela.add_column("#", justify="right", style="dim")
    tabela.add_column("Programa", style="bold")
    tabela.add_column("Fonte")
    tabela.add_column("Edições · Datas")
    tabela.add_column("Itens", justify="center")
    tabela.add_column("Modo")
    tabela.add_column("Idioma", justify="center")
    for i, cfg in enumerate(configs, 1):
        da_web = any(not e.get("id") for e in cfg.emails)
        do_gmail = any(e.get("id") for e in cfg.emails)
        eh_rss = any(e.get("origem") == "rss" for e in cfg.emails) or (
            da_web
            and not do_gmail
            and (config.FONTES_WEB.get((cfg.chave or "").lower()) or {}).get("tipo") == "rss"
        )
        if eh_rss:
            fonte = "📡 RSS oficial"
        elif da_web and do_gmail:
            fonte = "📧+🌐 Gmail + site"
        elif da_web:
            fonte = "🌐 site oficial"
        else:
            fonte = "📧 Gmail"
        chaves_f = cfg.chaves_fontes or [cfg.chave]
        if len(chaves_f) > 1:
            modo = f"🔗 par ({' + '.join(chaves_f)})"
        elif cfg.contexto_edicao_anterior:
            modo = "🧹 único (sem rep.)"
        else:
            modo = "🔗 unificado" if cfg.unificar else ("✂ separado" if len(cfg.emails) > 1 else "📄 único")
        idioma = "[EN]" if (cfg.chave or "").lower() in config.PREFIXOS_INGLES else "[PT-BR]"
        tabela.add_row(
            str(i),
            escape(Path(cfg.nome_final).stem),
            fonte,
            resumo_datas_grupo(cfg.emails),
            str(len(cfg.emails)),
            modo,
            idioma,
        )
    return tabela


def renderizar_verificacao_se_preciso(relatorio, titulo, verbose=False):
    """Exibe a tabela completa de 11 regras apenas quando há aviso/falha ou `--verbose`; caso contrário retorna None."""
    if verbose or relatorio.tem_aviso:
        return renderizar_relatorio(relatorio, titulo)
    return None


def tabela_resumo(resultados, total_segundos):
    tabela = Table(
        title="📊 Resumo do processamento",
        title_justify="left",
        title_style="bold cyan",
        box=box.ROUNDED,
        border_style="cyan",
        expand=False,
    )
    tabela.add_column("", justify="center")
    tabela.add_column("Programa", style="bold")
    tabela.add_column("Notícias", justify="center")
    tabela.add_column("Tamanho", justify="right")
    tabela.add_column("NotebookLM", justify="center")
    tabela.add_column("Modelo", justify="center")
    tabela.add_column("Dupla verificação")
    tabela.add_column("Tempo", justify="right")
    tabela.add_column("Resultado")

    total_noticias = 0
    total_subsecoes = 0
    total_chars = 0
    for r in sorted(resultados, key=lambda x: x.nome):
        verif = r.verificacao or "—"
        if r.verificacao:
            verif = f"[yellow]{verif}[/yellow]" if r.tem_aviso else f"[green]{verif}[/green]"
        cor = {"ok": "green", "dry": "green", "parcial": "yellow", "ignorado": "yellow", "erro": "red"}.get(r.status, "white")
        tempo = f"{int(r.segundos // 60)}m{int(r.segundos % 60):02d}s" if r.segundos else "—"
        tamanho = formatar_kb(r.caracteres) if r.caracteres else "—"
        sub = getattr(r, "subsecoes", 0) or 0
        if r.noticias:
            noticias_txt = f"{r.noticias} [dim](+{sub} sub)[/dim]" if sub > 0 else str(r.noticias)
        else:
            noticias_txt = "—"
        modelo_txt = getattr(r, "modelo", "") or "—"
        resultado_txt = f"[{cor}]{escape(r.resumo or r.mensagem)}[/{cor}]"
        drive_id = getattr(r, "drive_id", "") or ""
        if drive_id:
            url_drive = f"https://drive.google.com/file/d/{drive_id}/view"
            resultado_txt += f" [link={url_drive}][bold cyan]Drive ↗[/bold cyan][/link]"

        total_noticias += r.noticias or 0
        total_subsecoes += sub
        total_chars += r.caracteres or 0
        tabela.add_row(
            _ICONE_STATUS.get(r.status, "•"),
            escape(r.nome),
            noticias_txt,
            tamanho,
            dica_notebooklm(r.caracteres, r.nome),
            modelo_txt,
            verif,
            tempo,
            resultado_txt,
        )

    resumo_totais = f"⏱ Tempo total: {int(total_segundos // 60)}min {int(total_segundos % 60)}s · {len(resultados)} programa(s)"
    if total_noticias:
        resumo_totais += f" · {total_noticias} notícia(s)"
        if total_subsecoes:
            resumo_totais += f" (+{total_subsecoes} sub)"
    if total_chars:
        resumo_totais += f" · {formatar_kb(total_chars)}"
    tabela.caption = resumo_totais
    tabela.caption_justify = "left"
    return tabela


def _status_token_google(token_path):
    arq = Path(token_path)
    if not arq.exists():
        return "[yellow]⚠ token.json ausente[/yellow]"
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
        exp = dados.get("expiry") or ""
        has_refresh = bool(dados.get("refresh_token"))
        if has_refresh:
            return "[green]✔ OAuth ativo (auto-refresh)[/green]"
        return f"[yellow]⚠ OAuth sem refresh (expira: {exp[:10] or '?'})[/yellow]"
    except Exception:
        return "[yellow]⚠ token.json ilegível[/yellow]"


def painel_status(
    pasta_resultados=None,
    caminho_controle_fontes=None,
    caminho_controle_noticias=None,
    caminho_controle_edicoes=None,
    token_path=None,
    cache_partes_dir=None,
    agora=None,
):
    """Constrói a tabela de diagnóstico instantâneo (`--status`) de todos os programas sem chamar APIs."""
    pasta_resultados = Path(pasta_resultados or config.RESULTADOS_DIR)
    caminho_controle_fontes = Path(caminho_controle_fontes or config.CONTROLE_FONTES_PATH)
    caminho_controle_noticias = Path(caminho_controle_noticias or config.CONTROLE_NOTICIAS_PATH)
    caminho_controle_edicoes = (
        Path(caminho_controle_edicoes)
        if caminho_controle_edicoes is not None
        else config.CONTROLE_EDICOES_PATH
    )
    token_path = Path(token_path or config.TOKEN_PATH)
    cache_partes_dir = Path(cache_partes_dir or config.CACHE_PARTES_DIR)

    agora_brt = agora or datetime.datetime.now(_FUSO_BRT)
    if agora_brt.tzinfo is not None:
        agora_brt = agora_brt.astimezone(_FUSO_BRT)
    else:
        agora_brt = agora_brt.replace(tzinfo=_FUSO_BRT)
    hoje = agora_brt.date()

    controle_fontes = carregar_controle_fontes(caminho_controle_fontes)

    # Agrupa chaves por programa mantendo a ordem do config.json
    programas = {}
    for chave, titulo in config.MAPEAMENTO_PREFIXOS.items():
        programas.setdefault(titulo, []).append(chave.lower())

    pares_titulos = {p.get("titulo") for p in (config.PARES_FONTES or [])}

    tabela = Table(
        title=f"🧭 Status do Espelho Mágico · {agora_brt:%d/%m/%Y %H:%M} BRT",
        title_justify="left",
        title_style="bold cyan",
        box=box.ROUNDED,
        border_style="cyan",
        expand=False,
    )
    tabela.add_column("Programa", style="bold")
    tabela.add_column("Origem")
    tabela.add_column("Última #", justify="right", no_wrap=True)
    tabela.add_column("Última data", justify="center", no_wrap=True)
    tabela.add_column("Estado hoje")

    for titulo, chaves in programas.items():
        eh_rss = any((config.FONTES_WEB.get(c) or {}).get("tipo") == "rss" for c in chaves)
        eh_en = any(c in config.PREFIXOS_INGLES for c in chaves)
        if eh_rss:
            cfg_rss = next((config.FONTES_WEB.get(c) for c in chaves if (config.FONTES_WEB.get(c) or {}).get("tipo") == "rss"), {})
            hora_min = cfg_rss.get("hora_minima") or ""
            origem = f"📡 RSS {hora_min}" if hora_min else "📡 RSS"
        elif titulo in pares_titulos:
            origem = f"🔗 Par ({len(chaves)})"
        elif eh_en:
            origem = "[EN] Gmail + site"
        else:
            origem = "📧 Gmail + site"

        maior_ed = maior_edicao_existente(
            pasta_resultados,
            titulo,
            caminho_controle=caminho_controle_edicoes,
        )
        ed_txt = f"#{maior_ed}" if maior_ed else "[dim]—[/dim]"

        ultima_local = ultima_data_extraida_local(pasta_resultados, titulo) if pasta_resultados.exists() else None
        datas_ctrl = []
        for c in chaves:
            d_str = (controle_fontes.get(c) or {}).get("ultima_data") or ""
            if d_str:
                try:
                    datas_ctrl.append(datetime.date.fromisoformat(d_str))
                except ValueError:
                    pass
        ultima_ctrl = max(datas_ctrl) if datas_ctrl else None
        data_ref = ultima_local or ultima_ctrl

        if data_ref:
            data_txt = f"{data_ref:%d/%m/%Y}"
            if ultima_local and ultima_ctrl and ultima_ctrl > ultima_local:
                data_txt += " [yellow](sync)[/yellow]"
        else:
            data_txt = "[dim]—[/dim]"

        if eh_rss:
            n_urls = contar_urls_controle_noticias(chaves[0], caminho_controle=caminho_controle_noticias)
            hist_txt = f" [dim]({n_urls} URLs)[/dim]" if n_urls else ""
            cfg_rss = config.FONTES_WEB.get(chaves[0]) or {}
            hora_min = cfg_rss.get("hora_minima") or ""
            if ultima_ctrl == hoje or ultima_local == hoje:
                estado = f"[green]✔ Já extraído hoje[/green]{hist_txt}"
            elif hora_min and not janela_horaria_liberada(hora_min, agora_brt):
                estado = f"[yellow]⏳ Aguardando {hora_min}[/yellow]{hist_txt}"
            else:
                estado = f"[cyan]🟢 Liberado para coleta[/cyan]{hist_txt}"
        else:
            if data_ref == hoje:
                estado = "[green]✔ Em dia (hoje)[/green]"
            elif data_ref and (hoje - data_ref).days == 1:
                estado = "[dim]Ontem (fim de semana)[/dim]" if hoje.weekday() >= 5 else "[dim]Ontem · aguarda hoje[/dim]"
            elif data_ref:
                dias = (hoje - data_ref).days
                estado = f"[yellow]Há {dias} dia(s)[/yellow]"
            else:
                estado = "[dim]Sem histórico local[/dim]"

        tabela.add_row(escape(titulo), origem, ed_txt, data_txt, estado)

    caches_pendentes = len(list(cache_partes_dir.glob("*.json"))) if cache_partes_dir.exists() else 0
    janela_rss = "[green]liberada[/green]" if janela_horaria_liberada("16:50", agora_brt) else "[yellow]aguardando 16:50[/yellow]"
    partes_cap = [
        f"Google: {_status_token_google(token_path)}",
        f"Gemini: {len(config.GEMINI_API_KEYS)} chave(s)",
        f"Janela RSS: {janela_rss}",
    ]
    if caches_pendentes:
        partes_cap.append(f"Cache de partes: [cyan]{caches_pendentes} pendente(s)[/cyan]")
    tabela.caption = " · ".join(partes_cap)
    tabela.caption_justify = "left"
    return tabela


def tabela_auditoria_qa(relatorios_qa):
    """Renderiza a tabela Rich de pré-auditoria QA (`--auditar`) para os Markdowns verificados."""
    tabela = Table(
        title="🩺 Pré-auditoria QA dos Markdowns (NotebookLM)",
        title_justify="left",
        title_style="bold cyan",
        box=box.ROUNDED,
        border_style="cyan",
        expand=False,
    )
    tabela.add_column("Edição", style="bold")
    tabela.add_column("KB", justify="right", no_wrap=True)
    tabela.add_column("Notícias", justify="center")
    tabela.add_column("NotebookLM", justify="center")
    tabela.add_column("Diagnóstico QA")

    total_erros, total_avisos = 0, 0
    for qa in relatorios_qa:
        alertas = qa.get("alertas") or []
        erros = [a for a in alertas if a["nivel"] == "erro"]
        avisos = [a for a in alertas if a["nivel"] == "aviso"]
        infos = [a for a in alertas if a["nivel"] == "info"]
        total_erros += len(erros)
        total_avisos += len(avisos)

        linhas_diag = []
        for a in erros:
            linhas_diag.append(f"[bold red]✖ {escape(a['msg'])}[/bold red]")
        for a in avisos:
            linhas_diag.append(f"[yellow]⚠ {escape(a['msg'])}[/yellow]")
        for a in infos:
            linhas_diag.append(f"[cyan]ℹ {escape(a['msg'])}[/cyan]")
        if not linhas_diag:
            linhas_diag.append("[green]✔ Limpo e pronto para o NotebookLM[/green]")

        kb_val = qa.get("kb", 0.0)
        kb_txt = f"{kb_val:.1f} KB".replace(".", ",")
        cluster = identificar_cluster_programa(qa.get("nome") or "")
        pref_cl = f"[bold]{cluster}[/bold] · " if cluster else ""
        modo_raw = qa.get("modo_notebooklm") or "—"
        if cluster == "EN":
            modo_raw = modo_raw.replace("Padrão", "Default")
        if "enxuto" in modo_raw:
            modo_fmt = f"{pref_cl}[cyan]{escape(modo_raw)}[/cyan]"
        elif "mega" in modo_raw:
            modo_fmt = f"{pref_cl}[bold red]{escape(modo_raw)}[/bold red]"
        else:
            modo_fmt = f"{pref_cl}[green]{escape(modo_raw)}[/green]"

        tabela.add_row(
            escape(qa.get("nome") or "—"),
            kb_txt,
            str(qa.get("noticias", 0)),
            modo_fmt,
            "\n".join(linhas_diag),
        )

    tabela.caption = (
        f"{len(relatorios_qa)} arquivo(s) auditado(s) · "
        f"Erros: {total_erros} · Avisos: {total_avisos}"
    )
    tabela.caption_justify = "left"
    return tabela


def tocar_sinal_conclusao(sucesso=True):
    """Emite um aviso sonoro discreto ao concluir a execução (Windows MessageBeep / bell TTY)."""
    try:
        if sys.platform == "win32":
            import winsound

            winsound.MessageBeep(winsound.MB_OK if sucesso else winsound.MB_ICONEXCLAMATION)
        elif sys.stdout.isatty():
            sys.stdout.write("\a")
            sys.stdout.flush()
    except Exception:
        pass
