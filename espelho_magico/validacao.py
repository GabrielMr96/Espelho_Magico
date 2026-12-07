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
  9. Enquete do Dia presente com opções (gera com IA se faltar; fallback determinístico)
 10. Bloco final na ordem: notícias → Voz dos Ouvintes → Enquete do Dia
"""
import json
import re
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

TITULO_ENQUETE = {"pt": "Enquete do Dia", "en": "Daily Poll"}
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
    r"coment[aá]rios\s+d[oe]s?\s+(leitores|ouvintes)|resultado\s+da\s+enquete.*|"
    r"listener\s+feedback|reader\s+(feedback|comments)|poll\s+results.*)$",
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
_RE_IMG_DESC = re.compile(r"\[(?:Descrição de Imagem|Imagem):[^\]]*\]", re.I)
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


def _adaptar_ouvintes(linhas, idioma):
    trocas, exemplos = 0, []
    if idioma == "en":
        pares = [
            (r"\b(?:Subscribe\s+to|Sign\s+up\s+for)\s+our\s+newsletters?\b", "Follow our shows"),
            (r"\b(?:subscribe\s+to|sign\s+up\s+for)\s+our\s+newsletters?\b", "follow our shows"),
            (r"\bSubscribers\b", "Listeners"),
            (r"\bsubscribers\b", "listeners"),
            (r"\bSubscriber\b", "Listener"),
            (r"\bsubscriber\b", "listener"),
            (r"\bReaders\b", "Listeners"),
            (r"\breaders\b", "listeners"),
            (r"\bReader\b", "Listener"),
            (r"\breader\b", "listener"),
            (r"\bThe Peak\b", "The Out of Order Dispatch"),
            (r"\bnewsletter\b", "show"),
        ]
    else:
        pares = [
            (r"\bAssinem\s+(?:as\s+nossas\s+|nossas\s+)newsletters\b", "Acompanhem os nossos programas"),
            (r"\bassinem\s+(?:as\s+nossas\s+|nossas\s+)newsletters\b", "acompanhem os nossos programas"),
            (r"\bAssine\s+(?:a\s+nossa\s+|nossa\s+)newsletter\b", "Acompanhe o nosso programa"),
            (r"\bassine\s+(?:a\s+nossa\s+|nossa\s+)newsletter\b", "acompanhe o nosso programa"),
            (r"\bAssinantes\b", "Ouvintes"),
            (r"\bassinantes\b", "ouvintes"),
            (r"\bAssinante\b", "Ouvinte"),
            (r"\bassinante\b", "ouvinte"),
            (r"\bLeitores\b", "Ouvintes"),
            (r"\bleitores\b", "ouvintes"),
            (r"\bLeitor(a)?\b", "Ouvinte"),
            (r"\bleitor(a)?\b", "ouvinte"),
            (r"\b(?:The\s+News|the\s+news)\b", "programa"),
            (r"\bnewsletters\b", "edições"),
            (r"\bnewsletter\b", "edição"),
        ]
    _re_esq_dir = re.compile(
        r"(\*{0,2}Esquerda\*{0,2}\s*:?\*{0,2}\s*(\d{1,3})\s*%\s*[|·/,]\s*\*{0,2}Direita\*{0,2}\s*:?\*{0,2}\s*(\d{1,3})\s*%"
        r"|\*{0,2}Direita\*{0,2}\s*:?\*{0,2}\s*(\d{1,3})\s*%\s*[|·/,]\s*\*{0,2}Esquerda\*{0,2}\s*:?\*{0,2}\s*(\d{1,3})\s*%)",
        re.I,
    )
    _re_linha_esq = re.compile(r"^\s*[-*•]?\s*\*{0,2}Esquerda\*{0,2}\s*:?\*{0,2}\s*(\d{1,3})\s*%", re.I)
    _re_linha_dir = re.compile(r"^\s*[-*•]?\s*\*{0,2}Direita\*{0,2}\s*:?\*{0,2}\s*(\d{1,3})\s*%", re.I)
    _re_linha_imp_num = re.compile(r"\*{0,2}Imparcial\*{0,2}\s*:?\*{0,2}\s*\d{1,3}\s*%", re.I)
    _re_linha_imp_vazio = re.compile(
        r"(\*{0,2}Imparcial\*{0,2}\s*:?\*{0,2}\s*)\(([^)]*(?:n[aã]o\s+informado|n/?a)[^)]*)\)",
        re.I,
    )
    _re_tag_comentario = re.compile(
        r"\((?:Votou\s+que\s+o\s+programa\s+foi\s*:\s*)?(Esquerda|Direita|Imparcial)\)",
        re.I,
    )
    _prefixos_tag_voz = {
        "esquerda": "**Crítica anti-esquerda (ouvinte reclamou que o programa puxou sardinha para a esquerda):**",
        "direita": "**Crítica anti-direita (ouvinte reclamou que o programa puxou sardinha para a direita):**",
        "imparcial": "**Elogio de ouvinte que votou Imparcial:**",
    }
    _re_prefixo_legado_voz = re.compile(
        r"\*{0,2}(?:Ouvinte\s+que\s+achou\s+o\s+programa\s+enviesado\s+[àa]\s+(esquerda|direita)\s+reclamou|"
        r"Ouvinte\s+que\s+votou\s+(Imparcial)\s+comentou)\s*:\*{0,2}",
        re.I,
    )

    # Passo 0 (PT): remove descrições de imagem sem números (ex.: gráfico de barras sem %) para impedir alucinação de % no áudio
    linhas_proc = []
    _re_desc_img_voz = re.compile(r"^\s*\[(?:Descri[cç][aã]o\s+da\s+Imagem|Image\s+Description)\s*:.*\]\s*$", re.I)
    for l in linhas:
        if _re_desc_img_voz.match(l):
            ex = "removida [Descrição da Imagem: ...] sem percentuais na Voz dos Ouvintes"
            if ex not in exemplos:
                exemplos.append(ex)
            trocas += 1
            continue
        linhas_proc.append(l)

    # Passo 0b (PT): calcula Imparcial quando Esquerda e Direita vêm em bullets separados (multilinha)
    if idioma != "en":
        bloco_txt = "\n".join(linhas_proc)
        if not _re_linha_imp_num.search(bloco_txt):
            idx_esq, p_esq = None, None
            idx_dir, p_dir = None, None
            idx_imp_vazio = None
            for idx_l, l in enumerate(linhas_proc):
                me = _re_linha_esq.match(l)
                if me and p_esq is None:
                    idx_esq, p_esq = idx_l, int(me.group(1))
                md_ = _re_linha_dir.match(l)
                if md_ and p_dir is None:
                    idx_dir, p_dir = idx_l, int(md_.group(1))
                if _re_linha_imp_vazio.search(l) and idx_imp_vazio is None:
                    idx_imp_vazio = idx_l
            if p_esq is not None and p_dir is not None and 0 < p_esq + p_dir < 100:
                imp_pct = 100 - (p_esq + p_dir)
                if idx_imp_vazio is not None:
                    linha_ant = linhas_proc[idx_imp_vazio]
                    m_votos = re.search(r"total\s+de\s+votos\s*:\s*[\d.,]+", linha_ant, re.I)
                    sufixo_v = f" ({m_votos.group(0)})" if m_votos else ""
                    linhas_proc[idx_imp_vazio] = _re_linha_imp_vazio.sub(
                        rf"\g<1>{imp_pct}%{sufixo_v}",
                        linha_ant,
                        count=1,
                    )
                    ex = f"'Imparcial: (não informado)' → 'Imparcial: {imp_pct}%'"
                    if ex not in exemplos:
                        exemplos.append(ex)
                    trocas += 1
                else:
                    pos_ins = min(idx_esq, idx_dir)
                    linhas_proc.insert(pos_ins, f"- **Imparcial:** {imp_pct}%")
                    ex = f"calculado 'Imparcial: {imp_pct}%' (100 - {p_esq} - {p_dir})"
                    if ex not in exemplos:
                        exemplos.append(ex)
                    trocas += 1

    novas = []
    for linha in linhas_proc:
        if idioma != "en" and not _re_linha_imp_num.search(linha):
            sem_vazio = re.sub(
                r"(?:\s*[|·/,]\s*)?\*{0,2}Imparcial\*{0,2}\s*:?\*{0,2}\s*\((?:n[aã]o\s+informado|n/?a)\)"
                r"|\*{0,2}Imparcial\*{0,2}\s*:?\*{0,2}\s*\((?:n[aã]o\s+informado|n/?a)\)\s*[|·/,]\s*",
                "",
                linha,
                flags=re.I,
            )
            m_res = _re_esq_dir.search(sem_vazio)
            if m_res:
                p1 = int(m_res.group(2) or m_res.group(4))
                p2 = int(m_res.group(3) or m_res.group(5))
                if 0 < p1 + p2 < 100:
                    imp_pct = 100 - (p1 + p2)
                    ex = f"'{m_res.group(1)}' → 'Imparcial: {imp_pct}% | {m_res.group(1)}'"
                    if ex not in exemplos:
                        exemplos.append(ex)
                    linha = sem_vazio[: m_res.start()] + f"Imparcial: {imp_pct}% | " + sem_vazio[m_res.start() :]
                    trocas += 1
        # Atualiza prefixo legado ('Ouvinte que achou o programa enviesado...') para versão à prova de inversão
        if idioma != "en" and _re_prefixo_legado_voz.search(linha):
            def _sub_legado(m):
                chave = (m.group(1) or m.group(2) or "").lower()
                return _prefixos_tag_voz.get(chave, m.group(0))

            nova_l = _re_prefixo_legado_voz.sub(_sub_legado, linha, count=1)
            if nova_l != linha:
                linha = nova_l
                ex = "prefixo de opinião reforçado contra inversão"
                if ex not in exemplos:
                    exemplos.append(ex)
                trocas += 1
        # Troca tags curtas (Esquerda)/(Direita)/(Imparcial) por prefixo narrativo inequívoco ANTES da citação
        # (evita que o NotebookLM leia '(Esquerda)' ou 'Ouvinte... esquerda' como 'ouvinte esquerdista' e inverta 180°!)
        if (
            idioma != "en"
            and _re_tag_comentario.search(linha)
            and "crítica anti-" not in linha.lower()
            and "elogio de ouvinte que votou imparcial" not in linha.lower()
            and not _re_linha_esq.match(linha)
            and not _re_linha_dir.match(linha)
            and ('"' in linha or "“" in linha or re.match(r"^\s*[-*•]\s+", linha))
        ):
            m_tag = _re_tag_comentario.search(linha)
            if m_tag:
                chave_tag = m_tag.group(1).lower()
                pref = _prefixos_tag_voz.get(chave_tag)
                if pref:
                    sem_tag = _re_tag_comentario.sub("", linha).strip()
                    sem_tag = re.sub(r"\s{2,}", " ", sem_tag).rstrip(" -–—:")
                    m_bul = re.match(r"^([-*•]\s+)(.*)$", sem_tag)
                    if m_bul:
                        linha = f"{m_bul.group(1)}{pref} {m_bul.group(2).strip()}"
                    else:
                        linha = f"{pref} {sem_tag}"
                    ex = f"tag '({m_tag.group(1)})' convertida em prefixo inequívoco"
                    if ex not in exemplos:
                        exemplos.append(ex)
                    trocas += 1
        for padrao, troca in pares:
            if re.search(padrao, linha):
                for m in re.finditer(padrao, linha):
                    par = f"'{m.group(0)}' → '{troca}'"
                    if par not in exemplos:
                        exemplos.append(par)
                linha, n = re.subn(padrao, troca, linha)
                trocas += n
        novas.append(linha)
    return novas, trocas, exemplos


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
    """Garante a ordem padrão (# → principais agrupadas → notas curtas/giros/agenda → Voz dos Ouvintes → Enquete).

    Devolve (md, info) com: mudou_ordem, voz (qtde de seções unificadas), trocas_ouvintes,
    enquete_renomeada, opcoes_enquete, perguntas_enquete e detalhes para o relatório.
    """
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
    idx_ultima_noticia = max((i for i, s in enumerate(secoes) if _eh_secao_noticia(s)), default=-1)
    primeiro_voz = next((i for i, s in enumerate(secoes) if _eh_voz(s)), len(secoes))
    fora_de_ordem = [
        s["titulo"]
        for i, s in enumerate(secoes)
        if (not _eh_secao_noticia(s))
        and (i < idx_ultima_noticia or (_eh_enquete(s) and voz and i < primeiro_voz))
    ]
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
        "voz": len(voz),
        "titulos_voz": [s["titulo"] for s in voz],
        "trocas_ouvintes": 0,
        "exemplos_trocas": [],
        "enquete_renomeada": False,
        "enquete_duplicada": len(enquetes) > 1,
        "titulo_enquete_original": enquetes[0]["titulo"] if enquetes else "",
        "opcoes_enquete": 0,
        "perguntas_enquete": 0,
        "tem_enquete": bool(enquetes),
        "fora_de_ordem": list(dict.fromkeys(fora_de_ordem)),
    }

    nova_ordem = corpo + voz + enquetes
    info["mudou_ordem"] = [id(s) for s in nova_ordem] != [id(s) for s in secoes]

    bloco_voz = []
    if voz:
        canon = TITULO_VOZ[idioma]
        linhas_voz = [f"## {canon}", ""]
        for s in voz:
            corpo_s = _sem_rabo(s["linhas"][1:]) if len(s["linhas"]) > 1 else []
            if s["titulo"].lower() != canon.lower():
                linhas_voz += [f"### {s['titulo']}", ""]
            linhas_voz += [l for l in corpo_s] + [""]
        linhas_voz, info["trocas_ouvintes"], info["exemplos_trocas"] = _adaptar_ouvintes(linhas_voz, idioma)
        bloco_voz = [{"titulo": canon, "linhas": _sem_rabo(linhas_voz)}]

    bloco_enquete = []
    if enquetes:
        canon = TITULO_ENQUETE[idioma]
        principal = enquetes[0]
        info["enquete_renomeada"] = principal["titulo"].lower() != canon.lower()
        linhas_combinadas = []
        for idx_e, s in enumerate(enquetes):
            norm = _sem_rabo(_normalizar_linhas_enquete(s["linhas"][1:]))
            if idx_e > 0:
                linhas_combinadas.append("")
            linhas_combinadas.extend(norm)
        if len(enquetes) > 1:
            escolhido = _escolher_bloco_enquete(_extrair_blocos_enquete(linhas_combinadas))
            if escolhido and escolhido[1]:
                p_txt, ops_txt = escolhido
                linhas = [f"## {canon}"] + ([""] + p_txt if p_txt else []) + ["", *ops_txt]
            else:
                linhas = [f"## {canon}"] + linhas_combinadas
        else:
            linhas = [f"## {canon}"] + linhas_combinadas
        linhas = _sem_rabo(linhas)
        info["opcoes_enquete"] = sum(1 for l in linhas[1:] if _RE_BULLET.match(l))
        info["perguntas_enquete"] = _contar_blocos_de_opcoes(linhas[1:])
        info["pergunta_enquete"] = _extrair_pergunta_enquete("\n".join(linhas))
        bloco_enquete = [{"titulo": canon, "linhas": linhas}]

    if corpo and (voz or enquetes):
        corpo[-1]["linhas"] = _sem_rabo(corpo[-1]["linhas"])
    return juntar_secoes(preambulo, corpo + bloco_voz + bloco_enquete), info


def _indent_len(espacos):
    return len(espacos.expandtabs(4))


def _normalizar_linhas_enquete(linhas):
    """Converte pergunta em bullet seguida de sub-bullets indentados em parágrafo normal + opções nível 0."""
    saida, i, total = [], 0, len(linhas)
    while i < total:
        linha = linhas[i]
        m = _RE_BULLET_CAPTURA.match(linha)
        if m:
            ind_pai = _indent_len(m.group(1))
            j = i + 1
            while j < total and not linhas[j].strip():
                j += 1
            m_sub = _RE_BULLET_CAPTURA.match(linhas[j]) if j < total else None
            if m_sub and _indent_len(m_sub.group(1)) > ind_pai:
                saida.append(m.group(2).strip())
                if i + 1 < total and linhas[i + 1].strip():
                    saida.append("")
                k = i + 1
                while k < total:
                    lk = linhas[k]
                    if not lk.strip():
                        p = k + 1
                        while p < total and not linhas[p].strip():
                            p += 1
                        mp = _RE_BULLET_CAPTURA.match(linhas[p]) if p < total else None
                        if mp and _indent_len(mp.group(1)) > ind_pai:
                            saida.append("")
                            k += 1
                            continue
                        break
                    mk = _RE_BULLET_CAPTURA.match(lk)
                    if mk and _indent_len(mk.group(1)) > ind_pai:
                        saida.append(re.sub(r"^[ \t]+", "", lk).rstrip())
                        k += 1
                        continue
                    break
                i = k
                continue
        saida.append(linha)
        i += 1
    return saida


def _extrair_blocos_enquete(linhas):
    """Separa pares `(linhas_pergunta, linhas_opcoes)` dentro de uma seção de enquete."""
    blocos, pergunta, opcoes = [], [], []
    for linha in linhas:
        if _RE_BULLET.match(linha):
            opcoes.append(linha)
        elif opcoes:
            blocos.append((pergunta, opcoes))
            pergunta = [linha] if linha.strip() else []
            opcoes = []
        elif linha.strip():
            pergunta.append(linha)
    if opcoes or pergunta:
        blocos.append((pergunta, opcoes))
    return blocos


def _escolher_bloco_enquete(blocos):
    """Prefere enquete com 4+ opções quando houver alternativa menor (<= 3), senão a 1ª completa (>= 2)."""
    validos = [b for b in blocos if len(b[1]) >= 2]
    if not validos:
        return blocos[0] if blocos else None
    completos4 = [b for b in validos if len(b[1]) >= 4]
    return completos4[0] if completos4 else validos[0]


def _contar_blocos_de_opcoes(linhas):
    blocos, dentro = 0, False
    for linha in linhas:
        if _RE_BULLET.match(linha):
            if not dentro:
                blocos += 1
            dentro = True
        elif linha.strip():
            dentro = False
    return blocos


# --- Enquete -----------------------------------------------------------------

PROMPT_ENQUETE = {
    "pt": (
        "Você é roteirista do podcast ácido, escrachado e bem-humorado da rede Central do Caos. Com base na pauta "
        "fornecida, crie UMA enquete provocativa, criativa e engraçada sobre a notícia mais absurda, hipócrita ou "
        "polêmica da edição, feita para render zoação e debate rápido entre os apresentadores no encerramento.\n"
        "Responda SOMENTE neste formato, sem nenhum texto antes ou depois:\n\n"
        "## Enquete do Dia\n\n<pergunta curta, irônica e direta terminando com ?>\n\n- <opção 1>\n- <opção 2>\n- <opção 3>\n- <opção 4>\n\n"
        "REGRAS: 4 opções curtas (até 10 palavras), com humor ácido e linguagem falada de internet (fuja de frases "
        "sérias, genéricas ou burocráticas estilo prova de múltipla escolha); cada opção deve representar um ângulo "
        "bem distinto e divertido (ex.: cinismo de mercado, revolta popular, teoria sarcástica e resposta absurda), sem palavrões.\n"
        "RIGOR FACTUAL NA PERGUNTA: qualquer idade, ano, data, valor, placar ou estatística citado na pergunta/premissa "
        "DEVE reproduzir com exatidão o dado explícito na pauta (NUNCA chute, deduza ou altere um número da matéria; "
        "na dúvida, omita o número da pergunta). Números fictícios ou exagerados só são permitidos quando claramente "
        "absurdos/cômicos dentro de uma alternativa."
    ),
    "en": (
        "You are a writer for an unhinged, sharp, funny podcast on the Central do Caos network. Based on the rundown "
        "provided, create ONE provocative, witty, genuinely funny poll about the most absurd, hypocritical or "
        "controversial story of the edition, built to spark snappy banter between the hosts at the end.\n"
        "Reply ONLY in this format, with no text before or after:\n\n"
        "## Daily Poll\n\n<short, punchy, ironic question ending with ?>\n\n- <option 1>\n- <option 2>\n- <option 3>\n- <option 4>\n\n"
        "RULES: 4 punchy options (up to 10 words), conversational and darkly funny (never stiff, corporate or "
        "multiple-choice-exam phrasing); each option must take a sharply different, funny angle, with no profanity.\n"
        "FACTUAL ACCURACY IN THE QUESTION: any age, year, date, monetary figure, score, or statistic cited in the "
        "question/premise MUST exactly match the figure stated in the rundown (NEVER guess or alter numbers from the "
        "story; when in doubt, omit the number from the question). Fictional or exaggerated numbers are allowed ONLY "
        "as clearly comedic jokes inside an answer choice."
    ),
}


def _contexto_para_enquete(md, limite=3500):
    _, secoes = dividir_secoes(md)
    partes = []
    for s in secoes:
        if not _eh_secao_noticia(s):
            continue
        corpo = " ".join(l.strip() for l in s["linhas"][1:] if l.strip())
        partes.append(f"## {s['titulo']}\n{corpo[:800]}")
    texto = "\n\n".join(partes)
    return texto[:limite] or md[:limite]


def _montar_bloco_enquete(resposta, idioma):
    """Valida a resposta da IA e devolve o bloco canônico da enquete (ou None se vier fora do formato)."""
    if not resposta:
        return None
    linhas_raw = [l.rstrip() for l in resposta.strip().strip("`").split("\n")]
    linhas = [l.strip() for l in _normalizar_linhas_enquete(linhas_raw) if l.strip()]
    blocos_validos = []
    for p_linhas, op_linhas in _extrair_blocos_enquete(linhas):
        pergunta = next((l for l in p_linhas if l and not l.startswith("#") and "?" in l), None)
        opcoes = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", l) for l in op_linhas]
        if pergunta and len(opcoes) >= 3:
            blocos_validos.append((pergunta, opcoes[:4]))
    if not blocos_validos:
        return None
    escolhido = next((b for b in blocos_validos if len(b[1]) >= 4), blocos_validos[0])
    pergunta, opcoes = escolhido
    return "\n".join([f"## {TITULO_ENQUETE[idioma]}", "", pergunta, ""] + [f"- {o}" for o in opcoes])


def enquete_de_fallback(md, idioma="pt"):
    """Enquete determinística com as manchetes do dia (usada se a IA não responder)."""
    _, secoes = dividir_secoes(md)
    titulos = [s["titulo"] for s in secoes if _eh_secao_noticia(s) and not s["titulo"].upper().startswith("RESULTADOS")]
    opcoes = titulos[:4]
    if len(opcoes) < 2:
        return None
    if idioma == "en":
        pergunta = "Which story from today's rundown deserves the biggest facepalm?"
    else:
        pergunta = "Qual notícia de hoje mais merecia um troféu de vergonha alheia?"
    return "\n".join([f"## {TITULO_ENQUETE[idioma]}", "", pergunta, ""] + [f"- {o}" for o in opcoes])


_RE_ENQ_IDADE_LISTA = (
    re.compile(r"\b(?:aos?|com|de)\s+(\d{1,3})\s+anos?(?:\s+de\s+idade)?\b", re.I),
    re.compile(r"\b(\d{1,3})\s+anos?\s+de\s+idade\b", re.I),
    re.compile(r"\b(?:at|aged?)\s+(\d{1,3})(?:\s+years?\s+old)?\b", re.I),
    re.compile(r"\b(\d{1,3})(?:-|\s+)years?[- ]old\b", re.I),
)
_RE_ENQ_ANO = re.compile(r"\b(19\d{2}|20\d{2})\b")
_RE_ENQ_MOEDA = re.compile(
    r"(?:US\$|R\$|€|£|\$)\s*(\d+(?:[.,]\d+)?)"
    r"(?:\s*(?:milh[õo]es|bilh[õo]es|trilh[õo]es|mil|mi|bi|tri|million|billion|trillion|M|B|K)\b)?",
    re.I,
)
_RE_ENQ_PCT = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*%")
_RE_ENQ_DATA_PT = re.compile(
    r"\b(\d{1,2})\s+de\s+(?:janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\b",
    re.I,
)
_RE_ENQ_DATA_EN = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+(\d{1,2})\b",
    re.I,
)
_RE_ENQ_PLACAR = re.compile(r"\b(\d{1,2})\s*[x×]\s*(\d{1,2})\b", re.I)
_STOPWORDS_ENQ_ENT = {
    "qual", "quais", "quem", "como", "onde", "quando", "quanto", "quantos", "porque",
    "qualquer", "você", "voce", "entre", "sobre", "após", "apos", "para", "pela", "pelo",
    "which", "what", "who", "whom", "whose", "where", "when", "how", "why", "this", "that",
}


def _normalizar_variantes_num(num_str):
    s = (num_str or "").strip()
    if not s:
        return set()
    vars_set = {s}
    sem_ponto = s.replace(".", "")
    vars_set.add(sem_ponto)
    vars_set.add(s.replace(",", "."))
    vars_set.add(s.replace(".", ","))
    if "," in s:
        vars_set.add(s.split(",")[0].replace(".", ""))
    return {v for v in vars_set if v}


def _extrair_mencoes_factuais_enquete(texto, ano_edicao=None):
    """Extrai menções numéricas factuais tipadas da pergunta/premissa da enquete (nunca das alternativas)."""
    if not texto:
        return []
    achados = []
    spans_usados = []

    def _sobrepoe(s, e):
        return any(not (e <= us or s >= ue) for us, ue in spans_usados)

    def _registrar(tipo, valor, m, grupo=1):
        s, e = m.start(), m.end()
        if _sobrepoe(s, e):
            return
        spans_usados.append((s, e))
        achados.append({"tipo": tipo, "valor": valor, "trecho": m.group(0).strip()})

    for rx in _RE_ENQ_IDADE_LISTA:
        for m in rx.finditer(texto):
            idade = int(m.group(1))
            if 0 < idade <= 120:
                _registrar("idade_anos", str(idade), m)

    for m in _RE_ENQ_PLACAR.finditer(texto):
        _registrar("placar", f"{m.group(1)}x{m.group(2)}", m)

    for m in _RE_ENQ_MOEDA.finditer(texto):
        _registrar("moeda", m.group(1), m)

    for m in _RE_ENQ_PCT.finditer(texto):
        _registrar("percentual", m.group(1), m)

    for rx_d in (_RE_ENQ_DATA_PT, _RE_ENQ_DATA_EN):
        for m in rx_d.finditer(texto):
            _registrar("data", str(int(m.group(1))), m)

    for m in _RE_ENQ_ANO.finditer(texto):
        ano_val = m.group(1)
        if ano_edicao and ano_val == str(ano_edicao):
            continue
        _registrar("ano", ano_val, m)

    return achados


def _selecionar_secao_alvo_enquete(pergunta, secoes_noticias):
    """Identifica genericamente a seção `##` do `.md` correspondente à entidade/assunto citado na pergunta."""
    if not pergunta or not secoes_noticias:
        return None
    stems_q, ents_q = _ancoras_pauta(pergunta)
    ents_q = set(ents_q)
    for m in re.finditer(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-zA-ZÀ-ÿ0-9_-]{2,}\b", _limpar_md_pauta(pergunta)):
        norm = _sem_acento(m.group(0))
        if norm not in _STOPWORDS_PAUTA and norm not in _STOPWORDS_ENQ_ENT:
            ents_q.add(norm[:5] if len(norm) >= 6 else norm)

    melhor_sec, melhor_score = None, 0
    for sec in secoes_noticias:
        tit_norm = _sem_acento(sec["titulo"])
        corpo_norm = _sem_acento("\n".join(sec["linhas"][1:]))
        score = 0
        for e in ents_q:
            if len(e) < 3 or e.isdigit():
                continue
            if re.search(rf"\b{re.escape(e)}", tit_norm):
                score += 5
            elif re.search(rf"\b{re.escape(e)}", corpo_norm):
                score += 3
        for st in stems_q:
            if len(st) < 4:
                continue
            if st in tit_norm:
                score += 2
            elif st in corpo_norm:
                score += 1
        if score > melhor_score:
            melhor_score = score
            melhor_sec = sec
    return melhor_sec if melhor_score >= 4 else None


def validar_fatos_enquete_detalhado(md, idioma="pt"):
    """Confere genericamente se números/idades/datas/valores na pergunta da enquete batem com a matéria correspondente.

    Ignora números hipotéticos/cômicos dentro das alternativas (`- ...`) para evitar falsos positivos.
    """
    pre, secoes = dividir_secoes(md or "")
    sec_enq = next((s for s in reversed(secoes) if _eh_enquete(s)), None)
    if not sec_enq:
        return {"ok": True, "pergunta": "", "secao_alvo": "", "divergencias": []}

    linhas_pergunta = []
    for l in sec_enq["linhas"][1:]:
        if _RE_BULLET.match(l):
            break
        if l.strip():
            linhas_pergunta.append(l.strip())
    pergunta = " ".join(linhas_pergunta).strip()
    if not pergunta:
        return {"ok": True, "pergunta": "", "secao_alvo": "", "divergencias": []}

    h1_txt = " ".join(pre)
    m_ano_h1 = _RE_ENQ_ANO.search(h1_txt)
    ano_edicao = m_ano_h1.group(1) if m_ano_h1 else None

    mencoes_q = _extrair_mencoes_factuais_enquete(pergunta, ano_edicao=ano_edicao)
    if not mencoes_q:
        return {"ok": True, "pergunta": pergunta, "secao_alvo": "", "divergencias": []}

    secoes_noticias = [s for s in secoes if _eh_secao_noticia(s)]
    alvo = _selecionar_secao_alvo_enquete(pergunta, secoes_noticias)
    if not alvo:
        return {"ok": True, "pergunta": pergunta, "secao_alvo": "", "divergencias": []}

    texto_alvo = "\n".join(alvo["linhas"])
    nums_alvo = set()
    brutos_alvo = list(_numeros(texto_alvo).keys()) + re.findall(r"\d+(?:[.,]\d+)?", texto_alvo) + list(_extensos_no_texto(texto_alvo))
    for n in brutos_alvo:
        nums_alvo.update(_normalizar_variantes_num(n))

    idades_alvo_mencoes = []
    idades_alvo_nums = set()
    for rx in _RE_ENQ_IDADE_LISTA:
        for m in rx.finditer(texto_alvo):
            idades_alvo_mencoes.append(m.group(0).strip())
            idades_alvo_nums.add(str(int(m.group(1))))

    mencoes_sec = _extrair_mencoes_factuais_enquete(texto_alvo, ano_edicao=None)
    por_tipo_sec = {}
    for item in mencoes_sec:
        por_tipo_sec.setdefault(item["tipo"], []).append(item["trecho"])

    divergencias = []
    for m_q in mencoes_q:
        tipo = m_q["tipo"]
        val = m_q["valor"]
        if tipo == "placar":
            a, b = val.split("x", 1)
            rx_placar = re.compile(rf"\b(?:{a}\s*[x×a]\s*{b}|{b}\s*[x×a]\s*{a})\b", re.I)
            if not rx_placar.search(texto_alvo):
                divergencias.append({
                    "tipo": tipo,
                    "enquete": m_q["trecho"],
                    "secao": alvo["titulo"],
                    "materia": por_tipo_sec.get(tipo, [])[:4],
                })
            continue

        if tipo == "idade_anos" and idades_alvo_nums:
            if val not in idades_alvo_nums:
                divergencias.append({
                    "tipo": tipo,
                    "enquete": m_q["trecho"],
                    "secao": alvo["titulo"],
                    "materia": list(dict.fromkeys(idades_alvo_mencoes))[:4],
                })
            continue

        variantes_q = _normalizar_variantes_num(val)
        if not (variantes_q & nums_alvo):
            ref_lista = por_tipo_sec.get(tipo, [])
            if not ref_lista and tipo == "idade_anos":
                ref_lista = list(dict.fromkeys(idades_alvo_mencoes))
            divergencias.append({
                "tipo": tipo,
                "enquete": m_q["trecho"],
                "secao": alvo["titulo"],
                "materia": list(dict.fromkeys(ref_lista))[:4],
            })

    return {
        "ok": len(divergencias) == 0,
        "pergunta": pergunta,
        "secao_alvo": alvo["titulo"],
        "divergencias": divergencias,
    }


def _corrigir_enquete_divergente(md, idioma, chk_enq, gerar=None):
    """Regenera a enquete com correção explícita do dado factual divergente (ou usa fallback determinístico)."""
    pre, secoes = dividir_secoes(md)
    sem_enq = juntar_secoes(pre, [s for s in secoes if not _eh_enquete(s)])
    bloco, origem, usou_ia = None, "", False
    if gerar:
        divs_txt = "; ".join(
            f"enquete citou '{d['enquete']}', mas a seção '{d['secao']}' traz {', '.join(d['materia']) or 'outro número'}"
            for d in (chk_enq.get("divergencias") or [])
        )
        aviso_en = (
            f"CORRECTION REQUIRED: Previous draft had factual error(s) in the question ({divs_txt}). "
            "Rewrite the poll with 100% exact figures from the rundown (or omit the number in the question)."
        )
        aviso_pt = (
            f"CORREÇÃO OBRIGATÓRIA: A tentativa anterior errou dado factual na pergunta ({divs_txt}). "
            "Reescreva a enquete respeitando 100% os números exatos da pauta (ou omita o número da pergunta)."
        )
        adendo = aviso_en if idioma == "en" else aviso_pt
        try:
            bloco = _montar_bloco_enquete(
                gerar(_contexto_para_enquete(sem_enq), PROMPT_ENQUETE[idioma] + "\n\n" + adendo),
                idioma,
            )
            if bloco:
                md_cand = (sem_enq.rstrip() + "\n\n" + bloco).strip()
                if validar_fatos_enquete_detalhado(md_cand, idioma=idioma)["ok"]:
                    return md_cand, bloco, "regenerada pela IA com dado factual corrigido", True
                bloco = None
        except Exception:
            bloco = None

    bloco = enquete_de_fallback(sem_enq, idioma)
    if bloco:
        origem = "substituída por fallback factual (divergência na pergunta da IA)"
        return (sem_enq.rstrip() + "\n\n" + bloco).strip(), bloco, origem, usou_ia
    return md, None, "", False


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


def _filtrar_para_integridade(texto, eh_entrada=False):
    """Remove metadados de e-mail, URLs, timestamps e caixas 'Leia também' antes de contar números."""
    texto = _RE_META_BLOCO.sub(" ", texto or "")
    texto = _RE_TAGS_DOC.sub(" ", texto)
    texto = _RE_URL_TEXTO.sub(" ", texto)
    texto = _RE_IMG_DESC.sub(" ", texto)
    if eh_entrada:
        texto = _RE_BLOCO_PATROCINADO_FONTE.sub(" ", texto)
        texto = _RE_CARD_CUPOM_FONTE.sub(" ", texto)
        texto = _RE_LEIA_TAMBEM.sub(" ", texto)
        texto, _ = remover_ruido_residual(texto)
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
    texto = _RE_URL_TEXTO.sub(" ", texto or "")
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
    """Remove seções comerciais, sufixos de patrocinador, linhas de CTA/sorteio e trechos embutidos seguros."""
    removidos = 0
    amostras = []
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
    md, _ = remover_links_e_imagens(md)
    md, _ = converter_tabelas_em_topicos(md, idioma)
    md, _ = remover_ruido_residual(md)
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
    if len(_numeros(cand)) < max(0, len(_numeros(md)) - 1):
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
        if bloco not in vistos:
            if tamanho + len(bloco) > limite and escolhidos:
                break
            vistos.add(bloco)
            escolhidos.append(bloco)
            tamanho += len(bloco) + 2

    if chaves:
        for bloco in blocos:
            if bloco not in vistos and any(n in chaves for n in _numeros(bloco)):
                if tamanho + len(bloco) > limite and escolhidos:
                    break
                vistos.add(bloco)
                escolhidos.append(bloco)
                tamanho += len(bloco) + 2
    return "\n\n".join(escolhidos)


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
    if full_doc and pre_rec and pre_rec[0].strip().startswith("# "):
        pre = pre_rec
        corpos_rec = [s for s in secs_rec if _eh_secao_noticia(s)]
        finais_rec = [s for s in secs_rec if not _eh_secao_noticia(s)]
        return juntar_secoes(pre, (corpos_rec or corpos) + (finais_rec or finais))

    indice_corpos = {_norm_titulo(s["titulo"]): i for i, s in enumerate(corpos)}
    for s_rec in secs_rec:
        if not _eh_secao_noticia(s_rec):
            continue
        chave = _norm_titulo(s_rec["titulo"])
        idx = _indice_secao_correspondente(s_rec["titulo"], corpos, indice_corpos)
        if idx is not None:
            txt_rec = "\n".join(s_rec["linhas"])
            txt_old = "\n".join(corpos[idx]["linhas"])
            nums_rec = _numeros(txt_rec)
            nums_old = _numeros(txt_old)
            if set(nums_old) <= set(nums_rec) and len(txt_rec) >= len(txt_old) * 0.85:
                corpos[idx] = s_rec
            elif set(nums_rec) - set(nums_old):
                # Em documentos longos (>8,5 KB), a IA costuma devolver apenas o trecho/parágrafo omitido da seção.
                corpo_old_norm = " ".join(txt_old.lower().split())
                blocos_novos = [
                    b.strip()
                    for b in re.split(r"\n{2,}", "\n".join(s_rec["linhas"][1:]).strip())
                    if b.strip() and " ".join(b.lower().split()) not in corpo_old_norm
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
        " NUNCA restaure anúncios, patrocínios, cupons de desconto, taxas promocionais de marcas "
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
            "mantendo o formato limpo de roteiro (título #, seções ##, tópicos em vez de tabelas, sem URLs e preservando "
            "Enquete do Dia/Daily Poll ao final)." + regra_ruido_descartado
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


def _extrair_pergunta_enquete(bloco):
    for linha in (bloco or "").split("\n"):
        l = linha.strip()
        if l and not l.startswith("#") and not _RE_BULLET.match(l):
            return l[:100]
    return ""


def _limpar_enquete_multipla(md, idioma="pt"):
    """Mantém apenas uma enquete válida (com normalização e preferência por 4 opções) dentro do bloco Enquete do Dia."""
    pre, secoes = dividir_secoes(md)
    canon = TITULO_ENQUETE[idioma]
    alterou = False
    pergunta_mantida = ""
    for s in secoes:
        if not _eh_enquete(s):
            continue
        blocos = _extrair_blocos_enquete(_normalizar_linhas_enquete(s["linhas"][1:]))
        escolhido = _escolher_bloco_enquete(blocos)
        if escolhido and escolhido[1]:
            p_txt = escolhido[0]
            pergunta_mantida = " ".join(l.strip() for l in p_txt if l.strip())[:100]
            s["linhas"] = [f"## {canon}"] + ([""] + p_txt if p_txt else []) + ["", *escolhido[1]]
            alterou = True
    return juntar_secoes(pre, secoes), alterou, pergunta_mantida


def _substituir_enquete_incompleta(md, idioma, gerar=None):
    """Substitui um bloco de enquete quebrado (< 2 opções) por uma enquete válida (IA ou fallback)."""
    pre, secoes = dividir_secoes(md)
    sem_enq = juntar_secoes(pre, [s for s in secoes if not _eh_enquete(s)])
    bloco, origem, usou_ia = None, "", False
    if gerar:
        try:
            bloco = _montar_bloco_enquete(gerar(_contexto_para_enquete(sem_enq), PROMPT_ENQUETE[idioma]), idioma)
            if bloco:
                origem = "recriada pela IA a partir da pauta"
                usou_ia = True
        except Exception:
            bloco = None
    if not bloco:
        bloco = enquete_de_fallback(sem_enq, idioma)
        origem = "recriada com as manchetes do dia (IA indisponível)"
    if not bloco:
        return md, None, "", False
    return (sem_enq.rstrip() + "\n\n" + bloco).strip(), bloco, origem, usou_ia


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
        "You are the structural editor for Espelho Mágico. You received a compact outline of `##` sections "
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


def _anexacao_faz_sentido(sec_prev, sec_cur):
    """Guarda determinística contra alucinação em `anexar_ao_anterior` (ex.: Jensen Huang sob Strava)."""
    tit_cur = (sec_cur.get("titulo") or "").strip()
    tit_prev = (sec_prev.get("titulo") or "").strip()
    if _RE_ABERTURA_CURIOSIDADE.match(tit_prev):
        return False
    if _RE_QUADRO_INDEPENDENTE.match(tit_prev) or _RE_QUADRO_INDEPENDENTE.match(tit_cur):
        return False
    if _RE_TITULO_CONTINUACAO.match(tit_cur):
        return True
    if _RE_CONTAINER_PAI.match(tit_prev):
        return True
    if _RE_SECAO_GIRO_TEASER.match(tit_prev):
        return _sec_eh_lista_bullets_giro(sec_cur)

    txt_prev = "\n".join(sec_prev.get("linhas") or [])
    txt_cur = "\n".join(sec_cur.get("linhas") or [])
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
        if not _anexacao_faz_sentido(sec_prev, sec_cur):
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
                if not _anexacao_faz_sentido(sec_princ, sec_sub):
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

    # 8. Bloco final: Voz dos Ouvintes + Enquete (reordena e padroniza)
    md, info = reorganizar_bloco_final(md, idioma)
    titulo_voz, titulo_enq = TITULO_VOZ[idioma], TITULO_ENQUETE[idioma]
    if info["voz"]:
        houve_renome_voz = any(t.lower() != titulo_voz.lower() for t in info["titulos_voz"])
        if info["voz"] > 1 or info["trocas_ouvintes"] or houve_renome_voz:
            partes_enc, partes_corr = [], []
            if info["voz"] > 1 or houve_renome_voz:
                partes_enc.append(f"{info['voz']} bloco(s) ({_amostra(info['titulos_voz'], 3)})")
                partes_corr.append(
                    f"unificado(s) em '## {titulo_voz}'" if info["voz"] > 1 else f"padronizado em '## {titulo_voz}'"
                )
            if info["trocas_ouvintes"]:
                ex_tr = _amostra(info["exemplos_trocas"], 3, aspas=False)
                partes_enc.append(f"{info['trocas_ouvintes']} termo(s) de newsletter ({ex_tr})")
                partes_corr.append("adaptado para linguagem de áudio")
            registrar(titulo_voz, CORRIGIDO, encontrado="; ".join(partes_enc), corrigido="; ".join(partes_corr))
        else:
            registrar(titulo_voz, OK, f"1 bloco em '## {titulo_voz}' (já adaptado para áudio)")
    else:
        registrar(titulo_voz, OK, "fonte sem comentários/resultados anteriores (opcional)")

    # 9. Enquete do Dia (obrigatória; recria se faltar ou vier quebrada, unifica se múltipla)
    if info["tem_enquete"]:
        if info["opcoes_enquete"] < 2:
            enc_enq = f"enquete '{info['titulo_enquete_original']}' com apenas {info['opcoes_enquete']} opção(ões)"
            if gerar:
                _emitir(
                    notificar, "ia_inicio", titulo_enq,
                    encontrado=enc_enq,
                    acao=f"recriando {titulo_enq} com IA...",
                    etapa=f"🗳 recriando {titulo_enq} com IA",
                )
            md_novo, bloco, origem, usou_ia_enq = _substituir_enquete_incompleta(md, idioma, gerar)
            if bloco:
                md = md_novo
                n_op = sum(1 for l in bloco.split("\n") if _RE_BULLET.match(l))
                perg = _extrair_pergunta_enquete(bloco)
                corr_enq = f"{origem} ({n_op} opções" + (f": '{perg}'" if perg else "") + ")"
                registrar(titulo_enq, CORRIGIDO, encontrado=enc_enq, corrigido=corr_enq, usou_ia=usou_ia_enq)
            else:
                registrar(titulo_enq, AVISO, encontrado=enc_enq + " e não foi possível recriar")
        elif info["perguntas_enquete"] > 1:
            enc_enq = (
                f"{info['perguntas_enquete']} enquetes no bloco '{info['titulo_enquete_original']}' "
                f"({info['opcoes_enquete']} opções no total)"
            )
            md, unificada, perg = _limpar_enquete_multipla(md, idioma)
            if unificada:
                _, info_pos = reorganizar_bloco_final(md, idioma)
                corr_enq = (
                    f"mantida apenas uma enquete em '## {titulo_enq}' ({info_pos['opcoes_enquete']} opções"
                    + (f": '{perg}'" if perg else "") + ")"
                )
                registrar(titulo_enq, CORRIGIDO, encontrado=enc_enq, corrigido=corr_enq)
            else:
                registrar(titulo_enq, AVISO, encontrado=enc_enq)
        elif info["enquete_renomeada"] or info["enquete_duplicada"]:
            enc_parts = []
            if info["enquete_renomeada"]:
                enc_parts.append(f"título fora do padrão ('{info['titulo_enquete_original']}')")
            if info["enquete_duplicada"]:
                enc_parts.append("mais de uma seção de enquete separada")
            perg = info.get("pergunta_enquete") or ""
            corr_enq = (
                f"mantida apenas uma enquete em '## {titulo_enq}' ({info['opcoes_enquete']} opções"
                + (f": '{perg}'" if perg else "") + ")"
                if info["enquete_duplicada"]
                else f"padronizado para '## {titulo_enq}' ({info['opcoes_enquete']} opções)"
            )
            registrar(
                titulo_enq, CORRIGIDO,
                encontrado="; ".join(enc_parts),
                corrigido=corr_enq,
            )
        else:
            registrar(titulo_enq, OK, f"presente com {info['opcoes_enquete']} opções")
    else:
        enc_enq = "edição sem seção de enquete"
        bloco, origem, usou_ia_enq = None, "", False
        if gerar:
            _emitir(
                notificar, "ia_inicio", titulo_enq,
                encontrado=enc_enq,
                acao=f"criando {titulo_enq} com IA a partir da pauta...",
                etapa=f"🗳 criando {titulo_enq} com IA",
            )
            try:
                bloco = _montar_bloco_enquete(gerar(_contexto_para_enquete(md), PROMPT_ENQUETE[idioma]), idioma)
                if bloco:
                    origem = "criada pela IA a partir da pauta"
                    usou_ia_enq = True
            except Exception:
                bloco = None
        if not bloco:
            bloco = enquete_de_fallback(md, idioma)
            origem = "criada com as manchetes do dia (IA indisponível)"
        if bloco:
            md = md.rstrip() + "\n\n" + bloco
            n_op = sum(1 for l in bloco.split("\n") if _RE_BULLET.match(l))
            perg = _extrair_pergunta_enquete(bloco)
            corr_enq = f"{origem} ({n_op} opções" + (f": '{perg}'" if perg else "") + ")"
            registrar(titulo_enq, CORRIGIDO, encontrado=enc_enq, corrigido=corr_enq, usou_ia=usou_ia_enq)
        else:
            registrar(titulo_enq, AVISO, encontrado="edição sem enquete e pauta muito curta para criar uma")

    # 9b. Validação factual/numérica da pergunta da Enquete do Dia contra a matéria correspondente
    chk_enq = validar_fatos_enquete_detalhado(md, idioma=idioma)
    if not chk_enq["ok"]:
        enc_div = "; ".join(
            f"'{d['enquete']}' vs. matéria '{d['secao']}' ({', '.join(d['materia']) or 'ausente'})"
            for d in chk_enq["divergencias"][:2]
        )
        if gerar:
            _emitir(
                notificar, "ia_inicio", f"{titulo_enq} (fatos)",
                encontrado=f"divergência factual na pergunta: {enc_div}",
                acao=f"corrigindo {titulo_enq} para alinhar dado factual...",
                etapa=f"🗳 corrigindo fatos em {titulo_enq}",
            )
        md_corr, bloco_corr, orig_corr, usou_ia_corr = _corrigir_enquete_divergente(
            md, idioma, chk_enq, gerar=gerar,
        )
        if bloco_corr:
            md = md_corr
            perg_corr = _extrair_pergunta_enquete(bloco_corr)
            corr_txt = orig_corr + (f" ('{perg_corr}')" if perg_corr else "")
            registrar(
                f"{titulo_enq} (fatos)",
                CORRIGIDO,
                encontrado=f"divergência factual na pergunta: {enc_div}",
                corrigido=corr_txt,
                usou_ia=usou_ia_corr,
            )
        else:
            registrar(
                f"{titulo_enq} (fatos)",
                AVISO,
                encontrado=f"divergência factual na pergunta: {enc_div}",
            )

    # 10. Notícias extraídas + Ordem final (garante reordenação caso alguma etapa anterior tenha mexido no fim)
    _, secoes = dividir_secoes(md)
    if secoes and not _RE_ENQUETE.match(secoes[-1]["titulo"]) and any(_eh_enquete(s) for s in secoes):
        md, info_re = reorganizar_bloco_final(md, idioma)
        info["mudou_ordem"] = info["mudou_ordem"] or info_re["mudou_ordem"]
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

    ultima = secoes[-1]["titulo"] if secoes else ""
    if _RE_ENQUETE.match(ultima):
        if info["mudou_ordem"]:
            fora = _amostra(info.get("fora_de_ordem") or [], 3)
            enc_ord = (
                f"seção(ões) fora de posição ({fora}) antes do fim das notícias"
                if fora else "seções finais fora da ordem esperada"
            )
            registrar(
                "Ordem do bloco final", CORRIGIDO,
                encontrado=enc_ord,
                corrigido=f"reordenado para notícias → {titulo_voz if info['voz'] else '…'} → {titulo_enq}",
            )
        else:
            registrar("Ordem do bloco final", OK, f"notícias → {titulo_voz if info['voz'] else '…'} → {titulo_enq}")
    else:
        registrar("Ordem do bloco final", AVISO, encontrado=f"última seção é '{ultima}' (esperado: {titulo_enq})")

    ordem = ["Cabeçalho", "Notícias", "Integridade", "Tabelas", "Links", "Ruído", "Revisão", "Idioma",
             titulo_voz, titulo_enq, "Ordem"]
    rel.checagens.sort(key=lambda c: next((i for i, p in enumerate(ordem) if c.regra.startswith(p)), len(ordem)))
    return re.sub(r"\n{3,}", "\n\n", md).strip(), rel


# --- Pré-auditoria QA (Trilha 4A — --auditar) --------------------------------

_RE_TITULO_INGLES_PT = re.compile(
    r"^##\s+(?:AI\s+LIKE\s+A\s+PRO|Drop\s+Like\s+It['’]?s\s+Hot|Quick\s+Picks?|Quick\s+Takes?|Need\s+to\s+Know|Big\s+Picture|Paper\s+of\s+the\s+Day)\s*$",
    re.I | re.M,
)


def auditar_markdown_qa(md, nome="", idioma=None):
    """Executa pré-auditoria estrutural e de densidade para NotebookLM (usada em `--auditar`).

    Retorna dict com `nome`, `kb`, `modo_notebooklm`, `noticias`, `idioma`, `alertas` (lista de dicts).
    """
    texto = (md or "").strip()
    bytes_tam = len(texto.encode("utf-8"))
    kb = round(bytes_tam / 1024, 1)
    if idioma is None:
        idioma = "en" if ("dispatch" in (nome or "").lower() or "## Daily Poll" in texto) else "pt"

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

    # 5) Cabeçalhos em inglês em MD português
    if idioma != "en":
        tits_en = [m.group(0).strip() for m in _RE_TITULO_INGLES_PT.finditer(texto)]
        if tits_en:
            alertas.append({"nivel": "aviso", "codigo": "titulo_en_em_pt", "msg": f"Cabeçalho(s) em inglês em MD PT: {', '.join(tits_en)}"})

    # 6) Imparcial faltante ou descrição de imagem sem % em Voz dos Ouvintes
    for s in secoes:
        if _eh_voz(s):
            bloco_v = "\n".join(s["linhas"])
            if re.search(r"não\s+informado", bloco_v, re.I):
                alertas.append({"nivel": "erro", "codigo": "imparcial_faltante", "msg": "Voz dos Ouvintes contém '(não informado)' sem cálculo de %"})
            if re.search(r"\[(?:Descri[cç][aã]o\s+da\s+Imagem|Image\s+Description)\s*:", bloco_v, re.I):
                alertas.append({"nivel": "aviso", "codigo": "descricao_imagem_voz", "msg": "Voz dos Ouvintes contém [Descrição da Imagem: ...] sem números (risco de alucinação de %)"})

    # 6b) Citações isoladas de veículos entre parênteses no fim de frase/parágrafo: (The Guardian), (Exame), (NeoFeed), (InfoMoney).
    rx_cit_veic = compilar_regex_citacao_veiculo()
    cits_veic = [m.group(0).strip() for m in rx_cit_veic.finditer(texto)]
    if cits_veic:
        alertas.append({"nivel": "aviso", "codigo": "citacao_veiculo_parentese", "msg": f"Crédito(s) de veículo no fim de parágrafo: {', '.join(cits_veic[:3])}"})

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

    if not secoes or not _RE_ENQUETE.match(secoes[-1]["titulo"]):
        alertas.append({"nivel": "erro", "codigo": "sem_enquete_final", "msg": "Última seção não é Enquete do Dia / Daily Poll"})
    else:
        chk_enq_qa = validar_fatos_enquete_detalhado(texto, idioma=idioma)
        if not chk_enq_qa["ok"]:
            det_div = "; ".join(
                f"{d['enquete']} (matéria '{d['secao']}': {', '.join(d['materia']) or 'ausente'})"
                for d in chk_enq_qa["divergencias"][:2]
            )
            alertas.append({
                "nivel": "aviso",
                "codigo": "enquete_divergencia_factual",
                "msg": f"Divergência factual na pergunta da enquete: {det_div}",
            })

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
        "You are a precision news editor. Today's edition is oversized and the Markdown section below contains "
        "verbose filler/SEO padding. Tighten this section into crisp factual journalism (reducing length by roughly "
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


def compactar_mega_edicao_detalhado(
    md,
    idioma="pt",
    compactar=None,
    limite_bytes=30000,
    min_chars_secao=1800,
    max_secoes=8,
):
    """Compacta apenas seções muito extensas em mega-edições (>limite_bytes), preservando 100% das notícias e números."""
    bytes_antes = len((md or "").encode("utf-8"))
    info = {
        "acionada": False,
        "secoes_compactadas": [],
        "bytes_antes": bytes_antes,
        "bytes_depois": bytes_antes,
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
    prompt = PROMPT_COMPACTACAO_SECAO["en" if idioma == "en" else "pt"]
    alvo_bytes = int(limite_bytes * 0.90)
    bytes_atual = bytes_antes
    tentativas = 0

    for idx, _ in elegiveis:
        if bytes_atual <= alvo_bytes or tentativas >= max_secoes:
            break
        tentativas += 1
        bloco_orig = "\n".join(secoes[idx]["linhas"]).strip()
        try:
            resp = compactar(bloco_orig, prompt)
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
