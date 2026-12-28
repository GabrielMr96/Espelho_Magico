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
from .extrator_v7 import EdicaoEstruturadaV7, ItemGiroV7, MateriaV7, obter_categorias_giro_programa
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


_STOPWORDS_REDUNDANCIA_V7 = frozenset({
    "para", "com", "uma", "dos", "das", "pelo", "pela", "pelos", "pelas", "como",
    "mais", "sobre", "entre", "apos", "antes", "contra", "ainda", "novo", "nova",
    "novos", "novas", "pode", "podem", "sera", "foram", "esta", "estao", "isso",
    "este", "seus", "suas", "segundo", "afirmou", "disse", "anunciou", "revelou",
    "filme", "serie", "jogo", "empresa", "brasil", "estados", "unidos", "milhoes",
    "bilhoes", "durante", "tambem", "apenas", "cerca", "desde", "onde", "quando",
})


def _tokens_conteudo_v7(texto: str) -> set[str]:
    norm = _norm_ascii(texto)
    return {
        t for t in re.findall(r"[a-z0-9]{4,}", norm)
        if not t.isdigit() and t not in _STOPWORDS_REDUNDANCIA_V7
    }


def _numeros_v7(texto: str) -> set[str]:
    return {
        m.group(0).replace(".", "").replace(",", ".")
        for m in re.finditer(r"\d+(?:[.,]\d+)?", str(texto or ""))
    }


def _filtrar_bullets_redundantes_com_prosa(paragrafos: list[str], bullets: list[str]) -> list[str]:
    """Remove bullets que apenas repetem números e fatos já narrados nos parágrafos da mesma seção."""
    if not bullets or not paragrafos:
        return list(bullets or [])
    prosa_txt = " ".join(str(p or "") for p in paragrafos)
    toks_prosa = _tokens_conteudo_v7(prosa_txt)
    nums_prosa = _numeros_v7(prosa_txt)
    if not toks_prosa:
        return list(bullets)

    mantidos: list[str] = []
    for b in bullets:
        b_limpo = _limpar_bullet_texto(b)
        if not b_limpo:
            continue
        # Remove eventual rótulo inicial '**Chave:**' para medir apenas o conteúdo factual do bullet.
        b_corpo = re.sub(r"^\*{1,2}[^*:\n]{2,40}:\*{1,2}\s*", "", b_limpo).strip() or b_limpo
        toks_b = _tokens_conteudo_v7(b_corpo)
        nums_b = _numeros_v7(b_corpo)
        nums_novos = nums_b - nums_prosa
        if not toks_b:
            if not nums_novos:
                continue
            mantidos.append(b_limpo)
            continue
        # Usa radicais de 5 chars para pegar paráfrases ('estreou'/'estreia', 'espectadores'/'espectador').
        stems_prosa = {t[:5] if len(t) >= 5 else t for t in toks_prosa}
        stems_b = {t[:5] if len(t) >= 5 else t for t in toks_b}
        cobertos = len(stems_b & stems_prosa) / max(1, len(stems_b))
        if not nums_novos and cobertos >= 0.60:
            continue
        mantidos.append(b_limpo)
    return mantidos


def _extrair_obras_entidades_titulo_v7(titulo: str) -> set[str]:
    """Extrai entidades próprias/obras específicas de um título `##` (ignorando marcas guarda-chuva amplas)."""
    ombrelas = {
        _norm_ascii(x)
        for x in (getattr(config, "CONSOLIDACAO", {}) or {}).get("entidades_ombrela", ())
        if _norm_ascii(x)
    } | {
        "brasil", "eua", "estados unidos", "hollywood", "cinema", "series", "streaming",
        "exibicao", "estreia", "bilheteria", "lancamento", "temporada",
    }
    raw = str(titulo or "").strip()
    ents: set[str] = set()
    # Sequências capitalizadas (2+ palavras, ex.: 'Harry Potter', 'Doutor Destino', 'Hollow Knight').
    for m in re.finditer(
        r"\b[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9'’-]+(?:\s+(?:(?:de|da|do|das|dos|e|of|the|and|in)\s+)?[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9'’-]+)+",
        raw,
    ):
        cand = _norm_ascii(m.group(0))
        if len(cand) >= 5 and cand not in ombrelas:
            ents.add(cand)
    # Títulos entre aspas.
    for m_q in re.finditer(r"[\"“'‘]([^\"”'’]{4,60})[\"”'’]", raw):
        cand = _norm_ascii(m_q.group(1))
        if len(cand) >= 4 and cand not in ombrelas:
            ents.add(cand)
    return ents


def _fundir_materias_curtas_mesma_obra(materias: list[MateriaV7]) -> list[MateriaV7]:
    """Incorpora notas curtas (1–2 linhas) sobre a mesma obra/franquia como parágrafo final da matéria principal."""
    if len(materias) < 2:
        return list(materias)
    resultado: list[MateriaV7] = []
    ancoras_resultado: list[set[str]] = []

    for mat in materias:
        corpo_txt = " ".join(mat.paragrafos).strip()
        qtd_frases = len([f for f in re.split(r"(?<=[.!?])\s+", corpo_txt) if f.strip()])
        eh_nota_curta = (
            not mat.subsecoes
            and len(mat.paragrafos) <= 1
            and len(mat.bullets) == 0
            and 0 < len(corpo_txt) <= 360
            and qtd_frases <= 2
        )
        ents_mat = _extrair_obras_entidades_titulo_v7(mat.titulo)
        if eh_nota_curta and ents_mat and resultado:
            idx_alvo = None
            for idx_ant, ents_ant in enumerate(ancoras_resultado):
                # Casa entidade composta idêntica ou contida (ex.: 'exibicao de harry potter' vs 'harry potter').
                if any(
                    ea == em or (len(ea) >= 6 and ea in em) or (len(em) >= 6 and em in ea)
                    for ea in ents_ant
                    for em in ents_mat
                ):
                    idx_alvo = idx_ant
                    break
            if idx_alvo is not None:
                alvo = resultado[idx_alvo]
                novos_pars = list(alvo.paragrafos) + [p for p in mat.paragrafos if p not in alvo.paragrafos]
                resultado[idx_alvo] = alvo.model_copy(update={"paragrafos": novos_pars})
                continue

        resultado.append(mat)
        corpo_anc = f"{mat.titulo} {mat.paragrafos[0][:160] if mat.paragrafos else ''}"
        ancoras_resultado.append(_extrair_obras_entidades_titulo_v7(corpo_anc))

    return resultado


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
    """Renderiza `## Giro Rápido` com bullets atômicos `- **Rótulo:** texto` sem subtítulos `###` genéricos redundantes."""
    from .consolidacao import eh_bullet_oco_sem_fato

    limpos: list[ItemGiroV7] = []
    vistos: set[str] = set()
    for it in itens:
        rot = str(it.rotulo or "").strip()
        txt = _limpar_bullet_texto(it.texto)
        if not rot or not txt:
            continue
        if eh_bullet_oco_sem_fato(f"- **{rot}:** {txt}"):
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

    grupos_por_cat: dict[str, list[ItemGiroV7]] = {}
    for it in limpos:
        cat = _resolver_categoria_item_giro(it, programa, cats_perm, fallback_neutro)
        grupos_por_cat.setdefault(cat, []).append(it)

    # Colapsa categorias cujos títulos se sobrepõem no eixo temático específico
    # (ex.: 'Séries e Streaming' + 'Cinema e Séries' -> fundidos), preservando eixos distintos ('Futebol Internacional' vs 'Futebol Brasileiro').
    grupos_sem_sobreposicao: dict[str, list[ItemGiroV7]] = {}
    toks_cats_ativas: list[tuple[str, set[str]]] = []
    stop_cat = {
        "mais", "notas", "outros", "destaques", "giro", "adicionais", "rapidas",
        "futebol", "mercado", "gamer", "esportivos", "esporte",
    }
    for cat, lst in grupos_por_cat.items():
        toks_c = {
            w for w in re.findall(r"[a-z0-9]{4,}", _norm_ascii(cat))
            if w not in stop_cat
        }
        cat_destino = None
        for cat_prev, toks_prev in toks_cats_ativas:
            if toks_c and toks_prev and (toks_c & toks_prev):
                cat_destino = cat_prev
                break
        if cat_destino is not None:
            grupos_sem_sobreposicao[cat_destino].extend(lst)
        else:
            grupos_sem_sobreposicao[cat] = list(lst)
            toks_cats_ativas.append((cat, toks_c))
    grupos_por_cat = grupos_sem_sobreposicao

    neutros_norm_set = {_norm_ascii(n) for n in neutros_prog if str(n).strip()}
    cats_com_multiplos = [c for c, lst in grupos_por_cat.items() if len(lst) >= 2]
    cats_tematicas_reais = [c for c in cats_com_multiplos if _norm_ascii(c) not in neutros_norm_set]
    # Por quê: quando não há >= 2 categorias temáticas distintas (ex.: 7 itens caindo em 'Destaques Esportivos' +
    # 'Outros Destaques Esportivos') e o total é <= 9 bullets, consolida em lista direta sem ### artificiais.
    precisa_subsecoes = len(limpos) > 9 or len(cats_tematicas_reais) >= 2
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
        materias_preparadas = _fundir_materias_curtas_mesma_obra(edicao.materias)

        # 1. Matérias principais (`##`) com `###` estritamente aninhadas ao pai e zero bullets redundantes.
        for mat in materias_preparadas:
            bullets_mat = _filtrar_bullets_redundantes_com_prosa(mat.paragrafos, mat.bullets)
            subsecoes_validas = []
            for s in mat.subsecoes:
                b_sub = _filtrar_bullets_redundantes_com_prosa(s.paragrafos, s.bullets)
                if s.titulo and (s.paragrafos or b_sub):
                    subsecoes_validas.append((s, b_sub))
            tem_corpo_mat = bool(mat.paragrafos or bullets_mat)
            # Evita casca `##` vazia por construção: se não tem prosa nem bullets nem subseções, pula.
            if not mat.titulo or (not tem_corpo_mat and not subsecoes_validas):
                continue

            # Se a matéria pai veio sem texto próprio e apenas subseções, promove cada subseção
            # propagando o contexto curto do título pai para não perder o assunto da seção-casca.
            if not tem_corpo_mat and subsecoes_validas:
                ctx_pai = mat.titulo.strip()
                for sub, b_sub in subsecoes_validas:
                    tit_prom = sub.titulo
                    if ctx_pai and len(ctx_pai) <= 55 and _norm_ascii(ctx_pai) not in _norm_ascii(tit_prom):
                        tit_prom = f"{tit_prom} ({ctx_pai})"
                    linhas_s = [f"## {tit_prom}", ""]
                    for p in sub.paragrafos:
                        linhas_s.extend([p, ""])
                    if b_sub:
                        for b in b_sub[:teto_bullets]:
                            linhas_s.append(f"- {_limpar_bullet_texto(b)}")
                        linhas_s.append("")
                    blocos.append("\n".join(linhas_s).strip())
                continue

            linhas_m: list[str] = [f"## {mat.titulo}", ""]
            if mat.contexto_anterior:
                linhas_m.extend([f"> *Contexto anterior: {mat.contexto_anterior}*", ""])
            for p in mat.paragrafos:
                linhas_m.extend([p, ""])
            if bullets_mat:
                for b in bullets_mat[:teto_bullets]:
                    linhas_m.append(f"- {_limpar_bullet_texto(b)}")
                linhas_m.append("")

            for sub, b_sub in subsecoes_validas:
                linhas_m.extend([f"### {sub.titulo}", ""])
                for p in sub.paragrafos:
                    linhas_m.extend([p, ""])
                if b_sub:
                    for b in b_sub[:teto_bullets]:
                        linhas_m.append(f"- {_limpar_bullet_texto(b)}")
                    linhas_m.append("")

            blocos.append("\n".join(linhas_m).strip())

        # 2. Quiz factual opcional — somente quando habilitado para o programa e completo (pergunta + >=2 opções + resposta).
        if (
            config.programa_v7_usa_quiz(programa)
            and edicao.quiz
            and edicao.quiz.pergunta
            and len(edicao.quiz.opcoes) >= 2
            and edicao.quiz.resposta
        ):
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

        # 4. Agenda opcional somente quando habilitada para o programa e sem hardcoding esportivo fora de Gol Contra.
        blocos_ag_validos = [a for a in edicao.agenda if a.dia_label and a.itens]
        if config.programa_v7_usa_agenda(programa) and blocos_ag_validos:
            tit_agenda = config.titulo_agenda_programa_v7(programa)
            linhas_ag = [f"## {tit_agenda}", ""]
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
