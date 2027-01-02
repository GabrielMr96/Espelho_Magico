# -*- coding: utf-8 -*-
"""Suíte completa de testes unitários offline da release v7.1.0-alpha (13 itens · Blocos 1 a 5)."""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from espelho_magico import config
from espelho_magico.consolidacao import (
    ancorar_referencias_temporais_dia_anterior,
    deduplicar_paragrafos_intra_secao,
    eh_bullet_oco_sem_fato,
    promover_subsecoes_desconexas,
    remover_paragrafos_redundantes_secao,
    remover_quizzes_visuais_ou_incompletos,
    remover_secoes_casca_vazia,
    remover_tags_entidade_vazadas,
)
from espelho_magico.extrator_v7 import (
    EdicaoEstruturadaV7,
    construir_response_schema_gemini,
    extrair_edicao_estruturada_v7,
    extrair_titulos_entrada_v7,
    obter_categorias_giro_programa,
    validar_qualidade_edicao_v7,
    validar_schema_gemini_limpo,
)
from espelho_magico.grounding import aplicar_vinculos_entidades
from espelho_magico.memoria_editorial import (
    eh_requentamento_memoria_recente,
    indexar_markdown_memoria,
    obter_itens_recentes_programa,
)
from espelho_magico.pipeline import Opcoes, Pipeline
from espelho_magico.pos_producao import (
    PROGRAMAS_SLUGS_CAPAS,
    descobrir_assets,
    gerar_imagem_card_final_reel,
    identificar_programa_e_edicao_midia,
    montar_comando_reel,
    processar_reel,
)
from espelho_magico.renderizador_v7 import renderizar_edicao_v7
from espelho_magico.triagem_lote import _normalizar_historico_recente, aplicar_triagem_lote_itens
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.web_sources import eh_fora_de_escopo_programa
from orquestrador import parse_args

ROOT = Path(__file__).resolve().parent.parent


# --- BLOCO 1 & 3: Motor v7 condicional, anti-redundância, cobertura e 2ª onda --


def test_v71_versao_e_2a_onda_programas_v7():
    assert VERSAO_ORQUESTRADOR.startswith("v7.")

    esperados_v7 = {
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
    }
    for prog in esperados_v7:
        assert config.programa_usa_extracao_v7(prog) is True
        assert config.programa_usa_extracao_v7(prog, forcar_v7=False) is False

    # Isolamento de idioma cruzado permanece ativo para programas PT-BR.
    assert config.programa_usa_extracao_v7("Boletim Fora de Ordem", forcar_v7=True, idioma="en") is False
    assert config.programa_usa_extracao_v7("The Out of Order Dispatch", idioma="en") is True


def test_v71_schema_condicional_omite_quiz_e_agenda_fora_do_escopo():
    cats_pipoca = obter_categorias_giro_programa("Pipoca Vencida")
    schema_pipoca = construir_response_schema_gemini(
        cats_pipoca,
        incluir_agenda=config.programa_v7_usa_agenda("Pipoca Vencida"),
        incluir_quiz=config.programa_v7_usa_quiz("Pipoca Vencida"),
    )
    assert validar_schema_gemini_limpo(schema_pipoca) == []
    assert "quiz" not in schema_pipoca["properties"]
    assert "agenda" not in schema_pipoca["properties"]

    cats_gol = obter_categorias_giro_programa("Gol Contra")
    schema_gol = construir_response_schema_gemini(
        cats_gol,
        incluir_agenda=config.programa_v7_usa_agenda("Gol Contra"),
        incluir_quiz=config.programa_v7_usa_quiz("Gol Contra"),
        titulo_agenda=config.titulo_agenda_programa_v7("Gol Contra"),
    )
    assert validar_schema_gemini_limpo(schema_gol) == []
    assert "agenda" in schema_gol["properties"]
    assert "quiz" not in schema_gol["properties"]
    assert config.titulo_agenda_programa_v7("Gol Contra") == "Agenda Esportiva"
    assert config.titulo_agenda_programa_v7("Pipoca Vencida") == "Agenda"


def test_v71_renderizador_bloqueia_quiz_alucinado_bullets_repetitivos_giro_sobreposto_e_funde_mesma_obra():
    edicao = EdicaoEstruturadaV7.model_validate(
        {
            "data_cabecalho": "27 de dezembro de 2026",
            "materias": [
                {
                    "titulo": "Série de Harry Potter estreia na HBO com 2,7 milhões de espectadores",
                    "paragrafos": [
                        "A nova adaptação de Harry Potter estreou na HBO Max somando 2,7 milhões de espectadores nos Estados Unidos no primeiro fim de semana, com orçamento estimado em US$ 200 milhões.",
                    ],
                    # Bullets que apenas repetem fatos/números da prosa acima (devem ser podados):
                    "bullets": [
                        "Estreia alcançou 2,7 milhões de espectadores nos Estados Unidos na HBO Max.",
                        "Orçamento da série de Harry Potter foi estimado em US$ 200 milhões.",
                    ],
                },
                {
                    # Nota curta (1 linha) sobre a mesma obra da manchete acima -> deve virar parágrafo final dela!
                    "titulo": "Exibição de Harry Potter no Brasil",
                    "paragrafos": [
                        "No Brasil, os novos episódios ficam disponíveis aos domingos às 22h simultaneamente na HBO e na plataforma Max.",
                    ],
                },
            ],
            "quiz": {
                "titulo": "Desempenho de Natal",
                "pergunta": "Quantos espectadores assistiram à estreia de Harry Potter?",
                "opcoes": ["1,5 milhão", "2,7 milhões", "4,0 milhões"],
                "resposta": "2,7 milhões",
            },
            "agenda": [
                {"dia_label": "Domingo (28/12)", "itens": ["Episódio 2 às 22h"]}
            ],
            "giro_rapido": [
                {"categoria": "Séries e Streaming", "rotulo": "Stranger Things", "texto": "Temporada final ganha prévia oficial de 2 minutos na Netflix."},
                {"categoria": "Séries e Streaming", "rotulo": "The Bear", "texto": "Produção confirma retorno das gravações em Chicago em fevereiro."},
                {"categoria": "Cinema e Séries", "rotulo": "Ruptura", "texto": "Apple TV confirma painel especial com elenco completo em janeiro."},
                {"categoria": "Cinema e Séries", "rotulo": "Duna", "texto": "Denis Villeneuve finaliza montagem preliminar do terceiro filme."},
                {"categoria": "Cinema e Estreias", "rotulo": "A24", "texto": "Estúdio anuncia lançamento de terror inédito em 1.800 salas."},
                {"categoria": "Cinema e Estreias", "rotulo": "Oscars", "texto": "Academia divulga lista preliminar de efeitos visuais com 10 finalistas."},
                {"categoria": "Cinema e Estreias", "rotulo": "IMAX", "texto": "Rede amplia circuito brasileiro com duas novas salas laser."},
            ],
        }
    )

    md = renderizar_edicao_v7(edicao, programa="Pipoca Vencida", idioma="pt")
    # 1) Quiz alucinado e Agenda Esportiva bloqueados no Pipoca Vencida:
    assert "Desempenho de Natal" not in md
    assert "**Resposta:**" not in md
    assert "Agenda Esportiva" not in md
    # 2) Nota curta fundida na manchete principal sem criar `## Exibição de Harry Potter no Brasil`:
    assert "## Exibição de Harry Potter no Brasil" not in md
    assert "simultaneamente na HBO e na plataforma Max" in md
    # 3) Bullets redundantes podados da matéria de Harry Potter:
    secao_hp = md.split("## Giro Rápido")[0]
    assert "\n- " not in secao_hp
    # 4) Subcategorias sobrepostas (`Séries e Streaming` + `Cinema e Séries`) colapsadas:
    assert not ("### Séries e Streaming" in md and "### Cinema e Séries" in md)


def test_v71_guarda_cobertura_descarte_silencioso_aciona_retry_e_fallback():
    artigos_html = "\n".join(
        f"## Matéria Gamer Inédita Número {i} sobre Estúdio Alpha{i}\n\n"
        f"O estúdio Alpha{i} anunciou oficialmente o lançamento global do projeto em março de 2027 para PC e consoles."
        for i in range(1, 10)
    )
    doc = f"<documento_entrada>\n{artigos_html}\n</documento_entrada>"
    tits = extrair_titulos_entrada_v7(doc, programa="Controle Quebrado")
    assert len(tits) == 9

    ed_curta = EdicaoEstruturadaV7.model_validate(
        {
            "data_cabecalho": "27 de dezembro de 2026",
            "materias": [
                {
                    "titulo": "Estúdio Alpha1 anuncia lançamento global para PC e consoles",
                    "paragrafos": ["O estúdio Alpha1 confirmou o lançamento global do projeto em março de 2027."],
                },
                {
                    "titulo": "Estúdio Alpha2 confirma projeto inédito em março de 2027",
                    "paragrafos": ["O estúdio Alpha2 detalhou a chegada da nova atualização para consoles."],
                },
            ],
            "giro_rapido": [
                {"rotulo": "Alpha3", "texto": "O estúdio Alpha3 revelou janela de lançamento para março de 2027."}
            ],
        }
    )
    probs = validar_qualidade_edicao_v7(ed_curta, idioma="pt", titulos_entrada=tits)
    assert any(p.startswith("cobertura_baixa_v7") for p in probs)

    # Simula LLM descartando 6 de 9 itens na 1ª tentativa e corrigindo para 7 itens no retry:
    ed_completa_json = json.dumps(
        {
            "data_cabecalho": "27 de dezembro de 2026",
            "materias": [
                {
                    "titulo": f"Estúdio Alpha{i} confirma lançamento global em 2027",
                    "paragrafos": [f"O estúdio Alpha{i} confirmou oficialmente o lançamento do jogo em março de 2027."],
                }
                for i in range(1, 5)
            ],
            "giro_rapido": [
                {"rotulo": f"Alpha{i}", "texto": f"O estúdio Alpha{i} detalhou suporte para PC e consoles em 2027."}
                for i in range(5, 8)
            ],
        },
        ensure_ascii=False,
    )
    prompts_chamados = []

    class FakeGeminiRetryCobertura:
        def gerar_json(self, _conteudo, prompt, **_kwargs):
            prompts_chamados.append(prompt)
            if len(prompts_chamados) == 1:
                return ed_curta.model_dump_json(), "gemini-3-flash-preview"
            return ed_completa_json, "gemini-3-flash-preview"

    ed_ok, meta_ok = extrair_edicao_estruturada_v7(
        doc,
        programa="Controle Quebrado",
        gerenciador_gemini=FakeGeminiRetryCobertura(),
    )
    assert ed_ok is not None and meta_ok["sucesso"] is True
    assert meta_ok["tentativas"] == 2
    assert "COBERTURA OBRIGATÓRIA" in prompts_chamados[1]
    assert "Alpha4" in prompts_chamados[1]

    # Se persistir em 3/9 após retry, aciona fallback para v6.x em vez de passar silencioso:
    class FakeGeminiSempreCurto:
        def gerar_json(self, _conteudo, _prompt, **_kwargs):
            return ed_curta.model_dump_json(), "gemini-3-flash-preview"

    ed_fb, meta_fb = extrair_edicao_estruturada_v7(
        doc,
        programa="Controle Quebrado",
        gerenciador_gemini=FakeGeminiSempreCurto(),
    )
    assert ed_fb is None
    assert meta_fb["sucesso"] is False
    assert "cobertura_baixa_v7" in meta_fb["motivo_erro"]


def test_v71_dedup_d1_d2_inclui_bullets_giro_rapido(tmp_path):
    db_path = tmp_path / "memoria_teste.db"
    md_ontem = (
        "# Pipoca Vencida #319 — 26 de dezembro de 2026\n\n"
        "## Estreia mundial domina salas de cinema\n\n"
        "O filme arrecadou US$ 80 milhões no fim de semana de Natal.\n\n"
        "## Giro Rápido\n\n"
        "- **Anything But Ghosts:** Comédia sobrenatural estrelada por David Corenswet e Sydney Sweeney inicia filmagens em março.\n"
    )
    indexar_markdown_memoria(
        md_ontem,
        nome_arquivo="Pipoca Vencida #319.md",
        caminho_db=db_path,
    )

    recentes = obter_itens_recentes_programa(
        "Pipoca Vencida",
        dias=2,
        caminho_db=db_path,
        data_referencia=datetime.date(2026, 12, 27),
    )
    bullets = [r for r in recentes if r.get("origem") == "bullet"]
    assert len(bullets) == 1
    assert "Anything But Ghosts" in bullets[0]["titulo_secao"]
    assert "David Corenswet" in bullets[0]["resumo_1_linha"]

    # 1) Triagem LLM recebe o resumo completo do Giro no payload historico_recente_d1_d2 e descarta a duplicata:
    norm_hist = _normalizar_historico_recente(recentes, limite=45)
    texto_hist = json.dumps(norm_hist, ensure_ascii=False)
    assert "[Giro]" in texto_hist
    assert "Anything But Ghosts" in texto_hist
    assert "David Corenswet" in texto_hist

    payloads_lote = []

    def fake_triagem_llm(payload_json, _prompt_sys):
        payloads_lote.append(json.loads(payload_json))
        return json.dumps(
            {
                "itens": [
                    {
                        "id": "g1",
                        "escopo_ok": True,
                        "motivo_escopo": "",
                        "evergreen": False,
                        "evento_key": "anything-but-ghosts-casting",
                        "dono_sugerido": None,
                        "destaque_score": 7,
                        "complemento_util": False,
                        "duplicata_recente": True,
                        "continuacao_nova": False,
                    },
                    {
                        "id": "g2",
                        "escopo_ok": True,
                        "motivo_escopo": "",
                        "evergreen": False,
                        "evento_key": "zelda-movie-trailer",
                        "dono_sugerido": "Pipoca Vencida",
                        "destaque_score": 9,
                        "complemento_util": False,
                        "duplicata_recente": False,
                        "continuacao_nova": False,
                    },
                ]
            }
        )

    filtrados_lote, st_lote = aplicar_triagem_lote_itens(
        "Pipoca Vencida",
        [
            {"id": "g1", "titulo": "David Corenswet estrela comédia Anything But Ghosts", "lead": "Filmagens em março."},
            {"id": "g2", "titulo": "The Legend of Zelda ganha trailer live-action", "lead": "Estreia nos cinemas."},
        ],
        cliente_llm=fake_triagem_llm,
        cfg={"usar_cache": False},
        itens_recentes=recentes,
    )
    assert st_lote["descartados_duplicata_recente"] == 1
    assert [it["id"] for it in filtrados_lote] == ["g2"]
    assert any("[Giro]" in h["titulo"] for h in payloads_lote[0]["historico_recente_d1_d2"])

    # 2) Anti-requentamento determinístico também bloqueia nota do Giro de ontem virando manchete hoje:
    eh_req, _ = eh_requentamento_memoria_recente(
        "David Corenswet e Sydney Sweeney estrelam a comédia Anything But Ghosts",
        "A comédia sobrenatural Anything But Ghosts com David Corenswet e Sydney Sweeney começa a ser rodada em março.",
        recentes,
    )
    assert eh_req is True


def test_v71_pipoca_permite_adaptacao_audiovisual_de_videogame_e_barra_game_puro():
    # Trailer do filme live-action de Zelda NÃO deve ser barrado no Pipoca Vencida:
    bloq_filme, _ = eh_fora_de_escopo_programa(
        "The Legend of Zelda: trailer oficial do filme live-action da Nintendo e Sony Pictures revela visual de Link",
        url="https://ovicio.com.br/filmes/the-legend-of-zelda-trailer-live-action/",
        corpo="Dirigido por Wes Ball, o longa-metragem chega aos cinemas em 2027.",
        programa="Pipoca Vencida",
    )
    assert bloq_filme is False

    # Notícia pura de patch/gameplay continua bloqueada no Pipoca Vencida:
    bloq_game, motivo = eh_fora_de_escopo_programa(
        "GTA 6 recebe novo patch notes de gameplay no PS5 e Xbox Series X",
        url="https://portal.exemplo/games/gta-6-patch-ps5/",
        corpo="Atualização ajusta FPS e jogabilidade nos consoles.",
        programa="Pipoca Vencida",
    )
    assert bloq_game is True
    assert motivo == "fora_escopo_games_pipoca"


def test_v71_paragrafo_redundante_nao_mutila_secao_curta_nem_apaga_dados_do_titulo():
    md_nexi = (
        "# 27 de dezembro de 2026\n\n"
        "## Falha na Nexi duplica 42 mil transações de cartão na Europa\n\n"
        "Um incidente técnico no processamento eletrônico gerou cobranças indevidas a clientes bancários.\n\n"
        "Segundo a operadora Nexi, a falha afetou 42 mil transações realizadas sem exigência de CVV durante a madrugada.\n"
    )
    assert remover_paragrafos_redundantes_secao(md_nexi) == md_nexi
    assert deduplicar_paragrafos_intra_secao(md_nexi) == md_nexi


# --- BLOCO 2: Grounding, bypass de grade e higiene PT-BR / EN ----------------


def test_v71_grounding_ignora_idade_cargo_antes_do_nome_e_negociacao_aberta():
    md = (
        "# 27 de dezembro de 2026\n\n"
        "## Basquete, STF e Mercado da Bola\n\n"
        "LeBron James (41 anos) anotou 32 pontos na rodada de Natal.\n\n"
        "O inquérito tramita sob relatoria do ministro André Mendonça em Brasília.\n\n"
        "O atacante Soteldo (Santos) está próximo ao Grêmio e negocia contrato de dois anos.\n"
    )
    confirmados = [
        {"nome": "LeBron James", "vinculo": "Los Angeles Lakers", "confianca": "alta"},
        {"nome": "André Mendonça", "vinculo": "Ministro do STF", "confianca": "alta"},
        {"nome": "Soteldo", "vinculo": "Fluminense", "confianca": "alta"},
    ]
    out, info = aplicar_vinculos_entidades(md, confirmados)
    # 1) (41 anos) preservado intacto e sem alerta de conflito:
    assert "LeBron James (41 anos)" in out
    # 2) Cargo já antes do nome ('ministro André Mendonça') não injeta '(Ministro do STF)' duplicado:
    assert "ministro André Mendonça (Ministro do STF)" not in out
    assert "ministro André Mendonça em Brasília" in out
    # 3) Negociação em aberto ('próximo ao Grêmio e negocia') não gera falso conflito web:
    assert info["preservados_conflito_web"] == []
    assert info["alertas_causalidade"] == []


def test_v71_bypass_grade_semanal_com_grupo_e_ignorar_grade():
    args_g = parse_args(["--grupo", "Dispatch"])
    assert args_g.grupo == ["Dispatch"]
    assert args_g.ignorar_grade is False

    args_ig = parse_args(["--ignorar-grade"])
    assert args_ig.ignorar_grade is True

    # Domingo (2026-12-27): The Out of Order Dispatch não roda aos domingos na grade normal,
    # mas deve ser liberado tanto com `grupos=["Dispatch"]` quanto com `ignorar_grade=True`.
    domingo = datetime.datetime(2026, 12, 27, 15, 0)

    pipe_normal = Pipeline(Opcoes(respeitar_grade=True), extrator=None, drive_service=None, gmail_service=None)
    pipe_normal._agora_ref = domingo
    pipe_normal._hoje_ref = domingo.date()
    turno_n = pipe_normal._resolver_turno_efetivo()
    assert pipe_normal._deve_ignorar_por_grade_ou_duplicata("The Out of Order Dispatch", ["peak"], turno_n) != ""

    pipe_grupo = Pipeline(
        Opcoes(respeitar_grade=False, grupos=["Dispatch"], turno="tarde"),
        extrator=None,
        drive_service=None,
        gmail_service=None,
    )
    pipe_grupo._agora_ref = domingo
    pipe_grupo._hoje_ref = domingo.date()
    turno_g = pipe_grupo._resolver_turno_efetivo()
    assert pipe_grupo._deve_ignorar_por_grade_ou_duplicata("The Out of Order Dispatch", ["peak"], turno_g) == ""

    pipe_ig = Pipeline(
        Opcoes(respeitar_grade=False, ignorar_grade=True, turno="tarde", forcar=True),
        extrator=None,
        drive_service=None,
        gmail_service=None,
    )
    pipe_ig._agora_ref = domingo
    pipe_ig._hoje_ref = domingo.date()
    turno_ig = pipe_ig._resolver_turno_efetivo()
    assert pipe_ig._deve_ignorar_por_grade_ou_duplicata("The Out of Order Dispatch", ["peak"], turno_ig) == ""


def test_v71_higiene_datas_relativas_quiz_sem_gabarito_e_dispatch_en():
    # 1) Datas relativas na unificação (cabeçalho 26/12 sábado, texto herdado de 25/12 sexta e contagem para 5/1):
    md_datas = (
        "# 26 de dezembro de 2026\n\n"
        "## Estreia especial de Natal e pronunciamento\n\n"
        "A produção estreou hoje na plataforma após evento nesta sexta-feira, e a posse começa em 12 dias (5 de janeiro).\n"
    )
    anc = ancorar_referencias_temporais_dia_anterior(md_datas)
    assert "estreou ontem (25)" in anc
    assert "na sexta-feira, 25 de dezembro" in anc
    assert "em 10 dias (5 de janeiro)" in anc

    # 2) Quiz sem gabarito dependente de link externo (`Game do Dia`):
    md_quiz = (
        "# 26 de dezembro de 2026\n\n"
        "## Notícia Principal Válida\n\n"
        "O Banco Central manteve as projeções para 2027.\n\n"
        "## Game do Dia\n\n"
        "Qual empresa liderou o ranking anual?\n\n"
        "- Empresa A\n"
        "- Empresa B\n\n"
        "**Resposta:** Depende de consulta ao link oficial do quiz.\n"
    )
    sem_quiz = remover_quizzes_visuais_ou_incompletos(md_quiz)
    assert "Game do Dia" not in sem_quiz
    assert "Notícia Principal Válida" in sem_quiz

    # 3) Dispatch EN: anti-tease oco em Quick Picks, tag (Co-founder), contexto de casca vazia e Runner-up irmão:
    assert eh_bullet_oco_sem_fato("- **Evolutionary Biology:** A new article explores why there are no green mammals.") is True
    assert eh_bullet_oco_sem_fato("- **Commuter Cat:** A tabby cat rode a commuter train 28 km into downtown Toronto.") is False

    limpo_tag = remover_tags_entidade_vazadas("Taylor Scollon (Co-founder) predicts tougher AI rules in 2027.")
    assert "(Co-founder)" not in limpo_tag
    assert "Taylor Scollon predicts" in limpo_tag

    md_casca_en = (
        "# December 27, 2026\n\n"
        "## Biggest Newsmaker of 2026\n\n"
        "### Winner: AI Backlash\n\n"
        "Public resistance delayed three hyperscale data centres across Ontario.\n\n"
        "## Winner: Trade Tariffs (Biggest Economic Shift)\n\n"
        "New border duties reshaped North American supply chains.\n\n"
        "### Runner-up: Sovereignty\n\n"
        "Arctic defence spending rose by $4.2 billion.\n"
    )
    sem_casca = remover_secoes_casca_vazia(md_casca_en)
    assert "## Winner: AI Backlash (Biggest Newsmaker of 2026)" in sem_casca
    promovido = promover_subsecoes_desconexas(sem_casca)
    assert "## Runner-up: Sovereignty (Biggest Economic Shift)" in promovido
    assert "### Runner-up: Sovereignty" not in promovido


# --- BLOCO 4: Prompts de Reels e Spotify em 2 blocos (text + html) -----------


def test_v71_prompts_reels_e_spotify_2_blocos_html(tmp_path):
    import shutil
    from scripts.check_budgets import executar_check_budgets

    vid = (ROOT / "prompts" / "video_curto_pt_br_universal.md").read_text(encoding="utf-8")
    sp_pt = (ROOT / "prompts" / "spotify_pt_br_universal.md").read_text(encoding="utf-8")
    sp_en = (ROOT / "prompts" / "spotify_en_the_out_of_order_dispatch.md").read_text(encoding="utf-8")

    # Teto rígido de 1.950 caracteres no chat do NotebookLM para ambos os prompts do Spotify:
    assert len(sp_pt) <= 1950, f"spotify_pt_br_universal.md excedeu 1950 chars: {len(sp_pt)}"
    assert len(sp_en) <= 1950, f"spotify_en_the_out_of_order_dispatch.md excedeu 1950 chars: {len(sp_en)}"

    # Reels: rigor de escala, atribuição, condicionais, zero salto causal e visual 100% escuro
    assert "milhões ≠ bilhões" in vid
    assert "pode chegar a" in vid and "sem anúncio oficial" in vid
    assert "salto causal forçado" in vid
    assert "caixas de fundo branco ou bege" in vid and "fluxogramas" in vid

    # Spotify PT-BR e EN-CA: 1 único bloco interno `text` com título + 3 `<p>...</p>` separados por linha em branco
    for nome, raw in (("sp_pt", sp_pt), ("sp_en", sp_en)):
        m_outer = re.search(r"````text\s*\n(.*?)\n````", raw, re.S)
        assert m_outer is not None, f"{nome} deve ter bloco externo ````text"
        corpo = m_outer.group(1)
        assert len(corpo) <= 1950
        blocos_text = re.findall(r"```text\s*\n(.*?)\n```", corpo, re.S)
        blocos_html = re.findall(r"```html\s*\n(.*?)\n```", corpo, re.S)
        assert len(blocos_text) == 1, f"{nome} deve ter exatamente 1 bloco interno ```text"
        assert len(blocos_html) == 0, f"{nome} não deve mais ter bloco interno ```html"
        modelo_unico = blocos_text[-1]
        assert modelo_unico.count("<p>") == 3 and modelo_unico.count("</p>") == 3
        assert "\n\n<p>" in modelo_unico
        for tag_proibida in ("<b>", "<i>", "<ul>", "<li>"):
            assert tag_proibida not in modelo_unico

    assert '<a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>' in sp_pt
    assert "milhões ≠ bilhões" in sp_pt and "multa" in sp_pt and "vínculo causal" in sp_pt
    assert "respeito seco" in sp_pt
    assert "CA$" in sp_en and "US$" in sp_en and "fine" in sp_en and "causal link" in sp_en
    assert "dry respect" in sp_en

    # Garante que check_budgets.py aprova o repositório atual e reprova se um prompt Spotify passar de 1.950 chars:
    cod_ok, linhas_ok = executar_check_budgets(ROOT)
    assert cod_ok == 0, "\n".join(linhas_ok)
    assert any("spotify_pt_br_universal.md:" in ln and "[OK]" in ln for ln in linhas_ok)
    assert any("spotify_en_the_out_of_order_dispatch.md:" in ln and "[OK]" in ln for ln in linhas_ok)

    fake_root = tmp_path / "repo_estourado"
    shutil.copytree(ROOT / "espelho_magico" / "prompts", fake_root / "espelho_magico" / "prompts")
    shutil.copytree(ROOT / "prompts", fake_root / "prompts")
    shutil.copy2(ROOT / "config.json", fake_root / "config.json")
    (fake_root / "prompts" / "spotify_pt_br_universal.md").write_text("X" * 1951, encoding="utf-8")
    cod_err, linhas_err = executar_check_budgets(fake_root)
    assert cod_err == 1
    assert any("spotify_pt_br_universal.md" in ln and "[FALHA]" in ln for ln in linhas_err)


# --- BLOCO 5: Card final fixo 9:16 (1080x1920) com capa nos Reels ------------


def test_v71_card_final_9x16_capa_terco_inferior_livre_e_fallback_gracioso(tmp_path):
    assert len(PROGRAMAS_SLUGS_CAPAS) == 10
    readme_capas = (ROOT / "assets" / "capas" / "README.md").read_text(encoding="utf-8")
    for slug in PROGRAMAS_SLUGS_CAPAS.values():
        assert f"{slug}.png" in readme_capas

    # Detecção de programa + edição com e sem número #N
    assert identificar_programa_e_edicao_midia("Boletim Fora de Ordem #362.mp4") == (
        "Boletim Fora de Ordem",
        362,
        "boletim_fora_de_ordem",
    )
    assert identificar_programa_e_edicao_midia("Pipoca Vencida.mp4") == (
        "Pipoca Vencida",
        None,
        "pipoca_vencida",
    )
    assert parse_args(["--pos-producao", "--sem-card-final"]).sem_card_final is True

    # Gera capa sintética vibrante e renderiza o card 1080x1920 verificando dimensões e terço inferior livre (y >= 1280)
    assets_dir = tmp_path / "assets"
    capas_dir = assets_dir / "capas"
    capas_dir.mkdir(parents=True)
    capa_png = capas_dir / "gol_contra.png"
    Image.new("RGB", (800, 800), (220, 38, 38)).save(capa_png)

    card_out = tmp_path / "card_teste.png"
    gerar_imagem_card_final_reel(
        card_out,
        nome_programa="Gol Contra",
        caminho_capa=capa_png,
        numero_edicao=233,
    )
    with Image.open(card_out) as im:
        assert im.size == (1080, 1920)
        # Terço inferior (y >= 1280) deve permanecer 100% fundo escuro limpo (sem texto branco nem capa vermelha):
        terco_inf = im.crop((0, 1280, 1080, 1920))
        extremos = terco_inf.getextrema()
        assert all(canal_max < 60 for _, canal_max in extremos), f"Terço inferior sujo: {extremos}"

    # Verifica comando FFmpeg com concatenação de 2,5s e anullsrc 44.1kHz estéreo
    cmd = montar_comando_reel("in.mp4", "out.mp4", duracao_corte=42.0, card_final=card_out, duracao_card=2.5)
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "anullsrc=channel_layout=stereo:sample_rate=44100:d=2.500[a_card]" in fc
    assert "[v_main][a_main][v_card][a_card]concat=n=2:v=1:a=1[v_out][a_out]" in fc

    # Verifica processar_reel com capa existente, fallback gracioso sem capa e --sem-card-final
    reel_com_capa = tmp_path / "Gol Contra #233.mp4"
    reel_sem_capa = tmp_path / "Pipoca Vencida #320.mp4"
    reel_com_capa.write_bytes(b"fake-mp4-1")
    reel_sem_capa.write_bytes(b"fake-mp4-2")
    comandos_ff = []

    def fake_run(cmd_list, **_kwargs):
        exe = Path(cmd_list[0]).name.lower()
        if "ffprobe" in exe:
            return SimpleNamespace(returncode=0, stdout="45.0\n", stderr="")
        comandos_ff.append(cmd_list)
        dest = Path(cmd_list[-1])
        if dest.suffix == ".mp4":
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"mp4-pronto")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    assets_info = descobrir_assets(assets_dir)
    res_com = processar_reel(
        reel_com_capa,
        tmp_path / "saida_reels",
        assets_info,
        run_fn=fake_run,
    )
    assert res_com["card_final"] is not None
    assert res_com["programa_card"] == "Gol Contra"
    assert res_com["edicao_card"] == 233
    assert res_com["capa_ausente_slug"] is None

    # Fallback gracioso quando a capa ainda não existe em assets/capas/: não quebra e informa o slug ausente
    res_sem = processar_reel(
        reel_sem_capa,
        tmp_path / "saida_reels",
        assets_info,
        run_fn=fake_run,
    )
    assert res_sem["card_final"] is None
    assert res_sem["capa_ausente_slug"] == "pipoca_vencida"
    assert Path(res_sem["destino"]).is_file()

    # Flag --sem-card-final (`usar_card_final=False`) desativa mesmo quando a capa existe
    res_off = processar_reel(
        reel_com_capa,
        tmp_path / "saida_reels_off",
        assets_info,
        run_fn=fake_run,
        usar_card_final=False,
    )
    assert res_off["card_final"] is None
