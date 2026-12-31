"""Dupla verificação pós-extração.

Depois que a IA devolve o Markdown, este módulo confere se as regras do prompt de extração
(`espelho_magico/prompts/`) foram cumpridas e se o arquivo está no formato que os prompts
modulares de podcast (`prompts/`) esperam. O que for seguro é corrigido automaticamente; o resto
vira aviso no relatório exibido no terminal e gravado no log.

Regras verificadas:
  1. Cabeçalho `#` com data na linha 1 e H1 único
  2. Notícias extraídas (seções `##`)
  3. Integridade: números da fonte preservados + proporção de tamanho
  4. Sem tabelas cruas (converte para tópicos narrativos de áudio)
  5. Sem links/imagens crus (o ouvinte não clica em nada)
  6. Sem ruído residual (publicidade, paywall, sumários)
  7. Idioma consistente (code-switching em PT / títulos em PT num documento EN)
  8. Voz dos Ouvintes unificada e adaptada ("leitores" → "ouvintes")
  9. Remoção de enquetes residuais e quadros puramente visuais
 10. Bloco final na ordem: notícias → Voz dos Ouvintes (opcional)
"""
import json
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from rich import box
from rich.markup import escape
from rich.table import Table

from . import config
from .log import logger

OK, CORRIGIDO, AVISO, FALHA = "ok", "corrigido", "aviso", "falha"
ICONES = {OK: "✔", CORRIGIDO: "🔧", AVISO: "⚠", FALHA: "✖"}
CORES = {OK: "green", CORRIGIDO: "cyan", AVISO: "yellow", FALHA: "red"}

TITULO_VOZ = {"pt": "Voz dos Ouvintes", "en": "Listener Feedback"}

_RE_H2 = re.compile(r"^##\s+(.+?)\s*$")
_RE_CABECALHO_SEC = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_ENQUETE_NOME = (
    r"(?:enquete(?:\s+(?:d[oe]\s+dia|de\s+hoje))?|daily\s+poll|poll(?:\s+of\s+the\s+day)?|today'?s\s+poll|the\s+poll)"
)
_RE_ENQUETE = re.compile(
    rf"^{_ENQUETE_NOME}(?:\s*[/|—–\-]\s*{_ENQUETE_NOME})*\s*$",
    re.I,
)
_RE_VOZ = re.compile(
    r"^(voz\s+d[oe]s?\s+(leitor|leitores|ouvinte|ouvintes)|opini[aã]o\s+d[oe]s?\s+(leitor|leitores|ouvinte|ouvintes)|"
    r"coment[aá]rios\s+d[oe]s?\s+(leitores|ouvintes)|feedback\s+d[oe]s?\s+(leitores|ouvintes)|resultado(?:s)?\s+da\s+enquete.*|"
    r"listener\s+feedback|reader\s+(feedback|comments)|poll\s+results.*|"
    r"pesquisa\s+de\s+imparcialidade|avalia[cç][aã]o\s+da\s+edi[cç][aã]o|term[ôo]metro\s+da\s+edi[cç][aã]o)$",
    re.I,
)
_RE_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\S")
_RE_BULLET_CAPTURA = re.compile(r"^([ \t]*)(?:[-*•]|\d+[.)])\s+(.+?)\s*$")
_RE_LINHA_TABELA = re.compile(r"^\s*\|.*\|\s*$")
_RE_SEPARADOR_TABELA = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_RE_IMAGEM_MD = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_RE_LINK_MD = re.compile(r"(?<!!)\[([^\]]+)\]\((?:https?://|www\.)[^)]*\)")
_RE_URL_CRUA = re.compile(r"\s*\(?\b(?:https?://|www\.)\S+?\)?(?=[\s,;]|$)")
_RE_URL_TEXTO = re.compile(r"https?://\S+|www\.\S+|\]\([^)]*\)")
_RE_NUMERO = re.compile(r"\d+(?:[.,]\d+|[\u00a0\u202f]\d{3})*")
_RE_META_BLOCO = re.compile(r"<metadados>.*?</metadados>", re.S | re.I)
_RE_TAGS_DOC = re.compile(r"</?(?:documento_entrada|metadados)>", re.I)
_RE_IMG_DESC = re.compile(
    r"[ \t]*\[\s*(?:"
    r"descri[cç][aã]o\s+d[ae]\s+(?:imagem|foto|ilustra[cç][aã]o|figura)|"
    r"image\s+description|photo\s+description|alt(?:\s+text)?|"
    r"imagem|image|foto|photo|ilustra[cç][aã]o|illustration|figura|figure|legenda(?:\s+da\s+imagem)?"
    r")\s*:\s*[^\]]*\][ \t]*",
    re.I,
)
_RE_PARENTESE_ANINHADO_GROUNDING = re.compile(r"\([A-ZÀ-Ý][^()\n]{1,45}\([A-ZÀ-Ý][^()\n]{1,40}\)[^()\n]{0,20}\)")
_RE_HIFEN_QUEBRADO_GROUNDING = re.compile(
    r"\b[A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,}\s+\((?:[^()\n]|\([^()\n]*\)){2,70}\)-[A-Za-zÀ-ÿ]{2,}\b",
    re.U,
)
_RE_BLOCO_MEMORIA_CENTRAL = re.compile(
    r"^>[ \t]*(?:\*\*(?:Mem[óo]ria Central do Caos|Central do Caos Memory):\*\*[^\n]*|\*(?:Contexto anterior|Previously on)\b[^\n]*)$",
    re.I | re.M,
)
_RE_GERADO_EM = re.compile(r"^\s*(?:Gerado|Generated)\s+(?:em|on|at)\b.*$", re.I | re.M)
_RE_TEMPO_LEITURA = re.compile(
    r"^\s*\d+(?:\s*[–-]\s*\d+)?\s*(?:min|minutos?|minutes?)(?:\s+de\s+leitura)?\s*$",
    re.I | re.M,
)
_RE_HORA = re.compile(r"(?:\bàs\s+\d{1,2}h(?:\d{2})?\b|\bàs\s+\d{1,2}:\d{2}\b|\b\d{1,2}:\d{2}(?::\d{2})?\b)", re.I)
_RE_DATA_NUM = re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b")
_RE_LEIA_TAMBEM = re.compile(
    r"^#{2,4}[ \t]*(?:Leia\s+também|Veja\s+também|Saiba\s+mais|Read\s+also|Related)\b[^\n]*"
    r"(?:\n(?:[ \t]*\n)?[ \t]*[-*•][ \t]+[^\n]+)*",
    re.I | re.M,
)
_RE_SECAO_RUIDO = re.compile(
    r"^(?:"
    r"Peak\s+Premium(?:\s*&\s*Advertising)?|"
    r"Advertise\s+with\b.*|"
    r"(?:[ÚU]ltima\s+chamada|Concorra\s+a|Sorteio)\b.*\biPhone\b.*|"
    r"Programa\s+de\s+indica[cç][aã]o.*|"
    r"Indique\s+(?:amigos|e\s+ganhe|o\s+the\s+news).*|"
    r"D[eê]nius\s+Games(?:\b.*)?|"
    r"Campanha\s+FOMO\s+Zero(?:\b.*)?|"
    r"Dropped\s+by\b.*|"
    r"Cupom\s+(?!fiscal\b)\S.*(?:desconto|off|oferta|assinar|black\s+friday|promo[cç][aã]o).*|"
    r"Como\s+(?:resgatar|usar|aproveitar)\s+(?:o\s+)?cupom\b.*|"
    r"(?:Assine|Garanta|Aproveite)\b.*\b(?:desconto|cupom|Black\s+Friday)\b.*"
    r")$",
    re.I,
)
_RE_SECAO_CLICKBAIT = re.compile(r"^(?:Extras?|Quick\s+Takes?)$", re.I)
_RE_SECAO_GIRO_TEASER = re.compile(
    r"^(?:Extras?|Quick\s+Takes?|Quick\s+Picks?|Tiros\s+R[áa]pidos|Drop\s+Like\s+It['’]?s\s+Hot|"
    r"Giro\s+de\s+Not[íi]cias?|Um\s+Giro\s+pelas\s+Not[íi]cias?|"
    r"Giro\s+R[áa]pido|Destaques\s+R[áa]pidos.*|Manchetes\s+do\s+Dia|Tour\s+de\s+Manchetes|Need\s+to\s+Know|Radar.*)$",
    re.I,
)
_RE_BULLET_TEASER_SEM_FATO = re.compile(
    r"^\s*[-*•]\s+(?:\*\*[^*\n]{2,60}:\*\*\s*)?"
    r"(?:[^\n]{8,160}\?\s*(?:[\"”'’]\s*)?(?:Entenda|Saiba|Veja|Confira|Descubra|Conhe[cç]a)\b[^\n]{0,140}|"
    r"(?:Entenda|Saiba|Veja|Confira|Descubra|Conhe[cç]a)\s+"
    r"(?:como|por\s+que|quais\s+s[aã]o|o\s+que|quando|as\s+novas|os\s+novos|tudo\s+sobre|"
    r"dois|duas|tr[eê]s|quatro|cinco|seis|sete|oito|nove|dez|\d+)\b[^\n]{0,160}|"
    r"(?:\d+\s+exemplos?\s+pr[aá]ticos?\b[^\n]{0,140}|"
    r"Uma?\s+an[aá]lise\s+sobre\s+por\s+que\b[^\n]{0,160}|"
    r"Tutorial\s+(?:mostra|demonstra|ensina)\s+como\b[^\n]{0,160}|"
    r"Entrevista\s+(?:de|com)\s+[^\n]{3,70}\s+(?:sobre|discutindo|falando\s+sobre)\b[^\n]{0,140}|"
    r"\d+\s+a[cç][õo]es\s+(?:sobem|caem|disparam|desabam)\s+mais\s+de\s+\d+%[^\n]{0,120}(?:enquanto\s+outras\s+\d+|veja|confira|lista)[^\n]{0,80}|"
    r"De\s+menor\s+aprendiz\s+a\s+empres[aá]rio\b[^\n]{0,160})|"
    r"(?:A|An|The)\s+(?:guide|list|ranking|roundup|review|analysis|deep\s+dive|breakdown)\s+(?:to|of|on|into)\b[^\n]{0,160}|"
    r"(?:The\s+)?(?:\d+\s+)?(?:best|top|worst)\s+[^\n]{3,90}\b"
    r"(?:of\s+the\s+year|according\s+to|that\s+won['’]t|for\s+frequent|to\s+(?:buy|gift|read|watch|try|visit))\b[^\n]{0,120}|"
    r"(?:\*{0,2}(?:Read|Watch|Listen|Shop):\*{0,2}\s+)"
    r"(?:An?\s+(?:analysis|guide|look|essay|review|breakdown)|How\s+to|Why\s+|Hundreds\s+of)\b[^\n]{0,160}|"
    r"(?:A|O)\s+maior\s+palavra\s+da\s+l[íi]ngua\b[^\n:\"]{0,100}\.|"
    r"(?:Dois|Duas|Tr[eê]s|Quatro|Cinco|Seis|Sete|Oito|Nove|Dez|\d+)\s+"
    r"(?:animais|coisas|motivos|fatos|curiosidades|lugares|segredos|h[aá]bitos|sinais|erros|filmes|s[eé]ries)\s+"
    r"(?:considerad[oa]s?|que\s+s[aã]o\s+alvo|que\s+voc[eê]|para\s+(?:ver|conhecer|assistir|saber))\b[^\n:]{0,140})\s*$",
    re.I,
)
_RE_CLICKBAIT_CHAMADA = (
    r"^\s*(?:[-*•>]\s*)?\*{0,2}(?:"
    r"PARA\s+(?:VER|CLICAR|LER|OUVIR|ASSISTIR|SABER|REFLETIR|ENTENDER)|"
    r"DESCUBRA|NESTE\s+DIA|SAIBA\s+MAIS|VEJA\s+AQUI|CONFIRA"
    r")\s*:\*{0,2}(?:\s+.*)?$"
)
_RE_CLICKBAIT_LINHA = re.compile(_RE_CLICKBAIT_CHAMADA)
_RE_CLICKBAIT_LINHA_CI = re.compile(_RE_CLICKBAIT_CHAMADA, re.I)
_RE_TITULO_PATROCINADOR = re.compile(
    r"^(#{2,3}\s+.+?)\s*(?:\(\s*(?:ARQ|Oferecimento|Patroc[ií]nio|Publieditorial|Sponsored|Ad)\s*\)|"
    r"[—\-–]\s*(?:Oferecimento|Patroc[ií]nio|Publieditorial)\b.*)$",
    re.I,
)
_RE_TITULO_PEAK_PICKS = re.compile(r"^(#{2,3}\s+)Peak\s+Picks\s*$", re.I)
_RE_RUIDO = re.compile(
    r"(?:\b(?:assine\s+(?:j[aá]|agora|a\s+pro)|assinatura\s+premium|"
    r"conte[uú]do\s+patrocinado|publieditorial|sponsored\s+content|"
    r"go\s+premium|upgrade\s+to\s+(?:pro|premium)|continue\s+lendo|keep\s+reading|"
    r"indique\s+(?:um\s+amigo|e\s+ganhe)|refer\s+a\s+friend|use\s+o\s+cupom|"
    r"Try\s+Peak\s+Premium|Advertise\s+with\s+The\s+Peak|Head\s+Office|"
    r"Taxas\s+e\s+ativos\s+no\s+ARQ|Investback\s+de\s+lan[cç]amento|"
    r"Destaque\s+editorial|"
    r"concorrer\s+a\s+(?:um|uma)\s+\*{0,2}iPhone\b|"
    r"(?:para\s+)?receber\s+o\s+\*{0,2}the\s+news\*{0,2}\b|"
    r"(?:registrando|batendo|bater)\s+(?:o\s+|seu\s+)\*{0,2}Streak\*{0,2}\b|"
    r"My\s+Minerva\s+Foods|Kit\s+Anti\s+FOMO\s+Club)\b|"
    r"👉\s*(?:Veja|Confira|Acesse|Clique)\s+aqui\b|"
    r"O\s+que\s+(?:voc[eê]\s+)?achou\s+d[ae]\s+edi[cç][aã]o\s+de\s+hoje\??|"
    r"Dropped\s+by\b|"
    r"^#{2,3}\s+(?:Peak\s+Picks|D[eê]nius\s+Games|Campanha\s+FOMO\s+Zero)\b|"
    r"^\s*(?:[-*•]\s*)?\*{0,2}(?:oferecimento|apresentado\s+por|sponsored\s+by|together\s+with|"
    r"presented\s+by|na\s+edi[cç][aã]o\s+de\s+hoje|in\s+today'?s\s+(?:edition|issue))\*{0,2}\s*:)",
    re.I | re.M,
)
_RE_RUIDO_LINHA = re.compile(
    r"^\s*(?:[-*•>]\s*)?(?:\*{0,2}(?:"
    r"(?:oferecimento|apresentado\s+por|sponsored\s+by|together\s+with|"
    r"presented\s+by|na\s+edi[cç][aã]o\s+de\s+hoje|in\s+today'?s\s+(?:edition|issue)|"
    r"Try\s+Peak\s+Premium|Advertise\s+with(?:\s+The\s+Peak)?|Head\s+Office|"
    r"Taxas\s+e\s+ativos\s+n[oa]\s+ARQ|Investback\s+de\s+lan[cç]amento|Cashback\s+de\s+lan[cç]amento|"
    r"Destaque\s+editorial)\b[^:\n]*:?\*{0,2}|"
    r"(?:assine\s+(?:j[aá]|agora|a\s+pro)|assinatura\s+premium|conte[uú]do\s+patrocinado|"
    r"publieditorial|sponsored\s+content|go\s+premium|upgrade\s+to\s+(?:pro|premium)|"
    r"continue\s+lendo|keep\s+reading|indique\s+(?:um\s+amigo|e\s+ganhe)|"
    r"refer\s+a\s+friend|use\s+o\s+cupom)\b|"
    r"Next\s+week,\s+a\s+(?:meditation|look|deep\s+dive|tour|preview)\s+on\b|"
    r"O\s+que\s+(?:voc[eê]\s+)?achou\s+d[ae]\s+edi[cç][aã]o\s+de\s+hoje\??\s*\*{0,2}$|"
    r"(?:🥇|🥈|🥉)\s*(?:Gostei|Bem\s+mais\s+ou\s+menos|Mais\s+ou\s+menos|N[aã]o\s+gostei)\b[^.\n]*$|"
    r"🤩\s*Baita\b[^.\n]*$|"
    r"(?:EDI[ÇC][ÃA]O\s*#\d+\b|Essa\s+news\s+foi\s+encaminhada|Conhe[çc]a\s+as\s+outras\s+news|"
    r"Elevando\s+o\s+QI\s+da\s+internet|Dropped\s+pelos\s+humanos|Se\s+amarra\s+em\s+Youtube|"
    r"Rod\.\s+[^,\n]+,\s*\d+\b|"
    r"🔋?\s*Veja\s+mais\s+nesta\s+entrevista\s+d[eo]\s+\*{0,2}the\s+news\*{0,2}\b[^\n]*|"
    r"A\s+seguir,\s+o\s+\*{0,2}Tecnoblog\*{0,2}\s+(?:te\s+)?mostra\b[^\n]*|"
    r"(?:Resposta|Answer)\s*:\*{0,2}\s*(?:A\s+resposta\s+oficial\s+n[aã]o\s+consta|The\s+official\s+answer\s+is\s+not\s+included)\b[^\n]*)|"
    r"Quer\s+fazer\s+sua\s+marca\b.*\bAnuncie\b)|"
    r".*?(?:\b\d{5}-\d{3}\b(?:,\s*(?:Brazil|Brasil))?\s*$|"
    r"\b\d{1,5}\s+[A-ZÀ-ÿ][^\n]{2,60}\b(?:Ave|St|Street|Blvd|Rd|Road)\b[^\n]*\b(?:United\s+States|USA|Canada)\b\s*$|"
    r"concorrer\s+a\s+(?:um|uma)\s+\*{0,2}iPhone\b|"
    r"indicando\b.*?\b(?:para\s+receber\s+o\s+\*{0,2}the\s+news\*{0,2}|\*{0,2}Streak\*{0,2})|"
    r"(?:registrando|batendo|bater)\s+(?:o\s+|seu\s+)\*{0,2}Streak\*{0,2}\b|"
    r"\bhub\s+gratuito\b.*?(?:te\s+mostra|confira|veja\s+aqui)|"
    r"apenas\s+nas\s+pr[oó]ximas\s+\*{0,2}\d+\s*horas\*{0,2},?\s+o\s+\*{0,2}ARQ\*{0,2}\s+devolve\b))",
    re.I,
)
_RE_RUIDO_INLINE = re.compile(
    r"(?:\s*(?:[—\-–|]\s*|\(\s*)?(?:\b(?:continue\s+lendo|keep\s+reading|assine\s+(?:j[aá]|agora|a\s+pro)|"
    r"upgrade\s+to\s+(?:pro|premium)|go\s+premium|conte[uú]do\s+patrocinado|sponsored\s+content)\b|"
    r"Next\s+week,\s+a\s+(?:meditation|look|deep\s+dive|tour|preview)\s+on\b|"
    r"👉\s*(?:Veja|Confira|Acesse|Clique)\s+aqui\b)[^.!?\n]*[.!?\)]?|"
    r"\bNesta\s+mat[eé]ria,\s+a\s+\*{0,2}My\s+Minerva\s+Foods\*{0,2}\s+explicou\s+que\s+|"
    r",?\s*e\s+pela\s+primeira\s+vez\s+a\s+equipe\s+d[eo]\s+\*{0,2}O\s+V[ií]cio\*{0,2}\s+faz\s+parte\s+do\s+j[uú]ri\b|"
    r"\s*Desta\s+vez,\s+o\s+(?:portal|site)\s+\*{0,2}O\s+V[ií]cio\*{0,2}\s+fez\s+parte\s+da\s+escolha[^.!?\n]*[.!?]|"
    r"\s*Confira\s+a\s+lista\s+revelada\s+em\s+live\s*:?|"
    r"\s*Veja\s+a\s+carta\s+na\s+[ií]ntegra\s+aqui\.?|"
    r"\s*Por\s+favor,\s+liste\s+o\s+nome\s+espec[ií]fico\s+do\s+ator\s+ou\s+personagem,?\s+e\s+o\s+jogo\.?)",
    re.I,
)
_MESES_PT = (
    "", "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)
_MESES_EN = (
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_DEZENAS_EXT = {
    "vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50,
    "sessenta": 60, "setenta": 70, "oitenta": 80, "noventa": 90,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_UNIDADES_EXT = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "três": 3, "quatro": 4, "cinco": 5,
    "seis": 6, "sete": 7, "oito": 8, "nove": 9,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9,
}
_CARDINAIS_EXT = {
    **_DEZENAS_EXT,
    "dez": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14, "catorze": 14,
    "quinze": 15, "dezesseis": 16, "dezessete": 17, "dezoito": 18, "dezenove": 19, "cem": 100,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "hundred": 100,
}
_RE_CODE_SWITCH = re.compile(
    r"\b(?:é|são|foi|foram|tendo|sendo|está|estão|ser|será|versões|versão|muito|mais)\s+"
    r"([a-z]{3,}(?:ed|ing))\b"
)
_ESTRANGEIRISMOS_PT = {
    "briefing", "bullying", "camping", "coaching", "coworking", "crowdfunding",
    "doping", "dumping", "gaming", "holding", "hosting", "leasing", "marketing",
    "networking", "parking", "phishing", "ranking", "rating", "roaming",
    "shopping", "streaming", "training",
}
_RE_TITULO_PT_EM_EN = re.compile(
    r"^#{2,3}\s+(Enquete|Fechamento|Voz dos|Notícias|Giro|Agenda do|Resultados|Opinião)", re.I | re.M
)
_RE_PALAVRAS_PT = re.compile(r"\b(não|você|também|então|porque|está|estão|são)\b", re.I)

_ROTULOS_COLUNA_PT = {"ytd": "no ano", "1 dia": "no dia", "dia": "no dia", "variação": "variação"}


# --- Relatório ---------------------------------------------------------------

def _amostra(itens, limite=3, aspas=True):
    """Formata uma lista curta de exemplos únicos para o usuário ler o que foi encontrado/corrigido."""
    vistos = []
    for item in itens:
        t = str(item).strip()
        if t and t not in vistos:
            vistos.append(t)
    if not vistos:
        return ""
    exibidos = [f"'{x}'" if aspas else x for x in vistos[:limite]]
    sufixo = f" (+{len(vistos) - limite})" if len(vistos) > limite else ""
    return ", ".join(exibidos) + sufixo


def _emitir(notificar, evento, regra, **dados):
    if notificar:
        notificar(evento, regra, **dados)


@dataclass
class Checagem:
    regra: str
    status: str
    detalhe: str = ""
    encontrado: str = ""
    corrigido: str = ""


@dataclass
class RelatorioValidacao:
    checagens: list = field(default_factory=list)
    titulos_promovidos_revisao: list = field(default_factory=list)

    def add(self, regra, status, detalhe="", encontrado="", corrigido=""):
        if not detalhe:
            if encontrado and corrigido:
                detalhe = f"Encontrado: {encontrado} → Corrigido: {corrigido}"
            elif encontrado:
                detalhe = f"Encontrado: {encontrado}"
        self.checagens.append(Checagem(regra, status, detalhe, encontrado, corrigido))

    def contagem(self):
        cont = {OK: 0, CORRIGIDO: 0, AVISO: 0, FALHA: 0}
        for c in self.checagens:
            cont[c.status] = cont.get(c.status, 0) + 1
        return cont

    @property
    def resumo(self):
        cont = self.contagem()
        partes = [f"{cont[OK]} ✔"]
        if cont[CORRIGIDO]:
            partes.append(f"{cont[CORRIGIDO]} 🔧")
        if cont[AVISO]:
            partes.append(f"{cont[AVISO]} ⚠")
        if cont[FALHA]:
            partes.append(f"{cont[FALHA]} ✖")
        return " · ".join(partes)

    @property
    def tem_aviso(self):
        return any(c.status in (AVISO, FALHA) for c in self.checagens)

    def como_texto(self):
        return "\n".join(f"  {ICONES[c.status]} {c.regra}: {c.detalhe}" for c in self.checagens)


def renderizar_relatorio(relatorio, titulo):
    """Tabela Rich com o resultado de cada regra (exibida no terminal ao fim de cada programa)."""
    tabela = Table(
        title=f"🔎 Dupla verificação · {escape(titulo)}",
        title_style="bold magenta",
        title_justify="left",
        box=box.ROUNDED,
        show_header=True,
        header_style="bold",
        expand=False,
    )
    tabela.add_column("", width=2, justify="center")
    tabela.add_column("Regra", style="bold", no_wrap=True)
    tabela.add_column("Resultado")
    for c in relatorio.checagens:
        cor = CORES[c.status]
        if c.encontrado and c.corrigido:
            celula = (
                f"[yellow]Encontrado:[/yellow] {escape(c.encontrado)}\n"
                f"[cyan]Corrigido:[/cyan] {escape(c.corrigido)}"
            )
        elif c.encontrado and c.status in (AVISO, FALHA):
            etiqueta_cor = "red" if c.status == FALHA else "yellow"
            celula = f"[{etiqueta_cor}]Encontrado:[/{etiqueta_cor}] {escape(c.encontrado)}"
        else:
            celula = f"[{cor}]{escape(c.detalhe)}[/{cor}]"
        tabela.add_row(f"[{cor}]{ICONES[c.status]}[/{cor}]", escape(c.regra), celula)
    tabela.caption = f"Resumo: {relatorio.resumo}  (✔ ok · 🔧 corrigido automaticamente · ⚠ revisar)"
    tabela.caption_justify = "left"
    return tabela


# --- Seções ------------------------------------------------------------------

def dividir_secoes(md):
    """Separa o preâmbulo (H1 + texto antes do 1º ##) das seções `##` (cada uma com seus ###)."""
    preambulo, secoes, atual = [], [], None
    for linha in md.split("\n"):
        m = _RE_H2.match(linha)
        if m:
            atual = {"titulo": m.group(1).strip(), "linhas": [linha]}
            secoes.append(atual)
        elif atual is None:
            preambulo.append(linha)
        else:
            atual["linhas"].append(linha)
    return preambulo, secoes


def juntar_secoes(preambulo, secoes):
    partes = ["\n".join(preambulo).strip()] + ["\n".join(s["linhas"]).strip() for s in secoes]
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(p for p in partes if p)).strip()


def _sem_rabo(linhas):
    fim = len(linhas)
    while fim > 1 and linhas[fim - 1].strip() in ("", "---"):
        fim -= 1
    return linhas[:fim]


def _eh_voz(secao):
    return bool(_RE_VOZ.match(secao["titulo"]))


def _eh_enquete(secao):
    return bool(_RE_ENQUETE.match(secao["titulo"])) and not _eh_voz(secao)


def _eh_secao_noticia(secao):
    return not _eh_voz(secao) and not _eh_enquete(secao)


def contar_noticias(md):
    """Quantidade de seções `##` de conteúdo (exclui Voz dos Ouvintes e Enquete)."""
    return sum(1 for s in dividir_secoes(md or "")[1] if _eh_secao_noticia(s))


# --- Correções seguras ---------------------------------------------------------

def _celulas(linha):
    return [c.strip() for c in linha.strip().strip("|").split("|")]


def _converter_tabelas_detalhado(md, idioma="pt"):
    """Troca tabelas Markdown por tópicos narrativos e devolve detalhes do que foi convertido."""
    linhas = md.split("\n")
    saida, i, convertidas, linhas_convertidas, rotulos = [], 0, 0, 0, []
    while i < len(linhas):
        if (
            _RE_LINHA_TABELA.match(linhas[i])
            and i + 1 < len(linhas)
            and _RE_SEPARADOR_TABELA.match(linhas[i + 1])
        ):
            cabecalho = _celulas(linhas[i])
            j, itens = i + 2, []
            while j < len(linhas) and _RE_LINHA_TABELA.match(linhas[j]):
                celulas = _celulas(linhas[j])
                if any(celulas):
                    rotulo = celulas[0]
                    rotulo_limpo = rotulo.strip("*_ ").strip()
                    if rotulo_limpo:
                        rotulos.append(rotulo_limpo)
                    resto = []
                    for k in range(1, len(celulas)):
                        if not celulas[k]:
                            continue
                        nome_col = cabecalho[k] if k < len(cabecalho) else ""
                        if idioma == "pt":
                            nome_col = _ROTULOS_COLUNA_PT.get(nome_col.lower(), nome_col)
                        resto.append(f"{nome_col}: {celulas[k]}" if nome_col else celulas[k])
                    itens.append(f"- **{rotulo}:** " + " · ".join(resto) if resto else f"- {rotulo}")
                j += 1
            if saida and saida[-1].strip():
                saida.append("")
            saida.extend(itens)
            if j < len(linhas) and linhas[j].strip():
                saida.append("")
            convertidas += 1
            linhas_convertidas += len(itens)
            i = j
            continue
        saida.append(linhas[i])
        i += 1
    return "\n".join(saida), {
        "convertidas": convertidas,
        "linhas": linhas_convertidas,
        "rotulos": rotulos,
    }


def converter_tabelas_em_topicos(md, idioma="pt"):
    """Troca tabelas Markdown por tópicos `- **Ativo:** coluna valor · coluna valor` (100% dos dados)."""
    novo_md, detalhes = _converter_tabelas_detalhado(md, idioma)
    return novo_md, detalhes["convertidas"]


def _remover_links_e_imagens_detalhado(md):
    """Remove imagens Markdown, links e URLs cruas e devolve resumo do que foi encontrado."""
    links_md = _RE_LINK_MD.findall(md)
    n_imgs = len(_RE_IMAGEM_MD.findall(md))
    n_links_md = len(links_md)
    md = _RE_IMAGEM_MD.sub("", md)
    md = _RE_LINK_MD.sub(r"\1", md)
    urls_cruas, n_urls, novas = [], 0, []
    for linha in md.split("\n"):
        if re.search(r"https?://|www\.", linha):
            urls_cruas.extend(re.findall(r"(?:https?://|www\.)[^\s)\]]+", linha))
            n_urls += len(re.findall(r"https?://|www\.", linha))
            linha = _RE_URL_CRUA.sub("", linha).rstrip()
            if re.fullmatch(r"\s*[-*•]?\s*", linha):
                continue
        novas.append(linha)
    return "\n".join(novas), {
        "total": n_imgs + n_links_md + n_urls,
        "n_imgs": n_imgs,
        "n_links_md": n_links_md,
        "n_urls": n_urls,
        "links_md": links_md,
        "urls_cruas": urls_cruas,
    }


def remover_links_e_imagens(md):
    """Remove imagens Markdown, troca `[texto](url)` por `texto` e apaga URLs cruas (não narráveis)."""
    novo_md, detalhes = _remover_links_e_imagens_detalhado(md)
    return novo_md, detalhes["total"]


_RE_ABERTURA_DROPS = re.compile(r"^(?:hoje\s+eu\s+aprendi|pensei\s+no\s+chuveiro)\b", re.I)
_RE_RESULTADOS_ESPORTE = re.compile(r"^resultados\b", re.I)
_RE_GIRO_OU_NOTAS_CURTAS = re.compile(
    r"^(?:giro\b|um\s+giro\s+pelas\b|mundo\s+afora\b|brasil\s+adentro\b|pelo\s+(?:mundo|brasil)\b|"
    r"tour\s+de\s+(?:manchetes|headlines)|tiros\s+r[áa]pidos\b|notas\s+(?:curtas|r[áa]pidas)\b|"
    r"destaques\s+r[áa]pidos\b|outros\s+destaques\b|(?:mais|outras)\s+not[íi]cias\b|"
    r"rapidinhas?\b|curtas\b|tamb[ée]m\s+no\s+radar\b|headlines\b|radar\b|need\s+to\s+know\b|"
    r"quick\s+(?:picks?|takes?)\b|around\s+the\s+web\b|pela\s+internet\b|"
    r"drop\s+like\s+it['’]?s\s+hot\b|ia\s+(?:por\s+a[íi]|pelo\s+mundo|em\s+alta)\b|por\s+a[íi]\b)",
    re.I,
)
_RE_AGENDA = re.compile(
    r"^(?:agenda(?:\s+(?:da\s+(?:semana|rodada)|do\s+dia|de\s+(?:hoje|eventos)|esportiva|econ[ôo]mica))?|"
    r"today'?s\s+schedule|upcoming\s+events)$",
    re.I,
)


def reorganizar_bloco_final(md, idioma="pt"):
    """Garante a ordem padrão (# → principais agrupadas → notas curtas/giros/agenda) e descarta enquetes/audiência de newsletter."""
    preambulo, secoes = dividir_secoes(md)
    voz = [s for s in secoes if _eh_voz(s)]
    enquetes = [s for s in secoes if _eh_enquete(s)]
    corpo_bruto = [s for s in secoes if _eh_secao_noticia(s)]
    resultados = [s for s in corpo_bruto if _RE_RESULTADOS_ESPORTE.match(s["titulo"])]
    aberturas = [s for s in corpo_bruto if _RE_ABERTURA_DROPS.match(s["titulo"])]
    giros = [s for s in corpo_bruto if _RE_GIRO_OU_NOTAS_CURTAS.match(s["titulo"])]
    agendas = [s for s in corpo_bruto if _RE_AGENDA.match(s["titulo"])]
    especiais_ids = {id(s) for s in (resultados + aberturas + giros + agendas)}
    principais = [s for s in corpo_bruto if id(s) not in especiais_ids]
    # Ordem padronizada: placares/abertura Drops → pautas principais → giros/notas curtas → agenda.
    corpo = resultados + aberturas + principais + giros + agendas
    secoes_sem_descarte = [s for s in secoes if _eh_secao_noticia(s)]
    fora_de_ordem = []
    if aberturas and corpo_bruto:
        esperado_ini = resultados[-1] if resultados else None
        idx_esp = (corpo_bruto.index(esperado_ini) + 1) if esperado_ini in corpo_bruto else 0
        if idx_esp < len(corpo_bruto) and corpo_bruto[idx_esp] is not aberturas[0]:
            fora_de_ordem.extend(s["titulo"] for s in aberturas)
    if principais and giros:
        ultimo_principal = max(i for i, s in enumerate(corpo_bruto) if s in principais)
        fora_de_ordem.extend(s["titulo"] for i, s in enumerate(corpo_bruto) if s in giros and i < ultimo_principal)
    if agendas and corpo_bruto and corpo_bruto[-1] is not agendas[-1]:
        fora_de_ordem.extend(s["titulo"] for s in agendas)
    info = {
        "mudou_ordem": False,
        "voz": 0,
        "voz_removidas": len(voz),
        "titulos_voz": [s["titulo"] for s in voz],
        "trocas_ouvintes": 0,
        "exemplos_trocas": [],
        "enquetes_removidas": len(enquetes),
        "fora_de_ordem": list(dict.fromkeys(fora_de_ordem)),
    }

    info["mudou_ordem"] = [id(s) for s in corpo] != [id(s) for s in secoes_sem_descarte]
    if corpo:
        corpo[-1]["linhas"] = _sem_rabo(corpo[-1]["linhas"])
    return juntar_secoes(preambulo, corpo), info


# --- Verificações e correção automática --------------------------------------

_RE_BLOCO_PATROCINADO_FONTE = re.compile(
    r"^(?:(?:#{1,6}[ \t]*)?\*{0,2}(?:DROPPED[ \t]+BY|SPONSORED[ \t]+BY|APRESENTADO[ \t]+POR|OFERECIMENTO|"
    r"CAMPANHA[ \t]+FOMO[ \t]+ZERO|COLLAB[ \t]+COM\b)[^\n]*\n+)"
    r"(?:(?:#{1,2}[ \t]+[^\n]+\n+))?"
    r".*?(?=\n#{1,6}[ \t]+\S|\n\*\*(?:HEADLINES|QUICK[ \t]+TAKES|AGENDA|GR[ÁA]FICO)\*\*|\Z)",
    re.S | re.I | re.M,
)
_RE_CARD_CUPOM_FONTE = re.compile(
    r"^##[ \t]+Cupom[ \t]+(?!fiscal\b)\S[^\n]*(?:desconto|off|oferta|assinar|black[ \t]+friday|promo[cç][aã]o)[^\n]*\n"
    r".*?(?=\n---[ \t]+IN[ÍI]CIO[ \t]+DA[ \t]+EDI[ÇC][ÃA]O|\n##[ \t]+[^\n]+\n+\s*\d{1,2}/\d{1,2}/\d{4}\s*(?:[àa]s|[-–,])?\s*\d{1,2}:\d{2}|\Z)",
    re.S | re.I | re.M,
)


_PADROES_AUTOPROMOCAO_NEWSLETTER_FALLBACK = (
    r"\b(?:our|across\s+our)\s+(?:daily\s+)?(?:business\s+)?newsletters?\b",
    r"\b(?:subscribers?|readers?)\s+across\s+our\b",
    r"\breaching\s+(?:over|more\s+than)\s+[\d,.]+\s*(?:k|m|million|thousand)?\s*(?:readers?|subscribers?|canadians?)?\b",
    r"\bnossas?\s+newsletters?\s+(?:di[áa]rias?\s+)?(?:alcan[çc]am|somam|re[úu]nem)\b",
    r"\bmais\s+de\s+[\d.]+\s*(?:mil|milh[õo]es)?\s+(?:de\s+)?(?:leitores|assinantes)\s+d[ae]\s+nossa\s+newsletter\b",
)


def _eh_trecho_autopromocao_newsletter(texto):
    """Identifica linhas/parágrafos de autopromoção de alcance/audiência da newsletter original.

    Por quê: métricas de vaidade da própria fonte (ex.: '200,000 readers across our daily business newsletters')
    não são números editoriais e não podem acionar nem ser restauradas pelo auto-resgate de integridade.
    """
    if not texto or not str(texto).strip():
        return False
    alvo = str(texto).strip()
    pats = list(getattr(config, "CONSOLIDACAO_PADROES_AUTOPROMOCAO_NEWSLETTER", None) or ()) + list(
        _PADROES_AUTOPROMOCAO_NEWSLETTER_FALLBACK
    )
    for pat in pats:
        try:
            if re.search(pat, alvo, re.I):
                return True
        except re.error:
            continue
    return False


def _remover_linhas_autopromocao_newsletter(texto):
    if not texto:
        return texto
    linhas_out = []
    for ln in str(texto).splitlines():
        if ln.strip() and not ln.lstrip().startswith("#") and _eh_trecho_autopromocao_newsletter(ln):
            continue
        linhas_out.append(ln)
    return "\n".join(linhas_out)


def _filtrar_para_integridade(texto, eh_entrada=False):
    """Remove metadados de e-mail, URLs, timestamps, caixas 'Leia também' e enquetes internas antes de contar números."""
    texto = _RE_META_BLOCO.sub(" ", texto or "")
    texto = _RE_TAGS_DOC.sub(" ", texto)
    texto = _RE_URL_TEXTO.sub(" ", texto)
    texto = _RE_IMG_DESC.sub(" ", texto)
    if eh_entrada:
        from .consolidacao import filtrar_paragrafos_enquete_audiencia, remover_enquetes_e_feedback_newsletter

        texto = _RE_BLOCO_PATROCINADO_FONTE.sub(" ", texto)
        texto = _RE_CARD_CUPOM_FONTE.sub(" ", texto)
        texto = _RE_LEIA_TAMBEM.sub(" ", texto)
        texto, _ = remover_ruido_residual(texto)
        texto = remover_enquetes_e_feedback_newsletter(texto)
        texto = filtrar_paragrafos_enquete_audiencia(texto)
        texto = _remover_linhas_autopromocao_newsletter(texto)
    texto = _RE_BLOCO_MEMORIA_CENTRAL.sub(" ", texto)
    texto = _RE_GERADO_EM.sub(" ", texto)
    texto = _RE_TEMPO_LEITURA.sub(" ", texto)
    texto = _RE_HORA.sub(" ", texto)
    texto = _RE_DATA_NUM.sub(" ", texto)
    return texto


def _extensos_no_texto(texto):
    """Reconhece números por extenso (dez..cem / compostos 21..99) presentes no texto."""
    achados = set()
    baixo = (texto or "").lower()
    for palavra in re.findall(r"\b[a-záéíóúâêôãõ]+\b", baixo):
        if palavra in _CARDINAIS_EXT:
            achados.add(str(_CARDINAIS_EXT[palavra]))
    for dez, uni in re.findall(
        r"\b(" + "|".join(_DEZENAS_EXT) + r")\s*(?:e\s+|-)\s*(" + "|".join(_UNIDADES_EXT) + r")\b",
        baixo,
    ):
        achados.add(str(_DEZENAS_EXT[dez] + _UNIDADES_EXT[uni]))
    return achados


def _numeros(texto):
    texto = _RE_BLOCO_MEMORIA_CENTRAL.sub(" ", texto or "")
    texto = re.sub(r"\\\$", "$", texto)
    texto = _RE_URL_TEXTO.sub(" ", texto)
    mapa = {}
    for bruto in _RE_NUMERO.findall(texto):
        normal = re.sub(r"[.,\u00a0\u202f]", "", bruto).lstrip("0")
        if len(normal) >= 2:
            mapa.setdefault(normal, bruto)
    return mapa


def _analisar_integridade(entrada, saida):
    """Calcula estatísticas limpas de preservação de números e tamanho entre entrada e saída."""
    entrada_limpa = _filtrar_para_integridade(entrada, eh_entrada=True)
    saida_limpa = _filtrar_para_integridade(saida, eh_entrada=False)
    nums_in = _numeros(entrada_limpa)
    nums_out = set(_numeros(saida_limpa)) | _extensos_no_texto(saida_limpa)
    proporcao = (len(saida_limpa) * 100 // len(entrada_limpa)) if entrada_limpa.strip() else 0
    if not nums_in:
        return 100, [], {}, proporcao, entrada_limpa
    # Números gigantes (18+ dígitos) compactados para TTS preservam a ordem de grandeza ('seguido de N zeros').
    presentes = [
        n for n in nums_in
        if n in nums_out or (len(n) >= 18 and str(len(n) - 1) in nums_out)
    ]
    pct = len(presentes) * 100 // len(nums_in)
    faltantes = {
        n: nums_in[n] for n in nums_in
        if n not in nums_out and not (len(n) >= 18 and str(len(n) - 1) in nums_out)
    }
    return pct, presentes, faltantes, proporcao, entrada_limpa


_TRANS_ACENTOS = str.maketrans("áàâãäéèêëíìîïóòôõöúùûüçñ", "aaaaaeeeeiiiiooooouuuucn")

_STOPWORDS_PAUTA = {
    "para", "pela", "pelo", "pelos", "pelas", "como", "mais", "menos", "sobre", "entre",
    "apos", "antes", "durante", "desde", "contra", "ainda", "tambem", "muito", "muita",
    "muitos", "muitas", "todo", "toda", "todos", "todas", "esse", "essa", "esses", "essas",
    "este", "esta", "estes", "estas", "isso", "isto", "aquilo", "mesmo", "mesma", "outros",
    "outras", "outro", "outra", "pode", "podem", "podera", "deve", "devem", "deveria",
    "serao", "foram", "havia", "tinha", "tinham", "tenha", "tenham", "seja", "sejam",
    "sendo", "sido", "fazer", "feito", "feita", "disse", "afirmou", "segundo", "acordo",
    "apenas", "onde", "quando", "enquanto", "porque", "pois", "entao", "porem", "contudo",
    "todavia", "assim", "alem", "aqui", "hoje", "ontem", "amanha", "semana", "anos", "dias",
    "hora", "horas", "with", "that", "this", "these", "those", "from", "into", "onto",
    "about", "after", "before", "during", "since", "against", "also", "very", "more",
    "most", "some", "many", "much", "other", "another", "such", "only", "just", "than",
    "then", "when", "where", "while", "because", "though", "although", "however",
    "therefore", "thus", "could", "would", "should", "will", "shall", "might", "must",
    "have", "had", "been", "being", "were", "they", "them", "their", "there", "here",
    "what", "which", "whom", "whose", "said", "says", "according", "today", "yesterday",
    "tomorrow", "week", "month", "year", "years", "days", "hour", "hours",
}

_EQUIVALENTES_ENTIDADE = {
    "ai": "ia", "ia": "ai",
    "usa": "eua", "eua": "usa",
    "gdp": "pib", "pib": "gdp",
    "un": "onu", "onu": "un",
    "who": "oms", "oms": "who",
    "eu": "ue", "ue": "eu",
}

_RE_BOILERPLATE_PAUTA = re.compile(
    r"(?:\bunsubscribe\b|manage\s+preferences|read\s+online|view\s+in\s+browser|forwarded\s+this|"
    r"\bsponsored\s+by\b|\bbrought\s+to\s+you\s+by\b|\btogether\s+with\b|\boferecimento\b|"
    r"\bapresentado\s+por\b|\bpatrocinado\b|\bparceiro\s+comercial\b|compartilhe\s+com|"
    r"indique\s+(?:para|o\s+the\s+news)|what\s+did\s+you\s+think|o\s+que\s+achou|"
    r"enquete\s+do\s+dia|daily\s+poll|responda\s+(?:a|à)\s+enquete|click\s+here|clique\s+aqui|"
    r"tempo\s+de\s+leitura|\bmin\s+read\b|m[íi]dia\s+kit|media\s+kit)",
    re.I,
)


def _sem_acento(texto):
    return (texto or "").lower().translate(_TRANS_ACENTOS)


def _limpar_md_pauta(texto):
    texto = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", texto or "")
    texto = re.sub(r"[*_`#>]+", " ", texto)
    return re.sub(r"\s+", " ", texto).strip()


def _detectar_idioma_texto(texto):
    tokens = re.findall(r"\b[a-záéíóúâêôãõç]{2,}\b", (texto or "").lower())
    pt = sum(1 for t in tokens if t in {"que", "para", "com", "uma", "dos", "das", "não", "por", "em", "como"})
    en = sum(1 for t in tokens if t in {"the", "and", "that", "with", "for", "from", "was", "were", "are", "this"})
    return "en" if en > pt * 1.25 else "pt"


def _ancoras_pauta(texto):
    """Extrai (stems_conteudo, entidades_ou_numeros) normalizados para comparar cobertura de pautas."""
    limpo = _limpar_md_pauta(texto)
    stems = set()
    for bruto in re.findall(r"[a-zA-ZÀ-ÿ]{4,}", limpo):
        norm = _sem_acento(bruto)
        if norm in _STOPWORDS_PAUTA:
            continue
        stems.add(norm[:5] if len(norm) >= 6 else norm)

    entidades = set(_numeros(limpo))
    # Nomes próprios / siglas preservados mesmo quando há tradução (ex.: Nvidia, Trump, NASA, IA/AI)
    ignorar_siglas = {"the", "and", "for", "not", "but", "you", "your", "com", "uma", "por", "dos", "das"}
    for m in re.finditer(r"(?:(?<!^)(?<!\. )\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-zA-ZÀ-ÿ]{2,}|\b[A-Z]{2,6}\b)", limpo):
        norm = _sem_acento(m.group(0))
        if norm in _STOPWORDS_PAUTA or norm in ignorar_siglas:
            continue
        entidades.add(norm[:5] if len(norm) >= 6 else norm)
        if norm in _EQUIVALENTES_ENTIDADE:
            entidades.add(_EQUIVALENTES_ENTIDADE[norm])
    return stems, entidades


def _resumo_pauta(texto):
    limpo = _limpar_md_pauta(texto)
    palavras = limpo.split()
    trecho = " ".join(palavras[:8])
    return (trecho[:55] + "...") if len(trecho) > 55 else trecho


def _pautas_editoriais_fonte(entrada_limpa):
    """Extrai blocos editoriais substanciais da entrada limpa (excluindo CTAs, rodapés e teasers curtos)."""
    pautas = []
    for bloco in re.split(r"\n{2,}", entrada_limpa or ""):
        linhas = [l.strip() for l in bloco.splitlines() if l.strip()]
        candidatos = (
            linhas
            if sum(1 for l in linhas if re.match(r"^[-*•→]\s+", l)) >= 2
            else [bloco.strip()]
        )
        for item in candidatos:
            limpo = _limpar_md_pauta(item)
            if len(limpo) < 120 or len(limpo.split()) < 18 or _RE_BOILERPLATE_PAUTA.search(limpo):
                continue
            stems, entidades = _ancoras_pauta(limpo)
            if len(stems) < 5:
                continue
            # Evita contar o mesmo parágrafo repetido na própria fonte (ex.: resumo + matéria quase literal)
            if any(len(stems & p["stems"]) >= len(stems) * 0.85 for p in pautas):
                continue
            pautas.append({"texto": item, "stems": stems, "entidades": entidades})
    return pautas


def checar_cobertura_pautas(entrada, saida):
    """Verifica se blocos editoriais da fonte foram preservados no Markdown (isolados ou concatenados).

    Retorna `(pct_pautas, verificaveis, omitidas)`.
    """
    entrada_limpa = _filtrar_para_integridade(entrada, eh_entrada=True)
    saida_limpa = _filtrar_para_integridade(saida, eh_entrada=False)
    pautas = _pautas_editoriais_fonte(entrada_limpa)
    if not pautas:
        return 100, [], []

    mesmo_idioma = _detectar_idioma_texto(entrada_limpa) == _detectar_idioma_texto(saida_limpa)
    verificaveis = pautas if mesmo_idioma else [p for p in pautas if len(p["entidades"]) >= 2]
    if len(verificaveis) < 3:
        return 100, [], []

    stems_out, ents_out = _ancoras_pauta(saida_limpa)
    limpo_out = _sem_acento(_limpar_md_pauta(saida_limpa))
    omitidas = []
    for p in verificaveis:
        hits_stems = len(p["stems"] & stems_out)
        hits_ents = sum(1 for e in p["entidades"] if e in ents_out or (len(e) >= 4 and e in limpo_out))
        coberta = (
            (hits_stems >= 3 or hits_ents >= 2 or (hits_stems >= 2 and hits_ents >= 1))
            if mesmo_idioma
            else (hits_ents >= 1 or hits_stems >= 2)
        )
        if not coberta:
            omitidas.append(p)

    pct = (len(verificaveis) - len(omitidas)) * 100 // len(verificaveis)
    return pct, verificaveis, omitidas


def checar_integridade(entrada, saida):
    """(status, detalhe): % de números e cobertura de pautas editoriais preservados no Markdown."""
    pct, presentes, faltantes, proporcao, _ = _analisar_integridade(entrada, saida)
    pct_pautas, pautas_verif, pautas_omitidas = checar_cobertura_pautas(entrada, saida)
    total_in = len(presentes) + len(faltantes)
    alerta_pauta = len(pautas_verif) >= 3 and pct_pautas < 80 and len(pautas_omitidas) >= 2

    sufixo_pauta = ""
    if len(pautas_verif) >= 3:
        cobertas = len(pautas_verif) - len(pautas_omitidas)
        sufixo_pauta = f" · pautas cobertas: {cobertas}/{len(pautas_verif)} ({pct_pautas}%)"
        if alerta_pauta:
            amostra_p = _amostra([_resumo_pauta(p["texto"]) for p in pautas_omitidas], 2)
            sufixo_pauta += f" — possível omissão: {amostra_p}"

    if total_in < 5:
        if alerta_pauta:
            return AVISO, f"poucos números na fonte · saída com {proporcao}% do tamanho{sufixo_pauta}"
        return OK, f"poucos números na fonte para comparar · saída com {proporcao}% do tamanho da entrada limpa{sufixo_pauta}"

    detalhe = f"{pct}% dos números da fonte preservados ({len(presentes)}/{total_in}) · saída com {proporcao}% do tamanho{sufixo_pauta}"
    if pct >= 80 and not alerta_pauta:
        return OK, detalhe
    if alerta_pauta and pct >= 80:
        return AVISO, detalhe
    sufixo = f" · ausentes ex.: {', '.join(list(faltantes.values())[:4])}" if faltantes else ""
    if pct >= 60:
        return AVISO, detalhe + " (pode ser publicidade removida)" + sufixo
    return AVISO, detalhe + " — possível resumo/corte, vale revisar" + sufixo


def _formatar_data(dt, idioma="pt"):
    if not hasattr(dt, "month"):
        return ""
    if idioma == "en":
        return f"{_MESES_EN[dt.month]} {dt.day}, {dt.year}"
    return f"{dt.day} de {_MESES_PT[dt.month]} de {dt.year}"


def _corrigir_cabecalho(md, entrada="", idioma="pt", extrair_data=None):
    """Garante H1 único na linha 1 com data reconhecível e detalha o que foi encontrado e corrigido."""
    achados, ajustes = [], []
    md = md.strip()

    def maior_data_entrada(txt):
        if not extrair_data or not txt:
            return None
        blocos_meta = _RE_META_BLOCO.findall(txt)
        if blocos_meta:
            dts = [d for b in blocos_meta if (d := extrair_data(b)) is not None]
            if dts:
                return max(dts)
        return extrair_data(txt)

    def data_de(txt):
        dt = maior_data_entrada(txt) if txt is entrada else (extrair_data(txt) if extrair_data and txt else None)
        return _formatar_data(dt, idioma)

    linhas = md.split("\n")
    primeira = linhas[0].strip() if linhas else ""
    if not primeira.startswith("# "):
        dt_str = data_de(entrada) or data_de(md)
        if dt_str:
            pre_desc = f"'{primeira[:40]}'" if primeira else "início vazio"
            achados.append(f"linha 1 sem '# Data' ({pre_desc})")
            md = f"# {dt_str}\n\n{md}" if md else f"# {dt_str}"
            ajustes.append(f"inserido '# {dt_str}' no topo")
    else:
        data_ok = extrair_data(primeira) if extrair_data else True
        if not data_ok:
            dt_str = data_de(entrada) or data_de("\n".join(linhas[1:]))
            if dt_str:
                titulo_atual = primeira.lstrip("# ").strip()
                achados.append(f"título '{primeira[:50]}' sem data reconhecível")
                if not titulo_atual or re.fullmatch(r"(?:sem\s+data|edi[cç][aã]o(?:\s+de\s+hoje)?)", titulo_atual, re.I):
                    linhas[0] = f"# {dt_str}"
                else:
                    linhas[0] = f"# {titulo_atual} — {dt_str}"
                md = "\n".join(linhas)
                ajustes.append(f"ajustado para '{linhas[0]}'")
        elif extrair_data and entrada and _RE_META_BLOCO.search(entrada):
            dt_maior = maior_data_entrada(entrada)
            if dt_maior and dt_maior > data_ok:
                dt_str = _formatar_data(dt_maior, idioma)
                if dt_str:
                    achados.append(f"cabeçalho com data anterior ('{primeira[:50]}')")
                    linhas[0] = f"# {dt_str}"
                    md = "\n".join(linhas)
                    ajustes.append(f"atualizado para data mais recente '# {dt_str}'")

    linhas = md.split("\n")
    novas, h1_extras = [], []
    viu_h1 = False
    for linha in linhas:
        if re.match(r"^#\s+", linha):
            if not viu_h1:
                viu_h1 = True
                novas.append(linha)
            else:
                h1_extras.append(linha.strip()[:50])
                novas.append("#" + linha)
        else:
            novas.append(linha)
    if h1_extras:
        achados.append(f"{len(h1_extras)} título(s) '#' extra(s) no corpo ({_amostra(h1_extras, 2)})")
        ajustes.append("rebaixado(s) para '##'")
    md = "\n".join(novas).strip()

    linhas_fin = md.split("\n")
    primeira_fin = linhas_fin[0].strip() if linhas_fin else ""
    if not primeira_fin.startswith("# "):
        enc = f"linha 1 não é um título '#' com a data da edição ('{primeira_fin[:40]}')"
        return md, AVISO, "", enc, ""
    if extrair_data and not extrair_data(primeira_fin):
        enc = f"sem data reconhecível em '{primeira_fin[:60]}'"
        return md, AVISO, "", enc, ""
    if achados:
        return md, CORRIGIDO, "", "; ".join(achados), "; ".join(ajustes)
    return md, OK, primeira_fin.lstrip("# ").strip(), "", ""


def _remover_ruido_detalhado(md):
    """Remove seções comerciais, quadros visuais, enquetes/comentários de leitores de newsletter e trechos de CTA."""
    from .consolidacao import remover_enquetes_e_feedback_newsletter, remover_quadros_visuais_newsletter

    removidos = 0
    amostras = []

    texto_sem_visuais = remover_quadros_visuais_newsletter(md)
    if texto_sem_visuais != (md or "").strip():
        _, secs_antes = dividir_secoes(md)
        _, secs_depois = dividir_secoes(texto_sem_visuais)
        tits_depois = {s["titulo"].lower() for s in secs_depois}
        for s in secs_antes:
            if s["titulo"].lower() not in tits_depois:
                removidos += 1
                amostras.append(f"quadro visual '{s['titulo'][:45]}'")
        md = texto_sem_visuais

    texto_sem_aud = remover_enquetes_e_feedback_newsletter(md)
    if texto_sem_aud != (md or "").strip():
        _, secs_antes = dividir_secoes(md)
        _, secs_depois = dividir_secoes(texto_sem_aud)
        tits_depois = {s["titulo"].lower() for s in secs_depois}
        for s in secs_antes:
            if s["titulo"].lower() not in tits_depois:
                removidos += 1
                amostras.append(f"audiência/enquete interna '{s['titulo'][:45]}'")
        md = texto_sem_aud

    linhas_filtradas = []
    nivel_ignorado = None

    for linha in md.split("\n"):
        m_cab = _RE_CABECALHO_SEC.match(linha)
        if m_cab:
            nivel = len(m_cab.group(1))
            titulo_limpo = re.sub(r"[*_`]+", "", m_cab.group(2)).strip()
            if nivel_ignorado is not None:
                if nivel <= nivel_ignorado:
                    nivel_ignorado = None
                else:
                    continue
            if nivel in (2, 3) and _RE_SECAO_RUIDO.match(titulo_limpo):
                nivel_ignorado = nivel
                removidos += 1
                amostras.append(f"seção '{titulo_limpo[:45]}'")
                continue
        elif nivel_ignorado is not None:
            continue
        linhas_filtradas.append(linha)

    novas = []
    em_clickbait = False
    em_giro_teaser = False
    for linha in linhas_filtradas:
        m_cab = _RE_CABECALHO_SEC.match(linha)
        if m_cab:
            nivel_c = len(m_cab.group(1))
            tit_c = re.sub(r"[*_`]+", "", m_cab.group(2)).strip()
            em_clickbait = nivel_c in (2, 3) and bool(_RE_SECAO_CLICKBAIT.match(tit_c))
            em_giro_teaser = nivel_c in (2, 3) and bool(_RE_SECAO_GIRO_TEASER.match(tit_c))
        m_pp = _RE_TITULO_PEAK_PICKS.match(linha)
        if m_pp:
            removidos += 1
            amostras.append("título 'Peak Picks' → 'Quick Picks'")
            linha = f"{m_pp.group(1)}Quick Picks"
        m_pat = _RE_TITULO_PATROCINADOR.match(linha)
        if m_pat:
            removidos += 1
            amostras.append(linha.strip()[:60])
            linha = m_pat.group(1).rstrip(" :-–—")
        if (
            _RE_RUIDO_LINHA.match(linha)
            or ((em_clickbait or em_giro_teaser) and _RE_CLICKBAIT_LINHA_CI.match(linha))
            or _RE_CLICKBAIT_LINHA.match(linha)
            or (em_giro_teaser and _RE_BULLET_TEASER_SEM_FATO.match(linha))
        ):
            removidos += 1
            amostras.append(linha.strip()[:60])
            continue
        matches_inline = [m.group(0).strip()[:60] for m in _RE_RUIDO_INLINE.finditer(linha)]
        if matches_inline:
            amostras.extend(matches_inline)
        nova, n = _RE_RUIDO_INLINE.subn("", linha)
        if n:
            removidos += n
            nova = nova.rstrip()
            if not nova:
                continue
        novas.append(nova)

    limpas = []
    i = 0
    while i < len(novas):
        linha = novas[i]
        m_cab = _RE_CABECALHO_SEC.match(linha)
        if m_cab and len(m_cab.group(1)) in (2, 3):
            nivel_c = len(m_cab.group(1))
            tit_c = re.sub(r"[*_`]+", "", m_cab.group(2)).strip()
            j = i + 1
            while j < len(novas) and (not novas[j].strip() or novas[j].strip() == "---"):
                j += 1
            if j >= len(novas):
                removidos += 1
                amostras.append(f"seção vazia '{tit_c[:45]}'")
                i = j
                continue
            m_prox = _RE_CABECALHO_SEC.match(novas[j])
            if m_prox and len(m_prox.group(1)) <= nivel_c:
                removidos += 1
                amostras.append(f"seção vazia '{tit_c[:45]}'")
                i = j
                continue
        limpas.append(linha)
        i += 1
    return "\n".join(limpas), {"removidos": removidos, "amostras": amostras}


def remover_ruido_residual(md):
    """Remove linhas de anúncio/paywall/CTA residuais e CTAs embutidos seguros. Devolve (md, removidos)."""
    novo_md, info = _remover_ruido_detalhado(md)
    return novo_md, info["removidos"]


def _promover_subtitulos_se_sem_noticias(md):
    """Se a IA gerou ### em vez de ## para as notícias, promove para ## e retorna os títulos ajustados."""
    if contar_noticias(md) > 0:
        return md, []
    promovidos = []
    novas = []
    for linha in md.split("\n"):
        m = re.match(r"^###\s+(.+?)\s*$", linha)
        if m and not _RE_ENQUETE.match(m.group(1)) and not _RE_VOZ.match(m.group(1)):
            titulo = m.group(1).strip()
            novas.append(f"## {titulo}")
            promovidos.append(titulo)
        else:
            novas.append(linha)
    return "\n".join(novas), promovidos


def _diagnostico_idioma(md, idioma):
    """Retorna (tem_problema, detalhe) indicando mistura de idiomas no Markdown."""
    if idioma == "en":
        titulos_pt = _RE_TITULO_PT_EM_EN.findall(md)
        palavras_pt = len(_RE_PALAVRAS_PT.findall(md))
        if titulos_pt or palavras_pt >= 3:
            return True, f"{len(titulos_pt)} título(s) e {palavras_pt} palavra(s) em português"
        return False, "sem trechos em português"
    mistos = sorted({
        m.group(0)
        for m in _RE_CODE_SWITCH.finditer(md)
        if m.group(1).lower() not in _ESTRANGEIRISMOS_PT
    })
    if mistos:
        return True, "possível code-switching: " + ", ".join(f"'{x}'" for x in mistos[:3])
    return False, "português consistente"


def _secoes_com_problema_idioma(md, idioma):
    _, secoes = dividir_secoes(md)
    afetadas = []
    for s in secoes:
        prob, det = _diagnostico_idioma("\n".join(s["linhas"]), idioma)
        if prob:
            afetadas.append((s["titulo"], det))
    return afetadas


def _higienizar_candidato(md, idioma):
    """Reaplica limpezas determinísticas sobre textos devolvidos por uma etapa de reparo da IA."""
    from .consolidacao import remover_negrito_numeros_isolados

    md, _ = remover_links_e_imagens(md)
    md, _ = converter_tabelas_em_topicos(md, idioma)
    md, _ = remover_ruido_residual(md)
    md_sem_promo = _remover_linhas_autopromocao_newsletter(md)
    if md_sem_promo != md:
        md = sanitizar_markdown_estrutural(md_sem_promo)
    md = remover_negrito_numeros_isolados(md)
    return re.sub(r"\n{3,}", "\n\n", md).strip()


def _indice_secao_correspondente(titulo, secoes, indice_norm=None):
    """Encontra o índice da seção em `secoes` por título normalizado exato ou similaridade (>= 0.65)."""
    chave = _norm_titulo(titulo)
    if indice_norm is None:
        indice_norm = {_norm_titulo(s["titulo"]): i for i, s in enumerate(secoes)}
    idx = indice_norm.get(chave)
    if idx is not None:
        return idx
    palavras = set(chave.split())
    if not palavras or not secoes:
        return None
    melhor = max(
        range(len(secoes)),
        key=lambda i: len(palavras & set(_norm_titulo(secoes[i]["titulo"]).split())) / len(palavras),
    )
    comum = len(palavras & set(_norm_titulo(secoes[melhor]["titulo"]).split())) / len(palavras)
    return melhor if comum >= 0.65 else None


def _trocas_idioma_concisas(linhas_antes, linhas_depois, idioma):
    """Identifica substituições curtas de frase/termo feitas pela IA nas linhas com mistura de idioma."""
    trocas = []
    for i, l_a in enumerate(linhas_antes):
        if idioma == "en":
            tem_misto = bool(_RE_TITULO_PT_EM_EN.search(l_a) or _RE_PALAVRAS_PT.search(l_a))
        else:
            tem_misto = _diagnostico_idioma(l_a, "pt")[0]
        if not tem_misto:
            continue
        l_d = linhas_depois[i] if i < len(linhas_depois) else max(
            linhas_depois,
            key=lambda x: SequenceMatcher(None, l_a, x).ratio(),
            default="",
        )
        if not l_d or l_a == l_d:
            continue
        palavras_a, palavras_d = l_a.split(), l_d.split()
        for tag, i1, i2, j1, j2 in SequenceMatcher(None, palavras_a, palavras_d).get_opcodes():
            if tag == "replace" and 1 <= (i2 - i1) <= 4 and 1 <= (j2 - j1) <= 4:
                ant = " ".join(palavras_a[i1:i2])
                dep = " ".join(palavras_d[j1:j2])
                trocas.append(f"'{ant}' → '{dep}'")
    return trocas


def _resumir_reparo_idioma(md_antes, md_depois, idioma, afetadas):
    _, secs_antes = dividir_secoes(md_antes)
    _, secs_depois = dividir_secoes(md_depois)
    idx_depois = {_norm_titulo(s["titulo"]): i for i, s in enumerate(secs_depois)}
    titulos_afetados = {t for t, _ in afetadas}
    trocas = []
    for s_a in secs_antes:
        if s_a["titulo"] not in titulos_afetados:
            continue
        idx_d = _indice_secao_correspondente(s_a["titulo"], secs_depois, idx_depois)
        if idx_d is not None:
            trocas.extend(_trocas_idioma_concisas(s_a["linhas"], secs_depois[idx_d]["linhas"], idioma))

    secoes_str = _amostra([t for t, _ in afetadas], 2)
    onde = f" na(s) seção(ões) {secoes_str}" if secoes_str else ""
    if trocas:
        return f"corrigido com IA{onde}: {_amostra(trocas, 3, aspas=False)}"
    return f"reescrita com IA{onde} (eliminado: {_amostra([d for _, d in afetadas], 2, aspas=False)})"


_RE_TOKEN_ALFANUM_TECNICO = re.compile(r"\b[A-Za-z]{1,6}-?\d{2,}(?:[A-Za-z0-9.\-]*)\b")


def _filtrar_faltantes_identificadores_tecnicos(faltantes_num, texto_antes, texto_depois, eh_reparo_idioma=False):
    """Remove falsos positivos de perda numérica causados por códigos alfanuméricos técnicos (ex.: `X25519`, `SHA256`).

    No auto-reparo de idioma (`EN -> PT-BR`), um identificador como `X25519` pode ser preservado ou reformatado
    (`X-25519`), ou ter seus dígitos extraídos isoladamente por `_RE_NUMERO`; isso não deve abortar a tradução.
    """
    if not faltantes_num:
        return set()
    # Coleta números que só ocorrem dentro de identificadores alfanuméricos técnicos no texto original.
    tokens_tec_antes = _RE_TOKEN_ALFANUM_TECNICO.findall(texto_antes or "")
    nums_em_tec = set()
    for tok in tokens_tec_antes:
        for d in _RE_NUMERO.findall(tok):
            n = re.sub(r"[.,\u00a0\u202f]", "", d).lstrip("0")
            if len(n) >= 2:
                nums_em_tec.add(n)
    texto_sem_tec = _RE_TOKEN_ALFANUM_TECNICO.sub(" ", texto_antes or "")
    nums_soltos_antes = set(_numeros(texto_sem_tec))
    norm_depois = re.sub(r"[^a-z0-9]", "", (texto_depois or "").lower())

    reais = set()
    for n in faltantes_num:
        eh_so_tecnico = (n in nums_em_tec) and (n not in nums_soltos_antes)
        if eh_so_tecnico:
            if eh_reparo_idioma:
                continue
            # Mesmo fora de reparo de idioma, se o identificador técnico normalizado permanece no texto, não houve perda.
            if any(
                n in tok and re.sub(r"[^a-z0-9]", "", tok.lower()) in norm_depois
                for tok in tokens_tec_antes
            ):
                continue
        reais.add(n)
    return reais


def _reparar_idioma_com_ia(md, idioma, reparar):
    """Usa IA para eliminar mistura de idiomas nas seções afetadas sem perder fatos ou números."""
    pre, secoes = dividir_secoes(md)
    afetadas = [s for s in secoes if _diagnostico_idioma("\n".join(s["linhas"]), idioma)[0]]
    afetadas_info = [(s["titulo"], _diagnostico_idioma("\n".join(s["linhas"]), idioma)[1]) for s in afetadas]
    if not afetadas or len(md) <= 8500:
        alvo = md
        parcial = False
    else:
        alvo = "\n\n".join("\n".join(s["linhas"]) for s in afetadas)
        parcial = True

    if idioma == "en":
        prompt = (
            "Rewrite ONLY the leftover Portuguese headings, labels, or phrases in the Markdown below into natural, "
            "idiomatic English. Preserve 100% of facts, numbers, bullet formatting, and heading hierarchy (##). "
            "Return ONLY the corrected Markdown with no commentary."
        )
    else:
        prompt = (
            "Corrija APENAS a mistura de idiomas no Markdown abaixo (verbos ou palavras em inglês no meio de frases "
            "em português, traduzindo para português natural). Mantenha 100% dos fatos, números, formatação e títulos ##. "
            "Responda SOMENTE com o Markdown corrigido, sem explicações."
        )
    try:
        cand = _higienizar_candidato(reparar(alvo, prompt), idioma)
    except Exception:
        return md, False, ""
    if not cand:
        return md, False, ""

    if parcial:
        _, secs_rep = dividir_secoes(cand)
        mapa = {_norm_titulo(s["titulo"]): s for s in secs_rep}
        pos_por_afetada = (
            {id(s_af): secs_rep[idx_af] for idx_af, s_af in enumerate(afetadas)}
            if len(secs_rep) == len(afetadas)
            else {}
        )
        novas = [
            mapa.get(_norm_titulo(s["titulo"])) or pos_por_afetada.get(id(s), s)
            if s in afetadas
            else s
            for s in secoes
        ]
        cand = juntar_secoes(pre, novas)

    prob, _ = _diagnostico_idioma(cand, idioma)
    if prob or contar_noticias(cand) < contar_noticias(md):
        return md, False, ""
    faltantes_id = _filtrar_faltantes_identificadores_tecnicos(
        set(_numeros(md)) - set(_numeros(cand)),
        md,
        cand,
        eh_reparo_idioma=True,
    )
    if len(faltantes_id) > 1:
        return md, False, ""
    return cand, True, _resumir_reparo_idioma(md, cand, idioma, afetadas_info)


def _norm_titulo(titulo):
    return re.sub(r"\W+", " ", (titulo or "").lower()).strip()


def _trechos_para_integridade(entrada_limpa, faltantes, limite=7500, pautas_omitidas=None):
    """Seleciona da entrada seções/blocos com números ausentes ou pautas editoriais omitidas."""
    chaves = set(faltantes)
    blocos = [b.strip() for b in re.split(r"\n{2,}", entrada_limpa) if b.strip()]
    escolhidos, vistos, tamanho = [], set(), 0

    for bloco in ([p["texto"].strip() for p in (pautas_omitidas or []) if p.get("texto")]):
        if bloco not in vistos and not _eh_trecho_autopromocao_newsletter(bloco):
            if tamanho + len(bloco) > limite and escolhidos:
                break
            vistos.add(bloco)
            escolhidos.append(bloco)
            tamanho += len(bloco) + 2

    if chaves:
        for bloco in blocos:
            if (
                bloco not in vistos
                and not _eh_trecho_autopromocao_newsletter(bloco)
                and any(n in chaves for n in _numeros(bloco))
            ):
                if tamanho + len(bloco) > limite and escolhidos:
                    break
                vistos.add(bloco)
                escolhidos.append(bloco)
                tamanho += len(bloco) + 2
    return "\n\n".join(escolhidos)


_INICIOS_FRASE_NAO_ENTIDADE = frozenset({
    "looking", "meanwhile", "however", "according", "further", "beyond", "overall", "still",
    "despite", "although", "while", "after", "before", "during", "within", "across", "around",
    "another", "several", "nearly", "almost", "first", "second", "third", "today", "yesterday",
    "segundo", "enquanto", "apesar", "durante", "além", "alem", "ainda", "outro", "outra",
    "outros", "outras", "nesta", "neste", "nessa", "nesse", "após", "apos", "antes", "agora",
})
_STOPWORDS_ADERENCIA_MERGE = frozenset({
    "looking", "further", "ahead", "expected", "defined", "specific", "ranging", "years",
    "months", "weeks", "first", "second", "third", "other", "their", "about", "which", "would",
    "could", "should", "after", "before", "during", "across", "under", "between", "through",
    "number", "numbers", "million", "billion", "percent", "durante", "sobre", "entre", "ainda",
    "segundo", "outros", "outras", "apenas", "contra", "foram", "sendo", "mesmo", "mesma",
    "milhoes", "bilhoes", "esperado", "previsto", "proximos", "proximas",
})
_RE_SECAO_CONTAINER_LIVRE_MERGE = re.compile(
    r"^(?:giro|quick\s+(?:picks|takes|hits)|highlights|tour\s+de\s+manchetes|notas\s+(?:curtas|r[áa]pidas)|"
    r"fechamento\s+de\s+mercado|markets|big\s+picture|panorama|a\s+year\s+in\s+numbers|by\s+the\s+numbers|"
    r"em\s+n[úu]meros|agenda|resultados)\b",
    re.I,
)


_DOMINIOS_TEMATICOS_MERGE = {
    "cyber_tech": frozenset({
        "smartphone", "smartphones", "dispositivo", "dispositivos", "aparelho", "aparelhos",
        "vulnerabilidade", "vulnerabilidades", "patch", "patches", "alerta", "alertas",
        "seguranca", "cibernetica", "malware", "ransomware", "software", "sistema", "sistemas",
        "servidor", "servidores", "codigo", "hacker", "hackers", "cyber", "device", "devices",
    }),
    "politica_governo": frozenset({
        "government", "minister", "parliament", "ottawa", "tariff", "tariffs", "diplomatic",
        "allies", "senate", "congress", "federal", "governo", "ministro", "congresso",
        "senado", "camara", "supremo", "orcamento", "emendas", "presidente", "eleicao",
    }),
    "economia_mercado": frozenset({
        "inflacao", "juros", "selic", "mercado", "acoes", "bolsa", "receita", "lucro",
        "divida", "fiscal", "banco", "rates", "inflation", "stocks", "revenue", "treasury",
    }),
    "lifestyle_turismo": frozenset({
        "wellness", "travel", "tourism", "retreats", "longevity", "nocturnal", "vacation",
        "hospitality", "turismo", "viagem", "viagens", "retiro", "hotelaria", "gastronomia",
    }),
}


def _extrair_assinatura_tematica_merge(texto):
    """Extrai entidades nomeadas, radicais substantivos e clusters de domínio para validar aderência de parágrafo."""
    from .consolidacao import _sem_acento_consolidacao

    bruto = re.sub(r"[*_`\"'“”‘’]", " ", str(texto or ""))
    # Ignora a primeira palavra de cada frase ao detectar nomes próprios simples para não capturar inícios comuns ('Um', 'O', 'A').
    sem_inicios = re.sub(r"(?:^|(?<=[.!?]\s)|(?<=\n))[A-ZÀ-Ý][a-zà-ÿ]+\b", " ", bruto)
    entidades = set()
    for m in re.finditer(r"\b([A-ZÀ-Ý][a-zà-ÿ]{2,}(?:\s+[A-ZÀ-Ý][a-zà-ÿ]{2,})*)\b", sem_inicios):
        cand = _sem_acento_consolidacao(m.group(1)).lower().strip()
        prim = cand.split()[0] if cand else ""
        if len(cand) >= 4 and prim not in _INICIOS_FRASE_NAO_ENTIDADE:
            entidades.add(cand)
    norm = _sem_acento_consolidacao(bruto).lower()
    palavras = [w for w in re.findall(r"[a-z]{5,}", norm) if w not in _STOPWORDS_ADERENCIA_MERGE]
    stems = {w[:5] for w in palavras}
    pals_set = set(re.findall(r"[a-z]{4,}", norm))
    dominios = {dom for dom, vocab in _DOMINIOS_TEMATICOS_MERGE.items() if pals_set & vocab}
    return entidades, stems, dominios


def _bloco_aderente_a_secao_existente(titulo_secao, linhas_secao_orig, bloco_novo):
    """Bloqueia colagem de parágrafos órfãos sem relação temática (ex.: 'wellness travel trends' sob 'Mark Carney')."""
    try:
        b_limpo = (bloco_novo or "").strip()
        if not b_limpo:
            return False
        if _eh_trecho_autopromocao_newsletter(b_limpo):
            return False
        if _RE_SECAO_CONTAINER_LIVRE_MERGE.match((titulo_secao or "").strip()):
            return True
        if b_limpo.startswith("#") or re.match(r"^\s*(?:[-*•]|\d+[.)]|>)\s+", b_limpo):
            return True
        corpo_orig = "\n".join(
            ln for ln in (linhas_secao_orig or [])[1:]
            if ln.strip() and not ln.lstrip().startswith(">")
        )
        base_sec = f"{titulo_secao or ''}\n{corpo_orig}".strip()
        ents_sec, stems_sec, doms_sec = _extrair_assinatura_tematica_merge(base_sec)
        ents_blk, stems_blk, doms_blk = _extrair_assinatura_tematica_merge(b_limpo)
        if not stems_sec and not ents_sec:
            return True
        if (ents_sec & ents_blk) or (stems_sec & stems_blk) or (doms_sec & doms_blk):
            return True
        # Se nem a seção nem o parágrafo citam entidades próprias conflitantes e não pertencem a domínios opostos, preserva.
        if not ents_sec and not ents_blk and not (doms_sec and doms_blk and not (doms_sec & doms_blk)):
            return True
        logger.info(
            f"[Integridade] Parágrafo sem aderência temática bloqueado em '## {titulo_secao}': "
            f"{b_limpo[:95]}..."
        )
        return False
    except Exception:
        return True


def _filtrar_paragrafos_intrusos_secao_recuperada(secao_orig, secao_rec):
    """Remove de `secao_rec` parágrafos novos sem aderência temática à seção original nem na própria resposta `full_doc`."""
    tit_orig = secao_orig.get("titulo") or ""
    if _RE_SECAO_CONTAINER_LIVRE_MERGE.match(tit_orig.strip()):
        return secao_rec
    corpo_orig = "\n".join(_sem_rabo(secao_orig["linhas"][1:])).strip()
    paras_orig = [p.strip() for p in re.split(r"\n{2,}", corpo_orig) if p.strip()]
    toks_orig_por_p = [_tokens_simples_merge(p) for p in paras_orig if p]

    cab_rec = secao_rec["linhas"][0]
    corpo_rec_lns = _sem_rabo(secao_rec["linhas"][1:])
    rabo_rec = secao_rec["linhas"][1 + len(corpo_rec_lns):]
    paras_rec = [p.strip() for p in re.split(r"\n{2,}", "\n".join(corpo_rec_lns).strip()) if p.strip()]
    mantidos = []
    alterou = False
    for p in paras_rec:
        if _eh_trecho_autopromocao_newsletter(p):
            alterou = True
            continue
        eh_prosa = not p.startswith("#") and not re.match(r"^\s*(?:[-*•]|\d+[.)]|>)\s+", p)
        if not eh_prosa:
            mantidos.append(p)
            continue
        toks_p = _tokens_simples_merge(p)
        ja_existia = any(
            (len(toks_p & t_old) / max(1, min(len(toks_p), len(t_old)))) >= 0.35
            for t_old in toks_orig_por_p
            if t_old and toks_p
        )
        if ja_existia or _bloco_aderente_a_secao_existente(tit_orig, secao_orig["linhas"], p):
            mantidos.append(p)
        else:
            alterou = True
    if not alterou or not mantidos:
        return secao_rec
    novas_linhas = [cab_rec, ""] + "\n\n".join(mantidos).split("\n") + rabo_rec
    return {"titulo": secao_rec["titulo"], "linhas": novas_linhas}


def _tokens_simples_merge(texto):
    limpo = re.sub(r"[*_`\"'“”‘’]", "", (texto or "").lower())
    return {w for w in re.findall(r"[a-záéíóúâêôãõç0-9]{4,}", limpo)}


def _mesclar_blocos_sem_duplicar_paragrafo(linhas_secao, blocos_novos):
    """Mescla blocos restaurados numa seção existente sem duplicar parágrafos quase idênticos nem perder números."""
    cabecalho = linhas_secao[0]
    corpo_atual = "\n".join(_sem_rabo(linhas_secao[1:])).strip()
    existentes = [p.strip() for p in re.split(r"\n{2,}", corpo_atual) if p.strip()]

    for b in blocos_novos:
        b_limpo = b.strip()
        if not b_limpo:
            continue
        eh_prosa_b = not b_limpo.startswith("#") and not re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", b_limpo)
        toks_b = _tokens_simples_merge(b_limpo)
        nums_b = set(_numeros(b_limpo))
        idx_parecido = None
        if eh_prosa_b and len(toks_b) >= 8:
            for k, p_old in enumerate(existentes):
                eh_prosa_old = not p_old.startswith("#") and not re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", p_old)
                if not eh_prosa_old:
                    continue
                toks_old = _tokens_simples_merge(p_old)
                if len(toks_old) < 8:
                    continue
                inter = len(toks_b & toks_old)
                if inter / min(len(toks_b), len(toks_old)) >= 0.50:
                    idx_parecido = k
                    break
        if idx_parecido is None:
            existentes.append(b_limpo)
            continue

        p_old = existentes[idx_parecido]
        nums_old = set(_numeros(p_old))
        extras_nums = nums_b - nums_old
        if not extras_nums:
            continue
        if nums_old <= nums_b:
            existentes[idx_parecido] = b_limpo
        else:
            # Extrai somente as frases de `b` que trazem os números faltantes, sem repetir o parágrafo inteiro
            frases = [f.strip() for f in re.split(r"(?<=[.!?])\s+", b_limpo) if f.strip()]
            frases_novas = [f for f in frases if set(_numeros(f)) & extras_nums]
            if frases_novas:
                existentes[idx_parecido] = f"{p_old.rstrip()} {' '.join(frases_novas)}"
            else:
                existentes.append(b_limpo)

    return [cabecalho, ""] + "\n\n".join(existentes).split("\n")


def _mesclar_secoes_recuperadas(md, recuperado, full_doc):
    """Mescla seções restauradas pela IA no documento sem duplicar notícias nem apagar o bloco final."""
    pre_orig, secs_orig = dividir_secoes(md)
    corpos = [s for s in secs_orig if _eh_secao_noticia(s)]
    finais = [s for s in secs_orig if not _eh_secao_noticia(s)]

    pre_rec, secs_rec = dividir_secoes(recuperado)
    indice_corpos = {_norm_titulo(s["titulo"]): i for i, s in enumerate(corpos)}
    if full_doc and pre_rec and pre_rec[0].strip().startswith("# "):
        pre = pre_rec
        corpos_rec = []
        for s_r in secs_rec:
            if not _eh_secao_noticia(s_r):
                continue
            idx_o = _indice_secao_correspondente(s_r["titulo"], corpos, indice_corpos)
            if idx_o is not None:
                s_r = _filtrar_paragrafos_intrusos_secao_recuperada(corpos[idx_o], s_r)
            corpos_rec.append(s_r)
        finais_rec = [s for s in secs_rec if not _eh_secao_noticia(s)]
        return juntar_secoes(pre, (corpos_rec or corpos) + (finais_rec or finais))

    for s_rec in secs_rec:
        if not _eh_secao_noticia(s_rec):
            continue
        chave = _norm_titulo(s_rec["titulo"])
        idx = _indice_secao_correspondente(s_rec["titulo"], corpos, indice_corpos)
        if idx is not None:
            s_rec_filtrado = _filtrar_paragrafos_intrusos_secao_recuperada(corpos[idx], s_rec)
            txt_rec = "\n".join(s_rec_filtrado["linhas"])
            txt_old = "\n".join(corpos[idx]["linhas"])
            nums_rec = _numeros(txt_rec)
            nums_old = _numeros(txt_old)
            if set(nums_old) <= set(nums_rec) and len(txt_rec) >= len(txt_old) * 0.85:
                corpos[idx] = s_rec_filtrado
            elif set(nums_rec) - set(nums_old):
                # Em documentos longos (>8,5 KB), a IA costuma devolver apenas o trecho/parágrafo omitido da seção.
                corpo_old_norm = " ".join(txt_old.lower().split())
                blocos_novos = [
                    b.strip()
                    for b in re.split(r"\n{2,}", "\n".join(s_rec_filtrado["linhas"][1:]).strip())
                    if b.strip()
                    and " ".join(b.lower().split()) not in corpo_old_norm
                    and _bloco_aderente_a_secao_existente(corpos[idx]["titulo"], corpos[idx]["linhas"], b)
                ]
                if blocos_novos:
                    corpos[idx]["linhas"] = _mesclar_blocos_sem_duplicar_paragrafo(corpos[idx]["linhas"], blocos_novos)
        else:
            indice_corpos[chave] = len(corpos)
            corpos.append(s_rec)
    return juntar_secoes(pre_orig, corpos + finais)


def _resumir_recuperacao_integridade(
    md_antes, md_depois, entrada, pct_antes, faltantes_antes, pct_pautas_antes=100, pct_pautas_depois=100
):
    pct_depois, presentes_depois, faltantes_depois, _, _ = _analisar_integridade(entrada, md_depois)
    total_in = len(presentes_depois) + len(faltantes_depois)
    nums_recuperados = [bruto for norm, bruto in faltantes_antes.items() if norm not in faltantes_depois]

    corpos_antes = [s for s in dividir_secoes(md_antes)[1] if _eh_secao_noticia(s)]
    corpos_depois = [s for s in dividir_secoes(md_depois)[1] if _eh_secao_noticia(s)]
    idx_antes = {_norm_titulo(s["titulo"]): i for i, s in enumerate(corpos_antes)}
    novas_secoes, completadas = [], []
    for s_dep in corpos_depois:
        idx = _indice_secao_correspondente(s_dep["titulo"], corpos_antes, idx_antes)
        if idx is None:
            novas_secoes.append(s_dep["titulo"])
            continue
        txt_a = "\n".join(corpos_antes[idx]["linhas"])
        txt_d = "\n".join(s_dep["linhas"])
        if (set(_numeros(txt_d)) - set(_numeros(txt_a))) or len(txt_d) > len(txt_a) + 20:
            completadas.append(s_dep["titulo"])

    partes = []
    if pct_depois > pct_antes or faltantes_antes:
        partes.append(f"preservação subiu de {pct_antes}% para {pct_depois}% ({len(presentes_depois)}/{total_in})")
    if pct_pautas_depois > pct_pautas_antes:
        partes.append(f"cobertura de pautas subiu de {pct_pautas_antes}% para {pct_pautas_depois}%")
    if nums_recuperados:
        partes.append(f"+{len(nums_recuperados)} número(s) restaurado(s) ({_amostra(nums_recuperados, 6, aspas=False)})")
    if novas_secoes:
        partes.append(f"seção(ões) adicionada(s): {_amostra(novas_secoes, 2)}")
    if completadas:
        partes.append(f"completada(s): {_amostra(completadas, 2)}")
    return " · ".join(partes) or f"preservação em {pct_depois}%", faltantes_depois


_TOKEN_APENAS_RUIDO = "[APENAS_RUIDO_DESCARTADO]"


def _extrair_motivo_apenas_ruido(resposta):
    """Retorna o motivo curto se a IA sinalizou `_TOKEN_APENAS_RUIDO`, ou None caso contrário."""
    if not resposta or _TOKEN_APENAS_RUIDO not in resposta.upper():
        return None
    m = re.search(r"\[APENAS_RUIDO_DESCARTADO\]\s*(.*)", resposta, re.I)
    motivo = (m.group(1).strip() if m else "").splitlines()[0].strip(" :-–—") if m and m.group(1).strip() else ""
    return motivo[:100]


def _reparar_integridade_com_ia(md, entrada, idioma, reparar, contexto_edicao_anterior=""):
    """Tenta recuperar com IA notícias/pautas e números omitidos ou confirmar se os ausentes são apenas ruído.

    Retorna `(md_novo, pct_antes, pct_depois, status_rep, detalhe, faltantes_depois)` onde `status_rep` é:
    - `"restaurado"`: novos fatos/números/pautas foram restaurados com melhoria mensurável;
    - `"apenas_ruido"`: a IA confirmou que todos os trechos ausentes eram apenas publicidade/ruído descartado;
    - `"sem_mudanca"`: não foi possível melhorar nem confirmar descarte seguro.
    """
    pct_antes, _, faltantes, proporcao_antes, entrada_limpa = _analisar_integridade(entrada, md)
    pct_pautas_antes, pautas_verif, pautas_omitidas = checar_cobertura_pautas(entrada, md)
    pautas_relevantes = (
        pautas_omitidas if (len(pautas_verif) >= 3 and pct_pautas_antes < 80 and len(pautas_omitidas) >= 2) else []
    )
    trechos = _trechos_para_integridade(entrada_limpa, faltantes, pautas_omitidas=pautas_relevantes)
    if not trechos:
        return md, pct_antes, pct_antes, "sem_mudanca", "", faltantes

    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    if eh_en:
        lista_ausentes = ", ".join(list(faltantes.values())[:10])
        alvo_msg = (
            f"source numbers/facts and/or stories missing from the draft ({lista_ausentes})"
            if lista_ausentes
            else f"{len(pautas_relevantes)} possibly omitted editorial story/stories from the source"
        )
        regra_anterior = (
            " NEVER restore repeated news stories or figures already covered in the prior edition "
            "listed under <prior_edition_covered>."
            if contexto_edicao_anterior
            else ""
        )
        alvo_ruido = (
            "strictly ads, coupons, commercial offers, clickbait, disposable footer promos, or stories already covered in the prior edition"
            if contexto_edicao_anterior
            else "strictly ads, coupons, commercial offers, clickbait, or disposable footer promos"
        )
        regra_ruido_descartado = (
            " Output MUST be 100% English — NEVER write, translate, or inject Portuguese text. "
            "NEVER bold standalone numbers or percentages (e.g. write 404, 70%, 2026 in plain text, NOT **404**). "
            "NEVER attach generic category labels like `(Company)`, `(Union)`, `(Team)`, or `(YouTube Channel)`. "
            "NEVER restore ads, sponsorships, discount coupons, giveaways, subscription pitches (`Peak Premium`), "
            "shopping guides, orphan links, or mailing addresses."
            + regra_anterior
            + f" If ALL missing excerpts/numbers in <source_excerpts> are {alvo_ruido} "
            "(with zero omitted editorial journalism), "
            f"reply ONLY with: `{_TOKEN_APENAS_RUIDO} <short 1-line reason>`."
        )
        bloco_anterior = (
            f"\n\n<prior_edition_covered>\n{contexto_edicao_anterior}\n</prior_edition_covered>"
            if contexto_edicao_anterior
            else ""
        )
        full_doc = len(md) <= 8500
        if full_doc:
            instrucao = (
                f"Quality check detected possible omission of {alvo_msg}. Compare <current_draft> with <source_excerpts> "
                "and return the COMPLETE Markdown restoring ONLY the missing editorial facts, stories, and numbers "
                "(merging into existing `##` sections when on the same topic, or adding a standalone `##` section), "
                "keeping a clean podcast script format (`# Month DD, YYYY`, `##` sections, narrative bullets instead of tables, "
                "no raw URLs, no reader polls or listener feedback)." + regra_ruido_descartado
            )
            conteudo = f"<current_draft>\n{md}\n</current_draft>\n\n<source_excerpts>\n{trechos}\n</source_excerpts>{bloco_anterior}"
        else:
            titulos_atuais = "\n".join(f"- {s['titulo']}" for s in dividir_secoes(md)[1] if _eh_secao_noticia(s))
            instrucao = (
                f"Quality check detected possible omission of {alvo_msg}. Based on <source_excerpts>, write ONLY the "
                "`##` sections containing omitted editorial facts/numbers/stories (reusing the exact `##` heading if already "
                "listed under <extracted_headings>, or creating the missing `##` heading), in clean 100% English podcast format "
                "(no raw URLs, no Markdown tables)." + regra_ruido_descartado
            )
            conteudo = (
                f"<extracted_headings>\n{titulos_atuais}\n</extracted_headings>\n\n"
                f"<source_excerpts>\n{trechos}\n</source_excerpts>{bloco_anterior}"
            )
    else:
        lista_ausentes = ", ".join(list(faltantes.values())[:10])
        alvo_msg = (
            f"dados/números e/ou pautas da fonte original (ausentes: {lista_ausentes})"
            if lista_ausentes
            else f"{len(pautas_relevantes)} pauta(s) editorial(is) da fonte original possivelmente omitida(s)"
        )
        regra_anterior = (
            " NUNCA restaure notícias ou números de pautas repetidas que já foram cobertas na edição anterior "
            "listada em <edicao_anterior_ja_coberta>."
            if contexto_edicao_anterior
            else ""
        )
        alvo_ruido = (
            "exclusivamente publicidade, cupom, oferta comercial, clickbait, rodapé descartável ou pauta repetida "
            "já coberta na edição anterior"
            if contexto_edicao_anterior
            else "exclusivamente publicidade, cupom, oferta comercial, clickbait ou rodapé descartável"
        )
        regra_ruido_descartado = (
            " NUNCA coloque números ou percentuais isolados em negrito (escreva 404, 70%, 2026 em texto simples, NUNCA **404**). "
            "NUNCA restaure anúncios, patrocínios, cupons de desconto, taxas promocionais de marcas "
            "(ex.: ARQ, investback), sorteios de iPhone, planos de assinatura (ex.: Peak Premium), promoções/guia de "
            "compras (ex.: Black Friday), links órfãos/clickbait, mídia kit ou endereços postais."
            + regra_anterior
            + f" Se TODOS os trechos/números ausentes em <trechos_fonte> forem {alvo_ruido} "
            f"(sem nenhuma informação jornalística inédita omitida), "
            f"responda APENAS com: `{_TOKEN_APENAS_RUIDO} <motivo curto em 1 linha>`."
        )
        bloco_anterior = (
            f"\n\n<edicao_anterior_ja_coberta>\n{contexto_edicao_anterior}\n</edicao_anterior_ja_coberta>"
            if contexto_edicao_anterior
            else ""
        )
        full_doc = len(md) <= 8500
        if full_doc:
            instrucao = (
                f"A dupla verificação detectou possível omissão de {alvo_msg}. Compare o RASCUNHO ATUAL com os "
                "TRECHOS DA FONTE e devolva o Markdown COMPLETO restaurando apenas os fatos, pautas e números editoriais "
                "faltantes (concatenando em seções existentes se tratarem do mesmo assunto, ou criando nova seção ##), "
                "mantendo o formato limpo de roteiro (título #, seções ##, tópicos em vez de tabelas, sem URLs e sem "
                "adicionar enquetes ou blocos de audiência)." + regra_ruido_descartado
            )
            conteudo = f"<rascunho_atual>\n{md}\n</rascunho_atual>\n\n<trechos_fonte>\n{trechos}\n</trechos_fonte>{bloco_anterior}"
        else:
            titulos_atuais = "\n".join(f"- {s['titulo']}" for s in dividir_secoes(md)[1] if _eh_secao_noticia(s))
            instrucao = (
                f"A dupla verificação detectou possível omissão de {alvo_msg}. Com base nos TRECHOS DA FONTE, escreva SOMENTE "
                "as seções ## que contêm os fatos/números/pautas editoriais omitidos (mantendo o mesmo título ## exato "
                "se já existir na pauta para complementar o trecho faltante, ou criando a seção ## omitida), em formato limpo "
                "para podcast (sem URLs nem tabelas)." + regra_ruido_descartado
            )
            conteudo = (
                f"<titulos_ja_extraidos>\n{titulos_atuais}\n</titulos_ja_extraidos>\n\n"
                f"<trechos_fonte>\n{trechos}\n</trechos_fonte>{bloco_anterior}"
            )

    try:
        resposta = reparar(conteudo, instrucao)
    except Exception:
        return md, pct_antes, pct_antes, "sem_mudanca", "", faltantes
    if not resposta:
        return md, pct_antes, pct_antes, "sem_mudanca", "", faltantes

    motivo_ruido = _extrair_motivo_apenas_ruido(resposta)
    if motivo_ruido is not None:
        pauta_ok = bool(contexto_edicao_anterior) or len(pautas_verif) < 3 or pct_pautas_antes >= 70
        cobertura_editorial_ok = bool(contexto_edicao_anterior) or pct_antes >= 50 or (proporcao_antes >= 40 and pauta_ok)
        if contar_noticias(md) >= 1 and cobertura_editorial_ok and pauta_ok:
            rotulo_descarte = (
                "publicidade/ruído ou repetição da edição anterior"
                if contexto_edicao_anterior
                else "publicidade/ruído descartado"
            )
            det_ruido = (
                f"confirmado pela IA que os ausentes eram apenas {rotulo_descarte} ({motivo_ruido})"
                if motivo_ruido
                else f"confirmado pela IA que os ausentes eram apenas {rotulo_descarte}"
            )
            return md, pct_antes, pct_antes, "apenas_ruido", det_ruido, faltantes
        return md, pct_antes, pct_antes, "sem_mudanca", "", faltantes

    resposta = _higienizar_candidato(resposta, idioma)
    cand = _mesclar_secoes_recuperadas(md, resposta, full_doc=full_doc)
    cand = _higienizar_candidato(cand, idioma)
    if contar_noticias(cand) < contar_noticias(md) or len(cand) < len(md) * 0.85:
        return md, pct_antes, pct_antes, "sem_mudanca", "", faltantes

    pct_depois, _, _, _, _ = _analisar_integridade(entrada, cand)
    pct_pautas_depois, _, _ = checar_cobertura_pautas(entrada, cand)
    melhorou_num = pct_depois > pct_antes
    melhorou_pauta = pct_pautas_depois > pct_pautas_antes and pct_depois >= pct_antes
    if not (melhorou_num or melhorou_pauta):
        return md, pct_antes, pct_antes, "sem_mudanca", "", faltantes

    det_rec, faltantes_depois = _resumir_recuperacao_integridade(
        md,
        cand,
        entrada,
        pct_antes,
        faltantes,
        pct_pautas_antes=pct_pautas_antes,
        pct_pautas_depois=pct_pautas_depois,
    )
    return cand, pct_antes, pct_depois, "restaurado", det_rec, faltantes_depois


# --- Auditoria estrutural e comercial (2ª passagem compacta em JSON) ---------

PROMPT_AUDITORIA_ESTRUTURAL = {
    "pt": (
        "Você é o revisor estrutural do Espelho Mágico. Recebeu o índice resumido das seções `##` "
        "de uma edição que passou por fatiamento de blocos ou modelo de fallback. "
        "Analise APENAS defeitos estruturais claros e responda EXCLUSIVAMENTE com um JSON válido "
        "(sem markdown, sem explicações) no formato:\n"
        '{"anexar_ao_anterior": [4], "agrupar_mesmo_tema": [{"principal": 1, "subtopicos": [5, 8]}], '
        '"remover_secoes_comerciais": [1], "promover_subtitulos": [{"secao": 6, "subtitulo": "Título"}]}\n\n'
        "Regras estritas:\n"
        "1. `anexar_ao_anterior`: liste o número da seção SOMENTE quando ela for claramente continuação/subtópico "
        "da seção imediatamente anterior (ex.: 'No Brasil, a lógica é parecida' logo após previdência global, "
        "'Como Ativar o Portal Temporal' logo após o guia do portal, 'Motivos pelos quais ligações continuam...' logo após bloqueio de chamadas, "
        "ou notas soltas que claramente continuam um 'Tour de Manchetes' acima). NUNCA junte duas notícias distintas "
        "que tenham manchetes e fatos próprios (ex.: não anexe uma notícia própria de jogo/filme sob outra notícia do mesmo estúdio).\n"
        "2. `agrupar_mesmo_tema`: liste `{\"principal\": N, \"subtopicos\": [M, ...]}` SOMENTE quando matérias "
        "distantes no arquivo tratam do MESMO assunto, filme, jogo, clube, pessoa ou empresa (ex.: duas matérias sobre "
        "o mesmo filme/jogo/personalidade em partes diferentes do texto). NUNCA agrupe obras distintas.\n"
        "3. `remover_secoes_comerciais`: liste o número da seção SOMENTE quando ela for 100% propaganda, cupom, oferta de Black Friday "
        "ou publieditorial puro sem fato jornalístico específico (ex.: 'Cupom NordVPN', 'O que a NordVPN protege', ou texto promocional "
        "genérico sobre benefícios de previdência privada/produto financeiro mesmo sem o nome da marca). "
        "NUNCA remova notícias reais de tecnologia, negócios ou estudos patrocinados com dados/pesquisa concretos.\n"
        "4. `promover_subtitulos`: liste `{\"secao\": N, \"subtitulo\": \"...\"}` SOMENTE quando um subtítulo `###` "
        "dentro da seção N for na verdade uma notícia completamente diferente e independente que ficou aninhada por engano "
        "(NUNCA promova subtítulos `###` de seções contêiner como 'Fechamento de Mercado', 'Big Picture' ou 'Giro de Notícias').\n"
        "Se tudo estiver correto, retorne listas vazias: "
        '{"anexar_ao_anterior": [], "agrupar_mesmo_tema": [], "remover_secoes_comerciais": [], "promover_subtitulos": []}.'
    ),
    "en": (
        "You are the structural editor for Espelho Mágico. Output MUST be 100% English (NEVER output Portuguese). "
        "You received a compact outline of `##` sections "
        "from an edition that was chunk-split or processed by a fallback model. "
        "Identify ONLY clear structural defects and reply EXCLUSIVELY with valid JSON (no markdown fences, no commentary):\n"
        '{"anexar_ao_anterior": [4], "agrupar_mesmo_tema": [{"principal": 1, "subtopicos": [5, 8]}], '
        '"remover_secoes_comerciais": [1], "promover_subtitulos": [{"secao": 6, "subtitulo": "Title"}]}\n\n'
        "Strict rules:\n"
        "1. `anexar_ao_anterior`: list a section number ONLY if it is unambiguously a continuation/subtopic of the immediately preceding section "
        "that got split across a chunk boundary. NEVER merge two distinct news stories.\n"
        "2. `agrupar_mesmo_tema`: list `{\"principal\": N, \"subtopicos\": [M, ...]}` ONLY when non-adjacent sections cover the EXACT SAME "
        "topic, movie, game, team, person, or company. NEVER merge distinct works.\n"
        "3. `remover_secoes_comerciais`: list a section number ONLY if it is 100% pure ad, affiliate coupon, Black Friday offer, or sponsored pitch "
        "with zero independent journalism. NEVER remove real business/tech news or studies with real research data.\n"
        "4. `promover_subtitulos`: list `{\"secao\": N, \"subtitulo\": \"...\"}` ONLY if a `###` subheading inside section N "
        "is actually a completely unrelated news story mistakenly nested there (NEVER promote `###` children of intentional "
        "container sections like 'Big Picture', 'Markets', 'News Briefs' or 'Radar' that would leave the parent `##` empty).\n"
        "If everything looks clean, return empty lists: "
        '{"anexar_ao_anterior": [], "agrupar_mesmo_tema": [], "remover_secoes_comerciais": [], "promover_subtitulos": []}.'
    ),
}


def _eh_secao_auditavel(secao):
    if not _eh_secao_noticia(secao):
        return False
    return not (secao["titulo"] or "").strip().upper().startswith("RESULTADOS")


def _montar_indice_auditoria(secoes):
    """Gera um índice compacto (título, início, fim e subtítulos ###) das seções editoriais."""
    auditaveis = [(idx, s) for idx, s in enumerate(secoes) if _eh_secao_auditavel(s)]
    linhas_out = []
    for num, (_, s) in enumerate(auditaveis, 1):
        corpo = [l.strip() for l in s["linhas"][1:] if l.strip() and l.strip() != "---"]
        h3s = [l[4:].strip() for l in corpo if l.startswith("### ")]
        prosa = [l for l in corpo if not l.startswith("#")]
        inicio = " ".join(prosa)[:220]
        fim = " ".join(prosa)[-180:] if len(" ".join(prosa)) > 240 else ""
        bloco = [f"[{num}] ## {s['titulo']}"]
        if h3s:
            bloco.append("  Subtítulos ###: " + " | ".join(h3s[:10]))
        if inicio:
            bloco.append(f"  Início: {inicio}")
        if fim:
            bloco.append(f"  Fim: ...{fim}")
        linhas_out.append("\n".join(bloco))
    return auditaveis, "\n\n".join(linhas_out)


def _extrair_json_auditoria(resposta):
    if not resposta:
        return None
    limpo = resposta.strip()
    m_cerca = re.match(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", limpo, re.S | re.I)
    if m_cerca:
        limpo = m_cerca.group(1).strip()
    m_obj = re.search(r"\{.*\}", limpo, re.S)
    if not m_obj:
        return None
    try:
        dados = json.loads(m_obj.group(0))
        return dados if isinstance(dados, dict) else None
    except Exception:
        return None


_RE_TITULO_CONTINUACAO = re.compile(
    r"^(?:no\s+brasil|como\s+|motivos?\s+|por\s+que\s+|o\s+que\s+|entenda\b|na\s+pr[aá]tica|"
    r"veja\b|confira\b|em\s+n[uú]meros|o\s+outro\s+lado|repercuss[aã]o|contexto|cen[aá]rio|"
    r"impacto|pr[oó]ximos\s+passos|a\s+l[oó]gica|detalhes|bastidores|mais\s+detalhes|"
    r"outros\s+destaques|e\s+agora|quanto\s+custa|onde\s+|quem\s+|quando\s+|"
    r"how\s+to\b|why\s+|what\s+|in\s+practice|the\s+bottom\s+line|our\s+take|context\b|"
    r"key\s+takeaways|more\s+details|what\s+happens\s+next)",
    re.I,
)
_RE_CONTAINER_PAI = re.compile(
    r"^(?:fechamento\s+de\s+mercado|markets|big\s+picture|panorama\s+geral|agenda\b)",
    re.I,
)
_RE_ABERTURA_CURIOSIDADE = re.compile(
    r"^(?:pensei\s+no\s+chuveiro|hoje\s+eu\s+aprendi)\b",
    re.I,
)
_RE_QUADRO_INDEPENDENTE = re.compile(
    r"^(?:curiosidade\s+do\s+dia|quiz(?:\s+do\s+dia)?|game\s+do\b|drop\s+the\s+pin|aspas\s+do\s+dia|quote\s+of\s+the\s+day)\b",
    re.I,
)
_ANCORAS_GENERICAS_ANEXACAO = {
    "brasi", "mundo", "global", "estad", "unido", "eua", "usa", "gover", "empre", "pesqu",
    "estudo", "dados", "relat", "segund", "novos", "novas", "maior", "menor", "melho",
    "telon", "cinem", "filme", "serie", "estre", "tempo", "tempor", "lanca", "netfl",
    "disne", "prime", "strea", "elenc", "diret", "perso", "trail", "prota", "histo",
    "merca", "finan", "negoc", "milho", "bilho", "trilh", "grupo", "compa", "clien",
    "servi", "valor", "recei", "custo", "preju", "lucro", "acion", "inves", "dolar",
    "reais", "quase", "novem", "dezem", "hoje", "agora", "contr", "pesso", "milha",
    "rotte", "tomat", "metac", "aprov", "criti",
    "2024", "2025", "2026", "2027", "2028", "2030",
}


def _sec_eh_lista_bullets_giro(sec):
    """Retorna True se a seção for predominantemente lista de bullets curtos (continuação de Giro)."""
    linhas_corpo = [l.strip() for l in (sec.get("linhas") or [])[1:] if l.strip() and l.strip() != "---"]
    if not linhas_corpo:
        return False
    bullets = sum(1 for l in linhas_corpo if _RE_BULLET.match(l))
    prosa_longa = sum(
        1 for l in linhas_corpo
        if not _RE_BULLET.match(l) and not l.startswith("#") and len(l) >= 90
    )
    return bullets >= 2 and prosa_longa == 0


_RE_EVENTO_PREMIACAO_INDEPENDENTE = re.compile(
    r"\b(?:bafta|oscar|globo\s+de\s+ouro|golden\s+globe|emmy|grammy|the\s+game\s+awards|comic[\s-]?con|cannes|sundance)\b",
    re.I,
)
_STOPWORDS_TITULO_ANEXACAO = {
    "filme", "filmes", "serie", "series", "parte", "novo", "nova", "novos", "novas",
    "universo", "mundo", "jogo", "jogos", "games", "sobre", "para", "como", "com", "sem",
    "mais", "apos", "entre", "contra", "oficial", "trailer", "teaser", "versao",
    "primeira", "primeiro", "segunda", "terceira", "temporada", "producao", "orcamento",
    "atualizacao", "detalhes", "bastidores", "rumores", "trilha", "sonora", "tema",
    "principal", "papel", "vilao", "marca", "unidades", "vendidas", "correcoes",
    "missoes", "graficos", "participacoes", "especiais", "lancamento", "estreia",
    "cinemas", "brasileiros", "way", "sword", "the", "and", "for", "of",
    "mockbuster", "pega", "carona", "marvel", "studios", "netflix", "disney", "prime",
    "warner", "paramount", "sony", "hbo", "capcom", "rockstar", "blizzard",
    "indicados", "awards", "anunciados",
}
_RE_FRANQUIA_CURTA_ANEX = re.compile(
    r"\b(gta(?:\s+vi|\s+5|\s+6)?|a24|007|x-?men|f1|nba|nfl|ufc|ps5|xbox|mcu)\b",
    re.I,
)


def _ancoras_entidade_titulo(titulo):
    """Extrai âncoras normalizadas de obra/franquia a partir de um título `##`."""
    if not titulo:
        return set()
    norm = _sem_acento(_limpar_md_pauta(titulo))
    ancoras = set()
    for m_hif in re.finditer(r"\b[a-z0-9]+(?:-[a-z0-9]+)+\b", norm):
        termo = m_hif.group(0)
        if len(termo) >= 4:
            ancoras.add(termo)
            sem_hif = termo.replace("-", "")
            if len(sem_hif) >= 4:
                ancoras.add(sem_hif)
    for m_fr in _RE_FRANQUIA_CURTA_ANEX.finditer(norm):
        fr = re.sub(r"\s+", " ", m_fr.group(1).strip())
        if fr:
            ancoras.add(fr)
            if fr.startswith("gta "):
                ancoras.add("gta")
            if "-" in fr:
                ancoras.add(fr.replace("-", ""))
    for tok in re.findall(r"[a-z0-9]+", norm):
        if len(tok) < 4 or tok.isdigit():
            continue
        if tok in _STOPWORDS_TITULO_ANEXACAO or tok in _STOPWORDS_PAUTA:
            continue
        ancoras.add(tok)
    return ancoras


def _texto_contem_ancora(texto_norm, ancoras):
    """Verifica se `texto_norm` (já sem acento e minúsculo) cita alguma âncora forte."""
    if not texto_norm or not ancoras:
        return False
    for a in ancoras:
        if re.search(rf"\b{re.escape(a)}\b", texto_norm):
            return True
        if "-" in a and re.search(rf"\b{re.escape(a.replace('-', ''))}\b", texto_norm):
            return True
    return False


def _anexacao_faz_sentido(sec_prev, sec_cur, todas_secoes=None):
    """Guarda determinística contra alucinação em `anexar_ao_anterior` (ex.: Jensen Huang sob Strava)."""
    tit_cur = (sec_cur.get("titulo") or "").strip()
    tit_prev = (sec_prev.get("titulo") or "").strip()
    if _RE_ABERTURA_CURIOSIDADE.match(tit_prev):
        return False
    if _RE_QUADRO_INDEPENDENTE.match(tit_prev) or _RE_QUADRO_INDEPENDENTE.match(tit_cur):
        return False
    if _RE_EVENTO_PREMIACAO_INDEPENDENTE.search(tit_cur) and not _RE_EVENTO_PREMIACAO_INDEPENDENTE.search(tit_prev):
        return False

    txt_cur = "\n".join(sec_cur.get("linhas") or [])
    txt_cur_norm = _sem_acento(_limpar_md_pauta(txt_cur))
    anc_prev = _ancoras_entidade_titulo(tit_prev)

    # Se a subseção/seção candidata não menciona o pai e cita claramente obra rival presente como ## no documento, bloqueia.
    if todas_secoes and anc_prev and not _texto_contem_ancora(txt_cur_norm, anc_prev):
        for sec_outro in todas_secoes:
            if sec_outro is sec_prev or sec_outro is sec_cur:
                continue
            tit_outro = (sec_outro.get("titulo") or "").strip()
            if not tit_outro or (
                _RE_ABERTURA_CURIOSIDADE.match(tit_outro)
                or _RE_QUADRO_INDEPENDENTE.match(tit_outro)
                or _RE_CONTAINER_PAI.match(tit_outro)
                or _RE_SECAO_GIRO_TEASER.match(tit_outro)
                or _RE_AGENDA.match(tit_outro)
            ):
                continue
            anc_outro = _ancoras_entidade_titulo(tit_outro)
            if anc_outro and anc_outro.isdisjoint(anc_prev) and _texto_contem_ancora(txt_cur_norm, anc_outro):
                return False

    if _RE_TITULO_CONTINUACAO.match(tit_cur):
        return True
    if _RE_CONTAINER_PAI.match(tit_prev):
        return True
    if _RE_SECAO_GIRO_TEASER.match(tit_prev):
        return _sec_eh_lista_bullets_giro(sec_cur)

    txt_prev = "\n".join(sec_prev.get("linhas") or [])
    stems_prev, ents_prev = _ancoras_pauta(txt_prev)
    stems_cur, ents_cur = _ancoras_pauta(txt_cur)
    # Impede anexar uma notícia própria só porque a seção anterior mencionou seu tema de passagem no corpo.
    stems_tit_prev, ents_tit_prev = _ancoras_pauta(tit_prev)
    _, ents_tit_cur = _ancoras_pauta(tit_cur)
    ancoras_tit_prev = (
        {e for e in ents_tit_prev if e not in _ANCORAS_GENERICAS_ANEXACAO and not e.isdigit()}
        | {s for s in stems_tit_prev if s not in _ANCORAS_GENERICAS_ANEXACAO and len(s) >= 5}
    )
    ents_tit_cur_relev = {e for e in ents_tit_cur if e not in _ANCORAS_GENERICAS_ANEXACAO and not e.isdigit()}
    if ents_tit_cur_relev and ancoras_tit_prev and not (ancoras_tit_prev & (stems_cur | ents_cur)):
        return False

    stems_comuns = (stems_prev & stems_cur) - _ANCORAS_GENERICAS_ANEXACAO
    ents_comuns = {e for e in (ents_prev & ents_cur) if e not in _ANCORAS_GENERICAS_ANEXACAO and not e.isdigit()}
    if anc_prev and not _texto_contem_ancora(txt_cur_norm, anc_prev):
        return len(ents_comuns) >= 2 and not ents_tit_cur_relev
    return len(ents_comuns) >= 1 or len(stems_comuns) >= 3


def auditar_estrutura_com_ia_detalhado(md, idioma="pt", revisar=None):
    """Versão detalhada de `auditar_estrutura_com_ia`: retorna `(md_ajustado, acoes, titulos_promovidos)`."""
    if not revisar or not md or not md.strip():
        return md, [], []

    preambulo, secoes = dividir_secoes(md)
    auditaveis, indice_txt = _montar_indice_auditoria(secoes)
    tem_h3_auditavel = any(l.startswith("### ") for _, s in auditaveis for l in s["linhas"][1:])
    if (len(auditaveis) < 2 and not (len(auditaveis) == 1 and tem_h3_auditavel)) or not indice_txt:
        return md, [], []

    try:
        resposta = revisar(indice_txt, PROMPT_AUDITORIA_ESTRUTURAL.get(idioma, PROMPT_AUDITORIA_ESTRUTURAL["pt"]))
    except Exception:
        return md, [], []

    plano = _extrair_json_auditoria(resposta)
    if not plano:
        return md, [], []

    n_aud = len(auditaveis)
    mapa_num_para_idx = {num: idx for num, (idx, _) in enumerate(auditaveis, 1)}

    # 1) Valida e limita remoções comerciais (nunca apaga todas as notícias)
    remover_nums = []
    for x in plano.get("remover_secoes_comerciais") or []:
        if isinstance(x, int) and 1 <= x <= n_aud and x not in remover_nums:
            remover_nums.append(x)
    if len(remover_nums) >= n_aud:
        remover_nums = []
    indices_remover = {mapa_num_para_idx[x] for x in remover_nums}

    # 2) Valida anexações ao anterior (seções consecutivas na lista real e nenhuma removida)
    anexar_nums = sorted(
        {
            x
            for x in (plano.get("anexar_ao_anterior") or [])
            if isinstance(x, int) and 2 <= x <= n_aud
        },
        reverse=True,
    )

    # 3) Valida agrupamentos temáticos não-adjacentes (agrupar_mesmo_tema)
    agrupar_req = []
    for grupo in plano.get("agrupar_mesmo_tema") or []:
        if not isinstance(grupo, dict):
            continue
        princ = grupo.get("principal")
        subs_g = grupo.get("subtopicos") or []
        if isinstance(princ, int) and 1 <= princ <= n_aud and isinstance(subs_g, list):
            subs_validos = [x for x in subs_g if isinstance(x, int) and 1 <= x <= n_aud and x != princ]
            if subs_validos:
                agrupar_req.append((princ, subs_validos))

    # 4) Valida promoções de subtítulos ### para ##
    promover_req = []
    for item in plano.get("promover_subtitulos") or []:
        if not isinstance(item, dict):
            continue
        sec_num = item.get("secao")
        sub_tit = (item.get("subtitulo") or "").strip()
        if isinstance(sec_num, int) and 1 <= sec_num <= n_aud and sub_tit:
            promover_req.append((mapa_num_para_idx[sec_num], sub_tit))

    if not indices_remover and not anexar_nums and not agrupar_req and not promover_req:
        return md, [], []

    # Trabalha em cópia limpa das seções
    novas_secoes = [{"titulo": s["titulo"], "linhas": list(s["linhas"]), "_orig_idx": i} for i, s in enumerate(secoes)]
    acoes = []
    titulos_promovidos = []

    # A) Promover subtítulos ### independentes (antes de anexar/remover, usando _orig_idx)
    if promover_req:
        expandidas = []
        for s in novas_secoes:
            alvos = [sub for idx_o, sub in promover_req if idx_o == s["_orig_idx"]]
            if not alvos or s["_orig_idx"] in indices_remover:
                expandidas.append(s)
                continue
            alvos_norm = {_norm_titulo(a): a for a in alvos}
            pai = {"titulo": s["titulo"], "linhas": [], "_orig_idx": s["_orig_idx"]}
            promovidas = []
            alvo_atual = pai
            for linha in s["linhas"]:
                m_h3 = re.match(r"^###\s+(.+?)\s*$", linha)
                if m_h3:
                    if _norm_titulo(m_h3.group(1)) in alvos_norm:
                        novo_tit = m_h3.group(1).strip()
                        nova = {"titulo": novo_tit, "linhas": [f"## {novo_tit}"], "_orig_idx": None}
                        promovidas.append(nova)
                        alvo_atual = nova
                        acoes.append(f"subtítulo '{novo_tit[:45]}' promovido para '##'")
                        titulos_promovidos.append(novo_tit)
                        continue
                    # Outro ### não promovido pertence à seção pai original (não é roubado pela promovida!)
                    alvo_atual = pai
                alvo_atual["linhas"].append(linha)
            partes_split = [pai] + promovidas
            # Descarta a seção pai se ficou completamente vazia após promover todos os seus ### (ex.: ## Big Picture)
            for p_sec in partes_split:
                tem_corpo = any(
                    l.strip() and l.strip() != "---" and not _RE_H2.match(l)
                    for l in p_sec["linhas"]
                )
                if tem_corpo:
                    expandidas.append(p_sec)
        novas_secoes = expandidas

    # B) Anexar seções partidas ao ## imediatamente anterior (do maior índice para o menor)
    orig_para_pos = {s["_orig_idx"]: pos for pos, s in enumerate(novas_secoes) if s["_orig_idx"] is not None}
    for num in anexar_nums:
        idx_cur_orig = mapa_num_para_idx[num]
        idx_prev_orig = mapa_num_para_idx[num - 1]
        if idx_cur_orig in indices_remover or idx_prev_orig in indices_remover:
            continue
        if idx_cur_orig != idx_prev_orig + 1:
            continue
        pos_cur = orig_para_pos.get(idx_cur_orig)
        pos_prev = orig_para_pos.get(idx_prev_orig)
        if pos_cur is None or pos_prev is None or pos_cur <= pos_prev:
            continue
        sec_cur = novas_secoes[pos_cur]
        sec_prev = novas_secoes[pos_prev]
        if not _anexacao_faz_sentido(sec_prev, sec_cur, todas_secoes=novas_secoes):
            continue
        corpo_cur = _sem_rabo(sec_cur["linhas"][1:])
        sec_prev["linhas"] = _sem_rabo(sec_prev["linhas"]) + ["", f"### {sec_cur['titulo']}", ""] + corpo_cur
        acoes.append(f"'{sec_cur['titulo'][:40]}' anexada como '###' em '{sec_prev['titulo'][:35]}'")
        novas_secoes.pop(pos_cur)
        orig_para_pos = {s["_orig_idx"]: pos for pos, s in enumerate(novas_secoes) if s["_orig_idx"] is not None}

    # C) Agrupar seções distantes do mesmo tema sob a seção principal
    if agrupar_req:
        absorvidos_grupo = set()
        orig_para_pos = {s["_orig_idx"]: pos for pos, s in enumerate(novas_secoes) if s["_orig_idx"] is not None}
        for princ_num, sub_nums in agrupar_req:
            idx_princ_orig = mapa_num_para_idx[princ_num]
            if idx_princ_orig in indices_remover or idx_princ_orig in absorvidos_grupo:
                continue
            pos_princ = orig_para_pos.get(idx_princ_orig)
            if pos_princ is None:
                continue
            sec_princ = novas_secoes[pos_princ]
            tit_princ = (sec_princ.get("titulo") or "").strip()
            if (
                _RE_ABERTURA_CURIOSIDADE.match(tit_princ)
                or _RE_QUADRO_INDEPENDENTE.match(tit_princ)
                or _RE_CONTAINER_PAI.match(tit_princ)
                or _RE_SECAO_GIRO_TEASER.match(tit_princ)
                or _RE_AGENDA.match(tit_princ)
            ):
                continue
            for sub_num in sub_nums:
                idx_sub_orig = mapa_num_para_idx[sub_num]
                if idx_sub_orig in indices_remover or idx_sub_orig in absorvidos_grupo or idx_sub_orig == idx_princ_orig:
                    continue
                pos_sub = orig_para_pos.get(idx_sub_orig)
                if pos_sub is None:
                    continue
                sec_sub = novas_secoes[pos_sub]
                tit_sub = (sec_sub.get("titulo") or "").strip()
                if (
                    _RE_ABERTURA_CURIOSIDADE.match(tit_sub)
                    or _RE_QUADRO_INDEPENDENTE.match(tit_sub)
                    or _RE_CONTAINER_PAI.match(tit_sub)
                    or _RE_SECAO_GIRO_TEASER.match(tit_sub)
                    or _RE_AGENDA.match(tit_sub)
                ):
                    continue
                if not _anexacao_faz_sentido(sec_princ, sec_sub, todas_secoes=novas_secoes):
                    continue
                corpo_sub = _sem_rabo(sec_sub["linhas"][1:])
                sec_princ["linhas"] = _sem_rabo(sec_princ["linhas"]) + ["", f"### {sec_sub['titulo']}", ""] + corpo_sub
                acoes.append(f"'{sec_sub['titulo'][:40]}' agrupada como '###' em '{sec_princ['titulo'][:35]}'")
                absorvidos_grupo.add(idx_sub_orig)
        if absorvidos_grupo:
            novas_secoes = [s for s in novas_secoes if s["_orig_idx"] not in absorvidos_grupo]

    # D) Remover seções 100% comerciais
    finais = []
    for s in novas_secoes:
        if s["_orig_idx"] in indices_remover:
            acoes.append(f"seção comercial '{s['titulo'][:45]}' removida")
            continue
        finais.append({"titulo": s["titulo"], "linhas": s["linhas"]})

    if not acoes:
        return md, [], []

    candidato = juntar_secoes(preambulo, finais)
    if contar_noticias(candidato) < 1:
        return md, [], []
    return candidato, acoes, titulos_promovidos


def auditar_estrutura_com_ia(md, idioma="pt", revisar=None):
    """Segunda passagem compacta (JSON): corrige `##` partidos no fatiamento, `###` independentes e seções 100% comerciais.

    Aplica cada ação de forma determinística em Python, preservando 100% do texto literal das notícias.
    Retorna `(md_ajustado, lista_acoes_aplicadas)`.
    """
    candidato, acoes, _ = auditar_estrutura_com_ia_detalhado(md, idioma=idioma, revisar=revisar)
    return candidato, acoes


def aplicar_dupla_verificacao(
    md,
    entrada="",
    idioma="pt",
    gerar=None,
    extrair_data=None,
    reparar=None,
    notificar=None,
    revisar_estrutura=None,
    contexto_edicao_anterior="",
):
    """Executa todas as regras sobre o Markdown final. Devolve (md_corrigido, RelatorioValidacao).

    - `gerar(conteudo, prompt) -> str`: função de IA para criar/recriar a enquete quando faltar (opcional).
    - `extrair_data(texto) -> date|None`: parser de data para conferir/reparar o cabeçalho (opcional).
    - `reparar(conteudo, prompt) -> str`: função de IA para corrigir mistura de idioma ou omissões (opcional).
    - `notificar(evento, regra, **dados)`: callback para acompanhar o que foi encontrado e corrigido em tempo real.
    """
    rel = RelatorioValidacao()
    md = (md or "").strip()

    def registrar(regra, status, detalhe="", encontrado="", corrigido="", usou_ia=False):
        rel.add(regra, status, detalhe=detalhe, encontrado=encontrado, corrigido=corrigido)
        if status == CORRIGIDO:
            _emitir(notificar, "corrigido", regra, encontrado=encontrado, corrigido=corrigido, usou_ia=usou_ia)
        elif status in (AVISO, FALHA):
            _emitir(notificar, "aviso", regra, encontrado=encontrado or detalhe, status=status)

    # 1. Cabeçalho de data e H1 único
    md, status_cab, det_cab, enc_cab, corr_cab = _corrigir_cabecalho(md, entrada, idioma, extrair_data)
    registrar("Cabeçalho de data", status_cab, detalhe=det_cab, encontrado=enc_cab, corrigido=corr_cab)

    # 2. Links e imagens (correção segura)
    md, info_links = _remover_links_e_imagens_detalhado(md)
    if info_links["total"]:
        partes_enc, partes_corr = [], []
        if info_links["n_links_md"]:
            partes_enc.append(f"{info_links['n_links_md']} link(s) Markdown ({_amostra(info_links['links_md'], 2)})")
            partes_corr.append("links convertidos em texto puro")
        if info_links["n_imgs"]:
            partes_enc.append(f"{info_links['n_imgs']} imagem(ns) Markdown")
            partes_corr.append("marcações de imagem removidas")
        if info_links["n_urls"]:
            partes_enc.append(f"{info_links['n_urls']} URL(s) crua(s) ({_amostra(info_links['urls_cruas'], 2)})")
            partes_corr.append("URLs cruas apagadas")
        registrar("Links e imagens", CORRIGIDO, encontrado=", ".join(partes_enc), corrigido="; ".join(partes_corr))
    else:
        registrar("Links e imagens", OK, "nenhum link cru no texto")

    # 3. Tabelas → tópicos narrativos
    md, info_tab = _converter_tabelas_detalhado(md, idioma)
    if info_tab["convertidas"]:
        amostra_rot = _amostra(info_tab["rotulos"], 4, aspas=False)
        sufixo_rot = f": {amostra_rot}" if amostra_rot else ""
        registrar(
            "Tabelas → tópicos", CORRIGIDO,
            encontrado=f"{info_tab['convertidas']} tabela(s) Markdown ({info_tab['linhas']} linha(s){sufixo_rot})",
            corrigido=f"convertida(s) em {info_tab['linhas']} tópico(s) narrativo(s) para locução",
        )
    else:
        registrar("Tabelas → tópicos", OK, "nenhuma tabela crua")

    # 4. Ruído residual (remove linhas/CTAs promocionais e recorre à IA se sobrar trecho embutido)
    md, info_ruido = _remover_ruido_detalhado(md)
    n_ruido = info_ruido["removidos"]
    amostras_ruido = list(info_ruido["amostras"])
    ruidos = sorted({m.group(0).strip() for m in _RE_RUIDO.finditer(md)})
    usou_ia_ruido = False
    if ruidos and reparar:
        _emitir(
            notificar, "ia_inicio", "Ruído (anúncio/paywall)",
            encontrado=f"chamada(s) promocional(is)/paywall embutida(s): {_amostra(ruidos, 3)}",
            acao="removendo trechos promocionais com IA...",
            etapa="🔧 removendo ruído com IA",
        )
        try:
            if str(idioma or "pt").strip().lower().startswith("en"):
                prompt_ruido = (
                    "Remove residual promotional CTAs, subscription pitches, coupons, or paywall notices from the Markdown below "
                    "(e.g., " + ", ".join(ruidos[:3]) + "). Output MUST be 100% English (NEVER output Portuguese). "
                    "If an entire `##` section is pure advertising or coupon spam without journalistic value, remove that commercial "
                    "section; preserve 100% of legitimate news stories, figures, and other `##` headings."
                )
            else:
                prompt_ruido = (
                    "Remova chamadas promocionais, de assinatura, cupons ou paywall residuais do Markdown abaixo "
                    "(ex.: " + ", ".join(ruidos[:3]) + "). Se uma seção ## inteira for exclusivamente comercial, "
                    "publieditorial ou cupom de desconto sem valor jornalístico, remova essa seção comercial inteira; "
                    "preserve 100% das notícias jornalísticas legítimas, dados numéricos e demais títulos ##."
                )
            cand_ruido = _higienizar_candidato(reparar(md, prompt_ruido), idioma)
            if (
                cand_ruido
                and (contar_noticias(cand_ruido) >= 1 or contar_noticias(md) == 0)
                and not _RE_RUIDO.search(cand_ruido)
            ):
                md = cand_ruido
                n_ruido += len(ruidos)
                amostras_ruido.extend(ruidos)
                ruidos = []
                usou_ia_ruido = True
        except Exception:
            pass
    if ruidos:
        registrar("Ruído (anúncio/paywall)", AVISO, encontrado=f"trechos suspeitos: {_amostra(ruidos, 4)}")
    elif n_ruido:
        registrar(
            "Ruído (anúncio/paywall)", CORRIGIDO,
            encontrado=f"{n_ruido} trecho(s) de publicidade/paywall ({_amostra(amostras_ruido, 3)})",
            corrigido="removido(s) automaticamente" + (" com apoio de IA" if usou_ia_ruido else ""),
            usou_ia=usou_ia_ruido,
        )
    else:
        registrar("Ruído (anúncio/paywall)", OK, "sem publicidade, paywall ou sumários")

    # 4.5 Auditoria estrutural e comercial (2ª passagem seletiva quando houve fatiamento ou downgrade)
    if revisar_estrutura:
        _emitir(
            notificar, "ia_inicio", "Revisão estrutural (2ª passagem)",
            encontrado="edição fatiada ou com fallback de modelo",
            acao="auditando hierarquia de seções e eventuais blocos comerciais com modelo principal...",
            etapa="🔎 2ª passagem estrutural",
        )
        md_rev, acoes_est, prom_est = auditar_estrutura_com_ia_detalhado(md, idioma=idioma, revisar=revisar_estrutura)
        if prom_est:
            rel.titulos_promovidos_revisao.extend(prom_est)
        if acoes_est:
            md = md_rev
            registrar(
                "Revisão estrutural", CORRIGIDO,
                encontrado=f"{len(acoes_est)} ajuste(s) estrutural(is)/comercial(is)",
                corrigido=_amostra(acoes_est, 3, aspas=False),
                usou_ia=True,
            )
        else:
            registrar("Revisão estrutural", OK, "hierarquia de seções e filtro comercial consistentes")

    # 5. Promove ### → ## caso nenhuma seção ## de notícia exista ainda
    md, titulos_promovidos = _promover_subtitulos_se_sem_noticias(md)

    # 6. Idioma (corrige com IA quando detecta mistura)
    nome_regra_idioma = "Idioma (100% inglês)" if idioma == "en" else "Idioma (sem inglês misturado)"
    prob_idioma, det_idioma = _diagnostico_idioma(md, idioma)
    if prob_idioma:
        afetadas = _secoes_com_problema_idioma(md, idioma)
        secoes_str = _amostra([t for t, _ in afetadas], 2)
        enc_idioma = det_idioma + (f" na(s) seção(ões) {secoes_str}" if secoes_str else "")
        if reparar:
            _emitir(
                notificar, "ia_inicio", nome_regra_idioma,
                encontrado=enc_idioma,
                acao="corrigindo mistura de idioma com IA...",
                etapa="🔧 corrigindo idioma com IA",
            )
            md, corrigiu_id, corr_idioma = _reparar_idioma_com_ia(md, idioma, reparar)
            if corrigiu_id:
                registrar(nome_regra_idioma, CORRIGIDO, encontrado=enc_idioma, corrigido=corr_idioma, usou_ia=True)
            else:
                registrar(nome_regra_idioma, AVISO, encontrado=enc_idioma)
        else:
            registrar(nome_regra_idioma, AVISO, encontrado=enc_idioma)
    else:
        registrar(nome_regra_idioma, OK, det_idioma)

    # 7. Integridade (filtra falsos positivos de timestamps/metadados; checa números e cobertura de pautas)
    if entrada:
        status_int, det_int = checar_integridade(entrada, md)
        if status_int == AVISO and reparar:
            pct_antes, presentes_antes, faltantes_antes, _, _ = _analisar_integridade(entrada, md)
            pct_pautas_antes, pautas_verif, pautas_omitidas = checar_cobertura_pautas(entrada, md)
            total_in = len(presentes_antes) + len(faltantes_antes)
            if faltantes_antes and pct_antes < 80:
                enc_int = (
                    f"{pct_antes}% dos números da fonte ({len(presentes_antes)}/{total_in}) — "
                    f"{len(faltantes_antes)} ausente(s) ({_amostra(faltantes_antes.values(), 6, aspas=False)})"
                )
                etapa_msg = f"🔧 restaurando números omitidos ({pct_antes}%)"
            else:
                cobertas = len(pautas_verif) - len(pautas_omitidas)
                enc_int = (
                    f"cobertura de pautas em {pct_pautas_antes}% ({cobertas}/{len(pautas_verif)}) — "
                    f"{len(pautas_omitidas)} pauta(s) ausente(s)"
                )
                etapa_msg = f"🔧 restaurando pautas omitidas ({pct_pautas_antes}%)"
            _emitir(
                notificar, "ia_inicio", "Integridade (números)",
                encontrado=enc_int,
                acao="restaurando trechos, pautas e números omitidos com IA...",
                etapa=etapa_msg,
            )
            md_rec, _, _, status_rep, det_rec, faltantes_depois = _reparar_integridade_com_ia(
                md, entrada, idioma, reparar, contexto_edicao_anterior=contexto_edicao_anterior
            )
            if status_rep == "apenas_ruido":
                registrar("Integridade (números)", CORRIGIDO, encontrado=enc_int, corrigido=det_rec, usou_ia=True)
            elif status_rep == "restaurado":
                md = md_rec
                status_int, det_int = checar_integridade(entrada, md)
                if status_int == OK:
                    registrar("Integridade (números)", CORRIGIDO, encontrado=enc_int, corrigido=det_rec, usou_ia=True)
                else:
                    # Recuperação parcial: tenta mais uma passagem focada nos ausentes restantes
                    md_rec2, _, _, status_rep2, det_rec2, faltantes_depois2 = _reparar_integridade_com_ia(
                        md, entrada, idioma, reparar, contexto_edicao_anterior=contexto_edicao_anterior
                    )
                    if status_rep2 == "apenas_ruido":
                        registrar(
                            "Integridade (números)", CORRIGIDO,
                            encontrado=enc_int,
                            corrigido=f"{det_rec} · {det_rec2}",
                            usou_ia=True,
                        )
                    elif status_rep2 == "restaurado":
                        md = md_rec2
                        status_int, _ = checar_integridade(entrada, md)
                        det_comb = f"{det_rec} · {det_rec2}"
                        if status_int == OK:
                            registrar("Integridade (números)", CORRIGIDO, encontrado=enc_int, corrigido=det_comb, usou_ia=True)
                        else:
                            faltam_str = _amostra(faltantes_depois2.values(), 4, aspas=False)
                            sufixo_falt = f"; ainda faltam: {faltam_str}" if faltam_str else ""
                            registrar(
                                "Integridade (números)", AVISO,
                                encontrado=f"recuperado parcialmente com IA ({det_comb}){sufixo_falt}",
                            )
                    else:
                        faltam_str = _amostra(faltantes_depois.values(), 4, aspas=False)
                        sufixo_falt = f"; ainda faltam: {faltam_str}" if faltam_str else ""
                        registrar(
                            "Integridade (números)", AVISO,
                            encontrado=f"recuperado parcialmente com IA ({det_rec}){sufixo_falt}",
                        )
            else:
                registrar("Integridade (números)", AVISO, encontrado=enc_int)
        elif status_int == AVISO:
            registrar("Integridade (números)", AVISO, encontrado=det_int)
        else:
            registrar("Integridade (números)", OK, det_int)

    # 8. Bloco final: descarta enquetes residuais e seções de audiência de newsletter
    from .consolidacao import remover_enquetes_e_feedback_newsletter

    md = remover_enquetes_e_feedback_newsletter(md)
    md, info = reorganizar_bloco_final(md, idioma)

    # 9. Notícias extraídas + Ordem final (apenas pautas, giros e agendas)
    _, secoes = dividir_secoes(md)
    n_noticias = sum(1 for s in secoes if _eh_secao_noticia(s))
    if n_noticias:
        if titulos_promovidos:
            registrar(
                "Notícias extraídas", CORRIGIDO,
                encontrado=f"nenhuma seção '##' (notícias estavam em '###': {_amostra(titulos_promovidos, 3)})",
                corrigido=f"{len(titulos_promovidos)} subtítulo(s) '###' promovido(s) para '##' ({n_noticias} seção(ões) de conteúdo)",
            )
        else:
            registrar("Notícias extraídas", OK, f"{n_noticias} seção(ões) ## de conteúdo")
    else:
        registrar("Notícias extraídas", FALHA, encontrado="nenhuma seção ## de notícia encontrada")

    enq_rem = int(info.get("enquetes_removidas", 0) or 0)
    voz_rem = int(info.get("voz_removidas", 0) or 0)
    if info["mudou_ordem"] or enq_rem or voz_rem:
        enc_parts = []
        if enq_rem:
            enc_parts.append(f"{enq_rem} enquete(s) residual(is)")
        if voz_rem:
            enc_parts.append(f"{voz_rem} bloco(s) de audiência de newsletter ({_amostra(info.get('titulos_voz') or [], 2)})")
        if info["mudou_ordem"]:
            fora = _amostra(info.get("fora_de_ordem") or [], 3)
            enc_parts.append(
                f"seção(ões) fora de posição ({fora}) antes do fim das notícias"
                if fora else "seções finais fora da ordem esperada"
            )
        registrar(
            "Ordem do bloco final", CORRIGIDO,
            encontrado="; ".join(enc_parts),
            corrigido="notícias (enquetes/audiência de newsletter descartadas)" if (enq_rem or voz_rem) else "reordenado para notícias",
        )
    else:
        registrar("Ordem do bloco final", OK, "notícias")

    ordem = ["Cabeçalho", "Notícias", "Integridade", "Tabelas", "Links", "Ruído", "Revisão", "Idioma", "Ordem"]
    rel.checagens.sort(key=lambda c: next((i for i, p in enumerate(ordem) if c.regra.startswith(p)), len(ordem)))
    return re.sub(r"\n{3,}", "\n\n", md).strip(), rel


# --- Pré-auditoria QA (Trilha 4A — --auditar) --------------------------------

_RE_TITULO_INGLES_PT = re.compile(
    r"^##\s+(?:AI\s+LIKE\s+A\s+PRO|Drop\s+Like\s+It['’]?s\s+Hot|Quick\s+Picks?|Quick\s+Takes?|Need\s+to\s+Know|Big\s+Picture|Paper\s+of\s+the\s+Day)\s*$",
    re.I | re.M,
)

_RE_EN_PREP_THE_VAZAMENTO = re.compile(
    r"(?<![A-Za-zÀ-ÿ-])\b(?:of|in|on|for|to|with|from|at|by|and|is|was|are|were)\s+the\s+[a-zà-ÿ]{3,}\b"
)
_RE_EN_THE_LOWER_VAZAMENTO = re.compile(
    r"(?<![A-Za-zÀ-ÿ-])\bthe\s+[a-zà-ÿ]{3,}\b"
)
_RE_EN_IN_YEAR_PT = re.compile(
    r"(?<![A-Za-zÀ-ÿ-])\bin\s+(?:19|20)\d{2}\b",
    re.I,
)
_WHITELIST_EN_VAZAMENTO = {
    "the news", "the biz", "the stories", "the shift", "the briefing",
    "the verge", "the guardian", "the athletic", "the economist", "the intercept",
    "state of the art", "out of the box", "over the top", "top of the line",
    "on the record", "off the record", "behind the scenes", "by the way",
    "in the wild", "on the fly", "under the hood", "off the shelf", "around the clock",
}


def _detectar_vazamento_ingles_pt(texto):
    """Detecta vazamentos óbvios de artigos/conectivos em inglês em prosa PT-BR, ignorando títulos e aspas."""
    if not texto or not str(texto).strip():
        return []
    linhas_prosa = [
        ln for ln in str(texto).splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    corpo = "\n".join(linhas_prosa)
    corpo = _RE_BLOCO_MEMORIA_CENTRAL.sub(" ", corpo)
    corpo = re.sub(r"```[\s\S]*?```|`[^`\n]+`", " ", corpo)
    corpo = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", corpo)
    corpo = _RE_URL_TEXTO.sub(" ", corpo)
    corpo = re.sub(r'"[^"\n]{1,180}"|“[^”\n]{1,180}”', " ", corpo)
    corpo = re.sub(r"(?:^|\s)(?:'[^'\n]{2,140}'|‘[^’\n]{2,140}’)(?=\s|[.,;:!?]|$)", " ", corpo)
    corpo = re.sub(r"\*\*|\*|__|_", "", corpo)

    achados = []
    vistos = set()
    spans_cobertos = []

    for rx in (_RE_EN_PREP_THE_VAZAMENTO, _RE_EN_THE_LOWER_VAZAMENTO, _RE_EN_IN_YEAR_PT):
        for m in rx.finditer(corpo):
            ini, fim = m.span()
            if any(not (fim <= s or ini >= e) for s, e in spans_cobertos):
                continue
            trecho = re.sub(r"\s+", " ", m.group(0)).strip()
            low = trecho.lower()
            if low in _WHITELIST_EN_VAZAMENTO or any(w in low for w in _WHITELIST_EN_VAZAMENTO):
                continue
            # Evita pegar expressão whitelist quando só casou 'the <palavra>' dentro de '<prep> the <palavra>'
            ctx_ini = max(0, ini - 16)
            ctx_fim = min(len(corpo), fim + 16)
            janela = re.sub(r"\s+", " ", corpo[ctx_ini:ctx_fim].lower())
            if any(w in janela for w in _WHITELIST_EN_VAZAMENTO):
                continue
            spans_cobertos.append((ini, fim))
            if low not in vistos:
                vistos.add(low)
                achados.append(trecho)

    palavras_soltas = [
        str(p).strip() for p in (getattr(config, "CONSOLIDACAO_PALAVRAS_INGLES_SOLTAS_PT", None) or ()) if str(p).strip()
    ]
    if palavras_soltas:
        rx_soltas = re.compile(
            r"(?<![A-Za-zÀ-ÿ-])\b(?:" + "|".join(re.escape(p) for p in palavras_soltas) + r")\b(?![A-Za-zÀ-ÿ-])"
        )
        for m in rx_soltas.finditer(corpo):
            ini, fim = m.span()
            if any(not (fim <= s or ini >= e) for s, e in spans_cobertos):
                continue
            palavra = m.group(0).strip()
            ctx_ini = max(0, ini - 16)
            ctx_fim = min(len(corpo), fim + 16)
            janela = re.sub(r"\s+", " ", corpo[ctx_ini:ctx_fim].lower())
            if any(w in janela for w in _WHITELIST_EN_VAZAMENTO):
                continue
            spans_cobertos.append((ini, fim))
            if palavra not in vistos:
                vistos.add(palavra)
                achados.append(palavra)
    return achados


_RE_ROTULO_PT_EM_EN = re.compile(
    r"^\s*(?:[-*•]\s+)?\*{0,2}(?:pol[êe]mica\s+d[aeo]|podcast\s+do\s+ano|nota\s+d[aeo]|"
    r"giro\s+(?:de\s+not[íi]cias|r[áa]pido)|resumo\s+do\s+dia)\b",
    re.I,
)
_PT_ESTRITO_INICIO_OU_MINUSCULO = {
    "não", "nao", "também", "tambem", "após", "apos", "através", "atraves",
    "então", "entao", "além", "alem", "até", "porém", "porem", "está",
    "estão", "estao", "foram", "será", "sera", "embora", "apesar", "onde",
    "para", "pelo", "pela", "pelos", "pelas", "uma", "umas", "uns", "dos",
    "das", "numa", "num", "numas", "nuns", "disso", "disto", "daquilo",
    "nesse", "nessa", "neste", "nesta", "desse", "dessa", "deste", "desta",
    "custava", "custa", "custando", "vende", "vendendo", "dólares", "dolares",
    "reais", "cerveja", "salada", "polêmica", "polemica", "proprietário",
    "proprietario", "método", "metodo", "técnica", "tecnica", "público",
    "publico", "pesquisa", "destaque", "exige", "envolve", "funciona",
    "enquanto", "agora", "hoje", "ontem", "amanhã", "milhões", "bilhões",
    "chamariz", "bebida", "copo", "garrafa", "coquetel", "lagosta", "babá",
    "desculpou", "única", "único", "pressão", "mês", "meses", "ainda",
    "apenas", "você", "vocês", "já", "só", "dois", "duas", "três",
    "quatro", "cinco", "seis", "sete", "oito", "nove", "dez",
}
_PT_APOIO_LEXICO = _PT_ESTRITO_INICIO_OU_MINUSCULO | {
    "com", "mas", "que", "mais", "sem", "nos", "nas", "aos", "às",
    "por", "entre", "sobre", "desde", "são", "vai", "como", "isso",
    "ponto", "valor", "custo", "crise", "partes", "processo", "minutos",
    "segundos", "preço", "precos",
}
_RE_SUFIXO_PT_INEQUIVOCO = re.compile(
    r"(?:[çc][ãa]o|[çc][õo]es|ss[ãa]o|[ãa]o|[õo]es|[ãa]es|[áéíóúâêô]vel|[êa]ncia)$"
)


_RE_MEMORIA_PT_VAZADA_EN = re.compile(
    r"(?:mem[óo]ria\s+central\s+do\s+caos|assunto\s+j[áa]\s+comentado|contexto\s+anterior\s*\()",
    re.I,
)


def _detectar_vazamento_portugues_en(texto):
    """Detecta parágrafos/linhas em português vazados dentro de Markdown `idioma='en'` (incluindo blocos de memória em PT-BR)."""
    if not texto or not str(texto).strip():
        return []
    achados = []
    vistos = set()
    linhas_raw = str(texto).splitlines()
    em_codigo = False
    for idx_l, raw in enumerate(linhas_raw):
        st = raw.strip()
        if st.startswith("```"):
            em_codigo = not em_codigo
            continue
        if em_codigo or not st:
            continue
        if idx_l == 0 and st.startswith("# "):
            continue
        # Bloco da memoria em PT-BR dentro de episodio EN deve ser acusado explicitamente como erro.
        if _RE_MEMORIA_PT_VAZADA_EN.search(st):
            amostra = " ".join(st.split())[:80]
            if amostra.lower() not in vistos:
                vistos.add(amostra.lower())
                achados.append(amostra)
            continue
        if re.match(r"^>[ \t]*(?:\*\*Central do Caos Memory:\*\*|\*Previously on\b)", st, re.I):
            apos_cab = re.sub(
                r"^>[ \t]*(?:\*\*Central do Caos Memory:\*\*|\*Previously on\s+[^:]{1,80}:)",
                "",
                st,
                flags=re.I,
            ).strip()
            if not _RE_MEMORIA_PT_VAZADA_EN.search(apos_cab) and not re.search(r"[ãõçáéíóúâêôà]", apos_cab, re.I):
                continue
        limpa = re.sub(r"`[^`\n]+`", " ", st)
        limpa = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", limpa)
        limpa = _RE_URL_TEXTO.sub(" ", limpa)
        limpa_sem_md = re.sub(r"^\s*#{1,3}\s+|^\s*[-*•]\s+|\*\*|\*|__|_", " ", limpa).strip()
        if not limpa_sem_md:
            continue

        if _RE_ROTULO_PT_EM_EN.match(st):
            amostra = " ".join(limpa_sem_md.split())[:80]
            if amostra.lower() not in vistos:
                vistos.add(amostra.lower())
                achados.append(amostra)
            continue

        palavras_raw = re.findall(r"\b[A-Za-zÀ-ÿ]{2,}\b", limpa_sem_md)
        estr_hits = 0
        apoio_hits = 0
        for pos_w, pal in enumerate(palavras_raw):
            low = pal.lower()
            if not (pal.islower() or pos_w == 0):
                continue
            eh_estrito = (low in _PT_ESTRITO_INICIO_OU_MINUSCULO) or (
                len(low) >= 4 and bool(_RE_SUFIXO_PT_INEQUIVOCO.search(low))
            )
            if eh_estrito:
                estr_hits += 1
            if eh_estrito or low in _PT_APOIO_LEXICO:
                apoio_hits += 1
        if estr_hits >= 1 and apoio_hits >= 2:
            amostra = " ".join(limpa_sem_md.split())[:80]
            if amostra.lower() not in vistos:
                vistos.add(amostra.lower())
                achados.append(amostra)
    return achados


_RE_ITEM_LISTA_NUM_QA = re.compile(r"^\s*(?:[-*•]\s+)?\*{0,2}(\d{1,3})\.(?:\*\*|\*)?\s+\S")


def detectar_listas_numeradas_quebradas(texto):
    """Detecta saltos, buracos ou duplicatas em blocos contínuos de listas numeradas (`1.` ou `- **1. ...**`)."""
    if not texto or not str(texto).strip():
        return []
    quebras = []
    secao_atual = ""
    bloco = []
    em_codigo = False

    def _fechar_bloco():
        nonlocal bloco
        if len(bloco) >= 2:
            unicos = set(bloco)
            faltantes = [n for n in range(min(unicos), max(unicos) + 1) if n not in unicos]
            duplicados = sorted({n for n in bloco if bloco.count(n) > 1})
            crescente = all(bloco[i] < bloco[i + 1] for i in range(len(bloco) - 1))
            decrescente = all(bloco[i] > bloco[i + 1] for i in range(len(bloco) - 1))
            fora_de_ordem = (not crescente and not decrescente) and not duplicados
            if faltantes or duplicados or fora_de_ordem:
                quebras.append({
                    "secao": secao_atual or "(topo)",
                    "sequencia": list(bloco),
                    "faltantes": faltantes,
                    "duplicados": duplicados,
                    "fora_de_ordem": fora_de_ordem,
                })
        bloco = []

    for raw in str(texto).splitlines():
        st = raw.strip()
        if st.startswith("```"):
            _fechar_bloco()
            em_codigo = not em_codigo
            continue
        if em_codigo:
            continue
        mc = _RE_CABECALHO_SEC.match(raw)
        if mc:
            _fechar_bloco()
            secao_atual = mc.group(2).strip()
            continue
        if _RE_SEPARADOR_ORFAO.match(raw):
            _fechar_bloco()
            continue
        m_num = _RE_ITEM_LISTA_NUM_QA.match(raw)
        if m_num:
            num = int(m_num.group(1))
            if 1 <= num <= 100:
                bloco.append(num)
                continue
        if not st:
            continue
        if bloco and re.match(r"^\s{2,}\S", raw):
            continue
        _fechar_bloco()

    _fechar_bloco()
    return quebras


_PALAVRAS_FIM_CALLBACK_TRUNCADO = {
    "a", "as", "o", "os", "um", "uma", "uns", "umas",
    "de", "da", "do", "das", "dos", "pela", "pelo", "pelas", "pelos",
    "para", "pra", "com", "sem", "em", "no", "na", "nos", "nas",
    "ao", "aos", "e", "ou", "mas", "por", "que", "entre", "sobre",
    "contra", "apos", "antes", "durante", "desde", "ate", "como",
    "se", "quando", "onde", "seu", "sua", "seus", "suas", "este",
    "esta", "esse", "essa", "receber", "fazer", "ter", "ser",
    "of", "the", "in", "on", "at", "to", "for", "by", "with", "from", "and",
}
_RE_INFINITIVO_PREP_FINAL_QA = re.compile(r"\b(?:a|para|de|em|por)\s+[a-z]{2,}(?:ar|er|ir)\s*$", re.I)


def detectar_callbacks_memoria_truncados(texto):
    """Detecta blockquotes de callback de memória (novo ou legado) com final decepado."""
    achados = []
    for ln in (texto or "").splitlines():
        s = ln.strip()
        if not s.startswith(">") or not _RE_BLOCO_MEMORIA_CENTRAL.match(s):
            continue
        if "—" in s:
            trecho = s.split("—", 1)[1].strip()
        elif ":**" in s:
            trecho = s.split(":**", 1)[1].strip()
        elif "):" in s:
            trecho = s.split("):", 1)[1].strip()
        else:
            trecho = s
        trecho = trecho.rstrip("*").strip()
        if not trecho:
            continue
        sem_pont_final = re.sub(r"(?:\.\.\.|…|[.?!])+$", "", trecho).strip()
        if not sem_pont_final:
            continue
        if re.search(r"[,;:\-–—(]$", sem_pont_final) or sem_pont_final.count("(") > sem_pont_final.count(")"):
            achados.append(trecho[-60:])
            continue
        ultima = sem_pont_final.rsplit(" ", 1)[-1]
        ultima_norm = "".join(
            ch for ch in unicodedata.normalize("NFKD", re.sub(r"^[\"'(\[]+|[\"',;:?!.\])]+$", "", ultima).lower())
            if not unicodedata.combining(ch)
        )
        sem_ac_final = "".join(
            ch for ch in unicodedata.normalize("NFKD", sem_pont_final.lower())
            if not unicodedata.combining(ch)
        )
        if ultima_norm in _PALAVRAS_FIM_CALLBACK_TRUNCADO or _RE_INFINITIVO_PREP_FINAL_QA.search(sem_ac_final):
            achados.append(trecho[-60:])
    return achados


def detectar_subsecoes_desconexas(texto):
    """Detecta subsecoes `###` nao-analiticas com zero afinidade tematica com o `##` pai."""
    achados = []
    if not texto or "### " not in texto:
        return achados
    try:
        from .consolidacao import (
            _RE_SECAO_CONTAINER_NAO_REALINHAR,
            _STOPWORDS_GEO_POL_REALINHAR,
            _ancoras_titulo_realinhar,
            _contem_termo_ancora,
            _dividir_h2,
            _dividir_intro_e_subsecoes,
            _eh_subsecao_analitica,
            _extrair_entidades_intro_realinhar,
            _sem_acento_consolidacao,
            _subsecao_possui_sujeito_independente,
        )
    except Exception:
        return achados

    for sec in _dividir_h2(texto):
        tit = sec.get("titulo")
        if not tit or _RE_SECAO_CONTAINER_NAO_REALINHAR.match(tit):
            continue
        intro, subs = _dividir_intro_e_subsecoes(sec["linhas"])
        if not subs:
            continue
        tit_ancs = {a for a in _ancoras_titulo_realinhar(tit) if a not in _STOPWORDS_GEO_POL_REALINHAR}
        intro_ents = {
            e for e in _extrair_entidades_intro_realinhar("\n".join(intro[1:]))
            if not all(tok in _STOPWORDS_GEO_POL_REALINHAR for tok in e.split())
        }
        # Considera tambem entidades de subsecoes irmas ja ancoradas ao pai (ex.: Trump/Xi Jinping na cupula do G20).
        sub_ents_ancoradas = set()
        for sub_irm in subs:
            txt_irm = "\n".join(sub_irm["linhas"])
            norm_irm = _sem_acento_consolidacao(txt_irm)
            if (tit_ancs and _contem_termo_ancora(norm_irm, tit_ancs)) or (
                intro_ents and _contem_termo_ancora(norm_irm, intro_ents)
            ):
                anc_irm = _ancoras_titulo_realinhar(sub_irm.get("titulo") or "") | _extrair_entidades_intro_realinhar(txt_irm)
                sub_ents_ancoradas.update(
                    e for e in anc_irm
                    if e not in _STOPWORDS_GEO_POL_REALINHAR
                    and not all(tok in _STOPWORDS_GEO_POL_REALINHAR for tok in e.split())
                )
        for sub in subs:
            tit_sub = sub.get("titulo") or ""
            if _eh_subsecao_analitica(tit_sub):
                continue
            sub_txt = "\n".join(sub["linhas"])
            sub_norm = _sem_acento_consolidacao(sub_txt)
            tem_anc_pai = bool(tit_ancs and _contem_termo_ancora(sub_norm, tit_ancs))
            tem_ent_pai = bool(intro_ents and _contem_termo_ancora(sub_norm, intro_ents))
            tem_ent_irma = bool(sub_ents_ancoradas and _contem_termo_ancora(sub_norm, sub_ents_ancoradas))
            if not tem_anc_pai and not tem_ent_pai and not tem_ent_irma and _subsecao_possui_sujeito_independente(tit_sub, sub_txt):
                achados.append({"pai": tit, "subsecao": tit_sub})
    return achados


def detectar_enquetes_fonte_vazadas(texto):
    """Detecta seções ou trechos isolados de enquete/pesquisa com ouvintes da fonte vazados no Markdown."""
    achados = []
    if not texto or not str(texto).strip():
        return achados
    try:
        from .consolidacao import (
            _RE_AUDIENCIA_NEWSLETTER_CORPO,
            _RE_PESQUISA_JORNALISTICA_REAL,
            _bloco_eh_audiencia_newsletter,
            _dividir_frases_paragrafo,
            _dividir_h2,
            _regex_enquete_audiencia_combinada,
        )
    except Exception:
        return achados

    rx_enq = _regex_enquete_audiencia_combinada()
    vistos = set()

    def _registrar_amostra(item):
        chave = item.lower()
        if chave not in vistos:
            vistos.add(chave)
            achados.append(item)

    for sec in _dividir_h2(texto):
        tit = (sec.get("titulo") or "").strip()
        corpo_linhas = [ln for ln in (sec.get("linhas") or [])[1:] if not ln.lstrip().startswith(">")]
        corpo = "\n".join(corpo_linhas).strip()
        if tit and _bloco_eh_audiencia_newsletter(tit, corpo):
            _registrar_amostra(f"seção '{tit[:50]}'")
            continue
        for bloco in re.split(r"\n{2,}", corpo):
            b = bloco.strip()
            if not b or b.startswith("#"):
                continue
            for fr in _dividir_frases_paragrafo(b) or [b]:
                if _RE_PESQUISA_JORNALISTICA_REAL.search(fr):
                    continue
                if rx_enq.search(fr):
                    _registrar_amostra(fr[:70])
                    break
            else:
                if (
                    not _RE_PESQUISA_JORNALISTICA_REAL.search(b)
                    and _RE_AUDIENCIA_NEWSLETTER_CORPO.search(b)
                ):
                    _registrar_amostra(b[:70])
    return achados


def detectar_problemas_giro(texto):
    """Detecta parágrafos de prosa soltos, clickbait sem sujeito ou prefixos/bullets duplicados em Giro."""
    achados = []
    if not texto or not str(texto).strip():
        return achados
    try:
        from .consolidacao import (
            _RE_CLICKBAIT_VAGO_GIRO,
            _RE_ITEM_SOLTO_NEGRITO_GIRO,
            _RE_PREFIXO_BULLET_GIRO,
            _RE_SECAO_GIRO_MANCHETES,
            _norm_paragrafo,
            _obter_giro_prefixos_genericos,
            _sem_acento_consolidacao,
            _STOPWORDS_TOPICO,
            _tokens_paragrafo,
        )
    except Exception:
        return achados

    prefixos_gen = _obter_giro_prefixos_genericos()
    linhas = str(texto).splitlines()
    blocos = []
    em_giro = False
    tit_atual = ""
    buf = []

    for ln in linhas:
        mc = _RE_CABECALHO_SEC.match(ln)
        if mc:
            if em_giro and buf:
                blocos.append((tit_atual, buf))
            nivel = len(mc.group(1))
            tit = mc.group(2).strip()
            if nivel == 1:
                em_giro = False
                tit_atual = ""
            elif nivel == 2:
                em_giro = bool(_RE_SECAO_GIRO_MANCHETES.match(tit))
                tit_atual = tit if em_giro else ""
            elif nivel == 3:
                em_giro = em_giro or bool(_RE_SECAO_GIRO_MANCHETES.match(tit))
                if em_giro and not tit_atual:
                    tit_atual = tit
            buf = []
            continue
        if em_giro:
            buf.append(ln)
    if em_giro and buf:
        blocos.append((tit_atual, buf))

    for tit_b, lin_b in blocos:
        bullets = []
        prosas = []
        for ln in lin_b:
            st = ln.strip()
            if not st or st in ("---", "***", "___") or st.startswith((">", "```")):
                continue
            m_bul = re.match(r"^\s*[-*•–—]\s+(.*)$", ln)
            if m_bul:
                bullets.append(m_bul.group(1).strip())
            elif _RE_ITEM_SOLTO_NEGRITO_GIRO.match(ln):
                bullets.append(st)
            else:
                prosas.append(st)

        if bullets and prosas:
            achados.append(f"parágrafo solto em '{tit_b}' ({prosas[0][:55]})")
        elif any(_RE_CLICKBAIT_VAGO_GIRO.search(p) for p in prosas + bullets):
            achados.append(f"clickbait sem sujeito em '{tit_b}'")

        prefs_vistos = {}
        norms_vistos = []
        for b_txt in bullets:
            norm_b = _norm_paragrafo(b_txt)
            toks_b = {t for t in _tokens_paragrafo(norm_b) if len(t) >= 3 and t not in _STOPWORDS_TOPICO}
            dup_encontrado = False
            for norm_ant, toks_ant in norms_vistos:
                if norm_b == norm_ant:
                    dup_encontrado = True
                    break
                if toks_b and toks_ant:
                    inter = len(toks_b & toks_ant)
                    uniao = len(toks_b | toks_ant)
                    menor = min(len(toks_b), len(toks_ant))
                    if inter >= 3 and ((inter / uniao) >= 0.72 or (inter / menor) >= 0.85):
                        dup_encontrado = True
                        break
            if dup_encontrado:
                achados.append(f"bullet duplicado em '{tit_b}' ({b_txt[:45]})")
            norms_vistos.append((norm_b, toks_b))

            m_pr = _RE_PREFIXO_BULLET_GIRO.match(f"- {b_txt}")
            if m_pr:
                pref_raw = m_pr.group(1).strip()
                pref_norm = _sem_acento_consolidacao(pref_raw).strip(" .:;-").lower()
                if pref_norm and pref_norm not in prefixos_gen and not re.fullmatch(r"\d+\.?", pref_norm):
                    if pref_norm in prefs_vistos:
                        achados.append(f"prefixo repetido em '{tit_b}': '{pref_raw}'")
                    else:
                        prefs_vistos[pref_norm] = pref_raw
    return achados


def detectar_giro_sem_bullets(texto):
    """Detecta seções/subseções de Giro (`## Giro Rápido`, `## Quick Picks`, etc.) escritas como prosa sem bullets."""
    achados = []
    if not texto or not str(texto).strip():
        return achados
    try:
        from .consolidacao import (
            _RE_ITEM_SOLTO_NEGRITO_GIRO,
            _RE_SECAO_GIRO_MANCHETES,
        )
    except Exception:
        return achados

    segmentos = []
    em_giro = False
    tit_h2_giro = ""
    rotulo_seg = ""
    buf_seg = []

    def _fechar_seg():
        nonlocal buf_seg
        if em_giro and rotulo_seg and buf_seg:
            segmentos.append((rotulo_seg, buf_seg))
        buf_seg = []

    for ln in str(texto).splitlines():
        mc = _RE_CABECALHO_SEC.match(ln)
        if mc:
            _fechar_seg()
            nivel = len(mc.group(1))
            tit = mc.group(2).strip()
            if nivel == 1:
                em_giro = False
                tit_h2_giro = ""
                rotulo_seg = ""
            elif nivel == 2:
                em_giro = bool(_RE_SECAO_GIRO_MANCHETES.match(tit))
                tit_h2_giro = tit if em_giro else ""
                rotulo_seg = tit if em_giro else ""
            elif nivel == 3:
                if em_giro:
                    rotulo_seg = f"{tit_h2_giro} > {tit}" if tit_h2_giro else tit
                elif _RE_SECAO_GIRO_MANCHETES.match(tit):
                    em_giro = True
                    tit_h2_giro = ""
                    rotulo_seg = tit
            continue
        if em_giro:
            buf_seg.append(ln)
    _fechar_seg()

    for rotulo, lin_seg in segmentos:
        bullets = 0
        prosas = 0
        for ln in lin_seg:
            st = ln.strip()
            if not st or st in ("---", "***", "___") or st.startswith((">", "```")):
                continue
            if re.match(r"^\s*[-*•–—]\s+\S", ln) or _RE_ITEM_SOLTO_NEGRITO_GIRO.match(ln):
                bullets += 1
            else:
                prosas += 1
        if prosas > 0 and bullets == 0 and rotulo not in achados:
            achados.append(rotulo)

    return achados


def detectar_giros_duplicados(texto):
    """Detecta mais de uma seção `##` de Giro no mesmo Markdown (ex.: `## Giro Rápido` + `## Giro de Notícias`)."""
    if not texto or not str(texto).strip():
        return []
    try:
        from .consolidacao import _RE_SECAO_GIRO_MANCHETES, _dividir_h2
    except Exception:
        return []
    tits = [
        s["titulo"].strip()
        for s in _dividir_h2(texto)
        if s.get("titulo") and _RE_SECAO_GIRO_MANCHETES.match(s["titulo"].strip())
    ]
    return tits if len(tits) >= 2 else []


def detectar_paragrafos_orfaos_resultados(texto):
    """Detecta parágrafos corridos soltos dentro de `## RESULTADOS RECENTES` (onde só deve haver `###` e bullets)."""
    if not texto or not str(texto).strip():
        return []
    achados = []
    em_resultados = False
    for raw in str(texto).splitlines():
        st = raw.strip()
        if st.startswith("# "):
            em_resultados = False
            continue
        if st.startswith("## "):
            em_resultados = bool(_RE_RESULTADOS_ESPORTE.match(st[3:].strip()))
            continue
        if not em_resultados or not st:
            continue
        if st.startswith("### ") or st.startswith(">") or st.startswith("```") or st in ("---", "***", "___"):
            continue
        if re.match(r"^\s*[-*•]\s+\S", raw):
            continue
        achados.append(st[:70])
    return achados


def _severidade_qa(codigo, padrao="erro"):
    """Consulta severidade configurável em `config.json` para manter níveis ajustáveis sem código rígido."""
    mapa = getattr(config, "QA_SEVERIDADES", None) or {}
    val = str(mapa.get(codigo) or padrao).strip().lower()
    return val if val in ("erro", "aviso") else padrao


def detectar_secoes_metatexto(texto):
    """Detecta seções ou linhas com meta-texto editorial placeholder sem conteúdo real."""
    if not texto or not str(texto).strip():
        return []
    try:
        from .consolidacao import (
            _compilar_padroes_config,
            _dividir_h2,
            eh_texto_metatexto_placeholder,
        )

        padroes = _compilar_padroes_config(getattr(config, "CONSOLIDACAO_PADROES_METATEXTO", None))
        if not padroes:
            return []
        achados = []
        for s in _dividir_h2(texto):
            tit = s.get("titulo") or ""
            corpo = "\n".join((s.get("linhas") or [])[1:]).strip()
            if eh_texto_metatexto_placeholder(corpo):
                achados.append(tit or corpo[:50])
                continue
            for ln in (s.get("linhas") or [])[1:]:
                st = ln.strip()
                if st and not st.startswith("#"):
                    st_norm = re.sub(r"^[*_`\"']+|[*_`\"']+$", "", st).strip()
                    if any(rx.search(st_norm) for rx in padroes):
                        achados.append(f"{tit}: {st_norm[:45]}" if tit else st_norm[:50])
        return achados
    except Exception:
        return []


def detectar_ativos_mercado_duplicados(texto):
    """Detecta ativos/empresas repetidos em `Fechamento de Mercado` usando a normalização canônica."""
    try:
        from .consolidacao import encontrar_ativos_mercado_duplicados

        return encontrar_ativos_mercado_duplicados(texto)
    except Exception:
        return []


def detectar_bullets_ocos(texto):
    """Detecta bullets ocos de chamada ('Confira...', 'Veja...') sem dado concreto."""
    if not texto or not str(texto).strip():
        return []
    try:
        from .consolidacao import eh_bullet_oco_sem_fato

        achados = []
        for ln in str(texto).splitlines():
            if eh_bullet_oco_sem_fato(ln):
                achados.append(re.sub(r"^\s*[-*•]\s+", "", ln).strip()[:65])
        return achados
    except Exception:
        return []


def detectar_memorias_contraditorias(texto):
    """Detecta blocos `> **Memória Central do Caos:**` contraditórios com a seção onde foram injetados."""
    if not texto or not str(texto).strip() or not _RE_BLOCO_MEMORIA_CENTRAL.search(texto):
        return []
    try:
        from .consolidacao import _dividir_h2
        from .memoria_editorial import detectar_contradicao_memoria_secao

        achados = []
        for s in _dividir_h2(texto):
            tit = s.get("titulo") or ""
            linhas_sec = (s.get("linhas") or [])[1:]
            linhas_mem = [ln for ln in linhas_sec if _RE_BLOCO_MEMORIA_CENTRAL.match(ln.strip())]
            if not linhas_mem:
                continue
            corpo_sem_mem = "\n".join(
                ln for ln in linhas_sec if not _RE_BLOCO_MEMORIA_CENTRAL.match(ln.strip())
            ).strip()
            for ln_m in linhas_mem:
                motivo = detectar_contradicao_memoria_secao(
                    texto_secao=corpo_sem_mem,
                    texto_memoria=ln_m,
                    titulo_secao=tit,
                )
                if motivo:
                    achados.append(f"{tit}: {motivo}" if tit else motivo)
        return achados
    except Exception:
        return []


def detectar_bullets_duplicados_giro(texto):
    """Detecta pares de bullets redundantes dentro do mesmo bloco em `Giro Rápido` / notas temáticas."""
    try:
        from .consolidacao import encontrar_bullets_duplicados_internos_giro

        return encontrar_bullets_duplicados_internos_giro(texto)
    except Exception:
        return []


def detectar_paragrafos_redundantes_secao(texto):
    """Detecta seções `##` cujo parágrafo final apenas reconta os anteriores."""
    try:
        from .consolidacao import encontrar_paragrafos_redundantes_secao

        return encontrar_paragrafos_redundantes_secao(texto)
    except Exception:
        return []


def detectar_secoes_clickbait_e_listas_vazias(texto):
    """Detecta seções clickbait sem produto nomeado ou listas vazias sem itens concretos."""
    try:
        from .consolidacao import encontrar_secoes_clickbait_e_listas_vazias

        return encontrar_secoes_clickbait_e_listas_vazias(texto)
    except Exception:
        return []


def detectar_secoes_evento_duplicado(texto):
    """Detecta pares de seções `##` sobre o mesmo evento apesar de títulos distintos."""
    try:
        from .consolidacao import encontrar_secoes_evento_duplicado

        return encontrar_secoes_evento_duplicado(texto)
    except Exception:
        return []


def detectar_titulos_newsletter_vazados(texto):
    """Detecta títulos crus de newsletter/edição (`NIGHT #372`, `NEWS #123`) usados como manchete `##`."""
    try:
        from .consolidacao import encontrar_titulos_newsletter_vazados

        return encontrar_titulos_newsletter_vazados(texto)
    except Exception:
        return []


def detectar_titulos_coluna_newsletter(texto, programa=""):
    """Detecta títulos genéricos de coluna/quadro de newsletter (`Pensei no chuveiro`, `Drops`) usados como `##`."""
    try:
        from .consolidacao import encontrar_titulos_coluna_newsletter

        return encontrar_titulos_coluna_newsletter(texto, programa=programa)
    except Exception:
        return []


_RE_DADO_CONCRETO_GIRO = re.compile(
    r"(?:(?:R|US|CA|AU)\\?\$|€|£|\d+\s*%|"
    r"\b\d+(?:[.,]\d+)?\s*(?:mil\b|milh(?:ão|ões)\b|bilh(?:ão|ões)\b|trilh(?:ão|ões)\b|bi\b|mi\b|tri\b|"
    r"pontos?\b|gols?\b|lojas?\b|vezes\b|dias?\b|meses\b))",
    re.I,
)


def detectar_giro_teasers_vazios(texto):
    """Sinaliza de forma conservadora bullets do Giro que parecem chamadas puras de link sem fato/número concreto."""
    achados = []
    if not texto or not str(texto).strip():
        return achados
    padroes_raw = getattr(config, "CONSOLIDACAO_PADROES_GIRO_TEASER_VAZIO", None) or ()
    padroes = [re.compile(str(p), re.I) for p in padroes_raw if str(p).strip()]
    if not padroes:
        return achados
    try:
        em_giro = False
        for ln in str(texto).splitlines():
            st = ln.strip()
            m_h2 = re.match(r"^##\s+(.+)$", st)
            if m_h2:
                tit_h2 = m_h2.group(1).strip()
                em_giro = bool(re.match(r"^(?:giro\s+(?:r[áa]pido|de\s+not[íi]cias|esportivo)|quick\s+picks?)\b", tit_h2, re.I))
                continue
            if not em_giro or not re.match(r"^[-*•]\s+", st):
                continue
            item = re.sub(r"^[-*•]\s+", "", st).strip()
            m_lbl = re.match(r"^\*\*([^:*\n]{2,50}):\*\*\s*(.+)$", item)
            corpo = m_lbl.group(2).strip() if m_lbl else item
            if _RE_DADO_CONCRETO_GIRO.search(corpo):
                continue
            if any(rx.search(corpo) for rx in padroes):
                rotulo = m_lbl.group(1).strip() if m_lbl else corpo[:45]
                achados.append(rotulo)
    except Exception:
        return []
    return achados


def detectar_tags_entidade_vazadas(texto):
    """Detecta tags genéricas de tipo de entidade (`(Product)`, `(Company)`) vazadas na prosa."""
    try:
        from .consolidacao import encontrar_tags_entidade_vazadas

        return encontrar_tags_entidade_vazadas(texto)
    except Exception:
        return []


def detectar_secoes_enquete_vazadas(texto):
    """Detecta seções `##` inteiras de enquete/votação popular de fonte (ex.: '## Enquete: ...')."""
    try:
        from .consolidacao import encontrar_secoes_enquete_vazadas

        return encontrar_secoes_enquete_vazadas(texto)
    except Exception:
        return []


def detectar_requentamento_edicao_recente(texto, programa="", nome="", caminho_db=None):
    """Sinaliza seções ou bullets de Giro repetidos sem novidade contra edições recentes do mesmo programa."""
    achados = []
    if not texto or not str(texto).strip() or not (programa or "").strip():
        return achados
    if not getattr(config, "MEMORIA_ANTIREQUENTAMENTO_ATIVO", True):
        return achados
    try:
        from .memoria_editorial import (
            _extrair_metadados_md,
            dividir_secoes,
            eh_requentamento_memoria_recente,
            obter_itens_recentes_programa,
            obter_ultimos_episodios_programa,
        )

        _, ed_md, dt_iso_md = _extrair_metadados_md(texto, nome_arquivo=nome or "", programa=programa)
        dias_ef = getattr(config, "MEMORIA_ANTIREQUENTAMENTO_DIAS", 3)
        itens_janela = obter_itens_recentes_programa(
            programa,
            dias=dias_ef,
            edicao_excluir=ed_md,
            caminho_db=caminho_db,
            data_referencia=dt_iso_md,
        )
        secoes_antigas = obter_ultimos_episodios_programa(
            programa,
            limite_episodios=max(2, int(dias_ef)),
            caminho_db=caminho_db,
            edicao_excluir=ed_md,
        )
        # Mesmo conjunto combinado usado por `deduplicar_contra_ultimos_episodios`.
        itens_rec = []
        chaves_rec = set()
        for reg_ant in [*itens_janela, *secoes_antigas]:
            ch = (reg_ant.get("data_iso"), reg_ant.get("edicao"), reg_ant.get("titulo_secao"))
            if ch not in chaves_rec:
                chaves_rec.add(ch)
                itens_rec.append(reg_ant)
        if not itens_rec:
            return achados
        _, secoes = dividir_secoes(texto)
        tits_excluidos = {
            _norm_ascii_simples(t)
            for t in (getattr(config, "CONSOLIDACAO_TITULOS_EXCLUIDOS_REQUENTAMENTO", None) or [])
            if str(t).strip()
        }
        re_est_padrao = re.compile(
            r"^(?:agenda|resultados(?:\s+recentes)?|fechamento\s+de\s+mercado|markets)\b",
            re.I,
        )
        def _secao_tem_callback_e_fato_inedito(tit_sec, corpo_sec, info_req, itens_ref):
            # Se a seção já contextualiza explicitamente a edição anterior e traz identificador/entidade/número
            # inédito, trata-se de desdobramento válido — não de requentamento cego.
            linhas_cb = [
                ln.strip()
                for ln in corpo_sec.splitlines()
                if re.match(
                    r"^>\s*(?:\*Contexto anterior|\*Previously on|\*\*Mem[óo]ria Central do Caos:|\*\*Central do Caos Memory:)",
                    ln.strip(),
                    re.I,
                )
            ]
            if not linhas_cb:
                return False
            corpo_sem_cb = "\n".join(
                ln for ln in corpo_sec.splitlines()
                if not re.match(
                    r"^>\s*(?:\*Contexto anterior|\*Previously on|\*\*Mem[óo]ria Central do Caos:|\*\*Central do Caos Memory:)",
                    ln.strip(),
                    re.I,
                )
            )
            texto_novo = f"{tit_sec}\n{corpo_sem_cb}"
            ed_ref = info_req.get("edicao") if isinstance(info_req, dict) else None
            ant_match = None
            for it_r in itens_ref:
                if ed_ref is not None and it_r.get("edicao") == ed_ref and (
                    (info_req.get("titulo_antigo") or "").strip() == str(it_r.get("titulo_secao") or "").strip()
                ):
                    ant_match = it_r
                    break
            texto_ant = (
                f"{ant_match.get('titulo_secao', '')} {ant_match.get('resumo_1_linha', '')}"
                if ant_match
                else str((info_req or {}).get("titulo_antigo") or "")
            )
            texto_ant_n = _norm_ascii_simples(texto_ant)
            padroes_id = list(getattr(config, "MEMORIA_PADROES_IDENTIFICADOR_INEDITO", None) or [])
            if not padroes_id:
                padroes_id = [r"\bStorm-\d+\b", r"\bCVE-\d{4}-\d{4,}\b", r"\bAPT\d+\b", r"\bKB\d{6,}\b"]
            for pat in padroes_id:
                try:
                    for m_id in re.finditer(pat, texto_novo, re.I):
                        tok_id = _norm_ascii_simples(m_id.group(0))
                        if tok_id and tok_id not in texto_ant_n:
                            return True
                except re.error:
                    continue
            nums_ant = set(re.findall(r"\b\d+(?:[.,]\d+)?\b", texto_ant))
            nums_novos = set(re.findall(r"\b\d+(?:[.,]\d+)?\b", texto_novo))
            if any(len(n) >= 2 and n not in nums_ant for n in nums_novos):
                return True
            stop_ent = {
                "este", "esta", "isso", "essa", "esse", "como", "para", "mais", "pelo", "pela",
                "sobre", "entre", "apenas", "ainda", "tambem", "outra", "outro", "todos", "todas",
                "segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo",
            }
            texto_novo_sem_ini = re.sub(r"(?:^|[.!?]\s+|\n)[A-ZÀ-Ý][a-zà-ÿ]+", " ", corpo_sem_cb)
            for m_e in re.finditer(r"\b([A-ZÀ-Ý][A-Za-zÀ-ÿ0-9]{2,})\b", f"{tit_sec} {texto_novo_sem_ini}"):
                tok_e = _norm_ascii_simples(m_e.group(1))
                if tok_e in stop_ent or len(tok_e) < 3:
                    continue
                if not re.search(rf"(?<![a-z0-9]){re.escape(tok_e)}(?![a-z0-9])", texto_ant_n):
                    return True
            return False

        for sec in secoes:
            tit = (sec.get("titulo") or "").strip()
            tit_norm = _norm_ascii_simples(re.sub(r"[^a-zA-ZÀ-ÿ0-9\s]", " ", tit)).strip()
            tit_norm = re.sub(r"\s+", " ", tit_norm)
            if tit and (tit_norm in tits_excluidos or re_est_padrao.match(tit_norm)):
                # Blocos estruturais recorrentes (Agenda, Resultados, Fechamento) repetem o rótulo
                # todo dia por natureza editorial e não configuram notícia requentada.
                continue
            corpo = "\n".join(sec.get("linhas") or [])
            eh_giro = bool(re.match(r"^(?:giro|tour\s+de\s+manchetes|quick\s+picks?|tiros\s+r[áa]pidos|notas\s+(?:curtas|r[áa]pidas))\b", tit, re.I))
            if eh_giro:
                for ln in (sec.get("linhas") or [])[1:]:
                    if not re.match(r"^\s*[-*•]\s+", ln):
                        continue
                    item_txt = re.sub(r"^\s*[-*•]\s+", "", ln).strip()
                    eh_req, info_req = eh_requentamento_memoria_recente(item_txt, item_txt, itens_rec)
                    if eh_req:
                        achados.append(f"Giro '{item_txt[:45]}' (ed.{info_req.get('edicao') if info_req else '?'})")
                continue
            if tit and len(corpo) >= 40:
                eh_req, info_req = eh_requentamento_memoria_recente(tit, corpo, itens_rec)
                if eh_req:
                    if _secao_tem_callback_e_fato_inedito(tit, corpo, info_req, itens_rec):
                        logger.debug(
                            f"Desdobramento válido com contexto anterior e fato inédito: '{tit[:55]}' "
                            f"(ref ed.{info_req.get('edicao') if info_req else '?'})."
                        )
                        continue
                    achados.append(f"'{tit[:45]}' (ed.{info_req.get('edicao') if info_req else '?'})")
    except Exception:
        return []
    return achados


def detectar_vinculos_fantasmas_ancora(texto):
    """Detecta vínculos listados em `Vínculos confirmados` cuja entidade não consta no corpo."""
    try:
        from .grounding import encontrar_vinculos_fantasmas_ancora

        return encontrar_vinculos_fantasmas_ancora(texto)
    except Exception:
        return []


def _norm_ascii_simples(texto):
    import unicodedata

    return "".join(
        ch for ch in unicodedata.normalize("NFKD", str(texto or "").lower())
        if not unicodedata.combining(ch)
    ).strip()


def _limpar_nome_clube_cmp(texto):
    t = _norm_ascii_simples(texto)
    t = re.sub(r"\b(?:fc|sc|ac|cf|ec|se|cr|ca|club|clube|de|da|do|dos|das|the)\b", " ", t)
    t = re.sub(r"[^a-z0-9\s-]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def detectar_autoconfronto_suspeito(texto):
    """Detecta casos impossíveis do tipo `Jogador (Clube A) contra o Clube A` no texto."""
    achados = []
    if not texto or not str(texto).strip():
        return achados
    re_confronto = re.compile(
        r"([A-ZÀ-Ý][\wÀ-ÿ'’.-]+(?:\s+(?:(?:de|da|do|dos|das|del|van|von)\s+)?[A-ZÀ-Ý][\wÀ-ÿ'’.-]+){0,3})"
        r"\s*\(([^()]{2,45})\)\s*(?:\.{0,1}\s*)"
        r"(?:contra\s+(?:o|a|os|as)|diante\s+d[oa]s?|frente\s+a[oa]s?|enfrenta(?:ndo|r|ou)?\s+(?:o|a|os|as)|vs\.?)"
        r"\s+([A-ZÀ-Ý][\wÀ-ÿ'’.-]+(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'’.-]+){0,2})",
        re.M,
    )
    try:
        for ln in str(texto).splitlines():
            if not ln.strip() or ln.lstrip().startswith((">", "#")):
                continue
            if re.search(r"\bgol\s+contra\b", ln, re.I):
                continue
            for m in re_confronto.finditer(ln):
                nome, vinc, adv = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
                if re.search(r"\bex[-\s]", vinc, re.I):
                    continue
                nv = _limpar_nome_clube_cmp(vinc)
                na = _limpar_nome_clube_cmp(adv)
                if len(nv) >= 3 and len(na) >= 3 and (nv == na or nv.startswith(na + " ") or na.startswith(nv + " ")):
                    achados.append(f"{nome} ({vinc}) vs {adv}")
    except Exception:
        return []
    return achados


def detectar_contradicao_transferencia_interna(texto):
    """Sinaliza contradição interna de clube comprador/vendedor dentro da mesma seção ou parágrafo."""
    achados = []
    if not texto or not str(texto).strip():
        return achados
    try:
        re_auto_transf = re.compile(
            r"\b([A-ZÀ-Ý][\wÀ-ÿ'’.-]+(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'’.-]+){0,2})\s+"
            r"(?:contratou|contrata|comprou|compra|adquiriu|adquire|trouxe|traz|recebeu)\s+"
            r"(?:o\s+|a\s+)?([A-ZÀ-Ý][\wÀ-ÿ'’.-]+(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'’.-]+){0,2})\s+"
            r"(?:d[oa]|vindo\s+d[oa]|junto\s+a[oa])\s+"
            r"([A-ZÀ-Ý][\wÀ-ÿ'’.-]+(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'’.-]+){0,2})\b"
        )
        re_chegou_de = re.compile(
            r"\b([A-ZÀ-Ý][\wÀ-ÿ'’.-]+(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'’.-]+){0,2})\s+"
            r"(?:foi\s+vendid[oa]|se\s+transferiu|saiu|deixou\s+o|rumou|chegou)\s+"
            r"(?:d[oa]\s+([A-ZÀ-Ý][\wÀ-ÿ'’.-]+(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'’.-]+){0,2}))?\s*"
            r"(?:para\s+(?:o|a)|ao|à)\s+([A-ZÀ-Ý][\wÀ-ÿ'’.-]+(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'’.-]+){0,2})\b"
        )
        # Mapa jogador -> (origem, destino) ao longo do documento para pegar inversão entre seções/frases.
        fluxos_jogador = {}
        ignorar_nomes = {"o", "a", "os", "as", "ele", "ela", "jogador", "atacante", "meia", "zagueiro", "goleiro", "tecnico", "clube", "time"}
        for ln in str(texto).splitlines():
            ls = ln.strip()
            if not ls or ls.startswith(("#", ">")):
                continue
            for m in re_auto_transf.finditer(ls):
                clube_dest, jog, clube_orig = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
                cd, co = _limpar_nome_clube_cmp(clube_dest), _limpar_nome_clube_cmp(clube_orig)
                if len(cd) >= 3 and cd == co:
                    achados.append(f"{clube_dest} contratou {jog} do próprio {clube_orig}")
                    continue
                nj = _norm_ascii_simples(jog)
                if nj not in ignorar_nomes and len(nj) >= 4 and len(cd) >= 3 and len(co) >= 3:
                    ant = fluxos_jogador.get(nj)
                    if ant and ant[0] == cd and ant[1] == co:
                        achados.append(f"{jog}: fluxo invertido ({clube_orig}->{clube_dest} vs {ant[2]})")
                    else:
                        fluxos_jogador[nj] = (co, cd, f"{clube_orig}->{clube_dest}")
            for m in re_chegou_de.finditer(ls):
                jog, clube_orig, clube_dest = m.group(1).strip(), (m.group(2) or "").strip(), m.group(3).strip()
                if not clube_orig:
                    continue
                cd, co = _limpar_nome_clube_cmp(clube_dest), _limpar_nome_clube_cmp(clube_orig)
                if len(cd) >= 3 and cd == co:
                    achados.append(f"{jog}: origem e destino iguais ({clube_orig})")
                    continue
                nj = _norm_ascii_simples(jog)
                if nj not in ignorar_nomes and len(nj) >= 4 and len(cd) >= 3 and len(co) >= 3:
                    ant = fluxos_jogador.get(nj)
                    if ant and ant[0] == cd and ant[1] == co:
                        achados.append(f"{jog}: fluxo invertido ({clube_orig}->{clube_dest} vs {ant[2]})")
                    else:
                        fluxos_jogador[nj] = (co, cd, f"{clube_orig}->{clube_dest}")
        # Também detecta no mesmo bloco/parágrafo clube listado com "(ex-X)" em relação a transferência invertida.
        for par in re.split(r"\n{2,}", str(texto)):
            if re.search(r"\bcontrat(?:ou|a|acao)\b|\bcheg(?:ou|ada)\b|\bvendeu\b|\bemprestou\b", par, re.I):
                for m_ex in re.finditer(r"\b([A-ZÀ-Ý][\wÀ-ÿ'’.-]+)\s*\(\s*ex[-\s]+([A-ZÀ-Ý][\wÀ-ÿ'’.-]+(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'’.-]+)?)\s*\)", par):
                    jog, ex_clube = m_ex.group(1), m_ex.group(2)
                    ex_norm = _limpar_nome_clube_cmp(ex_clube)
                    if len(ex_norm) >= 4 and re.search(rf"\b{re.escape(jog)}\b.{{0,60}}\b(?:contratad[oa]|comprad[oa]|anunciad[oa])\s+pel[oa]\s+{re.escape(ex_clube)}\b", par, re.I):
                        achados.append(f"{jog} marcado ex-{ex_clube} no mesmo trecho em que é contratado por {ex_clube}")
    except Exception:
        return []
    return list(dict.fromkeys(achados))


def detectar_lideranca_publica_desatualizada(texto, referencias=None):
    """Detecta menções em tempo presente a lideranças públicas substituídas segundo `config.json`."""
    achados = []
    if not texto or not str(texto).strip():
        return achados
    refs = referencias if referencias is not None else (getattr(config, "CONSOLIDACAO_CARGOS_VIGENTES_REFERENCIA", None) or {})
    if not isinstance(refs, dict) or not refs:
        return achados
    try:
        for cargo, spec in refs.items():
            if not isinstance(spec, dict):
                continue
            atual_nome = str(spec.get("atual") or "").strip()
            obsoletos = [str(x).strip() for x in (spec.get("obsoletos") or []) if str(x).strip()]
            termos_hist = [_norm_ascii_simples(t) for t in (spec.get("termos_historico") or []) if str(t).strip()]
            if not obsoletos:
                continue
            for ln in str(texto).splitlines():
                ls = ln.strip()
                if not ls or ls.startswith(">"):
                    continue
                for obs in obsoletos:
                    if not re.search(rf"(?<![\wÀ-ÿ]){re.escape(obs)}(?![\wÀ-ÿ])", ls, re.I):
                        continue
                    ln_norm = _norm_ascii_simples(ls)
                    if any(th in ln_norm for th in termos_hist):
                        continue
                    achados.append(
                        f"'{obs}' sem contexto histórico (cargo '{cargo}' vigente: {atual_nome or '?'})"
                    )
    except Exception:
        return []
    return list(dict.fromkeys(achados))


def verificar_consistencia_liderancas_rodada_ptbr(docs_ptbr, referencias=None):
    """Cruza programas PT-BR da mesma rodada para sinalizar nomes conflitantes no mesmo cargo público.

    O `The Out of Order Dispatch` (EN) é sempre ignorado para preservar isolamento bidirecional.
    """
    conflitos = []
    if not docs_ptbr:
        return conflitos
    refs = referencias if referencias is not None else (getattr(config, "CONSOLIDACAO_CARGOS_VIGENTES_REFERENCIA", None) or {})
    if not isinstance(refs, dict) or not refs:
        return conflitos
    try:
        for cargo, spec in refs.items():
            if not isinstance(spec, dict):
                continue
            termos_hist = [_norm_ascii_simples(t) for t in (spec.get("termos_historico") or []) if str(t).strip()]
            re_cargo = re.compile(
                rf"(?<![\wÀ-ÿ]){re.escape(cargo)}\s+([A-ZÀ-Ý][a-zà-ÿ]+(?:\s+(?:[A-ZÀ-Ý][a-zà-ÿ]+|[IVX]+))?)",
                re.I,
            )
            por_nome = {}
            for item in docs_ptbr:
                if isinstance(item, dict):
                    prog = str(item.get("programa") or item.get("nome") or "").strip()
                    txt = str(item.get("texto") or "")
                    idi = str(item.get("idioma") or "").strip().lower()
                elif isinstance(item, (tuple, list)) and len(item) >= 2:
                    prog, txt, idi = str(item[0] or "").strip(), str(item[1] or ""), ""
                else:
                    continue
                if idi == "en" or "dispatch" in prog.lower():
                    continue
                for ln in txt.splitlines():
                    ln_norm = _norm_ascii_simples(ln)
                    if any(th in ln_norm for th in termos_hist):
                        continue
                    for m in re_cargo.finditer(ln):
                        nome_enc = re.sub(r"\s+", " ", m.group(1).strip())
                        chave = _norm_ascii_simples(nome_enc)
                        if len(chave) < 4:
                            continue
                        por_nome.setdefault(chave, (nome_enc, set()))[1].add(prog or "?")
            if len(por_nome) > 1:
                detalhes = [f"{v[0]} ({', '.join(sorted(v[1]))})" for v in por_nome.values()]
                conflitos.append(f"Cargo '{cargo}' divergente na rodada PT-BR: {' vs '.join(detalhes)}")
    except Exception:
        return []
    return conflitos


def detectar_cargos_eleito_fora_transicao(texto):
    """Detecta uso de `presidente eleito` fora de transição eleitoral quando o mandato já está ativo."""
    try:
        from .consolidacao import encontrar_cargos_eleito_fora_transicao

        return encontrar_cargos_eleito_fora_transicao(texto)
    except Exception:
        return []


_TOKENS_STOP_TIME_PLACAR = {
    "fc", "sc", "ec", "ac", "de", "do", "da", "dos", "das", "la", "el",
    "los", "las", "san", "sao", "new", "real", "club", "clube", "united",
    "city", "sporting", "atletico", "atletica", "associacao", "esporte",
}
_TOKENS_GENERICOS_CLUBE_PLACAR = {
    "nba", "nfl", "nbb", "ufc", "wsl", "fifa", "cbf", "copa", "final",
    "brasil", "semana", "quarto", "primeiro", "segundo", "terceiro", "jogo",
    "partida", "equipe", "franquia", "time", "clube", "liga", "mundial",
    "conferencia", "recorde", "historia", "superliga", "campeonato", "torneio",
}


def _tokens_distintivos_clube_placar(nome):
    from .consolidacao import _sem_acento_consolidacao

    norm = _sem_acento_consolidacao(str(nome or "")).lower()
    pals = re.findall(r"[a-z0-9]{2,}", norm)
    dist = [p for p in pals if p not in _TOKENS_STOP_TIME_PLACAR]
    if not dist:
        dist = pals
    return set(dist)


_APELIDOS_CLUBES_PLACAR_FALLBACK = {
    "citizens": ["Manchester City"],
    "cityzens": ["Manchester City"],
    "sky blues": ["Manchester City"],
    "red devils": ["Manchester United"],
    "diabos vermelhos": ["Manchester United"],
    "gunners": ["Arsenal"],
    "reds": ["Liverpool"],
    "blues": ["Chelsea"],
    "spurs": ["Tottenham"],
    "magpies": ["Newcastle"],
    "merengues": ["Real Madrid"],
    "blancos": ["Real Madrid"],
    "blaugrana": ["Barcelona"],
    "cules": ["Barcelona"],
    "colchoneros": ["Atletico de Madrid"],
    "nerazzurri": ["Inter de Milao", "Internazionale"],
    "rossoneri": ["Milan"],
    "bianconeri": ["Juventus"],
    "bavaros": ["Bayern de Munique", "Bayern"],
    "parisienses": ["Paris Saint-Germain", "PSG"],
    "rubro negro": ["Flamengo", "Athletico-PR", "Sport", "Vitoria"],
    "mengao": ["Flamengo"],
    "fla": ["Flamengo"],
    "verdao": ["Palmeiras"],
    "alviverde": ["Palmeiras", "Juventude", "Coritiba", "Goias"],
    "timao": ["Corinthians"],
    "alvinegro": ["Corinthians", "Botafogo", "Santos", "Atletico-MG", "Ceara"],
    "glorioso": ["Botafogo"],
    "fogao": ["Botafogo"],
    "peixe": ["Santos"],
    "tricolor": ["Sao Paulo", "Fluminense", "Gremio", "Bahia", "Fortaleza"],
    "soberano": ["Sao Paulo"],
    "imortal": ["Gremio"],
    "colorado": ["Internacional"],
    "galo": ["Atletico-MG"],
    "raposa": ["Cruzeiro"],
    "celeste": ["Cruzeiro"],
    "cruz maltino": ["Vasco"],
    "cruzmaltino": ["Vasco"],
    "gigante da colina": ["Vasco"],
    "furacao": ["Athletico-PR"],
    "leao": ["Fortaleza", "Sport", "Mirassol", "Vitoria"],
    "esquadrao": ["Bahia"],
}


def _construir_mapa_apelidos_placar(_sem_acento_fn):
    """Mapeia apelidos esportivos normalizados (`citizens`, `verdao`) para conjuntos de tokens dos clubes oficiais."""
    fut_cfg = getattr(config, "FUTEBOL", None) or {}
    bruto = dict(_APELIDOS_CLUBES_PLACAR_FALLBACK)
    cfg_ap = fut_cfg.get("apelidos_clubes_placar")
    if isinstance(cfg_ap, dict):
        for k, v in cfg_ap.items():
            if isinstance(v, (list, tuple)):
                bruto[str(k)] = list(v)
            elif str(v).strip():
                bruto[str(k)] = [str(v)]
    cfg_al = fut_cfg.get("aliases_placares")
    if isinstance(cfg_al, dict):
        for k, v in cfg_al.items():
            if str(k).strip() and str(v).strip():
                bruto.setdefault(str(k), []).append(str(v))

    mapa = {}
    for ap, destinos in bruto.items():
        ap_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_fn(str(ap)).lower()).strip()
        if not ap_norm:
            continue
        conjuntos = []
        for dest in (destinos or ()):
            tk = _tokens_distintivos_clube_placar(str(dest))
            if tk:
                conjuntos.append(tk)
        if conjuntos:
            mapa.setdefault(ap_norm, []).extend(conjuntos)
    return mapa


def _apelidos_casam_com_time_espn(trecho_norm, toks_time, mapa_apelidos):
    """Retorna True se `trecho_norm` contém um apelido conhecido cujo clube canônico bate com `toks_time`."""
    if not trecho_norm or not toks_time or not mapa_apelidos:
        return False
    for ap_norm, lista_toks_dest in mapa_apelidos.items():
        if not re.search(rf"\b{re.escape(ap_norm)}\b", trecho_norm):
            continue
        for tk_dest in lista_toks_dest:
            if tk_dest <= toks_time or bool(tk_dest & toks_time):
                return True
    return False


def detectar_conflito_placar_clube(texto):
    """Detecta conflito quando o corpo cita placar e 1 time da ESPN atribuindo o resultado a clube ausente do placar oficial."""
    if not texto or not str(texto).strip():
        return []
    try:
        from .consolidacao import _dividir_frases_paragrafo, _dividir_h2, _sem_acento_consolidacao

        secoes = _dividir_h2(str(texto))
        jogos_espn = []
        for s in secoes:
            tit_norm = _sem_acento_consolidacao(s.get("titulo") or "").lower()
            if not tit_norm.startswith("resultados recentes"):
                continue
            for ln in (s.get("linhas") or [])[1:]:
                m_j = re.match(
                    r"^\s*[-*•]\s+(.+?)\s+(\d{1,3})\s*[xX]\s*(\d{1,3})\s+(.+?)\s*$",
                    ln.strip(),
                )
                if not m_j:
                    continue
                t_a, p1, p2, t_b = m_j.group(1).strip(), m_j.group(2), m_j.group(3), m_j.group(4).strip()
                toks_a = _tokens_distintivos_clube_placar(t_a)
                toks_b = _tokens_distintivos_clube_placar(t_b)
                if toks_a and toks_b:
                    jogos_espn.append((t_a, int(p1), int(p2), t_b, toks_a, toks_b))
        if not jogos_espn:
            return []

        mapa_apelidos = _construir_mapa_apelidos_placar(_sem_acento_consolidacao)

        rx_clubes_ctx = (
            re.compile(
                r"\b(?:vit[óo]ria|triunfo|derrota|rev[ée]s|empate)\s+d[eo]s?\s+"
                r"([A-ZÀ-Ý][A-Za-zÀ-ÿ0-9\-]+(?:\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ0-9\-]+){0,2})",
                re.U,
            ),
            re.compile(
                r"\b(?:contra|sobre|diante\s+d[eo]s?)\s+(?:o|a|os|as)?\s*"
                r"([A-ZÀ-Ý][A-Za-zÀ-ÿ0-9\-]+(?:\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ0-9\-]+){0,2})",
                re.U,
            ),
            re.compile(
                r"\b([A-ZÀ-Ý][A-Za-zÀ-ÿ0-9\-]+(?:\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ0-9\-]+){0,2})\s+"
                r"(?:venceu|derrotou|superou|bateu|perdeu|venceram|derrotaram|superaram|bateram|perderam)\b",
                re.U,
            ),
        )

        conflitos = []
        vistos = set()
        for s in secoes:
            tit_s = s.get("titulo") or ""
            tit_norm = _sem_acento_consolidacao(tit_s).lower()
            if not tit_norm or tit_norm.startswith(("resultados recentes", "agenda")):
                continue
            for ln in (s.get("linhas") or [])[1:]:
                st = ln.strip()
                if not st or st.startswith((">", "#")):
                    continue
                for frase in (_dividir_frases_paragrafo(st) or [st]):
                    fr_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(frase).lower()).strip()
                    toks_fr = set(re.findall(r"[a-z0-9]{2,}", fr_norm))
                    for t_a, p1, p2, t_b, toks_a, toks_b in jogos_espn:
                        if not re.search(
                            rf"\b(?:{p1}\s*(?:a|x|[-–])\s*{p2}|{p2}\s*(?:a|x|[-–])\s*{p1})\b",
                            fr_norm,
                        ):
                            continue
                        tem_a = bool(toks_a & toks_fr) or _apelidos_casam_com_time_espn(fr_norm, toks_a, mapa_apelidos)
                        tem_b = bool(toks_b & toks_fr) or _apelidos_casam_com_time_espn(fr_norm, toks_b, mapa_apelidos)
                        if not (tem_a ^ tem_b):
                            continue
                        time_presente = t_a if tem_a else t_b
                        # Por quê: só acusa quando outro clube nomeado (que não é apelido de nenhum dos 2 times) substitui o adversário da ESPN.
                        for rx_c in rx_clubes_ctx:
                            for m_c in rx_c.finditer(frase):
                                cand = m_c.group(1).strip()
                                toks_cand = _tokens_distintivos_clube_placar(cand)
                                if not toks_cand or (toks_cand <= _TOKENS_GENERICOS_CLUBE_PLACAR):
                                    continue
                                cand_norm = re.sub(r"[^a-z0-9]+", " ", _sem_acento_consolidacao(cand).lower()).strip()
                                if (
                                    (toks_cand & toks_a)
                                    or (toks_cand & toks_b)
                                    or _apelidos_casam_com_time_espn(cand_norm, toks_a, mapa_apelidos)
                                    or _apelidos_casam_com_time_espn(cand_norm, toks_b, mapa_apelidos)
                                ):
                                    continue
                                msg = (
                                    f"Placar {p1}x{p2}: corpo cita '{cand}' com '{time_presente}', "
                                    f"mas ESPN registra '{t_a} {p1} x {p2} {t_b}'"
                                )
                                if msg not in vistos:
                                    vistos.add(msg)
                                    conflitos.append(msg)
        return conflitos
    except Exception as exc:
        logger.debug(f"[QA] Verificação conflito_placar_clube ignorada: {exc}")
        return []


def detectar_quizzes_visuais_ou_incompletos(texto):
    """Detecta quizzes baseados em imagem ou opções sem gabarito textual."""
    try:
        from .consolidacao import encontrar_quizzes_visuais_ou_incompletos

        return encontrar_quizzes_visuais_ou_incompletos(texto)
    except Exception:
        return []


def detectar_bullets_colados_mesma_linha(texto):
    """Detecta linhas iniciadas por `- **` com múltiplos bullets concatenados na mesma linha."""
    try:
        from .consolidacao import encontrar_bullets_colados_mesma_linha

        return encontrar_bullets_colados_mesma_linha(texto)
    except Exception:
        return []


def detectar_primeira_pessoa_newsletter(texto):
    """Detecta aberturas em 1ª pessoa copiadas de newsletter (`Hoje eu aprendi que...`)."""
    try:
        from .consolidacao import encontrar_primeira_pessoa_newsletter

        return encontrar_primeira_pessoa_newsletter(texto)
    except Exception:
        return []


def detectar_cargo_desatualizado_entidade(texto, entidades_confirmadas=None, caminho_cache=None, usar_cache=False):
    """Detecta cargo ativo (`governador X`) quando há vínculo confirmado `Ex-Cargo` para a mesma pessoa."""
    try:
        from .grounding import encontrar_cargos_desatualizados_entidades

        return encontrar_cargos_desatualizados_entidades(
            texto,
            entidades_confirmadas=entidades_confirmadas,
            caminho_cache=caminho_cache,
            usar_cache=usar_cache,
        )
    except Exception:
        return []


_MAPA_MESES_TEMPORAL = {
    "janeiro": 1, "january": 1, "jan": 1,
    "fevereiro": 2, "february": 2, "fev": 2, "feb": 2,
    "marco": 3, "março": 3, "march": 3, "mar": 3,
    "abril": 4, "april": 4, "abr": 4, "apr": 4,
    "maio": 5, "may": 5, "mai": 5,
    "junho": 6, "june": 6, "jun": 6,
    "julho": 7, "july": 7, "jul": 7,
    "agosto": 8, "august": 8, "ago": 8, "aug": 8,
    "setembro": 9, "september": 9, "set": 9, "sep": 9,
    "outubro": 10, "october": 10, "out": 10, "oct": 10,
    "novembro": 11, "november": 11, "nov": 11,
    "dezembro": 12, "december": 12, "dez": 12, "dec": 12,
}


def detectar_futuro_data_passada(texto):
    """Detecta verbo/expressão no futuro ('prevista para', 'quando tiver') apontando para data anterior à edição."""
    if not texto or not str(texto).strip():
        return []
    try:
        from .consolidacao import _compilar_padroes_config, extrair_data_de_texto

        prim_h1 = next(
            (ln.strip() for ln in str(texto).splitlines() if ln.strip().startswith("# ")),
            "",
        )
        data_ed = extrair_data_de_texto(prim_h1) if prim_h1 else None
        if not data_ed:
            return []
        ano_ed, mes_ed = data_ed.year, data_ed.month

        padroes_fut = _compilar_padroes_config(
            getattr(config, "CONSOLIDACAO_PADROES_FUTURO_TEMPORAL", None)
        )
        if not padroes_fut:
            return []

        corpo = "\n".join(
            ln for ln in str(texto).splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        )
        corpo = _RE_BLOCO_MEMORIA_CENTRAL.sub(" ", corpo)
        corpo = re.sub(r"```[\s\S]*?```|`[^`\n]+`", " ", corpo)
        corpo = re.sub(r'"[^"\n]{1,180}"|“[^”\n]{1,180}”', " ", corpo)

        rx_mes_ano = re.compile(
            r"\b(janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro|"
            r"january|february|march|april|may|june|july|august|september|october|november|december)"
            r"(?:\s+\d{1,2}\s*,?|\s+de)?\s+(20\d{2})\b",
            re.I,
        )
        rx_ano_simples = re.compile(r"\b(?:em|para)\s+(20\d{2})\b(?![-/–—]\d)", re.I)

        rx_ctx_passado_cancelado = re.compile(
            r"\b(?:estava|estavam|era|eram|havia|tinha|foi|foram|seria|seriam|ficou|acabou|"
            r"cancelad[ao]s?|adiad[ao]s?|suspens[ao]s?|anteriormente|originalmente|inicialmente)\b",
            re.I,
        )
        achados = []
        vistos = set()
        spans_data = set()
        for rx_f in padroes_fut:
            for m in rx_f.finditer(corpo):
                cauda_bruta = corpo[m.end():m.end() + 105]
                fim_frase = re.search(r"[.!?\n]", cauda_bruta)
                janela = cauda_bruta[:fim_frase.start()] if fim_frase else cauda_bruta
                # Ignora construções no passado ou de cancelamento ('estava prevista', 'foi cancelada', 'prevista anteriormente').
                pref_fut = corpo[max(0, m.start() - 35):m.start()]
                if rx_ctx_passado_cancelado.search(pref_fut) or rx_ctx_passado_cancelado.search(janela[:40]):
                    continue

                # Se já houver data futura explícita na janela antes de eventual menção passada, não acusa.
                m_ma = rx_mes_ano.search(janela)
                if m_ma:
                    span_abs = (m.end() + m_ma.start(), m.end() + m_ma.end())
                    mes_nome = m_ma.group(1).lower()
                    mes_cit = _MAPA_MESES_TEMPORAL.get(mes_nome)
                    ano_cit = int(m_ma.group(2))
                    if mes_cit and (ano_cit, mes_cit) < (ano_ed, mes_ed):
                        if span_abs in spans_data:
                            continue
                        spans_data.add(span_abs)
                        trecho = f"{m.group(0)}{janela[:m_ma.end()]}".strip()
                        chave = trecho.lower()
                        if chave not in vistos:
                            vistos.add(chave)
                            achados.append(trecho)
                        continue
                    elif (ano_cit, mes_cit or 12) >= (ano_ed, mes_ed):
                        continue

                m_ano = rx_ano_simples.search(janela)
                if m_ano:
                    span_abs = (m.end() + m_ano.start(), m.end() + m_ano.end())
                    pref_ano = janela[max(0, m_ano.start() - 18):m_ano.start()].lower()
                    if re.search(r"(?:desde|ap[óo]s|depois\s+d[eo]|comparad[ao]\s+a)\s*$", pref_ano):
                        continue
                    ano_cit = int(m_ano.group(1))
                    if ano_cit < ano_ed:
                        if span_abs in spans_data:
                            continue
                        spans_data.add(span_abs)
                        trecho = f"{m.group(0)}{janela[:m_ano.end()]}".strip()
                        chave = trecho.lower()
                        if chave not in vistos:
                            vistos.add(chave)
                            achados.append(trecho)
        return achados
    except Exception:
        return []


_RE_DIA_SEMANA_AGENDA = re.compile(
    r"\b(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:-feira)?\b",
    re.I,
)
_RE_PERIODO_SEM_DIA_AGENDA = re.compile(
    r"^(?:manha|tarde|noite|madrugada)(?:\s*[-–—:]\s*.*)?$",
    re.I,
)


def detectar_agenda_sem_dia_semana(texto):
    """Detecta subseções `###` sem dia da semana dentro de `Agenda Esportiva` multi-dia (ex.: `### Manhã` após `### Sexta-feira`)."""
    if not texto or not str(texto).strip():
        return []
    try:
        achados = []
        _, secoes = dividir_secoes(str(texto))
        for s in secoes:
            tit_sec = (s.get("titulo") or "").strip()
            if not _RE_AGENDA.match(tit_sec):
                continue
            subs = []
            for ln in (s.get("linhas") or [])[1:]:
                mh3 = re.match(r"^\s*###\s+(.+?)\s*$", ln)
                if mh3:
                    subs.append(mh3.group(1).strip())
            if len(subs) < 2:
                continue

            visto_dia = False
            subs_sem_dia_apos_dia = []
            subs_periodo_solto = []
            tem_sabado_ou_domingo = False
            tem_sexta = False
            for sub in subs:
                sub_norm = _sem_acento(sub).lower()
                tem_dia = bool(_RE_DIA_SEMANA_AGENDA.search(sub_norm))
                if tem_dia:
                    visto_dia = True
                    if "sexta" in sub_norm:
                        tem_sexta = True
                    if "sabado" in sub_norm or "domingo" in sub_norm:
                        tem_sabado_ou_domingo = True
                else:
                    if visto_dia:
                        subs_sem_dia_apos_dia.append(sub)
                    if _RE_PERIODO_SEM_DIA_AGENDA.match(sub_norm):
                        subs_periodo_solto.append(sub)

            if subs_periodo_solto or (tem_sexta and not tem_sabado_ou_domingo and subs_sem_dia_apos_dia):
                for item in (subs_sem_dia_apos_dia or subs_periodo_solto):
                    if item not in achados:
                        achados.append(item)
        return achados
    except Exception:
        return []


def detectar_giro_requentando_pauta_principal(texto):
    """Detecta bullets de Giro cujo sujeito e substância já tenham sido cobertos em `##` do mesmo episódio."""
    if not texto or not str(texto).strip():
        return []
    try:
        from .consolidacao import encontrar_giros_requentando_manchetes
    except Exception:
        return []
    return encontrar_giros_requentando_manchetes(texto)


def auditar_markdown_qa(md, nome="", idioma=None, alertas_grounding=None, programa=""):
    """Executa pré-auditoria estrutural e de densidade para NotebookLM (usada em `--auditar`).

    Retorna dict com `nome`, `kb`, `modo_notebooklm`, `noticias`, `idioma`, `alertas` (lista de dicts).
    """
    texto = (md or "").strip()
    bytes_tam = len(texto.encode("utf-8"))
    kb = round(bytes_tam / 1024, 1)
    if idioma is None:
        idioma = (
            "en"
            if ("dispatch" in (nome or "").lower() or "## Daily Poll" in texto or "## Listener Feedback" in texto or _detectar_idioma_texto(texto) == "en")
            else "pt"
        )
    prog_alvo = (programa or re.sub(r"\s+(?:[TS]\d+\s+)?#\d+.*$", "", str(nome or ""), flags=re.I).strip()).strip()

    _, secoes = dividir_secoes(texto)
    noticias = sum(1 for s in secoes if _eh_secao_noticia(s))
    alertas = []

    if bytes_tam < 12 * 1024:
        modo = "Padrão (enxuto)"
        alertas.append({"nivel": "info", "codigo": "modo_curto", "msg": f"Pauta enxuta ({kb} KB < 12 KB): usar Padrão com prompt de cluster (regra anti-palestra regula o tempo)"})
    elif bytes_tam > 30 * 1024:
        modo = "Padrão (⚠ mega-edição)"
        alertas.append({"nivel": "aviso", "codigo": "mega_edicao", "msg": f"Mega-edição ({kb} KB > 30 KB): risco de 2ª metade acelerada no NotebookLM"})
    else:
        modo = "Padrão (~14–15 min)"

    # 1) Seções ## duplicadas
    vistos_h2 = {}
    for s in secoes:
        chave = s["titulo"].strip().lower()
        vistos_h2[chave] = vistos_h2.get(chave, 0) + 1
    dups = [t for t, c in vistos_h2.items() if c > 1]
    if dups:
        alertas.append({"nivel": "erro", "codigo": "h2_duplicado", "msg": f"Seção(ões) ## duplicada(s): {', '.join(dups)}"})

    # 2) Seções ## vazias
    vazias = [
        s["titulo"]
        for s in secoes
        if not any(l.strip() and l.strip() != "---" for l in s["linhas"][1:])
    ]
    if vazias:
        alertas.append({"nivel": "erro", "codigo": "h2_vazio", "msg": f"Seção(ões) ## vazia(s): {', '.join(vazias[:3])}"})

    # 3) Listas longas (> 12 bullets consecutivos)
    seq_max, seq_cur = 0, 0
    for linha in texto.splitlines():
        if _RE_BULLET.match(linha):
            seq_cur += 1
            seq_max = max(seq_max, seq_cur)
        else:
            seq_cur = 0
    if seq_max > 12:
        alertas.append({"nivel": "aviso", "codigo": "lista_longa", "msg": f"Lista extensa com {seq_max} bullets seguidos (risco de leitura robótica)"})

    # 3b) Sequência numerada quebrada (saltos/buracos/duplicatas em 1..N ou - **1. ...**)
    try:
        for qb in detectar_listas_numeradas_quebradas(texto):
            det_qb = []
            if qb["faltantes"]:
                det_qb.append(f"faltando {qb['faltantes']}")
            if qb["duplicados"]:
                det_qb.append(f"duplicado(s) {qb['duplicados']}")
            if qb["fora_de_ordem"] and not qb["faltantes"]:
                det_qb.append(f"fora de ordem ({qb['sequencia'][:12]})")
            alertas.append({
                "nivel": "aviso",
                "codigo": "lista_numerada_quebrada",
                "msg": f"Lista numerada quebrada em '{qb['secao']}': {', '.join(det_qb)}",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação memoria_callback_truncado ignorada: {exc}")

    # 4) Teasers vazios residuais em blocos de giro
    em_giro = False
    teasers = []
    for linha in texto.splitlines():
        mc = _RE_CABECALHO_SEC.match(linha)
        if mc:
            tit_c = re.sub(r"[*_`]+", "", mc.group(2)).strip()
            em_giro = len(mc.group(1)) in (2, 3) and bool(_RE_SECAO_GIRO_TEASER.match(tit_c))
        elif em_giro and _RE_BULLET_TEASER_SEM_FATO.match(linha):
            teasers.append(linha.strip()[:60])
    if teasers:
        alertas.append({"nivel": "aviso", "codigo": "teaser_vazio", "msg": f"{len(teasers)} teaser(s) sem fato em giro ({teasers[0]}...)"})

    # 5) Cabeçalhos e vazamento de idioma cruzado (EN em PT / PT em EN)
    if idioma != "en":
        tits_en = [m.group(0).strip() for m in _RE_TITULO_INGLES_PT.finditer(texto)]
        if tits_en:
            alertas.append({"nivel": "aviso", "codigo": "titulo_en_em_pt", "msg": f"Cabeçalho(s) em inglês em MD PT: {', '.join(tits_en)}"})
        vazamentos_en = _detectar_vazamento_ingles_pt(texto)
        if vazamentos_en:
            alertas.append({
                "nivel": "aviso",
                "codigo": "vazamento_ingles_pt",
                "msg": f"Possível vazamento de inglês em texto PT-BR: {', '.join(repr(v) for v in vazamentos_en[:3])}",
            })
    else:
        vazamentos_pt = _detectar_vazamento_portugues_en(texto)
        if vazamentos_pt:
            alertas.append({
                "nivel": "erro",
                "codigo": "vazamento_portugues_en",
                "msg": f"Trecho(s) em português em episódio EN: {', '.join(repr(v) for v in vazamentos_pt[:3])}",
            })

    # 6) Audiência/enquete interna de newsletter residual (Voz dos Ouvintes / Listener Feedback / imparcialidade)
    for s in secoes:
        if _eh_voz(s):
            alertas.append({
                "nivel": "aviso",
                "codigo": "audiencia_newsletter_residual",
                "msg": f"Seção residual de audiência/enquete interna da newsletter ('{s['titulo']}')",
            })

    # 6b) Citações isoladas de veículos entre parênteses no fim de frase/parágrafo: (The Guardian), (Exame), (NeoFeed), (InfoMoney).
    texto_sem_blocos_meta = _RE_BLOCO_MEMORIA_CENTRAL.sub(" ", texto)
    rx_cit_veic = compilar_regex_citacao_veiculo()
    cits_veic = [m.group(0).strip() for m in rx_cit_veic.finditer(texto_sem_blocos_meta)]
    if cits_veic:
        alertas.append({"nivel": "aviso", "codigo": "citacao_veiculo_parentese", "msg": f"Crédito(s) de veículo no fim de parágrafo: {', '.join(cits_veic[:3])}"})

    # 6c) Marcadores residuais de descrição de imagem / alt-text ('[Descrição da Imagem: ...]', '[Imagem: ...]', '[Foto: ...]').
    imgs_res = [m.group(0).strip() for m in _RE_IMG_DESC.finditer(texto_sem_blocos_meta)]
    if imgs_res:
        amostra_img = imgs_res[0][:60] + ("..." if len(imgs_res[0]) > 60 else "")
        alertas.append({
            "nivel": "aviso",
            "codigo": "descricao_imagem_residual",
            "msg": f"{len(imgs_res)} marcador(es) de descrição de imagem residual(is) ({amostra_img})",
        })

    # 6d) Artefatos de grounding: parêntese aninhado '(A (B))' ou injeção quebrando nome com hífen 'Saint (...)-Germain'.
    texto_sem_links_codigo = re.sub(r"```[\s\S]*?```|`[^`\n]+`|\[[^\]]+\]\([^)]+\)", " ", texto_sem_blocos_meta)
    achados_gr = [
        m.group(0).strip() for m in _RE_PARENTESE_ANINHADO_GROUNDING.finditer(texto_sem_links_codigo)
    ] + [
        m.group(0).strip() for m in _RE_HIFEN_QUEBRADO_GROUNDING.finditer(texto_sem_links_codigo)
    ]
    if achados_gr:
        amostra_gr = achados_gr[0][:60] + ("..." if len(achados_gr[0]) > 60 else "")
        alertas.append({
            "nivel": "aviso",
            "codigo": "grounding_parentese_ou_hifen_quebrado",
            "msg": f"{len(achados_gr)} artefato(s) de parêntese aninhado ou hífen quebrado ({amostra_gr})",
        })

    # 7) Enquete ausente no final e ordem padronizada do miolo (principais -> giros/notas -> agenda)
    idxs_principais = [
        i for i, s in enumerate(secoes)
        if _eh_secao_noticia(s)
        and not _RE_RESULTADOS_ESPORTE.match(s["titulo"])
        and not _RE_ABERTURA_DROPS.match(s["titulo"])
        and not _RE_GIRO_OU_NOTAS_CURTAS.match(s["titulo"])
        and not _RE_AGENDA.match(s["titulo"])
    ]
    if idxs_principais:
        ult_principal = max(idxs_principais)
        fora_miolo = [
            s["titulo"]
            for i, s in enumerate(secoes)
            if i < ult_principal and (_RE_GIRO_OU_NOTAS_CURTAS.match(s["titulo"]) or _RE_AGENDA.match(s["titulo"]))
        ]
        if fora_miolo:
            alertas.append({
                "nivel": "aviso",
                "codigo": "ordem_secoes",
                "msg": f"Giro/Agenda antes de pauta principal: {', '.join(fora_miolo[:3])}",
            })

    if any(_eh_enquete(s) for s in secoes):
        alertas.append({"nivel": "aviso", "codigo": "enquete_residual", "msg": "Seção residual de enquete encontrada (enquetes foram desativadas)"})

    for al in (alertas_grounding or []):
        if isinstance(al, dict):
            acao = str(al.get("acao") or "corrigido_no_texto").strip()
            if acao == "preservado_conflito_web":
                nota_hist = " [cargo histórico]" if al.get("cargo_historico") else ""
                msg_al = (
                    f"{al.get('nome', '?')}: texto preservado ({al.get('de', '?')}) "
                    f"vs web ({al.get('para', '?')}){nota_hist}"
                )
                cod_al = "vinculo_conflito_web_revisar"
                niv_al = _severidade_qa(cod_al, "aviso")
            elif acao == "autoconfronto_suspeito":
                msg_al = (
                    f"{al.get('nome', '?')} ({al.get('para', '?')}): possível autoconfronto bloqueado"
                )
                cod_al = "autoconfronto_suspeito"
                niv_al = _severidade_qa(cod_al, "erro")
            else:
                msg_al = (
                    f"{al.get('nome', '?')} ({al.get('de', '?')} -> {al.get('para', '?')}) "
                    f"em frase causal — revisar vínculo narrativo"
                )
                cod_al = "vinculo_corrigido_revisar_causalidade"
                niv_al = _severidade_qa(cod_al, "aviso")
        else:
            msg_al = str(al)
            cod_al = "vinculo_corrigido_revisar_causalidade"
            niv_al = _severidade_qa(cod_al, "aviso")
        alertas.append({
            "nivel": niv_al,
            "codigo": cod_al,
            "msg": msg_al,
        })

    # 8a) Dia da semana vs. data real do calendário
    try:
        from .consolidacao import validar_e_corrigir_datas_calendario

        _, inc_datas = validar_e_corrigir_datas_calendario(texto, idioma=idioma, corrigir=False)
        for inc in inc_datas[:3]:
            alertas.append({
                "nivel": "aviso",
                "codigo": "data_dia_semana_inconsistente",
                "msg": f"Dia da semana inconsistente: '{inc['encontrado']}' deveria ser '{inc['corrigido']}' ({inc['data']})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação memoria_callback_truncado ignorada: {exc}")

    # 8b) Cabeçalhos ### vazios
    linhas_doc = texto.splitlines()
    h3_vazios = []
    for idx_l, ln_d in enumerate(linhas_doc):
        mh3 = re.match(r"^\s*###\s*(.*?)\s*$", ln_d)
        if not mh3:
            continue
        if not mh3.group(1):
            h3_vazios.append("###")
            continue
        j = idx_l + 1
        while j < len(linhas_doc) and (not linhas_doc[j].strip() or linhas_doc[j].strip() in ("---", "***", "___")):
            j += 1
        if j >= len(linhas_doc) or re.match(r"^\s*#{1,3}\s+", linhas_doc[j]):
            h3_vazios.append(mh3.group(1))
    if h3_vazios:
        alertas.append({
            "nivel": "erro",
            "codigo": "h3_vazio",
            "msg": f"Subseção(ões) ### vazia(s): {', '.join(h3_vazios[:3])}",
        })

    # 8b-2) Seções ## casca vazia (sem texto próprio antes do 1º ### em seção não-estrutural)
    try:
        from .consolidacao import (
            _dividir_intro_e_subsecoes,
            _eh_secao_estrutural_preservar_h3,
            _eh_subsecao_analitica,
        )

        cascas_vazias = []
        for s_cv in secoes:
            tit_cv = (s_cv.get("titulo") or "").strip()
            if not tit_cv or _eh_secao_estrutural_preservar_h3(tit_cv):
                continue
            intro_cv, subs_cv = _dividir_intro_e_subsecoes(s_cv.get("linhas") or [])
            if not subs_cv:
                continue
            if any(_eh_subsecao_analitica(sb.get("titulo") or "") for sb in subs_cv):
                continue
            corpo_cv = [ln.strip() for ln in intro_cv[1:] if ln.strip() and ln.strip() not in ("---", "***", "___")]
            if not corpo_cv:
                cascas_vazias.append(tit_cv)
        if cascas_vazias:
            alertas.append({
                "nivel": "aviso",
                "codigo": "secao_casca_vazia",
                "msg": f"Seção(ões) ## casca vazia(s) antes de ###: {', '.join(cascas_vazias[:3])}",
            })
    except Exception:
        pass

    # 8c) Tag [Descrição da Imagem:] dentro de callbacks de memória (PT ou EN, novo ou legado)
    imgs_mem = []
    for ln_m in linhas_doc:
        if _RE_BLOCO_MEMORIA_CENTRAL.match(ln_m.strip()) and _RE_IMG_DESC.search(ln_m):
            imgs_mem.append(ln_m.strip()[:60])
    if imgs_mem:
        alertas.append({
            "nivel": "aviso",
            "codigo": "descricao_imagem_memoria",
            "msg": f"{len(imgs_mem)} callback(s) de memória contendo marcador de imagem",
        })

    # 8c-2) Callback da Memória Central do Caos truncado em preposição/artigo/conjunção/verbo solto
    try:
        cbs_truncados = detectar_callbacks_memoria_truncados(texto)
        if cbs_truncados:
            alertas.append({
                "nivel": "aviso",
                "codigo": "memoria_callback_truncado",
                "msg": f"{len(cbs_truncados)} callback(s) de memória truncado(s) no final ({cbs_truncados[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação memoria_callback_truncado ignorada: {exc}")

    # 8c-3) Subseções ### desconexas dentro de ## de outro assunto
    try:
        subs_desc = detectar_subsecoes_desconexas(texto)
        if subs_desc:
            amostra_s = f"'{subs_desc[0]['subsecao']}' dentro de '{subs_desc[0]['pai']}'"
            alertas.append({
                "nivel": "aviso",
                "codigo": "subsecao_desconexa",
                "msg": f"{len(subs_desc)} subseção(ões) ### desconexa(s) do título pai ({amostra_s})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação subsecao_desconexa ignorada: {exc}")

    # 8c-4) Enquetes ou pesquisas com ouvintes vazadas da fonte original
    try:
        enq_vaz = detectar_enquetes_fonte_vazadas(texto)
        if enq_vaz:
            alertas.append({
                "nivel": "aviso",
                "codigo": "enquete_fonte_vazada",
                "msg": f"{len(enq_vaz)} trecho(s)/seção(ões) de enquete com ouvintes vazada(s) ({enq_vaz[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação enquete_fonte_vazada ignorada: {exc}")

    # 8c-5) Parágrafo solto em Giro, clickbait sem sujeito ou prefixos/bullets duplicados
    try:
        probs_giro = detectar_problemas_giro(texto)
        if probs_giro:
            alertas.append({
                "nivel": "aviso",
                "codigo": "giro_duplicado_ou_paragrafo_solto",
                "msg": f"{len(probs_giro)} problema(s) em Giro ({probs_giro[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação giro_duplicado_ou_paragrafo_solto ignorada: {exc}")

    # 8c-6) Seção/subseção de Giro em prosa contínua sem lista de bullets (`- `)
    try:
        giros_sem_bul = detectar_giro_sem_bullets(texto)
        if giros_sem_bul:
            alertas.append({
                "nivel": "erro",
                "codigo": "giro_sem_bullets",
                "msg": f"Seção/subseção de Giro em parágrafo corrido sem bullets (- ): {', '.join(giros_sem_bul[:3])}",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação giro_sem_bullets ignorada: {exc}")

    # 8c-7) Múltiplas seções ## de Giro no mesmo episódio
    try:
        giros_dup = detectar_giros_duplicados(texto)
        if giros_dup:
            alertas.append({
                "nivel": "erro",
                "codigo": "giro_duplicado_secoes",
                "msg": f"Múltiplas seções de Giro no mesmo episódio: {', '.join(giros_dup[:4])}",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação giro_duplicado_secoes ignorada: {exc}")

    # 8c-8) Parágrafo corrido órfão dentro de ## RESULTADOS RECENTES
    try:
        res_orfaos = detectar_paragrafos_orfaos_resultados(texto)
        if res_orfaos:
            alertas.append({
                "nivel": "erro",
                "codigo": "paragrafo_orfao_resultados",
                "msg": f"{len(res_orfaos)} parágrafo(s) órfão(s) em RESULTADOS RECENTES ({res_orfaos[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação paragrafo_orfao_resultados ignorada: {exc}")

    # 8c-9) Bullets de Giro/notas temáticas requentando matéria principal já coberta acima no mesmo .md
    try:
        giro_req = detectar_giro_requentando_pauta_principal(texto)
        if giro_req:
            alertas.append({
                "nivel": _severidade_qa("giro_requenta_pauta_principal", "erro"),
                "codigo": "giro_requenta_pauta_principal",
                "msg": f"{len(giro_req)} item(ns) no Giro requentando matéria principal ({giro_req[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação giro_requenta_pauta_principal ignorada: {exc}")

    # 8c-10) Seções ou linhas de meta-texto editorial placeholder sem fato real
    try:
        meta_achados = detectar_secoes_metatexto(texto)
        if meta_achados:
            alertas.append({
                "nivel": _severidade_qa("secao_metatexto", "erro"),
                "codigo": "secao_metatexto",
                "msg": f"{len(meta_achados)} trecho(s) com meta-texto placeholder sem fatos ({meta_achados[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação secao_metatexto ignorada: {exc}")

    # 8c-11) Ativos/empresas duplicados em `Fechamento de Mercado` (`Em alta` / `Em baixa`)
    try:
        ativos_dup = detectar_ativos_mercado_duplicados(texto)
        if ativos_dup:
            alertas.append({
                "nivel": _severidade_qa("ativo_mercado_duplicado", "erro"),
                "codigo": "ativo_mercado_duplicado",
                "msg": f"{len(ativos_dup)} ativo(s) duplicado(s) no Fechamento de Mercado ({', '.join(ativos_dup[:3])})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação ativo_mercado_duplicado ignorada: {exc}")

    # 8c-12) Bullets ocos de chamada ('Confira...', 'Veja...') sem dado concreto
    try:
        bullets_ocos = detectar_bullets_ocos(texto)
        if bullets_ocos:
            alertas.append({
                "nivel": _severidade_qa("bullet_oco_sem_fato", "aviso"),
                "codigo": "bullet_oco_sem_fato",
                "msg": f"{len(bullets_ocos)} bullet(s) oco(s) sem fato concreto ({bullets_ocos[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação bullet_oco_sem_fato ignorada: {exc}")

    # 8c-13) Callbacks de Memória Central do Caos contradizendo cargo/status da seção atual
    try:
        mem_contr = detectar_memorias_contraditorias(texto)
        if mem_contr:
            alertas.append({
                "nivel": _severidade_qa("memoria_contraditoria", "erro"),
                "codigo": "memoria_contraditoria",
                "msg": f"{len(mem_contr)} callback(s) de memória contraditório(s) ({mem_contr[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação memoria_contraditoria ignorada: {exc}")

    # 8c-14) Bullets duplicados entre si dentro do mesmo bloco do Giro Rápido
    try:
        giro_dups_int = detectar_bullets_duplicados_giro(texto)
        if giro_dups_int:
            alertas.append({
                "nivel": _severidade_qa("bullet_duplicado_giro", "erro"),
                "codigo": "bullet_duplicado_giro",
                "msg": f"{len(giro_dups_int)} bullet(s) duplicado(s) no mesmo bloco do Giro ({giro_dups_int[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação bullet_duplicado_giro ignorada: {exc}")

    # 8c-15) Parágrafo final redundante colado de segunda fonte na mesma seção `##`
    try:
        par_red = detectar_paragrafos_redundantes_secao(texto)
        if par_red:
            alertas.append({
                "nivel": _severidade_qa("paragrafo_redundante_secao", "aviso"),
                "codigo": "paragrafo_redundante_secao",
                "msg": f"{len(par_red)} seção(ões) com parágrafo final repetitivo ({par_red[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação paragrafo_redundante_secao ignorada: {exc}")

    # 8c-16) Seções/subseções clickbait sem produto nomeado ou listas vazias sem itens concretos
    try:
        cb_vaz = detectar_secoes_clickbait_e_listas_vazias(texto)
        if cb_vaz:
            alertas.append({
                "nivel": _severidade_qa("secao_clickbait_ou_lista_vazia", "erro"),
                "codigo": "secao_clickbait_ou_lista_vazia",
                "msg": f"{len(cb_vaz)} bloco(s) clickbait sem sujeito ou lista vazia ({cb_vaz[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação secao_clickbait_ou_lista_vazia ignorada: {exc}")

    # 8c-17) Seções ## distintas cobrindo o mesmo evento central
    try:
        ev_dups = detectar_secoes_evento_duplicado(texto)
        if ev_dups:
            alertas.append({
                "nivel": _severidade_qa("secao_evento_duplicado", "aviso"),
                "codigo": "secao_evento_duplicado",
                "msg": f"{len(ev_dups)} par(es) de seções sobre o mesmo evento ({ev_dups[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação secao_evento_duplicado ignorada: {exc}")

    # 8c-18) Títulos crus de newsletter/edição usados como cabeçalho ## ('NIGHT #372')
    try:
        tits_news = detectar_titulos_newsletter_vazados(texto)
        if tits_news:
            alertas.append({
                "nivel": _severidade_qa("titulo_newsletter_vazado", "erro"),
                "codigo": "titulo_newsletter_vazado",
                "msg": f"{len(tits_news)} título(s) cru(s) de newsletter vazado(s) ({tits_news[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação titulo_newsletter_vazado ignorada: {exc}")

    # 8c-19) Tags genéricas de entidade vazadas na prosa ('(Product)', '(Company)')
    try:
        tags_vaz = detectar_tags_entidade_vazadas(texto)
        if tags_vaz:
            alertas.append({
                "nivel": _severidade_qa("tag_entidade_vazada", "erro"),
                "codigo": "tag_entidade_vazada",
                "msg": f"{len(tags_vaz)} tag(s) de tipo de entidade vazada(s) ({tags_vaz[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação tag_entidade_vazada ignorada: {exc}")

    # 8c-20) Sanidade temporal: verbo no futuro para data anterior à edição atual
    try:
        fut_pass = detectar_futuro_data_passada(texto)
        if fut_pass:
            alertas.append({
                "nivel": _severidade_qa("futuro_para_data_passada", "aviso"),
                "codigo": "futuro_para_data_passada",
                "msg": f"{len(fut_pass)} expressão(ões) no futuro para data passada ({fut_pass[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação futuro_para_data_passada ignorada: {exc}")

    # 8c-21) Inconsistência entre vínculo Ex-Cargo confirmado e menção ativa no mesmo documento
    try:
        cargos_des = detectar_cargo_desatualizado_entidade(texto, usar_cache=False)
        if cargos_des:
            alertas.append({
                "nivel": _severidade_qa("cargo_desatualizado_entidade", "aviso"),
                "codigo": "cargo_desatualizado_entidade",
                "msg": f"{len(cargos_des)} menção(ões) com cargo ativo conflitando com Ex-Cargo ({cargos_des[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação cargo_desatualizado_entidade ignorada: {exc}")

    # 8c-22) Seções inteiras de enquete/votação de leitores/torcedores vazadas (v6.1)
    try:
        sec_enq = detectar_secoes_enquete_vazadas(texto)
        if sec_enq:
            alertas.append({
                "nivel": _severidade_qa("secao_enquete_vazada", "erro"),
                "codigo": "secao_enquete_vazada",
                "msg": f"{len(sec_enq)} seção(ões) de enquete/votação da fonte vazada(s) ({sec_enq[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação secao_enquete_vazada ignorada: {exc}")

    # 8c-23) Requentamento factual contra edições recentes do mesmo programa na memória (v6.3)
    if prog_alvo and getattr(config, "MEMORIA_ANTIREQUENTAMENTO_ATIVO", True):
        try:
            req_rec = detectar_requentamento_edicao_recente(texto, programa=prog_alvo, nome=nome)
            if req_rec:
                alertas.append({
                    "nivel": _severidade_qa("requentamento_edicao_recente", "aviso"),
                    "codigo": "requentamento_edicao_recente",
                    "msg": f"{len(req_rec)} pauta(s)/bullet(s) requentado(s) de edição recente ({req_rec[0]})",
                })
        except Exception as exc:
            logger.debug(f"[QA] Verificação requentamento_edicao_recente ignorada: {exc}")

    # 8c-24) Vínculos fantasmas na âncora `Vínculos confirmados` sem ocorrência no corpo (v6.4)
    try:
        fantasmas = detectar_vinculos_fantasmas_ancora(texto)
        if fantasmas:
            alertas.append({
                "nivel": _severidade_qa("vinculo_fantasma_ancora", "erro"),
                "codigo": "vinculo_fantasma_ancora",
                "msg": f"{len(fantasmas)} vínculo(s) fantasma(s) na âncora ({fantasmas[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação vinculo_fantasma_ancora ignorada: {exc}")

    # 8c-25) `presidente eleito` usado para titular já em mandato vigente (v6.4)
    try:
        cargos_eleito = detectar_cargos_eleito_fora_transicao(texto)
        if cargos_eleito:
            alertas.append({
                "nivel": _severidade_qa("cargo_eleito_fora_transicao", "aviso"),
                "codigo": "cargo_eleito_fora_transicao",
                "msg": f"{len(cargos_eleito)} menção(ões) de cargo 'eleito' fora de transição ({cargos_eleito[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação cargo_eleito_fora_transicao ignorada: {exc}")

    # 8c-26) Títulos genéricos de coluna/quadro de newsletter usados como `##` ('Pensei no chuveiro', 'Drops', etc.)
    try:
        tits_col = detectar_titulos_coluna_newsletter(texto, programa=prog_alvo)
        if tits_col:
            alertas.append({
                "nivel": _severidade_qa("titulo_coluna_newsletter", "aviso"),
                "codigo": "titulo_coluna_newsletter",
                "msg": f"{len(tits_col)} título(s) genérico(s) de coluna de newsletter ({tits_col[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação titulo_coluna_newsletter ignorada: {exc}")

    # 8c-27) Conflito de clube/placar entre corpo das matérias e RESULTADOS RECENTES (ESPN) (v6.6)
    try:
        conflitos_pl = detectar_conflito_placar_clube(texto)
        if conflitos_pl:
            alertas.append({
                "nivel": _severidade_qa("conflito_placar_clube", "aviso"),
                "codigo": "conflito_placar_clube",
                "msg": f"{len(conflitos_pl)} conflito(s) de clube/placar frente a RESULTADOS RECENTES ({conflitos_pl[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação conflito_placar_clube ignorada: {exc}")

    # 8c-28) Quizzes visuais (dependem de imagem) ou sem gabarito textual (v6.7)
    try:
        quizzes_inv = detectar_quizzes_visuais_ou_incompletos(texto)
        if quizzes_inv:
            alertas.append({
                "nivel": _severidade_qa("quiz_visual_ou_incompleto", "erro"),
                "codigo": "quiz_visual_ou_incompleto",
                "msg": f"{len(quizzes_inv)} quiz(zes) visual(is) ou sem gabarito ({quizzes_inv[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação quiz_visual_ou_incompleto ignorada: {exc}")

    # 8c-29) Bullets `- **` colados na mesma linha (v6.7)
    try:
        colados = detectar_bullets_colados_mesma_linha(texto)
        if colados:
            alertas.append({
                "nivel": _severidade_qa("bullets_colados_mesma_linha", "erro"),
                "codigo": "bullets_colados_mesma_linha",
                "msg": f"{len(colados)} linha(s) com bullets colados ({colados[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação bullets_colados_mesma_linha ignorada: {exc}")

    # 8c-30) Abertura em 1ª pessoa copiada de newsletter ('Hoje eu aprendi que...') (v6.7)
    try:
        prim_p = detectar_primeira_pessoa_newsletter(texto)
        if prim_p:
            alertas.append({
                "nivel": _severidade_qa("primeira_pessoa_newsletter", "aviso"),
                "codigo": "primeira_pessoa_newsletter",
                "msg": f"{len(prim_p)} abertura(s) em 1ª pessoa de newsletter ({prim_p[0]})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação primeira_pessoa_newsletter ignorada: {exc}")

    # 8c-31) Subtítulos `###` na Agenda Esportiva de fim de semana sem o dia da semana explícito (v6.9)
    try:
        ag_sem_dia = detectar_agenda_sem_dia_semana(texto)
        if ag_sem_dia:
            alertas.append({
                "nivel": _severidade_qa("agenda_sem_dia_semana", "aviso"),
                "codigo": "agenda_sem_dia_semana",
                "msg": f"Agenda Esportiva com subtítulo(s) ### sem dia da semana explícito: {', '.join(ag_sem_dia[:4])}",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação agenda_sem_dia_semana ignorada: {exc}")

    # 8c-32) Autoconfronto impossível (`Jogador (Clube A) contra o Clube A`) (v6.13.1)
    try:
        autos = detectar_autoconfronto_suspeito(texto)
        if autos:
            alertas.append({
                "nivel": _severidade_qa("autoconfronto_suspeito", "erro"),
                "codigo": "autoconfronto_suspeito",
                "msg": f"{len(autos)} autoconfronto(s) suspeito(s): {autos[0]}",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação autoconfronto_suspeito ignorada: {exc}")

    # 8c-33) Contradição interna de clube comprador/vendedor (v6.13.1)
    try:
        contr_tr = detectar_contradicao_transferencia_interna(texto)
        if contr_tr:
            alertas.append({
                "nivel": _severidade_qa("contradicao_transferencia_interna", "aviso"),
                "codigo": "contradicao_transferencia_interna",
                "msg": f"{len(contr_tr)} possível(is) inversão(ões) de transferência: {contr_tr[0]}",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação contradicao_transferencia_interna ignorada: {exc}")

    # 8c-34) Liderança pública substituída citada no presente sem contexto histórico (v6.13.1)
    try:
        lid_obs = detectar_lideranca_publica_desatualizada(texto)
        if lid_obs:
            alertas.append({
                "nivel": _severidade_qa("lideranca_publica_desatualizada", "erro"),
                "codigo": "lideranca_publica_desatualizada",
                "msg": f"{len(lid_obs)} liderança(s) pública(s) desatualizada(s): {lid_obs[0]}",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação lideranca_publica_desatualizada ignorada: {exc}")

    # 8c-35) Teasers puros sem dado concreto dentro do Giro Rápido (aviso conservador, v6.14.1)
    try:
        teasers_giro = detectar_giro_teasers_vazios(texto)
        if teasers_giro:
            alertas.append({
                "nivel": _severidade_qa("giro_teaser_vazio", "aviso"),
                "codigo": "giro_teaser_vazio",
                "msg": f"{len(teasers_giro)} teaser(s) sem dado concreto no Giro ({', '.join(teasers_giro[:4])})",
            })
    except Exception as exc:
        logger.debug(f"[QA] Verificação giro_teaser_vazio ignorada: {exc}")

    # 8d) Itens fora de escopo temático para o programa (ex.: games em Hackeando/Pipoca, política/saúde em Gol Contra)
    if prog_alvo:
        try:
            from .web_sources import eh_fora_de_escopo_programa

            fora_titulos = []
            for s in secoes:
                tit_s = s.get("titulo") or ""
                if not tit_s or _eh_secao_estrutural_para_escopo(tit_s):
                    for ln_s in s.get("linhas", [])[1:]:
                        if re.match(r"^\s*[-*•]\s+", ln_s):
                            item_s = re.sub(r"^\s*[-*•]\s+", "", ln_s).strip()
                            bloq, _ = eh_fora_de_escopo_programa(item_s, corpo=item_s, programa=prog_alvo)
                            if bloq:
                                fora_titulos.append(item_s[:45])
                    continue
                corpo_s = "\n".join(s.get("linhas", [])[1:])
                bloq_s, _ = eh_fora_de_escopo_programa(tit_s, corpo=corpo_s, programa=prog_alvo)
                if bloq_s:
                    fora_titulos.append(tit_s[:45])
            if fora_titulos:
                alertas.append({
                    "nivel": "aviso",
                    "codigo": "termo_fora_de_escopo",
                    "msg": f"Item(ns) fora de escopo para {prog_alvo}: {', '.join(fora_titulos[:3])}",
                })
        except Exception:
            pass

    return {
        "nome": nome,
        "kb": kb,
        "modo_notebooklm": modo,
        "noticias": noticias,
        "idioma": idioma,
        "alertas": alertas,
    }


# --- Compactação factual segura de mega-edições (>30 KB) ---------------------

PROMPT_COMPACTACAO_SECAO = {
    "pt": (
        "Você é um editor jornalístico de precisão. A edição de hoje está muito extensa e a seção Markdown abaixo "
        "contém excesso de texto/SEO. Compacte esta seção em jornalismo factual mais enxuto e direto (reduzindo cerca "
        "de 35% a 50% do tamanho), seguindo estas regras INVIOLÁVEIS:\n"
        "- Mantenha EXATAMENTE o título `##` original na linha 1 e TODOS os subtítulos `###` existentes "
        "(NUNCA exclua nenhuma matéria ou subtópico).\n"
        "- Preserve 100% das informações úteis: TODOS os números, datas, percentuais, valores monetários, "
        "nomes próprios, obras, cargos, fontes e declarações relevantes.\n"
        "- Corte APENAS enchimento de SEO, aberturas genéricas ('Se os fãs ainda tinham dúvidas...'), rodeios "
        "verbosos, adjetivos inflados e repetições de sinopse já conhecida.\n"
        "- Se houver transcrição longa de diálogo de cena/roteiro, relate em 1–2 parágrafos objetivos de prosa jornalística.\n"
        "- Mantenha formato 100% jornalístico factual em 3ª pessoa — PROIBIDO transformar em roteiro de podcast, "
        "diálogo de apresentadores ou opinião.\n"
        "- Devolva APENAS a seção Markdown compactada, sem cercas ``` e sem comentários extras."
    ),
    "en": (
        "You are a precision news editor. Output MUST be 100% English (NEVER Portuguese). "
        "Tighten this section into crisp factual journalism (reducing length by roughly "
        "35% to 50%), following these STRICT rules:\n"
        "- Keep the EXACT original `##` heading on line 1 and ALL existing `###` subheadings "
        "(NEVER drop any story or sub-item).\n"
        "- Preserve 100% of useful information: ALL numbers, dates, percentages, monetary values, proper names, "
        "titles, roles, sources, and key quotes.\n"
        "- Cut ONLY SEO padding, generic intros, wordy phrasing, and repetitive franchise recaps.\n"
        "- Keep 100% objective third-person journalism — NEVER turn it into a podcast script, host dialogue, or commentary.\n"
        "- Return ONLY the tightened Markdown section, with no ``` fences and no extra commentary."
    ),
}

_RE_SECAO_NAO_COMPACTAR = re.compile(
    r"^(?:resultados|fechamento\s+de\s+mercado|panorama\s+de\s+mercado|markets|"
    r"agenda|voz\s+dos|listener|enquete|daily\s+poll|"
    r"(?:principais\s+)?lan[çc]amentos|estreias\s+d[eo]|tudo\s+o\s+que\s+chega)\b",
    re.I,
)
_RE_VAZAMENTO_ROTEIRO_COMPACT = re.compile(
    r"(?:^\s*\*{0,2}(?:apresentador|host\s*\d|locutor|roteiro)\*{0,2}\s*:|"
    r"^\s*(?:aqui\s+est[áa]\s+a\s+se[çc][ãa]o|here\s+is\s+the\s+tightened))",
    re.I | re.M,
)


_VEICULOS_CITACAO_PADRAO = (
    "The Guardian", "Exame", "NeoFeed", "Bloomberg Línea", "Bloomberg", "Reuters",
    "InfoMoney", "Valor Econômico", "Valor", "Estadão", "Folha de S.Paulo", "Folha",
    "O Globo", "UOL", "CNN Brasil", "CNN", "BBC", "NYT", "The New York Times",
    "WSJ", "The Wall Street Journal", "Financial Times", "CNBC", "TechCrunch",
    "The Verge", "The Information", "The Canadian Press", "Toronto Star", "Globe and Mail",
    "Axios", "Wired", "Forbes", "TechRadar", "Sherwood Media", "Brazil Journal",
    "Seu Dinheiro", "Money Times", "InvestNews", "Metrópoles", "Poder360", "AFP", "G1",
)


def compilar_regex_citacao_veiculo():
    """Compila regex de citações parentéticas residuais de portais a partir de `config.json`."""
    cfg_lista = (getattr(config, "CONSOLIDACAO", None) or {}).get("veiculos_citacao_parentetica")
    veiculos = cfg_lista if isinstance(cfg_lista, (list, tuple)) and cfg_lista else _VEICULOS_CITACAO_PADRAO
    alternativas = []
    vistas = set()
    for item in sorted((str(v).strip() for v in veiculos if str(v).strip()), key=len, reverse=True):
        chave = item.lower()
        if chave in vistas:
            continue
        vistas.add(chave)
        padrao_item = re.escape(item).replace(r"\ ", r"\s+")
        alternativas.append(padrao_item)
    miolo = "|".join(alternativas)
    return re.compile(
        rf"[ \t]*\(\s*(?:(?:fonte|source|via)\s*:\s*|via\s+)?(?:{miolo})\s*\)[ \t]*(?=[.!?](?=\s|$)|$)",
        re.I | re.M,
    )


def _limpar_cercas_compact(texto):
    t = (texto or "").strip()
    m = re.match(r"^```(?:markdown|md)?\s*\n(.*?)\n```\s*$", t, flags=re.S | re.I)
    return m.group(1).strip() if m else t


def _validar_secao_compactada(orig, cand, titulo_h2):
    """Aceita a seção compactada SOMENTE se preservar título ##, todos ###, 100% dos números e >=75% das entidades."""
    cand = _limpar_cercas_compact(cand)
    if not cand or _RE_VAZAMENTO_ROTEIRO_COMPACT.search(cand):
        return None
    if len(cand) < max(240, int(len(orig) * 0.20)) or len(cand) > int(len(orig) * 0.92):
        return None

    linhas_cand = [l for l in cand.splitlines()]
    while linhas_cand and not linhas_cand[0].strip():
        linhas_cand.pop(0)
    if not linhas_cand or not linhas_cand[0].startswith("## "):
        return None
    tit_cand = linhas_cand[0][3:].strip()
    if SequenceMatcher(None, _sem_acento(titulo_h2), _sem_acento(tit_cand)).ratio() < 0.80:
        return None
    # Fixa exatamente o título ## original na linha 1
    linhas_cand[0] = f"## {titulo_h2}"
    cand_norm = "\n".join(linhas_cand).strip()

    # Todos os subtítulos ### devem permanecer presentes (zero subpauta cortada)
    h3_orig = [l[4:].strip() for l in orig.splitlines() if l.startswith("### ")]
    h3_cand = [l[4:].strip() for l in cand_norm.splitlines() if l.startswith("### ")]
    if h3_orig:
        if len(h3_cand) != len(h3_orig):
            return None
        for ho, hc in zip(h3_orig, h3_cand):
            so, sc = _sem_acento(ho), _sem_acento(hc)
            toks_o = {w for w in re.findall(r"[a-z0-9]{4,}", so)}
            toks_c = {w for w in re.findall(r"[a-z0-9]{4,}", sc)}
            overlap = (len(toks_o & toks_c) / len(toks_o)) if toks_o else 1.0
            if SequenceMatcher(None, so, sc).ratio() < 0.72 and overlap < 0.60:
                return None

    # Proibido introduzir URLs ou tabelas cruas ausentes na seção original
    if re.search(r"https?://|www\.", cand_norm) and not re.search(r"https?://|www\.", orig):
        return None
    if any(_RE_SEPARADOR_TABELA.match(l) for l in cand_norm.splitlines()) and not any(
        _RE_SEPARADOR_TABELA.match(l) for l in orig.splitlines()
    ):
        return None

    # 100% dos números originais preservados (em algarismos ou por extenso)
    nums_orig = set(_numeros(orig))
    nums_cand = set(_numeros(cand_norm)) | _extensos_no_texto(cand_norm)
    if nums_orig - nums_cand:
        return None

    # Retenção mínima de 75% das entidades/âncoras próprias
    _, ents_orig = _ancoras_pauta(orig)
    _, ents_cand = _ancoras_pauta(cand_norm)
    limpo_cand = _sem_acento(_limpar_md_pauta(cand_norm))
    if len(ents_orig) >= 4:
        hits = sum(1 for e in ents_orig if e in ents_cand or (len(e) >= 4 and e in limpo_cand))
        if hits / len(ents_orig) < 0.75:
            return None

    return cand_norm


PROMPT_COMPACTACAO_LOTE = {
    "pt": (
        "Você é um editor jornalístico de precisão. Compacte CADA seção delimitada por `<<<SECAO_k>>>` "
        "(reduzindo cerca de 35% a 50% do enchimento de SEO/rodeios), mantendo rigorosamente a mesma estrutura:\n"
        "- Devolva CADA seção precedida pelo mesmo marcador exato `<<<SECAO_k>>>` na ordem original.\n"
        "- Mantenha EXATAMENTE cada título `##` original e TODOS os subtítulos `###` existentes.\n"
        "- Preserve 100% dos números, datas, percentuais, moedas, nomes próprios, obras, cargos e citações relevantes.\n"
        "- Mantenha 3ª pessoa jornalística objetiva (PROIBIDO virar roteiro de podcast). Sem cercas ```."
    ),
    "en": (
        "You are a precision news editor. Output MUST be 100% English (NEVER Portuguese). "
        "Tighten EACH section delimited by `<<<SECAO_k>>>` "
        "(cutting ~35% to 50% of SEO filler/fluff) while keeping the exact same structure:\n"
        "- Return EACH section preceded by its exact `<<<SECAO_k>>>` marker in the original order.\n"
        "- Keep EVERY original `##` heading and ALL `###` subheadings intact.\n"
        "- Preserve 100% of numbers, dates, percentages, currencies, proper names, titles, roles, and key quotes.\n"
        "- Keep objective 3rd-person journalism (NEVER a podcast script). No ``` fences."
    ),
}


def _extrair_secoes_lote_compactado(resposta, qtd_secoes):
    """Extrai o mapa `{pos_1_based: bloco_md}` da resposta em lote delimitada por `<<<SECAO_k>>>`."""
    limpo = _limpar_cercas_compact(resposta)
    if not limpo:
        return {}
    partes = {}
    marcadores = list(re.finditer(r"<<<SECAO_(\d+)>>>\s*\n?", limpo, re.I))
    if marcadores:
        for i, m in enumerate(marcadores):
            idx_sec = int(m.group(1))
            ini = m.end()
            fim = marcadores[i + 1].start() if i + 1 < len(marcadores) else len(limpo)
            trecho = limpo[ini:fim].strip()
            if trecho and 1 <= idx_sec <= qtd_secoes:
                partes[idx_sec] = trecho
        return partes

    # Fallback seguro: se a IA omitiu os marcadores mas manteve exatamente `qtd_secoes` blocos `## `
    blocos_h2 = [b.strip() for b in re.split(r"(?m)^(?=##\s+)", limpo) if b.strip().startswith("## ")]
    if len(blocos_h2) == qtd_secoes:
        return {i + 1: b for i, b in enumerate(blocos_h2)}
    return {}


def compactar_mega_edicao_detalhado(
    md,
    idioma="pt",
    compactar=None,
    limite_bytes=30000,
    min_chars_secao=1800,
    max_secoes=8,
    tamanho_lote=4,
):
    """Compacta seções extensas em mega-edições (>limite_bytes) em lotes de até 3–4 seções/chamada."""
    bytes_antes = len((md or "").encode("utf-8"))
    info = {
        "acionada": False,
        "secoes_compactadas": [],
        "bytes_antes": bytes_antes,
        "bytes_depois": bytes_antes,
        "chamadas_ia": 0,
    }
    if not md or not compactar or bytes_antes <= limite_bytes:
        return md, info

    pre, secoes = dividir_secoes(md)
    if not secoes:
        return md, info

    elegiveis = []
    for idx, s in enumerate(secoes):
        if not _eh_secao_noticia(s) or _RE_SECAO_NAO_COMPACTAR.match(s["titulo"]):
            continue
        bloco = "\n".join(s["linhas"]).strip()
        if len(bloco) >= min_chars_secao:
            elegiveis.append((idx, len(bloco)))

    if not elegiveis:
        return md, info

    elegiveis.sort(key=lambda x: x[1], reverse=True)
    alvo_indices = [idx for idx, _ in elegiveis[:max_secoes]]
    lang_key = "en" if idioma == "en" else "pt"
    prompt_ind = PROMPT_COMPACTACAO_SECAO[lang_key]
    prompt_lote = PROMPT_COMPACTACAO_LOTE[lang_key]
    alvo_bytes = int(limite_bytes * 0.90)
    bytes_atual = bytes_antes
    lote_max = max(1, min(int(tamanho_lote or 4), 4))

    pendentes_individuais = []

    if len(alvo_indices) >= 2 and lote_max >= 2:
        for pos_ini in range(0, len(alvo_indices), lote_max):
            if bytes_atual <= alvo_bytes:
                break
            grupo_idxs = alvo_indices[pos_ini:pos_ini + lote_max]
            if len(grupo_idxs) == 1:
                pendentes_individuais.append(grupo_idxs[0])
                continue
            blocos_orig = ["\n".join(secoes[idx]["linhas"]).strip() for idx in grupo_idxs]
            payload_lote = "\n\n".join(
                f"<<<SECAO_{k}>>>\n{bloco_orig}" for k, bloco_orig in enumerate(blocos_orig, 1)
            )
            try:
                info["chamadas_ia"] += 1
                resp_lote = compactar(payload_lote, prompt_lote)
                mapa_resp = _extrair_secoes_lote_compactado(resp_lote, len(grupo_idxs))
            except Exception:
                mapa_resp = {}

            for k, (idx, bloco_orig) in enumerate(zip(grupo_idxs, blocos_orig), 1):
                if bytes_atual <= alvo_bytes:
                    break
                cand_k = mapa_resp.get(k)
                validado = _validar_secao_compactada(bloco_orig, cand_k, secoes[idx]["titulo"]) if cand_k else None
                if not validado:
                    pendentes_individuais.append(idx)
                    continue
                delta = len(bloco_orig.encode("utf-8")) - len(validado.encode("utf-8"))
                if delta <= 0:
                    continue
                secoes[idx] = {"titulo": secoes[idx]["titulo"], "linhas": validado.splitlines()}
                bytes_atual -= delta
                info["secoes_compactadas"].append(secoes[idx]["titulo"])
    else:
        pendentes_individuais = alvo_indices

    for idx in pendentes_individuais:
        if bytes_atual <= alvo_bytes:
            break
        bloco_orig = "\n".join(secoes[idx]["linhas"]).strip()
        try:
            info["chamadas_ia"] += 1
            resp = compactar(bloco_orig, prompt_ind)
        except Exception:
            continue
        validado = _validar_secao_compactada(bloco_orig, resp, secoes[idx]["titulo"])
        if not validado:
            continue
        delta = len(bloco_orig.encode("utf-8")) - len(validado.encode("utf-8"))
        if delta <= 0:
            continue
        secoes[idx] = {"titulo": secoes[idx]["titulo"], "linhas": validado.splitlines()}
        bytes_atual -= delta
        info["secoes_compactadas"].append(secoes[idx]["titulo"])

    if not info["secoes_compactadas"]:
        return md, info

    partes = []
    if pre:
        partes.append("\n".join(pre).strip())
    for s in secoes:
        partes.append("\n".join(s["linhas"]).strip())
    novo_md = re.sub(r"\n{3,}", "\n\n", "\n\n".join(p for p in partes if p)).strip()
    info["acionada"] = True
    info["bytes_depois"] = len(novo_md.encode("utf-8"))
    return novo_md, info


# --- Saneamento estrutural + Auto-correção cirúrgica de listas extensas ---

_RE_SEPARADOR_ORFAO = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_RE_VALOR_CURTO_UNIDADE = re.compile(r"(?:(?:R|US)?\$\s*\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*%)", re.I)

PROMPT_REESTRUTURACAO_LISTA = {
    "pt": (
        "Você é um editor jornalístico de precisão. Reorganize APENAS o trecho de lista extensa abaixo "
        "(informado com o título da seção apenas como contexto) para que fique natural e fluido para leitura em podcast:\n"
        "- Quebre em subgrupos `###` curtos (NO MÁXIMO 5 bullets por subgrupo) OU converta em 2 a 3 parágrafos jornalísticos corridos.\n"
        "- PROIBIDO repetir o título `##` principal ou criar novos `##`.\n"
        "- PROIBIDO usar sufixos artificiais como `- Parte 1`, `- Parte 2`, `(Parte 1)` nos subtítulos `###`; use categorias editoriais naturais.\n"
        "- PROIBIDO inventar subtítulos `###` geográficos/temáticos desconexos do `##` pai (ex.: `Potências do Futebol Sul-Americano`, `Países Andinos`); em tabela/ranking auxiliar da mesma matéria, condense em parágrafo corrido ou sublista curta preservando os principais números.\n"
        "- PROIBIDO alterar, omitir, arredondar ou inventar QUALQUER número, valor, percentual, moeda, data, nome próprio ou fato.\n"
        "- PROIBIDO criar tabelas (`|`), cercas ``` ou diálogos de apresentadores. Devolva SOMENTE o trecho reorganizado."
    ),
    "en": (
        "You are a precision news editor. Output MUST be 100% English (NEVER Portuguese). "
        "Reorganize ONLY the long bullet list snippet below "
        "(section heading provided purely for context) so it flows naturally for podcast audio:\n"
        "- Split into short `###` subgroups (AT MOST 5 bullets per subgroup) OR rewrite as 2 to 3 smooth journalistic paragraphs.\n"
        "- FORBIDDEN to repeat the parent `##` heading or create new `##` headings.\n"
        "- FORBIDDEN to use artificial suffixes like `- Part 1`, `- Part 2`, `(Part 1)` in `###` subheadings; use natural editorial categories.\n"
        "- FORBIDDEN to invent geographic/thematic `###` subheadings disconnected from the parent `##`; for auxiliary rankings/tables inside the same story, condense into smooth prose or a concise bullet list keeping the key figures.\n"
        "- FORBIDDEN to alter, omit, round, or invent ANY number, figure, percentage, currency, date, proper name, or fact.\n"
        "- FORBIDDEN to emit tables (`|`), ``` fences, or host dialogue. Return ONLY the reorganized snippet."
    ),
}


def aplicar_limpeza_estrutural_pos_auditoria(md, idioma="pt", programa=""):
    """Executa 1 passagem determinística (0 tokens LLM) removendo lixo estrutural e memórias contraditórias."""
    if not md or not str(md).strip():
        return md
    try:
        from .consolidacao import _dividir_h2, sanitizar_markdown_final
        from .memoria_editorial import detectar_contradicao_memoria_secao

        atual = str(md)
        # Primeiro remove callbacks de memória contraditórios detectados após a injeção.
        if _RE_BLOCO_MEMORIA_CENTRAL.search(atual):
            secoes = _dividir_h2(atual)
            blocos_limpos = []
            removidos_mem = 0
            for s in secoes:
                linhas_s = list(s.get("linhas") or [])
                if not s.get("titulo"):
                    if linhas_s:
                        blocos_limpos.append("\n".join(linhas_s))
                    continue
                linhas_mem = [ln for ln in linhas_s[1:] if _RE_BLOCO_MEMORIA_CENTRAL.match(ln.strip())]
                if linhas_mem:
                    corpo_sem_mem = "\n".join(
                        ln for ln in linhas_s[1:] if not _RE_BLOCO_MEMORIA_CENTRAL.match(ln.strip())
                    ).strip()
                    linhas_filtradas = [linhas_s[0]]
                    for ln in linhas_s[1:]:
                        if _RE_BLOCO_MEMORIA_CENTRAL.match(ln.strip()):
                            motivo = detectar_contradicao_memoria_secao(
                                texto_secao=corpo_sem_mem,
                                texto_memoria=ln,
                                titulo_secao=s.get("titulo") or "",
                            )
                            if motivo:
                                removidos_mem += 1
                                logger.warning(
                                    f"Limpeza pós-auditoria: removido callback contraditório em '{s.get('titulo')}' ({motivo})."
                                )
                                continue
                        linhas_filtradas.append(ln)
                    linhas_s = linhas_filtradas
                blocos_limpos.append("\n".join(linhas_s))
            if removidos_mem:
                atual = re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocos_limpos if b.strip())).strip()

        # Quando houver evento duplicado residual pós-auditoria, consolida via mesma regra sem gastar LLM.
        from .consolidacao import consolidar_secoes_mesmo_assunto_detalhado, encontrar_secoes_evento_duplicado

        if encontrar_secoes_evento_duplicado(atual):
            atual, _ = consolidar_secoes_mesmo_assunto_detalhado(atual)

        # Reaplica a bateria determinística unificada (meta-texto, tags vazadas, ativos duplicados, bullets ocos, enquetes, giros e cabeçalhos vazios).
        atual = sanitizar_markdown_final(atual, idioma=idioma, consolidar=True, programa=programa)
        atual = sanitizar_markdown_estrutural(atual)
        try:
            from .consolidacao import (
                condensar_listas_longas_materia,
                converter_paragrafos_giro_em_bullets,
                descolar_e_reorganizar_giro,
                remover_tags_entidade_vazadas,
            )

            atual = remover_tags_entidade_vazadas(atual)
            atual, _ = converter_paragrafos_giro_em_bullets(atual)
            atual = descolar_e_reorganizar_giro(atual, programa=programa, idioma=idioma, consolidar=True)
            atual, _ = condensar_listas_longas_materia(atual, idioma=idioma)
        except Exception:
            pass
        try:
            from .grounding import podar_vinculos_fantasmas_ancora

            atual, _ = podar_vinculos_fantasmas_ancora(atual)
        except Exception:
            pass
        return atual
    except Exception as exc:
        logger.warning(f"Erro na limpeza estrutural pós-auditoria (fail-open): {exc}")
        return md


def sanitizar_markdown_estrutural(texto):
    """Remove determinísticamente cabeçalhos `##` e `###` vazios (0 tokens LLM) e normaliza quebras."""
    if not texto or not texto.strip():
        return texto

    linhas = [ln for ln in texto.splitlines() if not re.match(r"^\s*#{2,3}\s*$", ln)]
    for _ in range(5):
        nova_lista = []
        alterado = False
        em_codigo = False
        i = 0
        total = len(linhas)
        while i < total:
            linha = linhas[i]
            if linha.strip().startswith("```"):
                em_codigo = not em_codigo
                nova_lista.append(linha)
                i += 1
                continue
            if not em_codigo:
                mc = _RE_CABECALHO_SEC.match(linha)
                if mc and len(mc.group(1)) in (2, 3):
                    nivel = len(mc.group(1))
                    j = i + 1
                    while j < total:
                        lj = linhas[j]
                        if lj.strip().startswith("```"):
                            break
                        if not lj.strip() or _RE_SEPARADOR_ORFAO.match(lj):
                            j += 1
                            continue
                        break
                    if j >= total:
                        alterado = True
                        i = j
                        continue
                    mc_prox = _RE_CABECALHO_SEC.match(linhas[j])
                    if mc_prox and len(mc_prox.group(1)) <= nivel:
                        alterado = True
                        i = j
                        continue
            nova_lista.append(linha)
            i += 1
        linhas = nova_lista
        if not alterado:
            break

    while linhas and (not linhas[-1].strip() or _RE_SEPARADOR_ORFAO.match(linhas[-1])):
        linhas.pop()

    resultado = re.sub(r"\n{3,}", "\n\n", "\n".join(linhas)).strip()
    try:
        from .consolidacao import remover_subsecoes_h3_vazias_ou_duplicadas

        resultado, _ = remover_subsecoes_h3_vazias_ou_duplicadas(resultado)
    except Exception as exc:
        logger.debug(f"[QA] Verificação memoria_callback_truncado ignorada: {exc}")
    return resultado


def _eh_secao_estrutural_para_escopo(titulo):
    return bool(
        re.match(
            r"^(?:resultados|agenda|fechamento\s+de\s+mercado|panorama\s+de\s+mercado|markets|"
            r"giro|tour\s+de\s+manchetes|tiros\s+r[áa]pidos|notas\s+(?:curtas|r[áa]pidas)|"
            r"quick\s+(?:picks?|takes?)|hoje\s+eu\s+aprendi|pensei\s+no\s+chuveiro)\b",
            (titulo or "").strip(),
            re.I,
        )
    )


def validar_roteiro_md(
    md,
    programa="",
    nome="",
    idioma="pt",
    alertas_grounding=None,
    auto_corrigir=True,
    reparar=None,
):
    """Validador final pré-NotebookLM: checa e auto-corrige datas, `###`, Giro, tags de imagem e escopo.

    Retorna `(markdown_validado, relatorio_qa)` com `correcoes_aplicadas` e `warnings_roteiro`.
    """
    atual = (md or "").strip()
    prog_alvo = (programa or re.sub(r"\s+(?:[TS]\d+\s+)?#\d+.*$", "", str(nome or ""), flags=re.I).strip()).strip()
    correcoes = []
    warnings_rot = []

    if not atual:
        qa_vazio = auditar_markdown_qa(atual, nome=nome or prog_alvo, idioma=idioma, alertas_grounding=alertas_grounding, programa=prog_alvo)
        qa_vazio["correcoes_aplicadas"] = correcoes
        qa_vazio["warnings_roteiro"] = warnings_rot
        return atual, qa_vazio

    # (a) Consistência dia da semana vs. data real do calendário
    try:
        from .consolidacao import validar_e_corrigir_datas_calendario

        novo_dt, inc_datas = validar_e_corrigir_datas_calendario(atual, idioma=idioma, corrigir=auto_corrigir)
        if inc_datas:
            desc_d = "; ".join(f"{i['encontrado']} -> {i['corrigido']} ({i['data']})" for i in inc_datas[:3])
            if auto_corrigir and novo_dt != atual:
                atual = novo_dt
                correcoes.append(f"data_calendario: {desc_d}")
                logger.warning(f"[yellow]⚠ [validar_roteiro_md] Dia da semana corrigido: {escape(desc_d)}[/yellow]")
            else:
                warnings_rot.append(f"data_calendario: {desc_d}")
                logger.warning(f"[yellow]⚠ [validar_roteiro_md] Dia da semana inconsistente: {escape(desc_d)}[/yellow]")
    except Exception as exc:
        logger.debug(f"[validar_roteiro_md] Checagem de data ignorada ({exc}).")

    # (b) Zero ### vazio ou duplicado
    try:
        from .consolidacao import remover_subsecoes_h3_vazias_ou_duplicadas

        sem_vazio = sanitizar_markdown_estrutural(atual)
        sem_h3, info_h3 = remover_subsecoes_h3_vazias_ou_duplicadas(sem_vazio)
        if sem_h3 != atual:
            if auto_corrigir:
                atual = sem_h3
                correcoes.append(
                    f"h3_estrutural: vazios={info_h3.get('h3_vazios_removidos', 0)}, "
                    f"dups={info_h3.get('h3_duplicados_removidos', 0)}"
                )
            else:
                warnings_rot.append("h3_vazio_ou_duplicado")
    except Exception as exc:
        logger.debug(f"[validar_roteiro_md] Checagem de ### ignorada ({exc}).")

    # (b2) Zero enquete interna ou pesquisa com ouvintes vazada da newsletter original
    try:
        from .consolidacao import remover_enquetes_e_feedback_newsletter

        sem_enq = remover_enquetes_e_feedback_newsletter(atual)
        if sem_enq != atual:
            if auto_corrigir:
                atual = sanitizar_markdown_estrutural(sem_enq)
                correcoes.append("enquete_fonte_removida")
            else:
                warnings_rot.append("enquete_fonte_vazada")
    except Exception as exc:
        logger.debug(f"[validar_roteiro_md] Checagem de enquete ignorada ({exc}).")

    # (c) Zero duplicata entre destaques e Giro + unificação de múltiplos Giros + bullets `- ` + teto do Giro
    try:
        from .consolidacao import (
            deduplicar_giros_contra_manchetes,
            filtrar_bullets_ocos_sem_fato,
            limitar_itens_giro_markdown,
            normalizar_e_deduplicar_giro,
            remover_subtitulos_genericos_redundantes_giro,
            unificar_secoes_giro_duplicadas,
        )

        giro_unif, info_unif_g = unificar_secoes_giro_duplicadas(atual)
        giro_sem_ocos = filtrar_bullets_ocos_sem_fato(giro_unif)
        giro_norm, st_g = normalizar_e_deduplicar_giro(giro_sem_ocos)
        giro_dedup = deduplicar_giros_contra_manchetes(giro_norm)
        giro_lim, remov_teto_giro = limitar_itens_giro_markdown(giro_dedup, programa=programa)
        giro_final, _ = remover_subtitulos_genericos_redundantes_giro(giro_lim, programa=programa, idioma=idioma)
        if giro_final != atual:
            if auto_corrigir:
                atual = sanitizar_markdown_estrutural(giro_final)
                detalhe_giro = (
                    f"giro_dedup: unif={info_unif_g.get('unificadas', 0)}, "
                    f"bullets_pad={st_g.get('bullets_padronizados', 0)}, "
                    f"dups_internos={st_g.get('duplicados_removidos', 0)}"
                )
                if remov_teto_giro > 0:
                    detalhe_giro += f", teto_giro_removidos={remov_teto_giro}"
                correcoes.append(detalhe_giro)
            else:
                warnings_rot.append("giro_duplicado_ou_nao_padronizado")
    except Exception as exc:
        logger.debug(f"[validar_roteiro_md] Checagem de Giro ignorada ({exc}).")

    # (d) Zero tag [Descrição da Imagem: ...] na memória ou corpo
    try:
        linhas_limpas = []
        remov_img = 0
        for ln in atual.splitlines():
            if _RE_IMG_DESC.search(ln):
                nova_ln = re.sub(r"\s{2,}", " ", _RE_IMG_DESC.sub("", ln)).strip()
                remov_img += 1
                if nova_ln and not re.match(r"^>\s*\*\*Mem[óo]ria Central do Caos:\*\*[^—]*—\s*\.?$", nova_ln, re.I):
                    linhas_limpas.append(nova_ln)
                continue
            linhas_limpas.append(ln)
        if remov_img:
            if auto_corrigir:
                atual = re.sub(r"\n{3,}", "\n\n", "\n".join(linhas_limpas)).strip()
                correcoes.append(f"descricao_imagem_removida: {remov_img}")
                logger.warning(f"[yellow]⚠ [validar_roteiro_md] {remov_img} tag(s) de descrição de imagem removida(s).[/yellow]")
            else:
                warnings_rot.append(f"descricao_imagem_residual: {remov_img}")
    except Exception as exc:
        logger.debug(f"[validar_roteiro_md] Checagem de imagem ignorada ({exc}).")

    # (e) Zero termo bloqueado de escopo
    if prog_alvo:
        try:
            from .consolidacao import remover_itens_fora_de_escopo

            sem_escopo, info_esc = remover_itens_fora_de_escopo(atual, programa=prog_alvo)
            if info_esc:
                amostra_esc = ", ".join(r.get("titulo", "")[:35] for r in info_esc[:3])
                if auto_corrigir and sem_escopo != atual:
                    atual = sanitizar_markdown_estrutural(sem_escopo)
                    correcoes.append(f"escopo_filtrado ({len(info_esc)}): {amostra_esc}")
                    logger.warning(
                        f"[yellow]⚠ [validar_roteiro_md] Removido(s) {len(info_esc)} item(ns) fora de escopo "
                        f"em {escape(prog_alvo)}: {escape(amostra_esc)}[/yellow]"
                    )
                else:
                    warnings_rot.append(f"termo_fora_de_escopo: {amostra_esc}")
                    logger.warning(
                        f"[yellow]⚠ [validar_roteiro_md] Item(ns) fora de escopo em {escape(prog_alvo)}: "
                        f"{escape(amostra_esc)}[/yellow]"
                    )
        except Exception as exc_esc:
            logger.debug(f"[validar_roteiro_md] Checagem de escopo ignorada ({exc_esc}).")

    # (f) Remover rótulos genéricos de entidade em qualquer programa: (Company), (Union), (Team), (YouTube Channel)...
    if auto_corrigir:
        try:
            from .grounding import remover_rotulos_genericos_entidades

            sem_rot, rot_rem = remover_rotulos_genericos_entidades(atual)
            if rot_rem and sem_rot != atual:
                atual = sem_rot
                correcoes.append(f"rotulos_genericos_removidos ({len(rot_rem)}): {', '.join(rot_rem[:3])}")
        except Exception as exc_rot:
            logger.debug(f"[validar_roteiro_md] Limpeza de rótulos genéricos ignorada ({exc_rot}).")

    # (g) Em episódios idioma='en', detectar vazamento PT-BR e reparar apenas as linhas afetadas em inglês
    if str(idioma or "pt").strip().lower().startswith("en"):
        vaz_pt = _detectar_vazamento_portugues_en(atual)
        if vaz_pt:
            if auto_corrigir and reparar is not None:
                linhas_doc = atual.splitlines()
                alvos = []
                for idx_l, ln in enumerate(linhas_doc):
                    if _detectar_vazamento_portugues_en(ln):
                        alvos.append((idx_l, ln))
                if alvos:
                    payload = "\n".join(f"<<<LN_{idx_l}>>>\n{ln}" for idx_l, ln in alvos)
                    prompt_en = (
                        "Output MUST be 100% English (NEVER Portuguese). Translate and edit ONLY the numbered excerpts "
                        "below from Portuguese into crisp, objective 3rd-person English journalism matching the rest of the "
                        "episode. Preserve 100% of proper names, numbers, dates, currencies, bullet formatting (`- **Title:** ...`), "
                        "and return EACH item prefixed with its exact `<<<LN_k>>>` marker. NEVER attach generic tags like "
                        "`(Company)`, `(Union)`, `(Team)`, or `(YouTube Channel)`."
                    )
                    try:
                        resp_rep = reparar(payload, prompt_en) or ""
                        substituidos = {}
                        blocos = list(re.finditer(r"<<<LN_(\d+)>>>\s*\n?", resp_rep))
                        for b_i, mb in enumerate(blocos):
                            idx_ln = int(mb.group(1))
                            ini_b = mb.end()
                            fim_b = blocos[b_i + 1].start() if b_i + 1 < len(blocos) else len(resp_rep)
                            txt_b = resp_rep[ini_b:fim_b].strip()
                            if txt_b and not _detectar_vazamento_portugues_en(txt_b):
                                substituidos[idx_ln] = txt_b
                        if substituidos:
                            novas_linhas = [substituidos.get(i, ln) for i, ln in enumerate(linhas_doc)]
                            cand_en = "\n".join(novas_linhas).strip()
                            if not (set(_numeros(atual)) - set(_numeros(cand_en))):
                                atual = cand_en
                                correcoes.append(f"vazamento_pt_reparado_en ({len(substituidos)} trecho(s))")
                    except Exception as exc_rep_en:
                        logger.debug(f"[validar_roteiro_md] Reparo EN falhou (fail-open): {exc_rep_en}")
            if _detectar_vazamento_portugues_en(atual):
                warnings_rot.append(f"vazamento_portugues_en: {len(_detectar_vazamento_portugues_en(atual))} trecho(s)")

    qa_res = auditar_markdown_qa(
        atual,
        nome=nome or prog_alvo,
        idioma=idioma,
        alertas_grounding=alertas_grounding,
        programa=prog_alvo,
    )
    for al_num in qa_res.get("alertas") or []:
        if al_num.get("codigo") in (
            "lista_numerada_quebrada",
            "memoria_callback_truncado",
            "enquete_fonte_vazada",
            "giro_duplicado_ou_paragrafo_solto",
            "giro_sem_bullets",
            "giro_duplicado_secoes",
            "paragrafo_orfao_resultados",
            "giro_requenta_pauta_principal",
        ):
            cod = al_num.get("codigo")
            warnings_rot.append(f"{cod}: {al_num.get('msg', '')}")
            logger.warning(f"[yellow]⚠ [validar_roteiro_md] {escape(al_num.get('msg', ''))}[/yellow]")
    qa_res["correcoes_aplicadas"] = correcoes
    qa_res["warnings_roteiro"] = warnings_rot
    return atual, qa_res


def _eh_titulo_giro_bloco(titulo_h2):
    return bool(
        re.match(
            r"^(?:tour\s+de\s+manchetes|giro\s+(?:de\s+not[íi]cias|r[áa]pido|esportivo|pelo\s+mundo)|"
            r"notas\s+(?:curtas|r[áa]pidas)|rapidinhas|tiros\s+r[áa]pidos|quick\s+(?:picks|takes|hits)|highlights)\b",
            (titulo_h2 or "").strip(),
            re.I,
        )
    )


def encontrar_blocos_lista_extensa(texto, min_bullets=10):
    """Localiza blocos contíguos com `>= min_bullets` itens, mantendo o título `##`/`###` de contexto."""
    if not texto or not texto.strip():
        return []
    linhas = texto.splitlines()
    blocos = []
    em_codigo = False
    titulo_h2 = ""
    titulo_h3 = ""
    inicio_seq = None

    def _fechar_seq(fim_idx):
        if inicio_seq is not None and (fim_idx - inicio_seq) >= min_bullets:
            qtd = fim_idx - inicio_seq
            # Alinhado ao alerta `lista_longa` (> 12 bullets): Giros achatados de até 12 bullets não disparam reestruturação IA.
            if _eh_titulo_giro_bloco(titulo_h2) and qtd <= 12:
                return
            blocos.append({
                "inicio": inicio_seq,
                "fim": fim_idx,
                "qtd_bullets": qtd,
                "titulo_h2": titulo_h2,
                "titulo_h3": titulo_h3,
                "bloco": "\n".join(linhas[inicio_seq:fim_idx]),
            })

    for idx, linha in enumerate(linhas):
        if linha.strip().startswith("```"):
            _fechar_seq(idx)
            inicio_seq = None
            em_codigo = not em_codigo
            continue
        if em_codigo:
            continue
        mc = _RE_CABECALHO_SEC.match(linha)
        if mc:
            _fechar_seq(idx)
            inicio_seq = None
            nivel = len(mc.group(1))
            tit = mc.group(2).strip()
            if nivel == 2:
                titulo_h2 = tit
                titulo_h3 = ""
            elif nivel == 3:
                titulo_h3 = tit
            elif nivel == 1:
                titulo_h2 = ""
                titulo_h3 = ""
            continue
        if _RE_BULLET.match(linha):
            if inicio_seq is None:
                inicio_seq = idx
        else:
            _fechar_seq(idx)
            inicio_seq = None

    _fechar_seq(len(linhas))
    return blocos


def _maior_sequencia_bullets(texto):
    seq_max, seq_cur = 0, 0
    for linha in (texto or "").splitlines():
        if _RE_BULLET.match(linha):
            seq_cur += 1
            seq_max = max(seq_max, seq_cur)
        else:
            seq_cur = 0
    return seq_max


def validar_bloco_lista_reescrito(bloco_orig, candidato, titulo_h2="", max_bullets_permitidos=6):
    """Aceita a reescrita SOMENTE se reduzir a lista, não criar `##` novos e preservar 100% dos números e entidades."""
    cand = _limpar_cercas_compact(candidato)
    if not cand or _RE_VAZAMENTO_ROTEIRO_COMPACT.search(cand):
        return None

    linhas_cand = cand.splitlines()
    while linhas_cand and not linhas_cand[0].strip():
        linhas_cand.pop(0)
    if linhas_cand and linhas_cand[0].startswith("## "):
        tit_cand = linhas_cand[0][3:].strip()
        if not titulo_h2 or SequenceMatcher(None, _sem_acento(titulo_h2), _sem_acento(tit_cand)).ratio() >= 0.70:
            linhas_cand.pop(0)
            while linhas_cand and not linhas_cand[0].strip():
                linhas_cand.pop(0)
    cand_norm = "\n".join(linhas_cand).strip()
    if not cand_norm:
        return None

    # Proibido criar cabeçalhos `#` ou `##` novos dentro do miolo
    if any(re.match(r"^#{1,2}\s+\S", l) for l in cand_norm.splitlines()):
        return None

    # Proibido introduzir tabelas ou URLs ausentes no bloco original
    if any(_RE_SEPARADOR_TABELA.match(l) for l in cand_norm.splitlines()) and not any(
        _RE_SEPARADOR_TABELA.match(l) for l in bloco_orig.splitlines()
    ):
        return None
    if re.search(r"https?://|www\.", cand_norm) and not re.search(r"https?://|www\.", bloco_orig):
        return None

    # A lista extensa precisa ter sido efetivamente quebrada/reduzida
    if _maior_sequencia_bullets(cand_norm) > max_bullets_permitidos:
        return None

    # Proporção de tamanho razoável (evita truncamento ou alucinação longa)
    if len(cand_norm) < max(80, int(len(bloco_orig) * 0.50)) or len(cand_norm) > int(len(bloco_orig) * 2.2):
        return None

    # Remove apenas marcadores iniciais de bullet (-, *, 1.) ao extrair números de conteúdo
    orig_sem_marc = re.sub(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+", "", bloco_orig)
    nums_orig = set(_numeros(orig_sem_marc))
    nums_cand = set(_numeros(cand_norm)) | _extensos_no_texto(cand_norm)
    if nums_orig - nums_cand:
        return None

    # Checagem extra para números curtos com moeda ou percentual (ex.: 5%, R$ 5)
    orig_sem_esc = re.sub(r"\\\$", "$", orig_sem_marc)
    unidades_orig = {re.sub(r"\s+", "", m.group(0)).lower() for m in _RE_VALOR_CURTO_UNIDADE.finditer(orig_sem_esc)}
    if unidades_orig:
        cand_sem_esp = re.sub(r"\s+", "", re.sub(r"\\\$", "$", cand_norm)).lower()
        for un in unidades_orig:
            un_alt = un.replace(".", ",") if "." in un else un.replace(",", ".")
            if un not in cand_sem_esp and un_alt not in cand_sem_esp:
                return None

    # Preservação >= 80% de entidades-chave / âncoras próprias
    _, ents_orig = _ancoras_pauta(orig_sem_marc)
    _, ents_cand = _ancoras_pauta(cand_norm)
    limpo_cand = _sem_acento(_limpar_md_pauta(cand_norm))
    if len(ents_orig) >= 3:
        hits = sum(1 for e in ents_orig if e in ents_cand or (len(e) >= 4 and e in limpo_cand))
        if hits / len(ents_orig) < 0.80:
            return None

    return cand_norm


def reestruturar_listas_extensas_detalhado(
    texto,
    idioma="pt",
    reestruturar=None,
    min_bullets=10,
    max_bullets_permitidos=6,
):
    """Auto-corrige cirurgicamente apenas blocos com listas extensas, com gate de integridade e fallback."""
    info = {
        "acionada": False,
        "blocos_detectados": 0,
        "blocos_corrigidos": 0,
        "blocos_rejeitados": 0,
        "blocos_falhos": 0,
        "chamadas_ia": 0,
        "secoes_afetadas": [],
    }
    if not texto or not texto.strip():
        return texto, info

    blocos = encontrar_blocos_lista_extensa(texto, min_bullets=min_bullets)
    info["blocos_detectados"] = len(blocos)
    if not blocos or not reestruturar:
        return texto, info

    lang_key = "en" if idioma == "en" else "pt"
    prompt = PROMPT_REESTRUTURACAO_LISTA[lang_key]
    linhas = texto.splitlines()

    # Substituição de baixo para cima para preservar os índices dos blocos anteriores
    for blk in reversed(blocos):
        ctx_linhas = []
        if blk["titulo_h2"]:
            ctx_linhas.append(f"Seção: {blk['titulo_h2']}" if lang_key == "pt" else f"Section: {blk['titulo_h2']}")
        if blk["titulo_h3"]:
            ctx_linhas.append(f"Subseção: {blk['titulo_h3']}" if lang_key == "pt" else f"Subsection: {blk['titulo_h3']}")
        ctx_linhas.append("")
        ctx_linhas.append(blk["bloco"])
        entrada_bloco = "\n".join(ctx_linhas).strip()

        try:
            info["chamadas_ia"] += 1
            resp = reestruturar(entrada_bloco, prompt)
        except Exception:
            info["blocos_falhos"] += 1
            continue

        validado = validar_bloco_lista_reescrito(
            blk["bloco"],
            resp,
            titulo_h2=blk["titulo_h2"],
            max_bullets_permitidos=max_bullets_permitidos,
        )
        if not validado:
            info["blocos_rejeitados"] += 1
            continue

        novas_linhas = validado.splitlines()
        if blk["inicio"] > 0 and linhas[blk["inicio"] - 1].strip():
            novas_linhas = [""] + novas_linhas
        if blk["fim"] < len(linhas) and linhas[blk["fim"]].strip():
            novas_linhas = novas_linhas + [""]
        linhas[blk["inicio"]:blk["fim"]] = novas_linhas
        info["blocos_corrigidos"] += 1
        if blk["titulo_h2"] and blk["titulo_h2"] not in info["secoes_afetadas"]:
            info["secoes_afetadas"].append(blk["titulo_h2"])

    if not info["blocos_corrigidos"]:
        return texto, info

    info["acionada"] = True
    novo_texto = re.sub(r"\n{3,}", "\n\n", "\n".join(linhas)).strip()
    return novo_texto, info


CODIGOS_AUDITOR_SEMANTICO = frozenset({
    "contradicao_temporal",
    "contradicao_numerica",
    "entidade_corrompida",
    "redundancia_interna",
})

CODIGOS_QA_REPARAVEIS = frozenset({
    "giro_sem_bullets",
    "giro_duplicado_ou_paragrafo_solto",
    "giro_duplicado_secoes",
    "paragrafo_orfao_resultados",
    "giro_requenta_pauta_principal",
    "enquete_fonte_vazada",
    "secao_enquete_vazada",
    "subsecao_desconexa",
    "vazamento_portugues_en",
    "vazamento_ingles_pt",
    "secao_metatexto",
    "ativo_mercado_duplicado",
    "memoria_contraditoria",
    "bullet_oco_sem_fato",
    "bullet_duplicado_giro",
    "paragrafo_redundante_secao",
    "secao_clickbait_ou_lista_vazia",
    "secao_evento_duplicado",
    "titulo_newsletter_vazado",
    "titulo_coluna_newsletter",
    "quiz_visual_ou_incompleto",
    "bullets_colados_mesma_linha",
    "primeira_pessoa_newsletter",
    "tag_entidade_vazada",
    "futuro_para_data_passada",
    "cargo_desatualizado_entidade",
    "memoria_callback_truncado",
    "contradicao_temporal",
    "contradicao_numerica",
    "entidade_corrompida",
    "redundancia_interna",
})

_PROMPT_AUDITOR_SEMANTICO = {
    "pt": (
        "Você é o Auditor Semântico de Consistência do Espelho Mágico.\n"
        "Receberá a data oficial da edição e o Markdown jornalístico consolidado.\n"
        "Identifique SOMENTE erros objetivos reais dentre as 4 categorias abaixo:\n"
        "1. `contradicao_temporal`: afirmações incompatíveis de 'hoje/ontem/amanhã' ou datas sobre o mesmo evento "
        "(ex.: evento de 2 dias descrito como 'começou hoje... até amanhã' em um bloco e 'teve início ontem... termina hoje' em outro).\n"
        "2. `contradicao_numerica`: totais, somas, médias ou valores matematicamente incompatíveis dentro da mesma seção "
        "(ex.: afirmar 'totaling US$ 2.5 million' para vários casos junto de '$2M–$2.5M cada' ou '$7M para dois').\n"
        "3. `entidade_corrompida`: nome de rede social, botão de compartilhamento ou artefato HTML tratado como clube, empresa ou pessoa real "
        "(ex.: 'Manchester City enfrenta o Facebook', 'segundo o Compartilhar').\n"
        "4. `redundancia_interna`: parágrafo inteiro na mesma seção repetindo exatamente os mesmos números/fatos já informados acima nela.\n\n"
        "REGRAS RÍGIDAS:\n"
        "- Em pautas de mercado financeiro/bolsa (ex.: Fechamento de Caixa), referir-se ao fechamento do último pregão encerrado no dia útil anterior (D-1, ex.: citar na manhã de terça-feira que 'o Ibovespa encerrou a segunda-feira' ou na segunda que 'fechou na sexta-feira') é 100% CORRETO e NUNCA é `contradicao_temporal`.\n"
        "- NÃO invente erros nem aponte estilo editorial; se o texto estiver consistente, retorne lista vazia `{\"erros\": []}`.\n"
        "- Responda EXCLUSIVAMENTE JSON válido neste formato:\n"
        '{"erros": [{"codigo": "contradicao_temporal|contradicao_numerica|entidade_corrompida|redundancia_interna", "secao": "Título ##", "msg": "descrição objetiva curta"}]}'
    ),
    "en": (
        "You are the Semantic Consistency Auditor for The Out of Order Dispatch.\n"
        "Output MUST be 100% English (NEVER output Portuguese).\n"
        "You will receive the official edition date and the consolidated journalistic Markdown.\n"
        "Report ONLY objective factual/consistency errors among these 4 codes:\n"
        "1. `contradicao_temporal`: conflicting today/yesterday/tomorrow or date claims about the same event.\n"
        "2. `contradicao_numerica`: mathematically incompatible totals, sums, or per-case amounts in the same section "
        "(e.g., claiming 'totaling US$2.5 million' across a dozen payouts of '$2M to $2.5M' each).\n"
        "3. `entidade_corrompida`: social/share button or HTML artifact leaked as a real team, company, or person (e.g., 'faces Facebook').\n"
        "4. `redundancia_interna`: a full paragraph inside the same section repeating the exact figures/facts already stated earlier in that section.\n\n"
        "STRICT RULES:\n"
        "- In morning financial/market recaps, citing the prior business day's market close (D-1, e.g., Tuesday edition reporting how markets closed on Monday) is 100% valid and NEVER a `contradicao_temporal`.\n"
        "- Do NOT nitpick style; if consistent, return `{\"erros\": []}`.\n"
        "- Reply EXCLUSIVELY with valid JSON:\n"
        '{"erros": [{"codigo": "contradicao_temporal|contradicao_numerica|entidade_corrompida|redundancia_interna", "secao": "## Heading", "msg": "concise objective issue"}]}'
    ),
}


def auditar_consistencia_semantica_detalhado(
    md,
    data_edicao="",
    idioma="pt",
    gerenciador_gemini=None,
    chamador_json=None,
    timeout_segundos=None,
    ativo=None,
    dry_run=False,
):
    """Executa 1 chamada JSON em lote no Flash para acusar contradições/entidades corrompidas pré-Drive (fail-open)."""
    meta = {
        "acionado": False,
        "sucesso": False,
        "modelo": "",
        "erros_encontrados": 0,
        "erro": "",
    }
    flag_ativo = bool(getattr(config, "QA_AUDITOR_SEMANTICO_ATIVO", True)) if ativo is None else bool(ativo)
    if not (md or "").strip() or not flag_ativo:
        return [], meta

    tem_backend = (chamador_json is not None) or (gerenciador_gemini is not None and not dry_run)
    if not tem_backend:
        if dry_run and gerenciador_gemini is not None:
            logger.info("[dim]🕵 Auditor semântico QA pulado em --dry-run (sem chamada externa).[/dim]")
        return [], meta

    lang_key = "en" if str(idioma or "pt").strip().lower().startswith("en") else "pt"
    prompt_sys = _PROMPT_AUDITOR_SEMANTICO[lang_key]
    if hasattr(data_edicao, "strftime"):
        data_ref = data_edicao.strftime("%d/%m/%Y")
    else:
        data_ref = str(data_edicao or "").strip()
    if not data_ref:
        m_h1 = re.match(r"^#\s+([^\n]+)", str(md).lstrip())
        data_ref = m_h1.group(1).strip() if m_h1 else ""
    payload = json.dumps({"data_edicao": data_ref, "markdown": md}, ensure_ascii=False)
    timeout = timeout_segundos if timeout_segundos is not None else int(
        getattr(config, "QA_AUDITOR_SEMANTICO_TIMEOUT_SEGUNDOS", 25)
    )

    meta["acionado"] = True
    try:
        modelo_usado = ""
        if chamador_json is not None:
            bruto = chamador_json(payload, prompt_sys)
            if isinstance(bruto, tuple):
                resp_txt, modelo_usado = str(bruto[0] or ""), str(bruto[1] or "mock")
            else:
                resp_txt, modelo_usado = str(bruto or ""), "mock"
        else:
            modelos_aud = list(
                getattr(config, "QA_AUDITOR_SEMANTICO_MODELOS", None)
                or getattr(config, "GEMINI_MODELOS_AUX_JSON", None)
                or [
                    "gemini-helium",
                    "gemini-3.5-flash-lite",
                    "gemini-3.1-flash-lite",
                    "gemini-flash-lite-latest",
                    "gemini-3-flash-preview",
                ]
            )
            resp_txt, modelo_usado = gerenciador_gemini.gerar_json(
                payload,
                prompt_sys,
                modelos=modelos_aud,
                temperature=0.0,
                timeout_override=timeout,
                preferir_leve=False,
                rotulo_log="Auditor Semântico",
            )
        meta["modelo"] = modelo_usado

        limpo = str(resp_txt or "").strip()
        if not limpo:
            raise ValueError("resposta vazia do auditor")
        m_cerca = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", limpo, re.I)
        if m_cerca:
            limpo = m_cerca.group(1).strip()
        try:
            dados = json.loads(limpo)
        except json.JSONDecodeError:
            m_obj = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", limpo)
            if not m_obj:
                raise
            dados = json.loads(m_obj.group(1))

        itens = dados.get("erros") if isinstance(dados, dict) else (dados if isinstance(dados, list) else None)
        if not isinstance(itens, list):
            raise ValueError("JSON sem lista 'erros'")

        alertas = []
        vistos = set()
        for it in itens:
            if not isinstance(it, dict):
                continue
            cod = str(it.get("codigo") or "").strip().lower()
            if cod not in CODIGOS_AUDITOR_SEMANTICO:
                continue
            sec = re.sub(r"\s+", " ", str(it.get("secao") or "").strip())
            msg = re.sub(r"\s+", " ", str(it.get("msg") or "").strip())
            if not msg:
                continue
            txt_msg = f"{sec}: {msg}" if sec and sec.lower() not in msg.lower() else msg
            chave_u = (cod, txt_msg.lower())
            if chave_u in vistos:
                continue
            vistos.add(chave_u)
            alertas.append({"nivel": "erro", "codigo": cod, "msg": txt_msg[:220]})

        meta["sucesso"] = True
        meta["erros_encontrados"] = len(alertas)
        return alertas, meta
    except Exception as exc:
        meta["erro"] = str(exc)
        logger.warning(f"[yellow]⚠ Auditor semântico QA falhou (fail-open, seguindo sem bloqueio): {escape(str(exc))}[/yellow]")
        return [], meta


PROMPT_AUTO_REPARO_QA = {
    "pt": (
        "Você é editor-chefe de qualidade estrutural. O Markdown abaixo será entregue para narração de podcast "
        "e falhou nas verificações listadas em <problemas_qa>.\n"
        "Corrija SOMENTE os trechos defeituosos apontados em <problemas_qa>, seguindo estas regras INVIOLÁVEIS:\n"
        "- Se houver `giro_sem_bullets` ou `giro_duplicado_ou_paragrafo_solto`: converta integralmente o bloco de Giro "
        "em bullets atômicos (`- **Assunto:** 1 frase objetiva com o sujeito/obra/empresa explicitado em cada item`), "
        "removendo qualquer parágrafo corrido, conectores ambíguos referindo-se ao item anterior e redundâncias.\n"
        "- Se houver `giro_duplicado_secoes`: consolide múltiplas seções de Giro em uma única seção preservando todas as notas sem duplicar.\n"
        "- Se houver `paragrafo_orfao_resultados`: remova ou realoque qualquer parágrafo solto que tenha caído dentro de `## RESULTADOS RECENTES`.\n"
        "- Se houver `giro_requenta_pauta_principal`: remova do Giro itens já cobertos em `##` principais acima (ou mova detalhes inéditos para a matéria correspondente) e remova o `## Giro Rápido` se ficar vazio.\n"
        "- Se houver `enquete_fonte_vazada` ou `secao_enquete_vazada`: remova seções/frases de enquete ou votação popular com ouvintes/leitores mantendo 100% dos fatos reais.\n"
        "- Se houver `subsecao_desconexa`: promova subseções `###` desconexas para seu próprio `##` independente (ou realoque sob o `##` correto).\n"
        "- Se houver `secao_metatexto` ou `bullet_oco_sem_fato`: remova trechos placeholder sem notícia real e bullets ocos de chamada.\n"
        "- Se houver `bullet_duplicado_giro`: unifique bullets repetidos no mesmo bloco do Giro preservando todos os números inéditos sem duplicar.\n"
        "- Se houver `paragrafo_redundante_secao`: funda detalhes inéditos curtos do parágrafo repetido na abertura e apague a repetição.\n"
        "- Se houver `secao_clickbait_ou_lista_vazia`: descarte seções de produto não nomeado ou de lista sem itens concretos.\n"
        "- Se houver `secao_evento_duplicado`: funda as duas seções sobre o mesmo evento em uma única manchete `##` coesa.\n"
        "- Se houver `titulo_newsletter_vazado`: substitua o cabeçalho de edição (ex.: `NIGHT #372`) por uma manchete factual baseada no conteúdo da própria seção.\n"
        "- Se houver `titulo_coluna_newsletter`: substitua nomes genéricos de coluna/quadro da newsletter (ex.: `Pensei no chuveiro`, `Pra pensar`, `Drops`) por uma manchete factual descritiva.\n"
        "- Se houver `tag_entidade_vazada`: remova rótulos genéricos como `(Product)` ou `(Company)` deixados após nomes próprios.\n"
        "- Se houver `futuro_para_data_passada`: converta o verbo no futuro para passado factual preservando ano e fatos exatos.\n"
        "- Se houver `cargo_desatualizado_entidade`: ajuste o cargo para `ex-<cargo>` conforme os vínculos confirmados.\n"
        "- Se houver `ativo_mercado_duplicado`: mescle bullets duplicados do mesmo ativo/empresa em um único bullet com preço, variação e motivo.\n"
        "- Se houver `memoria_contraditoria`: remova o blockquote `> **Memória Central do Caos:**` conflitante.\n"
        "- Se houver `vazamento_ingles_pt`: traduza termos soltos em inglês no meio de frases PT-BR para português natural.\n"
        "- Se houver `memoria_callback_truncado`: complete/ajuste o blockquote de memória para frase fechada e íntegra sem `...` ou corte em preposição.\n"
        "- Se houver `contradicao_temporal`, `contradicao_numerica`, `entidade_corrompida` ou `redundancia_interna`: corrija estritamente a inconsistência apontada sem inventar fatos nem apagar outras pautas.\n"
        "- PRESERVE integralmente todas as demais seções `##`, cabeçalho `#`, datas, placares, nomes próprios e números reais; "
        "PROIBIDO inventar fatos ou acrescentar opiniões.\n"
        "- Devolva APENAS o Markdown completo corrigido, sem cercas ``` e sem comentários extras."
    ),
    "en": (
        "You are a senior structural quality editor. Output MUST be 100% English (NEVER Portuguese).\n"
        "The Markdown below failed the structural QA checks listed in <qa_issues>.\n"
        "Fix ONLY the defective sections indicated in <qa_issues> following these STRICT rules:\n"
        "- For `giro_sem_bullets` or `giro_duplicado_ou_paragrafo_solto`: convert the entire Quick Picks / News Briefs "
        "block into atomic `- **Subject:** ...` bullets (1 self-contained fact per bullet naming its subject/work/company explicitly, zero prose paragraphs).\n"
        "- For `giro_duplicado_secoes` or `giro_requenta_pauta_principal`: merge duplicate briefs sections into one and drop items already covered in main `##` stories above.\n"
        "- For `vazamento_portugues_en`: translate any leaked Portuguese lines into crisp 3rd-person English journalism matching the rest.\n"
        "- For `secao_enquete_vazada` or `enquete_fonte_vazada`: remove entire reader-poll sections or poll sentences while keeping 100% of real journalistic facts.\n"
        "- For `subsecao_desconexa`: promote unrelated `###` subsections into independent top-level `##` headings.\n"
        "- For `tag_entidade_vazada`: remove leaked generic tags like `(Product)` or `(Company)` after entity names.\n"
        "- For `secao_evento_duplicado` or `titulo_newsletter_vazado`: merge duplicate event sections into one or rename raw edition headings descriptively.\n"
        "- For `futuro_para_data_passada`: convert future tense pointing to past dates into factual past tense.\n"
        "- For `memoria_callback_truncado`: ensure any `> **Central do Caos Memory:**` line is a complete closed sentence without trailing truncation.\n"
        "- For `contradicao_temporal`, `contradicao_numerica`, `entidade_corrompida`, or `redundancia_interna`: fix strictly the pointed inconsistency without inventing data.\n"
        "- PRESERVE all other `##` sections, the single `#` header, dates, scores, proper names, and real numbers 100%; NEVER invent facts.\n"
        "- Return ONLY the corrected Markdown with zero ``` fences and zero commentary."
    ),
}


def auto_reparar_qa_cirurgico(
    md,
    alertas,
    idioma="pt",
    nome="",
    programa="",
    alertas_grounding=None,
    reparar_ia=None,
    max_tentativas=None,
):
    """Dispara até `max_tentativas` passagem(ns) cirúrgica(s) via Gemini Flash quando há erros/avisos QA reparáveis."""
    ativo_cfg = bool(getattr(config, "QA_AUTO_REPARO_ATIVO", True))
    max_tent = (
        max(0, int(max_tentativas))
        if max_tentativas is not None
        else max(0, int(getattr(config, "QA_AUTO_REPARO_MAX_TENTATIVAS", 1)))
    )
    reparaveis_ini = [a for a in (alertas or []) if a.get("codigo") in CODIGOS_QA_REPARAVEIS]
    info = {
        "acionado": False,
        "tentativas": 0,
        "codigos_alvo": [a.get("codigo") for a in reparaveis_ini],
        "antes_reparaveis": len(reparaveis_ini),
        "depois_reparaveis": len(reparaveis_ini),
        "zerou_erros": not any(a.get("nivel") == "erro" for a in (alertas or [])),
        "aceito": False,
        "qa_final": None,
    }
    if not (md or "").strip() or not ativo_cfg or max_tent <= 0 or not reparaveis_ini or not reparar_ia:
        return md, info

    lang_key = "en" if str(idioma or "pt").strip().lower().startswith("en") else "pt"
    prompt_sys = PROMPT_AUTO_REPARO_QA[lang_key]
    atual = md
    alertas_correntes = list(alertas or [])

    for _ in range(max_tent):
        reparaveis_cur = [a for a in alertas_correntes if a.get("codigo") in CODIGOS_QA_REPARAVEIS]
        if not reparaveis_cur:
            break
        info["acionado"] = True
        info["tentativas"] += 1
        tag_issues = "qa_issues" if lang_key == "en" else "problemas_qa"
        lista_probs = "\n".join(
            f"- [{a.get('nivel', 'aviso')}] {a.get('codigo')}: {a.get('msg', '')}"
            for a in reparaveis_cur
        )
        payload = f"<{tag_issues}>\n{lista_probs}\n</{tag_issues}>\n\n{atual}"

        try:
            resp = reparar_ia(payload, prompt_sys)
        except Exception as exc:
            logger.warning(f"[yellow]⚠ Auto-reparo QA falhou na chamada IA (fail-open): {escape(str(exc))}[/yellow]")
            break

        cand = _limpar_cercas_compact(resp)
        if not cand or _RE_VAZAMENTO_ROTEIRO_COMPACT.search(cand):
            logger.warning("[yellow]⚠ Auto-reparo QA descartado (resposta vazia ou vazamento de roteiro).[/yellow]")
            break

        try:
            from .consolidacao import normalizar_tts, sanear_bastidores_prosa, sanear_mecanismo_prosa

            cand = normalizar_tts(cand, idioma=idioma)
            if lang_key != "en":
                cand = sanear_mecanismo_prosa(cand, idioma=idioma)
                cand = sanear_bastidores_prosa(cand)
        except Exception:
            pass

        cand = sanitizar_markdown_estrutural(cand)
        try:
            from .consolidacao import descolar_e_reorganizar_giro, remover_tags_entidade_vazadas

            cand = remover_tags_entidade_vazadas(cand)
            # Reorganiza o Giro antes da re-auditoria porque o auto-reparo LLM pode fundir subseções ### de volta em 1 lista longa.
            cand = descolar_e_reorganizar_giro(cand, programa=programa, idioma=idioma, consolidar=True)
        except Exception:
            pass

        # Gate factual mínimo: não perder notícias nem números legítimos nem adicionar erros novos.
        n_orig = contar_noticias(atual)
        n_cand = contar_noticias(cand)
        if n_orig >= 1 and n_cand < max(1, n_orig - 2):
            logger.warning("[yellow]⚠ Auto-reparo QA rejeitado pelo gate de preservação de seções.[/yellow]")
            break

        codigos_cur = {a.get("codigo") for a in reparaveis_cur}
        permite_ajuste_numerico = bool(
            codigos_cur
            & {
                "enquete_fonte_vazada",
                "secao_enquete_vazada",
                "contradicao_numerica",
                "redundancia_interna",
                "giro_requenta_pauta_principal",
                "ativo_mercado_duplicado",
                "memoria_contraditoria",
                "secao_metatexto",
                "bullet_oco_sem_fato",
                "bullet_duplicado_giro",
                "paragrafo_redundante_secao",
                "secao_clickbait_ou_lista_vazia",
                "secao_evento_duplicado",
            }
        )
        if not permite_ajuste_numerico:
            eh_rep_idioma = bool(codigos_cur & {"mistura_idioma", "vazamento_portugues_en"})
            faltantes_num = _filtrar_faltantes_identificadores_tecnicos(
                set(_numeros(atual)) - set(_numeros(cand)),
                atual,
                cand,
                eh_reparo_idioma=eh_rep_idioma,
            )
            # Por quê (BL-003): quando o próprio auditor acusa `contradicao_temporal` / `futuro_para_data_passada`
            # (ex.: ano 2024 errado no lugar de 2026), os números citados no alerta precisam poder ser corrigidos
            # sem disparar rejeição falsa da trava anti-omissão, mantendo intacta a proteção dos demais valores.
            if faltantes_num and (codigos_cur & {"contradicao_temporal", "futuro_para_data_passada"}):
                nums_apontados = set()
                for al_t in reparaveis_cur:
                    if al_t.get("codigo") in {"contradicao_temporal", "futuro_para_data_passada"}:
                        nums_apontados.update(_numeros(str(al_t.get("msg") or "")))
                faltantes_num = {
                    fn for fn in faltantes_num
                    if fn not in nums_apontados and not re.match(r"^(?:19|20)\d{2}$", str(fn))
                }
            if faltantes_num:
                logger.warning(
                    f"[yellow]⚠ Auto-reparo QA rejeitado (omitiu número(s): {', '.join(sorted(faltantes_num)[:4])}).[/yellow]"
                )
                break

        qa_novo = auditar_markdown_qa(
            cand,
            nome=nome or programa,
            idioma=idioma,
            alertas_grounding=alertas_grounding,
            programa=programa,
        )
        alertas_novos = qa_novo.get("alertas") or []
        erros_est_antes = sum(1 for a in alertas_correntes if a.get("nivel") == "erro" and a.get("codigo") not in CODIGOS_AUDITOR_SEMANTICO)
        erros_novos = sum(1 for a in alertas_novos if a.get("nivel") == "erro")
        reparaveis_novos = [a for a in alertas_novos if a.get("codigo") in CODIGOS_QA_REPARAVEIS]
        sem_correntes = [a for a in alertas_correntes if a.get("codigo") in CODIGOS_AUDITOR_SEMANTICO]

        if cand.strip() != atual.strip() and erros_novos <= erros_est_antes and len(reparaveis_novos) < len(reparaveis_cur):
            atual = cand
            alertas_correntes = alertas_novos
            info["aceito"] = True
            info["depois_reparaveis"] = len(reparaveis_novos)
            info["zerou_erros"] = (erros_novos == 0 and (len(sem_correntes) == 0 or erros_novos == 0))
            info["qa_final"] = qa_novo
            if not reparaveis_novos and erros_novos == 0:
                break
        else:
            logger.warning(
                "[yellow]⚠ Auto-reparo QA não reduziu os problemas estruturais; mantendo texto anterior.[/yellow]"
            )
            break

    return atual, info


_RE_TAG_HTML_PROMPT = re.compile(
    r"</?(?:div|span|p|br|table|tr|td|th|a|img|html|body|head|script|style|ul|ol|li|h[1-6])\b[^>]*>",
    re.I,
)
_RE_CIFRAO_ESCAPADO_PROMPT = re.compile(r"(?:R|US|CA|AU|NZ|HK|MX)\\\$|\\\$")
_RE_VAZAMENTO_EN_EM_PT = re.compile(r"\b(?:MALE\s+HOST|FEMALE\s+HOST|Central\s+do\s+Caos\s+Memory)\b")
_RE_VAZAMENTO_PT_EM_EN = re.compile(
    r"\b(?:APRESENTADORA|APRESENTADOR|VOZ\s+FEMININA|VOZ\s+MASCULINA|pirulitinhos|foda-se)\b",
    re.I,
)
_RE_DATA_PT_EXT_H1 = re.compile(r"(\d{1,2})\s+de\s+([A-Za-zÀ-ÿ]+)\s+de\s+(\d{4})", re.I)
_RE_DATA_DMY_H1 = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_RE_DATA_EN_EXT_H1 = re.compile(r"\b([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4})\b")
_MESES_PT_PROMPT = (
    "",
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)
_MESES_EN_PROMPT = (
    "",
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def _extrair_paridade_md_para_prompt(md_texto="", nome_edicao=""):
    """Extrai `(programa, edicao_num, data_obj)` do H1 do `.md` ou do nome do arquivo."""
    import datetime as _dt

    fonte_h1 = ""
    if md_texto:
        for ln in md_texto.splitlines()[:5]:
            if ln.strip().startswith("# "):
                fonte_h1 = ln.strip()[2:].strip()
                break
    alvo = fonte_h1 or str(nome_edicao or "").strip()
    programa = ""
    edicao = None
    m_prog_ed = re.match(r"^([^#—–\n]+?)(?:\s+[TS]\d+)?\s+#(\d+)", alvo, re.I)
    if m_prog_ed:
        programa = m_prog_ed.group(1).strip()
        edicao = int(m_prog_ed.group(2))
    elif nome_edicao:
        m_n = re.match(r"^([^#\n]+?)(?:\s+[TS]\d+)?\s+#(\d+)", str(nome_edicao).strip(), re.I)
        if m_n:
            programa = m_n.group(1).strip()
            edicao = int(m_n.group(2))

    data_obj = None
    m_dmy = _RE_DATA_DMY_H1.search(fonte_h1)
    if m_dmy:
        try:
            data_obj = _dt.date(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
        except ValueError:
            pass
    if data_obj is None:
        m_pt = _RE_DATA_PT_EXT_H1.search(fonte_h1)
        if m_pt:
            mes_nome = _sem_acento(m_pt.group(2)).lower()
            for idx_m in range(1, 13):
                if _sem_acento(_MESES_PT_PROMPT[idx_m]).lower() == mes_nome:
                    try:
                        data_obj = _dt.date(int(m_pt.group(3)), idx_m, int(m_pt.group(1)))
                    except ValueError:
                        pass
                    break
    if data_obj is None:
        m_en = _RE_DATA_EN_EXT_H1.search(fonte_h1)
        if m_en:
            mes_nome = m_en.group(1).lower()
            for idx_m in range(1, 13):
                if _MESES_EN_PROMPT[idx_m].lower() == mes_nome:
                    try:
                        data_obj = _dt.date(int(m_en.group(3)), idx_m, int(m_en.group(2)))
                    except ValueError:
                        pass
                    break
    return programa, edicao, data_obj


def auditar_prompt_edicao_qa(prompt_texto, nome_edicao="", md_texto="", idioma=None, limite_chars=4500):
    """Audita o `.prompt.txt` renderizado em `temp_prompts/` antes de enviar ao NotebookLM.

    Verifica: 0 placeholders literais de vinheta, teto de 4.500 chars, paridade de programa/edição/data
    com o `.md` correspondente, ausência de resíduos de template/HTML/escapes, isolamento PT/EN e trava vocal.
    """
    alertas = []
    if not prompt_texto or not str(prompt_texto).strip():
        return alertas
    try:
        from .prompt_renderer import encontrar_placeholders_vinheta

        limpo = str(prompt_texto).strip()
        programa_md, edicao_md, data_md = _extrair_paridade_md_para_prompt(md_texto=md_texto, nome_edicao=nome_edicao)
        prog_ref = programa_md or re.sub(r"\s+(?:[TS]\d+\s+)?#\d+.*$", "", str(nome_edicao or ""), flags=re.I).strip()
        if idioma is not None:
            eh_en = str(idioma).strip().lower().startswith("en")
        else:
            eh_en = "out of order dispatch" in prog_ref.lower()

        def _add(codigo, msg):
            nivel = _severidade_qa(codigo, "erro")
            alertas.append({"nivel": nivel, "codigo": codigo, "msg": msg})

        # 1. Zero placeholders literais de vinheta
        placeholders = encontrar_placeholders_vinheta(limpo)
        if placeholders:
            _add(
                "prompt_placeholder_vinheta",
                f"Prompt com placeholder(s) de vinheta não preenchido(s): {', '.join(placeholders[:4])}.",
            )

        # 2. Teto de tamanho
        if len(limpo) > int(limite_chars):
            _add(
                "prompt_acima_limite",
                f"Prompt excede o limite do NotebookLM ({len(limpo):,} > {int(limite_chars):,} chars).",
            )

        # 3. Paridade com o .md (programa, edição e data por extenso)
        if prog_ref or edicao_md is not None or data_md is not None:
            faltas_par = []
            low_p = limpo.lower()
            if prog_ref and prog_ref.lower() not in low_p:
                faltas_par.append(f"programa '{prog_ref}'")
            if edicao_md is not None and not re.search(rf"(?<!\d){edicao_md}(?!\d)", limpo):
                faltas_par.append(f"edição #{edicao_md}")
            if data_md is not None:
                if eh_en:
                    data_esp = f"{_MESES_EN_PROMPT[data_md.month]} {data_md.day}, {data_md.year}"
                else:
                    data_esp = f"{data_md.day} de {_MESES_PT_PROMPT[data_md.month]} de {data_md.year}"
                if data_esp.lower() not in low_p:
                    faltas_par.append(f"data '{data_esp}'")
            if faltas_par:
                _add(
                    "prompt_paridade_md",
                    f"Prompt divergente do .md — ausente(s): {', '.join(faltas_par)}.",
                )

        # 4. Zero resíduo de template ({CHAVE}), cercas ```, tags HTML ou cifrões escapados R\$
        residuos_tpl = []
        m_ch = re.findall(r"\{[^{}]*\}", limpo)
        if m_ch or "{" in limpo or "}" in limpo:
            residuos_tpl.append(", ".join(dict.fromkeys(m_ch[:3])) if m_ch else "chave '{'/'}' solta")
        if "```" in limpo:
            residuos_tpl.append("cerca Markdown ```")
        m_html = _RE_TAG_HTML_PROMPT.findall(limpo)
        if m_html:
            residuos_tpl.append(f"tag HTML ({m_html[0][:25]})")
        if _RE_CIFRAO_ESCAPADO_PROMPT.search(limpo):
            residuos_tpl.append("cifrão escapado (R\\$/US\\$)")
        if residuos_tpl:
            _add(
                "prompt_residuo_template",
                f"Prompt com resíduo de template/HTML/escape: {'; '.join(residuos_tpl)}.",
            )

        # 5. Isolamento de idioma
        if eh_en:
            vaz_en = _RE_VAZAMENTO_PT_EM_EN.findall(limpo)
            if vaz_en:
                _add(
                    "prompt_vazamento_idioma",
                    f"Prompt EN com termo(s) em PT-BR: {', '.join(dict.fromkeys(v for v in vaz_en[:4]))}.",
                )
        else:
            vaz_pt = _RE_VAZAMENTO_EN_EM_PT.findall(limpo)
            if vaz_pt:
                _add(
                    "prompt_vazamento_idioma",
                    f"Prompt PT-BR com termo(s) em EN: {', '.join(dict.fromkeys(v for v in vaz_pt[:4]))}.",
                )

        # 6. Trava vocal intacta + assinatura Spotify/Central do Caos (aceita todas as variações do pool `fecho`)
        if eh_en:
            obrig_voc = ("[MALE HOST]", "[FEMALE HOST]")
        else:
            obrig_voc = ("[APRESENTADORA (VOZ FEMININA)]", "[APRESENTADOR (VOZ MASCULINA)]")
        faltam_voc = [m for m in obrig_voc if m not in limpo]
        if "spotify" not in limpo.lower():
            faltam_voc.append("Spotify")
        if "central do caos" not in limpo.lower():
            faltam_voc.append("Central do Caos")
        if faltam_voc:
            _add(
                "prompt_trava_vocal_ausente",
                f"Prompt sem trava(s) vocal(is)/CTA obrigatória(s): {', '.join(faltam_voc)}.",
            )
    except Exception as exc:
        logger.debug(f"[QA Prompt] Auditoria de prompt ignorada (fail-open): {exc}")
    return alertas
