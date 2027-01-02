"""Configuração central: caminhos absolutos, variáveis de ambiente e config.json."""
import datetime
import json
import logging
import os
import re
import unicodedata
from pathlib import Path

from dotenv import load_dotenv

# Evita dependencia circular com log.py; usa o mesmo nome de logger do projeto.
_logger_cfg = logging.getLogger("EspelhoMagico")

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
def _resolver_runtime_dir(env=None, base_dir=None):
    """Resolve `ESPELHO_RUNTIME_DIR` (criando se definida) ou retorna `base_dir` como padrão."""
    amb = os.environ if env is None else env
    raiz = Path(base_dir) if base_dir is not None else BASE_DIR
    bruto = str(amb.get("ESPELHO_RUNTIME_DIR") or "").strip()
    if not bruto:
        return raiz
    candidato = Path(bruto).expanduser()
    runtime_dir = candidato if candidato.is_absolute() else (raiz / candidato)
    try:
        runtime_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return runtime_dir


def resolver_caminhos_runtime(env=None, base_dir=None):
    """Resolve todos os caminhos de estado runtime, cache e SQLite sob `ESPELHO_RUNTIME_DIR` ou `BASE_DIR`."""
    amb = os.environ if env is None else env
    rt = _resolver_runtime_dir(env=amb, base_dir=base_dir)
    mem_override = str(amb.get("MEMORIA_EDITORIAL_PATH") or "").strip()
    pos_override = str(amb.get("POS_PRODUCAO_PROCESSADOS_PATH") or "").strip()
    return {
        "RUNTIME_DIR": rt,
        "LOG_PATH": rt / "espelho_magico.log",
        "CACHE_PARTES_DIR": rt / ".cache_partes",
        "CACHE_MODELOS_404_PATH": rt / ".cache_modelos_404.json",
        "GROUNDING_CACHE_PATH": rt / ".cache_grounding_entidades.json",
        "METRICAS_PATH": rt / "metricas_execucao.jsonl",
        "SAUDE_RUNTIME_PATH": rt / "saude_runtime.json",
        "MEMORIA_EDITORIAL_PATH": Path(mem_override).expanduser() if mem_override else (rt / "memoria_editorial.db"),
        "POS_PRODUCAO_PROCESSADOS_PATH": (
            Path(pos_override).expanduser() if pos_override else (rt / "pos_producao_processados.json")
        ),
        "CONTROLE_GOL_PATH": rt / "controle_gol.json",
        "CONTROLE_AGENDA_GOL_PATH": rt / "controle_agenda_gol_contra.json",
        "CONTROLE_NOTICIAS_PATH": rt / "controle_noticias.json",
        "CONTROLE_FONTES_PATH": rt / "controle_fontes.json",
        "CONTROLE_EDICOES_PATH": rt / "controle_edicoes.json",
        "HISTORICO_PAUTAS_PATH": rt / "historico_pautas.json",
        "HISTORICO_DINAMICAS_PATH": rt / "historico_dinamicas.json",
    }


# ESPELHO_SECRETS_DIR permite guardar token/credentials fora da pasta sincronizada do OneDrive.
SECRETS_DIR = Path(os.environ.get("ESPELHO_SECRETS_DIR") or BASE_DIR)
TOKEN_PATH = SECRETS_DIR / "token.json"
CREDENTIALS_PATH = SECRETS_DIR / "credentials.json"

_RUNTIME_PATHS = resolver_caminhos_runtime()
RUNTIME_DIR = _RUNTIME_PATHS["RUNTIME_DIR"]
LOG_PATH = _RUNTIME_PATHS["LOG_PATH"]
RESULTADOS_DIR = BASE_DIR / "resultados_markdown"
DRY_RUN_DIR = RESULTADOS_DIR / "_dry_run"
CACHE_PARTES_DIR = _RUNTIME_PATHS["CACHE_PARTES_DIR"]
CACHE_MODELOS_404_PATH = _RUNTIME_PATHS["CACHE_MODELOS_404_PATH"]
GROUNDING_CACHE_PATH = _RUNTIME_PATHS["GROUNDING_CACHE_PATH"]
CACHE_MODELOS_404_TTL_SEG = _env_int("CACHE_MODELOS_404_TTL_SEG", 86400)
METRICAS_PATH = _RUNTIME_PATHS["METRICAS_PATH"]
SAUDE_RUNTIME_PATH = _RUNTIME_PATHS["SAUDE_RUNTIME_PATH"]
MEMORIA_EDITORIAL_PATH = _RUNTIME_PATHS["MEMORIA_EDITORIAL_PATH"]
FILA_EDICAO_DIR = Path(os.environ.get("FILA_EDICAO_DIR") or (BASE_DIR / "fila_edicao"))
PRONTOS_PUBLICACAO_DIR = Path(os.environ.get("PRONTOS_PUBLICACAO_DIR") or (BASE_DIR / "prontos_publicacao"))
ASSETS_DIR = Path(os.environ.get("ASSETS_DIR") or (BASE_DIR / "assets"))
POS_PRODUCAO_PROCESSADOS_PATH = _RUNTIME_PATHS["POS_PRODUCAO_PROCESSADOS_PATH"]
DOWNLOADS_DIR = Path(os.environ.get("DOWNLOADS_DIR") or (Path.home() / "Downloads"))
REEL_TRILHA_VOLUME_DB = os.environ.get("REEL_TRILHA_VOLUME_DB", "-10dB").strip() or "-10dB"
PODCAST_TRILHA_VOLUME_DB = os.environ.get("PODCAST_TRILHA_VOLUME_DB", "-27dB").strip() or "-27dB"
REEL_CORTE_FINAL_SEGUNDOS = _env_float("REEL_CORTE_FINAL_SEGUNDOS", 2.8, minimo=0.0)
CONTROLE_GOL_PATH = _RUNTIME_PATHS["CONTROLE_GOL_PATH"]
CONTROLE_AGENDA_GOL_PATH = _RUNTIME_PATHS["CONTROLE_AGENDA_GOL_PATH"]
CONTROLE_NOTICIAS_PATH = _RUNTIME_PATHS["CONTROLE_NOTICIAS_PATH"]
CONTROLE_FONTES_PATH = _RUNTIME_PATHS["CONTROLE_FONTES_PATH"]
CONTROLE_EDICOES_PATH = _RUNTIME_PATHS["CONTROLE_EDICOES_PATH"]
HISTORICO_PAUTAS_PATH = _RUNTIME_PATHS["HISTORICO_PAUTAS_PATH"]
PROMPTS_DIR = PACKAGE_DIR / "prompts"
PROMPTS_PODCAST_DIR = Path(os.environ.get("PROMPTS_PODCAST_DIR") or (BASE_DIR / "prompts"))
PROMPT_TEMPLATE_BASE_PATH = Path(os.environ.get("PROMPT_TEMPLATE_BASE_PATH") or (PROMPTS_PODCAST_DIR / "template_base.txt"))
PROMPT_PROGRAMAS_PATH = Path(os.environ.get("PROMPT_PROGRAMAS_PATH") or (PROMPTS_PODCAST_DIR / "programas.json"))
PROMPT_DINAMICAS_PATH = Path(os.environ.get("PROMPT_DINAMICAS_PATH") or (PROMPTS_PODCAST_DIR / "dinamicas.json"))
HISTORICO_DINAMICAS_PATH = _RUNTIME_PATHS["HISTORICO_DINAMICAS_PATH"]
CONFIG_JSON_PATH = BASE_DIR / "config.json"

# --- config.json -------------------------------------------------------------
with open(CONFIG_JSON_PATH, "r", encoding="utf-8") as _f:
    _CONFIG = json.load(_f)

MAPEAMENTO_PREFIXOS = _CONFIG["mapeamento_prefixos"]
GRADE_PROGRAMAS = _CONFIG.get("grade_programas", {})
PROMPTS_DINAMICAS_CONFIG = _CONFIG.get("prompts_dinamicas") or {}
DIAS_SEMANA_SIGLAS = ("seg", "ter", "qua", "qui", "sex", "sab", "dom")
TURNOS_VALIDOS_GRADE = ("manha", "tarde", "ambos")
TURNO_HORA_CORTE = 13
_ALIAS_TITULO_GRADE = {
    "ata da reuniao": "ata de reuniao",
}


def _norm_chave_grade(texto):
    sem_ac = "".join(
        ch for ch in unicodedata.normalize("NFKD", (texto or "").strip().lower())
        if not unicodedata.combining(ch)
    )
    norm = " ".join(sem_ac.split())
    return _ALIAS_TITULO_GRADE.get(norm, norm)


def detectar_turno_atual(agora=None):
    """Retorna 'manha' antes das 13h locais e 'tarde' a partir das 13h."""
    ref = agora if agora is not None else datetime.datetime.now()
    return "manha" if ref.hour < TURNO_HORA_CORTE else "tarde"


def sigla_dia_semana(data=None):
    """Retorna sigla ('seg'..'dom') para `datetime.date` ou `datetime.datetime`."""
    if data is None:
        dt = datetime.date.today()
    elif isinstance(data, datetime.datetime):
        dt = data.date()
    else:
        dt = data
    return DIAS_SEMANA_SIGLAS[dt.weekday()]


def obter_regra_grade(titulo_base, grade=None):
    """Busca regra de grade do programa por título canônico (tolerante a acentos/alias)."""
    mapa = GRADE_PROGRAMAS if grade is None else (grade or {})
    alvo = _norm_chave_grade(titulo_base)
    if not alvo or not mapa:
        return None
    for nome, regra in mapa.items():
        if _norm_chave_grade(nome) == alvo and isinstance(regra, dict):
            return regra
    return None


def resolver_turno_programa(programa_cfg, data_ref=None):
    """Resolve o turno efetivo ('manha', 'tarde' ou 'ambos') considerando `turno_por_dia` na data informada.

    Prioriza a chave por dia (`turno_por_dia`, com suporte retrocompativel ao alias `turnos_por_dia`)
    para permitir programas que mudam de janela em dias especificos sem duplicar regras no codigo.
    """
    try:
        regra = obter_regra_grade(programa_cfg) if isinstance(programa_cfg, str) else programa_cfg
        if not isinstance(regra, dict):
            return ""
        dia = sigla_dia_semana(data_ref)
        turno_padrao_raw = str(regra.get("turno") or "").strip().lower()
        turno_padrao = turno_padrao_raw if turno_padrao_raw in TURNOS_VALIDOS_GRADE else ""

        mapa_bruto = regra.get("turno_por_dia")
        if not isinstance(mapa_bruto, dict):
            mapa_bruto = regra.get("turnos_por_dia")
        if isinstance(mapa_bruto, dict):
            turnos_dia = {
                str(k).strip().lower(): str(v).strip().lower()
                for k, v in mapa_bruto.items()
                if str(k).strip()
            }
            if dia in turnos_dia:
                turno_dia = turnos_dia[dia]
                if turno_dia in TURNOS_VALIDOS_GRADE:
                    return turno_dia
                _logger_cfg.warning(
                    f"Turno inválido '{turno_dia}' em turno_por_dia[{dia}]; usando fallback '{turno_padrao or 'indefinido'}'."
                )
        return turno_padrao
    except Exception as exc:
        _logger_cfg.warning(f"Falha ao resolver turno do programa ({exc}); usando fallback seguro.")
        return ""


def validar_grade_programas(grade=None, logger_obj=None):
    """Valida turnos declarados em `grade_programas` (`manha`, `tarde`, `ambos`) e emite aviso claro se inválidos."""
    mapa = GRADE_PROGRAMAS if grade is None else (grade or {})
    log_ref = logger_obj or _logger_cfg
    avisos = []
    if not isinstance(mapa, dict):
        return avisos

    for nome, regra in mapa.items():
        try:
            if not isinstance(regra, dict):
                msg = f"Configuração de grade inválida para '{nome}': esperado objeto JSON."
                avisos.append(msg)
                log_ref.warning(msg)
                continue

            turno_base = str(regra.get("turno") or "").strip().lower()
            if turno_base and turno_base not in TURNOS_VALIDOS_GRADE:
                msg = (
                    f"Grade '{nome}': turno padrão inválido '{turno_base}' "
                    f"(esperado: {', '.join(TURNOS_VALIDOS_GRADE)})."
                )
                avisos.append(msg)
                log_ref.warning(msg)

            mapa_dia = regra.get("turno_por_dia")
            if not isinstance(mapa_dia, dict):
                mapa_dia = regra.get("turnos_por_dia")
            if isinstance(mapa_dia, dict):
                for dia_k, turno_v in mapa_dia.items():
                    dia_norm = str(dia_k).strip().lower()
                    turno_norm = str(turno_v or "").strip().lower()
                    if dia_norm not in DIAS_SEMANA_SIGLAS:
                        msg = f"Grade '{nome}': dia inválido '{dia_k}' em turno_por_dia."
                        avisos.append(msg)
                        log_ref.warning(msg)
                    if turno_norm not in TURNOS_VALIDOS_GRADE:
                        msg = (
                            f"Grade '{nome}': turno inválido '{turno_v}' em turno_por_dia['{dia_k}'] "
                            f"(esperado: {', '.join(TURNOS_VALIDOS_GRADE)})."
                        )
                        avisos.append(msg)
                        log_ref.warning(msg)

            mapa_obrig = regra.get("fontes_obrigatorias_por_dia")
            if isinstance(mapa_obrig, dict):
                for dia_k, fontes_v in mapa_obrig.items():
                    dia_norm = str(dia_k).strip().lower()
                    dia_int_valido = dia_norm.isdigit() and 0 <= int(dia_norm) <= 6
                    if dia_norm not in DIAS_SEMANA_SIGLAS and not dia_int_valido:
                        msg = f"Grade '{nome}': dia inválido '{dia_k}' em fontes_obrigatorias_por_dia."
                        avisos.append(msg)
                        log_ref.warning(msg)
                    if not isinstance(fontes_v, list):
                        msg = f"Grade '{nome}': fontes_obrigatorias_por_dia['{dia_k}'] deve ser lista."
                        avisos.append(msg)
                        log_ref.warning(msg)
        except Exception as exc:
            msg = f"Erro ao validar grade de '{nome}': {exc}"
            avisos.append(msg)
            log_ref.warning(msg)
    return avisos


def programa_elegivel_na_grade(titulo_base, data=None, turno="todos", grade=None):
    """Verifica se o programa roda no dia/turno informados. Retorna `(elegivel, motivo_se_nao)`."""
    try:
        regra = obter_regra_grade(titulo_base, grade=grade)
        if not regra:
            return True, ""
        dia = sigla_dia_semana(data)
        dias_cfg = [str(d).strip().lower() for d in (regra.get("dias_semana") or []) if str(d).strip()]
        if dias_cfg and dia not in dias_cfg:
            return False, f"fora da grade de {dia}"
        turno_prog = resolver_turno_programa(regra, data_ref=data)
        turno_sel = (turno or "").strip().lower()
        if turno_sel and turno_sel != "todos" and turno_prog and turno_prog != "ambos" and turno_prog != turno_sel:
            return False, f"turno '{turno_prog}' (rodando turno '{turno_sel}')"
        return True, ""
    except Exception as exc:
        _logger_cfg.warning(f"Falha ao checar elegibilidade de '{titulo_base}' ({exc}); liberando por fail-open.")
        return True, ""


def listar_programas_na_grade(data=None, turno="todos", grade=None):
    """Lista os títulos da grade elegíveis na data e turno informados."""
    mapa = GRADE_PROGRAMAS if grade is None else (grade or {})
    saida = []
    for nome in mapa:
        ok, _ = programa_elegivel_na_grade(nome, data=data, turno=turno, grade=mapa)
        if ok:
            saida.append(nome)
    return saida


validar_grade_programas(GRADE_PROGRAMAS)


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
FONTES_SEM_RESTRICAO_TURNO = {
    str(k).strip().lower()
    for k in (_CONFIG.get("fontes_sem_restricao_turno") or [])
    if str(k).strip()
} | {
    chave.lower()
    for chave, cfg_w in FONTES_WEB.items()
    if isinstance(cfg_w, dict) and str(cfg_w.get("turno_override") or "").strip().lower() == "ambos"
}


def _resolver_chave_dia_flex(mapa, dia_sigla, dia_idx):
    """Lê valor de dicionário por sigla ('seg'..'dom') ou índice inteiro/string ('0'..'6')."""
    if not isinstance(mapa, dict):
        return None
    for k, v in mapa.items():
        k_norm = str(k).strip().lower()
        if k_norm == dia_sigla or (dia_idx is not None and k_norm == str(dia_idx)):
            return v
    return None


def obter_fontes_obrigatorias_programa(programa_cfg, data_ref=None, grade=None):
    """Retorna `(obrigatorias, complementares)` para `programa_cfg` na data informada.

    Permite impedir que fontes complementares (como RSS/ESPN no Gol Contra em dias úteis)
    disparem uma edição antes da chegada da fonte principal obrigatória.
    """
    try:
        regra = obter_regra_grade(programa_cfg, grade=grade) if isinstance(programa_cfg, str) else programa_cfg
        if not isinstance(regra, dict):
            return [], {"rss"}
        dt = data_ref
        if isinstance(dt, datetime.datetime):
            dt = dt.date()
        elif dt is None:
            dt = datetime.date.today()
        dia_sigla = sigla_dia_semana(dt)
        dia_idx = dt.weekday()

        mapa_obrig = regra.get("fontes_obrigatorias_por_dia")
        bruto_obrig = _resolver_chave_dia_flex(mapa_obrig, dia_sigla, dia_idx)
        obrigatorias = [
            str(f).strip().lower()
            for f in (bruto_obrig or [])
            if str(f).strip()
        ]
        comp_cfg = regra.get("fontes_complementares")
        complementares = (
            {str(c).strip().lower() for c in comp_cfg if str(c).strip()}
            if isinstance(comp_cfg, (list, tuple, set)) and comp_cfg
            else {"rss"}
        )
        return obrigatorias, complementares
    except Exception as exc:
        _logger_cfg.warning(f"Falha ao obter fontes obrigatórias ({exc}); liberando por fail-open.")
        return [], {"rss"}


def fonte_isenta_de_turno(chaves_fontes, fontes_isentas=None):
    """Retorna True se todas as chaves informadas forem isentas de restrição de turno na grade."""
    try:
        isentas = (
            {str(x).strip().lower() for x in fontes_isentas if str(x).strip()}
            if fontes_isentas is not None
            else FONTES_SEM_RESTRICAO_TURNO
        )
        chaves = [str(c).strip().lower() for c in (chaves_fontes or []) if str(c).strip()]
        return bool(chaves) and all(c in isentas for c in chaves)
    except Exception:
        return False


def fontes_independentes_do_programa(titulo_base, mapeamento=None, fontes_isentas=None):
    """Lista chaves de fontes do programa configuradas como independentes/isentas de turno."""
    try:
        mapa = MAPEAMENTO_PREFIXOS if mapeamento is None else (mapeamento or {})
        isentas = (
            {str(x).strip().lower() for x in fontes_isentas if str(x).strip()}
            if fontes_isentas is not None
            else FONTES_SEM_RESTRICAO_TURNO
        )
        alvo = _norm_chave_grade(titulo_base)
        if not alvo or not isentas:
            return set()
        return {
            str(pref).strip().lower()
            for pref, dest in mapa.items()
            if _norm_chave_grade(dest) == alvo and str(pref).strip().lower() in isentas
        }
    except Exception:
        return set()
VERIFICAR_FONTES_WEB = _env_bool("VERIFICAR_FONTES_WEB", True)
PROCESSAR_PEAK_WEEKEND_READER = _env_bool(
    "PROCESSAR_PEAK_WEEKEND_READER",
    bool(_CONFIG.get("processar_peak_weekend_reader", True)),
)
FUTEBOL = _CONFIG["futebol"]
CONSOLIDACAO = _CONFIG.get("consolidacao", {})
CONSOLIDACAO_PADROES_ENQUETE_EXTRAS = list(CONSOLIDACAO.get("padroes_enquete_audiencia_extras") or [])
CONSOLIDACAO_PADROES_METATEXTO = list(CONSOLIDACAO.get("padroes_secao_metatexto") or [])
CONSOLIDACAO_PADROES_GABARITO_AUSENTE_QUIZ = list(
    CONSOLIDACAO.get("padroes_gabarito_ausente_quiz") or []
)
CONSOLIDACAO_QUIZ_SPOILER_LIMIAR = float(
    CONSOLIDACAO.get("quiz_spoiler_limiar_sobreposicao", 0.45)
)
CONSOLIDACAO_PREFIXOS_APOSTO_PARENTETICO_REDUNDANTE = list(
    CONSOLIDACAO.get("prefixos_aposto_parentetico_redundante") or []
)
CONSOLIDACAO_SUBSTITUICOES_MANCHETE_SEM_LASTRO = list(
    CONSOLIDACAO.get("substituicoes_manchete_sem_lastro") or []
)
CONSOLIDACAO_PADROES_H3_GEOGRAFICO_AUXILIAR = list(
    CONSOLIDACAO.get("padroes_h3_agrupamento_geografico_auxiliar") or []
)
CONSOLIDACAO_PADROES_ASSUNTO_ERRATA_REENVIO = list(
    CONSOLIDACAO.get("padroes_assunto_errata_reenvio") or []
)
CONSOLIDACAO_PADROES_BULLETS_OCOS = list(CONSOLIDACAO.get("padroes_bullets_ocos") or [])
CONSOLIDACAO_PADROES_AUTOPROMOCAO_NEWSLETTER = list(
    CONSOLIDACAO.get("padroes_autopromocao_newsletter") or []
)
CONSOLIDACAO_GIRO_DEDUP_LIMIAR_CONTENCAO = float(CONSOLIDACAO.get("giro_dedup_limiar_contencao", 0.45))
CONSOLIDACAO_GIRO_DEDUP_MIN_TOKENS = max(1, int(CONSOLIDACAO.get("giro_dedup_min_tokens_comuns", 3)))
CONSOLIDACAO_PARAGRAFO_REDUNDANTE_LIMIAR = float(
    CONSOLIDACAO.get("paragrafo_redundante_limiar_sobreposicao", 0.42)
)
CONSOLIDACAO_PARAGRAFO_REDUNDANTE_MIN_TOKENS = max(
    2, int(CONSOLIDACAO.get("paragrafo_redundante_min_tokens_comuns", 6))
)
CONSOLIDACAO_PADROES_CLICKBAIT_SEM_SUJEITO = list(
    CONSOLIDACAO.get("padroes_secao_clickbait_sem_sujeito") or []
)
CONSOLIDACAO_PADROES_LISTA_VAZIA = list(CONSOLIDACAO.get("padroes_secao_lista_vazia") or [])
CONSOLIDACAO_PALAVRAS_INGLES_SOLTAS_PT = list(CONSOLIDACAO.get("palavras_ingles_soltas_pt") or [])
CONSOLIDACAO_FUSAO_EVENTO_MIN_ENTIDADES = max(
    2, int(CONSOLIDACAO.get("fusao_evento_min_entidades", 3))
)
CONSOLIDACAO_FUSAO_EVENTO_MIN_CORPO_TOKENS = max(
    3, int(CONSOLIDACAO.get("fusao_evento_min_corpo_tokens", 6))
)
CONSOLIDACAO_FUSAO_EVENTO_RATIO_CORPO = float(
    CONSOLIDACAO.get("fusao_evento_ratio_corpo", 0.22)
)
CONSOLIDACAO_PADROES_TITULO_NEWSLETTER_VAZADO = list(
    CONSOLIDACAO.get("padroes_titulo_newsletter_vazado") or []
)
CONSOLIDACAO_PADROES_TAGS_ENTIDADE_VAZADAS = list(
    CONSOLIDACAO.get("padroes_tags_entidade_vazadas") or []
)
CONSOLIDACAO_PADROES_FUTURO_TEMPORAL = list(
    CONSOLIDACAO.get("padroes_futuro_temporal") or []
)
CONSOLIDACAO_PADROES_TITULO_ENQUETE = list(
    CONSOLIDACAO.get("padroes_titulo_enquete") or []
)
CONSOLIDACAO_SECOES_ESTRUTURAIS_PRESERVAR_H3 = list(
    CONSOLIDACAO.get("secoes_estruturais_preservar_h3") or []
)
CONSOLIDACAO_SUBSECOES_ANALITICAS_EXTRAS = list(
    CONSOLIDACAO.get("subsecoes_analiticas_extras") or []
)
CONSOLIDACAO_PROMOCAO_H3_LIMIAR_INTERSECAO = float(
    CONSOLIDACAO.get("promocao_h3_limiar_intersecao", 0.15)
)
CONSOLIDACAO_GIRO_PODA_LIMIAR_PREDICADO = float(
    CONSOLIDACAO.get("giro_poda_limiar_predicado", 0.25)
)
CONSOLIDACAO_GIRO_PODA_MIN_TOKENS_PREDICADO = max(
    1, int(CONSOLIDACAO.get("giro_poda_min_tokens_predicado", 2))
)
CONSOLIDACAO_SECOES_NOTAS_DEDUP_EXTRAS = list(CONSOLIDACAO.get("secoes_notas_dedup_extras") or [])
CONSOLIDACAO_CARGOS_MANDATO_VIGENTE = list(CONSOLIDACAO.get("cargos_mandato_vigente") or [])
CONSOLIDACAO_TITULOS_COLUNA_NEWSLETTER_PROIBIDOS = list(
    CONSOLIDACAO.get("titulos_coluna_newsletter_proibidos") or []
)
CONSOLIDACAO_ROTULO_DESTAQUES_INTERNACIONAIS_MERCADO = str(
    CONSOLIDACAO.get("rotulo_destaques_internacionais_mercado") or "**Destaques internacionais**"
).strip()
CONSOLIDACAO_PREFIXOS_TITULO_PESQUISA_SUSPEITA = list(
    CONSOLIDACAO.get("prefixos_titulo_pesquisa_suspeita") or []
)
CONSOLIDACAO_INSTITUTOS_PESQUISA_REAIS = list(
    CONSOLIDACAO.get("institutos_pesquisa_reais") or []
)
CONSOLIDACAO_TERMOS_ENQUETE_CORPO_SUSPEITA = list(
    CONSOLIDACAO.get("termos_enquete_corpo_suspeita") or []
)
CONSOLIDACAO_SUJEITOS_GENERICOS_GIRO = list(
    CONSOLIDACAO.get("sujeitos_genericos_giro") or []
)
CONSOLIDACAO_PADROES_ATRIBUICAO_PODCAST_TERCEIROS = list(
    CONSOLIDACAO.get("padroes_atribuicao_podcast_terceiros") or []
)
CONSOLIDACAO_PADROES_QUIZ_VISUAL = list(
    CONSOLIDACAO.get("padroes_quiz_visual") or []
)
CONSOLIDACAO_PADROES_PRIMEIRA_PESSOA_NEWSLETTER = list(
    CONSOLIDACAO.get("padroes_primeira_pessoa_newsletter") or []
)
CONSOLIDACAO_STOPWORDS_DOMINIO_PROMOCAO_H3 = list(
    CONSOLIDACAO.get("stopwords_dominio_promocao_h3") or []
)
CONSOLIDACAO_MARCAS_AMPLAS_PROMOCAO_H3 = list(
    CONSOLIDACAO.get("marcas_amplas_promocao_h3") or []
)
QA_SEVERIDADES = dict(CONSOLIDACAO.get("qa_severidades") or {})
CONSOLIDACAO_GIRO_PREFIXOS_GENERICOS = list(CONSOLIDACAO.get("giro_prefixos_categoria_genericos") or [])
CONSOLIDACAO_GIRO_MAX_BULLETS_SEM_H3 = max(
    2, int(CONSOLIDACAO.get("giro_max_bullets_sem_h3", 12))
)
CONSOLIDACAO_ESCAPAR_CIFROES_SAIDA = bool(
    CONSOLIDACAO.get("escapar_cifroes_markdown_saida", False)
)
CONSOLIDACAO_GIRO_TAM_BLOCO = max(
    2, int(CONSOLIDACAO.get("giro_tamanho_bloco_agrupamento", 5))
)
CONSOLIDACAO_GIRO_SUBTITULOS_NEUTROS_POR_PROGRAMA = dict(
    CONSOLIDACAO.get("giro_subtitulos_neutros_por_programa") or {}
)
CONSOLIDACAO_GIRO_SUBCATEGORIAS_POR_PROGRAMA = dict(
    CONSOLIDACAO.get("giro_subcategorias_por_programa") or {}
)
CONSOLIDACAO_SUBSTITUIR_BASTIDORES_ATIVO = bool(
    CONSOLIDACAO.get("substituir_bastidores_ativo", True)
)
CONSOLIDACAO_SUBSTITUICAO_BASTIDORES_PADRAO = str(
    CONSOLIDACAO.get("substituicao_bastidores_padrao") or "articulações internas"
)
CONSOLIDACAO_SUBSTITUICOES_BASTIDORES_CONTEXTUAIS = list(
    CONSOLIDACAO.get("substituicoes_bastidores_contextuais") or []
)
CONSOLIDACAO_PREFIXOS_GUARDA_CHUVA_NAO_ABSORVER = list(
    CONSOLIDACAO.get("prefixos_secao_guarda_chuva_nao_absorver") or []
)
CONSOLIDACAO_PORTAIS_VETADOS_ATRIBUICAO = list(
    CONSOLIDACAO.get("portais_vetados_atribuicao") or []
)
CONSOLIDACAO_PREFIXOS_H3_GUARDA_CHUVA_PROMOVER = list(
    CONSOLIDACAO.get("prefixos_h3_guarda_chuva_promover") or []
)
CONSOLIDACAO_TITULOS_EXCLUIDOS_REQUENTAMENTO = list(
    CONSOLIDACAO.get("titulos_excluidos_requentamento") or []
)
CONSOLIDACAO_CARGOS_VIGENTES_REFERENCIA = dict(
    CONSOLIDACAO.get("cargos_vigentes_referencia") or {}
)
CONSOLIDACAO_SUBSTITUICOES_PROSA_NAO_CITADA = dict(
    CONSOLIDACAO.get("substituicoes_prosa_nao_citada") or {}
)
CONSOLIDACAO_ALIASES_TITULOS_PTBR = dict(
    CONSOLIDACAO.get("aliases_titulos_ptbr") or {}
)
CONSOLIDACAO_ALIASES_EMPRESAS_B3 = dict(
    CONSOLIDACAO.get("aliases_empresas_b3") or {}
)
CONSOLIDACAO_SUBTITULOS_CONTINUIDADE_NAO_PROMOVER = list(
    CONSOLIDACAO.get("subtitulos_continuidade_nao_promover") or []
)
CONSOLIDACAO_GIRO_ROTULOS_RECAP_GENERICOS = list(
    CONSOLIDACAO.get("giro_rotulos_recap_genericos") or []
)
CONSOLIDACAO_PADROES_SCORE_DECIMAL_PTBR = list(
    CONSOLIDACAO.get("padroes_score_decimal_ptbr") or []
)
CONSOLIDACAO_COLUNAS_NEWSLETTER_PERMITIDAS = dict(
    CONSOLIDACAO.get("colunas_newsletter_permitidas") or {}
)
CONSOLIDACAO_PADROES_DESPEDIDA_NEWSLETTER = list(
    CONSOLIDACAO.get("padroes_despedida_newsletter") or []
)
CONSOLIDACAO_EXPRESSOES_REDUPLICADAS_PERMITIDAS = list(
    CONSOLIDACAO.get("expressoes_reduplicadas_permitidas") or []
)
CONSOLIDACAO_PADROES_GIRO_TEASER_VAZIO = list(
    CONSOLIDACAO.get("padroes_giro_teaser_vazio") or []
)
CONSOLIDACAO_LISTA_LONGA_RESUMO_PT = str(
    CONSOLIDACAO.get("lista_longa_resumo_pt")
    or "- **Demais itens ({omitidos}):** outras movimentações menores do período."
)
CONSOLIDACAO_LISTA_LONGA_RESUMO_EN = str(
    CONSOLIDACAO.get("lista_longa_resumo_en")
    or "- **Other items ({omitidos}):** other smaller items from the period."
)
CONSOLIDACAO_LISTA_LONGA_INLINE_PT = str(
    CONSOLIDACAO.get("lista_longa_inline_pt")
    or ", além de outros {omitidos} itens menores do período."
)
CONSOLIDACAO_LISTA_LONGA_INLINE_EN = str(
    CONSOLIDACAO.get("lista_longa_inline_en")
    or ", along with {omitidos} other smaller items from the period."
)
PROMPTS_HIGIENE = dict(_CONFIG.get("prompts_higiene") or {})
PROMPTS_TERMOS_BANIDOS_PT = list(PROMPTS_HIGIENE.get("termos_banidos_pt") or [])
PROMPTS_TERMOS_BANIDOS_EN = list(PROMPTS_HIGIENE.get("termos_banidos_en") or [])
PROMPTS_META_TALK_VIDEO_PT = list(PROMPTS_HIGIENE.get("meta_talk_video_pt") or [])
CONSOLIDACAO_DESTAQUE_CURTO_GIRO_ATIVO = bool(CONSOLIDACAO.get("destaque_curto_giro_ativo", True))
CONSOLIDACAO_DESTAQUE_CURTO_GIRO_MAX_CHARS = max(
    80, int(CONSOLIDACAO.get("destaque_curto_giro_max_chars", 280))
)
CONSOLIDACAO_DESTAQUE_CURTO_GIRO_PROTEGIDOS = list(
    CONSOLIDACAO.get("destaque_curto_giro_titulos_protegidos") or []
)
CONSOLIDACAO_LISTA_LONGA_MIN_ITENS = max(
    6, int(CONSOLIDACAO.get("lista_longa_materia_min_itens", 12))
)
CONSOLIDACAO_LISTA_LONGA_MAX_PRESERVAR = max(
    3, int(CONSOLIDACAO.get("lista_longa_materia_max_preservar", 8))
)
CONSOLIDACAO_LISTA_LONGA_PROTEGIDOS = list(
    CONSOLIDACAO.get("lista_longa_materia_titulos_protegidos") or []
)
ARBITRAGEM_CRUZADA_PTBR = dict(_CONFIG.get("arbitragem_cruzada_ptbr") or {})
TRIAGEM_EDITORIAL = _CONFIG.get("triagem_editorial", {})
BLACKLIST_GUIAS_GAMES = list(TRIAGEM_EDITORIAL.get("blacklist_guias_games") or [])
TERMOS_CINEMA_ANIME_BLOQUEADOS_GAMES = list(TRIAGEM_EDITORIAL.get("termos_cinema_anime_bloqueados_games") or [])
FRANQUIAS_AUDIOVISUAL_BLOQUEADAS_GAMES = list(
    TRIAGEM_EDITORIAL.get("franquias_audiovisual_bloqueadas_games") or []
)
URL_PADROES_CINEMA_ANIME_GAMES = list(TRIAGEM_EDITORIAL.get("url_padroes_cinema_anime_games") or [])
TERMOS_FOCO_GAME_EXCECAO = list(TRIAGEM_EDITORIAL.get("termos_foco_game_excecao") or [])
TERMOS_HARDWARE_EXCECAO_GAMES = list(TRIAGEM_EDITORIAL.get("termos_hardware_excecao_games") or [])
TERMOS_ESPORTE_BLOQUEADOS_PIPOCA = list(TRIAGEM_EDITORIAL.get("termos_esporte_bloqueados_pipoca") or [])
TERMOS_AUDIOVISUAL_EXCECAO_PIPOCA = list(TRIAGEM_EDITORIAL.get("termos_audiovisual_excecao_pipoca") or [])
PROGRAMAS_COM_FILTRO_EVERGREEN = list(TRIAGEM_EDITORIAL.get("programas_com_filtro_evergreen") or [])
PADROES_TITULO_EVERGREEN = list(TRIAGEM_EDITORIAL.get("padroes_titulo_evergreen") or [])
TRIAGEM_LIMIAR_CLUSTER_EVENTO = _env_float(
    "TRIAGEM_LIMIAR_CLUSTER_EVENTO",
    float(TRIAGEM_EDITORIAL.get("limiar_cluster_evento", 0.45)),
    minimo=0.1,
)
ORCAMENTOS_PROMPTS = dict(_CONFIG.get("orcamentos_prompts") or {})
TRIAGEM_LLM_LOTE = dict(_CONFIG.get("triagem_llm_lote") or {})
CACHE_TRIAGEM_LOTE_DIR = BASE_DIR / str(TRIAGEM_LLM_LOTE.get("diretorio_cache") or ".cache_triagem_lote")
MEMORIA_EDITORIAL_CFG = _CONFIG.get("memoria_editorial", {})
MEMORIA_INDEXACAO_AUTOMATICA_AO_RODAR = _env_bool(
    "MEMORIA_INDEXACAO_AUTOMATICA_AO_RODAR",
    bool(MEMORIA_EDITORIAL_CFG.get("indexacao_automatica_ao_rodar", True)),
)
MEMORIA_FORMATO_CALLBACK_PT = str(
    MEMORIA_EDITORIAL_CFG.get("formato_callback_pt")
    or "> *Contexto anterior ({programa}{edicao_str}, {data_br}): {texto}*"
)
MEMORIA_FORMATO_CALLBACK_EN = str(
    MEMORIA_EDITORIAL_CFG.get("formato_callback_en")
    or "> *Previously on edition{edicao_str} ({data_en}): {texto}*"
)
MEMORIA_FORMATO_CALLBACK_EN_SEM_EDICAO = str(
    MEMORIA_EDITORIAL_CFG.get("formato_callback_en_sem_edicao")
    or "> *Previously on {programa} ({data_en}): {texto}*"
)
MEMORIA_MARCAS_TERMOS_AMPLOS_EXTRAS = list(MEMORIA_EDITORIAL_CFG.get("marcas_termos_amplos_extras") or [])
MEMORIA_STOPLIST_ENTIDADES_GENERICAS = list(MEMORIA_EDITORIAL_CFG.get("stoplist_entidades_genericas") or [])
MEMORIA_BLOCKLIST_TITULOS_GENERICOS = list(MEMORIA_EDITORIAL_CFG.get("blocklist_titulos_genericos") or [])
MEMORIA_LIMITE_RESUMO_CHARS = max(
    80,
    _env_int("MEMORIA_LIMITE_RESUMO_CHARS", int(MEMORIA_EDITORIAL_CFG.get("limite_resumo_chars", 280))),
)
MEMORIA_SCORE_MINIMO_MESMO_PROGRAMA = _env_float(
    "MEMORIA_SCORE_MINIMO_MESMO_PROGRAMA",
    float(MEMORIA_EDITORIAL_CFG.get("score_minimo_mesmo_programa", 6.0)),
    minimo=0.5,
)
MEMORIA_SCORE_MINIMO_CROSS_PROGRAMA = _env_float(
    "MEMORIA_SCORE_MINIMO_CROSS_PROGRAMA",
    float(MEMORIA_EDITORIAL_CFG.get("score_minimo_cross_programa", 7.0)),
    minimo=0.5,
)
MEMORIA_EXIGIR_ENTIDADE_MANCHETE_CROSS = _env_bool(
    "MEMORIA_EXIGIR_ENTIDADE_MANCHETE_CROSS",
    bool(MEMORIA_EDITORIAL_CFG.get("exigir_entidade_manchete_cross_programa", True)),
)
MEMORIA_EXIGIR_ENTIDADE_MANCHETE_MESMO = _env_bool(
    "MEMORIA_EXIGIR_ENTIDADE_MANCHETE_MESMO",
    bool(MEMORIA_EDITORIAL_CFG.get("exigir_entidade_manchete_mesmo_programa", True)),
)
MEMORIA_PALAVRAS_FINAIS_INVALIDAS_EXTRAS = list(
    MEMORIA_EDITORIAL_CFG.get("palavras_finais_invalidas_resumo_extras") or []
)
MEMORIA_ENTIDADES_ESPORTIVAS_RECORRENTES = list(
    MEMORIA_EDITORIAL_CFG.get("entidades_esportivas_recorrentes") or []
)
MEMORIA_ANTIREQUENTAMENTO_ATIVO = _env_bool(
    "MEMORIA_ANTIREQUENTAMENTO_ATIVO",
    bool(MEMORIA_EDITORIAL_CFG.get("antirequentamento_ativo", True)),
)
MEMORIA_ANTIREQUENTAMENTO_DIAS = max(
    1,
    _env_int("MEMORIA_ANTIREQUENTAMENTO_DIAS", int(MEMORIA_EDITORIAL_CFG.get("antirequentamento_dias", 3))),
)
MEMORIA_ANTIREQUENTAMENTO_GIRO_SINGLE_ENTITY_ATIVO = _env_bool(
    "MEMORIA_ANTIREQUENTAMENTO_GIRO_SINGLE_ENTITY_ATIVO",
    bool(MEMORIA_EDITORIAL_CFG.get("antirequentamento_giro_single_entity_ativo", True)),
)
MEMORIA_ANTIREQUENTAMENTO_GIRO_MAX_CHARS = max(
    120,
    int(MEMORIA_EDITORIAL_CFG.get("antirequentamento_giro_max_chars", 320)),
)
MEMORIA_ANTIREQUENTAMENTO_GIRO_MIN_STEMS = max(
    2,
    int(MEMORIA_EDITORIAL_CFG.get("antirequentamento_giro_min_stems_tematicos", 3)),
)
MEMORIA_PADROES_IDENTIFICADOR_INEDITO = list(
    MEMORIA_EDITORIAL_CFG.get("padroes_identificador_inedito") or []
)
MEMORIA_ANTIREQUENTAMENTO_LIMIAR_TITULO = _env_float(
    "MEMORIA_ANTIREQUENTAMENTO_LIMIAR_TITULO",
    float(MEMORIA_EDITORIAL_CFG.get("antirequentamento_limiar_titulo", 0.72)),
    minimo=0.3,
)
MEMORIA_ANTIREQUENTAMENTO_LIMIAR_RESUMO = _env_float(
    "MEMORIA_ANTIREQUENTAMENTO_LIMIAR_RESUMO",
    float(MEMORIA_EDITORIAL_CFG.get("antirequentamento_limiar_resumo", 0.45)),
    minimo=0.1,
)
MEMORIA_ANTIREQUENTAMENTO_MIN_TOKENS = max(
    1,
    _env_int("MEMORIA_ANTIREQUENTAMENTO_MIN_TOKENS", int(MEMORIA_EDITORIAL_CFG.get("antirequentamento_min_tokens_comuns", 3))),
)
MEMORIA_ANTIREQUENTAMENTO_RATIO_PREDICADO = _env_float(
    "MEMORIA_ANTIREQUENTAMENTO_RATIO_PREDICADO",
    float(MEMORIA_EDITORIAL_CFG.get("antirequentamento_ratio_predicado", 0.35)),
    minimo=0.1,
)
MEMORIA_ANTIREQUENTAMENTO_TERMOS_ATUALIZACAO = list(
    MEMORIA_EDITORIAL_CFG.get("antirequentamento_termos_atualizacao") or []
)
MEMORIA_ANTIREQUENTAMENTO_TERMOS_DESFECHO = list(
    MEMORIA_EDITORIAL_CFG.get("antirequentamento_termos_desfecho") or []
)
MEMORIA_SINONIMOS_BILINGUES_ANTIREQUENTAMENTO = dict(
    MEMORIA_EDITORIAL_CFG.get("sinonimos_bilingues_antirequentamento") or {}
)
MEMORIA_MAX_IDADE_DIAS_CALLBACK = max(
    1,
    _env_int("MEMORIA_MAX_IDADE_DIAS_CALLBACK", int(MEMORIA_EDITORIAL_CFG.get("max_idade_dias_callback", 180))),
)
MEMORIA_SECOES_BLOQUEADAS_CALLBACK = list(
    MEMORIA_EDITORIAL_CFG.get("secoes_bloqueadas_callback") or []
)
_MEMORIA_ALT_CFG = _CONFIG.get("memoria", {}) if isinstance(_CONFIG.get("memoria"), dict) else {}
MEMORIA_JUIZ_SEMANTICO_ATIVO = _env_bool(
    "MEMORIA_JUIZ_SEMANTICO_ATIVO",
    bool(
        MEMORIA_EDITORIAL_CFG.get(
            "juiz_semantico_ativo",
            _MEMORIA_ALT_CFG.get("juiz_semantico_ativo", True),
        )
    ),
)
MEMORIA_JUIZ_MAX_CANDIDATOS_SECAO = max(
    1,
    _env_int(
        "MEMORIA_JUIZ_MAX_CANDIDATOS_SECAO",
        int(
            MEMORIA_EDITORIAL_CFG.get(
                "juiz_semantico_max_candidatos_por_secao",
                _MEMORIA_ALT_CFG.get("juiz_semantico_max_candidatos_por_secao", 2),
            )
        ),
    ),
)
MEMORIA_JUIZ_TIMEOUT_SEGUNDOS = max(
    5,
    _env_int(
        "MEMORIA_JUIZ_TIMEOUT_SEGUNDOS",
        int(
            MEMORIA_EDITORIAL_CFG.get(
                "juiz_semantico_timeout_segundos",
                _MEMORIA_ALT_CFG.get("juiz_semantico_timeout_segundos", 25),
            )
        ),
    ),
)
MEMORIA_JUIZ_FALLBACK_SCORE_MINIMO = _env_float(
    "MEMORIA_JUIZ_FALLBACK_SCORE_MINIMO",
    float(
        MEMORIA_EDITORIAL_CFG.get(
            "juiz_semantico_fallback_score_minimo",
            _MEMORIA_ALT_CFG.get("juiz_semantico_fallback_score_minimo", 20.0),
        )
    ),
    minimo=0.0,
)
MEMORIA_PADROES_CONFLITO_SAIDA = list(
    MEMORIA_EDITORIAL_CFG.get("padroes_conflito_status_saida")
    or _MEMORIA_ALT_CFG.get("padroes_conflito_status_saida")
    or []
)
MEMORIA_PADROES_CONFLITO_ATIVO = list(
    MEMORIA_EDITORIAL_CFG.get("padroes_conflito_status_ativo")
    or _MEMORIA_ALT_CFG.get("padroes_conflito_status_ativo")
    or []
)
POS_PRODUCAO_CFG = _CONFIG.get("pos_producao", {})
POS_PRODUCAO_MAX_WORKERS = max(1, _env_int("POS_PRODUCAO_MAX_WORKERS", int(POS_PRODUCAO_CFG.get("max_workers", 2))))
REEL_CARD_FINAL_ATIVO = _env_bool(
    "REEL_CARD_FINAL_ATIVO",
    bool(POS_PRODUCAO_CFG.get("card_final_ativo", True)),
)
REEL_CARD_FINAL_DURACAO_SEG = _env_float(
    "REEL_CARD_FINAL_DURACAO_SEG",
    float(POS_PRODUCAO_CFG.get("card_final_duracao_segundos", 2.5)),
    minimo=0.5,
)
POS_PRODUCAO_JANELA_SUGESTAO_HORAS = _env_float(
    "POS_PRODUCAO_JANELA_SUGESTAO_HORAS",
    float(POS_PRODUCAO_CFG.get("janela_sugestao_episodio_horas", 18.0)),
    minimo=1.0,
)
RSS_CFG = _CONFIG.get("rss_config", {})
RSS_USER_AGENT = os.environ.get(
    "RSS_USER_AGENT",
    str(RSS_CFG.get("user_agent") or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
).strip()
RSS_MAX_RETRIES = max(0, _env_int("RSS_MAX_RETRIES", int(RSS_CFG.get("max_retries", 3))))
RSS_BACKOFF_FACTOR = _env_float("RSS_BACKOFF_FACTOR", float(RSS_CFG.get("backoff_factor", 0.6)), minimo=0.0)
RSS_RETENCAO_DIAS = max(
    1,
    _env_int(
        "RSS_RETENCAO_DIAS",
        int(RSS_CFG.get("rss_retencao_dias", _CONFIG.get("rss_retencao_dias", 60))),
    ),
)
RSS_DOMINIOS_SEM_PAGINACAO = list(
    RSS_CFG.get("dominios_sem_paginacao") or ["feeds.feedburner.com", "br.ign.com", "ge.globo.com"]
)


def obter_config_triagem(titulo_base="", cfg_override=None):
    """Retorna parâmetros da triagem em dois níveis para `titulo_base`, com fallback seguro."""
    padrao_hard = {
        "max_destaques": 5,
        "max_giro_items": 10,
        "max_giro_chars": 450,
        "paragrafos_destaque": "2-3",
    }
    try:
        cfg_global = TRIAGEM_EDITORIAL if isinstance(TRIAGEM_EDITORIAL, dict) else {}
        padrao = cfg_global.get("padrao") if isinstance(cfg_global.get("padrao"), dict) else {}
        por_prog = cfg_global.get("por_programa") if isinstance(cfg_global.get("por_programa"), dict) else {}
        merged = {**padrao_hard, **padrao}

        alvo = _norm_chave_grade(titulo_base)
        if alvo and por_prog:
            for nome_prog, dados_prog in por_prog.items():
                if _norm_chave_grade(nome_prog) == alvo and isinstance(dados_prog, dict):
                    merged.update(dados_prog)
                    break

        if isinstance(cfg_override, dict):
            for k in (
                "max_destaques",
                "max_giro_items",
                "max_giro_chars",
                "paragrafos_destaque",
                "limiar_cluster_evento",
            ):
                if cfg_override.get(k) is not None:
                    merged[k] = cfg_override[k]

        return {
            "max_destaques": max(1, int(merged.get("max_destaques", 5))),
            "max_giro_items": max(0, int(merged.get("max_giro_items", 10))),
            "max_giro_chars": max(120, int(merged.get("max_giro_chars", 450))),
            "paragrafos_destaque": str(merged.get("paragrafos_destaque") or "2-3").strip() or "2-3",
            "limiar_cluster_evento": round(
                max(0.1, float(merged.get("limiar_cluster_evento", TRIAGEM_LIMIAR_CLUSTER_EVENTO))),
                4,
            ),
        }
    except Exception:
        return padrao_hard
_PASTA_PROMPTS_TEMP_CFG = (_CONFIG.get("pasta_prompts_temporarios") or "temp_prompts").strip() or "temp_prompts"
_TEMP_PROMPTS_BRUTO = Path(os.environ.get("TEMP_PROMPTS_DIR") or _PASTA_PROMPTS_TEMP_CFG)
TEMP_PROMPTS_DIR = _TEMP_PROMPTS_BRUTO if _TEMP_PROMPTS_BRUTO.is_absolute() else (BASE_DIR / _TEMP_PROMPTS_BRUTO)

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
# Cooldown mais curto em chamadas JSON auxiliares (triagem, grounding, juiz, auditor) para não travar a rodada.
COOLDOWN_503_AUX_SEG = _env_int(
    "COOLDOWN_503_AUX_SEG",
    int(_CONFIG.get("cooldown_503_aux_segundos", 20)),
)
# Limiar de falhas consecutivas para abrir circuit breaker em chamadas auxiliares (1 = 504/timeout já protege threads irmãs).
CIRCUIT_BREAKER_AUX_LIMIAR_FALHAS = max(
    1,
    _env_int(
        "CIRCUIT_BREAKER_AUX_LIMIAR_FALHAS",
        int(_CONFIG.get("circuit_breaker_aux_limiar_falhas", 1)),
    ),
)
# Cadeia titular para papéis auxiliares JSON leves (Juiz Memória e Auditor Semântico): helium -> flash-lite -> 3-flash.
GEMINI_MODELOS_AUX_JSON = list(
    dict.fromkeys(
        _env_lista("GEMINI_MODELOS_AUX_JSON")
        or _CONFIG.get("modelos_auxiliares_json")
        or [
            "gemini-helium",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-flash-lite-latest",
            "gemini-3-flash-preview",
        ]
    )
)
MEMORIA_JUIZ_MODELOS = list(
    MEMORIA_EDITORIAL_CFG.get("juiz_semantico_modelos") or GEMINI_MODELOS_AUX_JSON
)
QA_AUDITOR_SEMANTICO_MODELOS = list(
    _CONFIG.get("qa_auditor_semantico_modelos") or GEMINI_MODELOS_AUX_JSON
)

# --- Geração local automática de Título + Descrição HTML do Spotify ----------
SPOTIFY_COPY_CFG = dict(_CONFIG.get("spotify_copy") or {})
SPOTIFY_COPY_ATIVO = _env_bool(
    "SPOTIFY_COPY_ATIVO",
    bool(SPOTIFY_COPY_CFG.get("ativo", True)),
)
SPOTIFY_SAIDA_SUFIXO = (
    os.environ.get("SPOTIFY_SAIDA_SUFIXO")
    or str(SPOTIFY_COPY_CFG.get("sufixo_saida") or ".spotify.txt")
).strip() or ".spotify.txt"
SPOTIFY_COPY_PROMPT_PT = str(
    SPOTIFY_COPY_CFG.get("prompt_pt") or "prompts/spotify_pt_br_universal.md"
).strip()
SPOTIFY_COPY_PROMPT_EN = str(
    SPOTIFY_COPY_CFG.get("prompt_en") or "prompts/spotify_en_the_out_of_order_dispatch.md"
).strip()
SPOTIFY_COPY_MAX_TITULO_PT = max(
    30, int(SPOTIFY_COPY_CFG.get("max_chars_titulo_pt", 95))
)
SPOTIFY_COPY_MAX_TITULO_EN = max(
    30, int(SPOTIFY_COPY_CFG.get("max_chars_titulo_en", 95))
)
SPOTIFY_COPY_MAX_CHARS_P1 = max(
    40, int(SPOTIFY_COPY_CFG.get("max_chars_p1", 120))
)
SPOTIFY_COPY_MAX_CHARS_P1_TOLERANCIA = max(
    SPOTIFY_COPY_MAX_CHARS_P1,
    int(SPOTIFY_COPY_CFG.get("max_chars_p1_tolerancia_pos_retry", 135)),
)
SPOTIFY_COPY_MAX_CHARS_P2 = max(
    120, int(SPOTIFY_COPY_CFG.get("max_chars_p2", 300))
)
SPOTIFY_COPY_MAX_CHARS_P2_TOLERANCIA = max(
    SPOTIFY_COPY_MAX_CHARS_P2,
    int(SPOTIFY_COPY_CFG.get("max_chars_p2_tolerancia_pos_retry", 330)),
)
SPOTIFY_COPY_MAX_RETRIES = max(
    0, int(SPOTIFY_COPY_CFG.get("max_retries_validacao", 1))
)
SPOTIFY_COPY_TIMEOUT = max(
    5, _env_int("SPOTIFY_COPY_TIMEOUT", int(SPOTIFY_COPY_CFG.get("timeout_s", 25)))
)
SPOTIFY_COPY_TEMPERATURE = float(SPOTIFY_COPY_CFG.get("temperature", 0.3))
SPOTIFY_COPY_MODELOS = list(
    dict.fromkeys(
        _env_lista("SPOTIFY_COPY_MODELOS")
        or SPOTIFY_COPY_CFG.get("modelos")
        or [
            "gemini-3-flash-preview",
            "gemini-helium",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-flash-lite-latest",
        ]
    )
)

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
UNIFICAR_AUTOMATICO = _env_bool(
    "UNIFICAR_AUTOMATICO",
    bool(_CONFIG.get("unificar_automatico", True)),
)
NOTIFICAR_POPUP_WINDOWS = _env_bool(
    "NOTIFICAR_POPUP_WINDOWS",
    bool(_CONFIG.get("notificar_popup_windows", True)),
)
CONDENSAR_CATALOGO_MAX_ITENS = _env_int("CONDENSAR_CATALOGO_MAX_ITENS", 5)
# Compactação factual de matérias muito extensas em mega-edições (>30 KB), preservando 100% das pautas e números.
COMPACTAR_MEGA_EDICAO = _env_bool("COMPACTAR_MEGA_EDICAO", True)
COMPACTAR_MEGA_EDICAO_BYTES = _env_int("COMPACTAR_MEGA_EDICAO_BYTES", 30000)
COMPACTAR_SECAO_MIN_CHARS = _env_int("COMPACTAR_SECAO_MIN_CHARS", 1800)
SALVAR_PROMPT_RENDERIZADO = _env_bool("SALVAR_PROMPT_RENDERIZADO", True)
PROMPT_SAIDA_SUFIXO = os.environ.get("PROMPT_SAIDA_SUFIXO", ".prompt.txt").strip() or ".prompt.txt"
MEMORIA_EDITORIAL_ATIVO = _env_bool("MEMORIA_EDITORIAL_ATIVO", True)
MEMORIA_EDITORIAL_MAX_CALLBACKS = _env_int("MEMORIA_EDITORIAL_MAX_CALLBACKS", 3)

# --- Grounding cirúrgico e resultados (100% gratuito RSS+Gemini JSON por padrão) ---
USAR_GOOGLE_SEARCH_NATIVO = _env_bool(
    "USAR_GOOGLE_SEARCH_NATIVO",
    bool(_CONFIG.get("usar_google_search_nativo", False)),
)
QA_AUTO_REPARO_ATIVO = _env_bool(
    "QA_AUTO_REPARO_ATIVO",
    bool(_CONFIG.get("qa_auto_reparo_ativo", True)),
)
QA_AUTO_REPARO_MAX_TENTATIVAS = max(
    0,
    _env_int("QA_AUTO_REPARO_MAX_TENTATIVAS", int(_CONFIG.get("qa_auto_reparo_max_tentativas", 1))),
)
QA_AUDITOR_SEMANTICO_ATIVO = _env_bool(
    "QA_AUDITOR_SEMANTICO_ATIVO",
    bool(_CONFIG.get("qa_auditor_semantico_ativo", True)),
)
QA_AUDITOR_SEMANTICO_TIMEOUT_SEGUNDOS = max(
    5,
    _env_int(
        "QA_AUDITOR_SEMANTICO_TIMEOUT_SEGUNDOS",
        int(_CONFIG.get("qa_auditor_semantico_timeout_segundos", 25)),
    ),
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
GROUNDING_ENTIDADES_MODELOS = list(GROUNDING_ENTIDADES_CFG.get("modelos") or [])
GROUNDING_RSS_MAX_DIAS = _env_int(
    "GROUNDING_RSS_MAX_DIAS",
    int(GROUNDING_ENTIDADES_CFG.get("rss_max_dias", 90)),
)
GROUNDING_CACHE_TTL_HORAS = _env_float(
    "GROUNDING_CACHE_TTL_HORAS",
    float(GROUNDING_ENTIDADES_CFG.get("cache_ttl_horas", 48)),
    minimo=0.0,
)
GROUNDING_NAO_PESSOAS_EXTRAS = list(GROUNDING_ENTIDADES_CFG.get("nao_pessoas_extras") or [])
GROUNDING_PAISES_BLOQUEADOS_EXTRAS = list(GROUNDING_ENTIDADES_CFG.get("paises_bloqueados_extras") or [])
GROUNDING_ESTADIOS_LOCAIS_EXTRAS = list(GROUNDING_ENTIDADES_CFG.get("estadios_locais_extras") or [])
GROUNDING_VINCULOS_GENERICOS_EXTRAS = list(GROUNDING_ENTIDADES_CFG.get("vinculos_genericos_bloqueados_extras") or [])
GROUNDING_VINCULOS_GENERICOS_IGNORAR = list(GROUNDING_ENTIDADES_CFG.get("vinculos_genericos_ignorar") or [])
GROUNDING_INCLUIR_MES_ANO_QUERY = bool(GROUNDING_ENTIDADES_CFG.get("incluir_mes_ano_query", True))
GROUNDING_PRESERVAR_VINCULO_TEXTO = bool(GROUNDING_ENTIDADES_CFG.get("preservar_vinculo_explicito_texto", True))
GROUNDING_SILENCIAR_CONFLITO_EX = bool(GROUNDING_ENTIDADES_CFG.get("silenciar_conflito_prefixo_ex", True))
GROUNDING_SILENCIAR_CONFLITO_APELIDO = bool(GROUNDING_ENTIDADES_CFG.get("silenciar_conflito_apelido_curto", True))
GROUNDING_PADROES_NEGOCIACAO_ABERTA = list(GROUNDING_ENTIDADES_CFG.get("padroes_negociacao_aberta") or [])
GROUNDING_CARGOS_EX_NORMALIZACAO = list(GROUNDING_ENTIDADES_CFG.get("cargos_ex_normalizacao") or [])
GROUNDING_CONFLITO_CONTEXTO_FUNCAO = dict(
    GROUNDING_ENTIDADES_CFG.get("conflito_contexto_termos_funcao") or {}
)
GROUNDING_POSICOES_ESPORTIVAS_PROTEGIDAS = list(
    GROUNDING_ENTIDADES_CFG.get("posicoes_esportivas_parenteses_protegidos") or []
)
GROUNDING_NOMES_UNICOS_AMBIGUOS = list(
    GROUNDING_ENTIDADES_CFG.get("nomes_unicos_ambiguos") or []
)
GROUNDING_CARGOS_OBSOLETOS_ENTIDADES = dict(
    GROUNDING_ENTIDADES_CFG.get("cargos_obsoletos_entidades") or {}
)
GROUNDING_INSERIR_ANCORA_TOPO = bool(
    GROUNDING_ENTIDADES_CFG.get("inserir_ancora_vinculos_topo", False)
)

AGENDA_RETENCAO_DIAS = _env_int("AGENDA_RETENCAO_DIAS", int(FUTEBOL.get("agenda_retencao_dias", 7)))
AGENDA_JANELA_BUSCA_DIAS = _env_int("AGENDA_JANELA_BUSCA_DIAS", int(FUTEBOL.get("agenda_janela_busca_dias", 3)))
AGENDA_MAX_RESULTADOS_COMPLEMENTARES = _env_int(
    "AGENDA_MAX_RESULTADOS_COMPLEMENTARES",
    int(FUTEBOL.get("agenda_max_resultados_complementares", 8)),
)
AGENDA_TIMEOUT_SEGUNDOS = _env_int("AGENDA_TIMEOUT_SEGUNDOS", int(FUTEBOL.get("agenda_timeout_segundos", 25)))
AGENDA_RSS_MAX_DIAS = _env_int("AGENDA_RSS_MAX_DIAS", int(FUTEBOL.get("agenda_rss_max_dias", 7)))

# --- Extração Estruturada JSON v7.4.0 (10/10 programas, com fallback v6.x) --
EXTRACAO_ESTRUTURADA_V7_CFG = dict(_CONFIG.get("extracao_estruturada_v7") or {})
EXTRACAO_V7_ATIVO = _env_bool(
    "EXTRACAO_V7_ATIVO",
    bool(EXTRACAO_ESTRUTURADA_V7_CFG.get("ativo", True)),
)
_EXTRACAO_V7_LISTA_PADRAO = [
    "Pipoca Vencida",
    "Controle Quebrado",
    "Hackeando o Problema",
    "Gol Contra",
    "Ata de Reunião",
    "Alucinação Sintética",
    "Diagnóstico Sincero",
    "Boletim Fora de Ordem",
    "Fechamento de Caixa",
    "The Out of Order Dispatch",
]
EXTRACAO_V7_PROGRAMAS_ATIVOS = list(
    EXTRACAO_ESTRUTURADA_V7_CFG.get("programas_ativos")
    or EXTRACAO_ESTRUTURADA_V7_CFG.get("programas_habilitados")
    or _EXTRACAO_V7_LISTA_PADRAO
)
EXTRACAO_V7_PROGRAMAS_HABILITADOS = EXTRACAO_V7_PROGRAMAS_ATIVOS
EXTRACAO_V7_PROGRAMAS_COM_AGENDA = list(
    EXTRACAO_ESTRUTURADA_V7_CFG.get("programas_com_agenda") or ["Gol Contra"]
)
EXTRACAO_V7_PROGRAMAS_COM_QUIZ = list(
    EXTRACAO_ESTRUTURADA_V7_CFG.get("programas_com_quiz")
    or ["Boletim Fora de Ordem", "The Out of Order Dispatch"]
)
EXTRACAO_V7_PROGRAMAS_COM_MERCADO = list(
    EXTRACAO_ESTRUTURADA_V7_CFG.get("programas_com_mercado")
    or ["Boletim Fora de Ordem", "Fechamento de Caixa", "The Out of Order Dispatch"]
)
EXTRACAO_V7_TITULOS_AGENDA = dict(
    EXTRACAO_ESTRUTURADA_V7_CFG.get("titulos_agenda_por_programa")
    or {"Gol Contra": "Agenda Esportiva", "padrao": "Agenda"}
)
EXTRACAO_V7_TITULOS_MERCADO = dict(
    EXTRACAO_ESTRUTURADA_V7_CFG.get("titulos_mercado_por_programa")
    or {"The Out of Order Dispatch": "Markets", "padrao": "Fechamento de Mercado"}
)
EXTRACAO_V7_TITULOS_GIRO = dict(
    EXTRACAO_ESTRUTURADA_V7_CFG.get("titulos_giro_por_programa")
    or {
        "Boletim Fora de Ordem": "Giro de Notícias",
        "The Out of Order Dispatch": "Quick Picks",
        "padrao": "Giro Rápido",
    }
)
EXTRACAO_V7_FALLBACK_LEGADO = bool(
    EXTRACAO_ESTRUTURADA_V7_CFG.get("fallback_legado_em_erro", True)
)
EXTRACAO_V7_MAX_BULLETS_BLOCO = max(
    2, int(EXTRACAO_ESTRUTURADA_V7_CFG.get("max_bullets_por_bloco", 6))
)
EXTRACAO_V7_MAX_OPCOES_QUIZ = max(
    4, int(EXTRACAO_ESTRUTURADA_V7_CFG.get("max_opcoes_quiz", 10))
)
EXTRACAO_V7_MAX_CHARS_ENTRADA_UNICA = max(
    8000, int(EXTRACAO_ESTRUTURADA_V7_CFG.get("max_chars_entrada_unica_v7", 22000))
)
EXTRACAO_V7_TIMEOUT = _env_int(
    "EXTRACAO_V7_TIMEOUT",
    int(EXTRACAO_ESTRUTURADA_V7_CFG.get("timeout_s", GEMINI_TIMEOUT)),
)
EXTRACAO_V7_MAX_RETRIES_QUALIDADE = max(
    0, int(EXTRACAO_ESTRUTURADA_V7_CFG.get("max_retries_qualidade", 1))
)
EXTRACAO_V7_MIN_TRUNCADOS_REJEITAR = max(
    1, int(EXTRACAO_ESTRUTURADA_V7_CFG.get("min_paragrafos_truncados_rejeitar", 2))
)
EXTRACAO_V7_MIN_TITULOS_EN_REJEITAR = max(
    1, int(EXTRACAO_ESTRUTURADA_V7_CFG.get("min_titulos_en_rejeitar_pt", 2))
)
EXTRACAO_V7_RATIO_BLOCOS_EN_REJEITAR = float(
    EXTRACAO_ESTRUTURADA_V7_CFG.get("ratio_blocos_en_rejeitar_pt", 0.30)
)
EXTRACAO_V7_MIN_COBERTURA_RATIO = float(
    EXTRACAO_ESTRUTURADA_V7_CFG.get("min_cobertura_ratio", 0.60)
)
EXTRACAO_V7_MIN_ITENS_ENTRADA_COBERTURA = max(
    3, int(EXTRACAO_ESTRUTURADA_V7_CFG.get("min_itens_entrada_cobertura", 5))
)
EXTRACAO_V7_MIN_CHARS_SAIDA_6_ENTRADAS = max(
    500, int(EXTRACAO_ESTRUTURADA_V7_CFG.get("min_chars_saida_com_6_entradas", 2200))
)
EXTRACAO_V7_FALLBACK_COBERTURA_SEVERA_RATIO = float(
    EXTRACAO_ESTRUTURADA_V7_CFG.get("fallback_cobertura_severa_ratio", 0.40)
)


def programa_usa_extracao_v7(programa: str, forcar_v7: bool | None = None, idioma: str = "pt") -> bool:
    """Decide se o programa entra no motor JSON v7 preservando isolamento de idioma PT-BR vs EN-CA."""
    prog_n = _norm_chave_grade(programa)
    eh_prog_en = _programa_eh_temporada_en(programa)
    # Barreira de idioma: programa PT-BR não pode rodar sob idioma="en" no motor v7.
    if str(idioma or "pt").strip().lower().startswith("en") and not eh_prog_en:
        return False
    if forcar_v7 is False:
        return False
    if forcar_v7 is True:
        return True
    if not EXTRACAO_V7_ATIVO:
        return False
    habilitados = {_norm_chave_grade(p) for p in (EXTRACAO_V7_PROGRAMAS_HABILITADOS or []) if str(p).strip()}
    return prog_n in habilitados


def programa_v7_usa_agenda(programa: str) -> bool:
    """Retorna True somente se o programa prevê bloco de agenda na extração v7."""
    prog_n = _norm_chave_grade(programa)
    if not prog_n:
        return False
    habilitados = {_norm_chave_grade(p) for p in (EXTRACAO_V7_PROGRAMAS_COM_AGENDA or []) if str(p).strip()}
    return prog_n in habilitados


def programa_v7_usa_quiz(programa: str) -> bool:
    """Retorna True somente se o programa prevê quadro de quiz factual na extração v7."""
    prog_n = _norm_chave_grade(programa)
    if not prog_n:
        return False
    habilitados = {_norm_chave_grade(p) for p in (EXTRACAO_V7_PROGRAMAS_COM_QUIZ or []) if str(p).strip()}
    return prog_n in habilitados


def programa_v7_usa_mercado(programa: str) -> bool:
    """Retorna True somente se o programa prevê bloco opcional de `Fechamento de Mercado` / `Markets`."""
    prog_n = _norm_chave_grade(programa)
    if not prog_n:
        return False
    habilitados = {_norm_chave_grade(p) for p in (EXTRACAO_V7_PROGRAMAS_COM_MERCADO or []) if str(p).strip()}
    return prog_n in habilitados


def titulo_agenda_programa_v7(programa: str) -> str:
    """Resolve o título da seção `##` de agenda sem hardcoding esportivo fora de `Gol Contra`."""
    prog_n = _norm_chave_grade(programa)
    mapa = EXTRACAO_V7_TITULOS_AGENDA if isinstance(EXTRACAO_V7_TITULOS_AGENDA, dict) else {}
    for nome_prog, tit in mapa.items():
        if _norm_chave_grade(nome_prog) == prog_n and str(tit or "").strip():
            return str(tit).strip()
    return str(mapa.get("padrao") or "Agenda").strip()


def titulo_mercado_programa_v7(programa: str, idioma: str = "pt") -> str:
    """Resolve o título da seção `##` de mercado (`Markets` em EN-CA ou `Fechamento de Mercado` em PT-BR)."""
    prog_n = _norm_chave_grade(programa)
    mapa = EXTRACAO_V7_TITULOS_MERCADO if isinstance(EXTRACAO_V7_TITULOS_MERCADO, dict) else {}
    for nome_prog, tit in mapa.items():
        if _norm_chave_grade(nome_prog) == prog_n and str(tit or "").strip():
            return str(tit).strip()
    if str(idioma or "pt").strip().lower().startswith("en"):
        return "Markets"
    return str(mapa.get("padrao") or "Fechamento de Mercado").strip()


def titulo_giro_programa_v7(programa: str, idioma: str = "pt") -> str:
    """Resolve o título da seção `##` de giro (`Giro de Notícias`, `Quick Picks` ou `Giro Rápido`)."""
    prog_n = _norm_chave_grade(programa)
    mapa = EXTRACAO_V7_TITULOS_GIRO if isinstance(EXTRACAO_V7_TITULOS_GIRO, dict) else {}
    for nome_prog, tit in mapa.items():
        if _norm_chave_grade(nome_prog) == prog_n and str(tit or "").strip():
            return str(tit).strip()
    if str(idioma or "pt").strip().lower().startswith("en"):
        return "Quick Picks"
    return str(mapa.get("padrao") or "Giro Rápido").strip()


# --- Controle de temporadas e virada anual (v7.3.0-alpha) --------------------
SPOTIFY_COPY_FALLBACKS_P3_PT = list(
    (dict(_CONFIG.get("spotify_copy") or {})).get("fallbacks_p3_pt") or []
)

TEMPORADAS_CFG = dict(_CONFIG.get("temporadas") or {})
TEMPORADAS_ATIVO = bool(TEMPORADAS_CFG.get("ativo", True))
TEMPORADAS_DATA_VIRADA = str(TEMPORADAS_CFG.get("data_virada") or "2027-01-01").strip()
TEMPORADAS_PT_BR = dict(TEMPORADAS_CFG.get("pt_br") or {})
TEMPORADAS_EN = dict(TEMPORADAS_CFG.get("en") or {})
TEMPORADAS_PROGRAMAS_EN = list(
    TEMPORADAS_CFG.get("programas_en") or ["The Out of Order Dispatch"]
)

_RE_NOME_ARQUIVO_EDICAO_TEMPORADA = re.compile(
    r"^(.*?)(?:\s+([TS])(\d+))?\s+#(\d+)(?:\.[A-Za-z0-9._-]+)?$",
    re.I,
)


def _programa_eh_temporada_en(programa: str) -> bool:
    prog_n = _norm_chave_grade(programa)
    if not prog_n:
        return False
    if "out of order dispatch" in prog_n:
        return True
    progs_en = {_norm_chave_grade(p) for p in (TEMPORADAS_PROGRAMAS_EN or []) if str(p).strip()}
    return prog_n in progs_en


def obter_regra_temporada_programa(
    programa: str,
    data_ref=None,
) -> dict:
    """Retorna temporada base, temporada alvo e tag interna (`T3`/`S2`) para `programa` na data `data_ref`.

    Por quê: até 31/12/2026 os arquivos mantêm o formato legado sem tag (`#<N>`). A partir da data de virada
    (`2027-01-01`), arquivos internos passam a usar `T3 #1` (PT-BR) e `S2 #1` (EN) para evitar colisão com
    edições `#1` de temporadas anteriores, enquanto a camada do ouvinte exibe sempre `#1` limpo.
    """
    import datetime as _dt

    eh_en = _programa_eh_temporada_en(programa)
    bloco = TEMPORADAS_EN if eh_en else TEMPORADAS_PT_BR
    temp_base = max(1, int(bloco.get("temporada_atual", 1 if eh_en else 2)))
    temp_virada = max(temp_base, int(bloco.get("temporada_apos_virada", temp_base + 1)))
    prefixo = str(bloco.get("prefixo_tag") or ("S" if eh_en else "T")).strip().upper() or ("S" if eh_en else "T")

    if isinstance(data_ref, _dt.datetime):
        dt_ref = data_ref.date()
    elif isinstance(data_ref, _dt.date):
        dt_ref = data_ref
    elif isinstance(data_ref, str) and re.match(r"^\d{4}-\d{2}-\d{2}", data_ref.strip()):
        try:
            dt_ref = _dt.date.fromisoformat(data_ref.strip()[:10])
        except ValueError:
            dt_ref = _dt.date.today()
    else:
        dt_ref = _dt.date.today()

    try:
        dt_virada = _dt.date.fromisoformat(str(TEMPORADAS_DATA_VIRADA or "2027-01-01")[:10])
    except ValueError:
        dt_virada = _dt.date(2027, 1, 1)

    virou = bool(TEMPORADAS_ATIVO and dt_ref >= dt_virada)
    temp_alvo = temp_virada if virou else temp_base
    return {
        "eh_en": eh_en,
        "temporada_base": temp_base,
        "temporada_alvo": temp_alvo,
        "virou": virou,
        "prefixo_tag": prefixo,
        "tag_arquivo": f"{prefixo}{temp_alvo}" if virou else "",
        "data_virada": dt_virada.isoformat(),
    }


def parsear_nome_edicao_arquivo(nome: str) -> tuple[str, int | None, int | None]:
    """Extrai `(programa, temporada_explicita, numero_edicao)` de `<Programa> #<N>` ou `<Programa> T3 #<N>` / `S2 #<N>`."""
    bruto = str(nome or "").strip()
    if not bruto:
        return "", None, None
    # Remove sufixos conhecidos de saída preservando o núcleo `<Programa> [T3] #<N>`.
    limpo = re.sub(r"(?:\.prompt\.txt|\.spotify\.txt|\.md|\.txt)$", "", bruto, flags=re.I).strip()
    m = _RE_NOME_ARQUIVO_EDICAO_TEMPORADA.match(limpo)
    if not m:
        return "", None, None
    prog = (m.group(1) or "").strip()
    temp = int(m.group(3)) if m.group(3) else None
    num = int(m.group(4)) if m.group(4) else None
    return prog, temp, num


def formatar_nome_arquivo_edicao(
    programa: str,
    numero,
    temporada: int | None = None,
    *,
    incluir_tag_temporada: bool = False,
    extensao: str = ".md",
) -> str:
    """Monta nome interno do arquivo com tag `T<T>`/`S<T>` após virada de temporada ou legado `#<N>` antes dela."""
    prog = str(programa or "").strip()
    ext = str(extensao or "")
    if incluir_tag_temporada and temporada is not None and int(temporada) > 0:
        eh_en = _programa_eh_temporada_en(prog)
        bloco = TEMPORADAS_EN if eh_en else TEMPORADAS_PT_BR
        prefixo = str(bloco.get("prefixo_tag") or ("S" if eh_en else "T")).strip().upper()
        return f"{prog} {prefixo}{int(temporada)} #{numero}{ext}"
    return f"{prog} #{numero}{ext}"
