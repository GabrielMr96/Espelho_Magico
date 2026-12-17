"""Testes offline da v6.7: quizzes visuais, bullets colados, wrappers de coluna e stopwords de domínio H3."""

from __future__ import annotations

from espelho_magico import consolidacao, validacao


def test_v67_remove_quiz_visual_e_sem_gabarito_preservando_quiz_completo():
    """Quizzes baseados em imagem ou opções sem resposta textual são removidos; quizzes com **Resposta:** ficam."""
    md = (
        "# Alucinação Sintética #96 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## Quiz: Qual é a imagem gerada por IA\n\n"
        "> **Memória Central do Caos:** assunto já comentado no Alucinação Sintética #80 (22/10/2026) — apenas 36,74% acertaram.\n\n"
        "- **Opção 1:** Imagem 1\n"
        "- **Opção 2:** Imagem 2\n\n"
        "## Quiz: Qual empresa lançou o primeiro navegador?\n\n"
        "- **Opção 1:** Netscape\n"
        "- **Opção 2:** Microsoft\n\n"
        "## Quiz do Dia\n\n"
        "Qual planeta tem mais luas no Sistema Solar?\n\n"
        "- **Opção A:** Saturno\n"
        "- **Opção B:** Júpiter\n\n"
        "**Resposta:** A primeira frase é a correta.\n"
    )
    achados = consolidacao.encontrar_quizzes_visuais_ou_incompletos(md)
    assert "Quiz: Qual é a imagem gerada por IA" in achados
    assert "Quiz: Qual empresa lançou o primeiro navegador?" in achados
    assert "Quiz do Dia" not in achados

    qa_antes = validacao.auditar_markdown_qa(
        md, nome="Alucinação Sintética #96", idioma="pt", programa="Alucinação Sintética"
    )
    erros_quiz = [a for a in qa_antes["alertas"] if a["codigo"] == "quiz_visual_ou_incompleto"]
    assert len(erros_quiz) == 1
    assert erros_quiz[0]["nivel"] == "erro"

    limpo = consolidacao.sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    assert "Qual é a imagem gerada por IA" not in limpo
    assert "Alucinação Sintética #80" not in limpo
    assert "Imagem 1" not in limpo
    assert "Qual empresa lançou o primeiro navegador" not in limpo
    assert "## Quiz do Dia" in limpo
    assert "Saturno" in limpo


def test_v67_separa_bullets_colados_mesma_linha_e_audita():
    """Quebra 5 bullets '- **' colados na mesma linha em 5 linhas independentes."""
    md = (
        "# Alucinação Sintética #96 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## Giro Rápido\n\n"
        "### Tecnologia e IA\n\n"
        "- **União Europeia:** Propôs o Quality Jobs Act. "
        "- **Anthropic:** Revelou oito agentes por funcionário. "
        "- **Adobe:** Liberou desligar IA generativa. "
        "- **Microsoft:** Dobrou usuários do Copilot para 80 milhões. "
        "- **Meta:** Apresentou o Muse Video 2 e Muse Image 2.\n"
    )
    assert len(consolidacao.encontrar_bullets_colados_mesma_linha(md)) == 1
    qa_antes = validacao.auditar_markdown_qa(
        md, nome="Alucinação Sintética #96", idioma="pt", programa="Alucinação Sintética"
    )
    assert any(a["codigo"] == "bullets_colados_mesma_linha" and a["nivel"] == "erro" for a in qa_antes["alertas"])

    limpo = consolidacao.sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    linhas_bul = [ln for ln in limpo.splitlines() if ln.startswith("- **")]
    assert len(linhas_bul) == 5
    assert consolidacao.encontrar_bullets_colados_mesma_linha(limpo) == []

    qa_depois = validacao.auditar_markdown_qa(
        limpo, nome="Alucinação Sintética #96", idioma="pt", programa="Alucinação Sintética"
    )
    assert not any(a["codigo"] == "bullets_colados_mesma_linha" for a in qa_depois["alertas"])


def test_v67_remove_wrapper_tour_de_headlines_e_limpa_primeira_pessoa():
    """Remove wrapper '## Tour de Headlines' promovendo os 3 ### para ## e tira 'Hoje eu aprendi que'."""
    md = (
        "# Ata de Reunião #139 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## MeshCore leva redes de mensagens sem internet ao Brasil\n\n"
        "Hoje eu aprendi que tem brasileiro instalando antena no telhado para montar uma rede MeshCore sem internet.\n\n"
        "## Tour de Headlines\n\n"
        "### Zara supera LVMH em valor de mercado no setor de moda europeu\n\n"
        "A Inditex ultrapassou a LVMH pela primeira vez em nove anos.\n\n"
        "### Disputa pela operação de distribuição de combustíveis da Raízen atrai investidores\n\n"
        "BTG e J&F avaliam a compra dos postos Shell estimados em R\\$ 50 bilhões.\n\n"
        "### Databricks capta US\\$ 4 bilhões e atinge avaliação de US\\$ 236 bilhões\n\n"
        "A empresa norte-americana atingiu US\\$ 8 bilhões em receita anualizada.\n"
    )
    qa_antes = validacao.auditar_markdown_qa(md, nome="Ata de Reunião #139", idioma="pt", programa="Ata de Reunião")
    cods = {a["codigo"] for a in qa_antes["alertas"]}
    assert "titulo_coluna_newsletter" in cods
    assert "primeira_pessoa_newsletter" in cods

    limpo = consolidacao.sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    assert "## Tour de Headlines" not in limpo
    assert "## Zara supera LVMH em valor de mercado no setor de moda europeu" in limpo
    assert "## Disputa pela operação de distribuição de combustíveis da Raízen atrai investidores" in limpo
    assert "## Databricks capta US$ 4 bilhões e atinge avaliação de US$ 236 bilhões" in limpo
    assert "Hoje eu aprendi que" not in limpo
    assert "Tem brasileiro instalando antena no telhado" in limpo

    qa_depois = validacao.auditar_markdown_qa(limpo, nome="Ata de Reunião #139", idioma="pt", programa="Ata de Reunião")
    cods_dep = {a["codigo"] for a in qa_depois["alertas"]}
    assert "titulo_coluna_newsletter" not in cods_dep
    assert "primeira_pessoa_newsletter" not in cods_dep


def test_v67_stopwords_dominio_promove_h3_agentes_sob_modelos_de_decisao():
    """Termos genéricos ('agentes', 'ia', 'modelos') não impedem promoção de ### desconexo para ##."""
    md = (
        "# Alucinação Sintética #96 — quinta-feira, 17 de dezembro de 2026\n\n"
        "## Modelos de decisão: a nova infraestrutura dos agentes\n\n"
        "Nvidia e Google lançaram modelos focados em tomada de decisão em milissegundos, com estimativas do Gartner até 2030.\n\n"
        "### Agentes de IA e a procrastinação com videogames\n\n"
        "Um estudo da Tracebit colocou sete modelos em um ambiente da AWS e usou Tetris e Pong como armadilhas lúdicas.\n"
    )
    out = consolidacao.promover_subsecoes_desconexas(md)
    assert "## Agentes de IA e a procrastinação com videogames" in out
    assert "### Agentes de IA e a procrastinação com videogames" not in out
