"""Pré-limpeza do HTML das newsletters antes de enviar à IA.

Remove estilos, scripts, pixels de rastreamento, URLs e lixo recorrente e converte para
Markdown. Isso reduz muito os tokens enviados, o que diminui os erros 429 e o risco de
truncamento da resposta.
"""
import re

from bs4 import BeautifulSoup, Comment
from markdownify import markdownify

_TAGS_REMOVIDAS = ["script", "style", "head", "meta", "link", "noscript", "title", "svg", "iframe", "form", "nav", "footer", "aside"]

_ALT_DECORATIVO = re.compile(
    r"^(logo|logotipo|image|imagem|img|icon|ícone|icone|spacer|banner|pixel|"
    r"divider|separador|avatar|foto|photo|picture|header|footer|rodapé.*|capa.*|\s*)$",
    re.I,
)

# Termos comuns em créditos puros de fotógrafo / agência (ruído puro para áudio no NotebookLM)
_CREDITO_PADRAO = re.compile(
    r"^(?:foto|cr[eé]dito|imagem|fonte|por|by|source|photo|image|credit|illustration|artwork(?:\s+by)?)\s*[:\-–—]\s*.+$|"
    r"^[^\n|/–—]{1,40}\s*(?:[|/–—]|\bvia\b)\s*(?:reprodu[cç][aã]o|getty(?:\s*images)?|globo|uol|afp|reuters|"
    r"estad[aã]o|folha|x|twitter|unsplash|divulga[cç][aã]o|fortune|bloomberg|ap|shutterstock|"
    r"vatican|axios|metr[oó]poles|ge|estadao|cnn|bbc|cnbc|divulga|instagram|facebook|flickr|fanduel|apollo)\s*\.?$",
    re.I,
)

# Linhas descartadas após a conversão (CTAs, rodapés e cabeçalhos de e-mail).
_PADROES_LINHA = [
    r"(?i)^\W*\(?leia mais(?:\s+aqui)?\)?\W*$",
    r"(?i)^\W*\(?clique aqui(?:\s+para\s+.*)?\)?\W*$",
    r"(?i)^\W*\(?aprofund[ea]\)?\W*$",
    r"(?i)^\W*no que estamos clicando\W*$",
    r"(?i)^\W*(?:compartilhe|compartilhar|compartilhe no whatsapp)\b.*$",
    r"(?i)^\W*clique para compartilhar\b.*$",
    r"(?i)^\W*ouça este episódio\b.*$",
    r"(?i)^\W*responda à nossa pesquisa\b.*$",
    r"(?i)^Responder a:.*$",
    r"(?i)^Para:.*$",
    r"<[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}>",
    r"(?i)^Boas-vindas às.*$",
    r"(?i)^.*Leia Online.*$",
    r"(?i)^\s*Read online\s*$",
    r"(?i)^\s*\*{0,2}(?:Source|Photo|Image|Credit|Illustration|Artwork(?:\s+by)?|Fonte)\*{0,2}\s*:\*{0,2}\s*[^\n]{1,80}$",
    r"(?i)^Assine a .* PRO para continuar lendo.*$",
    r"(?i)^Assinar e continuar lendo.*$",
    r"(?i)^.*Go Premium to keep reading.*$",
    r"(?i)^Atualize suas preferências de e-mail.*$",
    r"(?i)^.*(cancelar inscrição|descadastr|unsubscribe).*$",
    r"(?i)^© \d{4}.*$",
    r"(?i)^Reservar minha vaga.*$",
    r"(?i)^\s*(?:view this email in your browser|ver este e-mail no navegador|listen to this episode)\s*$",
    r"(?i)^\s*(?:tempo de leitura\s*:|reading time\s*:|today['’]s reading time is\b).*$",
]
_PADROES_COMPILADOS = [re.compile(p, re.MULTILINE) for p in _PADROES_LINHA]
_RE_MARCADOR_DESCRICAO_IMAGEM = re.compile(
    r"[ \t]*\[\s*(?:"
    r"descri[cç][aã]o\s+d[ae]\s+(?:imagem|foto|ilustra[cç][aã]o|figura)|"
    r"image\s+description|photo\s+description|alt(?:\s+text)?|"
    r"imagem|image|foto|photo|ilustra[cç][aã]o|illustration|figura|figure|legenda(?:\s+da\s+imagem)?"
    r")\s*:\s*[^\]]*\][ \t]*(?:\r?\n)?",
    re.I,
)

_CABECALHO_RELACIONADOS = re.compile(
    r"^(?:(?:leia|veja|confira)\s+(?:mais\s+sobre\s+.+|tamb[eé]m)|"
    r"(?:mat[eé]rias|not[ií]cias|posts|artigos)\s+relacionad[oa]s)\s*:?$",
    re.I,
)

_RE_CABECALHO_MD = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_RE_BLOCO_PATROCINADO_PRE = re.compile(
    r"^(?:(?:#{1,6}[ \t]*)?\*{0,2}(?:DROPPED[ \t]+BY|SPONSORED[ \t]+BY|APRESENTADO[ \t]+POR|OFERECIMENTO|"
    r"CAMPANHA[ \t]+FOMO[ \t]+ZERO|COLLAB[ \t]+COM)\b[^\n]*\n+)"
    r"(?:(?:#{1,2}[ \t]+[^\n]+\n+))?"
    r".*?(?=\n#{1,6}[ \t]+\S|\n\*\*(?:HEADLINES|QUICK[ \t]+TAKES|AGENDA|GR[ÁA]FICO)\*\*|\Z)",
    re.S | re.I | re.M,
)
_RE_CARD_CUPOM_PRE = re.compile(
    r"^#{1,3}[ \t]+Cupom[ \t]+(?!fiscal\b)\S[^\n]*(?:desconto|off|oferta|assinar|black[ \t]+friday|promo[cç][aã]o)[^\n]*\n"
    r".*?(?=\n#{1,2}[ \t]+\S|\n---[ \t]+IN[ÍI]CIO[ \t]+DA[ \t]+EDI[ÇC][ÃA]O|\Z)",
    re.S | re.I | re.M,
)
_RE_SECAO_RUIDO_PRE = re.compile(
    r"^(?:"
    r"Peak\s+Premium(?:\s*&\s*Advertising)?|"
    r"Advertise\s+with\b.*|"
    r"(?:[ÚU]ltima\s+chamada|Concorra\s+a|Sorteio)\b.*\biPhone\b.*|"
    r"Programa\s+de\s+indica[cç][aã]o.*|"
    r"Indique\s+(?:amigos|e\s+ganhe|o\s+the\s+news).*|"
    r"D[eê]nius\s+Games(?:\b.*)?|"
    r"Campanha\s+FOMO\s+Zero(?:\b.*)?"
    r")$",
    re.I,
)
_RE_SUMARIO_ABERTURA_PRE = re.compile(
    r"^\s*\*{0,2}(?:No\s+(?:AiDrops|MoneyDrops|TechDrops|Drop)\s+de\s+hoje|"
    r"Na\s+edi[cç][aã]o\s+de\s+hoje|In\s+today'?s\s+(?:edition|issue))\b[^\n]*:?\*{0,2}\s*$",
    re.I,
)
_RE_RODAPE_DROPS_PRE = re.compile(
    r"^\s*(?:[-*•>]\s*)?\*{0,2}(?:"
    r"O\s+que\s+(?:voc[eê]\s+)?achou\s+d[ae]\s+edi[cç][aã]o\s+de\s+hoje\??|"
    r"(?:🥇|🥈|🥉)\s*(?:Gostei|Bem\s+mais\s+ou\s+menos|Mais\s+ou\s+menos|N[aã]o\s+gostei)\b[^\n]*|"
    r"🤩\s*Baita\b[^\n]*|"
    r"Acompanhe\s+o\s+(?:AiDrops|MoneyDrops|TechDrops)\b[^\n]*|"
    r"\+?300\.000\s+l[ií]deres\b[^\n]*|"
    r"Conhe[çc]a\s+os\s+DROPS\b[^\n]*|Dropped\s+pelos\s+humanos\b[^\n]*|"
    r"Elevando\s+o\s+QI\s+da\s+internet\b[^\n]*|"
    r"Head\s+Office\s*:[^\n]*|Fazer\s+login\s*|Veja\s+as\s+edi[cç][õo]es\s+anteriores\s*|Keep\s+Reading\s*"
    r")\*{0,2}\s*$",
    re.I,
)


def _limpar_blocos_ruido_pre_ia(texto):
    """Remove blocos patrocinados, cupons, enquetes/quadros visuais e rodapés de newsletter antes da IA (fail-open)."""
    if not texto or not texto.strip():
        return texto
    try:
        limpo = _RE_BLOCO_PATROCINADO_PRE.sub("", texto)
        limpo = _RE_CARD_CUPOM_PRE.sub("", limpo)

        # Remove seções explícitas de ruído (Peak Premium, Dênius Games, FOMO Zero, sorteios de iPhone)
        linhas_sec = []
        nivel_ignorado = None
        for linha in limpo.splitlines():
            m_cab = _RE_CABECALHO_MD.match(linha)
            if m_cab:
                nivel = len(m_cab.group(1))
                tit = re.sub(r"[*_`]+", "", m_cab.group(2)).strip()
                if nivel_ignorado is not None:
                    if nivel <= nivel_ignorado:
                        nivel_ignorado = None
                    else:
                        continue
                if nivel in (2, 3) and _RE_SECAO_RUIDO_PRE.match(tit):
                    nivel_ignorado = nivel
                    continue
            elif nivel_ignorado is not None:
                continue
            linhas_sec.append(linha)
        limpo = "\n".join(linhas_sec)

        # Remove sumários de abertura ('No Drop de hoje...' + bullets) e rodapés de avaliação/expediente
        linhas_fin = []
        em_sumario = False
        for linha in limpo.splitlines():
            st = linha.strip()
            if _RE_SUMARIO_ABERTURA_PRE.match(st):
                em_sumario = True
                continue
            if em_sumario:
                if not st:
                    continue
                if re.match(r"^(?:[-*•→]\s+|\*\*)", st) and not _RE_CABECALHO_MD.match(st):
                    continue
                em_sumario = False
            if _RE_RODAPE_DROPS_PRE.match(st):
                continue
            linhas_fin.append(linha)
        limpo = "\n".join(limhas for limhas in [l for l in linhas_fin])

        # Reaplica filtros conservadores de quadros visuais e enquetes/feedback internos de newsletter
        from .consolidacao import (
            filtrar_paragrafos_enquete_audiencia,
            remover_enquetes_e_feedback_newsletter,
            remover_quadros_visuais_newsletter,
        )

        limpo = remover_quadros_visuais_newsletter(limpo)
        limpo = remover_enquetes_e_feedback_newsletter(limpo)
        limpo = filtrar_paragrafos_enquete_audiencia(limpo)
        return re.sub(r"\n{3,}", "\n\n", limpo).strip()
    except Exception:
        return texto


def _eh_alt_informativo(alt):
    alt = alt.strip()
    if not alt or len(alt) < 4:
        return False
    if _ALT_DECORATIVO.match(alt):
        return False
    if re.search(r"\.(?:png|jpe?g|gif|webp|svg)$", alt, re.I):
        return False
    if alt.startswith("http://") or alt.startswith("https://"):
        return False
    if _CREDITO_PADRAO.match(alt):
        return False
    if alt.lower() in ("getty images", "reprodução", "divulgação", "afp", "reuters", "the news", "tns", "axios"):
        return False
    return True


def _eh_pixel(img):
    for attr in ("width", "height"):
        valor = str(img.get(attr, "")).strip().lower().replace("px", "")
        if valor.isdigit() and int(valor) <= 3:
            return True
    estilo = str(img.get("style", "")).replace(" ", "").lower()
    return "width:1px" in estilo or "height:1px" in estilo or "display:none" in estilo


def _eh_oculto(tag):
    estilo = str(tag.get("style", "")).replace(" ", "").lower()
    return "display:none" in estilo or "visibility:hidden" in estilo or "max-height:0" in estilo


def _remover_blocos_relacionados(soup):
    """Remove widgets de portais do tipo 'Leia mais sobre X' / 'Veja também' seguidos de lista de links."""
    for tag in list(soup.find_all(["h2", "h3", "h4", "h5", "p", "strong", "b"])):
        if tag.decomposed:
            continue
        texto = " ".join(tag.get_text(" ", strip=True).split())
        if not texto or len(texto) > 90 or not _CABECALHO_RELACIONADOS.match(texto):
            continue
        alvo = tag
        if tag.name in ("strong", "b") and tag.parent and tag.parent.name in ("p", "div", "h3", "h4"):
            texto_pai = " ".join(tag.parent.get_text(" ", strip=True).split())
            if texto_pai == texto:
                alvo = tag.parent
        proximo = alvo.find_next_sibling()
        if proximo and proximo.name in ("ul", "ol"):
            proximo.decompose()
        alvo.decompose()


def _compactar_linhas_tabela_dados(soup):
    """Preserva linhas de tabelas de dados (ex: fechamento de mercado, altas/baixas) na mesma linha.

    Tabelas de layout têm `<table>` aninhadas ou parágrafos longos dentro das células.
    Já tabelas de dados têm `<tr>` com 2 a 6 células (`<td>`/`<th>`) curtas e sem tabelas filhas.
    Agrupar essas células por ` | ` evita que uma tabela de cotações vire 200 linhas verticais soltas.
    """
    for tr in soup.find_all("tr"):
        if tr.decomposed or tr.find("table"):
            continue
        celulas = tr.find_all(["td", "th"], recursive=False)
        if not (2 <= len(celulas) <= 6):
            continue
        if any(c.find(["h1", "h2", "h3", "h4", "ul", "ol", "blockquote"]) for c in celulas):
            continue
        textos = [" ".join(c.get_text(" ", strip=True).split()) for c in celulas]
        textos_nao_vazios = [t for t in textos if t and t not in ("▲", "▼")]
        if len(textos_nao_vazios) >= 2 and all(len(t) <= 60 for t in textos_nao_vazios):
            linha_compacta = " | ".join(t for t in textos if t)
            novo_p = soup.new_tag("p")
            novo_p.string = linha_compacta
            tr.replace_with(novo_p)


def limpar_linhas(texto):
    """Aplica as regex de lixo recorrente, remove marcadores de descrição de imagem e normaliza espaços."""
    texto = _RE_MARCADOR_DESCRICAO_IMAGEM.sub("", texto or "")
    for padrao in _PADROES_COMPILADOS:
        texto = padrao.sub("", texto)
    texto = texto.replace("\x0c", "").replace("\u00a0", " ").replace("\u200c", "").replace("\u200b", "")
    texto = re.sub(r"[ \t]{2,}", " ", texto)
    texto = re.sub(r"[ \t]+\n", "\n", texto)
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    return texto.strip()


def html_para_markdown(html):
    """Converte o HTML do e-mail em Markdown enxuto, removendo tags de imagem e marcadores editoriais."""
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup(_TAGS_REMOVIDAS):
        tag.decompose()
    for comentario in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comentario.extract()
    for tag in soup.find_all(_eh_oculto):
        if not tag.decomposed:
            tag.decompose()

    for img in soup.find_all("img"):
        if not img.decomposed:
            img.decompose()

    # Remove widgets internos de "Leia mais sobre X / Veja também" antes de limpar tags <a>
    _remover_blocos_relacionados(soup)

    # Preserva linhas de tabelas de dados (cotações, índices, altas/baixas) antes de desmontar tabelas de layout
    _compactar_linhas_tabela_dados(soup)

    # E-mails usam tabelas aninhadas para layout; transformá-las em blocos evita
    # tabelas Markdown quebradas e economiza tokens.
    for tag in soup.find_all(["table", "tbody", "thead", "tfoot", "tr", "td", "th", "center"]):
        tag.name = "div"
        tag.attrs = {}

    markdown = markdownify(
        str(soup), heading_style="ATX", strip=["a"], bullets="-",
        escape_asterisks=False, escape_underscores=False,
    )
    limpo = limpar_linhas(markdown)
    return _limpar_blocos_ruido_pre_ia(limpo)


def preparar_conteudo(html, habilitado=True, minimo_caracteres=200):
    """Devolve o conteúdo a enviar para a IA (Markdown limpo ou o HTML original como fallback)."""
    if not habilitado or not html:
        return html
    try:
        markdown = html_para_markdown(html)
    except Exception:
        return html
    return markdown if len(markdown) >= minimo_caracteres else html
