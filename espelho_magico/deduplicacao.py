"""Deduplicação de notícias repetidas (título + data/hora) contra extrações anteriores.

Aplicada antes da extração com IA para os programas configurados em
`config.PREFIXOS_DEDUPLICAR_NOTICIAS` (Hackeando o Problema, Pipoca Vencida e
Controle Quebrado), evitando reextrair notícias idênticas reenviadas pelos feeds.
"""
import datetime
import email.utils
import json
import os
import re
import threading
import urllib.parse
from pathlib import Path

from bs4 import BeautifulSoup

from . import config
from .gmail_client import buscar_emails_anteriores
from .log import escape, logger
from .memoria_editorial import (
    _normalizar_ts_utc_iso,
    carregar_noticias_processadas_sqlite,
    contar_urls_noticias_sqlite,
    migrar_controle_noticias_para_sqlite,
    salvar_noticias_processadas_sqlite,
)

MAX_HISTORICO_POR_PROGRAMA = 2000
_FUSO_BRT = datetime.timezone(datetime.timedelta(hours=-3))
_CONTROLE_LOCK = threading.Lock()
_PARAMS_RASTREIO = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source"}

_RE_DATA_HORA_NOTICIA = re.compile(
    r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*(?:[àa]s|[-–,])?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*$",
    re.I,
)
_RE_H2_MD = re.compile(r"^##\s+(.+?)\s*$")


def deve_deduplicar_noticias(chave_grupo):
    """Retorna True se o grupo está habilitado para remoção de notícias repetidas."""
    return (chave_grupo or "").strip().lower() in config.PREFIXOS_DEDUPLICAR_NOTICIAS


def _limpar_texto(texto):
    limpo = (texto or "").replace("\xa0", " ").replace("\u200b", "").replace("\u200c", "")
    return " ".join(limpo.split())


def normalizar_data_hora(data_hora):
    """Normaliza 'DD/MM/YYYY às HH:MM' para 'DD/MM/YYYY HH:MM' (ou string limpa se outro formato)."""
    limpo = _limpar_texto(data_hora)
    m = _RE_DATA_HORA_NOTICIA.match(limpo)
    if not m:
        return limpo.casefold()
    dia, mes, ano, hora, minuto = int(m.group(1)), int(m.group(2)), m.group(3), int(m.group(4)), m.group(5)
    return f"{dia:02d}/{mes:02d}/{ano} {hora:02d}:{minuto}"


def normalizar_chave_noticia(titulo, data_hora):
    """Chave exata por título + data/hora para identificar notícias repetidas (não apenas parecidas)."""
    t_norm = _limpar_texto(titulo).casefold()
    dh_norm = normalizar_data_hora(data_hora)
    return f"{t_norm}|{dh_norm}"


def normalizar_url_noticia(url):
    """Normaliza a URL canônica de uma notícia (minúscula no host, sem fragmento, tracking ou barra final)."""
    bruto = (url or "").strip()
    if not bruto:
        return ""
    try:
        p = urllib.parse.urlsplit(bruto)
    except Exception:
        return bruto.lower().rstrip("/")
    if not p.scheme or not p.netloc:
        return bruto.lower().rstrip("/")
    esquema = p.scheme.lower()
    host = p.netloc.lower()
    caminho = re.sub(r"/+", "/", p.path or "").rstrip("/") or "/"
    params = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _PARAMS_RASTREIO
    ]
    query = urllib.parse.urlencode(params)
    return urllib.parse.urlunsplit((esquema, host, caminho, query, ""))


def normalizar_chave_url(url):
    """Gera a chave prefixada `url:<canonica>` usada junto às chaves `título|data_hora` em `chaves_vistas`."""
    norm = normalizar_url_noticia(url)
    return f"url:{norm}" if norm else ""


def _extrair_url_card(container, h2):
    """Obtém a URL da notícia a partir de `data-url` no card ou `<a href>` dentro do `<h2>`."""
    if container is not None:
        data_url = (container.get("data-url") or "").strip()
        if data_url:
            return normalizar_url_noticia(data_url)
    if h2 is not None:
        a = h2.find("a", href=True)
        if a and a.get("href"):
            return normalizar_url_noticia(a["href"])
    return ""


def _container_card_html(h2, h2s_datados):
    """Devolve o <div>/<article> individual do card da notícia, evitando contêineres com múltiplos cards."""
    atual = h2.parent
    if not atual or atual.name not in ("div", "article", "section", "li"):
        return None
    if atual.find("h1") is not None:
        return None
    if any(outro is not h2 and outro in atual.descendants for outro in h2s_datados):
        return None
    return atual


def _mapear_cards_html(soup):
    """Localiza tuplas (card_tag, titulo, data_hora, url) no HTML dos feeds de notícias."""
    candidatos = []
    for h2 in soup.find_all("h2"):
        p_dt = h2.find_next_sibling("p")
        if not p_dt:
            continue
        dt_txt = _limpar_texto(p_dt.get_text())
        if not _RE_DATA_HORA_NOTICIA.match(dt_txt):
            continue
        titulo = _limpar_texto(h2.get_text())
        if titulo:
            candidatos.append((h2, titulo, dt_txt))

    h2s_datados = [h2 for h2, _, _ in candidatos]
    cards = []
    for h2, titulo, dt_txt in candidatos:
        container = _container_card_html(h2, h2s_datados)
        if container is not None:
            url = _extrair_url_card(container, h2)
            cards.append((container, titulo, dt_txt, url))
    return cards


def _extrair_noticias_markdown(texto):
    """Encontra blocos de notícias em Markdown cujo `## Título` é seguido por `DD/MM/YYYY às HH:MM`."""
    linhas = (texto or "").splitlines()
    inicios = []
    for i, linha in enumerate(linhas):
        m = _RE_H2_MD.match(linha.strip())
        if not m:
            continue
        j = i + 1
        while j < len(linhas) and not linhas[j].strip():
            j += 1
        if j < len(linhas):
            dt_txt = _limpar_texto(linhas[j])
            if _RE_DATA_HORA_NOTICIA.match(dt_txt):
                titulo = _limpar_texto(m.group(1))
                if titulo:
                    inicios.append((i, titulo, dt_txt))
    return linhas, inicios


def extrair_noticias_email(email_item):
    """Extrai a lista de dicts `{titulo, data_hora, chave, url}` contida em um e-mail ou feed."""
    conteudo = (email_item or {}).get("conteudo_html") or ""
    if not conteudo:
        return []
    if email_item.get("eh_html", True):
        soup = BeautifulSoup(conteudo, "html.parser")
        cards = _mapear_cards_html(soup)
        if cards:
            return [
                {
                    "titulo": titulo,
                    "data_hora": dt_txt,
                    "chave": normalizar_chave_noticia(titulo, dt_txt),
                    **({"url": url} if url else {}),
                }
                for _, titulo, dt_txt, url in cards
            ]

    _, inicios = _extrair_noticias_markdown(conteudo)
    return [
        {"titulo": titulo, "data_hora": dt_txt, "chave": normalizar_chave_noticia(titulo, dt_txt)}
        for _, titulo, dt_txt in inicios
    ]


def filtrar_noticias_repetidas_html(html, chaves_vistas):
    """Remove cards de notícias cujo (título, data/hora) ou URL já está em `chaves_vistas`.

    Atualiza `chaves_vistas` com as notícias mantidas para evitar duplicatas no mesmo lote.
    Retorna `(novo_html, removidas, mantidas, total_cards)`.
    """
    soup = BeautifulSoup(html or "", "html.parser")
    cards = _mapear_cards_html(soup)
    if not cards:
        return html, [], [], 0

    removidas, mantidas = [], []
    for container, titulo, dt_txt, url in cards:
        chave = normalizar_chave_noticia(titulo, dt_txt)
        chave_url = normalizar_chave_url(url)
        item_dict = {"titulo": titulo, "data_hora": dt_txt, "chave": chave}
        if url:
            item_dict["url"] = url
        if chave in chaves_vistas or (chave_url and chave_url in chaves_vistas):
            removidas.append(item_dict)
            container.decompose()
        else:
            chaves_vistas.add(chave)
            if chave_url:
                chaves_vistas.add(chave_url)
            mantidas.append(item_dict)
    return str(soup), removidas, mantidas, len(cards)


def filtrar_noticias_repetidas_markdown(texto, chaves_vistas):
    """Fallback em Markdown: remove blocos `## Título` + `DD/MM/YYYY às HH:MM` já presentes em `chaves_vistas`."""
    linhas, inicios = _extrair_noticias_markdown(texto)
    if not inicios:
        return texto, [], [], 0

    removidas, mantidas = [], []
    partes = []
    primeiro_ini = inicios[0][0]
    if primeiro_ini > 0:
        partes.extend(linhas[:primeiro_ini])

    for idx, (pos_ini, titulo, dt_txt) in enumerate(inicios):
        pos_fim = inicios[idx + 1][0] if idx + 1 < len(inicios) else len(linhas)
        chave = normalizar_chave_noticia(titulo, dt_txt)
        if chave in chaves_vistas:
            removidas.append({"titulo": titulo, "data_hora": dt_txt, "chave": chave})
        else:
            chaves_vistas.add(chave)
            mantidas.append({"titulo": titulo, "data_hora": dt_txt, "chave": chave})
            partes.extend(linhas[pos_ini:pos_fim])

    novo_texto = re.sub(r"\n{3,}", "\n\n", "\n".join(partes)).strip()
    return novo_texto, removidas, mantidas, len(inicios)


def filtrar_email_noticias_repetidas(email_item, chaves_vistas):
    """Filtra notícias repetidas de `email_item` sem alterar o dict original.

    Retorna `(email_filtrado, removidas, mantidas, total_cards)`.
    """
    conteudo = email_item.get("conteudo_html") or ""
    if not conteudo:
        return dict(email_item), [], [], 0

    eh_html = email_item.get("eh_html", True)
    if eh_html:
        novo_html, removidas, mantidas, total = filtrar_noticias_repetidas_html(conteudo, chaves_vistas)
        if total > 0:
            return {**email_item, "conteudo_html": novo_html}, removidas, mantidas, total

    novo_md, removidas, mantidas, total = filtrar_noticias_repetidas_markdown(conteudo, chaves_vistas)
    if total > 0:
        return {**email_item, "conteudo_html": novo_md}, removidas, mantidas, total
    return dict(email_item), [], [], 0


# --- Persistência e bootstrap de histórico -----------------------------------

def _ler_arquivo_controle(caminho):
    if not caminho or not Path(caminho).exists():
        return {}
    try:
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except Exception as e:
        logger.warning(f"[yellow]⚠ Erro ao ler histórico de notícias ({escape(str(caminho))}): {escape(str(e))}[/yellow]")
        return {}


def _escrever_arquivo_controle(caminho, dados):
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, caminho)


def _data_brt_email(email_item):
    raw = (email_item or {}).get("data") or ""
    if not raw:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        dt = dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(_FUSO_BRT).date()
    except Exception:
        return None


def _bootstrap_historico_gmail(chave_grupo, titulo_base, gmail_service, ids_excluir=None, pasta_resultados=None, ultima_data=None):
    """Coleta (título, data/hora) das extrações anteriores já lidas no Gmail quando o cache ainda não foi iniciado."""
    if not gmail_service:
        return []
    if ultima_data is None and pasta_resultados:
        from .pipeline import ultima_data_extraida_local
        ultima_data = ultima_data_extraida_local(pasta_resultados, titulo_base)
    if ultima_data is None:
        return []

    ids_excluir = {i for i in (ids_excluir or []) if i}
    anteriores = buscar_emails_anteriores(gmail_service, chave_grupo)
    itens = []
    vistos = set()
    for email_ant in anteriores:
        if email_ant.get("id") in ids_excluir:
            continue
        dt_email = _data_brt_email(email_ant)
        if dt_email is not None and dt_email > ultima_data:
            continue
        for item in extrair_noticias_email(email_ant):
            if item["chave"] not in vistos:
                vistos.add(item["chave"])
                itens.append(item)
    return itens


def _resolver_alvos_controle_noticias(caminho_controle=None, caminho_db=None):
    """Resolve `(db_path, json_legado_path)` respeitando overrides `.db`/`.json` dos testes e runtime."""
    db_path = Path(caminho_db) if caminho_db is not None else Path(config.MEMORIA_EDITORIAL_PATH)
    arq_json = Path(config.CONTROLE_NOTICIAS_PATH)
    if caminho_controle is not None:
        cand = Path(caminho_controle)
        if cand.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            db_path = cand
        else:
            arq_json = cand
    return db_path, arq_json


def _extrair_chaves_bloco_legado(bloco, chaves_vistas):
    for item in (bloco or {}).get("itens") or []:
        if not isinstance(item, dict):
            continue
        chave_item = item.get("chave") or (
            normalizar_chave_noticia(item.get("titulo", ""), item.get("data_hora", ""))
            if item.get("titulo")
            else ""
        )
        if chave_item:
            chaves_vistas.add(chave_item)
        chave_url = normalizar_chave_url(item.get("url", ""))
        if chave_url:
            chaves_vistas.add(chave_url)
    for url_salva in (bloco or {}).get("urls") or []:
        chave_url = normalizar_chave_url(url_salva)
        if chave_url:
            chaves_vistas.add(chave_url)


def contar_urls_controle_noticias(chave_grupo, caminho_db=None, caminho_controle=None):
    """Conta URLs distintas no SQLite (somente leitura) com fallback para JSON legado se ainda existir."""
    chave_low = (chave_grupo or "").strip().lower()
    if not chave_low:
        return 0
    db_path, arq_json = _resolver_alvos_controle_noticias(caminho_controle, caminho_db)
    total_sqlite = contar_urls_noticias_sqlite(chave_low, caminho_db=db_path)
    if total_sqlite > 0:
        return total_sqlite
    if arq_json.exists():
        dados = _ler_arquivo_controle(arq_json)
        bloco = dados.get(chave_low) or {}
        urls = {
            normalizar_url_noticia(u)
            for u in (
                list(bloco.get("urls") or [])
                + [it.get("url", "") for it in (bloco.get("itens") or []) if isinstance(it, dict)]
            )
            if normalizar_url_noticia(u)
        }
        return len(urls)
    return 0


def carregar_historico_noticias(
    chave_grupo,
    titulo_base,
    gmail_service=None,
    ids_excluir=None,
    caminho_controle=None,
    pasta_resultados=None,
    ultima_data=None,
    caminho_db=None,
    permitir_migracao=True,
):
    """Carrega o conjunto de chaves já extraídas para `chave_grupo` a partir do SQLite.

    Se `controle_noticias.json` legado existir e `permitir_migracao=True`, migra automaticamente
    de forma idempotente para o SQLite e renomeia o legado para `.bak`.
    Retorna `(chaves_vistas, itens_bootstrap, inicializado_agora)`.
    """
    chave_low = (chave_grupo or "").strip().lower()
    db_path, arq_json = _resolver_alvos_controle_noticias(caminho_controle, caminho_db)
    if permitir_migracao and arq_json.exists():
        migrar_controle_noticias_para_sqlite(caminho_json=arq_json, caminho_db=db_path)

    linhas, inicializado = carregar_noticias_processadas_sqlite(chave_low, caminho_db=db_path)
    chaves_vistas = set()
    for item in linhas:
        chave_item = item.get("chave") or (
            normalizar_chave_noticia(item.get("titulo", ""), item.get("data_hora", ""))
            if item.get("titulo")
            else ""
        )
        if chave_item:
            chaves_vistas.add(chave_item)
        chave_url = normalizar_chave_url(item.get("url", ""))
        if chave_url:
            chaves_vistas.add(chave_url)

    if not permitir_migracao and arq_json.exists():
        with _CONTROLE_LOCK:
            dados_leg = _ler_arquivo_controle(arq_json)
        bloco_leg = dados_leg.get(chave_low) or {}
        _extrair_chaves_bloco_legado(bloco_leg, chaves_vistas)
        if bloco_leg.get("inicializado"):
            inicializado = True

    if inicializado:
        return chaves_vistas, [], False

    itens_bootstrap = _bootstrap_historico_gmail(
        chave_low,
        titulo_base,
        gmail_service,
        ids_excluir=ids_excluir,
        pasta_resultados=pasta_resultados,
        ultima_data=ultima_data,
    )
    for item in itens_bootstrap:
        chaves_vistas.add(item["chave"])
        chave_url = normalizar_chave_url(item.get("url", ""))
        if chave_url:
            chaves_vistas.add(chave_url)
    return chaves_vistas, itens_bootstrap, bool(gmail_service)


def registrar_noticias_extraidas(
    chave_grupo,
    itens_novos,
    itens_bootstrap=None,
    marcar_inicializado=True,
    caminho_controle=None,
    urls_extras=None,
    caminho_db=None,
    agora=None,
):
    """Persiste de forma thread-safe e transacional os itens e URLs extraídos no SQLite."""
    chave_low = (chave_grupo or "").strip().lower()
    db_path, arq_json = _resolver_alvos_controle_noticias(caminho_controle, caminho_db)
    combinar = list(itens_bootstrap or []) + list(itens_novos or [])
    extras_url = [normalizar_url_noticia(u) for u in (urls_extras or []) if normalizar_url_noticia(u)]
    if not combinar and not extras_url and not marcar_inicializado:
        return

    if arq_json.exists():
        migrar_controle_noticias_para_sqlite(caminho_json=arq_json, caminho_db=db_path, agora=agora)

    registros = []
    vistos = set()
    urls_em_registros = set()
    for item in combinar:
        chave = item.get("chave") or normalizar_chave_noticia(item.get("titulo", ""), item.get("data_hora", ""))
        url_norm = normalizar_url_noticia(item.get("url", ""))
        if not chave or chave in vistos:
            if url_norm and url_norm not in urls_em_registros:
                urls_em_registros.add(url_norm)
                registros.append({
                    "chave": "",
                    "url": url_norm,
                    "titulo": item.get("titulo", ""),
                    "data_hora": item.get("data_hora", ""),
                    "processado_em": item.get("processado_em") or _normalizar_ts_utc_iso(agora, item.get("data_hora", "")),
                })
            continue
        vistos.add(chave)
        if url_norm:
            urls_em_registros.add(url_norm)
        registros.append({
            "chave": chave,
            "url": url_norm,
            "titulo": item.get("titulo", ""),
            "data_hora": item.get("data_hora", ""),
            "processado_em": item.get("processado_em") or _normalizar_ts_utc_iso(agora, item.get("data_hora", "")),
        })

    ts_extra = _normalizar_ts_utc_iso(agora)
    for u_norm in extras_url:
        if u_norm not in urls_em_registros:
            urls_em_registros.add(u_norm)
            registros.append({
                "chave": "",
                "url": u_norm,
                "titulo": "",
                "data_hora": "",
                "processado_em": ts_extra,
            })

    salvar_noticias_processadas_sqlite(
        chave_low,
        registros,
        marcar_inicializado=marcar_inicializado,
        caminho_db=db_path,
        agora=agora,
    )


def deduplicar_eventos_lote_itens(itens, limiar=None):
    """Deduplica matérias do mesmo evento num lote priorizando a mais recente por timestamp (fail-open)."""
    try:
        from .web_sources import clusterizar_eventos_por_recencia

        return clusterizar_eventos_por_recencia(itens, limiar=limiar)
    except Exception as exc:
        logger.debug(f"[Dedup Eventos] Falha ignorada na clusterização (fail-open): {exc}")
        return list(itens or []), {"clusters_com_multiplos": 0, "descartados_antigos": 0, "fundidos_simultaneos": 0}
