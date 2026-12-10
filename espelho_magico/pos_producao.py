"""Pós-produção automática local via FFmpeg para podcasts e Reels (v4.2, 100% offline).

Suporta duas origens de entrada:
- ``fila_edicao/``: processa automaticamente todas as mídias novas na pasta;
- ``Downloads`` (``--downloads``): lista takes novos de hoje para seleção interativa.

Grava saídas prontas em ``prontos_publicacao/podcasts/`` e ``prontos_publicacao/reels/``,
registrando hashes em ``pos_producao_processados.json`` (ignorado pelo Git) para evitar
reprocessamento duplicado. Zero chamadas de rede ou API.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
from typing import Any

from . import config
from .log import escape, log_detalhe

logger = logging.getLogger("EspelhoMagico")

EXTENSOES_PODCAST = {".m4a", ".mp3", ".wav"}
EXTENSOES_REEL = {".mp4", ".mov", ".mkv"}
EXTENSOES_TRILHA = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}
EXTENSOES_IMAGEM_CARD = {".png", ".jpg", ".jpeg", ".webp"}

MARGEM_CORTE_REEL_SEG = 0.4
DURACAO_CARD_FINAL_SEG = 2.5

_RE_SILENCE_START = re.compile(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)")
_RE_SILENCE_END = re.compile(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)")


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
    """Mapeia vinhetas, card final e trilhas opcionais dentro de ``assets/``."""
    base = Path(assets_dir) if assets_dir is not None else Path(config.ASSETS_DIR)
    vinhetas_dir = base / "vinhetas"

    abertura = _primeiro_arquivo_existente(vinhetas_dir, "abertura", (".mp3", ".wav", ".m4a")) if vinhetas_dir.exists() else None
    fecho = _primeiro_arquivo_existente(vinhetas_dir, "fecho", (".mp3", ".wav", ".m4a")) if vinhetas_dir.exists() else None
    card_final = (
        _primeiro_arquivo_existente(base, "card_final", (".mp4", ".mov", ".png", ".jpg", ".jpeg", ".webp"))
        if base.exists()
        else None
    )
    trilhas = _listar_trilhas_pasta(base / "trilhas")
    trilhas_podcast = _listar_trilhas_pasta(base / "trilhas_podcast")

    return {
        "assets_dir": base,
        "vinheta_abertura": abertura,
        "vinheta_fecho": fecho,
        "card_final": card_final,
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


def montar_comando_podcast(
    origem: Path | str,
    destino: Path | str,
    vinheta_abertura: Path | str | None = None,
    vinheta_fecho: Path | str | None = None,
    trilha_podcast: Path | str | None = None,
    volume_trilha_db: str | None = None,
    duracao_podcast: float | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Monta comando FFmpeg de podcast com margem conservadora nas pontas, loudnorm Spotify e extras opcionais."""
    filtro_voz = (
        "aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
        "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-55dB:start_silence=0.20,"
        "areverse,"
        "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-55dB:start_silence=0.28,"
        "areverse,"
        "loudnorm=I=-16:TP=-1.5:LRA=11"
    )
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
            f"loudnorm=I=-16:TP=-1.5:LRA=11,volume={vol_db},afade=t=in:st=0:d=1.5{fade_out_trilha}[bg_base]"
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
    volume_trilha_db: str | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Monta comando FFmpeg completo para Reel: corte final + loudnorm + auto-ducking + card final."""
    dur = max(0.5, round(float(duracao_corte), 3))
    fade_st = max(0.0, round(dur - 0.35, 3))
    card_d = round(float(duracao_card), 3)
    vol_db = (volume_trilha_db or config.REEL_TRILHA_VOLUME_DB or "-10dB").strip()

    cmd = [ffmpeg_bin, "-y", "-i", str(origem)]
    idx = 1
    idx_trilha = None
    idx_card = None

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
            "loudnorm=I=-16:TP=-1.5:LRA=11,asplit=2[voice][voice_sc]"
        )
        filtros.append(
            f"[{idx_trilha}:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
            "aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,"
            "loudnorm=I=-16:TP=-1.5:LRA=11,"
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
            "loudnorm=I=-16:TP=-1.5:LRA=11,"
            f"afade=t=out:st={fade_st:.3f}:d=0.35[a_main]"
        )

    if card_path and idx_card is not None:
        fade_card_out = max(0.0, round(card_d - 0.3, 3))
        trim_card = "" if card_eh_img else f"trim=0:{card_d:.3f},setpts=PTS-STARTPTS,"
        filtros.append(
            f"[{idx_card}:v]{trim_card}"
            "scale=1080:1920:force_original_aspect_ratio=decrease,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p,"
            f"fade=t=in:st=0:d=0.3,fade=t=out:st={fade_card_out:.3f}:d=0.3[v_card]"
        )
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
) -> dict[str, Any]:
    """Executa pós-produção de um episódio completo de podcast."""
    arq_in = Path(origem)
    pasta_out = Path(pasta_saida_podcasts)
    pasta_out.mkdir(parents=True, exist_ok=True)
    destino = pasta_out / f"{arq_in.stem}_pronto.mp3"

    trilha_podcast = selecionar_trilha_podcast_aleatoria(
        assets_info.get("assets_dir"),
        nome_arquivo=arq_in.stem,
        rng=rng,
    )
    duracao_pod = None
    if trilha_podcast:
        try:
            duracao_pod = obter_duracao_midia(arq_in, ffprobe_bin=ffprobe_bin, run_fn=run_fn)
        except Exception:
            duracao_pod = None

    cmd = montar_comando_podcast(
        arq_in,
        destino,
        vinheta_abertura=assets_info.get("vinheta_abertura"),
        vinheta_fecho=assets_info.get("vinheta_fecho"),
        trilha_podcast=trilha_podcast,
        duracao_podcast=duracao_pod,
        ffmpeg_bin=ffmpeg_bin,
    )
    proc = run_fn(cmd, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg falhou em '{arq_in.name}': {(proc.stderr or '')[-250:]}")

    return {
        "tipo": "podcast",
        "origem": str(arq_in),
        "destino": str(destino),
        "usou_abertura": bool(assets_info.get("vinheta_abertura")),
        "usou_fecho": bool(assets_info.get("vinheta_fecho")),
        "trilha_podcast": str(trilha_podcast) if trilha_podcast else None,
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
) -> dict[str, Any]:
    """Executa pós-produção de um Reel/Short: detecção de silêncio final + corte da vinheta + auto-ducking + card final."""
    arq_in = Path(origem)
    pasta_out = Path(pasta_saida_reels)
    pasta_out.mkdir(parents=True, exist_ok=True)
    destino = pasta_out / f"{arq_in.stem}_pronto.mp4"

    duracao_orig = obter_duracao_midia(arq_in, ffprobe_bin=ffprobe_bin, run_fn=run_fn)
    duracao_corte, houve_corte = detectar_fim_fala_reel(
        arq_in,
        duracao_orig,
        ffmpeg_bin=ffmpeg_bin,
        run_fn=run_fn,
        corte_final_segundos=corte_final_segundos,
    )
    trilha = selecionar_trilha_aleatoria(assets_info.get("assets_dir"), nome_arquivo=arq_in.stem, rng=rng)
    card_final = assets_info.get("card_final")

    cmd = montar_comando_reel(
        arq_in,
        destino,
        duracao_corte=duracao_corte,
        trilha=trilha,
        card_final=card_final,
        ffmpeg_bin=ffmpeg_bin,
    )
    proc = run_fn(cmd, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg falhou em '{arq_in.name}': {(proc.stderr or '')[-250:]}")

    return {
        "tipo": "reel",
        "origem": str(arq_in),
        "destino": str(destino),
        "duracao_original": round(duracao_orig, 2),
        "duracao_corte": round(duracao_corte, 2),
        "houve_corte_final": houve_corte,
        "trilha": str(trilha) if trilha else None,
        "card_final": str(card_final) if card_final else None,
    }


def executar_lote_pos_producao(
    arquivos: list[Path | str],
    pasta_saida_base: Path | str | None = None,
    assets_dir: Path | str | None = None,
    caminho_registro: Path | str | None = None,
    corte_final_segundos: float | None = None,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
    run_fn=subprocess.run,
    which_fn=shutil.which,
    on_progresso=None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Processa um lote misto de podcasts e Reels salvando histórico em ``pos_producao_processados.json``."""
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

    lista_paths = [Path(a) for a in arquivos]
    total = len(lista_paths)

    for pos, arq in enumerate(lista_paths, start=1):
        tipo = classificar_midia(arq)
        if not tipo:
            continue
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
                )
                podcasts_ok += 1
            else:
                res = processar_reel(
                    arq,
                    pasta_reels,
                    assets_info,
                    ffmpeg_bin=ffmpeg_bin,
                    ffprobe_bin=ffprobe_bin,
                    run_fn=run_fn,
                    rng=rng,
                    corte_final_segundos=corte_final_segundos,
                )
                reels_ok += 1
            registrar_processado(registro, arq, res["destino"], tipo, hash_arquivo=hash_arq)
            salvar_processados(registro, caminho_registro)
            resultados.append(res)
            if on_progresso:
                on_progresso(pos, total, arq.name, "ok")
        except Exception as exc:
            erros.append({"arquivo": arq.name, "erro": str(exc)})
            logger.warning(f"[yellow]⚠ [Pós-produção] Falha em '{escape(arq.name)}': {escape(str(exc))}[/yellow]")
            if on_progresso:
                on_progresso(pos, total, arq.name, "erro")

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
    if not assets_info["card_final"] and reels_ok > 0:
        dicas_assets.append(
            f"Sem card final: adicione `{base_assets / 'card_final.mp4'}` (ou `card_final.png` 1080x1920) para anexar 2,5s no fim dos Reels."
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
