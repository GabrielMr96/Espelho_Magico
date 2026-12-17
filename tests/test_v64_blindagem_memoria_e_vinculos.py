"""Testes offline da blindagem v6.4 (memória temporal/mercados, colapso H3, poda de âncora e mandato vigente)."""

from __future__ import annotations

from espelho_magico.consolidacao import (
    corrigir_cargos_mandato_vigente,
    encontrar_cargos_eleito_fora_transicao,
    promover_subsecoes_desconexas,
    sanitizar_markdown_final,
)
from espelho_magico.grounding import (
    encontrar_vinculos_fantasmas_ancora,
    podar_vinculos_fantasmas_ancora,
)
from espelho_magico.memoria_editorial import (
    _secao_bloqueada_para_callback,
    buscar_candidatos_callback_secao,
    indexar_markdown_memoria,
    injetar_callbacks_memoria_detalhado,
)
from espelho_magico.validacao import auditar_markdown_qa


def test_v64_memoria_bloqueia_callback_antigo_e_secoes_mercado(tmp_path):
    """Callbacks >180 dias e seções de mercados/cotações nunca devem ser injetados."""
    db_path = tmp_path / "memoria_test.db"

    md_antigo = (
        "# The Out of Order Dispatch #13\n\n"
        "## Oil Prices Drop on Weak Global Demand\n"
        "Brent crude and WTI slumped in London trading after OPEC signals.\n\n"
        "## Carney Major Projects Review in Canada\n"
        "Mark Carney urged streamlined permits for major infrastructure projects and pipelines.\n"
    )
    indexar_markdown_memoria(
        md_antigo,
        nome_arquivo="The Out of Order Dispatch #13.md",
        programa="The Out of Order Dispatch",
        edicao=13,
        data_iso="2024-09-03",
        caminho_db=db_path,
    )

    md_recente = (
        "# The Out of Order Dispatch #95\n\n"
        "## Carney Major Projects Bill Advances in Parliament\n"
        "Mark Carney pushed the Major Projects Bill through committee with security backing.\n"
    )
    indexar_markdown_memoria(
        md_recente,
        nome_arquivo="The Out of Order Dispatch #95.md",
        programa="The Out of Order Dispatch",
        edicao=95,
        data_iso="2026-12-04",
        caminho_db=db_path,
    )

    assert _secao_bloqueada_para_callback("Tech Rebound and Oil Prices Lift Markets") is True
    assert _secao_bloqueada_para_callback(
        "Resumo dos Mercados",
        "- **Ibovespa:** 126.400 pts (-0,8%)\n- **Dólar:** R$ 5,82 (+0,4%)\n",
    ) is True

    cands_mercado = buscar_candidatos_callback_secao(
        "Tech Rebound and Oil Prices Lift Markets",
        "Brent crude rose 2% while Nasdaq rebounded on semiconductor earnings.",
        programa_atual="The Out of Order Dispatch",
        edicao_atual=98,
        data_atual_iso="2026-12-17",
        caminho_db=db_path,
        idioma="en",
    )
    assert cands_mercado == []

    cands_carney = buscar_candidatos_callback_secao(
        "Carney’s Major Projects Bill Signed into Law",
        "Mark Carney signed the Major Projects Bill with national security provisions.",
        programa_atual="The Out of Order Dispatch",
        edicao_atual=98,
        data_atual_iso="2026-12-17",
        caminho_db=db_path,
        idioma="en",
    )
    assert len(cands_carney) == 1
    assert cands_carney[0][0]["edicao"] == 95
    assert cands_carney[0][0]["data_iso"] == "2026-12-04"

    md_atual = (
        "# The Out of Order Dispatch #98\n\n"
        "## Tech Rebound and Oil Prices Lift Markets\n"
        "Brent crude rose 2% while Nasdaq rebounded on semiconductor earnings.\n\n"
        "## Carney’s Major Projects Bill Signed into Law\n"
        "Mark Carney signed the Major Projects Bill with national security provisions.\n"
    )
    md_injetado, info = injetar_callbacks_memoria_detalhado(
        md_atual,
        programa="The Out of Order Dispatch",
        edicao=98,
        data_iso="2026-12-17",
        caminho_db=db_path,
        idioma="en",
        usar_juiz_semantico=False,
    )
    assert len(info["injetados"]) == 1
    partes = md_injetado.split("## Carney’s Major Projects Bill Signed into Law")
    assert "Central do Caos Memory" not in partes[0]
    assert "The Out of Order Dispatch #95" in partes[1]
    assert "#13" not in md_injetado


def test_v64_colapsa_subsecao_h3_unica_orfa_preservando_memoria():
    """Subtítulo ### único sem prosa própria sob ## deve ser colapsado no ## pai."""
    md_titulo_diferente = (
        "# The Out of Order Dispatch #98\n\n"
        "## Major Projects Bill and National Security\n\n"
        "### Carney’s Major Projects Bill Signed into Law\n"
        "Prime Minister Mark Carney signed the Major Projects Bill into law in Ottawa.\n"
    )
    res_dif = promover_subsecoes_desconexas(md_titulo_diferente)
    assert "## Carney’s Major Projects Bill Signed into Law" in res_dif
    assert "### Carney’s Major Projects Bill Signed into Law" not in res_dif
    assert "## Major Projects Bill and National Security" not in res_dif

    md_com_memoria = (
        "# The Out of Order Dispatch #98\n\n"
        "## Carney’s Major Projects Bill Signed into Law\n"
        "> **Central do Caos Memory:** previously covered in The Out of Order Dispatch #95 (Dec 4, 2026) — Bill C-5 advanced.\n\n"
        "### Carney’s Major Projects Bill Signed into Law\n"
        "Prime Minister Mark Carney signed the Major Projects Bill into law in Ottawa.\n"
    )
    res_mem = promover_subsecoes_desconexas(md_com_memoria)
    assert res_mem.count("## Carney’s Major Projects Bill Signed into Law") == 1
    assert "### Carney’s Major Projects Bill Signed into Law" not in res_mem
    assert "> **Central do Caos Memory:** previously covered in The Out of Order Dispatch #95" in res_mem

    md_estrutural = (
        "# Gol Contra #224\n\n"
        "## RESULTADOS RECENTES\n\n"
        "### Brasileirão\n"
        "- Flamengo 2 x 0 Bahia\n"
    )
    res_estrut = promover_subsecoes_desconexas(md_estrutural)
    assert "### Brasileirão" in res_estrut


def test_v64_poda_vinculos_fantasmas_ancora_e_auditoria():
    """Âncora de vínculos no topo nunca pode citar entidade ausente do corpo atual."""
    md_sujo = (
        "# Boletim Fora de Ordem #352\n"
        "> **Vínculos confirmados (17/12/2026):** Donald Trump (Presidente dos EUA) · André Mendonça (Ministro do Supremo Tribunal Federal)\n\n"
        "## Casa Branca anuncia revisão tarifária\n"
        "Donald Trump (Presidente dos EUA) confirmou o novo decreto comercial em Washington.\n"
    )

    fantasmas = encontrar_vinculos_fantasmas_ancora(md_sujo)
    assert fantasmas == ["André Mendonça (Ministro do Supremo Tribunal Federal)"]

    qa_antes = auditar_markdown_qa(md_sujo, nome="Boletim Fora de Ordem #352.md", idioma="pt")
    assert any(
        it.get("codigo") == "vinculo_fantasma_ancora" and it.get("nivel") == "erro"
        for it in qa_antes.get("alertas", [])
    )

    md_podado, removidos = podar_vinculos_fantasmas_ancora(md_sujo)
    assert removidos == ["André Mendonça (Ministro do Supremo Tribunal Federal)"]
    assert "Donald Trump (Presidente dos EUA)" in md_podado
    assert "André Mendonça" not in md_podado

    qa_depois = auditar_markdown_qa(md_podado, nome="Boletim Fora de Ordem #352.md", idioma="pt")
    assert not any(
        it.get("codigo") == "vinculo_fantasma_ancora"
        for it in qa_depois.get("alertas", [])
    )

    md_todos_fantasmas = (
        "# Boletim Fora de Ordem #352\n"
        "> **Vínculos confirmados (17/12/2026):** André Mendonça (Ministro do Supremo Tribunal Federal)\n\n"
        "## Economia\n"
        "O Banco Central manteve a taxa básica de juros sem alterações.\n"
    )
    md_sem_ancora, removidos_todos = podar_vinculos_fantasmas_ancora(md_todos_fantasmas)
    assert len(removidos_todos) == 1
    assert "Vínculos confirmados" not in md_sem_ancora


def test_v64_guarda_mandato_vigente_presidente_eleito():
    """Substitui 'presidente eleito' fora da transição preservando outros cargos eleitos reais."""
    md = (
        "# Boletim Fora de Ordem #352\n"
        "> **Vínculos confirmados (17/12/2026):** Donald Trump (Presidente dos EUA)\n\n"
        "## Giro Rápido\n\n"
        "### Política e Economia\n"
        "- **Donald Trump:** O presidente eleito dos EUA anunciou novas diretrizes para energia.\n"
        "- **Paraná:** Deltan Dallagnol, senador eleito pelo Paraná, participou da audiência.\n"
    )

    achados = encontrar_cargos_eleito_fora_transicao(md)
    assert len(achados) == 1

    qa_antes = auditar_markdown_qa(md, nome="Boletim Fora de Ordem #352.md", idioma="pt")
    assert any(
        it.get("codigo") == "cargo_eleito_fora_transicao" and it.get("nivel") == "aviso"
        for it in qa_antes.get("alertas", [])
    )

    md_corrigido = sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    assert "O presidente dos EUA anunciou novas diretrizes para energia." in md_corrigido
    assert "presidente eleito dos EUA" not in md_corrigido
    assert "senador eleito pelo Paraná" in md_corrigido

    qa_depois = auditar_markdown_qa(md_corrigido, nome="Boletim Fora de Ordem #352.md", idioma="pt")
    assert not any(
        it.get("codigo") == "cargo_eleito_fora_transicao"
        for it in qa_depois.get("alertas", [])
    )

    md_transicao = (
        "# Boletim Fora de Ordem #100\n\n"
        "## Estados Unidos\n"
        "- **Donald Trump:** O presidente eleito dos EUA prepara a equipe de transição.\n"
    )
    assert encontrar_cargos_eleito_fora_transicao(md_transicao, data_edicao="2024-12-10") == []
    assert "O presidente eleito dos EUA" in corrigir_cargos_mandato_vigente(
        md_transicao,
        data_edicao="2024-12-10",
        idioma="pt",
    )
