"""Testes offline da v5.4: anti-enquete, sanitizacao de Giro Rápido e filtro esportivo na Memória."""
from espelho_magico import config, consolidacao, memoria_editorial, validacao


# ---------------------------------------------------------------------------
# Frente 1: Bloqueio de enquetes de newsletter e pesquisas com ouvintes
# ---------------------------------------------------------------------------


def test_frente1_remove_secao_pergunta_com_ouvintes_e_preserva_pesquisa_real():
    md = (
        "# Gol Contra #222 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## Qual a sua relação com a Seleção Brasileira?\n\n"
        "Em pesquisa realizada com os ouvintes, 29% afirmaram acompanhar todos os jogos e torcer muito. "
        "Outros 29% disseram assistir aos jogos apenas na Copa.\n\n"
        "Já outros 29% revelaram acompanhar apenas em época de Mundial, sem se envolver tanto.\n\n"
        "## Aprovação dos clubes segundo o Datafolha\n\n"
        "Segundo pesquisa Datafolha divulgada nesta segunda-feira, 48% dos entrevistados acompanham futebol regularmente.\n"
    )
    limpo = consolidacao.remover_enquetes_e_feedback_newsletter(md)
    assert "Qual a sua relação com a Seleção Brasileira?" not in limpo
    assert "pesquisa realizada com os ouvintes" not in limpo
    assert "Já outros 29%" not in limpo
    assert "## Aprovação dos clubes segundo o Datafolha" in limpo
    assert "48% dos entrevistados" in limpo


def test_frente1_remove_apenas_frase_enquete_embutida_em_paragrafo_misto():
    paragrafo = (
        "Além da conquista alviverde, os registros históricos apontam que a Copa Rio voltou a ser "
        "disputada em 1952, terminando com o Fluminense como campeão. Em uma enquete com o público, "
        "73% dos ouvintes responderam que não consideravam o título anteriormente, mas o cenário mudou com a oficialização."
    )
    filtrado = consolidacao.filtrar_paragrafos_enquete_audiencia(paragrafo)
    assert "Fluminense como campeão." in filtrado
    assert "enquete com o público" not in filtrado
    assert "73% dos ouvintes" not in filtrado


def test_frente1_aceita_padrao_configuravel_e_acusa_enquete_no_qa(monkeypatch):
    monkeypatch.setattr(
        config,
        "CONSOLIDACAO_PADROES_ENQUETE_EXTRAS",
        [r"term[ôo]metro\s+da\s+galera"],
    )
    md_sujo = (
        "# Gol Contra #222 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## Vitória do Flamengo\n\n"
        "O Flamengo venceu por 2 a 0 fora de casa. No termômetro da galera, 81% aprovaram a escalação.\n"
    )
    qa = validacao.auditar_markdown_qa(md_sujo, nome="Gol Contra #222", idioma="pt", programa="Gol Contra")
    codigos = {a["codigo"] for a in qa["alertas"]}
    assert "enquete_fonte_vazada" in codigos

    limpo = consolidacao.remover_enquetes_e_feedback_newsletter(md_sujo)
    assert "Flamengo venceu por 2 a 0 fora de casa." in limpo
    assert "termômetro da galera" not in limpo

    corrigido, qa_corr = validacao.validar_roteiro_md(
        md_sujo, nome="Gol Contra #222", idioma="pt", programa="Gol Contra", auto_corrigir=True
    )
    assert "termômetro da galera" not in corrigido
    assert "enquete_fonte_vazada" not in {a["codigo"] for a in qa_corr["alertas"]}


# ---------------------------------------------------------------------------
# Frente 2: Giro Rápido (parágrafo solto, clickbait, prefixo repetido, espaços)
# ---------------------------------------------------------------------------


def test_frente2_limpa_paragrafo_solto_mescla_prefixo_especifico_e_junta_bullets():
    md = (
        "# Gol Contra #222 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## Giro Rápido\n\n"
        "- **Cristiano Ronaldo:** O atacante chegou a 989 gols na carreira profissional.\n"
        "- **Paolo Guerrero:** O atacante peruano anunciou aposentadoria aos 42 anos.\n"
        "- **Copa do Mundo Feminina 2027:** O sorteio definiu os grupos com estreia no Maracanã.\n\n"
        "- **Copa do Mundo Feminina 2027:** A Fifa confirmou calendário e cidades-sede no Brasil.\n\n"
        "- **Vasco:** O clube garantiu vaga na Libertadores Sub-20.\n\n"
        "Na seção de destaques breves, Cristiano Ronaldo alcançou a marca de 989 gols na carreira. "
        "Além disso, Paolo Guerrero anunciou sua aposentadoria aos 42 anos. "
        "A lista de novidades ainda inclui a participação de um goleiro que balançou as redes. "
        "O Fluminense anunciou a venda do volante André Jr por R$ 15 milhões ao Benfica.\n"
    )
    qa_antes = validacao.auditar_markdown_qa(md, nome="Gol Contra #222", idioma="pt", programa="Gol Contra")
    assert "giro_duplicado_ou_paragrafo_solto" in {a["codigo"] for a in qa_antes["alertas"]}

    norm, _ = consolidacao.normalizar_e_deduplicar_giro(md)
    linhas_bullets = [l for l in norm.splitlines() if l.startswith("- ")]
    assert len(linhas_bullets) == 4
    copa_bullets = [l for l in linhas_bullets if l.startswith("- **Copa do Mundo Feminina 2027:**")]
    assert len(copa_bullets) == 1
    assert "estreia no Maracanã" in copa_bullets[0]
    assert "cidades-sede no Brasil" in copa_bullets[0]
    assert "um goleiro que balançou as redes" not in norm
    assert "Cristiano Ronaldo alcançou a marca de 989" not in norm
    # Fato jornalístico inédito com sujeito próprio não é descartado cegamente
    assert "Fluminense anunciou a venda do volante André Jr" in norm
    # Sem linha em branco quebrando a sequência entre bullets do Giro
    assert "- **Paolo Guerrero:** O atacante peruano anunciou aposentadoria aos 42 anos.\n- **Copa do Mundo Feminina 2027:**" in norm


def test_frente2_nao_mescla_prefixos_categoria_genericos(monkeypatch):
    monkeypatch.setattr(config, "CONSOLIDACAO_GIRO_PREFIXOS_GENERICOS", ["saude", "politica"])
    md = (
        "# Boletim #350 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## Giro Rápido\n\n"
        "- **Saúde:** Novo protocolo reduz tempo de espera na rede pública de Campinas.\n"
        "- **Saúde:** Vacina contra dengue entra em nova faixa etária no Paraná.\n"
        "- **Política:** Câmara aprova texto-base de regulamentação tributária.\n"
        "- **Política:** Senado instala comissão para acompanhar orçamento de 2027.\n"
    )
    norm, _ = consolidacao.normalizar_e_deduplicar_giro(md)
    linhas_bullets = [l for l in norm.splitlines() if l.startswith("- ")]
    assert len(linhas_bullets) == 4

    qa = validacao.auditar_markdown_qa(norm, nome="Boletim #350", idioma="pt", programa="Boletim Fora de Ordem")
    assert "giro_duplicado_ou_paragrafo_solto" not in {a["codigo"] for a in qa["alertas"]}


# ---------------------------------------------------------------------------
# Frente 3: Memória Editorial — bloqueio de clube/seleção recorrente isolado
# ---------------------------------------------------------------------------


def test_frente3_bloqueia_clube_ou_selecao_isolada_e_preserva_tema_ou_atleta(tmp_path):
    db_path = tmp_path / "memoria_v54.db"

    md_hist = (
        "# Gol Contra #204 — quinta-feira, 19 de novembro de 2026\n\n"
        "## Palmeiras vence o Grêmio na Copa do Brasil\n\n"
        "O Palmeiras derrotou o Grêmio no Allianz Parque e garantiu vaga na semifinal da Copa do Brasil.\n\n"
        "## Ex-atleta da Seleção Brasileira Gabi Morais é presa em operação\n\n"
        "A ex-jogadora da Seleção Brasileira Gabi Morais foi detida nesta quarta-feira durante investigação policial em São Paulo.\n\n"
        "## Palmeiras vence o Bolívar pela Libertadores\n\n"
        "Pela Copa Libertadores, o Palmeiras superou o Bolívar por 3 a 0 no estádio Hernando Siles.\n\n"
        "## Hugo Calderano conquista título no Pan-Americano de Tênis de Mesa\n\n"
        "O brasileiro Hugo Calderano venceu Guilherme Teodoro na decisão continental do Pan-Americano.\n"
    )
    memoria_editorial.indexar_markdown_memoria(
        md_hist, nome_arquivo="Gol Contra #204.md", caminho_db=db_path
    )

    # 1) Palmeiras Mundial 1951 NÃO deve puxar Copa do Brasil (#204)
    cb_mundial, _ = memoria_editorial.buscar_callback_secao(
        titulo_secao="Afinal, o Palmeiras tem mundial",
        corpo_secao="A discussão gira em torno da Copa Rio de 1951 e do reconhecimento histórico da FIFA.",
        programa_atual="Gol Contra",
        data_atual_iso="2026-12-14",
        caminho_db=db_path,
        idioma="pt",
    )
    assert cb_mundial is None

    # 2) Seleção Brasileira (notícia de convocação/torcida) NÃO deve puxar prisão de Gabi Morais
    cb_sel, _ = memoria_editorial.buscar_callback_secao(
        titulo_secao="Seleção Brasileira define cronograma de amistosos",
        corpo_secao="A Seleção Brasileira realiza dois testes preparatórios antes do torneio oficial.",
        programa_atual="Gol Contra",
        data_atual_iso="2026-12-14",
        caminho_db=db_path,
        idioma="pt",
    )
    assert cb_sel is None

    # 3) Palmeiras + Libertadores DEVE puxar Palmeiras + Libertadores
    cb_lib, score_lib = memoria_editorial.buscar_callback_secao(
        titulo_secao="Palmeiras projeta duelo decisivo na Libertadores",
        corpo_secao="O Palmeiras volta a campo pela Copa Libertadores na próxima semana.",
        programa_atual="Gol Contra",
        data_atual_iso="2026-12-14",
        caminho_db=db_path,
        idioma="pt",
    )
    assert cb_lib is not None and score_lib > 0
    assert "Libertadores" in cb_lib["titulo_secao"]

    # 4) Hugo Calderano (atleta específico) DEVE continuar puxando callback legítimo
    cb_hugo, score_hugo = memoria_editorial.buscar_callback_secao(
        titulo_secao="Hugo Calderano conquista título inédito no WTT Finals",
        corpo_secao="Hugo Calderano venceu Shunsuke Togami por 4 sets a 3 na final do tênis de mesa.",
        programa_atual="Gol Contra",
        data_atual_iso="2026-12-14",
        caminho_db=db_path,
        idioma="pt",
    )
    assert cb_hugo is not None and score_hugo > 0
    assert "Hugo Calderano" in cb_hugo["titulo_secao"]
