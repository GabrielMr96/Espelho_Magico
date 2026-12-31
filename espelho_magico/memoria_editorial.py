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
from functools import lru_cache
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
SCORE_MINIMO_CALLBACK = 6.0
SCORE_MINIMO_SEM_TITULO_COMUM = 7.0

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
    r"\[(?:descri[çc][ãa]o\s+da\s+imagem|image\s+description|description\s+of\s+image|"
    r"imagem|image|foto|photo|ilustra[çc][ãa]o|illustration|legenda(?:\s+da\s+imagem)?)\s*:[^\]]*(?:\]|$)",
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
    r"global\s+and\s+national\s+updates|one\s+big\s+number|global\s+briefs|news\s+briefs|cultura\s+e\s+literatura|"
    r"manchetes\s+do\s+dia|recomenda[çc][õo]es\s+culturais|"
    r"cota[çc][õo]es|agenda\s+econ[ôo]mica|hoje\s+eu\s+aprendi|today\s+i\s+learned|"
    r"aspas?\s+do\s+dia|quote\s+of\s+the\s+day|enquete\s+do\s+dia|daily\s+poll|"
    r"voz\s+dos\s+ouvintes|listener\s+feedback|ia\s+por\s+a[íi]|pensei\s+no\s+chuveiro|"
    r"estat[íi]sticas\s+e\s+curiosidades|statistics\s+and\s+curiosities|curiosidades(?:\s+do\s+dia)?|"
    r"n[úu]meros\s+do\s+dia|by\s+the\s+numbers|a\s+year\s+in\s+numbers"
    r")\b",
    re.I,
)

_RE_BLOCKQUOTE_META = re.compile(
    r"^>[ \t]*(?:\*\*(?:Mem[óo]ria Central do Caos|Central do Caos Memory|V[íi]nculos confirmados|Confirmed affiliations)[^*]*\*\*[^\n]*|\*(?:Contexto anterior|Previously on)\b[^\n]*)$",
    re.I | re.M,
)

_BLOCKLIST_TITULOS_PADRAO = {
    "giro rapido", "giro de noticias", "giro esportivo", "giro pelo mundo",
    "quick picks", "quick takes", "global and national updates", "one big number",
    "markets", "fechamento de mercado", "agenda", "agenda do dia", "agenda economica",
    "global briefs", "news briefs", "cultura e literatura", "resultados recentes",
    "tiros rapidos", "notas curtas", "notas rapidas", "rapidinhas",
    "tour de manchetes", "headlines", "cotacoes", "hoje eu aprendi", "today i learned",
    "aspas do dia", "quote of the day", "enquete do dia", "daily poll",
    "voz dos ouvintes", "listener feedback", "ia por ai", "pensei no chuveiro",
    "manchetes do dia", "recomendacoes culturais",
    "estatisticas e curiosidades", "curiosidades", "estatisticas",
    "statistics and curiosities", "by the numbers", "a year in numbers",
}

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
_RE_PROG_ED = re.compile(r"^(.*?)(?:\s+[TS](\d+))?\s+#(\d+)\b", re.I)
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

# Evita '.' dentro de tokens multi-palavra para nao fundir frases vizinhas (ex.: 'Nvidia. Pense').
_RE_FRASE_PROPRIA = re.compile(
    r"\b[A-ZÀ-Ý][A-Za-zÀ-ÿ0-9-]*(?:[ \t]+(?:de|da|do|dos|das|of|the|and|&|for|e)[ \t]+|[ \t]+)[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9-]*(?:(?:[ \t]+(?:de|da|do|dos|das|of|the|and|&|for|e)[ \t]+|[ \t]+)[A-ZÀ-Ý0-9][A-Za-zÀ-ÿ0-9-]*){0,2}\b"
)
_RE_IDENTIFICADOR = re.compile(
    r"\b(?:[A-Z]{2,}[A-Za-z0-9-]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)\b"
)
_RE_PALAVRA_CAPITALIZADA = re.compile(r"\b[A-ZÀ-Ý][a-zà-ÿ0-9]{2,}\b")


@lru_cache(maxsize=16384)
def _normalizar_ascii_cached(texto: str) -> str:
    """Cacheia normalização Unicode/ASCII para zerar o gargalo de CPU em loops de memória e triagem."""
    bruto = unicodedata.normalize("NFD", texto)
    sem_acentos = "".join(ch for ch in bruto if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", sem_acentos).strip().lower()


def _normalizar_ascii(texto: str) -> str:
    return _normalizar_ascii_cached(str(texto or ""))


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
            temporada INTEGER NOT NULL DEFAULT 0,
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

        CREATE TRIGGER IF NOT EXISTS secoes_memoria_au
        AFTER UPDATE OF programa, titulo_secao, entidades_chave, resumo_1_linha ON secoes_memoria BEGIN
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

        CREATE TABLE IF NOT EXISTS edicoes_drive (
            programa TEXT NOT NULL,
            edicao INTEGER NOT NULL,
            data_iso TEXT NOT NULL DEFAULT '',
            drive_id TEXT NOT NULL,
            nome_arquivo TEXT NOT NULL DEFAULT '',
            atualizado_em TEXT NOT NULL,
            PRIMARY KEY (programa, edicao)
        );

        CREATE TABLE IF NOT EXISTS arquivos_memoria_sincronizados (
            caminho_relativo TEXT PRIMARY KEY,
            arquivo_nome TEXT NOT NULL,
            mtime REAL NOT NULL,
            tamanho INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            programa TEXT NOT NULL DEFAULT '',
            edicao INTEGER,
            secoes_count INTEGER NOT NULL DEFAULT 0,
            sincronizado_em TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS itens_recentes_memoria (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chave_unica TEXT NOT NULL UNIQUE,
            programa TEXT NOT NULL,
            temporada INTEGER NOT NULL DEFAULT 0,
            edicao INTEGER,
            data_iso TEXT NOT NULL,
            tipo TEXT NOT NULL,
            titulo_ou_sujeito TEXT NOT NULL,
            entidades_chave TEXT NOT NULL,
            texto_resumo TEXT NOT NULL,
            indexado_em TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_itens_recentes_prog_data ON itens_recentes_memoria (programa, data_iso);
        """
    )

    # Migração automática idempotente da coluna `temporada` para bancos legados (PT-BR = 2, Dispatch = 1).
    # Por quê: atualizações na coluna `temporada` não alteram colunas indexadas pelo FTS5, então recriamos
    # `secoes_memoria_au` restrito às colunas textuais antes do backfill para nunca disparar delete em FTS5 legado.
    for tabela_mig in ("secoes_memoria", "itens_recentes_memoria", "arquivos_memoria_sincronizados", "edicoes_drive"):
        cols = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({tabela_mig})").fetchall()}
        adicionou_col = "temporada" not in cols
        if adicionou_col:
            conn.execute(f"ALTER TABLE {tabela_mig} ADD COLUMN temporada INTEGER NOT NULL DEFAULT 0")
        tem_pendente = bool(
            conn.execute(f"SELECT 1 FROM {tabela_mig} WHERE COALESCE(temporada, 0) = 0 LIMIT 1").fetchone()
        )
        if tem_pendente:
            if tabela_mig == "secoes_memoria":
                conn.execute("DROP TRIGGER IF EXISTS secoes_memoria_au")
            conn.execute(
                f"""
                UPDATE {tabela_mig}
                SET temporada = CASE
                    WHEN LOWER(COALESCE(programa, '')) LIKE '%out of order dispatch%' THEN 1
                    ELSE 2
                END
                WHERE COALESCE(temporada, 0) = 0
                """
            )
            if tabela_mig == "secoes_memoria":
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS secoes_memoria_au
                    AFTER UPDATE OF programa, titulo_secao, entidades_chave, resumo_1_linha ON secoes_memoria BEGIN
                        INSERT INTO secoes_memoria_fts(secoes_memoria_fts, rowid, programa, titulo_secao, entidades_chave, resumo_1_linha)
                        VALUES ('delete', old.id, old.programa, old.titulo_secao, old.entidades_chave, old.resumo_1_linha);
                        INSERT INTO secoes_memoria_fts(rowid, programa, titulo_secao, entidades_chave, resumo_1_linha)
                        VALUES (new.id, new.programa, new.titulo_secao, new.entidades_chave, new.resumo_1_linha);
                    END;
                    """
                )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_secoes_memoria_ordem "
        "ON secoes_memoria (data_iso DESC, temporada DESC, edicao DESC)"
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


def _extrair_metadados_md_completo(
    md: str,
    nome_arquivo: str = "",
    programa: str = "",
    edicao: int | None = None,
    data_iso: str | None = None,
    data_fallback: datetime.date | str | None = None,
    temporada: int | None = None,
) -> tuple[str, int | None, str, int]:
    m_h1 = _RE_TITULO_H1.search(md or "")
    h1 = m_h1.group(1).strip() if m_h1 else ""
    stem = Path(nome_arquivo).stem.strip() if nome_arquivo else ""

    prog_out = (programa or "").strip()
    ed_out = edicao
    temp_out = temporada
    for fonte in (stem, h1):
        if not fonte:
            continue
        m_pe = _RE_PROG_ED.match(fonte)
        if m_pe:
            if not prog_out:
                prog_out = m_pe.group(1).strip()
            if temp_out is None and m_pe.group(2):
                temp_out = int(m_pe.group(2))
            if ed_out is None:
                ed_out = int(m_pe.group(3))
            if prog_out and ed_out is not None and temp_out is not None:
                break

    data_out = data_iso or extrair_data_iso(h1) or extrair_data_iso((md or "")[:400]) or extrair_data_iso(stem, fallback=data_fallback)
    if not data_out:
        data_out = datetime.date.today().isoformat()
    prog_final = prog_out or "Programa Desconhecido"
    if temp_out is None or int(temp_out) <= 0:
        regra_t = config.obter_regra_temporada_programa(prog_final, data_ref=data_out)
        temp_out = int(regra_t["temporada_alvo"])
    return prog_final, ed_out, data_out, int(temp_out)


def _extrair_metadados_md(
    md: str,
    nome_arquivo: str = "",
    programa: str = "",
    edicao: int | None = None,
    data_iso: str | None = None,
    data_fallback: datetime.date | str | None = None,
) -> tuple[str, int | None, str]:
    prog, ed, dt_iso, _ = _extrair_metadados_md_completo(
        md,
        nome_arquivo=nome_arquivo,
        programa=programa,
        edicao=edicao,
        data_iso=data_iso,
        data_fallback=data_fallback,
    )
    return prog, ed, dt_iso


def _limpar_marcadores_imagem_memoria(texto: str) -> str:
    """Remove tags `[Descrição da Imagem: ...]`, `[Description of Image: ...]` etc. (inclusive truncadas)."""
    limpo = _RE_DESC_IMAGEM_MEMORIA.sub(" ", str(texto or ""))
    return re.sub(r"\s+", " ", limpo).strip()


def _remover_emojis_simbolos_soltos(texto: str) -> str:
    """Remove emojis e pictografos decorativos (ex.: `🖲`) mantendo pontuacao e acentuacao."""
    filtrado = []
    for ch in str(texto or ""):
        cp = ord(ch)
        cat = unicodedata.category(ch)
        if cp in (0xFE0E, 0xFE0F, 0x200D):
            continue
        # Remove simbolos graficos/pictograficos (So), preservando sinais monetarios/matematicos comuns.
        if cat == "So" and cp >= 0x2000:
            continue
        if 0x1F000 <= cp <= 0x1FAFF:
            continue
        filtrado.append(ch)
    return "".join(filtrado)


def sanitizar_snippet_memoria(texto: str) -> str:
    """Higieniza snippets para gravacao e injecao removendo tags visuais, emojis soltos e bullets/numeros orfaos."""
    s = _limpar_marcadores_imagem_memoria(texto)
    s = _remover_emojis_simbolos_soltos(s)
    # Remove prefixo de numero/bullet orfao no inicio de trecho (ex.: '48. Measles...', '- ~8,000...')
    s = re.sub(r"^\s*(?:[-*•▪▫▸►]+|\d{1,3}[.)](?=\s+\S))\s*", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _limpar_markdown_inline(texto: str) -> str:
    s = sanitizar_snippet_memoria(texto)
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
    """Extrai a 1ª frase factual completa (ou corte limpo terminado em `...`) sem sujar com tags de imagem/emojis."""
    limite_ef = (
        max(60, int(getattr(config, "MEMORIA_LIMITE_RESUMO_CHARS", LIMITE_RESUMO_CHARS)))
        if limite is None
        else max(40, int(limite))
    )
    sem_meta = _RE_BLOCKQUOTE_META.sub("", corpo or "")
    sem_meta = sanitizar_snippet_memoria(sem_meta) if "\n" not in sem_meta else _RE_DESC_IMAGEM_MEMORIA.sub("", sem_meta)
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

    bloco = sanitizar_snippet_memoria(" ".join(linhas_limpas).strip())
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


_CACHE_STOPLIST_CHAVE: tuple[str, ...] | None = None
_CACHE_STOPLIST_VALOR: frozenset[str] = frozenset()
_CACHE_BLOCKLIST_CHAVE: tuple[str, ...] | None = None
_CACHE_BLOCKLIST_VALOR: set[str] = set()


def _obter_stoplist_entidades_genericas() -> frozenset[str]:
    """Cacheia stoplist normalizada (frozenset hashável) para evitar milhões de `_normalizar_ascii`."""
    global _CACHE_STOPLIST_CHAVE, _CACHE_STOPLIST_VALOR
    raw = tuple(str(x) for x in (getattr(config, "MEMORIA_STOPLIST_ENTIDADES_GENERICAS", None) or ()))
    if raw == _CACHE_STOPLIST_CHAVE:
        return _CACHE_STOPLIST_VALOR
    extras = frozenset(_normalizar_ascii(x) for x in raw if _normalizar_ascii(x))
    _CACHE_STOPLIST_CHAVE = raw
    _CACHE_STOPLIST_VALOR = extras
    return extras


def _obter_blocklist_titulos_genericos() -> set[str]:
    """Cacheia blocklist de títulos pela tupla crua da config (compatível com monkeypatch em testes)."""
    global _CACHE_BLOCKLIST_CHAVE, _CACHE_BLOCKLIST_VALOR
    raw = tuple(str(x) for x in (getattr(config, "MEMORIA_BLOCKLIST_TITULOS_GENERICOS", None) or ()))
    if raw == _CACHE_BLOCKLIST_CHAVE:
        return _CACHE_BLOCKLIST_VALOR
    extras = {_normalizar_ascii(x) for x in raw if _normalizar_ascii(x)}
    valor = _BLOCKLIST_TITULOS_PADRAO | extras
    _CACHE_BLOCKLIST_CHAVE = raw
    _CACHE_BLOCKLIST_VALOR = valor
    return valor


def _titulo_eh_bloqueado_memoria(titulo: str) -> bool:
    """Bloqueia indexação e injeção em seções agregadoras/genéricas (ex.: One Big Number, Global Briefs)."""
    tit = (titulo or "").strip()
    if not tit:
        return True
    if _RE_SECAO_ESTRUTURAL.match(tit):
        return True
    tit_norm = _normalizar_ascii(re.sub(r"[*_`:]+", " ", tit))
    tit_norm = re.sub(r"\s+", " ", tit_norm).strip()
    bloqueados = _obter_blocklist_titulos_genericos()
    return tit_norm in bloqueados


_RE_BULLET_COTACAO_MERCADO = re.compile(
    r"^\s*[-*]\s+\*\*[^*]{1,50}:\*\*.*?(?:US\$|R\$|\$|[+-]?\d+(?:[.,]\d+)?%|\bpts\b|\bpontos\b)",
    re.I,
)


def _secao_bloqueada_para_callback(titulo: str, corpo: str = "") -> bool:
    """Bloqueia callbacks em seções rotineiras de fechamento de mercados e cotações."""
    try:
        tit_norm = _normalizar_ascii(titulo)
        if not tit_norm:
            return False
        bloqueados_cfg = getattr(config, "MEMORIA_SECOES_BLOQUEADAS_CALLBACK", ()) or ()
        for padrao in bloqueados_cfg:
            padrao_norm = _normalizar_ascii(str(padrao or ""))
            if padrao_norm and padrao_norm in tit_norm:
                return True
        if any(tok in tit_norm for tok in ("market", "mercado", "fechamento", "bolsa", "stocks", "oil prices", "commodities")):
            cotacoes = sum(1 for ln in (corpo or "").splitlines() if _RE_BULLET_COTACAO_MERCADO.match(ln))
            if cotacoes >= 2:
                return True
        return False
    except Exception as exc:
        logger.debug(f"[Memória] Falha ao checar bloqueio de seção ({exc}).")
        return False


@lru_cache(maxsize=8192)
def _termo_especifico_valido_cached(norm: str, stoplist_cfg: frozenset[str]) -> bool:
    """Valida especificidade do termo com cache por (termo_norm, stoplist) evitando re-splits repetidos."""
    if (
        not norm
        or norm in _STOPWORDS_ENTIDADE
        or norm in _TERMOS_GENERICOS_MEMORIA
        or norm in stoplist_cfg
    ):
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
        return (
            p not in _STOPWORDS_ENTIDADE
            and p not in _TERMOS_GENERICOS_MEMORIA
            and p not in stoplist_cfg
        )

    significativas = [
        p for p in palavras
        if (
            p not in _STOPWORDS_ENTIDADE
            and p not in _TERMOS_GENERICOS_MEMORIA
            and p not in stoplist_cfg
            and len(p) >= 2
        )
    ]
    return len(significativas) >= 1


def _termo_especifico_valido(termo: str) -> bool:
    norm = _normalizar_ascii(termo)
    stoplist_cfg = _obter_stoplist_entidades_genericas()
    return _termo_especifico_valido_cached(norm, stoplist_cfg)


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
    if _titulo_eh_bloqueado_memoria(titulo):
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
    temporada: int | None = None,
) -> list[dict[str, Any]]:
    """Extrai registros estruturados de cada seção ``##`` editorial de um Markdown."""
    prog, ed, dt_iso, temp = _extrair_metadados_md_completo(
        md,
        nome_arquivo=nome_arquivo,
        programa=programa,
        edicao=edicao,
        data_iso=data_iso,
        data_fallback=data_fallback,
        temporada=temporada,
    )
    temp_base = int(config.obter_regra_temporada_programa(prog, data_ref="2026-12-31")["temporada_base"])
    prefixo_temp_chave = f"t{temp}|" if temp > temp_base else ""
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
        chave_unica = f"{_normalizar_ascii(prog)}|{prefixo_temp_chave}{ed or 0}|{dt_iso}|{_normalizar_ascii(titulo)}"
        registros.append(
            {
                "chave_unica": chave_unica,
                "programa": prog,
                "temporada": temp,
                "edicao": ed,
                "data_iso": dt_iso,
                "titulo_secao": titulo,
                "entidades_chave": " | ".join(entidades),
                "resumo_1_linha": resumo,
                "arquivo_origem": str(nome_arquivo or ""),
            }
        )
    return registros


def extrair_itens_recentes_para_memoria(
    md: str,
    nome_arquivo: str = "",
    programa: str = "",
    edicao: int | None = None,
    data_iso: str | None = None,
    data_fallback: datetime.date | str | None = None,
    temporada: int | None = None,
) -> list[dict[str, Any]]:
    """Extrai bullets individuais de Giro/Notas para compor o índice anti-requentamento sem poluir callbacks FTS5."""
    prog, ed, dt_iso, temp = _extrair_metadados_md_completo(
        md,
        nome_arquivo=nome_arquivo,
        programa=programa,
        edicao=edicao,
        data_iso=data_iso,
        data_fallback=data_fallback,
        temporada=temporada,
    )
    temp_base = int(config.obter_regra_temporada_programa(prog, data_ref="2026-12-31")["temporada_base"])
    prefixo_temp_chave = f"t{temp}|" if temp > temp_base else ""
    _, secoes = dividir_secoes(md or "")
    itens: list[dict[str, Any]] = []
    vistas: set[str] = set()
    for sec in secoes:
        tit = (sec.get("titulo") or "").strip()
        if not tit:
            continue
        eh_bloco_notas = bool(
            re.match(
                r"^(?:giro|tour\s+de\s+manchetes|quick\s+picks?|quick\s+takes?|tiros\s+r[áa]pidos|"
                r"notas\s+(?:curtas|r[áa]pidas)|global\s+briefs|news\s+briefs|tecnologia|neg[óo]cios|"
                r"agro\s+e\s+geral|ia\s+por\s+a[íi])\b",
                tit,
                re.I,
            )
        )
        for ln in (sec.get("linhas") or [])[1:]:
            if not re.match(r"^\s*[-*•]\s+", ln):
                continue
            item_txt = re.sub(r"^\s*[-*•]\s+", "", ln).strip()
            if len(item_txt) < 28:
                continue
            m_suj = re.match(r"^\*\*([^:*\n]{2,60}):\*\*\s*(.*)$", item_txt)
            if not eh_bloco_notas and not m_suj:
                continue
            if m_suj:
                suj = m_suj.group(1).strip()
                corpo_b = m_suj.group(2).strip()
            else:
                suj = item_txt[:80].strip()
                corpo_b = item_txt
            chave_u = f"bullet::{_normalizar_ascii(prog)}|{prefixo_temp_chave}{dt_iso}|{ed or 0}|{_normalizar_ascii(suj)[:60]}|{_normalizar_ascii(corpo_b)[:60]}"
            if chave_u in vistas:
                continue
            vistas.add(chave_u)
            ents = extrair_entidades_chave(suj, corpo_b)
            itens.append({
                "chave_unica": chave_u,
                "programa": prog,
                "temporada": temp,
                "edicao": ed,
                "data_iso": dt_iso,
                "tipo": "bullet",
                "titulo_ou_sujeito": suj,
                "entidades_chave": "|".join(ents),
                "texto_resumo": f"{suj}: {corpo_b}" if m_suj else item_txt,
            })
    return itens


def indexar_markdown_memoria(
    md: str,
    nome_arquivo: str = "",
    programa: str = "",
    edicao: int | None = None,
    data_iso: str | None = None,
    data_fallback: datetime.date | str | None = None,
    caminho_db: Path | str | None = None,
) -> dict[str, int]:
    """Indexa de forma idempotente seções ``##`` e bullets recentes de um Markdown em ``memoria_editorial.db``."""
    registros = extrair_secoes_para_memoria(
        md,
        nome_arquivo=nome_arquivo,
        programa=programa,
        edicao=edicao,
        data_iso=data_iso,
        data_fallback=data_fallback,
    )
    bullets_recentes = extrair_itens_recentes_para_memoria(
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
                    chave_unica, programa, temporada, edicao, data_iso, titulo_secao,
                    entidades_chave, resumo_1_linha, arquivo_origem, indexado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chave_unica) DO UPDATE SET
                    temporada = excluded.temporada,
                    entidades_chave = excluded.entidades_chave,
                    resumo_1_linha = excluded.resumo_1_linha,
                    arquivo_origem = excluded.arquivo_origem,
                    indexado_em = excluded.indexado_em
                """,
                (
                    r["chave_unica"],
                    r["programa"],
                    int(r.get("temporada") or 0),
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

        # Persiste bullets do Giro separadamente para bloquear requentamentos D-1/D-2 sem contaminar callbacks.
        if bullets_recentes:
            for b in bullets_recentes:
                conn.execute(
                    """
                    INSERT INTO itens_recentes_memoria (
                        chave_unica, programa, temporada, edicao, data_iso, tipo,
                        titulo_ou_sujeito, entidades_chave, texto_resumo, indexado_em
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(chave_unica) DO UPDATE SET
                        temporada = excluded.temporada,
                        entidades_chave = excluded.entidades_chave,
                        texto_resumo = excluded.texto_resumo,
                        indexado_em = excluded.indexado_em
                    """,
                    (
                        b["chave_unica"],
                        b["programa"],
                        int(b.get("temporada") or 0),
                        b["edicao"],
                        b["data_iso"],
                        b["tipo"],
                        b["titulo_ou_sujeito"],
                        b["entidades_chave"],
                        b["texto_resumo"],
                        agora_iso,
                    ),
                )

        total_banco = conn.execute("SELECT COUNT(*) FROM secoes_memoria").fetchone()[0]
    return {
        "secoes_processadas": len(registros),
        "bullets_indexados": len(bullets_recentes),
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


_TERMOS_CONTEXTO_ESPORTIVO_IRRELEVANTES = {
    "copa", "titulo", "titulos", "campeonato", "torneio", "competicao",
    "partida", "partidas", "disputa", "confronto", "confrontos", "duelo",
    "selecao", "brasileiro", "brasileira", "brasileiros", "brasileiras",
    "vitoria", "derrota", "empate", "vence", "vencem", "perde", "empata",
    "avanca", "estreia", "classificacao", "campanha", "temporada", "rodada",
    "turno", "fase", "grupos", "mata", "semifinal", "quartas", "oitavas",
    "decisao", "ex-atleta", "atleta", "jogador", "jogadora", "tecnico",
    "contrato", "contrata", "contratacao", "reforco", "elenco", "campo",
    "gramado", "torcida", "torcedor", "torcedores", "edicao", "clube",
    "clubes", "time", "times", "equipe", "jogo", "jogos", "futebol",
    "apos", "sobre", "contra", "entre", "ano", "anos", "mes", "dia",
}
_COMPETICOES_COMPOSTAS_ESPORTIVAS = (
    "copa do brasil", "copa do mundo", "copa america", "copa libertadores",
    "copa sul-americana", "copa sul americana", "copa rio", "champions league",
    "premier league", "europa league", "conference league", "nations league",
    "liga dos campeoes", "serie a", "serie b", "world cup", "pan-americano",
    "wtt finals", "supercopa do brasil", "recopa sul-americana",
)


def _obter_entidades_esportivas_recorrentes() -> set[str]:
    """Consolida clubes e seleções recorrentes a partir de `config.json` (zero hardcoding isolado)."""
    futebol_cfg = getattr(config, "FUTEBOL", None) or {}
    bruto = (
        list(getattr(config, "MEMORIA_ENTIDADES_ESPORTIVAS_RECORRENTES", None) or ())
        + list(futebol_cfg.get("clubes_destaque") or ())
        + list(futebol_cfg.get("selecoes_destaque") or ())
    )
    saida: set[str] = set()
    for item in bruto:
        norm = _normalizar_ascii(str(item or "")).strip()
        if norm:
            saida.add(norm)
    return saida


def _matches_apenas_entidade_esportiva_recorrente(matches_especificos: set[str]) -> set[str]:
    """Se todos os matches forem 1 único clube/seleção recorrente, retorna os tokens a excluir."""
    if not matches_especificos:
        return set()
    recorrentes = _obter_entidades_esportivas_recorrentes()
    if not recorrentes:
        return set()
    canon_encontrados: set[str] = set()
    tokens_excl: set[str] = set()
    for m in matches_especificos:
        limpo = re.sub(r"^(?:(?:a|o|as|os|the)\s+)?(?:clube|time)\s+(?:do|da|de\s+)?", "", m).strip()
        limpo = re.sub(r"^(?:a|o|as|os|the)\s+", "", limpo).strip()
        cand_hit = m if m in recorrentes else (limpo if limpo in recorrentes else "")
        if not cand_hit:
            palavras_m = [p for p in re.split(r"[\s/:-]+", limpo or m) if p]
            correspondente = next(
                (r for r in recorrentes if len(palavras_m) == 1 and palavras_m[0] in re.split(r"[\s/:-]+", r)),
                "",
            )
            if not correspondente:
                return set()
            cand_hit = correspondente
        canon_encontrados.add(cand_hit)
        tokens_excl.add(cand_hit)
        tokens_excl.update(p for p in re.split(r"[\s/:-]+", cand_hit) if p)
        tokens_excl.update(p for p in re.split(r"[\s/:-]+", m) if p)
    # Colapsa aliases que são subconjunto de outro mais completo (ex.: 'selecao' dentro de 'selecao brasileira').
    canon_raiz = {
        c for c in canon_encontrados
        if not any(
            outro != c and set(re.split(r"[\s/:-]+", c)).issubset(set(re.split(r"[\s/:-]+", outro)))
            for outro in canon_encontrados
        )
    }
    return tokens_excl if len(canon_raiz) == 1 else set()


def _extrair_termos_contexto_esportivo(texto: str, tokens_excluir: set[str]) -> set[str]:
    """Extrai termos temáticos, competições e pessoas fora do clube/seleção recorrente e stoplists."""
    norm = _normalizar_ascii(texto)
    if not norm:
        return set()
    termos: set[str] = set()
    # Preserva nomes compostos de competições antes de descartar palavras genéricas como 'copa'/'brasil'.
    for comp in _COMPETICOES_COMPOSTAS_ESPORTIVAS:
        if re.search(rf"(?<!\w){re.escape(comp)}(?!\w)", norm):
            termos.add(comp.replace(" ", "_"))
    stop_cfg = _obter_stoplist_entidades_genericas()
    amplos = _obter_marcas_termos_amplos()
    neutros = (
        tokens_excluir
        | _STOPWORDS_ENTIDADE
        | _TERMOS_GENERICOS_MEMORIA
        | _TERMOS_CONTEXTO_ESPORTIVO_IRRELEVANTES
        | stop_cfg
        | amplos
    )
    for tok in re.findall(r"[a-z0-9-]+", norm):
        if len(tok) < 3 or tok.isdigit() or tok in neutros:
            continue
        termos.add(tok)
    return termos


def _inferir_idioma_programa(programa: str = "", idioma: str | None = None) -> str:
    """Resolve idioma editorial ('pt' ou 'en') a partir de parametro explicito ou config.PREFIXOS_INGLES."""
    if idioma in ("pt", "en"):
        return idioma
    prog_norm = _normalizar_ascii(programa)
    if not prog_norm:
        return "pt"
    prefixos_en = {_normalizar_ascii(p) for p in (getattr(config, "PREFIXOS_INGLES", None) or ()) if p}
    mapa = getattr(config, "MAPEAMENTO_PREFIXOS", None) or {}
    for pref, titulo in mapa.items():
        if _normalizar_ascii(pref) in prefixos_en and _normalizar_ascii(titulo) == prog_norm:
            return "en"
    if "out of order dispatch" in prog_norm or prog_norm in prefixos_en:
        return "en"
    return "pt"


def _eh_marca_ou_termo_amplo(termo: str) -> bool:
    """Retorna True se o termo for apenas marca ampla, SO ou categoria genérica (insuficiente sozinho)."""
    norm = _normalizar_ascii(termo)
    if not norm:
        return True
    amplos = _obter_marcas_termos_amplos()
    stop_cfg = _obter_stoplist_entidades_genericas()
    if norm in amplos or norm in _TERMOS_GENERICOS_MEMORIA or norm in _STOPWORDS_ENTIDADE or norm in stop_cfg:
        return True
    palavras = [p for p in re.split(r"[\s/:-]+", norm) if p]
    if not palavras:
        return True
    nao_numericas = [p for p in palavras if not p.isdigit()]
    if not nao_numericas:
        return True
    neutros = amplos | _TERMOS_GENERICOS_MEMORIA | _STOPWORDS_ENTIDADE | stop_cfg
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


def _extrair_lead_limpo(corpo: str, limite_chars: int = 320) -> str:
    sem_meta = _RE_BLOCKQUOTE_META.sub(" ", str(corpo or ""))
    partes: list[str] = []
    for ln in sem_meta.splitlines():
        s = ln.strip()
        if not s or s == "---" or s.startswith("#") or s.startswith(">"):
            continue
        s = sanitizar_snippet_memoria(s)
        if s:
            partes.append(s)
        if len(" ".join(partes)) >= limite_chars:
            break
    return " ".join(partes)[:limite_chars]


def _pontuar_correspondencia(
    entidades_consulta: list[str],
    candidato: sqlite3.Row,
    titulo_consulta: str = "",
    programa_atual: str = "",
    corpo_consulta: str = "",
) -> float:
    titulo_cand_raw = str(candidato["titulo_secao"] or "")
    if _titulo_eh_bloqueado_memoria(titulo_consulta) or _titulo_eh_bloqueado_memoria(titulo_cand_raw):
        return 0.0

    titulo_cand_norm = _normalizar_ascii(titulo_cand_raw)
    ent_cand_lista = [e.strip() for e in str(candidato["entidades_chave"] or "").split("|") if e.strip()]
    ent_cand_norm = {_normalizar_ascii(e) for e in ent_cand_lista}
    resumo_cand_norm = _normalizar_ascii(candidato["resumo_1_linha"])
    alvo_principal = f"{titulo_cand_norm} {' '.join(ent_cand_norm)}"

    tokens_cand_principais = _tokens_especificos(ent_cand_lista + [titulo_cand_raw])
    tokens_tit_cand = {t for t in _tokens_especificos([titulo_cand_raw]) if not _eh_marca_ou_termo_amplo(t)}
    tokens_tit_cons = {t for t in _tokens_especificos([titulo_consulta]) if not _eh_marca_ou_termo_amplo(t)} if titulo_consulta else set()
    tem_token_comum_titulo = bool(tokens_tit_cand & tokens_tit_cons) if titulo_consulta else True

    prog_atual_norm = _normalizar_ascii(programa_atual)
    prog_cand_norm = _normalizar_ascii(candidato["programa"] or "")
    eh_cross = bool(prog_atual_norm and prog_cand_norm and prog_atual_norm != prog_cand_norm)

    # Restringe a comparacao a manchete + lead (evita que uma mencao tardia no corpo dispare callback desconexo).
    lead_consulta = _extrair_lead_limpo(corpo_consulta, limite_chars=320) if corpo_consulta else ""
    ents_tit_lead = extrair_entidades_chave(titulo_consulta, lead_consulta) if (titulo_consulta or lead_consulta) else entidades_consulta
    if not ents_tit_lead:
        ents_tit_lead = entidades_consulta

    ents_manchete_atual = extrair_entidades_chave(titulo_consulta, "") if titulo_consulta else []
    tokens_manchete_atual = {
        t
        for t in (_tokens_especificos(ents_manchete_atual) | tokens_tit_cons)
        if _termo_especifico_valido(t) and not _eh_marca_ou_termo_amplo(t)
    }
    tokens_tit_lead_atual = {
        t
        for t in (_tokens_especificos(ents_tit_lead) | tokens_tit_cons)
        if _termo_especifico_valido(t) and not _eh_marca_ou_termo_amplo(t)
    }
    tokens_cand_especificos = {
        t
        for t in (tokens_cand_principais | tokens_tit_cand)
        if _termo_especifico_valido(t) and not _eh_marca_ou_termo_amplo(t)
    }
    frases_manchete_atual = {
        _normalizar_ascii(e)
        for e in ents_manchete_atual
        if _termo_especifico_valido(e) and not _eh_marca_ou_termo_amplo(e)
    }

    score = 0.0
    vistos_match: set[str] = set()
    matches_especificos: set[str] = set()
    matches_manchete_atual: set[str] = set()
    matches_tit_cand: set[str] = set()
    tit_cons_norm = _normalizar_ascii(titulo_consulta)

    # Quando temos corpo_consulta, prioriza apenas entidades realmente presentes na manchete + lead.
    ents_avaliar = ents_tit_lead if corpo_consulta else entidades_consulta

    for ent in ents_avaliar:
        norm = _normalizar_ascii(ent)
        if not norm or norm in vistos_match or not _termo_especifico_valido(ent):
            continue
        eh_amplo = _eh_marca_ou_termo_amplo(ent)
        if eh_amplo:
            continue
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
        no_tit_cand = bool(re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", titulo_cand_norm))
        if eh_frase:
            if na_manchete_atual and no_tit_cand:
                score += 8.5
                vistos_match.add(norm)
                matches_especificos.add(norm)
                matches_manchete_atual.add(norm)
                matches_tit_cand.add(norm)
                continue
            if re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", alvo_principal):
                score += 6.0 if na_manchete_atual else 4.5
                vistos_match.add(norm)
                matches_especificos.add(norm)
                if na_manchete_atual:
                    matches_manchete_atual.add(norm)
                if no_tit_cand:
                    matches_tit_cand.add(norm)
                continue
            if re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", resumo_cand_norm):
                score += 3.5 if na_manchete_atual else 2.5
                vistos_match.add(norm)
                matches_especificos.add(norm)
                if na_manchete_atual:
                    matches_manchete_atual.add(norm)
                continue
        else:
            no_tit_ambos = bool(
                titulo_consulta
                and (norm in tokens_tit_cons or re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", tit_cons_norm))
                and (norm in tokens_tit_cand or no_tit_cand)
            )
            if no_tit_ambos:
                score += 7.0
                vistos_match.add(norm)
                matches_especificos.add(norm)
                matches_manchete_atual.add(norm)
                matches_tit_cand.add(norm)
                continue
            if norm in ent_cand_norm or norm in tokens_cand_principais or no_tit_cand:
                score += 3.0 if na_manchete_atual else 2.2
                vistos_match.add(norm)
                matches_especificos.add(norm)
                if na_manchete_atual:
                    matches_manchete_atual.add(norm)
                if no_tit_cand:
                    matches_tit_cand.add(norm)
                continue
            if re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", resumo_cand_norm):
                score += 1.5 if na_manchete_atual else 1.0
                vistos_match.add(norm)
                matches_especificos.add(norm)
                if na_manchete_atual:
                    matches_manchete_atual.add(norm)

    if not matches_especificos:
        return 0.0

    # Trava dupla de relevancia: exige >= 1 entidade propria no titulo candidato+manchete atual OU >= 2 termos raros em comum.
    tokens_raros_comuns = tokens_tit_lead_atual & tokens_cand_especificos
    tem_entidade_comum_manchetes = bool((tokens_tit_cons & tokens_tit_cand) or (matches_manchete_atual & matches_tit_cand))
    if not tem_entidade_comum_manchetes and len(tokens_raros_comuns) < 2:
        return 0.0

    # Evita falso positivo por uma unica instituicao generica/hospital em pautas opostas (ex.: 'Einstein' em CUTIS-AI vs ataque hacker).
    if len(matches_especificos) == 1:
        unico_match = next(iter(matches_especificos))
        eh_unico_token = len([p for p in re.split(r"[\s/:-]+", unico_match) if p]) == 1
        tokens_cand_extras = {t for t in tokens_tit_cand if t not in tokens_tit_lead_atual}
        if eh_cross and eh_unico_token and len(tokens_cand_extras) >= 3:
            return 0.0

    # Quando a única interseção é um clube ou seleção recorrente isolada (ex.: Palmeiras ou Seleção Brasileira),
    # exige ao menos 1 termo compartilhado de assunto/competição/pessoa em título+lead para evitar callbacks soltos.
    excl_esportiva = _matches_apenas_entidade_esportiva_recorrente(matches_especificos)
    if excl_esportiva:
        ctx_atual = _extrair_termos_contexto_esportivo(
            f"{titulo_consulta} {lead_consulta} {' '.join(ents_avaliar)}",
            excl_esportiva,
        )
        ctx_cand = _extrair_termos_contexto_esportivo(
            f"{titulo_cand_raw} {candidato['resumo_1_linha']} {' '.join(ent_cand_lista)}",
            excl_esportiva,
        )
        if not (ctx_atual & ctx_cand):
            return 0.0

    exigir_manchete_cross = bool(getattr(config, "MEMORIA_EXIGIR_ENTIDADE_MANCHETE_CROSS", True))
    exigir_manchete_mesmo = bool(getattr(config, "MEMORIA_EXIGIR_ENTIDADE_MANCHETE_MESMO", True))
    if titulo_consulta and ((eh_cross and exigir_manchete_cross) or (not eh_cross and exigir_manchete_mesmo)):
        sobreposicao_manchete = bool(
            (tokens_manchete_atual & tokens_cand_especificos)
            or matches_manchete_atual
        )
        if not sobreposicao_manchete:
            return 0.0

    score_min_mesmo = float(getattr(config, "MEMORIA_SCORE_MINIMO_MESMO_PROGRAMA", SCORE_MINIMO_CALLBACK))
    score_min_cross = float(getattr(config, "MEMORIA_SCORE_MINIMO_CROSS_PROGRAMA", 7.0))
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


def _texto_tem_sinal_pt_para_en(texto: str) -> bool:
    """Garante que episodios em ingles nao recebam snippets antigos gravados em portugues."""
    s = str(texto or "")
    if not s:
        return False
    if re.search(r"[ãõçáéíóúâêôà]|(?:mem[óo]ria\s+central|assunto\s+j[áa]\s+comentado)", s, re.I):
        return True
    low_words = set(re.findall(r"\b[a-z]{2,}\b", s.lower()))
    pt_markers = {"nao", "para", "pela", "pelo", "com", "sobre", "apenas", "durante", "apos", "entre", "ainda", "segundo"}
    return len(low_words & pt_markers) >= 2


def buscar_candidatos_callback_secao(
    titulo_secao: str,
    corpo_secao: str,
    programa_atual: str = "",
    edicao_atual: int | None = None,
    data_atual_iso: str | None = None,
    caminho_db: Path | str | None = None,
    chaves_ja_usadas: set[str] | None = None,
    idioma: str | None = None,
    max_candidatos: int = 2,
) -> list[tuple[dict[str, Any], float]]:
    """Busca no FTS5 até `max_candidatos` registros históricos relevantes (>= 1 dia atrás)."""
    alvo_db = _caminho_efetivo(caminho_db)
    limite = max(1, int(max_candidatos or 1))
    if (
        not alvo_db.exists()
        or _secao_bloqueada_para_callback(titulo_secao, corpo_secao)
        or not _eh_secao_indexavel(titulo_secao, corpo_secao)
    ):
        return []

    idioma_ef = _inferir_idioma_programa(programa_atual, idioma=idioma)
    lead = _extrair_lead_limpo(corpo_secao, limite_chars=360)
    entidades = extrair_entidades_chave(titulo_secao, lead or corpo_secao)
    query_fts = _montar_query_fts5(entidades)
    if not query_fts:
        return []

    data_ref = data_atual_iso or datetime.date.today().isoformat()
    max_idade_dias = max(1, int(getattr(config, "MEMORIA_MAX_IDADE_DIAS_CALLBACK", 180) or 180))
    prog_norm = _normalizar_ascii(programa_atual)
    usadas = chaves_ja_usadas or set()

    with _abrir_conexao(alvo_db) as conn:
        try:
            linhas = conn.execute(
                """
                SELECT m.id, m.chave_unica, m.programa, m.temporada, m.edicao, m.data_iso,
                       m.titulo_secao, m.entidades_chave, m.resumo_1_linha,
                       bm25(secoes_memoria_fts, 0.5, 3.0, 4.0, 1.0) AS rank
                FROM secoes_memoria_fts
                JOIN secoes_memoria m ON m.id = secoes_memoria_fts.rowid
                WHERE secoes_memoria_fts MATCH ?
                  AND julianday(?) - julianday(m.data_iso) >= 1.0
                  AND julianday(?) - julianday(m.data_iso) <= ?
                ORDER BY rank ASC, m.data_iso DESC, COALESCE(m.temporada, 0) DESC, COALESCE(m.edicao, 0) DESC
                LIMIT 15
                """,
                (query_fts, data_ref, data_ref, float(max_idade_dias)),
            ).fetchall()
        except sqlite3.Error as exc:
            logger.debug(f"[Memória] Consulta FTS5 ignorada ({exc}).")
            return []

    try:
        dt_ref = datetime.date.fromisoformat(str(data_ref)[:10])
    except ValueError:
        dt_ref = datetime.date.today()

    ranqueados: list[tuple[tuple[float, int, str], dict[str, Any]]] = []
    chaves_vistas: set[str] = set()
    for row in linhas:
        chave_u = str(row["chave_unica"] or "")
        if chave_u in usadas or chave_u in chaves_vistas:
            continue
        # Por quê: além da cláusula SQL, validamos a idade em Python para blindar datas malformadas e impedir callbacks de anos anteriores.
        try:
            dt_mem = datetime.date.fromisoformat(str(row["data_iso"] or "")[:10])
            idade_dias = (dt_ref - dt_mem).days
        except ValueError:
            continue
        if idade_dias < 1 or idade_dias > max_idade_dias:
            continue
        if _titulo_eh_bloqueado_memoria(row["titulo_secao"]):
            continue
        temp_atual_ref = int(
            config.obter_regra_temporada_programa(programa_atual, data_ref=data_ref)["temporada_alvo"]
        ) if programa_atual else 0
        if (
            prog_norm
            and edicao_atual is not None
            and _normalizar_ascii(row["programa"]) == prog_norm
            and row["edicao"] == edicao_atual
            and (not temp_atual_ref or int(row["temporada"] or 0) == temp_atual_ref)
        ):
            continue
        if idioma_ef == "en":
            if _inferir_idioma_programa(row["programa"]) != "en":
                continue
            if _texto_tem_sinal_pt_para_en(f"{row['titulo_secao']} {row['resumo_1_linha']}"):
                continue
        else:
            # Por quê: The Out of Order Dispatch atende audiência distinta em inglês e nunca deve vazar callbacks para PT-BR.
            if _inferir_idioma_programa(row["programa"]) == "en":
                continue
        score = _pontuar_correspondencia(
            entidades,
            row,
            titulo_consulta=titulo_secao,
            programa_atual=programa_atual,
            corpo_consulta=corpo_secao,
        )
        if score <= 0.0:
            continue
        eh_mesmo_prog = 1 if (prog_norm and _normalizar_ascii(row["programa"]) == prog_norm) else 0
        chave_ord = (round(score, 2), eh_mesmo_prog, str(row["data_iso"]))
        chaves_vistas.add(chave_u)
        ranqueados.append((chave_ord, dict(row)))

    ranqueados.sort(key=lambda item: item[0], reverse=True)
    return [(reg, chave_ord[0]) for chave_ord, reg in ranqueados[:limite]]


def buscar_callback_secao(
    titulo_secao: str,
    corpo_secao: str,
    programa_atual: str = "",
    edicao_atual: int | None = None,
    data_atual_iso: str | None = None,
    caminho_db: Path | str | None = None,
    chaves_ja_usadas: set[str] | None = None,
    idioma: str | None = None,
) -> tuple[dict[str, Any] | None, float]:
    """Busca no FTS5 o melhor registro histórico (>= 1 dia atrás) respeitando blocklist, trava dupla e idioma."""
    candidatos = buscar_candidatos_callback_secao(
        titulo_secao=titulo_secao,
        corpo_secao=corpo_secao,
        programa_atual=programa_atual,
        edicao_atual=edicao_atual,
        data_atual_iso=data_atual_iso,
        caminho_db=caminho_db,
        chaves_ja_usadas=chaves_ja_usadas,
        idioma=idioma,
        max_candidatos=1,
    )
    if not candidatos:
        return None, 0.0
    return candidatos[0]


_MESES_EN_CURTOS = (
    "", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)


_RE_RETORNO_CARGO_MEMORIA = re.compile(
    r"\b(?:voltou|retornou|retorno|reassumiu|retomou|recontratad[oa]|desistiu\s+d[aeo]\s+(?:ren[úu]ncia|sa[íi]da)|"
    r"ex-ceo|former\s+ceo|ap[óo]s\s+(?:renunciar|deixar|sair)|despite\s+stepping\s+down|returned\s+as)\b",
    re.I,
)


def _compilar_padroes_contradicao_memoria(lista_padroes: list[str] | None) -> list[re.Pattern[str]]:
    """Compila regexes configuráveis de conflito de status evitando quebra por padrão inválido."""
    compilados: list[re.Pattern[str]] = []
    for padrao in (lista_padroes or []):
        if not padrao or not str(padrao).strip():
            continue
        try:
            compilados.append(re.compile(str(padrao), re.I))
        except re.error as exc:
            logger.warning(f"Regex inválida em memoria_editorial ({padrao}): {exc}")
    return compilados


def _extrair_nomes_proprios_conflito(texto: str) -> set[str]:
    """Extrai nomes próprios completos ou tokens distintivos para cruzar sujeito entre memória e seção."""
    nomes: set[str] = set()
    for m in re.finditer(r"\b([A-ZÀ-Ý][a-zà-ÿ]{2,}(?:\s+(?:de|da|do|dos|das|von|van)?\s*[A-ZÀ-Ý][a-zà-ÿ]{2,})+)\b", str(texto or "")):
        cand = _normalizar_ascii(re.sub(r"\s+", " ", m.group(1)).strip()).lower()
        if cand:
            nomes.add(cand)
    return nomes


def detectar_contradicao_memoria_secao(
    texto_secao: str,
    texto_memoria: str,
    titulo_secao: str = "",
    titulo_memoria: str = "",
) -> str | None:
    """Detecta conflito factual entre memória de saída/demissão/óbito e seção atual em cargo ativo."""
    try:
        bloco_sec = f"{titulo_secao or ''}\n{texto_secao or ''}".strip()
        bloco_mem = f"{titulo_memoria or ''}\n{texto_memoria or ''}".strip()
        if not bloco_sec or not bloco_mem:
            return None

        padroes_saida = _compilar_padroes_contradicao_memoria(
            getattr(config, "MEMORIA_PADROES_CONFLITO_SAIDA", None)
        )
        padroes_ativo = _compilar_padroes_contradicao_memoria(
            getattr(config, "MEMORIA_PADROES_CONFLITO_ATIVO", None)
        )
        if not padroes_saida or not padroes_ativo:
            return None

        # Se a seção atual já menciona transição cronológica, retorno ao cargo ou saída, não bloqueia.
        if _RE_RETORNO_CARGO_MEMORIA.search(bloco_sec):
            return None
        if any(rx.search(bloco_sec) for rx in padroes_saida):
            return None

        frases_mem = [f.strip() for f in re.split(r"(?<=[.!?\n])\s+", bloco_mem) if f.strip()]
        frases_sec = [f.strip() for f in re.split(r"(?<=[.!?\n])\s+", bloco_sec) if f.strip()]

        frases_mem_saida = [f for f in frases_mem if any(rx.search(f) for rx in padroes_saida)]
        frases_sec_ativo = [f for f in frases_sec if any(rx.search(f) for rx in padroes_ativo)]
        if not frases_mem_saida or not frases_sec_ativo:
            return None

        nomes_mem = _extrair_nomes_proprios_conflito("\n".join(frases_mem_saida))
        nomes_sec = _extrair_nomes_proprios_conflito("\n".join(frases_sec_ativo))
        nomes_comuns = nomes_mem & nomes_sec

        # Fallback por entidades específicas indexáveis caso o nome completo esteja abreviado em uma das frases.
        ents_mem = _tokens_especificos(extrair_entidades_chave(titulo_memoria, "\n".join(frases_mem_saida)))
        ents_sec = _tokens_especificos(extrair_entidades_chave(titulo_secao, "\n".join(frases_sec_ativo)))
        ents_comuns = ents_mem & ents_sec

        if not nomes_comuns and not ents_comuns:
            return None

        sujeitos = sorted(nomes_comuns or ents_comuns)[:3]
        alvo_saida = next((rx.pattern for rx in padroes_saida if rx.search(frases_mem_saida[0])), "saida")
        alvo_ativo = next((rx.pattern for rx in padroes_ativo if rx.search(frases_sec_ativo[0])), "cargo_ativo")
        return f"conflito de status para {', '.join(sujeitos)} (memória='{alvo_saida}' vs. atual='{alvo_ativo}')"
    except Exception as exc:
        logger.warning(f"Erro ao checar contradição de memória (fail-open): {exc}")
        return None


def formatar_callback_memoria(registro: dict[str, Any], idioma: str | None = None) -> str:
    """Formata o blockquote padronizado e localizado (`pt` ou `en`) sem lixo visual nem cauda decepada."""
    programa = str(registro.get("programa") or "Programa").strip()
    idioma_ef = _inferir_idioma_programa(programa, idioma=idioma)
    edicao = registro.get("edicao")
    ed_str = f" #{int(edicao)}" if edicao is not None else ""
    data_iso = str(registro.get("data_iso") or "")
    try:
        dt_obj = datetime.date.fromisoformat(data_iso[:10])
        dt_br = dt_obj.strftime("%d/%m/%Y")
        dt_en = f"{_MESES_EN_CURTOS[dt_obj.month]} {dt_obj.day}, {dt_obj.year}"
    except Exception:
        dt_br = data_iso or "data anterior"
        dt_en = data_iso or "previous edition"
    resumo_bruto = sanitizar_snippet_memoria(str(registro.get("resumo_1_linha") or ""))
    if not resumo_bruto:
        resumo_bruto = sanitizar_snippet_memoria(str(registro.get("titulo_secao") or ""))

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
    if idioma_ef == "en":
        if edicao is not None:
            tpl_en = str(
                getattr(config, "MEMORIA_FORMATO_CALLBACK_EN", "")
                or "> *Previously on edition{edicao_str} ({data_en}): {texto}*"
            )
            return tpl_en.format(programa=programa, edicao_str=ed_str, data_en=dt_en, texto=texto_final)
        tpl_en_sem = str(
            getattr(config, "MEMORIA_FORMATO_CALLBACK_EN_SEM_EDICAO", "")
            or "> *Previously on {programa} ({data_en}): {texto}*"
        )
        return tpl_en_sem.format(programa=programa, edicao_str="", data_en=dt_en, texto=texto_final)
    tpl_pt = str(
        getattr(config, "MEMORIA_FORMATO_CALLBACK_PT", "")
        or "> *Contexto anterior ({programa}{edicao_str}, {data_br}): {texto}*"
    )
    return tpl_pt.format(programa=programa, edicao_str=ed_str, data_br=dt_br, texto=texto_final)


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
                SELECT programa, temporada, edicao, data_iso, titulo_secao, entidades_chave, resumo_1_linha
                FROM secoes_memoria
                ORDER BY data_iso DESC, COALESCE(temporada, 0) DESC, COALESCE(edicao, 0) DESC, id DESC
                """
            ).fetchall()
    except sqlite3.Error as exc:
        logger.debug(f"[Memória] Consulta últimos episódios ignorada ({exc}).")
        return []

    episodios_vistos: list[tuple[str, int, int | None]] = []
    selecionadas: list[dict[str, Any]] = []
    for row in rows:
        if _normalizar_ascii(row["programa"]) != prog_norm:
            continue
        if edicao_excluir is not None and row["edicao"] == edicao_excluir:
            continue
        chave_ep = (str(row["data_iso"]), int(row["temporada"] or 0), row["edicao"])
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


def obter_itens_recentes_programa(
    programa: str,
    dias: int | None = None,
    edicao_excluir: int | None = None,
    caminho_db: Path | str | None = None,
    data_referencia: str | datetime.date | None = None,
) -> list[dict[str, Any]]:
    """Retorna seções e bullets dos últimos `dias` do mesmo programa para barrar requentamento sem novidades."""
    alvo_db = _caminho_efetivo(caminho_db)
    prog_norm = _normalizar_ascii(programa)
    if not prog_norm or not alvo_db.exists():
        return []
    dias_ef = max(1, int(dias if dias is not None else getattr(config, "MEMORIA_ANTIREQUENTAMENTO_DIAS", 3)))
    if isinstance(data_referencia, datetime.date):
        ref_dt = data_referencia
    elif isinstance(data_referencia, str) and re.match(r"^\d{4}-\d{2}-\d{2}", data_referencia.strip()):
        ref_dt = datetime.date.fromisoformat(data_referencia.strip()[:10])
    else:
        ref_dt = datetime.date.today()
    data_min = (ref_dt - datetime.timedelta(days=dias_ef)).isoformat()

    saida: list[dict[str, Any]] = []
    try:
        with _abrir_conexao(alvo_db) as conn:
            sec_rows = conn.execute(
                """
                SELECT programa, temporada, edicao, data_iso, titulo_secao, entidades_chave, resumo_1_linha
                FROM secoes_memoria
                WHERE data_iso >= ?
                ORDER BY data_iso DESC, COALESCE(temporada, 0) DESC, COALESCE(edicao, 0) DESC, id DESC
                """,
                (data_min,),
            ).fetchall()
            bul_rows = conn.execute(
                """
                SELECT programa, temporada, edicao, data_iso, titulo_ou_sujeito, entidades_chave, texto_resumo
                FROM itens_recentes_memoria
                WHERE data_iso >= ?
                ORDER BY data_iso DESC, COALESCE(temporada, 0) DESC, COALESCE(edicao, 0) DESC, id DESC
                """,
                (data_min,),
            ).fetchall()
    except sqlite3.Error as exc:
        logger.debug(f"[Memória] Consulta itens recentes ignorada ({exc}).")
        return []

    for row in sec_rows:
        if _normalizar_ascii(row["programa"]) != prog_norm:
            continue
        if edicao_excluir is not None and row["edicao"] == edicao_excluir:
            continue
        saida.append({
            "origem": "secao",
            "edicao": row["edicao"],
            "data_iso": str(row["data_iso"] or ""),
            "titulo_secao": str(row["titulo_secao"] or ""),
            "entidades_chave": str(row["entidades_chave"] or ""),
            "resumo_1_linha": str(row["resumo_1_linha"] or ""),
        })

    for row in bul_rows:
        if _normalizar_ascii(row["programa"]) != prog_norm:
            continue
        if edicao_excluir is not None and row["edicao"] == edicao_excluir:
            continue
        tit_b = str(row["titulo_ou_sujeito"] or "")
        res_b = str(row["texto_resumo"] or "")
        ents_b = str(row["entidades_chave"] or "").strip()
        if not ents_b and (tit_b or res_b):
            ents_b = ", ".join(extrair_entidades_chave(tit_b, res_b)[:8])
        saida.append({
            "origem": "bullet",
            "edicao": row["edicao"],
            "data_iso": str(row["data_iso"] or ""),
            "titulo_secao": tit_b,
            "entidades_chave": ents_b,
            "resumo_1_linha": res_b,
        })
    return saida


_SINONIMOS_BILINGUES_ANTIREQ_PADRAO = {
    "canceled": "cancelado",
    "cancelled": "cancelado",
    "cancels": "cancelado",
    "cancela": "cancelado",
    "cancelada": "cancelado",
    "renewed": "renovado",
    "renews": "renovado",
    "renova": "renovado",
    "renovada": "renovado",
    "delayed": "adiado",
    "delays": "adiado",
    "adia": "adiado",
    "adiada": "adiado",
    "announced": "anunciado",
    "announces": "anunciado",
    "anuncia": "anunciado",
    "acquires": "compra",
    "acquired": "compra",
    "buys": "compra",
    "bought": "compra",
    "compra": "compra",
    "comprou": "compra",
    "dies": "morre",
    "dead": "morre",
    "passed": "morre",
    "morreu": "morre",
    "faleceu": "morre",
    "comedy": "comedia",
    "series": "serie",
    "show": "serie",
    "movie": "filme",
    "film": "filme",
    "season": "temporada",
    "seasons": "temporada",
    "returns": "retorna",
    "leaves": "deixa",
    "exits": "deixa",
}


def _normalizar_bilingue_antirequentamento(texto_norm: str) -> str:
    """Mapeia verbos/termos EN/PT e equivalências geográficas para o anti-requentamento (rótulo/idioma-agnóstico)."""
    if not texto_norm:
        return ""
    mapa = dict(_SINONIMOS_BILINGUES_ANTIREQ_PADRAO)
    mapa.update({
        "renova": "renova",
        "renovacao": "renova",
        "renovado": "renova",
        "renovada": "renova",
        "renovando": "renova",
        "renovou": "renova",
    })
    try:
        cfg_map = getattr(config, "MEMORIA_SINONIMOS_BILINGUES_ANTIREQUENTAMENTO", None) or {}
        if isinstance(cfg_map, dict):
            for k, v in cfg_map.items():
                kn, vn = _normalizar_ascii(str(k)), _normalizar_ascii(str(v))
                if kn and vn:
                    mapa[kn] = vn
    except Exception:
        pass
    norm_geo = re.sub(r"\bestados\s+unidos(?:\s+da\s+america)?\b", "eua", texto_norm)
    norm_geo = re.sub(r"\bunited\s+states(?:\s+of\s+america)?\b", "eua", norm_geo)
    toks = re.findall(r"[a-z0-9]+", norm_geo)
    return " ".join(mapa.get(t, t) for t in toks)


def _expandir_entidades_compostas_memoria(raw_str: str, tit_ant: str = "", res_ant: str = "") -> set[str]:
    """Une entidades salvas com extração de `tit_ant: res_ant` e separa rótulos compostos (`Seleção dos EUA Roberto Martínez`)."""
    ents: set[str] = set()
    for e_raw in str(raw_str or "").split("|"):
        e_limpo = e_raw.strip()
        if not e_limpo:
            continue
        if _termo_especifico_valido(e_limpo):
            ents.add(_normalizar_ascii(e_limpo))
        # Quando o índice salvou rótulo+sujeito colados (ex.: 'Seleção dos EUA Roberto Martínez'),
        # extrai entidades individuais de cada parte para casar quando rótulo e corpo invertem.
        for e_sub in extrair_entidades_chave(e_limpo, e_limpo):
            if _termo_especifico_valido(e_sub):
                ents.add(_normalizar_ascii(e_sub))
        partes_e = re.findall(r"\b[A-ZÀ-Ý][a-zà-ÿ]+(?:\s+[A-ZÀ-Ý][a-zà-ÿ]+)+\b", e_limpo)
        for p_e in partes_e:
            if _termo_especifico_valido(p_e):
                ents.add(_normalizar_ascii(p_e))
    # Sempre combina com re-extração direta de `tit_ant` e `res_ant`.
    for e_re in extrair_entidades_chave(tit_ant, res_ant):
        if _termo_especifico_valido(e_re):
            ents.add(_normalizar_ascii(e_re))
    normalizados: set[str] = set()
    for e in ents:
        if not e:
            continue
        normalizados.add(e)
        e_geo = re.sub(r"\bestados\s+unidos\b", "eua", e)
        if e_geo != e:
            normalizados.add(e_geo)
    return normalizados


@lru_cache(maxsize=4096)
def _preparar_item_antigo_antireq(
    tit_ant: str,
    res_ant: str,
    raw_ents: str,
    stoplist_cfg: frozenset[str],
) -> tuple[
    str,
    str,
    str,
    str,
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
]:
    """Pré-computa entidades, tokens e números de um registro histórico para evitar recomputação N×M.

    Sem este cache, 97 itens RSS × ~105 registros históricos (ou todas as seções de um `.md` na
    auditoria QA) refaziam `extrair_entidades_chave` e normalização bilíngue milhares de vezes
    sobre exatamente os mesmos itens recentes, consumindo minutos de CPU/GIL.
    """
    # stoplist_cfg entra na chave do lru_cache para invalidar automaticamente se config mudar em teste.
    _ = stoplist_cfg
    texto_ant_total = f"{tit_ant} {res_ant}".strip()
    texto_ant_n = _normalizar_ascii(texto_ant_total)
    t_ant_n = _normalizar_ascii(tit_ant)
    r_ant_n = _normalizar_ascii(res_ant)
    ents_ant = _expandir_entidades_compostas_memoria(
        raw_ents,
        tit_ant=tit_ant,
        res_ant=res_ant,
    )
    texto_ant_geo = re.sub(r"\bestados\s+unidos(?:\s+da\s+america)?\b", "eua", texto_ant_n)
    for m_sel_a in re.finditer(r"\bselecao\s+d[oa]s?\s+([a-z]{3,18})\b", texto_ant_geo):
        ents_ant.add(f"selecao dos {m_sel_a.group(1)}")
        ents_ant.add(m_sel_a.group(1))
    toks_ant = frozenset(t for t in _tokens_especificos([texto_ant_total]) if len(t) >= 4)
    nums_ant = frozenset(
        m.group(0).strip()
        for m in _RE_NUMEROS_SIGNIFICATIVOS_DEDUP.finditer(texto_ant_total)
        if not (m.group(0).isdigit() and 2020 <= int(m.group(0)) <= 2035)
    )
    toks_ant_bil = _normalizar_bilingue_antirequentamento(texto_ant_n)
    toks_ant_bil_words = frozenset(re.findall(r"[a-z0-9]{4,}", toks_ant_bil))
    ents_tit_ant = frozenset(
        _normalizar_ascii(e)
        for e in extrair_entidades_chave(tit_ant, tit_ant)
        if _termo_especifico_valido(e)
    )
    nums_tit_ant = frozenset(
        m.group(0).strip() for m in _RE_NUMEROS_SIGNIFICATIVOS_DEDUP.finditer(tit_ant)
    )
    return (
        texto_ant_total,
        texto_ant_n,
        t_ant_n,
        r_ant_n,
        frozenset(ents_ant),
        toks_ant,
        nums_ant,
        toks_ant_bil_words,
        ents_tit_ant,
        nums_tit_ant,
    )


def eh_requentamento_memoria_recente(
    titulo: str,
    corpo: str,
    itens_recentes: list[dict[str, Any]],
    limiar_titulo: float | None = None,
    limiar_resumo: float | None = None,
    min_tokens_comuns: int | None = None,
    termos_atualizacao: list[str] | tuple[str, ...] | None = None,
) -> tuple[bool, dict[str, Any] | None]:
    """Detecta se `titulo`/`corpo` repete item recente sem trazer atualização factual ou novo desdobramento."""
    try:
        if not (titulo or corpo) or not itens_recentes:
            return False, None

        lim_tit = float(
            limiar_titulo
            if limiar_titulo is not None
            else getattr(config, "MEMORIA_ANTIREQUENTAMENTO_LIMIAR_TITULO", 0.72)
        )
        lim_res = float(
            limiar_resumo
            if limiar_resumo is not None
            else getattr(config, "MEMORIA_ANTIREQUENTAMENTO_LIMIAR_RESUMO", 0.58)
        )
        lim_ratio_pred = float(
            getattr(config, "MEMORIA_ANTIREQUENTAMENTO_RATIO_PREDICADO", 0.35)
        )
        min_tok = max(
            1,
            int(
                min_tokens_comuns
                if min_tokens_comuns is not None
                else getattr(config, "MEMORIA_ANTIREQUENTAMENTO_MIN_TOKENS", 3)
            ),
        )
        termos_upd_raw = (
            termos_atualizacao
            if termos_atualizacao is not None
            else (getattr(config, "MEMORIA_ANTIREQUENTAMENTO_TERMOS_ATUALIZACAO", None) or ())
        )
        termos_upd = tuple(
            dict.fromkeys(_normalizar_ascii(t) for t in termos_upd_raw if _normalizar_ascii(t))
        )
        termos_desfecho_raw = getattr(config, "MEMORIA_ANTIREQUENTAMENTO_TERMOS_DESFECHO", None) or ()
        termos_desfecho = tuple(
            dict.fromkeys(_normalizar_ascii(t) for t in termos_desfecho_raw if _normalizar_ascii(t))
        )
        fillers_esporte = {
            "clube", "clubes", "time", "times", "equipe", "equipes", "jogo", "jogos",
            "partida", "partidas", "jogador", "jogadores", "atleta", "atletas", "tecnico",
            "treinador", "torcida", "temporada", "futebol", "campeonato", "rodada",
            "fala", "comenta", "sobre", "contra", "apos", "antes", "desta", "nesta",
            "neste", "quarta", "quinta", "sexta", "sabado", "domingo", "segunda", "terca",
            "feira", "disputa", "confronto", "edicao", "mundial", "brasileiro", "brasileira",
        }

        tit_limpo = str(titulo or "").strip()
        corpo_limpo = str(corpo or "").strip()
        t_cur_n = _normalizar_ascii(tit_limpo)
        res_cur_raw = extrair_resumo_1_linha(corpo_limpo) or corpo_limpo[:260]
        res_cur_n = _normalizar_ascii(res_cur_raw) if res_cur_raw else ""
        texto_cur_total = f"{tit_limpo} {corpo_limpo[:420]}".strip()
        texto_cur_n = _normalizar_ascii(texto_cur_total)

        ents_cur = {
            _normalizar_ascii(e)
            for e in extrair_entidades_chave(tit_limpo, corpo_limpo)
            if _termo_especifico_valido(e)
        }
        ents_cur_expand: set[str] = set()
        for e_c in ents_cur:
            ents_cur_expand.add(e_c)
            e_cg = re.sub(r"\bestados\s+unidos\b", "eua", e_c)
            if e_cg != e_c:
                ents_cur_expand.add(e_cg)
        # Detecta expressões minúsculas de seleção nacional (ex.: "seleção dos Estados Unidos")
        # para casar com rótulos invertidos no Giro (`**Seleção dos EUA:** Roberto Martínez...`).
        texto_cur_geo = re.sub(r"\bestados\s+unidos(?:\s+da\s+america)?\b", "eua", texto_cur_n)
        for m_sel in re.finditer(r"\bselecao\s+d[oa]s?\s+([a-z]{3,18})\b", texto_cur_geo):
            ents_cur_expand.add(f"selecao dos {m_sel.group(1)}")
            ents_cur_expand.add(m_sel.group(1))
        ents_cur_cmp = ents_cur_expand
        toks_cur = {
            t for t in _tokens_especificos([texto_cur_total])
            if len(t) >= 4
        }
        nums_cur = {
            m.group(0).strip()
            for m in _RE_NUMEROS_SIGNIFICATIVOS_DEDUP.finditer(texto_cur_total)
            if not (m.group(0).isdigit() and 2020 <= int(m.group(0)) <= 2035)
        }
        toks_cur_bil = _normalizar_bilingue_antirequentamento(texto_cur_n)
        toks_cur_bil_words = frozenset(re.findall(r"[a-z0-9]{4,}", toks_cur_bil))
        ents_tit_cur: set[str] | None = None
        nums_tit_cur: set[str] | None = None
        stoplist_cfg = _obter_stoplist_entidades_genericas()

        for ant in itens_recentes:
            tit_ant = str(ant.get("titulo_secao") or "").strip()
            res_ant = str(ant.get("resumo_1_linha") or "").strip()
            if not tit_ant and not res_ant:
                continue

            (
                texto_ant_total,
                texto_ant_n,
                t_ant_n,
                r_ant_n,
                ents_ant,
                toks_ant,
                nums_ant,
                toks_ant_bil_words,
                ents_tit_ant,
                nums_tit_ant,
            ) = _preparar_item_antigo_antireq(
                tit_ant,
                res_ant,
                str(ant.get("entidades_chave") or ""),
                stoplist_cfg,
            )

            sim_tit = SequenceMatcher(None, t_cur_n, t_ant_n).ratio() if (t_cur_n and t_ant_n) else 0.0
            if ant.get("origem") == "bullet" and t_cur_n and r_ant_n:
                # Em bullets do Giro de ontem, o fato real está em `r_ant_n` enquanto `t_ant_n` é só o rótulo curto;
                # compara a manchete candidata de hoje também contra o resumo do bullet para evitar promoção repetida.
                sim_tit = max(
                    sim_tit,
                    SequenceMatcher(None, t_cur_n, r_ant_n).ratio(),
                    SequenceMatcher(None, t_cur_n, f"{t_ant_n} {r_ant_n}".strip()).ratio(),
                )
            sim_res = (
                SequenceMatcher(None, res_cur_n, r_ant_n).ratio()
                if (res_cur_n and r_ant_n)
                else 0.0
            )

            ents_comuns = ents_cur_cmp & ents_ant
            # Exclui os próprios tokens das entidades em comum e fillers genéricos ao medir sobreposição do predicado:
            # evita descartar desdobramentos distintos que só compartilham clube/atleta ou vocabulário esportivo comum.
            toks_ents_comuns = {
                w
                for ec in ents_comuns
                for w in re.findall(r"[a-z0-9]{3,}", ec)
            }
            toks_cur_limpos = {
                t for t in toks_cur_bil_words
                if t not in toks_ents_comuns and t not in _STOPWORDS_ENTIDADE and t not in fillers_esporte
            }
            toks_ant_limpos = {
                t for t in toks_ant_bil_words
                if t not in toks_ents_comuns and t not in _STOPWORDS_ENTIDADE and t not in fillers_esporte
            }
            toks_comuns = (toks_cur & toks_ant) - toks_ents_comuns
            toks_pred_comuns = toks_cur_limpos & toks_ant_limpos
            ratio_pred = len(toks_pred_comuns) / max(1, min(len(toks_cur_limpos), len(toks_ant_limpos)))
            if not ents_comuns and sim_tit < lim_tit and len(toks_pred_comuns) < (min_tok + 2):
                continue

            # Títulos curtos bilíngues (ex.: "'Leanne' Canceled at Netflix" vs "Netflix cancela a comédia Leanne")
            # têm poucos tokens além da entidade principal; 1 entidade + 1 ação normalizada em comum já confirma duplicata.
            titulo_curto_bilingue = (
                bool(ents_comuns)
                and bool(toks_pred_comuns)
                and len(re.findall(r"[a-z0-9]{3,}", t_cur_n)) <= 8
                and (
                    any(
                        t in {"cancelado", "renovado", "adiado", "anunciado", "compra", "morre", "retorna", "deixa"}
                        for t in toks_pred_comuns
                    )
                )
            )
            sobreposicao_factual = (
                sim_tit >= lim_tit
                or (bool(ents_comuns) and sim_res >= lim_res)
                or (bool(ents_comuns) and len(toks_pred_comuns) >= min_tok and ratio_pred >= lim_ratio_pred)
                or (len(toks_pred_comuns) >= (min_tok + 2) and ratio_pred >= max(lim_ratio_pred, 0.45))
                or titulo_curto_bilingue
            )
            # Bullets curtos do Giro (<= 220 chars) frequentemente parafraseiam contratações/anúncios já
            # cobertos na edição anterior usando verbos diferentes; >= 2 entidades específicas distintas
            # (sem substrings redundantes) sem número ou desfecho inédito caracteriza requentamento.
            ents_curtas_indep: list[str] = []
            for e_cand in sorted({e for e in ents_comuns if len(e) >= 4}, key=len, reverse=True):
                toks_ec = set(re.findall(r"[a-z0-9]{3,}", e_cand))
                if not any(
                    toks_ec and toks_ec.issubset(set(re.findall(r"[a-z0-9]{3,}", e_ok)))
                    for e_ok in ents_curtas_indep
                ):
                    ents_curtas_indep.append(e_cand)
            bullet_curto_requentado = (
                len(texto_cur_total) <= 220
                and len(ents_curtas_indep) >= 2
            )

            # Paráfrase de Giro com entidade única (ex.: '**Sony:** venceu processo... tarifas... reembolso'):
            # compara radicais temáticos de 5 chars para casar flexões (tarifas/tarifa, reembolsos/reembolso,
            # consumidores/consumidor) e só bloqueia quando não há número/data/moeda nem entidade nova.
            giro_single_entity_req = False
            single_ativo = bool(getattr(config, "MEMORIA_ANTIREQUENTAMENTO_GIRO_SINGLE_ENTITY_ATIVO", True))
            single_max_chars = int(getattr(config, "MEMORIA_ANTIREQUENTAMENTO_GIRO_MAX_CHARS", 320))
            single_min_stems = int(getattr(config, "MEMORIA_ANTIREQUENTAMENTO_GIRO_MIN_STEMS", 3))
            eh_formato_giro_curto = (
                len(corpo_limpo) <= single_max_chars
                and (tit_limpo == corpo_limpo or bool(re.match(r"^\*\*[^*:\n]{2,45}:\*\*", corpo_limpo)))
            )
            if single_ativo and eh_formato_giro_curto and ents_comuns and not sobreposicao_factual and not bullet_curto_requentado:
                stop_stems = {
                    "sobre", "contra", "depois", "antes", "ainda", "entre", "todos", "todas",
                    "foram", "seria", "estar", "estao", "possa", "podem", "empresa", "empresas",
                    "estados", "unidos", "brasil", "governo", "disse", "afirm", "relat",
                    "decis", "usuar", "client", "consum",
                }
                stems_cur = {
                    t[:5] for t in toks_cur_limpos
                    if len(t) >= 5 and t[:5] not in stop_stems
                }
                stems_ant = {
                    t[:5] for t in toks_ant_limpos
                    if len(t) >= 5 and t[:5] not in stop_stems
                }
                # Inclui radicais também de termos longos como consumidores/consumidor.
                for t_c in re.findall(r"[a-z]{5,}", texto_cur_n):
                    if t_c not in toks_ents_comuns and t_c not in _STOPWORDS_ENTIDADE and t_c not in fillers_esporte:
                        if t_c[:5] in {"tarif", "reemb", "impor", "anula", "consu", "proce", "judic", "preço", "preco"}:
                            stems_cur.add(t_c[:5])
                for t_a in re.findall(r"[a-z]{5,}", texto_ant_n):
                    if t_a not in toks_ents_comuns and t_a not in _STOPWORDS_ENTIDADE and t_a not in fillers_esporte:
                        if t_a[:5] in {"tarif", "reemb", "impor", "anula", "consu", "proce", "judic", "preço", "preco"}:
                            stems_ant.add(t_a[:5])
                stems_comuns_giro = stems_cur & stems_ant
                nums_novos_g = nums_cur - nums_ant
                ents_novas_g = {
                    e for e in (ents_cur - ents_ant)
                    if e not in {"unidos", "estados", "united", "states", "reino", "unido"}
                    and not any(e in ea or ea in e for ea in ents_ant)
                    and not re.search(rf"(?<![a-z0-9]){re.escape(e)}(?![a-z0-9])", texto_ant_n)
                }
                if len(stems_comuns_giro) >= single_min_stems and not nums_novos_g and not ents_novas_g:
                    giro_single_entity_req = True

            if not sobreposicao_factual and not bullet_curto_requentado and not giro_single_entity_req:
                continue

            # Libera continuações reais com novo ângulo editorial + entidade ou número inédito relevante,
            # ou quando há transição inédita de desfecho/status ausente no registro anterior ('título', 'punido', 'suspenso', etc.).
            m_desd_cur = _RE_NOVO_DESDOBRAMENTO_EP.search(texto_cur_total)
            tem_desd_inedito = bool(m_desd_cur) and not bool(
                re.search(rf"\b{re.escape(m_desd_cur.group(0))}\b", texto_ant_total, re.I)
            )
            # Termo de atualização só conta se estiver ausente no texto anterior (evita '162 gols' reabrir renovação já coberta).
            tem_termo_upd_inedito = any(
                re.search(rf"\b{re.escape(tu)}\b", texto_cur_n)
                and not re.search(rf"\b{re.escape(tu)}\b", texto_ant_n)
                for tu in termos_upd
            )
            tem_sinal_upd = tem_desd_inedito or tem_termo_upd_inedito
            ents_novas = ents_cur_cmp - ents_ant
            nums_novos = nums_cur - nums_ant
            # Núcleo de título repetido: mesmas >=2 entidades protagonistas no título + mesmo predicado
            # + mesmos números (sem número inédito) caracteriza reenvio de d-1 mesmo que coadjuvantes surjam no fim do parágrafo.
            if ents_tit_cur is None:
                ents_tit_cur = {
                    _normalizar_ascii(e)
                    for e in extrair_entidades_chave(tit_limpo, tit_limpo)
                    if _termo_especifico_valido(e)
                }
            if nums_tit_cur is None:
                nums_tit_cur = {
                    m.group(0).strip() for m in _RE_NUMEROS_SIGNIFICATIVOS_DEDUP.finditer(tit_limpo)
                }
            nucleo_titulo_identico = (
                len(ents_tit_cur & ents_tit_ant) >= 2
                and (
                    (bool(nums_tit_cur) and nums_tit_cur.issubset(nums_tit_ant))
                    or (bool(nums_cur) and len(nums_cur & nums_ant) >= 2 and not nums_novos)
                    or sim_tit >= 0.52
                )
                and len(toks_pred_comuns) >= 1
                and not nums_novos
            )
            tem_reversao_valor = bool(nums_novos) and any(
                rv in texto_cur_n and rv not in texto_ant_n
                for rv in ("reverte", "revertid", "derruba", "recurso", "multa")
            )
            if tem_reversao_valor:
                continue
            if giro_single_entity_req:
                # Em paráfrase judicial/decisão (ex.: 'desobrigada de reembolsar' vs 'venceu processo de reembolso'),
                # 'venceu'/'processo' não caracteriza desfecho inédito quando o antigo já descreve decisão judicial.
                termos_judiciais = (
                    "juiz", "decidiu", "tribunal", "desobrigad", "processo", "condenad",
                    "absolvid", "sentenca", "justica", "venceu", "perdeu", "judicial", "recurso",
                )
                ant_ja_judicial = any(tj in texto_ant_n for tj in termos_judiciais)
                tem_reversao = any(rv in texto_cur_n for rv in ("reverte", "revertid", "derruba", "recurso", "multa"))
                if tem_reversao:
                    continue
                if not ant_ja_judicial:
                    tem_desf = any(
                        re.search(rf"\b{re.escape(td)}\b", texto_cur_n)
                        and not re.search(rf"\b{re.escape(td)}\b", texto_ant_n)
                        for td in termos_desfecho
                    )
                    if tem_desf:
                        continue
            elif bullet_curto_requentado and not sobreposicao_factual:
                if nums_novos or tem_sinal_upd:
                    continue
            elif nucleo_titulo_identico:
                pass
            elif tem_sinal_upd and (ents_novas or nums_novos):
                continue
            if not giro_single_entity_req and not nucleo_titulo_identico:
                tem_desfecho_inedito = any(
                    re.search(rf"\b{re.escape(td)}\b", texto_cur_n)
                    and not re.search(rf"\b{re.escape(td)}\b", texto_ant_n)
                    for td in termos_desfecho
                )
                if tem_desfecho_inedito:
                    continue

            return True, {
                "origem": ant.get("origem", "secao"),
                "edicao": ant.get("edicao"),
                "data_iso": ant.get("data_iso", ""),
                "titulo_antigo": tit_ant,
                "entidades_comuns": sorted(ents_comuns),
                "tokens_comuns": sorted(toks_comuns)[:6],
            }

        return False, None
    except Exception as exc:
        logger.debug(f"[Memória] Checagem anti-requentamento ignorada (fail-open: {exc}).")
        return False, None


def deduplicar_contra_ultimos_episodios(
    md: str,
    programa: str = "",
    edicao_atual: int | None = None,
    limite_episodios: int = 2,
    caminho_db: Path | str | None = None,
    dias_recentes: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """Remove seções/itens de Giro idênticos a edições recentes do mesmo programa na memória (fail-open)."""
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
        dias_ef = dias_recentes if dias_recentes is not None else getattr(config, "MEMORIA_ANTIREQUENTAMENTO_DIAS", 3)
        _, _, dt_iso_md = _extrair_metadados_md(md, programa=programa, edicao=edicao_atual)
        itens_janela = obter_itens_recentes_programa(
            programa,
            dias=dias_ef,
            edicao_excluir=edicao_atual,
            caminho_db=caminho_db,
            data_referencia=dt_iso_md,
        )
        # Combina itens da janela de dias com as últimas seções retornadas por limite_episodios (sem duplicar).
        candidatos_antigos: list[dict[str, Any]] = []
        chaves_cand: set[tuple[Any, ...]] = set()
        for reg_ant in [*itens_janela, *secoes_antigas]:
            ch = (reg_ant.get("data_iso"), reg_ant.get("edicao"), reg_ant.get("titulo_secao"))
            if ch not in chaves_cand:
                chaves_cand.add(ch)
                candidatos_antigos.append(reg_ant)

        if not candidatos_antigos:
            return md, info

        # Descola bullets concatenados na mesma linha ANTES da poda para que nenhum item d-1 passe escondido.
        try:
            from .consolidacao import separar_bullets_colados_mesma_linha

            md = separar_bullets_colados_mesma_linha(md)
        except Exception:
            pass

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
                        rep_ep = any(_eh_pauta_repetida_episodio(item_txt, item_txt, s_ant) for s_ant in candidatos_antigos)
                        rep_mem, info_req = eh_requentamento_memoria_recente(item_txt, item_txt, candidatos_antigos)
                        if rep_ep or rep_mem:
                            logger.info(
                                f"dup_memoria_recente: bullet removido em '{escape(programa)}' "
                                f"(ref ed.{info_req.get('edicao') if info_req else '?'}): {escape(item_txt[:70])}"
                            )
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

            eh_rep = any(_eh_pauta_repetida_episodio(tit, corpo, s_ant) for s_ant in candidatos_antigos)
            eh_req_sec, info_req_sec = eh_requentamento_memoria_recente(tit, corpo, candidatos_antigos)
            if (eh_rep or eh_req_sec) and principais_restantes > 1:
                principais_restantes -= 1
                logger.info(
                    f"dup_memoria_recente: seção removida em '{escape(programa)}' "
                    f"(ref ed.{info_req_sec.get('edicao') if info_req_sec else '?'}): {escape(tit[:70])}"
                )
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


def obter_itens_recentes_outros_programas_ptbr(
    programas_alvo: list[str],
    dias: int = 2,
    caminho_db: Path | str | None = None,
    data_referencia: str | datetime.date | None = None,
) -> list[dict[str, Any]]:
    """Retorna seções e bullets recentes (24–48h) apenas dos programas PT-BR informados (nunca EN)."""
    alvo_db = _caminho_efetivo(caminho_db)
    progs_norm = {
        _normalizar_ascii(p)
        for p in (programas_alvo or [])
        if _normalizar_ascii(p) and _inferir_idioma_programa(p) != "en"
    }
    if not progs_norm or not alvo_db.exists():
        return []
    dias_ef = max(1, int(dias or 2))
    if isinstance(data_referencia, datetime.date):
        ref_dt = data_referencia
    elif isinstance(data_referencia, str) and re.match(r"^\d{4}-\d{2}-\d{2}", data_referencia.strip()):
        ref_dt = datetime.date.fromisoformat(data_referencia.strip()[:10])
    else:
        ref_dt = datetime.date.today()
    data_min = (ref_dt - datetime.timedelta(days=dias_ef)).isoformat()

    saida: list[dict[str, Any]] = []
    try:
        with _abrir_conexao(alvo_db) as conn:
            sec_rows = conn.execute(
                """
                SELECT programa, temporada, edicao, data_iso, titulo_secao, entidades_chave, resumo_1_linha
                FROM secoes_memoria
                WHERE data_iso >= ?
                ORDER BY data_iso DESC, COALESCE(temporada, 0) DESC, COALESCE(edicao, 0) DESC, id DESC
                """,
                (data_min,),
            ).fetchall()
            bul_rows = conn.execute(
                """
                SELECT programa, temporada, edicao, data_iso, titulo_ou_sujeito, entidades_chave, texto_resumo
                FROM itens_recentes_memoria
                WHERE data_iso >= ?
                ORDER BY data_iso DESC, COALESCE(temporada, 0) DESC, COALESCE(edicao, 0) DESC, id DESC
                """,
                (data_min,),
            ).fetchall()
    except sqlite3.Error as exc:
        logger.debug(f"[Arbitragem Giro] Consulta de programas especializados ignorada ({exc}).")
        return []

    for row in sec_rows:
        prog_row = str(row["programa"] or "")
        if _inferir_idioma_programa(prog_row) == "en" or _normalizar_ascii(prog_row) not in progs_norm:
            continue
        saida.append({
            "origem": "secao",
            "programa": prog_row,
            "edicao": row["edicao"],
            "data_iso": str(row["data_iso"] or ""),
            "titulo_secao": str(row["titulo_secao"] or ""),
            "entidades_chave": str(row["entidades_chave"] or ""),
            "resumo_1_linha": str(row["resumo_1_linha"] or ""),
        })
    for row in bul_rows:
        prog_row = str(row["programa"] or "")
        if _inferir_idioma_programa(prog_row) == "en" or _normalizar_ascii(prog_row) not in progs_norm:
            continue
        saida.append({
            "origem": "bullet",
            "programa": prog_row,
            "edicao": row["edicao"],
            "data_iso": str(row["data_iso"] or ""),
            "titulo_secao": str(row["titulo_ou_sujeito"] or ""),
            "entidades_chave": str(row["entidades_chave"] or ""),
            "resumo_1_linha": str(row["texto_resumo"] or ""),
        })
    return saida


def filtrar_giro_contra_programas_donos_ptbr(
    md: str,
    programa: str = "",
    edicao_atual: int | None = None,
    caminho_db: Path | str | None = None,
    cfg_arbitragem: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Remove do `## Giro...` do programa geral notas já publicadas recentemente em especializados PT-BR.

    Nunca toca em `The Out of Order Dispatch` (EN) nem descarta manchete/destaque exclusivo de newsletter.
    """
    info: dict[str, Any] = {"acionado": False, "removidos": []}
    if not (md or "").strip() or not (programa or "").strip():
        return md, info
    if _inferir_idioma_programa(programa) == "en":
        return md, info
    try:
        cfg_arb = cfg_arbitragem if isinstance(cfg_arbitragem, dict) else (getattr(config, "ARBITRAGEM_CRUZADA_PTBR", None) or {})
        if not cfg_arb.get("ativo", True):
            return md, info
        cfg_giro = cfg_arb.get("giro_dedup_contra_especializados") or {}
        if not cfg_giro.get("ativo", True):
            return md, info
        prog_geral = str(cfg_giro.get("programa_geral") or "Boletim Fora de Ordem").strip()
        if _normalizar_ascii(programa) != _normalizar_ascii(prog_geral):
            return md, info
        donos = [str(p).strip() for p in (cfg_giro.get("programas_donos") or []) if str(p).strip()]
        janela_dias = max(1, int(cfg_giro.get("janela_dias") or 2))
        _, _, dt_iso_md = _extrair_metadados_md(md, programa=programa, edicao=edicao_atual)
        candidatos = obter_itens_recentes_outros_programas_ptbr(
            donos,
            dias=janela_dias,
            caminho_db=caminho_db,
            data_referencia=dt_iso_md,
        )
        if not candidatos:
            return md, info

        info["acionado"] = True
        preambulo, secoes = dividir_secoes(md)
        if not secoes:
            return md, info

        novas_secoes: list[dict[str, Any]] = []
        alterou = False
        for sec in secoes:
            tit = (sec.get("titulo") or "").strip()
            linhas_sec = list(sec.get("linhas") or [])
            eh_giro = bool(re.match(r"^(?:giro|tour\s+de\s+manchetes|tiros\s+r[áa]pidos|notas\s+(?:curtas|r[áa]pidas))\b", tit, re.I))
            if not eh_giro:
                novas_secoes.append(sec)
                continue

            linhas_filtradas = [linhas_sec[0]]
            for ln in linhas_sec[1:]:
                if re.match(r"^\s*[-*•]\s+", ln):
                    item_txt = re.sub(r"^\s*[-*•]\s+", "", ln).strip()
                    rep_ep = any(_eh_pauta_repetida_episodio(item_txt, item_txt, c_ant) for c_ant in candidatos)
                    rep_mem, info_req = eh_requentamento_memoria_recente(item_txt, item_txt, candidatos)
                    if rep_ep or rep_mem:
                        dono_ref = (info_req or {}).get("programa") or "especializado"
                        logger.info(
                            f"giro_dedup_especializado: bullet removido em '{escape(programa)}' "
                            f"(já coberto por {escape(dono_ref)}): {escape(item_txt[:70])}"
                        )
                        info["removidos"].append(item_txt[:70])
                        alterou = True
                        continue
                linhas_filtradas.append(ln)
            if any(re.match(r"^\s*[-*•]\s+", l) for l in linhas_filtradas[1:]):
                novas_secoes.append({**sec, "linhas": linhas_filtradas})
            else:
                alterou = True

        if not alterou:
            return md, info
        return juntar_secoes(preambulo, novas_secoes), info
    except Exception as exc:
        logger.debug(f"[Arbitragem Giro] Falha não-bloqueante ao filtrar Giro PT-BR: {exc}")
        return md, info


_PROMPT_JUIZ_MEMORIA = {
    "pt": (
        "Você é o editor-chefe de memória jornalística do podcast Central do Caos.\n"
        "Receberá um JSON com pares candidato-pauta (`indice`, `titulo_atual`, `lead_atual`, "
        "`candidato_programa`, `candidato_data`, `candidato_titulo`, `candidato_texto`).\n"
        "Para CADA par, decida com rigor máximo se o episódio anterior deve virar callback factual no episódio de hoje.\n\n"
        "REGRAS INVIOLÁVEIS:\n"
        "1. `aprovado: true` SOMENTE se o candidato for continuação direta, desdobramento, ou antecedente factual "
        "do MESMO incidente, produto, projeto, obra/saga ou investigação/pessoa específica que agregue contexto direto "
        "(ex.: assistente Muse da Meta -> privacidade do Muse; Judas/Ken Levine -> remake de BioShock com Ken Levine; "
        "X-Men 2028 -> Ciclope em Guerras Secretas).\n"
        "2. `aprovado: false` sempre que compartilharem apenas categoria ampla, linguagem de programação, sistema/plataforma, "
        "tema genérico ou até o mesmo jogo/celebridade em assunto sem relação causal real "
        "(ex.: dois malwares distintos como TZRat vs Mailbird; duas bibliotecas Python distintas como orjson vs zotero-mcp-server; "
        "rotina de NPCs em GTA 6 vs banimento no Xbox por conquista; matéria ampla 'De Hollywood à Wall Street' vs Lady Gaga em The Witcher 4).\n"
        "3. `resumo_limpo`: quando `aprovado: true`, escreva EXATAMENTE 1 frase completa, fechada com ponto final e em PORTUGUÊS "
        "(máx. 220 caracteres, NUNCA truncada com `...` nem cortada em preposição/verbo), fiel aos fatos de `candidato_titulo` e `candidato_texto` "
        "sem inventar dados. Quando `aprovado: false`, retorne string vazia `\"\"`.\n"
        "4. Responda SOMENTE JSON válido no formato:\n"
        '{"julgamentos": [{"indice": 0, "aprovado": true, "resumo_limpo": "Frase completa.", "motivo": "razao curta"}]}'
    ),
    "en": (
        "You are the editorial memory gatekeeper for The Out of Order Dispatch.\n"
        "You MUST output 100% English (NEVER output Portuguese).\n"
        "You will receive a JSON array of candidate pairs (`indice`, `titulo_atual`, `lead_atual`, "
        "`candidato_programa`, `candidato_data`, `candidato_titulo`, `candidato_texto`).\n\n"
        "STRICT RULES:\n"
        "1. `aprovado: true` ONLY if the candidate is a direct follow-up, continuation, or factual antecedent of the "
        "EXACT SAME incident, product, project, work/franchise, or specific person/investigation that adds direct context.\n"
        "2. `aprovado: false` if they share only a broad category, programming language, OS/platform, generic theme, "
        "or even the same game/celebrity in an unrelated angle without direct causal relevance.\n"
        "3. `resumo_limpo`: when `aprovado: true`, write ONE complete, grammatically closed sentence in ENGLISH "
        "(max 220 chars, ending with `.` — NEVER truncated with `...`), strictly faithful to the candidate text without inventing facts. "
        "When `aprovado: false`, return `\"\"`.\n"
        "4. Return ONLY valid JSON matching:\n"
        '{"julgamentos": [{"indice": 0, "aprovado": true, "resumo_limpo": "Complete English sentence.", "motivo": "short reason"}]}'
    ),
}


def _extrair_json_juiz(texto_bruto: str) -> Any:
    limpo = str(texto_bruto or "").strip()
    if not limpo:
        raise ValueError("resposta JSON vazia")
    m_cerca = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", limpo, re.I)
    if m_cerca:
        limpo = m_cerca.group(1).strip()
    try:
        return json.loads(limpo)
    except json.JSONDecodeError:
        m_obj = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", limpo)
        if not m_obj:
            raise
        return json.loads(m_obj.group(1))


def julgar_callbacks_semanticos_em_lote(
    pares: list[dict[str, Any]],
    idioma: str = "pt",
    gerenciador_gemini: Any = None,
    chamador_json: Any = None,
    timeout_segundos: int | None = None,
) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
    """Valida em 1 única chamada JSON em lote se os candidatos agregam contexto causal real ao episódio."""
    meta: dict[str, Any] = {
        "sucesso": False,
        "modelo": "",
        "avaliados": len(pares),
        "erro": "",
    }
    if not pares:
        meta["sucesso"] = True
        return {}, meta

    idioma_ef = "en" if str(idioma or "pt").strip().lower().startswith("en") else "pt"
    prompt_sys = _PROMPT_JUIZ_MEMORIA[idioma_ef]
    payload = json.dumps({"pares": pares}, ensure_ascii=False)
    timeout = timeout_segundos if timeout_segundos is not None else int(
        getattr(config, "MEMORIA_JUIZ_TIMEOUT_SEGUNDOS", 25)
    )

    try:
        modelo_usado = ""
        if chamador_json is not None:
            bruto = chamador_json(payload, prompt_sys)
            if isinstance(bruto, tuple):
                texto_resp = str(bruto[0] or "")
                modelo_usado = str(bruto[1] or "mock")
            else:
                texto_resp = str(bruto or "")
                modelo_usado = "mock"
        elif gerenciador_gemini is not None:
            modelos_juiz = list(
                getattr(config, "MEMORIA_JUIZ_MODELOS", None)
                or getattr(config, "GEMINI_MODELOS_AUX_JSON", None)
                or [
                    "gemini-helium",
                    "gemini-3.5-flash-lite",
                    "gemini-3.1-flash-lite",
                    "gemini-flash-lite-latest",
                    "gemini-3-flash-preview",
                ]
            )
            texto_resp, modelo_usado = gerenciador_gemini.gerar_json(
                payload,
                prompt_sys,
                modelos=modelos_juiz,
                temperature=0.0,
                timeout_override=timeout,
                preferir_leve=False,
                rotulo_log="Juiz Memória",
            )
        else:
            meta["erro"] = "sem backend JSON configurado"
            return {}, meta

        meta["modelo"] = modelo_usado
        if not str(texto_resp or "").strip():
            meta["erro"] = "resposta vazia do modelo"
            return {}, meta

        dados = _extrair_json_juiz(texto_resp)
        if isinstance(dados, dict):
            itens = dados.get("julgamentos")
            if itens is None:
                itens = dados.get("results")
        elif isinstance(dados, list):
            itens = dados
        else:
            itens = None

        if not isinstance(itens, list):
            meta["erro"] = "JSON sem lista 'julgamentos'"
            return {}, meta

        decisoes: dict[int, dict[str, Any]] = {}
        for item in itens:
            if not isinstance(item, dict) or "indice" not in item:
                continue
            try:
                idx_p = int(item["indice"])
            except (TypeError, ValueError):
                continue
            aprovado = bool(item.get("aprovado", False))
            resumo_raw = sanitizar_snippet_memoria(str(item.get("resumo_limpo") or ""))
            # Garante que uma frase devolvida com '...' ou corte gramatical nao passe como resumo limpo.
            if resumo_raw and _resumo_esta_truncado(resumo_raw):
                resumo_raw = ""
            if resumo_raw and idioma_ef == "en" and _texto_tem_sinal_pt_para_en(resumo_raw):
                resumo_raw = ""
            decisoes[idx_p] = {
                "aprovado": aprovado,
                "resumo_limpo": resumo_raw,
                "motivo": str(item.get("motivo") or "").strip()[:160],
            }

        if not decisoes:
            meta["erro"] = "nenhum julgamento indexado retornado"
            return {}, meta

        meta["sucesso"] = True
        return decisoes, meta
    except Exception as exc:
        meta["erro"] = str(exc)
        return {}, meta


def injetar_callbacks_memoria_detalhado(
    md: str,
    programa: str = "",
    edicao: int | None = None,
    data_iso: str | None = None,
    caminho_db: Path | str | None = None,
    max_callbacks: int | None = None,
    idioma: str | None = None,
    gerenciador_gemini: Any = None,
    chamador_json: Any = None,
    usar_juiz_semantico: bool | None = None,
    dry_run: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Injeta até ``max_callbacks`` callbacks validados em 2 estágios (SQLite + Juiz Semântico em lote)."""
    teto = config.MEMORIA_EDITORIAL_MAX_CALLBACKS if max_callbacks is None else max(0, int(max_callbacks))
    info: dict[str, Any] = {
        "injetados": [],
        "suprimidos_contradicao": [],
        "acionado": False,
        "juiz_semantico": {
            "acionado": False,
            "avaliados": 0,
            "aprovados": 0,
            "rejeitados": 0,
            "fallback_conservador": False,
            "modelo": "",
        },
    }
    alvo_db = _caminho_efetivo(caminho_db)
    if teto == 0 or not (md or "").strip() or not alvo_db.exists():
        return md, info

    prog_meta, ed_meta, dt_meta = _extrair_metadados_md(
        md,
        programa=programa,
        edicao=edicao,
        data_iso=data_iso,
    )
    idioma_ef = _inferir_idioma_programa(prog_meta, idioma=idioma)
    preambulo, secoes = dividir_secoes(md)
    if not secoes:
        return md, info

    info["acionado"] = True
    juiz_cfg = bool(getattr(config, "MEMORIA_JUIZ_SEMANTICO_ATIVO", True))
    juiz_desejado = juiz_cfg if usar_juiz_semantico is None else bool(usar_juiz_semantico)
    tem_backend = (chamador_json is not None) or (gerenciador_gemini is not None and not dry_run)
    # Em testes offline sem backend explicito (usar_juiz_semantico is None) ou em --dry-run sem mock,
    # pula a chamada externa sem falhar e preserva comportamento offline determinístico.
    executar_juiz = bool(juiz_desejado and tem_backend)
    forcar_fallback_sem_backend = bool(usar_juiz_semantico is True and not tem_backend)

    if dry_run and juiz_desejado and chamador_json is None:
        log_detalhe.info("[dim]🧠 Juiz semântico da memória pulado em --dry-run (sem chamada externa).[/dim]")

    max_cands_sec = (
        int(getattr(config, "MEMORIA_JUIZ_MAX_CANDIDATOS_SECAO", 2))
        if (executar_juiz or forcar_fallback_sem_backend)
        else 1
    )

    pool_candidatos: list[tuple[int, float, dict[str, Any], str]] = []
    for idx, sec in enumerate(secoes):
        titulo = (sec.get("titulo") or "").strip()
        if _titulo_eh_bloqueado_memoria(titulo):
            continue
        corpo_linhas = sec.get("linhas", [])[1:]
        corpo = "\n".join(corpo_linhas)
        if _secao_bloqueada_para_callback(titulo, corpo):
            continue
        corpo_low = corpo.lower()
        if _RE_BLOCKQUOTE_META.search(corpo) and (
            "memória central do caos" in corpo_low
            or "central do caos memory" in corpo_low
            or "contexto anterior (" in corpo_low
            or "previously on " in corpo_low
        ):
            continue
        cands_sec = buscar_candidatos_callback_secao(
            titulo,
            corpo,
            programa_atual=prog_meta,
            edicao_atual=ed_meta,
            data_atual_iso=dt_meta,
            caminho_db=alvo_db,
            idioma=idioma_ef,
            max_candidatos=max_cands_sec,
        )
        lead_sec = _extrair_lead_limpo(corpo, limite_chars=360)
        for reg, score in cands_sec:
            pool_candidatos.append((idx, score, reg, lead_sec))

    if not pool_candidatos:
        return md, info

    candidatos_aprovados: list[tuple[float, int, dict[str, Any]]] = []

    if executar_juiz:
        pares = []
        for idx_par, (sec_idx, _score, reg, lead_sec) in enumerate(pool_candidatos):
            tit_sec = (secoes[sec_idx].get("titulo") or "").strip()
            pares.append(
                {
                    "indice": idx_par,
                    "titulo_atual": tit_sec,
                    "lead_atual": lead_sec,
                    "candidato_programa": str(reg.get("programa") or ""),
                    "candidato_data": str(reg.get("data_iso") or ""),
                    "candidato_titulo": str(reg.get("titulo_secao") or ""),
                    "candidato_texto": sanitizar_snippet_memoria(str(reg.get("resumo_1_linha") or "")),
                }
            )
        decisoes, meta_juiz = julgar_callbacks_semanticos_em_lote(
            pares,
            idioma=idioma_ef,
            gerenciador_gemini=gerenciador_gemini,
            chamador_json=chamador_json,
        )
        info["juiz_semantico"]["acionado"] = True
        info["juiz_semantico"]["avaliados"] = len(pares)
        info["juiz_semantico"]["modelo"] = meta_juiz.get("modelo", "")

        if meta_juiz.get("sucesso"):
            aprov_count = 0
            rejeit_count = 0
            for idx_par, (sec_idx, score, reg, _lead) in enumerate(pool_candidatos):
                dec = decisoes.get(idx_par)
                if dec and dec.get("aprovado"):
                    aprov_count += 1
                    reg_copia = dict(reg)
                    if dec.get("resumo_limpo"):
                        reg_copia["resumo_1_linha"] = dec["resumo_limpo"]
                    candidatos_aprovados.append((score, sec_idx, reg_copia))
                else:
                    rejeit_count += 1
            info["juiz_semantico"]["aprovados"] = aprov_count
            info["juiz_semantico"]["rejeitados"] = rejeit_count
        else:
            # Fail-safe conservador: em falha/JSON inválido do juiz, nunca injeta callback duvidoso no escuro.
            limiar_fb = float(getattr(config, "MEMORIA_JUIZ_FALLBACK_SCORE_MINIMO", 20.0))
            info["juiz_semantico"]["fallback_conservador"] = True
            logger.warning(
                f"[yellow]⚠ Juiz semântico da memória falhou ({escape(meta_juiz.get('erro') or 'erro desconhecido')}); "
                f"aplicando fallback conservador (score >= {limiar_fb:.1f}).[/yellow]"
            )
            for _sec_idx, score, reg, _lead in pool_candidatos:
                if limiar_fb > 0.0 and score >= limiar_fb:
                    candidatos_aprovados.append((score, _sec_idx, reg))
            info["juiz_semantico"]["aprovados"] = len(candidatos_aprovados)
            info["juiz_semantico"]["rejeitados"] = len(pool_candidatos) - len(candidatos_aprovados)
    elif forcar_fallback_sem_backend:
        limiar_fb = float(getattr(config, "MEMORIA_JUIZ_FALLBACK_SCORE_MINIMO", 20.0))
        info["juiz_semantico"]["fallback_conservador"] = True
        logger.warning(
            f"[yellow]⚠ Juiz semântico solicitado sem backend JSON ativo; "
            f"aplicando fallback conservador (score >= {limiar_fb:.1f}).[/yellow]"
        )
        for sec_idx, score, reg, _lead in pool_candidatos:
            if limiar_fb > 0.0 and score >= limiar_fb:
                candidatos_aprovados.append((score, sec_idx, reg))
        info["juiz_semantico"]["rejeitados"] = len(pool_candidatos) - len(candidatos_aprovados)
        info["juiz_semantico"]["aprovados"] = len(candidatos_aprovados)
    else:
        for sec_idx, score, reg, _lead in pool_candidatos:
            candidatos_aprovados.append((score, sec_idx, reg))

    if not candidatos_aprovados:
        return md, info

    # Prioriza os matches mais fortes garantindo no máximo 1 callback por seção,
    # sem repetir a mesma seção histórica entre pautas diferentes e respeitando `teto`.
    por_indice: dict[int, tuple[float, dict[str, Any]]] = {}
    chaves_usadas: set[str] = set()
    for score, sec_idx, reg in sorted(candidatos_aprovados, key=lambda x: (-x[0], x[1])):
        chave_u = str(reg.get("chave_unica") or "")
        if sec_idx in por_indice or (chave_u and chave_u in chaves_usadas):
            continue
        sec_cand = secoes[sec_idx]
        corpo_cand = "\n".join(sec_cand.get("linhas") or [])
        # Por quê (BL-021): impede que um callback legítimo da edição ancore em outra matéria que nem sequer cita
        # a entidade específica da memória (ex.: callback de 'Umber Finch' colado na 2ª matéria do Hackeando #245).
        ents_hist = [
            e.strip() for e in str(reg.get("entidades_chave") or "").split("|")
            if e.strip() and _termo_especifico_valido(e.strip())
        ]
        if ents_hist:
            corpo_cand_norm = _normalizar_ascii(f"{sec_cand.get('titulo') or ''} {corpo_cand}")
            tem_ancora_ent = any(
                re.search(rf"(?<![a-z0-9]){re.escape(_normalizar_ascii(e))}(?![a-z0-9])", corpo_cand_norm)
                for e in ents_hist
                if len(_normalizar_ascii(e)) >= 3
            )
            if not tem_ancora_ent:
                logger.debug(
                    f"[Memória] Callback ignorado sem entidade compartilhada na seção '{sec_cand.get('titulo', '')}' "
                    f"(origem: {reg.get('programa', '')} #{reg.get('edicao', '')})."
                )
                continue
        motivo_contr = detectar_contradicao_memoria_secao(
            texto_secao=corpo_cand,
            texto_memoria=str(reg.get("resumo_1_linha") or ""),
            titulo_secao=str(sec_cand.get("titulo") or ""),
            titulo_memoria=str(reg.get("titulo_secao") or ""),
        )
        if motivo_contr:
            logger.warning(
                f"WARNING: memória suprimida por contradição factual na seção '{sec_cand.get('titulo', '')}' "
                f"— revisar edição '{reg.get('programa', '')} #{reg.get('edicao', '')}' "
                f"({reg.get('data_iso', '')}) no SQLite [{motivo_contr}]."
            )
            info["suprimidos_contradicao"].append(
                {
                    "secao": sec_cand.get("titulo", ""),
                    "origem_programa": reg.get("programa", ""),
                    "origem_edicao": reg.get("edicao"),
                    "origem_data_iso": reg.get("data_iso", ""),
                    "motivo": motivo_contr,
                }
            )
            continue
        por_indice[sec_idx] = (score, reg)
        if chave_u:
            chaves_usadas.add(chave_u)
        if len(por_indice) >= teto:
            break

    for idx, (score, reg) in sorted(por_indice.items()):
        sec = secoes[idx]
        linhas_sec = list(sec.get("linhas") or [])
        if not linhas_sec:
            continue
        cab = linhas_sec[0]
        resto = list(linhas_sec[1:])
        while resto and not resto[0].strip():
            resto.pop(0)
        cb_linha = formatar_callback_memoria(reg, idioma=idioma_ef)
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


def limpar_snippets_sujos_banco(caminho_db: Path | str | None = None) -> dict[str, int]:
    """Rotina idempotente que remove seções bloqueadas e limpa snippets com `[Description of Image:]`/emojis no banco."""
    alvo_db = _caminho_efetivo(caminho_db)
    stats = {"removidos_bloqueados": 0, "removidos_curtos": 0, "limpos": 0}
    if not alvo_db.exists():
        return stats
    try:
        with _abrir_conexao(alvo_db) as conn:
            linhas = conn.execute(
                "SELECT id, titulo_secao, resumo_1_linha FROM secoes_memoria"
            ).fetchall()
            for r in linhas:
                rid = r["id"]
                tit = str(r["titulo_secao"] or "")
                res_orig = str(r["resumo_1_linha"] or "")
                if _titulo_eh_bloqueado_memoria(tit):
                    conn.execute("DELETE FROM secoes_memoria WHERE id = ?", (rid,))
                    stats["removidos_bloqueados"] += 1
                    continue
                res_limpo = sanitizar_snippet_memoria(res_orig)
                if _resumo_esta_truncado(res_limpo):
                    base_c = _limpar_cauda_truncada(re.sub(r"[.…\s]+$", "", res_limpo))
                    if base_c:
                        res_limpo = base_c + "..."
                if len(res_limpo) < 20:
                    conn.execute("DELETE FROM secoes_memoria WHERE id = ?", (rid,))
                    stats["removidos_curtos"] += 1
                    continue
                if res_limpo != res_orig:
                    conn.execute(
                        "UPDATE secoes_memoria SET resumo_1_linha = ? WHERE id = ?",
                        (res_limpo, rid),
                    )
                    stats["limpos"] += 1
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Saneamento de snippets na memória ignorado ({escape(str(exc))}).[/yellow]")
    return stats


def sincronizar_memoria_incremental(
    pasta: Path | str | None = None,
    caminho_db: Path | str | None = None,
    dry_run: bool = False,
    limpar_sujos: bool = True,
) -> dict[str, Any]:
    """Sincroniza incrementalmente `.md` de episódios em `memoria_editorial.db` usando SHA-256 (zero duplicatas).

    Em `dry_run=True`, apenas inspeciona e informa quantos arquivos seriam processados sem gravar no SQLite.
    """
    pasta_p = Path(pasta) if pasta is not None else Path(config.RESULTADOS_DIR)
    alvo_db = _caminho_efetivo(caminho_db)
    stats: dict[str, Any] = {
        "dry_run": bool(dry_run),
        "arquivos_processados": 0,
        "pendentes_sync": 0,
        "secoes_atualizadas": 0,
        "inalterados": 0,
        "removidos_sujos": 0,
        "limpos_sujos": 0,
        "total_banco": 0,
    }
    if not pasta_p.exists():
        return stats

    candidatos: list[Path] = []
    for arq in sorted(pasta_p.rglob("*.md")):
        if any(part.startswith("_dry_run") or part.startswith(".") for part in arq.parts):
            continue
        if arq.is_file():
            candidatos.append(arq)

    estado_previo: dict[str, tuple[float, int, str]] = {}
    if alvo_db.exists():
        try:
            conn_ro = sqlite3.connect(str(alvo_db), timeout=10.0)
            conn_ro.row_factory = sqlite3.Row
            try:
                existe_tab = conn_ro.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='arquivos_memoria_sincronizados'"
                ).fetchone()
                if existe_tab:
                    for row in conn_ro.execute(
                        "SELECT caminho_relativo, mtime, tamanho, sha256 FROM arquivos_memoria_sincronizados"
                    ).fetchall():
                        estado_previo[str(row["caminho_relativo"])] = (
                            float(row["mtime"] or 0.0),
                            int(row["tamanho"] or 0),
                            str(row["sha256"] or ""),
                        )
                stats["total_banco"] = int(conn_ro.execute("SELECT COUNT(*) FROM secoes_memoria").fetchone()[0])
            finally:
                conn_ro.close()
        except sqlite3.Error:
            pass

    pendentes: list[tuple[Path, str, str, float, int, str]] = []
    for arq in candidatos:
        try:
            bruto_bytes = arq.read_bytes()
            md_txt = bruto_bytes.decode("utf-8")
        except Exception:
            continue
        m_h1 = _RE_TITULO_H1.search(md_txt)
        h1 = m_h1.group(1) if m_h1 else ""
        if not (_RE_PROG_ED.match(arq.stem) or _RE_PROG_ED.match(h1)):
            continue
        try:
            rel = str(arq.resolve().relative_to(pasta_p.resolve())).replace("\\", "/")
        except Exception:
            rel = arq.name
        st_arq = arq.stat()
        mtime_cur = float(st_arq.st_mtime)
        tam_cur = int(st_arq.st_size)
        sha_cur = hashlib.sha256(bruto_bytes).hexdigest()

        prev = estado_previo.get(rel)
        if prev and prev[2] == sha_cur:
            stats["inalterados"] += 1
            continue
        pendentes.append((arq, rel, md_txt, mtime_cur, tam_cur, sha_cur))

    stats["pendentes_sync"] = len(pendentes)
    if dry_run:
        return stats

    if limpar_sujos and alvo_db.exists():
        st_sujos = limpar_snippets_sujos_banco(caminho_db=alvo_db)
        stats["removidos_sujos"] = st_sujos["removidos_bloqueados"] + st_sujos["removidos_curtos"]
        stats["limpos_sujos"] = st_sujos["limpos"]

    if not pendentes and alvo_db.exists():
        stats["total_banco"] = _contar_registros_banco(caminho_db=alvo_db)
        return stats

    agora_iso = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    with _abrir_conexao(alvo_db) as conn:
        for arq, rel, md_txt, mtime_cur, tam_cur, sha_cur in pendentes:
            try:
                dt_fallback = datetime.date.fromtimestamp(mtime_cur)
            except Exception:
                dt_fallback = None
            prog, ed, _ = _extrair_metadados_md(md_txt, nome_arquivo=arq.name, data_fallback=dt_fallback)
            registros = extrair_secoes_para_memoria(
                md_txt,
                nome_arquivo=arq.name,
                programa=prog,
                edicao=ed,
                data_fallback=dt_fallback,
            )
            # Remove antes seções antigas daquele arquivo/episódio para refletir edições manuais sem órfãos nem duplicatas.
            if ed is not None:
                conn.execute(
                    "DELETE FROM secoes_memoria WHERE arquivo_origem = ? OR (lower(programa) = lower(?) AND edicao = ?)",
                    (arq.name, prog, int(ed)),
                )
            else:
                conn.execute("DELETE FROM secoes_memoria WHERE arquivo_origem = ?", (arq.name,))

            for r in registros:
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
            conn.execute(
                """
                INSERT INTO arquivos_memoria_sincronizados (
                    caminho_relativo, arquivo_nome, mtime, tamanho, sha256,
                    programa, edicao, secoes_count, sincronizado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(caminho_relativo) DO UPDATE SET
                    arquivo_nome = excluded.arquivo_nome,
                    mtime = excluded.mtime,
                    tamanho = excluded.tamanho,
                    sha256 = excluded.sha256,
                    programa = excluded.programa,
                    edicao = excluded.edicao,
                    secoes_count = excluded.secoes_count,
                    sincronizado_em = excluded.sincronizado_em
                """,
                (rel, arq.name, mtime_cur, tam_cur, sha_cur, prog, ed, len(registros), agora_iso),
            )
            stats["arquivos_processados"] += 1
            stats["secoes_atualizadas"] += len(registros)
        stats["total_banco"] = int(conn.execute("SELECT COUNT(*) FROM secoes_memoria").fetchone()[0])
    return stats


_RE_EPISODIO_ARQUIVO = re.compile(r"^(.+?)(?:\s+[TS](\d+))?\s+#(\d+)$", re.I)
_RE_NOME_ARQUIVO_DESCARTAR = re.compile(r"(?:_dry_run|_kit(?:\.txt)?|\.prompt(?:\.txt)?|rascunho|draft)", re.I)


def eh_arquivo_episodio_valido(
    nome_arquivo: str,
    programas_validos: list[str] | set[str] | tuple[str, ...] | None = None,
) -> tuple[bool, str, int | None]:
    """Valida se o nome no Drive segue ``<Programa> [T<T>|S<T>] #<Edicao>[.md]`` e pertence aos programas configurados."""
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
    edicao = int(m.group(3))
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


def registrar_drive_id_edicao(
    programa: str,
    edicao: int,
    drive_id: str,
    data_iso: str = "",
    nome_arquivo: str = "",
    caminho_db: Path | str | None = None,
    agora: datetime.datetime | None = None,
) -> bool:
    """Persiste o mapeamento `(programa, edicao) -> drive_id` em `edicoes_drive` (UPSERT atômico)."""
    prog = str(programa or "").strip()
    did = str(drive_id or "").strip()
    try:
        ed_int = int(edicao)
    except (TypeError, ValueError):
        return False
    if not prog or not did or ed_int <= 0:
        return False
    ts = _normalizar_ts_utc_iso(agora)
    dt_limpo = str(data_iso or "").strip()
    arq_limpo = str(nome_arquivo or "").strip()
    try:
        with _SQLITE_ESTADO_LOCK:
            with _abrir_conexao(caminho_db) as conn:
                conn.execute(
                    """
                    INSERT INTO edicoes_drive (programa, edicao, data_iso, drive_id, nome_arquivo, atualizado_em)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(programa, edicao) DO UPDATE SET
                        drive_id = excluded.drive_id,
                        data_iso = CASE WHEN excluded.data_iso <> '' THEN excluded.data_iso ELSE edicoes_drive.data_iso END,
                        nome_arquivo = CASE WHEN excluded.nome_arquivo <> '' THEN excluded.nome_arquivo ELSE edicoes_drive.nome_arquivo END,
                        atualizado_em = excluded.atualizado_em
                    """,
                    (prog, ed_int, dt_limpo, did, arq_limpo, ts),
                )
        return True
    except Exception as exc:
        logger.warning(f"[Drive Cache SQLite] Falha não-bloqueante ao registrar {prog} #{ed_int}: {exc}")
        return False


def obter_drive_id_edicao(
    programa: str,
    edicao: int,
    caminho_db: Path | str | None = None,
) -> str:
    """Consulta o `drive_id` salvo para `(programa, edicao)` em `edicoes_drive` (retorna '' se ausente)."""
    prog = str(programa or "").strip()
    try:
        ed_int = int(edicao)
    except (TypeError, ValueError):
        return ""
    if not prog or ed_int <= 0:
        return ""
    try:
        with _SQLITE_ESTADO_LOCK:
            with _abrir_conexao(caminho_db) as conn:
                row = conn.execute(
                    "SELECT drive_id FROM edicoes_drive WHERE programa = ? AND edicao = ?",
                    (prog, ed_int),
                ).fetchone()
                return str(row["drive_id"] or "") if row else ""
    except Exception as exc:
        logger.debug(f"[Drive Cache SQLite] Falha ao consultar {prog} #{ed_int}: {exc}")
        return ""
