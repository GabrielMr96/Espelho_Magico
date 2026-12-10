"""Testes offline de prevenção, saneamento estrutural e auto-correção cirúrgica de listas extensas."""
from pathlib import Path
import sys

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from espelho_magico import config
from espelho_magico.consolidacao import escapar_cifroes_moeda_markdown
from espelho_magico.validacao import (
    auditar_markdown_qa,
    encontrar_blocos_lista_extensa,
    reestruturar_listas_extensas_detalhado,
    sanitizar_markdown_estrutural,
    validar_bloco_lista_reescrito,
)


def _markdown_com_18_bullets():
    bullets = [
        "- **Ibovespa:** fechou em 172.236 pontos, alta de 2,22% no dia (+6,90% no ano).",
        "- **Dólar comercial:** recuou 0,85% e encerrou cotado a R$ 5,42.",
        "- **Euro:** caiu 0,40% para R$ 5,91 na sessão.",
        "- **S&P 500:** subiu 1,15% aos 6.020 pontos em Nova York.",
        "- **Nasdaq:** avançou 1,48% aos 19.340 pontos com impulso de semicondutores.",
        "- **Dow Jones:** registrou alta de 0,62% aos 44.110 pontos.",
        "- **Petrobras (PETR4):** ganhou 3,10% com barril Brent a US$ 74,50.",
        "- **Vale (VALE3):** recuou 1,20% acompanhando queda do minério na China.",
        "- **Itaú Unibanco (ITUB4):** avançou 1,85% após revisão de lucro.",
        "- **Banco do Brasil (BBAS3):** subiu 0,95% com carteira agro estável.",
        "- **WEG (WEGE3):** valorizou 2,05% depois de contrato no México.",
        "- **Embraer (EMBR3):** bateu máxima com alta de 4,30% na B3.",
        "- **Nvidia (NVDA):** subiu 2,90% para US$ 141,20 após anúncio de chips.",
        "- **Apple (AAPL):** ficou praticamente estável com +0,12% a US$ 229,40.",
        "- **Microsoft (MSFT):** avançou 0,77% para US$ 438,10.",
        "- **Ouro:** subiu 0,55% cotado a US$ 2.685,00 a onça-troy.",
        "- **Bitcoin:** avançou 3,40% negociado perto de US$ 98.500.",
        "- **DI futuro janeiro 2028:** caiu 12 pontos-base fechando a 13,45% ao ano.",
    ]
    return (
        "# 9 de dezembro de 2026\n\n"
        "## Política Monetária\n\n"
        "O Banco Central manteve o tom cauteloso na ata divulgada nesta manhã sobre os juros futuros.\n\n"
        "## Fechamento de Mercado\n\n"
        + "\n".join(bullets)
        + "\n\n## Agenda Econômica\n\n"
        "O IBGE publica amanhã às 9h00 os dados oficiais de inflação mensal."
    )


def test_sanitizar_markdown_estrutural_remove_h2_netflix_e_preserva_validas():
    md = (
        "# 9 de dezembro de 2026\n\n"
        "## Netflix\n\n\n"
        "## X-Men\n\n"
        "O estúdio confirmou o início das filmagens do novo longa previsto para 2027.\n\n"
        "### Elenco Confirmado\n\n"
        "Os principais nomes retornam para o elenco principal do filme.\n\n"
        "### Curiosidades Vazias\n\n"
        "---\n\n"
        "## Pai Só Com Subseção Vazia\n\n"
        "### Subseção Órfã\n\n"
        "## Estreias da Semana\n\n"
        "### Cinema\n\n"
        "Três produções chegam às salas nacionais nesta quinta-feira.\n\n"
        "## Seção Vazia no Fim\n\n"
        "---\n"
    )

    limpo = sanitizar_markdown_estrutural(md)

    assert "## Netflix" not in limpo
    assert "### Curiosidades Vazias" not in limpo
    assert "### Subseção Órfã" not in limpo
    assert "## Pai Só Com Subseção Vazia" not in limpo
    assert "## Seção Vazia no Fim" not in limpo
    assert "\n\n\n" not in limpo
    assert "## X-Men" in limpo
    assert "### Elenco Confirmado" in limpo
    assert "## Estreias da Semana" in limpo
    assert "### Cinema" in limpo
    assert sanitizar_markdown_estrutural(limpo) == limpo

    qa = auditar_markdown_qa(limpo, nome="Pipoca Vencida #302", idioma="pt")
    codigos = [a["codigo"] for a in qa["alertas"]]
    assert "h2_vazio" not in codigos


def test_autocorrecao_lista_18_bullets_cirurgica_e_preserva_outras_secoes():
    md = _markdown_com_18_bullets()

    qa_antes = auditar_markdown_qa(md, nome="Fechamento de Caixa #191", idioma="pt")
    assert any(a["codigo"] == "lista_longa" for a in qa_antes["alertas"])

    entradas_recebidas = []

    def mock_reestruturar(entrada, prompt):
        entradas_recebidas.append((entrada, prompt))
        return (
            "### Índices e Câmbio\n\n"
            "- **Ibovespa:** fechou em 172.236 pontos, alta de 2,22% no dia (+6,90% no ano).\n"
            "- **Dólar comercial:** recuou 0,85% e encerrou cotado a R$ 5,42.\n"
            "- **Euro:** caiu 0,40% para R$ 5,91 na sessão.\n"
            "- **DI futuro janeiro 2028:** caiu 12 pontos-base fechando a 13,45% ao ano.\n\n"
            "### Bolsas de Nova York\n\n"
            "- **S&P 500:** subiu 1,15% aos 6.020 pontos em Nova York.\n"
            "- **Nasdaq:** avançou 1,48% aos 19.340 pontos com impulso de semicondutores.\n"
            "- **Dow Jones:** registrou alta de 0,62% aos 44.110 pontos.\n\n"
            "### Ações na B3\n\n"
            "- **Petrobras (PETR4):** ganhou 3,10% com barril Brent a US$ 74,50.\n"
            "- **Vale (VALE3):** recuou 1,20% acompanhando queda do minério na China.\n"
            "- **Itaú Unibanco (ITUB4):** avançou 1,85% após revisão de lucro.\n"
            "- **Banco do Brasil (BBAS3):** subiu 0,95% com carteira agro estável.\n"
            "- **WEG (WEGE3):** valorizou 2,05% depois de contrato no México.\n"
            "- **Embraer (EMBR3):** bateu máxima com alta de 4,30% na B3.\n\n"
            "### Big Techs e Commodities\n\n"
            "- **Nvidia (NVDA):** subiu 2,90% para US$ 141,20 após anúncio de chips.\n"
            "- **Apple (AAPL):** ficou praticamente estável com +0,12% a US$ 229,40.\n"
            "- **Microsoft (MSFT):** avançou 0,77% para US$ 438,10.\n"
            "- **Ouro:** subiu 0,55% cotado a US$ 2.685,00 a onça-troy.\n"
            "- **Bitcoin:** avançou 3,40% negociado perto de US$ 98.500."
        )

    corrigido, info = reestruturar_listas_extensas_detalhado(
        md,
        idioma="pt",
        reestruturar=mock_reestruturar,
        min_bullets=10,
    )

    assert info["acionada"] is True
    assert info["blocos_detectados"] == 1
    assert info["blocos_corrigidos"] == 1
    assert info["blocos_rejeitados"] == 0
    assert info["blocos_falhos"] == 0
    assert info["chamadas_ia"] == 1
    assert len(entradas_recebidas) == 1
    # Chamada cirúrgica: não envia as outras seções no payload
    assert "Política Monetária" not in entradas_recebidas[0][0]
    assert "Agenda Econômica" not in entradas_recebidas[0][0]
    assert "Seção: Fechamento de Mercado" in entradas_recebidas[0][0]

    # Seções vizinhas preservadas intactas
    assert "## Política Monetária\n\nO Banco Central manteve o tom cauteloso na ata divulgada nesta manhã sobre os juros futuros." in corrigido
    assert "## Agenda Econômica\n\nO IBGE publica amanhã às 9h00 os dados oficiais de inflação mensal." in corrigido
    assert "172.236" in corrigido and "2,22%" in corrigido and "US$ 98.500" in corrigido

    final = escapar_cifroes_moeda_markdown(sanitizar_markdown_estrutural(corrigido))
    qa_depois = auditar_markdown_qa(final, nome="Fechamento de Caixa #191", idioma="pt")
    assert not any(a["codigo"] == "lista_longa" for a in qa_depois["alertas"])


def test_autocorrecao_fallback_seguro_erro_e_queda_numeros_ou_entidades():
    md = _markdown_com_18_bullets()

    # 1) Erro na chamada IA: fail-open mantendo bloco original
    def mock_erro(_entrada, _prompt):
        raise RuntimeError("429 RESOURCE_EXHAUSTED")

    res_erro, info_erro = reestruturar_listas_extensas_detalhado(md, idioma="pt", reestruturar=mock_erro, min_bullets=10)
    assert res_erro == md
    assert info_erro["acionada"] is False
    assert info_erro["blocos_falhos"] == 1
    assert any(a["codigo"] == "lista_longa" for a in auditar_markdown_qa(res_erro, nome="Fechamento")["alertas"])

    # 2) Reescrita derruba número (172.236 -> 172 mil ou omitido) -> rejeitada pelo gate
    def mock_drop_num(entrada, _prompt):
        # Mantém tamanho semelhante com subgrupos, mas apaga 172.236 e altera 2,22%
        linhas = [l for l in entrada.splitlines() if l.startswith("- ")]
        linhas[0] = "- **Ibovespa:** fechou em forte alta no dia e no acumulado do ano."
        out = []
        for idx in range(0, len(linhas), 5):
            out.append(f"### Bloco {idx // 5 + 1}\n\n" + "\n".join(linhas[idx:idx + 5]))
        return "\n\n".join(out)

    res_num, info_num = reestruturar_listas_extensas_detalhado(md, idioma="pt", reestruturar=mock_drop_num, min_bullets=10)
    assert res_num == md
    assert info_num["acionada"] is False
    assert info_num["blocos_rejeitados"] == 1
    assert any(a["codigo"] == "lista_longa" for a in auditar_markdown_qa(res_num, nome="Fechamento")["alertas"])

    # 3) Validador rejeita diretamente lista ainda longa (> 6 bullets) e tabela inventada
    blocos = encontrar_blocos_lista_extensa(md, min_bullets=10)
    assert len(blocos) == 1
    bloco_orig = blocos[0]["bloco"]
    assert validar_bloco_lista_reescrito(bloco_orig, bloco_orig, titulo_h2="Fechamento de Mercado") is None
    tabela_falsa = "| Ativo | Valor |\n| --- | --- |\n| Ibovespa | 172.236 |\n" + bloco_orig
    assert validar_bloco_lista_reescrito(bloco_orig, tabela_falsa, titulo_h2="Fechamento de Mercado") is None


def test_prompts_extracao_e_unificacao_proibem_lista_acima_de_6_bullets():
    pt_txt = (config.PROMPTS_DIR / "espelho_magico.md").read_text(encoding="utf-8")
    en_txt = (config.PROMPTS_DIR / "espelho_magico_en.md").read_text(encoding="utf-8")
    unif_txt = (config.PROMPTS_DIR / "unificacao.md").read_text(encoding="utf-8")

    assert len(pt_txt) <= 12000
    assert len(en_txt) <= 8000

    assert "mais de 6 bullets seguidos" in pt_txt
    assert "###" in pt_txt and "4–5 bullets" in pt_txt
    assert "more than 6 consecutive bullets" in en_txt
    assert "4–5 bullets" in en_txt
    assert "mais de 6 bullets seguidos" in unif_txt


def test_qa_detecta_vazamento_ingles_em_pt_sem_falso_positivo_em_titulos():
    md_vazado = (
        "# Boletim Fora de Ordem #345 — 10 de dezembro de 2026\n\n"
        "## Polícia Federal aponta novos indícios\n\n"
        "Segundo relatório citado pelo The New York Times durante a cobertura do The Game Awards "
        "e de Onimusha: Way of the Sword, a obra Lord of the Rings inspirou o modelo citado como \"in the dark\".\n\n"
        "Agora, the material deve seguir para a Procuradoria-Geral da República, onde haverá nova disputa in the mercado.\n\n"
        "Fontes como the news já haviam antecipado a apuração sem falhas.\n"
    )
    qa_pt = auditar_markdown_qa(md_vazado, nome="Boletim Fora de Ordem #345", idioma="pt")
    alertas_en = [a for a in qa_pt["alertas"] if a["codigo"] == "vazamento_ingles_pt"]
    assert len(alertas_en) == 1
    assert "the material" in alertas_en[0]["msg"]
    assert "in the mercado" in alertas_en[0]["msg"]
    assert "New York Times" not in alertas_en[0]["msg"]
    assert "Game Awards" not in alertas_en[0]["msg"]
    assert "Lord of the" not in alertas_en[0]["msg"]
    assert "the news" not in alertas_en[0]["msg"]

    # Mesmo texto com idioma="en" não dispara vazamento_ingles_pt
    qa_en = auditar_markdown_qa(md_vazado, nome="The Out of Order Dispatch #92", idioma="en")
    assert not any(a["codigo"] == "vazamento_ingles_pt" for a in qa_en["alertas"])

    # Texto limpo apenas com títulos em inglês (sem prosa vazada) tem 0 alertas vazamento_ingles_pt
    md_limpo = (
        "# Boletim #346 — 10 de dezembro de 2026\n\n"
        "## Cobertura Internacional\n\n"
        "O jornal The New York Times e a equipe do The Game Awards publicaram dados completos sobre The Last of Us.\n"
    )
    qa_limpo = auditar_markdown_qa(md_limpo, nome="Boletim #346", idioma="pt")
    assert not any(a["codigo"] == "vazamento_ingles_pt" for a in qa_limpo["alertas"])
