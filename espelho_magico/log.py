"""Logging unificado: console (Rich, com cores) + arquivo rotativo (texto puro)."""
import logging
import sys
import threading
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler

from rich.console import Console
from rich.logging import RichHandler
from rich.markup import escape
from rich.text import Text

from . import config

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

console = Console()
logger = logging.getLogger("espelho_magico")
# Filho de 'espelho_magico': sempre gravado em espelho_magico.log e capturável em testes,
# mas só exibido no terminal (RichHandler) quando --verbose (-v) estiver ativo.
log_detalhe = logging.getLogger("espelho_magico.detalhe")
# Relatórios detalhados (ex.: dupla verificação) vão só para o arquivo de log, sem poluir a tela
log_arquivo = logging.getLogger("espelho_magico_relatorio")
log_arquivo.setLevel(logging.INFO)

__all__ = [
    "console",
    "logger",
    "log_detalhe",
    "log_arquivo",
    "escape",
    "configurar_logging",
    "definir_verbose",
    "eh_verbose",
    "contexto_grupo",
]

_contexto = threading.local()
_verbose = False


@contextmanager
def contexto_grupo(rotulo):
    """Prefixa todas as mensagens desta thread com o programa em processamento (ex.: 'Gol Contra #198').

    Com vários programas em paralelo, cada linha do terminal mostra de qual programa ela é.
    """
    anterior = getattr(_contexto, "rotulo", None)
    _contexto.rotulo = rotulo
    try:
        yield
    finally:
        _contexto.rotulo = anterior


class _FiltroContexto(logging.Filter):
    def filter(self, record):
        rotulo = getattr(_contexto, "rotulo", None)
        if rotulo and isinstance(record.msg, str) and not getattr(record, "_com_contexto", False):
            msg = record.msg
            quebras = len(msg) - len(msg.lstrip("\n"))
            record.msg = f"{chr(10) * quebras}[dim]┃[/dim] [bold magenta]{escape(rotulo)}[/bold magenta] [dim]›[/dim] {msg.lstrip(chr(10))}"
            record._com_contexto = True
        return True


class _FiltroTelaVerbose(logging.Filter):
    """Oculta mensagens de `espelho_magico.detalhe` na tela enquanto `--verbose` estiver desligado."""

    def filter(self, record):
        if record.name == "espelho_magico.detalhe":
            return _verbose
        return True


class _FormatterSemMarkup(logging.Formatter):
    """Remove as tags de cor do Rich antes de gravar no arquivo."""

    def format(self, record):
        texto = super().format(record)
        try:
            return Text.from_markup(texto).plain
        except Exception:
            return texto


_configurado = False


def definir_verbose(ativo):
    """Ativa ou desativa a exibição dos logs detalhados no terminal em tempo de execução."""
    global _verbose
    _verbose = bool(ativo)


def eh_verbose():
    return _verbose


def configurar_logging(verbose=False):
    global _configurado
    definir_verbose(verbose)
    if _configurado:
        return
    _configurado = True

    # Root: só recebe WARNING+ de bibliotecas, mas o handler de arquivo grava tudo que propagar.
    root = logging.getLogger()
    root.setLevel(logging.WARNING)
    arquivo = RotatingFileHandler(config.LOG_PATH, maxBytes=500_000, backupCount=3, encoding="utf-8")
    arquivo.setLevel(logging.INFO)
    arquivo.setFormatter(_FormatterSemMarkup("%(asctime)s - %(levelname)s - %(threadName)s - %(message)s"))
    root.addHandler(arquivo)

    filtro_ctx = _FiltroContexto()

    tela = RichHandler(
        console=console,
        markup=True,
        show_time=False,
        show_path=False,
        show_level=False,
        rich_tracebacks=True,
    )
    tela.setLevel(logging.INFO)
    tela.addFilter(_FiltroTelaVerbose())

    logger.setLevel(logging.INFO)
    logger.addHandler(tela)
    logger.addFilter(filtro_ctx)

    log_detalhe.setLevel(logging.INFO)
    log_detalhe.addFilter(filtro_ctx)

    for ruidoso in ("pdfminer", "httpx", "googleapiclient.discovery_cache", "urllib3"):
        logging.getLogger(ruidoso).setLevel(logging.ERROR)
