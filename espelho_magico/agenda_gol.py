"""Ciclo fechado Agenda do Dia -> Resultados para o Gol Contra (ESPN + busca web estruturada).

1. Ao salvar um Gol Contra #<N>.md, extrai determinísticamente os jogos de `## Agenda do Dia`
   e persiste em JSON indexado por data ISO (`controle_agenda_gol_contra.json`), mantendo 7 dias.
2. Na edição seguinte, cruza a agenda anterior com o bloco da ESPN (custo zero, sem duplicar)
   e consulta em lote via Google Search (`google-genai`) apenas as lacunas, aceitando só
   placares com `status == "encerrado"` e `confianca == "alta"` até o teto configurado.
"""
import datetime
import json
import os
import re
import unicodedata
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote_plus

import requests
from google import genai  # noqa: F401  # mantido para monkeypatch em testes
from google.genai import types

from . import config
from .grounding import (
    _obter_broker_gemini,
    _parsear_pubdate_rss,
    _selecionar_modelos_grounding,
    _selecionar_modelos_leve_primeiro,
)
from .llm import _chave_data_h1
from .log import escape, log_detalhe, logger

_RE_SECAO_AGENDA = re.compile(
    r"^##\s+(?:Agenda\s+do\s+Dia|Agenda\s+de\s+Hoje|Agenda\s+Esportiva)\b",
    re.I,
)
_RE_ITEM_HORARIO_COMP = re.compile(
    r"^(\d{1,2}h(?:\d{2})?|\d{1,2}:\d{2})\s*[—–\-:]\s*([^:\n]+?)\s*:\s*(.+)$",
    re.I,
)
_RE_ITEM_HORARIO_SIMPLES = re.compile(
    r"^(\d{1,2}h(?:\d{2})?|\d{1,2}:\d{2})\s*[—–\-:]\s*(.+)$",
    re.I,
)
_RE_CONFRONTO_SEP = re.compile(r"\s+(?:x|×|vs\.?)\s+", re.I)
_RE_LINHA_PLACAR_ESPN = re.compile(
    r"^\s*[-*•]\s+(.+?)\s+(\d+)\s*[x×-]\s*(\d+)\s+(.+?)\s*$",
    re.I,
)
_RE_PLACAR_COMPLETO = re.compile(
    r"^\s*(\d{1,3})\s*(?:x|×|-)\s*(\d{1,3})(?:\s*\(([^)\n]{1,30})\))?\s*$",
    re.I,
)

_ALIASES_COMPETICAO = {
    "champions league": ("uefa champions league", "UEFA Champions League"),
    "uefa champions league": ("uefa champions league", "UEFA Champions League"),
    "liga dos campeoes": ("uefa champions league", "UEFA Champions League"),
    "liga dos campeoes da uefa": ("uefa champions league", "UEFA Champions League"),
    "europa league": ("uefa europa league", "UEFA Europa League"),
    "uefa europa league": ("uefa europa league", "UEFA Europa League"),
    "liga europa": ("uefa europa league", "UEFA Europa League"),
    "conference league": ("uefa conference league", "UEFA Conference League"),
    "uefa conference league": ("uefa conference league", "UEFA Conference League"),
    "libertadores": ("copa libertadores", "Copa Libertadores"),
    "copa libertadores": ("copa libertadores", "Copa Libertadores"),
    "conmebol libertadores": ("copa libertadores", "Copa Libertadores"),
    "libertadores da america": ("copa libertadores", "Copa Libertadores"),
    "sul americana": ("copa sul americana", "Copa Sul-Americana"),
    "sul-americana": ("copa sul americana", "Copa Sul-Americana"),
    "copa sul americana": ("copa sul americana", "Copa Sul-Americana"),
    "copa sul-americana": ("copa sul americana", "Copa Sul-Americana"),
    "conmebol sudamericana": ("copa sul americana", "Copa Sul-Americana"),
    "sudamericana": ("copa sul americana", "Copa Sul-Americana"),
    "brasileirao": ("brasileirao serie a", "Brasileirão Série A"),
    "brasileirao serie a": ("brasileirao serie a", "Brasileirão Série A"),
    "campeonato brasileiro": ("brasileirao serie a", "Brasileirão Série A"),
    "serie a brasileirao": ("brasileirao serie a", "Brasileirão Série A"),
    "premier league": ("premier league", "Premier League"),
    "english premier league": ("premier league", "Premier League"),
    "campeonato ingles": ("premier league", "Premier League"),
    "la liga": ("la liga", "La Liga"),
    "laliga": ("la liga", "La Liga"),
    "spanish laliga": ("la liga", "La Liga"),
    "campeonato espanhol": ("la liga", "La Liga"),
    "bundesliga": ("bundesliga", "Bundesliga"),
    "german bundesliga": ("bundesliga", "Bundesliga"),
    "campeonato alemao": ("bundesliga", "Bundesliga"),
    "serie a": ("serie a", "Serie A"),
    "italian serie a": ("serie a", "Serie A"),
    "serie a italiana": ("serie a", "Serie A"),
    "campeonato italiano": ("serie a", "Serie A"),
    "ligue 1": ("ligue 1", "Ligue 1"),
    "french ligue 1": ("ligue 1", "Ligue 1"),
    "campeonato frances": ("ligue 1", "Ligue 1"),
}

_ALIASES_PADRAO_AGENDA = {
    "psg": "paris saint germain",
    "paris saint germain": "paris saint germain",
    "paris sg": "paris saint germain",
    "man city": "manchester city",
    "manchester city": "manchester city",
    "man utd": "manchester united",
    "man united": "manchester united",
    "manchester united": "manchester united",
    "bayern": "bayern munich",
    "bayern munich": "bayern munich",
    "bayern de munique": "bayern munich",
    "bayern munique": "bayern munich",
    "atletico de madrid": "atletico madrid",
    "atletico madrid": "atletico madrid",
    "atl madrid": "atletico madrid",
    "inter de milao": "inter milan",
    "inter milan": "inter milan",
    "internazionale": "inter milan",
    "sporting cp": "sporting",
    "sporting": "sporting",
    "vasco da gama": "vasco",
    "vasco": "vasco",
    "athletico": "athletico pr",
    "athletico pr": "athletico pr",
    "athletico paranaense": "athletico pr",
    "atletico pr": "athletico pr",
    "atletico mg": "atletico mg",
    "atletico mineiro": "atletico mg",
    "galo": "atletico mg",
    "rb leipzig": "leipzig",
    "leipzig": "leipzig",
    "bayer leverkusen": "leverkusen",
    "leverkusen": "leverkusen",
    "borussia dortmund": "dortmund",
    "b dortmund": "dortmund",
    "red bull bragantino": "bragantino",
    "rb bragantino": "bragantino",
    "slavia praga": "slavia prague",
    "slavia prague": "slavia prague",
    "club brugge": "club brugge",
    "nottm forest": "nottingham forest",
    "spurs": "tottenham",
    "tottenham hotspur": "tottenham",
    "newcastle united": "newcastle",
}

_PROMPT_SISTEMA_RESULTADOS = (
    "Você é um verificador factual de placares esportivos via Google Search.\n"
    "TAREFA ÚNICA: para a lista exata de confrontos da data informada, consulte o placar final.\n"
    "REGRAS RÍGIDAS:\n"
    "1. Responda EXCLUSIVAMENTE um objeto JSON válido neste formato:\n"
    '{"resultados": [{"mandante": "...", "visitante": "...", "placar": "2 x 1", '
    '"status": "encerrado|em_andamento|adiado|nao_encontrado", "confianca": "alta|media|baixa"}]}\n'
    "2. NÃO adicione jogos extras fora da lista nem escreva comentários fora do JSON.\n"
    "3. Use status='encerrado' e confianca='alta' SOMENTE quando o placar final oficial daquela data "
    "estiver inequívoco na busca; se estiver ao vivo, adiado, cancelado ou sem confirmação clara, "
    "use 'em_andamento', 'adiado' ou 'nao_encontrado' e/ou confianca 'media'/'baixa' (nunca chute placar).\n"
    "4. Em esportes com pontuação corrida (basquete, vôlei, futebol americano), informe o placar final "
    "em sets ou pontos no formato 'A x B' (ex.: '3 x 1' no vôlei, '112 x 104' na NBA)."
)


def _norm(texto):
    sem_acento = "".join(
        ch for ch in unicodedata.normalize("NFKD", (texto or "").strip().lower())
        if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", sem_acento).strip()


def resultados_agenda_desativado():
    """Kill-switch operacional via variável de ambiente."""
    val = os.environ.get("DESATIVAR_RESULTADOS_AGENDA", "")
    return val.strip().lower() in ("1", "true", "sim", "yes", "s")


def normalizar_time_agenda(nome):
    """Normaliza nome de equipe/clube usando aliases de config.json e siglas comuns."""
    limpo = re.sub(r"[^a-z0-9]+", " ", _norm(nome)).strip()
    if not limpo:
        return ""
    aliases_cfg = {
        re.sub(r"[^a-z0-9]+", " ", _norm(k)).strip(): re.sub(r"[^a-z0-9]+", " ", _norm(v)).strip()
        for k, v in ((getattr(config, "FUTEBOL", None) or {}).get("aliases_placares") or {}).items()
        if k and v
    }
    mapa = {**_ALIASES_PADRAO_AGENDA, **aliases_cfg}
    if limpo in mapa:
        return mapa[limpo]
    sem_sufixo = re.sub(r"\b(?:fc|sc|ec|ac|cf|as|club|clube|cp)\b", " ", limpo)
    sem_sufixo = re.sub(r"\s+", " ", sem_sufixo).strip()
    return mapa.get(sem_sufixo, sem_sufixo or limpo)


def normalizar_competicao_agenda(competicao):
    """Retorna `(chave_canonica, titulo_canonico)` unificando aliases de competição (ex.: Champions League)."""
    bruto = re.sub(r"\s+", " ", (competicao or "").strip()).strip(" —–-:")
    if not bruto:
        return "outros", "Outros"
    chave_busca = re.sub(r"[^a-z0-9]+", " ", _norm(bruto)).strip()
    if chave_busca in _ALIASES_COMPETICAO:
        return _ALIASES_COMPETICAO[chave_busca]
    return _norm(bruto), bruto


def _times_equivalentes(nome_a, nome_b):
    """Retorna True se dois nomes de equipe representam o mesmo clube (ex.: 'Atlético' e 'Atlético de Madrid')."""
    na = normalizar_time_agenda(nome_a)
    nb = normalizar_time_agenda(nome_b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta = na.split()
    tb = nb.split()
    if len(ta) == len(tb):
        return False
    curto, longo = (ta, tb) if len(ta) < len(tb) else (tb, ta)
    return len(curto) >= 1 and len(curto[0]) >= 4 and longo[:len(curto)] == curto


def confrontos_equivalentes(m1, v1, m2, v2):
    """Retorna True quando dois confrontos referem-se ao mesmo jogo (tolerando abreviação em um dos times)."""
    c1 = chave_confronto(m1, v1)
    c2 = chave_confronto(m2, v2)
    if c1 and c2 and c1 == c2:
        return True
    na1, nb1 = normalizar_time_agenda(m1), normalizar_time_agenda(v1)
    na2, nb2 = normalizar_time_agenda(m2), normalizar_time_agenda(v2)
    if not (na1 and nb1 and na2 and nb2):
        return False
    if (na1 == na2 and _times_equivalentes(v1, v2)) or (nb1 == nb2 and _times_equivalentes(m1, m2)):
        return True
    if (na1 == nb2 and _times_equivalentes(v1, m2)) or (nb1 == na2 and _times_equivalentes(m1, v2)):
        return True
    return False


def chave_confronto(mandante, visitante):
    """Chave canônica independente de ordem e resistente a aliases."""
    m_norm = normalizar_time_agenda(mandante)
    v_norm = normalizar_time_agenda(visitante)
    if not m_norm or not v_norm or m_norm == v_norm:
        return None
    return frozenset((m_norm, v_norm))


def _coerce_data(valor):
    if isinstance(valor, datetime.datetime):
        return valor.date()
    if isinstance(valor, datetime.date):
        return valor
    if isinstance(valor, str) and valor.strip():
        return datetime.date.fromisoformat(valor.strip()[:10])
    raise ValueError(f"Data inválida: {valor!r}")


def extrair_data_markdown(markdown, fallback=None):
    """Extrai a data do cabeçalho `# ...` em `datetime.date`, usando `fallback` se ausente."""
    primeira = (str(markdown or "").lstrip().splitlines() or [""])[0]
    ano, mes, dia = _chave_data_h1(primeira)
    if ano and mes and dia:
        try:
            return datetime.date(ano, mes, dia)
        except ValueError:
            pass
    return _coerce_data(fallback) if fallback is not None else datetime.date.today()


def _limpar_confronto_partes(competicao, confronto_raw):
    comp = re.sub(r"\*+", "", (competicao or "").strip()).strip(" —–-:")
    bruto = re.sub(r"\*+", "", (confronto_raw or "").strip())
    # Remove parêntese final de transmissão (SBT, TNT e HBO Max), (HBO Max), (Prime Video)...
    bruto = re.sub(r"\s*\([^)\n]+\)\s*$", "", bruto).strip()
    partes = _RE_CONFRONTO_SEP.split(bruto, maxsplit=1)
    if len(partes) != 2:
        return None
    mandante = partes[0].strip(" -–—:;,.")
    visitante = partes[1].strip(" -–—:;,.")
    if len(mandante) < 2 or len(visitante) < 2:
        return None
    return comp or "Outros", mandante, visitante


def extrair_agenda_do_markdown(markdown):
    """Extrai determinísticamente confrontos estruturados de `## Agenda do Dia`."""
    if not markdown or not str(markdown).strip():
        return []

    jogos = []
    vistos = set()
    na_agenda = False
    comp_sub = ""

    for linha_bruta in str(markdown).splitlines():
        linha = linha_bruta.strip()
        if linha.startswith("## "):
            if _RE_SECAO_AGENDA.match(linha):
                na_agenda = True
                comp_sub = ""
                continue
            if na_agenda:
                break
            continue
        if not na_agenda or not linha:
            continue
        if linha.startswith("### "):
            comp_sub = re.sub(r"\*+", "", linha[4:].strip()).strip(" —–-:")
            continue
        if not linha.startswith(("-", "*", "•")):
            continue

        item = re.sub(r"^\s*[-*•]\s+", "", linha).strip()
        item_sem_negrito = re.sub(r"\*+", "", item).strip()

        horario = ""
        comp = comp_sub
        confronto_raw = ""

        m1 = _RE_ITEM_HORARIO_COMP.match(item_sem_negrito)
        if m1:
            horario = m1.group(1).strip()
            comp = m1.group(2).strip()
            confronto_raw = m1.group(3).strip()
        else:
            m2 = _RE_ITEM_HORARIO_SIMPLES.match(item_sem_negrito)
            if m2:
                horario = m2.group(1).strip()
                resto_h = m2.group(2).strip()
                m_traco = re.match(r"^([^—–\n]+?)\s*[—–]\s*(.+)$", resto_h)
                if m_traco and not _RE_CONFRONTO_SEP.search(m_traco.group(1)) and _RE_CONFRONTO_SEP.search(m_traco.group(2)):
                    comp = m_traco.group(1).strip()
                    confronto_raw = m_traco.group(2).strip()
                else:
                    confronto_raw = resto_h
            elif ":" in item_sem_negrito:
                c_part, r_part = item_sem_negrito.split(":", 1)
                comp = c_part.strip()
                confronto_raw = r_part.strip()
            else:
                confronto_raw = item_sem_negrito

        parsed = _limpar_confronto_partes(comp, confronto_raw)
        if not parsed:
            continue
        comp_limpa, mandante, visitante = parsed
        chave = chave_confronto(mandante, visitante)
        sig = (chave, _norm(comp_limpa))
        if not chave or sig in vistos:
            continue
        vistos.add(sig)
        jogos.append({
            "horario": horario,
            "competicao": comp_limpa,
            "mandante": mandante,
            "visitante": visitante,
        })

    return jogos


def _carregar_mapa_agenda(caminho):
    arq = Path(caminho)
    if not arq.exists():
        return {}
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Erro ao ler {arq}: {escape(str(exc))}[/yellow]")
        return {}
    if not isinstance(dados, dict):
        return {}
    saida = {}
    for k, v in dados.items():
        if isinstance(k, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", k.strip()) and isinstance(v, list):
            saida[k.strip()] = v
    return saida


def salvar_agenda_por_data(data_edicao, jogos, caminho=None, retencao_dias=None, hoje_ref=None):
    """Salva confrontos da agenda indexados por data ISO, mantendo somente os últimos `retencao_dias` dias."""
    if not jogos:
        return False
    arq = Path(caminho or config.CONTROLE_AGENDA_GOL_PATH)
    dt_ed = _coerce_data(data_edicao)
    dias_ret = int(retencao_dias if retencao_dias is not None else config.AGENDA_RETENCAO_DIAS)
    ref = _coerce_data(hoje_ref) if hoje_ref is not None else max(dt_ed, datetime.date.today())

    mapa = _carregar_mapa_agenda(arq)
    mapa[dt_ed.isoformat()] = list(jogos)

    filtrado = {}
    for iso_k, lista in sorted(mapa.items()):
        try:
            dt_k = datetime.date.fromisoformat(iso_k)
        except ValueError:
            continue
        if (ref - dt_k).days < dias_ret:
            filtrado[iso_k] = lista

    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_text(json.dumps(filtrado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return True


def carregar_agenda_anterior(data_atual=None, caminho=None, max_dias_atras=None):
    """Retorna `(data_agenda, jogos)` para a agenda salva mais recente anterior a `data_atual` na janela."""
    arq = Path(caminho or config.CONTROLE_AGENDA_GOL_PATH)
    ref = _coerce_data(data_atual) if data_atual is not None else datetime.date.today()
    janela = int(max_dias_atras if max_dias_atras is not None else config.AGENDA_JANELA_BUSCA_DIAS)

    mapa = _carregar_mapa_agenda(arq)
    candidatos = []
    for iso_k, jogos in mapa.items():
        if not jogos:
            continue
        try:
            dt_k = datetime.date.fromisoformat(iso_k)
        except ValueError:
            continue
        delta = (ref - dt_k).days
        if 1 <= delta <= janela:
            candidatos.append((dt_k, jogos))

    if not candidatos:
        return None, []
    candidatos.sort(key=lambda item: item[0], reverse=True)
    return candidatos[0]


def extrair_pares_espn(resultados_espn_md):
    """Extrai pares `(mandante, visitante)` originais presentes no bloco da ESPN."""
    pares = []
    if not resultados_espn_md:
        return pares
    for linha in str(resultados_espn_md).splitlines():
        m = _RE_LINHA_PLACAR_ESPN.match(linha)
        if not m:
            continue
        pares.append((m.group(1).strip(), m.group(4).strip()))
    return pares


def cruzar_agenda_com_espn(jogos_agenda, resultados_espn_md):
    """Divide `jogos_agenda` em `(cobertos_espn, lacunas)` sem duplicar confrontos."""
    pares_espn = extrair_pares_espn(resultados_espn_md)
    chaves_espn = {ch for m, v in pares_espn if (ch := chave_confronto(m, v))}
    cobertos = []
    lacunas = []
    for jogo in jogos_agenda or []:
        mj = jogo.get("mandante", "")
        vj = jogo.get("visitante", "")
        ch = chave_confronto(mj, vj)
        ja_coberto = (ch and ch in chaves_espn) or any(
            confrontos_equivalentes(mj, vj, me, ve) for me, ve in pares_espn
        )
        if ja_coberto:
            cobertos.append(jogo)
        else:
            lacunas.append(jogo)
    return cobertos, lacunas


def prioridade_competicao(competicao):
    """Define prioridade de exibição/consulta (0=futebol top, 1=decisões/finais, 2=grandes ligas, 3=demais)."""
    norm = _norm(competicao)
    if any(
        k in norm
        for k in (
            "brasileir", "copa do brasil", "libertadores", "sul-americana", "sudamericana",
            "champions league", "europa league", "conference league", "premier league",
            "la liga", "laliga", "bundesliga", "serie a", "ligue 1", "intercontinental",
            "copa do mundo", "world cup", "copa america", "eliminat", "fa cup", "copa del rey",
            "paulista", "carioca", "gaucho", "mineiro", "copa do nordeste",
        )
    ):
        return 0
    if any(k in norm for k in ("final", "semifinal", "quartas", "playoff", "decis", "mundial de clubes")):
        return 1
    if any(k in norm for k in ("nba", "nfl", "ufc", "f1", "formula 1", "nbb", "superliga", "atp", "wta", "nhl", "mlb")):
        return 2
    return 3


def priorizar_jogos_agenda(jogos):
    """Ordena confrontos mantendo ordem relativa dentro de cada faixa de prioridade."""
    return [j for _, j in sorted(enumerate(jogos or []), key=lambda par: (prioridade_competicao(par[1].get("competicao", "")), par[0]))]


def parsear_resposta_resultados_agenda_json(texto):
    """Faz parse tolerante do JSON de placares retornado pela busca web."""
    if not texto or not str(texto).strip():
        return []
    bruto = str(texto).strip()
    m_cerca = re.search(r"```(?:json)?\s*\n?(.*?)\n?\s*```", bruto, flags=re.S | re.I)
    if m_cerca:
        bruto = m_cerca.group(1).strip()
    else:
        ini = bruto.find("{")
        fim = bruto.rfind("}")
        if ini != -1 and fim > ini:
            bruto = bruto[ini:fim + 1]
    try:
        dados = json.loads(bruto)
    except Exception:
        return []
    itens = dados.get("resultados") if isinstance(dados, dict) else None
    if not isinstance(itens, list):
        return []
    saida = []
    for item in itens:
        if not isinstance(item, dict):
            continue
        mandante = re.sub(r"\s+", " ", str(item.get("mandante") or "").strip())
        visitante = re.sub(r"\s+", " ", str(item.get("visitante") or "").strip())
        placar = re.sub(r"\s+", " ", str(item.get("placar") or "").strip())
        status = _norm(str(item.get("status") or ""))
        confianca = _norm(str(item.get("confianca") or ""))
        if mandante and visitante:
            saida.append({
                "mandante": mandante,
                "visitante": visitante,
                "placar": placar,
                "status": status,
                "confianca": confianca,
            })
    return saida


def validar_placar_confirmado(placar):
    """Valida e normaliza placar numérico (`A x B` ou `A x B (detalhe)`). Retorna string limpa ou None."""
    if not placar:
        return None
    m = _RE_PLACAR_COMPLETO.match(str(placar).strip())
    if not m:
        return None
    base = f"{int(m.group(1))} x {int(m.group(2))}"
    detalhe = (m.group(3) or "").strip()
    return f"{base} ({detalhe})" if detalhe else base


_PROMPT_SISTEMA_RESULTADOS_RSS = (
    "Você é um verificador factual de placares esportivos baseado EXCLUSIVAMENTE nas manchetes recentes "
    "do Google News RSS fornecidas pelo usuário.\n"
    "REGRAS RÍGIDAS:\n"
    "1. Responda EXCLUSIVAMENTE um objeto JSON válido neste formato:\n"
    '{"resultados": [{"mandante": "...", "visitante": "...", "placar": "2 x 1", '
    '"status": "encerrado|em_andamento|adiado|nao_encontrado", "confianca": "alta|media|baixa"}]}\n'
    "2. NÃO adicione jogos extras fora da lista nem escreva comentários fora do JSON.\n"
    "3. Manchetes podem trazer prefixo `[YYYY-MM-DD]`; priorize SEMPRE a manchete mais próxima da data dos jogos informada.\n"
    "4. Use status='encerrado' e confianca='alta' SOMENTE quando o placar final oficial desse confronto na data "
    "informada aparecer literalmente nas manchetes fornecidas. Se não constar nas manchetes, estiver ao vivo ou "
    "ambíguo, devolva status='nao_encontrado' e confianca='baixa' (nunca chute placar da memória)."
)


def _esportes_espn_para_lacunas(lacunas):
    """Mapeia competições das lacunas para endpoints públicos da ESPN sem chave."""
    slugs = []
    for jogo in lacunas or []:
        comp = _norm(jogo.get("competicao", ""))
        if "nba" in comp:
            alvo = "basketball/nba"
        elif "nfl" in comp:
            alvo = "football/nfl"
        elif "nhl" in comp:
            alvo = "hockey/nhl"
        elif "mlb" in comp:
            alvo = "baseball/mlb"
        elif prioridade_competicao(jogo.get("competicao", "")) == 0 or "futebol" in comp:
            alvo = "soccer/all"
        else:
            continue
        if alvo not in slugs:
            slugs.append(alvo)
    return slugs


def _nomes_competidor_espn(competitor):
    team = competitor.get("team") or {}
    brutos = [
        team.get("shortDisplayName"),
        team.get("displayName"),
        team.get("name"),
        team.get("location"),
        team.get("abbreviation"),
    ]
    return [b.strip() for b in brutos if b and str(b).strip()]


def buscar_resultados_espn_multiesporte(lacunas, data_agenda, fetcher=None, timeout=10):
    """Camada 0 (0 tokens LLM): busca placares encerrados nas APIs públicas gratuitas da ESPN multi-esporte."""
    if not lacunas:
        return [], []
    dt_ref = _coerce_data(data_agenda)
    slugs = _esportes_espn_para_lacunas(lacunas)
    if not slugs:
        return [], list(lacunas)

    datas_consulta = [dt_ref, dt_ref + datetime.timedelta(days=1)]
    eventos_encerrados = []

    for slug in slugs:
        for dt_c in datas_consulta:
            url = f"https://site.api.espn.com/apis/site/v2/sports/{slug}/scoreboard?dates={dt_c:%Y%m%d}&limit=300"
            try:
                if fetcher is not None:
                    dados = fetcher(slug, dt_c, url, timeout)
                else:
                    resp = requests.get(url, timeout=timeout)
                    if getattr(resp, "status_code", 0) != 200:
                        continue
                    dados = resp.json()
                if not isinstance(dados, dict):
                    continue
                for ev in dados.get("events") or []:
                    comps = ev.get("competitions") or []
                    if not comps:
                        continue
                    comp0 = comps[0]
                    st_type = ((comp0.get("status") or ev.get("status") or {}).get("type") or {})
                    if not st_type.get("completed", False):
                        continue
                    competitors = comp0.get("competitors") or []
                    if len(competitors) < 2:
                        continue
                    home = next((t for t in competitors if t.get("homeAway") == "home"), competitors[0])
                    away = next((t for t in competitors if t.get("homeAway") == "away"), competitors[1])
                    sc_home = str(home.get("score") or "").strip()
                    sc_away = str(away.get("score") or "").strip()
                    if not (sc_home.isdigit() and sc_away.isdigit()):
                        continue
                    eventos_encerrados.append((
                        _nomes_competidor_espn(home),
                        _nomes_competidor_espn(away),
                        int(sc_home),
                        int(sc_away),
                    ))
            except Exception:
                continue

    if not eventos_encerrados:
        return [], list(lacunas)

    achados = []
    restantes = []
    for jogo in lacunas:
        ch_jogo = chave_confronto(jogo.get("mandante", ""), jogo.get("visitante", ""))
        if not ch_jogo:
            restantes.append(jogo)
            continue
        m_norm = normalizar_time_agenda(jogo.get("mandante", ""))
        v_norm = normalizar_time_agenda(jogo.get("visitante", ""))
        encontrado = None
        for nomes_h, nomes_a, sc_h, sc_a in eventos_encerrados:
            norms_h = {normalizar_time_agenda(n) for n in nomes_h if n}
            norms_a = {normalizar_time_agenda(n) for n in nomes_a if n}
            if m_norm in norms_h and v_norm in norms_a:
                encontrado = f"{sc_h} x {sc_a}"
                break
            if m_norm in norms_a and v_norm in norms_h:
                encontrado = f"{sc_a} x {sc_h}"
                break
        if encontrado:
            achados.append({
                "mandante": jogo["mandante"],
                "visitante": jogo["visitante"],
                "placar": encontrado,
                "status": "encerrado",
                "confianca": "alta",
            })
        else:
            restantes.append(jogo)

    return achados, restantes


def buscar_manchetes_confrontos_rss(lacunas, data_agenda=None, timeout=8, max_por_jogo=3, fetcher=None, max_dias=None):
    """Consulta o Google News RSS gratuitamente filtrando `<pubDate>` pela janela curta do confronto."""
    if not lacunas:
        return {}
    timeout_rss = max(3, min(12, int(timeout or 8)))
    limite_dias = int(getattr(config, "AGENDA_RSS_MAX_DIAS", 7) if max_dias is None else max_dias)
    dt_ref = _coerce_data(data_agenda) if data_agenda is not None else datetime.date.today()

    def _ler_xml(alvo_rss, url_rss):
        if fetcher is not None:
            resp = fetcher(alvo_rss, url_rss, timeout_rss)
        else:
            resp = requests.get(
                url_rss,
                headers={"User-Agent": "Mozilla/5.0 (compatible; EspelhoMagico/3.6)"},
                timeout=timeout_rss,
            )
        if isinstance(resp, str):
            xml_txt = resp
        else:
            if getattr(resp, "status_code", 0) != 200:
                return []
            xml_txt = getattr(resp, "text", "") or ""
        if not xml_txt.strip():
            return []
        root = ET.fromstring(xml_txt)
        candidatos = []
        for idx_item, item in enumerate(root.findall(".//item")):
            t_el = item.find("title")
            if t_el is None or not t_el.text:
                continue
            tit_limpo = re.sub(r"\s+", " ", t_el.text.strip())
            p_el = item.find("pubDate")
            dt_pub = _parsear_pubdate_rss(p_el.text if p_el is not None else "")
            if dt_pub is not None and limite_dias > 0:
                if dt_pub < (dt_ref - datetime.timedelta(days=1)) or (dt_ref - dt_pub).days > limite_dias or (dt_pub - dt_ref).days > limite_dias:
                    continue
            tit_fmt = f"[{dt_pub:%Y-%m-%d}] {tit_limpo}" if dt_pub is not None else tit_limpo
            candidatos.append((0 if dt_pub is not None else 1, -(dt_pub.toordinal() if dt_pub else 0), idx_item, tit_fmt))
        candidatos.sort(key=lambda t: (t[0], t[1], t[2]))
        return [t[3] for t in candidatos[:max_por_jogo]]

    def _fetch_jogo(jogo):
        m = jogo.get("mandante", "").strip()
        v = jogo.get("visitante", "").strip()
        chave = f"{m} x {v}"
        q_pt = quote_plus(f'"{m}" "{v}" placar OR resultado')
        url_pt = f"https://news.google.com/rss/search?q={q_pt}&hl=pt-BR&gl=BR&ceid=BR:pt-419"
        try:
            tits = _ler_xml(jogo, url_pt)
            if not tits and fetcher is None:
                q_en = quote_plus(f'"{m}" "{v}" score')
                url_en = f"https://news.google.com/rss/search?q={q_en}&hl=en-US&gl=US&ceid=US:en"
                tits = _ler_xml(jogo, url_en)
            return chave, tits
        except Exception:
            return chave, []

    manchetes = {}
    with ThreadPoolExecutor(max_workers=min(6, len(lacunas))) as pool:
        for chave, tits in pool.map(_fetch_jogo, lacunas):
            manchetes[chave] = tits
    return manchetes


def consultar_resultados_agenda_rss_e_gemini(
    lacunas,
    data_agenda,
    api_keys=None,
    modelos=None,
    timeout=None,
    client_factory=None,
    rss_fetcher=None,
    gerenciador_gemini=None,
    max_dias_rss=None,
):
    """Camada A gratuita em lote: Google News RSS (filtrado por `<pubDate>`) + `GerenciadorGemini.gerar_json`."""
    if not lacunas:
        return [], ""
    chaves = list(api_keys if api_keys is not None else (config.GEMINI_API_KEYS or []))
    if gerenciador_gemini is None and not chaves:
        return [], ""

    dt_ref = _coerce_data(data_agenda)
    timeout_seg = int(timeout or config.AGENDA_TIMEOUT_SEGUNDOS or 25)
    manchetes = buscar_manchetes_confrontos_rss(
        lacunas,
        data_agenda=dt_ref,
        timeout=min(10, timeout_seg),
        fetcher=rss_fetcher,
        max_dias=max_dias_rss,
    )
    if sum(1 for v in manchetes.values() if v) == 0:
        log_detalhe.info("[dim]  ℹ Agenda RSS: nenhuma manchete retornada para os confrontos.[/dim]")
        return [], ""

    broker = _obter_broker_gemini(gerenciador_gemini, chaves, modelos, timeout_seg, client_factory)
    if broker is None:
        return [], ""

    linhas_jogos = []
    blocos_manchetes = []
    for idx, j in enumerate(lacunas, start=1):
        hr = f" ({j['horario']})" if j.get("horario") else ""
        chave = f"{j['mandante']} x {j['visitante']}"
        linhas_jogos.append(f"{idx}. [{j.get('competicao', 'Outros')}]{hr}: {chave}")
        tits = manchetes.get(chave) or []
        if tits:
            blocos_manchetes.append(f"- {chave}: " + " | ".join(tits))

    conteudo_rss = (
        f"Data dos jogos (horário de Brasília): {dt_ref:%d/%m/%Y} ({dt_ref:%Y-%m-%d})\n"
        f"Confrontos para verificar placar final:\n" + "\n".join(linhas_jogos)
        + "\n\nManchetes recentes (Google News RSS):\n" + "\n".join(blocos_manchetes)
    )
    modelos_cand = _selecionar_modelos_leve_primeiro(modelos)
    texto_resp, modelo_usado = broker.gerar_json(
        conteudo_rss,
        _PROMPT_SISTEMA_RESULTADOS_RSS,
        modelos=modelos_cand,
        temperature=0.0,
        timeout_override=timeout_seg,
        preferir_leve=True,
        abortar_em_429_total=True,
        rotulo_log="Busca de resultados RSS+Gemini",
    )
    itens = parsear_resposta_resultados_agenda_json(texto_resp)
    if itens:
        return itens, f"rss_gemini:{modelo_usado or modelos_cand[0]}"
    return [], ""


def consultar_resultados_agenda_web(
    lacunas,
    data_agenda,
    api_keys=None,
    modelos=None,
    timeout=None,
    client_factory=None,
    rss_fetcher=None,
    usar_google_search_nativo=None,
    retornar_meta=False,
    gerenciador_gemini=None,
    max_dias_rss=None,
):
    """Consulta placares das lacunas (Camada A gratuita: RSS + GerenciadorGemini JSON; GoogleSearch só via opt-in)."""
    def _retornar(itens, provedor=""):
        return (itens, provedor) if retornar_meta else itens

    if not lacunas:
        return _retornar([], "")
    chaves = list(api_keys if api_keys is not None else (config.GEMINI_API_KEYS or []))
    if gerenciador_gemini is None and not chaves:
        log_detalhe.info("[dim]  ℹ Resultados da agenda ignorados: nenhuma GEMINI_API_KEY configurada.[/dim]")
        return _retornar([], "")

    dt_ref = _coerce_data(data_agenda)
    timeout_seg = int(timeout or config.AGENDA_TIMEOUT_SEGUNDOS or 25)
    usar_gs = (
        bool(getattr(config, "USAR_GOOGLE_SEARCH_NATIVO", False))
        if usar_google_search_nativo is None
        else bool(usar_google_search_nativo)
    )

    if gerenciador_gemini is not None or client_factory is None or rss_fetcher is not None or not usar_gs:
        itens_rss, prov_rss = consultar_resultados_agenda_rss_e_gemini(
            lacunas,
            dt_ref,
            api_keys=chaves,
            modelos=modelos,
            timeout=timeout_seg,
            client_factory=client_factory,
            rss_fetcher=rss_fetcher,
            gerenciador_gemini=gerenciador_gemini,
            max_dias_rss=max_dias_rss,
        )
        if itens_rss:
            return _retornar(itens_rss, prov_rss)

    if not usar_gs:
        log_detalhe.info(
            "[dim]  ℹ Agenda RSS sem retorno útil; Google Search nativo desativado (USAR_GOOGLE_SEARCH_NATIVO=false).[/dim]"
        )
        return _retornar([], "")

    modelos_cand = _selecionar_modelos_grounding(modelos)
    broker = _obter_broker_gemini(gerenciador_gemini, chaves, modelos_cand, timeout_seg, client_factory)
    if broker is None:
        return _retornar([], "")

    linhas_jogos = []
    for idx, j in enumerate(lacunas, start=1):
        hr = f" ({j['horario']})" if j.get("horario") else ""
        linhas_jogos.append(f"{idx}. [{j.get('competicao', 'Outros')}]{hr}: {j['mandante']} x {j['visitante']}")

    conteudo_user = (
        f"Data dos jogos (horário de Brasília): {dt_ref:%d/%m/%Y} ({dt_ref:%Y-%m-%d})\n"
        f"Confrontos para verificar placar final:\n" + "\n".join(linhas_jogos)
    )
    texto_gs, modelo_gs = broker.gerar_json(
        conteudo_user,
        _PROMPT_SISTEMA_RESULTADOS,
        modelos=modelos_cand,
        temperature=0.0,
        timeout_override=timeout_seg,
        tools=[types.Tool(google_search=types.GoogleSearch())],
        preferir_leve=False,
        abortar_em_429_total=True,
        rotulo_log="Busca de resultados Google Search",
    )
    itens = parsear_resposta_resultados_agenda_json(texto_gs)
    if itens:
        return _retornar(itens, f"google_search:{modelo_gs or modelos_cand[0]}")
    return _retornar([], "")


def filtrar_resultados_confirmados(lacunas, brutos_web, max_complementares=None):
    """Aceita SOMENTE `encerrado` + `confianca == 'alta'` correspondentes às lacunas, respeitando o teto."""
    teto = int(
        config.AGENDA_MAX_RESULTADOS_COMPLEMENTARES
        if max_complementares is None
        else max_complementares
    )
    mapa_lacunas = {}
    for j in lacunas or []:
        ch = chave_confronto(j.get("mandante", ""), j.get("visitante", ""))
        if ch and ch not in mapa_lacunas:
            mapa_lacunas[ch] = j

    candidatos = []
    descartados = []
    vistos = set()

    for item in brutos_web or []:
        m = item.get("mandante", "")
        v = item.get("visitante", "")
        ch = chave_confronto(m, v)
        if not ch or ch not in mapa_lacunas:
            descartados.append(f"{m} x {v} (nao_solicitado)")
            continue
        if ch in vistos:
            continue
        orig = mapa_lacunas[ch]
        status = _norm(item.get("status", ""))
        conf = _norm(item.get("confianca", ""))
        placar_ok = validar_placar_confirmado(item.get("placar", ""))

        if status != "encerrado":
            descartados.append(f"{orig['mandante']} x {orig['visitante']} (status={status or 'vazio'})")
            continue
        if conf != "alta":
            descartados.append(f"{orig['mandante']} x {orig['visitante']} (confianca={conf or 'vazia'})")
            continue
        if not placar_ok:
            descartados.append(f"{orig['mandante']} x {orig['visitante']} (placar_invalido)")
            continue

        vistos.add(ch)
        candidatos.append({
            "competicao": orig.get("competicao", "Outros"),
            "mandante": orig["mandante"],
            "visitante": orig["visitante"],
            "placar": placar_ok,
        })

    ordenados = priorizar_jogos_agenda(candidatos)
    aceitos = ordenados[: max(0, teto)] if teto > 0 else []
    for extra in ordenados[len(aceitos):]:
        descartados.append(f"{extra['mandante']} x {extra['visitante']} (acima_limite)")
    return aceitos, descartados


def _formatar_linha_placar(item):
    p = item["placar"]
    m_suf = re.match(r"^(\d+\s*x\s*\d+)(\s*\([^)]+\))$", p)
    if m_suf:
        return f"{item['mandante']} {m_suf.group(1)} {item['visitante']}{m_suf.group(2)}"
    return f"{item['mandante']} {p} {item['visitante']}"


def _pontuacao_completude_jogo(mandante, visitante):
    return (len((mandante or "").strip()) + len((visitante or "").strip()), len((mandante or "").split()) + len((visitante or "").split()))


def consolidar_bloco_resultados_recentes(markdown_resultados):
    """Unifica subseções de competição por alias canônico e deduplica confrontos equivalentes mantendo nomes completos."""
    texto = str(markdown_resultados or "")
    if "## RESULTADOS RECENTES" not in texto:
        return texto

    linhas = texto.splitlines()
    saida = []
    i = 0
    total = len(linhas)

    while i < total:
        ln = linhas[i]
        if not ln.strip().startswith("## RESULTADOS RECENTES"):
            saida.append(ln)
            i += 1
            continue

        header_bloco = ln
        j = i + 1
        while j < total and not linhas[j].strip().startswith("## "):
            j += 1
        bloco_linhas = linhas[i + 1 : j]
        i = j

        # Separa eventual rodapé '---' ao fim do bloco
        tem_sep_final = False
        while bloco_linhas and not bloco_linhas[-1].strip():
            bloco_linhas.pop()
        if bloco_linhas and bloco_linhas[-1].strip() == "---":
            tem_sep_final = True
            bloco_linhas.pop()
            while bloco_linhas and not bloco_linhas[-1].strip():
                bloco_linhas.pop()

        preambulo = []
        ordem_grupos = []
        grupos = {}
        grupo_atual = None
        jogos_vistos = []

        for bl in bloco_linhas:
            st = bl.strip()
            if st.startswith("### "):
                comp_norm, comp_tit = normalizar_competicao_agenda(st[4:].strip())
                if comp_norm not in grupos:
                    grupos[comp_norm] = {"titulo": comp_tit, "linhas": []}
                    ordem_grupos.append(comp_norm)
                elif comp_tit and grupos[comp_norm]["titulo"] != comp_tit and comp_norm in {v[0] for v in _ALIASES_COMPETICAO.values()}:
                    grupos[comp_norm]["titulo"] = comp_tit
                grupo_atual = comp_norm
                continue

            if grupo_atual is None:
                if st:
                    preambulo.append(bl)
                continue

            if not st:
                continue

            m_pl = _RE_LINHA_PLACAR_ESPN.match(st)
            if m_pl:
                m_nome = m_pl.group(1).strip()
                p1, p2 = m_pl.group(2), m_pl.group(3)
                v_nome = m_pl.group(4).strip()
                linha_fmt = f"- {m_nome} {p1} x {p2} {v_nome}"
                pont = _pontuacao_completude_jogo(m_nome, v_nome)
                dup = next(
                    (
                        prev for prev in jogos_vistos
                        if confrontos_equivalentes(m_nome, v_nome, prev["mandante"], prev["visitante"])
                    ),
                    None,
                )
                if dup is not None:
                    if pont > dup["pontuacao"]:
                        grupos[dup["grupo"]]["linhas"][dup["idx"]] = linha_fmt
                        dup["mandante"] = m_nome
                        dup["visitante"] = v_nome
                        dup["pontuacao"] = pont
                    continue
                idx_inserido = len(grupos[grupo_atual]["linhas"])
                grupos[grupo_atual]["linhas"].append(linha_fmt)
                jogos_vistos.append({
                    "grupo": grupo_atual,
                    "idx": idx_inserido,
                    "mandante": m_nome,
                    "visitante": v_nome,
                    "pontuacao": pont,
                })
            else:
                grupos[grupo_atual]["linhas"].append(bl)

        reconstruido = [header_bloco]
        if preambulo:
            reconstruido.append("")
            reconstruido.extend(preambulo)
        for comp_norm in ordem_grupos:
            grp = grupos[comp_norm]
            if not grp["linhas"]:
                continue
            reconstruido.append("")
            reconstruido.append(f"### {grp['titulo']}")
            reconstruido.append("")
            reconstruido.extend(grp["linhas"])
        if tem_sep_final:
            reconstruido.append("")
            reconstruido.append("---")
        saida.extend(reconstruido)

    res = re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip()
    return (res + "\n") if texto.endswith("\n") else res


def mesclar_resultados_no_bloco_espn(resultados_espn_md, resultados_complementares, data_agenda):
    """Mescla placares confirmados da agenda anterior no bloco de resultados agrupado por competição."""
    base_inicial = consolidar_bloco_resultados_recentes(resultados_espn_md or "")
    if not resultados_complementares:
        return base_inicial

    dt_ref = _coerce_data(data_agenda)
    pares_espn = extrair_pares_espn(base_inicial)
    chaves_espn = {ch for m, v in pares_espn if (ch := chave_confronto(m, v))}

    por_comp = {}
    ordem_comps = []
    for item in resultados_complementares:
        mi, vi = item["mandante"], item["visitante"]
        ch = chave_confronto(mi, vi)
        if not ch or ch in chaves_espn:
            continue
        pont_item = _pontuacao_completude_jogo(mi, vi)
        equiv_espn = [
            (me, ve) for me, ve in pares_espn
            if confrontos_equivalentes(mi, vi, me, ve)
        ]
        if equiv_espn and all(pont_item <= _pontuacao_completude_jogo(me, ve) for me, ve in equiv_espn):
            continue
        comp_norm, comp_tit = normalizar_competicao_agenda(item.get("competicao") or "Outros")
        if comp_norm not in por_comp:
            por_comp[comp_norm] = {"titulo": comp_tit, "linhas": []}
            ordem_comps.append(comp_norm)
        por_comp[comp_norm]["linhas"].append(f"- {_formatar_linha_placar(item)}")

    if not por_comp:
        return base_inicial

    base = base_inicial.strip()
    if "## RESULTADOS RECENTES" not in base:
        linhas = [f"## RESULTADOS RECENTES ({dt_ref:%d/%m/%Y})"]
        for c_norm in sorted(ordem_comps, key=lambda cn: prioridade_competicao(por_comp[cn]["titulo"])):
            linhas.append(f"\n### {por_comp[c_norm]['titulo']}")
            linhas.extend(por_comp[c_norm]["linhas"])
        return consolidar_bloco_resultados_recentes("\n".join(linhas) + "\n")

    # Mescla no bloco ## RESULTADOS RECENTES correspondente à data (ou no último bloco existente)
    linhas_base = base.splitlines()
    alvo_header_idx = None
    data_alvo_str = f"({dt_ref:%d/%m/%Y})"
    for idx, ln in enumerate(linhas_base):
        if ln.strip().startswith("## RESULTADOS RECENTES"):
            if data_alvo_str in ln or alvo_header_idx is None:
                alvo_header_idx = idx
                if data_alvo_str in ln:
                    break

    fim_bloco = len(linhas_base)
    for idx in range(alvo_header_idx + 1, len(linhas_base)):
        if linhas_base[idx].strip().startswith("## "):
            fim_bloco = idx
            break

    antes_bloco = linhas_base[:alvo_header_idx]
    bloco = linhas_base[alvo_header_idx:fim_bloco]
    depois_bloco = linhas_base[fim_bloco:]

    # Mapeia subseções ### existentes dentro do bloco selecionado usando chave canônica
    subs_existentes = {}
    bloco_com_injecao = []
    for ln in bloco:
        st = ln.strip()
        if st.startswith("### "):
            sub_norm, _ = normalizar_competicao_agenda(st[4:])
            subs_existentes.setdefault(sub_norm, len(bloco_com_injecao))
        bloco_com_injecao.append(ln)

    # Insere jogos em subseções existentes e guarda os novos
    novos_grupos = []
    insercoes_por_idx = {}
    for c_norm in ordem_comps:
        grupo = por_comp[c_norm]
        if c_norm in subs_existentes:
            pos_sub = subs_existentes[c_norm]
            fim_sub = len(bloco_com_injecao)
            for j in range(pos_sub + 1, len(bloco_com_injecao)):
                if bloco_com_injecao[j].strip().startswith(("### ", "## ")):
                    fim_sub = j
                    break
            while fim_sub > pos_sub + 1 and not bloco_com_injecao[fim_sub - 1].strip():
                fim_sub -= 1
            insercoes_por_idx.setdefault(fim_sub, []).extend(grupo["linhas"])
        else:
            novos_grupos.append(grupo)

    if insercoes_por_idx:
        reconstruido = []
        for idx, ln in enumerate(bloco_com_injecao):
            if idx in insercoes_por_idx:
                reconstruido.extend(insercoes_por_idx[idx])
            reconstruido.append(ln)
        if len(bloco_com_injecao) in insercoes_por_idx:
            reconstruido.extend(insercoes_por_idx[len(bloco_com_injecao)])
        bloco_com_injecao = reconstruido

    if novos_grupos:
        while bloco_com_injecao and not bloco_com_injecao[-1].strip():
            bloco_com_injecao.pop()
        for grupo in sorted(novos_grupos, key=lambda g: prioridade_competicao(g["titulo"])):
            bloco_com_injecao.append("")
            bloco_com_injecao.append(f"### {grupo['titulo']}")
            bloco_com_injecao.extend(grupo["linhas"])

    resultado_linhas = [*antes_bloco, *bloco_com_injecao, *depois_bloco]
    return consolidar_bloco_resultados_recentes("\n".join(resultado_linhas).rstrip() + "\n")


def resolver_resultados_agenda_anterior_detalhado(
    resultados_espn_md,
    data_atual=None,
    caminho_agenda=None,
    consultor=None,
    max_dias_atras=None,
    max_complementares=None,
    timeout=None,
    espn_multiesporte_fetcher=None,
    rss_fetcher=None,
    gerenciador_gemini=None,
):
    """Resolve placares da agenda da edição anterior (ESPN + ESPN multi-esporte + RSS/Gemini JSON), fail-open."""
    info = {
        "acionado": False,
        "motivo_skip": "",
        "provedor_usado": "",
        "data_agenda": "",
        "cobertos_espn": 0,
        "cobertos_espn_multiesporte": 0,
        "lacunas": 0,
        "injetados": [],
        "descartados": [],
    }
    try:
        data_ref = _coerce_data(data_atual) if data_atual is not None else datetime.date.today()
        dt_agenda, jogos = carregar_agenda_anterior(
            data_atual=data_ref,
            caminho=caminho_agenda,
            max_dias_atras=max_dias_atras,
        )
        if not dt_agenda or not jogos:
            info["motivo_skip"] = "sem_agenda_anterior"
            return resultados_espn_md, info

        info["data_agenda"] = dt_agenda.isoformat()
        cobertos, lacunas = cruzar_agenda_com_espn(jogos, resultados_espn_md)
        info["cobertos_espn"] = len(cobertos)
        info["lacunas"] = len(lacunas)

        if not lacunas:
            info["motivo_skip"] = "todos_cobertos_espn"
            log_detalhe.info(
                f"[dim]  ℹ Agenda de {dt_agenda:%d/%m}: {len(cobertos)} jogo(s) já coberto(s) pela ESPN (0 buscas extras).[/dim]"
            )
            return resultados_espn_md, info

        if resultados_agenda_desativado():
            info["motivo_skip"] = "kill_switch_env"
            return resultados_espn_md, info

        teto = int(
            config.AGENDA_MAX_RESULTADOS_COMPLEMENTARES
            if max_complementares is None
            else max_complementares
        )
        lacunas_priorizadas = priorizar_jogos_agenda(lacunas)[: max(teto + 4, 12)]
        info["acionado"] = True

        brutos = []
        provedores = []
        if consultor is not None:
            brutos = consultor(lacunas_priorizadas, data_agenda=dt_agenda, timeout=timeout) or []
            provedores.append("consultor_custom")
        else:
            timeout_espn = min(10, int(timeout or config.AGENDA_TIMEOUT_SEGUNDOS or 10))
            achados_espn, lacunas_restantes = buscar_resultados_espn_multiesporte(
                lacunas_priorizadas,
                dt_agenda,
                fetcher=espn_multiesporte_fetcher,
                timeout=timeout_espn,
            )
            if achados_espn:
                brutos.extend(achados_espn)
                info["cobertos_espn_multiesporte"] = len(achados_espn)
                provedores.append("espn_multiesporte")
            if lacunas_restantes:
                brutos_web, prov_web = consultar_resultados_agenda_web(
                    lacunas_restantes,
                    data_agenda=dt_agenda,
                    timeout=timeout,
                    rss_fetcher=rss_fetcher,
                    retornar_meta=True,
                    gerenciador_gemini=gerenciador_gemini,
                )
                if brutos_web:
                    brutos.extend(brutos_web)
                if prov_web:
                    provedores.append(prov_web)

        info["provedor_usado"] = "+".join(provedores) if provedores else "nenhum"
        confirmados, descartados = filtrar_resultados_confirmados(
            lacunas_priorizadas,
            brutos,
            max_complementares=teto,
        )
        info["descartados"] = descartados
        info["injetados"] = [f"{item['competicao']}: {_formatar_linha_placar(item)}" for item in confirmados]

        if descartados:
            log_detalhe.info(
                f"[dim]  ℹ Agenda {dt_agenda:%d/%m} descartados ({len(descartados)}): "
                f"{escape('; '.join(descartados[:5]))}[/dim]"
            )
        if not confirmados:
            return resultados_espn_md, info

        mesclado = mesclar_resultados_no_bloco_espn(resultados_espn_md, confirmados, dt_agenda)
        log_detalhe.info(
            f"[cyan]🏁 Agenda {dt_agenda:%d/%m}: {len(confirmados)} placar(es) complementar(es) "
            f"mesclado(s) ({len(cobertos)} já na ESPN)[/cyan]"
        )
        return mesclado, info
    except Exception as exc:
        logger.warning(
            f"[yellow]⚠ Erro ao resolver resultados da agenda anterior (fail-open): {escape(str(exc))}[/yellow]"
        )
        info["motivo_skip"] = f"erro_fail_open: {exc}"
        return resultados_espn_md, info
