# -*- coding: utf-8 -*-
"""Geração local automática e validação determinística de Título + Descrição HTML do Spotify (v7.2-alpha).

Roda no pós-extração sobre o `.md` final já higienizado usando os prompts oficiais
(`prompts/spotify_pt_br_universal.md` e `prompts/spotify_en_the_out_of_order_dispatch.md`)
e modelos leves (`gemini-helium` -> `flash-lite`), gravando em `temp_prompts/<Programa> #<N>.spotify.txt`
(ou `temp_prompts/_dry_run/` em `--dry-run`) em modo 100% fail-open.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import config
from .log import escape, log_detalhe, logger

_RE_CERCA_EXTERNA_4 = re.compile(r"````(?:text|markdown|md)?\s*\r?\n(.*?)\r?\n````\s*$", re.S | re.I)
_RE_BLOCO_TEXT = re.compile(r"```text[ \t]*\r?\n(.*?)\r?\n```", re.S | re.I)
_RE_BLOCO_HTML = re.compile(r"```html[ \t]*\r?\n(.*?)\r?\n```", re.S | re.I)
_RE_QUALQUER_TAG_HTML = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9]*)\b([^>]*)>")
_RE_HREF_VALIDO = re.compile(r"""^\s+href=(?:"https?://[^"\s<>]+"|'https?://[^'\s<>]+')\s*$""", re.I)
_RE_CIFRAO_ESCAPADO = re.compile(r"\\\$")
_RE_DESESCAPAR_CIFRAO_MD = re.compile(r"((?:R|US|CA|AU|NZ|HK|MX|C|A)?)\s*\\\$")
_RE_CITACAO_NOTEBOOKLM = re.compile(r"\[\d+(?:\s*,\s*\d+)*\]|\(\d+\)")
_RE_EMOJI = re.compile(
    "["
    "\U0001F1E0-\U0001FAFF"
    "\u2300-\u23FF"
    "\u2600-\u27BF"
    "\u2B50\u2B55\uFE0F\u200D"
    "]+",
    flags=re.UNICODE,
)
_RE_LISTA_LINHA = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)", re.M)
_RE_LISTA_DENTRO_P = re.compile(r"<p>\s*(?:[-*•]\s+|\d+[.)]\s+)", re.I)


def desescapar_cifroes_markdown_entrada(md_texto: str) -> str:
    """Converte `R\\$`/`US\\$`/`CA\\$`/`\\$` de volta para `$` apenas na cópia enviada ao modelo do Spotify.

    Por quê: o `.md` final em disco escapa `\\$` para evitar renderização KaTeX no NotebookLM,
    mas o copy do Spotify proíbe barras invertidas antes de cifrões.
    """
    if not md_texto:
        return ""
    return _RE_CIFRAO_ESCAPADO.sub("$", str(md_texto))


def carregar_prompt_spotify(idioma: str = "pt", base_dir: Path | str | None = None) -> str:
    """Lê o prompt oficial do Spotify (PT-BR ou EN-CA) removendo apenas a cerca externa de 4 crases."""
    raiz = Path(base_dir) if base_dir is not None else Path(config.BASE_DIR)
    eh_en = str(idioma or "pt").strip().lower().startswith("en")
    rel = (
        getattr(config, "SPOTIFY_COPY_PROMPT_EN", "prompts/spotify_en_the_out_of_order_dispatch.md")
        if eh_en
        else getattr(config, "SPOTIFY_COPY_PROMPT_PT", "prompts/spotify_pt_br_universal.md")
    )
    arq = Path(rel) if Path(rel).is_absolute() else (raiz / rel)
    bruto = arq.read_text(encoding="utf-8").strip()
    m4 = _RE_CERCA_EXTERNA_4.search(bruto)
    if m4:
        return m4.group(1).strip()
    # Fallback defensivo caso o arquivo seja salvo sem cerca externa de 4 crases.
    linhas = bruto.splitlines()
    if linhas and linhas[0].lstrip().startswith("# "):
        return "\n".join(linhas[1:]).strip()
    return bruto


def extrair_blocos_spotify(resposta_bruta: str) -> tuple[str | None, str | None]:
    """Extrai estritamente os blocos cercados `text` (Título) e `html` (Descrição)."""
    txt = str(resposta_bruta or "").strip()
    if not txt:
        return None, None
    # Se o modelo envolver a resposta inteira em ````text ... ````, desembrulha antes de extrair.
    m4 = _RE_CERCA_EXTERNA_4.match(txt)
    if m4:
        txt = m4.group(1).strip()
    m_txt = _RE_BLOCO_TEXT.search(txt)
    m_html = _RE_BLOCO_HTML.search(txt)
    bloco_text = m_txt.group(1).strip() if m_txt else None
    bloco_html = m_html.group(1).strip() if m_html else None
    return bloco_text, bloco_html


def _validar_tags_html_permitidas(html_desc: str) -> list[str]:
    """Garante que o bloco HTML use exclusivamente `<p>...</p>` e `<a href="https://...">...</a>`."""
    erros: list[str] = []
    pilha_p = 0
    pilha_a = 0

    for m in _RE_QUALQUER_TAG_HTML.finditer(html_desc):
        fechamento = bool(m.group(1))
        nome_tag = m.group(2).lower()
        atributos = m.group(3) or ""
        if nome_tag == "p":
            if atributos.strip():
                erros.append("tag_<p>_com_atributos_proibidos")
            if fechamento:
                pilha_p -= 1
                if pilha_p < 0:
                    erros.append("fechamento_</p>_desbalanceado")
                    pilha_p = 0
            else:
                if pilha_p > 0:
                    erros.append("tag_<p>_aninhada")
                pilha_p += 1
        elif nome_tag == "a":
            if fechamento:
                pilha_a -= 1
                if pilha_a < 0:
                    erros.append("fechamento_</a>_desbalanceado")
                    pilha_a = 0
            else:
                if pilha_p == 0:
                    erros.append("link_<a>_fora_de_<p>")
                if not _RE_HREF_VALIDO.match(atributos):
                    erros.append("link_<a>_sem_href_http_valido")
                pilha_a += 1
        else:
            erros.append(f"tag_html_proibida:<{nome_tag}>")

    if pilha_p != 0:
        erros.append("tag_<p>_nao_fechada")
    if pilha_a != 0:
        erros.append("tag_<a>_nao_fechada")

    # Verifica se não há texto solto fora dos blocos `<p>...</p>`.
    fora_de_p = re.sub(r"<p>[\s\S]*?</p>", "", html_desc, flags=re.I).strip()
    if fora_de_p:
        erros.append("texto_fora_de_<p>")

    qtd_p = len(re.findall(r"<p>[\s\S]*?</p>", html_desc, flags=re.I))
    if qtd_p < 1:
        erros.append("html_sem_paragrafo_<p>")

    return list(dict.fromkeys(erros))


def validar_saida_spotify(
    resposta_bruta: str,
    *,
    max_chars_titulo: int = 95,
) -> dict[str, Any]:
    """Valida deterministicamente os 2 blocos (`text` + `html`) do copy do Spotify."""
    erros: list[str] = []
    titulo_raw, html_raw = extrair_blocos_spotify(resposta_bruta)

    if not titulo_raw:
        erros.append("bloco_text_ausente")
    if not html_raw:
        erros.append("bloco_html_ausente")
    if erros:
        return {"ok": False, "titulo": titulo_raw or "", "html": html_raw or "", "erros": erros}

    assert titulo_raw is not None and html_raw is not None
    linhas_tit = [ln.strip() for ln in titulo_raw.splitlines() if ln.strip()]
    if len(linhas_tit) != 1:
        erros.append("titulo_multilinha")
    titulo = " ".join(linhas_tit).strip()

    teto = max(20, int(max_chars_titulo or 95))
    if len(titulo) > teto:
        erros.append(f"titulo_acima_{teto}_chars({len(titulo)})")
    if _RE_QUALQUER_TAG_HTML.search(titulo) or "<" in titulo or ">" in titulo:
        erros.append("titulo_com_tag_html")

    html_desc = html_raw.strip()
    erros.extend(_validar_tags_html_permitidas(html_desc))

    combinado = f"{titulo}\n{html_desc}"
    if _RE_CIFRAO_ESCAPADO.search(combinado):
        erros.append("cifrao_escapado_detectado")
    if _RE_EMOJI.search(combinado):
        erros.append("emoji_detectado")
    if _RE_CITACAO_NOTEBOOKLM.search(combinado):
        erros.append("citacao_numerica_detectada")
    if (
        _RE_LISTA_LINHA.search(html_desc)
        or _RE_LISTA_DENTRO_P.search(html_desc)
        or "*" in html_desc
    ):
        erros.append("lista_ou_markdown_no_html")

    erros_unicos = list(dict.fromkeys(erros))
    return {
        "ok": len(erros_unicos) == 0,
        "titulo": titulo,
        "html": html_desc,
        "erros": erros_unicos,
    }


def formatar_arquivo_spotify(titulo: str, html_desc: str) -> str:
    """Formata o arquivo `.spotify.txt` com Título puro e Descrição HTML separados e prontos para colar."""
    return (
        "=== TÍTULO SPOTIFY ===\n"
        f"{titulo.strip()}\n\n"
        "=== DESCRIÇÃO HTML SPOTIFY ===\n"
        f"{html_desc.strip()}\n"
    )


def _montar_instrucao_retry_spotify(erros: list[str], resposta_anterior: str, max_chars_titulo: int) -> str:
    resumo_erros = ", ".join(erros)
    amostra = str(resposta_anterior or "").strip()[:1200]
    return (
        "\n\n<correcao_obrigatoria>\n"
        f"Sua tentativa anterior REPROVOU na validação determinística pelos motivos: {resumo_erros}.\n"
        "Corrija TODOS os pontos abaixo mantendo 100% dos fatos reais da fonte:\n"
        f"- Devolva EXATAMENTE 2 blocos cercados: ```text (1 linha pura <= {int(max_chars_titulo)} caracteres, sem HTML) e ```html.\n"
        "- No bloco ```html, use EXCLUSIVAMENTE tags `<p>...</p>` e `<a href=\"https://...\">...</a>` (zero `<b>`, `<i>`, `<br>`, `<ul>`, `<li>`, `*` ou texto fora de `<p>`).\n"
        "- ZERO cifrão escapado (`\\$`), ZERO emojis, ZERO listas e ZERO citações (`[1]`, `(1)`).\n"
        f"Tentativa anterior:\n{amostra}\n"
        "</correcao_obrigatoria>"
    )


def gerar_e_salvar_copy_spotify(
    md_texto: str,
    *,
    programa: str,
    nome_arquivo_md: str,
    pasta_saida: Path | str,
    idioma: str = "pt",
    gerenciador_gemini: Any = None,
    chamador_llm: Any = None,
    base_dir: Path | str | None = None,
    sufixo: str | None = None,
    max_retries: int | None = None,
    max_chars_titulo: int | None = None,
    modelos: list[str] | None = None,
    timeout_s: int | None = None,
) -> dict[str, Any]:
    """Gera, valida (com até 1 retry corretivo) e grava o copy do Spotify de forma 100% fail-open."""
    resultado: dict[str, Any] = {
        "sucesso": False,
        "caminho": "",
        "titulo": "",
        "html": "",
        "modelo": "",
        "tentativas": 0,
        "erros": [],
    }
    if not (md_texto or "").strip():
        return resultado

    tem_chamador = callable(chamador_llm)
    tem_gemini = gerenciador_gemini is not None and hasattr(gerenciador_gemini, "gerar_texto_leve")
    if not tem_chamador and not tem_gemini:
        return resultado

    try:
        eh_en = str(idioma or "pt").strip().lower().startswith("en") or "out of order dispatch" in str(programa or "").lower()
        idioma_ef = "en" if eh_en else "pt"
        prompt_base = carregar_prompt_spotify(idioma=idioma_ef, base_dir=base_dir)
        md_limpo = desescapar_cifroes_markdown_entrada(md_texto)

        teto_tit = int(
            max_chars_titulo
            if max_chars_titulo is not None
            else (
                getattr(config, "SPOTIFY_COPY_MAX_TITULO_EN", 95)
                if eh_en
                else getattr(config, "SPOTIFY_COPY_MAX_TITULO_PT", 95)
            )
        )
        retries = int(
            getattr(config, "SPOTIFY_COPY_MAX_RETRIES", 1)
            if max_retries is None
            else max(0, int(max_retries))
        )
        lista_modelos = list(
            modelos
            if modelos is not None
            else (getattr(config, "SPOTIFY_COPY_MODELOS", None) or ["gemini-helium", "gemini-3.5-flash-lite"])
        )
        timeout_ef = int(
            timeout_s
            if timeout_s is not None
            else getattr(config, "SPOTIFY_COPY_TIMEOUT", 25)
        )
        temp_ef = float(getattr(config, "SPOTIFY_COPY_TEMPERATURE", 0.3))

        prompt_atual = prompt_base
        ultima_resp = ""
        ultimos_erros: list[str] = []

        for tentativa in range(retries + 1):
            resultado["tentativas"] = tentativa + 1
            modelo_usado = ""
            if tem_chamador:
                bruto = chamador_llm(md_limpo, prompt_atual)
                if isinstance(bruto, tuple):
                    resp_txt = str(bruto[0] or "")
                    modelo_usado = str(bruto[1] or "mock")
                else:
                    resp_txt = str(bruto or "")
                    modelo_usado = "mock"
            else:
                resp_txt, modelo_usado = gerenciador_gemini.gerar_texto_leve(
                    md_limpo,
                    prompt_atual,
                    modelos=lista_modelos,
                    temperature=temp_ef,
                    timeout_override=timeout_ef,
                    rotulo_log=f"Copy Spotify ({programa})",
                )

            if modelo_usado:
                resultado["modelo"] = modelo_usado
            ultima_resp = resp_txt

            if not resp_txt.strip():
                ultimos_erros = ["resposta_vazia_llm"]
                break

            val = validar_saida_spotify(resp_txt, max_chars_titulo=teto_tit)
            if val["ok"]:
                sufixo_ef = (sufixo if sufixo is not None else getattr(config, "SPOTIFY_SAIDA_SUFIXO", ".spotify.txt")) or ".spotify.txt"
                pasta_p = Path(pasta_saida)
                pasta_p.mkdir(parents=True, exist_ok=True)
                stem_ed = Path(str(nome_arquivo_md or programa)).stem
                arq_destino = pasta_p / f"{stem_ed}{sufixo_ef}"
                conteudo_arq = formatar_arquivo_spotify(val["titulo"], val["html"])
                arq_destino.write_text(conteudo_arq, encoding="utf-8")

                resultado.update(
                    sucesso=True,
                    caminho=str(arq_destino),
                    titulo=val["titulo"],
                    html=val["html"],
                    erros=[],
                )
                log_detalhe.info(
                    f"[green]🎧 Copy Spotify salvo ({escape(modelo_usado or 'gemini')}):[/green] "
                    f"[bold]{escape(str(arq_destino))}[/bold]"
                )
                return resultado

            ultimos_erros = list(val["erros"])
            if tentativa < retries:
                log_detalhe.info(
                    f"[yellow]  ↻ Copy Spotify de '{escape(programa)}' reprovou na validação "
                    f"({escape(', '.join(ultimos_erros))}); executando 1 retry corretivo...[/yellow]"
                )
                prompt_atual = prompt_base + _montar_instrucao_retry_spotify(ultimos_erros, ultima_resp, teto_tit)

        resultado["erros"] = ultimos_erros
        logger.warning(
            f"[yellow]⚠ Copy Spotify ignorado para '{escape(programa)}' após {resultado['tentativas']} tentativa(s) "
            f"(motivos: {escape(', '.join(ultimos_erros) or 'falha na chamada LLM')}) — extração do .md preservada.[/yellow]"
        )
        return resultado
    except Exception as exc:
        resultado["erros"] = [str(exc)]
        logger.warning(
            f"[yellow]⚠ Falha não-bloqueante ao gerar copy do Spotify para '{escape(programa)}' "
            f"({escape(str(exc)[:140])}) — extração do .md preservada.[/yellow]"
        )
        return resultado
