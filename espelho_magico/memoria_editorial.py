"""Memória editorial de longo prazo com SQLite + FTS5 (v4.1, 100% offline).

Indexa cada seção ``##`` dos arquivos Markdown gerados em ``memoria_editorial.db``
(ignorado pelo Git) e injeta callbacks factuais de alta relevância antes da
gravação de novos episódios, inclusive cruzando programas diferentes da rede
Central do Caos.
"""

from __future__ import annotations

from contextlib import contextmanager
import datetime
from difflib import SequenceMatcher
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any
import unicodedata
import urllib.parse

from . import config
from .drive_client import baixar_conteudo_drive_em_memoria, listar_markdowns_drive
from .log import escape, log_detalhe
from .validacao import dividir_secoes, juntar_secoes

logger = logging.getLogger("EspelhoMagico")

LIMITE_RESUMO_CHARS = 280
MAX_ENTIDADES_SECAO = 16
SCORE_MINIMO_CALLBACK = 4.5
SCORE_MINIMO_SEM_TITULO_COMUM = 6.0

_PALAVRAS_FINAIS_INCOMPLETAS = {
    "a", "as", "o", "os", "um", "uma", "uns", "umas",
    "de", "da", "do", "das", "dos", "pela", "pelo", "pelas", "pelos",
    "para", "pra", "com", "sem", "em", "no", "na", "nos", "nas",
    "ao", "aos", "à", "às", "e", "ou", "mas", "por", "que", "quem",
    "entre", "sobre", "contra", "após", "apos", "antes", "durante", "desde",
    "até", "ate", "como", "se", "quando", "onde", "cujo", "cuja", "cujos", "cujas",
    "seu", "sua", "seus", "suas", "este", "esta", "estes", "estas",
    "esse", "essa", "esses", "essas", "aquele", "aquela", "aqueles", "aquelas",
    "num", "numa", "nuns", "numas", "dum", "duma", "duns", "dumas",
    "receber", "fazer", "ter", "ser", "estar", "ir", "dar", "ver", "trazer",
    "levar", "manter", "tornar", "chegar", "deixar", "passar", "seguir",
    "of", "the", "an", "in", "on", "at", "to", "for", "by", "with", "from",
    "and", "or", "that", "which", "into", "about", "as",
}

_RE_INFINITIVO_PREPOSICIONADO_FINAL = re.compile(
    r"\b(?:a|à|para|de|em|por)\s+[A-Za-zÀ-ÿ]+(?:ar|er|ir)\s*$",
    re.I,
)

_RE_DESC_IMAGEM_MEMORIA = re.compile(
    r"\[(?:descri[çc][ãa]o\s+da\s+imagem|image\s+description|imagem|foto|ilustra[çc][ãa]o|legenda)\s*:[^\]]*(?:\]|$)",
    re.I,
)

_MESES_MAP = {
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

_RE_SECAO_ESTRUTURAL = re.compile(
    r"^(?:"
    r"resultados?\s+recentes|agenda(?:\s+do\s+dia)?|giro\s+(?:de\s+not[íi]cias|r[áa]pido|esportivo|pelo\s+mundo)|"
    r"tiros\s+r[áa]pidos|notas\s+(?:curtas|r[áa]pidas)|rapidinhas?|"
    r"tour\s+de\s+manchetes|quick\s+(?:picks?|takes?)|headlines|markets|fechamento\s+de\s+mercado|"
    r"cota[çc][õo]es|agenda\s+econ[ôo]mica|hoje\s+eu\s+aprendi|today\s+i\s+learned|"
    r"aspas?\s+do\s+dia|quote\s+of\s+the\s+day|enquete\s+do\s+dia|daily\s+poll|"
    r"voz\s+dos\s+ouvintes|listener\s+feedback|ia\s+por\s+a[íi]"
    r")\b",
    re.I,
)

_RE_BLOCKQUOTE_META = re.compile(
    r"^>[ \t]*\*\*(?:Mem[óo]ria Central do Caos|V[íi]nculos confirmados)[^*]*\*\*[^\n]*$",
    re.I | re.M,
)

_STOPWORDS_ENTIDADE = {
    "a", "o", "as", "os", "um", "uma", "uns", "umas", "de", "da", "do", "das", "dos",
    "em", "no", "na", "nos", "nas", "por", "para", "pelo", "pela", "pelos", "pelas",
    "com", "sem", "sob", "sobre", "entre", "apos", "antes", "durante", "desde", "contra",
    "e", "ou", "mas", "porem", "contudo", "todavia", "entao", "como", "que", "quem",
    "onde", "quando", "porque", "se", "ja", "ainda", "tambem", "mais", "menos", "muito",
    "muita", "muitos", "muitas", "todo", "toda", "todos", "todas", "este", "esta",
    "estes", "estas", "esse", "essa", "esses", "essas", "aquele", "aquela", "isso",
    "isto", "aquilo", "seu", "sua", "seus", "suas", "nosso", "nossa", "novo", "nova",
    "novos", "novas", "grande", "grandes", "primeiro", "primeira", "segundo", "terceiro",
    "segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo", "monday",
    "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "the", "and",
    "for", "from", "with", "into", "onto", "that", "this", "these", "those", "after",
    "before", "during", "against", "about", "under", "over", "its", "their", "his",
    "her", "will", "would", "could", "should", "may", "might", "has", "have", "had",
    "was", "were", "are", "been", "being", "not", "but", "yet", "new", "first",
    "january", "february", "march", "april", "june", "july", "august", "september",
    "october", "november", "december", "janeiro", "fevereiro", "marco", "abril",
    "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
}

_TERMOS_GENERICOS_MEMORIA = {
    "governo", "mercado", "mercados", "jogo", "jogos", "game", "games", "ia", "ai",
    "brasil", "brazil", "mundo", "world", "pais", "paises", "estado", "estados",
    "economia", "economy", "empresa", "empresas", "companhia", "companhias",
    "startup", "startups", "tecnologia", "technology", "tech", "filme", "filmes",
    "serie", "series", "cinema", "streaming", "futebol", "time", "times", "clube",
    "clubes", "equipe", "equipes", "jogador", "jogadores", "atleta", "atletas",
    "tecnico", "treinador", "presidente", "ministro", "secretario", "governador",
    "congresso", "senado", "camara", "justica", "tribunal", "banco", "bancos",
    "juros", "taxa", "taxas", "inflacao", "dolar", "euro", "real", "reais",
    "bilhao", "bilhoes", "milhao", "milhoes", "credito", "consumidor", "acao",
    "acoes", "investimento", "investimentos", "receita", "lucro", "prejuizo",
    "venda", "vendas", "compra", "acordo", "projeto", "plano", "sistema", "rede",
    "redes", "plataforma", "plataformas", "dados", "pesquisa", "estudo", "relatorio",
    "analise", "crise", "corte", "cortes", "alta", "queda", "alta", "alta", "lei",
    "imposto", "impostos", "tarifa", "tarifas", "eleicao", "eleicoes", "politica",
    "saude", "energia", "educacao", "ciencia", "seguranca", "ataque", "vazamento",
    "usuario", "usuarios", "cliente", "clientes", "modelo", "modelos", "versao",
    "atualizacao", "lancamento", "temporada", "episodio", "edicao", "capitulo",
    "noticia", "noticias", "reportagem", "fonte", "fontes", "hoje", "ontem",
    "amanha", "semana", "semanas", "mes", "meses", "ano", "anos", "dia", "dias",
    "grupo", "setor", "industria", "mercado financeiro", "banco central", "casa branca",
    "estados unidos", "uniao europeia", "inteligencia artificial", "central do caos",
    "boletim", "fechamento", "controle", "pipoca", "hackeando", "alucinacao",
    "diagnostico", "dispatch", "out of order", "eua", "usa", "ue", "onu", "tv",
    "pc", "us", "br", "pt", "en", "r$", "us$",
    "playstation", "ps5", "ps4", "xbox", "nintendo", "switch", "steam", "console", "consoles",
    "remake", "remaster", "rpg", "trailer", "gameplay", "estreia", "estudio", "estudios",
    "desenvolvedora", "awards", "tga", "goty", "final", "parte", "pauta", "historia",
    "historica", "movimentacao", "anuncio", "evento", "premiacao", "vencedor", "vencedores",
    "lista", "publico", "global", "internacional", "nacional", "federal", "estadual",
    "municipal", "contrato", "contratos", "bilhoes", "milhoes", "rebirth", "novidades",
    "japao", "japan", "china", "cultura", "literatura", "anime", "animes", "animacao",
    "animacoes", "manga", "mangas", "ranking", "audiencia", "estreias", "producao",
    "producoes", "conteudo", "japones", "japonesa", "bilheteria", "ator", "atriz",
    "diretor", "roteiro", "novembro", "dezembro", "outubro", "carreira", "reflexoes",
    "arrependimentos", "sucesso", "sucessos", "decada", "cidade",
}

_RE_TITULO_H1 = re.compile(r"^#\s+(.+?)\s*$", re.M)
_RE_PROG_ED = re.compile(r"^(.*?)\s+#(\d+)\b")
_RE_DATA_PT = re.compile(
    r"\b(\d{1,2})\s+de\s+([a-zA-ZçÇãÃéÉêÊóÓôÔúÚ]+)\s+de\s+(\d{4})\b",
    re.I,
)
_RE_DATA_EN = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s*(\d{4})\b",
    re.I,
)
_RE_DATA_BARRA = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_RE_DATA_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")

_RE_FRASE_PROPRIA = re.compile(
    r"\b[A-ZÀ-Ý][A-Za-zÀ-ÿ0-9.-]*(?:[ \t]+(?:de|da|do|dos|das|of|the|and|&|for|e)[ \t]+|[ \t]+)[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9.-]*(?:(?:[ \t]+(?:de|da|do|dos|das|of|the|and|&|for|e)[ \t]+|[ \t]+)[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9.-]*){0,2}\b"
)
_RE_IDENTIFICADOR = re.compile(
    r"\b(?:[A-Z]{2,}[A-Za-z0-9.-]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)\b"
)
_RE_PALAVRA_CAPITALIZADA = re.compile(r"\b[A-ZÀ-Ý][a-zà-ÿ0-9]{2,}\b")


def _normalizar_ascii(texto: str) -> str:
    bruto = unicodedata.normalize("NFD", str(texto or ""))
    sem_acentos = "".join(ch for ch in bruto if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", sem_acentos).strip().lower()


def _caminho_efetivo(caminho_db: Path | str | None = None) -> Path:
    return Path(caminho_db) if caminho_db is not None else Path(config.MEMORIA_EDITORIAL_PATH)


@contextmanager
def _abrir_conexao(caminho_db: Path | str | None = None):
    alvo = _caminho_efetivo(caminho_db)
    alvo.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(alvo), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error:
            pass
        inicializar_banco_memoria(conn)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def inicializar_banco_memoria(conn: sqlite3.Connection) -> None:
    """Cria tabelas, índices e FTS5 idempotentes para a memória editorial."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS secoes_memoria (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chave_unica TEXT NOT NULL UNIQUE,
            programa TEXT NOT NULL,
            edicao INTEGER,
            data_iso TEXT NOT NULL,
            titulo_secao TEXT NOT NULL,
            entidades_chave TEXT NOT NULL,
            resumo_1_linha TEXT NOT NULL,
            arquivo_origem TEXT NOT NULL DEFAULT '',
            indexado_em TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_secoes_memoria_data ON secoes_memoria (data_iso);
        CREATE INDEX IF NOT EXISTS idx_secoes_memoria_prog ON secoes_memoria (programa);

        CREATE VIRTUAL TABLE IF NOT EXISTS secoes_memoria_fts USING fts5(
            programa,
            titulo_secao,
            entidades_chave,
            resumo_1_linha,
            content='secoes_memoria',
            content_rowid='id',
            tokenize='unicode61 remove_diacritics 2'
        );

        CREATE TRIGGER IF NOT EXISTS secoes_memoria_ai AFTER INSERT ON secoes_memoria BEGIN
            INSERT INTO secoes_memoria_fts(rowid, programa, titulo_secao, entidades_chave, resumo_1_linha)
            VALUES (new.id, new.programa, new.titulo_secao, new.entidades_chave, new.resumo_1_linha);
        END;

        CREATE TRIGGER IF NOT EXISTS secoes_memoria_ad AFTER DELETE ON secoes_memoria BEGIN
            INSERT INTO secoes_memoria_fts(secoes_memoria_fts, rowid, programa, titulo_secao, entidades_chave, resumo_1_linha)
            VALUES ('delete', old.id, old.programa, old.titulo_secao, old.entidades_chave, old.resumo_1_linha);
        END;

        CREATE TRIGGER IF NOT EXISTS secoes_memoria_au AFTER UPDATE ON secoes_memoria BEGIN
            INSERT INTO secoes_memoria_fts(secoes_memoria_fts, rowid, programa, titulo_secao, entidades_chave, resumo_1_linha)
            VALUES ('delete', old.id, old.programa, old.titulo_secao, old.entidades_chave, old.resumo_1_linha);
            INSERT INTO secoes_memoria_fts(rowid, programa, titulo_secao, entidades_chave, resumo_1_linha)
            VALUES (new.id, new.programa, new.titulo_secao, new.entidades_chave, new.resumo_1_linha);
        END;

        CREATE TABLE IF NOT EXISTS noticias_processadas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fonte_chave TEXT NOT NULL,
            item_hash TEXT NOT NULL,
            chave TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            titulo TEXT NOT NULL DEFAULT '',
            data_hora TEXT NOT NULL DEFAULT '',
            processado_em TEXT NOT NULL,
            UNIQUE (fonte_chave, item_hash)
        );
        CREATE INDEX IF NOT EXISTS idx_noticias_proc_fonte ON noticias_processadas (fonte_chave);
        CREATE INDEX IF NOT EXISTS idx_noticias_proc_url ON noticias_processadas (fonte_chave, url);
        CREATE INDEX IF NOT EXISTS idx_noticias_proc_ts ON noticias_processadas (processado_em);

        CREATE TABLE IF NOT EXISTS noticias_fontes_meta (
            fonte_chave TEXT PRIMARY KEY,
            inicializado INTEGER NOT NULL DEFAULT 0,
            atualizado_em TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS estado_migracoes (
            chave TEXT PRIMARY KEY,
            valor TEXT NOT NULL,
            atualizado_em TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rss_http_cache (
            url TEXT PRIMARY KEY,
            etag TEXT NOT NULL DEFAULT '',
            last_modified TEXT NOT NULL DEFAULT '',
            atualizado_em TEXT NOT NULL
        );
        """
    )


def extrair_data_iso(texto: str, fallback: datetime.date | str | None = None) -> str | None:
    """Extrai data ``YYYY-MM-DD`` de cabeçalho/texto PT, EN, DD/MM/AAAA ou ISO."""
    alvo = str(texto or "")
    m_pt = _RE_DATA_PT.search(alvo)
    if m_pt:
        dia, mes_nome, ano = int(m_pt.group(1)), m_pt.group(2).lower(), int(m_pt.group(3))
        mes = _MESES_MAP.get(mes_nome) or _MESES_MAP.get(_normalizar_ascii(mes_nome))
        if mes:
            try:
                return datetime.date(ano, mes, dia).isoformat()
            except ValueError:
                pass
    m_en = _RE_DATA_EN.search(alvo)
    if m_en:
        mes_nome, dia, ano = m_en.group(1).lower(), int(m_en.group(2)), int(m_en.group(3))
        mes = _MESES_MAP.get(mes_nome)
        if mes:
            try:
                return datetime.date(ano, mes, dia).isoformat()
            except ValueError:
                pass
    m_bar = _RE_DATA_BARRA.search(alvo)
    if m_bar:
        dia, mes, ano = int(m_bar.group(1)), int(m_bar.group(2)), int(m_bar.group(3))
        try:
            return datetime.date(ano, mes, dia).isoformat()
        except ValueError:
            pass
    m_iso = _RE_DATA_ISO.search(alvo)
    if m_iso:
        try:
            return datetime.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).isoformat()
        except ValueError:
            pass

    if isinstance(fallback, datetime.date):
        return fallback.isoformat()
    if isinstance(fallback, str) and fallback.strip():
        return extrair_data_iso(fallback, fallback=None)
    return None


def _extrair_metadados_md(
    md: str,
    nome_arquivo: str = "",
    programa: str = "",
    edicao: int | None = None,
    data_iso: str | None = None,
    data_fallback: datetime.date | str | None = None,
) -> tuple[str, int | None, str]:
    m_h1 = _RE_TITULO_H1.search(md or "")
    h1 = m_h1.group(1).strip() if m_h1 else ""
    stem = Path(nome_arquivo).stem.strip() if nome_arquivo else ""

    prog_out = (programa or "").strip()
    ed_out = edicao
    for fonte in (h1, stem):
        if not fonte:
            continue
        m_pe = _RE_PROG_ED.match(fonte)
        if m_pe:
            if not prog_out:
                prog_out = m_pe.group(1).strip()
            if ed_out is None:
                ed_out = int(m_pe.group(2))
            break

    data_out = data_iso or extrair_data_iso(h1) or extrair_data_iso((md or "")[:400]) or extrair_data_iso(stem, fallback=data_fallback)
    if not data_out:
        data_out = datetime.date.today().isoformat()
    return prog_out or "Programa Desconhecido", ed_out, data_out


def _limpar_marcadores_imagem_memoria(texto: str) -> str:
    """Remove tags `[Descrição da Imagem: ...]`, `[Image Description: ...]` etc. (inclusive truncadas)."""
    limpo = _RE_DESC_IMAGEM_MEMORIA.sub(" ", str(texto or ""))
    return re.sub(r"\s+", " ", limpo).strip()


def _limpar_markdown_inline(texto: str) -> str:
    s = _limpar_marcadores_imagem_memoria(texto)
    s = s.replace("\\$", "$")
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"[*_`]+", "", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _obter_palavras_finais_incompletas() -> set[str]:
    extras = {
        _normalizar_ascii(x)
        for x in (getattr(config, "MEMORIA_PALAVRAS_FINAIS_INVALIDAS_EXTRAS", None) or ())
        if _normalizar_ascii(x)
    }
    base = {_normalizar_ascii(x) for x in _PALAVRAS_FINAIS_INCOMPLETAS if _normalizar_ascii(x)}
    return base | extras


def _equilibrar_pares_finais(texto: str) -> str:
    s = str(texto or "").strip()
    if s.count("(") > s.count(")"):
        ult = s.rfind("(")
        if ult >= 15:
            s = s[:ult].strip()
    for abre, fecha in (('"', '"'), ("“", "”")):
        if abre == fecha:
            if s.count(abre) % 2 == 1:
                ult = s.rfind(abre)
                if ult >= 15:
                    s = s[:ult].strip()
        elif s.count(abre) > s.count(fecha):
            ult = s.rfind(abre)
            if ult >= 15:
                s = s[:ult].strip()
    return s


def _limpar_cauda_truncada(texto: str) -> str:
    """Remove preposições, artigos, conjunções ou verbos soltos no fim de um corte de frase."""
    s = str(texto or "").strip()
    if not s:
        return ""
    proibidas = _obter_palavras_finais_incompletas()
    for _ in range(8):
        s = re.sub(r"[\s,;:\-–—(\[\{\'\"“]+$", "", s).strip()
        s = _equilibrar_pares_finais(s)
        s = re.sub(r"[\s,;:\-–—]+$", "", s).strip()
        if not s:
            break
        partes = s.rsplit(" ", 1)
        if len(partes) < 2:
            break
        prefixo, ultima = partes[0], partes[1]
        if len(prefixo) < 20:
            break
        ultima_norm = _normalizar_ascii(re.sub(r"^[\"'(\[]+|[\"',;:?!.\])]+$", "", ultima))
        if (
            not ultima_norm
            or ultima_norm in proibidas
            or (len(ultima_norm) == 1 and ultima_norm.isalpha())
            or bool(_RE_INFINITIVO_PREPOSICIONADO_FINAL.search(s))
        ):
            s = prefixo.strip()
            continue
        break
    return re.sub(r"[\s,;:\-–—]+$", "", s).strip()


def _resumo_esta_truncado(texto: str) -> bool:
    s = str(texto or "").strip()
    if not s:
        return False
    if s.endswith("...") or s.endswith("…"):
        return True
    sem_ponto = s.rstrip(". ").strip()
    if not sem_ponto:
        return False
    if _RE_INFINITIVO_PREPOSICIONADO_FINAL.search(sem_ponto):
        return True
    ultima = sem_ponto.rsplit(" ", 1)[-1]
    ultima_norm = _normalizar_ascii(re.sub(r"^[\"'(\[]+|[\"',;:?!.\])]+$", "", ultima))
    return ultima_norm in _obter_palavras_finais_incompletas()


def extrair_resumo_1_linha(corpo: str, limite: int | None = None) -> str:
    """Extrai a 1ª frase factual completa (ou corte limpo terminado em `...`) sem cortar no meio de preposição."""
    limite_ef = (
        max(60, int(getattr(config, "MEMORIA_LIMITE_RESUMO_CHARS", LIMITE_RESUMO_CHARS)))
        if limite is None
        else max(40, int(limite))
    )
    sem_meta = _RE_BLOCKQUOTE_META.sub("", corpo or "")
    sem_meta = _RE_DESC_IMAGEM_MEMORIA.sub("", sem_meta)
    linhas_limpas: list[str] = []
    rx_fim_frase = re.compile(
        r"(?<!\bDr)(?<!\bSr)(?<!\bSra)(?<!\bvs)(?<!\d)[.!?](?=\s+[A-ZÀ-Ý0-9\"“(]|$)"
    )
    for ln in sem_meta.splitlines():
        s = ln.strip()
        if not s or s == "---" or s.startswith("#") or s.startswith(">"):
            continue
        if s.startswith("- ") or s.startswith("* "):
            s = s[2:].strip()
        s = _limpar_markdown_inline(s)
        if len(s) >= 20:
            linhas_limpas.append(s)
            acumulado = " ".join(linhas_limpas)
            if rx_fim_frase.search(acumulado) or len(acumulado) >= limite_ef + 160:
                break

    bloco = " ".join(linhas_limpas).strip()
    if not bloco:
        return ""

    # Separa na primeira pontuação terminal real, evitando quebrar decimais (US$ 1.5) ou siglas (Dr.)
    m_fim = rx_fim_frase.search(bloco)
    frase = bloco[: m_fim.start()].strip() if m_fim else bloco
    if len(frase) <= limite_ef:
        if _resumo_esta_truncado(frase):
            limpo = _limpar_cauda_truncada(frase.rstrip(".… "))
            return (limpo + "...") if limpo else frase.rstrip(".")
        return frase.rstrip(".")

    janela = frase[: max(24, limite_ef - 3)]
    corte = ""
    min_clausula = max(25, int(limite_ef * 0.55))
    for sep in (", ", "; ", " — ", " – "):
        pos = janela.rfind(sep)
        if pos >= min_clausula:
            cand = janela[:pos].strip()
            if cand.count("(") == cand.count(")"):
                corte = cand
                break
    if not corte:
        espaco = janela.rfind(" ")
        corte = janela[:espaco] if espaco > int(limite_ef * 0.45) else janela

    corte_limpo = _limpar_cauda_truncada(corte)
    if not corte_limpo:
        corte_limpo = corte.rstrip(" ,;:-.")
    return corte_limpo + "..."


def _termo_especifico_valido(termo: str) -> bool:
    norm = _normalizar_ascii(termo)
    if not norm or norm in _STOPWORDS_ENTIDADE or norm in _TERMOS_GENERICOS_MEMORIA:
        return False
    palavras = [p for p in re.split(r"[\s/:-]+", norm) if p]
    if not palavras:
        return False
    if len(palavras) == 1:
        p = palavras[0]
        if len(p) < 3 and not any(ch.isdigit() for ch in p):
            return False
        if p.isdigit():
            return False
        return p not in _STOPWORDS_ENTIDADE and p not in _TERMOS_GENERICOS_MEMORIA

    significativas = [
        p for p in palavras
        if p not in _STOPWORDS_ENTIDADE and p not in _TERMOS_GENERICOS_MEMORIA and (len(p) >= 2)
    ]
    return len(significativas) >= 1


def extrair_entidades_chave(titulo_secao: str, corpo: str) -> list[str]:
    """Extrai entidades e siglas específicas para busca FTS5 com bloqueio de termos genéricos."""
    texto_limpo = _RE_BLOCKQUOTE_META.sub(" ", f"{titulo_secao}\n\n{corpo or ''}")
    texto_limpo = _limpar_markdown_inline(texto_limpo)

    vistos_norm: set[str] = set()
    entidades: list[str] = []

    def _adicionar(bruto: str) -> None:
        cand = re.sub(r"^[.,;:\"'(\[]+|[.,;:\"'?\])]+$", "", (bruto or "").strip())
        # Remove conectores soltos no início/fim de frases multi-palavra
        cand = re.sub(r"^(?:De|Da|Do|Dos|Das|The|Of|And|In|On|No|Na|Em|Por)\s+", "", cand, flags=re.I)
        if not cand or not _termo_especifico_valido(cand):
            return
        norm = _normalizar_ascii(cand)
        if norm in vistos_norm:
            return
        vistos_norm.add(norm)
        entidades.append(cand)

    for m in _RE_FRASE_PROPRIA.finditer(texto_limpo):
        _adicionar(m.group(0))

    for m in _RE_IDENTIFICADOR.finditer(texto_limpo):
        _adicionar(m.group(0))

    # Palavras capitalizadas no título ou repetidas >= 2x no corpo (captura OpenAI, Anthropic, Nvidia, Petrobras etc.)
    for m in _RE_PALAVRA_CAPITALIZADA.finditer(_limpar_markdown_inline(titulo_secao)):
        _adicionar(m.group(0))

    cont_cap: dict[str, tuple[int, str]] = {}
    for m in _RE_PALAVRA_CAPITALIZADA.finditer(texto_limpo):
        pal = m.group(0)
        norm = _normalizar_ascii(pal)
        qtd, amostra = cont_cap.get(norm, (0, pal))
        cont_cap[norm] = (qtd + 1, amostra)
    for norm, (qtd, amostra) in sorted(cont_cap.items(), key=lambda x: -x[1][0]):
        if qtd >= 2:
            _adicionar(amostra)

    return entidades[:MAX_ENTIDADES_SECAO]


def _eh_secao_indexavel(titulo: str, corpo: str) -> bool:
    tit = (titulo or "").strip()
    if not tit or _RE_SECAO_ESTRUTURAL.match(tit):
        return False
    corpo_sem_meta = _RE_BLOCKQUOTE_META.sub("", corpo or "").strip()
    return len(corpo_sem_meta) >= 40


def extrair_secoes_para_memoria(
    md: str,
    nome_arquivo: str = "",
    programa: str = "",
    edicao: int | None = None,
    data_iso: str | None = None,
    data_fallback: datetime.date | str | None = None,
) -> list[dict[str, Any]]:
    """Extrai registros estruturados de cada seção ``##`` editorial de um Markdown."""
    prog, ed, dt_iso = _extrair_metadados_md(
        md,
        nome_arquivo=nome_arquivo,
        programa=programa,
        edicao=edicao,
        data_iso=data_iso,
        data_fallback=data_fallback,
    )
    _, secoes = dividir_secoes(md or "")
    registros: list[dict[str, Any]] = []
    for sec in secoes:
        titulo = (sec.get("titulo") or "").strip()
        corpo = "\n".join(sec.get("linhas", [])[1:]).strip()
        if not _eh_secao_indexavel(titulo, corpo):
            continue
        resumo = extrair_resumo_1_linha(corpo)
        if len(resumo) < 25:
            continue
        entidades = extrair_entidades_chave(titulo, corpo)
        if not entidades:
            continue
        chave_unica = f"{_normalizar_ascii(prog)}|{ed or 0}|{dt_iso}|{_normalizar_ascii(titulo)}"
        registros.append(
            {
                "chave_unica": chave_unica,
                "programa": prog,
                "edicao": ed,
                "data_iso": dt_iso,
                "titulo_secao": titulo,
                "entidades_chave": " | ".join(entidades),
                "resumo_1_linha": resumo,
                "arquivo_origem": str(nome_arquivo or ""),
            }
        )
    return registros


def indexar_markdown_memoria(
    md: str,
    nome_arquivo: str = "",
    programa: str = "",
    edicao: int | None = None,
    data_iso: str | None = None,
    data_fallback: datetime.date | str | None = None,
    caminho_db: Path | str | None = None,
) -> dict[str, int]:
    """Indexa de forma idempotente as seções ``##`` de um Markdown em ``memoria_editorial.db``."""
    registros = extrair_secoes_para_memoria(
        md,
        nome_arquivo=nome_arquivo,
        programa=programa,
        edicao=edicao,
        data_iso=data_iso,
        data_fallback=data_fallback,
    )
    agora_iso = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    novas = 0
    atualizadas = 0
    with _abrir_conexao(caminho_db) as conn:
        for r in registros:
            existe = conn.execute(
                "SELECT 1 FROM secoes_memoria WHERE chave_unica = ?",
                (r["chave_unica"],),
            ).fetchone()
            conn.execute(
                """
                INSERT INTO secoes_memoria (
                    chave_unica, programa, edicao, data_iso, titulo_secao,
                    entidades_chave, resumo_1_linha, arquivo_origem, indexado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chave_unica) DO UPDATE SET
                    entidades_chave = excluded.entidades_chave,
                    resumo_1_linha = excluded.resumo_1_linha,
                    arquivo_origem = excluded.arquivo_origem,
                    indexado_em = excluded.indexado_em
                """,
                (
                    r["chave_unica"],
                    r["programa"],
                    r["edicao"],
                    r["data_iso"],
                    r["titulo_secao"],
                    r["entidades_chave"],
                    r["resumo_1_linha"],
                    r["arquivo_origem"],
                    agora_iso,
                ),
            )
            if existe:
                atualizadas += 1
            else:
                novas += 1
        total_banco = conn.execute("SELECT COUNT(*) FROM secoes_memoria").fetchone()[0]
    return {
        "secoes_processadas": len(registros),
        "novas": novas,
        "atualizadas": atualizadas,
        "total_banco": int(total_banco),
    }


def indexar_diretorios_memoria(
    pastas: list[Path | str] | None = None,
    caminho_db: Path | str | None = None,
) -> dict[str, int]:
    """Varre arquivos ``.md`` de edições existentes nas pastas alvo e popula a memória de forma idempotente."""
    alvos = [Path(p) for p in pastas] if pastas else [Path(config.RESULTADOS_DIR)]
    arquivos: list[Path] = []
    vistos_arq: set[Path] = set()
    for pasta in alvos:
        if pasta.is_file() and pasta.suffix.lower() == ".md":
            res_p = pasta.resolve()
            if res_p not in vistos_arq:
                vistos_arq.add(res_p)
                arquivos.append(pasta)
            continue
        if not pasta.exists():
            continue
        for arq in sorted(pasta.rglob("*.md")):
            if any(part.startswith("_dry_run") or part.startswith(".") for part in arq.parts):
                continue
            res_p = arq.resolve()
            if res_p not in vistos_arq:
                vistos_arq.add(res_p)
                arquivos.append(arq)

    arquivos_lidos = 0
    secoes_proc = 0
    novas = 0
    atualizadas = 0
    total_banco = 0

    for arq in arquivos:
        try:
            md = arq.read_text(encoding="utf-8")
        except Exception:
            continue
        # Ignora arquivos .md auxiliares/documentais sem #<Edição> nem no nome nem no H1
        m_h1 = _RE_TITULO_H1.search(md)
        h1 = m_h1.group(1) if m_h1 else ""
        if not (_RE_PROG_ED.match(arq.stem) or _RE_PROG_ED.match(h1)):
            continue
        try:
            dt_fallback = datetime.date.fromtimestamp(arq.stat().st_mtime)
        except Exception:
            dt_fallback = None
        stat = indexar_markdown_memoria(
            md,
            nome_arquivo=arq.name,
            data_fallback=dt_fallback,
            caminho_db=caminho_db,
        )
        arquivos_lidos += 1
        secoes_proc += stat["secoes_processadas"]
        novas += stat["novas"]
        atualizadas += stat["atualizadas"]
        total_banco = stat["total_banco"]

    if arquivos_lidos == 0:
        with _abrir_conexao(caminho_db) as conn:
            total_banco = int(conn.execute("SELECT COUNT(*) FROM secoes_memoria").fetchone()[0])

    return {
        "arquivos_lidos": arquivos_lidos,
        "secoes_processadas": secoes_proc,
        "novas": novas,
        "atualizadas": atualizadas,
        "total_banco": total_banco,
    }


_MARCAS_TERMOS_AMPLOS_PADRAO = {
    "microsoft", "windows", "google", "apple", "meta", "netflix", "amazon",
    "sony", "nintendo", "extensao", "extensoes", "chrome", "universo dc",
    "universo", "dc", "dcu", "marvel", "mcu", "ia", "ai", "jogo", "jogos",
    "game", "games", "serie", "series", "filme", "filmes", "android", "ios",
    "macos", "linux", "playstation", "xbox", "youtube", "instagram", "whatsapp",
    "disney", "warner", "hbo", "navegador", "browser", "sistema", "aplicativo",
    "app", "software", "hardware", "plataforma", "estudio", "franquia",
    "cinema", "streaming", "atualizacao", "bug", "falha", "vazamento",
    "recurso", "funcao", "empresa", "companhia", "anime", "animes",
    "animacao", "animacoes", "manga", "mangas", "japao", "japan", "china",
    "cultura", "literatura", "ranking", "audiencia", "bilheteria",
}


def _obter_marcas_termos_amplos() -> set[str]:
    extras = {
        _normalizar_ascii(x)
        for x in (getattr(config, "MEMORIA_MARCAS_TERMOS_AMPLOS_EXTRAS", None) or ())
        if _normalizar_ascii(x)
    }
    return _MARCAS_TERMOS_AMPLOS_PADRAO | extras


def _eh_marca_ou_termo_amplo(termo: str) -> bool:
    """Retorna True se o termo for apenas marca ampla, SO ou categoria genérica (insuficiente sozinho)."""
    norm = _normalizar_ascii(termo)
    if not norm:
        return True
    amplos = _obter_marcas_termos_amplos()
    if norm in amplos or norm in _TERMOS_GENERICOS_MEMORIA or norm in _STOPWORDS_ENTIDADE:
        return True
    palavras = [p for p in re.split(r"[\s/:-]+", norm) if p]
    if not palavras:
        return True
    nao_numericas = [p for p in palavras if not p.isdigit()]
    if not nao_numericas:
        return True
    neutros = amplos | _TERMOS_GENERICOS_MEMORIA | _STOPWORDS_ENTIDADE
    return all(p in neutros for p in nao_numericas)


def _tokens_especificos(entidades: list[str]) -> set[str]:
    tokens: set[str] = set()
    for ent in entidades:
        norm = _normalizar_ascii(ent)
        if not norm:
            continue
        if _termo_especifico_valido(ent):
            tokens.add(norm)
        for pedaco in re.split(r"[\s/:-]+", norm):
            if _termo_especifico_valido(pedaco):
                tokens.add(pedaco)
    return tokens


def _pontuar_correspondencia(
    entidades_consulta: list[str],
    candidato: sqlite3.Row,
    titulo_consulta: str = "",
    programa_atual: str = "",
) -> float:
    titulo_cand_norm = _normalizar_ascii(candidato["titulo_secao"])
    ent_cand_lista = [e.strip() for e in str(candidato["entidades_chave"] or "").split("|") if e.strip()]
    ent_cand_norm = {_normalizar_ascii(e) for e in ent_cand_lista}
    resumo_cand_norm = _normalizar_ascii(candidato["resumo_1_linha"])
    alvo_principal = f"{titulo_cand_norm} {' '.join(ent_cand_norm)}"

    tokens_cand_principais = _tokens_especificos(ent_cand_lista + [candidato["titulo_secao"]])
    tokens_tit_cand = {t for t in _tokens_especificos([candidato["titulo_secao"]]) if not _eh_marca_ou_termo_amplo(t)}
    tokens_tit_cons = {t for t in _tokens_especificos([titulo_consulta]) if not _eh_marca_ou_termo_amplo(t)} if titulo_consulta else set()
    tem_token_comum_titulo = bool(tokens_tit_cand & tokens_tit_cons) if titulo_consulta else True

    prog_atual_norm = _normalizar_ascii(programa_atual)
    prog_cand_norm = _normalizar_ascii(candidato["programa"] or "")
    eh_cross = bool(prog_atual_norm and prog_cand_norm and prog_atual_norm != prog_cand_norm)

    # Entidades/tokens específicos da manchete atual para exigir relevância real em cross-programa
    ents_manchete_atual = (
        extrair_entidades_chave(titulo_consulta, "") if titulo_consulta else []
    )
    tokens_manchete_atual = {
        t
        for t in (_tokens_especificos(ents_manchete_atual) | tokens_tit_cons)
        if _termo_especifico_valido(t) and not _eh_marca_ou_termo_amplo(t)
    }
    tokens_cand_especificos = {
        t
        for t in (tokens_cand_principais | tokens_tit_cand)
        if _termo_especifico_valido(t) and not _eh_marca_ou_termo_amplo(t)
    }
    # Frases específicas da manchete atual (ex.: "GTA VI", "OpenAI", "Path of Exile 2", "Godzilla Minus Zero")
    frases_manchete_atual = {
        _normalizar_ascii(e)
        for e in ents_manchete_atual
        if _termo_especifico_valido(e) and not _eh_marca_ou_termo_amplo(e)
    }

    score = 0.0
    vistos_match: set[str] = set()
    matches_especificos: set[str] = set()
    matches_manchete_atual: set[str] = set()
    tit_cons_norm = _normalizar_ascii(titulo_consulta)

    for ent in entidades_consulta:
        norm = _normalizar_ascii(ent)
        if not norm or norm in vistos_match or not _termo_especifico_valido(ent):
            continue
        eh_amplo = _eh_marca_ou_termo_amplo(ent)
        palavras = [p for p in re.split(r"[\s/:-]+", norm) if p]
        eh_frase = len(palavras) >= 2
        na_manchete_atual = bool(
            titulo_consulta
            and (
                norm in frases_manchete_atual
                or norm in tokens_manchete_atual
                or re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", tit_cons_norm)
            )
        )
        if eh_frase:
            no_tit_cand = bool(re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", titulo_cand_norm))
            if na_manchete_atual and no_tit_cand:
                score += 1.0 if eh_amplo else 7.5
                vistos_match.add(norm)
                if not eh_amplo:
                    matches_especificos.add(norm)
                    matches_manchete_atual.add(norm)
                continue
            if re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", alvo_principal):
                score += 1.0 if eh_amplo else 5.5
                vistos_match.add(norm)
                if not eh_amplo:
                    matches_especificos.add(norm)
                    if na_manchete_atual:
                        matches_manchete_atual.add(norm)
                continue
            if re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", resumo_cand_norm):
                score += 0.5 if eh_amplo else 3.5
                vistos_match.add(norm)
                if not eh_amplo:
                    matches_especificos.add(norm)
                    if na_manchete_atual:
                        matches_manchete_atual.add(norm)
                continue
        else:
            no_tit_ambos = bool(
                titulo_consulta
                and (norm in tokens_tit_cons or re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", tit_cons_norm))
                and (norm in tokens_tit_cand or re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", titulo_cand_norm))
            )
            if no_tit_ambos:
                score += 1.0 if eh_amplo else 6.0
                vistos_match.add(norm)
                if not eh_amplo:
                    matches_especificos.add(norm)
                    matches_manchete_atual.add(norm)
                continue
            if norm in ent_cand_norm or norm in tokens_cand_principais or re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", titulo_cand_norm):
                score += 1.0 if eh_amplo else 2.5
                vistos_match.add(norm)
                if not eh_amplo:
                    matches_especificos.add(norm)
                    if na_manchete_atual:
                        matches_manchete_atual.add(norm)
                continue
            if re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", resumo_cand_norm):
                score += 0.5 if eh_amplo else 1.2
                vistos_match.add(norm)
                if not eh_amplo:
                    matches_especificos.add(norm)
                    if na_manchete_atual:
                        matches_manchete_atual.add(norm)

    if not matches_especificos:
        return 0.0

    exigir_manchete_cross = bool(getattr(config, "MEMORIA_EXIGIR_ENTIDADE_MANCHETE_CROSS", True))
    if eh_cross and titulo_consulta and exigir_manchete_cross:
        sobreposicao_manchete = bool(
            (tokens_manchete_atual & tokens_cand_especificos)
            or matches_manchete_atual
        )
        if not sobreposicao_manchete:
            return 0.0

    score_min_mesmo = float(getattr(config, "MEMORIA_SCORE_MINIMO_MESMO_PROGRAMA", SCORE_MINIMO_CALLBACK))
    score_min_cross = float(getattr(config, "MEMORIA_SCORE_MINIMO_CROSS_PROGRAMA", 6.0))
    if eh_cross and score < score_min_cross:
        return 0.0
    if not eh_cross and score < score_min_mesmo:
        return 0.0

    if not tem_token_comum_titulo and score < SCORE_MINIMO_SEM_TITULO_COMUM:
        return 0.0
    return score


def _montar_query_fts5(entidades: list[str]) -> str:
    termos_fts: list[str] = []
    vistos: set[str] = set()
    especificas = [e for e in entidades if _termo_especifico_valido(e) and not _eh_marca_ou_termo_amplo(e)]
    if not especificas:
        return ""
    for ent in especificas:
        limpo = re.sub(r"[\"'*():^]", " ", ent).strip()
        limpo = re.sub(r"\s+", " ", limpo)
        norm = _normalizar_ascii(limpo)
        if not limpo or norm in vistos:
            continue
        vistos.add(norm)
        termos_fts.append(f'"{limpo}"')
        if len(termos_fts) >= 8:
            break
    return " OR ".join(termos_fts)


def buscar_callback_secao(
    titulo_secao: str,
    corpo_secao: str,
    programa_atual: str = "",
    edicao_atual: int | None = None,
    data_atual_iso: str | None = None,
    caminho_db: Path | str | None = None,
    chaves_ja_usadas: set[str] | None = None,
) -> tuple[dict[str, Any] | None, float]:
    """Busca no FTS5 o melhor registro histórico (>= 1 dia atrás) para uma seção ``##``."""
    alvo_db = _caminho_efetivo(caminho_db)
    if not alvo_db.exists() or not _eh_secao_indexavel(titulo_secao, corpo_secao):
        return None, 0.0

    entidades = extrair_entidades_chave(titulo_secao, corpo_secao)
    query_fts = _montar_query_fts5(entidades)
    if not query_fts:
        return None, 0.0

    data_ref = data_atual_iso or datetime.date.today().isoformat()
    prog_norm = _normalizar_ascii(programa_atual)
    usadas = chaves_ja_usadas or set()

    with _abrir_conexao(alvo_db) as conn:
        try:
            linhas = conn.execute(
                """
                SELECT m.id, m.chave_unica, m.programa, m.edicao, m.data_iso,
                       m.titulo_secao, m.entidades_chave, m.resumo_1_linha,
                       bm25(secoes_memoria_fts, 0.5, 3.0, 4.0, 1.0) AS rank
                FROM secoes_memoria_fts
                JOIN secoes_memoria m ON m.id = secoes_memoria_fts.rowid
                WHERE secoes_memoria_fts MATCH ?
                  AND julianday(?) - julianday(m.data_iso) >= 1.0
                ORDER BY rank ASC, m.data_iso DESC
                LIMIT 15
                """,
                (query_fts, data_ref),
            ).fetchall()
        except sqlite3.Error as exc:
            logger.debug(f"[Memória] Consulta FTS5 ignorada ({exc}).")
            return None, 0.0

    melhor: dict[str, Any] | None = None
    melhor_chave_ord: tuple[float, int, str] = (0.0, 0, "")
    for row in linhas:
        if row["chave_unica"] in usadas:
            continue
        if (
            prog_norm
            and edicao_atual is not None
            and _normalizar_ascii(row["programa"]) == prog_norm
            and row["edicao"] == edicao_atual
        ):
            continue
        score = _pontuar_correspondencia(
            entidades,
            row,
            titulo_consulta=titulo_secao,
            programa_atual=programa_atual,
        )
        if score <= 0.0:
            continue
        eh_mesmo_prog = 1 if (prog_norm and _normalizar_ascii(row["programa"]) == prog_norm) else 0
        chave_ord = (round(score, 2), eh_mesmo_prog, str(row["data_iso"]))
        if chave_ord > melhor_chave_ord:
            melhor_chave_ord = chave_ord
            melhor = dict(row)

    return melhor, melhor_chave_ord[0]


def formatar_callback_memoria(registro: dict[str, Any]) -> str:
    """Formata o blockquote padronizado e factual de callback da memória editorial sem cauda decepada."""
    programa = str(registro.get("programa") or "Programa").strip()
    edicao = registro.get("edicao")
    ed_str = f" #{int(edicao)}" if edicao is not None else ""
    data_iso = str(registro.get("data_iso") or "")
    try:
        dt_br = datetime.date.fromisoformat(data_iso[:10]).strftime("%d/%m/%Y")
    except Exception:
        dt_br = data_iso or "data anterior"
    resumo_bruto = _limpar_marcadores_imagem_memoria(str(registro.get("resumo_1_linha") or "")).strip()
    if not resumo_bruto:
        resumo_bruto = _limpar_marcadores_imagem_memoria(str(registro.get("titulo_secao") or "")).strip()

    truncado = _resumo_esta_truncado(resumo_bruto)
    if truncado:
        base_limpa = _limpar_cauda_truncada(re.sub(r"[.…\s]+$", "", resumo_bruto))
        if not base_limpa:
            base_limpa = re.sub(r"[.…\s]+$", "", resumo_bruto)
        texto_final = base_limpa + "..."
    else:
        limpo = resumo_bruto.strip()
        if limpo.endswith("?") or limpo.endswith("!"):
            texto_final = limpo
        else:
            texto_final = limpo.rstrip(".") + "."
    return f"> **Memória Central do Caos:** assunto já comentado no {programa}{ed_str} ({dt_br}) — {texto_final}"


def obter_ultimos_episodios_programa(
    programa: str,
    limite_episodios: int = 2,
    caminho_db: Path | str | None = None,
    edicao_excluir: int | None = None,
) -> list[dict[str, Any]]:
    """Retorna as seções dos últimos `limite_episodios` episódios de `programa` em `memoria_editorial.db`."""
    alvo_db = _caminho_efetivo(caminho_db)
    prog_norm = _normalizar_ascii(programa)
    if not prog_norm or not alvo_db.exists() or limite_episodios <= 0:
        return []
    try:
        with _abrir_conexao(alvo_db) as conn:
            rows = conn.execute(
                """
                SELECT programa, edicao, data_iso, titulo_secao, entidades_chave, resumo_1_linha
                FROM secoes_memoria
                ORDER BY data_iso DESC, COALESCE(edicao, 0) DESC, id DESC
                """
            ).fetchall()
    except sqlite3.Error as exc:
        logger.debug(f"[Memória] Consulta últimos episódios ignorada ({exc}).")
        return []

    episodios_vistos: list[tuple[str, int | None]] = []
    selecionadas: list[dict[str, Any]] = []
    for row in rows:
        if _normalizar_ascii(row["programa"]) != prog_norm:
            continue
        if edicao_excluir is not None and row["edicao"] == edicao_excluir:
            continue
        chave_ep = (str(row["data_iso"]), row["edicao"])
        if chave_ep not in episodios_vistos:
            if len(episodios_vistos) >= int(limite_episodios):
                continue
            episodios_vistos.append(chave_ep)
        selecionadas.append(dict(row))
    return selecionadas


_RE_NOVO_DESDOBRAMENTO_EP = re.compile(
    r"\b(?:atualiza[çc][ãa]o|adiad[oa]|cancelad[oa]|patch|corrigi[du]|novo\s+(?:trailer|recorde|adiamento)|"
    r"subiu\s+para|caiu\s+para|agora|updated?|delayed|cancelled|new\s+record)\b",
    re.I,
)
_RE_NUMEROS_SIGNIFICATIVOS_DEDUP = re.compile(r"\b\d+(?:[.,]\d+)?%|\b(?:R|US)?\$\s*\d+(?:[.,]\d+)?|\b\d{2,}\b")


def _eh_pauta_repetida_episodio(titulo_atual: str, corpo_atual: str, sec_ant: dict[str, Any]) -> bool:
    tit_ant = str(sec_ant.get("titulo_secao") or "")
    res_ant = str(sec_ant.get("resumo_1_linha") or "")
    if not tit_ant:
        return False

    t_cur_n = _normalizar_ascii(titulo_atual)
    t_ant_n = _normalizar_ascii(tit_ant)
    sim_tit = SequenceMatcher(None, t_cur_n, t_ant_n).ratio()

    ents_cur = {_normalizar_ascii(e) for e in extrair_entidades_chave(titulo_atual, corpo_atual) if _termo_especifico_valido(e)}
    ents_ant = {_normalizar_ascii(e) for e in str(sec_ant.get("entidades_chave") or "").split("|") if _termo_especifico_valido(e)}
    toks_cur = _tokens_especificos(list(ents_cur) + [titulo_atual])
    toks_ant = _tokens_especificos(list(ents_ant) + [tit_ant])

    ents_comuns = ents_cur & ents_ant
    toks_comuns = toks_cur & toks_ant
    res_cur = _normalizar_ascii(extrair_resumo_1_linha(corpo_atual) or corpo_atual[:180])
    sim_res = SequenceMatcher(None, res_cur, _normalizar_ascii(res_ant)).ratio() if res_ant else 0.0

    correspondencia_alta = (
        sim_tit >= 0.78
        or (len(ents_comuns) >= 2 and sim_res >= 0.55)
        or (len(toks_comuns) >= 2 and sim_res >= 0.62)
    )
    if not correspondencia_alta:
        return False

    # Se houver indicação explícita de atualização factual com número novo relevante, mantém a pauta
    nums_ant = {
        m.group(0).strip() for m in _RE_NUMEROS_SIGNIFICATIVOS_DEDUP.finditer(f"{tit_ant} {res_ant}")
        if not (m.group(0).isdigit() and 2020 <= int(m.group(0)) <= 2035)
    }
    nums_cur = {
        m.group(0).strip() for m in _RE_NUMEROS_SIGNIFICATIVOS_DEDUP.finditer(f"{titulo_atual} {res_cur}")
        if not (m.group(0).isdigit() and 2020 <= int(m.group(0)) <= 2035)
    }
    if _RE_NOVO_DESDOBRAMENTO_EP.search(titulo_atual) and (nums_cur - nums_ant):
        return False
    return True


def deduplicar_contra_ultimos_episodios(
    md: str,
    programa: str = "",
    edicao_atual: int | None = None,
    limite_episodios: int = 2,
    caminho_db: Path | str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Remove seções/itens de Giro idênticos aos últimos 2 episódios do mesmo programa na memória (fail-open)."""
    info: dict[str, Any] = {"acionado": False, "removidos": []}
    if not (md or "").strip() or not (programa or "").strip():
        return md, info
    try:
        secoes_antigas = obter_ultimos_episodios_programa(
            programa,
            limite_episodios=limite_episodios,
            caminho_db=caminho_db,
            edicao_excluir=edicao_atual,
        )
        if not secoes_antigas:
            return md, info

        info["acionado"] = True
        preambulo, secoes = dividir_secoes(md)
        if not secoes:
            return md, info

        principais_restantes = sum(1 for s in secoes if _eh_secao_indexavel(s.get("titulo", ""), "\n".join(s.get("linhas", [])[1:])))
        novas_secoes: list[dict[str, Any]] = []
        alterou = False

        for sec in secoes:
            tit = (sec.get("titulo") or "").strip()
            linhas_sec = list(sec.get("linhas") or [])
            corpo = "\n".join(linhas_sec[1:]).strip()
            eh_giro = bool(re.match(r"^(?:giro|tour\s+de\s+manchetes|quick\s+picks?|tiros\s+r[áa]pidos|notas\s+(?:curtas|r[áa]pidas))\b", tit, re.I))

            if eh_giro:
                linhas_filtradas = [linhas_sec[0]]
                for ln in linhas_sec[1:]:
                    if re.match(r"^\s*[-*•]\s+", ln):
                        item_txt = re.sub(r"^\s*[-*•]\s+", "", ln).strip()
                        if any(_eh_pauta_repetida_episodio(item_txt, item_txt, s_ant) for s_ant in secoes_antigas):
                            info["removidos"].append(item_txt[:70])
                            alterou = True
                            continue
                    linhas_filtradas.append(ln)
                if len([l for l in linhas_filtradas[1:] if l.strip()]) > 0:
                    novas_secoes.append({**sec, "linhas": linhas_filtradas})
                else:
                    alterou = True
                continue

            if not _eh_secao_indexavel(tit, corpo):
                novas_secoes.append(sec)
                continue

            eh_rep = any(_eh_pauta_repetida_episodio(tit, corpo, s_ant) for s_ant in secoes_antigas)
            if eh_rep and principais_restantes > 1:
                principais_restantes -= 1
                info["removidos"].append(tit)
                alterou = True
                continue
            novas_secoes.append(sec)

        if not alterou:
            return md, info
        return juntar_secoes(preambulo, novas_secoes), info
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Deduplicação entre episódios ignorada ({escape(str(exc))}).[/yellow]")
        return md, info


def injetar_callbacks_memoria_detalhado(
    md: str,
    programa: str = "",
    edicao: int | None = None,
    data_iso: str | None = None,
    caminho_db: Path | str | None = None,
    max_callbacks: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """Injeta no máximo 1 callback por seção ``##`` e até ``max_callbacks`` (padrão 3) no documento."""
    teto = config.MEMORIA_EDITORIAL_MAX_CALLBACKS if max_callbacks is None else max(0, int(max_callbacks))
    info: dict[str, Any] = {"injetados": [], "acionado": False}
    alvo_db = _caminho_efetivo(caminho_db)
    if teto == 0 or not (md or "").strip() or not alvo_db.exists():
        return md, info

    prog_meta, ed_meta, dt_meta = _extrair_metadados_md(
        md,
        programa=programa,
        edicao=edicao,
        data_iso=data_iso,
    )
    preambulo, secoes = dividir_secoes(md)
    if not secoes:
        return md, info

    info["acionado"] = True
    candidatos: list[tuple[float, int, dict[str, Any]]] = []
    chaves_usadas: set[str] = set()

    for idx, sec in enumerate(secoes):
        titulo = (sec.get("titulo") or "").strip()
        corpo_linhas = sec.get("linhas", [])[1:]
        corpo = "\n".join(corpo_linhas)
        if _RE_BLOCKQUOTE_META.search(corpo) and "memória central do caos" in corpo.lower():
            continue
        reg, score = buscar_callback_secao(
            titulo,
            corpo,
            programa_atual=prog_meta,
            edicao_atual=ed_meta,
            data_atual_iso=dt_meta,
            caminho_db=alvo_db,
            chaves_ja_usadas=chaves_usadas,
        )
        if reg is not None:
            chaves_usadas.add(reg["chave_unica"])
            candidatos.append((score, idx, reg))

    if not candidatos:
        return md, info

    # Prioriza os matches mais fortes respeitando o teto global (max_callbacks = 3)
    selecionados = sorted(candidatos, key=lambda x: (-x[0], x[1]))[:teto]
    por_indice = {idx: (score, reg) for score, idx, reg in selecionados}

    for idx, (score, reg) in sorted(por_indice.items()):
        sec = secoes[idx]
        linhas_sec = list(sec.get("linhas") or [])
        if not linhas_sec:
            continue
        cab = linhas_sec[0]
        resto = list(linhas_sec[1:])
        while resto and not resto[0].strip():
            resto.pop(0)
        cb_linha = formatar_callback_memoria(reg)
        sec["linhas"] = [cab, "", cb_linha, ""] + resto if resto else [cab, "", cb_linha]
        info["injetados"].append(
            {
                "secao": sec.get("titulo", ""),
                "origem_programa": reg["programa"],
                "origem_edicao": reg["edicao"],
                "origem_data_iso": reg["data_iso"],
                "score": round(score, 2),
                "callback": cb_linha,
            }
        )

    return juntar_secoes(preambulo, secoes), info


_RE_EPISODIO_ARQUIVO = re.compile(r"^(.+?)\s+#(\d+)$")
_RE_NOME_ARQUIVO_DESCARTAR = re.compile(r"(?:_dry_run|_kit(?:\.txt)?|\.prompt(?:\.txt)?|rascunho|draft)", re.I)


def eh_arquivo_episodio_valido(
    nome_arquivo: str,
    programas_validos: list[str] | set[str] | tuple[str, ...] | None = None,
) -> tuple[bool, str, int | None]:
    """Valida se o nome no Drive segue ``<Programa> #<Edicao>[.md]`` e pertence aos programas configurados."""
    bruto = str(nome_arquivo or "").strip()
    if not bruto or _RE_NOME_ARQUIVO_DESCARTAR.search(bruto):
        return False, "", None
    low = bruto.lower()
    if "." in bruto and not low.endswith(".md"):
        return False, "", None
    sem_ext = bruto[:-3].strip() if low.endswith(".md") else bruto
    m = _RE_EPISODIO_ARQUIVO.match(sem_ext)
    if not m:
        return False, "", None

    prog_bruto = m.group(1).strip()
    edicao = int(m.group(2))
    mapa_programas = {
        _normalizar_ascii(p): str(p).strip()
        for p in (programas_validos if programas_validos is not None else config.MAPEAMENTO_PREFIXOS.values())
        if str(p).strip()
    }
    prog_canon = mapa_programas.get(_normalizar_ascii(prog_bruto))
    if not prog_canon:
        return False, "", None
    return True, prog_canon, edicao


def obter_edicoes_indexadas(caminho_db: Path | str | None = None) -> set[tuple[str, int]]:
    """Retorna ``set[(programa_norm, edicao)]`` já presente em ``memoria_editorial.db`` (somente leitura)."""
    alvo = _caminho_efetivo(caminho_db)
    if not alvo.exists():
        return set()
    with _abrir_conexao(alvo) as conn:
        linhas = conn.execute(
            "SELECT DISTINCT programa, edicao FROM secoes_memoria WHERE edicao IS NOT NULL"
        ).fetchall()
    return {(_normalizar_ascii(r[0]), int(r[1])) for r in linhas if r[0] and r[1] is not None}


def _contar_registros_banco(caminho_db: Path | str | None = None) -> int:
    alvo = _caminho_efetivo(caminho_db)
    if not alvo.exists():
        return 0
    with _abrir_conexao(alvo) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM secoes_memoria").fetchone()[0])


def indexar_drive_memoria(
    drive_service,
    pasta_id: str | None = None,
    forcar: bool = False,
    caminho_db: Path | str | None = None,
    programas_validos: list[str] | set[str] | tuple[str, ...] | None = None,
    on_progresso=None,
    sleep_fn=time.sleep,
) -> dict[str, Any]:
    """Lista e indexa em memória episódios históricos do Google Drive sem baixar arquivos locais."""
    itens_drive = listar_markdowns_drive(drive_service, pasta_id=pasta_id)
    encontrados_drive = len(itens_drive)

    validos: list[tuple[dict[str, Any], str, int]] = []
    ignorados = 0
    for item in itens_drive:
        nome = str(item.get("name") or "").strip()
        ok, prog_canon, ed_num = eh_arquivo_episodio_valido(nome, programas_validos=programas_validos)
        if ok and ed_num is not None:
            validos.append((item, prog_canon, ed_num))
        else:
            ignorados += 1

    edicoes_indexadas = set() if forcar else obter_edicoes_indexadas(caminho_db=caminho_db)
    pulados = 0
    indexados = 0
    erros = 0
    secoes_proc = 0
    novas = 0
    atualizadas = 0
    total_banco = _contar_registros_banco(caminho_db=caminho_db)
    arquivos_com_erro: list[str] = []

    total_validos = len(validos)
    for pos, (item, prog_canon, ed_num) in enumerate(validos, start=1):
        nome = str(item.get("name") or f"{prog_canon} #{ed_num}")
        chave_ed = (_normalizar_ascii(prog_canon), ed_num)
        if not forcar and chave_ed in edicoes_indexadas:
            pulados += 1
            if on_progresso:
                on_progresso(pos, total_validos, nome, "pulado")
            continue

        try:
            conteudo_md = baixar_conteudo_drive_em_memoria(drive_service, item["id"], sleep_fn=sleep_fn)
            dt_mod = extrair_data_iso(str(item.get("modifiedTime") or "")[:10])
            stat = indexar_markdown_memoria(
                conteudo_md,
                nome_arquivo=nome,
                programa=prog_canon,
                edicao=ed_num,
                data_fallback=dt_mod,
                caminho_db=caminho_db,
            )
            edicoes_indexadas.add(chave_ed)
            indexados += 1
            secoes_proc += stat["secoes_processadas"]
            novas += stat["novas"]
            atualizadas += stat["atualizadas"]
            total_banco = stat["total_banco"]
            if on_progresso:
                on_progresso(pos, total_validos, nome, "indexado")
        except Exception as exc:
            erros += 1
            arquivos_com_erro.append(nome)
            logger.warning(
                f"[yellow]⚠ [Memória Drive] Falha ao indexar '{escape(nome)}': {escape(str(exc))}[/yellow]"
            )
            if on_progresso:
                on_progresso(pos, total_validos, nome, "erro")

    log_detalhe.info(
        f"[cyan]☁ [Memória Drive] {encontrados_drive} arquivo(s) no Drive · {len(validos)} episódio(s) · "
        f"{pulados} pulado(s) · {indexados} indexado(s) · {erros} erro(s)[/cyan]"
    )
    return {
        "encontrados_drive": encontrados_drive,
        "episodios_validos": total_validos,
        "ignorados": ignorados,
        "pulados": pulados,
        "indexados": indexados,
        "erros": erros,
        "secoes_processadas": secoes_proc,
        "novas": novas,
        "atualizadas": atualizadas,
        "total_banco": total_banco,
        "arquivos_com_erro": arquivos_com_erro,
    }


# --- Estado transacional de deduplicação RSS/notícias e cache HTTP (v4.9) ---

_SQLITE_ESTADO_LOCK = threading.Lock()
_FUSO_BRT_MEM = datetime.timezone(datetime.timedelta(hours=-3))
_RE_DT_NOTICIA_LEGADO = re.compile(
    r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*(?:[àa]s|[-–,])?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*$",
    re.I,
)
_PARAMS_RASTREIO_MEM = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source"}


def _normalizar_url_estado_rss(url: str) -> str:
    bruto = (url or "").strip()
    if not bruto:
        return ""
    try:
        p = urllib.parse.urlsplit(bruto)
    except Exception:
        return bruto.lower().rstrip("/")
    if not p.scheme or not p.netloc:
        return bruto.lower().rstrip("/")
    caminho = re.sub(r"/+", "/", p.path or "").rstrip("/") or "/"
    params = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _PARAMS_RASTREIO_MEM
    ]
    query = urllib.parse.urlencode(params)
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), caminho, query, ""))


def calcular_hash_noticia(chave: str = "", url: str = "") -> str:
    """Gera SHA-256 determinístico para deduplicação única por `(fonte_chave, item_hash)`."""
    ch = " ".join((chave or "").replace("\xa0", " ").split()).casefold()
    u = _normalizar_url_estado_rss(url)
    base = ch if ch else (f"url:{u}" if u else "")
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def _normalizar_ts_utc_iso(
    valor: datetime.datetime | str | None = None,
    data_hora_legado: str = "",
) -> str:
    if isinstance(valor, datetime.datetime):
        dt = valor if valor.tzinfo is not None else valor.replace(tzinfo=_FUSO_BRT_MEM)
        return dt.astimezone(datetime.timezone.utc).isoformat(timespec="seconds")
    if isinstance(valor, str) and valor.strip():
        try:
            dt = datetime.datetime.fromisoformat(valor.strip().replace("Z", "+00:00"))
            dt = dt if dt.tzinfo is not None else dt.replace(tzinfo=_FUSO_BRT_MEM)
            return dt.astimezone(datetime.timezone.utc).isoformat(timespec="seconds")
        except ValueError:
            pass
    if data_hora_legado:
        m = _RE_DT_NOTICIA_LEGADO.match(str(data_hora_legado).strip())
        if m:
            try:
                dt = datetime.datetime(
                    int(m.group(3)),
                    int(m.group(2)),
                    int(m.group(1)),
                    int(m.group(4)),
                    int(m.group(5)),
                    int(m.group(6) or 0),
                    tzinfo=_FUSO_BRT_MEM,
                )
                return dt.astimezone(datetime.timezone.utc).isoformat(timespec="seconds")
            except ValueError:
                pass
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def migrar_controle_noticias_para_sqlite(
    caminho_json: Path | str | None = None,
    caminho_db: Path | str | None = None,
    agora: datetime.datetime | None = None,
) -> dict[str, Any]:
    """Migra `controle_noticias.json` legado para `noticias_processadas` em transação única e cria `.bak`."""
    arq_json = Path(caminho_json) if caminho_json is not None else Path(config.CONTROLE_NOTICIAS_PATH)
    if not arq_json.exists():
        return {"migrado": False, "motivo": "arquivo_ausente", "importados": 0, "backup": None}

    try:
        bruto = json.loads(arq_json.read_text(encoding="utf-8"))
        if not isinstance(bruto, dict):
            return {"migrado": False, "motivo": "formato_invalido", "importados": 0, "backup": None}
    except Exception as exc:
        logger.warning(
            f"[yellow]⚠ [Dedup SQLite] Falha ao ler legado '{escape(str(arq_json))}': {escape(str(exc))}[/yellow]"
        )
        return {"migrado": False, "motivo": "erro_leitura", "importados": 0, "backup": None}

    ts_agora = _normalizar_ts_utc_iso(agora)
    importados = 0
    chave_mig = f"controle_noticias_json:{arq_json.resolve()}"

    try:
        with _SQLITE_ESTADO_LOCK:
            if not arq_json.exists():
                return {"migrado": False, "motivo": "arquivo_ausente", "importados": 0, "backup": None}
            with _abrir_conexao(caminho_db) as conn:
                for chave_prog, bloco in bruto.items():
                    if not isinstance(bloco, dict):
                        continue
                    fonte = str(chave_prog or "").strip().lower()
                    if not fonte:
                        continue
                    inicializado = 1 if bloco.get("inicializado") else 0
                    conn.execute(
                        """
                        INSERT INTO noticias_fontes_meta (fonte_chave, inicializado, atualizado_em)
                        VALUES (?, ?, ?)
                        ON CONFLICT(fonte_chave) DO UPDATE SET
                            inicializado = MAX(noticias_fontes_meta.inicializado, excluded.inicializado),
                            atualizado_em = excluded.atualizado_em
                        """,
                        (fonte, inicializado, ts_agora),
                    )
                    urls_vistas_fonte: set[str] = set()
                    for item in bloco.get("itens") or []:
                        if not isinstance(item, dict):
                            continue
                        titulo = str(item.get("titulo") or "")
                        data_hora = str(item.get("data_hora") or "")
                        chave_item = str(item.get("chave") or "").strip()
                        if not chave_item and titulo:
                            dh_clean = " ".join(data_hora.replace("\xa0", " ").split()).casefold()
                            chave_item = f"{' '.join(titulo.split()).casefold()}|{dh_clean}"
                        url_norm = _normalizar_url_estado_rss(str(item.get("url") or ""))
                        if url_norm:
                            urls_vistas_fonte.add(url_norm)
                        if not chave_item and not url_norm:
                            continue
                        item_hash = calcular_hash_noticia(chave_item, url_norm)
                        ts_item = _normalizar_ts_utc_iso(data_hora_legado=data_hora) if data_hora else ts_agora
                        cur = conn.execute(
                            """
                            INSERT OR IGNORE INTO noticias_processadas
                                (fonte_chave, item_hash, chave, url, titulo, data_hora, processado_em)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (fonte, item_hash, chave_item, url_norm, titulo, data_hora, ts_item),
                        )
                        importados += max(0, int(cur.rowcount or 0))

                    for url_avulsa in bloco.get("urls") or []:
                        url_norm = _normalizar_url_estado_rss(str(url_avulsa or ""))
                        if not url_norm or url_norm in urls_vistas_fonte:
                            continue
                        urls_vistas_fonte.add(url_norm)
                        item_hash = calcular_hash_noticia(url=url_norm)
                        cur = conn.execute(
                            """
                            INSERT OR IGNORE INTO noticias_processadas
                                (fonte_chave, item_hash, chave, url, titulo, data_hora, processado_em)
                            VALUES (?, ?, '', ?, '', '', ?)
                            """,
                            (fonte, item_hash, url_norm, ts_agora),
                        )
                        importados += max(0, int(cur.rowcount or 0))

                conn.execute(
                    """
                    INSERT INTO estado_migracoes (chave, valor, atualizado_em)
                    VALUES (?, ?, ?)
                    ON CONFLICT(chave) DO UPDATE SET
                        valor = excluded.valor,
                        atualizado_em = excluded.atualizado_em
                    """,
                    (chave_mig, str(importados), ts_agora),
                )

            backup_path = arq_json.with_name(f"{arq_json.name}.bak")
            os.replace(arq_json, backup_path)
            logger.info(
                f"[cyan]🗄 [Dedup SQLite] Migrado(s) {importados} registro(s) de '{escape(arq_json.name)}' "
                f"para SQLite (backup em '{escape(backup_path.name)}').[/cyan]"
            )
            return {
                "migrado": True,
                "motivo": "ok",
                "importados": importados,
                "backup": str(backup_path),
            }
    except Exception as exc:
        logger.warning(
            f"[yellow]⚠ [Dedup SQLite] Falha ao migrar '{escape(str(arq_json))}': {escape(str(exc))}[/yellow]"
        )
        return {"migrado": False, "motivo": f"erro: {exc}", "importados": 0, "backup": None}


def carregar_noticias_processadas_sqlite(
    fonte_chave: str,
    caminho_db: Path | str | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Carrega registros de `noticias_processadas` e flag `inicializado` para `fonte_chave`."""
    fonte = str(fonte_chave or "").strip().lower()
    if not fonte:
        return [], False
    try:
        with _SQLITE_ESTADO_LOCK:
            with _abrir_conexao(caminho_db) as conn:
                meta = conn.execute(
                    "SELECT inicializado FROM noticias_fontes_meta WHERE fonte_chave = ?",
                    (fonte,),
                ).fetchone()
                inicializado = bool(meta and meta["inicializado"])
                rows = conn.execute(
                    """
                    SELECT chave, url, titulo, data_hora, processado_em
                    FROM noticias_processadas
                    WHERE fonte_chave = ?
                    ORDER BY id ASC
                    """,
                    (fonte,),
                ).fetchall()
        return [dict(r) for r in rows], inicializado
    except Exception as exc:
        logger.warning(
            f"[yellow]⚠ [Dedup SQLite] Erro ao carregar histórico de '{escape(fonte)}': {escape(str(exc))}[/yellow]"
        )
        return [], False


def salvar_noticias_processadas_sqlite(
    fonte_chave: str,
    registros: list[dict[str, Any]],
    marcar_inicializado: bool = True,
    caminho_db: Path | str | None = None,
    agora: datetime.datetime | None = None,
) -> int:
    """Persiste itens e URLs em `noticias_processadas` de forma idempotente e transacional."""
    fonte = str(fonte_chave or "").strip().lower()
    if not fonte:
        return 0
    ts_agora = _normalizar_ts_utc_iso(agora)
    inseridos = 0
    try:
        with _SQLITE_ESTADO_LOCK:
            with _abrir_conexao(caminho_db) as conn:
                conn.execute(
                    """
                    INSERT INTO noticias_fontes_meta (fonte_chave, inicializado, atualizado_em)
                    VALUES (?, ?, ?)
                    ON CONFLICT(fonte_chave) DO UPDATE SET
                        inicializado = MAX(noticias_fontes_meta.inicializado, excluded.inicializado),
                        atualizado_em = excluded.atualizado_em
                    """,
                    (fonte, 1 if marcar_inicializado else 0, ts_agora),
                )
                for reg in registros or []:
                    if not isinstance(reg, dict):
                        continue
                    chave = str(reg.get("chave") or "").strip()
                    url_norm = _normalizar_url_estado_rss(str(reg.get("url") or ""))
                    titulo = str(reg.get("titulo") or "")
                    data_hora = str(reg.get("data_hora") or "")
                    if not chave and not url_norm:
                        continue
                    item_hash = calcular_hash_noticia(chave, url_norm)
                    ts_reg = (
                        _normalizar_ts_utc_iso(reg.get("processado_em"), data_hora_legado=data_hora)
                        if (reg.get("processado_em") or data_hora)
                        else ts_agora
                    )
                    cur = conn.execute(
                        """
                        INSERT INTO noticias_processadas
                            (fonte_chave, item_hash, chave, url, titulo, data_hora, processado_em)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(fonte_chave, item_hash) DO UPDATE SET
                            url = CASE WHEN excluded.url != '' THEN excluded.url ELSE noticias_processadas.url END,
                            titulo = CASE WHEN excluded.titulo != '' THEN excluded.titulo ELSE noticias_processadas.titulo END,
                            data_hora = CASE WHEN excluded.data_hora != '' THEN excluded.data_hora ELSE noticias_processadas.data_hora END
                        """,
                        (fonte, item_hash, chave, url_norm, titulo, data_hora, ts_reg),
                    )
                    inseridos += max(0, int(cur.rowcount or 0))
        return inseridos
    except Exception as exc:
        logger.warning(
            f"[yellow]⚠ [Dedup SQLite] Erro ao gravar histórico de '{escape(fonte)}': {escape(str(exc))}[/yellow]"
        )
        return 0


def expurgar_noticias_antigas(
    retencao_dias: int | None = None,
    caminho_db: Path | str | None = None,
    agora: datetime.datetime | None = None,
) -> int:
    """Remove registros de `noticias_processadas` mais antigos que `rss_retencao_dias`."""
    dias = max(1, int(getattr(config, "RSS_RETENCAO_DIAS", 60) if retencao_dias is None else retencao_dias))
    ref = agora if isinstance(agora, datetime.datetime) else datetime.datetime.now(datetime.timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=_FUSO_BRT_MEM)
    limite_iso = (ref.astimezone(datetime.timezone.utc) - datetime.timedelta(days=dias)).isoformat(timespec="seconds")
    try:
        with _SQLITE_ESTADO_LOCK:
            with _abrir_conexao(caminho_db) as conn:
                cur = conn.execute(
                    "DELETE FROM noticias_processadas WHERE processado_em < ?",
                    (limite_iso,),
                )
                removidos = max(0, int(cur.rowcount or 0))
        if removidos > 0:
            logger.info(
                f"[cyan]🧹 [Dedup SQLite] Expurgo automático ({dias}d): {removidos} registro(s) antigo(s) removido(s).[/cyan]"
            )
        return removidos
    except Exception as exc:
        logger.warning(f"[yellow]⚠ [Dedup SQLite] Falha no expurgo por TTL: {escape(str(exc))}[/yellow]")
        return 0


def contar_urls_noticias_sqlite(fonte_chave: str, caminho_db: Path | str | None = None) -> int:
    """Conta URLs distintas registradas em `noticias_processadas` para `fonte_chave`."""
    fonte = str(fonte_chave or "").strip().lower()
    if not fonte:
        return 0
    try:
        with _SQLITE_ESTADO_LOCK:
            with _abrir_conexao(caminho_db) as conn:
                row = conn.execute(
                    "SELECT COUNT(DISTINCT url) AS total FROM noticias_processadas WHERE fonte_chave = ? AND url != ''",
                    (fonte,),
                ).fetchone()
                return int(row["total"] or 0) if row else 0
    except Exception:
        return 0


def _normalizar_url_cache_http(url: str) -> str:
    bruto = (url or "").strip()
    if not bruto:
        return ""
    try:
        p = urllib.parse.urlsplit(bruto)
        if p.scheme and p.netloc:
            caminho = p.path or "/"
            return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), caminho, p.query, ""))
    except Exception:
        pass
    return bruto


def obter_cache_http_rss(url: str, caminho_db: Path | str | None = None) -> dict[str, str]:
    """Lê `etag` e `last_modified` salvos para a URL do feed RSS (fail-open)."""
    chave_url = _normalizar_url_cache_http(url)
    if not chave_url:
        return {"etag": "", "last_modified": ""}
    try:
        with _SQLITE_ESTADO_LOCK:
            with _abrir_conexao(caminho_db) as conn:
                row = conn.execute(
                    "SELECT etag, last_modified FROM rss_http_cache WHERE url = ?",
                    (chave_url,),
                ).fetchone()
                if not row:
                    return {"etag": "", "last_modified": ""}
                return {
                    "etag": str(row["etag"] or ""),
                    "last_modified": str(row["last_modified"] or ""),
                }
    except Exception:
        return {"etag": "", "last_modified": ""}


def salvar_cache_http_rss(
    url: str,
    etag: str = "",
    last_modified: str = "",
    caminho_db: Path | str | None = None,
    agora: datetime.datetime | None = None,
) -> bool:
    """Persiste `etag` e `last_modified` de forma atômica na tabela `rss_http_cache`."""
    chave_url = _normalizar_url_cache_http(url)
    et = str(etag or "").strip()
    lm = str(last_modified or "").strip()
    if not chave_url or (not et and not lm):
        return False
    ts = _normalizar_ts_utc_iso(agora)
    try:
        with _SQLITE_ESTADO_LOCK:
            with _abrir_conexao(caminho_db) as conn:
                conn.execute(
                    """
                    INSERT INTO rss_http_cache (url, etag, last_modified, atualizado_em)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(url) DO UPDATE SET
                        etag = CASE WHEN excluded.etag != '' THEN excluded.etag ELSE rss_http_cache.etag END,
                        last_modified = CASE WHEN excluded.last_modified != '' THEN excluded.last_modified ELSE rss_http_cache.last_modified END,
                        atualizado_em = excluded.atualizado_em
                    """,
                    (chave_url, et, lm, ts),
                )
        return True
    except Exception as exc:
        logger.debug(f"[RSS HTTP Cache] Falha não-bloqueante ao salvar cache de '{chave_url}': {exc}")
        return False
