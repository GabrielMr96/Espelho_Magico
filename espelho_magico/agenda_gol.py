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
from pathlib import Path

from google import genai
from google.genai import types

from . import config
from .grounding import _selecionar_modelos_grounding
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


def extrair_confrontos_espn(resultados_espn_md):
    """Extrai pares canônicos de confronto já cobertos pelo Markdown retornado da ESPN."""
    cobertos = set()
    if not resultados_espn_md:
        return cobertos
    for linha in str(resultados_espn_md).splitlines():
        m = _RE_LINHA_PLACAR_ESPN.match(linha)
        if not m:
            continue
        ch = chave_confronto(m.group(1), m.group(4))
        if ch:
            cobertos.add(ch)
    return cobertos


def cruzar_agenda_com_espn(jogos_agenda, resultados_espn_md):
    """Divide `jogos_agenda` em `(cobertos_espn, lacunas)` sem duplicar confrontos."""
    chaves_espn = extrair_confrontos_espn(resultados_espn_md)
    cobertos = []
    lacunas = []
    for jogo in jogos_agenda or []:
        ch = chave_confronto(jogo.get("mandante", ""), jogo.get("visitante", ""))
        if ch and ch in chaves_espn:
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


def consultar_resultados_agenda_web(
    lacunas,
    data_agenda,
    api_keys=None,
    modelos=None,
    timeout=None,
    client_factory=None,
):
    """Consulta em lote via Google Search (`google-genai`) os placares das lacunas da agenda."""
    if not lacunas:
        return []
    chaves = list(api_keys if api_keys is not None else (config.GEMINI_API_KEYS or []))
    if not chaves:
        log_detalhe.info("[dim]  ℹ Resultados da agenda ignorados: nenhuma GEMINI_API_KEY configurada.[/dim]")
        return []

    dt_ref = _coerce_data(data_agenda)
    timeout_seg = int(timeout or config.AGENDA_TIMEOUT_SEGUNDOS or 25)
    modelos_cand = _selecionar_modelos_grounding(modelos)
    if client_factory is None:
        http_opts = types.HttpOptions(timeout=timeout_seg * 1000)
        client_factory = lambda k: genai.Client(api_key=k, http_options=http_opts)  # noqa: E731

    linhas_jogos = []
    for idx, j in enumerate(lacunas, start=1):
        hr = f" ({j['horario']})" if j.get("horario") else ""
        linhas_jogos.append(f"{idx}. [{j.get('competicao', 'Outros')}]{hr}: {j['mandante']} x {j['visitante']}")

    conteudo_user = (
        f"Data dos jogos (horário de Brasília): {dt_ref:%d/%m/%Y} ({dt_ref:%Y-%m-%d})\n"
        f"Confrontos para verificar placar final:\n" + "\n".join(linhas_jogos)
    )
    cfg_call = types.GenerateContentConfig(
        system_instruction=_PROMPT_SISTEMA_RESULTADOS,
        tools=[types.Tool(google_search=types.GoogleSearch())],
        temperature=0.0,
    )

    for modelo in modelos_cand:
        for chave in chaves:
            try:
                cliente = client_factory(chave)
                resp = cliente.models.generate_content(
                    model=modelo,
                    contents=[conteudo_user],
                    config=cfg_call,
                )
                itens = parsear_resposta_resultados_agenda_json(getattr(resp, "text", ""))
                if itens:
                    return itens
            except Exception as exc:
                log_detalhe.warning(
                    f"[yellow]  ⚠ Busca de resultados da agenda ({escape(modelo)}) falhou: {escape(str(exc)[:120])}[/yellow]"
                )
                continue
    return []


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


def mesclar_resultados_no_bloco_espn(resultados_espn_md, resultados_complementares, data_agenda):
    """Mescla placares confirmados da agenda anterior no bloco de resultados agrupado por competição."""
    if not resultados_complementares:
        return resultados_espn_md or ""

    dt_ref = _coerce_data(data_agenda)
    chaves_espn = extrair_confrontos_espn(resultados_espn_md)

    por_comp = {}
    ordem_comps = []
    for item in resultados_complementares:
        ch = chave_confronto(item["mandante"], item["visitante"])
        if not ch or ch in chaves_espn:
            continue
        comp = item.get("competicao") or "Outros"
        comp_norm = _norm(comp)
        if comp_norm not in por_comp:
            por_comp[comp_norm] = {"titulo": comp, "linhas": []}
            ordem_comps.append(comp_norm)
        por_comp[comp_norm]["linhas"].append(f"- {_formatar_linha_placar(item)}")

    if not por_comp:
        return resultados_espn_md or ""

    base = (resultados_espn_md or "").strip()
    if "## RESULTADOS RECENTES" not in base:
        linhas = [f"## RESULTADOS RECENTES ({dt_ref:%d/%m/%Y})"]
        for c_norm in sorted(ordem_comps, key=lambda cn: prioridade_competicao(por_comp[cn]["titulo"])):
            linhas.append(f"\n### {por_comp[c_norm]['titulo']}")
            linhas.extend(por_comp[c_norm]["linhas"])
        return "\n".join(linhas) + "\n"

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

    # Mapeia subseções ### existentes dentro do bloco selecionado
    subs_existentes = {}
    sub_atual_norm = None
    bloco_com_injecao = []
    for idx, ln in enumerate(bloco):
        st = ln.strip()
        if st.startswith("### "):
            sub_atual_norm = _norm(st[4:])
            subs_existentes[sub_atual_norm] = len(bloco_com_injecao)
        bloco_com_injecao.append(ln)

    # Insere jogos em subseções existentes de trás pra frente e guarda os novos
    novos_grupos = []
    insercoes_por_idx = {}
    for c_norm in ordem_comps:
        grupo = por_comp[c_norm]
        if c_norm in subs_existentes:
            pos_sub = subs_existentes[c_norm]
            # Acha o fim da subseção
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
    return "\n".join(resultado_linhas).rstrip() + "\n"


def resolver_resultados_agenda_anterior_detalhado(
    resultados_espn_md,
    data_atual=None,
    caminho_agenda=None,
    consultor=None,
    max_dias_atras=None,
    max_complementares=None,
    timeout=None,
):
    """Resolve placares da agenda da edição anterior em 2 camadas (ESPN + busca web), fail-open."""
    info = {
        "acionado": False,
        "motivo_skip": "",
        "data_agenda": "",
        "cobertos_espn": 0,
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

        if consultor is not None:
            brutos = consultor(lacunas_priorizadas, data_agenda=dt_agenda, timeout=timeout)
        else:
            brutos = consultar_resultados_agenda_web(
                lacunas_priorizadas,
                data_agenda=dt_agenda,
                timeout=timeout,
            )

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
