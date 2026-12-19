"""Telemetria leve das execuções do orquestrador (`metricas_execucao.jsonl`) e painel `--metricas`."""
import datetime
import json
import re
import threading
from collections import Counter, defaultdict
from pathlib import Path

from rich import box
from rich.table import Table

from . import config
from .log import escape

_LOCK_METRICAS = threading.Lock()
_RE_MARKUP_RICH = re.compile(r"\[/?[^\]]+\]")
_RE_EDICAO = re.compile(r"^(.*?)\s+#(\d+)\s*$")


def _limpar_markup(texto):
    return _RE_MARKUP_RICH.sub("", texto or "").strip()


def _separar_programa_edicao(nome):
    m = _RE_EDICAO.match((nome or "").strip())
    if m:
        return m.group(1).strip(), int(m.group(2))
    return (nome or "").strip(), None


def registrar_metrica(resultado, caminho=None, agora=None):
    """Anexa 1 linha JSON em `metricas_execucao.jsonl` para cada edição processada."""
    arq = Path(caminho or config.METRICAS_PATH)
    ts = agora or datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))
    programa, edicao = _separar_programa_edicao(getattr(resultado, "nome", ""))
    caracteres = int(getattr(resultado, "caracteres", 0) or 0)
    kb = round(caracteres / 1024, 2) if caracteres else 0.0
    if not caracteres:
        modo = ""
    elif caracteres < 12 * 1024:
        modo = "curto"
    elif caracteres > 30 * 1024:
        modo = "mega"
    else:
        modo = "padrao"

    registro = {
        "ts": ts.isoformat(timespec="seconds"),
        "data": ts.date().isoformat(),
        "programa": programa,
        "edicao": edicao,
        "status": getattr(resultado, "status", ""),
        "segundos": round(float(getattr(resultado, "segundos", 0.0) or 0.0), 2),
        "caracteres": caracteres,
        "kb": kb,
        "noticias": int(getattr(resultado, "noticias", 0) or 0),
        "subsecoes": int(getattr(resultado, "subsecoes", 0) or 0),
        "modelo": _limpar_markup(getattr(resultado, "modelo", "")),
        "tem_aviso": bool(getattr(resultado, "tem_aviso", False)),
        "modo_notebooklm": modo,
        "verificacao": getattr(resultado, "verificacao", ""),
        "grounding_modelo": _limpar_markup(getattr(resultado, "grounding_modelo", "")),
        "grounding_segundos": round(float(getattr(resultado, "grounding_segundos", 0.0) or 0.0), 2),
        "grounding_candidatos": int(getattr(resultado, "grounding_candidatos", 0) or 0),
        "grounding_injetados": int(getattr(resultado, "grounding_injetados", 0) or 0),
        "grounding_corrigidos": int(getattr(resultado, "grounding_corrigidos", 0) or 0),
        "grounding_descartados_evidencia": int(getattr(resultado, "grounding_descartados_evidencia", 0) or 0),
        "grounding_fallbacks_429": int(getattr(resultado, "grounding_fallbacks_429", 0) or 0),
    }
    linha = json.dumps(registro, ensure_ascii=False)
    with _LOCK_METRICAS:
        arq.parent.mkdir(parents=True, exist_ok=True)
        with open(arq, "a", encoding="utf-8") as f:
            f.write(linha + "\n")
    return registro


def carregar_metricas(dias=30, caminho=None, hoje=None):
    """Lê os registros válidos de `metricas_execucao.jsonl` dentro da janela de `dias`."""
    arq = Path(caminho or config.METRICAS_PATH)
    if not arq.exists():
        return []
    ref = hoje or datetime.date.today()
    limite = ref - datetime.timedelta(days=max(1, int(dias)))
    itens = []
    for linha in arq.read_text(encoding="utf-8").splitlines():
        l = linha.strip()
        if not l:
            continue
        try:
            reg = json.loads(l)
        except Exception:
            continue
        d_str = reg.get("data") or ""
        try:
            dt = datetime.date.fromisoformat(d_str)
        except ValueError:
            continue
        if dt >= limite:
            itens.append(reg)
    return itens


def painel_metricas(dias=30, caminho=None, hoje=None):
    """Monta tabela Rich consolidada de desempenho histórico (`--metricas`)."""
    registros = carregar_metricas(dias=dias, caminho=caminho, hoje=hoje)
    tabela = Table(
        title=f"📈 Telemetria do Espelho Mágico (últimos {dias} dias)",
        title_justify="left",
        title_style="bold cyan",
        box=box.ROUNDED,
        border_style="cyan",
        expand=False,
    )
    tabela.add_column("Programa", style="bold")
    tabela.add_column("Edições", justify="center")
    tabela.add_column("Tempo médio", justify="right")
    tabela.add_column("KB médio", justify="right")
    tabela.add_column("Curto / Mega", justify="center")
    tabela.add_column("Avisos", justify="center")
    tabela.add_column("Modelo principal")

    if not registros:
        tabela.add_row("[dim]Nenhum dado registrado ainda[/dim]", "—", "—", "—", "—", "—", "—")
        tabela.caption = "Execute o orquestrador normalmente para começar a acumular métricas em metricas_execucao.jsonl."
        tabela.caption_justify = "left"
        return tabela

    por_prog = defaultdict(list)
    modelos_globais = Counter()
    for r in registros:
        if r.get("status") not in ("ok", "dry", "parcial", "erro"):
            continue
        por_prog[r.get("programa") or "Desconhecido"].append(r)
        if r.get("modelo"):
            modelos_globais[r["modelo"]] += 1

    total_ed, total_avisos, soma_seg, soma_kb = 0, 0, 0.0, 0.0
    for prog in sorted(por_prog):
        lista = por_prog[prog]
        n = len(lista)
        t_med = sum(x.get("segundos", 0.0) for x in lista) / max(1, n)
        kb_med = sum(x.get("kb", 0.0) for x in lista) / max(1, n)
        n_curto = sum(1 for x in lista if x.get("modo_notebooklm") == "curto")
        n_mega = sum(1 for x in lista if x.get("modo_notebooklm") == "mega")
        n_av = sum(1 for x in lista if x.get("tem_aviso"))
        mods = Counter(x.get("modelo") for x in lista if x.get("modelo"))
        mod_top = mods.most_common(1)[0][0] if mods else "—"

        total_ed += n
        total_avisos += n_av
        soma_seg += sum(x.get("segundos", 0.0) for x in lista)
        soma_kb += sum(x.get("kb", 0.0) for x in lista)

        cm_txt = f"[yellow]{n_curto}[/yellow] / [red]{n_mega}[/red]" if (n_curto or n_mega) else "[dim]0 / 0[/dim]"
        av_txt = f"[yellow]{n_av}[/yellow]" if n_av else "[green]0[/green]"
        tabela.add_row(
            escape(prog),
            str(n),
            f"{t_med:.1f}s",
            f"{kb_med:.1f} KB".replace(".", ","),
            cm_txt,
            av_txt,
            escape(mod_top),
        )

    t_global = soma_seg / max(1, total_ed)
    kb_global = soma_kb / max(1, total_ed)
    mod_global = modelos_globais.most_common(1)[0][0] if modelos_globais else "—"
    caption_partes = [
        f"Total: {total_ed} edição(ões) · Tempo médio: {t_global:.1f}s · "
        f"KB médio: {kb_global:.1f} · Avisos: {total_avisos} · Modelo líder: {mod_global}"
    ]
    regs_gr = [
        r for r in registros
        if r.get("grounding_modelo") or r.get("grounding_segundos") or r.get("grounding_injetados")
        or r.get("grounding_descartados_evidencia") or r.get("grounding_fallbacks_429")
    ]
    if regs_gr:
        mods_gr = Counter(r["grounding_modelo"] for r in regs_gr if r.get("grounding_modelo"))
        mod_gr = mods_gr.most_common(1)[0][0] if mods_gr else "—"
        segs_gr = [float(r.get("grounding_segundos") or 0.0) for r in regs_gr if r.get("grounding_segundos")]
        t_gr = (sum(segs_gr) / len(segs_gr)) if segs_gr else 0.0
        tot_inj_gr = sum(int(r.get("grounding_injetados") or 0) for r in regs_gr)
        tot_desc_gr = sum(int(r.get("grounding_descartados_evidencia") or 0) for r in regs_gr)
        tot_429_gr = sum(int(r.get("grounding_fallbacks_429") or 0) for r in regs_gr)
        caption_partes.append(
            f"Grounding: modelo {mod_gr} · média {t_gr:.1f}s · +{tot_inj_gr} vínculo(s) · "
            f"{tot_desc_gr} descartado(s) s/ evidência · {tot_429_gr} fallback(s) 429"
        )
    tabela.caption = "\n".join(caption_partes)
    tabela.caption_justify = "left"
    return tabela
