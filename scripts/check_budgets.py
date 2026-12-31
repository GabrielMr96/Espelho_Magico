#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validador unificado de orçamentos de prompts, paridade de dinâmicas, sintaxe e nomes indefinidos."""

from __future__ import annotations

import ast
import builtins
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT_PADRAO = Path(__file__).resolve().parent.parent

ORCAMENTOS_FALLBACK: dict[str, int] = {
    "espelho_magico.md": 12000,
    "espelho_magico_en.md": 8000,
    "unificacao.md": 10000,
    "unificacao_en.md": 6000,
    "triagem_lote.md": 4500,
    "podcast_max_expandido_com_quiz": 4500,
    "spotify_pt_br_universal.md": 1950,
    "spotify_en_the_out_of_order_dispatch.md": 1950,
    "video_curto_pt_br_universal.md": 4500,
    "video_curto_pt_br_universal.md:bloco_copiar": 3800,
    "legenda_instagram_pt_br_universal.md": 5000,
    "legenda_instagram_pt_br_universal.md:bloco_copiar": 3800,
}

_RE_BLOCO_COPIAR_PROMPT = re.compile(r"```(?:text|markdown|md)?\s*\r?\n(.*?)\r?\n?```", re.S | re.I)
_CACHE_AST_POR_SHA256: dict[tuple[str, str], list[tuple[int, str]]] = {}

_BUILTIN_NAMES = set(dir(builtins)) | {
    "__file__",
    "__name__",
    "__doc__",
    "__package__",
    "__spec__",
    "__annotations__",
    "__builtins__",
}


def _carregar_orcamentos(root: Path) -> dict[str, int]:
    orc = dict(ORCAMENTOS_FALLBACK)
    cfg_path = root / "config.json"
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            bloco = cfg.get("orcamentos_prompts")
            if isinstance(bloco, dict):
                for k, v in bloco.items():
                    if isinstance(v, (int, float)) and int(v) > 0:
                        orc[str(k)] = int(v)
        except Exception:
            pass
    return orc


def _diferencas_dict(a, b, prefixo: str = "") -> list[str]:
    diffs: list[str] = []
    if type(a) is not type(b):
        diffs.append(f"{prefixo or '<raiz>'}: tipo {type(a).__name__} != {type(b).__name__}")
        return diffs
    if isinstance(a, dict):
        chaves = sorted(set(a.keys()) | set(b.keys()))
        for k in chaves:
            p = f"{prefixo}.{k}" if prefixo else str(k)
            if k not in a:
                diffs.append(f"{p}: ausente em config.json")
            elif k not in b:
                diffs.append(f"{p}: ausente em prompts/dinamicas.json")
            else:
                diffs.extend(_diferencas_dict(a[k], b[k], p))
    elif a != b:
        diffs.append(f"{prefixo or '<raiz>'}: valor divergente")
    return diffs


def verificar_nomes_indefinidos_ast(path: Path, tree: ast.AST | None = None) -> list[tuple[int, str]]:
    """Verificação AST leve equivalente a F821 para evitar bugs de import/nome ausente mesmo sem ruff."""
    if tree is None:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(path))
    issues: list[tuple[int, str]] = []

    def collect_targets(target: ast.AST, out: set[str]) -> None:
        if isinstance(target, ast.Name):
            out.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                collect_targets(elt, out)
        elif isinstance(target, ast.Starred):
            collect_targets(target.value, out)

    def scan_scope(node: ast.AST, enclosing_defs: set[str], is_class: bool = False) -> None:
        local_defs: set[str] = set()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            args = node.args
            for a in args.posonlyargs + args.args + args.kwonlyargs:
                local_defs.add(a.arg)
            if args.vararg:
                local_defs.add(args.vararg.arg)
            if args.kwarg:
                local_defs.add(args.kwarg.arg)

        raw_body = getattr(node, "body", [])
        body = raw_body if isinstance(raw_body, list) else [raw_body]

        def collect_scope_defs(stmts: list[ast.stmt]) -> None:
            for st in stmts:
                if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    local_defs.add(st.name)
                elif isinstance(st, (ast.Import, ast.ImportFrom)):
                    for alias in st.names:
                        if alias.name == "*":
                            local_defs.add("*")
                        else:
                            local_defs.add(alias.asname or alias.name.split(".")[0])
                elif isinstance(st, ast.Assign):
                    for t in st.targets:
                        collect_targets(t, local_defs)
                elif isinstance(st, (ast.AnnAssign, ast.AugAssign)):
                    collect_targets(st.target, local_defs)
                elif isinstance(st, (ast.For, ast.AsyncFor)):
                    collect_targets(st.target, local_defs)
                    collect_scope_defs(st.body + st.orelse)
                elif isinstance(st, ast.While):
                    collect_scope_defs(st.body + st.orelse)
                elif isinstance(st, (ast.With, ast.AsyncWith)):
                    for item in st.items:
                        if item.optional_vars:
                            collect_targets(item.optional_vars, local_defs)
                    collect_scope_defs(st.body)
                elif isinstance(st, ast.If):
                    collect_scope_defs(st.body + st.orelse)
                elif isinstance(st, ast.Try):
                    for h in st.handlers:
                        if h.name:
                            local_defs.add(h.name)
                        collect_scope_defs(h.body)
                    collect_scope_defs(st.body + st.orelse + st.finalbody)
                elif isinstance(st, (ast.Global, ast.Nonlocal)):
                    local_defs.update(st.names)
                elif isinstance(st, ast.NamedExpr):
                    collect_targets(st.target, local_defs)
                # Walrus (:=) dentro de expressões de controle (if/while/condições) pertence ao escopo envolvente.
                for sub in ast.walk(st):
                    if isinstance(sub, ast.NamedExpr):
                        collect_targets(sub.target, local_defs)

        collect_scope_defs(body)
        if "*" in local_defs or "*" in enclosing_defs:
            return
        visible_for_loads = enclosing_defs | local_defs | _BUILTIN_NAMES
        child_enclosing = enclosing_defs if is_class else (enclosing_defs | local_defs)

        def walk_node(n: ast.AST, comp_defs: frozenset[str] = frozenset()) -> None:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for d in n.decorator_list:
                    walk_node(d, comp_defs)
                for df in n.args.defaults + [x for x in n.args.kw_defaults if x is not None]:
                    walk_node(df, comp_defs)
                scan_scope(n, child_enclosing, is_class=False)
                return
            if isinstance(n, ast.ClassDef):
                for d in n.decorator_list:
                    walk_node(d, comp_defs)
                for b in n.bases:
                    walk_node(b, comp_defs)
                for kw in n.keywords:
                    walk_node(kw.value, comp_defs)
                scan_scope(n, child_enclosing, is_class=True)
                return
            if isinstance(n, ast.Lambda):
                for df in n.args.defaults + [x for x in n.args.kw_defaults if x is not None]:
                    walk_node(df, comp_defs)
                scan_scope(n, child_enclosing | set(comp_defs), is_class=False)
                return
            if isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                cur_comp = set(comp_defs)
                for gen in n.generators:
                    walk_node(gen.iter, frozenset(cur_comp))
                    collect_targets(gen.target, cur_comp)
                    for if_clause in gen.ifs:
                        walk_node(if_clause, frozenset(cur_comp))
                if isinstance(n, ast.DictComp):
                    walk_node(n.key, frozenset(cur_comp))
                    walk_node(n.value, frozenset(cur_comp))
                else:
                    walk_node(n.elt, frozenset(cur_comp))
                return
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                if n.id not in (visible_for_loads | comp_defs | local_defs):
                    issues.append((n.lineno, n.id))
                return
            for ch in ast.iter_child_nodes(n):
                walk_node(ch, comp_defs)

        for st in body:
            walk_node(st)

    scan_scope(tree, set(), is_class=False)
    return issues


def _coletar_arquivos_python(root: Path) -> list[Path]:
    alvos: list[Path] = []
    if (root / "orquestrador.py").is_file():
        alvos.append(root / "orquestrador.py")
    for pasta_nome in ("espelho_magico", "scripts"):
        pasta = root / pasta_nome
        if pasta.is_dir():
            alvos.extend(sorted(p for p in pasta.glob("*.py") if p.is_file()))
    return alvos


def executar_check_budgets(root_dir: Path | str | None = None) -> tuple[int, list[str]]:
    """Executa todas as checagens de orçamento, paridade e integridade Python sob `root_dir`."""
    root = Path(root_dir).resolve() if root_dir is not None else ROOT_PADRAO
    if str(ROOT_PADRAO) not in sys.path:
        sys.path.insert(0, str(ROOT_PADRAO))

    linhas: list[str] = []
    falhas = 0
    orc = _carregar_orcamentos(root)

    # 1. Orçamentos dos prompts de extração/unificação/triagem.
    pasta_prompts_ext = root / "espelho_magico" / "prompts"
    if pasta_prompts_ext.is_dir():
        linhas.append("[Prompts de sistema]")
        for nome in (
            "espelho_magico.md",
            "espelho_magico_en.md",
            "unificacao.md",
            "unificacao_en.md",
            "triagem_lote.md",
        ):
            arq = pasta_prompts_ext / nome
            teto = int(orc.get(nome, ORCAMENTOS_FALLBACK[nome]))
            if not arq.is_file():
                linhas.append(f"  [FALHA] {nome}: arquivo ausente")
                falhas += 1
                continue
            tam = len(arq.read_text(encoding="utf-8"))
            margem = teto - tam
            if tam > teto:
                linhas.append(f"  [FALHA] {nome}: {tam:,}/{teto:,} chars (excedeu em {abs(margem):,})")
                falhas += 1
            else:
                linhas.append(f"  [OK]    {nome}: {tam:,}/{teto:,} chars ({margem:,} livres)")
    else:
        linhas.append("  [FALHA] espelho_magico/prompts/: diretório ausente")
        falhas += 1

    # 1b. Teto rígido dos prompts de chat do Spotify no NotebookLM (<= 1.950 chars).
    pasta_prompts_op = root / "prompts"
    if pasta_prompts_op.is_dir():
        linhas.append("[Prompts de chat Spotify (NotebookLM)]")
        for nome_sp in (
            "spotify_pt_br_universal.md",
            "spotify_en_the_out_of_order_dispatch.md",
        ):
            arq_sp = pasta_prompts_op / nome_sp
            teto_sp = int(orc.get(nome_sp, ORCAMENTOS_FALLBACK[nome_sp]))
            if not arq_sp.is_file():
                linhas.append(f"  [FALHA] {nome_sp}: arquivo ausente")
                falhas += 1
                continue
            tam_sp = len(arq_sp.read_text(encoding="utf-8"))
            margem_sp = teto_sp - tam_sp
            if tam_sp > teto_sp:
                linhas.append(f"  [FALHA] {nome_sp}: {tam_sp:,}/{teto_sp:,} chars (excedeu em {abs(margem_sp):,})")
                falhas += 1
            else:
                linhas.append(f"  [OK]    {nome_sp}: {tam_sp:,}/{teto_sp:,} chars ({margem_sp:,} livres)")

        # 1c. Tetos preventivos dos demais prompts operacionais da UI do NotebookLM (Video Overview & Chat).
        linhas.append("[Prompts operacionais UI (NotebookLM Video & Chat)]")
        for nome_ui in (
            "video_curto_pt_br_universal.md",
            "legenda_instagram_pt_br_universal.md",
        ):
            arq_ui = pasta_prompts_op / nome_ui
            teto_arq = int(orc.get(nome_ui, ORCAMENTOS_FALLBACK[nome_ui]))
            chave_bloco = f"{nome_ui}:bloco_copiar"
            teto_bloco = int(orc.get(chave_bloco, ORCAMENTOS_FALLBACK[chave_bloco]))
            if not arq_ui.is_file():
                linhas.append(f"  [FALHA] {nome_ui}: arquivo ausente")
                falhas += 1
                continue
            txt_ui = arq_ui.read_text(encoding="utf-8")
            tam_arq = len(txt_ui)
            m_bloco = _RE_BLOCO_COPIAR_PROMPT.search(txt_ui)
            tam_bloco = len(m_bloco.group(1).strip()) if m_bloco else tam_arq
            if tam_arq > teto_arq:
                linhas.append(
                    f"  [FALHA] {nome_ui} (arquivo): {tam_arq:,}/{teto_arq:,} chars "
                    f"(excedeu em {tam_arq - teto_arq:,})"
                )
                falhas += 1
            elif tam_bloco > teto_bloco:
                linhas.append(
                    f"  [FALHA] {nome_ui} (bloco copiar): {tam_bloco:,}/{teto_bloco:,} chars "
                    f"(excedeu em {tam_bloco - teto_bloco:,})"
                )
                falhas += 1
            else:
                linhas.append(
                    f"  [OK]    {nome_ui}: bloco={tam_bloco:,}/{teto_bloco:,} chars "
                    f"({teto_bloco - tam_bloco:,} livres) · arquivo={tam_arq:,}/{teto_arq:,}"
                )
    else:
        linhas.append("  [FALHA] prompts/: diretório ausente")
        falhas += 1

    # 2. Validação combinatória dos 10 prompts modulares de podcast.
    teto_pod = int(orc.get("podcast_max_expandido_com_quiz", 4500))
    tpl_path = root / "prompts" / "template_base.txt"
    prog_path = root / "prompts" / "programas.json"
    din_path = root / "prompts" / "dinamicas.json"
    if tpl_path.is_file() and prog_path.is_file() and din_path.is_file():
        linhas.append("[Prompts de podcast (10 programas)]")
        try:
            from espelho_magico.prompt_renderer import validar_todas_combinacoes_prompts

            res = validar_todas_combinacoes_prompts(
                caminho_template=tpl_path,
                caminho_programas=prog_path,
                caminho_dinamicas=din_path,
            )
            if len(res) != 10:
                linhas.append(f"  [FALHA] Esperados 10 programas, encontrados {len(res)}")
                falhas += 1
            for prog, info in res.items():
                mx_exp = int(
                    info.get("max_expandido_com_quiz_e_contexto")
                    or info.get("max_expandido_com_quiz")
                    or info.get("max_expandido")
                    or info.get("max")
                    or 0
                )
                if mx_exp > teto_pod:
                    linhas.append(f"  [FALHA] {prog}: {mx_exp:,}/{teto_pod:,} chars (pior caso c/ quiz + contexto)")
                    falhas += 1
                else:
                    linhas.append(
                        f"  [OK]    {prog}: {info['min']:,}-{mx_exp:,}/{teto_pod:,} chars "
                        f"({teto_pod - mx_exp:,} livres · {info['combos']} combos)"
                    )
        except Exception as exc:
            linhas.append(f"  [FALHA] Erro ao validar prompts modulares: {exc}")
            falhas += 1
    else:
        linhas.append("  [FALHA] prompts/template_base.txt, programas.json ou dinamicas.json ausentes")
        falhas += 1

    # 3. Paridade 1:1 entre config.json["prompts_dinamicas"] e prompts/dinamicas.json + referências dos pools.
    cfg_path = root / "config.json"
    linhas.append("[Paridade config.json x prompts/dinamicas.json]")
    if cfg_path.is_file() and din_path.is_file():
        try:
            from espelho_magico.prompt_renderer import validar_referencias_dinamicas

            cfg_json = json.loads(cfg_path.read_text(encoding="utf-8"))
            din_json = json.loads(din_path.read_text(encoding="utf-8"))
            diffs = _diferencas_dict(cfg_json.get("prompts_dinamicas"), din_json)
            erros_refs = validar_referencias_dinamicas(din_json)
            if diffs:
                linhas.append(f"  [FALHA] {len(diffs)} divergência(s):")
                for d in diffs[:10]:
                    linhas.append(f"    - {d}")
                falhas += 1
            elif erros_refs:
                linhas.append(f"  [FALHA] {len(erros_refs)} referência(s) inválida(s) em dinamicas.json:")
                for er in erros_refs[:10]:
                    linhas.append(f"    - {er}")
                falhas += 1
            else:
                linhas.append("  [OK]    Paridade 1:1 e referências dos pools confirmadas")
        except Exception as exc:
            linhas.append(f"  [FALHA] Erro ao comparar JSONs: {exc}")
            falhas += 1
    else:
        linhas.append("  [FALHA] config.json ou prompts/dinamicas.json ausente")
        falhas += 1

    # 4. Compilação em memória (sem gravar .pyc no OneDrive) e verificação AST F821-like em passe único.
    arquivos_py = _coletar_arquivos_python(root)
    linhas.append(f"[Integridade Python ({len(arquivos_py)} arquivo(s))]")
    erros_comp = 0
    erros_ast = 0
    for arq_py in arquivos_py:
        chave_cache_py = None
        raw_bytes: bytes | None = None
        try:
            raw_bytes = arq_py.read_bytes()
            sha_py = hashlib.sha256(raw_bytes).hexdigest()
            chave_cache_py = (str(arq_py.resolve()), sha_py)
        except Exception:
            chave_cache_py = None
        if chave_cache_py is not None and chave_cache_py in _CACHE_AST_POR_SHA256:
            indefs = _CACHE_AST_POR_SHA256[chave_cache_py]
            if indefs:
                amostra = ", ".join(f"L{ln}:{nm}" for ln, nm in indefs[:5])
                linhas.append(f"  [FALHA] nome indefinido (AST) em {arq_py.name}: {amostra}")
                erros_ast += len(indefs)
                falhas += 1
            continue
        try:
            src_py = (raw_bytes.decode("utf-8") if raw_bytes is not None else arq_py.read_text(encoding="utf-8"))
            tree_py = ast.parse(src_py, filename=str(arq_py))
            compile(tree_py, str(arq_py), "exec")
        except SyntaxError as exc:
            linhas.append(f"  [FALHA] syntax error em {arq_py.name}: {exc}")
            erros_comp += 1
            falhas += 1
            continue
        except Exception as exc:
            linhas.append(f"  [FALHA] py_compile {arq_py.name}: {exc}")
            erros_comp += 1
            falhas += 1
            continue
        indefs = verificar_nomes_indefinidos_ast(arq_py, tree=tree_py)
        if chave_cache_py is not None:
            _CACHE_AST_POR_SHA256[chave_cache_py] = list(indefs)
        if indefs:
            amostra = ", ".join(f"L{ln}:{nm}" for ln, nm in indefs[:5])
            linhas.append(f"  [FALHA] nome indefinido (AST) em {arq_py.name}: {amostra}")
            erros_ast += len(indefs)
            falhas += 1
    if erros_comp == 0 and erros_ast == 0:
        linhas.append("  [OK]    py_compile 0 erro(s) · AST nomes indefinidos 0")

    codigo = 0 if falhas == 0 else 1
    linhas.append(f"Resultado check_budgets: {'OK' if codigo == 0 else f'FALHA ({falhas} erro(s))'}")
    return codigo, linhas


def main(argv: list[str] | None = None) -> int:
    root_override = Path(argv[0]) if argv else None
    codigo, linhas = executar_check_budgets(root_override)
    for ln in linhas:
        print(ln)
    return codigo


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
