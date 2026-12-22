"""Testes automatizados (100% offline) da release v6.12."""
import datetime
import json
import random
from pathlib import Path

from espelho_magico import config
from espelho_magico.consolidacao import (
    condensar_listas_longas_materia,
    incorporar_destaques_curtos_no_giro,
    promover_subsecoes_desconexas,
)
from espelho_magico.memoria_editorial import (
    buscar_candidatos_callback_secao,
    filtrar_giro_contra_programas_donos_ptbr,
    indexar_markdown_memoria,
)
from espelho_magico.pipeline import ConfigGrupo, arbitrar_conflitos_rss_ptbr
from espelho_magico.prompt_renderer import (
    carregar_historico_dinamicas,
    listar_combinacoes_dinamicas,
    renderizar_todos_programas,
    sortear_dinamicas_programa,
    validar_todas_combinacoes_prompts,
)
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR


def test_versao_orquestrador_v612():
    assert VERSAO_ORQUESTRADOR.startswith("v6.1")


# --- Parte A.1: Isolamento bidirecional do The Out of Order Dispatch ---------


def test_isolamento_bidirecional_dispatch_callbacks(tmp_path):
    db = tmp_path / "memoria.db"
    indexar_markdown_memoria(
        "# December 18, 2026\n\n## Nvidia Launches Next Chip\n\nNvidia unveiled a new data center chip architecture costing $3 billion.\n",
        nome_arquivo="The Out of Order Dispatch #100.md",
        programa="The Out of Order Dispatch",
        caminho_db=db,
    )
    indexar_markdown_memoria(
        "# 18 de dezembro de 2026\n\n## Nvidia anuncia novo chip de data center\n\nA Nvidia revelou nova arquitetura de chips avaliada em US$ 3 bilhões.\n",
        nome_arquivo="Ata de Reunião #140.md",
        programa="Ata de Reunião",
        caminho_db=db,
    )

    cands_pt = buscar_candidatos_callback_secao(
        "Nvidia amplia fábrica de chips",
        "A Nvidia anunciou expansão produtiva de novos chips nesta semana.",
        programa_atual="Fechamento de Caixa",
        edicao_atual=198,
        data_atual_iso="2026-12-20",
        caminho_db=db,
        idioma="pt",
    )
    assert cands_pt
    assert all(reg["programa"] != "The Out of Order Dispatch" for reg, _ in cands_pt)

    cands_en = buscar_candidatos_callback_secao(
        "Nvidia expands chip factory",
        "Nvidia announced expanded production of next-gen chips this week.",
        programa_atual="The Out of Order Dispatch",
        edicao_atual=101,
        data_atual_iso="2026-12-20",
        caminho_db=db,
        idioma="en",
    )
    assert cands_en
    assert all(reg["programa"] == "The Out of Order Dispatch" for reg, _ in cands_en)


# --- Parte A.2: Arbitragem cruzada PT-BR (RSS + Giro) ------------------------


def test_arbitragem_rss_ptbr_atribui_ao_dono_e_ignora_dispatch():
    html_ctrl = (
        "<html><body><h1>Controle Quebrado</h1><hr/>"
        "<article data-url='https://site.com/serie-god-of-war'>"
        "<p><strong>[PRIORIDADE: DESTAQUE]</strong></p>"
        "<h2><a href='https://site.com/serie-god-of-war'>Série live-action de God of War define elenco no Prime Video</a></h2>"
        "<p>A adaptação em série de TV escolheu ator principal para a primeira temporada.</p>"
        "</article><hr/>"
        "<article data-url='https://site.com/patch-ps5'>"
        "<p><strong>[PRIORIDADE: DESTAQUE]</strong></p>"
        "<h2><a href='https://site.com/patch-ps5'>Novo patch de PS5 melhora FPS</a></h2>"
        "<p>Atualização de console corrige bugs de gameplay.</p>"
        "</article></body></html>"
    )
    html_pip = (
        "<html><body><h1>Pipoca Vencida</h1><hr/>"
        "<article data-url='https://site.com/serie-god-of-war'>"
        "<p><strong>[PRIORIDADE: DESTAQUE]</strong></p>"
        "<h2><a href='https://site.com/serie-god-of-war'>Série live-action de God of War define elenco no Prime Video</a></h2>"
        "<p>A adaptação em série de TV escolheu ator principal para a primeira temporada.</p>"
        "</article><hr/>"
        "<article data-url='https://site.com/oscar-2027'>"
        "<p><strong>[PRIORIDADE: DESTAQUE]</strong></p>"
        "<h2><a href='https://site.com/oscar-2027'>Filme brasileiro lidera apostas para o Oscar</a></h2>"
        "<p>Longa soma bilheteria recorde nos cinemas.</p>"
        "</article></body></html>"
    )
    html_en = (
        "<html><body><h1>The Out of Order Dispatch</h1><hr/>"
        "<article data-url='https://site.com/serie-god-of-war'>"
        "<p><strong>[PRIORIDADE: DESTAQUE]</strong></p>"
        "<h2><a href='https://site.com/serie-god-of-war'>God of War live-action series casts lead</a></h2>"
        "<p>TV adaptation moves forward at Prime Video.</p>"
        "</article></body></html>"
    )

    cfg_ctrl = ConfigGrupo("notícias de games", [{"origem": "rss", "conteudo_html": html_ctrl}], "Controle Quebrado", "Controle Quebrado #313.md")
    cfg_pip = ConfigGrupo("notícias de entretenimento", [{"origem": "rss", "conteudo_html": html_pip}], "Pipoca Vencida", "Pipoca Vencida #313.md")
    cfg_en = ConfigGrupo("peak", [{"origem": "rss", "conteudo_html": html_en}], "The Out of Order Dispatch", "The Out of Order Dispatch #101.md")

    res = arbitrar_conflitos_rss_ptbr([cfg_ctrl, cfg_pip, cfg_en])
    assert res["conflitos"] == 1
    assert "serie-god-of-war" not in cfg_ctrl.emails[0]["conteudo_html"]
    assert "patch-ps5" in cfg_ctrl.emails[0]["conteudo_html"]
    assert "serie-god-of-war" in cfg_pip.emails[0]["conteudo_html"]
    # Dispatch EN permanece 100% intacto.
    assert "serie-god-of-war" in cfg_en.emails[0]["conteudo_html"]


def test_filtrar_giro_boletim_contra_especializados_ptbr(tmp_path):
    db = tmp_path / "memoria.db"
    indexar_markdown_memoria(
        "# 19 de dezembro de 2026\n\n## Flamengo confirma renovação de Arrascaeta até 2028\n\nO clube carioca renovou o contrato de Arrascaeta por mais duas temporadas.\n",
        nome_arquivo="Gol Contra #228.md",
        programa="Gol Contra",
        caminho_db=db,
    )
    md_boletim = (
        "# 20 de dezembro de 2026\n\n"
        "## Congresso aprova votação da reforma tributária\n\n"
        "A Câmara concluiu a votação da regulamentação tributária na noite de ontem.\n\n"
        "## Giro de Notícias\n\n"
        "- **Flamengo:** O clube carioca renovou o contrato de Arrascaeta até 2028 por mais duas temporadas.\n"
        "- **Clima:** Frente fria derruba temperaturas no Sul do país neste domingo.\n"
    )
    out, info = filtrar_giro_contra_programas_donos_ptbr(
        md_boletim,
        programa="Boletim Fora de Ordem",
        edicao_atual=355,
        caminho_db=db,
    )
    assert len(info["removidos"]) == 1
    assert "Arrascaeta" not in out
    assert "Frente fria" in out
    assert "Congresso aprova votação" in out


# --- Parte A.3 e A.4: Wrapper, destaques curtos e listas longas --------------


def test_preserva_wrapper_indicacoes_de_entretenimento():
    md = (
        "# Boletim Fora de Ordem #355 — domingo, 20 de dezembro de 2026\n\n"
        "## Indicações de Entretenimento\n\n"
        "### Cinema\n\n"
        "O novo longa de ficção científica estreia nos cinemas nesta quinta-feira com direção elogiada.\n\n"
        "### Literatura\n\n"
        "A biografia histórica sobre o futebol paulista chega às livrarias com 420 páginas inéditas.\n"
    )
    out = promover_subsecoes_desconexas(md)
    linhas = [ln.strip() for ln in out.splitlines()]
    assert "## Indicações de Entretenimento" in linhas
    assert "### Cinema" in linhas
    assert "### Literatura" in linhas


def test_incorporar_destaques_curtos_no_giro_e_condensar_listas_longas():
    md_curto = (
        "# Controle Quebrado #313 — domingo, 20 de dezembro de 2026\n\n"
        "## Nintendo anuncia Direct especial de inverno\n\n"
        "A Nintendo confirmou uma transmissão de 40 minutos focada nos lançamentos de 2027 para o Switch 2.\n\n"
        "Segundo a empresa, mais de dez estúdios parceiros estarão presentes no evento marcado para janeiro.\n\n"
        "## Valve desenvolve Project Fex\n\n"
        "A Valve está financiando o emulador Project Fex para rodar jogos de PC em chips ARM.\n\n"
        "## Giro Rápido\n\n"
        "- **Xbox:** atualização libera novo modo de economia de energia.\n"
    )
    out_giro, st_giro = incorporar_destaques_curtos_no_giro(md_curto, idioma="pt")
    assert st_giro["absorvidos"] == 1
    assert "## Valve desenvolve Project Fex" not in out_giro
    assert "- **Valve desenvolve Project Fex:**" in out_giro

    nomes_40 = [f"Jogador{i} Silva" for i in range(1, 21)]
    md_lista = (
        "# Gol Contra #228 — domingo, 20 de dezembro de 2026\n\n"
        "## Brasileiros na história do Barcelona\n\n"
        f"Confira a lista completa de brasileiros: {', '.join(nomes_40)}.\n\n"
        "## Resultados Recentes\n\n"
        + "\n".join(f"- Jogo {i} 1 x 0 Rival {i}" for i in range(1, 15))
    )
    out_lista, st_lista = condensar_listas_longas_materia(md_lista, idioma="pt")
    assert st_lista["listas_condensadas"] == 1
    assert "além de outros 12 itens menores do período" in out_lista
    # Placares em Resultados Recentes permanecem 100% intactos.
    assert "- Jogo 14 1 x 0 Rival 14" in out_lista


# --- Parte B: Paridade, programas_permitidos, janela 3 ep, anti-colisão, 4500


def test_paridade_dinamicas_config_vs_json_e_filtros():
    cfg_json = json.loads(Path("config.json").read_text(encoding="utf-8"))
    din_json = json.loads(Path("prompts/dinamicas.json").read_text(encoding="utf-8"))
    assert cfg_json["prompts_dinamicas"] == din_json

    for prog_fora in ("Gol Contra", "Pipoca Vencida", "Controle Quebrado"):
        combos = listar_combinacoes_dinamicas("pt", nome_programa=prog_fora)
        assert all(ids["abertura"] != "fofoca_de_firma" for ids, _ in combos)
        assert all(ids["conducao"] != "efeito_domino" for ids, _ in combos)

    prog_cfg = json.loads(Path("prompts/programas.json").read_text(encoding="utf-8"))["programas"]
    assert "caça-níquel" not in prog_cfg["Pipoca Vencida"]["MULHER"].lower()
    assert "ego de ceo" not in prog_cfg["Hackeando o Problema"]["MULHER"].lower()
    assert "terrorismo comercial" not in prog_cfg["Hackeando o Problema"]["MULHER"].lower()
    assert "ego de ceo" not in prog_cfg["Alucinação Sintética"]["MULHER"].lower()

    todos = renderizar_todos_programas(incluir_externos=True)
    for termo_ban in ("puro suco de", "caça-níquel", "máquina de imprimir dinheiro", "terrorismo comercial", "português de boteco"):
        assert termo_ban in todos["Gol Contra"]
    assert "cash grab" in todos["The Out of Order Dispatch"]
    assert "money printing machine" in todos["The Out of Order Dispatch"]


def test_janela_3_episodios_e_anticolisao_ptbr_sem_afetar_dispatch(tmp_path):
    hist = tmp_path / "hist.json"
    dt = datetime.date(2026, 12, 20)
    rng = random.Random(42)

    aberturas_gol = []
    for _ in range(4):
        ids, _ = sortear_dinamicas_programa(
            "Gol Contra", idioma="pt", caminho_historico=hist, persistir=True, rng=rng, data_ref=dt
        )
        aberturas_gol.append(ids["abertura"])
    # Nas 4 primeiras rodadas com pool de 5 opções, nenhuma abertura repete dentro da janela de 3 episódios.
    assert len(set(aberturas_gol)) == 4

    # No mesmo dia, Pipoca Vencida evita a abertura e assinatura usadas por Gol Contra.
    ids_gol = carregar_historico_dinamicas(hist)["gol contra"]
    ids_pip, _ = sortear_dinamicas_programa(
        "Pipoca Vencida", idioma="pt", caminho_historico=hist, persistir=True, rng=rng, data_ref=dt
    )
    assert ids_pip["abertura"] != ids_gol["abertura"]
    assert ids_pip["assinatura"] != ids_gol["assinatura"]

    # Dispatch EN permanece independente.
    ids_en, _ = sortear_dinamicas_programa(
        "The Out of Order Dispatch", idioma="en", caminho_historico=hist, persistir=True, rng=rng, data_ref=dt
    )
    assert ids_en["abertura"]


def test_todos_os_combos_expandidos_ate_4500_e_extrator_ate_12000():
    resumo = validar_todas_combinacoes_prompts()
    assert len(resumo) == 10
    for prog, st in resumo.items():
        assert st["max_expandido"] <= 4500, f"{prog} expandido excedeu 4500 chars: {st['max_expandido']}"
    txt_extrator = Path("espelho_magico/prompts/espelho_magico.md").read_text(encoding="utf-8")
    assert len(txt_extrator) <= 12000
