"""Pós-produção automática local via FFmpeg para podcasts e Reels (v4.2, 100% offline).

Suporta duas origens de entrada:
- ``fila_edicao/``: processa automaticamente todas as mídias novas na pasta;
- ``Downloads`` (``--downloads``): lista takes novos de hoje para seleção interativa.

Grava saídas prontas em ``prontos_publicacao/podcasts/`` e ``prontos_publicacao/reels/``,
registrando hashes em ``pos_producao_processados.json`` (ignorado pelo Git) para evitar
reprocessamento duplicado. Zero chamadas de rede ou API.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import datetime
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from typing import Any

from . import config
from .log import escape

logger = logging.getLogger("EspelhoMagico")

EXTENSOES_PODCAST = {".m4a", ".mp3", ".wav"}
EXTENSOES_REEL = {".mp4", ".mov", ".mkv"}
EXTENSOES_TRILHA = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}
EXTENSOES_IMAGEM_CARD = {".png", ".jpg", ".jpeg", ".webp"}

MARGEM_CORTE_REEL_SEG = 0.4
DURACAO_CARD_FINAL_SEG = 2.5

# Mapa canônico dos 10 programas da rede para os arquivos em `assets/capas/<slug>.{png,jpg,jpeg,webp}`.
PROGRAMAS_SLUGS_CAPAS: dict[str, str] = {
    "Boletim Fora de Ordem": "boletim_fora_de_ordem",
    "Fechamento de Caixa": "fechamento_de_caixa",
    "Gol Contra": "gol_contra",
    "The Out of Order Dispatch": "the_out_of_order_dispatch",
    "Ata de Reunião": "ata_de_reuniao",
    "Alucinação Sintética": "alucinacao_sintetica",
    "Diagnóstico Sincero": "diagnostico_sincero",
    "Hackeando o Problema": "hackeando_o_problema",
    "Pipoca Vencida": "pipoca_vencida",
    "Controle Quebrado": "controle_quebrado",
}

_ALIASES_CURTOS_CAPAS: dict[str, tuple[str, ...]] = {
    "boletim_fora_de_ordem": ("boletim",),
    "fechamento_de_caixa": ("fechamento",),
    "gol_contra": ("gol",),
    "the_out_of_order_dispatch": ("dispatch",),
    "ata_de_reuniao": ("ata",),
    "alucinacao_sintetica": ("alucinacao",),
    "diagnostico_sincero": ("diagnostico",),
    "hackeando_o_problema": ("hackeando",),
    "pipoca_vencida": ("pipoca",),
    "controle_quebrado": ("controle",),
}

_ALIASES_DETECCAO_PROGRAMA_MIDIA: tuple[tuple[str, str], ...] = (
    ("boletim fora de ordem", "Boletim Fora de Ordem"),
    ("fechamento de caixa", "Fechamento de Caixa"),
    ("the out of order dispatch", "The Out of Order Dispatch"),
    ("out of order dispatch", "The Out of Order Dispatch"),
    ("hackeando o problema", "Hackeando o Problema"),
    ("alucinacao sintetica", "Alucinação Sintética"),
    ("diagnostico sincero", "Diagnóstico Sincero"),
    ("controle quebrado", "Controle Quebrado"),
    ("pipoca vencida", "Pipoca Vencida"),
    ("ata de reuniao", "Ata de Reunião"),
    ("ata da reuniao", "Ata de Reunião"),
    ("gol contra", "Gol Contra"),
    ("dispatch", "The Out of Order Dispatch"),
    ("boletim", "Boletim Fora de Ordem"),
    ("fechamento", "Fechamento de Caixa"),
    ("hackeando", "Hackeando o Problema"),
    ("alucinacao", "Alucinação Sintética"),
    ("diagnostico", "Diagnóstico Sincero"),
    ("pipoca", "Pipoca Vencida"),
    ("controle", "Controle Quebrado"),
)


def _norm_ascii_midia(texto: str) -> str:
    sem = "".join(
        ch for ch in unicodedata.normalize("NFKD", str(texto or "").lower())
        if not unicodedata.combining(ch)
    )
    sem = re.sub(r"[^a-z0-9#]+", " ", sem)
    return re.sub(r"\s+", " ", sem).strip()


def identificar_programa_e_edicao_midia(
    caminho: Path | str,
    titulo_metadado: str = "",
) -> tuple[str | None, int | None, str | None]:
    """Extrai `(nome_programa, numero_edicao, slug_capa)` do nome do arquivo de mídia ou metadado."""
    stem_raw = Path(caminho).stem
    # Remove sufixos comuns de pós-produção/exportação antes de buscar o número da edição.
    stem_limpo = re.sub(r"(?:[_\-\s]+(?:pronto|reel|reels|short|shorts|vertical|final|take\s*\d+))+$", "", stem_raw, flags=re.I)
    fontes_texto = [stem_limpo, stem_raw]
    if titulo_metadado:
        fontes_texto.append(str(titulo_metadado))

    programa_encontrado: str | None = None
    texto_match_usado = stem_limpo
    for cand_txt in fontes_texto:
        norm_c = _norm_ascii_midia(cand_txt)
        if not norm_c:
            continue
        for alias_n, nome_canon in _ALIASES_DETECCAO_PROGRAMA_MIDIA:
            if re.search(rf"(?<![a-z0-9]){re.escape(alias_n)}(?![a-z0-9])", norm_c):
                programa_encontrado = nome_canon
                texto_match_usado = cand_txt
                break
        if programa_encontrado:
            break

    if not programa_encontrado:
        return None, None, None

    slug = PROGRAMAS_SLUGS_CAPAS.get(programa_encontrado)
    numero_edicao: int | None = None

    # 1) Marcador explícito `#362`, `T3 #1`, `S2 #1`, `ed. 362`, `edição 362`, `ep 362`.
    for cand_txt in ([texto_match_usado] + fontes_texto):
        m_exp = re.search(r"(?:#|\bed(?:i[çc][ãa]o|\.?)\s*|\bep(?:is[óo]dio|\.?)\s*)(\d{1,4})\b", cand_txt, flags=re.I)
        if m_exp:
            val = int(m_exp.group(1))
            if val > 0:
                numero_edicao = val
                break

    # 2) Fallback: número isolado após o nome do programa (ex.: `gol_contra_t3_1.mp4`), ignorando tags T<N>/S<N> e anos/resoluções.
    if numero_edicao is None:
        sem_tag_temp = re.sub(r"\b[ts]\d{1,2}\b", " ", _norm_ascii_midia(texto_match_usado))
        nums_ignorar = {9, 16, 30, 60, 720, 1080, 1920, 264, 265}
        for m_num in re.finditer(r"\b(\d{1,4})\b", sem_tag_temp):
            val = int(m_num.group(1))
            if val in nums_ignorar or 2020 <= val <= 2035 or val == 0:
                continue
            numero_edicao = val
            break

    return programa_encontrado, numero_edicao, slug


def obter_titulo_metadado_midia(
    caminho: Path | str,
    ffprobe_bin: str = "ffprobe",
    run_fn=subprocess.run,
) -> str:
    """Lê tag opcional `format_tags=title` via ffprobe quando o nome do arquivo é genérico (fail-open)."""
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_entries",
        "format_tags=title",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(caminho),
    ]
    try:
        proc = run_fn(cmd, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout.strip().splitlines()[0].strip()
    except Exception:
        pass
    return ""


def sugerir_episodios_turno_para_midia(
    caminho_midia: Path | str,
    *,
    pasta_resultados: Path | str | None = None,
    pasta_prompts: Path | str | None = None,
    janela_horas: float | None = None,
) -> list[dict[str, Any]]:
    """Lista episódios (`.md`/`.prompt.txt`) gerados no turno/dia do vídeo ordenados por proximidade de horário.

    Por quê: o NotebookLM exporta vídeos curtos com nomes genéricos como `Video Overview.mp4`.
    Cruzamos os timestamps apenas para montar uma lista ordenada de sugestões para confirmação
    interativa explícita — nunca aplicando chute automático silencioso.
    """
    arq_midia = Path(caminho_midia)
    try:
        mtime_midia = float(arq_midia.stat().st_mtime)
    except Exception:
        mtime_midia = time.time()
    data_midia = datetime.date.fromtimestamp(mtime_midia)
    jan_seg = float(
        getattr(config, "POS_PRODUCAO_JANELA_SUGESTAO_HORAS", 18.0)
        if janela_horas is None
        else max(1.0, float(janela_horas))
    ) * 3600.0

    dir_md = Path(pasta_resultados) if pasta_resultados is not None else Path(config.RESULTADOS_DIR)
    dir_pr = Path(pasta_prompts) if pasta_prompts is not None else Path(config.TEMP_PROMPTS_DIR)
    suf_pr = (getattr(config, "PROMPT_SAIDA_SUFIXO", ".prompt.txt") or ".prompt.txt").lower()
    suf_sp = (getattr(config, "SPOTIFY_SAIDA_SUFIXO", ".spotify.txt") or ".spotify.txt").lower()

    por_chave: dict[tuple[str, int | None], dict[str, Any]] = {}

    def _coletar(pasta: Path, filtro_fn) -> None:
        if not pasta.is_dir():
            return
        try:
            itens = list(pasta.iterdir())
        except Exception:
            return
        for item in itens:
            if not item.is_file() or any(p.startswith("_dry_run") for p in item.parts):
                continue
            if not filtro_fn(item):
                continue
            try:
                mt = float(item.stat().st_mtime)
            except Exception:
                continue
            mesmo_dia = datetime.date.fromtimestamp(mt) == data_midia
            delta = abs(mtime_midia - mt)
            if not mesmo_dia and delta > jan_seg:
                continue

            nome_limpo = item.name
            for suf in (suf_pr, suf_sp, ".md"):
                if nome_limpo.lower().endswith(suf):
                    nome_limpo = nome_limpo[: -len(suf)]
                    break
            prog, ed, slug = identificar_programa_e_edicao_midia(nome_limpo)
            if not prog:
                continue
            chave = (prog, ed)
            atual = por_chave.get(chave)
            if atual is None or mt > atual["mtime"]:
                rotulo = f"{prog} #{ed}" if ed else prog
                por_chave[chave] = {
                    "programa": prog,
                    "edicao": ed,
                    "slug": slug,
                    "rotulo": rotulo,
                    "mtime": mt,
                    "delta_seg": abs(mtime_midia - mt),
                    "gerado_antes_do_video": mt <= (mtime_midia + 300.0),
                }

    _coletar(dir_md, lambda p: p.suffix.lower() == ".md")
    _coletar(dir_pr, lambda p: p.name.lower().endswith(suf_pr))

    candidatos = list(por_chave.values())
    candidatos.sort(
        key=lambda c: (
            0 if c["gerado_antes_do_video"] else 1,
            c["delta_seg"],
            c["programa"].lower(),
            -(c["edicao"] or 0),
        )
    )
    return candidatos


def resolver_identidades_reels_lote(
    arquivos: list[Path | str],
    *,
    interativo: bool = True,
    usar_card_final: bool | None = None,
    pasta_resultados: Path | str | None = None,
    pasta_prompts: Path | str | None = None,
    input_fn=input,
    output_fn=None,
    ffprobe_bin: str = "ffprobe",
    run_fn=subprocess.run,
) -> dict[str, tuple[str | None, int | None, str | None]]:
    """Resolve de antemão (antes do pool paralelo) a identidade dos Reels com nome genérico.

    Regras de segurança:
    - Nome explícito no arquivo/metadado (`Gol Contra #233.mp4`) -> usado diretamente sem perguntar.
    - Nome genérico (`Video Overview.mp4`) em `--sem-interacao` -> NUNCA chuta; loga aviso claro e pula end-card.
    - Nome genérico em modo interativo:
      * 1 único episódio no turno -> exibe como sugestão `[1]` pré-selecionada (`Enter`/`1`/`s` confirma; `0`/`n` pula).
      * 2+ episódios no turno (ambiguidade) -> exige confirmação explícita (`1`/`2`/.../`s` ou `'Programa #N'`);
        `Enter` vazio sem escolha explícita NÃO chuta e pula o end-card com aviso claro.
    """
    card_ativo = (
        bool(getattr(config, "REEL_CARD_FINAL_ATIVO", True))
        if usar_card_final is None
        else bool(usar_card_final)
    )
    resolvidos: dict[str, tuple[str | None, int | None, str | None]] = {}
    if not card_ativo:
        return resolvidos

    escrever = output_fn if callable(output_fn) else print

    for item in arquivos:
        arq = Path(item)
        if classificar_midia(arq) != "reel":
            continue
        chave_arq = str(arq.resolve())
        prog_det, ed_det, slug_det = identificar_programa_e_edicao_midia(arq)
        if not prog_det:
            tit_meta = obter_titulo_metadado_midia(arq, ffprobe_bin=ffprobe_bin, run_fn=run_fn)
            if tit_meta:
                prog_det, ed_det, slug_det = identificar_programa_e_edicao_midia(arq, titulo_metadado=tit_meta)
        if prog_det:
            resolvidos[chave_arq] = (prog_det, ed_det, slug_det)
            continue

        if not interativo:
            logger.warning(
                f"[yellow]⚠ [Pós-produção] Vídeo com nome genérico '{escape(arq.name)}' em modo --sem-interacao: "
                "identifique o programa no nome do arquivo (ex.: 'Programa #123.mp4') para aplicar o card final; "
                "pulando end-card.[/yellow]"
            )
            resolvidos[chave_arq] = (None, None, None)
            continue

        sugestoes = sugerir_episodios_turno_para_midia(
            arq,
            pasta_resultados=pasta_resultados,
            pasta_prompts=pasta_prompts,
        )
        try:
            hora_vid = datetime.datetime.fromtimestamp(arq.stat().st_mtime).strftime("%H:%M")
        except Exception:
            hora_vid = "hoje"

        escrever(f"Vídeo com nome genérico detectado: {arq.name} (modificado às {hora_vid})")
        if sugestoes:
            for idx_s, sug in enumerate(sugestoes, start=1):
                hora_ep = datetime.datetime.fromtimestamp(sug["mtime"]).strftime("%H:%M")
                tag_sug = " [sugestão pré-selecionada pelo horário]" if idx_s == 1 else ""
                escrever(f"  [{idx_s}] {sug['rotulo']} (gerado às {hora_ep}){tag_sug}")
            escrever("  [0] Pular card final neste vídeo")
            if len(sugestoes) == 1:
                prompt_in = f"Confirmar '{sugestoes[0]['rotulo']}' para o card final de '{arq.name}'? [Enter/1/s = confirmar | 0/n = pular | 'Programa #N']: "
            else:
                prompt_in = f"Mais de um episódio no turno — escolha [1-{len(sugestoes)}] para '{arq.name}' (ou 0/Enter para pular card): "
        else:
            prompt_in = (
                f"Nenhum .md/.prompt.txt recente encontrado para '{arq.name}'. "
                "Digite 'Programa #N' para o card final ou Enter para pular: "
            )

        try:
            resp = str(input_fn(prompt_in) or "").strip()
        except EOFError:
            logger.warning(
                f"[yellow]⚠ [Pós-produção] Sem confirmação interativa (EOF) para '{escape(arq.name)}' — "
                "pulando end-card para evitar capa errada.[/yellow]"
            )
            resolvidos[chave_arq] = (None, None, None)
            continue

        resp_low = resp.lower()
        if resp_low in {"0", "n", "nao", "não", "pular", "skip", "cancelar"}:
            logger.info(f"[dim]ℹ [Pós-produção] Card final pulado pelo usuário em '{escape(arq.name)}'.[/dim]")
            resolvidos[chave_arq] = (None, None, None)
            continue

        if resp_low in {"s", "sim", "y", "yes"} and sugestoes:
            esc = sugestoes[0]
            resolvidos[chave_arq] = (esc["programa"], esc["edicao"], esc["slug"])
            continue

        if not resp:
            if len(sugestoes) == 1:
                esc = sugestoes[0]
                resolvidos[chave_arq] = (esc["programa"], esc["edicao"], esc["slug"])
            elif len(sugestoes) >= 2:
                logger.warning(
                    f"[yellow]⚠ [Pós-produção] Ambiguidade sem confirmação para '{escape(arq.name)}' "
                    f"({len(sugestoes)} episódios no turno) — pulando end-card para evitar capa errada.[/yellow]"
                )
                resolvidos[chave_arq] = (None, None, None)
            else:
                logger.warning(
                    f"[yellow]⚠ [Pós-produção] Vídeo genérico '{escape(arq.name)}' sem identificação confirmada — "
                    "pulando end-card.[/yellow]"
                )
                resolvidos[chave_arq] = (None, None, None)
            continue

        if resp.isdigit():
            idx_num = int(resp)
            if 1 <= idx_num <= len(sugestoes):
                esc = sugestoes[idx_num - 1]
                resolvidos[chave_arq] = (esc["programa"], esc["edicao"], esc["slug"])
            else:
                logger.warning(
                    f"[yellow]⚠ [Pós-produção] Opção inválida '{escape(resp)}' para '{escape(arq.name)}' — pulando end-card.[/yellow]"
                )
                resolvidos[chave_arq] = (None, None, None)
            continue

        prog_man, ed_man, slug_man = identificar_programa_e_edicao_midia(resp)
        if prog_man:
            resolvidos[chave_arq] = (prog_man, ed_man, slug_man)
        else:
            logger.warning(
                f"[yellow]⚠ [Pós-produção] Programa não reconhecido em '{escape(resp)}' para '{escape(arq.name)}' — pulando end-card.[/yellow]"
            )
            resolvidos[chave_arq] = (None, None, None)

    return resolvidos


def buscar_capa_programa(slug: str | None, assets_dir: Path | str | None = None) -> Path | None:
    """Localiza `assets/capas/<slug>.{png,jpg,jpeg,webp}` (aceita underscore ou hífen)."""
    if not slug:
        return None
    base = Path(assets_dir) if assets_dir is not None else Path(config.ASSETS_DIR)
    capas_dir = base / "capas"
    if not capas_dir.exists():
        return None
    exts = (".png", ".jpg", ".jpeg", ".webp")
    slug_canon = slug.replace("-", "_")
    candidatos = list(dict.fromkeys((slug, slug.replace("_", "-"), slug_canon)))
    candidatos.extend(_ALIASES_CURTOS_CAPAS.get(slug_canon, ()))
    for variante in dict.fromkeys(candidatos):
        arq = _primeiro_arquivo_existente(capas_dir, variante, exts)
        if arq is not None:
            return arq
    # Fallback institucional opcional quando o usuário fornece a capa geral da rede (`central_do_caos.png` / `central.jpeg`).
    for variante_inst in ("central_do_caos", "central-do-caos", "central"):
        arq_inst = _primeiro_arquivo_existente(capas_dir, variante_inst, exts)
        if arq_inst is not None:
            return arq_inst
    return None


def _carregar_fonte_card(tamanho: int, negrito: bool = False):
    """Carrega fonte TrueType limpa (Windows/Linux/macOS) com fallback seguro no Pillow."""
    from PIL import ImageFont

    candidatas = (
        [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/calibrib.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if negrito
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/calibri.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for caminho_f in candidatas:
        if os.path.exists(caminho_f):
            try:
                return ImageFont.truetype(caminho_f, tamanho)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=tamanho)
    except TypeError:
        return ImageFont.load_default()


def gerar_imagem_card_final_reel(
    destino_png: Path | str,
    *,
    nome_programa: str,
    caminho_capa: Path | str,
    numero_edicao: int | None = None,
    largura: int = 1080,
    altura: int = 1920,
) -> Path:
    """Renderiza card final 9:16 (1080×1920) dark editorial com capa e terço inferior (`y >= 1280`) 100% livre."""
    from PIL import Image, ImageDraw, ImageFilter, ImageOps

    out_path = Path(destino_png)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # 1. Fundo dark editorial full-bleed em degradê vertical suave (#07090F -> #121A2B -> #06080D).
    grad_1d = Image.new("RGB", (1, altura))
    px = grad_1d.load()
    for y in range(altura):
        t = y / max(1, altura - 1)
        if t < 0.45:
            u = t / 0.45
            r = int(7 + (18 - 7) * u)
            g = int(9 + (26 - 9) * u)
            b = int(15 + (43 - 15) * u)
        else:
            u = (t - 0.45) / 0.55
            r = int(18 + (6 - 18) * u)
            g = int(26 + (8 - 26) * u)
            b = int(43 + (13 - 43) * u)
        px[0, y] = (r, g, b)
    canvas = grad_1d.resize((largura, altura), resample=Image.Resampling.BILINEAR).convert("RGBA")

    # Brilho ambiente sutil atrás da capa para destacar capas escuras sem criar caixa branca/bege.
    glow = Image.new("RGBA", (largura, altura), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow)
    g_draw.ellipse((150, 130, largura - 150, 910), fill=(29, 185, 84, 34))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=90))
    canvas = Image.alpha_composite(canvas, glow)

    # 2. Capa quadrada centralizada na metade superior/central (`y = 190..810`).
    tam_capa = 620
    x_capa = (largura - tam_capa) // 2
    y_capa = 190
    raio_capa = 36

    sombra = Image.new("RGBA", (largura, altura), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(sombra)
    s_draw.rounded_rectangle(
        (x_capa - 6, y_capa + 14, x_capa + tam_capa + 6, y_capa + tam_capa + 22),
        radius=raio_capa + 4,
        fill=(0, 0, 0, 155),
    )
    sombra = sombra.filter(ImageFilter.GaussianBlur(radius=24))
    canvas = Image.alpha_composite(canvas, sombra)

    with Image.open(caminho_capa) as img_raw:
        capa_rgb = ImageOps.fit(
            img_raw.convert("RGBA"),
            (tam_capa, tam_capa),
            method=Image.Resampling.LANCZOS,
        )
    mascara = Image.new("L", (tam_capa, tam_capa), 0)
    ImageDraw.Draw(mascara).rounded_rectangle((0, 0, tam_capa, tam_capa), radius=raio_capa, fill=255)
    canvas.paste(capa_rgb, (x_capa, y_capa), mascara)

    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(
        (x_capa, y_capa, x_capa + tam_capa, y_capa + tam_capa),
        radius=raio_capa,
        outline=(148, 163, 184, 72),
        width=2,
    )

    # 3. Tipografia limpa acima de `y = 1240` (terço inferior `y >= 1280` fica 100% livre para legendas do IG).
    titulo_txt = f"{nome_programa} #{numero_edicao}" if numero_edicao else str(nome_programa)
    titulo_upper = titulo_txt.strip().upper()
    margem_x = 84
    largura_util = largura - 2 * margem_x

    fonte_tit = _carregar_fonte_card(50, negrito=True)
    for tam_cand in (50, 46, 42, 38, 34):
        f_cand = _carregar_fonte_card(tam_cand, negrito=True)
        bbox = draw.textbbox((0, 0), titulo_upper, font=f_cand)
        if (bbox[2] - bbox[0]) <= largura_util:
            fonte_tit = f_cand
            linhas_titulo = [titulo_upper]
            break
    else:
        fonte_tit = _carregar_fonte_card(38, negrito=True)
        palavras = titulo_upper.split()
        meio = max(1, len(palavras) // 2)
        linhas_titulo = [" ".join(palavras[:meio]), " ".join(palavras[meio:])]

    y_cursor = 868
    for ln_t in linhas_titulo:
        bb_t = draw.textbbox((0, 0), ln_t, font=fonte_tit)
        w_t = bb_t[2] - bb_t[0]
        h_t = bb_t[3] - bb_t[1]
        draw.text(((largura - w_t) / 2, y_cursor), ln_t, font=fonte_tit, fill=(248, 250, 252, 255))
        y_cursor += h_t + 16

    sub_txt = "Central do Caos · Ouça no Spotify"
    fonte_sub = _carregar_fonte_card(33, negrito=False)
    bb_sub = draw.textbbox((0, 0), sub_txt, font=fonte_sub)
    w_sub = bb_sub[2] - bb_sub[0]
    h_sub = bb_sub[3] - bb_sub[1]
    y_sub = max(y_cursor + 18, 972)
    draw.text(((largura - w_sub) / 2, y_sub), sub_txt, font=fonte_sub, fill=(203, 213, 225, 245))

    cta_txt = "link na bio"
    fonte_cta = _carregar_fonte_card(30, negrito=True)
    bb_cta = draw.textbbox((0, 0), cta_txt, font=fonte_cta)
    w_cta = bb_cta[2] - bb_cta[0]
    h_cta = bb_cta[3] - bb_cta[1]
    pad_px, pad_py = 44, 18
    pill_w = w_cta + 2 * pad_px
    pill_h = h_cta + 2 * pad_py
    pill_x0 = (largura - pill_w) / 2
    pill_y0 = min(1130, y_sub + h_sub + 44)
    pill_x1 = pill_x0 + pill_w
    pill_y1 = pill_y0 + pill_h  # Termina <= 1215, preservando terço inferior >= 1280 100% livre.
    draw.rounded_rectangle(
        (pill_x0, pill_y0, pill_x1, pill_y1),
        radius=pill_h // 2,
        fill=(17, 24, 39, 235),
        outline=(29, 185, 84, 210),
        width=2,
    )
    draw.text(
        ((largura - w_cta) / 2, pill_y0 + pad_py - bb_cta[1] // 2),
        cta_txt,
        font=fonte_cta,
        fill=(240, 253, 244, 255),
    )

    canvas.convert("RGB").save(out_path, format="PNG", optimize=True)
    return out_path

_RE_SILENCE_START = re.compile(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)")
_RE_SILENCE_END = re.compile(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)")
_RE_FFMPEG_TIME = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")
_FILTRO_SILENCE_PODCAST = (
    "aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
    "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-55dB:start_silence=0.20,"
    "areverse,"
    "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-55dB:start_silence=0.28,"
    "areverse"
)


class ErroFFmpegAusente(RuntimeError):
    """Sinaliza ausência de ``ffmpeg`` ou ``ffprobe`` no PATH do sistema."""


def verificar_ffmpeg(which_fn=shutil.which) -> tuple[str, str]:
    """Valida se ``ffmpeg`` e ``ffprobe`` estão acessíveis no PATH."""
    ffmpeg_bin = which_fn("ffmpeg")
    ffprobe_bin = which_fn("ffprobe")
    if not ffmpeg_bin or not ffprobe_bin:
        faltantes = [n for n, v in (("ffmpeg", ffmpeg_bin), ("ffprobe", ffprobe_bin)) if not v]
        raise ErroFFmpegAusente(
            f"Ferramenta(s) ausente(s) no PATH: {', '.join(faltantes)}. "
            "Instale no Windows via PowerShell com `winget install Gyan.FFmpeg` "
            "e abra um novo terminal antes de rodar `--pos-producao`."
        )
    return str(ffmpeg_bin), str(ffprobe_bin)


def classificar_midia(caminho: Path | str) -> str | None:
    """Classifica um arquivo de mídia como ``'podcast'``, ``'reel'`` ou ``None``."""
    ext = Path(caminho).suffix.lower()
    if ext in EXTENSOES_PODCAST:
        return "podcast"
    if ext in EXTENSOES_REEL:
        return "reel"
    return None


def calcular_hash_arquivo(caminho: Path | str) -> str:
    """Calcula SHA-256 em blocos para controle idempotente de processados."""
    h = hashlib.sha256()
    with open(caminho, "rb") as fh:
        while True:
            bloco = fh.read(65536)
            if not bloco:
                break
            h.update(bloco)
    return h.hexdigest()


def _caminho_registro(caminho_registro: Path | str | None = None) -> Path:
    return Path(caminho_registro) if caminho_registro is not None else Path(config.POS_PRODUCAO_PROCESSADOS_PATH)


def carregar_processados(caminho_registro: Path | str | None = None) -> dict[str, Any]:
    """Carrega ``pos_producao_processados.json`` de forma somente-leitura e fail-open."""
    alvo = _caminho_registro(caminho_registro)
    base: dict[str, Any] = {"versao": 1, "arquivos": {}}
    try:
        if not alvo.exists():
            return base
        txt = alvo.read_text(encoding="utf-8")
        if not txt.strip():
            return base
        dados = json.loads(txt)
        if isinstance(dados, dict) and isinstance(dados.get("arquivos"), dict):
            base["arquivos"] = dict(dados["arquivos"])
        return base
    except Exception as exc:
        logger.debug(f"[Pós-produção] Falha ao ler '{alvo}' ({exc}); iniciando em memória.")
        return base


def salvar_processados(registro: dict[str, Any], caminho_registro: Path | str | None = None) -> bool:
    """Persiste ``pos_producao_processados.json`` atomicamente."""
    alvo = _caminho_registro(caminho_registro)
    try:
        alvo.parent.mkdir(parents=True, exist_ok=True)
        payload = {"versao": 1, "arquivos": dict(registro.get("arquivos") or {})}
        tmp = alvo.with_name(f"{alvo.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, alvo)
        return True
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Falha ao salvar controle de pós-produção ({escape(str(exc))}).[/yellow]")
        return False


def ja_foi_processado(
    caminho: Path | str,
    registro: dict[str, Any],
    hash_arquivo: str | None = None,
) -> bool:
    """Verifica se o arquivo já consta no histórico pelo hash SHA-256."""
    arq = Path(caminho)
    arquivos = registro.get("arquivos") or {}
    h = hash_arquivo or calcular_hash_arquivo(arq)
    if h in arquivos:
        return True
    # Compatibilidade caso chave tenha sido gravada com prefixo ou por nome+tamanho idêntico
    nome = arq.name
    try:
        tam = arq.stat().st_size
    except Exception:
        tam = None
    for info in arquivos.values():
        if isinstance(info, dict) and info.get("hash") == h:
            return True
        if tam is not None and isinstance(info, dict) and info.get("nome_origem") == nome and info.get("tamanho_bytes") == tam:
            return True
    return False


def registrar_processado(
    registro: dict[str, Any],
    caminho_origem: Path | str,
    caminho_saida: Path | str,
    tipo: str,
    hash_arquivo: str | None = None,
) -> dict[str, Any]:
    """Adiciona uma entrada ao registro em memória."""
    arq = Path(caminho_origem)
    h = hash_arquivo or calcular_hash_arquivo(arq)
    try:
        tam = arq.stat().st_size
    except Exception:
        tam = 0
    arquivos = registro.setdefault("arquivos", {})
    arquivos[h] = {
        "hash": h,
        "nome_origem": arq.name,
        "caminho_origem": str(arq),
        "caminho_saida": str(caminho_saida),
        "tipo": tipo,
        "tamanho_bytes": tam,
        "processado_em": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    }
    return registro


def listar_arquivos_fila(
    pasta_fila: Path | str | None = None,
    caminho_registro: Path | str | None = None,
    forcar: bool = False,
) -> tuple[list[Path], int]:
    """Retorna ``(arquivos_novos, qtd_ja_processados)`` encontrados em ``fila_edicao/``."""
    pasta = Path(pasta_fila) if pasta_fila is not None else Path(config.FILA_EDICAO_DIR)
    if not pasta.exists():
        return [], 0
    registro = {} if forcar else carregar_processados(caminho_registro)
    novos: list[Path] = []
    pulados = 0
    for item in sorted(pasta.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_file() or classificar_midia(item) is None:
            continue
        if not forcar and ja_foi_processado(item, registro):
            pulados += 1
            continue
        novos.append(item)
    return novos, pulados


def listar_arquivos_downloads_hoje(
    pasta_downloads: Path | str | None = None,
    caminho_registro: Path | str | None = None,
    hoje: datetime.date | None = None,
    forcar: bool = False,
) -> tuple[list[Path], int]:
    """Lista mídias suportadas modificadas hoje em ``Downloads`` ainda não processadas."""
    pasta = Path(pasta_downloads) if pasta_downloads is not None else Path(config.DOWNLOADS_DIR)
    if not pasta.exists():
        return [], 0
    data_ref = hoje or datetime.date.today()
    registro = {} if forcar else carregar_processados(caminho_registro)
    candidatos: list[tuple[float, Path]] = []
    pulados = 0
    for item in pasta.iterdir():
        if not item.is_file() or classificar_midia(item) is None:
            continue
        try:
            mtime = item.stat().st_mtime
            if datetime.date.fromtimestamp(mtime) != data_ref:
                continue
        except Exception:
            continue
        if not forcar and ja_foi_processado(item, registro):
            pulados += 1
            continue
        candidatos.append((mtime, item))
    candidatos.sort(key=lambda x: (-x[0], x[1].name.lower()))
    return [item for _, item in candidatos], pulados


def parsear_selecao_menu(resposta: str, total: int) -> list[int]:
    """Converte resposta tipo ``'1,3'``, ``'1-3'`` ou ``'todos'`` em índices 0-based."""
    txt = (resposta or "").strip().lower()
    if not txt or total <= 0 or txt in {"n", "nao", "não", "sair", "q", "cancelar", "0"}:
        return []
    if txt in {"todos", "todas", "all", "*"}:
        return list(range(total))

    escolhidos: list[int] = []
    vistos: set[int] = set()
    for parte in re.split(r"[\s,;]+", txt):
        if not parte:
            continue
        m_int = re.match(r"^(\d+)\s*-\s*(\d+)$", parte)
        if m_int:
            ini, fim = int(m_int.group(1)), int(m_int.group(2))
            if ini > fim:
                ini, fim = fim, ini
            for num in range(ini, fim + 1):
                if 1 <= num <= total and (num - 1) not in vistos:
                    vistos.add(num - 1)
                    escolhidos.append(num - 1)
            continue
        if parte.isdigit():
            num = int(parte)
            if 1 <= num <= total and (num - 1) not in vistos:
                vistos.add(num - 1)
                escolhidos.append(num - 1)
    return escolhidos


def _primeiro_arquivo_existente(pasta: Path, stem: str, extensoes: tuple[str, ...]) -> Path | None:
    for ext in extensoes:
        cand = pasta / f"{stem}{ext}"
        if cand.exists() and cand.is_file():
            return cand
    return None


def _listar_trilhas_pasta(trilhas_dir: Path) -> list[Path]:
    if not trilhas_dir.exists():
        return []
    return [
        arq
        for arq in sorted(trilhas_dir.rglob("*"), key=lambda p: str(p).lower())
        if arq.is_file() and arq.suffix.lower() in EXTENSOES_TRILHA
    ]


def descobrir_assets(assets_dir: Path | str | None = None) -> dict[str, Any]:
    """Mapeia vinhetas, capas por programa, card final e trilhas opcionais dentro de ``assets/``."""
    base = Path(assets_dir) if assets_dir is not None else Path(config.ASSETS_DIR)
    vinhetas_dir = base / "vinhetas"
    capas_dir = base / "capas"

    abertura = _primeiro_arquivo_existente(vinhetas_dir, "abertura", (".mp3", ".wav", ".m4a")) if vinhetas_dir.exists() else None
    fecho = _primeiro_arquivo_existente(vinhetas_dir, "fecho", (".mp3", ".wav", ".m4a")) if vinhetas_dir.exists() else None
    trilha_card_final = (
        _primeiro_arquivo_existente(vinhetas_dir, "card_final", (".mp3", ".wav", ".m4a"))
        if vinhetas_dir.exists()
        else None
    )
    card_final = (
        _primeiro_arquivo_existente(base, "card_final", (".mp4", ".mov", ".png", ".jpg", ".jpeg", ".webp"))
        if base.exists()
        else None
    )
    capas_por_slug: dict[str, Path] = {}
    if capas_dir.exists():
        for slug in PROGRAMAS_SLUGS_CAPAS.values():
            arq_c = buscar_capa_programa(slug, assets_dir=base)
            if arq_c is not None:
                capas_por_slug[slug] = arq_c

    trilhas = _listar_trilhas_pasta(base / "trilhas")
    trilhas_podcast = _listar_trilhas_pasta(base / "trilhas_podcast")

    return {
        "assets_dir": base,
        "vinheta_abertura": abertura,
        "vinheta_fecho": fecho,
        "trilha_card_final": trilha_card_final,
        "card_final": card_final,
        "capas_por_slug": capas_por_slug,
        "trilhas": trilhas,
        "trilhas_podcast": trilhas_podcast,
    }


def _selecionar_trilha_da_lista(
    trilhas: list[Path],
    pasta_raiz_nome: str,
    nome_arquivo: str = "",
    rng: random.Random | None = None,
) -> Path | None:
    if not trilhas:
        return None
    nome_low = re.sub(r"[^a-z0-9]+", " ", (nome_arquivo or "").lower()).strip()
    preferidas = []
    for t in trilhas:
        pasta_pai = re.sub(r"[^a-z0-9]+", " ", t.parent.name.lower()).strip()
        if pasta_pai and pasta_pai != pasta_raiz_nome and pasta_pai in nome_low:
            preferidas.append(t)
    pool = preferidas or trilhas
    ger = rng or random.Random()
    return ger.choice(pool)


def selecionar_trilha_aleatoria(
    assets_dir: Path | str | None = None,
    nome_arquivo: str = "",
    rng: random.Random | None = None,
) -> Path | None:
    """Seleciona 1 trilha aleatória em ``assets/trilhas/``, priorizando subpasta correspondente ao programa."""
    info = descobrir_assets(assets_dir)
    return _selecionar_trilha_da_lista(list(info["trilhas"]), "trilhas", nome_arquivo=nome_arquivo, rng=rng)


def selecionar_trilha_podcast_aleatoria(
    assets_dir: Path | str | None = None,
    nome_arquivo: str = "",
    rng: random.Random | None = None,
) -> Path | None:
    """Seleciona 1 trilha aleatória opcional em ``assets/trilhas_podcast/`` para fundo sutil de podcast."""
    info = descobrir_assets(assets_dir)
    return _selecionar_trilha_da_lista(
        list(info["trilhas_podcast"]),
        "trilhas podcast",
        nome_arquivo=nome_arquivo,
        rng=rng,
    )


def parsear_loudnorm_json(stderr: str) -> dict[str, str] | None:
    """Extrai os parâmetros medidos do JSON impresso pelo filtro `loudnorm=...:print_format=json`."""
    txt = stderr or ""
    if not txt.strip():
        return None
    for m in reversed(list(re.finditer(r"\{[^{}]*\"input_i\"[^{}]*\}", txt, re.S))):
        try:
            dados = json.loads(m.group(0))
        except Exception:
            continue
        if not isinstance(dados, dict):
            continue
        chaves_req = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
        if any(k not in dados for k in chaves_req):
            continue
        try:
            vals = {k: float(dados[k]) for k in chaves_req}
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in vals.values()):
            continue
        return {
            "measured_I": f"{vals['input_i']:.2f}",
            "measured_TP": f"{vals['input_tp']:.2f}",
            "measured_LRA": f"{vals['input_lra']:.2f}",
            "measured_thresh": f"{vals['input_thresh']:.2f}",
            "offset": f"{vals['target_offset']:.2f}",
        }
    return None


def parsear_duracao_stderr_ffmpeg(stderr: str) -> float | None:
    """Extrai a duração final processada (em segundos) a partir do último `time=HH:MM:SS.xx` do FFmpeg."""
    matches = list(_RE_FFMPEG_TIME.finditer(stderr or ""))
    if not matches:
        return None
    ultimo = matches[-1]
    try:
        total = int(ultimo.group(1)) * 3600 + int(ultimo.group(2)) * 60 + float(ultimo.group(3))
        return round(total, 3) if total > 0 else None
    except Exception:
        return None


def montar_filtro_loudnorm(medicao: dict[str, str] | None = None) -> str:
    """Retorna filtro `loudnorm` linear (2-pass) quando houver medição válida, ou fallback single-pass."""
    if medicao and all(k in medicao for k in ("measured_I", "measured_TP", "measured_LRA", "measured_thresh", "offset")):
        return (
            "loudnorm=I=-16:TP=-1.5:LRA=11:"
            f"measured_I={medicao['measured_I']}:"
            f"measured_TP={medicao['measured_TP']}:"
            f"measured_LRA={medicao['measured_LRA']}:"
            f"measured_thresh={medicao['measured_thresh']}:"
            f"offset={medicao['offset']}:"
            "linear=true:print_format=summary"
        )
    return "loudnorm=I=-16:TP=-1.5:LRA=11"


def medir_loudnorm_arquivo(
    caminho: Path | str,
    filtro_previo: str = "",
    ffmpeg_bin: str = "ffmpeg",
    run_fn=subprocess.run,
) -> tuple[dict[str, str] | None, float | None]:
    """Executa a 1ª passagem `loudnorm` e devolve `(medicao_json, duracao_pos_filtro_seg)` (fail-open)."""
    filtro_medicao = (
        f"{filtro_previo},loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json"
        if filtro_previo
        else "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json"
    )
    cmd = [ffmpeg_bin, "-i", str(caminho), "-vn", "-af", filtro_medicao, "-f", "null", "-"]
    try:
        proc = run_fn(cmd, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
        stderr = getattr(proc, "stderr", "") or ""
        dur_pos = parsear_duracao_stderr_ffmpeg(stderr)
        if getattr(proc, "returncode", 1) != 0:
            logger.warning(
                f"[yellow]⚠ [Pós-produção] 1ª passagem loudnorm falhou em '{escape(Path(caminho).name)}' "
                "(fallback para single-pass).[/yellow]"
            )
            return None, dur_pos
        medicao = parsear_loudnorm_json(stderr)
        if medicao is None:
            logger.warning(
                f"[yellow]⚠ [Pós-produção] JSON do loudnorm ausente/inválido em '{escape(Path(caminho).name)}' "
                "(fallback para single-pass).[/yellow]"
            )
        return medicao, dur_pos
    except Exception as exc:
        logger.warning(
            f"[yellow]⚠ [Pós-produção] Erro ao medir loudnorm em '{escape(Path(caminho).name)}' "
            f"({escape(str(exc))}; fallback single-pass).[/yellow]"
        )
        return None, None


def _caminho_temp_midia(destino: Path) -> Path:
    return destino.with_name(f".{destino.stem}.{os.getpid()}.{threading.get_ident()}.tmp{destino.suffix}")


def _mover_arquivo_com_retry(
    origem_tmp: Path,
    destino: Path,
    tentativas: int = 5,
    atraso_seg: float = 0.35,
    sleep_fn=time.sleep,
    replace_fn=os.replace,
) -> None:
    """Move arquivo temporário para o destino final com retry curto para PermissionError (OneDrive/player)."""
    n_tent = max(1, int(tentativas))
    for tentativa in range(1, n_tent + 1):
        try:
            replace_fn(origem_tmp, destino)
            return
        except PermissionError:
            if tentativa >= n_tent:
                try:
                    origem_tmp.unlink(missing_ok=True)
                except Exception:
                    pass
                raise
            logger.warning(
                f"[yellow]⚠ [Pós-produção] Arquivo '{escape(destino.name)}' bloqueado (tentativa {tentativa}/{n_tent}); "
                f"tentando mover novamente em {atraso_seg * tentativa:.1f}s...[/yellow]"
            )
            sleep_fn(atraso_seg * tentativa)
        except Exception:
            try:
                origem_tmp.unlink(missing_ok=True)
            except Exception:
                pass
            raise


def montar_comando_podcast(
    origem: Path | str,
    destino: Path | str,
    vinheta_abertura: Path | str | None = None,
    vinheta_fecho: Path | str | None = None,
    trilha_podcast: Path | str | None = None,
    volume_trilha_db: str | None = None,
    duracao_podcast: float | None = None,
    medicao_loudnorm: dict[str, str] | None = None,
    medicao_loudnorm_trilha: dict[str, str] | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Monta comando FFmpeg de podcast com margem conservadora nas pontas, loudnorm (2-pass ou fallback) e extras opcionais."""
    filtro_loud_voz = montar_filtro_loudnorm(medicao_loudnorm)
    filtro_loud_trilha = montar_filtro_loudnorm(medicao_loudnorm_trilha)
    filtro_voz = f"{_FILTRO_SILENCE_PODCAST},{filtro_loud_voz}"
    if not vinheta_abertura and not vinheta_fecho and not trilha_podcast:
        return [
            ffmpeg_bin,
            "-y",
            "-i",
            str(origem),
            "-vn",
            "-af",
            filtro_voz,
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(destino),
        ]

    cmd = [ffmpeg_bin, "-y"]
    partes_filter = []
    labels_concat = []
    idx = 0

    if vinheta_abertura:
        cmd.extend(["-i", str(vinheta_abertura)])
        partes_filter.append(
            f"[{idx}:a]aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
            "loudnorm=I=-16:TP=-1.5:LRA=11,afade=t=in:st=0:d=0.15[va]"
        )
        labels_concat.append("[va]")
        idx += 1

    idx_voz = idx
    cmd.extend(["-i", str(origem)])
    idx += 1

    if trilha_podcast:
        idx_trilha = idx
        cmd.extend(["-stream_loop", "-1", "-i", str(trilha_podcast)])
        idx += 1
        vol_db = (volume_trilha_db or config.PODCAST_TRILHA_VOLUME_DB or "-27dB").strip()
        partes_filter.append(f"[{idx_voz}:a]{filtro_voz},asplit=2[voice][voice_sc]")
        fade_out_trilha = ""
        trim_trilha = ""
        if duracao_podcast and duracao_podcast > 2.5:
            dur_tr = round(float(duracao_podcast), 3)
            st_out = max(0.0, round(dur_tr - 2.0, 3))
            trim_trilha = f"atrim=0:{dur_tr:.3f},asetpts=PTS-STARTPTS,"
            fade_out_trilha = f",afade=t=out:st={st_out:.3f}:d=2.0"
        partes_filter.append(
            f"[{idx_trilha}:a]{trim_trilha}aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
            f"{filtro_loud_trilha},volume={vol_db},afade=t=in:st=0:d=1.5{fade_out_trilha}[bg_base]"
        )
        partes_filter.append(
            "[bg_base][voice_sc]sidechaincompress=threshold=0.04:ratio=2.5:attack=40:release=350:makeup=1[bg_duck]"
        )
        partes_filter.append(
            "[voice][bg_duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
            "aformat=sample_rates=44100:channel_layouts=stereo[vp]"
        )
    else:
        partes_filter.append(f"[{idx_voz}:a]{filtro_voz}[vp]")
    labels_concat.append("[vp]")

    if vinheta_fecho:
        cmd.extend(["-i", str(vinheta_fecho)])
        partes_filter.append(
            f"[{idx}:a]aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
            "loudnorm=I=-16:TP=-1.5:LRA=11,afade=t=in:st=0:d=0.3[vf]"
        )
        labels_concat.append("[vf]")
        idx += 1

    if len(labels_concat) > 1:
        partes_filter.append(f"{''.join(labels_concat)}concat=n={len(labels_concat)}:v=0:a=1[aout]")
        mapa_audio = "[aout]"
    else:
        mapa_audio = "[vp]"

    cmd.extend([
        "-filter_complex",
        ";".join(partes_filter),
        "-map",
        mapa_audio,
        "-c:a",
        "libmp3lame",
        "-b:a",
        "192k",
        "-ar",
        "44100",
        "-ac",
        "2",
        str(destino),
    ])
    return cmd


def obter_duracao_midia(
    caminho: Path | str,
    ffprobe_bin: str = "ffprobe",
    run_fn=subprocess.run,
) -> float:
    """Consulta a duração exata em segundos via ``ffprobe``."""
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(caminho),
    ]
    proc = run_fn(cmd, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe falhou para '{Path(caminho).name}': {(proc.stderr or '').strip()}")
    try:
        dur = float((proc.stdout or "").strip())
    except ValueError as exc:
        raise RuntimeError(f"Duração inválida retornada pelo ffprobe: {proc.stdout!r}") from exc
    if dur <= 0:
        raise RuntimeError(f"Arquivo com duração inválida ({dur}s): {caminho}")
    return dur


def detectar_fim_fala_reel(
    caminho: Path | str,
    duracao_total: float,
    ffmpeg_bin: str = "ffmpeg",
    run_fn=subprocess.run,
    margem_seg: float = MARGEM_CORTE_REEL_SEG,
    corte_final_segundos: float | None = None,
) -> tuple[float, bool]:
    """Combina detecção de silêncio final (fim_fala + 0.4s) e corte fixo da vinheta do NotebookLM."""
    cmd = [
        ffmpeg_bin,
        "-i",
        str(caminho),
        "-af",
        "silencedetect=noise=-38dB:d=0.5",
        "-f",
        "null",
        "-",
    ]
    proc = run_fn(cmd, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
    stderr = proc.stderr or ""

    starts = [float(m.group(1)) for m in _RE_SILENCE_START.finditer(stderr)]
    ends = [float(m.group(1)) for m in _RE_SILENCE_END.finditer(stderr)]

    fim_fala: float | None = None
    if starts and len(starts) > len(ends):
        # Silêncio iniciado e mantido até EOF (padrão clássico após encerrar fala antes do card bugado)
        fim_fala = starts[-1]
    elif starts and ends and ends[-1] >= (duracao_total - 0.35):
        fim_fala = starts[-1]

    piso = min(duracao_total, 3.0)
    corte_silencio: float | None = None
    if fim_fala is not None:
        cand_sil = min(duracao_total, max(piso, round(fim_fala + margem_seg, 3)))
        if cand_sil < (duracao_total - 0.15):
            corte_silencio = cand_sil

    corte_fixo = (
        max(0.0, float(config.REEL_CORTE_FINAL_SEGUNDOS))
        if corte_final_segundos is None
        else max(0.0, float(corte_final_segundos))
    )
    corte_vinheta: float | None = None
    if corte_fixo > 0.0:
        limite_vinheta = round(duracao_total - corte_fixo, 3)
        if limite_vinheta < 3.0:
            logger.warning(
                f"[yellow]⚠ [Pós-produção] Corte fixo de {corte_fixo:.2f}s ignorado em '{Path(caminho).name}': "
                f"vídeo curto ({duracao_total:.2f}s) ficaria abaixo do mínimo de 3.0s.[/yellow]"
            )
        else:
            corte_vinheta = limite_vinheta

    candidatos = [c for c in (corte_silencio, corte_vinheta) if c is not None]
    if not candidatos:
        return duracao_total, False

    corte = round(max(piso, min(duracao_total, min(candidatos))), 3)
    houve_corte = corte < (duracao_total - 0.05)
    return (corte if houve_corte else duracao_total), houve_corte


def montar_comando_reel(
    origem: Path | str,
    destino: Path | str,
    duracao_corte: float,
    trilha: Path | str | None = None,
    card_final: Path | str | None = None,
    duracao_card: float = DURACAO_CARD_FINAL_SEG,
    trilha_card: Path | str | None = None,
    volume_trilha_db: str | None = None,
    medicao_loudnorm_voz: dict[str, str] | None = None,
    medicao_loudnorm_trilha: dict[str, str] | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Monta comando FFmpeg completo para Reel: corte final + loudnorm (2-pass ou fallback) + auto-ducking + card final."""
    dur = max(0.5, round(float(duracao_corte), 3))
    fade_st = max(0.0, round(dur - 0.35, 3))
    card_d = round(float(duracao_card), 3)
    vol_db = (volume_trilha_db or config.REEL_TRILHA_VOLUME_DB or "-10dB").strip()
    filtro_loud_voz = montar_filtro_loudnorm(medicao_loudnorm_voz)
    filtro_loud_trilha = montar_filtro_loudnorm(medicao_loudnorm_trilha)

    cmd = [ffmpeg_bin, "-y", "-i", str(origem)]
    idx = 1
    idx_trilha = None
    idx_card = None
    idx_trilha_card = None

    if trilha:
        cmd.extend(["-stream_loop", "-1", "-i", str(trilha)])
        idx_trilha = idx
        idx += 1

    card_path = Path(card_final) if card_final else None
    card_eh_img = bool(card_path and card_path.suffix.lower() in EXTENSOES_IMAGEM_CARD)
    if card_path:
        if card_eh_img:
            cmd.extend(["-loop", "1", "-t", f"{card_d:.3f}", "-i", str(card_path)])
        else:
            cmd.extend(["-i", str(card_path)])
        idx_card = idx
        idx += 1
        if trilha_card:
            cmd.extend(["-i", str(trilha_card)])
            idx_trilha_card = idx
            idx += 1

    filtros = []
    if card_path:
        filtros.append(
            f"[0:v]trim=0:{dur:.3f},setpts=PTS-STARTPTS,"
            "scale=1080:1920:force_original_aspect_ratio=decrease,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p,"
            f"fade=t=out:st={fade_st:.3f}:d=0.35[v_main]"
        )
    else:
        filtros.append(
            f"[0:v]trim=0:{dur:.3f},setpts=PTS-STARTPTS,"
            f"fade=t=out:st={fade_st:.3f}:d=0.35,format=yuv420p[v_main]"
        )

    if trilha and idx_trilha is not None:
        filtros.append(
            f"[0:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
            "aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
            f"{filtro_loud_voz},asplit=2[voice][voice_sc]"
        )
        filtros.append(
            f"[{idx_trilha}:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
            "aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
            f"{filtro_loud_trilha},"
            f"volume={vol_db},afade=t=in:st=0:d=0.6,afade=t=out:st={fade_st:.3f}:d=0.35[bg_base]"
        )
        filtros.append(
            "[bg_base][voice_sc]sidechaincompress=threshold=0.05:ratio=2.5:attack=40:release=300:makeup=1[bg_duck]"
        )
        filtros.append(
            "[voice][bg_duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
            f"afade=t=out:st={fade_st:.3f}:d=0.35,"
            "aformat=sample_rates=44100:channel_layouts=stereo[a_main]"
        )
    else:
        filtros.append(
            f"[0:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
            "aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
            f"{filtro_loud_voz},"
            f"afade=t=out:st={fade_st:.3f}:d=0.35[a_main]"
        )

    if card_path and idx_card is not None:
        fade_card_out = max(0.0, round(card_d - 0.3, 3))
        trim_card = f"trim=0:{card_d:.3f},setpts=PTS-STARTPTS,"
        filtros.append(
            f"[{idx_card}:v]{trim_card}"
            "scale=1080:1920:force_original_aspect_ratio=decrease,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p,"
            f"fade=t=in:st=0:d=0.3,fade=t=out:st={fade_card_out:.3f}:d=0.3[v_card]"
        )
        if idx_trilha_card is not None:
            filtros.append(
                f"[{idx_trilha_card}:a]aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
                f"atrim=0:{card_d:.3f},asetpts=PTS-STARTPTS,"
                f"afade=t=in:st=0:d=0.15,afade=t=out:st={fade_card_out:.3f}:d=0.3[a_card]"
            )
        else:
            filtros.append(f"anullsrc=channel_layout=stereo:sample_rate=44100:d={card_d:.3f}[a_card]")
        filtros.append("[v_main][a_main][v_card][a_card]concat=n=2:v=1:a=1[v_out][a_out]")
        v_map, a_map = "[v_out]", "[a_out]"
    else:
        v_map, a_map = "[v_main]", "[a_main]"

    cmd.extend([
        "-filter_complex",
        ";".join(filtros),
        "-map",
        v_map,
        "-map",
        a_map,
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(destino),
    ])
    return cmd


def processar_podcast(
    origem: Path | str,
    pasta_saida_podcasts: Path | str,
    assets_info: dict[str, Any],
    ffmpeg_bin: str = "ffmpeg",
    ffprobe_bin: str = "ffprobe",
    run_fn=subprocess.run,
    rng: random.Random | None = None,
    sleep_fn=time.sleep,
    replace_fn=os.replace,
) -> dict[str, Any]:
    """Executa pós-produção de um episódio completo de podcast (2-pass loudnorm, fade pós-silence e escrita atômica)."""
    arq_in = Path(origem)
    pasta_out = Path(pasta_saida_podcasts)
    pasta_out.mkdir(parents=True, exist_ok=True)
    destino = pasta_out / f"{arq_in.stem}_pronto.mp3"
    destino_tmp = _caminho_temp_midia(destino)

    trilha_podcast = selecionar_trilha_podcast_aleatoria(
        assets_info.get("assets_dir"),
        nome_arquivo=arq_in.stem,
        rng=rng,
    )
    medicao_voz, duracao_pos_sil = medir_loudnorm_arquivo(
        arq_in,
        filtro_previo=_FILTRO_SILENCE_PODCAST,
        ffmpeg_bin=ffmpeg_bin,
        run_fn=run_fn,
    )
    medicao_trilha = None
    duracao_pod = duracao_pos_sil
    if trilha_podcast:
        if not duracao_pod or duracao_pod <= 0:
            try:
                duracao_pod = obter_duracao_midia(arq_in, ffprobe_bin=ffprobe_bin, run_fn=run_fn)
            except Exception:
                duracao_pod = None
        medicao_trilha, _ = medir_loudnorm_arquivo(
            trilha_podcast,
            filtro_previo="aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo",
            ffmpeg_bin=ffmpeg_bin,
            run_fn=run_fn,
        )

    cmd = montar_comando_podcast(
        arq_in,
        destino_tmp,
        vinheta_abertura=assets_info.get("vinheta_abertura"),
        vinheta_fecho=assets_info.get("vinheta_fecho"),
        trilha_podcast=trilha_podcast,
        duracao_podcast=duracao_pod,
        medicao_loudnorm=medicao_voz,
        medicao_loudnorm_trilha=medicao_trilha,
        ffmpeg_bin=ffmpeg_bin,
    )
    try:
        proc = run_fn(cmd, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg falhou em '{arq_in.name}': {(proc.stderr or '')[-250:]}")
        _mover_arquivo_com_retry(destino_tmp, destino, sleep_fn=sleep_fn, replace_fn=replace_fn)
    except Exception:
        try:
            destino_tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise

    return {
        "tipo": "podcast",
        "origem": str(arq_in),
        "destino": str(destino),
        "usou_abertura": bool(assets_info.get("vinheta_abertura")),
        "usou_fecho": bool(assets_info.get("vinheta_fecho")),
        "trilha_podcast": str(trilha_podcast) if trilha_podcast else None,
        "loudnorm_2pass": bool(medicao_voz),
        "duracao_pos_silenceremove": duracao_pos_sil,
    }


def processar_reel(
    origem: Path | str,
    pasta_saida_reels: Path | str,
    assets_info: dict[str, Any],
    ffmpeg_bin: str = "ffmpeg",
    ffprobe_bin: str = "ffprobe",
    run_fn=subprocess.run,
    rng: random.Random | None = None,
    corte_final_segundos: float | None = None,
    usar_card_final: bool | None = None,
    duracao_card_final: float | None = None,
    identidade_fornecida: tuple[str | None, int | None, str | None] | None = None,
    sleep_fn=time.sleep,
    replace_fn=os.replace,
) -> dict[str, Any]:
    """Executa pós-produção de um Reel/Short: detecção de silêncio + 2-pass loudnorm + auto-ducking + card final 9:16."""
    arq_in = Path(origem)
    pasta_out = Path(pasta_saida_reels)
    pasta_out.mkdir(parents=True, exist_ok=True)
    destino = pasta_out / f"{arq_in.stem}_pronto.mp4"
    destino_tmp = _caminho_temp_midia(destino)

    duracao_orig = obter_duracao_midia(arq_in, ffprobe_bin=ffprobe_bin, run_fn=run_fn)
    duracao_corte, houve_corte = detectar_fim_fala_reel(
        arq_in,
        duracao_orig,
        ffmpeg_bin=ffmpeg_bin,
        run_fn=run_fn,
        corte_final_segundos=corte_final_segundos,
    )
    trilha = selecionar_trilha_aleatoria(assets_info.get("assets_dir"), nome_arquivo=arq_in.stem, rng=rng)

    card_ativo = (
        bool(getattr(config, "REEL_CARD_FINAL_ATIVO", True))
        if usar_card_final is None
        else bool(usar_card_final)
    )
    dur_card = float(
        getattr(config, "REEL_CARD_FINAL_DURACAO_SEG", DURACAO_CARD_FINAL_SEG)
        if duracao_card_final is None
        else duracao_card_final
    )
    card_final: Path | str | None = None
    card_temp_gerado: Path | None = None
    capa_ausente_slug: str | None = None
    programa_card: str | None = None
    edicao_card: int | None = None

    if card_ativo:
        card_bloqueado_generico = False
        if identidade_fornecida is not None:
            prog_det, ed_det, slug_det = identidade_fornecida
            if not prog_det:
                card_bloqueado_generico = True
        else:
            prog_det, ed_det, slug_det = identificar_programa_e_edicao_midia(arq_in)
            if not prog_det:
                tit_meta = obter_titulo_metadado_midia(arq_in, ffprobe_bin=ffprobe_bin, run_fn=run_fn)
                if tit_meta:
                    prog_det, ed_det, slug_det = identificar_programa_e_edicao_midia(arq_in, titulo_metadado=tit_meta)
        programa_card, edicao_card = prog_det, ed_det
        if card_bloqueado_generico:
            card_final = None
        else:
            capas_map = assets_info.get("capas_por_slug") or {}
            caminho_capa = (
                capas_map.get(slug_det)
                if (slug_det and slug_det in capas_map)
                else buscar_capa_programa(slug_det, assets_dir=assets_info.get("assets_dir"))
            )
            if prog_det and caminho_capa is not None:
                try:
                    card_temp_gerado = pasta_out / f".card_{arq_in.stem}_{os.getpid()}_{threading.get_ident()}.png"
                    gerar_imagem_card_final_reel(
                        card_temp_gerado,
                        nome_programa=prog_det,
                        caminho_capa=caminho_capa,
                        numero_edicao=ed_det,
                    )
                    card_final = card_temp_gerado
                except Exception as exc_card:
                    logger.warning(
                        f"[yellow]⚠ [Pós-produção] Falha ao renderizar card final de '{escape(arq_in.name)}' "
                        f"({escape(str(exc_card))}); seguindo sem card.[/yellow]"
                    )
                    card_final = assets_info.get("card_final")
            elif prog_det:
                card_final = assets_info.get("card_final")
                if not card_final:
                    capa_ausente_slug = slug_det or "<slug>"
                    logger.info(
                        f"[dim]ℹ [Pós-produção] Capa não encontrada em assets/capas/{escape(capa_ausente_slug)}.png "
                        f"para '{escape(arq_in.name)}' — Reel gerado sem card final.[/dim]"
                    )
            else:
                card_final = assets_info.get("card_final")
                if not card_final:
                    logger.warning(
                        f"[yellow]⚠ [Pós-produção] Vídeo genérico '{escape(arq_in.name)}' sem programa identificado "
                        "— pulando card final para não aplicar capa errada.[/yellow]"
                    )

    medicao_voz, _ = medir_loudnorm_arquivo(
        arq_in,
        filtro_previo=(
            f"atrim=0:{duracao_corte:.3f},asetpts=PTS-STARTPTS,"
            "aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo"
        ),
        ffmpeg_bin=ffmpeg_bin,
        run_fn=run_fn,
    )
    medicao_trilha = None
    if trilha:
        medicao_trilha, _ = medir_loudnorm_arquivo(
            trilha,
            filtro_previo="aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo",
            ffmpeg_bin=ffmpeg_bin,
            run_fn=run_fn,
        )

    cmd = montar_comando_reel(
        arq_in,
        destino_tmp,
        duracao_corte=duracao_corte,
        trilha=trilha,
        card_final=card_final,
        duracao_card=dur_card,
        trilha_card=assets_info.get("trilha_card_final") if card_final else None,
        medicao_loudnorm_voz=medicao_voz,
        medicao_loudnorm_trilha=medicao_trilha,
        ffmpeg_bin=ffmpeg_bin,
    )
    try:
        proc = run_fn(cmd, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg falhou em '{arq_in.name}': {(proc.stderr or '')[-250:]}")
        _mover_arquivo_com_retry(destino_tmp, destino, sleep_fn=sleep_fn, replace_fn=replace_fn)
    except Exception:
        try:
            destino_tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    finally:
        if card_temp_gerado is not None:
            try:
                card_temp_gerado.unlink(missing_ok=True)
            except Exception:
                pass

    return {
        "tipo": "reel",
        "origem": str(arq_in),
        "destino": str(destino),
        "duracao_original": round(duracao_orig, 2),
        "duracao_corte": round(duracao_corte, 2),
        "houve_corte_final": houve_corte,
        "trilha": str(trilha) if trilha else None,
        "card_final": str(card_final) if card_final else None,
        "programa_card": programa_card,
        "edicao_card": edicao_card,
        "capa_ausente_slug": capa_ausente_slug,
        "loudnorm_2pass": bool(medicao_voz),
    }


def executar_lote_pos_producao(
    arquivos: list[Path | str],
    pasta_saida_base: Path | str | None = None,
    assets_dir: Path | str | None = None,
    caminho_registro: Path | str | None = None,
    corte_final_segundos: float | None = None,
    usar_card_final: bool | None = None,
    identidades_confirmadas: dict[str, tuple[str | None, int | None, str | None]] | None = None,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
    run_fn=subprocess.run,
    which_fn=shutil.which,
    on_progresso=None,
    rng: random.Random | None = None,
    max_workers: int | None = None,
    sleep_fn=time.sleep,
    replace_fn=os.replace,
) -> dict[str, Any]:
    """Processa lote de podcasts e Reels com paralelismo configurável e escrita thread-safe."""
    if not ffmpeg_bin or not ffprobe_bin:
        ffmpeg_bin, ffprobe_bin = verificar_ffmpeg(which_fn=which_fn)

    saida_base = Path(pasta_saida_base) if pasta_saida_base is not None else Path(config.PRONTOS_PUBLICACAO_DIR)
    pasta_pod = saida_base / "podcasts"
    pasta_reels = saida_base / "reels"
    assets_info = descobrir_assets(assets_dir)
    registro = carregar_processados(caminho_registro)

    resultados: list[dict[str, Any]] = []
    erros: list[dict[str, str]] = []
    podcasts_ok = 0
    reels_ok = 0

    lista_paths = [Path(a) for a in arquivos if classificar_midia(a)]
    total = len(lista_paths)
    workers = max(1, int(getattr(config, "POS_PRODUCAO_MAX_WORKERS", 2) if max_workers is None else max_workers))
    lock_lote = threading.Lock()
    concluidos = 0

    def _processar_item(arq: Path) -> None:
        nonlocal podcasts_ok, reels_ok, concluidos
        tipo = classificar_midia(arq)
        if not tipo:
            return
        try:
            hash_arq = calcular_hash_arquivo(arq)
            if tipo == "podcast":
                res = processar_podcast(
                    arq,
                    pasta_pod,
                    assets_info,
                    ffmpeg_bin=ffmpeg_bin,
                    ffprobe_bin=ffprobe_bin,
                    run_fn=run_fn,
                    rng=rng,
                    sleep_fn=sleep_fn,
                    replace_fn=replace_fn,
                )
            else:
                id_conf = None
                if isinstance(identidades_confirmadas, dict):
                    id_conf = identidades_confirmadas.get(str(arq.resolve()))
                    if id_conf is None:
                        id_conf = identidades_confirmadas.get(str(arq))
                res = processar_reel(
                    arq,
                    pasta_reels,
                    assets_info,
                    ffmpeg_bin=ffmpeg_bin,
                    ffprobe_bin=ffprobe_bin,
                    run_fn=run_fn,
                    rng=rng,
                    corte_final_segundos=corte_final_segundos,
                    usar_card_final=usar_card_final,
                    identidade_fornecida=id_conf,
                    sleep_fn=sleep_fn,
                    replace_fn=replace_fn,
                )
            with lock_lote:
                if tipo == "podcast":
                    podcasts_ok += 1
                else:
                    reels_ok += 1
                registrar_processado(registro, arq, res["destino"], tipo, hash_arquivo=hash_arq)
                salvar_processados(registro, caminho_registro)
                resultados.append(res)
                concluidos += 1
                if on_progresso:
                    on_progresso(concluidos, total, arq.name, "ok")
        except Exception as exc:
            with lock_lote:
                erros.append({"arquivo": arq.name, "erro": str(exc)})
                logger.warning(f"[yellow]⚠ [Pós-produção] Falha em '{escape(arq.name)}': {escape(str(exc))}[/yellow]")
                concluidos += 1
                if on_progresso:
                    on_progresso(concluidos, total, arq.name, "erro")

    if workers > 1 and total > 1:
        with ThreadPoolExecutor(max_workers=min(workers, total)) as pool:
            list(pool.map(_processar_item, lista_paths))
    else:
        for arq in lista_paths:
            _processar_item(arq)

    base_assets = assets_info["assets_dir"]
    dicas_assets: list[str] = []
    if not assets_info["vinheta_abertura"] and not assets_info["vinheta_fecho"] and podcasts_ok > 0:
        dicas_assets.append(
            f"Sem vinhetas opcionais: adicione `abertura.mp3` / `fecho.mp3` em `{base_assets / 'vinhetas'}` para emendar automaticamente."
        )
    if not assets_info["trilhas"] and reels_ok > 0:
        dicas_assets.append(
            f"Sem trilhas de fundo: adicione MP3s em `{base_assets / 'trilhas'}` para ativar o auto-ducking automático nos Reels."
        )
    card_efetivo = bool(getattr(config, "REEL_CARD_FINAL_ATIVO", True)) if usar_card_final is None else bool(usar_card_final)
    slugs_ausentes = sorted({
        str(r.get("capa_ausente_slug"))
        for r in resultados
        if r.get("tipo") == "reel" and r.get("capa_ausente_slug")
    })
    if card_efetivo and reels_ok > 0 and slugs_ausentes:
        amostra_slugs = ", ".join(f"`{s}.png`" for s in slugs_ausentes[:4])
        dicas_assets.append(
            f"Sem capa para card final de 2,5s ({amostra_slugs}): adicione as capas em `{base_assets / 'capas'}` (veja `assets/capas/README.md`)."
        )

    return {
        "total_entrada": total,
        "podcasts_ok": podcasts_ok,
        "reels_ok": reels_ok,
        "erros": erros,
        "resultados": resultados,
        "dicas_assets": dicas_assets,
        "pasta_podcasts": str(pasta_pod),
        "pasta_reels": str(pasta_reels),
    }
