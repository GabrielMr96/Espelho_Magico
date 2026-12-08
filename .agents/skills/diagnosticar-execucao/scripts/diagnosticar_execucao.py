"""Diagnóstico compacto das execuções reais de espelho_magico.log* e metricas_execucao.jsonl."""
import argparse
import datetime
import json
import re
from collections import defaultdict
from pathlib import Path

_MOCKS_TESTE = {"m1", "m2", "velho", "novo", "lento", "gemini-legado", "claude-x", "gpt-x"}


def _data_limite(dias):
    if not dias or dias <= 0:
        return None
    return (datetime.date.today() - datetime.timedelta(days=dias - 1)).isoformat()


def _arquivos_log(raiz):
    candidatos = [raiz / f"espelho_magico.log.{i}" for i in range(5, 0, -1)]
    candidatos.append(raiz / "espelho_magico.log")
    return [p for p in candidatos if p.exists()]


def coletar_execucoes_log(raiz, data_min=None, filtro_prog=""):
    """Varre espelho_magico.log* em ordem cronológica e agrupa execuções reais."""
    ativos = {}
    concluidas = []
    filtro = (filtro_prog or "").strip().lower()
    ts_atual = ""

    for arq in _arquivos_log(raiz):
        try:
            linhas = arq.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            continue
        for ln in linhas:
            mts = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", ln)
            if mts:
                ts_atual = mts.group(1)
            if data_min and ts_atual and ts_atual[:10] < data_min:
                continue
            if "pytest-" in ln or "Local\\Temp" in ln or "Fake" in ln or "Teste #" in ln:
                # Limpa contexto se um log antigo misturou linha de teste
                mg_tmp = re.search(r"┃ ([^›]+) ›", ln)
                if mg_tmp and "Temp" in ln:
                    ativos.pop(mg_tmp.group(1).strip(), None)
                continue

            mg = re.search(r"┃ ([^›]+) › (.*)$", ln)
            if not mg:
                continue
            ctx, msg = mg.group(1).strip(), mg.group(2)
            if filtro and filtro not in ctx.lower():
                continue

            if "▶ Iniciando " in msg:
                reg = defaultdict(int)
                reg["ts"] = ts_atual
                reg["ctx"] = ctx
                reg["provedor_grounding"] = "-"
                ativos[ctx] = reg
                concluidas.append(reg)
                continue

            reg = ativos.get(ctx)
            if reg is None:
                continue

            if "Processando com " in msg:
                mm = re.search(r"Processando com ([^\s(]+)", msg)
                mod = mm.group(1) if mm else "?"
                if mod in _MOCKS_TESTE or "/" in mod:
                    continue
                reg["chamadas"] += 1
            elif "Conteúdo extenso" in msg and "dividido em" in msg:
                mp = re.search(r"dividido em (\d+) partes", msg)
                if mp:
                    reg["partes"] = int(mp.group(1))
            elif "não encontrado ou descontinuado (404)" in msg:
                reg["e404"] += 1
            elif "429" in msg or "Cota esgotada" in msg:
                reg["e429"] += 1
            elif "503" in msg or "504" in msg or "timeout" in msg.lower():
                reg["e503"] += 1
            elif "Grounding de entidades" in msg:
                mp = re.search(r"Grounding de entidades \([^,]+,\s*([^)]+)\)", msg)
                if mp:
                    reg["provedor_grounding"] = mp.group(1).strip()
            elif "Grounding (" in msg and "candidato(s)" in msg:
                mp = re.search(r"Grounding \([^,)]+,\s*([^):]+)\):", msg)
                if mp and reg["provedor_grounding"] == "-":
                    reg["provedor_grounding"] = mp.group(1).strip()
            elif "vinculo_corrigido_revisar_causalidade" in msg:
                reg["alertas_qa"] += 1
            elif "Salvo:" in msg:
                mc = re.search(r"\(([0-9,]+) caracteres", msg)
                if mc:
                    reg["chars"] = int(mc.group(1).replace(",", ""))
                ativos.pop(ctx, None)

    return [r for r in concluidas if r.get("chamadas", 0) > 0 or r.get("chars", 0) > 0]


def coletar_metricas(raiz, data_min=None, filtro_prog=""):
    mpath = raiz / "metricas_execucao.jsonl"
    if not mpath.exists():
        return []
    filtro = (filtro_prog or "").strip().lower()
    saida = []
    for ln in mpath.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not ln.strip():
            continue
        try:
            row = json.loads(ln)
        except Exception:
            continue
        dt = str(row.get("data") or "")
        prog = str(row.get("programa") or "")
        if data_min and dt and dt < data_min:
            continue
        if filtro and filtro not in prog.lower():
            continue
        saida.append(row)
    return saida


def main(argv=None):
    parser = argparse.ArgumentParser(description="Resumo tabular compacto de logs e métricas reais.")
    parser.add_argument("--dias", type=int, default=0, help="Filtrar últimos N dias.")
    parser.add_argument("--programa", default="", help="Filtro por nome de programa/edição.")
    parser.add_argument("--limite", type=int, default=15, help="Máximo de registros por tabela.")
    parser.add_argument("--raiz", default=".", help="Raiz do repositório.")
    args = parser.parse_args(argv)

    raiz = Path(args.raiz).resolve()
    data_min = _data_limite(args.dias)
    logs = coletar_execucoes_log(raiz, data_min=data_min, filtro_prog=args.programa)[-args.limite:]
    metricas = coletar_metricas(raiz, data_min=data_min, filtro_prog=args.programa)[-args.limite:]

    print("=== LOG REAL (sem entradas pytest) ===")
    if not logs:
        print("(nenhuma execução real encontrada no histórico atual do espelho_magico.log*)")
    else:
        print(f"{'Timestamp':19s} | {'Edição':28s} | {'Pt':2s} | {'LLM':3s} | {'404':3s} | {'429':3s} | {'503':3s} | {'Grounding':26s}")
        print("-" * 102)
        for r in logs:
            pt = r.get("partes") or 1
            print(
                f"{r.get('ts', ''):19s} | {r.get('ctx', '')[:28]:28s} | "
                f"{pt:2d} | {r.get('chamadas', 0):3d} | {r.get('e404', 0):3d} | "
                f"{r.get('e429', 0):3d} | {r.get('e503', 0):3d} | {str(r.get('provedor_grounding', '-'))[:26]:26s}"
            )

    print("\n=== METRICAS RECENTES ===")
    if not metricas:
        print("(nenhuma métrica encontrada)")
    else:
        print(f"{'Data':10s} | {'Programa':25s} | {'St':6s} | {'Tempo':6s} | {'Chars':7s} | {'Modelo':18s} | QA")
        print("-" * 98)
        for row in metricas:
            print(
                f"{str(row.get('data', ''))[:10]:10s} | {str(row.get('programa', ''))[:25]:25s} | "
                f"{str(row.get('status', ''))[:6]:6s} | {float(row.get('segundos', 0)):5.1f}s | "
                f"{int(row.get('caracteres', 0)):7,d} | {str(row.get('modelo', ''))[:18]:18s} | {row.get('verificacao', '')}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
