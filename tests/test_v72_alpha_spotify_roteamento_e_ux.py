# -*- coding: utf-8 -*-
"""Testes unitários offline da release v7.2.0-alpha:
1) Geração local automática de Título + Descrição HTML do Spotify (validação, retry, fail-open, --sem-spotify, --dry-run).
2) Roteamento gemini-helium -> flash-lite nos papéis auxiliares JSON + circuit breaker compartilhado thread-safe.
3) Sugestão interativa segura (zero chute silencioso) para vídeos .mp4 genéricos em --pos-producao.
4) Tetos preventivos de UI no check_budgets.py + cache SHA-256 de sessão em validar_todas_combinacoes_prompts.
"""

from __future__ import annotations

import concurrent.futures
import io
import os
import shutil
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

import orquestrador
from espelho_magico import config
from espelho_magico.llm import EstadoCircuitBreakerGemini, GerenciadorGemini
from espelho_magico.memoria_editorial import julgar_callbacks_semanticos_em_lote
from espelho_magico.pipeline import ConfigGrupo, Opcoes, Pipeline, ResultadoGrupo, executar_pos_producao
from espelho_magico.pos_producao import (
    resolver_identidades_reels_lote,
    sugerir_episodios_turno_para_midia,
)
from espelho_magico.prompt_renderer import (
    estatisticas_cache_validacao_prompts,
    limpar_cache_validacao_prompts,
    validar_todas_combinacoes_prompts,
)
from espelho_magico.spotify_copy import (
    carregar_prompt_spotify,
    desescapar_cifroes_markdown_entrada,
    gerar_e_salvar_copy_spotify,
    validar_saida_spotify,
)
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR, UITerminal
from espelho_magico.validacao import auditar_consistencia_semantica_detalhado
from scripts.check_budgets import executar_check_budgets

ROOT = Path(__file__).resolve().parent.parent


def test_v72_versao_e_cli_flag_sem_spotify():
    assert VERSAO_ORQUESTRADOR.startswith("v7.")
    args_padrao = orquestrador.parse_args([])
    assert args_padrao.sem_spotify is False
    args_off = orquestrador.parse_args(["--sem-spotify"])
    assert args_off.sem_spotify is True


def test_v72_spotify_validacao_deterministica_pt_e_en():
    # Carregamento dos prompts oficiais preserva o exemplo interno único ```text com título + `<p>`.
    pr_pt = carregar_prompt_spotify("pt", base_dir=ROOT)
    pr_en = carregar_prompt_spotify("en", base_dir=ROOT)
    assert "```text" in pr_pt and "```html" not in pr_pt and "\n\n<p>" in pr_pt
    assert "```text" in pr_en and "```html" not in pr_en and "\n\n<p>" in pr_en
    assert not pr_pt.startswith("# ")

    # Desescape de cifrões no Markdown de entrada sem afetar texto normal.
    assert desescapar_cifroes_markdown_entrada(r"Multa de R\$ 13,3 milhões e CA\$ 50 ou \$10.") == (
        "Multa de R$ 13,3 milhões e CA$ 50 ou $10."
    )

    # Caso válido PT-BR
    resp_ok_pt = (
        "```text\n"
        "Flamengo corta R$ 40 milhões e Nvidia aluga chips — Gol Contra #233\n"
        "```\n\n"
        "```html\n"
        "<p>O Flamengo promete corte na carne para fechar a conta de R$ 90 milhões.</p>\n"
        "<p>Ainda tem bastidor financeiro da rodada e calendário apertado para janeiro.</p>\n"
        '<p>Deixe 5 estrelas, comente no Spotify e siga <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        "```"
    )
    v_pt = validar_saida_spotify(resp_ok_pt)
    assert v_pt["ok"] is True, v_pt["erros"]

    # Caso válido EN-CA (sufixo padronizado `— The Out of Order Dispatch #106` e moedas explícitas CA$/US$)
    resp_ok_en = (
        "```text\n"
        "Bank of Canada Holds Rates as Shopify Moves CA$2B — The Out of Order Dispatch #106\n"
        "```\n\n"
        "```html\n"
        "<p>Ottawa keeps borrowing costs frozen while retailers brace for Q1.</p>\n"
        "<p>Shopify shifts CA$2 billion in treasury reserves and Air Canada faces US$40 million claim.</p>\n"
        "<p>Drop 5 stars, leave a comment, and follow Central do Caos on Spotify.</p>\n"
        "```"
    )
    v_en = validar_saida_spotify(resp_ok_en, programa="The Out of Order Dispatch", numero_edicao=106, idioma="en")
    assert v_en["ok"] is True, v_en["erros"]

    # Violações determinísticas: título > 95, HTML no título, <b>/<ul>, R\$, emoji, citação [1]/(2)
    resp_ruim = (
        "```text\n"
        "<b>Título gigante</b> " + ("x" * 90) + " — Boletim #362\n"
        "```\n\n"
        "```html\n"
        "<p>Golpe inicial com R\\$ 10 milhões 🔥 [1].</p>\n"
        "<ul><li>Lista proibida (2)</li></ul>\n"
        "```"
    )
    v_ruim = validar_saida_spotify(resp_ruim)
    assert v_ruim["ok"] is False
    erros_join = " | ".join(v_ruim["erros"])
    assert "titulo_acima_95_chars" in erros_join
    assert "titulo_com_tag_html" in erros_join
    assert "tag_html_proibida:<ul>" in erros_join or "tag_html_proibida:<li>" in erros_join
    assert "cifrao_escapado_detectado" in erros_join
    assert "emoji_detectado" in erros_join
    assert "citacao_numerica_detectada" in erros_join


def test_v72_spotify_retry_corretivo_fail_open_dry_run_e_resumo(tmp_path):
    md_final = (
        "# Controle Quebrado #320 — domingo, 28 de dezembro de 2026\n\n"
        "## Capcom investe US\\$ 120 milhões em novo motor gráfico\n\n"
        "A empresa japonesa confirmou aporte de US\\$ 120 milhões para desenvolver sua próxima geração "
        "de tecnologia gráfica voltada a consoles de mesa e computadores pessoais a partir de 2027.\n\n"
        "Segundo comunicado oficial aos acionistas em Osaka, a nova arquitetura promete reduzir em 35% "
        "o tempo de compilação de shaders nos principais lançamentos globais do estúdio.\n"
    )
    chamadas_prompts = []

    def llm_corrige_no_retry(conteudo, prompt_sys):
        # O conteúdo enviado ao LLM já deve vir com US$ desescapado.
        assert "US$ 120 milhões" in conteudo
        assert r"US\$" not in conteudo
        chamadas_prompts.append(prompt_sys)
        if len(chamadas_prompts) == 1:
            return (
                "```text\nCapcom gasta US\\$ 120 milhões — Controle Quebrado #320\n```\n"
                "```html\n<p><b>Capcom</b> abre o cofre [1].</p>\n```",
                "gemini-helium",
            )
        assert "<correcao_obrigatoria>" in prompt_sys
        return (
            "```text\n"
            "Capcom torra US$ 120 milhões em novo motor — Controle Quebrado #320\n"
            "```\n\n"
            "```html\n"
            "<p>A Capcom resolveu trocar o motor da casa para encerrar os gargalos de desempenho.</p>\n"
            "<p>Também passamos pelo calendário de lançamentos de 2027 nos consoles.</p>\n"
            '<p>Deixe 5 estrelas e comente no Spotify, e siga <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
            "```",
            "gemini-3-flash-preview",
        )

    pasta_sp = tmp_path / "temp_prompts"
    res_ok = gerar_e_salvar_copy_spotify(
        md_final,
        programa="Controle Quebrado",
        nome_arquivo_md="Controle Quebrado #320.md",
        pasta_saida=pasta_sp,
        chamador_llm=llm_corrige_no_retry,
        base_dir=ROOT,
    )
    assert res_ok["sucesso"] is True
    assert res_ok["tentativas"] == 2
    arq_gerado = Path(res_ok["caminho"])
    assert arq_gerado == pasta_sp / "Controle Quebrado #320.spotify.txt"
    conteudo_salvo = arq_gerado.read_text(encoding="utf-8")
    assert "```" not in conteudo_salvo
    assert "=== " not in conteudo_salvo
    assert "\n\n<p>" in conteudo_salvo
    assert conteudo_salvo.startswith("Capcom torra US$ 120 milhões em novo motor — Controle Quebrado #320\n\n<p>")

    # Fail-open total quando a saída continua inválida após o retry (jamais levanta exceção).
    res_falha = gerar_e_salvar_copy_spotify(
        md_final,
        programa="Controle Quebrado",
        nome_arquivo_md="Controle Quebrado #321.md",
        pasta_saida=pasta_sp,
        chamador_llm=lambda _c, _p: ("sem blocos validos", "gemini-3.5-flash-lite"),
        base_dir=ROOT,
    )
    assert res_falha["sucesso"] is False
    assert res_falha["tentativas"] == 2
    assert not (pasta_sp / "Controle Quebrado #321.spotify.txt").exists()

    # Pipeline em --dry-run grava em `_dry_run` sem poluir a pasta principal, e --sem-spotify desativa.
    class FakeGeminiPipe:
        def __init__(self):
            self.chamadas_spotify = 0

        def gerar_texto_leve(self, conteudo, prompt_sistema, **_kwargs):
            self.chamadas_spotify += 1
            return (
                "```text\n"
                "Capcom investe US$ 120 milhões em motor inédito — Controle Quebrado #320\n"
                "```\n\n"
                "```html\n"
                "<p>A empresa aposta na nova geração gráfica para encerrar anos de reclamações técnicas.</p>\n"
                "<p>A edição ainda cobre os bastidores técnicos da janela de 2027.</p>\n"
                '<p>Avalie com 5 estrelas no Spotify e acompanhe <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
                "```",
                "gemini-3-flash-preview",
            )

    class FakeExtratorPipe:
        def __init__(self):
            self.gemini = FakeGeminiPipe()

        def definir_callback_evento(self, cb):
            pass

        def resetar_modelos_usados(self):
            pass

        def obter_modelos_usados(self):
            return ["gemini-3-flash-preview"]

        def extrair(self, *_a, **_kw):
            return md_final

    cfg_grp = ConfigGrupo(
        chave="notícias de games",
        emails=[{
            "id": "1",
            "assunto": "Games",
            "remetente": "rss@local",
            "data": "28/12/2026",
            "origem": "rss",
            "conteudo_html": "<article><h2>Capcom investe US$ 120 milhões</h2><p>Novo motor gráfico anunciado.</p></article>",
        }],
        titulo_base="Controle Quebrado",
        nome_final="Controle Quebrado #320.md",
    )
    ext_dry = FakeExtratorPipe()
    pipe_dry = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, sem_som=True, sem_memoria=True, extracao_json=False),
        extrator=ext_dry,
        drive_service=None,
        gmail_service=None,
    )
    pipe_dry.pasta_saida = tmp_path / "md_dry"
    pipe_dry.pasta_prompts_temp = tmp_path / "tp_principal" / "_dry_run"
    pipe_dry.pasta_cache_partes = tmp_path / "cache"
    res_grp = pipe_dry._executar_grupo_interno(cfg_grp, 0.0)
    assert res_grp.status == "dry"
    assert Path(res_grp.caminho_spotify) == (tmp_path / "tp_principal" / "_dry_run" / "Controle Quebrado #320.spotify.txt")
    assert Path(res_grp.caminho_spotify).is_file()
    assert not (tmp_path / "tp_principal" / "Controle Quebrado #320.spotify.txt").exists()

    # Exibição do caminho no resumo final da execução (plain / Rich).
    buf = io.StringIO()
    ui_plain = UITerminal(sem_ui=True, stream=buf)
    ui_plain.mostrar_resumo_final([ResultadoGrupo("Controle Quebrado #320", "dry", "ok", caminho_spotify=res_grp.caminho_spotify)], 2.0)
    saida_resumo = buf.getvalue()
    assert "Copy Spotify pronto" in saida_resumo
    assert res_grp.caminho_spotify in saida_resumo

    # Com --sem-spotify, zero chamadas ao gerador de Spotify.
    ext_off = FakeExtratorPipe()
    pipe_off = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, sem_som=True, sem_memoria=True, sem_spotify=True, extracao_json=False),
        extrator=ext_off,
        drive_service=None,
        gmail_service=None,
    )
    pipe_off.pasta_saida = tmp_path / "md_off"
    pipe_off.pasta_prompts_temp = tmp_path / "tp_off"
    pipe_off.pasta_cache_partes = tmp_path / "cache_off"
    res_off = pipe_off._executar_grupo_interno(cfg_grp, 0.0)
    assert res_off.caminho_spotify == ""
    assert ext_off.gemini.chamadas_spotify == 0


def test_v72_roteamento_helium_auxiliar_e_circuit_breaker_thread_safe():
    # 1) Juiz Memória e Auditor Semântico devem priorizar gemini-helium -> flash-lite -> gemini-3-flash-preview
    assert config.GEMINI_MODELOS_AUX_JSON[0] == "gemini-helium"
    assert "gemini-3.5-flash-lite" in config.GEMINI_MODELOS_AUX_JSON
    assert config.GEMINI_MODELOS_AUX_JSON[-1] == "gemini-3-flash-preview"

    chamadas_broker = []

    class FakeBrokerAux:
        def gerar_json(self, _payload, _prompt, **kwargs):
            chamadas_broker.append(kwargs)
            if kwargs.get("rotulo_log") == "Juiz Memória":
                return '{"julgamentos": [{"indice": 0, "aprovado": false, "resumo_limpo": "", "motivo": "distinto"}]}', "gemini-helium"
            return '{"erros": []}', "gemini-helium"

    broker_spy = FakeBrokerAux()
    julgar_callbacks_semanticos_em_lote(
        [{"indice": 0, "titulo_atual": "A", "lead_atual": "B", "candidato_titulo": "C", "candidato_texto": "D"}],
        gerenciador_gemini=broker_spy,
    )
    auditar_consistencia_semantica_detalhado(
        "# Programa #1 — 28/12/2026\n\n## Pauta\n\nTexto consistente.\n",
        gerenciador_gemini=broker_spy,
    )
    assert len(chamadas_broker) == 2
    for kw in chamadas_broker:
        assert kw["preferir_leve"] is False
        assert kw["modelos"][0] == "gemini-helium"
        assert kw["modelos"][1] == "gemini-3.5-flash-lite"
        assert kw["modelos"][-1] == "gemini-3-flash-preview"

    # 2) Circuit breaker compartilhado thread-safe: 1 único 504/timeout na thread A protege imediatamente a thread B!
    relogio = [100.0]
    estado_compartilhado = EstadoCircuitBreakerGemini()
    lock_cont = threading.Lock()
    tentativas_por_modelo = {"gemini-helium": 0, "gemini-3.5-flash-lite": 0}
    evento_helium_falhou = threading.Event()

    class FakeModelsConcorrente:
        def __init__(self, chave):
            self.chave = chave

        def generate_content(self, *, model, contents, config):
            _ = (contents, config)
            with lock_cont:
                tentativas_por_modelo[model] = tentativas_por_modelo.get(model, 0) + 1
            if model == "gemini-helium":
                raise RuntimeError("504 DEADLINE_EXCEEDED: Deadline expired before operation could complete.")
            return SimpleNamespace(text='{"erros": []}', candidates=[])

    def _criar_broker():
        return GerenciadorGemini(
            api_keys=["k1", "k2"],
            modelos=["gemini-3-flash-preview", "gemini-helium", "gemini-3.5-flash-lite"],
            client_factory=lambda k: SimpleNamespace(models=FakeModelsConcorrente(k)),
            clock=lambda: relogio[0],
            cooldown_429=60,
            cooldown_503=90,
            cooldown_503_aux=20,
            limiar_cb_aux=1,
            estado_cb=estado_compartilhado,
        )

    broker_w1 = _criar_broker()
    broker_w2 = _criar_broker()

    def worker_a():
        res = broker_w1.gerar_json(
            "{}",
            "sys",
            modelos=["gemini-helium", "gemini-3.5-flash-lite"],
            preferir_leve=False,
            rotulo_log="WorkerA",
        )
        evento_helium_falhou.set()
        return res

    def worker_b():
        evento_helium_falhou.wait(timeout=3.0)
        return broker_w2.gerar_json(
            "{}",
            "sys",
            modelos=["gemini-helium", "gemini-3.5-flash-lite"],
            preferir_leve=False,
            rotulo_log="WorkerB",
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(worker_a)
        fb = pool.submit(worker_b)
        ra = fa.result()
        rb = fb.result()

    assert ra == ('{"erros": []}', "gemini-3.5-flash-lite")
    assert rb == ('{"erros": []}', "gemini-3.5-flash-lite")
    # Worker A bateu 1 vez no helium (504 -> circuit breaker global imediato); Worker B pulou helium em 0ms!
    assert tentativas_por_modelo["gemini-helium"] == 1
    assert tentativas_por_modelo["gemini-3.5-flash-lite"] == 2


def test_v72_pos_producao_sugestao_segura_mp4_generico(tmp_path, caplog):
    pasta_md = tmp_path / "resultados_markdown"
    pasta_pr = tmp_path / "temp_prompts"
    pasta_dl = tmp_path / "Downloads"
    pasta_assets = tmp_path / "assets"
    (pasta_assets / "capas").mkdir(parents=True)
    pasta_md.mkdir()
    pasta_pr.mkdir()
    pasta_dl.mkdir()

    for slug, cor in (("controle_quebrado", (20, 90, 200)), ("pipoca_vencida", (180, 40, 80))):
        Image.new("RGB", (400, 400), color=cor).save(pasta_assets / "capas" / f"{slug}.png")

    agora = time.time()
    ep1 = pasta_md / "Pipoca Vencida #320.md"
    ep1.write_text("# Pipoca Vencida #320\n", encoding="utf-8")
    os.utime(ep1, (agora - 900, agora - 900))  # 15 min antes

    ep2 = pasta_md / "Controle Quebrado #320.md"
    ep2.write_text("# Controle Quebrado #320\n", encoding="utf-8")
    os.utime(ep2, (agora - 180, agora - 180))  # 3 min antes (mais próximo do vídeo!)

    vid_gen = pasta_dl / "Video Overview.mp4"
    vid_gen.write_bytes(b"mp4-generico")
    os.utime(vid_gen, (agora, agora))

    # 1) Ranking por proximidade de timestamp traz Controle Quebrado #320 em [1] e Pipoca Vencida #320 em [2].
    sugs = sugerir_episodios_turno_para_midia(vid_gen, pasta_resultados=pasta_md, pasta_prompts=pasta_pr)
    assert [s["rotulo"] for s in sugs] == ["Controle Quebrado #320", "Pipoca Vencida #320"]

    # 2) Modo --sem-interacao: NUNCA chuta, emite aviso claro e retorna (None, None, None).
    caplog.clear()
    with caplog.at_level("WARNING", logger="EspelhoMagico"):
        res_ni = resolver_identidades_reels_lote(
            [vid_gen],
            interativo=False,
            pasta_resultados=pasta_md,
            pasta_prompts=pasta_pr,
            run_fn=lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="", stderr=""),
        )
    assert res_ni[str(vid_gen.resolve())] == (None, None, None)
    assert any("--sem-interacao" in r.message for r in caplog.records)

    # 3) Modo interativo com AMBIGUIDADE (2 episódios no turno) + Enter vazio: NUNCA chuta, pula card com aviso!
    caplog.clear()
    linhas_menu = []
    with caplog.at_level("WARNING", logger="EspelhoMagico"):
        res_amb = resolver_identidades_reels_lote(
            [vid_gen],
            interativo=True,
            pasta_resultados=pasta_md,
            pasta_prompts=pasta_pr,
            input_fn=lambda _p: "",
            output_fn=linhas_menu.append,
            run_fn=lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="", stderr=""),
        )
    assert res_amb[str(vid_gen.resolve())] == (None, None, None)
    assert any("sugestão pré-selecionada" in ln and "Controle Quebrado #320" in ln for ln in linhas_menu)
    assert any("Ambiguidade sem confirmação" in r.message for r in caplog.records)

    # 4) Modo interativo escolhendo explicitamente '2' -> confirma Pipoca Vencida #320 e gera card final no Reel!
    respostas_iter = iter(["1", "2"])  # '1' seleciona o take em Downloads; '2' escolhe Pipoca Vencida #320 para o card!

    def fake_run_ff(cmd, **_kw):
        if cmd[0] == "ffprobe":
            if "format_tags=title" in " ".join(cmd):
                return SimpleNamespace(returncode=0, stdout="\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="42.0\n", stderr="")
        if "-f" in cmd and "null" in cmd:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        Path(cmd[-1]).write_bytes(b"mp4-final")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    saida_pos = tmp_path / "saida_pos"
    rc = executar_pos_producao(
        usar_downloads=True,
        sem_ui=True,
        interativo=True,
        pasta_downloads=pasta_dl,
        pasta_saida=saida_pos,
        pasta_assets=pasta_assets,
        pasta_resultados=pasta_md,
        pasta_prompts=pasta_pr,
        caminho_registro=tmp_path / "reg.json",
        input_fn=lambda _p: next(respostas_iter),
        run_fn=fake_run_ff,
        which_fn=lambda b: b,
    )
    assert rc == 0
    assert (saida_pos / "reels" / "Video Overview_pronto.mp4").is_file()


def test_v72_check_budgets_tetos_ui_e_cache_sha256_validacao_prompts(tmp_path):
    # 1) check_budgets real passa com os novos tetos de video_curto e legenda_instagram.
    rc, linhas = executar_check_budgets(ROOT)
    texto_rel = "\n".join(linhas)
    assert rc == 0, texto_rel
    assert "[Prompts operacionais UI (NotebookLM Video & Chat)]" in texto_rel
    assert "video_curto_pt_br_universal.md: bloco=" in texto_rel
    assert "legenda_instagram_pt_br_universal.md: bloco=" in texto_rel

    # Simula estouro do bloco copiável de legenda_instagram em tmp_path.
    (tmp_path / "espelho_magico" / "prompts").mkdir(parents=True)
    for nome in ("espelho_magico.md", "espelho_magico_en.md", "unificacao.md", "unificacao_en.md", "triagem_lote.md"):
        (tmp_path / "espelho_magico" / "prompts" / nome).write_text("ok", encoding="utf-8")
    shutil.copytree(ROOT / "prompts", tmp_path / "prompts")
    shutil.copy2(ROOT / "config.json", tmp_path / "config.json")
    (tmp_path / "prompts" / "legenda_instagram_pt_br_universal.md").write_text(
        "# Legenda\n\n```text\n" + ("x" * 3900) + "\n```\n",
        encoding="utf-8",
    )
    rc_fail, linhas_fail = executar_check_budgets(tmp_path)
    assert rc_fail != 0
    assert any("legenda_instagram_pt_br_universal.md (bloco copiar)" in ln and "[FALHA]" in ln for ln in linhas_fail)

    # 2) Cache de sessão SHA-256 em validar_todas_combinacoes_prompts: hit imediato e invalidação por conteúdo.
    limpar_cache_validacao_prompts()
    st0 = estatisticas_cache_validacao_prompts()
    assert st0 == {"hits": 0, "misses": 0, "entradas": 0}

    r1 = validar_todas_combinacoes_prompts()
    st1 = estatisticas_cache_validacao_prompts()
    assert st1["misses"] == 1 and st1["hits"] == 0 and st1["entradas"] == 1

    r2 = validar_todas_combinacoes_prompts()
    st2 = estatisticas_cache_validacao_prompts()
    assert st2["misses"] == 1 and st2["hits"] == 1
    assert r1 == r2

    # Alterar 1 byte no template_base em tmp_path muda o SHA-256 e força nova validação (miss).
    tpl_custom = tmp_path / "prompts" / "template_base.txt"
    tpl_custom.write_text(tpl_custom.read_text(encoding="utf-8").rstrip() + "\n", encoding="utf-8")
    validar_todas_combinacoes_prompts(
        caminho_template=tpl_custom,
        caminho_programas=tmp_path / "prompts" / "programas.json",
        caminho_dinamicas=tmp_path / "prompts" / "dinamicas.json",
        base_dir=tmp_path,
    )
    st3 = estatisticas_cache_validacao_prompts()
    assert st3["misses"] == 2
