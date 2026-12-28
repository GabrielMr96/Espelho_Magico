# -*- coding: utf-8 -*-
"""Testes unitários offline da release v7.2.1-alpha:
1) Endurecimento do `spotify_copy.py` (titular `gemini-3-flash-preview`, sufixo exato `— <Programa> #<N>`,
   P1 <= 120 chars, bloqueio de números/ordinais por extenso evitáveis, bloqueio de `$` sem prefixo US$/CA$ no EN-CA,
   regras de P3 PT-BR com Spotify + verbo de ação para `@centraldocaos.pod` + veto a aberturas clonadas, e retry corretivo).
2) Trava de luto na roleta de aberturas (`Velório Irônico` bloqueado com óbito/tragédia) e `{DOMINIO_PRATICO}` por nicho.
3) Correções da rodada `28/12`: auto-resgate `v6.x` (autopromoção `200,000` + aderência temática ao anexar parágrafo),
   Grounding (aposto com vírgula `O presidente do STF, Edson Fachin,`, `O ministro Flávio Dino`, siglas obscuras `ATMA`,
   rótulos `Dardos profissional` e conflito `Leonardo Jardim (Seleção da Argélia)` no Flamengo), higiene de Giro/hierarquia
   (`###` genéricos redundantes achatados, poda de bullets ocos + remoção de Giro vazio, promoção de `### A Year in Numbers`,
   `### Runner-up:...` e `### Judiciário... (Retrospectiva...)`) e QA `conflito_placar_clube` com apelidos (`Citizens`).
"""

from __future__ import annotations

from pathlib import Path

from espelho_magico import config
from espelho_magico.consolidacao import (
    filtrar_bullets_ocos_sem_fato,
    promover_subsecoes_desconexas,
    remover_enquetes_e_feedback_newsletter,
    remover_subtitulos_genericos_redundantes_giro,
     remover_tag_entidade_redundante_na_frase,
)
from espelho_magico.grounding import (
    _eh_vinculo_generico_bloqueado,
    aplicar_vinculos_entidades,
    tem_evidencia_vinculo_nas_manchetes,
    validar_coerencia_contextual_vinculo,
)
from espelho_magico.prompt_renderer import markdown_contem_luto, renderizar_prompt_programa
from espelho_magico.renderizador_v7 import EdicaoEstruturadaV7, ItemGiroV7, MateriaV7, renderizar_edicao_v7
from espelho_magico.spotify_copy import gerar_e_salvar_copy_spotify, validar_saida_spotify
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import (
    _analisar_integridade,
    _mesclar_secoes_recuperadas,
    _trechos_para_integridade,
    detectar_conflito_placar_clube,
)

ROOT = Path(__file__).resolve().parent.parent


# --- BLOCO 1: Endurecimento do spotify_copy.py --------------------------------


def test_v72_1_versao_e_modelo_titular_spotify():
    assert VERSAO_ORQUESTRADOR.startswith("v7.")
    assert config.SPOTIFY_COPY_MODELOS[0] == "gemini-3-flash-preview"
    assert config.SPOTIFY_COPY_MODELOS[1] == "gemini-helium"
    assert any("flash-lite" in m for m in config.SPOTIFY_COPY_MODELOS[2:])
    assert config.SPOTIFY_COPY_MAX_CHARS_P1 == 120


def test_v72_1_spotify_validador_endurecido_pt_e_en(tmp_path):
    # 1) PT-BR: rejeita sufixo errado, P1 > 120 chars, extenso evitável, P3 sem Spotify,
    #    @centraldocaos.pod sem verbo de ação e abertura clonada "Deixe suas 5 estrelas".
    rascunho_pt_invalido = (
        "```text\n"
        "Tragédia deixa uma morte e décimo corte no orçamento — Boletim #999\n"
        "```\n\n"
        "```html\n"
        "<p>" + ("O governo anunciou medidas emergenciais após cinco anos de impasse fiscal na capital federal com impacto imediato hoje. " * 2)[:132] + "</p>\n"
        "<p>O pacote prevê ajuste de dois dígitos nas contas públicas e revisão do terceiro lote.</p>\n"
        '<p>Deixe suas 5 estrelas, deixe seu comentário e <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        "```"
    )
    v_pt = validar_saida_spotify(
        rascunho_pt_invalido,
        programa="Boletim Fora de Ordem",
        numero_edicao=363,
        idioma="pt",
    )
    assert v_pt["ok"] is False
    erros_pt = " | ".join(v_pt["erros"])
    assert "titulo_sem_sufixo_exato" in erros_pt
    assert "p1_acima_120_chars" in erros_pt
    assert "numero_ou_ordinal_por_extenso_titulo" in erros_pt
    assert "numero_ou_ordinal_por_extenso_p2" in erros_pt
    assert "p3_sem_mencao_spotify" in erros_pt
    assert "p3_instagram_sem_verbo_acao" in erros_pt
    assert "p3_abertura_corporativa_banida" in erros_pt

    # 2) EN-CA: rejeita sufixo sem `— The Out of Order Dispatch #107`, `$` sem prefixo US$/CA$ e número por extenso.
    rascunho_en_invalido = (
        "```text\n"
        "Ottawa Freezes Rates for Five Years After $17B Deal (#107)\n"
        "```\n\n"
        "```html\n"
        "<p>Mark Carney holds the line in Ottawa after a $17 billion settlement shakes Bay Street.</p>\n"
        "<p>We also unpack the third Straighter crisis and CA$400 million in federal transit cuts.</p>\n"
        "<p>Drop 5 stars, comment, and follow The Out of Order Dispatch on Spotify.</p>\n"
        "```"
    )
    v_en = validar_saida_spotify(
        rascunho_en_invalido,
        programa="The Out of Order Dispatch",
        numero_edicao=107,
        idioma="en",
    )
    assert v_en["ok"] is False
    erros_en = " | ".join(v_en["erros"])
    assert "titulo_sem_sufixo_exato" in erros_en
    assert "moeda_sem_prefixo_us_ou_ca" in erros_en
    assert "numero_ou_ordinal_por_extenso_titulo" in erros_en
    assert "numero_ou_ordinal_por_extenso_p2" in erros_en

    # 3) Exceções lexicais naturais ("segunda-feira", "primeiro-ministro", "Prime Minister", "Middle Powers") passam limpas!
    rascunho_pt_ok = (
        "```text\n"
        "STF trava emendas de R$ 4,2 bilhões na segunda-feira — Boletim Fora de Ordem #363\n"
        "```\n\n"
        "```html\n"
        "<p>O Supremo bloqueou R$ 4,2 bilhões em emendas após 1 morte em operação no Rio.</p>\n"
        "<p>Também cobrimos a visita do primeiro-ministro ao Congresso e o 10º corte de juros.</p>\n"
        '<p>Avalie com 5 estrelas e comente aqui no Spotify, e siga <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        "```"
    )
    res_pt_ok = validar_saida_spotify(
        rascunho_pt_ok,
        programa="Boletim Fora de Ordem",
        numero_edicao=363,
        idioma="pt",
    )
    assert res_pt_ok["ok"] is True, res_pt_ok["erros"]

    rascunho_en_ok = (
        "```text\n"
        "Meta Pays US$17B Tax Bill as Ottawa Shifts Trade — The Out of Order Dispatch #107\n"
        "```\n\n"
        "```html\n"
        "<p>Prime Minister Mark Carney pivots to Middle Powers while Meta settles a US$17B bill.</p>\n"
        "<p>Plus CA$400M in rail upgrades and 3 Straighter tariff Flashpoints heading into 2027.</p>\n"
        "<p>Rate us 5 stars, drop a comment, and follow The Out of Order Dispatch on Spotify.</p>\n"
        "```"
    )
    res_en_ok = validar_saida_spotify(
        rascunho_en_ok,
        programa="The Out of Order Dispatch",
        numero_edicao=107,
        idioma="en",
    )
    assert res_en_ok["ok"] is True, res_en_ok["erros"]

    # 4) Retry corretivo explícito envia os códigos exatos e grava na 2ª tentativa.
    prompts_vistos = []

    def fake_llm_retry(_conteudo, prompt_sys):
        prompts_vistos.append(prompt_sys)
        if len(prompts_vistos) == 1:
            return rascunho_pt_invalido, "gemini-3-flash-preview"
        assert "p1_acima_120_chars" in prompt_sys
        assert "p3_abertura_corporativa_banida" in prompt_sys
        return rascunho_pt_ok, "gemini-3-flash-preview"

    out = gerar_e_salvar_copy_spotify(
        "# Boletim Fora de Ordem #363 — segunda-feira, 28 de dezembro de 2026\n\n## STF trava emendas\n\nFato.\n",
        programa="Boletim Fora de Ordem",
        nome_arquivo_md="Boletim Fora de Ordem #363.md",
        pasta_saida=tmp_path,
        chamador_llm=fake_llm_retry,
        base_dir=ROOT,
    )
    assert out["sucesso"] is True
    assert out["tentativas"] == 2


# --- BLOCO 2: Trava de luto na roleta + domínio prático limpo por nicho -------


def test_v72_1_trava_luto_bloqueia_velorio_ironico_e_dominio_pratico_limpo():
    md_luto_pt = (
        "# Boletim Fora de Ordem #363 — segunda-feira, 28 de dezembro de 2026\n\n"
        "## Temporal causa 3 mortes e deixa desabrigados no litoral\n\n"
        "A Defesa Civil confirmou três óbitos após deslizamento na madrugada.\n"
    )
    md_sem_luto = (
        "# Gol Contra #234 — segunda-feira, 28 de dezembro de 2026\n\n"
        "## Flamengo vence clássico e lidera tabela do Carioca\n\n"
        "Equipe rubro-negra somou 12 pontos na rodada.\n"
    )
    assert markdown_contem_luto(md_luto_pt, idioma="pt") is True
    assert markdown_contem_luto(md_sem_luto, idioma="pt") is False

    # Mesmo forçando `velorio_ironico`, o episódio com óbito/morte real deve cair em abertura seca/neutra!
    prompt_luto = renderizar_prompt_programa(
        "Boletim Fora de Ordem",
        dinamicas_forcadas={
            "abertura": "velorio_ironico",
            "atrito": "complemento_afiado",
            "conducao": "foco_no_dominio",
            "quadro": "sem_quadro",
            "saideira": "pergunta_pro_ouvinte",
            "fecho": "assinatura_direta",
        },
        numero_edicao=363,
        data_ref="2026-12-28",
        md_texto=md_luto_pt,
    )
    assert "Velório Irônico" not in prompt_luto
    assert "Manchete Seca" in prompt_luto

    # No Gol Contra, `foco_no_dominio` (`Olhar Prático`) jamais vaza "tela, gameplay ou código".
    prompt_gol = renderizar_prompt_programa(
        "Gol Contra",
        dinamicas_forcadas={
            "abertura": "manchete_seca",
            "atrito": "complemento_afiado",
            "conducao": "foco_no_dominio",
            "quadro": "sem_quadro",
            "saideira": "pergunta_pro_ouvinte",
            "fecho": "assinatura_direta",
        },
        numero_edicao=234,
        data_ref="2026-12-28",
        md_texto=md_sem_luto,
    )
    assert "gameplay" not in prompt_gol
    assert "código" not in prompt_gol
    assert "(campo, tabela e vestiário)" in prompt_gol
    assert "{DOMINIO_PRATICO}" not in prompt_gol


# --- BLOCO 3: Auto-resgate v6.x, Grounding, Giro/Hierarquia e Placar ESPN ----


def test_v72_1_autoresgate_ignora_autopromocao_e_bloqueia_paragrafo_sem_aderencia():
    fonte = (
        "## The Mark Carney Government and the Middle Powers Push\n\n"
        "Ottawa announced a CA$450 million trade corridor pact with European allies in December 2026.\n\n"
        "The Peak now reaches over 200,000 readers across our daily business newsletters in Canada.\n"
    )
    saida = (
        "# The Out of Order Dispatch #107 — Monday, December 28, 2026\n\n"
        "## The Mark Carney Government and the Middle Powers Push\n\n"
        "Ottawa announced a CA$450 million trade corridor pact with European allies in December 2026.\n"
    )
    pct, _pres, faltantes, _prop, entrada_limpa = _analisar_integridade(fonte, saida)
    assert "200000" not in faltantes
    assert pct == 100
    assert _trechos_para_integridade(entrada_limpa, {"200000": "200,000"}) == ""

    # E `remover_enquetes_e_feedback_newsletter` limpa bullet de autopromoção caso o LLM extraia:
    md_com_promo = (
        "## A Year in Numbers\n\n"
        "- **5:** Bank of Canada rate cuts in 2026.\n"
        "- **200,000:** Active readers across our daily business newsletters.\n"
    )
    limpo_promo = remover_enquetes_e_feedback_newsletter(md_com_promo)
    assert "200,000" not in limpo_promo
    assert "Bank of Canada" in limpo_promo

    # Bloqueia parágrafo fora de contexto ("wellness travel trends") colado no fim de "Mark Carney" no merge:
    recuperado_contaminado = (
        "# The Out of Order Dispatch #107 — Monday, December 28, 2026\n\n"
        "## The Mark Carney Government and the Middle Powers Push\n\n"
        "Ottawa announced a CA$450 million trade corridor pact with European allies in December 2026.\n\n"
        "Looking further ahead, 2027 is expected to be defined by eight specific wellness travel trends, "
        "ranging from longevity retreats to nocturnal tourism.\n"
    )
    mesclado_full = _mesclar_secoes_recuperadas(saida, recuperado_contaminado, full_doc=True)
    mesclado_part = _mesclar_secoes_recuperadas(saida, recuperado_contaminado, full_doc=False)
    assert "wellness travel trends" not in mesclado_full
    assert "wellness travel trends" not in mesclado_part
    assert "CA$450 million trade corridor" in mesclado_full


def test_v72_1_grounding_aposto_virgula_sigla_obscura_e_conflito_clube():
    # 1) Cargo antes do nome com ou sem vírgula apositiva jamais recebe tag redundante
    md_stf = (
        "# Boletim Fora de Ordem #363\n\n"
        "## STF julga orçamento secreto\n\n"
        "O presidente do STF, Edson Fachin, pautou a ação enquanto o ministro Flávio Dino cobrou transparência.\n"
    )
    out_stf, det_stf = aplicar_vinculos_entidades(
        md_stf,
        [
            {"nome": "Edson Fachin", "vinculo": "Presidente do STF", "confianca": "alta"},
            {"nome": "Flávio Dino", "vinculo": "STF", "confianca": "alta"},
        ],
    )
    assert "Edson Fachin (Presidente do STF)" not in out_stf
    assert "Flávio Dino (STF)" not in out_stf
    assert "Edson Fachin" in det_stf["ignorados_ja_explicitos"]
    assert "Flávio Dino" in det_stf["ignorados_ja_explicitos"]

    # Mesmo se o próprio LLM já tiver emitido a redundância na prosa, o saneamento determinístico limpa:
    sujo_llm = "O presidente do STF, Edson Fachin (Presidente do STF), e o ministro Flávio Dino (STF) votaram."
    limpo_llm = remover_tag_entidade_redundante_na_frase(f"## Pauta\n\n{sujo_llm}")
    assert "(Presidente do STF)" not in limpo_llm
    assert "(STF)" not in limpo_llm

    # 2) Rótulos genéricos de modalidade ('Dardos profissional') e siglas obscuras ('ATMA' em 1 manchete ou tênis)
    assert _eh_vinculo_generico_bloqueado("Dardos profissional") is True
    assert _eh_vinculo_generico_bloqueado("Professional Darts") is True
    assert tem_evidencia_vinculo_nas_manchetes("ATMA", ["Novak Djokovic comenta projeto ATMA em evento"]) is False
    assert tem_evidencia_vinculo_nas_manchetes("ATP", ["Novak Djokovic sobe no ranking da ATP"]) is True

    md_djoko = (
        "## Tênis: Temporada de Grand Slams\n\n"
        "Novak Djokovic confirmou presença em Roland Garros e no Masters 1000.\n"
    )
    ok_djoko, _mot_dj, _ = validar_coerencia_contextual_vinculo(md_djoko, "Novak Djokovic", "ATMA")
    assert ok_djoko is False

    # 3) Conflito contextual: Leonardo Jardim ligado à gestão/título do Flamengo não aceita '(Seleção da Argélia)'
    md_jardim = (
        "## Retrospectiva do Flamengo em 2026\n\n"
        "Na gestão do futebol rubro-negro, a demissão de Filipe Luís, substituído por Leonardo Jardim, "
        "que estreou com o título carioca, marcou o primeiro semestre do Flamengo.\n"
    )
    ok_jardim, _mot_lj, _ = validar_coerencia_contextual_vinculo(
        md_jardim,
        "Leonardo Jardim",
        "Seleção da Argélia",
    )
    assert ok_jardim is False


def test_v72_1_giro_sem_h3_generico_poda_ocos_promocao_h3_e_apelidos_placar():
    # 1) Renderizador v7: 7 itens sem categorias temáticas distintas -> lista plana direta (zero ### Destaques Esportivos)
    #    e bullet oco podado na origem.
    ed = EdicaoEstruturadaV7(
        data_cabecalho="28 de dezembro de 2026",
        materias=[
            MateriaV7(
                titulo="Flamengo projeta orçamento de 2027",
                paragrafos=["O clube apresentou meta de receita bruta de R$ 1,3 bilhão na temporada."],
            )
        ],
        giro_rapido=[
            ItemGiroV7(categoria="Destaques Esportivos", rotulo=f"Nota {i}", texto=f"Clube fechou acordo de R$ {i} milhões.")
            for i in range(1, 8)
        ]
        + [
            ItemGiroV7(
                categoria="Destaques Esportivos",
                rotulo="Tendências",
                texto="Confira os principais destaques que devem definir a temporada.",
            )
        ],
    )
    md_v7 = renderizar_edicao_v7(ed, programa="Gol Contra")
    assert "### Destaques Esportivos" not in md_v7
    assert "### Outros Destaques Esportivos" not in md_v7
    assert "Tendências" not in md_v7
    assert "- **Nota 7:**" in md_v7

    # 2) Consolidação legada: achata ### Destaques Esportivos + ### Outros Destaques Esportivos e remove Quick Picks vazio após poda
    md_giro_redundante = (
        "# Gol Contra #234\n\n"
        "## Giro Rápido\n\n"
        "### Destaques Esportivos\n\n"
        "- **Vasco:** Renovação de contrato por 2 temporadas.\n"
        "- **Cruzeiro:** Anunciou amistoso em janeiro.\n\n"
        "### Outros Destaques Esportivos\n\n"
        "- **Bahia:** Confirmou pré-temporada em Manchester.\n"
    )
    md_achatado, n_rem = remover_subtitulos_genericos_redundantes_giro(
        md_giro_redundante,
        programa="Gol Contra",
        idioma="pt",
    )
    assert n_rem == 2
    assert "### " not in md_achatado
    assert "- **Bahia:**" in md_achatado

    md_quick_oco = (
        "# The Out of Order Dispatch #107\n\n"
        "## Main Story\n\n"
        "Concrete facts with CA$50 million budget.\n\n"
        "## Quick Picks\n\n"
        "- **Health Science:** Researchers compiled a year-end overview exploring how everyday habits affect long-term wellness and recovery.\n"
    )
    md_sem_quick = filtrar_bullets_ocos_sem_fato(md_quick_oco)
    assert "Health Science" not in md_sem_quick
    assert "## Quick Picks" not in md_sem_quick

    # 3) Promoção de ### independentes: `A Year in Numbers`, `Runner-up:...` e parêntese compartilhado `(Retrospectiva 2026: ...)`
    md_h3_presos = (
        "# The Out of Order Dispatch #107\n\n"
        "## The Mark Carney Government and the Middle Powers Push\n\n"
        "**Winner: Trade Diversification** shaped Ottawa's diplomatic agenda with new tariff shields.\n\n"
        "### Runner-up: Arctic Sovereignty\n\n"
        "Defense spending in the North rose by CA$8 billion with new icebreaker contracts.\n\n"
        "### A Year in Numbers\n\n"
        "- **5:** Bank of Canada interest rate cuts during the year.\n"
        "- **CA$17B:** Total corporate tax settlements collected under Mark Carney.\n\n"
        "## Geopolítica e Comércio Global (Retrospectiva 2026: Destaques do Primeiro Trimestre)\n\n"
        "Estados Unidos e União Europeia firmaram trégua tarifária sobre aço e semicondutores em março.\n\n"
        "### Judiciário e Economia Brasileira (Retrospectiva 2026: Destaques do Primeiro Trimestre)\n\n"
        "O Supremo Tribunal Federal homologou acordo federativo da dívida dos estados enquanto o Banco Central "
        "manteve a taxa Selic estacionada em 14,25% ao ano durante a reunião de março em Brasília.\n"
    )
    md_prom = promover_subsecoes_desconexas(md_h3_presos)
    assert "## Runner-up: Arctic Sovereignty" in md_prom
    assert "## A Year in Numbers" in md_prom
    assert "## Judiciário e Economia Brasileira (Retrospectiva 2026: Destaques do Primeiro Trimestre)" in md_prom

    # 4) QA `conflito_placar_clube`: apelido 'Citizens' -> 'Manchester City' não gera falso positivo; troca real continua pega.
    md_placar_citizens = (
        "# Gol Contra #234\n\n"
        "## Resultados Recentes (ESPN)\n\n"
        "- Nottingham Forest 1 x 2 Manchester City\n\n"
        "## Premier League tem rodada decisiva\n\n"
        "Fora de casa, os Citizens venceram o Nottingham Forest por 2 a 1 nos acréscimos.\n"
    )
    assert detectar_conflito_placar_clube(md_placar_citizens) == []

    md_placar_errado = (
        "# Gol Contra #234\n\n"
        "## Resultados Recentes (ESPN)\n\n"
        "- Nottingham Forest 1 x 2 Manchester City\n\n"
        "## Premier League tem rodada decisiva\n\n"
        "Fora de casa, o Arsenal venceu o Nottingham Forest por 2 a 1 nos acréscimos.\n"
    )
    assert len(detectar_conflito_placar_clube(md_placar_errado)) == 1
