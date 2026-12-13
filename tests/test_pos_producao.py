import datetime
import json
import os
from pathlib import Path
import random
from types import SimpleNamespace

import pytest

import orquestrador
from espelho_magico import config
from espelho_magico.pipeline import executar_pos_producao
from espelho_magico.pos_producao import (
    ErroFFmpegAusente,
    carregar_processados,
    classificar_midia,
    descobrir_assets,
    detectar_fim_fala_reel,
    executar_lote_pos_producao,
    ja_foi_processado,
    listar_arquivos_downloads_hoje,
    listar_arquivos_fila,
    montar_comando_podcast,
    montar_comando_reel,
    parsear_selecao_menu,
    processar_podcast,
    registrar_processado,
    salvar_processados,
    selecionar_trilha_aleatoria,
    selecionar_trilha_podcast_aleatoria,
    verificar_ffmpeg,
)


def test_pos_producao_ffmpeg_ausente_instrui_winget(tmp_path, capsys):
    with pytest.raises(ErroFFmpegAusente) as exc_info:
        verificar_ffmpeg(which_fn=lambda _bin: None)
    assert "winget install Gyan.FFmpeg" in str(exc_info.value)

    rc = executar_pos_producao(
        sem_ui=True,
        pasta_fila=tmp_path / "fila",
        caminho_registro=tmp_path / "proc.json",
        which_fn=lambda _bin: None,
    )
    assert rc == 1
    out = capsys.readouterr().out
    assert "winget install Gyan.FFmpeg" in out
    assert "\x1b[" not in out


def test_pos_producao_deteccao_fila_downloads_e_controle_processados(tmp_path):
    fila = tmp_path / "fila_edicao"
    downloads = tmp_path / "Downloads"
    fila.mkdir()
    downloads.mkdir()
    reg_path = tmp_path / "pos_producao_processados.json"

    pod = fila / "Boletim Fora de Ordem #345.m4a"
    reel = fila / "Gol Contra #218_corte1.mp4"
    doc = fila / "notas.txt"
    pod.write_bytes(b"audio-podcast-1")
    reel.write_bytes(b"video-reel-1")
    doc.write_text("ignorar", encoding="utf-8")

    assert classificar_midia(pod) == "podcast"
    assert classificar_midia(reel) == "reel"
    assert classificar_midia(doc) is None

    novos, pulados = listar_arquivos_fila(fila, reg_path)
    assert [p.name for p in novos] == ["Boletim Fora de Ordem #345.m4a", "Gol Contra #218_corte1.mp4"]
    assert pulados == 0

    reg = carregar_processados(reg_path)
    registrar_processado(reg, pod, tmp_path / "out" / "pod.mp3", "podcast")
    salvar_processados(reg, reg_path)
    assert ja_foi_processado(pod, carregar_processados(reg_path)) is True

    novos_2, pulados_2 = listar_arquivos_fila(fila, reg_path)
    assert [p.name for p in novos_2] == ["Gol Contra #218_corte1.mp4"]
    assert pulados_2 == 1

    novos_forcar, pulados_forcar = listar_arquivos_fila(fila, reg_path, forcar=True)
    assert len(novos_forcar) == 2
    assert pulados_forcar == 0

    # Downloads: filtra apenas arquivos modificados hoje
    hoje = datetime.date(2026, 12, 9)
    ts_hoje = datetime.datetime(2026, 12, 9, 15, 0).timestamp()
    ts_ontem = datetime.datetime(2026, 12, 8, 15, 0).timestamp()

    dl_hoje_1 = downloads / "Boletim #345.m4a"
    dl_hoje_2 = downloads / "Corte #345.mp4"
    dl_ontem = downloads / "Antigo #344.mp4"
    dl_hoje_1.write_bytes(b"dl1")
    dl_hoje_2.write_bytes(b"dl2")
    dl_ontem.write_bytes(b"dl-old")
    os.utime(dl_hoje_1, (ts_hoje, ts_hoje))
    os.utime(dl_hoje_2, (ts_hoje + 60, ts_hoje + 60))
    os.utime(dl_ontem, (ts_ontem, ts_ontem))

    cands, pul_dl = listar_arquivos_downloads_hoje(downloads, reg_path, hoje=hoje)
    assert [c.name for c in cands] == ["Corte #345.mp4", "Boletim #345.m4a"]
    assert pul_dl == 0

    assert parsear_selecao_menu("1, 3", 3) == [0, 2]
    assert parsear_selecao_menu("1-2", 3) == [0, 1]
    assert parsear_selecao_menu("todos", 3) == [0, 1, 2]
    assert parsear_selecao_menu("", 3) == []
    assert parsear_selecao_menu("0", 3) == []


def test_pos_producao_montagem_filtros_podcast_com_e_sem_vinhetas(tmp_path):
    origem = tmp_path / "ep.m4a"
    destino = tmp_path / "ep_pronto.mp3"

    cmd_simples = montar_comando_podcast(origem, destino)
    af_idx = cmd_simples.index("-af") + 1
    filtro = cmd_simples[af_idx]
    assert "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-55dB:start_silence=0.20" in filtro
    assert "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-55dB:start_silence=0.28" in filtro
    assert "areverse" in filtro
    assert "loudnorm=I=-16:TP=-1.5:LRA=11" in filtro
    assert "afade" not in filtro
    assert "acrossfade" not in " ".join(cmd_simples)
    assert "sidechaincompress" not in " ".join(cmd_simples)

    abertura = tmp_path / "abertura.mp3"
    fecho = tmp_path / "fecho.mp3"
    cmd_vinh = montar_comando_podcast(origem, destino, vinheta_abertura=abertura, vinheta_fecho=fecho)
    fc = cmd_vinh[cmd_vinh.index("-filter_complex") + 1]
    assert "[va]" in fc
    assert "[vp]" in fc
    assert "[vf]" in fc
    assert "acrossfade" not in fc
    assert "[1:a]aresample=44100" in fc
    assert "start_threshold=-55dB:start_silence=0.28" in fc
    assert "concat=n=3:v=0:a=1[aout]" in fc
    assert "loudnorm=I=-16:TP=-1.5:LRA=11" in fc


def test_pos_producao_podcast_trilha_opcional_e_vazia(tmp_path, monkeypatch):
    origem = tmp_path / "Boletim Fora de Ordem #346.m4a"
    origem.write_bytes(b"audio-ep")
    pasta_out = tmp_path / "out_pod"
    assets_dir = tmp_path / "assets"
    (assets_dir / "vinhetas").mkdir(parents=True)
    abertura = assets_dir / "vinhetas" / "abertura.mp3"
    fecho = assets_dir / "vinhetas" / "fecho.mp3"
    abertura.write_bytes(b"v-ab")
    fecho.write_bytes(b"v-fe")

    # 1) Pasta trilhas_podcast vazia/inexistente -> mantém comportamento sem trilha
    assert selecionar_trilha_podcast_aleatoria(assets_dir, nome_arquivo=origem.stem) is None
    cmds_sem_trilha = []

    def run_ok(cmd, **_kwargs):
        cmds_sem_trilha.append(cmd)
        if "-f" in cmd and "null" in cmd:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        Path(cmd[-1]).write_bytes(b"ok")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    res_sem = processar_podcast(origem, pasta_out, descobrir_assets(assets_dir), run_fn=run_ok)
    assert res_sem["trilha_podcast"] is None
    cmd_encode_sem = next(c for c in cmds_sem_trilha if c[0] == "ffmpeg" and "-f" not in c)
    assert "sidechaincompress" not in " ".join(cmd_encode_sem)

    # 2) Com assets/trilhas_podcast/ preenchida (e subpasta por programa) + PODCAST_TRILHA_VOLUME_DB
    (assets_dir / "trilhas_podcast" / "boletim fora de ordem").mkdir(parents=True)
    trilha_bol = assets_dir / "trilhas_podcast" / "boletim fora de ordem" / "lofi_noticias.mp3"
    trilha_bol.write_bytes(b"lofi")
    (assets_dir / "trilhas_podcast" / "generica.mp3").write_bytes(b"gen")

    info = descobrir_assets(assets_dir)
    assert len(info["trilhas_podcast"]) == 2
    escolhida = selecionar_trilha_podcast_aleatoria(assets_dir, nome_arquivo=origem.stem, rng=random.Random(2))
    assert escolhida == trilha_bol
    assert isinstance(config.PODCAST_TRILHA_VOLUME_DB, str) and config.PODCAST_TRILHA_VOLUME_DB.endswith("dB")

    # Fallback padrão sem override explícito usa -27dB
    monkeypatch.setattr(config, "PODCAST_TRILHA_VOLUME_DB", "")
    cmd_default_vol = montar_comando_podcast(origem, pasta_out / "def.mp3", trilha_podcast=trilha_bol)
    assert "volume=-27dB" in cmd_default_vol[cmd_default_vol.index("-filter_complex") + 1]
    assert 'os.environ.get("PODCAST_TRILHA_VOLUME_DB", "-27dB")' in (Path(config.PACKAGE_DIR) / "config.py").read_text(encoding="utf-8")

    monkeypatch.setattr(config, "PODCAST_TRILHA_VOLUME_DB", "-26dB")
    cmds_com_trilha = []

    def run_com_probe(cmd, **_kwargs):
        cmds_com_trilha.append(cmd)
        if cmd[0] == "ffprobe":
            return SimpleNamespace(returncode=0, stdout="180.0\n", stderr="")
        if "-f" in cmd and "null" in cmd:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        Path(cmd[-1]).write_bytes(b"ok-trilha")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    res_com = processar_podcast(origem, pasta_out, info, run_fn=run_com_probe, rng=random.Random(2))
    assert res_com["trilha_podcast"] == str(trilha_bol)
    cmd_ff = next(c for c in cmds_com_trilha if c[0] == "ffmpeg" and "-filter_complex" in c)
    cmd_str = " ".join(cmd_ff)
    assert "-stream_loop -1" in cmd_str
    fc = cmd_ff[cmd_ff.index("-filter_complex") + 1]
    assert "loudnorm=I=-16:TP=-1.5:LRA=11" in fc
    assert "volume=-26dB" in fc
    assert "sidechaincompress=threshold=0.04:ratio=2.5:attack=40:release=350:makeup=1" in fc
    assert "amix=inputs=2:duration=first:dropout_transition=0:normalize=0" in fc
    assert "concat=n=3:v=0:a=1[aout]" in fc
    # Trilha fica restrita ao stream [vp], sem tocar junto com [va] nem [vf]
    assert fc.index("[vp]") < fc.index("concat=n=3")


def test_pos_producao_montagem_filtros_reel_silencedetect_ducking_e_card(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "REEL_TRILHA_VOLUME_DB", "-10dB")
    video = tmp_path / "Gol Contra #218.mp4"
    destino = tmp_path / "Gol Contra #218_pronto.mp4"
    assets_dir = tmp_path / "assets"
    (assets_dir / "trilhas" / "gol contra").mkdir(parents=True)
    trilha_prog = assets_dir / "trilhas" / "gol contra" / "beat_esporte.mp3"
    trilha_prog.write_bytes(b"mp3")
    (assets_dir / "trilhas" / "geral.mp3").write_bytes(b"mp3-2")
    card_png = assets_dir / "card_final.png"
    card_png.write_bytes(b"png")

    assets_info = descobrir_assets(assets_dir)
    assert assets_info["card_final"] == card_png
    trilha_escolhida = selecionar_trilha_aleatoria(assets_dir, nome_arquivo=video.stem, rng=random.Random(1))
    assert trilha_escolhida == trilha_prog

    # silencedetect com silêncio final aberto a partir de 41.20s em vídeo de 45.0s -> corte em 41.60s
    stderr_silence = (
        "[silencedetect @ 0x1] silence_start: 12.1\n"
        "[silencedetect @ 0x1] silence_end: 12.7 | silence_duration: 0.6\n"
        "[silencedetect @ 0x1] silence_start: 41.2\n"
    )
    dur_corte, houve_corte = detectar_fim_fala_reel(
        video,
        duracao_total=45.0,
        run_fn=lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="", stderr=stderr_silence),
    )
    assert houve_corte is True
    assert dur_corte == 41.6

    cmd_reel = montar_comando_reel(
        video,
        destino,
        duracao_corte=dur_corte,
        trilha=trilha_escolhida,
        card_final=card_png,
    )
    cmd_str = " ".join(cmd_reel)
    assert "-stream_loop -1" in cmd_str
    assert "-loop 1 -t 2.500" in cmd_str

    fc = cmd_reel[cmd_reel.index("-filter_complex") + 1]
    assert "trim=0:41.600" in fc
    assert fc.count("loudnorm=I=-16:TP=-1.5:LRA=11") == 2
    assert "aresample=44100" in fc
    assert "volume=-10dB" in fc
    assert "sidechaincompress=threshold=0.05:ratio=2.5:attack=40:release=300:makeup=1" in fc
    assert "amix=inputs=2:duration=first:dropout_transition=0:normalize=0" in fc
    assert "anullsrc=channel_layout=stereo:sample_rate=44100:d=2.500[a_card]" in fc
    assert "concat=n=2:v=1:a=1[v_out][a_out]" in fc
    assert cmd_reel[cmd_reel.index("-map") + 1] == "[v_out]"

    cmd_sem_card = montar_comando_reel(video, destino, duracao_corte=dur_corte, trilha=trilha_escolhida)
    assert "-map [v_main] -map [a_main]" in " ".join(cmd_sem_card)


def test_pos_producao_lote_assets_vazios_resiliencia_e_cli(tmp_path, capsys):
    fila = tmp_path / "fila_edicao"
    downloads = tmp_path / "Downloads"
    saida = tmp_path / "prontos_publicacao"
    assets_vazio = tmp_path / "assets_vazio"
    reg_path = tmp_path / "pos_producao_processados.json"
    fila.mkdir()
    downloads.mkdir()
    assets_vazio.mkdir()

    pod = fila / "Boletim #345.m4a"
    reel_ok = fila / "Gol Contra #218.mp4"
    reel_err = fila / "Quebrado #1.mp4"
    pod.write_bytes(b"a1")
    reel_ok.write_bytes(b"v1")
    reel_err.write_bytes(b"v-bad")

    comandos_executados = []

    def fake_run(cmd, **_kwargs):
        comandos_executados.append(cmd)
        if cmd[0] == "ffprobe":
            if "Quebrado" in cmd[-1]:
                return SimpleNamespace(returncode=1, stdout="", stderr="arquivo corrompido")
            return SimpleNamespace(returncode=0, stdout="30.0\n", stderr="")
        if "silencedetect=noise=-38dB:d=0.5" in cmd:
            return SimpleNamespace(returncode=0, stdout="", stderr="[silencedetect] silence_start: 27.0\n")
        if "-f" in cmd and "null" in cmd:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        # Simula criação do arquivo de saída pelo ffmpeg
        Path(cmd[-1]).write_bytes(b"saida-pronta")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    res = executar_lote_pos_producao(
        [pod, reel_ok, reel_err],
        pasta_saida_base=saida,
        assets_dir=assets_vazio,
        caminho_registro=reg_path,
        run_fn=fake_run,
        which_fn=lambda b: b,
    )

    assert res["podcasts_ok"] == 1
    assert res["reels_ok"] == 1
    assert len(res["erros"]) == 1
    assert res["erros"][0]["arquivo"] == "Quebrado #1.mp4"
    assert (saida / "podcasts" / "Boletim #345_pronto.mp3").exists()
    assert (saida / "reels" / "Gol Contra #218_pronto.mp4").exists()
    # Com assets/ vazio, gera dicas amigáveis e NÃO aborta
    assert len(res["dicas_assets"]) == 3

    dados_reg = json.loads(reg_path.read_text(encoding="utf-8"))
    assert len(dados_reg["arquivos"]) == 2

    # CLI flags + fluxo --downloads interativo mockado
    args = orquestrador.parse_args(["--pos-producao", "--downloads", "--forcar"])
    assert args.pos_producao is True
    assert args.downloads is True
    assert args.forcar is True

    dl_pod = downloads / "Ata de Reunião #136.m4a"
    dl_pod.write_bytes(b"dl-audio")
    rc = executar_pos_producao(
        usar_downloads=True,
        sem_ui=True,
        interativo=True,
        pasta_downloads=downloads,
        pasta_saida=saida,
        pasta_assets=assets_vazio,
        caminho_registro=reg_path,
        input_fn=lambda _p: "1",
        run_fn=fake_run,
        which_fn=lambda b: b,
    )
    assert rc == 0
    assert (saida / "podcasts" / "Ata de Reunião #136_pronto.mp3").exists()
    out_cli = capsys.readouterr().out
    assert "\x1b[" not in out_cli
    assert "Ata de Reunião #136_pronto.mp3" in out_cli


def test_pos_producao_reel_corte_fixo_combinado_override_e_trava_video_curto(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(config, "REEL_CORTE_FINAL_SEGUNDOS", 2.8)
    video = tmp_path / "Boletim #346_corte.mp4"
    video.write_bytes(b"video")
    destino = tmp_path / "out.mp4"
    trilha = tmp_path / "trilha.mp3"
    trilha.write_bytes(b"mp3")
    card = tmp_path / "card_final.png"
    card.write_bytes(b"png")

    # 1) Sem silêncio detectado (vinheta com som do NotebookLM): aplica corte fixo de 2.8s (45.0 -> 42.2)
    dur_fixo, cortou_fixo = detectar_fim_fala_reel(
        video,
        duracao_total=45.0,
        run_fn=lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    assert cortou_fixo is True
    assert dur_fixo == 42.2

    # fade=t=out e afade=t=out sincronizados na nova duração cortada (42.2s -> st=41.850), com e sem trilha
    cmd_com = montar_comando_reel(video, destino, duracao_corte=dur_fixo, trilha=trilha, card_final=card)
    fc_com = cmd_com[cmd_com.index("-filter_complex") + 1]
    assert "trim=0:42.200" in fc_com
    assert "atrim=0:42.200" in fc_com
    assert "fade=t=out:st=41.850:d=0.35" in fc_com
    assert "afade=t=out:st=41.850:d=0.35" in fc_com
    assert "[v_main][a_main][v_card][a_card]concat=n=2:v=1:a=1[v_out][a_out]" in fc_com

    cmd_sem = montar_comando_reel(video, destino, duracao_corte=dur_fixo)
    fc_sem = cmd_sem[cmd_sem.index("-filter_complex") + 1]
    assert "fade=t=out:st=41.850:d=0.35" in fc_sem
    assert "afade=t=out:st=41.850:d=0.35[a_main]" in fc_sem

    # 2) Combinação com silencedetect: escolhe sempre min(fim_fala + 0.4, duracao - 2.8)
    dur_sil_menor, cortou_sil_menor = detectar_fim_fala_reel(
        video,
        duracao_total=45.0,
        run_fn=lambda *_a, **_kw: SimpleNamespace(
            returncode=0, stdout="", stderr="[silencedetect] silence_start: 40.0\n"
        ),
    )
    assert cortou_sil_menor is True
    assert dur_sil_menor == 40.4

    dur_vinheta_menor, cortou_vinheta_menor = detectar_fim_fala_reel(
        video,
        duracao_total=45.0,
        run_fn=lambda *_a, **_kw: SimpleNamespace(
            returncode=0, stdout="", stderr="[silencedetect] silence_start: 43.0\n"
        ),
    )
    assert cortou_vinheta_menor is True
    assert dur_vinheta_menor == 42.2

    # 3) Override com 0 desativa corte fixo (via parâmetro, CLI e executar_pos_producao)
    dur_zero, cortou_zero = detectar_fim_fala_reel(
        video,
        duracao_total=45.0,
        run_fn=lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="", stderr=""),
        corte_final_segundos=0.0,
    )
    assert cortou_zero is False
    assert dur_zero == 45.0

    args_zero = orquestrador.parse_args(["--pos-producao", "--corte-final", "0"])
    assert args_zero.corte_final == 0.0
    args_custom = orquestrador.parse_args(["--pos-producao", "--corte-final", "3.2"])
    assert args_custom.corte_final == 3.2

    fila = tmp_path / "fila"
    fila.mkdir()
    reel_fila = fila / "Teste #1.mp4"
    reel_fila.write_bytes(b"v")
    cmds_exec = []

    def run_exec(cmd, **_kw):
        cmds_exec.append(cmd)
        if cmd[0] == "ffprobe":
            return SimpleNamespace(returncode=0, stdout="45.0\n", stderr="")
        if "-f" in cmd and "null" in cmd:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        Path(cmd[-1]).write_bytes(b"out")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    rc_zero = executar_pos_producao(
        corte_final_segundos=0.0,
        sem_ui=True,
        interativo=False,
        pasta_fila=fila,
        pasta_saida=tmp_path / "out_zero",
        pasta_assets=tmp_path / "assets_vazio",
        caminho_registro=tmp_path / "reg_zero.json",
        run_fn=run_exec,
        which_fn=lambda b: b,
    )
    assert rc_zero == 0
    cmd_ff_zero = next(c for c in cmds_exec if c[0] == "ffmpeg" and "-filter_complex" in c)
    assert "trim=0:45.000" in cmd_ff_zero[cmd_ff_zero.index("-filter_complex") + 1]

    # 4) Trava de segurança em vídeo curto (< 3.0s após corte): ignora corte fixo e emite WARNING
    caplog.clear()
    with caplog.at_level("WARNING", logger="espelho_magico"):
        dur_curto, cortou_curto = detectar_fim_fala_reel(
            video,
            duracao_total=5.0,
            run_fn=lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="", stderr=""),
            corte_final_segundos=2.8,
        )
    assert cortou_curto is False
    assert dur_curto == 5.0
    assert any(rec.levelname == "WARNING" and "mínimo de 3.0s" in rec.message for rec in caplog.records)
