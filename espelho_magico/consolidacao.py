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
    r"\b(Disney|Apple\s+TV|Paramount|Discovery|ESPN|GamesRadar|Star|Globoplay)\+(?!\w)",
    re.I,
)
_RE_NAO_PEGADINHA_RISOS = re.compile(r"^\s*\*?N[aã]o\s+[eé]\s+pegadinha,?\s*risos\.?\*?[ \t]*", re.I | re.M)
_RE_RISOS_CACOETE = re.compile(r"(?:\s*\(\s*risos\.?\s*\)|(?:,\s*|\.\s+)risos\.?(?=\s|[\)*_.,;!?]|$))", re.I)
_RE_SUBTITULO_ESTAGI = re.compile(r"^(#{2,4}\s+)Estagi(?:\b[,!?:]?\s+.*)$", re.I | re.M)
_RE_CONECTOR_ORFAO_SECAO = re.compile(r"(^#{2,3}\s+[^\n]+\n+)Pelo\s+contr[aá]rio,\s+([^\s])", re.M)
_RE_TEXTO_MOSTRA = re.compile(r"\b(O|o)\s+texto\s+mostra\s+como\b")

_RE_RODAPE_SEO_CURTO = re.compile(
    r"\b(?:está disponível para|disponível para ps5|encerrou um hiato de|"
    r"tem lançamento marcado para|chega aos cinemas em|estreia nos cinemas em)\b",
    re.I,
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
    "semana", "semanas",
}

_SECOES_GIRO = (
    "need to know", "giro de notícias", "giro de noticias", "um giro pelas notícias",
    "um giro pelas noticias", "giro pelas notícias", "giro rápido", "giro rapido",
    "tour de manchetes", "tour de headlines", "tour pelas principais notícias",
    "tour pelas principais noticias", "headlines", "radar", "radar headlines",
    "quick takes", "quick picks", "destaques rápidos", "destaques rapidos",
    "mundo afora", "brasil adentro",
)

_PREFIXOS_ESPECIAIS_NAO_FUNDIR = (
    "resultados", "fechamento de mercado", "markets", "agenda", "voz dos",
    "listener", "enquete", "daily poll", "aspas do dia", "quote of the day",
    "curiosidade", "game do", "trivia", "drop the pin", "around the web",
    "confira a lista", "panorama",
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


def _paragrafo_ja_visto(nb, tb, vistos):
    eh_seo = _eh_rodape_seo_curto(nb)
    for v_norm, v_tok in vistos:
        if nb == v_norm:
            return True
        if eh_seo and _eh_rodape_seo_curto(v_norm):
            if SequenceMatcher(None, nb, v_norm).ratio() >= 0.78:
                return True
        if len(nb) >= 90 and len(v_norm) >= 90:
            if SequenceMatcher(None, nb, v_norm).ratio() >= 0.72:
                return True
            if len(tb) >= 10 and len(v_tok) >= 10:
                if len(tb & v_tok) / min(len(tb), len(v_tok)) >= 0.75:
                    return True
    return False


def _remover_paragrafos_redundantes(texto):
    """Remove parágrafos de ficha técnica/sinopse repetidos entre seções `##` distintas e descarta
    seções `##` subsequentes cujo corpo (>65% dos parágrafos, min 3) já foi coberto em seção anterior.
    """
    secoes = [{"titulo": None, "linhas": []}]
    for linha in texto.split("\n"):
        if linha.startswith("## "):
            secoes.append({"titulo": linha[3:].strip(), "linhas": [linha]})
        else:
            secoes[-1]["linhas"].append(linha)

    vistos = []
    mantidas = []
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
        prosa_total = 0
        prosa_dup = 0
        for b in blocos:
            eh_prosa = not b.startswith("#") and not re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", b) and b != "---"
            nb = _norm_paragrafo(b)
            tb = _tokens_paragrafo(nb)
            rastreavel = len(nb) >= 55 or _eh_rodape_seo_curto(nb)
            if eh_prosa and rastreavel:
                if len(nb) >= 55:
                    prosa_total += 1
                if _paragrafo_ja_visto(nb, tb, vistos):
                    if len(nb) >= 55:
                        prosa_dup += 1
                    continue
            novos_blocos.append(b)

        if prosa_total >= 3 and prosa_dup / prosa_total >= 0.65:
            if rabo:
                mantidas.append("\n".join(rabo).strip())
            continue
        if not novos_blocos and blocos:
            novos_blocos = [blocos[0]]

        for b in novos_blocos:
            nb = _norm_paragrafo(b)
            if len(nb) >= 55 or _eh_rodape_seo_curto(nb):
                vistos.append((nb, _tokens_paragrafo(nb)))

        partes_sec = [s["linhas"][0]]
        if novos_blocos:
            partes_sec.append("\n\n".join(novos_blocos))
        if rabo:
            partes_sec.append("\n".join(rabo).strip())
        mantidas.append("\n\n".join(p for p in partes_sec if p))

    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(p for p in mantidas if p)).strip()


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
        if not s["titulo"] or not _eh_secao_giro(s["titulo"]):
            nova_lista.append(s)
            continue

        novas_linhas = [s["linhas"][0]]
        bullets_restantes = 0
        for linha in s["linhas"][1:]:
            if not re.match(r"^\s*[-*•]\s+", linha):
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
                    if (len(hits) >= 3 and prop >= 0.60) or (
                        len(hits) >= 2 and len(pal_b) == 3 and prop >= 0.66 and tem_proprio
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


def consolidar_secoes_mesmo_assunto_detalhado(texto):
    """Concatena seções `##` do mesmo assunto sob `###` e absorve bullets redundantes sem perder números.

    Retorna `(texto_consolidado, {"secoes_concatenadas": [...], "bullets_absorvidos": [...]})`.
    """
    info = {"secoes_concatenadas": [], "bullets_absorvidos": []}
    if not texto or not texto.strip():
        return texto, info

    nums_antes = set(_numeros(texto))
    secoes, absorvidos = _absorver_bullets_redundantes(_dividir_h2(texto))
    info["bullets_absorvidos"] = absorvidos

    consolidadas = []
    meta_norm = []
    for s in secoes:
        tit = s["titulo"]
        if _eh_secao_especial_nao_fundir(tit):
            consolidadas.append(s)
            meta_norm.append(None)
            continue

        t_nov = _palavras_topico(tit)
        pares_nov = _pares_proprios_adjacentes(tit)
        miolo_nov, rabo_nov = _separar_rabo(s["linhas"][1:])
        corpo_nov_txt = "\n".join(miolo_nov).strip()
        c_nov = _palavras_topico(corpo_nov_txt)

        idx_alvo = None
        melhor_score = None
        if corpo_nov_txt:
            for k, meta in enumerate(meta_norm):
                if meta is None:
                    continue
                t_ant, c_ant, pares_ant = meta
                comum_tit = t_ant & t_nov
                if not comum_tit:
                    continue
                comum_total = (t_ant | c_ant) & (t_nov | c_nov)
                comum_corpo = c_ant & c_nov
                ratio_corpo = len(comum_corpo) / max(1, min(len(c_ant), len(c_nov)))
                so_nome_pessoa = (
                    len(comum_tit) == 2
                    and frozenset(comum_tit) in (pares_ant & pares_nov)
                )
                match_forte_corpo = len(comum_corpo) >= 6 and ratio_corpo >= 0.45
                if (not so_nome_pessoa and len(comum_tit) >= 2 and len(comum_total) >= 5) or (
                    len(comum_tit) >= 1 and match_forte_corpo
                ):
                    score = (len(comum_corpo), len(comum_total), k)
                    if melhor_score is None or score > melhor_score:
                        melhor_score = score
                        idx_alvo = k

        if idx_alvo is None:
            consolidadas.append(s)
            meta_norm.append((t_nov, c_nov, pares_nov))
            continue

        alvo = consolidadas[idx_alvo]
        conteudo_alvo, rabo_alvo = _separar_rabo(alvo["linhas"])
        vistos_alvo = [
            (_norm_paragrafo(b), _tokens_paragrafo(_norm_paragrafo(b)))
            for b in re.split(r"\n{2,}", "\n".join(conteudo_alvo[1:]))
            if len(_norm_paragrafo(b)) >= 55
        ]
        blocos_novos = []
        for b in re.split(r"\n{2,}", corpo_nov_txt):
            b_str = b.strip()
            if not b_str:
                continue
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


def consolidar_secoes_mesmo_assunto(texto):
    """Versão simplificada de `consolidar_secoes_mesmo_assunto_detalhado`: retorna apenas o Markdown."""
    novo, _ = consolidar_secoes_mesmo_assunto_detalhado(texto)
    return novo


def deduplicar_secoes(texto, consolidar=True):
    """Remove seções com título repetido e parágrafos/seções redundantes sem perder conteúdo."""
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


def sanitizar_markdown_final(texto, consolidar=True):
    """Higieniza o Markdown final antes de salvar e subir para o Drive."""
    m_cerca = _RE_CERCA_EXTERNA.match(texto)
    if m_cerca:
        texto = m_cerca.group(1)

    texto = _RE_APROFUNDE.sub("", texto)
    texto = _RE_TWITTER_LIXO.sub("", texto)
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
    limpo = deduplicar_secoes(limpo, consolidar=consolidar)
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
