"""Agrupamento de e-mails, numeração de edições, controle de fontes e verificação web/RSS paralela."""
import concurrent.futures
import datetime
import email.utils
import json
import re
import threading
import time
import unicodedata
import urllib.parse
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from . import config
from .consolidacao import _STOPWORDS_RESUMO, extrair_data_de_texto
from .deduplicacao import (
    carregar_historico_noticias,
    extrair_noticias_email,
    normalizar_chave_url,
)
from .log import escape, log_detalhe, logger
from .prompt_renderer import limpar_arquivos_temporarios
from .rss_client import coletar_feed_rss, janela_horaria_liberada

_ALIASES_PREFIXO = {
    "money drops": "moneydrops",
    "tech drops": "techdrops",
    "ai drops": "aidrops",
    "readthepeak.com": "peak",
    "the peak": "peak",
    "sports@thenews.com.br": "tns sports",
    "thechamps@thenewscc.com.br": "tns sports",
    "the champs": "tns sports",
}
_FUSO_BRT = datetime.timezone(datetime.timedelta(hours=-3))

_SLUG_URL_PARA_PREFIXO = {
    "/newsletter/the-news": "the news",
    "/newsletter/sports": "tns sports",
    "/newsletter/money": "tns money",
    "/newsletter/health": "tns health",
    "/newsletter/business": "tns business",
    "/newsletter/jobs": "tns better work",
    "/newsletter/better-work": "tns better work",
    "/newsletter/betterwork": "tns better work",
}

_RE_NIGHT = re.compile(r"(?<![a-z])night(?![a-z])", re.I)
_LOCK_CONTROLE_FONTES = threading.Lock()
_LOCK_CONTROLE_EDICOES = threading.Lock()
_LOCK_HISTORICO_PAUTAS = threading.Lock()
_TITULOS_IGNORAR_HISTORICO = (
    "enquete do dia", "daily poll", "voz dos ouvintes",
    "listener feedback", "hoje eu aprendi", "pensei no chuveiro",
)


def _normalizar_assunto_agrupamento(assunto):
    """Remove emojis/símbolos iniciais do assunto mantendo palavras para casamento de prefixo."""
    bruto = (assunto or "").strip().lower()
    sem_pref = re.sub(r"^[^a-z0-9à-ÿ]+", "", bruto, flags=re.I)
    return re.sub(r"\s+", " ", sem_pref).strip()


def eh_peak_weekend_reader(email_item):
    """Retorna True se o e-mail corresponder à edição de sábado `The Peak Weekend Reader`."""
    if not isinstance(email_item, dict):
        return False
    assunto = _normalizar_assunto_agrupamento(email_item.get("assunto", ""))
    remetente = str(email_item.get("remetente") or "").lower()
    fonte_chave = str(email_item.get("fonte_chave") or "").lower()
    eh_peak = (
        fonte_chave == "peak"
        or "peak" in remetente
        or "readthepeak" in remetente
        or "the peak" in assunto
    )
    return eh_peak and "weekend reader" in assunto


def agrupar_emails(emails, mapeamento):
    """Agrupa por prefixo conhecido (no remetente ou no início do assunto); os demais ficam um por grupo."""
    grupos = {}
    for email_item in emails:
        fonte_explicita = (email_item.get("fonte_chave") or "").lower()
        if fonte_explicita and fonte_explicita in mapeamento:
            grupos.setdefault(fonte_explicita, []).append(email_item)
            continue
        assunto = (email_item.get("assunto") or "").lower()
        assunto_limpo = _normalizar_assunto_agrupamento(assunto)
        remetente = (email_item.get("remetente") or "").lower()
        chave = next(
            (
                p for p in mapeamento
                if p in remetente or assunto.startswith(p) or assunto_limpo.startswith(p)
            ),
            None,
        )
        if chave is None:
            for alias, destino in _ALIASES_PREFIXO.items():
                if destino in mapeamento and (
                    alias in remetente or assunto.startswith(alias) or assunto_limpo.startswith(alias)
                ):
                    chave = destino
                    break
        grupos.setdefault(chave or assunto, []).append(email_item)
    return grupos


def glob_escape(texto):
    return re.sub(r"([\[\]\*\?])", r"[\1]", texto)


def _carregar_controle_edicoes_bruto(caminho=None):
    arq = Path(caminho) if caminho else config.CONTROLE_EDICOES_PATH
    if not arq.exists():
        return {}
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except Exception:
        return {}


def carregar_controle_edicoes_detalhado(caminho=None):
    """Lê `controle_edicoes.json` preservando `numero`, `temporada` (inferida para legados) e `ultima_data`."""
    bruto = _carregar_controle_edicoes_bruto(caminho)
    detalhado = {}
    for chave, valor in bruto.items():
        titulo = str(chave or "").strip()
        if not titulo:
            continue
        temp_padrao = config.obter_regra_temporada_programa(
            titulo,
            data_ref="2026-12-31",
        )["temporada_base"]
        if isinstance(valor, dict):
            bruto_num = valor.get("numero")
            bruto_temp = valor.get("temporada")
            ultima_data = str(valor.get("ultima_data") or "").strip()
        else:
            bruto_num = valor
            bruto_temp = None
            ultima_data = ""
        try:
            num = int(bruto_num)
        except (TypeError, ValueError):
            continue
        if num <= 0:
            continue
        try:
            temp = int(bruto_temp) if bruto_temp is not None else temp_padrao
        except (TypeError, ValueError):
            temp = temp_padrao
        if temp <= 0:
            temp = temp_padrao
        atual = detalhado.get(titulo)
        if atual is None or (temp, num) > (atual["temporada"], atual["numero"]):
            detalhado[titulo] = {
                "numero": num,
                "temporada": temp,
                "ultima_data": ultima_data,
            }
    return detalhado


def carregar_controle_edicoes(caminho=None):
    """Lê `controle_edicoes.json` com o maior número de edição (#N) já emitido por programa."""
    det = carregar_controle_edicoes_detalhado(caminho)
    return {titulo: int(info["numero"]) for titulo, info in det.items()}


def salvar_controle_edicoes(dados, caminho=None):
    """Grava `controle_edicoes.json` de forma atômica para preservar a numeração contínua das edições."""
    arq = Path(caminho) if caminho else config.CONTROLE_EDICOES_PATH
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_name(f"{arq.name}.tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(arq)


def registrar_edicao_processada(titulo_base, numero, caminho=None, temporada=None, data_ref=None):
    """Atualiza a edição (#N) e a temporada ativa de `titulo_base` sem retroceder dentro da mesma temporada.

    Por quê: na virada de temporada (ex.: T2 #365 -> T3 #1), `temporada > temporada_atual` autoriza o reset
    para `#1` gravando `{"numero": 1, "temporada": 3}` para impedir novos resets nas execuções seguintes.
    """
    titulo = (titulo_base or "").strip()
    try:
        num = int(numero)
    except (TypeError, ValueError):
        return 0
    if not titulo or num <= 0:
        return 0
    temp_informada = None
    if temporada is not None:
        try:
            t_int = int(temporada)
            if t_int > 0:
                temp_informada = t_int
        except (TypeError, ValueError):
            temp_informada = None

    data_iso = ""
    if isinstance(data_ref, datetime.datetime):
        data_iso = data_ref.date().isoformat()
    elif isinstance(data_ref, datetime.date):
        data_iso = data_ref.isoformat()
    elif isinstance(data_ref, str) and re.match(r"^\d{4}-\d{2}-\d{2}", data_ref.strip()):
        data_iso = data_ref.strip()[:10]

    with _LOCK_CONTROLE_EDICOES:
        bruto = _carregar_controle_edicoes_bruto(caminho)
        detalhado = carregar_controle_edicoes_detalhado(caminho)
        atual_info = detalhado.get(titulo)
        temp_padrao = config.obter_regra_temporada_programa(titulo, data_ref="2026-12-31")["temporada_base"]
        atual_num = int(atual_info["numero"]) if atual_info else 0
        atual_temp = int(atual_info["temporada"]) if atual_info else temp_padrao
        temp_ef = temp_informada if temp_informada is not None else atual_temp

        if temp_ef > atual_temp:
            # Virada de temporada: reinicia contador para a nova temporada (ex.: T3 #1 / S2 #1).
            novo_num = num
            novo_temp = temp_ef
            registro_novo = {"numero": novo_num, "temporada": novo_temp}
            if data_iso:
                registro_novo["ultima_data"] = data_iso
            bruto[titulo] = registro_novo
            salvar_controle_edicoes(bruto, caminho)
            return novo_num

        if temp_ef < atual_temp:
            # Não retrocede para temporada anterior já superada.
            return atual_num

        novo_num = max(atual_num, num)
        era_dict = isinstance(bruto.get(titulo), dict)
        deve_usar_dict = era_dict or (temp_informada is not None and temp_informada > temp_padrao)
        alterou = (novo_num > atual_num) or (titulo not in bruto) or (deve_usar_dict and not era_dict)
        if alterou:
            if deve_usar_dict:
                reg = dict(bruto.get(titulo)) if era_dict else {}
                reg["numero"] = novo_num
                reg["temporada"] = temp_ef
                if data_iso:
                    reg["ultima_data"] = data_iso
                bruto[titulo] = reg
            else:
                bruto[titulo] = novo_num
            salvar_controle_edicoes(bruto, caminho)
        return novo_num


def sincronizar_controle_edicoes(pasta, caminho=None):
    """Importa para `controle_edicoes.json` os maiores `(temporada, #N)` encontrados em `.md` de `pasta`."""
    pasta_p = Path(pasta) if pasta else None
    encontrados = {}
    if pasta_p and pasta_p.exists():
        for arq in pasta_p.glob("*.md"):
            if not arq.is_file():
                continue
            titulo, temp_arq, num = config.parsear_nome_edicao_arquivo(arq.name)
            if not titulo or not num or num <= 0:
                continue
            temp_base = config.obter_regra_temporada_programa(titulo, data_ref="2026-12-31")["temporada_base"]
            temp_ef = int(temp_arq) if temp_arq is not None else temp_base
            prev = encontrados.get(titulo)
            if prev is None or (temp_ef, num) > (prev[0], prev[1]):
                encontrados[titulo] = (temp_ef, num, temp_arq is not None)
    with _LOCK_CONTROLE_EDICOES:
        bruto = _carregar_controle_edicoes_bruto(caminho)
        detalhado = carregar_controle_edicoes_detalhado(caminho)
        alterou = False
        for titulo, (temp_ef, num, tinha_tag) in encontrados.items():
            info_cur = detalhado.get(titulo)
            cur_par = (int(info_cur["temporada"]), int(info_cur["numero"])) if info_cur else (0, 0)
            if (temp_ef, num) > cur_par:
                temp_base = config.obter_regra_temporada_programa(titulo, data_ref="2026-12-31")["temporada_base"]
                if tinha_tag or temp_ef > temp_base or isinstance(bruto.get(titulo), dict):
                    bruto[titulo] = {"numero": num, "temporada": temp_ef}
                else:
                    bruto[titulo] = num
                alterou = True
        if alterou or (encontrados and not (Path(caminho) if caminho else config.CONTROLE_EDICOES_PATH).exists()):
            salvar_controle_edicoes(bruto, caminho)
        return {k: int(v.get("numero") if isinstance(v, dict) else v) for k, v in bruto.items() if str(k).strip()}


def maior_edicao_existente(pasta, titulo_base, caminho_controle=None, temporada_alvo=None):
    """Retorna a maior edição `#N` existente para `titulo_base`, filtrando por `temporada_alvo` quando informada."""
    maior = 0
    temp_base = config.obter_regra_temporada_programa(titulo_base, data_ref="2026-12-31")["temporada_base"]
    alvo_low = (titulo_base or "").strip().lower()
    pasta_p = Path(pasta) if pasta else None
    if pasta_p and pasta_p.exists():
        for arq in pasta_p.glob(f"{glob_escape(titulo_base)} *#*.md"):
            prog_arq, temp_arq, num_arq = config.parsear_nome_edicao_arquivo(arq.name)
            if not num_arq or prog_arq.strip().lower() != alvo_low:
                continue
            temp_ef = int(temp_arq) if temp_arq is not None else temp_base
            if temporada_alvo is not None and temp_ef != int(temporada_alvo):
                continue
            maior = max(maior, int(num_arq))

    arq_controle = None
    if caminho_controle is not None:
        arq_controle = Path(caminho_controle)
    elif pasta_p:
        try:
            if pasta_p.resolve() == Path(config.RESULTADOS_DIR).resolve():
                arq_controle = Path(config.CONTROLE_EDICOES_PATH)
        except Exception:
            arq_controle = None

    if arq_controle is not None:
        det = carregar_controle_edicoes_detalhado(arq_controle)
        info_ctrl = det.get(titulo_base)
        if info_ctrl is None:
            for k, v in det.items():
                if k.strip().lower() == alvo_low:
                    info_ctrl = v
                    break
        if info_ctrl is not None:
            if temporada_alvo is None or int(info_ctrl["temporada"]) == int(temporada_alvo):
                maior = max(maior, int(info_ctrl["numero"]))
    return maior


def limpar_pasta_resultados_markdown(
    pasta_resultados,
    modo_lote=True,
    programas_atuais=None,
    hoje=None,
):
    """Limpa `.md` temporários de `resultados_markdown/` (tudo em lote; dias anteriores e programa atual no modo avulso)."""
    return limpar_arquivos_temporarios(
        pasta_resultados,
        ".md",
        modo_lote=modo_lote,
        programas_atuais=programas_atuais,
        hoje=hoje,
        rotulo="Markdown(s)",
    )


def nome_fallback(assunto, agora=None):
    agora = agora or datetime.datetime.now()
    base = re.sub(r'[\\/*?:"<>|]', "", assunto)[:50].strip() or "newsletter"
    return base, f"{base}_{agora:%Y%m%d_%H%M%S}.md"


def ultima_data_extraida_local(pasta, titulo_base):
    """Lê os últimos arquivos `.md` de `titulo_base` (legados ou com `T<T>`/`S<T>`) e devolve a maior `datetime.date`."""
    temp_base = config.obter_regra_temporada_programa(titulo_base, data_ref="2026-12-31")["temporada_base"]
    alvo_low = (titulo_base or "").strip().lower()
    arquivos = []
    for arq in Path(pasta).glob(f"{glob_escape(titulo_base)} *#*.md"):
        prog_arq, temp_arq, num_arq = config.parsear_nome_edicao_arquivo(arq.name)
        if num_arq and prog_arq.strip().lower() == alvo_low:
            temp_ef = int(temp_arq) if temp_arq is not None else temp_base
            arquivos.append(((temp_ef, int(num_arq)), arq))
    if not arquivos:
        return None
    arquivos.sort(key=lambda par: par[0], reverse=True)
    datas = []
    for _, arq in arquivos[:3]:
        try:
            primeiras = "\n".join(arq.read_text(encoding="utf-8", errors="ignore").splitlines()[:5])
            dt = extrair_data_de_texto(primeiras)
            if dt:
                datas.append(dt)
        except Exception:
            continue
    return max(datas) if datas else None


def programa_ja_gerado_hoje(
    titulo_base,
    chaves_fontes=None,
    *,
    hoje=None,
    pasta_saida=None,
    pasta_historico=None,
    caminho_controle_edicoes=None,
    caminho_controle_fontes=None,
):
    """Verifica se `titulo_base` já teve edição gerada na data de hoje (artefato `.md`, `controle_edicoes` ou `controle_fontes`)."""
    dt_hoje = hoje or datetime.date.today()
    if isinstance(dt_hoje, datetime.datetime):
        dt_hoje = dt_hoje.date()
    iso_hoje = dt_hoje.isoformat()
    titulo = (titulo_base or "").strip()
    if not titulo:
        return False, ""

    chaves_informadas = {str(c).strip().lower() for c in (chaves_fontes or []) if str(c).strip()}
    fontes_indep = config.fontes_independentes_do_programa(titulo)
    somente_indep = bool(chaves_informadas) and chaves_informadas.issubset(fontes_indep)

    arq_ft = Path(caminho_controle_fontes) if caminho_controle_fontes else None
    controle_ft = carregar_controle_fontes(arq_ft) if (arq_ft and arq_ft.exists()) else {}

    # Fontes independentes (ex.: tns better work em Ata de Reunião) não devem bloquear nem ser bloqueadas
    # pelo .md/controle_edicoes compartilhado com o par principal do mesmo programa no mesmo dia.
    if somente_indep:
        for ch_f in chaves_informadas:
            reg = controle_ft.get(ch_f) or {}
            if str(reg.get("ultima_data") or "").strip()[:10] == iso_hoje:
                return True, f"já gerado hoje ({dt_hoje:%d/%m}) · registrado no controle de fontes"
        return False, ""

    edicao_pode_ser_de_fonte_indep = False
    if fontes_indep and controle_ft:
        indep_hoje = any(
            str((controle_ft.get(f) or {}).get("ultima_data") or "").strip()[:10] == iso_hoje
            for f in fontes_indep
        )
        outras_chaves = {
            pref.strip().lower()
            for pref, dest in (config.MAPEAMENTO_PREFIXOS or {}).items()
            if config._norm_chave_grade(dest) == config._norm_chave_grade(titulo)
            and pref.strip().lower() not in fontes_indep
        } | (chaves_informadas - fontes_indep)
        outras_hoje = any(
            str((controle_ft.get(f) or {}).get("ultima_data") or "").strip()[:10] == iso_hoje
            for f in outras_chaves
        )
        edicao_pode_ser_de_fonte_indep = indep_hoje and not outras_hoje

    if not edicao_pode_ser_de_fonte_indep:
        pastas_visto = set()
        for p in (pasta_saida, pasta_historico):
            if not p:
                continue
            p_path = Path(p)
            chave_p = str(p_path.resolve()) if p_path.exists() else str(p_path)
            if chave_p in pastas_visto:
                continue
            pastas_visto.add(chave_p)
            if p_path.exists() and ultima_data_extraida_local(p_path, titulo) == dt_hoje:
                return True, f"já gerado hoje ({dt_hoje:%d/%m}) · arquivo .md existente"

        arq_ed = Path(caminho_controle_edicoes) if caminho_controle_edicoes else None
        if arq_ed and arq_ed.exists():
            try:
                dados_ed = json.loads(arq_ed.read_text(encoding="utf-8"))
            except Exception:
                dados_ed = {}
            if isinstance(dados_ed, dict):
                alvo_norm = config._norm_chave_grade(titulo)
                for k, val in dados_ed.items():
                    if config._norm_chave_grade(k) == alvo_norm and isinstance(val, dict):
                        if str(val.get("ultima_data") or "").strip()[:10] == iso_hoje:
                            return True, f"já gerado hoje ({dt_hoje:%d/%m}) · registrado no controle de edições"

    if controle_ft:
        titulo_norm = config._norm_chave_grade(titulo)
        chaves_alvo = set(chaves_informadas)
        for pref, dest in (config.MAPEAMENTO_PREFIXOS or {}).items():
            if config._norm_chave_grade(dest) == titulo_norm:
                chaves_alvo.add(pref.strip().lower())
        chaves_alvo -= fontes_indep
        for ch_f in chaves_alvo:
            reg = controle_ft.get(ch_f) or {}
            if str(reg.get("ultima_data") or "").strip()[:10] == iso_hoje:
                return True, f"já gerado hoje ({dt_hoje:%d/%m}) · registrado no controle de fontes"

    return False, ""


def _data_para_rfc2822(data_date):
    dt = datetime.datetime(data_date.year, data_date.month, data_date.day, 9, 0, tzinfo=datetime.timezone.utc)
    return email.utils.format_datetime(dt)


def _inferir_data_de_url(url, html="", data_forcada=None):
    """Extrai data DD-MM-AAAA, AAAA-MM-DD ou por extenso da URL/HTML e devolve em formato RFC 2822."""
    if isinstance(data_forcada, datetime.date):
        return _data_para_rfc2822(data_forcada)
    for fonte in (url, html[:6000]):
        dt = extrair_data_de_texto(fonte)
        if dt:
            return _data_para_rfc2822(dt)
    return email.utils.format_datetime(datetime.datetime.now(datetime.timezone.utc))


def _eh_edicao_night(email_item):
    """Identifica se um item de 'the news' corresponde à edição noturna (NIGHT)."""
    if not email_item:
        return False
    ass = (email_item.get("assunto") or "").lower()
    rem = (email_item.get("remetente") or "").lower()
    url = (email_item.get("url") or "").lower()
    return (
        bool(_RE_NIGHT.search(ass))
        or bool(_RE_NIGHT.search(rem))
        or "🌖" in ass
        or "/p/night" in url
    )


def _chave_cronologica_email(e):
    """Ordena e-mails do grupo em ordem cronológica crescente (noite anterior antes da manhã de hoje)."""
    try:
        dt = email.utils.parsedate_to_datetime(e.get("data", ""))
        dt = dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
        dt_brt = dt.astimezone(_FUSO_BRT)
    except Exception:
        dt = datetime.datetime.max.replace(tzinfo=datetime.timezone.utc)
        dt_brt = dt
    eh_night = 1 if _eh_edicao_night(e) else 0
    return (dt_brt.date(), eh_night, dt)


def _inferir_prefixo_de_url(url, html, filtros_grupo, mapeamento):
    """Identifica o prefixo de `mapeamento` a partir de `--grupo`, do caminho da URL ou do HTML."""
    for filtro in filtros_grupo or []:
        f_low = filtro.lower().strip()
        if f_low in mapeamento:
            return f_low
        for k, v in mapeamento.items():
            if f_low == k.lower() or f_low == v.lower() or f_low in k.lower() or f_low in v.lower():
                return k

    url_low = url.lower()
    for slug, prefixo in _SLUG_URL_PARA_PREFIXO.items():
        if slug in url_low and prefixo in mapeamento:
            return prefixo

    html_low = html[:8000].lower()
    if "thenewscc.beehiiv.com" in url_low and "the news" in mapeamento:
        return "the news"
    if "the news sports" in html_low and "tns sports" in mapeamento:
        return "tns sports"
    if "aidrops" in url_low and "aidrops" in mapeamento:
        return "aidrops"
    if ("moneydrops" in url_low or "money-drops" in url_low) and "moneydrops" in mapeamento:
        return "moneydrops"
    if ("techdrops" in url_low or "tech-drops" in url_low) and "techdrops" in mapeamento:
        return "techdrops"
    if "thejobs.com.br" in url_low and "tns better work" in mapeamento:
        return "tns better work"
    if "readthepeak.com" in url_low and "peak" in mapeamento:
        return "peak"
    for k in sorted(mapeamento, key=len, reverse=True):
        if k.lower() in url_low or k.lower() in html_low:
            return k
    if "thenews.com.br" in url_low and "the news" in mapeamento:
        return "the news"
    return None


def _montar_item_de_html(url, html, filtros_grupo=None, mapeamento=None, data_forcada=None):
    mapeamento = mapeamento or config.MAPEAMENTO_PREFIXOS
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    titulo_pagina = (
        (h1.get_text(" ", strip=True) if h1 else "")
        or (soup.title.get_text(" ", strip=True) if soup.title else "")
        or url
    )
    prefixo = _inferir_prefixo_de_url(url, html, filtros_grupo, mapeamento)
    assunto = f"{prefixo}: {titulo_pagina}" if prefixo else titulo_pagina
    data_rfc = _inferir_data_de_url(url, soup.get_text(" ", strip=True)[:3000], data_forcada=data_forcada)
    return {
        "id": None,
        "assunto": assunto,
        "remetente": prefixo or url,
        "data": data_rfc,
        "conteudo_html": html,
        "eh_html": True,
        "url": url,
        "fonte_chave": prefixo or "",
    }


def _get_sem_cache(get, url, timeout=20):
    """Executa GET tentando contornar cache de CDN quando usando `requests.get` real."""
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    alvo = url
    if get is requests.get:
        sep = "&" if "?" in url else "?"
        alvo = f"{url}{sep}_cb={int(time.time())}"
    return get(alvo, headers=headers, timeout=timeout)


def buscar_email_de_url(url, filtros_grupo=None, mapeamento=None, get=requests.get, data_forcada=None):
    """Baixa uma edição online via URL e monta um dicionário compatível com `buscar_emails`."""
    log_detalhe.info(f"[cyan]➜ Baixando edição a partir da URL: {escape(url)}[/cyan]")
    resposta = _get_sem_cache(get, url, timeout=30)
    resposta.raise_for_status()
    return _montar_item_de_html(url, resposta.text, filtros_grupo, mapeamento, data_forcada=data_forcada)


_BLACKLIST_SEO_URL_SUBSTRS = ("/ofertas", "/cupons", "/guias", "/achados")
_BLACKLIST_SEO_TERMOS_NORM = (
    "oferta", "ofertas", "cupom", "cupons", "promocao", "promocoes",
    "desconto", "esquenta", "12.12", "menor preco", "por menos de",
    "abaixo de r$", "guia de", "guia:", "melhor ", "melhores ",
    "como escolher", "como criar", "passo a passo", "onde assistir",
    "how to watch", "where to watch", "where to stream", "how to stream",
    "review:", "o que tem no seu celular",
)
_STOPWORDS_RSS_AGRUP = {
    "para", "pela", "pelo", "como", "mais", "sobre", "entre", "apos", "antes",
    "contra", "ainda", "novo", "nova", "novos", "novas", "pode", "sera", "foram",
    "com", "sem", "uma", "uns", "das", "dos", "que", "por", "the", "and", "for",
    "with", "from", "that", "this", "into", "over", "after", "about",
}


_BLACKLIST_GAMES_CONSOLE_HACK = (
    "playstation plus", "ps plus", "xbox game pass", "astro bot", "nintendo switch",
)
_BLACKLIST_GUIAS_GAMES_PADRAO = (
    "como desbloquear", "como conseguir", "como encontrar", "como fazer",
    "onde achar", "onde encontrar", "localizacao de", "localizacao dos",
    "localizacao das", "guia de", "guia completo", "guia para",
    "detonado", "walkthrough", "how to", "where to find",
    "melhores builds", "melhor build", "dicas para", "dicas de",
    "passo a passo", "todos os colecionaveis", "trofeus e conquistas",
    "guia de trofeus", "guia de platina", "como pescar", "como usar a camera",
    "should you help", "should you kill", "should you save", "should you spare",
    "should you choose", "mission, explained", "mission explained", "mission guide",
    "quest guide", "side quest", "chapter guide", "ending explained",
    "all endings", "best choice", "choices guide", "romance guide",
    "dilema de", "no primeiro capitulo", "no segundo capitulo",
    "no terceiro capitulo", "no quarto capitulo", "no quinto capitulo",
    "decisao de ajudar", "decisao de auxilia-lo", "ajudar ou nao",
    "vale a pena ajudar", "guia da missao", "guia de missao",
    "como passar", "como vencer", "como derrotar", "como completar",
    "como resolver", "escolhas do capitulo", "finais possiveis",
    "todos os finais", "lista de dicas", "dicas de campanha",
)
_URL_SUBSTRS_GUIAS_GAMES = (
    "/guia/", "/guias/", "/guides/", "/guide/", "/walkthrough/", "/detonado/", "/dicas/",
)
_RE_GUIA_MISSAO_CAMPANHA = re.compile(
    r"(?:"
    r"\bmissao\b[^\n]{0,80}\bdilema\b|"
    r"\bdilema\s+de\s+[a-z0-9_]+\s+em\b|"
    r"\bno\s+(?:primeiro|segundo|terceiro|quarto|quinto|sexto|ultimo)\s+capitulo\b|"
    r"\bdecisao\s+de\s+(?:ajudar|auxiliar|auxilia-lo|salvar|poupar|matar)\s+ou\s+nao\b|"
    r"\bshould\s+you\s+(?:help|kill|save|spare|choose)\b|"
    r"\bmission[,\s]+explained\b|"
    r"\b(?:vc\s+baby)\b[^\n]{0,120}\bmattia\b|"
    r"\bmattia\b[^\n]{0,120}\b(?:vc\s+baby)\b"
    r")",
    re.I,
)
_TERMOS_CINEMA_ANIME_GAMES_PADRAO = (
    "anime", "animes", "manga", "mangas", "studio ghibli", "hayao miyazaki",
    "slam dunk", "ethan hawke", "cinema", "cinemas", "bilheteria",
    "box office", "roteiro", "cineasta", "longa-metragem", "movie",
    "movies", "serie de tv", "tv series", "live-action", "live action",
    "crunchyroll", "oscar", "emmy", "globo de ouro", "banheiros publicos",
    "kamakura", "angry birds movie",
)
_URL_PADROES_CINEMA_ANIME_GAMES_PADRAO = (
    "/movies/", "/tv/", "/anime/", "/cinema/", "/series/", "/filmes/",
    "-movie-", "/ethan-hawke/", "/hayao-miyazaki/", "/slam-dunk/",
)
_TERMOS_FOCO_GAME_EXCECAO_PADRAO = (
    "gameplay", "console", "consoles", "ps5", "ps4", "playstation",
    "xbox", "nintendo switch", "switch 2", "steam", "epic games", "gog",
    "pc gamer", "rpg de acao", "mmorpg", "dlc", "patch",
    "atualizacao do jogo", "jogo de tiro", "jogo gratuito", "jogos gratuitos",
    "videogame", "video game", "desenvolvedora", "estudio de jogos",
    "esports", "e-sports", "counter-strike", "valorant", "riot games",
    "rockstar", "capcom", "ubisoft", "fromsoftware", "naughty dog",
    "grinding gear", "the game awards", "goty", "lista de desejos",
    "wishlist", "jogabilidade", "nintendo", "zelda", "dungeons & dragons",
)
_RE_ASSUNTO_PRINCIPAL_AUDIOVISUAL = re.compile(
    r"(?:"
    r"\b(?:angry\s+birds\s+movie|the\s+angry\s+birds\s+movie)\b|"
    r"\banime\s+(?:produzido|descartado|revive|causa\s+revolta)\b|"
    r"\bfas\s+do\s+anime\b|"
    r"\b(?:cinema\s+e\s+animac|sucessos?\s+de\s+bilheteria|roteiro\s+em\s+uma\s+rodovia)\b|"
    r"\b(?:studio\s+ghibli|hayao\s+miyazaki|ethan\s+hawke|slam\s+dunk)\b"
    r")",
    re.I,
)
_RE_GAMES_CONSOLES_BLOQUEADOS = re.compile(
    r"\b(?:playstation\s+plus|ps\s+plus|xbox\s+game\s+pass|game\s+pass|"
    r"astro\s+bot|nintendo\s+switch|steam\s+deck|xbox\s+series(?:\s+[xs])?|"
    r"ps5|ps6)\b",
    re.I,
)
_RE_GAMES_PAUTA_PURO = re.compile(
    r"(?:\b(?:the\s+game\s+awards|tga|goty|jogo\s+do\s+ano|gta\s*(?:6|vi)|"
    r"grand\s+theft\s+auto|the\s+witcher|kotor|knights\s+of\s+the\s+old\s+republic|"
    r"lost\s+order|crystal\s+dynamics|rockstar(?:\s+games)?|saber\s+interactive|"
    r"larian\s+studios|fromsoftware|naughty\s+dog|cd\s+projekt|"
    r"gameplay|patch\s+notes|dlc|esports|e-sports|videogame|video\s+game)\b|"
    r"\bremak(?:e|es)\s+d[eo]\s+(?:um\s+)?jogo\b|\bremaster(?:izacao)?\s+d[eo]\s+(?:um\s+)?jogo\b)",
    re.I,
)
_RE_AUDIOVISUAL_EXCECAO = re.compile(
    r"\b(?:serie|series|filme|filmes|longa|longa-metragem|temporada|episodio|episodios|"
    r"adaptacao|adaptacoes|adaptation|live-action|live\s+action|animacao|cinema|cinemas|bilheteria|"
    r"elenco|cast|casting|showrunner|hbo|netflix|prime\s+video|disney\+|disney\s+plus|apple\s+tv|"
    r"paramount|globoplay|oscar|emmy|globo\s+de\s+ouro|ator|atriz|roteirista|cineasta|"
    r"movie|movies|film|films|filmmaker|actress|actor|director|screenwriter|"
    r"broadway|box\s+office|hollywood|disney|marvel|warner|universal\s+pictures|"
    r"sony\s+pictures|columbia\s+pictures|illumination|a24|lionsgate|lucasfilm|pixar|"
    r"tv\s+show|television|streaming|biopic|sitcom|theatrical|nos\s+cinemas|telonas|"
    r"tv\s+ratings?|ratings\b|nielsen|viewers\b|broadcast|kennedy\s+center|honors\b|academy\s+awards?\b|"
    r"emmys?|oscars?|grammys?|tonys?|bafta|golden\s+globes?|"
    r"trailer\s+d[eo]\s+filme|teaser\s+d[eo]\s+filme|cartaz\s+d[eo]\s+filme|wes\s+ball)\b",
    re.I,
)
_URL_SUBSTRS_AUDIOVISUAL_PIPOCA = (
    "/filmes/", "/filme/", "/film/", "/films/", "/movies/", "/movie/",
    "/series/", "/serie/", "/tv/", "/streaming/", "/cinema/",
)
_RE_CIBER_EXCECAO = re.compile(
    r"\b(?:cve-\d+|cve|cvss|zero-day|vulnerabilidade|brecha|falha\s+critica|"
    r"ransomware|malware|vazamento\s+de\s+dados|ataque\s+hacker|invasao|"
    r"phishing|exploit|trojan|backdoor)\b",
    re.I,
)
_RE_FORA_ESPORTE_GATILHOS = re.compile(
    r"\b(?:alzheimer|associacao\s+de\s+alzheimer|demencia|parkinson|"
    r"ministerio\s+da\s+saude|vacinacao|sus|"
    r"lula|fhc|fernando\s+henrique\s+cardoso|bolsonaro|"
    r"stf|supremo\s+tribunal\s+federal|congresso\s+nacional|"
    r"camara\s+dos\s+deputados|senado\s+federal|"
    r"reforma\s+tributaria|arcabouco\s+fiscal|ajuste\s+fiscal|"
    r"partido\s+liberal|davi\s+alcolumbre|eleicoes\s+presidenciais|"
    r"selic|copom|ipca)\b",
    re.I,
)
_TERMOS_CONTEXTO_ESPORTIVO_BASE = (
    "futebol", "brasileirao", "libertadores", "champions", "premier league",
    "laliga", "bundesliga", "serie a", "copa do mundo", "copa do brasil",
    "selecao", "cbf", "fifa", "uefa", "conmebol", "clube", "clubes",
    "tecnico", "treinador", "jogador", "jogadores", "atleta", "atacante",
    "meia", "volante", "zagueiro", "lateral", "goleiro", "artilheiro",
    "estadio", "arena", "gol", "gols", "placar", "campeonato", "rodada",
    "torneio", "nba", "nfl", "ufc", "f1", "formula 1", "tenis", "volei",
    "basquete", "natacao", "atletismo", "olimpiada", "esporte", "esportivo",
    "mercado da bola", "transferencia", "contratacao",
)
_RE_CONTEXTO_ESPORTIVO_CACHE = None


def _regex_contexto_esportivo():
    global _RE_CONTEXTO_ESPORTIVO_CACHE
    if _RE_CONTEXTO_ESPORTIVO_CACHE is not None:
        return _RE_CONTEXTO_ESPORTIVO_CACHE
    clubes = [
        _norm_sem_acento_rss(c)
        for c in ((getattr(config, "FUTEBOL", None) or {}).get("clubes_destaque") or [])
        if str(c).strip()
    ]
    todos = sorted(set(_TERMOS_CONTEXTO_ESPORTIVO_BASE) | set(clubes), key=len, reverse=True)
    padrao = "|".join(re.escape(t).replace(r"\ ", r"\s+") for t in todos if t)
    _RE_CONTEXTO_ESPORTIVO_CACHE = re.compile(rf"\b(?:{padrao})\b", re.I)
    return _RE_CONTEXTO_ESPORTIVO_CACHE
_TERMOS_QUENTES_TECH = (
    "cve", "cvss", "zero-day", "vazamento", "anatel", "pl ", "imposto",
    "ia", "microsoft", "google", "openai", "anthropic", "linux", "apple",
)
_TERMOS_QUENTES_GAMES = (
    "gta", "playstation", "xbox", "nintendo", "steam", "game awards",
    "remake", "trailer", "ubisoft", "rockstar", "sony",
)
_TERMOS_QUENTES_CINEMA = (
    "trailer", "estreia", "marvel", "dc", "vingadores", "duna",
    "star wars", "hbo", "netflix", "bilheteria", "oscar",
)
_TERMOS_QUENTES_ESPORTES = (
    "brasileirao", "libertadores", "champions", "copa do brasil", "selecao",
    "cbf", "fifa", "final", "titulo", "demissao", "tecnico", "contratacao",
    "lesao", "recorde", "classificacao", "rebaixamento", "derbi", "classico",
    "flamengo", "palmeiras", "corinthians", "sao paulo", "real madrid",
    "barcelona", "nba", "nfl", "ufc", "f1",
)
_TERMOS_ENCHIMENTO_RSS = (
    "trilha sonora", "lista de faixas", "primeiras reacoes", "curiosidades",
)
_TERMOS_ANCORA_RSS = (
    "vencedor", "vencedores", "ganhador", "ganhadores", "jogo do ano", "goty",
    "todos os anuncios", "todos os trailers", "resumo", "lista completa",
    "premiados", "melhores do ano",
)


def _norm_sem_acento_rss(texto):
    sem_ac = "".join(
        ch for ch in unicodedata.normalize("NFKD", (texto or "").strip().lower())
        if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", sem_ac).strip()


def _limpar_html_breve_escopo(texto):
    bruto = re.sub(r"<[^>]+>", " ", str(texto or ""))
    return re.sub(r"\s+", " ", bruto).strip()


_RE_GUIA_ONDE_ASSISTIR_TV = re.compile(
    r"\b(?:(?:how|where)\s+to\s+(?:watch|stream)|onde\s+assistir|como\s+assistir)\b",
    re.I,
)


def _eh_guia_detonado_games(titulo, url="", corpo=""):
    """Detecta guias, detonados, escolhas de capítulo/missão ou walkthroughs de gameplay em games."""
    t_norm = _norm_sem_acento_rss(titulo)
    u_norm = _norm_sem_acento_rss(url)
    c_norm = _norm_sem_acento_rss(_limpar_html_breve_escopo(corpo)[:400])
    # Guias de TV/streaming ('How to Watch' / 'Where to Stream') pertencem ao filtro SEO, não a detonado de game.
    if _RE_GUIA_ONDE_ASSISTIR_TV.search(t_norm) and not (
        _RE_GAMES_CONSOLES_BLOQUEADOS.search(t_norm) or _RE_GAMES_PAUTA_PURO.search(t_norm)
    ):
        return False
    if any(seg in u_norm for seg in _URL_SUBSTRS_GUIAS_GAMES):
        return True
    u_slug = u_norm.replace("-", " ").replace("_", " ")
    extras = getattr(config, "BLACKLIST_GUIAS_GAMES", None) or ()
    termos = tuple(
        dict.fromkeys(
            list(_BLACKLIST_GUIAS_GAMES_PADRAO)
            + [_norm_sem_acento_rss(x) for x in extras if _norm_sem_acento_rss(x)]
        )
    )
    termos_ambiguos_finais = {"todos os finais", "finais possiveis", "all endings"}
    rx_ctx_guia_real = re.compile(
        r"\b(?:guia|detonado|passo\s+a\s+passo|walkthrough|guide|how\s+to|"
        r"como\s+(?:desbloquear|conseguir|fazer|obter|liberar|alcancar|ver)|"
        r"unlock|get\s+all)\b",
        re.I,
    )
    alvo_tit_url_corpo = f"{t_norm} {u_slug} {c_norm}".strip()
    casados = [
        termo for termo in termos
        if termo and re.search(rf"(?<!\w){re.escape(termo)}(?!\w)", alvo_tit_url_corpo)
    ]
    if casados:
        # Evita falso positivo em notícias de design/narrativa (ex.: "The Witcher 4 não vai ignorar os finais de seu antecessor").
        if all(t in termos_ambiguos_finais for t in casados):
            if rx_ctx_guia_real.search(alvo_tit_url_corpo):
                return True
        else:
            return True
    if _RE_GUIA_MISSAO_CAMPANHA.search(alvo_tit_url_corpo):
        return True
    return False


def _limpar_serie_hardware_games(texto):
    """Remove referências de console/linha de hardware (`Xbox Series X`, `série 500`, `série AI Max`) antes de checar séries de TV."""
    sem_xbox = re.sub(r"\bxbox\s+series(?:\s+[xs])?\b", " xbox ", str(texto or ""), flags=re.I)
    return re.sub(
        r"\b(?:serie|series)\s+(?:\d+[a-z0-9]*|ai(?:\s+max)?|rtx|gtx|rx|ryzen|zen|core|pro|ultra|retro)\b",
        " ",
        sem_xbox,
        flags=re.I,
    )


def _eh_cinema_anime_sem_foco_game(titulo, url="", corpo=""):
    """Bloqueia no `Controle Quebrado` pautas puras de cinema, TV e anime sem foco em videogame ou hardware gamer."""
    try:
        t_norm = _norm_sem_acento_rss(titulo)
        u_norm = _norm_sem_acento_rss(url)
        c_norm = _norm_sem_acento_rss(_limpar_html_breve_escopo(corpo)[:400])
        u_slug = u_norm.replace("-", " ").replace("_", " ")

        url_padroes = tuple(
            dict.fromkeys(
                list(_URL_PADROES_CINEMA_ANIME_GAMES_PADRAO)
                + [_norm_sem_acento_rss(x) for x in (getattr(config, "URL_PADROES_CINEMA_ANIME_GAMES", None) or ()) if _norm_sem_acento_rss(x)]
            )
        )
        # Inclui franquias literárias/audiovisuais e sinais de trailer cinematográfico sem exigir a palavra literal "filme".
        termos_cine = tuple(
            dict.fromkeys(
                list(_TERMOS_CINEMA_ANIME_GAMES_PADRAO)
                + [_norm_sem_acento_rss(x) for x in (getattr(config, "TERMOS_CINEMA_ANIME_BLOQUEADOS_GAMES", None) or ()) if _norm_sem_acento_rss(x)]
                + [_norm_sem_acento_rss(x) for x in (getattr(config, "FRANQUIAS_AUDIOVISUAL_BLOQUEADAS_GAMES", None) or ()) if _norm_sem_acento_rss(x)]
            )
        )
        termos_game = tuple(
            dict.fromkeys(
                list(_TERMOS_FOCO_GAME_EXCECAO_PADRAO)
                + [_norm_sem_acento_rss(x) for x in (getattr(config, "TERMOS_FOCO_GAME_EXCECAO", None) or ()) if _norm_sem_acento_rss(x)]
            )
        )
        termos_hw = tuple(
            dict.fromkeys(
                _norm_sem_acento_rss(x)
                for x in (getattr(config, "TERMOS_HARDWARE_EXCECAO_GAMES", None) or ())
                if _norm_sem_acento_rss(x)
            )
        )

        tit_url_raw = f"{t_norm} {u_slug}".strip()
        tit_url_sem_hw = _limpar_serie_hardware_games(tit_url_raw)
        tit_url_corpo = _limpar_serie_hardware_games(f"{tit_url_raw} {c_norm}".strip())

        # Hardware/periféricos gamer ou título explicitamente focado em videogame sem gancho audiovisual inequívoco passam sempre.
        sinal_hw = any(re.search(rf"(?<!\w){re.escape(th)}(?!\w)", tit_url_raw) for th in termos_hw if th)
        sinal_game_tit = any(re.search(rf"(?<!\w){re.escape(tg)}(?!\w)", tit_url_raw) for tg in termos_game if tg)

        sinal_url = any(seg in u_norm for seg in url_padroes if seg)
        sinal_cine_tit = sinal_url or any(
            re.search(rf"(?<!\w){re.escape(termo)}(?!\w)", tit_url_sem_hw)
            for termo in termos_cine
            if termo
        )
        sinal_cine = sinal_cine_tit or any(
            re.search(rf"(?<!\w){re.escape(termo)}(?!\w)", tit_url_corpo)
            for termo in termos_cine
            if termo
        )
        if not sinal_cine:
            return False

        # Se o assunto central explícito for filme/anime/cineasta (ex.: Angry Birds Movie 3, Ethan Hawke, Miyazaki, Slam Dunk),
        # bloqueia mesmo que mencione personagem originário de games.
        if _RE_ASSUNTO_PRINCIPAL_AUDIOVISUAL.search(tit_url_corpo):
            return True

        # Em hardware ou notícia cujo título já é claramente de jogo, só barra se houver sinal audiovisual inequívoco no título/URL.
        sinais_av_fortes_tit = (
            "filme", "filmes", "movie", "movies", "cinema", "cinemas", "nos cinemas",
            "bilheteria", "temporada", "episodio", "episodios", "anime", "animes",
            "manga", "rotten tomatoes", "cena pos-creditos", "trailer do filme",
            "teaser do filme", "elenco do filme", "vingadores", "doutor destino",
            "duna", "star trek", "o senhor dos aneis", "lord of the rings",
            "live-action", "live action", "serie de tv", "tv series",
        )
        tem_av_inequivoco_tit = any(
            re.search(rf"(?<!\w){re.escape(sa)}(?!\w)", tit_url_sem_hw)
            for sa in sinais_av_fortes_tit
        )
        # Se a menção audiovisual veio apenas no corpo (ex.: "James Bond movies" numa notícia sobre `007 First Light Sequel`),
        # libera quando houver sinal claro de sequência/campanha/estúdio gamer sem marcador audiovisual forte no título.
        if not sinal_cine_tit and not tem_av_inequivoco_tit:
            if re.search(
                r"\b(?:007\s+first\s+light|io\s+interactive|sequel|prequel|remake|remaster|"
                r"campaign|story\s+mode|playable|co-op|developer|developers)\b",
                tit_url_corpo,
                re.I,
            ):
                return False
        if (sinal_hw or sinal_game_tit) and not tem_av_inequivoco_tit:
            return False

        # Mantém apenas se o foco principal no título/lead for videogame de fato.
        tit_lead = _limpar_serie_hardware_games(f"{tit_url_raw} {c_norm[:220]}".strip())
        tem_foco_game = any(
            re.search(rf"(?<!\w){re.escape(tg)}(?!\w)", tit_lead)
            for tg in termos_game
            if tg
        )
        return not tem_foco_game
    except Exception as exc:
        logger.debug(f"[Escopo] Falha ignorada em _eh_cinema_anime_sem_foco_game ({exc}).")
        return False


def _eh_esporte_sem_gancho_audiovisual(titulo, url="", corpo=""):
    """Bloqueia no `Pipoca Vencida` disputas puramente esportivas sem gancho cinematográfico ou de série."""
    try:
        termos_esp = tuple(
            dict.fromkeys(
                _norm_sem_acento_rss(x)
                for x in (getattr(config, "TERMOS_ESPORTE_BLOQUEADOS_PIPOCA", None) or ())
                if _norm_sem_acento_rss(x)
            )
        )
        if not termos_esp:
            return False
        t_norm = _norm_sem_acento_rss(titulo)
        u_norm = _norm_sem_acento_rss(url).replace("-", " ").replace("_", " ")
        c_norm = _norm_sem_acento_rss(_limpar_html_breve_escopo(corpo)[:400])
        alvo = f"{t_norm} {u_norm} {c_norm[:260]}".strip()

        tem_esporte_tit = any(
            re.search(rf"(?<!\w){re.escape(te)}(?!\w)", t_norm)
            for te in termos_esp
        )
        # Se o título já tem âncora audiovisual explícita e nenhum termo esportivo está no título,
        # menção incidental no corpo (ex.: anúncio em intervalo da NFL/NBA ou "scored 100") não barra cinema/TV.
        if not tem_esporte_tit and _RE_AUDIOVISUAL_EXCECAO.search(t_norm):
            return False

        tem_esporte = tem_esporte_tit or any(
            re.search(rf"(?<!\w){re.escape(te)}(?!\w)", alvo)
            for te in termos_esp
        )
        if not tem_esporte:
            return False

        exc_av = tuple(
            dict.fromkeys(
                _norm_sem_acento_rss(x)
                for x in (getattr(config, "TERMOS_AUDIOVISUAL_EXCECAO_PIPOCA", None) or ())
                if _norm_sem_acento_rss(x)
            )
        )
        tem_gancho_audiovisual = bool(_RE_AUDIOVISUAL_EXCECAO.search(alvo)) or any(
            re.search(rf"(?<!\w){re.escape(av)}(?!\w)", alvo)
            for av in exc_av
        )
        return not tem_gancho_audiovisual
    except Exception:
        return False


def eh_fora_de_escopo_programa(titulo, url="", corpo="", programa=""):
    """Verifica filtros temáticos estritos por programa. Retorna `(bloqueado, motivo)` (fail-open)."""
    try:
        prog_norm = _norm_sem_acento_rss(programa)
        if not prog_norm:
            return False, ""
        t_norm = _norm_sem_acento_rss(titulo)
        u_norm = _norm_sem_acento_rss(url)
        c_norm = _norm_sem_acento_rss(_limpar_html_breve_escopo(corpo)[:500])
        tit_url = f"{t_norm} {u_norm}".strip()
        texto_ini = f"{tit_url} {c_norm[:350]}".strip()

        if "hackeando" in prog_norm or "seguranca" in prog_norm:
            eh_game = bool(
                _RE_GAMES_CONSOLES_BLOQUEADOS.search(tit_url)
                or _RE_GAMES_PAUTA_PURO.search(tit_url)
                or any(p in tit_url for p in _BLACKLIST_GAMES_CONSOLE_HACK)
            )
            if eh_game and not _RE_CIBER_EXCECAO.search(texto_ini):
                logger.info(f"escopo_rss: barrado em '{escape(programa)}' (games): {escape(str(titulo)[:70])}")
                return True, "fora_escopo_games_hackeando"

        elif "pipoca" in prog_norm or "entretenimento" in prog_norm or "cinema" in prog_norm:
            guia_tv_watch = bool(_RE_GUIA_ONDE_ASSISTIR_TV.search(t_norm))
            eh_game_puro = bool(
                _RE_GAMES_PAUTA_PURO.search(tit_url)
                or _RE_GAMES_CONSOLES_BLOQUEADOS.search(tit_url)
                or (not guia_tv_watch and _eh_guia_detonado_games(titulo, url, corpo=corpo))
            )
            # Por quê: títulos de audiência de TV/premiações (ex.: 'TV Ratings: Kennedy Center Honors') nunca devem
            # cair como game puro por menção lateral no corpo quando não citam console/jogo no próprio título.
            tit_av_inequivoco = bool(
                re.search(
                    r"\b(?:tv\s+ratings?|box\s+office|kennedy\s+center\s+honors|emmys?|oscars?|grammys?|golden\s+globes?)\b",
                    t_norm,
                )
            )
            tit_tem_game = bool(
                _RE_GAMES_CONSOLES_BLOQUEADOS.search(t_norm)
                or _RE_GAMES_PAUTA_PURO.search(t_norm)
            )
            if (tit_av_inequivoco or guia_tv_watch) and not tit_tem_game:
                eh_game_puro = False
            url_eh_audiovisual = any(seg in u_norm for seg in _URL_SUBSTRS_AUDIOVISUAL_PIPOCA)
            exc_av_cfg = tuple(
                dict.fromkeys(
                    _norm_sem_acento_rss(x)
                    for x in (getattr(config, "TERMOS_AUDIOVISUAL_EXCECAO_PIPOCA", None) or ())
                    if _norm_sem_acento_rss(x) and _norm_sem_acento_rss(x) not in {"trailer", "teaser"}
                )
            )
            texto_sem_hw = _limpar_serie_hardware_games(texto_ini)
            tem_adaptacao_audiovisual = (
                bool(_RE_AUDIOVISUAL_EXCECAO.search(texto_sem_hw))
                or any(re.search(rf"(?<!\w){re.escape(av)}(?!\w)", texto_sem_hw) for av in exc_av_cfg)
                or (
                    url_eh_audiovisual
                    and not _eh_guia_detonado_games(titulo, url, corpo=corpo)
                    and not re.search(r"\b(?:gameplay|patch\s+notes|dlc|walkthrough|detonado|ps\s+plus|game\s+pass)\b", tit_url)
                )
            )
            if eh_game_puro and not tem_adaptacao_audiovisual:
                logger.info(f"escopo_rss: barrado em '{escape(programa)}' (game puro): {escape(str(titulo)[:70])}")
                return True, "fora_escopo_games_pipoca"
            if _eh_esporte_sem_gancho_audiovisual(titulo, url=url, corpo=corpo):
                logger.info(f"escopo_rss: barrado em '{escape(programa)}' (esporte sem audiovisual): {escape(str(titulo)[:70])}")
                return True, "fora_escopo_esporte_pipoca"

        elif "controle quebrado" in prog_norm or "noticias de games" in prog_norm or "games" in prog_norm:
            if _eh_guia_detonado_games(titulo, url, corpo=corpo):
                logger.info(f"escopo_rss: barrado em '{escape(programa)}' (guia/detonado): {escape(str(titulo)[:70])}")
                return True, "guia_detonado_controle_quebrado"
            if _eh_cinema_anime_sem_foco_game(titulo, url, corpo=corpo):
                logger.info(f"escopo_rss: barrado em '{escape(programa)}' (cinema/série/anime): {escape(str(titulo)[:70])}")
                return True, "fora_escopo_cinema_anime_controle_quebrado"

        elif "gol contra" in prog_norm or "tns sports" in prog_norm or "esporte" in prog_norm:
            if _RE_FORA_ESPORTE_GATILHOS.search(texto_ini) and not _regex_contexto_esportivo().search(texto_ini):
                logger.info(f"escopo_rss: barrado em '{escape(programa)}' (fora esportes): {escape(str(titulo)[:70])}")
                return True, "fora_escopo_esportes"

        return False, ""
    except Exception as exc:
        logger.debug(f"[Escopo] Falha ignorada ao verificar escopo ({exc}).")
        return False, ""


def _eh_ruido_seo_comercial(url, titulo=""):
    u_norm = _norm_sem_acento_rss(url)
    t_norm = _norm_sem_acento_rss(titulo)
    if any(p in u_norm for p in _BLACKLIST_SEO_URL_SUBSTRS):
        return True
    if any(p in t_norm or p in u_norm for p in _BLACKLIST_SEO_TERMOS_NORM):
        return True
    return False


_RE_GANCHO_EVERGREEN_ID = re.compile(r"\b(?:CVE-\d{4}-\d{4,}|Storm-\d+|APT\d+|KB\d{6,})\b", re.I)
_RE_GANCHO_EVERGREEN_DATA = re.compile(
    r"\b(?:\d{1,2}/\d{1,2}(?:/\d{2,4})?|(?:janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\s+de\s+202\d)\b",
    re.I,
)
_RE_GANCHO_EVERGREEN_VALOR = re.compile(
    r"(?:(?:R|US)\$\s*\d|\b\d+(?:[.,]\d+)?\s*%|\b\d+(?:[.,]\d+)?\s*(?:milh(?:ão|ões)|bilh(?:ão|ões)|trilh(?:ão|ões))\b)",
    re.I,
)
_RE_GANCHO_EVERGREEN_ACAO = re.compile(
    r"\b(?:anunciou|lan[çc]ou|corrigiu|demitiu|comprou|adquiriu|aprovou|multou|proibiu|vazou|sofreu\s+ataque|publicou\s+patch|emitiu\s+alerta)\b",
    re.I,
)


def eh_artigo_evergreen_sem_gancho(titulo, corpo="", programa=""):
    """Descarta artigos evergreen/tutorial genéricos sem gancho noticioso nos programas configurados."""
    try:
        prog_norm = _norm_sem_acento_rss(programa)
        if not prog_norm:
            return False, ""
        progs_cfg = getattr(config, "PROGRAMAS_COM_FILTRO_EVERGREEN", None) or ()
        progs_set = {_norm_sem_acento_rss(p) for p in progs_cfg if str(p).strip()}
        if prog_norm not in progs_set:
            return False, ""
        padroes_raw = getattr(config, "PADROES_TITULO_EVERGREEN", None) or ()
        padroes = [_norm_sem_acento_rss(p) for p in padroes_raw if str(p).strip()]
        if not padroes:
            return False, ""
        tit_norm = _norm_sem_acento_rss(titulo)
        if not any(p in tit_norm for p in padroes):
            return False, ""

        corpo_limpo = re.sub(r"<[^>]+>", " ", str(corpo or ""))
        corpo_limpo = re.sub(r"\s+", " ", corpo_limpo).strip()[:1500]
        amostra = f"{titulo} {corpo_limpo}"
        if (
            _RE_GANCHO_EVERGREEN_ID.search(amostra)
            or _RE_GANCHO_EVERGREEN_DATA.search(amostra)
            or _RE_GANCHO_EVERGREEN_VALOR.search(amostra)
            or _RE_GANCHO_EVERGREEN_ACAO.search(amostra)
        ):
            return False, ""
        logger.info(f"Filtro evergreen ({programa}): descartado '{str(titulo)[:65]}'")
        return True, "evergreen_sem_gancho"
    except Exception as exc:
        logger.debug(f"[Evergreen] Checagem ignorada (fail-open: {exc}).")
        return False, ""


def eh_lixo_seo_rss(url, titulo="", programa="", corpo=""):
    """Retorna True se URL, título ou escopo baterem com a blacklist anti-lixo, filtro temático ou evergreen."""
    if _eh_ruido_seo_comercial(url, titulo):
        return True
    bloqueado, _ = eh_fora_de_escopo_programa(titulo, url=url, corpo=corpo, programa=programa)
    if bloqueado:
        return True
    evergreen, _ = eh_artigo_evergreen_sem_gancho(titulo, corpo=corpo, programa=programa)
    if evergreen:
        return True
    return False


def ranquear_e_camadas_rss(itens, titulo_base="", max_destaques=5, max_giro_chars=450):
    """Ordena blocos RSS por relevância editorial e divide em DESTAQUE (top N) e GIRO_RAPIDO (truncado)."""
    lista = [dict(it) for it in (itens or [])]
    if not lista:
        return []

    prog_norm = _norm_sem_acento_rss(titulo_base)
    if "gol contra" in prog_norm or "sport" in prog_norm or "esporte" in prog_norm:
        termos_quentes = _TERMOS_QUENTES_ESPORTES
    elif "controle" in prog_norm or "game" in prog_norm:
        termos_quentes = _TERMOS_QUENTES_GAMES
    elif "pipoca" in prog_norm or "cinema" in prog_norm or "entretenimento" in prog_norm:
        termos_quentes = _TERMOS_QUENTES_CINEMA
    else:
        termos_quentes = _TERMOS_QUENTES_TECH

    pontuados = []
    for idx, it in enumerate(lista):
        tit_norm = _norm_sem_acento_rss(it.get("titulo") or it.get("assunto") or "")
        fontes_agrup = int(it.get("fontes_agrupadas") or 1)
        score = 10 * max(0, fontes_agrup - 1)
        for termo in termos_quentes:
            if termo in tit_norm:
                score += 3
        for ancora in _TERMOS_ANCORA_RSS:
            if ancora in tit_norm:
                score += 15
        for ench in _TERMOS_ENCHIMENTO_RSS:
            if ench in tit_norm:
                score -= 4
        it["score_editorial"] = score
        dt_pub = it.get("data_pub")
        ts_pub = dt_pub.timestamp() if isinstance(dt_pub, datetime.datetime) else float(idx)
        pontuados.append((score, fontes_agrup, -ts_pub, -idx, it))

    pontuados.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)
    resultado = []
    for pos, (_, _, _, _, it) in enumerate(pontuados):
        if pos < int(max_destaques):
            it["prioridade"] = "DESTAQUE"
        else:
            it["prioridade"] = "GIRO_RAPIDO"
            bruto_html = it.get("conteudo_html") or ""
            texto_limpo = re.sub(r"<[^>]+>", " ", bruto_html)
            texto_limpo = re.sub(r"\s+", " ", texto_limpo).strip()
            if len(texto_limpo) > int(max_giro_chars):
                texto_limpo = texto_limpo[: int(max_giro_chars)].rstrip(" ,;:") + "..."
            it["conteudo_html"] = f"<p>{texto_limpo}</p>" if texto_limpo else ""
        resultado.append(it)
    return resultado


def filtrar_itens_rss_seo_e_watermark(itens, urls_vistas=None, max_itens=10, programa=""):
    """Remove lixo SEO, itens fora de escopo, URLs já coletadas (watermark 24h) e aplica teto rígido."""
    vistas = {normalizar_chave_url(u) or str(u).strip().lower() for u in (urls_vistas or ()) if u}
    filtrados = []
    novas_urls = set()
    for it in itens or []:
        url_it = it.get("url") or it.get("link") or ""
        tit_it = it.get("assunto") or it.get("titulo") or ""
        corpo_it = it.get("conteudo_html") or ""
        if eh_lixo_seo_rss(url_it, tit_it, programa=programa, corpo=corpo_it):
            continue
        chave_u = normalizar_chave_url(url_it) or str(url_it).strip().lower()
        if chave_u and (chave_u in vistas or chave_u in novas_urls):
            continue
        if chave_u:
            novas_urls.add(chave_u)
        filtrados.append(it)
        if max_itens and len(filtrados) >= int(max_itens):
            break
    return filtrados, novas_urls


def _tokens_titulo_rss(titulo):
    raw = str(titulo or "")
    # Preserva marcas com ponto/hífen como 'Character.AI' tanto unidas quanto particionadas.
    extras_pont = set()
    for m_p in re.finditer(r"\b([A-Za-zÀ-ÿ0-9]+)\.([A-Za-zÀ-ÿ0-9]{2,})\b", raw):
        extras_pont.add(config._norm_chave_grade(m_p.group(1) + m_p.group(2)))
    limpo = re.sub(r"[^a-z0-9]+", " ", config._norm_chave_grade(raw)).strip()
    toks = {t for t in limpo.split() if len(t) >= 4 and t not in _STOPWORDS_RSS_AGRUP}
    return toks | {x for x in extras_pont if len(x) >= 4}


def _extrair_assinaturas_numericas_rss(texto):
    """Normaliza valores PT/EN ('US$ 24,7 milhões', '$24.7M', '52 milhões') para agrupar feeds bilíngues."""
    assinaturas = set()
    bruto = _norm_sem_acento_rss(texto)
    for m in re.finditer(
        r"(\d+(?:[.,]\d+)?)\s*(milhoes|milhao|million|m|bilhoes|bilhao|billion|b)\b",
        bruto,
        re.I,
    ):
        num = m.group(1).replace(",", ".")
        if "." in num:
            num = num.rstrip("0").rstrip(".")
        un = m.group(2).lower()
        suf = "b" if un.startswith("b") else "m"
        assinaturas.add(f"num_{num}{suf}")
    return assinaturas


def _timestamp_item_evento(item):
    """Extrai timestamp numérico de `data_pub`, `data_hora` ou `data` para ordenação temporal de cluster."""
    if not isinstance(item, dict):
        return None
    dt_pub = item.get("data_pub")
    if isinstance(dt_pub, datetime.datetime):
        dt = dt_pub if dt_pub.tzinfo is not None else dt_pub.replace(tzinfo=_FUSO_BRT)
        return dt.timestamp()
    if isinstance(dt_pub, datetime.date):
        return datetime.datetime(dt_pub.year, dt_pub.month, dt_pub.day, tzinfo=_FUSO_BRT).timestamp()

    dh = str(item.get("data_hora") or "").strip()
    if dh:
        m = re.match(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*(?:[àa]s|[-–,])?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*$", dh, re.I)
        if m:
            try:
                dt = datetime.datetime(
                    int(m.group(3)), int(m.group(2)), int(m.group(1)),
                    int(m.group(4)), int(m.group(5)), int(m.group(6) or 0),
                    tzinfo=_FUSO_BRT,
                )
                return dt.timestamp()
            except ValueError:
                pass

    raw = str(item.get("data") or "").strip()
    if raw:
        try:
            dt = email.utils.parsedate_to_datetime(raw)
            dt = dt if dt.tzinfo is not None else dt.replace(tzinfo=_FUSO_BRT)
            return dt.timestamp()
        except Exception:
            pass
        try:
            dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
            dt = dt if dt.tzinfo is not None else dt.replace(tzinfo=_FUSO_BRT)
            return dt.timestamp()
        except Exception:
            pass
    return None


def _dominio_item_evento(item):
    u = str((item or {}).get("url") or (item or {}).get("link") or "").strip()
    if not u:
        return ""
    try:
        return (urllib.parse.urlsplit(u).hostname or "").lower().removeprefix("www.")
    except Exception:
        return ""


def _tokens_evento_titulo_e_lead(item):
    tit = (item or {}).get("assunto") or (item or {}).get("titulo") or ""
    toks_tit = _tokens_titulo_rss(tit)
    corpo_html = str((item or {}).get("conteudo_html") or "")
    lead_limpo = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", corpo_html)).strip()[:320]
    toks_lead = toks_tit | _tokens_titulo_rss(lead_limpo)
    nums_ev = _extrair_assinaturas_numericas_rss(f"{tit} {lead_limpo}")
    return toks_tit, toks_lead, nums_ev


def clusterizar_eventos_por_recencia(itens, limiar=None):
    """Agrupa matérias do mesmo evento central priorizando a mais recente quando há evolução temporal.

    - Se itens do mesmo evento possuem timestamps distintos (ou vêm do mesmo portal), mantém apenas
      a matéria mais recente e descarta as antigas/redundantes (evitando contradição por texto obsoleto).
    - Se vierem de domínios distintos com o mesmo timestamp/sem timestamp (cobertura simultânea),
      funde no formato multi-fonte (`--- FONTE ADICIONAL: ... ---`).
    Retorna `(itens_clusterizados, stats)`.
    """
    lista = list(itens or [])
    stats = {"clusters_com_multiplos": 0, "descartados_antigos": 0, "fundidos_simultaneos": 0}
    if not lista or len(lista) < 2:
        return lista, stats

    limiar_ef = (
        float(getattr(config, "TRIAGEM_LIMIAR_CLUSTER_EVENTO", 0.45))
        if limiar is None
        else max(0.1, float(limiar))
    )

    grupos = []
    for idx, it in enumerate(lista):
        toks_tit, toks_lead, nums_ev = _tokens_evento_titulo_e_lead(it)
        alvo = None
        if toks_tit:
            for g in grupos:
                for m_tit, m_lead, m_nums in g["membros"]:
                    comuns_tit = toks_tit & m_tit
                    uniao_tit = toks_tit | m_tit
                    min_tit = min(len(toks_tit), len(m_tit))
                    jac_tit = (len(comuns_tit) / len(uniao_tit)) if uniao_tit else 0.0
                    cont_tit = (len(comuns_tit) / min_tit) if min_tit else 0.0

                    comuns_lead = toks_lead & m_lead
                    uniao_lead = toks_lead | m_lead
                    jac_lead = (len(comuns_lead) / len(uniao_lead)) if uniao_lead else 0.0

                    comuns_num = nums_ev & m_nums
                    toks_nao_num_comuns = {t for t in comuns_lead if not t.isdigit() and len(t) >= 5}
                    casa_entidade_e_numero = bool(comuns_num and toks_nao_num_comuns)

                    casa_titulo = (
                        (len(comuns_tit) >= 2 and jac_tit >= limiar_ef)
                        or (len(comuns_tit) >= 3 and cont_tit >= max(0.50, limiar_ef))
                    )
                    casa_tit_e_lead = len(comuns_tit) >= 1 and len(comuns_lead) >= 3 and jac_lead >= limiar_ef
                    if casa_titulo or casa_tit_e_lead or casa_entidade_e_numero:
                        alvo = g
                        break
                if alvo is not None:
                    break
        if alvo is None:
            grupos.append({"membros": [(toks_tit, toks_lead, nums_ev)], "itens": [(idx, dict(it))]})
        else:
            alvo["membros"].append((toks_tit, toks_lead, nums_ev))
            alvo["itens"].append((idx, dict(it)))

    saida = []
    for g in grupos:
        if len(g["itens"]) == 1:
            saida.append(g["itens"][0][1])
            continue

        stats["clusters_com_multiplos"] += 1
        ts_lista = [_timestamp_item_evento(it) for _, it in g["itens"]]
        ts_validos = {round(t, 3) for t in ts_lista if t is not None}
        dominios = {_dominio_item_evento(it) for _, it in g["itens"] if _dominio_item_evento(it)}
        tem_evolucao_temporal = len(ts_validos) >= 2 or (len(ts_validos) >= 1 and len(dominios) <= 1)

        if tem_evolucao_temporal:
            ordenados = sorted(
                g["itens"],
                key=lambda par: (
                    1 if _timestamp_item_evento(par[1]) is not None else 0,
                    _timestamp_item_evento(par[1]) or 0.0,
                    -par[0],
                ),
                reverse=True,
            )
            mais_recente = dict(ordenados[0][1])
            descartados = len(ordenados) - 1
            stats["descartados_antigos"] += descartados
            mais_recente["fontes_agrupadas"] = max(int(mais_recente.get("fontes_agrupadas") or 1), len(dominios) or 1)
            tit_rec = str(mais_recente.get("titulo") or mais_recente.get("assunto") or "")[:70]
            logger.info(
                f"[cyan]🕒 [Cluster Evento] Mantido mais recente '{escape(tit_rec)}' "
                f"e descartado(s) {descartados} artigo(s) antigo(s)/redundante(s).[/cyan]"
            )
            saida.append(mais_recente)
            continue

        stats["fundidos_simultaneos"] += 1
        principal = dict(g["itens"][0][1])
        partes_html = [principal.get("conteudo_html") or ""]
        for _, extra in g["itens"][1:]:
            tit_ex = extra.get("assunto") or extra.get("titulo") or "Fonte adicional"
            corpo_ex = extra.get("conteudo_html") or ""
            partes_html.append(f"\n<hr><p><strong>--- FONTE ADICIONAL: {tit_ex} ---</strong></p>\n{corpo_ex}")
        principal["conteudo_html"] = "\n".join(p for p in partes_html if p)
        principal["fontes_agrupadas"] = len(g["itens"])
        saida.append(principal)

    return saida, stats


def agrupar_materias_rss_pre_llm(itens, limiar=None):
    """Agrupa itens sobre o mesmo evento priorizando recência temporal ou fundindo coberturas simultâneas."""
    saida, _ = clusterizar_eventos_por_recencia(itens, limiar=limiar)
    return saida


def aplicar_teto_global_rss(itens, max_itens=10):
    """Aplica corte global rígido (<= max_itens) priorizando agrupados (2+ feeds) e round-robin entre feeds."""
    lista = list(itens or [])
    teto = int(max_itens or 10)
    if len(lista) <= teto:
        return lista
    # Lista j\u00e1 ranqueada (camadas DESTAQUE/GIRO_RAPIDO): preserva a ordem e apenas corta a cauda
    if all(it.get("prioridade") in ("DESTAQUE", "GIRO_RAPIDO") for it in lista):
        return lista[:teto]

    agrupados = [
        it for it in lista
        if it.get("prioridade") == "DESTAQUE" or int(it.get("fontes_agrupadas") or 1) >= 2
    ]
    simples = [
        it for it in lista
        if it.get("prioridade") != "DESTAQUE" and int(it.get("fontes_agrupadas") or 1) < 2
    ]

    selecionados = agrupados[:teto]
    restante = teto - len(selecionados)
    if restante <= 0:
        return selecionados

    # Round-robin por feed/origem para nenhum único feed monopolizar os slots restantes
    por_feed = {}
    ordem_feeds = []
    for it in simples:
        u = str(it.get("url") or it.get("link") or it.get("remetente") or "")
        m_dom = re.search(r"https?://([^/]+)", u, re.I)
        feed_k = m_dom.group(1).lower() if m_dom else (str(it.get("remetente") or "padrao").lower())
        if feed_k not in por_feed:
            por_feed[feed_k] = []
            ordem_feeds.append(feed_k)
        por_feed[feed_k].append(it)

    while restante > 0 and ordem_feeds:
        proximos_feeds = []
        for fk in ordem_feeds:
            if restante <= 0:
                break
            fila = por_feed[fk]
            if fila:
                selecionados.append(fila.pop(0))
                restante -= 1
            if fila:
                proximos_feeds.append(fk)
        ordem_feeds = proximos_feeds
    return selecionados


def _tem_sobreposicao_destaque_giro(toks_item, lista_tokens_destaque):
    if not toks_item or not lista_tokens_destaque:
        return False
    for toks_d in lista_tokens_destaque:
        if not toks_d:
            continue
        comuns = toks_item & toks_d
        if len(comuns) >= 2:
            return True
    return False


def triar_noticias_dois_niveis(
    itens,
    titulo_base="",
    max_destaques=None,
    max_giro_items=None,
    max_giro_chars=None,
    urls_vistas=None,
    caminho_memoria=None,
    verificar_memoria_recente=True,
    data_referencia=None,
    cliente_llm=None,
    modo_offline=True,
    idioma="pt",
):
    """Executa triagem editorial em 2 níveis parametrizada pelo `config.json` (fail-open).

    1) Limpeza inicial (duplicatas, ruído SEO/promo, fora de escopo, requentamento recente na memória);
    2) Agrupamento pré-LLM e ranqueamento por relevância/impacto;
    3) Alocação em Nível 1 (`DESTAQUE`) e Nível 2 (`GIRO_RAPIDO`, sem repetir Destaques e até `max_giro_items`).
    """
    cfg_triagem = config.obter_config_triagem(
        titulo_base,
        cfg_override={
            "max_destaques": max_destaques,
            "max_giro_items": max_giro_items,
            "max_giro_chars": max_giro_chars,
        },
    )
    teto_dest = cfg_triagem["max_destaques"]
    teto_giro = cfg_triagem["max_giro_items"]
    teto_chars = cfg_triagem["max_giro_chars"]

    lista = list(itens or [])
    resumo = {
        "programa": titulo_base or "",
        "total_extraido": len(lista),
        "descartados_total": 0,
        "descartados_ruido": 0,
        "descartados_escopo": 0,
        "descartados_duplicatas": 0,
        "descartados_memoria_recente": 0,
        "descartados_redundantes_giro": 0,
        "agrupados": 0,
        "destaques": 0,
        "giro": 0,
        "max_destaques": teto_dest,
        "max_giro_items": teto_giro,
        "cortados_excedente": 0,
    }
    if not lista:
        return [], resumo

    try:
        itens_memoria_recentes = []
        eh_req_fn = None
        if (
            titulo_base
            and verificar_memoria_recente
            and getattr(config, "MEMORIA_ANTIREQUENTAMENTO_ATIVO", True)
        ):
            try:
                from .memoria_editorial import eh_requentamento_memoria_recente, obter_itens_recentes_programa

                itens_memoria_recentes = obter_itens_recentes_programa(
                    titulo_base,
                    dias=getattr(config, "MEMORIA_ANTIREQUENTAMENTO_DIAS", 3),
                    caminho_db=caminho_memoria,
                    data_referencia=data_referencia,
                )
                if itens_memoria_recentes:
                    eh_req_fn = eh_requentamento_memoria_recente
            except Exception as exc_mem:
                logger.debug(f"[Triagem] Consulta anti-requentamento ignorada (fail-open: {exc_mem}).")

        urls_v = {normalizar_chave_url(u) or str(u).strip().lower() for u in (urls_vistas or ()) if u}
        titulos_v = set()
        validos = []

        for it in lista:
            url_it = it.get("url") or it.get("link") or ""
            tit_it = it.get("titulo") or it.get("assunto") or ""
            corpo_it = it.get("conteudo_html") or ""

            chave_u = normalizar_chave_url(url_it) or str(url_it).strip().lower()
            chave_t = _norm_sem_acento_rss(tit_it)
            if (chave_u and chave_u in urls_v) or (chave_t and chave_t in titulos_v):
                resumo["descartados_duplicatas"] += 1
                continue

            bloq_esc, _ = eh_fora_de_escopo_programa(tit_it, url=url_it, corpo=corpo_it, programa=titulo_base)
            if bloq_esc:
                resumo["descartados_escopo"] += 1
                continue

            if _eh_ruido_seo_comercial(url_it, tit_it):
                resumo["descartados_ruido"] += 1
                continue

            if eh_req_fn is not None:
                corpo_plain = _limpar_html_breve_escopo(corpo_it)[:450]
                eh_req, info_req = eh_req_fn(tit_it, corpo_plain, itens_memoria_recentes)
                if eh_req:
                    resumo["descartados_memoria_recente"] += 1
                    logger.info(
                        f"dup_memoria_recente: descartado em '{escape(titulo_base)}' "
                        f"(ed.{info_req.get('edicao') if info_req else '?'}, "
                        f"{info_req.get('data_iso') if info_req else '?'}): {escape(str(tit_it)[:70])}"
                    )
                    continue

            if chave_u:
                urls_v.add(chave_u)
            if chave_t:
                titulos_v.add(chave_t)
            validos.append(it)

        agrupados, stats_cluster = clusterizar_eventos_por_recencia(
            validos, limiar=cfg_triagem.get("limiar_cluster_evento")
        )
        resumo["agrupados"] = len(agrupados)
        resumo["descartados_cluster_antigos"] = stats_cluster.get("descartados_antigos", 0)

        if cliente_llm is not None and not modo_offline and agrupados:
            try:
                from .triagem_lote import aplicar_triagem_lote_itens

                agrupados, stats_lote = aplicar_triagem_lote_itens(
                    titulo_base,
                    agrupados,
                    idioma=idioma,
                    cliente_llm=cliente_llm,
                    modo_offline=modo_offline,
                    max_destaques=teto_dest,
                )
                resumo["triagem_lote"] = stats_lote
            except Exception as exc_tl:
                logger.debug(f"[Triagem] Lote LLM ignorado (fail-open: {exc_tl}).")

        ranqueados = ranquear_e_camadas_rss(
            agrupados,
            titulo_base=titulo_base,
            max_destaques=teto_dest,
            max_giro_chars=teto_chars,
        )

        destaques = []
        tokens_dest = []
        giro = []

        for it in ranqueados:
            tit_it = it.get("titulo") or it.get("assunto") or ""
            if it.get("prioridade") == "DESTAQUE" and len(destaques) < teto_dest:
                destaques.append(it)
                tokens_dest.append(_tokens_titulo_rss(tit_it))
                continue

            if len(giro) >= teto_giro:
                resumo["cortados_excedente"] += 1
                continue

            toks_it = _tokens_titulo_rss(tit_it)
            if _tem_sobreposicao_destaque_giro(toks_it, tokens_dest):
                resumo["descartados_redundantes_giro"] += 1
                continue

            it["prioridade"] = "GIRO_RAPIDO"
            giro.append(it)

        selecionados = destaques + giro
        resumo["destaques"] = len(destaques)
        resumo["giro"] = len(giro)
        resumo["descartados_total"] = (
            resumo["descartados_ruido"]
            + resumo["descartados_escopo"]
            + resumo["descartados_duplicatas"]
            + resumo["descartados_memoria_recente"]
        )

        logger.info(
            f"[cyan]📊 [Triagem 2 Níveis · {escape(titulo_base or 'Feed')}] "
            f"extraídos={resumo['total_extraido']} | "
            f"descartados={resumo['descartados_total']} "
            f"(ruído={resumo['descartados_ruido']}, escopo={resumo['descartados_escopo']}, "
            f"dup={resumo['descartados_duplicatas']}, mem_recente={resumo['descartados_memoria_recente']}, "
            f"cluster_antigos={resumo.get('descartados_cluster_antigos', 0)}) | "
            f"destaques={resumo['destaques']}/{teto_dest} | "
            f"giro={resumo['giro']}/{teto_giro}[/cyan]"
        )
        return selecionados, resumo
    except Exception as exc:
        logger.warning(
            f"[yellow]⚠ [Triagem 2 Níveis] Erro em '{escape(titulo_base)}': {escape(str(exc))} (fail-open).[/yellow]"
        )
        fallback = lista[: (teto_dest + teto_giro)]
        resumo["destaques"] = min(len(fallback), teto_dest)
        resumo["giro"] = max(0, len(fallback) - resumo["destaques"])
        return fallback, resumo


def carregar_controle_fontes(caminho=None):
    """Lê `controle_fontes.json` com a última data e URLs já extraídas por fonte."""
    arq = Path(caminho) if caminho else config.CONTROLE_FONTES_PATH
    if not arq.exists():
        return {}
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except Exception:
        return {}


def salvar_controle_fontes(dados, caminho=None):
    arq = Path(caminho) if caminho else config.CONTROLE_FONTES_PATH
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _extrair_data_item(email_item):
    """Extrai a data calendário (BRT) de um item de e-mail ou página web."""
    if not email_item:
        return None
    bruto = email_item.get("data", "")
    if bruto:
        try:
            dt = email.utils.parsedate_to_datetime(bruto)
            dt = dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
            return dt.astimezone(_FUSO_BRT).date()
        except Exception:
            pass
    return extrair_data_de_texto(email_item.get("assunto", ""))


def _extrair_data_html_beehiiv(html_post, url_post=""):
    """Extrai a data de publicação (BRT) de um post Beehiiv priorizando `article:published_time` / `<time>`."""
    soup_post = BeautifulSoup(html_post, "html.parser")
    meta_pub = soup_post.find("meta", {"property": "article:published_time"})
    tag_time = soup_post.find("time")
    raw_iso = (
        (meta_pub.get("content") if meta_pub else "")
        or (tag_time.get("datetime") if tag_time else "")
        or ""
    ).strip()
    if raw_iso:
        try:
            dt_iso = datetime.datetime.fromisoformat(raw_iso.replace("Z", "+00:00"))
            dt_iso = dt_iso if dt_iso.tzinfo else dt_iso.replace(tzinfo=datetime.timezone.utc)
            return dt_iso.astimezone(_FUSO_BRT).date()
        except Exception:
            dt_fallback = extrair_data_de_texto(raw_iso)
            if dt_fallback:
                return dt_fallback
    texto_topo = soup_post.get_text(" ", strip=True)[:1500]
    return extrair_data_de_texto(texto_topo) or extrair_data_de_texto(url_post)


def registrar_fontes_processadas(emails_ok, chave_padrao="", caminho=None):
    """Atualiza `controle_fontes.json` com a última data e URLs extraídas de cada fonte processada."""
    if not emails_ok:
        return
    with _LOCK_CONTROLE_FONTES:
        dados = carregar_controle_fontes(caminho)
        alterou = False
        for item in emails_ok:
            chave = (item.get("fonte_chave") or chave_padrao or "").lower().strip()
            if not chave:
                continue
            reg = dados.setdefault(chave, {"ultima_data": "", "urls": []})
            dt = _extrair_data_item(item)
            iso = dt.isoformat() if dt else ""
            if iso and (not reg.get("ultima_data") or iso > reg["ultima_data"]):
                reg["ultima_data"] = iso
                alterou = True
            url = (item.get("url") or "").strip()
            if url:
                urls = list(reg.get("urls") or [])
                if url not in urls:
                    urls.append(url)
                    reg["urls"] = urls[-25:]
                    alterou = True
                if iso:
                    urls_datas = dict(reg.get("urls_datas") or {})
                    urls_datas[url] = iso
                    # Mantém sincronizado com o corte das últimas 25 URLs
                    reg["urls_datas"] = {u: urls_datas[u] for u in reg["urls"] if u in urls_datas}
                    alterou = True
        if alterou:
            salvar_controle_fontes(dados, caminho)


def sincronizar_controle_fontes_com_local(
    pasta_resultados,
    caminho_controle_fontes=None,
    mapeamento=None,
):
    """Auto-sincroniza `controle_fontes.json` quando o usuário apaga o `.md` mais recente localmente.

    Só retrocede `ultima_data` quando existe ao menos um `.md` anterior em `pasta_resultados`
    com data estritamente menor que `ultima_data` registrada no JSON (preserva ambientes vazios/testes).
    Retorna lista de ajustes `[(chave, titulo_base, data_antiga, data_nova)]`.
    """
    mapeamento = mapeamento or config.MAPEAMENTO_PREFIXOS
    ajustes = []
    with _LOCK_CONTROLE_FONTES:
        dados = carregar_controle_fontes(caminho_controle_fontes)
        if not dados:
            return ajustes
        cache_local = {}
        alterou = False
        for chave, reg in dados.items():
            if not isinstance(reg, dict):
                continue
            ultima_str = (reg.get("ultima_data") or "").strip()
            if not ultima_str:
                continue
            try:
                ultima_ctrl = datetime.date.fromisoformat(ultima_str)
            except ValueError:
                continue
            titulo_base = mapeamento.get(chave, chave)
            if titulo_base not in cache_local:
                cache_local[titulo_base] = ultima_data_extraida_local(pasta_resultados, titulo_base)
            ultima_local = cache_local[titulo_base]
            if ultima_local is None or ultima_ctrl <= ultima_local:
                continue

            # Arquivo local mais recente foi removido -> retrocede o controle para a data local real
            reg["ultima_data"] = ultima_local.isoformat()
            urls = list(reg.get("urls") or [])
            urls_datas = dict(reg.get("urls_datas") or {})
            if urls:
                removidas_alguma = False
                mantidas = []
                for u in urls:
                    dt_u = None
                    if u in urls_datas:
                        try:
                            dt_u = datetime.date.fromisoformat(urls_datas[u])
                        except ValueError:
                            dt_u = None
                    if dt_u is None:
                        dt_u = extrair_data_de_texto(u)
                    if dt_u is not None and dt_u > ultima_local:
                        removidas_alguma = True
                        urls_datas.pop(u, None)
                        continue
                    mantidas.append(u)
                # Legado (URLs Beehiiv sem data no slug nem em urls_datas): remove a última URL adicionada
                if not removidas_alguma and mantidas:
                    u_pop = mantidas.pop()
                    urls_datas.pop(u_pop, None)
                reg["urls"] = mantidas
                if "urls_datas" in reg:
                    reg["urls_datas"] = {u: urls_datas[u] for u in mantidas if u in urls_datas}

            ajustes.append((chave, titulo_base, ultima_ctrl, ultima_local))
            alterou = True
            logger.info(
                f"[cyan]🔄 [Sync] '{escape(titulo_base)}' ({escape(chave)}): controle ajustado "
                f"{ultima_ctrl:%d/%m} → {ultima_local:%d/%m} (arquivo local removido)[/cyan]"
            )

        if alterou:
            salvar_controle_fontes(dados, caminho_controle_fontes)
    return ajustes


def desfazer_controle_fonte(
    filtro,
    pasta_resultados=None,
    caminho_controle_fontes=None,
    mapeamento=None,
):
    """Reverte o último registro de `controle_fontes.json` para as fontes que casam com `filtro`.

    Retorna lista de dicionários descrevendo cada fonte revertida.
    """
    pasta_resultados = pasta_resultados or config.RESULTADOS_DIR
    mapeamento = mapeamento or config.MAPEAMENTO_PREFIXOS
    f_low = (filtro or "").strip().lower()
    if not f_low:
        return []

    chaves_alvo = []
    for chave, titulo in mapeamento.items():
        termos = [chave.lower(), titulo.lower()]
        for alias, dest in _ALIASES_PREFIXO.items():
            if dest == chave.lower():
                termos.append(alias)
        if any(f_low in t for t in termos):
            chaves_alvo.append(chave.lower())

    revertidas = []
    with _LOCK_CONTROLE_FONTES:
        dados = carregar_controle_fontes(caminho_controle_fontes)
        for chave in chaves_alvo:
            reg = dados.get(chave)
            if not isinstance(reg, dict):
                continue
            titulo_base = mapeamento.get(chave, chave)
            ultima_str = (reg.get("ultima_data") or "").strip()
            ultima_ctrl = None
            if ultima_str:
                try:
                    ultima_ctrl = datetime.date.fromisoformat(ultima_str)
                except ValueError:
                    ultima_ctrl = None

            ultima_local = ultima_data_extraida_local(pasta_resultados, titulo_base)
            if ultima_local and ultima_ctrl and ultima_local < ultima_ctrl:
                nova_data = ultima_local.isoformat()
            elif ultima_ctrl:
                nova_data = (ultima_ctrl - datetime.timedelta(days=1)).isoformat()
            else:
                nova_data = ""

            urls = list(reg.get("urls") or [])
            urls_datas = dict(reg.get("urls_datas") or {})
            urls_removidas = []
            if urls:
                if ultima_str and any(urls_datas.get(u) == ultima_str for u in urls):
                    mantidas = []
                    for u in urls:
                        if urls_datas.get(u) == ultima_str:
                            urls_removidas.append(u)
                            urls_datas.pop(u, None)
                        else:
                            mantidas.append(u)
                    urls = mantidas
                else:
                    u_pop = urls.pop()
                    urls_removidas.append(u_pop)
                    urls_datas.pop(u_pop, None)

            reg["ultima_data"] = nova_data
            reg["urls"] = urls
            if "urls_datas" in reg:
                reg["urls_datas"] = {u: urls_datas[u] for u in urls if u in urls_datas}

            revertidas.append({
                "chave": chave,
                "titulo": titulo_base,
                "data_anterior": ultima_str or "—",
                "data_nova": nova_data or "—",
                "urls_removidas": urls_removidas,
            })

        if revertidas:
            salvar_controle_fontes(dados, caminho_controle_fontes)
    return revertidas


def _extrair_resumo_pautas_md(conteudo, limite_itens=12, max_chars_resumo=220):
    """Extrai títulos e inícios das pautas principais de um `.md` para deduplicação entre edições."""
    itens = []
    for sec in re.split(r"(?m)^##\s+", conteudo or "")[1:]:
        linhas = [l.strip() for l in sec.splitlines() if l.strip()]
        if not linhas:
            continue
        titulo_sec = linhas[0].strip()
        if any(titulo_sec.lower().startswith(ig) for ig in _TITULOS_IGNORAR_HISTORICO):
            continue
        corpo_sec = " ".join(l for l in linhas[1:] if not l.startswith("#"))[:max_chars_resumo]
        itens.append({"titulo": titulo_sec, "resumo": corpo_sec})
        if len(itens) >= limite_itens:
            break
    return itens


def _formatar_itens_historico(itens):
    return [
        f"- {it['titulo']}: {it['resumo']}" if it.get("resumo") else f"- {it['titulo']}"
        for it in (itens or [])[:12]
        if isinstance(it, dict) and it.get("titulo")
    ]


def carregar_historico_pautas(caminho=None):
    """Lê `historico_pautas.json` com os resumos recentes de edições para evitar repetição."""
    arq = Path(caminho) if caminho else config.HISTORICO_PAUTAS_PATH
    if not arq.exists():
        return {}
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except Exception:
        return {}


def salvar_historico_pautas(dados, caminho=None):
    """Grava `historico_pautas.json` de forma atômica."""
    arq = Path(caminho) if caminho else config.HISTORICO_PAUTAS_PATH
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_name(f"{arq.name}.tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(arq)


def registrar_historico_pautas(
    titulo_base,
    nome_edicao,
    conteudo_md,
    data_edicao=None,
    caminho=None,
    retencao_dias=14,
):
    """Salva as pautas da edição em `historico_pautas.json` mantendo apenas os últimos `retencao_dias` dias."""
    titulo = (titulo_base or "").strip()
    edicao = Path(str(nome_edicao or "")).stem.strip()
    if not titulo or not edicao or not conteudo_md:
        return []

    itens = _extrair_resumo_pautas_md(conteudo_md)
    if not itens:
        return []

    primeiras = "\n".join(conteudo_md.splitlines()[:5])
    dt = data_edicao if isinstance(data_edicao, datetime.date) else (extrair_data_de_texto(primeiras) or datetime.date.today())
    ref_poda = max(dt, datetime.date.today())
    limite = ref_poda - datetime.timedelta(days=max(1, int(retencao_dias)))

    with _LOCK_HISTORICO_PAUTAS:
        dados = carregar_historico_pautas(caminho)
        atuais = list(dados.get(titulo) or [])
        filtrados = []
        for reg in atuais:
            if not isinstance(reg, dict):
                continue
            if (reg.get("edicao") or "").strip() == edicao:
                continue
            dt_str = (reg.get("data") or "").strip()
            try:
                dt_reg = datetime.date.fromisoformat(dt_str)
            except ValueError:
                continue
            if dt_reg >= limite:
                filtrados.append(reg)

        filtrados.append({"edicao": edicao, "data": dt.isoformat(), "itens": itens})
        filtrados.sort(key=lambda r: (r.get("data", ""), r.get("edicao", "")), reverse=True)
        dados[titulo] = filtrados
        salvar_historico_pautas(dados, caminho)
    return itens


def montar_contexto_edicao_anterior(pasta, titulo_base, data_referencia, janela_dias=2, caminho_historico=None):
    """Resume os títulos e inícios das matérias da última edição recente de `titulo_base` (evita repetição na sexta)."""
    if not titulo_base or not data_referencia:
        return ""

    arq_hist = None
    if caminho_historico is not None:
        arq_hist = Path(caminho_historico)
    elif pasta:
        try:
            if Path(pasta).resolve() == Path(config.RESULTADOS_DIR).resolve():
                arq_hist = Path(config.HISTORICO_PAUTAS_PATH)
        except Exception:
            arq_hist = None

    if arq_hist is not None:
        dados_hist = carregar_historico_pautas(arq_hist)
        registros = list(dados_hist.get(titulo_base) or [])
        registros.sort(key=lambda r: (r.get("data", ""), r.get("edicao", "")), reverse=True)
        for reg in registros:
            if not isinstance(reg, dict):
                continue
            try:
                dt_reg = datetime.date.fromisoformat((reg.get("data") or "").strip())
            except ValueError:
                continue
            delta = (data_referencia - dt_reg).days
            if delta <= 0 or delta > janela_dias:
                continue
            linhas_fmt = _formatar_itens_historico(reg.get("itens"))
            if linhas_fmt:
                ed_nome = (reg.get("edicao") or titulo_base).strip()
                return f"Edição anterior: {ed_nome} ({dt_reg:%d/%m/%Y})\n" + "\n".join(linhas_fmt)

    if not pasta or not Path(pasta).exists():
        return ""
    arquivos = []
    for arq in Path(pasta).glob(f"{glob_escape(titulo_base)} #*.md"):
        m = re.search(r"#(\d+)\.md$", arq.name)
        if m:
            arquivos.append((int(m.group(1)), arq))
    arquivos.sort(key=lambda par: par[0], reverse=True)

    for _, arq in arquivos[:5]:
        try:
            conteudo = arq.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        primeiras = "\n".join(conteudo.splitlines()[:5])
        dt_arq = extrair_data_de_texto(primeiras)
        if not dt_arq:
            continue
        delta = (data_referencia - dt_arq).days
        if delta <= 0 or delta > janela_dias:
            continue
        linhas_fmt = _formatar_itens_historico(_extrair_resumo_pautas_md(conteudo))
        if linhas_fmt:
            return f"Edição anterior: {arq.stem} ({dt_arq:%d/%m/%Y})\n" + "\n".join(linhas_fmt)
    return ""


def _verificar_fonte_thenews(
    chave,
    titulo_base,
    arquivo_url,
    ultima_data,
    get=requests.get,
    datas_necessarias=None,
    hoje_ref=None,
):
    """Verifica na página de arquivo do the news (`thenews.com.br/newsletter/<marca>`) se há edição mais recente."""
    # Por quê: respeitar a data de referência evita drift temporal em testes e execuções retroativas.
    hoje = hoje_ref or datetime.date.today()
    datas_necessarias = set(datas_necessarias or ())
    slug_marca = arquivo_url.rstrip("/").split("/")[-1]
    prefixo_href = f"/newsletter/{slug_marca}/"
    resp = _get_sem_cache(get, arquivo_url, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    candidatos = []
    vistos = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href.startswith(prefixo_href) or "?" in href or href in vistos:
            continue
        vistos.add(href)
        texto_card = a.get_text(" ", strip=True)
        dt = extrair_data_de_texto(texto_card) or extrair_data_de_texto(href)
        if not dt:
            continue
        eh_necessaria = dt in datas_necessarias
        if not eh_necessaria:
            if ultima_data and dt <= ultima_data:
                continue
            if not ultima_data and (hoje - dt).days > 2:
                continue
        url_edicao = urllib.parse.urljoin(arquivo_url, href)
        candidatos.append((dt, url_edicao, None))
        if len(candidatos) >= 3:
            break

    datas_encontradas = {dt for dt, _, _ in candidatos}
    probes = sorted(set((hoje - datetime.timedelta(days=1), hoje)) | datas_necessarias)
    for dt_probe in probes:
        if dt_probe in datas_encontradas:
            continue
        if dt_probe not in datas_necessarias and ultima_data and dt_probe <= ultima_data:
            continue
        url_direta = f"{arquivo_url.rstrip('/')}/{dt_probe:%d-%m-%Y}"
        try:
            resp_d = _get_sem_cache(get, url_direta, timeout=15)
            if getattr(resp_d, "status_code", None) != 200:
                continue
            soup_d = BeautifulSoup(resp_d.text, "html.parser")
            if not soup_d.find("h1"):
                continue
            dt_pag = extrair_data_de_texto(soup_d.get_text(" ", strip=True)[:3000])
            if dt_pag == dt_probe:
                candidatos.append((dt_probe, url_direta, resp_d.text))
        except Exception:
            continue

    candidatos.sort(key=lambda trio: trio[0])
    itens = []
    for dt, url_edicao, html_direto in candidatos:
        logger.info(
            f"[bold cyan]🌐 [Web] Edição de {dt:%d/%m/%Y} encontrada no site para '{escape(titulo_base)}' "
            f"(última local: {ultima_data.strftime('%d/%m/%Y') if ultima_data else 'nenhuma'}). Baixando...[/bold cyan]"
        )
        if html_direto is not None:
            itens.append(_montar_item_de_html(url_edicao, html_direto, filtros_grupo=[chave], data_forcada=dt))
        else:
            itens.append(buscar_email_de_url(url_edicao, filtros_grupo=[chave], get=get, data_forcada=dt))
    return itens


def _texto_edicoes_da_data(pasta, titulo_base, data_alvo):
    """Lê o texto em minúsculas dos últimos `.md` (legados ou com `T<T>`/`S<T>`) de `titulo_base` referentes a `data_alvo`."""
    if not pasta:
        return ""
    temp_base = config.obter_regra_temporada_programa(titulo_base, data_ref="2026-12-31")["temporada_base"]
    alvo_low = (titulo_base or "").strip().lower()
    arquivos = []
    for arq in Path(pasta).glob(f"{glob_escape(titulo_base)} *#*.md"):
        prog_arq, temp_arq, num_arq = config.parsear_nome_edicao_arquivo(arq.name)
        if num_arq and prog_arq.strip().lower() == alvo_low:
            temp_ef = int(temp_arq) if temp_arq is not None else temp_base
            arquivos.append(((temp_ef, int(num_arq)), arq))
    arquivos.sort(key=lambda par: par[0], reverse=True)
    textos = []
    for _, arq in arquivos[:4]:
        try:
            conteudo = arq.read_text(encoding="utf-8", errors="ignore")
            primeiras = "\n".join(conteudo.splitlines()[:5])
            if extrair_data_de_texto(primeiras) == data_alvo:
                textos.append(conteudo.lower())
        except Exception:
            continue
    if textos:
        return "\n".join(textos)
    if arquivos:
        try:
            return arquivos[0][1].read_text(encoding="utf-8", errors="ignore").lower()
        except Exception:
            return ""
    return ""


def _palavras_relevantes(texto):
    """Extrai palavras únicas >= 5 letras (fora das stopwords) em minúsculas."""
    brutos = re.findall(r"[a-záéíóúâêôãõçA-ZÁÉÍÓÚÂÊÔÃÕÇ]{5,}", texto or "")
    unicos = []
    for termo in brutos:
        low = termo.lower()
        if low not in _STOPWORDS_RESUMO and low not in unicos:
            unicos.append(low)
    return unicos


def _post_ja_extraido_localmente(html_post, texto_local):
    """Confere por parágrafos editoriais do corpo (ou chamada 'Para hoje…' em HTMLs curtos) se o post já está no `.md`."""
    if not texto_local:
        return False
    texto_low = texto_local.lower()
    soup = BeautifulSoup(html_post, "html.parser")

    paragrafos_corpo = []
    for p in soup.find_all("p"):
        txt = p.get_text(" ", strip=True)
        if len(txt) < 70:
            continue
        if re.search(r"^(?:Para hoje|the news\b|Tempo de leitura|Veja mais|👉|🔋)", txt, re.I):
            continue
        paragrafos_corpo.append(txt)

    if len(paragrafos_corpo) >= 3:
        blocos_locais = [b for b in re.split(r"\n{2,}", texto_low) if len(b.strip()) >= 40]
        avaliados = 0
        encontrados = 0
        for p_txt in paragrafos_corpo[:10]:
            palavras = _palavras_relevantes(p_txt)
            if len(palavras) < 4:
                continue
            avaliados += 1
            if any(sum(1 for w in palavras if w in bloco) / len(palavras) >= 0.65 for bloco in blocos_locais):
                encontrados += 1
        if avaliados:
            return encontrados >= 2 and (encontrados / avaliados) >= 0.35

    para_hoje = next(
        (p.get_text(" ", strip=True) for p in soup.find_all(["p", "div"]) if "Para hoje" in p.get_text() and len(p.get_text()) < 500),
        "",
    )
    if para_hoje:
        miolo = re.sub(r"^.*?Para hoje[….:\s]+", "", para_hoje)
        miolo = re.sub(r"(?:Segunda|Terça|Quarta|Quinta|Sexta|Sábado|Domingo)[^;.]*$", "", miolo, flags=re.I)
        unicos = _palavras_relevantes(miolo)
    else:
        cabecalhos = [h.get_text(" ", strip=True) for h in soup.find_all(["h1", "h3", "h5"]) if len(h.get_text(strip=True)) > 15]
        unicos = _palavras_relevantes(" ".join(cabecalhos[:5]))

    if not unicos:
        return False
    hits = sum(1 for termo in unicos if termo in texto_low)
    return (hits / len(unicos)) >= 0.6


def _agrupar_cards_beehiiv(soup, arquivo_url):
    """Agrupa links `/p/` por URL canônica juntando os textos de âncoras duplicadas (imagem + título)."""
    cards = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if "/p/" not in href or "?" in href:
            continue
        url_post = urllib.parse.urljoin(arquivo_url, href)
        texto = a.get_text(" ", strip=True)
        prev = cards.get(url_post, "")
        if texto and texto not in prev:
            cards[url_post] = f"{prev} {texto}".strip() if prev else texto
        elif url_post not in cards:
            cards[url_post] = ""
    return list(cards.items())


def _verificar_fonte_beehiiv(
    chave,
    titulo_base,
    arquivo_url,
    ultima_data,
    get=requests.get,
    pasta_resultados=None,
    emails_atuais_grupo=None,
    urls_processadas=None,
    datas_necessarias=None,
    permitir_mesma_data_nao_extraida=False,
):
    """Verifica arquivo Beehiiv (`thenewscc.beehiiv.com/archive`, `aidrops/moneydrops/techdrops.com.br/archive`, `thejobs.com.br/archive`)."""
    urls_processadas = set(urls_processadas or ())
    datas_necessarias = set(datas_necessarias or ())
    min_necessaria = min(datas_necessarias) if datas_necessarias else None
    resp = _get_sem_cache(get, arquivo_url, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    cards = _agrupar_cards_beehiiv(soup, arquivo_url)
    if not cards:
        return []

    tem_night_gmail = any(_eh_edicao_night(e) for e in (emails_atuais_grupo or []))
    tem_manha_gmail = any(not _eh_edicao_night(e) for e in (emails_atuais_grupo or []))

    itens = []
    for idx, (url_post, texto_card) in enumerate(cards[:4]):
        if url_post in urls_processadas:
            continue
        eh_night = "/p/night" in url_post.lower() or "night #" in texto_card.lower()
        if emails_atuais_grupo and ((eh_night and tem_night_gmail) or (not eh_night and tem_manha_gmail)):
            continue

        dt_card = extrair_data_de_texto(texto_card) or extrair_data_de_texto(url_post)
        if dt_card is not None:
            eh_necessaria = dt_card in datas_necessarias
            if not eh_necessaria:
                if ultima_data:
                    if dt_card < ultima_data:
                        continue
                    if dt_card == ultima_data:
                        if not (eh_night or permitir_mesma_data_nao_extraida):
                            continue
                        resp_post = get(url_post, headers={"User-Agent": "Mozilla/5.0"}, timeout=25)
                        resp_post.raise_for_status()
                        texto_local = _texto_edicoes_da_data(pasta_resultados, titulo_base, dt_card) if pasta_resultados else ""
                        if _post_ja_extraido_localmente(resp_post.text, texto_local):
                            continue
                        rotulo_ed = "Edição noturna" if eh_night else f"Edição de '{chave}'"
                        logger.info(
                            f"[bold cyan]🌐 [Web] {rotulo_ed} de {dt_card:%d/%m/%Y} encontrada no site para '{escape(titulo_base)}' "
                            f"(ausente no último arquivo local). Baixando...[/bold cyan]"
                        )
                        itens.append(_montar_item_de_html(url_post, resp_post.text, filtros_grupo=[chave], data_forcada=dt_card))
                        continue
                elif (datetime.date.today() - dt_card).days > 2:
                    continue

            logger.info(
                f"[bold cyan]🌐 [Web] Edição de {dt_card:%d/%m/%Y} encontrada no site para '{escape(titulo_base)}' "
                f"(fonte: {escape(chave)} · última local: {ultima_data.strftime('%d/%m/%Y') if ultima_data else 'nenhuma'}). Baixando...[/bold cyan]"
            )
            itens.append(buscar_email_de_url(url_post, filtros_grupo=[chave], get=get, data_forcada=dt_card))
            continue

        if idx < 3:
            resp_post = get(url_post, headers={"User-Agent": "Mozilla/5.0"}, timeout=25)
            resp_post.raise_for_status()
            dt_post = _extrair_data_html_beehiiv(resp_post.text, url_post)
            if not dt_post:
                continue
            eh_necessaria = dt_post in datas_necessarias
            if eh_necessaria:
                texto_local = _texto_edicoes_da_data(pasta_resultados, titulo_base, dt_post) if pasta_resultados else ""
                if _post_ja_extraido_localmente(resp_post.text, texto_local):
                    continue
            elif ultima_data:
                if dt_post < ultima_data:
                    if not min_necessaria or dt_post < min_necessaria:
                        break
                    continue
                if dt_post == ultima_data:
                    if not permitir_mesma_data_nao_extraida:
                        continue
                    texto_local = _texto_edicoes_da_data(pasta_resultados, titulo_base, dt_post) if pasta_resultados else ""
                    if _post_ja_extraido_localmente(resp_post.text, texto_local):
                        continue
            elif (datetime.date.today() - dt_post).days > 2:
                break
            logger.info(
                f"[bold cyan]🌐 [Web] Edição de {dt_post:%d/%m/%Y} encontrada no site para '{escape(titulo_base)}' "
                f"(fonte: {escape(chave)} · última local: {ultima_data.strftime('%d/%m/%Y') if ultima_data else 'nenhuma'}). Baixando...[/bold cyan]"
            )
            itens.append(_montar_item_de_html(url_post, resp_post.text, filtros_grupo=[chave], data_forcada=dt_post))
    return itens


def _verificar_fonte_thepeak(chave, titulo_base, arquivo_url, ultima_data, get=requests.get):
    """Verifica `readthepeak.com/newsletters/morning-brief` e reúne os artigos públicos da edição se faltar."""
    resp = _get_sem_cache(get, arquivo_url, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    hrefs_validos = ["/newsletters/morning-brief/"]
    if getattr(config, "PROCESSAR_PEAK_WEEKEND_READER", True):
        hrefs_validos.append("/newsletters/weekend-reader/")
    link = next(
        (
            a for a in soup.find_all("a", href=True)
            if any(h in a["href"] for h in hrefs_validos) and a.get_text(strip=True)
        ),
        None,
    )
    if not link:
        return []
    url_edicao = urllib.parse.urljoin(arquivo_url, link["href"].strip())
    resp_ed = get(url_edicao, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
    resp_ed.raise_for_status()
    soup_ed = BeautifulSoup(resp_ed.text, "html.parser")
    tag_time = soup_ed.find("time")
    texto_data = (tag_time.get("datetime") or tag_time.get_text(" ", strip=True)) if tag_time else soup_ed.get_text(" ", strip=True)[:1500]
    dt_ed = extrair_data_de_texto(texto_data)
    if not dt_ed:
        return []
    if ultima_data and dt_ed <= ultima_data:
        return []
    if not ultima_data and (datetime.date.today() - dt_ed).days > 2:
        return []

    logger.info(
        f"[bold cyan]🌐 [Web] Edição de {dt_ed:%d/%m/%Y} encontrada no site para '{escape(titulo_base)}' "
        f"(última local: {ultima_data.strftime('%d/%m/%Y') if ultima_data else 'nenhuma'}). Baixando...[/bold cyan]"
    )
    url_sitemap = f"https://readthepeak.com/sitemaps/articles-{dt_ed:%Y-%m}.xml"
    artigos_html = []
    try:
        resp_sm = get(url_sitemap, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        if resp_sm.status_code == 200:
            ontem_iso = (dt_ed - datetime.timedelta(days=1)).isoformat()
            hoje_iso = dt_ed.isoformat()
            for bloco in re.findall(r"<url>.*?</url>", resp_sm.text, flags=re.S):
                m_loc = re.search(r"<loc>(https://readthepeak\.com/articles/[^<]+)</loc>", bloco)
                m_mod = re.search(r"<lastmod>([^<]+)</lastmod>", bloco)
                if not (m_loc and m_mod):
                    continue
                mod = m_mod.group(1)
                if mod.startswith(hoje_iso) or (mod.startswith(ontem_iso) and mod[11:13] >= "14"):
                    r_art = get(m_loc.group(1), headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
                    if r_art.status_code == 200:
                        s_art = BeautifulSoup(r_art.text, "html.parser")
                        art_tag = s_art.find("article") or s_art.find("main")
                        if art_tag:
                            artigos_html.append(str(art_tag))
    except Exception as e:
        logger.warning(f"[yellow]⚠ Falha ao consultar sitemap do The Peak: {escape(str(e))}[/yellow]")

    if artigos_html:
        h1_txt = soup_ed.h1.get_text(" ", strip=True) if soup_ed.h1 else "Morning Brief"
        html_combinado = f"<html><body><h1>{h1_txt}</h1>\n" + "\n<hr/>\n".join(artigos_html) + "</body></html>"
        return [_montar_item_de_html(url_edicao, html_combinado, filtros_grupo=[chave], data_forcada=dt_ed)]
    return [_montar_item_de_html(url_edicao, resp_ed.text, filtros_grupo=[chave], data_forcada=dt_ed)]


def _datas_par_necessarias(chave, itens_coletados, mapeamento, pares_fontes):
    """Calcula datas esperadas de `chave` necessárias para parear com itens já coletados da fonte parceira."""
    necessarias = set()
    if not pares_fontes or not itens_coletados:
        return necessarias
    grupos_tmp = agrupar_emails(itens_coletados, mapeamento)
    chave_low = chave.lower()
    for par in pares_fontes:
        for regra in par.get("regras_pareamento", []):
            if (regra.get("aguarda") or "").lower() != chave_low:
                continue
            origem = (regra.get("fonte") or "").lower()
            dias = set(regra.get("dias") or ())
            delta = int(regra.get("delta_dias", 0))
            for item in grupos_tmp.get(origem, []):
                dt = _extrair_data_item(item)
                if dt and dt.weekday() in dias:
                    necessarias.add(dt + datetime.timedelta(days=delta))
    return necessarias


def _obrigatorias_satisfeitas_itens(itens_disponiveis, obrigatorias, complementares, chave_padrao=""):
    """Confere se todas as fontes obrigatórias do dia têm item não-complementar coletado."""
    if not obrigatorias:
        return True
    compl = {str(c).strip().lower() for c in (complementares or ("rss",)) if str(c).strip()}
    disponiveis = set()
    for it in (itens_disponiveis or ()):
        if not isinstance(it, dict):
            continue
        origem = str(it.get("origem") or "gmail").strip().lower()
        if origem in compl:
            continue
        ch_it = str(it.get("fonte_chave") or chave_padrao or "").strip().lower()
        if ch_it:
            disponiveis.add(ch_it)
    return all(ob in disponiveis for ob in obrigatorias)


def buscar_edicoes_faltantes_na_web(
    emails_atuais,
    pasta_resultados=None,
    filtros_grupo=None,
    fontes_web=None,
    mapeamento=None,
    get=requests.get,
    caminho_controle_fontes=None,
    pares_fontes=None,
    caminho_controle_noticias=None,
    forcar_pares=False,
    forcar=False,
    agora=None,
    so_rss=False,
    standby_rss=None,
    max_workers_web=6,
    programas_permitidos=None,
):
    """Dupla verificação paralela: para cada fonte externa sem e-mail não lido hoje (e feeds RSS nativos),
    checa nos sites/feeds oficiais se há edições ou notícias mais recentes que o controle local.
    """
    pasta_resultados = pasta_resultados or config.RESULTADOS_DIR
    fontes_web = fontes_web if fontes_web is not None else config.FONTES_WEB
    mapeamento = mapeamento or config.MAPEAMENTO_PREFIXOS
    pares_fontes = pares_fontes if pares_fontes is not None else config.PARES_FONTES
    if not fontes_web:
        return []

    if caminho_controle_fontes is None:
        if Path(pasta_resultados).resolve() == Path(config.RESULTADOS_DIR).resolve():
            caminho_controle_fontes = config.CONTROLE_FONTES_PATH
        else:
            caminho_controle_fontes = Path(pasta_resultados) / "controle_fontes.json"
    if caminho_controle_noticias is None:
        if Path(pasta_resultados).resolve() == Path(config.RESULTADOS_DIR).resolve():
            caminho_controle_noticias = config.CONTROLE_NOTICIAS_PATH
        else:
            caminho_controle_noticias = Path(pasta_resultados) / "controle_noticias.json"

    sincronizar_controle_fontes_com_local(
        pasta_resultados,
        caminho_controle_fontes=caminho_controle_fontes,
        mapeamento=mapeamento,
    )
    controle_fontes = carregar_controle_fontes(caminho_controle_fontes)

    agora_brt = agora or datetime.datetime.now(_FUSO_BRT)
    if agora_brt.tzinfo is not None:
        agora_brt = agora_brt.astimezone(_FUSO_BRT)
    else:
        agora_brt = agora_brt.replace(tzinfo=_FUSO_BRT)

    fontes_pareadas = {
        f.lower() for par in (pares_fontes or []) for f in (par.get("fontes") or [])
    }
    parceiros_por_fonte = {}
    for par in (pares_fontes or []):
        fs = [f.lower() for f in (par.get("fontes") or [])]
        for f in fs:
            parceiros_por_fonte[f] = fs

    grupos_map = agrupar_emails(emails_atuais, mapeamento)
    grupos_presentes = set(grupos_map.keys())
    titulos_presentes = {mapeamento.get(c, c) for c in grupos_presentes}
    alvo_desc = "feeds RSS oficiais" if so_rss else "sites e feeds oficiais"
    logger.info(f"[cyan]🔎 [Web] Verificando nos {alvo_desc} se há edições ou notícias novas...[/cyan]")

    permitidos_norm = (
        {config._norm_chave_grade(p) for p in programas_permitidos if p}
        if programas_permitidos is not None
        else None
    )

    rss_aguardando_hora = []
    rss_ja_extraidos_hoje = []
    rss_aguardando_obrigatoria = []
    tarefas_rss_adiadas = []
    tarefas = []

    for ordem_idx, (chave, cfg_web) in enumerate(fontes_web.items()):
        titulo_base = mapeamento.get(chave, chave)
        chave_low = chave.lower()
        tipo = (cfg_web.get("tipo") or "").lower()
        rss_urls_esporte = (
            list(cfg_web.get("rss_urls") or cfg_web.get("rss_urls_sabado") or [])
            if chave_low == config.PREFIXO_FUTEBOL.lower()
            else []
        )
        if so_rss and tipo != "rss" and not rss_urls_esporte:
            continue

        forcado_filtro = False
        if filtros_grupo:
            termos_match = [chave_low, titulo_base.lower()] + parceiros_por_fonte.get(chave_low, [])
            for alias, dest in _ALIASES_PREFIXO.items():
                if dest in termos_match:
                    termos_match.append(alias)
            if not any(f.lower() in termo for f in filtros_grupo for termo in termos_match):
                continue
            forcado_filtro = True
        elif permitidos_norm is not None and config._norm_chave_grade(titulo_base) not in permitidos_norm:
            isenta_cfg_web = str(cfg_web.get("turno_override") or "").strip().lower() == "ambos"
            if not (config.fonte_isenta_de_turno([chave_low]) or isenta_cfg_web):
                continue

        emails_grupo = grupos_map.get(chave, [])
        eh_pareada = chave_low in fontes_pareadas
        esperado_dia = 2 if chave == "the news" else 1

        reg_fonte = controle_fontes.get(chave_low) or {}
        ultima_data_str = reg_fonte.get("ultima_data") or ""
        ultima_data = None
        if ultima_data_str:
            try:
                ultima_data = datetime.date.fromisoformat(ultima_data_str)
            except ValueError:
                ultima_data = None
        if ultima_data is None:
            ultima_data = ultima_data_extraida_local(pasta_resultados, titulo_base)

        if rss_urls_esporte:
            cfg_esp_rss = {**cfg_web, "urls": rss_urls_esporte, "tipo": "rss"}
            tarefa_rss_esp = {
                "ordem": f"{ordem_idx}:rss",
                "chave": chave,
                "chave_low": chave_low,
                "titulo_base": titulo_base,
                "cfg_web": cfg_esp_rss,
                "tipo": "rss",
                "emails_grupo": emails_grupo,
                "ultima_data": ultima_data,
                "eh_pareada": False,
                "esperado_dia": 1,
                "mesclar_com_email": True,
                "urls_processadas": set(),
            }
            obrigatorias_dia, complementares_dia = config.obter_fontes_obrigatorias_programa(
                titulo_base, data_ref=agora_brt.date()
            )
            forcar_bypass_esp = bool(so_rss or forcar_pares or forcar or forcado_filtro)
            # Nos dias em que o programa exige fonte obrigatória (ex.: tns sports seg–sex),
            # adiamos a coleta RSS até checar Gmail + site direto para não queimar URLs do RSS à toa.
            adiar_rss_esp = (
                bool(obrigatorias_dia)
                and not forcar_bypass_esp
                and not _obrigatorias_satisfeitas_itens(
                    emails_grupo, obrigatorias_dia, complementares_dia, chave_padrao=chave_low
                )
            )
            if adiar_rss_esp:
                tarefas_rss_adiadas.append((tarefa_rss_esp, obrigatorias_dia, complementares_dia))
            else:
                tarefas.append(tarefa_rss_esp)
            arquivo_url_esp = cfg_web.get("arquivo_url") or ""
            if (
                not so_rss
                and len(emails_grupo) < esperado_dia
                and titulo_base not in titulos_presentes
                and arquivo_url_esp
            ):
                tarefas.append({
                    "ordem": f"{ordem_idx}:web",
                    "chave": chave,
                    "chave_low": chave_low,
                    "titulo_base": titulo_base,
                    "cfg_web": cfg_web,
                    "tipo": tipo,
                    "arquivo_url": arquivo_url_esp,
                    "emails_grupo": emails_grupo,
                    "ultima_data": ultima_data,
                    "eh_pareada": False,
                    "esperado_dia": esperado_dia,
                    "urls_processadas": set(reg_fonte.get("urls") or ()),
                    "datas_necessarias": set(),
                    "permitir_mesma_data": False,
                })
            continue

        isenta_turno = config.fonte_isenta_de_turno([chave_low])
        if tipo != "rss":
            if len(emails_grupo) >= esperado_dia:
                continue
            if not eh_pareada and not isenta_turno and esperado_dia == 1 and titulo_base in titulos_presentes:
                continue

        if tipo == "rss":
            forcar_rss = so_rss or forcar_pares or forcado_filtro
            hora_min = cfg_web.get("hora_minima") or ""
            if not forcar_rss and hora_min and not janela_horaria_liberada(hora_min, agora_brt):
                rss_aguardando_hora.append((chave, titulo_base, hora_min))
                continue
            max_por_dia = int(cfg_web.get("max_por_dia", 0) or 0)
            if not forcar_rss and max_por_dia >= 1 and ultima_data == agora_brt.date():
                rss_ja_extraidos_hoje.append((chave, titulo_base))
                continue

            tarefas.append({
                "ordem": f"{ordem_idx}:rss",
                "chave": chave,
                "chave_low": chave_low,
                "titulo_base": titulo_base,
                "cfg_web": cfg_web,
                "tipo": "rss",
                "emails_grupo": emails_grupo,
                "ultima_data": ultima_data,
                "eh_pareada": eh_pareada,
                "esperado_dia": esperado_dia,
            })
            continue

        arquivo_url = cfg_web.get("arquivo_url") or ""
        if not arquivo_url:
            continue

        tarefas.append({
            "ordem": f"{ordem_idx}:web",
            "chave": chave,
            "chave_low": chave_low,
            "titulo_base": titulo_base,
            "cfg_web": cfg_web,
            "tipo": tipo,
            "arquivo_url": arquivo_url,
            "emails_grupo": emails_grupo,
            "ultima_data": ultima_data,
            "eh_pareada": eh_pareada,
            "esperado_dia": esperado_dia,
            "urls_processadas": set(reg_fonte.get("urls") or ()),
            "datas_necessarias": _datas_par_necessarias(chave_low, list(emails_atuais), mapeamento, pares_fontes),
            "permitir_mesma_data": (eh_pareada or isenta_turno) and not reg_fonte,
        })

    def _executar_tarefa(t, datas_extra=None):
        tipo = t["tipo"]
        chave = t["chave"]
        chave_low = t["chave_low"]
        titulo_base = t["titulo_base"]
        ultima_data = t["ultima_data"]
        if tipo == "rss":
            chaves_vistas, _, _ = carregar_historico_noticias(
                chave_low,
                titulo_base,
                gmail_service=None,
                caminho_controle=caminho_controle_noticias,
                pasta_resultados=pasta_resultados,
                ultima_data=ultima_data,
            )
            for e_ant in t["emails_grupo"]:
                for it in extrair_noticias_email(e_ant):
                    chaves_vistas.add(it["chave"])
                    cu = normalizar_chave_url(it.get("url", ""))
                    if cu:
                        chaves_vistas.add(cu)
            try:
                novos = coletar_feed_rss(
                    chave,
                    titulo_base,
                    t["cfg_web"],
                    chaves_vistas=chaves_vistas,
                    ultima_data=ultima_data,
                    get=get,
                    agora=agora_brt,
                )
                for n in novos:
                    n.setdefault("origem", "rss")
                return novos
            except Exception as e:
                logger.warning(f"[yellow]  ⚠ [RSS] Não foi possível verificar '{escape(titulo_base)}': {escape(str(e))}[/yellow]")
                return []

        datas_nec = set(t["datas_necessarias"]) | set(datas_extra or ())
        arquivo_url = t["arquivo_url"]
        try:
            if tipo == "thenews":
                return _verificar_fonte_thenews(
                    chave,
                    titulo_base,
                    arquivo_url,
                    ultima_data,
                    get=get,
                    datas_necessarias=datas_nec,
                    hoje_ref=agora_brt.date(),
                )
            if tipo == "beehiiv":
                return _verificar_fonte_beehiiv(
                    chave,
                    titulo_base,
                    arquivo_url,
                    ultima_data,
                    get=get,
                    pasta_resultados=pasta_resultados,
                    emails_atuais_grupo=t["emails_grupo"],
                    urls_processadas=t["urls_processadas"],
                    datas_necessarias=datas_nec,
                    permitir_mesma_data_nao_extraida=t["permitir_mesma_data"],
                )
            if tipo == "thepeak":
                return _verificar_fonte_thepeak(chave, titulo_base, arquivo_url, ultima_data, get=get)
        except Exception as e:
            logger.warning(
                f"[yellow]  ⚠ [Web] Não foi possível verificar '{escape(titulo_base)}' ({escape(arquivo_url)}): {escape(str(e))}[/yellow]"
            )
        return []

    resultados_por_ordem = {}
    if len(tarefas) <= 1 or max_workers_web <= 1:
        for t in tarefas:
            resultados_por_ordem[t["ordem"]] = _executar_tarefa(t)
    else:
        workers = min(max_workers_web, len(tarefas))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="web") as ex:
            futuros = {ex.submit(_executar_tarefa, t): t for t in tarefas}
            for fut in concurrent.futures.as_completed(futuros):
                t = futuros[fut]
                try:
                    resultados_por_ordem[t["ordem"]] = fut.result()
                except Exception as e:
                    logger.warning(f"[yellow]  ⚠ [Web] Falha inesperada em '{escape(t['titulo_base'])}': {escape(str(e))}[/yellow]")
                    resultados_por_ordem[t["ordem"]] = []

    # Libera RSS adiado apenas se a fonte obrigatória foi obtida via site direto na 1ª onda.
    for tarefa_rss, obrig_dia, compl_dia in tarefas_rss_adiadas:
        ch_low = tarefa_rss["chave_low"]
        itens_web_chave = [
            it
            for t_item in tarefas
            if t_item["tipo"] != "rss" and t_item["chave_low"] == ch_low
            for it in resultados_por_ordem.get(t_item["ordem"], [])
        ]
        if _obrigatorias_satisfeitas_itens(
            list(tarefa_rss["emails_grupo"]) + itens_web_chave,
            obrig_dia,
            compl_dia,
            chave_padrao=ch_low,
        ):
            tarefas.append(tarefa_rss)
            resultados_por_ordem[tarefa_rss["ordem"]] = _executar_tarefa(tarefa_rss)
        else:
            rss_aguardando_obrigatoria.append((tarefa_rss["chave"], tarefa_rss["titulo_base"], obrig_dia))

    # 2ª onda (pares): se uma fonte pareada trouxe item novo na 1ª onda, verifica se desbloqueou data necessária no parceiro
    coletados_onda1 = [
        item for t_item in tarefas for item in resultados_por_ordem.get(t_item["ordem"], [])
    ]
    if coletados_onda1 and pares_fontes:
        for t in tarefas:
            if t["tipo"] == "rss" or not t["eh_pareada"]:
                continue
            novas_datas = _datas_par_necessarias(
                t["chave_low"], list(emails_atuais) + coletados_onda1, mapeamento, pares_fontes
            ) - set(t["datas_necessarias"])
            if not novas_datas:
                continue
            ja_baixados = resultados_por_ordem.get(t["ordem"], [])
            urls_ja = {x.get("url") for x in ja_baixados if x.get("url")}
            extras = [x for x in _executar_tarefa(t, datas_extra=novas_datas) if not x.get("url") or x.get("url") not in urls_ja]
            if extras:
                resultados_por_ordem[t["ordem"]] = ja_baixados + extras

    recuperados = []
    titulos_recuperados_nao_pareados = set(titulos_presentes)
    for t in tarefas:
        novos = resultados_por_ordem.get(t["ordem"], [])
        if not novos:
            continue
        if (
            t["tipo"] != "rss"
            and not t["eh_pareada"]
            and not config.fonte_isenta_de_turno([t["chave_low"]])
            and t["esperado_dia"] == 1
            and t["titulo_base"] in titulos_recuperados_nao_pareados
        ):
            continue
        recuperados.extend(novos)
        if (
            t["tipo"] != "rss"
            and not t["eh_pareada"]
            and not config.fonte_isenta_de_turno([t["chave_low"]])
            and len(t["emails_grupo"]) + len(novos) >= t["esperado_dia"]
        ):
            titulos_recuperados_nao_pareados.add(t["titulo_base"])

    for chave, titulo_base, obrig_dia in rss_aguardando_obrigatoria:
        if standby_rss is not None:
            standby_rss.append({
                "chave": chave,
                "titulo": titulo_base,
                "motivo": "fonte_obrigatoria",
                "aguardando": ", ".join(obrig_dia),
                "hora_minima": "",
                "data": agora_brt.date(),
            })
    for chave, titulo_base, hora_min in rss_aguardando_hora:
        if standby_rss is not None:
            standby_rss.append({
                "chave": chave,
                "titulo": titulo_base,
                "motivo": "hora",
                "hora_minima": hora_min,
                "data": agora_brt.date(),
            })
    for chave, titulo_base in rss_ja_extraidos_hoje:
        if standby_rss is not None:
            standby_rss.append({
                "chave": chave,
                "titulo": titulo_base,
                "motivo": "diario",
                "hora_minima": "",
                "data": agora_brt.date(),
            })

    destino_rss_log = log_detalhe if standby_rss is not None else logger
    if rss_aguardando_obrigatoria:
        for _, tit_ob, obrig_list in rss_aguardando_obrigatoria:
            alvos_txt = ", ".join(obrig_list)
            destino_rss_log.info(
                f"[yellow]  ⏸ [{escape(tit_ob)}] Em stand by: aguardando fonte obrigatória "
                f"'{escape(alvos_txt)}' (Gmail ou site) — coleta RSS adiada "
                f"(use --forcar-pares, --so-rss ou --grupo para liberar)[/yellow]"
            )
    if rss_aguardando_hora:
        nomes_h = ", ".join(t for _, t, _ in rss_aguardando_hora)
        hora_ref = rss_aguardando_hora[0][2]
        destino_rss_log.info(
            f"[yellow]  ⏸ [RSS] Aguardando janela das {escape(hora_ref)}: {escape(nomes_h)} "
            f"(use --so-rss, --grupo ou --forcar-pares para antecipar)[/yellow]"
        )
    if rss_ja_extraidos_hoje:
        nomes_j = ", ".join(t for _, t in rss_ja_extraidos_hoje)
        destino_rss_log.info(
            f"[dim]  ⏸ [RSS] Já extraído(s) hoje ({agora_brt:%d/%m}): {escape(nomes_j)} "
            f"— novas notícias acumulando para amanhã (use --so-rss, --grupo ou --forcar-pares para forçar)[/dim]"
        )

    if not recuperados:
        logger.info("[dim]  ✔ [Web] Todas as fontes externas estão em dia com os arquivos locais.[/dim]")
    return recuperados
