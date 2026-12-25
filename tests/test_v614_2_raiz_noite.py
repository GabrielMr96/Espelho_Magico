# -*- coding: utf-8 -*-
"""Testes offline do hotfix estrutural v6.14.2 (noite 22/12/2026)."""

from pathlib import Path
from types import SimpleNamespace

from espelho_magico.consolidacao import (
    aplicar_aliases_titulos_ptbr,
    deduplicar_giros_contra_manchetes,
    limpar_atribuicao_portais_vetados,
    normalizar_decimais_ptbr,
    proteger_asteriscos_internos_markdown,
    sanear_termos_banidos_prosa,
)
from espelho_magico.memoria_editorial import (
    deduplicar_contra_ultimos_episodios,
    eh_requentamento_memoria_recente,
    indexar_markdown_memoria,
)
from espelho_magico.pipeline import arbitrar_conflitos_rss_ptbr
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import detectar_requentamento_edicao_recente
from espelho_magico.web_sources import eh_artigo_evergreen_sem_gancho

ROOT = Path(__file__).resolve().parent.parent


def test_versao_e_orcamento_prompt_extracao():
    assert VERSAO_ORQUESTRADOR.startswith(("v6.1", "v7."))
    txt = (ROOT / "espelho_magico" / "prompts" / "espelho_magico.md").read_text(encoding="utf-8")
    assert len(txt) <= 12000
    assert "lançamento conjunto" in txt.lower()


def test_sanear_termos_banidos_prosa_plurais_e_mitigar():
    texto = (
        "## Análise\n\n"
        "As mecânicas inéditas ajudaram a mitigar riscos, enquanto a equipe mitigou o problema "
        "sem detalhar a mitigação nos ecossistemas e em cada bastidor.\n"
        'O diretor declarou: "preservamos as mecânicas para mitigar o erro".\n'
    )
    limpo = sanear_termos_banidos_prosa(texto, idioma="pt")
    assert "dinâmicas inéditas" in limpo
    assert "reduzir riscos" in limpo
    assert "conteve o problema" in limpo
    assert "redução nos ambientes" in limpo
    assert "articulação interna" in limpo
    # Citação direta permanece literal.
    assert '"preservamos as mecânicas para mitigar o erro"' in limpo
    # Isolamento EN intacto.
    assert sanear_termos_banidos_prosa(texto, idioma="en") == texto


def test_normalizar_decimais_ptbr_cvss_e_protecoes():
    texto = (
        "A falha recebeu pontuação de gravidade CVSS de 7.0 e CVSS de 9.8, além de nota 8.5.\n"
        "Na especificação CVSS 3.1, a versão 1.1.26110.10 e o patch 3.0.6 em v6.14.2 não mudam.\n"
        "Site oficial exemplo.com e data 22/12/2026.\n"
    )
    limpo = normalizar_decimais_ptbr(texto, idioma="pt")
    assert "CVSS de 7,0" in limpo
    assert "CVSS de 9,8" in limpo
    assert "nota 8,5" in limpo
    assert "CVSS 3.1" in limpo
    assert "1.1.26110.10" in limpo
    assert "3.0.6" in limpo
    assert "v6.14.2" in limpo
    assert "exemplo.com" in limpo
    assert "22/12/2026" in limpo
    assert normalizar_decimais_ptbr(texto, idioma="en") == texto


def test_detectar_requentamento_respeita_callback_com_identificador_inedito(tmp_path):
    db = tmp_path / "mem.db"
    antigo = (
        "# Hackeando o Problema #237 — segunda-feira, 21 de dezembro de 2026\n\n"
        "## Ivanti suspende serviços de nuvem após ataque com credenciais roubadas\n\n"
        "A Ivanti interrompeu seu serviço de nuvem após invasores acessarem credenciais compartilhadas por clientes.\n"
    )
    indexar_markdown_memoria(
        antigo, nome_arquivo="Hackeando o Problema #237.md",
        programa="Hackeando o Problema", edicao=237, data_iso="2026-12-21", caminho_db=db,
    )
    # Com Contexto anterior + Storm-3429 e Microsoft inéditos -> sem falso positivo.
    novo_com_fato = (
        "# Hackeando o Problema #238 — terça-feira, 22 de dezembro de 2026\n\n"
        "## Microsoft detecta campanha Storm-3429 com auxílio de IA contra credenciais da Ivanti\n\n"
        "> *Contexto anterior (Hackeando o Problema #237, 21/12/2026): A Ivanti interrompeu seu serviço de nuvem.*\n\n"
        "A Microsoft revelou a campanha Storm-3429 mirando credenciais da Ivanti em locatários do Entra ID.\n"
    )
    assert detectar_requentamento_edicao_recente(
        novo_com_fato, programa="Hackeando o Problema", nome="Hackeando o Problema #238.md", caminho_db=db
    ) == []

    # Cópia sem fato inédito -> continua sinalizando requentamento.
    novo_copia = (
        "# Hackeando o Problema #238 — terça-feira, 22 de dezembro de 2026\n\n"
        "## Ivanti suspende serviços de nuvem após ataque com credenciais roubadas\n\n"
        "> *Contexto anterior (Hackeando o Problema #237, 21/12/2026): A Ivanti interrompeu seu serviço de nuvem.*\n\n"
        "A Ivanti interrompeu seu serviço de nuvem após invasores acessarem credenciais compartilhadas por clientes.\n"
    )
    achados = detectar_requentamento_edicao_recente(
        novo_copia, programa="Hackeando o Problema", nome="Hackeando o Problema #238.md", caminho_db=db
    )
    assert len(achados) >= 1


def test_eh_requentamento_giro_single_entity_sony(tmp_path):
    db = tmp_path / "mem.db"
    md_314 = (
        "# Controle Quebrado #314 — segunda-feira, 21 de dezembro de 2026\n\n"
        "## Sony é desobrigada de repassar reembolsos de tarifas a consumidores\n\n"
        "Um juiz federal dos Estados Unidos decidiu que a Sony não precisa reembolsar clientes do PlayStation "
        "após a anulação de tarifas de importação impostas pelo governo Trump.\n"
    )
    indexar_markdown_memoria(
        md_314, nome_arquivo="Controle Quebrado #314.md",
        programa="Controle Quebrado", edicao=314, data_iso="2026-12-21", caminho_db=db,
    )
    md_315 = (
        "# Controle Quebrado #315 — terça-feira, 22 de dezembro de 2026\n\n"
        "## Giro Rápido\n\n"
        "- **Sony:** A empresa venceu um processo judicial nos Estados Unidos que exigia o reembolso de consumidores "
        "após aumentos de preços decorrentes de tarifas de importação que foram posteriormente anuladas.\n"
        "- **PlayStation:** Uma nova patente da Sony sugere um controle para o PS6 com latência negativa.\n"
    )
    limpo, info = deduplicar_contra_ultimos_episodios(
        md_315, programa="Controle Quebrado", edicao_atual=315, caminho_db=db
    )
    assert len(info["removidos"]) == 1
    assert "reembolso de consumidores" not in limpo
    assert "PS6" in limpo

    # Notícia nova real da Sony (valor/recurso inédito) não é bloqueada.
    bullet_novo = (
        "**Sony:** Recurso judicial reverte decisão e obriga empresa a pagar US$ 45 milhões em reembolsos de tarifas "
        "para consumidores nos Estados Unidos."
    )
    rep, _ = eh_requentamento_memoria_recente(
        bullet_novo,
        bullet_novo,
        [{
            "edicao": 314,
            "data_iso": "2026-12-21",
            "titulo_secao": "Sony é desobrigada de repassar reembolsos de tarifas a consumidores",
            "entidades_chave": "Sony | PlayStation Store",
            "resumo_1_linha": "Um juiz federal dos Estados Unidos decidiu que a Sony não precisa reembolsar clientes após a anulação de tarifas de importação.",
        }],
    )
    assert rep is False


def test_deduplicar_giros_poda_recaps_e_remove_giro_vazio():
    md = (
        "# Alucinação Sintética #97 — terça-feira, 22 de dezembro de 2026\n\n"
        "## Avanços da inteligência artificial em 2026\n\n"
        "A inteligência artificial evoluiu desde 2022 na tomada de decisão autônoma. "
        "Em 2027, o diferencial será o contexto acumulado e o poder de processamento.\n\n"
        "## Giro Rápido\n\n"
        "- **Evolução histórica:** A trajetória desde 2022 mostra a transição para a tomada de decisão autônoma.\n"
        "- **Vantagem competitiva:** Em 2027, o diferencial será o contexto acumulado.\n"
        "- **Capacidade computacional:** O poder de processamento consolidou-se em 2026.\n"
        "- **Novas terminologias:** O mercado discute *Memory Engineering* como próximo passo.\n"
    )
    limpo = deduplicar_giros_contra_manchetes(md)
    assert "Evolução histórica" not in limpo
    assert "Vantagem competitiva" not in limpo
    assert "Capacidade computacional" not in limpo
    assert "Novas terminologias" in limpo
    assert "### " not in limpo

    md_so_recap = (
        "# Teste #1\n\n"
        "## Avanços da inteligência artificial em 2026\n\n"
        "A inteligência artificial evoluiu desde 2022 na tomada de decisão autônoma.\n\n"
        "## Giro Rápido\n\n"
        "- **Evolução histórica:** A trajetória desde 2022 mostra a transição para decisão autônoma.\n"
    )
    limpo_vazio = deduplicar_giros_contra_manchetes(md_so_recap)
    assert "## Giro Rápido" not in limpo_vazio


def test_aliases_ptbr_asteriscos_internos_e_tmz():
    md = (
        "## Giro Rápido\n\n"
        "- **Marvel Studios:** A cena pós-créditos de *Vingadores: Doomsday* chegou às salas.\n"
        "- **Gene Jankowski:** Liderou a CBS durante o sucesso de *M*A*S*H* e *Dallas*.\n"
        "A morte foi confirmada inicialmente pelo portal TMZ, que relatou que o ator de 79 anos foi encontrado com possível suspeita de suicídio.\n"
    )
    out = aplicar_aliases_titulos_ptbr(md, idioma="pt")
    assert "*Vingadores: Doutor Destino*" in out
    assert aplicar_aliases_titulos_ptbr("*Avengers: Doomsday*", idioma="en") == "*Avengers: Doomsday*"

    out = proteger_asteriscos_internos_markdown(out)
    assert r"M\*A\*S\*H" in out
    assert "*Dallas*" in out
    # Idempotência.
    assert proteger_asteriscos_internos_markdown(out) == out

    out = limpar_atribuicao_portais_vetados(out)
    assert "portal TMZ" not in out
    assert "confirmada inicialmente, com relatos de que o ator de 79 anos" in out
    assert "possível suspeita de suicídio" in out

    # Quando o portal é protagonista no título, preserva a menção.
    md_prot = "## TMZ é processado por ex-funcionário\n\nA ação movida pelo portal TMZ, que relatou que não comenta o caso.\n"
    assert "TMZ" in limpar_atribuicao_portais_vetados(md_prot)


def test_arbitragem_enriquece_perdedor_maior_e_protege_games():
    html_ctrl = (
        "<article><p>[PRIORIDADE: DESTAQUE]</p><h2>Todos os easter eggs, personagens e inimigos no trailer de The Legend of Zelda</h2>"
        "<p>" + ("Detalhes extensos sobre personagens e easter eggs de outros jogos da série Zelda. " * 10) + "</p></article>"
        "<hr/><article><p>[PRIORIDADE: DESTAQUE]</p><h2>Nova atualização de gameplay chega para jogo indie</h2><p>Patch corrigiu bugs.</p></article>"
    )
    html_pipoca = (
        "<article><p>[PRIORIDADE: GIRO RÁPIDO]</p><h2>'The Legend of Zelda' Movie Trailer: Link and Zelda Seek Triforce</h2>"
        "<p>Curto teaser do filme live-action.</p></article>"
        "<hr/><article><p>[PRIORIDADE: DESTAQUE]</p><h2>Estreia nos cinemas lidera bilheteria mundial</h2><p>Longa arrecadou milhões.</p></article>"
    )
    cfg_ctrl = SimpleNamespace(
        chave="controle_quebrado",
        titulo_base="Controle Quebrado",
        emails=[{"origem": "rss", "conteudo_html": html_ctrl}],
    )
    cfg_pipoca = SimpleNamespace(
        chave="pipoca_vencida",
        titulo_base="Pipoca Vencida",
        emails=[{"origem": "rss", "conteudo_html": html_pipoca}],
    )
    resumo = arbitrar_conflitos_rss_ptbr([cfg_ctrl, cfg_pipoca])
    assert resumo["conflitos"] == 1
    assert resumo["enriquecidos"] == 1
    assert "[Complemento editorial]" in cfg_pipoca.emails[0]["conteudo_html"]
    assert "Todos os easter eggs" in cfg_pipoca.emails[0]["conteudo_html"]

    # Artigo puramente de games sem gancho audiovisual fica com Controle Quebrado.
    html_g1 = (
        "<article><p>[PRIORIDADE: DESTAQUE]</p><h2>Todos os easter eggs e personagens de outros jogos em Hollow Knight</h2><p>Análise de fases.</p></article>"
        "<hr/><article><p>[PRIORIDADE: DESTAQUE]</p><h2>Outro jogo de console</h2><p>Conteúdo extra.</p></article>"
    )
    html_g2 = (
        "<article><p>[PRIORIDADE: DESTAQUE]</p><h2>Easter eggs e personagens de outros jogos em Hollow Knight</h2><p>Lista de referências.</p></article>"
        "<hr/><article><p>[PRIORIDADE: DESTAQUE]</p><h2>Estreia de cinema</h2><p>Bilheteria alta.</p></article>"
    )
    c1 = SimpleNamespace(chave="controle_quebrado", titulo_base="Controle Quebrado", emails=[{"origem": "rss", "conteudo_html": html_g1}])
    c2 = SimpleNamespace(chave="pipoca_vencida", titulo_base="Pipoca Vencida", emails=[{"origem": "rss", "conteudo_html": html_g2}])
    res2 = arbitrar_conflitos_rss_ptbr([c1, c2])
    assert res2["conflitos"] == 1
    assert res2["removidos"][0]["dono"] == "Controle Quebrado"


def test_filtro_evergreen_seletivo_por_programa():
    tit = "O papel da inteligência artificial na revisão de textos e edição de imagens"
    corpo = "A inteligência artificial consolidou-se como ferramenta de apoio para estudantes e profissionais."
    assert eh_artigo_evergreen_sem_gancho(tit, corpo, programa="Hackeando o Problema")[0] is True
    assert eh_artigo_evergreen_sem_gancho(tit, corpo, programa="Boletim Fora de Ordem")[0] is True
    # Nunca bloqueia Alucinação Sintética nem Ata de Reunião.
    assert eh_artigo_evergreen_sem_gancho(tit, corpo, programa="Alucinação Sintética")[0] is False
    assert eh_artigo_evergreen_sem_gancho(tit, corpo, programa="Ata de Reunião")[0] is False
    # Com gancho noticioso concreto (CVE/data/ação), preserva mesmo em Hackeando.
    assert eh_artigo_evergreen_sem_gancho(tit, "A Apple lançou patch para CVE-2026-1234 em 22/12/2026.", programa="Hackeando o Problema")[0] is False
