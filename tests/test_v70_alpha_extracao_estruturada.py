# -*- coding: utf-8 -*-
"""Testes offline completos da release v7.0.0-alpha (extração estruturada, dedup cross-lang e higiene)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from google.genai import types

from espelho_magico import config
from espelho_magico.consolidacao import (
    normalizar_decimais_ptbr,
    remover_negrito_numeros_isolados,
    sanear_bastidores_prosa,
)
from espelho_magico.extrator_v7 import (
    EdicaoEstruturadaV7,
    construir_response_schema_gemini,
    extrair_edicao_estruturada_v7,
    obter_categorias_giro_programa,
    validar_schema_gemini_limpo,
)
from espelho_magico.grounding import aplicar_vinculos_entidades
from espelho_magico.pipeline import ConfigGrupo, Opcoes, Pipeline, aplicar_triagem_lote_rss_configs
from espelho_magico.renderizador_v7 import renderizar_edicao_v7
from espelho_magico.triagem_lote import aplicar_triagem_lote_itens
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import _higienizar_candidato, auditar_markdown_qa
from orquestrador import parse_args

ROOT = Path(__file__).resolve().parent.parent


# --- 1. Schema v7 limpo (zero $defs/$ref/anyOf/additionalProperties) ---------


def test_v70_schema_gemini_sem_chaves_proibidas_e_serializavel():
    assert VERSAO_ORQUESTRADOR == "v7.0.1-alpha"

    for prog in ("Pipoca Vencida", "Controle Quebrado", "Hackeando o Problema", "Gol Contra"):
        cats = obter_categorias_giro_programa(prog)
        schema = construir_response_schema_gemini(cats)
        assert validar_schema_gemini_limpo(schema) == []

        bruto = json.dumps(schema, ensure_ascii=False)
        for proibido in ("$defs", "$ref", "anyOf", "oneOf", "additionalProperties"):
            assert proibido not in bruto

        # Valida serialização real no SDK google-genai sem HTTP 400 de estrutura.
        cfg_sdk = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=schema,
        )
        dumped = cfg_sdk.model_dump(exclude_none=True)
        assert "response_schema" in dumped
        assert dumped["response_mime_type"] == "application/json"


# --- 2. Renderizador determinístico com subsecoes[] aninhadas e giro tipado --


def test_v70_renderizador_deterministico_subsecoes_giro_e_coerencia_categoria():
    edicao = EdicaoEstruturadaV7.model_validate(
        {
            "data_cabecalho": "25 de dezembro de 2026",
            "materias": [
                {
                    "titulo": "A Coca-Cola inventou o Papai Noel?",
                    "paragrafos": [
                        "Informações de bastidores indicam que a empresa não criou a roupa vermelha, mas padronizou a estética moderna.",
                    ],
                    "subsecoes": [
                        {
                            "titulo": "Evolução histórica e influências:",
                            "paragrafos": [
                                "Em 1822, Clement Clarke Moore publicou o poema clássico.",
                            ],
                            "bullets": [
                                "**1822:** Poema descreveu o velhinho entrando pela chaminé.",
                                "**1860:** Thomas Nast popularizou o visual no Polo Norte.",
                            ],
                        },
                        {
                            "titulo": "Subseção fantasma sem conteúdo",
                            "paragrafos": [],
                            "bullets": [],
                        },
                    ],
                },
                {
                    "titulo": "Matéria casca vazia",
                    "paragrafos": [],
                    "bullets": [],
                    "subsecoes": [],
                },
            ],
            "giro_rapido": [
                {
                    "categoria": "Futebol Internacional",
                    "rotulo": "Real Madrid",
                    "texto": "O clube descartou a saída de Éder Militão após sondagem inglesa.",
                },
                {
                    "categoria": "Futebol Internacional",
                    "rotulo": "Barcelona",
                    "texto": "A diretoria acertou renovação de contrato com jovem lateral até 2029.",
                },
                {
                    # Incoerência simulada: clube brasileiro marcado como Futebol Internacional deve ser realocado.
                    "categoria": "Futebol Internacional",
                    "rotulo": "São Paulo",
                    "texto": "O atacante Tetê jogará a Copa São Paulo pelo sub-20 em janeiro de 2027.",
                },
                {
                    "categoria": "Futebol Brasileiro",
                    "rotulo": "Flamengo",
                    "texto": "O elenco principal se reapresenta em **4** de janeiro com **10 dias** até o Carioca.",
                },
            ],
        }
    )

    md = renderizar_edicao_v7(edicao, programa="Gol Contra", idioma="pt")
    assert md.startswith("# 25 de dezembro de 2026")
    assert "## A Coca-Cola inventou o Papai Noel\n" in md
    assert "### Evolução histórica e influências\n" in md
    assert "Subseção fantasma" not in md
    assert "Matéria casca vazia" not in md
    assert "Apurações reservadas indicam" in md
    assert "de detalhes internos" not in md
    assert "- **Real Madrid:**" in md
    assert "- **São Paulo:**" in md
    assert "**10 dias**" not in md and "10 dias" in md
    assert "**4**" not in md
    # Garante que São Paulo (clube BR) NÃO ficou sob ### Futebol Internacional.
    pos_int = md.index("### Futebol Internacional")
    pos_br = md.index("### Futebol Brasileiro")
    pos_sp = md.index("- **São Paulo:**")
    assert pos_int < pos_br < pos_sp


# --- 3. Fallback automático e silencioso para legado v6.x --------------------


def test_v70_fallback_automatico_para_legado_em_erro_api_ou_json(tmp_path):
    class GeminiQuebrado:
        def gerar_json(self, *args, **kwargs):
            raise RuntimeError("400 INVALID_ARGUMENT simulado")

    ed, meta = extrair_edicao_estruturada_v7(
        "<documento_entrada>Notícia teste</documento_entrada>",
        programa="Controle Quebrado",
        gerenciador_gemini=GeminiQuebrado(),
    )
    assert ed is None
    assert meta["sucesso"] is False
    assert "RuntimeError" in meta["motivo_erro"]

    # Integração no Pipeline: falha no extrator_v7 aciona automaticamente o legado v6.x sem quebrar.
    chamadas_legado = []

    class FakeExtrator:
        def __init__(self):
            self.gemini = GeminiQuebrado()

        def definir_callback_evento(self, cb):
            pass

        def resetar_modelos_usados(self):
            pass

        def obter_modelos_usados(self):
            return ["gemini-3-flash-preview"]

        def extrair(self, conteudo, prompt, **_kwargs):
            chamadas_legado.append(conteudo)
            return (
                "# 25 de dezembro de 2026\n\n"
                "## Estúdio anuncia expansão oficial de RPG clássico para 2027\n\n"
                "A desenvolvedora confirmou o lançamento global da expansão com 12 horas inéditas de campanha, "
                "três novas regiões exploráveis e modo cooperativo local para consoles e PC.\n\n"
                "Segundo o estúdio, o pacote adicional será distribuído gratuitamente em março de 2027 para todos "
                "os jogadores que já possuem a edição base do título.\n"
            )

    pipe = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, sem_som=True, sem_memoria=True),
        extrator=FakeExtrator(),
        drive_service=None,
        gmail_service=None,
    )
    pipe.pasta_saida = tmp_path / "out"
    pipe.pasta_cache_partes = tmp_path / "cache"
    pipe.caminho_controle_fontes = tmp_path / "fontes.json"
    pipe.caminho_controle_noticias = tmp_path / "noticias.json"
    pipe.caminho_controle_edicoes = tmp_path / "edicoes.json"
    pipe.caminho_memoria_editorial = tmp_path / "mem.db"
    cfg = ConfigGrupo(
        chave="notícias de games",
        emails=[{
            "id": "rss_1",
            "assunto": "Controle Quebrado RSS",
            "remetente": "rss@local",
            "data": "25/12/2026",
            "origem": "rss",
            "conteudo_html": "<article><h2>Estúdio anuncia expansão oficial de RPG</h2><p>Lançamento em 2027 com 12 horas de campanha.</p></article>",
        }],
        titulo_base="Controle Quebrado",
        nome_final="Controle Quebrado #318",
    )
    res = pipe._executar_grupo_interno(cfg, 0.0)
    assert res.status in ("dry", "ok", "parcial")
    assert len(chamadas_legado) >= 1


# --- 4. Roteamento por flag & isolamento 100% do Dispatch (EN) ---------------


def test_v70_roteamento_por_flag_e_isolamento_dispatch():
    # Piloto padrão: apenas os 3 RSS entram na v7.
    for prog in ("Pipoca Vencida", "Controle Quebrado", "Hackeando o Problema"):
        assert config.programa_usa_extracao_v7(prog) is True

    # Outros 7 ficam no legado por padrão.
    for prog in (
        "Boletim Fora de Ordem",
        "Fechamento de Caixa",
        "Gol Contra",
        "Ata de Reunião",
        "Alucinação Sintética",
        "Diagnóstico Sincero",
        "The Out of Order Dispatch",
    ):
        assert config.programa_usa_extracao_v7(prog) is False

    # Flag --extracao-json força PT-BR, mas NUNCA quebra o isolamento do Dispatch (EN).
    assert config.programa_usa_extracao_v7("Boletim Fora de Ordem", forcar_v7=True) is True
    assert config.programa_usa_extracao_v7("The Out of Order Dispatch", forcar_v7=True) is False
    assert config.programa_usa_extracao_v7("Boletim Fora de Ordem", forcar_v7=True, idioma="en") is False

    # Flag --sem-extracao-json desliga até os 3 pilotos.
    assert config.programa_usa_extracao_v7("Controle Quebrado", forcar_v7=False) is False

    # CLI flags parseiam corretamente.
    assert parse_args(["--extracao-json"]).extracao_json is True
    assert parse_args(["--sem-extracao-json"]).extracao_json is False
    assert parse_args([]).extracao_json is None


# --- 5. Dedup cross-language d-1..d-2 no triagem_lote ------------------------


def test_v70_triagem_lote_dedup_cross_language_descarta_steelslayer_preserva_ivanti(tmp_path):
    payloads_recebidos = []

    def fake_llm(payload_json, _prompt_sys):
        payloads_recebidos.append(json.loads(payload_json))
        return json.dumps(
            {
                "itens": [
                    {
                        "id": "n1",
                        "escopo_ok": True,
                        "motivo_escopo": "",
                        "evergreen": False,
                        "evento_key": "silksong-steelslayer-dlc",
                        "dono_sugerido": None,
                        "destaque_score": 8,
                        "complemento_util": False,
                        "duplicata_recente": True,
                        "continuacao_nova": False,
                    },
                    {
                        "id": "n2",
                        "escopo_ok": True,
                        "motivo_escopo": "",
                        "evergreen": False,
                        "evento_key": "ivanti-microsoft-relatorio-tecnico",
                        "dono_sugerido": None,
                        "destaque_score": 9,
                        "complemento_util": False,
                        "duplicata_recente": True,
                        "continuacao_nova": True,
                    },
                ]
            }
        )

    historico_d1 = [
        {
            "titulo_secao": "Team Cherry Announces Steelslayer Free Expansion for Hollow Knight: Silksong",
            "entidades_chave": "Team Cherry|Steelslayer|Hollow Knight: Silksong",
        },
        {
            "titulo_secao": "Falha zero-day em servidores Ivanti é explorada ativamente",
            "entidades_chave": "Ivanti|CVE-2026-9999",
        },
    ]
    itens = [
        {
            "id": "n1",
            "titulo": "Team Cherry anuncia Steelslayer, segunda expansão gratuita de Hollow Knight: Silksong",
            "lead": "Expansão gratuita chega no início de 2027 com novos chefes.",
        },
        {
            "id": "n2",
            "titulo": "Microsoft publica relatório técnico detalhando ataques contra falha da Ivanti",
            "lead": "Análise inédita revela cadeia de exploração pós-invasão e indicador de comprometimento.",
        },
    ]
    cfg = {"diretorio_cache": str(tmp_path / "cache_tl"), "usar_cache": False}

    filtrados, stats = aplicar_triagem_lote_itens(
        "Controle Quebrado",
        itens,
        cliente_llm=fake_llm,
        cfg=cfg,
        itens_recentes=historico_d1,
    )
    assert payloads_recebidos
    assert "historico_recente_d1_d2" in payloads_recebidos[0]
    assert len(payloads_recebidos[0]["historico_recente_d1_d2"]) == 2
    # Steelslayer (duplicata_recente=True, continuacao_nova=False) descartado; Ivanti (continuacao_nova=True) preservado!
    assert stats["descartados_duplicata_recente"] == 1
    assert [it["id"] for it in filtrados] == ["n2"]
    assert filtrados[0].get("continuacao_nova") is True

    # Verifica também que aplicar_triagem_lote_rss_configs expõe a métrica sem quebrar sem DB.
    res_vazio = aplicar_triagem_lote_rss_configs([], cliente_llm=fake_llm, caminho_memoria=None)
    assert "descartados_duplicata_recente" in res_vazio


# --- 6. Grounding ex-/apelido, bastidores contextual, negrito, CVSS & prompts


def test_v70_grounding_silencia_ex_e_apelido_curto_preservando_conflito_real():
    entidades = [
        {"nome": "Luiz Eduardo Baptista", "vinculo": "Flamengo", "confianca": "alta"},
        {"nome": "Pedro Henrique", "vinculo": "Flamengo", "confianca": "alta"},
        {"nome": "Josmar", "vinculo": "Flamengo", "confianca": "alta"},
        {"nome": "Jhon Arias", "vinculo": "Palmeiras", "confianca": "alta"},
    ]
    md = (
        "# Gol Contra #232\n\n"
        "## Flamengo projeta colher frutos da geração sub-16\n\n"
        "O presidente do clube, Luiz Eduardo Baptista (Bap), destacou a reformulação. "
        "O Flamengo trouxe Pedro Henrique (ex-Paysandu) e Josmar (ex-Avaí).\n\n"
        "## Movimentações no Brasileirão\n\n"
        "Destaque para Jhon Arias (Fluminense) na partida.\n"
    )
    with patch("espelho_magico.config.GROUNDING_PRESERVAR_VINCULO_TEXTO", True):
        novo, info = aplicar_vinculos_entidades(md, entidades)

    assert "Luiz Eduardo Baptista (Bap)" in novo
    assert "Pedro Henrique (ex-Paysandu)" in novo
    assert "Josmar (ex-Avaí)" in novo
    # Bap, ex-Paysandu e ex-Avaí NÃO geram alerta `vinculo_conflito_web_revisar`; apenas Jhon Arias gera.
    assert len(info["preservados_conflito_web"]) == 1
    assert "Jhon Arias" in info["preservados_conflito_web"][0]

    qa = auditar_markdown_qa(
        novo,
        nome="Gol Contra #232.md",
        idioma="pt",
        alertas_grounding=info["alertas_causalidade"],
        programa="Gol Contra",
    )
    avisos_conflito = [a["msg"] for a in qa["alertas"] if a["codigo"] == "vinculo_conflito_web_revisar"]
    assert len(avisos_conflito) == 1
    assert "Jhon Arias" in avisos_conflito[0]


def test_v70_bastidores_contextual_negrito_numeros_cvss_e_prompts():
    # 1) Bastidores contextual sem jamais produzir 'de detalhes internos'
    txt_b = (
        "Informações de bastidores indicam nova escolha na Justiça.\n"
        "O executivo teria atuado nos bastidores do acordo bilateral.\n"
        "O time viveu bastidores agitados e negociou nos bastidores.\n"
    )
    out_b = sanear_bastidores_prosa(txt_b)
    assert "Apurações reservadas indicam nova escolha na Justiça." in out_b
    assert "atuado fora dos holofotes no acordo bilateral." in out_b
    assert "articulações internas agitados" in out_b or "articulações internas" in out_b
    assert "fora dos holofotes." in out_b
    assert "detalhes internos" not in out_b.lower()

    # 2) Remoção de negrito residual em números isolados (no auto-reparo e utilitário)
    md_num = (
        "## Flamengo sub-16\n\n"
        "A base reduziu de **404** para **120** atletas (**70%**, cerca de **284** garotos) em **2026**, "
        "com **12 ou 13** reforços e **10 dias** de preparo.\n"
        "- **1822:** Poema original publicado.\n"
    )
    limpo_num = _higienizar_candidato(md_num, "pt")
    assert "**404**" not in limpo_num and "404" in limpo_num
    assert "**120**" not in limpo_num and "**70%**" not in limpo_num
    assert "**284**" not in limpo_num and "**2026**" not in limpo_num
    assert "**12 ou 13**" not in limpo_num and "12 ou 13" in limpo_num
    assert "**10 dias**" not in limpo_num and "10 dias" in limpo_num
    assert "- **1822:** Poema original publicado." in limpo_num
    assert remover_negrito_numeros_isolados("Total de **270** garotos.") == "Total de 270 garotos."

    # 3) Decimais CVSS 9.1 / 10.0 / v3.1 de 9.8 preservando 25.12.7, v6.15.3 e CVE
    txt_cvss = (
        "A falha CVE-2026-4410 recebeu CVSS v3 de 9.1 e pontuação máxima de 10.0, "
        "além de CVSS v3.1 de 9.8 na versão 25.12.7 (orquestrador v6.15.3)."
    )
    out_cvss = normalizar_decimais_ptbr(txt_cvss, idioma="pt")
    assert "CVSS v3 de 9,1" in out_cvss
    assert "pontuação máxima de 10,0" in out_cvss
    assert "CVSS v3.1 de 9,8" in out_cvss
    assert "25.12.7" in out_cvss
    assert "v6.15.3" in out_cvss
    assert "CVE-2026-4410" in out_cvss

    # 4) Novas travas nos prompts de áudio, vídeo curto e extração
    tpl_pt = (ROOT / "prompts" / "template_base.txt").read_text(encoding="utf-8").lower()
    assert "duplo sentido sexual forçado" in tpl_pt
    assert "choque de lentes" in tpl_pt

    tpl_en = (ROOT / "prompts" / "podcast_en_the_out_of_order_dispatch.md").read_text(encoding="utf-8").lower()
    assert "clashing lenses" in tpl_en
    assert "double entendres" in tpl_en

    reels = (ROOT / "prompts" / "video_curto_pt_br_universal.md").read_text(encoding="utf-8").lower()
    assert "1ª manchete (`##`)" in reels
    assert "por suspeita de" in reels and "em investigação" in reels

    ext_md = (ROOT / "espelho_magico" / "prompts" / "espelho_magico.md").read_text(encoding="utf-8").lower()
    assert "trava de tease oco" in ext_md
    assert "estima os gastos" in ext_md

    # Confirma objeto auxiliar sem erro
    assert SimpleNamespace(ok=True).ok is True


# --- 7. Regressão ponta a ponta do caminho v7 em _executar_grupo_interno -----


def test_v70_1_pipeline_executar_grupo_v7_ponta_a_ponta_sem_unbound_local(tmp_path):
    """Executa `_executar_grupo_interno` no caminho v7 com dry_run=False até o retorno final."""
    payload_v7 = {
        "data_cabecalho": "25 de dezembro de 2026",
        "materias": [
            {
                "titulo": "Estúdio anuncia expansão gratuita para 2027",
                "paragrafos": [
                    "A desenvolvedora confirmou uma nova expansão gratuita prevista para março de 2027, "
                    "com 12 horas inéditas de campanha, três áreas exploráveis e trilha sonora original "
                    "para todos os jogadores de PC e consoles.",
                ],
                "subsecoes": [
                    {
                        "titulo": "Novos chefes e modo cooperativo",
                        "paragrafos": [
                            "O pacote adicional traz cinco chefes inéditos e suporte a modo cooperativo local.",
                        ],
                    }
                ],
            }
        ],
        "giro_rapido": [
            {
                "categoria": "Lançamentos e Estúdios",
                "rotulo": "Capcom",
                "texto": "A empresa registrou lucro operacional de US$ 120 milhões no trimestre.",
            }
        ],
    }

    class FakeGeminiV7:
        def gerar_json(self, *args, **kwargs):
            return json.dumps(payload_v7, ensure_ascii=False), "gemini-3-flash-preview"

    class FakeExtratorV7:
        def __init__(self):
            self.gemini = FakeGeminiV7()

        def definir_callback_evento(self, cb):
            pass

        def resetar_modelos_usados(self):
            pass

        def obter_modelos_usados(self):
            return ["gemini-3-flash-preview"]

        def extrair(self, *_args, **_kwargs):
            raise AssertionError("O caminho v7 bem-sucedido não deve chamar o extrator legado!")

    uploads = []
    pipe = Pipeline(
        Opcoes(dry_run=False, interativo=False, sem_ui=True, sem_som=True, sem_memoria=True, extracao_json=True),
        extrator=FakeExtratorV7(),
        drive_service=object(),
        gmail_service=None,
    )
    pipe.pasta_saida = tmp_path / "out"
    pipe.pasta_cache_partes = tmp_path / "cache"
    pipe.pasta_prompts_temp = tmp_path / "prompts"
    pipe.caminho_controle_fontes = tmp_path / "fontes.json"
    pipe.caminho_controle_noticias = tmp_path / "noticias.json"
    pipe.caminho_controle_edicoes = tmp_path / "edicoes.json"
    pipe.caminho_memoria_editorial = tmp_path / "mem.db"
    pipe.salvar_prompt = False

    def fake_upload(_svc, caminho, nome_arq, retornar_id=False):
        uploads.append((str(caminho), nome_arq))
        return "drive_id_fake_318" if retornar_id else True

    cfg = ConfigGrupo(
        chave="notícias de games",
        emails=[{
            "id": "rss_v7_1",
            "assunto": "Controle Quebrado RSS",
            "remetente": "rss@local",
            "data": "25/12/2026",
            "origem": "rss",
            "conteudo_html": "<article><h2>Estúdio anuncia expansão gratuita</h2><p>Lançamento em março de 2027.</p></article>",
        }],
        titulo_base="Controle Quebrado",
        nome_final="Controle Quebrado #318.md",
    )

    with (
        patch("espelho_magico.pipeline.upload_para_drive", side_effect=fake_upload),
        patch("espelho_magico.pipeline.registrar_qa_programa"),
        patch("espelho_magico.pipeline.registrar_drive_id_edicao"),
        patch("espelho_magico.pipeline.enriquecer_vinculos_entidades_detalhado", side_effect=lambda md, **_kw: (md, {})),
        patch("espelho_magico.config.QA_AUDITOR_SEMANTICO_ATIVO", False),
    ):
        res = pipe._executar_grupo_interno(cfg, 0.0)

    assert res.status in ("ok", "parcial")
    assert res.drive_id == "drive_id_fake_318"
    assert res.subsecoes == 1
    assert len(uploads) == 1
    assert (tmp_path / "out" / "Controle Quebrado #318.md").is_file()
    edicoes = json.loads((tmp_path / "edicoes.json").read_text(encoding="utf-8"))
    assert edicoes.get("Controle Quebrado") == 318

