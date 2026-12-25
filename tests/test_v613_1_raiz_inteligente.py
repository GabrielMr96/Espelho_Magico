# -*- coding: utf-8 -*-
"""Testes offline do hotfix estrutural v6.13.1 (zero chamadas de LLM ou rede)."""

from pathlib import Path
import ssl
from unittest.mock import MagicMock, patch

from espelho_magico.consolidacao import (
    condensar_listas_longas_materia,
    converter_listas_numeradas_opinativas_em_bullets,
    descolar_e_reorganizar_giro,
    limpar_pontuacao_quebrada_pos_parentese,
    promover_subsecoes_desconexas,
    realocar_paragrafos_orfaos_clube,
    sanear_mecanismo_prosa,
)
from espelho_magico.gmail_client import marcar_como_lido
from espelho_magico.grounding import aplicar_vinculos_entidades
from espelho_magico.prompt_renderer import validar_todas_combinacoes_prompts
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import (
    auditar_markdown_qa,
    detectar_autoconfronto_suspeito,
    detectar_contradicao_transferencia_interna,
    detectar_lideranca_publica_desatualizada,
    detectar_requentamento_edicao_recente,
    verificar_consistencia_liderancas_rodada_ptbr,
)


def test_versao_v613_1():
    assert VERSAO_ORQUESTRADOR.startswith(("v6.", "v7."))


# --- Bloco 1: condensar_listas_longas_materia ---

def test_condensar_lista_separada_por_linhas_em_branco_e_dedup_prosa():
    itens = [
        "- Rodri (Barcelona): 60 milhões de euros.",
        "- Luka Vuskovic (Brighton): 54 milhões de euros.",
        "- Jan Paul van Hecke (Brighton): 60 milhões de euros.",
        "- Marco Palestra (Atalanta): 57 milhões de euros.",
        "- Nico González (Newcastle): 56 milhões de euros.",
        "- Liam Delap (Nottingham Forest): 52,5 milhões de euros.",
        "- Geovany Quenda (Sporting): 50,8 milhões de euros.",
        "- James Trafford (Leeds): 46,7 milhões de euros.",
        "- Youri Tielemans (Aston Villa): 41 milhões de euros.",
        "- Valentín Barco (Strasbourg): 40 milhões de euros.",
        "- Christos Tzolis (Club Brugge): 40 milhões de euros.",
        "- Lucca Brughmans (Genk): 33 milhões de euros.",
        "- Curtis Jones (Inter): 30 milhões de euros.",
        "- Trevoh Chalobah (Como): 30 milhões de euros.",
        "- Emmanuel Emegha (Strasbourg): 25 milhões de euros.",
    ]
    blocos = ["\n".join(itens[i:i + 5]) for i in range(0, len(itens), 5)]
    md = (
        "# Gol Contra #229\n\n"
        "## Mercado inglês\n\n"
        "Entre os destaques, Rodri foi para o Barcelona por 60 milhões de euros e "
        "Luka Vuskovic acertou com o Brighton por 54 milhões de euros.\n\n"
        "Outras transferências relevantes incluem:\n\n"
        + "\n\n".join(blocos)
        + "\n"
    )
    novo, info = condensar_listas_longas_materia(md, idioma="pt")
    assert info["listas_condensadas"] >= 1
    linhas_item = [ln for ln in novo.splitlines() if ln.startswith("- ") and "Demais itens" not in ln]
    assert len(linhas_item) == 8
    assert not any("Rodri" in ln for ln in linhas_item)
    assert not any("Luka Vuskovic" in ln for ln in linhas_item)
    assert "outras movimentações menores do período" in novo


def test_condensar_preserva_placares_e_resultados_recentes():
    placares = "\n\n".join(
        "\n".join(f"- Time{i + j} 1 x 0 Rival{i + j}" for j in range(5))
        for i in range(0, 15, 5)
    )
    md = f"# Gol Contra #229\n\n## RESULTADOS RECENTES (21/12/2026)\n\n{placares}\n"
    novo, info = condensar_listas_longas_materia(md, idioma="pt")
    assert info["listas_condensadas"] == 0
    assert novo.count(" x ") == 15


# --- Bloco 2: promover_subsecoes_desconexas + realocar_paragrafos_orfaos_clube ---

def test_promover_nao_aninha_clubes_conflitantes_nem_guarda_chuva():
    md = (
        "# Gol Contra #229\n\n"
        "## Richarlison acerta transferência para o Trabzonspor\n\n"
        "O Tottenham aceitou proposta de 12 milhões de euros por Richarlison.\n\n"
        "### Mercado da Premier League prepara janela de janeiro\n\n"
        "A janela de inverno abre em 1º de janeiro de 2027.\n\n"
        "### Manchester City busca reforços para lateral e ataque\n\n"
        "O Manchester City procura um lateral-direito.\n\n"
        "## Movimentações do Arsenal\n\n"
        "O Arsenal monitora Antonio Nusa, do RB Leipzig.\n\n"
        "### Estratégia do Liverpool\n\n"
        "O Liverpool observa Lamine Camara para o meio-campo.\n\n"
        "### Planejamento do Chelsea\n\n"
        "O Chelsea mira Alex Scott para janeiro.\n"
    )
    novo = promover_subsecoes_desconexas(md)
    assert "## Mercado da Premier League prepara janela de janeiro" in novo
    assert "## Manchester City busca reforços para lateral e ataque" in novo
    assert "## Estratégia do Liverpool" in novo
    assert "## Planejamento do Chelsea" in novo


def test_realocar_paragrafos_orfaos_clube():
    md = (
        "# Gol Contra #229\n\n"
        "## Movimentações do Arsenal\n\n"
        "O Arsenal monitora Antonio Nusa para a ponta esquerda.\n\n"
        "## Estratégia do Liverpool\n\n"
        "O Liverpool busca equilíbrio defensivo com Lamine Camara.\n\n"
        "O Arsenal projeta mudanças significativas no elenco e avalia saídas de Gabriel Martinelli e Gabriel Jesus.\n\n"
        "## Planejamento do Chelsea\n\n"
        "Os Blues miram Alex Scott.\n"
    )
    novo = realocar_paragrafos_orfaos_clube(md)
    partes = novo.split("## Estratégia do Liverpool")
    assert "O Arsenal projeta mudanças significativas" in partes[0]
    assert "O Arsenal projeta mudanças significativas" not in partes[1]


def test_nao_funde_manchester_city_em_richarlison_nem_poda_vasco_giro():
    from espelho_magico.consolidacao import consolidar_secoes_mesmo_assunto_detalhado

    md_merge = (
        "# Gol Contra #229\n\n"
        "## Richarlison acerta transferência para o Trabzonspor após impasse no Tottenham\n\n"
        "O Tottenham finalizou o acordo por Richarlison. O atacante foi oferecido ao Manchester United.\n\n"
        "### Tottenham monitora atacantes europeus e fecha balanço da janela\n\n"
        "O Tottenham contratou Savinho (87,7 milhões de euros).\n\n"
        "## Manchester City busca reforços para lateral e ataque na janela de janeiro\n\n"
        "O Manchester City vendeu Savinho (Tottenham, 87,7 milhões de euros) e busca reforços.\n"
    )
    _, info_m = consolidar_secoes_mesmo_assunto_detalhado(md_merge)
    assert not any("Manchester City" in x for x in info_m["secoes_concatenadas"])

    md_giro = (
        "# Gol Contra #229\n\n"
        "## Richarlison acerta transferência para o Trabzonspor após impasse no Tottenham\n\n"
        "O Tottenham aceitou proposta pelo atacante brasileiro Richarlison após tentativa do Vasco.\n\n"
        "## Manchester City busca reforços para lateral e ataque na janela de janeiro\n\n"
        "O zagueiro Vitor Reis, com pouco espaço após retornar de empréstimo do Girona, pode ser cedido novamente.\n\n"
        "## Giro Rápido\n\n"
        "- **Vitor Reis:** O defensor brasileiro (Manchester City) deve ser emprestado novamente; o Girona é destino provável.\n"
        "- **Vasco:** O clube carioca mudou o foco no mercado e agora mira a contratação de Matheus Gonçalves, atacante de 21 anos que pertence ao Al-Ahli, após o esfriamento das conversas com Kaio César.\n"
        "- **Seleção Brasileira:** Carlo Ancelotti foca no ciclo até 2030.\n"
    )
    out_g = descolar_e_reorganizar_giro(md_giro, programa="Gol Contra", idioma="pt", consolidar=True)
    giro = out_g.split("## Giro Rápido", 1)[1]
    assert "Matheus Gonçalves" in giro
    assert "Vitor Reis" not in giro


# --- Bloco 3: descolar_e_reorganizar_giro + dedup ---

def test_descolar_e_reorganizar_giro_sem_sufixos_artificiais_e_sem_bloco_unitario():
    md = (
        "# Gol Contra #229\n\n"
        "## Giro Rápido\n\n"
        "### Destaques do Giro (5)\n\n"
        "- **Vitor Reis:** Defensor do Manchester City pode ser emprestado.\n\n"
        "### Destaques do Giro (6)\n\n"
        "- **Seleção Brasileira:** Carlo Ancelotti foca no ciclo até 2030.\n"
        "- **Vasco:** Clube carioca mira Matheus Gonçalves.\n"
        "- **Fórmula 1:** Kimi Antonelli visitou o Vaticano.\n"
        "- **Aston Martin:** Equipe contratou David George.\n"
        "- **EUA:** Roberto Martínez assume a seleção.\n"
    )
    novo = descolar_e_reorganizar_giro(md, programa="Gol Contra", idioma="pt", consolidar=True)
    assert "(5)" not in novo
    assert "(6)" not in novo
    assert "Destaques do Giro (" not in novo


def test_dedup_giro_contra_manchete_sinonimos():
    md = (
        "# Fechamento de Caixa #199\n\n"
        "## SpaceX avança em planos de abertura de capital\n\n"
        "A empresa prepara operação histórica de mercado avaliada em bilhões de dólares.\n\n"
        "## illycaffè registra crescimento forte na América Latina\n\n"
        "A torrefadora italiana expandiu distribuição no varejo brasileiro em 2026.\n\n"
        "## Giro Rápido\n\n"
        "- **SpaceX:** Companhia estuda IPO bilionário no próximo ano.\n"
        "- **illycaffè:** Grupo italiano ampliou vendas de café no Brasil em 2026.\n"
        "- **Petrobras:** Estatal divulgou novo plano trimestral de investimentos.\n"
    )
    novo = descolar_e_reorganizar_giro(md, programa="Fechamento de Caixa", idioma="pt", consolidar=True)
    giro = novo.split("## Giro Rápido", 1)[1]
    assert "Petrobras" in giro
    assert "SpaceX" not in giro


# --- Bloco 4: Grounding honesto, autoconfronto, pontuação, detectores QA & isolamento EN ---

def test_grounding_preservados_vs_corrigidos_e_autoconfronto():
    entidades = [
        {"nome": "Jhon Arias", "vinculo": "Palmeiras", "confianca": "alta"},
        {"nome": "Lucho Acosta", "vinculo": "Fluminense", "confianca": "alta"},
    ]
    md = (
        "# Gol Contra #229\n\n"
        "## Retrospectiva de gols\n\n"
        "Destaque para Jhon Arias (Fluminense) contra o Bahia.\n"
        "Também brilhou Lucho Acosta (Botafogo) contra o Botafogo.\n"
    )
    with patch("espelho_magico.config.GROUNDING_PRESERVAR_VINCULO_TEXTO", True):
        novo, info = aplicar_vinculos_entidades(md, entidades)

    assert "Jhon Arias (Fluminense)" in novo
    assert len(info["preservados_conflito_web"]) == 1
    assert "Lucho Acosta (Fluminense) contra o Botafogo" in novo
    alertas_pres = [a for a in info["alertas_causalidade"] if a.get("acao") == "preservado_conflito_web"]
    assert alertas_pres

    qa = auditar_markdown_qa(
        md,
        nome="Gol Contra #229.md",
        idioma="pt",
        alertas_grounding=info["alertas_causalidade"],
        programa="Gol Contra",
    )
    codigos = [a["codigo"] for a in qa["alertas"]]
    assert "vinculo_conflito_web_revisar" in codigos
    assert "autoconfronto_suspeito" in codigos


def test_autoconfronto_ignora_gol_contra_e_limpa_ponto_pos_parentese():
    assert detectar_autoconfronto_suspeito("João (Flamengo) fez gol contra o Flamengo.") == []
    assert detectar_autoconfronto_suspeito("Lucho Acosta (Botafogo) contra o Botafogo.") != []

    txt = limpar_pontuacao_quebrada_pos_parentese(
        "O Santos renovou o contrato de Neymar Jr (Santos). até o fim de 2027."
    )
    assert "Neymar Jr (Santos) até" in txt


def test_contradicao_transferencia_e_lideranca_publica_isolada_en():
    md_transf = (
        "## Mercado\n\n"
        "O Arsenal contratou Gabriel Martinelli do Arsenal por 70 milhões.\n"
    )
    assert detectar_contradicao_transferencia_interna(md_transf)

    assert detectar_lideranca_publica_desatualizada(
        "Kimi Antonelli se encontrou com o Papa Francisco no Vaticano."
    )
    assert not detectar_lideranca_publica_desatualizada(
        "Em 2023, o falecido Papa Francisco participou do encontro."
    )

    docs = [
        {"programa": "Boletim Fora de Ordem #357", "texto": "Visita ao Papa Leão XIV.", "idioma": "pt"},
        {"programa": "Gol Contra #229", "texto": "Encontro com o Papa Francisco.", "idioma": "pt"},
        {"programa": "The Out of Order Dispatch #102", "texto": "Meeting with Pope Francis.", "idioma": "en"},
    ]
    conflitos = verificar_consistencia_liderancas_rodada_ptbr(docs)
    assert len(conflitos) == 1
    assert "Dispatch" not in conflitos[0]

    docs_en = [
        {"programa": "Boletim Fora de Ordem #357", "texto": "Visita ao Papa Leão XIV.", "idioma": "pt"},
        {"programa": "The Out of Order Dispatch #102", "texto": "Meeting with Papa Francisco.", "idioma": "en"},
    ]
    assert verificar_consistencia_liderancas_rodada_ptbr(docs_en) == []


# --- Bloco 5: Agenda fora de requentamento, listas 1./2./3., sanear_mecanismo_prosa, retry SSL ---

def test_agenda_excluida_de_requentamento():
    md = (
        "# Fechamento de Caixa #199\n\n"
        "## Agenda\n\n"
        "Divulgação de dados econômicos e balanços trimestrais previstos para hoje no Brasil e EUA.\n"
    )
    itens_fake = [{
        "programa": "Fechamento de Caixa",
        "edicao": 198,
        "data_iso": "2026-12-21",
        "titulo": "Agenda",
        "resumo": "Divulgação de dados econômicos e balanços trimestrais previstos para hoje.",
    }]
    with patch("espelho_magico.memoria_editorial.obter_itens_recentes_programa", return_value=itens_fake):
        assert detectar_requentamento_edicao_recente(md, programa="Fechamento de Caixa") == []


def test_converter_listas_numeradas_e_sanear_mecanismo_prosa():
    md = (
        "## Perspectivas\n\n"
        "1.  **Superaquecimento:** Inflação volta a subir.\n"
        "2.  **Goldilocks:** Crescimento moderado.\n"
        "3.  **Colapso da IA:** Ajuste nas bolsas.\n"
    )
    novo = converter_listas_numeradas_opinativas_em_bullets(md)
    assert "- **Superaquecimento:**" in novo
    assert "- **Goldilocks:**" in novo

    txt = sanear_mecanismo_prosa('Os mecanismos de rastreamento foram atualizados, mas "mecanismo" citado fica.')
    assert "sistemas de rastreamento" in txt
    assert '"mecanismo"' in txt


def test_marcar_como_lido_retry_ssl_eof():
    svc_fail = MagicMock()
    svc_fail.users().messages().modify().execute.side_effect = ssl.SSLEOFError(
        "EOF occurred in violation of protocol (_ssl.c:2427)"
    )
    svc_ok = MagicMock()
    svc_ok.users().messages().modify().execute.return_value = {"id": "1a29da8e1a694e4c"}

    with patch("espelho_magico.gmail_client.time.sleep") as mock_sleep:
        ok = marcar_como_lido(
            svc_fail,
            "1a29da8e1a694e4c",
            max_tentativas=3,
            reconstrutor_service=lambda: svc_ok,
        )
    assert ok is True
    assert mock_sleep.call_count >= 1


# --- Bloco 6: Tamanhos de prompt ---

def test_tamanhos_prompts_dentro_do_teto():
    esp_md = Path("espelho_magico/prompts/espelho_magico.md").read_text(encoding="utf-8")
    assert len(esp_md) <= 12000

    res = validar_todas_combinacoes_prompts()
    assert res
    for prog, info_p in res.items():
        assert info_p["max"] <= 4500, f"{prog} max={info_p['max']}"
        assert info_p["max_expandido"] <= 4500, f"{prog} max_expandido={info_p['max_expandido']}"
        assert info_p["max_expandido_com_quiz"] <= 4500, f"{prog} max_expandido_com_quiz={info_p['max_expandido_com_quiz']}"
