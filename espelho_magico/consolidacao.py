"""Pós-processamento de Markdown: datas, sanitização, deduplicação e consolidação de pautas."""
import datetime
import email.utils
import re
from difflib import SequenceMatcher
from pathlib import Path

from .validacao import _numeros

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
_RE_TICKER_B3_PAREN = re.compile(r"[ \t]*\(\s*[A-Z]{4}(?:3|4|5|6|11|34)\s*\)")
_TICKERS_B3 = {
    "MGLU3": "Magazine Luiza",
    "YDUQ3": "Yduqs",
    "MBRF3": "Marfrig BRF",
    "NTCO3": "Natura",
    "NATU3": "Natura",
    "PETR4": "Petrobras",
    "PETR3": "Petrobras",
    "VALE3": "Vale",
    "ITUB4": "Itaú",
    "BBDC4": "Bradesco",
    "BBAS3": "Banco do Brasil",
    "WEGE3": "WEG",
    "ABEV3": "Ambev",
    "AURE3": "Auren",
    "KEPL3": "Kepler Weber",
    "RENT3": "Localiza",
    "LREN3": "Lojas Renner",
    "RADL3": "Raia Drogasil",
    "SUZB3": "Suzano",
    "GGBR4": "Gerdau",
    "EMBR3": "Embraer",
    "ELET3": "Eletrobras",
    "SBSP3": "Sabesp",
    "BPAC11": "BTG Pactual",
    "B3SA3": "B3",
    "HAPV3": "Hapvida",
    "RDOR3": "Rede D'Or",
    "COGN3": "Cogna",
    "BHIA3": "Casas Bahia",
    "CVCB3": "CVC",
    "AZUL4": "Azul",
    "GOLL4": "Gol",
    "AMER3": "Americanas",
    "PRIO3": "PRIO",
    "CSNA3": "CSN",
    "EQTL3": "Equatorial",
    "EGIE3": "Engie",
    "CMIG4": "Cemig",
    "CPLE6": "Copel",
    "CPLE3": "Copel",
    "SANB11": "Santander",
    "BRAV3": "Brava Energia",
    "VIVA3": "Vivara",
    "CEAB3": "C&A",
    "AZZA3": "Azzas 2154",
    "ARZZ3": "Azzas 2154",
    "SOMA3": "Azzas 2154",
    "ITSA4": "Itaúsa",
    "BBDC3": "Bradesco",
    "ELET6": "Eletrobras",
    "VIVT3": "Vivo",
    "TIMS3": "TIM",
    "KLBN11": "Klabin",
    "JBSS3": "JBS",
    "BRFS3": "BRF",
    "MRFG3": "Marfrig",
    "BEEF3": "Minerva",
    "SLCE3": "SLC Agrícola",
    "RAIL3": "Rumo",
    "CCRO3": "CCR",
    "VBBR3": "Vibra Energia",
    "UGPA3": "Ultrapar",
    "CSAN3": "Cosan",
    "RAIZ4": "Raízen",
    "ASAI3": "Assaí",
    "CRFB3": "Carrefour Brasil",
    "PCAR3": "Pão de Açúcar",
    "PETZ3": "Petz",
    "LWSA3": "Locaweb",
    "TOTS3": "Totvs",
    "POSI3": "Positivo",
    "INTB3": "Intelbras",
    "PSSA3": "Porto Seguro",
    "BBSE3": "BB Seguridade",
    "CXSE3": "Caixa Seguridade",
    "IRBR3": "IRB Brasil",
    "FLRY3": "Fleury",
    "HYPE3": "Hypera",
    "ENEV3": "Eneva",
    "CPFE3": "CPFL Energia",
    "TAEE11": "Taesa",
    "ISAE4": "ISA Energia Brasil",
    "ALOS3": "Allos",
    "MULT3": "Multiplan",
    "IGTI11": "Iguatemi",
    "MRVE3": "MRV",
    "CYRE3": "Cyrela",
    "EZTC3": "EZTEC",
    "USIM5": "Usiminas",
    "GOAU4": "Metalúrgica Gerdau",
    "BRAP4": "Bradespar",
    "CMIN3": "CSN Mineração",
    "SMTO3": "São Martinho",
    "DXCO3": "Dexco",
    "ALPA4": "Alpargatas",
    "GRND3": "Grendene",
    "VULC3": "Vulcabras",
}
_RE_TICKER_B3_SOLTO = re.compile(r"\b(" + "|".join(_TICKERS_B3) + r")\b")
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
_RE_CONECTOR_ORFAO_SECAO = re.compile(r"(^#{2,3}\s+[^\n]+\n+)Pelo\s+contr[aá]rio,\s+([^\s])", re.M)
_RE_TEXTO_MOSTRA = re.compile(r"\b(O|o)\s+texto\s+mostra\s+como\b")
_RE_CITACAO_VEICULO_FIM = re.compile(
    r"[ \t]*\(\s*(?:"
    r"The\s+Guardian|Exame|NeoFeed|Bloomberg(?:\s+L[ií]nea)?|Reuters|InfoMoney|"
    r"Valor(?:\s+Econ[ôo]mico)?|Estad[aã]o|Folha(?:\s+de\s+S\.?\s*Paulo)?|G1|O\s+Globo|UOL|"
    r"CNN(?:\s+Brasil)?|BBC|NYT|(?:The\s+)?New\s+York\s+Times|WSJ|(?:The\s+)?Wall\s+Street\s+Journal|"
    r"Financial\s+Times|FT|CNBC|TechCrunch|The\s+Verge|The\s+Information|The\s+Canadian\s+Press|"
    r"Axios|Wired|Forbes|TechRadar|Sherwood\s+Media|Pipeline|Brazil\s+Journal|Seu\s+Dinheiro|"
    r"Money\s+Times|InvestNews|Metr[óo]poles|Poder360|Associated\s+Press|AP|AFP"
    r")\s*\)[ \t]*(?=$|\r?\n)",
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
    "curiosidade", "game do", "trivia", "drop the pin", "around the web",
    "confira a lista", "panorama", "lançamentos", "lancamentos",
    "principais lançamentos", "principais lancamentos", "estreias de", "estreias do",
    "tudo o que chega",
)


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


def _eh_secao_especial_nao_fundir(titulo):
    tit = (titulo or "").strip().lower()
    if not tit:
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


def _entidades_franquia_titulo(titulo):
    """Captura prefixos/franquias com numeral (ex.: 'vingadores 5', 'homem-aranha', 'harry potter')."""
    t = (titulo or "").lower()
    achados = set()
    for m in re.finditer(r"\b([a-záéíóúâêôãõç]{5,}\s+\d{1,2})\b", t):
        achados.add(m.group(1))
    m_pref = re.match(r"^\s*([^:–—\-]{4,35}):", t)
    if m_pref:
        pref = _norm_titulo_chave(m_pref.group(1))
        palavras = [p for p in pref.split() if len(p) >= 4 and p not in _STOPWORDS_TOPICO]
        if palavras:
            achados.add(" ".join(palavras[:3]))
    return achados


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


def consolidar_secoes_mesmo_assunto_detalhado(texto, titulos_protegidos=None):
    """Concatena seções `##` do mesmo assunto sob `###` e absorve bullets redundantes sem perder números.

    `titulos_protegidos`: conjunto opcional de títulos (normalizados ou crus) recém-promovidos pela
    Revisão Estrutural que NÃO devem ser re-aninhados automaticamente.

    Retorna `(texto_consolidado, {"secoes_concatenadas": [...], "bullets_absorvidos": [...]})`.
    """
    info = {"secoes_concatenadas": [], "bullets_absorvidos": []}
    if not texto or not texto.strip():
        return texto, info

    protegidos = {_norm_titulo_chave(t) for t in (titulos_protegidos or []) if t}
    nums_antes = set(_numeros(texto))
    secoes, absorvidos = _absorver_bullets_redundantes(_dividir_h2(texto))
    info["bullets_absorvidos"] = absorvidos

    consolidadas = []
    meta_norm = []
    for s in secoes:
        tit = s["titulo"]
        if _eh_secao_especial_nao_fundir(tit) or (tit and _norm_titulo_chave(tit) in protegidos):
            consolidadas.append(s)
            meta_norm.append(None)
            continue

        t_nov = _palavras_topico(tit)
        pares_nov = _pares_proprios_adjacentes(tit)
        franq_nov = _entidades_franquia_titulo(tit)
        miolo_nov, rabo_nov = _separar_rabo(s["linhas"][1:])
        corpo_nov_txt = "\n".join(miolo_nov).strip()
        c_nov = _palavras_topico(corpo_nov_txt)

        idx_alvo = None
        melhor_score = None
        if corpo_nov_txt:
            for k, meta in enumerate(meta_norm):
                if meta is None:
                    continue
                t_ant, c_ant, pares_ant, franq_ant, tit_ant = meta
                comum_tit = t_ant & t_nov
                comum_franq = franq_ant & franq_nov
                if not comum_tit and not comum_franq:
                    continue
                comum_total = (t_ant | c_ant) & (t_nov | c_nov)
                comum_corpo = c_ant & c_nov
                ratio_corpo = len(comum_corpo) / max(1, min(len(c_ant), len(c_nov)))
                pares_comuns = pares_ant & pares_nov
                so_nome_pessoa = len(comum_tit) == 2 and frozenset(comum_tit) in pares_comuns
                excecao_evento = so_nome_pessoa and (
                    _eh_mesmo_evento_pessoa(tit_ant, tit, comum_tit, pares_comuns)
                    or _eh_mesma_franquia_serie(tit_ant, tit, comum_tit, pares_comuns)
                )
                match_forte_corpo = len(comum_corpo) >= 6 and ratio_corpo >= 0.45
                match_franquia = bool(comum_franq) and len(comum_total) >= 3
                if (
                    (not so_nome_pessoa and len(comum_tit) >= 2 and len(comum_total) >= 5)
                    or (excecao_evento and len(comum_tit) >= 2 and len(comum_total) >= 2)
                    or (len(comum_tit) >= 1 and match_forte_corpo)
                    or match_franquia
                ):
                    score = (len(comum_corpo), len(comum_total), k)
                    if melhor_score is None or score > melhor_score:
                        melhor_score = score
                        idx_alvo = k

        if idx_alvo is None:
            consolidadas.append(s)
            meta_norm.append((t_nov, c_nov, pares_nov, franq_nov, tit))
            continue

        alvo = consolidadas[idx_alvo]
        conteudo_alvo, rabo_alvo = _separar_rabo(alvo["linhas"])
        vistos_alvo = [
            (_norm_paragrafo(b), _tokens_paragrafo(_norm_paragrafo(b)))
            for b in re.split(r"\n{2,}", "\n".join(conteudo_alvo[1:]))
            if len(_norm_paragrafo(b)) >= 55
        ]
        bullets_alvo_norm = {
            _norm_paragrafo(re.sub(r"^\s*[-*•]\s+", "", l))
            for l in conteudo_alvo[1:]
            if re.match(r"^\s*[-*•]\s+", l)
        }
        blocos_novos = []
        for b in re.split(r"\n{2,}", corpo_nov_txt):
            b_str = b.strip()
            if not b_str:
                continue
            linhas_b = b_str.splitlines()
            if all(re.match(r"^\s*[-*•]\s+", l) for l in linhas_b if l.strip()):
                filtradas_b = [
                    l for l in linhas_b
                    if not l.strip()
                    or _norm_paragrafo(re.sub(r"^\s*[-*•]\s+", "", l)) not in bullets_alvo_norm
                ]
                if not any(l.strip() for l in filtradas_b):
                    continue
                b_str = "\n".join(filtradas_b).strip()
            eh_prosa = not b_str.startswith("#") and not re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", b_str) and b_str != "---"
            nb = _norm_paragrafo(b_str)
            if eh_prosa and len(nb) >= 55 and _paragrafo_ja_visto(nb, _tokens_paragrafo(nb), vistos_alvo):
                continue
            blocos_novos.append(b_str)

        if blocos_novos:
            extra_linhas = [f"### {tit}", ""] + "\n\n".join(blocos_novos).split("\n")
            alvo["linhas"] = conteudo_alvo + [""] + extra_linhas + (rabo_nov or rabo_alvo)
        elif rabo_nov and not rabo_alvo:
            alvo["linhas"] = conteudo_alvo + rabo_nov
        info["secoes_concatenadas"].append(f"{tit} → {alvo['titulo']}")

    reconstruido = "\n\n".join(
        re.sub(r"\n{3,}", "\n\n", "\n".join(s["linhas"]).strip())
        for s in consolidadas
        if any(l.strip() for l in s["linhas"])
    )
    reconstruido = re.sub(r"\n{3,}", "\n\n", reconstruido).strip()

    if nums_antes - set(_numeros(reconstruido)):
        return texto, {"secoes_concatenadas": [], "bullets_absorvidos": []}
    return reconstruido, info


def consolidar_secoes_mesmo_assunto(texto, titulos_protegidos=None):
    """Versão simplificada de `consolidar_secoes_mesmo_assunto_detalhado`: retorna apenas o Markdown."""
    novo, _ = consolidar_secoes_mesmo_assunto_detalhado(texto, titulos_protegidos=titulos_protegidos)
    return novo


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


def deduplicar_fechamento_mercado(texto):
    """Mescla bullets repetidos dentro de `Fechamento de Mercado`, preservando contexto analítico sem duplicar/conflitar fechamentos."""
    if not texto or not texto.strip() or not _RE_FECHAMENTO_MERCADO.search(texto):
        return texto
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

    bloco = linhas[idx_fech:idx_fim]
    vistos_ativo = {}
    vistos_empresa = {}
    novo_bloco = []
    for l in bloco:
        m_b = re.match(r"^\s*[-*•]\s+\*{0,2}([^:*\n]{2,35}):\*{0,2}\s*(.+)$", l)
        if m_b:
            rot_low = m_b.group(1).strip().lower()
            corpo_b = m_b.group(2).strip()
            ativo = next((a for a in _ATIVOS_PRIMARIOS_MERCADO if rot_low == a or rot_low.startswith(a + " ")), None)
            if ativo:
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
                    continue
                vistos_ativo[ativo] = len(novo_bloco)
            else:
                pos_emp = vistos_empresa.get(rot_low)
                if pos_emp is not None:
                    nums_ant = set(_numeros(novo_bloco[pos_emp]))
                    nums_nov = set(_numeros(l))
                    if not (nums_nov - nums_ant) and len(corpo_b) <= 60:
                        continue
                else:
                    vistos_empresa[rot_low] = len(novo_bloco)
        novo_bloco.append(l)

    saida = linhas[:idx_fech] + novo_bloco + linhas[idx_fim:]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip()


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


def normalizar_tts(texto, idioma="pt"):
    """Normaliza tickers, siglas opacas, moedas em mercados EN e vazamentos de marca para locução limpa."""
    if not texto:
        return texto
    # Remove créditos isolados de veículos/portais entre parênteses no fim de parágrafo: '(The Guardian)', '(Exame)', '(NeoFeed)'
    texto = _RE_CITACAO_VEICULO_FIM.sub("", texto)
    # Remove descrições de imagem puramente decorativas ('Fotografia ...') ou que citam portais gráficos ('Sherwood Media')
    texto = _RE_DESC_IMG_DECORATIVA_OU_PORTAL.sub("", texto)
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

    # Remove tickers B3 entre parênteses logo após o nome da empresa: 'Magazine Luiza (MGLU3)' -> 'Magazine Luiza'
    texto = _RE_TICKER_B3_PAREN.sub("", texto)
    # Substitui tickers B3 soltos pelo nome falável da companhia
    texto = _RE_TICKER_B3_SOLTO.sub(lambda m: _TICKERS_B3.get(m.group(1), m.group(1)), texto)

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
    """Inclui nome do programa, número da edição e dia da semana no cabeçalho H1 do topo para o NotebookLM."""
    if not texto or not nome_final:
        return texto
    identificador = Path(nome_final).stem.strip()
    if not identificador:
        return texto
    texto_limpo = texto.strip()
    m = re.match(r"^#\s+([^\n]+)(.*)$", texto_limpo, flags=re.S)
    if m:
        h1_atual = m.group(1).strip()
        resto = m.group(2)
        re_dia = _RE_DIA_SEMANA_EN if idioma == "en" else _RE_DIA_SEMANA_PT
        dt = extrair_data_de_texto(h1_atual)
        if h1_atual.lower().startswith(identificador.lower()):
            if dt and not re_dia.search(h1_atual):
                data_fmt = formatar_data_com_dia_semana(dt, idioma=idioma)
                return f"# {identificador} — {data_fmt}{resto}"
            return texto_limpo
        if dt and not re_dia.search(h1_atual):
            h1_atual = formatar_data_com_dia_semana(dt, idioma=idioma)
        return f"# {identificador} — {h1_atual}{resto}"
    return f"# {identificador}\n\n{texto_limpo}"


def sanitizar_markdown_final(texto, consolidar=True, idioma="pt"):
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
    texto = _RE_MARCA_PLUS.sub(r"\1 Plus", texto)
    texto = _RE_NAO_PEGADINHA_RISOS.sub("", texto)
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
    limpo = normalizar_tts(limpo, idioma=idioma)
    limpo = converter_dialogos_roteiro_em_prosa(limpo, idioma=idioma)
    limpo = remover_stubs_orfaos(limpo)
    limpo = colapsar_dupla_introducao(limpo)
    limpo = deduplicar_secoes(limpo, consolidar=consolidar)
    limpo = realocar_em_alta_em_baixa(limpo)
    limpo = deduplicar_fechamento_mercado(limpo)
    limpo = remover_secoes_vazias(limpo)
    return re.sub(r"\n{3,}", "\n\n", limpo).strip()


def eh_extracao_vazia_ou_invalida(texto):
    """Detecta quando o e-mail era puramente promocional/administrativo e não gerou pauta real."""
    if not texto:
        return True
    limpo = texto.strip()
    if "[SEM_CONTEUDO_EDITORIAL]" in limpo:
        return True
    sem_h1 = re.sub(r"^#\s+.*$", "", limpo, flags=re.M).strip()
    return len(sem_h1) < MINIMO_CARACTERES_EDICAO
