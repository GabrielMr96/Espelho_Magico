"""Configuração central: caminhos absolutos, variáveis de ambiente e config.json."""
import json
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
PACKAGE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")


def _env_bool(nome, padrao=False):
    valor = os.environ.get(nome)
    if valor is None:
        return padrao
    return valor.strip().lower() in ("1", "true", "sim", "yes", "s")


def _env_int(nome, padrao):
    try:
        return int(os.environ.get(nome, padrao))
    except (TypeError, ValueError):
        return padrao


def _env_float(nome, padrao, minimo=0.0):
    val = os.environ.get(nome)
    if val is None or not str(val).strip():
        return max(minimo, float(padrao))
    try:
        num = float(str(val).strip().replace(",", "."))
        return max(minimo, num)
    except (TypeError, ValueError):
        return max(minimo, float(padrao))


def _env_lista(nome):
    return [v.strip() for v in os.environ.get(nome, "").split(",") if v.strip()]


# --- Caminhos (independentes do diretório de execução) ---------------------
# ESPELHO_SECRETS_DIR permite guardar token/credentials fora da pasta sincronizada do OneDrive.
SECRETS_DIR = Path(os.environ.get("ESPELHO_SECRETS_DIR") or BASE_DIR)
TOKEN_PATH = SECRETS_DIR / "token.json"
CREDENTIALS_PATH = SECRETS_DIR / "credentials.json"

LOG_PATH = BASE_DIR / "espelho_magico.log"
RESULTADOS_DIR = BASE_DIR / "resultados_markdown"
DRY_RUN_DIR = RESULTADOS_DIR / "_dry_run"
CACHE_PARTES_DIR = BASE_DIR / ".cache_partes"
CACHE_MODELOS_404_PATH = BASE_DIR / ".cache_modelos_404.json"
CACHE_MODELOS_404_TTL_SEG = _env_int("CACHE_MODELOS_404_TTL_SEG", 86400)
METRICAS_PATH = BASE_DIR / "metricas_execucao.jsonl"
SAUDE_RUNTIME_PATH = BASE_DIR / "saude_runtime.json"
MEMORIA_EDITORIAL_PATH = Path(os.environ.get("MEMORIA_EDITORIAL_PATH") or (BASE_DIR / "memoria_editorial.db"))
FILA_EDICAO_DIR = Path(os.environ.get("FILA_EDICAO_DIR") or (BASE_DIR / "fila_edicao"))
PRONTOS_PUBLICACAO_DIR = Path(os.environ.get("PRONTOS_PUBLICACAO_DIR") or (BASE_DIR / "prontos_publicacao"))
ASSETS_DIR = Path(os.environ.get("ASSETS_DIR") or (BASE_DIR / "assets"))
POS_PRODUCAO_PROCESSADOS_PATH = Path(
    os.environ.get("POS_PRODUCAO_PROCESSADOS_PATH") or (BASE_DIR / "pos_producao_processados.json")
)
DOWNLOADS_DIR = Path(os.environ.get("DOWNLOADS_DIR") or (Path.home() / "Downloads"))
REEL_TRILHA_VOLUME_DB = os.environ.get("REEL_TRILHA_VOLUME_DB", "-10dB").strip() or "-10dB"
PODCAST_TRILHA_VOLUME_DB = os.environ.get("PODCAST_TRILHA_VOLUME_DB", "-24dB").strip() or "-24dB"
REEL_CORTE_FINAL_SEGUNDOS = _env_float("REEL_CORTE_FINAL_SEGUNDOS", 2.8, minimo=0.0)
CONTROLE_GOL_PATH = BASE_DIR / "controle_gol.json"
CONTROLE_AGENDA_GOL_PATH = BASE_DIR / "controle_agenda_gol_contra.json"
CONTROLE_NOTICIAS_PATH = BASE_DIR / "controle_noticias.json"
CONTROLE_FONTES_PATH = BASE_DIR / "controle_fontes.json"
CONTROLE_EDICOES_PATH = BASE_DIR / "controle_edicoes.json"
HISTORICO_PAUTAS_PATH = BASE_DIR / "historico_pautas.json"
PROMPTS_DIR = PACKAGE_DIR / "prompts"
PROMPTS_PODCAST_DIR = Path(os.environ.get("PROMPTS_PODCAST_DIR") or (BASE_DIR / "prompts"))
PROMPT_TEMPLATE_BASE_PATH = Path(os.environ.get("PROMPT_TEMPLATE_BASE_PATH") or (PROMPTS_PODCAST_DIR / "template_base.txt"))
PROMPT_PROGRAMAS_PATH = Path(os.environ.get("PROMPT_PROGRAMAS_PATH") or (PROMPTS_PODCAST_DIR / "programas.json"))
PROMPT_DINAMICAS_PATH = Path(os.environ.get("PROMPT_DINAMICAS_PATH") or (PROMPTS_PODCAST_DIR / "dinamicas.json"))
HISTORICO_DINAMICAS_PATH = BASE_DIR / "historico_dinamicas.json"
CONFIG_JSON_PATH = BASE_DIR / "config.json"

# --- config.json -------------------------------------------------------------
with open(CONFIG_JSON_PATH, "r", encoding="utf-8") as _f:
    _CONFIG = json.load(_f)

MAPEAMENTO_PREFIXOS = _CONFIG["mapeamento_prefixos"]
PARES_FONTES = _CONFIG.get("pares_fontes", [])
PREFIXO_FUTEBOL = _CONFIG.get("prefixo_futebol", "tns sports")
PREFIXOS_INGLES = {p.lower() for p in _CONFIG.get("prefixos_ingles", ["peak"])}
PREFIXOS_DEDUPLICAR_NOTICIAS = {
    p.lower()
    for p in _CONFIG.get(
        "prefixos_deduplicar_noticias",
        ["notícias de segurança", "notícias de entretenimento", "notícias de games"],
    )
}
DICAS_POR_PREFIXO = {k.lower(): v for k, v in _CONFIG.get("dicas_por_prefixo", {}).items()}
FONTES_WEB = {k.lower(): v for k, v in _CONFIG.get("fontes_web", {}).items()}
VERIFICAR_FONTES_WEB = _env_bool("VERIFICAR_FONTES_WEB", True)
FUTEBOL = _CONFIG["futebol"]
CONSOLIDACAO = _CONFIG.get("consolidacao", {})
_PASTA_PROMPTS_TEMP_CFG = (_CONFIG.get("pasta_prompts_temporarios") or "temp_prompts").strip() or "temp_prompts"
_TEMP_PROMPTS_BRUTO = Path(os.environ.get("TEMP_PROMPTS_DIR") or _PASTA_PROMPTS_TEMP_CFG)
TEMP_PROMPTS_DIR = _TEMP_PROMPTS_BRUTO if _TEMP_PROMPTS_BRUTO.is_absolute() else (BASE_DIR / _TEMP_PROMPTS_BRUTO)
_PASTA_KITS_TEMP_CFG = (_CONFIG.get("pasta_kits_temporarios") or "temp_kits").strip() or "temp_kits"
_TEMP_KITS_BRUTO = Path(os.environ.get("TEMP_KITS_DIR") or _PASTA_KITS_TEMP_CFG)
TEMP_KITS_DIR = _TEMP_KITS_BRUTO if _TEMP_KITS_BRUTO.is_absolute() else (BASE_DIR / _TEMP_KITS_BRUTO)

# --- Google ------------------------------------------------------------------
GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/gmail.modify",
]
GOOGLE_DRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
GOOGLE_SCOPES_DRIVE_LEITURA = [*GOOGLE_SCOPES, GOOGLE_DRIVE_READONLY_SCOPE]
GMAIL_LABEL = os.environ.get("GMAIL_LABEL", "Espelho_Magico")
DRIVE_FOLDER_ID = os.environ.get("DRIVE_FOLDER_ID") or None

# --- IA ----------------------------------------------------------------------
GEMINI_API_KEYS = _env_lista("GEMINI_API_KEY")
# GEMINI_MODELS no .env (separado por vírgula) sobrescreve a lista do config.json
GEMINI_MODELS = list(dict.fromkeys(_env_lista("GEMINI_MODELS") or _CONFIG["gemini_models"]))
GEMINI_MAX_OUTPUT_TOKENS = _env_int("GEMINI_MAX_OUTPUT_TOKENS", 0) or None
# Nível de raciocínio interno (LOW reduz drasticamente latência e 504 em cópia literal; "" usa o padrão do modelo).
GEMINI_THINKING_LEVEL = os.environ.get("GEMINI_THINKING_LEVEL", "LOW").strip().upper()
# gemini (padrão) | alt (provedor alternativo abaixo, com Gemini de fallback) | perplexity
IA_PADRAO = os.environ.get("IA_PADRAO", "gemini").lower()
PERPLEXITY_API_KEY = os.environ.get("PERPLEXITY_API_KEY")
PERPLEXITY_MODEL = os.environ.get("PERPLEXITY_MODEL", "sonar-pro")
# Último recurso (opt-in): se o Gemini falhar em tudo, tenta o Perplexity antes de desistir
FALLBACK_PERPLEXITY = _env_bool("FALLBACK_PERPLEXITY", False)

# Provedor alternativo opcional (fora do Google, sem Groq): "anthropic" (Claude) ou "openai" (OpenAI API compatível).
ALT_PROVEDOR = os.environ.get("ALT_PROVEDOR", "").strip().lower()
ALT_API_KEY = os.environ.get("ALT_API_KEY", "").strip()
ALT_MODELO = os.environ.get("ALT_MODELO", "").strip()
ALT_BASE_URL = os.environ.get("ALT_BASE_URL", "").strip()  # vazio = URL oficial do provedor
ALT_MAX_TOKENS = _env_int("ALT_MAX_TOKENS", 16000)
ALT_TIMEOUT = _env_int("ALT_TIMEOUT", 600)
# Se configurado e FALLBACK_ALT=true, entra automaticamente quando o Gemini esgotar as rodadas
FALLBACK_ALT = _env_bool("FALLBACK_ALT", False)

# Timeout por requisição ao Gemini (s). Evita ficar minutos pendurado esperando um 503/504.
GEMINI_TIMEOUT = _env_int("GEMINI_TIMEOUT", 90)
# Timeout reduzido para chamadas leves auxiliares (ex.: auditoria estrutural, compactação).
GEMINI_TIMEOUT_AUX = _env_int("GEMINI_TIMEOUT_AUX", 35)
# Circuit breaker: cooldown (s) ao receber 429 (por chave+modelo) ou 503/504 consecutivo (por modelo).
COOLDOWN_429_SEG = _env_int("COOLDOWN_429_SEG", 60)
COOLDOWN_503_SEG = _env_int("COOLDOWN_503_SEG", 90)

# Política de retentativas (pior caso fica na casa de minutos, não horas).
# As rodadas param no que vier primeiro: MAX_RODADAS ou IA_TEMPO_MAX segundos por extração.
MAX_RODADAS = _env_int("MAX_RODADAS", 8)
BACKOFF_BASE = _env_int("BACKOFF_BASE", 20)
BACKOFF_MAX = _env_int("BACKOFF_MAX", 300)
IA_TEMPO_MAX = _env_int("IA_TEMPO_MAX", 900)
# Pausa curta (s) para tentar novamente os modelos principais em picos de 503 antes de baixar para lite/gemma.
PAUSA_ANTES_DOWNGRADE = _env_int("PAUSA_ANTES_DOWNGRADE", 6)
# Ativa segunda passagem seletiva (reextração de partes rebaixadas + auditoria estrutural/comercial pós-fatiamento).
DUPLA_PASSAGEM_REVISAO = _env_bool("DUPLA_PASSAGEM_REVISAO", True)

# --- Execução ----------------------------------------------------------------
HTML_PRECLEAN = _env_bool("HTML_PRECLEAN", True)
# Tamanho máximo (em caracteres) enviado por requisição à IA. Acima disso, o documento
# é fatiado automaticamente por fronteiras de seção/artigo (auto-split reativo cobre 504/MAX_TOKENS).
MAX_CHARS_POR_CHAMADA = _env_int("MAX_CHARS_POR_CHAMADA", 16000)
PAUSA_ENTRE_GRUPOS = _env_int("PAUSA_ENTRE_GRUPOS", 15)
MAX_WORKERS = _env_int("MAX_WORKERS", 0) or max(1, min(len(GEMINI_API_KEYS), 3))
NOTIFICAR_SOM = _env_bool("NOTIFICAR_SOM", True)
CONDENSAR_CATALOGO_MAX_ITENS = _env_int("CONDENSAR_CATALOGO_MAX_ITENS", 5)
# Compactação factual de matérias muito extensas em mega-edições (>30 KB), preservando 100% das pautas e números.
COMPACTAR_MEGA_EDICAO = _env_bool("COMPACTAR_MEGA_EDICAO", True)
COMPACTAR_MEGA_EDICAO_BYTES = _env_int("COMPACTAR_MEGA_EDICAO_BYTES", 30000)
COMPACTAR_SECAO_MIN_CHARS = _env_int("COMPACTAR_SECAO_MIN_CHARS", 1800)
SALVAR_PROMPT_RENDERIZADO = _env_bool("SALVAR_PROMPT_RENDERIZADO", True)
PROMPT_SAIDA_SUFIXO = os.environ.get("PROMPT_SAIDA_SUFIXO", ".prompt.txt").strip() or ".prompt.txt"
GERAR_KIT_PUBLICACAO = _env_bool("GERAR_KIT_PUBLICACAO", True)
KIT_SAIDA_SUFIXO = os.environ.get("KIT_SAIDA_SUFIXO", "_kit.txt").strip() or "_kit.txt"
KIT_TIMEOUT_SEGUNDOS = _env_int("KIT_TIMEOUT_SEGUNDOS", 45)
MEMORIA_EDITORIAL_ATIVO = _env_bool("MEMORIA_EDITORIAL_ATIVO", True)
MEMORIA_EDITORIAL_MAX_CALLBACKS = _env_int("MEMORIA_EDITORIAL_MAX_CALLBACKS", 3)

# --- Grounding cirúrgico e resultados (100% gratuito RSS+Gemini JSON por padrão) ---
USAR_GOOGLE_SEARCH_NATIVO = _env_bool(
    "USAR_GOOGLE_SEARCH_NATIVO",
    bool(_CONFIG.get("usar_google_search_nativo", False)),
)
USAR_FALLBACK_PERPLEXITY_GROUNDING = _env_bool("USAR_FALLBACK_PERPLEXITY_GROUNDING", False)
GROUNDING_ENTIDADES_CFG = _CONFIG.get("grounding_entidades", {})
GROUNDING_ENTIDADES_ATIVO = _env_bool(
    "GROUNDING_ENTIDADES_ATIVO",
    bool(GROUNDING_ENTIDADES_CFG.get("ativo", True)),
)
GROUNDING_ENTIDADES_PROGRAMAS = _env_lista("GROUNDING_ENTIDADES_PROGRAMAS") or list(
    GROUNDING_ENTIDADES_CFG.get(
        "programas",
        [
            "Gol Contra",
            "Boletim Fora de Ordem",
            "The Out of Order Dispatch",
            "Fechamento de Caixa",
            "Ata de Reunião",
            "Alucinação Sintética",
        ],
    )
)
GROUNDING_ENTIDADES_PERFIS = dict(
    GROUNDING_ENTIDADES_CFG.get(
        "perfis",
        {
            "Gol Contra": "esportes",
            "Boletim Fora de Ordem": "politica_macro",
            "The Out of Order Dispatch": "politica_macro",
            "Fechamento de Caixa": "corporativo_tech",
            "Ata de Reunião": "corporativo_tech",
            "Alucinação Sintética": "corporativo_tech",
        },
    )
)
GROUNDING_ENTIDADES_MAX_POR_PERFIL = dict(
    GROUNDING_ENTIDADES_CFG.get(
        "max_entidades_por_perfil",
        {"esportes": 25, "politica_macro": 15, "corporativo_tech": 15},
    )
)
GROUNDING_ENTIDADES_TIMEOUT = _env_int(
    "GROUNDING_ENTIDADES_TIMEOUT",
    int(GROUNDING_ENTIDADES_CFG.get("timeout_segundos", 25)),
)
GROUNDING_ENTIDADES_MAX_ENTIDADES = _env_int(
    "GROUNDING_ENTIDADES_MAX_ENTIDADES",
    int(GROUNDING_ENTIDADES_CFG.get("max_entidades", 15)),
)
GROUNDING_ENTIDADES_MODELO = os.environ.get(
    "GROUNDING_ENTIDADES_MODELO",
    str(GROUNDING_ENTIDADES_CFG.get("modelo") or ""),
).strip()

AGENDA_RETENCAO_DIAS = _env_int("AGENDA_RETENCAO_DIAS", int(FUTEBOL.get("agenda_retencao_dias", 7)))
AGENDA_JANELA_BUSCA_DIAS = _env_int("AGENDA_JANELA_BUSCA_DIAS", int(FUTEBOL.get("agenda_janela_busca_dias", 3)))
AGENDA_MAX_RESULTADOS_COMPLEMENTARES = _env_int(
    "AGENDA_MAX_RESULTADOS_COMPLEMENTARES",
    int(FUTEBOL.get("agenda_max_resultados_complementares", 8)),
)
AGENDA_TIMEOUT_SEGUNDOS = _env_int("AGENDA_TIMEOUT_SEGUNDOS", int(FUTEBOL.get("agenda_timeout_segundos", 25)))
