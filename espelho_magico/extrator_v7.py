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


class QuizV7(BaseModel):
    """Bloco opcional de quiz factual (ex.: `Curiosidade do Dia`)."""

    titulo: str | None = None
    pergunta: str = Field(..., min_length=1)
    opcoes: list[str] = Field(default_factory=list)
    resposta: str | None = None
    explicacao: str | None = None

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
        return _limpar_lista_strings(v, limite=6)


class EdicaoEstruturadaV7(BaseModel):
    """Documento estruturado retornado pelo Gemini na extração `v7.0-alpha`."""

    data_cabecalho: str = ""
    materias: list[MateriaV7] = Field(default_factory=list)
    giro_rapido: list[ItemGiroV7] = Field(default_factory=list)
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


def construir_response_schema_gemini(
    categorias_giro: list[str] | None = None,
    *,
    incluir_agenda: bool = False,
    incluir_quiz: bool = False,
    titulo_agenda: str = "Agenda",
) -> dict[str, Any]:
    """Constrói `response_schema` OpenAPI inline 100% compatível com `google-genai`.

    Omite `agenda` e `quiz` quando o programa não prevê esses quadros na configuração,
    eliminando alucinação de quizzes inventados ou blocos de agenda fora de escopo.
    Não usa `$defs`, `$ref`, `anyOf`/`oneOf` nem `additionalProperties` (evita HTTP 400).
    """
    cat_prop: dict[str, Any] = {
        "type": "STRING",
        "nullable": True,
        "description": "Categoria temática permitida para o programa.",
    }
    cats_limpas = [str(c).strip() for c in (categorias_giro or []) if str(c).strip()]
    if cats_limpas:
        cat_prop["enum"] = list(dict.fromkeys(cats_limpas))

    subsecao_schema: dict[str, Any] = {
        "type": "OBJECT",
        "properties": {
            "titulo": {"type": "STRING", "description": "Subtítulo factual direto (sem # e sem pontuação final)."},
            "paragrafos": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Parágrafos jornalísticos completos em 3ª pessoa.",
            },
            "bullets": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Lista curta opcional APENAS para itens não repetidos nos parágrafos (máx. 6).",
            },
        },
        "required": ["titulo", "paragrafos"],
    }

    materia_schema: dict[str, Any] = {
        "type": "OBJECT",
        "properties": {
            "titulo": {"type": "STRING", "description": "Manchete factual descritiva em PT-BR (sem # e sem pontuação final)."},
            "contexto_anterior": {
                "type": "STRING",
                "nullable": True,
                "description": "Opcional: conexão breve com edição anterior apenas se citada na entrada.",
            },
            "paragrafos": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Parágrafos completos da matéria principal, preservando 100% dos fatos e números.",
            },
            "bullets": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Deixe vazio (`[]`) na prosa comum; use só para elencar itens distintos que NÃO repitam os parágrafos.",
            },
            "subsecoes": {
                "type": "ARRAY",
                "items": subsecao_schema,
                "description": "Subtópicos estritamente subordinados a ESTA matéria (nunca pauta independente).",
            },
        },
        "required": ["titulo", "paragrafos"],
    }

    giro_item_schema: dict[str, Any] = {
        "type": "OBJECT",
        "properties": {
            "categoria": cat_prop,
            "rotulo": {"type": "STRING", "description": "Sujeito curto (empresa, obra, jogo, clube ou pessoa)."},
            "texto": {"type": "STRING", "description": "Resumo factual de 1–2 frases com fato ou número concreto."},
        },
        "required": ["rotulo", "texto"],
    }

    props: dict[str, Any] = {
        "data_cabecalho": {
            "type": "STRING",
            "description": "Data por extenso da edição (ex.: '25 de dezembro de 2026').",
        },
        "materias": {
            "type": "ARRAY",
            "items": materia_schema,
            "description": "Matérias principais independentes ([PRIORIDADE: DESTAQUE] ou pautas centrais).",
        },
        "giro_rapido": {
            "type": "ARRAY",
            "items": giro_item_schema,
            "description": "Notas rápidas atômicas ([PRIORIDADE: GIRO RÁPIDO]), sem repetir matérias acima.",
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
            "properties": {
                "titulo": {"type": "STRING", "nullable": True},
                "pergunta": {"type": "STRING"},
                "opcoes": {"type": "ARRAY", "items": {"type": "STRING"}},
                "resposta": {"type": "STRING", "nullable": True},
                "explicacao": {"type": "STRING", "nullable": True},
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


def montar_prompt_extracao_v7(
    programa: str,
    *,
    categorias_giro: list[str] | None = None,
    contexto_edicao_anterior: str = "",
    cfg_triagem: dict[str, Any] | None = None,
    chave_fonte: str = "",
    incluir_agenda: bool = False,
    incluir_quiz: bool = False,
    qtd_itens_entrada: int = 0,
) -> str:
    """Monta prompt enxuto para extração estruturada JSON v7.1-alpha em PT-BR."""
    cats_txt = ", ".join(categorias_giro) if categorias_giro else "categoria temática do programa"
    dica_prog = ""
    if chave_fonte:
        dica_prog = str((getattr(config, "DICAS_POR_PREFIXO", None) or {}).get(chave_fonte, "") or "").strip()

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
    if not incluir_quiz and not incluir_agenda:
        bloco_quadros = "\n- SEM QUIZ E SEM AGENDA: este programa NÃO possui quadro de quiz nem agenda; jamais invente perguntas/quizzes."
    elif not incluir_quiz:
        bloco_quadros = "\n- SEM QUIZ: este programa NÃO possui quiz; jamais invente perguntas de múltipla escolha."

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

    bloco_dica = f"\n- Foco editorial do programa ({programa}): {dica_prog}" if dica_prog else ""

    return (
        f"Você é o Espelho Mágico (v7.1-alpha), extrator jornalístico estruturado 100% em PORTUGUÊS DO BRASIL para o programa '{programa}'.\n"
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
        "3. FIDELIDADE TOTAL E ZERO BULLETS REPETITIVOS: preserve 100% dos fatos, números, percentuais, moedas (US$/R$), datas, nomes próprios, obras e ressalvas "
        "(\"suspeito\", \"teria\", \"segundo relatos\", \"alega\", \"pode chegar a\", \"sem anúncio oficial\"). "
        "PROIBIDO preencher `bullets[]` em `materias[]`/`subsecoes[]` repetindo fatos, números ou datas já escritos nos `paragrafos[]` acima — "
        "mantenha `bullets: []` vazio na prosa comum. Nunca invente números, vínculos de clube/cargo nem negrite números isolados (**404**). "
        "Em parágrafos com 2+ clubes ou empresas da mesma região, proibido usar epíteto ambíguo ('o clube paulista', 'o time carioca') — repita o nome explícito.\n"
        "4. HIERARQUIA REAL (`materias[]` vs `subsecoes[]`), FUSÃO DE MESMA OBRA E AGRUPAMENTO DE LISTAS: cada pauta independente vira um objeto próprio em `materias[]`. "
        "NUNCA crie outra matéria separada de 1–2 linhas sobre a MESMA obra, franquia, jogo, clube ou empresa já coberta em uma matéria principal "
        "(ex.: nota curta sobre exibição de Harry Potter no Brasil deve entrar como parágrafo final da matéria principal de Harry Potter). "
        "Use `subsecoes[]` SOMENTE para desdobramentos extensos subordinados àquela mesma matéria (nunca aninhe notícia de outro assunto/jogo/obra). "
        "Em listas/cronogramas extensos dentro de uma matéria (ex.: próximos lançamentos), agrupe em no máximo 4–6 parágrafos coesos "
        "por janela/tema (ex.: 2027, 2028, sem data) em vez de empilhar 10+ parágrafos isolados de 1 frase.\n"
        "5. GIRO RÁPIDO (`giro_rapido[]`): cada item DEVE ter `rotulo` curto (empresa/jogo/filme/clube/pessoa) e `texto` completo em PT-BR (1–2 frases), "
        f"classificado em `categoria` usando EXCLUSIVAMENTE uma destas opções não sobrepostas: [{cats_txt}]. NUNCA repita em `giro_rapido` assunto/obra já coberto em `materias[]`.\n"
        "6. TRAVA ANTI-TEASE OCO (PARA `materias[]` E `giro_rapido[]`): DESCARTE apenas itens ocos quando nem título nem corpo "
        "revelarem o sujeito/fato central ou quando apenas mencionarem levantamento/ranking/lista SEM informar "
        "ao menos um número concreto do resultado ou os nomes reais dos citados (ex.: 'uma atriz' sem nomear, 'um acessório especial' "
        "sem dizer qual é, 'estima os gastos' sem dizer quanto, 'cinco jogadores evoluíram' sem nomear nenhum). "
        "Notícias legítimas com sujeito e ação concretos (anúncios, patches, jogo grátis, declarações, estreias) mesmo sem números SÃO VÁLIDAS e devem ser extraídas.\n"
        "7. ZERO RUÍDO: descarte anúncios, cupons, ofertas, autopromoção, enquetes de audiência, quizzes visuais ou dependentes de link externo e links órfãos. "
        "Não use termos banidos na prosa (\"bastidores\", \"mecanismo\", \"ecossistema\", \"mitigar\") fora de citações literais."
        f"{bloco_quadros}{bloco_escopo_estrito}{bloco_triagem}{bloco_dica}{bloco_anterior}"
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


def validar_qualidade_edicao_v7(
    edicao: EdicaoEstruturadaV7,
    idioma: str = "pt",
    *,
    titulos_entrada: list[str] | None = None,
) -> list[str]:
    """Valida pós-JSON idioma PT-BR, ausência de frases truncadas e cobertura mínima de itens triados."""
    problemas: list[str] = []
    eh_pt = not str(idioma or "pt").strip().lower().startswith("en")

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

    # 1) Checagem de idioma EN vazado em programa PT-BR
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

    # 2) Checagem de frases truncadas (sem pontuação final ou terminadas em '...')
    min_trunc = max(1, int(getattr(config, "EXTRACAO_V7_MIN_TRUNCADOS_REJEITAR", 2)))
    truncados = [b for b in blocos_texto if _texto_parece_truncado(b)]
    if len(truncados) >= min_trunc or (len(blocos_texto) <= 3 and len(truncados) >= 1):
        amostra = truncados[0][-45:] if truncados else ""
        problemas.append(f"frases_truncadas ({len(truncados)}/{len(blocos_texto)}; ex.: '{amostra}')")

    # 3) Guarda contra descarte silencioso de itens triados (ex.: 9 entradas -> 3 itens / 1,8 KB).
    entradas = list(titulos_entrada or [])
    min_in_cob = max(3, int(getattr(config, "EXTRACAO_V7_MIN_ITENS_ENTRADA_COBERTURA", 5)))
    if len(entradas) >= min_in_cob:
        min_ratio = float(getattr(config, "EXTRACAO_V7_MIN_COBERTURA_RATIO", 0.60))
        min_chars_6 = max(500, int(getattr(config, "EXTRACAO_V7_MIN_CHARS_SAIDA_6_ENTRADAS", 2200)))
        total_saida = materias_validas + len(edicao.giro_rapido)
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


def _strip_fences(raw: str) -> str:
    txt = str(raw or "").strip()
    m = _RE_CERCA_JSON.match(txt)
    return m.group(1).strip() if m else txt


def extrair_edicao_estruturada_v7(
    conteudo: str,
    *,
    programa: str,
    gerenciador_gemini: Any,
    categorias_giro: list[str] | None = None,
    contexto_edicao_anterior: str = "",
    cfg_triagem: dict[str, Any] | None = None,
    chave_fonte: str = "",
    idioma: str = "pt",
    timeout_override: int | None = None,
    modelos: list[str] | None = None,
    incluir_agenda: bool | None = None,
    incluir_quiz: bool | None = None,
) -> tuple[EdicaoEstruturadaV7 | None, dict[str, Any]]:
    """Executa extração estruturada via `response_schema`, valida qualidade/cobertura pós-JSON e faz retry antes do fallback."""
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
    if str(idioma or "pt").strip().lower().startswith("en"):
        meta["motivo_erro"] = "idioma_en_isolado_no_legado"
        return None, meta
    if gerenciador_gemini is None or not hasattr(gerenciador_gemini, "gerar_json"):
        meta["motivo_erro"] = "gerenciador_gemini_indisponivel"
        return None, meta

    try:
        cats = list(categorias_giro) if categorias_giro is not None else obter_categorias_giro_programa(programa)
        usa_agenda = config.programa_v7_usa_agenda(programa) if incluir_agenda is None else bool(incluir_agenda)
        usa_quiz = config.programa_v7_usa_quiz(programa) if incluir_quiz is None else bool(incluir_quiz)
        tit_agenda = config.titulo_agenda_programa_v7(programa)
        schema = construir_response_schema_gemini(
            cats,
            incluir_agenda=usa_agenda,
            incluir_quiz=usa_quiz,
            titulo_agenda=tit_agenda,
        )
        problemas_schema = validar_schema_gemini_limpo(schema)
        if problemas_schema:
            meta["motivo_erro"] = f"schema_invalido:{','.join(problemas_schema[:3])}"
            logger.warning(
                f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): schema com chaves proibidas ({escape(meta['motivo_erro'])}).[/yellow]"
            )
            return None, meta

        titulos_entrada = extrair_titulos_entrada_v7(conteudo, programa=programa)
        meta["itens_entrada"] = len(titulos_entrada)

        prompt_base = montar_prompt_extracao_v7(
            programa,
            categorias_giro=cats,
            contexto_edicao_anterior=contexto_edicao_anterior,
            cfg_triagem=cfg_triagem,
            chave_fonte=chave_fonte,
            incluir_agenda=usa_agenda,
            incluir_quiz=usa_quiz,
            qtd_itens_entrada=len(titulos_entrada),
        )
        timeout_ef = (
            int(timeout_override)
            if timeout_override is not None
            else int(getattr(config, "EXTRACAO_V7_TIMEOUT", config.GEMINI_TIMEOUT))
        )
        modelos_ef = list(modelos) if modelos else list(getattr(config, "GEMINI_MODELS", None) or [])
        max_retries = max(0, int(getattr(config, "EXTRACAO_V7_MAX_RETRIES_QUALIDADE", 1)))

        prompt_atual = prompt_base
        for tentativa in range(max_retries + 1):
            meta["tentativas"] = tentativa + 1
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
                logger.warning(
                    f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): resposta JSON vazia — acionando legado v6.x.[/yellow]"
                )
                return None, meta

            dados = json.loads(limpo)
            edicao = EdicaoEstruturadaV7.model_validate(dados)
            # Defesa em profundidade: descarta quadros desabilitados para o programa mesmo se vierem no JSON.
            if not usa_agenda:
                edicao.agenda = []
            if not usa_quiz:
                edicao.quiz = None

            # Exige conteúdo editorial real (ao menos 1 matéria com texto ou 1 item de giro).
            materias_validas = [
                m for m in edicao.materias
                if m.paragrafos or m.bullets or any(s.paragrafos or s.bullets for s in m.subsecoes)
            ]
            if not materias_validas and not edicao.giro_rapido:
                meta["motivo_erro"] = "edicao_vazia"
                logger.warning(
                    f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): JSON válido porém sem matérias/giro — acionando legado v6.x.[/yellow]"
                )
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
                        "\nCOBERTURA OBRIGATÓRIA: você omitiu notícias válidas da entrada! Inclua em `materias[]` ou "
                        "`giro_rapido[]` TODAS as notícias factuais abaixo (só omita se for 100% cupom comercial ou tease sem sujeito):\n"
                        f"{lista_falt}"
                    )
                prompt_atual = (
                    f"{prompt_base}\n\n"
                    f"CORREÇÃO OBRIGATÓRIA (tentativa {tentativa + 2}): sua resposta anterior foi REJEITADA por: {motivo_q}. "
                    "Reescreva 100% dos títulos, parágrafos e notas do giro em PORTUGUÊS DO BRASIL (mantendo apenas nomes próprios, "
                    "CVEs e termos técnicos como RCE/backdoor/X25519) e garanta que TODA frase seja completa e termine com '.', '!' ou '?' "
                    f"(jamais copie trechos cortados do RSS).{extra_cob}"
                )
                continue

            # Após esgotar retry: se o único problema for cobertura moderada (acima do piso severo) ou sem fallback legado,
            # emite aviso explícito listando os itens descartados; se for descarte severo (ex.: 3/9), aciona fallback legado v6.x.
            erros_duros = [p for p in problemas_qual if not p.startswith("cobertura_baixa_v7")]
            total_saida = len(materias_validas) + len(edicao.giro_rapido)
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
            logger.warning(
                f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): qualidade/cobertura rejeitada após retry "
                f"({escape(motivo_q)}; descartados: {escape(lista_desc_log)}) — acionando legado v6.x.[/yellow]"
            )
            return None, meta
        return None, meta
    except Exception as exc:
        meta["motivo_erro"] = f"{type(exc).__name__}: {str(exc)[:140]}"
        logger.warning(
            f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): {escape(meta['motivo_erro'])} — acionando legado v6.x.[/yellow]"
        )
        return None, meta
