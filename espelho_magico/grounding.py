"""Verificação cirúrgica de vínculos de entidades com Google Search (Gemini API, fail-open).

Atua exclusivamente sobre nomes próprios ambíguos (ex.: atletas ou técnicos sem
`(Clube)` explícito por perto), consultando o vínculo atual na data da edição e
injetando apenas `(Clube/Equipe)` de forma determinística no Markdown sem
reescrever texto, números, links ou estrutura.
"""
import json
import os
import re
import unicodedata
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote_plus

from google import genai
from google.genai import types

import requests

from . import config
from .log import escape, log_detalhe, logger

_RE_SECOES_IGNORADAS = re.compile(
    r"^\s*(?:RESULTADOS\s+RECENTES|Agenda(?:\s+d[aeo]\s+\S+|\s+Econ[ôo]mica|\s+de\s+Mercado)?|"
    r"Fechamento\s+de\s+Mercado|Panorama\s+de\s+Mercado|Markets|Cota[çc][õo]es|"
    r"Em\s+Alta\s+e\s+Em\s+Baixa|Indicadores(?:\s+Econ[ôo]micos)?|"
    r"Aspas\s+do\s+Dia|Enquete\s+do\s+Dia|Daily\s+Poll|"
    r"Voz\s+dos\s+Ouvintes|Listener\s+Feedback)\b",
    re.I,
)
_RE_CARGO_ESPORTIVO = re.compile(
    r"\b(?:goleir[oa]|zagueir[oa]|atacante|meia(?:-atacante)?|volante|lateral|"
    r"artilheir[oa]|t[ée]cnic[oa]|treinador(?:a)?|executivo\s+de\s+futebol|"
    r"coordenador(?:\s+ofensivo|\s+defensivo)?|jogador(?:a)?|atleta|piloto)\s+"
    r"(?:\*\*|\*)?([A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,}(?:\s+(?:da|de|do|dos|das)\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,}|\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,})?)"
    r"(?![A-Za-zÀ-ÿ0-9_-])",
    re.U,
)
_RE_NOME_COMPOSTO = re.compile(
    r"(?<![A-Za-zÀ-ÿ0-9_-])"
    r"([A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,}(?:\s+(?:da|de|do|dos|das)\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,}|\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,})+)"
    r"(?![A-Za-zÀ-ÿ0-9_-])",
    re.U,
)
_RE_NOME_DESTAQUE = re.compile(
    r"(?<![A-Za-zÀ-ÿ0-9_-])(?:\*\*|\*)([A-ZÀ-Ý][A-Za-zÀ-ÿ']{2,})(?:\*\*|\*)(?![A-Za-zÀ-ÿ0-9_-])",
    re.U,
)
_RE_NOME_COM_VINCULO = re.compile(
    r"(?<![A-Za-zÀ-ÿ0-9_-])"
    r"([A-ZÀ-Ý][A-Za-zÀ-ÿ']{2,}(?:\s+(?:da|de|do|dos|das)\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,}|\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,})?)"
    r"(?=(?:\*\*|\*)?\s*\([^)\n]{2,40}\))",
    re.U,
)
_NOME_PESSOA_COMPOSTO = (
    r"[A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,}"
    r"(?:\s+(?:da|de|do|dos|das)\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,}|\s+[A-ZÀ-Ý][A-Za-zÀ-ÿ']{1,})+"
)
_RE_NOME_COMPOSTO_COM_VINCULO = re.compile(
    rf"(?<![A-Za-zÀ-ÿ0-9_-])({_NOME_PESSOA_COMPOSTO})(?=(?:\*\*|\*)?\s*\([^)\n]{{2,40}}\))",
    re.U,
)
_RE_GATILHO_POLITICA = re.compile(
    r"\b(?:[Mm]inistr[oa]s?|[Ss]ecret[áa]ri[oa]s?|[Gg]overnador(?:a)?|[Pp]refeit[oa]|[Pp]remi[êe]|"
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
    "champions league", "premier league", "intercontinental", "copa america", "copa américa",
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
}

_PROMPT_SISTEMA_GROUNDING = (
    "Você é um verificador cirúrgico de vínculos atuais de entidades esportivas/profissionais.\n"
    "TAREFA ÚNICA: usando o Google Search, confirme qual é o clube, seleção ou organização ATUAL "
    "(na data de referência informada) de cada pessoa listada.\n"
    "REGRAS RÍGIDAS:\n"
    "1. Responda EXCLUSIVAMENTE um objeto JSON válido neste formato exato:\n"
    '{"entidades": [{"nome": "...", "vinculo": "...", "confianca": "alta|media|baixa"}]}\n'
    "2. NÃO reescreva texto, NÃO resuma notícias e NÃO adicione fatos extras.\n"
    "3. Sempre que a busca confirmar o clube/equipe atual do atleta ou técnico na data da edição "
    "(inclusive em janela recente ou pré-contrato vigente), retorne confianca='alta' e 'vinculo' preenchido; "
    "só use 'media' ou 'baixa' se houver dúvida real, aposentadoria sem clube ou fontes contraditórias.\n"
    "4. O campo 'nome' deve reproduzir exatamente o nome solicitado e 'vinculo' deve ser apenas o nome curto "
    "do clube/organização (ex.: 'Grêmio', 'Palmeiras', 'Vasco', 'Botafogo', 'Athletico', 'Chelsea')."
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


def _eh_candidato_pessoa_valido(nome):
    limpo = re.sub(r"\s+", " ", (nome or "").strip())
    if len(limpo) < 3 or len(limpo) > 45:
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
    """Bloqueia rótulos genéricos de categoria (Commodity, Indicador econômico, Índice, Moeda, Ativo...)."""
    v_norm = re.sub(r"[^a-z0-9]+", " ", _norm(vinculo)).strip()
    if not v_norm:
        return True
    if v_norm in _VINCULOS_GENERICOS_BLOQUEADOS:
        return True
    return bool(
        re.match(
            r"^(?:commodity|commodities|indicador(?:\s+econ[oô]mico|\s+macroecon[oô]mico)?|"
            r"[ií]ndice(?:\s+econ[oô]mico|\s+financeiro|\s+de\s+\w+)?|economic\s+indicator|stock\s+index)\b",
            v_norm,
        )
    )


_RE_VINCULO_PARENTETICO = re.compile(r"^\s*\(([^)\n]{2,40})\)")


def _extrair_vinculo_parentetico_atual(texto, fim_pos):
    """Extrai o vínculo parentético `(Clube)` imediatamente após a menção, se existir."""
    trecho_pos = texto[fim_pos:]
    trecho_pos_sem_enfase = re.sub(r"^(?:\*\*|\*)+", "", trecho_pos)
    m = _RE_VINCULO_PARENTETICO.match(trecho_pos_sem_enfase)
    if not m:
        return ""
    return re.sub(r"\s+", " ", m.group(1).strip())


def _tem_vinculo_explicito_proximo(texto, fim_pos):
    """Detecta vínculo parentético explícito `(Clube)` imediatamente após a menção."""
    return bool(_extrair_vinculo_parentetico_atual(texto, fim_pos))


def _limpar_links_para_varredura(linha):
    limpa = re.sub(r"https?://\S+", " ", linha or "")
    limpa = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", limpa)
    return limpa


def _vinculo_parentetico_nao_organizacao(vinculo):
    """Ignora parênteses numéricos, moedas, datas ou praças de mercado/estatística que não são cargo/empresa."""
    v = (vinculo or "").strip()
    if not v:
        return True
    if re.fullmatch(r"[\d.,/%+\-–\s]+", v) or re.match(r"^(?:US\$|R\$|€|£|\$|20\d{2})\b", v, re.I):
        return True
    norm_v = _norm(v)
    if norm_v in {
        "ny", "ice", "cme", "lme", "dalian", "b3", "ibge", "fgv",
        "usd", "brl", "eur", "ytd", "qoq", "yoy", "mom", "eua", "china", "brasil",
    }:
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
        for _ini, fim, nome, eh_gatilho_ou_livre in achados_linha:
            if not _eh_candidato_pessoa_valido(nome):
                continue
            chave = _norm(nome)
            if chave in vistas:
                continue
            if " " not in chave and any(v.endswith(" " + chave) for v in vistas):
                continue
            vinculo_atual = _extrair_vinculo_parentetico_atual(varredura, fim)
            if vinculo_atual and not auditar_vinculos_existentes:
                continue
            if vinculo_atual and _vinculo_redundante_ou_autoreferencial(nome, vinculo_atual):
                vinculo_atual = ""
            if vinculo_atual and perfil != "esportes" and _vinculo_parentetico_nao_organizacao(vinculo_atual):
                if not eh_gatilho_ou_livre:
                    continue
                vinculo_atual = ""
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
        confianca = str(item.get("confianca") or "").strip().lower()
        if not nome or confianca not in ("alta", "media", "baixa"):
            continue
        saida.append({"nome": nome, "vinculo": vinculo, "confianca": confianca})
    return saida


def _selecionar_modelos_grounding(modelos=None):
    preferido = config.GROUNDING_ENTIDADES_MODELO
    base = list(modelos or config.GEMINI_MODELS or [])
    flash = [m for m in base if m and "gemma" not in m.lower() and "flash" in m.lower()]
    if not flash:
        flash = [m for m in base if m and "gemma" not in m.lower()]
    if preferido:
        flash = [preferido] + [m for m in flash if m != preferido]
    if "gemini-flash-latest" not in flash and modelos is None:
        flash.append("gemini-flash-latest")
    if not flash:
        flash = ["gemini-flash-latest"]
    return list(dict.fromkeys(flash))


def _selecionar_modelos_leve_primeiro(modelos=None):
    """Ordena modelos priorizando `flash-lite` (ideal para JSON extrativo de manchetes RSS) e fallback `flash`."""
    cand = _selecionar_modelos_grounding(modelos)
    lites = [m for m in cand if "lite" in m.lower()]
    principais = [m for m in cand if "lite" not in m.lower()]
    return lites + principais


def _prompt_sistema_rss_por_perfil(perfil="esportes", idioma="pt"):
    if perfil == "politica_macro":
        alvo_desc = "o cargo público, ministério, banco central ou partido ATUAL"
        exemplos = '"Ministro da Fazenda", "Presidente do BC", "Governador de SP", "Treasury Secretary"'
    elif perfil == "corporativo_tech":
        alvo_desc = "a empresa ou cargo executivo ATUAL (ex.: CEO, fundador, empresa controlada)"
        exemplos = '"CEO da Anthropic", "CEO da Google", "Fundador da xAI", "OpenAI"'
    else:
        alvo_desc = "o clube/seleção/equipe ATUAL"
        exemplos = '"Palmeiras", "Grêmio", "Chelsea", "Real Madrid"'
    return (
        f"Você é um verificador factual do vínculo atual de entidades baseado nas manchetes recentes "
        f"do Google News RSS fornecidas pelo usuário. Para cada nome listado, analise as manchetes recentes e "
        f"identifique {alvo_desc} na data de referência.\n"
        "Regras:\n"
        "- Baseie-se prioritariamente nas manchetes recentes fornecidas para não usar cargo/empresa/clube antigo.\n"
        "- Responda EXCLUSIVAMENTE em JSON válido no formato:\n"
        '{"entidades": [{"nome": "Nome exato consultado", "vinculo": "Vínculo curto", "confianca": "alta|media|baixa"}]}\n'
        "- Use `confianca: \"alta\"` somente quando as manchetes confirmarem sem ambiguidade o vínculo atual.\n"
        "- Se as manchetes forem ausentes, conflitantes ou de homônimo duvidoso, use `confianca: \"baixa\"` e `vinculo: \"\"`.\n"
        f"- Nunca invente fatos; use vínculos curtos e usuais (ex.: {exemplos})."
    )


def _eh_erro_quota_429(msg):
    txt = str(msg or "")
    low = txt.lower()
    return "429" in txt and (
        "resource_exhausted" in low or "quota" in low or "limit: 0" in low
    )


def buscar_manchetes_google_news_rss(
    nomes,
    timeout=8,
    max_por_nome=3,
    fetcher=None,
    perfil="esportes",
    idioma="pt",
):
    """Consulta o feed gratuito do Google News RSS para obter manchetes recentes por perfil de entidade."""
    if not nomes:
        return {}
    timeout_rss = max(3, min(12, int(timeout or 8)))

    if perfil == "politica_macro":
        sufixo = "minister OR role OR party" if idioma == "en" else "ministro OR cargo OR partido"
    elif perfil == "corporativo_tech":
        sufixo = "CEO OR company" if idioma == "en" else "CEO OR empresa"
    else:
        sufixo = "soccer OR coach" if idioma == "en" else "futebol"

    hl, gl, ceid = ("en-US", "US", "US:en") if idioma == "en" else ("pt-BR", "BR", "BR:pt-419")

    def _fetch_um(nome):
        q = quote_plus(f'"{nome}" {sufixo}') if perfil != "esportes" else quote_plus(f"{nome} {sufixo}")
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
                    return nome, []
                xml_txt = getattr(resp, "text", "") or ""
            if not xml_txt.strip():
                return nome, []
            root = ET.fromstring(xml_txt)
            titulos = []
            for item in root.findall(".//item"):
                t_el = item.find("title")
                if t_el is not None and t_el.text:
                    titulos.append(re.sub(r"\s+", " ", t_el.text.strip()))
                    if len(titulos) >= max_por_nome:
                        break
            return nome, titulos
        except Exception:
            return nome, []

    manchetes = {}
    with ThreadPoolExecutor(max_workers=min(6, len(nomes))) as pool:
        for nome, titulos in pool.map(_fetch_um, nomes):
            manchetes[nome] = titulos
    return manchetes


def _montar_prompt_grounding(entidades, data_edicao="", contexto="", manchetes_rss=None):
    lista_nomes = [e["nome"] if isinstance(e, dict) else str(e) for e in entidades]
    trechos = [f"- {e['nome']}: {e.get('trecho', '')}" for e in entidades if isinstance(e, dict) and e.get("trecho")]
    data_txt = data_edicao or "data atual"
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
            conteudo_user += "\n\nManchetes recentes (Google News RSS):\n" + "\n".join(blocos)
    return conteudo_user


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
):
    """Camada primária sem search-tool pago: Google News RSS ao vivo + Gemini Flash-Lite JSON regular."""
    if not entidades:
        return [], ""
    chaves = list(api_keys if api_keys is not None else (config.GEMINI_API_KEYS or []))
    if not chaves:
        return [], ""

    lista_nomes = [e["nome"] if isinstance(e, dict) else str(e) for e in entidades]
    timeout_seg = int(timeout or config.GROUNDING_ENTIDADES_TIMEOUT or 25)
    manchetes_rss = buscar_manchetes_google_news_rss(
        lista_nomes,
        timeout=min(10, timeout_seg),
        fetcher=rss_fetcher,
        perfil=perfil,
        idioma=idioma,
    )
    com_manchete = sum(1 for v in manchetes_rss.values() if v)
    if com_manchete == 0:
        log_detalhe.info("[dim]  ℹ Grounding RSS: nenhuma manchete retornada para os candidatos.[/dim]")
        return [], ""

    if client_factory is None:
        http_opts = types.HttpOptions(timeout=timeout_seg * 1000)
        client_factory = lambda k: genai.Client(api_key=k, http_options=http_opts)  # noqa: E731

    modelos_cand = _selecionar_modelos_leve_primeiro(modelos)
    conteudo_rss = _montar_prompt_grounding(
        entidades,
        data_edicao=data_edicao,
        contexto=contexto,
        manchetes_rss=manchetes_rss,
    )
    cfg_rss = types.GenerateContentConfig(
        system_instruction=_prompt_sistema_rss_por_perfil(perfil=perfil, idioma=idioma),
        response_mime_type="application/json",
        temperature=0.0,
    )

    for modelo in modelos_cand:
        quota_erros = 0
        for chave in chaves:
            try:
                cliente = client_factory(chave)
                resp = cliente.models.generate_content(
                    model=modelo,
                    contents=[conteudo_rss],
                    config=cfg_rss,
                )
                itens = parsear_resposta_grounding_json(getattr(resp, "text", ""))
                if itens:
                    return itens, f"rss_gemini:{modelo}"
            except Exception as exc:
                msg = str(exc)[:120]
                if _eh_erro_quota_429(msg):
                    quota_erros += 1
                log_detalhe.warning(
                    f"[yellow]  ⚠ Grounding RSS+Gemini ({escape(modelo)}) falhou: {escape(msg)}[/yellow]"
                )
        if quota_erros >= len(chaves):
            continue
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
):
    """Consulta vínculos atuais (Camada A gratuita: RSS + Gemini JSON; Camadas B/C pagas só via opt-in)."""
    def _retornar(itens, provedor=""):
        return (itens, provedor) if retornar_meta else itens

    if not entidades:
        return _retornar([], "")
    chaves = list(api_keys if api_keys is not None else (config.GEMINI_API_KEYS or []))
    if not chaves:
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

    # Prioriza Camada A gratuita (Google News RSS + Gemini JSON regular) sempre que não for teste isolado de GoogleSearch
    if client_factory is None or rss_fetcher is not None or not usar_gs:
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
        )
        if itens_rss:
            return _retornar(itens_rss, prov_rss)

    erros = []
    conteudo_user = _montar_prompt_grounding(entidades, data_edicao=data_edicao, contexto=contexto)

    if usar_gs:
        modelos_cand = _selecionar_modelos_grounding(modelos)
        if client_factory is None:
            http_opts = types.HttpOptions(timeout=timeout_seg * 1000)
            client_factory = lambda k: genai.Client(api_key=k, http_options=http_opts)  # noqa: E731

        cfg_call = types.GenerateContentConfig(
            system_instruction=_PROMPT_SISTEMA_GROUNDING,
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.0,
        )

        for modelo in modelos_cand:
            quota_erros = 0
            for chave in chaves:
                try:
                    cliente = client_factory(chave)
                    resp = cliente.models.generate_content(
                        model=modelo,
                        contents=[conteudo_user],
                        config=cfg_call,
                    )
                    itens = parsear_resposta_grounding_json(getattr(resp, "text", ""))
                    if itens:
                        return _retornar(itens, f"google_search:{modelo}")
                    erros.append(f"{modelo}: JSON vazio/inválido")
                except Exception as exc:
                    msg = str(exc)[:120]
                    erros.append(f"{modelo}: {msg[:80]}")
                    if _eh_erro_quota_429(msg):
                        quota_erros += 1
                    log_detalhe.warning(
                        f"[yellow]  ⚠ Grounding Google Search ({escape(modelo)}) falhou: {escape(msg)}[/yellow]"
                    )
                    continue
            if quota_erros >= len(chaves):
                log_detalhe.warning(
                    f"[yellow]  ⚠ Grounding Google Search abortado após {quota_erros} falhas de cota 429 "
                    f"em {escape(modelo)} (evitando loop de modelos).[/yellow]"
                )
                break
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
                        {"role": "system", "content": _PROMPT_SISTEMA_GROUNDING},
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


def _vinculos_equivalentes(v1, v2):
    """Compara dois vínculos usando normalização canônica de clubes e fallback ASCII."""
    if not v1 or not v2:
        return False
    if _norm(v1) == _norm(v2):
        return True
    from .agenda_gol import normalizar_time_agenda

    return normalizar_time_agenda(v1) == normalizar_time_agenda(v2)


def aplicar_vinculos_entidades(markdown, entidades_confirmadas):
    """Injeta ou corrige ` (<Clube>)` de forma determinística na 1ª menção por seção quando confiança == 'alta'."""
    detalhes = {
        "injetados": [],
        "corrigidos": [],
        "confirmados_iguais": [],
        "ignorados_confianca": [],
        "ignorados_ja_explicitos": [],
        "ignorados_vinculo_invalido": [],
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
        if not nome or not vinculo:
            continue
        if len(vinculo) < 2 or len(vinculo) > 40 or any(c in vinculo for c in "[]()\n\r"):
            detalhes["ignorados_vinculo_invalido"].append(f"{nome} ({vinculo})")
            continue
        if _vinculo_redundante_ou_autoreferencial(nome, vinculo) or _eh_vinculo_generico_bloqueado(vinculo):
            detalhes["ignorados_vinculo_invalido"].append(f"{nome} -> ({vinculo})")
            continue
        if conf != "alta":
            detalhes["ignorados_confianca"].append(f"{nome} ({conf or 'indefinida'})")
            continue
        aptos.append((nome, vinculo))

    if not aptos:
        return markdown, detalhes

    linhas = markdown.splitlines()
    novas_linhas = []
    secao_ignorada = False
    injetados_na_secao = set()

    for linha in linhas:
        stripped = linha.strip()
        if stripped.startswith("# "):
            secao_ignorada = False
            novas_linhas.append(linha)
            continue
        if stripped.startswith("## "):
            secao_ignorada = bool(_RE_SECOES_IGNORADAS.match(stripped[3:].strip()))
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
        for nome, vinculo in aptos:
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
            for m_cand in rx.finditer(atual):
                s_i, e_i = m_cand.start(1), m_cand.end(1)
                if _esta_em_spans(s_i, e_i, spans_protegidos):
                    continue
                prefixo = atual[:s_i]
                if prefixo.count("(") > prefixo.count(")"):
                    continue
                m_valido = m_cand
                break
            if not m_valido:
                continue

            trecho_pos = atual[m_valido.end(1):]
            m_enfase = re.match(r"^((?:\*\*|\*)+)", trecho_pos)
            desloc_enfase = len(m_enfase.group(1)) if m_enfase else 0
            m_par = _RE_VINCULO_PARENTETICO.match(trecho_pos[desloc_enfase:])
            if m_par:
                vinculo_atual = re.sub(r"\s+", " ", m_par.group(1).strip())
                if _vinculos_equivalentes(vinculo_atual, vinculo):
                    detalhes["ignorados_ja_explicitos"].append(nome)
                    detalhes["confirmados_iguais"].append(f"{nome} ({vinculo_atual})")
                    injetados_na_secao.add(chave)
                    continue
                pos_ini = m_valido.end(1) + desloc_enfase + m_par.start()
                pos_fim = m_valido.end(1) + desloc_enfase + m_par.end()
                atual = f"{atual[:pos_ini]} ({vinculo}){atual[pos_fim:]}"
                injetados_na_secao.add(chave)
                detalhes["corrigidos"].append(f"{nome}: ({vinculo_atual}) -> ({vinculo})")
                if _RE_MARCADOR_CAUSAL.search(atual):
                    detalhes["alertas_causalidade"].append({
                        "nome": nome,
                        "de": vinculo_atual,
                        "para": vinculo,
                        "trecho": atual.strip()[:180],
                    })
                    logger.warning(
                        f"[yellow]⚠ [vinculo_corrigido_revisar_causalidade] Grounding alterou {escape(nome)} "
                        f"({escape(vinculo_atual)}) -> ({escape(vinculo)}) em frase com nexo causal: "
                        f"{escape(atual.strip()[:140])}[/yellow]"
                    )
                else:
                    logger.warning(
                        f"[yellow]⚠ Grounding corrigiu vínculo incorreto: {escape(nome)} "
                        f"({escape(vinculo_atual)}) -> ({escape(vinculo)}) — revise possível consequência narrativa "
                        f"ligada ao clube anterior.[/yellow]"
                    )
                continue

            # Evita repetir "(Vinculo)" se já houver menção explícita igual na linha
            if re.search(rf"{re.escape(nome)}(?:\*\*|\*)?\s*\(\s*{re.escape(vinculo)}\s*\)", atual, re.I):
                detalhes["ignorados_ja_explicitos"].append(nome)
                detalhes["confirmados_iguais"].append(f"{nome} ({vinculo})")
                injetados_na_secao.add(chave)
                continue
            atual = f"{atual[:m_valido.end(1)]} ({vinculo}){atual[m_valido.end(1):]}"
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
):
    """Etapa seletiva e fail-open de verificação e auditoria zero-trust de vínculos por perfil de programa."""
    perfil_efetivo = perfil or obter_perfil_grounding(programa)
    info = {
        "acionado": False,
        "motivo_skip": "",
        "perfil": perfil_efetivo,
        "provedor_usado": "",
        "entidades_consultadas": [],
        "injetados": [],
        "corrigidos": [],
        "confirmados_iguais": [],
        "ignorados_confianca": [],
        "ignorados_ja_explicitos": [],
        "alertas_causalidade": [],
        "ancora_topo_inserida": False,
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

        if consultor is not None:
            confirmadas = consultor(candidatos, data_edicao=data_referencia, idioma=idioma, timeout=timeout)
            info["provedor_usado"] = "consultor_custom"
        else:
            confirmadas, provedor_usado = consultar_vinculos_gemini_search(
                candidatos,
                data_edicao=data_referencia,
                timeout=timeout,
                retornar_meta=True,
                perfil=perfil_efetivo,
                idioma=idioma,
                rss_fetcher=rss_fetcher,
            )
            info["provedor_usado"] = provedor_usado or "nenhum"

        novo_md, detalhes = aplicar_vinculos_entidades(markdown, confirmadas or [])
        info["injetados"] = detalhes["injetados"]
        info["corrigidos"] = detalhes["corrigidos"]
        info["confirmados_iguais"] = detalhes["confirmados_iguais"]
        info["ignorados_confianca"] = detalhes["ignorados_confianca"]
        info["ignorados_ja_explicitos"] = detalhes["ignorados_ja_explicitos"]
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
        if ancoras_pares:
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
        return novo_md, info
    except Exception as exc:
        logger.warning(
            f"[yellow]⚠ Grounding de entidades falhou (fail-open, .md preservado): {escape(str(exc))}[/yellow]"
        )
        info["motivo_skip"] = f"erro_fail_open: {exc}"
        return markdown, info
