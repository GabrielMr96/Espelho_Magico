"""Monitoramento passivo de saúde do pipeline (v3.9).

Registra em ``saude_runtime.json`` (ignorado pelo Git) o histórico resumido de:
- Feeds RSS (último sucesso, erros HTTP/timeout, data do item mais recente);
- Chaves Gemini por índice numérico (nunca armazena a chave real em texto);
- OAuth do Google (falhas/renovações de token);
- Resultados recorrentes do QA (``auditar_markdown_qa``).

Operação 100% passiva, thread-safe e fail-open: falhas de I/O ou JSON corrompido
nunca interrompem a execução do orquestrador.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
import unicodedata
from urllib.parse import urlsplit, urlunsplit

from . import config

logger = logging.getLogger("EspelhoMagico")

_LOCK = threading.Lock()

VERSAO_SCHEMA_SAUDE = 1
DIAS_FEED_CONGELADO = 3
FALHAS_CONSECUTIVAS_FEED_ALERTA = 2
JANELA_GEMINI_HORAS = 24
LIMITE_429_ALERTA = 3
LIMITE_TIMEOUT_ALERTA = 3
MAX_HISTORICO_QA_PROGRAMA = 5
JANELA_QA_RECORRENTE = 3


def _agora_utc(agora: datetime | None = None) -> datetime:
    if agora is None:
        return datetime.now(timezone.utc)
    if agora.tzinfo is None:
        return agora.replace(tzinfo=timezone.utc)
    return agora.astimezone(timezone.utc)


def _parse_iso(valor: str | None) -> datetime | None:
    if not valor or not isinstance(valor, str):
        return None
    txt = valor.strip()
    if not txt:
        return None
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _parse_data_iso(valor: str | None) -> datetime | None:
    if not valor or not isinstance(valor, str):
        return None
    txt = valor.strip()[:10]
    try:
        return datetime.strptime(txt, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _estado_vazio() -> dict[str, Any]:
    return {
        "versao": VERSAO_SCHEMA_SAUDE,
        "atualizado_em": None,
        "feeds_rss": {},
        "chaves_gemini": {},
        "oauth": {
            "ultimo_sucesso": None,
            "ultima_falha": None,
            "ultimo_erro": "",
            "falhas_consecutivas": 0,
        },
        "qa_programas": {},
    }


def _normalizar_estado(bruto: Any) -> dict[str, Any]:
    base = _estado_vazio()
    if not isinstance(bruto, dict):
        return base
    if isinstance(bruto.get("atualizado_em"), str):
        base["atualizado_em"] = bruto["atualizado_em"]
    if isinstance(bruto.get("feeds_rss"), dict):
        base["feeds_rss"] = dict(bruto["feeds_rss"])
    if isinstance(bruto.get("chaves_gemini"), dict):
        base["chaves_gemini"] = dict(bruto["chaves_gemini"])
    if isinstance(bruto.get("oauth"), dict):
        oauth_in = bruto["oauth"]
        base["oauth"] = {
            "ultimo_sucesso": oauth_in.get("ultimo_sucesso"),
            "ultima_falha": oauth_in.get("ultima_falha"),
            "ultimo_erro": str(oauth_in.get("ultimo_erro") or "")[:200],
            "falhas_consecutivas": int(oauth_in.get("falhas_consecutivas") or 0),
        }
    if isinstance(bruto.get("qa_programas"), dict):
        base["qa_programas"] = dict(bruto["qa_programas"])
    return base


def _caminho_efetivo(caminho: Path | str | None = None) -> Path:
    if caminho is not None:
        return Path(caminho)
    return Path(config.SAUDE_RUNTIME_PATH)


def carregar_saude(caminho: Path | str | None = None) -> dict[str, Any]:
    """Lê ``saude_runtime.json`` de forma somente-leitura e fail-open."""
    alvo = _caminho_efetivo(caminho)
    try:
        if not alvo.exists():
            return _estado_vazio()
        conteudo = alvo.read_text(encoding="utf-8")
        if not conteudo.strip():
            return _estado_vazio()
        dados = json.loads(conteudo)
        return _normalizar_estado(dados)
    except Exception as e:
        logger.debug(f"[Saúde] Arquivo '{alvo}' inválido ou ilegível ({e}); inicializando em memória.")
        return _estado_vazio()


def salvar_saude(estado: dict[str, Any], caminho: Path | str | None = None, agora: datetime | None = None) -> bool:
    """Persiste o estado de saúde de forma atômica e fail-open."""
    alvo = _caminho_efetivo(caminho)
    try:
        alvo.parent.mkdir(parents=True, exist_ok=True)
        payload = _normalizar_estado(estado)
        payload["atualizado_em"] = _agora_utc(agora).isoformat()
        tmp = alvo.with_name(f"{alvo.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, alvo)
        return True
    except Exception as e:
        logger.debug(f"[Saúde] Falha não-bloqueante ao gravar '{alvo}': {e}")
        return False


def _podar_eventos_24h(eventos: list[dict[str, Any]], ref: datetime) -> list[dict[str, Any]]:
    limite = ref - timedelta(hours=JANELA_GEMINI_HORAS)
    mantidos: list[dict[str, Any]] = []
    for ev in eventos:
        if not isinstance(ev, dict):
            continue
        dt = _parse_iso(ev.get("ts"))
        if dt is not None and dt >= limite:
            mantidos.append(ev)
    return mantidos[-200:]


def _norm_txt(valor: str | None) -> str:
    sem_ac = "".join(
        ch for ch in unicodedata.normalize("NFKD", (valor or "").strip().lower())
        if not unicodedata.combining(ch)
    )
    return " ".join(sem_ac.split())


def _normalizar_url_saude(url: str | None) -> str:
    bruto = (url or "").strip()
    if not bruto:
        return ""
    try:
        p = urlsplit(bruto)
        if p.scheme and p.netloc:
            path = p.path.rstrip("/") or "/"
            return urlunsplit((p.scheme.lower(), p.netloc.lower(), path, p.query, ""))
    except Exception:
        pass
    return bruto.rstrip("/")


def _canonicalizar_fonte_programa(fonte: str | None, mapeamento: dict[str, str] | None = None) -> str:
    txt = (fonte or "").strip()
    if not txt:
        return ""
    mapa = config.MAPEAMENTO_PREFIXOS if mapeamento is None else mapeamento
    low = txt.lower()
    if low in mapa:
        return str(mapa[low]).strip()
    norm = _norm_txt(txt)
    for pref, titulo in (mapa or {}).items():
        if _norm_txt(pref) == norm or _norm_txt(titulo) == norm:
            return str(titulo).strip()
    return txt


def obter_urls_rss_ativas_por_programa(
    fontes_web: dict[str, Any] | None = None,
    mapeamento: dict[str, str] | None = None,
) -> dict[str, set[str]]:
    """Mapeia `<programa_norm>` -> conjunto de URLs RSS atualmente configuradas."""
    fontes = config.FONTES_WEB if fontes_web is None else (fontes_web or {})
    mapa_pref = config.MAPEAMENTO_PREFIXOS if mapeamento is None else (mapeamento or {})
    por_prog: dict[str, set[str]] = {}
    for chave, cfg in fontes.items():
        if not isinstance(cfg, dict):
            continue
        urls_cfg: list[str] = []
        for campo in ("urls", "rss_urls", "rss_urls_sabado"):
            val = cfg.get(campo)
            if isinstance(val, list):
                urls_cfg.extend(str(u) for u in val if u)
        if (cfg.get("tipo") or "").strip().lower() == "rss":
            for campo in ("url", "arquivo_url"):
                if cfg.get(campo):
                    urls_cfg.append(str(cfg[campo]))
        if not urls_cfg:
            continue
        prog = _canonicalizar_fonte_programa(chave, mapeamento=mapa_pref) or str(chave)
        chave_norm = _norm_txt(prog)
        conj = por_prog.setdefault(chave_norm, set())
        for u in urls_cfg:
            nu = _normalizar_url_saude(u)
            if nu:
                conj.add(nu)
    return por_prog


def registrar_feed_rss(
    fonte: str,
    url: str,
    sucesso: bool,
    status_http: int | None = None,
    erro: str = "",
    data_item_mais_recente: str | None = None,
    caminho: Path | str | None = None,
    agora: datetime | None = None,
    urls_ativas_programa: list[str] | set[str] | None = None,
    nao_modificado: bool = False,
) -> None:
    """Registra resultado passivo de coleta de um feed RSS e poda URLs aposentadas do mesmo programa."""
    ref = _agora_utc(agora)
    ref_iso = ref.isoformat()
    fonte_canon = _canonicalizar_fonte_programa(fonte) or (fonte or "").strip()
    chave = (url or fonte_canon or "feed_desconhecido").strip()
    try:
        with _LOCK:
            estado = carregar_saude(caminho)
            feeds = estado["feeds_rss"]
            if urls_ativas_programa is not None and fonte_canon:
                ativas_norm = {_normalizar_url_saude(u) for u in urls_ativas_programa if _normalizar_url_saude(u)}
                if ativas_norm:
                    fonte_norm = _norm_txt(fonte_canon)
                    for k_ant in list(feeds.keys()):
                        d_ant = feeds.get(k_ant)
                        if not isinstance(d_ant, dict):
                            continue
                        f_ant = _canonicalizar_fonte_programa(str(d_ant.get("fonte") or ""))
                        if _norm_txt(f_ant) != fonte_norm:
                            continue
                        u_ant = _normalizar_url_saude(str(d_ant.get("url") or k_ant))
                        if u_ant and u_ant not in ativas_norm:
                            feeds.pop(k_ant, None)

            atual = feeds.get(chave)
            if not isinstance(atual, dict):
                atual = {
                    "fonte": fonte_canon or chave,
                    "url": url or "",
                    "ultimo_sucesso": None,
                    "ultimo_erro": None,
                    "ultimo_status_http": None,
                    "ultima_mensagem_erro": "",
                    "falhas_consecutivas": 0,
                    "data_item_mais_recente": None,
                }
            if fonte_canon:
                atual["fonte"] = fonte_canon
            if url:
                atual["url"] = url

            if sucesso:
                atual["ultimo_sucesso"] = ref_iso
                atual["falhas_consecutivas"] = 0
                status_efetivo = 304 if nao_modificado else (int(status_http) if status_http is not None else 200)
                atual["ultimo_status_http"] = status_efetivo
                atual["ultima_mensagem_erro"] = ""
                if status_efetivo == 304:
                    atual["ultimo_304"] = ref_iso
                elif data_item_mais_recente:
                    nova_dt = data_item_mais_recente.strip()[:10]
                    dt_nova = _parse_data_iso(nova_dt)
                    dt_antiga = _parse_data_iso(atual.get("data_item_mais_recente"))
                    if dt_nova is not None and (dt_antiga is None or dt_nova >= dt_antiga):
                        atual["data_item_mais_recente"] = nova_dt
            else:
                atual["ultimo_erro"] = ref_iso
                atual["falhas_consecutivas"] = int(atual.get("falhas_consecutivas") or 0) + 1
                if status_http is not None:
                    atual["ultimo_status_http"] = int(status_http)
                atual["ultima_mensagem_erro"] = str(erro or "")[:200]

            feeds[chave] = atual
            salvar_saude(estado, caminho=caminho, agora=ref)
    except Exception as e:
        logger.debug(f"[Saúde] Ignorando falha ao registrar feed '{chave}': {e}")


def registrar_evento_chave_gemini(
    indice_chave: int,
    tipo: str,
    modelo: str = "",
    caminho: Path | str | None = None,
    agora: datetime | None = None,
) -> None:
    """Registra evento de chave Gemini por índice (``429``, ``timeout``, ``fallback``, ``sucesso``).

    Nunca armazena a string real da API key.
    """
    ref = _agora_utc(agora)
    ref_iso = ref.isoformat()
    tipo_norm = str(tipo or "").strip().lower()
    if tipo_norm not in {"429", "timeout", "fallback", "sucesso"}:
        return
    try:
        idx = int(indice_chave)
    except Exception:
        idx = 0
    chave_id = f"chave_{idx}"
    try:
        with _LOCK:
            estado = carregar_saude(caminho)
            chaves = estado["chaves_gemini"]
            atual = chaves.get(chave_id)
            if not isinstance(atual, dict):
                atual = {"eventos": [], "ultimo_sucesso": None}
            eventos = _podar_eventos_24h(list(atual.get("eventos") or []), ref)
            if tipo_norm == "sucesso":
                atual["ultimo_sucesso"] = ref_iso
            else:
                eventos.append(
                    {
                        "ts": ref_iso,
                        "tipo": tipo_norm,
                        "modelo": str(modelo or "")[:80],
                    }
                )
            atual["eventos"] = eventos[-200:]
            chaves[chave_id] = atual
            salvar_saude(estado, caminho=caminho, agora=ref)
    except Exception as e:
        logger.debug(f"[Saúde] Ignorando falha ao registrar evento Gemini ({chave_id}): {e}")


def registrar_oauth(
    sucesso: bool,
    erro: str = "",
    caminho: Path | str | None = None,
    agora: datetime | None = None,
) -> None:
    """Registra sucesso ou falha de renovação/autenticação OAuth do Google."""
    ref = _agora_utc(agora)
    ref_iso = ref.isoformat()
    try:
        with _LOCK:
            estado = carregar_saude(caminho)
            oauth = estado["oauth"]
            if sucesso:
                oauth["ultimo_sucesso"] = ref_iso
                oauth["falhas_consecutivas"] = 0
                oauth["ultimo_erro"] = ""
            else:
                oauth["ultima_falha"] = ref_iso
                oauth["falhas_consecutivas"] = int(oauth.get("falhas_consecutivas") or 0) + 1
                oauth["ultimo_erro"] = str(erro or "")[:200]
            salvar_saude(estado, caminho=caminho, agora=ref)
    except Exception as e:
        logger.debug(f"[Saúde] Ignorando falha ao registrar OAuth: {e}")


def registrar_qa_programa(
    programa: str,
    edicao: int | None = None,
    erros: int = 0,
    avisos: int = 0,
    detalhes: list[str] | None = None,
    caminho: Path | str | None = None,
    agora: datetime | None = None,
) -> None:
    """Registra o resultado resumido do QA (``auditar_markdown_qa``) por programa."""
    nome = (programa or "").strip()
    if not nome:
        return
    ref = _agora_utc(agora)
    try:
        with _LOCK:
            estado = carregar_saude(caminho)
            qa_map = estado["qa_programas"]
            atual = qa_map.get(nome)
            if not isinstance(atual, dict):
                atual = {"historico": []}
            hist = list(atual.get("historico") or [])
            hist.append(
                {
                    "ts": ref.isoformat(),
                    "edicao": int(edicao) if edicao is not None else None,
                    "erros": max(0, int(erros)),
                    "avisos": max(0, int(avisos)),
                    "detalhes": [str(d)[:120] for d in (detalhes or [])[:5]],
                }
            )
            atual["historico"] = hist[-MAX_HISTORICO_QA_PROGRAMA:]
            qa_map[nome] = atual
            salvar_saude(estado, caminho=caminho, agora=ref)
    except Exception as e:
        logger.debug(f"[Saúde] Ignorando falha ao registrar QA de '{nome}': {e}")


def diagnosticar_saude(
    caminho: Path | str | None = None,
    agora: datetime | None = None,
    urls_ativas_por_programa: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Avalia o estado salvo em ``saude_runtime.json`` sem modificar o disco."""
    ref = _agora_utc(agora)
    estado = carregar_saude(caminho)
    alertas: list[dict[str, str]] = []
    mapa_ativas = (
        obter_urls_rss_ativas_por_programa()
        if urls_ativas_por_programa is None
        else urls_ativas_por_programa
    )

    # 1. Feeds RSS (ignora feeds aposentados que saíram do config.json)
    feeds_resumo: list[dict[str, Any]] = []
    feeds_por_programa: dict[str, list[dict[str, Any]]] = {}
    for chave, dados in sorted(estado["feeds_rss"].items(), key=lambda item: str(item[0])):
        if not isinstance(dados, dict):
            continue
        fonte = _canonicalizar_fonte_programa(str(dados.get("fonte") or chave)) or str(dados.get("fonte") or chave)
        url = str(dados.get("url") or chave)
        fonte_norm = _norm_txt(fonte)
        url_norm = _normalizar_url_saude(url)
        if fonte_norm in mapa_ativas and url_norm not in mapa_ativas[fonte_norm]:
            continue

        falhas = int(dados.get("falhas_consecutivas") or 0)
        data_item_str = dados.get("data_item_mais_recente")
        dt_item = _parse_data_iso(data_item_str)
        dias_sem_item = (ref.date() - dt_item.date()).days if dt_item is not None else None
        ultimo_suc_dt = _parse_iso(dados.get("ultimo_sucesso"))
        teve_304_recente = (
            int(dados.get("ultimo_status_http") or 0) == 304
            and ultimo_suc_dt is not None
            and (ref.date() - ultimo_suc_dt.date()).days <= DIAS_FEED_CONGELADO
        )

        if falhas >= FALHAS_CONSECUTIVAS_FEED_ALERTA:
            situacao = "erro"
            http_info = f"HTTP {dados.get('ultimo_status_http')}" if dados.get("ultimo_status_http") else "falha de rede/XML"
            alertas.append(
                {
                    "categoria": "RSS",
                    "severidade": "critico",
                    "alvo": fonte,
                    "mensagem": f"{fonte}: {falhas} falhas consecutivas ({http_info}).",
                }
            )
        elif dias_sem_item is not None and dias_sem_item > DIAS_FEED_CONGELADO and not teve_304_recente:
            situacao = "congelado"
        else:
            situacao = "ok"

        item_resumo = {
            "chave": chave,
            "fonte": fonte,
            "url": url,
            "situacao": situacao,
            "falhas_consecutivas": falhas,
            "ultimo_status_http": dados.get("ultimo_status_http"),
            "ultimo_sucesso": dados.get("ultimo_sucesso"),
            "ultimo_304": dados.get("ultimo_304"),
            "ultimo_erro": dados.get("ultimo_erro"),
            "ultima_mensagem_erro": dados.get("ultima_mensagem_erro") or "",
            "data_item_mais_recente": data_item_str,
            "dias_sem_item": dias_sem_item,
        }
        feeds_resumo.append(item_resumo)
        feeds_por_programa.setdefault(fonte_norm, []).append(item_resumo)

    # Alerta de feed congelado apenas quando o programa inteiro não teve item novo recente
    for _fnorm, lista_feeds in feeds_por_programa.items():
        if not lista_feeds:
            continue
        if any(f["situacao"] == "ok" and f["dias_sem_item"] is not None and f["dias_sem_item"] <= DIAS_FEED_CONGELADO for f in lista_feeds):
            continue
        congelados = [f for f in lista_feeds if f["situacao"] == "congelado"]
        if not congelados or len(congelados) < len([f for f in lista_feeds if f["situacao"] != "erro"]):
            continue
        mais_recente = min(congelados, key=lambda f: f["dias_sem_item"])
        alertas.append(
            {
                "categoria": "RSS",
                "severidade": "aviso",
                "alvo": mais_recente["fonte"],
                "mensagem": (
                    f"{mais_recente['fonte']}: sem item novo há {mais_recente['dias_sem_item']} dias "
                    f"(último: {mais_recente['data_item_mais_recente']})."
                ),
            }
        )

    # 2. Chaves Gemini (últimas 24h)
    chaves_resumo: list[dict[str, Any]] = []
    for chave_id, dados in sorted(estado["chaves_gemini"].items()):
        if not isinstance(dados, dict):
            continue
        eventos_24h = _podar_eventos_24h(list(dados.get("eventos") or []), ref)
        qtd_429 = sum(1 for ev in eventos_24h if ev.get("tipo") == "429")
        qtd_timeout = sum(1 for ev in eventos_24h if ev.get("tipo") == "timeout")
        qtd_fallback = sum(1 for ev in eventos_24h if ev.get("tipo") == "fallback")

        if qtd_429 >= LIMITE_429_ALERTA or qtd_timeout >= LIMITE_TIMEOUT_ALERTA:
            situacao = "critico" if (qtd_429 >= 10 or qtd_timeout >= 5) else "aviso"
            partes_msg = []
            if qtd_429:
                partes_msg.append(f"{qtd_429}x 429")
            if qtd_timeout:
                partes_msg.append(f"{qtd_timeout}x timeout")
            if qtd_fallback:
                partes_msg.append(f"{qtd_fallback}x fallback")
            alertas.append(
                {
                    "categoria": "Gemini",
                    "severidade": situacao,
                    "alvo": chave_id,
                    "mensagem": f"{chave_id}: excesso de instabilidade nas últimas 24h ({', '.join(partes_msg)}).",
                }
            )
        else:
            situacao = "ok"

        chaves_resumo.append(
            {
                "chave": chave_id,
                "situacao": situacao,
                "qtd_429": qtd_429,
                "qtd_timeout": qtd_timeout,
                "qtd_fallback": qtd_fallback,
                "ultimo_sucesso": dados.get("ultimo_sucesso"),
            }
        )

    # 3. OAuth Google
    oauth = estado["oauth"]
    falhas_oauth = int(oauth.get("falhas_consecutivas") or 0)
    oauth_situacao = "erro" if falhas_oauth > 0 else "ok"
    if falhas_oauth > 0:
        detalhe_err = f" ({oauth.get('ultimo_erro')})" if oauth.get("ultimo_erro") else ""
        alertas.append(
            {
                "categoria": "OAuth",
                "severidade": "critico",
                "alvo": "Google OAuth",
                "mensagem": f"Falha na renovação do token OAuth ({falhas_oauth}x){detalhe_err}.",
            }
        )
    oauth_resumo = {
        "situacao": oauth_situacao,
        "falhas_consecutivas": falhas_oauth,
        "ultimo_sucesso": oauth.get("ultimo_sucesso"),
        "ultima_falha": oauth.get("ultima_falha"),
        "ultimo_erro": oauth.get("ultimo_erro") or "",
    }

    # 4. QA recorrente
    qa_resumo: list[dict[str, Any]] = []
    for prog, dados in sorted(estado["qa_programas"].items()):
        if not isinstance(dados, dict):
            continue
        hist = [h for h in (dados.get("historico") or []) if isinstance(h, dict)]
        if not hist:
            continue
        ultimo = hist[-1]
        janela = hist[-JANELA_QA_RECORRENTE:]
        erros_ultimo = int(ultimo.get("erros") or 0)
        avisos_ultimo = int(ultimo.get("avisos") or 0)
        execucoes_com_problema = sum(
            1 for h in janela if (int(h.get("erros") or 0) > 0 or int(h.get("avisos") or 0) > 0)
        )
        if erros_ultimo > 0:
            situacao = "critico"
            alertas.append(
                {
                    "categoria": "QA",
                    "severidade": "critico",
                    "alvo": prog,
                    "mensagem": f"{prog}: {erros_ultimo} erro(s) e {avisos_ultimo} aviso(s) no último QA.",
                }
            )
        elif execucoes_com_problema >= 2:
            situacao = "aviso"
            alertas.append(
                {
                    "categoria": "QA",
                    "severidade": "aviso",
                    "alvo": prog,
                    "mensagem": f"{prog}: avisos recorrentes no QA ({execucoes_com_problema}/{len(janela)} execuções recentes).",
                }
            )
        else:
            situacao = "ok"

        qa_resumo.append(
            {
                "programa": prog,
                "situacao": situacao,
                "ultima_edicao": ultimo.get("edicao"),
                "erros_ultimo": erros_ultimo,
                "avisos_ultimo": avisos_ultimo,
                "recorrencia": f"{execucoes_com_problema}/{len(janela)}",
                "detalhes_ultimo": list(ultimo.get("detalhes") or []),
            }
        )

    return {
        "saudavel": len(alertas) == 0,
        "atualizado_em": estado.get("atualizado_em"),
        "alertas": alertas,
        "feeds": feeds_resumo,
        "chaves": chaves_resumo,
        "oauth": oauth_resumo,
        "qa": qa_resumo,
    }
