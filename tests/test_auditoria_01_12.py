"""Testes de regressão da auditoria 01/12/2026 e das novas trilhas (curadoria, TTS, copys, telemetria e QA)."""
import datetime
import io
from pathlib import Path

from rich.console import Console

import orquestrador
from espelho_magico.consolidacao import (
    condensar_catalogos_mensais_detalhado,
    consolidar_secoes_mesmo_assunto_detalhado,
    deduplicar_secoes,
    extrair_data_de_texto,
    remover_secoes_vazias,
    sanitizar_markdown_final,
)
from espelho_magico.copy_generator import (
    carregar_prompt_copy,
    limpar_saida_copy,
    salvar_copys_edicao,
)
from espelho_magico.pipeline import ResultadoGrupo
from espelho_magico.telemetry import carregar_metricas, painel_metricas, registrar_metrica
from espelho_magico.ui import dica_notebooklm, tabela_auditoria_qa
from espelho_magico.validacao import (
    aplicar_dupla_verificacao,
    auditar_estrutura_com_ia_detalhado,
    auditar_markdown_qa,
    remover_ruido_residual,
    reorganizar_bloco_final,
)


def _render_rich(obj, width=180):
    buf = io.StringIO()
    Console(file=buf, force_terminal=False, width=width).print(obj)
    return buf.getvalue()


def test_prompts_notebooklm_respeitam_limite_5000_chars():
    pasta = Path(__file__).resolve().parent.parent / "prompts_notebooklm"
    obrigatorios = [
        "podcast_pt_br_universal.md",
        "cluster_hard_news_economia.md",
        "cluster_entretenimento_esporte.md",
        "cluster_tech_trabalho_saude.md",
        "podcast_en_the_out_of_order_dispatch.md",
        "video_curto_pt_br_universal.md",
    ]
    for arq in obrigatorios:
        prompt = carregar_prompt_copy(arq, pasta_prompts=pasta)
        assert len(prompt) > 1000, f"Prompt vazio ou curto demais: {arq}"
        assert len(prompt) <= 5000, f"{arq} excedeu 5.000 chars ({len(prompt)})"


def test_revisao_estrutural_protege_golden_kamuy_contra_re_fusao_com_voltron():
    md = (
        "# 1 de dezembro de 2026\n\n"
        "## Voltron: Live-action com Henry Cavill ganha primeiro trailer e data de estreia oficial\n\n"
        "A Amazon divulgou o primeiro trailer oficial do filme com Henry Cavill no Prime Video em 5 de maio de 2027.\n\n"
        "## Golden Kamuy: 2ª temporada da série live-action ganha trailer oficial\n\n"
        "A emissora japonesa WOWOW divulgou o trailer oficial da continuação em live-action de Golden Kamuy com 7 episódios.\n"
    )
    # 1) Com as novas stopwords ('live-action', 'oficial'), nem sequer deve fundir na 1ª passada
    consolidado, info = consolidar_secoes_mesmo_assunto_detalhado(md)
    assert info["secoes_concatenadas"] == []
    assert "## Golden Kamuy:" in consolidado

    # 2) E se um título foi promovido pela revisão estrutural, titulos_protegidos impede re-aninhamento
    md_aninhado = md.replace("## Golden Kamuy:", "### Golden Kamuy:")
    ajustado, acoes, promovidos = auditar_estrutura_com_ia_detalhado(
        md_aninhado,
        idioma="pt",
        revisar=lambda _i, _p: '{"anexar_ao_anterior": [], "remover_secoes_comerciais": [], "promover_subtitulos": [{"secao": 1, "subtitulo": "Golden Kamuy: 2ª temporada da série live-action ganha trailer oficial"}]}',
    )
    assert acoes and len(promovidos) == 1
    assert "## Golden Kamuy:" in ajustado
    pos, info2 = consolidar_secoes_mesmo_assunto_detalhado(ajustado, titulos_protegidos=promovidos)
    assert "## Golden Kamuy:" in pos
    assert info2["secoes_concatenadas"] == []


def test_deduplicar_secoes_unifica_dois_giros_e_remove_kim_jong_un_repetido():
    md = (
        "# 1 de dezembro de 2026\n\n"
        "## Giro de Notícias\n\n"
        "- **Coreia do Norte:** Kim Jong-un viajou para a China a convite do presidente Xi Jinping.\n"
        "- **Economia:** Brasil registra superávit comercial de US$ 5,8 bilhões.\n\n"
        "## Outra Matéria\n\n"
        "Detalhes importantes de Brasília.\n\n"
        "## Giro de Notícias\n\n"
        "- **Coreia do Norte:** Kim Jong-un chegou à China em visita oficial a convite de Xi Jinping.\n"
        "- **Gaza:** ONU cobra corredores humanitários adicionais.\n"
    )
    out = deduplicar_secoes(md, consolidar=False)
    assert out.count("## Giro de Notícias") == 1
    assert out.lower().count("kim jong-un") == 1
    assert "superávit comercial" in out
    assert "corredores humanitários" in out


def test_voz_dos_ouvintes_calcula_imparcial_multilinha_e_explicita_tags():
    md = (
        "# 1 de dezembro de 2026\n\n"
        "## Notícia Principal\n\nFato do dia.\n\n"
        "## Voz dos Ouvintes\n\n"
        "Resultado da edição anterior:\n\n"
        "- **Imparcial:** (não informado o percentual específico, mas total de votos: 1.924)\n"
        "- **Esquerda:** 3%\n"
        "- **Direita:** 7%\n\n"
        "Comentários:\n\n"
        "- \"Nossa, só a direita é chamada de radical por vocês.\" (Esquerda)\n"
        "- \"O programa está claramente mais voltado a criticar a esquerda.\" (Direita)\n"
        "- \"Queria que fossem mais parciais só pra agradar meu olhar.\" (Imparcial)\n\n"
        "## Enquete do Dia\n\nQual lado exagerou?\n\n- A\n- B\n- C\n- D\n"
    )
    out, _ = reorganizar_bloco_final(md, idioma="pt")
    assert "90%" in out
    assert "não informado" not in out.lower()
    assert "1.924" in out
    assert "**Crítica anti-esquerda (ouvinte reclamou que o programa puxou sardinha para a esquerda):**" in out
    assert "**Crítica anti-direita (ouvinte reclamou que o programa puxou sardinha para a direita):**" in out
    assert "**Elogio de ouvinte que votou Imparcial:**" in out
    assert "(Esquerda)" not in out and "(Direita)" not in out and "(Imparcial)" not in out


def test_filtro_anti_teaser_bilingue_pt_e_en_preserva_fatos_reais():
    md_en = (
        "# December 1, 2026\n\n"
        "## Quick Picks\n\n"
        "- **Tech:** Nvidia hires its first chief compliance officer amid export scrutiny.\n"
        "- **Global News:** South Korea is looking to lift its ban on dancing in restaurants.\n"
        "- The 100 best songs of the year according to Pitchfork.\n"
        "- A guide to making 4:30 p.m. darkness feel cozy, not sad.\n"
        "- The best gifts for frequent travellers that won't break the bank.\n"
        "- **Watch:** Hundreds of sea otters form a massive floating raft.\n"
        "- **Read:** An analysis of whether a new Canadian apple variety can achieve commercial success.\n"
    )
    limpo_en, rem_en = remover_ruido_residual(md_en)
    assert rem_en == 5
    assert "Nvidia hires" in limpo_en
    assert "South Korea is looking to lift" in limpo_en
    assert "Pitchfork" not in limpo_en
    assert "4:30 p.m." not in limpo_en
    assert "frequent travellers" not in limpo_en
    assert "sea otters" not in limpo_en
    assert "Canadian apple" not in limpo_en

    md_pt = (
        "# 1 de dezembro de 2026\n\n"
        "## Tiros Rápidos\n\n"
        "- **Ciência:** Conheça cinco das descobertas científicas consideradas as mais perigosas da história.\n"
        "- **Marketing de Guerrilha:** 10 exemplos práticos para viralizar sua marca sem gastar muito.\n"
        "- **Recrutamento:** Uma análise sobre por que o melhor candidato nem sempre passa na entrevista.\n"
        "- **IA:** Entrevista de Mustafa Suleyman sobre o futuro dos assistentes pessoais.\n"
        "- **Claude Code:** Tutorial demonstra como transformar qualquer exercício em app interativo.\n"
        "- **Energia:** Auren fecha contrato de R$ 200 milhões para data centers em São Paulo.\n"
    )
    limpo_pt, rem_pt = remover_ruido_residual(md_pt)
    assert rem_pt == 5
    assert "Auren fecha contrato" in limpo_pt
    assert "Conheça cinco" not in limpo_pt
    assert "10 exemplos práticos" not in limpo_pt
    assert "Mustafa Suleyman" not in limpo_pt


def test_poda_secao_vazia_big_picture_apos_revisao_estrutural():
    md = (
        "# December 1, 2026\n\n"
        "## Big Picture\n\n"
        "### Stelco brings back laid-off workers\n\n"
        "Stelco recalled 175 workers in Hamilton after government pressure.\n\n"
        "### Kepler closes funding round\n\n"
        "Kepler raised $430 million for its laser satellite network.\n\n"
        "## Daily Poll\n\nWhat matters most?\n\n- Steel\n- Satellites\n- Both\n- Neither\n"
    )
    final, rel = aplicar_dupla_verificacao(
        md,
        idioma="en",
        extrair_data=extrair_data_de_texto,
        revisar_estrutura=lambda _i, _p: (
            '{"anexar_ao_anterior": [], "remover_secoes_comerciais": [], '
            '"promover_subtitulos": ['
            '{"secao": 1, "subtitulo": "Stelco brings back laid-off workers"}, '
            '{"secao": 1, "subtitulo": "Kepler closes funding round"}'
            ']}'
        ),
    )
    assert "## Big Picture" not in final
    assert "## Stelco brings back laid-off workers" in final
    assert "## Kepler closes funding round" in final
    assert len(rel.titulos_promovidos_revisao) == 2


def test_fontes_pareadas_realoca_em_alta_deduplica_mercado_remove_stub_e_dupla_intro():
    md_fin = (
        "# 1 de dezembro de 2026\n\n"
        "## Fechamento de Mercado\n\n"
        "- **Ibovespa:** fechou aos 172.236 pontos (+1,01% no dia).\n"
        "- **Ibovespa:** acumulou alta de +6,21% no mês de novembro.\n"
        "- **Magazine Luiza (MGLU3):** subiu 4,2% após revisão de margem.\n\n"
        "## Icahn: casa de ferreiro, holding alavancada\n\n"
        "Carl Icahn viu suas ações despencarem após endividamento elevado da holding.\n\n"
        "### Em alta\n\n"
        "- **Magazine Luiza:** subiu 4,2%.\n"
        "- **Auren:** avançou 3,8% com demanda de data centers.\n\n"
        "### Em baixa\n\n"
        "- **YDUQ3:** caiu 5,1% com revisão de receita.\n"
    )
    out_fin = sanitizar_markdown_final(md_fin, consolidar=False, idioma="pt")
    assert out_fin.count("- **Ibovespa:**") == 1
    assert "172.236" in out_fin and "+6,21%" in out_fin
    assert "(MGLU3)" not in out_fin
    assert "Yduqs" in out_fin and "YDUQ3" not in out_fin
    # Em alta e Em baixa foram realocados ANTES de ## Icahn
    assert out_fin.index("### Em alta") < out_fin.index("## Icahn:")
    assert out_fin.index("### Em baixa") < out_fin.index("## Icahn:")
    assert "Auren" in out_fin

    md_ata = (
        "# 1 de dezembro de 2026\n\n"
        "## Dou-lhe uma, dou-lhe dados\n\n"
        "Como leiloar dados de empresas falidas se tornou uma prática recorrente.\n\n"
        "## Leilão de dados da Character.AI gera disputa judicial\n\n"
        "Quarenta e dois procuradores tentam barrar o leilão de dados de empresas falidas da Character.AI "
        "após o pedido de recuperação judicial, gerando forte debate sobre privacidade de menores.\n\n"
        "## WHOOP disputa regulamentação com a FDA\n\n"
        "A WHOOP enfrenta disputa regulatória com a FDA sobre recursos de saúde em 2025.\n\n"
        "### WHOOP entra em embate com a FDA sobre aprovação de sensores\n\n"
        "A WHOOP enfrenta disputa regulatória com a FDA desde 2025 após a agência questionar os sensores "
        "de saúde do wearable e indicar exigência de autorização formal.\n"
    )
    out_ata = sanitizar_markdown_final(md_ata, consolidar=False, idioma="pt")
    assert "## Dou-lhe uma, dou-lhe dados" not in out_ata
    assert "## Leilão de dados da Character.AI" in out_ata
    assert "### WHOOP entra em embate" not in out_ata
    assert "autorização formal" in out_ata


def test_normalizacao_tts_siglas_marcas_titulos_en_e_deiticos():
    md = (
        "# 1 de dezembro de 2026\n\n"
        "## AI LIKE A PRO\n\n"
        "Em páginas de suporte do Google, como esta, há relatos de falha.\n"
        "O estudo da Anthropic analisou RSI e HPMA nos novos modelos de IA.\n"
        "O documentário venceu o NYFCC e o MGM+ comprou os direitos.\n"
        "O fundo subiu acima do IFIX em novembro.\n\n"
        "## Nota do Neymar\n\n"
        "Neymar voltou a treinar com bola nesta terça-feira no Santos.\n\n"
        "Através do X, Neymar respondeu à notícia.\n\n"
        "## Drop Like It's Hot\n\n"
        "- **Mercado:** Nvidia atingiu US$ 3 trilhões.\n"
    )
    out = sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    assert "## Na Prática" in out and "AI LIKE A PRO" not in out
    assert "## Tiros Rápidos" in out and "Drop Like It's Hot" not in out
    assert ", como esta," not in out
    assert "MGM Plus" in out and "MGM+" not in out
    assert "NYFCC (sindicato dos críticos de Nova York)" in out
    assert "IFIX (índice de fundos imobiliários)" in out
    assert "RSI (autoaprimoramento recursivo de IA)" in out
    assert "HPMA (sistemas multiagentes altamente persistentes)" in out
    assert "Através do X, Neymar respondeu" not in out


def test_consolidacao_luto_franquia_e_condensacao_catalogo_mensal():
    bullets_netflix = "\n".join(f"- Série Exemplo {i} — {i:02d}/12" for i in range(1, 13))
    bullets_prime = "\n".join(f"- Filme Prime {i} — {i:02d}/12" for i in range(1, 11))
    md = (
        "# 1 de dezembro de 2026\n\n"
        "## Michael Caine, astro de Batman, morre aos 93 anos\n\n"
        "O ator britânico Michael Caine morreu em Londres aos 93 anos após mais de 160 filmes e dois Oscars.\n\n"
        "## Série de Harry Potter ganha primeiro teaser e cronograma na HBO Max\n\n"
        "A HBO Max divulgou o primeiro teaser da série de Harry Potter.\n\n"
        "- Episódio 1: 25 de dezembro\n"
        "- Episódio 2: 25 de dezembro\n"
        "- Episódio 3: 3 de janeiro\n\n"
        "## Principais lançamentos em streaming de dezembro de 2026\n\n"
        "### Netflix\n\n"
        + bullets_netflix
        + "\n\n### Prime Video\n\n"
        + bullets_prime
        + "\n\n## Calendário de episódios da série de Harry Potter na HBO Max\n\n"
        "A série de Harry Potter terá lançamento duplo no Natal e depois episódios semanais aos domingos.\n\n"
        "- Episódio 1: 25 de dezembro\n"
        "- Episódio 2: 25 de dezembro\n"
        "- Episódio 3: 3 de janeiro\n\n"
        "## Tudo o que chega ao Prime Video em dezembro de 2026\n\n"
        + bullets_prime
        + "\n\n## Michael Caine: Hugh Jackman e Sandra Bullock prestam homenagens\n\n"
        "Astros de Hollywood prestaram homenagens emocionadas a Michael Caine após sua morte em Londres.\n"
    )
    cons, info_c = consolidar_secoes_mesmo_assunto_detalhado(md)
    assert len(info_c["secoes_concatenadas"]) == 2
    assert "### Michael Caine: Hugh Jackman" in cons
    assert "### Calendário de episódios da série de Harry Potter" in cons
    # Calendário duplicado não repetido
    assert cons.count("- Episódio 1: 25 de dezembro") == 1

    cond, info_cat = condensar_catalogos_mensais_detalhado(cons, max_itens_por_plataforma=5)
    assert "Tudo o que chega ao Prime Video em dezembro de 2026" not in cond
    assert len(info_cat["secoes_duplicadas_removidas"]) == 1
    assert info_cat["blocos_condensados"] == 2
    assert "Além de outros 7 lançamentos previstos no catálogo deste mês." in cond
    assert "Além de outros 5 lançamentos previstos no catálogo deste mês." in cond


def test_copy_generator_gera_arquivo_individual_e_compilado_diario(tmp_path):
    md_pt = "# Boletim Fora de Ordem #336 — terça-feira, 1 de dezembro de 2026\n\n## Fato\n\nResumo do caos."

    def fake_gerar(_ctx, prompt):
        if "Reel" in prompt:
            return "```text\nGancho absurdo! 🔥\n\nLado A ou Lado B? 👇\n\n🎧 Corte do Boletim (Ep. 336).\n\n#politica #brasil #noticias #podcastbrasil\n```"
        return "```text\nBoletim Fora de Ordem #336 - **Caos em Brasília** | Senado | Vorcaro [1]\n\nGancho ácido aqui. 🔥\n\n• Tópico 1 💥\n\nCTA Spotify 5 estrelas. 🎧\n```"

    res = salvar_copys_edicao(
        "Boletim Fora de Ordem #336",
        md_pt,
        idioma="pt",
        gerar=fake_gerar,
        pasta_copys=tmp_path,
        incluir_reels=True,
        data_ref=datetime.date(2026, 12, 1),
    )
    assert res["arquivo_individual"].exists()
    assert res["arquivo_diario"] == tmp_path / "Copys_2026-12-01.md"
    assert "**" not in res["spotify"]
    assert "[1]" not in res["spotify"]
    assert "#podcastbrasil" in res["reels"]

    # Reexecução para a mesma edição substitui no compilado diário sem duplicar
    salvar_copys_edicao(
        "Boletim Fora de Ordem #336",
        md_pt,
        idioma="pt",
        gerar=fake_gerar,
        pasta_copys=tmp_path,
        incluir_reels=True,
        data_ref=datetime.date(2026, 12, 1),
    )
    diario_txt = (tmp_path / "Copys_2026-12-01.md").read_text(encoding="utf-8")
    assert diario_txt.count("## Boletim Fora de Ordem #336") == 1
    assert limpar_saida_copy("```text\n**Olá** [2]\n```") == "Olá"


def test_telemetria_registra_jsonl_e_renderiza_painel_metricas(tmp_path):
    arq = tmp_path / "metricas.jsonl"
    r1 = ResultadoGrupo(
        nome="Boletim Fora de Ordem #336", status="ok", mensagem="ok",
        segundos=34.5, noticias=12, caracteres=16 * 1024, modelo="[dim]3-flash[/dim]",
    )
    r2 = ResultadoGrupo(
        nome="Hackeando o Problema #220", status="ok", mensagem="ok",
        segundos=12.0, noticias=3, caracteres=9 * 1024, modelo="[cyan]4-hydrogen ✨[/cyan]", tem_aviso=True,
    )
    agora = datetime.datetime(2026, 12, 1, 21, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-3)))
    registrar_metrica(r1, caminho=arq, agora=agora)
    registrar_metrica(r2, caminho=arq, agora=agora)

    itens = carregar_metricas(dias=7, caminho=arq, hoje=datetime.date(2026, 12, 1))
    assert len(itens) == 2
    assert itens[0]["modo_notebooklm"] == "padrao"
    assert itens[1]["modo_notebooklm"] == "curto"
    assert itens[1]["modelo"] == "4-hydrogen ✨"

    painel = _render_rich(painel_metricas(dias=7, caminho=arq, hoje=datetime.date(2026, 12, 1)))
    assert "Boletim Fora de Ordem" in painel
    assert "Hackeando o Problema" in painel
    assert "Total: 2 edição(ões)" in painel


def test_pre_auditoria_qa_detecta_alertas_dica_notebooklm_e_cli():
    assert "enxuto" in dica_notebooklm(8 * 1024, "Hackeando o Problema #220")
    assert "Cluster 3" in dica_notebooklm(8 * 1024, "Hackeando o Problema #220")
    assert "Cluster 1" in dica_notebooklm(18 * 1024, "Boletim Fora de Ordem #336")
    assert "Cluster 2" in dica_notebooklm(35 * 1024, "Pipoca Vencida #294")
    assert "mega" in dica_notebooklm(35 * 1024, "Pipoca Vencida #294")
    assert "EN" in dica_notebooklm(9 * 1024, "The Out of Order Dispatch #84")
    assert "Default" in dica_notebooklm(9 * 1024, "The Out of Order Dispatch #84")

    md_problemas = (
        "# Boletim #999 — 1 de dezembro de 2026\n\n"
        "## AI LIKE A PRO\n\n"
        "Texto curto.\n\n"
        "## Seção Vazia\n\n"
        "## Giro de Notícias\n\n"
        + "\n".join(f"- Item {i}" for i in range(15))
        + "\n\n## Giro de Notícias\n\n- Outro item.\n\n"
        "## Voz dos Ouvintes\n\n- **Imparcial:** (não informado)\n"
    )
    qa = auditar_markdown_qa(md_problemas, nome="Boletim #999")
    codigos = {a["codigo"] for a in qa["alertas"]}
    assert {"modo_curto", "h2_duplicado", "h2_vazio", "lista_longa", "titulo_en_em_pt", "imparcial_faltante", "sem_enquete_final"} <= codigos

    txt_qa = _render_rich(tabela_auditoria_qa([qa]))
    assert "Boletim #999" in txt_qa and "duplicada" in txt_qa

    args = orquestrador.parse_args(["--metricas", "14", "--auditar", "Boletim", "--so-copy", "Pipoca", "--sem-copy"])
    assert args.metricas == 14
    assert args.auditar == ["Boletim"]
    assert args.so_copy == ["Pipoca"]
    assert args.sem_copy is True
