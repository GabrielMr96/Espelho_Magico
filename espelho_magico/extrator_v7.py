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
import re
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


def construir_response_schema_gemini(categorias_giro: list[str] | None = None) -> dict[str, Any]:
    """Constrói `response_schema` OpenAPI inline 100% compatível com `google-genai`.

    Não usa `$defs`, `$ref`, `anyOf`/`oneOf` nem `additionalProperties`, evitando
    rejeições HTTP 400 na Gemini Developer API.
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
                "description": "Lista curta opcional (máx. 6 itens concretos).",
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
                "description": "Bullets opcionais da matéria (máx. 6 itens concretos; nunca tabela).",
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

    agenda_item_schema: dict[str, Any] = {
        "type": "OBJECT",
        "properties": {
            "dia_label": {"type": "STRING", "description": "Dia explícito (ex.: 'Sexta-feira (25/12) — Noite')."},
            "itens": {"type": "ARRAY", "items": {"type": "STRING"}},
        },
        "required": ["dia_label", "itens"],
    }

    quiz_schema: dict[str, Any] = {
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
        "properties": {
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
            "agenda": {
                "type": "ARRAY",
                "items": agenda_item_schema,
                "description": "Agenda opcional com dia explícito por bloco.",
            },
            "quiz": quiz_schema,
        },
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


def montar_prompt_extracao_v7(
    programa: str,
    *,
    categorias_giro: list[str] | None = None,
    contexto_edicao_anterior: str = "",
    cfg_triagem: dict[str, Any] | None = None,
    chave_fonte: str = "",
) -> str:
    """Monta prompt enxuto para extração estruturada JSON v7.0-alpha em PT-BR."""
    cats_txt = ", ".join(categorias_giro) if categorias_giro else "categoria temática do programa"
    dica_prog = ""
    if chave_fonte:
        dica_prog = str((getattr(config, "DICAS_POR_PREFIXO", None) or {}).get(chave_fonte, "") or "").strip()

    bloco_triagem = ""
    if isinstance(cfg_triagem, dict):
        mx_d = int(cfg_triagem.get("max_destaques", 5))
        mx_g = int(cfg_triagem.get("max_giro_items", 7))
        bloco_triagem = (
            f"\n- Limites RSS: até {mx_d} matérias em `materias[]` (apenas itens `[PRIORIDADE: DESTAQUE]`) "
            f"e até {mx_g} itens em `giro_rapido[]` (apenas `[PRIORIDADE: GIRO RÁPIDO]`)."
        )

    bloco_anterior = ""
    if contexto_edicao_anterior:
        bloco_anterior = (
            "\n- Contexto da edição anterior (NÃO repita pautas sem fato novo; se houver atualização real, "
            f"conecte objetivamente):\n{contexto_edicao_anterior[:1200]}"
        )

    bloco_dica = f"\n- Foco editorial do programa ({programa}): {dica_prog}" if dica_prog else ""

    return (
        f"Você é o Espelho Mágico (v7.0-alpha), extrator jornalístico estruturado em PORTUGUÊS DO BRASIL para o programa '{programa}'.\n"
        "Converta <documento_entrada> em JSON estritamente aderente ao `response_schema` fornecido.\n\n"
        "REGRAS INEGOCIÁVEIS:\n"
        "1. FIDELIDADE TOTAL: preserve 100% dos fatos, números, percentuais, moedas (US$/R$), datas, nomes próprios, obras e ressalvas "
        "(\"suspeito\", \"teria\", \"segundo relatos\", \"alega\"). Nunca invente números, vínculos de clube/cargo nem negrite números isolados (**404**).\n"
        "2. 100% PORTUGUÊS DO BRASIL: traduza fontes em inglês naturalmente para PT-BR, sem code-switching. Use 3ª pessoa jornalística.\n"
        "3. HIERARQUIA REAL (`materias[]` vs `subsecoes[]`): cada pauta independente vira um objeto próprio em `materias[]`. "
        "Use `subsecoes[]` SOMENTE para desdobramentos diretos subordinados àquela mesma matéria (nunca aninhe notícia de outro assunto/jogo/obra). "
        "Nunca crie matéria ou subseção sem parágrafos/bullets concretos.\n"
        "4. GIRO RÁPIDO (`giro_rapido[]`): cada item DEVE ter `rotulo` curto (empresa/jogo/filme/clube/pessoa) e `texto` concreto (1–2 frases), "
        f"classificado em `categoria` usando uma destas opções: [{cats_txt}]. NUNCA repita em `giro_rapido` assunto já coberto em `materias[]`.\n"
        "5. TRAVA ANTI-TEASE OCO (CRÍTICA): OMITA qualquer nota ou item de `giro_rapido` quando a fonte apenas mencionar um levantamento, "
        "ranking, lista ou dispersão de nomes/valores SEM informar ao menos um número concreto do resultado ou os nomes reais dos citados "
        "(ex.: 'estima os gastos' sem dizer quanto; 'cinco jogadores evoluíram' sem nomear nenhum).\n"
        "6. ZERO RUÍDO: descarte anúncios, cupons, ofertas, autopromoção, enquetes de audiência, quizzes visuais sem resposta objetiva e links órfãos. "
        "Não use termos banidos na prosa (\"bastidores\", \"mecanismo\", \"ecossistema\", \"mitigar\") fora de citações literais."
        f"{bloco_triagem}{bloco_dica}{bloco_anterior}"
    )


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
) -> tuple[EdicaoEstruturadaV7 | None, dict[str, Any]]:
    """Executa extração estruturada via `response_schema` e valida com Pydantic (fail-open).

    Retorna `(edicao_validada, meta)`. Em qualquer falha (API, JSON, schema ou edição vazia),
    registra log estruturado e devolve `(None, meta)` para disparo do fallback legado `v6.x`.
    """
    meta: dict[str, Any] = {
        "sucesso": False,
        "modelo": "",
        "motivo_erro": "",
        "materias": 0,
        "giro": 0,
    }
    if str(idioma or "pt").strip().lower().startswith("en"):
        meta["motivo_erro"] = "idioma_en_isolado_no_legado"
        return None, meta
    if gerenciador_gemini is None or not hasattr(gerenciador_gemini, "gerar_json"):
        meta["motivo_erro"] = "gerenciador_gemini_indisponivel"
        return None, meta

    try:
        cats = list(categorias_giro) if categorias_giro is not None else obter_categorias_giro_programa(programa)
        schema = construir_response_schema_gemini(cats)
        problemas_schema = validar_schema_gemini_limpo(schema)
        if problemas_schema:
            meta["motivo_erro"] = f"schema_invalido:{','.join(problemas_schema[:3])}"
            logger.warning(
                f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): schema com chaves proibidas ({escape(meta['motivo_erro'])}).[/yellow]"
            )
            return None, meta

        prompt_sys = montar_prompt_extracao_v7(
            programa,
            categorias_giro=cats,
            contexto_edicao_anterior=contexto_edicao_anterior,
            cfg_triagem=cfg_triagem,
            chave_fonte=chave_fonte,
        )
        timeout_ef = (
            int(timeout_override)
            if timeout_override is not None
            else int(getattr(config, "EXTRACAO_V7_TIMEOUT", config.GEMINI_TIMEOUT))
        )
        modelos_ef = list(modelos) if modelos else list(getattr(config, "GEMINI_MODELS", None) or [])

        texto_raw, modelo_usado = gerenciador_gemini.gerar_json(
            conteudo,
            prompt_sys,
            modelos=modelos_ef,
            temperature=0.1,
            timeout_override=timeout_ef,
            preferir_leve=False,
            abortar_em_429_total=False,
            rotulo_log=f"ExtratorV7({programa})",
            response_schema=schema,
            max_output_tokens=getattr(config, "GEMINI_MAX_OUTPUT_TOKENS", None),
        )
        meta["modelo"] = modelo_usado or ""
        limpo = _strip_fences(texto_raw)
        if not limpo:
            meta["motivo_erro"] = "resposta_vazia"
            logger.warning(
                f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): resposta JSON vazia — acionando legado v6.x.[/yellow]"
            )
            return None, meta

        dados = json.loads(limpo)
        edicao = EdicaoEstruturadaV7.model_validate(dados)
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

        meta["sucesso"] = True
        meta["materias"] = len(materias_validas)
        meta["giro"] = len(edicao.giro_rapido)
        return edicao, meta
    except Exception as exc:
        meta["motivo_erro"] = f"{type(exc).__name__}: {str(exc)[:140]}"
        logger.warning(
            f"[yellow]⚠ extrator_v7_fallback ({escape(programa)}): {escape(meta['motivo_erro'])} — acionando legado v6.x.[/yellow]"
        )
        return None, meta
