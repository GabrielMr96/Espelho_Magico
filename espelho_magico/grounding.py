"""Verificação cirúrgica de vínculos de entidades com Google Search (Gemini API, fail-open).

Atua exclusivamente sobre nomes próprios ambíguos (ex.: atletas ou técnicos sem
`(Clube)` explícito por perto), consultando o vínculo atual na data da edição e
injetando apenas `(Clube/Equipe)` de forma determinística no Markdown sem
reescrever texto, números, links ou estrutura.
"""
import datetime
import email.utils
import json
import os
from pathlib import Path
import re
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote_plus

from google import genai
from google.genai import types

import requests

from . import config
from .llm import GerenciadorGemini
from .log import escape, log_detalhe, logger

_RE_SECOES_IGNORADAS = re.compile(
    r"^\s*(?:RESULTADOS\s+RECENTES|Agenda(?:\s+d[aeo]\s+\S+|\s+Econ[ôo]mica|\s+de\s+Mercado)?|"
    r"Fechamento\s+de\s+Mercado|Panorama\s+de\s+Mercado|Markets|Cota[çc][õo]es|"
    r"Em\s+Alta\s+e\s+Em\s+Baixa|Indicadores(?:\s+Econ[ôo]micos)?|"
    r"Aspas\s+do\s+Dia|Enquete\s+do\s+Dia|Daily\s+Poll|"
    r"Voz\s+dos\s+Ouvintes|Listener\s+Feedback)\b",
    re.I,
)
_PARTICULAS_NOME = r"(?:da|de|do|dos|das|del|della|di|du|van|von|la|las|los)"
_NOME_PESSOA_COMPOSTO = (
    rf"[A-ZÀ-Ý][A-Za-zÀ-ÿ']{{1,}}"
    rf"(?:\s+{_PARTICULAS_NOME}\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{{1,}}|\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{{1,}})+"
)
_RE_CARGO_ESPORTIVO = re.compile(
    rf"\b(?:goleir[oa]|zagueir[oa]|atacante|meia(?:-atacante)?|volante|lateral|"
    rf"artilheir[oa]|t[ée]cnic[oa]|treinador(?:a)?|executivo\s+de\s+futebol|"
    rf"coordenador(?:\s+ofensivo|\s+defensivo)?|jogador(?:a)?|atleta|piloto)\s+"
    rf"(?:\*\*|\*)?([A-ZÀ-Ý][A-Za-zÀ-ÿ']{{1,}}(?:\s+{_PARTICULAS_NOME}\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{{1,}}|\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{{1,}})*)"
    r"(?![A-Za-zÀ-ÿ0-9_-])",
    re.U,
)
_RE_NOME_COMPOSTO = re.compile(
    rf"(?<![A-Za-zÀ-ÿ0-9_-])({_NOME_PESSOA_COMPOSTO})(?![A-Za-zÀ-ÿ0-9_-])",
    re.U,
)
_RE_NOME_DESTAQUE = re.compile(
    r"(?<![A-Za-zÀ-ÿ0-9_-])(?:\*\*|\*)([A-ZÀ-Ý][A-Za-zÀ-ÿ']{2,})(?:\*\*|\*)(?![A-Za-zÀ-ÿ0-9_-])",
    re.U,
)
_RE_NOME_COM_VINCULO = re.compile(
    rf"(?<![A-Za-zÀ-ÿ0-9_-])"
    rf"([A-ZÀ-Ý][A-Za-zÀ-ÿ']{{2,}}(?:\s+{_PARTICULAS_NOME}\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{{1,}}|\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{{1,}})*)"
    r"(?=(?:\*\*|\*)?\s*\([^)\n]{2,55}\))",
    re.U,
)
_RE_NOME_COMPOSTO_COM_VINCULO = re.compile(
    rf"(?<![A-Za-zÀ-ÿ0-9_-])({_NOME_PESSOA_COMPOSTO})(?=(?:\*\*|\*)?\s*\([^)\n]{{2,55}}\))",
    re.U,
)
_RE_GATILHO_POLITICA = re.compile(
    r"\b(?:[Mm]inistr[oa]s?|[Ss]ecret[áa]ri[oa]s?|[Gg]overnador(?:a)?|[Pp]refeit[oa]|[Pp]remi[êe]|"
    r"[Ss]enador(?:a)?(?:\s+da\s+[Rr]ep[úu]blica)?|[Dd]eputad[oa](?:\s+(?:federal|estadual))?|[Vv]ereador(?:a)?|"
    r"[Pp]rimeir[oa]-[Mm]inistr[oa]|"
    r"[Pp]residente\s+d[oa]\s+(?:[Bb]anco\s+[Cc]entral|BC|[Cc][âa]mara|[Ss]enado|STF|[Rr]ep[úu]blica)|"
    r"[Ll][íi]der\s+d[oa]\s+(?:[Gg]overno|[Oo]posi[cç][ãa]o|PL|PT|MDB|PSD|Uni[ãa]o|PP)|"
    r"[Cc]hanceler|[Pp]rocurador(?:-geral)?|"
    r"[Tt]reasury\s+[Ss]ecretary|[Ss]ecretary\s+of\s+(?:[Ss]tate|[Tt]reasury|[Dd]efense)|"
    r"[Pp]rime\s+[Mm]inister|[Gg]overnor|[Ss]peaker|[Ff]ed\s+[Cc]hair(?:man)?|[Ff]ederal\s+[Rr]eserve\s+[Cc]hair)\b"
    r"(?:\s+(?:da|de|do|dos|das)\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{2,}(?:\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{2,})?)?"
    rf"(?:\s*,|\s*:)?\s+(?:\*\*|\*)?({_NOME_PESSOA_COMPOSTO})(?![A-Za-zÀ-ÿ0-9_-])",
    re.U,
)
_RE_GATILHO_CORPORATIVO = re.compile(
    r"\b(?:CEO|CFO|CTO|COO|[Cc]hief\s+[Ee]xecutive(?:\s+[Oo]fficer)?|"
    r"[Pp]residente\s+d[ao]\s+[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9&.\-]{1,}(?:\s+[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9&.\-]{1,}){0,2}|"
    r"[Dd]iretor(?:-executivo|a-executiva)?\s+d[ao]\s+[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9&.\-]{1,}|"
    r"[Cc]ofundador(?:a)?(?:\s+d[ao]\s+[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9&.\-]{1,})?|"
    r"[Ff]undador(?:a)?(?:\s+d[ao]\s+[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9&.\-]{1,})?|"
    r"[Cc]omandad[oa]\s+por|[Cc]ontrolad[oa]\s+por|[Ll]iderad[oa]\s+por|"
    r"[Ff]ounder(?:\s+of\s+[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9&.\-]{1,})?|"
    r"[Cc]ofounder(?:\s+of\s+[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9&.\-]{1,})?|"
    r"[Ll]ed\s+by|[Hh]eaded\s+by)\b"
    r"(?:\s+(?:da|de|do|das|dos)\s+[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9&.\-]{1,}(?:\s+[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9&.\-]{1,}){0,2})?"
    rf"(?:\s*,|\s*:)?\s+(?:\*\*|\*)?({_NOME_PESSOA_COMPOSTO})(?![A-Za-zÀ-ÿ0-9_-])",
    re.U,
)

_STOPWORDS_INICIO = {
    "a", "as", "o", "os", "um", "uma", "no", "na", "nos", "nas", "em", "de", "do", "da", "dos", "das",
    "com", "por", "para", "pelo", "pela", "mas", "porém", "entretanto", "apesar", "além", "entre",
    "já", "ainda", "agora", "hoje", "ontem", "amanhã", "aqui", "lá", "mais", "menos", "muito",
    "se", "ou", "e", "quando", "enquanto", "como", "segundo", "após", "antes", "depois",
    "curiosamente", "sinceramente", "infelizmente", "felizmente", "finalmente", "no entanto",
    "sobre", "contra", "durante", "entre", "desde", "rumo", "sem", "segundo", "conforme",
    "the", "in", "on", "at", "by", "for", "with", "from", "after", "before", "while", "if",
}

_ENTIDADES_NAO_PESSOA = {
    "palmeiras", "gremio", "grêmio", "flamengo", "cruzeiro", "botafogo", "santos", "vasco",
    "corinthians", "athletico", "atletico", "atletico mg", "athletico pr", "bahia", "fortaleza",
    "internacional", "sao paulo", "são paulo", "fluminense", "bragantino", "mirassol", "juventude",
    "real madrid", "barcelona", "manchester united", "manchester city", "aston villa", "liverpool",
    "bayern de munique", "slavia praga", "club brugge", "al ahly", "alianza lima", "psg",
    "toluca", "mamelodi sundowns", "los angeles chargers", "seattle seahawks", "dallas cowboys",
    "boston celtics", "atlanta hawks", "san antonio spurs", "memphis grizzlies", "newcastle",
    "libertadores", "copa do brasil", "brasileirao", "brasileirão", "campeonato brasileiro",
    "champions league", "conference league", "uefa conference league", "premier league", "intercontinental",
    "supercopa de juniores", "torneo clausura", "torneo finalizacao", "torneo finalización", "copa america", "copa américa",
    "serie a", "série a", "serie b", "série b", "superliga feminina", "superliga masculina",
    "mundial de clubes", "nba cup", "copinha feminina", "paulista", "carioca", "gaucho",
    "brasilia", "brasília", "brasil", "mexico", "méxico", "doha", "globo", "sbt", "tnt",
    "hbo max", "sportv", "espn", "cazetv", "prime video", "youtube", "facebook", "instagram",
    "verdao", "verdão", "timao", "timão", "tia leila", "tour de manchetes", "agenda do dia",
    "aspas do dia", "resultados recentes", "central do caos", "gol contra", "datafut", "catar",
    "vila belmiro", "maracana", "maracanã", "morumbi", "allianz parque", "neo quimica arena", "beira rio",
    "sao paulo futebol clube", "são paulo futebol clube",
    "paris saint-germain", "paris saint germain", "orlando city", "copa intercontinental",
    "minerio de ferro", "minério de ferro", "cafe arabica", "café arábica",
    "crescimento do setor de servicos", "crescimento do setor de serviços",
    "nota editorial", "janeiro", "fevereiro", "marco", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
    "banco central", "estados unidos", "reino unido", "uniao europeia", "união europeia",
    "ministerio da fazenda", "ministério da fazenda", "camara dos deputados", "senado federal",
    "supremo tribunal federal", "wall street", "silicon valley", "vale do silicio",
    "banco do brasil", "mercado livre", "casa branca", "white house",
    "openai", "anthropic", "google", "microsoft", "apple", "meta", "amazon", "nvidia", "tesla", "netflix",
    "petrobras", "vale", "itau", "itaú", "bradesco", "nubank", "btg", "btg pactual",
    "partido liberal", "partido dos trabalhadores", "uniao brasil", "união brasil",
    "movimento democratico brasileiro", "partido social democratico",
    "partido da social democracia brasileira", "partido progressista", "progressistas",
    "republicanos", "podemos", "psol", "partido socialismo e liberdade",
    "partido democratico trabalhista", "partido socialista brasileiro", "partido novo",
    "avante", "solidariedade", "rede sustentabilidade", "cidadania", "pcdob",
    "partido comunista do brasil", "pl", "pt", "mdb", "psd", "psdb", "pp", "pdt", "psb", "prd",
    "republican party", "democratic party", "liberal party", "conservative party",
    "new democratic party", "labour party", "green party", "bloc quebecois",
}

_PARTIDOS_POLITICOS_BLOQUEADOS = {
    "partido liberal", "partido dos trabalhadores", "uniao brasil",
    "movimento democratico brasileiro", "partido social democratico",
    "partido da social democracia brasileira", "partido progressista", "progressistas",
    "republicanos", "podemos", "psol", "partido socialismo e liberdade",
    "partido democratico trabalhista", "partido socialista brasileiro", "partido novo",
    "avante", "solidariedade", "rede sustentabilidade", "cidadania", "pcdob",
    "partido comunista do brasil", "pl", "pt", "mdb", "psd", "psdb", "pp", "pdt", "psb", "prd",
    "republican party", "democratic party", "liberal party", "conservative party",
    "new democratic party", "labour party", "green party", "bloc quebecois",
}

_PAISES_E_SELECOES = {
    "coreia do norte", "coreia do sul", "el salvador", "filipinas", "camaroes",
    "brasil", "argentina", "uruguai", "paraguai", "chile", "colombia", "equador",
    "peru", "bolivia", "venezuela", "mexico", "estados unidos", "canada",
    "espanha", "franca", "alemanha", "italia", "inglaterra", "portugal", "holanda",
    "paises baixos", "belgica", "croacia", "suica", "austria", "dinamarca",
    "suecia", "noruega", "polonia", "servia", "ucrania", "russia", "turquia",
    "grecia", "escocia", "pais de gales", "irlanda", "japao", "china", "australia",
    "nova zelandia", "marrocos", "senegal", "nigeria", "egito", "gana", "ghana",
    "costa do marfim", "tunisia", "argelia", "africa do sul", "angola",
    "arabia saudita", "catar", "qatar", "ira", "iraque", "israel", "india",
    "indonesia", "costa rica", "panama", "honduras", "guatemala", "jamaica",
    "haiti", "cuba", "republica dominicana", "islandia", "finlandia", "hungria",
    "republica tcheca", "eslovaquia", "romenia", "bulgaria", "eslovenia", "bosnia",
    "albania", "georgia", "cabo verde", "guine", "mali", "congo", "quenia",
    "curacao", "uzbequistao", "jordania",
    "north korea", "south korea", "philippines", "cameroon", "united states",
    "united kingdom", "france", "germany", "spain", "italy", "england",
    "netherlands", "belgium", "croatia", "switzerland", "sweden", "norway",
    "denmark", "poland", "turkey", "japan", "morocco", "ivory coast",
    "south africa", "saudi arabia", "new zealand", "czech republic",
}

_AGENCIAS_ORGAOS_BLOQUEADOS = {
    "csis", "canadian security intelligence service", "cia", "fbi", "nsa", "mi5", "mi6",
    "mossad", "abin", "policia federal", "receita federal", "banco central", "bc",
    "ibge", "ipea", "anatel", "anvisa", "aneel", "anac", "anp", "cvm", "cade", "inss",
    "stf", "stj", "tse", "tcu", "mpf", "pgr", "agu", "onu", "un", "otan", "nato",
    "oms", "who", "fmi", "imf", "omc", "wto", "ocde", "oecd", "sec", "ftc", "fda",
    "fcc", "doj", "pentagono", "pentagon", "kremlin", "congresso nacional",
    "parlamento europeu", "comissao europeia", "fifa", "conmebol", "uefa", "cbf",
    "nba", "nfl", "nhl", "mlb", "coi", "ioc", "wada",
}

_TERMOS_NAO_PESSOA_CONTAIN = {
    "minerio", "ferro", "cafe", "arabica", "robusta", "petroleo", "brent", "wti",
    "ouro", "prata", "cobre", "aluminio", "niquel", "soja", "milho", "trigo",
    "acucar", "algodao", "cacau", "celulose", "litio", "uranio", "carvao",
    "crescimento", "setor", "servicos", "industria", "comercio", "varejo",
    "inflacao", "deflacao", "juros", "selic", "ipca", "igpm", "inpc",
    "pib", "gdp", "cpi", "ppi", "pmi", "payroll", "ibovespa", "ifix", "nasdaq",
    "dolar", "euro", "iene", "libra", "yuan", "bitcoin", "ethereum", "cripto",
    "indice", "indicador", "taxa", "balanca", "superavit", "deficit",
    "orcamento", "divida", "emprego", "desemprego", "producao", "vendas",
    "exportacao", "importacao", "credito", "mercado", "bolsa", "fundo",
    "acoes", "titulo", "titulos", "tesouro", "copom", "fomc",
    "copa", "taca", "liga", "torneio", "campeonato", "premio", "festival",
    "rodada", "etapa", "intercontinental",
    "partido", "coligacao", "federacao", "bancada", "legenda",
    "associacao", "sindicato", "conselho", "instituto", "fundacao",
    "comissao", "ministerio", "secretaria", "tribunal", "prefeitura",
    "party", "coalition", "parliament", "senate",
}

_VINCULOS_GENERICOS_BLOQUEADOS = {
    "commodity", "commodity agricola", "commodity energetica", "commodity metalica",
    "commodity mineral", "commodities", "indicador", "indicador economico",
    "indicador macroeconomico", "indice", "indice economico", "indice financeiro",
    "indice de mercado", "indice de acoes", "moeda", "ativo", "ativo financeiro",
    "acao", "acoes", "criptomoeda", "criptoativo", "taxa", "taxa de juros",
    "metal", "metal precioso", "fundo", "etf", "setor", "setor economico",
    "economic indicator", "stock index", "currency", "financial asset",
    "cryptocurrency", "asset", "index", "stock",
    "partido politico", "political party", "legenda partidaria", "sigla partidaria",
    "associacao", "instituicao",
    # Rótulos genéricos de tipo/categoria (EN/PT) — jamais devem anotar empresas, times, sindicatos ou canais
    "company", "union", "team", "youtube channel", "corporation", "organization",
    "organisation", "brand", "channel", "media", "government", "agency", "startup",
    "podcast", "newsletter", "website", "platform", "app", "sports team",
    "national team", "soccer team", "football team", "labor union", "labour union",
    "automaker", "retailer", "tech company", "media company",
    "empresa", "sindicato", "time", "equipe", "clube", "canal", "canal do youtube",
    "corporacao", "organizacao", "marca", "midia", "governo", "agencia",
    "plataforma", "veiculo", "portal", "montadora",
    "product", "device", "produto", "pessoa",
    "competicao de futebol", "competicao da uefa", "world surf league", "liga de futebol",
}

_PROMPT_SISTEMA_GROUNDING = (
    "Você é um verificador cirúrgico de vínculos atuais de entidades esportivas/profissionais.\n"
    "TAREFA ÚNICA: usando o Google Search, confirme qual é o clube, seleção, cargo atual ou organização ATUAL "
    "(na data de referência informada) de cada PESSOA listada.\n"
    "REGRAS RÍGIDAS:\n"
    "1. Responda EXCLUSIVAMENTE um objeto JSON válido neste formato exato:\n"
    '{"entidades": [{"nome": "...", "vinculo": "...", "confianca": "alta|media|baixa"}]}\n'
    "2. NÃO reescreva texto, NÃO resuma notícias e NÃO adicione fatos extras.\n"
    "3. NUNCA inclua partidos políticos isolados (ex.: Partido Liberal, PT, MDB) ou instituições como entidade — "
    "apenas PESSOAS com seu vínculo atual; em política, priorize SEMPRE o cargo ATUAL na data da edição "
    "(ex.: prefeito atual em vez de ex-vereador) seguido do partido se confirmado (ex.: 'Senador da República — União Brasil').\n"
    "4. Sempre que a busca confirmar o vínculo atual na data da edição, retorne confianca='alta' e 'vinculo' preenchido; "
    "só use 'media' ou 'baixa' se houver dúvida real ou fontes contraditórias.\n"
    "5. O campo 'nome' deve reproduzir exatamente o nome solicitado e 'vinculo' deve ser curto e objetivo "
    "(ex.: 'Grêmio', 'Palmeiras', 'Senador da República — União Brasil', 'Ministro da Fazenda')."
)


def _norm(texto):
    sem_acento = "".join(
        ch for ch in unicodedata.normalize("NFKD", (texto or "").strip().lower())
        if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", sem_acento).strip()


def grounding_entidades_desativado():
    """Kill-switch operacional por variável de ambiente."""
    val = os.environ.get("DESATIVAR_GROUNDING_ENTIDADES", "")
    return val.strip().lower() in ("1", "true", "sim", "yes", "s")


def programa_habilitado_grounding(programa, programas_habilitados=None):
    """Retorna True se o programa informado estiver habilitado para grounding."""
    alvo = _norm(programa)
    if not alvo:
        return False
    lista = programas_habilitados if programas_habilitados is not None else config.GROUNDING_ENTIDADES_PROGRAMAS
    return any(_norm(p) == alvo for p in (lista or []))


def obter_perfil_grounding(programa, perfis=None):
    """Retorna o perfil de gatilhos (`esportes`, `politica_macro` ou `corporativo_tech`) do programa."""
    alvo = _norm(programa)
    mapa = perfis if perfis is not None else getattr(config, "GROUNDING_ENTIDADES_PERFIS", {})
    for k, v in (mapa or {}).items():
        if _norm(k) == alvo and v in ("esportes", "politica_macro", "corporativo_tech"):
            return v
    if "gol contra" in alvo or "sport" in alvo:
        return "esportes"
    if "boletim" in alvo or "dispatch" in alvo:
        return "politica_macro"
    if any(x in alvo for x in ("fechamento", "ata de reuni", "alucin")):
        return "corporativo_tech"
    return "esportes"


def _paises_e_orgaos_dinamicos():
    extras_paises = {_norm(x) for x in (getattr(config, "GROUNDING_PAISES_BLOQUEADOS_EXTRAS", None) or ()) if _norm(x)}
    extras_org = {_norm(x) for x in (getattr(config, "GROUNDING_NAO_PESSOAS_EXTRAS", None) or ()) if _norm(x)}
    return (_PAISES_E_SELECOES | extras_paises), (_AGENCIAS_ORGAOS_BLOQUEADOS | extras_org)


def _eh_partido_ou_instituicao(nome):
    """Retorna True se o nome for partido político, país/seleção ou órgão/instituição não-pessoa."""
    norm = _norm(nome)
    if not norm:
        return True
    paises, orgaos = _paises_e_orgaos_dinamicos()
    if norm in _PARTIDOS_POLITICOS_BLOQUEADOS or norm in paises or norm in orgaos:
        return True
    if re.match(
        r"^(?:partido|coliga[cç][aã]o|federa[cç][aã]o|bancada|associa[cç][aã]o|sindicato|"
        r"minist[eé]rio|secretaria|conselho|instituto|funda[cç][aã]o|tribunal|prefeitura|"
        r"ag[eê]ncia|servi[cç]o|sele[cç][aã]o|rep[úu]blica|confedera[cç][aã]o|pol[ií]cia|"
        r"party|coalition|parliament|senate|agency|bureau|department|republic|kingdom)\b",
        norm,
    ):
        return True
    if re.search(
        r"\b(?:intelligence\s+service|security\s+service|security\s+intelligence|"
        r"servi[cç]o\s+de\s+intelig[eê]ncia|receita\s+federal|pol[ií]cia\s+federal|"
        r"banco\s+central|office\s+of|national\s+team|sele[cç][aã]o)\b",
        norm,
    ):
        return True
    return False


def _eh_candidato_pessoa_valido(nome):
    limpo = re.sub(r"\s+", " ", (nome or "").strip())
    if len(limpo) < 3 or len(limpo) > 45:
        return False
    if re.fullmatch(r"[A-Z]{2,6}", limpo):
        return False
    if _eh_partido_ou_instituicao(limpo):
        return False
    norm = _norm(limpo)
    if norm in _ENTIDADES_NAO_PESSOA:
        return False
    tokens = norm.split()
    if not tokens or len(tokens) > 4:
        return False
    if tokens[0] in _STOPWORDS_INICIO or tokens[-1] in _STOPWORDS_INICIO:
        return False
    if any(t in _TERMOS_NAO_PESSOA_CONTAIN for t in tokens):
        return False
    if re.search(r"\b(?:futebol clube|esporte clube|sport club|estadio|arena|vila|clube)\b", norm):
        return False
    if any(t.isdigit() for t in tokens):
        return False
    if len(tokens) == 1 and len(tokens[0]) < 4:
        return False
    return True


def _spans_parenteses(texto):
    """Retorna intervalos `(inicio, fim)` de trechos delimitados por parênteses na linha."""
    spans = []
    ini = None
    prof = 0
    for idx, ch in enumerate(texto or ""):
        if ch == "(":
            if prof == 0:
                ini = idx
            prof += 1
        elif ch == ")" and prof > 0:
            prof -= 1
            if prof == 0 and ini is not None:
                spans.append((ini, idx + 1))
                ini = None
    if prof > 0 and ini is not None:
        spans.append((ini, len(texto)))
    return spans


def _esta_em_spans(inicio, fim, spans):
    return any(ps <= inicio < pe or ps < fim <= pe for ps, pe in spans)


def _vinculo_redundante_ou_autoreferencial(nome, vinculo):
    """Descarta vínculos que repetem/contêm o próprio nome (ex.: Paris Saint -> Paris Saint-Germain)."""
    n_sp = re.sub(r"[^a-z0-9]+", " ", _norm(nome)).strip()
    v_sp = re.sub(r"[^a-z0-9]+", " ", _norm(vinculo)).strip()
    if not n_sp or not v_sp:
        return True
    return v_sp in n_sp or n_sp in v_sp


def _eh_vinculo_generico_bloqueado(vinculo):
    """Bloqueia rótulos genéricos de categoria/liga (Commodity, Indicador, Company, NBA Player, aposto longo...)."""
    try:
        v_norm = re.sub(r"[^a-z0-9]+", " ", _norm(vinculo)).strip()
        if not v_norm:
            return True
        extras = {
            re.sub(r"[^a-z0-9]+", " ", _norm(x)).strip()
            for x in (
                list(getattr(config, "GROUNDING_VINCULOS_GENERICOS_EXTRAS", None) or ())
                + list(getattr(config, "GROUNDING_VINCULOS_GENERICOS_IGNORAR", None) or ())
                + list(getattr(config, "CONSOLIDACAO_PADROES_TAGS_ENTIDADE_VAZADAS", None) or ())
            )
            if _norm(x)
        }
        if v_norm in _VINCULOS_GENERICOS_BLOQUEADOS or v_norm in extras:
            return True
        if re.match(
            r"^(?:commodity|commodities|indicador(?:\s+econ[oô]mico|\s+macroecon[oô]mico)?|"
            r"[ií]ndice(?:\s+econ[oô]mico|\s+financeiro|\s+de\s+\w+)?|economic\s+indicator|stock\s+index|"
            r"youtube\s+channel|canal\s+do\s+youtube|sports?\s+team|national\s+team|"
            r"(?:soccer|football)\s+team|labou?r\s+union|tech\s+company|media\s+company|"
            r"competi[cç][aã]o\s+(?:de|da|do)\b|liga\s+de\s+futebol\b|"
            r"(?:dardos|darts|tenis|tennis|boxe|boxing|surfe|surf|golfe|golf|skate|xadrez|chess|"
            r"atletismo|natacao|ciclismo|esgrima|judo|ginastica|sinuca|snooker)(?:\s+profissional|\s+professional)?$|"
            r"(?:atleta|jogador|jogadora|tenista|piloto|lutador|lutadora|esportista)\s+profissional$|"
            r"professional\s+(?:darts|tennis|boxer|player|athlete|golfer|surfer)\b)",
            v_norm,
        ):
            return True
        # Rejeita apostos descritivos longos (ex.: 'Proprietária da franquia da NBA em Las Vegas').
        pats_aposto = getattr(config, "CONSOLIDACAO_PREFIXOS_APOSTO_PARENTETICO_REDUNDANTE", None) or ()
        if len(v_norm.split()) >= 4 and not re.match(r"^(?:ex|former)\s+", v_norm):
            for pat in pats_aposto:
                try:
                    if re.match(pat, str(vinculo or "").strip(), re.I):
                        return True
                except re.error:
                    continue
        return False
    except Exception:
        return False


def _eh_nome_unico_ambiguo(nome):
    """Identifica prenomes únicos configuráveis (ex.: 'Robert', 'Arthur', 'Dudu') sujeitos a homônimo."""
    n_limpo = re.sub(r"\s+", " ", str(nome or "").strip())
    if not n_limpo:
        return False
    lista_cfg = {
        _norm(x) for x in (getattr(config, "GROUNDING_NOMES_UNICOS_AMBIGUOS", None) or ()) if _norm(x)
    }
    return _norm(n_limpo) in lista_cfg


def remover_rotulos_genericos_entidades(markdown):
    """Remove rótulos parentéticos genéricos de categoria (`(Company)`, `(Union)`, `(Team)`, `(YouTube Channel)`...).

    Preserva 100% vínculos factuais reais de pessoas (ex.: `(MP for Regina-Wascana)`) e locais (`(Japan)`).
    Retorna `(markdown_limpo, rotulos_removidos)`.
    """
    if not markdown or not str(markdown).strip():
        return markdown, []

    removidos = []
    novas_linhas = []
    em_codigo = False
    rx_par = re.compile(r"[ \t]*\(([^()\n]{2,55})\)")

    for linha in str(markdown).splitlines():
        if linha.strip().startswith("```"):
            em_codigo = not em_codigo
            novas_linhas.append(linha)
            continue
        if em_codigo or "(" not in linha:
            novas_linhas.append(linha)
            continue

        spans_links = [
            (m.start(), m.end())
            for m in re.finditer(r"\[[^\]]+\]\([^)]+\)|https?://\S+|`[^`\n]+`", linha)
        ]

        def _substituir_par(match):
            if _esta_em_spans(match.start(), match.end(), spans_links):
                return match.group(0)
            if not re.search(r"[A-Za-zÀ-ÿ0-9*'\"]\s*$", linha[: match.start()]):
                return match.group(0)
            conteudo_par = re.sub(r"\s+", " ", match.group(1).strip())
            if _eh_parentese_protegido_nao_vinculo(conteudo_par):
                return match.group(0)
            if _eh_vinculo_generico_bloqueado(conteudo_par):
                removidos.append(f"({conteudo_par})")
                return ""
            return match.group(0)

        nova_l = rx_par.sub(_substituir_par, linha)
        nova_l = re.sub(r"([ \t]{2,})(?=[A-Za-zÀ-ÿ0-9])", " ", nova_l)
        novas_linhas.append(nova_l)

    return "\n".join(novas_linhas), removidos


_RE_VINCULO_PARENTETICO = re.compile(r"^\s*\(([^)\n]{2,55})\)")


def _extrair_vinculo_parentetico_atual(texto, fim_pos):
    """Extrai o vínculo parentético `(Clube)` imediatamente após a menção, se existir."""
    trecho_pos = texto[fim_pos:]
    trecho_pos_sem_enfase = re.sub(r"^(?:\*\*|\*)+", "", trecho_pos)
    m = _RE_VINCULO_PARENTETICO.match(trecho_pos_sem_enfase)
    if not m:
        return ""
    return re.sub(r"\s+", " ", m.group(1).strip())


def _limpar_links_para_varredura(linha):
    limpa = re.sub(r"https?://\S+", " ", linha or "")
    limpa = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", limpa)
    return limpa


_ESTADIOS_LOCAIS_BASE = {
    "maracana", "morumbi", "morumbis", "mineirao", "beira rio", "beira-rio",
    "mane garrincha", "castelao", "fonte nova", "vila belmiro", "allianz parque",
    "neo quimica arena", "engenhao", "nilton santos", "sao januario", "pacaembu",
    "camp nou", "santiago bernabeu", "bernabeu", "wembley", "anfield", "old trafford",
    "etihad", "san siro", "parc des princes", "azteca", "monumental", "bombonera",
    "centenario", "metlife", "sofi stadium", "hard rock stadium",
    "sao paulo", "rio de janeiro", "brasilia", "belo horizonte", "curitiba",
    "porto alegre", "salvador", "fortaleza", "recife", "goiania", "manaus", "cuiaba",
    "londres", "london", "paris", "madri", "madrid", "nova york", "new york",
    "miami", "los angeles", "toronto", "doha",
}

_RE_PARENTESE_DATA_HORA_PLACAR = re.compile(
    r"^(?:"
    r"\d{1,2}/\d{1,2}(?:/\d{2,4})?(?:\s*[-–,]?\s*\d{1,2}[h:]\d{0,2})?|"
    r"20\d{2}-\d{2}-\d{2}|"
    r"\d{1,2}\s+de\s+(?:jan(?:eiro)?|fev(?:ereiro)?|mar(?:[çc]o)?|abr(?:il)?|mai(?:o)?|"
    r"jun(?:ho)?|jul(?:ho)?|ago(?:sto)?|set(?:embro)?|out(?:ubro)?|nov(?:embro)?|dez(?:embro)?)(?:\s+de\s+20\d{2})?|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:,\s*20\d{2})?|"
    r"\d{1,2}h(?:\d{2})?(?:\s*(?:brt|utc|et|est|edt))?|"
    r"\d{1,2}:\d{2}(?:\s*(?:brt|utc|et|est|edt))?|"
    r"\d{1,3}\s*[x×-]\s*\d{1,3}(?:\s*\([^)]+\))?|"
    r"\d{1,3}(?:\+\d+)?['’]|"
    r"p[êe]naltis|prorroga[çc][aã]o|penalties|overtime"
    r")$",
    re.I,
)


def _vinculo_parentetico_nao_organizacao(vinculo):
    """Ignora parênteses numéricos, idades, moedas, datas ou praças de mercado/estatística que não são cargo/empresa."""
    v = (vinculo or "").strip()
    if not v:
        return True
    if re.fullmatch(r"[\d.,/%+\-–\s]+", v) or re.match(r"^(?:US\$|R\$|€|£|\$|20\d{2})\b", v, re.I):
        return True
    # Parênteses etários ou quantitativos curtos (ex.: '(41 anos)', '(22 anos)', '(41 years old)', '(35 jogos)').
    if re.fullmatch(
        r"(?:aos\s+)?\d{1,3}\s*(?:anos?(?:\s+de\s+idade)?|years?(?:\s+old)?|y/?o|meses|months?|dias|days?|semanas?|weeks?|jogos?|games?|partidas?|gols?|goals?|pontos?|pts?)\.?",
        v,
        re.I,
    ):
        return True
    if _RE_PARENTESE_DATA_HORA_PLACAR.match(v):
        return True
    norm_v = _norm(v)
    if norm_v in {
        "ny", "ice", "cme", "lme", "dalian", "b3", "ibge", "fgv",
        "usd", "brl", "eur", "ytd", "qoq", "yoy", "mom", "eua", "china", "brasil",
        "sp", "rj", "mg", "df", "pr", "rs", "ba", "ce", "pe", "go", "sc",
    }:
        return True
    return False


_CLUBES_OU_PARTIDOS_NAO_APELIDO = frozenset({
    "flamengo", "palmeiras", "corinthians", "sao paulo", "santos", "botafogo",
    "fluminense", "vasco", "gremio", "internacional", "cruzeiro", "atletico",
    "bahia", "fortaleza", "ceara", "vitoria", "sport", "athletico", "coritiba",
    "goias", "cuiaba", "juventude", "bragantino", "mirassol", "remo", "paysandu",
    "avai", "figueirense", "chapecoense", "criciuma", "guarani", "nautico",
    "barcelona", "real", "madrid", "liverpool", "arsenal", "chelsea", "city",
    "united", "tottenham", "newcastle", "bayern", "dortmund", "psg", "juventus",
    "milan", "inter", "napoli", "roma", "benfica", "porto", "sporting", "ajax",
    "boca", "river", "penarol", "nacional", "racing", "estudiantes", "independiente",
    "pt", "pl", "mdb", "psd", "psdb", "psb", "pdt", "psol", "pp", "novo", "uniao",
    "republicanos", "podemos", "cidadania", "avante", "solidariedade", "rede",
    "democratas", "gop", "dem", "rep",
    "google", "apple", "meta", "amazon", "microsoft", "openai", "anthropic",
    "nvidia", "tesla", "netflix", "disney", "sony", "oracle", "intel", "amd",
    "samsung", "tiktok", "spotify", "uber", "twitter", "bytedance", "huawei",
    "xiaomi", "ibm", "sap", "salesforce", "adobe", "qualcomm", "broadcom", "tsmc",
})


def _eh_parentese_origem_ex_ou_apelido_curto(
    vinculo_atual: str,
    nome: str,
    vinculo_web: str = "",
    contexto_secao: str = "",
) -> bool:
    """Silencia falso conflito web quando o parêntese no texto é origem `ex-Clube` ou apelido curto do próprio citado."""
    v = re.sub(r"\s+", " ", (vinculo_atual or "").strip())
    if not v:
        return False
    # 1) Origem de transferência com prefixo `ex-` (ex.: `Pedro Henrique (ex-Paysandu)`, `Josmar (ex-Avaí)`).
    if bool(getattr(config, "GROUNDING_SILENCIAR_CONFLITO_EX", True)):
        if re.match(r"^ex[\s\-]+[A-Za-zÀ-ÿ]", v, re.I):
            return True
    # 2) Apelido/alcunha curta na matéria do próprio clube (ex.: `Luiz Eduardo Baptista (Bap)`).
    if bool(getattr(config, "GROUNDING_SILENCIAR_CONFLITO_APELIDO", True)):
        v_norm = _norm(v)
        if (
            v_norm
            and " " not in v_norm
            and 2 <= len(v_norm) <= 12
            and re.fullmatch(r"[a-z][a-z\-]{1,11}", v_norm)
            and v_norm not in _CLUBES_OU_PARTIDOS_NAO_APELIDO
        ):
            palavras_nome = [
                _norm(p)
                for p in re.split(r"\s+", (nome or "").strip())
                if _norm(p) and _norm(p) not in {"de", "da", "do", "dos", "das", "e", "jr", "filho", "neto"}
            ]
            # Prefixo direto de algum nome/sobrenome (ex.: `Bap` de `Baptista`) ou iniciais do nome completo.
            if any(len(v_norm) >= 3 and p.startswith(v_norm) for p in palavras_nome):
                return True
            iniciais = "".join(p[0] for p in palavras_nome if p)
            if len(iniciais) >= 2 and v_norm == iniciais:
                return True
            # Alcunha curta (<= 6 chars) em matéria esportiva quando o clube web já está explícito na seção.
            v_web_norm = _norm(vinculo_web)
            ctx_norm = _norm(contexto_secao)
            if (
                bool(getattr(config, "GROUNDING_PRESERVAR_VINCULO_TEXTO", True))
                and len(v_norm) <= 6
                and v_web_norm
                and " " not in v_web_norm
                and len(v_web_norm) >= 3
                and ctx_norm
                and re.search(rf"(?<![a-z0-9]){re.escape(v_web_norm)}(?![a-z0-9])", ctx_norm)
            ):
                return True
    return False


def _eh_parentese_protegido_nao_vinculo(conteudo_par, nome_entidade=""):
    """Protege parênteses com data, horário, placar, estádio/arena, cidade ou sigla da própria entidade."""
    v = re.sub(r"\s+", " ", (conteudo_par or "").strip())
    if not v:
        return True
    if _vinculo_parentetico_nao_organizacao(v):
        return True
    norm_v = _norm(v)
    extras_locais = {_norm(x) for x in (getattr(config, "GROUNDING_ESTADIOS_LOCAIS_EXTRAS", None) or ()) if _norm(x)}
    if norm_v in (_ESTADIOS_LOCAIS_BASE | extras_locais):
        return True
    if re.search(r"\b(?:arena|est[áa]dio|stadium|parque|park|coliseu|gin[áa]sio|aut[óo]dromo|hip[óo]dromo)\b", norm_v):
        return True
    # Protege posições esportivas e rótulos de lance entre parênteses (ex.: Weverton (goleiro), gol (contra)).
    pos_prot = {_norm(x) for x in (getattr(config, "GROUNDING_POSICOES_ESPORTIVAS_PROTEGIDAS", None) or ()) if _norm(x)}
    if pos_prot:
        norm_par_limpo = re.sub(r"^(?:gol\s+|de\s+|ex[\s\-]+)", "", norm_v).strip()
        if norm_v in pos_prot or norm_par_limpo in pos_prot:
            return True
        partes_pos = [p.strip() for p in re.split(r"\s*(?:/|,|\be\b|\band\b)\s*", norm_par_limpo) if p.strip()]
        if partes_pos and all(p in pos_prot for p in partes_pos):
            return True
    if re.fullmatch(r"[A-Za-zÀ-ÿ\s.\-]{2,35},\s*[A-Z]{2}", v):
        return True
    if nome_entidade and re.fullmatch(r"[A-Z0-9]{2,8}", v):
        palavras = [p for p in re.split(r"\s+", nome_entidade.strip()) if p and p.lower() not in {"de", "da", "do", "dos", "das", "of", "the", "and", "in", "for"}]
        iniciais = "".join(p[0].upper() for p in palavras if p[0].isalpha())
        if len(iniciais) >= 2 and v.upper() == iniciais:
            return True
    return False


def extrair_entidades_ambiguas(markdown, max_entidades=None, auditar_vinculos_existentes=True, perfil="esportes"):
    """Extrai até `max_entidades` nomes próprios compatíveis com o perfil do programa (com auditoria zero-trust)."""
    if max_entidades is not None:
        limite = int(max_entidades)
    else:
        limites_perfil = getattr(config, "GROUNDING_ENTIDADES_MAX_POR_PERFIL", {}) or {}
        limite = int(limites_perfil.get(perfil) or config.GROUNDING_ENTIDADES_MAX_ENTIDADES or 25)
    if not markdown or limite <= 0:
        return []

    entidades = []
    vistas = set()
    secao_ignorada = False

    for linha_bruta in markdown.splitlines():
        linha = linha_bruta.strip()
        if not linha:
            continue
        if linha.startswith("# "):
            secao_ignorada = False
            continue
        if linha.startswith("## "):
            secao_ignorada = bool(_RE_SECOES_IGNORADAS.match(linha[3:].strip()))
            continue
        if linha.startswith("### ") or linha.startswith(">"):
            continue
        if secao_ignorada:
            continue

        varredura = _limpar_links_para_varredura(linha)
        if varredura.startswith('"') or varredura.startswith("“"):
            continue

        if perfil in ("politica_macro", "corporativo_tech"):
            eh_bullet_rotulado = bool(re.match(r"^\s*[-*•]\s+\*{0,2}[^*\n:]{2,60}:\*{0,2}\s+", varredura))
            tem_gatilho = bool(_RE_GATILHO_POLITICA.search(varredura) if perfil == "politica_macro" else _RE_GATILHO_CORPORATIVO.search(varredura))
            if eh_bullet_rotulado and not tem_gatilho:
                continue

        achados_linha = []
        if perfil == "politica_macro":
            regexes_busca = [(_RE_GATILHO_POLITICA, 1, True)]
            if auditar_vinculos_existentes:
                regexes_busca.append((_RE_NOME_COMPOSTO_COM_VINCULO, 1, False))
        elif perfil == "corporativo_tech":
            regexes_busca = [(_RE_GATILHO_CORPORATIVO, 1, True)]
            if auditar_vinculos_existentes:
                regexes_busca.append((_RE_NOME_COMPOSTO_COM_VINCULO, 1, False))
        else:
            regexes_busca = [
                (_RE_CARGO_ESPORTIVO, 1, True),
                (_RE_NOME_COMPOSTO, 1, True),
                (_RE_NOME_DESTAQUE, 1, True),
            ]
            if auditar_vinculos_existentes:
                regexes_busca.append((_RE_NOME_COM_VINCULO, 1, False))

        spans_par = _spans_parenteses(varredura)
        for rx, grp, eh_gatilho_ou_livre in regexes_busca:
            for m in rx.finditer(varredura):
                ini_g, fim_g = m.start(grp), m.end(grp)
                if _esta_em_spans(ini_g, fim_g, spans_par):
                    continue
                achados_linha.append((ini_g, fim_g, m.group(grp).strip(), eh_gatilho_ou_livre))

        achados_linha.sort(key=lambda item: (item[0], -(item[1] - item[0]), 0 if item[3] else 1))
        spans_aceitos_linha = []
        for _ini, fim, nome, eh_gatilho_ou_livre in achados_linha:
            if _esta_em_spans(_ini, fim, spans_aceitos_linha):
                continue
            if not _eh_candidato_pessoa_valido(nome):
                continue
            chave = _norm(nome)
            if chave in vistas:
                continue
            if any(v.startswith(chave + " ") or v.endswith(" " + chave) for v in vistas):
                continue
            vinculo_atual = _extrair_vinculo_parentetico_atual(varredura, fim)
            if vinculo_atual and not auditar_vinculos_existentes:
                continue
            if vinculo_atual and _vinculo_redundante_ou_autoreferencial(nome, vinculo_atual):
                vinculo_atual = ""
            if vinculo_atual and _eh_parentese_protegido_nao_vinculo(vinculo_atual, nome):
                if not eh_gatilho_ou_livre:
                    continue
                vinculo_atual = ""
            spans_aceitos_linha.append((_ini, fim))
            vistas.add(chave)
            item_entidade = {"nome": nome, "trecho": varredura[:160]}
            if vinculo_atual:
                item_entidade["vinculo_atual"] = vinculo_atual
            entidades.append(item_entidade)
            if len(entidades) >= limite:
                return entidades

    return entidades


def parsear_resposta_grounding_json(texto):
    """Extrai e valida lista `entidades` do JSON retornado pelo modelo (tolerante a cercas markdown)."""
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
    if not isinstance(dados, dict):
        return []
    itens = dados.get("entidades")
    if not isinstance(itens, list):
        return []

    saida = []
    for item in itens:
        if not isinstance(item, dict):
            continue
        nome = re.sub(r"\s+", " ", str(item.get("nome") or "").strip())
        vinculo = re.sub(r"\s+", " ", str(item.get("vinculo") or "").strip())
        conf = str(item.get("confianca") or "").strip().lower()
        papel = str(item.get("papel") or "").strip().lower()
        if not nome or conf not in ("alta", "media", "baixa"):
            continue
        item_norm = {"nome": nome, "vinculo": vinculo, "confianca": conf}
        if papel:
            item_norm["papel"] = papel
        saida.append(item_norm)
    return saida


def _selecionar_modelos_grounding(modelos=None):
    """Ordena candidatos do grounding priorizando a cadeia leve configurada em `grounding_entidades.modelos`.

    Quando o chamador informa `modelos` explicitamente (ex.: override pontual ou teste), respeita
    a ordem solicitada em vez de forçar `GROUNDING_ENTIDADES_MODELO` na posição 0.
    """
    preferido = config.GROUNDING_ENTIDADES_MODELO
    if modelos is not None:
        validos = [m for m in modelos if m and "gemma" not in m.lower()]
        return list(dict.fromkeys(validos)) if validos else ["gemini-3-flash-preview"]
    lista_cfg = list(getattr(config, "GROUNDING_ENTIDADES_MODELOS", None) or [])
    base = lista_cfg + list(config.GEMINI_MODELS or [])
    validos = [m for m in base if m and "gemma" not in m.lower()]
    if preferido:
        validos = [preferido] + [m for m in validos if m != preferido]
    if not validos:
        validos = ["gemini-3-flash-preview"]
    return list(dict.fromkeys(validos))


_STOPWORDS_EVIDENCIA_VINCULO = frozenset({
    "clube", "club", "futebol", "football", "soccer", "sport", "sports", "esporte",
    "time", "team", "selecao", "tecnico", "tecnica", "treinador", "treinadora",
    "coach", "manager", "jogador", "jogadora", "atleta", "atacante", "meia",
    "volante", "zagueiro", "goleiro", "lateral", "ponta", "centroavante", "player",
    "presidente", "president", "ministro", "ministra", "minister", "secretario",
    "secretaria", "secretary", "senador", "senadora", "senator", "governador",
    "governadora", "governor", "prefeito", "prefeita", "mayor", "deputado", "deputada",
    "ceo", "cfo", "cto", "diretor", "diretora", "director", "fundador", "fundadora",
    "founder", "atual", "current", "former", "dos", "das", "del", "las", "los",
    "the", "and", "for", "com", "sem", "por", "para", "uma", "uno", "les",
})


def _expandir_tokens_vinculo_com_aliases(vinculo):
    """Retorna tokens distintivos do vínculo acrescidos de aliases canônicos de clubes/países."""
    norm_v = re.sub(r"[-/]+", " ", _norm(vinculo))
    tokens = {
        t for t in re.findall(r"[a-z0-9]{3,}", norm_v)
        if t not in _STOPWORDS_EVIDENCIA_VINCULO
    }
    aliases_cfg = (getattr(config, "FUTEBOL", None) or {}).get("aliases_placares") or {}
    grupos_alias = {
        "psg": {"psg", "paris", "saint", "germain"},
        "eua": {"eua", "usa", "estados", "unidos", "united", "states"},
    }
    for apelido, canon in aliases_cfg.items():
        ap_n = re.sub(r"[-/]+", " ", _norm(apelido))
        ca_n = re.sub(r"[-/]+", " ", _norm(canon))
        if not ap_n or not ca_n:
            continue
        if ap_n == norm_v or ca_n == norm_v:
            tokens.update(t for t in re.findall(r"[a-z0-9]{3,}", f"{ap_n} {ca_n}") if t not in _STOPWORDS_EVIDENCIA_VINCULO)
    for ch_g, conjunto in grupos_alias.items():
        if norm_v == ch_g or ch_g in tokens or (conjunto & tokens and len(conjunto & tokens) >= 2):
            tokens.update(conjunto)
    return tokens


_SIGLAS_CONHECIDAS_EVIDENCIA_UNICA = frozenset({
    "psg", "stf", "stj", "tse", "tcu", "pgr", "agu", "cpi", "cpmi", "bc", "bcb", "cvm", "bndes",
    "ibge", "anatel", "aneel", "anvisa", "pf", "prf", "mpf", "oab", "onu", "oms", "otan", "nato",
    "fmi", "imf", "fed", "bce", "ecb", "nasa", "fda", "fcc", "ftc", "sec", "doj", "fbi", "cia",
    "nba", "nfl", "nhl", "mlb", "mls", "ufc", "f1", "fia", "atp", "wta", "pdc", "wsl", "nbb",
    "cbf", "fifa", "uefa", "conmebol", "cob", "coi", "ioc", "psv", "cska", "lask", "rb",
    "pt", "pl", "mdb", "psd", "psdb", "psol", "pdt", "pp", "pcb", "novo", "gop", "ndp",
    "ceo", "cfo", "cto", "coo", "bbc", "cnn", "cbs", "nbc", "abc", "hbo", "espn", "tsn", "cbc",
    "ibm", "amd", "arm", "sap", "byd", "bmw", "vw", "gm", "ubs", "itau", "btg", "xp",
})


def _eh_sigla_desconhecida_curta(vinculo):
    """Detecta siglas puras em caixa alta (`ATMA`, `XYZW`) fora do repertório institucional/esportivo conhecido."""
    limpo = str(vinculo or "").strip()
    if not re.match(r"^[A-Z]{3,6}$", limpo):
        return False
    return limpo.lower() not in _SIGLAS_CONHECIDAS_EVIDENCIA_UNICA


def tem_evidencia_vinculo_nas_manchetes(vinculo, manchetes_entidade):
    """Exige que ao menos 1 token distintivo do vínculo apareça nas manchetes RSS da própria entidade.

    Bloqueia contaminação cruzada em lotes JSON (ex.: atribuir 'Barcelona' a 'Gabriel Jesus'
    quando 'Barcelona' veio das manchetes de outro atleta do mesmo lote) e exige >= 2 manchetes
    independentes para siglas desconhecidas em caixa alta (ex.: `Novak Djokovic (ATMA)`).
    """
    try:
        if not vinculo or not manchetes_entidade:
            return False
        tokens_v = _expandir_tokens_vinculo_com_aliases(vinculo)
        if not tokens_v:
            return False
        # Por quê: siglas obscuras de 1 manchete isolada (ex.: 'ATMA') costumam ser evento/associação lateral, não clube/cargo.
        if _eh_sigla_desconhecida_curta(vinculo):
            sig_low = str(vinculo).strip().lower()
            hits_manchetes = 0
            for m_item in manchetes_entidade:
                toks_item = set(re.findall(r"[a-z0-9]{2,}", re.sub(r"[-/]+", " ", _norm(str(m_item or "")))))
                if sig_low in toks_item:
                    hits_manchetes += 1
            return hits_manchetes >= 2

        texto_m = " ".join(str(m or "") for m in manchetes_entidade)
        norm_m = re.sub(r"[-/]+", " ", _norm(texto_m))
        tokens_m = set(re.findall(r"[a-z0-9]{2,}", norm_m))
        # Casamento de substring controlada para siglas curtas (ex.: 'psg', 'eua', 'cbs', 'bbc').
        for tok in tokens_v:
            if tok in tokens_m:
                return True
        return False
    except Exception:
        return True


def _selecionar_modelos_leve_primeiro(modelos=None):
    """Ordena modelos priorizando `flash-lite` (ideal para JSON extrativo de manchetes RSS) e fallback `flash`."""
    cand = _selecionar_modelos_grounding(modelos)
    lites = [m for m in cand if "lite" in m.lower()]
    principais = [m for m in cand if "lite" not in m.lower()]
    return lites + principais


def _prompt_sistema_rss_por_perfil(perfil="esportes", idioma="pt"):
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    if eh_en:
        if perfil == "politica_macro":
            alvo_desc = "the person's CURRENT public office/role (and party, if confirmed in headlines)"
            exemplos = '"Minister of Finance", "Federal Reserve Chair", "Prime Minister", "Canadian Senator"'
            regra_extra = (
                "- NEVER treat political parties, countries, national teams, or government/intelligence agencies "
                "(e.g., CSIS, CIA, FBI, NATO, Liberal Party) as people — only return PEOPLE with their CURRENT role "
                "(e.g., current mayor instead of former city councilor).\n"
            )
        elif perfil == "corporativo_tech":
            alvo_desc = "the person's CURRENT company or executive role (e.g., CEO, founder, parent company)"
            exemplos = '"CEO of Anthropic", "CEO of Google", "Founder of xAI", "OpenAI"'
            regra_extra = (
                "- NEVER treat countries, agencies, or standalone commodities/indices as people.\n"
            )
        else:
            alvo_desc = "the person's CURRENT club, national team, or sports organization"
            exemplos = '"Palmeiras", "Real Madrid", "Arsenal", "Chelsea"'
            regra_extra = "- NEVER treat countries, national teams, or stadiums as people.\n"
        return (
            "You are a factual verifier of current entity affiliations based strictly on recent Google News RSS headlines "
            "provided by the user. For each name listed, analyze the recent headlines and identify "
            f"{alvo_desc} as of the edition reference date.\n"
            "Strict Rules:\n"
            "- Respond strictly in English. NEVER output Portuguese words or translations.\n"
            "- Headlines include a [YYYY-MM-DD] tag when available; ALWAYS prioritize the NEWEST headline date "
            "and never use outdated roles or teams.\n"
            "- Annotate ONLY real factual affiliations of PEOPLE (e.g., `MP for Regina-Wascana`). NEVER annotate companies, "
            "unions, sports teams, or channels, and NEVER emit generic category tags such as `Company`, `Union`, `Team`, "
            "`YouTube Channel`, `Corporation`, `Organization`, `Brand`, `Media`, `Agency`, or `Startup`.\n"
            f"{regra_extra}"
            "- Reply EXCLUSIVELY with valid JSON in this exact format:\n"
            '{"entidades": [{"nome": "Exact requested name", "vinculo": "Short English affiliation", "confianca": "alta|media|baixa"}]}\n'
            '- Keep the keys `"entidades"`, `"nome"`, `"vinculo"`, `"confianca"`, and confidence values '
            'strictly as `"alta"`, `"media"`, or `"baixa"`.\n'
            '- Use `confianca: "alta"` ONLY when headlines unambiguously confirm the current affiliation.\n'
            '- If headlines are missing, conflicting, or about an uncertain namesake, use `confianca: "baixa"` and `vinculo: ""`.\n'
            f"- Never invent facts; use concise, standard English labels (e.g., {exemplos})."
        )

    if perfil == "politica_macro":
        alvo_desc = "o cargo público ATUAL (e partido, se confirmado nas manchetes) da PESSOA"
        exemplos = '"Senador da República — União Brasil", "Ministro da Fazenda", "Presidente do BC", "Prefeito de SP"'
        regra_extra = (
            "- NUNCA trate partidos políticos isolados, países ou agências/órgãos governamentais "
            "(ex.: Partido Liberal, Coreia do Norte, CSIS, CIA) como pessoa; "
            "priorize sempre o cargo ATUAL mais recente na data de referência em vez de cargos antigos (ex.: prefeito atual vs. ex-vereador).\n"
        )
    elif perfil == "corporativo_tech":
        alvo_desc = "a empresa ou cargo executivo ATUAL (ex.: CEO, fundador, empresa controlada)"
        exemplos = '"CEO da Anthropic", "CEO da Google", "Fundador da xAI", "OpenAI"'
        regra_extra = "- NUNCA trate países, seleções ou agências governamentais como pessoa.\n"
    else:
        alvo_desc = "o clube/seleção/equipe ATUAL (diferenciando claramente técnico/treinador de jogador homônimo)"
        exemplos = '"Palmeiras", "Grêmio", "Chelsea", "Real Madrid"'
        regra_extra = (
            "- NUNCA trate países, seleções nacionais ou estádios como pessoa.\n"
            "- Se houver homônimo (ex.: técnico Luiz Felipe Scolari vs zagueiro Luiz Felipe), considere o papel citado no contexto e devolva o nome COMPLETO recebido.\n"
        )
    return (
        f"Você é um verificador factual do vínculo atual de entidades baseado nas manchetes recentes "
        f"do Google News RSS fornecidas pelo usuário. Para cada nome listado, analise as manchetes recentes e "
        f"identifique {alvo_desc} na data de referência.\n"
        "Regras:\n"
        "- Baseie-se prioritariamente nas manchetes com data `[YYYY-MM-DD]` mais recente para não usar cargo/empresa/clube antigo.\n"
        "- Anote apenas vínculos factuais reais de PESSOAS; NUNCA devolva rótulos genéricos de categoria como "
        "`Empresa`, `Company`, `Sindicato`, `Union`, `Time`, `Team`, `Canal`, `YouTube Channel`, `Agência` ou `Startup`.\n"
        f"{regra_extra}"
        "- Responda EXCLUSIVAMENTE em JSON válido no formato:\n"
        '{"entidades": [{"nome": "Nome exato consultado", "vinculo": "Vínculo curto", "confianca": "alta|media|baixa"}]}\n'
        "- Use `confianca: \"alta\"` somente quando as manchetes confirmarem sem ambiguidade o vínculo atual.\n"
        "- Se as manchetes forem ausentes, conflitantes ou de homônimo duvidoso, use `confianca: \"baixa\"` e `vinculo: \"\"`.\n"
        f"- Nunca invente fatos; use vínculos curtos e usuais (ex.: {exemplos})."
    )


def _prompt_sistema_google_search(idioma="pt"):
    if str(idioma or "pt").strip().lower().startswith("en"):
        return (
            "You are a factual verifier of current sports/professional affiliations using Google Search.\n"
            "SOLE TASK: confirm each PERSON's current club, national team, role, or organization as of the reference date.\n"
            "STRICT RULES:\n"
            "1. Respond strictly in English. Output EXCLUSIVELY valid JSON:\n"
            '{"entidades": [{"nome": "...", "vinculo": "...", "confianca": "alta|media|baixa"}]}\n'
            "2. NEVER include countries, national teams, political parties, agencies, or generic category tags "
            "(Company, Union, Team, YouTube Channel, Brand, Startup) as entities or affiliations.\n"
            "3. Use confianca='alta' only when confirmed unambiguously for the reference date."
        )
    return _PROMPT_SISTEMA_GROUNDING


def _eh_erro_quota_429(msg):
    txt = str(msg or "")
    low = txt.lower()
    return "429" in txt and (
        "resource_exhausted" in low or "quota" in low or "limit: 0" in low
    )


def _parsear_pubdate_rss(texto):
    """Converte `pubDate` (RFC 2822) ou ISO-8601 do Google News RSS para `datetime.date`."""
    bruto = (texto or "").strip()
    if not bruto:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(bruto)
        return dt.date()
    except Exception:
        pass
    try:
        dt = datetime.datetime.fromisoformat(bruto.replace("Z", "+00:00"))
        return dt.date()
    except Exception:
        return None


def _coerce_data_ref(data_referencia):
    if isinstance(data_referencia, datetime.datetime):
        return data_referencia.date()
    if isinstance(data_referencia, datetime.date):
        return data_referencia
    if data_referencia:
        from .llm import _chave_data_h1

        txt = str(data_referencia).strip()
        ano, mes, dia = _chave_data_h1(txt)
        if ano and mes and dia:
            try:
                return datetime.date(ano, mes, dia)
            except ValueError:
                pass
        m_iso = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", txt)
        if m_iso:
            try:
                return datetime.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            except ValueError:
                pass
    return datetime.date.today()


def buscar_manchetes_google_news_rss(
    nomes,
    timeout=8,
    max_por_nome=3,
    fetcher=None,
    perfil="esportes",
    idioma="pt",
    data_referencia=None,
    max_dias=None,
):
    """Consulta o feed gratuito do Google News RSS filtrando `<pubDate>` dentro da janela configurada."""
    if not nomes:
        return {}
    timeout_rss = max(3, min(12, int(timeout or 8)))
    limite_dias = int(
        getattr(config, "GROUNDING_RSS_MAX_DIAS", 90) if max_dias is None else max_dias
    )
    dt_ref = _coerce_data_ref(data_referencia)

    if perfil == "politica_macro":
        sufixo = "minister OR role OR party" if idioma == "en" else "ministro OR cargo OR partido"
    elif perfil == "corporativo_tech":
        sufixo = "CEO OR company" if idioma == "en" else "CEO OR empresa"
    else:
        sufixo = "soccer OR coach" if idioma == "en" else "futebol"

    hl, gl, ceid = ("en-US", "US", "US:en") if idioma == "en" else ("pt-BR", "BR", "BR:pt-419")
    meses_pt = ("", "janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")
    meses_en = ("", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
    sufixo_data = ""
    if bool(getattr(config, "GROUNDING_INCLUIR_MES_ANO_QUERY", True)) and dt_ref is not None:
        # Força mês/ano atual na busca para evitar snippets de 2024/2025 em atletas que mudaram de clube recentemente.
        sufixo_data = f"{meses_en[dt_ref.month]} {dt_ref.year}" if idioma == "en" else f"{meses_pt[dt_ref.month]} {dt_ref.year}"

    def _fetch_um(nome):
        base_q = f'"{nome}" {sufixo}' if perfil != "esportes" else f"{nome} {sufixo}"
        q = quote_plus(f"{base_q} {sufixo_data}".strip())
        url = f"https://news.google.com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}"
        try:
            if fetcher is not None:
                resp = fetcher(nome, url, timeout_rss)
            else:
                resp = requests.get(
                    url,
                    headers={"User-Agent": "Mozilla/5.0 (compatible; EspelhoMagico/3.7)"},
                    timeout=timeout_rss,
                )
            if isinstance(resp, str):
                xml_txt = resp
            else:
                status = getattr(resp, "status_code", 0)
                if status != 200:
                    return nome, [], 0
                xml_txt = getattr(resp, "text", "") or ""
            if not xml_txt.strip():
                return nome, [], 0
            root = ET.fromstring(xml_txt)
            candidatos = []
            descartados_antigos = 0
            for idx_item, item in enumerate(root.findall(".//item")):
                t_el = item.find("title")
                if t_el is None or not t_el.text:
                    continue
                tit_limpo = re.sub(r"\s+", " ", t_el.text.strip())
                p_el = item.find("pubDate")
                dt_pub = _parsear_pubdate_rss(p_el.text if p_el is not None else "")
                if dt_pub is not None and limite_dias > 0 and (dt_ref - dt_pub).days > limite_dias:
                    descartados_antigos += 1
                    continue
                tit_fmt = f"[{dt_pub:%Y-%m-%d}] {tit_limpo}" if dt_pub is not None else tit_limpo
                candidatos.append((0 if dt_pub is not None else 1, -(dt_pub.toordinal() if dt_pub else 0), idx_item, tit_fmt))
            candidatos.sort(key=lambda t: (t[0], t[1], t[2]))
            titulos = [t[3] for t in candidatos[:max_por_nome]]
            return nome, titulos, descartados_antigos
        except Exception:
            return nome, [], 0

    manchetes = {}
    total_descartados = 0
    with ThreadPoolExecutor(max_workers=min(6, len(nomes))) as pool:
        for nome, titulos, desc_n in pool.map(_fetch_um, nomes):
            manchetes[nome] = titulos
            total_descartados += desc_n
    if total_descartados:
        log_detalhe.info(
            f"[dim]  ℹ Grounding RSS: {total_descartados} manchete(s) antiga(s) (> {limite_dias} dias) descartada(s).[/dim]"
        )
    return manchetes


def _montar_prompt_grounding(entidades, data_edicao="", contexto="", manchetes_rss=None, idioma="pt"):
    lista_nomes = [
        (e.get("query_desambiguacao") or e["nome"]) if isinstance(e, dict) else str(e)
        for e in entidades
    ]
    trechos = [f"- {e['nome']}: {e.get('trecho', '')}" for e in entidades if isinstance(e, dict) and e.get("trecho")]
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    data_txt = data_edicao or ("current date" if eh_en else "data atual")
    if eh_en:
        conteudo_user = (
            f"Edition reference date: {data_txt}\n"
            f"Names to verify current affiliation/role:\n"
            + "\n".join(f"- {n}" for n in lista_nomes)
        )
        if trechos:
            conteudo_user += "\n\nShort mention context (disambiguation only):\n" + "\n".join(trechos[:12])
        elif contexto:
            conteudo_user += f"\n\nContext: {contexto[:400]}"
    else:
        conteudo_user = (
            f"Data de referência da edição: {data_txt}\n"
            f"Nomes para verificar o clube/organização atual:\n"
            + "\n".join(f"- {n}" for n in lista_nomes)
        )
        if trechos:
            conteudo_user += "\n\nContexto curto das menções (apenas para desambiguação):\n" + "\n".join(trechos[:12])
        elif contexto:
            conteudo_user += f"\n\nContexto: {contexto[:400]}"

    if manchetes_rss:
        blocos = []
        for nome in lista_nomes:
            tits = manchetes_rss.get(nome) or []
            if tits:
                blocos.append(f"- {nome}: " + " | ".join(tits))
        if blocos:
            rotulo_manch = (
                "\n\nRecent headlines (Google News RSS) — prioritize newest [YYYY-MM-DD]:\n"
                if eh_en
                else "\n\nManchetes recentes (Google News RSS) — priorize a data [YYYY-MM-DD] mais recente:\n"
            )
            conteudo_user += rotulo_manch + "\n".join(blocos)
    return conteudo_user


def _selecionar_modelos_por_preferencia(modelos=None, preferir_leve=True):
    return _selecionar_modelos_leve_primeiro(modelos) if preferir_leve else _selecionar_modelos_grounding(modelos)


def _obter_broker_gemini(gerenciador_gemini, api_keys, modelos, timeout_seg, client_factory):
    if gerenciador_gemini is not None:
        return gerenciador_gemini
    chaves = list(api_keys if api_keys is not None else (config.GEMINI_API_KEYS or []))
    if not chaves:
        return None
    if client_factory is not None:
        factory_ef = client_factory
    else:
        http_opts = types.HttpOptions(timeout=int(timeout_seg) * 1000)
        factory_ef = lambda k: genai.Client(api_key=k, http_options=http_opts)  # noqa: E731
    modelos_base = list(modelos if modelos is not None else (config.GEMINI_MODELS or ["gemini-flash-latest"]))
    return GerenciadorGemini(
        chaves,
        modelos_base,
        timeout=timeout_seg,
        client_factory=factory_ef,
        caminho_cache_404=config.CACHE_MODELOS_404_PATH if client_factory is None else None,
    )


def consultar_vinculos_rss_e_gemini(
    entidades,
    data_edicao="",
    contexto="",
    api_keys=None,
    modelos=None,
    timeout=None,
    client_factory=None,
    rss_fetcher=None,
    perfil="esportes",
    idioma="pt",
    gerenciador_gemini=None,
    max_dias_rss=None,
    telemetria_out=None,
):
    """Camada primária gratuita: Google News RSS (filtrado por `<pubDate>`) + `GerenciadorGemini.gerar_json`."""
    tel = telemetria_out if isinstance(telemetria_out, dict) else None
    if tel is not None:
        tel.setdefault("modelo_usado", "")
        tel.setdefault("descartados_evidencia", 0)
        tel.setdefault("fallbacks_429", 0)
    if not entidades:
        return [], ""
    chaves = list(api_keys if api_keys is not None else (config.GEMINI_API_KEYS or []))
    if gerenciador_gemini is None and not chaves:
        return [], ""

    lista_nomes = [
        (e.get("query_desambiguacao") or e["nome"]) if isinstance(e, dict) else str(e)
        for e in entidades
    ]
    mapa_query_por_nome = {}
    for e, q in zip(entidades, lista_nomes):
        n_orig = e["nome"] if isinstance(e, dict) else str(e)
        mapa_query_por_nome[_norm(n_orig)] = q

    timeout_seg = int(timeout or config.GROUNDING_ENTIDADES_TIMEOUT or 25)
    manchetes_rss = buscar_manchetes_google_news_rss(
        lista_nomes,
        timeout=min(10, timeout_seg),
        fetcher=rss_fetcher,
        perfil=perfil,
        idioma=idioma,
        data_referencia=data_edicao,
        max_dias=max_dias_rss,
    )
    com_manchete = sum(1 for v in manchetes_rss.values() if v)
    if com_manchete == 0:
        log_detalhe.info("[dim]  ℹ Grounding RSS: nenhuma manchete retornada para os candidatos.[/dim]")
        return [], ""

    broker = _obter_broker_gemini(gerenciador_gemini, chaves, modelos, timeout_seg, client_factory)
    if broker is None:
        return [], ""

    # Prioriza o modelo de maior precisão configurado (ex.: gemini-helium) na validação de vínculos críticos.
    modelos_cand = _selecionar_modelos_grounding(modelos)
    conteudo_rss = _montar_prompt_grounding(
        entidades,
        data_edicao=data_edicao,
        contexto=contexto,
        manchetes_rss=manchetes_rss,
        idioma=idioma,
    )
    stats_llm = {}
    kwargs_json = dict(
        modelos=modelos_cand,
        temperature=0.0,
        timeout_override=timeout_seg,
        preferir_leve=False,
        abortar_em_429_total=True,
        rotulo_log="Grounding RSS+Gemini",
    )
    try:
        texto_resp, modelo_usado = broker.gerar_json(
            conteudo_rss,
            _prompt_sistema_rss_por_perfil(perfil=perfil, idioma=idioma),
            estatisticas_out=stats_llm,
            **kwargs_json,
        )
    except TypeError:
        # Compatibilidade com dublês de teste que não declaram `estatisticas_out`.
        texto_resp, modelo_usado = broker.gerar_json(
            conteudo_rss,
            _prompt_sistema_rss_por_perfil(perfil=perfil, idioma=idioma),
            **kwargs_json,
        )
    if tel is not None:
        tel["modelo_usado"] = modelo_usado or (modelos_cand[0] if modelos_cand else "")
        tel["fallbacks_429"] = int(tel.get("fallbacks_429", 0)) + int(stats_llm.get("fallbacks_429", 0))

    itens = parsear_resposta_grounding_json(texto_resp)
    if not itens:
        return [], ""

    # Trava anti-contaminação cruzada: exige evidência textual nas manchetes RSS daquela entidade específica.
    itens_validados = []
    descartados_ev = 0
    for it in itens:
        nome_it = str(it.get("nome") or "").strip()
        vinc_it = str(it.get("vinculo") or "").strip()
        if not nome_it or not vinc_it:
            continue
        chave_q = mapa_query_por_nome.get(_norm(nome_it))
        manchs_ent = manchetes_rss.get(chave_q) if chave_q else None
        if manchs_ent is None:
            # Fallback por substring caso o LLM tenha devolvido nome ligeiramente encurtado/expandido.
            norm_it = _norm(nome_it)
            for k_q, v_m in manchetes_rss.items():
                k_n = _norm(k_q)
                if norm_it and k_n and (norm_it in k_n or k_n in norm_it):
                    manchs_ent = v_m
                    break
        if manchs_ent is not None and not tem_evidencia_vinculo_nas_manchetes(vinc_it, manchs_ent):
            descartados_ev += 1
            logger.warning(
                f"[Grounding] Vínculo descartado sem evidência nas manchetes da entidade: "
                f"{nome_it} -> {vinc_it}"
            )
            continue
        itens_validados.append(it)

    if tel is not None:
        tel["descartados_evidencia"] = int(tel.get("descartados_evidencia", 0)) + descartados_ev

    if itens_validados:
        return itens_validados, f"rss_gemini:{modelo_usado or modelos_cand[0]}"
    return [], ""


def consultar_vinculos_gemini_search(
    entidades,
    data_edicao="",
    contexto="",
    api_keys=None,
    modelos=None,
    timeout=None,
    client_factory=None,
    rss_fetcher=None,
    retornar_meta=False,
    usar_google_search_nativo=None,
    usar_fallback_perplexity=None,
    perfil="esportes",
    idioma="pt",
    gerenciador_gemini=None,
    max_dias_rss=None,
    telemetria_out=None,
):
    """Consulta vínculos atuais (Camada A gratuita: RSS + GerenciadorGemini JSON; Camadas B/C pagas só via opt-in)."""
    def _retornar(itens, provedor=""):
        return (itens, provedor) if retornar_meta else itens

    if not entidades:
        return _retornar([], "")
    chaves = list(api_keys if api_keys is not None else (config.GEMINI_API_KEYS or []))
    if gerenciador_gemini is None and not chaves:
        log_detalhe.info("[dim]  ℹ Grounding de entidades ignorado: nenhuma GEMINI_API_KEY configurada.[/dim]")
        return _retornar([], "")

    timeout_seg = int(timeout or config.GROUNDING_ENTIDADES_TIMEOUT or 25)
    usar_gs = (
        bool(getattr(config, "USAR_GOOGLE_SEARCH_NATIVO", False))
        if usar_google_search_nativo is None
        else bool(usar_google_search_nativo)
    )
    usar_pplx = (
        bool(getattr(config, "USAR_FALLBACK_PERPLEXITY_GROUNDING", False))
        if usar_fallback_perplexity is None
        else bool(usar_fallback_perplexity)
    )

    if gerenciador_gemini is not None or client_factory is None or rss_fetcher is not None or not usar_gs:
        itens_rss, prov_rss = consultar_vinculos_rss_e_gemini(
            entidades,
            data_edicao=data_edicao,
            contexto=contexto,
            api_keys=chaves,
            modelos=modelos,
            timeout=timeout_seg,
            client_factory=client_factory,
            rss_fetcher=rss_fetcher,
            perfil=perfil,
            idioma=idioma,
            gerenciador_gemini=gerenciador_gemini,
            max_dias_rss=max_dias_rss,
            telemetria_out=telemetria_out,
        )
        if itens_rss:
            return _retornar(itens_rss, prov_rss)

    erros = []
    conteudo_user = _montar_prompt_grounding(entidades, data_edicao=data_edicao, contexto=contexto, idioma=idioma)

    if usar_gs:
        modelos_cand = _selecionar_modelos_grounding(modelos)
        broker = _obter_broker_gemini(gerenciador_gemini, chaves, modelos_cand, timeout_seg, client_factory)
        if broker is not None:
            texto_gs, modelo_gs = broker.gerar_json(
                conteudo_user,
                _prompt_sistema_google_search(idioma=idioma),
                modelos=modelos_cand,
                temperature=0.0,
                timeout_override=timeout_seg,
                tools=[types.Tool(google_search=types.GoogleSearch())],
                preferir_leve=False,
                abortar_em_429_total=True,
                rotulo_log="Grounding Google Search",
            )
            itens = parsear_resposta_grounding_json(texto_gs)
            if itens:
                return _retornar(itens, f"google_search:{modelo_gs or modelos_cand[0]}")
            erros.append("google_search: sem JSON válido")
    else:
        log_detalhe.info(
            "[dim]  ℹ Grounding RSS sem resposta útil; Google Search nativo desativado (USAR_GOOGLE_SEARCH_NATIVO=false).[/dim]"
        )

    if usar_pplx and modelos is None and api_keys is None and config.PERPLEXITY_API_KEY:
        try:
            resp_pplx = requests.post(
                "https://api.perplexity.ai/chat/completions",
                json={
                    "model": config.PERPLEXITY_MODEL,
                    "messages": [
                        {"role": "system", "content": _prompt_sistema_google_search(idioma=idioma)},
                        {"role": "user", "content": conteudo_user},
                    ],
                    "temperature": 0.0,
                    "disable_search": False,
                },
                headers={"Authorization": f"Bearer {config.PERPLEXITY_API_KEY}", "Content-Type": "application/json"},
                timeout=timeout_seg,
            )
            if resp_pplx.status_code == 200:
                txt_pplx = resp_pplx.json()["choices"][0]["message"]["content"]
                itens = parsear_resposta_grounding_json(txt_pplx)
                if itens:
                    log_detalhe.info("[cyan]🔎 Grounding de entidades concluído via fallback Perplexity.[/cyan]")
                    return _retornar(itens, f"perplexity:{config.PERPLEXITY_MODEL}")
                log_detalhe.warning("[yellow]  ⚠ Grounding Perplexity retornou 200 sem JSON válido.[/yellow]")
            else:
                log_detalhe.warning(
                    f"[yellow]  ⚠ Grounding Perplexity retornou HTTP {resp_pplx.status_code}: "
                    f"{escape(resp_pplx.text[:160])}[/yellow]"
                )
        except Exception as exc_p:
            erros.append(f"perplexity: {str(exc_p)[:80]}")
            log_detalhe.warning(f"[yellow]  ⚠ Grounding Perplexity falhou: {escape(str(exc_p)[:120])}[/yellow]")

    if erros:
        log_detalhe.info(
            f"[dim]  ℹ Grounding sem resposta útil após {len(erros)} tentativa(s) ({escape(erros[-1])}).[/dim]"
        )
    return _retornar([], "")


_RE_MARCADOR_CAUSAL = re.compile(
    r"\b(?:freou|fread[oa]|impediu|dificultou|complicou|prejudicou|rea[çc][aã]o|empate|virada)\b",
    re.I,
)
_RE_BLOCO_VINCULOS_TOPO = re.compile(
    r"^>\s*\*\*(?:V[íi]nculos confirmados|Confirmed affiliations)(?:\s*\([^)\n]+\))?:\*\*[^\n]*$",
    re.I,
)


def _formatar_data_ancora(data_referencia, idioma="pt"):
    if not data_referencia:
        return ""
    from .llm import _chave_data_h1

    ano, mes, dia = _chave_data_h1(str(data_referencia))
    if ano and mes and dia:
        return f"{ano:04d}-{mes:02d}-{dia:02d}" if idioma == "en" else f"{dia:02d}/{mes:02d}/{ano:04d}"
    m_iso = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", str(data_referencia))
    if m_iso:
        ano_s, mes_s, dia_s = m_iso.group(1), m_iso.group(2), m_iso.group(3)
        return f"{ano_s}-{mes_s}-{dia_s}" if idioma == "en" else f"{dia_s}/{mes_s}/{ano_s}"
    m_br = re.search(r"\b(\d{2})/(\d{2})/(20\d{2})\b", str(data_referencia))
    if m_br:
        return f"{m_br.group(3)}-{m_br.group(2)}-{m_br.group(1)}" if idioma == "en" else m_br.group(0)
    return ""


def inserir_ancora_vinculos_topo(markdown, vinculos_ordenados, data_referencia="", idioma="pt", max_itens=10):
    """Insere blockquote natural com vínculos confirmados logo após o H1 (0 tokens extras, sem texto meta)."""
    if not markdown or not vinculos_ordenados:
        return markdown

    pares = []
    vistos = set()
    for nome, vinculo in vinculos_ordenados:
        n_limpo = re.sub(r"\s+", " ", str(nome or "").strip())
        v_limpo = re.sub(r"\s+", " ", str(vinculo or "").strip())
        if not n_limpo or not v_limpo:
            continue
        if _eh_partido_ou_instituicao(n_limpo):
            continue
        if _vinculo_redundante_ou_autoreferencial(n_limpo, v_limpo) or _eh_vinculo_generico_bloqueado(v_limpo):
            continue
        chave = _norm(n_limpo)
        if chave in vistos:
            continue
        vistos.add(chave)
        pares.append(f"{n_limpo} ({v_limpo})")
        if len(pares) >= max_itens:
            break

    if not pares:
        return markdown

    data_fmt = _formatar_data_ancora(data_referencia, idioma=idioma)
    if idioma == "en":
        rotulo = f"Confirmed affiliations ({data_fmt})" if data_fmt else "Confirmed affiliations"
    else:
        rotulo = f"Vínculos confirmados ({data_fmt})" if data_fmt else "Vínculos confirmados"
    linha_ancora = f"> **{rotulo}:** {' · '.join(pares)}."

    linhas = markdown.splitlines()
    sem_antigo = []
    for i, ln in enumerate(linhas):
        if i <= 6 and _RE_BLOCO_VINCULOS_TOPO.match(ln.strip()):
            continue
        sem_antigo.append(ln)

    idx_h1 = next((i for i, ln in enumerate(sem_antigo) if ln.strip().startswith("# ")), None)
    if idx_h1 is None:
        return f"{linha_ancora}\n\n" + "\n".join(sem_antigo).lstrip()

    antes = sem_antigo[: idx_h1 + 1]
    depois = sem_antigo[idx_h1 + 1 :]
    while depois and not depois[0].strip():
        depois.pop(0)
    novo = "\n".join([*antes, "", linha_ancora, "", *depois]) if depois else "\n".join([*antes, "", linha_ancora])
    return re.sub(r"\n{3,}", "\n\n", novo).strip()


def remover_ancora_vinculos_topo(markdown):
    """Remove o cabeçalho `> **Vínculos confirmados (...):**` do `.md` final para evitar leitura literal no áudio."""
    if not markdown or ("confirmados" not in str(markdown).lower() and "affiliations" not in str(markdown).lower()):
        return markdown
    try:
        linhas = str(markdown).splitlines()
        novas = []
        removeu = False
        for i, ln in enumerate(linhas):
            if i <= 8 and _RE_BLOCO_VINCULOS_TOPO.match(ln.strip()):
                removeu = True
                continue
            novas.append(ln)
        if not removeu:
            return markdown
        return re.sub(r"\n{3,}", "\n\n", "\n".join(novas)).strip()
    except Exception:
        return markdown


def _extrair_partes_ancora_vinculos(markdown):
    """Localiza linha da âncora no topo e separa rótulo/itens `(nome, item_bruto)`."""
    linhas = str(markdown or "").splitlines()
    for idx, ln in enumerate(linhas):
        if idx > 8:
            break
        m = _RE_BLOCO_VINCULOS_TOPO.match(ln.strip())
        if not m:
            continue
        m_rot = re.match(r"^(>\s*\*\*[^:*\n]+:\*\*)\s*(.*)$", ln.strip())
        if not m_rot:
            continue
        rotulo = m_rot.group(1)
        itens = [p.strip().rstrip(".") for p in m_rot.group(2).split("·") if p.strip()]
        corpo_sem_ancora = "\n".join(
            l for k, l in enumerate(linhas)
            if k != idx and not l.lstrip().startswith("# ")
        )
        return idx, rotulo, itens, corpo_sem_ancora, linhas
    return None, "", [], "", linhas


def _entidade_presente_no_corpo(nome_ent, corpo_texto):
    """Verifica por fronteira de palavra se a entidade consta realmente no corpo do Markdown."""
    n_limpo = re.sub(r"\s+", " ", str(nome_ent or "").strip())
    if not n_limpo or not corpo_texto:
        return False
    rx_exato = re.compile(rf"(?<![A-Za-zÀ-ÿ0-9_-]){re.escape(n_limpo)}(?![A-Za-zÀ-ÿ0-9_-])", re.I | re.U)
    if rx_exato.search(corpo_texto):
        return True
    n_norm = _norm(n_limpo)
    c_norm = _norm(corpo_texto)
    if n_norm and re.search(rf"(?<![a-z0-9_-]){re.escape(n_norm)}(?![a-z0-9_-])", c_norm):
        return True
    return False


def encontrar_vinculos_fantasmas_ancora(markdown):
    """Lista vínculos presentes na âncora do topo cuja entidade não aparece no corpo do Markdown."""
    try:
        idx, _rot, itens, corpo_sem_ancora, _lns = _extrair_partes_ancora_vinculos(markdown)
        if idx is None or not itens:
            return []
        fantasmas = []
        for it in itens:
            nome = it.split("(", 1)[0].strip() if "(" in it else it.strip()
            if nome and not _entidade_presente_no_corpo(nome, corpo_sem_ancora):
                fantasmas.append(it)
        return fantasmas
    except Exception:
        return []


_TERMOS_CARGO_REDUNDANTE_ANCORA = frozenset({
    "writer", "author", "columnist", "journalist", "editor", "reporter",
    "correspondent", "contributor", "escritor", "escritora", "colunista",
    "jornalista", "autor", "autora", "redator", "redatora",
    "secretario", "secretaria", "secretary", "ministro", "ministra", "minister",
    "presidente", "president", "governador", "governadora", "governor",
    "senador", "senadora", "senator", "prefeito", "prefeita", "mayor",
    "deputado", "deputada", "ceo", "cfo", "cto", "diretor", "diretora", "director",
    "tecnico", "treinador", "coach",
})


def _vinculo_ancora_redundante_no_corpo(nome, vinculo, corpo_sem_ancora):
    """Retorna True se o vínculo da âncora NÃO foi injetado como `(Vínculo)` no corpo e já consta na frase."""
    try:
        if not nome or not vinculo or not corpo_sem_ancora:
            return False
        # Se o próprio vínculo já está escrito entre parênteses no corpo (ex.: Donald Trump (Presidente dos EUA)),
        # trata-se de injeção confirmada e deve permanecer na âncora.
        pad_injetado = re.compile(
            rf"(?<![\w-]){re.escape(nome)}\s*\(\s*{re.escape(vinculo)}\s*\)",
            re.I,
        )
        if pad_injetado.search(corpo_sem_ancora):
            return False
        stop = {"for", "the", "and", "of", "at", "in", "on", "to", "a", "an", "de", "da", "do", "das", "dos", "para", "por", "em"}
        toks_v = [t for t in re.findall(r"[a-z0-9]{3,}", _norm(vinculo)) if t not in stop]
        if not toks_v or not any(t in _TERMOS_CARGO_REDUNDANTE_ANCORA for t in toks_v):
            return False
        pad_nome = re.compile(rf"(?<![\w-]){re.escape(nome)}(?![\w-])", re.I)
        ocorrencias = 0
        redundantes = 0
        for linha in corpo_sem_ancora.splitlines():
            for m in pad_nome.finditer(linha):
                ocorrencias += 1
                janela = _norm(f"{linha[max(0, m.start() - 85):m.start()]} {linha[m.end():min(len(linha), m.end() + 85)]}")
                toks_j = set(re.findall(r"[a-z0-9]{3,}", janela))
                if all(t in toks_j for t in toks_v):
                    redundantes += 1
        return ocorrencias > 0 and redundantes == ocorrencias
    except Exception:
        return False


def podar_vinculos_fantasmas_ancora(markdown):
    """Remove da linha `Vínculos confirmados` entidades ausentes ou cargos já redundantes no corpo final."""
    if not markdown or not str(markdown).strip():
        return markdown, []
    try:
        idx, rotulo, itens, corpo_sem_ancora, linhas = _extrair_partes_ancora_vinculos(markdown)
        if idx is None or not itens:
            return markdown, []

        mantidos = []
        removidos = []
        for it in itens:
            m_it = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", it.strip())
            if m_it:
                nome = m_it.group(1).strip()
                vinculo = m_it.group(2).strip()
            else:
                nome = it.strip()
                vinculo = ""

            if not nome or not _entidade_presente_no_corpo(nome, corpo_sem_ancora):
                removidos.append(it)
                continue
            if vinculo and _vinculo_ancora_redundante_no_corpo(nome, vinculo, corpo_sem_ancora):
                removidos.append(it)
                continue
            mantidos.append(it)

        if not removidos:
            return markdown, []

        novas_linhas = list(linhas)
        if mantidos:
            novas_linhas[idx] = f"{rotulo} {' · '.join(mantidos)}."
        else:
            del novas_linhas[idx]
        limpo = re.sub(r"\n{3,}", "\n\n", "\n".join(novas_linhas)).strip()
        logger.info(
            f"Grounding: podado(s) {len(removidos)} vínculo(s) fantasma(s)/redundante(s) da âncora "
            f"({', '.join(removidos[:4])})."
        )
        return limpo, removidos
    except Exception as exc:
        logger.debug(f"[Grounding] Poda de âncora ignorada (fail-open: {exc}).")
        return markdown, []


_RE_PREFIXO_CARGO_HISTORICO = re.compile(r"^(?:ex[\s-]|former\s+|antig[oa]\s+)", re.I)
_RE_PREFIXO_CARGO_ATUAL_ORG = re.compile(
    r"^(?:ceo|cfo|cto|coo|founder|co-founder|president|chairman|chairwoman|head|director|"
    r"chief\s+\w+\s+officer|presidente|diretor(?:a)?|fundador(?:a)?|co-fundador(?:a)?|chefe|l[íi]der)"
    r"(?:\s+(?:do\s+conselho(?:\s+de\s+administra[çc][ãa]o)?|executivo|executiva|of\s+the\s+board))?"
    r"\s+(?:of|at|d[oa]s?|n[oa])\s+(.+)$",
    re.I,
)


def _extrair_org_nucleo_vinculo(vinculo):
    m = _RE_PREFIXO_CARGO_ATUAL_ORG.match(str(vinculo or "").strip())
    return m.group(1).strip() if m else str(vinculo or "").strip()


def _vinculos_equivalentes(v1, v2):
    """Compara dois vínculos usando normalização canônica, `<Cargo> of/do <ORG>` == `<ORG>` (preservando `Ex-`)."""
    if not v1 or not v2:
        return False
    if _norm(v1) == _norm(v2):
        return True
    hist1 = bool(_RE_PREFIXO_CARGO_HISTORICO.match(str(v1).strip()))
    hist2 = bool(_RE_PREFIXO_CARGO_HISTORICO.match(str(v2).strip()))
    # Se apenas um lado marca cargo histórico (`Ex-`/`Former`), mantém divergência explícita.
    if hist1 != hist2:
        return False
    if not hist1 and not hist2:
        o1 = _extrair_org_nucleo_vinculo(v1)
        o2 = _extrair_org_nucleo_vinculo(v2)
        if o1 and o2 and _norm(o1) == _norm(o2):
            return True
    from .agenda_gol import normalizar_time_agenda

    return normalizar_time_agenda(v1) == normalizar_time_agenda(v2)


_LOCK_CACHE_GROUNDING = threading.Lock()


def _chave_cache_entidade(nome, perfil="esportes", idioma="pt"):
    return f"{_norm(nome)}|{_norm(perfil)}|{_norm(idioma)}"


def carregar_cache_grounding(caminho=None, ttl_horas=None, agora_epoch=None):
    """Carrega mapa de vínculos confirmados em disco mantendo apenas entradas dentro do TTL (fail-open)."""
    ttl_h = float(getattr(config, "GROUNDING_CACHE_TTL_HORAS", 48.0) if ttl_horas is None else ttl_horas)
    if ttl_h <= 0:
        return {}
    arq = Path(caminho) if caminho is not None else Path(config.GROUNDING_CACHE_PATH)
    if not arq.exists():
        return {}
    agora = time.time() if agora_epoch is None else float(agora_epoch)
    ttl_seg = ttl_h * 3600.0
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(dados, dict):
        return {}
    validos = {}
    for ch, reg in dados.items():
        if not isinstance(reg, dict):
            continue
        ts = reg.get("ts")
        if not isinstance(ts, (int, float)) or (agora - float(ts)) >= ttl_seg:
            continue
        nome = str(reg.get("nome") or "").strip()
        vinculo = str(reg.get("vinculo") or "").strip()
        if nome and vinculo and _eh_candidato_pessoa_valido(nome):
            validos[ch] = {
                "nome": nome,
                "vinculo": vinculo,
                "confianca": "alta",
                "ts": float(ts),
            }
    return validos


def salvar_cache_grounding(mapa, caminho=None, ttl_horas=None, agora_epoch=None):
    """Persiste de forma atômica os vínculos confirmados dentro do TTL (fail-open)."""
    ttl_h = float(getattr(config, "GROUNDING_CACHE_TTL_HORAS", 48.0) if ttl_horas is None else ttl_horas)
    if ttl_h <= 0:
        return False
    arq = Path(caminho) if caminho is not None else Path(config.GROUNDING_CACHE_PATH)
    agora = time.time() if agora_epoch is None else float(agora_epoch)
    ttl_seg = ttl_h * 3600.0
    filtrado = {
        k: {
            "nome": str(v.get("nome") or "").strip(),
            "vinculo": str(v.get("vinculo") or "").strip(),
            "confianca": "alta",
            "ts": float(v.get("ts", agora)),
        }
        for k, v in (mapa or {}).items()
        if isinstance(v, dict)
        and isinstance(v.get("ts", agora), (int, float))
        and (agora - float(v.get("ts", agora))) < ttl_seg
        and v.get("nome")
        and v.get("vinculo")
    }
    try:
        arq.parent.mkdir(parents=True, exist_ok=True)
        tmp = arq.with_name(f"{arq.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(filtrado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, arq)
        return True
    except Exception:
        return False


_RE_PROX_SOBRENOME_PARTICULA = re.compile(
    rf"^\s+{_PARTICULAS_NOME}\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']+"
)
_RE_PROX_SOBRENOME_CAP = re.compile(r"^[ \t]+[A-ZÀ-Ý][A-Za-zÀ-ÿ']*[a-zà-ÿ][A-Za-zÀ-ÿ']*\b")
_RE_ANT_NOME_CAP = re.compile(
    r"([A-ZÀ-Ý][A-Za-zÀ-ÿ']*[a-zà-ÿ][A-Za-zÀ-ÿ']*)(?:\s+" + _PARTICULAS_NOME + r")?[ \t]+$"
)
_RE_CTX_PAPEL_TECNICO = re.compile(
    r"\b(?:t[ée]cnic[oa]|treinador(?:a)?|comandante|ex-t[ée]cnic[oa])\s+(?:\*\*|\*)?$",
    re.I,
)
_RE_CTX_PAPEL_ATLETA = re.compile(
    r"\b(?:goleir[oa]|zagueir[oa]|atacante|meia(?:-atacante)?|volante|lateral|artilheir[oa]|"
    r"jogador(?:a)?|atleta|piloto)\s+(?:\*\*|\*)?$",
    re.I,
)
_RE_CTX_PAPEL_DIRIGENTE = re.compile(
    r"\b(?:presidente|ceo|cfo|diretor(?:a)?|executiv[oa]|mandat[áa]ri[oa]|coordenador(?:a)?)\s+(?:\*\*|\*)?$",
    re.I,
)
_PAPEL_ATLETA_TERMOS = {"atleta", "jogador", "jogadora", "zagueiro", "goleiro", "atacante", "meia", "volante", "lateral", "player"}
_PAPEL_TECNICO_TERMOS = {"tecnico", "tecnica", "treinador", "treinadora", "coach", "manager"}
_PAPEL_DIRIGENTE_TERMOS = {"presidente", "diretor", "diretora", "executivo", "executiva", "ceo", "cfo", "dirigente", "coordenador"}


def _eh_subnome_de_nome_composto(linha, inicio, fim):
    """Bloqueia substituição quando o trecho casado é apenas pedaço de um nome próprio maior na frase."""
    # Verifica imediatamente após o match (ignorando **/*): se houver outro sobrenome próprio, rasgaria o nome.
    pos_limpo = re.sub(r"^(?:\*\*|\*)+", "", linha[fim:] or "")
    if _RE_PROX_SOBRENOME_PARTICULA.match(pos_limpo):
        return True
    m_cap_pos = _RE_PROX_SOBRENOME_CAP.match(pos_limpo)
    if m_cap_pos:
        prox_w = _norm(m_cap_pos.group(0).strip())
        if (
            prox_w not in _STOPWORDS_INICIO
            and prox_w not in _ENTIDADES_NAO_PESSOA
            and prox_w not in _PAISES_E_SELECOES
        ):
            return True

    # Verifica antes do match: se houver outro nome próprio colado antes (não stopword e não início de frase).
    pre_limpo = re.sub(r"(?:\*\*|\*)+$", "", linha[:inicio] or "")
    m_ant = _RE_ANT_NOME_CAP.search(pre_limpo)
    if m_ant:
        w_ant = m_ant.group(1)
        pos_w_ant = m_ant.start(1)
        trecho_antes_ant = pre_limpo[:pos_w_ant].rstrip()
        eh_inicio_frase = (not trecho_antes_ant) or trecho_antes_ant.endswith((".", "!", "?", ":", ";", "-", "•", "*"))
        if not eh_inicio_frase and _norm(w_ant) not in _STOPWORDS_INICIO:
            return True
    return False


def _papel_contexto_incompativel(linha, inicio, vinculo, papel_item=""):
    """Rejeita vínculo quando o papel anunciado no texto (ex.: 'técnico') diverge do papel da entidade."""
    pre_ctx = re.sub(r"(?:\*\*|\*)+$", "", linha[max(0, inicio - 55):inicio] or "")
    ctx_tec = bool(_RE_CTX_PAPEL_TECNICO.search(pre_ctx))
    ctx_atl = bool(_RE_CTX_PAPEL_ATLETA.search(pre_ctx))
    ctx_dir = bool(_RE_CTX_PAPEL_DIRIGENTE.search(pre_ctx))
    if not (ctx_tec or ctx_atl or ctx_dir):
        return False

    sinal_norm = f"{_norm(papel_item)} {_norm(vinculo)}".strip()
    if not sinal_norm:
        return False
    toks = set(re.findall(r"[a-z]+", sinal_norm))
    item_atl = bool(toks & _PAPEL_ATLETA_TERMOS)
    item_tec = bool(toks & _PAPEL_TECNICO_TERMOS)
    item_dir = bool(toks & _PAPEL_DIRIGENTE_TERMOS)

    if ctx_tec and (item_atl or item_dir) and not item_tec:
        return True
    if ctx_atl and (item_tec or item_dir) and not item_atl:
        return True
    if ctx_dir and (item_atl or item_tec) and not item_dir:
        return True
    return False


_RE_ANCORA_VINCULOS = re.compile(
    r"^>[ \t]*\*\*(?:V[íi]nculos confirmados|Confirmed affiliations)\b[^:*\n]*:\*\*\s*(.+)$",
    re.I,
)


def extrair_vinculos_ancora_markdown(markdown):
    """Extrai pares `{nome, vinculo, confianca}` da linha de âncora do topo para reaproveitamento entre programas."""
    if not markdown or not str(markdown).strip():
        return []
    achados = []
    for ln in str(markdown).splitlines()[:25]:
        m = _RE_ANCORA_VINCULOS.match(ln.strip())
        if not m:
            continue
        itens = [p.strip().rstrip(".") for p in m.group(1).split("·") if p.strip()]
        for it in itens:
            mp = re.match(r"^([^(]{2,80}?)\s*\(([^()]{2,80})\)$", it)
            if mp:
                achados.append({
                    "nome": re.sub(r"\s+", " ", mp.group(1)).strip(),
                    "vinculo": re.sub(r"\s+", " ", mp.group(2)).strip(),
                    "confianca": "alta",
                })
    return achados


def _cargo_ex_canonico(vinculo):
    """Extrai o cargo-base sem acento quando o vínculo começa com `Ex-` (ex.: `Ex-Governador ...` -> `governador`)."""
    v = re.sub(r"\s+", " ", str(vinculo or "").strip())
    m = re.match(r"^ex[-\s]+([A-Za-zÀ-ÿ]{3,25})\b", v, re.I)
    if not m:
        return ""
    cargo = _norm(m.group(1))
    cargos_cfg = {
        _norm(c) for c in (getattr(config, "GROUNDING_CARGOS_EX_NORMALIZACAO", None) or ())
        if str(c).strip()
    }
    if not cargos_cfg:
        cargos_cfg = {"governador", "governadora", "ministro", "ministra", "presidente", "prefeito", "prefeita", "ceo"}
    return cargo if cargo in cargos_cfg else ""


def coletar_cargos_ex_confirmados(
    entidades_confirmadas=None,
    caminho_cache=None,
    markdown=None,
    usar_cache=True,
):
    """Consolida mapa `{nome_exato: (cargo_base, vinculo_completo)}` a partir de âncora, rodada e cache."""
    mapa = {}

    def _registrar(nome_raw, vinculo_raw, conf_raw="alta"):
        if str(conf_raw or "").strip().lower() != "alta":
            return
        nome_l = re.sub(r"\s+", " ", str(nome_raw or "").strip())
        vinc_l = re.sub(r"\s+", " ", str(vinculo_raw or "").strip())
        if not nome_l or not vinc_l:
            return
        cargo = _cargo_ex_canonico(vinc_l)
        if cargo:
            mapa[nome_l] = (cargo, vinc_l)

    if usar_cache or caminho_cache is not None:
        try:
            with _LOCK_CACHE_GROUNDING:
                cache = carregar_cache_grounding(caminho=caminho_cache)
            for item in (cache or {}).values():
                if isinstance(item, dict):
                    _registrar(item.get("nome"), item.get("vinculo"), item.get("confianca", "alta"))
        except Exception:
            pass

    for item in (entidades_confirmadas or []):
        if isinstance(item, dict):
            _registrar(item.get("nome"), item.get("vinculo"), item.get("confianca", "alta"))

    if markdown:
        for item in extrair_vinculos_ancora_markdown(markdown):
            _registrar(item.get("nome"), item.get("vinculo"), item.get("confianca", "alta"))

    return mapa


def encontrar_cargos_desatualizados_entidades(
    markdown,
    entidades_confirmadas=None,
    caminho_cache=None,
    usar_cache=False,
):
    """Detecta menções a `cargo + Nome` sem `ex-` quando há confirmação de `Ex-Cargo` para a mesma pessoa."""
    if not markdown or not str(markdown).strip():
        return []
    try:
        mapa_ex = coletar_cargos_ex_confirmados(
            entidades_confirmadas=entidades_confirmadas,
            caminho_cache=caminho_cache,
            markdown=markdown,
            usar_cache=usar_cache,
        )
        if not mapa_ex:
            return []
        achados = []
        em_codigo = False
        for ln in str(markdown).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                continue
            if em_codigo or st.startswith(">") or _RE_SECOES_IGNORADAS.match(st.lstrip("# ")):
                continue
            for nome, (cargo, _) in sorted(mapa_ex.items(), key=lambda x: -len(x[0])):
                rx = re.compile(
                    rf"(?<![A-Za-zÀ-ÿ0-9_-])({re.escape(cargo)})\s+(?:\*\*|\*)?{re.escape(nome)}(?![A-Za-zÀ-ÿ0-9_-])",
                    re.I | re.U,
                )
                for m in rx.finditer(ln):
                    pref = ln[max(0, m.start(1) - 18):m.start(1)].lower()
                    if re.search(r"(?:ex[-\s]+|ent[ãa]o\s+|antigo\s+|futuro\s+)$", pref):
                        continue
                    achados.append(f"{m.group(1)} {nome} -> ex-{cargo} {nome}")
        return achados
    except Exception:
        return []


def normalizar_cargos_ex_entidades_detalhado(
    markdown,
    entidades_confirmadas=None,
    caminho_cache=None,
    usar_cache=True,
):
    """Reescreve `cargo + Nome` para `ex-cargo + Nome` em todo o texto (inclusive Giro Rápido) preservando caixa."""
    if not markdown or not str(markdown).strip():
        return markdown, []
    try:
        mapa_ex = coletar_cargos_ex_confirmados(
            entidades_confirmadas=entidades_confirmadas,
            caminho_cache=caminho_cache,
            markdown=markdown,
            usar_cache=usar_cache,
        )
        if not mapa_ex:
            return markdown, []
        correcoes = []
        novas = []
        em_codigo = False
        for ln in str(markdown).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                novas.append(ln)
                continue
            if em_codigo or st.startswith(">"):
                novas.append(ln)
                continue
            atual = ln
            for nome, (cargo, _) in sorted(mapa_ex.items(), key=lambda x: -len(x[0])):
                rx = re.compile(
                    rf"(?<![A-Za-zÀ-ÿ0-9_-])({re.escape(cargo)})(\s+(?:\*\*|\*)?{re.escape(nome)}(?![A-Za-zÀ-ÿ0-9_-]))",
                    re.I | re.U,
                )

                def _trocar(m):
                    pref = atual[max(0, m.start(1) - 18):m.start(1)].lower()
                    if re.search(r"(?:ex[-\s]+|ent[ãa]o\s+|antigo\s+|futuro\s+)$", pref):
                        return m.group(0)
                    orig_c = m.group(1)
                    pref_ex = "Ex-" if orig_c[:1].isupper() else "ex-"
                    cargo_ex = f"{pref_ex}{orig_c}"
                    correcoes.append(f"{orig_c} {nome} -> {cargo_ex} {nome}")
                    return f"{cargo_ex}{m.group(2)}"

                atual = rx.sub(_trocar, atual)
            novas.append(atual)
        if correcoes:
            logger.info(f"Consistência de cargo ex-*: {', '.join(correcoes[:5])}")
        return ("\n".join(novas) if correcoes else markdown), correcoes
    except Exception as exc:
        logger.warning(f"Erro ao normalizar cargos ex-* (fail-open): {exc}")
        return markdown, []


_ALIASES_CLUBES_EXTRAS_CONTEXTO = {
    "psg": "paris saint germain",
    "paris saint-germain": "paris saint germain",
    "paris saint germain": "paris saint germain",
    "mamelodi": "mamelodi sundowns",
    "mamelodi sundowns": "mamelodi sundowns",
    "galo": "atletico mg",
    "timao": "corinthians",
    "verdao": "palmeiras",
    "tricolor": "sao paulo",
    "raposa": "cruzeiro",
}


def _clubes_conhecidos_contexto():
    """Retorna mapa `{nome_normalizado: clube_canonico}` para detectar conflito entre clube do texto e vínculo."""
    mapa = dict(_ALIASES_CLUBES_EXTRAS_CONTEXTO)
    fut = getattr(config, "FUTEBOL", None) or {}
    aliases = fut.get("aliases_placares") or {}
    for k, v in aliases.items():
        kn = re.sub(r"[^a-z0-9]+", " ", _norm(k)).strip()
        vn = re.sub(r"[^a-z0-9]+", " ", _norm(v)).strip()
        if kn and vn:
            mapa[kn] = vn
            mapa[vn] = vn
    for cl in (fut.get("clubes_destaque") or []):
        cn = re.sub(r"[^a-z0-9]+", " ", _norm(cl)).strip()
        if cn and cn not in mapa:
            mapa[cn] = cn
    return mapa


def _extrair_clube_canonico_vinculo(vinculo, mapa_clubes):
    """Identifica o clube ou seleção canônica citada no vínculo retornado (ex.: 'Flamengo', 'Seleção da Argélia')."""
    v_norm = re.sub(r"[^a-z0-9]+", " ", _norm(vinculo)).strip()
    if not v_norm:
        return ""
    m_sel_pt = re.search(r"\bselecao\s+(?:d[aeo]s?\s+)?([a-z]{3,}(?:\s+[a-z]{3,}){0,2})\b", v_norm)
    if m_sel_pt:
        return f"selecao {m_sel_pt.group(1).strip()}"
    m_sel_en = re.search(r"\b([a-z]{3,}(?:\s+[a-z]{3,}){0,1})\s+national\s+team\b", v_norm)
    if m_sel_en:
        return f"selecao {m_sel_en.group(1).strip()}"
    for cl_nome in sorted(mapa_clubes.keys(), key=len, reverse=True):
        if re.search(rf"\b{re.escape(cl_nome)}\b", v_norm):
            return mapa_clubes[cl_nome]
    return ""


def _termos_funcao_contexto():
    """Obtém grupos configuráveis de função (`tecnico` vs `jogador`) a partir de `config.json`."""
    cfg_fn = getattr(config, "GROUNDING_CONFLITO_CONTEXTO_FUNCAO", None) or {}
    tec = {
        _norm(x) for x in (cfg_fn.get("tecnico") or ["tecnico", "treinador", "comandante", "coach", "manager"])
        if str(x).strip()
    }
    jog = {
        _norm(x) for x in (
            cfg_fn.get("jogador")
            or ["jogador", "atleta", "atacante", "meia", "volante", "zagueiro", "goleiro", "lateral", "player", "striker"]
        )
        if str(x).strip()
    }
    return tec, jog


def validar_coerencia_contextual_vinculo(markdown, nome, vinculo, papel_item=""):
    """Valida se o vínculo retornado não colide com clube/função explícitos na seção onde o nome aparece.

    Retorna `(coerente: bool, motivo: str, hint_ctx: dict)`.
    """
    try:
        if not markdown or not nome or not vinculo:
            return True, "", {}
        rx_nome = re.compile(rf"(?<![A-Za-zÀ-ÿ0-9_-]){re.escape(nome)}(?![A-Za-zÀ-ÿ0-9_-])", re.I | re.U)
        secoes = re.split(r"(?m)^(?=##\s+)", str(markdown))
        secoes_com_nome = [s for s in secoes if rx_nome.search(s)]
        if not secoes_com_nome:
            return True, "", {}

        tec_terms, jog_terms = _termos_funcao_contexto()
        mapa_clubes = _clubes_conhecidos_contexto()
        clube_v = _extrair_clube_canonico_vinculo(vinculo, mapa_clubes)

        # Verifica primeiro conflito explícito de função (`técnico` vs `jogador`) na vizinhança de todas as menções.
        sinal_item = re.sub(r"[^a-z0-9]+", " ", _norm(f"{papel_item} {vinculo}")).strip()
        toks_item = set(sinal_item.split())
        item_eh_tec = bool(toks_item & tec_terms)
        item_eh_jog = bool(toks_item & jog_terms) and not item_eh_tec

        clubes_chaves_ord = sorted(mapa_clubes.keys(), key=len, reverse=True)
        for sec in secoes_com_nome:
            sec_limpa = "\n".join(
                ln for ln in sec.splitlines()
                if not _RE_ANCORA_VINCULOS.match(ln.strip()) and not ln.strip().startswith("> **Mem")
            )
            sec_norm = re.sub(r"[^a-z0-9]+", " ", _norm(sec_limpa)).strip()
            linhas_sec = [ln.strip() for ln in sec_limpa.splitlines() if ln.strip()]
            tit_sec_norm = re.sub(r"[^a-z0-9]+", " ", _norm(linhas_sec[0] if linhas_sec and linhas_sec[0].startswith("##") else "")).strip()
            paragrafos = [p.strip() for p in re.split(r"\n{2,}", sec_limpa) if p.strip()]
            clubes_sec = {
                mapa_clubes[c] for c in clubes_chaves_ord
                if re.search(rf"\b{re.escape(c)}\b", sec_norm)
            }
            clubes_tit = [
                mapa_clubes[c] for c in clubes_chaves_ord
                if tit_sec_norm and re.search(rf"\b{re.escape(c)}\b", tit_sec_norm)
            ]
            for par in paragrafos:
                if not rx_nome.search(par):
                    continue
                for frase in re.split(r"(?<=[.!?])\s+", par):
                    m_fr = rx_nome.search(frase)
                    if not m_fr:
                        continue
                    janela = frase[max(0, m_fr.start() - 60):min(len(frase), m_fr.end() + 55)]
                    jan_toks = set(re.sub(r"[^a-z0-9]+", " ", _norm(janela)).split())
                    ctx_tec = bool(jan_toks & tec_terms)
                    ctx_jog = bool(jan_toks & jog_terms) and not ctx_tec

                    fr_norm = re.sub(r"[^a-z0-9]+", " ", _norm(frase)).strip()
                    clubes_frase = [
                        mapa_clubes[c] for c in clubes_chaves_ord
                        if re.search(rf"\b{re.escape(c)}\b", fr_norm)
                    ]
                    if len(clubes_sec) == 1 and clubes_tit:
                        for c_t in clubes_tit:
                            if c_t not in clubes_frase:
                                clubes_frase.append(c_t)
                    func_hint = "tecnico" if ctx_tec else ("jogador" if ctx_jog else "")
                    hint = {"funcao": func_hint, "clubes": list(dict.fromkeys(clubes_frase))}

                    if (ctx_tec and item_eh_jog) or (ctx_jog and item_eh_tec):
                        return False, f"papel conflitante ({func_hint or 'contexto'} vs '{vinculo}')", hint

                    # Em modalidades individuais explícitas (tênis, dardos, surfe, boxe), bloqueia siglas obscuras sem sentido de clube.
                    if _eh_sigla_desconhecida_curta(vinculo) and re.search(
                        r"\b(?:tenis|tennis|roland\s+garros|wimbledon|us\s+open|australian\s+open|grand\s+slam|"
                        r"masters\s+1000|atp|wta|dardos|darts|pdc|boxe|surfe|wsl|golfe)\b",
                        f"{sec_norm} {fr_norm}",
                    ):
                        return False, f"sigla sem lastro '{vinculo}' em esporte individual", hint

                    # Só invalida por clube/seleção distinta quando a própria frase/seção liga a pessoa ao clube explícito
                    # (incluindo verbos de cargo/passagem como 'substituído por', 'estreou', 'assumiu', 'gestão', 'demissão')
                    # e não se trata de negociação aberta.
                    menciona_selecao_v = bool(
                        clube_v.startswith("selecao ")
                        and re.search(rf"\b{re.escape(clube_v.replace('selecao ', ''))}\b", sec_norm)
                    )
                    if (
                        clube_v
                        and clube_v not in clubes_sec
                        and not menciona_selecao_v
                        and clubes_frase
                        and not _eh_contexto_negociacao_aberta(frase, vinculo_atual=vinculo)
                        and (
                            ctx_tec
                            or ctx_jog
                            or bool(
                                re.search(
                                    r"\b(?:equipe|time|clube|selecao|elenco|comando|gestao|substituido\s+por|"
                                    r"assumiu|comandou|estreou|demissao|contratado|titulo|treinou|dirigiu)\b",
                                    fr_norm,
                                )
                            )
                        )
                    ):
                        clube_fr_txt = clubes_frase[0]
                        return (
                            False,
                            f"clube '{vinculo}' ausente na seção que vincula a '{clube_fr_txt}'",
                            hint,
                        )
        return True, "", {}
    except Exception:
        return True, "", {}


_TERMOS_CARGO_REDUNDANTE_FRASE = frozenset({
    "writer", "author", "columnist", "journalist", "editor", "reporter",
    "correspondent", "contributor", "escritor", "escritora", "colunista",
    "jornalista", "autor", "autora", "redator", "redatora",
})

_SUBSTANTIVOS_CARGO_PREFIXO_IMEDIATO = frozenset({
    "ministro", "ministra", "minister", "senador", "senadora", "senator",
    "deputado", "deputada", "governador", "governadora", "governor",
    "prefeito", "prefeita", "mayor", "presidente", "president", "premier",
    "juiz", "juiza", "desembargador", "desembargadora", "procurador", "procuradora",
    "secretario", "secretaria", "secretary", "diretor", "diretora", "director",
    "ceo", "cfo", "cto", "tecnico", "tecnica", "treinador", "treinadora", "coach",
    "chanceler", "embaixador", "embaixadora", "relator", "relatora",
})

_PADROES_NEGOCIACAO_ABERTA_PADRAO = (
    r"\bpr[óo]xim[oa]\s+(?:a[o]?|d[eo])\b",
    r"\bperto\s+d[eo]\b",
    r"\bnegocia\s+com\b",
    r"\bem\s+negocia[çc][ãa]o\s+com\b",
    r"\bconversas?\s+(?:avan[çc]adas?\s+)?com\b",
    r"\bna\s+mira\s+d[eo]\b",
    r"\balvo\s+d[eo]\b",
    r"\binteresse\s+d[eo]\b",
    r"\bsondad[oa]\s+pel[oa]\b",
    r"\bcotad[oa]\s+n[oa]\b",
    r"\bencaminhou\s+acerto\s+com\b",
    r"\bpode\s+(?:refor[çc]ar|assinar\s+com|fechar\s+com|ir\s+para)\b",
    r"\bprestes\s+a\s+(?:assinar|fechar)\b",
)


def _eh_contexto_negociacao_aberta(texto: str, vinculo_atual: str = "") -> bool:
    """Detecta menções explícitas de transferência/negociação em aberto para silenciar falso conflito web."""
    pats = list(getattr(config, "GROUNDING_PADROES_NEGOCIACAO_ABERTA", None) or _PADROES_NEGOCIACAO_ABERTA_PADRAO)
    alvo = f"{vinculo_atual} {texto}".strip()
    if not alvo:
        return False
    for pat in pats:
        try:
            if re.search(pat, alvo, re.I):
                return True
        except re.error:
            continue
    return False


def _eh_cargo_obsoleto_para_entidade(nome, vinculo):
    """Bloqueia cargos/títulos obsoletos explicitamente listados em `config.json` (ex.: `Mark Carney` -> `Special Envoy`)."""
    try:
        mapa = getattr(config, "GROUNDING_CARGOS_OBSOLETOS_ENTIDADES", None) or {}
        if not isinstance(mapa, dict) or not mapa:
            return False
        n_norm = _norm(nome)
        v_norm = re.sub(r"[^a-z0-9]+", " ", _norm(vinculo)).strip()
        if not n_norm or not v_norm:
            return False
        for k, lista in mapa.items():
            if _norm(k) == n_norm:
                for c in (lista or ()):
                    c_norm = re.sub(r"[^a-z0-9]+", " ", _norm(str(c))).strip()
                    if c_norm and c_norm in v_norm:
                        return True
        return False
    except Exception:
        return False


_ORGAOS_VINCULADOS_A_CARGO_PREFIXO = {
    "ministro": frozenset({"stf", "supremo", "stj", "tse", "tcu", "fazenda", "justica", "defesa", "saude", "educacao"}),
    "ministra": frozenset({"stf", "supremo", "stj", "tse", "tcu", "fazenda", "justica", "defesa", "saude", "educacao"}),
    "presidente": frozenset({"stf", "supremo", "stj", "tse", "tcu", "bc", "bcb", "banco", "senado", "camara", "congresso", "petrobras", "bndes"}),
    "relator": frozenset({"stf", "supremo", "stj", "tse", "tcu", "senado", "camara", "cpmi", "cpi"}),
    "relatora": frozenset({"stf", "supremo", "stj", "tse", "tcu", "senado", "camara", "cpmi", "cpi"}),
    "procurador": frozenset({"pgr", "mpf"}),
    "procuradora": frozenset({"pgr", "mpf"}),
}


def _vinculo_redundante_na_frase(linha, inicio, fim, vinculo, titulo_h2=""):
    """Retorna True se cargo/órgão já precede o nome (mesmo com vírgula apositiva), cargo editorial é literal ou clube já está explícito."""
    try:
        stop = {"for", "the", "and", "of", "at", "in", "on", "to", "a", "an", "de", "da", "do", "das", "dos", "para", "por", "em", "no", "na", "nos", "nas"}
        v_norm = _norm(vinculo)
        toks_v_curtos = [
            t for t in re.findall(r"[a-z0-9]{2,}", v_norm)
            if t not in stop
        ]
        if not toks_v_curtos:
            return False

        # Por quê: bloqueia injeção redundante tanto sem vírgula ('O ministro Flávio Dino' + 'STF'/'Ministro do STF')
        # quanto com vírgula apositiva ('O presidente do STF, Edson Fachin,' + 'Presidente do STF').
        antes_bruto = linha[max(0, inicio - 70):inicio]
        corte_frase = max(
            antes_bruto.rfind("."),
            antes_bruto.rfind("!"),
            antes_bruto.rfind("?"),
            antes_bruto.rfind(";"),
        )
        oracao_anterior = antes_bruto[corte_frase + 1:] if corte_frase >= 0 else antes_bruto
        # Remove no máximo uma vírgula apositiva final ('O presidente do STF, ') preservando fronteiras anteriores (', e o presidente...').
        oracao_sem_virg_aposto = re.sub(r",\s*$", "", oracao_anterior)
        corte_suboracao = oracao_sem_virg_aposto.rfind(",")
        prefixo_aposto = _norm(
            oracao_sem_virg_aposto[corte_suboracao + 1:] if corte_suboracao >= 0 else oracao_sem_virg_aposto
        ).strip()
        toks_prefixo = set(re.findall(r"[a-z0-9]{2,}", prefixo_aposto))
        cargos_no_prefixo = toks_prefixo & _SUBSTANTIVOS_CARGO_PREFIXO_IMEDIATO
        cargos_vinculo = {t for t in toks_v_curtos if t in _SUBSTANTIVOS_CARGO_PREFIXO_IMEDIATO}

        if "prime minister" in v_norm and prefixo_aposto.endswith("prime minister"):
            return True
        # Todos os tokens significativos do vínculo já estão no aposto que antecede o nome ('o presidente do STF, Edson Fachin').
        if toks_v_curtos and all(t in toks_prefixo for t in toks_v_curtos):
            return True
        # O mesmo substantivo de cargo já antecede o nome ('ministro André Mendonça' / 'o presidente do BC, Gabriel Galípolo,').
        if cargos_vinculo and (cargos_vinculo & cargos_no_prefixo):
            # Se o prefixo traz outro órgão explícito conflitante, só bloqueia quando não há conflito; aqui ambos descrevem o mesmo cargo.
            resto_v = set(toks_v_curtos) - cargos_vinculo
            if not resto_v or (resto_v & toks_prefixo) or not antes_bruto.rstrip().endswith(","):
                return True
        # Substantivo de cargo antecede o nome e o vínculo é apenas a sigla/órgão correspondente ('O ministro Flávio Dino' + 'STF').
        for cg in cargos_no_prefixo:
            orgaos_cg = _ORGAOS_VINCULADOS_A_CARGO_PREFIXO.get(cg)
            if orgaos_cg and set(toks_v_curtos) <= orgaos_cg:
                return True

        toks_v = [t for t in toks_v_curtos if len(t) >= 3]
        janela = _norm(f"{linha[max(0, inicio - 85):inicio]} {linha[fim:min(len(linha), fim + 85)]}")
        toks_j = set(re.findall(r"[a-z0-9]{2,}", janela))
        if toks_v and any(t in _TERMOS_CARGO_REDUNDANTE_FRASE for t in toks_v):
            return all(t in toks_j for t in toks_v)
        # Se o próprio vínculo (clube/empresa/órgão, ou núcleo distintivo de clube composto como 'Bragantino'
        # em 'Red Bull Bragantino' / 'Bayern' em 'Bayern de Munique') já aparece na mesma frase fora do próprio
        # nome, evita duplicações como 'Manuel Neuer (Bayern de Munique), do Bayern de Munique' ou
        # 'Riquelme Felipe (Red Bull Bragantino) ao Bragantino', mesmo quando ausente do título `##`.
        antes_sent = linha[:inicio]
        depois_sent = linha[fim:]
        ini_sent = max(antes_sent.rfind("."), antes_sent.rfind("!"), antes_sent.rfind("?")) + 1
        fim_rel = min(
            [p for p in (depois_sent.find("."), depois_sent.find("!"), depois_sent.find("?")) if p >= 0]
            or [len(depois_sent)]
        )
        sent_sem_nome = _norm(f"{antes_sent[ini_sent:]} {depois_sent[:fim_rel]}")
        if len(v_norm) >= 4:
            if re.search(rf"\b{re.escape(v_norm)}\b", sent_sem_nome):
                return True
            stop_clube_nuc = {
                "red", "bull", "real", "borussia", "athletico", "atletico", "club", "clube",
                "sport", "esporte", "futebol", "inter", "internazionale", "de", "da", "do", "dos", "das",
            }
            toks_nuc = [t for t in toks_v if len(t) >= 5 and t not in stop_clube_nuc]
            if toks_nuc and any(re.search(rf"\b{re.escape(tn)}\b", sent_sem_nome) for tn in toks_nuc):
                # Só aplica núcleo se o vínculo não for cargo público composto ('presidente do stf' já tratado acima).
                if not (cargos_vinculo & _SUBSTANTIVOS_CARGO_PREFIXO_IMEDIATO):
                    return True
        if titulo_h2 and len(v_norm) >= 4:
            tit_n = _norm(titulo_h2)
            if re.search(rf"\b{re.escape(v_norm)}\b", tit_n) and re.search(rf"\b{re.escape(v_norm)}\b", janela):
                return True
        return False
    except Exception:
        return False


def _eh_autoconfronto_imediato(trecho_pos, vinculo, linha_completa=""):
    """Detecta autovinculação impossível (`Lucho Acosta (Botafogo) contra o Botafogo`) fora de gol contra."""
    if not trecho_pos or not vinculo:
        return False
    if re.search(r"\bgol\s+contra\b", str(linha_completa or ""), re.I):
        return False
    v_norm = _norm(vinculo)
    if len(v_norm) < 3:
        return False
    janela = _norm(str(trecho_pos)[:65])
    # Remove eventual parêntese inicial `(Botafogo)` para checar o marcador adversário logo em seguida.
    janela = re.sub(r"^\s*\([^)]{1,55}\)\s*\.?\s*", "", janela)
    rx = re.compile(
        rf"^(?:[.,;:]\s*)?(?:contra|diante\s+d[oa]|sobre\s+[oa]|frente\s+a[o]?|ante\s+[oa]|vs\.?)\s+(?:[oa]s?\s+)?{re.escape(v_norm)}\b"
    )
    return bool(rx.search(janela.strip()))


def aplicar_vinculos_entidades(markdown, entidades_confirmadas):
    """Injeta ou corrige ` (<Clube>)` de forma determinística na 1ª menção por seção quando confiança == 'alta'."""
    detalhes = {
        "injetados": [],
        "corrigidos": [],
        "preservados_conflito_web": [],
        "autoconfrontos_bloqueados": [],
        "confirmados_iguais": [],
        "ignorados_confianca": [],
        "ignorados_ja_explicitos": [],
        "ignorados_vinculo_invalido": [],
        "ignorados_parentese_protegido": [],
        "ignorados_fronteira_nome_composto": [],
        "ignorados_papel_incompativel": [],
        "ignorados_conflito_contextual": [],
        "alertas_causalidade": [],
    }
    if not markdown or not entidades_confirmadas:
        return markdown, detalhes

    aptos = []
    for item in entidades_confirmadas:
        if not isinstance(item, dict):
            continue
        nome = re.sub(r"\s+", " ", str(item.get("nome") or "").strip())
        vinculo = re.sub(r"\s+", " ", str(item.get("vinculo") or "").strip())
        conf = str(item.get("confianca") or "").strip().lower()
        papel = str(item.get("papel") or "").strip().lower()
        if not nome or not vinculo or _eh_partido_ou_instituicao(nome):
            continue
        if len(vinculo) < 2 or len(vinculo) > 55 or any(c in vinculo for c in "[]()\n\r"):
            detalhes["ignorados_vinculo_invalido"].append(f"{nome} ({vinculo})")
            continue
        if _vinculo_redundante_ou_autoreferencial(nome, vinculo) or _eh_vinculo_generico_bloqueado(vinculo):
            detalhes["ignorados_vinculo_invalido"].append(f"{nome} -> ({vinculo})")
            continue
        if conf != "alta":
            detalhes["ignorados_confianca"].append(f"{nome} ({conf or 'indefinida'})")
            continue
        coerente, motivo_ctx, _ = validar_coerencia_contextual_vinculo(markdown, nome, vinculo, papel_item=papel)
        if not coerente:
            detalhes["ignorados_conflito_contextual"].append(f"{nome} ({vinculo}): {motivo_ctx}")
            if motivo_ctx.startswith("papel conflitante"):
                detalhes["ignorados_papel_incompativel"].append(f"{nome} ({vinculo})")
            logger.warning(
                f"WARNING: vínculo descartado por conflito contextual: {nome} ({vinculo}) — {motivo_ctx}"
            )
            continue
        aptos.append((nome, vinculo, papel))

    if not aptos:
        return markdown, detalhes

    # Prioriza nomes mais longos antes de eventuais subnomes.
    aptos.sort(key=lambda x: -len(x[0]))

    linhas = markdown.splitlines()
    novas_linhas = []
    secao_ignorada = False
    titulo_h2_atual = ""
    injetados_na_secao = set()

    for linha in linhas:
        stripped = linha.strip()
        if stripped.startswith("# "):
            secao_ignorada = False
            titulo_h2_atual = ""
            novas_linhas.append(linha)
            continue
        if stripped.startswith("## "):
            titulo_h2_atual = stripped[3:].strip()
            secao_ignorada = bool(_RE_SECOES_IGNORADAS.match(titulo_h2_atual))
            injetados_na_secao = set()
            novas_linhas.append(linha)
            continue
        if (
            not stripped
            or stripped.startswith("### ")
            or stripped.startswith(">")
            or secao_ignorada
        ):
            novas_linhas.append(linha)
            continue

        atual = linha
        for nome, vinculo, papel in aptos:
            chave = _norm(nome)
            if chave in injetados_na_secao:
                continue
            rx = re.compile(
                rf"(?<![A-Za-zÀ-ÿ0-9_-])((?:\*\*|\*)?{re.escape(nome)}(?:\*\*|\*)?)(?![A-Za-zÀ-ÿ0-9_-])",
                re.U,
            )
            spans_protegidos = [
                (ml.start(), ml.end())
                for ml in re.finditer(r"\[[^\]]+\]\([^)]+\)|https?://\S+", atual)
            ] + _spans_parenteses(atual)
            m_valido = None
            motivo_bloqueio = ""
            for m_cand in rx.finditer(atual):
                s_i, e_i = m_cand.start(1), m_cand.end(1)
                if _esta_em_spans(s_i, e_i, spans_protegidos):
                    continue
                prefixo = atual[:s_i]
                if prefixo.count("(") > prefixo.count(")"):
                    continue
                if _eh_subnome_de_nome_composto(atual, s_i, e_i):
                    motivo_bloqueio = "fronteira"
                    continue
                if _papel_contexto_incompativel(atual, s_i, vinculo, papel_item=papel):
                    motivo_bloqueio = "papel"
                    continue
                m_valido = m_cand
                break
            if not m_valido:
                if motivo_bloqueio == "fronteira":
                    detalhes["ignorados_fronteira_nome_composto"].append(f"{nome} ({vinculo})")
                elif motivo_bloqueio == "papel":
                    detalhes["ignorados_papel_incompativel"].append(f"{nome} ({vinculo})")
                continue

            trecho_pos = atual[m_valido.end(1):]
            m_enfase = re.match(r"^((?:\*\*|\*)+)", trecho_pos)
            desloc_enfase = len(m_enfase.group(1)) if m_enfase else 0
            m_par = _RE_VINCULO_PARENTETICO.match(trecho_pos[desloc_enfase:])
            if m_par:
                vinculo_atual = re.sub(r"\s+", " ", m_par.group(1).strip())
                if _eh_parentese_protegido_nao_vinculo(vinculo_atual, nome):
                    detalhes["ignorados_parentese_protegido"].append(f"{nome} ({vinculo_atual})")
                    injetados_na_secao.add(chave)
                    continue
                if _eh_parentese_origem_ex_ou_apelido_curto(
                    vinculo_atual,
                    nome,
                    vinculo_web=vinculo,
                    contexto_secao=f"{titulo_h2_atual} {atual}",
                ):
                    # Parêntese de origem (`ex-Clube`) ou apelido curto (`Bap`): preserva sem gerar aviso de conflito web.
                    detalhes["ignorados_parentese_protegido"].append(f"{nome} ({vinculo_atual})")
                    injetados_na_secao.add(chave)
                    continue
                if _eh_contexto_negociacao_aberta(f"{titulo_h2_atual} {atual}", vinculo_atual=vinculo_atual):
                    # Negociação/sondagem em aberto ('próximo ao Grêmio', 'negocia com'): preserva sem alarme falso de conflito web.
                    detalhes["ignorados_parentese_protegido"].append(f"{nome} ({vinculo_atual})")
                    injetados_na_secao.add(chave)
                    continue
                if _vinculos_equivalentes(vinculo_atual, vinculo):
                    detalhes["ignorados_ja_explicitos"].append(nome)
                    detalhes["confirmados_iguais"].append(f"{nome} ({vinculo_atual})")
                    injetados_na_secao.add(chave)
                    continue
                autoconfronto_atual = _eh_autoconfronto_imediato(trecho_pos[desloc_enfase:], vinculo_atual, atual)
                autoconfronto_web = _eh_autoconfronto_imediato(trecho_pos[desloc_enfase:], vinculo, atual)
                eh_cargo_ex_web = bool(re.match(r"^ex[\s-]", vinculo, re.I)) and not bool(
                    re.search(r"\batual\b", atual, re.I)
                )
                if _eh_nome_unico_ambiguo(nome):
                    # Prenome único (ex.: 'Robert (Chapecoense)') não deve gerar alerta ou sobrescrita por homônimo web.
                    detalhes["ignorados_ja_explicitos"].append(nome)
                    detalhes["confirmados_iguais"].append(f"{nome} ({vinculo_atual})")
                    injetados_na_secao.add(chave)
                    continue
                if bool(getattr(config, "GROUNDING_PRESERVAR_VINCULO_TEXTO", True)) and not (
                    autoconfronto_atual and not autoconfronto_web
                ):
                    # Não sobrescreve vínculo já explícito na matéria do dia (exceto autoconfronto impossível);
                    # registra separadamente em `preservados_conflito_web` sem logar falsamente como "corrigido".
                    injetados_na_secao.add(chave)
                    detalhes["preservados_conflito_web"].append(f"{nome}: ({vinculo_atual}) vs web ({vinculo})")
                    detalhes["ignorados_conflito_contextual"].append(
                        f"{nome}: preservado ({vinculo_atual}) em vez de ({vinculo})"
                    )
                    detalhes["alertas_causalidade"].append({
                        "acao": "preservado_conflito_web",
                        "cargo_historico": eh_cargo_ex_web,
                        "nome": nome,
                        "de": vinculo_atual,
                        "para": vinculo,
                        "trecho": atual.strip()[:180],
                    })
                    sufixo_ex = " [divergência de cargo histórico Ex-...]" if eh_cargo_ex_web else ""
                    logger.warning(
                        f"[yellow]⚠ Grounding preservou vínculo explícito do texto: {escape(nome)} "
                        f"({escape(vinculo_atual)}) vs web ({escape(vinculo)}){sufixo_ex} — revisão humana recomendada.[/yellow]"
                    )
                    continue
                if autoconfronto_web:
                    injetados_na_secao.add(chave)
                    detalhes["autoconfrontos_bloqueados"].append(f"{nome}: ({vinculo})")
                    detalhes["alertas_causalidade"].append({
                        "acao": "autoconfronto_suspeito",
                        "nome": nome,
                        "de": vinculo_atual,
                        "para": vinculo,
                        "trecho": atual.strip()[:180],
                    })
                    continue
                if _eh_nome_unico_ambiguo(nome):
                    continue
                pos_ini = m_valido.end(1) + desloc_enfase + m_par.start()
                pos_fim = m_valido.end(1) + desloc_enfase + m_par.end()
                atual = f"{atual[:pos_ini]} ({vinculo}){atual[pos_fim:]}"
                injetados_na_secao.add(chave)
                detalhes["corrigidos"].append(f"{nome}: ({vinculo_atual}) -> ({vinculo})")
                if _RE_MARCADOR_CAUSAL.search(atual) or autoconfronto_atual:
                    detalhes["alertas_causalidade"].append({
                        "acao": "corrigido_no_texto",
                        "nome": nome,
                        "de": vinculo_atual,
                        "para": vinculo,
                        "trecho": atual.strip()[:180],
                    })
                    logger.warning(
                        f"[yellow]⚠ [vinculo_corrigido_revisar_causalidade] Grounding alterou {escape(nome)} "
                        f"({escape(vinculo_atual)}) -> ({escape(vinculo)}): "
                        f"{escape(atual.strip()[:140])}[/yellow]"
                    )
                else:
                    logger.warning(
                        f"[yellow]⚠ Grounding corrigiu vínculo incorreto: {escape(nome)} "
                        f"({escape(vinculo_atual)}) -> ({escape(vinculo)}) — revise possível consequência narrativa "
                        f"ligada ao clube anterior.[/yellow]"
                    )
                continue

            # Bloqueia cargos obsoletos configurados explicitamente (ex.: `Mark Carney` -> `Special Envoy`).
            if _eh_cargo_obsoleto_para_entidade(nome, vinculo):
                injetados_na_secao.add(chave)
                continue

            # Não injeta vínculo da web às cegas para prenome único sem sobrenome (alto risco de homônimo).
            if _eh_nome_unico_ambiguo(nome):
                continue

            # Bloqueia autovinculação absurda (`Lucho Acosta (Botafogo) contra o Botafogo`) antes de injetar.
            if _eh_autoconfronto_imediato(trecho_pos, vinculo, atual):
                injetados_na_secao.add(chave)
                detalhes["autoconfrontos_bloqueados"].append(f"{nome}: ({vinculo})")
                detalhes["alertas_causalidade"].append({
                    "acao": "autoconfronto_suspeito",
                    "nome": nome,
                    "de": "",
                    "para": vinculo,
                    "trecho": atual.strip()[:180],
                })
                logger.warning(
                    f"[yellow]⚠ [autoconfronto_suspeito] Bloqueada injeção de {escape(nome)} ({escape(vinculo)}) "
                    f"diante de marcador adversário igual ao próprio clube.[/yellow]"
                )
                continue

            # Evita repetir "(Vinculo)" se já houver menção explícita igual na linha ou cargo redundante na própria frase.
            if re.search(rf"{re.escape(nome)}(?:\*\*|\*)?\s*\(\s*{re.escape(vinculo)}\s*\)", atual, re.I):
                detalhes["ignorados_ja_explicitos"].append(nome)
                detalhes["confirmados_iguais"].append(f"{nome} ({vinculo})")
                injetados_na_secao.add(chave)
                continue
            if _vinculo_redundante_na_frase(atual, m_valido.start(1), m_valido.end(1), vinculo, titulo_h2=titulo_h2_atual):
                detalhes["ignorados_ja_explicitos"].append(nome)
                detalhes["confirmados_iguais"].append(f"{nome} ({vinculo})")
                injetados_na_secao.add(chave)
                continue
            # Evita deixar ponto órfão de abreviação (`Neymar Jr (Santos). até`) antes de continuação em minúscula.
            pos_inj = m_valido.end(1)
            sufixo_pos = atual[pos_inj:]
            if re.search(r"\b(?:Jr|Sr|Dr|Dra)$", nome) and re.match(r"^\.\s+[a-zà-ÿ]", sufixo_pos):
                sufixo_pos = sufixo_pos[1:]
            atual = f"{atual[:pos_inj]} ({vinculo}){sufixo_pos}"
            injetados_na_secao.add(chave)
            detalhes["injetados"].append(f"{nome} -> ({vinculo})")

        novas_linhas.append(atual)

    return "\n".join(novas_linhas), detalhes


def enriquecer_vinculos_entidades_detalhado(
    markdown,
    programa="",
    idioma="pt",
    data_referencia="",
    consultor=None,
    programas_habilitados=None,
    ativo=None,
    timeout=None,
    max_entidades=None,
    perfil=None,
    rss_fetcher=None,
    gerenciador_gemini=None,
    caminho_cache=None,
    ttl_cache_horas=None,
    usar_cache=True,
    agora_epoch=None,
):
    """Etapa seletiva e fail-open de verificação e auditoria zero-trust de vínculos por perfil de programa."""
    perfil_efetivo = perfil or obter_perfil_grounding(programa)
    t0_grounding = time.perf_counter()
    info = {
        "acionado": False,
        "motivo_skip": "",
        "perfil": perfil_efetivo,
        "provedor_usado": "",
        "modelo": "",
        "segundos": 0.0,
        "candidatos_qtd": 0,
        "injetados_qtd": 0,
        "descartados_evidencia": 0,
        "fallbacks_429": 0,
        "entidades_consultadas": [],
        "injetados": [],
        "corrigidos": [],
        "confirmados_iguais": [],
        "ignorados_confianca": [],
        "ignorados_ja_explicitos": [],
        "ignorados_parentese_protegido": [],
        "alertas_causalidade": [],
        "ancora_topo_inserida": False,
        "cache_hits": 0,
        "cache_misses": 0,
    }
    try:
        if not markdown or not str(markdown).strip():
            info["motivo_skip"] = "markdown_vazio"
            return markdown, info
        if grounding_entidades_desativado():
            info["motivo_skip"] = "kill_switch_env"
            return markdown, info
        flag_ativo = config.GROUNDING_ENTIDADES_ATIVO if ativo is None else bool(ativo)
        if not flag_ativo:
            info["motivo_skip"] = "desativado_config"
            return markdown, info
        if not programa_habilitado_grounding(programa, programas_habilitados=programas_habilitados):
            info["motivo_skip"] = "programa_nao_habilitado"
            return markdown, info

        markdown_limpo_rot, rot_rem = remover_rotulos_genericos_entidades(markdown)
        if rot_rem:
            markdown = markdown_limpo_rot
            info["rotulos_genericos_removidos"] = rot_rem
            log_detalhe.info(
                f"[dim]  🧹 Grounding ({escape(programa)}): removido(s) {len(rot_rem)} rótulo(s) genérico(s) "
                f"({escape(', '.join(rot_rem[:4]))}).[/dim]"
            )

        candidatos = extrair_entidades_ambiguas(
            markdown,
            max_entidades=max_entidades,
            perfil=perfil_efetivo,
        )
        if not candidatos:
            info["motivo_skip"] = "nenhuma_entidade_ambigua"
            return markdown, info

        info["acionado"] = True
        info["entidades_consultadas"] = [c["nome"] for c in candidatos]
        info["candidatos_qtd"] = len(candidatos)

        ttl_ef = float(getattr(config, "GROUNDING_CACHE_TTL_HORAS", 48.0) if ttl_cache_horas is None else ttl_cache_horas)
        agora_ep = time.time() if agora_epoch is None else float(agora_epoch)

        if consultor is not None:
            confirmadas = consultor(candidatos, data_edicao=data_referencia, idioma=idioma, timeout=timeout) or []
            info["provedor_usado"] = "consultor_custom"
        else:
            confirmadas = []
            faltantes = list(candidatos)
            cache_ativo = bool(usar_cache and ttl_ef > 0)
            mapa_cache = {}
            if cache_ativo:
                with _LOCK_CACHE_GROUNDING:
                    mapa_cache = carregar_cache_grounding(
                        caminho=caminho_cache,
                        ttl_horas=ttl_ef,
                        agora_epoch=agora_ep,
                    )
                faltantes = []
                for cand in candidatos:
                    ch_cache = _chave_cache_entidade(cand["nome"], perfil=perfil_efetivo, idioma=idioma)
                    hit = mapa_cache.get(ch_cache)
                    if hit:
                        confirmadas.append({
                            "nome": cand["nome"],
                            "vinculo": hit["vinculo"],
                            "confianca": "alta",
                        })
                    else:
                        faltantes.append(cand)
                info["cache_hits"] = len(confirmadas)
                info["cache_misses"] = len(faltantes)
                log_detalhe.info(
                    f"[dim]  ℹ Grounding cache ({escape(programa)}): "
                    f"hits={info['cache_hits']}, misses={info['cache_misses']} (TTL={ttl_ef:.0f}h)[/dim]"
                )

            provedor_usado = "cache" if confirmadas and not faltantes else ""
            novos_confirmados = []
            tel_grounding = {"modelo_usado": "", "descartados_evidencia": 0, "fallbacks_429": 0}
            if faltantes:
                novos_confirmados, prov_remoto = consultar_vinculos_gemini_search(
                    faltantes,
                    data_edicao=data_referencia,
                    timeout=timeout,
                    retornar_meta=True,
                    perfil=perfil_efetivo,
                    idioma=idioma,
                    rss_fetcher=rss_fetcher,
                    gerenciador_gemini=gerenciador_gemini,
                    telemetria_out=tel_grounding,
                )
                provedor_usado = prov_remoto or ("cache" if confirmadas else "nenhum")
                confirmadas.extend(novos_confirmados or [])
                info["modelo"] = tel_grounding.get("modelo_usado") or ""
                info["descartados_evidencia"] = int(tel_grounding.get("descartados_evidencia", 0))
                info["fallbacks_429"] = int(tel_grounding.get("fallbacks_429", 0))

                if cache_ativo and novos_confirmados:
                    alterou_cache = False
                    for item in novos_confirmados:
                        if not isinstance(item, dict):
                            continue
                        n_it = re.sub(r"\s+", " ", str(item.get("nome") or "").strip())
                        v_it = re.sub(r"\s+", " ", str(item.get("vinculo") or "").strip())
                        c_it = str(item.get("confianca") or "").strip().lower()
                        p_it = str(item.get("papel") or "").strip().lower()
                        if (
                            c_it == "alta"
                            and n_it
                            and v_it
                            and _eh_candidato_pessoa_valido(n_it)
                            and not _vinculo_redundante_ou_autoreferencial(n_it, v_it)
                            and not _eh_vinculo_generico_bloqueado(v_it)
                            and not _eh_parentese_protegido_nao_vinculo(v_it, n_it)
                            and validar_coerencia_contextual_vinculo(markdown, n_it, v_it, papel_item=p_it)[0]
                        ):
                            ch_cache = _chave_cache_entidade(n_it, perfil=perfil_efetivo, idioma=idioma)
                            mapa_cache[ch_cache] = {
                                "nome": n_it,
                                "vinculo": v_it,
                                "confianca": "alta",
                                "ts": agora_ep,
                            }
                            alterou_cache = True
                    if alterou_cache:
                        with _LOCK_CACHE_GROUNDING:
                            salvar_cache_grounding(
                                mapa_cache,
                                caminho=caminho_cache,
                                ttl_horas=ttl_ef,
                                agora_epoch=agora_ep,
                            )
            elif provedor_usado == "cache":
                info["modelo"] = "cache"

            info["provedor_usado"] = provedor_usado or "nenhum"

        # Filtra vínculos contextualmente conflitantes (homônimos como 'Luis Henrique' vs 'técnico PSG') antes de injetar ou ancorar.
        confirmadas_coerentes = []
        conflitos_desambig = []
        for item in (confirmadas or []):
            if not isinstance(item, dict):
                continue
            n_it = re.sub(r"\s+", " ", str(item.get("nome") or "").strip())
            v_it = re.sub(r"\s+", " ", str(item.get("vinculo") or "").strip())
            p_it = str(item.get("papel") or "").strip().lower()
            c_it = str(item.get("confianca") or "").strip().lower()
            if c_it == "alta" and n_it and v_it:
                coer, mot_ctx, hint_ctx = validar_coerencia_contextual_vinculo(markdown, n_it, v_it, papel_item=p_it)
                if not coer:
                    logger.warning(
                        f"WARNING: vínculo descartado por conflito contextual: {n_it} ({v_it}) — {mot_ctx}"
                    )
                    conflitos_desambig.append((n_it, hint_ctx))
                    continue
            confirmadas_coerentes.append(item)

        # Tenta desambiguar homônimos passando o contexto explícito da seção (`funcao` + `clubes`) quando houver conflito.
        if conflitos_desambig and (consultor is not None or gerenciador_gemini is not None or (config.GEMINI_API_KEYS or [])):
            cands_des = []
            mapa_cands_orig = {c.get("nome", ""): c for c in candidatos}
            for n_confl, hint_ctx in conflitos_desambig:
                partes_ctx = [p for p in [hint_ctx.get("funcao", ""), " ".join(hint_ctx.get("clubes") or [])] if p]
                ctx_str = " ".join(partes_ctx).strip()
                base_c = dict(mapa_cands_orig.get(n_confl) or {"nome": n_confl})
                if ctx_str:
                    base_c["contexto"] = f"{base_c.get('contexto', '')} [{ctx_str}]".strip()
                    base_c["query_desambiguacao"] = f"{n_confl} {ctx_str}".strip()
                cands_des.append(base_c)
            try:
                if consultor is not None:
                    res_des = consultor(cands_des, data_edicao=data_referencia, idioma=idioma, timeout=timeout) or []
                else:
                    res_des, _ = consultar_vinculos_gemini_search(
                        cands_des,
                        data_edicao=data_referencia,
                        timeout=timeout,
                        retornar_meta=True,
                        perfil=perfil_efetivo,
                        idioma=idioma,
                        rss_fetcher=rss_fetcher,
                        gerenciador_gemini=gerenciador_gemini,
                    )
                for item_d in (res_des or []):
                    if not isinstance(item_d, dict):
                        continue
                    n_d = re.sub(r"\s+", " ", str(item_d.get("nome") or "").strip())
                    v_d = re.sub(r"\s+", " ", str(item_d.get("vinculo") or "").strip())
                    c_d = str(item_d.get("confianca") or "").strip().lower()
                    p_d = str(item_d.get("papel") or "").strip().lower()
                    if c_d == "alta" and n_d and v_d:
                        coer_d, mot_d, _ = validar_coerencia_contextual_vinculo(markdown, n_d, v_d, papel_item=p_d)
                        if coer_d:
                            confirmadas_coerentes.append(item_d)
                        else:
                            logger.warning(
                                f"WARNING: vínculo descartado por conflito contextual pós-desambiguação: {n_d} ({v_d}) — {mot_d}"
                            )
            except Exception as exc_des:
                logger.debug(f"[Grounding] Desambiguação contextual ignorada (fail-open): {exc_des}")

        confirmadas = confirmadas_coerentes
        novo_md, detalhes = aplicar_vinculos_entidades(markdown, confirmadas or [])
        novo_md, corrs_ex = normalizar_cargos_ex_entidades_detalhado(
            novo_md,
            entidades_confirmadas=confirmadas or [],
            caminho_cache=caminho_cache,
            usar_cache=True,
        )
        info["injetados"] = detalhes["injetados"]
        info["injetados_qtd"] = len(detalhes["injetados"])
        info["corrigidos"] = list(detalhes["corrigidos"]) + list(corrs_ex)
        info["preservados_conflito_web"] = list(detalhes.get("preservados_conflito_web") or [])
        info["autoconfrontos_bloqueados"] = list(detalhes.get("autoconfrontos_bloqueados") or [])
        info["ignorados_conflito_contextual"] = detalhes.get("ignorados_conflito_contextual") or []
        info["vinculos_confirmados_rodada"] = list(confirmadas or []) + extrair_vinculos_ancora_markdown(novo_md)
        info["confirmados_iguais"] = detalhes["confirmados_iguais"]
        info["ignorados_confianca"] = detalhes["ignorados_confianca"]
        info["ignorados_ja_explicitos"] = detalhes["ignorados_ja_explicitos"]
        info["ignorados_parentese_protegido"] = detalhes["ignorados_parentese_protegido"]
        info["alertas_causalidade"] = detalhes["alertas_causalidade"]

        ancoras_pares = []
        for s_corr in detalhes["corrigidos"]:
            mc = re.match(r"^(.*?):\s*\([^)]+\)\s*->\s*\(([^)]+)\)$", s_corr)
            if mc:
                ancoras_pares.append((mc.group(1), mc.group(2)))
        for s_inj in detalhes["injetados"]:
            mi = re.match(r"^(.*?)\s*->\s*\(([^)]+)\)$", s_inj)
            if mi:
                ancoras_pares.append((mi.group(1), mi.group(2)))
        info["ancoras_confirmadas"] = [f"{n} ({v})" for n, v in ancoras_pares]
        if ancoras_pares and bool(getattr(config, "GROUNDING_INSERIR_ANCORA_TOPO", False)):
            data_ref = data_referencia or ""
            if not data_ref and novo_md:
                m_h1 = re.match(r"^#\s+([^\n]+)", novo_md.lstrip())
                data_ref = m_h1.group(1) if m_h1 else ""
            novo_md = inserir_ancora_vinculos_topo(
                novo_md,
                ancoras_pares,
                data_referencia=data_ref,
                idioma=idioma,
            )
            info["ancora_topo_inserida"] = True
        elif not bool(getattr(config, "GROUNDING_INSERIR_ANCORA_TOPO", False)):
            # Mantém vínculos apenas inline no corpo e nos logs/QA, evitando leitura do cabeçalho no NotebookLM.
            novo_md = remover_ancora_vinculos_topo(novo_md)
            info["ancora_topo_inserida"] = False

        prov_txt = info["provedor_usado"] or "desconhecido"
        if detalhes["injetados"] or detalhes["corrigidos"]:
            partes_log = []
            if detalhes["injetados"]:
                partes_log.append(f"injetados={', '.join(detalhes['injetados'])}")
            if detalhes["corrigidos"]:
                partes_log.append(f"corrigidos={', '.join(detalhes['corrigidos'])}")
            log_detalhe.info(
                f"[cyan]🔎 Grounding de entidades ({escape(programa)}, {escape(prov_txt)}): "
                f"{escape(' | '.join(partes_log))}[/cyan]"
            )
        else:
            motivo_vazio = (
                "sem retorno da busca web/RSS/fallback"
                if not confirmadas
                else "nenhuma entidade atingiu confiança alta ou alterou vínculo"
            )
            log_detalhe.info(
                f"[dim]  ℹ Grounding ({escape(programa)}, {escape(prov_txt)}): {len(candidatos)} candidato(s) consultado(s), "
                f"0 vínculo(s) injetado(s) ({motivo_vazio}).[/dim]"
            )
        if detalhes["ignorados_confianca"]:
            log_detalhe.info(
                f"[dim]  ℹ Grounding ignorado (baixa/média confiança): "
                f"{escape(', '.join(detalhes['ignorados_confianca']))}[/dim]"
            )
        if detalhes["confirmados_iguais"]:
            log_detalhe.info(
                f"[dim]  ℹ Grounding confirmou vínculo já explícito: "
                f"{escape(', '.join(detalhes['confirmados_iguais']))}[/dim]"
            )
        info["segundos"] = round(time.perf_counter() - t0_grounding, 2)
        return novo_md, info
    except Exception as exc:
        logger.warning(
            f"[yellow]⚠ Grounding de entidades falhou (fail-open, .md preservado): {escape(str(exc))}[/yellow]"
        )
        info["motivo_skip"] = f"erro_fail_open: {exc}"
        info["segundos"] = round(time.perf_counter() - t0_grounding, 2)
        return markdown, info
