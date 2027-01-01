# -*- coding: utf-8 -*-
"""Classificador de triagem editorial pré-extração em lote (v6.15).

Faz 1 chamada JSON enxuta por lote (com cache SHA-256 e fallback determinístico)
para avaliar escopo, evergreen, agrupamento por `evento_key`, `dono_sugerido` PT-BR
e `destaque_score` antes da extração completa.
"""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config
from .log import escape, logger

_RE_CERCA_JSON = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.S | re.I)
_RE_TAGS_HTML = re.compile(r"<[^>]+>")


@dataclass
class ItemTriagemClassificado:
    id: str
    escopo_ok: bool = True
    motivo_escopo: str = ""
    evergreen: bool = False
    evento_key: str = ""
    dono_sugerido: str | None = None
    destaque_score: int = 5
    complemento_util: bool = False
    duplicata_recente: bool = False
    continuacao_nova: bool = False


@dataclass
class ResultadoTriagem:
    programa: str
    idioma: str
    classificacoes: dict[str, ItemTriagemClassificado] = field(default_factory=dict)
    fallback_acionado: bool = False
    motivo_fallback: str = ""
    chamadas_llm: int = 0
    cache_hits: int = 0


def _norm_ascii(texto: str) -> str:
    sem = "".join(
        ch for ch in unicodedata.normalize("NFKD", str(texto or "").lower())
        if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", sem).strip()


def _slug_evento(valor: str) -> str:
    base = _norm_ascii(valor)
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")
    return base[:64]


def _limpar_texto_lead(raw: str, max_chars: int) -> str:
    txt = _RE_TAGS_HTML.sub(" ", str(raw or ""))
    txt = html_lib.unescape(txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    if len(txt) > max_chars:
        return txt[:max_chars].rstrip(" ,;:") + "..."
    return txt


_RE_DESFECHO_EVENTO_TRIAGEM = re.compile(
    r"\b(?:vence[mu]?|bate[mu]?|derrota[mu]?|goleia[mu]?|atropela[mu]?|elimina[mu]?|supera[mu]?|"
    r"campe[ãa]o|conquista[mu]?|vira[mu]?|\d+\s*[x×]\s*\d+|\d+\s+a\s+\d+|"
    r"beats?|defeats?|routs?|eliminates?|clinches?)\b",
    re.I,
)
_RE_PREVIA_EVENTO_TRIAGEM = re.compile(
    r"\b(?:previa|escalacao|escala|escalam|enfrenta|enfrentam|encara|encaram|recebe|visita|"
    r"duelo|agenda|onde\s+assistir|expectativa|preview|lineup|matchup|faces?|vs\.?)\b",
    re.I,
)
_STOPWORDS_ENT_TRIAGEM = frozenset({
    "para", "pela", "pelo", "como", "mais", "sobre", "entre", "apos", "antes", "contra",
    "com", "sem", "uma", "dos", "das", "jogo", "jogos", "time", "clube", "duelo",
    "vence", "vencem", "bate", "batem", "derrota", "final", "rodada", "titulares", "decisivo",
    "previa", "escala", "escalam", "enfrenta", "encara", "recebe", "visita", "with", "from",
    "beats", "defeats", "over", "against", "preview", "game", "match",
})


def _eh_desfecho_novo_sobre_previa(
    item: dict[str, Any],
    historico_norm: list[dict[str, str]] | None,
) -> bool:
    """Resgata resultado/placar/desfecho quando `d-1..d-2` trouxe apenas prévia/escalação do mesmo confronto."""
    if not historico_norm:
        return False
    tit = str(item.get("titulo") or item.get("assunto") or "")
    lead = str(item.get("lead") or "")
    alvo_atual = _norm_ascii(f"{tit} {lead[:200]}")
    if not _RE_DESFECHO_EVENTO_TRIAGEM.search(alvo_atual):
        return False
    toks_atual = {
        t for t in re.findall(r"[a-z0-9]{4,}", _norm_ascii(tit))
        if t not in _STOPWORDS_ENT_TRIAGEM and not t.isdigit()
    }
    if not toks_atual:
        return False
    sobrepostos = []
    for h in historico_norm:
        h_txt = _norm_ascii(f"{h.get('titulo', '')} {h.get('entidades', '')} {h.get('resumo', '')}")
        h_toks = set(re.findall(r"[a-z0-9]{4,}", h_txt))
        comuns = toks_atual & h_toks
        if len(comuns) >= 2 or (len(toks_atual) == 1 and comuns):
            sobrepostos.append(h_txt)
    if not sobrepostos:
        return False
    return all(
        (not _RE_DESFECHO_EVENTO_TRIAGEM.search(ht)) or bool(_RE_PREVIA_EVENTO_TRIAGEM.search(ht))
        for ht in sobrepostos
    )


def _eh_programa_en(programa: str, idioma: str) -> bool:
    if str(idioma or "pt").strip().lower().startswith("en"):
        return True
    p_norm = _norm_ascii(programa)
    return "out of order dispatch" in p_norm


def _carregar_prompt_triagem(caminho_prompt: Path | str | None = None) -> str:
    p = Path(caminho_prompt) if caminho_prompt else (config.PROMPTS_DIR / "triagem_lote.md")
    return p.read_text(encoding="utf-8")


def _cfg_triagem_efetiva(cfg_override: dict[str, Any] | None = None) -> dict[str, Any]:
    base = dict(getattr(config, "TRIAGEM_LLM_LOTE", None) or {})
    if isinstance(cfg_override, dict):
        base.update(cfg_override)
    base.setdefault("ativo", True)
    base.setdefault("versao_schema", "v1")
    base.setdefault("fallback_deterministico", True)
    base.setdefault("usar_cache", True)
    base.setdefault("diretorio_cache", ".cache_triagem_lote")
    base.setdefault("max_itens_por_chamada", 35)
    base.setdefault("max_historico_recente_itens", 45)
    base.setdefault("tamanho_lead_chars", 240)
    base.setdefault("timeout_s", 45)
    base.setdefault("preferir_leve", True)
    base.setdefault("destaque_score_min_destaque", 6)
    base.setdefault(
        "respeitar_evergreen_programas",
        list(getattr(config, "PROGRAMAS_COM_FILTRO_EVERGREEN", None) or []),
    )
    base.setdefault("excluir_programas", [])
    base.setdefault(
        "programas_ptbr_arbitraveis",
        [
            "Controle Quebrado",
            "Pipoca Vencida",
            "Hackeando o Problema",
            "Ata de Reunião",
            "Alucinação Sintética",
        ],
    )
    return base


def _normalizar_historico_recente(
    itens_recentes: list[dict[str, Any]] | None,
    limite: int = 45,
) -> list[dict[str, str]]:
    """Compacta manchetes `##` e bullets do `Giro Rápido` de `d-1..d-2` para dedup cross-language sem inflar tokens."""
    if not itens_recentes:
        return []
    # Reserva fatia mínima para bullets do Giro para que edições longas nunca expulsem notas curtas de ontem.
    secoes_in = [it for it in itens_recentes if isinstance(it, dict) and it.get("origem") != "bullet"]
    bullets_in = [it for it in itens_recentes if isinstance(it, dict) and it.get("origem") == "bullet"]
    cota_bullets = min(len(bullets_in), max(12, limite // 2))
    cota_secoes = max(0, limite - cota_bullets)
    ordenados = secoes_in[:cota_secoes] + bullets_in[:cota_bullets]
    if len(ordenados) < limite:
        restantes = secoes_in[cota_secoes:] + bullets_in[cota_bullets:]
        ordenados.extend(restantes[: limite - len(ordenados)])

    saida: list[dict[str, str]] = []
    vistos: set[str] = set()
    for it in ordenados:
        tit = str(it.get("titulo_secao") or it.get("titulo") or it.get("titulo_ou_sujeito") or "").strip()
        resumo = str(it.get("resumo_1_linha") or it.get("texto_resumo") or it.get("resumo") or "").strip()
        ents = str(it.get("entidades_chave") or it.get("entidades") or "").strip()
        eh_bullet = it.get("origem") == "bullet"
        if not tit and not resumo:
            continue
        # Em bullets do Giro, o rótulo isolado pode ser genérico ou curto ('Cinema', 'Anything But Ghosts');
        # inclui o resumo factual para que a triagem reconheça tanto o título da obra quanto os atores/fato.
        if eh_bullet and resumo:
            tit_norm = _norm_ascii(tit)
            res_norm = _norm_ascii(resumo)
            if tit and tit_norm not in res_norm:
                tit_efetivo = f"[Giro] {tit}: {resumo[:120]}"
            else:
                tit_efetivo = f"[Giro] {resumo[:135]}"
        else:
            tit_efetivo = tit or resumo[:140]
        chave = _norm_ascii(f"{tit} {resumo[:80]}" if eh_bullet else tit_efetivo)
        if not chave or chave in vistos:
            continue
        vistos.add(chave)
        registro: dict[str, str] = {"titulo": tit_efetivo[:160], "entidades": ents[:140]}
        if resumo and not eh_bullet:
            registro["resumo"] = resumo[:120]
        saida.append(registro)
        if len(saida) >= limite:
            break
    return saida


def _chave_cache_lote(
    versao_schema: str,
    prompt_sistema: str,
    programa: str,
    idioma: str,
    itens_norm: list[dict[str, str]],
    historico_norm: list[dict[str, str]] | None = None,
) -> str:
    sha_prompt = hashlib.sha256(prompt_sistema.encode("utf-8")).hexdigest()[:16]
    payload: dict[str, Any] = {
        "v": versao_schema,
        "p": sha_prompt,
        "prog": _norm_ascii(programa),
        "lang": idioma,
        "itens": [
            {
                "id": it["id"],
                "titulo": it["titulo"],
                "lead": it["lead"],
                "data": it["data"],
            }
            for it in itens_norm
        ],
    }
    if historico_norm:
        payload["hist"] = historico_norm
    bruto = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(bruto.encode("utf-8")).hexdigest()


def _ler_cache_lote(dir_cache: Path, chave: str) -> str | None:
    arq = dir_cache / f"{chave}.json"
    if not arq.is_file():
        return None
    try:
        return arq.read_text(encoding="utf-8")
    except Exception:
        return None


def _salvar_cache_lote(dir_cache: Path, chave: str, conteudo_raw: str) -> None:
    try:
        dir_cache.mkdir(parents=True, exist_ok=True)
        arq = dir_cache / f"{chave}.json"
        tmp = arq.with_suffix(".json.tmp")
        tmp.write_text(conteudo_raw, encoding="utf-8")
        tmp.replace(arq)
    except Exception:
        pass


def _strip_markdown_fences(texto: str) -> str:
    bruto = str(texto or "").strip()
    m = _RE_CERCA_JSON.match(bruto)
    if m:
        return m.group(1).strip()
    return bruto


def _parsear_e_validar_lote(
    resposta_raw: str,
    ids_esperados: list[str],
    programa: str,
    idioma: str,
    programas_arbitraveis: list[str],
) -> dict[str, ItemTriagemClassificado]:
    limpo = _strip_markdown_fences(resposta_raw)
    if not limpo:
        raise ValueError("Resposta vazia na triagem em lote.")
    dados = json.loads(limpo)
    if not isinstance(dados, dict) or not isinstance(dados.get("itens"), list):
        raise ValueError("JSON de triagem sem lista 'itens'.")

    esperados_set = set(ids_esperados)
    vistos: set[str] = set()
    eh_en = _eh_programa_en(programa, idioma)
    mapa_arb = {_norm_ascii(p): str(p).strip() for p in (programas_arbitraveis or []) if str(p).strip()}
    saida: dict[str, ItemTriagemClassificado] = {}

    for obj in dados["itens"]:
        if not isinstance(obj, dict):
            raise ValueError("Item da triagem não é objeto JSON.")
        item_id = obj.get("id")
        if not isinstance(item_id, str) or item_id not in esperados_set:
            raise ValueError(f"ID inválido ou inventado na triagem: {item_id!r}")
        if item_id in vistos:
            raise ValueError(f"ID duplicado na triagem: {item_id!r}")
        vistos.add(item_id)

        escopo_ok = obj.get("escopo_ok")
        evergreen = obj.get("evergreen")
        complemento_util = obj.get("complemento_util")
        if not isinstance(escopo_ok, bool) or not isinstance(evergreen, bool) or not isinstance(complemento_util, bool):
            raise ValueError(f"Campos booleanos inválidos no item {item_id!r}.")
        duplicata_recente = obj.get("duplicata_recente", False)
        continuacao_nova = obj.get("continuacao_nova", False)
        if not isinstance(duplicata_recente, bool) or not isinstance(continuacao_nova, bool):
            raise ValueError(f"Campos duplicata_recente/continuacao_nova inválidos no item {item_id!r}.")

        score = obj.get("destaque_score")
        if isinstance(score, bool) or not isinstance(score, int) or not (1 <= score <= 10):
            raise ValueError(f"destaque_score inválido no item {item_id!r}: {score!r}")

        motivo_escopo = str(obj.get("motivo_escopo") or "").strip()[:160]
        evento_key = _slug_evento(str(obj.get("evento_key") or ""))

        dono_raw = obj.get("dono_sugerido")
        dono_limpo: str | None = None
        if eh_en:
            # Isolamento bidirecional absoluto: programa EN nunca emite/aceita dono_sugerido PT-BR.
            dono_limpo = None
        elif isinstance(dono_raw, str) and dono_raw.strip():
            dono_n = _norm_ascii(dono_raw)
            if "out of order dispatch" in dono_n or dono_n in ("null", "none"):
                dono_limpo = None
            elif dono_n in mapa_arb:
                dono_limpo = mapa_arb[dono_n]
            else:
                dono_limpo = None

        saida[item_id] = ItemTriagemClassificado(
            id=item_id,
            escopo_ok=escopo_ok,
            motivo_escopo=motivo_escopo,
            evergreen=evergreen,
            evento_key=evento_key,
            dono_sugerido=dono_limpo,
            destaque_score=score,
            complemento_util=complemento_util,
            duplicata_recente=duplicata_recente,
            continuacao_nova=continuacao_nova,
        )

    faltantes = esperados_set - vistos
    if faltantes:
        raise ValueError(f"Resposta truncada na triagem; IDs ausentes: {sorted(faltantes)[:5]}")
    return saida


def _invocar_cliente_llm(
    cliente_llm: Any,
    payload_json: str,
    prompt_sistema: str,
    cfg: dict[str, Any],
) -> str:
    if cliente_llm is None:
        raise RuntimeError("cliente_llm ausente")
    if callable(cliente_llm):
        res = cliente_llm(payload_json, prompt_sistema)
        return str(res[0] if isinstance(res, tuple) else (res or ""))
    modelos_cfg = cfg.get("modelos")
    modelos_arg = list(modelos_cfg) if isinstance(modelos_cfg, (list, tuple)) and modelos_cfg else None
    gerador = getattr(cliente_llm, "gerar_json", None)
    if callable(gerador):
        texto, _modelo = gerador(
            payload_json,
            prompt_sistema,
            modelos=modelos_arg,
            temperature=0.0,
            timeout_override=int(cfg.get("timeout_s", 20)),
            preferir_leve=bool(cfg.get("preferir_leve", True)),
            rotulo_log="TriagemLote",
        )
        return str(texto or "")
    gemini_interno = getattr(cliente_llm, "gemini", None)
    gerador_int = getattr(gemini_interno, "gerar_json", None)
    if callable(gerador_int):
        texto, _modelo = gerador_int(
            payload_json,
            prompt_sistema,
            modelos=modelos_arg,
            temperature=0.0,
            timeout_override=int(cfg.get("timeout_s", 20)),
            preferir_leve=bool(cfg.get("preferir_leve", True)),
            rotulo_log="TriagemLote",
        )
        return str(texto or "")
    raise RuntimeError("cliente_llm não suporta gerar_json nem é callable.")


def classificar_lote_triagem(
    programa: str,
    itens: list[dict[str, Any]],
    *,
    idioma: str = "pt",
    cliente_llm: Any = None,
    cfg: dict[str, Any] | None = None,
    modo_offline: bool = False,
    itens_recentes: list[dict[str, Any]] | None = None,
) -> ResultadoTriagem:
    """Classifica um lote de notícias via LLM JSON com validação estrita, cache SHA-256 e fail-open."""
    cfg_ef = _cfg_triagem_efetiva(cfg)
    lang_ef = "en" if _eh_programa_en(programa, idioma) else "pt"
    res = ResultadoTriagem(programa=programa, idioma=lang_ef)

    if not itens:
        return res
    if not cfg_ef.get("ativo", True):
        res.fallback_acionado = True
        res.motivo_fallback = "desativado"
        return res
    excluidos = {_norm_ascii(p) for p in (cfg_ef.get("excluir_programas") or []) if str(p).strip()}
    if _norm_ascii(programa) in excluidos:
        res.fallback_acionado = True
        res.motivo_fallback = "programa_excluido"
        return res
    if modo_offline:
        res.fallback_acionado = True
        res.motivo_fallback = "modo_offline"
        return res
    if cliente_llm is None:
        res.fallback_acionado = True
        res.motivo_fallback = "sem_cliente_llm"
        return res

    try:
        prompt_sistema = _carregar_prompt_triagem()
    except Exception as exc_p:
        logger.warning(f"triagem_lote_fallback ({escape(programa)}): falha ao ler prompt ({escape(str(exc_p))})")
        res.fallback_acionado = True
        res.motivo_fallback = "prompt_ausente"
        return res

    lead_max = max(80, int(cfg_ef.get("tamanho_lead_chars", 240)))
    itens_norm: list[dict[str, str]] = []
    for idx, it in enumerate(itens):
        item_id = str(it.get("id") or f"item_{idx}")
        titulo = str(it.get("titulo") or it.get("assunto") or "").strip()
        lead_raw = it.get("lead") or it.get("conteudo_html") or it.get("texto") or ""
        fonte = str(it.get("fonte") or it.get("remetente") or it.get("url") or "").strip()[:120]
        data_txt = str(it.get("data") or it.get("data_hora") or "").strip()[:60]
        itens_norm.append({
            "id": item_id,
            "titulo": titulo,
            "lead": _limpar_texto_lead(lead_raw, lead_max),
            "fonte": fonte,
            "data": data_txt,
        })

    dir_cache_raw = cfg_ef.get("diretorio_cache") or ".cache_triagem_lote"
    dir_cache = Path(dir_cache_raw)
    if not dir_cache.is_absolute():
        dir_cache = config.BASE_DIR / dir_cache
    usar_cache = bool(cfg_ef.get("usar_cache", True))
    versao_schema = str(cfg_ef.get("versao_schema") or "v1")
    tam_bloco = max(1, int(cfg_ef.get("max_itens_por_chamada", 35)))
    programas_arb = list(cfg_ef.get("programas_ptbr_arbitraveis") or [])

    historico_norm = _normalizar_historico_recente(
        itens_recentes,
        limite=max(10, int(cfg_ef.get("max_historico_recente_itens", 45))),
    )

    for ini in range(0, len(itens_norm), tam_bloco):
        bloco = itens_norm[ini:ini + tam_bloco]
        ids_bloco = [b["id"] for b in bloco]
        chave = _chave_cache_lote(versao_schema, prompt_sistema, programa, lang_ef, bloco, historico_norm=historico_norm)

        resposta_raw = _ler_cache_lote(dir_cache, chave) if usar_cache else None
        veio_cache = resposta_raw is not None
        if veio_cache:
            res.cache_hits += 1
        else:
            payload_obj: dict[str, Any] = {"programa": programa, "idioma": lang_ef, "itens": bloco}
            if historico_norm:
                payload_obj["historico_recente_d1_d2"] = historico_norm
            payload_json = json.dumps(payload_obj, ensure_ascii=False)
            try:
                resposta_raw = _invocar_cliente_llm(cliente_llm, payload_json, prompt_sistema, cfg_ef)
                res.chamadas_llm += 1
            except Exception as exc_llm:
                logger.warning(
                    f"triagem_lote_fallback ({escape(programa)}): erro LLM ({escape(str(exc_llm)[:140])})"
                )
                res.fallback_acionado = True
                res.motivo_fallback = "erro_llm"
                return res

        try:
            classificados = _parsear_e_validar_lote(
                resposta_raw,
                ids_esperados=ids_bloco,
                programa=programa,
                idioma=lang_ef,
                programas_arbitraveis=programas_arb,
            )
        except Exception as exc_val:
            logger.warning(
                f"triagem_lote_fallback ({escape(programa)}): resposta inválida ({escape(str(exc_val)[:140])})"
            )
            res.fallback_acionado = True
            res.motivo_fallback = "json_invalido"
            return res

        if usar_cache and not veio_cache:
            _salvar_cache_lote(dir_cache, chave, resposta_raw)
        res.classificacoes.update(classificados)

    return res


def _anexar_complemento_item(principal: dict[str, Any], secundario: dict[str, Any]) -> None:
    """Anexa dados complementares de um item secundário do mesmo `evento_key` sem duplicar."""
    tit_sec = str(secundario.get("titulo") or secundario.get("assunto") or "").strip()
    if "conteudo_html" in principal and "conteudo_html" in secundario:
        html_p = str(principal.get("conteudo_html") or "")
        if "[Complemento editorial]" in html_p and tit_sec and tit_sec in html_p:
            return
        corpo_s = re.sub(
            r"</?(?:article|section|header|footer|div)[^>]*>",
            "",
            str(secundario.get("conteudo_html") or ""),
            flags=re.I,
        ).strip()
        if not corpo_s:
            return
        comp_html = (
            f"\n<div class=\"complemento-triagem\"><p><strong>[Complemento editorial]:</strong> "
            f"{html_lib.escape(tit_sec)}</p>\n{corpo_s}</div>\n"
        )
        principal["conteudo_html"] = f"{html_p}\n{comp_html}"
    else:
        txt_p = str(principal.get("texto") or principal.get("lead") or "")
        txt_s = str(secundario.get("texto") or secundario.get("lead") or "")
        if txt_s and txt_s not in txt_p:
            campo = "texto" if "texto" in principal else "lead"
            principal[campo] = f"{txt_p}\n\n[Complemento editorial: {tit_sec}] {txt_s}".strip()


def aplicar_triagem_lote_itens(
    programa: str,
    itens: list[dict[str, Any]],
    *,
    idioma: str = "pt",
    cliente_llm: Any = None,
    cfg: dict[str, Any] | None = None,
    modo_offline: bool = False,
    max_destaques: int | None = None,
    itens_recentes: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Aplica classificação em lote sobre uma lista de notícias mantendo fallback conservador."""
    cfg_ef = _cfg_triagem_efetiva(cfg)
    stats: dict[str, Any] = {
        "acionado": False,
        "fallback": False,
        "motivo_fallback": "",
        "descartados_escopo": 0,
        "descartados_evergreen": 0,
        "descartados_duplicata_recente": 0,
        "agrupados_evento": 0,
        "chamadas_llm": 0,
        "cache_hits": 0,
    }
    lista = [dict(it) for it in (itens or [])]
    if not lista:
        return [], stats

    # Garante IDs estáveis dentro do lote para casar entrada e saída mesmo sem campo `id` prévio.
    itens_com_id = []
    for idx, it in enumerate(lista):
        copia = dict(it)
        copia["id"] = str(it.get("id") or f"idx_{idx}")
        itens_com_id.append(copia)

    historico_norm = _normalizar_historico_recente(
        itens_recentes,
        limite=max(10, int(cfg_ef.get("max_historico_recente_itens", 45))),
    )
    res = classificar_lote_triagem(
        programa,
        itens_com_id,
        idioma=idioma,
        cliente_llm=cliente_llm,
        cfg=cfg_ef,
        modo_offline=modo_offline,
        itens_recentes=itens_recentes,
    )
    stats["chamadas_llm"] = res.chamadas_llm
    stats["cache_hits"] = res.cache_hits
    if res.fallback_acionado or not res.classificacoes:
        stats["fallback"] = True
        stats["motivo_fallback"] = res.motivo_fallback
        return lista, stats

    stats["acionado"] = True
    evergreen_progs = {
        _norm_ascii(p)
        for p in (cfg_ef.get("respeitar_evergreen_programas") or [])
        if str(p).strip()
    }
    respeita_evergreen = _norm_ascii(programa) in evergreen_progs and not _eh_programa_en(programa, idioma)
    score_min_dest = int(cfg_ef.get("destaque_score_min_destaque", 6))

    sobreviventes: list[tuple[dict[str, Any], ItemTriagemClassificado]] = []
    melhor_reserva: tuple[dict[str, Any], ItemTriagemClassificado] | None = None

    for it_id in itens_com_id:
        cls = res.classificacoes.get(it_id["id"])
        if cls is None:
            continue
        if melhor_reserva is None or cls.destaque_score > melhor_reserva[1].destaque_score:
            melhor_reserva = (it_id, cls)

        tit_log = str(it_id.get("titulo") or it_id.get("assunto") or "")[:65]
        if (not cls.escopo_ok) and cls.motivo_escopo:
            stats["descartados_escopo"] += 1
            logger.info(
                f"triagem_lote_descarte (escopo) [{escape(programa)}]: '{escape(tit_log)}' ({escape(cls.motivo_escopo)})"
            )
            continue
        if cls.evergreen and respeita_evergreen:
            stats["descartados_evergreen"] += 1
            logger.info(
                f"triagem_lote_descarte (evergreen) [{escape(programa)}]: '{escape(tit_log)}'"
            )
            continue
        # Resgata resultado/placar/desfecho de evento cuja edição anterior trouxe apenas prévia/escalação.
        if cls.duplicata_recente and not cls.continuacao_nova and _eh_desfecho_novo_sobre_previa(it_id, historico_norm):
            cls.continuacao_nova = True
            cls.duplicata_recente = False
            logger.info(
                f"triagem_lote_resgate_desfecho [{escape(programa)}]: '{escape(tit_log)}' (resultado sobre prévia d-1..d-2)"
            )
        # Trava anti-excesso: só descarta duplicata d-1..d-2 quando NÃO for continuação nova real.
        if cls.duplicata_recente and not cls.continuacao_nova:
            stats["descartados_duplicata_recente"] += 1
            logger.info(
                f"triagem_lote_descarte (duplicata_recente) [{escape(programa)}]: '{escape(tit_log)}'"
            )
            continue

        it_id["evento_key"] = cls.evento_key
        it_id["dono_sugerido"] = None if _eh_programa_en(programa, idioma) else cls.dono_sugerido
        it_id["destaque_score"] = cls.destaque_score
        if cls.continuacao_nova:
            it_id["continuacao_nova"] = True
        sobreviventes.append((it_id, cls))

    # Nunca esvazia completamente o programa por um descarte excessivo do classificador.
    if not sobreviventes and melhor_reserva is not None:
        it_res, cls_res = melhor_reserva
        it_res["evento_key"] = cls_res.evento_key
        it_res["dono_sugerido"] = None if _eh_programa_en(programa, idioma) else cls_res.dono_sugerido
        it_res["destaque_score"] = cls_res.destaque_score
        sobreviventes.append((it_res, cls_res))

    # Agrupamento por `evento_key` preservando o mais forte/rico e anexando `complemento_util`.
    por_evento: dict[str, tuple[dict[str, Any], ItemTriagemClassificado]] = {}
    finais: list[dict[str, Any]] = []
    for it_s, cls_s in sobreviventes:
        ek = cls_s.evento_key
        if not ek or len(ek) < 4:
            finais.append(it_s)
            continue
        if ek not in por_evento:
            por_evento[ek] = (it_s, cls_s)
            finais.append(it_s)
            continue
        princ, cls_p = por_evento[ek]
        tam_p = len(str(princ.get("conteudo_html") or princ.get("texto") or princ.get("lead") or ""))
        tam_s = len(str(it_s.get("conteudo_html") or it_s.get("texto") or it_s.get("lead") or ""))
        if (cls_s.destaque_score, tam_s) > (cls_p.destaque_score, tam_p):
            if cls_p.complemento_util:
                _anexar_complemento_item(it_s, princ)
            idx_p = finais.index(princ)
            finais[idx_p] = it_s
            por_evento[ek] = (it_s, cls_s)
        else:
            if cls_s.complemento_util:
                _anexar_complemento_item(princ, it_s)
        stats["agrupados_evento"] += 1

    # Ordena priorizando `destaque_score` sem descartar os demais itens.
    finais.sort(key=lambda x: int(x.get("destaque_score") or 5), reverse=True)
    if max_destaques is not None:
        dest_count = 0
        for it_f in finais:
            if int(it_f.get("destaque_score") or 0) >= score_min_dest and dest_count < int(max_destaques):
                it_f["prioridade"] = "DESTAQUE"
                dest_count += 1
            elif it_f.get("prioridade") in ("DESTAQUE", "GIRO_RAPIDO"):
                it_f["prioridade"] = "GIRO_RAPIDO"

    return finais, stats
