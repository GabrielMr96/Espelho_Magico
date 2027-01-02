# -*- coding: utf-8 -*-
"""Testes unitários offline da release v7.4.0 (Onda 3: 10/10 programas em v7 + BL-005/006/007/008/011/012/016/018/022)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from espelho_magico import config
from espelho_magico.consolidacao import aplicar_aliases_empresas_b3
from espelho_magico.extrator_v7 import (
    EdicaoEstruturadaV7,
    FechamentoMercadoV7,
    ItemCotacaoV7,
    ItemGiroV7,
    MateriaV7,
    QuizV7,
    SubsecaoV7,
    construir_response_schema_gemini,
    extrair_edicao_estruturada_v7,
    fundir_edicoes_estruturadas_v7,
    montar_prompt_extracao_v7,
    validar_qualidade_edicao_v7,
    validar_schema_gemini_limpo,
)
from espelho_magico.renderizador_v7 import (
    ancorar_verbos_futuro_datas_passadas_v7,
    renderizar_edicao_v7,
)
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR

ROOT = Path(__file__).resolve().parent.parent


def test_v74_0_rollout_10_programas_e_fallback_legado():
    assert VERSAO_ORQUESTRADOR == "v7.4.0"

    cfg_json = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    bloco_v7 = cfg_json["extracao_estruturada_v7"]
    ativos = bloco_v7["programas_ativos"]
    assert len(ativos) == 10
    for prog in (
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
    ):
        assert prog in ativos
        assert config.programa_usa_extracao_v7(prog) is True
        assert config.programa_usa_extracao_v7(prog, forcar_v7=False) is False

    # Mercado habilitado apenas em Boletim, Fechamento e Dispatch
    assert config.programa_v7_usa_mercado("Boletim Fora de Ordem") is True
    assert config.programa_v7_usa_mercado("Fechamento de Caixa") is True
    assert config.programa_v7_usa_mercado("The Out of Order Dispatch") is True
    assert config.programa_v7_usa_mercado("Gol Contra") is False

    # Quiz habilitado apenas em Boletim e Dispatch
    assert config.programa_v7_usa_quiz("Boletim Fora de Ordem") is True
    assert config.programa_v7_usa_quiz("The Out of Order Dispatch") is True
    assert config.programa_v7_usa_quiz("Fechamento de Caixa") is False

    # Schemas inline 100% limpos para API Gemini
    for prog, idioma in (
        ("Boletim Fora de Ordem", "pt"),
        ("Fechamento de Caixa", "pt"),
        ("The Out of Order Dispatch", "en"),
    ):
        sch = construir_response_schema_gemini(
            ["Categoria Teste"],
            incluir_agenda=config.programa_v7_usa_agenda(prog),
            incluir_quiz=config.programa_v7_usa_quiz(prog),
            incluir_mercado=config.programa_v7_usa_mercado(prog),
            idioma=idioma,
        )
        assert validar_schema_gemini_limpo(sch) == []
        assert "mercado" in sch["properties"]

    # Fallback legado intacto quando Gemini retorna JSON inválido
    class _GeminiQuebrado:
        def gerar_json(self, *_args, **_kwargs):
            return ("{json quebrado", "mock")

    ed, meta = extrair_edicao_estruturada_v7(
        "<documento_entrada>Teste</documento_entrada>",
        programa="Boletim Fora de Ordem",
        gerenciador_gemini=_GeminiQuebrado(),
        idioma="pt",
    )
    assert ed is None
    assert meta["sucesso"] is False


def test_v74_0_boletim_fusao_segura_sem_falso_merge_trump_e_quiz():
    # D-1 tem 2 pautas: (1) Trump + Cuba/lei 1954 (evento distinto) e (2) Trump + tarifaço de aço no México (mesmo evento).
    ed_d1 = EdicaoEstruturadaV7(
        data_cabecalho="1 de janeiro de 2027",
        materias=[
            MateriaV7(
                titulo="Trump ressuscita lei de 1954 contra grupos ligados a Cuba",
                paragrafos=[
                    "A Casa Branca acionou o mecanismo federal de 1954 para investigar financiamento ligado a Havana.",
                ],
            ),
            MateriaV7(
                titulo="Trump prepara decreto de tarifas sobre aço importado do México",
                paragrafos=[
                    "A medida prepara anúncio previsto para esta noite, ainda sem confirmação oficial.",
                    "A indústria siderúrgica mexicana calcula perdas de US$ 2,4 bilhões caso a alíquota entre em vigor.",
                ],
            ),
        ],
        giro_rapido=[
            ItemGiroV7(rotulo="Cuba", texto="Trump ressuscita lei de 1954 contra grupos ligados a Havana."),
            ItemGiroV7(rotulo="Energia", texto="Banco Mundial aprova crédito de US$ 300 milhões para redes solares."),
        ],
    )
    ed_d = EdicaoEstruturadaV7(
        data_cabecalho="2 de janeiro de 2027",
        materias=[
            MateriaV7(
                titulo="Trump assina decreto de tarifas sobre aço do México",
                paragrafos=[
                    "O decreto entrou em vigor hoje com alíquota de 25% sobre chapas e vergalhões mexicanos.",
                ],
            ),
        ],
        mercado=FechamentoMercadoV7(
            indices=[ItemCotacaoV7(ativo="Ibovespa", detalhe="alta de 1,10%, aos 132.400 pontos.")],
        ),
        quiz=QuizV7(
            titulo="Desafio do Dia",
            pergunta="Qual país liderou a exportação de aço para os EUA em 2026?",
            opcoes=["Canadá", "Brasil", "México", "Coreia do Sul"],
            resposta="Canadá",
        ),
    )

    fundida = fundir_edicoes_estruturadas_v7([ed_d1, ed_d], idioma="pt")
    # Não houve falso merge em `Trump`: Cuba/1954 permaneceu matéria separada!
    assert len(fundida.materias) == 2
    titulos_f = [m.titulo for m in fundida.materias]
    assert any("Cuba" in t for t in titulos_f)
    assert any("tarifas sobre aço do México" in t for t in titulos_f)

    # No evento fundido (aço do México), o texto de D prevalece e descarta o parágrafo preliminar de D-1,
    # preservando apenas o parágrafo complementar inédito (US$ 2,4 bilhões).
    mat_aco = next(m for m in fundida.materias if "aço" in m.titulo)
    assert "entrou em vigor hoje" in mat_aco.paragrafos[0]
    assert any("2,4 bilhões" in p for p in mat_aco.paragrafos)
    assert not any("ainda sem confirmação oficial" in p for p in mat_aco.paragrafos)

    md = renderizar_edicao_v7(fundida, programa="Boletim Fora de Ordem", idioma="pt")
    assert "## Fechamento de Mercado" in md
    assert "### Índices" in md
    assert "## Desafio do Dia" in md
    assert "**Resposta:** Canadá" in md
    assert "## Giro de Notícias" in md
    # Bullet que repetia a matéria de Cuba foi deduplicado; Banco Mundial permaneceu.
    assert "Banco Mundial aprova crédito" in md
    giro_sec = md.split("## Giro de Notícias", 1)[1]
    assert "lei de 1954" not in giro_sec

    # Quiz sem gabarito / dependente de link é descartado mesmo no Boletim.
    ed_quiz_ruim = fundida.model_copy(
        update={
            "quiz": QuizV7(
                titulo="Quiz",
                pergunta="Confira o resultado no link oficial do quiz.",
                opcoes=["A", "B"],
                resposta="Disponível apenas no link.",
            )
        }
    )
    md_sem_quiz = renderizar_edicao_v7(ed_quiz_ruim, programa="Boletim Fora de Ordem", idioma="pt")
    assert "## Quiz" not in md_sem_quiz


def test_v74_0_fechamento_mercado_subblocos_b3_continuidade_e_moneydrops():
    prompt_fc = montar_prompt_extracao_v7(
        "Fechamento de Caixa",
        chaves_fontes=["tns money", "moneydrops"],
        incluir_mercado=True,
        idioma="pt",
        multi_edicao=True,
        data_ancora_iso="2027-01-02",
    )
    assert "tns money" in prompt_fc and "moneydrops" in prompt_fc
    assert "Pensei no chuveiro" in prompt_fc

    ed = EdicaoEstruturadaV7(
        data_cabecalho="2 de janeiro de 2027",
        materias=[
            # BL-005: matéria pai apenas com subseção de continuidade -> não deve virar `##` isolado.
            MateriaV7(
                titulo="Fusão no setor petroquímico redesenha cadeia global",
                paragrafos=[],
                subsecoes=[
                    SubsecaoV7(
                        titulo="Destaques nacionais e globais",
                        paragrafos=["A operação envolve ativos no Brasil e na Europa com sinergia estimada de US$ 1,2 bilhão."],
                    )
                ],
            ),
            MateriaV7(
                titulo="Kodak retoma fabricação de microfilme analógico",
                paragrafos=["A empresa reportou alta de 20,2% nas ações após fechar contrato com arquivos públicos."],
            ),
        ],
        mercado=FechamentoMercadoV7(
            indices=[ItemCotacaoV7(ativo=f"Índice {i}", detalhe=f"alta de {i},0%.") for i in range(1, 9)],
            cambio_e_cripto=[ItemCotacaoV7(ativo="Dólar", detalhe="R$ 5,78 (-0,4%).")],
            commodities=[ItemCotacaoV7(ativo="Petróleo Brent", detalhe="US$ 74,20 (+1,1%).")],
            em_alta=[ItemCotacaoV7(ativo="Bravo", detalhe="alta de 4,50% após anúncio de produção.")],
            em_baixa=[ItemCotacaoV7(ativo="COGN3", detalhe="queda de 2,10% com revisão de lucro.")],
        ),
    )

    md = renderizar_edicao_v7(ed, programa="Fechamento de Caixa", idioma="pt")
    # BL-005: subtítulo de continuidade permaneceu `###` subordinado ao pai.
    assert not re.search(r"(?m)^## Destaques nacionais e globais$", md)
    assert "## Fusão no setor petroquímico redesenha cadeia global" in md
    assert "### Destaques nacionais e globais" in md

    # BL-022: subblocos canônicos presentes e NENHUM bloco com > 6 bullets.
    assert "## Fechamento de Mercado" in md
    assert "### Índices" in md
    assert "### Mais em Índices" in md
    assert "### Câmbio e Criptoativos" in md
    assert "### Commodities e Agronegócio" in md
    merc_sec = md.split("## Fechamento de Mercado", 1)[1]
    for bloco_h3 in re.split(r"(?m)^###\s+", merc_sec)[1:]:
        n_b = len(re.findall(r"(?m)^-\s+", bloco_h3))
        assert 1 <= n_b <= 6, f"Subbloco excedeu 6 bullets ({n_b}): {bloco_h3[:80]}"

    # BL-011: Bravo -> Brava Energia e COGN3 -> Cogna, preservando `Rio Bravo` e `Johnny Bravo`.
    assert "**Brava Energia:**" in md
    assert "**Cogna:**" in md
    assert "Rio Bravo" in aplicar_aliases_empresas_b3("O fundo da Rio Bravo e o desenho Johnny Bravo.", idioma="pt")


def test_v74_0_dispatch_en_moeda_runner_up_fake_headline_e_quick_picks():
    # Validador detecta `$` solto antes de dígito e permite `CA$`/`US$`.
    ed_ruim = EdicaoEstruturadaV7(
        data_cabecalho="January 2, 2027",
        materias=[
            MateriaV7(
                titulo="Ottawa reviews $4 billion transit plan",
                paragrafos=["Federal ministers debated a $4 billion upgrade for Ontario rail lines."],
            )
        ],
    )
    probs = validar_qualidade_edicao_v7(ed_ruim, idioma="en")
    assert any(p.startswith("moeda_sem_prefixo_ca_us") for p in probs)

    # Trava anti-`$` solto via regex estrita `(?<![A-Z])\$\s*\d` + fallback contextual no retry.
    chamadas = {"n": 0}

    class _GeminiDispatch:
        def gerar_json(self, *_args, **_kwargs):
            chamadas["n"] += 1
            payload = {
                "data_cabecalho": "January 2, 2027",
                "materias": [
                    {
                        "titulo": "Ottawa approves $4 billion rail plan",
                        "paragrafos": ["Ontario commuters will get new trains after Canada signed the $4 billion deal."],
                        "subsecoes": [
                            {
                                "titulo": "Runner-up: Tinned Fish Boom",
                                "paragrafos": ["Specialty retailers saw US$ 120 million in annual sales across North America."],
                            }
                        ],
                    }
                ],
                "giro_rapido": [
                    {"categoria": "Tech & AI", "rotulo": "Rail Plan", "texto": "Ottawa approves $4 billion rail plan for Ontario commuters."},
                    {"categoria": "World & Policy", "rotulo": "Hotel Mystery", "texto": "Article explores one specific, seemingly outdated item in a hotel room."},
                    {"categoria": "Markets & Business", "rotulo": "AI Energy", "texto": "Data centres are increasing energy demand across the industry."},
                ],
                "mercado": {
                    "indices": [{"ativo": "TSX", "detalhe": "up 0.8% at 25,110."}],
                    "cambio_e_cripto": [{"ativo": "CAD", "detalhe": "at US$ 0.72."}],
                },
                "quiz": {
                    "titulo": "Fake Headline Detector",
                    "pergunta": "Which 2 of these 10 headlines are fake?",
                    "opcoes": [f"Headline option number {i}." for i in range(1, 11)],
                    "resposta": "Headlines 3 and 8 are fake.",
                    "numerado": True,
                },
            }
            return (json.dumps(payload), "gemini-3-flash-preview")

    ed_ok, meta = extrair_edicao_estruturada_v7(
        "<documento_entrada><h2>Ottawa rail</h2></documento_entrada>",
        programa="The Out of Order Dispatch",
        gerenciador_gemini=_GeminiDispatch(),
        idioma="en",
    )
    assert ed_ok is not None and meta["sucesso"] is True
    assert chamadas["n"] == 2  # 1 tentativa inicial + 1 retry corretivo + normalização contextual

    md_en = renderizar_edicao_v7(ed_ok, programa="The Out of Order Dispatch", idioma="en")
    assert "# January 2, 2027" in md_en
    assert "CA$4 billion" in md_en
    assert not re.search(r"(?<![A-Z])\$\s*\d", md_en)
    # BL-008: `Runner-up:` promovido para `##` independente.
    assert "## Runner-up: Tinned Fish Boom" in md_en
    assert "### Runner-up: Tinned Fish Boom" not in md_en
    # `## Markets` plano quando <= 6 bullets.
    assert "## Markets" in md_en
    assert "### Indices" not in md_en
    # Fake Headline Detector numerado 1..10 com `**Answer:**`.
    assert "## Fake Headline Detector" in md_en
    assert "1. Headline option number 1." in md_en
    assert "10. Headline option number 10." in md_en
    assert "**Answer:** Headlines 3 and 8 are fake." in md_en
    # BL-007 & BL-018: todos os itens de Quick Picks eram duplicata/teaser/evergreen -> seção omitida!
    assert "## Quick Picks" not in md_en

    # Quando > 6 bullets em Markets, subtítulos devem sair estritamente em inglês.
    ed_merc_g = ed_ok.model_copy(
        update={
            "mercado": FechamentoMercadoV7(
                indices=[ItemCotacaoV7(ativo=f"Index {i}", detalhe=f"up {i}.0%.") for i in range(1, 5)],
                commodities=[ItemCotacaoV7(ativo=f"Gold {i}", detalhe=f"at US$ {2600 + i}.") for i in range(1, 5)],
            )
        }
    )
    md_en_g = renderizar_edicao_v7(ed_merc_g, programa="The Out of Order Dispatch", idioma="en")
    assert "### Indices" in md_en_g
    assert "### Commodities" in md_en_g
    assert "### Índices" not in md_en_g


def test_v74_0_bl016_preterito_em_retrospectivas_e_bl018_evergreen_pt():
    # BL-016 (PT-BR e EN-CA)
    pt = ancorar_verbos_futuro_datas_passadas_v7(
        "# 29 de dezembro de 2026\n\nTim Cook deixará o cargo em setembro de 2026.\nE novo chip chegará em março de 2027.",
        idioma="pt",
    )
    assert "deixou o cargo em setembro de 2026" in pt
    assert "chegará em março de 2027" in pt

    en = ancorar_verbos_futuro_datas_passadas_v7(
        "# January 2, 2027\n\nTim Cook will step down in September 2026.",
        idioma="en",
    )
    assert "stepped down in September 2026" in en

    # BL-018: evergreen sem número/evento sai do Giro, mas notícia com número ou ação concreta permanece.
    ed_giro = EdicaoEstruturadaV7(
        data_cabecalho="2 de janeiro de 2027",
        materias=[MateriaV7(titulo="Pauta principal", paragrafos=["Empresa fechou acordo hoje."])],
        giro_rapido=[
            ItemGiroV7(rotulo="Data Centers", texto="Uso de IA em data centers aumenta a demanda por energia elétrica."),
            ItemGiroV7(rotulo="OpenAI", texto="OpenAI anunciou investimento de US$ 500 milhões em novos servidores."),
        ],
    )
    md_g = renderizar_edicao_v7(ed_giro, programa="Hackeando o Problema", idioma="pt")
    assert "Data Centers" not in md_g
    assert "OpenAI" in md_g
