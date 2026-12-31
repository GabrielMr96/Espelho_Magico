# -*- coding: utf-8 -*-
"""Testes unitários offline da release v7.3.1-alpha (Lote Seguro Pré-Virada + BL-025)."""

from __future__ import annotations

import datetime
import json
from pathlib import Path

from espelho_magico import config
from espelho_magico.consolidacao import (
    aplicar_cabecalho_edicao,
    desescapar_cifroes_moeda_markdown,
    remover_enquetes_e_feedback_newsletter,
    remover_tag_entidade_redundante_na_frase,
    sanear_bastidores_prosa,
    sanear_mecanismo_prosa,
)
from espelho_magico.extrator_v7 import EdicaoEstruturadaV7, ItemGiroV7, montar_prompt_extracao_v7
from espelho_magico.futebol import formatar_resultados
from espelho_magico.grounding import _vinculo_redundante_na_frase
from espelho_magico.memoria_editorial import (
    buscar_candidatos_callback_secao,
    indexar_markdown_memoria,
)
from espelho_magico.pos_producao import buscar_capa_programa
from espelho_magico.renderizador_v7 import renderizar_edicao_v7
from espelho_magico.spotify_copy import (
    _montar_instrucao_retry_spotify,
    gerar_e_salvar_copy_spotify,
)
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import (
    _PROMPT_AUDITOR_SEMANTICO,
    _numeros,
    auto_reparar_qa_cirurgico,
    encontrar_blocos_lista_extensa,
    reestruturar_listas_extensas_detalhado,
)
from espelho_magico.web_sources import (
    _texto_edicoes_da_data,
    eh_fora_de_escopo_programa,
)

ROOT = Path(__file__).resolve().parent.parent


def test_v73_1_versao_e_h1_interno_limpo_com_glob_temporada(tmp_path):
    assert VERSAO_ORQUESTRADOR.startswith("v7.3.")

    # H1 interno não deve carregar tag T3/S2, preservando apenas o nome do programa + #N.
    md_pt = "# 1 de janeiro de 2027\n\n## Pauta A\n\nConteúdo factual.\n"
    out_pt = aplicar_cabecalho_edicao(md_pt, "Boletim Fora de Ordem T3 #1.md", idioma="pt")
    assert out_pt.splitlines()[0].startswith("# Boletim Fora de Ordem #1 — ")
    assert "T3" not in out_pt.splitlines()[0]

    md_en = "# January 1, 2027\n\n## Lead Story\n\nFactual copy.\n"
    out_en = aplicar_cabecalho_edicao(md_en, "The Out of Order Dispatch S2 #1.md", idioma="en")
    assert out_en.splitlines()[0].startswith("# The Out of Order Dispatch #1 — ")
    assert "S2" not in out_en.splitlines()[0]

    # _texto_edicoes_da_data deve localizar edições `T3 #1` via glob `*#*.md` mesmo com legado `#1`.
    pasta = tmp_path / "resultados_markdown"
    pasta.mkdir()
    (pasta / "Boletim Fora de Ordem #1.md").write_text(
        "# Boletim Fora de Ordem #1 — 1 de janeiro de 2025\n\n## Legado\n\nAntigo.\n",
        encoding="utf-8",
    )
    (pasta / "Boletim Fora de Ordem T3 #1.md").write_text(
        "# Boletim Fora de Ordem #1 — 1 de janeiro de 2027\n\n## Ano Novo\n\nConteúdo 2027.\n",
        encoding="utf-8",
    )
    texto_2027 = _texto_edicoes_da_data(pasta, "Boletim Fora de Ordem", datetime.date(2027, 1, 1))
    assert "conteúdo 2027." in texto_2027
    assert "antigo." not in texto_2027


def test_v73_1_capa_fallback_institucional_e_fail_open(tmp_path):
    assets_vazio = tmp_path / "vazio"
    (assets_vazio / "capas").mkdir(parents=True)
    assert buscar_capa_programa("gol-contra", assets_vazio) is None

    assets_inst = tmp_path / "inst"
    capas_inst = assets_inst / "capas"
    capas_inst.mkdir(parents=True)
    fallback = capas_inst / "central_do_caos.png"
    fallback.write_bytes(b"png")
    assert buscar_capa_programa("gol-contra", assets_inst) == fallback

    especifica = capas_inst / "gol_contra.png"
    especifica.write_bytes(b"png-gol")
    assert buscar_capa_programa("gol-contra", assets_inst) == especifica

    # Aliases curtos (ex.: `gol.jpeg`, `dispatch.jpeg` e fallback institucional `central.jpeg`).
    assets_curtos = tmp_path / "curtos"
    capas_curtos = assets_curtos / "capas"
    capas_curtos.mkdir(parents=True)
    gol_curto = capas_curtos / "gol.jpeg"
    gol_curto.write_bytes(b"jpg-gol")
    dispatch_curto = capas_curtos / "dispatch.jpeg"
    dispatch_curto.write_bytes(b"jpg-dispatch")
    central_curto = capas_curtos / "central.jpeg"
    central_curto.write_bytes(b"jpg-central")
    assert buscar_capa_programa("gol-contra", assets_curtos) == gol_curto
    assert buscar_capa_programa("the_out_of_order_dispatch", assets_curtos) == dispatch_curto
    assert buscar_capa_programa("programa-sem-capa-especifica", assets_curtos) == central_curto


def test_v73_1_tns_better_work_polling_desativado_mas_gmail_mapeado():
    assert config.MAPEAMENTO_PREFIXOS.get("tns better work") == "Ata de Reunião"
    assert "tns better work" not in config.FONTES_WEB
    assert "tns better work" not in config.FONTES_SEM_RESTRICAO_TURNO


def test_v73_1_bl009_spotify_retry_excesso_e_tolerancia_135(tmp_path):
    # Mensagem de retry deve apontar exatamente quantos caracteres sobraram no P1.
    instr = _montar_instrucao_retry_spotify(
        ["p1_acima_120_chars(126)"],
        "```text\nTítulo Teste — Boletim Fora de Ordem #1\n```\n```html\n<p>Texto.</p>\n```",
        programa="Boletim Fora de Ordem",
        numero_edicao=1,
        max_chars_p1=120,
    )
    assert "126 caracteres" in instr and "EXATOS 6 caractere(s)" in instr

    md_base = (
        "# Boletim Fora de Ordem #366 — 31 de dezembro de 2026\n\n"
        "## Estatais batem recorde de déficit em 2026\n\n"
        "As estatais federais fecharam o ano com déficit de R$ 9 bilhões.\n"
    )

    # P1 com 126 chars (<= 135) + P3 com falha isolada após retry: deve salvar combinando tolerância + fallback P3.
    p1_126 = "A" * 126
    assert len(p1_126) == 126
    chamadas_ok = {"n": 0}

    def _llm_126(_prompt, _modelo=None, _timeout=None):
        chamadas_ok["n"] += 1
        return (
            "```text\n"
            "Estatais fecham 2026 com déficit de R$ 9 bi — Boletim Fora de Ordem #366\n"
            "```\n"
            "```html\n"
            f"<p>{p1_126}</p>\n"
            "<p>Os números federais aumentam a pressão sobre o orçamento de 2027.</p>\n"
            "<p>Confira tudo no Spotify</p>\n"
            "```"
        )

    res_ok = gerar_e_salvar_copy_spotify(
        md_base,
        programa="Boletim Fora de Ordem",
        nome_arquivo_md="Boletim Fora de Ordem #366.md",
        pasta_saida=tmp_path,
        idioma="pt",
        numero_edicao=366,
        chamador_llm=_llm_126,
        max_retries=1,
    )
    assert chamadas_ok["n"] == 2
    assert res_ok["sucesso"] is True
    assert res_ok["fallback_p3_aplicado"] is True
    assert "@centraldocaos.pod" in res_ok["html"]

    # P1 com 136 chars (> 135): deve ser rejeitado mesmo pós-retry (sem truncar por regex).
    p1_136 = "B" * 136
    assert len(p1_136) == 136

    def _llm_136(_prompt, _modelo=None, _timeout=None):
        return (
            "```text\n"
            "Estatais fecham 2026 com déficit de R$ 9 bi — Boletim Fora de Ordem #366\n"
            "```\n"
            "```html\n"
            f"<p>{p1_136}</p>\n"
            "<p>Os números federais aumentam a pressão sobre o orçamento de 2027.</p>\n"
            '<p>Ouça no Spotify e siga <a href="https://instagram.com/centraldocaos.pod">@centraldocaos.pod</a>. Comenta aí!</p>\n'
            "```"
        )

    res_rej = gerar_e_salvar_copy_spotify(
        md_base,
        programa="Boletim Fora de Ordem",
        nome_arquivo_md="Boletim Fora de Ordem #366.md",
        pasta_saida=tmp_path / "rej",
        idioma="pt",
        numero_edicao=366,
        chamador_llm=_llm_136,
        max_retries=1,
    )
    assert res_rej["sucesso"] is False
    assert any(e.startswith("p1_acima_120_chars") for e in res_rej["erros"])


def test_v73_1_bl017_giro_plano_ate_12_bullets_sem_lista_longa():
    assert config.CONSOLIDACAO_GIRO_MAX_BULLETS_SEM_H3 == 12
    itens = [
        ItemGiroV7(
            categoria="Negócios e Mercado" if i < 6 else "Tecnologia e Segurança",
            rotulo=f"Empresa {i}",
            texto=f"Anunciou resultado de R$ {i + 1}0 milhões no trimestre.",
        )
        for i in range(12)
    ]
    ed = EdicaoEstruturadaV7(data_cabecalho="31 de dezembro de 2026", materias=[], giro_rapido=itens)
    md = renderizar_edicao_v7(ed, programa="Ata de Reunião", idioma="pt")
    assert "## Giro Rápido" in md
    assert "### " not in md
    assert encontrar_blocos_lista_extensa(md, min_bullets=10) == []

    # reestruturar_listas_extensas_detalhado não deve acionar LLM para Giro com 12 bullets.
    chamou_llm = {"v": False}
    md_out, info = reestruturar_listas_extensas_detalhado(
        md,
        reestruturar=lambda *_a, **_kw: chamou_llm.__setitem__("v", True) or "",
        min_bullets=13,
    )
    assert chamou_llm["v"] is False
    assert info["blocos_corrigidos"] == 0
    assert md_out == md


def test_v73_1_bl023_cifroes_sem_escape_preservando_codigo_e_numeros():
    assert config.CONSOLIDACAO_ESCAPAR_CIFROES_SAIDA is False
    bruto = (
        "O contrato somou R\\$ 1,2 bilhão e US\\$ 300 milhões (alta de \\$50).\n\n"
        "```bash\n"
        "echo R\\$ 10\n"
        "```\n"
        "Inline `US\\$ 20` fica intocado.\n"
    )
    limpo = desescapar_cifroes_moeda_markdown(bruto)
    assert "R$ 1,2 bilhão" in limpo
    assert "US$ 300 milhões" in limpo
    assert "($50)" in limpo or "alta de $50" in limpo
    assert "echo R\\$ 10" in limpo
    assert "`US\\$ 20`" in limpo
    assert _numeros("Receita de R$ 1,2 bilhão e US$ 300 milhões.") == _numeros(
        "Receita de R\\$ 1,2 bilhão e US\\$ 300 milhões."
    )


def test_v73_1_bl010_saneamento_headings_e_preservacao_aspas():
    md = (
        "# Controle Quebrado #322\n\n"
        "### Regras rígidas de sigilo e relatos de bastidores\n\n"
        'O diretor afirmou que "os bastidores do estúdio eram caóticos", mas os bastidores da negociação avançaram.\n\n'
        "## O ecossistema de mecânicas do jogo\n\n"
        'Ele explicou: "a mecânica de combate é única". As mecânicas de decoração de interiores agradaram.\n'
    )
    saneado = sanear_mecanismo_prosa(sanear_bastidores_prosa(md), idioma="pt")
    assert "### Regras rígidas de sigilo e relatos de bastidores" not in saneado
    assert saneado.splitlines()[2].startswith("### ")
    assert '"os bastidores do estúdio eram caóticos"' in saneado
    assert "ecossistema" not in saneado.splitlines()[6].lower()
    assert "mecânicas" not in saneado.splitlines()[6].lower()
    assert '"a mecânica de combate é única"' in saneado
    assert "dinâmicas de decoração de interiores" in saneado


def test_v73_1_bl019_futebol_filtra_data_brt():
    dados_mock = {
        "leagues": [{"name": "English Premier League", "slug": "eng.1"}],
        "events": [
            {
                # 2026-12-29T01:30:00Z == 2026-12-28 22:30 BRT (deve ser excluído ao pedir 29/12).
                "date": "2026-12-29T01:30:00Z",
                "status": {"type": {"completed": True, "state": "post"}},
                "season": {"slug": "regular-season"},
                "links": [{"href": "https://www.espn.com/soccer/league/eng.1"}],
                "competitions": [
                    {
                        "competitors": [
                            {"homeAway": "home", "team": {"displayName": "Flamengo", "shortDisplayName": "Flamengo"}, "score": "2"},
                            {"homeAway": "away", "team": {"displayName": "Palmeiras", "shortDisplayName": "Palmeiras"}, "score": "1"},
                        ]
                    }
                ],
                "league": {"name": "Premier League", "slug": "eng.1"},
            },
            {
                # 2026-12-29T20:00:00Z == 2026-12-29 17:00 BRT (deve ser incluído).
                "date": "2026-12-29T20:00:00Z",
                "status": {"type": {"completed": True, "state": "post"}},
                "season": {"slug": "regular-season"},
                "links": [{"href": "https://www.espn.com/soccer/league/eng.1"}],
                "competitions": [
                    {
                        "competitors": [
                            {"homeAway": "home", "team": {"displayName": "Arsenal", "shortDisplayName": "Arsenal"}, "score": "3"},
                            {"homeAway": "away", "team": {"displayName": "Chelsea", "shortDisplayName": "Chelsea"}, "score": "0"},
                        ]
                    }
                ],
                "league": {"name": "Premier League", "slug": "eng.1"},
            },
        ],
    }
    bloco = formatar_resultados(dados_mock, datetime.date(2026, 12, 29))
    assert "Arsenal" in bloco and "Chelsea" in bloco
    assert "Flamengo" not in bloco and "Palmeiras" not in bloco


def test_v73_1_bl020_grounding_e_limpeza_clube_redundante_na_frase():
    frase_bayern = "O goleiro Manuel Neuer, do Bayern de Munique, renovou contrato."
    ini_b = frase_bayern.index("Manuel Neuer")
    assert _vinculo_redundante_na_frase(
        frase_bayern, ini_b, ini_b + len("Manuel Neuer"), "Bayern de Munique", titulo_h2="Mercado Europeu"
    ) is True

    frase_braga = "Riquelme Felipe acertou sua saída ao Bragantino na janela."
    ini_r = frase_braga.index("Riquelme Felipe")
    assert _vinculo_redundante_na_frase(
        frase_braga, ini_r, ini_r + len("Riquelme Felipe"), "Red Bull Bragantino", titulo_h2="Transferências"
    ) is True

    md_sujo = "Riquelme Felipe (Red Bull Bragantino) ao Bragantino e Manuel Neuer (Bayern de Munique), do Bayern de Munique.\n"
    md_limpo = remover_tag_entidade_redundante_na_frase(md_sujo)
    assert "Riquelme Felipe (Red Bull Bragantino)" not in md_limpo
    assert "Manuel Neuer (Bayern de Munique)" not in md_limpo
    assert "Riquelme Felipe ao Bragantino" in md_limpo


def test_v73_1_bl003_e_bl004_temporal_auto_reparo_e_d1_fechamento():
    assert "D-1" in _PROMPT_AUDITOR_SEMANTICO["pt"] and "Fechamento de Caixa" in _PROMPT_AUDITOR_SEMANTICO["pt"]
    assert "D-1" in _PROMPT_AUDITOR_SEMANTICO["en"]

    md = (
        "# Fechamento de Caixa #203 — 29 de dezembro de 2026\n\n"
        "## Commodities e Câmbio\n\n"
        "O ouro encerrou 2024 em alta de 12%, enquanto o euro recuou 1,5% no ano.\n"
    )
    alertas = [
        {
            "nivel": "erro",
            "codigo": "contradicao_temporal",
            "msg": "Ano incorreto: 2024 deveria ser 2026 no fechamento anual.",
        }
    ]

    def _repara_ano(_payload, _prompt):
        return (
            "# Fechamento de Caixa #203 — 29 de dezembro de 2026\n\n"
            "## Commodities e Câmbio\n\n"
            "O ouro encerrou 2026 em alta de 12%, enquanto o euro recuou 1,5% no ano.\n"
        )

    reparado, info = auto_reparar_qa_cirurgico(
        md,
        alertas,
        idioma="pt",
        nome="Fechamento de Caixa #203",
        programa="Fechamento de Caixa",
        reparar_ia=_repara_ano,
        max_tentativas=1,
    )
    assert info["aceito"] is True
    assert "encerrou 2026" in reparado
    assert "2024" not in reparado


def test_v73_1_bl021_estatisticas_oca_callback_entidade_e_autopromo_3112(tmp_path):
    # Seção Estatísticas e Curiosidades oca (sem números reais) + autopromo 31/12 devem sumir.
    md_sujo = (
        "# Fechamento de Caixa #205 — 31 de dezembro de 2026\n\n"
        "## Alta do dólar no fechamento\n\n"
        "O dólar subiu 0,8% e fechou em R$ 6,15.\n\n"
        "## Estatísticas e Curiosidades\n\n"
        "- A participação internacional pode ser conferida no gráfico abaixo.\n"
        "- O desempenho histórico do índice aparece na tabela ilustrada.\n\n"
        "## THE PAPER: conheça a nova edição da the news MONEY\n\n"
        "Assine agora e compartilhe com amigos.\n\n"
        "## The Peak's Hot or Not 2027\n\n"
        "Vote no nosso Year-End News Quiz especial.\n"
    )
    limpo = remover_enquetes_e_feedback_newsletter(md_sujo)
    assert "Estatísticas e Curiosidades" not in limpo
    assert "THE PAPER" not in limpo
    assert "Hot or Not" not in limpo
    assert "Year-End News Quiz" not in limpo
    assert "Alta do dólar no fechamento" in limpo

    # Memória editorial: título genérico bloqueado e exige entidade específica compartilhada.
    db_path = tmp_path / "memoria.db"
    indexar_markdown_memoria(
        "# Boletim Fora de Ordem #358 — 23 de dezembro de 2026\n\n"
        "## Estatísticas e Curiosidades\n\n"
        "A Curiosidade envolve Petrobras e dividendos extraordinários de R$ 20 bilhões.\n\n"
        "## Nvidia fecha acordo de chips com a Microsoft\n\n"
        "A Nvidia anunciou parceria de US$ 10 bilhões para entrega de GPUs Blackwell.\n",
        programa="Boletim Fora de Ordem",
        edicao=358,
        data_iso="2026-12-23",
        caminho_db=db_path,
    )
    cands_gen = buscar_candidatos_callback_secao(
        "Estatísticas e Curiosidades",
        "Diversos números de encerramento do ano no varejo e indústria.",
        programa_atual="Fechamento de Caixa",
        edicao_atual=205,
        data_atual_iso="2026-12-31",
        caminho_db=db_path,
    )
    assert cands_gen == []

    cands_ok = buscar_candidatos_callback_secao(
        "Nvidia amplia produção de chips Blackwell",
        "A Nvidia confirmou novo lote das GPUs Blackwell para 2027.",
        programa_atual="Fechamento de Caixa",
        edicao_atual=205,
        data_atual_iso="2026-12-31",
        caminho_db=db_path,
    )
    assert any("Nvidia" in c[0]["titulo_secao"] for c in cands_ok)


def test_v73_1_bl024_pipoca_tv_ratings_nao_eh_game_puro():
    fora, motivo = eh_fora_de_escopo_programa(
        "TV Ratings: Kennedy Center Honors Rise in Return to Sunday Berth",
        url="https://variety.com/2026/tv/news/tv-ratings-kennedy-center-honors-123/",
        corpo="Broadcast numbers climbed on Sunday night according to Nielsen.",
        programa="Pipoca Vencida",
    )
    assert fora is False, f"Falso positivo de escopo: {motivo}"


def test_v73_1_bl015_prompts_sem_direcao_vazada_e_trava_epiteto():
    tpl = (ROOT / "prompts" / "template_base.txt").read_text(encoding="utf-8").lower()
    assert "corte seco" not in tpl

    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    din = json.loads((ROOT / "prompts" / "dinamicas.json").read_text(encoding="utf-8"))
    assert "bomb question" not in json.dumps(cfg["prompts_dinamicas"], ensure_ascii=False).lower()
    assert "bomb question" not in json.dumps(din, ensure_ascii=False).lower()

    reels = (ROOT / "prompts" / "video_curto_pt_br_universal.md").read_text(encoding="utf-8").lower()
    assert "conta mental" in reels
    assert "nome exato do programa" in reels

    esp = (ROOT / "espelho_magico" / "prompts" / "espelho_magico.md").read_text(encoding="utf-8").lower()
    assert "clube paulista" in esp

    prompt_v7 = montar_prompt_extracao_v7("Gol Contra").lower()
    assert "clube paulista" in prompt_v7
