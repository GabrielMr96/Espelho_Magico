"""Renderizador modular e validação estrita de prompts por programa."""
import copy
import datetime
import hashlib
import json
import random
import re
import threading
import unicodedata
from itertools import product
from pathlib import Path

from . import config
from .log import escape, log_detalhe, logger

_RE_CHAVE_TEMPLATE = re.compile(r"\{([A-Za-z0-9_]+)\}")
_RE_RESIDUO_CHAVE = re.compile(r"\{[^{}]*\}")
_RE_BLOCO_CODE_MD = re.compile(r"```(?:text|markdown|md)?\s*\r?\n(.*?)\r?\n```", re.S | re.I)
_RE_PLACEHOLDERS_VINHETA = re.compile(
    r"\[(?:n[º°o]|n[úu]mero|number|#|edition|dia\s+da\s+semana|day\s+of\s+the\s+week|weekday|day|data|date)\]",
    re.I,
)
_DIAS_SEMANA_PT = (
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
)
_MESES_PT = (
    "",
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)
_DIAS_SEMANA_EN = (
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
)
_MESES_EN = (
    "",
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def _coagir_data_vinheta(data_ref):
    """Converte date, datetime, ISO YYYY-MM-DD ou texto PT/EN em `datetime.date`."""
    if isinstance(data_ref, datetime.datetime):
        return data_ref.date()
    if isinstance(data_ref, datetime.date):
        return data_ref
    if not data_ref:
        return None
    bruto = str(data_ref).strip()
    m_iso = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", bruto)
    if m_iso:
        try:
            return datetime.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            pass
    try:
        from .consolidacao import extrair_data_de_texto

        d_ext = extrair_data_de_texto(bruto)
        if d_ext:
            return d_ext
    except Exception:
        pass
    return None


def encontrar_placeholders_vinheta(texto):
    """Lista placeholders de vinheta ainda literais (`[nº]`, `[dia da semana]`, `[data]`, `[weekday]`, `[date]`...)."""
    if not texto:
        return []
    vistos = []
    for m in _RE_PLACEHOLDERS_VINHETA.finditer(str(texto)):
        tok = m.group(0)
        if tok not in vistos:
            vistos.append(tok)
    return vistos


def injetar_vinheta_real(texto, numero_edicao=None, data_ref=None, idioma="pt"):
    """Substitui placeholders de vinheta pelos metadados reais da edição para impedir alucinação no NotebookLM."""
    if not texto:
        return texto
    try:
        resultado = str(texto)
        eh_en = str(idioma or "pt").strip().lower().startswith("en")
        if numero_edicao is not None and str(numero_edicao).strip():
            num_txt = str(numero_edicao).strip().lstrip("#")
            if eh_en:
                resultado = re.sub(r"\[(?:n[º°o]|number|#|edition)\]", num_txt, resultado, flags=re.I)
            else:
                resultado = re.sub(r"\[(?:n[º°o]|n[úu]mero)\]", num_txt, resultado, flags=re.I)

        dt = _coagir_data_vinheta(data_ref)
        if dt is not None:
            if eh_en:
                dia_txt = _DIAS_SEMANA_EN[dt.weekday()]
                data_txt = f"{_MESES_EN[dt.month]} {dt.day}, {dt.year}"
                resultado = re.sub(r"\[(?:day\s+of\s+the\s+week|weekday|day)\]", dia_txt, resultado, flags=re.I)
                resultado = re.sub(r"\[date\]", data_txt, resultado, flags=re.I)
            else:
                dia_txt = _DIAS_SEMANA_PT[dt.weekday()]
                data_txt = f"{dt.day} de {_MESES_PT[dt.month]} de {dt.year}"
                resultado = re.sub(r"\[dia\s+da\s+semana\]", dia_txt, resultado, flags=re.I)
                resultado = re.sub(r"\[data\]", data_txt, resultado, flags=re.I)
        return resultado
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Falha ao injetar vinheta real no prompt (fail-open): {escape(str(exc))}[/yellow]")
        return texto

CHAVES_DINAMICAS = (
    "DINAMICA_ABERTURA",
    "ATRITO_DINAMICA",
    "DINAMICA_CONDUCAO",
    "ASSINATURA",
    "DINAMICA_SAIDEIRA",
    "DINAMICA_FECHO",
)
_SLOTS_DINAMICAS = (
    ("abertura", "DINAMICA_ABERTURA"),
    ("atrito", "ATRITO_DINAMICA"),
    ("conducao", "DINAMICA_CONDUCAO"),
    ("assinatura", "ASSINATURA"),
    ("saideira", "DINAMICA_SAIDEIRA"),
    ("fecho", "DINAMICA_FECHO"),
)
_RE_SECAO_QUIZ_MD = re.compile(
    r"^#{2,3}\s*(?:Quiz|Quizzes|Trivia|Desafio|Pergunta\s+do\s+Dia)\b",
    re.I | re.M,
)
_LINHA_QUIZ_PT = (
    '- Quiz: só com pergunta e gabarito na edição (nunca da memória); sem A/B/C/D, 1/2/3/4, '
    'ordinais, "em texto puro" ou "o que a produção separou" — chutem e revelem.'
)
_LINHA_QUIZ_EN = (
    '- Quizzes: ONLY if both question and official answer appear in today\'s briefing (never invent from memory); '
    'without A/B/C/D, 1/2/3/4, or ordinals; never say "pure text" or "what production picked" — guess, then reveal.'
)


_RE_GABARITO_QUIZ_MD = re.compile(
    r"^\s*(?:\*\*Resposta:\*\*|Resposta:|\*\*Gabarito:\*\*|Gabarito:|\*\*Answer:\*\*|Answer:)\s+\S+",
    re.I | re.M,
)

_GATILHOS_LUTO_PT_PADRAO = (
    "óbito", "óbitos", "obito", "obitos", "morte", "mortes", "morreu", "morreram",
    "faleceu", "faleceram", "homicídio", "homicídios", "homicidio", "homicidios",
    "tragédia", "tragédias", "tragedia", "tragedias", "vítima fatal", "vítimas fatais",
    "vitima fatal", "vitimas fatais", "acidente fatal", "chacina",
)
_GATILHOS_LUTO_EN_PADRAO = (
    "death", "deaths", "died", "fatality", "fatalities", "homicide", "homicides",
    "tragedy", "tragedies", "fatal crash", "fatal accident", "fatal victims",
)


# Mascara apenas estatísticas populacionais/epidemiológicas e expressões fixas sem óbito concreto,
# para não suprimir aberturas ou estreias de temporada em edições sem luto real.
_RE_EXCECOES_LUTO_ESTATISTICA_PT = (
    re.compile(
        r"\b(?:\d+(?:[.,]\d+)?\s*(?:mil|milh[õo]es|bilh[õo]es)?\s+(?:de\s+)?)?"
        r"(?:mortes?|óbitos?|obitos?)\s+"
        r"(?:anuais|por\s+ano|ao\s+ano|mensais|por\s+m[êe]s|por\s+d[ée]cada|evit[áa]veis|prematuras?|estimad[oa]s?|projetad[oa]s?)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:taxas?|[íi]ndices?|riscos?|proje[çc][ãa]o|proje[çc][õo]es|estimativas?|m[ée]dias?|redu[çc][ãa]o|queda|preven[çc][ãa]o)"
        r"\s+de\s+(?:mortalidade|mortes?|óbitos?|obitos?|homic[íi]dios?)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:evitar|evitando|prevenir|prevenindo|reduzir|reduzindo|diminuir|poupar)\s+"
        r"(?:at[ée]\s+|cerca\s+de\s+|mais\s+de\s+)?"
        r"(?:\d+(?:[.,]\d+)?\s*(?:mil|milh[õo]es|bilh[õo]es)?\s+(?:de\s+)?)?"
        r"(?:mortes?|óbitos?|obitos?)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:pena\s+de\s+morte|corredor\s+da\s+morte|amea[çc]as?\s+de\s+morte|certid[ãa]o\s+de\s+[óo]bito|morte\s+s[úu]bita)\b",
        re.I,
    ),
)
_RE_EXCECOES_LUTO_ESTATISTICA_EN = (
    re.compile(
        r"\b(?:\d+(?:[.,]\d+)?\s*(?:thousand|million|billion)?\s+)?"
        r"(?:annual|preventable|premature|projected|estimated)\s+(?:deaths?|fatalities)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:\d+(?:[.,]\d+)?\s*(?:thousand|million|billion)?\s+)?"
        r"(?:deaths?|fatalities)\s+(?:annually|per\s+year|a\s+year|each\s+year|per\s+decade)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:death|mortality|fatality|homicide)\s+(?:rates?|projections?|estimates?|risks?)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:prevent|preventing|avoid|avoiding|reduce|reducing|curb|curbing)\s+"
        r"(?:up\s+to\s+|around\s+|nearly\s+|more\s+than\s+)?"
        r"(?:\d+(?:[.,]\d+)?\s*(?:thousand|million|billion)?\s+)?"
        r"(?:deaths?|fatalities)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:death\s+penalty|death\s+row|death\s+threats?|sudden[- ]death)\b",
        re.I,
    ),
)


def markdown_contem_luto(md_texto, idioma="pt", dados_dinamicas=None):
    """Detecta sinais explícitos de óbito/morte real ou tragédia no `.md` para bloquear aberturas sarcásticas."""
    if not md_texto or not str(md_texto).strip():
        return False
    try:
        eh_en = str(idioma or "pt").strip().lower().startswith("en")
        dados = dados_dinamicas if isinstance(dados_dinamicas, dict) else carregar_dinamicas()
        chave_gat = "gatilhos_luto_abertura_en" if eh_en else "gatilhos_luto_abertura_pt"
        padrao_gat = _GATILHOS_LUTO_EN_PADRAO if eh_en else _GATILHOS_LUTO_PT_PADRAO
        lista_gat = [
            str(g).strip()
            for g in (dados.get(chave_gat) or padrao_gat)
            if str(g).strip()
        ]
        if not lista_gat:
            return False
        texto_eval = str(md_texto)
        padroes_exc = _RE_EXCECOES_LUTO_ESTATISTICA_EN if eh_en else _RE_EXCECOES_LUTO_ESTATISTICA_PT
        for rx_exc in padroes_exc:
            texto_eval = rx_exc.sub(" ", texto_eval)
        chave_exc_cfg = "padroes_excecao_luto_estatistica_en" if eh_en else "padroes_excecao_luto_estatistica_pt"
        for pat_extra in (dados.get(chave_exc_cfg) or ()):
            if str(pat_extra).strip():
                texto_eval = re.sub(str(pat_extra), " ", texto_eval, flags=re.I)
        alt = "|".join(re.escape(g) for g in sorted(set(lista_gat), key=len, reverse=True))
        rx = re.compile(rf"(?<![A-Za-zÀ-ÿ0-9])(?:{alt})(?![A-Za-zÀ-ÿ0-9])", re.I)
        return bool(rx.search(texto_eval))
    except Exception:
        return False


def markdown_contem_quiz(md_texto):
    """Detecta quiz por título explícito OU estrutura (gabarito real precedido por pergunta/opções)."""
    if not md_texto or not str(md_texto).strip():
        return False
    try:
        from . import config as _cfg_pr

        texto = str(md_texto)
        pats_ausente = getattr(_cfg_pr, "CONSOLIDACAO_PADROES_GABARITO_AUSENTE_QUIZ", None) or (
            r"gabarito\s+(?:oficial\s+)?n[ãa]o\s+foi\s+(?:fornecido|informado|divulgado)",
            r"resposta\s+(?:oficial\s+)?n[ãa]o\s+foi\s+(?:fornecida|informada|divulgada)",
            r"nesta\s+parte\s+da\s+edi[çc][ãa]o",
        )
        rxs_ausente = [re.compile(p, re.I) for p in pats_ausente if str(p).strip()]
        if any(rx.search(texto) for rx in rxs_ausente):
            # Ignora avisos de ausência de gabarito ao ativar o prompt de quiz.
            texto = "\n".join(
                ln for ln in texto.splitlines()
                if not any(rx.search(ln) for rx in rxs_ausente)
            )
            if not _RE_GABARITO_QUIZ_MD.search(texto):
                return False
        if _RE_SECAO_QUIZ_MD.search(texto):
            return True
        if not _RE_GABARITO_QUIZ_MD.search(texto):
            return False
        # Divide em blocos `##`/`###` para exigir pergunta ou lista curta antes do gabarito na mesma seção.
        blocos = re.split(r"(?m)^#{2,3}\s+", texto)
        for bloco in blocos:
            m_gab = _RE_GABARITO_QUIZ_MD.search(bloco)
            if not m_gab:
                continue
            antes = bloco[:m_gab.start()]
            tem_pergunta = "?" in antes
            n_bullets = len(re.findall(r"(?m)^\s*[-*•]\s+\S+", antes))
            if tem_pergunta or (2 <= n_bullets <= 6):
                return True
        return False
    except Exception:
        return False


def _injetar_bloco_quiz_condicional(prompt_texto, idioma="pt", md_texto="", incluir_quiz=None):
    """Injeta instrução de Quiz somente quando a edição real tiver bloco de quiz (evita quiz fantasma)."""
    deve_incluir = bool(incluir_quiz) if incluir_quiz is not None else markdown_contem_quiz(md_texto)
    if not deve_incluir or not prompt_texto:
        return prompt_texto
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    linha_quiz = _LINHA_QUIZ_EN if eh_en else _LINHA_QUIZ_PT
    if linha_quiz in prompt_texto:
        return prompt_texto
    ancora_rx = re.compile(
        r"^(-\s+(?:Quick bit|Quadro curto)\b[^\n]*)$",
        re.I | re.M,
    )
    if ancora_rx.search(prompt_texto):
        return ancora_rx.sub(r"\1\n" + linha_quiz, prompt_texto, count=1)
    return prompt_texto.rstrip() + "\n" + linha_quiz


_RE_SECAO_ESTRUTURAL_SINAL = re.compile(
    r"^(?:resultados(?:\s+recentes)?|agenda(?:\s+(?:do\s+dia|esportiva|econ[ôo]mica))?|"
    r"fechamento\s+de\s+mercado|market\s+close|markets|giro\s+(?:r[áa]pido|de\s+not[íi]cias)|quick\s+picks)\b",
    re.I,
)
_RE_SECAO_GIRO_SINAL = re.compile(r"^(?:giro\s+(?:r[áa]pido|de\s+not[íi]cias)|quick\s+picks)\b", re.I)
_RE_SINAL_RETROSPECTIVA = re.compile(
    r"\b(?:retrospectiva|balan[çc]o\s+de\s+20\d{2}|melhores\s+d[eo]\s+ano|resumo\s+do\s+ano|"
    r"fim\s+de\s+ano|year\s+in\s+review|a\s+year\s+in|wrapped|best\s+of\s+20\d{2}|year-end)\b",
    re.I,
)
_RE_SINAL_ESCANDALO = re.compile(
    r"\b(?:multa|multad[oa]s?|processo|processad[oa]s?|fraude|investiga[çc][ãa]o|investigad[oa]s?|"
    r"esc[âa]ndalo|vazamento|corrup[çc][ãa]o|indiciad[oa]s?|nota\s+oficial|desculpa|recuo|recuou|"
    r"lawsuit|sued|fine|fined|probe|fraud|scandal|breach|leak|apolog\w*|backtrack\w*)\b",
    re.I,
)
_RE_SINAL_LANCAMENTO = re.compile(
    r"\b(?:lan[çc]amento|lan[çc]a|lan[çc]ou|estreia|estreou|trailer|anuncia|anunciou|revela|revelou|"
    r"novo\s+modelo|nova\s+vers[ãa]o|pre[çc]o|launch(?:es|ed)?|premiere[sd]?|unveil(?:s|ed)?|"
    r"announce[sd]?|release[sd]?|pricing)\b",
    re.I,
)
_RE_SINAL_VALOR_NUMERICO = re.compile(
    r"(?:(?:R|US|CA)\$|\d+[.,]?\d*\s*%|\b(?:bilh|trilh)(?:ão|ões)\b|\b(?:billion|trillion)s?\b)",
    re.I,
)
_RE_SINAL_BOLSO = re.compile(
    r"\b(?:recorde|dispara|desaba|tombo|alta|queda|juros|d[óo]lar|infla[çc][ãa]o|tarifa|imposto|"
    r"d[ée]ficit|surges?|plunges?|record|tariffs?|inflation|rates|debt)\b",
    re.I,
)
_RE_PREFIXO_ROTULO_CONTEXTO = re.compile(r"^-\s*(?:clima|vibe)\s*:", re.I)


def _calcular_pascoa_gregoriana(ano):
    """Algoritmo gregoriano anônimo para calcular o domingo de Páscoa sem dependências externas."""
    a = ano % 19
    b = ano // 100
    c = ano % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    mes = (h + el - 7 * m + 114) // 31
    dia = ((h + el - 7 * m + 114) % 31) + 1
    return datetime.date(ano, mes, dia)


def _nth_weekday_of_month(ano, mes, weekday, n):
    """Retorna a n-ésima ocorrência (1-indexada) de `weekday` (0=seg..6=dom) em `ano`/`mes`."""
    primeiro = datetime.date(ano, mes, 1)
    desloc = (weekday - primeiro.weekday()) % 7
    return primeiro + datetime.timedelta(days=desloc + 7 * (n - 1))


def calcular_feriados_moveis(ano, perfil_idioma="pt_br"):
    """Calcula feriados móveis do ano para `pt_br` ou `en_ca` (isolamento total entre idiomas)."""
    try:
        ano_i = int(ano)
    except Exception:
        return {}
    if perfil_idioma == "en_ca":
        may24 = datetime.date(ano_i, 5, 24)
        victoria = may24 - datetime.timedelta(days=may24.weekday())
        labour = _nth_weekday_of_month(ano_i, 9, 0, 1)
        ca_thanks = _nth_weekday_of_month(ano_i, 10, 0, 2)
        us_thanks = _nth_weekday_of_month(ano_i, 11, 3, 4)
        black_fri = us_thanks + datetime.timedelta(days=1)
        return {
            victoria.isoformat(): "victoria_day",
            labour.isoformat(): "labour_day",
            ca_thanks.isoformat(): "canadian_thanksgiving",
            us_thanks.isoformat(): "us_thanksgiving",
            black_fri.isoformat(): "black_friday",
        }
    pascoa = _calcular_pascoa_gregoriana(ano_i)
    sex_4 = _nth_weekday_of_month(ano_i, 11, 4, 4)
    bf_us = _nth_weekday_of_month(ano_i, 11, 3, 4) + datetime.timedelta(days=1)
    mapa = {
        (pascoa - datetime.timedelta(days=48)).isoformat(): "carnaval",
        (pascoa - datetime.timedelta(days=47)).isoformat(): "carnaval",
        (pascoa - datetime.timedelta(days=2)).isoformat(): "sexta_santa",
        pascoa.isoformat(): "pascoa",
        sex_4.isoformat(): "black_friday",
    }
    # Cobre anos em que o mês de novembro inicia na sexta-feira e a Black Friday cai após a 4ª quinta.
    mapa.setdefault(bf_us.isoformat(), "black_friday")
    return mapa


def _expandir_template_contexto_dia(template_str, *, temporada=None, ano=None, edicao=None):
    """Expande tokens `[TEMP]`, `[ANO]` e `[ED]` na linha contextual e valida segurança/tamanho."""
    if not template_str:
        return ""
    linha = str(template_str).strip()
    if temporada is not None:
        linha = linha.replace("[TEMP]", str(int(temporada)))
    if ano is not None:
        linha = linha.replace("[ANO]", str(int(ano)))
    if edicao is not None:
        linha = linha.replace("[ED]", str(int(edicao)))
    return linha.strip()


def _validar_linha_contexto(linha, max_chars_linha=94):
    """Garante linha curta (`<= 94` chars, `<= 95` com `\\n`), sem rótulo vazável nem resíduos `[`/`{`."""
    if not linha or not linha.startswith("- "):
        return "deve iniciar com '- '"
    if _RE_PREFIXO_ROTULO_CONTEXTO.search(linha):
        return "contém rótulo vazável ('Clima:'/'Vibe:')"
    if any(ch in linha for ch in ("[", "]", "{", "}")):
        return "manteve placeholder/chave sem substituição"
    if len(linha) > int(max_chars_linha) or len("\n" + linha) > 95:
        return f"excedeu limite ({len(linha)} chars; máx. {int(max_chars_linha)} / 95 com \\n)"
    return ""


def resolver_contexto_dia_edicao(
    nome_programa,
    *,
    idioma="pt",
    data_ref=None,
    numero_edicao=None,
    temporada=None,
    md_texto="",
    dados_dinamicas=None,
    historico_prog=None,
):
    """Resolve no máximo 1 linha curta contextual (estreia, feriado, edição redonda ou dia da semana).

    Por quê: 0 tokens extras e zero risco de virar muleta em dias comuns; luto real veta 100% do contexto.
    """
    meta_vazio = {"tipo": None, "usou_clima_dia": False, "chave": ""}
    try:
        dados = dados_dinamicas if isinstance(dados_dinamicas, dict) else carregar_dinamicas()
        if markdown_contem_luto(md_texto, idioma=idioma, dados_dinamicas=dados):
            return "", {"tipo": "luto_suprimido", "usou_clima_dia": False, "chave": ""}
        if data_ref is None and numero_edicao is None and temporada is None:
            return "", meta_vazio

        cfg_cal = dados.get("contexto_calendario")
        if not isinstance(cfg_cal, dict):
            return "", meta_vazio

        eh_en = str(idioma or "pt").strip().lower().startswith("en")
        perfil = "en_ca" if eh_en else "pt_br"
        bloco_cal = cfg_cal.get(perfil)
        if not isinstance(bloco_cal, dict) or not bloco_cal:
            return "", meta_vazio

        max_chars = int(cfg_cal.get("max_chars_linha") or 94)
        prob_clima = float(cfg_cal.get("prob_clima_dia_semana", 0.30))
        cooldown_ep = max(0, int(cfg_cal.get("cooldown_clima_dia_episodios", 2)))
        multiplo_ed = max(10, int(cfg_cal.get("marcos_edicao_multiplo") or 50))

        dt = _coagir_data_vinheta(data_ref)
        ed_int = None
        if numero_edicao is not None and str(numero_edicao).strip():
            try:
                ed_int = int(str(numero_edicao).strip().lstrip("#"))
            except ValueError:
                ed_int = None

        temp_ef = None
        if temporada is not None and str(temporada).strip():
            try:
                temp_ef = int(temporada)
            except ValueError:
                temp_ef = None
        if temp_ef is None and dt is not None:
            try:
                regra_t = config.obter_regra_temporada_programa(nome_programa, dt)
                if regra_t.get("virou"):
                    temp_ef = int(regra_t["temporada_alvo"])
            except Exception:
                temp_ef = None

        min_temp_estreia = 2 if eh_en else 3
        eh_estreia = bool(ed_int == 1 and temp_ef is not None and temp_ef >= min_temp_estreia)
        ano_ef = dt.year if dt is not None else datetime.date.today().year

        tpl_escolhido = ""
        tipo_ctx = None
        chave_ctx = ""
        usou_clima_dia = False

        if eh_estreia:
            if dt is not None and (dt.month, dt.day) == (1, 1) and bloco_cal.get("estreia_temporada_ano_novo"):
                tpl_escolhido = str(bloco_cal["estreia_temporada_ano_novo"])
                tipo_ctx = "estreia_temporada_ano_novo"
                chave_ctx = f"t{temp_ef}_01-01"
            elif bloco_cal.get("estreia_temporada"):
                tpl_escolhido = str(bloco_cal["estreia_temporada"])
                tipo_ctx = "estreia_temporada"
                chave_ctx = f"t{temp_ef}_e1"

        if not tpl_escolhido and dt is not None:
            mm_dd = f"{dt.month:02d}-{dt.day:02d}"
            fixos = bloco_cal.get("fixos") or {}
            if mm_dd in fixos:
                tpl_escolhido = str(fixos[mm_dd])
                tipo_ctx = "feriado_fixo"
                chave_ctx = mm_dd
            else:
                moveis_ano = calcular_feriados_moveis(dt.year, perfil)
                nome_movel = moveis_ano.get(dt.isoformat())
                moveis_cfg = bloco_cal.get("moveis") or {}
                if nome_movel and nome_movel in moveis_cfg:
                    tpl_escolhido = str(moveis_cfg[nome_movel])
                    tipo_ctx = "feriado_movel"
                    chave_ctx = nome_movel

        if not tpl_escolhido and ed_int is not None and ed_int >= multiplo_ed and (ed_int % multiplo_ed == 0):
            if bloco_cal.get("edicao_redonda"):
                tpl_escolhido = str(bloco_cal["edicao_redonda"])
                tipo_ctx = "edicao_redonda"
                chave_ctx = str(ed_int)

        if not tpl_escolhido and dt is not None and dt.weekday() in (0, 4, 5):
            dia_key = {0: "seg", 4: "sex", 5: "sab"}[dt.weekday()]
            dias_cfg = bloco_cal.get("dias_semana") or {}
            if dia_key in dias_cfg:
                hist_p = historico_prog if isinstance(historico_prog, dict) else {}
                hist_clima = list(hist_p.get("historico_clima_dia") or [])
                dia_ant = str(hist_p.get("data_dia") or str(hist_p.get("atualizado_em") or "")[:10]).strip()
                # Re-renders no mesmo dia ignoram a própria marca de hoje para manter idempotência.
                hist_checar = hist_clima[:-1] if (dia_ant == dt.isoformat() and hist_clima) else hist_clima
                em_cooldown = cooldown_ep > 0 and any(bool(x) for x in hist_checar[-cooldown_ep:])
                if not em_cooldown:
                    chave_prog = _normalizar_chave_programa(nome_programa) or (nome_programa or "").strip().lower()
                    digest = hashlib.sha256(f"{chave_prog}:{dt.isoformat()}:clima_dia".encode("utf-8")).hexdigest()
                    u = int(digest[:8], 16) / 0xFFFFFFFF
                    if u < prob_clima:
                        tpl_escolhido = str(dias_cfg[dia_key])
                        tipo_ctx = "clima_dia_semana"
                        chave_ctx = dia_key
                        usou_clima_dia = True

        if not tpl_escolhido:
            return "", meta_vazio

        linha = _expandir_template_contexto_dia(
            tpl_escolhido,
            temporada=temp_ef if temp_ef is not None else min_temp_estreia,
            ano=ano_ef,
            edicao=ed_int if ed_int is not None else "",
        )
        erro_linha = _validar_linha_contexto(linha, max_chars_linha=max_chars)
        if erro_linha:
            logger.warning(
                f"[yellow]⚠ Linha contextual ignorada em '{escape(str(nome_programa))}' ({escape(erro_linha)}).[/yellow]"
            )
            return "", meta_vazio
        return linha, {"tipo": tipo_ctx, "usou_clima_dia": usou_clima_dia, "chave": chave_ctx}
    except Exception as exc:
        logger.debug(f"[Prompt] Contexto de dia ignorado (fail-open): {exc}")
        return "", meta_vazio


def _injetar_bloco_contexto_dia(prompt_texto, *, linha_contexto=""):
    """Anexa a linha contextual opcional logo abaixo da vinheta em `ABERTURA` / `COLD OPEN`."""
    if not linha_contexto or not prompt_texto or linha_contexto in prompt_texto:
        return prompt_texto
    ancora_ab = re.compile(r"^((?:ABERTURA|COLD OPEN)\b[^\n]*\r?\n-\s+[^\n]+)$", re.I | re.M)
    if ancora_ab.search(prompt_texto):
        return ancora_ab.sub(lambda m: f"{m.group(1)}\n{linha_contexto}", prompt_texto, count=1)
    return prompt_texto.rstrip() + "\n" + linha_contexto


def extrair_sinais_conteudo_md(md_texto, idioma="pt", mega_edicao=False):
    """Extrai sinais editoriais determinísticos (0 tokens) usando só títulos `##` e 1ª frase de cada matéria.

    Por quê: permite elevar suavemente o peso das dinâmicas mais coerentes com a pauta do dia
    sem quebrar variedade e ignorando blocos estruturais (Agenda, Resultados, Mercado).
    """
    vazio = {"sinais_ativos": [], "n_h2_editoriais": 0, "n_bullets_giro": 0, "bytes_utf8": 0}
    if not md_texto or not str(md_texto).strip():
        return vazio
    try:
        bruto = str(md_texto)
        bytes_utf8 = len(bruto.encode("utf-8"))
        secoes = []
        tit_atual = None
        linhas_atual = []
        for ln in bruto.splitlines():
            if ln.startswith("## "):
                if tit_atual is not None:
                    secoes.append((tit_atual, linhas_atual))
                tit_atual = ln[3:].strip()
                linhas_atual = []
            elif tit_atual is not None:
                linhas_atual.append(ln)
        if tit_atual is not None:
            secoes.append((tit_atual, linhas_atual))

        n_h2_ed = 0
        n_bullets_giro = 0
        amostras = []
        for tit, lns in secoes:
            if _RE_SECAO_GIRO_SINAL.search(tit):
                n_bullets_giro += sum(1 for ln in lns if re.match(r"^\s*[-*•]\s+", ln))
                continue
            if _RE_SECAO_ESTRUTURAL_SINAL.search(tit):
                continue
            n_h2_ed += 1
            lead = ""
            for ln in lns:
                st = ln.strip()
                if not st or st.startswith(("#", ">", "```", "---")):
                    continue
                limpo_ln = re.sub(r"^\s*[-*•]\s+", "", st)
                m_fr = re.match(r"^(.+?[.!?])(?:\s|$)", limpo_ln)
                lead = (m_fr.group(1) if m_fr else limpo_ln[:240]).strip()
                break
            amostras.append(f"{tit} {lead}".strip())

        texto_editorial = " \n ".join(amostras)
        capa_editorial = amostras[0] if amostras else ""

        hits_esc = len(_RE_SINAL_ESCANDALO.findall(texto_editorial))
        hits_esc_capa = len(_RE_SINAL_ESCANDALO.findall(capa_editorial))
        hits_lan = len(_RE_SINAL_LANCAMENTO.findall(texto_editorial))
        hits_lan_capa = len(_RE_SINAL_LANCAMENTO.findall(capa_editorial))

        flags = {
            "edicao_densa": bool(mega_edicao or n_h2_ed >= 7 or n_bullets_giro >= 10 or bytes_utf8 > 22528),
            # Edições minúsculas (< 3,5 KB) não devem receber boost de ritmo cadenciado para não esticar pauta curta.
            "edicao_enxuta": bool(
                not mega_edicao and 0 < n_h2_ed <= 3 and n_bullets_giro <= 4 and 3584 <= bytes_utf8 < 8192
            ),
            "retrospectiva": bool(_RE_SINAL_RETROSPECTIVA.search(texto_editorial)),
            "escandalo_ou_desculpa": bool(hits_esc >= 2 or hits_esc_capa >= 1),
            "lancamento_ou_estreia": bool(hits_lan >= 2 or hits_lan_capa >= 1),
            "choque_numerico_bolso": bool(
                capa_editorial
                and _RE_SINAL_VALOR_NUMERICO.search(capa_editorial)
                and _RE_SINAL_BOLSO.search(capa_editorial)
            ),
        }
        return {
            "sinais_ativos": [k for k, v in flags.items() if v],
            "n_h2_editoriais": n_h2_ed,
            "n_bullets_giro": n_bullets_giro,
            "bytes_utf8": bytes_utf8,
        }
    except Exception:
        return vazio


def validar_referencias_dinamicas(dados_din):
    """Valida integridade referencial dos pools PT/EN, travas de luto, pesos de conteúdo e linhas contextuais."""
    erros = []
    if not isinstance(dados_din, dict):
        return ["Estrutura raiz de dinâmicas deve ser um objeto JSON."]
    pt = dados_din.get("pt") if isinstance(dados_din.get("pt"), dict) else {}
    en = dados_din.get("en") if isinstance(dados_din.get("en"), dict) else {}

    # 1) Travas de luto (saideiras bloqueadas e fecho forçado obrigatórios em ambos os idiomas).
    for item_id in (dados_din.get("aberturas_bloqueadas_luto") or ()):
        if item_id not in (pt.get("abertura") or {}) and item_id not in (en.get("abertura") or {}):
            erros.append(f"aberturas_bloqueadas_luto: '{item_id}' inexistente em pt/en.abertura")
    for item_id in (dados_din.get("aberturas_preferidas_luto") or ()):
        if item_id not in (pt.get("abertura") or {}) and item_id not in (en.get("abertura") or {}):
            erros.append(f"aberturas_preferidas_luto: '{item_id}' inexistente em pt/en.abertura")
    for item_id in (dados_din.get("saideiras_bloqueadas_luto") or ()):
        for idi, bloco in (("pt", pt), ("en", en)):
            if bloco and item_id not in (bloco.get("saideira") or {}):
                erros.append(f"saideiras_bloqueadas_luto: '{item_id}' inexistente em {idi}.saideira")
    fecho_luto = str(dados_din.get("fecho_forcado_luto") or "").strip()
    if fecho_luto:
        for idi, bloco in (("pt", pt), ("en", en)):
            if bloco and fecho_luto not in (bloco.get("fecho") or {}):
                erros.append(f"fecho_forcado_luto: '{fecho_luto}' inexistente em {idi}.fecho")

    # 2) `programas_permitidos` (chaves `slot.item_id`).
    for chave_perm in (dados_din.get("programas_permitidos") or {}):
        if "." not in str(chave_perm):
            erros.append(f"programas_permitidos: chave inválida '{chave_perm}' (esperado 'slot.item_id')")
            continue
        slot_p, item_p = str(chave_perm).split(".", 1)
        if item_p not in (pt.get(slot_p) or {}) and item_p not in (en.get(slot_p) or {}):
            erros.append(f"programas_permitidos: '{chave_perm}' não existe em pt/en.{slot_p}")

    # 3) `pesos_conteudo_md`.
    cfg_pesos = dados_din.get("pesos_conteudo_md")
    if isinstance(cfg_pesos, dict):
        teto_peso = float(cfg_pesos.get("peso_maximo") or 2.5)
        for sinal_nome, por_idi in (cfg_pesos.get("regras") or {}).items():
            if not isinstance(por_idi, dict):
                erros.append(f"pesos_conteudo_md.{sinal_nome}: esperado dict por idioma")
                continue
            for idi, por_slot in por_idi.items():
                bloco_idi = pt if idi == "pt" else (en if idi == "en" else None)
                if bloco_idi is None:
                    erros.append(f"pesos_conteudo_md.{sinal_nome}.{idi}: idioma desconhecido")
                    continue
                for slot_w, itens_w in (por_slot or {}).items():
                    pool_slot = bloco_idi.get(slot_w) or {}
                    for item_w, val_w in (itens_w or {}).items():
                        if item_w not in pool_slot:
                            erros.append(
                                f"pesos_conteudo_md.{sinal_nome}.{idi}.{slot_w}.{item_w}: ID inexistente no pool"
                            )
                        try:
                            fv = float(val_w)
                        except Exception:
                            erros.append(
                                f"pesos_conteudo_md.{sinal_nome}.{idi}.{slot_w}.{item_w}: peso não numérico ({val_w})"
                            )
                            continue
                        if fv < 1.0 or fv > teto_peso:
                            erros.append(
                                f"pesos_conteudo_md.{sinal_nome}.{idi}.{slot_w}.{item_w}: peso {fv} fora de [1.0, {teto_peso}]"
                            )

    # 4) `contexto_calendario` (tamanho <= 94 chars / <= 95 com '\n', zero rótulo vazável e zero placeholder).
    cfg_cal = dados_din.get("contexto_calendario")
    if isinstance(cfg_cal, dict):
        max_chars = int(cfg_cal.get("max_chars_linha") or 94)
        for perfil in ("pt_br", "en_ca"):
            bloco_c = cfg_cal.get(perfil)
            if not isinstance(bloco_c, dict):
                continue
            itens_chk = []
            for k_sim in ("estreia_temporada_ano_novo", "estreia_temporada", "edicao_redonda"):
                if k_sim in bloco_c:
                    itens_chk.append((f"{perfil}.{k_sim}", bloco_c[k_sim]))
            for k_grp in ("fixos", "moveis", "dias_semana"):
                grp = bloco_c.get(k_grp)
                if isinstance(grp, dict):
                    for k_it, v_it in grp.items():
                        itens_chk.append((f"{perfil}.{k_grp}.{k_it}", v_it))
            for rot, tpl_c in itens_chk:
                exp = _expandir_template_contexto_dia(tpl_c, temporada=10, ano=2027, edicao=1000)
                err_l = _validar_linha_contexto(exp, max_chars_linha=max_chars)
                if err_l:
                    erros.append(f"contexto_calendario.{rot}: {err_l}")
    return erros
_LOCK_HISTORICO_DINAMICAS = threading.Lock()
_LOCK_CACHE_VALIDACAO_PROMPTS = threading.Lock()
_CACHE_LEITURA_PROMPT = {}
_CACHE_VALIDACAO_COMBINACOES = {}
_CACHE_LISTAGEM_COMBINACOES = {}
_STATS_CACHE_VALIDACAO_PROMPTS = {"hits": 0, "misses": 0}


def limpar_cache_validacao_prompts():
    """Limpa o cache de sessão SHA-256 de `validar_todas_combinacoes_prompts` e zera contadores."""
    with _LOCK_CACHE_VALIDACAO_PROMPTS:
        _CACHE_VALIDACAO_COMBINACOES.clear()
        _CACHE_LISTAGEM_COMBINACOES.clear()
        _STATS_CACHE_VALIDACAO_PROMPTS["hits"] = 0
        _STATS_CACHE_VALIDACAO_PROMPTS["misses"] = 0


def estatisticas_cache_validacao_prompts():
    """Retorna snapshot `{hits, misses, entradas}` do cache SHA-256 de validação de prompts."""
    with _LOCK_CACHE_VALIDACAO_PROMPTS:
        return {
            "hits": int(_STATS_CACHE_VALIDACAO_PROMPTS["hits"]),
            "misses": int(_STATS_CACHE_VALIDACAO_PROMPTS["misses"]),
            "entradas": len(_CACHE_VALIDACAO_COMBINACOES),
        }


def _sha256_texto(valor):
    return hashlib.sha256(str(valor or "").encode("utf-8")).hexdigest()


def _calcular_chave_sha256_validacao_prompts(
    alvos,
    caminho_template,
    caminho_programas,
    caminho_dinamicas,
    base_dir,
):
    """Calcula chave SHA-256 imutável cobrindo template_base.txt, programas.json, dinamicas.json e externos."""
    p_tpl = Path(caminho_template) if caminho_template else Path(config.PROMPT_TEMPLATE_BASE_PATH)
    p_prog = Path(caminho_programas) if caminho_programas else Path(config.PROMPT_PROGRAMAS_PATH)
    p_din = Path(caminho_dinamicas) if caminho_dinamicas else Path(config.PROMPT_DINAMICAS_PATH)
    raiz = Path(base_dir) if base_dir else Path(config.BASE_DIR)
    if not (p_tpl.is_file() and p_prog.is_file()):
        return None
    sha_tpl = hashlib.sha256(p_tpl.read_bytes()).hexdigest()
    bytes_prog = p_prog.read_bytes()
    sha_prog = hashlib.sha256(bytes_prog).hexdigest()
    dados_din = carregar_dinamicas(caminho_dinamicas=p_din if caminho_dinamicas is not None else None)
    sha_din = _sha256_texto(json.dumps(dados_din, ensure_ascii=False, sort_keys=True))

    # Inclui hashes dos prompts externos (ex.: podcast_en_the_out_of_order_dispatch.md) para invalidar em edições EN.
    sha_externos = []
    try:
        cfg_prog = json.loads(bytes_prog.decode("utf-8"))
        for k_ext, rel_ext in sorted((cfg_prog.get("prompts_externos") or {}).items()):
            if isinstance(rel_ext, str) and rel_ext.strip():
                arq_ext = Path(rel_ext) if Path(rel_ext).is_absolute() else (raiz / rel_ext.strip())
                h_ext = hashlib.sha256(arq_ext.read_bytes()).hexdigest() if arq_ext.is_file() else "missing"
                sha_externos.append((k_ext, h_ext))
    except Exception:
        return None

    alvos_key = tuple(str(a) for a in alvos) if alvos else None
    return (sha_tpl, sha_prog, sha_din, tuple(sha_externos), alvos_key)


def _ler_texto_cacheado(caminho):
    """Cacheia leitura por (caminho, mtime_ns) para evitar re-parsing de disco ao validar milhares de combos."""
    arq = Path(caminho)
    mtime_ns = arq.stat().st_mtime_ns
    chave = str(arq.resolve())
    entrada = _CACHE_LEITURA_PROMPT.get(chave)
    if entrada and entrada[0] == mtime_ns:
        return entrada[1]
    conteudo = arq.read_text(encoding="utf-8")
    _CACHE_LEITURA_PROMPT[chave] = (mtime_ns, conteudo)
    return conteudo


def _carregar_json_cacheado(caminho):
    """Cacheia parse JSON por (caminho, mtime_ns) preservando recarga automática em edições ou testes."""
    arq = Path(caminho)
    mtime_ns = arq.stat().st_mtime_ns
    chave = f"json::{arq.resolve()}"
    entrada = _CACHE_LEITURA_PROMPT.get(chave)
    if entrada and entrada[0] == mtime_ns:
        return entrada[1]
    dados = json.loads(arq.read_text(encoding="utf-8"))
    _CACHE_LEITURA_PROMPT[chave] = (mtime_ns, dados)
    return dados


class ErroRenderizacaoPrompt(ValueError):
    """Falha na leitura, renderização ou validação estrita do prompt de um programa."""


def _normalizar_chave_programa(nome):
    """Normaliza nome ou arquivo de edição ('Gol Contra T3 #1.md' -> 'gol contra') sem depender de acentos."""
    texto = Path(str(nome or "")).stem
    texto = re.sub(r"\s+(?:[TSts]\d+\s*)?#\d+.*$", "", texto)
    texto = re.sub(r"\s*#\d+.*$", "", texto)
    texto = re.sub(r"\s+[TSts]\d+$", "", texto)
    decomposed = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    limpo = re.sub(r"[^a-zA-Z0-9]+", " ", sem_acento).strip().lower()
    return limpo


def extrair_chaves_template(template):
    """Extrai dinamicamente as chaves `{...}` presentes no template sem hardcoding no Python."""
    vistas = []
    for chave in _RE_CHAVE_TEMPLATE.findall(template or ""):
        if chave not in vistas:
            vistas.append(chave)
    return vistas


def carregar_template_base(caminho_template=None):
    """Lê e valida o arquivo externo de template base."""
    caminho = Path(caminho_template) if caminho_template else Path(config.PROMPT_TEMPLATE_BASE_PATH)
    try:
        conteudo = _ler_texto_cacheado(caminho)
    except FileNotFoundError as exc:
        msg = f"Arquivo de template base não encontrado: {caminho}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc
    except Exception as exc:
        msg = f"Falha ao ler template base em {caminho}: {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc

    texto = conteudo.strip()
    if not texto:
        msg = f"Arquivo de template base está vazio: {caminho}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg)
    return texto


def carregar_config_programas(caminho_programas=None):
    """Lê e valida o JSON externo com os módulos por programa e prompts externos."""
    caminho = Path(caminho_programas) if caminho_programas else Path(config.PROMPT_PROGRAMAS_PATH)
    try:
        dados = _carregar_json_cacheado(caminho)
    except FileNotFoundError as exc:
        msg = f"Arquivo de configuração de programas não encontrado: {caminho}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc
    except json.JSONDecodeError as exc:
        msg = f"JSON inválido na configuração de programas ({caminho}): {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc
    except Exception as exc:
        msg = f"Falha ao carregar configuração de programas ({caminho}): {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc

    if not isinstance(dados, dict) or not isinstance(dados.get("programas"), dict):
        msg = f"Estrutura inválida em {caminho}: esperado objeto JSON com chave 'programas'."
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg)
    return dados


def validar_prompt_renderizado(texto, nome_programa, limite_caracteres=None):
    """Garante que o prompt final não está vazio nem manteve chaves `{...}` ou colchetes de chave soltos."""
    limpo = (texto or "").strip()
    if not limpo:
        msg = f"Prompt renderizado ficou vazio para '{nome_programa}'."
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg)

    residuos = _RE_RESIDUO_CHAVE.findall(limpo)
    if residuos or "{" in limpo or "}" in limpo:
        amostra = ", ".join(dict.fromkeys(residuos)) if residuos else "chave '{' ou '}' solta"
        msg = f"Prompt de '{nome_programa}' manteve variável/chave sem substituição: {amostra}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg)

    if isinstance(limite_caracteres, int) and limite_caracteres > 0 and len(limpo) > limite_caracteres:
        logger.warning(
            f"[yellow]⚠ Prompt de '{escape(nome_programa)}' tem {len(limpo)} caracteres "
            f"(acima do limite sugerido de {limite_caracteres}).[/yellow]"
        )
    return limpo


def _carregar_prompt_externo(caminho_relativo, base_dir=None):
    """Carrega prompts fora do template PT (ex.: edições em inglês) sem quebrar o fluxo existente."""
    raiz = Path(base_dir) if base_dir else Path(config.BASE_DIR)
    caminho_cfg = Path(caminho_relativo)
    caminho = caminho_cfg if caminho_cfg.is_absolute() else (raiz / caminho_cfg)
    try:
        bruto = _ler_texto_cacheado(caminho)
    except Exception as exc:
        msg = f"Falha ao ler prompt externo '{caminho}': {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc

    if caminho.suffix.lower() == ".md":
        m = _RE_BLOCO_CODE_MD.search(bruto)
        return (m.group(1) if m else bruto).strip()
    return bruto.strip()


def _localizar_modulo_programa(nome_programa, mapa_programas):
    """Busca o programa por chave exata ou normalizada (incluindo aliases opcionais no JSON)."""
    alvo_norm = _normalizar_chave_programa(nome_programa)
    if not alvo_norm or not isinstance(mapa_programas, dict):
        return None, None
    for chave_cfg, item in mapa_programas.items():
        if _normalizar_chave_programa(chave_cfg) == alvo_norm:
            return chave_cfg, item
        if isinstance(item, dict):
            aliases = item.get("aliases") or []
            if any(_normalizar_chave_programa(alias) == alvo_norm for alias in aliases):
                return chave_cfg, item
    return None, None


def carregar_dinamicas(caminho_dinamicas=None):
    """Lê pools globais de dinâmicas do `config.json` (preferencial) ou de arquivo JSON alternativo."""
    caminho = Path(caminho_dinamicas) if caminho_dinamicas else Path(config.PROMPT_DINAMICAS_PATH)
    try:
        padrao_arquivo = (Path(config.BASE_DIR) / "prompts" / "dinamicas.json").resolve()
        alvo_padrao = Path(config.PROMPT_DINAMICAS_PATH).resolve() == padrao_arquivo
        caminho_eh_padrao = (caminho_dinamicas is None and alvo_padrao) or (
            alvo_padrao and caminho.resolve() == padrao_arquivo
        )
    except Exception:
        caminho_eh_padrao = caminho_dinamicas is None

    # Centraliza pools no config.json em execução real, mas respeita caminhos customizados em testes.
    dados_cfg = getattr(config, "PROMPTS_DINAMICAS_CONFIG", None)
    if caminho_eh_padrao and isinstance(dados_cfg, dict) and any(isinstance(dados_cfg.get(k), dict) for k in ("pt", "en")):
        return dados_cfg

    try:
        dados = _carregar_json_cacheado(caminho)
    except FileNotFoundError as exc:
        msg = f"Arquivo de dinâmicas rotativas não encontrado: {caminho}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc
    except json.JSONDecodeError as exc:
        msg = f"JSON inválido em {caminho}: {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc
    except Exception as exc:
        msg = f"Falha ao ler dinâmicas rotativas ({caminho}): {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc

    if not isinstance(dados, dict) or not any(isinstance(dados.get(k), dict) for k in ("pt", "en")):
        msg = f"Estrutura inválida em {caminho}: esperado objeto JSON com idiomas 'pt'/'en'."
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg)
    return dados


def carregar_historico_dinamicas(caminho=None):
    """Lê `historico_dinamicas.json` com o último trio sorteado por programa."""
    arq = Path(caminho) if caminho else Path(config.HISTORICO_DINAMICAS_PATH)
    if not arq.exists():
        return {}
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except Exception:
        return {}


def salvar_historico_dinamicas(dados, caminho=None):
    """Grava `historico_dinamicas.json` de forma atômica."""
    arq = Path(caminho) if caminho else Path(config.HISTORICO_DINAMICAS_PATH)
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_name(f"{arq.name}.tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(arq)


def _filtrar_candidatos_por_programa(dados, slot, candidatos, nome_programa=None):
    """Filtra itens do pool conforme `programas_permitidos['slot.item_id']` (fail-open se não houver regra)."""
    if not nome_programa or not isinstance(dados, dict):
        return candidatos
    mapa_perm = dados.get("programas_permitidos")
    if not isinstance(mapa_perm, dict) or not mapa_perm:
        return candidatos
    prog_norm = _normalizar_chave_programa(nome_programa)
    if not prog_norm:
        return candidatos
    filtrados = []
    for item_id in candidatos:
        chave_perm = f"{slot}.{item_id}"
        permitidos = mapa_perm.get(chave_perm)
        if isinstance(permitidos, list) and permitidos:
            perms_norm = {_normalizar_chave_programa(p) for p in permitidos if _normalizar_chave_programa(p)}
            if perms_norm and prog_norm not in perms_norm:
                continue
        filtrados.append(item_id)
    return filtrados if filtrados else candidatos


def listar_combinacoes_dinamicas(idioma="pt", caminho_dinamicas=None, slots=None, nome_programa=None):
    """Retorna todas as combinações válidas `[(ids_dict, textos_dict)]` das roletas ativas para `idioma`."""
    dados = carregar_dinamicas(caminho_dinamicas=caminho_dinamicas)
    slots_ativos = tuple(slots) if slots is not None else _SLOTS_DINAMICAS
    chave_list = None
    try:
        sha_d = _sha256_texto(json.dumps(dados, ensure_ascii=False, sort_keys=True))
        chave_list = (sha_d, str(idioma), slots_ativos, _normalizar_chave_programa(nome_programa) if nome_programa else "")
        with _LOCK_CACHE_VALIDACAO_PROMPTS:
            cached_l = _CACHE_LISTAGEM_COMBINACOES.get(chave_list)
        if cached_l is not None:
            return [(dict(i_d), dict(t_d)) for i_d, t_d in cached_l]
    except Exception:
        chave_list = None

    bloco = dados.get(idioma)
    if not isinstance(bloco, dict):
        msg = f"Idioma '{idioma}' ausente na configuração de dinâmicas."
        raise ErroRenderizacaoPrompt(msg)
    opcoes_por_slot = []
    for slot, chave_tpl in slots_ativos:
        itens = bloco.get(slot)
        if not isinstance(itens, dict) or not itens:
            msg = f"Slot '{slot}' vazio ou ausente para idioma '{idioma}' nas dinâmicas globais."
            raise ErroRenderizacaoPrompt(msg)
        ids_brutos = [str(k).strip() for k, v in itens.items() if str(k).strip() and str(v).strip()]
        ids_filtrados = _filtrar_candidatos_por_programa(dados, slot, ids_brutos, nome_programa=nome_programa)
        pares = [(cid, str(itens[cid]).strip()) for cid in ids_filtrados]
        if not pares:
            raise ErroRenderizacaoPrompt(f"Slot '{slot}' sem módulos válidos para '{idioma}'.")
        opcoes_por_slot.append((slot, chave_tpl, pares))

    combinacoes = []
    for prod_itens in product(*[pares for _, _, pares in opcoes_por_slot]):
        ids = {opcoes_por_slot[i][0]: prod_itens[i][0] for i in range(len(opcoes_por_slot))}
        textos = {opcoes_por_slot[i][1]: prod_itens[i][1] for i in range(len(opcoes_por_slot))}
        combinacoes.append((ids, textos))
    if chave_list is not None:
        with _LOCK_CACHE_VALIDACAO_PROMPTS:
            _CACHE_LISTAGEM_COMBINACOES[chave_list] = tuple((dict(i_d), dict(t_d)) for i_d, t_d in combinacoes)
    return combinacoes


def sortear_dinamicas_programa(
    nome_programa,
    idioma="pt",
    caminho_dinamicas=None,
    caminho_historico=None,
    persistir=True,
    mega_edicao=False,
    rng=None,
    data_ref=None,
    numero_edicao=None,
    temporada=None,
    md_texto="",
    retornar_contexto=False,
):
    """Sorteia módulos dos 6 pools respeitando `programas_permitidos`, anti-colisão PT-BR, janela de 3 episódios, trava de luto completa e pesos do `.md`.

    `The Out of Order Dispatch` (idioma == 'en') mantém histórico e sorteio 100% independentes dos programas PT-BR.
    """
    dados = carregar_dinamicas(caminho_dinamicas=caminho_dinamicas)
    bloco = dados.get(idioma)
    if not isinstance(bloco, dict):
        raise ErroRenderizacaoPrompt(f"Idioma '{idioma}' ausente na configuração de dinâmicas.")

    gerador = rng or random.Random()
    chave_prog = _normalizar_chave_programa(nome_programa) or (nome_programa or "").strip().lower()
    conducao_prioritaria = str(dados.get("mega_edicao_conducao_prioritaria") or "metralhadora_de_fatos").strip()
    em_luto = markdown_contem_luto(md_texto, idioma=idioma, dados_dinamicas=dados)
    aberturas_bloq_luto = {
        str(x).strip()
        for x in (
            dados.get("aberturas_bloqueadas_luto")
            or ["velorio_ironico", "fofoca_de_firma", "gancho_choque", "choque_de_numeros"]
        )
        if str(x).strip()
    }
    aberturas_pref_luto = [
        str(x).strip()
        for x in (
            dados.get("aberturas_preferidas_luto")
            or ["manchete_seca", "vinheta_seca_na_lata", "gancho_na_capa"]
        )
        if str(x).strip()
    ]
    saideiras_bloq_luto = {
        str(x).strip()
        for x in (dados.get("saideiras_bloqueadas_luto") or ["trofeu_cara_de_pau", "dilema_impossivel"])
        if str(x).strip()
    }
    fecho_forcado_luto = str(dados.get("fecho_forcado_luto") or "fecho_seco_sem_vilao").strip()
    try:
        peso_mega = max(1.0, float(dados.get("mega_edicao_peso") or 2))
    except Exception:
        peso_mega = 2.0
    try:
        janela_ep = max(1, int(dados.get("janela_anti_repeticao_episodios") or 3))
    except Exception:
        janela_ep = 3

    cfg_pesos_md = dados.get("pesos_conteudo_md") if isinstance(dados.get("pesos_conteudo_md"), dict) else {}
    teto_peso_md = float(cfg_pesos_md.get("peso_maximo") or 2.5)
    regras_pesos_md = cfg_pesos_md.get("regras") if isinstance(cfg_pesos_md.get("regras"), dict) else {}
    info_sinais = extrair_sinais_conteudo_md(md_texto, idioma=idioma, mega_edicao=mega_edicao)
    sinais_ativos = list(info_sinais.get("sinais_ativos") or [])

    cfg_cal = dados.get("contexto_calendario") if isinstance(dados.get("contexto_calendario"), dict) else {}
    cooldown_clima = max(0, int(cfg_cal.get("cooldown_clima_dia_episodios", 2)))

    dt_hoje = _coagir_data_vinheta(data_ref) or datetime.date.today()
    hoje_iso = dt_hoje.isoformat()
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    idi_chave = "en" if eh_en else "pt"

    with _LOCK_HISTORICO_DINAMICAS:
        try:
            historico = carregar_historico_dinamicas(caminho_historico)
        except Exception as exc_h:
            logger.warning(f"[yellow]⚠ Falha ao ler histórico de dinâmicas: {escape(str(exc_h))}[/yellow]")
            historico = {}
        anterior = historico.get(chave_prog) or {}
        if not isinstance(anterior, dict):
            anterior = {}
        hist_slots_ant = anterior.get("historico_slots") if isinstance(anterior.get("historico_slots"), dict) else {}

        linha_ctx, meta_ctx = resolver_contexto_dia_edicao(
            nome_programa,
            idioma=idioma,
            data_ref=data_ref,
            numero_edicao=numero_edicao,
            temporada=temporada,
            md_texto=md_texto,
            dados_dinamicas=dados,
            historico_prog=anterior,
        )

        ids_sorteados = {}
        textos_sorteados = {}
        novo_hist_slots = {}
        for slot, chave_tpl in _SLOTS_DINAMICAS:
            mapa = bloco.get(slot)
            if not isinstance(mapa, dict) or not mapa:
                raise ErroRenderizacaoPrompt(f"Slot '{slot}' ausente para '{idioma}' nas dinâmicas globais.")
            candidatos_brutos = [str(k).strip() for k in mapa if str(k).strip() and str(mapa[k]).strip()]
            candidatos = _filtrar_candidatos_por_programa(dados, slot, candidatos_brutos, nome_programa=nome_programa)
            if not candidatos:
                raise ErroRenderizacaoPrompt(f"Slot '{slot}' sem itens válidos para '{idioma}'.")

            # Trava de luto completa: fura anti-colisão diária e janela de 3 episódios no `fecho`
            # para jamais encerrar edição de morte real com xingamento ou piada.
            if em_luto and slot == "fecho" and fecho_forcado_luto in candidatos:
                escolhido = fecho_forcado_luto
                recentes_raw = hist_slots_ant.get(slot)
                recentes = [str(x).strip() for x in (recentes_raw or []) if str(x).strip()]
                if not recentes and anterior.get(slot):
                    recentes = [str(anterior.get(slot)).strip()]
                ids_sorteados[slot] = escolhido
                textos_sorteados[chave_tpl] = str(mapa[escolhido]).strip()
                novo_hist_slots[slot] = [*recentes, escolhido][-janela_ep:]
                continue

            if em_luto and slot == "abertura":
                sem_sarcasmo = [c for c in candidatos if c not in aberturas_bloq_luto]
                preferidas_disp = [c for c in aberturas_pref_luto if c in sem_sarcasmo]
                if preferidas_disp:
                    candidatos = preferidas_disp
                elif sem_sarcasmo:
                    candidatos = sem_sarcasmo

            if em_luto and slot == "saideira":
                seguros_saideira = [c for c in candidatos if c not in saideiras_bloq_luto]
                if seguros_saideira:
                    candidatos = seguros_saideira

            # Reconstrói os últimos N IDs do mesmo programa (compatível com registros legados sem `historico_slots`).
            recentes_raw = hist_slots_ant.get(slot)
            if isinstance(recentes_raw, list) and recentes_raw:
                recentes = [str(x).strip() for x in recentes_raw if str(x).strip()]
            else:
                ultimo_leg = str(anterior.get(slot) or "").strip()
                recentes = [ultimo_leg] if ultimo_leg else []

            # Anti-colisão no mesmo dia entre programas PT-BR tem prioridade sobre a janela histórica do programa
            # para garantir que edições do mesmo turno nunca repitam abertura, assinatura ou fecho (Dispatch EN isolado).
            if not eh_en and slot in ("abertura", "assinatura", "fecho") and len(candidatos) > 1:
                registros_hoje = []
                for outro_k, outro_reg in historico.items():
                    if outro_k == chave_prog or not isinstance(outro_reg, dict):
                        continue
                    if str(outro_reg.get("idioma") or "pt").strip().lower().startswith("en"):
                        continue
                    dia_outro = str(outro_reg.get("data_dia") or str(outro_reg.get("atualizado_em") or "")[:10]).strip()
                    val_slot = str(outro_reg.get(slot) or "").strip()
                    if dia_outro == hoje_iso and val_slot:
                        ts_outro = str(outro_reg.get("atualizado_em") or "")
                        registros_hoje.append((ts_outro, val_slot))
                registros_hoje.sort(key=lambda item: item[0])
                usados_hoje_ord = [val for _, val in registros_hoje]
                usados_hoje_uniq = []
                for val in reversed(usados_hoje_ord):
                    if val not in usados_hoje_uniq:
                        usados_hoje_uniq.append(val)
                usados_hoje_uniq.reverse()
                limite_bloq_hoje = min(len(candidatos) - 1, len(usados_hoje_uniq))
                pool_sem_colisao = list(candidatos)
                if limite_bloq_hoje > 0:
                    bloq_hoje = set(usados_hoje_uniq[-limite_bloq_hoje:])
                    rest_hoje = [c for c in candidatos if c not in bloq_hoje]
                    if rest_hoje:
                        pool_sem_colisao = rest_hoje
            else:
                pool_sem_colisao = list(candidatos)

            # Sobre o pool já livre de colisão diária, recua a janela de `janela_ep` episódios do próprio programa.
            elegiveis = list(pool_sem_colisao)
            if len(pool_sem_colisao) > 1:
                for k_jan in range(min(janela_ep, len(recentes)), 0, -1):
                    bloq = set(recentes[-k_jan:])
                    rest = [c for c in pool_sem_colisao if c not in bloq]
                    if rest:
                        elegiveis = rest
                        break

            # Pesos suaves (Camada 2 + mega_edicao): aplicados APENAS sobre `elegiveis` (teto <= 2.5x).
            pesos = [1.0] * len(elegiveis)
            if len(elegiveis) > 1:
                if slot == "conducao" and mega_edicao and conducao_prioritaria in elegiveis:
                    idx_m = elegiveis.index(conducao_prioritaria)
                    pesos[idx_m] = min(teto_peso_md, pesos[idx_m] * peso_mega)
                if md_texto and sinais_ativos:
                    for sinal in sinais_ativos:
                        mapa_sinal = ((regras_pesos_md.get(sinal) or {}).get(idi_chave) or {}).get(slot)
                        if not isinstance(mapa_sinal, dict):
                            continue
                        for idx_e, cid_e in enumerate(elegiveis):
                            if cid_e in mapa_sinal:
                                try:
                                    mult = max(1.0, float(mapa_sinal[cid_e]))
                                except Exception:
                                    mult = 1.0
                                pesos[idx_e] = min(teto_peso_md, pesos[idx_e] * mult)

            if len(elegiveis) > 1 and any(w != 1.0 for w in pesos):
                escolhido = gerador.choices(elegiveis, weights=pesos, k=1)[0]
            else:
                escolhido = gerador.choice(elegiveis)

            ids_sorteados[slot] = escolhido
            textos_sorteados[chave_tpl] = str(mapa[escolhido]).strip()
            novo_hist_slots[slot] = [*recentes, escolhido][-janela_ep:]

        if persistir:
            hist_clima_ant = list(anterior.get("historico_clima_dia") or [])
            dia_ant = str(anterior.get("data_dia") or str(anterior.get("atualizado_em") or "")[:10]).strip()
            hist_clima_base = hist_clima_ant[:-1] if (dia_ant == hoje_iso and hist_clima_ant) else hist_clima_ant
            # Atualiza o histórico de clima de dia apenas quando houve avaliação de data (mantém cooldown idempotente).
            if data_ref is not None or numero_edicao is not None or temporada is not None:
                novo_hist_clima = [*hist_clima_base, bool(meta_ctx.get("usou_clima_dia"))][-max(2, cooldown_clima):]
            else:
                novo_hist_clima = hist_clima_ant[-max(2, cooldown_clima):]
            historico[chave_prog] = {
                "programa": (nome_programa or "").strip(),
                "idioma": idioma,
                "data_dia": hoje_iso,
                **ids_sorteados,
                "historico_slots": novo_hist_slots,
                "historico_clima_dia": novo_hist_clima,
                "atualizado_em": datetime.datetime.now().isoformat(timespec="seconds"),
            }
            try:
                salvar_historico_dinamicas(historico, caminho_historico)
            except Exception as exc_s:
                logger.warning(f"[yellow]⚠ Falha ao gravar histórico de dinâmicas: {escape(str(exc_s))}[/yellow]")

    if retornar_contexto:
        return ids_sorteados, textos_sorteados, linha_ctx, {**meta_ctx, "sinais_md": sinais_ativos}
    return ids_sorteados, textos_sorteados


def _resolver_textos_dinamicas(
    nome_programa,
    idioma="pt",
    dinamicas_forcadas=None,
    caminho_dinamicas=None,
    caminho_historico=None,
    persistir=False,
    mega_edicao=False,
    rng=None,
    chaves_necessarias=None,
    data_ref=None,
    numero_edicao=None,
    temporada=None,
    md_texto="",
    retornar_contexto=False,
):
    """Resolve dinamicamente as chaves de roleta presentes no template por override ou sorteio anti-repetição."""
    alvo_chaves = tuple(chaves_necessarias) if chaves_necessarias is not None else CHAVES_DINAMICAS
    dados_din = None
    em_luto = False
    if md_texto:
        try:
            dados_din = carregar_dinamicas(caminho_dinamicas=caminho_dinamicas)
            em_luto = markdown_contem_luto(md_texto, idioma=idioma, dados_dinamicas=dados_din)
        except Exception:
            em_luto = False

    def _aplicar_override_luto(ids_d, textos_d):
        if not em_luto or not isinstance(dados_din, dict):
            return ids_d, textos_d
        bloco_idi = dados_din.get(idioma) or {}
        if "DINAMICA_ABERTURA" in textos_d:
            mapa_ab = bloco_idi.get("abertura") or {}
            bloq = {
                str(x).strip()
                for x in (
                    dados_din.get("aberturas_bloqueadas_luto")
                    or ["velorio_ironico", "fofoca_de_firma", "gancho_choque", "choque_de_numeros"]
                )
            }
            pref = [
                str(x).strip()
                for x in (dados_din.get("aberturas_preferidas_luto") or ["manchete_seca", "vinheta_seca_na_lata"])
            ]
            id_atual = str(ids_d.get("abertura") or "").strip()
            txt_atual = str(textos_d.get("DINAMICA_ABERTURA") or "")
            eh_bloq = (id_atual in bloq) or any(
                cid in bloq and str(mapa_ab.get(cid) or "").strip() == txt_atual for cid in mapa_ab
            )
            if eh_bloq:
                substituto = next((p for p in pref if p in mapa_ab), None)
                if substituto:
                    ids_d["abertura"] = substituto
                    textos_d["DINAMICA_ABERTURA"] = str(mapa_ab[substituto]).strip()
                    log_detalhe.info(
                        f"[cyan]🕊 Trava de luto [{escape(str(nome_programa))}]: abertura sarcástica bloqueada -> '{escape(substituto)}'[/cyan]"
                    )
        if "DINAMICA_SAIDEIRA" in textos_d:
            mapa_sd = bloco_idi.get("saideira") or {}
            bloq_sd = {
                str(x).strip()
                for x in (dados_din.get("saideiras_bloqueadas_luto") or ["trofeu_cara_de_pau", "dilema_impossivel"])
            }
            id_sd = str(ids_d.get("saideira") or "").strip()
            txt_sd = str(textos_d.get("DINAMICA_SAIDEIRA") or "")
            sd_bloq = (id_sd in bloq_sd) or any(
                cid in bloq_sd and str(mapa_sd.get(cid) or "").strip() == txt_sd for cid in mapa_sd
            )
            if sd_bloq:
                sub_sd = next((k for k in mapa_sd if k not in bloq_sd), None)
                if sub_sd:
                    ids_d["saideira"] = sub_sd
                    textos_d["DINAMICA_SAIDEIRA"] = str(mapa_sd[sub_sd]).strip()
        if "DINAMICA_FECHO" in textos_d:
            mapa_fc = bloco_idi.get("fecho") or {}
            fecho_luto = str(dados_din.get("fecho_forcado_luto") or "fecho_seco_sem_vilao").strip()
            if fecho_luto in mapa_fc and ids_d.get("fecho") != fecho_luto:
                ids_d["fecho"] = fecho_luto
                textos_d["DINAMICA_FECHO"] = str(mapa_fc[fecho_luto]).strip()
                log_detalhe.info(
                    f"[cyan]🕊 Trava de luto [{escape(str(nome_programa))}]: fecho forçado -> '{escape(fecho_luto)}'[/cyan]"
                )
        return ids_d, textos_d

    if isinstance(dinamicas_forcadas, dict) and all(k in dinamicas_forcadas for k in alvo_chaves):
        ids_info = {
            slot: str(dinamicas_forcadas.get(f"id_{slot}") or "custom").strip()
            for slot, chave_tpl in _SLOTS_DINAMICAS
            if chave_tpl in alvo_chaves
        }
        textos = {k: str(dinamicas_forcadas[k]).strip() for k in alvo_chaves}
        ids_info, textos = _aplicar_override_luto(ids_info, textos)
        if retornar_contexto:
            hist_p = {}
            try:
                ch_p = _normalizar_chave_programa(nome_programa) or (nome_programa or "").strip().lower()
                hist_p = carregar_historico_dinamicas(caminho_historico).get(ch_p) or {}
            except Exception:
                hist_p = {}
            linha_ctx, meta_ctx = resolver_contexto_dia_edicao(
                nome_programa,
                idioma=idioma,
                data_ref=data_ref,
                numero_edicao=numero_edicao,
                temporada=temporada,
                md_texto=md_texto,
                dados_dinamicas=dados_din,
                historico_prog=hist_p,
            )
            return ids_info, textos, linha_ctx, meta_ctx
        return ids_info, textos

    ids_sort, textos_sort, linha_ctx, meta_ctx = sortear_dinamicas_programa(
        nome_programa,
        idioma=idioma,
        caminho_dinamicas=caminho_dinamicas,
        caminho_historico=caminho_historico,
        persistir=persistir,
        mega_edicao=mega_edicao,
        rng=rng,
        data_ref=data_ref,
        numero_edicao=numero_edicao,
        temporada=temporada,
        md_texto=md_texto,
        retornar_contexto=True,
    )
    if isinstance(dinamicas_forcadas, dict):
        if dados_din is None:
            try:
                dados_din = carregar_dinamicas(caminho_dinamicas=caminho_dinamicas)
            except Exception:
                dados_din = {}
        pools_idioma = (dados_din.get(idioma) or {}) if isinstance(dados_din, dict) else {}
        for slot, chave_tpl in _SLOTS_DINAMICAS:
            if chave_tpl in dinamicas_forcadas:
                val_f = str(dinamicas_forcadas[chave_tpl]).strip()
                mapa_slot = pools_idioma.get(slot) or {}
                if val_f in mapa_slot:
                    textos_sort[chave_tpl] = str(mapa_slot[val_f]).strip()
                    ids_sort[slot] = val_f
                else:
                    textos_sort[chave_tpl] = val_f
                    ids_sort[slot] = str(dinamicas_forcadas.get(f"id_{slot}") or "custom").strip()
            elif slot in dinamicas_forcadas:
                val_s = str(dinamicas_forcadas[slot]).strip()
                mapa_slot = pools_idioma.get(slot) or {}
                if val_s in mapa_slot:
                    textos_sort[chave_tpl] = str(mapa_slot[val_s]).strip()
                    ids_sort[slot] = val_s
                else:
                    textos_sort[chave_tpl] = val_s
                    ids_sort[slot] = "custom"
    ids_sort, textos_sort = _aplicar_override_luto(ids_sort, textos_sort)
    if retornar_contexto:
        return ids_sort, textos_sort, linha_ctx, meta_ctx
    return ids_sort, textos_sort


def _formatar_resumo_slots(ids_din):
    """Formata resumo compacto dos slots sorteados para registro em log estruturado."""
    nomes_bonitos = (
        ("abertura", "abertura"),
        ("atrito", "atrito"),
        ("conducao", "condução"),
        ("assinatura", "assinatura"),
        ("saideira", "saideira"),
        ("fecho", "fecho"),
    )
    partes = [
        f"{rotulo}={escape(ids_din[chave])}"
        for chave, rotulo in nomes_bonitos
        if chave in (ids_din or {})
    ]
    return " | ".join(partes)


def renderizar_prompt_programa(
    nome_programa,
    caminho_template=None,
    caminho_programas=None,
    obrigar_cadastro=True,
    base_dir=None,
    caminho_dinamicas=None,
    caminho_historico_dinamicas=None,
    persistir_dinamicas=False,
    mega_edicao=False,
    dinamicas_forcadas=None,
    rng=None,
    retornar_metadados=False,
    emitir_log=True,
    numero_edicao=None,
    temporada=None,
    nome_arquivo_md=None,
    data_ref=None,
    md_texto="",
    incluir_quiz=None,
):
    """Renderiza e valida o prompt completo de um programa a partir de template, configuração e roletas globais."""
    cfg = carregar_config_programas(caminho_programas=caminho_programas)
    limite_chars = cfg.get("limite_caracteres_aviso")

    # Extrai temporada/número do nome do arquivo quando não informados explicitamente (ex.: 'Boletim T3 #1.md').
    if temporada is None or numero_edicao is None:
        for fonte_nm in (nome_arquivo_md, nome_programa):
            if not fonte_nm:
                continue
            _, temp_p, num_p = config.parsear_nome_edicao_arquivo(str(fonte_nm))
            if temporada is None and temp_p is not None:
                temporada = temp_p
            if numero_edicao is None and num_p is not None:
                numero_edicao = num_p

    nome_canonico, dados_prog = _localizar_modulo_programa(nome_programa, cfg.get("programas"))
    if dados_prog is not None:
        if not isinstance(dados_prog, dict):
            msg = f"Configuração do programa '{nome_canonico}' deve ser um objeto JSON."
            logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
            raise ErroRenderizacaoPrompt(msg)

        template = carregar_template_base(caminho_template=caminho_template)
        chaves_cfg = cfg.get("chaves_obrigatorias") or []
        chaves_tmpl = extrair_chaves_template(template)
        # Chaves de programas.json são obrigatórias; chaves dinâmicas não cadastradas ali vêm dos pools globais.
        chaves_prog = [
            c for c in dict.fromkeys([*chaves_cfg, *chaves_tmpl])
            if c not in CHAVES_DINAMICAS or c in chaves_cfg or c in dados_prog
        ]

        faltando = []
        vazias = []
        for chave in chaves_prog:
            if chave not in dados_prog:
                faltando.append(chave)
                continue
            val = dados_prog[chave]
            if not isinstance(val, str) or not val.strip():
                vazias.append(chave)

        if faltando or vazias:
            detalhes = []
            if faltando:
                detalhes.append(f"ausentes: {', '.join(faltando)}")
            if vazias:
                detalhes.append(f"vazias: {', '.join(vazias)}")
            msg = f"Configuração incompleta para '{nome_canonico}' ({'; '.join(detalhes)})."
            logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
            raise ErroRenderizacaoPrompt(msg)

        # Substituição explícita de cada token evita colisões de str.format caso o texto contenha chaves literais.
        prompt_renderizado = template
        for chave in chaves_tmpl:
            val_prog = dados_prog.get(chave)
            if isinstance(val_prog, str) and val_prog.strip():
                prompt_renderizado = prompt_renderizado.replace("{" + chave + "}", val_prog.strip())

        chaves_din_pendentes = [k for k in CHAVES_DINAMICAS if ("{" + k + "}") in prompt_renderizado]
        ids_din, textos_din, linha_ctx, meta_ctx = {}, {}, "", {}
        if chaves_din_pendentes:
            ids_din, textos_din, linha_ctx, meta_ctx = _resolver_textos_dinamicas(
                nome_canonico,
                idioma="pt",
                dinamicas_forcadas=dinamicas_forcadas,
                caminho_dinamicas=caminho_dinamicas,
                caminho_historico=caminho_historico_dinamicas,
                persistir=persistir_dinamicas,
                mega_edicao=mega_edicao,
                rng=rng,
                chaves_necessarias=chaves_din_pendentes,
                data_ref=data_ref,
                numero_edicao=numero_edicao,
                temporada=temporada,
                md_texto=md_texto,
                retornar_contexto=True,
            )
            for chave, texto_val in textos_din.items():
                prompt_renderizado = prompt_renderizado.replace("{" + chave + "}", texto_val)

        # Reaplica chaves do programa após as dinâmicas porque módulos podem conter `{ALVO_FECHO}` e `{DOMINIO_PRATICO}`.
        for chave_pos, val_pos in dados_prog.items():
            if isinstance(val_pos, str) and val_pos.strip():
                tok_pos = "{" + chave_pos + "}"
                if tok_pos in prompt_renderizado:
                    prompt_renderizado = prompt_renderizado.replace(tok_pos, val_pos.strip())
        if "{DOMINIO_PRATICO}" in prompt_renderizado:
            prompt_renderizado = prompt_renderizado.replace("{DOMINIO_PRATICO}", "dia a dia")

        prompt_renderizado = _injetar_bloco_quiz_condicional(
            prompt_renderizado, idioma="pt", md_texto=md_texto, incluir_quiz=incluir_quiz
        )

        if numero_edicao is not None or data_ref is not None:
            prompt_renderizado = injetar_vinheta_real(
                prompt_renderizado,
                numero_edicao=numero_edicao,
                data_ref=data_ref,
                idioma="pt",
            )

        if linha_ctx:
            prompt_renderizado = _injetar_bloco_contexto_dia(prompt_renderizado, linha_contexto=linha_ctx)

        prompt_validado = validar_prompt_renderizado(
            prompt_renderizado,
            nome_canonico,
            limite_caracteres=limite_chars,
        )
        if emitir_log:
            if ids_din:
                tag_ctx = f" | ctx={escape(str(meta_ctx['tipo']))}" if meta_ctx.get("tipo") else ""
                log_detalhe.info(
                    f"[cyan]🎲 Dinâmicas [{escape(nome_canonico)}]: {_formatar_resumo_slots(ids_din)}{tag_ctx}[/cyan]"
                )
            log_detalhe.info(
                f"[cyan]🎙 Prompt modular renderizado para '{escape(nome_canonico)}' "
                f"({len(prompt_validado):,} caracteres)[/cyan]"
            )
        return (prompt_validado, ids_din) if retornar_metadados else prompt_validado

    nome_ext, path_ext = _localizar_modulo_programa(nome_programa, cfg.get("prompts_externos") or {})
    if path_ext is not None:
        if not isinstance(path_ext, str) or not path_ext.strip():
            msg = f"Caminho de prompt externo inválido para '{nome_ext}'."
            logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
            raise ErroRenderizacaoPrompt(msg)
        prompt_ext = _carregar_prompt_externo(path_ext.strip(), base_dir=base_dir)
        chaves_din_ext = [k for k in CHAVES_DINAMICAS if ("{" + k + "}") in prompt_ext]
        ids_din, linha_ctx, meta_ctx = {}, "", {}
        if chaves_din_ext:
            ids_din, textos_din, linha_ctx, meta_ctx = _resolver_textos_dinamicas(
                nome_ext,
                idioma="en",
                dinamicas_forcadas=dinamicas_forcadas,
                caminho_dinamicas=caminho_dinamicas,
                caminho_historico=caminho_historico_dinamicas,
                persistir=persistir_dinamicas,
                mega_edicao=mega_edicao,
                rng=rng,
                chaves_necessarias=chaves_din_ext,
                data_ref=data_ref,
                numero_edicao=numero_edicao,
                temporada=temporada,
                md_texto=md_texto,
                retornar_contexto=True,
            )
            for chave, texto_val in textos_din.items():
                prompt_ext = prompt_ext.replace("{" + chave + "}", texto_val)

        prompt_ext = _injetar_bloco_quiz_condicional(
            prompt_ext, idioma="en", md_texto=md_texto, incluir_quiz=incluir_quiz
        )

        if numero_edicao is not None or data_ref is not None:
            prompt_ext = injetar_vinheta_real(
                prompt_ext,
                numero_edicao=numero_edicao,
                data_ref=data_ref,
                idioma="en",
            )

        if linha_ctx:
            prompt_ext = _injetar_bloco_contexto_dia(prompt_ext, linha_contexto=linha_ctx)

        prompt_validado = validar_prompt_renderizado(
            prompt_ext,
            nome_ext,
            limite_caracteres=limite_chars,
        )
        if emitir_log:
            if ids_din:
                tag_ctx = f" | ctx={escape(str(meta_ctx['tipo']))}" if meta_ctx.get("tipo") else ""
                log_detalhe.info(
                    f"[cyan]🎲 Dinâmicas [{escape(nome_ext)}]: {_formatar_resumo_slots(ids_din)}{tag_ctx}[/cyan]"
                )
            log_detalhe.info(
                f"[cyan]🎙 Prompt externo carregado para '{escape(nome_ext)}' "
                f"({len(prompt_validado):,} caracteres)[/cyan]"
            )
        return (prompt_validado, ids_din) if retornar_metadados else prompt_validado

    if obrigar_cadastro:
        msg = f"Programa '{nome_programa}' não encontrado na configuração de prompts."
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg)

    log_detalhe.info(
        f"[dim]ℹ Programa '{escape(str(nome_programa))}' não possui módulo de prompt cadastrado; etapa ignorada.[/dim]"
    )
    return (None, {}) if retornar_metadados else None


def renderizar_todos_programas(
    caminho_template=None,
    caminho_programas=None,
    incluir_externos=False,
    base_dir=None,
    caminho_dinamicas=None,
    caminho_historico_dinamicas=None,
    persistir_dinamicas=False,
    dinamicas_forcadas=None,
    rng=None,
):
    """Renderiza e valida todos os programas configurados, retornando `{nome_programa: prompt_final}`."""
    cfg = carregar_config_programas(caminho_programas=caminho_programas)
    template = carregar_template_base(caminho_template=caminho_template)
    # Mantém a instância carregada de template apenas para falhar rápido caso ausente antes do laço.
    _ = template

    saida = {}
    for nome_prog in cfg.get("programas", {}):
        saida[nome_prog] = renderizar_prompt_programa(
            nome_prog,
            caminho_template=caminho_template,
            caminho_programas=caminho_programas,
            obrigar_cadastro=True,
            base_dir=base_dir,
            caminho_dinamicas=caminho_dinamicas,
            caminho_historico_dinamicas=caminho_historico_dinamicas,
            persistir_dinamicas=persistir_dinamicas,
            dinamicas_forcadas=dinamicas_forcadas,
            rng=rng,
        )

    if incluir_externos:
        for nome_ext in (cfg.get("prompts_externos") or {}):
            saida[nome_ext] = renderizar_prompt_programa(
                nome_ext,
                caminho_template=caminho_template,
                caminho_programas=caminho_programas,
                obrigar_cadastro=True,
                base_dir=base_dir,
                caminho_dinamicas=caminho_dinamicas,
                caminho_historico_dinamicas=caminho_historico_dinamicas,
                persistir_dinamicas=persistir_dinamicas,
                dinamicas_forcadas=dinamicas_forcadas,
                rng=rng,
            )

    logger.info(f"[green]✔ Prompts modulares validados com sucesso: {len(saida)} programa(s).[/green]")
    return saida


def validar_todas_combinacoes_prompts(
    alvos=None,
    caminho_template=None,
    caminho_programas=None,
    caminho_dinamicas=None,
    base_dir=None,
    usar_cache_sessao=True,
):
    """Valida todas as combinações das 5 roletas (respeitando `programas_permitidos`, pior caso de vinheta e cache SHA-256)."""
    chave_sha = None
    if usar_cache_sessao:
        try:
            chave_sha = _calcular_chave_sha256_validacao_prompts(
                alvos=alvos,
                caminho_template=caminho_template,
                caminho_programas=caminho_programas,
                caminho_dinamicas=caminho_dinamicas,
                base_dir=base_dir,
            )
        except Exception:
            chave_sha = None
        if chave_sha is not None:
            with _LOCK_CACHE_VALIDACAO_PROMPTS:
                em_cache = _CACHE_VALIDACAO_COMBINACOES.get(chave_sha)
                if em_cache is not None:
                    _STATS_CACHE_VALIDACAO_PROMPTS["hits"] += 1
                    return copy.deepcopy(em_cache)

    cfg = carregar_config_programas(caminho_programas=caminho_programas)
    programas_ext = set((cfg.get("prompts_externos") or {}).keys())
    lista_alvos = list(alvos) if alvos else [*cfg.get("programas", {}).keys(), *programas_ext]
    data_pior_caso = datetime.date(2026, 9, 28)  # "segunda-feira, 28 de setembro de 2026" / "Monday, September 28, 2026"

    template_base_pt = None
    resumo = {}
    for alvo in lista_alvos:
        nome_pt, dados_pt = _localizar_modulo_programa(alvo, cfg.get("programas") or {})
        nome_ext, path_ext = _localizar_modulo_programa(alvo, cfg.get("prompts_externos") or {})
        if nome_pt and isinstance(dados_pt, dict):
            nome_real = nome_pt
            idioma_prog = "pt"
            if template_base_pt is None:
                template_base_pt = carregar_template_base(caminho_template=caminho_template)
            base_prog = template_base_pt
            for chave_t in extrair_chaves_template(base_prog):
                val_p = dados_pt.get(chave_t)
                if isinstance(val_p, str) and val_p.strip():
                    base_prog = base_prog.replace("{" + chave_t + "}", val_p.strip())
        elif nome_ext and nome_ext in programas_ext:
            nome_real = nome_ext
            idioma_prog = "en"
            base_prog = _carregar_prompt_externo(path_ext.strip(), base_dir=base_dir)
        else:
            raise ErroRenderizacaoPrompt(f"Programa '{alvo}' não encontrado na configuração de prompts.")

        # Pré-calcula tamanho base e variações por slot evitando concatenar strings em 15k+ combos quando possível.
        dados_din = carregar_dinamicas(caminho_dinamicas=caminho_dinamicas)
        erros_ref_din = validar_referencias_dinamicas(dados_din)
        if erros_ref_din:
            raise ErroRenderizacaoPrompt(
                "Referências inválidas em dinâmicas: " + "; ".join(erros_ref_din[:5])
            )
        bloco_din = dados_din.get(idioma_prog) or {}
        base_prog_exp = injetar_vinheta_real(base_prog, numero_edicao=999, data_ref=data_pior_caso, idioma=idioma_prog)
        chaves_pos_prog = (
            {k: v.strip() for k, v in dados_pt.items() if isinstance(v, str) and v.strip()}
            if (idioma_prog == "pt" and isinstance(dados_pt, dict))
            else {}
        )
        if idioma_prog == "pt":
            chaves_pos_prog.setdefault("DOMINIO_PRATICO", "dia a dia")

        opcoes_lens_slot = []
        opcoes_pior_slot = {}
        base_sem_slots = base_prog
        base_exp_sem_slots = base_prog_exp
        for slot_nome, chave_tpl in _SLOTS_DINAMICAS:
            tok_d = "{" + chave_tpl + "}"
            if tok_d not in base_prog:
                continue
            mapa_slot = bloco_din.get(slot_nome)
            if not isinstance(mapa_slot, dict) or not mapa_slot:
                raise ErroRenderizacaoPrompt(f"Slot '{slot_nome}' vazio para '{idioma_prog}'.")
            ids_brutos = [str(k).strip() for k, v in mapa_slot.items() if str(k).strip() and str(v).strip()]
            ids_filtrados = _filtrar_candidatos_por_programa(dados_din, slot_nome, ids_brutos, nome_programa=nome_real)
            vals_slot = []
            for cid in ids_filtrados:
                val_txt = str(mapa_slot[cid]).strip()
                for k_pos, v_pos in chaves_pos_prog.items():
                    tok_pos = "{" + k_pos + "}"
                    if tok_pos in val_txt:
                        val_txt = val_txt.replace(tok_pos, v_pos)
                if "{" in val_txt or "}" in val_txt:
                    raise ErroRenderizacaoPrompt(f"Módulo '{idioma_prog}.{slot_nome}.{cid}' em '{nome_real}' manteve chave sem substituição.")
                vals_slot.append(val_txt)
            base_sem_slots = base_sem_slots.replace(tok_d, "")
            base_exp_sem_slots = base_exp_sem_slots.replace(tok_d, "")
            opcoes_lens_slot.append([len(v) for v in vals_slot])
            opcoes_pior_slot[chave_tpl] = max(vals_slot, key=len)

        if "{" in base_sem_slots or "}" in base_sem_slots:
            raise ErroRenderizacaoPrompt(f"Prompt de '{nome_real}' manteve chave sem substituição.")

        len_base = len(base_sem_slots.strip())
        total_combos = 1
        soma_min = 0
        soma_max = 0
        for lens in opcoes_lens_slot:
            total_combos *= len(lens)
            soma_min += min(lens)
            soma_max += max(lens)

        pior_prompt = base_prog_exp
        for chave_tpl, val_pior in opcoes_pior_slot.items():
            pior_prompt = pior_prompt.replace("{" + chave_tpl + "}", val_pior)
        pior_prompt = pior_prompt.strip()
        pior_com_quiz = _injetar_bloco_quiz_condicional(pior_prompt, idioma=idioma_prog, incluir_quiz=True)

        # Pior linha contextual (Camada 1) do perfil correspondente para travar o teto <= 4.500 chars.
        perfil_cal = "en_ca" if idioma_prog == "en" else "pt_br"
        bloco_cal = ((dados_din.get("contexto_calendario") or {}).get(perfil_cal)) or {}
        cands_ctx = []
        if isinstance(bloco_cal, dict):
            for k_sim in ("estreia_temporada_ano_novo", "estreia_temporada", "edicao_redonda"):
                if bloco_cal.get(k_sim):
                    cands_ctx.append(
                        _expandir_template_contexto_dia(bloco_cal[k_sim], temporada=10, ano=2027, edicao=1000)
                    )
            for k_grp in ("fixos", "moveis", "dias_semana"):
                grp_c = bloco_cal.get(k_grp)
                if isinstance(grp_c, dict):
                    cands_ctx.extend(
                        _expandir_template_contexto_dia(v, temporada=10, ano=2027, edicao=1000)
                        for v in grp_c.values()
                        if v
                    )
        pior_linha_ctx = max(cands_ctx, key=len) if cands_ctx else ""
        pior_com_quiz_e_ctx = _injetar_bloco_contexto_dia(pior_com_quiz, linha_contexto=pior_linha_ctx)

        resumo[nome_real] = {
            "min": len_base + soma_min,
            "max": len_base + soma_max,
            "max_expandido": len(pior_prompt),
            "max_expandido_com_quiz": len(pior_com_quiz),
            "max_expandido_com_quiz_e_contexto": len(pior_com_quiz_e_ctx),
            "combos": total_combos,
            "pior_prompt": pior_prompt,
        }
    if usar_cache_sessao and chave_sha is not None:
        with _LOCK_CACHE_VALIDACAO_PROMPTS:
            _STATS_CACHE_VALIDACAO_PROMPTS["misses"] += 1
            _CACHE_VALIDACAO_COMBINACOES[chave_sha] = copy.deepcopy(resumo)
    return resumo


def salvar_prompt_edicao(
    nome_programa,
    pasta_saida,
    nome_arquivo_md,
    caminho_template=None,
    caminho_programas=None,
    sufixo=None,
    base_dir=None,
    caminho_dinamicas=None,
    caminho_historico_dinamicas=None,
    persistir_dinamicas=True,
    mega_edicao=False,
    dinamicas_forcadas=None,
    rng=None,
    numero_edicao=None,
    temporada=None,
    data_ref=None,
    md_texto="",
    incluir_quiz=None,
):
    """Renderiza e grava o prompt junto ao arquivo da edição sem usar extensão `.md` para não interferir no histórico."""
    if numero_edicao is None or temporada is None:
        _, temp_arq, num_arq = config.parsear_nome_edicao_arquivo(str(nome_arquivo_md or ""))
        if temporada is None and temp_arq is not None:
            temporada = temp_arq
        if numero_edicao is None and num_arq is not None:
            numero_edicao = num_arq
    if numero_edicao is None:
        m_ed = re.search(r"#(\d+)", Path(str(nome_arquivo_md or "")).stem)
        if m_ed:
            numero_edicao = int(m_ed.group(1))
    if data_ref is None:
        data_ref = datetime.date.today()

    prompt_texto, _ = renderizar_prompt_programa(
        nome_programa,
        caminho_template=caminho_template,
        caminho_programas=caminho_programas,
        obrigar_cadastro=False,
        base_dir=base_dir,
        caminho_dinamicas=caminho_dinamicas,
        caminho_historico_dinamicas=caminho_historico_dinamicas,
        persistir_dinamicas=persistir_dinamicas,
        mega_edicao=mega_edicao,
        dinamicas_forcadas=dinamicas_forcadas,
        rng=rng,
        retornar_metadados=True,
        numero_edicao=numero_edicao,
        temporada=temporada,
        nome_arquivo_md=nome_arquivo_md,
        data_ref=data_ref,
        md_texto=md_texto,
        incluir_quiz=incluir_quiz,
    )
    if not prompt_texto:
        return None, ""

    # Validação ativa para nunca enviar placeholder literal de vinheta em geração real para o NotebookLM.
    sobraram_vinheta = encontrar_placeholders_vinheta(prompt_texto)
    if sobraram_vinheta:
        logger.error(
            f"[bold red]✖ Prompt de '{escape(str(nome_programa))}' manteve placeholder(s) de vinheta sem substituição: "
            f"{escape(', '.join(sobraram_vinheta))}[/bold red]"
        )

    sufixo_limpo = (sufixo if sufixo is not None else config.PROMPT_SAIDA_SUFIXO) or ".prompt.txt"
    pasta = Path(pasta_saida)
    caminho_prompt = pasta / f"{Path(nome_arquivo_md).stem}{sufixo_limpo}"
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        caminho_prompt.write_text(prompt_texto + "\n", encoding="utf-8")
    except Exception as exc:
        msg = f"Falha ao gravar arquivo de prompt em '{caminho_prompt}': {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc

    log_detalhe.info(
        f"[green]🎙 Prompt salvo:[/green] [bold]{escape(str(caminho_prompt))}[/bold] "
        f"[dim]({len(prompt_texto):,} caracteres)[/dim]"
    )
    return caminho_prompt, prompt_texto


def limpar_arquivos_temporarios(
    pasta,
    sufixo,
    modo_lote=True,
    programas_atuais=None,
    hoje=None,
    rotulo="arquivo(s)",
):
    """Remove arquivos antigos de uma pasta temporária (tudo em lote; dias anteriores e programa atual no modo avulso)."""
    pasta_p = Path(pasta)
    if not pasta_p.exists():
        return []

    sufixo_low = sufixo.lower()
    data_hoje = hoje or datetime.date.today()
    chaves_atuais = {
        _normalizar_chave_programa(prog)
        for prog in (programas_atuais or [])
        if _normalizar_chave_programa(prog)
    }

    removidos = []
    try:
        candidatos = [p for p in pasta_p.iterdir() if p.is_file() and p.name.lower().endswith(sufixo_low)]
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Não foi possível listar arquivos temporários em '{escape(str(pasta_p))}': {escape(str(exc))}[/yellow]")
        return removidos

    for arq in candidatos:
        deve_remover = False
        if modo_lote:
            deve_remover = True
        else:
            try:
                data_arq = datetime.date.fromtimestamp(arq.stat().st_mtime)
            except Exception:
                data_arq = None
            if data_arq is not None and data_arq < data_hoje:
                deve_remover = True
            else:
                nome_sem_sufixo = arq.name[: -len(sufixo)] if arq.name.lower().endswith(sufixo_low) else arq.stem
                if _normalizar_chave_programa(nome_sem_sufixo) in chaves_atuais:
                    deve_remover = True

        if not deve_remover:
            continue
        try:
            arq.unlink(missing_ok=True)
            removidos.append(arq)
        except Exception as exc:
            logger.warning(f"[yellow]⚠ Falha ao remover arquivo antigo '{escape(str(arq))}': {escape(str(exc))}[/yellow]")

    if removidos:
        escopo = "lote completo" if modo_lote else "avulso (dias anteriores/programa atual)"
        log_detalhe.info(f"[dim]🧹 Limpeza em {escape(str(pasta_p))} ({escopo}): {len(removidos)} {rotulo} removido(s)[/dim]")
    return removidos


def limpar_pasta_prompts_temporarios(
    pasta_prompts,
    modo_lote=True,
    programas_atuais=None,
    sufixo=None,
    hoje=None,
):
    """Limpa `temp_prompts/` antes de gravar novos arquivos (tudo em lote; apenas dias anteriores e o próprio programa no modo avulso)."""
    sufixo_limpo = (sufixo if sufixo is not None else config.PROMPT_SAIDA_SUFIXO) or ".prompt.txt"
    return limpar_arquivos_temporarios(
        pasta_prompts,
        sufixo_limpo,
        modo_lote=modo_lote,
        programas_atuais=programas_atuais,
        hoje=hoje,
        rotulo="prompt(s)",
    )
