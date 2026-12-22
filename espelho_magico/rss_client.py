"""Coletor nativo de feeds RSS (WordPress / Atom) com paginação automática e deduplicação.

Substitui o fluxo externo do `canaltech_bot` / `LeitorPodcast.exe` diretamente dentro
do Espelho Mágico, sem dependências adicionais (usa apenas `requests` + `xml.etree.ElementTree`).
"""
import datetime
import email.utils
import hashlib
import html as html_lib
import re
import sqlite3
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import config
from .deduplicacao import (
    normalizar_chave_noticia,
    normalizar_chave_url,
    normalizar_url_noticia,
    registrar_noticias_extraidas,
)
from .log import escape, logger
from .memoria_editorial import (
    expurgar_noticias_antigas,
    obter_cache_http_rss,
    salvar_cache_http_rss,
)
from .saude import registrar_feed_rss

_FUSO_BRT = datetime.timezone(datetime.timedelta(hours=-3))
_NS_CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
_NS_DC_DATE = "{http://purl.org/dc/elements/1.1/}date"
_NS_ATOM = "{http://www.w3.org/2005/Atom}"
_HEADERS_RSS = {
    "User-Agent": config.RSS_USER_AGENT,
    "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}
_LOCK_SESSAO_RSS = threading.Lock()
_SESSAO_RSS_SINGLETON = None


def _headers_rss():
    return {
        "User-Agent": getattr(config, "RSS_USER_AGENT", None) or _HEADERS_RSS["User-Agent"],
        "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }


def criar_sessao_rss(user_agent=None, max_retries=None, backoff_factor=None):
    """Cria `requests.Session` configurada para RSS com Retry/backoff (429/5xx) e User-Agent realista."""
    retries_n = int(getattr(config, "RSS_MAX_RETRIES", 3) if max_retries is None else max_retries)
    backoff = float(getattr(config, "RSS_BACKOFF_FACTOR", 0.6) if backoff_factor is None else backoff_factor)
    sess = requests.Session()
    cab = _headers_rss()
    if user_agent:
        cab["User-Agent"] = str(user_agent).strip()
    sess.headers.update(cab)
    retry = Retry(
        total=retries_n,
        connect=retries_n,
        read=retries_n,
        status=retries_n,
        backoff_factor=backoff,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "HEAD"]),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    sess.mount("http://", adapter)
    sess.mount("https://", adapter)
    return sess


def _obter_sessao_rss():
    global _SESSAO_RSS_SINGLETON
    with _LOCK_SESSAO_RSS:
        if _SESSAO_RSS_SINGLETON is None:
            _SESSAO_RSS_SINGLETON = criar_sessao_rss()
        return _SESSAO_RSS_SINGLETON


def feed_suporta_paginacao(url_feed, cfg_rss=None):
    """Retorna False para feeds não-WordPress (FeedBurner, XML estáticos ou domínios em `config.json`)."""
    if isinstance(cfg_rss, dict):
        if cfg_rss.get("paginar") is False:
            return False
        urls_sem = {str(u).strip().lower() for u in (cfg_rss.get("urls_sem_paginacao") or ()) if u}
        if (url_feed or "").strip().lower() in urls_sem:
            return False
    try:
        parsed = urlsplit((url_feed or "").strip())
        host = (parsed.hostname or "").lower()
        path_low = (parsed.path or "").lower()
    except Exception:
        return True
    if path_low.endswith(".xml"):
        return False
    dominios_bloqueados = [
        str(d).strip().lower()
        for d in (getattr(config, "RSS_DOMINIOS_SEM_PAGINACAO", None) or ())
        if str(d).strip()
    ]
    for dom in dominios_bloqueados:
        if host == dom or host.endswith("." + dom):
            return False
    return True


def parsear_hora_minima(texto):
    """Converte 'HH:MM' em `(hora, minuto)` ou devolve `None` se vazio/inválido."""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", texto or "")
    if not m:
        return None
    hora, minuto = int(m.group(1)), int(m.group(2))
    if not (0 <= hora <= 23 and 0 <= minuto <= 59):
        return None
    return (hora, minuto)


def janela_horaria_liberada(hora_minima_str, agora=None):
    """Retorna True se o horário atual em BRT atingiu ou passou `hora_minima_str` ('HH:MM')."""
    hm = parsear_hora_minima(hora_minima_str)
    if hm is None:
        return True
    agora_dt = agora or datetime.datetime.now(_FUSO_BRT)
    if agora_dt.tzinfo is not None:
        agora_dt = agora_dt.astimezone(_FUSO_BRT)
    return (agora_dt.hour, agora_dt.minute) >= hm


def _parsear_data_rss(texto):
    """Converte `pubDate` (RFC 2822) ou ISO-8601 para `datetime` em BRT (-03:00)."""
    bruto = (texto or "").strip()
    if not bruto:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(bruto)
        dt = dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(_FUSO_BRT)
    except Exception:
        pass
    try:
        dt = datetime.datetime.fromisoformat(bruto.replace("Z", "+00:00"))
        dt = dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(_FUSO_BRT)
    except Exception:
        return None


def _texto_tag(elemento, *nomes):
    for nome in nomes:
        filho = elemento.find(nome)
        if filho is not None and filho.text and filho.text.strip():
            return filho.text.strip()
    return ""


def parsear_feed_rss(conteudo_xml):
    """Extrai itens de um feed RSS 2.0 (ou Atom) como dicts `{titulo, url, data_pub, data_hora, conteudo_html}`."""
    if not conteudo_xml:
        return []
    bruto = conteudo_xml.decode("utf-8", errors="replace") if isinstance(conteudo_xml, bytes) else str(conteudo_xml)
    bruto = bruto.lstrip("\ufeff \t\r\n")
    idx_xml = bruto.find("<")
    if idx_xml > 0:
        bruto = bruto[idx_xml:]
    root = ET.fromstring(bruto.encode("utf-8"))

    artigos = []
    # RSS 2.0
    itens_rss = root.findall("./channel/item")
    for item in itens_rss:
        titulo = html_lib.unescape(" ".join(_texto_tag(item, "title").split()))
        url = normalizar_url_noticia(_texto_tag(item, "link", "guid"))
        dt_pub = _parsear_data_rss(_texto_tag(item, "pubDate", _NS_DC_DATE))
        data_hora = dt_pub.strftime("%d/%m/%Y às %H:%M") if dt_pub else ""
        corpo = _texto_tag(item, _NS_CONTENT, "description")
        if not titulo or not corpo:
            continue
        artigos.append({
            "titulo": titulo,
            "url": url,
            "data_pub": dt_pub,
            "data_hora": data_hora,
            "conteudo_html": corpo,
        })

    if artigos or itens_rss:
        return artigos

    # Fallback Atom
    for entry in root.findall(f"./{_NS_ATOM}entry"):
        titulo = html_lib.unescape(" ".join(_texto_tag(entry, f"{_NS_ATOM}title").split()))
        url = ""
        for link in entry.findall(f"{_NS_ATOM}link"):
            href = (link.get("href") or "").strip()
            if href and link.get("rel", "alternate") == "alternate":
                url = normalizar_url_noticia(href)
                break
        dt_pub = _parsear_data_rss(_texto_tag(entry, f"{_NS_ATOM}published", f"{_NS_ATOM}updated"))
        data_hora = dt_pub.strftime("%d/%m/%Y às %H:%M") if dt_pub else ""
        corpo = _texto_tag(entry, f"{_NS_ATOM}content", f"{_NS_ATOM}summary")
        if not titulo or not corpo:
            continue
        artigos.append({
            "titulo": titulo,
            "url": url,
            "data_pub": dt_pub,
            "data_hora": data_hora,
            "conteudo_html": corpo,
        })
    return artigos


def _obter_header_http(headers, nome):
    """Lê header HTTP de forma case-insensitive para dicts simples ou CaseInsensitiveDict."""
    if not headers:
        return ""
    try:
        alvo = str(nome).lower()
        for k, v in headers.items():
            if str(k).lower() == alvo and v is not None:
                return str(v).strip()
    except Exception:
        pass
    return ""


def _url_pagina_rss(url_base, pagina):
    if pagina <= 1:
        return url_base
    sep = "&" if "?" in url_base else "?"
    return f"{url_base}{sep}paged={pagina}"


def montar_html_feed_rss(titulo_base, artigos, agora_brt):
    """Monta um documento HTML limpo compatível com `html_cleaner`, `deduplicacao` e fatiamento por artigo."""
    tem_prioridade = any(a.get("prioridade") in ("DESTAQUE", "GIRO_RAPIDO") for a in artigos)
    ordenados = (
        list(artigos)
        if tem_prioridade
        else sorted(
            artigos,
            key=lambda a: (
                a.get("data_pub") or datetime.datetime.min.replace(tzinfo=_FUSO_BRT),
                a.get("titulo", "").lower(),
            ),
        )
    )
    blocos = []
    for art in ordenados:
        url_esc = html_lib.escape(art.get("url") or "", quote=True)
        tit_esc = html_lib.escape(art.get("titulo") or "")
        dt_esc = html_lib.escape(art.get("data_hora") or agora_brt.strftime("%d/%m/%Y às %H:%M"))
        cabecalho_h2 = f'<a href="{url_esc}">{tit_esc}</a>' if url_esc else tit_esc
        attr_url = f' data-url="{url_esc}"' if url_esc else ""
        if art.get("evento_key"):
            attr_url += f' data-evento-key="{html_lib.escape(str(art["evento_key"]), quote=True)}"'
        if art.get("dono_sugerido"):
            attr_url += f' data-dono-sugerido="{html_lib.escape(str(art["dono_sugerido"]), quote=True)}"'
        if art.get("destaque_score") is not None:
            attr_url += f' data-destaque-score="{html_lib.escape(str(art["destaque_score"]), quote=True)}"'
        prio = art.get("prioridade")
        tag_prio = ""
        if prio == "DESTAQUE":
            tag_prio = "<p><strong>[PRIORIDADE: DESTAQUE — matéria completa]</strong></p>\n"
        elif prio == "GIRO_RAPIDO":
            tag_prio = "<p><strong>[PRIORIDADE: GIRO RÁPIDO — 1 frase seca]</strong></p>\n"
        blocos.append(
            f"<article{attr_url}>\n"
            f"{tag_prio}"
            f"<h2>{cabecalho_h2}</h2>\n"
            f"<p>{dt_esc}</p>\n"
            f"<div>{art.get('conteudo_html') or ''}</div>\n"
            f"</article>"
        )
    return (
        "<html><body>\n"
        f"<h1>{html_lib.escape(titulo_base)}</h1>\n"
        f"<p>Coletado via RSS em {agora_brt:%d/%m/%Y %H:%M}</p>\n"
        "<hr/>\n"
        + "\n<hr/>\n".join(blocos)
        + "\n</body></html>"
    )


def coletar_feed_rss(
    chave,
    titulo_base,
    cfg_rss,
    chaves_vistas=None,
    ultima_data=None,
    get=requests.get,
    agora=None,
    caminho_db=None,
):
    """Coleta notícias inéditas de um ou mais feeds RSS paginando automaticamente até o ponto já extraído.

    Retorna uma lista com 0 ou 1 item compatível com `buscar_emails` do pipeline.
    """
    agora_brt = agora or datetime.datetime.now(_FUSO_BRT)
    if agora_brt.tzinfo is not None:
        agora_brt = agora_brt.astimezone(_FUSO_BRT)
    else:
        agora_brt = agora_brt.replace(tzinfo=_FUSO_BRT)

    urls = list(cfg_rss.get("urls") or [])
    if not urls:
        unica = cfg_rss.get("url") or cfg_rss.get("arquivo_url") or ""
        if unica:
            urls = [unica]
    if not urls:
        return []

    max_paginas = max(1, int(cfg_rss.get("max_paginas", 5)))
    janela_dias = max(1, int(cfg_rss.get("janela_dias", 4)))
    limite_janela = agora_brt.date() - datetime.timedelta(days=janela_dias)
    data_corte = max(limite_janela, ultima_data) if ultima_data else (agora_brt.date() - datetime.timedelta(days=min(janela_dias, 2)))

    vistos_execucao = set(chaves_vistas or ())
    coletados = []
    paginas_lidas = 0
    getter = _obter_sessao_rss().get if get is requests.get else get
    headers_rss = _headers_rss()

    feeds_sucesso = []
    for url_feed in urls:
        urls_neste_feed = set()
        feed_ok = False
        feed_status = None
        data_mais_recente = None
        teve_artigo_feed = False
        hash_pag_anterior = None
        max_pags_feed = max_paginas if feed_suporta_paginacao(url_feed, cfg_rss) else 1
        for pagina in range(1, max_pags_feed + 1):
            alvo = _url_pagina_rss(url_feed, pagina)
            req_headers = dict(headers_rss)
            if pagina == 1:
                try:
                    cache_http = obter_cache_http_rss(url_feed, caminho_db=caminho_db)
                    if cache_http.get("etag"):
                        req_headers["If-None-Match"] = cache_http["etag"]
                    if cache_http.get("last_modified"):
                        req_headers["If-Modified-Since"] = cache_http["last_modified"]
                except Exception:
                    pass
            try:
                resp = getter(alvo, headers=req_headers, timeout=20)
            except Exception as e:
                if pagina == 1:
                    logger.warning(f"[yellow]  ⚠ [RSS] Falha ao ler '{escape(alvo)}': {escape(str(e))}[/yellow]")
                    registrar_feed_rss(
                        titulo_base, url_feed, sucesso=False, erro=str(e),
                        agora=agora_brt, urls_ativas_programa=urls,
                    )
                break
            status = getattr(resp, "status_code", 200)
            if pagina == 1 and status == 304:
                logger.info(
                    f"[cyan]  ⏭ [RSS · 304 Not Modified] Sem alterações em '{escape(alvo)}' — parse XML pulado.[/cyan]"
                )
                try:
                    resp_headers = getattr(resp, "headers", None)
                    etag_304 = _obter_header_http(resp_headers, "ETag")
                    lm_304 = _obter_header_http(resp_headers, "Last-Modified")
                    if etag_304 or lm_304:
                        salvar_cache_http_rss(
                            url_feed, etag=etag_304, last_modified=lm_304, caminho_db=caminho_db, agora=agora_brt
                        )
                except Exception:
                    pass
                registrar_feed_rss(
                    titulo_base,
                    url_feed,
                    sucesso=True,
                    status_http=304,
                    agora=agora_brt,
                    urls_ativas_programa=urls,
                    nao_modificado=True,
                )
                break
            if status != 200:
                if pagina == 1:
                    logger.warning(f"[yellow]  ⚠ [RSS] HTTP {status} ao ler '{escape(alvo)}'[/yellow]")
                    registrar_feed_rss(
                        titulo_base, url_feed, sucesso=False, status_http=status, erro=f"HTTP {status}",
                        agora=agora_brt, urls_ativas_programa=urls,
                    )
                break
            if pagina == 1:
                try:
                    resp_headers = getattr(resp, "headers", None)
                    etag_resp = _obter_header_http(resp_headers, "ETag")
                    lm_resp = _obter_header_http(resp_headers, "Last-Modified")
                    if etag_resp or lm_resp:
                        salvar_cache_http_rss(
                            url_feed, etag=etag_resp, last_modified=lm_resp, caminho_db=caminho_db, agora=agora_brt
                        )
                except Exception:
                    pass

            try:
                conteudo = getattr(resp, "content", None) or getattr(resp, "text", "")
                bruto_bytes = conteudo if isinstance(conteudo, bytes) else str(conteudo).encode("utf-8", errors="replace")
                hash_atual = hashlib.sha256(bruto_bytes).hexdigest()
                if pagina > 1 and hash_atual == hash_pag_anterior:
                    break
                hash_pag_anterior = hash_atual
                artigos_pag = parsear_feed_rss(conteudo)
            except Exception as e:
                if pagina == 1:
                    logger.warning(f"[yellow]  ⚠ [RSS] XML inválido em '{escape(alvo)}': {escape(str(e))}[/yellow]")
                    registrar_feed_rss(
                        titulo_base, url_feed, sucesso=False, status_http=status, erro=f"XML inválido: {e}",
                        agora=agora_brt, urls_ativas_programa=urls,
                    )
                break
            feed_ok = True
            feed_status = status
            if not artigos_pag:
                break

            # Se o site ignora ?paged=N e repete exatamente os itens da página anterior (ex.: Tecnoblog), para aqui
            chaves_pag = [a["url"] or a["titulo"] for a in artigos_pag]
            if all(c in urls_neste_feed for c in chaves_pag):
                break
            urls_neste_feed.update(chaves_pag)
            paginas_lidas += 1

            novas_pag = 0
            status_itens = []  # True = antiga ou já vista, False = nova
            for art in artigos_pag:
                teve_artigo_feed = True
                dt_pub = art.get("data_pub")
                if dt_pub is not None:
                    dt_str = dt_pub.date().isoformat()
                    if data_mais_recente is None or dt_str > data_mais_recente:
                        data_mais_recente = dt_str
                eh_antiga = dt_pub is not None and dt_pub.date() < data_corte
                chave_url = normalizar_chave_url(art.get("url", ""))
                chave_td = normalizar_chave_noticia(art["titulo"], art.get("data_hora", ""))
                ja_vista = (chave_url and chave_url in vistos_execucao) or (chave_td in vistos_execucao)

                if eh_antiga or ja_vista:
                    status_itens.append(True)
                    continue

                status_itens.append(False)
                if chave_url:
                    vistos_execucao.add(chave_url)
                vistos_execucao.add(chave_td)
                coletados.append(art)
                novas_pag += 1

            # Para de paginar quando a página não trouxe novidade ou a cauda (3 últimos itens) já chegou no histórico/corte
            cauda = status_itens[-3:] if len(status_itens) >= 3 else status_itens
            if novas_pag == 0 or (cauda and all(cauda)):
                break

        if feed_ok:
            if data_mais_recente is None and teve_artigo_feed:
                data_mais_recente = agora_brt.date().isoformat()
            feeds_sucesso.append((url_feed, feed_status, data_mais_recente))
            registrar_feed_rss(
                titulo_base,
                url_feed,
                sucesso=True,
                status_http=feed_status,
                data_item_mais_recente=data_mais_recente,
                agora=agora_brt,
                urls_ativas_programa=urls,
            )

    try:
        expurgar_noticias_antigas(caminho_db=caminho_db, agora=agora_brt)
    except Exception:
        pass

    resumo_triagem = None
    if coletados:
        from .web_sources import triar_noticias_dois_niveis

        coletados, resumo_triagem = triar_noticias_dois_niveis(
            coletados,
            titulo_base=titulo_base,
            max_destaques=cfg_rss.get("max_destaques"),
            max_giro_items=cfg_rss.get("max_giro_items"),
            max_giro_chars=cfg_rss.get("max_giro_chars"),
        )
        datas_triados = [a["data_pub"].date().isoformat() for a in coletados if a.get("data_pub") is not None]
        data_triagem_recente = max(datas_triados) if datas_triados else agora_brt.date().isoformat()
        for url_feed, feed_status, data_feed_ant in feeds_sucesso:
            if data_feed_ant is None or data_triagem_recente > data_feed_ant:
                registrar_feed_rss(
                    titulo_base,
                    url_feed,
                    sucesso=True,
                    status_http=feed_status,
                    data_item_mais_recente=data_triagem_recente,
                    agora=agora_brt,
                    urls_ativas_programa=urls,
                )

    if not coletados:
        logger.info(f"[dim]  ✔ [RSS] Nenhuma notícia nova para '{escape(titulo_base)}' ({len(urls)} feed(s)).[/dim]")
        return []

    html_agregado = montar_html_feed_rss(titulo_base, coletados, agora_brt)
    logger.info(
        f"[bold cyan]🌐 [RSS] {len(coletados)} notícia(s) nova(s) coletada(s) para '{escape(titulo_base)}' "
        f"({len(urls)} feed(s) · {paginas_lidas} página(s)).[/bold cyan]"
    )
    return [{
        "id": None,
        "assunto": f"{chave} ({agora_brt:%d/%m/%Y})",
        "remetente": chave,
        "data": email.utils.format_datetime(agora_brt),
        "conteudo_html": html_agregado,
        "eh_html": True,
        "url": "",
        "fonte_chave": chave,
        "origem": "rss",
        "triagem_resumo": resumo_triagem,
    }]


def importar_urls_sqlite_legado(mapeamento_dbs, caminho_controle=None, limite_por_db=300):
    """Importa as URLs mais recentes dos bancos `.db` do `canaltech_bot` para `controle_noticias.json`."""
    resumo = {}
    for chave_programa, caminho_db in mapeamento_dbs.items():
        arq = Path(caminho_db)
        if not arq.exists():
            resumo[chave_programa] = 0
            continue
        conn = sqlite3.connect(arq)
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT url FROM (SELECT rowid, url FROM sent_articles ORDER BY rowid DESC LIMIT ?) ORDER BY rowid ASC",
                (limite_por_db,),
            )
            urls = [row[0] for row in cur.fetchall() if row and row[0]]
        finally:
            conn.close()
        if urls:
            registrar_noticias_extraidas(
                chave_programa,
                [],
                marcar_inicializado=True,
                caminho_controle=caminho_controle,
                urls_extras=urls,
            )
        resumo[chave_programa] = len(urls)
    return resumo
