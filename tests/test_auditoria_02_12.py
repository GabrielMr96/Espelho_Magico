"""Testes de regressão da auditoria de 02/12/2026 (MDs, Copys e Prompts NotebookLM)."""
from pathlib import Path

from espelho_magico.consolidacao import (
    condensar_catalogos_mensais_detalhado,
    consolidar_secoes_mesmo_assunto_detalhado,
    normalizar_tts,
    sanitizar_markdown_final,
)
from espelho_magico.copy_generator import carregar_prompt_copy, limpar_saida_copy
from espelho_magico.validacao import (
    _mesclar_secoes_recuperadas,
    auditar_estrutura_com_ia_detalhado,
    remover_ruido_residual,
    reorganizar_bloco_final,
)


def test_revisao_estrutural_bloqueia_anexacao_absurda_jensen_huang_sob_strava_e_consolida():
    md = (
        "# 2 de dezembro de 2026\n\n"
        "## Jensen Huang depõe sobre caso de espionagem\n\n"
        "O CEO da Nvidia, Jensen Huang, prestou depoimento sobre suposto vazamento de chips de IA para a China envolvendo Alice Huang.\n\n"
        "## Tendências de atividade física no Brasil segundo o Strava\n\n"
        "A corrida manteve liderança absoluta no Brasil e 70% dos atletas treinam ouvindo Shakira ou Pitbull.\n\n"
        "## Jensen Huang presta depoimento ao Congresso dos EUA\n\n"
        "Em audiência no Congresso dos EUA, o executivo da Nvidia citou a rival Huawei e negou vendas ilegais de chips via Singapura.\n\n"
        "## Enquete do Dia\n\nQual é o maior absurdo?\n\n- A\n- B\n- C\n- D\n"
    )
    # Simula alucinação da Revisão Estrutural tentando anexar [3] (Jensen Huang) sob [2] (Strava)
    ajustado, acoes, _ = auditar_estrutura_com_ia_detalhado(
        md,
        idioma="pt",
        revisar=lambda _i, _p: '{"anexar_ao_anterior": [3], "remover_secoes_comerciais": [], "promover_subtitulos": []}',
    )
    assert acoes == []
    assert "## Jensen Huang presta depoimento ao Congresso dos EUA" in ajustado
    assert "### Jensen Huang presta depoimento ao Congresso dos EUA" not in ajustado

    # Uma vez livre da anexação indevida sob Strava, a consolidação une as duas matérias de Jensen Huang!
    consolidado, info = consolidar_secoes_mesmo_assunto_detalhado(ajustado)
    assert len(info["secoes_concatenadas"]) == 1
    assert consolidado.count("\n## Jensen Huang") == 1
    assert "### Jensen Huang presta depoimento ao Congresso dos EUA" in consolidado
    assert consolidado.index("### Jensen Huang presta depoimento") < consolidado.index("## Tendências de atividade física")


def test_tiros_rapidos_descarta_para_assistir_e_teasers_curiosidade_sem_resposta():
    md = (
        "# 2 de dezembro de 2026\n\n"
        "## Tiros Rápidos\n\n"
        "- **Para assistir:** Tame Impala no Tiny Desk.\n"
        "- **Prada:** O Grupo Prada anunciou que passará a se chamar 1913 Group.\n"
        "- **Dicionário:** A maior palavra da língua portuguesa registrada oficialmente.\n"
        "- **Curiosidade Biológica:** Três animais considerados \"imortais\" que são alvo de estudos científicos há décadas.\n"
        "- **COVID-19:** Primeiro caso conhecido completou sete anos nesta semana.\n"
    )
    limpo, rem = remover_ruido_residual(md)
    assert rem == 3
    assert "Tame Impala" not in limpo
    assert "maior palavra da língua portuguesa" not in limpo
    assert "Três animais considerados" not in limpo
    assert "1913 Group" in limpo
    assert "sete anos" in limpo


def test_absorver_bullet_boulos_repetido_em_subtitulo_movimentacoes():
    md = (
        "# 2 de dezembro de 2026\n\n"
        "## Convite aceito\n\n"
        "Guilherme Boulos aceitou o convite de Lula e vai deixar o PSOL para se filiar ao PT ainda neste ano.\n\n"
        "## Racha no PL\n\n"
        "Valdemar Costa Neto enfrenta forte tensão interna no partido.\n\n"
        "### Sucessão no STF e movimentações políticas\n\n"
        "- O presidente Lula indicou Luis Felipe Salomão para a vaga de Gilmar Mendes no STF.\n"
        "- O PSOL confirmou a saída de Guilherme Boulos, que vai se filiar ao PT ainda neste ano.\n"
        "- Jorginho, do Flamengo, pediu esclarecimentos à CBF sobre o exame antidoping.\n"
    )
    consolidado, info = consolidar_secoes_mesmo_assunto_detalhado(md)
    assert len(info["bullets_absorvidos"]) == 1
    assert "Luis Felipe Salomão" in consolidado
    assert "Jorginho, do Flamengo" in consolidado
    assert "PSOL confirmou a saída de Guilherme Boulos" not in consolidado


def test_voz_dos_ouvintes_upgrade_legado_e_prefixo_anti_inversao():
    md = (
        "# 2 de dezembro de 2026\n\n"
        "## Notícia\n\nTexto da notícia.\n\n"
        "## Voz dos Ouvintes\n\n"
        "- **Imparcial:** 90%\n"
        "- **Direita:** 5%\n"
        "- **Esquerda:** 5%\n\n"
        "- **Ouvinte que achou o programa enviesado à esquerda reclamou:** \"Vocês exaltam a esquerda e viraram Globo.\"\n"
        "- **Ouvinte que achou o programa enviesado à direita reclamou:** \"Direita forçada demais.\"\n"
        "- **Ouvinte que votou Imparcial comentou:** \"Excelente equilíbrio.\"\n\n"
        "## Enquete do Dia\n\nQuem ganhou?\n\n- A\n- B\n- C\n- D\n"
    )
    out, _ = reorganizar_bloco_final(md, idioma="pt")
    assert "**Crítica anti-esquerda (ouvinte reclamou que o programa puxou sardinha para a esquerda):**" in out
    assert "**Crítica anti-direita (ouvinte reclamou que o programa puxou sardinha para a direita):**" in out
    assert "**Elogio de ouvinte que votou Imparcial:**" in out
    assert "enviesado à esquerda" not in out


def test_mesclar_secoes_recuperadas_nao_duplica_paragrafo_caixa_e_preserva_todos_numeros():
    md_orig = (
        "# 2 de dezembro de 2026\n\n"
        "## Fraude no BRB e alerta na Caixa\n\n"
        "A Caixa Econômica Federal, empresa 100% pública, detém 68,2% do crédito imobiliário e atende 26 milhões de famílias. "
        "O lucro recorrente foi de R$ 3,5 bilhões com queda de 7,4%, patrimônio líquido de R$ 15 bilhões e inadimplência de 4,0% (+0,7%).\n\n"
        "## Enquete do Dia\n\nQuem paga?\n\n- A\n- B\n- C\n- D\n"
    )
    recuperado = (
        "## Fraude no BRB e alerta na Caixa\n\n"
        "A Caixa Econômica Federal, instituição 100% pública, detém 68,2% do crédito imobiliário e registrou lucro recorrente de R$ 3,5 bilhões "
        "com queda de 7,4% e inadimplência de 4,0%. O Índice de Basileia ficou em 15,5%, superando em 1,7 ponto percentual o mínimo de 13,8%."
    )
    mesclado = _mesclar_secoes_recuperadas(md_orig, recuperado, full_doc=False)
    # Não repetiu o parágrafo inteiro da Caixa nem perdeu nenhum número (26 milhões, 15 bilhões, 15,5%, 13,8%)
    assert mesclado.count("68,2%") == 1
    assert mesclado.count("R$ 3,5 bilhões") == 1
    assert "26 milhões" in mesclado
    assert "R$ 15 bilhões" in mesclado
    assert "15,5%" in mesclado
    assert "13,8%" in mesclado


def test_normalizar_tts_expande_novos_tickers_b3_e_limpa_descricao_imagem():
    md = (
        "# 2 de dezembro de 2026\n\n"
        "## Fechamento de Mercado\n\n"
        "- **Maiores altas:** BBAS3 (+4,2%), PRIO3 (+3,9%), BRAV3 (+3,1%), SANB11 (+2,4%) e PETR3 (+1,8%).\n"
        "- **Maiores baixas:** RENT3 (-8,1%), VIVA3 (-7,2%), NATU3 (-6,57%), CEAB3 (-5,4%) e AZZA3 (-4,9%).\n\n"
        "## Final da Libertadores\n\n"
        "[Imagem: Foto | Getty Images]\n"
        "[Descrição da Imagem: Palmeiras vence Estudiantes com gol de Ramón Sosa e conquista o tetra]\n"
    )
    out = sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    for raw in ("BBAS3", "PRIO3", "BRAV3", "SANB11", "PETR3", "RENT3", "VIVA3", "NATU3", "CEAB3", "AZZA3"):
        assert raw not in out
    assert "Banco do Brasil" in out
    assert "Brava Energia" in out
    assert "Vivara" in out
    assert "C&A" in out
    assert "Azzas 2154" in out
    assert "Getty Images" not in out
    assert "[Descrição da Imagem: Palmeiras vence Estudiantes com gol de Ramón Sosa e conquista o tetra]" in out


def test_normalizar_tts_en_prefixa_dolar_em_markets_e_remove_vazamento_the_peak():
    md = (
        "# December 2, 2026\n\n"
        "## Markets\n\n"
        "- **TSX:** closed at 34,991.76, up 0.12%.\n"
        "- **Gold:** fell 0.92% to 3,632.0.\n"
        "- **Oil:** jumped 4.77% to 86.33.\n"
        "- **BTC/USD:** trading at 60,214.19, up 1.64%.\n"
        "- **Silver:** 32.50 (+0.50%).\n\n"
        "## One Big Number\n\n"
        "Shopify merchants hit $18.1 billion in sales, according to data shared with *The Peak*.\n\n"
        "**Our take:** Consumers keep spending.\n"
    )
    out = normalizar_tts(md, idioma="en")
    assert "- **Gold:** fell 0.92% to $3,632.0." in out
    assert "- **Oil:** jumped 4.77% to $86.33." in out
    assert "- **BTC/USD:** trading at $60,214.19, up 1.64%." in out
    assert "- **Silver:** $32.50 (+0.50%)." in out
    assert "- **TSX:** closed at 34,991.76, up 0.12%." in out
    assert "The Peak" not in out
    assert "according to newly shared data" in out
    assert "**Analysis:**" in out


def test_copy_generator_limpa_typo_handle_hangul_e_cabecalho_reels():
    bruto_sp = (
        "The Out of Order Dispatch #85 - Cyber Chaos | Nvidia | Ottawa\n\n"
        "• Jensen Huang faces Congress strictly for the vibes, not the chips 칩\n\n"
        "Follow @centralcodaos.pod right now! 🎙️"
    )
    limpo_sp = limpar_saida_copy(bruto_sp, tipo="spotify")
    assert "칩" not in limpo_sp
    assert "@centraldocaos.pod" in limpo_sp
    assert "@centralcodaos.pod" not in limpo_sp

    bruto_reels = (
        "Gol Contra Ep. 213\n\n"
        "Neymar e Craque Neto selaram a paz no tapete vermelho 😂⚽\n\n"
        "Cola na bio (@centralcodaos.pod) e ouve no Spotify!\n\n"
        "#neymar #brasileirao #futebol #podcastbrasil"
    )
    limpo_reels = limpar_saida_copy(bruto_reels, tipo="reels")
    assert limpo_reels.startswith("Neymar e Craque Neto")
    assert "@centraldocaos.pod" in limpo_reels
    assert "@centralcodaos.pod" not in limpo_reels


def test_prompts_notebooklm_travam_regras_da_auditoria_02_12():
    pasta = Path(__file__).resolve().parent.parent / "prompts_notebooklm"
    for arq in (
        "cluster_hard_news_economia.md",
        "cluster_entretenimento_esporte.md",
        "cluster_tech_trabalho_saude.md",
        "podcast_pt_br_universal.md",
    ):
        txt = carregar_prompt_copy(arq, pasta_prompts=pasta)
        assert len(txt) <= 5000, f"{arq} excedeu 5000 chars: {len(txt)}"
        assert "ZERO palavrão na enquete" in txt
        assert "JAMAIS PULEM OS VOTOS!" in txt
        assert "DUAS ÚLTIMAS PALAVRAS" in txt
        assert "CALA A BOCA" in txt
        assert "condicional" in txt
        assert "silêncio" in txt and "segundos" in txt

    txt_c2 = carregar_prompt_copy("cluster_entretenimento_esporte.md", pasta_prompts=pasta)
    assert "fluxo de caixa" not in txt_c2.lower()
    assert "planilha" not in txt_c2.lower()
    assert "Game Pass" in txt_c2

    txt_en = carregar_prompt_copy("podcast_en_the_out_of_order_dispatch.md", pasta_prompts=pasta)
    assert len(txt_en) <= 5000
    assert 'rhyming with English "cows" or "house"' in txt_en
    assert "HOST 1 — FEMALE VOICE" in txt_en and "HOST 2 — MALE VOICE" in txt_en
    assert "NEVER skip voting!" in txt_en
    assert "mechanically" in txt_en

    txt_vid = carregar_prompt_copy("video_curto_pt_br_universal.md", pasta_prompts=pasta)
    assert len(txt_vid) <= 5000
    assert "100% da tela 9:16 de cima a baixo" in txt_vid
    assert '"Spotify"' in txt_vid


def test_promover_subtitulo_nao_rouba_irmaos_h3_da_secao_pai():
    md = (
        "# 2 de dezembro de 2026\n\n"
        "## Vingadores 5: Anthony Russo exalta atuação de Robert Downey Jr.\n\n"
        "Anthony Russo elogiou Victor Von Doom.\n\n"
        "### Irmãos Russo explicam duração de Vingadores 5\n\n"
        "O filme terá 2 horas e 30 minutos.\n\n"
        "### Robert Pattinson foi aconselhado por ex-agente a desistir\n\n"
        "Michael Whitehall disse para Pattinson arrumar emprego de verdade.\n\n"
        "### Pedro Pascal comenta rixa entre Reed e Doom\n\n"
        "Pedro Pascal elogiou o conflito científico entre os personagens.\n\n"
        "### Anthony Mackie desembarca no Brasil para a CCXP26\n\n"
        "O intérprete do Capitão América chegou a São Paulo.\n\n"
        "## Enquete do Dia\n\nQual é melhor?\n\n- A\n- B\n- C\n- D\n"
    )
    ajustado, acoes, promovidos = auditar_estrutura_com_ia_detalhado(
        md,
        idioma="pt",
        revisar=lambda _i, _p: (
            '{"anexar_ao_anterior": [], "remover_secoes_comerciais": [], '
            '"promover_subtitulos": [{"secao": 1, "subtitulo": "Robert Pattinson foi aconselhado por ex-agente a desistir"}]}'
        ),
    )
    assert len(promovidos) == 1
    assert "## Robert Pattinson foi aconselhado por ex-agente a desistir" in ajustado
    # Os subtítulos ### de Vingadores continuam sob ## Vingadores 5 (ANTES de ## Robert Pattinson!)
    idx_ving = ajustado.index("## Vingadores 5:")
    idx_pedro = ajustado.index("### Pedro Pascal comenta rixa")
    idx_mackie = ajustado.index("### Anthony Mackie desembarca")
    idx_patt = ajustado.index("## Robert Pattinson foi aconselhado")
    assert idx_ving < idx_pedro < idx_mackie < idx_patt


def test_anexar_ao_anterior_bloqueia_filmes_distintos_com_palavras_de_cinema():
    md = (
        "# 2 de dezembro de 2026\n\n"
        "## A Última Praia\n\n"
        "Comédia nos cinemas sobre um pastor da Sardenha que enfrenta um resort de luxo nas telonas.\n\n"
        "## O Amor Não Tira Férias\n\n"
        "Clássico de Natal com Kate Winslet e Cameron Diaz volta às telonas dos cinemas em celebração de 20 anos.\n\n"
        "## Duna Parte 3\n\n"
        "O filme de Denis Villeneuve com Timothée Chalamet encerra a trilogia nos cinemas e telonas.\n\n"
        "## Enquete do Dia\n\nQual assistir?\n\n- A\n- B\n- C\n- D\n"
    )
    ajustado, acoes, _ = auditar_estrutura_com_ia_detalhado(
        md,
        idioma="pt",
        revisar=lambda _i, _p: '{"anexar_ao_anterior": [2, 3], "remover_secoes_comerciais": [], "promover_subtitulos": []}',
    )
    assert acoes == []
    assert "## O Amor Não Tira Férias" in ajustado
    assert "## Duna Parte 3" in ajustado


def test_condensar_catalogo_mensal_cinema_h3_e_nao_engolir_materia_de_filme():
    filmes_h3 = "\n\n".join(
        f"### Filme Exemplo {i}\n\nSinopse completa do longa número {i} chegando aos cinemas."
        for i in range(1, 13)
    )
    md = (
        "# 2 de dezembro de 2026\n\n"
        f"## Lançamentos de dezembro de 2026 nos cinemas\n\nConfira a lista do mês:\n\n{filmes_h3}\n\n"
        "### Duna Parte 3\n\nPaul Atreides enfrenta conspirações em Arrakis.\n\n"
        "## Duna: Parte 3 destaca confronto tenso entre Zendaya e Robert Pattinson\n\n"
        "Novo clipe mostra Scytale confrontando Chani em Arrakis antes da estreia do longa de Denis Villeneuve.\n"
    )
    # 1) Consolidação NÃO engole a matéria independente de Duna dentro da lista de Lançamentos!
    consol, info_c = consolidar_secoes_mesmo_assunto_detalhado(md)
    assert info_c["secoes_concatenadas"] == []
    assert "## Duna: Parte 3 destaca confronto tenso" in consol

    # 2) Curadoria de catálogo mensal condensa a lista longa de ### de cinema mantendo top 5 + linha resumo
    cond, info_cat = condensar_catalogos_mensais_detalhado(consol, max_itens_por_plataforma=5)
    assert info_cat["blocos_condensados"] == 1
    assert info_cat["itens_omitidos"] == 8
    assert "### Filme Exemplo 5" in cond
    assert "### Filme Exemplo 6" not in cond
    assert "Além de outros 8 lançamentos previstos no mês" in cond
    assert "Filme Exemplo 6" in cond
    assert "## Duna: Parte 3 destaca confronto tenso" in cond


def test_normalizar_tts_pt_limpa_tecnoblog_reportagem_eset_xbox_zul_plus():
    md = (
        "# 2 de dezembro de 2026\n\n"
        "## Estapar e Xbox\n\n"
        "A reportagem entrou em contato, mas a empresa não informou a base. "
        "Já em nota ao **Tecnoblog**, explicou o caso do Zul+.\n\n"
        "A Eset analisou a ameaça enquanto a XBOX lança filmes on demmand.\n"
    )
    out = sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    assert "Tecnoblog" not in out
    assert "em nota à imprensa" in out
    assert "Questionada, a empresa" in out
    assert "Zul Plus" in out
    assert "ESET analisou" in out and "Eset" not in out
    assert "Xbox lança" in out and "XBOX" not in out
    assert "on demand" in out and "on demmand" not in out

