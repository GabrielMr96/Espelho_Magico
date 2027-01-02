# -*- coding: utf-8 -*-
"""Geração local automática e validação determinística de Título + Descrição HTML do Spotify (v7.2.1-alpha).

Roda no pós-extração sobre o `.md` final já higienizado usando os prompts oficiais
(`prompts/spotify_pt_br_universal.md` e `prompts/spotify_en_the_out_of_order_dispatch.md`)
e `gemini-3-flash-preview` titular (fallback `gemini-helium` -> `flash-lite`), gravando em
`temp_prompts/<Programa> #<N>.spotify.txt` (ou `temp_prompts/_dry_run/` em `--dry-run`) em modo 100% fail-open.
"""

from __future__ import annotations

import html as html_lib
import re
from pathlib import Path
from typing import Any

from . import config
from .log import escape, log_detalhe, logger

_RE_CERCA_EXTERNA_4 = re.compile(r"````(?:text|markdown|md)?\s*\r?\n(.*?)\r?\n````\s*$", re.S | re.I)
_RE_BLOCO_TEXT = re.compile(r"```text[ \t]*\r?\n(.*?)\r?\n```", re.S | re.I)
_RE_BLOCO_HTML = re.compile(r"```html[ \t]*\r?\n(.*?)\r?\n```", re.S | re.I)
_RE_BLOCO_UNICO_FENCE = re.compile(r"```(?:text|markdown|md)?[ \t]*\r?\n(.*?)\r?\n```", re.S | re.I)
_RE_QUALQUER_TAG_HTML = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9]*)\b([^>]*)>")
_RE_HREF_VALIDO = re.compile(r"""^\s+href=(?:"https?://[^"\s<>]+"|'https?://[^'\s<>]+')\s*$""", re.I)
_RE_PARAGRAFOS_HTML = re.compile(r"<p>([\s\S]*?)</p>", re.I)
_RE_CIFRAO_ESCAPADO = re.compile(r"\\\$")
_RE_MOEDA_SOLTA_EN_CA = re.compile(r"(?<!US)(?<!CA)(?<!AU)(?<!NZ)(?<!HK)(?<!MX)\$(?=\s*\d)")
_RE_CITACAO_NOTEBOOKLM = re.compile(r"\[\d+(?:\s*,\s*\d+)*\]|\(\d+\)")
_RE_SUFIXO_TITULO_GENERICO = re.compile(r"\s+—\s+[^—#\n]{2,55}\s+#\d+\s*$")
_RE_EDICAO_NUM = re.compile(r"#(\d+)\b")
_RE_EMOJI = re.compile(
    "["
    "\U0001F1E0-\U0001FAFF"
    "\u2300-\u23FF"
    "\u2600-\u27BF"
    "\u2B50\u2B55\uFE0F\u200D"
    "]+",
    flags=re.UNICODE,
)
_RE_LISTA_LINHA = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)", re.M)
_RE_LISTA_DENTRO_P = re.compile(r"<p>\s*(?:[-*•]\s+|\d+[.)]\s+)", re.I)

_RE_VALOR_MONETARIO_OU_PCT_SPOTIFY = re.compile(
    r"(?:(?:R|US|CA|AU)\$\s*\d+(?:[.,]\d+)?(?:\s*(?:mil|milh(?:ão|ões)|bilh(?:ão|ões)|trilh(?:ão|ões)|bi|mi|tri|million|billion|trillion|[MBK]))?(?![A-Za-zÀ-ÿ])|\b\d+(?:[.,]\d+)?\s*%)",
    re.I,
)

# Exceções lexicais não-numéricas mascaradas antes de detectar números/ordinais por extenso evitáveis.
_RE_EXCECOES_EXTENSO_PT = re.compile(
    r"\b(?:segunda|ter[çc]a|quarta|quinta|sexta)-feira\b|"
    r"\b(?:nesta|nessa|na|de|desde|at[ée]|pr[óo]xima|[úu]ltima|passada)\s+(?:segunda|ter[çc]a|quarta|quinta|sexta)\b|"
    r"\bsegundo\s+(?:relatos?|apura[çc][ãa]o|fontes?|dados?|informa[çc][õo]es|levantamento|estudo|pesquisa|analistas?|autoridades|comunicado|nota|o|a|os|as)\b|"
    r"\b(?:por|em|de|poucos|alguns|fra[çc][ãa]o\s+de)\s+segundos?\b|"
    r"\b(?:do|no|ao|pelo|cada)\s+segundo\b|"
    r"\bprimeir[oa]s?-ministr[oa]s?\b|"
    r"\bmat[ée]rias?-primas?\b|"
    r"\bsegunda\s+(?:ordem|m[ãa]o)\b|"
    r"\bprimeira\s+m[ãa]o\b|"
    r"\bterceiro\s+mundo\b|"
    r"\b(?:de|para|com|por)\s+terceiros\b",
    re.I,
)
_RE_EXCECOES_EXTENSO_EN = re.compile(
    r"\b(?:split-second|per\s+second|every\s+second|a\s+second|one\s+second|seconds|second\s+to\s+none|"
    r"first-hand|second-hand|third-party|third\s+parties|prime\s+minister|first\s+nations?|first\s+lady|middle\s+powers?)\b",
    re.I,
)

# Cardinais >= 2, "um/uma" em unidades críticas e ordinais acompanhados de substantivo contável (evita falsos positivos).
_RE_EXTENSO_PT = re.compile(
    r"\b(?:dois|duas|tr[êe]s|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|"
    r"quatorze|catorze|quinze|dezesseis|dezessete|dezoito|dezenove|vinte|trinta|"
    r"quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|duzentos|duzentas|"
    r"trezentos|trezentas|quatrocentos|quatrocentas|quinhentos|quinhentas|"
    r"seiscentos|setecentos|oitocentos|novecentos)\b|"
    r"\b(?:um|uma)\s+(?:morte|[óo]bito|v[íi]tima\s+fatal|milh[ãa]o|bilh[ãa]o|trilh[ãa]o|d[íi]gito)\b|"
    r"\b(?:primeir[oa]|segund[oa]|terceir[oa]|quart[oa]|quint[oa]|sext[oa]|s[ée]tim[oa]|oitav[oa]|non[oa]|d[ée]cim[oa]|vig[ée]sim[oa]|cent[ée]sim[oa])\s+"
    r"(?:temporada|lugar|turno|trimestre|semestre|ano|m[êe]s|semana|dia|rodada|edi[çc][ãa]o|epis[óo]dio|corte|lote|pacote|mandato|tempo|set|round|ato|cap[íi]tulo|fase|etapa|onda|vez|maior|menor|colocad[oa])\b|"
    r"\b(?:d[ée]cim[oa]s?|vig[ée]sim[oa]s?|cent[ée]sim[oa]s?)\b",
    re.I,
)

_RE_EXTENSO_EN = re.compile(
    r"\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|"
    r"fifty|sixty|seventy|eighty|ninety|hundred)\b|"
    r"\bone\s+(?:death|fatality|million|billion|trillion|digit)\b|"
    r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|twentieth)\b",
    re.I,
)

_RE_P3_CORPORATIVO_BANIDO_PT = re.compile(
    r"\bdeix(?:e|em)\s+(?:as\s+)?suas?\s+(?:5|cinco)\s+estrelas\b|"
    r"\bdeix(?:e|em)\s+(?:o\s+)?seus?\s+coment[áa]rios?\b",
    re.I,
)
_RE_LINK_INSTAGRAM_P3 = re.compile(
    r"""<a\s+href=(?:"https?://(?:www\.)?instagram\.com/centraldocaos\.pod/?"|'https?://(?:www\.)?instagram\.com/centraldocaos\.pod/?')\s*>\s*@centraldocaos\.pod\s*</a>""",
    re.I,
)
_RE_VERBO_ACAO_INSTAGRAM_PT = re.compile(
    r"\b(?:siga|sigam|segue|acompanhe|acompanhem|acompanha|cola|colem|chega|cheguem|"
    r"passa|passem|corre|corram|vai|v[ãa]o|bate|batam|marca|marquem|chama|chamem|"
    r"procure|procurem|encontra|acha|confere)\b",
    re.I,
)
_RE_COMENTARIO_P3_PT = re.compile(
    r"\bcoment(?:[áa]rios?|e|em|a|ar)\b",
    re.I,
)

_FALLBACKS_P3_PT_PADRAO = (
    'Manda 5 estrelas no Spotify, comenta o que achou e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.',
    'Solta 5 estrelas no Spotify, puxa papo nos comentários e segue a firma no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.',
    'Crava 5 estrelas no Spotify, manda seu palpite nos comentários e acompanha tudo no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.',
    'Bate 5 estrelas no Spotify, comenta o episódio por aqui e siga <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.',
    'Fecha com 5 estrelas no Spotify, comenta o que ficou de fora e passa no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.',
)


def _selecionar_fallback_p3_pt(programa: str = "", numero_edicao: int | None = None) -> str:
    """Seleciona de forma determinística e rotativa 1 CTA PT-BR seco/falado válido para o parágrafo 3."""
    pool_cfg = list(getattr(config, "SPOTIFY_COPY_FALLBACKS_P3_PT", None) or ())
    pool = [str(x).strip() for x in pool_cfg if str(x).strip()] or list(_FALLBACKS_P3_PT_PADRAO)
    semente = sum(ord(ch) for ch in str(programa or "")) + int(numero_edicao or 0)
    return pool[semente % len(pool)]


def _substituir_p3_html(html_desc: str, novo_p3_interno: str) -> str | None:
    """Substitui cirurgicamente apenas o 3º `<p>...</p>` preservando P1 e P2 intactos."""
    matches = list(_RE_PARAGRAFOS_HTML.finditer(html_desc or ""))
    if len(matches) != 3:
        return None
    m3 = matches[2]
    return f"{html_desc[:m3.start()]}<p>{novo_p3_interno.strip()}</p>{html_desc[m3.end():]}"


def desescapar_cifroes_markdown_entrada(md_texto: str) -> str:
    """Converte `R\\$`/`US\\$`/`CA\\$`/`\\$` de volta para `$` apenas na cópia enviada ao modelo do Spotify.

    Por quê: o `.md` final em disco escapa `\\$` para evitar renderização KaTeX no NotebookLM,
    mas o copy do Spotify proíbe barras invertidas antes de cifrões.
    """
    if not md_texto:
        return ""
    return _RE_CIFRAO_ESCAPADO.sub("$", str(md_texto))


def carregar_prompt_spotify(idioma: str = "pt", base_dir: Path | str | None = None) -> str:
    """Lê o prompt oficial do Spotify (PT-BR ou EN-CA) removendo apenas a cerca externa de 4 crases."""
    raiz = Path(base_dir) if base_dir is not None else Path(config.BASE_DIR)
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    rel = (
        getattr(config, "SPOTIFY_COPY_PROMPT_EN", "prompts/spotify_en_the_out_of_order_dispatch.md")
        if eh_en
        else getattr(config, "SPOTIFY_COPY_PROMPT_PT", "prompts/spotify_pt_br_universal.md")
    )
    arq = Path(rel) if Path(rel).is_absolute() else (raiz / rel)
    bruto = arq.read_text(encoding="utf-8").strip()
    m4 = _RE_CERCA_EXTERNA_4.search(bruto)
    if m4:
        return m4.group(1).strip()
    linhas = bruto.splitlines()
    if linhas and linhas[0].lstrip().startswith("# "):
        return "\n".join(linhas[1:]).strip()
    return bruto


_RE_LINHA_CERCA_MD = re.compile(r"^[ \t]*```(?:text|html|markdown|md)?[ \t]*$", re.M | re.I)


def _separar_titulo_e_html_de_texto(texto: str) -> tuple[str | None, str | None]:
    """Separa linha(s) de título antes do 1º `<p>` e o trecho HTML a partir do 1º `<p>`."""
    m_p = re.search(r"<p>", texto or "", flags=re.I)
    if not m_p:
        return None, None
    tit_part = texto[:m_p.start()].strip()
    htm_part = texto[m_p.start():].strip()
    return tit_part or None, htm_part or None


def extrair_blocos_spotify(resposta_bruta: str) -> tuple[str | None, str | None]:
    """Extrai Título e HTML de 1 bloco único `text`, 2 blocos legados, formato híbrido ou texto sem cercas."""
    txt = str(resposta_bruta or "").strip()
    if not txt:
        return None, None
    m4 = _RE_CERCA_EXTERNA_4.match(txt)
    if m4:
        txt = m4.group(1).strip()

    m_txt = _RE_BLOCO_TEXT.search(txt)
    m_html = _RE_BLOCO_HTML.search(txt)

    # (a) Retrocompatibilidade com respostas legadas em 2 blocos separados (`text` + `html`).
    if m_txt and m_html:
        return m_txt.group(1).strip(), m_html.group(1).strip()

    # (b) Formato primário: 1 único bloco cercado (`text` ou genérico) contendo título + `<p>...</p>`.
    m_unico = m_txt or (None if m_html else _RE_BLOCO_UNICO_FENCE.search(txt))
    if m_unico:
        miolo = m_unico.group(1).strip()
        if re.search(r"<p>", miolo, flags=re.I):
            return _separar_titulo_e_html_de_texto(miolo)

    # (c) Formato híbrido comum em modelos menores: título cercado em ```text sem `<p>`,
    # com `<p>...</p>` em um 2º bloco cercado OU solto fora da cerca.
    if m_txt:
        tit_cercado = m_txt.group(1).strip() or None
        for bloco_extra in _RE_BLOCO_UNICO_FENCE.findall(txt):
            miolo_extra = bloco_extra.strip()
            if re.search(r"<p>", miolo_extra, flags=re.I):
                return tit_cercado, miolo_extra
        restante = f"{txt[:m_txt.start()]}\n{txt[m_txt.end():]}"
        restante_limpo = _RE_LINHA_CERCA_MD.sub("", restante).strip()
        m_p_fora = re.search(r"<p>", restante_limpo, flags=re.I)
        if m_p_fora:
            return tit_cercado, restante_limpo[m_p_fora.start():].strip() or None
        return tit_cercado, None

    if m_html:
        htm_cercado = m_html.group(1).strip() or None
        restante = f"{txt[:m_html.start()]}\n{txt[m_html.end():]}"
        tit_fora = _RE_LINHA_CERCA_MD.sub("", restante).strip()
        return tit_fora or None, htm_cercado

    # (d) Resposta sem cercas (ou com cerca aberta não fechada) contendo `<p>...</p>`.
    sem_cercas = _RE_LINHA_CERCA_MD.sub("", txt).strip()
    if re.search(r"<p>", sem_cercas, flags=re.I):
        return _separar_titulo_e_html_de_texto(sem_cercas)

    # (e) Sem cercas e sem `<p>`: mantém diagnóstico explícito de blocos ausentes.
    return None, None


def _texto_interno_html(trecho_html: str) -> str:
    sem_tags = re.sub(r"<[^>]+>", "", str(trecho_html or ""))
    return re.sub(r"\s+", " ", html_lib.unescape(sem_tags)).strip()


def _detectar_extenso_evitavel(texto: str, eh_en: bool) -> str | None:
    if not texto:
        return None
    if eh_en:
        limpo = _RE_EXCECOES_EXTENSO_EN.sub(" ", texto)
        m = _RE_EXTENSO_EN.search(limpo)
        return m.group(0).strip() if m else None
    limpo = _RE_EXCECOES_EXTENSO_PT.sub(" ", texto)
    m = _RE_EXTENSO_PT.search(limpo)
    return m.group(0).strip() if m else None


def detectar_repeticao_valor_titulo_p1(titulo: str, p1_txt: str) -> str | None:
    """Detecta se o 1º `<p>` repete literalmente valor monetário ou percentual já usado no título."""
    if not titulo or not p1_txt:
        return None
    tit_corpo = re.sub(r"\s+—\s+[^—#\n]+\s+#\d+\s*$", "", str(titulo)).strip()
    if not tit_corpo:
        return None

    def _norm_val(raw: str) -> str:
        return re.sub(r"\s+", " ", str(raw or "").strip()).lower()

    vals_tit = {_norm_val(m.group(0)): m.group(0).strip() for m in _RE_VALOR_MONETARIO_OU_PCT_SPOTIFY.finditer(tit_corpo)}
    if not vals_tit:
        return None
    for m_p1 in _RE_VALOR_MONETARIO_OU_PCT_SPOTIFY.finditer(str(p1_txt)):
        ch = _norm_val(m_p1.group(0))
        if ch in vals_tit:
            return vals_tit[ch]
    return None


def _validar_tags_html_permitidas(html_desc: str) -> list[str]:
    """Garante que o bloco HTML use exclusivamente `<p>...</p>` e `<a href="https://...">...</a>`."""
    erros: list[str] = []
    pilha_p = 0
    pilha_a = 0

    for m in _RE_QUALQUER_TAG_HTML.finditer(html_desc):
        fechamento = bool(m.group(1))
        nome_tag = m.group(2).lower()
        atributos = m.group(3) or ""
        if nome_tag == "p":
            if atributos.strip():
                erros.append("tag_<p>_com_atributos_proibidos")
            if fechamento:
                pilha_p -= 1
                if pilha_p < 0:
                    erros.append("fechamento_</p>_desbalanceado")
                    pilha_p = 0
            else:
                if pilha_p > 0:
                    erros.append("tag_<p>_aninhada")
                pilha_p += 1
        elif nome_tag == "a":
            if fechamento:
                pilha_a -= 1
                if pilha_a < 0:
                    erros.append("fechamento_</a>_desbalanceado")
                    pilha_a = 0
            else:
                if pilha_p == 0:
                    erros.append("link_<a>_fora_de_<p>")
                if not _RE_HREF_VALIDO.match(atributos):
                    erros.append("link_<a>_sem_href_http_valido")
                pilha_a += 1
        else:
            erros.append(f"tag_html_proibida:<{nome_tag}>")

    if pilha_p != 0:
        erros.append("tag_<p>_nao_fechada")
    if pilha_a != 0:
        erros.append("tag_<a>_nao_fechada")

    fora_de_p = re.sub(r"<p>[\s\S]*?</p>", "", html_desc, flags=re.I).strip()
    if fora_de_p:
        erros.append("texto_fora_de_<p>")

    qtd_p = len(_RE_PARAGRAFOS_HTML.findall(html_desc))
    if qtd_p < 1:
        erros.append("html_sem_paragrafo_<p>")

    return list(dict.fromkeys(erros))


def _extrair_numero_edicao(nome_arquivo_md: str = "", md_texto: str = "", numero_edicao: int | None = None) -> int | None:
    if numero_edicao is not None:
        try:
            return int(numero_edicao)
        except (TypeError, ValueError):
            pass
    for fonte in (nome_arquivo_md, (md_texto or "").splitlines()[0] if md_texto else ""):
        m = _RE_EDICAO_NUM.search(str(fonte or ""))
        if m:
            return int(m.group(1))
    return None


def validar_saida_spotify(
    resposta_bruta: str,
    *,
    programa: str = "",
    numero_edicao: int | None = None,
    idioma: str = "pt",
    max_chars_titulo: int = 95,
    max_chars_p1: int = 120,
    max_chars_p2: int = 300,
    permitir_repeticao_valor_p1: bool = False,
) -> dict[str, Any]:
    """Valida deterministicamente os 2 blocos (`text` + `html`) do copy do Spotify (v7.3.3-alpha)."""
    erros: list[str] = []
    titulo_raw, html_raw = extrair_blocos_spotify(resposta_bruta)

    if not titulo_raw:
        erros.append("bloco_text_ausente")
    if not html_raw:
        erros.append("bloco_html_ausente")
    if erros:
        return {"ok": False, "titulo": titulo_raw or "", "html": html_raw or "", "erros": erros}

    assert titulo_raw is not None and html_raw is not None
    eh_en = str(idioma or "pt").strip().lower().startswith("en") or "out of order dispatch" in str(programa or "").lower()

    linhas_tit = [ln.strip() for ln in titulo_raw.splitlines() if ln.strip()]
    if len(linhas_tit) != 1:
        erros.append("titulo_multilinha")
    titulo = " ".join(linhas_tit).strip()

    teto = max(20, int(max_chars_titulo or 95))
    if len(titulo) > teto:
        erros.append(f"titulo_acima_{teto}_chars({len(titulo)})")
    if _RE_QUALQUER_TAG_HTML.search(titulo) or "<" in titulo or ">" in titulo:
        erros.append("titulo_com_tag_html")

    # Sufixo obrigatório `— <Nome do Cast> #<N>`
    prog_limpo = str(programa or "").strip()
    if prog_limpo and numero_edicao is not None:
        sufixo_esperado = f" — {prog_limpo} #{int(numero_edicao)}"
        if not titulo.endswith(sufixo_esperado):
            erros.append(f"titulo_sem_sufixo_exato({sufixo_esperado.strip()})")
    elif prog_limpo:
        if not re.search(rf"\s+—\s+{re.escape(prog_limpo)}\s+#\d+\s*$", titulo):
            erros.append(f"titulo_sem_sufixo_programa({prog_limpo})")
    else:
        if not _RE_SUFIXO_TITULO_GENERICO.search(titulo):
            erros.append("titulo_sem_sufixo_programa_edicao")

    html_desc = html_raw.strip()
    erros.extend(_validar_tags_html_permitidas(html_desc))

    paragrafos_raw = _RE_PARAGRAFOS_HTML.findall(html_desc)
    if len(paragrafos_raw) != 3:
        erros.append(f"html_deve_ter_3_paragrafos({len(paragrafos_raw)})")

    p1_txt = _texto_interno_html(paragrafos_raw[0]) if len(paragrafos_raw) >= 1 else ""
    p2_txt = _texto_interno_html(paragrafos_raw[1]) if len(paragrafos_raw) >= 2 else ""
    p3_raw = paragrafos_raw[2].strip() if len(paragrafos_raw) >= 3 else ""
    p3_txt = _texto_interno_html(p3_raw)

    teto_p1 = max(40, int(max_chars_p1 or 120))
    if p1_txt and len(p1_txt) > teto_p1:
        erros.append(f"p1_acima_{teto_p1}_chars({len(p1_txt)})")

    teto_p2 = max(120, int(max_chars_p2 or 300))
    if p2_txt and len(p2_txt) > teto_p2:
        erros.append(f"p2_acima_{teto_p2}_chars({len(p2_txt)})")

    if not permitir_repeticao_valor_p1:
        val_rep = detectar_repeticao_valor_titulo_p1(titulo, p1_txt)
        if val_rep:
            erros.append(f"p1_repete_valor_titulo({val_rep})")

    # Proíbe números/ordinais por extenso evitáveis no título, P1 e P2.
    # Remove o sufixo `— <Programa> #<N>` antes de varrer o título para não acusar nomes de programa.
    tit_corpo = re.sub(r"\s+—\s+[^—#\n]+\s+#\d+\s*$", "", titulo).strip()
    for rotulo_campo, campo_txt in (("titulo", tit_corpo), ("p1", p1_txt), ("p2", p2_txt)):
        achado_ext = _detectar_extenso_evitavel(campo_txt, eh_en=eh_en)
        if achado_ext:
            erros.append(f"numero_ou_ordinal_por_extenso_{rotulo_campo}({achado_ext})")

    combinado = f"{titulo}\n{html_desc}"
    if _RE_CIFRAO_ESCAPADO.search(combinado):
        erros.append("cifrao_escapado_detectado")
    if eh_en and _RE_MOEDA_SOLTA_EN_CA.search(combinado):
        erros.append("moeda_sem_prefixo_us_ou_ca")
    if _RE_EMOJI.search(combinado):
        erros.append("emoji_detectado")
    if _RE_CITACAO_NOTEBOOKLM.search(combinado):
        erros.append("citacao_numerica_detectada")
    if (
        _RE_LISTA_LINHA.search(html_desc)
        or _RE_LISTA_DENTRO_P.search(html_desc)
        or "*" in html_desc
    ):
        erros.append("lista_ou_markdown_no_html")

    # Regras específicas do P3 em PT-BR (Spotify explícito, pedido de comentário, @centraldocaos.pod com verbo de ação,
    # pontuação final e zero abertura corporativa clonada).
    if not eh_en and len(paragrafos_raw) >= 3:
        if not re.search(r"\bspotify\b", p3_txt, re.I):
            erros.append("p3_sem_mencao_spotify")
        if not _RE_COMENTARIO_P3_PT.search(p3_txt):
            erros.append("p3_sem_pedido_comentario")
        m_ig = _RE_LINK_INSTAGRAM_P3.search(p3_raw)
        if not m_ig:
            erros.append("p3_sem_link_instagram_oficial")
        else:
            antes_ig = _texto_interno_html(p3_raw[: m_ig.start()])[-55:]
            depois_ig = _texto_interno_html(p3_raw[m_ig.end() :])[:35]
            # Recorta a última oração imediatamente anterior ao link (após ponto, vírgula ou conjunção) para exigir verbo de ação real.
            trecho_oracao_ig = re.split(r"[.!?;,]|\be\b", antes_ig, flags=re.I)[-1]
            if not (_RE_VERBO_ACAO_INSTAGRAM_PT.search(trecho_oracao_ig) or _RE_VERBO_ACAO_INSTAGRAM_PT.search(depois_ig)):
                erros.append("p3_instagram_sem_verbo_acao")
        if _RE_P3_CORPORATIVO_BANIDO_PT.search(p3_txt):
            erros.append("p3_abertura_corporativa_banida")
        if p3_txt and not re.search(r"[.!?]$", p3_txt.strip()):
            erros.append("p3_sem_pontuacao_final")

    erros_unicos = list(dict.fromkeys(erros))
    return {
        "ok": len(erros_unicos) == 0,
        "titulo": titulo,
        "html": html_desc,
        "erros": erros_unicos,
    }


def formatar_arquivo_spotify(titulo: str, html_desc: str) -> str:
    """Formata o `.spotify.txt` limpo (sem cercas nem cabeçalhos), com linha em branco entre título e cada `<p>`."""
    paragrafos = [f"<p>{m.group(1).strip()}</p>" for m in _RE_PARAGRAFOS_HTML.finditer(html_desc or "")]
    corpo_html = "\n\n".join(paragrafos) if paragrafos else html_desc.strip()
    return f"{titulo.strip()}\n\n{corpo_html}\n"


def _montar_instrucao_retry_spotify(
    erros: list[str],
    resposta_anterior: str,
    *,
    programa: str = "",
    numero_edicao: int | None = None,
    eh_en: bool = False,
    max_chars_titulo: int = 95,
    max_chars_p1: int = 120,
    max_chars_p2: int = 300,
) -> str:
    resumo_erros = ", ".join(erros)
    amostra = str(resposta_anterior or "").strip()[:1200]
    suf_txt = (
        f" — {programa} #{numero_edicao}"
        if (programa and numero_edicao is not None)
        else " — <Programa> #<N>"
    )
    bloco_excesso_p1 = ""
    bloco_excesso_p2 = ""
    bloco_rep_valor = ""
    for err_item in (erros or ()):
        s_err = str(err_item)
        m_p1 = re.match(r"^p1_acima_(\d+)_chars\((\d+)\)$", s_err)
        if m_p1 and not bloco_excesso_p1:
            teto_e, atual_e = int(m_p1.group(1)), int(m_p1.group(2))
            exc_e = max(1, atual_e - teto_e)
            if eh_en:
                bloco_excesso_p1 = (
                    f"- CRITICAL P1 LENGTH: your previous `<p>` 1 had {atual_e} chars "
                    f"(exceeded max {teto_e} by {exc_e} char(s)). Trim at least {exc_e + 5} chars cleanly.\n"
                )
            else:
                bloco_excesso_p1 = (
                    f"- ATENÇÃO CRÍTICA NO 1º `<p>`: seu 1º `<p>` teve {atual_e} caracteres "
                    f"(excedeu o limite de {teto_e} em EXATOS {exc_e} caractere(s)). "
                    f"Encurte a frase em pelo menos {exc_e + 5} caracteres sem cortar palavras no meio.\n"
                )
        m_p2 = re.match(r"^p2_acima_(\d+)_chars\((\d+)\)$", s_err)
        if m_p2 and not bloco_excesso_p2:
            teto_e2, atual_e2 = int(m_p2.group(1)), int(m_p2.group(2))
            exc_e2 = max(1, atual_e2 - teto_e2)
            if eh_en:
                bloco_excesso_p2 = (
                    f"- CRITICAL P2 LENGTH: your previous `<p>` 2 had {atual_e2} chars "
                    f"(exceeded max {teto_e2} by {exc_e2} char(s)). Pick only 2–3 secondary stories in short direct sentences.\n"
                )
            else:
                bloco_excesso_p2 = (
                    f"- ATENÇÃO CRÍTICA NO 2º `<p>`: seu 2º `<p>` teve {atual_e2} caracteres "
                    f"(excedeu o limite de {teto_e2} em EXATOS {exc_e2} caractere(s)). "
                    "Use no máximo 2–3 pautas secundárias em frases curtas e diretas (sem 'enquanto... mas...').\n"
                )
        m_rep = re.match(r"^p1_repete_valor_titulo\((.+)\)$", s_err)
        if m_rep and not bloco_rep_valor:
            val_r = m_rep.group(1)
            if eh_en:
                bloco_rep_valor = (
                    f"- DO NOT repeat `{val_r}` from the title inside `<p>` 1 — deliver a fresh angle or consequence instead.\n"
                )
            else:
                bloco_rep_valor = (
                    f"- NÃO repita o valor `{val_r}` do título no 1º `<p>` — entregue um ângulo ou consequência nova.\n"
                )
    tem_erro_bloco = any(str(e) in ("bloco_text_ausente", "bloco_html_ausente") for e in (erros or ()))
    if eh_en:
        esqueleto_en = (
            "```text\n<Title>\n\n<p>...</p>\n\n<p>...</p>\n\n<p>...</p>\n```\n"
            if tem_erro_bloco
            else ""
        )
        return (
            "\n\n<mandatory_correction>\n"
            f"Your previous draft FAILED deterministic validation for these exact reasons: {resumo_erros}.\n"
            "Fix EVERY issue below using ONLY real facts from the source:\n"
            f"- Put ALL content inside 1 SINGLE `text` fenced block: line 1 is a single-story title (<= {int(max_chars_titulo)} chars ending EXACTLY with `{suf_txt}`, zero HTML), followed by a blank line and 3 `<p>...</p>` paragraphs separated by blank lines.\n"
            f"{esqueleto_en}"
            f"- `<p>` 1 inner text MUST be <= {int(max_chars_p1)} chars; `<p>` 2 MUST be <= {int(max_chars_p2)} chars (max 2–3 short stories).\n"
            f"{bloco_excesso_p1}{bloco_excesso_p2}{bloco_rep_valor}"
            "- Write ALL numbers/ordinals in digits in Title, P1, and P2 (`5 years`, `10th`, `1 death` — NEVER `five years`, `tenth`, `one death`).\n"
            "- ALWAYS prefix dollars explicitly (`CA$` or `US$` — NEVER bare `$`) and NEVER escape `$` (`\\$`).\n"
            f"Previous attempt:\n{amostra}\n"
            "</mandatory_correction>"
        )
    esqueleto_pt = (
        "```text\n<Título>\n\n<p>...</p>\n\n<p>...</p>\n\n<p>...</p>\n```\n"
        if tem_erro_bloco
        else ""
    )
    bloco_exemplos_p3 = ""
    if any(str(e).startswith("p3_") for e in (erros or ())):
        bloco_exemplos_p3 = (
            "- Exemplos VÁLIDOS de 3º `<p>` (use esse tom seco/falado, NUNCA 'Deixe suas 5 estrelas' / 'Deixe seu comentário'):\n"
            '  1) <p>Manda 5 estrelas no Spotify, comenta o que achou e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
            '  2) <p>Solta 5 estrelas no Spotify, puxa papo nos comentários e segue a firma no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
            '  3) <p>Crava 5 estrelas no Spotify, manda seu palpite nos comentários e acompanha tudo no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        )
    return (
        "\n\n<correcao_obrigatoria>\n"
        f"Sua tentativa anterior REPROVOU na validação determinística pelos motivos exatos: {resumo_erros}.\n"
        "Corrija TODOS os pontos abaixo mantendo 100% dos fatos reais da fonte:\n"
        f"- Coloque TUDO dentro de 1 ÚNICO bloco cercado `text`: linha 1 com o título de 1 só pauta (<= {int(max_chars_titulo)} chars terminando EXATAMENTE com `{suf_txt}`, sem HTML), seguido de linha em branco e exatamente 3 `<p>...</p>` separados por linha em branco.\n"
        f"{esqueleto_pt}"
        f"- O texto interno do 1º `<p>` DEVE ter no máximo {int(max_chars_p1)} caracteres (ângulo novo, sem repetir cifra do título); o 2º `<p>` DEVE ter no máximo {int(max_chars_p2)} caracteres (máx. 2–3 pautas curtas).\n"
        f"{bloco_excesso_p1}{bloco_excesso_p2}{bloco_rep_valor}"
        "- Use SEMPRE algarismos no título, P1 e P2 (`1 morte`, `10º`, `3º`, `2 dígitos`, `5 anos` — PROIBIDO extenso/ordinais como `uma morte`, `décimo`, `terceiro`, `cinco anos`).\n"
        "- No 3º `<p>`, cite explicitamente `Spotify`, peça comentário (`comenta`/`comentários`), use verbo de ação claro antes do link (`siga`, `cola em`, `acompanhe`) seguido de `<a href=\"https://www.instagram.com/centraldocaos.pod/\">@centraldocaos.pod</a>`, termine com ponto final e NUNCA use abertura clonada `Deixe suas 5 estrelas` / `Deixe seu comentário`.\n"
        f"{bloco_exemplos_p3}"
        "- ZERO cifrão escapado (`\\$`), ZERO emojis, ZERO listas e ZERO citações (`[1]`, `(1)`).\n"
        f"Tentativa anterior:\n{amostra}\n"
        "</correcao_obrigatoria>"
    )


def gerar_e_salvar_copy_spotify(
    md_texto: str,
    *,
    programa: str,
    nome_arquivo_md: str,
    pasta_saida: Path | str,
    idioma: str = "pt",
    numero_edicao: int | None = None,
    gerenciador_gemini: Any = None,
    chamador_llm: Any = None,
    base_dir: Path | str | None = None,
    sufixo: str | None = None,
    max_retries: int | None = None,
    max_chars_titulo: int | None = None,
    max_chars_p1: int | None = None,
    max_chars_p2: int | None = None,
    modelos: list[str] | None = None,
    timeout_s: int | None = None,
) -> dict[str, Any]:
    """Gera, valida (com até 1 retry corretivo) e grava o copy do Spotify de forma 100% fail-open."""
    resultado: dict[str, Any] = {
        "sucesso": False,
        "caminho": "",
        "titulo": "",
        "html": "",
        "modelo": "",
        "tentativas": 0,
        "erros": [],
        "fallback_p3_aplicado": False,
    }
    if not (md_texto or "").strip():
        return resultado

    tem_chamador = callable(chamador_llm)
    tem_gemini = gerenciador_gemini is not None and hasattr(gerenciador_gemini, "gerar_texto_leve")
    if not tem_chamador and not tem_gemini:
        return resultado

    try:
        eh_en = str(idioma or "pt").strip().lower().startswith("en") or "out of order dispatch" in str(programa or "").lower()
        idioma_ef = "en" if eh_en else "pt"
        ed_num = _extrair_numero_edicao(nome_arquivo_md=nome_arquivo_md, md_texto=md_texto, numero_edicao=numero_edicao)
        prompt_base = carregar_prompt_spotify(idioma=idioma_ef, base_dir=base_dir)
        md_limpo = desescapar_cifroes_markdown_entrada(md_texto)

        teto_tit = int(
            max_chars_titulo
            if max_chars_titulo is not None
            else (
                getattr(config, "SPOTIFY_COPY_MAX_TITULO_EN", 95)
                if eh_en
                else getattr(config, "SPOTIFY_COPY_MAX_TITULO_PT", 95)
            )
        )
        teto_p1 = int(
            max_chars_p1
            if max_chars_p1 is not None
            else getattr(config, "SPOTIFY_COPY_MAX_CHARS_P1", 120)
        )
        teto_p2 = int(
            max_chars_p2
            if max_chars_p2 is not None
            else getattr(config, "SPOTIFY_COPY_MAX_CHARS_P2", 300)
        )
        retries = int(
            getattr(config, "SPOTIFY_COPY_MAX_RETRIES", 1)
            if max_retries is None
            else max(0, int(max_retries))
        )
        lista_modelos = list(
            modelos
            if modelos is not None
            else (
                getattr(config, "SPOTIFY_COPY_MODELOS", None)
                or ["gemini-3-flash-preview", "gemini-helium", "gemini-3.5-flash-lite"]
            )
        )
        timeout_ef = int(
            timeout_s
            if timeout_s is not None
            else getattr(config, "SPOTIFY_COPY_TIMEOUT", 25)
        )
        temp_ef = float(getattr(config, "SPOTIFY_COPY_TEMPERATURE", 0.3))

        prompt_atual = prompt_base
        ultima_resp = ""
        ultima_val: dict[str, Any] = {}
        ultimos_erros: list[str] = []

        def _gravar_copy_validado(titulo_ok: str, html_ok: str, modelo_lbl: str, fallback_p3: bool = False) -> dict[str, Any]:
            sufixo_ef = (sufixo if sufixo is not None else getattr(config, "SPOTIFY_SAIDA_SUFIXO", ".spotify.txt")) or ".spotify.txt"
            pasta_p = Path(pasta_saida)
            pasta_p.mkdir(parents=True, exist_ok=True)
            stem_ed = Path(str(nome_arquivo_md or programa)).stem
            arq_destino = pasta_p / f"{stem_ed}{sufixo_ef}"
            conteudo_arq = formatar_arquivo_spotify(titulo_ok, html_ok)
            arq_destino.write_text(conteudo_arq, encoding="utf-8")

            resultado.update(
                sucesso=True,
                caminho=str(arq_destino),
                titulo=titulo_ok,
                html=html_ok,
                erros=[],
                fallback_p3_aplicado=fallback_p3,
            )
            tag_fb = " · fallback P3" if fallback_p3 else ""
            log_detalhe.info(
                f"[green]🎧 Copy Spotify salvo ({escape(modelo_lbl or 'gemini')}{tag_fb}):[/green] "
                f"[bold]{escape(str(arq_destino))}[/bold]"
            )
            return resultado

        for tentativa in range(retries + 1):
            resultado["tentativas"] = tentativa + 1
            modelo_usado = ""
            if tem_chamador:
                bruto = chamador_llm(md_limpo, prompt_atual)
                if isinstance(bruto, tuple):
                    resp_txt = str(bruto[0] or "")
                    modelo_usado = str(bruto[1] or "mock")
                else:
                    resp_txt = str(bruto or "")
                    modelo_usado = "mock"
            else:
                resp_txt, modelo_usado = gerenciador_gemini.gerar_texto_leve(
                    md_limpo,
                    prompt_atual,
                    modelos=lista_modelos,
                    temperature=temp_ef,
                    timeout_override=timeout_ef,
                    rotulo_log=f"Copy Spotify ({programa})",
                )

            if modelo_usado:
                resultado["modelo"] = modelo_usado
            ultima_resp = resp_txt

            if not resp_txt.strip():
                ultimos_erros = ["resposta_vazia_llm"]
                break

            val = validar_saida_spotify(
                resp_txt,
                programa=programa,
                numero_edicao=ed_num,
                idioma=idioma_ef,
                max_chars_titulo=teto_tit,
                max_chars_p1=teto_p1,
                max_chars_p2=teto_p2,
            )
            ultima_val = val
            if val["ok"]:
                return _gravar_copy_validado(val["titulo"], val["html"], modelo_usado or resultado["modelo"])

            ultimos_erros = list(val["erros"])
            if tentativa < retries:
                log_detalhe.info(
                    f"[yellow]  ↻ Copy Spotify de '{escape(programa)}' reprovou na validação "
                    f"({escape(', '.join(ultimos_erros))}); executando 1 retry corretivo...[/yellow]"
                )
                prompt_atual = prompt_base + _montar_instrucao_retry_spotify(
                    ultimos_erros,
                    ultima_resp,
                    programa=programa,
                    numero_edicao=ed_num,
                    eh_en=eh_en,
                    max_chars_titulo=teto_tit,
                    max_chars_p1=teto_p1,
                    max_chars_p2=teto_p2,
                )

        # Fallback cirúrgico pós-retry (BL-009 + P2 + P3):
        # - Tolerância dura até `max_chars_p1_tolerancia_pos_retry` (135) no P1 e `max_chars_p2_tolerancia_pos_retry` (330) no P2;
        # - Tolera repetição literal de valor do título no P1 pós-retry com WARNING em vez de perder copy válido;
        # - Em PT-BR, se `p3_*` falhou isolado (ou junto às tolerâncias acima), troca apenas o `<p>` 3.
        teto_p1_tol = int(
            getattr(config, "SPOTIFY_COPY_MAX_CHARS_P1_TOLERANCIA", max(teto_p1, 135))
        )
        teto_p2_tol = int(
            getattr(config, "SPOTIFY_COPY_MAX_CHARS_P2_TOLERANCIA", max(teto_p2, 330))
        )
        somente_toleraveis = bool(ultimos_erros) and all(
            str(e).startswith(("p1_acima_", "p2_acima_", "p1_repete_valor_titulo("))
            or (not eh_en and str(e).startswith("p3_"))
            for e in ultimos_erros
        )
        if somente_toleraveis and ultima_val.get("titulo") and ultima_val.get("html"):
            html_candidato = str(ultima_val["html"])
            teve_p3 = any(str(e).startswith("p3_") for e in ultimos_erros)
            teve_p1 = any(str(e).startswith("p1_acima_") for e in ultimos_erros)
            teve_p2 = any(str(e).startswith("p2_acima_") for e in ultimos_erros)
            teve_rep = any(str(e).startswith("p1_repete_valor_titulo(") for e in ultimos_erros)
            if not eh_en and teve_p3:
                cta_fb = _selecionar_fallback_p3_pt(programa=programa, numero_edicao=ed_num)
                html_trocado = _substituir_p3_html(html_candidato, cta_fb)
                if html_trocado:
                    html_candidato = html_trocado
            teto_eval_p1 = teto_p1_tol if teve_p1 else teto_p1
            teto_eval_p2 = teto_p2_tol if teve_p2 else teto_p2
            resp_fb = f"```text\n{formatar_arquivo_spotify(ultima_val['titulo'], html_candidato).strip()}\n```"
            val_fb = validar_saida_spotify(
                resp_fb,
                programa=programa,
                numero_edicao=ed_num,
                idioma=idioma_ef,
                max_chars_titulo=teto_tit,
                max_chars_p1=teto_eval_p1,
                max_chars_p2=teto_eval_p2,
                permitir_repeticao_valor_p1=teve_rep,
            )
            if val_fb["ok"]:
                if teve_p1:
                    m_p1_err = next((re.match(r"^p1_acima_\d+_chars\((\d+)\)$", str(e)) for e in ultimos_erros if str(e).startswith("p1_acima_")), None)
                    tam_p1_txt = m_p1_err.group(1) if m_p1_err else "?"
                    logger.warning(
                        f"[yellow]⚠ Copy Spotify de '{escape(programa)}': P1 aceito por tolerância pós-retry "
                        f"({tam_p1_txt}/{teto_p1} chars; teto tolerância={teto_p1_tol}).[/yellow]"
                    )
                if teve_p2:
                    m_p2_err = next((re.match(r"^p2_acima_\d+_chars\((\d+)\)$", str(e)) for e in ultimos_erros if str(e).startswith("p2_acima_")), None)
                    tam_p2_txt = m_p2_err.group(1) if m_p2_err else "?"
                    logger.warning(
                        f"[yellow]⚠ Copy Spotify de '{escape(programa)}': P2 aceito por tolerância pós-retry "
                        f"({tam_p2_txt}/{teto_p2} chars; teto tolerância={teto_p2_tol}).[/yellow]"
                    )
                if teve_rep:
                    logger.warning(
                        f"[yellow]⚠ Copy Spotify de '{escape(programa)}': P1 manteve valor do título pós-retry.[/yellow]"
                    )
                if teve_p3:
                    logger.info(
                        f"[cyan]↻ Copy Spotify de '{escape(programa)}': fallback determinístico aplicado apenas no P3 "
                        f"(erros originais: {escape(', '.join(ultimos_erros))}).[/cyan]"
                    )
                return _gravar_copy_validado(
                    val_fb["titulo"],
                    val_fb["html"],
                    resultado["modelo"],
                    fallback_p3=teve_p3,
                )

        resultado["erros"] = ultimos_erros
        logger.warning(
            f"[yellow]⚠ Copy Spotify ignorado para '{escape(programa)}' após {resultado['tentativas']} tentativa(s) "
            f"(motivos: {escape(', '.join(ultimos_erros) or 'falha na chamada LLM')}) — extração do .md preservada.[/yellow]"
        )
        return resultado
    except Exception as exc:
        resultado["erros"] = [str(exc)]
        logger.warning(
            f"[yellow]⚠ Falha não-bloqueante ao gerar copy do Spotify para '{escape(programa)}' "
            f"({escape(str(exc)[:140])}) — extração do .md preservada.[/yellow]"
        )
        return resultado
