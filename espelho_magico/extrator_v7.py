# -*- coding: utf-8 -*-
"""Extrator estruturado JSON via Gemini `response_schema` (v7.0-alpha).

Substitui a geração de Markdown livre por saída JSON estritamente tipada e
validada via Pydantic v2, com schema OpenAPI inline livre de `$defs`, `$ref`,
`anyOf` ou `additionalProperties` para evitar erros HTTP 400 no SDK `google-genai`.
Em qualquer erro de API, JSON malformado ou falha de validação, retorna `(None, meta)`
para que o pipeline acione fallback transparente ao fluxo legado `v6.x`.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from typing import Any

from pydantic import BaseModel, Field, field_validator

from . import config
from .log import escape, logger

_RE_CERCA_JSON = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.S | re.I)

# Chaves proibidas pela API Gemini Developer em `response_schema` (evita HTTP 400).
_CHAVES_PROIBIDAS_SCHEMA_GEMINI = frozenset({
    "$defs",
    "$ref",
    "$schema",
    "$id",
    "anyOf",
    "oneOf",
    "allOf",
    "additionalProperties",
})


def _limpar_lista_strings(valores: Any, limite: int | None = None) -> list[str]:
    if not isinstance(valores, list):
        return []
    limpos = [re.sub(r"\s+", " ", str(v or "")).strip() for v in valores]
    limpos = [v for v in limpos if v]
    if limite is not None and limite > 0:
        return limpos[:limite]
    return limpos


class SubsecaoV7(BaseModel):
    """Subseção `###` estritamente subordinada à matéria `##` pai."""

    titulo: str = Field(..., min_length=1)
    paragrafos: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)

    @field_validator("titulo", mode="before")
    @classmethod
    def _v_titulo(cls, v: Any) -> str:
        return re.sub(r"\s+", " ", str(v or "")).strip().rstrip("?.!:")

    @field_validator("paragrafos", mode="before")
    @classmethod
    def _v_paragrafos(cls, v: Any) -> list[str]:
        return _limpar_lista_strings(v)

    @field_validator("bullets", mode="before")
    @classmethod
    def _v_bullets(cls, v: Any) -> list[str]:
        teto = max(2, int(getattr(config, "EXTRACAO_V7_MAX_BULLETS_BLOCO", 6)))
        return _limpar_lista_strings(v, limite=teto)


class MateriaV7(BaseModel):
    """Matéria principal (`##`) com aninhamento explícito de subseções (`###`)."""

    titulo: str = Field(..., min_length=1)
    contexto_anterior: str | None = None
    paragrafos: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)
    subsecoes: list[SubsecaoV7] = Field(default_factory=list)

    @field_validator("titulo", mode="before")
    @classmethod
    def _v_titulo(cls, v: Any) -> str:
        return re.sub(r"\s+", " ", str(v or "")).strip().rstrip("?.!:")

    @field_validator("contexto_anterior", mode="before")
    @classmethod
    def _v_contexto(cls, v: Any) -> str | None:
        s = re.sub(r"\s+", " ", str(v or "")).strip()
        return s or None

    @field_validator("paragrafos", mode="before")
    @classmethod
    def _v_paragrafos(cls, v: Any) -> list[str]:
        return _limpar_lista_strings(v)

    @field_validator("bullets", mode="before")
    @classmethod
    def _v_bullets(cls, v: Any) -> list[str]:
        teto = max(2, int(getattr(config, "EXTRACAO_V7_MAX_BULLETS_BLOCO", 6)))
        return _limpar_lista_strings(v, limite=teto)


class ItemGiroV7(BaseModel):
    """Nota atômica do `## Giro Rápido`, exigindo rótulo e texto concreto."""

    categoria: str | None = None
    rotulo: str = Field(..., min_length=1)
    texto: str = Field(..., min_length=1)

    @field_validator("categoria", mode="before")
    @classmethod
    def _v_cat(cls, v: Any) -> str | None:
        s = re.sub(r"\s+", " ", str(v or "")).strip()
        return s or None

    @field_validator("rotulo", mode="before")
    @classmethod
    def _v_rotulo(cls, v: Any) -> str:
        s = re.sub(r"\s+", " ", str(v or "")).strip()
        s = s.strip("*_ ").rstrip(": ").strip()
        return s

    @field_validator("texto", mode="before")
    @classmethod
    def _v_texto(cls, v: Any) -> str:
        return re.sub(r"\s+", " ", str(v or "")).strip()


class BlocoAgendaV7(BaseModel):
    """Sub-bloco da `## Agenda Esportiva` com dia explícito obrigatório."""

    dia_label: str = Field(..., min_length=1)
    itens: list[str] = Field(default_factory=list)

    @field_validator("dia_label", mode="before")
    @classmethod
    def _v_dia(cls, v: Any) -> str:
        return re.sub(r"\s+", " ", str(v or "")).strip()

    @field_validator("itens", mode="before")
    @classmethod
    def _v_itens(cls, v: Any) -> list[str]:
        return _limpar_lista_strings(v)


class ItemCotacaoV7(BaseModel):
    """Linha atômica de cotação ou destaque de mercado (`- **Ativo:** detalhe`)."""

    ativo: str = Field(..., min_length=1)
    detalhe: str = Field(..., min_length=1)

    @field_validator("ativo", mode="before")
    @classmethod
    def _v_ativo(cls, v: Any) -> str:
        s = re.sub(r"^\s*[-*•]\s+", "", str(v or ""))
        s = re.sub(r"\s+", " ", s).strip().strip("*_ ").rstrip(": ").strip()
        return s

    @field_validator("detalhe", mode="before")
    @classmethod
    def _v_detalhe(cls, v: Any) -> str:
        return re.sub(r"\s+", " ", str(v or "")).strip()


class FechamentoMercadoV7(BaseModel):
    """Bloco estruturado opcional de `Fechamento de Mercado` / `Markets` (BL-012, BL-022)."""

    indices: list[ItemCotacaoV7] = Field(default_factory=list)
    cambio_e_cripto: list[ItemCotacaoV7] = Field(default_factory=list)
    commodities: list[ItemCotacaoV7] = Field(default_factory=list)
    em_alta: list[ItemCotacaoV7] = Field(default_factory=list)
    em_baixa: list[ItemCotacaoV7] = Field(default_factory=list)
    destaques_internacionais: list[ItemCotacaoV7] = Field(default_factory=list)

    def todas_listas(self) -> tuple[tuple[str, list[ItemCotacaoV7]], ...]:
        return (
            ("indices", self.indices),
            ("cambio_e_cripto", self.cambio_e_cripto),
            ("commodities", self.commodities),
            ("em_alta", self.em_alta),
            ("em_baixa", self.em_baixa),
            ("destaques_internacionais", self.destaques_internacionais),
        )

    def total_itens(self) -> int:
        return sum(len(lst) for _, lst in self.todas_listas())

    def tem_dados(self) -> bool:
        return self.total_itens() > 0


class QuizV7(BaseModel):
    """Bloco opcional de quiz factual ou `Fake Headline Detector` (até 10 itens)."""

    titulo: str | None = None
    pergunta: str = Field(..., min_length=1)
    opcoes: list[str] = Field(default_factory=list)
    resposta: str | None = None
    explicacao: str | None = None
    numerado: bool = False

    @field_validator("titulo", "resposta", "explicacao", mode="before")
    @classmethod
    def _v_opt(cls, v: Any) -> str | None:
        s = re.sub(r"\s+", " ", str(v or "")).strip()
        return s or None

    @field_validator("pergunta", mode="before")
    @classmethod
    def _v_perg(cls, v: Any) -> str:
        return re.sub(r"\s+", " ", str(v or "")).strip()

    @field_validator("opcoes", mode="before")
    @classmethod
    def _v_opcoes(cls, v: Any) -> list[str]:
        teto = max(4, int(getattr(config, "EXTRACAO_V7_MAX_OPCOES_QUIZ", 10)))
        return _limpar_lista_strings(v, limite=teto)


class EdicaoEstruturadaV7(BaseModel):
    """Documento estruturado retornado pelo Gemini na extração `v7.4.0`."""

    data_cabecalho: str = ""
    materias: list[MateriaV7] = Field(default_factory=list)
    giro_rapido: list[ItemGiroV7] = Field(default_factory=list)
    mercado: FechamentoMercadoV7 | None = None
    agenda: list[BlocoAgendaV7] = Field(default_factory=list)
    quiz: QuizV7 | None = None

    @field_validator("data_cabecalho", mode="before")
    @classmethod
    def _v_data(cls, v: Any) -> str:
        return re.sub(r"\s+", " ", str(v or "")).strip().lstrip("# ").strip()


def obter_categorias_giro_programa(programa: str) -> list[str]:
    """Obtém a lista ordenada de categorias válidas de Giro para o programa a partir de `config.json`."""
    mapa_sub = getattr(config, "CONSOLIDACAO_GIRO_SUBCATEGORIAS_POR_PROGRAMA", None) or {}
    mapa_neutros = getattr(config, "CONSOLIDACAO_GIRO_SUBTITULOS_NEUTROS_POR_PROGRAMA", None) or {}
    cats: list[str] = []
    sub_prog = mapa_sub.get(programa)
    if isinstance(sub_prog, dict):
        cats.extend(str(k).strip() for k in sub_prog.keys() if str(k).strip())
    neutros = mapa_neutros.get(programa)
    if isinstance(neutros, list) and neutros:
        # Inclui apenas o primeiro rótulo neutro principal para manter o enum compacto e legível.
        primeiro = str(neutros[0]).strip()
        if primeiro and primeiro not in cats:
            cats.append(primeiro)
    if not cats:
        padrao = mapa_neutros.get("padrao_pt") or ["Destaques do Giro"]
        cats = [str(padrao[0]).strip()]
    return list(dict.fromkeys(cats))


def _schema_lista_cotacao(desc: str) -> dict[str, Any]:
    return {
        "type": "ARRAY",
        "description": desc,
        "items": {
            "type": "OBJECT",
            "properties": {
                "ativo": {"type": "STRING", "description": "Short asset/index/currency/ticker name (no markdown)."},
                "detalhe": {"type": "STRING", "description": "Closing level, % move, and brief reason if stated."},
            },
            "required": ["ativo", "detalhe"],
        },
    }


def construir_response_schema_gemini(
    categorias_giro: list[str] | None = None,
    *,
    incluir_agenda: bool = False,
    incluir_quiz: bool = False,
    incluir_mercado: bool = False,
    titulo_agenda: str = "Agenda",
    idioma: str = "pt",
) -> dict[str, Any]:
    """Constrói `response_schema` OpenAPI inline 100% compatível com `google-genai`.

    Omite `agenda`, `quiz` e `mercado` quando o programa não prevê esses quadros na configuração.
    Não usa `$defs`, `$ref`, `anyOf`/`oneOf` nem `additionalProperties` (evita HTTP 400).
    """
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    cat_prop: dict[str, Any] = {
        "type": "STRING",
        "nullable": True,
        "description": "Allowed thematic category for the show." if eh_en else "Categoria temática permitida para o programa.",
    }
    cats_limpas = [str(c).strip() for c in (categorias_giro or []) if str(c).strip()]
    if cats_limpas:
        cat_prop["enum"] = list(dict.fromkeys(cats_limpas))

    subsecao_schema: dict[str, Any] = {
        "type": "OBJECT",
        "properties": {
            "titulo": {
                "type": "STRING",
                "description": (
                    "Subheading strictly subordinate to the parent story (no #, no trailing punctuation)."
                    if eh_en
                    else "Subtítulo factual direto (sem # e sem pontuação final)."
                ),
            },
            "paragrafos": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": (
                    "Complete journalistic paragraphs in 3rd-person Canadian English."
                    if eh_en
                    else "Parágrafos jornalísticos completos em 3ª pessoa."
                ),
            },
            "bullets": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": (
                    "Optional short list ONLY for distinct items not repeated in paragraphs (max 6)."
                    if eh_en
                    else "Lista curta opcional APENAS para itens não repetidos nos parágrafos (máx. 6)."
                ),
            },
        },
        "required": ["titulo", "paragrafos"],
    }

    materia_schema: dict[str, Any] = {
        "type": "OBJECT",
        "properties": {
            "titulo": {
                "type": "STRING",
                "description": (
                    "Factual headline in Canadian English (no #, no trailing punctuation)."
                    if eh_en
                    else "Manchete factual descritiva em PT-BR (sem # e sem pontuação final)."
                ),
            },
            "contexto_anterior": {
                "type": "STRING",
                "nullable": True,
                "description": (
                    "Optional: brief tie to a previous edition ONLY if explicitly stated in the source."
                    if eh_en
                    else "Opcional: conexão breve com edição anterior apenas se citada na entrada."
                ),
            },
            "paragrafos": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": (
                    "Complete paragraphs preserving 100% of facts, qualifiers, and explicit CA$/US$ amounts."
                    if eh_en
                    else "Parágrafos completos da matéria principal, preservando 100% dos fatos e números."
                ),
            },
            "bullets": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": (
                    "Leave empty (`[]`) in standard prose; use only for distinct list items not repeated above."
                    if eh_en
                    else "Deixe vazio (`[]`) na prosa comum; use só para elencar itens distintos que NÃO repitam os parágrafos."
                ),
            },
            "subsecoes": {
                "type": "ARRAY",
                "items": subsecao_schema,
                "description": (
                    "Subtopics strictly subordinate to THIS story (never put an unrelated topic or `Runner-up:` here)."
                    if eh_en
                    else "Subtópicos estritamente subordinados a ESTA matéria (nunca pauta independente)."
                ),
            },
        },
        "required": ["titulo", "paragrafos"],
    }

    giro_item_schema: dict[str, Any] = {
        "type": "OBJECT",
        "properties": {
            "categoria": cat_prop,
            "rotulo": {
                "type": "STRING",
                "description": (
                    "Short subject label (company, person, country, or topic)."
                    if eh_en
                    else "Sujeito curto (empresa, obra, jogo, clube ou pessoa)."
                ),
            },
            "texto": {
                "type": "STRING",
                "description": (
                    "1–2 complete sentences with concrete news fact/number (drop teasers/listicles)."
                    if eh_en
                    else "Resumo factual de 1–2 frases com fato ou número concreto."
                ),
            },
        },
        "required": ["rotulo", "texto"],
    }

    props: dict[str, Any] = {
        "data_cabecalho": {
            "type": "STRING",
            "description": (
                "Edition date in English (e.g., 'January 2, 2027')."
                if eh_en
                else "Data por extenso da edição (ex.: '2 de janeiro de 2027')."
            ),
        },
        "materias": {
            "type": "ARRAY",
            "items": materia_schema,
            "description": (
                "Independent lead/main stories (including any `Runner-up:` feature as its own item)."
                if eh_en
                else "Matérias principais independentes ([PRIORIDADE: DESTAQUE] ou pautas centrais)."
            ),
        },
        "giro_rapido": {
            "type": "ARRAY",
            "items": giro_item_schema,
            "description": (
                "Atomic Quick Picks with concrete facts, never repeating stories above."
                if eh_en
                else "Notas rápidas atômicas ([PRIORIDADE: GIRO RÁPIDO]), sem repetir matérias acima."
            ),
        },
    }

    if incluir_mercado:
        props["mercado"] = {
            "type": "OBJECT",
            "nullable": True,
            "description": (
                "Structured Markets closing block (null if no market quotes appear in the source)."
                if eh_en
                else "Bloco estruturado de Fechamento de Mercado (null se não houver cotações na fonte)."
            ),
            "properties": {
                "indices": _schema_lista_cotacao("Stock indices (e.g., Ibovespa, S&P 500, Nasdaq, TSX)."),
                "cambio_e_cripto": _schema_lista_cotacao("Currencies and crypto (e.g., Dólar, Euro, CAD, Bitcoin)."),
                "commodities": _schema_lista_cotacao("Commodities (e.g., Brent, WTI, Gold, Iron ore)."),
                "em_alta": _schema_lista_cotacao("Top gainers / Em alta (merge price + reason, no duplicates)."),
                "em_baixa": _schema_lista_cotacao("Top losers / Em baixa (merge price + reason, no duplicates)."),
                "destaques_internacionais": _schema_lista_cotacao("Global/regional market movers (Por aqui / Lá fora)."),
            },
        }

    if incluir_agenda:
        agenda_item_schema: dict[str, Any] = {
            "type": "OBJECT",
            "properties": {
                "dia_label": {"type": "STRING", "description": "Dia explícito (ex.: 'Sexta-feira (25/12) — Noite')."},
                "itens": {"type": "ARRAY", "items": {"type": "STRING"}},
            },
            "required": ["dia_label", "itens"],
        }
        props["agenda"] = {
            "type": "ARRAY",
            "items": agenda_item_schema,
            "description": f"Bloco de '{titulo_agenda}' presente na fonte, com dia explícito por sub-bloco.",
        }

    if incluir_quiz:
        props["quiz"] = {
            "type": "OBJECT",
            "nullable": True,
            "description": (
                "ONLY factual quiz / Fake Headline Detector with explicit answer in the source (null otherwise)."
                if eh_en
                else "SOMENTE quiz factual com pergunta e resposta oficial explícita na fonte (null caso contrário)."
            ),
            "properties": {
                "titulo": {"type": "STRING", "nullable": True},
                "pergunta": {"type": "STRING"},
                "opcoes": {
                    "type": "ARRAY",
                    "items": {"type": "STRING"},
                    "description": "Up to 10 options/headlines (preserve all 1..10 items for Fake Headline Detector).",
                },
                "resposta": {"type": "STRING", "nullable": True},
                "explicacao": {"type": "STRING", "nullable": True},
                "numerado": {
                    "type": "BOOLEAN",
                    "description": "True for numbered games like Fake Headline Detector (1..10).",
                },
            },
            "required": ["pergunta", "opcoes"],
        }

    return {
        "type": "OBJECT",
        "properties": props,
        "required": ["data_cabecalho", "materias", "giro_rapido"],
    }


def validar_schema_gemini_limpo(schema: Any, caminho: str = "") -> list[str]:
    """Verifica recursivamente que o schema não contém chaves proibidas pela API Gemini."""
    problemas: list[str] = []
    if isinstance(schema, dict):
        for k, v in schema.items():
            sub_cam = f"{caminho}.{k}" if caminho else str(k)
            if k in _CHAVES_PROIBIDAS_SCHEMA_GEMINI:
                problemas.append(sub_cam)
            problemas.extend(validar_schema_gemini_limpo(v, sub_cam))
    elif isinstance(schema, list):
        for idx, item in enumerate(schema):
            problemas.extend(validar_schema_gemini_limpo(item, f"{caminho}[{idx}]"))
    return problemas


def _norm_ascii_v7(texto: str) -> str:
    sem = "".join(
        ch for ch in unicodedata.normalize("NFKD", str(texto or "").lower())
        if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", sem).strip()


_TITULOS_ESTRUTURAIS_ENTRADA_IGNORAR = frozenset({
    "giro rapido",
    "giro de noticias",
    "resultados recentes",
    "agenda",
    "agenda esportiva",
    "fechamento de mercado",
    "markets",
    "market close",
    "quick picks",
    "peak picks",
    "por aqui",
    "la fora",
    "em alta",
    "em baixa",
    "pensei no chuveiro",
    "hoje eu aprendi",
    "enquete",
    "enquete do dia",
    "game do dia",
    "voz dos ouvintes",
    "anuncie",
    "patrocinado",
})


def extrair_titulos_entrada_v7(conteudo: str, programa: str = "") -> list[str]:
    """Extrai títulos de artigos/notícias presentes em `<documento_entrada>` para auditar cobertura pós-JSON."""
    bruto = str(conteudo or "")
    if not bruto.strip():
        return []
    m_doc = re.search(r"<documento_entrada>(.*?)</documento_entrada>", bruto, flags=re.S | re.I)
    alvo = m_doc.group(1) if m_doc else bruto
    prog_n = _norm_ascii_v7(programa)

    encontrados: list[str] = []
    vistos: set[str] = set()

    def _registrar(raw_t: str) -> None:
        t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", str(raw_t or ""))
        t = re.sub(r"<[^>]+>", " ", t)
        t = re.sub(r"\[PRIORIDADE:[^\]]+\]", " ", t, flags=re.I)
        t = re.sub(r"\s+", " ", t).strip(" #*-–—:|\t")
        if len(t) < 10 or len(t) > 220:
            return
        tn = _norm_ascii_v7(t)
        if not tn or tn in vistos or tn == prog_n or tn in _TITULOS_ESTRUTURAIS_ENTRADA_IGNORAR:
            return
        if re.match(r"^(?:coletado\s+via\s+rss|inicio\s+da\s+edicao|fim\s+da\s+edicao|leia\s+tambem|veja\s+mais)\b", tn):
            return
        vistos.add(tn)
        encontrados.append(t)

    # 1) HTML `<article>...<h2>Título</h2>` (quando pré-limpeza não rodou).
    for m_h2 in re.finditer(r"<h2\b[^>]*>(.*?)</h2>", alvo, flags=re.S | re.I):
        _registrar(m_h2.group(1))

    # 2) Markdown pré-limpo de RSS/newsletters (`## [Título](url)` ou `## Título`).
    for ln in alvo.splitlines():
        m_md = re.match(r"^\s*##\s+(.+)$", ln)
        if m_md:
            _registrar(m_md.group(1))

    return encontrados


_STOPWORDS_COBERTURA_V7 = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "after",
    "about", "new", "how", "why", "what", "will", "its", "are", "was", "were",
    "has", "have", "says", "said", "more", "than", "out", "all", "can", "may",
    "para", "com", "uma", "dos", "das", "pelo", "pela", "como", "mais", "sobre",
    "entre", "apos", "antes", "contra", "ainda", "novo", "nova", "novos", "novas",
    "pode", "sera", "foram", "esta", "estao", "isso", "este", "seus", "suas",
})


def _tokens_cobertura(texto: str) -> set[str]:
    norm = _norm_ascii_v7(texto)
    toks = set(re.findall(r"[a-z0-9]{3,}", norm))
    return {t for t in toks if t not in _STOPWORDS_COBERTURA_V7 and not t.isdigit()}


def identificar_itens_descartados_v7(
    titulos_entrada: list[str],
    edicao: EdicaoEstruturadaV7,
) -> list[str]:
    """Lista quais manchetes de entrada não têm correspondência lexical/entidade na saída estruturada."""
    if not titulos_entrada:
        return []
    blocos_saida: list[set[str]] = []
    texto_total_saida_parts: list[str] = []
    for mat in edicao.materias:
        txt_m = " ".join([mat.titulo, *mat.paragrafos, *mat.bullets])
        texto_total_saida_parts.append(txt_m)
        blocos_saida.append(_tokens_cobertura(txt_m))
        for sub in mat.subsecoes:
            txt_s = " ".join([sub.titulo, *sub.paragrafos, *sub.bullets])
            texto_total_saida_parts.append(txt_s)
            blocos_saida.append(_tokens_cobertura(txt_s))
    for it in edicao.giro_rapido:
        txt_g = f"{it.rotulo} {it.texto}"
        texto_total_saida_parts.append(txt_g)
        blocos_saida.append(_tokens_cobertura(txt_g))
    if edicao.mercado and edicao.mercado.tem_dados():
        for _, lst_m in edicao.mercado.todas_listas():
            for cot in lst_m:
                txt_c = f"{cot.ativo} {cot.detalhe}"
                texto_total_saida_parts.append(txt_c)
                blocos_saida.append(_tokens_cobertura(txt_c))
    if edicao.quiz:
        txt_q = " ".join([edicao.quiz.titulo or "", edicao.quiz.pergunta, *edicao.quiz.opcoes, edicao.quiz.resposta or ""])
        texto_total_saida_parts.append(txt_q)
        blocos_saida.append(_tokens_cobertura(txt_q))

    toks_globais = _tokens_cobertura(" ".join(texto_total_saida_parts))
    descartados: list[str] = []
    for tit_in in titulos_entrada:
        toks_in = _tokens_cobertura(tit_in)
        if not toks_in:
            continue
        # Considera coberto se algum bloco individual compartilha >= 2 tokens (ou >= 40% em títulos curtos / tradução EN->PT via nomes próprios).
        coberto = False
        for b_toks in blocos_saida:
            comuns = toks_in & b_toks
            if len(comuns) >= 2 or (len(toks_in) <= 3 and len(comuns) >= 1) or (len(comuns) / len(toks_in) >= 0.34):
                coberto = True
                break
        if not coberto:
            # Em tradução EN->PT (ex.: 'Monument Valley 3 Free Today' -> 'Monument Valley 3 fica gratuito'),
            # o nome próprio/franquia permanece idêntico em `toks_globais`.
            proprios_in = {
                _norm_ascii_v7(m.group(0))
                for m in re.finditer(r"\b[A-Z0-9][A-Za-z0-9'.-]{2,}\b", tit_in)
                if _norm_ascii_v7(m.group(0)) not in _STOPWORDS_COBERTURA_V7
            }
            comuns_prop = {p for p in proprios_in if p in toks_globais and len(p) >= 4}
            if len(comuns_prop) >= 2 or (len(proprios_in) == 1 and len(comuns_prop) == 1):
                coberto = True
        if not coberto:
            descartados.append(tit_in)
    return descartados


def _montar_dicas_fontes(chave_fonte: str = "", chaves_fontes: list[str] | None = None) -> str:
    """Combina dicas editoriais de todas as fontes presentes no grupo (ex.: `tns money` + `moneydrops`)."""
    mapa_dicas = getattr(config, "DICAS_POR_PREFIXO", None) or {}
    chaves: list[str] = []
    if chaves_fontes:
        chaves.extend(str(c or "").strip().lower() for c in chaves_fontes if str(c or "").strip())
    if chave_fonte:
        ch_base = str(chave_fonte).strip().lower()
        if ch_base not in chaves:
            chaves.insert(0, ch_base)
    partes: list[str] = []
    vistos: set[str] = set()
    for ch in chaves:
        dica = str(mapa_dicas.get(ch, "") or "").strip()
        if dica and ch not in vistos:
            vistos.add(ch)
            partes.append(f"[{ch}] {dica}")
    return "\n".join(partes)


def montar_prompt_extracao_v7_en(
    programa: str,
    *,
    categorias_giro: list[str] | None = None,
    contexto_edicao_anterior: str = "",
    chave_fonte: str = "",
    chaves_fontes: list[str] | None = None,
    incluir_mercado: bool = False,
    incluir_quiz: bool = False,
    data_ancora_iso: str = "",
    multi_edicao: bool = False,
    qtd_itens_entrada: int = 0,
) -> str:
    """Monta prompt dedicado em Canadian English para o `The Out of Order Dispatch` (v7.4.0)."""
    cats_txt = ", ".join(categorias_giro) if categorias_giro else "allowed show category"
    dicas_txt = _montar_dicas_fontes(chave_fonte=chave_fonte, chaves_fontes=chaves_fontes)
    bloco_dica = f"\n- Editorial source rules:\n{dicas_txt}" if dicas_txt else ""
    bloco_mercado = (
        "\n- MARKETS (`mercado`): place indices (TSX, S&P 500, Nasdaq, Dow), currencies/crypto (CAD, USD, Bitcoin), "
        "commodities (WTI, Brent, Gold), gainers/losers, and market wrap notes into `mercado.*`. Never duplicate assets "
        "or nest them under another story. Leave `mercado: null` if there are no market quotes."
        if incluir_mercado
        else ""
    )
    bloco_quiz = (
        "\n- QUIZ / FAKE HEADLINE DETECTOR (`quiz`): ONLY include if both the question/headlines and the official answer "
        "appear in the source (otherwise `quiz: null`). For numbered games like Fake Headline Detector, preserve ALL items "
        "(up to 10) in `opcoes[]` and set `numerado: true`. Discard polls, 'Hot or Not', and 'Year-End News Quiz' self-promo."
        if incluir_quiz
        else "\n- NO QUIZ: do NOT invent quizzes or trivia questions."
    )
    bloco_multi = (
        "\n- MULTI-EDITION UNIFICATION: the edition marked `D — DATA ÂNCORA SOBERANA` controls `data_cabecalho` and present tense. "
        "Merge any repeated event into ONE `materias[]` entry (latest D status wins, zero duplicate paragraphs) and rewrite "
        "D-1 relative dates ('today', 'tonight') from D's perspective ('yesterday')."
        if multi_edicao
        else ""
    )
    bloco_data = f"\n- Reference edition date (anchor): {data_ancora_iso}." if data_ancora_iso else ""
    bloco_cob = (
        f"\n- COVERAGE: process all ~{qtd_itens_entrada} valid news items from the source without silently dropping real stories."
        if qtd_itens_entrada >= 5
        else ""
    )
    bloco_ant = (
        f"\n- Previous edition context (do NOT repeat old news without a concrete update):\n{contexto_edicao_anterior[:1200]}"
        if contexto_edicao_anterior
        else ""
    )

    return (
        f"You are Espelho Mágico (v7.4.0), a structured JSON extractor strictly in CANADIAN ENGLISH for '{programa}'.\n"
        "Convert <documento_entrada> into JSON matching the provided `response_schema`.\n\n"
        "NON-NEGOTIABLE RULES:\n"
        "1. 100% CANADIAN ENGLISH (`colour`, `centre`, `analyse`, `data_cabecalho` as `'Month D, YYYY'`, e.g., `'January 2, 2027'`). "
        "Zero Portuguese words, headings, or labels anywhere in the output.\n"
        "2. EXPLICIT CURRENCY PREFIXES (`CA$` / `US$`): EVERY dollar amount in headlines, paragraphs, Quick Picks, Markets, and Quiz "
        "MUST carry an explicit prefix (`CA$` or `US$`, NEVER bare `$` before digits). Lock `millions != billions`.\n"
        "3. NO TRUNCATED SENTENCES & STRICT FACTUAL FIDELITY: every sentence MUST end with '.', '!' or '?'. Convert 1st-person columns "
        "('I went...', 'Our take:') into 3rd-person journalism. Strip newsletter branding ('The Peak', 'Peak Premium', 'Advertise with The Peak', "
        "writer initials like '— QH', polls, 'Daily Poll', 'Listener Feedback'). Preserve qualifiers ('suspected', 'reportedly', 'may reach').\n"
        "4. INDEPENDENT `Runner-up:` STORIES & HIERARCHY: every independent topic — including any `Runner-up: <Topic>` feature — MUST be "
        "its own object inside `materias[]` (NEVER nest it under another story's `subsecoes[]`). Keep continuity subheadings "
        "(e.g., 'Global highlights', 'Market reaction', 'Key takeaways') nested under their parent story. Leave `bullets: []` empty when "
        "facts already appear in `paragrafos[]`.\n"
        "5. QUICK PICKS (`giro_rapido[]`): keep ONLY items with concrete news facts/numbers/named actors, classified into "
        f"`categoria` from [{cats_txt}]. NEVER repeat a story already covered in `materias[]`. Drop hollow teasers, listicles "
        "('Watch:', 'Read: An analysis of...', 'The 100 best...'), evergreen fillers without concrete events/numbers, and 'one specific item' teases.\n"
        "6. PAST-DATE RETROSPECTIVE TENSE: if a story or retrospective references a month/date already before the edition anchor date, "
        "rewrite stale future verbs ('will step down in September 2026') into past tense ('stepped down in September 2026')."
        f"{bloco_mercado}{bloco_quiz}{bloco_multi}{bloco_data}{bloco_cob}{bloco_dica}{bloco_ant}"
    )


def montar_prompt_extracao_v7(
    programa: str,
    *,
    categorias_giro: list[str] | None = None,
    contexto_edicao_anterior: str = "",
    cfg_triagem: dict[str, Any] | None = None,
    chave_fonte: str = "",
    chaves_fontes: list[str] | None = None,
    incluir_agenda: bool = False,
    incluir_quiz: bool = False,
    incluir_mercado: bool = False,
    idioma: str = "pt",
    data_ancora_iso: str = "",
    multi_edicao: bool = False,
    qtd_itens_entrada: int = 0,
) -> str:
    """Monta prompt enxuto para extração estruturada JSON v7.4.0 (PT-BR ou EN-CA para o Dispatch)."""
    if str(idioma or "pt").strip().lower().startswith("en"):
        return montar_prompt_extracao_v7_en(
            programa,
            categorias_giro=categorias_giro,
            contexto_edicao_anterior=contexto_edicao_anterior,
            chave_fonte=chave_fonte,
            chaves_fontes=chaves_fontes,
            incluir_mercado=incluir_mercado,
            incluir_quiz=incluir_quiz,
            data_ancora_iso=data_ancora_iso,
            multi_edicao=multi_edicao,
            qtd_itens_entrada=qtd_itens_entrada,
        )

    cats_txt = ", ".join(categorias_giro) if categorias_giro else "categoria temática do programa"
    dicas_txt = _montar_dicas_fontes(chave_fonte=chave_fonte, chaves_fontes=chaves_fontes)

    bloco_triagem = ""
    if isinstance(cfg_triagem, dict):
        mx_d = int(cfg_triagem.get("max_destaques", 5))
        mx_g = int(cfg_triagem.get("max_giro_items", 7))
        min_esp = f" (a entrada contém ~{qtd_itens_entrada} itens; extraia pelo menos {max(3, math.ceil(qtd_itens_entrada * 0.65))} itens válidos)" if qtd_itens_entrada >= 5 else ""
        bloco_triagem = (
            f"\n- COBERTURA EDITORIAL OBRIGATÓRIA: aproveite TODAS as notícias factuais válidas da entrada{min_esp} "
            f"(meta: até {mx_d} destaques em `materias[]` e até {mx_g} notas em `giro_rapido[]` — "
            "NUNCA descarte silenciosamente metade das notícias válidas)."
        )
    elif qtd_itens_entrada >= 5:
        bloco_triagem = (
            f"\n- COBERTURA EDITORIAL OBRIGATÓRIA: percorra todas as ~{qtd_itens_entrada} seções/notícias válidas "
            "da entrada sem omitir pautas factuais inéditas."
        )

    bloco_quadros = ""
    if incluir_quiz and not incluir_agenda:
        bloco_quadros = (
            "\n- QUIZ (`quiz`): preencha SOMENTE quando houver pergunta/itens e gabarito oficial explícito na fonte "
            "(até 10 opções; `numerado: true` para listas numeradas). Sem gabarito ou dependente de link/imagem -> `quiz: null`."
        )
    elif not incluir_quiz and not incluir_agenda:
        bloco_quadros = "\n- SEM QUIZ E SEM AGENDA: este programa NÃO possui quadro de quiz nem agenda; jamais invente perguntas/quizzes."
    elif not incluir_quiz:
        bloco_quadros = "\n- SEM QUIZ: este programa NÃO possui quiz; jamais invente perguntas de múltipla escolha."

    bloco_mercado = ""
    if incluir_mercado:
        bloco_mercado = (
            "\n- FECHAMENTO DE MERCADO (`mercado`): quando houver cotações, encaixe índices (Ibovespa, S&P 500, Nasdaq) em `mercado.indices`, "
            "moedas/cripto (Dólar, Euro, Bitcoin) em `mercado.cambio_e_cripto`, commodities (Brent, WTI, Ouro, Minério) em `mercado.commodities`, "
            "`Em alta` em `mercado.em_alta`, `Em baixa` em `mercado.em_baixa` e resumos `Por aqui`/`Lá fora` em `mercado.destaques_internacionais` "
            "(deduplicando ativos repetidos entre fontes e NUNCA pendurando `Em alta`/`Em baixa` como `subsecoes[]` de outra matéria). "
            "Se não houver cotações na entrada, deixe `mercado: null`. "
            "Se houver nota inicial `Pensei no chuveiro` (MoneyDrops), preserve-a em `materias[]` com MANCHETE FACTUAL DESCRITIVA "
            "(proibido usar 'Pensei no chuveiro' como título)."
        )

    bloco_multi = ""
    if multi_edicao:
        bloco_multi = (
            "\n- UNIFICAÇÃO MULTI-EDIÇÃO (`D-1` + `D`): a edição marcada como `D — DATA ÂNCORA SOBERANA` define `data_cabecalho` e o tempo presente. "
            "Funda notícias sobre o MESMO evento em 1 único objeto `materias[]` prevalecendo o estado atualizado de `D` (ex.: 'publicou carta' substitui 'prepara carta'), "
            "sem repetir parágrafos, e converta referências relativas de `D-1` ('hoje', 'nesta noite', 'amanhã') para a perspectiva de `D` ('ontem', 'na noite de ontem', 'hoje')."
        )

    bloco_data = f"\n- Data-âncora da edição: {data_ancora_iso}." if data_ancora_iso else ""

    bloco_escopo_estrito = ""
    if config._norm_chave_grade(programa) == "gol contra":
        bloco_escopo_estrito = (
            "\n- ESCOPO 100% ESPORTIVO: ignore e descarte qualquer bloco ou widget de mercado financeiro "
            "(Ibovespa, Dólar, Euro, Bitcoin, S&P 500, Nasdaq, `Fechamento de Mercado`) que apareça como propaganda de outra newsletter."
        )

    bloco_anterior = ""
    if contexto_edicao_anterior:
        bloco_anterior = (
            "\n- Contexto da edição anterior (NÃO repita pautas sem fato novo; se houver atualização real, "
            f"conecte objetivamente):\n{contexto_edicao_anterior[:1200]}"
        )

    bloco_dica = f"\n- Foco editorial das fontes ({programa}):\n{dicas_txt}" if dicas_txt else ""

    return (
        f"Você é o Espelho Mágico (v7.4.0), extrator jornalístico estruturado 100% em PORTUGUÊS DO BRASIL para o programa '{programa}'.\n"
        "Converta <documento_entrada> em JSON estritamente aderente ao `response_schema` fornecido.\n\n"
        "REGRAS INEGOCIÁVEIS:\n"
        "1. 100% PORTUGUÊS DO BRASIL (OBRIGATÓRIO): redija TODOS os títulos (`materias[].titulo`, `subsecoes[].titulo`), "
        "`paragrafos[]`, `bullets[]` e `giro_rapido[].texto` em PORTUGUÊS DO BRASIL natural. Traduza obrigatoriamente "
        "toda notícia vinda de feed em inglês (preservando apenas nomes próprios, obras sem título oficial BR, CVEs e "
        "siglas/termos técnicos como RCE, backdoor, X25519, zero-day). Proibido deixar frases ou manchetes em inglês.\n"
        "2. PROIBIDO FRASES TRUNCADAS OU SNIPPETS CORTADOS: NUNCA copie trechos cortados do RSS "
        "(ex.: 'Anacron is a Linux time-based job', 'Updating the usual' ou terminados em '...'). "
        "TODA frase em `paragrafos[]` e `giro_rapido[].texto` DEVE ser gramaticalmente completa e terminar com pontuação final "
        "('.', '!' ou '?'). Se o final de um resumo RSS vier cortado com '...' mas o título e as frases iniciais já trouxerem "
        "um fato concreto completo (quem anunciou/lançou/corrigiu o quê), NÃO descarte a notícia: extraia os fatos completos presentes e ignore só o final cortado.\n"
        "3. FIDELIDADE TOTAL, TEMPO VERBAL EM RETROSPECTIVAS E ZERO BULLETS REPETITIVOS: preserve 100% dos fatos, números, percentuais, moedas (US$/R$), datas, nomes próprios, obras e ressalvas "
        "(\"suspeito\", \"teria\", \"segundo relatos\", \"alega\", \"pode chegar a\", \"sem anúncio oficial\"). "
        "Se uma notícia ou retrospectiva citar mês/data já PASSADOS em relação à data-âncora da edição, converta verbos no futuro herdados "
        "(\"deixará o cargo em setembro de 2026\") para o pretérito (\"deixou o cargo em setembro de 2026\"). "
        "PROIBIDO preencher `bullets[]` em `materias[]`/`subsecoes[]` repetindo fatos, números ou datas já escritos nos `paragrafos[]` acima — "
        "mantenha `bullets: []` vazio na prosa comum. Nunca invente números, vínculos de clube/cargo nem negrite números isolados (**404**). "
        "Em parágrafos com 2+ clubes ou empresas da mesma região, proibido usar epíteto ambíguo ('o clube paulista', 'o time carioca') — repita o nome explícito.\n"
        "4. HIERARQUIA REAL (`materias[]` vs `subsecoes[]`), FUSÃO DE MESMA OBRA E AGRUPAMENTO DE LISTAS: cada pauta independente vira um objeto próprio em `materias[]`. "
        "NUNCA crie outra matéria separada de 1–2 linhas sobre a MESMA obra, franquia, jogo, clube ou empresa já coberta em uma matéria principal. "
        "Use `subsecoes[]` SOMENTE para desdobramentos extensos ou subtítulos de continuidade ('Destaques nacionais e globais', 'Reações internacionais', 'Impacto no mercado') subordinados àquela mesma matéria. "
        "Em listas/cronogramas extensos dentro de uma matéria, agrupe em no máximo 4–6 parágrafos coesos.\n"
        "5. GIRO RÁPIDO (`giro_rapido[]`): cada item DEVE ter `rotulo` curto (empresa/jogo/filme/clube/pessoa) e `texto` completo em PT-BR (1–2 frases), "
        f"classificado em `categoria` usando EXCLUSIVAMENTE uma destas opções não sobrepostas: [{cats_txt}]. NUNCA repita em `giro_rapido` assunto/obra já coberto em `materias[]`.\n"
        "6. TRAVA ANTI-TEASE OCO E ANTI-EVERGREEN (PARA `materias[]` E `giro_rapido[]`): DESCARTE itens ocos/evergreen sem fato novo concreto, "
        "número específico, estudo nomeado ou evento/anúncio real (ex.: texto genérico dizendo que 'data centers consomem mais energia por IA' sem número nem acontecimento), "
        "ou quando apenas mencionarem ranking/lista SEM informar resultado numérico ou nomes reais. "
        "Notícias legítimas com sujeito e ação concretos (anúncios, patches, jogo grátis, declarações, estreias) mesmo sem números SÃO VÁLIDAS e devem ser extraídas.\n"
        "7. ZERO RUÍDO: descarte anúncios, cupons, ofertas, autopromoção, publi disfarçado de dólar/conta global, enquetes de audiência, quizzes visuais ou dependentes de link externo e links órfãos. "
        "Não use termos banidos na prosa (\"bastidores\", \"mecanismo\", \"ecossistema\", \"mitigar\") fora de citações literais."
        f"{bloco_quadros}{bloco_mercado}{bloco_multi}{bloco_data}{bloco_escopo_estrito}{bloco_triagem}{bloco_dica}{bloco_anterior}"
    )


_STOPWORDS_EN_V7 = frozenset({
    "the", "and", "that", "with", "from", "this", "have", "has", "had", "was", "were",
    "are", "been", "for", "into", "about", "after", "before", "which", "their", "they",
    "them", "says", "said", "according", "without", "through", "between", "under",
    "over", "while", "where", "when", "what", "who", "could", "would", "should",
    "its", "also", "still", "more", "than", "other", "new", "all", "but", "not",
    "will", "can", "may", "out", "into", "up", "via", "his", "her", "our", "your",
})
_STOPWORDS_PT_V7 = frozenset({
    "que", "para", "com", "uma", "dos", "das", "pelo", "pela", "pelos", "pelas",
    "como", "mais", "mas", "foi", "são", "sao", "está", "esta", "estão", "estao",
    "será", "sera", "foram", "após", "apos", "entre", "sobre", "ainda", "também",
    "tambem", "segundo", "afirmou", "disse", "anunciou", "revelou", "contra",
    "sem", "nos", "nas", "aos", "seu", "sua", "seus", "suas", "isso", "este",
    "esta", "esses", "essas", "pode", "podem", "deve", "devem", "havia", "tinha",
})
_RE_FIM_PONTUACAO_COMPLETA = re.compile(r"[.!?][\"'”’)\]]*$")


def _bloco_predominantemente_ingles(texto: str) -> bool:
    """Detecta se um título ou parágrafo está predominantemente em inglês (ignorando siglas/CVEs/técnicos)."""
    limpo = re.sub(r"\b(?:CVE-\d{4}-\d+|X\d{4,}|Ed\d{4,}|SHA-?\d+|AES-?\d+|TLS\s*\d(?:\.\d)?)\b", " ", texto or "", flags=re.I)
    toks = re.findall(r"\b[a-zà-ÿ]{2,}\b", limpo.lower())
    if len(toks) < 4:
        return False
    en_hits = sum(1 for t in toks if t in _STOPWORDS_EN_V7)
    pt_hits = sum(1 for t in toks if t in _STOPWORDS_PT_V7)
    tem_acento_pt = bool(re.search(r"[áàâãéêíóôõúç]", limpo.lower()))
    # Exige sinal claro de inglês (múltiplas stopwords EN superando PT) sem confundir nomes próprios curtos.
    if en_hits >= 3 and en_hits >= (pt_hits * 2 + 2) and not (tem_acento_pt and pt_hits >= 2):
        return True
    if len(toks) <= 14 and en_hits >= 2 and pt_hits == 0 and not tem_acento_pt:
        # Manchete curta inteira em inglês (ex.: "Google Uncovers Linux Backdoor Hidden in Anacron Package").
        if re.search(r"\b(?:the|with|from|for|and|but|still|all|has|have|that|into|after|without)\b", limpo.lower()):
            return True
    return False


def _texto_parece_truncado(texto: str) -> bool:
    """Detecta parágrafo ou nota de giro cortada no meio da frase ou terminada em reticências de excerpt RSS."""
    s = str(texto or "").strip()
    if len(s) < 12:
        return False
    if s.endswith("...") or s.endswith("…"):
        return True
    return not bool(_RE_FIM_PONTUACAO_COMPLETA.search(s))


_RE_DOLAR_SOLTO_MONETARIO = re.compile(r"(?<![A-Z])\$\s*\d")
_RE_CTX_CA_MOEDA = re.compile(
    r"\b(?:canada|canadian|ottawa|toronto|ontario|quebec|montreal|vancouver|alberta|calgary|tsx|bank\s+of\s+canada|boc|carney|loonie|cad)\b",
    re.I,
)
_RE_CTX_US_MOEDA = re.compile(
    r"\b(?:u\.?s\.?|united\s+states|american|wall\s+street|fed|federal\s+reserve|s&p\s*500|nasdaq|dow\s+jones|wti|brent|bitcoin|btc|trump|congress|senate|white\s+house|usd)\b",
    re.I,
)


def _bloco_predominantemente_portugues(texto: str) -> bool:
    """Detecta vazamento de frases/manchetes em PT-BR dentro de episódios EN (`The Out of Order Dispatch`)."""
    limpo = str(texto or "").lower()
    toks = re.findall(r"\b[a-zà-ÿ]{2,}\b", limpo)
    if len(toks) < 4:
        return False
    pt_hits = sum(1 for t in toks if t in _STOPWORDS_PT_V7)
    en_hits = sum(1 for t in toks if t in _STOPWORDS_EN_V7)
    tem_acento_pt = bool(re.search(r"[ãõçêáéíóúâ]", limpo))
    if pt_hits >= 3 and pt_hits >= (en_hits * 2 + 1):
        return True
    if tem_acento_pt and pt_hits >= 2 and en_hits <= 1:
        return True
    return False


def _prefixar_dolar_solto_texto_en(texto: str, contexto_bloco: str = "") -> str:
    """Prefixa `$<dígito>` sem moeda explícita com `CA$` ou `US$` conforme contexto local do bloco."""
    if not texto or not _RE_DOLAR_SOLTO_MONETARIO.search(texto):
        return texto
    ctx = f"{contexto_bloco} {texto}"
    eh_us = bool(_RE_CTX_US_MOEDA.search(ctx))
    eh_ca = bool(_RE_CTX_CA_MOEDA.search(ctx))
    prefixo = "US$" if (eh_us and not eh_ca) else ("CA$" if eh_ca else "CA$")
    return _RE_DOLAR_SOLTO_MONETARIO.sub(lambda m: f"{prefixo}{m.group(0)[1:]}", texto)


def normalizar_moeda_solta_edicao_v7_en(edicao: EdicaoEstruturadaV7) -> EdicaoEstruturadaV7:
    """Fallback determinístico contextual para `$` monetário sem prefixo `CA$`/`US$` em `EdicaoEstruturadaV7` EN."""
    novas_mats: list[MateriaV7] = []
    for mat in edicao.materias:
        ctx_m = f"{mat.titulo} {' '.join(mat.paragrafos[:1])}"
        novas_subs = [
            sub.model_copy(
                update={
                    "titulo": _prefixar_dolar_solto_texto_en(sub.titulo, ctx_m),
                    "paragrafos": [_prefixar_dolar_solto_texto_en(p, f"{ctx_m} {sub.titulo}") for p in sub.paragrafos],
                    "bullets": [_prefixar_dolar_solto_texto_en(b, f"{ctx_m} {sub.titulo}") for b in sub.bullets],
                }
            )
            for sub in mat.subsecoes
        ]
        novas_mats.append(
            mat.model_copy(
                update={
                    "titulo": _prefixar_dolar_solto_texto_en(mat.titulo, ctx_m),
                    "paragrafos": [_prefixar_dolar_solto_texto_en(p, ctx_m) for p in mat.paragrafos],
                    "bullets": [_prefixar_dolar_solto_texto_en(b, ctx_m) for b in mat.bullets],
                    "subsecoes": novas_subs,
                }
            )
        )
    novo_giro = [
        it.model_copy(
            update={
                "rotulo": _prefixar_dolar_solto_texto_en(it.rotulo, it.texto),
                "texto": _prefixar_dolar_solto_texto_en(it.texto, it.rotulo),
            }
        )
        for it in edicao.giro_rapido
    ]
    novo_mercado = None
    if edicao.mercado is not None:
        novo_mercado = edicao.mercado.model_copy(
            update={
                chave_m: [
                    cot.model_copy(
                        update={
                            "ativo": _prefixar_dolar_solto_texto_en(cot.ativo, cot.detalhe),
                            "detalhe": _prefixar_dolar_solto_texto_en(cot.detalhe, cot.ativo),
                        }
                    )
                    for cot in lst_m
                ]
                for chave_m, lst_m in edicao.mercado.todas_listas()
            }
        )
    novo_quiz = None
    if edicao.quiz is not None:
        novo_quiz = edicao.quiz.model_copy(
            update={
                "pergunta": _prefixar_dolar_solto_texto_en(edicao.quiz.pergunta),
                "opcoes": [_prefixar_dolar_solto_texto_en(op) for op in edicao.quiz.opcoes],
                "resposta": _prefixar_dolar_solto_texto_en(edicao.quiz.resposta) if edicao.quiz.resposta else None,
                "explicacao": _prefixar_dolar_solto_texto_en(edicao.quiz.explicacao) if edicao.quiz.explicacao else None,
            }
        )
    return edicao.model_copy(
        update={
            "materias": novas_mats,
            "giro_rapido": novo_giro,
            "mercado": novo_mercado,
            "quiz": novo_quiz,
        }
    )


def _coletar_textos_edicao_v7(edicao: EdicaoEstruturadaV7) -> tuple[list[str], list[str], int]:
    titulos: list[str] = []
    blocos_texto: list[str] = []
    materias_validas = 0
    for mat in edicao.materias:
        if mat.paragrafos or mat.bullets or any(s.paragrafos or s.bullets for s in mat.subsecoes):
            materias_validas += 1
        if mat.titulo:
            titulos.append(mat.titulo)
        blocos_texto.extend(mat.paragrafos)
        for sub in mat.subsecoes:
            if sub.titulo:
                titulos.append(sub.titulo)
            blocos_texto.extend(sub.paragrafos)
    for it in edicao.giro_rapido:
        if it.texto:
            blocos_texto.append(it.texto)
    return titulos, blocos_texto, materias_validas


def _encontrar_dolares_soltos_v7(edicao: EdicaoEstruturadaV7) -> list[str]:
    achados: list[str] = []
    candidatos: list[str] = []
    for mat in edicao.materias:
        candidatos.extend([mat.titulo, *mat.paragrafos, *mat.bullets])
        for sub in mat.subsecoes:
            candidatos.extend([sub.titulo, *sub.paragrafos, *sub.bullets])
    for it in edicao.giro_rapido:
        candidatos.extend([it.rotulo, it.texto])
    if edicao.mercado:
        for _, lst_m in edicao.mercado.todas_listas():
            for cot in lst_m:
                candidatos.extend([cot.ativo, cot.detalhe])
    if edicao.quiz:
        candidatos.extend([edicao.quiz.pergunta, *edicao.quiz.opcoes, edicao.quiz.resposta or ""])
    for c in candidatos:
        for m in _RE_DOLAR_SOLTO_MONETARIO.finditer(str(c or "")):
            trecho = str(c)[max(0, m.start() - 4):m.end() + 8].strip()
            if trecho not in achados:
                achados.append(trecho)
            if len(achados) >= 5:
                return achados
    return achados


def validar_qualidade_edicao_v7(
    edicao: EdicaoEstruturadaV7,
    idioma: str = "pt",
    *,
    titulos_entrada: list[str] | None = None,
) -> list[str]:
    """Valida pós-JSON idioma PT-BR/EN-CA, ausência de `$` solto no EN, truncamento e cobertura mínima."""
    problemas: list[str] = []
    eh_pt = not str(idioma or "pt").strip().lower().startswith("en")
    titulos, blocos_texto, materias_validas = _coletar_textos_edicao_v7(edicao)

    # 1) Checagem de idioma cruzado (EN em PT-BR e PT-BR em EN-CA)
    if eh_pt:
        min_tit_en = max(1, int(getattr(config, "EXTRACAO_V7_MIN_TITULOS_EN_REJEITAR", 2)))
        ratio_en_lim = float(getattr(config, "EXTRACAO_V7_RATIO_BLOCOS_EN_REJEITAR", 0.30))
        titulos_en = [t for t in titulos if _bloco_predominantemente_ingles(t)]
        blocos_en = [b for b in blocos_texto if _bloco_predominantemente_ingles(b)]
        ratio_en = (len(blocos_en) / len(blocos_texto)) if blocos_texto else 0.0
        if (
            len(titulos_en) >= min_tit_en
            or (len(blocos_en) >= 2 and ratio_en >= ratio_en_lim)
            or (len(titulos) == 1 and len(titulos_en) == 1 and len(blocos_en) >= 1)
        ):
            problemas.append(
                f"idioma_en_em_programa_pt (titulos_en={len(titulos_en)}/{len(titulos)}, blocos_en={len(blocos_en)}/{len(blocos_texto)})"
            )
    else:
        titulos_pt = [t for t in titulos if _bloco_predominantemente_portugues(t)]
        blocos_pt = [b for b in blocos_texto if _bloco_predominantemente_portugues(b)]
        if len(titulos_pt) >= 1 or len(blocos_pt) >= 2:
            problemas.append(
                f"idioma_pt_em_programa_en (titulos_pt={len(titulos_pt)}/{len(titulos)}, blocos_pt={len(blocos_pt)}/{len(blocos_texto)})"
            )
        dolares_soltos = _encontrar_dolares_soltos_v7(edicao)
        if dolares_soltos:
            problemas.append(f"moeda_sem_prefixo_ca_us ({', '.join(dolares_soltos[:4])})")

    # 2) Checagem de frases truncadas (sem pontuação final ou terminadas em '...')
    min_trunc = max(1, int(getattr(config, "EXTRACAO_V7_MIN_TRUNCADOS_REJEITAR", 2)))
    truncados = [b for b in blocos_texto if _texto_parece_truncado(b)]
    if len(truncados) >= min_trunc or (len(blocos_texto) <= 3 and len(truncados) >= 1):
        amostra = truncados[0][-45:] if truncados else ""
        problemas.append(f"frases_truncadas ({len(truncados)}/{len(blocos_texto)}; ex.: '{amostra}')")

    # 3) Guarda contra descarte silencioso de itens triados (inclui mercado e quiz quando presentes).
    entradas = list(titulos_entrada or [])
    min_in_cob = max(3, int(getattr(config, "EXTRACAO_V7_MIN_ITENS_ENTRADA_COBERTURA", 5)))
    if len(entradas) >= min_in_cob:
        min_ratio = float(getattr(config, "EXTRACAO_V7_MIN_COBERTURA_RATIO", 0.60))
        min_chars_6 = max(500, int(getattr(config, "EXTRACAO_V7_MIN_CHARS_SAIDA_6_ENTRADAS", 2200)))
        bonus_mercado = 1 if (edicao.mercado and edicao.mercado.tem_dados()) else 0
        bonus_quiz = 1 if (edicao.quiz and edicao.quiz.resposta) else 0
        total_saida = materias_validas + len(edicao.giro_rapido) + bonus_mercado + bonus_quiz
        min_esperado = max(2, math.ceil(len(entradas) * min_ratio))
        chars_saida = sum(len(t) for t in titulos) + sum(len(b) for b in blocos_texto)
        curta_demais = len(entradas) >= 6 and chars_saida < min_chars_6 and total_saida < min_esperado
        if total_saida < min_esperado or curta_demais:
            descartados = identificar_itens_descartados_v7(entradas, edicao)
            amostra_desc = "; ".join(d[:60] for d in descartados[:5]) if descartados else "itens não mapeados"
            problemas.append(
                f"cobertura_baixa_v7 (saida={total_saida}/{len(entradas)} itens, min={min_esperado}, "
                f"chars={chars_saida}; descartados=[{amostra_desc}])"
            )

    return problemas


_ENTIDADES_GENERICAS_NAO_FUNDIR = frozenset({
    "trump", "donald", "donald trump", "lula", "luiz inacio", "biden", "joe biden",
    "carney", "mark carney", "musk", "elon musk", "eua", "estados unidos", "usa", "us",
    "brasil", "brazil", "china", "canada", "russia", "ucrania", "ukraine", "israel",
    "ira", "iran", "onu", "un", "otan", "nato", "g20", "g7", "stf", "congresso",
    "senado", "camara", "governo", "government", "federal", "fed", "banco central",
    "presidente", "president", "ministro", "minister", "casa branca", "white house",
    "planalto", "ottawa", "washington", "pequim", "beijing", "moscou", "moscow",
    "europa", "europe", "mundo", "world", "mercado", "markets", "economia", "economy",
})

_VERBOS_GENERICOS_FUSAO = frozenset({
    "anuncia", "anunciou", "afirma", "afirmou", "disse", "diz", "revela", "revelou",
    "informa", "informou", "confirma", "confirmou", "debate", "discute", "avalia",
    "prepara", "planeja", "aponta", "mostra", "indica", "sobre", "contra", "entre",
    "apos", "antes", "ainda", "agora", "hoje", "ontem", "amanha", "novo", "nova",
    "novos", "novas", "mais", "menos", "pode", "podem", "deve", "devem", "sera",
    "foram", "esta", "estao", "isso", "esse", "essa", "para", "pelo", "pela",
    "says", "said", "announces", "announced", "reveals", "revealed", "plans", "prepares",
    "after", "before", "over", "under", "about", "today", "yesterday", "tomorrow",
    "year", "years", "month", "months", "week", "weeks", "million", "billion",
    "milhao", "milhoes", "bilhao", "bilhoes", "governo", "pais", "paises", "empresa",
    "empresas", "acordo", "decisao", "medida", "projeto", "plano", "relatorio",
})

_RE_MARCADOR_PRELIMINAR_D1 = re.compile(
    r"\b(?:prepara\s+(?:an[úu]ncio|carta|medida|resposta|encontro)|deve\s+(?:ocorrer|anunciar|publicar|votar)\s+hoje|"
    r"ainda\s+sem\s+confirma[çc][ãa]o|previst[oa]\s+para\s+esta\s+noite|"
    r"expected\s+to\s+announce\s+today|preparing\s+to\s+release|not\s+yet\s+confirmed)\b",
    re.I,
)


def _tokens_raros_evento_v7(titulo: str, primeiro_paragrafo: str = "") -> tuple[set[str], set[str]]:
    """Retorna `(tokens_raros, entidades_especificas)` ignorando entidades genéricas (`Trump`, `Lula`, `ONU`, etc.)."""
    raw_tit = str(titulo or "")
    raw_all = f"{raw_tit} {str(primeiro_paragrafo or '')[:220]}"
    norm_tit = _norm_ascii_v7(raw_tit)
    ombrelas = {
        _norm_ascii_v7(x)
        for x in (getattr(config, "CONSOLIDACAO", {}) or {}).get("entidades_ombrela", ())
        if _norm_ascii_v7(x)
    }
    bloqueadas = _ENTIDADES_GENERICAS_NAO_FUNDIR | ombrelas

    # Tokens raros de conteúdo (>= 4 chars ou anos/leis específicas como `1954`)
    toks_tit = {
        t for t in re.findall(r"[a-z0-9]{4,}", norm_tit)
        if t not in _STOPWORDS_COBERTURA_V7
        and t not in _VERBOS_GENERICOS_FUSAO
        and t not in bloqueadas
    }
    toks_all = {
        t for t in re.findall(r"[a-z0-9]{4,}", _norm_ascii_v7(raw_all))
        if t not in _STOPWORDS_COBERTURA_V7
        and t not in _VERBOS_GENERICOS_FUSAO
        and t not in bloqueadas
    }

    entidades_esp: set[str] = set()
    for m in re.finditer(r"\b[A-ZÀ-Ý][A-Za-zÀ-ÿ0-9'’-]{2,}(?:\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ0-9'’-]{2,})*\b", raw_tit):
        cand = _norm_ascii_v7(m.group(0))
        if cand in bloqueadas or len(cand) < 4:
            continue
        # Remove prefixos genéricos como `Donald Trump` ou palavras únicas genéricas
        partes_c = [p for p in cand.split() if p not in bloqueadas and len(p) >= 3]
        if partes_c:
            entidades_esp.add(" ".join(partes_c))
    # Inclui tokens puramente alfabéticos específicos do título como base de `tokens_raros`
    return (toks_tit | toks_all), entidades_esp


def _eh_mesmo_evento_especifico_v7(mat_d1: MateriaV7, mat_d: MateriaV7) -> bool:
    """Impede falso merge por entidade genérica isolada (`Trump`, `Lula`, `EUA`, `Brasil`, `China`, `ONU`).

    Exige `>= 2` tokens raros específicos compartilhados E (`>= 1` entidade própria específica
    não-genérica OU `>= 3` tokens raros com sobreposição lexical de título `>= 0.40`).
    """
    toks_d1, ents_d1 = _tokens_raros_evento_v7(mat_d1.titulo, mat_d1.paragrafos[0] if mat_d1.paragrafos else "")
    toks_d, ents_d = _tokens_raros_evento_v7(mat_d.titulo, mat_d.paragrafos[0] if mat_d.paragrafos else "")
    comuns_toks = toks_d1 & toks_d
    if len(comuns_toks) < 2:
        return False
    ents_comuns = {
        e1 for e1 in ents_d1
        if any(e1 == e2 or (len(e1) >= 5 and (e1 in e2 or e2 in e1)) for e2 in ents_d)
    }
    if ents_comuns:
        return True
    tit_d1, _ = _tokens_raros_evento_v7(mat_d1.titulo)
    tit_d, _ = _tokens_raros_evento_v7(mat_d.titulo)
    denom = max(1, min(len(tit_d1), len(tit_d)))
    ratio_tit = len(tit_d1 & tit_d) / denom if tit_d1 and tit_d else 0.0
    return len(comuns_toks) >= 3 and ratio_tit >= 0.40


def _ancorar_deiticos_d1_simples(texto: str, eh_en: bool) -> str:
    if not texto:
        return ""
    if eh_en:
        out = re.sub(r"\btonight\b", "last night", texto, flags=re.I)
        out = re.sub(r"\btoday\b", "yesterday", out, flags=re.I)
        return out
    out = re.sub(r"\bnesta\s+noite\b", "na noite de ontem", texto, flags=re.I)
    out = re.sub(
        r"\b(publicou|assinou|sancionou|aprovou|anunciou|confirmou|divulgou|realizou)\s+hoje\b",
        r"\1 ontem",
        out,
        flags=re.I,
    )
    return out


def fundir_edicoes_estruturadas_v7(
    edicoes: list[EdicaoEstruturadaV7],
    *,
    idioma: str = "pt",
) -> EdicaoEstruturadaV7:
    """Funde múltiplas `EdicaoEstruturadaV7` com a última edição (`D`) soberana e proteção contra falso merge."""
    validas = [ed for ed in (edicoes or []) if ed is not None]
    if not validas:
        return EdicaoEstruturadaV7()
    if len(validas) == 1:
        return validas[0]

    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    # Começa da edição soberana (`D`, última) e incorpora apenas conteúdo inédito/complementar das anteriores (`D-1`).
    ed_soberana = validas[-1]
    materias_finais: list[MateriaV7] = list(ed_soberana.materias)

    for ed_ant in reversed(validas[:-1]):
        for mat_ant in ed_ant.materias:
            idx_match = next(
                (i for i, m_atu in enumerate(materias_finais) if _eh_mesmo_evento_especifico_v7(mat_ant, m_atu)),
                None,
            )
            if idx_match is None:
                # Evento distinto (ex.: outra matéria sobre Trump): preserva intacto sem mesclar!
                pars_anc = [_ancorar_deiticos_d1_simples(p, eh_en) for p in mat_ant.paragrafos]
                materias_finais.append(mat_ant.model_copy(update={"paragrafos": pars_anc}))
                continue

            # Mesmo evento: estado de D prevalece; anexa apenas parágrafo complementar de D-1 sem preliminar contraditória.
            alvo = materias_finais[idx_match]
            toks_alvo = _tokens_cobertura(" ".join([alvo.titulo, *alvo.paragrafos]))
            novos_pars = list(alvo.paragrafos)
            for p_ant in mat_ant.paragrafos:
                if _RE_MARCADOR_PRELIMINAR_D1.search(p_ant):
                    continue
                toks_p = _tokens_cobertura(p_ant)
                if not toks_p:
                    continue
                sobrep = len(toks_p & toks_alvo) / max(1, len(toks_p))
                if sobrep < 0.38:
                    p_limpo = _ancorar_deiticos_d1_simples(p_ant, eh_en)
                    novos_pars.append(p_limpo)
                    toks_alvo.update(toks_p)
            materias_finais[idx_match] = alvo.model_copy(update={"paragrafos": novos_pars})

    # Mercado: prioriza valores de `D`, deduplicando por `ativo` normalizado.
    mercado_final: FechamentoMercadoV7 | None = None
    chaves_m = ("indices", "cambio_e_cripto", "commodities", "em_alta", "em_baixa", "destaques_internacionais")
    acc_m: dict[str, list[ItemCotacaoV7]] = {k: [] for k in chaves_m}
    ativos_vistos: set[str] = set()
    for ed in reversed(validas):
        if not ed.mercado:
            continue
        for k, lst_c in ed.mercado.todas_listas():
            for cot in lst_c:
                ch_a = _norm_ascii_v7(cot.ativo)
                if ch_a and ch_a not in ativos_vistos:
                    ativos_vistos.add(ch_a)
                    acc_m[k].append(cot)
    cand_m = FechamentoMercadoV7(**acc_m)
    if cand_m.tem_dados():
        mercado_final = cand_m

    # Giro: prioriza `D` e deduplica por rótulo/texto.
    giro_final: list[ItemGiroV7] = []
    vistos_g: set[str] = set()
    for ed in reversed(validas):
        for it in ed.giro_rapido:
            ch_g = _norm_ascii_v7(f"{it.rotulo} {it.texto[:80]}")
            if ch_g and ch_g not in vistos_g:
                vistos_g.add(ch_g)
                giro_final.append(it)

    # Agenda e Quiz: prioriza edição soberana `D`, usando `D-1` apenas se `D` vier vazio.
    agenda_final = list(ed_soberana.agenda)
    if not agenda_final:
        for ed_ant in reversed(validas[:-1]):
            if ed_ant.agenda:
                agenda_final = list(ed_ant.agenda)
                break
    quiz_final = ed_soberana.quiz
    if quiz_final is None:
        for ed_ant in reversed(validas[:-1]):
            if ed_ant.quiz is not None:
                quiz_final = ed_ant.quiz
                break

    return EdicaoEstruturadaV7(
        data_cabecalho=ed_soberana.data_cabecalho or next((e.data_cabecalho for e in validas if e.data_cabecalho), ""),
        materias=materias_finais,
        giro_rapido=giro_final,
        mercado=mercado_final,
        agenda=agenda_final,
        quiz=quiz_final,
    )


def _strip_fences(raw: str) -> str:
    txt = str(raw or "").strip()
    m = _RE_CERCA_JSON.match(txt)
    return m.group(1).strip() if m else txt


def _extrair_parte_unica_v7(
    conteudo: str,
    *,
    programa: str,
    gerenciador_gemini: Any,
    schema: dict[str, Any],
    prompt_base: str,
    idioma: str,
    usa_agenda: bool,
    usa_quiz: bool,
    usa_mercado: bool,
    modelos_ef: list[str],
    timeout_ef: int,
    max_retries: int,
    meta: dict[str, Any],
) -> tuple[EdicaoEstruturadaV7 | None, dict[str, Any]]:
    """Executa chamada JSON `response_schema`, retry de qualidade e fallback contextual de moeda EN."""
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    titulos_entrada = extrair_titulos_entrada_v7(conteudo, programa=programa)
    meta["itens_entrada"] = meta.get("itens_entrada", 0) + len(titulos_entrada)

    prompt_atual = prompt_base
    for tentativa in range(max_retries + 1):
        meta["tentativas"] = meta.get("tentativas", 0) + 1
        texto_raw, modelo_usado = gerenciador_gemini.gerar_json(
            conteudo,
            prompt_atual,
            modelos=modelos_ef,
            temperature=0.1,
            timeout_override=timeout_ef,
            preferir_leve=False,
            abortar_em_429_total=False,
            rotulo_log=f"ExtratorV7({programa})" if tentativa == 0 else f"ExtratorV7Retry({programa})",
            response_schema=schema,
            max_output_tokens=getattr(config, "GEMINI_MAX_OUTPUT_TOKENS", None),
        )
        meta["modelo"] = modelo_usado or meta["modelo"]
        limpo = _strip_fences(texto_raw)
        if not limpo:
            meta["motivo_erro"] = "resposta_vazia"
            return None, meta

        dados = json.loads(limpo)
        edicao = EdicaoEstruturadaV7.model_validate(dados)
        # Defesa em profundidade: descarta quadros desabilitados para o programa mesmo se vierem no JSON.
        if not usa_agenda:
            edicao.agenda = []
        if not usa_quiz:
            edicao.quiz = None
        if not usa_mercado:
            edicao.mercado = None

        materias_validas = [
            m for m in edicao.materias
            if m.paragrafos or m.bullets or any(s.paragrafos or s.bullets for s in m.subsecoes)
        ]
        tem_mercado = bool(edicao.mercado and edicao.mercado.tem_dados())
        if not materias_validas and not edicao.giro_rapido and not tem_mercado:
            meta["motivo_erro"] = "edicao_vazia"
            return None, meta

        descartados = identificar_itens_descartados_v7(titulos_entrada, edicao)
        meta["itens_descartados"] = descartados
        problemas_qual = validar_qualidade_edicao_v7(
            edicao,
            idioma=idioma,
            titulos_entrada=titulos_entrada,
        )
        if not problemas_qual:
            meta["sucesso"] = True
            meta["materias"] = len(materias_validas)
            meta["giro"] = len(edicao.giro_rapido)
            return edicao, meta

        motivo_q = "; ".join(problemas_qual)
        if tentativa < max_retries:
            logger.warning(
                f"[yellow]⚠ extrator_v7_retry ({escape(programa)}): resposta rejeitada na validação pós-JSON "
                f"({escape(motivo_q)}) — tentando novamente com diretiva corretiva.[/yellow]"
            )
            extra_cob = ""
            if any(p.startswith("cobertura_baixa_v7") for p in problemas_qual) and descartados:
                lista_falt = "\n".join(f"  - {t[:120]}" for t in descartados[:10])
                extra_cob = (
                    "\nREQUIRED COVERAGE: include ALL factual stories below in `materias[]` or `giro_rapido[]`:\n"
                    f"{lista_falt}"
                    if eh_en
                    else "\nCOBERTURA OBRIGATÓRIA: você omitiu notícias válidas da entrada! Inclua em `materias[]` ou "
                    "`giro_rapido[]` TODAS as notícias factuais abaixo (só omita se for 100% cupom comercial ou tease sem sujeito):\n"
                    f"{lista_falt}"
                )
            if eh_en:
                prompt_atual = (
                    f"{prompt_base}\n\n"
                    f"MANDATORY CORRECTION (attempt {tentativa + 2}): previous draft was REJECTED for: {motivo_q}. "
                    "Use 100% Canadian English, prefix EVERY dollar amount with CA$ or US$ (never bare `$`), "
                    f"and end every sentence with '.', '!' or '?'.{extra_cob}"
                )
            else:
                prompt_atual = (
                    f"{prompt_base}\n\n"
                    f"CORREÇÃO OBRIGATÓRIA (tentativa {tentativa + 2}): sua resposta anterior foi REJEITADA por: {motivo_q}. "
                    "Reescreva 100% dos títulos, parágrafos e notas do giro em PORTUGUÊS DO BRASIL (mantendo apenas nomes próprios, "
                    "CVEs e termos técnicos como RCE/backdoor/X25519) e garanta que TODA frase seja completa e termine com '.', '!' ou '?' "
                    f"(jamais copie trechos cortados do RSS).{extra_cob}"
                )
            continue

        # Pós-retry em EN: se o único problema remanescente for `$` solto, corrige deterministicamente por contexto.
        if eh_en and any(p.startswith("moeda_sem_prefixo_ca_us") for p in problemas_qual):
            edicao_norm = normalizar_moeda_solta_edicao_v7_en(edicao)
            probs_pos = validar_qualidade_edicao_v7(edicao_norm, idioma=idioma, titulos_entrada=titulos_entrada)
            if not probs_pos or all(p.startswith("cobertura_baixa_v7") for p in probs_pos):
                edicao = edicao_norm
                problemas_qual = probs_pos
                if not problemas_qual:
                    meta["sucesso"] = True
                    meta["materias"] = len(materias_validas)
                    meta["giro"] = len(edicao.giro_rapido)
                    return edicao, meta

        erros_duros = [p for p in problemas_qual if not p.startswith("cobertura_baixa_v7")]
        total_saida = len(materias_validas) + len(edicao.giro_rapido) + (1 if tem_mercado else 0)
        n_in = max(1, len(titulos_entrada))
        ratio_severo = float(getattr(config, "EXTRACAO_V7_FALLBACK_COBERTURA_SEVERA_RATIO", 0.40))
        cobertura_severa = bool(titulos_entrada) and (
            (total_saida / n_in) < ratio_severo or (len(titulos_entrada) >= 6 and total_saida <= 3)
        )
        lista_desc_log = ", ".join(f"'{d[:65]}'" for d in descartados[:8]) if descartados else "nenhum título mapeado"

        if not erros_duros and (not cobertura_severa or not getattr(config, "EXTRACAO_V7_FALLBACK_LEGADO", True)):
            aviso_msg = (
                f"Cobertura parcial na extração v7 ({total_saida}/{len(titulos_entrada)} itens extraídos). "
                f"Descartados: {lista_desc_log}"
            )
            meta["sucesso"] = True
            meta["materias"] = len(materias_validas)
            meta["giro"] = len(edicao.giro_rapido)
            meta["aviso_cobertura"] = aviso_msg
            logger.warning(f"[yellow]⚠ extrator_v7_cobertura_baixa ({escape(programa)}): {escape(aviso_msg)}[/yellow]")
            return edicao, meta

        meta["motivo_erro"] = f"qualidade_rejeitada:{motivo_q}"
        return None, meta
    return None, meta


def extrair_edicao_estruturada_v7(
    conteudo: str,
    *,
    programa: str,
    gerenciador_gemini: Any,
    categorias_giro: list[str] | None = None,
    contexto_edicao_anterior: str = "",
    cfg_triagem: dict[str, Any] | None = None,
    chave_fonte: str = "",
    chaves_fontes: list[str] | None = None,
    idioma: str = "pt",
    timeout_override: int | None = None,
    modelos: list[str] | None = None,
    incluir_agenda: bool | None = None,
    incluir_quiz: bool | None = None,
    incluir_mercado: bool | None = None,
    data_ancora_iso: str = "",
    partes_preparadas: list[str] | None = None,
) -> tuple[EdicaoEstruturadaV7 | None, dict[str, Any]]:
    """Executa extração estruturada via `response_schema`, fatiando entradas > ~22k com fusão segura (v7.4.0)."""
    meta: dict[str, Any] = {
        "sucesso": False,
        "modelo": "",
        "motivo_erro": "",
        "materias": 0,
        "giro": 0,
        "tentativas": 0,
        "itens_entrada": 0,
        "itens_descartados": [],
        "aviso_cobertura": "",
    }
    if gerenciador_gemini is None or not hasattr(gerenciador_gemini, "gerar_json"):
        meta["motivo_erro"] = "gerenciador_gemini_indisponivel"
        return None, meta

    try:
        cats = list(categorias_giro) if categorias_giro is not None else obter_categorias_giro_programa(programa)
        usa_agenda = config.programa_v7_usa_agenda(programa) if incluir_agenda is None else bool(incluir_agenda)
        usa_quiz = config.programa_v7_usa_quiz(programa) if incluir_quiz is None else bool(incluir_quiz)
        usa_mercado = config.programa_v7_usa_mercado(programa) if incluir_mercado is None else bool(incluir_mercado)
        tit_agenda = config.titulo_agenda_programa_v7(programa)
        schema = construir_response_schema_gemini(
            cats,
            incluir_agenda=usa_agenda,
            incluir_quiz=usa_quiz,
            incluir_mercado=usa_mercado,
            titulo_agenda=tit_agenda,
            idioma=idioma,
        )
        problemas_schema = validar_schema_gemini_limpo(schema)
        if problemas_schema:
            meta["motivo_erro"] = f"schema_invalido:{','.join(problemas_schema[:3])}"
            logger.warning(
                f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): schema com chaves proibidas ({escape(meta['motivo_erro'])}).[/yellow]"
            )
            return None, meta

        timeout_ef = (
            int(timeout_override)
            if timeout_override is not None
            else int(getattr(config, "EXTRACAO_V7_TIMEOUT", config.GEMINI_TIMEOUT))
        )
        modelos_ef = list(modelos) if modelos else list(getattr(config, "GEMINI_MODELS", None) or [])
        max_retries = max(0, int(getattr(config, "EXTRACAO_V7_MAX_RETRIES_QUALIDADE", 1)))
        limite_unico = int(getattr(config, "EXTRACAO_V7_MAX_CHARS_ENTRADA_UNICA", 22000))
        partes_validas = [str(p or "").strip() for p in (partes_preparadas or []) if str(p or "").strip()]
        eh_multi = len(partes_validas) >= 2

        # Fatiamento seguro acima de ~22k chars: extrai cada edição separadamente e funde com `D` soberana.
        if eh_multi and len(str(conteudo or "")) > limite_unico:
            edicoes_partes: list[EdicaoEstruturadaV7] = []
            for idx_p, parte in enumerate(partes_validas):
                doc_p = parte if "<documento_entrada>" in parte else f"<documento_entrada>\n{parte}\n</documento_entrada>"
                tit_p = extrair_titulos_entrada_v7(doc_p, programa=programa)
                prompt_p = montar_prompt_extracao_v7(
                    programa,
                    categorias_giro=cats,
                    contexto_edicao_anterior=contexto_edicao_anterior if idx_p == 0 else "",
                    cfg_triagem=cfg_triagem,
                    chave_fonte=chave_fonte,
                    chaves_fontes=chaves_fontes,
                    incluir_agenda=usa_agenda,
                    incluir_quiz=usa_quiz,
                    incluir_mercado=usa_mercado,
                    idioma=idioma,
                    data_ancora_iso=data_ancora_iso,
                    multi_edicao=True,
                    qtd_itens_entrada=len(tit_p),
                )
                ed_p, meta = _extrair_parte_unica_v7(
                    doc_p,
                    programa=programa,
                    gerenciador_gemini=gerenciador_gemini,
                    schema=schema,
                    prompt_base=prompt_p,
                    idioma=idioma,
                    usa_agenda=usa_agenda,
                    usa_quiz=usa_quiz,
                    usa_mercado=usa_mercado,
                    modelos_ef=modelos_ef,
                    timeout_ef=timeout_ef,
                    max_retries=max_retries,
                    meta=meta,
                )
                if ed_p is None:
                    logger.warning(
                        f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): falha na parte {idx_p + 1}/{len(partes_validas)} "
                        f"({escape(meta.get('motivo_erro') or '')}) — acionando legado v6.x.[/yellow]"
                    )
                    return None, meta
                edicoes_partes.append(ed_p)
            ed_fundida = fundir_edicoes_estruturadas_v7(edicoes_partes, idioma=idioma)
            meta["sucesso"] = True
            meta["materias"] = len(ed_fundida.materias)
            meta["giro"] = len(ed_fundida.giro_rapido)
            return ed_fundida, meta

        titulos_entrada = extrair_titulos_entrada_v7(conteudo, programa=programa)
        prompt_base = montar_prompt_extracao_v7(
            programa,
            categorias_giro=cats,
            contexto_edicao_anterior=contexto_edicao_anterior,
            cfg_triagem=cfg_triagem,
            chave_fonte=chave_fonte,
            chaves_fontes=chaves_fontes,
            incluir_agenda=usa_agenda,
            incluir_quiz=usa_quiz,
            incluir_mercado=usa_mercado,
            idioma=idioma,
            data_ancora_iso=data_ancora_iso,
            multi_edicao=eh_multi,
            qtd_itens_entrada=len(titulos_entrada),
        )
        ed_unica, meta = _extrair_parte_unica_v7(
            conteudo,
            programa=programa,
            gerenciador_gemini=gerenciador_gemini,
            schema=schema,
            prompt_base=prompt_base,
            idioma=idioma,
            usa_agenda=usa_agenda,
            usa_quiz=usa_quiz,
            usa_mercado=usa_mercado,
            modelos_ef=modelos_ef,
            timeout_ef=timeout_ef,
            max_retries=max_retries,
            meta=meta,
        )
        if ed_unica is None:
            logger.warning(
                f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): "
                f"{escape(meta.get('motivo_erro') or 'falha')} — acionando legado v6.x.[/yellow]"
            )
        return ed_unica, meta
    except Exception as exc:
        meta["motivo_erro"] = f"{type(exc).__name__}: {str(exc)[:140]}"
        logger.warning(
            f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): {escape(meta['motivo_erro'])} — acionando legado v6.x.[/yellow]"
        )
        return None, meta
