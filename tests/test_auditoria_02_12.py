"""Testes de regressão das auditorias de 02–03/12/2026 (MDs, Futebol e Prompts NotebookLM)."""
import datetime
import json
import re
from pathlib import Path

from espelho_magico import futebol
from espelho_magico.consolidacao import (
    _remover_paragrafos_redundantes,
    condensar_catalogos_mensais_detalhado,
    consolidar_secoes_mesmo_assunto_detalhado,
    converter_dialogos_roteiro_em_prosa,
    normalizar_tts,
    sanitizar_markdown_final,
)
from espelho_magico.validacao import (
    _mesclar_secoes_recuperadas,
    auditar_estrutura_com_ia_detalhado,
    auditar_markdown_qa,
    compactar_mega_edicao_detalhado,
    contar_noticias,
    remover_ruido_residual,
    reorganizar_bloco_final,
)


def _ler_bloco_prompt(nome_arquivo, pasta_prompts=None):
    pasta = Path(pasta_prompts or (Path(__file__).resolve().parent.parent / "prompts"))
    bruto = (pasta / nome_arquivo).read_text(encoding="utf-8")
    m = re.search(r"```(?:text|markdown|md)?\s*\r?\n(.*?)\r?\n```", bruto, re.S | re.I)
    return (m.group(1) if m else bruto).strip()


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


def test_voz_dos_ouvintes_legada_e_enquete_sao_removidas_em_bloco():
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
    out, info = reorganizar_bloco_final(md, idioma="pt")
    assert "## Notícia" in out
    assert "Voz dos Ouvintes" not in out
    assert "Excelente equilíbrio" not in out
    assert "Enquete do Dia" not in out
    assert info["voz_removidas"] == 1 and info["enquetes_removidas"] == 1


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
    assert "[Descrição da Imagem:" not in out
    assert "Palmeiras vence Estudiantes com gol de Ramón Sosa e conquista o tetra" not in out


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


def test_prompts_modulares_travam_regras_editoriais_e_ativos_em_prompts():
    from espelho_magico.prompt_renderer import renderizar_todos_programas

    pasta = Path(__file__).resolve().parent.parent / "prompts"
    renderizados = renderizar_todos_programas()
    assert len(renderizados) == 9
    for nome, txt in renderizados.items():
        assert len(txt) <= 5000, f"{nome} excedeu 5000 chars: {len(txt)}"
        assert "{" not in txt and "}" not in txt
        assert "PERSONAS (TRAVADAS POR GÊNERO VOCAL" in txt
        assert f"Apresentadores do {nome}" in txt
        assert f'"{nome}, edição' in txt
        assert '"mergulho profundo", "nossa missão"' in txt
        assert "caiam direto na 1ª notícia sem introdução genérica nem resumo do episódio" in txt
        assert "nunca citem nomes de portais ou sites" in txt
        assert "jamais xinguem, ironizem ou rotulem ouvintes" in txt
        assert "sem letras A/B/C/D, números 1/2/3/4 ou ordinais" in txt
        assert "Enquete do Dia" not in txt
        assert "[APRESENTADORA (VOZ FEMININA)]:" in txt and "[APRESENTADOR (VOZ MASCULINA)]:" in txt
        assert "Deixem 5 estrelas na porra do Spotify, comentem no episódio e sigam a Central do Caos!" in txt
        assert '[APRESENTADOR (VOZ MASCULINA)]: "Fui!"' in txt
        assert "deep dive" not in txt.lower()
        assert "modo metralhadora" not in txt.lower()

    assert "Troféu Vexame da Rodada" in renderizados["Gol Contra"]
    assert "Hype ou Golpe?" in renderizados["Pipoca Vencida"]
    assert "Hype ou Golpe?" in renderizados["Controle Quebrado"]
    assert "Game Pass" in renderizados["Controle Quebrado"]
    assert "sem aula de protocolos técnicos, criptografia ou infraestrutura" in renderizados["Hackeando o Problema"]
    for prog_notas in (
        "Pipoca Vencida",
        "Controle Quebrado",
        "Hackeando o Problema",
        "Alucinação Sintética",
        "Ata de Reunião",
        "Diagnóstico Sincero",
        "Fechamento de Caixa",
        "Boletim Fora de Ordem",
    ):
        assert "pelo menos 4 pontos de diferença" in renderizados[prog_notas]
    for prog_bullshit in (
        "Hackeando o Problema",
        "Alucinação Sintética",
        "Ata de Reunião",
        "Diagnóstico Sincero",
        "Fechamento de Caixa",
        "Boletim Fora de Ordem",
    ):
        assert "Selo Detector de Bullshit" in renderizados[prog_bullshit]

    from espelho_magico.prompt_renderer import renderizar_prompt_programa

    txt_en = renderizar_prompt_programa("The Out of Order Dispatch")
    assert len(txt_en) <= 4500
    assert "{" not in txt_en and "}" not in txt_en
    assert "The Out of Order Dispatch" in txt_en
    assert "VOCAL-GENDER LOCK" in txt_en
    assert "lollipops" in txt_en and "digital hostages" in txt_en
    assert "Bullshit Detector Seal" in txt_en
    assert "at least 4 points apart" in txt_en
    assert "Daily Poll" not in txt_en
    assert '[MALE HOST]:' in txt_en
    assert "Drop 5 stars on fucking Spotify, leave a comment on the episode, and follow Central do Caos!" in txt_en
    assert '[FEMALE HOST]: "I\'m out!"' in txt_en

    txt_vid = _ler_bloco_prompt("video_curto_pt_br_universal.md", pasta_prompts=pasta)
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


def test_converter_dialogos_roteiro_em_prosa_compacta_sem_perder_fatos():
    md = (
        "# 2 de dezembro de 2026\n\n"
        "## Vaza cena pós-crédito de Homem-Aranha 4\n\n"
        "O diálogo é o seguinte:\n\n"
        "**Wong:** Ei!\n\n"
        "**Wong:** O que é isso?\n\n"
        "**Strange:** O multiverso está entrando em colapso!\n\n"
        "**Wong:** O que você fez?\n\n"
        "**Strange:** Não! Eu estava fugindo.\n\n"
        "**Strange:** Ele está eliminando Banner, a Capitã Marvel e eu.\n\n"
        "Nesse momento, um brilho verde vira um portal.\n\n"
        "**Wong:** Strange!\n\n"
        "**Strange:** Nenhum lugar é seguro!\n\n"
        "## Quiz do Dia\n\n"
        "Qual é o planeta?\n\n"
        "**Resposta:** Marte.\n"
    )
    out = converter_dialogos_roteiro_em_prosa(md, idioma="pt")
    assert "**Wong:**" not in out
    assert "**Strange:**" not in out
    assert '**Wong** pergunta: "Ei! O que é isso?"' in out
    assert "Banner, a Capitã Marvel e eu." in out
    assert 'Nesse momento, um brilho verde vira um portal. **Wong** diz: "Strange!"' in out
    assert "Nenhum lugar é seguro!" in out
    assert "**Resposta:** Marte." in out


def test_remover_rodapes_seo_repetidos_de_franquia_preserva_primeira_mencao_e_fatos_novos():
    md = (
        "# 2 de dezembro de 2026\n\n"
        "## Vingadores 5: Anthony Russo exalta Robert Downey Jr.\n\n"
        "Anthony Russo elogiou Victor Von Doom na revista SFX.\n\n"
        "**Vingadores: Doutor Destino** estreia nos cinemas do Brasil em 17 de dezembro.\n\n"
        "### Sinopse oficial\n\n"
        "Com a Terra-616 em rota de colisão com outros dois universos e as Incursões desencadeando um colapso "
        "generalizado no Multiverso, os Vingadores, Quarteto Fantástico, Wakandanos, Thunderbolts e os X-Men "
        "tentam evitar uma catástrofe.\n\n"
        "Eles enfrentam Victor Von Doom (Robert Downey Jr.), um mago latveriano que quer moldar todo o universo à sua própria imagem.\n\n"
        "### Letitia Wright fala sobre Shuri\n\n"
        "Letitia Wright destacou o peso emocional de proteger o sobrinho T'Challa em Wakanda.\n\n"
        "**Vingadores: Doutor Destino** coloca as Incursões no centro do próximo grande desafio dos heróis, "
        "descobrindo que a Terra-616 está em rota de colisão com outros dois universos e que o Multiverso está em colapso.\n\n"
        "## Robert Downey Jr. ganha estrela na Calçada da Fama\n\n"
        "A cerimônia acontece em Hollywood no dia 15 de dezembro.\n\n"
        "**Vingadores: Doutor Destino** chega aos cinemas em 17 de dezembro, tendo a saga **Tempo Esgotado**, "
        "de **Jonathan Hickmann**, como base.\n\n"
        "Sete anos depois de deixar o papel, **Robert Downey Jr.** está voltando ao MCU para dar vida ao temível **Victor Von Doom**.\n\n"
        "## Robert Pattinson fala sobre Duna: Parte 3\n\n"
        "O ator interpreta Scytale sob direção de Denis Villeneuve.\n\n"
        "**Duna: Parte 3** estreia nos cinemas do Brasil em 17 de dezembro.\n"
    )
    out = _remover_paragrafos_redundantes(md)
    # 1ª menção preservada
    assert "**Vingadores: Doutor Destino** estreia nos cinemas do Brasil em 17 de dezembro." in out
    # Rodapés SEO repetidos removidos
    assert "coloca as Incursões no centro do próximo grande desafio" not in out
    assert "está voltando ao MCU para dar vida ao temível" not in out
    # Parágrafo com informação nova (Tempo Esgotado / Jonathan Hickmann) 100% preservado!
    assert "Tempo Esgotado" in out and "Jonathan Hickmann" in out
    # Outro filme (Duna: Parte 3) 100% preservado!
    assert "**Duna: Parte 3** estreia nos cinemas do Brasil em 17 de dezembro." in out


def test_normalizar_tts_expande_dcu_para_universo_dc():
    md = (
        "# 2 de dezembro de 2026\n\n"
        "## James Gunn planeja o novo DCU\n\n"
        "O DCU (Universo DC) e o Universo DC (DCU) vão estrear nos cinemas, enquanto a DC lança HQs.\n"
    )
    out = normalizar_tts(md, idioma="pt")
    assert "DCU" not in out
    assert "novo Universo DC" in out
    assert "O Universo DC e o Universo DC vão estrear" in out
    assert "enquanto a DC lança HQs." in out


def test_compactar_mega_edicao_preserva_todas_pautas_h3_e_numeros_e_rejeita_perdas():
    filler = "Este texto detalhado apresenta contexto adicional sobre a produção cinematográfica e repercussão. " * 7
    secao_longa = (
        "## Grande Matéria de Cinema\n\n"
        f"Em 17 de dezembro de 2026, o estúdio Marvel investiu US$ 250 milhões no projeto de Anthony Russo. {filler}\n\n"
        "### Bastidores da produção\n\n"
        f"Robert Downey Jr. e Pedro Pascal gravaram 42 dias em Londres para o lançamento previsto para 2028. {filler}"
    )
    md_curto = f"# 2 de dezembro de 2026\n\n{secao_longa}\n\n## Enquete do Dia\n\nQual?\n\n- A\n- B\n"
    # 1) Abaixo do limite de mega-edição -> não aciona IA!
    chamadas = []
    out_curto, info_curto = compactar_mega_edicao_detalhado(
        md_curto,
        idioma="pt",
        compactar=lambda txt, _p: chamadas.append(txt) or txt,
        limite_bytes=30000,
    )
    assert info_curto["acionada"] is False
    assert chamadas == []
    assert out_curto == md_curto

    # 2) Acima do limite: rejeita se perder número (2028), se apagar ### ou se virar roteiro de podcast
    for ruim in [
        "## Grande Matéria de Cinema\n\nEm 17 de dezembro de 2026, Marvel investiu US$ 250 milhões com Anthony Russo.\n\n### Bastidores da produção\n\nRobert Downey Jr. e Pedro Pascal gravaram 42 dias em Londres." + (" Detalhes extras." * 18),
        "## Grande Matéria de Cinema\n\nEm 17 de dezembro de 2026, Marvel investiu US$ 250 milhões com Anthony Russo, Robert Downey Jr. e Pedro Pascal em 42 dias em Londres para 2028." + (" Detalhes extras." * 18),
        "## Grande Matéria de Cinema\n\nApresentador: Galera, em 17 de dezembro de 2026 a Marvel gastou US$ 250 milhões com Anthony Russo!\n\n### Bastidores da produção\n\nRobert Downey Jr. e Pedro Pascal gravaram 42 dias em Londres para 2028." + (" Detalhes extras." * 18),
    ]:
        out_rej, info_rej = compactar_mega_edicao_detalhado(
            md_curto,
            idioma="pt",
            compactar=lambda _t, _p, r=ruim: r,
            limite_bytes=1000,
            min_chars_secao=1000,
        )
        assert info_rej["acionada"] is False
        assert out_rej == md_curto

    # 3) Resposta jornalística enxuta com 100% dos números, entidades e ### -> aceita preservando contagem de notícias!
    boa = (
        "## Grande Matéria de Cinema\n\n"
        "Em 17 de dezembro de 2026, a Marvel investiu US$ 250 milhões no projeto comandado por Anthony Russo, "
        "mantendo foco na produção cinematográfica e na estratégia de estreia internacional do estúdio.\n\n"
        "### Bastidores da produção\n\n"
        "Robert Downey Jr. e Pedro Pascal gravaram durante 42 dias em Londres para o projeto com sequência "
        "prevista para 2028, consolidando o cronograma oficial da produtora."
    )
    out_ok, info_ok = compactar_mega_edicao_detalhado(
        md_curto,
        idioma="pt",
        compactar=lambda _t, _p: boa,
        limite_bytes=1000,
        min_chars_secao=1000,
    )
    assert info_ok["acionada"] is True
    assert info_ok["secoes_compactadas"] == ["Grande Matéria de Cinema"]
    assert info_ok["bytes_depois"] < info_ok["bytes_antes"]
    assert contar_noticias(out_ok) == contar_noticias(md_curto)
    assert "### Bastidores da produção" in out_ok
    assert "2028" in out_ok and "250" in out_ok and "42" in out_ok

    # 4) Compactação em lote (6 seções -> 2 chamadas em lote de 3-4 seções + fallback individual se precisar)
    secs_lote = []
    compactados_lote = {}
    for k in range(1, 7):
        tit = f"Produção Número {k}"
        num_a = 100 + k
        secs_lote.append(
            f"## {tit}\n\n"
            f"Em 2026, o estúdio Alpha investiu US$ {num_a} milhões no longa {tit}. " + ("Contexto de SEO repetitivo e verboso. " * 25)
        )
        compactados_lote[tit] = f"## {tit}\n\nEm 2026, o estúdio Alpha investiu US$ {num_a} milhões no longa {tit}. " + ("Resumo enxuto direto ao ponto. " * 9)

    md_mega = "# 8 de dezembro de 2026\n\n" + "\n\n".join(secs_lote)
    chamadas_lote = []

    def mock_compactar_lote(payload, _prompt):
        chamadas_lote.append(payload)
        blocos_out = []
        for idx_s in range(1, 5):
            import re as _re
            m_t = _re.search(rf"<<<SECAO_{idx_s}>>>\s*\n## ([^\n]+)", payload)
            if m_t:
                t_nome = m_t.group(1).strip()
                blocos_out.append(f"<<<SECAO_{idx_s}>>>\n{compactados_lote[t_nome]}")
        return "\n\n".join(blocos_out)

    out_lote, info_lote = compactar_mega_edicao_detalhado(
        md_mega,
        idioma="pt",
        compactar=mock_compactar_lote,
        limite_bytes=1000,
        min_chars_secao=400,
        max_secoes=8,
        tamanho_lote=4,
    )
    assert info_lote["acionada"] is True
    assert info_lote["chamadas_ia"] == 2  # 6 seções resolvidas em apenas 2 chamadas (4 + 2)
    assert len(info_lote["secoes_compactadas"]) == 6
    assert "US$ 106 milhões" in out_lote


def test_config_json_sincronizado_com_descarte_audiencia_e_dica_entretenimento():
    cfg = json.loads(Path("config.json").read_text(encoding="utf-8"))
    dica_tn = cfg["dicas_por_prefixo"]["the news"]
    assert "Descarte integralmente" in dica_tn
    assert "Esquerda/Direita/Imparcial" in dica_tn
    assert "Voz dos Ouvintes" in dica_tn and "Enquete do Dia" in dica_tn
    assert "Datafolha" in dica_tn
    dica_ent = cfg["dicas_por_prefixo"]["notícias de entretenimento"]
    assert "Universo DC" in dica_ent
    assert "prosa jornalística" in dica_ent


def test_deduplicar_fechamento_descarta_fechamento_diario_conflitante_preservando_contexto():
    md = (
        "# 3 de dezembro de 2026\n\n"
        "## Fechamento de Mercado\n\n"
        "- **Ibovespa:** fechou aos 172.625,31 pontos, com queda de 1,15% no dia (+7,14% no acumulado do ano).\n"
        "- **S&P 500:** 7.401,26 (-0,04% no dia; +8,12% no ano).\n"
        "- **NASDAQ:** 24.689,01 (-0,45% no dia; +6,23% no ano).\n"
        "- **Magazine Luiza:** -11,13% (R$ 10,70).\n\n"
        "## Fechamento de Mercado\n\n"
        "- **Ibovespa:** caiu 1,15%, aos 125.480 pontos. Em apenas dois pregões, o índice já devolveu metade dos ganhos de novembro.\n"
        "- **S&P 500:** fechou estável (0,00%).\n"
        "- **Nasdaq:** caiu 0,45%. O movimento foi influenciado pela Nvidia após depoimento no Congresso.\n"
        "- **Magazine Luiza:** recuou 11,13%.\n\n"
        "## Entre erros e muitos acertos\n\n"
        "Texto sobre Buffett.\n\n"
        "### Em alta\n\n"
        "- **GitLab:** subiu 12,91%, com recorde de contratos.\n\n"
        "### Em baixa\n\n"
        "- **Ford:** caiu 6,86% após anúncio de encerrar fábrica na Alemanha.\n"
    )
    out = sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    assert "172.625,31" in out
    assert "125.480" not in out
    assert "Em apenas dois pregões" in out
    assert "influenciado pela Nvidia" in out
    assert "fechou estável (0,00%)" not in out
    assert "recuou 11,13%" not in out
    assert out.index("### Em alta") < out.index("## Entre erros e muitos acertos")
    assert out.index("### Em baixa") < out.index("## Entre erros e muitos acertos")


def test_prompts_pt_nao_vazam_linha_1_e_prompt_en_trava_anti_palestra():
    from espelho_magico.prompt_renderer import (
        renderizar_prompt_programa,
        renderizar_todos_programas,
    )

    for nome, txt in renderizar_todos_programas().items():
        assert len(txt) <= 4500, f"{nome} excedeu 4500 chars"
        assert "da linha 1 (#)" not in txt
        assert "edição [nº], [dia da semana], [data]" in txt
        assert "{" not in txt and "}" not in txt

    txt_en = renderizar_prompt_programa("The Out of Order Dispatch")
    assert len(txt_en) <= 4500
    assert "{" not in txt_en and "}" not in txt_en
    assert 'Never say "deep dive", "sources", "stack", "our mission"' in txt_en
    assert "zero 20s+ monologues" in txt_en
    assert "Wall Street Journal" in txt_en and "Semafor" in txt_en and "UBS" in txt_en and "Circana" in txt_en
    assert "without A/B/C/D, 1/2/3/4, or ordinals" in txt_en


def test_revisao_estrutural_protege_pensei_no_chuveiro_e_hoje_eu_aprendi():
    md = (
        "# 3 de dezembro de 2026\n\n"
        "## Pensei no chuveiro\n\n"
        "Warren Buffett já disse que paciência vale mais que pressa no mercado.\n\n"
        "## Como Warren Buffett transformou a Berkshire Hathaway em império\n\n"
        "A trajetória de seis décadas do megainvestidor à frente da Berkshire Hathaway.\n\n"
        "## Hoje eu aprendi\n\n"
        "Os primeiros computadores ocupavam salas inteiras.\n\n"
        "## Por que os novos chips da Nvidia preocupam Washington\n\n"
        "O Congresso investiga desvios de chips de inteligência artificial.\n\n"
        "## Enquete do Dia\n\nQual história marcou mais?\n\n- A\n- B\n- C\n- D\n"
    )
    ajustado, acoes, _ = auditar_estrutura_com_ia_detalhado(
        md,
        idioma="pt",
        revisar=lambda _i, _p: '{"anexar_ao_anterior": [2, 4], "remover_secoes_comerciais": [], "promover_subtitulos": []}',
    )
    assert acoes == []
    assert "## Como Warren Buffett transformou a Berkshire Hathaway em império" in ajustado
    assert "### Como Warren Buffett" not in ajustado
    assert "## Por que os novos chips da Nvidia preocupam Washington" in ajustado
    assert "### Por que os novos chips" not in ajustado


def test_paper_of_the_day_traduzido_em_pt_e_sinalizado_no_qa():
    md = (
        "# 3 de dezembro de 2026\n\n"
        "## Paper of the Day\n\n"
        "Pesquisadores avaliaram um novo modelo de previsão climática em larga escala.\n\n"
        "## Enquete do Dia\n\nVale a pena?\n\n- Sim\n- Não\n- Talvez\n- Depende\n"
    )
    qa = auditar_markdown_qa(md, nome="Alucinação Sintética #220", idioma="pt")
    assert any(a["codigo"] == "titulo_en_em_pt" for a in qa["alertas"])

    out = sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    assert "## Estudo do Dia" in out
    assert "Paper of the Day" not in out


def test_futebol_normaliza_laliga_dfb_pokal_e_clubes_abreviados_na_exibicao():
    dados = {"events": [
        {
            "links": [{"href": "https://www.espn.com/soccer/match/_/gameId/101/league/esp.1"}],
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": "2", "team": {"shortDisplayName": "Real Madrid", "name": "Real Madrid"}},
                {"homeAway": "away", "score": "1", "team": {"shortDisplayName": "Atl Madrid", "name": "Atletico Madrid"}},
            ]}],
        },
        {
            "links": [{"href": "https://www.espn.com/soccer/match/_/gameId/102/league/ger.dfb_pokal"}],
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": "3", "team": {"shortDisplayName": "Bayern Munich", "name": "Bayern Munich"}},
                {"homeAway": "away", "score": "0", "team": {"shortDisplayName": "B Leverkusen", "name": "Bayer Leverkusen"}},
            ]}],
        },
        {
            "links": [{"href": "https://www.espn.com/soccer/match/_/gameId/103/league/eng.1"}],
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": "1", "team": {"shortDisplayName": "C Palace", "name": "Crystal Palace"}},
                {"homeAway": "away", "score": "2", "team": {"shortDisplayName": "Man Utd", "name": "Manchester United"}},
            ]}],
        },
        {
            "links": [{"href": "https://www.espn.com/soccer/match/_/gameId/104/league/eng.1"}],
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": "4", "team": {"shortDisplayName": "Man City", "name": "Manchester City"}},
                {"homeAway": "away", "score": "1", "team": {"shortDisplayName": "Nottm Forest", "name": "Nottingham Forest"}},
            ]}],
        },
        {
            "links": [{"href": "https://www.espn.com/soccer/match/_/gameId/105/league/eng.1"}],
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": "0", "team": {"shortDisplayName": "Wolves", "name": "Wolverhampton Wanderers"}},
                {"homeAway": "away", "score": "2", "team": {"shortDisplayName": "Arsenal", "name": "Arsenal"}},
            ]}],
        },
    ]}
    md = futebol.formatar_resultados(dados, datetime.date(2026, 12, 2))
    assert "### La Liga" in md and "### Laliga" not in md
    assert "### Copa da Alemanha" in md and "### DFB Pokal" not in md
    assert "- Real Madrid 2 x 1 Atlético de Madrid" in md
    assert "- Bayern Munich 3 x 0 Bayer Leverkusen" in md
    assert "- Crystal Palace 1 x 2 Manchester United" in md
    assert "- Manchester City 4 x 1 Nottingham Forest" in md
    assert "- Wolverhampton 0 x 2 Arsenal" in md


def test_prompt_video_curto_nao_censura_marcas_e_trava_fidelidade_factual():
    txt = _ler_bloco_prompt("video_curto_pt_br_universal.md")
    assert len(txt) <= 5000
    assert "Sem nomes próprios" not in txt
    assert "Não dê nome à apresentadora" in txt
    assert "empresas, marcas, obras e figuras das notícias" in txt
    assert "da linha 1" in txt
    assert "máx. 105 palavras" in txt
    assert "ANTI-SHADOWBAN DE ÁUDIO" in txt
    assert "menores/crianças" in txt
    assert "segundo relatos / investigado / alegou" in txt
    # Garante ausência de palavras-gatilho que acionam safety filter no Video Overview
    for gatilho in ("investigações criminais", "crime consumado", "relógio-bomba"):
        assert gatilho not in txt.lower()


def test_reforcos_ata_133_e_pipoca_296_na_raiz():
    # 1) Remove citações parentéticas de veículos no fim de parágrafo e rótulos Opção A/B/C/D em quizzes
    md = (
        "# 3 de dezembro de 2026\n\n"
        "## Alerta global sobre criptografia quântica\n\n"
        "Gigantes da tecnologia emitiram alerta urgente contra ataques quânticos. (The Guardian)\n\n"
        "## Investimento em startups brasileiras de IA\n\n"
        "Startups captaram US$ 449 milhões em 2026. (Exame)\n\n"
        "## Leilão de baterias\n\n"
        "O Brasil contratou 2,17 GW com R$ 14,9 bilhões em investimentos. (NeoFeed)\n\n"
        "## Curiosidade do Dia\n\n"
        "Qual frase NÃO foi dita por Warren Buffett?\n\n"
        "- **Opção A:** Primeira frase.\n"
        "- **Opção B:** Segunda frase.\n"
        "- **Opção C:** Terceira frase.\n"
        "- **Opção D:** Quarta frase.\n\n"
        "**Resposta:** A frase da **Opção D** é a falsa.\n\n"
        "## Voz dos Ouvintes\n\n"
        "[Descrição da Imagem: Gráfico de barras mostrando o resultado parcial da enquete.]\n\n"
        "- **Elogio de ouvinte que votou Imparcial:** \"Excelente equilíbrio.\"\n\n"
        "## Enquete do Dia\n\nPergunta?\n\n- A\n- B\n- C\n- D\n"
    )
    qa_antes = auditar_markdown_qa(md, nome="Ata de Reunião #133", idioma="pt")
    codigos_antes = {a["codigo"] for a in qa_antes["alertas"]}
    assert "citacao_veiculo_parentese" in codigos_antes
    assert "audiencia_newsletter_residual" in codigos_antes

    limpo = sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    limpo, _ = reorganizar_bloco_final(limpo, idioma="pt")
    assert "(The Guardian)" not in limpo
    assert "(Exame)" not in limpo
    assert "(NeoFeed)" not in limpo
    assert "Opção A" not in limpo and "Opção D" not in limpo
    assert "A quarta frase é a falsa." in limpo
    assert "[Descrição da Imagem:" not in limpo
    assert "Excelente equilíbrio." not in limpo
    assert "Voz dos Ouvintes" not in limpo

    # 1b) Remove [Descrição da Imagem: ...] decorativa ('Fotografia...') ou citando portal ('Sherwood Media')
    md_img = (
        "# 3 de dezembro de 2026\n\n"
        "## Confusão ortográfica\n\n"
        "Buscas dispararam.\n\n"
        "[Descrição da Imagem: Gráfico comparativo da Sherwood Media mostrando picos de busca.]\n\n"
        "[Descrição da Imagem: Fotografia colorida mostra um iPhone 16e sendo segurado em uma mão.]\n\n"
        "[Descrição da Imagem: Gráfico detalhado de vendas de veículos elétricos]\n"
    )
    limpo_img = sanitizar_markdown_final(md_img, consolidar=False, idioma="pt")
    assert "Confusão ortográfica" in limpo_img
    assert "Buscas dispararam." in limpo_img
    assert "Sherwood Media" not in limpo_img
    assert "Fotografia colorida" not in limpo_img
    assert "[Descrição da Imagem:" not in limpo_img
    assert "Gráfico detalhado de vendas de veículos elétricos" not in limpo_img

    # 2) Revisão estrutural bloqueia Microsoft <- Berkshire, Berkshire <- Curiosidade e Giro <- Confusão narrativa
    md_estrut = (
        "# 3 de dezembro de 2026\n\n"
        "## Impacto Financeiro na Microsoft\n\n"
        "A Microsoft pode perder até US$ 500 milhões após queda de quase 24 horas no Outlook em novembro.\n\n"
        "## O retorno da Berkshire Hathaway\n\n"
        "Warren Buffett transformou a Berkshire Hathaway de tecelagem falida em conglomerado global.\n\n"
        "## Curiosidade do Dia\n\n"
        "Warren Buffett bebia cinco latas de Coca-Cola por dia.\n\n"
        "## Giro de Notícias\n\n"
        "- **Amazon:** Fechou acordo de 120 lançamentos com a Blue Origin.\n"
        "- **Dolly:** Pediu recuperação extrajudicial de R$ 88 milhões.\n\n"
        "## Confusão ortográfica após morte de Warren Buffett\n\n"
        "As buscas no Google pela palavra buffet dispararam logo após a morte do megainvestidor Warren Buffett, "
        "repetindo o fenômeno que aconteceu após a morte do cantor Jimmy Buffett.\n\n"
        "## Enquete do Dia\n\nQual é melhor?\n\n- A\n- B\n- C\n- D\n"
    )
    ajustado, acoes, _ = auditar_estrutura_com_ia_detalhado(
        md_estrut,
        idioma="pt",
        revisar=lambda _i, _p: '{"anexar_ao_anterior": [2, 3, 5], "remover_secoes_comerciais": [], "promover_subtitulos": []}',
    )
    assert acoes == []
    assert "## O retorno da Berkshire Hathaway" in ajustado
    assert "## Curiosidade do Dia" in ajustado
    assert "## Confusão ortográfica após morte de Warren Buffett" in ajustado

    # 3) Consolidação não funde dois filmes distintos só porque ambos citam Rotten Tomatoes / aprovação da crítica
    md_rotten = (
        "# 3 de dezembro de 2026\n\n"
        "## Noite Ainda Mais Infeliz amarga baixa aprovação da crítica\n\n"
        "Sequência natalina com David Harbour recebeu 47% de aprovação da crítica no Rotten Tomatoes.\n\n"
        "## Orgulho e Preconceito da Netflix estreia com aprovação positiva da crítica\n\n"
        "Minissérie estrelada por Emma Corrin recebeu avaliação positiva da crítica no Rotten Tomatoes.\n"
    )
    cons, info_r = consolidar_secoes_mesmo_assunto_detalhado(md_rotten)
    assert info_r["secoes_concatenadas"] == []
    assert "## Orgulho e Preconceito da Netflix" in cons




