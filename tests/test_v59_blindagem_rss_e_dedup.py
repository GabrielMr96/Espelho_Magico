"""Testes offline de regressão para a blindagem v5.9 (triagem RSS, dedup intra-giro e anti-clickbait)."""
from espelho_magico import consolidacao, validacao, web_sources


def test_v59_dedup_bullets_internos_giro_e_cluster_bilingue_rss():
    # 1) Deduplicação bullet-vs-bullet intra-giro (Character.AI + Coreia do Sul) sem misturar iOS/Mac Mini distintos.
    md = (
        "# 15 de dezembro de 2026\n\n"
        "## Giro Rápido\n\n"
        "### Apple e Microsoft\n\n"
        "- A Apple liberou o iOS 27.3 e o macOS 27.3 integrando a Apple Intelligence ao aplicativo Saúde.\n"
        "- A versão iOS 27.3 reintroduziu um bug no iCloud Private Relay que expõe o endereço IP real.\n\n"
        "### Negócios e Governos\n\n"
        "- Após processo de falência, a empresa Smirks and Pangs comprou a plataforma Character.AI por US$ 24,7 milhões, adquirindo chats e dados de usuários maiores de 18 anos.\n"
        "- A aquisição da Character.AI pela Smirks and Pangs por US$ 24,7 milhões equivale a cerca de R$ 143 milhões de reais, prevendo a transferência de dados mas excluindo contas de menores de 18 anos.\n"
        "- O governo da Coreia do Sul lançou o programa \"IA para Todos\", oferecendo agentes de IA gratuitos desenvolvidos localmente para 52 milhões de cidadãos para reduzir a dependência de serviços estrangeiros.\n"
        "- O programa sul-coreano conta com 51 empresas para oferecer agentes de IA gratuitos à população, visando reduzir a dependência de tecnologias estrangeiras como o ChatGPT.\n"
    )
    dups = validacao.detectar_bullets_duplicados_giro(md)
    assert len(dups) == 2

    qa = validacao.auditar_markdown_qa(md, nome="Hackeando o Problema #232", idioma="pt", programa="Hackeando o Problema")
    cods = {a["codigo"]: a["nivel"] for a in qa["alertas"]}
    assert cods.get("bullet_duplicado_giro") == "erro"

    limpo = consolidacao.deduplicar_bullets_internos_giro(md)
    assert limpo.count("Character.AI") == 1
    assert "24,7 milhões" in limpo
    assert "R$ 143" in limpo
    assert limpo.count("agentes de IA gratuitos") == 1
    assert "52 milhões" in limpo
    assert "51 empresas" in limpo
    # Itens distintos da Apple sobre o iOS 27.3 não podem ser mesclados entre si.
    assert "Apple Intelligence ao aplicativo Saúde" in limpo
    assert "bug no iCloud Private Relay" in limpo
    assert validacao.detectar_bullets_duplicados_giro(limpo) == []

    # 2) Clusterização pré-LLM bilíngue unindo feed EN ('$24.7M') e PT ('US$ 24,7 milhões')
    itens_rss = [
        {
            "titulo": "Smirks and Pangs acquires Character.AI in $24.7M bankruptcy deal",
            "url": "https://tech-en.example/characterai",
            "conteudo_html": "<p>Smirks and Pangs bought Character.AI assets for $24.7M excluding minors.</p>",
        },
        {
            "titulo": "Compra da plataforma de chatbots sai por US$ 24,7 milhões após falência",
            "url": "https://tech-pt.example/smirks",
            "conteudo_html": "<p>A empresa Smirks and Pangs adquiriu a Character.AI por US$ 24,7 milhões.</p>",
        },
    ]
    agrupados, stats = web_sources.clusterizar_eventos_por_recencia(itens_rss)
    assert len(agrupados) == 1
    assert agrupados[0]["fontes_agrupadas"] == 2
    assert stats["clusters_com_multiplos"] == 1


def test_v59_remove_paragrafo_final_redundante_na_mesma_secao():
    md = (
        "# 15 de dezembro de 2026\n\n"
        "## Brisanet vence leilão para expandir 4G em 103 localidades do interior\n\n"
        "Um total de 151 localidades do interior do Brasil receberão cobertura móvel 4G ou 5G até 30 de julho de 2027, antecipando em cerca de três anos os prazos estabelecidos em leilões anteriores do Gired/EAD.\n\n"
        "A Brisanet foi a principal vencedora do certame, arrematando 103 das 164 localidades ofertadas com foco em vilarejos, assentamentos e aldeias indígenas.\n\n"
        "A Brisanet venceu o leilão realizado pela EAD (Seja Digital) para expandir a cobertura 4G em localidades do interior e antecipar prazos dos leilões anteriores até julho do próximo ano.\n\n"
        "## Cade processa Meta por restrição a IAs no WhatsApp\n\n"
        "O Conselho Administrativo de Defesa Econômica instaurou processo administrativo contra a Meta após indícios de favorecimento ao Meta AI na API do WhatsApp Business.\n\n"
        "A Meta contesta a intervenção, alegando que a infraestrutura não foi desenhada para chatbots terceiros e recorreu contra a multa diária de R$ 250 mil.\n"
    )
    achados = validacao.detectar_paragrafos_redundantes_secao(md)
    assert achados == ["Brisanet vence leilão para expandir 4G em 103 localidades do interior"]

    limpo = consolidacao.remover_paragrafos_redundantes_secao(md)
    assert "A Brisanet venceu o leilão realizado pela EAD" not in limpo
    assert "arrematando 103 das 164 localidades ofertadas" in limpo
    # Seção legítima do Cade com posicionamento distinto na cauda permanece intacta.
    assert "A Meta contesta a intervenção" in limpo
    assert validacao.detectar_paragrafos_redundantes_secao(limpo) == []


def test_v59_bloqueio_escopo_cinema_em_games_e_esporte_em_pipoca():
    bloq_filme, mot_filme = web_sources.eh_fora_de_escopo_programa(
        titulo="O Senhor dos Anéis: A Caçada por Gollum ganha primeiro teaser trailer nos cinemas",
        url="https://br.ign.com/the-lord-of-the-rings-the-hunt-for-gollum/movies/teaser",
        corpo="<p>O teaser trailer do filme revelou versões mais jovens de Aragorn e Gandalf no elenco oficial.</p>",
        programa="Controle Quebrado",
    )
    assert bloq_filme is True
    assert mot_filme == "fora_escopo_cinema_anime_controle_quebrado"

    bloq_game, _ = web_sources.eh_fora_de_escopo_programa(
        titulo="Metroid Ravenous ganha Direct em janeiro no Nintendo Switch 2",
        url="https://br.ign.com/metroid/games/direct",
        corpo="<p>Novo trailer de gameplay do console Nintendo Switch 2 detalha fases do jogo.</p>",
        programa="Controle Quebrado",
    )
    assert bloq_game is False

    bloq_esp, mot_esp = web_sources.eh_fora_de_escopo_programa(
        titulo="Los Angeles Lakers processa Charter Communications por transmissão dos jogos da NBA",
        url="https://variety.com/2026/sports/lakers-charter-nba",
        corpo="<p>O time acusa a operadora de não pagar taxas de licenciamento para exibir partidas.</p>",
        programa="Pipoca Vencida",
    )
    assert bloq_esp is True
    assert mot_esp == "fora_escopo_esporte_pipoca"

    bloq_doc, _ = web_sources.eh_fora_de_escopo_programa(
        titulo="HBO anuncia série documental sobre bastidores da NBA com estreia nos cinemas e streaming",
        url="https://variety.com/2026/tv/hbo-nba-documentario",
        corpo="<p>O documentário em quatro episódios estreia na HBO em 2027.</p>",
        programa="Pipoca Vencida",
    )
    assert bloq_doc is False


def test_v59_anti_clickbait_lista_vazia_bullet_oco_e_ingles_solto():
    md = (
        "# 15 de dezembro de 2026\n\n"
        "## JBL lança linha Cove no Brasil\n\n"
        "- **JBL Cove M1:** 110 W RMS com AI Sound Boost para adjustment de graves.\n\n"
        "### GTA 6: Expectativas da comunidade\n\n"
        "Fãs listaram 13 melhorias consideradas essenciais para o próximo jogo, mas sem citar mudanças.\n\n"
        "## Lançamentos de estratégia no Steam\n\n"
        "Um novo jogo de estratégia, ainda não nomeado mas descrito como um título de verdade, chega ao acesso antecipado do Steam.\n\n"
        "## Giro Rápido\n\n"
        "- **Oscar 2027:** O editor do The Hollywood Reporter, Scott Feinberg, atualizou suas previsões para todas as 24 categorias da premiação.\n"
        "- **Como Treinar o Seu Dragão 2:** A Universal antecipou a estreia para 21 de maio de 2027.\n"
    )
    vaz = validacao._detectar_vazamento_ingles_pt(md)
    assert "adjustment" in vaz

    bullets_ocos = validacao.detectar_bullets_ocos(md)
    assert len(bullets_ocos) == 1
    assert "Oscar 2027" in bullets_ocos[0]

    cb = validacao.detectar_secoes_clickbait_e_listas_vazias(md)
    assert "GTA 6: Expectativas da comunidade" in cb
    assert "Lançamentos de estratégia no Steam" in cb

    limpo = consolidacao.sanitizar_markdown_final(md, consolidar=True, idioma="pt")
    assert "ainda não nomeado" not in limpo
    assert "13 melhorias" not in limpo
    assert "atualizou suas previsões" not in limpo
    assert "Como Treinar o Seu Dragão 2" in limpo
