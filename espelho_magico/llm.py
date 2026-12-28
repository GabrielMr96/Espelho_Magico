"""Extração via IA: Gemini (rotação de chaves, circuit breaker e fallback), provedor alternativo e Perplexity."""
from pathlib import Path
import json
import random
import re
import threading
import time

import httpx
import requests
from google import genai
from google.genai import types
from google.genai.errors import APIError

from . import config
from .log import escape, log_detalhe, logger
from .saude import registrar_evento_chave_gemini


class FalhaExtracao(Exception):
    """Nenhum modelo conseguiu extrair o conteúdo."""


class ModeloIndisponivel(Exception):
    """Modelo inexistente/descontinuado (404). Não adianta tentar de novo."""


class ErroTransitorio(Exception):
    """Cota esgotada em todas as chaves, 503 ou falha de rede. Vale tentar depois."""

    def __init__(self, mensagem, motivo):
        super().__init__(mensagem)
        self.motivo = motivo  # "429", "503", "rede", "timeout", "vazio"


class RespostaTruncada(Exception):
    """O modelo parou por limite de tokens; o texto parcial fica guardado."""

    def __init__(self, texto):
        super().__init__("Resposta truncada (MAX_TOKENS)")
        self.texto = texto


MIN_CHARS_PARA_DIVIDIR = 4000
_RE_BLOCO_METADADOS = re.compile(r"^\s*(<metadados>.*?</metadados>)\s*", re.S)
_RE_BLOCO_DOC = re.compile(r"^\s*<documento_entrada>\s*(.*?)\s*</documento_entrada>\s*$", re.S)
_RE_LINHA_META_LEGADO = re.compile(r"^\s*(\[METADADOS DO E-MAIL[^\n]*\])\s*\n+", re.S)
_RE_CORTE_ARTIGO_FEED = re.compile(
    r"\n(?=## [^\n]+\n+\s*\d{1,2}/\d{1,2}/\d{4}\s*(?:[àa]s|[-–,])?\s*\d{1,2}:\d{2})",
    re.I,
)
_RE_CORTE_SECAO_CAT = re.compile(r"\n(?=#{5,6}\s+\S)")
_RE_CORTE_SECAO_H1 = re.compile(r"\n(?=#\s+\S)")


def modelo_eh_inferior(modelo):
    """Retorna True para modelos de fallback leves/inferiores (lite ou gemma)."""
    low = (modelo or "").strip().lower()
    return "lite" in low or low.startswith("gemma")


def _desempacotar_conteudo(conteudo):
    """Separa (prefixo_metadados, corpo_interno, tinha_tag_doc)."""
    texto = conteudo.strip()
    meta = ""
    m_meta = _RE_BLOCO_METADADOS.match(texto)
    if m_meta:
        meta = m_meta.group(1).strip()
        texto = texto[m_meta.end():].strip()
    else:
        m_leg = _RE_LINHA_META_LEGADO.match(texto)
        if m_leg:
            meta = m_leg.group(1).strip()
            texto = texto[m_leg.end():].strip()

    m_doc = _RE_BLOCO_DOC.match(texto)
    if m_doc:
        return meta, m_doc.group(1).strip(), True
    return meta, texto, False


def _empacotar_conteudo(meta, corpo, com_tag_doc):
    corpo_fmt = f"<documento_entrada>\n{corpo.strip()}\n</documento_entrada>" if com_tag_doc else corpo.strip()
    if meta:
        return f"{meta}\n\n{corpo_fmt}"
    return corpo_fmt


def dividir_em_duas_partes(conteudo):
    """Divide uma entrada longa em 2 partes equilibradas respeitando fronteiras de edição, seção (##) ou parágrafo."""
    meta, corpo, com_tag_doc = _desempacotar_conteudo(conteudo)
    if len(corpo) < 400:
        return [conteudo]

    partes_ed = [p.strip() for p in re.split(r"(?=\n*--- INÍCIO DA EDIÇÃO \d+ ---)", corpo) if p.strip()]
    if len(partes_ed) >= 2:
        meio = len(corpo) / 2
        melhor_k = min(
            range(1, len(partes_ed)),
            key=lambda k: abs(sum(len(x) for x in partes_ed[:k]) - meio),
        )
        c1 = "\n\n".join(partes_ed[:melhor_k])
        c2 = "\n\n".join(partes_ed[melhor_k:])
        return [_empacotar_conteudo(meta, c1, com_tag_doc), _empacotar_conteudo(meta, c2, com_tag_doc)]

    meio = len(corpo) // 2
    corte = None
    ini_feed, fim_feed = int(len(corpo) * 0.15), int(len(corpo) * 0.85)
    pos_feed = [m.start() for m in _RE_CORTE_ARTIGO_FEED.finditer(corpo) if ini_feed <= m.start() <= fim_feed]
    if pos_feed:
        corte = min(pos_feed, key=lambda p: abs(p - meio))

    ini_janela = int(len(corpo) * 0.2)
    fim_janela = int(len(corpo) * 0.8)
    if corte is None:
        for padrao in (_RE_CORTE_SECAO_CAT, _RE_CORTE_SECAO_H1):
            posicoes = [m.start() for m in padrao.finditer(corpo) if ini_janela <= m.start() <= fim_janela]
            if posicoes:
                corte = min(posicoes, key=lambda p: abs(p - meio))
                break

    if corte is None:
        for sep in ("\n## ", "\n### ", "\n\n", "\n"):
            posicoes = [m.start() for m in re.finditer(re.escape(sep), corpo) if ini_janela <= m.start() <= fim_janela]
            if posicoes:
                corte = min(posicoes, key=lambda p: abs(p - meio))
                break
    if corte is None:
        corte = meio

    c1, c2 = corpo[:corte].strip(), corpo[corte:].strip()
    if not c1 or not c2:
        return [conteudo]

    if not meta and "<metadados>" not in c2:
        m_meta_int = re.search(r"(<metadados>.*?</metadados>)", c1, flags=re.S)
        if m_meta_int:
            c2 = f"{m_meta_int.group(1)}\n\n{c2}"

    return [_empacotar_conteudo(meta, c1, com_tag_doc), _empacotar_conteudo(meta, c2, com_tag_doc)]


def dividir_conteudo_com_metadados(conteudo, max_chars=14000):
    """Divide recursivamente o conteúdo até que cada parte tenha no máximo `max_chars` caracteres."""
    if not max_chars or len(conteudo) <= max_chars:
        return [conteudo]
    metades = dividir_em_duas_partes(conteudo)
    if len(metades) == 1:
        return [conteudo]
    saida = []
    for metade in metades:
        saida.extend(dividir_conteudo_com_metadados(metade, max_chars=max_chars))
    return saida


_MESES_H1 = {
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


def _chave_data_h1(cabecalho):
    m = re.search(
        r"\b(\d{1,2})\s+de\s+(janeiro|fevereiro|março|marco|abril|maio|junho|"
        r"julho|agosto|setembro|outubro|novembro|dezembro)\s+de\s+(20\d{2})\b",
        cabecalho,
        re.I,
    )
    if m:
        return (int(m.group(3)), _MESES_H1[m.group(2).lower()], int(m.group(1)))
    m = re.search(
        r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
        r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
        r"\.?\s+(\d{1,2}),?\s+(20\d{2})\b",
        cabecalho,
        re.I,
    )
    if m:
        return (int(m.group(3)), _MESES_H1[m.group(1).lower().rstrip(".")], int(m.group(2)))
    m = re.search(r"\b(\d{1,2})[-/](\d{1,2})[-/](20\d{2})\b", cabecalho)
    if m:
        return (int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return (0, 0, 0)


def unir_partes_extraidas(partes):
    """Junta o Markdown extraído mantendo a ordem das partes e usando o '# Data' mais recente no topo."""
    validas = []
    for p in partes:
        if not p or not p.strip():
            continue
        limpa = p.strip()
        m_cerca = re.match(r"^\s*```(?:markdown|md)?\s*\n(.*?)\n\s*```\s*$", limpa, flags=re.S | re.I)
        if m_cerca:
            limpa = m_cerca.group(1).strip()
        if "[SEM_CONTEUDO_EDITORIAL]" in limpa:
            continue
        validas.append(limpa)

    if not validas:
        return "[SEM_CONTEUDO_EDITORIAL]"

    cabecalhos = []
    corpos = []
    for idx, parte in enumerate(validas):
        m_h1 = re.match(r"^\s*(#\s+[^\n]+)\n*(.*)$", parte, flags=re.S)
        if m_h1:
            cab = m_h1.group(1).strip()
            cabecalhos.append((idx, cab, _chave_data_h1(cab)))
            corpo = m_h1.group(2).strip()
            if corpo:
                corpos.append(corpo)
        else:
            corpos.append(parte)

    if cabecalhos:
        _, h1_escolhido, _ = max(cabecalhos, key=lambda item: (item[2], -item[0]))
        return "\n\n".join([h1_escolhido] + corpos) if corpos else h1_escolhido
    return "\n\n".join(corpos)


def _eh_url_groq(valor):
    """Identifica URL/provedor Groq (desativado no pipeline)."""
    return "groq" in (valor or "").strip().lower()


def _carregar_cache_modelos_404(caminho, ttl_seg, agora_epoch=None):
    """Carrega mapa `{modelo: timestamp}` não expirado do cache em disco (fail-open)."""
    if not caminho or not ttl_seg or ttl_seg <= 0:
        return {}
    arq = Path(caminho)
    if not arq.exists():
        return {}
    agora = time.time() if agora_epoch is None else float(agora_epoch)
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(dados, dict):
        return {}
    validos = {}
    for modelo, ts in dados.items():
        if isinstance(modelo, str) and isinstance(ts, (int, float)) and (agora - float(ts)) < ttl_seg:
            validos[modelo] = float(ts)
    return validos


def _salvar_cache_modelos_404(caminho, mapa, ttl_seg, agora_epoch=None):
    """Persiste de forma atômica o mapa de modelos 404 ainda dentro do TTL (fail-open)."""
    if not caminho or not ttl_seg or ttl_seg <= 0:
        return
    arq = Path(caminho)
    agora = time.time() if agora_epoch is None else float(agora_epoch)
    filtrado = {
        m: float(ts)
        for m, ts in (mapa or {}).items()
        if isinstance(m, str) and isinstance(ts, (int, float)) and (agora - float(ts)) < ttl_seg
    }
    try:
        arq.parent.mkdir(parents=True, exist_ok=True)
        tmp = arq.with_suffix(arq.suffix + ".tmp")
        tmp.write_text(json.dumps(filtrado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(arq)
    except Exception:
        pass


class EstadoCircuitBreakerGemini:
    """Estado thread-safe compartilhável entre workers paralelos para cooldowns 429/5xx e 404."""

    def __init__(self):
        self.lock = threading.RLock()
        self.cooldown_chave_modelo = {}  # (indice_chave, modelo) -> timestamp monotonic
        self.cooldown_modelo = {}        # modelo -> timestamp monotonic
        self.falhas_instabilidade = {}   # modelo -> contagem consecutiva de 503/504/timeout
        self.modelos_404_ts = {}         # modelo -> timestamp epoch
        self.modelos_404 = set()
        self.modelos_sem_thinking = set()

    def limpar(self):
        with self.lock:
            self.cooldown_chave_modelo.clear()
            self.cooldown_modelo.clear()
            self.falhas_instabilidade.clear()
            self.modelos_404_ts.clear()
            self.modelos_404.clear()
            self.modelos_sem_thinking.clear()


_CIRCUIT_BREAKER_COMPARTILHADO = EstadoCircuitBreakerGemini()


def obter_circuit_breaker_compartilhado():
    """Retorna o estado global thread-safe compartilhado entre workers em produção."""
    return _CIRCUIT_BREAKER_COMPARTILHADO


def resetar_circuit_breaker_compartilhado():
    """Limpa o estado global compartilhado do circuit breaker (útil para isolamento em testes)."""
    _CIRCUIT_BREAKER_COMPARTILHADO.limpar()


class GerenciadorGemini:
    def __init__(
        self,
        api_keys,
        modelos,
        max_output_tokens=None,
        sleep=time.sleep,
        client_factory=None,
        timeout=None,
        clock=time.monotonic,
        pausa_antes_downgrade=None,
        cooldown_429=None,
        cooldown_503=None,
        cooldown_503_aux=None,
        limiar_cb_aux=None,
        thinking_level=None,
        caminho_cache_404=None,
        ttl_cache_404=None,
        epoch_clock=None,
        estado_cb=None,
        compartilhar_circuit_breaker=None,
    ):
        if not api_keys:
            raise ValueError("Nenhuma GEMINI_API_KEY configurada.")
        self.timeout = timeout
        self._api_keys = list(api_keys)
        self._usa_client_padrao = client_factory is None
        if client_factory is None:
            http_options = types.HttpOptions(timeout=int(timeout * 1000)) if timeout else None
            client_factory = lambda k: genai.Client(api_key=k, http_options=http_options)  # noqa: E731
        self.clientes = [client_factory(k) for k in self._api_keys]
        self._clientes_por_timeout = {}
        self.modelos = list(modelos)
        self.max_output_tokens = max_output_tokens
        self._sleep = sleep
        self._clock = clock
        self._epoch_clock = epoch_clock or time.time
        self.pausa_antes_downgrade = pausa_antes_downgrade
        self.cooldown_429 = config.COOLDOWN_429_SEG if cooldown_429 is None else cooldown_429
        self.cooldown_503 = config.COOLDOWN_503_SEG if cooldown_503 is None else cooldown_503
        self.cooldown_503_aux = (
            getattr(config, "COOLDOWN_503_AUX_SEG", 20)
            if cooldown_503_aux is None
            else cooldown_503_aux
        )
        self.limiar_cb_aux = max(
            1,
            int(
                getattr(config, "CIRCUIT_BREAKER_AUX_LIMIAR_FALHAS", 1)
                if limiar_cb_aux is None
                else limiar_cb_aux
            ),
        )
        self.thinking_level = (
            config.GEMINI_THINKING_LEVEL if thinking_level is None else (thinking_level or "").strip().upper()
        )
        self._indice = 0
        # Por quê: em produção todos os workers compartilham o mesmo circuit breaker global
        # para que um 504/429 numa thread proteja imediatamente as demais; em testes unitários
        # com relógio sintético injetado, isola por instância salvo se `compartilhar_circuit_breaker=True`.
        usar_global = (
            bool(compartilhar_circuit_breaker)
            if compartilhar_circuit_breaker is not None
            else (self._usa_client_padrao and clock is time.monotonic)
        )
        self._estado_cb = (
            estado_cb
            if isinstance(estado_cb, EstadoCircuitBreakerGemini)
            else (_CIRCUIT_BREAKER_COMPARTILHADO if usar_global else EstadoCircuitBreakerGemini())
        )
        self._lock = self._estado_cb.lock
        self._lock_local = threading.RLock()
        self._ttl_cache_404 = (
            config.CACHE_MODELOS_404_TTL_SEG if ttl_cache_404 is None else int(ttl_cache_404)
        )
        self._caminho_cache_404 = (
            caminho_cache_404
            if caminho_cache_404 is not None
            else (config.CACHE_MODELOS_404_PATH if self._usa_client_padrao else None)
        )
        carregados_404 = _carregar_cache_modelos_404(
            self._caminho_cache_404,
            self._ttl_cache_404,
            agora_epoch=self._epoch_clock(),
        )
        with self._lock:
            self._estado_cb.modelos_404_ts.update(carregados_404)
            self._estado_cb.modelos_404.update(carregados_404.keys())
        self._modelos_404_ts = self._estado_cb.modelos_404_ts
        self._modelos_404 = self._estado_cb.modelos_404
        self._modelos_sem_thinking = self._estado_cb.modelos_sem_thinking
        self._cooldown_chave_modelo = self._estado_cb.cooldown_chave_modelo
        self._cooldown_modelo = self._estado_cb.cooldown_modelo
        self._falhas_instabilidade = self._estado_cb.falhas_instabilidade
        self._tls = threading.local()

    @property
    def _ultimo_indice_chave(self):
        return getattr(self._tls, "ultimo_indice_chave", 1)

    @_ultimo_indice_chave.setter
    def _ultimo_indice_chave(self, valor):
        self._tls.ultimo_indice_chave = int(valor)

    def _modelo_eh_404(self, modelo):
        with self._lock:
            return modelo in self._modelos_404

    def _modelo_suporta_thinking(self, modelo):
        if not self.thinking_level or modelo.lower().startswith("gemma"):
            return False
        with self._lock:
            return modelo not in self._modelos_sem_thinking

    def _marcar_modelo_sem_thinking(self, modelo):
        with self._lock:
            self._modelos_sem_thinking.add(modelo)

    def _registrar_modelo_404(self, modelo):
        agora = float(self._epoch_clock())
        with self._lock:
            self._modelos_404.add(modelo)
            self._modelos_404_ts[modelo] = agora
            snapshot = dict(self._modelos_404_ts)
        _salvar_cache_modelos_404(self._caminho_cache_404, snapshot, self._ttl_cache_404, agora_epoch=agora)

    def definir_callback_evento(self, callback):
        """Define um callback thread-local `(evento, **dados)` para telemetria ao vivo no terminal."""
        self._tls.callback_evento = callback

    def _notificar(self, evento, **dados):
        cb = getattr(self._tls, "callback_evento", None)
        if cb:
            try:
                cb(evento, **dados)
            except Exception:
                pass

    def resetar_modelos_usados(self):
        self._tls.modelos_usados = []

    def obter_modelos_usados(self):
        return list(getattr(self._tls, "modelos_usados", []))

    def _registrar_modelo_usado(self, modelo):
        usados = getattr(self._tls, "modelos_usados", None)
        if usados is None:
            usados = []
            self._tls.modelos_usados = usados
        usados.append(modelo)

    def _obter_clientes(self, timeout_override=None):
        """Retorna clientes com timeout específico (reutiliza `self.clientes` quando fábrica é injetada)."""
        if not timeout_override or timeout_override == self.timeout or not self._usa_client_padrao:
            return self.clientes
        with self._lock_local:
            pool = self._clientes_por_timeout.get(timeout_override)
            if pool is None:
                http_options = types.HttpOptions(timeout=int(timeout_override * 1000))
                pool = [genai.Client(api_key=k, http_options=http_options) for k in self._api_keys]
                self._clientes_por_timeout[timeout_override] = pool
            return pool

    # -- circuit breaker / cooldown (thread-safe) --
    def _chave_em_cooldown(self, indice, modelo, agora=None):
        if self.cooldown_429 <= 0:
            return False
        agora = self._clock() if agora is None else agora
        with self._lock:
            exp = self._cooldown_chave_modelo.get((indice, modelo), 0.0)
            if exp > agora:
                return True
            if exp:
                self._cooldown_chave_modelo.pop((indice, modelo), None)
            return False

    def _registrar_cooldown_chave(self, indice, modelo):
        if self.cooldown_429 <= 0:
            return
        with self._lock:
            self._cooldown_chave_modelo[(indice, modelo)] = self._clock() + self.cooldown_429

    def _modelo_em_cooldown(self, modelo, agora=None):
        if self.cooldown_503 <= 0 and self.cooldown_503_aux <= 0:
            return False
        agora = self._clock() if agora is None else agora
        with self._lock:
            exp = self._cooldown_modelo.get(modelo, 0.0)
            if exp > agora:
                return True
            if exp:
                self._cooldown_modelo.pop(modelo, None)
                self._falhas_instabilidade[modelo] = 0
            return False

    def _registrar_sucesso_modelo(self, modelo):
        with self._lock:
            self._falhas_instabilidade[modelo] = 0
            self._cooldown_modelo.pop(modelo, None)

    def _registrar_instabilidade_modelo(self, modelo, cooldown_override=None, limiar_falhas=2):
        cd = self.cooldown_503 if cooldown_override is None else int(cooldown_override)
        if cd <= 0:
            return
        limiar = max(1, int(limiar_falhas or 1))
        with self._lock:
            n = self._falhas_instabilidade.get(modelo, 0) + 1
            self._falhas_instabilidade[modelo] = n
            if n >= limiar:
                self._cooldown_modelo[modelo] = self._clock() + cd
                log_detalhe.info(
                    f"[dim]  ⚡ Circuit breaker: {modelo} em cooldown por {cd}s após {n} falha(s) consecutiva(s).[/dim]"
                )

    def _limpar_cooldowns_modelos(self, lista_modelos):
        """Válvula de segurança: se todos os modelos estiverem em cooldown numa nova rodada, libera para retentar."""
        with self._lock:
            for m in lista_modelos:
                self._cooldown_modelo.pop(m, None)
                self._falhas_instabilidade[m] = 0
                for idx in range(len(self.clientes)):
                    self._cooldown_chave_modelo.pop((idx, m), None)

    def _todos_em_cooldown(self, lista_modelos):
        agora = self._clock()
        candidatos = [m for m in lista_modelos if not self._modelo_eh_404(m)]
        if not candidatos:
            return False
        for m in candidatos:
            if self._modelo_em_cooldown(m, agora):
                continue
            if any(not self._chave_em_cooldown(i, m, agora) for i in range(len(self.clientes))):
                return False
        return True

    # -- rotação de chaves (thread-safe) --
    def _proxima_chave(self):
        with self._lock_local:
            self._indice = (self._indice + 1) % len(self.clientes)
            return self._indice

    def _codigo(self, erro):
        codigo = getattr(erro, "code", None)
        if isinstance(codigo, int):
            return codigo
        texto = str(erro)
        for c in (429, 503, 504, 404, 500):
            if str(c) in texto:
                return c
        if "RESOURCE_EXHAUSTED" in texto:
            return 429
        if "DEADLINE_EXCEEDED" in texto:
            return 504
        if "UNAVAILABLE" in texto:
            return 503
        if "NOT_FOUND" in texto:
            return 404
        return None

    @staticmethod
    def _detalhe(erro, limite=140):
        """Mensagem curta do servidor (ex.: 'The model is overloaded...') para o log."""
        texto = (getattr(erro, "message", None) or str(erro) or "").strip().replace("\n", " ")
        return texto if len(texto) <= limite else texto[: limite - 1] + "…"

    def gerar(self, conteudo, prompt, modelo, timeout_override=None):
        """Uma tentativa com o modelo dado, passando pelas chaves livres em caso de 429."""
        if self._modelo_eh_404(modelo):
            raise ModeloIndisponivel(modelo)
        if self._modelo_em_cooldown(modelo):
            raise ErroTransitorio(f"{modelo} em cooldown temporário (circuit breaker).", "503")

        cfg = {"system_instruction": prompt, "temperature": 0.2}
        if self.max_output_tokens:
            cfg["max_output_tokens"] = self.max_output_tokens
        usa_thinking = self._modelo_suporta_thinking(modelo)
        if usa_thinking:
            cfg["thinking_config"] = types.ThinkingConfig(thinking_level=self.thinking_level)

        clientes = self._obter_clientes(timeout_override)
        n_chaves = len(clientes)
        inicio_idx = self._proxima_chave()
        chaves_ordenadas = [(inicio_idx + off) % n_chaves for off in range(n_chaves)]
        chaves_disponiveis = [idx for idx in chaves_ordenadas if not self._chave_em_cooldown(idx, modelo)]
        if not chaves_disponiveis:
            log_detalhe.info(f"[dim]  ⚡ Circuit breaker: todas as chaves em cooldown 429 para {modelo}. Pulando...[/dim]")
            raise ErroTransitorio(f"Cota esgotada em todas as chaves para {modelo} (cooldown ativo).", "429")

        timeout_efetivo = timeout_override or self.timeout
        for pos, indice in enumerate(chaves_disponiveis):
            self._ultimo_indice_chave = indice + 1
            cliente = clientes[indice]
            self._notificar("tentando", modelo=modelo, chave=indice + 1, total_chaves=n_chaves)
            log_detalhe.info(f"[cyan]➜ Processando com {modelo} (Chave {indice + 1}/{n_chaves})...[/cyan]")
            try:
                resposta = cliente.models.generate_content(
                    model=modelo, contents=[conteudo], config=types.GenerateContentConfig(**cfg)
                )
            except APIError as e:
                codigo = self._codigo(e)
                if codigo == 400 and usa_thinking and "thinking" in (getattr(e, "message", "") or str(e)).lower():
                    self._marcar_modelo_sem_thinking(modelo)
                    cfg.pop("thinking_config", None)
                    usa_thinking = False
                    log_detalhe.info(f"[dim]  ℹ {modelo} não suporta thinking_level={self.thinking_level}; retentando sem thinking_config...[/dim]")
                    return self.gerar(conteudo, prompt, modelo, timeout_override=timeout_override)
                if codigo == 404:
                    self._registrar_modelo_404(modelo)
                    raise ModeloIndisponivel(f"Modelo {modelo} não encontrado ou descontinuado (404).")
                if codigo == 429:
                    self._registrar_cooldown_chave(indice, modelo)
                    registrar_evento_chave_gemini(indice + 1, "429", modelo=modelo)
                    self._notificar("retry", modelo=modelo, motivo="429")
                    if pos < len(chaves_disponiveis) - 1:
                        log_detalhe.warning(
                            f"[yellow]  ⚠ Cota esgotada na Chave {indice + 1} ({modelo}). Alternando chave...[/yellow]"
                        )
                        continue
                    raise ErroTransitorio(f"Cota esgotada em todas as chaves para {modelo}.", "429")
                if codigo == 504:
                    self._notificar("retry", modelo=modelo, motivo="504")
                    raise ErroTransitorio(
                        f"Serviço indisponível (504) no {modelo}: {self._detalhe(e)}", "504"
                    )
                if codigo in (500, 502, 503):
                    self._notificar("retry", modelo=modelo, motivo="503")
                    raise ErroTransitorio(
                        f"Serviço indisponível ({codigo}) no {modelo}: {self._detalhe(e)}", "503"
                    )
                raise
            except (httpx.TimeoutException, TimeoutError):
                registrar_evento_chave_gemini(indice + 1, "timeout", modelo=modelo)
                self._notificar("retry", modelo=modelo, motivo="timeout")
                raise ErroTransitorio(f"Sem resposta do {modelo} em {timeout_efetivo or '?'}s (timeout).", "timeout")
            except (httpx.HTTPError, requests.RequestException, ConnectionError) as e:
                self._notificar("retry", modelo=modelo, motivo="rede")
                raise ErroTransitorio(f"Falha de rede com {modelo}: {e}", "rede")

            texto = resposta.text
            if not texto or not texto.strip():
                self._notificar("retry", modelo=modelo, motivo="vazio")
                raise ErroTransitorio(f"Resposta vazia/bloqueada do {modelo}.", "vazio")
            finish = None
            if resposta.candidates:
                finish = resposta.candidates[0].finish_reason
            if finish == types.FinishReason.MAX_TOKENS:
                raise RespostaTruncada(texto)
            self._registrar_sucesso_modelo(modelo)
            self._registrar_modelo_usado(modelo)
            registrar_evento_chave_gemini(indice + 1, "sucesso", modelo=modelo)
            self._notificar("ok", modelo=modelo)
            return texto
        raise ErroTransitorio(f"Cota esgotada em todas as chaves para {modelo}.", "429")

    def extrair(
        self,
        conteudo,
        prompt,
        max_rodadas=None,
        backoff_base=None,
        backoff_max=None,
        tempo_max=None,
        apenas_tier_principal=False,
        pausa_antes_downgrade=None,
        timeout_override=None,
        permitir_auto_divisao=True,
        preferir_leve=False,
    ):
        """Percorre os modelos em ordem (ou Flash-Lite primeiro se `preferir_leve=True`)."""
        max_rodadas = max_rodadas or config.MAX_RODADAS
        backoff_base = backoff_base if backoff_base is not None else config.BACKOFF_BASE
        backoff_max = backoff_max if backoff_max is not None else config.BACKOFF_MAX
        tempo_max = tempo_max if tempo_max is not None else config.IA_TEMPO_MAX
        if pausa_antes_downgrade is None:
            pausa_antes_downgrade = (
                self.pausa_antes_downgrade
                if self.pausa_antes_downgrade is not None
                else config.PAUSA_ANTES_DOWNGRADE
            )

        modelos_ativos = (
            [m for m in self.modelos if not modelo_eh_inferior(m)] or list(self.modelos)
            if apenas_tier_principal
            else list(self.modelos)
        )
        tier_principal = [m for m in modelos_ativos if not modelo_eh_inferior(m)]
        tier_fallback = [m for m in modelos_ativos if modelo_eh_inferior(m)]
        preferir_leve_ativo = bool(preferir_leve and not apenas_tier_principal and tier_fallback)
        if preferir_leve_ativo:
            modelos_ativos = tier_fallback + tier_principal

        inicio = self._clock()
        melhor_truncado = None
        motivos = set()
        rodadas_feitas = 0

        def _tentar_lista(lista_modelos):
            nonlocal melhor_truncado
            motivos_locais = set()
            houve_fallback_anterior = False
            for modelo in lista_modelos:
                if modelo in self._modelos_404:
                    continue
                if self._modelo_em_cooldown(modelo):
                    motivos_locais.add("503")
                    continue
                if houve_fallback_anterior:
                    registrar_evento_chave_gemini(getattr(self, "_ultimo_indice_chave", 1), "fallback", modelo=modelo)
                try:
                    return True, self.gerar(conteudo, prompt, modelo, timeout_override=timeout_override), motivos_locais
                except RespostaTruncada as e:
                    if permitir_auto_divisao and len(conteudo) >= MIN_CHARS_PARA_DIVIDIR:
                        metades = dividir_em_duas_partes(conteudo)
                        if len(metades) == 2:
                            self._notificar("split", modelo=modelo, chars=len(conteudo))
                            log_detalhe.warning(
                                f"[yellow]  ⚠ {modelo} atingiu MAX_TOKENS em entrada longa ({len(conteudo):,} chars). "
                                f"Dividindo em 2 partes para manter o modelo principal...[/yellow]"
                            )
                            r1 = self.extrair(
                                metades[0], prompt, max_rodadas, backoff_base, backoff_max, tempo_max,
                                apenas_tier_principal=apenas_tier_principal,
                                pausa_antes_downgrade=pausa_antes_downgrade,
                                timeout_override=timeout_override,
                                permitir_auto_divisao=permitir_auto_divisao,
                            )
                            r2 = self.extrair(
                                metades[1], prompt, max_rodadas, backoff_base, backoff_max, tempo_max,
                                apenas_tier_principal=apenas_tier_principal,
                                pausa_antes_downgrade=pausa_antes_downgrade,
                                timeout_override=timeout_override,
                                permitir_auto_divisao=permitir_auto_divisao,
                            )
                            return True, unir_partes_extraidas([r1, r2]), motivos_locais
                    log_detalhe.warning(
                        f"[yellow]  ⚠ {modelo} atingiu o limite de tokens (resposta incompleta). Tentando outro modelo...[/yellow]"
                    )
                    if melhor_truncado is None or len(e.texto) > len(melhor_truncado):
                        melhor_truncado = e.texto
                    motivos_locais.add("truncado")
                except ModeloIndisponivel as e:
                    log_detalhe.warning(f"[yellow]  ⚠ {escape(str(e))} Ignorando este modelo nesta execução.[/yellow]")
                except ErroTransitorio as e:
                    if permitir_auto_divisao and e.motivo in ("504", "timeout") and len(conteudo) >= MIN_CHARS_PARA_DIVIDIR:
                        metades = dividir_em_duas_partes(conteudo)
                        if len(metades) == 2:
                            self._notificar("split", modelo=modelo, chars=len(conteudo))
                            log_detalhe.warning(
                                f"[yellow]  ⚠ {escape(str(e))} Dividindo entrada ({len(conteudo):,} chars) "
                                f"em 2 partes menores para processar sem downgradar o modelo...[/yellow]"
                            )
                            r1 = self.extrair(
                                metades[0], prompt, max_rodadas, backoff_base, backoff_max, tempo_max,
                                apenas_tier_principal=apenas_tier_principal,
                                pausa_antes_downgrade=pausa_antes_downgrade,
                                timeout_override=timeout_override,
                                permitir_auto_divisao=permitir_auto_divisao,
                            )
                            r2 = self.extrair(
                                metades[1], prompt, max_rodadas, backoff_base, backoff_max, tempo_max,
                                apenas_tier_principal=apenas_tier_principal,
                                pausa_antes_downgrade=pausa_antes_downgrade,
                                timeout_override=timeout_override,
                                permitir_auto_divisao=permitir_auto_divisao,
                            )
                            return True, unir_partes_extraidas([r1, r2]), motivos_locais
                    if e.motivo in ("503", "504", "timeout"):
                        self._registrar_instabilidade_modelo(modelo)
                    motivos_locais.add(e.motivo)
                    houve_fallback_anterior = True
                    log_detalhe.warning(f"[yellow]  ⚠ {escape(str(e))} Tentando próximo modelo...[/yellow]")
                except Exception as e:
                    motivos_locais.add("outro")
                    houve_fallback_anterior = True
                    log_detalhe.warning(f"[yellow]  ⚠ Erro inesperado com {modelo}: {escape(str(e))}. Tentando próximo modelo...[/yellow]")
            return False, None, motivos_locais

        for rodada in range(max_rodadas):
            rodadas_feitas = rodada + 1
            if self._todos_em_cooldown(modelos_ativos):
                self._limpar_cooldowns_modelos(modelos_ativos)

            if tier_principal and tier_fallback and not preferir_leve_ativo:
                ok, res, mot_t1 = _tentar_lista(tier_principal)
                if ok:
                    return res
                motivos.update(mot_t1)

                tem_t1_disponivel = any(
                    m not in self._modelos_404 and not self._modelo_em_cooldown(m)
                    for m in tier_principal
                )
                instabilidade_t1 = bool(mot_t1 & {"503", "504", "timeout", "rede", "vazio"})
                if tem_t1_disponivel and instabilidade_t1 and pausa_antes_downgrade and pausa_antes_downgrade > 0:
                    espera_t1 = float(pausa_antes_downgrade)
                    pode_esperar = True
                    if tempo_max:
                        restante = tempo_max - (self._clock() - inicio)
                        if restante <= espera_t1:
                            pode_esperar = False
                    if pode_esperar:
                        self._notificar("aguardando", segundos=espera_t1, motivo="tier1")
                        log_detalhe.warning(
                            f"[yellow]  ⏳ Modelos principais instáveis ({', '.join(sorted(mot_t1))}). "
                            f"Aguardando {espera_t1:.0f}s para nova tentativa antes de baixar para modelos lite...[/yellow]"
                        )
                        self._sleep(espera_t1)
                        ok, res, mot_t1_retry = _tentar_lista(tier_principal)
                        if ok:
                            return res
                        motivos.update(mot_t1_retry)

                if tier_fallback:
                    registrar_evento_chave_gemini(getattr(self, "_ultimo_indice_chave", 1), "fallback", modelo=tier_fallback[0])
                ok, res, mot_fb = _tentar_lista(tier_fallback)
                if ok:
                    return res
                motivos.update(mot_fb)
            else:
                ok, res, mot_all = _tentar_lista(modelos_ativos)
                if ok:
                    return res
                motivos.update(mot_all)

            if melhor_truncado is not None:
                logger.warning("[yellow]⚠ Usando a resposta mais longa disponível, que está incompleta.[/yellow]")
                return melhor_truncado
            if all(self._modelo_eh_404(m) for m in modelos_ativos):
                break
            if rodada < max_rodadas - 1:
                espera = min(backoff_base * (2 ** rodada), backoff_max) + random.uniform(0, 5)
                if tempo_max:
                    restante = tempo_max - (self._clock() - inicio)
                    if restante < 10:
                        break
                    espera = min(espera, restante)
                decorrido = self._clock() - inicio
                self._notificar("aguardando", segundos=espera, rodada=rodada + 2, max_rodadas=max_rodadas)
                logger.warning(
                    f"[bold yellow]⏳ Todos os modelos falharam (motivos: {', '.join(sorted(motivos))}). "
                    f"Aguardando {espera:.0f}s antes da rodada {rodada + 2}/{max_rodadas} "
                    f"({decorrido / 60:.1f} de {tempo_max / 60:.0f} min)...[/bold yellow]"
                )
                self._sleep(espera)
                self._limpar_cooldowns_modelos(modelos_ativos)

        raise FalhaExtracao(
            f"Falha em todos os modelos após {rodadas_feitas} rodada(s) em {(self._clock() - inicio) / 60:.1f} min. "
            f"Motivos: {', '.join(sorted(motivos)) or 'n/d'}"
        )

    def gerar_json(
        self,
        conteudo,
        prompt_sistema,
        modelos=None,
        temperature=0.0,
        timeout_override=None,
        tools=None,
        preferir_leve=True,
        abortar_em_429_total=True,
        rotulo_log="JSON",
        fail_fast_instabilidade=True,
        estatisticas_out=None,
        response_schema=None,
        max_output_tokens=None,
    ):
        """Executa chamada JSON enxuta usando rotação de chaves, circuit breaker e cache 404 (fail-open).

        Preserva explicitamente modelos sem a substring ``flash`` (ex.: ``gemini-helium``) para que
        overrides de configuração não sejam descartados silenciosamente. Quando ``fail_fast_instabilidade``
        está ativo, erros de sobrecarga do modelo (500/502/503/504 ou timeout) interrompem imediatamente o
        laço de chaves e pulam para o próximo modelo candidato em vez de queimar timeouts nas demais chaves.
        """
        base = list(modelos if modelos is not None else (self.modelos or []))
        validos = [m for m in base if m and "gemma" not in m.lower()]
        if not validos:
            validos = ["gemini-3-flash-preview"]
        if preferir_leve:
            lites = [m for m in validos if "lite" in m.lower()]
            principais = [m for m in validos if "lite" not in m.lower()]
            candidatos = list(dict.fromkeys(lites + principais))
        else:
            candidatos = list(dict.fromkeys(validos))

        stats = estatisticas_out if isinstance(estatisticas_out, dict) else None
        if stats is not None:
            stats.setdefault("fallbacks_429", 0)
            stats.setdefault("fallbacks_503", 0)
            stats.setdefault("modelo_usado", "")

        cfg_kwargs = {
            "system_instruction": prompt_sistema,
            "temperature": temperature,
        }
        if max_output_tokens is not None:
            cfg_kwargs["max_output_tokens"] = int(max_output_tokens)
        if tools:
            cfg_kwargs["tools"] = tools
        else:
            cfg_kwargs["response_mime_type"] = "application/json"
            # Suporta schema OpenAPI inline limpo (sem $defs/$ref/additionalProperties) na extração v7.0-alpha.
            if response_schema is not None:
                cfg_kwargs["response_schema"] = response_schema
        cfg_call = types.GenerateContentConfig(**cfg_kwargs)

        clientes = self._obter_clientes(timeout_override)
        n_chaves = len(clientes)
        if not n_chaves or not candidatos:
            return "", ""

        houve_erro_anterior = False
        ultimo_idx_chave = 1

        for modelo in candidatos:
            if self._modelo_eh_404(modelo) or self._modelo_em_cooldown(modelo):
                continue

            inicio_idx = self._proxima_chave()
            chaves_ordenadas = [(inicio_idx + off) % n_chaves for off in range(n_chaves)]
            chaves_disponiveis = [idx for idx in chaves_ordenadas if not self._chave_em_cooldown(idx, modelo)]
            if not chaves_disponiveis:
                log_detalhe.info(
                    f"[dim]  ⚡ Circuit breaker: todas as chaves em cooldown 429 para {modelo} ({escape(rotulo_log)}).[/dim]"
                )
                continue

            if houve_erro_anterior:
                registrar_evento_chave_gemini(ultimo_idx_chave, "fallback", modelo=modelo)

            quota_erros = 0
            abortar_loop = False
            for idx in chaves_disponiveis:
                ultimo_idx_chave = idx + 1
                cliente = clientes[idx]
                try:
                    resp = cliente.models.generate_content(
                        model=modelo,
                        contents=[conteudo],
                        config=cfg_call,
                    )
                    texto = getattr(resp, "text", "") or ""
                    if texto.strip():
                        self._registrar_sucesso_modelo(modelo)
                        registrar_evento_chave_gemini(idx + 1, "sucesso", modelo=modelo)
                        if stats is not None:
                            stats["modelo_usado"] = modelo
                        return texto, modelo
                    houve_erro_anterior = True
                    log_detalhe.warning(
                        f"[yellow]  ⚠ {escape(rotulo_log)} ({escape(modelo)}) retornou resposta vazia.[/yellow]"
                    )
                except (httpx.TimeoutException, TimeoutError) as exc_t:
                    houve_erro_anterior = True
                    registrar_evento_chave_gemini(idx + 1, "timeout", modelo=modelo)
                    self._registrar_instabilidade_modelo(
                        modelo,
                        cooldown_override=self.cooldown_503_aux,
                        limiar_falhas=self.limiar_cb_aux,
                    )
                    if stats is not None:
                        stats["fallbacks_503"] = int(stats.get("fallbacks_503", 0)) + 1
                    log_detalhe.warning(
                        f"[yellow]  ⚠ {escape(rotulo_log)} ({escape(modelo)}) falhou (timeout): {escape(str(exc_t)[:120])}[/yellow]"
                    )
                    if fail_fast_instabilidade:
                        log_detalhe.info(
                            f"[dim]  ⚡ Fail-fast: pulando {escape(modelo)} após timeout sem insistir nas demais chaves.[/dim]"
                        )
                        break
                except Exception as exc:
                    houve_erro_anterior = True
                    msg_err = str(exc)
                    msg_low = msg_err.lower()
                    codigo = self._codigo(exc)
                    eh_429 = codigo == 429 or (
                        "429" in msg_err
                        and ("resource_exhausted" in msg_low or "quota" in msg_low or "limit: 0" in msg_low)
                    )
                    eh_sobrecarga = codigo in (500, 502, 503, 504) or any(
                        tok in msg_low
                        for tok in ("unavailable", "deadline_exceeded", "high demand", "overloaded", "timed out")
                    )
                    if codigo == 404:
                        self._registrar_modelo_404(modelo)
                        log_detalhe.warning(
                            f"[yellow]  ⚠ {escape(rotulo_log)} ({escape(modelo)}) indisponível (404).[/yellow]"
                        )
                        break
                    if eh_429:
                        self._registrar_cooldown_chave(idx, modelo)
                        registrar_evento_chave_gemini(idx + 1, "429", modelo=modelo)
                        quota_erros += 1
                        if stats is not None:
                            stats["fallbacks_429"] = int(stats.get("fallbacks_429", 0)) + 1
                    elif eh_sobrecarga:
                        self._registrar_instabilidade_modelo(
                            modelo,
                            cooldown_override=self.cooldown_503_aux,
                            limiar_falhas=self.limiar_cb_aux,
                        )
                        if stats is not None:
                            stats["fallbacks_503"] = int(stats.get("fallbacks_503", 0)) + 1
                    log_detalhe.warning(
                        f"[yellow]  ⚠ {escape(rotulo_log)} ({escape(modelo)}) falhou: {escape(msg_err[:120])}[/yellow]"
                    )
                    if eh_429:
                        continue
                    if eh_sobrecarga and fail_fast_instabilidade:
                        log_detalhe.info(
                            f"[dim]  ⚡ Fail-fast: pulando {escape(modelo)} após sobrecarga ({codigo or '5xx/timeout'}) "
                            "para tentar próximo modelo.[/dim]"
                        )
                        break
            if abortar_em_429_total and quota_erros >= len(chaves_disponiveis) and quota_erros > 0:
                log_detalhe.warning(
                    f"[yellow]  ⚠ {escape(rotulo_log)} abortado após {quota_erros} falhas de cota 429 "
                    f"em {escape(modelo)} (evitando loop de modelos).[/yellow]"
                )
                abortar_loop = True
            if abortar_loop:
                break

        return "", ""

    def gerar_texto_leve(
        self,
        conteudo,
        prompt_sistema,
        modelos=None,
        temperature=0.3,
        timeout_override=None,
        rotulo_log="Texto Aux",
        fail_fast_instabilidade=True,
    ):
        """Executa chamada textual auxiliar leve (ex.: Copy Spotify) respeitando a ordem exata de `modelos`.

        Compartilha o mesmo circuit breaker thread-safe de `gerar_json`, alternando chaves em `429`
        e pulando imediatamente para o próximo modelo (`gemini-helium` -> `flash-lite`) em `504`/timeout.
        """
        base = list(modelos if modelos is not None else (self.modelos or []))
        candidatos = list(dict.fromkeys(m for m in base if m))
        if not candidatos:
            candidatos = ["gemini-helium", "gemini-3.5-flash-lite"]

        clientes = self._obter_clientes(timeout_override)
        n_chaves = len(clientes)
        if not n_chaves or not candidatos:
            return "", ""

        cfg_call = types.GenerateContentConfig(
            system_instruction=prompt_sistema,
            temperature=temperature,
        )
        houve_erro_anterior = False
        ultimo_idx_chave = 1

        for modelo in candidatos:
            if self._modelo_eh_404(modelo) or self._modelo_em_cooldown(modelo):
                continue

            inicio_idx = self._proxima_chave()
            chaves_ordenadas = [(inicio_idx + off) % n_chaves for off in range(n_chaves)]
            chaves_disponiveis = [idx for idx in chaves_ordenadas if not self._chave_em_cooldown(idx, modelo)]
            if not chaves_disponiveis:
                log_detalhe.info(
                    f"[dim]  ⚡ Circuit breaker: todas as chaves em cooldown 429 para {modelo} ({escape(rotulo_log)}).[/dim]"
                )
                continue

            if houve_erro_anterior:
                registrar_evento_chave_gemini(ultimo_idx_chave, "fallback", modelo=modelo)

            for idx in chaves_disponiveis:
                ultimo_idx_chave = idx + 1
                cliente = clientes[idx]
                try:
                    resp = cliente.models.generate_content(
                        model=modelo,
                        contents=[conteudo],
                        config=cfg_call,
                    )
                    texto = getattr(resp, "text", "") or ""
                    if texto.strip():
                        self._registrar_sucesso_modelo(modelo)
                        registrar_evento_chave_gemini(idx + 1, "sucesso", modelo=modelo)
                        return texto, modelo
                    houve_erro_anterior = True
                except (httpx.TimeoutException, TimeoutError) as exc_t:
                    houve_erro_anterior = True
                    registrar_evento_chave_gemini(idx + 1, "timeout", modelo=modelo)
                    self._registrar_instabilidade_modelo(
                        modelo,
                        cooldown_override=self.cooldown_503_aux,
                        limiar_falhas=self.limiar_cb_aux,
                    )
                    log_detalhe.warning(
                        f"[yellow]  ⚠ {escape(rotulo_log)} ({escape(modelo)}) falhou (timeout): {escape(str(exc_t)[:120])}[/yellow]"
                    )
                    if fail_fast_instabilidade:
                        break
                except Exception as exc:
                    houve_erro_anterior = True
                    msg_err = str(exc)
                    msg_low = msg_err.lower()
                    codigo = self._codigo(exc)
                    eh_429 = codigo == 429 or (
                        "429" in msg_err
                        and ("resource_exhausted" in msg_low or "quota" in msg_low or "limit: 0" in msg_low)
                    )
                    eh_sobrecarga = codigo in (500, 502, 503, 504) or any(
                        tok in msg_low
                        for tok in ("unavailable", "deadline_exceeded", "high demand", "overloaded", "timed out")
                    )
                    if codigo == 404:
                        self._registrar_modelo_404(modelo)
                        break
                    if eh_429:
                        self._registrar_cooldown_chave(idx, modelo)
                        registrar_evento_chave_gemini(idx + 1, "429", modelo=modelo)
                        continue
                    if eh_sobrecarga:
                        self._registrar_instabilidade_modelo(
                            modelo,
                            cooldown_override=self.cooldown_503_aux,
                            limiar_falhas=self.limiar_cb_aux,
                        )
                        log_detalhe.warning(
                            f"[yellow]  ⚠ {escape(rotulo_log)} ({escape(modelo)}) falhou: {escape(msg_err[:120])}[/yellow]"
                        )
                        if fail_fast_instabilidade:
                            break
                    else:
                        log_detalhe.warning(
                            f"[yellow]  ⚠ {escape(rotulo_log)} ({escape(modelo)}) erro: {escape(msg_err[:120])}[/yellow]"
                        )
                        break

        return "", ""


def extrair_com_perplexity(conteudo, prompt):
    if not config.PERPLEXITY_API_KEY:
        raise RuntimeError("PERPLEXITY_API_KEY ausente.")
    log_detalhe.info("[cyan]➜ Extraindo texto via Perplexity...[/cyan]")
    resposta = None
    try:
        resposta = requests.post(
            "https://api.perplexity.ai/chat/completions",
            json={
                "model": config.PERPLEXITY_MODEL,
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": f"Filtre e extraia os dados deste conteúdo:\n\n{conteudo}"},
                ],
                "temperature": 0.2,
                "disable_search": True,
            },
            headers={"Authorization": f"Bearer {config.PERPLEXITY_API_KEY}", "Content-Type": "application/json"},
            timeout=120,
        )
        resposta.raise_for_status()
        return resposta.json()["choices"][0]["message"]["content"]
    except Exception as e:
        detalhe = resposta.text if resposta is not None else ""
        raise RuntimeError(f"Erro na API do Perplexity: {e} - {detalhe}")


def verificar_completude(entrada, saida, limite=0.15):
    """Heurística: saída muito menor que a entrada (já limpa) sugere extração incompleta."""
    if not entrada or not saida:
        return True
    return len(saida) >= len(entrada) * limite


class ProvedorAlternativo:
    """Provedor opcional fora do Google (sem Groq): Claude (Anthropic) ou API compatível com OpenAI."""

    URLS = {"anthropic": "https://api.anthropic.com", "openai": "https://api.openai.com/v1"}

    def __init__(self, provedor, api_key, modelo, base_url="", max_tokens=16000, timeout=600,
                 tentativas=4, sleep=time.sleep, post=None):
        if provedor not in self.URLS:
            raise ValueError(f"ALT_PROVEDOR inválido: {provedor!r} (use 'anthropic' ou 'openai').")
        if _eh_url_groq(base_url) or _eh_url_groq(modelo):
            raise ValueError("Provedor Groq foi desativado no pipeline (use apenas modelos gratuitos do Gemini).")
        if not api_key or not modelo:
            raise ValueError("ALT_API_KEY e ALT_MODELO são obrigatórios para o provedor alternativo.")
        self.provedor = provedor
        self.api_key = api_key
        self.modelo = modelo
        self.base_url = (base_url or self.URLS[provedor]).rstrip("/")
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.tentativas = tentativas
        self._sleep = sleep
        self._post = post or requests.post
        self._sem_temperatura = False

    @classmethod
    def do_config(cls):
        if _eh_url_groq(config.ALT_PROVEDOR) or _eh_url_groq(config.ALT_BASE_URL) or _eh_url_groq(config.ALT_MODELO):
            return None
        if not (config.ALT_PROVEDOR and config.ALT_API_KEY and config.ALT_MODELO):
            return None
        return cls(config.ALT_PROVEDOR, config.ALT_API_KEY, config.ALT_MODELO, config.ALT_BASE_URL,
                   config.ALT_MAX_TOKENS, config.ALT_TIMEOUT)

    @property
    def nome(self):
        return f"{self.provedor}/{self.modelo}"

    def _requisicao(self, conteudo, prompt):
        if self.provedor == "anthropic":
            corpo = {
                "model": self.modelo, "max_tokens": self.max_tokens, "system": prompt,
                "messages": [{"role": "user", "content": conteudo}],
            }
            cabecalhos = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
            url = f"{self.base_url}/v1/messages"
        else:
            campo = "max_completion_tokens" if "api.openai.com" in self.base_url else "max_tokens"
            corpo = {
                "model": self.modelo, campo: self.max_tokens,
                "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": conteudo}],
            }
            cabecalhos = {"Authorization": f"Bearer {self.api_key}"}
            url = f"{self.base_url}/chat/completions"
        if not self._sem_temperatura:
            corpo["temperature"] = 0.2
        cabecalhos["Content-Type"] = "application/json"
        return url, corpo, cabecalhos

    def _ler(self, dados):
        if self.provedor == "anthropic":
            texto = "".join(b.get("text", "") for b in dados.get("content", []) if b.get("type") == "text")
            truncado = dados.get("stop_reason") == "max_tokens"
        else:
            escolha = dados["choices"][0]
            texto = escolha["message"].get("content") or ""
            truncado = escolha.get("finish_reason") == "length"
        return texto, truncado

    @staticmethod
    def _resumo_erro_http(status_code, detalhe):
        """Extrai resumo legível de erro HTTP (sem despejar JSON cru no terminal)."""
        msg = (detalhe or "").strip()
        try:
            dados = json.loads(msg)
            err = dados.get("error") if isinstance(dados, dict) else None
            if isinstance(err, dict) and err.get("message"):
                msg = str(err["message"])
            elif isinstance(err, str):
                msg = err
        except Exception:
            pass
        low = msg.lower()
        if status_code == 429:
            if "tokens per minute" in low or "tpm" in low or "rate limit" in low:
                return "429 limite de tokens/minuto (TPM)"
            return "429 limite de requisições"
        if status_code == 413 or any(t in low for t in ("request too large", "reduce your message size", "context_length")):
            return f"{status_code} payload acima do limite de TPM"
        if status_code in (500, 502, 503, 504, 529):
            return f"{status_code} serviço temporariamente indisponível"
        msg = " ".join(msg.split())
        return f"{status_code}: {msg[:110]}" if msg else f"HTTP {status_code}"

    def gerar(self, conteudo, prompt):
        ultimo_erro = "n/d"
        eh_tpm = False
        for tentativa in range(self.tentativas):
            url, corpo, cabecalhos = self._requisicao(conteudo, prompt)
            log_detalhe.info(f"[cyan]➜ Processando com {self.nome} (tentativa {tentativa + 1}/{self.tentativas})...[/cyan]")
            try:
                resposta = self._post(url, json=corpo, headers=cabecalhos, timeout=self.timeout)
            except (requests.RequestException, ConnectionError, TimeoutError) as e:
                ultimo_erro = f"rede: {e}"
            else:
                if resposta.status_code == 200:
                    texto, truncado = self._ler(resposta.json())
                    if not texto.strip():
                        raise FalhaExtracao(f"Resposta vazia do {self.nome}.")
                    if truncado:
                        logger.warning(f"[yellow]⚠ {self.nome} atingiu ALT_MAX_TOKENS; a resposta pode estar incompleta.[/yellow]")
                    return texto
                detalhe = resposta.text[:300]
                detalhe_low = detalhe.lower()
                if resposta.status_code == 400 and "temperature" in detalhe_low and not self._sem_temperatura:
                    self._sem_temperatura = True
                    continue
                eh_erro_tamanho = resposta.status_code == 413 or (
                    resposta.status_code in (400, 429)
                    and any(t in detalhe_low for t in ("request too large", "reduce your message size", "context_length"))
                )
                if eh_erro_tamanho and len(conteudo) >= 1500:
                    metades = dividir_em_duas_partes(conteudo)
                    if len(metades) == 2:
                        log_detalhe.warning(
                            f"[yellow]  ⚠ {self.nome}: {resposta.status_code} acima do limite de TPM — "
                            f"dividindo entrada ({len(conteudo):,} chars) em 2 partes menores...[/yellow]"
                        )
                        r1 = self.gerar(metades[0], prompt)
                        self._sleep(15)
                        r2 = self.gerar(metades[1], prompt)
                        return unir_partes_extraidas([r1, r2])
                resumo_erro = self._resumo_erro_http(resposta.status_code, detalhe)
                if resposta.status_code not in (408, 409, 429, 500, 502, 503, 504, 529):
                    raise FalhaExtracao(f"{self.nome} recusou a requisição ({resumo_erro})")
                ultimo_erro = resumo_erro
                eh_tpm = "tokens per minute" in detalhe_low or "tpm" in detalhe_low or "tpm" in resumo_erro.lower()
            if tentativa < self.tentativas - 1:
                espera = min(10 * (2 ** tentativa), 90) + random.uniform(0, 3)
                if eh_tpm:
                    espera = max(espera, 35)
                log_detalhe.warning(
                    f"[yellow]  ⚠ {self.nome}: {escape(ultimo_erro)} — nova tentativa em {espera:.0f}s...[/yellow]"
                )
                self._sleep(espera)
        raise FalhaExtracao(f"{self.nome} falhou após {self.tentativas} tentativa(s): {ultimo_erro}")


class Extrator:
    """Fachada usada pelo pipeline: Gemini com fallback para provedor alternativo e/ou Perplexity."""

    def __init__(self, gemini=None, alternativo=None, ia_padrao=None):
        self.ia_padrao = (ia_padrao or config.IA_PADRAO).lower()
        alt = alternativo if alternativo is not None else ProvedorAlternativo.do_config()
        if alt and (_eh_url_groq(getattr(alt, "base_url", "")) or _eh_url_groq(getattr(alt, "modelo", ""))):
            alt = None
        self.alternativo = alt
        if self.ia_padrao == "alt" and not self.alternativo:
            raise ValueError("IA 'alt' escolhida, mas ALT_PROVEDOR/ALT_API_KEY/ALT_MODELO não estão no .env.")
        self.gemini = gemini or GerenciadorGemini(
            config.GEMINI_API_KEYS, config.GEMINI_MODELS, config.GEMINI_MAX_OUTPUT_TOKENS,
            timeout=config.GEMINI_TIMEOUT,
        )
        self._gemini_esgotado = False

    def definir_callback_evento(self, callback):
        if hasattr(self.gemini, "definir_callback_evento"):
            self.gemini.definir_callback_evento(callback)

    def resetar_modelos_usados(self):
        if hasattr(self.gemini, "resetar_modelos_usados"):
            self.gemini.resetar_modelos_usados()

    def obter_modelos_usados(self):
        if hasattr(self.gemini, "obter_modelos_usados"):
            return self.gemini.obter_modelos_usados()
        return []

    def extrair(
        self,
        conteudo,
        prompt,
        apenas_tier_principal=False,
        timeout_override=None,
        permitir_auto_divisao=True,
        preferir_leve=False,
    ):
        if self.ia_padrao == "alt" or (self._gemini_esgotado and self.alternativo):
            try:
                return self.alternativo.gerar(conteudo, prompt)
            except FalhaExtracao as e:
                if apenas_tier_principal:
                    raise
                logger.warning(f"[yellow]⚠ {escape(str(e))} Usando Gemini como fallback...[/yellow]")
        if self.ia_padrao == "perplexity":
            try:
                return extrair_com_perplexity(conteudo, prompt)
            except Exception as e:
                if apenas_tier_principal:
                    raise FalhaExtracao(str(e))
                logger.warning(f"[yellow]⚠ Erro no Perplexity: {escape(str(e))}. Usando Gemini como fallback...[/yellow]")
        try:
            kwargs = {}
            if apenas_tier_principal:
                kwargs.update(max_rodadas=2, tempo_max=120, apenas_tier_principal=True)
            if timeout_override is not None:
                kwargs["timeout_override"] = timeout_override
            if not permitir_auto_divisao:
                kwargs["permitir_auto_divisao"] = False
            if preferir_leve and not apenas_tier_principal:
                kwargs["preferir_leve"] = True
            if kwargs:
                try:
                    return self.gemini.extrair(conteudo, prompt, **kwargs)
                except TypeError:
                    kwargs.pop("preferir_leve", None)
                    kwargs.pop("permitir_auto_divisao", None)
                    kwargs.pop("timeout_override", None)
                    return self.gemini.extrair(conteudo, prompt, **kwargs) if kwargs else self.gemini.extrair(conteudo, prompt)
            return self.gemini.extrair(conteudo, prompt)
        except FalhaExtracao as falha:
            if apenas_tier_principal:
                raise
            if self.alternativo and config.FALLBACK_ALT and self.ia_padrao != "alt":
                logger.warning(f"[yellow]⚠ {escape(str(falha))} Tentando {self.alternativo.nome}...[/yellow]")
                try:
                    resposta = self.alternativo.gerar(conteudo, prompt)
                    self._gemini_esgotado = True
                    return resposta
                except FalhaExtracao as e:
                    logger.warning(f"[yellow]⚠ {escape(str(e))}[/yellow]")
            if not (config.FALLBACK_PERPLEXITY and config.PERPLEXITY_API_KEY and self.ia_padrao != "perplexity"):
                raise falha
            logger.warning(f"[yellow]⚠ {escape(str(falha))} Tentando Perplexity como último recurso...[/yellow]")
            try:
                return extrair_com_perplexity(conteudo, prompt)
            except Exception as e:
                logger.warning(f"[yellow]⚠ Perplexity também falhou: {escape(str(e))}[/yellow]")
                raise falha
