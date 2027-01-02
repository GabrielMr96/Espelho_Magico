"""Pós-processamento de Markdown: datas, sanitização, deduplicação e consolidação de pautas."""
import datetime
import email.utils
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

from . import config
from .log import escape, log_detalhe, logger
from .validacao import _numeros, compilar_regex_citacao_veiculo

SEPARADOR = "\n\n---\n\n"
MINIMO_CARACTERES_EDICAO = 250

_MESES_PT = (
    "", "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)
_MESES_EN = (
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_DIAS_SEMANA_PT = (
    "segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
    "sexta-feira", "sábado", "domingo",
)
_DIAS_SEMANA_EN = (
    "Monday", "Tuesday", "Wednesday", "Thursday",
    "Friday", "Saturday", "Sunday",
)
_RE_DIA_SEMANA_PT = re.compile(
    r"\b(?:segunda|ter[cç]a|quarta|quinta|sexta)(?:-feira)?\b|\bs[aá]bado\b|\bdomingo\b",
    re.I,
)
_RE_DIA_SEMANA_EN = re.compile(
    r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.I,
)
_MAPA_MESES_NOME = {
    "janeiro": 1, "jan": 1, "january": 1,
    "fevereiro": 2, "fev": 2, "feb": 2, "february": 2,
    "março": 3, "marco": 3, "mar": 3, "march": 3,
    "abril": 4, "abr": 4, "apr": 4, "april": 4,
    "maio": 5, "mai": 5, "may": 5,
    "junho": 6, "jun": 6, "june": 6,
    "julho": 7, "jul": 7, "july": 7,
    "agosto": 8, "ago": 8, "aug": 8, "august": 8,
    "setembro": 9, "set": 9, "sep": 9, "sept": 9, "september": 9,
    "outubro": 10, "out": 10, "oct": 10, "october": 10,
    "novembro": 11, "nov": 11, "november": 11,
    "dezembro": 12, "dez": 12, "dec": 12, "december": 12,
}

_RE_DATA_PT = re.compile(
    r"\b(\d{1,2})\s+de\s+(janeiro|fevereiro|março|marco|abril|maio|junho|julho|"
    r"agosto|setembro|outubro|novembro|dezembro)\s+de\s+(20\d{2})\b",
    re.I,
)
_RE_DATA_EN = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\.?\s+(\d{1,2}),?\s+(20\d{2})\b",
    re.I,
)
_RE_DATA_DMY = re.compile(r"\b(\d{2})[-/](\d{2})[-/](20\d{2})\b")
_RE_DATA_YMD = re.compile(r"\b(20\d{2})[-/](\d{2})[-/](\d{2})\b")

_HEADING = re.compile(r"^(#{2,6})\s+(.*?)\s*#*\s*$")

_RE_CREDITO_RESIDUAL = re.compile(
    r"^\[(?:descrição da imagem|imagem):\s*[^\n|/–—]{1,40}\s*(?:[|/–—]|\bvia\b)\s*"
    r"(?:reprodu[cç][aã]o|getty(?:\s*images)?|globo|uol|afp|reuters|estad[aã]o|folha|x|twitter|"
    r"unsplash|divulga[cç][aã]o|fortune|bloomberg|ap|shutterstock|vatican|axios|metr[oó]poles|ge)\s*\]\s*$",
    re.I,
)
_RE_LINHA_CREDITO_SOLTO = re.compile(
    r"^\*{0,2}(?:source|photo|image|credit|illustration|artwork(?:\s+by)?|foto|cr[eé]dito|imagem|fonte)\*{0,2}\s*:\*{0,2}\s*[^\n]{1,80}$",
    re.I,
)
_RE_APROFUNDE = re.compile(
    r"\s*(?:\([*_]{0,3}(?:aprofund[ea]|leia mais|saiba mais)[*_]{0,3}\)|"
    r"\b(?:aprofund[ea]|leia mais|saiba mais)\b(?=\s*(?:[.!?]\s*)?(?:\n|$)))",
    re.I,
)
_RE_TWITTER_LIXO = re.compile(r"(?:https?://t\.co/\S+|pic\.twitter\.com/\S+)")
_RE_TITULO_PONTUADO = re.compile(r"^(#{1,6}\s+.*?)[.?!:]\s*$")
_RE_CERCA_EXTERNA = re.compile(r"^\s*```(?:markdown|md)?\s*\n(.*?)\n\s*```\s*$", re.S | re.I)
_RE_MOEDA_DUPLICADA = re.compile(r"(?<!\w)(US\$|R\$|€|£)\s+\1(?=\s|\d|$)")
_RE_MOEDA_USD_CURTA = re.compile(r"(?<!\w)U\$(?=\s|\d)")
_RE_MARCA_PLUS = re.compile(
    r"\b(Disney|Apple\s+TV|Paramount|Discovery|ESPN|GamesRadar|Star|Globoplay|MGM|AMC|ViX|SBT|Zul)\+(?!\w)",
    re.I,
)
_RE_DEITICO_LINK_ORFAO = re.compile(r",\s*como\s+est[ae]s?\s*,", re.I)
_RE_EMBED_X_ORFAO = re.compile(
    r"(?:\n+[ \t]*|[ \t]+)Atrav[eé]s\s+d[eo]\s+(?:X|Twitter|Instagram),?\s+[A-ZÀ-ÿ][^\n.]{2,60}\s+"
    r"(?:respondeu|reagiu|comentou)\s+(?:à|a)\s+not[íi]cia\.\s*(?=\n+#{2,3}\s|\Z)",
    re.I,
)
_RE_TICKER_B3_PAREN = re.compile(r"[ \t]*\(\s*([A-Z]{4}(?:3|4|5|6|11|31|32|33|34|35|39))\s*\)")
_RE_CTX_FINANCEIRO_B3 = re.compile(
    r"(?:\b(?:B3|Ibovespa|IBOV|IFIX|bolsa|a[cç][õo]es|pap[ée]is|preg[ãa]o|FII|cota[cç][ãa]o|BDR|ticker|dividendo|alta|baixa)\b|R\$|%)",
    re.I,
)
_TICKERS_B3_FALLBACK = {
    "MGLU3": "Magazine Luiza",
    "YDUQ3": "Yduqs",
    "PETR4": "Petrobras",
    "VALE3": "Vale",
    "USIM5": "Usiminas",
    "GOAU4": "Metalúrgica Gerdau",
    "VAMO3": "Vamos",
    "MRVE3": "MRV",
}
_FALSOS_POSITIVOS_B3_PADRAO = {"HTML5", "HTTP3", "MPEG4", "SATA3", "NVME4", "PCIE4", "PCIE5", "WIFI6", "IPTV4"}


def _carregar_mapa_tickers_b3():
    """Carrega o dicionário de tickers B3 e lista de falsos positivos a partir de `config.json`."""
    cfg_cons = getattr(config, "CONSOLIDACAO", None) or {}
    bruto = cfg_cons.get("tickers_b3")
    tickers = (
        {str(k).strip().upper(): str(v).strip() for k, v in bruto.items() if str(k).strip() and str(v).strip()}
        if isinstance(bruto, dict) and bruto
        else dict(_TICKERS_B3_FALLBACK)
    )
    fp_bruto = cfg_cons.get("tickers_b3_falsos_positivos")
    falsos = (
        {str(x).strip().upper() for x in fp_bruto if str(x).strip()}
        if isinstance(fp_bruto, (list, tuple)) and fp_bruto
        else set(_FALSOS_POSITIVOS_B3_PADRAO)
    )
    return tickers, falsos


def _substituir_tickers_b3(texto):
    """Remove tickers B3 entre parênteses sem falsos positivos e expande tickers soltos conhecidos para fala."""
    tickers, falsos = _carregar_mapa_tickers_b3()
    ctx_financeiro_doc = bool(_RE_CTX_FINANCEIRO_B3.search(texto or ""))

    def _repl_paren(match):
        codigo = match.group(1).upper()
        if codigo in falsos:
            return match.group(0)
        if codigo in tickers:
            return ""
        # Para tickers fora da lista explícita, exige contexto financeiro próximo para não remover códigos genéricos.
        inicio = max(0, match.start() - 120)
        fim = min(len(texto), match.end() + 60)
        if _RE_CTX_FINANCEIRO_B3.search(texto[inicio:fim]) or ctx_financeiro_doc:
            return ""
        return match.group(0)

    texto = _RE_TICKER_B3_PAREN.sub(_repl_paren, texto)
    if tickers:
        alt = "|".join(re.escape(k) for k in sorted(tickers, key=len, reverse=True))
        texto = re.sub(rf"\b({alt})\b", lambda m: tickers.get(m.group(1), m.group(1)), texto)
    return texto
_RE_NUMERO_GIGANTE = re.compile(
    r"(?<![A-Za-z0-9_/.-])"
    r"(\d{18,}|\d{1,3}(?:[.,\u00a0\u202f ]\d{3}){5,})"
    r"(?!(?:\d|[A-Za-z_]|/\d))"
    r"(?:\s*(?:\(\s*(?:ou\s+(?:seja,?\s*)?|aproximadamente\s+|cerca\s+de\s+|roughly\s+|about\s+)?\d+\s+(?:seguido\s+de|followed\s+by)\s+\d+\s+zeros?\s*\)|,\s*ou\s+seja,?\s+\d+\s+(?:seguido\s+de|followed\s+by)\s+\d+\s+zeros?))?",
    re.I,
)
_RE_PREFIXO_IDENTIFICADOR_NUM = re.compile(
    r"(?:#|0x|\b(?:id|protocolo|conta|chaves?|hash|isbn|issn|cpf|cnpj|c[oó]digo|n[º°])\s*[:#-]?\s*)$",
    re.I,
)
_TITULOS_EN_PARA_PT = (
    (re.compile(r"^(#{2,3}\s+)AI\s+LIKE\s+A\s+PRO\s*$", re.I), r"\1Na Prática"),
    (re.compile(r"^(#{2,3}\s+)Drop\s+Like\s+It['’]?s\s+Hot\s*$", re.I), r"\1Tiros Rápidos"),
    (re.compile(r"^(#{2,3}\s+)Quick\s+Picks?\s*$", re.I), r"\1Tiros Rápidos"),
    (re.compile(r"^(#{2,3}\s+)Quick\s+Takes?\s*$", re.I), r"\1Tiros Rápidos"),
    (re.compile(r"^(#{2,3}\s+)Need\s+to\s+Know\s*$", re.I), r"\1Giro de Notícias"),
    (re.compile(r"^(#{2,3}\s+)Around\s+the\s+Web\s*$", re.I), r"\1Pela Internet"),
    (re.compile(r"^(#{2,3}\s+)Big\s+Picture\s*$", re.I), r"\1Panorama Geral"),
    (re.compile(r"^(#{2,3}\s+)Paper\s+of\s+the\s+Day\s*$", re.I), r"\1Estudo do Dia"),
)
_MESES_CATALOGO = (
    r"janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro"
)
_PLATAFORMAS_CATALOGO = (
    "netflix", "prime video", "disney plus", "disney+", "hbo max", "max",
    "apple tv plus", "apple tv+", "apple tv", "paramount plus", "paramount+",
    "globoplay", "mgm plus", "mgm+", "star plus", "star+",
)
_RE_TITULO_CATALOGO_MENSAL = re.compile(
    rf"(?:(?:principais\s+)?lan[cç]amentos|tudo\s+o\s+que\s+chega|estreias|novidades)\b[^\n]*"
    rf"(?:(?:nos\s+cinemas|streaming|animes|netflix|prime\s+video|disney|hbo\s+max|apple\s+tv|paramount|globoplay)"
    rf"[^\n]*\b(?:{_MESES_CATALOGO})\b|"
    rf"\b(?:{_MESES_CATALOGO})\b[^\n]*"
    rf"(?:nos\s+cinemas|streaming|animes|netflix|prime\s+video|disney|hbo\s+max|apple\s+tv|paramount|globoplay))",
    re.I,
)
_RE_NOTA_TECNOBLOG = re.compile(r"\b(?:em\s+nota\s+)?ao\s+\*{0,2}Tecnoblog\*{0,2}\b", re.I)
_RE_REPORTAGEM_CONTATO = re.compile(r"\bA\s+reportagem\s+entrou\s+em\s+contato,\s+mas\s+", re.I)
_RE_EVENTO_PESSOA = re.compile(
    r"\b(?:morre|morte|morreu|falece|faleceu|falecimento|homenagen?s?|homenageia|tributo|tributos|luto|"
    r"dep[õo]e|depoimento|sabatina|congresso|espionagem|julgamento|pris[aã]o|condena[cç][aã]o|"
    r"ren[uú]ncia|demiss[aã]o|demitido|indiciado)\b",
    re.I,
)
_RE_SUB_ROUNDUP_BULLETS = re.compile(
    r"\b(?:movimenta[cç][õo]es|destaques|notas|giro|curtas|resumo|outros\s+destaques|bastidores)\b",
    re.I,
)
_RE_EN_ASSET_LINHA = re.compile(
    r"^\s*[-*•]\s+\*{0,2}(?:Gold|Silver|Oil|Crude(?:\s+Oil)?|WTI|Brent|BTC/USD|Bitcoin|ETH/USD|Ethereum)\*{0,2}\s*:",
    re.I,
)
_RE_EN_ASSET_PRECO_SEM_DOLAR = re.compile(
    r"((?::\*{0,2}\s+)|(?:\b(?:to|at)\s+))(?!(?:US)?\$)(\d[\d,]*(?:\.\d+)?)(?!\s*%)",
    re.I,
)
_RE_THE_PEAK_DATA_LEAK = re.compile(
    r"\baccording\s+to\s+data\s+shared\s+with\s+\*{0,2}The\s+Peak\*{0,2}",
    re.I,
)
_RE_THE_PEAK_SHARED_LEAK = re.compile(r"\bshared\s+with\s+\*{0,2}The\s+Peak\*{0,2}", re.I)
_RE_THE_PEAK_TOLD_LEAK = re.compile(r"\btold\s+\*{0,2}The\s+Peak\*{0,2}", re.I)
_RE_EN_OUR_TAKE = re.compile(r"^(\s*[-*•]?\s*)\*\*Our\s+take:\*\*", re.I | re.M)
_RE_ABERTURA_DROPS_TIT = re.compile(r"^(?:hoje\s+eu\s+aprendi|pensei\s+no\s+chuveiro)\b", re.I)
_RE_EM_ALTA_BAIXA = re.compile(r"^(#{2,3})\s+(Em\s+(?:alta|baixa))\s*$", re.I | re.M)
_RE_FECHAMENTO_MERCADO = re.compile(r"^#{2,3}\s+(?:Fechamento\s+de\s+Mercado|Panorama\s+de\s+Mercado)\b", re.I | re.M)
_RE_NAO_PEGADINHA_RISOS = re.compile(r"^\s*\*?N[aã]o\s+[eé]\s+pegadinha,?\s*risos\.?\*?[ \t]*", re.I | re.M)
_RE_RISOS_CACOETE = re.compile(r"(?:\s*\(\s*risos\.?\s*\)|(?:,\s*|\.\s+)risos\.?(?=\s|[\)*_.,;!?]|$))", re.I)
_RE_SUBTITULO_ESTAGI = re.compile(r"^(#{2,4}\s+)Estagi(?:\b[,!?:]?\s+.*)$", re.I | re.M)
_RE_SUBTITULO_CONVERSACIONAL_RUIDO = re.compile(
    r"^###\s+(?:ficou\s+dif[ií]cil\s+de\s+entender\??(?:\s+vamos\s+por\s+partes)?|"
    r"vamos\s+por\s+partes|resumo|contexto)\s*[.…!:?]*\s*$",
    re.I,
)
_RE_RANKING_H3 = re.compile(r"^###\s+((?:\d+[º°.)\-]?|#\d+)\s+.+?)\s*$")
_RE_CONECTOR_ORFAO_SECAO = re.compile(r"(^#{2,3}\s+[^\n]+\n+)Pelo\s+contr[aá]rio,\s+([^\s])", re.M)
_RE_TEXTO_MOSTRA = re.compile(r"\b(O|o)\s+texto\s+mostra\s+como\b")
_RE_QUADRO_VISUAL_TITULO = re.compile(
    r"^(?:"
    r"qual\s+(?:imagem|foto|dessas?|das\s+duas)\s+(?:[ée]|foi)\s+(?:ia|ai|real|falsa|gerada)\b.*|"
    r"adivinhe\s+(?:qual|a)\s+(?:imagem|foto)\b.*|"
    r"(?:(?:imagem|foto)\s+)?real\s+(?:ou|vs\.?)\s+(?:ia|ai|intelig[êe]ncia\s+artificial)\b.*|"
    r"(?:ia|ai)\s+(?:ou|or|vs\.?)\s+real\b.*|"
    r"real\s+(?:or|vs\.?)\s+ai\b.*|"
    r"(?:spot|guess)\s+(?:the|which)\s+(?:ai|real|fake)\s+(?:image|photo|picture)\b.*|"
    r"clique\s+na\s+(?:imagem|foto)\s+para\s+(?:votar|responder|descobrir)\b.*|"
    r"(?:desafio\s+visual|jogo\s+das?\s+(?:imagens?|fotos?)|(?:teste|quiz)\s+(?:visual|de\s+imagens?))\b.*"
    r")$",
    re.I,
)
_RE_QUADRO_VISUAL_CORPO = re.compile(
    r"(?:"
    r"(?:olhe|observe|veja|compare)\s+as?\s+(?:duas\s+)?(?:imagens?|fotos?)\b[^\n]{0,120}(?:ia|real|adivinhe|descubra|vote)|"
    r"clique\s+na\s+(?:imagem|foto)\s+(?:para\s+(?:votar|responder|descobrir)|que\s+voc[êe]\s+acha)|"
    r"(?:qual|adivinhe\s+qual)\s+das?\s+(?:duas\s+)?(?:imagens?|fotos?)\s+(?:foi\s+(?:feita|gerada)|[ée]\s+(?:ia|ai|real|falsa|verdadeira))|"
    r"(?:look|check)\s+at\s+(?:the|these)\s+(?:two\s+)?(?:images?|photos?|pictures?)\b[^\n]{0,120}(?:guess|vote|ai|real|fake)|"
    r"click\s+(?:on\s+)?the\s+(?:image|photo|picture)\s+to\s+(?:vote|guess|see)|"
    r"which\s+(?:of\s+these\s+)?(?:images?|photos?|pictures?)\s+(?:is|was)\s+(?:ai|real|generated|fake)"
    r")",
    re.I,
)
_RE_LINHA_CTA_VISUAL = re.compile(
    r"^\s*(?:[-*•]\s+)?(?:clique\s+na\s+(?:imagem|foto)\s+para\s+(?:votar|responder|descobrir)|"
    r"click\s+(?:on\s+)?the\s+(?:image|photo|picture)\s+to\s+(?:vote|guess|see))\b[^\n]*$",
    re.I,
)
_RE_PESQUISA_JORNALISTICA_REAL = re.compile(
    r"\b(?:"
    r"datafolha|quaest|ipec|atlas\s?intel|paran[aá]\s+pesquisas|cnt\s*/?\s*mda|real\s+time\s+big\s+data|"
    r"pew\s+research|gallup|yougov|ipsos|morning\s+consult|reuters\s*/\s*ipsos|ibge|fgv|"
    r"pesquisa\s+(?:eleitoral|de\s+opini[aã]o\s+p[úu]blica|de\s+mercado)|inten[cç][aã]o\s+de\s+voto|"
    r"avalia[cç][aã]o\s+do\s+governo|aprova[cç][aã]o\s+(?:presidencial|do\s+presidente)|"
    r"margem\s+de\s+erro|entrevist(?:ou|aram)\s+[\d.]+\s+(?:eleitores|pessoas|brasileiros|americanos|consumidores)|"
    r"consumidores\s+entrevistados"
    r")\b",
    re.I,
)
_RE_AUDIENCIA_NEWSLETTER_TITULO = re.compile(
    r"^(?:"
    r"voz\s+d[oe]s?\s+(?:leitor|leitores|ouvinte|ouvintes)|"
    r"opini[aã]o\s+d[oe]s?\s+(?:leitor|leitores|ouvinte|ouvintes)|"
    r"coment[aá]rios\s+d[oe]s?\s+(?:leitor|leitores|ouvinte|ouvintes)|"
    r"feedback\s+d[oe]s?\s+(?:leitor|leitores|ouvinte|ouvintes)|"
    r"resultado(?:s)?\s+da\s+enquete.*|"
    r"enquete(?:\s+(?:d[oe]\s+dia|de\s+hoje|de\s+ontem|anterior))?|"
    r"daily\s+poll|poll(?:\s+of\s+the\s+day)?|today'?s\s+poll|the\s+poll|poll\s+results.*|"
    r"listener\s+feedback|reader\s+(?:feedback|comments)|"
    r"pesquisa\s+(?:de\s+imparcialidade|interna)|avalia[cç][aã]o\s+da\s+edi[cç][aã]o|term[ôo]metro\s+da\s+edi[cç][aã]o"
    r")\s*$",
    re.I,
)
_RE_PARAGRAFO_ENQUETE_AUDIENCIA = re.compile(
    r"(?:"
    r"enquete\s+com\s+(?:o\s+p[úu]blico|os\s+(?:ouvintes|leitores))|"
    r"pesquisa\s+realizada\s+com\s+(?:os\s+|nossos\s+|a\s+)?(?:ouvintes|leitores|audi[eê]ncia|p[úu]blico)|"
    r"consulta\s+ao\s+p[úu]blico|"
    r"votaram\s+['\"“”]?(?:sim|n[aã]o)['\"“”]?|"
    r"\d+\s*%\s+(?:de\s+voc[eê]s\s+)?votaram\s+em|"
    r"\d+\s*%\s+dos\s+(?:ouvintes|leitores)\s+(?:responderam|votaram|disseram|afirmaram|acham|consideram)|"
    r"(?:ouvintes|leitores)\s+(?:responderam|votaram|participaram)\s+(?:na|da|em)\s+enquete|"
    r"questionamento\s+do\s+dia|"
    r"cr[íi]tica\s+anti-(?:esquerda|direita)|elogio\s+de\s+ouvinte\s+que\s+votou\s+imparcial|"
    r"edi[cç][aã]o\s+de\s+(?:hoje|ontem)\s+foi\s+imparcial|"
    r"em\s+enquete\s+sobre\b[^\n]{0,140}(?:os\s+(?:leitores|ouvintes)\s+votaram|votos?\)|%\s+dos\s+votos)|"
    r"enquete\s+(?:da\s+edi[cç][aã]o|de\s+ontem|anterior)[^\n]{0,100}(?:votada\s+por|votos|imparcial)|"
    r"votada\s+por\s+[\d.]+\s+(?:leitores|ouvintes)|"
    r"\b(?:os\s+)?(?:leitores|ouvintes)\s+(?:votaram|comentaram|avaliaram|opinaram)\s+(?:sobre|da\s+seguinte\s+forma|nesta\s+enquete)|"
    r"readers\s+voted\b[^\n]{0,100}(?:poll|survey|comments?)|"
    r"coment[aá]rio(?:s)?\s+de\s+(?:leitor|leitores|assinante)"
    r")",
    re.I,
)
_RE_CONTINUACAO_PCT_ENQUETE = re.compile(
    r"^(?:j[aá]\s+(?:outros|apenas)\s+|outros\s+|os\s+demais\s+|apenas\s+)\d{1,3}\s*%\b",
    re.I,
)
_RE_TITULO_PERGUNTA_INTERATIVA_AUDIENCIA = re.compile(
    r"^(?:qual\s+(?:[ée]\s+)?(?:a\s+sua|sua|o\s+seu|seu)\s+(?:rela[cç][aã]o|opini[aã]o|nota|palpite|vis[aã]o)|"
    r"o\s+que\s+(?:voc[eê]|os\s+(?:ouvintes|leitores))\s+(?:acha|acham|pensa|pensam)|"
    r"como\s+voc[eê]\s+(?:acompanha|avalia|v[êe])|"
    r"voc[eê]\s+(?:acompanha|costuma|prefere|j[aá]|considera))\b.*\?$",
    re.I,
)


def _regex_enquete_audiencia_combinada():
    """Combina padrões base de enquete de audiência com extras configuráveis de `config.json`."""
    padroes = [_RE_PARAGRAFO_ENQUETE_AUDIENCIA.pattern]
    for extra in (getattr(config, "CONSOLIDACAO_PADROES_ENQUETE_EXTRAS", None) or ()):
        pad = str(extra or "").strip()
        if not pad:
            continue
        try:
            re.compile(pad, re.I)
            padroes.append(pad)
        except re.error as exc:
            logger.debug(f"[consolidacao] Padrão de enquete inválido ignorado ({pad!r}): {exc}")
    return re.compile("(?:" + "|".join(padroes) + ")", re.I)


def _dividir_frases_paragrafo(texto):
    """Divide um parágrafo em frases preservando abreviações numéricas e decimais comuns."""
    txt = str(texto or "").strip()
    if not txt:
        return []
    return [
        p.strip()
        for p in re.split(r"(?<=[.!?])\s+(?=[\"'“(\[]?[A-ZÁÉÍÓÚÂÊÔÃÕÇ0-9])", txt)
        if p.strip()
    ]
_RE_AUDIENCIA_NEWSLETTER_CORPO = re.compile(
    r"(?:"
    + _RE_PARAGRAFO_ENQUETE_AUDIENCIA.pattern
    + r"|"
    r"(?:\b(?:esquerda|imparcial)\b[\s\S]{0,40}\d+\s*%|\d+\s*%[\s\S]{0,40}\b(?:esquerda|imparcial)\b)[\s\S]{0,180}\bdireita\b|"
    r"\bdireita\b[\s\S]{0,180}(?:\b(?:esquerda|imparcial)\b[\s\S]{0,40}\d+\s*%|\d+\s*%[\s\S]{0,40}\b(?:esquerda|imparcial)\b)|"
    r"(?:leitores|ouvintes|assinantes)[^\n]{0,140}\blivro\b[^\n]{0,80}(?:r\$\s*\d+|edi[cç][aã]o|newsletter)|"
    r"\blivro\b[^\n]{0,100}(?:leitores|ouvintes|newsletter|edi[cç][aã]o)"
    r")",
    re.I,
)
_RE_QUIZ_OPCAO_BULLET = re.compile(
    r"^(\s*[-*•]\s+)\*{0,2}Op[cç][aã]o\s+[A-E]\s*:?\*{0,2}[ \t]*",
    re.I | re.M,
)
_MAPA_ORDINAL_OPCAO_PT = {
    "a": "primeira",
    "b": "segunda",
    "c": "terceira",
    "d": "quarta",
    "e": "quinta",
}
_RE_QUIZ_RESPOSTA_FRASE = re.compile(
    r"\bA\s+frase\s+da\s+\*{0,2}Op[cç][aã]o\s+([A-E])\*{0,2}",
    re.I,
)
_RE_QUIZ_RESPOSTA_OPCAO = re.compile(
    r"\b([Aa])\s+\*{0,2}Op[cç][aã]o\s+([A-E])\*{0,2}",
)
_RE_DESC_IMG_DECORATIVA_OU_PORTAL = re.compile(
    r"[ \t]*\[(?:Descri[cç][aã]o\s+da\s+Imagem|Image\s+Description)\s*:\s*"
    r"(?:Fotografia\b[^\]]*|[^\]]*\b(?:Sherwood\s+Media|Visual\s+Capitalist|Statista|Getty\s+Images)\b[^\]]*)"
    r"\][ \t]*(?:\r?\n)?",
    re.I,
)
_RE_MARCADOR_DESCRICAO_IMAGEM = re.compile(
    r"[ \t]*\[\s*(?:"
    r"descri[cç][aã]o\s+d[ae]\s+(?:imagem|foto|ilustra[cç][aã]o|figura)|"
    r"image\s+description|photo\s+description|alt(?:\s+text)?|"
    r"imagem|image|foto|photo|ilustra[cç][aã]o|illustration|figura|figure|legenda(?:\s+da\s+imagem)?"
    r")\s*:\s*[^\]]*\][ \t]*(?:\r?\n)?",
    re.I,
)

_RE_RODAPE_SEO_CURTO = re.compile(
    r"\b(?:está disponível para|disponível para ps5|encerrou um hiato de|"
    r"tem lançamento marcado para|chega aos cinemas em|estreia nos cinemas em)\b",
    re.I,
)
_RE_RODAPE_SINOPSE_SEO = re.compile(
    r"(?:está disponível para|disponível para ps5|encerrou um hiato de|"
    r"tem lançamento marcado para|"
    r"lançamento(?:\s+de\s+[^\n.]{3,55})?\s+(?:nos cinemas(?:\s+brasileiros)?\s+)?está\s+(?:agendado|marcado)\s+para|"
    r"(?:chega|chegará|estreia)\s+aos\s+cinemas(?:\s+do\s+brasil)?\s+em|"
    r"rota\s+de\s+colisão\s+com\s+outros|"
    r"colapso\s+generalizado\s+(?:no|do)\s+multiverso|"
    r"incursões\s+no\s+centro\s+do\s+próximo|"
    r"retorna(?:ndo)?\s+ao\s+(?:mcu|universo\s+cinematográfico)|"
    r"voltando\s+ao\s+mcu\s+para\s+dar\s+vida|"
    r"conta\s+com\s+direção\s+dos?\s+|"
    r"moldar\s+(?:todo\s+o|o)\s+universo\s+à\s+sua|"
    r"acelerar\s+o\s+fim\s+de\s+todas\s+as\s+realidades)",
    re.I,
)
_STOPWORDS_ENTIDADE_SEO = {
    "com", "para", "pelo", "pela", "sem", "sob", "caso", "apenas", "desde", "além", "alem",
    "antes", "depois", "segundo", "durante", "enquanto", "embora", "apesar", "agora",
    "hoje", "ontem", "nesta", "nesse", "entre", "este", "esta", "esse", "essa", "isso",
    "outros", "outras", "todos", "todas", "mesmo", "mesma", "sete", "dois", "duas",
    "três", "tres", "quatro", "cinco", "seis", "oito", "nove", "vencedor", "próximo",
    "proximo", "próxima", "proxima", "início", "inicio", "longa", "brasil", "brasileiros",
    "brasileiras", "cinemas", "saga", "direção", "direcao", "lançamento", "lancamento",
    "estreia", "destinos", "ofensiva", "equipe", "homônima", "homonima", "megaevento",
    "heróis", "herois", "vilão", "vilao", "vilania", "papel", "poderoso", "icônico",
    "iconico", "temível", "temivel", "quadrinhos", "própria", "propria", "vontade", "ameaça",
    "ameaca", "realizado", "aquecendo", "ambientada", "trata", "conta", "será", "sera",
    "cinematográfico", "cinematografico", "universo", "studios", "marvel",
}
_ROTULOS_NAO_PERSONAGEM = {
    "resposta", "answer", "fonte", "source", "nota", "note", "resumo", "summary",
    "contexto", "context", "análise", "analise", "analysis", "observação", "observacao",
    "onde", "quando", "horário", "horario", "local", "preço", "preco", "valor",
    "duração", "duracao", "direção", "direcao", "elenco", "classificação", "classificacao",
    "gênero", "genero", "plataforma", "estreia", "sinopse", "aviso", "atenção", "atencao",
    "dica", "status", "data", "título", "titulo", "tema", "destaque", "destaques",
    "our take", "why it matters", "the bottom line", "bottom line", "big picture",
    "em alta", "em baixa", "ibovespa", "dólar", "dolar", "euro", "ouro", "petróleo",
    "crítica", "critica", "elogio", "ouvinte", "leitor", "pergunta", "opção", "opcao",
}
_RE_FALA_ROTEIRO = re.compile(
    r"^(?:\*\*([A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9.\- ]{0,24}):\*\*|"
    r"\*\*([A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9.\- ]{0,24})\*\*:|"
    r"([A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9.\-]{1,18}"
    r"(?:\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9.\-]{1,14})?):)\s+(.+?)\s*$"
)

_STOPWORDS_RESUMO = {
    "sobre", "contra", "entre", "depois", "antes", "ainda", "mesmo", "todos", "todas",
    "mundo", "brasil", "feira", "quando", "porque", "estão", "foram", "sendo", "pode",
    "podem", "fazer", "feita", "feito", "disse", "afirma", "segundo", "após", "durante",
    "melhor", "maior", "menos", "muito", "muita", "outros", "outras", "novo", "nova",
    "novos", "novas", "principais", "notícias", "desta", "quarta", "quinta", "sexta",
    "terça", "segunda", "sábado", "domingo", "comprar", "vender", "começa", "parte",
    "quase",
}

_STOPWORDS_TOPICO = _STOPWORDS_RESUMO | {
    "nesta", "nesse", "nisso", "disso", "deste", "agencia", "agência", "afirmou",
    "revelou", "revela", "apontou", "aponta", "mostrou", "mostra", "confirma", "confirmou",
    "explica", "explicou", "ganha", "ganhou", "comenta", "comentou", "garante", "garantiu",
    "aprovação", "aprovacao", "crítica", "critica", "rotten", "tomatoes", "metacritic",
    "imdb", "avaliação", "avaliacao", "positiva", "negativa", "baixa", "alta",
    "defende", "defendeu", "critica", "criticou", "anunciou", "lançou", "lancou",
    "promete", "prometeu", "falou", "citou", "pediu", "passa", "segue", "entra",
    "tenta", "relembra", "empresa", "empresas", "governo", "estados", "unidos",
    "americana", "americano", "bilhões", "bilhoes", "milhões", "milhoes",
    "anuncia", "lança", "lanca", "chega", "volta", "primeira", "primeiro",
    "segunda", "segundo", "terceira", "terceiro", "grande", "grandes",
    "poderia", "deveria", "terão", "terao", "foram", "ações", "acoes", "plano",
    "grupo", "setor", "ontem", "agora", "filme", "filmes", "série", "serie",
    "séries", "series", "jogos", "elenco", "personagem", "personagens", "diretor",
    "diretora", "atriz", "estúdio", "estudio", "temporada", "lançamento", "lancamento",
    "estreia", "história", "historia", "detalhes", "versão", "versao", "franquia",
    "cinema", "cinemas", "público", "publico", "texto", "vídeo", "video", "trailer",
    "imagem", "imagens", "partes", "melhores", "disney", "netflix", "streaming",
    "studios", "rumor", "rumores", "insider", "scoop", "projeto", "projetos",
    "evento", "universo", "desenvolvendo", "desenvolvimento", "produção", "producao",
    "animada", "animado", "animação", "animacao", "confirmado", "confirmada",
    "suposto", "supostamente", "plataforma", "plataformas", "papel", "papéis",
    "papeis", "janeiro", "fevereiro", "março", "marco", "abril", "junho", "julho",
    "agosto", "setembro", "outubro", "novembro", "dezembro",
    "bilheteria", "bilheterias", "global", "mundial", "supera", "ultrapassa",
    "arrecadação", "arrecadacao", "arrecadou", "faturamento", "orçamento", "orcamento",
    "cartaz", "estreias", "fracassa", "fracasso", "sucesso", "mediana", "comercial",
    "marketing", "prejuízo", "prejuizo", "lucro", "feriado", "graças", "gracas",
    "semana", "semanas", "live-action", "action", "oficial", "oficiais", "teaser",
    "cartaz", "pôster", "poster", "divulgado", "divulgada", "revelado", "revelada",
    "adaptação", "adaptacao",
}

_SECOES_GIRO = (
    "need to know", "giro de notícias", "giro de noticias", "um giro pelas notícias",
    "um giro pelas noticias", "giro pelas notícias", "giro rápido", "giro rapido",
    "tour de manchetes", "tour de headlines", "tour pelas principais notícias",
    "tour pelas principais noticias", "headlines", "radar", "radar headlines",
    "quick takes", "quick picks", "tiros rápidos", "tiros rapidos",
    "destaques rápidos", "destaques rapidos", "drop like it's hot",
    "mundo afora", "brasil adentro",
)

_PREFIXOS_ESPECIAIS_NAO_FUNDIR = (
    "resultados", "fechamento de mercado", "markets", "agenda", "voz dos",
    "listener", "enquete", "daily poll", "aspas do dia", "quote of the day",
    "curiosidade", "estudo do dia", "paper of the day",
    "game do", "trivia", "drop the pin", "around the web",
    "confira a lista", "panorama", "lançamentos", "lancamentos",
    "principais lançamentos", "principais lancamentos", "estreias de", "estreias do",
    "tudo o que chega",
)

_RE_SECAO_PREMIACAO_OU_LISTA = re.compile(
    r"\b(?:awards?|premia[çc][aã]o|vencedores|indicados|lista\s+completa|"
    r"confira\s+os\s+vencedores|ranking\s+completo)\b",
    re.I,
)


_RE_DIA_DATA_EXTENSO_PT = re.compile(
    r"\b((?:segunda|ter[cç]a|quarta|quinta|sexta)(?:-feira)?|s[aá]bado|domingo)\s*,\s*"
    r"(?:dia\s+)?(\d{1,2})\s+de\s+(janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|"
    r"agosto|setembro|outubro|novembro|dezembro)(?:\s+de\s+(20\d{2}))?\b",
    re.I,
)
_RE_DIA_DATA_BARRA_PT = re.compile(
    r"\b((?:segunda|ter[cç]a|quarta|quinta|sexta)(?:-feira)?|s[aá]bado|domingo)\s*,\s*"
    r"(\d{1,2})/(\d{1,2})(?:/(20\d{2}))?\b",
    re.I,
)
_RE_DIA_DATA_EXTENSO_EN = re.compile(
    r"\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s*,\s*"
    r"(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,\s*(20\d{2}))?\b",
    re.I,
)


def _norm_dia_semana_sem_acento(texto):
    sem = "".join(
        ch for ch in unicodedata.normalize("NFKD", (texto or "").strip().lower())
        if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", sem).strip()


def _aplicar_estilo_dia_semana(original, canonico):
    if original and original[0].isupper():
        return canonico[0].upper() + canonico[1:]
    return canonico


def validar_e_corrigir_datas_calendario(texto, idioma="pt", ano_padrao=None, corrigir=True):
    """Valida dia da semana vs. calendário real (`datetime`) no cabeçalho e no corpo e corrige divergências."""
    if not texto or not str(texto).strip():
        return texto, []

    linhas_ini = texto.splitlines()
    dt_h1 = extrair_data_de_texto(linhas_ini[0]) if linhas_ini else None
    ano_ref = dt_h1.year if dt_h1 else (int(ano_padrao) if ano_padrao else datetime.date.today().year)
    inconsistencias = []

    def _corrigir_segmento(seg):
        def _repl_pt_ext(m):
            dia_orig = m.group(1)
            dia_num = int(m.group(2))
            mes_nome = m.group(3).lower()
            ano_num = int(m.group(4)) if m.group(4) else ano_ref
            mes_num = _MAPA_MESES_NOME.get(mes_nome)
            if not mes_num:
                return m.group(0)
            try:
                dt_real = datetime.date(ano_num, mes_num, dia_num)
            except ValueError:
                return m.group(0)
            esperado = _DIAS_SEMANA_PT[dt_real.weekday()]
            orig_n = _norm_dia_semana_sem_acento(dia_orig)
            esp_n = _norm_dia_semana_sem_acento(esperado)
            if orig_n in (esp_n, esp_n.replace("-feira", "")):
                return m.group(0)
            novo_dia = _aplicar_estilo_dia_semana(dia_orig, esperado)
            inconsistencias.append({
                "encontrado": dia_orig,
                "corrigido": novo_dia,
                "data": dt_real.isoformat(),
                "trecho": m.group(0),
            })
            if not corrigir:
                return m.group(0)
            return novo_dia + m.group(0)[len(dia_orig):]

        def _repl_pt_bar(m):
            dia_orig = m.group(1)
            dia_num = int(m.group(2))
            mes_num = int(m.group(3))
            ano_num = int(m.group(4)) if m.group(4) else ano_ref
            try:
                dt_real = datetime.date(ano_num, mes_num, dia_num)
            except ValueError:
                return m.group(0)
            esperado = _DIAS_SEMANA_PT[dt_real.weekday()]
            orig_n = _norm_dia_semana_sem_acento(dia_orig)
            esp_n = _norm_dia_semana_sem_acento(esperado)
            if orig_n in (esp_n, esp_n.replace("-feira", "")):
                return m.group(0)
            novo_dia = _aplicar_estilo_dia_semana(dia_orig, esperado)
            inconsistencias.append({
                "encontrado": dia_orig,
                "corrigido": novo_dia,
                "data": dt_real.isoformat(),
                "trecho": m.group(0),
            })
            if not corrigir:
                return m.group(0)
            return novo_dia + m.group(0)[len(dia_orig):]

        def _repl_en(m):
            dia_orig = m.group(1)
            mes_nome = m.group(2).lower()
            dia_num = int(m.group(3))
            ano_num = int(m.group(4)) if m.group(4) else ano_ref
            mes_num = _MAPA_MESES_NOME.get(mes_nome)
            if not mes_num:
                return m.group(0)
            try:
                dt_real = datetime.date(ano_num, mes_num, dia_num)
            except ValueError:
                return m.group(0)
            esperado = _DIAS_SEMANA_EN[dt_real.weekday()]
            if dia_orig.strip().lower() == esperado.lower():
                return m.group(0)
            novo_dia = _aplicar_estilo_dia_semana(dia_orig, esperado)
            inconsistencias.append({
                "encontrado": dia_orig,
                "corrigido": novo_dia,
                "data": dt_real.isoformat(),
                "trecho": m.group(0),
            })
            if not corrigir:
                return m.group(0)
            return novo_dia + m.group(0)[len(dia_orig):]

        out = _RE_DIA_DATA_EXTENSO_PT.sub(_repl_pt_ext, seg)
        out = _RE_DIA_DATA_BARRA_PT.sub(_repl_pt_bar, out)
        out = _RE_DIA_DATA_EXTENSO_EN.sub(_repl_en, out)
        return out

    partes = _RE_BLOCOS_CODIGO_MD.split(texto)
    for i in range(0, len(partes), 2):
        partes[i] = _corrigir_segmento(partes[i])
    novo_texto = "".join(partes)
    return (novo_texto if corrigir else texto), inconsistencias


def formatar_data_com_dia_semana(dt, idioma="pt"):
    """Formata um `datetime.date` incluindo o dia da semana ('terça-feira, 24 de novembro de 2026' / 'Tuesday, November 24, 2026')."""
    if not dt:
        return ""
    if idioma == "en":
        return f"{_DIAS_SEMANA_EN[dt.weekday()]}, {_MESES_EN[dt.month]} {dt.day}, {dt.year}"
    return f"{_DIAS_SEMANA_PT[dt.weekday()]}, {dt.day} de {_MESES_PT[dt.month]} de {dt.year}"


def formatar_data_email(data_rfc2822, idioma="pt"):
    """Converte o cabeçalho Date do Gmail (RFC 2822) para 'DD de mês de AAAA' (pt) ou 'Month DD, YYYY' (en)."""
    if not data_rfc2822:
        return ""
    try:
        dt = email.utils.parsedate_to_datetime(data_rfc2822)
        if idioma == "en":
            return f"{_MESES_EN[dt.month]} {dt.day}, {dt.year}"
        return f"{dt.day} de {_MESES_PT[dt.month]} de {dt.year}"
    except Exception:
        return ""


def extrair_data_de_texto(texto):
    """Extrai um `datetime.date` de strings em PT ('10 de novembro de 2026'), EN ('Nov 10, 2026'), DD-MM-AAAA ou AAAA-MM-DD."""
    if not texto:
        return None
    m = _RE_DATA_PT.search(texto)
    if m:
        try:
            return datetime.date(int(m.group(3)), _MAPA_MESES_NOME[m.group(2).lower()], int(m.group(1)))
        except ValueError:
            pass
    m = _RE_DATA_EN.search(texto)
    if m:
        try:
            return datetime.date(int(m.group(3)), _MAPA_MESES_NOME[m.group(1).lower().rstrip(".")], int(m.group(2)))
        except ValueError:
            pass
    m = _RE_DATA_DMY.search(texto)
    if m:
        try:
            return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            pass
    m = _RE_DATA_YMD.search(texto)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    return None


def _normalizar(linhas):
    return " ".join(" ".join(linhas).split()).lower()


def _separar_rabo(linhas):
    """Separa as linhas finais em branco ou '---' (separadores entre edições)."""
    fim = len(linhas)
    while fim > 0 and linhas[fim - 1].strip() in ("", "---"):
        fim -= 1
    return linhas[:fim], linhas[fim:]


def _norm_paragrafo(texto):
    limpo = re.sub(r"[*_`\"'“”‘’]", "", texto or "")
    return " ".join(limpo.lower().split())


def _tokens_paragrafo(norm_txt):
    return {w for w in re.findall(r"[a-záéíóúâêôãõç0-9]{4,}", norm_txt)}


def _eh_rodape_seo_curto(norm_txt):
    return 28 <= len(norm_txt) < 160 and bool(_RE_RODAPE_SEO_CURTO.search(norm_txt))


def _eh_rodape_sinopse_seo(norm_txt):
    return 28 <= len(norm_txt) <= 380 and bool(_RE_RODAPE_SINOPSE_SEO.search(norm_txt))


def _entidades_paragrafo(texto):
    """Extrai entidades capitalizadas/siglas relevantes de um parágrafo para comparar rodapés SEO de franquia."""
    limpo = re.sub(r"[*_`\"'“”‘’]", "", texto or "")
    ents = set()
    for m in re.finditer(r"\b([A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9-]{2,})\b", limpo):
        tok = m.group(1)
        low = tok.lower()
        if low in _STOPWORDS_TOPICO or low in _STOPWORDS_ENTIDADE_SEO:
            continue
        if len(tok) >= 4 or tok.isupper():
            ents.add(low)
    return ents


def _paragrafo_ja_visto(nb, tb, vistos):
    eh_seo = _eh_rodape_seo_curto(nb)
    len_nb = len(nb)
    len_tb = len(tb)
    for v_norm, v_tok in vistos:
        if nb == v_norm:
            return True
        len_v = len(v_norm)
        if eh_seo and _eh_rodape_seo_curto(v_norm):
            if min(len_nb, len_v) * 2 / max(1, len_nb + len_v) >= 0.78:
                if SequenceMatcher(None, nb, v_norm).ratio() >= 0.78:
                    return True
        if len_nb >= 90 and len_v >= 90:
            inter = len(tb & v_tok)
            min_tok = min(len_tb, len(v_tok))
            if len_tb >= 10 and len(v_tok) >= 10 and inter / min_tok >= 0.75:
                return True
            # Pré-filtro O(1)/C: descarta pares sem sobreposição mínima de tamanho ou vocabulário antes do SequenceMatcher
            if min(len_nb, len_v) * 2 / (len_nb + len_v) >= 0.72 and (min_tok == 0 or inter / min_tok >= 0.30):
                if SequenceMatcher(None, nb, v_norm).ratio() >= 0.72:
                    return True
    return False


def _rodape_sinopse_seo_repetido(bloco, nb, vistos_seo_ents, vistos_ents, sub_ents, vistos_nums):
    """Detecta rodapés SEO repetidos da mesma franquia (sinopse/data de estreia) sem perder fatos novos."""
    if not vistos_seo_ents or not _eh_rodape_sinopse_seo(nb):
        return False
    nums_b = set(_numeros(bloco))
    if nums_b and (nums_b - vistos_nums):
        return False
    ents_b = _entidades_paragrafo(bloco)
    if len(ents_b) < 2:
        return False
    if not any(len(ents_b & v_ents) >= 2 for v_ents in vistos_seo_ents):
        return False
    conhecidas = vistos_ents | sub_ents
    cobertas = len(ents_b & conhecidas)
    return cobertas / len(ents_b) >= 0.80


def _paragrafo_protegido_contra_remocao_redundancia(
    titulo_h2: str,
    paragrafo_candidato: str,
    prosas_restantes: list[str],
) -> bool:
    """Impede remoção de parágrafo quando deixaria seção com 1 frase genérica ou apagaria números/entidades do título."""
    if not prosas_restantes:
        return True
    texto_restante = " ".join(str(p or "").strip() for p in prosas_restantes if str(p or "").strip()).strip()
    if not texto_restante:
        return True

    # (a) Nunca deixar a seção com apenas 1 frase restante curta/genérica sem dados concretos.
    frases_restantes = [f.strip() for f in _dividir_frases_paragrafo(texto_restante) if f.strip()]
    nums_rest = set(_numeros(texto_restante))
    nums_cand = set(_numeros(paragrafo_candidato))
    if len(frases_restantes) <= 1 and (len(texto_restante) < 220 or bool(nums_cand) or not nums_rest):
        return True

    # (b) Nunca remover parágrafo que traz número inédito ou número/entidade/sigla do título `##` ausente nos restantes.
    if nums_cand - nums_rest:
        return True
    tit_raw = str(titulo_h2 or "").strip()
    rest_norm = _norm_paragrafo(texto_restante)
    cand_norm = _norm_paragrafo(paragrafo_candidato)
    if tit_raw:
        nums_tit = set(_numeros(tit_raw))
        if (nums_tit & nums_cand) - nums_rest:
            return True
        ents_tit = {
            _norm_paragrafo(m.group(0))
            for m in re.finditer(r"\b[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9'.-]{1,}\b", tit_raw)
            if len(_norm_paragrafo(m.group(0))) >= 3
        }
        for idx_w, m_w in enumerate(re.finditer(r"\b[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9'.-]{1,}\b", tit_raw)):
            pal_raw = m_w.group(0)
            pal_n = _norm_paragrafo(pal_raw)
            # A 1ª palavra do título só é entidade garantida se não for verbo/substantivo comum (ou se estiver toda em caixa alta).
            if idx_w == 0 and not pal_raw.isupper() and pal_n in _STOPWORDS_TOPICO:
                ents_tit.discard(pal_n)
        for ent_t in ents_tit:
            if ent_t in _STOPWORDS_TOPICO:
                continue
            em_cand = bool(re.search(rf"(?<![a-z0-9]){re.escape(ent_t)}(?![a-z0-9])", cand_norm))
            em_rest = bool(re.search(rf"(?<![a-z0-9]){re.escape(ent_t)}(?![a-z0-9])", rest_norm))
            if em_cand and not em_rest:
                return True

    # Preserva siglas técnicas exclusivas em caixa alta no parágrafo candidato (ex.: CVV, PIX, CVE, CPF).
    siglas_cand = set(re.findall(r"\b[A-Z]{3,8}\b", str(paragrafo_candidato or "")))
    siglas_rest = set(re.findall(r"\b[A-Z]{3,8}\b", texto_restante))
    if siglas_cand - siglas_rest:
        return True

    return False


def deduplicar_paragrafos_intra_secao(texto, limiar=0.70):
    """Remove parágrafos de prosa repetidos (>= 70% de sobreposição) dentro da mesma seção `##` sem perder números inéditos."""
    if not texto or not texto.strip():
        return texto

    secoes = _dividir_h2(texto)
    alterou = False
    novas_secoes = []
    rx_ignorar = re.compile(
        r"^(?:resultados|agenda|fechamento\s+de\s+mercado|markets|curiosidade|quiz|trivia|drop\s+the\s+pin)\b",
        re.I,
    )

    for s in secoes:
        tit = s.get("titulo")
        if not tit or rx_ignorar.match(tit.strip()):
            novas_secoes.append(s)
            continue

        linhas_sec = s["linhas"]
        corpo_raw = "\n".join(linhas_sec[1:]).strip()
        if not corpo_raw:
            novas_secoes.append(s)
            continue

        blocos = [b.strip() for b in re.split(r"\n{2,}", corpo_raw) if b.strip()]
        vistos_tok = []
        prosas_mantidas = []
        nums_vistos = set()
        mantidos = []

        for idx_b, b in enumerate(blocos):
            eh_prosa = (
                not b.startswith(("#", "-", "*", "•", ">", "---"))
                and not re.match(r"^\d+[.)]\s+", b)
                and "\n" not in b.strip()
            )
            nb = _norm_paragrafo(b)
            toks = _tokens_paragrafo(nb)
            nums_b = set(_numeros(b))
            if eh_prosa and len(nb) >= 70 and len(toks) >= 10:
                prosas_posteriores = [
                    bf for bf in blocos[idx_b + 1:]
                    if not bf.startswith(("#", "-", "*", "•", ">", "---"))
                    and not re.match(r"^\d+[.)]\s+", bf)
                    and "\n" not in bf.strip()
                ]
                restantes_se_remover = prosas_mantidas + prosas_posteriores
                repetido = False
                if not _paragrafo_protegido_contra_remocao_redundancia(tit, b, restantes_se_remover):
                    for v_tok in vistos_tok:
                        inter = len(toks & v_tok)
                        denom = min(len(toks), len(v_tok))
                        if denom > 0 and (inter / denom) >= limiar and not (nums_b - nums_vistos):
                            repetido = True
                            break
                if repetido:
                    alterou = True
                    continue
                vistos_tok.append(toks)
                prosas_mantidas.append(b)
            elif eh_prosa:
                prosas_mantidas.append(b)
            nums_vistos.update(nums_b)
            mantidos.append(b)

        if len(mantidos) != len(blocos):
            novas_secoes.append({"titulo": tit, "linhas": [linhas_sec[0], ""] + ("\n\n".join(mantidos)).splitlines()})
        else:
            novas_secoes.append(s)

    if not alterou:
        return texto
    reconstruido = "\n\n".join(
        re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
        for s in novas_secoes
        if any(l.strip() for l in s["linhas"])
    )
    return re.sub(r"\n{3,}", "\n\n", reconstruido).strip()


_RE_TRANSICAO_CONTINUIDADE_PARAGRAFO = re.compile(
    r"^(?:al[ée]m\s+d(?:isso|os?|as?)|paralelamente|por\s+outro\s+lado|no\s+entanto|"
    r"entretanto|contudo|todavia|apesar\s+d(?:isso|e)|em\s+nota|procurad[oa]s?|"
    r"segundo\s+especialistas|os\s+especialistas|cr[íi]ticos|em\s+resposta|"
    r"enquanto\s+isso|j[áa]\s+(?:o|a|os|as|em|no|na)|a\s+\w+\s+contesta)\b",
    re.I,
)


def _analisar_paragrafo_final_redundante(secao_dict):
    """Verifica se o último parágrafo de prosa de uma seção `##` apenas reconta os anteriores."""
    tit = secao_dict.get("titulo") or ""
    if not tit:
        return False, 0.0
    rx_ignorar = re.compile(
        r"^(?:resultados|agenda|fechamento\s+de\s+mercado|markets|curiosidade|quiz|trivia|drop\s+the\s+pin|giro|quick\s+picks|notas)\b",
        re.I,
    )
    if rx_ignorar.match(tit.strip()):
        return False, 0.0
    linhas_sec = secao_dict.get("linhas") or []
    corpo_raw = "\n".join(linhas_sec[1:]).strip()
    if not corpo_raw:
        return False, 0.0

    # Isola a introdução principal antes de eventuais subtópicos ### para não apagar fechamento de outra subseção.
    blocos = [b.strip() for b in re.split(r"\n{2,}", corpo_raw) if b.strip()]
    prosas = []
    for idx_b, b in enumerate(blocos):
        eh_prosa = (
            not b.startswith(("#", "-", "*", "•", ">", "---"))
            and not re.match(r"^\d+[.)]\s+", b)
            and "\n" not in b
        )
        if eh_prosa:
            prosas.append((idx_b, b))
    if len(prosas) < 2:
        return False, 0.0

    idx_ult, p_ult = prosas[-1]
    # Exige que o parágrafo repetido esteja na cauda (último bloco da seção e sem ### imediatamente acima).
    if idx_ult != len(blocos) - 1 or (idx_ult > 0 and blocos[idx_ult - 1].startswith("### ")):
        return False, 0.0
    if _RE_TRANSICAO_CONTINUIDADE_PARAGRAFO.match(p_ult):
        return False, 0.0

    toks_ult = {
        t for t in _tokens_paragrafo(_norm_paragrafo(p_ult))
        if len(t) >= 4 and not t.isdigit() and t not in _STOPWORDS_TOPICO
    }
    if len(toks_ult) < 8:
        return False, 0.0
    stems_ult = {t[:5] if len(t) >= 5 else t for t in toks_ult}

    blocos_prev = [b for _, b in prosas[:-1]]
    if _paragrafo_protegido_contra_remocao_redundancia(tit, p_ult, blocos_prev):
        return False, 0.0
    # Compara exclusivamente contra os parágrafos anteriores (sem concatenar `tit`), evitando
    # mutilar notas de 2 parágrafos onde o 1º é abertura genérica e o 2º traz os dados do título.
    texto_prev = "\n".join(blocos_prev)
    toks_prev = {
        t for t in _tokens_paragrafo(_norm_paragrafo(texto_prev))
        if len(t) >= 4 and not t.isdigit() and t not in _STOPWORDS_TOPICO
    }
    stems_prev = {t[:5] if len(t) >= 5 else t for t in toks_prev}

    comuns = stems_ult & stems_prev
    ratio = len(comuns) / max(1, len(stems_ult))
    limiar = float(getattr(config, "CONSOLIDACAO_PARAGRAFO_REDUNDANTE_LIMIAR", 0.42))
    min_toks = int(getattr(config, "CONSOLIDACAO_PARAGRAFO_REDUNDANTE_MIN_TOKENS", 6))
    if len(comuns) < min_toks or ratio < limiar:
        return False, ratio

    # Confirma que a abertura do parágrafo final retoma o sujeito principal do título ou da abertura (padrão colado).
    abertura_norm = _norm_paragrafo(p_ult[:110])
    toks_ancora = _tokens_paragrafo(_norm_paragrafo(f"{tit} {prosas[0][1][:140]}")) - _STOPWORDS_TOPICO
    toks_abertura = _tokens_paragrafo(abertura_norm) - _STOPWORDS_TOPICO
    if not (toks_ancora & toks_abertura):
        return False, ratio

    return True, ratio


def encontrar_paragrafos_redundantes_secao(texto):
    """Lista títulos de seções cujo parágrafo final apenas reconta os parágrafos anteriores."""
    if not texto or not str(texto).strip():
        return []
    try:
        achados = []
        for s in _dividir_h2(str(texto)):
            eh_red, _ = _analisar_paragrafo_final_redundante(s)
            if eh_red and s.get("titulo"):
                achados.append(s["titulo"])
        return achados
    except Exception:
        return []


def remover_paragrafos_redundantes_secao(texto):
    """Remove parágrafo final redundante colado de segunda fonte na mesma seção `##`."""
    if not texto or not str(texto).strip():
        return texto
    try:
        secoes = _dividir_h2(str(texto))
        alterou = False
        novas_secoes = []
        for s in secoes:
            eh_red, ratio = _analisar_paragrafo_final_redundante(s)
            if eh_red:
                linhas_sec = s["linhas"]
                corpo_raw = "\n".join(linhas_sec[1:]).strip()
                blocos = [b.strip() for b in re.split(r"\n{2,}", corpo_raw) if b.strip()]
                novo_corpo = "\n\n".join(blocos[:-1]).strip()
                novas_secoes.append({"titulo": s.get("titulo"), "linhas": [linhas_sec[0], ""] + novo_corpo.splitlines()})
                alterou = True
                logger.info(
                    f"Saneamento: removido parágrafo final redundante em '{s.get('titulo', '')}' "
                    f"(sobreposição={ratio:.2f})."
                )
            else:
                novas_secoes.append(s)
        if not alterou:
            return texto
        reconstruido = "\n\n".join(
            re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
            for s in novas_secoes
            if any(l.strip() for l in s["linhas"])
        )
        return re.sub(r"\n{3,}", "\n\n", reconstruido).strip()
    except Exception as exc:
        logger.warning(f"Erro ao remover parágrafo redundante na seção (fail-open): {exc}")
        return texto


def _remover_paragrafos_redundantes(texto):
    """Remove parágrafos de ficha técnica/sinopse SEO repetidos entre seções `##`/`###` distintas e descarta
    seções `##` subsequentes cujo corpo (>65% dos parágrafos, min 3) já foi coberto em seção anterior.
    """
    secoes = [{"titulo": None, "linhas": []}]
    for linha in texto.split("\n"):
        if linha.startswith("## "):
            secoes.append({"titulo": linha[3:].strip(), "linhas": [linha]})
        else:
            secoes[-1]["linhas"].append(linha)

    vistos = []
    vistos_seo_ents = []
    vistos_ents = set()
    vistos_nums = set()
    mantidas = []

    def _registrar_bloco_visto(b):
        nb_b = _norm_paragrafo(b)
        if len(nb_b) >= 55 or _eh_rodape_seo_curto(nb_b) or _eh_rodape_sinopse_seo(nb_b):
            vistos.append((nb_b, _tokens_paragrafo(nb_b)))
        ents_b = _entidades_paragrafo(b)
        if ents_b:
            vistos_ents.update(ents_b)
            if _eh_rodape_sinopse_seo(nb_b):
                vistos_seo_ents.append(ents_b)
        nums_b = _numeros(b)
        if nums_b:
            vistos_nums.update(nums_b)

    for s in secoes:
        tit = (s["titulo"] or "").lower()
        if (
            not s["titulo"]
            or tit.startswith("resultados")
            or "enquete" in tit
            or "daily poll" in tit
            or "voz dos" in tit
            or "listener" in tit
        ):
            mantidas.append("\n".join(s["linhas"]).strip())
            continue

        miolo, rabo = _separar_rabo(s["linhas"][1:])
        corpo_txt = "\n".join(miolo).strip()
        blocos = [b.strip() for b in re.split(r"\n{2,}", corpo_txt) if b.strip()]
        novos_blocos = []
        pendentes_sub = []
        sub_ents = set()
        prosa_na_sub = 0
        prosa_total = 0
        prosa_dup = 0
        for b in blocos:
            if b.startswith("### "):
                for pb in pendentes_sub:
                    _registrar_bloco_visto(pb)
                pendentes_sub = []
                sub_ents = _entidades_paragrafo(b)
                prosa_na_sub = 0
                novos_blocos.append(b)
                continue
            eh_prosa = not b.startswith("#") and not re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", b) and b != "---"
            nb = _norm_paragrafo(b)
            tb = _tokens_paragrafo(nb)
            rastreavel = len(nb) >= 55 or _eh_rodape_seo_curto(nb) or _eh_rodape_sinopse_seo(nb)
            if eh_prosa and rastreavel:
                if len(nb) >= 55:
                    prosa_total += 1
                eh_dup = _paragrafo_ja_visto(nb, tb, vistos) or (
                    prosa_na_sub >= 1
                    and _rodape_sinopse_seo_repetido(b, nb, vistos_seo_ents, vistos_ents, sub_ents, vistos_nums)
                )
                if eh_dup:
                    if len(nb) >= 55:
                        prosa_dup += 1
                    continue
                prosa_na_sub += 1
                sub_ents.update(_entidades_paragrafo(b))
                pendentes_sub.append(b)
            elif eh_prosa:
                prosa_na_sub += 1
                sub_ents.update(_entidades_paragrafo(b))
                pendentes_sub.append(b)
            novos_blocos.append(b)

        if prosa_total >= 3 and prosa_dup / prosa_total >= 0.65:
            if rabo:
                mantidas.append("\n".join(rabo).strip())
            continue
        if not novos_blocos and blocos:
            novos_blocos = [blocos[0]]
            pendentes_sub = [blocos[0]]

        for pb in pendentes_sub:
            _registrar_bloco_visto(pb)

        partes_sec = [s["linhas"][0]]
        if novos_blocos:
            partes_sec.append("\n\n".join(novos_blocos))
        if rabo:
            partes_sec.append("\n".join(rabo).strip())
        mantidas.append("\n\n".join(p for p in partes_sec if p))

    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(p for p in mantidas if p)).strip()


def _extrair_fala_roteiro(linha):
    """Identifica linha no formato de fala de roteiro (`**Personagem:** fala` ou `Personagem: fala`)."""
    s = (linha or "").strip()
    if not s or s[0] in "-*•#>" or re.match(r"^\d+[.)]\s+", s):
        if not s.startswith("**"):
            return None
    m = _RE_FALA_ROTEIRO.match(s)
    if not m:
        return None
    personagem = (m.group(1) or m.group(2) or m.group(3) or "").strip()
    fala = (m.group(4) or "").strip()
    if not personagem or not fala or personagem.lower() in _ROTULOS_NAO_PERSONAGEM:
        return None
    if len(personagem.split()) > 3:
        return None
    return personagem, fala


def _formatar_bloco_dialogo_em_prosa(itens, idioma="pt", apos_dois_pontos=False):
    """Converte sequência de falas/rubricas de cena em 1–2 parágrafos objetivos de prosa jornalística."""
    verbos = ("diz", "responde", "rebate", "acrescenta") if idioma != "en" else ("says", "replies", "adds")
    verbo_perg = "pergunta" if idioma != "en" else "asks"
    # Mescla falas consecutivas do mesmo personagem
    compactados = []
    for tipo, a, b in itens:
        if tipo == "fala" and compactados and compactados[-1][0] == "fala" and compactados[-1][1].lower() == a.lower():
            ant = compactados[-1][2].rstrip()
            if ant and ant[-1] not in ".!?…":
                ant += "."
            compactados[-1] = ("fala", compactados[-1][1], f"{ant} {b.strip()}")
        else:
            compactados.append((tipo, a, b))

    paragrafos = []
    buf = []
    idx_turno = 0
    inicio_apos_acao = False
    for tipo, a, b in compactados:
        if tipo == "acao":
            if buf:
                paragrafos.append(" ".join(buf))
                buf = []
            acao = a.strip()
            if acao and acao[-1] not in ".!?…":
                acao += "."
            buf.append(acao)
            inicio_apos_acao = True
            continue
        fala = b.strip()
        if fala and fala[-1] not in ".!?…":
            fala += "."
        if fala.endswith("?"):
            verbo = verbo_perg
        elif idx_turno == 0 or inicio_apos_acao:
            verbo = verbos[0]
        else:
            verbo = verbos[1 + ((idx_turno - 1) % (len(verbos) - 1))]
        prefixo = ""
        if idx_turno == 0 and not buf and not apos_dois_pontos:
            prefixo = "No diálogo da cena, " if idioma != "en" else "In the scene's dialogue, "
        buf.append(f'{prefixo}**{a}** {verbo}: "{fala}"')
        idx_turno += 1
        inicio_apos_acao = False
    if buf:
        paragrafos.append(" ".join(buf))
    return "\n\n".join(paragrafos)


def converter_dialogos_roteiro_em_prosa(texto, idioma="pt", min_falas=6):
    """Converte transcrições longas de diálogos teatrais/roteiro (>=6 falas, >=2 personagens) em prosa jornalística."""
    if not texto or not texto.strip():
        return texto
    linhas = texto.splitlines()
    saida = []
    i = 0
    n = len(linhas)
    while i < n:
        fala_ini = _extrair_fala_roteiro(linhas[i])
        if not fala_ini:
            saida.append(linhas[i])
            i += 1
            continue

        # Coleta bloco contíguo de falas (permitindo linhas em branco e rubricas curtas no meio se houver mais falas depois)
        itens = [("fala", fala_ini[0], fala_ini[1])]
        j = i + 1
        ultimo_valido = i
        while j < n:
            lj = linhas[j].strip()
            if not lj:
                j += 1
                continue
            fala_j = _extrair_fala_roteiro(linhas[j])
            if fala_j:
                itens.append(("fala", fala_j[0], fala_j[1]))
                ultimo_valido = j
                j += 1
                continue
            # Rubrica curta de cena entre falas (não-cabeçalho, não-bullet, <=220 chars) seguida de outra fala
            eh_estrutural = lj[0] in "#-*•>" or lj == "---" or bool(re.match(r"^\d+[.)]\s+", lj))
            if not eh_estrutural and len(lj) <= 220:
                k = j + 1
                while k < n and not linhas[k].strip():
                    k += 1
                if k < n and _extrair_fala_roteiro(linhas[k]):
                    itens.append(("acao", lj, ""))
                    j += 1
                    continue
            break

        n_falas = sum(1 for t, _, _ in itens if t == "fala")
        personagens = {p.lower() for t, p, _ in itens if t == "fala"}
        if n_falas >= min_falas and len(personagens) >= 2:
            ant_nao_vazia = next((l.strip() for l in reversed(saida) if l.strip()), "")
            apos_dois_pontos = ant_nao_vazia.endswith(":")
            prosa = _formatar_bloco_dialogo_em_prosa(itens, idioma=idioma, apos_dois_pontos=apos_dois_pontos)
            saida.append(prosa)
            i = ultimo_valido + 1
            continue

        saida.extend(linhas[i : ultimo_valido + 1])
        i = ultimo_valido + 1

    return re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip()


def _palavras_topico(texto):
    """Extrai palavras relevantes de tópico (>= 5 letras, excluindo stopwords genéricas)."""
    return {
        w.lower()
        for w in re.findall(r"[a-záéíóúâêôãõçA-ZÁÉÍÓÚÂÊÔÃÕÇ]{5,}", texto or "")
        if w.lower() not in _STOPWORDS_TOPICO
    }


def _pares_proprios_adjacentes(titulo):
    """Retorna pares adjacentes de palavras capitalizadas (>= 5 letras) no título (ex.: nome + sobrenome de ator)."""
    palavras = re.findall(r"[A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç]+", titulo or "")
    pares = set()
    for a, b in zip(palavras, palavras[1:]):
        if len(a) >= 5 and len(b) >= 5 and a[0].isupper() and b[0].isupper():
            pares.add(frozenset((a.lower(), b.lower())))
    return pares


def _eh_secao_giro(titulo):
    tit = (titulo or "").strip().lower()
    return any(tit == g or tit.startswith(g) for g in _SECOES_GIRO)


def _eh_secao_lista_ou_premiacao(titulo, linhas=None):
    """Identifica seções estruturais de premiação/catálogo para evitar que absorvam notícias avulsas."""
    if titulo and _RE_SECAO_PREMIACAO_OU_LISTA.search(titulo):
        return True
    if not linhas:
        return False
    qtd_h3 = sum(1 for l in linhas[1:] if l.startswith("### "))
    qtd_bullets = sum(1 for l in linhas[1:] if re.match(r"^\s*[-*•]\s+", l))
    # Seções com muitos subblocos de lista (>= 4 subtítulos ### e predomínio de bullets) funcionam como catálogos.
    return qtd_h3 >= 4 and qtd_bullets >= qtd_h3


def _eh_secao_especial_nao_fundir(titulo, linhas=None):
    tit = (titulo or "").strip().lower()
    if not tit:
        return True
    if _RE_ABERTURA_DROPS_TIT.match(tit):
        return True
    if _eh_secao_lista_ou_premiacao(titulo, linhas=linhas):
        return True
    return _eh_secao_giro(tit) or any(tit.startswith(p) for p in _PREFIXOS_ESPECIAIS_NAO_FUNDIR)


def _dividir_h2(texto):
    secoes = [{"titulo": None, "linhas": []}]
    for linha in texto.split("\n"):
        if linha.startswith("## "):
            secoes.append({"titulo": linha[3:].strip(), "linhas": [linha]})
        else:
            secoes[-1]["linhas"].append(linha)
    return secoes


def _absorver_bullets_redundantes(secoes):
    """Remove bullets curtos em seções de giro já cobertos integralmente em outra seção do documento."""
    textos_alvo = []
    for idx, s in enumerate(secoes):
        tit = (s["titulo"] or "").strip().lower()
        if not tit or any(
            tit.startswith(p)
            for p in ("resultados", "fechamento de mercado", "markets", "agenda", "voz dos", "listener", "enquete", "daily poll")
        ):
            continue
        corpo = "\n".join(s["linhas"])
        textos_alvo.append((idx, corpo.lower(), set(_numeros(corpo))))

    absorvidos = []
    nova_lista = []
    for i, s in enumerate(secoes):
        eh_giro_h2 = bool(s["titulo"]) and _eh_secao_giro(s["titulo"])
        tem_sub_roundup = bool(s["titulo"]) and any(
            l.startswith("### ") and _RE_SUB_ROUNDUP_BULLETS.search(l[4:])
            for l in s["linhas"][1:]
        )
        if not s["titulo"] or (not eh_giro_h2 and not tem_sub_roundup):
            nova_lista.append(s)
            continue

        novas_linhas = [s["linhas"][0]]
        bullets_restantes = 0
        em_sub_roundup = eh_giro_h2
        for linha in s["linhas"][1:]:
            if not eh_giro_h2 and linha.startswith("### "):
                em_sub_roundup = bool(_RE_SUB_ROUNDUP_BULLETS.search(linha[4:]))
                novas_linhas.append(linha)
                continue
            if not em_sub_roundup or not re.match(r"^\s*[-*•]\s+", linha):
                novas_linhas.append(linha)
                continue
            b_limpo = re.sub(r"^\s*[-*•]\s*(?:\*\*→\*\*\s*|→\s*)?", "", linha).strip()
            if not b_limpo or len(b_limpo) > 240:
                novas_linhas.append(linha)
                bullets_restantes += 1
                continue

            pal_b = _palavras_topico(b_limpo)
            nums_b = set(_numeros(b_limpo))
            eh_redundante = False
            if len(pal_b) >= 3:
                for j, txt_j_low, nums_j in textos_alvo:
                    if j == i:
                        continue
                    if nums_b and (nums_b - nums_j):
                        continue
                    hits = [w for w in pal_b if w in txt_j_low]
                    prop = len(hits) / len(pal_b)
                    tem_proprio = bool(re.search(r"(?<!^)\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]{3,}", b_limpo))
                    pares_b = _pares_proprios_adjacentes(b_limpo)
                    par_match = any(all(tok in txt_j_low for tok in par) for par in pares_b)
                    if (
                        (len(hits) >= 3 and prop >= 0.60)
                        or (len(hits) >= 2 and len(pal_b) == 3 and prop >= 0.66 and tem_proprio)
                        or (par_match and len(hits) >= 4 and prop >= 0.45)
                    ):
                        eh_redundante = True
                        break
            if eh_redundante:
                absorvidos.append(b_limpo[:60])
                continue
            novas_linhas.append(linha)
            bullets_restantes += 1

        tem_conteudo = any(
            l.strip() and l.strip() != "---" and not l.strip().startswith("#")
            for l in novas_linhas[1:]
        )
        if bullets_restantes > 0 or tem_conteudo:
            nova_lista.append({"titulo": s["titulo"], "linhas": novas_linhas})
    return nova_lista, absorvidos


def _norm_titulo_chave(titulo):
    return re.sub(r"[^a-z0-9áéíóúâêôãõç]+", " ", (titulo or "").lower()).strip()


_ROMANOS_OBRA = {
    "ii": "2", "iii": "3", "iv": "4", "v": "5",
    "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10",
}


def _sem_acento_consolidacao(texto):
    decomp = unicodedata.normalize("NFKD", texto or "")
    return "".join(ch for ch in decomp if not unicodedata.combining(ch)).lower()


def _limpar_nome_obra(txt):
    return re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(txt)).strip()


def _entidades_ombrela_config():
    """Carrega de config.json estúdios/plataformas/locais genéricos que não devem fundir matérias sozinhos."""
    brutos = (getattr(config, "CONSOLIDACAO", None) or {}).get("entidades_ombrela") or []
    return {_limpar_nome_obra(item) for item in brutos if _limpar_nome_obra(item)}


def _eh_entidade_ombrela(termo):
    norm = _limpar_nome_obra(termo)
    if not norm:
        return False
    ombrelas = _entidades_ombrela_config()
    if norm in ombrelas:
        return True
    # Eventos anuais recorrentes com ano colado ou separado por espaço (ex.: 'evento26', 'evento 2026') caem na mesma regra.
    sem_ano = re.sub(r"\s*\d{2,4}$", "", norm).strip()
    return bool(sem_ano and sem_ano in ombrelas)


def _codinomes_obras_numericos_config():
    """Carrega de config.json codinomes numéricos curtos conhecidos para evitar captura cega de DDDs/lotes/voos."""
    brutos = (getattr(config, "CONSOLIDACAO", None) or {}).get("codinomes_obras_numericos") or []
    return {_limpar_nome_obra(item) for item in brutos if _limpar_nome_obra(item)}


# Rótulos que indicam que o número seguinte é DDD, voo, lote ou código operacional — nunca título de obra.
_RE_ROTULO_NUMERICO_NAO_OBRA = re.compile(
    r"\b(?:ddd|erro|c[oó]digo|voo|lote|ramal|linha|sala|porta|setor|protocolo|"
    r"chamado|cep|lei|artigo|item|n[uú]mero|n[º°]|n\.)\s*$",
    re.I,
)


def _extrair_obras_e_franquias(titulo):
    """Extrai chaves normalizadas de obras/franquias (ex.: 'Franquia VI'->'franquia 6', 'Obra: Parte 3'->'obra 3') e prefixo."""
    t_orig = (titulo or "").strip()
    obras = set()
    prefixo_lider = ""

    # Franquias com numeral arábico ou romano exige palavra capitalizada/sigla antes do número
    # (impede falsos positivos como 'morre aos 93' ou 'nos anos 90').
    rx_num = re.compile(
        r"\b([A-ZÁÉÍÓÚÂÊÔÃÕÇ0-9][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç]{1,18}"
        r"(?:\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ0-9][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç]{1,16})?)"
        r"\s*(?::\s*)?(?:Parte?\s+)?(\d{1,2}|II|III|IV|V|VI|VII|VIII|IX|X)\b"
    )
    for m in rx_num.finditer(t_orig):
        base = re.sub(r"\s+", " ", _limpar_nome_obra(m.group(1))).strip()
        if not base or base in _STOPWORDS_TOPICO or base in {"temporada", "episodio", "episodios", "ano", "anos", "dia", "dias", "mes", "meses", "parte", "part"}:
            continue
        num = _ROMANOS_OBRA.get(m.group(2).lower(), m.group(2))
        if num == "0" or len(num) > 2:
            continue
        chave = f"{base} {num}"
        obras.add(chave)
        partes_b = base.split()
        if len(partes_b) > 1 and partes_b[0] in {"the", "os", "as"}:
            obras.add(f"{partes_b[-1]} {num}")

    # Subtítulos próprios com dois-pontos (ex.: 'Obra A: Subtítulo X').
    rx_dois_pontos = re.compile(
        r"([A-ZÁÉÍÓÚÂÊÔÃÕÇ0-9][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9’'&-]{1,30}"
        r"(?:\s+(?:de|da|do|das|dos|of|the|[A-ZÁÉÍÓÚÂÊÔÃÕÇ0-9][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9’'&-]{1,25})){0,2})"
        r"\s*:\s*"
        r"([A-ZÁÉÍÓÚÂÊÔÃÕÇ0-9][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9’'&-]{1,30}"
        r"(?:\s+(?:de|da|do|das|dos|a|o|um|uma|of|the|II|III|IV|V|[A-ZÁÉÍÓÚÂÊÔÃÕÇ0-9][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9’'&-]{1,25})){0,2})"
    )
    for m in rx_dois_pontos.finditer(t_orig):
        esq = _limpar_nome_obra(m.group(1))
        # Remove prefixo editorial de função antes do nome da obra (ex.: 'Diretor de Obra X: Subtítulo').
        esq = re.sub(
            r"^(?:diretor(?:a)?|criador(?:a)?|ator|atriz|roteirista|produtor(?:a)?|"
            r"elenco|protagonista|vilao|astro)\s+(?:de|da|do)\s+",
            "",
            esq,
        ).strip()
        dir_ = _limpar_nome_obra(m.group(2))
        if esq and not _eh_entidade_ombrela(esq) and len(esq) >= 3:
            obras.add(esq)
        if esq and dir_ and not _eh_entidade_ombrela(esq):
            obras.add(f"{esq} {dir_}")

    # Prefixo líder no início do título antes de dois-pontos.
    m_pref = re.match(r"^\s*([^:–—\-]{3,38}):", t_orig)
    codinomes_num = _codinomes_obras_numericos_config()
    if m_pref:
        pref_limpo = _limpar_nome_obra(m_pref.group(1))
        pals = [p for p in pref_limpo.split() if (len(p) >= 3 or p.isdigit()) and p not in _STOPWORDS_TOPICO]
        cand_pref = " ".join(pals[:3])
        # Prefixo puramente numérico (ex.: '011: ...', '041: ...') só identifica obra se constar na lista externa.
        pref_eh_num_desconhecido = cand_pref.isdigit() and cand_pref not in codinomes_num
        if cand_pref and not _eh_entidade_ombrela(cand_pref) and not pref_eh_num_desconhecido:
            prefixo_lider = cand_pref
            if not any(cand_pref in o for o in obras):
                obras.add(cand_pref)

    # Reconhece apenas codinomes numéricos explícitos em config.json sem rótulo operacional antes (DDD/erro/voo/lote).
    for cod in codinomes_num:
        for m_cod in re.finditer(rf"\b{re.escape(cod)}\b", t_orig, flags=re.I):
            if not _RE_ROTULO_NUMERICO_NAO_OBRA.search(t_orig[:m_cod.start()]):
                obras.add(cod)

    return obras, prefixo_lider


def _entidades_especificas_texto(texto):
    """Extrai entidades próprias e siglas não-genéricas para detectar vínculo real ou conflito de tema."""
    limpo = re.sub(r"[*_`\"'“”‘’]", "", texto or "")
    ents = set()
    for m in re.finditer(
        r"\b([A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9&-]{2,}(?:\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9&-]{2,}){0,2})\b",
        limpo,
    ):
        norm = _limpar_nome_obra(m.group(1))
        if not norm or norm in _STOPWORDS_TOPICO or norm in _STOPWORDS_ENTIDADE_SEO or _eh_entidade_ombrela(norm):
            continue
        pals = [p for p in norm.split() if p not in _STOPWORDS_TOPICO and not _eh_entidade_ombrela(p)]
        if not pals:
            continue
        if len(pals) >= 2:
            ents.add(" ".join(pals[:2]))
            if len(pals) >= 3:
                ents.add(" ".join(pals[-2:]))
        elif len(pals[0]) >= 4 or pals[0].isupper():
            ents.add(pals[0])
    # Anos futuros ou siglas uppercase relevantes (ex.: '2027', siglas de 2-6 letras).
    for m_sig in re.finditer(r"\b([A-Z]{2,6}|202[6-9]|203\d)\b", limpo):
        tok = m_sig.group(1).lower()
        if not _eh_entidade_ombrela(tok):
            ents.add(tok)
    return ents


def _tem_conflito_obra_principal(
    prefixo_lider_nov,
    obras_ant,
    obras_nov,
    texto_ant_norm,
    texto_nov_norm,
    tit_ant_norm="",
    ents_tit_ant=None,
):
    """Bloqueia agrupamento quando duas matérias tratam claramente de obras/franquias distintas."""
    # Se a nova seção abre com 'Obra X: ...' e essa obra não aparece na seção principal, trata-se de pauta distinta.
    if prefixo_lider_nov and prefixo_lider_nov not in texto_ant_norm:
        return True
    # Impede que uma matéria de Obra B seja absorvida por uma seção de Obra A só porque A citou B no corpo.
    if obras_nov and not (obras_ant & obras_nov):
        obra_no_titulo_ant = bool(tit_ant_norm) and any(
            len(o) >= 3 and re.search(rf"\b{re.escape(o)}\b", tit_ant_norm)
            for o in obras_nov
        )
        if not obra_no_titulo_ant and ents_tit_ant:
            ents_ant_relev = [
                e for e in ents_tit_ant
                if len(e) >= 4 and not e.isdigit() and not _eh_entidade_ombrela(e)
                ]
            if ents_ant_relev and not any(
                re.search(rf"\b{re.escape(e)}\b", texto_nov_norm) for e in ents_ant_relev
            ):
                return True
    if obras_ant and obras_nov and not (obras_ant & obras_nov):
        # Considera mesma franquia quando uma referência tem numeral ('Franquia 5') e outra usa subtítulo ('Franquia: Subtítulo').
        bases_ant = {re.sub(r"\s+\d+$", "", o): (re.search(r"(\d+)$", o).group(1) if re.search(r"(\d+)$", o) else None) for o in obras_ant}
        mesma_franquia_sem_conflito = False
        for o_nov in obras_nov:
            base_nov = re.sub(r"\s+\d+$", "", o_nov)
            m_num = re.search(r"(\d+)$", o_nov)
            num_nov = m_num.group(1) if m_num else None
            if base_nov in bases_ant and not _eh_entidade_ombrela(base_nov):
                num_ant = bases_ant[base_nov]
                if num_ant is None or num_nov is None or num_ant == num_nov:
                    mesma_franquia_sem_conflito = True
                    break
        if mesma_franquia_sem_conflito:
            return False
        menciona_ant_em_nov = any(len(o) >= 3 and re.search(rf"\b{re.escape(o)}\b", texto_nov_norm) for o in obras_ant)
        menciona_nov_em_ant = any(len(o) >= 3 and re.search(rf"\b{re.escape(o)}\b", texto_ant_norm) for o in obras_nov)
        if not (menciona_ant_em_nov and menciona_nov_em_ant):
            return True
    return False


def _eh_mesmo_evento_pessoa(tit1, tit2, comum_tit, pares_comuns):
    """Permite fundir duas matérias sobre a mesma pessoa quando tratam do mesmo evento (ex.: morte + homenagens)."""
    if not pares_comuns or len(comum_tit) != 2:
        return False
    ambos_evento = bool(_RE_EVENTO_PESSOA.search(tit1 or "")) and bool(_RE_EVENTO_PESSOA.search(tit2 or ""))
    return ambos_evento


def _eh_mesma_franquia_serie(tit1, tit2, comum_tit, pares_comuns):
    """Permite fundir 2 matérias da mesma série/franquia cujo nome próprio tem 2 palavras (ex.: 'Harry Potter')."""
    if not pares_comuns:
        return False
    t1, t2 = (tit1 or "").lower(), (tit2 or "").lower()
    marcadores = ("série", "serie", "episódio", "episodio", "episódios", "episodios", "temporada", "calendário", "calendario", "hbo")
    return any(m in t1 for m in marcadores) and any(m in t2 for m in marcadores)


def _dividir_blocos_com_h3(corpo_txt):
    """Separa o preâmbulo inicial de uma seção dos eventuais subtítulos `###` internos já existentes."""
    linhas = (corpo_txt or "").splitlines()
    intro = []
    subs = []
    sub_atual = None
    for linha in linhas:
        if linha.startswith("### "):
            sub_atual = {"titulo": linha[4:].strip(), "linhas": []}
            subs.append(sub_atual)
        elif sub_atual is None:
            intro.append(linha)
        else:
            sub_atual["linhas"].append(linha)
    return "\n".join(intro).strip(), subs


def _filtrar_blocos_redundantes_para_anexacao(corpo_str, vistos_alvo, bullets_alvo_norm, vistos_ents, nums_alvo=None):
    """Remove parágrafos, bullets e rodapés SEO repetidos (sem apagar números inéditos) antes de anexar em `###`."""
    blocos_novos = []
    nums_alvo_set = nums_alvo if nums_alvo is not None else set()
    for b in re.split(r"\n{2,}", corpo_str or ""):
        b_str = b.strip()
        if not b_str:
            continue
        linhas_b = b_str.splitlines()
        if all(re.match(r"^\s*[-*•]\s+", l) for l in linhas_b if l.strip()):
            filtradas_b = [
                l for l in linhas_b
                if not l.strip()
                or _norm_paragrafo(re.sub(r"^\s*[-*•]\s+", "", l)) not in bullets_alvo_norm
                or bool(set(_numeros(l)) - nums_alvo_set)
                ]
            if not any(l.strip() for l in filtradas_b):
                continue
            b_str = "\n".join(filtradas_b).strip()
        eh_prosa = not b_str.startswith("#") and not re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", b_str) and b_str != "---"
        nb = _norm_paragrafo(b_str)
        tem_num_inedito = bool(set(_numeros(b_str)) - nums_alvo_set)
        if eh_prosa and nb and not tem_num_inedito:
            tb = _tokens_paragrafo(nb)
            if (len(nb) >= 55 or _eh_rodape_seo_curto(nb)) and _paragrafo_ja_visto(nb, tb, vistos_alvo):
                continue
            if _eh_rodape_sinopse_seo(nb) and vistos_ents:
                ents_b = _entidades_paragrafo(b_str)
                if len(ents_b) >= 2 and len(ents_b & vistos_ents) / len(ents_b) >= 0.75:
                    continue
        blocos_novos.append(b_str)
    return blocos_novos


def _pares_proprios_curtos(titulo):
    """Captura pares adjacentes de nomes próprios mesmo com sobrenome curto (ex.: 'Nome A Sobrenome')."""
    palavras = re.findall(r"[A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç]+", titulo or "")
    return {
        frozenset((a.lower(), b.lower()))
        for a, b in zip(palavras, palavras[1:])
        if len(a) >= 3 and len(b) >= 3 and a[0].isupper() and b[0].isupper()
    }


def _tokens_lead_comparacao(titulo, corpo, excluir_tokens=None):
    """Extrai palavras informativas (>= 3 letras) do título + abertura (incluindo bullets ligados por ':')."""
    excluir = set(excluir_tokens or ())
    paragrafos = [b.strip() for b in re.split(r"\n{2,}", corpo or "") if b.strip()]
    lead = paragrafos[0] if paragrafos else ""
    if lead.endswith(":") and len(paragrafos) > 1:
        lead = f"{lead} {paragrafos[1]}"
    bruto = _sem_acento_consolidacao(f"{titulo or ''} {lead}")
    tokens = set()
    for w in re.findall(r"[a-z0-9]{3,}", bruto):
        if w in excluir or w.isdigit() or _eh_entidade_ombrela(w):
            continue
        if w in {_sem_acento_consolidacao(sw) for sw in _STOPWORDS_TOPICO}:
            continue
        # Ignora verbos de relato/preposições/cidades-evento comuns que inflam similaridade superficial.
        if w in {"com", "para", "por", "uma", "uns", "das", "dos", "que", "como", "mais", "apenas", "disse", "afirmou", "segundo", "sobre", "entre", "sao", "paulo"}:
            continue
        tokens.add(w)
    return tokens


def _eh_mesmo_fato_subsecao(tit_a, corpo_a, tit_b, corpo_b, ents_pai=None):
    """Detecta quando dois blocos tratam do mesmo fato jornalístico com títulos parafraseados de portais distintos."""
    if not corpo_a or not corpo_b:
        return False
    norm_a = _norm_paragrafo(corpo_a)[:650]
    norm_b = _norm_paragrafo(corpo_b)[:650]
    if norm_a and norm_b:
        sim_corpo = SequenceMatcher(None, norm_a, norm_b).ratio()
        if sim_corpo >= 0.62 and (len(norm_b) >= 150 or sim_corpo >= 0.72):
            return True
        # Subtópicos curtos (< 150 chars, ex.: atualização de 1 frase) só caem se forem cópia quase literal.
        if len(norm_b) < 150:
            return False

    excluir_pai = {_sem_acento_consolidacao(e) for e in (ents_pai or set())}
    excluir_tokens_pai = {tok for e in excluir_pai for tok in e.split() if len(tok) >= 3}

    ents_a = {
        e for e in _entidades_especificas_texto(f"{tit_a}\n{corpo_a}")
        if e not in excluir_pai and not _eh_entidade_ombrela(e)
    }
    ents_b = {
        e for e in _entidades_especificas_texto(f"{tit_b}\n{corpo_b}")
        if e not in excluir_pai and not _eh_entidade_ombrela(e)
    }
    ents_comuns = {e for e in (ents_a & ents_b) if len(e) >= 4 and not e.isdigit()}

    toks_a = _tokens_lead_comparacao(tit_a, corpo_a, excluir_tokens=excluir_tokens_pai)
    toks_b = _tokens_lead_comparacao(tit_b, corpo_b, excluir_tokens=excluir_tokens_pai)
    lead_comum = toks_a & toks_b
    overlap_lead = len(lead_comum) / max(1, min(len(toks_a), len(toks_b))) if (toks_a and toks_b) else 0.0

    # Termos significativos apenas dos títulos (fora da obra pai) evitam fundir subpautas distintas no mesmo painel/evento.
    toks_tit_a = _tokens_lead_comparacao(tit_a, "", excluir_tokens=excluir_tokens_pai)
    toks_tit_b = _tokens_lead_comparacao(tit_b, "", excluir_tokens=excluir_tokens_pai)
    tem_acao_tit_comum = bool(toks_tit_a & toks_tit_b)

    sim_tit = SequenceMatcher(None, _norm_titulo_chave(tit_a), _norm_titulo_chave(tit_b)).ratio()
    if sim_tit >= 0.65 and overlap_lead >= 0.45 and len(lead_comum) >= 4:
        return True
    if not tem_acao_tit_comum and sim_tit < 0.42:
        return False
    if len(ents_comuns) >= 3 and overlap_lead >= 0.35 and len(lead_comum) >= 4:
        return True
    if len(ents_comuns) >= 2 and sim_tit >= 0.45 and overlap_lead >= 0.30 and len(lead_comum) >= 6:
        return True
    if len(ents_comuns) >= 2 and overlap_lead >= 0.45 and len(lead_comum) >= 5:
        return True
    return False


def _mesclar_subsecao_duplicada(bloco_base_txt, corpo_dup_txt):
    """Mescla dados/bullets inéditos de um bloco duplicado no bloco canônico sem repetir o lead."""
    blocos_base = [b.strip() for b in re.split(r"\n{2,}", bloco_base_txt or "") if b.strip()]
    blocos_dup = [b.strip() for b in re.split(r"\n{2,}", corpo_dup_txt or "") if b.strip()]
    if not blocos_dup:
        return bloco_base_txt

    nums_base = set(_numeros(bloco_base_txt))
    vistos_base = [
        (_norm_paragrafo(b), _tokens_paragrafo(_norm_paragrafo(b)))
        for b in blocos_base
        if len(_norm_paragrafo(b)) >= 40
    ]
    bullets_base_norm = {
        _norm_paragrafo(re.sub(r"^\s*[-*•]\s+", "", l))
        for b in blocos_base
        for l in b.splitlines()
        if re.match(r"^\s*[-*•]\s+", l)
    }

    adicoes = []
    for idx_b, b_dup in enumerate(blocos_dup):
        linhas_b = b_dup.splitlines()
        nums_extra = set(_numeros(b_dup)) - nums_base
        # O 1º parágrafo de prosa de uma notícia duplicada é descartado se não trouxer nenhum número inédito.
        if idx_b == 0 and not any(re.match(r"^\s*[-*•]\s+", l) for l in linhas_b):
            if not nums_extra:
                continue
            adicoes.append(b_dup)
            nums_base.update(_numeros(b_dup))
            continue

        if all(re.match(r"^\s*[-*•]\s+", l) for l in linhas_b if l.strip()):
            novas_bullets = [
                l for l in linhas_b
                if not l.strip()
                or (
                    _norm_paragrafo(re.sub(r"^\s*[-*•]\s+", "", l)) not in bullets_base_norm
                    and bool(set(_numeros(l)) - nums_base or len(_norm_paragrafo(l)) >= 35)
                )
                ]
            if novas_bullets:
                adicoes.append("\n".join(novas_bullets).strip())
                nums_base.update(_numeros("\n".join(novas_bullets)))
            continue

        nb = _norm_paragrafo(b_dup)
        tb = _tokens_paragrafo(nb)
        if not nums_extra and nb and _paragrafo_ja_visto(nb, tb, vistos_base):
            continue
        if nums_extra:
            adicoes.append(b_dup)
            nums_base.update(_numeros(b_dup))

    if not adicoes:
        return bloco_base_txt
    return (bloco_base_txt.rstrip() + "\n\n" + "\n\n".join(adicoes)).strip()


def _realocar_h3_deslocados(secoes):
    """Solta subtítulos `###` aninhados em `##` alheio (só por citação no corpo) quando há `##` próprio da obra."""
    candidatos_h2 = []
    for idx, s in enumerate(secoes):
        tit = (s.get("titulo") or "").strip()
        if not tit or _eh_secao_especial_nao_fundir(tit, linhas=s.get("linhas")):
            continue
        obras_h2, _ = _extrair_obras_e_franquias(tit)
        candidatos_h2.append((idx, _limpar_nome_obra(tit), obras_h2))

    novas_secoes = []
    alterou = False
    for idx, s in enumerate(secoes):
        tit_p = (s.get("titulo") or "").strip()
        if not tit_p or _eh_secao_especial_nao_fundir(tit_p, linhas=s.get("linhas")):
            novas_secoes.append(s)
            continue

        conteudo_p, rabo_p = _separar_rabo(s["linhas"][1:])
        intro_p, subs_p = _dividir_blocos_com_h3("\n".join(conteudo_p))
        if not subs_p:
            novas_secoes.append(s)
            continue

        obras_p, _ = _extrair_obras_e_franquias(tit_p)
        ents_p = _entidades_especificas_texto(tit_p)
        t_p = _palavras_topico(tit_p)
        ancoras_distintivas_p = [
            e for e in (ents_p | obras_p)
            if len(e) >= 4 and not e.isdigit() and not _eh_entidade_ombrela(e)
            ]

        subs_mantidos = []
        extraidos = []
        for sub in subs_p:
            sub_tit = sub["titulo"]
            sub_corpo = "\n".join(sub["linhas"]).strip()
            obras_c, _ = _extrair_obras_e_franquias(sub_tit)
            ents_c = _entidades_especificas_texto(sub_tit)
            t_c = _palavras_topico(sub_tit)
            sub_full_norm = _limpar_nome_obra(f"{sub_tit} {sub_corpo}")

            sem_vinculo_pai = (
                bool(obras_c or ents_c)
                and not (obras_c & obras_p)
                and not (ents_c & ents_p)
                and not (t_c & t_p)
                and bool(ancoras_distintivas_p)
                and not any(re.search(rf"\b{re.escape(a)}\b", sub_full_norm) for a in ancoras_distintivas_p)
            )
            alvo_proprio_existe = sem_vinculo_pai and any(
                idx_q != idx
                and (
                    bool(obras_c & obras_q)
                    or any(len(o) >= 4 and re.search(rf"\b{re.escape(o)}\b", tit_q_norm) for o in (obras_c | ents_c))
                )
                for idx_q, tit_q_norm, obras_q in candidatos_h2
            )
            if alvo_proprio_existe and sub_corpo:
                extraidos.append({
                    "titulo": sub_tit,
                    "linhas": [f"## {sub_tit}", ""] + sub["linhas"],
                })
                alterou = True
            else:
                subs_mantidos.append(sub)

        if len(subs_mantidos) == len(subs_p):
            novas_secoes.append(s)
            continue

        linhas_p = [f"## {tit_p}"]
        if intro_p:
            linhas_p.extend(["", intro_p])
        for sub in subs_mantidos:
            linhas_p.extend(["", f"### {sub['titulo']}"] + (["", *sub["linhas"]] if sub["linhas"] else []))
        linhas_p.extend(rabo_p)
        novas_secoes.append({"titulo": tit_p, "linhas": linhas_p})
        novas_secoes.extend(extraidos)

    return novas_secoes if alterou else secoes


def _deduplicar_subsecoes_internas(secao):
    """Deduplica subseções `###` quase idênticas entre si ou à introdução da mesma seção `##`."""
    tit_pai = (secao.get("titulo") or "").strip()
    if not tit_pai or _eh_secao_especial_nao_fundir(tit_pai, linhas=secao.get("linhas")):
        return secao, [], set()

    conteudo, rabo = _separar_rabo(secao["linhas"][1:])
    intro_txt, subs = _dividir_blocos_com_h3("\n".join(conteudo))
    if not subs:
        return secao, [], set()

    ents_pai = _entidades_especificas_texto(tit_pai) | _extrair_obras_e_franquias(tit_pai)[0]
    nums_titulos_removidos = set()
    dups_resolvidos = []
    subs_finais = []

    for sub in subs:
        sub_tit = sub["titulo"]
        sub_corpo = "\n".join(sub["linhas"]).strip()
        if not sub_corpo:
            continue

        if intro_txt and _eh_mesmo_fato_subsecao(tit_pai, intro_txt, sub_tit, sub_corpo, ents_pai=ents_pai):
            intro_txt = _mesclar_subsecao_duplicada(intro_txt, sub_corpo)
            nums_titulos_removidos.update(_numeros(sub_tit))
            dups_resolvidos.append(f"{sub_tit[:40]} ⊂ {tit_pai[:30]}")
            continue

        mesclado = False
        for existente in subs_finais:
            ex_corpo = "\n".join(existente["linhas"]).strip()
            if _eh_mesmo_fato_subsecao(existente["titulo"], ex_corpo, sub_tit, sub_corpo, ents_pai=ents_pai):
                novo_ex = _mesclar_subsecao_duplicada(ex_corpo, sub_corpo)
                existente["linhas"] = novo_ex.splitlines()
                nums_titulos_removidos.update(_numeros(sub_tit))
                dups_resolvidos.append(f"{sub_tit[:40]} ⊂ {existente['titulo'][:30]}")
                mesclado = True
                break
        if not mesclado:
            subs_finais.append({"titulo": sub_tit, "linhas": sub_corpo.splitlines()})

    if not dups_resolvidos:
        return secao, [], set()

    novas_linhas = [f"## {tit_pai}"]
    if intro_txt:
        novas_linhas.extend(["", intro_txt])
    for sub in subs_finais:
        novas_linhas.extend(["", f"### {sub['titulo']}", ""] + sub["linhas"])
    novas_linhas.extend(rabo)
    return {"titulo": tit_pai, "linhas": novas_linhas}, dups_resolvidos, nums_titulos_removidos


def _secoes_compartilham_mesmo_evento(
    tit_ant,
    tit_nov,
    ents_ant,
    ents_nov,
    c_ant,
    c_nov,
    pares_ant=None,
    pares_nov=None,
    cruz_bidirecional=False,
):
    """Detecta se duas seções `##` distintas cobrem o mesmo evento central apesar de títulos diferentes."""
    if not ents_ant or not ents_nov or not c_ant or not c_nov:
        return False, 0, 0
    # Se ambos os títulos trazem pares nominais próprios distintos sem cruzamento, evita fundir pessoas diferentes.
    if pares_ant and pares_nov and not (pares_ant & pares_nov) and not cruz_bidirecional:
        return False, 0, 0
    # Se ambos os títulos possuem sujeitos principais próprios disjuntos (ex.: 'Flamengo prioriza...' vs 'Fabrício Bruno projeta Cruzeiro'),
    # evita fundir reportagens distintas só porque citam os mesmos clubes grandes ou a mesma competição no corpo.
    ents_t_ant = _entidades_especificas_texto(tit_ant) - _ENTIDADES_AMPLAS_GIRO
    ents_t_nov = _entidades_especificas_texto(tit_nov) - _ENTIDADES_AMPLAS_GIRO
    if ents_t_ant and ents_t_nov and not (ents_t_ant & ents_t_nov) and not cruz_bidirecional:
        # Só prossegue se os dois corpos não citarem sujeitos exclusivos incompatíveis; exige maioria dos tokens das entidades.
        if not (ents_t_ant <= ents_nov and ents_t_nov <= ents_ant):
            return False, 0, 0

    min_ents = int(getattr(config, "CONSOLIDACAO_FUSAO_EVENTO_MIN_ENTIDADES", 3))
    min_corpo = int(getattr(config, "CONSOLIDACAO_FUSAO_EVENTO_MIN_CORPO_TOKENS", 6))
    ratio_min = float(getattr(config, "CONSOLIDACAO_FUSAO_EVENTO_RATIO_CORPO", 0.22))

    ents_comuns_esp = {
        e for e in (ents_ant & ents_nov)
        if len(e) >= 3
        and not e.isdigit()
        and e not in _STOPWORDS_TOPICO
        and not _eh_entidade_ombrela(e)
    }
    if len(ents_comuns_esp) < min_ents:
        return False, len(ents_comuns_esp), 0

    comum_corpo = c_ant & c_nov
    ratio_corpo = len(comum_corpo) / max(1, min(len(c_ant), len(c_nov)))
    if len(comum_corpo) < min_corpo or ratio_corpo < ratio_min:
        return False, len(ents_comuns_esp), len(comum_corpo)

    return True, len(ents_comuns_esp), len(comum_corpo)


def encontrar_secoes_evento_duplicado(texto):
    """Identifica pares de seções `##` distintas que tratam do mesmo evento central para alerta no `--auditar`."""
    if not texto or not str(texto).strip():
        return []
    try:
        secoes = _dividir_h2(str(texto))
        perfis = []
        achados = []
        for s in secoes:
            tit = s.get("titulo") or ""
            if not tit or _eh_secao_especial_nao_fundir(tit, linhas=s.get("linhas")):
                continue
            miolo, _ = _separar_rabo((s.get("linhas") or [])[1:])
            corpo_txt = "\n".join(miolo).strip()
            if not corpo_txt:
                continue
            pares = _pares_proprios_adjacentes(tit)
            obras, prefixo = _extrair_obras_e_franquias(tit)
            ents_tit = _entidades_especificas_texto(tit)
            ents = ents_tit | _entidades_especificas_texto(corpo_txt)
            c_toks = _palavras_topico(corpo_txt)
            t_norm = _limpar_nome_obra(f"{tit} {corpo_txt}")
            tit_norm = _limpar_nome_obra(tit)
            for p_ant in perfis:
                if _tem_conflito_obra_principal(
                    prefixo,
                    p_ant["obras"],
                    obras,
                    p_ant["t_norm"],
                    t_norm,
                    tit_ant_norm=p_ant["tit_norm"],
                    ents_tit_ant=p_ant["ents_tit"],
                ):
                    continue
                mesmo, n_ents, n_corpo = _secoes_compartilham_mesmo_evento(
                    p_ant["tit"],
                    tit,
                    p_ant["ents"],
                    ents,
                    p_ant["c_toks"],
                    c_toks,
                    pares_ant=p_ant["pares"],
                    pares_nov=pares,
                )
                if mesmo:
                    achados.append(f"'{p_ant['tit'][:40]}' ↔ '{tit[:40]}' ({n_ents} ents, {n_corpo} toks)")
            perfis.append({
                "tit": tit,
                "pares": pares,
                "obras": obras,
                "ents_tit": ents_tit,
                "ents": ents,
                "c_toks": c_toks,
                "t_norm": t_norm,
                "tit_norm": tit_norm,
            })
        return achados
    except Exception:
        return []


def consolidar_secoes_mesmo_assunto_detalhado(texto, titulos_protegidos=None):
    """Agrupa desdobramentos do mesmo tema/obra/clube/pessoa/empresa sob `##` único com `###` sem perder números.

    `titulos_protegidos`: conjunto opcional de títulos (normalizados ou crus) recém-promovidos pela
    Revisão Estrutural que NÃO devem ser re-aninhados automaticamente.

    Retorna `(texto_consolidado, {"secoes_concatenadas": [...], "bullets_absorvidos": [...]})`.
    """
    info = {"secoes_concatenadas": [], "bullets_absorvidos": []}
    if not texto or not texto.strip():
        return texto, info

    try:
        protegidos = {_norm_titulo_chave(t) for t in (titulos_protegidos or []) if t}
        nums_antes = set(_numeros(texto))
        secoes, absorvidos = _absorver_bullets_redundantes(_dividir_h2(texto))
        secoes = _realocar_h3_deslocados(secoes)
        info["bullets_absorvidos"] = absorvidos
        nums_titulos_dup_descartados = set()

        prefixos_guarda_chuva = [
            _sem_acento_consolidacao(str(p)).lower().strip()
            for p in (getattr(config, "CONSOLIDACAO_PREFIXOS_GUARDA_CHUVA_NAO_ABSORVER", None) or ())
            if str(p).strip()
        ]
        marcas_amplas_merge = _obter_marcas_amplas_promocao_h3()

        def _prefixo_guarda_chuva(titulo_s):
            tn = re.sub(r"[^a-z0-9\s]", " ", _sem_acento_consolidacao(str(titulo_s or "")).lower())
            tn = re.sub(r"\s+", " ", tn).strip()
            for pf in prefixos_guarda_chuva:
                if pf and tn.startswith(pf):
                    return pf
            return ""

        consolidadas = []
        meta_norm = []
        for s in secoes:
            tit = s["titulo"]
            if _eh_secao_especial_nao_fundir(tit, linhas=s.get("linhas")) or (tit and _norm_titulo_chave(tit) in protegidos):
                consolidadas.append(s)
                meta_norm.append(None)
                continue

            t_nov = _palavras_topico(tit)
            pf_nov = _prefixo_guarda_chuva(tit)
            pares_nov = _pares_proprios_adjacentes(tit)
            pares_curtos_nov = _pares_proprios_curtos(tit)
            obras_nov, prefixo_lider_nov = _extrair_obras_e_franquias(tit)
            ents_tit_nov = _entidades_especificas_texto(tit)
            miolo_nov, rabo_nov = _separar_rabo(s["linhas"][1:])
            corpo_nov_txt = "\n".join(miolo_nov).strip()
            c_nov = _palavras_topico(corpo_nov_txt)
            ents_nov = ents_tit_nov | _entidades_especificas_texto(corpo_nov_txt)
            texto_nov_norm = _limpar_nome_obra(f"{tit} {corpo_nov_txt}")

            idx_alvo = None
            melhor_score = None
            if corpo_nov_txt:
                for k, meta in enumerate(meta_norm):
                    if meta is None:
                        continue
                    (
                        t_ant,
                        c_ant,
                        pares_ant,
                        pares_curtos_ant,
                        obras_ant,
                        ents_tit_ant,
                        ents_ant,
                        texto_ant_norm,
                        tit_ant_norm,
                        tit_ant,
                    ) = meta

                    # Impede que matérias independentes (ex.: calendário do Palmeiras) sejam engolidas por
                    # seções guarda-chuva anteriores (ex.: Mercado da Bola) que apenas citam o mesmo clube.
                    pf_ant = _prefixo_guarda_chuva(tit_ant)
                    if (pf_ant and pf_nov != pf_ant) or (pf_nov and not pf_ant):
                        continue

                    if _tem_conflito_obra_principal(
                        prefixo_lider_nov,
                        obras_ant,
                        obras_nov,
                        texto_ant_norm,
                        texto_nov_norm,
                        tit_ant_norm=tit_ant_norm,
                        ents_tit_ant=ents_tit_ant,
                    ):
                        continue

                    comum_tit = t_ant & t_nov
                    comum_obras = obras_ant & obras_nov
                    pares_comuns = pares_ant & pares_nov
                    comum_ents_especificas = ents_ant & ents_nov
                    # Remove tokens de primeiro nome que pertencem a pessoas/personagens distintos (ex.: Pessoa A vs Pessoa B).
                    pares_disjuntos_tokens = {
                        w for w in comum_tit
                        if any(w in p for p in (pares_curtos_ant - pares_curtos_nov))
                        and any(w in p for p in (pares_curtos_nov - pares_curtos_ant))
                    }
                    comum_tit_filtrado = comum_tit - pares_disjuntos_tokens

                    # Cross-mention bidirecional exige entidades próprias distintas entre títulos (exclui anos soltos e mesmo token igual).
                    def _termos_distintivos(ents_set):
                        termos = set()
                        for e in ents_set:
                            if len(e) >= 4 and not e.isdigit():
                                termos.add(e)
                            pals_e = e.split()
                            _qualificadores_clube_geo = {
                                "city", "united", "madrid", "milao", "milan", "munique", "munich",
                                "palace", "villa", "forest", "hotspur", "athletic", "mineiro",
                                "paranaense", "goianiense", "sociedad", "betis", "norte", "sul",
                            }
                            if len(pals_e) >= 2 and pals_e[1] not in _qualificadores_clube_geo:
                                primeiro = pals_e[0]
                                if len(primeiro) >= 8 and primeiro not in _STOPWORDS_TOPICO and not _eh_entidade_ombrela(primeiro):
                                    termos.add(primeiro)
                        return termos

                    ents_tit_ant_dist = _termos_distintivos(ents_tit_ant | obras_ant) - (ents_tit_nov | obras_nov)
                    ents_tit_nov_dist = _termos_distintivos(ents_tit_nov | obras_nov) - (ents_tit_ant | obras_ant)
                    # Quando os títulos não compartilham assunto fora de marcas amplas/anos, ignora marcas amplas no cruzamento bidirecional.
                    tit_ant_sem_marca = _tokens_titulo_sem_marcas_amplas(tit_ant, marcas_amplas_merge)
                    tit_nov_sem_marca = _tokens_titulo_sem_marcas_amplas(tit, marcas_amplas_merge)
                    assunto_tit_comum = {
                        tok for tok in (tit_ant_sem_marca & tit_nov_sem_marca)
                        if not (tok.isdigit() and 2020 <= int(tok) <= 2035)
                    }
                    if not assunto_tit_comum:
                        ents_tit_ant_dist = {e for e in ents_tit_ant_dist if _sem_acento_consolidacao(e).lower() not in marcas_amplas_merge}
                        ents_tit_nov_dist = {e for e in ents_tit_nov_dist if _sem_acento_consolidacao(e).lower() not in marcas_amplas_merge}
                    cruz_bidirecional = (
                        any(re.search(rf"\b{re.escape(e)}\b", texto_nov_norm) for e in ents_tit_ant_dist)
                        and any(re.search(rf"\b{re.escape(e)}\b", texto_ant_norm) for e in ents_tit_nov_dist)
                    )
                    mesmo_evento_corpo, _, _ = _secoes_compartilham_mesmo_evento(
                        tit_ant,
                        tit,
                        ents_ant,
                        ents_nov,
                        c_ant,
                        c_nov,
                        pares_ant=pares_ant,
                        pares_nov=pares_nov,
                        cruz_bidirecional=cruz_bidirecional,
                    )

                    if not comum_tit_filtrado and not comum_obras and not pares_comuns and not cruz_bidirecional and not mesmo_evento_corpo:
                        continue

                    comum_total = (t_ant | c_ant) & (t_nov | c_nov)
                    comum_corpo = c_ant & c_nov
                    ratio_corpo = len(comum_corpo) / max(1, min(len(c_ant), len(c_nov)))
                    so_nome_pessoa = len(comum_tit) == 2 and frozenset(comum_tit) in pares_comuns
                    excecao_evento = so_nome_pessoa and (
                        _eh_mesmo_evento_pessoa(tit_ant, tit, comum_tit, pares_comuns)
                        or _eh_mesma_franquia_serie(tit_ant, tit, comum_tit, pares_comuns)
                    )
                    # Mesma pessoa + entidade compartilhada do mesmo caso/empresa (ex.: Pessoa X + Empresa Y), sem conflito de obra.
                    mesma_pessoa_mesmo_caso = so_nome_pessoa and (
                        len(comum_ents_especificas - {p for par in pares_comuns for p in par}) >= 1
                        or (len(comum_corpo) >= 2 and bool(re.search(r"\b(?:morte|morre|morreu|rip)\b", f"{tit_ant} {tit}", re.I)))
                    )
                    # Título traduzido compartilhando palavra-chave e múltiplas entidades da mesma equipe/estúdio.
                    match_traducao_entidades = (
                        len(comum_tit_filtrado) >= 1
                        and (len(comum_ents_especificas) >= 3 or (len(comum_ents_especificas) >= 2 and ratio_corpo >= 0.25))
                    )
                    match_forte_corpo = len(comum_corpo) >= 6 and ratio_corpo >= 0.45
                    nums_comuns_obra = bool((set(_numeros(corpo_nov_txt)) & set(_numeros(texto_ant_norm))) - comum_obras)
                    match_obra = bool(comum_obras) and (len(comum_total) >= 2 or nums_comuns_obra)

                    if (
                        match_obra
                        or cruz_bidirecional
                        or mesmo_evento_corpo
                        or match_traducao_entidades
                        or (not so_nome_pessoa and len(comum_tit_filtrado) >= 2 and len(comum_total) >= 5)
                        or ((excecao_evento or mesma_pessoa_mesmo_caso) and len(comum_tit) >= 2 and len(comum_total) >= 2)
                        or (len(comum_tit_filtrado) >= 1 and match_forte_corpo)
                    ):
                        match_obra_titulo = bool(comum_obras) or (
                            bool(obras_nov)
                            and any(len(o) >= 3 and re.search(rf"\b{re.escape(o)}\b", tit_ant_norm) for o in obras_nov)
                        )
                        score = (
                            1 if match_obra_titulo else 0,
                            len(ents_tit_ant & ents_tit_nov),
                            len(comum_tit_filtrado),
                            len(comum_ents_especificas),
                            len(comum_corpo),
                            len(comum_total),
                            -k,
                        )
                        if melhor_score is None or score > melhor_score:
                            melhor_score = score
                            idx_alvo = k

            if idx_alvo is None:
                consolidadas.append(s)
                # Mantém metadados da seção-base (evita propagação transitiva para temas não-relacionados).
                meta_norm.append((
                    t_nov,
                    c_nov,
                    pares_nov,
                    pares_curtos_nov,
                    obras_nov,
                    ents_tit_nov,
                    ents_nov,
                    texto_nov_norm,
                    _limpar_nome_obra(tit),
                    tit,
                ))
                continue

            alvo = consolidadas[idx_alvo]
            conteudo_alvo, rabo_alvo = _separar_rabo(alvo["linhas"])
            nums_alvo = set(_numeros("\n".join(conteudo_alvo[1:])))
            vistos_alvo = [
                (_norm_paragrafo(b), _tokens_paragrafo(_norm_paragrafo(b)))
                for b in re.split(r"\n{2,}", "\n".join(conteudo_alvo[1:]))
                if len(_norm_paragrafo(b)) >= 55 or _eh_rodape_seo_curto(_norm_paragrafo(b))
                ]
            vistos_ents = _entidades_paragrafo("\n".join(conteudo_alvo[1:]))
            bullets_alvo_norm = {
                _norm_paragrafo(re.sub(r"^\s*[-*•]\s+", "", l))
                for l in conteudo_alvo[1:]
                if re.match(r"^\s*[-*•]\s+", l)
            }
            h3_existentes_alvo = {
                _norm_titulo_chave(l[4:]) for l in conteudo_alvo[1:] if l.startswith("### ")
            }

            intro_nov, subs_nov = _dividir_blocos_com_h3(corpo_nov_txt)
            extra_linhas = []
            blocos_intro = _filtrar_blocos_redundantes_para_anexacao(
                intro_nov, vistos_alvo, bullets_alvo_norm, vistos_ents, nums_alvo=nums_alvo
            )
            if blocos_intro:
                extra_linhas.extend([f"### {tit}", ""] + "\n\n".join(blocos_intro).split("\n"))
            for sub in subs_nov:
                sub_tit_norm = _norm_titulo_chave(sub["titulo"])
                blocos_sub = _filtrar_blocos_redundantes_para_anexacao(
                    "\n".join(sub["linhas"]), vistos_alvo, bullets_alvo_norm, vistos_ents, nums_alvo=nums_alvo
                )
                if not blocos_sub or sub_tit_norm in h3_existentes_alvo:
                    continue
                if extra_linhas:
                    extra_linhas.append("")
                extra_linhas.extend([f"### {sub['titulo']}", ""] + "\n\n".join(blocos_sub).split("\n"))

            if extra_linhas:
                alvo["linhas"] = conteudo_alvo + [""] + extra_linhas + (rabo_nov or rabo_alvo)
            elif rabo_nov and not rabo_alvo:
                alvo["linhas"] = conteudo_alvo + rabo_nov
            info["secoes_concatenadas"].append(f"{tit} → {alvo['titulo']}")

        # Passada final dentro de cada seção ## para eliminar eventuais subseções ### parafraseadas repetidas.
        for idx_c, sec_c in enumerate(consolidadas):
            sec_dedup, dups_c, nums_tit_dup = _deduplicar_subsecoes_internas(sec_c)
            if dups_c:
                consolidadas[idx_c] = sec_dedup
                nums_titulos_dup_descartados.update(nums_tit_dup)
                info.setdefault("subsecoes_deduplicadas", []).extend(dups_c)

        reconstruido = "\n\n".join(
            re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
            for s in consolidadas
            if any(l.strip() for l in s["linhas"])
        )
        reconstruido = re.sub(r"\n{3,}", "\n\n", reconstruido).strip()

        nums_esperados = nums_antes - nums_titulos_dup_descartados
        if nums_esperados - set(_numeros(reconstruido)):
            logger.warning("[yellow]⚠ Consolidação abortada para preservar 100% dos números originais.[/yellow]")
            return texto, {"secoes_concatenadas": [], "bullets_absorvidos": []}
        return limpar_sinopses_repetidas_subsecoes(reconstruido), info
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Erro ao consolidar seções do mesmo assunto ({escape(str(exc))}); mantendo texto original.[/yellow]")
        return texto, {"secoes_concatenadas": [], "bullets_absorvidos": []}


def consolidar_secoes_mesmo_assunto(texto, titulos_protegidos=None):
    """Versão simplificada de `consolidar_secoes_mesmo_assunto_detalhado`: retorna apenas o Markdown."""
    novo, _ = consolidar_secoes_mesmo_assunto_detalhado(texto, titulos_protegidos=titulos_protegidos)
    return novo


_RE_SECAO_CONTAINER_NAO_REALINHAR = re.compile(
    r"^(?:resultados|agenda|fechamento\s+de\s+mercado|panorama\s+de\s+mercado|markets|"
    r"giro\b|tour\s+de\s+(?:manchetes|headlines)|tiros\s+r[áa]pidos|mundo\s+afora|brasil\s+adentro|"
    r"global\s+and\s+national\s+updates|one\s+big\s+number|quick\s+(?:picks?|takes?)|"
    r"para\s+voc[êe]\s+n[aã]o\s+ficar\s+por\s+fora|curiosidade\s+do\s+dia|hoje\s+eu\s+aprendi|"
    r"pensei\s+no\s+chuveiro|(?:principais\s+)?lan[çc]amentos|estreias\b|tudo\s+o\s+que\s+chega|"
    r"big\s+picture|extras?\b|need\s+to\s+know|radar\b|ia\s+por\s+a[íi]|"
    r"indicados\s+ao\b|universo\s+(?:marvel|dc)|playstation\b|xbox\b|nintendo\b)",
    re.I,
)
_STOPWORDS_ANCORA_REALINHAR = {
    _sem_acento_consolidacao(w)
    for w in (
        list(_STOPWORDS_ENTIDADE_SEO)
        + list(_STOPWORDS_TOPICO)
        + list(_ROTULOS_NAO_PERSONAGEM)
        + [
            "a", "o", "as", "os", "e", "de", "da", "do", "das", "dos", "em", "na", "no", "nas", "nos",
            "um", "uma", "por", "para", "com", "sem", "mais", "apos", "entre", "contra", "sobre",
            "filme", "filmes", "serie", "series", "parte", "novo", "nova", "novos", "novas", "jogo",
            "jogos", "games", "way", "sword", "the", "and", "for", "of", "oficial", "trailer", "teaser",
            "versao", "primeira", "primeiro", "segunda", "terceira", "temporada", "producao",
            "orcamento", "atualizacao", "detalhes", "bastidores", "rumores", "trilha", "sonora", "tema",
            "principal", "papel", "vilao", "marca", "unidades", "vendidas", "correcoes", "missoes",
            "graficos", "participacoes", "especiais", "lancamento", "estreia", "cinemas", "brasileiros",
            "mockbuster", "pega", "carona", "reboot", "homenagem", "indicados", "awards", "anunciados",
            "marvel", "studios", "netflix", "disney", "amazon", "prime", "warner", "paramount",
            "sony", "hbo", "universal", "fox", "apple", "dreamworks", "blizzard", "skydance",
            "durante", "embora", "apesar", "enquanto", "atualmente", "recentemente", "diferente",
            "segundo", "conforme", "ontem", "hoje", "amanha", "agora", "entao", "tambem",
            "during", "although", "despite", "while", "currently", "recently", "different",
            "concerns", "concern", "security", "global", "national", "update", "updates",
            "report", "reports", "issues", "issue", "crisis", "news", "market", "markets",
            "policy", "plan", "plans", "deal", "deals", "talks", "risk", "risks",
            "warning", "warnings", "preocupacoes", "preocupacao", "seguranca", "crise",
            "risco", "riscos", "alerta", "alertas", "mundial", "nacional", "economia",
        ]
    )
}
_RE_FRANQUIA_CURTA_REALINHAR = re.compile(
    r"\b(gta(?:\s+vi|\s+5|\s+6)?|a24|007|x-?men|f1|nba|nfl|ufc|ps5|xbox|mcu|g20|g7|brics|otan|nato|onu|fmi|omc)\b",
    re.I,
)
_RE_SUBSECAO_MOCKBUSTER = re.compile(r"\b(?:mockbuster|par[oó]dia)\b", re.I)


def _ancoras_titulo_realinhar(titulo):
    """Extrai âncoras de obra/franquia de um cabeçalho `##` ignorando termos genéricos."""
    if not titulo:
        return set()
    norm = _sem_acento_consolidacao(titulo)
    ancs = set()
    for m_hif in re.finditer(r"\b[a-z0-9]+(?:-[a-z0-9]+)+\b", norm):
        termo = m_hif.group(0)
        if len(termo) >= 4:
            ancs.add(termo)
            sem_h = termo.replace("-", "")
            if len(sem_h) >= 4:
                ancs.add(sem_h)
    for m_fr in _RE_FRANQUIA_CURTA_REALINHAR.finditer(norm):
        fr = re.sub(r"\s+", " ", m_fr.group(1).strip())
        if fr:
            ancs.add(fr)
            if fr.startswith("gta "):
                ancs.add("gta")
                ancs.add("grand theft auto")
            if "-" in fr:
                ancs.add(fr.replace("-", ""))
    if ":" in norm:
        for parte in norm.split(":"):
            p_limpo = re.sub(r"[^a-z0-9\s-]", " ", parte).strip()
            pals = [w for w in p_limpo.split() if len(w) >= 4 and w not in _STOPWORDS_ANCORA_REALINHAR and not w.isdigit()]
            if len(pals) >= 2:
                ancs.add(" ".join(pals[:4]))
    for tok in re.findall(r"[a-z0-9]+", norm):
        if len(tok) < 4 or tok.isdigit() or tok in _STOPWORDS_ANCORA_REALINHAR:
            continue
        ancs.add(tok)
    # Se 'doutor destino' / outra expressão multi-palavra existe e 'destino' sozinho é ambíguo no subtítulo composto:
    if "doutor destino" in ancs:
        ancs.discard("destino")
    return ancs


def _extrair_entidades_intro_realinhar(intro_txt):
    """Extrai entidades exclusivas (em itálico ou nomes próprios) da introdução de uma seção `##`."""
    if not intro_txt or not intro_txt.strip():
        return set()
    ents = set()
    for m_it in re.finditer(r"(?<!\*)\*([^*\n]{2,60})\*(?!\*)|(?<!_)_([^_\n]{2,60})_(?!_)", intro_txt):
        bruto = _sem_acento_consolidacao(m_it.group(1) or m_it.group(2) or "").strip()
        pals = [w for w in re.findall(r"[a-z0-9]+", bruto) if len(w) >= 4 and w not in _STOPWORDS_ANCORA_REALINHAR and not w.isdigit()]
        if pals:
            if len(pals) >= 2:
                ents.add(" ".join(pals[:4]))
            else:
                ents.add(pals[0])
    # Frases capitalizadas multi-palavra (ex.: 'Robert Downey', 'Victor Von Doom', 'Rockstar Games', 'Take-Two')
    for m_np in re.finditer(
        r"\b([A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõçA-Z0-9-]+"
        r"(?:\s+(?:de|da|do|dos|das|von|e|of|the|[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõçA-Z0-9-]+)){1,3})\b",
        intro_txt,
    ):
        frase = m_np.group(1).strip()
        partes = [
            _sem_acento_consolidacao(p).strip(".,;:!?")
            for p in frase.split()
            ]
        while partes and partes[0] in _STOPWORDS_ANCORA_REALINHAR:
            partes.pop(0)
        pals_fortes = [p for p in partes if len(p) >= 3 and p not in _STOPWORDS_ANCORA_REALINHAR and not p.isdigit()]
        if len(pals_fortes) >= 2:
            ents.add(" ".join(pals_fortes[:3]))
        elif len(pals_fortes) == 1 and len(pals_fortes[0]) >= 5:
            ents.add(pals_fortes[0])
    # Nomes próprios simples não-iniciais de frase (ex.: 'Krakoa', 'Musashi', 'Capcom', 'Rockstar', 'Vampira')
    for m_sp in re.finditer(r"(?<!^)(?<![.!?]\s)\b([A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]{4,})\b", intro_txt, re.M):
        tok = _sem_acento_consolidacao(m_sp.group(1))
        if tok not in _STOPWORDS_ANCORA_REALINHAR:
            ents.add(tok)
    for m_fc in _RE_FRANQUIA_CURTA_REALINHAR.finditer(_sem_acento_consolidacao(intro_txt)):
        fr_i = re.sub(r"\s+", " ", m_fc.group(1).strip())
        if fr_i:
            ents.add(fr_i)
    return ents


def _contem_termo_ancora(txt_norm, termos):
    for t in termos:
        if not t:
            continue
        if re.search(rf"\b{re.escape(t)}\b", txt_norm):
            return True
    return False


def _dividir_intro_e_subsecoes(linhas):
    """Divide uma seção `##` em `(intro_linhas, [{"titulo": ..., "linhas": [...]}])`."""
    intro = []
    subs = []
    for l in linhas:
        if l.startswith("### "):
            subs.append({"titulo": l[4:].strip(), "linhas": [l]})
        elif subs:
            subs[-1]["linhas"].append(l)
        else:
            intro.append(l)
    return intro, subs


_RE_SUBSECAO_SECAO_INDEPENDENTE = re.compile(
    r"^(?:entertainment\s+highlights|cultural\s+highlights|culture\s+highlights|"
    r"global\s+briefs|news\s+briefs|world\s+briefs|canada\s+briefs|national\s+briefs|"
    r"trivia\b|fake\s+headline\s+detector|drop\s+the\s+pin|quiz\b|curiosidades?\b|"
    r"destaques\s+de\s+entretenimento|destaques\s+culturais)\b",
    re.I,
)
_RE_SUBSECAO_ANALITICA = re.compile(
    r"^(?:by\s+the\s+numbers|why\s+it\s+matters|what\s+happened|what\s+they.?re\s+saying|"
    r"global\s+context|market\s+context|economic\s+context|key\s+takeaways?|the\s+bottom\s+line|"
    r"how\s+it\s+works|what.?s\s+next|background|timeline|"
    r"diverg[êe]ncias?\b|regras\s+e\s+exce[çc][õo]es|exce[çc][õo]es\b|"
    r"o\s+impacto\b|impacto\b|contexto\b|entenda\b|por\s+que\s+importa|"
    r"o\s+que\s+aconteceu|o\s+que\s+dizem|pr[óo]ximos\s+passos|rea[çc][õo]es\b|"
    r"n[úu]meros\s+do\s+caso|detalhes\b|resumo\b|an[áa]lise\b|desafios\b|"
    r"trilha\s+sonora\b|or[çc]amento\s+e\s+produ[çc][ãa]o|participa[çc][õo]es\s+especiais|"
    r"atualiza[çc][ãa]o\s+com\s+corre[çc][õo]es|roteiro\s+do\s+reboot|primeiro\s+trailer)",
    re.I,
)
# Paises e termos politicos amplos que nao devem prender subsecoes de pautas independentes ao pai.
_STOPWORDS_GEO_POL_REALINHAR = {
    "canada", "canadian", "canadense", "ottawa", "brasil", "brazil", "brasilia", "brasileira", "brasileiro",
    "estados", "unidos", "united", "states", "eua", "washington", "america", "american", "americano",
    "americana", "china", "beijing", "pequim", "india", "alemanha", "germany", "espanha", "spain", "europa",
    "europe", "london", "londres", "mundo", "world", "global", "nacional", "national", "governo", "government",
    "federal", "publica", "publico", "public", "proposta", "criacao", "pais", "country",
    "economico", "economica", "economic", "comercial", "comerciais", "trade", "mercado",
    "market", "empresa", "empresas", "company", "ceos", "ceo",
}


def _eh_subsecao_analitica(titulo_h3):
    bruto = (titulo_h3 or "").strip()
    if not bruto:
        return False
    pals = bruto.split()
    # Títulos longos (>=4 palavras) com sujeito próprio explícito após preposição
    # (ex.: 'Analysis of the Canadian Stock Market Performance', 'Desdobramentos envolvendo ... Hugo Motta')
    # são pautas autônomas e não subtítulos analíticos genéricos do pai.
    if len(pals) >= 4:
        m_prep = re.search(
            r"\b(?:of(?:\s+the)?|about|on|for|sobre|envolvendo|envolve|d[oa]s?|n[oa]s?)\s+(.+)$",
            bruto,
            re.I,
        )
        if m_prep:
            cauda = m_prep.group(1)
            caps_cauda = [
                _sem_acento_consolidacao(w).lower()
                for w in re.findall(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÀ-ÿ0-9-]{2,}\b", cauda)
                if _sem_acento_consolidacao(w).lower() not in {
                    "the", "and", "for", "with", "from", "case", "caso", "issue",
                    "context", "contexto", "details", "detalhes", "impact", "impacto",
                }
            ]
            if len(caps_cauda) >= 2:
                return False
    if _RE_SUBSECAO_ANALITICA.search(bruto):
        return True
    try:
        norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(bruto).lower()).strip()
        continuidade = getattr(config, "CONSOLIDACAO_SUBTITULOS_CONTINUIDADE_NAO_PROMOVER", None) or ()
        for pat_c in continuidade:
            c_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(str(pat_c or "")).lower()).strip()
            if c_norm and (norm == c_norm or norm.startswith(c_norm + " ")):
                return True
        extras = getattr(config, "CONSOLIDACAO_SUBSECOES_ANALITICAS_EXTRAS", None) or (
            "os melhores desempenhos", "melhores desempenhos",
        )
        for pat in extras:
            p_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(str(pat or "")).lower()).strip()
            if p_norm and (norm == p_norm or norm.startswith(p_norm + " ")):
                return True
    except Exception:
        pass
    return False


def _subsecao_possui_sujeito_independente(tit_h3, corpo_h3):
    """Identifica se uma `###` nao-analitica possui entidade propria/tema autonomo suficiente para virar `##`."""
    tit = (tit_h3 or "").strip()
    if not tit or _eh_subsecao_analitica(tit):
        return False
    # Titulos descritivos com entidades proprias no proprio cabecalho (ex.: 'Passing of Paul Martin', 'OpenAI Financial Performance', 'Canada and India Trade Relations').
    pals_cap_tit = re.findall(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÀ-ÿ0-9-]{2,}\b", tit)
    significativas_tit = [
        _sem_acento_consolidacao(p)
        for p in pals_cap_tit
        if _sem_acento_consolidacao(p) not in _STOPWORDS_ANCORA_REALINHAR
        and _sem_acento_consolidacao(p) not in {"the", "and", "for", "with", "from", "para", "sobre"}
    ]
    if len(significativas_tit) >= 2:
        return True
    ents_corpo = _extrair_entidades_intro_realinhar(corpo_h3 or "")
    ents_fortes = {
        e for e in ents_corpo
        if not all(p in _STOPWORDS_GEO_POL_REALINHAR for p in e.split())
    }
    return len(ents_fortes) >= 1 and len(tit.split()) >= 2


def _subsecao_eh_pauta_avulsa(tit_h3, corpo_h3, best_q_tit_ancs, pai_tit_ancs):
    """Detecta `###` que representa obra/seção autônoma distinta (ex.: Entertainment Highlights, Trivia, Mockbuster)."""
    if _RE_SUBSECAO_SECAO_INDEPENDENTE.search((tit_h3 or "").strip()):
        return True
    if _RE_SUBSECAO_MOCKBUSTER.search(tit_h3 or ""):
        return True
    tit_toks = {
        w
        for w in re.findall(r"[a-z0-9]+", _sem_acento_consolidacao(tit_h3))
        if len(w) >= 4 and w not in _STOPWORDS_ANCORA_REALINHAR and not w.isdigit()
    }
    if not tit_toks:
        return False
    bloqueio_ancs = set(pai_tit_ancs or ()) | set(best_q_tit_ancs or ())
    for m_it in re.finditer(r"(?<!\*)\*([^*\n]{3,60})\*(?!\*)|(?<!_)_([^_\n]{3,60})_(?!_)", corpo_h3 or ""):
        obra = _sem_acento_consolidacao(m_it.group(1) or m_it.group(2) or "")
        obra_toks = {
            w
            for w in re.findall(r"[a-z0-9]+", obra)
            if len(w) >= 4 and w not in _STOPWORDS_ANCORA_REALINHAR and not w.isdigit()
        }
        if obra_toks and len(obra_toks & tit_toks) >= min(2, len(obra_toks)):
            if not (obra_toks & bloqueio_ancs):
                return True
    return False


def realinhar_subsecoes_desalinhadas_detalhado(texto):
    """Redireciona ou promove subseções `###` anexadas por erro a `##` de outra obra/assunto.

    Analisa apenas títulos `##` e introduções limpas (sem os `###` filhos) para impedir que uma
    subseção contaminada mascare o tema do pai. Preserva 100% dos números originais (fail-open).
    """
    info = {"redirecionadas": [], "promovidas": []}
    if not texto or not texto.strip() or "### " not in texto:
        return texto, info

    try:
        secoes_raw = _dividir_h2(texto)
        registros = []
        for s in secoes_raw:
            tit = s.get("titulo")
            intro, subs = _dividir_intro_e_subsecoes(s["linhas"])
            eh_container = (not tit) or bool(_RE_SECAO_CONTAINER_NAO_REALINHAR.match(tit))
            tit_ancs = set() if eh_container else {
                a for a in _ancoras_titulo_realinhar(tit) if a not in _STOPWORDS_GEO_POL_REALINHAR
            }
            intro_base = "\n".join(intro[1:]) if intro else ""
            if not intro_base.strip() and subs and tit_ancs:
                primeiro_txt = _sem_acento_consolidacao("\n".join(subs[0]["linhas"]))
                if _contem_termo_ancora(primeiro_txt, tit_ancs):
                    intro_base = "\n".join(subs[0]["linhas"])
            intro_ents_brutas = set() if eh_container else _extrair_entidades_intro_realinhar(intro_base)
            intro_ents = {
                e for e in intro_ents_brutas
                if not all(tok in _STOPWORDS_GEO_POL_REALINHAR for tok in e.split())
            }
            registros.append({
                "titulo": tit,
                "eh_container": eh_container,
                "intro": list(intro),
                "subs": list(subs),
                "tit_ancs": tit_ancs,
                "intro_ents": intro_ents,
                "sub_ents_validas": set(),
                "extras": [],
            })

        todas_tit_ancs = set()
        for r in registros:
            if not r["eh_container"]:
                todas_tit_ancs.update(r["tit_ancs"])

        # Coleta entidades de subsecoes ja ancoradas ao proprio pai para ajudar a atrair subsecoes irmas coladas no ## errado.
        for r in registros:
            if r["eh_container"] or not r["subs"]:
                continue
            for sub in r["subs"]:
                stxt = "\n".join(sub["linhas"])
                snorm = _sem_acento_consolidacao(stxt)
                if (r["tit_ancs"] and _contem_termo_ancora(snorm, r["tit_ancs"])) or (
                    r["intro_ents"] and _contem_termo_ancora(snorm, r["intro_ents"])
                ):
                    sub_ancs = _ancoras_titulo_realinhar(sub["titulo"]) | _extrair_entidades_intro_realinhar(stxt)
                    r["sub_ents_validas"].update(
                        e for e in sub_ancs
                        if e not in _STOPWORDS_GEO_POL_REALINHAR and not all(tok in _STOPWORDS_GEO_POL_REALINHAR for tok in e.split())
                    )

        promovidas_apos = {}
        houve_mudanca = False

        for idx_p, reg_p in enumerate(registros):
            if reg_p["eh_container"] or not reg_p["subs"]:
                continue
            mantidas = []
            ultimo_destino = None
            outras_tit_ancs = todas_tit_ancs - reg_p["tit_ancs"]
            ents_pai_seguras = {e for e in reg_p["intro_ents"] if e not in outras_tit_ancs}

            for sub in reg_p["subs"]:
                sub_txt = "\n".join(sub["linhas"])
                sub_norm = _sem_acento_consolidacao(sub_txt)
                score_pai = 0
                if reg_p["tit_ancs"] and _contem_termo_ancora(sub_norm, reg_p["tit_ancs"]):
                    score_pai += 3
                if ents_pai_seguras and _contem_termo_ancora(sub_norm, ents_pai_seguras):
                    score_pai += 2
                if _eh_subsecao_analitica(sub["titulo"]) and score_pai >= 0:
                    # Subsecao analitica legitima (ex.: 'Divergencias...', 'Why it matters') so e movida se apontar explicitamente outro ##.
                    pass

                if score_pai >= 2:
                    mantidas.append(sub)
                    ultimo_destino = None
                    continue

                melhor_q = None
                melhor_score = 0
                for idx_q, reg_q in enumerate(registros):
                    if idx_q == idx_p or reg_q["eh_container"]:
                        continue
                    score_q = 0
                    for anc in reg_q["tit_ancs"]:
                        if re.search(rf"\b{re.escape(anc)}\b", sub_norm):
                            score_q += 4
                    ents_q_excl = (reg_q["intro_ents"] | reg_q["sub_ents_validas"]) - reg_p["intro_ents"]
                    for ent in ents_q_excl:
                        if re.search(rf"\b{re.escape(ent)}\b", sub_norm):
                            score_q += 2
                    if score_q > melhor_score:
                        melhor_score = score_q
                        melhor_q = reg_q

                best_ancs = melhor_q["tit_ancs"] if melhor_q else set()
                if _subsecao_eh_pauta_avulsa(sub["titulo"], sub_txt, best_ancs, reg_p["tit_ancs"]):
                    novas_linhas = [f"## {sub['titulo']}"] + sub["linhas"][1:]
                    promovidas_apos.setdefault(idx_p, []).append(novas_linhas)
                    info["promovidas"].append(f"{sub['titulo']} (ex-{reg_p['titulo']})")
                    ultimo_destino = None
                    houve_mudanca = True
                elif melhor_q is not None and melhor_score >= 4:
                    melhor_q["extras"].append(sub)
                    info["redirecionadas"].append(f"{sub['titulo']} ({reg_p['titulo']} → {melhor_q['titulo']})")
                    ultimo_destino = melhor_q
                    houve_mudanca = True
                elif ultimo_destino is not None:
                    ultimo_destino["extras"].append(sub)
                    info["redirecionadas"].append(f"{sub['titulo']} ({reg_p['titulo']} → {ultimo_destino['titulo']})")
                    houve_mudanca = True
                elif score_pai == 0 and _subsecao_possui_sujeito_independente(sub["titulo"], sub_txt):
                    novas_linhas = [f"## {sub['titulo']}"] + sub["linhas"][1:]
                    promovidas_apos.setdefault(idx_p, []).append(novas_linhas)
                    info["promovidas"].append(f"{sub['titulo']} (ex-{reg_p['titulo']})")
                    ultimo_destino = None
                    houve_mudanca = True
                else:
                    mantidas.append(sub)

            reg_p["subs"] = mantidas

        if not houve_mudanca:
            return texto, info

        blocos_out = []
        for idx_r, reg in enumerate(registros):
            linhas_r = list(reg["intro"])
            for s in reg["subs"] + reg["extras"]:
                if linhas_r and linhas_r[-1].strip():
                    linhas_r.append("")
                linhas_r.extend(s["linhas"])
            bloco = re.sub(r"\n{3,}", "\n\n", "\n".join(linhas_r).strip())
            if bloco:
                blocos_out.append(bloco)
            for p_linhas in promovidas_apos.get(idx_r, []):
                bloco_p = re.sub(r"\n{3,}", "\n\n", "\n".join(p_linhas).strip())
                if bloco_p:
                    blocos_out.append(bloco_p)

        reconstruido = "\n\n".join(blocos_out).strip()
        if set(_numeros(texto)) - set(_numeros(reconstruido)):
            logger.warning("[yellow]⚠ Realinhamento de subseções abortado para preservar 100% dos números originais.[/yellow]")
            return texto, {"redirecionadas": [], "promovidas": []}
        return reconstruido, info
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Erro no realinhamento de subseções ({escape(str(exc))}); mantendo texto original.[/yellow]")
        return texto, {"redirecionadas": [], "promovidas": []}


def _mesclar_bullets_sem_duplicar(linhas_base, linhas_novas):
    """Anexa `linhas_novas` a `linhas_base` pulando bullets já cobertos por outro bullet em `linhas_base`."""
    bullets_base = []
    for l in linhas_base[1:]:
        if re.match(r"^\s*[-*•]\s+", l):
            nb = _norm_paragrafo(re.sub(r"^\s*[-*•]\s+", "", l))
            bullets_base.append((nb, _tokens_paragrafo(nb), set(_numeros(l))))

    filtradas = []
    for l in linhas_novas:
        if re.match(r"^\s*[-*•]\s+", l):
            nb = _norm_paragrafo(re.sub(r"^\s*[-*•]\s+", "", l))
            tb = _tokens_paragrafo(nb)
            nums_l = set(_numeros(l))
            dup = False
            for vb, vt, vnums in bullets_base:
                if nb == vb:
                    dup = True
                    break
                if nums_l and (nums_l - vnums):
                    continue
                comum = tb & vt
                if len(comum) >= 3 and len(comum) / max(1, min(len(tb), len(vt))) >= 0.45:
                    dup = True
                    break
            if dup:
                continue
            bullets_base.append((nb, tb, nums_l))
        filtradas.append(l)
    return filtradas


def _bloco_eh_quadro_visual(titulo, corpo):
    """Identifica jogos/desafios puramente visuais dependentes de imagem sem confundir notícias sobre IA."""
    tit_limpo = re.sub(r"[*_`?!.:]+", " ", (titulo or "")).strip()
    tit_limpo = re.sub(r"\s+", " ", tit_limpo)
    if _RE_QUADRO_VISUAL_TITULO.match(tit_limpo):
        return True
    corpo_str = (corpo or "").strip()
    if len(corpo_str) < 1100 and _RE_QUADRO_VISUAL_CORPO.search(corpo_str):
        # Garante que não descarte notícia jornalística longa caso apareça expressão parecida por acaso.
        eh_noticia_modelo = bool(
            re.search(
                r"\b(?:lan[çc]a(?:mento|r)?|anunci(?:a|ou)|pesquisa|estudo|universidade|benchmark|faturamento|bilh[õo]es|milh[õo]es)\b",
                corpo_str,
                re.I,
            )
            and not re.search(r"clique\s+na\s+(?:imagem|foto)|click\s+(?:on\s+)?the\s+(?:image|photo)", corpo_str, re.I)
        )
        if not eh_noticia_modelo:
            return True
    return False


def remover_quadros_visuais_newsletter(texto):
    """Remove seções `##` e subseções `###` que sejam desafios puramente visuais (impróprios para podcast)."""
    if not texto or not texto.strip():
        return texto

    partes_h2 = re.split(r"(?m)^(?=##\s+)", texto.strip())
    blocos_saida = []
    for bloco in partes_h2:
        bloco_limpo = bloco.strip()
        if not bloco_limpo:
            continue
        if not bloco_limpo.startswith("## "):
            linhas_pre = [l for l in bloco_limpo.splitlines() if not _RE_LINHA_CTA_VISUAL.match(l)]
            if linhas_pre:
                blocos_saida.append("\n".join(linhas_pre).strip())
            continue

        linhas_b = bloco_limpo.splitlines()
        tit_h2 = linhas_b[0][3:].strip()
        corpo_b = "\n".join(linhas_b[1:]).strip()
        if _bloco_eh_quadro_visual(tit_h2, corpo_b):
            continue

        # Também filtra subseções ### puramente visuais aninhadas dentro de uma seção maior
        partes_h3 = re.split(r"(?m)^(?=###\s+)", corpo_b) if corpo_b else []
        sub_mantidas = []
        for sub in partes_h3:
            sub_str = sub.strip()
            if not sub_str:
                continue
            if sub_str.startswith("### "):
                linhas_s = sub_str.splitlines()
                tit_h3 = linhas_s[0][4:].strip()
                corpo_s = "\n".join(linhas_s[1:]).strip()
                if _bloco_eh_quadro_visual(tit_h3, corpo_s):
                    continue
                linhas_s_filtradas = [l for l in linhas_s if not _RE_LINHA_CTA_VISUAL.match(l)]
                sub_mantidas.append("\n".join(linhas_s_filtradas).strip())
            else:
                linhas_s_filtradas = [l for l in sub_str.splitlines() if not _RE_LINHA_CTA_VISUAL.match(l)]
                txt_sub = "\n".join(linhas_s_filtradas).strip()
                if txt_sub:
                    sub_mantidas.append(txt_sub)

        if partes_h3 and not sub_mantidas:
            continue
        novo_corpo = "\n\n".join(sub_mantidas).strip()
        if novo_corpo:
            blocos_saida.append(f"## {tit_h2}\n\n{novo_corpo}")
        elif corpo_b == "":
            blocos_saida.append(f"## {tit_h2}")

    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(blocos_saida)).strip()


def _titulo_eh_enquete_configurada(titulo_raw):
    """Verifica padrões configuráveis de cabeçalho de enquete/votação em `config.json`."""
    tit = re.sub(r"[*_`]+", "", (titulo_raw or "").strip()).strip()
    if not tit:
        return False
    padroes = _compilar_padroes_config(getattr(config, "CONSOLIDACAO_PADROES_TITULO_ENQUETE", None))
    return any(rx.match(tit) for rx in padroes)


_INSTITUTOS_PESQUISA_PADRAO = (
    "Datafolha", "Quaest", "Ipec", "IBGE", "AtlasIntel", "Pew",
    "Pew Research", "Reuters", "Counterpoint", "Gallup", "YouGov", "Ipsos", "FGV",
)


def _texto_cita_instituto_pesquisa_real(texto):
    """Verifica se o bloco menciona instituto jornalístico real configurável."""
    if _RE_PESQUISA_JORNALISTICA_REAL.search(texto or ""):
        return True
    insts = getattr(config, "CONSOLIDACAO_INSTITUTOS_PESQUISA_REAIS", None) or _INSTITUTOS_PESQUISA_PADRAO
    norm_txt = _sem_acento_consolidacao(texto or "").lower()
    for inst in insts:
        inst_norm = re.sub(r"\s+", " ", _sem_acento_consolidacao(str(inst)).lower()).strip()
        if inst_norm and re.search(rf"\b{re.escape(inst_norm)}\b", norm_txt):
            return True
    return False


def _bloco_eh_audiencia_newsletter(titulo, corpo):
    """Detecta enquetes internas (inclusive disfarçadas de `Pesquisa:`) sem atingir pesquisas de institutos reais."""
    tit_raw = (titulo or "").strip()
    tit_limpo = re.sub(r"[*_`?!.:]+", " ", tit_raw).strip()
    tit_limpo = re.sub(r"\s+", " ", tit_limpo)
    corpo_str = (corpo or "").strip()
    corpo_sem_md = re.sub(r"[*_`]+", "", corpo_str)
    texto_bloco = f"{tit_limpo}\n{corpo_sem_md}"
    if _texto_cita_instituto_pesquisa_real(texto_bloco):
        return False
    if _RE_AUDIENCIA_NEWSLETTER_TITULO.match(tit_limpo) or _titulo_eh_enquete_configurada(tit_raw):
        return True
    if not corpo_str:
        return False
    # Por quê: enquetes da newsletter às vezes vêm com prefixo 'Pesquisa: ...' sem instituto real no texto.
    tit_sem_md = re.sub(r"[*_`]+", "", tit_raw).strip()
    tit_norm_pref = _sem_acento_consolidacao(tit_sem_md).lower()
    prefs_suspeitos = tuple(
        _sem_acento_consolidacao(str(p)).lower().strip()
        for p in (getattr(config, "CONSOLIDACAO_PREFIXOS_TITULO_PESQUISA_SUSPEITA", None) or ("pesquisa:", "levantamento:", "sondagem:", "estudo:"))
        if str(p).strip()
    )
    if prefs_suspeitos and tit_norm_pref.startswith(prefs_suspeitos):
        corpo_norm = _sem_acento_consolidacao(corpo_sem_md).lower()
        termos_suspeitos = tuple(
            _sem_acento_consolidacao(str(t)).lower().strip()
            for t in (getattr(config, "CONSOLIDACAO_TERMOS_ENQUETE_CORPO_SUSPEITA", None) or ("enquete", "votacao", "poll", "leitores", "torcedores"))
            if str(t).strip()
        )
        tem_enquete_explicita = bool(re.search(r"\b(?:enquete|votacao|poll)\b", corpo_norm))
        tem_pct = bool(re.search(r"\b\d{1,3}(?:[.,]\d+)?\s*%", corpo_norm))
        tem_termo_aud = any(re.search(rf"\b{re.escape(tm)}\b", corpo_norm) for tm in termos_suspeitos)
        if tem_enquete_explicita or (tem_termo_aud and tem_pct):
            return True
    rx_enq = _regex_enquete_audiencia_combinada()
    if _RE_TITULO_PERGUNTA_INTERATIVA_AUDIENCIA.match(tit_raw) and (
        rx_enq.search(corpo_sem_md) or _RE_AUDIENCIA_NEWSLETTER_CORPO.search(corpo_sem_md)
    ):
        return True
    if tit_raw.endswith("?") and (
        rx_enq.search(corpo_sem_md)
        or (
            re.search(r"\b(?:ouvintes|leitores|audi[eê]ncia|torcedores|votantes)\b", corpo_sem_md, re.I)
            and re.search(r"\b\d{1,3}\s*%", corpo_sem_md)
        )
    ):
        return True
    if not rx_enq.search(corpo_sem_md) and not _RE_AUDIENCIA_NEWSLETTER_CORPO.search(corpo_sem_md):
        return False
    # Só descarta a seção inteira quando não sobra nenhum conteúdo jornalístico após filtrar enquetes,
    # evitando apagar notícias reais que carregam 1 frase de enquete no parágrafo final.
    restante = filtrar_paragrafos_enquete_audiencia(corpo_str)
    return not bool(restante)


def encontrar_secoes_enquete_vazadas(texto):
    """Lista títulos de seções `##`/`###` cuja substância é enquete/votação de audiência."""
    if not texto or not str(texto).strip():
        return []
    try:
        achados = []
        for s in _dividir_h2(str(texto)):
            tit = s.get("titulo") or ""
            if not tit:
                continue
            corpo_linhas = [ln for ln in (s.get("linhas") or [])[1:] if not ln.lstrip().startswith(">")]
            corpo = "\n".join(corpo_linhas).strip()
            if _bloco_eh_audiencia_newsletter(tit, corpo):
                achados.append(tit)
                continue
            _, subs = _dividir_blocos_com_h3(corpo)
            for sub in subs:
                tit_s = sub.get("titulo") or ""
                corpo_s = "\n".join(sub.get("linhas") or []).strip()
                if tit_s and _bloco_eh_audiencia_newsletter(tit_s, corpo_s):
                    achados.append(f"{tit} > {tit_s}")
        return achados
    except Exception:
        return []


def remover_secoes_enquete_audiencia(texto):
    """Remove integralmente seções `##` e `###` de enquetes de audiência registrando em log."""
    if not texto or not str(texto).strip():
        return texto
    try:
        limpo = remover_enquetes_e_feedback_newsletter(texto)
        if limpo != texto:
            logger.info("Saneamento: removida(s) seção(ões)/trecho(s) de enquete de audiência.")
        return limpo
    except Exception as exc:
        logger.warning(f"Erro ao remover seções de enquete (fail-open): {exc}")
        return texto


def filtrar_paragrafos_enquete_audiencia(texto):
    """Remove seções/parágrafos/frases isoladas de enquete interna sem apagar fatos jornalísticos do mesmo parágrafo."""
    if not texto or not str(texto).strip():
        return texto or ""
    rx_enq = _regex_enquete_audiencia_combinada()
    blocos = re.split(r"\n{2,}", str(texto).strip())
    mantidos = []
    prev_foi_enquete = False
    for bloco in blocos:
        b = bloco.strip()
        if not b:
            continue
        if b.startswith("#"):
            prev_foi_enquete = False
            mantidos.append(b)
            continue

        # Parágrafo de continuação de distribuição percentual logo após enquete da audiência.
        if (
            prev_foi_enquete
            and not _RE_PESQUISA_JORNALISTICA_REAL.search(b)
            and _RE_CONTINUACAO_PCT_ENQUETE.match(b)
        ):
            continue

        tem_padrao_enquete = bool(rx_enq.search(b))
        tem_padrao_corpo = bool(_RE_AUDIENCIA_NEWSLETTER_CORPO.search(b))
        if not tem_padrao_enquete and not tem_padrao_corpo:
            prev_foi_enquete = False
            mantidos.append(b)
            continue

        # Se todo o bloco tem uma pesquisa jornalística real e NENHUM padrão explícito de enquete interna, preserva.
        if _RE_PESQUISA_JORNALISTICA_REAL.search(b) and not tem_padrao_enquete:
            prev_foi_enquete = False
            mantidos.append(b)
            continue

        frases = _dividir_frases_paragrafo(b)
        if len(frases) <= 1:
            if not _RE_PESQUISA_JORNALISTICA_REAL.search(b):
                prev_foi_enquete = True
                continue
            prev_foi_enquete = False
            mantidos.append(b)
            continue

        # Filtra em nível de frase para salvar fatos jornalísticos no mesmo parágrafo da enquete.
        if tem_padrao_corpo and not tem_padrao_enquete and not _RE_PESQUISA_JORNALISTICA_REAL.search(b):
            prev_foi_enquete = True
            continue

        frases_mantidas = []
        removeu_frase = False
        removeu_anterior_no_paragrafo = False
        for fr in frases:
            eh_pesq_real = bool(_RE_PESQUISA_JORNALISTICA_REAL.search(fr))
            eh_enquete_fr = bool(rx_enq.search(fr)) and not eh_pesq_real
            eh_cont_fr = (
                removeu_anterior_no_paragrafo
                and not eh_pesq_real
                and bool(_RE_CONTINUACAO_PCT_ENQUETE.match(fr))
            )
            if eh_enquete_fr or eh_cont_fr:
                removeu_frase = True
                removeu_anterior_no_paragrafo = True
                continue
            removeu_anterior_no_paragrafo = False
            frases_mantidas.append(fr)

        if not frases_mantidas:
            prev_foi_enquete = True
            continue
        prev_foi_enquete = removeu_frase
        mantidos.append(" ".join(frases_mantidas))
    return "\n\n".join(mantidos).strip()


def _eh_linha_autopromocao_newsletter(linha):
    """Detecta bullets ou parágrafos de autopromoção da própria newsletter (ex.: '200,000 readers across our daily business newsletters')."""
    if not linha or not str(linha).strip():
        return False
    alvo = str(linha).strip()
    if alvo.startswith("#"):
        return False
    padroes = _compilar_padroes_config(getattr(config, "CONSOLIDACAO_PADROES_AUTOPROMOCAO_NEWSLETTER", None))
    return bool(padroes and any(rx.search(alvo) for rx in padroes))


def _filtrar_linhas_autopromocao_bloco(texto_bloco):
    if not texto_bloco:
        return texto_bloco
    mantidas = [ln for ln in str(texto_bloco).splitlines() if not _eh_linha_autopromocao_newsletter(ln)]
    return "\n".join(mantidas).strip()


_RE_SECAO_AUTOPROMOCAO_NEWSLETTER = re.compile(
    r"^(?:the\s+peak'?s\s+hot\s+or\s+not\b|"
    r"(?:the\s+peak'?s\s+)?year[-\s]end\s+news\s+quiz\b|"
    r"the\s+paper\b|"
    r"the\s+news\s+money\b|"
    r"recomenda[çc][ãa]o\s+t[ée]cnica\s+para\s+(?:a\s+)?manuten[çc][ãa]o\s+de\s+d[óo]lares\b|"
    r"guard(?:e|ar)\s+(?:os\s+|seus\s+)?d[óo]lares\b)",
    re.I,
)
_RE_ESTATISTICAS_CURIOSIDADES = re.compile(
    r"^(?:estat[íi]sticas\s+e\s+curiosidades|statistics\s+and\s+curiosities|curiosidades)\b",
    re.I,
)
_RE_REF_GRAFICO_AUSENTE = re.compile(
    r"\b(?:gr[áa]fico|imagem|tabela\s+abaixo|confira\s+no\s+gr[áa]fico|veja\s+na\s+imagem|"
    r"infogr[áa]fico|chart\s+below|see\s+(?:the\s+)?image|see\s+(?:the\s+)?chart)\b",
    re.I,
)


def _secao_estatisticas_oca_so_grafico(titulo, corpo):
    """Retorna True se `## Estatísticas e Curiosidades` não traz número concreto (só bullets vazios/ref. a gráfico)."""
    if not _RE_ESTATISTICAS_CURIOSIDADES.match((titulo or "").strip()):
        return False
    linhas_uteis = [
        ln.strip() for ln in str(corpo or "").splitlines()
        if ln.strip() and ln.strip() != "---" and not ln.strip().startswith((">", "#"))
    ]
    if not linhas_uteis:
        return True
    tem_num_concreto = False
    for ln in linhas_uteis:
        sem_ref = _RE_REF_GRAFICO_AUSENTE.sub(" ", ln)
        sem_ano = re.sub(r"\b(?:19|20)\d{2}\b", " ", sem_ref)
        if re.search(r"\d", sem_ano) and not _RE_REF_GRAFICO_AUSENTE.search(ln):
            tem_num_concreto = True
            break
    return not tem_num_concreto


def remover_enquetes_e_feedback_newsletter(texto):
    """Remove seções `##`/`###`, autopromoção de marca, estatísticas ocas (só gráfico) e enquetes/leitores."""
    if not texto or not texto.strip():
        return texto

    partes_h2 = re.split(r"(?m)^(?=##\s+)", texto.strip())
    blocos_saida = []
    for bloco in partes_h2:
        bloco_limpo = bloco.strip()
        if not bloco_limpo:
            continue
        if not bloco_limpo.startswith("## "):
            bloco_f = _filtrar_linhas_autopromocao_bloco(filtrar_paragrafos_enquete_audiencia(bloco_limpo))
            if bloco_f:
                blocos_saida.append(bloco_f)
            continue

        linhas_b = bloco_limpo.splitlines()
        tit_h2 = linhas_b[0][3:].strip()
        corpo_b = "\n".join(linhas_b[1:]).strip()
        if _RE_SECAO_AUTOPROMOCAO_NEWSLETTER.match(tit_h2):
            continue
        if _secao_estatisticas_oca_so_grafico(tit_h2, corpo_b):
            continue
        partes_h3 = re.split(r"(?m)^(?=###\s+)", corpo_b) if corpo_b else []
        intro_h2 = partes_h3[0].strip() if (partes_h3 and not partes_h3[0].strip().startswith("### ")) else ("" if partes_h3 else corpo_b)
        if _bloco_eh_audiencia_newsletter(tit_h2, intro_h2):
            continue

        sub_mantidas = []
        for sub in partes_h3:
            sub_str = sub.strip()
            if not sub_str:
                continue
            if sub_str.startswith("### "):
                linhas_s = sub_str.splitlines()
                tit_h3 = linhas_s[0][4:].strip()
                corpo_s = "\n".join(linhas_s[1:]).strip()
                if (
                    _bloco_eh_audiencia_newsletter(tit_h3, corpo_s)
                    or _RE_SECAO_AUTOPROMOCAO_NEWSLETTER.match(tit_h3)
                    or _secao_estatisticas_oca_so_grafico(tit_h3, corpo_s)
                ):
                    continue
                corpo_s_limpo = _filtrar_linhas_autopromocao_bloco(filtrar_paragrafos_enquete_audiencia(corpo_s))
                if not corpo_s_limpo:
                    continue
                sub_mantidas.append(f"### {tit_h3}\n\n{corpo_s_limpo}")
            else:
                intro_limpa = _filtrar_linhas_autopromocao_bloco(filtrar_paragrafos_enquete_audiencia(sub_str))
                if intro_limpa:
                    sub_mantidas.append(intro_limpa)

        if partes_h3 and not sub_mantidas:
            continue
        novo_corpo = "\n\n".join(sub_mantidas).strip()
        if novo_corpo:
            blocos_saida.append(f"## {tit_h2}\n\n{novo_corpo}")
        elif corpo_b == "":
            blocos_saida.append(f"## {tit_h2}")

    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(blocos_saida)).strip()


_RE_HORARIO_REDACAO_SOLTO = re.compile(
    r"(?:\(\s*(?:com\s+)?atualiza[çc][õo]es?\s+(?:d[ae]s?|at[ée](?:\s+[àa]s)?)\s+\d{1,2}[h:]\d{0,2}\s*\)|"
    r"\[\s*atualiza(?:do|ções?)[^\]]*\d{1,2}[h:]\d{0,2}[^\]]*\]|"
    r"\(\s*dados\s+(?:apurados\s+)?d[ae]s?\s+\d{1,2}[h:]\d{0,2}\s*\)|"
    r"\(\s*[úu]ltima\s+atualiza[çc][ãa]o\s*:?\s*[^)\n]{1,40}\)|"
    r"(?:,\s*|\s+)atualiza[çc][õo]es?\s+d[ae]s?\s+\d{1,2}[h:]\d{0,2}(?=[.,;)\s]|$))",
    re.I,
)
_RE_SECAO_GIRO_MANCHETES = re.compile(
    r"^(?:tour\s+de\s+manchetes|giro\s+(?:de\s+not[íi]cias|r[áa]pido|esportivo|pelo\s+mundo)|"
    r"notas\s+(?:curtas|r[áa]pidas)|rapidinhas|tiros\s+r[áa]pidos|quick\s+(?:picks|takes|hits)|highlights)\b",
    re.I,
)
_STOPWORDS_GIRO_MANCHETE = {
    "copa", "brasil", "liga", "nfl", "nba", "ufc", "f1", "nbb", "serie", "futebol",
    "clube", "time", "equipe", "selecao", "campeonato", "torneio", "titulo", "final",
    "assume", "atropelam", "vence", "vencem", "vitoria", "derrota", "empate", "diretoria",
    "mudancas", "novo", "nova", "novos", "novas", "sobre", "contra", "para", "apos", "entre",
    "conquista", "pentacampeonato", "temporada", "rodada", "mercado", "bola", "destaques",
}
_ACRONIMOS_GENERICOS_GIRO = {
    "ESPN", "FIFA", "UEFA", "IBGE", "ANATEL", "BNDES", "SELIC", "IPCA",
    "NASA", "BRICS", "OTAN", "NATO", "CNBC", "GLOBO",
}
_PALAVRAS_CAP_GENERICAS_GIRO = {
    "Brasil", "Estados", "Unidos", "Mundo", "Dia", "Ano", "Mes", "Hoje", "Ontem",
    "Amanha", "Liga", "Serie", "Final", "Jogo", "Jogos", "Novo", "Nova",
    "Novos", "Novas", "Sobre", "Contra", "Para", "Apos", "Entre", "Como", "Mais",
    "Com", "Sem", "Por", "The", "And", "For", "New", "All", "Top", "Pro",
    "Max", "Pop", "Via", "Giro", "Rapido", "Noticias", "Tour", "Manchetes",
}
# Instituições públicas amplas, países e cargos recorrentes não identificam sozinhos a mesma pauta.
_ENTIDADES_AMPLAS_GIRO = {
    "brasil", "canada", "canadian", "estados unidos", "eua", "usa", "china", "russia",
    "europa", "european", "policia", "federal", "policia federal", "supremo", "tribunal",
    "supremo tribunal", "tribunal federal", "supremo tribunal federal", "stf", "stj",
    "tse", "pgr", "agu", "governo", "government", "ministro", "ministra", "minister",
    "presidente", "president", "senado", "camara", "congresso", "justica", "uniao",
    "ai", "ia", "tecnologia", "economia", "politica", "security",
}


def _tokens_manchete_distintivos(titulo):
    pals = [
        p for p in _palavras_topico(titulo)
        if len(p) >= 4 and not p.isdigit() and p not in _STOPWORDS_GIRO_MANCHETE
    ]
    return set(pals)


def _identificadores_distintivos_manchete(texto):
    """Extrai códigos alfanuméricos (IIS2Bleed), siglas únicas (KOTOR) e frases próprias exatas."""
    ids = set()
    bruto = str(texto or "")
    for cod in re.findall(r"\b(?=[A-Za-z0-9-]*[A-Za-z])(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]{4,}\b", bruto):
        low = cod.lower()
        if re.search(r"[a-z]\d+[a-z]", low) or len(low) >= 6:
            ids.add(low)
    for sig in re.findall(r"\b[A-Z]{4,10}\b", bruto):
        if sig not in _ACRONIMOS_GENERICOS_GIRO:
            ids.add(sig.lower())
    for frase in re.findall(r"\b[A-ZÀ-Ý][a-zà-ÿ0-9]+(?:\s+[A-ZÀ-Ý][a-zà-ÿ0-9]+){1,2}\b", bruto):
        pals_f = frase.split()
        if any(p in _PALAVRAS_CAP_GENERICAS_GIRO for p in pals_f) and len(pals_f) == 2 and all(len(p) <= 4 for p in pals_f):
            continue
        ids.add(_sem_acento_consolidacao(frase))
    return ids


def _palavras_cap_manchete(texto):
    pals = set()
    for p in re.findall(r"\b[A-ZÀ-Ý][A-Za-zÀ-ÿ0-9]{2,}\b", str(texto or "")):
        if p in _PALAVRAS_CAP_GENERICAS_GIRO or p.upper() in _ACRONIMOS_GENERICOS_GIRO:
            continue
        norm = _sem_acento_consolidacao(p)
        if len(norm) >= 3:
            pals.add(norm)
    return pals


def _frases_evento_titulo(titulo):
    """Extrai bigramas/trigramas distintivos do título principal (ex.: 'copa feminina', 'copa feminina 2027')."""
    toks = [
        t for t in _palavras_topico(titulo)
        if len(t) >= 3 and t not in _STOPWORDS_TOPICO
    ]
    frases = []
    for tam in (2, 3):
        for i in range(len(toks) - tam + 1):
            pedaco = toks[i : i + tam]
            # Exige ao menos 1 token fora de _STOPWORDS_GIRO_MANCHETE (ou ano 202x) para evitar falso positivo genérico
            if any(
                (p not in _STOPWORDS_GIRO_MANCHETE) or re.fullmatch(r"20\d{2}", p)
                for p in pedaco
            ):
                frases.append(" ".join(pedaco))
    anos = {a for a in re.findall(r"\b20\d{2}\b", str(titulo or ""))}
    for t in toks:
        if t not in _STOPWORDS_GIRO_MANCHETE and not t.isdigit():
            for a in anos:
                frases.append(f"{t} {a}")
    return list(dict.fromkeys(frases))


def _entidades_recorrentes_corpo_secao(linhas_secao):
    """Extrai entidades específicas recorrentes (>=2 menções ou em ###) dentro do corpo de uma seção ##."""
    texto_corpo = "\n".join(linhas_secao or [])
    h3_txt = "\n".join(l[4:].strip() for l in (linhas_secao or []) if l.startswith("### "))
    cont = {}
    for fonte_txt, peso in ((texto_corpo, 1), (h3_txt, 2)):
        for ent in _entidades_especificas_texto(fonte_txt):
            if ent in _STOPWORDS_GIRO_MANCHETE or len(ent) < 4:
                continue
            cont[ent] = cont.get(ent, 0) + peso
    return {ent for ent, c in cont.items() if c >= 2}


def _sujeitos_independentes_giro(conjunto):
    """Filtra entidades amplas e colapsa sub-tokens contidos em n-gramas maiores."""
    ordenados = sorted(
        (
            s for s in (conjunto or ())
            if s and _sem_acento_consolidacao(s) not in _ENTIDADES_AMPLAS_GIRO
        ),
        key=len,
        reverse=True,
    )
    unicos = []
    for s in ordenados:
        s_norm = _sem_acento_consolidacao(s)
        if any(s_norm in _sem_acento_consolidacao(u) for u in unicos):
            continue
        unicos.append(s)
    return unicos


def _metadados_corpo_secao_giro(linhas_secao):
    """Extrai entidades próprias, identificadores, tokens e números do corpo de uma seção `##`."""
    corpo_txt = "\n".join(linhas_secao or [])
    ents_todas = {
        e for e in (
            _entidades_especificas_texto(corpo_txt)
            | _palavras_cap_manchete(corpo_txt)
            | _identificadores_distintivos_manchete(corpo_txt)
        )
        if (
            e
            and not e.isdigit()
            and e not in _STOPWORDS_GIRO_MANCHETE
            and _sem_acento_consolidacao(e) not in _ENTIDADES_AMPLAS_GIRO
            and len(e) >= 4
        )
    }
    toks_corpo = {
        t for t in _palavras_topico(corpo_txt)
        if len(t) >= 3 and not t.isdigit() and t not in _STOPWORDS_TOPICO and t not in _STOPWORDS_GIRO_MANCHETE
    }
    # Remove rótulos de categoria de base (ex.: 'sub-21') para não colidir com idade/valor em outros bullets.
    corpo_sem_sub = re.sub(r"\bsub[-\s]?\d{1,2}\b", " ", corpo_txt, flags=re.I)
    nums_corpo = {n for n in _numeros(corpo_sem_sub) if len(n) >= 2}
    return ents_todas, toks_corpo, nums_corpo


_SUJEITOS_GENERICOS_GIRO_PADRAO = (
    "NBA", "NFL", "UFC", "WSL", "Fifa", "CBF", "Conmebol", "UEFA",
    "Premier League", "La Liga", "Copa do Mundo", "Champions League",
    "Clubes Ingleses", "Brasileirão", "Mercado", "Governo", "STF", "Congresso",
)


def _obter_sujeitos_genericos_giro():
    """Retorna frases e tokens normalizados de ligas/órgãos genéricos que não devem causar poda isolada no Giro."""
    itens = getattr(config, "CONSOLIDACAO_SUJEITOS_GENERICOS_GIRO", None) or _SUJEITOS_GENERICOS_GIRO_PADRAO
    frases = set()
    tokens = set()
    for it in itens:
        norm = re.sub(r"\s+", " ", _sem_acento_consolidacao(str(it)).lower()).strip()
        if not norm:
            continue
        frases.add(norm)
        pals = [p for p in re.findall(r"[a-z0-9]{2,}", norm) if p not in _STOPWORDS_TOPICO and not p.isdigit()]
        # Por quê: só entradas de 1 palavra (ex.: NBA, Fifa, NFL) viram tokens isolados; termos compostos como 'Copa do Mundo' ficam apenas em frases.
        if len(pals) == 1:
            p = pals[0]
            tokens.add(p)
            if len(p) >= 4:
                tokens.add(p.rstrip("s"))
    return frases, tokens


def _eh_sujeito_generico_giro(termo, frases_gen, toks_gen):
    norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(str(termo or "")).lower()).strip()
    if not norm:
        return False
    if norm in frases_gen or norm in toks_gen:
        return True
    return any(
        norm == fr or bool(re.fullmatch(rf"{re.escape(fr)}(?:\s+\d{{2,4}})?", norm))
        for fr in frases_gen
    )


def _frase_ou_bloco_duplica_manchete(texto_cand, manchetes_dedicadas):
    suj_gen_frases, suj_gen_toks = _obter_sujeitos_genericos_giro()
    tokens_cand = _tokens_manchete_distintivos(texto_cand) - suj_gen_toks
    ents_cand = {
        e for e in _entidades_especificas_texto(texto_cand)
        if not _eh_sujeito_generico_giro(e, suj_gen_frases, suj_gen_toks)
    }
    ids_cand = _identificadores_distintivos_manchete(texto_cand) - suj_gen_toks
    cap_cand = {
        c for c in _palavras_cap_manchete(texto_cand)
        if not _eh_sujeito_generico_giro(c, suj_gen_frases, suj_gen_toks)
    }
    norm_cand = _limpar_nome_obra(texto_cand)
    pals_cand = set(_palavras_topico(texto_cand))
    nums_cand = {n for n in _numeros(texto_cand) if len(n) >= 2}
    toks_cand_corpo = {
        t for t in pals_cand
        if len(t) >= 3
        and not t.isdigit()
        and t not in _STOPWORDS_TOPICO
        and t not in _STOPWORDS_GIRO_MANCHETE
        and _sem_acento_consolidacao(t).lower() not in suj_gen_toks
    }
    _categorias_rotulo_giro = {
        "podcast", "podcasts", "year", "film", "films", "movie", "movies",
        "series", "book", "books", "music", "show", "award", "awards",
        "game", "games", "ano", "filme", "filmes", "serie", "livro",
        "livros", "categoria", "destaque", "premio", "premios",
    }
    obras_cand = {
        _limpar_nome_obra(m_ob.group(1))
        for m_ob in re.finditer(r"(?<!\*)\*([^* \n][^*\n]{2,60})\*(?!\*)", texto_cand or "")
        if m_ob.group(1).strip()
    }
    toks_sujeito_explicit = set()
    m_suj_b = re.match(r"^\s*(?:[-*•]\s+)?\*\*([^:*\n]{2,45}):\*\*", texto_cand or "")
    if m_suj_b:
        suj_limpo = re.sub(r"\s*\([^)]*\)\s*", " ", m_suj_b.group(1)).strip()
        suj_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(suj_limpo).lower()).strip()
        prefixos_gen = {
            re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(str(x)).lower()).strip()
            for x in (getattr(config, "CONSOLIDACAO_GIRO_PREFIXOS_GENERICOS", None) or [])
            if str(x).strip()
        } | _categorias_rotulo_giro | suj_gen_frases
        if suj_norm and suj_norm not in prefixos_gen and not _eh_sujeito_generico_giro(suj_limpo, suj_gen_frases, suj_gen_toks):
            toks_sujeito_explicit = {
                (w.rstrip("s") if len(w) >= 4 else w)
                for w in suj_norm.split()
                if len(w) >= 3
                and not w.isdigit()
                and w not in _STOPWORDS_TOPICO
                and w not in _STOPWORDS_GIRO_MANCHETE
                and w not in _categorias_rotulo_giro
                and w not in suj_gen_toks
            }

    for m_info in manchetes_dedicadas:
        # Quando o bullet começa com sujeito próprio explícito ('**Perplexity:**'), só compara contra
        # manchetes que realmente citem esse sujeito (ou obra em itálico equivalente) no título/entidades/corpo.
        if toks_sujeito_explicit:
            obra_m = _limpar_nome_obra(m_info.get("titulo", ""))
            if not (obra_m and obra_m in obras_cand):
                vocab_m = set()
                for t_val in (
                    [m_info.get("titulo", ""), m_info.get("secao_pai", "")]
                    + list(m_info.get("tokens") or ())
                    + list(m_info.get("ents_tit") or ())
                    + list(m_info.get("ents_corpo") or ())
                    + list(m_info.get("ents_corpo_todas") or ())
                    + list(m_info.get("toks_corpo") or ())
                ):
                    for w in re.findall(r"[a-zA-ZÀ-ÿ0-9]{2,}", str(t_val or "")):
                        wl = _sem_acento_consolidacao(w).lower()
                        vocab_m.add(wl)
                        if len(wl) >= 4:
                            vocab_m.add(wl.rstrip("s"))
                if not (toks_sujeito_explicit & vocab_m):
                    continue
        comuns_tok = {
            t for t in m_info["tokens"]
            if _sem_acento_consolidacao(t).lower() not in suj_gen_toks
            and (t in tokens_cand or re.search(rf"\b{re.escape(t)}\b", norm_cand))
        }
        comuns_ent = {
            e for e in (m_info["ents_tit"] & ents_cand)
            if not _eh_sujeito_generico_giro(e, suj_gen_frases, suj_gen_toks)
        }
        # Evita falso positivo em Giros esportivos/corporativos quando o único vínculo em comum é apenas o nome de um clube/empresa
        # (ex.: 'Barcelona' em Gabriel Jesus vs Hansi Flick; 'Corinthians' em NBB vs Seedorf), exigindo sinal real no predicado.
        limiar_pred = float(getattr(config, "CONSOLIDACAO_GIRO_PODA_LIMIAR_PREDICADO", 0.25))
        min_tok_pred = int(getattr(config, "CONSOLIDACAO_GIRO_PODA_MIN_TOKENS_PREDICADO", 2))
        toks_suj_ent = {
            _sem_acento_consolidacao(p).lower()
            for e in comuns_ent
            for p in re.findall(r"[a-zA-ZÀ-ÿ0-9]{2,}", str(e or ""))
        } | set(toks_sujeito_explicit or ())
        toks_pred_cand = {
            _sem_acento_consolidacao(t).lower()
            for t in (tokens_cand | toks_cand_corpo)
            if _sem_acento_consolidacao(t).lower() not in toks_suj_ent
            and _sem_acento_consolidacao(t).lower() not in _ENTIDADES_AMPLAS_GIRO
            and _sem_acento_consolidacao(t).lower() not in suj_gen_toks
            and _sem_acento_consolidacao(t).lower() not in _STOPWORDS_TOPICO
            and _sem_acento_consolidacao(t).lower() not in _STOPWORDS_GIRO_MANCHETE
        }
        toks_pred_m = {
            _sem_acento_consolidacao(t).lower()
            for t in (m_info["tokens"] | m_info.get("toks_corpo", set()))
            if _sem_acento_consolidacao(t).lower() not in toks_suj_ent
            and _sem_acento_consolidacao(t).lower() not in _ENTIDADES_AMPLAS_GIRO
            and _sem_acento_consolidacao(t).lower() not in suj_gen_toks
            and _sem_acento_consolidacao(t).lower() not in _STOPWORDS_TOPICO
            and _sem_acento_consolidacao(t).lower() not in _STOPWORDS_GIRO_MANCHETE
        }
        def _expandir_sinonimos_giro(toks_set, txt_raw_n):
            exp = set(toks_set)
            if "ipo" in exp or re.search(r"\bipo\b", txt_raw_n) or "abertura de capital" in txt_raw_n:
                exp |= {"ipo", "abertura_capital"}
            if {"emprestado", "emprestimo", "cedido", "cedida"} & exp:
                exp.add("emprestimo_cessao")
            if {"rescisao", "rescindir", "sem custos", "gratuita"} & exp or "liberacao gratuita" in txt_raw_n or "sem custos" in txt_raw_n:
                exp.add("liberacao_sem_custo")
            return exp

        toks_pred_cand_exp = _expandir_sinonimos_giro(toks_pred_cand, norm_cand)
        toks_pred_m_exp = _expandir_sinonimos_giro(toks_pred_m, _sem_acento_consolidacao(m_info.get("titulo", "")).lower())
        toks_pred_comuns = toks_pred_cand_exp & toks_pred_m_exp
        ratio_pred = len(toks_pred_comuns) / max(1, min(len(toks_pred_cand_exp), len(toks_pred_m_exp)))
        toks_sub = {
            t for t in (m_info.get("toks_corpo", set()) & toks_cand_corpo)
            if _sem_acento_consolidacao(t).lower() not in suj_gen_toks
        }
        nums_sub = m_info.get("nums_corpo", set()) & nums_cand
        nums_distintivos_sub = {
            n for n in nums_sub
            if n not in {"2024", "2025", "2026", "2027", "2028"}
        }
        tem_sinal_predicado = (
            (len(toks_pred_comuns) >= min_tok_pred and ratio_pred >= limiar_pred)
            or (bool(nums_distintivos_sub) and (bool(comuns_ent) or len(toks_pred_comuns) >= 1))
        )

        # Quando há apenas 1 entidade em comum que bate exatamente com o sujeito do bullet, exige sinal adicional no predicado.
        so_uma_entidade_clube = (
            len(comuns_ent) <= 1
            and bool(comuns_ent)
            and bool(toks_suj_ent)
        )
        if comuns_ent and tem_sinal_predicado:
            return True

        comuns_tok_validos = comuns_tok - toks_suj_ent
        if len(comuns_tok_validos) >= 2 or len(comuns_ent) >= 2:
            if len(comuns_ent) >= 2 or (len(comuns_tok_validos) >= 2 and (not so_uma_entidade_clube or tem_sinal_predicado)):
                return True
        ids_comuns = (m_info.get("ids_unicos", set()) & ids_cand) - suj_gen_toks
        if ids_comuns and not so_uma_entidade_clube:
            return True
        cap_comuns_validas = {
            c for c in (m_info.get("cap_palavras", set()) & cap_cand)
            if c not in toks_suj_ent and not _eh_sujeito_generico_giro(c, suj_gen_frases, suj_gen_toks)
        }
        # 2 palavras capitalizadas distintas OU 1 entidade de título + >=1 outra capitalizada distinta (ex.: Copa + Netflix)
        if len(cap_comuns_validas) >= 2 or (comuns_ent and len(cap_comuns_validas) >= 1):
            return True
        # Frase-evento composta do título (ex.: 'copa feminina', 'copa feminina 2027')
        for frase_ev in m_info.get("frases_evento") or ():
            toks_f = set(frase_ev.split()) - toks_suj_ent - suj_gen_toks
            if len(toks_f) >= 2 and (frase_ev in norm_cand or toks_f.issubset(pals_cand)):
                return True
        # 1 âncora do título + >= 1 entidade distinta presente no corpo da mesma pauta principal (anti-eco)
        ancoras_titulo = {
            a for a in (comuns_tok_validos | comuns_ent)
            if len(a) >= 3
            and _sem_acento_consolidacao(a) not in _ENTIDADES_AMPLAS_GIRO
            and not _eh_sujeito_generico_giro(a, suj_gen_frases, suj_gen_toks)
        }
        ents_corpo_distintas = _sujeitos_independentes_giro(
            ((m_info.get("ents_corpo_todas", set()) | m_info.get("ents_corpo", set())) - ancoras_titulo - comuns_ent)
            & (ents_cand | cap_cand | tokens_cand)
        )
        ents_corpo_rec_distintas = _sujeitos_independentes_giro(
            (m_info.get("ents_corpo", set()) - ancoras_titulo - comuns_ent) & (ents_cand | tokens_cand)
        )
        ents_corpo_distintas = [
            e for e in ents_corpo_distintas
            if _sem_acento_consolidacao(e).lower() not in toks_suj_ent
            and not _eh_sujeito_generico_giro(e, suj_gen_frases, suj_gen_toks)
        ]
        ents_corpo_rec_distintas = [
            e for e in ents_corpo_rec_distintas
            if _sem_acento_consolidacao(e).lower() not in toks_suj_ent
            and not _eh_sujeito_generico_giro(e, suj_gen_frases, suj_gen_toks)
        ]
        pals_excl_anc = {
            p
            for item in (ancoras_titulo | set(ents_corpo_distintas))
            for p in _sem_acento_consolidacao(item).split()
            if p
        }
        toks_sub_sem_anc = {
            t for t in toks_sub
            if _sem_acento_consolidacao(t) not in pals_excl_anc
            and _sem_acento_consolidacao(t) not in _ENTIDADES_AMPLAS_GIRO
            and _sem_acento_consolidacao(t) not in suj_gen_toks
            and _sem_acento_consolidacao(t) not in toks_suj_ent
        }
        if ancoras_titulo and (
            ents_corpo_rec_distintas
            or (ents_corpo_distintas and (len(toks_sub_sem_anc) >= 1 or bool(nums_distintivos_sub)))
        ):
            return True
        # Caso combinado: 1 entidade específica do título + palavra de tópico FORA do próprio nome do clube/sujeito
        palavras_tema_validas = {
            w for w in m_info.get("palavras_tema", set())
            if _sem_acento_consolidacao(w).lower() not in toks_suj_ent
            and _sem_acento_consolidacao(w).lower() not in _STOPWORDS_GIRO_MANCHETE
            and _sem_acento_consolidacao(w).lower() not in suj_gen_toks
        }
        if comuns_ent and any(re.search(rf"\b{re.escape(w)}\b", norm_cand) for w in palavras_tema_validas):
            if not so_uma_entidade_clube or tem_sinal_predicado or len(
                [w for w in palavras_tema_validas if re.search(rf"\b{re.escape(w)}\b", norm_cand)]
            ) >= 1 and len(toks_pred_comuns) >= 1:
                return True
        # Cruzamento direto sujeito+substância contra o corpo da seção ## (quando o título ## omite o nome específico)
        ents_corpo_todas = m_info.get("ents_corpo_todas", set())
        if ents_corpo_todas:
            sujeitos_indep = [
                s for s in _sujeitos_independentes_giro(ents_corpo_todas & (ents_cand | cap_cand | ids_cand))
                if not _eh_sujeito_generico_giro(s, suj_gen_frases, suj_gen_toks)
            ]
            sujeitos_indep_fora_clube = [
                s for s in sujeitos_indep
                if _sem_acento_consolidacao(s).lower() not in toks_suj_ent
            ]
            if sujeitos_indep:
                palavras_suj = {
                    p for s in sujeitos_indep for p in _sem_acento_consolidacao(s).split() if p
                } | toks_suj_ent
                toks_sub_sem_suj = {
                    t for t in toks_sub
                    if _sem_acento_consolidacao(t) not in palavras_suj
                    and _sem_acento_consolidacao(t) not in _ENTIDADES_AMPLAS_GIRO
                    and _sem_acento_consolidacao(t) not in suj_gen_toks
                }
                suj_fortes_todos = [
                    s for s in sujeitos_indep
                    if (s in m_info.get("ents_corpo", set()) or " " in s)
                    and (bool(sujeitos_indep_fora_clube) or " " in s or _sem_acento_consolidacao(s).lower() not in toks_suj_ent)
                ]
                tem_cap_manchete_comum = bool(m_info.get("cap_palavras", set()) & cap_cand)
                sujs_norm_set = {_sem_acento_consolidacao(s).lower() for s in sujeitos_indep}
                tem_cap_manchete_distinta = bool((m_info.get("cap_palavras", set()) & cap_cand) - sujs_norm_set)
                if (
                    len(sujeitos_indep) >= 2
                    and bool(sujeitos_indep_fora_clube)
                    and (len(toks_sub_sem_suj) >= 1 or bool(nums_sub))
                ) or (
                    suj_fortes_todos
                    and (
                        len(toks_sub_sem_suj) >= min_tok_pred
                        or (bool(nums_distintivos_sub) and len(toks_sub_sem_suj) >= 1)
                        or (bool(toks_sub_sem_suj) and tem_cap_manchete_comum)
                    )
                ) or (
                    tem_cap_manchete_distinta
                    and (len(toks_sub_sem_suj) >= 1 or bool(nums_distintivos_sub))
                ) or (
                    bool(sujeitos_indep_fora_clube)
                    and len(toks_sub_sem_suj) >= 3
                ):
                    return True
        # Fallback conservador por sentença individual dentro de seções guarda-chuva (ex.: `## Mercado da Bola`):
        # exige >= 2 entidades específicas distintas (não amplas/genéricas) na mesma frase, ou 1 entidade + >= 3 tokens do predicado.
        sents_m = m_info.get("sentencas_corpo") or ()
        if sents_m:
            ents_cand_limpas = {
                e for e in (ents_cand | cap_cand)
                if len(e) >= 4
                and _sem_acento_consolidacao(e).lower() not in _ENTIDADES_AMPLAS_GIRO
                and not _eh_sujeito_generico_giro(e, suj_gen_frases, suj_gen_toks)
            }
            toks_cand_sent = {
                t for t in (tokens_cand | toks_cand_corpo)
                if len(t) >= 4
                and _sem_acento_consolidacao(t).lower() not in _ENTIDADES_AMPLAS_GIRO
                and _sem_acento_consolidacao(t).lower() not in suj_gen_toks
            }
            if ents_cand_limpas:
                for sent_info in sents_m:
                    ents_s = {
                        e for e in (sent_info.get("ents") or ())
                        if len(e) >= 4
                        and _sem_acento_consolidacao(e).lower() not in _ENTIDADES_AMPLAS_GIRO
                        and not _eh_sujeito_generico_giro(e, suj_gen_frases, suj_gen_toks)
                    }
                    comuns_s_raw = sorted(ents_cand_limpas & ents_s, key=len, reverse=True)
                    comuns_s_indep = []
                    for ec_s in comuns_s_raw:
                        toks_ec_s = set(re.findall(r"[a-z0-9]{3,}", _sem_acento_consolidacao(ec_s).lower()))
                        if not any(
                            toks_ec_s and toks_ec_s.issubset(set(re.findall(r"[a-z0-9]{3,}", _sem_acento_consolidacao(ok_s).lower())))
                            for ok_s in comuns_s_indep
                        ):
                            comuns_s_indep.append(ec_s)
                    if len(comuns_s_indep) >= 2:
                        return True
                    if comuns_s_indep:
                        toks_s = {
                            t for t in (sent_info.get("toks") or ())
                            if len(t) >= 4
                            and _sem_acento_consolidacao(t).lower() not in _ENTIDADES_AMPLAS_GIRO
                            and _sem_acento_consolidacao(t).lower() not in suj_gen_toks
                        }
                        toks_ec_all = {
                            w
                            for ec_s in comuns_s_indep
                            for w in re.findall(r"[a-z0-9]{3,}", _sem_acento_consolidacao(ec_s).lower())
                        }
                        pred_s_c = {t for t in toks_cand_sent if _sem_acento_consolidacao(t).lower() not in toks_ec_all}
                        pred_s_m = {t for t in toks_s if _sem_acento_consolidacao(t).lower() not in toks_ec_all}
                        comuns_pred_s = pred_s_c & pred_s_m
                        if len(comuns_pred_s) >= 3 and (len(comuns_pred_s) / max(1, min(len(pred_s_c), len(pred_s_m)))) >= 0.45:
                            return True
    return False


_RE_ITEM_SOLTO_NEGRITO_GIRO = re.compile(
    r"^\s*(\*\*[^*\n]{2,80}:\*\*\s+\S.*|\*\*[^*\n]{2,80}\*\*:\s+\S.*)$"
)
_RE_PREFIXO_BULLET_GIRO = re.compile(
    r"^\s*-\s+\*\*([^*\n]{2,80}?)(?::\*\*|\*\*:)\s+(.*)$"
)
_RE_CLICKBAIT_VAGO_GIRO = re.compile(
    r"\b(?:um|uma)\s+(?:goleiro|jogador|atleta|t[eé]cnico|treinador|atacante|zagueiro|meia|"
    r"lateral|volante|clube|time|sele[cç][aã]o|personagem|ator|atriz)\s+que\s+"
    r"(?:balan[cç]ou\s+as\s+redes|surpreendeu|roubou\s+a\s+cena|fez\s+hist[oó]ria|virou\s+assunto)\b",
    re.I,
)
_RE_META_RESUMO_GIRO = re.compile(
    r"^(?:na\s+se[cç][aã]o\s+de\s+(?:destaques\s+breves|giro(?:\s+r[aá]pido)?|notas\s+curtas)|"
    r"(?:a\s+)?lista\s+de\s+(?:novidades|destaques)\s+(?:ainda\s+)?inclui|"
    r"(?:entre\s+)?os\s+destaques\s+(?:r[aá]pidos|breves)\s+est[aã]o)\b",
    re.I,
)
_GIRO_PREFIXOS_CATEGORIA_PADRAO = {
    "saude", "politica", "economia", "mercado", "mercados",
    "tecnologia", "ia", "seguranca", "cinema", "games",
    "esportes", "futebol", "mundo", "brasil", "negocios", "curtas",
}


def _obter_giro_prefixos_genericos():
    """Retorna categorias genéricas em que bullets de Giro não devem ser mesclados apenas pelo prefixo."""
    extras = {
        _sem_acento_consolidacao(str(x or "")).strip().lower()
        for x in (getattr(config, "CONSOLIDACAO_GIRO_PREFIXOS_GENERICOS", None) or ())
        if str(x or "").strip()
    }
    return _GIRO_PREFIXOS_CATEGORIA_PADRAO | extras


def _limpar_clausula_clickbait_vaga(frase):
    """Remove ou reprova orações de teaser vago sem sujeito identificável dentro de parágrafos de Giro."""
    if not _RE_CLICKBAIT_VAGO_GIRO.search(frase or ""):
        return frase, False
    # Se a frase inteira só lista itens sem sujeito novo além de metas/clickbait, descarta por inteiro.
    sem_vago = re.sub(
        r"(?:,?\s*(?:e\s+)?a\s+participa[cç][aã]o\s+de\s+)?[^,.;\n]*"
        + _RE_CLICKBAIT_VAGO_GIRO.pattern
        + r"[^,.;\n]*",
        "",
        frase,
        flags=re.I,
    )
    sem_vago = re.sub(r"\s{2,}", " ", re.sub(r"^[,;\s]+|[,;\s]+$", "", sem_vago)).strip()
    return sem_vago, True


def _frase_prosa_coberta_por_bullets_giro(frase, textos_bullets):
    """Indica se frase de prosa solta em seção Giro apenas repete fatos já presentes nos bullets."""
    if not frase or not textos_bullets:
        return False
    limpa = _RE_META_RESUMO_GIRO.sub("", frase).strip(" ,:-")
    norm_fr = _norm_paragrafo(limpa or frase)
    toks_fr = {
        t for t in _tokens_paragrafo(norm_fr)
        if len(t) >= 3 and t not in _STOPWORDS_TOPICO and t not in _STOPWORDS_GIRO_MANCHETE
    }
    nums_fr = set(_numeros(frase))
    if not toks_fr and not nums_fr:
        return bool(_RE_CLICKBAIT_VAGO_GIRO.search(frase))

    uniao_toks = set()
    uniao_nums = set()
    for tb in textos_bullets:
        norm_b = _norm_paragrafo(tb)
        toks_b = {
            t for t in _tokens_paragrafo(norm_b)
            if len(t) >= 3 and t not in _STOPWORDS_TOPICO and t not in _STOPWORDS_GIRO_MANCHETE
        }
        nums_b = set(_numeros(tb))
        uniao_toks |= toks_b
        uniao_nums |= nums_b
        inter = len(toks_fr & toks_b)
        inter_num = len(nums_fr & nums_b)
        if toks_fr and (inter / len(toks_fr)) >= 0.55 and (inter >= 2 or inter_num >= 1):
            return True
        if inter >= 2 and inter_num >= 1:
            return True

    if toks_fr:
        inter_uniao = len(toks_fr & uniao_toks)
        cobertura = inter_uniao / len(toks_fr)
        if (cobertura >= 0.55 and inter_uniao >= 3) or (
            bool(_RE_META_RESUMO_GIRO.search(frase)) and cobertura >= 0.4
        ):
            return True
    return False


def _normalizar_bullets_e_dedup_bloco_giro(linhas):
    """Padroniza bullets (incluindo itens soltos `**Title:** ...`), mescla prefixos específicos e remove redundâncias."""
    saida = []
    bullets_vistos = []  # (norm_str, tokens_set, idx_saida, prefix_norm)
    mudou = False
    prefixos_genericos = _obter_giro_prefixos_genericos()

    def _toks_bullet(txt):
        norm = _norm_paragrafo(txt)
        return {t for t in _tokens_paragrafo(norm) if len(t) >= 3 and t not in _STOPWORDS_TOPICO}

    def _prefixo_especifico(linha_pad):
        m_pr = _RE_PREFIXO_BULLET_GIRO.match(linha_pad)
        if not m_pr:
            return "", "", ""
        pref_raw = m_pr.group(1).strip()
        corpo_raw = m_pr.group(2).strip()
        pref_norm = _sem_acento_consolidacao(pref_raw).strip(" .:;-").lower()
        if not pref_norm or pref_norm in prefixos_genericos or re.fullmatch(r"\d+\.?", pref_norm):
            return "", pref_raw, corpo_raw
        return pref_norm, pref_raw, corpo_raw

    for ln in linhas:
        m_bul = re.match(r"^\s*([-*•–—])\s+(.*)$", ln)
        if m_bul:
            marcador, conteudo = m_bul.group(1), m_bul.group(2).strip()
            if not conteudo:
                mudou = True
                continue
            if marcador != "-" or not ln.startswith("- "):
                mudou = True
        else:
            m_solto = _RE_ITEM_SOLTO_NEGRITO_GIRO.match(ln)
            if not m_solto:
                saida.append(ln)
                continue
            conteudo = m_solto.group(1).strip()
            mudou = True
        # Padroniza rótulo `- Rótulo: texto` / `- **Rótulo** — texto` para `- **Rótulo:** texto` mesmo em Giro curto (<= 2 bullets).
        if not re.match(r"^\*\*[^*:\n]{2,45}:\*\*\s+\S", conteudo):
            m_rot_plain = re.match(r"^([A-Za-zÀ-ÿ0-9][A-Za-zÀ-ÿ0-9 '&./-]{1,38}):\s+(.+)$", conteudo)
            m_rot_trav = re.match(r"^\*\*([^*:\n]{2,40})\*\*\s*[—–-]\s+(.+)$", conteudo)
            if m_rot_plain and "://" not in m_rot_plain.group(1):
                conteudo = f"**{m_rot_plain.group(1).strip()}:** {m_rot_plain.group(2).strip()}"
                mudou = True
            elif m_rot_trav:
                conteudo = f"**{m_rot_trav.group(1).strip()}:** {m_rot_trav.group(2).strip()}"
                mudou = True
        linha_pad = f"- {conteudo}"
        norm_b = _norm_paragrafo(conteudo)
        toks_b = _toks_bullet(conteudo)
        pref_norm, pref_raw, corpo_novo = _prefixo_especifico(linha_pad)

        dup_idx = None
        mesclar_mesmo_prefixo = False
        for norm_ant, toks_ant, idx_ant, pref_ant in bullets_vistos:
            if norm_b == norm_ant:
                dup_idx = idx_ant
                break
            if toks_b and toks_ant:
                inter = len(toks_b & toks_ant)
                uniao = len(toks_b | toks_ant)
                menor = min(len(toks_b), len(toks_ant))
                jaccard = inter / uniao if uniao else 0.0
                cont = inter / menor if menor else 0.0
                if inter >= 3 and (jaccard >= 0.72 or cont >= 0.85):
                    dup_idx = idx_ant
                    break
            if pref_norm and pref_ant == pref_norm:
                dup_idx = idx_ant
                mesclar_mesmo_prefixo = True
                break

        if dup_idx is not None:
            mudou = True
            if mesclar_mesmo_prefixo:
                _, pref_ant_raw, corpo_ant = _prefixo_especifico(saida[dup_idx])
                if corpo_ant and corpo_novo and corpo_novo.lower() not in corpo_ant.lower():
                    ponto = "" if corpo_ant.endswith((".", "!", "?")) else "."
                    tit_usado = pref_ant_raw or pref_raw
                    cauda_ant = saida[dup_idx].split(pref_ant_raw, 1)[1][:5] if pref_ant_raw and pref_ant_raw in saida[dup_idx] else ""
                    if "**:" in cauda_ant:
                        combinado = f"- **{tit_usado}**: {corpo_ant}{ponto} {corpo_novo}"
                    else:
                        combinado = f"- **{tit_usado}:** {corpo_ant}{ponto} {corpo_novo}"
                    saida[dup_idx] = combinado
                    norm_comb = _norm_paragrafo(combinado[2:])
                    toks_comb = _toks_bullet(combinado[2:])
                    bullets_vistos = [
                        (norm_comb, toks_comb, idx_ant, pref_ant) if idx_ant == dup_idx else item
                        for item in bullets_vistos
                        ]
            elif len(linha_pad) > len(saida[dup_idx]):
                saida[dup_idx] = linha_pad
                bullets_vistos = [
                    (norm_b, toks_b, idx_ant, pref_ant) if idx_ant == dup_idx else item
                    for item in bullets_vistos
                    ]
            continue

        idx_novo = len(saida)
        saida.append(linha_pad)
        bullets_vistos.append((norm_b, toks_b, idx_novo, pref_norm))

    # Remove linhas em branco que quebram a continuidade entre bullets do mesmo bloco de Giro.
    if len(bullets_vistos) >= 1:
        compactada = []
        for idx_s, ln_s in enumerate(saida):
            if not ln_s.strip():
                ant_eh_bullet = bool(compactada and re.match(r"^\s*-\s+", compactada[-1]))
                prox_eh_bullet = False
                for fut in saida[idx_s + 1:]:
                    if fut.strip():
                        prox_eh_bullet = bool(re.match(r"^\s*-\s+", fut))
                        break
                if ant_eh_bullet and prox_eh_bullet:
                    mudou = True
                    continue
            compactada.append(ln_s)
        saida = compactada

        # Limpa parágrafos de prosa órfãos dentro de Giro já estruturado com bullets.
        textos_bullets = [re.sub(r"^\s*-\s+", "", l).strip() for l in saida if re.match(r"^\s*-\s+", l)]
        filtrada = []
        for ln_s in saida:
            st_s = ln_s.strip()
            if (
                not st_s
                or re.match(r"^\s*-\s+", ln_s)
                or st_s.startswith((">", "#", "```", "---"))
            ):
                filtrada.append(ln_s)
                continue
            frases_ln = _dividir_frases_paragrafo(st_s)
            mantidas_fr = []
            alterou_ln = False
            for fr in frases_ln:
                fr_limpa, tinha_vago = _limpar_clausula_clickbait_vaga(fr)
                if tinha_vago:
                    alterou_ln = True
                    if not fr_limpa or _frase_prosa_coberta_por_bullets_giro(fr, textos_bullets):
                        continue
                    fr = fr_limpa
                if _frase_prosa_coberta_por_bullets_giro(fr, textos_bullets):
                    alterou_ln = True
                    continue
                mantidas_fr.append(fr)
            if alterou_ln:
                mudou = True
                if mantidas_fr:
                    filtrada.append(" ".join(mantidas_fr))
            else:
                filtrada.append(ln_s)
        saida = filtrada

    return saida, mudou


_ENTS_IGNORAR_BULLET_GIRO = {
    "apos", "empresa", "governo", "segundo", "pesquisa", "nova", "novo", "novas", "novos",
    "plataforma", "programa", "aquisicao", "versao", "apesar", "durante", "embora",
    "fabricantes", "comissao", "tribunal", "estado", "paises", "pais", "cidade",
}


def _extrair_perfil_bullet_giro(linha):
    """Extrai tokens, stems, entidades próprias e números de um bullet de Giro para comparação intra-bloco."""
    conteudo = re.sub(r"^\s*[-*•–—]\s+", "", str(linha or "")).strip()
    norm = _norm_paragrafo(conteudo)
    toks = {
        t for t in _tokens_paragrafo(norm)
        if len(t) >= 4 and not t.isdigit() and t not in _STOPWORDS_TOPICO and t not in _STOPWORDS_GIRO_MANCHETE
    }
    stems = {t[:5] if len(t) >= 5 else t for t in toks}
    ents = set()
    for m in re.finditer(r"\b([A-ZÀ-Ý][A-Za-zÀ-ÿ0-9.-]{2,})\b", conteudo):
        bruto = m.group(1).strip(".,;:!?\"'()")
        low_asc = re.sub(r"[^a-z0-9]", "", _sem_acento_consolidacao(bruto).lower())
        if len(low_asc) >= 3 and low_asc not in _ENTS_IGNORAR_BULLET_GIRO and low_asc not in _STOPWORDS_TOPICO:
            ents.add(low_asc)
        if "." in bruto:
            for parte in bruto.split("."):
                p_asc = re.sub(r"[^a-z0-9]", "", _sem_acento_consolidacao(parte).lower())
                if len(p_asc) >= 3 and p_asc not in _ENTS_IGNORAR_BULLET_GIRO:
                    ents.add(p_asc)
    nums = {n.replace(",", ".") for n in _numeros(conteudo)}
    return {"linha": linha, "conteudo": conteudo, "toks": toks, "stems": stems, "ents": ents, "nums": nums}


def _bullets_giro_sao_duplicados(p1, p2):
    """Decide se dois bullets do mesmo bloco de Giro tratam da mesma nota redundante."""
    limiar = float(getattr(config, "CONSOLIDACAO_GIRO_DEDUP_LIMIAR_CONTENCAO", 0.45))
    min_tok = int(getattr(config, "CONSOLIDACAO_GIRO_DEDUP_MIN_TOKENS", 3))
    inter_stems = p1["stems"] & p2["stems"]
    if not inter_stems:
        return False
    menor = max(1, min(len(p1["stems"]), len(p2["stems"])))
    cont = len(inter_stems) / menor
    inter_ents = p1["ents"] & p2["ents"]
    inter_nums = p1["nums"] & p2["nums"]

    if len(inter_ents) >= 2 and inter_nums and len(inter_stems) >= 2:
        return True
    if inter_ents and len(inter_stems) >= min_tok and cont >= max(0.30, limiar - 0.12):
        return True
    if len(inter_stems) >= max(4, min_tok + 1) and cont >= limiar:
        return True
    return False


def _mesclar_par_bullets_giro(base_linha, extra_linha):
    """Mantém o bullet mais completo como base e incorpora valor numérico/exclusão curto inédito se houver."""
    if len(extra_linha) > len(base_linha):
        base_linha, extra_linha = extra_linha, base_linha
    base_sem_ponto = base_linha.rstrip().rstrip(".")
    base_nums = {n.replace(",", ".") for n in _numeros(base_linha)}
    extra_conteudo = re.sub(r"^\s*[-*•–—]\s+", "", extra_linha).strip()
    extras_curtos = []

    # Procura equivalência em reais ou detalhe numérico curto ausente no bullet escolhido.
    for m_rs in re.finditer(r"(?:cerca\s+de\s+)?(?:R\\?\$|US\\?\$)\s*\d[\d.,]*(?:\s*(?:milh[õo]es|bilh[õo]es)(?:\s+de\s+reais)?)?", extra_conteudo, re.I):
        trecho = m_rs.group(0).strip()
        nums_t = {n.replace(",", ".") for n in _numeros(trecho)}
        if nums_t and not (nums_t & base_nums):
            extras_curtos.append(trecho)
            base_nums.update(nums_t)
            break

    # Verifica cláusulas curtas exclusivas ou quantificadores numéricos inéditos (ex.: '51 empresas', '52 milhões de cidadãos').
    clausulas = [c.strip().rstrip(".") for c in re.split(r"[,;]", extra_conteudo) if c.strip()]
    base_low = _sem_acento_consolidacao(base_linha).lower()
    for cl in clausulas:
        nums_cl = {n.replace(",", ".") for n in _numeros(cl)}
        if nums_cl and (nums_cl - base_nums) and len(cl) <= 60:
            cl_low = _sem_acento_consolidacao(cl).lower()
            if cl_low not in base_low:
                extras_curtos.append(cl)
                base_nums.update(nums_cl)
    for m_q in re.finditer(
        r"\b\d[\d.,]*\s+(?:milh[õo]es|bilh[õo]es|empresas|pa[íi]ses|territ[óo]rios|cidad[ãa]os|anos|localidades|cidades|dias|meses)\b"
        r"(?:\s+d[eao]s?\s+[a-zà-ÿ]+)?",
        extra_conteudo,
        re.I,
    ):
        trecho_q = m_q.group(0).strip()
        nums_q = {n.replace(",", ".") for n in _numeros(trecho_q)}
        if nums_q and (nums_q - base_nums):
            extras_curtos.append(trecho_q)
            base_nums.update(nums_q)

    if not extras_curtos:
        return f"{base_sem_ponto}."
    return f"{base_sem_ponto} ({'; '.join(extras_curtos[:2])})."


def encontrar_bullets_duplicados_internos_giro(texto):
    """Detecta pares de bullets duplicados dentro do mesmo bloco em `Giro Rápido` ou notas temáticas."""
    if not texto or not str(texto).strip():
        return []
    try:
        achados = []
        for s in _dividir_h2(str(texto)):
            tit = s.get("titulo") or ""
            if not tit or not _secao_eh_bloco_notas_dedup(tit):
                continue
            perfis_bloco = []
            for ln in (s.get("linhas") or [])[1:]:
                if ln.startswith("### "):
                    perfis_bloco = []
                    continue
                if re.match(r"^\s*[-*•–—]\s+", ln):
                    p_novo = _extrair_perfil_bullet_giro(ln)
                    if any(_bullets_giro_sao_duplicados(p_ant, p_novo) for p_ant in perfis_bloco):
                        achados.append(p_novo["conteudo"][:70])
                    else:
                        perfis_bloco.append(p_novo)
                elif ln.strip():
                    perfis_bloco = []
        return achados
    except Exception:
        return []


def deduplicar_bullets_internos_giro(texto):
    """Funde pares de bullets redundantes dentro do mesmo bloco de `Giro Rápido` / notas temáticas."""
    if not texto or not str(texto).strip():
        return texto
    try:
        linhas = str(texto).splitlines()
        saida = []
        em_bloco_dedup = False
        perfis_bloco = []  # lista de (idx_na_saida, perfil)
        alterou = False

        for ln in linhas:
            mc = re.match(r"^(#{1,3})\s+(.+)$", ln)
            if mc:
                nivel = len(mc.group(1))
                tit = mc.group(2).strip()
                perfis_bloco = []
                if nivel == 1:
                    em_bloco_dedup = False
                elif nivel == 2:
                    em_bloco_dedup = _secao_eh_bloco_notas_dedup(tit)
                elif nivel == 3:
                    em_bloco_dedup = em_bloco_dedup or _secao_eh_bloco_notas_dedup(tit)
                saida.append(ln)
                continue

            if em_bloco_dedup and re.match(r"^\s*[-*•–—]\s+", ln):
                ln_pad = "- " + re.sub(r"^\s*[-*•–—]\s+", "", ln).strip()
                p_novo = _extrair_perfil_bullet_giro(ln_pad)
                idx_match = None
                for i_list, (pos_saida, p_ant) in enumerate(perfis_bloco):
                    if _bullets_giro_sao_duplicados(p_ant, p_novo):
                        idx_match = i_list
                        break
                if idx_match is not None:
                    pos_saida, _ = perfis_bloco[idx_match]
                    mesclada = _mesclar_par_bullets_giro(saida[pos_saida], ln_pad)
                    saida[pos_saida] = mesclada
                    perfis_bloco[idx_match] = (pos_saida, _extrair_perfil_bullet_giro(mesclada))
                    alterou = True
                    logger.info(
                        f"Saneamento Giro: fundido bullet duplicado ({p_novo['conteudo'][:65]}...)."
                    )
                    continue
                perfis_bloco.append((len(saida), p_novo))
                saida.append(ln_pad)
                continue

            if ln.strip():
                perfis_bloco = []
            saida.append(ln)

        if not alterou:
            return texto
        return re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip()
    except Exception as exc:
        logger.warning(f"Erro ao deduplicar bullets internos do Giro (fail-open): {exc}")
        return texto


_RE_ANAF_CONVERSAO_GIRO = re.compile(
    r"^(?:el[ea]s?|com\s+isso|al[ée]m\s+disso|no\s+entanto|por[ée]m|contudo|todavia|entretanto|"
    r"segundo\s+(?:a|o|ele|ela|eles|elas)|j[áa]\s+(?:o|a|os|as)\b|"
    r"a\s+(?:empresa|companhia|plataforma|medida|decis[ãa]o|ag[êe]ncia)|"
    r"o\s+(?:valor|acordo|executivo|governo|banco|tribunal)|em\s+nota|para\s+el[ea]s?|"
    r"however|meanwhile|according\s+to|the\s+company|it\s+|they\s+)",
    re.I,
)
_RE_ABREV_FINAL_GIRO = re.compile(
    r"(?:Dr|Dra|Sr|Sra|Prof|St|Mr|Ms|Mrs|S\.A|U\.S|E\.U\.A|Inc|Ltd|Cia|Ed|Fig|Vol)\.$",
    re.I,
)


def converter_paragrafos_giro_em_bullets(texto):
    """Converte parágrafos corridos em segmentos de `Giro Rápido` sem bullets (`0` bullets) preservando o conteúdo útil."""
    if not texto or not str(texto).strip():
        return texto, 0
    try:
        linhas = str(texto).splitlines()
        padroes_ocos = _compilar_padroes_config(getattr(config, "CONSOLIDACAO_PADROES_BULLETS_OCOS", None))
        saida = []
        em_giro = False
        em_codigo = False
        tit_h2_giro = ""
        rotulo_atual = "Giro"
        buf_seg = []
        total_convertidos = 0
        alterou = False

        def _descarregar_segmento():
            nonlocal buf_seg, total_convertidos, alterou
            if not buf_seg:
                return
            if not em_giro:
                saida.extend(buf_seg)
                buf_seg = []
                return
            # Por quê: atuamos apenas em segmentos com 0 bullets (mesmo critério de detectar_giro_sem_bullets),
            # preservando blocos mistos cujo parágrafo redundante é tratado por normalizar_e_deduplicar_giro.
            tem_bullet = any(
                re.match(r"^\s*[-*•–—]\s+\S", l) or _RE_ITEM_SOLTO_NEGRITO_GIRO.match(l)
                for l in buf_seg
            )
            if tem_bullet:
                saida.extend(buf_seg)
                buf_seg = []
                return

            rot_log = rotulo_atual or "Giro"
            for ln_s in buf_seg:
                st_s = ln_s.strip()
                if (
                    not st_s
                    or st_s in ("---", "***", "___")
                    or st_s.startswith((">", "```"))
                    or re.fullmatch(r"\*{2}[^*\n]{1,50}\*{2}", st_s)
                ):
                    saida.append(ln_s)
                    continue

                if _RE_AUDIENCIA_NEWSLETTER_CORPO.search(st_s) or not filtrar_paragrafos_enquete_audiencia(st_s).strip():
                    alterou = True
                    logger.info(
                        f"Saneamento Giro ({rot_log}): parágrafo removido por motivo 'enquete_ou_audiencia'."
                    )
                    continue
                if padroes_ocos and any(rx.search(st_s) for rx in padroes_ocos):
                    alterou = True
                    logger.info(
                        f"Saneamento Giro ({rot_log}): parágrafo removido por motivo 'ruido_ou_cta_oco'."
                    )
                    continue

                frases_brutas = _dividir_frases_paragrafo(st_s) or [st_s]
                frases_unidas = []
                for fr in frases_brutas:
                    fr_limpa = re.sub(r"^\s*[-*•–—]\s+", "", fr).strip()
                    if not fr_limpa:
                        continue
                    if frases_unidas and (
                        _RE_ABREV_FINAL_GIRO.search(frases_unidas[-1])
                        or len(fr_limpa) < 35
                        or _RE_ANAF_CONVERSAO_GIRO.match(fr_limpa)
                    ):
                        frases_unidas[-1] = f"{frases_unidas[-1].rstrip()} {fr_limpa}"
                    else:
                        frases_unidas.append(fr_limpa)

                if not frases_unidas:
                    continue
                for fr_out in frases_unidas:
                    saida.append(f"- {fr_out}")
                total_convertidos += len(frases_unidas)
                alterou = True
                logger.info(
                    f"Saneamento Giro ({rot_log}): parágrafo corrido convertido em "
                    f"{len(frases_unidas)} bullet(s) '- ' (conteúdo preservado)."
                )
            buf_seg = []

        for ln in linhas:
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                if em_giro:
                    buf_seg.append(ln)
                else:
                    saida.append(ln)
                continue
            if not em_codigo:
                mc = re.match(r"^(#{1,3})\s+(.+)$", ln)
                if mc:
                    _descarregar_segmento()
                    nivel = len(mc.group(1))
                    tit = mc.group(2).strip()
                    if nivel == 1:
                        em_giro = False
                        tit_h2_giro = ""
                        rotulo_atual = ""
                    elif nivel == 2:
                        em_giro = bool(_RE_SECAO_GIRO_MANCHETES.match(tit))
                        tit_h2_giro = tit if em_giro else ""
                        rotulo_atual = tit if em_giro else ""
                    elif nivel == 3:
                        if em_giro:
                            rotulo_atual = f"{tit_h2_giro} > {tit}" if tit_h2_giro else tit
                        elif _RE_SECAO_GIRO_MANCHETES.match(tit):
                            em_giro = True
                            tit_h2_giro = ""
                            rotulo_atual = tit
                    saida.append(ln)
                    continue

            if em_giro and not em_codigo:
                buf_seg.append(ln)
            else:
                saida.append(ln)

        _descarregar_segmento()
        if not alterou:
            return texto, 0
        return re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip(), total_convertidos
    except Exception as exc:
        logger.warning(f"Erro ao converter parágrafos do Giro em bullets (fail-open): {exc}")
        return texto, 0


def normalizar_e_deduplicar_giro(texto):
    """Padroniza todos os bullets de seções Giro/Tour para `- ` e remove repetições internas."""
    if not texto or not texto.strip():
        return texto, {"bullets_padronizados": 0, "duplicados_removidos": 0}

    linhas = texto.splitlines()
    saida = []
    bloco_giro = []
    em_giro = False
    stats = {"bullets_padronizados": 0, "duplicados_removidos": 0}

    def _descarregar_bloco():
        nonlocal bloco_giro
        if not bloco_giro:
            return
        antes_b = sum(1 for l in bloco_giro if re.match(r"^\s*[-*•–—]\s+", l) or _RE_ITEM_SOLTO_NEGRITO_GIRO.match(l))
        antes_ast = sum(1 for l in bloco_giro if re.match(r"^\s*[*•–—]\s+", l) or _RE_ITEM_SOLTO_NEGRITO_GIRO.match(l))
        norm_linhas, _ = _normalizar_bullets_e_dedup_bloco_giro(bloco_giro)
        depois_b = sum(1 for l in norm_linhas if re.match(r"^\s*-\s+", l))
        stats["bullets_padronizados"] += antes_ast
        stats["duplicados_removidos"] += max(0, antes_b - depois_b)
        saida.extend(norm_linhas)
        bloco_giro = []

    for ln in linhas:
        mc = re.match(r"^(#{1,3})\s+(.+)$", ln)
        if mc:
            _descarregar_bloco()
            nivel = len(mc.group(1))
            tit = mc.group(2).strip()
            if nivel == 1:
                em_giro = False
            elif nivel == 2:
                em_giro = bool(_RE_SECAO_GIRO_MANCHETES.match(tit))
            elif nivel == 3:
                # Dentro de ## Tour de Manchetes continua em giro; fora, só se ### for Giro
                em_giro = em_giro or bool(_RE_SECAO_GIRO_MANCHETES.match(tit))
            saida.append(ln)
            continue
        if em_giro:
            bloco_giro.append(ln)
        else:
            saida.append(ln)
    _descarregar_bloco()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip(), stats


def remover_subsecoes_h3_vazias_ou_duplicadas(texto):
    """Remove subseções `###` vazias ou duplicadas dentro de cada seção `##` (0 tokens LLM)."""
    if not texto or not texto.strip():
        return texto, {"h3_vazios_removidos": 0, "h3_duplicados_removidos": 0}

    stats = {"h3_vazios_removidos": 0, "h3_duplicados_removidos": 0}
    secoes = _dividir_h2(texto)
    novas_secoes = []
    alterou = False

    for s in secoes:
        tit = s["titulo"]
        if not tit:
            novas_secoes.append(s)
            continue
        conteudo, rabo = _separar_rabo(s["linhas"][1:])
        intro_txt, subs = _dividir_blocos_com_h3("\n".join(conteudo))
        if not subs:
            novas_secoes.append(s)
            continue

        subs_limpos = []
        vistos_tit = {}
        for sub in subs:
            sub_tit = re.sub(r"\s+", " ", (sub.get("titulo") or "").strip())
            corpo_linhas = [l for l in (sub.get("linhas") or []) if l.strip() != "---"]
            corpo_txt = "\n".join(corpo_linhas).strip()
            if not sub_tit or not corpo_txt:
                stats["h3_vazios_removidos"] += 1
                alterou = True
                continue
            chave_tit = _norm_titulo_chave(sub_tit)
            if chave_tit in vistos_tit:
                idx_ex = vistos_tit[chave_tit]
                ex_txt = "\n".join(subs_limpos[idx_ex]["linhas"]).strip()
                subs_limpos[idx_ex]["linhas"] = _mesclar_subsecao_duplicada(ex_txt, corpo_txt).splitlines()
                stats["h3_duplicados_removidos"] += 1
                alterou = True
                continue
            # Verifica sobreposição textual alta com ### já mantido na mesma seção ##
            toks_sub = _tokens_paragrafo(_norm_paragrafo(corpo_txt))
            dup_corpo = False
            for idx_ex, ex in enumerate(subs_limpos):
                ex_txt = "\n".join(ex["linhas"]).strip()
                toks_ex = _tokens_paragrafo(_norm_paragrafo(ex_txt))
                if toks_sub and toks_ex and min(len(toks_sub), len(toks_ex)) >= 5:
                    inter = len(toks_sub & toks_ex)
                    uniao = len(toks_sub | toks_ex)
                    if (inter / uniao) >= 0.80:
                        ex["linhas"] = _mesclar_subsecao_duplicada(ex_txt, corpo_txt).splitlines()
                        stats["h3_duplicados_removidos"] += 1
                        alterou = True
                        dup_corpo = True
                        break
            if not dup_corpo:
                vistos_tit[chave_tit] = len(subs_limpos)
                subs_limpos.append({"titulo": sub_tit, "linhas": corpo_txt.splitlines()})

        if not alterou and len(subs_limpos) == len(subs):
            novas_secoes.append(s)
            continue

        linhas_out = [f"## {tit}"]
        if intro_txt:
            linhas_out.extend(["", intro_txt])
        for sub_out in subs_limpos:
            linhas_out.extend(["", f"### {sub_out['titulo']}", ""] + sub_out["linhas"])
        linhas_out.extend(rabo)
        novas_secoes.append({"titulo": tit, "linhas": linhas_out})

    if not alterou:
        return texto, stats
    reconstruido = "\n\n".join(
        re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
        for s in novas_secoes
        if any(l.strip() for l in s["linhas"])
    )
    return re.sub(r"\n{3,}", "\n\n", reconstruido).strip(), stats


_FILLERS_PROMOCAO_H3 = {
    "2024", "2025", "2026", "2027", "2028", "campeonato", "brasileiro", "brasileirao",
    "temporada", "futebol", "edicao", "novo", "nova", "novos", "novas", "ano", "anos",
    "clube", "clubes", "time", "times", "equipe", "equipes", "brasil", "sub", "planejamento",
    "inteligencia", "artificial", "tecnologia", "sistemas", "mercado", "industria",
    "mundo", "empresas", "empresa", "usuarios", "desenvolvimento",
    # Preposições/artigos curtos (PT e EN) não devem inflar interseção entre títulos independentes.
    "com", "sem", "por", "sob", "ate", "mas", "que", "dos", "das", "nos", "nas", "aos",
    "pelo", "pela", "seu", "sua", "seus", "suas", "uma", "uns", "umas", "para", "sobre",
    "the", "and", "for", "with", "from", "this", "that", "its", "his", "her", "are",
    "was", "were", "has", "had", "have", "will", "over", "after", "into", "who", "not",
    "but", "can", "out", "own", "same", "more", "than", "their", "they", "been",
    "potential", "conflict", "conflicts", "retains", "retain", "earlier", "recent",
    "despite", "beyond", "amid", "struggle", "struggles", "splurge", "holiday",
    "holidays", "budget", "budgets", "update", "updates", "impact", "growth",
    "decline", "rebound", "outlook", "review", "deal", "deals", "plan", "plans",
    "rule", "rules", "bill", "report", "survey", "former", "current", "major",
    "global", "local", "annual",
}


def _obter_fillers_promocao_h3():
    """Combina fillers base e stopwords de domínio configuráveis para não travar promoção de `###` desconexo."""
    fillers = set(_FILLERS_PROMOCAO_H3)
    extras = getattr(config, "CONSOLIDACAO_STOPWORDS_DOMINIO_PROMOCAO_H3", None) or ()
    for item in extras:
        norm = _sem_acento_consolidacao(str(item or "")).lower().strip()
        if norm:
            fillers.add(norm)
    return fillers


def _eh_secao_estrutural_preservar_h3(titulo):
    """Preserva subseções `###` internas em blocos estruturais (`Resultados`, `Giro Rápido`, `Mercado`, `Agenda`)."""
    tit_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(titulo or "").lower()).strip()
    if not tit_norm:
        return True
    if _RE_SECAO_CONTAINER_NAO_REALINHAR.match(titulo or ""):
        return True
    extras = getattr(config, "CONSOLIDACAO_SECOES_ESTRUTURAIS_PRESERVAR_H3", None) or ()
    for pat in extras:
        p_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(str(pat)).lower()).strip()
        if not p_norm:
            continue
        if tit_norm == p_norm or tit_norm.startswith(p_norm + " "):
            return True
        # Wrappers de expansão editorial ('The Peak Editorial Expansion') mantêm suas colunas-filhas como ###.
        if ("editorial expansion" in p_norm or "expansao editorial" in p_norm) and p_norm in tit_norm:
            return True
    return False


def _tokens_distintivos_promocao_h3(texto):
    fillers = _obter_fillers_promocao_h3()
    toks = {
        _sem_acento_consolidacao(w).lower()
        for w in re.findall(r"[A-Za-zÀ-ÿ0-9]{2,}", str(texto or ""))
    }
    return {
        t for t in toks
        if t not in _STOPWORDS_TOPICO
        and t not in _STOPWORDS_GIRO_MANCHETE
        and t not in fillers
        and len(t) >= 3
        and not t.isdigit()
    }


_MARCAS_AMPLAS_PROMOCAO_H3_PADRAO = frozenset({
    "google", "meta", "microsoft", "apple", "openai", "amazon",
    "nvidia", "sony", "nintendo", "disney", "netflix", "samsung",
    "tesla", "gemini", "chatgpt", "claude", "copilot",
    "flamengo", "palmeiras", "corinthians", "sao paulo",
    "cruzeiro", "gremio", "internacional", "botafogo", "vasco",
    "santos", "atletico", "bahia", "fluminense", "real madrid", "barcelona",
})
_RE_ANAF_TIT_SUB = re.compile(
    r"\b(?:o|a|do|da|no|na|pelo|pela|ao|esse|essa|deste|desta|desse|dessa)\s+"
    r"(?:acordo|decisao|processo|multa|medida|caso|acao|projeto|contrato|sentenca)\b",
    re.I,
)


def _obter_marcas_amplas_promocao_h3():
    """Carrega marcas/clubes guarda-chuva configuráveis que não bastam sozinhos para prender uma `###` no `##`."""
    marcas = set(_MARCAS_AMPLAS_PROMOCAO_H3_PADRAO)
    try:
        extras = getattr(config, "CONSOLIDACAO_MARCAS_AMPLAS_PROMOCAO_H3", None) or ()
        if extras:
            # Quando configurado no config.json, usa exatamente a lista configurada + fallback vazio caso válida.
            configuradas = {
                _sem_acento_consolidacao(str(m or "")).lower().strip()
                for m in extras
                if str(m or "").strip()
            }
            if configuradas:
                return configuradas
    except Exception:
        pass
    return marcas


def _tokens_titulo_sem_marcas_amplas(titulo, marcas_amplas):
    """Remove marcas amplas (inclusive compostas como 'sao paulo') antes de extrair tokens de assunto real."""
    try:
        tit_norm = _sem_acento_consolidacao(str(titulo or "")).lower()
        for marca in sorted(marcas_amplas or (), key=len, reverse=True):
            if marca:
                tit_norm = re.sub(rf"\b{re.escape(marca)}\b", " ", tit_norm)
        return _tokens_distintivos_promocao_h3(tit_norm)
    except Exception:
        return _tokens_distintivos_promocao_h3(titulo)


_RE_SUBTITULO_IRMAO_PREMIACAO = re.compile(
    r"^\s*(?:winner|runner-up|honou?rable\s+mention|finalist|loser|best|worst|vencedor(?:a)?|vice(?:-campe[ãa]o)?)\s*:\s*\S",
    re.I,
)


def _eh_casca_generica_sem_contexto(titulo: str) -> bool:
    """Identifica cabeçalhos guarda-chuva puramente estruturais que não devem ser anexados como contexto `(Pai)`."""
    tn = _sem_acento_consolidacao(str(titulo or "")).lower().strip()
    tn = re.sub(r"\s+", " ", tn)
    if not tn:
        return True
    genericos = {
        "big picture", "the big picture", "global updates", "global and national updates",
        "national updates", "news", "top stories", "main stories", "headlines",
        "tour de headlines", "destaques", "principais noticias", "resumo", "resumo do dia",
        "giro", "notas", "briefs", "global briefs", "news briefs",
    }
    return tn in genericos or len(tn) > 58


def promover_subsecoes_desconexas(texto):
    """Promove subseções `###` de pautas independentes penduradas em `##` sem relação temática (0 tokens LLM)."""
    if not texto or not str(texto).strip() or "### " not in texto:
        return texto
    try:
        limiar = float(getattr(config, "CONSOLIDACAO_PROMOCAO_H3_LIMIAR_INTERSECAO", 0.15))
        fillers = _obter_fillers_promocao_h3()
        marcas_amplas = _obter_marcas_amplas_promocao_h3()
        secoes = _dividir_h2(str(texto))
        blocos_saida = []
        alterou = False

        for s in secoes:
            tit_pai = s.get("titulo")
            linhas_s = list(s.get("linhas") or [])
            if not tit_pai or _eh_secao_estrutural_preservar_h3(tit_pai):
                blocos_saida.append("\n".join(linhas_s).strip())
                continue

            intro_linhas, subs = _dividir_intro_e_subsecoes(linhas_s)
            if not subs:
                blocos_saida.append("\n".join(linhas_s).strip())
                continue

            intro_corpo = "\n".join(intro_linhas[1:]).strip()
            # Remove contexto parentético compartilhado no fim do título (ex.: '(Retrospectiva 2026: Destaques do Primeiro Trimestre)')
            # antes de medir interseção de assunto, evitando que seções irmãs ('Geopolítica...' vs 'Judiciário e Economia...') fiquem presas como ###.
            tit_pai_nucleo = re.sub(r"\s*\([^()\n]{4,80}\)\s*$", "", tit_pai).strip() or tit_pai
            pai_texto_base = f"{tit_pai_nucleo}\n{intro_corpo}".strip()
            pai_toks = _tokens_distintivos_promocao_h3(pai_texto_base)
            tit_pai_toks = _tokens_distintivos_promocao_h3(tit_pai_nucleo)
            tit_pai_sem_marca = _tokens_titulo_sem_marcas_amplas(tit_pai_nucleo, marcas_amplas)
            def _ent_somente_fillers(ent_txt):
                ent_n = _sem_acento_consolidacao(ent_txt).lower().strip()
                if not ent_n or ent_n in fillers:
                    return True
                toks_e = [
                    w for w in re.findall(r"[a-z0-9]{2,}", ent_n)
                    if w not in _STOPWORDS_TOPICO and w not in _STOPWORDS_GIRO_MANCHETE
                ]
                if not toks_e:
                    return True
                return all(w in fillers for w in toks_e)

            pai_ents = {
                _sem_acento_consolidacao(e).lower()
                for e in (_entidades_especificas_texto(pai_texto_base) | _ancoras_titulo_realinhar(tit_pai))
                if not _ent_somente_fillers(e)
            }

            subs_mantidas = []
            blocos_promovidos_objs = []
            bloco_promovido_ativo = None
            for sub in subs:
                tit_sub = sub.get("titulo") or ""
                corpo_sub_linhas = (sub.get("linhas") or [])[1:]
                corpo_sub_txt = "\n".join(corpo_sub_linhas).strip()

                if (
                    not tit_sub
                    or _eh_subsecao_analitica(tit_sub)
                    or _RE_EM_ALTA_BAIXA.match(f"### {tit_sub}")
                    or _RE_SECAO_GIRO_MANCHETES.match(tit_sub)
                    or re.search(
                        r"\b(?:do\s+[a-z]+\s+ao\s+[a-z]+\s+lugar|ranking|top\s+\d+|lideres|primeiros?\s+colocados?|posicoes)\b",
                        _sem_acento_consolidacao(tit_sub).lower(),
                    )
                ):
                    subs_mantidas.append(sub)
                    continue

                # Subtítulos irmãos de premiação/retrospectiva (ex.: '### Runner-up: Sovereignty' preso sob
                # '## Winner: AI Backlash' ou seção cujo parágrafo inicial abre com '**Winner:** ...') devem virar '##' próprios.
                pai_tem_winner_corpo = bool(re.search(r"(?:^|\n|\*\*)\s*Winner\s*:", intro_corpo, re.I))
                if _RE_SUBTITULO_IRMAO_PREMIACAO.match(tit_sub) and (
                    _RE_SUBTITULO_IRMAO_PREMIACAO.match(tit_pai) or pai_tem_winner_corpo
                ):
                    tit_prom_irmao = tit_sub
                    m_ctx_pai = re.search(r"\(([^()\n]{4,55})\)\s*$", tit_pai)
                    if m_ctx_pai and "(" not in tit_prom_irmao:
                        tit_prom_irmao = f"{tit_prom_irmao} ({m_ctx_pai.group(1).strip()})"
                    blocos_promovidos_objs.append({
                        "titulo": tit_prom_irmao,
                        "corpo_txt": corpo_sub_txt,
                        "toks": set(),
                        "ents": set(),
                        "ents_tit": set(),
                        "eh_guarda_chuva": False,
                        "subs_filhas": [],
                    })
                    bloco_promovido_ativo = None
                    alterou = True
                    logger.info(f"Saneamento: promovida subseção irmã '### {tit_sub}' para '## {tit_prom_irmao}'.")
                    continue

                tit_sub_nucleo = re.sub(r"\s*\([^()\n]{4,80}\)\s*$", "", tit_sub).strip() or tit_sub
                sub_tit_toks = _tokens_distintivos_promocao_h3(tit_sub_nucleo)
                # Identifica blocos temáticos de notas soltas (`### Tecnologia e Windows` ou `### A Year in Numbers` com >=2 bullets `- **Rótulo:** fato`).
                sujeitos_bullets_sub = []
                bullets_puros_sem_desc = 0
                for ln_b in corpo_sub_linhas:
                    m_sb = re.match(r"^\s*[-*•]\s+\*\*([^:*\n]{1,55}):\*\*\s+\S", ln_b)
                    if m_sb:
                        sujeitos_bullets_sub.append(_sem_acento_consolidacao(m_sb.group(1)).lower())
                    elif re.match(r"^\s*[-*•]\s+\*\*[^*\n]{2,60}\*\*\s*$", ln_b):
                        bullets_puros_sem_desc += 1
                eh_bloco_notas_bullets = len(sujeitos_bullets_sub) >= 2
                eh_quadro_numeros_independente = eh_bloco_notas_bullets and bool(
                    re.match(
                        r"^(?:(?:a\s+)?year\s+in\s+numbers|by\s+the\s+numbers|(?:o\s+)?ano\s+em\s+n[uú]meros)\b",
                        _sem_acento_consolidacao(tit_sub_nucleo).lower(),
                    )
                )

                # Preserva sublistas puras de nomes/jogos/itens (ex.: Top 10 da Steam) que pertencem ao ranking pai.
                if bullets_puros_sem_desc >= 2 and not eh_bloco_notas_bullets:
                    subs_mantidas.append(sub)
                    continue

                sub_tit_ents = {
                    _sem_acento_consolidacao(e).lower()
                    for e in _entidades_especificas_texto(tit_sub_nucleo)
                    if not _ent_somente_fillers(e)
                }
                # Um subtítulo não deve ser absorvido só porque um termo amplo genérico ficou em `sub_tit_toks`.
                if not eh_bloco_notas_bullets and not sub_tit_ents and len(tit_sub.split()) < 4:
                    subs_mantidas.append(sub)
                    continue
                if not eh_bloco_notas_bullets and (
                    len(tit_sub.split()) < 3
                    or (len(sub_tit_toks) < 2 and len(tit_sub.split()) < 4)
                ):
                    subs_mantidas.append(sub)
                    continue
                sub_norm_total = _sem_acento_consolidacao(f"{tit_sub}\n{corpo_sub_txt}").lower()
                if not eh_bloco_notas_bullets and not sub_tit_ents and re.search(
                    r"\b(?:o problema|a falha|a brecha|o caso|a medida|essa decisao|esse projeto|essa mudanca|o acordo)\b",
                    sub_norm_total,
                ):
                    subs_mantidas.append(sub)
                    continue

                inter_tit = sub_tit_toks & pai_toks
                ratio_tit = (len(inter_tit) / len(sub_tit_toks)) if sub_tit_toks else 0.0
                sujeitos_bullets_sem_overlap = eh_bloco_notas_bullets and not any(
                    (sb in pai_ents) or any(w in pai_toks for w in re.findall(r"[a-z0-9]{3,}", sb))
                    for sb in sujeitos_bullets_sub
                )
                pai_norm_base = _sem_acento_consolidacao(pai_texto_base).lower()
                ents_pai_no_filho = {
                    e for e in pai_ents
                    if len(e) >= 4 and re.search(rf"\b{re.escape(e)}\b", sub_norm_total)
                }
                ents_filho_no_pai = (sub_tit_ents & pai_ents) | {
                    e for e in sub_tit_ents
                    if len(e) >= 4 and re.search(rf"\b{re.escape(e)}\b", pai_norm_base)
                }
                tem_entidade_pai_no_filho = bool(ents_pai_no_filho)
                tem_entidade_filho_no_pai = bool(ents_filho_no_pai)

                prefixos_gc_h3 = [
                    _sem_acento_consolidacao(str(p)).lower().strip()
                    for p in (getattr(config, "CONSOLIDACAO_PREFIXOS_H3_GUARDA_CHUVA_PROMOVER", None) or ())
                    if str(p).strip()
                ]
                tit_sub_low_n = _sem_acento_consolidacao(tit_sub).lower()
                tit_pai_low_n = _sem_acento_consolidacao(tit_pai).lower()
                sub_eh_guarda_chuva = any(tit_sub_low_n.startswith(pf) for pf in prefixos_gc_h3 if pf)
                pai_eh_guarda_chuva = any(tit_pai_low_n.startswith(pf) for pf in prefixos_gc_h3 if pf)

                # Quando já há um ### recém-promovido nesta mesma seção, só anexa se NÃO houver conflito de
                # entidade própria (ex.: nunca aninha Liverpool/Chelsea sob Arsenal ou Manchester City sob Richarlison).
                if bloco_promovido_ativo is not None and not eh_bloco_notas_bullets:
                    def _ents_conflito_titulo(tit_raw, ents_set):
                        pals_raw = re.findall(r"[A-Za-zÀ-ÿ0-9]+", str(tit_raw or ""))
                        prim_norm = _sem_acento_consolidacao(pals_raw[0]).lower() if pals_raw else ""
                        resto_norm = {
                            _sem_acento_consolidacao(w).lower()
                            for w in pals_raw[1:]
                        }
                        out = set()
                        for e in (ents_set or ()):
                            if not e:
                                continue
                            if " " in e or e in marcas_amplas or e != prim_norm or e in resto_norm:
                                out.add(e)
                        return out

                    ativo_ents_tit = bloco_promovido_ativo.get("ents_tit") or set()
                    ativo_gc = bool(bloco_promovido_ativo.get("eh_guarda_chuva"))
                    sub_ents_conf = _ents_conflito_titulo(tit_sub, sub_tit_ents)
                    ativo_ents_conf = _ents_conflito_titulo(bloco_promovido_ativo["titulo"], ativo_ents_tit)
                    conflito_ent_tit = (
                        not ativo_gc
                        and bool(sub_ents_conf)
                        and bool(ativo_ents_conf)
                        and not (sub_ents_conf & ativo_ents_conf)
                    )
                    inter_ativo_toks = sub_tit_toks & bloco_promovido_ativo["toks"]
                    ents_ativo = {
                        e for e in bloco_promovido_ativo["ents"]
                        if len(e) >= 4 and re.search(rf"\b{re.escape(e)}\b", sub_norm_total)
                    } | (sub_tit_ents & bloco_promovido_ativo["ents"])
                    ratio_ativo = len(inter_ativo_toks) / max(1, len(sub_tit_toks))
                    pode_anexar_no_ativo = (
                        ativo_gc
                        or (bool(sub_ents_conf & ativo_ents_conf) if sub_ents_conf else True)
                    )
                    if (
                        not conflito_ent_tit
                        and pode_anexar_no_ativo
                        and (inter_ativo_toks or ents_ativo or ativo_gc)
                        and not tem_entidade_filho_no_pai
                        and not tem_entidade_pai_no_filho
                        and (ativo_gc or ratio_ativo > ratio_tit or ratio_tit < limiar)
                    ):
                        # Um ### guarda-chuva não deve ser absorvido dentro de outro clube específico; apenas dentro de outro guarda-chuva.
                        if not (sub_eh_guarda_chuva and not ativo_gc):
                            bloco_promovido_ativo["subs_filhas"].append(sub)
                            bloco_promovido_ativo["toks"] |= _tokens_distintivos_promocao_h3(f"{tit_sub}\n{corpo_sub_txt}")
                            bloco_promovido_ativo["ents"] |= sub_tit_ents
                            alterou = True
                            logger.info(
                                f"Hierarquia: subseção '### {tit_sub}' anexada ao bloco promovido "
                                f"'## {bloco_promovido_ativo['titulo']}' (em vez de '## {tit_pai}')."
                            )
                            continue

                # Empresas/clubes guarda-chuva geram matérias independentes no mesmo dia que o LLM aninha por coincidência de marca ou menção cruzada entre clubes.
                # Se a subseção tem corpo de matéria própria e todo vínculo entre títulos/entidades cruzadas se restringe a marcas amplas (+ stopwords de domínio), promove para ##.
                paragrafos_sub = [
                    p.strip()
                    for p in re.split(r"\n\s*\n", corpo_sub_txt)
                    if p.strip()
                    and not p.lstrip().startswith(">")
                    and not re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", p)
                ]
                linhas_nv = [ln.strip() for ln in corpo_sub_linhas if ln.strip() and not ln.lstrip().startswith(">")]
                linhas_bl = [ln for ln in linhas_nv if re.match(r"^(?:[-*•]|\d+[.)])\s+", ln)]
                eh_lista_predominante = bool(linhas_nv) and (len(linhas_bl) / len(linhas_nv) >= 0.6)
                eh_corpo_materia_propria = (not eh_lista_predominante) and (
                    len(paragrafos_sub) >= 2 or len(corpo_sub_txt) >= 350
                )
                inter_titulos_bruta = sub_tit_toks & tit_pai_toks
                sub_tit_sem_marca = _tokens_titulo_sem_marcas_amplas(tit_sub_nucleo, marcas_amplas)
                inter_assunto_real = sub_tit_sem_marca & tit_pai_sem_marca
                tit_sub_norm = _sem_acento_consolidacao(tit_sub_nucleo).lower()
                ents_cruzadas = ents_pai_no_filho | ents_filho_no_pai
                vinculo_so_marca_ampla = bool(inter_titulos_bruta) or (
                    bool(ents_cruzadas) and all(e in marcas_amplas for e in ents_cruzadas)
                )
                promover_por_marca_ampla = (
                    eh_corpo_materia_propria
                    and vinculo_so_marca_ampla
                    and not inter_assunto_real
                    and not _RE_ANAF_TIT_SUB.search(tit_sub_norm)
                )

                # Promove ### guarda-chuva/panorama (ex.: Mercado da Premier League) preso sob sujeito específico (ex.: Richarlison).
                promover_guarda_chuva = sub_eh_guarda_chuva and not pai_eh_guarda_chuva
                # Promove tanto ### narrativo desconexo quanto ### de bloco de notas em bullets solto dentro de matéria ##, quadro anual em números ou pauta própria ligada só por marca ampla.
                deve_promover = (
                    promover_guarda_chuva
                    or eh_quadro_numeros_independente
                    or (ratio_tit < limiar and not tem_entidade_filho_no_pai and not tem_entidade_pai_no_filho)
                    or (eh_bloco_notas_bullets and ratio_tit < limiar and sujeitos_bullets_sem_overlap and not tem_entidade_filho_no_pai)
                    or promover_por_marca_ampla
                )
                if deve_promover:
                    alterou = True
                    if promover_por_marca_ampla:
                        marcas_log = sorted(inter_titulos_bruta | (ents_cruzadas & marcas_amplas))
                        logger.info(
                            f"Hierarquia: promovida '### {tit_sub}' sob '## {tit_pai}' para seção '##' independente "
                            f"(marca_ampla={marcas_log}, interseção_assunto=0)."
                        )
                    else:
                        logger.info(
                            f"Hierarquia: promovida '### {tit_sub}' sob '## {tit_pai}' para seção '##' independente "
                            f"(interseção={ratio_tit:.2f})."
                        )
                    sub_corpo_toks = _tokens_distintivos_promocao_h3(f"{tit_sub}\n{corpo_sub_txt}")
                    sub_corpo_ents = {
                        _sem_acento_consolidacao(e).lower()
                        for e in (_entidades_especificas_texto(f"{tit_sub}\n{corpo_sub_txt}") | _ancoras_titulo_realinhar(tit_sub))
                        if _sem_acento_consolidacao(e).lower() not in fillers
                    }
                    bloco_novo = {
                        "titulo": tit_sub,
                        "corpo_txt": corpo_sub_txt,
                        "toks": sub_corpo_toks,
                        "ents": sub_corpo_ents,
                        "ents_tit": set(sub_tit_ents),
                        "eh_guarda_chuva": bool(sub_eh_guarda_chuva),
                        "subs_filhas": [],
                    }
                    blocos_promovidos_objs.append(bloco_novo)
                    bloco_promovido_ativo = bloco_novo
                else:
                    subs_mantidas.append(sub)
                    if tem_entidade_filho_no_pai or tem_entidade_pai_no_filho or ratio_tit >= limiar:
                        bloco_promovido_ativo = None

            blocos_promovidos = []
            for bp in blocos_promovidos_objs:
                bp_lns = [f"## {bp['titulo']}"]
                if bp["corpo_txt"]:
                    bp_lns.extend(["", bp["corpo_txt"]])
                for sf in bp["subs_filhas"]:
                    sf_corpo = "\n".join((sf.get("linhas") or [])[1:]).strip()
                    bp_lns.extend(["", f"### {sf['titulo']}"])
                    if sf_corpo:
                        bp_lns.extend(["", sf_corpo])
                blocos_promovidos.append("\n".join(bp_lns).strip())

            # Se sobrou apenas 1 subseção ### órfã sem texto introdutório antes dela e no mesmo assunto do ## pai, colapsa a hierarquia redundante.
            intro_sem_meta = [
                ln for ln in intro_linhas[1:]
                if ln.strip() and not ln.lstrip().startswith(">")
            ]
            colapsou_h3_unico = False
            if len(subs_mantidas) == 1 and not intro_sem_meta:
                sub_unico = subs_mantidas[0]
                tit_sub_u = (sub_unico.get("titulo") or "").strip()
                eh_estrutural_u = (
                    not tit_sub_u
                    or _eh_subsecao_analitica(tit_sub_u)
                    or _RE_EM_ALTA_BAIXA.match(f"### {tit_sub_u}")
                    or _RE_SECAO_GIRO_MANCHETES.match(tit_sub_u)
                    or bool(
                        re.search(
                            r"\b(?:do\s+[a-z]+\s+ao\s+[a-z]+\s+lugar|ranking|top\s+\d+|lideres|primeiros?\s+colocados?|posicoes)\b",
                            _sem_acento_consolidacao(tit_sub_u).lower(),
                        )
                    )
                )
                if not eh_estrutural_u:
                    sub_u_toks = _tokens_distintivos_promocao_h3(tit_sub_u)
                    sub_u_ents = {
                        _sem_acento_consolidacao(e).lower()
                        for e in _entidades_especificas_texto(tit_sub_u)
                        if _sem_acento_consolidacao(e).lower() not in _FILLERS_PROMOCAO_H3
                    }
                    if (sub_u_toks & pai_toks) or (sub_u_ents & pai_ents):
                        tit_final = (
                            tit_sub_u
                            if (blocos_promovidos or len(tit_sub_u) >= len(tit_pai))
                            else tit_pai
                        )
                        meta_intro = [ln for ln in intro_linhas[1:] if ln.lstrip().startswith(">")]
                        sec_colapsada_lns = [f"## {tit_final}"]
                        if meta_intro:
                            sec_colapsada_lns.extend(["", *meta_intro])
                        corpo_unico_lns = sub_unico["linhas"][1:] if len(sub_unico["linhas"]) > 1 else []
                        if corpo_unico_lns:
                            sec_colapsada_lns.extend(["", *corpo_unico_lns])
                        blocos_saida.append("\n".join(sec_colapsada_lns).strip())
                        blocos_saida.extend(blocos_promovidos)
                        alterou = True
                        colapsou_h3_unico = True
                        logger.info(
                            f"Hierarquia: colapsada subseção única redundante '### {tit_sub_u}' "
                            f"sob '## {tit_pai}' (título final: '## {tit_final}')."
                        )

            if colapsou_h3_unico:
                continue

            if not blocos_promovidos:
                blocos_saida.append("\n".join(linhas_s).strip())
                continue

            sec_pai_lns = list(intro_linhas)
            for sub_ok in subs_mantidas:
                sec_pai_lns.extend(["", f"### {sub_ok['titulo']}", ""] + (sub_ok["linhas"][1:] if len(sub_ok["linhas"]) > 1 else []))
            pai_str = "\n".join(sec_pai_lns).strip()
            if pai_str:
                blocos_saida.append(pai_str)
            blocos_saida.extend(blocos_promovidos)

        if not alterou:
            return texto
        return re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocos_saida if b.strip())).strip()
    except Exception as exc:
        logger.warning(f"Erro ao promover subseções desconexas (fail-open): {exc}")
        return texto


def unificar_secoes_giro_duplicadas(texto):
    """Consolida múltiplas seções de Giro (`## Giro Rápido` + `## Giro de Notícias`) em uma única seção sem perder notas."""
    info = {"unificadas": 0, "titulos": []}
    if not texto or not str(texto).strip():
        return texto, info

    try:
        secoes = _dividir_h2(texto)
        idxs_giro = [
            i for i, s in enumerate(secoes)
            if s.get("titulo") and _RE_SECAO_GIRO_MANCHETES.match(s["titulo"].strip())
        ]
        if len(idxs_giro) < 2:
            return texto, info

        tits_giro = [secoes[i]["titulo"].strip() for i in idxs_giro]
        info["unificadas"] = len(idxs_giro) - 1
        info["titulos"] = tits_giro

        # Prioriza títulos canônicos padrão se já presentes na lista.
        titulo_canon = next(
            (t for t in tits_giro if t.lower() in ("giro rápido", "quick picks")),
            tits_giro[0],
        )

        subs_ordenadas = []  # lista de dicts {"titulo": str, "chave": str, "linhas": list[str]}
        subs_mapa = {}
        rabo_final = []

        for idx_g in idxs_giro:
            sec_g = secoes[idx_g]
            conteudo, rabo = _separar_rabo(sec_g["linhas"][1:])
            if rabo and not rabo_final:
                rabo_final = list(rabo)
            _, subs_g = _dividir_blocos_com_h3("\n".join(conteudo))
            for sub in subs_g:
                t_sub = (sub.get("titulo") or "").strip()
                if not t_sub:
                    continue
                ch_sub = _norm_titulo_chave(t_sub)
                linhas_sub = [l for l in (sub.get("linhas") or []) if l.strip()]
                if not linhas_sub:
                    continue
                if ch_sub in subs_mapa:
                    dest = subs_mapa[ch_sub]
                    novas = _mesclar_bullets_sem_duplicar([f"### {dest['titulo']}", *dest["linhas"]], linhas_sub)
                    dest["linhas"].extend(novas)
                else:
                    item_sub = {"titulo": t_sub, "chave": ch_sub, "linhas": linhas_sub}
                    subs_mapa[ch_sub] = item_sub
                    subs_ordenadas.append(item_sub)

        # Reconstrói corretamente caso a introdução da 2ª seção tenha sido mesclada acima:
        intro_linhas_finais = []
        for idx_g in idxs_giro:
            conteudo_g, _ = _separar_rabo(secoes[idx_g]["linhas"][1:])
            intro_g, _ = _dividir_blocos_com_h3("\n".join(conteudo_g))
            if not intro_g or not intro_g.strip():
                continue
            cand_lns = [l for l in intro_g.strip().splitlines() if l.strip()]
            if not intro_linhas_finais:
                intro_linhas_finais.extend(cand_lns)
            else:
                novas_intro = _mesclar_bullets_sem_duplicar(
                    [f"## {titulo_canon}", *intro_linhas_finais],
                    cand_lns,
                )
                intro_linhas_finais.extend(novas_intro)

        bloco_giro_unif = [f"## {titulo_canon}"]
        if intro_linhas_finais:
            bloco_giro_unif.extend(["", *intro_linhas_finais])
        for item_sub in subs_ordenadas:
            bloco_giro_unif.extend(["", f"### {item_sub['titulo']}", "", *item_sub["linhas"]])
        bloco_giro_unif.extend(rabo_final)

        primeiro_idx = idxs_giro[0]
        set_secundarios = set(idxs_giro[1:])
        novos_blocos = []
        for i, s in enumerate(secoes):
            if i == primeiro_idx:
                novos_blocos.append("\n".join(bloco_giro_unif).strip())
            elif i in set_secundarios:
                continue
            else:
                txt_s = "\n".join(s["linhas"]).strip()
                if txt_s:
                    novos_blocos.append(txt_s)

        junto = re.sub(r"\n{3,}", "\n\n", "\n\n".join(novos_blocos).strip())
        norm_out, _ = normalizar_e_deduplicar_giro(junto)
        return norm_out, info
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Erro ao unificar seções de Giro duplicadas (fail-open): {escape(str(exc))}[/yellow]")
        return texto, {"unificadas": 0, "titulos": []}


def _compilar_padroes_config(lista_padroes):
    """Compila regexes vindas do config.json com fallback seguro caso algum padrão seja inválido."""
    compilados = []
    for padrao in (lista_padroes or []):
        if not padrao or not str(padrao).strip():
            continue
        try:
            compilados.append(re.compile(str(padrao), re.I))
        except re.error as exc:
            logger.warning(f"Regex inválida em consolidacao config ({padrao}): {exc}")
    return compilados


def eh_texto_metatexto_placeholder(corpo):
    """Detecta se o corpo contém apenas meta-texto editorial placeholder sem fatos reais."""
    try:
        linhas = [ln.strip() for ln in str(corpo or "").splitlines() if ln.strip() and ln.strip() != "---"]
        if not linhas:
            return False
        padroes = _compilar_padroes_config(getattr(config, "CONSOLIDACAO_PADROES_METATEXTO", None))
        if not padroes:
            return False
        for ln in linhas:
            ln_limpa = re.sub(r"^[*_`\"']+|[*_`\"']+$", "", ln).strip()
            if not any(rx.search(ln_limpa) for rx in padroes):
                return False
        return True
    except Exception:
        return False


def remover_secoes_metatexto_e_vazias(texto):
    """Remove frases de meta-texto placeholder e descarta seções `##`/`###` que ficarem vazias."""
    if not texto or not str(texto).strip():
        return texto
    try:
        padroes = _compilar_padroes_config(getattr(config, "CONSOLIDACAO_PADROES_METATEXTO", None))
        if padroes:
            linhas_limpas = []
            removidas_meta = 0
            for ln in str(texto).splitlines():
                st = ln.strip()
                if st and not st.startswith("#"):
                    st_norm = re.sub(r"^[*_`\"']+|[*_`\"']+$", "", st).strip()
                    if any(rx.search(st_norm) for rx in padroes):
                        removidas_meta += 1
                        continue
                linhas_limpas.append(ln)
            if removidas_meta:
                logger.info(f"Saneamento: removida(s) {removidas_meta} linha(s) de meta-texto placeholder.")
            texto_sem_meta = "\n".join(linhas_limpas)
        else:
            texto_sem_meta = str(texto)
        return remover_secoes_vazias(texto_sem_meta)
    except Exception as exc:
        logger.warning(f"Erro ao remover meta-texto e seções vazias (fail-open): {exc}")
        return remover_secoes_vazias(texto)


def eh_bullet_oco_sem_fato(linha):
    """Detecta bullets de chamada vazia ('Confira...', 'Veja...') sem dado numérico ou fato concreto."""
    try:
        if not re.match(r"^\s*[-*•]\s+", str(linha or "")):
            return False
        conteudo = re.sub(r"^\s*[-*•]\s+", "", str(linha)).strip()
        # Remove prefixo de rótulo em negrito caso exista (ex.: '- **Lista:** Veja no link')
        conteudo_sem_rot = re.sub(r"^\*{0,2}[^:*\n]{2,40}:\*{0,2}\s*", "", conteudo).strip()
        alvo = re.sub(r"[*_`]+", "", conteudo_sem_rot or conteudo).strip()
        if not alvo:
            return True
        padroes = _compilar_padroes_config(getattr(config, "CONSOLIDACAO_PADROES_BULLETS_OCOS", None))
        if not padroes or not any(rx.search(alvo) for rx in padroes):
            return False
        # Preserva apenas se houver números concretos de fato (descartando anos ou contagem genérica de lista '24 categorias').
        alvo_num = re.sub(r"\b\d+\s+(?:categorias?|itens?|previs[õo]es|motivos?|dicas?|coisas?)\b", " ", alvo, flags=re.I)
        alvo_num = re.sub(r"\b(?:19|20)\d{2}\b", " ", alvo_num)
        if re.search(r"\d", alvo_num):
            return False
        return len(alvo) <= 240
    except Exception:
        return False


def eh_secao_clickbait_ou_lista_vazia(titulo, corpo):
    """Detecta seções/subseções clickbait sem produto nomeado ou de lista que promete N itens sem listar nenhum."""
    try:
        corpo_str = str(corpo or "").strip()
        if not corpo_str or len(corpo_str) > 520:
            return False, ""
        padroes_cb = _compilar_padroes_config(
            getattr(config, "CONSOLIDACAO_PADROES_CLICKBAIT_SEM_SUJEITO", None)
        )
        if padroes_cb and any(rx.search(corpo_str) for rx in padroes_cb):
            return True, "clickbait_sem_sujeito"

        padroes_lv = _compilar_padroes_config(
            getattr(config, "CONSOLIDACAO_PADROES_LISTA_VAZIA", None)
        )
        tem_item_lista = any(
            re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", ln)
            for ln in corpo_str.splitlines()
        )
        if not tem_item_lista and padroes_lv and any(rx.search(corpo_str) for rx in padroes_lv):
            return True, "lista_vazia"
        return False, ""
    except Exception:
        return False, ""


def encontrar_secoes_clickbait_e_listas_vazias(texto):
    """Lista títulos `##`/`###` que sejam clickbait sem sujeito ou listas vazias sem itens concretos."""
    if not texto or not str(texto).strip():
        return []
    try:
        achados = []
        for s in _dividir_h2(str(texto)):
            tit_h2 = s.get("titulo") or ""
            if not tit_h2:
                continue
            intro_txt, subs = _dividir_blocos_com_h3("\n".join((s.get("linhas") or [])[1:]))
            if not subs:
                bloq, _ = eh_secao_clickbait_ou_lista_vazia(tit_h2, intro_txt)
                if bloq:
                    achados.append(tit_h2)
                continue
            for sub in subs:
                tit_h3 = sub.get("titulo") or ""
                corpo_h3 = "\n".join(sub.get("linhas") or []).strip()
                bloq_h3, _ = eh_secao_clickbait_ou_lista_vazia(tit_h3, corpo_h3)
                if bloq_h3:
                    achados.append(tit_h3 or tit_h2)
        return achados
    except Exception:
        return []


def remover_secoes_clickbait_e_listas_vazias(texto):
    """Remove seções `##` e subseções `###` identificadas como clickbait sem sujeito ou listas vazias."""
    if not texto or not str(texto).strip():
        return texto
    try:
        secoes = _dividir_h2(str(texto))
        novas = []
        alterou = False
        for s in secoes:
            tit_h2 = s.get("titulo")
            linhas_s = list(s.get("linhas") or [])
            if not tit_h2:
                novas.append("\n".join(linhas_s))
                continue
            intro_txt, subs = _dividir_blocos_com_h3("\n".join(linhas_s[1:]))
            if not subs:
                bloq, motivo = eh_secao_clickbait_ou_lista_vazia(tit_h2, intro_txt)
                if bloq:
                    alterou = True
                    logger.info(f"Saneamento: removida seção '{tit_h2}' ({motivo}).")
                    continue
                novas.append("\n".join(linhas_s))
                continue

            subs_mantidas = []
            for sub in subs:
                tit_h3 = sub.get("titulo") or ""
                corpo_h3 = "\n".join(sub.get("linhas") or []).strip()
                bloq_h3, motivo_h3 = eh_secao_clickbait_ou_lista_vazia(tit_h3, corpo_h3)
                if bloq_h3:
                    alterou = True
                    logger.info(f"Saneamento: removida subseção '### {tit_h3}' ({motivo_h3}).")
                    continue
                subs_mantidas.append(sub)

            if len(subs_mantidas) == len(subs):
                novas.append("\n".join(linhas_s))
                continue

            partes_sec = [f"## {tit_h2}"]
            if intro_txt and intro_txt.strip():
                partes_sec.extend(["", intro_txt.strip()])
            for sub_ok in subs_mantidas:
                corpo_ok = "\n".join(sub_ok.get("linhas") or []).strip()
                partes_sec.extend(["", f"### {sub_ok.get('titulo', '')}", "", corpo_ok])
            if len(partes_sec) > 1:
                novas.append("\n".join(partes_sec).strip())

        if not alterou:
            return texto
        return remover_secoes_vazias(re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in novas if b.strip())).strip())
    except Exception as exc:
        logger.warning(f"Erro ao remover seções clickbait/listas vazias (fail-open): {exc}")
        return texto


def filtrar_bullets_ocos_sem_fato(texto):
    """Remove bullets ocos de link/chamada que não agregam fatos ao áudio e limpa seções esvaziadas."""
    if not texto or not str(texto).strip():
        return texto
    try:
        linhas_out = []
        removidos = 0
        for ln in str(texto).splitlines():
            if eh_bullet_oco_sem_fato(ln):
                removidos += 1
                continue
            linhas_out.append(ln)
        saida = re.sub(r"\n{3,}", "\n\n", "\n".join(linhas_out)).strip()
        if removidos:
            logger.info(f"Saneamento: removido(s) {removidos} bullet(s) oco(s) sem fato concreto.")
            saida, _ = remover_subsecoes_h3_vazias_ou_duplicadas(saida)
            saida = remover_secoes_vazias(saida)
        return re.sub(r"\n{3,}", "\n\n", saida).strip()
    except Exception as exc:
        logger.warning(f"Erro ao filtrar bullets ocos (fail-open): {exc}")
        return texto


_RE_PODCAST_ATUACAO_TERCEIRO = re.compile(
    r"^(?:O|No|Em)\s+(?:podcast|programa|quadro|canal|v[íi]deo)\s+[^,.:;\n]{2,55}?\s+"
    r"(?:destacou|analisou|comentou|abordou|citou)\s+a\s+atua[çc][ãa]o\s+de\s+"
    r"([A-ZÀ-Ý][^,.;:\n]{2,45}?)\s+"
    r"(na\s+vit[óo]ria\b|no\s+empate\b|na\s+derrota\b|em\s+campo\b|contra\b)(.*)$",
    re.I,
)
_PADROES_PODCAST_TERCEIRO_PADRAO = (
    r"^(?:O|No|Em|Segundo\s+o|De\s+acordo\s+com\s+o)\s+(?:podcast|programa|quadro|canal|v[íi]deo)\s+"
    r"[^,.:;\n]{2,55}?\s+(?:destacou|analisou|comentou|abordou|citou|apontou|avaliou|debateu)\s+(?:que\s+|como\s+)?",
    r"^(?:No|Em)\s+(?:podcast|programa|quadro|epis[óo]dio)\s+[^,.:;\n]{2,55}?,\s*",
)


def limpar_atribuicao_podcasts_terceiros(texto):
    """Remove atribuições promocionais a podcasts/programas terceiros preservando o fato direto."""
    if not texto or not str(texto).strip():
        return texto
    try:
        rxs = _compilar_padroes_config(
            getattr(config, "CONSOLIDACAO_PADROES_ATRIBUICAO_PODCAST_TERCEIROS", None)
            or _PADROES_PODCAST_TERCEIRO_PADRAO
        )
        linhas_out = []
        em_codigo = False
        removidos = 0
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                linhas_out.append(ln)
                continue
            if em_codigo or not st or st.startswith(("#", ">")):
                linhas_out.append(ln)
                continue

            prefixo_bul = ""
            resto = ln
            m_bul = re.match(r"^(\s*[-*•]\s+)(.+)$", ln)
            if m_bul:
                prefixo_bul, resto = m_bul.group(1), m_bul.group(2)

            prefixo_neg = ""
            m_neg = re.match(r"^(\*{2}[^*\n]{1,50}:\*{2}\s+)(.+)$", resto)
            if m_neg:
                prefixo_neg, resto = m_neg.group(1), m_neg.group(2)

            novo_corpo = resto
            m_at = _RE_PODCAST_ATUACAO_TERCEIRO.match(novo_corpo.strip())
            if m_at:
                # Por quê: reescreve 'O podcast X destacou a atuação de Jogador na vitória...' em sujeito + ação diretos.
                jogador = m_at.group(1).strip()
                loc = m_at.group(2)
                cauda = m_at.group(3)
                novo_corpo = f"{jogador} comandou a vitória{cauda}" if loc.lower().startswith("na vit") else f"{jogador} se destacou {loc}{cauda}"
            else:
                for rx in rxs:
                    if rx.match(novo_corpo):
                        novo_corpo = rx.sub("", novo_corpo, count=1).lstrip(" ,:-")
                        if novo_corpo and novo_corpo[0].islower():
                            novo_corpo = novo_corpo[0].upper() + novo_corpo[1:]
                        break

            if novo_corpo != resto and novo_corpo.strip():
                removidos += 1
                linhas_out.append(f"{prefixo_bul}{prefixo_neg}{novo_corpo}")
            else:
                linhas_out.append(ln)

        if not removidos:
            return texto
        logger.info(f"Saneamento: removida(s) {removidos} atribuição(ões) a podcast/programa de terceiros.")
        return "\n".join(linhas_out)
    except Exception as exc:
        logger.warning(f"Erro ao limpar atribuições a podcasts terceiros (fail-open): {exc}")
        return texto


def _obter_expressoes_reduplicadas_permitidas_norm():
    lista = getattr(config, "CONSOLIDACAO_EXPRESSOES_REDUPLICADAS_PERMITIDAS", None) or ()
    return {
        re.sub(r"\s+", " ", _sem_acento_consolidacao(str(item)).lower()).strip()
        for item in lista
        if str(item).strip()
    }


def corrigir_titulos_gaguejados(texto):
    """Elimina gagueira léxica imediata em títulos `##`/`###`, preservando expressões idiomáticas permitidas."""
    if not texto or not str(texto).strip():
        return texto
    try:
        permitidas = _obter_expressoes_reduplicadas_permitidas_norm()

        def _subst_rep(m):
            palavra = m.group(1)
            par_norm = re.sub(r"\s+", " ", _sem_acento_consolidacao(f"{palavra} {palavra}").lower()).strip()
            if par_norm in permitidas:
                return m.group(0)
            return palavra

        linhas_out = []
        alterou = False
        for ln in str(texto).splitlines():
            m_h = re.match(r"^(\s*#{2,3}\s+)(.+)$", ln)
            if not m_h:
                linhas_out.append(ln)
                continue
            pref, tit = m_h.group(1), m_h.group(2)
            tit_cor = re.sub(
                r"\b([A-Za-zÀ-ÿ]{3,})\s+e\s+\1\b",
                _subst_rep,
                tit,
                flags=re.I,
            )
            tit_cor = re.sub(
                r"\b([A-Za-zÀ-ÿ]{1,})\s+\1\b",
                _subst_rep,
                tit_cor,
                flags=re.I,
            )
            if tit_cor != tit:
                alterou = True
                logger.info(f"Higiene de título: corrigido '{tit.strip()}' -> '{tit_cor.strip()}'.")
            linhas_out.append(f"{pref}{tit_cor}")
        return "\n".join(linhas_out) if alterou else texto
    except Exception:
        return texto


def encontrar_titulos_newsletter_vazados(texto):
    """Detecta títulos `##`/`###` que são apenas cabeçalhos crus de newsletter/edição (ex.: 'NIGHT #372')."""
    if not texto or not str(texto).strip():
        return []
    try:
        padroes = _compilar_padroes_config(
            getattr(config, "CONSOLIDACAO_PADROES_TITULO_NEWSLETTER_VAZADO", None)
        )
        if not padroes:
            return []
        achados = []
        for ln in str(texto).splitlines():
            m_h = re.match(r"^\s*#{2,3}\s+(.+)$", ln)
            if not m_h:
                continue
            tit = m_h.group(1).strip()
            if any(rx.match(tit) for rx in padroes):
                achados.append(tit)
        return achados
    except Exception:
        return []


_TITULOS_COLUNA_NEWSLETTER_PADRAO = (
    "Pensei no chuveiro",
    "Hoje eu aprendi",
    "Pra pensar",
    "Para pensar",
    "Drops",
    "Rapidinhos",
    "Leitura rápida",
    "Leitura rapida",
    "Tour de Headlines",
    "Headlines",
    "Resumo do Dia",
)


def _obter_colunas_newsletter_proibidas_norm():
    lista_cfg = getattr(config, "CONSOLIDACAO_TITULOS_COLUNA_NEWSLETTER_PROIBIDOS", None) or _TITULOS_COLUNA_NEWSLETTER_PADRAO
    return {
        re.sub(r"\s+", " ", _sem_acento_consolidacao(str(c)).lower()).strip(" .:-—?!")
        for c in lista_cfg
        if str(c).strip()
    }


def _obter_colunas_newsletter_permitidas_norm(programa=""):
    mapa = getattr(config, "CONSOLIDACAO_COLUNAS_NEWSLETTER_PERMITIDAS", None)
    if not isinstance(mapa, dict) or not mapa:
        return set()
    chaves = ["*"]
    prog_norm = _sem_acento_consolidacao(str(programa or "")).lower().strip()
    if prog_norm:
        for k in mapa:
            if _sem_acento_consolidacao(str(k)).lower().strip() == prog_norm:
                chaves.append(k)
    out = set()
    for k in chaves:
        for item in (mapa.get(k) or ()):
            if str(item).strip():
                norm = re.sub(r"\s+", " ", _sem_acento_consolidacao(str(item)).lower()).strip(" .:-—?!")
                if norm:
                    out.add(norm)
    return out


def _titulo_eh_coluna_newsletter_proibida(titulo_raw, programa=""):
    colunas_norm = _obter_colunas_newsletter_proibidas_norm()
    if not colunas_norm:
        return False
    tit_norm = re.sub(r"\s*(?:[ts]\d+\s+)?#\d+\s*$", "", _sem_acento_consolidacao(str(titulo_raw or "")).lower())
    tit_norm = re.sub(r"\s+", " ", tit_norm).strip(" .:-—?!")
    if tit_norm in _obter_colunas_newsletter_permitidas_norm(programa=programa):
        return False
    return tit_norm in colunas_norm


def encontrar_titulos_coluna_newsletter(texto, programa=""):
    """Detecta títulos `##` que repetem nome genérico de coluna/quadro da newsletter em vez de manchete factual."""
    if not texto or not str(texto).strip():
        return []
    try:
        if not _obter_colunas_newsletter_proibidas_norm():
            return []
        achados = []
        for ln in str(texto).splitlines():
            m_h = re.match(r"^\s*##\s+(.+)$", ln)
            if not m_h:
                continue
            tit_raw = m_h.group(1).strip()
            if _titulo_eh_coluna_newsletter_proibida(tit_raw, programa=programa):
                achados.append(tit_raw)
        return achados
    except Exception as exc:
        logger.debug(f"[Consolidação] Verificação titulo_coluna_newsletter ignorada: {exc}")
        return []


def remover_wrappers_coluna_newsletter(texto, programa=""):
    """Remove `##` genéricos de coluna/wrapper (ex.: `## Tour de Headlines`) promovendo seus `###` para `##`."""
    if not texto or not str(texto).strip() or "### " not in texto:
        return texto
    try:
        secoes = _dividir_h2(str(texto))
        blocos_saida = []
        alterou = False
        for s in secoes:
            tit = (s.get("titulo") or "").strip()
            linhas_s = list(s.get("linhas") or [])
            if not tit or not _titulo_eh_coluna_newsletter_proibida(tit, programa=programa):
                blocos_saida.append("\n".join(linhas_s).strip())
                continue

            intro_linhas, subs = _dividir_intro_e_subsecoes(linhas_s)
            intro_real = [ln for ln in intro_linhas[1:] if ln.strip() and not ln.lstrip().startswith(">")]
            if not subs or intro_real:
                blocos_saida.append("\n".join(linhas_s).strip())
                continue

            # Por quê: quando o `##` proibido atua só como contêiner de `###` completos, eliminamos o wrapper promovendo cada subtópico para `##`.
            alterou = True
            for sub in subs:
                tit_sub = (sub.get("titulo") or "").strip()
                corpo_sub = "\n".join((sub.get("linhas") or [])[1:]).strip()
                if tit_sub:
                    blocos_saida.append(f"## {tit_sub}\n\n{corpo_sub}".strip() if corpo_sub else f"## {tit_sub}")
            logger.info(
                f"Hierarquia: removido wrapper de coluna '{tit}' e promovida(s) {len(subs)} subseção(ões) ### para ##."
            )

        if not alterou:
            return texto
        return re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocos_saida if b.strip())).strip()
    except Exception as exc:
        logger.warning(f"Erro ao remover wrappers de coluna de newsletter (fail-open): {exc}")
        return texto


_RE_SECAO_QUIZ_TITULO = re.compile(
    r"^(?:quiz|curiosidade(?:\s+do\s+dia)?|game\s+do|trivia|desafio|adivinhe|verdadeiro\s+ou\s+falso)\b|\bquiz\b",
    re.I,
)
_PADROES_QUIZ_VISUAL_PADRAO = (
    r"imagem\s+gerada",
    r"qual\s+[ée]\s+a\s+imagem",
    r"qual\s+imagem\s+[ée]",
    r"imagem\s+[1234a-d]\b",
    r"foto\s+[1234a-d]\b",
    r"veja\s+a\s+(?:imagem|foto)",
    r"olhe\s+a\s+(?:imagem|foto)",
    r"desafio\s+visual",
    r"quiz\s+(?:visual|de\s+imagens?)",
    r"jogo\s+das?\s+(?:imagens?|fotos?)",
)
_RE_GABARITO_QUIZ = re.compile(
    r"(?:\*{0,2}(?:resposta|gabarito|solu[çc][ãa]o|alternativa\s+correta|op[çc][ãa]o\s+correta|answer)\s*[:\-]|\ba\s+correta\s+[ée]\b)",
    re.I,
)


_PADROES_GABARITO_AUSENTE_QUIZ_PADRAO = (
    r"gabarito\s+(?:oficial\s+)?n[ãa]o\s+foi\s+(?:fornecido|informado|divulgado)",
    r"resposta\s+(?:oficial\s+)?n[ãa]o\s+foi\s+(?:fornecida|informada|divulgada)",
    r"nesta\s+parte\s+da\s+edi[çc][ãa]o",
    r"no\s+official\s+answer\s+(?:was\s+)?provided",
    r"answer\s+key\s+(?:was\s+)?not\s+provided",
    r"consulta\s+ao\s+link",
    r"link\s+oficial(?:\s+do\s+(?:quiz|game|jogo|desafio))?",
    r"dispon[íi]vel\s+(?:apenas\s+)?no\s+link",
    r"acesse\s+o\s+link\s+para\s+(?:ver|conferir|saber|consultar)",
    r"depende\s+de\s+(?:consulta|acesso)\s+a[o]?\s+link",
    r"check\s+the\s+(?:official\s+)?link\s+for\s+the\s+answer",
)
_RE_QUIZ_INLINE_MARCADOR = re.compile(
    r"^\s*\*{1,2}(?:curiosidade|pergunta|desafio|quiz|trivia)\s+d[oa]\s+dia\s*:\*{1,2}|"
    r"^\s*\*{1,2}(?:question|trivia)\s+of\s+the\s+day\s*:\*{1,2}",
    re.I,
)
_STOPWORDS_SPOILER_QUIZ = frozenset({
    "para", "como", "mais", "pelo", "pela", "pelos", "pelas", "sobre", "entre", "ainda",
    "apenas", "qual", "quais", "quando", "onde", "porque", "porqu", "isso", "esse", "essa",
    "este", "esta", "seus", "suas", "voce", "voces", "pode", "podem", "melhor", "melhores",
    "fazer", "escolh", "escolha", "escolho", "opcao", "opcoes", "saber", "quanto", "costuma",
    "oferece", "resposta", "curiosidade", "pergunta", "with", "that", "this", "from", "what",
    "when", "where", "which", "your", "have", "will", "about", "best", "option",
})


def _bloco_quiz_visual_ou_incompleto(titulo, corpo):
    """Identifica seção de quiz dependente de imagem ou com opções sem resposta/gabarito textual."""
    tit_norm = _sem_acento_consolidacao(str(titulo or "")).lower().strip()
    if not _RE_SECAO_QUIZ_TITULO.search(tit_norm):
        return False, ""
    corpo_sem_mem = "\n".join(
        ln for ln in str(corpo or "").splitlines()
        if not ln.lstrip().startswith(">")
    ).strip()
    rxs_visual = _compilar_padroes_config(
        getattr(config, "CONSOLIDACAO_PADROES_QUIZ_VISUAL", None) or _PADROES_QUIZ_VISUAL_PADRAO
    )
    bloco_busca = f"{titulo}\n{corpo_sem_mem}"
    if any(rx.search(bloco_busca) for rx in rxs_visual):
        return True, "quiz_visual"
    rxs_gab_ausente = _compilar_padroes_config(
        getattr(config, "CONSOLIDACAO_PADROES_GABARITO_AUSENTE_QUIZ", None)
        or _PADROES_GABARITO_AUSENTE_QUIZ_PADRAO
    )
    # Meta-aviso explícito de ausência de gabarito invalida o quiz mesmo havendo linha `**Resposta:**`.
    if any(rx.search(corpo_sem_mem) for rx in rxs_gab_ausente):
        return True, "quiz_sem_gabarito"
    perguntas_num = sum(
        1 for ln in corpo_sem_mem.splitlines()
        if re.match(r"^\s*\d+[.)]\s+.*\?", ln)
    )
    respostas_reais = 0
    for ln in corpo_sem_mem.splitlines():
        if not _RE_GABARITO_QUIZ.search(ln):
            continue
        if any(rx.search(ln) for rx in rxs_gab_ausente):
            continue
        # Ignora linhas de resposta vazias ou corrompidas (ex.: '- - - - Resposta:**' sem texto útil após ':').
        pos_resp = re.sub(
            r"^.*?(?:resposta|gabarito|solu[çc][ãa]o|alternativa\s+correta|op[çc][ãa]o\s+correta|answer)\s*[:\-]\s*[\*_\-\s]*",
            "",
            ln,
            count=1,
            flags=re.I,
        ).strip()
        if len(re.sub(r"[^A-Za-zÀ-ÿ0-9]+", "", pos_resp)) >= 1:
            respostas_reais += 1
    if perguntas_num >= 2 and respostas_reais == 0:
        return True, "quiz_sem_gabarito"
    if re.search(r"(?:Demais\s+itens|Other\s+items)\s*\(\d+\)\s*:", corpo_sem_mem, re.I) and respostas_reais == 0:
        return True, "quiz_sem_gabarito"
    opcoes = sum(1 for ln in corpo_sem_mem.splitlines() if re.match(r"^\s*[-*•]\s+\S", ln))
    if opcoes >= 2 and respostas_reais == 0:
        return True, "quiz_sem_gabarito"
    return False, ""


def _radicais_spoiler_quiz(texto):
    toks = re.findall(r"[a-z0-9]{4,}", _sem_acento_consolidacao(str(texto or "")).lower())
    out = set()
    for t in toks:
        if t in _STOPWORDS_SPOILER_QUIZ or t.isdigit():
            continue
        # Remove plural simples (`euros` -> `euro`, `taxas` -> `taxa`) antes do corte em 5 chars.
        t_norm = t[:-1] if len(t) >= 5 and t.endswith("s") and not t.endswith(("ss", "is")) else t
        if t_norm in _STOPWORDS_SPOILER_QUIZ:
            continue
        stem = t_norm[:5] if len(t_norm) >= 5 else t_norm
        if stem in _STOPWORDS_SPOILER_QUIZ:
            continue
        out.add(stem)
    return out


def remover_spoiler_antes_quiz(texto):
    """Remove bullets/parágrafos imediatamente antes de um quiz inline quando entregam a resposta."""
    if not texto or not str(texto).strip():
        return texto
    try:
        limiar = float(getattr(config, "CONSOLIDACAO_QUIZ_SPOILER_LIMIAR", 0.45))
        secoes = _dividir_h2(str(texto))
        if not secoes:
            return texto
        blocos_saida = []
        alterou = False
        for s in secoes:
            tit = (s.get("titulo") or "").strip()
            linhas = list(s.get("linhas") or [])
            if not tit or len(linhas) <= 2:
                blocos_saida.append("\n".join(linhas).strip())
                continue
            idx_quiz = None
            for i in range(1, len(linhas)):
                if _RE_QUIZ_INLINE_MARCADOR.match(linhas[i]):
                    idx_quiz = i
                    break
            if idx_quiz is None:
                blocos_saida.append("\n".join(linhas).strip())
                continue
            # Encontra o fim do bloco do quiz inline (pergunta + opções + linha Resposta).
            idx_fim_quiz = idx_quiz + 1
            achou_resp = False
            while idx_fim_quiz < len(linhas):
                ln_q = linhas[idx_fim_quiz].strip()
                if ln_q.startswith("#"):
                    break
                if _RE_GABARITO_QUIZ.search(ln_q):
                    achou_resp = True
                    idx_fim_quiz += 1
                    break
                if ln_q and not re.match(r"^[-*•]\s+", ln_q) and idx_fim_quiz > idx_quiz:
                    break
                idx_fim_quiz += 1
            if not achou_resp:
                blocos_saida.append("\n".join(linhas).strip())
                continue
            bloco_quiz_txt = "\n".join(linhas[idx_quiz:idx_fim_quiz])
            stems_quiz = _radicais_spoiler_quiz(bloco_quiz_txt)
            if len(stems_quiz) < 3:
                blocos_saida.append("\n".join(linhas).strip())
                continue
            # Analisa apenas bullets/parágrafos imediatamente acima do marcador do quiz.
            indices_remover = set()
            j = idx_quiz - 1
            while j >= 1:
                st_j = linhas[j].strip()
                if not st_j:
                    j -= 1
                    continue
                if st_j.startswith("#") or st_j.startswith(">"):
                    break
                stems_prev = _radicais_spoiler_quiz(st_j)
                if not stems_prev:
                    break
                comuns = stems_prev & stems_quiz
                # Usa contenção (Szymkiewicz-Simpson) para detectar explicação longa que entrega quiz curto.
                ratio = len(comuns) / max(1, min(len(stems_prev), len(stems_quiz)))
                if len(comuns) >= 4 and ratio >= limiar:
                    indices_remover.add(j)
                    alterou = True
                    logger.info(
                        f"Saneamento: removido spoiler pré-quiz em '{tit}' "
                        f"({len(comuns)} radicais, {ratio:.0%} overlap)."
                    )
                    j -= 1
                    continue
                break
            if indices_remover:
                novas_ln = [ln for idx_l, ln in enumerate(linhas) if idx_l not in indices_remover]
                blocos_saida.append(re.sub(r"\n{3,}", "\n\n", "\n".join(novas_ln)).strip())
            else:
                blocos_saida.append("\n".join(linhas).strip())
        if not alterou:
            return texto
        return re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocos_saida if b)).strip()
    except Exception as exc:
        logger.debug(f"Remoção de spoiler pré-quiz ignorada (fail-open: {exc}).")
        return texto


def encontrar_quizzes_visuais_ou_incompletos(texto):
    """Lista títulos de quizzes baseados em imagem ou sem gabarito que não funcionam em podcast."""
    if not texto or not str(texto).strip():
        return []
    try:
        achados = []
        for s in _dividir_h2(str(texto)):
            tit = (s.get("titulo") or "").strip()
            if not tit:
                continue
            intro_linhas, subs = _dividir_intro_e_subsecoes(s.get("linhas") or [])
            corpo_h2 = "\n".join((s.get("linhas") or [])[1:]).strip()
            inv_h2, _ = _bloco_quiz_visual_ou_incompleto(tit, corpo_h2)
            if inv_h2:
                achados.append(tit)
                continue
            for sub in subs:
                tit_s = (sub.get("titulo") or "").strip()
                corpo_s = "\n".join((sub.get("linhas") or [])[1:]).strip()
                inv_s, _ = _bloco_quiz_visual_ou_incompleto(tit_s, corpo_s)
                if inv_s:
                    achados.append(f"{tit} > {tit_s}")
        return achados
    except Exception:
        return []


def remover_quizzes_visuais_ou_incompletos(texto):
    """Remove integralmente seções/subseções de quiz visual ou sem gabarito preservando o restante."""
    if not texto or not str(texto).strip():
        return texto
    try:
        secoes = _dividir_h2(str(texto))
        blocos_saida = []
        alterou = False
        for s in secoes:
            tit = (s.get("titulo") or "").strip()
            linhas_s = list(s.get("linhas") or [])
            if not tit:
                blocos_saida.append("\n".join(linhas_s).strip())
                continue
            corpo_h2 = "\n".join(linhas_s[1:]).strip()
            inv_h2, motivo = _bloco_quiz_visual_ou_incompleto(tit, corpo_h2)
            if inv_h2:
                alterou = True
                logger.info(f"Saneamento: removida seção de quiz '{tit}' ({motivo}).")
                continue

            intro_linhas, subs = _dividir_intro_e_subsecoes(linhas_s)
            if not subs:
                blocos_saida.append("\n".join(linhas_s).strip())
                continue
            subs_ok = []
            mudou_sub = False
            for sub in subs:
                tit_s = (sub.get("titulo") or "").strip()
                corpo_s = "\n".join((sub.get("linhas") or [])[1:]).strip()
                inv_s, motivo_s = _bloco_quiz_visual_ou_incompleto(tit_s, corpo_s)
                if inv_s:
                    alterou = True
                    mudou_sub = True
                    logger.info(f"Saneamento: removida subseção de quiz '{tit_s}' ({motivo_s}).")
                    continue
                subs_ok.append(sub)
            if not mudou_sub:
                blocos_saida.append("\n".join(linhas_s).strip())
            else:
                partes = ["\n".join(intro_linhas).strip()]
                for sub_ok in subs_ok:
                    partes.append("\n".join(sub_ok.get("linhas") or []).strip())
                if len(partes) > 1 or any(ln.strip() for ln in intro_linhas[1:]):
                    blocos_saida.append("\n\n".join(p for p in partes if p))

        if not alterou:
            return texto
        return re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocos_saida if b.strip())).strip()
    except Exception as exc:
        logger.warning(f"Erro ao remover quizzes visuais/incompletos (fail-open): {exc}")
        return texto


_RE_BULLET_COLADO_INTERNO = re.compile(
    r"(?<=\S)[ \t]+(-\s+\*\*[^*\n]{2,60}(?::\*\*|\*\*:))"
)


def encontrar_bullets_colados_mesma_linha(texto):
    """Detecta linhas iniciadas por bullet `- **` com outros bullets concatenados na mesma linha."""
    if not texto or "- **" not in str(texto):
        return []
    try:
        achados = []
        em_codigo = False
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                continue
            if em_codigo or not re.match(r"^\s*[-*•]\s+\*\*", ln):
                continue
            if _RE_BULLET_COLADO_INTERNO.search(ln):
                achados.append(st[:80])
        return achados
    except Exception:
        return []


def separar_bullets_colados_mesma_linha(texto):
    """Quebra automaticamente bullets `- **` colados na mesma linha em linhas separadas."""
    if not texto or "- **" not in str(texto):
        return texto
    try:
        linhas_out = []
        em_codigo = False
        descolados = 0
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                linhas_out.append(ln)
                continue
            if not em_codigo and re.match(r"^\s*[-*•]\s+\*\*", ln):
                matches = _RE_BULLET_COLADO_INTERNO.findall(ln)
                if matches:
                    descolados += len(matches)
                    nova_ln = _RE_BULLET_COLADO_INTERNO.sub(r"\n\1", ln)
                    linhas_out.append(nova_ln)
                    continue
            linhas_out.append(ln)

        if not descolados:
            return texto
        logger.info(f"Saneamento: descolado(s) {descolados} bullet(s) concatenado(s) na mesma linha.")
        return "\n".join(linhas_out)
    except Exception as exc:
        logger.warning(f"Erro ao separar bullets colados na mesma linha (fail-open): {exc}")
        return texto


_PADROES_PRIMEIRA_PESSOA_PADRAO = (
    r"^hoje\s+eu\s+aprendi\s+que(?:,\s*|\s+)",
    r"^eu\s+aprendi\s+hoje\s+que(?:,\s*|\s+)",
    r"^pensei\s+no\s+chuveiro\s+que(?:,\s*|\s+)",
    r"^ontem\s+eu\s+(?:descobri|aprendi|vi)\s+que(?:,\s*|\s+)",
)


def encontrar_primeira_pessoa_newsletter(texto):
    """Detecta aberturas em 1ª pessoa copiadas de newsletter (`Hoje eu aprendi que...`)."""
    if not texto or not str(texto).strip():
        return []
    try:
        rxs = _compilar_padroes_config(
            getattr(config, "CONSOLIDACAO_PADROES_PRIMEIRA_PESSOA_NEWSLETTER", None) or _PADROES_PRIMEIRA_PESSOA_PADRAO
        )
        achados = []
        em_codigo = False
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                continue
            if em_codigo or not st or st.startswith(("#", ">")):
                continue
            corpo = re.sub(r"^\s*[-*•]\s+(?:\*{2}[^*\n]{1,50}:\*{2}\s+)?", "", ln).strip()
            for rx in rxs:
                m = rx.match(corpo)
                if m:
                    achados.append(m.group(0).strip())
                    break
        return achados
    except Exception:
        return []


def limpar_primeira_pessoa_newsletter(texto):
    """Remove prefixos em 1ª pessoa de newsletter mantendo o fato direto em 3ª pessoa."""
    if not texto or not str(texto).strip():
        return texto
    try:
        rxs = _compilar_padroes_config(
            getattr(config, "CONSOLIDACAO_PADROES_PRIMEIRA_PESSOA_NEWSLETTER", None) or _PADROES_PRIMEIRA_PESSOA_PADRAO
        )
        linhas_out = []
        em_codigo = False
        removidos = 0
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                linhas_out.append(ln)
                continue
            if em_codigo or not st or st.startswith(("#", ">")):
                linhas_out.append(ln)
                continue

            pref_bul = ""
            resto = ln
            m_bul = re.match(r"^(\s*[-*•]\s+(?:\*{2}[^*\n]{1,50}:\*{2}\s+)?)(.+)$", ln)
            if m_bul:
                pref_bul, resto = m_bul.group(1), m_bul.group(2)

            novo = resto
            for rx in rxs:
                if rx.match(novo.strip()):
                    novo = rx.sub("", novo.strip(), count=1).lstrip(" ,:-")
                    if novo and novo[0].islower():
                        novo = novo[0].upper() + novo[1:]
                    break

            if novo != resto and novo.strip():
                removidos += 1
                linhas_out.append(f"{pref_bul}{novo}")
            else:
                linhas_out.append(ln)

        if not removidos:
            return texto
        logger.info(f"Saneamento: removido(s) {removidos} prefixo(s) de 1ª pessoa de newsletter.")
        return "\n".join(linhas_out)
    except Exception as exc:
        logger.warning(f"Erro ao limpar 1ª pessoa de newsletter (fail-open): {exc}")
        return texto


def _compilar_regex_tag_entidade_vazada():
    tags = [
        str(t).strip()
        for t in (getattr(config, "CONSOLIDACAO_PADROES_TAGS_ENTIDADE_VAZADAS", None) or ())
        if str(t).strip()
    ]
    if not tags:
        return None
    alt = "|".join(re.escape(t) for t in sorted(set(tags), key=len, reverse=True))
    return re.compile(rf"[ \t]*\((?:{alt})\)", re.I)


def encontrar_tags_entidade_vazadas(texto):
    """Detecta tags genéricas de tipo de entidade vazadas na prosa, como '(Product)' ou '(Company)'."""
    if not texto or "(" not in str(texto):
        return []
    try:
        rx = _compilar_regex_tag_entidade_vazada()
        if rx is None:
            return []
        achados = []
        em_codigo = False
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                continue
            if em_codigo or st.startswith("#") or "(" not in ln:
                continue
            spans_links = [
                (m.start(), m.end())
                for m in re.finditer(r"\[[^\]]+\]\([^)]+\)|https?://\S+|`[^`\n]+`", ln)
            ]
            for m in rx.finditer(ln):
                if any(s <= m.start() < e or s < m.end() <= e for s, e in spans_links):
                    continue
                if not re.search(r"[A-Za-zÀ-ÿ0-9*'\"]\s*$", ln[:m.start()]):
                    continue
                achados.append(m.group(0).strip())
        return achados
    except Exception:
        return []


def remover_tags_entidade_vazadas(texto):
    """Remove tags genéricas de categoria vazadas após nomes na prosa (ex.: 'Apple's Mac mini (Product)')."""
    if not texto or "(" not in str(texto):
        return texto
    try:
        rx = _compilar_regex_tag_entidade_vazada()
        if rx is None:
            return texto
        novas = []
        removidos = 0
        em_codigo = False
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                novas.append(ln)
                continue
            if em_codigo or st.startswith("#") or "(" not in ln:
                novas.append(ln)
                continue
            spans_links = [
                (m.start(), m.end())
                for m in re.finditer(r"\[[^\]]+\]\([^)]+\)|https?://\S+|`[^`\n]+`", ln)
            ]

            def _limpar(m):
                nonlocal removidos
                if any(s <= m.start() < e or s < m.end() <= e for s, e in spans_links):
                    return m.group(0)
                if not re.search(r"[A-Za-zÀ-ÿ0-9*'\"]\s*$", ln[:m.start()]):
                    return m.group(0)
                removidos += 1
                return ""

            nova_l = rx.sub(_limpar, ln)
            nova_l = re.sub(r"([ \t]{2,})(?=[A-Za-zÀ-ÿ0-9])", " ", nova_l)
            novas.append(nova_l)
        if removidos:
            logger.info(f"Saneamento: removida(s) {removidos} tag(s) genérica(s) de entidade vazada(s).")
        return "\n".join(novas) if removidos else texto
    except Exception:
        return texto


_PREFIXOS_APOSTO_REDUNDANTE_PADRAO = (
    r"propriet[áa]ri[oa]s?\s+d[aeo]s?\b",
    r"don[oa]s?\s+d[aeo]s?\b",
    r"fundador(?:a|es)?\s+d[aeo]s?\b",
    r"owner\s+of\b",
    r"co-?owner\s+of\b",
)


def remover_apostos_parenteticos_redundantes(texto):
    """Remove apostos descritivos longos e redundantes entre parênteses (preserva vínculos curtos como '(Palmeiras)')."""
    if not texto or "(" not in str(texto):
        return texto
    try:
        pats = (
            getattr(config, "CONSOLIDACAO_PREFIXOS_APOSTO_PARENTETICO_REDUNDANTE", None)
            or _PREFIXOS_APOSTO_REDUNDANTE_PADRAO
        )
        rxs_pref = _compilar_padroes_config(pats)
        if not rxs_pref:
            return texto
        rx_par = re.compile(r"[ \t]*\(([^()\n]{12,110})\)")
        removidos = 0
        novas = []
        em_codigo = False
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                novas.append(ln)
                continue
            if em_codigo or st.startswith("#") or st.startswith(">") or "(" not in ln:
                novas.append(ln)
                continue
            spans_links = [
                (m.start(), m.end())
                for m in re.finditer(r"\[[^\]]+\]\([^)]+\)|https?://\S+|`[^`\n]+`", ln)
            ]

            def _limpar_aposto(m):
                nonlocal removidos
                if any(s <= m.start() < e or s < m.end() <= e for s, e in spans_links):
                    return m.group(0)
                conteudo = m.group(1).strip()
                if re.match(r"^(?:ex[\s-]|former\s+)", conteudo, re.I):
                    return m.group(0)
                if len(conteudo.split()) < 4:
                    return m.group(0)
                if any(rx.match(conteudo) for rx in rxs_pref):
                    removidos += 1
                    return ""
                return m.group(0)

            nova_l = rx_par.sub(_limpar_aposto, ln)
            nova_l = re.sub(r"([ \t]{2,})(?=[A-Za-zÀ-ÿ0-9])", " ", nova_l)
            novas.append(nova_l)
        if removidos:
            logger.info(f"Saneamento: removido(s) {removidos} aposto(s) parentético(s) redundante(s).")
        return "\n".join(novas) if removidos else texto
    except Exception:
        return texto


def harmonizar_cargo_historico_intra_secao(texto):
    """Converte `(presidente d[oa] ... ORG)` em `(ex-presidente d[oa] ... ORG)` quando a própria seção confirma saída."""
    if not texto or "(" not in str(texto):
        return texto
    try:
        secoes = _dividir_h2(str(texto))
        if not secoes:
            return texto
        alterou = False
        blocos = []
        rx_saida = re.compile(
            r"\b(?:ap[óo]s\s+(?:presidir|deixar|sair\s+d[oa]|comandar)\s+(?:o|a)?\s*"
            r"(?:conselho(?:\s+de\s+administra[çc][ãa]o)?\s+d[oa]\s+|presid[êe]ncia\s+d[oa]\s+)?"
            r"([A-ZÀ-Ý][A-Za-zÀ-ÿ0-9&.-]{2,35})|"
            r"ex-presidente\s+(?:do\s+conselho(?:\s+de\s+administra[çc][ãa]o)?\s+)?d[oa]\s+"
            r"([A-ZÀ-Ý][A-Za-zÀ-ÿ0-9&.-]{2,35}))",
            re.I,
        )
        for s in secoes:
            linhas = list(s.get("linhas") or [])
            corpo = "\n".join(linhas[1:])
            orgs_saida = set()
            for m_s in rx_saida.finditer(corpo):
                org = (m_s.group(1) or m_s.group(2) or "").strip(" .,;:")
                if org:
                    orgs_saida.add(_sem_acento_consolidacao(org).lower())
            if not orgs_saida:
                blocos.append("\n".join(linhas).strip())
                continue
            rx_par_pres = re.compile(
                r"\((presidente(?:\s+do\s+conselho(?:\s+de\s+administra[çc][ãa]o)?)?\s+d[oa]\s+"
                r"([A-ZÀ-Ý][A-Za-zÀ-ÿ0-9&.-]{2,35}))\)",
                re.I,
            )
            novas_ln = [linhas[0]]
            for ln in linhas[1:]:
                if ln.strip().startswith(">"):
                    novas_ln.append(ln)
                    continue

                def _sub_ex(m):
                    nonlocal alterou
                    org_p = _sem_acento_consolidacao((m.group(2) or "").strip(" .,;:")).lower()
                    if org_p in orgs_saida:
                        alterou = True
                        return f"(ex-{m.group(1)})"
                    return m.group(0)

                novas_ln.append(rx_par_pres.sub(_sub_ex, ln))
            blocos.append("\n".join(novas_ln).strip())
        if not alterou:
            return texto
        logger.info("Saneamento: cargo histórico harmonizado intra-seção (`presidente` -> `ex-presidente`).")
        return "\n\n".join(b for b in blocos if b).strip()
    except Exception:
        return texto


def _secao_eh_bloco_notas_dedup(titulo):
    """Identifica seções de giro ou notas temáticas que não devem repetir manchetes `##` acima."""
    tit = (titulo or "").strip()
    if not tit:
        return False
    if _RE_SECAO_GIRO_MANCHETES.match(tit):
        return True
    extras = getattr(config, "CONSOLIDACAO_SECOES_NOTAS_DEDUP_EXTRAS", None) or []
    if not extras:
        return False
    tit_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(tit).lower()).strip()
    extras_norm = {
        re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(str(x)).lower()).strip()
        for x in extras if str(x).strip()
    }
    return tit_norm in extras_norm


def _coletar_manchetes_dedicadas_para_giro(secoes):
    """Mapeia assinaturas de título e sentenças de todas as seções `##` principais para detectar eco no Giro."""
    manchetes_dedicadas = []
    for s in secoes:
        tit = s["titulo"]
        if not tit or _secao_eh_bloco_notas_dedup(tit) or _eh_secao_especial_nao_fundir(tit, linhas=s["linhas"]):
            continue
        h3_tits = [l[4:].strip() for l in s["linhas"][1:] if l.startswith("### ")]
        obras_destacadas = []
        sentencas_corpo = []
        for ln_sec in s["linhas"][1:]:
            st_ln = ln_sec.strip()
            for m_ob in re.finditer(r"(?<!\*)\*([A-ZÀ-Ý][^*\n]{4,60})\*(?!\*)", ln_sec):
                obra_txt = m_ob.group(1).strip()
                if len(re.findall(r"[A-Za-zÀ-ÿ0-9]{3,}", obra_txt)) >= 2:
                    obras_destacadas.append(obra_txt)
            # Sentenças narrativas individuais cobrem seções guarda-chuva (ex.: Mercado da Bola)
            # sem misturar entidades de parágrafos/frases não relacionados.
            if st_ln and not st_ln.startswith(("#", ">", "```")):
                for sent in re.split(r"(?<=[.!?])\s+", st_ln):
                    sent_l = sent.strip()
                    if len(sent_l) >= 40:
                        sentencas_corpo.append({
                            "ents": _entidades_especificas_texto(sent_l),
                            "toks": _tokens_manchete_distintivos(sent_l),
                        })
        fontes_tit = [tit] + h3_tits + obras_destacadas
        ents_corpo_sec = _entidades_recorrentes_corpo_secao(s["linhas"][1:])
        ents_corpo_todas, toks_corpo, nums_corpo = _metadados_corpo_secao_giro(s["linhas"][1:])
        for idx_f, t_ref in enumerate(fontes_tit):
            toks = _tokens_manchete_distintivos(t_ref)
            ents_tit = _entidades_especificas_texto(t_ref)
            ids_unicos = _identificadores_distintivos_manchete(t_ref)
            cap_pals = _palavras_cap_manchete(t_ref)
            frases_ev = _frases_evento_titulo(t_ref)
            pals_tema = {
                w for w in _palavras_topico(t_ref)
                if len(w) >= 4 and not w.isdigit() and w not in _STOPWORDS_TOPICO
            }
            if len(toks) >= 2 or len(ents_tit) >= 2 or ids_unicos or len(cap_pals) >= 2 or frases_ev or (ents_tit and pals_tema):
                manchetes_dedicadas.append({
                    "titulo": t_ref,
                    "secao_pai": tit,
                    "tokens": toks,
                    "ents_tit": ents_tit,
                    "ents_corpo": ents_corpo_sec,
                    "ents_corpo_todas": ents_corpo_todas,
                    "toks_corpo": toks_corpo,
                    "nums_corpo": nums_corpo,
                    "ids_unicos": ids_unicos,
                    "cap_palavras": cap_pals,
                    "frases_evento": frases_ev,
                    "palavras_tema": pals_tema,
                    "sentencas_corpo": sentencas_corpo if idx_f == 0 else (),
                })
    return manchetes_dedicadas


def encontrar_giros_requentando_manchetes(texto):
    """Lista bullets de seções de Giro ou notas temáticas cujo sujeito e substância já foram cobertos em `##` principais."""
    if not texto or not str(texto).strip():
        return []
    secoes = _dividir_h2(texto)
    manchetes_dedicadas = _coletar_manchetes_dedicadas_para_giro(secoes)
    if not manchetes_dedicadas:
        return []
    achados = []
    for s in secoes:
        tit = s.get("titulo") or ""
        if not tit or not _secao_eh_bloco_notas_dedup(tit):
            continue
        for ln in s.get("linhas", [])[1:]:
            if re.match(r"^\s*[-*•]\s+", ln):
                if _frase_ou_bloco_duplica_manchete(ln, manchetes_dedicadas):
                    achados.append(re.sub(r"^\s*[-*•]\s+", "", ln).strip()[:70])
    return achados


def _eh_bullet_recap_generico_giro(bullet_str, texto_manchetes_principais):
    """Identifica bullets de recap genérico no Giro sem entidade nem número inédito frente às manchetes `##`."""
    if not bullet_str or not texto_manchetes_principais:
        return False
    try:
        m_b = re.match(r"^\s*[-*•]\s+\*\*([^:*\n]{2,60}):\*\*\s+(.+)$", str(bullet_str))
        if not m_b:
            return False
        rotulo_norm = _sem_acento_consolidacao(m_b.group(1)).lower().strip()
        corpo_b = m_b.group(2).strip()
        rotulos_raw = getattr(config, "CONSOLIDACAO_GIRO_ROTULOS_RECAP_GENERICOS", None) or ()
        rotulos_recap = [
            _sem_acento_consolidacao(r).lower().strip()
            for r in rotulos_raw
            if str(r).strip()
        ]
        if not rotulos_recap:
            return False
        eh_rotulo = any(
            rotulo_norm == r or rotulo_norm.startswith(r + " ")
            for r in rotulos_recap
        )
        if not eh_rotulo:
            return False

        manch_norm = _sem_acento_consolidacao(texto_manchetes_principais).lower()
        nums_manch = set(re.findall(r"\d+(?:[.,]\d+)?", manch_norm))
        nums_bul = set(re.findall(r"\d+(?:[.,]\d+)?", corpo_b))
        # Número/percentual/ano novo ausente das manchetes caracteriza dado inédito.
        if nums_bul - nums_manch:
            return False

        # Verifica entidade própria nova no corpo (capitalizada no meio da frase ou sigla >= 3).
        stop_cap = {
            "este", "esta", "isso", "essa", "esse", "como", "para", "mais", "pelo", "pela",
            "sobre", "entre", "apenas", "ainda", "tambem", "outra", "outro", "todos", "todas",
            "enquanto", "quando", "onde", "alem", "apos", "antes", "segundo", "mesmo", "cada",
        }
        # Remove primeira palavra de cada frase para não confundir início de período com entidade própria.
        corpo_sem_ini = re.sub(r"(?:^|[.!?]\s+)[A-ZÀ-Ý][a-zà-ÿ]+", " ", corpo_b)
        for m_ent in re.finditer(r"\b([A-ZÀ-Ý][A-Za-zÀ-ÿ0-9]{2,})\b", corpo_sem_ini):
            tok_n = _sem_acento_consolidacao(m_ent.group(1)).lower()
            if tok_n in stop_cap or len(tok_n) < 3:
                continue
            if not re.search(rf"(?<![a-z0-9]){re.escape(tok_n)}(?![a-z0-9])", manch_norm):
                return False
        return True
    except Exception:
        return False


def deduplicar_giros_contra_manchetes(texto):
    """Padroniza Giro (`- `) e remove de Giro/Notas temáticas subitens/frases já cobertos em `##`/`###` acima."""
    if not texto or not texto.strip():
        return texto

    texto_norm, _ = normalizar_e_deduplicar_giro(texto)
    secoes = _dividir_h2(texto_norm)
    manchetes_dedicadas = _coletar_manchetes_dedicadas_para_giro(secoes)

    if not manchetes_dedicadas:
        return texto_norm

    texto_manchetes_principais = "\n".join(
        "\n".join(s["linhas"])
        for s in secoes
        if s.get("titulo") and not _secao_eh_bloco_notas_dedup(s["titulo"])
    )

    alteradas = []
    mudou = texto_norm != texto
    for s in secoes:
        tit = s["titulo"]
        if not tit or not _secao_eh_bloco_notas_dedup(tit):
            alteradas.append(s)
            continue

        conteudo, rabo = _separar_rabo(s["linhas"][1:])
        intro_txt, subs = _dividir_blocos_com_h3("\n".join(conteudo))

        def _filtrar_bullets_ou_prosa(bloco_txt):
            rx_anafora = re.compile(
                r"^(?:o\s+(?:ex-)?(?:jogador|t[ée]cnico|atleta|clube|time|meia|atacante|zagueiro|goleiro|treinador|dirigente)|"
                r"ele|ela|eles|elas|a\s+escolha|com\s+isso|al[ée]m\s+disso|sobre\s+o\s+assunto|"
                r"apesar\s+disso|ainda\s+segundo\s+o\s+clube)\b",
                re.I,
            )
            linhas_f = []
            for raw in bloco_txt.splitlines():
                st = raw.strip()
                if not st:
                    linhas_f.append(raw)
                    continue
                if re.match(r"^\s*[-*•]\s+", raw):
                    if _frase_ou_bloco_duplica_manchete(st, manchetes_dedicadas):
                        logger.info(f"Poda de repetição em '{tit}': removido bullet duplicado de manchete ({st[:65]}...)")
                        continue
                    if _RE_SECAO_GIRO_MANCHETES.match(tit) and _eh_bullet_recap_generico_giro(st, texto_manchetes_principais):
                        logger.info(f"Poda de recap genérico em '{tit}': removido bullet redundante ({st[:65]}...)")
                        continue
                    linhas_f.append(raw)
                    continue
                frases = [f.strip() for f in re.split(r"(?<=[.!?])\s+", st) if f.strip()]
                if len(frases) <= 1:
                    if _frase_ou_bloco_duplica_manchete(st, manchetes_dedicadas):
                        continue
                    linhas_f.append(raw)
                else:
                    restantes = []
                    removeu_anterior = False
                    for f in frases:
                        if _frase_ou_bloco_duplica_manchete(f, manchetes_dedicadas):
                            removeu_anterior = True
                            continue
                        if removeu_anterior and rx_anafora.match(f):
                            continue
                        removeu_anterior = False
                        restantes.append(f)
                    if restantes:
                        linhas_f.append(" ".join(restantes))
            return "\n".join(linhas_f).strip()

        intro_limpa = _filtrar_bullets_ou_prosa(intro_txt) if intro_txt else ""
        if intro_limpa != intro_txt:
            mudou = True

        novas_subs = []
        for sub in subs:
            tit_sub = sub["titulo"]
            corpo_sub = "\n".join(sub["linhas"]).strip()
            eh_giro_interno = bool(_RE_SECAO_GIRO_MANCHETES.match(tit_sub))
            corpo_filtrado = _filtrar_bullets_ou_prosa(corpo_sub)
            if corpo_filtrado != corpo_sub:
                mudou = True
            if not corpo_filtrado:
                mudou = True
                continue
            # Se toda a subseção (não giro interno) trata da mesma manchete já coberta acima e sobrou idêntica, remove
            if not eh_giro_interno and _frase_ou_bloco_duplica_manchete(f"{tit_sub} {corpo_filtrado}", manchetes_dedicadas):
                # Verifica se restou ao menos uma frase sem sobreposição com a manchete dedicada
                frases_rest = [
                    f for f in re.split(r"(?<=[.!?])\s+", corpo_filtrado)
                    if f.strip() and not _frase_ou_bloco_duplica_manchete(f, manchetes_dedicadas)
                    ]
                if not frases_rest:
                    mudou = True
                    continue
                corpo_filtrado = " ".join(frases_rest).strip()
            novas_subs.append({"titulo": tit_sub, "linhas": corpo_filtrado.splitlines()})

        if not intro_limpa and not novas_subs:
            logger.info(f"Saneamento: seção '{tit}' removida por ficar vazia após deduplicação.")
            mudou = True
            continue

        novas_linhas = [f"## {tit}"]
        if intro_limpa:
            novas_linhas.extend(["", intro_limpa])
        for sub_out in novas_subs:
            novas_linhas.extend(["", f"### {sub_out['titulo']}", ""] + sub_out["linhas"])
        novas_linhas.extend(rabo)
        alteradas.append({"titulo": tit, "linhas": novas_linhas})

    if not mudou:
        return texto_norm
    return re.sub(
        r"\n{3,}",
        "\n\n",
        "\n\n".join("\n".join(s["linhas"]).strip() for s in alteradas if s["linhas"]),
    ).strip()


def deduplicar_secoes(texto, consolidar=True):
    """Remove seções com título repetido (mesclando conteúdo único e deduplicando bullets) sem perder fatos."""
    blocos = [{"nivel": 0, "titulo": None, "escopo_h2": None, "linhas": []}]
    escopo_h2 = None
    for linha in texto.split("\n"):
        m = _HEADING.match(linha)
        if m:
            nivel = len(m.group(1))
            titulo = m.group(2).strip().lower()
            if nivel == 2:
                escopo_h2 = titulo
            blocos.append({"nivel": nivel, "titulo": titulo, "escopo_h2": escopo_h2, "linhas": [linha]})
        else:
            blocos[-1]["linhas"].append(linha)

    saida = []
    vistos = {}
    for bloco in blocos:
        titulo = bloco["titulo"]
        if titulo is None:
            saida.append(bloco)
            continue
        nivel = bloco["nivel"]
        chave = ("h2", bloco["escopo_h2"]) if nivel == 2 else ("sub", bloco["escopo_h2"], nivel, titulo)
        primeiro = vistos.get(chave)
        if primeiro is None:
            vistos[chave] = bloco
            saida.append(bloco)
            continue

        miolo, rabo = _separar_rabo(bloco["linhas"][1:])
        miolo = _mesclar_bullets_sem_duplicar(primeiro["linhas"], miolo)
        corpo_novo = _normalizar(miolo)
        if corpo_novo and corpo_novo not in _normalizar(primeiro["linhas"][1:]):
            conteudo_primeiro, rabo_primeiro = _separar_rabo(primeiro["linhas"])
            primeiro["linhas"] = conteudo_primeiro + [""] + miolo + rabo_primeiro
        if rabo:
            saida.append({"nivel": 0, "titulo": None, "escopo_h2": None, "linhas": rabo})

    linhas = [linha for b in saida for linha in b["linhas"]]
    unificado = re.sub(r"\n{3,}", "\n\n", "\n".join(linhas)).strip()
    unificado = _remover_paragrafos_redundantes(unificado)
    return consolidar_secoes_mesmo_assunto(unificado) if consolidar else unificado


def remover_secoes_vazias(texto):
    """Remove cabeçalhos `##` ou `###` vazios (preservando separadores puros de data entre edições)."""
    if not texto or not texto.strip():
        return texto
    linhas = texto.splitlines()
    saida = []
    i = 0
    while i < len(linhas):
        m = _HEADING.match(linhas[i])
        if m and len(m.group(1)) in (2, 3):
            nivel = len(m.group(1))
            tit = m.group(2).strip()
            eh_so_data = bool(extrair_data_de_texto(tit)) and len(tit) <= 45
            if not eh_so_data:
                j = i + 1
                while j < len(linhas) and (not linhas[j].strip() or linhas[j].strip() == "---"):
                    j += 1
                if j >= len(linhas):
                    i = j
                    continue
                m_prox = _HEADING.match(linhas[j])
                if m_prox and len(m_prox.group(1)) <= nivel:
                    i = j
                    continue
        saida.append(linhas[i])
        i += 1
    return re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip()


def _stems_stub(texto):
    toks = _tokens_paragrafo(_norm_paragrafo(texto)) - _STOPWORDS_TOPICO
    return {t[:5] if len(t) >= 6 else t for t in toks}


def remover_stubs_orfaos(texto):
    """Remove seções `##` de 1 frase (<160 chars) que funcionam só como chamada de capa para uma matéria mais abaixo."""
    if not texto or not texto.strip():
        return texto
    secoes = _dividir_h2(texto)
    corpos_completos = []
    for idx, s in enumerate(secoes):
        tit = s["titulo"]
        if not tit or _eh_secao_especial_nao_fundir(tit):
            continue
        miolo, _ = _separar_rabo(s["linhas"][1:])
        corpo = "\n".join(miolo).strip()
        if len(corpo) >= 160:
            corpos_completos.append((idx, _palavras_topico(f"{tit} {corpo}"), _stems_stub(f"{tit} {corpo}")))

    mantidas = []
    for idx, s in enumerate(secoes):
        tit = s["titulo"]
        if (
            not tit
            or _eh_secao_especial_nao_fundir(tit)
            or _RE_ABERTURA_DROPS_TIT.match(tit)
        ):
            mantidas.append(s)
            continue
        miolo, _ = _separar_rabo(s["linhas"][1:])
        corpo = "\n".join(l.strip() for l in miolo if l.strip()).strip()
        tem_sub_ou_bullet = any(l.strip().startswith("#") or re.match(r"^\s*[-*•]\s+", l) for l in miolo)
        if corpo and len(corpo) < 160 and not tem_sub_ou_bullet and not _numeros(corpo):
            stems_stub = _stems_stub(f"{tit} {corpo}")
            pal_stub = _palavras_topico(f"{tit} {corpo}")
            eh_capa = any(
                j > idx and (len(pal_stub & pal_j) >= 2 or len(stems_stub & stems_j) >= 3)
                for j, pal_j, stems_j in corpos_completos
            )
            if eh_capa:
                continue
        mantidas.append(s)
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join("\n".join(s["linhas"]).strip() for s in mantidas if s["linhas"])).strip()


def colapsar_dupla_introducao(texto):
    """Elimina subtítulos `###` redundantes logo após uma introdução curta do mesmo tema (ex.: fontes pareadas)."""
    if not texto or not texto.strip():
        return texto
    secoes = _dividir_h2(texto)
    alteradas = []
    for s in secoes:
        tit = s["titulo"]
        if not tit or _eh_secao_especial_nao_fundir(tit):
            alteradas.append(s)
            continue
        linhas = s["linhas"]
        idx_h3 = next((i for i in range(1, len(linhas)) if re.match(r"^###\s+", linhas[i])), None)
        if idx_h3 is None:
            alteradas.append(s)
            continue
        intro_linhas = [l for l in linhas[1:idx_h3] if l.strip() and l.strip() != "---"]
        if not intro_linhas or any(re.match(r"^\s*[-*•]\s+", l) for l in intro_linhas):
            alteradas.append(s)
            continue
        intro_txt = " ".join(l.strip() for l in intro_linhas)
        if len(intro_txt) > 520:
            alteradas.append(s)
            continue
        sub_tit = re.sub(r"^###\s+", "", linhas[idx_h3]).strip()
        corpo_apos = "\n".join(linhas[idx_h3 + 1:]).strip()
        if not corpo_apos:
            alteradas.append(s)
            continue
        t_h2 = _palavras_topico(tit) | {w.lower() for w in re.findall(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ]{2,}\b", tit)}
        t_h3 = _palavras_topico(sub_tit) | {w.lower() for w in re.findall(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ]{2,}\b", sub_tit)}
        sobrepos_tit = len(t_h2 & t_h3) / max(1, min(len(t_h2), len(t_h3))) if (t_h2 and t_h3) else 0.0
        nums_intro = set(_numeros(intro_txt))
        nums_apos = set(_numeros(corpo_apos))
        pal_intro = _palavras_topico(intro_txt)
        pal_apos = _palavras_topico(corpo_apos)
        sobrepos_intro = len(pal_intro & pal_apos) / max(1, len(pal_intro)) if pal_intro else 0.0
        if sobrepos_tit >= 0.45 and not (nums_intro - nums_apos) and sobrepos_intro >= 0.50:
            s = {"titulo": tit, "linhas": [linhas[0], ""] + linhas[idx_h3 + 1:]}
        alteradas.append(s)
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join("\n".join(s["linhas"]).strip() for s in alteradas if s["linhas"])).strip()


_NUMS_EXTENSO_RESUMO = {
    "um": "1", "uma": "1", "dois": "2", "duas": "2", "três": "3", "tres": "3",
    "quatro": "4", "cinco": "5", "seis": "6", "sete": "7", "oito": "8", "nove": "9",
    "dez": "10", "onze": "11", "doze": "12", "treze": "13", "catorze": "14",
    "quatorze": "14", "quinze": "15", "dezesseis": "16", "dezessete": "17",
    "dezoito": "18", "dezenove": "19", "vinte": "20",
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
}
_RE_BOILERPLATE_ESTREIA_SUB = re.compile(
    r"\b(?:estreia(?:\s+d[eo]\s+[^.!?\n]{2,70})?\s+(?:est[aá]\s+marcad[ao]|marcad[ao]|agendad[ao]|nos\s+cinemas|em\s+\d+|no\s+pr[oó]ximo|segue\s+(?:agendad[ao]|marcad[ao]))|"
    r"chegar[aá]\s+aos\s+cinemas|chega\s+aos\s+cinemas|tem\s+estreia\s+agendada|segue\s+agendad[ao]\s+para|"
    r"estreando\s+nos\s+cinemas|mercados\s+internacionais|hits\s+theaters|release\s+date)\b",
    re.I,
)
_RE_BOILERPLATE_SINOPSE_SUB = re.compile(
    r"\b(?:unir\s+for[çc]as|unem?\s+for[çc]as|unindo\s+for[çc]as|juntar(?:em)?\s+for[çc]as|"
    r"rota\s+de\s+colis[aã]o|colapso\s+do\s+multiverso|entrar\s+em\s+uma\s+nova\s+era|"
    r"se\s+prepara\s+para\s+(?:lan[çc]ar|entrar)|dirigido\s+pel[oa]s?|sob\s+(?:a\s+)?dire[cç][aã]o\s+d[eo]s?|"
    r"no\s+centro\s+de\s+seu\s+novo\s+desafio)\b",
    re.I,
)
_RE_TITULO_PREMIACAO_EXT = re.compile(
    r"\b(?:globo\s+de\s+ouro|golden\s+globes?|oscar|academy\s+awards|emmy|bafta|grammy|"
    r"sag\s+awards|critics['’]?\s+choice|game\s+awards|tga\s+20\d{2}|"
    r"indicad[oa]s|vencedores|nominees|winners|premia[cç][aã]o)\b",
    re.I,
)


def _numeros_com_extenso(txt):
    nums = set(_numeros(txt))
    for w in re.findall(r"\b[a-záéíóúâêôãõç]+\b", (txt or "").lower()):
        mapped = _NUMS_EXTENSO_RESUMO.get(w)
        if mapped:
            nums.add(mapped)
    return nums


def _numeros_fato_sem_credito(bloco):
    limpo = re.sub(r"(?<=[A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç])\s*\((?:19|20)\d{2}\)", "", bloco or "")
    return set(_numeros(limpo))


def remover_bullets_resumo_redundantes(texto):
    """Remove bloco de bullets de resumo no topo da matéria quando os parágrafos abaixo já trazem os mesmos fatos."""
    if not texto or not texto.strip():
        return texto

    secoes = _dividir_h2(texto)
    h1_nums = set()
    if secoes and not secoes[0]["titulo"]:
        h1_nums = set(_numeros("\n".join(secoes[0]["linhas"])))

    alteradas = []
    for s in secoes:
        tit = s["titulo"]
        if (
            not tit
            or _eh_secao_especial_nao_fundir(tit, linhas=s["linhas"])
            or _eh_secao_giro(tit)
            or re.search(r"\b(?:agenda|mercado|markets|quiz|curiosidade)\b", tit, re.I)
        ):
            alteradas.append(s)
            continue

        linhas = s["linhas"]
        i = 1
        while i < len(linhas) and not linhas[i].strip():
            i += 1
        if i >= len(linhas) or not re.match(r"^\s*[-*•]\s+\S", linhas[i]):
            alteradas.append(s)
            continue

        j = i
        bullets = []
        while j < len(linhas) and (re.match(r"^\s*[-*•]\s+\S", linhas[j]) or not linhas[j].strip()):
            if re.match(r"^\s*[-*•]\s+\S", linhas[j]):
                bullets.append(re.sub(r"^\s*[-*•]\s+", "", linhas[j]).strip())
            j += 1

        if not (1 <= len(bullets) <= 5) or j >= len(linhas):
            alteradas.append(s)
            continue

        resto_linhas = linhas[j:]
        resto_texto = "\n".join(resto_linhas).strip()
        prosa_abaixo = [
            l.strip()
            for l in resto_linhas
            if l.strip() and not l.lstrip().startswith("#") and not re.match(r"^\s*[-*•]\s+", l) and l.strip() != "---"
            ]
        if len(" ".join(prosa_abaixo)) < 200:
            alteradas.append(s)
            continue

        nums_bullets = set()
        for b in bullets:
            nums_bullets.update(set(_numeros(b)))
        nums_resto = _numeros_com_extenso(resto_texto) | h1_nums
        if nums_bullets - nums_resto:
            alteradas.append(s)
            continue

        pal_resto = _palavras_topico(resto_texto) | _entidades_paragrafo(resto_texto)
        todos_cobertos = True
        total_b = set()
        for b in bullets:
            pal_b = _palavras_topico(b) | _entidades_paragrafo(b)
            total_b.update(pal_b)
            if len(pal_b) >= 3 and len(pal_b & pal_resto) / len(pal_b) < 0.58:
                todos_cobertos = False
                break
        if todos_cobertos and total_b and (len(total_b & pal_resto) / len(total_b) >= 0.68):
            s = {"titulo": tit, "linhas": [linhas[0], ""] + resto_linhas}
        alteradas.append(s)

    return re.sub(r"\n{3,}", "\n\n", "\n\n".join("\n".join(s["linhas"]).strip() for s in alteradas if s["linhas"])).strip()


def limpar_sinopses_repetidas_subsecoes(texto):
    """Elimina repetições de sinopse e lembretes de data em subseções `###` quando já informados no `##`."""
    if not texto or not texto.strip():
        return texto

    secoes = _dividir_h2(texto)
    alteradas = []
    for s in secoes:
        tit = s["titulo"]
        if not tit or _eh_secao_especial_nao_fundir(tit, linhas=s["linhas"]):
            alteradas.append(s)
            continue

        conteudo, rabo = _separar_rabo(s["linhas"][1:])
        intro_txt, subs = _dividir_blocos_com_h3("\n".join(conteudo))
        if not subs:
            alteradas.append(s)
            continue

        vistos = []
        vistos_ents = set()
        vistos_nums = set()
        viu_estreia = False

        def _registrar(bloco):
            nonlocal viu_estreia
            nb = _norm_paragrafo(bloco)
            if len(nb) >= 55 or _eh_rodape_seo_curto(nb) or _eh_rodape_sinopse_seo(nb):
                vistos.append((nb, _tokens_paragrafo(nb)))
            ents = _entidades_paragrafo(bloco)
            if ents:
                vistos_ents.update(ents)
            vistos_nums.update(set(_numeros(bloco)))
            if _RE_BOILERPLATE_ESTREIA_SUB.search(bloco):
                viu_estreia = True

        for b_intro in re.split(r"\n{2,}", intro_txt):
            if b_intro.strip():
                _registrar(b_intro.strip())

        novas_subs = []
        for sub in subs:
            blocos_sub = [b.strip() for b in re.split(r"\n{2,}", "\n".join(sub["linhas"])) if b.strip()]
            mantidos = []
            for b in blocos_sub:
                eh_prosa = not b.startswith("#") and not re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", b) and b != "---"
                if not eh_prosa:
                    mantidos.append(b)
                    continue
                nb = _norm_paragrafo(b)
                tb = _tokens_paragrafo(nb)
                ents_b = _entidades_paragrafo(b)
                novos_nums = _numeros_fato_sem_credito(b) - vistos_nums
                coberto_ents = (len(ents_b & vistos_ents) / len(ents_b)) if ents_b else 0.0

                eh_estreia_rep = (
                    viu_estreia
                    and len(b) <= 340
                    and bool(_RE_BOILERPLATE_ESTREIA_SUB.search(b))
                    and not novos_nums
                    and (not ents_b or bool(ents_b & vistos_ents))
                )
                eh_sinopse_rep = (
                    bool(vistos)
                    and len(b) <= 520
                    and bool(_RE_BOILERPLATE_SINOPSE_SUB.search(b))
                    and not novos_nums
                    and len(ents_b) >= 2
                    and coberto_ents >= 0.70
                )
                eh_dup_literal = bool(vistos) and not novos_nums and _paragrafo_ja_visto(nb, tb, vistos)

                if (eh_estreia_rep or eh_sinopse_rep or eh_dup_literal) and (mantidos or len(blocos_sub) > 1):
                    continue
                mantidos.append(b)
                _registrar(b)

            if not mantidos and blocos_sub:
                mantidos = [blocos_sub[0]]
                _registrar(blocos_sub[0])
            novas_subs.append({"titulo": sub["titulo"], "linhas": "\n\n".join(mantidos).splitlines()})

        novas_linhas = [f"## {tit}"]
        if intro_txt:
            novas_linhas.extend(["", intro_txt])
        for sub_out in novas_subs:
            novas_linhas.extend(["", f"### {sub_out['titulo']}", ""] + sub_out["linhas"])
        novas_linhas.extend(rabo)
        alteradas.append({"titulo": tit, "linhas": novas_linhas})

    return re.sub(r"\n{3,}", "\n\n", "\n\n".join("\n".join(s["linhas"]).strip() for s in alteradas if s["linhas"])).strip()


def _prioridade_categoria_premiacao(titulo_cat):
    t = (titulo_cat or "").strip().lower()
    regras = (
        (10, r"\b(?:melhor\s+filme(?:\s+de\s+(?:drama|com[eé]dia))?|best\s+(?:motion\s+)?picture|jogo\s+do\s+ano|game\s+of\s+the\s+year)\b"),
        (9, r"\b(?:melhor\s+s[eé]rie|best\s+(?:drama|comedy|television)\s+series|miniss[eé]rie|limited\s+series)\b"),
        (8, r"\b(?:melhor\s+dire[cç][aã]o|best\s+director|melhor\s+roteiro|best\s+screenplay)\b"),
        (7, r"\b(?:melhor\s+at(?:or|riz)\s+em\s+filme|best\s+act(?:or|ress)\s+in\s+a\s+motion\s+picture|melhor\s+anima[cç][aã]o|best\s+animated)\b"),
        (6, r"\b(?:bilheteria|box\s+office|l[íi]ngua\s+n[aã]o-inglesa|international\s+feature|melhor\s+at(?:or|riz))\b"),
    )
    for peso, rx in regras:
        if re.search(rx, t):
            return peso
    return 1


def _titulo_em_lista_cfg(titulo, lista_cfg):
    tit_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(titulo or "").lower()).strip()
    if not tit_norm:
        return True
    for pat in (lista_cfg or ()):
        p_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(str(pat or "")).lower()).strip()
        if not p_norm:
            continue
        if tit_norm == p_norm or tit_norm.startswith(p_norm + " ") or p_norm in tit_norm:
            return True
    return False


def incorporar_destaques_curtos_no_giro(
    texto,
    idioma="pt",
    max_chars=None,
    criar_giro_se_ausente=False,
):
    """Absorve seções `##` de 1 único parágrafo curto (`< max_chars`) como bullet no `## Giro...`.

    Ignora seções protegidas (wrappers, agenda, mercado, receita, quiz), seções com `###` filhos,
    bullets ou callbacks de memória, e nunca reduz a edição a menos de 1 seção `##` principal.
    """
    stats = {"absorvidos": 0, "titulos": []}
    if not texto or not str(texto).strip():
        return texto, stats
    if not getattr(config, "CONSOLIDACAO_DESTAQUE_CURTO_GIRO_ATIVO", True):
        return texto, stats
    try:
        lim_chars = int(
            max_chars
            if max_chars is not None
            else getattr(config, "CONSOLIDACAO_DESTAQUE_CURTO_GIRO_MAX_CHARS", 280)
        )
        protegidos = getattr(config, "CONSOLIDACAO_DESTAQUE_CURTO_GIRO_PROTEGIDOS", None) or ()
        eh_en = str(idioma or "pt").strip().lower().startswith("en")
        secoes = _dividir_h2(texto)
        if not secoes:
            return texto, stats

        idx_giro = next(
            (i for i, s in enumerate(secoes) if s.get("titulo") and _RE_SECAO_GIRO_MANCHETES.match(s["titulo"])),
            None,
        )
        if idx_giro is None and not criar_giro_se_ausente:
            return texto, stats

        principais_nao_esp = [
            i for i, s in enumerate(secoes)
            if s.get("titulo")
            and not _eh_secao_especial_nao_fundir(s["titulo"])
            and not _titulo_em_lista_cfg(s["titulo"], protegidos)
        ]
        if len(principais_nao_esp) < 2:
            return texto, stats

        absorver_indices = []
        bullets_novos = []
        principais_restantes = len(principais_nao_esp)

        for idx_s, s in enumerate(secoes):
            tit = (s.get("titulo") or "").strip()
            if not tit or idx_s == idx_giro:
                continue
            if _eh_secao_especial_nao_fundir(tit) or _titulo_em_lista_cfg(tit, protegidos):
                continue
            if principais_restantes <= 1:
                continue
            miolo, _ = _separar_rabo(s["linhas"][1:])
            linhas_uteis = [ln.strip() for ln in miolo if ln.strip() and ln.strip() != "---"]
            if not linhas_uteis:
                continue
            # Protege seções com subseções, listas, callbacks de memória ou gabaritos de quiz.
            if any(
                ln.startswith("#")
                or ln.startswith(">")
                or re.match(r"^[-*•]\s+", ln)
                or re.match(r"^\d+\.\s+", ln)
                or re.search(r"\*\*(?:Resposta|Answer):\*\*", ln, re.I)
                for ln in linhas_uteis
            ):
                continue
            if len(linhas_uteis) != 1:
                continue
            corpo = re.sub(r"\s+", " ", linhas_uteis[0]).strip()
            if not (0 < len(corpo) < lim_chars):
                continue

            tit_limpo = re.sub(r"[:.;!?]+$", "", tit).strip()
            if _sem_acento_consolidacao(corpo).lower().startswith(_sem_acento_consolidacao(tit_limpo).lower()):
                bullet = f"- **{tit_limpo}:** {corpo}" if ":" not in corpo[: len(tit_limpo) + 3] else f"- {corpo}"
            else:
                bullet = f"- **{tit_limpo}:** {corpo}"
            absorver_indices.append(idx_s)
            bullets_novos.append(bullet)
            stats["titulos"].append(tit_limpo)
            principais_restantes -= 1

        if not absorver_indices:
            return texto, stats

        stats["absorvidos"] = len(absorver_indices)
        set_abs = set(absorver_indices)
        novas_secoes = []
        inserido_giro = False
        for idx_s, s in enumerate(secoes):
            if idx_s in set_abs:
                continue
            if idx_s == idx_giro:
                linhas_g = list(s["linhas"])
                while linhas_g and not linhas_g[-1].strip():
                    linhas_g.pop()
                if linhas_g and not re.match(r"^\s*[-*•]\s+", linhas_g[-1]):
                    linhas_g.append("")
                linhas_g.extend(bullets_novos)
                novas_secoes.append({**s, "linhas": linhas_g})
                inserido_giro = True
            else:
                novas_secoes.append(s)

        if not inserido_giro:
            tit_giro = "Quick Picks" if eh_en else "Giro Rápido"
            novas_secoes.append({"titulo": tit_giro, "linhas": [f"## {tit_giro}", ""] + bullets_novos})

        logger.info(
            f"destaque_curto_absorvido_giro: {len(bullets_novos)} seção(ões) curta(s) "
            f"incorporada(s) ao Giro ({', '.join(stats['titulos'][:4])})"
        )
        reconstruido = "\n\n".join(
            re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
            for s in novas_secoes
            if any(l.strip() for l in s["linhas"])
        )
        return re.sub(r"\n{3,}", "\n\n", reconstruido).strip(), stats
    except Exception as exc:
        logger.debug(f"[Consolidação] Incorporação de destaques curtos ignorada (fail-open): {exc}")
        return texto, stats


def _condensar_lista_inline_paragrafo(paragrafo, min_itens, max_preservar, eh_en=False):
    """Condensa parágrafos com `>= min_itens` nomes próprios curtos separados por vírgula."""
    if ":" not in paragrafo:
        return paragrafo, 0
    prefixo, resto = paragrafo.split(":", 1)
    if resto.count(",") < (min_itens - 2):
        return paragrafo, 0
    partes = [p.strip().rstrip(".") for p in re.split(r",\s*|\s+e\s+|\s+and\s+", resto.strip()) if p.strip()]
    # Só condensa quando a grande maioria dos trechos são nomes/itens curtos (evita cortar prosa normal com vírgulas).
    if len(partes) < min_itens:
        return paragrafo, 0
    curtos = sum(1 for p in partes if 1 <= len(p.split()) <= 5 and len(p) <= 42)
    if curtos / max(1, len(partes)) < 0.75:
        return paragrafo, 0
    mantidos = partes[:max_preservar]
    omitidos = len(partes) - max_preservar
    tpl_inline = (
        str(getattr(config, "CONSOLIDACAO_LISTA_LONGA_INLINE_EN", "") or ", along with {omitidos} other smaller items from the period.")
        if eh_en
        else str(getattr(config, "CONSOLIDACAO_LISTA_LONGA_INLINE_PT", "") or ", além de outros {omitidos} itens menores do período.")
    )
    sufixo = tpl_inline.format(omitidos=omitidos)
    return f"{prefixo.strip()}: {', '.join(mantidos)}{sufixo}", omitidos


def _extrair_chave_item_lista_valor(linha_item):
    """Extrai (entidade_norm, valor_num) de bullets de lista financeira/transferência para dedup pré-corte."""
    limpo = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", str(linha_item or "")).strip()
    m_val = re.search(r"(\d+(?:[.,]\d+)?)\s*(milh[õo]es|bilh[õo]es|milh[ãa]o|bilh[ãa]o)", limpo, re.I)
    if not m_val:
        return "", ""
    val_norm = re.sub(r"\s+", " ", f"{m_val.group(1)} {m_val.group(2).lower()}".replace("milhoes", "milhoes").replace("milhões", "milhoes").replace("bilhoes", "bilhoes").replace("bilhões", "bilhoes"))
    m_ent = re.match(r"^\*{0,2}([A-ZÀ-Ý][^(:*\n]{2,45}?)(?:\s*\([^)]*\))?(?:\*{0,2}\s*:|\s*\()", limpo)
    if not m_ent:
        return "", ""
    ent_norm = _sem_acento_consolidacao(m_ent.group(1)).lower().strip()
    return (ent_norm, val_norm) if len(ent_norm) >= 4 else ("", "")


def _item_lista_duplicado_na_prosa(linha_item, prosa_acima_norm):
    """Verifica se o mesmo jogador/item + mesmo valor monetário já foram citados na prosa imediatamente acima."""
    if not prosa_acima_norm:
        return False
    ent_norm, val_norm = _extrair_chave_item_lista_valor(linha_item)
    if not ent_norm or not val_norm:
        return False
    num_tok = val_norm.split()[0]
    if ent_norm not in prosa_acima_norm:
        return False
    # Confere se o valor exato aparece próximo ao nome (janela de 140 chars) para evitar falso positivo.
    for m_e in re.finditer(re.escape(ent_norm), prosa_acima_norm):
        janela = prosa_acima_norm[max(0, m_e.start() - 60):m_e.end() + 140]
        if re.search(rf"(?<!\d){re.escape(num_tok)}(?!\d)\s*(?:milhoes|milhao|bilhoes|bilhao)", janela):
            return True
    return False


def condensar_listas_longas_materia(texto, idioma="pt", min_itens=None, max_preservar=None):
    """Condensa listas gigantes não-premiação (`>= 12` itens) em matérias comuns preservando tabelas/placares.

    Trata bullets separados apenas por linhas em branco como um único bloco lógico de lista e remove
    itens já citados (mesmo nome + mesmo valor) na prosa imediatamente acima antes de reter os principais.
    """
    stats = {"listas_condensadas": 0, "itens_omitidos": 0, "itens_deduplicados": 0}
    if not texto or not str(texto).strip():
        return texto, stats
    try:
        lim_min = int(
            min_itens
            if min_itens is not None
            else getattr(config, "CONSOLIDACAO_LISTA_LONGA_MIN_ITENS", 12)
        )
        n_keep = int(
            max_preservar
            if max_preservar is not None
            else getattr(config, "CONSOLIDACAO_LISTA_LONGA_MAX_PRESERVAR", 8)
        )
        protegidos = getattr(config, "CONSOLIDACAO_LISTA_LONGA_PROTEGIDOS", None) or ()
        eh_en = str(idioma or "pt").strip().lower().startswith("en")
        secoes = _dividir_h2(texto)
        if not secoes:
            return texto, stats

        alterou_global = False
        novas_secoes = []
        for s in secoes:
            tit = (s.get("titulo") or "").strip()
            if not tit or _titulo_em_lista_cfg(tit, protegidos) or _RE_TITULO_PREMIACAO_EXT.search(tit):
                novas_secoes.append(s)
                continue
            # Nunca condensa seções de quiz ou que contenham bloco pergunta+gabarito para não mutilar alternativas.
            corpo_sec_chk = "\n".join((s.get("linhas") or [])[1:])
            if _RE_SECAO_QUIZ_TITULO.search(_sem_acento_consolidacao(tit).lower()) or (
                _RE_GABARITO_QUIZ.search(corpo_sec_chk) and "?" in corpo_sec_chk
            ):
                novas_secoes.append(s)
                continue

            linhas = list(s["linhas"])
            linhas_out = [linhas[0]]
            prosa_buffer = []
            i = 1
            alterou_sec = False
            while i < len(linhas):
                ln = linhas[i]
                if ln.strip().startswith("### "):
                    prosa_buffer = []
                    linhas_out.append(ln)
                    i += 1
                    continue

                # 1) Bloco lógico contínuo de bullets `- ` ou itens numerados `1. ` (ignora linhas em branco entre grupos).
                eh_item = bool(re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", ln))
                if eh_item:
                    j = i
                    while j < len(linhas):
                        if re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", linhas[j]):
                            j += 1
                            continue
                        if not linhas[j].strip():
                            k = j
                            while k < len(linhas) and not linhas[k].strip():
                                k += 1
                            if k < len(linhas) and re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", linhas[k]):
                                j = k + 1
                                continue
                        break
                    itens_bloco = [x for x in linhas[i:j] if re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", x)]
                    perguntas_num_bloco = sum(
                        1 for x in itens_bloco if re.match(r"^\s*\d+[.)]\s+.*\?", x)
                    )
                    tem_sub_bullet_indent = any(re.match(r"^\s{2,}[-*•]\s+", x) for x in itens_bloco)
                    if perguntas_num_bloco >= 2 or (perguntas_num_bloco >= 1 and tem_sub_bullet_indent):
                        linhas_out.extend(linhas[i:j])
                        prosa_buffer = []
                        i = j
                        continue
                    if len(itens_bloco) >= lim_min:
                        prosa_acima_norm = _sem_acento_consolidacao(" ".join(prosa_buffer)).lower()
                        itens_unicos = []
                        dedup_n = 0
                        for it in itens_bloco:
                            if _item_lista_duplicado_na_prosa(it, prosa_acima_norm):
                                dedup_n += 1
                                continue
                            itens_unicos.append(it)
                        stats["itens_deduplicados"] += dedup_n
                        if len(itens_unicos) > n_keep:
                            mantidos = itens_unicos[:n_keep]
                            omitidos = len(itens_unicos) - n_keep
                            linhas_out.extend(mantidos)
                            tpl_resumo = (
                                str(getattr(config, "CONSOLIDACAO_LISTA_LONGA_RESUMO_EN", "") or "- **Other items ({omitidos}):** other smaller items from the period.")
                                if eh_en
                                else str(getattr(config, "CONSOLIDACAO_LISTA_LONGA_RESUMO_PT", "") or "- **Demais itens ({omitidos}):** outras movimentações menores do período.")
                            )
                            nota = tpl_resumo.format(omitidos=omitidos)
                            linhas_out.append(nota)
                            stats["itens_omitidos"] += omitidos
                        else:
                            linhas_out.extend(itens_unicos)
                        alterou_sec = True
                        stats["listas_condensadas"] += 1
                    else:
                        linhas_out.extend(linhas[i:j])
                    prosa_buffer = []
                    i = j
                    continue

                # 2) Lista inline separada por vírgula em um único parágrafo
                if ln.strip() and not ln.strip().startswith(("#", ">", "|")):
                    novo_p, n_om = _condensar_lista_inline_paragrafo(ln, lim_min, n_keep, eh_en=eh_en)
                    if n_om > 0:
                        linhas_out.append(novo_p)
                        alterou_sec = True
                        stats["listas_condensadas"] += 1
                        stats["itens_omitidos"] += n_om
                        prosa_buffer.append(novo_p)
                        i += 1
                        continue
                    prosa_buffer.append(ln)

                linhas_out.append(ln)
                i += 1

            if alterou_sec:
                alterou_global = True
                novas_secoes.append({**s, "linhas": linhas_out})
            else:
                novas_secoes.append(s)

        if not alterou_global:
            return texto, stats
        logger.info(
            f"lista_longa_condensada: {stats['listas_condensadas']} lista(s) "
            f"({stats['itens_omitidos']} item(ns) resumido(s), {stats['itens_deduplicados']} duplicado(s) pré-corte)"
        )
        reconstruido = "\n\n".join(
            re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
            for s in novas_secoes
            if any(l.strip() for l in s["linhas"])
        )
        return re.sub(r"\n{3,}", "\n\n", reconstruido).strip(), stats
    except Exception as exc:
        logger.debug(f"[Consolidação] Condensação de listas longas ignorada (fail-open): {exc}")
        return texto, stats

def condensar_premiacoes_extensas(texto, max_categorias=8):
    """Condensa listas gigantes de categorias de premiação (>= 10 subseções de bullets) preservando destaques narrativos."""
    if not texto or not texto.strip() or max_categorias < 1:
        return texto

    secoes = _dividir_h2(texto)
    alteradas = []
    for s in secoes:
        tit = s["titulo"]
        if not tit or not _RE_TITULO_PREMIACAO_EXT.search(tit):
            alteradas.append(s)
            continue

        conteudo, rabo = _separar_rabo(s["linhas"][1:])
        intro_txt, subs = _dividir_blocos_com_h3("\n".join(conteudo))
        cat_indices = []
        for idx_sub, sub in enumerate(subs):
            nao_vazias = [l.strip() for l in sub["linhas"] if l.strip()]
            if nao_vazias and all(re.match(r"^[-*•]\s+", l) for l in nao_vazias):
                cat_indices.append(idx_sub)

        if len(cat_indices) < 10:
            alteradas.append(s)
            continue

        rankeadas = sorted(
            cat_indices,
            key=lambda idx: (-_prioridade_categoria_premiacao(subs[idx]["titulo"]), idx),
        )
        manter_set = set(rankeadas[:max_categorias])

        novas_linhas = [f"## {tit}"]
        if intro_txt:
            novas_linhas.extend(["", intro_txt])

        omitidas = []
        inseriu_resumo_omitidas = False
        for idx_sub, sub in enumerate(subs):
            if idx_sub in cat_indices:
                if idx_sub in manter_set:
                    novas_linhas.extend(["", f"### {sub['titulo']}", ""] + sub["linhas"])
                else:
                    primeiro_item = next(
                        (re.sub(r"^\s*[-*•]\s+", "", l).strip() for l in sub["linhas"] if l.strip()),
                        "",
                    )
                    primeiro_item = re.sub(r"\*\*([^*]+)\*\*", r"\1", primeiro_item)
                    if len(primeiro_item) > 45:
                        primeiro_item = primeiro_item[:42].rstrip() + "..."
                    omitidas.append(f"{sub['titulo']} ({primeiro_item})" if primeiro_item else sub["titulo"])
            else:
                if omitidas and not inseriu_resumo_omitidas:
                    novas_linhas.extend(["", f"- **Demais categorias ({len(omitidas)}):** " + "; ".join(omitidas[:6]) + ("." if len(omitidas) <= 6 else ", entre outras.")])
                    inseriu_resumo_omitidas = True
                novas_linhas.extend(["", f"### {sub['titulo']}", ""] + sub["linhas"])

        if omitidas and not inseriu_resumo_omitidas:
            novas_linhas.extend(["", f"- **Demais categorias ({len(omitidas)}):** " + "; ".join(omitidas[:6]) + ("." if len(omitidas) <= 6 else ", entre outras.")])

        novas_linhas.extend(rabo)
        alteradas.append({"titulo": tit, "linhas": novas_linhas})

    return re.sub(r"\n{3,}", "\n\n", "\n\n".join("\n".join(s["linhas"]).strip() for s in alteradas if s["linhas"])).strip()


def realocar_em_alta_em_baixa(texto):
    """Move blocos `### Em alta` / `### Em baixa` (MoneyDrops) pendurados fora de `Fechamento de Mercado` para o lugar certo."""
    if not texto or not texto.strip() or not _RE_FECHAMENTO_MERCADO.search(texto):
        return texto
    linhas = texto.splitlines()
    blocos_movidos = []
    limpas = []
    em_fechamento = False
    i = 0
    while i < len(linhas):
        linha = linhas[i]
        m_h = _HEADING.match(linha)
        if m_h:
            nivel = len(m_h.group(1))
            if _RE_FECHAMENTO_MERCADO.match(linha):
                em_fechamento = True
            elif nivel == 2 and not _RE_EM_ALTA_BAIXA.match(linha):
                em_fechamento = False
        m_ab = _RE_EM_ALTA_BAIXA.match(linha)
        if m_ab and not em_fechamento:
            nivel_ab = len(m_ab.group(1))
            bloco = [f"### {m_ab.group(2).strip()}"]
            j = i + 1
            while j < len(linhas):
                m_nx = _HEADING.match(linhas[j])
                if m_nx and len(m_nx.group(1)) <= nivel_ab:
                    break
                bloco.append(linhas[j])
                j += 1
            miolo_b, _ = _separar_rabo(bloco)
            if len(miolo_b) > 1:
                blocos_movidos.append(miolo_b)
            i = j
            continue
        limpas.append(linha)
        i += 1

    if not blocos_movidos:
        return texto

    # Insere os blocos ao fim da seção Fechamento de Mercado, sem repetir ativos já listados lá
    idx_fech = next((idx for idx, l in enumerate(limpas) if _RE_FECHAMENTO_MERCADO.match(l)), None)
    if idx_fech is None:
        return texto
    nivel_fech = len(_HEADING.match(limpas[idx_fech]).group(1))
    idx_fim = idx_fech + 1
    while idx_fim < len(limpas):
        m_nx = _HEADING.match(limpas[idx_fim])
        if m_nx and len(m_nx.group(1)) <= nivel_fech:
            break
        idx_fim += 1

    texto_fech_low = "\n".join(limpas[idx_fech:idx_fim]).lower()
    extra = []
    for bloco in blocos_movidos:
        cab = bloco[0]
        itens = []
        for l in bloco[1:]:
            if re.match(r"^\s*[-*•]\s+", l):
                m_rot = re.match(r"^\s*[-*•]\s+\*{0,2}([^:*\n(]{3,40})", l)
                rot = (m_rot.group(1).strip().lower() if m_rot else "")
                if rot and rot in texto_fech_low and not (set(_numeros(l)) - set(_numeros(texto_fech_low))):
                    continue
            itens.append(l)
        if any(re.match(r"^\s*[-*•]\s+", l) for l in itens):
            extra.extend(["", cab, ""] + [l for l in itens if l.strip()])

    if not extra:
        return re.sub(r"\n{3,}", "\n\n", "\n".join(limpas)).strip()

    saida = limpas[:idx_fim] + extra + [""] + limpas[idx_fim:]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip()


_ATIVOS_PRIMARIOS_MERCADO = (
    "ibovespa", "dólar", "dolar", "euro", "s&p 500", "nasdaq", "dow jones", "bitcoin", "ouro", "petróleo", "petroleo", "ifix"
)


_RE_FECHAMENTO_DIA_PURO = re.compile(
    r"^(?:caiu|subiu|fechou|recuou|avan[çc]ou|operou|cotad[oa]|encerrou|terminou|est[áa]vel|em\s+(?:alta|queda))\b",
    re.I,
)
_RE_PERIODO_ACUMULADO = re.compile(r"\b(?:m[êe]s|ano|semana|acumulad[oa]|trimestre)\b", re.I)


def normalizar_rankings_h3_em_bullets(texto):
    """Converte sequências de 3+ subtítulos `###` numerados curtos (rankings 1º/2º/3º) em lista de bullets."""
    if not texto or "### " not in texto:
        return texto
    secoes = _dividir_h2(texto)
    alteradas = []
    houve_mudanca = False
    for s in secoes:
        linhas = s["linhas"]
        if not s["titulo"] or not any(_RE_RANKING_H3.match(l) for l in linhas):
            alteradas.append(s)
            continue

        # Agrupa eventuais blocos `### Nº ...` consecutivos com exatamente 1 parágrafo curto cada.
        blocos_pre = []
        itens_rank = []
        em_rank = False
        idx = 0
        while idx < len(linhas):
            m_r = _RE_RANKING_H3.match(linhas[idx])
            if m_r:
                em_rank = True
                tit_item = m_r.group(1).strip()
                j = idx + 1
                corpo_item = []
                while j < len(linhas) and not linhas[j].startswith("#"):
                    if linhas[j].strip():
                        corpo_item.append(linhas[j].strip())
                    j += 1
                eh_item_curto = (
                    len(corpo_item) == 1
                    and not re.match(r"^\s*[-*•]\s+", corpo_item[0])
                    and corpo_item[0] != "---"
                    and len(corpo_item[0]) <= 500
                )
                itens_rank.append((tit_item, corpo_item, eh_item_curto, linhas[idx:j]))
                idx = j
                continue
            if em_rank:
                break
            blocos_pre.append(linhas[idx])
            idx += 1

        # Só converte quando o bloco termina com >= 3 itens numerados consecutivos curtos.
        if (
            idx == len(linhas)
            and len(itens_rank) >= 3
            and all(curto for _, _, curto, _ in itens_rank)
        ):
            bullets = [f"- **{tit_i}:** {corp_i[0]}" for tit_i, corp_i, _, _ in itens_rank]
            while blocos_pre and not blocos_pre[-1].strip():
                blocos_pre.pop()
            novas_l = blocos_pre + [""] + bullets
            alteradas.append({"titulo": s["titulo"], "linhas": novas_l})
            houve_mudanca = True
        else:
            alteradas.append(s)

    if not houve_mudanca:
        return texto
    return re.sub(
        r"\n{3,}",
        "\n\n",
        "\n\n".join("\n".join(s["linhas"]).strip() for s in alteradas if s["linhas"]),
    ).strip()


def _normalizar_chave_ativo_mercado(rotulo):
    """Normaliza nome/ticker de ativo de mercado para agrupar duplicatas como 'Minerva' e 'Minerva (BEEF3)'."""
    raw = re.sub(r"[*`]+", "", str(rotulo or "")).strip()
    # Remove ticker entre parênteses no final (ex.: 'Minerva (BEEF3)' -> 'Minerva')
    sem_ticker = re.sub(r"\s*\(\s*[A-Z]{2,6}\d{0,2}\s*\)\s*$", "", raw).strip()
    # Remove classe de ação B3 solta no fim (ON/PN/UNT)
    sem_classe = re.sub(r"\s+(?:ON|PN[AB]?|UNT|UNIT)\s*$", "", sem_ticker, flags=re.I).strip()
    norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(sem_classe).lower()).strip()
    for a in _ATIVOS_PRIMARIOS_MERCADO:
        a_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(a).lower()).strip()
        if norm == a_norm or norm.startswith(a_norm + " "):
            return f"primario:{a_norm}"
    return norm


def encontrar_ativos_mercado_duplicados(texto):
    """Identifica ativos/empresas repetidos em bullets dentro de `Fechamento de Mercado`."""
    if not texto or not str(texto).strip() or not _RE_FECHAMENTO_MERCADO.search(texto):
        return []
    try:
        linhas = str(texto).splitlines()
        idx_fech = next((i for i, l in enumerate(linhas) if _RE_FECHAMENTO_MERCADO.match(l)), None)
        if idx_fech is None:
            return []
        nivel_fech = len(_HEADING.match(linhas[idx_fech]).group(1))
        idx_fim = idx_fech + 1
        while idx_fim < len(linhas):
            m_nx = _HEADING.match(linhas[idx_fim])
            if m_nx and len(m_nx.group(1)) <= nivel_fech:
                break
            idx_fim += 1

        vistos = {}
        duplicados = []
        sub_atual = ""
        for l in linhas[idx_fech:idx_fim]:
            m_h = _HEADING.match(l)
            if m_h and len(m_h.group(1)) == 3:
                sub_atual = _norm_titulo_chave(m_h.group(2))
                continue
            m_b = re.match(r"^\s*[-*•]\s+\*{0,2}([^:*\n]{2,55}):\*{0,2}\s*(.+)$", l)
            if not m_b:
                continue
            rot_raw = m_b.group(1).strip()
            chave = _normalizar_chave_ativo_mercado(rot_raw)
            if not chave:
                continue
            chave_escopo = chave if chave.startswith("primario:") else f"{sub_atual}|{chave}"
            if chave_escopo in vistos:
                duplicados.append(rot_raw)
            else:
                vistos[chave_escopo] = rot_raw
        return duplicados
    except Exception:
        return []


def _colapsar_subsecoes_mercado_repetidas(bloco):
    """Funde blocos `### Em alta` / `### Em baixa` repetidos dentro de `Fechamento de Mercado` preservando a ordem."""
    if not bloco:
        return bloco
    saida_topo = []
    subs_ordem = []
    subs_mapa = {}
    sub_atual = None
    for l in bloco:
        m_h = _HEADING.match(l)
        if m_h and len(m_h.group(1)) == 3:
            chave_sub = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(m_h.group(2)).lower()).strip()
            if chave_sub in subs_mapa:
                sub_atual = subs_mapa[chave_sub]
            else:
                sub_atual = {"cab": l, "linhas": []}
                subs_mapa[chave_sub] = sub_atual
                subs_ordem.append(sub_atual)
            continue
        if sub_atual is None:
            saida_topo.append(l)
        else:
            if l.strip() or (sub_atual["linhas"] and sub_atual["linhas"][-1].strip()):
                sub_atual["linhas"].append(l)
    resultado = list(saida_topo)
    for sub in subs_ordem:
        while resultado and not resultado[-1].strip():
            resultado.pop()
        resultado.extend(["", sub["cab"], ""])
        linhas_s = [ln for ln in sub["linhas"] if ln.strip()]
        resultado.extend(linhas_s)
    return resultado


_RE_SINAL_POSITIVO_MERCADO = re.compile(
    r"(?:\b(?:alta\s+de|subi(?:u|ram)|avan[çc](?:ou|aram)|dispar(?:ou|aram)|valoriz(?:ou|a[çc][ãa]o)|fech(?:ou|aram)\s+em\s+alta)\b|"
    r"(?<!\d)\+\d+(?:[.,]\d+)?%)",
    re.I,
)
_RE_SINAL_EXTERIOR_MERCADO = re.compile(
    r"(?:US\\?\$|€|\b(?:Wall\s+Street|Nasdaq|NYSE|EUA|S&P\s*500)\b)",
    re.I,
)


def separar_destaques_internacionais_fechamento_mercado(texto):
    """Insere `**Destaques internacionais**` antes de bloco de ações estrangeiras solto após `**Em baixa**`."""
    if not texto or not str(texto).strip() or not _RE_FECHAMENTO_MERCADO.search(texto):
        return texto
    try:
        linhas = str(texto).splitlines()
        idx_fech = next((i for i, l in enumerate(linhas) if _RE_FECHAMENTO_MERCADO.match(l)), None)
        if idx_fech is None:
            return texto
        nivel_fech = len(_HEADING.match(linhas[idx_fech]).group(1))
        idx_fim = idx_fech + 1
        while idx_fim < len(linhas):
            m_nx = _HEADING.match(linhas[idx_fim])
            if m_nx and len(m_nx.group(1)) <= nivel_fech:
                break
            idx_fim += 1

        rotulo = (
            getattr(config, "CONSOLIDACAO_ROTULO_DESTAQUES_INTERNACIONAIS_MERCADO", "**Destaques internacionais**")
            or "**Destaques internacionais**"
        ).strip()
        bloco = linhas[idx_fech:idx_fim]
        novo_bloco = []
        estado = "outro"
        bullets_em_baixa = []
        viu_linha_vazia_apos_baixa = False
        i = 0
        alterou = False

        while i < len(bloco):
            ln = bloco[i]
            st = ln.strip()
            st_norm = _sem_acento_consolidacao(st).lower().strip("*: ")
            m_h = _HEADING.match(ln)

            if m_h and len(m_h.group(1)) == 3:
                if "em alta" in st_norm:
                    estado = "em_alta"
                elif "em baixa" in st_norm:
                    estado = "em_baixa"
                    bullets_em_baixa = []
                    viu_linha_vazia_apos_baixa = False
                elif "internaciona" in st_norm or "exterior" in st_norm or "wall street" in st_norm:
                    estado = "internacional"
                else:
                    estado = "outro"
                novo_bloco.append(ln)
                i += 1
                continue

            if re.fullmatch(r"\*{2}[^*\n]{2,60}\*{2}:?", st):
                if st_norm == "em alta":
                    estado = "em_alta"
                elif st_norm == "em baixa":
                    estado = "em_baixa"
                    bullets_em_baixa = []
                    viu_linha_vazia_apos_baixa = False
                elif "internaciona" in st_norm or "exterior" in st_norm or "wall street" in st_norm:
                    estado = "internacional"
                else:
                    estado = "outro"
                novo_bloco.append(ln)
                i += 1
                continue

            if not st:
                if estado == "em_baixa" and bullets_em_baixa:
                    viu_linha_vazia_apos_baixa = True
                novo_bloco.append(ln)
                i += 1
                continue

            if estado == "em_baixa" and re.match(r"^\s*[-*•]\s+", ln):
                if not viu_linha_vazia_apos_baixa:
                    bullets_em_baixa.append(ln)
                    novo_bloco.append(ln)
                    i += 1
                    continue
                # Por quê: após linha em branco em `**Em baixa**`, um novo bloco de bullets com altas ou moeda estrangeira sem rótulo pertence a destaques internacionais.
                j = i
                grupo = []
                while j < len(bloco) and re.match(r"^\s*[-*•]\s+", bloco[j]):
                    grupo.append(bloco[j])
                    j += 1
                texto_grupo = "\n".join(grupo)
                tem_sinal_positivo = any(_RE_SINAL_POSITIVO_MERCADO.search(g) for g in grupo)
                baixa_tem_reais = any(re.search(r"R\\?\$", b) for b in bullets_em_baixa)
                grupo_tem_reais = bool(re.search(r"R\\?\$", texto_grupo))
                grupo_eh_exterior = bool(_RE_SINAL_EXTERIOR_MERCADO.search(texto_grupo))
                if tem_sinal_positivo or (baixa_tem_reais and not grupo_tem_reais and grupo_eh_exterior):
                    nomes = []
                    for g in grupo[:3]:
                        m_n = re.match(r"^\s*[-*•]\s+\*{0,2}([^:*\n]{2,40})", g)
                        if m_n:
                            nomes.append(m_n.group(1).strip())
                    novo_bloco.append(rotulo)
                    novo_bloco.extend(grupo)
                    estado = "internacional"
                    alterou = True
                    logger.info(
                        f"Fechamento de Mercado: inserido '{rotulo}' antes de bloco solto pós-Em baixa "
                        f"({len(grupo)} ativo(s): {', '.join(nomes) or 'internacionais'})."
                    )
                    i = j
                    continue

            novo_bloco.append(ln)
            i += 1

        if not alterou:
            return texto
        saida = linhas[:idx_fech] + novo_bloco + linhas[idx_fim:]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip()
    except Exception as exc:
        logger.warning(f"Erro ao separar destaques internacionais no Fechamento de Mercado (fail-open): {exc}")
        return texto


def deduplicar_fechamento_mercado(texto):
    """Mescla bullets repetidos dentro de `Fechamento de Mercado`, preservando contexto analítico sem duplicar/conflitar fechamentos."""
    if not texto or not texto.strip() or not _RE_FECHAMENTO_MERCADO.search(texto):
        return texto
    try:
        linhas = texto.splitlines()
        idx_fech = next((i for i, l in enumerate(linhas) if _RE_FECHAMENTO_MERCADO.match(l)), None)
        if idx_fech is None:
            return texto
        nivel_fech = len(_HEADING.match(linhas[idx_fech]).group(1))
        idx_fim = idx_fech + 1
        while idx_fim < len(linhas):
            m_nx = _HEADING.match(linhas[idx_fim])
            if m_nx and len(m_nx.group(1)) <= nivel_fech:
                break
            idx_fim += 1

        bloco = _colapsar_subsecoes_mercado_repetidas(linhas[idx_fech:idx_fim])
        vistos_ativo = {}
        vistos_empresa = {}
        novo_bloco = []
        sub_atual = ""
        for l in bloco:
            m_h = _HEADING.match(l)
            if m_h and len(m_h.group(1)) == 3:
                sub_atual = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(m_h.group(2)).lower()).strip()
                novo_bloco.append(l)
                continue
            m_b = re.match(r"^\s*[-*•]\s+\*{0,2}([^:*\n]{2,55}):\*{0,2}\s*(.+)$", l)
            if m_b:
                rot_raw = m_b.group(1).strip()
                chave_norm = _normalizar_chave_ativo_mercado(rot_raw)
                corpo_b = m_b.group(2).strip()
                if chave_norm.startswith("primario:"):
                    ativo = chave_norm
                    pos_ant = vistos_ativo.get(ativo)
                    if pos_ant is not None:
                        nums_ant = set(_numeros(novo_bloco[pos_ant]))
                        nums_nov = set(_numeros(l))
                        frases = [f.strip() for f in re.split(r"(?<=[.!?])\s+", corpo_b) if f.strip()]
                        extras_analiticos = (
                            [f.rstrip(".") for f in frases[1:] if f.strip()]
                            if (frases and _RE_FECHAMENTO_DIA_PURO.match(frases[0]) and not _RE_PERIODO_ACUMULADO.search(frases[0]))
                            else []
                        )
                        if not (nums_nov - nums_ant):
                            if not extras_analiticos:
                                continue
                            complemento = ". ".join(extras_analiticos)
                        elif frases and _RE_FECHAMENTO_DIA_PURO.match(frases[0]) and not _RE_PERIODO_ACUMULADO.search(frases[0]):
                            if not extras_analiticos:
                                continue
                            complemento = ". ".join(extras_analiticos)
                        else:
                            complemento = corpo_b.rstrip(".")
                        base = novo_bloco[pos_ant].rstrip().rstrip(".")
                        novo_bloco[pos_ant] = f"{base}; {complemento}."
                        logger.info(f"Fechamento de Mercado: mesclado índice duplicado '{rot_raw}'.")
                        continue
                    vistos_ativo[ativo] = len(novo_bloco)
                else:
                    chave_emp = f"{sub_atual}|{chave_norm}"
                    pos_emp = vistos_empresa.get(chave_emp)
                    if pos_emp is not None:
                        base_linha = novo_bloco[pos_emp]
                        corpo_ant = re.sub(r"^\s*[-*•]\s+\*{0,2}[^:*\n]{2,55}:\*{0,2}\s*", "", base_linha).strip()
                        nums_ant = set(_numeros(base_linha))
                        nums_nov = set(_numeros(l))
                        norm_ant = _sem_acento_consolidacao(corpo_ant).lower()
                        norm_nov = _sem_acento_consolidacao(corpo_b).lower()
                        # Só acrescenta se trouxer número inédito ou informação textual substantiva ausente do bullet base.
                        toks_ant = _tokens_paragrafo(_norm_paragrafo(corpo_ant))
                        toks_nov = _tokens_paragrafo(_norm_paragrafo(corpo_b))
                        novas_palavras = toks_nov - toks_ant
                        if norm_nov in norm_ant or (not (nums_nov - nums_ant) and len(novas_palavras) <= 1):
                            logger.info(f"Fechamento de Mercado: removido ativo duplicado redundante '{rot_raw}'.")
                            continue
                        # Evita repetir variação percentual já presente no bullet base ao incorporar preço/motivo novo.
                        frases_b = [f.strip().rstrip(".") for f in re.split(r"(?<=[.;])\s+", corpo_b) if f.strip()]
                        partes_novas = []
                        for fr in frases_b:
                            toks_fr = _tokens_paragrafo(_norm_paragrafo(fr))
                            nums_fr = set(_numeros(fr))
                            if (nums_fr - nums_ant) or len(toks_fr - toks_ant) >= 2:
                                partes_novas.append(fr)
                        complemento = "; ".join(partes_novas) if partes_novas else corpo_b.rstrip(".")
                        base = base_linha.rstrip().rstrip(".")
                        novo_bloco[pos_emp] = f"{base}; {complemento}."
                        logger.info(f"Fechamento de Mercado: unificado ativo duplicado '{rot_raw}'.")
                        continue
                    vistos_empresa[chave_emp] = len(novo_bloco)
            novo_bloco.append(l)

        saida = linhas[:idx_fech] + novo_bloco + linhas[idx_fim:]
        resultado_dedup = re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip()
        return separar_destaques_internacionais_fechamento_mercado(resultado_dedup)
    except Exception as exc:
        logger.warning(f"Erro ao deduplicar Fechamento de Mercado (fail-open): {exc}")
        return texto


def _detectar_plataforma_e_mes(titulo):
    low = (titulo or "").lower()
    m_mes = re.search(rf"\b({_MESES_CATALOGO})\b", low)
    mes = m_mes.group(1) if m_mes else ""
    plats = [p for p in _PLATAFORMAS_CATALOGO if p in low]
    return (plats[0] if len(plats) == 1 and "streaming" not in low else ""), mes


def condensar_catalogos_mensais_detalhado(texto, max_itens_por_plataforma=5):
    """Remove listas mensais duplicadas de 1 plataforma e condensa catálogos extensos (>7 itens por bloco) em destaques."""
    info = {"secoes_duplicadas_removidas": [], "blocos_condensados": 0, "itens_omitidos": 0}
    if not texto or not texto.strip():
        return texto, info

    secoes = _dividir_h2(texto)
    # 1) Identifica catálogos gerais multi-plataforma e quais (mes, plataforma) já cobrem
    cobertos_geral = set()
    for s in secoes:
        tit = s["titulo"] or ""
        if not _RE_TITULO_CATALOGO_MENSAL.search(tit):
            continue
        plat_unica, mes = _detectar_plataforma_e_mes(tit)
        if not plat_unica and mes:
            corpo_low = "\n".join(s["linhas"]).lower()
            for p in _PLATAFORMAS_CATALOGO:
                if p in corpo_low:
                    cobertos_geral.add((mes, p.replace("+", " plus")))

    # 2) Filtra duplicatas de plataforma única e condensa blocos longos de bullets em catálogos mensais
    novas_secoes = []
    for s in secoes:
        tit = s["titulo"] or ""
        if not _RE_TITULO_CATALOGO_MENSAL.search(tit):
            novas_secoes.append(s)
            continue
        plat_unica, mes = _detectar_plataforma_e_mes(tit)
        if plat_unica and mes and (mes, plat_unica.replace("+", " plus")) in cobertos_geral:
            info["secoes_duplicadas_removidas"].append(tit)
            continue

        linhas_sec = s["linhas"]
        # 2a) Catálogo mensal estruturado em múltiplos subtítulos ### por obra (ex.: Lançamentos nos cinemas com 15 ###)
        intro_h3 = []
        blocos_h3 = []
        bloco_h3_atual = None
        for linha_s in linhas_sec:
            if linha_s.startswith("### "):
                bloco_h3_atual = {"titulo": linha_s[4:].strip(), "linhas": [linha_s]}
                blocos_h3.append(bloco_h3_atual)
            elif bloco_h3_atual is None:
                intro_h3.append(linha_s)
            else:
                bloco_h3_atual["linhas"].append(linha_s)

        eh_lista_h3_por_obra = (
            len(blocos_h3) > max_itens_por_plataforma + 2
            and all(
                sum(1 for l in bh["linhas"][1:] if re.match(r"^\s*[-*•]\s+", l)) < 2
                for bh in blocos_h3
            )
        )
        if eh_lista_h3_por_obra:
            mantidos_h3 = blocos_h3[:max_itens_por_plataforma]
            cortados_h3 = blocos_h3[max_itens_por_plataforma:]
            titulos_extra = ", ".join(bh["titulo"] for bh in cortados_h3)
            saida_sec = list(intro_h3)
            for bh in mantidos_h3:
                saida_sec.extend([""] + bh["linhas"])
            saida_sec.append("")
            saida_sec.append(
                f"- *Além de outros {len(cortados_h3)} lançamentos previstos no mês: {titulos_extra}.*"
            )
            info["blocos_condensados"] += 1
            info["itens_omitidos"] += len(cortados_h3)
            novas_secoes.append({"titulo": s["titulo"], "linhas": saida_sec})
            continue

        # 2b) Catálogo mensal estruturado em listas longas de bullets por plataforma
        saida_sec = []
        i = 0
        while i < len(linhas_sec):
            if re.match(r"^\s*[-*•]\s+", linhas_sec[i]):
                j = i
                bloco_bullets = []
                while j < len(linhas_sec) and re.match(r"^\s*[-*•]\s+", linhas_sec[j]):
                    bloco_bullets.append(linhas_sec[j])
                    j += 1
                if len(bloco_bullets) > max_itens_por_plataforma + 2:
                    cortados = len(bloco_bullets) - max_itens_por_plataforma
                    saida_sec.extend(bloco_bullets[:max_itens_por_plataforma])
                    saida_sec.append(
                        f"- *Além de outros {cortados} lançamentos previstos no catálogo deste mês.*"
                    )
                    info["blocos_condensados"] += 1
                    info["itens_omitidos"] += cortados
                else:
                    saida_sec.extend(bloco_bullets)
                i = j
                continue
            saida_sec.append(linhas_sec[i])
            i += 1
        novas_secoes.append({"titulo": s["titulo"], "linhas": saida_sec})

    reconstruido = "\n\n".join(
        re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
        for s in novas_secoes
        if any(l.strip() for l in s["linhas"])
    )
    return re.sub(r"\n{3,}", "\n\n", reconstruido).strip(), info


def compactar_numeros_gigantes(texto, idioma="pt"):
    """Converte sequências numéricas gigantescas (18+ dígitos) para forma falável no áudio, preservando códigos e valores comuns."""
    if not texto:
        return texto

    def _subst(m):
        prefixo = texto[: m.start()]
        if _RE_PREFIXO_IDENTIFICADOR_NUM.search(prefixo):
            return m.group(0)
        bruto_num = m.group(1)
        digitos = re.sub(r"[^0-9]", "", bruto_num)
        if len(digitos) < 18 or digitos.startswith("0"):
            return m.group(0)

        n_zeros = len(digitos) - 1
        d1 = int(digitos[0])
        if int(digitos[1]) >= 5:
            d1 += 1
            if d1 == 10:
                d1 = 1
                n_zeros += 1

        exato = all(ch == "0" for ch in digitos[1:])
        pref_low = prefixo.lower().rstrip()
        ja_tem_aprox = pref_low.endswith((
            "aproximadamente", "cerca de", "quase", "roughly", "about", "around", "nearly",
        ))
        if idioma == "en":
            if exato or ja_tem_aprox:
                return f"{d1} followed by {n_zeros} zeros"
            return f"roughly {d1} followed by {n_zeros} zeros"
        if exato or ja_tem_aprox:
            return f"{d1} seguido de {n_zeros} zeros"
        return f"aproximadamente {d1} seguido de {n_zeros} zeros"

    return _RE_NUMERO_GIGANTE.sub(_subst, texto)


_RE_ARROBA_EM_PALAVRA = re.compile(
    r"(?<![A-Za-zÀ-ÿ0-9._%+-])([A-Za-zÀ-ÿ0-9]{2,})@([A-Za-zÀ-ÿ0-9]{2,})(?![A-Za-zÀ-ÿ0-9._-]*\.[a-z]{2,}\b)"
)
_RE_HIFENS_ARTIFICIAIS_TTS = (
    (re.compile(r"\u00ad"), ""),
    (re.compile(r"\bquad-(curvas?|cores?)\b", re.I), r"quad \1"),
    (re.compile(r"\bocta-(cores?)\b", re.I), r"octa \1"),
    (re.compile(r"\bdual-(chips?|sims?|screens?|bands?)\b", re.I), r"dual \1"),
    (re.compile(r"\btri-(folds?)\b", re.I), r"tri \1"),
    (re.compile(r"\bfull-(hd|screen)\b", re.I), r"full \1"),
)


_SUFIXOS_TECNICOS_ARROBA_PRESERVAR = frozenset({
    "home", "work", "edge", "cloud", "scale", "lab", "labs",
    "meta", "google", "cern", "berkeley", "stanford", "localhost",
    "github", "gitlab", "docker",
})


def _normalizar_padroes_pronuncia_tts(texto):
    """Corrige `@` em marcas (`Lum@link`), hifens artificiais (`quad-curvas`) e limpa `\\$` redundante antes de re-escape."""
    if not texto:
        return texto
    sufixos_cfg = getattr(config, "CONSOLIDACAO_SUFIXOS_ARROBA_PRESERVAR", None)
    sufixos_preservar = (
        {str(s).strip().lower() for s in sufixos_cfg if str(s).strip()}
        if sufixos_cfg
        else _SUFIXOS_TECNICOS_ARROBA_PRESERVAR
    )
    partes = _RE_BLOCOS_CODIGO_MD.split(texto)
    for i in range(0, len(partes), 2):
        seg = partes[i]
        # Limpa backslashes antes de cifrão fora de código antes da etapa final de escape
        seg = re.sub(r"\\+\s*\$", "$", seg)
        # Normaliza '@' dentro de nomes/produtos (ex.: Lum@link -> Lumalink), preservando e-mails, URLs e nomes técnicos (`SETI@home`)
        urls_spans = [(m.start(), m.end()) for m in re.finditer(r"https?://\S+", seg)]

        def _repl_arroba(m):
            ini, fim = m.span()
            if any(u0 <= ini < u1 or u0 < fim <= u1 for u0, u1 in urls_spans):
                return m.group(0)
            g1, g2 = m.group(1), m.group(2)
            # Preserva projetos distribuídos, pacotes com versão e siglas técnicas com '@'.
            if (
                g2.lower() in sufixos_preservar
                or g2[0].isdigit()
                or (len(g1) >= 2 and g1.isupper() and not g2.isupper())
            ):
                return m.group(0)
            return f"{g1}a{g2}"

        seg = _RE_ARROBA_EM_PALAVRA.sub(_repl_arroba, seg)
        for rx_h, subst_h in _RE_HIFENS_ARTIFICIAIS_TTS:
            seg = rx_h.sub(subst_h, seg)
        partes[i] = seg
    return "".join(partes)


def normalizar_tts(texto, idioma="pt"):
    """Normaliza tickers, números gigantes, siglas opacas, moedas em mercados EN e vazamentos de marca para locução limpa."""
    if not texto:
        return texto
    texto = compactar_numeros_gigantes(texto, idioma=idioma)
    texto = _normalizar_padroes_pronuncia_tts(texto)
    # Remove créditos isolados de veículos/portais entre parênteses no fim de frase/parágrafo: '(The Guardian)', '(InfoMoney).'
    texto = compilar_regex_citacao_veiculo().sub("", texto)
    # Remove descrições de imagem / alt-text editoriais residuais ('[Descrição da Imagem: ...]', '[Imagem: ...]', '[Image description: ...]')
    texto = _RE_MARCADOR_DESCRICAO_IMAGEM.sub("", texto)
    if idioma == "en":
        # Prefixa '$' em commodities/cripto cotados sem moeda (compacto ou narrativo: 'to 3,632.0', 'trading at 60,214.19')
        novas_en = []
        for linha in texto.splitlines():
            if _RE_EN_ASSET_LINHA.match(linha):
                linha = _RE_EN_ASSET_PRECO_SEM_DOLAR.sub(r"\1$\2", linha)
            novas_en.append(linha)
        texto = "\n".join(novas_en)
        # Remove vazamento residual da newsletter fonte 'The Peak' e 1ª pessoa editorial ('Our take:')
        texto = _RE_THE_PEAK_DATA_LEAK.sub("according to newly shared data", texto)
        texto = _RE_THE_PEAK_SHARED_LEAK.sub("newly shared", texto)
        texto = _RE_THE_PEAK_TOLD_LEAK.sub("said", texto)
        texto = _RE_EN_OUR_TAKE.sub(r"\1**Analysis:**", texto)
        return texto

    # Limpa rótulos 'Opção A/B/C/D:' em quizzes para não induzir o NotebookLM a recitar 'alternativa A/B/C/D'
    if _RE_QUIZ_OPCAO_BULLET.search(texto):
        texto = _RE_QUIZ_OPCAO_BULLET.sub(r"\1", texto)
        novas_q = []
        for linha in texto.splitlines():
            if re.match(r"^\s*\*{0,2}Resposta\s*:\*{0,2}", linha, re.I):
                linha = _RE_QUIZ_RESPOSTA_FRASE.sub(
                    lambda m: f"A {_MAPA_ORDINAL_OPCAO_PT.get(m.group(1).lower(), m.group(1))} frase",
                    linha,
                )
                linha = _RE_QUIZ_RESPOSTA_OPCAO.sub(
                    lambda m: f"{m.group(1)} {_MAPA_ORDINAL_OPCAO_PT.get(m.group(2).lower(), m.group(2))}",
                    linha,
                )
            novas_q.append(linha)
        texto = "\n".join(novas_q)

    # Limpa vazamentos de portal fonte PT e normaliza grafia/TTS de marcas tech recorrentes
    texto = _RE_NOTA_TECNOBLOG.sub(
        lambda m: "em nota à imprensa" if m.group(0).lower().startswith("em nota") else "à imprensa",
        texto,
    )
    texto = _RE_REPORTAGEM_CONTATO.sub("Questionada, ", texto)
    texto = re.sub(r"\bEset\b", "ESET", texto)
    texto = re.sub(r"\bXBOX\b", "Xbox", texto)
    texto = re.sub(r"\bon\s+demmand\b", "on demand", texto, flags=re.I)
    texto = re.sub(r"\bDCU\s*\(\s*Universo\s+DC\s*\)", "Universo DC", texto, flags=re.I)
    texto = re.sub(r"\bUniverso\s+DC\s*\(\s*DCU\s*\)", "Universo DC", texto, flags=re.I)
    texto = re.sub(r"\bDCU\b", "Universo DC", texto)

    # Remove tickers B3 entre parênteses sem falsos positivos e expande tickers soltos conhecidos para locução
    texto = _substituir_tickers_b3(texto)

    # Expande siglas opacas na primeira menção (apenas se ainda não estiverem explicadas por perto)
    expansoes = (
        (r"\bNYFCC\b", "NYFCC (sindicato dos críticos de Nova York)", ("críticos de nova york", "film critics")),
        (r"\bIFIX\b", "IFIX (índice de fundos imobiliários)", ("fundos imobiliários", "fundos imobiliarios")),
    )
    low_doc = texto.lower()
    for padrao, subst, ja_expl in expansoes:
        if any(term in low_doc for term in ja_expl):
            continue
        texto = re.sub(padrao, subst, texto, count=1)

    # Expande siglas de IA somente em contexto de IA/superinteligência (evita falsos positivos em finanças)
    if re.search(r"\b(?:IA|intelig[eê]ncia\s+artificial|superintelig[eê]ncia|Anthropic|OpenAI|agentes)\b", texto, re.I):
        if re.search(r"\bRSI\b", texto) and not re.search(r"autoaprimoramento|recursive\s+self", texto, re.I):
            texto = re.sub(r"\bRSI\b", "RSI (autoaprimoramento recursivo de IA)", texto, count=1)
        if re.search(r"\bHPMA\b", texto) and not re.search(r"altamente\s+persistentes|highly\s+persistent", texto, re.I):
            texto = re.sub(r"\bHPMA\b", "HPMA (sistemas multiagentes altamente persistentes)", texto, count=1)

    return texto


def traduzir_titulos_secao_pt(texto):
    """Traduz cabeçalhos padrão de newsletters em inglês (AiDrops/Drops) para português natural."""
    if not texto:
        return texto
    novas = []
    for linha in texto.splitlines():
        for rx, repl in _TITULOS_EN_PARA_PT:
            if rx.match(linha):
                linha = rx.sub(repl, linha)
                break
        novas.append(linha)
    return "\n".join(novas)


def inserir_apos_h1(corpo, bloco_extra):
    """Insere um bloco extra (ex.: placares de futebol) logo após o cabeçalho # da linha 1."""
    if not bloco_extra or not bloco_extra.strip():
        return corpo
    corpo_limpo = corpo.strip()
    extra_limpo = bloco_extra.strip()
    m = re.match(r"^(#\s+[^\n]+)\n*(.*)$", corpo_limpo, flags=re.S)
    if m:
        h1, resto = m.group(1).strip(), m.group(2).strip()
        if resto:
            return f"{h1}\n\n{extra_limpo}{SEPARADOR}{resto}"
        return f"{h1}\n\n{extra_limpo}"
    return f"{extra_limpo}{SEPARADOR}{corpo_limpo}"


def aplicar_cabecalho_edicao(texto, nome_final, idioma="pt"):
    """Inclui nome do programa, edição e dia da semana no H1 interno (sem tag interna `T3`/`S2` pro NotebookLM)."""
    if not texto or not nome_final:
        return texto
    identificador = Path(nome_final).stem.strip()
    # Por quê: `T3 #1`/`S2 #1` servem apenas para evitar colisão em disco/Drive/SQLite; o ouvinte e o
    # prompt do Spotify devem sempre ler `# Boletim Fora de Ordem #1` / `# The Out of Order Dispatch #1`.
    identificador = re.sub(r"\s+[TS]\d+(?=\s+#\d+\b)", "", identificador, flags=re.I).strip()
    if not identificador:
        return texto
    texto_limpo = texto.strip()
    m = re.match(r"^#\s+([^\n]+)(.*)$", texto_limpo, flags=re.S)
    if m:
        h1_bruto = m.group(1).strip()
        h1_atual = re.sub(r"\s+[TS]\d+(?=\s+#\d+\b)", "", h1_bruto, flags=re.I).strip()
        resto = m.group(2)
        re_dia = _RE_DIA_SEMANA_EN if idioma == "en" else _RE_DIA_SEMANA_PT
        dt = extrair_data_de_texto(h1_atual)
        if h1_atual.lower().startswith(identificador.lower()):
            if dt:
                h1_corr, _ = validar_e_corrigir_datas_calendario(h1_atual, idioma=idioma, corrigir=True)
                if not re_dia.search(h1_corr):
                    data_fmt = formatar_data_com_dia_semana(dt, idioma=idioma)
                    return f"# {identificador} — {data_fmt}{resto}"
                if h1_corr != h1_bruto:
                    return f"# {h1_corr}{resto}"
            elif h1_atual != h1_bruto:
                return f"# {h1_atual}{resto}"
            return texto_limpo
        if dt:
            h1_atual = formatar_data_com_dia_semana(dt, idioma=idioma)
        return f"# {identificador} — {h1_atual}{resto}"
    return f"# {identificador}\n\n{texto_limpo}"


def _fatiar_indices_equilibrados(total, max_bloco=6, tam_alvo=5):
    """Divide `total` itens em fatias contíguas de 3–5 itens sem gerar fatia final órfã de 1 item."""
    if total <= max_bloco:
        return [(0, total)]
    alvo = max(3, min(max_bloco, int(tam_alvo)))
    n_blocos = max(2, (total + alvo - 1) // alvo)
    base, resto = divmod(total, n_blocos)
    fatias = []
    pos = 0
    for idx in range(n_blocos):
        tam = base + (1 if idx < resto else 0)
        fatias.append((pos, pos + tam))
        pos += tam
    return fatias


def _inferir_programa_do_markdown(texto):
    """Extrai o nome do programa do cabeçalho H1 (`# Programa #123 — ...`)."""
    for ln in (texto or "").splitlines()[:5]:
        m = re.match(r"^#\s+([^#\n]+?)(?:\s+[TS]\d+\s+#\d+|\s+#\d+|\s+[—–\-]|$)", ln.strip(), re.I)
        if m:
            return m.group(1).strip()
    return ""


def _resolver_config_giro_programa(programa, idioma="pt"):
    """Busca rótulos neutros e mapa fechado de subcategorias no `config.json` para o programa."""
    neutros_cfg = getattr(config, "CONSOLIDACAO_GIRO_SUBTITULOS_NEUTROS_POR_PROGRAMA", None) or {}
    subcats_cfg = getattr(config, "CONSOLIDACAO_GIRO_SUBCATEGORIAS_POR_PROGRAMA", None) or {}
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    prog_norm = _norm_titulo_chave(programa or "")

    neutros = None
    if prog_norm:
        for ch, vals in neutros_cfg.items():
            if _norm_titulo_chave(ch) == prog_norm and isinstance(vals, list) and vals:
                neutros = [str(v).strip() for v in vals if str(v).strip()]
                break
    if not neutros:
        chave_pad = "padrao_en" if eh_en else "padrao_pt"
        bruto = neutros_cfg.get(chave_pad)
        if isinstance(bruto, list) and bruto:
            neutros = [str(v).strip() for v in bruto if str(v).strip()]
        else:
            neutros = (
                ["Top Quick Picks", "More Quick Picks", "Around the World", "Additional Briefs"]
                if eh_en
                else ["Destaques do Giro", "Mais Notas Rápidas", "Outros Destaques", "Notas Adicionais"]
            )

    subcats = {}
    if prog_norm:
        for ch, mapa in subcats_cfg.items():
            if _norm_titulo_chave(ch) == prog_norm and isinstance(mapa, dict):
                subcats = mapa
                break
    return neutros, subcats


def _escolher_subtitulo_fatia_giro(bullets_fatia, neutros, subcats, usados_norm, idx_neutro):
    """Escolhe subtítulo fechado apenas quando há maioria estrita coerente; em fatia mista usa rótulo neutro."""
    if subcats and len(bullets_fatia) >= 2:
        contagens = {}
        exclusivos_por_cat = {}
        for nome_sub, termos in subcats.items():
            nome_limpo = str(nome_sub or "").strip()
            if not nome_limpo or not isinstance(termos, list) or not termos:
                continue
            termos_norm = [_norm_titulo_chave(t) for t in termos if _norm_titulo_chave(t)]
            hits_idxs = set()
            for bi, b in enumerate(bullets_fatia):
                b_norm = _norm_titulo_chave(b)
                if any(
                    re.search(rf"(?<![a-z0-9]){re.escape(tk)}(?![a-z0-9])", b_norm)
                    for tk in termos_norm
                ):
                    hits_idxs.add(bi)
            contagens[nome_limpo] = hits_idxs

        for nome_c, idxs_c in contagens.items():
            outros = set()
            for nome_o, idxs_o in contagens.items():
                if nome_o != nome_c:
                    outros |= idxs_o
            exclusivos_por_cat[nome_c] = idxs_c - outros

        melhor_nome = ""
        melhor_hits = 0
        for nome_sub, idxs_hit in contagens.items():
            if _norm_titulo_chave(nome_sub) in usados_norm:
                continue
            hits = len(idxs_hit)
            # Evita rotular fatia mista (ex.: esqui + marcha atlética + futebol europeu como 'Futebol Brasileiro').
            outros_excl = sum(
                len(idxs_e) for nome_e, idxs_e in exclusivos_por_cat.items() if nome_e != nome_sub
            )
            if hits > (len(bullets_fatia) / 2.0) and outros_excl < 2 and hits > melhor_hits:
                melhor_hits = hits
                melhor_nome = nome_sub
        if melhor_nome:
            usados_norm.add(_norm_titulo_chave(melhor_nome))
            return melhor_nome, idx_neutro

    for off in range(len(neutros)):
        cand = neutros[(idx_neutro + off) % len(neutros)]
        cand_norm = _norm_titulo_chave(cand)
        if cand_norm not in usados_norm:
            usados_norm.add(cand_norm)
            return cand, idx_neutro + off + 1
    fallback = f"{neutros[0]} ({idx_neutro + 1})"
    usados_norm.add(_norm_titulo_chave(fallback))
    return fallback, idx_neutro + 1


def _quebrar_bloco_bullets_giro(linhas_bloco, max_bullets, tam_bloco, neutros, subcats, usados_norm, idx_neutro):
    """Se um bloco contíguo sem `###` tiver `> max_bullets` bullets, fatia preservando 100% da ordem editorial."""
    indices_bullets = [i for i, ln in enumerate(linhas_bloco) if re.match(r"^\s*[-*•]\s+", ln)]
    if len(indices_bullets) <= max_bullets:
        return linhas_bloco, False, idx_neutro

    # Separa preâmbulo (antes do 1º bullet) e itens completos (bullet + eventuais linhas de continuação).
    prim_i = indices_bullets[0]
    preambulo = [ln for ln in linhas_bloco[:prim_i] if ln.strip()]
    itens = []
    for k, pos_i in enumerate(indices_bullets):
        pos_fim = indices_bullets[k + 1] if (k + 1) < len(indices_bullets) else len(linhas_bloco)
        bloco_item = [ln for ln in linhas_bloco[pos_i:pos_fim] if ln.strip()]
        itens.append("\n".join(bloco_item))

    fatias = _fatiar_indices_equilibrados(len(itens), max_bloco=max_bullets, tam_alvo=tam_bloco)
    saida = []
    if preambulo:
        saida.extend(preambulo)
        saida.append("")
    for fi, (ini, fim) in enumerate(fatias):
        fatia_itens = itens[ini:fim]
        subtitulo, idx_neutro = _escolher_subtitulo_fatia_giro(
            fatia_itens, neutros, subcats, usados_norm, idx_neutro
        )
        if fi > 0:
            saida.append("")
        saida.append(f"### {subtitulo}")
        saida.append("")
        for it_txt in fatia_itens:
            saida.extend(it_txt.splitlines())
    return saida, True, idx_neutro


def agrupar_giro_extenso_deterministico(texto, programa="", idioma="pt", max_bullets_bloco=None, tam_bloco=None):
    """Agrupa `## Giro Rápido` / `## Quick Picks` extensos (`> 6` bullets) em `###` mantendo 100% da ordem editorial.

    É no-op se o Giro já estiver dividido em subseções `###` com até `max_bullets_bloco` itens cada.
    Nunca reordena bullets e usa apenas vocabulário fechado por programa definido em `config.json`.
    """
    if not texto or not str(texto).strip():
        return texto, {"secoes_agrupadas": 0, "subtitulos_criados": 0}
    try:
        lim_max = int(
            max_bullets_bloco
            if max_bullets_bloco is not None
            else getattr(config, "CONSOLIDACAO_GIRO_MAX_BULLETS_SEM_H3", 6)
        )
        alvo_fatia = int(
            tam_bloco
            if tam_bloco is not None
            else getattr(config, "CONSOLIDACAO_GIRO_TAM_BLOCO", 5)
        )
        prog_eff = (programa or "").strip() or _inferir_programa_do_markdown(texto)
        eh_en = str(idioma or "pt").strip().lower().startswith("en")
        neutros, subcats = _resolver_config_giro_programa(prog_eff, idioma=("en" if eh_en else "pt"))

        secoes = _dividir_h2(texto)
        alterou_global = False
        stats = {"secoes_agrupadas": 0, "subtitulos_criados": 0}
        novas_secoes = []

        for s in secoes:
            tit = (s.get("titulo") or "").strip()
            if not tit or not _RE_SECAO_GIRO_MANCHETES.match(tit):
                novas_secoes.append(s)
                continue

            conteudo, rabo = _separar_rabo(s["linhas"][1:])
            intro_txt, subs = _dividir_blocos_com_h3("\n".join(conteudo))
            usados_norm = {_norm_titulo_chave(sub.get("titulo") or "") for sub in subs if sub.get("titulo")}
            idx_neutro = 0
            alterou_secao = False
            novos_subs_count = 0

            linhas_out = [f"## {tit}"]
            if not subs:
                bloco_in = conteudo
                novas_linhas, mudou, idx_neutro = _quebrar_bloco_bullets_giro(
                    bloco_in, lim_max, alvo_fatia, neutros, subcats, usados_norm, idx_neutro
                )
                if mudou:
                    alterou_secao = True
                    novos_subs_count += sum(1 for ln in novas_linhas if ln.startswith("### "))
                    linhas_out.append("")
                    linhas_out.extend(novas_linhas)
                else:
                    novas_secoes.append(s)
                    continue
            else:
                # Mantém `###` já existentes intactos quando já estiverem dentro do limite (no-op por subseção).
                if intro_txt:
                    intro_linhas = intro_txt.splitlines()
                    n_intro, mudou_intro, idx_neutro = _quebrar_bloco_bullets_giro(
                        intro_linhas, lim_max, alvo_fatia, neutros, subcats, usados_norm, idx_neutro
                    )
                    if mudou_intro:
                        alterou_secao = True
                        novos_subs_count += sum(1 for ln in n_intro if ln.startswith("### "))
                    linhas_out.extend([""] + n_intro)
                for sub in subs:
                    sub_tit = (sub.get("titulo") or "").strip()
                    sub_linhas = list(sub.get("linhas") or [])
                    n_bullets_sub = sum(1 for ln in sub_linhas if re.match(r"^\s*[-*•]\s+", ln))
                    if n_bullets_sub <= lim_max:
                        linhas_out.extend(["", f"### {sub_tit}", ""] + sub_linhas)
                        continue
                    # Quando uma subseção `###` específica ainda passa do limite, fatiá-la sem duplicar o título.
                    indices_b = [i for i, ln in enumerate(sub_linhas) if re.match(r"^\s*[-*•]\s+", ln)]
                    itens_s = []
                    for k, pos_i in enumerate(indices_b):
                        pos_fim = indices_b[k + 1] if (k + 1) < len(indices_b) else len(sub_linhas)
                        itens_s.append("\n".join(ln for ln in sub_linhas[pos_i:pos_fim] if ln.strip()))
                    fatias_s = _fatiar_indices_equilibrados(len(itens_s), max_bloco=lim_max, tam_alvo=alvo_fatia)
                    for fi, (ini, fim) in enumerate(fatias_s):
                        if fi == 0:
                            rot_f = sub_tit
                        else:
                            rot_f, idx_neutro = _escolher_subtitulo_fatia_giro(
                                itens_s[ini:fim], neutros, subcats, usados_norm, idx_neutro
                            )
                            novos_subs_count += 1
                        linhas_out.extend(["", f"### {rot_f}", ""])
                        for it_txt in itens_s[ini:fim]:
                            linhas_out.extend(it_txt.splitlines())
                    alterou_secao = True

            if not alterou_secao:
                novas_secoes.append(s)
                continue
            linhas_out.extend(rabo)
            novas_secoes.append({"titulo": tit, "linhas": linhas_out})
            alterou_global = True
            stats["secoes_agrupadas"] += 1
            stats["subtitulos_criados"] += novos_subs_count

        if not alterou_global:
            return texto, stats
        reconstruido = "\n\n".join(
            re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
            for s in novas_secoes
            if any(l.strip() for l in s["linhas"])
        )
        return re.sub(r"\n{3,}", "\n\n", reconstruido).strip(), stats
    except Exception as exc:
        logger.debug(f"[Consolidação] Agrupamento automático de Giro ignorado (fail-open): {exc}")
        return texto, {"secoes_agrupadas": 0, "subtitulos_criados": 0}


_RE_TRECHO_PROTEGIDO_BASTIDOR = re.compile(
    r"(`[^`\n]+`|\[[^\]]+\]\([^)]+\)|\"[^\"\n]+\"|“[^”\n]+”|(?<!\*)\*(?!\*)[^*\n]+(?<!\*)\*(?!\*))"
)

_SUBSTITUICOES_BASTIDORES_CONTEXTUAIS_PADRAO = (
    (r"\binforma[çc][õo]es\s+de\s+bastidores\b", "apurações reservadas"),
    (r"\b(?:nos|pelos)\s+bastidores\s+do\b", "fora dos holofotes no"),
    (r"\b(?:nos|pelos)\s+bastidores\s+da\b", "fora dos holofotes na"),
    (r"\b(?:nos|pelos)\s+bastidores\s+dos\b", "fora dos holofotes nos"),
    (r"\b(?:nos|pelos)\s+bastidores\s+das\b", "fora dos holofotes nas"),
    (r"\b(?:nos|pelos)\s+bastidores\b", "fora dos holofotes"),
)


def sanear_bastidores_prosa(texto):
    """Substitui menções soltas a 'bastidores' na prosa por mapa contextual natural (sem gerar 'de detalhes internos')."""
    if not texto or not bool(getattr(config, "CONSOLIDACAO_SUBSTITUIR_BASTIDORES_ATIVO", True)):
        return texto
    if "bastidor" not in str(texto).lower():
        return texto
    try:
        padrao_sub = str(
            getattr(config, "CONSOLIDACAO_SUBSTITUICAO_BASTIDORES_PADRAO", "articulações internas")
            or "articulações internas"
        ).strip()
        pares_cfg = list(getattr(config, "CONSOLIDACAO_SUBSTITUICOES_BASTIDORES_CONTEXTUAIS", None) or [])
        pares_contextuais = []
        for item in (pares_cfg or _SUBSTITUICOES_BASTIDORES_CONTEXTUAIS_PADRAO):
            if isinstance(item, (list, tuple)) and len(item) == 2 and item[0] and item[1]:
                try:
                    pares_contextuais.append((re.compile(str(item[0]), re.I), str(item[1]).strip()))
                except re.error:
                    continue

        linhas_out = []
        em_codigo = False
        trocas = 0
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                linhas_out.append(ln)
                continue
            if em_codigo or "bastidor" not in ln.lower() or re.match(r"^#\s+", st):
                linhas_out.append(ln)
                continue

            m_h = re.match(r"^(#{2,6}\s+)(.*)$", ln)
            prefixo_h, corpo_ln = (m_h.group(1), m_h.group(2)) if m_h else ("", ln)
            partes = _RE_TRECHO_PROTEGIDO_BASTIDOR.split(corpo_ln)
            for idx_p in range(0, len(partes), 2):
                seg = partes[idx_p]
                if "bastidor" not in seg.lower():
                    continue

                def _aplicar_caso(m, destino):
                    nonlocal trocas
                    trocas += 1
                    return (destino[0].upper() + destino[1:]) if m.group(0)[0].isupper() else destino

                for rx_ctx, dest_ctx in pares_contextuais:
                    seg = rx_ctx.sub(lambda m, d=dest_ctx: _aplicar_caso(m, d), seg)

                seg = re.sub(
                    r"\bbastidores\b",
                    lambda m: _aplicar_caso(m, padrao_sub),
                    seg,
                    flags=re.I,
                )
                partes[idx_p] = seg
            linhas_out.append(prefixo_h + "".join(partes))
        if not trocas:
            return texto
        logger.info(f"Saneamento: substituída(s) {trocas} ocorrência(s) de 'bastidores' na prosa.")
        return "\n".join(linhas_out)
    except Exception as exc:
        logger.warning(f"Erro ao sanear 'bastidores' (fail-open): {exc}")
        return texto


def limpar_atribuicao_portais_vetados(texto):
    """Remove atribuições de fonte a portais vetados quando o portal não for assunto da matéria/bullet."""
    if not texto or not str(texto).strip():
        return texto
    try:
        portais_raw = getattr(config, "CONSOLIDACAO_PORTAIS_VETADOS_ATRIBUICAO", None) or ()
        portais = sorted(
            {str(p).strip() for p in portais_raw if str(p).strip()},
            key=len,
            reverse=True,
        )
        if not portais:
            return texto
        alt_portais = "|".join(re.escape(p) for p in portais)
        mod_tipo = r"(?:portal|site|jornal|revista|ag[êe]ncia|rede|canal)\s+"

        rx_entrevista_pt = re.compile(
            rf"\b(Em\s+(?:entrevista|nota|declara[çc][aã]o|conversa))(?:\s+concedida)?\s+"
            rf"(?:ao|à|com\s+o|com\s+a|para\s+o|para\s+a)\s+(?:{mod_tipo})?(?P<portal>{alt_portais})(?=\s*[,.;:]|\s+o\b|\s+a\b|\s+os\b|\s+as\b)",
            re.I,
        )
        rx_segundo_ini_pt = re.compile(
            rf"(?:^|(?<=[.!?]\s))(?:Segundo|De\s+acordo\s+com|Conforme)\s+"
            rf"(?:(?:informa[çc][õo]es|reportagem|apura[çc][aã]o)\s+d[oa]\s+)?"
            rf"(?:[oa]\s+)?(?:{mod_tipo})?(?P<portal>{alt_portais})\s*,\s+"
            rf"(?P<prox>[A-Za-zÀ-ÿ])",
            re.I,
        )
        rx_pelo_portal_relatou_pt = re.compile(
            rf"\s+pel[oa]\s+(?:{mod_tipo})?(?P<portal>{alt_portais})\s*,\s*"
            rf"que\s+(?:relatou|informou|noticiou|apurou|revelou|afirmou|reportou|divulgou)\s+que\b",
            re.I,
        )
        rx_pelo_portal_simples_pt = re.compile(
            rf"\s+pel[oa]\s+(?:{mod_tipo})?(?P<portal>{alt_portais})(?=[,.;:])",
            re.I,
        )
        rx_segundo_meio_pt = re.compile(
            rf",\s*(?:segundo|de\s+acordo\s+com|conforme)\s+"
            rf"(?:[oa]\s+)?(?:{mod_tipo})?(?P<portal>{alt_portais})(?=[,.;:])",
            re.I,
        )
        rx_portal_disse_pt = re.compile(
            rf"(?:^|(?<=[.!?]\s))(?:O|A)\s+(?:{mod_tipo})?(?P<portal>{alt_portais})\s+"
            rf"(?:apurou|noticiou|informou|revelou|divulgou|publicou|reportou)\s+que\s+"
            rf"(?P<prox>[A-Za-zÀ-ÿ])",
            re.I,
        )
        rx_according_en = re.compile(
            rf"(?:^|(?<=[.!?]\s))(?:According\s+to|Per)\s+(?:the\s+)?(?P<portal>{alt_portais})\s*,\s+"
            rf"(?P<prox>[A-Za-zÀ-ÿ])",
            re.I,
        )
        rx_interview_en = re.compile(
            rf"\b(in\s+an\s+interview)\s+with\s+(?:the\s+)?(?P<portal>{alt_portais})(?=\s*[,.;:])",
            re.I,
        )

        def _portal_eh_protagonista(portal_txt, titulo_ctx, sujeito_bul):
            p_low = portal_txt.strip().lower()
            ctx = f"{titulo_ctx} {sujeito_bul}".lower()
            if not p_low or not ctx.strip():
                return False
            return bool(re.search(rf"(?<![a-z0-9]){re.escape(p_low)}(?![a-z0-9])", ctx))

        linhas_out = []
        em_codigo = False
        titulo_corrente = ""
        removidos = 0
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                linhas_out.append(ln)
                continue
            if em_codigo:
                linhas_out.append(ln)
                continue
            if st.startswith("#"):
                titulo_corrente = st.lstrip("#").strip()
                linhas_out.append(ln)
                continue
            if not st or st.startswith(">"):
                linhas_out.append(ln)
                continue

            prefixo_bul = ""
            resto = ln
            sujeito_bul = ""
            m_bul = re.match(r"^(\s*[-*•]\s+)(.+)$", ln)
            if m_bul:
                prefixo_bul, resto = m_bul.group(1), m_bul.group(2)
            m_neg = re.match(r"^(\*{2}([^*\n]{1,50}):\*{2}\s+)(.+)$", resto)
            if m_neg:
                prefixo_bul += m_neg.group(1)
                sujeito_bul = m_neg.group(2)
                resto = m_neg.group(3)

            orig_resto = resto

            def _sub_entrev(m):
                nonlocal removidos
                if _portal_eh_protagonista(m.group("portal"), titulo_corrente, sujeito_bul):
                    return m.group(0)
                removidos += 1
                return m.group(1)

            def _sub_vazio(m):
                nonlocal removidos
                if _portal_eh_protagonista(m.group("portal"), titulo_corrente, sujeito_bul):
                    return m.group(0)
                removidos += 1
                return ""

            def _sub_relatos(m):
                nonlocal removidos
                if _portal_eh_protagonista(m.group("portal"), titulo_corrente, sujeito_bul):
                    return m.group(0)
                removidos += 1
                return ", com relatos de que"

            resto = rx_entrevista_pt.sub(_sub_entrev, resto)
            resto = rx_interview_en.sub(_sub_entrev, resto)
            resto = rx_pelo_portal_relatou_pt.sub(_sub_relatos, resto)
            resto = rx_pelo_portal_simples_pt.sub(_sub_vazio, resto)
            resto = rx_segundo_meio_pt.sub(_sub_vazio, resto)
            def _sub_ini_sent(m):
                nonlocal removidos
                if _portal_eh_protagonista(m.group("portal"), titulo_corrente, sujeito_bul):
                    return m.group(0)
                removidos += 1
                prox = m.group("prox")
                return prox.upper() if prox.islower() else prox

            for rx_ini in (rx_segundo_ini_pt, rx_portal_disse_pt, rx_according_en):
                resto = rx_ini.sub(_sub_ini_sent, resto)

            if resto != orig_resto:
                linhas_out.append(f"{prefixo_bul}{resto}")
            else:
                linhas_out.append(ln)

        if not removidos:
            return texto
        logger.info(f"Saneamento: removida(s) {removidos} atribuição(ões) a portal vetado.")
        return "\n".join(linhas_out)
    except Exception as exc:
        logger.warning(f"Erro ao limpar atribuições a portais vetados (fail-open): {exc}")
        return texto


def filtrar_bullets_fora_escopo_giro(texto, programa=""):
    """Remove bullets fora do escopo temático do programa dentro de `## Giro Rápido` / `## Quick Picks`."""
    if not texto or not str(programa or "").strip():
        return texto
    try:
        from .web_sources import eh_fora_de_escopo_programa

        secoes = _dividir_h2(str(texto))
        mudou = False
        novas_secoes = []
        for s in secoes:
            tit = (s.get("titulo") or "").strip()
            linhas_s = list(s.get("linhas") or [])
            if not tit or not _RE_SECAO_GIRO_MANCHETES.match(tit):
                novas_secoes.append(s)
                continue
            linhas_ok = [linhas_s[0]]
            for ln in linhas_s[1:]:
                m_b = re.match(r"^\s*[-*•]\s+\*\*([^:*\n]{2,60}):\*\*\s+(.+)$", ln)
                if m_b:
                    suj, corpo_b = m_b.group(1).strip(), m_b.group(2).strip()
                    bloq, mot = eh_fora_de_escopo_programa(suj, corpo=corpo_b, programa=programa)
                    if bloq:
                        mudou = True
                        logger.info(f"Saneamento Giro ({programa}): removido bullet fora de escopo '{suj}' ({mot}).")
                        continue
                linhas_ok.append(ln)
            novas_secoes.append({"titulo": tit, "linhas": linhas_ok})
        if not mudou:
            return texto
        return re.sub(
            r"\n{3,}",
            "\n\n",
            "\n\n".join("\n".join(s["linhas"]).strip() for s in novas_secoes if s.get("linhas")),
        ).strip()
    except Exception as exc:
        logger.debug(f"[Saneamento Giro] Filtro de escopo ignorado (fail-open): {exc}")
        return texto


def _achatar_subtitulos_artificiais_giro(texto, programa="", idioma="pt"):
    """Remove subtítulos `###` artificiais/numerados (`Destaques do Giro (5)`) para repodar e reagrupar sem órfãos."""
    if not texto or "### " not in str(texto):
        return texto
    try:
        prog_eff = (programa or "").strip() or _inferir_programa_do_markdown(texto)
        eh_en = str(idioma or "pt").strip().lower().startswith("en")
        neutros, subcats = _resolver_config_giro_programa(prog_eff, idioma=("en" if eh_en else "pt"))
        base_artificiais = {
            _norm_titulo_chave(x)
            for x in [
                *neutros,
                *subcats.keys(),
                "Destaques do Giro", "Mais Notas Rápidas", "Outros Destaques", "Notas Adicionais",
                "Top Quick Picks", "More Quick Picks", "Around the World", "Additional Briefs",
            ]
            if str(x).strip()
        }
        secoes = _dividir_h2(str(texto))
        mudou = False
        novas_secoes = []
        for s in secoes:
            tit = (s.get("titulo") or "").strip()
            linhas_s = list(s.get("linhas") or [])
            if not tit or not _RE_SECAO_GIRO_MANCHETES.match(tit):
                novas_secoes.append(s)
                continue
            novas_lns = [linhas_s[0]]
            for ln in linhas_s[1:]:
                m_h3 = re.match(r"^\s*###\s+(.+?)\s*$", ln)
                if m_h3:
                    t_sub = re.sub(r"\s*\(\d+\)\s*$", "", m_h3.group(1)).strip()
                    t_sub_norm = _norm_titulo_chave(t_sub)
                    tem_sufixo_num = bool(re.search(r"\(\d+\)\s*$", m_h3.group(1)))
                    if tem_sufixo_num or t_sub_norm in base_artificiais:
                        mudou = True
                        continue
                novas_lns.append(ln)
            novas_secoes.append({"titulo": tit, "linhas": novas_lns})
        if not mudou:
            return texto
        return re.sub(
            r"\n{3,}",
            "\n\n",
            "\n\n".join("\n".join(s["linhas"]).strip() for s in novas_secoes if s.get("linhas")),
        ).strip()
    except Exception as exc:
        logger.debug(f"[Giro] Falha ao achatar subtítulos artificiais (fail-open): {exc}")
        return texto


def limpar_pontuacao_quebrada_pos_parentese(texto):
    """Corrige ponto indevido logo após parêntese de desambiguação antes de minúscula (`(Santos). até` -> `(Santos) até`)."""
    if not texto or ")." not in str(texto):
        return texto
    try:
        novo = re.sub(r"(\([A-ZÀ-Ý][^()\n]{1,45}\))\.\s+(?=[a-zà-ÿ])", r"\1 ", str(texto))
        if novo != texto:
            logger.info("Saneamento: corrigida pontuação indevida após parêntese de desambiguação.")
        return novo
    except Exception:
        return texto


def converter_listas_numeradas_opinativas_em_bullets(texto):
    """Converte listas numeradas `1. **Cenário:** ...` em bullets `- **Cenário:** ...` fora de rankings/receitas."""
    if not texto or not re.search(r"^\s*\d+[.)]\s+\*\*", str(texto), re.M):
        return texto
    try:
        rx_protegido = re.compile(r"\b(?:ranking|top\s+\d+|lugar|receita|passo\s+a\s+passo|etapas|ingredientes)\b", re.I)
        linhas = str(texto).splitlines()
        out = []
        em_codigo = False
        tit_atual = ""
        convertidos = 0
        for ln in linhas:
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                out.append(ln)
                continue
            if em_codigo:
                out.append(ln)
                continue
            if st.startswith("#"):
                tit_atual = st.lstrip("#").strip()
                out.append(ln)
                continue
            if not rx_protegido.search(tit_atual):
                m_num = re.match(r"^(\s*)\d+[.)]\s{1,4}(\*\*[^*\n]{2,60}:\*\*\s+.*)$", ln)
                if m_num:
                    out.append(f"{m_num.group(1)}- {m_num.group(2)}")
                    convertidos += 1
                    continue
            out.append(ln)
        if not convertidos:
            return texto
        logger.info(f"Saneamento: convertido(s) {convertidos} item(ns) numerado(s) opinativo(s) em bullets.")
        return "\n".join(out)
    except Exception:
        return texto


def sanear_mecanismo_prosa(texto, idioma="pt"):
    """Substitui termos banidos ('mecanismo(s)', 'ecossistema(s)', etc.) na prosa PT não-citada conforme `config.json`."""
    if not texto or str(idioma or "pt").strip().lower().startswith("en"):
        return texto
    try:
        mapa = getattr(config, "CONSOLIDACAO_SUBSTITUICOES_PROSA_NAO_CITADA", None) or {}
        if not mapa:
            return texto
        pares = sorted(((str(k), str(v)) for k, v in mapa.items() if str(k).strip()), key=lambda x: -len(x[0]))
        if not any(orig_t.lower() in str(texto).lower() for orig_t, _ in pares):
            return texto
        linhas_out = []
        em_codigo = False
        trocas = 0
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                linhas_out.append(ln)
                continue
            ln_low = ln.lower()
            if em_codigo or not any(orig_t.lower() in ln_low for orig_t, _ in pares) or re.match(r"^#\s+", st):
                linhas_out.append(ln)
                continue
            m_h = re.match(r"^(#{2,6}\s+)(.*)$", ln)
            prefixo_h, corpo_ln = (m_h.group(1), m_h.group(2)) if m_h else ("", ln)
            partes = _RE_TRECHO_PROTEGIDO_BASTIDOR.split(corpo_ln)
            for idx_p in range(0, len(partes), 2):
                seg = partes[idx_p]
                for orig_t, dest_t in pares:
                    def _rep(m, d=dest_t):
                        nonlocal trocas
                        trocas += 1
                        return (d[0].upper() + d[1:]) if m.group(0)[0].isupper() else d
                    if orig_t.lower() in {"tenant", "tenants"}:
                        # Protege termos técnicos compostos (`cross-tenant`, `multi-tenant`, `single-tenant`).
                        padrao_sub = rf"(?<![A-Za-zÀ-ÿ0-9-])(?<!\bcross\s)(?<!\bmulti\s)(?<!\bsingle\s){re.escape(orig_t)}(?![A-Za-zÀ-ÿ0-9-])"
                    else:
                        padrao_sub = rf"\b{re.escape(orig_t)}\b"
                    seg = re.sub(padrao_sub, _rep, seg, flags=re.I)
                partes[idx_p] = seg
            linhas_out.append(prefixo_h + "".join(partes))
        if not trocas:
            return texto
        logger.info(f"Saneamento: substituída(s) {trocas} ocorrência(s) de termo(s) banido(s) na prosa.")
        return "\n".join(linhas_out)
    except Exception:
        return texto


sanear_termos_banidos_prosa = sanear_mecanismo_prosa


_RE_DADO_OBJETIVO_DESPEDIDA = re.compile(
    r"(?:\d+\s*%|(?:R|US|CA|AU)\\?\$|€|£|\b\d+(?:[.,]\d+)?\s*(?:milh(?:ão|ões)|bilh(?:ão|ões)|trilh(?:ão|ões)|mil)\b)",
    re.I,
)
_RE_ASSINATURA_EXPLICITA_NEWSLETTER = re.compile(
    r"(?:\bequipe\s+do\s+(?:drop|techdrops|moneydrops|aidrops|thedrops|the\s+news|tns)\b|"
    r"\bnossa\s+newsletter\b|\bboas\s+festas\b|\bvoltamos\s+com\s+tudo\b|"
    r"\bfique\s+ligad[oa]\s+na\s+pr[óo]xima\s+edi[cç][aã]o\b)",
    re.I,
)
_RE_ABREV_FIM_SENT = re.compile(r"\b(?:dr|dra|sr|sra|ex|prof|etc|p\.p)\.$", re.I)


def _dividir_sentencas_seguro(linha):
    """Divide parágrafo em sentenças sem quebrar decimais (`38.1`), domínios (`.com`) ou abreviações."""
    brutas = re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý0-9\"“(\[*])", linha.strip())
    sentencas = []
    for pedaco in brutas:
        ped = pedaco.strip()
        if not ped:
            continue
        if sentencas and _RE_ABREV_FIM_SENT.search(sentencas[-1]):
            sentencas[-1] = f"{sentencas[-1]} {ped}"
        else:
            sentencas.append(ped)
    return sentencas


def limpar_despedidas_newsletter_prosa(texto, idioma="pt"):
    """Remove sentenças de auto-referência/despedida de newsletter preservando fatos objetivos e aspas."""
    if not texto or str(idioma or "pt").strip().lower().startswith("en"):
        return texto
    try:
        padroes_raw = getattr(config, "CONSOLIDACAO_PADROES_DESPEDIDA_NEWSLETTER", None) or ()
        padroes = [re.compile(str(p), re.I) for p in padroes_raw if str(p).strip()]
        if not padroes:
            return texto
        linhas_out = []
        em_codigo = False
        removidas = 0
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                linhas_out.append(ln)
                continue
            if em_codigo or not st or st.startswith(("#", ">", "|")):
                linhas_out.append(ln)
                continue
            pref_bul = ""
            corpo_ln = ln
            m_b = re.match(r"^(\s*[-*•]\s+)(.+)$", ln)
            if m_b:
                pref_bul, corpo_ln = m_b.group(1), m_b.group(2)
            sents = _dividir_sentencas_seguro(corpo_ln)
            if not sents:
                linhas_out.append(ln)
                continue
            mantidas = []
            alterou_ln = False
            for s in sents:
                # Remove trechos entre aspas antes de testar para nunca apagar citação direta.
                s_sem_aspas = re.sub(r"\"[^\"\n]*\"|“[^”\n]*”", " ", s)
                bate_despedida = any(rx.search(s_sem_aspas) for rx in padroes)
                if not bate_despedida:
                    mantidas.append(s)
                    continue
                tem_dado = bool(_RE_DADO_OBJETIVO_DESPEDIDA.search(s_sem_aspas))
                tem_assinatura = bool(_RE_ASSINATURA_EXPLICITA_NEWSLETTER.search(s_sem_aspas))
                if tem_dado and not tem_assinatura:
                    mantidas.append(s)
                    continue
                removidas += 1
                alterou_ln = True
            if not alterou_ln:
                linhas_out.append(ln)
            elif mantidas:
                linhas_out.append(f"{pref_bul}{' '.join(mantidas)}")
        if not removidas:
            return texto
        logger.info(f"Saneamento: removida(s) {removidas} sentença(s) de despedida/auto-referência de newsletter.")
        return re.sub(r"\n{3,}", "\n\n", "\n".join(linhas_out)).strip()
    except Exception:
        return texto


_RE_PROTEGIDO_DECIMAL_PT = re.compile(
    r"(```[\s\S]*?```|`[^`\n]+`|\[[^\]]+\]\([^)]+\)|https?://\S+|www\.\S+|"
    r"\b[A-Za-z0-9-]+\.(?:com|net|org|br|io|ai|gov|edu|co|uk|dev|app)\b|"
    r"\bv\d+(?:\.\d+)+\b|"
    r"\bCVSS\s+v?\d+\.\d+\b|"
    r"\b(?:iOS|macOS|Android|Windows|Linux|Python|GPT|Claude|Gemini|Llama|HTTP|TLS|SSL|USB|HDMI|DirectX|OpenGL|Unreal|Unity)\s*v?\d+(?:\.\d+)+\b|"
    r"\b\d+(?:\.\d+){2,}\b)",
    re.I,
)
_RE_DEC_MOEDA_PT = re.compile(r"((?:R|US|CA|AU)\\?\$|€|£)(\s*)(\d+)\.(\d{1,2})(?!\.\d)(?!\d)")
_RE_DEC_UNIDADE_PT = re.compile(
    r"(?<![\d.])(\d+)\.(\d{1,2})(?!\.\d)(?!\d)"
    r"(?=\s*(?:%|mil\b|milh(?:ão|ões)\b|bilh(?:ão|ões)\b|trilh(?:ão|ões)\b|bi\b|mi\b|tri\b|"
    r"x\b|vezes\b|pontos?\b|p\.p\.|metros?\b|horas?\b|minutos?\b|segundos?\b|kg\b|cm\b|km\b))",
    re.I,
)
_RE_DEC_ZERO_3_PT = re.compile(
    r"(?<![\d.])(0)\.(\d{3})(?!\.\d)(?!\d)(?=\s*(?:segundos?\b|ms\b|metros?\b|cm\b|mm\b|kg\b|g\b|%))",
    re.I,
)


_RE_CVSS_VERSAO_SCORE_PT = re.compile(
    r"(\bCVSS\s+v?\d+\.\d+\s+(?:de\s+)?)(\d+)\.(\d{1,2})(?!\.\d)(?!\d)",
    re.I,
)


def _regexes_score_decimal_ptbr():
    padroes = list(getattr(config, "CONSOLIDACAO_PADROES_SCORE_DECIMAL_PTBR", None) or [])
    if not padroes:
        padroes = [
            r"(?:pontua[çc][ãa]o|score|nota|avalia[çc][ãa]o|[íi]ndice)\s+"
            r"(?:(?:m[áa]xima|m[íi]nima|cr[íi]tica|alta|m[ée]dia|baixa|base|final|global)\s+)?"
            r"(?:(?:de\s+)?(?:gravidade\s+)?)?(?:CVSS\s+(?:v?\d+(?:\.\d+)?\s+)?)?(?:de\s+)?",
            r"CVSS\s+(?:v?\d+(?:\.\d+)?\s+)?(?:de\s+)?",
        ]
    out = []
    for p in padroes:
        try:
            out.append(re.compile(rf"(\b(?:{p}))(\d+)\.(\d{{1,2}})(?!\.\d)(?!\d)", re.I))
        except re.error:
            continue
    return out


def normalizar_decimais_ptbr(texto, idioma="pt"):
    """Converte ponto decimal EN -> vírgula PT-BR em moeda/%/escala/unidade/CVSS (nunca toca em EN, versões ou domínios)."""
    if not texto or "." not in str(texto) or str(idioma or "pt").strip().lower().startswith("en"):
        return texto
    try:
        trocas = 0

        def _rep_score(m):
            nonlocal trocas
            trocas += 1
            return f"{m.group(1)}{m.group(2)},{m.group(3)}"

        # Converte escores imediatamente após versão CVSS (ex.: `CVSS v3.1 de 9.8` -> `CVSS v3.1 de 9,8`)
        # preservando o ponto da versão da especificação (`3.1`) antes da segmentação de protegidos.
        texto_pre = _RE_CVSS_VERSAO_SCORE_PT.sub(_rep_score, str(texto))
        partes = _RE_PROTEGIDO_DECIMAL_PT.split(texto_pre)
        rxs_score = _regexes_score_decimal_ptbr()

        def _rep_moeda(m):
            nonlocal trocas
            trocas += 1
            return f"{m.group(1)}{m.group(2)}{m.group(3)},{m.group(4)}"

        def _rep_unid(m):
            nonlocal trocas
            trocas += 1
            return f"{m.group(1)},{m.group(2)}"

        for idx in range(0, len(partes), 2):
            seg = partes[idx]
            if "." not in seg:
                continue
            seg = _RE_DEC_MOEDA_PT.sub(_rep_moeda, seg)
            seg = _RE_DEC_UNIDADE_PT.sub(_rep_unid, seg)
            seg = _RE_DEC_ZERO_3_PT.sub(_rep_unid, seg)
            for rx_s in rxs_score:
                seg = rx_s.sub(_rep_score, seg)
            partes[idx] = seg
        if not trocas:
            return texto
        logger.info(f"Saneamento: normalizado(s) {trocas} decimal(is) EN -> PT-BR.")
        return "".join(partes)
    except Exception:
        return texto


_RE_NEGRITO_NUMERO_ISOLADO = re.compile(
    r"\*\*("
    r"(?:(?:R|US|CA|AU)\\?\$\s*)?"
    r"\d+(?:[.,]\d+)?"
    r"(?:"
    r"%"
    r"|\s+(?:ou|a|e)\s+\d+(?:[.,]\d+)?%?"
    r"|\s+(?:dias?|mes(?:es)?|anos?|gols?|jogos?|partidas?|pontos?|vezes|horas?|minutos?|segundos?|mil|milh(?:ão|ões)|bilh(?:ão|ões)|trilh(?:ão|ões))"
    r")?"
    r")\*\*(?!\s*:)",
    re.I,
)


def remover_negrito_numeros_isolados(texto):
    """Remove `**negrito**` residual em números/percentuais isolados na prosa sem tocar em rótulos (`- **1822:**`)."""
    if not texto or "**" not in str(texto):
        return texto
    try:
        linhas_out = []
        em_codigo = False
        trocas = 0
        for ln in str(texto).splitlines():
            st = ln.strip()
            if st.startswith("```"):
                em_codigo = not em_codigo
                linhas_out.append(ln)
                continue
            if em_codigo or st.startswith("#") or "**" not in ln:
                linhas_out.append(ln)
                continue

            # Preserva rótulo inicial de bullet (ex.: `- **1822:** ...` ou `- **22h15** — ...`).
            m_rot = re.match(r"^(\s*-\s+\*\*[^*\n]+?\*\*[:\s—–-]+)(.*)$", ln)
            if m_rot:
                pref, resto = m_rot.group(1), m_rot.group(2)
            else:
                pref, resto = "", ln

            def _desnegritar(m):
                nonlocal trocas
                trocas += 1
                return m.group(1)

            resto_limpo = _RE_NEGRITO_NUMERO_ISOLADO.sub(_desnegritar, resto)
            linhas_out.append(f"{pref}{resto_limpo}")
        if not trocas:
            return texto
        logger.info(f"Saneamento: removido(s) {trocas} negrito(s) residual(is) em número(s) isolado(s).")
        return "\n".join(linhas_out)
    except Exception:
        return texto


_RE_SIGLA_AST_ENVOLTA = re.compile(r"(?<!\\)\*([A-Z](?:\*[A-Z]){2,})\*")
_RE_SIGLA_AST_SOLTA = re.compile(r"(?<![\\*A-Za-z])([A-Z](?:\*[A-Z]){2,})(?![\\*A-Za-z])")


_RE_NAO_FINANCEIRO_BRAVO = re.compile(
    r"\b(?:johnny|rio|estado|pr[êe]mio|grito|aplauso|muito|manda|um)\s+bravo\b|\bbravo!\b",
    re.I,
)
_RE_CTX_EMPRESA_B3 = re.compile(
    r"\b(?:a[çc][õo]es?|bolsa|b3|ibovespa|alta|baixa|dispar|recu|cai|sub|fech|valoriz|desvaloriz|"
    r"lucro|preju[íi]zo|receita|dividendo|balan[çc]o|petr[óo]leo|fus[ãa]o|aquisi[çc][ãa]o|em\s+alta|em\s+baixa|"
    r"papel|pap[ée]is|ativa|ativo|ticker|cota[çc][ãa]o)\b",
    re.I,
)


def aplicar_aliases_empresas_b3(texto, idioma="pt"):
    """Normaliza tickers B3 e aliases corporativos conhecidos (ex.: `Bravo` -> `Brava Energia`, BL-011)."""
    if not texto or str(idioma or "pt").strip().lower().startswith("en"):
        return texto
    try:
        out = _substituir_tickers_b3(str(texto))
        aliases = getattr(config, "CONSOLIDACAO_ALIASES_EMPRESAS_B3", None) or {}
        pares = sorted(
            ((str(k).strip(), str(v).strip()) for k, v in aliases.items() if str(k).strip() and str(v).strip()),
            key=lambda x: -len(x[0]),
        )
        if not pares:
            return out
        partes = _RE_BLOCOS_CODIGO_MD.split(out)
        for idx in range(0, len(partes), 2):
            seg = partes[idx]
            for orig, dest in pares:
                if orig.lower() == "bravo":
                    # Só normaliza `Bravo` isolado em rótulo de bullet (`- **Bravo:**`) ou contexto financeiro claro,
                    # preservando `Rio Bravo`, `Johnny Bravo` e interjeições.
                    seg = re.sub(
                        r"(\*\*)\s*Bravo(\s*:?\s*\*\*)",
                        rf"\1{dest}\2",
                        seg,
                    )

                    def _repl_bravo(m, s_ref=seg, d=dest):
                        ini = max(0, m.start() - 30)
                        fim = min(len(s_ref), m.end() + 55)
                        janela = s_ref[ini:fim]
                        if _RE_NAO_FINANCEIRO_BRAVO.search(janela):
                            return m.group(0)
                        if _RE_CTX_EMPRESA_B3.search(s_ref[max(0, m.start() - 90):min(len(s_ref), m.end() + 90)]):
                            return d
                        return m.group(0)

                    seg = re.sub(r"\bBravo\b", _repl_bravo, seg)
                else:
                    rx = re.compile(rf"(?<![A-Za-zÀ-ÿ0-9]){re.escape(orig)}(?![A-Za-zÀ-ÿ0-9])", re.I)
                    seg = rx.sub(dest, seg)
            partes[idx] = seg
        return "".join(partes)
    except Exception as exc:
        logger.warning(f"Erro ao aplicar aliases B3 (fail-open): {exc}")
        return texto


def aplicar_aliases_titulos_ptbr(texto, idioma="pt"):
    """Normaliza títulos de obras para o nome oficial no Brasil (somente PT-BR, fora de código/URLs)."""
    if not texto or str(idioma or "pt").strip().lower().startswith("en"):
        return texto
    try:
        aliases = getattr(config, "CONSOLIDACAO_ALIASES_TITULOS_PTBR", None) or {}
        pares = sorted(
            ((str(k).strip(), str(v).strip()) for k, v in aliases.items() if str(k).strip() and str(v).strip()),
            key=lambda x: -len(x[0]),
        )
        if not pares:
            return texto
        txt_low = str(texto).lower()
        if not any(orig.lower() in txt_low for orig, _ in pares):
            return texto
        partes = _RE_PROTEGIDO_DECIMAL_PT.split(str(texto))
        trocas = 0
        for idx in range(0, len(partes), 2):
            seg = partes[idx]
            for orig, dest in pares:
                rx = re.compile(re.escape(orig), re.I)
                if rx.search(seg):
                    def _rep(_m, d=dest):
                        nonlocal trocas
                        trocas += 1
                        return d
                    seg = rx.sub(_rep, seg)
            partes[idx] = seg
        if not trocas:
            return texto
        logger.info(f"Saneamento: normalizado(s) {trocas} alias(es) de título PT-BR.")
        return "".join(partes)
    except Exception as exc:
        logger.warning(f"Erro ao aplicar aliases PT-BR (fail-open): {exc}")
        return texto


def proteger_asteriscos_internos_markdown(texto):
    """Escapa asteriscos internos em siglas como `*M*A*S*H*` -> `M\\*A\\*S\\*H` para não quebrar itálico Markdown."""
    if not texto or "*" not in str(texto):
        return texto
    try:
        partes = _RE_BLOCOS_CODIGO_MD.split(str(texto))
        trocas = 0

        def _esc(m):
            nonlocal trocas
            trocas += 1
            return m.group(1).replace("*", r"\*")

        for idx in range(0, len(partes), 2):
            seg = partes[idx]
            if "*" not in seg:
                continue
            seg = _RE_SIGLA_AST_ENVOLTA.sub(_esc, seg)
            seg = _RE_SIGLA_AST_SOLTA.sub(_esc, seg)
            partes[idx] = seg
        if not trocas:
            return texto
        logger.info(f"Saneamento: protegida(s) {trocas} sigla(s) com asteriscos internos.")
        return "".join(partes)
    except Exception as exc:
        logger.warning(f"Erro ao proteger asteriscos internos (fail-open): {exc}")
        return texto


def realocar_paragrafos_orfaos_clube(texto):
    """Move parágrafo órfão trocado de clube entre seções/subseções irmãs (ex.: parágrafo do Arsenal dentro de Liverpool)."""
    if not texto or "## " not in str(texto):
        return texto
    try:
        marcas = _obter_marcas_amplas_promocao_h3()
        if not marcas:
            return texto

        def _clube_unico_titulo(tit_txt):
            tn = _sem_acento_consolidacao(str(tit_txt or "")).lower()
            achados = []
            for m_c in sorted(marcas, key=len, reverse=True):
                if m_c and re.search(rf"(?<![a-z0-9]){re.escape(m_c)}(?![a-z0-9])", tn):
                    if not any(m_c in ja for ja in achados):
                        achados.append(m_c)
            if len(achados) == 1:
                return achados[0]
            if not achados:
                # Fallback genérico para clubes/times fora da lista estática (ex.: 'Movimentações do Arsenal').
                m_suf = re.search(
                    r"\bd[oa]\s+([A-ZÀ-Ý][a-zà-ÿ]+(?:\s+[A-ZÀ-Ý][a-zà-ÿ]+)?)\s*$",
                    str(tit_txt or "").strip(),
                )
                if m_suf:
                    cand = _sem_acento_consolidacao(m_suf.group(1)).lower().strip()
                    if len(cand) >= 4 and cand not in _STOPWORDS_TOPICO:
                        return cand
            return ""

        # Reconstrói blocos planos mantendo o cabeçalho original (## ou ###) e lista de parágrafos.
        linhas = str(texto).splitlines()
        blocos = []
        atual = {"header": None, "titulo": "", "clube": "", "linhas": []}
        for ln in linhas:
            m_h = re.match(r"^(#{2,3})\s+(.+?)\s*$", ln)
            if m_h:
                if atual["header"] is not None or atual["linhas"]:
                    blocos.append(atual)
                tit_h = m_h.group(2).strip()
                atual = {"header": ln, "titulo": tit_h, "clube": _clube_unico_titulo(tit_h), "linhas": []}
            else:
                atual["linhas"].append(ln)
        if atual["header"] is not None or atual["linhas"]:
            blocos.append(atual)

        mapa_clube_idx = {}
        for idx_b, b in enumerate(blocos):
            if b["clube"] and b["clube"] not in mapa_clube_idx:
                mapa_clube_idx[b["clube"]] = idx_b
        if len(mapa_clube_idx) < 2:
            return texto

        movidos = 0
        for idx_b, b in enumerate(blocos):
            clube_b = b["clube"]
            if not clube_b or not b["linhas"]:
                continue
            corpo_txt = "\n".join(b["linhas"]).strip()
            if not corpo_txt:
                continue
            paras = [p for p in re.split(r"\n\s*\n", corpo_txt) if p.strip()]
            if len(paras) < 2:
                continue
            paras_ficam = []
            for p_txt in paras:
                p_st = p_txt.strip()
                if p_st.startswith((">", "-", "*", "•")) or re.match(r"^\d+[.)]\s+", p_st):
                    paras_ficam.append(p_txt)
                    continue
                p_norm = _sem_acento_consolidacao(p_st).lower()
                # Se não menciona o próprio clube da seção e começa diretamente com outro clube irmão, move para a seção dona.
                if re.search(rf"(?<![a-z0-9]){re.escape(clube_b)}(?![a-z0-9])", p_norm):
                    paras_ficam.append(p_txt)
                    continue
                dest_idx = None
                for outro_clube, o_idx in mapa_clube_idx.items():
                    if outro_clube == clube_b or o_idx == idx_b:
                        continue
                    if re.match(rf"^(?:o|a)?\s*{re.escape(outro_clube)}\b", p_norm):
                        dest_idx = o_idx
                        break
                if dest_idx is not None:
                    dest_txt_norm = _sem_acento_consolidacao("\n".join(blocos[dest_idx]["linhas"])).lower()
                    if p_norm[:80] not in dest_txt_norm:
                        blocos[dest_idx]["linhas"].extend(["", p_st])
                    movidos += 1
                    logger.info(
                        f"Hierarquia: parágrafo órfão movido de '{b['titulo']}' para '{blocos[dest_idx]['titulo']}'."
                    )
                else:
                    paras_ficam.append(p_txt)
            b["linhas"] = ("\n\n".join(paras_ficam)).splitlines() if paras_ficam else []

        if not movidos:
            return texto
        partes_out = []
        for b in blocos:
            corpo_b = "\n".join(b["linhas"]).strip()
            if b["header"] is not None:
                partes_out.append(f"{b['header']}\n\n{corpo_b}".strip() if corpo_b else b["header"])
            elif corpo_b:
                partes_out.append(corpo_b)
        return re.sub(r"\n{3,}", "\n\n", "\n\n".join(partes_out)).strip()
    except Exception as exc:
        logger.debug(f"[Hierarquia] Realocação de parágrafo órfão ignorada (fail-open): {exc}")
        return texto


_RE_H3_GIRO_GENERICO_NEUTRO = re.compile(
    r"^(?:(?:outros?\s+|mais\s+)?destaques?(?:\s+(?:do\s+giro|esportivos?|da\s+rodada|de\s+ia|tech|do\s+mercado|corporativos?|de\s+sa[úu]de))?|"
    r"mais\s+notas?(?:\s+(?:r[áa]pidas?|esportivas?|curtas?|tech|de\s+mercado|de\s+neg[óo]cios))?|"
    r"notas?\s+(?:adicionais?|r[áa]pidas?|curtas?|da\s+rodada)|"
    r"giro\s+(?:complementar|adicional|extra)|"
    r"neg[óo]cios\s+e\s+mercado|mercado\s+e\s+(?:neg[óo]cios|finan[çc]as)|"
    r"tecnologia\s+e\s+(?:seguran[çc]a|ia)|intelig[êe]ncia\s+artificial|"
    r"cinema\s+e\s+(?:streaming|s[ée]ries)|s[ée]ries\s+e\s+streaming|games\s+e\s+ind[úu]stria|"
    r"(?:top|more|additional)\s+(?:quick\s+picks?|briefs?|highlights?)|around\s+the\s+world)(?:\s*\(\d+\))?$",
    re.I,
)


def remover_subtitulos_genericos_redundantes_giro(texto, programa="", idioma="pt", max_bullets_sem_h3=12):
    """Remove subtítulos `###` genéricos redundantes em `## Giro Rápido` (ex.: `Destaques Esportivos`, `Mais Notas de Negócios`).

    Por quê: alinhado ao teto real de `lista_longa` (12 bullets), subtítulos amplos/genéricos sem eixos
    temáticos realmente distintos quebram a leitura contínua no áudio.
    """
    if not texto or not str(texto).strip():
        return texto, 0
    try:
        prog_eff = (programa or "").strip() or _inferir_programa_do_markdown(texto)
        eh_en = str(idioma or "pt").strip().lower().startswith("en")
        neutros, _ = _resolver_config_giro_programa(prog_eff, idioma=("en" if eh_en else "pt"))
        neutros_norm = {_norm_titulo_chave(n) for n in (neutros or []) if str(n).strip()}

        def _eh_h3_neutro(tit_h3):
            t_limpo = re.sub(r"\s*\(\d+\)\s*$", "", (tit_h3 or "").strip()).strip()
            if not t_limpo:
                return True
            if _norm_titulo_chave(t_limpo) in neutros_norm:
                return True
            return bool(_RE_H3_GIRO_GENERICO_NEUTRO.match(_sem_acento_consolidacao(t_limpo)))

        secoes = _dividir_h2(str(texto))
        removidos_total = 0
        novas_secoes = []
        for s in secoes:
            tit = (s.get("titulo") or "").strip()
            if not tit or not _RE_SECAO_GIRO_MANCHETES.match(tit):
                novas_secoes.append(s)
                continue
            conteudo, rabo = _separar_rabo(s["linhas"][1:])
            intro_txt, subs = _dividir_blocos_com_h3("\n".join(conteudo))
            if not subs:
                novas_secoes.append(s)
                continue
            total_bullets = sum(
                1 for ln in conteudo if re.match(r"^\s*[-*•]\s+", ln)
            )
            if total_bullets > int(max_bullets_sem_h3 or 12):
                novas_secoes.append(s)
                continue
            cats_tematicas = [
                sub["titulo"] for sub in subs
                if (sub.get("titulo") or "").strip() and not _eh_h3_neutro(sub["titulo"])
            ]
            # Se há < 2 categorias temáticas reais (ex.: 0 temáticas e 2 genéricas, ou apenas 1 ### solitário), achata para lista direta!
            if len(cats_tematicas) >= 2 or (len(cats_tematicas) == 1 and len(subs) > 1):
                # Caso misto (1 categoria temática real + 1 genérica como 'Outros Destaques Esportivos') com <= 12 bullets:
                # se o único outro grupo for neutro genérico e tudo couber em <= 12 bullets, mantém apenas se forem temas distintos;
                # caso haja 0 categorias temáticas ou apenas 1 ### único no Giro inteiro, achata completamente.
                if len(cats_tematicas) >= 2:
                    novas_secoes.append(s)
                    continue
            if len(cats_tematicas) == 1 and len(subs) > 1:
                novas_secoes.append(s)
                continue

            linhas_planas = [f"## {tit}", ""]
            if intro_txt and intro_txt.strip():
                linhas_planas.extend(intro_txt.strip().splitlines())
            for sub in subs:
                for ln in (sub.get("linhas") or []):
                    if ln.strip():
                        linhas_planas.append(ln)
            linhas_planas.extend(rabo)
            novas_secoes.append({"titulo": tit, "linhas": linhas_planas})
            removidos_total += len(subs)

        if not removidos_total:
            return texto, 0
        logger.info(f"Saneamento: removido(s) {removidos_total} subtítulo(s) ### genérico(s)/redundante(s) no Giro.")
        reconstruido = "\n\n".join(
            re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
            for s in novas_secoes
            if any(l.strip() for l in s["linhas"])
        )
        return re.sub(r"\n{3,}", "\n\n", reconstruido).strip(), removidos_total
    except Exception as exc:
        logger.debug(f"[Consolidação] Limpeza de ### redundantes no Giro ignorada (fail-open): {exc}")
        return texto, 0


def descolar_e_reorganizar_giro(texto, programa="", idioma="pt", consolidar=True):
    """Separa bullets, achata subtítulos artificiais, deduplica e só então reagrupa o Giro (sem `###` genéricos redundantes)."""
    if not texto or not str(texto).strip():
        return texto
    try:
        atual = separar_bullets_colados_mesma_linha(str(texto))
        atual, _ = unificar_secoes_giro_duplicadas(atual)
        atual = _achatar_subtitulos_artificiais_giro(atual, programa=programa, idioma=idioma)
        atual, _ = normalizar_e_deduplicar_giro(atual)
        atual = deduplicar_bullets_internos_giro(atual)
        if consolidar:
            atual = deduplicar_giros_contra_manchetes(atual)
        atual, _ = agrupar_giro_extenso_deterministico(atual, programa=programa, idioma=idioma)
        atual, _ = remover_subtitulos_genericos_redundantes_giro(atual, programa=programa, idioma=idioma)
        return re.sub(r"\n{3,}", "\n\n", atual).strip()
    except Exception as exc:
        logger.warning(f"Erro ao descolar e reorganizar Giro (fail-open): {exc}")
        return texto


def suavizar_manchetes_sem_lastro(texto):
    """Troca termos acusatórios ('calote', 'golpe') em `##`/`###` quando o corpo não traz lastro lexical."""
    if not texto or not str(texto).strip():
        return texto
    try:
        regras = list(getattr(config, "CONSOLIDACAO_SUBSTITUICOES_MANCHETE_SEM_LASTRO", None) or ())
        if not regras:
            return texto
        secoes = _dividir_h2(str(texto))
        if not secoes:
            return texto
        alterou = False
        blocos = []
        for s in secoes:
            linhas = list(s.get("linhas") or [])
            tit = (s.get("titulo") or "").strip()
            if not tit:
                blocos.append("\n".join(linhas).strip())
                continue
            corpo_norm = _sem_acento_consolidacao("\n".join(linhas[1:])).lower()
            novo_tit = tit
            for regra in regras:
                if not isinstance(regra, dict):
                    continue
                pat = str(regra.get("termo_titulo") or "").strip()
                sub = str(regra.get("substituto") or "").strip()
                lastros = [
                    _sem_acento_consolidacao(str(t)).lower().strip()
                    for t in (regra.get("termos_lastro_obrigatorio") or ())
                    if str(t).strip()
                ]
                if not pat or not sub or not re.search(pat, novo_tit, re.I):
                    continue
                if any(re.search(rf"\b{re.escape(l)}\b", corpo_norm) for l in lastros):
                    continue

                def _rep_case(m, _sub=sub):
                    orig = m.group(0)
                    if orig.isupper():
                        return _sub.upper()
                    if orig[0].isupper():
                        return _sub[0].upper() + _sub[1:]
                    return _sub

                novo_tit = re.sub(pat, _rep_case, novo_tit, flags=re.I)
            if novo_tit != tit:
                alterou = True
                linhas[0] = f"## {novo_tit}"
                logger.info(f"Saneamento: manchete suavizada sem lastro ('{tit}' -> '{novo_tit}').")
            blocos.append("\n".join(linhas).strip())
        if not alterou:
            return texto
        return "\n\n".join(b for b in blocos if b).strip()
    except Exception as exc:
        logger.debug(f"Suavização de manchete sem lastro ignorada (fail-open: {exc}).")
        return texto


_RE_SUFIXO_PARTE_1 = re.compile(r"\s*(?:[-–—]\s*|\(\s*)Parte\s+1\s*\)?\s*$", re.I)
_RE_SUFIXO_PARTE_2 = re.compile(r"\s*(?:[-–—]\s*|\(\s*)Parte\s+2\s*\)?\s*$", re.I)


def limpar_subtitulos_parte_orfa(texto):
    """Elimina `### ... - Parte 1` órfão (sem `Parte 2`), fundindo irmãos da mesma modalidade quando <= 12 bullets."""
    if not texto or "### " not in str(texto) or "parte 1" not in str(texto).lower():
        return texto
    try:
        secoes = _dividir_h2(str(texto))
        if not secoes:
            return texto
        alterou = False
        blocos = []
        for s in secoes:
            linhas = list(s.get("linhas") or [])
            tit_pai = (s.get("titulo") or "").strip()
            if not tit_pai:
                blocos.append("\n".join(linhas).strip())
                continue
            intro, subs = _dividir_intro_e_subsecoes(linhas)
            if not subs:
                blocos.append("\n".join(linhas).strip())
                continue
            tem_parte_2 = {
                _sem_acento_consolidacao(_RE_SUFIXO_PARTE_2.sub("", (sb.get("titulo") or "")).strip()).lower()
                for sb in subs
                if _RE_SUFIXO_PARTE_2.search(sb.get("titulo") or "")
            }
            subs_out = []
            alterou_sec = False
            idx = 0
            while idx < len(subs):
                sb = subs[idx]
                tit_s = (sb.get("titulo") or "").strip()
                if _RE_SUFIXO_PARTE_1.search(tit_s):
                    base = _RE_SUFIXO_PARTE_1.sub("", tit_s).strip()
                    base_n = _sem_acento_consolidacao(base).lower()
                    if base_n not in tem_parte_2:
                        pal_prim = _sem_acento_consolidacao(base.split()[0]).lower() if base.split() else ""
                        if idx + 1 < len(subs):
                            prox = subs[idx + 1]
                            tit_p = (prox.get("titulo") or "").strip()
                            pal_prox = _sem_acento_consolidacao(tit_p.split()[0]).lower() if tit_p.split() else ""
                            bul_1 = [ln for ln in (sb.get("linhas") or [])[1:] if re.match(r"^\s*[-*•]\s+", ln)]
                            bul_2 = [ln for ln in (prox.get("linhas") or [])[1:] if re.match(r"^\s*[-*•]\s+", ln)]
                            if pal_prim and pal_prim == pal_prox and len(bul_1) + len(bul_2) <= 12:
                                tit_merged = base.split()[0]
                                linhas_m = [f"### {tit_merged}", ""] + bul_1 + bul_2
                                subs_out.append({"titulo": tit_merged, "linhas": linhas_m})
                                alterou = True
                                alterou_sec = True
                                idx += 2
                                logger.info(
                                    f"Saneamento: fundidos '{tit_s}' + '{tit_p}' em '### {tit_merged}' ({len(bul_1) + len(bul_2)} itens)."
                                )
                                continue
                        # Sem irmão compatível para fusão: apenas remove o sufixo artificial `- Parte 1`.
                        novas_ln_s = [f"### {base}"] + list((sb.get("linhas") or [])[1:])
                        subs_out.append({"titulo": base, "linhas": novas_ln_s})
                        alterou = True
                        alterou_sec = True
                        idx += 1
                        continue
                subs_out.append(sb)
                idx += 1
            if not alterou_sec:
                blocos.append("\n".join(linhas).strip())
            else:
                partes = ["\n".join(intro).strip()]
                for sb_o in subs_out:
                    partes.append("\n".join(sb_o.get("linhas") or []).strip())
                blocos.append(re.sub(r"\n{3,}", "\n\n", "\n\n".join(p for p in partes if p)).strip())
        if not alterou:
            return texto
        return re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocos if b)).strip()
    except Exception as exc:
        logger.debug(f"Limpeza de subtítulos '- Parte 1' órfãos ignorada (fail-open: {exc}).")
        return texto


_PADROES_H3_GEOGRAFICO_AUX_PADRAO = (
    r"^pot[êe]ncias\s+d[eo]\s+futebol\b",
    r"^pa[íi]ses\s+andinos\b",
    r"^cone\s+sul\s+e\s+demais\s+pa[íi]ses\b",
    r"^(?:demais|outros)\s+pa[íi]ses\b",
)


def colapsar_h3_geograficos_auxiliares(texto):
    """Remove subtítulos `###` geográficos artificiais em listas auxiliares de uma mesma matéria `##`."""
    if not texto or "### " not in str(texto):
        return texto
    try:
        pats = (
            getattr(config, "CONSOLIDACAO_PADROES_H3_GEOGRAFICO_AUXILIAR", None)
            or _PADROES_H3_GEOGRAFICO_AUX_PADRAO
        )
        rxs = _compilar_padroes_config(pats)
        if not rxs:
            return texto
        secoes = _dividir_h2(str(texto))
        if not secoes:
            return texto
        alterou = False
        blocos = []
        for s in secoes:
            tit = (s.get("titulo") or "").strip()
            linhas = list(s.get("linhas") or [])
            if not tit or _eh_secao_estrutural_preservar_h3(tit):
                blocos.append("\n".join(linhas).strip())
                continue
            novas = [linhas[0]]
            rem_h3 = 0
            for ln in linhas[1:]:
                m_h3 = re.match(r"^###\s+(.+)$", ln.strip())
                if m_h3 and any(rx.search(m_h3.group(1).strip()) for rx in rxs):
                    rem_h3 += 1
                    alterou = True
                    continue
                novas.append(ln)
            if rem_h3:
                logger.info(f"Saneamento: colapsado(s) {rem_h3} subtítulo(s) `###` geográfico(s) artificial(is) em '{tit}'.")
            blocos.append(re.sub(r"\n{3,}", "\n\n", "\n".join(novas)).strip())
        if not alterou:
            return texto
        return re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocos if b)).strip()
    except Exception as exc:
        logger.debug(f"Colapso de `###` geográficos ignorado (fail-open: {exc}).")
        return texto


def remover_secoes_casca_vazia(texto):
    """Remove `##` não-estruturais sem corpo próprio antes do primeiro `###`, promovendo os `###` filhos para `##`."""
    if not texto or "### " not in str(texto):
        return texto
    try:
        secoes = _dividir_h2(str(texto))
        if not secoes:
            return texto
        alterou = False
        blocos = []
        for s in secoes:
            tit = (s.get("titulo") or "").strip()
            linhas = list(s.get("linhas") or [])
            if not tit or _eh_secao_estrutural_preservar_h3(tit):
                blocos.append("\n".join(linhas).strip())
                continue
            intro, subs = _dividir_intro_e_subsecoes(linhas)
            if not subs:
                blocos.append("\n".join(linhas).strip())
                continue
            corpo_intro = [
                ln.strip() for ln in intro[1:]
                if ln.strip() and ln.strip() not in ("---", "***", "___")
            ]
            if corpo_intro:
                blocos.append("\n".join(linhas).strip())
                continue
            # Não remove o `##` se o filho for subtítulo analítico genérico (ex.: `### Entenda o contexto` sob `## Motores V8`),
            # pois promover esse filho apagaria o sujeito real da matéria.
            if any(_eh_subsecao_analitica(sb.get("titulo") or "") for sb in subs):
                blocos.append("\n".join(linhas).strip())
                continue
            # Sem parágrafo nem bullet próprio antes do 1º `###` independente: é casca vazia — promove filhos para `##`
            # propagando o contexto curto do título-casca quando ele traz categoria temática real (ex.: 'Biggest Newsmaker of 2026').
            alterou = True
            propagar_ctx = not _eh_casca_generica_sem_contexto(tit)
            tit_pai_norm = _sem_acento_consolidacao(tit).lower()
            toks_pai_ctx = {
                w for w in re.findall(r"[a-z0-9]{4,}", tit_pai_norm)
                if w not in _STOPWORDS_TOPICO
            }
            logger.info(
                f"Saneamento: removida seção casca vazia '## {tit}' e promovida(s) {len(subs)} subseção(ões) para '##'."
            )
            for sb in subs:
                sb_lns = list(sb.get("linhas") or [])
                if sb_lns and sb_lns[0].startswith("### "):
                    tit_filho = sb_lns[0][4:].strip()
                    if propagar_ctx and "(" not in tit_filho:
                        filho_norm = _sem_acento_consolidacao(tit_filho).lower()
                        toks_filho = set(re.findall(r"[a-z0-9]{4,}", filho_norm))
                        tem_contexto_pai = tit_pai_norm in filho_norm or (
                            bool(toks_pai_ctx) and len(toks_pai_ctx & toks_filho) >= max(1, len(toks_pai_ctx) // 2 + 1)
                        )
                        if not tem_contexto_pai and (
                            _RE_SUBTITULO_IRMAO_PREMIACAO.match(tit_filho) or len(tit_filho.split()) <= 5
                        ):
                            tit_filho = f"{tit_filho} ({tit})"
                    sb_lns[0] = f"## {tit_filho}"
                blocos.append("\n".join(sb_lns).strip())
        if not alterou:
            return texto
        return re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocos if b)).strip()
    except Exception as exc:
        logger.debug(f"Remoção de seção casca vazia ignorada (fail-open: {exc}).")
        return texto


def remover_cargos_obsoletos_entidades(texto):
    """Remove rótulos parentéticos de cargos obsoletos configurados em `config.json` (ex.: `Mark Carney (Special Envoy)`)."""
    if not texto or "(" not in str(texto):
        return texto
    try:
        mapa = getattr(config, "GROUNDING_CARGOS_OBSOLETOS_ENTIDADES", None) or {}
        if not isinstance(mapa, dict) or not mapa:
            return texto
        atual = str(texto)
        removidos = 0
        for nome, cargos in mapa.items():
            nome_s = str(nome or "").strip()
            lista_c = [str(c).strip() for c in (cargos or ()) if str(c).strip()]
            if not nome_s or not lista_c:
                continue
            alt_c = "|".join(re.escape(c) for c in sorted(lista_c, key=len, reverse=True))
            rx = re.compile(rf"({re.escape(nome_s)}(?:\*\*|\*)?)[ \t]*\((?:{alt_c})\)", re.I)

            def _rep(m):
                nonlocal removidos
                removidos += 1
                return m.group(1)

            atual = rx.sub(_rep, atual)
        if removidos:
            logger.info(f"Saneamento: removido(s) {removidos} cargo(s) obsoleto(s) entre parênteses.")
        return atual
    except Exception as exc:
        logger.debug(f"Remoção de cargos obsoletos ignorada (fail-open: {exc}).")
        return texto


def remover_tag_entidade_redundante_na_frase(texto):
    """Remove `(Clube)`/`(Empresa)` redundante logo após nome próprio quando já citado no mesmo período ou título `##`."""
    if not texto or "(" not in str(texto):
        return texto
    try:
        secoes = _dividir_h2(str(texto))
        if not secoes:
            return texto
        alterou = False
        removidos = 0
        rx_tag = re.compile(
            r"(\b[A-ZÀ-Ý][A-Za-zÀ-ÿ0-9'-]+(?:\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ0-9'-]+){0,3})[ \t]*\(([^()\n]{3,35})\)"
        )
        blocos = []
        for s in secoes:
            linhas = list(s.get("linhas") or [])
            tit_norm = _sem_acento_consolidacao((s.get("titulo") or "")).lower()
            novas = [linhas[0]] if (linhas and s.get("titulo")) else []
            for ln in (linhas[1:] if s.get("titulo") else linhas):
                st = ln.strip()
                if not st or st.startswith(("#", ">", "```")) or "(" not in ln:
                    novas.append(ln)
                    continue

                def _sub_red(m, _ln=ln, _tit_n=tit_norm):
                    nonlocal alterou, removidos
                    ent_nome, tag = m.group(1), m.group(2).strip()
                    if re.match(r"^(?:ex[\s-]|former\s+)", tag, re.I):
                        return m.group(0)
                    # Ignora datas, placares e moedas; permite até 4 palavras ('Presidente do STF') e siglas >= 2 letras ('BC', 'STF').
                    if re.search(r"\d|[$€£%]", tag) or len(tag.split()) > 4:
                        return m.group(0)
                    tag_n = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(tag).lower()).strip()
                    if len(tag_n) < 2:
                        return m.group(0)
                    # Compara dentro da mesma frase (fora do próprio parêntese), aposto anterior com cargo+órgão ou título `##`.
                    antes_ln = _ln[:m.start()]
                    depois_ln = _ln[m.end():]
                    ini_f = max(antes_ln.rfind("."), antes_ln.rfind("!"), antes_ln.rfind("?")) + 1
                    fim_rel = min([p for p in (depois_ln.find("."), depois_ln.find("!"), depois_ln.find("?")) if p >= 0] or [len(depois_ln)])
                    antes_frase_n = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(antes_ln[ini_f:]).lower()).strip()
                    frase_ctx = re.sub(
                        r"[^a-z0-9]+",
                        " ",
                        _sem_acento_consolidacao(f"{antes_ln[ini_f:]} {ent_nome} {depois_ln[:fim_rel]}").lower(),
                    ).strip()
                    stop_tag = {"de", "da", "do", "das", "dos", "no", "na", "em", "of", "for", "the"}
                    toks_tag = [t for t in tag_n.split() if t not in stop_tag]
                    toks_antes = set(antes_frase_n.split()[-10:])
                    aposto_redundante = bool(toks_tag) and (
                        all(t in toks_antes for t in toks_tag)
                        or (
                            tag_n in {"stf", "stj", "tse", "tcu", "bc", "bcb", "pgr"}
                            and bool(toks_antes & {"ministro", "ministra", "presidente", "relator", "relatora", "procurador", "procuradora"})
                        )
                    )
                    # Verifica tanto a tag literal quanto o núcleo distintivo de clubes compostos
                    # (ex.: 'Red Bull Bragantino' já citado como 'Bragantino', 'Bayern de Munique' como 'Bayern').
                    stop_clube_nuc = {"red", "bull", "real", "borussia", "athletico", "atletico", "club", "clube", "sport", "esporte", "futebol", "inter", "internazionale", "de", "da", "do", "dos", "das"}
                    toks_nuc = [t for t in toks_tag if len(t) >= 5 and t not in stop_clube_nuc]
                    nucleo_na_frase = bool(toks_nuc) and any(
                        re.search(rf"\b{re.escape(tn)}\b", frase_ctx) for tn in toks_nuc
                    )
                    if (
                        aposto_redundante
                        or nucleo_na_frase
                        or (len(tag_n) >= 4 and re.search(rf"\b{re.escape(tag_n)}\b", frase_ctx))
                        or (len(tag_n) >= 4 and re.search(rf"\b{re.escape(tag_n)}\b", _tit_n))
                    ):
                        alterou = True
                        removidos += 1
                        return ent_nome
                    return m.group(0)

                novas.append(rx_tag.sub(_sub_red, ln))
            blocos.append("\n".join(novas).strip())
        if not alterou:
            return texto
        logger.info(f"Saneamento: removida(s) {removidos} tag(s) parentética(s) redundante(s) no mesmo período/título.")
        return "\n\n".join(b for b in blocos if b).strip()
    except Exception as exc:
        logger.debug(f"Remoção de tags redundantes ignorada (fail-open: {exc}).")
        return texto


def remover_frase_vazada_outra_manchete(texto):
    """Remove frase final intrusa de uma seção `##` quando antecipa pauta já dedicada em outro `##` abaixo."""
    if not texto or not str(texto).strip():
        return texto
    try:
        secoes = _dividir_h2(str(texto))
        if len(secoes) < 3:
            return texto
        meta_secoes = []
        for idx, s in enumerate(secoes):
            tit = (s.get("titulo") or "").strip()
            if not tit or _eh_secao_estrutural_preservar_h3(tit):
                meta_secoes.append(None)
                continue
            intro_lns, _ = _dividir_intro_e_subsecoes(s.get("linhas") or [])
            corpo_intro = "\n".join(ln for ln in intro_lns[1:] if not ln.lstrip().startswith(">")).strip()
            abertura = corpo_intro[:420]
            ents_tit = {
                _sem_acento_consolidacao(e).lower()
                for e in _entidades_especificas_texto(tit)
                if len(e) >= 4
            }
            toks_alvo = {
                t for t in _tokens_distintivos_promocao_h3(f"{tit} {abertura}")
                if len(t) >= 4
            }
            meta_secoes.append((tit, ents_tit, toks_alvo))

        alterou = False
        blocos = []
        for i, s in enumerate(secoes):
            linhas = list(s.get("linhas") or [])
            tit_i = (s.get("titulo") or "").strip()
            if meta_secoes[i] is None:
                blocos.append("\n".join(linhas).strip())
                continue
            # Localiza o último parágrafo da introdução (antes do 1º `###`).
            idx_h3 = next((k for k in range(1, len(linhas)) if linhas[k].strip().startswith("### ")), len(linhas))
            idx_ult_p = None
            for k in range(idx_h3 - 1, 0, -1):
                st_k = linhas[k].strip()
                if st_k and not st_k.startswith((">", "-", "*", "•")):
                    idx_ult_p = k
                    break
            if idx_ult_p is None:
                blocos.append("\n".join(linhas).strip())
                continue
            paragrafo = linhas[idx_ult_p]
            frases = _dividir_frases_paragrafo(paragrafo)
            if len(frases) < 2:
                blocos.append("\n".join(linhas).strip())
                continue
            ult_frase = frases[-1]
            ctx_antes_n = _sem_acento_consolidacao(
                tit_i + " " + " ".join(linhas[1:idx_ult_p]) + " " + " ".join(frases[:-1])
            ).lower()
            ents_ult = {
                _sem_acento_consolidacao(e).lower()
                for e in _entidades_especificas_texto(ult_frase)
                if len(e) >= 4
            }
            toks_ult = {t for t in _tokens_distintivos_promocao_h3(ult_frase) if len(t) >= 4}
            # Só remove se a frase citar entidade forte que é tema de outro `##` abaixo E ausente no próprio contexto anterior.
            eh_intrusa = False
            alvo_tit = ""
            for j in range(len(secoes)):
                if j == i or meta_secoes[j] is None:
                    continue
                tit_j, ents_tit_j, toks_j = meta_secoes[j]
                ents_unicas_j = {
                    e for e in (ents_ult & ents_tit_j)
                    if " " in e and not re.search(rf"\b{re.escape(e)}\b", ctx_antes_n)
                }
                if not ents_unicas_j:
                    continue
                toks_comuns_j = toks_ult & toks_j
                if len(toks_comuns_j) >= 3:
                    eh_intrusa = True
                    alvo_tit = tit_j
                    break
            if eh_intrusa:
                novo_p = " ".join(frases[:-1]).strip()
                if novo_p:
                    linhas[idx_ult_p] = novo_p
                    alterou = True
                    logger.info(
                        f"Saneamento: removida frase vazada de '## {alvo_tit}' no fim de '## {tit_i}'."
                    )
            blocos.append("\n".join(linhas).strip())
        if not alterou:
            return texto
        return re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocos if b)).strip()
    except Exception as exc:
        logger.debug(f"Remoção de frase vazada ignorada (fail-open: {exc}).")
        return texto


_DIAS_SEMANA_PT_LISTA = (
    "segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
    "sexta-feira", "sábado", "domingo",
)
_MESES_PT_LISTA = (
    "", "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)


def ancorar_referencias_temporais_dia_anterior(texto):
    """Ancora `hoje`/`ontem`/`nesta <dia_d-1>` e contagens `em X dias (data)` na data do cabeçalho unificado (PT-BR)."""
    if not texto or not str(texto).strip():
        return texto
    try:
        linhas_all = str(texto).splitlines()
        h1 = next((ln for ln in linhas_all if ln.startswith("# ")), "")
        dt_h1 = extrair_data_de_texto(h1)
        if not dt_h1:
            return texto
        dt_ant = dt_h1 - datetime.timedelta(days=1)
        dia_ant = _DIAS_SEMANA_PT_LISTA[dt_ant.weekday()]
        dia_ant_curto = dia_ant.split("-")[0]
        art_ant = "no" if dia_ant in ("sábado", "domingo") else "na"
        prep_desta = "do" if dia_ant in ("sábado", "domingo") else "da"
        prep_para = "para o" if dia_ant in ("sábado", "domingo") else "para a"
        data_ant_ext = f"{dt_ant.day} de {_MESES_PT_LISTA[dt_ant.month]}"

        mapa_meses = {m.lower(): idx for idx, m in enumerate(_MESES_PT_LISTA) if idx > 0}
        meses_alt = "|".join(re.escape(m) for m in _MESES_PT_LISTA[1:])
        rx_em_x_dias = re.compile(
            rf"\bem\s+(\d{{1,3}})\s+dias\s*(\(\s*(\d{{1,2}})\s+de\s+({meses_alt})(?:\s+de\s+(20\d{{2}}))?\s*\))",
            re.I,
        )

        def _recalcular_em_x_dias(m_cd):
            qtd_txt, bloco_par, dia_txt, mes_txt, ano_txt = (
                m_cd.group(1),
                m_cd.group(2),
                m_cd.group(3),
                m_cd.group(4).lower(),
                m_cd.group(5),
            )
            mes_num = mapa_meses.get(mes_txt)
            if not mes_num:
                return m_cd.group(0)
            ano_num = int(ano_txt) if ano_txt else (dt_h1.year + 1 if mes_num < dt_h1.month else dt_h1.year)
            try:
                dt_alvo = datetime.date(ano_num, mes_num, int(dia_txt))
            except ValueError:
                return m_cd.group(0)
            delta = (dt_alvo - dt_h1).days
            if delta < 0 or delta == int(qtd_txt):
                return m_cd.group(0)
            if delta == 0:
                return f"hoje {bloco_par}"
            if delta == 1:
                return f"amanhã {bloco_par}"
            return f"em {delta} dias {bloco_par}"

        secoes = _dividir_h2(str(texto))
        if not secoes:
            return texto
        alterou = False
        padrao_dia_ant = (
            rf"(?:{re.escape(dia_ant)}|{re.escape(dia_ant_curto)}(?!-feira))"
            if "-" in dia_ant
            else re.escape(dia_ant)
        )
        rx_nesta_ontem = re.compile(rf"\bnest[ae]\s+{padrao_dia_ant}\b", re.I)
        rx_desta_ontem = re.compile(rf"\bdest[ae]\s+{padrao_dia_ant}\b", re.I)
        rx_para_esta_ontem = re.compile(rf"\bpara\s+est[ae]\s+{padrao_dia_ant}\b", re.I)
        rx_tregua_hoje = re.compile(r"\b(prevista\s+para\s+come[çc]ar\s+[àa]s\s+\d{1,2}h\s+de)\s+hoje\b", re.I)
        rx_verbo_hoje = re.compile(
            r"\b(sancionou|publicou|aprovou|assinou|anunciou|informou|estreou|realizou|divulgou|lan[çc]ou|ocorreu|proferiu)\s+hoje\b",
            re.I,
        )
        rx_noite_hoje = re.compile(r"\b(a\s+noite\s+de)\s+hoje\s+(apresenta)\b", re.I)
        rx_data_d1_explicita = re.compile(
            rf"\b{dt_ant.day}\s+de\s+{re.escape(_MESES_PT_LISTA[dt_ant.month])}\b|\({dt_ant.day:02d}/{dt_ant.month:02d}\)",
            re.I,
        )

        blocos = []
        for s in secoes:
            linhas = list(s.get("linhas") or [])
            tit = (s.get("titulo") or "").strip()
            txt_sec = "\n".join(linhas)
            eh_d1 = bool(
                rx_nesta_ontem.search(txt_sec)
                or rx_desta_ontem.search(txt_sec)
                or rx_para_esta_ontem.search(txt_sec)
                or rx_data_d1_explicita.search(txt_sec)
            )
            tem_contagem = bool(rx_em_x_dias.search(txt_sec))
            mudou_sec = False
            if eh_d1 or rx_tregua_hoje.search(txt_sec) or tem_contagem:
                novas = []
                for idx_l, ln in enumerate(linhas):
                    nl = rx_em_x_dias.sub(_recalcular_em_x_dias, ln)
                    if idx_l == 0 and rx_nesta_ontem.search(nl):
                        nl = re.sub(r"\batinge\b", "atingiu", nl, flags=re.I)
                        nl = rx_nesta_ontem.sub(f"{art_ant} {dia_ant}, {data_ant_ext}", nl)
                    elif rx_nesta_ontem.search(nl):
                        nl = rx_nesta_ontem.sub(f"{art_ant} {dia_ant}, {data_ant_ext}", nl)
                    if rx_desta_ontem.search(nl):
                        nl = rx_desta_ontem.sub(f"{prep_desta} {dia_ant} ({dt_ant.day})", nl)
                    if rx_para_esta_ontem.search(nl):
                        nl = rx_para_esta_ontem.sub(f"{prep_para} {dia_ant} ({dt_ant.day})", nl)
                    nl = rx_tregua_hoje.sub(r"\1 ontem", nl)
                    if eh_d1:
                        nl = rx_verbo_hoje.sub(rf"\1 ontem ({dt_ant.day})", nl)
                        nl = rx_noite_hoje.sub(r"\1 ontem apresentou", nl)
                    if nl != ln:
                        mudou_sec = True
                        alterou = True
                    novas.append(nl)
                if mudou_sec:
                    logger.info(f"Saneamento temporal: ancoradas referências relativas ao cabeçalho em '{tit}'.")
                blocos.append("\n".join(novas).strip())
            else:
                blocos.append(txt_sec.strip())
        if not alterou:
            return texto
        return "\n\n".join(b for b in blocos if b).strip()
    except Exception as exc:
        logger.debug(f"Ancoragem temporal d-1 ignorada (fail-open: {exc}).")
        return texto


def sanitizar_markdown_final(texto, consolidar=True, idioma="pt", programa=""):
    """Higieniza o Markdown final antes de salvar e subir para o Drive."""
    m_cerca = _RE_CERCA_EXTERNA.match(texto)
    if m_cerca:
        texto = m_cerca.group(1)

    texto = _RE_APROFUNDE.sub("", texto)
    texto = _RE_TWITTER_LIXO.sub("", texto)
    texto = _RE_DEITICO_LINK_ORFAO.sub("", texto)
    texto = _RE_EMBED_X_ORFAO.sub("", texto)
    texto = _RE_MOEDA_USD_CURTA.sub("US$", texto)
    texto = _RE_MOEDA_DUPLICADA.sub(r"\1", texto)
    texto = _RE_MARCADOR_DESCRICAO_IMAGEM.sub("", texto)
    texto = _RE_MARCA_PLUS.sub(r"\1 Plus", texto)
    texto = _RE_NAO_PEGADINHA_RISOS.sub("", texto)
    texto = _RE_HORARIO_REDACAO_SOLTO.sub("", texto)
    texto = _RE_RISOS_CACOETE.sub(lambda m: "" if m.group(0).lstrip().startswith("(") else ".", texto)
    texto = _RE_SUBTITULO_ESTAGI.sub(r"\1Entenda o contexto", texto)
    texto = _RE_CONECTOR_ORFAO_SECAO.sub(lambda m: m.group(1) + m.group(2).upper(), texto)
    texto = _RE_TEXTO_MOSTRA.sub(
        lambda m: ("A" if m.group(1) == "O" else "a") + " análise mostra como",
        texto,
    )

    linhas = texto.splitlines()
    linhas_processadas = []
    viu_h1 = False

    for linha in linhas:
        l_strip = linha.strip()

        if (
            _RE_CREDITO_RESIDUAL.match(l_strip)
            or _RE_LINHA_CREDITO_SOLTO.match(l_strip)
            or _RE_SUBTITULO_CONVERSACIONAL_RUIDO.match(l_strip)
            or re.match(r"^\*{0,2}[“\"”❝❞]\*{0,2}$", l_strip)
            or re.match(r"^>\s*[—–\-]\s*\(@\)\s*$", l_strip)
        ):
            continue

        if re.match(r"^#\s+", linha):
            if not viu_h1:
                viu_h1 = True
                linhas_processadas.append(linha)
            else:
                linhas_processadas.append("#" + linha)
            continue

        m_tit = _RE_TITULO_PONTUADO.match(linha)
        if m_tit and linha.startswith("#"):
            linha = m_tit.group(1)

        linhas_processadas.append(linha)

    limpo = "\n".join(linhas_processadas)
    if idioma != "en":
        limpo = traduzir_titulos_secao_pt(limpo)
        limpo = aplicar_aliases_titulos_ptbr(limpo, idioma=idioma)
    limpo = proteger_asteriscos_internos_markdown(limpo)
    limpo = remover_negrito_numeros_isolados(limpo)
    limpo = normalizar_tts(limpo, idioma=idioma)
    limpo = corrigir_titulos_gaguejados(limpo)
    limpo = remover_tags_entidade_vazadas(limpo)
    limpo = remover_cargos_obsoletos_entidades(limpo)
    limpo = remover_apostos_parenteticos_redundantes(limpo)
    limpo = remover_tag_entidade_redundante_na_frase(limpo)
    limpo = harmonizar_cargo_historico_intra_secao(limpo)
    limpo = limpar_atribuicao_podcasts_terceiros(limpo)
    limpo = limpar_atribuicao_portais_vetados(limpo)
    limpo = suavizar_manchetes_sem_lastro(limpo)
    limpo = sanear_bastidores_prosa(limpo)
    limpo = sanear_mecanismo_prosa(limpo, idioma=idioma)
    limpo = limpar_despedidas_newsletter_prosa(limpo, idioma=idioma)
    limpo = normalizar_decimais_ptbr(limpo, idioma=idioma)
    limpo = limpar_pontuacao_quebrada_pos_parentese(limpo)
    limpo = converter_listas_numeradas_opinativas_em_bullets(limpo)
    limpo = limpar_primeira_pessoa_newsletter(limpo)
    limpo = converter_dialogos_roteiro_em_prosa(limpo, idioma=idioma)
    limpo = remover_stubs_orfaos(limpo)
    limpo = normalizar_rankings_h3_em_bullets(limpo)
    limpo = corrigir_cargos_mandato_vigente(limpo, idioma=idioma)
    limpo = colapsar_dupla_introducao(limpo)
    limpo = deduplicar_paragrafos_intra_secao(limpo)
    limpo = remover_bullets_resumo_redundantes(limpo)
    limpo = remover_paragrafos_redundantes_secao(limpo)
    limpo = limpar_sinopses_repetidas_subsecoes(limpo)
    limpo = remover_quadros_visuais_newsletter(limpo)
    limpo = remover_secoes_enquete_audiencia(limpo)
    # Remove quizzes visuais/sem gabarito antes da condensação para nunca mutilar quizzes válidos nem mascarar ausência de resposta.
    limpo = remover_quizzes_visuais_ou_incompletos(limpo)
    limpo = remover_spoiler_antes_quiz(limpo)
    limpo = condensar_premiacoes_extensas(limpo)
    limpo, _ = condensar_listas_longas_materia(limpo, idioma=idioma)
    limpo = filtrar_bullets_ocos_sem_fato(limpo)
    limpo = deduplicar_secoes(limpo, consolidar=consolidar)
    if programa:
        limpo = filtrar_bullets_fora_escopo_giro(limpo, programa=programa)
    limpo = descolar_e_reorganizar_giro(limpo, programa=programa, idioma=idioma, consolidar=consolidar)
    if consolidar:
        limpo, _ = incorporar_destaques_curtos_no_giro(limpo, idioma=idioma, criar_giro_se_ausente=False)
    limpo, _ = remover_subsecoes_h3_vazias_ou_duplicadas(limpo)
    limpo = remover_wrappers_coluna_newsletter(limpo, programa=programa)
    limpo = colapsar_h3_geograficos_auxiliares(limpo)
    limpo = remover_secoes_casca_vazia(limpo)
    limpo = remover_frase_vazada_outra_manchete(limpo)
    if idioma != "en":
        limpo = ancorar_referencias_temporais_dia_anterior(limpo)
    limpo = promover_subsecoes_desconexas(limpo)
    limpo = realocar_paragrafos_orfaos_clube(limpo)
    limpo = realocar_em_alta_em_baixa(limpo)
    limpo = deduplicar_fechamento_mercado(limpo)
    limpo = remover_secoes_clickbait_e_listas_vazias(limpo)
    limpo = remover_secoes_metatexto_e_vazias(limpo)
    limpo = limpar_subtitulos_parte_orfa(limpo)
    limpo, _ = agrupar_giro_extenso_deterministico(limpo, programa=programa, idioma=idioma)
    limpo, _ = remover_subtitulos_genericos_redundantes_giro(limpo, programa=programa, idioma=idioma)
    limpo = remover_secoes_vazias(limpo)
    limpo = remover_enquetes_e_feedback_newsletter(limpo)
    if not bool(getattr(config, "CONSOLIDACAO_ESCAPAR_CIFROES_SAIDA", False)):
        limpo = desescapar_cifroes_moeda_markdown(limpo)
    if not bool(getattr(config, "GROUNDING_INSERIR_ANCORA_TOPO", False)):
        try:
            from .grounding import remover_ancora_vinculos_topo

            limpo = remover_ancora_vinculos_topo(limpo)
        except Exception:
            pass
    return re.sub(r"\n{3,}", "\n\n", limpo).strip()


_RE_BLOCOS_CODIGO_MD = re.compile(r"(```[\s\S]*?```|`[^`\n]+`)")
_RE_CIFRAO_MOEDA_PREFIXO = re.compile(r"(?<!\w)(US|R|CA|AU|NZ|HK|MX)\$(?!\$)(?=\s|\d|$|[^\w$])")
_RE_CIFRAO_MOEDA_CURTO = re.compile(r"(?<!\w)(C|A|S)\$(?!\$)(?=\s*\d)")
_RE_CIFRAO_MOEDA_SOLTO = re.compile(r"(?<!\\)(?<!\$)\$(?!\$)(?=\s*\d)")


def desescapar_cifroes_moeda_markdown(texto):
    """Remove escapes `\\$` antes de cifrões fora de blocos de código, mantendo `R$`/`US$`/`CA$` limpos."""
    if not texto or "\\$" not in str(texto):
        return texto
    partes = _RE_BLOCOS_CODIGO_MD.split(str(texto))
    for i in range(0, len(partes), 2):
        seg = partes[i]
        if "$" not in seg or "\\" not in seg:
            continue
        seg = re.sub(r"\\+\s*\$", "$", seg)
        partes[i] = seg
    return "".join(partes)


def escapar_cifroes_moeda_markdown(texto):
    """Escapa cifrões de moeda (`R$`, `US$`, `$100`) fora de blocos de código, sem duplo escape."""
    if not texto or "$" not in texto:
        return texto
    partes = _RE_BLOCOS_CODIGO_MD.split(texto)
    for i in range(0, len(partes), 2):
        seg = partes[i]
        if "$" not in seg:
            continue
        seg = re.sub(r"(?<!\w)(US|R|CA|AU|NZ|HK|MX)\\+\s+\$", r"\1\$", seg)
        seg = re.sub(r"\\{2,}\$", r"\$", seg)
        seg = _RE_CIFRAO_MOEDA_PREFIXO.sub(r"\1\$", seg)
        seg = _RE_CIFRAO_MOEDA_CURTO.sub(r"\1\$", seg)
        seg = _RE_CIFRAO_MOEDA_SOLTO.sub(r"\$", seg)
        partes[i] = seg
    return "".join(partes)


def eh_extracao_vazia_ou_invalida(texto):
    """Detecta quando o e-mail era puramente promocional/administrativo e não gerou pauta real."""
    if not texto:
        return True
    limpo = texto.strip()
    if "[SEM_CONTEUDO_EDITORIAL]" in limpo:
        return True
    sem_h1 = re.sub(r"^#\s+.*$", "", limpo, flags=re.M).strip()
    return len(sem_h1) < MINIMO_CARACTERES_EDICAO


# --- Reconciliação de datas, placares e números conflitantes -----------------

PROMPT_RECONCILIACAO_CONFLITOS = {
    "pt": (
        "Você é editor jornalístico de precisão. A seção Markdown abaixo agrupa fontes diferentes "
        "com divergências explícitas listadas em <conflitos>. Reconcilie essas contradições no próprio texto "
        "(ex.: explicite pré-estreia vs. estreia oficial, estimativas independentes ou janelas diferentes), "
        "mantendo 100% dos fatos, citações, título `##`, subtítulos `###` e números originais em 3ª pessoa "
        "jornalística (sem inventar dados, sem virar roteiro de podcast e sem cercas ```)."
    ),
    "en": (
        "You are a precision news editor. Output MUST be 100% English (NEVER output Portuguese). "
        "The Markdown section below merges multiple sources with explicit "
        "divergences listed in <conflicts>. Reconcile those contradictions inline (e.g., clarify early preview vs. "
        "official release date, independent estimates, or distinct timeframes), preserving 100% of facts, quotes, "
        "`##` heading, `###` subheadings, and original numbers in objective 3rd-person journalism (no invented data, "
        "no podcast script format, no ``` fences)."
    ),
}

_RE_SECAO_IGNORAR_RECONCILIACAO = re.compile(
    r"^(?:resultados|fechamento\s+de\s+mercado|panorama\s+de\s+mercado|markets|"
    r"agenda|voz\s+dos|listener|enquete|daily\s+poll|"
    r"(?:principais\s+)?lan[çc]amentos|estreias\s+d[eo]|tudo\s+o\s+que\s+chega|"
    r"curiosidade|game\s+do|quiz|trivia|drop\s+the\s+pin)\b",
    re.I,
)
_RE_JA_RECONCILIADO = re.compile(
    r"(?:nota\s+editorial\s+sobre|editorial\s+note\s+on|pr[eé]-estreia\s+vs\.?|fontes\s+distintas|different\s+sources)",
    re.I,
)
_RE_VERBO_ESTREIA = re.compile(
    r"\b(?:estreia(?:r[aá])?|estreando|lan[çc]amento|lan[çc]ad[oa]|chega(?:r[aá])?\s+aos\s+cinemas|"
    r"chegam\s+ao\s+cat[aá]logo|nos\s+cinemas\s+brasileiros|em\s+exibi[çc][aã]o|"
    r"premieres?|releases?|launches?|opens?\s+in\s+theaters)\b",
    re.I,
)
_RE_INTERVALO_DATA = re.compile(
    r"\b(?:de|entre)\s+\d{1,2}\s+(?:a|e|–|-)\s+\d{1,2}\s+de\s+[a-záéíóúâêôãõç]+\b|"
    r"\b[a-záéíóúâêôãõç]+\s+\d{1,2}\s*(?:–|-|to|and)\s*\d{1,2}\b",
    re.I,
)
_RE_DATA_DIA_MES_PT = re.compile(
    r"\b(?:dia\s+)?(\d{1,2})\s+de\s+(janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|"
    r"setembro|outubro|novembro|dezembro)(?:\s+de\s+(20\d{2}))?\b",
    re.I,
)
_RE_DATA_MES_DIA_EN = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|november|december)"
    r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?\b",
    re.I,
)
_RE_PLACAR_COMPLETO = re.compile(
    r"\b([A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç.-]{2,}(?:\s+(?:de|da|do|dos|das|[A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç.-]{1,}))?)"
    r"\s+(\d{1,2})\s*[xX×]\s*(\d{1,2})\s+"
    r"([A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç.-]{2,}(?:\s+(?:de|da|do|dos|das|[A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç.-]{1,}))?)\b"
)
_RE_JANELAS_VENDAS = (
    ("primeira_semana", re.compile(r"\b(?:primeira\s+semana|first\s+week|7\s+dias|sete\s+dias)\b", re.I), "primeira semana"),
    ("dez_dias", re.compile(r"\b(?:dez\s+dias|10\s+dias|ten\s+days)\b", re.I), "dez dias"),
    ("primeiro_dia", re.compile(r"\b(?:primeiro\s+dia|first\s+day|dia\s+1|day\s+one)\b", re.I), "primeiro dia"),
    ("primeiro_mes", re.compile(r"\b(?:primeiro\s+m[êe]s|first\s+month|30\s+dias)\b", re.I), "primeiro mês"),
)
_RE_APROX = re.compile(
    r"\b(?:quase|cerca\s+de|aproximadamente|perto\s+de|mais\s+de|menos\s+de|ao\s+redor\s+de|"
    r"nearly|almost|about|around|over|roughly)\b",
    re.I,
)
_RE_CTX_FISCAL_TRIBUTARIO = re.compile(
    r"\b(?:impostos?|tributos?|tributa[çc][aã]o|csll|iof|ir\s+m[ií]nimo|"
    r"ajuste\s+fiscal|pacote\s+fiscal|corte\s+de\s+gastos|d[ií]vida\s+p[úu]blica|"
    r"fazenda|al[ií]quota|big\s+techs?|produtores\s+rurais|bancos)\b",
    re.I,
)
_GRUPOS_METRICAS = (
    ("bilheteria", re.compile(r"\b(?:bilheteria|arrecadou|arrecada[çc][aã]o|box\s+office|abertura\s+nos\s+eua)\b", re.I)),
    ("orcamento", re.compile(r"\b(?:or[çc]amento|custou|budget)\b", re.I)),
    ("visualizacoes", re.compile(r"\b(?:visualiza[çc][õo]es|views)\b", re.I)),
    ("demissoes", re.compile(r"\b(?:demiss[õo]es|demitir[aá]|layoffs?|cortes\s+de\s+vagas)\b", re.I)),
)


def _normalizar_clube_placar(nome):
    norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(nome)).strip()
    aliases_cfg = (getattr(config, "FUTEBOL", None) or {}).get("aliases_placares") or {}
    aliases = {_limpar_nome_obra(k): _limpar_nome_obra(v) for k, v in aliases_cfg.items() if k and v}
    if norm in aliases:
        return aliases[norm]
    # Remove siglas/palavras institucionais genéricas (FC, SC, EC, Club, etc.) antes de reconsultar aliases.
    sem_inst = re.sub(r"\b(?:fc|sc|ec|ac|cf|clube|club|esporte clube)\b", " ", norm).strip()
    sem_inst = re.sub(r"\s+", " ", sem_inst)
    return aliases.get(sem_inst, sem_inst or norm)


def _extrair_placares_texto(texto):
    achados = []
    for m in _RE_PLACAR_COMPLETO.finditer(texto or ""):
        t1 = _normalizar_clube_placar(m.group(1))
        t2 = _normalizar_clube_placar(m.group(4))
        if len(t1) < 3 or len(t2) < 3 or t1 == t2:
            continue
        par = frozenset((t1, t2))
        achados.append({
            "par": par,
            "mandante": t1,
            "visitante": t2,
            "g1": int(m.group(2)),
            "g2": int(m.group(3)),
            "bruto": m.group(0).strip(),
        })
    return achados


def _dividir_frases_reconciliacao(texto):
    linhas_prosa = [
        l.strip() for l in (texto or "").splitlines()
        if l.strip() and not l.strip().startswith("#")
    ]
    frases = []
    for l in linhas_prosa:
        for f in re.split(r"(?<=[.!?])\s+", l):
            if f.strip():
                frases.append(f.strip())
    return frases


def _dividir_frases_com_subsecao(texto):
    """Retorna pares `(sub_idx, frase)` preservando mudanças de subseção `###`."""
    sub_idx = 0
    frases = []
    for raw in (texto or "").splitlines():
        l = raw.strip()
        if not l:
            continue
        if l.startswith("###"):
            sub_idx += 1
            continue
        if l.startswith("#"):
            continue
        for f in re.split(r"(?<=[.!?])\s+", l):
            if f.strip():
                frases.append((sub_idx, f.strip()))
    return frases


_SUJEITOS_CONCRETOS_RECONC = {
    "longa", "filme", "filmes", "serie", "series", "jogo", "jogos",
    "contrato", "contratos", "acordo", "rodada", "livro", "album",
}
_STOPWORDS_SUJEITO_RECONC = {
    _sem_acento_consolidacao(w)
    for w in (
        list(_STOPWORDS_ENTIDADE_SEO)
        + list(_STOPWORDS_TOPICO)
        + list(_ROTULOS_NAO_PERSONAGEM)
        + [
            "a", "o", "as", "os", "e", "de", "da", "do", "das", "dos", "em", "na", "no", "nas", "nos",
            "um", "uma", "uns", "umas", "ao", "aos", "que", "se", "por", "para", "com", "sem",
            "sobre", "entre", "apos", "antes", "durante", "desde", "segundo", "conforme", "enquanto", "mas",
            "porem", "contudo", "todavia", "ja", "agora", "hoje", "ontem", "amanha", "the", "and", "for",
            "with", "from", "into", "onto", "that", "this", "these", "those", "its", "their", "his", "her",
            "orcamento", "custou", "custa", "custar", "budget", "bilheteria", "arrecadou", "arrecadacao",
            "box", "office", "visualizacoes", "views", "demissoes", "layoffs", "cortes", "vagas",
            "milhoes", "milhao", "bilhoes", "bilhao", "mil", "million", "billion", "dolares", "reais",
            "estimativa", "estimativas", "estima", "estimam", "estimado", "estimada", "estimados", "estimadas",
            "valor", "valores", "total", "totais", "cerca", "quase", "proximo", "proxima", "proximos",
            "dados", "iniciais", "finais", "refilmagens", "subiu", "caiu", "ficou", "teve", "tem", "tinha",
            "contou", "registrou", "atingiu", "alcancou", "superou", "somou", "chegou", "ficando", "passou",
            "exemplo", "novo", "nova", "novos", "novas", "grande", "grandes", "escala", "setor", "mercado",
            "analise", "analises", "analistas", "especialistas", "criticos", "fontes", "fonte", "patamar",
            "patamares", "adaptacao", "videogame", "empresa", "empresas", "estudio", "estudios", "produtora",
            "projeto", "projetos", "obra", "obras", "producao", "producoes", "levantamento", "levantamentos",
            "relatorio", "relatorios", "pesquisa", "numeros", "cifras", "abertura", "estreia", "semana",
            "dias", "mes", "ano", "anos", "comparativos", "investimentos", "ordem", "deve", "podem", "pode",
            "aponta", "apontam", "apontou", "indica", "indicam", "mostra", "mostram",
            ]
    )
} - _SUJEITOS_CONCRETOS_RECONC
_STOPWORDS_CURTAS_TITULO = {"de", "da", "do", "das", "dos", "e", "em", "na", "no", "the", "of", "in", "and", "to", "a"}
_RE_VALOR_METRICA = re.compile(
    r"((?:quase|cerca\s+de|aproximadamente|perto\s+de|nearly|almost|about|around)?\s*)"
    r"((?:US\\?\$|R\\?\$|€|£)?\s*\d+(?:[.,]\d+)?\s*(?:milh[õo]es|milh[ãa]o|bilh[õo]es|bilh[ãa]o|mil|million|billion|mi\b|bi\b|%)?)",
    re.I,
)
_RE_ITALICO_ENTIDADE = re.compile(r"(?<!\*)\*([^*\n]{2,60})\*(?!\*)|(?<!_)_([^_\n]{2,60})_(?!_)")
_RE_CAP_PROPRIO = re.compile(r"\b([A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç0-9.-]{1,})\b")


def _parse_valor_metrica_com_spans(frase):
    """Extrai `(valor_float, escala_normalizada, texto_bruto, eh_aprox, start, end)` de valores relevantes."""
    out = []
    for m in _RE_VALOR_METRICA.finditer(frase):
        bruto_num = re.search(r"(\d+(?:[.,]\d+)?)", m.group(2))
        if not bruto_num:
            continue
        num_str = bruto_num.group(1)
        low_m = m.group(2).lower().replace("\\$", "$")
        # Ignora anos civis isolados (1900..2099) sem moeda ou unidade para não confundir época histórica com estimativa.
        if re.fullmatch(r"(?:19|20)\d{2}", num_str) and not any(
            k in low_m for k in ("us$", "r$", "€", "£", "mil", "bilh", " mi", " bi", "%")
        ):
            continue
        if "." in num_str and "," not in num_str and len(num_str.split(".")[-1]) == 3:
            val = float(num_str.replace(".", ""))
        else:
            val = float(num_str.replace(".", "").replace(",", ".") if "," in num_str and "." in num_str else num_str.replace(",", "."))
        escala = "unidade"
        if "bilh" in low_m or "billion" in low_m or re.search(r"\bbi\b", low_m):
            escala = "bi"
        elif "milh" in low_m or "million" in low_m or re.search(r"\bmi\b", low_m):
            escala = "mi"
        elif "%" in low_m:
            escala = "%"
        elif "mil" in low_m:
            escala = "mil"
        if "us$" in low_m:
            escala = "usd_" + escala
        elif "r$" in low_m:
            escala = "brl_" + escala
        eh_aprox = bool(_RE_APROX.search(m.group(1)))
        out.append((val, escala, m.group(0).strip(), eh_aprox, m.start(), m.end()))
    return out


def _parse_valor_metrica(frase):
    """Extrai `(valor_float, escala_normalizada, texto_bruto, eh_aprox)` de valores numéricos relevantes."""
    return [(val, escala, txt_v, eh_aprox) for val, escala, txt_v, eh_aprox, _, _ in _parse_valor_metrica_com_spans(frase)]


def _extrair_sujeito_janela_numero(frase, start, end):
    """Extrai entidades nomeadas e substantivos-chave na janela imediata de um valor numérico."""
    janela = (frase or "")[max(0, start - 90) : min(len(frase or ""), end + 90)]
    entidades = set()
    for m_it in _RE_ITALICO_ENTIDADE.finditer(janela):
        trecho = m_it.group(1) or m_it.group(2) or ""
        for tok in re.findall(r"[a-z0-9]+", _sem_acento_consolidacao(trecho)):
            if len(tok) >= 3 and tok not in _STOPWORDS_CURTAS_TITULO and tok not in _STOPWORDS_SUJEITO_RECONC and not tok.isdigit():
                entidades.add(tok)
    for m_cap in _RE_CAP_PROPRIO.finditer(janela):
        bruto = m_cap.group(1)
        tok = _sem_acento_consolidacao(bruto).strip(".-")
        if tok in {"us", "u", "r", "ca", "au", "nz", "hk", "mx"}:
            continue
        if len(tok) >= 3 and tok not in _STOPWORDS_SUJEITO_RECONC and not tok.isdigit():
            entidades.add(tok)

    tokens_sujeito = {
        tok
        for tok in re.findall(r"[a-z0-9]+", _sem_acento_consolidacao(janela))
        if len(tok) >= 3 and tok not in _STOPWORDS_SUJEITO_RECONC and not tok.isdigit()
    }
    return entidades, tokens_sujeito


def _mesmo_sujeito_janela(ent_a, toks_a, ent_b, toks_b, titulo_toks):
    """Confirma sobreposição real de entidade/sujeito entre duas menções numéricas."""
    spec_a = ent_a - titulo_toks
    spec_b = ent_b - titulo_toks
    if spec_a and spec_b:
        return bool(spec_a & spec_b)
    if spec_a:
        return bool(spec_a & toks_b)
    if spec_b:
        return bool(spec_b & toks_a)
    if ent_a and ent_b:
        return bool(ent_a & ent_b)
    return bool(toks_a & toks_b)


def _detectar_conflitos_secao(secao, placares_resultados_globais=None, apenas_placares_externos=False):
    """Detecta conflitos internos (datas de estreia, janelas/estimativas) ou divergência de placar na seção."""
    tit = secao.get("titulo") or ""
    if not tit or _RE_SECAO_IGNORAR_RECONCILIACAO.match(tit):
        return []
    corpo = "\n".join(secao.get("linhas", [])[1:]).strip()
    if not corpo or _RE_JA_RECONCILIADO.search(corpo):
        return []

    conflitos = []
    if apenas_placares_externos:
        placares_sec = _extrair_placares_texto(corpo)
        por_par = {}
        for p in list(placares_resultados_globais or []) + placares_sec:
            chave_par = p["par"]
            assinatura = (p["mandante"], p["g1"], p["g2"])
            por_par.setdefault(chave_par, []).append((assinatura, p["bruto"]))
        for chave_par, lista_p in por_par.items():
            if not any(p["par"] == chave_par for p in placares_sec):
                continue
            assinaturas = {}
            for ass, br in lista_p:
                assinaturas.setdefault(ass, br)
            if len(assinaturas) >= 2:
                conflitos.append({"tipo": "placar", "valores": list(assinaturas.values())[:2]})
                break
        return conflitos

    frases = _dividir_frases_reconciliacao(corpo)

    # 1) Datas conflitantes para estreia/lançamento no mesmo mês
    por_mes_ano = {}
    for frase in frases:
        if not _RE_VERBO_ESTREIA.search(frase) or _RE_INTERVALO_DATA.search(frase):
            continue
        for m in _RE_DATA_DIA_MES_PT.finditer(frase):
            dia = int(m.group(1))
            mes = _MAPA_MESES_NOME.get(m.group(2).lower())
            ano = m.group(3) or ""
            if mes and 1 <= dia <= 31:
                por_mes_ano.setdefault((mes, ano), []).append((dia, m.group(0).strip()))
        for m in _RE_DATA_MES_DIA_EN.finditer(frase):
            dia = int(m.group(2))
            mes = _MAPA_MESES_NOME.get(m.group(1).lower())
            ano = m.group(3) or ""
            if mes and 1 <= dia <= 31:
                por_mes_ano.setdefault((mes, ano), []).append((dia, m.group(0).strip()))

    for (_, _), ocorrencias in por_mes_ano.items():
        dias_unicos = {}
        for dia, texto_d in ocorrencias:
            dias_unicos.setdefault(dia, texto_d)
        if len(dias_unicos) >= 2:
            lista_txt = [dias_unicos[d] for d in sorted(dias_unicos)]
            conflitos.append({"tipo": "data_estreia", "valores": lista_txt[:3]})
            break

    # 2) Placares divergentes dentro da seção ou contra ## RESULTADOS RECENTES
    placares_sec = _extrair_placares_texto(corpo)
    por_par = {}
    for p in list(placares_resultados_globais or []) + placares_sec:
        chave_par = p["par"]
        assinatura = (p["mandante"], p["g1"], p["g2"])
        por_par.setdefault(chave_par, []).append((assinatura, p["bruto"]))
    for chave_par, lista_p in por_par.items():
        if not any(p["par"] == chave_par for p in placares_sec):
            continue
        assinaturas = {}
        for ass, br in lista_p:
            assinaturas.setdefault(ass, br)
        if len(assinaturas) >= 2:
            conflitos.append({"tipo": "placar", "valores": list(assinaturas.values())[:2]})
            break

    # 3) Mesmo número em janelas temporais conflitantes (ex.: '53 milhões na 1ª semana' vs '53 milhões em 10 dias')
    janelas_por_num = {}
    for frase in frases:
        nums_f = set(_numeros(frase))
        if not nums_f:
            continue
        for j_id, j_rx, j_nome in _RE_JANELAS_VENDAS:
            if j_rx.search(frase):
                for num_norm in nums_f:
                    if len(num_norm) >= 2 and not re.fullmatch(r"20[23]\d", num_norm):
                        janelas_por_num.setdefault(num_norm, {})[j_id] = j_nome
    for num_norm, janelas in janelas_por_num.items():
        if len(janelas) >= 2:
            nomes_j = list(janelas.values())[:2]
            conflitos.append({
                "tipo": "estimativa_numero",
                "valores": [f"{num_norm} ({nomes_j[0]})", f"{num_norm} ({nomes_j[1]})"],
            })
            break

    # 4) Estimativas conflitantes na mesma métrica, escala, subseção ### e sobreposição real de sujeito.
    # Ignora bullets rotulados ('- **Item:** ...'), detalhamentos multi-item na mesma frase, contexto fiscal/tributário
    # e números de obras/entidades distintas ou de subseções ### diferentes.
    if not any(c["tipo"] == "estimativa_numero" for c in conflitos):
        titulo_toks = {
            tok
            for tok in re.findall(r"[a-z0-9]+", _sem_acento_consolidacao(tit))
            if len(tok) >= 3 and tok not in _STOPWORDS_SUJEITO_RECONC and not tok.isdigit()
        }
        por_metrica = {}
        for frase_idx, (sub_idx, frase) in enumerate(_dividir_frases_com_subsecao(corpo)):
            if re.match(r"^\s*[-*•]\s+\*{0,2}[^:*\n]{2,40}:\*{0,2}\s+", frase):
                continue
            vals_frase = [
                (val, escala, txt_v, eh_aprox, st, en)
                for val, escala, txt_v, eh_aprox, st, en in _parse_valor_metrica_com_spans(frase)
                if escala != "unidade" or val >= 100
                ]
            if not vals_frase:
                continue
            for m_nome, m_rx in _GRUPOS_METRICAS:
                if not m_rx.search(frase):
                    continue
                if m_nome == "bilheteria" and _RE_CTX_FISCAL_TRIBUTARIO.search(frase):
                    continue
                por_escala_frase = {}
                for val, escala, txt_v, eh_aprox, st, en in vals_frase:
                    por_escala_frase.setdefault(escala, []).append((val, txt_v, eh_aprox, st, en))
                for escala, itens_e in por_escala_frase.items():
                    if len({round(v, 6) for v, _, _, _, _ in itens_e}) >= 2:
                        continue
                    for val, txt_v, eh_aprox, st, en in itens_e:
                        ent_w, toks_w = _extrair_sujeito_janela_numero(frase, st, en)
                        por_metrica.setdefault((m_nome, escala, sub_idx), []).append(
                            (val, txt_v, eh_aprox, frase_idx, ent_w, toks_w)
                        )
        achou_estimativa = False
        for _, ocorrs in por_metrica.items():
            for i in range(len(ocorrs)):
                v1, t1, ap1, f1, ent1, toks1 = ocorrs[i]
                for j in range(i + 1, len(ocorrs)):
                    v2, t2, ap2, f2, ent2, toks2 = ocorrs[j]
                    if f1 == f2 or abs(v1 - v2) < 1e-6:
                        continue
                    if not _mesmo_sujeito_janela(ent1, toks1, ent2, toks2, titulo_toks):
                        continue
                    if v1 <= v2:
                        v_min, t_min = v1, t1
                        v_max, t_max, ap_max = v2, t2, ap2
                    else:
                        v_min, t_min = v2, t2
                        v_max, t_max, ap_max = v1, t1, ap1
                    # Arredondamento aproximado ('quase 15 milhões' vs '13,7 milhões') dentro de 15% é coerente, não conflito.
                    if ap_max and v_min > 0 and ((v_max - v_min) / v_min) <= 0.15:
                        continue
                    conflitos.append({"tipo": "estimativa_numero", "valores": [t_min, t_max]})
                    achou_estimativa = True
                    break
                if achou_estimativa:
                    break
            if achou_estimativa:
                break

    return conflitos


def _validar_secao_reconciliada(orig, cand, titulo_h2):
    """Aceita reconciliação por IA somente se preservar título ##, subtítulos ### e 100% dos números."""
    t = (cand or "").strip()
    m_cerca = re.match(r"^```(?:markdown|md)?\s*\n(.*?)\n```\s*$", t, flags=re.S | re.I)
    if m_cerca:
        t = m_cerca.group(1).strip()
    if not t:
        return None
    linhas = t.splitlines()
    while linhas and not linhas[0].strip():
        linhas.pop(0)
    if not linhas or not linhas[0].startswith("## "):
        return None
    linhas[0] = f"## {titulo_h2}"
    cand_norm = "\n".join(linhas).strip()

    h3_orig = [l[4:].strip() for l in orig.splitlines() if l.startswith("### ")]
    h3_cand = [l[4:].strip() for l in cand_norm.splitlines() if l.startswith("### ")]
    if len(h3_cand) != len(h3_orig):
        return None

    if set(_numeros(orig)) - set(_numeros(cand_norm)):
        return None
    if re.search(r"https?://|www\.", cand_norm) and not re.search(r"https?://|www\.", orig):
        return None
    return cand_norm


def _nota_reconciliacao_deterministica(conflito, idioma="pt"):
    vals = conflito.get("valores") or []
    a = vals[0] if len(vals) > 0 else "?"
    b = vals[1] if len(vals) > 1 else "?"
    tipo = conflito.get("tipo")
    if idioma == "en":
        if tipo == "data_estreia":
            return (
                f"*Editorial note on dates: different sources list distinct release dates ({a} vs. {b}), "
                "a common gap between early previews and wide theatrical openings.*"
            )
        if tipo == "placar":
            return (
                f"*Editorial note on scores: different sources report conflicting scorelines ({a} vs. {b}); "
                "official league results should be used as final reference.*"
            )
        return (
            f"*Editorial note on figures: different sources cite distinct estimates or timeframes for the same metric "
            f"({a} vs. {b}), reflecting independent reports.*"
        )
    if tipo == "data_estreia":
        return (
            f"*Nota editorial sobre datas: fontes distintas apontam datas diferentes para o lançamento ({a} e {b}), "
            "variação comum entre pré-estreia e estreia oficial.*"
        )
    if tipo == "placar":
        return (
            f"*Nota editorial sobre placar: fontes distintas registraram placares divergentes para o confronto ({a} vs. {b}); "
            "vale seguir o placar oficial nos resultados da rodada.*"
        )
    return (
        f"*Nota editorial sobre estimativas: fontes distintas trazem números ou janelas diferentes para o mesmo dado "
        f"({a} vs. {b}), refletindo levantamentos independentes.*"
    )


def _conflito_eh_severo(conflito):
    """Classifica conflitos graves (`placar` ou diferença numérica >= 50%) para acionar IA só quando necessário."""
    if not isinstance(conflito, dict):
        return False
    tipo = conflito.get("tipo")
    if tipo == "placar":
        return True
    if tipo == "estimativa_numero":
        vals = conflito.get("valores") or []
        if len(vals) >= 2:
            parsed = []
            for v in vals[:2]:
                p = _parse_valor_metrica(str(v))
                if p:
                    parsed.append(p[0])
            if len(parsed) == 2 and parsed[0][1] == parsed[1][1]:
                v1, v2 = parsed[0][0], parsed[1][0]
                v_min, v_max = min(v1, v2), max(v1, v2)
                if v_min > 0 and ((v_max - v_min) / v_min) >= 0.50:
                    return True
    return False


def identificar_secoes_multifonte(texto, fontes_preparadas, titulos_concatenados=None):
    """Identifica títulos `##` normalizados (lowercase) que combinam conteúdo de >= 2 fontes distintas."""
    multifonte = set()
    for item in titulos_concatenados or []:
        if not item:
            continue
        alvo = item.split("→")[-1].strip().lower()
        if alvo:
            multifonte.add(alvo)

    fontes_norm = [_sem_acento_consolidacao(f).lower() for f in (fontes_preparadas or []) if f and f.strip()]
    if len(fontes_norm) < 2 or not texto:
        return multifonte

    for s in _dividir_h2(texto):
        tit = (s.get("titulo") or "").strip()
        if not tit:
            continue
        chave_tit = tit.lower()
        if chave_tit in multifonte:
            continue
        toks_tit = [
            tok
            for tok in re.findall(r"[a-z0-9]+", _sem_acento_consolidacao(tit))
            if len(tok) >= 3 and tok not in _STOPWORDS_SUJEITO_RECONC and not tok.isdigit()
            ]
        if not toks_tit:
            continue
        min_hits = 1 if len(toks_tit) == 1 else max(2, (len(toks_tit) + 1) // 2)
        fontes_com_tema = 0
        for f_txt in fontes_norm:
            hits = sum(1 for tok in toks_tit if re.search(rf"\b{re.escape(tok)}\b", f_txt))
            if hits >= min_hits:
                fontes_com_tema += 1
        if fontes_com_tema >= 2:
            multifonte.add(chave_tit)

    return multifonte


def reconciliar_conflitos_factuais_detalhado(
    texto,
    idioma="pt",
    reconciliar_ia=None,
    somente_conflitos_severos=True,
    num_fontes=1,
    secoes_multifonte=None,
    permitir_placar_resultados_externos=False,
):
    """Detecta e reconcilia datas, placares e estimativas conflitantes dentro das seções agrupadas.

    Nunca dispara em edição/seção de fonte única (`num_fontes < 2`), exceto para confrontar placares com
    `## RESULTADOS RECENTES` quando `permitir_placar_resultados_externos=True`. Usa nota determinística
    em Python por padrão (0 tokens LLM), acionando IA apenas para placar ou divergência numérica severa (>= 50%).
    """
    info = {"conflitos_detectados": [], "reconciliados_ia": [], "reconciliados_deterministico": []}
    if not texto or not texto.strip():
        return texto, info
    if (num_fontes or 1) < 2 and not permitir_placar_resultados_externos:
        return texto, info

    try:
        secoes = _dividir_h2(texto)
        placares_globais = []
        for s in secoes:
            tit_low = (s["titulo"] or "").strip().lower()
            if tit_low.startswith("resultados"):
                placares_globais.extend(_extrair_placares_texto("\n".join(s["linhas"])))

        if (num_fontes or 1) < 2 and not placares_globais:
            return texto, info

        permitidas = (
            {t.strip().lower() for t in secoes_multifonte if t and str(t).strip()}
            if secoes_multifonte is not None
            else None
        )
        alteradas = []
        houve_mudanca = False
        prompt_base = PROMPT_RECONCILIACAO_CONFLITOS.get(idioma, PROMPT_RECONCILIACAO_CONFLITOS["pt"])

        for s in secoes:
            tit_sec = (s.get("titulo") or "").strip().lower()
            somente_placares_ext = (num_fontes or 1) < 2 or (
                permitidas is not None and tit_sec not in permitidas
            )
            if somente_placares_ext and not (permitir_placar_resultados_externos and placares_globais):
                alteradas.append(s)
                continue
            conflitos = _detectar_conflitos_secao(
                s,
                placares_resultados_globais=placares_globais,
                apenas_placares_externos=somente_placares_ext,
            )
            if not conflitos:
                alteradas.append(s)
                continue

            tit = s["titulo"]
            for c in conflitos:
                info["conflitos_detectados"].append({"secao": tit, **c})

            conteudo, rabo = _separar_rabo(s["linhas"])
            bloco_orig = "\n".join(conteudo).strip()
            resolvido_ia = None
            usar_ia = bool(reconciliar_ia) and (
                not somente_conflitos_severos or any(_conflito_eh_severo(c) for c in conflitos)
            )
            if usar_ia:
                resumo_conflitos = "\n".join(
                    f"- {c['tipo']}: {' vs. '.join(c['valores'])}" for c in conflitos
                )
                payload = f"<conflitos>\n{resumo_conflitos}\n</conflitos>\n\n{bloco_orig}"
                try:
                    resp = reconciliar_ia(payload, prompt_base)
                    resolvido_ia = _validar_secao_reconciliada(bloco_orig, resp, tit)
                except Exception as exc_ia:
                    log_detalhe.warning(
                        f"[yellow]⚠ Reconciliação com IA falhou em '{escape(tit)}' ({escape(str(exc_ia))}); "
                        f"aplicando nota determinística.[/yellow]"
                    )
                    resolvido_ia = None

            if resolvido_ia:
                s = {"titulo": tit, "linhas": resolvido_ia.splitlines() + rabo}
                info["reconciliados_ia"].append(tit)
                houve_mudanca = True
            else:
                notas = [_nota_reconciliacao_deterministica(c, idioma=idioma) for c in conflitos]
                s = {"titulo": tit, "linhas": conteudo + [""] + notas + rabo}
                info["reconciliados_deterministico"].append(tit)
                houve_mudanca = True
            alteradas.append(s)

        if not houve_mudanca:
            return texto, info

        reconstruido = "\n\n".join(
            re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
            for s in alteradas
            if any(l.strip() for l in s["linhas"])
        )
        reconstruido = re.sub(r"\n{3,}", "\n\n", reconstruido).strip()
        log_detalhe.info(
            f"[cyan]⚖ Reconciliação de conflitos: {len(info['conflitos_detectados'])} divergência(s) "
            f"reconciliada(s)[/cyan]"
        )
        return reconstruido, info
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Erro na reconciliação de conflitos ({escape(str(exc))}); mantendo texto original.[/yellow]")
        return texto, info


def injetar_callbacks_memoria_detalhado(*args, **kwargs):
    """Atalho de consolidação para ``memoria_editorial.injetar_callbacks_memoria_detalhado``."""
    from .memoria_editorial import injetar_callbacks_memoria_detalhado as _impl

    return _impl(*args, **kwargs)


def remover_itens_fora_de_escopo(texto, programa=""):
    """Remove seções `##`, subseções `###` e bullets de Giro que violem o escopo temático do programa."""
    if not texto or not texto.strip() or not programa:
        return texto, []

    try:
        from .web_sources import eh_fora_de_escopo_programa
    except Exception:
        return texto, []

    secoes = _dividir_h2(texto)
    if not secoes:
        return texto, []

    removidos = []
    secoes_mantidas = []
    conteudo_h2_total = sum(
        1 for s in secoes if s["titulo"] and not _RE_SECAO_GIRO_MANCHETES.match(s["titulo"])
    )

    for s in secoes:
        tit = s["titulo"]
        if not tit:
            secoes_mantidas.append(s)
            continue

        eh_giro = bool(_RE_SECAO_GIRO_MANCHETES.match(tit))
        eh_especial = _eh_secao_especial_nao_fundir(tit, linhas=s["linhas"]) and not eh_giro
        corpo_sec = "\n".join(s["linhas"][1:]).strip()

        if not eh_giro and not eh_especial:
            bloq_h2, mot_h2 = eh_fora_de_escopo_programa(tit, corpo=corpo_sec, programa=programa)
            if bloq_h2:
                if conteudo_h2_total <= 1:
                    removidos.append({"tipo": "h2", "titulo": tit, "motivo": mot_h2, "acao": "aviso_unico"})
                    secoes_mantidas.append(s)
                else:
                    conteudo_h2_total -= 1
                    removidos.append({"tipo": "h2", "titulo": tit, "motivo": mot_h2, "acao": "removido"})
                continue

        # Filtra bullets/subseções internas (Giro ou ### fora de escopo dentro de ## válido)
        novas_linhas = [s["linhas"][0]]
        conteudo, rabo = _separar_rabo(s["linhas"][1:])
        intro_txt, subs = _dividir_blocos_com_h3("\n".join(conteudo))

        def _filtrar_linhas_bloco(bloco_txt):
            linhas_out = []
            for ln in bloco_txt.splitlines():
                st = ln.strip()
                if re.match(r"^[-*•]\s+", st):
                    item_txt = re.sub(r"^[-*•]\s+", "", st)
                    bloq_b, mot_b = eh_fora_de_escopo_programa(item_txt, corpo=item_txt, programa=programa)
                    if bloq_b:
                        removidos.append({"tipo": "bullet", "titulo": item_txt[:80], "motivo": mot_b, "acao": "removido"})
                        continue
                linhas_out.append(ln)
            return "\n".join(linhas_out).strip()

        intro_limpa = _filtrar_linhas_bloco(intro_txt) if intro_txt else ""
        if intro_limpa:
            novas_linhas.extend(["", intro_limpa])

        subs_mantidas = 0
        for sub in subs:
            tit_sub = sub["titulo"]
            corpo_sub = "\n".join(sub["linhas"]).strip()
            bloq_s, mot_s = eh_fora_de_escopo_programa(tit_sub, corpo=corpo_sub, programa=programa)
            if bloq_s:
                removidos.append({"tipo": "h3", "titulo": tit_sub, "motivo": mot_s, "acao": "removido"})
                continue
            corpo_sub_limpo = _filtrar_linhas_bloco(corpo_sub)
            if not corpo_sub_limpo:
                continue
            subs_mantidas += 1
            novas_linhas.extend(["", f"### {tit_sub}", "", corpo_sub_limpo])

        novas_linhas.extend(rabo)
        if len(novas_linhas) <= 1 and not intro_limpa and subs_mantidas == 0:
            if not any(r.get("acao") == "aviso_unico" for r in removidos):
                continue
        secoes_mantidas.append({"titulo": tit, "linhas": novas_linhas})

    if not any(r.get("acao") == "removido" for r in removidos):
        return texto, removidos

    reconstruido = "\n\n".join(
        re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
        for s in secoes_mantidas
        if any(l.strip() for l in s["linhas"])
    )
    return re.sub(r"\n{3,}", "\n\n", reconstruido).strip(), removidos


def _extrair_data_iso_edicao_md(texto, data_edicao=None):
    """Infere data ISO (`YYYY-MM-DD`) da edição a partir do H1 ou usa data explícita/atual."""
    if data_edicao and re.match(r"^\d{4}-\d{2}-\d{2}", str(data_edicao).strip()):
        return str(data_edicao).strip()[:10]
    m_h1 = re.search(r"^#\s+(.+)$", str(texto or ""), re.M)
    cab = m_h1.group(1) if m_h1 else ""
    dt = extrair_data_de_texto(cab) or extrair_data_de_texto(texto)
    if dt:
        return dt.isoformat()
    return datetime.date.today().isoformat()


def _iter_regras_mandato_ativas(data_iso):
    """Retorna regras de `cargos_mandato_vigente` cujo mandato está em vigor em `data_iso`."""
    regras = getattr(config, "CONSOLIDACAO_CARGOS_MANDATO_VIGENTE", None) or ()
    ativas = []
    for reg in regras:
        if not isinstance(reg, dict):
            continue
        inicio = str(reg.get("inicio_mandato") or "").strip()
        fim = str(reg.get("fim_mandato") or "").strip()
        if not inicio or not data_iso:
            continue
        if data_iso < inicio or (fim and data_iso >= fim):
            continue
        ativas.append(reg)
    return ativas


def _aplicar_substituicao_cargo_vigente_linha(linha, reg, apenas_detectar=False):
    """Corrige `presidente eleito` fora de transição para o cargo em vigor preservando capitalização."""
    ent = str(reg.get("entidade") or "").strip()
    aliases = [str(a).strip() for a in (reg.get("aliases") or []) if str(a).strip()]
    nomes_alvo = [n for n in [ent, *aliases] if n]
    menciona_ent = bool(nomes_alvo) and any(
        re.search(rf"(?<![A-Za-zÀ-ÿ0-9]){re.escape(n)}(?![A-Za-zÀ-ÿ0-9])", linha, re.I)
        for n in nomes_alvo
    )
    cargo_pt = str(reg.get("cargo_vigente_pt") or "presidente dos EUA").strip()

    # Sempre bloqueia variante inequívoca ligada ao país ('presidente eleito dos EUA'), e variantes genéricas só quando citam o titular.
    substituições = [
        (re.compile(r"\b(presidentes?)[ -]eleit[oa]s?\s+(dos\s+(?:eua|estados\s+unidos))\b", re.I), lambda m: f"{m.group(1)} {m.group(2)}"),
        (re.compile(r"\b(presidentes?)[ -]eleit([oa]s?)\s+(american[oa]s?)\b", re.I), lambda m: f"{m.group(1)} {m.group(3)}"),
        (re.compile(r"\b(u\.?s\.?\s+president)[ -]elect\b", re.I), lambda m: m.group(1)),
        (re.compile(r"\b(president)[ -]elect(\s+of\s+the\s+(?:u\.?s\.?|united\s+states))\b", re.I), lambda m: f"{m.group(1)}{m.group(2)}"),
    ]
    if menciona_ent:
        substituições.extend([
            (re.compile(r"\b(presidentes?)[ -]eleit[oa]s?\b", re.I), lambda m: m.group(1)),
            (re.compile(r"\b(president)[ -]elect\b", re.I), lambda m: m.group(1)),
        ])

    achados = []
    nova = linha
    texto_scan = linha
    for rx, rep in substituições:
        if apenas_detectar:
            for m in rx.finditer(texto_scan):
                achados.append(f"{ent or cargo_pt}: '{m.group(0)}'")
            texto_scan = rx.sub(" ", texto_scan)
        else:
            nova = rx.sub(rep, nova)
    if apenas_detectar:
        return achados
    return nova


def encontrar_cargos_eleito_fora_transicao(texto, data_edicao=None):
    """Detecta menções de `presidente eleito` fora da janela de transição quando há mandato vigente."""
    if not texto or not str(texto).strip():
        return []
    try:
        data_iso = _extrair_data_iso_edicao_md(texto, data_edicao=data_edicao)
        regras = _iter_regras_mandato_ativas(data_iso)
        if not regras:
            return []
        achados = []
        vistos = set()
        for ln in str(texto).splitlines():
            s_ln = ln.strip()
            if not s_ln or s_ln.startswith("> **Mem"):
                continue
            for reg in regras:
                for item in _aplicar_substituicao_cargo_vigente_linha(ln, reg, apenas_detectar=True):
                    ch = item.lower()
                    if ch not in vistos:
                        vistos.add(ch)
                        achados.append(item)
        return achados
    except Exception:
        return []


def corrigir_cargos_mandato_vigente(texto, data_edicao=None, idioma="pt"):
    """Corrige automaticamente `presidente eleito` fora da janela de posse conforme regras do `config.json`."""
    if not texto or not str(texto).strip():
        return texto
    try:
        data_iso = _extrair_data_iso_edicao_md(texto, data_edicao=data_edicao)
        regras = _iter_regras_mandato_ativas(data_iso)
        if not regras:
            return texto
        linhas_out = []
        corrigidos = 0
        for ln in str(texto).splitlines():
            s_ln = ln.strip()
            if not s_ln or s_ln.startswith("> **Mem"):
                linhas_out.append(ln)
                continue
            atual = ln
            for reg in regras:
                novo_ln = _aplicar_substituicao_cargo_vigente_linha(atual, reg, apenas_detectar=False)
                if novo_ln != atual:
                    corrigidos += 1
                    atual = novo_ln
            linhas_out.append(atual)
        if not corrigidos:
            return texto
        logger.info(
            f"Sanitização: corrigido(s) {corrigidos} trecho(s) de cargo 'presidente eleito' fora de transição "
            f"(data={data_iso})."
        )
        return "\n".join(linhas_out)
    except Exception as exc:
        logger.debug(f"[Consolidação] Correção de cargo vigente ignorada (fail-open: {exc}).")
        return texto


def limitar_itens_giro_markdown(texto, programa="", max_giro_items=None):
    """Padroniza bullets de Giro em `- ` e aplica teto configurável (`max_giro_items`) na seção de Giro (fail-open)."""
    if not texto or not texto.strip():
        return texto, 0
    try:
        teto = (
            max(0, int(max_giro_items))
            if max_giro_items is not None
            else config.obter_config_triagem(programa)["max_giro_items"]
        )
        norm_txt, _ = normalizar_e_deduplicar_giro(texto)
        secoes = _dividir_h2(norm_txt)
        removidos = 0
        novas_secoes = []
        for s in secoes:
            tit = s.get("titulo") or ""
            if not tit or not _RE_SECAO_GIRO_MANCHETES.match(tit):
                novas_secoes.append(s)
                continue
            bullets_vistos = 0
            linhas_limpas = []
            for ln in s["linhas"]:
                if re.match(r"^\s*-\s+", ln):
                    if bullets_vistos >= teto:
                        removidos += 1
                        continue
                    bullets_vistos += 1
                linhas_limpas.append(ln)
            novas_secoes.append({"titulo": tit, "linhas": linhas_limpas})
        if not removidos:
            return norm_txt, 0
        reconstruido = "\n\n".join(
            re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
            for s in novas_secoes
            if any(l.strip() for l in s["linhas"])
        )
        return re.sub(r"\n{3,}", "\n\n", reconstruido).strip(), removidos
    except Exception:
        return texto, 0
