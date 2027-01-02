# -*- coding: utf-8 -*-
"""Renderizador determinístico JSON v7.0-alpha → Markdown limpo (Espelho Mágico).

Converte `EdicaoEstruturadaV7` em Markdown pronto para o NotebookLM sem depender
das heurísticas de reparo estrutural por regex de `consolidacao.py`, garantindo por
construção: H1 único, zero casca `##` vazia, `###` sempre subordinada ao `##` pai,
`## Giro Rápido` atômico no padrão `- **Rótulo:** texto` com categorias coerentes
com o programa, e aplicação apenas de utilitários puros de string.
"""

from __future__ import annotations

import datetime
import re
import unicodedata

from . import config
from .consolidacao import (
    aplicar_aliases_empresas_b3,
    aplicar_aliases_titulos_ptbr,
    desescapar_cifroes_moeda_markdown,
    eh_bullet_oco_sem_fato,
    escapar_cifroes_moeda_markdown,
    extrair_data_de_texto,
    limpar_atribuicao_portais_vetados,
    normalizar_decimais_ptbr,
    proteger_asteriscos_internos_markdown,
    remover_negrito_numeros_isolados,
    sanear_bastidores_prosa,
    sanear_mecanismo_prosa,
)
from .extrator_v7 import (
    EdicaoEstruturadaV7,
    FechamentoMercadoV7,
    ItemCotacaoV7,
    ItemGiroV7,
    MateriaV7,
    SubsecaoV7,
    obter_categorias_giro_programa,
)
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


_RE_RUNNER_UP_V7 = re.compile(r"^\s*runner[-\s]?up\s*:", re.I)
_RE_QUIZ_VISUAL_SEM_TEXTO_V7 = re.compile(
    r"\b(?:qual\s+(?:é\s+)?a\s+imagem|which\s+image|imagem\s+gerada\s+por\s+ia|look\s+at\s+the\s+photo)\b",
    re.I,
)
_RE_NUM_PREFIXO_OPCAO_V7 = re.compile(r"^\s*(?:\d+[.)]\s+|[-*•]\s+)")
_RE_EVERGREEN_GENERICO_PT_V7 = re.compile(
    r"\b(?:aumenta(?:m)?\s+(?:a\s+)?demanda\s+por\s+energia|consom(?:e|em)\s+(?:mais\s+|cada\s+vez\s+mais\s+)?energia|"
    r"tend[êe]ncia\s+crescente|transforma(?:ndo)?\s+o\s+setor|ganha(?:m)?\s+espa[çc]o\s+no\s+mercado|"
    r"desafios?\s+(?:de\s+sustentabilidade|crescentes)|import[âa]ncia\s+de\s+(?:investir|proteger|adotar))\b",
    re.I,
)
_RE_EVERGREEN_GENERICO_EN_V7 = re.compile(
    r"\b(?:(?:is|are)\s+increasing\s+energy\s+demand|growing\s+energy\s+demand|remains?\s+a\s+key\s+challenge|"
    r"experts?\s+say\s+.{0,40}\s+matters?|why\s+.{0,35}\s+is\s+changing\s+the\s+industry|"
    r"health\s+benefits\s+of\s+|the\s+importance\s+of\s+)\b",
    re.I,
)
_RE_ACAO_CONCRETA_GIRO_V7 = re.compile(
    r"\b(?:anunciou|lan[çc]ou|aprovou|assinou|demitiu|comprou|vendeu|fechou|corrigiu|publicou|"
    r"processou|multou|abriu|encerrou|estreou|adiou|cancelou|contratou|liberou|bloqueou|revelou|"
    r"announced|launched|approved|signed|fired|bought|sold|closed|patched|fixed|published|"
    r"sued|fined|opened|ended|premiered|delayed|cancelled|canceled|hired|released|blocked|revealed|"
    r"cut|raised|agreed|won|lost|banned|recalled|settled|filed|paused|halted|merged|acquired)\b",
    re.I,
)

_MESES_PT_MAP_V7 = {
    "janeiro": 1, "fevereiro": 2, "março": 3, "marco": 3, "abril": 4, "maio": 5, "junho": 6,
    "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
}
_MESES_EN_MAP_V7 = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
_VERBOS_FUTURO_PASSADO_PT_V7 = (
    ("deixará", "deixou"),
    ("assumirá", "assumiu"),
    ("ocorrerá", "ocorreu"),
    ("acontecerá", "aconteceu"),
    ("estreará", "estreou"),
    ("anunciará", "anunciou"),
    ("publicará", "publicou"),
    ("encerrará", "encerrou"),
    ("entrará em vigor", "entrou em vigor"),
    ("será lançado", "foi lançado"),
    ("será lançada", "foi lançada"),
    ("será realizado", "foi realizado"),
    ("será realizada", "foi realizada"),
    ("será publicado", "foi publicado"),
    ("será divulgado", "foi divulgado"),
)
_VERBOS_FUTURO_PASSADO_EN_V7 = (
    ("will step down", "stepped down"),
    ("will leave", "left"),
    ("will take office", "took office"),
    ("will launch", "launched"),
    ("will take place", "took place"),
    ("will take effect", "took effect"),
    ("will end", "ended"),
    ("will release", "released"),
    ("will be released", "was released"),
    ("will be held", "was held"),
)


def _eh_subtitulo_continuidade_v7(titulo: str) -> bool:
    """Identifica subcabeçalhos genéricos de continuidade que nunca podem virar `##` isolado (BL-005)."""
    norm = re.sub(r"[^a-z0-9]+", " ", _norm_ascii(titulo)).strip()
    if not norm:
        return False
    pats = getattr(config, "CONSOLIDACAO_SUBTITULOS_CONTINUIDADE_NAO_PROMOVER", None) or ()
    for pat in pats:
        pn = re.sub(r"[^a-z0-9]+", " ", _norm_ascii(str(pat or ""))).strip()
        if pn and (norm == pn or norm.startswith(pn + " ")):
            return True
    return False


def _normalizar_subsecoes_e_runner_up_v7(materias: list[MateriaV7]) -> list[MateriaV7]:
    """Promove `SubsecaoV7` iniciada por `Runner-up:` para `##` independente (BL-008)."""
    saida: list[MateriaV7] = []
    for mat in materias:
        subs_mantidas: list[SubsecaoV7] = []
        promovidas: list[MateriaV7] = []
        for sub in mat.subsecoes:
            if _RE_RUNNER_UP_V7.match(str(sub.titulo or "")):
                if sub.paragrafos or sub.bullets:
                    promovidas.append(
                        MateriaV7(
                            titulo=sub.titulo,
                            paragrafos=list(sub.paragrafos),
                            bullets=list(sub.bullets),
                            subsecoes=[],
                        )
                    )
                continue
            subs_mantidas.append(sub)
        saida.append(mat.model_copy(update={"subsecoes": subs_mantidas}))
        saida.extend(promovidas)
    return saida


def ancorar_verbos_futuro_datas_passadas_v7(
    texto: str,
    *,
    data_ref: datetime.date | str | None = None,
    idioma: str = "pt",
) -> str:
    """Converte verbos no futuro de notícias/retrospectivas para o pretérito quando a data citada já passou (BL-016)."""
    if not texto:
        return texto
    dt_ref: datetime.date | None = None
    if isinstance(data_ref, datetime.datetime):
        dt_ref = data_ref.date()
    elif isinstance(data_ref, datetime.date):
        dt_ref = data_ref
    elif data_ref:
        s_ref = str(data_ref).strip()
        m_iso = re.match(r"^(20\d{2})-(\d{2})-(\d{2})", s_ref)
        if m_iso:
            try:
                dt_ref = datetime.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            except ValueError:
                dt_ref = None
        else:
            dt_ref = extrair_data_de_texto(s_ref)
    if dt_ref is None:
        h1 = next((ln for ln in str(texto).splitlines() if ln.startswith("# ")), "")
        dt_ref = extrair_data_de_texto(h1)
    if dt_ref is None:
        return texto

    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    if eh_en:
        meses_alt = "|".join(_MESES_EN_MAP_V7.keys())
        verbos_alt = "|".join(re.escape(v) for v, _ in _VERBOS_FUTURO_PASSADO_EN_V7)
        mapa_v = dict(_VERBOS_FUTURO_PASSADO_EN_V7)
        rx = re.compile(
            rf"\b({verbos_alt})\b([^.!?\n]{{0,55}}\bin\s+({meses_alt})\s+(20\d{{2}})\b)",
            re.I,
        )

        def _repl_en(m):
            mes_n = _MESES_EN_MAP_V7.get(m.group(3).lower(), 0)
            ano_n = int(m.group(4))
            if mes_n and (ano_n, mes_n) < (dt_ref.year, dt_ref.month):
                orig_v = m.group(1)
                sub_v = mapa_v.get(orig_v.lower(), orig_v)
                if orig_v[:1].isupper():
                    sub_v = sub_v[:1].upper() + sub_v[1:]
                return f"{sub_v}{m.group(2)}"
            return m.group(0)

        return rx.sub(_repl_en, str(texto))

    meses_alt = "|".join(_MESES_PT_MAP_V7.keys())
    verbos_alt = "|".join(re.escape(v) for v, _ in _VERBOS_FUTURO_PASSADO_PT_V7)
    mapa_v = dict(_VERBOS_FUTURO_PASSADO_PT_V7)
    rx = re.compile(
        rf"\b({verbos_alt})\b([^.!?\n]{{0,55}}\bem\s+({meses_alt})\s+de\s+(20\d{{2}})\b)",
        re.I,
    )

    def _repl_pt(m):
        mes_n = _MESES_PT_MAP_V7.get(m.group(3).lower(), 0)
        ano_n = int(m.group(4))
        if mes_n and (ano_n, mes_n) < (dt_ref.year, dt_ref.month):
            orig_v = m.group(1)
            sub_v = mapa_v.get(orig_v.lower(), orig_v)
            if orig_v[:1].isupper():
                sub_v = sub_v[:1].upper() + sub_v[1:]
            return f"{sub_v}{m.group(2)}"
        return m.group(0)

    return rx.sub(_repl_pt, str(texto))


def _sanear_prosa_pura_v7(texto: str, idioma: str = "pt", *, data_ref: datetime.date | str | None = None) -> str:
    """Aplica exclusivamente utilitários puros de string sobre o Markdown já estruturado."""
    out = str(texto or "")
    out = remover_negrito_numeros_isolados(out)
    if bool(getattr(config, "CONSOLIDACAO_ESCAPAR_CIFROES_SAIDA", False)):
        out = escapar_cifroes_moeda_markdown(out)
    else:
        out = desescapar_cifroes_moeda_markdown(out)
    out = proteger_asteriscos_internos_markdown(out)
    if not str(idioma or "pt").strip().lower().startswith("en"):
        out = normalizar_decimais_ptbr(out, idioma="pt")
        out = aplicar_aliases_empresas_b3(out, idioma="pt")
        out = sanear_mecanismo_prosa(out, idioma="pt")
        out = sanear_bastidores_prosa(out)
        out = aplicar_aliases_titulos_ptbr(out, idioma="pt")
    out = ancorar_verbos_futuro_datas_passadas_v7(out, data_ref=data_ref, idioma=idioma)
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


def _eh_bullet_evergreen_ou_teaser_v7(rotulo: str, texto: str, idioma: str = "pt") -> bool:
    """Filtra teasers ocos e notas evergreen genéricas sem número nem evento concreto (BL-007, BL-018)."""
    linha_md = f"- **{rotulo}:** {texto}"
    if eh_bullet_oco_sem_fato(linha_md):
        return True
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    alvo = f"{rotulo} {texto}".strip()
    rx_ev = _RE_EVERGREEN_GENERICO_EN_V7 if eh_en else _RE_EVERGREEN_GENERICO_PT_V7
    if not rx_ev.search(alvo):
        return False
    # Só descarta como evergreen se não houver número concreto (ignorando anos) nem ação/evento noticioso explícito.
    sem_anos = re.sub(r"\b(?:19|20)\d{2}\b", " ", texto)
    if re.search(r"\d", sem_anos):
        return False
    if _RE_ACAO_CONCRETA_GIRO_V7.search(texto):
        return False
    return True


def _giro_duplica_materia_v7(item: ItemGiroV7, materias: list[MateriaV7]) -> bool:
    """Remove do Giro / Quick Picks qualquer nota já coberta nas matérias ou subseções acima (BL-007)."""
    if not materias:
        return False
    toks_g = _tokens_conteudo_v7(f"{item.rotulo} {item.texto}")
    nums_g = _numeros_v7(item.texto)
    if not toks_g:
        return False
    rot_norm = _norm_ascii(item.rotulo)
    for mat in materias:
        blocos_m = [f"{mat.titulo} {' '.join(mat.paragrafos)} {' '.join(mat.bullets)}"]
        tit_norm = _norm_ascii(mat.titulo)
        for sub in mat.subsecoes:
            blocos_m.append(f"{sub.titulo} {' '.join(sub.paragrafos)} {' '.join(sub.bullets)}")
        for bloco_m in blocos_m:
            toks_m = _tokens_conteudo_v7(bloco_m)
            if not toks_m:
                continue
            comuns = toks_g & toks_m
            ratio = len(comuns) / max(1, len(toks_g))
            if len(comuns) >= 3 and ratio >= 0.50:
                return True
            if len(rot_norm) >= 4 and rot_norm in tit_norm and len(comuns) >= 2:
                nums_m = _numeros_v7(bloco_m)
                if not nums_g or (nums_g & nums_m):
                    return True
    return False


def _renderizar_bloco_giro_v7(
    itens: list[ItemGiroV7],
    programa: str,
    *,
    idioma: str = "pt",
    materias: list[MateriaV7] | None = None,
) -> list[str]:
    """Renderiza `## Giro Rápido` / `## Giro de Notícias` / `## Quick Picks` sem duplicatas nem teasers/evergreen."""
    limpos: list[ItemGiroV7] = []
    vistos: set[str] = set()
    mats_ref = list(materias or [])
    for it in itens:
        rot = str(it.rotulo or "").strip()
        txt = _limpar_bullet_texto(it.texto)
        if not rot or not txt:
            continue
        if _eh_bullet_evergreen_ou_teaser_v7(rot, txt, idioma=idioma):
            continue
        if _giro_duplica_materia_v7(ItemGiroV7(categoria=it.categoria, rotulo=rot, texto=txt), mats_ref):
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
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    neutros_padrao = ["More Quick Picks", "Additional Briefs"] if eh_en else ["Destaques do Giro", "Mais Notas Rápidas"]
    neutros_prog = list(mapa_neutros.get(programa) or (neutros_padrao if eh_en else mapa_neutros.get("padrao_pt")) or neutros_padrao)
    fallback_neutro = str(neutros_prog[0]).strip()
    max_sem_h3 = max(3, int(getattr(config, "CONSOLIDACAO_GIRO_MAX_BULLETS_SEM_H3", 6)))
    tam_bloco = max(2, min(5, int(getattr(config, "CONSOLIDACAO_GIRO_TAM_BLOCO", 5))))
    titulo_giro = config.titulo_giro_programa_v7(programa, idioma=idioma)

    linhas: list[str] = [f"## {titulo_giro}", ""]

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

    # Por quê: alinhado ao teto de `lista_longa` (12 bullets), na v7 renderizamos o Giro como lista plana
    # direta sem `###` intermediários até 12 itens, evitando subtítulos genéricos (`Mais Notas de Negócios`, etc.).
    precisa_subsecoes = len(limpos) > 12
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


def _renderizar_bloco_mercado_v7(
    mercado: FechamentoMercadoV7 | None,
    programa: str,
    *,
    idioma: str = "pt",
) -> list[str]:
    """Renderiza `## Fechamento de Mercado` (PT-BR, <= 6 bullets/subbloco) ou `## Markets` (EN-CA, BL-022)."""
    if mercado is None or not mercado.tem_dados():
        return []
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    tit_mercado = config.titulo_mercado_programa_v7(programa, idioma=idioma)
    teto_bloco = 6

    vistos_ativos: set[str] = set()

    def _dedup_lista(itens_c: list[ItemCotacaoV7]) -> list[ItemCotacaoV7]:
        out_l: list[ItemCotacaoV7] = []
        for c in itens_c:
            ativo = str(c.ativo or "").strip()
            det = _limpar_bullet_texto(c.detalhe)
            if not ativo or not det:
                continue
            ch = _norm_ascii(ativo)
            if ch in vistos_ativos:
                continue
            vistos_ativos.add(ch)
            out_l.append(ItemCotacaoV7(ativo=ativo, detalhe=det))
        return out_l

    indices = _dedup_lista(mercado.indices)
    cambio_cripto = _dedup_lista(mercado.cambio_e_cripto)
    commodities = _dedup_lista(mercado.commodities)
    em_alta = _dedup_lista(mercado.em_alta)
    em_baixa = _dedup_lista(mercado.em_baixa)
    destaques_int = _dedup_lista(mercado.destaques_internacionais)

    todos = indices + cambio_cripto + commodities + em_alta + em_baixa + destaques_int
    if not todos:
        return []

    linhas: list[str] = [f"## {tit_mercado}", ""]
    if eh_en:
        # EN-CA (`The Out of Order Dispatch`): plano quando <= 6 bullets; subtítulos em inglês quando > 6.
        if len(todos) <= teto_bloco:
            for c in todos:
                linhas.append(f"- **{c.ativo}:** {c.detalhe}")
            return linhas
        grupos_en = (
            ("Indices", indices),
            ("Currencies & Crypto", cambio_cripto),
            ("Commodities", commodities),
            ("Top Movers", em_alta + em_baixa),
            ("Global Markets", destaques_int),
        )
        primeiro = True
        for rot_g, lst_g in grupos_en:
            if not lst_g:
                continue
            for ini in range(0, len(lst_g), teto_bloco):
                fatia = lst_g[ini:ini + teto_bloco]
                if not primeiro:
                    linhas.append("")
                primeiro = False
                sub_t = rot_g if ini == 0 else f"More {rot_g}"
                linhas.extend([f"### {sub_t}", ""])
                for c in fatia:
                    linhas.append(f"- **{c.ativo}:** {c.detalhe}")
        return linhas

    # PT-BR (`Fechamento de Caixa` e `Boletim Fora de Ordem`): subblocos <= 6 bullets (BL-022).
    grupos_pt = (
        ("Índices", indices),
        ("Câmbio e Criptoativos", cambio_cripto),
        ("Commodities e Agronegócio", commodities),
        ("Em alta", em_alta),
        ("Em baixa", em_baixa),
        ("Destaques internacionais", destaques_int),
    )
    primeiro = True
    for rot_g, lst_g in grupos_pt:
        if not lst_g:
            continue
        for ini in range(0, len(lst_g), teto_bloco):
            fatia = lst_g[ini:ini + teto_bloco]
            if not primeiro:
                linhas.append("")
            primeiro = False
            sub_t = rot_g if ini == 0 else f"Mais em {rot_g}"
            linhas.extend([f"### {sub_t}", ""])
            for c in fatia:
                linhas.append(f"- **{c.ativo}:** {c.detalhe}")
    return linhas


def _quiz_tem_gabarito_valido_v7(edicao: EdicaoEstruturadaV7) -> bool:
    """Valida se o quiz possui pergunta, >= 2 opções e resposta oficial sem depender de link/imagem."""
    q = edicao.quiz
    if not q or not q.pergunta or len(q.opcoes) < 2 or not q.resposta:
        return False
    pats_ausente = getattr(config, "CONSOLIDACAO_PADROES_GABARITO_AUSENTE_QUIZ", None) or ()
    alvo_chk = f"{q.titulo or ''} {q.pergunta} {q.resposta}"
    for p in pats_ausente:
        if str(p).strip() and re.search(str(p), alvo_chk, re.I):
            return False
    if _RE_QUIZ_VISUAL_SEM_TEXTO_V7.search(alvo_chk):
        return False
    return True


def renderizar_edicao_v7(
    edicao: EdicaoEstruturadaV7,
    *,
    programa: str,
    data_cabecalho_fallback: str = "",
    idioma: str = "pt",
    data_ref: datetime.date | str | None = None,
) -> str:
    """Renderiza `EdicaoEstruturadaV7` em Markdown limpo e pronto para o NotebookLM (v7.4.0)."""
    try:
        eh_en = str(idioma or "pt").strip().lower().startswith("en")
        data_h1 = (edicao.data_cabecalho or data_cabecalho_fallback or "").strip().lstrip("# ").strip()
        blocos: list[str] = []
        if data_h1:
            blocos.append(f"# {data_h1}")

        teto_bullets = max(2, int(getattr(config, "EXTRACAO_V7_MAX_BULLETS_BLOCO", 6)))
        materias_runner = _normalizar_subsecoes_e_runner_up_v7(edicao.materias)
        materias_preparadas = _fundir_materias_curtas_mesma_obra(materias_runner)

        # 1. Matérias principais (`##`) com `###` estritamente aninhadas ao pai e zero bullets redundantes.
        for mat in materias_preparadas:
            bullets_mat = _filtrar_bullets_redundantes_com_prosa(mat.paragrafos, mat.bullets)
            subsecoes_validas = []
            for s in mat.subsecoes:
                b_sub = _filtrar_bullets_redundantes_com_prosa(s.paragrafos, s.bullets)
                if s.titulo and (s.paragrafos or b_sub):
                    subsecoes_validas.append((s, b_sub))
            tem_corpo_mat = bool(mat.paragrafos or bullets_mat)
            if not mat.titulo or (not tem_corpo_mat and not subsecoes_validas):
                continue

            # Se a matéria pai veio sem texto próprio e apenas subseções:
            # - BL-005: subtítulos genéricos de continuidade (`Destaques nacionais e globais`, etc.)
            #   permanecem subordinados sob `## <mat.titulo>` em vez de virarem `##` isolados.
            if not tem_corpo_mat and subsecoes_validas:
                tem_continuidade = any(_eh_subtitulo_continuidade_v7(s.titulo) for s, _ in subsecoes_validas)
                if tem_continuidade:
                    linhas_mc: list[str] = [f"## {mat.titulo}", ""]
                    for sub, b_sub in subsecoes_validas:
                        linhas_mc.extend([f"### {sub.titulo}", ""])
                        for p in sub.paragrafos:
                            linhas_mc.extend([p, ""])
                        if b_sub:
                            for b in b_sub[:teto_bullets]:
                                linhas_mc.append(f"- {_limpar_bullet_texto(b)}")
                            linhas_mc.append("")
                    blocos.append("\n".join(linhas_mc).strip())
                    continue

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
                lbl_ctx = "Previous context" if eh_en else "Contexto anterior"
                linhas_m.extend([f"> *{lbl_ctx}: {mat.contexto_anterior}*", ""])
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

        # 2. Fechamento de Mercado / Markets opcional (BL-012, BL-022).
        if config.programa_v7_usa_mercado(programa):
            linhas_merc = _renderizar_bloco_mercado_v7(edicao.mercado, programa, idioma=idioma)
            if linhas_merc:
                blocos.append("\n".join(linhas_merc).strip())

        # 3. Quiz factual opcional / Fake Headline Detector (1..10) com gabarito obrigatório.
        if config.programa_v7_usa_quiz(programa) and _quiz_tem_gabarito_valido_v7(edicao):
            assert edicao.quiz is not None
            tit_padrao_q = "Trivia" if eh_en else "Curiosidade do Dia"
            tit_q = (edicao.quiz.titulo or tit_padrao_q).strip().rstrip("?.!:")
            teto_quiz = max(4, int(getattr(config, "EXTRACAO_V7_MAX_OPCOES_QUIZ", 10)))
            eh_numerado = bool(edicao.quiz.numerado) or bool(re.search(r"fake\s+headline", tit_q, re.I))
            linhas_q = [f"## {tit_q}", "", edicao.quiz.pergunta, ""]
            for idx_op, op in enumerate(edicao.quiz.opcoes[:teto_quiz], 1):
                op_limpa = _RE_NUM_PREFIXO_OPCAO_V7.sub("", str(op or "")).strip()
                op_limpa = re.sub(r"\s+", " ", op_limpa)
                if eh_numerado:
                    linhas_q.append(f"{idx_op}. {op_limpa}")
                else:
                    linhas_q.append(f"- {op_limpa}")
            resp_txt = edicao.quiz.resposta or ""
            if edicao.quiz.explicacao:
                resp_txt = f"{resp_txt}. {edicao.quiz.explicacao}" if not resp_txt.endswith(".") else f"{resp_txt} {edicao.quiz.explicacao}"
            lbl_resp = "Answer" if eh_en else "Resposta"
            linhas_q.extend(["", f"**{lbl_resp}:** {resp_txt}"])
            blocos.append("\n".join(linhas_q).strip())

        # 4. Giro Rápido / Giro de Notícias / Quick Picks deduplicado e podado (BL-007, BL-018).
        linhas_giro = _renderizar_bloco_giro_v7(
            edicao.giro_rapido,
            programa,
            idioma=idioma,
            materias=materias_preparadas,
        )
        if linhas_giro:
            blocos.append("\n".join(linhas_giro).strip())

        # 5. Agenda opcional somente quando habilitada para o programa e sem hardcoding esportivo fora de Gol Contra.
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
        return _sanear_prosa_pura_v7(md_bruto, idioma=idioma, data_ref=data_ref)
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Erro no renderizador_v7 ({programa}): {exc}[/yellow]")
        raise
