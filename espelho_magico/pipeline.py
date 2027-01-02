"""Pipeline: planejamento de edições, extração com cache de partes, dupla verificação e publicação."""
import concurrent.futures
import datetime
import hashlib
import json
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from rich.panel import Panel

from . import config, futebol
from .agenda_gol import (
    consolidar_bloco_resultados_recentes,
    extrair_agenda_do_markdown,
    extrair_data_markdown,
    resolver_resultados_agenda_anterior_detalhado,
    salvar_agenda_por_data,
)
from .consolidacao import (
    SEPARADOR,
    aplicar_cabecalho_edicao,
    condensar_catalogos_mensais_detalhado,
    consolidar_secoes_mesmo_assunto,  # noqa: F401
    consolidar_secoes_mesmo_assunto_detalhado,
    converter_dialogos_roteiro_em_prosa,
    deduplicar_fechamento_mercado,
    deduplicar_giros_contra_manchetes,
    deduplicar_paragrafos_intra_secao,
    deduplicar_secoes,
    desescapar_cifroes_moeda_markdown,
    eh_extracao_vazia_ou_invalida,
    escapar_cifroes_moeda_markdown,
    extrair_data_de_texto,
    formatar_data_email,
    identificar_secoes_multifonte,
    inserir_apos_h1,
    normalizar_tts,
    realinhar_subsecoes_desalinhadas_detalhado,
    realocar_em_alta_em_baixa,
    reconciliar_conflitos_factuais_detalhado,
    remover_secoes_vazias,
    sanitizar_markdown_final,
)
from .deduplicacao import (
    carregar_historico_noticias,
    deve_deduplicar_noticias,
    filtrar_email_noticias_repetidas,
    registrar_noticias_extraidas,
)
from .drive_client import upload_para_drive
from .gmail_client import ErroEscopoDrive, autenticar_drive_leitura, autenticar_google, buscar_emails, marcar_como_lido
from .grounding import (
    enriquecer_vinculos_entidades_detalhado,
    extrair_vinculos_ancora_markdown,
    normalizar_cargos_ex_entidades_detalhado,
    podar_vinculos_fantasmas_ancora,
)
from .html_cleaner import limpar_linhas, preparar_conteudo
from .llm import (
    Extrator,
    FalhaExtracao,
    dividir_conteudo_com_metadados,
    modelo_eh_inferior,
    unir_partes_extraidas,
    verificar_completude,
)
from .log import console, contexto_grupo, escape, log_arquivo, log_detalhe, logger  # noqa: F401
from .memoria_editorial import (
    deduplicar_contra_ultimos_episodios,
    filtrar_giro_contra_programas_donos_ptbr,
    indexar_diretorios_memoria,
    indexar_drive_memoria,
    indexar_markdown_memoria,
    injetar_callbacks_memoria_detalhado,
    registrar_drive_id_edicao,
    sincronizar_memoria_incremental,
)
from .notificacao import notificar_conclusao_rodada
from .pos_producao import (
    ErroFFmpegAusente,
    executar_lote_pos_producao,
    listar_arquivos_downloads_hoje,
    listar_arquivos_fila,
    resolver_identidades_reels_lote,
    verificar_ffmpeg,
)
from .prompt_renderer import (
    ErroRenderizacaoPrompt,
    limpar_arquivos_temporarios,
    limpar_pasta_prompts_temporarios,
    renderizar_prompt_programa,  # noqa: F401
    renderizar_todos_programas,  # noqa: F401
    salvar_prompt_edicao,
    validar_todas_combinacoes_prompts,
)
from .spotify_copy import gerar_e_salvar_copy_spotify
from .saude import diagnosticar_saude, registrar_qa_programa
from .telemetry import painel_metricas, registrar_metrica
from .ui import (
    dica_notebooklm,  # noqa: F401
    encurtar_nome_modelo,
    formatar_aviso_emails_outro_turno,
    formatar_kb as _formatar_kb,
    formatar_modelo_resumo,
    painel_configuracao as _painel_configuracao,  # noqa: F401
    painel_emails_outro_turno,
    painel_standby as _painel_standby,
    painel_status,
    renderizar_verificacao_se_preciso,
    resumo_datas_grupo as _resumo_datas_grupo,  # noqa: F401
    tabela_auditoria_qa,
    tabela_plano as _tabela_plano,
    tabela_resumo as _tabela_resumo,  # noqa: F401
    tocar_sinal_conclusao,
)
from .ui_terminal import ETAPAS_UI, UITerminal
from .validacao import (
    AVISO,
    CODIGOS_AUDITOR_SEMANTICO,  # noqa: F401
    CODIGOS_QA_REPARAVEIS,
    aplicar_dupla_verificacao,
    aplicar_limpeza_estrutural_pos_auditoria,
    auditar_consistencia_semantica_detalhado,
    auditar_markdown_qa,
    auditar_prompt_edicao_qa,
    auto_reparar_qa_cirurgico,
    compactar_mega_edicao_detalhado,
    contar_noticias,
    detectar_giro_sem_bullets,
    encontrar_blocos_lista_extensa,
    reestruturar_listas_extensas_detalhado,
    renderizar_relatorio,  # noqa: F401
    reorganizar_bloco_final,
    sanitizar_markdown_estrutural,
    validar_roteiro_md,
)
from .web_sources import (
    _ALIASES_PREFIXO,
    _FUSO_BRT,
    _chave_cronologica_email,
    _eh_edicao_night,
    _extrair_data_item,
    _post_ja_extraido_localmente,  # noqa: F401
    agrupar_emails,
    buscar_edicoes_faltantes_na_web,
    buscar_email_de_url,
    carregar_controle_fontes,  # noqa: F401
    desfazer_controle_fonte,
    eh_peak_weekend_reader,
    limpar_pasta_resultados_markdown,
    maior_edicao_existente,
    montar_contexto_edicao_anterior,
    nome_fallback,
    programa_ja_gerado_hoje,
    registrar_edicao_processada,
    registrar_fontes_processadas,
    registrar_historico_pautas,
    sincronizar_controle_edicoes,
    sincronizar_controle_fontes_com_local,  # noqa: F401
    ultima_data_extraida_local,  # noqa: F401
)

ETAPAS_GRUPO = ETAPAS_UI  # Coleta · Pré-limpeza HTML · Extração LLM · Consolidação · Grounding · Validação & QA · Gravação
_CACHE_EXPIRACAO_HORAS = 48

_INSTRUCAO_PARTE_POR_IDIOMA = {
    "pt": (
        "<modo_parte>\n"
        "Este conteúdo é a PARTE {i} de {n} de uma mesma edição, fatiada por tamanho para caber no limite da IA. "
        "Extraia normalmente TODAS as notícias desta parte seguindo as regras acima, mas NÃO crie nem extraia nenhuma "
        "seção de enquete (`## Enquete do Dia` / `## Daily Poll`). "
        "NUNCA escreva avisos meta como 'A resposta oficial não consta nesta parte da edição' em quizzes/curiosidades: "
        "se o gabarito não estiver nesta parte, preencha `**Resposta:** ...` diretamente com a resposta factual.\n"
        "</modo_parte>"
    ),
    "en": (
        "<part_mode>\n"
        "This input is PART {i} of {n} of the same edition, split by size to fit context limits. "
        "Output MUST be 100% English — NEVER output Portuguese words or translations. "
        "Extract ALL news stories from this part following the English rules above, NEVER create reader poll sections "
        "(`## Daily Poll` / `## Listener Feedback`), and NEVER write meta notes about missing answers in trivia/quizzes: "
        "write `**Answer:** ...` directly if present or keep clues clean.\n"
        "</part_mode>"
    ),
}
_INSTRUCAO_PARTE = _INSTRUCAO_PARTE_POR_IDIOMA["pt"]

_INSTRUCAO_SEGUNDA_PASSAGEM_POR_IDIOMA = {
    "pt": (
        "<segunda_passagem_revisao>\n"
        "ATENÇÃO: A primeira tentativa deste trecho precisou usar um modelo leve de fallback. "
        "Reextraia o conteúdo abaixo do zero com rigor máximo do modelo principal:\n"
        "- Se este trecho for 100% comercial, cupom de desconto, oferta de Black Friday ou publieditorial sem notícia real, "
        "responda APENAS com `[SEM_CONTEUDO_EDITORIAL]`.\n"
        "- Para todas as notícias legítimas, copie 100% dos fatos, números, parágrafos e citações na íntegra (sem resumir).\n"
        "</segunda_passagem_revisao>"
    ),
    "en": (
        "<second_pass_review>\n"
        "ATTENTION: The initial attempt for this excerpt used a lightweight fallback model. "
        "Re-extract the content below from scratch in 100% English (NEVER output Portuguese):\n"
        "- If this excerpt is 100% commercial promo, affiliate coupon, or pure native ad with zero editorial news, "
        "reply ONLY with `[SEM_CONTEUDO_EDITORIAL]`.\n"
        "- For all legitimate news stories, preserve 100% of facts, figures, paragraphs, and quotes verbatim.\n"
        "</second_pass_review>"
    ),
}
_INSTRUCAO_SEGUNDA_PASSAGEM = _INSTRUCAO_SEGUNDA_PASSAGEM_POR_IDIOMA["pt"]


@dataclass
class Opcoes:
    dry_run: bool = False
    unificar: str = "auto"  # "auto" | "perguntar" | "sim" | "nao"
    grupos: list = field(default_factory=list)
    interativo: bool = True
    max_workers: int = 0
    ia: str = ""  # "" = IA_PADRAO do .env | "gemini" | "alt" | "perplexity"
    urls: list = field(default_factory=list)
    verificar_web: bool = True
    forcar_pares: bool = False
    verbose: bool = False
    so_rss: bool = False
    sem_som: bool = False
    sem_ui: bool = False
    sem_memoria: bool = False
    sem_spotify: bool = False
    turno: str = ""
    forcar: bool = False
    respeitar_grade: bool = False
    ignorar_grade: bool = False
    weekend_reader: str = "auto"
    extracao_json: bool | None = None


@dataclass
class ConfigGrupo:
    chave: str
    emails: list
    titulo_base: str
    nome_final: str
    unificar: bool = False
    chaves_fontes: list = field(default_factory=list)
    contexto_edicao_anterior: str = ""
    origem_montagem: str = ""


@dataclass
class ItemStandBy:
    titulo_base: str
    fonte_recebida: str
    data_recebida: datetime.date
    aguardando: str
    data_esperada: datetime.date
    expira_em: datetime.date


@dataclass
class ResultadoGrupo:
    nome: str
    status: str  # "ok" | "parcial" | "erro" | "ignorado" | "dry"
    mensagem: str
    resumo: str = ""
    segundos: float = 0.0
    noticias: int = 0
    verificacao: str = ""
    tem_aviso: bool = False
    caracteres: int = 0
    subsecoes: int = 0
    modelo: str = ""
    drive_id: str = ""
    caminho_prompt: str = ""
    prompt_podcast: str = ""
    caminho_spotify: str = ""
    fontes: int = 0
    grounding_injetados: int = 0
    grounding_corrigidos: int = 0
    grounding_resumo: str = "—"
    grounding_modelo: str = ""
    grounding_segundos: float = 0.0
    grounding_candidatos: int = 0
    grounding_descartados_evidencia: int = 0
    grounding_fallbacks_429: int = 0
    qa_erros: int = 0
    qa_avisos: int = 0
    qa_detalhes: list = field(default_factory=list)

    def __str__(self):
        return self.mensagem


def carregar_prompt(nome):
    return (config.PROMPTS_DIR / f"{nome}.md").read_text(encoding="utf-8").strip()


def _norm_arb(texto):
    import unicodedata

    sem_ac = "".join(
        ch for ch in unicodedata.normalize("NFKD", str(texto or "").lower())
        if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", sem_ac).strip()


def _extrair_artigos_html_rss(conteudo_html):
    """Extrai blocos `<article ...>...</article>` de HTML RSS agregado preservando o markup original."""
    import html as _html

    artigos = []
    if not conteudo_html or "<article" not in conteudo_html.lower():
        return artigos
    for m in re.finditer(r"(<article\b[^>]*>.*?</article>)", conteudo_html, re.I | re.S):
        bloco = m.group(1)
        m_url = re.search(r'data-url="([^"]+)"', bloco, re.I) or re.search(r'href="([^"]+)"', bloco, re.I)
        url = _html.unescape(m_url.group(1)).strip().lower().rstrip("/") if m_url else ""
        m_ek = re.search(r'data-evento-key="([^"]+)"', bloco, re.I)
        evento_key = _html.unescape(m_ek.group(1)).strip().lower() if m_ek else ""
        m_ds = re.search(r'data-dono-sugerido="([^"]+)"', bloco, re.I)
        dono_sugerido = _html.unescape(m_ds.group(1)).strip() if m_ds else ""
        m_sc = re.search(r'data-destaque-score="(\d+)"', bloco, re.I)
        destaque_score = int(m_sc.group(1)) if m_sc else None
        m_tit = re.search(r"<h2[^>]*>(.*?)</h2>", bloco, re.I | re.S)
        tit_raw = re.sub(r"<[^>]+>", " ", m_tit.group(1)) if m_tit else ""
        titulo = re.sub(r"\s+", " ", _html.unescape(tit_raw)).strip()
        texto = re.sub(r"<[^>]+>", " ", bloco)
        texto = re.sub(r"\s+", " ", _html.unescape(texto)).strip()
        eh_destaque = "[prioridade: destaque" in bloco.lower()
        artigos.append({
            "bloco": bloco,
            "url": url,
            "titulo": titulo,
            "texto": texto,
            "eh_destaque": eh_destaque,
            "evento_key": evento_key,
            "dono_sugerido": dono_sugerido,
            "destaque_score": destaque_score,
        })
    return artigos


def _reconstruir_html_rss_sem_blocos(conteudo_html, blocos_remover):
    """Remove os blocos `<article>` indicados mantendo o cabeçalho/rodapé HTML do feed."""
    alvo_set = set(blocos_remover or ())
    if not alvo_set:
        return conteudo_html
    partes = re.split(r"\s*<hr\s*/?>\s*", conteudo_html, flags=re.I)
    mantidas = [p for p in partes if not any(b in p for b in alvo_set)]
    return "\n<hr/>\n".join(mantidas)


def _artigos_rss_sao_mesma_pauta(a, b, limiar_sim=0.55, min_tokens=3):
    from difflib import SequenceMatcher

    if a.get("url") and b.get("url") and a["url"] == b["url"]:
        return True
    ek_a = str(a.get("evento_key") or "").strip().lower()
    ek_b = str(b.get("evento_key") or "").strip().lower()
    if ek_a and ek_b and len(ek_a) >= 6 and ek_a == ek_b:
        return True
    ta, tb = _norm_arb(a.get("titulo")), _norm_arb(b.get("titulo"))
    if not ta or not tb:
        return False
    if SequenceMatcher(None, ta, tb).ratio() >= float(limiar_sim):
        return True
    stop = {"para", "com", "sobre", "apos", "entre", "como", "mais", "nova", "novo", "anos", "pode", "esta", "este", "that", "with", "from", "will"}
    toks_a = {t for t in re.findall(r"[a-z0-9]{4,}", ta) if t not in stop}
    toks_b = {t for t in re.findall(r"[a-z0-9]{4,}", tb) if t not in stop}
    return len(toks_a & toks_b) >= int(min_tokens)


_TERMOS_AUDIOVISUAL_EXPLICITO_ARB = (
    "filme", "filmes", "movie", "movie trailer", "serie", "series", "cinema",
    "adaptacao", "live-action", "live action", "temporada", "netflix", "hbo",
    "prime video", "disney+", "animacao", "bilheteria", "elenco", "diretor",
    "trailer do filme",
)


def _escolher_dono_artigo_ptbr(artigo, prog_a, prog_b, regra, artigo_b=None):
    """Decide o programa dono conforme hits de `dono_se_termos` no par de artigos (fallback `dono_padrao`)."""
    partes_txt = [f"{artigo.get('titulo', '')} {artigo.get('texto', '')[:450]}"]
    if isinstance(artigo_b, dict):
        partes_txt.append(f"{artigo_b.get('titulo', '')} {artigo_b.get('texto', '')[:450]}")
    texto_n = _norm_arb(" ".join(partes_txt))
    mapa_termos = regra.get("dono_se_termos") or {}
    hits = {}
    for prog in (prog_a, prog_b):
        termos = mapa_termos.get(prog) or []
        hits[prog] = sum(
            1 for t in termos
            if re.search(rf"(?<![a-z0-9]){re.escape(_norm_arb(t))}(?![a-z0-9])", texto_n)
        )

    # Evita desviar matéria puramente de games para Pipoca Vencida apenas por palavras como
    # "personagens" ou "easter eggs" sem gancho audiovisual explícito no par.
    pares_n = {_norm_arb(prog_a), _norm_arb(prog_b)}
    if pares_n == {"controle quebrado", "pipoca vencida"}:
        tem_audiovisual = any(
            re.search(rf"(?<![a-z0-9]){re.escape(_norm_arb(t))}(?![a-z0-9])", texto_n)
            for t in _TERMOS_AUDIOVISUAL_EXPLICITO_ARB
        )
        if not tem_audiovisual:
            dono_g = prog_a if _norm_arb(prog_a) == "controle quebrado" else prog_b
            perd_g = prog_b if dono_g == prog_a else prog_a
            return dono_g, perd_g

    # Sinal forte da triagem semântica em lote (v6.15), nunca cruzando com Dispatch EN.
    for art_ref in (artigo, artigo_b):
        if not isinstance(art_ref, dict):
            continue
        ds_n = _norm_arb(art_ref.get("dono_sugerido") or "")
        if not ds_n or "out of order dispatch" in ds_n:
            continue
        if ds_n == _norm_arb(prog_a):
            hits[prog_a] += 4
        elif ds_n == _norm_arb(prog_b):
            hits[prog_b] += 4

    if hits[prog_a] > hits[prog_b]:
        return prog_a, prog_b
    if hits[prog_b] > hits[prog_a]:
        return prog_b, prog_a
    padrao = str(regra.get("dono_padrao") or prog_a).strip()
    if _norm_arb(padrao) == _norm_arb(prog_b):
        return prog_b, prog_a
    return prog_a, prog_b


def _enriquecer_html_dono_arbitragem(em_dono, art_dono, art_perd):
    """Anexa o conteúdo mais rico do artigo perdedor ao bloco do dono para evitar perda silenciosa de detalhes."""
    import html as _html

    html_dono = em_dono.get("conteudo_html") or ""
    bloco_dono = art_dono.get("bloco") or ""
    if not html_dono or not bloco_dono or bloco_dono not in html_dono:
        return False
    marcador = "[Complemento editorial]"
    tit_perd = str(art_perd.get("titulo") or "").strip()
    if marcador in bloco_dono and tit_perd and tit_perd in bloco_dono:
        return False
    corpo_perd = re.sub(r"</?(?:article|section|header|footer|div)[^>]*>", "", str(art_perd.get("bloco") or ""), flags=re.I).strip()
    if not corpo_perd:
        return False
    bloco_novo = bloco_dono
    if art_perd.get("eh_destaque") and not art_dono.get("eh_destaque"):
        bloco_novo = re.sub(
            r"\[PRIORIDADE:\s*GIRO\s+R[ÁA]PIDO\]",
            "[PRIORIDADE: DESTAQUE]",
            bloco_novo,
            flags=re.I,
        )
        art_dono["eh_destaque"] = True
    complemento = (
        f"\n<div class=\"complemento-arbitragem\"><p><strong>{marcador}:</strong> "
        f"{_html.escape(tit_perd)}</p>\n{corpo_perd}</div>\n"
    )
    if re.search(r"</article\s*>", bloco_novo, re.I):
        bloco_novo = re.sub(r"</article\s*>", f"{complemento}</article>", bloco_novo, count=1, flags=re.I)
    else:
        bloco_novo = f"{bloco_novo}\n{complemento}"
    em_dono["conteudo_html"] = html_dono.replace(bloco_dono, bloco_novo, 1)
    art_dono["bloco"] = bloco_novo
    art_dono["texto"] = f"{art_dono.get('texto', '')} {art_perd.get('texto', '')}".strip()
    return True


def aplicar_triagem_lote_rss_configs(
    configs,
    *,
    cliente_llm=None,
    modo_offline=False,
    cfg_triagem=None,
    caminho_memoria=None,
):
    """Roda 1 chamada de triagem semântica em lote por programa com e-mail RSS (v6.15/v7.0-alpha, fail-open)."""
    import html as _html

    from .memoria_editorial import obter_itens_recentes_programa
    from .triagem_lote import aplicar_triagem_lote_itens

    resumo_total = {
        "programas": 0,
        "avaliados": 0,
        "cache_hits": 0,
        "descartados_escopo": 0,
        "descartados_evergreen": 0,
        "descartados_duplicata_recente": 0,
        "agrupados_evento": 0,
        "evento_keys": 0,
        "fallbacks": 0,
        "motivo_fallback": "",
    }
    if not configs or modo_offline or cliente_llm is None:
        return resumo_total
    try:
        for cfg in configs:
            rss_emails = [e for e in (getattr(cfg, "emails", None) or []) if (e.get("origem") or "").lower() == "rss"]
            if not rss_emails:
                continue
            eh_en = (
                (getattr(cfg, "chave", "") or "").lower() in config.PREFIXOS_INGLES
                or "out of order dispatch" in _norm_arb(getattr(cfg, "titulo_base", ""))
            )
            idioma_cfg = "en" if eh_en else "pt"
            teto_dest = config.obter_config_triagem(cfg.titulo_base).get("max_destaques", 5)

            # Carrega títulos/entidades d-1..d-2 do mesmo programa para dedup cross-language (EN↔PT) no prompt.
            itens_recentes_prog = []
            if caminho_memoria is not None:
                try:
                    itens_recentes_prog = obter_itens_recentes_programa(
                        cfg.titulo_base,
                        dias=2,
                        caminho_db=caminho_memoria,
                    )
                except Exception as exc_rec:
                    logger.debug(f"[TriagemLote] Histórico d-1..d-2 ignorado ({exc_rec}).")

            for em in rss_emails:
                html_orig = em.get("conteudo_html") or ""
                arts = _extrair_artigos_html_rss(html_orig)
                if not arts:
                    continue
                itens_in = [
                    {
                        "id": f"a_{i}",
                        "titulo": a["titulo"],
                        "url": a["url"],
                        "conteudo_html": a["bloco"],
                        "prioridade": "DESTAQUE" if a["eh_destaque"] else "GIRO_RAPIDO",
                    }
                    for i, a in enumerate(arts)
                ]
                filtrados, st = aplicar_triagem_lote_itens(
                    cfg.titulo_base,
                    itens_in,
                    idioma=idioma_cfg,
                    cliente_llm=cliente_llm,
                    cfg=cfg_triagem,
                    modo_offline=modo_offline,
                    max_destaques=teto_dest,
                    itens_recentes=itens_recentes_prog,
                )
                resumo_total["programas"] += 1
                resumo_total["avaliados"] += len(itens_in)
                resumo_total["cache_hits"] += int(st.get("cache_hits", 0))
                resumo_total["descartados_escopo"] += int(st.get("descartados_escopo", 0))
                resumo_total["descartados_evergreen"] += int(st.get("descartados_evergreen", 0))
                resumo_total["descartados_duplicata_recente"] += int(st.get("descartados_duplicata_recente", 0))
                resumo_total["agrupados_evento"] += int(st.get("agrupados_evento", 0))
                resumo_total["evento_keys"] += sum(1 for f_it in filtrados if str(f_it.get("evento_key") or "").strip())
                if st.get("fallback"):
                    resumo_total["fallbacks"] += 1
                    resumo_total["motivo_fallback"] = str(st.get("motivo_fallback") or "erro")
                    continue

                blocos_out = []
                for f_it in filtrados:
                    bloco = str(f_it.get("conteudo_html") or "")
                    attrs_extra = ""
                    if f_it.get("evento_key"):
                        attrs_extra += f' data-evento-key="{_html.escape(str(f_it["evento_key"]), quote=True)}"'
                    if f_it.get("dono_sugerido") and not eh_en:
                        attrs_extra += f' data-dono-sugerido="{_html.escape(str(f_it["dono_sugerido"]), quote=True)}"'
                    if f_it.get("destaque_score") is not None:
                        attrs_extra += f' data-destaque-score="{_html.escape(str(f_it["destaque_score"]), quote=True)}"'
                    if attrs_extra and re.search(r"<article\b[^>]*>", bloco, re.I):
                        bloco = re.sub(
                            r"(<article\b)([^>]*)(>)",
                            lambda m: f"{m.group(1)}{m.group(2)}{attrs_extra}{m.group(3)}",
                            bloco,
                            count=1,
                            flags=re.I,
                        )
                    if f_it.get("prioridade") == "DESTAQUE":
                        bloco = re.sub(
                            r"\[PRIORIDADE:\s*GIRO\s+R[ÁA]PIDO[^\]]*\]",
                            "[PRIORIDADE: DESTAQUE — matéria completa]",
                            bloco,
                            flags=re.I,
                        )
                    elif f_it.get("prioridade") == "GIRO_RAPIDO":
                        bloco = re.sub(
                            r"\[PRIORIDADE:\s*DESTAQUE[^\]]*\]",
                            "[PRIORIDADE: GIRO RÁPIDO — 1 frase seca]",
                            bloco,
                            flags=re.I,
                        )
                    blocos_out.append(bloco)

                if blocos_out:
                    em["conteudo_html"] = (
                        "<html><body>\n"
                        f"<h1>{_html.escape(cfg.titulo_base)}</h1>\n"
                        "<hr/>\n"
                        + "\n<hr/>\n".join(blocos_out)
                        + "\n</body></html>"
                    )
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Triagem semântica em lote ignorada (fail-open): {escape(str(exc))}[/yellow]")
    return resumo_total


def _filtrar_emails_errata_atrasados(emails, titulo_base="", caminho_controle_edicoes=None):
    """Descarta e-mails atrasados de errata/reenvio (`d-1` ou anterior) quando há edição mais recente no lote ou já gerada."""
    if not emails:
        return [], 0
    try:
        pats = getattr(config, "CONSOLIDACAO_PADROES_ASSUNTO_ERRATA_REENVIO", None) or (
            r"\berrata\b",
            r"\breenvio\b",
            r"\bcorre[çc][ãa]o\b",
            r"\bcalma,\s+aqui\s+est[ãa]o\b",
            r"\besquecemos\b",
        )
        rxs = [re.compile(p, re.I) for p in pats if str(p).strip()]
        if not rxs:
            return emails, 0

        data_ultima_ed = None
        if caminho_controle_edicoes and Path(caminho_controle_edicoes).exists() and titulo_base:
            try:
                dados_ed = json.loads(Path(caminho_controle_edicoes).read_text(encoding="utf-8"))
                reg = dados_ed.get(titulo_base) if isinstance(dados_ed, dict) else None
                dt_str = str(reg.get("data") or reg.get("ultima_data") or "").strip() if isinstance(reg, dict) else ""
                if dt_str:
                    data_ultima_ed = extrair_data_de_texto(dt_str)
            except Exception:
                data_ultima_ed = None

        datas_lote = [d for d in (_extrair_data_item(e) for e in emails) if d is not None]
        data_max_lote = max(datas_lote) if datas_lote else None

        mantidos = []
        descartados = 0
        for e in emails:
            if (e.get("origem") or "").lower() == "rss":
                mantidos.append(e)
                continue
            dt_e = _extrair_data_item(e)
            assunto = str(e.get("assunto") or "")
            corpo_ini = str(e.get("conteudo_html") or "")[:600]
            parece_errata = any(rx.search(assunto) or rx.search(corpo_ini) for rx in rxs)
            atrasado_ed = bool(data_ultima_ed and dt_e and dt_e <= data_ultima_ed)
            atrasado_lote = bool(data_max_lote and dt_e and dt_e < data_max_lote)
            # Nunca descarta se for o único e-mail legítimo de uma data ainda não gerada.
            if parece_errata and (atrasado_ed or (atrasado_lote and len(emails) >= 2)):
                descartados += 1
                logger.warning(
                    f"[yellow]⚠ [{escape(titulo_base or 'email')}] Ignorado e-mail atrasado de errata/reenvio "
                    f"({dt_e or '?'}): {escape(assunto[:80])}[/yellow]"
                )
                continue
            mantidos.append(e)
        return (mantidos if mantidos else emails), descartados
    except Exception as exc:
        logger.debug(f"[Errata d-1] Checagem ignorada (fail-open: {exc})")
        return emails, 0


def _filtrar_blocos_requentados_baseline_integridade(
    entradas,
    *,
    programa="",
    edicao_atual=None,
    caminho_db=None,
    dias_recentes=3,
):
    """Remove parágrafos/blocos de reenvio `d-1..d-2` do baseline de `Integridade (números)` (fail-open).

    Evita que um e-mail de errata/reenvio da véspera faça o auto-reparo ressuscitar pautas já cobertas.
    """
    if not entradas or not (programa or "").strip():
        return entradas
    try:
        from .memoria_editorial import (
            eh_requentamento_memoria_recente,
            obter_itens_recentes_programa,
            obter_ultimos_episodios_programa,
        )

        itens_janela = obter_itens_recentes_programa(
            programa,
            dias=dias_recentes,
            edicao_excluir=edicao_atual,
            caminho_db=caminho_db,
        )
        secoes_ant = obter_ultimos_episodios_programa(
            programa,
            limite_episodios=max(2, int(dias_recentes or 3)),
            caminho_db=caminho_db,
            edicao_excluir=edicao_atual,
        )
        cands = []
        vistos = set()
        for r in [*itens_janela, *secoes_ant]:
            ch = (r.get("data_iso"), r.get("edicao"), r.get("titulo_secao"))
            if ch not in vistos:
                vistos.add(ch)
                cands.append(r)
        if not cands:
            return entradas

        saida = []
        descartados = 0
        for ent in entradas:
            blocos = re.split(r"\n{2,}", str(ent or ""))
            mantidos = []
            for blk in blocos:
                st_b = blk.strip()
                if len(st_b) >= 60:
                    tit_b = st_b.splitlines()[0][:120].lstrip("#").strip()
                    eh_req, _ = eh_requentamento_memoria_recente(tit_b, st_b, cands)
                    if eh_req:
                        descartados += 1
                        continue
                mantidos.append(blk)
            reconst = "\n\n".join(mantidos).strip()
            if reconst:
                saida.append(reconst)
        if descartados:
            log_detalhe.info(
                f"[cyan]🧹 Baseline de integridade ({escape(programa)}): {descartados} bloco(s) "
                f"requentado(s) de edição anterior ignorado(s)[/cyan]"
            )
        return saida if saida else entradas
    except Exception as exc:
        logger.debug(f"[Baseline integridade] Falha ignorada (fail-open): {exc}")
        return entradas


def arbitrar_conflitos_rss_ptbr(configs, cfg_arbitragem=None):
    """Arbitra pautas RSS duplicadas entre pares PT-BR antes do `ThreadPoolExecutor` (sem tocar no `Dispatch` EN).

    Nunca remove um artigo se isso esvaziar o concorrente abaixo de 1 destaque/artigo restante.
    """
    resumo = {"conflitos": 0, "removidos": [], "enriquecidos": 0}
    cfg_arb = cfg_arbitragem if isinstance(cfg_arbitragem, dict) else (getattr(config, "ARBITRAGEM_CRUZADA_PTBR", None) or {})
    if not configs or not cfg_arb.get("ativo", True):
        return resumo
    try:
        regras = list(cfg_arb.get("regras_dono_rss") or [])
        ignorar_idiomas = {str(x).strip().lower() for x in (cfg_arb.get("ignorar_idiomas") or ["en"])}
        lim_sim = float(cfg_arb.get("limiar_similaridade_titulo", 0.55))
        min_tok = int(cfg_arb.get("min_tokens_comuns_titulo", 3))
        enriquecer_ativo = bool(cfg_arb.get("enriquecer_dono_se_perdedor_maior", True))
        fator_tam = float(cfg_arb.get("enriquecer_fator_tamanho", 1.25))

        mapa_cfg = {}
        for cfg in configs:
            if (getattr(cfg, "chave", "") or "").lower() in config.PREFIXOS_INGLES and "en" in ignorar_idiomas:
                continue
            if "out of order dispatch" in _norm_arb(getattr(cfg, "titulo_base", "")) and "en" in ignorar_idiomas:
                continue
            mapa_cfg[_norm_arb(cfg.titulo_base)] = cfg

        for regra in regras:
            pares = list(regra.get("pares") or [])
            if len(pares) != 2:
                continue
            p_a, p_b = str(pares[0]).strip(), str(pares[1]).strip()
            cfg_a = mapa_cfg.get(_norm_arb(p_a))
            cfg_b = mapa_cfg.get(_norm_arb(p_b))
            if not cfg_a or not cfg_b:
                continue

            rss_a = [e for e in (cfg_a.emails or []) if (e.get("origem") or "").lower() == "rss"]
            rss_b = [e for e in (cfg_b.emails or []) if (e.get("origem") or "").lower() == "rss"]
            if not rss_a or not rss_b:
                continue

            arts_a = [(e, a) for e in rss_a for a in _extrair_artigos_html_rss(e.get("conteudo_html") or "")]
            arts_b = [(e, a) for e in rss_b for a in _extrair_artigos_html_rss(e.get("conteudo_html") or "")]
            rem_por_email = {}

            for em_a, art_a in arts_a:
                for em_b, art_b in arts_b:
                    if art_a["bloco"] in rem_por_email.get(id(em_a), set()) or art_b["bloco"] in rem_por_email.get(id(em_b), set()):
                        continue
                    if not _artigos_rss_sao_mesma_pauta(art_a, art_b, limiar_sim=lim_sim, min_tokens=min_tok):
                        continue

                    dono, perdedor = _escolher_dono_artigo_ptbr(art_a, p_a, p_b, regra, artigo_b=art_b)
                    if dono == p_a:
                        em_dono, art_dono = em_a, art_a
                        em_perd, art_perd, arts_perd = em_b, art_b, arts_b
                    else:
                        em_dono, art_dono = em_b, art_b
                        em_perd, art_perd, arts_perd = em_a, art_a, arts_a

                    # Garante que o programa perdedor nunca fique sem pelo menos 1 destaque/artigo restante.
                    blos_rem = rem_por_email.setdefault(id(em_perd), set())
                    restantes = [a for em_x, a in arts_perd if a["bloco"] not in blos_rem and a["bloco"] != art_perd["bloco"]]
                    destaques_antes = sum(1 for _, a in arts_perd if a["eh_destaque"] and a["bloco"] not in blos_rem)
                    if not restantes:
                        continue
                    if art_perd["eh_destaque"] and destaques_antes <= 1:
                        continue

                    len_dono = len(art_dono.get("texto") or "")
                    len_perd = len(art_perd.get("texto") or "")
                    enriquecido = False
                    if enriquecer_ativo and (
                        (len_perd >= 350 and len_perd > len_dono * fator_tam)
                        or (art_perd.get("eh_destaque") and not art_dono.get("eh_destaque"))
                    ):
                        enriquecido = _enriquecer_html_dono_arbitragem(em_dono, art_dono, art_perd)
                        if enriquecido:
                            resumo["enriquecidos"] += 1

                    blos_rem.add(art_perd["bloco"])
                    resumo["conflitos"] += 1
                    resumo["removidos"].append({
                        "titulo": art_perd["titulo"],
                        "dono": dono,
                        "perdedor": perdedor,
                        "enriquecido": enriquecido,
                    })
                    if enriquecido:
                        logger.info(
                            f"arbitragem_ptbr: '{escape(art_perd['titulo'][:65])}' enriquecido em "
                            f"'{escape(dono)}' (dono: '{escape(art_dono['titulo'][:55])}', removido de '{escape(perdedor)}')"
                        )
                    else:
                        logger.info(
                            f"arbitragem_ptbr: '{escape(art_perd['titulo'][:65])}' descartado de "
                            f"'{escape(perdedor)}' (coberto em '{escape(dono)}' por '{escape(art_dono['titulo'][:55])}')"
                        )

            for em in (*rss_a, *rss_b):
                blos = rem_por_email.get(id(em))
                if blos:
                    em["conteudo_html"] = _reconstruir_html_rss_sem_blocos(em.get("conteudo_html") or "", blos)
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Arbitragem cruzada PT-BR ignorada (fail-open): {escape(str(exc))}[/yellow]")
    return resumo


def _formatar_codigos_qa_log(alertas):
    """Formata lista de códigos QA para log garantindo que o motivo nunca fique vazio."""
    try:
        cods = sorted(
            {
                str(a.get("codigo") or "").strip()
                for a in (alertas or [])
                if isinstance(a, dict) and str(a.get("codigo") or "").strip()
            }
        )
        return ", ".join(cods) if cods else "limpeza_estrutural"
    except Exception:
        return "limpeza_estrutural"


def _auditar_e_contar_qa(
    texto,
    *,
    nome="",
    idioma="pt",
    alertas_grounding=None,
    programa="",
    alertas_extra=None,
):
    """Executa auditoria QA única e retorna `(qa_res, qtd_erros, qtd_avisos)` como fonte única da contagem."""
    qa_res = auditar_markdown_qa(
        texto,
        nome=nome,
        idioma=idioma,
        alertas_grounding=alertas_grounding,
        programa=programa,
    )
    if not isinstance(qa_res, dict):
        qa_res = {"alertas": []}
    lista_alertas = list(qa_res.get("alertas") or [])
    if alertas_extra:
        lista_alertas.extend(alertas_extra)
    qa_res["alertas"] = lista_alertas
    qtd_erros = sum(1 for a in lista_alertas if a.get("nivel") == "erro")
    qtd_avisos = sum(1 for a in lista_alertas if a.get("nivel") == "aviso")
    return qa_res, qtd_erros, qtd_avisos


# --- Cache de partes (checkpointing) -----------------------------------------

def _limpar_cache_partes_antigo(pasta_cache, horas=_CACHE_EXPIRACAO_HORAS):
    """Remove checkpoints de partes com mais de `horas` horas."""
    pasta = Path(pasta_cache)
    if not pasta.exists():
        return 0
    limite = time.time() - (horas * 3600)
    removidos = 0
    for arq in pasta.glob("*.json"):
        try:
            if arq.stat().st_mtime < limite:
                arq.unlink(missing_ok=True)
                removidos += 1
        except Exception:
            continue
    return removidos


def _chave_cache_partes(conteudo, prompt):
    h = hashlib.sha256()
    h.update((conteudo or "").encode("utf-8", errors="ignore"))
    h.update(b"\x00")
    h.update((prompt or "").encode("utf-8", errors="ignore"))
    return h.hexdigest()[:20]


def _carregar_cache_partes(pasta_cache, chave, total_partes):
    arq = Path(pasta_cache) / f"{chave}.json"
    if not arq.exists():
        return {}
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
        if isinstance(dados, dict) and dados.get("total_partes") == total_partes:
            partes = dados.get("partes")
            if isinstance(partes, dict):
                return partes
    except Exception:
        pass
    return {}


def _salvar_cache_partes(pasta_cache, chave, total_partes, partes_ok):
    pasta = Path(pasta_cache)
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        arq = pasta / f"{chave}.json"
        tmp = pasta / f"{chave}.tmp"
        payload = {"total_partes": total_partes, "atualizado_em": int(time.time()), "partes": partes_ok}
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(arq)
    except Exception:
        pass


def _remover_cache_partes(pasta_cache, chave):
    try:
        (Path(pasta_cache) / f"{chave}.json").unlink(missing_ok=True)
    except Exception:
        pass


# --- Pipeline ----------------------------------------------------------------

class Pipeline:
    def __init__(self, opcoes, extrator, drive_service, gmail_service, ui=None):
        self.opcoes = opcoes
        self.extrator = extrator
        self.drive = drive_service
        self.gmail = gmail_service
        self.ui = ui or UITerminal(sem_ui=getattr(opcoes, "sem_ui", False))
        self.prompt_base = carregar_prompt("espelho_magico")
        try:
            self.prompt_base_en = carregar_prompt("espelho_magico_en")
        except Exception:
            self.prompt_base_en = self.prompt_base
        self.prompt_unificacao = carregar_prompt("unificacao")
        try:
            self.prompt_unificacao_en = carregar_prompt("unificacao_en")
        except Exception:
            self.prompt_unificacao_en = self.prompt_unificacao
        self.pasta_saida = config.DRY_RUN_DIR if opcoes.dry_run else config.RESULTADOS_DIR
        self.pasta_historico = config.RESULTADOS_DIR
        self.pasta_prompts_temp = (config.TEMP_PROMPTS_DIR / "_dry_run") if opcoes.dry_run else config.TEMP_PROMPTS_DIR
        self._lock_cargos_rodada = threading.Lock()
        self._cargos_ex_rodada = []
        self.pasta_cache_partes = config.CACHE_PARTES_DIR
        self.caminho_metricas = config.METRICAS_PATH
        self.caminho_controle_noticias = config.CONTROLE_NOTICIAS_PATH
        self.caminho_controle_fontes = config.CONTROLE_FONTES_PATH
        self.caminho_controle_edicoes = config.CONTROLE_EDICOES_PATH
        self.caminho_historico_pautas = config.HISTORICO_PAUTAS_PATH
        self.caminho_template_prompt = config.PROMPT_TEMPLATE_BASE_PATH
        self.caminho_programas_prompt = config.PROMPT_PROGRAMAS_PATH
        self.caminho_dinamicas_prompt = config.PROMPT_DINAMICAS_PATH
        self.caminho_historico_dinamicas = config.HISTORICO_DINAMICAS_PATH
        self.salvar_prompt = config.SALVAR_PROMPT_RENDERIZADO
        self.sufixo_prompt = config.PROMPT_SAIDA_SUFIXO
        self.gerar_spotify = bool(
            getattr(config, "SPOTIFY_COPY_ATIVO", True) and not getattr(opcoes, "sem_spotify", False)
        )
        self.sufixo_spotify = getattr(config, "SPOTIFY_SAIDA_SUFIXO", ".spotify.txt")
        self.caminho_memoria_editorial = config.MEMORIA_EDITORIAL_PATH
        self.usar_memoria_editorial = bool(
            config.MEMORIA_EDITORIAL_ATIVO and not getattr(opcoes, "sem_memoria", False)
        )
        self.pares_fontes = config.PARES_FONTES
        self.grade_programas = config.GRADE_PROGRAMAS
        self.em_standby = []
        self.ignorados_grade = []
        self.emails_outro_turno = []
        self._hoje_ref = None
        self._agora_ref = None
        self._lock_pendentes = threading.Lock()
        self._nao_iniciados = 0
        self._progress = None
        self._progresso_ui = None
        self._tarefas = {}
        self._tls_extracao = threading.local()

    # -- painel de progresso por programa --
    def _etapa(self, cfg, texto, passo=None, etapa=None, nivel="info"):
        """Atualiza a linha do programa no painel de progresso (ex.: 'Extração LLM · 3.5-flash')."""
        if cfg is None:
            return
        if self._progresso_ui is not None:
            etapa_lbl = etapa or texto
            detalhe_lbl = texto if etapa else ""
            self._progresso_ui.atualizar_etapa(
                cfg.nome_final,
                etapa_lbl,
                detalhe=detalhe_lbl,
                passo=passo,
                nivel=nivel,
            )
            return
        if not self._progress:
            return
        tarefa = self._tarefas.get(cfg.nome_final)
        if tarefa is None:
            return
        dados = {"description": f"[bold]{escape(Path(cfg.nome_final).stem)}[/bold] [dim]·[/dim] {texto}"}
        if passo is not None:
            dados["completed"] = passo
        self._progress.update(tarefa, **dados)
        if passo is not None and passo >= ETAPAS_GRUPO:
            self._progress.stop_task(tarefa)

    def _concluir_etapa(self, cfg, resumo="", status="ok"):
        if cfg is None:
            return
        if self._progresso_ui is not None:
            self._progresso_ui.concluir(cfg.nome_final, resumo=resumo, status=status)
            return
        self._etapa(cfg, resumo, ETAPAS_GRUPO)

    # -- etapa interativa (sequencial) --
    def _perguntar(self, mensagem):
        return input(mensagem) if self.opcoes.interativo else ""

    def _proximo_nome_edicao(self, titulo_base, prox_por_titulo, data_ref=None):
        dt_ef = data_ref or self._hoje_ref or datetime.date.today()
        regra_temp = config.obter_regra_temporada_programa(titulo_base, data_ref=dt_ef)
        temp_alvo = int(regra_temp["temporada_alvo"])
        virou = bool(regra_temp["virou"])

        if titulo_base in prox_por_titulo:
            numero = str(prox_por_titulo[titulo_base])
            prox_por_titulo[titulo_base] += 1
            log_detalhe.info(f"[bold green]▶ Número da edição automatizado (sequencial): {numero}[/bold green]")
            return config.formatar_nome_arquivo_edicao(
                titulo_base,
                numero,
                temporada=temp_alvo,
                incluir_tag_temporada=virou,
            )
        maior = maior_edicao_existente(
            self.pasta_historico,
            titulo_base,
            caminho_controle=self.caminho_controle_edicoes,
            temporada_alvo=temp_alvo,
        )
        if maior > 0:
            numero = str(maior + 1)
            prox_por_titulo[titulo_base] = maior + 2
            log_detalhe.info(f"[bold green]▶ Número da edição automatizado: {numero} (última encontrada: {maior})[/bold green]")
        elif virou:
            # Por quê: na virada de temporada (>= 2027-01-01), a primeira edição do ano novo inicia
            # automaticamente em #1 sob a tag interna (T3/S2) sem pedir confirmação manual.
            numero = "1"
            prox_por_titulo[titulo_base] = 2
            log_detalhe.info(
                f"[bold green]▶ Virada de temporada ({regra_temp['tag_arquivo']}): "
                f"iniciando '{escape(titulo_base)}' na edição #1[/bold green]"
            )
        else:
            numero = self._perguntar(f"▶ Qual o número da edição para '{titulo_base}'? ").strip()
            if not numero:
                numero = time.strftime("%Y%m%d")
                logger.info(f"[yellow]▶ Sem número informado. Usando a data: {numero}[/yellow]")
            elif numero.isdigit():
                prox_por_titulo[titulo_base] = int(numero) + 1
        return config.formatar_nome_arquivo_edicao(
            titulo_base,
            numero,
            temporada=temp_alvo,
            incluir_tag_temporada=virou,
        )

    def _corresponde_filtro(self, chaves, titulo_base):
        if not self.opcoes.grupos:
            return True
        termos = [titulo_base.lower()] + [c.lower() for c in chaves]
        for alias, dest in _ALIASES_PREFIXO.items():
            if dest in termos:
                termos.append(alias)
        return any(f.lower() in termo for f in self.opcoes.grupos for termo in termos)

    def _decidir_unificar(self, titulo_base, emails_grupo, forcar_auto=False):
        if len(emails_grupo) < 2:
            return False
        if self.opcoes.unificar == "nao":
            return False
        unificar_cfg = bool(getattr(config, "UNIFICAR_AUTOMATICO", True))
        # Por padrão unifica múltiplos e-mails automaticamente quando `unificar_automatico` estiver ativo, evitando travar o lote em `(S/N)`.
        if forcar_auto or self.opcoes.unificar == "sim" or (self.opcoes.unificar in ("auto", "") and unificar_cfg):
            if not forcar_auto and self.opcoes.unificar in ("auto", ""):
                logger.info(
                    f"[dim]🔗 Unificação automática ativada para '{escape(titulo_base)}' ({len(emails_grupo)} e-mails).[/dim]"
                )
            return True
        if self.opcoes.unificar in ("perguntar", "auto", "") and self.opcoes.interativo:
            resposta = self._perguntar(
                f"▶ {len(emails_grupo)} e-mails para '{titulo_base}'. Unificar de forma inteligente "
                f"em um único texto (mesclando assuntos e evitando repetições)? (S/N): "
            )
            return resposta.strip().lower() == "s"
        return False

    def _resolver_turno_efetivo(self):
        """Retorna o turno ativo ('manha'|'tarde'|'todos') ou None quando a grade não se aplica."""
        if getattr(self.opcoes, "ignorar_grade", False) or self.opcoes.grupos or self.opcoes.urls:
            return None
        turno_opt = (getattr(self.opcoes, "turno", "") or "").strip().lower()
        if turno_opt:
            return turno_opt
        if not getattr(self.opcoes, "respeitar_grade", False):
            return None
        return config.detectar_turno_atual(self._agora_ref)

    def _registrar_ignorado_grade(self, titulo_base, motivo, emails_grupo=None, turno_efetivo=None):
        self.ignorados_grade.append((titulo_base, motivo))
        logger.info(f"[dim]⏭ {escape(titulo_base)} ignorado ({escape(motivo)})[/dim]")
        if emails_grupo and "turno '" in str(motivo or ""):
            emails_gmail = [
                e for e in emails_grupo
                if (e.get("origem") or "gmail") == "gmail" and not e.get("url")
            ]
            if emails_gmail:
                turno_prog = ""
                try:
                    hoje_ref = self._hoje_ref or (self._agora_ref.date() if self._agora_ref else datetime.date.today())
                    regra = config.obter_regra_grade(titulo_base, grade=self.grade_programas) or {}
                    # Resolve o turno efetivo da data (considerando turno_por_dia) para que o aviso nao exiba turno estatico errado.
                    turno_prog = config.resolver_turno_programa(regra, data_ref=hoje_ref)
                except Exception:
                    turno_prog = ""
                if not turno_prog:
                    m_t = re.search(r"turno\s+'([^']+)'", str(motivo))
                    turno_prog = m_t.group(1).strip() if m_t else ""
                self.emails_outro_turno.append({
                    "programa": titulo_base,
                    "turno_programa": turno_prog or "outro turno",
                    "turno_atual": str(turno_efetivo or ""),
                    "qtd_emails": len(emails_gmail),
                })

    def _deve_ignorar_por_grade_ou_duplicata(self, titulo_base, chaves_fontes, turno_efetivo):
        """Retorna motivo para ignorar o programa por grade/turno ou duplicata no dia; '' se liberado."""
        hoje = self._hoje_ref or (self._agora_ref.date() if self._agora_ref else datetime.date.today())
        filtragem_explicita = bool(self.opcoes.grupos or self.opcoes.urls)
        ignorar_grade = bool(getattr(self.opcoes, "ignorar_grade", False))
        isenta_turno = config.fonte_isenta_de_turno(chaves_fontes)
        if turno_efetivo is not None and not isenta_turno and not filtragem_explicita and not ignorar_grade:
            elegivel, motivo_grade = config.programa_elegivel_na_grade(
                titulo_base,
                data=hoje,
                turno=turno_efetivo,
                grade=self.grade_programas,
            )
            if not elegivel:
                return motivo_grade

        grade_ativa = (
            getattr(self.opcoes, "respeitar_grade", False)
            or bool(getattr(self.opcoes, "turno", ""))
            or ignorar_grade
        )
        if grade_ativa and not filtragem_explicita and not getattr(self.opcoes, "forcar", False):
            ja_gerado, motivo_dup = programa_ja_gerado_hoje(
                titulo_base,
                chaves_fontes=chaves_fontes,
                hoje=hoje,
                pasta_saida=self.pasta_saida,
                pasta_historico=self.pasta_historico,
                caminho_controle_edicoes=self.caminho_controle_edicoes,
                caminho_controle_fontes=self.caminho_controle_fontes,
            )
            if ja_gerado:
                return f"{motivo_dup} · use --forcar para refazer"
        return ""

    def _preparar_grupos_pareados(self, grupos, prox_por_titulo, turno_efetivo=None):
        """Agrupa fontes pareadas (ex.: tns money+moneydrops, techdrops+tns business), aplicando stand by e dedup."""
        hoje = self._hoje_ref or (self._agora_ref.date() if self._agora_ref else datetime.date.today())
        configs_par = []
        chaves_consumidas = set()

        for par in (self.pares_fontes or []):
            titulo_base = par.get("titulo") or ""
            fontes_par = [f.lower() for f in (par.get("fontes") or [])]
            if not titulo_base or not fontes_par:
                continue
            chaves_consumidas.update(fontes_par)

            itens = []
            for f in fontes_par:
                for e in grupos.get(f, []):
                    e.setdefault("fonte_chave", f)
                    dt_item = _extrair_data_item(e) or hoje
                    itens.append((f, e, dt_item))
            if not itens or not self._corresponde_filtro(fontes_par, titulo_base):
                continue
            motivo_ig = self._deve_ignorar_por_grade_ou_duplicata(titulo_base, fontes_par, turno_efetivo)
            if motivo_ig:
                self._registrar_ignorado_grade(
                    titulo_base,
                    motivo_ig,
                    emails_grupo=[e for _, e, _ in itens],
                    turno_efetivo=turno_efetivo,
                )
                continue

            ordem_fonte = {f: idx for idx, f in enumerate(fontes_par)}
            itens.sort(key=lambda trio: (trio[2], ordem_fonte.get(trio[0], 99), _chave_cronologica_email(trio[1])))
            regras = par.get("regras_pareamento") or []
            expira_dias = int(par.get("expirar_standby_dias", 1))
            cfg_evitar = par.get("evitar_repeticao_com_ultima_edicao") or {}

            def buscar_regra(fonte, dt):
                return next(
                    (r for r in regras if (r.get("fonte") or "").lower() == fonte and dt.weekday() in (r.get("dias") or [])),
                    None,
                )

            usados = set()
            for i, (f1, e1, d1) in enumerate(itens):
                if i in usados:
                    continue
                regra = buscar_regra(f1, d1)
                if not regra:
                    continue
                alvo_f = (regra.get("aguarda") or "").lower()
                alvo_d = d1 + datetime.timedelta(days=int(regra.get("delta_dias", 0)))
                indices_par = [i]
                achou_parceiro = False
                for j, (f2, _, d2) in enumerate(itens):
                    if j == i or j in usados:
                        continue
                    if f2 == alvo_f and d2 == alvo_d:
                        indices_par.append(j)
                        achou_parceiro = True
                    elif f2 == f1 and d2 == d1:
                        indices_par.append(j)
                if achou_parceiro:
                    for idx_u in indices_par:
                        usados.add(idx_u)
                    lote = [itens[idx_u] for idx_u in indices_par]
                    lote.sort(key=lambda trio: (trio[2], ordem_fonte.get(trio[0], 99), _chave_cronologica_email(trio[1])))
                    emails_lote = [trio[1] for trio in lote]
                    chaves_lote = list(dict.fromkeys(trio[0] for trio in lote))
                    log_detalhe.info(
                        f"\n[bold magenta]🔗 Par completo para {escape(titulo_base)}: "
                        f"{' + '.join(chaves_lote)} ({len(emails_lote)} item(ns))[/bold magenta]"
                    )
                    nome_final = self._proximo_nome_edicao(titulo_base, prox_por_titulo)
                    unificar = self._decidir_unificar(titulo_base, emails_lote, forcar_auto=True)
                    configs_par.append(
                        ConfigGrupo(
                            chaves_lote[0],
                            emails_lote,
                            titulo_base,
                            nome_final,
                            unificar=unificar,
                            chaves_fontes=chaves_lote,
                        )
                    )

            for i, (f1, e1, d1) in enumerate(itens):
                if i in usados:
                    continue
                usados.add(i)
                emails_solo = [e1]
                for j, (f2, e2, d2) in enumerate(itens):
                    if j not in usados and f2 == f1 and d2 == d1:
                        usados.add(j)
                        emails_solo.append(e2)

                regra = buscar_regra(f1, d1)
                if regra:
                    alvo_f = (regra.get("aguarda") or "").lower()
                    alvo_d = d1 + datetime.timedelta(days=int(regra.get("delta_dias", 0)))
                    expirado = (hoje - alvo_d).days >= expira_dias
                    if not (self.opcoes.forcar_pares or expirado):
                        expira_em = alvo_d + datetime.timedelta(days=expira_dias)
                        self.em_standby.append(
                            ItemStandBy(
                                titulo_base=titulo_base,
                                fonte_recebida=f1,
                                data_recebida=d1,
                                aguardando=alvo_f,
                                data_esperada=alvo_d,
                                expira_em=expira_em,
                            )
                        )
                        log_detalhe.info(
                            f"[yellow]⏸ {escape(titulo_base)} em stand by: chegou '{escape(f1)}' ({d1:%d/%m}), "
                            f"aguardando '{escape(alvo_f)}' ({alvo_d:%d/%m}). E-mail mantido não lido.[/yellow]"
                        )
                        continue
                    motivo = "--forcar-pares" if self.opcoes.forcar_pares else f"stand by expirado ({alvo_f} de {alvo_d:%d/%m} não saiu)"
                    logger.info(
                        f"[yellow]⏰ Liberando {escape(titulo_base)} ({escape(f1)} {d1:%d/%m}) sem par: {escape(motivo)}[/yellow]"
                    )
                else:
                    log_detalhe.info(
                        f"\n[bold magenta]Encontrados {len(emails_solo)} item(ns) avulso(s) para: "
                        f"{escape(titulo_base)} ({escape(f1)})[/bold magenta]"
                    )

                contexto_ant = ""
                if (
                    cfg_evitar
                    and (cfg_evitar.get("fonte") or "").lower() == f1
                    and d1.weekday() in (cfg_evitar.get("dias") or [])
                ):
                    contexto_ant = montar_contexto_edicao_anterior(
                        self.pasta_historico,
                        titulo_base,
                        d1,
                        janela_dias=int(cfg_evitar.get("janela_dias", 2)),
                        caminho_historico=self.caminho_historico_pautas,
                    )
                    if contexto_ant:
                        log_detalhe.info(
                            f"[cyan]🧹 Filtro anti-repetição ativo para {escape(titulo_base)} ({escape(f1)} sexta): "
                            f"evitando pautas já cobertas na edição anterior[/cyan]"
                        )

                nome_final = self._proximo_nome_edicao(titulo_base, prox_por_titulo)
                unificar = self._decidir_unificar(titulo_base, emails_solo, forcar_auto=False)
                configs_par.append(
                    ConfigGrupo(
                        f1,
                        emails_solo,
                        titulo_base,
                        nome_final,
                        unificar=unificar,
                        chaves_fontes=[f1],
                        contexto_edicao_anterior=contexto_ant,
                    )
                )

        return configs_par, chaves_consumidas

    def _aguardar_edicao_night_sozinha(self, chave, titulo_base, emails_grupo):
        """Quando 'the news' traz apenas a edição noturna (NIGHT), pergunta ou mantém em stand by."""
        if (chave or "").lower() != "the news" or not emails_grupo:
            return False
        if not all(_eh_edicao_night(e) for e in emails_grupo):
            return False
        if self.opcoes.urls or self.opcoes.forcar_pares:
            return False

        hoje = self._hoje_ref or datetime.date.today()
        datas_validas = [d for d in (_extrair_data_item(e) for e in emails_grupo) if d is not None]
        dt_night = max(datas_validas) if datas_validas else hoje
        data_esperada = dt_night + datetime.timedelta(days=1)
        expira_em = data_esperada + datetime.timedelta(days=1)
        expirado = (hoje - data_esperada).days >= 1

        if self.opcoes.interativo:
            resposta = self._perguntar(
                f"\n▶ {titulo_base}: encontrada apenas a edição noturna ({dt_night:%d/%m}), "
                f"que normalmente faz par com a edição da manhã de {data_esperada:%d/%m}. "
                f"Extrair sozinha agora [S] ou aguardar o dia seguinte [N]? (s/N): "
            )
            if resposta.strip().lower() == "s":
                return False
        elif expirado:
            logger.info(
                f"[yellow]⏰ Liberando {escape(titulo_base)} (edição noturna {dt_night:%d/%m}) sem par: "
                f"stand by expirado (edição da manhã de {data_esperada:%d/%m} não saiu)[/yellow]"
            )
            return False

        self.em_standby.append(
            ItemStandBy(
                titulo_base=titulo_base,
                fonte_recebida="the news night",
                data_recebida=dt_night,
                aguardando="the news manhã",
                data_esperada=data_esperada,
                expira_em=expira_em,
            )
        )
        tem_gmail = any(e.get("id") for e in emails_grupo)
        detalhe_guarda = "E-mail mantido não lido." if tem_gmail else "Edição não marcada como extraída."
        log_detalhe.info(
            f"[yellow]⏸ {escape(titulo_base)} em stand by: chegou apenas a edição noturna ({dt_night:%d/%m}), "
            f"aguardando a edição da manhã ({data_esperada:%d/%m}). {detalhe_guarda}[/yellow]"
        )
        return True

    def preparar_grupos(self, emails):
        self.em_standby = []
        self.ignorados_grade = []
        self.emails_outro_turno = []
        turno_efetivo = self._resolver_turno_efetivo()
        grupos = agrupar_emails(emails, config.MAPEAMENTO_PREFIXOS)
        prox_por_titulo = {}
        configs, chaves_pareadas = self._preparar_grupos_pareados(grupos, prox_por_titulo, turno_efetivo=turno_efetivo)

        for chave, emails_grupo in grupos.items():
            if chave.lower() in chaves_pareadas:
                continue
            for e in emails_grupo:
                e.setdefault("fonte_chave", chave)
            if chave in config.MAPEAMENTO_PREFIXOS:
                titulo_base = config.MAPEAMENTO_PREFIXOS[chave]
            else:
                titulo_base, nome_final = nome_fallback(chave)

            if not self._corresponde_filtro([chave], titulo_base):
                continue

            motivo_ig = self._deve_ignorar_por_grade_ou_duplicata(titulo_base, [chave], turno_efetivo)
            if motivo_ig:
                self._registrar_ignorado_grade(
                    titulo_base,
                    motivo_ig,
                    emails_grupo=emails_grupo,
                    turno_efetivo=turno_efetivo,
                )
                continue

            if self._aguardar_edicao_night_sozinha(chave, titulo_base, emails_grupo):
                continue

            hoje_gate = self._hoje_ref or (self._agora_ref.date() if self._agora_ref else datetime.date.today())
            obrigatorias_dia, complementares_dia = config.obter_fontes_obrigatorias_programa(
                titulo_base, data_ref=hoje_gate, grade=self.grade_programas
            )
            bypass_obrig = bool(
                self.opcoes.forcar_pares
                or getattr(self.opcoes, "forcar", False)
                or self.opcoes.so_rss
                or self.opcoes.grupos
                or self.opcoes.urls
            )
            if obrigatorias_dia and not bypass_obrig:
                disponiveis_ob = {
                    (e.get("fonte_chave") or chave or "").strip().lower()
                    for e in emails_grupo
                    if (e.get("origem") or "gmail").strip().lower() not in complementares_dia
                }
                faltantes_ob = [ob for ob in obrigatorias_dia if ob not in disponiveis_ob]
                if faltantes_ob:
                    aguardando_txt = ", ".join(faltantes_ob)
                    self.em_standby.append(
                        ItemStandBy(
                            titulo_base=titulo_base,
                            fonte_recebida="rss/complementar",
                            data_recebida=hoje_gate,
                            aguardando=aguardando_txt,
                            data_esperada=hoje_gate,
                            expira_em=hoje_gate + datetime.timedelta(days=1),
                        )
                    )
                    log_detalhe.info(
                        f"[yellow]⏸ {escape(titulo_base)} em stand by: aguardando fonte obrigatória "
                        f"'{escape(aguardando_txt)}' (Gmail ou site) — fonte complementar não dispara sozinha.[/yellow]"
                    )
                    continue

            if chave == "peak" and any(eh_peak_weekend_reader(e) for e in emails_grupo):
                wr_opt = (getattr(self.opcoes, "weekend_reader", "auto") or "auto").strip().lower()
                permitir_wr = (
                    True if wr_opt == "sim"
                    else (False if wr_opt == "nao" else bool(getattr(config, "PROCESSAR_PEAK_WEEKEND_READER", True)))
                )
                if not permitir_wr:
                    emails_grupo = [e for e in emails_grupo if not eh_peak_weekend_reader(e)]
                    if not emails_grupo:
                        self._registrar_ignorado_grade(
                            titulo_base,
                            "edição Weekend Reader desativada (PROCESSAR_PEAK_WEEKEND_READER=false / --weekend-reader nao)",
                        )
                        continue
                else:
                    log_detalhe.info("[cyan]📰 The Peak Weekend Reader liberado para The Out of Order Dispatch[/cyan]")

            if chave in config.MAPEAMENTO_PREFIXOS:
                log_detalhe.info(f"\n[bold magenta]Encontrados {len(emails_grupo)} e-mail(s) para: {escape(titulo_base)}[/bold magenta]")
                nome_final = self._proximo_nome_edicao(titulo_base, prox_por_titulo)

            emails_grupo, _n_errata = _filtrar_emails_errata_atrasados(
                emails_grupo,
                titulo_base=titulo_base,
                caminho_controle_edicoes=self.caminho_controle_edicoes,
            )
            emails_grupo.sort(key=_chave_cronologica_email)
            origem_montagem = ""
            forcar_unif_grupo = False
            if chave.lower() == config.PREFIXO_FUTEBOL.lower():
                tem_email_tns = any(e.get("origem") != "rss" for e in emails_grupo)
                tem_rss = any(e.get("origem") == "rss" for e in emails_grupo)
                if tem_email_tns and tem_rss:
                    origem_montagem = "email + RSS/ESPN"
                    forcar_unif_grupo = True
                elif tem_rss:
                    origem_montagem = "somente RSS/ESPN (sem email tns sports)"
                else:
                    origem_montagem = "email + ESPN"
                logger.info(f"[cyan]⚽ [Gol Contra] Origem da montagem: {escape(origem_montagem)}[/cyan]")

            unificar = self._decidir_unificar(titulo_base, emails_grupo, forcar_auto=forcar_unif_grupo)
            ctx_rss = ""
            if any(e.get("origem") == "rss" for e in emails_grupo):
                hoje_rss = self._hoje_ref or (self._agora_ref.date() if self._agora_ref else datetime.date.today())
                ctx_rss = montar_contexto_edicao_anterior(
                    self.pasta_historico,
                    titulo_base,
                    hoje_rss,
                    janela_dias=7,
                    caminho_historico=self.caminho_historico_pautas,
                )
            configs.append(
                ConfigGrupo(
                    chave,
                    emails_grupo,
                    titulo_base,
                    nome_final,
                    unificar,
                    chaves_fontes=[chave],
                    contexto_edicao_anterior=ctx_rss,
                    origem_montagem=origem_montagem,
                )
            )
        if self.emails_outro_turno:
            msg_outro = formatar_aviso_emails_outro_turno(self.emails_outro_turno, label=config.GMAIL_LABEL)
            if msg_outro:
                logger.warning(f"[yellow]{escape(msg_outro)}[/yellow]")
        return configs

    # -- extração --
    def _montar_prompt(
        self,
        chave,
        unificar=False,
        chaves_fontes=None,
        contexto_edicao_anterior="",
        idioma="pt",
        cfg_triagem=None,
    ):
        partes = [self.prompt_base_en if idioma == "en" else self.prompt_base]
        chaves_todas = list(dict.fromkeys((c or "").lower() for c in (chaves_fontes or [chave]) if c))
        dicas = []
        for c in chaves_todas:
            dica = config.DICAS_POR_PREFIXO.get(c)
            if dica:
                prefixo_dica = f"[{c}] " if len(chaves_todas) > 1 else ""
                dicas.append(f"{prefixo_dica}{dica}")
        if dicas:
            bloco_dicas = "\n\n".join(dicas)
            if idioma == "en":
                partes.append(f"<source_specific_guidelines>\n{bloco_dicas}\n</source_specific_guidelines>")
            else:
                partes.append(f"<diretrizes_especificas_desta_fonte>\n{bloco_dicas}\n</diretrizes_especificas_desta_fonte>")
        if unificar:
            partes.append(self.prompt_unificacao_en if idioma == "en" else self.prompt_unificacao)
        if isinstance(cfg_triagem, dict) and idioma != "en":
            partes.append(
                "<triagem_editorial>\n"
                f"ALOCAÇÃO EM DOIS NÍVEIS (PARÂMETROS DO PROGRAMA):\n"
                f"- Nível 1 — Destaques (`##`): no máximo {cfg_triagem.get('max_destaques', 5)} seções principais, "
                f"desenvolvidas em {cfg_triagem.get('paragrafos_destaque', '2-3')} parágrafos cada.\n"
                f"- Nível 2 — `## Giro Rápido`: no máximo {cfg_triagem.get('max_giro_items', 10)} bullets `- ` "
                f"de 1 frase objetiva, sem repetir assunto/entidade já coberto nos Destaques.\n"
                "</triagem_editorial>"
            )
        if contexto_edicao_anterior:
            if idioma == "en":
                partes.append(
                    "<avoid_prior_edition_repetition>\n"
                    "ATTENTION — AVOID REPEATING STORIES FROM THE MOST RECENT PRIOR EDITION OF THIS SHOW:\n"
                    f"{contexto_edicao_anterior}\n\n"
                    "STRICT RULES (Output MUST be 100% English):\n"
                    "1. If a story in today's source covers the EXACT SAME event already covered in that prior edition "
                    "with no meaningful update, DISCARD that repeated story completely.\n"
                    "2. If there is a genuinely new development on yesterday's topic, extract ONLY the new update.\n"
                    "3. Extract all other unpublished stories in full.\n"
                    "4. If the entire edition contains only repeated topics, reply ONLY `[SEM_CONTEUDO_EDITORIAL]`.\n"
                    "</avoid_prior_edition_repetition>"
                )
            else:
                partes.append(
                    "<evitar_repeticao_edicao_anterior>\n"
                    "ATENÇÃO — EVITAR REPETIÇÃO COM A EDIÇÃO RECENTE ANTERIOR DESTE PROGRAMA:\n"
                    f"{contexto_edicao_anterior}\n\n"
                    "REGRAS ESTRITAS:\n"
                    "1. Se alguma matéria da fonte de hoje tratar do MESMO fato/acontecimento já coberto nessa edição anterior "
                    "sem novidade relevante, DESCARTE essa matéria repetida por completo (não reescreva nem resuma).\n"
                    "2. Se houver um desdobramento genuinamente novo sobre tema de ontem, extraia APENAS a novidade em si.\n"
                    "3. Extraia na íntegra TODAS as demais notícias inéditas e o quadro inicial ('Hoje eu aprendi', se houver).\n"
                    "4. Se a edição inteira só tiver assuntos repetidos, responda APENAS com `[SEM_CONTEUDO_EDITORIAL]`.\n"
                    "</evitar_repeticao_edicao_anterior>"
                )
        return "\n\n".join(partes)

    @staticmethod
    def _preparar(email_item, idioma="pt", envolver_documento=True):
        """Conteúdo a enviar para a IA: metadados de data/assunto + HTML pré-limpo em Markdown."""
        bruto = email_item["conteudo_html"]
        if email_item.get("eh_html", True):
            conteudo = preparar_conteudo(bruto, config.HTML_PRECLEAN)
        else:
            conteudo = limpar_linhas(bruto)
        if conteudo is not bruto and len(bruto):
            reducao = 100 - (len(conteudo) * 100 // len(bruto))
            log_detalhe.info(f"[dim]✂ Pré-limpeza: {len(bruto):,} → {len(conteudo):,} caracteres (-{reducao}%)[/dim]")

        data_fmt = formatar_data_email(email_item.get("data", ""), idioma=idioma)
        assunto = email_item.get("assunto", "")
        meta = []
        if idioma == "en":
            if data_fmt:
                meta.append(f"Email Date: {data_fmt}")
            if assunto:
                meta.append(f"Subject: {assunto}")
            meta.append("Output Language: 100% English")
        else:
            if data_fmt:
                meta.append(f"Data do e-mail: {data_fmt}")
            if assunto:
                meta.append(f"Assunto: {assunto}")

        corpo_final = f"<documento_entrada>\n{conteudo}\n</documento_entrada>" if envolver_documento else conteudo
        if meta:
            bloco_meta = f"<metadados>\n[METADADOS DO E-MAIL — {' | '.join(meta)}]\n</metadados>"
            return f"{bloco_meta}\n\n{corpo_final}"
        return corpo_final

    def _extrair_tier_principal(self, conteudo, prompt, timeout_override=None, permitir_auto_divisao=True):
        """Chama o extrator restringindo aos modelos principais quando suportado."""
        kwargs = {"apenas_tier_principal": True}
        if timeout_override is not None:
            kwargs["timeout_override"] = timeout_override
        if not permitir_auto_divisao:
            kwargs["permitir_auto_divisao"] = False
        try:
            return self.extrator.extrair(conteudo, prompt, **kwargs)
        except TypeError:
            try:
                return self.extrator.extrair(conteudo, prompt, apenas_tier_principal=True)
            except TypeError:
                return self.extrator.extrair(conteudo, prompt)

    def _extrair_auxiliar(
        self,
        conteudo,
        prompt,
        apenas_tier_principal=False,
        timeout_override=None,
        preferir_leve=False,
    ):
        """Chamada leve auxiliar (revisão estrutural / compactação) sem auto-split (preserva JSON/seção)."""
        timeout_aux = timeout_override if timeout_override is not None else config.GEMINI_TIMEOUT_AUX
        if apenas_tier_principal:
            return self._extrair_tier_principal(
                conteudo, prompt, timeout_override=timeout_aux, permitir_auto_divisao=False
            )
        try:
            return self.extrator.extrair(
                conteudo,
                prompt,
                timeout_override=timeout_aux,
                permitir_auto_divisao=False,
                preferir_leve=preferir_leve,
            )
        except TypeError:
            try:
                return self.extrator.extrair(conteudo, prompt, timeout_override=timeout_aux, permitir_auto_divisao=False)
            except TypeError:
                try:
                    return self.extrator.extrair(conteudo, prompt, timeout_override=timeout_aux)
                except TypeError:
                    return self.extrator.extrair(conteudo, prompt)

    def _revisar_parte_rebaixada(self, parte, prompt_base, rotulo, modelos_anteriores, cfg=None, idioma="pt"):
        """Reextrai uma parte que caiu em modelo leve (lite/gemma) tentando o tier principal."""
        modelos_str = ", ".join(dict.fromkeys(m for m in modelos_anteriores if modelo_eh_inferior(m)))
        log_detalhe.info(
            f"[cyan]🔄 Segunda passagem ({escape(rotulo)}): extraída por modelo leve ({escape(modelos_str)}) "
            f"→ revisando com modelo principal...[/cyan]"
        )
        self._tls_extracao.prefixo_etapa = "2ª pass."
        self._etapa(cfg, "2ª passagem (modelo principal)", passo=2, etapa="Extração LLM", nivel="aviso")
        lang_key = "en" if str(idioma or "pt").strip().lower().startswith("en") else "pt"
        prompt_rev = f"{prompt_base}\n\n{_INSTRUCAO_SEGUNDA_PASSAGEM_POR_IDIOMA[lang_key]}"
        if hasattr(self.extrator, "resetar_modelos_usados"):
            self.extrator.resetar_modelos_usados()
        try:
            texto_rev = self._extrair_tier_principal(parte, prompt_rev)
        except FalhaExtracao as e:
            log_detalhe.warning(
                f"[yellow]⚠ Segunda passagem ({escape(rotulo)}) não conseguiu modelo principal "
                f"({escape(str(e))}); mantendo extração inicial.[/yellow]"
            )
            return None, []
        if not texto_rev or not texto_rev.strip():
            return None, []
        modelos_rev = (
            self.extrator.obter_modelos_usados() if hasattr(self.extrator, "obter_modelos_usados") else []
        )
        log_detalhe.info(f"[green]✔ Segunda passagem ({escape(rotulo)}) concluída com modelo principal![/green]")
        return texto_rev.strip(), modelos_rev

    def _registrar_modelos_grupo(self, modelos):
        if not modelos:
            return
        acum = getattr(self._tls_extracao, "modelos_grupo", None)
        if acum is None:
            acum = []
            self._tls_extracao.modelos_grupo = acum
        acum.extend(modelos)

    def _extrair(self, conteudo, prompt, rotulo, cfg=None, idioma="pt"):
        partes = dividir_conteudo_com_metadados(conteudo, max_chars=config.MAX_CHARS_POR_CHAMADA)
        lang_key = "en" if str(idioma or "pt").strip().lower().startswith("en") else "pt"
        if len(partes) > 1:
            self._tls_extracao.foi_fatiado = True
            log_detalhe.info(
                f"[cyan]✂ Conteúdo extenso ({len(conteudo):,} caracteres): dividido em {len(partes)} partes "
                f"(~{len(conteudo) // len(partes):,} cada) para evitar timeout (504) e limite de tokens (413)[/cyan]"
            )
            chave_cache = _chave_cache_partes(conteudo, prompt) if self.pasta_cache_partes else ""
            cache_partes = (
                _carregar_cache_partes(self.pasta_cache_partes, chave_cache, len(partes))
                if chave_cache
                else {}
            )

            extraidas = []
            modelos_por_parte = []
            rebaixadas = []
            retomadas = 0
            for idx, parte in enumerate(partes, 1):
                rotulo_parte = f"{rotulo} [parte {idx}/{len(partes)}]"
                prompt_parte = f"{prompt}\n\n{_INSTRUCAO_PARTE_POR_IDIOMA[lang_key].format(i=idx, n=len(partes))}"

                item_cache = cache_partes.get(str(idx))
                if isinstance(item_cache, dict) and item_cache.get("texto"):
                    texto_parte = item_cache["texto"]
                    modelos_parte = list(item_cache.get("modelos") or [])
                    retomadas += 1
                    self._etapa(cfg, f"parte {idx}/{len(partes)} (cache)", passo=2, etapa="Extração LLM")
                    log_detalhe.info(f"[cyan]♻ Parte {idx}/{len(partes)} retomada do cache local[/cyan]")
                else:
                    self._tls_extracao.prefixo_etapa = f"parte {idx}/{len(partes)}"
                    self._etapa(cfg, f"parte {idx}/{len(partes)}", passo=2, etapa="Extração LLM")
                    log_detalhe.info(f"[cyan]🤖 Parte {idx}/{len(partes)} → IA[/cyan]")
                    texto_parte, modelos_parte = self._extrair_unico(parte, prompt_parte, rotulo_parte)
                    if not texto_parte:
                        return None
                    if chave_cache:
                        cache_partes[str(idx)] = {"texto": texto_parte, "modelos": modelos_parte}
                        _salvar_cache_partes(self.pasta_cache_partes, chave_cache, len(partes), cache_partes)
                    if idx < len(partes):
                        time.sleep(2)

                extraidas.append(texto_parte)
                modelos_por_parte.append(modelos_parte)
                if any(modelo_eh_inferior(m) for m in modelos_parte):
                    rebaixadas.append((idx - 1, parte, prompt_parte, rotulo_parte, modelos_parte))

            if retomadas:
                logger.info(
                    f"[cyan]♻ Retomadas {retomadas}/{len(partes)} parte(s) do cache local para {escape(rotulo)}[/cyan]"
                )

            if rebaixadas and config.DUPLA_PASSAGEM_REVISAO:
                self._tls_extracao.houve_downgrade = True
                for pos, parte, prompt_parte, rotulo_parte, modelos_parte in rebaixadas:
                    revisada, modelos_rev = self._revisar_parte_rebaixada(
                        parte, prompt_parte, rotulo_parte, modelos_parte, cfg, idioma=lang_key
                    )
                    if revisada:
                        extraidas[pos] = revisada
                        if modelos_rev:
                            modelos_por_parte[pos] = modelos_rev
                        self._tls_extracao.revisado_com_sucesso = True
            elif rebaixadas:
                self._tls_extracao.houve_downgrade = True

            for mp in modelos_por_parte:
                self._registrar_modelos_grupo(mp)

            if chave_cache:
                if getattr(self._tls_extracao, "adiar_limpeza_cache", False):
                    chaves = getattr(self._tls_extracao, "chaves_cache_grupo", None)
                    if chaves is not None:
                        chaves.append(chave_cache)
                else:
                    _remover_cache_partes(self.pasta_cache_partes, chave_cache)

            return unir_partes_extraidas(extraidas)

        self._tls_extracao.prefixo_etapa = "🤖 IA"
        texto, modelos_usados = self._extrair_unico(conteudo, prompt, rotulo)
        if not texto:
            return None
        if len(modelos_usados) > 1:
            self._tls_extracao.foi_fatiado = True
        if any(modelo_eh_inferior(m) for m in modelos_usados):
            self._tls_extracao.houve_downgrade = True
            if config.DUPLA_PASSAGEM_REVISAO:
                revisada, modelos_rev = self._revisar_parte_rebaixada(conteudo, prompt, rotulo, modelos_usados, cfg)
                if revisada:
                    texto = revisada
                    if modelos_rev:
                        modelos_usados = modelos_rev
                    self._tls_extracao.revisado_com_sucesso = True
        self._registrar_modelos_grupo(modelos_usados)
        return texto

    def _extrair_unico(self, conteudo, prompt, rotulo):
        if hasattr(self.extrator, "resetar_modelos_usados"):
            self.extrator.resetar_modelos_usados()
        try:
            texto = self.extrator.extrair(conteudo, prompt)
        except FalhaExtracao as e:
            logger.error(f"[bold red]✖ {escape(str(e))} ({escape(rotulo)})[/bold red]")
            return None, []
        modelos_usados = (
            self.extrator.obter_modelos_usados() if hasattr(self.extrator, "obter_modelos_usados") else []
        )
        if config.HTML_PRECLEAN and not verificar_completude(conteudo, texto):
            logger.warning(
                f"[yellow]⚠ Extração de '{escape(rotulo)}' parece incompleta "
                f"({len(texto):,} caracteres gerados para {len(conteudo):,} de entrada). Vale revisar.[/yellow]"
            )
        texto_limpo = texto.strip()
        if "[SEM_CONTEUDO_EDITORIAL]" not in texto_limpo and not re.search(r"^#\s+\S+", texto_limpo, flags=re.M):
            logger.warning(
                f"[yellow]⚠ Extração de '{escape(rotulo)}' veio sem cabeçalho '# Data' de nível 1.[/yellow]"
            )
        return texto_limpo, modelos_usados

    def processar_grupo(self, cfg):
        with self._lock_pendentes:
            self._nao_iniciados -= 1
        try:
            with contexto_grupo(Path(cfg.nome_final).stem):
                return self._processar_grupo(cfg)
        finally:
            with self._lock_pendentes:
                ha_mais = self._nao_iniciados > 0
            if ha_mais and config.PAUSA_ENTRE_GRUPOS > 0:
                log_detalhe.info(f"[dim]⏳ Aguardando {config.PAUSA_ENTRE_GRUPOS}s para não sobrecarregar a API...[/dim]")
                time.sleep(config.PAUSA_ENTRE_GRUPOS)

    def _processar_grupo(self, cfg):
        inicio = time.time()
        self._tls_extracao.foi_fatiado = False
        self._tls_extracao.houve_downgrade = False
        self._tls_extracao.revisado_com_sucesso = False
        self._tls_extracao.modelos_grupo = []
        self._tls_extracao.prefixo_etapa = "🤖 IA"
        self._tls_extracao.adiar_limpeza_cache = True
        self._tls_extracao.chaves_cache_grupo = []

        telemetria = {"retries": 0}

        def _on_llm_evento(evento, **dados):
            prefixo = getattr(self._tls_extracao, "prefixo_etapa", "")
            prefixo_curto = "" if prefixo in ("", "🤖 IA") else f"{prefixo} · "
            modelo = encurtar_nome_modelo(dados.get("modelo", ""))
            if evento == "tentando":
                sufixo_r = f" ({telemetria['retries']} retry)" if telemetria["retries"] else ""
                det = f"{prefixo_curto}{modelo}{sufixo_r}".strip(" ·")
                self._etapa(cfg, det, passo=2, etapa="Extração LLM", nivel="info")
            elif evento == "retry":
                telemetria["retries"] += 1
                motivo = dados.get("motivo", "")
                self._etapa(
                    cfg,
                    f"{prefixo_curto}retry {motivo} ({telemetria['retries']})",
                    passo=2,
                    etapa="Extração LLM",
                    nivel="aviso",
                )
            elif evento == "split":
                self._etapa(
                    cfg,
                    f"{prefixo_curto}auto-split ({modelo})",
                    passo=2,
                    etapa="Extração LLM",
                    nivel="aviso",
                )
            elif evento == "aguardando":
                segs = dados.get("segundos", 0)
                self._etapa(
                    cfg,
                    f"{prefixo_curto}aguardando {segs:.0f}s",
                    passo=2,
                    etapa="Extração LLM",
                    nivel="aviso",
                )

        if hasattr(self.extrator, "definir_callback_evento"):
            self.extrator.definir_callback_evento(_on_llm_evento)

        try:
            return self._executar_grupo_interno(cfg, inicio)
        finally:
            self._tls_extracao.adiar_limpeza_cache = False
            if hasattr(self.extrator, "definir_callback_evento"):
                self.extrator.definir_callback_evento(None)

    def _executar_grupo_interno(self, cfg, inicio):
        nome = Path(cfg.nome_final).stem
        n_emails = len(cfg.emails)
        log_detalhe.info(
            f"\n[bold blue]▶ Iniciando {escape(cfg.nome_final)}[/bold blue] "
            f"[dim]({n_emails} e-mail(s){' · unificados' if cfg.unificar else ''})[/dim]"
        )
        self._etapa(cfg, f"{n_emails} fonte(s)", passo=0, etapa="Coleta/Fontes")

        resultados_futebol, data_futebol = "", None
        if cfg.chave == config.PREFIXO_FUTEBOL:
            self._etapa(cfg, "placares ESPN + agenda", passo=0, etapa="Coleta/Fontes")
            resultados_futebol, data_futebol = futebol.coletar_resultados()
            try:
                resultados_futebol, _info_agenda = resolver_resultados_agenda_anterior_detalhado(
                    resultados_futebol,
                    data_atual=self._hoje_ref or datetime.date.today(),
                    gerenciador_gemini=getattr(self.extrator, "gemini", None) if self.extrator else None,
                )
            except Exception as exc_ag:
                logger.warning(f"[yellow]⚠ Erro ao cruzar agenda anterior (fail-open): {escape(str(exc_ag))}[/yellow]")

        idioma = "en" if (cfg.chave or "").lower() in config.PREFIXOS_INGLES else "pt"
        dedup_ativo = deve_deduplicar_noticias(cfg.chave)
        itens_bootstrap, inicializado_agora = [], False
        emails_para_extrair = [(e, []) for e in cfg.emails]
        emails_so_duplicados = []

        if dedup_ativo:
            ids_atuais = [e.get("id") for e in cfg.emails if e.get("id")]
            chaves_vistas, itens_bootstrap, inicializado_agora = carregar_historico_noticias(
                cfg.chave,
                cfg.titulo_base,
                gmail_service=self.gmail,
                ids_excluir=ids_atuais,
                caminho_controle=self.caminho_controle_noticias,
                pasta_resultados=self.pasta_historico,
                caminho_db=self.caminho_memoria_editorial,
                permitir_migracao=not self.opcoes.dry_run,
            )
            if itens_bootstrap:
                log_detalhe.info(
                    f"[dim]📚 Histórico carregado das extrações anteriores: "
                    f"{len(itens_bootstrap)} notícia(s) registrada(s)[/dim]"
                )

            filtrados = []
            for e in cfg.emails:
                e_filtrado, removidas, mantidas, total_cards = filtrar_email_noticias_repetidas(e, chaves_vistas)
                if removidas:
                    amostra = ", ".join(f"'{r['titulo'][:45]}' ({r['data_hora']})" for r in removidas[:3])
                    sufixo_am = "…" if len(removidas) > 3 else ""
                    log_detalhe.info(
                        f"[cyan]🧹 Removida(s) {len(removidas)} notícia(s) repetida(s) de extrações anteriores: "
                        f"{escape(amostra)}{sufixo_am}[/cyan]"
                    )
                if total_cards > 0 and not mantidas:
                    log_detalhe.info(
                        f"[yellow]⏭ E-mail '{escape(e.get('assunto', ''))}' continha apenas "
                        f"notícias repetidas ({len(removidas)}). Ignorado.[/yellow]"
                    )
                    emails_so_duplicados.append(e)
                else:
                    filtrados.append((e_filtrado, mantidas))
            emails_para_extrair = filtrados

            if not emails_para_extrair:
                if not self.opcoes.dry_run:
                    if inicializado_agora:
                        registrar_noticias_extraidas(
                            cfg.chave, [], itens_bootstrap=itens_bootstrap,
                            marcar_inicializado=True,
                            caminho_controle=self.caminho_controle_noticias,
                            caminho_db=self.caminho_memoria_editorial,
                        )
                    if self.gmail:
                        for email_item in emails_so_duplicados:
                            if email_item.get("id"):
                                marcar_como_lido(self.gmail, email_item["id"])
                self._concluir_etapa(cfg, "ignorado (notícias repetidas)", status="ignorado")
                return ResultadoGrupo(
                    nome,
                    "ignorado",
                    f"⏭️ {cfg.nome_final} ignorado (apenas notícias repetidas)",
                    "Ignorado: apenas notícias repetidas",
                    time.time() - inicio,
                    fontes=n_emails,
                )

        textos, emails_ok, entradas, itens_extraidos_ok, fontes_preparadas = [], [], [], [], []
        chaves_fontes = cfg.chaves_fontes or [cfg.chave]
        self._etapa(cfg, f"{len(emails_para_extrair)} edição(ões)", passo=1, etapa="Pré-limpeza HTML")

        # Piloto v7.0-alpha: extração estruturada via `response_schema` + renderizador Python determinístico,
        # com fallback automático para o fluxo legado v6.x em qualquer erro de API/JSON/validação.
        usou_extracao_v7 = False
        subsecoes_consol = 0
        final = ""
        relatorio = None
        usar_v7 = (
            config.programa_usa_extracao_v7(
                cfg.titulo_base,
                forcar_v7=getattr(self.opcoes, "extracao_json", None),
                idioma=idioma,
            )
            and self.extrator is not None
            and getattr(self.extrator, "gemini", None) is not None
        )
        if usar_v7:
            try:
                from .extrator_v7 import extrair_edicao_estruturada_v7
                from .renderizador_v7 import renderizar_edicao_v7
                from .validacao import RelatorioValidacao

                prep_v7 = [
                    self._preparar(e, idioma=idioma, envolver_documento=False)
                    for e, _ in emails_para_extrair
                ]
                datas_v7 = [_extrair_data_item(e) for e, _ in emails_para_extrair]
                datas_validas_v7 = [d for d in datas_v7 if d is not None]
                dt_ancora_v7 = (
                    max(datas_validas_v7)
                    if datas_validas_v7
                    else (self._hoje_ref or datetime.date.today())
                )
                partes_meta_v7 = []
                if len(prep_v7) >= 2:
                    for idx_v7, ((e_v7, _), p_v7, dt_v7) in enumerate(zip(emails_para_extrair, prep_v7, datas_v7)):
                        fk_lbl = (e_v7.get("fonte_chave") or cfg.chave or "").strip()
                        dt_eff = dt_v7 or dt_ancora_v7
                        eh_d_soberana = (dt_eff >= dt_ancora_v7) and (idx_v7 == len(prep_v7) - 1 or dt_v7 == dt_ancora_v7)
                        papel_lbl = (
                            "D — DATA ÂNCORA SOBERANA"
                            if eh_d_soberana
                            else "D-1 (converter 'hoje'/'ontem' para a perspectiva de D; estado de D prevalece)"
                        )
                        partes_meta_v7.append(
                            f"--- INÍCIO DA EDIÇÃO {idx_v7 + 1} "
                            f"(fonte={fk_lbl} | data_origem={dt_eff.isoformat()} | papel={papel_lbl}) ---\n\n{p_v7}"
                        )
                    corpo_in_v7 = "\n\n".join(partes_meta_v7)
                else:
                    corpo_in_v7 = prep_v7[0] if prep_v7 else ""
                    if corpo_in_v7:
                        partes_meta_v7 = [corpo_in_v7]
                doc_in_v7 = f"<documento_entrada>\n{corpo_in_v7}\n</documento_entrada>"
                self._etapa(cfg, "extração estruturada v7", passo=2, etapa="Extração LLM")
                ed_v7, meta_v7 = extrair_edicao_estruturada_v7(
                    doc_in_v7,
                    programa=cfg.titulo_base,
                    gerenciador_gemini=getattr(self.extrator, "gemini", None),
                    contexto_edicao_anterior=cfg.contexto_edicao_anterior,
                    cfg_triagem=config.obter_config_triagem(cfg.titulo_base)
                    if any(e.get("origem") == "rss" for e, _ in emails_para_extrair)
                    else None,
                    chave_fonte=cfg.chave,
                    chaves_fontes=chaves_fontes,
                    idioma=idioma,
                    data_ancora_iso=dt_ancora_v7.isoformat(),
                    partes_preparadas=partes_meta_v7 if len(partes_meta_v7) >= 2 else None,
                )
                if ed_v7 is not None and meta_v7.get("sucesso"):
                    if idioma == "en":
                        meses_en_v7 = (
                            "January", "February", "March", "April", "May", "June",
                            "July", "August", "September", "October", "November", "December",
                        )
                        data_fb = f"{meses_en_v7[dt_ancora_v7.month - 1]} {dt_ancora_v7.day}, {dt_ancora_v7.year}"
                    else:
                        meses_pt_v7 = (
                            "janeiro", "fevereiro", "março", "abril", "maio", "junho",
                            "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
                        )
                        data_fb = f"{dt_ancora_v7.day} de {meses_pt_v7[dt_ancora_v7.month - 1]} de {dt_ancora_v7.year}"
                    md_v7 = renderizar_edicao_v7(
                        ed_v7,
                        programa=cfg.titulo_base,
                        data_cabecalho_fallback=data_fb,
                        idioma=idioma,
                        data_ref=dt_ancora_v7,
                    )
                    if md_v7 and len(emails_para_extrair) >= 2 and idioma != "en":
                        from .consolidacao import ancorar_referencias_temporais_dia_anterior

                        md_v7 = ancorar_referencias_temporais_dia_anterior(md_v7)
                    if md_v7 and not eh_extracao_vazia_ou_invalida(md_v7):
                        usou_extracao_v7 = True
                        subsecoes_consol = sum(
                            len([s for s in m.subsecoes if s.titulo and (s.paragrafos or s.bullets)])
                            for m in ed_v7.materias
                        )
                        entradas.append(doc_in_v7)
                        for (e, mantidas), prep in zip(emails_para_extrair, prep_v7):
                            emails_ok.append(e)
                            itens_extraidos_ok.extend(mantidas)
                            fontes_preparadas.append(prep)
                        if resultados_futebol and "## RESULTADOS RECENTES" in resultados_futebol:
                            resultados_futebol = consolidar_bloco_resultados_recentes(resultados_futebol)
                            final = re.sub(r"\n{3,}", "\n\n", inserir_apos_h1(md_v7, resultados_futebol)).strip()
                        else:
                            final = md_v7
                        relatorio = RelatorioValidacao()
                        if meta_v7.get("aviso_cobertura"):
                            relatorio.add("Cobertura v7", AVISO, encontrado=str(meta_v7["aviso_cobertura"]))
                        log_detalhe.info(
                            f"[cyan]🧩 Extração v7.4.0 ({escape(cfg.titulo_base)}, "
                            f"{escape(meta_v7.get('modelo') or 'gemini')}): "
                            f"{meta_v7.get('materias', 0)} matéria(s), {meta_v7.get('giro', 0)} giro(s) "
                            "(bypass de regex estrutural ativo)[/cyan]"
                        )
            except Exception as exc_v7:
                usou_extracao_v7 = False
                logger.warning(
                    f"[yellow]⚠ Extração v7.0-alpha falhou ({escape(cfg.titulo_base)}): "
                    f"{escape(str(exc_v7)[:140])} — acionando fallback legado v6.x.[/yellow]"
                )
            if not usou_extracao_v7 and not config.EXTRACAO_V7_FALLBACK_LEGADO:
                self._concluir_etapa(cfg, "falha na extração v7 (sem fallback)", status="erro")
                return ResultadoGrupo(
                    nome,
                    "erro",
                    f"❌ Erro na extração estruturada v7 para {cfg.nome_final}",
                    "Falha no extrator v7 (fallback desativado)",
                    time.time() - inicio,
                    fontes=n_emails,
                )

        if not usou_extracao_v7 and cfg.unificar and len(emails_para_extrair) >= 2:
            def _rotulo_edicao(idx, item):
                fk = (item.get("fonte_chave") or "").strip()
                return f"--- INÍCIO DA EDIÇÃO {idx} ({fk}) ---" if fk and len(chaves_fontes) > 1 else f"--- INÍCIO DA EDIÇÃO {idx} ---"

            prep_lote = [
                self._preparar(e, idioma=idioma, envolver_documento=False)
                for e, _ in emails_para_extrair
            ]
            partes_edicoes = "".join(
                f"\n\n{_rotulo_edicao(i + 1, e)}\n\n{prep}"
                for i, ((e, _), prep) in enumerate(zip(emails_para_extrair, prep_lote))
            ).strip()
            combinado = f"<documento_entrada>\n{partes_edicoes}\n</documento_entrada>"
            entradas.append(combinado)
            log_detalhe.info(f"[cyan]🤖 Enviando {len(emails_para_extrair)} e-mails agrupados para extração unificada...[/cyan]")
            self._tls_extracao.prefixo_etapa = "unificado"
            self._etapa(cfg, "enviando lote unificado", passo=2, etapa="Extração LLM")
            prompt_grupo = self._montar_prompt(
                cfg.chave,
                unificar=True,
                chaves_fontes=chaves_fontes,
                contexto_edicao_anterior=cfg.contexto_edicao_anterior,
                idioma=idioma,
                cfg_triagem=config.obter_config_triagem(cfg.titulo_base)
                if any(e.get("origem") == "rss" for e, _ in emails_para_extrair)
                else None,
            )
            texto = self._extrair(combinado, prompt_grupo, cfg.titulo_base, cfg, idioma=idioma)
            if texto:
                textos.append(texto)
                for (e, mantidas), prep in zip(emails_para_extrair, prep_lote):
                    emails_ok.append(e)
                    itens_extraidos_ok.extend(mantidas)
                    fontes_preparadas.append(prep)
        elif not usou_extracao_v7:
            prompt_grupo = self._montar_prompt(
                cfg.chave,
                unificar=False,
                chaves_fontes=chaves_fontes,
                contexto_edicao_anterior=cfg.contexto_edicao_anterior,
                idioma=idioma,
                cfg_triagem=config.obter_config_triagem(cfg.titulo_base)
                if any(e.get("origem") == "rss" for e, _ in emails_para_extrair)
                else None,
            )
            n_ext = len(emails_para_extrair)
            for i, (email_item, mantidas) in enumerate(emails_para_extrair):
                conteudo = self._preparar(email_item, idioma=idioma)
                entradas.append(conteudo)
                sufixo = f" · e-mail {i + 1}/{n_ext}" if n_ext > 1 else ""
                self._tls_extracao.prefixo_etapa = f"e-mail {i + 1}/{n_ext}" if n_ext > 1 else ""
                self._etapa(cfg, f"extraindo{sufixo}".strip(), passo=2, etapa="Extração LLM")
                texto = self._extrair(conteudo, prompt_grupo, email_item["assunto"], cfg, idioma=idioma)
                if texto:
                    textos.append(texto)
                    emails_ok.append(email_item)
                    itens_extraidos_ok.extend(mantidas)
                    fontes_preparadas.append(conteudo)
                if i < n_ext - 1:
                    time.sleep(2)

        def reparar_com_ia(conteudo, prompt):
            return self.extrator.extrair(conteudo, prompt)

        if not usou_extracao_v7:
            if not textos:
                logger.error(f"[bold red]✖ Falha ao gerar texto para {escape(cfg.nome_final)}[/bold red]")
                self._concluir_etapa(cfg, "falha na extração LLM", status="erro")
                return ResultadoGrupo(
                    nome,
                    "erro",
                    f"❌ Erro ao gerar {cfg.nome_final}",
                    "Falha na IA (e-mails continuam não lidos)",
                    time.time() - inicio,
                    fontes=n_emails,
                )

            corpo_editorial = sanitizar_markdown_final(SEPARADOR.join(textos), consolidar=False, idioma=idioma)
            if eh_extracao_vazia_ou_invalida(corpo_editorial):
                logger.warning(
                    f"[bold yellow]⚠ E-mail(s) sem conteúdo editorial válido ({len(corpo_editorial)} caracteres). "
                    f"Edição descartada para não gerar arquivo vazio.[/bold yellow]"
                )
                if not self.opcoes.dry_run:
                    registrar_fontes_processadas(emails_ok + emails_so_duplicados, cfg.chave, self.caminho_controle_fontes)
                    if self.gmail:
                        for email_item in emails_ok + emails_so_duplicados:
                            if email_item.get("id"):
                                marcar_como_lido(self.gmail, email_item["id"])
                for ck in getattr(self._tls_extracao, "chaves_cache_grupo", []):
                    _remover_cache_partes(self.pasta_cache_partes, ck)
                self._concluir_etapa(cfg, "ignorado (sem notícias)", status="ignorado")
                return ResultadoGrupo(
                    nome,
                    "ignorado",
                    f"⏭️ {cfg.nome_final} ignorado (e-mail promocional/administrativo ou repetido sem novidades)",
                    "Ignorado: sem notícias novas",
                    time.time() - inicio,
                    fontes=n_emails,
                )

            if resultados_futebol and "## RESULTADOS RECENTES" in resultados_futebol:
                resultados_futebol = consolidar_bloco_resultados_recentes(resultados_futebol)
                final = re.sub(r"\n{3,}", "\n\n", inserir_apos_h1(corpo_editorial, resultados_futebol)).strip()
            else:
                final = corpo_editorial

            self._etapa(cfg, "agrupando e deduplicando", passo=3, etapa="Consolidação & Realinhamento")
            final, info_consol = consolidar_secoes_mesmo_assunto_detalhado(final)
            subsecoes_consol = len(info_consol["secoes_concatenadas"])
            if info_consol["secoes_concatenadas"] or info_consol["bullets_absorvidos"]:
                partes_log = []
                if info_consol["secoes_concatenadas"]:
                    partes_log.append(f"{len(info_consol['secoes_concatenadas'])} seção(ões) concatenada(s)")
                if info_consol["bullets_absorvidos"]:
                    partes_log.append(f"{len(info_consol['bullets_absorvidos'])} bullet(s) curto(s) absorvido(s)")
                log_detalhe.info(f"[cyan]🔗 Consolidação de pautas: {', '.join(partes_log)} (sem perda de conteúdo)[/cyan]")

            self._etapa(cfg, "integridade e cobertura", passo=5, etapa="Validação & QA")
            self._tls_extracao.prefixo_etapa = "verificação"
            log_detalhe.info("[cyan]🔎 Dupla verificação: conferindo estrutura, cobertura das pautas e idioma...[/cyan]")

            def notificar_verificacao(evento, regra, **dados):
                rotulo = escape(f"[{regra}]")
                if evento == "ia_inicio":
                    etapa_msg = dados.get("etapa") or f"IA · {regra}"
                    self._tls_extracao.prefixo_etapa = etapa_msg
                    self._etapa(cfg, etapa_msg, passo=5, etapa="Validação & QA", nivel="aviso")
                    log_detalhe.info(
                        f"[cyan]🔎 Dupla verificação {rotulo}:[/cyan] "
                        f"encontrado {escape(dados.get('encontrado', ''))} → {escape(dados.get('acao', 'corrigindo com IA...'))}"
                    )
                elif evento == "corrigido":
                    corr = escape(dados.get("corrigido", ""))
                    if dados.get("usou_ia"):
                        log_detalhe.info(f"[cyan]🔧 Dupla verificação {rotulo}:[/cyan] corrigido — {corr}")
                    else:
                        enc = escape(dados.get("encontrado", ""))
                        log_detalhe.info(f"[cyan]🔧 Dupla verificação {rotulo}:[/cyan] encontrado {enc} → corrigido: {corr}")
                elif evento == "aviso":
                    enc = escape(dados.get("encontrado", ""))
                    logger.warning(f"[yellow]⚠ Dupla verificação {rotulo}:[/yellow] encontrado {enc}")

            def revisar_estrutura_aux(conteudo, prompt):
                return self._extrair_auxiliar(conteudo, prompt, apenas_tier_principal=False, preferir_leve=True)

            foi_fatiado = bool(getattr(self._tls_extracao, "foi_fatiado", False))
            revisar_estrutura = (
                revisar_estrutura_aux
                if (
                    config.DUPLA_PASSAGEM_REVISAO
                    and self.extrator
                    and (foi_fatiado or (cfg.unificar and len(emails_para_extrair) >= 2))
                )
                else None
            )

            entradas_integridade = entradas
            if self.usar_memoria_editorial and len(entradas) >= 2:
                m_ed_int = re.search(r"#(\d+)", cfg.nome_final or "")
                ed_int = int(m_ed_int.group(1)) if m_ed_int else None
                entradas_integridade = _filtrar_blocos_requentados_baseline_integridade(
                    entradas,
                    programa=cfg.titulo_base,
                    edicao_atual=ed_int,
                    caminho_db=self.caminho_memoria_editorial,
                    dias_recentes=getattr(config, "MEMORIA_ANTIREQUENTAMENTO_DIAS", 3),
                )
            final, relatorio = aplicar_dupla_verificacao(
                final, "\n\n".join(entradas_integridade), idioma,
                extrair_data=extrair_data_de_texto,
                reparar=reparar_com_ia if self.extrator else None,
                notificar=notificar_verificacao,
                revisar_estrutura=revisar_estrutura,
                contexto_edicao_anterior=cfg.contexto_edicao_anterior,
            )
            # Pós-revisão: converte diálogos de roteiro, unifica seções ## duplicadas, realoca Em alta/Em baixa, deduplica mercado e consolida
            final = converter_dialogos_roteiro_em_prosa(final, idioma=idioma)
            final = deduplicar_secoes(final, consolidar=False)
            final = realocar_em_alta_em_baixa(final)
            final = deduplicar_fechamento_mercado(final)
            final = remover_secoes_vazias(final)
            final, info_consol2 = consolidar_secoes_mesmo_assunto_detalhado(
                final,
                titulos_protegidos=getattr(relatorio, "titulos_promovidos_revisao", None),
            )
            subsecoes_consol += len(info_consol2["secoes_concatenadas"])
            final = deduplicar_giros_contra_manchetes(final)
            final = deduplicar_paragrafos_intra_secao(final)
            final, info_realin = realinhar_subsecoes_desalinhadas_detalhado(final)
            if info_realin["redirecionadas"] or info_realin["promovidas"]:
                partes_r = []
                if info_realin["redirecionadas"]:
                    partes_r.append(f"{len(info_realin['redirecionadas'])} subseção(ões) redirecionada(s)")
                if info_realin["promovidas"]:
                    partes_r.append(f"{len(info_realin['promovidas'])} promovida(s) para '##'")
                log_detalhe.info(f"[cyan]🧭 Realinhamento de subseções: {', '.join(partes_r)}[/cyan]")
            try:
                def reconciliar_ia_aux(conteudo, prompt):
                    return self._extrair_auxiliar(conteudo, prompt, apenas_tier_principal=False, preferir_leve=True)

                tem_resultados_externos = bool(resultados_futebol and "## RESULTADOS RECENTES" in resultados_futebol)
                num_fontes_unificadas = len(emails_ok) if (len(emails_ok) >= 2 and (cfg.unificar or subsecoes_consol > 0)) else 1
                titulos_concat = list(info_consol["secoes_concatenadas"]) + list(info_consol2["secoes_concatenadas"])
                secoes_multi = (
                    identificar_secoes_multifonte(final, fontes_preparadas, titulos_concatenados=titulos_concat)
                    if num_fontes_unificadas >= 2
                    else None
                )
                final, info_reconc = reconciliar_conflitos_factuais_detalhado(
                    final,
                    idioma=idioma,
                    reconciliar_ia=reconciliar_ia_aux if self.extrator else None,
                    num_fontes=num_fontes_unificadas,
                    secoes_multifonte=secoes_multi,
                    permitir_placar_resultados_externos=tem_resultados_externos,
                )
                if info_reconc["conflitos_detectados"]:
                    log_detalhe.info(
                        f"[cyan]⚖ Reconciliação factual: {len(info_reconc['conflitos_detectados'])} divergência(s) tratada(s)[/cyan]"
                    )
            except Exception as exc_rec:
                logger.warning(f"[yellow]⚠ Erro ao reconciliar conflitos factuais ({escape(str(exc_rec))}).[/yellow]")
            final, info_cat = condensar_catalogos_mensais_detalhado(
                final,
                max_itens_por_plataforma=config.CONDENSAR_CATALOGO_MAX_ITENS,
            )
            if info_cat["secoes_duplicadas_removidas"] or info_cat["blocos_condensados"]:
                partes_cat = []
                if info_cat["secoes_duplicadas_removidas"]:
                    partes_cat.append(f"{len(info_cat['secoes_duplicadas_removidas'])} lista(s) mensal(is) duplicada(s) removida(s)")
                if info_cat["blocos_condensados"]:
                    partes_cat.append(f"{info_cat['blocos_condensados']} bloco(s) de catálogo condensado(s) (-{info_cat['itens_omitidos']} itens)")
                log_detalhe.info(f"[cyan]🎬 Curadoria de catálogo mensal: {', '.join(partes_cat)}[/cyan]")
            if (
                config.COMPACTAR_MEGA_EDICAO
                and self.extrator
                and len(final.encode("utf-8")) > config.COMPACTAR_MEGA_EDICAO_BYTES
            ):
                def compactar_secao_aux(conteudo, prompt):
                    timeout_comp = max(config.GEMINI_TIMEOUT_AUX, 60) if len(conteudo) >= 4000 else config.GEMINI_TIMEOUT_AUX
                    return self._extrair_auxiliar(
                        conteudo, prompt, apenas_tier_principal=False, timeout_override=timeout_comp, preferir_leve=True
                    )

                final, info_comp = compactar_mega_edicao_detalhado(
                    final,
                    idioma=idioma,
                    compactar=compactar_secao_aux,
                    limite_bytes=config.COMPACTAR_MEGA_EDICAO_BYTES,
                    min_chars_secao=config.COMPACTAR_SECAO_MIN_CHARS,
                )
                if info_comp["acionada"]:
                    kb_a = info_comp["bytes_antes"] / 1024
                    kb_d = info_comp["bytes_depois"] / 1024
                    log_detalhe.info(
                        f"[cyan]✂️ Compactação factual (mega-edição): {len(info_comp['secoes_compactadas'])} seção(ões) "
                        f"enxugada(s) ({kb_a:.1f} KB → {kb_d:.1f} KB, 100% das pautas e números preservados)[/cyan]"
                    )
        # Grounding cirúrgico de vínculos de entidades (fail-open, ativado por padrão para Gol Contra)
        self._etapa(cfg, "verificando vínculos", passo=4, etapa="Grounding de Entidades")
        info_grounding = {}
        try:
            final, info_grounding = enriquecer_vinculos_entidades_detalhado(
                final,
                programa=cfg.titulo_base,
                idioma=idioma,
                data_referencia=extrair_data_de_texto(final) or "",
                gerenciador_gemini=getattr(self.extrator, "gemini", None) if self.extrator else None,
            )
            if info_grounding.get("injetados") or info_grounding.get("corrigidos"):
                qtd_tot = len(info_grounding.get("injetados") or []) + len(info_grounding.get("corrigidos") or [])
                log_detalhe.info(
                    f"[cyan]🧭 Vínculos verificados ({escape(cfg.titulo_base)}): "
                    f"{qtd_tot} entidade(s) tratada(s)[/cyan]"
                )
            for al_c in info_grounding.get("alertas_causalidade") or []:
                acao_c = str(al_c.get("acao") or "corrigido_no_texto").strip()
                if acao_c == "preservado_conflito_web":
                    suf_h = " [cargo histórico Ex-...]" if al_c.get("cargo_historico") else ""
                    msg_c = (
                        f"{al_c.get('nome', '?')} preservado no texto ({al_c.get('de', '?')}) — "
                        f"web sugere ({al_c.get('para', '?')}){suf_h}"
                    )
                    logger.warning(f"[yellow]⚠ [vinculo_conflito_web_revisar] {escape(msg_c)}[/yellow]")
                    relatorio.add("Vínculos (conflito web)", AVISO, encontrado=msg_c)
                elif acao_c == "autoconfronto_suspeito":
                    msg_c = (
                        f"{al_c.get('nome', '?')} ({al_c.get('para', '?')}) bloqueado por marcador adversário igual ao clube"
                    )
                    logger.warning(f"[yellow]⚠ [autoconfronto_suspeito] {escape(msg_c)}[/yellow]")
                    relatorio.add("Vínculos (autoconfronto)", AVISO, encontrado=msg_c)
                else:
                    msg_c = (
                        f"{al_c.get('nome', '?')} corrigido ({al_c.get('de', '?')} -> {al_c.get('para', '?')}) "
                        "em frase com marcador causal — revisar se a reação citada pertence ao outro clube"
                    )
                    logger.warning(f"[yellow]⚠ [vinculo_corrigido_revisar_causalidade] {escape(msg_c)}[/yellow]")
                    relatorio.add("Vínculos (causalidade)", AVISO, encontrado=msg_c)
        except Exception as exc_gr:
            logger.warning(f"[yellow]⚠ Erro no grounding de entidades (fail-open): {escape(str(exc_gr))}[/yellow]")

        # Garante consistência de cargos `ex-*` entre programas da mesma rodada (ex.: Boletim -> Fechamento/Giro).
        try:
            with self._lock_cargos_rodada:
                for it_v in (info_grounding.get("vinculos_confirmados_rodada") or []):
                    if isinstance(it_v, dict) and it_v not in self._cargos_ex_rodada:
                        self._cargos_ex_rodada.append(it_v)
                for it_a in extrair_vinculos_ancora_markdown(final):
                    if it_a not in self._cargos_ex_rodada:
                        self._cargos_ex_rodada.append(it_a)
                vincs_rodada = list(self._cargos_ex_rodada)
            final, corrs_ex_rod = normalizar_cargos_ex_entidades_detalhado(
                final,
                entidades_confirmadas=vincs_rodada,
                usar_cache=True,
            )
            if corrs_ex_rod:
                log_detalhe.info(
                    f"[cyan]🧭 Consistência de cargo ({escape(cfg.titulo_base)}): {escape(', '.join(corrs_ex_rod))}[/cyan]"
                )
        except Exception as exc_ex:
            logger.debug(f"[Consistência cargos] Falha ignorada (fail-open): {exc_ex}")
        try:
            from .consolidacao import remover_tags_entidade_vazadas

            final = remover_tags_entidade_vazadas(final)
        except Exception as exc_tags:
            logger.debug(f"[Tags entidade] Falha ignorada (fail-open): {exc_tags}")

        gr_inj = len(info_grounding.get("injetados") or [])
        gr_corr = len(info_grounding.get("corrigidos") or [])
        gr_conf = len(info_grounding.get("confirmados_iguais") or [])
        if gr_inj or gr_corr:
            partes_g = []
            if gr_inj:
                partes_g.append(f"+{gr_inj}")
            if gr_corr:
                partes_g.append(f"{gr_corr} corr")
            grounding_resumo = " / ".join(partes_g)
            gr_nivel = "aviso" if info_grounding.get("alertas_causalidade") else "ok"
        elif gr_conf:
            grounding_resumo = f"{gr_conf} ok"
            gr_nivel = "ok"
        elif info_grounding.get("acionado"):
            grounding_resumo = "0"
            gr_nivel = "info"
        else:
            grounding_resumo = "0"
            gr_nivel = "dim"
        self._etapa(cfg, grounding_resumo, passo=4, etapa="Grounding de Entidades", nivel=gr_nivel)

        # Ordem padronizada -> cabeçalho -> memória/callbacks -> listas extensas -> normalização TTS final
        try:
            final, _ = reorganizar_bloco_final(final, idioma=idioma)
        except Exception as exc_ord:
            logger.warning(f"[yellow]⚠ Erro ao garantir ordem final do Markdown ({escape(str(exc_ord))}).[/yellow]")
        final = aplicar_cabecalho_edicao(final, cfg.nome_final, idioma=idioma)
        if self.usar_memoria_editorial:
            try:
                from .consolidacao import separar_bullets_colados_mesma_linha

                final = separar_bullets_colados_mesma_linha(final)
                m_ed_cb = re.search(r"#(\d+)", cfg.nome_final or "")
                ed_cb = int(m_ed_cb.group(1)) if m_ed_cb else None
                final, info_dedup_ep = deduplicar_contra_ultimos_episodios(
                    final,
                    programa=cfg.titulo_base,
                    edicao_atual=ed_cb,
                    limite_episodios=max(2, int(getattr(config, "MEMORIA_ANTIREQUENTAMENTO_DIAS", 3))),
                    caminho_db=self.caminho_memoria_editorial,
                    dias_recentes=getattr(config, "MEMORIA_ANTIREQUENTAMENTO_DIAS", 3),
                )
                if info_dedup_ep.get("removidos"):
                    log_detalhe.info(
                        f"[cyan]🧹 Memória (últimos 2 episódios): {len(info_dedup_ep['removidos'])} "
                        f"pauta(s) repetida(s) removida(s)[/cyan]"
                    )
                if idioma != "en":
                    final, info_giro_esp = filtrar_giro_contra_programas_donos_ptbr(
                        final,
                        programa=cfg.titulo_base,
                        edicao_atual=ed_cb,
                        caminho_db=self.caminho_memoria_editorial,
                    )
                    if info_giro_esp.get("removidos"):
                        log_detalhe.info(
                            f"[cyan]🧹 Arbitragem Giro PT-BR: {len(info_giro_esp['removidos'])} "
                            f"nota(s) já coberta(s) em programa especializado removida(s)[/cyan]"
                        )
                # Reorganiza o Giro somente após todas as podas (memória + cross-programa PT-BR) no fluxo legado.
                if (not usou_extracao_v7) and (info_dedup_ep.get("removidos") or (idioma != "en" and info_giro_esp.get("removidos"))):
                    from .consolidacao import descolar_e_reorganizar_giro

                    final = descolar_e_reorganizar_giro(
                        final, programa=cfg.titulo_base, idioma=idioma, consolidar=True
                    )
                final, info_mem = injetar_callbacks_memoria_detalhado(
                    final,
                    programa=cfg.titulo_base,
                    edicao=ed_cb,
                    caminho_db=self.caminho_memoria_editorial,
                    idioma=idioma,
                    gerenciador_gemini=getattr(self.extrator, "gemini", None) if self.extrator else None,
                    dry_run=bool(self.opcoes.dry_run),
                )
                juiz_info = info_mem.get("juiz_semantico") or {}
                if juiz_info.get("acionado"):
                    mod_juiz = juiz_info.get("modelo") or "n/d"
                    if juiz_info.get("fallback_conservador"):
                        log_detalhe.info(
                            f"[yellow]🧠 Juiz Memória (fallback conservador): "
                            f"{juiz_info.get('aprovados', 0)}/{juiz_info.get('avaliados', 0)} mantido(s)[/yellow]"
                        )
                    else:
                        log_detalhe.info(
                            f"[cyan]🧠 Juiz Memória ({escape(mod_juiz)}): "
                            f"{juiz_info.get('aprovados', 0)} aprovado(s), "
                            f"{juiz_info.get('rejeitados', 0)} rejeitado(s)[/cyan]"
                        )
                if info_mem.get("injetados"):
                    log_detalhe.info(
                        f"[cyan]🧠 Memória editorial: {len(info_mem['injetados'])} callback(s) injetado(s)[/cyan]"
                    )
            except Exception as exc_mem:
                logger.warning(f"[yellow]⚠ Erro na memória editorial (fail-open): {escape(str(exc_mem))}[/yellow]")

        if self.extrator:
            try:
                qa_pre = auditar_markdown_qa(
                    final,
                    nome=nome,
                    idioma=idioma,
                    alertas_grounding=info_grounding.get("alertas_causalidade"),
                )
                tem_lista_qa = any(a.get("codigo") == "lista_longa" for a in (qa_pre.get("alertas") or []))
            except Exception:
                tem_lista_qa = False
            if tem_lista_qa or encontrar_blocos_lista_extensa(final, min_bullets=13):
                try:
                    def reestruturar_lista_aux(conteudo, prompt):
                        return self._extrair_auxiliar(
                            conteudo, prompt, apenas_tier_principal=False, preferir_leve=True
                        )

                    final, info_listas = reestruturar_listas_extensas_detalhado(
                        final,
                        idioma=idioma,
                        reestruturar=reestruturar_lista_aux,
                        min_bullets=13,
                    )
                    if info_listas.get("blocos_corrigidos"):
                        log_detalhe.info(
                            f"[cyan]🧩 Auto-correção estrutural: {info_listas['blocos_corrigidos']} "
                            f"lista(s) extensa(s) reorganizada(s) com 100% dos dados preservados[/cyan]"
                        )
                except Exception as exc_lst:
                    logger.warning(f"[yellow]⚠ Erro ao reestruturar lista extensa (fail-open): {escape(str(exc_lst))}[/yellow]")
            try:
                from .consolidacao import condensar_listas_longas_materia

                final, _ = condensar_listas_longas_materia(final, idioma=idioma)
            except Exception:
                pass

        final = normalizar_tts(final, idioma=idioma)
        if not usou_extracao_v7:
            final = sanitizar_markdown_estrutural(final)

        try:
            final, qa_pre_esc = validar_roteiro_md(
                final,
                programa=cfg.titulo_base,
                nome=nome,
                idioma=idioma,
                alertas_grounding=info_grounding.get("alertas_causalidade"),
                auto_corrigir=not usou_extracao_v7,
                reparar=reparar_com_ia if (self.extrator and not usou_extracao_v7) else None,
            )
            if qa_pre_esc.get("correcoes_aplicadas"):
                log_detalhe.info(
                    f"[cyan]🛡 Validador pré-NotebookLM ({escape(cfg.titulo_base)}): "
                    f"{escape(' · '.join(qa_pre_esc['correcoes_aplicadas']))}[/cyan]"
                )
        except Exception as exc_val:
            logger.warning(f"[yellow]⚠ Erro em validar_roteiro_md (fail-open): {escape(str(exc_val))}[/yellow]")

        alertas_semanticos_residuais = []
        executou_pos_qa = False
        if self.extrator and not self.opcoes.dry_run:
            alertas_sem = []
            if bool(getattr(config, "QA_AUDITOR_SEMANTICO_ATIVO", True)):
                try:
                    dt_ed_sem = extrair_data_de_texto(final)
                    data_ed_sem = dt_ed_sem.strftime("%d/%m/%Y") if hasattr(dt_ed_sem, "strftime") else str(dt_ed_sem or "")
                    alertas_sem, meta_aud_sem = auditar_consistencia_semantica_detalhado(
                        final,
                        data_edicao=data_ed_sem,
                        idioma=idioma,
                        gerenciador_gemini=getattr(self.extrator, "gemini", None),
                        dry_run=bool(self.opcoes.dry_run),
                    )
                    if meta_aud_sem.get("acionado") and meta_aud_sem.get("sucesso"):
                        if alertas_sem:
                            log_detalhe.info(
                                f"[yellow]🕵 Auditor semântico ({escape(meta_aud_sem.get('modelo') or 'flash')}): "
                                f"{len(alertas_sem)} erro(s) detectado(s) ({escape(', '.join(a['codigo'] for a in alertas_sem[:4]))})[/yellow]"
                            )
                        else:
                            log_detalhe.info(
                                f"[dim]  🕵 Auditor semântico ({escape(meta_aud_sem.get('modelo') or 'flash')}): consistência OK[/dim]"
                            )
                except Exception as exc_aud_sem:
                    logger.warning(f"[yellow]⚠ Auditor semântico QA falhou (fail-open): {escape(str(exc_aud_sem))}[/yellow]")

            # Passagem única determinística (0 tokens LLM) antes de acionar auto-reparo com IA:
            # evita gastar chamadas de modelo quando a própria limpeza estrutural resolve tudo.
            _CODIGOS_LIMPEZA_POS_AUDITORIA = {
                "secao_metatexto",
                "ativo_mercado_duplicado",
                "memoria_contraditoria",
                "bullet_oco_sem_fato",
                "enquete_fonte_vazada",
                "secao_enquete_vazada",
                "h2_vazio",
                "h3_vazio",
                "giro_requenta_pauta_principal",
                "giro_duplicado_secoes",
                "bullet_duplicado_giro",
                "paragrafo_redundante_secao",
                "secao_clickbait_ou_lista_vazia",
                "tag_entidade_vazada",
                "secao_evento_duplicado",
                "vinculo_fantasma_ancora",
                "cargo_eleito_fora_transicao",
                "quiz_visual_ou_incompleto",
                "bullets_colados_mesma_linha",
                "primeira_pessoa_newsletter",
            }
            executou_pos_qa = False
            qa_pos_limpeza = None
            try:
                qa_pre_limpeza, _, _ = _auditar_e_contar_qa(
                    final,
                    nome=nome,
                    idioma=idioma,
                    alertas_grounding=info_grounding.get("alertas_causalidade"),
                    programa=cfg.titulo_base,
                )
                al_limp = [
                    a for a in (qa_pre_limpeza.get("alertas") or [])
                    if a.get("codigo") in _CODIGOS_LIMPEZA_POS_AUDITORIA
                ]
                if al_limp:
                    # Por quê: usamos parênteses + escape() porque colchetes `[cod]` são interpretados como tag Rich e removidos do log.
                    cods_log = _formatar_codigos_qa_log(al_limp)
                    logger.info(
                        f"Limpeza pós-auditoria ({escape(cfg.titulo_base)}): acionada para corrigir ({escape(cods_log)})."
                    )
                    final_limpo = aplicar_limpeza_estrutural_pos_auditoria(final, idioma=idioma, programa=cfg.titulo_base)
                    if final_limpo and final_limpo.strip() and final_limpo != final:
                        final = final_limpo
                        executou_pos_qa = True
                        qa_pos_limpeza, qtd_erros_pos, qtd_avisos_pos = _auditar_e_contar_qa(
                            final,
                            nome=nome,
                            idioma=idioma,
                            alertas_grounding=info_grounding.get("alertas_causalidade"),
                            programa=cfg.titulo_base,
                        )
                        logger.info(
                            f"Re-auditoria pós-limpeza determinística ({escape(cfg.titulo_base)}): "
                            f"{qtd_erros_pos} erro(s), {qtd_avisos_pos} aviso(s)."
                        )
            except Exception as exc_limp_qa:
                logger.warning(f"[yellow]⚠ Limpeza pós-auditoria falhou (fail-open): {escape(str(exc_limp_qa))}[/yellow]")

            if bool(getattr(config, "QA_AUTO_REPARO_ATIVO", True)):
                try:
                    if qa_pos_limpeza is None:
                        qa_pre_rep, _, _ = _auditar_e_contar_qa(
                            final,
                            nome=nome,
                            idioma=idioma,
                            alertas_grounding=info_grounding.get("alertas_causalidade"),
                            programa=cfg.titulo_base,
                        )
                    else:
                        qa_pre_rep = qa_pos_limpeza
                    alertas_combinados = list(qa_pre_rep.get("alertas") or []) + list(alertas_sem)
                    al_rep = [
                        a for a in alertas_combinados
                        if a.get("codigo") in CODIGOS_QA_REPARAVEIS
                    ]
                    if al_rep:
                        def reparar_qa_flash(conteudo, prompt):
                            return self._extrair_auxiliar(
                                conteudo, prompt, apenas_tier_principal=False, preferir_leve=False
                            )

                        final, info_rep_qa = auto_reparar_qa_cirurgico(
                            final,
                            alertas_combinados,
                            idioma=idioma,
                            nome=nome,
                            programa=cfg.titulo_base,
                            alertas_grounding=info_grounding.get("alertas_causalidade"),
                            reparar_ia=reparar_qa_flash,
                        )
                        if info_rep_qa.get("aceito"):
                            executou_pos_qa = True
                            try:
                                from .consolidacao import descolar_e_reorganizar_giro, remover_tags_entidade_vazadas

                                final = remover_tags_entidade_vazadas(final)
                                final = descolar_e_reorganizar_giro(
                                    final, programa=cfg.titulo_base, idioma=idioma, consolidar=True
                                )
                            except Exception:
                                pass
                            if info_rep_qa.get("zerou_erros") and info_rep_qa.get("depois_reparaveis", 0) == 0:
                                log_detalhe.info(
                                    f"[green]🩺 Auto-reparo QA ({escape(cfg.titulo_base)}): "
                                    f"{info_rep_qa.get('antes_reparaveis', 0)} problema(s) corrigido(s) — 0 erros restantes[/green]"
                                )
                            else:
                                log_detalhe.info(
                                    f"[cyan]🩺 Auto-reparo QA ({escape(cfg.titulo_base)}): "
                                    f"alertas reparáveis {info_rep_qa.get('antes_reparaveis', 0)} → "
                                    f"{info_rep_qa.get('depois_reparaveis', 0)}[/cyan]"
                                )
                        else:
                            alertas_semanticos_residuais = list(alertas_sem)
                except Exception as exc_rep_qa:
                    alertas_semanticos_residuais = list(alertas_sem)
                    logger.warning(f"[yellow]⚠ Erro no auto-reparo QA (fail-open): {escape(str(exc_rep_qa))}[/yellow]")
            else:
                alertas_semanticos_residuais = list(alertas_sem)

            # Fallback determinístico pós-reparo: se ainda restar subseção do Giro em prosa, converte em bullets preservando as pautas.
            try:
                if detectar_giro_sem_bullets(final):
                    from .consolidacao import converter_paragrafos_giro_em_bullets

                    final_conv, qtd_conv_giro = converter_paragrafos_giro_em_bullets(final)
                    if qtd_conv_giro > 0 and final_conv.strip():
                        final = final_conv
                        executou_pos_qa = True
            except Exception as exc_giro_conv:
                logger.warning(f"[yellow]⚠ Conversão fallback do Giro falhou (fail-open): {escape(str(exc_giro_conv))}[/yellow]")

        # Poda final de âncora após todas as limpezas/auto-reparos para evitar entidade fantasma no topo.
        if bool(getattr(config, "GROUNDING_INSERIR_ANCORA_TOPO", False)):
            final, _ = podar_vinculos_fantasmas_ancora(final)
        else:
            from .grounding import remover_ancora_vinculos_topo

            final = remover_ancora_vinculos_topo(final)
        if bool(getattr(config, "CONSOLIDACAO_ESCAPAR_CIFROES_SAIDA", False)):
            final = escapar_cifroes_moeda_markdown(final)
        else:
            final = desescapar_cifroes_moeda_markdown(final)

        qa_erros, qa_avisos = 0, 0
        qa_res = None
        qa_detalhes_estrut = []
        try:
            qa_res, qa_erros, qa_avisos = _auditar_e_contar_qa(
                final,
                nome=nome,
                idioma=idioma,
                alertas_grounding=info_grounding.get("alertas_causalidade"),
                programa=cfg.titulo_base,
                alertas_extra=alertas_semanticos_residuais,
            )
            if executou_pos_qa:
                logger.info(
                    f"Auditoria QA final ({escape(cfg.titulo_base)}): "
                    f"{qa_erros} erro(s), {qa_avisos} aviso(s)."
                )
        except Exception as exc_qa_fin:
            logger.debug(f"[QA] Auditoria final ignorada (fail-open): {exc_qa_fin}")
        if qa_res is not None:
            qa_detalhes_estrut = [
                {
                    "nivel": a.get("nivel", "aviso"),
                    "codigo": a.get("codigo", ""),
                    "msg": a.get("msg", ""),
                }
                for a in (qa_res.get("alertas") or [])
                if a.get("nivel") in ("erro", "aviso")
            ]
        if not self.opcoes.dry_run and qa_res is not None:
            m_ed = re.search(r"#(\d+)", cfg.nome_final)
            ed_num = int(m_ed.group(1)) if m_ed else None
            detalhes_qa = [
                f"[{d['nivel']}] {d['codigo']}: {d['msg']}".strip(": ")
                for d in qa_detalhes_estrut
            ]
            registrar_qa_programa(
                cfg.titulo_base,
                edicao=ed_num,
                erros=qa_erros,
                avisos=qa_avisos,
                detalhes=detalhes_qa,
            )
        nivel_qa = "erro" if qa_erros else ("aviso" if (qa_avisos or relatorio.tem_aviso) else "ok")
        self._etapa(cfg, f"{qa_erros} erro(s), {qa_avisos} aviso(s)", passo=5, etapa="Validação & QA", nivel=nivel_qa)

        tabela_verif = renderizar_verificacao_se_preciso(relatorio, nome, verbose=self.opcoes.verbose)
        if tabela_verif is not None:
            self.ui.mostrar_renderable(tabela_verif)
        log_arquivo.info(f"Dupla verificação · {nome} · {relatorio.resumo}\n{relatorio.como_texto()}")

        noticias = contar_noticias(final)
        kb = _formatar_kb(len(final))
        modelo_fmt = formatar_modelo_resumo(
            getattr(self._tls_extracao, "modelos_grupo", []),
            houve_revisao=bool(getattr(self._tls_extracao, "revisado_com_sucesso", False)),
        )

        self._etapa(cfg, f"{kb} · {noticias} notícia(s)", passo=6, etapa="Gravação do .md")
        self.pasta_saida.mkdir(parents=True, exist_ok=True)
        caminho = self.pasta_saida / cfg.nome_final
        caminho.write_text(final + "\n", encoding="utf-8")
        for ck in getattr(self._tls_extracao, "chaves_cache_grupo", []):
            _remover_cache_partes(self.pasta_cache_partes, ck)

        caminho_prompt_str = ""
        prompt_podcast_txt = ""
        erro_prompt = False
        if self.salvar_prompt:
            try:
                m_ed_pr = re.search(r"#(\d+)", Path(str(cfg.nome_final or "")).stem)
                ed_num_pr = int(m_ed_pr.group(1)) if m_ed_pr else None
                prim_ln_pr = final.splitlines()[0] if final else ""
                dt_pr = extrair_data_de_texto(prim_ln_pr) or self._hoje_ref or datetime.date.today()
                arq_prompt, prompt_podcast_txt = salvar_prompt_edicao(
                    cfg.titulo_base,
                    self.pasta_prompts_temp,
                    cfg.nome_final,
                    caminho_template=self.caminho_template_prompt,
                    caminho_programas=self.caminho_programas_prompt,
                    sufixo=self.sufixo_prompt,
                    caminho_dinamicas=self.caminho_dinamicas_prompt,
                    caminho_historico_dinamicas=self.caminho_historico_dinamicas,
                    persistir_dinamicas=not self.opcoes.dry_run,
                    mega_edicao=len(final.encode("utf-8")) > config.COMPACTAR_MEGA_EDICAO_BYTES,
                    numero_edicao=ed_num_pr,
                    data_ref=dt_pr,
                    md_texto=final,
                )
                if arq_prompt:
                    caminho_prompt_str = str(arq_prompt)
            except ErroRenderizacaoPrompt as exc_p:
                erro_prompt = True
                logger.error(f"[bold red]✖ Erro ao renderizar prompt de {escape(cfg.titulo_base)}: {escape(str(exc_p))}[/bold red]")
            except Exception as exc_p:
                erro_prompt = True
                logger.error(f"[bold red]✖ Falha inesperada ao salvar prompt de {escape(cfg.titulo_base)}: {escape(str(exc_p))}[/bold red]")

        caminho_spotify_str = ""
        if self.gerar_spotify and self.extrator is not None:
            try:
                res_spot = gerar_e_salvar_copy_spotify(
                    final,
                    programa=cfg.titulo_base,
                    nome_arquivo_md=cfg.nome_final,
                    pasta_saida=self.pasta_prompts_temp,
                    idioma=idioma,
                    gerenciador_gemini=getattr(self.extrator, "gemini", None),
                    sufixo=self.sufixo_spotify,
                )
                if res_spot.get("sucesso") and res_spot.get("caminho"):
                    caminho_spotify_str = str(res_spot["caminho"])
            except Exception as exc_sp:
                logger.warning(
                    f"[yellow]⚠ Falha inesperada no copy do Spotify de {escape(cfg.titulo_base)} "
                    f"(fail-open): {escape(str(exc_sp))}[/yellow]"
                )

        sub_txt = f" (+{subsecoes_consol} sub)" if subsecoes_consol else ""
        log_detalhe.info(
            f"[bold green]💾 Salvo:[/bold green] [bold]{escape(str(caminho))}[/bold] "
            f"[dim]({len(final):,} caracteres · {kb} · {noticias}{sub_txt} notícias · {relatorio.resumo})[/dim]"
        )

        base = dict(
            segundos=0.0,
            noticias=noticias,
            verificacao=relatorio.resumo,
            tem_aviso=relatorio.tem_aviso or erro_prompt or (qa_erros + qa_avisos > 0),
            caracteres=len(final),
            subsecoes=subsecoes_consol,
            modelo=modelo_fmt,
            drive_id="",
            caminho_prompt=caminho_prompt_str,
            prompt_podcast=prompt_podcast_txt,
            caminho_spotify=caminho_spotify_str,
            fontes=n_emails,
            grounding_injetados=gr_inj,
            grounding_corrigidos=gr_corr,
            grounding_resumo=grounding_resumo,
            grounding_modelo=str(info_grounding.get("modelo") or ""),
            grounding_segundos=float(info_grounding.get("segundos") or 0.0),
            grounding_candidatos=int(info_grounding.get("candidatos_qtd") or 0),
            grounding_descartados_evidencia=int(info_grounding.get("descartados_evidencia") or 0),
            grounding_fallbacks_429=int(info_grounding.get("fallbacks_429") or 0),
            qa_erros=qa_erros,
            qa_avisos=qa_avisos,
            qa_detalhes=qa_detalhes_estrut,
        )
        if self.opcoes.dry_run:
            log_detalhe.info("[dim]🧪 Dry-run: sem upload, sem marcar e-mails e sem atualizar controle do futebol[/dim]")
            self._concluir_etapa(cfg, f"concluído · {kb} · dry-run", status="dry")
            base["segundos"] = time.time() - inicio
            return ResultadoGrupo(nome, "dry", f"🧪 {cfg.nome_final} gerado em modo dry-run", "Gerado (dry-run, sem Drive)", **base)

        if self.usar_memoria_editorial:
            try:
                stat_mem = indexar_markdown_memoria(
                    final,
                    nome_arquivo=cfg.nome_final,
                    programa=cfg.titulo_base,
                    caminho_db=self.caminho_memoria_editorial,
                )
                if stat_mem.get("secoes_processadas"):
                    log_detalhe.info(
                        f"[dim]  🧠 Memória editorial atualizada: {stat_mem['secoes_processadas']} seção(ões) indexada(s)[/dim]"
                    )
            except Exception as exc_mem_idx:
                logger.warning(f"[yellow]⚠ Erro ao indexar memória editorial (fail-open): {escape(str(exc_mem_idx))}[/yellow]")

        if dedup_ativo and (itens_extraidos_ok or inicializado_agora):
            registrar_noticias_extraidas(
                cfg.chave,
                itens_extraidos_ok,
                itens_bootstrap=itens_bootstrap,
                marcar_inicializado=True,
                caminho_controle=self.caminho_controle_noticias,
                caminho_db=self.caminho_memoria_editorial,
            )

        if data_futebol:
            try:
                futebol.salvar_ultima_data(data_futebol)
            except Exception as e:
                logger.warning(f"[yellow]⚠ Erro ao salvar controle do futebol: {escape(str(e))}[/yellow]")

        if cfg.chave == config.PREFIXO_FUTEBOL:
            try:
                jogos_agenda = extrair_agenda_do_markdown(final)
                if jogos_agenda:
                    dt_agenda_atual = extrair_data_markdown(final, fallback=self._hoje_ref or datetime.date.today())
                    salvar_agenda_por_data(dt_agenda_atual, jogos_agenda)
                    log_detalhe.info(
                        f"[dim]  📅 Agenda salva ({dt_agenda_atual:%d/%m/%Y}): {len(jogos_agenda)} confronto(s)[/dim]"
                    )
            except Exception as exc_salva_ag:
                logger.warning(f"[yellow]⚠ Erro ao salvar agenda do dia (fail-open): {escape(str(exc_salva_ag))}[/yellow]")

        self._etapa(cfg, "enviando ao Drive e marcando e-mails", 5)
        registrar_fontes_processadas(emails_ok + emails_so_duplicados, cfg.chave, self.caminho_controle_fontes)
        m_ed = re.search(r"#(\d+)\.md$", cfg.nome_final or "")
        if m_ed:
            try:
                _, temp_arq, _ = config.parsear_nome_edicao_arquivo(cfg.nome_final or "")
                dt_ctrl = self._hoje_ref or datetime.date.today()
                temp_reg = temp_arq or config.obter_regra_temporada_programa(
                    cfg.titulo_base,
                    data_ref=dt_ctrl,
                )["temporada_alvo"]
                registrar_edicao_processada(
                    cfg.titulo_base,
                    int(m_ed.group(1)),
                    caminho=self.caminho_controle_edicoes,
                    temporada=temp_reg,
                    data_ref=dt_ctrl,
                )
            except Exception as e:
                logger.warning(f"[yellow]⚠ Erro ao salvar controle de edições: {escape(str(e))}[/yellow]")
        if any(
            (par.get("titulo") or "").strip().lower() == cfg.titulo_base.strip().lower()
            and par.get("evitar_repeticao_com_ultima_edicao")
            for par in (self.pares_fontes or [])
        ):
            try:
                registrar_historico_pautas(
                    cfg.titulo_base,
                    cfg.nome_final,
                    final,
                    caminho=self.caminho_historico_pautas,
                )
            except Exception as e:
                logger.warning(f"[yellow]⚠ Erro ao salvar histórico de pautas: {escape(str(e))}[/yellow]")
        drive_id = ""
        if self.drive:
            try:
                res_drive = upload_para_drive(self.drive, caminho, cfg.nome_final, retornar_id=True)
            except TypeError:
                res_drive = upload_para_drive(self.drive, caminho, cfg.nome_final)
            if isinstance(res_drive, str):
                drive_id = res_drive
        base["drive_id"] = drive_id
        if drive_id and m_ed:
            try:
                prim_ln_drv = final.splitlines()[0] if final else ""
                dt_drv = extrair_data_de_texto(prim_ln_drv) or self._hoje_ref or datetime.date.today()
                registrar_drive_id_edicao(
                    cfg.titulo_base,
                    int(m_ed.group(1)),
                    drive_id,
                    data_iso=(dt_drv.isoformat() if isinstance(dt_drv, datetime.date) else ""),
                    nome_arquivo=cfg.nome_final,
                    caminho_db=self.caminho_memoria_editorial,
                )
            except Exception as exc_drv_db:
                logger.warning(f"[yellow]⚠ Erro ao salvar drive_id no SQLite (fail-open): {escape(str(exc_drv_db))}[/yellow]")

        if self.gmail:
            for email_item in emails_ok + emails_so_duplicados:
                if email_item.get("id"):
                    marcar_como_lido(self.gmail, email_item["id"])

        status_fim = "parcial" if (len(emails_ok) + len(emails_so_duplicados)) < n_emails else "ok"
        self._concluir_etapa(
            cfg,
            f"concluído · {kb} · QA {qa_erros}/{qa_avisos}",
            status="parcial" if relatorio.tem_aviso else status_fim,
        )
        base["segundos"] = time.time() - inicio
        processados = len(emails_ok) + len(emails_so_duplicados)
        parcial = processados < n_emails
        if parcial:
            sufixo = f" ({processados}/{n_emails} e-mails; os demais continuam não lidos)"
            return ResultadoGrupo(
                nome, "parcial", f"⚠️ {cfg.nome_final} gerado com sucesso!{sufixo}",
                f"Gerado com {processados}/{n_emails} e-mails", **base,
            )
        return ResultadoGrupo(
            nome, "ok", f"✅ {cfg.nome_final} gerado com sucesso!",
            "Gerado e enviado ao Drive" if self.drive else "Gerado", **base,
        )

    # -- execução paralela --
    def executar(self, configs):
        if configs:
            # Em execução avulsa (--grupo / --url com 1 programa), limpa dias anteriores e apenas o programa atual.
            modo_lote = (len(configs) > 1) or (not self.opcoes.grupos and not self.opcoes.urls)
            programas_atuais = [cfg.titulo_base for cfg in configs]
            if not self.opcoes.dry_run:
                try:
                    sincronizar_controle_edicoes(
                        self.pasta_historico,
                        caminho=self.caminho_controle_edicoes,
                    )
                except Exception as exc_sync:
                    logger.warning(f"[yellow]⚠ Erro ao sincronizar controle de edições ({escape(str(exc_sync))}).[/yellow]")
            try:
                limpar_pasta_resultados_markdown(
                    self.pasta_saida,
                    modo_lote=modo_lote,
                    programas_atuais=programas_atuais,
                )
            except Exception as exc_limp_md:
                logger.warning(f"[yellow]⚠ Erro ao limpar Markdowns temporários ({escape(str(exc_limp_md))}).[/yellow]")
            if self.salvar_prompt:
                try:
                    limpar_pasta_prompts_temporarios(
                        self.pasta_prompts_temp,
                        modo_lote=modo_lote,
                        programas_atuais=programas_atuais,
                        sufixo=self.sufixo_prompt,
                    )
                except Exception as exc_limp:
                    logger.warning(f"[yellow]⚠ Erro ao limpar prompts temporários ({escape(str(exc_limp))}).[/yellow]")
            if self.gerar_spotify:
                try:
                    limpar_arquivos_temporarios(
                        self.pasta_prompts_temp,
                        self.sufixo_spotify,
                        modo_lote=modo_lote,
                        programas_atuais=programas_atuais,
                        rotulo="copy(s) Spotify",
                    )
                except Exception as exc_limp_sp:
                    logger.warning(f"[yellow]⚠ Erro ao limpar copy(s) Spotify antigos ({escape(str(exc_limp_sp))}).[/yellow]")
        # Triagem semântica em lote (v6.15) antes da arbitragem PT-BR (pula em --dry-run / --sem-web).
        modo_offline_triagem = bool(self.opcoes.dry_run or not getattr(self.opcoes, "verificar_web", True))
        cliente_triagem = getattr(self.extrator, "gemini", None)
        if cliente_triagem is not None and not modo_offline_triagem:
            res_tl = aplicar_triagem_lote_rss_configs(
                configs,
                cliente_llm=cliente_triagem,
                modo_offline=modo_offline_triagem,
                caminho_memoria=self.caminho_memoria_editorial if self.usar_memoria_editorial else None,
            )
            if res_tl.get("programas"):
                fb_txt = (
                    f"sim({res_tl.get('motivo_fallback') or 'erro'})"
                    if res_tl.get("fallbacks")
                    else "nao"
                )
                msg_tl = (
                    f"🧠 Triagem em lote: {res_tl['programas']} prog · "
                    f"avaliados={res_tl.get('avaliados', 0)} · "
                    f"cache={res_tl.get('cache_hits', 0)} · "
                    f"desc_escopo={res_tl['descartados_escopo']} · "
                    f"desc_evergreen={res_tl['descartados_evergreen']} · "
                    f"desc_dup_rec={res_tl.get('descartados_duplicata_recente', 0)} · "
                    f"evento_keys={res_tl.get('evento_keys', 0)} · "
                    f"fallback={fb_txt}"
                )
                log_detalhe.info(f"[cyan]{msg_tl}[/cyan]")
                self.ui.mostrar_evento(
                    msg_tl,
                    nivel="aviso" if res_tl.get("fallbacks") else "info",
                )
        # Arbitragem determinística de pautas RSS duplicadas entre programas PT-BR antes do pool paralelo.
        if len(configs) > 1:
            arb_res = arbitrar_conflitos_rss_ptbr(configs)
            if arb_res.get("conflitos"):
                log_detalhe.info(
                    f"[cyan]⚖ Arbitragem PT-BR: {arb_res['conflitos']} pauta(s) RSS duplicada(s) "
                    f"atribuída(s) ao programa dono[/cyan]"
                )
        workers = max(1, min(self.opcoes.max_workers or config.MAX_WORKERS, len(configs)))
        self._nao_iniciados = len(configs)
        self.ui.mostrar_regra(f"④ Extração com IA · {len(configs)} programa(s) · {workers} em paralelo")

        resultados = []
        with self.ui.iniciar_execucao_programas(configs, total_etapas=ETAPAS_GRUPO) as progresso:
            self._progresso_ui = progresso
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="grupo") as executor:
                    futuros = {executor.submit(self.processar_grupo, cfg): cfg for cfg in configs}
                    for futuro in concurrent.futures.as_completed(futuros):
                        cfg = futuros[futuro]
                        try:
                            res_item = futuro.result()
                            resultados.append(res_item)
                            if not self.opcoes.dry_run and res_item.status in ("ok", "parcial", "erro"):
                                try:
                                    registrar_metrica(res_item, caminho=self.caminho_metricas)
                                except Exception:
                                    pass
                        except Exception as e:
                            logger.exception(f"Erro crítico no grupo {cfg.titulo_base}")
                            self._concluir_etapa(cfg, "erro crítico", status="erro")
                            res_err = ResultadoGrupo(
                                Path(cfg.nome_final).stem, "erro", f"❌ Erro crítico no grupo {cfg.titulo_base}: {e}",
                                f"Erro crítico: {e}",
                                fontes=len(cfg.emails or []),
                            )
                            resultados.append(res_err)
                            if not self.opcoes.dry_run:
                                try:
                                    registrar_metrica(res_err, caminho=self.caminho_metricas)
                                except Exception:
                                    pass
            finally:
                self._progresso_ui = None
        if not self.opcoes.dry_run and len(resultados) >= 2:
            try:
                from .validacao import verificar_consistencia_liderancas_rodada_ptbr

                docs_ptbr = []
                for r_item in resultados:
                    if r_item.status not in ("ok", "parcial"):
                        continue
                    if "dispatch" in (r_item.nome or "").lower():
                        # Isolamento bidirecional do The Out of Order Dispatch (EN).
                        continue
                    arq_md = self.pasta_saida / f"{r_item.nome}.md"
                    if arq_md.is_file():
                        docs_ptbr.append({
                            "programa": r_item.nome,
                            "texto": arq_md.read_text(encoding="utf-8", errors="ignore"),
                            "idioma": "pt",
                        })
                if len(docs_ptbr) >= 2:
                    conflitos_lid = verificar_consistencia_liderancas_rodada_ptbr(docs_ptbr)
                    for c_lid in conflitos_lid:
                        logger.warning(f"[bold yellow]⚠ [lideranca_publica_desatualizada] {escape(c_lid)}[/bold yellow]")
            except Exception as exc_lid:
                logger.debug(f"Checagem cruzada de lideranças PT-BR ignorada (fail-open): {exc_lid}")
        return resultados


# --- Comandos auxiliares (--status, --desfazer, --metricas, --auditar) ---

def executar_status(sem_ui=False):
    """Exibe painel instantâneo de diagnóstico dos programas sem chamar APIs externas."""
    ui = UITerminal(sem_ui=sem_ui)
    ui.mostrar_cabecalho(modo="Status (--status)")
    ui.mostrar_renderable(painel_status())
    return 0


def executar_metricas(dias=30, caminho=None, sem_ui=False):
    """Exibe tabela histórica de telemetria (`metricas_execucao.jsonl`)."""
    ui = UITerminal(sem_ui=sem_ui)
    ui.mostrar_cabecalho(modo=f"Métricas ({dias} dias)")
    ui.mostrar_renderable(painel_metricas(dias=dias, caminho=caminho))
    return 0


def executar_saude(caminho=None, sem_ui=False):
    """Exibe diagnóstico passivo de saúde (feeds RSS, chaves Gemini, OAuth e QA) sem fazer chamadas de rede."""
    ui = UITerminal(sem_ui=sem_ui)
    diag = diagnosticar_saude(caminho=caminho)
    ui.mostrar_cabecalho(modo="Monitor de Saúde (--saude)")
    ui.mostrar_painel_saude_completo(diag)
    return 0


def executar_indexar_memoria(
    pastas=None,
    caminho_db=None,
    sem_ui=False,
    usar_drive=False,
    pasta_drive=None,
    forcar=False,
    interativo=True,
    drive_service=None,
):
    """Popula ``memoria_editorial.db`` de forma idempotente a partir de pastas locais ou do Google Drive."""
    ui = UITerminal(sem_ui=sem_ui)
    if usar_drive:
        ui.mostrar_cabecalho(
            modo="Indexação da Memória via Drive (--indexar-memoria --drive)",
            detalhes=f"Pasta Drive: {pasta_drive}" if pasta_drive else None,
        )
        servico_drive = drive_service
        if servico_drive is None:
            try:
                servico_drive = autenticar_drive_leitura(interativo=interativo)
            except (ErroEscopoDrive, FileNotFoundError) as exc_auth:
                ui.mostrar_renderable(
                    Panel(f"[bold red]{escape(str(exc_auth))}[/bold red]", title="✖ Permissão do Google Drive", border_style="red", expand=False),
                    fallback_texto=f"ERRO Permissão do Google Drive: {exc_auth}",
                )
                return 1
            except Exception as exc_auth:
                ui.mostrar_renderable(
                    Panel(f"[bold red]Falha na autenticação do Drive: {escape(str(exc_auth))}[/bold red]", title="✖ Google Drive", border_style="red", expand=False),
                    fallback_texto=f"ERRO Google Drive: {exc_auth}",
                )
                return 1

        try:
            with ui.iniciar_progresso_simples("Indexando episódios do Google Drive") as avancar:
                def _cb_prog(pos, tot, nome, estado):
                    rot = {"indexado": "indexado", "pulado": "pulado (já no banco)", "erro": "erro"}.get(estado, estado)
                    avancar(atual=pos, total_itens=tot, detalhe=f"{nome} [{rot}]")

                resumo = indexar_drive_memoria(
                    servico_drive,
                    pasta_id=pasta_drive,
                    forcar=forcar,
                    caminho_db=caminho_db,
                    on_progresso=_cb_prog,
                )
        except Exception as exc_drv:
            ui.mostrar_renderable(
                Panel(f"[bold red]Erro ao listar arquivos do Google Drive: {escape(str(exc_drv))}[/bold red]", title="✖ Memória Editorial (Drive)", border_style="red", expand=False),
                fallback_texto=f"ERRO ao listar arquivos do Google Drive: {exc_drv}",
            )
            return 1

        linhas_res = [
            f"• Encontrados no Drive: {resumo['encontrados_drive']} ({resumo['episodios_validos']} episódio(s) válido(s), {resumo['ignorados']} ignorado(s))",
            f"• Pulados (já no banco): {resumo['pulados']}",
            f"• Baixados/Indexados (em memória): {resumo['indexados']} (+{resumo['novas']} novas, {resumo['atualizadas']} atualizadas · {resumo['secoes_processadas']} seções)",
        ]
        if resumo["erros"]:
            linhas_res.append(f"• Erros parciais: {resumo['erros']} ({', '.join(resumo['arquivos_com_erro'][:3])})")
        linhas_res.append(f"• Total final na memória: {resumo['total_banco']} seções")
        msg = "\n".join(linhas_res)
        ui.mostrar_renderable(
            Panel(
                msg,
                title="🧠 Memória Editorial · Google Drive (SQLite FTS5)",
                border_style="yellow" if resumo["erros"] else "green",
                expand=False,
            ),
            fallback_texto=msg,
        )
        return 0

    alvos = [p for p in (pastas or []) if str(p).strip()] or None
    ui.mostrar_cabecalho(modo="Indexação da Memória Editorial (--indexar-memoria)")
    resumo = indexar_diretorios_memoria(pastas=alvos, caminho_db=caminho_db)
    msg = (
        f"✔ Arquivos varridos: {resumo['arquivos_lidos']} · "
        f"Seções processadas: {resumo['secoes_processadas']} "
        f"(+{resumo['novas']} novas, {resumo['atualizadas']} atualizadas) · "
        f"Total no banco: {resumo['total_banco']}"
    )
    ui.mostrar_renderable(
        Panel(msg, title="🧠 Memória Editorial (SQLite FTS5)", border_style="green", expand=False),
        fallback_texto=msg,
    )
    return 0


def executar_pos_producao(
    usar_downloads=False,
    forcar=False,
    corte_final_segundos=None,
    usar_card_final=None,
    sem_ui=False,
    interativo=True,
    pasta_fila=None,
    pasta_downloads=None,
    pasta_saida=None,
    pasta_assets=None,
    pasta_resultados=None,
    pasta_prompts=None,
    caminho_registro=None,
    input_fn=input,
    run_fn=None,
    which_fn=None,
):
    """Executa pós-produção local FFmpeg para podcasts e Reels (`--pos-producao`)."""
    import shutil
    import subprocess

    ui = UITerminal(sem_ui=sem_ui)
    modo_txt = "Pós-Produção FFmpeg (--pos-producao --downloads)" if usar_downloads else "Pós-Produção FFmpeg (--pos-producao)"
    ui.mostrar_cabecalho(modo=modo_txt)

    which_eff = which_fn or shutil.which
    run_eff = run_fn or subprocess.run

    try:
        ffmpeg_bin, ffprobe_bin = verificar_ffmpeg(which_fn=which_eff)
    except ErroFFmpegAusente as exc_ff:
        ui.mostrar_renderable(
            Panel(f"[bold red]{escape(str(exc_ff))}[/bold red]", title="✖ FFmpeg não encontrado", border_style="red", expand=False),
            fallback_texto=f"ERRO FFmpeg não encontrado: {exc_ff}",
        )
        return 1

    if usar_downloads:
        candidatos, pulados = listar_arquivos_downloads_hoje(
            pasta_downloads=pasta_downloads,
            caminho_registro=caminho_registro,
            forcar=forcar,
        )
        if not candidatos:
            msg_vazio = (
                f"Nenhum take novo (.m4a/.mp3/.mp4) de hoje encontrado em Downloads"
                f"{f' ({pulados} já processado(s))' if pulados else ''}."
            )
            ui.mostrar_renderable(
                Panel(f"[yellow]{escape(msg_vazio)}[/yellow]", title="🎬 Pós-Produção", border_style="yellow", expand=False),
                fallback_texto=msg_vazio,
            )
            return 0
        if not interativo:
            linhas = [f"Encontrados {len(candidatos)} take(s) de hoje em Downloads (modo não interativo):"]
            linhas.extend(f"  - {c.name}" for c in candidatos)
            linhas.append("Execute sem `--sem-interacao` para selecionar quais takes processar ou mova os escolhidos para `fila_edicao/`.")
            msg_ni = "\n".join(linhas)
            ui.mostrar_renderable(
                Panel(escape(msg_ni), title="🎬 Pós-Produção (Seleção necessária)", border_style="yellow", expand=False),
                fallback_texto=msg_ni,
            )
            return 0
        selecionados = ui.selecionar_arquivos_pos_producao(candidatos, input_fn=input_fn)
        if not selecionados:
            ui.mostrar_evento("Nenhum take selecionado — pós-produção cancelada.", nivel="info")
            return 0
    else:
        pasta_fila_eff = Path(pasta_fila) if pasta_fila is not None else Path(config.FILA_EDICAO_DIR)
        pasta_fila_eff.mkdir(parents=True, exist_ok=True)
        selecionados, pulados = listar_arquivos_fila(
            pasta_fila=pasta_fila_eff,
            caminho_registro=caminho_registro,
            forcar=forcar,
        )
        if not selecionados:
            msg_fila = (
                f"Nenhuma mídia nova em `{pasta_fila_eff}`"
                f"{f' ({pulados} já processada(s))' if pulados else ''}. "
                "Coloque os `.m4a`/`.mp3`/`.mp4` vencedores nessa pasta ou use `--pos-producao --downloads`."
            )
            ui.mostrar_renderable(
                Panel(f"[yellow]{escape(msg_fila)}[/yellow]", title="🎬 Pós-Produção", border_style="yellow", expand=False),
                fallback_texto=msg_fila,
            )
            return 0

    identidades_reels = resolver_identidades_reels_lote(
        selecionados,
        interativo=interativo,
        usar_card_final=usar_card_final,
        pasta_resultados=pasta_resultados,
        pasta_prompts=pasta_prompts,
        input_fn=input_fn,
        output_fn=ui._escrever_plain,
        ffprobe_bin=ffprobe_bin,
        run_fn=run_eff,
    )

    with ui.iniciar_progresso_simples("Processando mídias via FFmpeg", total=len(selecionados)) as avancar:
        def _cb_pos(pos, tot, nome, estado):
            avancar(atual=pos, total_itens=tot, detalhe=f"{nome} [{estado}]")

        resumo = executar_lote_pos_producao(
            selecionados,
            pasta_saida_base=pasta_saida,
            assets_dir=pasta_assets,
            caminho_registro=caminho_registro,
            corte_final_segundos=corte_final_segundos,
            usar_card_final=usar_card_final,
            identidades_confirmadas=identidades_reels,
            ffmpeg_bin=ffmpeg_bin,
            ffprobe_bin=ffprobe_bin,
            run_fn=run_eff,
            which_fn=which_eff,
            on_progresso=_cb_pos,
        )

    linhas_out = [
        f"• Podcasts normalizados: {resumo['podcasts_ok']} -> {resumo['pasta_podcasts']}",
        f"• Reels finalizados: {resumo['reels_ok']} -> {resumo['pasta_reels']}",
    ]
    if pulados:
        linhas_out.append(f"• Pulados (já processados): {pulados}")
    for r in resumo["resultados"]:
        if r["tipo"] == "reel":
            extras = []
            if r.get("houve_corte_final"):
                extras.append(f"cortado {r['duracao_original']}s->{r['duracao_corte']}s")
            if r.get("trilha"):
                extras.append("auto-ducking ON")
            if r.get("card_final"):
                extras.append("card final 2,5s")
            det = f" ({', '.join(extras)})" if extras else ""
            linhas_out.append(f"  ✔ {Path(r['destino']).name}{det}")
        else:
            extras_pod = []
            vin = " + ".join(x for x, b in (("abertura", r.get("usou_abertura")), ("fecho", r.get("usou_fecho"))) if b)
            if vin:
                extras_pod.append(f"vinheta: {vin}")
            if r.get("trilha_podcast"):
                extras_pod.append("trilha: ON")
            det = f" ({', '.join(extras_pod)})" if extras_pod else ""
            linhas_out.append(f"  ✔ {Path(r['destino']).name}{det}")
    for err in resumo["erros"]:
        linhas_out.append(f"  ✖ {err['arquivo']}: {err['erro']}")
    for dica in resumo["dicas_assets"]:
        linhas_out.append(f"  ℹ {dica}")

    texto_out = "\n".join(linhas_out)
    ui.mostrar_renderable(
        Panel(
            escape(texto_out),
            title="🎬 Pós-Produção Concluída (FFmpeg)",
            border_style="yellow" if resumo["erros"] else "green",
            expand=False,
        ),
        fallback_texto=texto_out,
    )
    return 2 if (resumo["erros"] and (resumo["podcasts_ok"] + resumo["reels_ok"] == 0)) else 0


def _selecionar_arquivos_md(alvos=None, pasta_resultados=None):
    """Seleciona Markdowns específicos (caminhos ou filtros de nome) ou todos os MDs modificados na data mais recente."""
    pasta = Path(pasta_resultados or config.RESULTADOS_DIR)
    if not pasta.exists():
        return []
    todos = sorted(
        [p for p in pasta.glob("*.md") if p.is_file()],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if alvos:
        selecionados = []
        for a in alvos:
            cand = Path(a)
            if cand.exists() and cand.is_file():
                selecionados.append(cand)
                continue
            al = a.lower()
            for p in todos:
                if al in p.name.lower() and p not in selecionados:
                    selecionados.append(p)
        return selecionados

    if not todos:
        return []
    # Sem filtro explícito: pega todos os arquivos da data de modificação mais recente (ex.: hoje)
    data_ref = datetime.date.fromtimestamp(todos[0].stat().st_mtime)
    return sorted(
        [p for p in todos if datetime.date.fromtimestamp(p.stat().st_mtime) == data_ref],
        key=lambda p: p.name.lower(),
    )


def executar_auditar(alvos=None, pasta_resultados=None, pasta_prompts=None, sem_ui=False):
    """Executa pré-auditoria QA (`--auditar`) nos Markdowns de hoje ou informados (e `.prompt.txt` correspondentes)."""
    ui = UITerminal(sem_ui=sem_ui)
    arquivos = _selecionar_arquivos_md(alvos=alvos, pasta_resultados=pasta_resultados)
    ui.mostrar_cabecalho(modo="Auditoria (--auditar)", total_programas=len(arquivos))
    if not arquivos:
        ui.mostrar_renderable(
            Panel("[yellow]Nenhum arquivo Markdown encontrado para auditar.[/yellow]", border_style="yellow", expand=False),
            fallback_texto="Nenhum arquivo Markdown encontrado para auditar.",
        )
        return 1
    pasta_pr = (
        Path(pasta_prompts)
        if pasta_prompts is not None
        else (Path(config.TEMP_PROMPTS_DIR) if pasta_resultados is None else (Path(pasta_resultados).parent / "temp_prompts"))
    )
    sufixo_pr = (getattr(config, "PROMPT_SAIDA_SUFIXO", "") or ".prompt.txt")
    limite_pr = int(getattr(config, "PROMPT_LIMITE_CARACTERES", 4500) or 4500)

    relatorios = []
    for arq in arquivos:
        md = arq.read_text(encoding="utf-8")
        rel = auditar_markdown_qa(md, nome=arq.stem)
        arq_prompt = pasta_pr / f"{arq.stem}{sufixo_pr}"
        if arq_prompt.exists() and arq_prompt.is_file():
            try:
                prompt_txt = arq_prompt.read_text(encoding="utf-8")
                alertas_pr = auditar_prompt_edicao_qa(
                    prompt_txt,
                    nome_edicao=arq.stem,
                    md_texto=md,
                    limite_chars=limite_pr,
                )
                rel["prompt_auditado"] = True
                if alertas_pr:
                    rel["alertas"].extend(alertas_pr)
                    rel["tem_erro"] = any(a.get("nivel") == "erro" for a in rel["alertas"])
                    rel["tem_aviso"] = any(a.get("nivel") == "aviso" for a in rel["alertas"])
            except Exception as exc_pr:
                logger.warning(f"[yellow]⚠ Falha ao auditar prompt '{escape(str(arq_prompt))}': {escape(str(exc_pr))}[/yellow]")
        relatorios.append(rel)
    ui.mostrar_renderable(tabela_auditoria_qa(relatorios))
    tem_erro = any(any(a["nivel"] == "erro" for a in r["alertas"]) for r in relatorios)
    return 2 if tem_erro else 0


def executar_renderizar_prompts(alvos=None, caminho_template=None, caminho_programas=None, caminho_dinamicas=None, sem_ui=False):
    """Valida todas as combinações das roletas para os prompts modulares sem alterar o estado de produção."""
    ui = UITerminal(sem_ui=sem_ui)
    try:
        resumo = validar_todas_combinacoes_prompts(
            alvos=alvos,
            caminho_template=caminho_template,
            caminho_programas=caminho_programas,
            caminho_dinamicas=caminho_dinamicas,
        )
    except ErroRenderizacaoPrompt as exc:
        ui.mostrar_cabecalho(modo="Validação de Prompts (--renderizar-prompts)")
        ui.mostrar_renderable(Panel(f"[bold red]{escape(str(exc))}[/bold red]", title="✖ Prompts modulares", border_style="red", expand=False))
        return 1
    except Exception as exc:
        logger.exception("Erro inesperado ao renderizar prompts modulares")
        ui.mostrar_cabecalho(modo="Validação de Prompts (--renderizar-prompts)")
        ui.mostrar_renderable(Panel(f"[bold red]{escape(str(exc))}[/bold red]", title="✖ Prompts modulares", border_style="red", expand=False))
        return 1

    ui.mostrar_cabecalho(modo="Validação de Prompts (--renderizar-prompts)", total_programas=len(resumo))
    linhas = [
        f"✔ [bold]{escape(nome)}[/bold]: {info['min']:,}–{info['max']:,} chars ({info['combos']} combos) · 0 chaves pendentes"
        for nome, info in resumo.items()
    ]
    ui.mostrar_renderable(Panel("\n".join(linhas), title="🎙 Prompts modulares & roleta validados", border_style="green", expand=False))
    return 0


def executar_desfazer(filtros, sem_ui=False):
    """Reverte o controle de última data/URL em `controle_fontes.json` para o(s) programa(s) indicado(s)."""
    ui = UITerminal(sem_ui=sem_ui)
    ui.mostrar_cabecalho(modo="Reversão de Fonte (--desfazer)")
    todas = []
    for f in filtros:
        todas.extend(desfazer_controle_fonte(f))
    if not todas:
        ui.mostrar_renderable(
            Panel(
                f"[yellow]Nenhuma fonte registrada em controle_fontes.json corresponde a: {escape(', '.join(filtros))}[/yellow]",
                title="↩ Desfazer",
                border_style="yellow",
                expand=False,
            )
        )
        return 1

    linhas = []
    for item in todas:
        n_urls = len(item["urls_removidas"])
        det_url = f" · {n_urls} URL(s) removida(s)" if n_urls else ""
        linhas.append(
            f"↩ [bold]{escape(item['titulo'])}[/bold] [dim]({escape(item['chave'])})[/dim]: "
            f"[yellow]{escape(item['data_anterior'])}[/yellow] → [green]{escape(item['data_nova'])}[/green]{det_url}"
        )
    ui.mostrar_renderable(Panel("\n".join(linhas), title="↩ Controle de fontes revertido", border_style="cyan", expand=False))
    return 0


def _sincronizar_memoria_pos_execucao(opcoes, ui=None, pasta=None, caminho_db=None):
    """Sincroniza incrementalmente `resultados_markdown/` com `memoria_editorial.db` ao fim da rodada."""
    if not getattr(config, "MEMORIA_EDITORIAL_ATIVO", True):
        return None
    if not getattr(config, "MEMORIA_INDEXACAO_AUTOMATICA_AO_RODAR", True):
        return None
    if getattr(opcoes, "sem_memoria", False):
        return None
    try:
        st = sincronizar_memoria_incremental(
            pasta=pasta or config.RESULTADOS_DIR,
            caminho_db=caminho_db or config.MEMORIA_EDITORIAL_PATH,
            dry_run=bool(getattr(opcoes, "dry_run", False)),
        )
        if st.get("dry_run"):
            msg = (
                f"Memória (dry-run): {st.get('pendentes_sync', 0)} arquivo(s) seriam sincronizado(s), "
                f"{st.get('inalterados', 0)} inalterado(s)"
            )
            logger.info(f"[dim]🧠 {msg}[/dim]")
        else:
            msg = (
                f"Memória sincronizada: {st.get('arquivos_processados', 0)} arquivo(s) processado(s), "
                f"{st.get('secoes_atualizadas', 0)} seção(ões) atualizada(s), "
                f"{st.get('inalterados', 0)} inalterado(s)"
            )
            if st.get("arquivos_processados", 0) or st.get("limpos_sujos", 0) or st.get("removidos_sujos", 0):
                logger.info(f"[cyan]🧠 {msg}[/cyan]")
            else:
                logger.info(f"[dim]🧠 {msg}[/dim]")
        return st
    except Exception as exc_sync:
        logger.warning(f"[yellow]⚠ Sincronização automática da memória ignorada ({escape(str(exc_sync))}).[/yellow]")
        return None


def executar(opcoes):
    inicio = time.time()
    _limpar_cache_partes_antigo(config.CACHE_PARTES_DIR)

    ui = UITerminal(sem_ui=getattr(opcoes, "sem_ui", False))
    modo_partes = ["Dry-Run" if opcoes.dry_run else "Extração"]
    if opcoes.so_rss:
        modo_partes.append("--so-rss")
    if opcoes.urls:
        modo_partes.append("--url")
    det_filtro = ", ".join(opcoes.grupos) if opcoes.grupos else None
    ui.mostrar_cabecalho(modo=" · ".join(modo_partes), detalhes=det_filtro, opcoes=opcoes)

    if not config.GEMINI_API_KEYS and config.IA_PADRAO != "perplexity":
        logger.error("[bold red]Erro:[/bold red] Nenhuma GEMINI_API_KEY encontrada no .env.")
        return 1

    drive_service, gmail_service = None, None
    precisa_google = (not opcoes.dry_run) or (not opcoes.urls and not opcoes.so_rss)
    if precisa_google:
        try:
            drive_service, gmail_service = autenticar_google()
        except Exception as e:
            logger.error(f"[bold red]Falha na autenticação do Google: {escape(str(e))}[/bold red]")
            return 1

    bypass_grade_web = bool(
        getattr(opcoes, "ignorar_grade", False)
        or not getattr(opcoes, "respeitar_grade", False)
        or opcoes.grupos
        or opcoes.urls
    )
    turno_web = "" if bypass_grade_web else (
        (getattr(opcoes, "turno", "") or "").strip().lower()
        or config.detectar_turno_atual()
    )
    permitidos_web = (
        config.listar_programas_na_grade(
            data=datetime.datetime.now(_FUSO_BRT).date(),
            turno=turno_web,
        )
        if (turno_web and not bypass_grade_web)
        else None
    )

    rss_standby = []
    if opcoes.urls:
        ui.mostrar_regra("① Coleta · baixando edição(ões) pela URL")
        emails = []
        for u in opcoes.urls:
            try:
                emails.append(buscar_email_de_url(u, filtros_grupo=opcoes.grupos))
            except Exception as e:
                logger.error(f"[bold red]Falha ao baixar URL '{escape(u)}': {escape(str(e))}[/bold red]")
                return 1
    elif opcoes.so_rss:
        ui.mostrar_regra("① Coleta · feeds RSS oficiais (--so-rss)")
        emails = buscar_edicoes_faltantes_na_web(
            [],
            config.RESULTADOS_DIR,
            opcoes.grupos,
            forcar_pares=True,
            forcar=bool(getattr(opcoes, "forcar", False) or getattr(opcoes, "ignorar_grade", False)),
            so_rss=True,
            standby_rss=rss_standby,
            programas_permitidos=permitidos_web,
        )
    else:
        ui.mostrar_regra("① Coleta · e-mails não lidos no Gmail")
        emails = buscar_emails(gmail_service)
        logger.info(f"[bold]📬 {len(emails)} e-mail(s) não lido(s) encontrado(s)[/bold]")
        if opcoes.verificar_web and config.VERIFICAR_FONTES_WEB:
            ui.mostrar_regra("② Dupla verificação paralela · sites e feeds RSS oficiais")
            emails.extend(
                buscar_edicoes_faltantes_na_web(
                    emails,
                    config.RESULTADOS_DIR,
                    opcoes.grupos,
                    forcar_pares=opcoes.forcar_pares,
                    forcar=bool(getattr(opcoes, "forcar", False) or getattr(opcoes, "ignorar_grade", False)),
                    standby_rss=rss_standby,
                    programas_permitidos=permitidos_web,
                )
            )

    if not emails:
        if rss_standby:
            ui.mostrar_renderable(_painel_standby([], rss_standby=rss_standby))
        else:
            ui.mostrar_renderable(
                Panel(
                    "[yellow]Nada para processar agora: nenhum e-mail novo e todas as fontes em dia.[/yellow]",
                    border_style="yellow",
                    expand=False,
                ),
                fallback_texto="Nada para processar agora: nenhum e-mail novo e todas as fontes em dia.",
            )
        _sincronizar_memoria_pos_execucao(opcoes, ui=ui)
        return 0

    try:
        extrator = Extrator(ia_padrao=opcoes.ia or None)
    except ValueError as e:
        logger.error(f"[bold red]Erro de configuração da IA:[/bold red] {escape(str(e))}")
        return 1
    pipeline = Pipeline(opcoes, extrator, drive_service, gmail_service, ui=ui)
    ui.mostrar_regra("③ Planejamento · agrupando por programa e numerando edições")
    configs = pipeline.preparar_grupos(emails)
    if pipeline.em_standby or rss_standby:
        ui.mostrar_renderable(_painel_standby(pipeline.em_standby, rss_standby=rss_standby))
    if pipeline.emails_outro_turno:
        msg_outro_ui = formatar_aviso_emails_outro_turno(pipeline.emails_outro_turno, label=config.GMAIL_LABEL)
        ui.mostrar_renderable(
            painel_emails_outro_turno(pipeline.emails_outro_turno, label=config.GMAIL_LABEL),
            fallback_texto=msg_outro_ui,
        )
    if pipeline.ignorados_grade:
        resumo_ig = ", ".join(f"{t} ({m})" for t, m in pipeline.ignorados_grade)
        ui.mostrar_evento(f"Ignorados pela grade/duplicata: {resumo_ig}", nivel="info")
    if not configs:
        if not pipeline.em_standby and not rss_standby and not pipeline.ignorados_grade:
            logger.info("[yellow]Nenhum grupo corresponde aos filtros informados.[/yellow]")
        _sincronizar_memoria_pos_execucao(opcoes, ui=ui)
        return 0
    ui.mostrar_renderable(_tabela_plano(configs))

    resultados = pipeline.executar(configs)

    total = time.time() - inicio
    ui.mostrar_regra("⑤ Resumo")
    ui.mostrar_resumo_final(resultados, total)
    log_arquivo.info("Resumo: " + " | ".join(r.mensagem for r in resultados) + f" | tempo total {total:.0f}s")
    try:
        diag_saude = diagnosticar_saude()
        ui.mostrar_alertas_saude(diag_saude)
    except Exception:
        pass
    _sincronizar_memoria_pos_execucao(opcoes, ui=ui)
    if any(r.tem_aviso for r in resultados):
        ui.mostrar_evento("Há avisos na dupla verificação/QA: vale revisar antes de gerar o podcast.", nivel="aviso")

    codigo_saida = 0 if all(r.status != "erro" for r in resultados) else 2
    if config.NOTIFICAR_SOM and not opcoes.sem_som and not opcoes.dry_run and opcoes.interativo:
        tocar_sinal_conclusao(sucesso=(codigo_saida == 0))
    try:
        notificar_conclusao_rodada(resultados, total, opcoes=opcoes)
    except Exception:
        pass
    return codigo_saida


def interativo_disponivel():
    return sys.stdin.isatty()
