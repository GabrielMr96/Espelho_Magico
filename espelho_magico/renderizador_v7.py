# -*- coding: utf-8 -*-
"""Renderizador determinístico JSON v7.0-alpha → Markdown limpo (Espelho Mágico).

Converte `EdicaoEstruturadaV7` em Markdown pronto para o NotebookLM sem depender
das heurísticas de reparo estrutural por regex de `consolidacao.py`, garantindo por
construção: H1 único, zero casca `##` vazia, `###` sempre subordinada ao `##` pai,
`## Giro Rápido` atômico no padrão `- **Rótulo:** texto` com categorias coerentes
com o programa, e aplicação apenas de utilitários puros de string.
"""

from __future__ import annotations

import re
import unicodedata

from . import config
from .consolidacao import (
    aplicar_aliases_titulos_ptbr,
    escapar_cifroes_moeda_markdown,
    limpar_atribuicao_portais_vetados,
    normalizar_decimais_ptbr,
    proteger_asteriscos_internos_markdown,
    remover_negrito_numeros_isolados,
    sanear_bastidores_prosa,
    sanear_mecanismo_prosa,
)
from .extrator_v7 import EdicaoEstruturadaV7, ItemGiroV7, obter_categorias_giro_programa
from .log import logger


def _norm_ascii(texto: str) -> str:
    sem = "".join(
        ch for ch in unicodedata.normalize("NFKD", str(texto or "").lower())
        if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", sem).strip()


def _limpar_bullet_texto(texto: str) -> str:
    s = re.sub(r"^\s*[-*•]\s+", "", str(texto or "").strip())
    return re.sub(r"\s+", " ", s).strip()


def _sanear_prosa_pura_v7(texto: str, idioma: str = "pt") -> str:
    """Aplica exclusivamente utilitários puros de string sobre o Markdown já estruturado."""
    out = str(texto or "")
    out = remover_negrito_numeros_isolados(out)
    out = escapar_cifroes_moeda_markdown(out)
    out = proteger_asteriscos_internos_markdown(out)
    if not str(idioma or "pt").strip().lower().startswith("en"):
        out = normalizar_decimais_ptbr(out, idioma="pt")
        out = sanear_mecanismo_prosa(out, idioma="pt")
        out = sanear_bastidores_prosa(out)
        out = aplicar_aliases_titulos_ptbr(out, idioma="pt")
    out = limpar_atribuicao_portais_vetados(out)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def _resolver_categoria_item_giro(
    item: ItemGiroV7,
    programa: str,
    categorias_permitidas: list[str],
    fallback_neutro: str,
) -> str:
    """Valida a categoria contra o domínio do programa e corrige incoerências óbvias (ex.: clube BR em Internacional)."""
    sub_mapa = (getattr(config, "CONSOLIDACAO_GIRO_SUBCATEGORIAS_POR_PROGRAMA", None) or {}).get(programa)
    mapa_perm = {_norm_ascii(c): c for c in categorias_permitidas}
    cat_raw = str(item.categoria or "").strip()
    cat_escolhida = mapa_perm.get(_norm_ascii(cat_raw), "")

    # Checa aderência temática por palavras-chave configuradas no `config.json` para impedir
    # incoerências clássicas como clube brasileiro caindo em "Futebol Internacional".
    if isinstance(sub_mapa, dict) and sub_mapa:
        texto_norm = _norm_ascii(f"{item.rotulo} {item.texto}")
        scores: dict[str, int] = {}
        for cat_nome, termos in sub_mapa.items():
            pts = 0
            for termo in (termos or []):
                tn = _norm_ascii(termo)
                if tn and re.search(rf"(?<![a-z0-9]){re.escape(tn)}(?![a-z0-9])", texto_norm):
                    pts += 1
            if pts > 0:
                scores[cat_nome] = pts
        if scores:
            melhor_cat, melhor_pts = max(scores.items(), key=lambda kv: kv[1])
            pts_atual = scores.get(cat_escolhida, 0)
            if not cat_escolhida or (pts_atual == 0 and melhor_pts >= 1):
                cat_escolhida = melhor_cat

    return cat_escolhida or fallback_neutro


def _renderizar_bloco_giro_v7(itens: list[ItemGiroV7], programa: str) -> list[str]:
    """Renderiza `## Giro Rápido` com bullets atômicos `- **Rótulo:** texto` e grupos de no máximo 5–6 itens."""
    limpos: list[ItemGiroV7] = []
    vistos: set[str] = set()
    for it in itens:
        rot = str(it.rotulo or "").strip()
        txt = _limpar_bullet_texto(it.texto)
        if not rot or not txt:
            continue
        chave = _norm_ascii(f"{rot} {txt[:90]}")
        if chave in vistos:
            continue
        vistos.add(chave)
        limpos.append(ItemGiroV7(categoria=it.categoria, rotulo=rot, texto=txt))

    if not limpos:
        return []

    cats_perm = obter_categorias_giro_programa(programa)
    mapa_neutros = getattr(config, "CONSOLIDACAO_GIRO_SUBTITULOS_NEUTROS_POR_PROGRAMA", None) or {}
    neutros_prog = list(mapa_neutros.get(programa) or mapa_neutros.get("padrao_pt") or ["Destaques do Giro", "Mais Notas Rápidas"])
    fallback_neutro = str(neutros_prog[0]).strip()
    max_sem_h3 = max(3, int(getattr(config, "CONSOLIDACAO_GIRO_MAX_BULLETS_SEM_H3", 6)))
    tam_bloco = max(2, min(5, int(getattr(config, "CONSOLIDACAO_GIRO_TAM_BLOCO", 5))))

    linhas: list[str] = ["## Giro Rápido", ""]

    # Com até `max_sem_h3` (6) bullets e sem categorias distintas com >= 2 itens, mantém lista plana limpa.
    grupos_por_cat: dict[str, list[ItemGiroV7]] = {}
    for it in limpos:
        cat = _resolver_categoria_item_giro(it, programa, cats_perm, fallback_neutro)
        grupos_por_cat.setdefault(cat, []).append(it)

    cats_com_multiplos = [c for c, lst in grupos_por_cat.items() if len(lst) >= 2]
    precisa_subsecoes = len(limpos) > max_sem_h3 or len(cats_com_multiplos) >= 2

    if not precisa_subsecoes:
        for it in limpos:
            linhas.append(f"- **{it.rotulo}:** {it.texto}")
        return linhas

    # Reagrupa itens órfãos (categorias com 1 item) no grupo neutro para nunca gerar `###` com 1 bullet.
    grupos_finais: dict[str, list[ItemGiroV7]] = {}
    orfaos: list[ItemGiroV7] = []
    for cat, lst in grupos_por_cat.items():
        if len(lst) >= 2:
            grupos_finais[cat] = list(lst)
        else:
            orfaos.extend(lst)
    if orfaos:
        if fallback_neutro in grupos_finais:
            grupos_finais[fallback_neutro].extend(orfaos)
        elif len(orfaos) >= 2 or not grupos_finais:
            grupos_finais[fallback_neutro] = orfaos
        else:
            # Anexa 1 órfão ao menor grupo existente (respeitando teto) para evitar subtítulo solitário.
            menor_cat = min(grupos_finais.keys(), key=lambda c: len(grupos_finais[c]))
            grupos_finais[menor_cat].extend(orfaos)

    # Fatiamento determinístico: nenhum bloco `###` excede `max_sem_h3` (fatiado em blocos de 4–5).
    idx_neutro_extra = 1
    blocos_render: list[tuple[str, list[ItemGiroV7]]] = []
    for cat, lst in grupos_finais.items():
        if len(lst) <= max_sem_h3:
            blocos_render.append((cat, lst))
        else:
            for ini in range(0, len(lst), tam_bloco):
                fatia = lst[ini:ini + tam_bloco]
                if ini == 0:
                    titulo_sub = cat
                else:
                    if idx_neutro_extra < len(neutros_prog):
                        titulo_sub = str(neutros_prog[idx_neutro_extra]).strip()
                        idx_neutro_extra += 1
                    else:
                        titulo_sub = f"Mais em {cat}"
                blocos_render.append((titulo_sub, fatia))

    for i_b, (titulo_sub, lst) in enumerate(blocos_render):
        if i_b > 0:
            linhas.append("")
        linhas.append(f"### {titulo_sub}")
        linhas.append("")
        for it in lst:
            linhas.append(f"- **{it.rotulo}:** {it.texto}")

    return linhas


def renderizar_edicao_v7(
    edicao: EdicaoEstruturadaV7,
    *,
    programa: str,
    data_cabecalho_fallback: str = "",
    idioma: str = "pt",
) -> str:
    """Renderiza `EdicaoEstruturadaV7` em Markdown limpo e pronto para o NotebookLM."""
    try:
        data_h1 = (edicao.data_cabecalho or data_cabecalho_fallback or "").strip().lstrip("# ").strip()
        blocos: list[str] = []
        if data_h1:
            blocos.append(f"# {data_h1}")

        teto_bullets = max(2, int(getattr(config, "EXTRACAO_V7_MAX_BULLETS_BLOCO", 6)))

        # 1. Matérias principais (`##`) com `###` estritamente aninhadas ao pai.
        for mat in edicao.materias:
            subsecoes_validas = [
                s for s in mat.subsecoes
                if s.titulo and (s.paragrafos or s.bullets)
            ]
            tem_corpo_mat = bool(mat.paragrafos or mat.bullets)
            # Evita casca `##` vazia por construção: se não tem prosa nem bullets nem subseções, pula.
            if not mat.titulo or (not tem_corpo_mat and not subsecoes_validas):
                continue

            # Se a matéria pai veio sem texto próprio e apenas subseções, promove cada subseção
            # com segurança já na renderização em vez de emitir casca vazia.
            if not tem_corpo_mat and subsecoes_validas:
                for sub in subsecoes_validas:
                    linhas_s = [f"## {sub.titulo}", ""]
                    for p in sub.paragrafos:
                        linhas_s.extend([p, ""])
                    if sub.bullets:
                        for b in sub.bullets[:teto_bullets]:
                            linhas_s.append(f"- {_limpar_bullet_texto(b)}")
                        linhas_s.append("")
                    blocos.append("\n".join(linhas_s).strip())
                continue

            linhas_m: list[str] = [f"## {mat.titulo}", ""]
            if mat.contexto_anterior:
                linhas_m.extend([f"> *Contexto anterior: {mat.contexto_anterior}*", ""])
            for p in mat.paragrafos:
                linhas_m.extend([p, ""])
            if mat.bullets:
                for b in mat.bullets[:teto_bullets]:
                    linhas_m.append(f"- {_limpar_bullet_texto(b)}")
                linhas_m.append("")

            for sub in subsecoes_validas:
                linhas_m.extend([f"### {sub.titulo}", ""])
                for p in sub.paragrafos:
                    linhas_m.extend([p, ""])
                if sub.bullets:
                    for b in sub.bullets[:teto_bullets]:
                        linhas_m.append(f"- {_limpar_bullet_texto(b)}")
                    linhas_m.append("")

            blocos.append("\n".join(linhas_m).strip())

        # 2. Quiz factual opcional (somente quando completo: pergunta + >=2 opções + resposta).
        if edicao.quiz and edicao.quiz.pergunta and len(edicao.quiz.opcoes) >= 2 and edicao.quiz.resposta:
            tit_q = (edicao.quiz.titulo or "Curiosidade do Dia").strip().rstrip("?.!:")
            linhas_q = [f"## {tit_q}", "", edicao.quiz.pergunta, ""]
            for op in edicao.quiz.opcoes[:6]:
                linhas_q.append(f"- {_limpar_bullet_texto(op)}")
            resp_txt = edicao.quiz.resposta
            if edicao.quiz.explicacao:
                resp_txt = f"{resp_txt}. {edicao.quiz.explicacao}" if not resp_txt.endswith(".") else f"{resp_txt} {edicao.quiz.explicacao}"
            linhas_q.extend(["", f"**Resposta:** {resp_txt}"])
            blocos.append("\n".join(linhas_q).strip())

        # 3. Giro Rápido atômico e coerente com as categorias do programa.
        linhas_giro = _renderizar_bloco_giro_v7(edicao.giro_rapido, programa)
        if linhas_giro:
            blocos.append("\n".join(linhas_giro).strip())

        # 4. Agenda opcional com dia explícito por subseção.
        blocos_ag_validos = [a for a in edicao.agenda if a.dia_label and a.itens]
        if blocos_ag_validos:
            linhas_ag = ["## Agenda Esportiva", ""]
            for i_a, ag in enumerate(blocos_ag_validos):
                if i_a > 0:
                    linhas_ag.append("")
                linhas_ag.extend([f"### {ag.dia_label}", ""])
                for item_ag in ag.itens:
                    linhas_ag.append(f"- {_limpar_bullet_texto(item_ag)}")
            blocos.append("\n".join(linhas_ag).strip())

        md_bruto = "\n\n".join(b for b in blocos if b.strip()).strip()
        return _sanear_prosa_pura_v7(md_bruto, idioma=idioma)
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Erro no renderizador_v7 ({programa}): {exc}[/yellow]")
        raise
