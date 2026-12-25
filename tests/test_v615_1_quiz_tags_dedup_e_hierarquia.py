# -*- coding: utf-8 -*-
"""Testes offline de regressão do hotfix estrutural v6.15.1."""

from pathlib import Path
from types import SimpleNamespace

from espelho_magico.consolidacao import (
    condensar_listas_longas_materia,
    harmonizar_cargo_historico_intra_secao,
    limpar_atribuicao_portais_vetados,
    limpar_subtitulos_parte_orfa,
    promover_subsecoes_desconexas,
    remover_apostos_parenteticos_redundantes,
    remover_quizzes_visuais_ou_incompletos,
    remover_spoiler_antes_quiz,
    remover_tags_entidade_vazadas,
    suavizar_manchetes_sem_lastro,
)
from espelho_magico.grounding import (
    _eh_nome_unico_ambiguo,
    _eh_vinculo_generico_bloqueado,
    _vinculos_equivalentes,
    aplicar_vinculos_entidades,
)
from espelho_magico.memoria_editorial import (
    deduplicar_contra_ultimos_episodios,
    indexar_markdown_memoria,
)
from espelho_magico.pipeline import (
    _filtrar_blocos_requentados_baseline_integridade,
    aplicar_triagem_lote_rss_configs,
)
from espelho_magico.prompt_renderer import markdown_contem_quiz
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import (
    PROMPT_REESTRUTURACAO_LISTA,
    detectar_quizzes_visuais_ou_incompletos,
    detectar_secoes_metatexto,
)


def test_versao_v615_1():
    assert VERSAO_ORQUESTRADOR.startswith(("v6.15", "v7."))


def test_quiz_numerado_nao_condensado_e_quiz_sem_gabarito_removido():
    md_quiz_sem_gab = """# 23 de dezembro de 2026

## Quiz: O que aconteceu no futebol brasileiro em 2026

Teste seus conhecimentos.

1. **O Flamengo foi campeão com quantos pontos?**
   - 78 pontos
   - 82 pontos
   - 84 pontos
   - 86 pontos
2. **Quem era o técnico do São Paulo antes de Dorival Júnior?**
   - Hernán Crespo
   - Roger Machado
   - Luis Zubeldía
   - Tiago Carpini

**Resposta:** O gabarito oficial não foi fornecido nesta parte da edição.

## Outra pauta

O clube confirmou orçamento recorde para 2027.
"""
    condensado, stats = condensar_listas_longas_materia(md_quiz_sem_gab, idioma="pt")
    assert "Demais itens" not in condensado
    assert stats["listas_condensadas"] == 0

    assert detectar_quizzes_visuais_ou_incompletos(md_quiz_sem_gab)
    assert detectar_secoes_metatexto(md_quiz_sem_gab)
    assert markdown_contem_quiz(md_quiz_sem_gab) is False

    limpo = remover_quizzes_visuais_ou_incompletos(md_quiz_sem_gab)
    assert "## Quiz:" not in limpo
    assert "gabarito oficial não foi fornecido" not in limpo
    assert "## Outra pauta" in limpo


def test_remover_spoiler_antes_quiz_preserva_quiz_valido():
    md = """# 23 de dezembro de 2026

## Estatísticas e Curiosidades

- **Conversão de Moeda:** Em viagens internacionais, especialistas recomendam pagar compras na moeda local (como o Euro em Portugal) em vez de Reais na maquininha; a "conversão dinâmica" oferecida pelos bancos lojistas costuma embutir margens de lucro que tornam a transação mais cara para o consumidor.

**Curiosidade do Dia:** Qual a melhor opção ao pagar com cartão no exterior quando a maquininha oferece escolha de moeda?
- Pago em reais, para já saber quanto gastei
- Escolho pagar em euros
**Resposta:** Escolha pagar em euros. Ao escolher reais, a conversão é feita pelo banco da loja com taxas próprias, o que geralmente encarece a compra.
"""
    limpo = remover_spoiler_antes_quiz(md)
    assert "Conversão de Moeda" not in limpo
    assert "**Curiosidade do Dia:**" in limpo
    assert "**Resposta:** Escolha pagar em euros." in limpo
    assert markdown_contem_quiz(limpo) is True


def test_dedup_memoria_descola_bullets_e_poda_neymar_e_martinez(tmp_path: Path):
    db = tmp_path / "mem.db"
    md_229 = """# Gol Contra #229 — terça-feira, 22 de dezembro de 2026

## Santos renova contrato de Neymar até o fim de 2027

O Santos oficializou a renovação contratual de Neymar até o fim de 2027. O atacante soma 291 partidas e 162 gols pelo clube.

## Giro Rápido

- **Zico:** O ídolo reclamou por não poder realizar o Jogo das Estrelas no Maracanã devido a shows agendados.
- **Seleção dos EUA:** Roberto Martínez foi anunciado como novo treinador da equipe nacional, substituindo Mauricio Pochettino após recusar uma proposta verbal da seleção do Catar.
"""
    indexar_markdown_memoria(md_229, nome_arquivo="Gol Contra #229.md", caminho_db=db)

    md_230 = """# Gol Contra #230 — quarta-feira, 23 de dezembro de 2026

## Santos renova com Neymar até 2027 e busca manter base estelar

O Santos oficializou a renovação contratual de Neymar até o fim de 2027. O atacante, que soma 291 partidas e 162 gols pelo clube, permanece como a peça central do projeto esportivo da Vila Belmiro. A diretoria concentra esforços para selar Arthur, Philippe Coutinho e Gabigol.

## Supercopa do Brasil ocorrerá em Brasília

A CBF confirmou a final da Supercopa do Brasil de 2027 no Estádio Mané Garrincha.

## Giro Rápido

- **Zico:** O ídolo manifestou insatisfação por não poder realizar o Jogo das Estrelas no Maracanã devido a shows agendados. - **Roberto Martínez:** O ex-treinador de Portugal assumiu o comando da seleção dos Estados Unidos. - **Wagner Leonardo:** O zagueiro rescindiu com o Grêmio e acertou transferência para o Bahia.
"""
    limpo, info = deduplicar_contra_ultimos_episodios(
        md_230,
        programa="Gol Contra",
        edicao_atual=230,
        limite_episodios=3,
        caminho_db=db,
        dias_recentes=3,
    )
    assert "Santos renova com Neymar" not in limpo
    assert "**Zico:**" not in limpo
    assert "**Roberto Martínez:**" not in limpo
    assert "Wagner Leonardo" in limpo
    assert "Supercopa do Brasil" in limpo
    assert len(info["removidos"]) >= 3

    # Baseline de integridade remove blocos de d-1 para não ressuscitar números antigos.
    entradas = [
        "O Santos oficializou a renovação contratual de Neymar até o fim de 2027. O atacante soma 291 partidas e 162 gols pelo clube.",
        "A CBF confirmou a final da Supercopa do Brasil de 2027 no Estádio Mané Garrincha, em 24 de janeiro.",
    ]
    filtradas = _filtrar_blocos_requentados_baseline_integridade(
        entradas, programa="Gol Contra", edicao_atual=230, caminho_db=db
    )
    assert len(filtradas) == 1
    assert "Supercopa" in filtradas[0]


def test_promocao_h3_desconexas_pt_e_en_preserva_analitica_curta():
    md_pt = """# Boletim Fora de Ordem #358 — quarta-feira, 23 de dezembro de 2026

## PF investiga Flávio Bolsonaro e Willer Tomaz por lavagem de dinheiro em bets

A Polícia Federal cumpriu 21 mandados do STF envolvendo Flávio Bolsonaro, Willer Tomaz e a plataforma Blaze.

### Desdobramentos envolvendo o presidente da Câmara, Hugo Motta

Mensagens obtidas pela Polícia Federal no celular de Daniel Vorcaro indicam repasses de R$ 43,7 milhões com o Banco Master envolvendo Hugo Motta.

### Entenda o caso

Resumo curto de apoio direto à operação sobre a Blaze e Flávio Bolsonaro.
"""
    out_pt = promover_subsecoes_desconexas(md_pt)
    assert "## Desdobramentos envolvendo o presidente da Câmara, Hugo Motta" in out_pt
    assert "### Entenda o caso" in out_pt

    md_en = """# The Out of Order Dispatch #103 — Wednesday, December 23, 2026

## Nike Retains LeBron James After Potential Conflict

Nike kept LeBron James after Kevin Durant lost his deal over a competing youth basketball league.

### Analysis of the Canadian Stock Market Performance

The TSX is poised to end the year up more than 10%, driven by utilities, energy, and financials.
"""
    out_en = promover_subsecoes_desconexas(md_en)
    assert "## Analysis of the Canadian Stock Market Performance" in out_en


def test_tags_entidade_apostos_e_cargo_historico_intra_secao():
    md_en = "Nike kept LeBron James (NBA Player) and Kevin Durant (NBA Player), while Sam Altman (OpenAI) spoke."
    limpo_en = remover_tags_entidade_vazadas(md_en)
    assert "(NBA Player)" not in limpo_en
    assert "Sam Altman (OpenAI)" in limpo_en

    md_pt = (
        "O grupo liderado por Nancy Walton (Proprietária da franquia da NBA em Las Vegas) "
        "e Bill Laurie assumiu o time. Abel Ferreira (Palmeiras) comentou."
    )
    limpo_pt = remover_apostos_parenteticos_redundantes(md_pt)
    assert "Proprietária da franquia" not in limpo_pt
    assert "Nancy Walton e Bill Laurie" in limpo_pt
    assert "Abel Ferreira (Palmeiras)" in limpo_pt

    md_trabuco = """## Luiz Carlos Trabuco define equipe na Fazenda

> *Contexto anterior (Fechamento de Caixa #182, 27/11/2026): Luiz Carlos Trabuco aceitou o convite após presidir o conselho de administração do Bradesco.*

A confirmação de Trabuco (presidente do conselho do Bradesco) trouxe alívio ao mercado.
"""
    out_tr = harmonizar_cargo_historico_intra_secao(md_trabuco)
    assert "Trabuco (ex-presidente do conselho do Bradesco)" in out_tr


def test_grounding_equivalencia_org_cargo_e_homonimo_curto():
    assert _vinculos_equivalentes("OpenAI", "CEO of OpenAI") is True
    assert (
        _vinculos_equivalentes(
            "presidente do conselho do Bradesco",
            "Ex-presidente do conselho de administração do Bradesco",
        )
        is False
    )
    assert _eh_nome_unico_ambiguo("Robert") is True
    assert _eh_nome_unico_ambiguo("Flávio Bolsonaro") is False
    assert _eh_vinculo_generico_bloqueado("NBA Player") is True
    assert _eh_vinculo_generico_bloqueado("Proprietária da franquia da NBA em Las Vegas") is True
    assert _eh_vinculo_generico_bloqueado("Chapecoense") is False

    md = "## Lesões\n\nMatheus Reis (Fluminense) e Robert (Chapecoense) perderam 51 jogos."
    mapa = {"Robert": {"nome": "Robert", "vinculo": "Athletic Club", "confianca": "alta"}}
    out, det = aplicar_vinculos_entidades(md, mapa)
    assert "Robert (Chapecoense)" in out
    assert not det["preservados_conflito_web"]
    assert not det["alertas_causalidade"]


def test_uol_meio_paragrafo_manchete_sem_lastro_e_parte_1_orfa():
    txt_uol = "A CBF avalia acionar a FIFA. De acordo com informações do UOL, o imbróglio envolve parcela aberta."
    limpo_uol = limpar_atribuicao_portais_vetados(txt_uol)
    assert "UOL" not in limpo_uol
    assert "FIFA. O imbróglio envolve" in limpo_uol

    md_calote = (
        "## CBF estuda acionar FIFA por calote da Índia em amistoso\n\n"
        "A disputa envolve o não pagamento da segunda parcela referente ao amistoso de outubro."
    )
    out_calote = suavizar_manchetes_sem_lastro(md_calote)
    assert "por não pagamento da Índia" in out_calote

    md_agenda = """## Agenda Esportiva

### Basquete NBB - Parte 1

- **Basquete NBB (19h30):** União Corinthians x Mogi.
- **Basquete NBB (20h00):** Corinthians x Minas.

### Basquete NBB e NBA

- **Basquete NBB (21h00):** Brasília x Franca.
- **Basquete NBA (21h30):** 76ers x Rockets.
"""
    out_ag = limpar_subtitulos_parte_orfa(md_agenda)
    assert "Parte 1" not in out_ag
    assert "### Basquete\n" in out_ag
    assert out_ag.count("- **Basquete") == 4
    assert "Parte 1" in PROMPT_REESTRUTURACAO_LISTA["pt"]
    assert "Part 1" in PROMPT_REESTRUTURACAO_LISTA["en"]


def test_triagem_lote_retorna_metricas_visiveis_e_isola_dispatch():
    html_rss = (
        "<html><body><article><h2>Novo jogo anunciado</h2>"
        "<p>Estúdio revela data de lançamento.</p></article></body></html>"
    )
    cfg_en = SimpleNamespace(
        chave="dispatch",
        titulo_base="The Out of Order Dispatch",
        emails=[{"origem": "rss", "conteudo_html": html_rss}],
    )

    def fake_llm(_payload, _sys):
        return (
            '{"itens":[{"id":"a_0","escopo_ok":true,"motivo_escopo":"",'
            '"evergreen":false,"evento_key":"novo-jogo-2027",'
            '"dono_sugerido":"Controle Quebrado","destaque_score":8,"complemento_util":false}]}'
        )

    res = aplicar_triagem_lote_rss_configs(
        [cfg_en],
        cliente_llm=fake_llm,
        modo_offline=False,
        cfg_triagem={"usar_cache": False, "ativo": True},
    )
    assert res["programas"] == 1
    assert res["avaliados"] == 1
    assert res["evento_keys"] == 1
    assert res["fallbacks"] == 0
    # Dispatch (EN) nunca recebe `data-dono-sugerido` de programa PT-BR.
    assert "data-dono-sugerido" not in cfg_en.emails[0]["conteudo_html"]
