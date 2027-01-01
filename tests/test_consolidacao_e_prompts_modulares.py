"""Testes das refatorações: consolidação temática, reconciliação de conflitos, ordem padrão e prompts modulares."""
import json
import re
from pathlib import Path

import pytest

import orquestrador
from espelho_magico.consolidacao import (
    consolidar_secoes_mesmo_assunto_detalhado,
    reconciliar_conflitos_factuais_detalhado,
)
from espelho_magico.pipeline import ConfigGrupo, Opcoes, Pipeline
from espelho_magico.prompt_renderer import (
    ErroRenderizacaoPrompt,
    renderizar_prompt_programa,
    renderizar_todos_programas,
)
from espelho_magico.validacao import auditar_estrutura_com_ia_detalhado, reorganizar_bloco_final
from espelho_magico.web_sources import maior_edicao_existente

PROGRAMAS_ESPERADOS = [
    "Gol Contra",
    "Pipoca Vencida",
    "Controle Quebrado",
    "Hackeando o Problema",
    "Alucinação Sintética",
    "Ata de Reunião",
    "Diagnóstico Sincero",
    "Fechamento de Caixa",
    "Boletim Fora de Ordem",
]


def test_renderizar_todos_os_9_programas_sem_sobrar_chaves():
    prompts = renderizar_todos_programas()
    assert list(prompts.keys()) == PROGRAMAS_ESPERADOS
    for nome, texto in prompts.items():
        assert len(texto) > 1500
        assert len(texto) <= 4500, f"{nome} excedeu 4500 chars ({len(texto)})"
        assert nome in texto
        assert "{" not in texto and "}" not in texto
        assert not re.search(r"\{[^{}]*\}", texto)


def test_renderizacao_compativel_com_edicao_em_ingles_e_programa_avulso():
    prompt_en = renderizar_prompt_programa("The Out of Order Dispatch #86.md")
    assert prompt_en is not None
    assert "The Out of Order Dispatch" in prompt_en
    assert "{" not in prompt_en and "}" not in prompt_en

    assert renderizar_prompt_programa("Newsletter Avulsa", obrigar_cadastro=False) is None


def test_renderizacao_falha_com_erro_claro_quando_falta_ou_sobra_chave(tmp_path, caplog):
    tmpl = tmp_path / "template_base.txt"
    tmpl.write_text("Programa {PROGRAMA} clima {CLIMA} chave {HOMEM} {MULHER} {FOCO_E_RITMO} {ASSINATURA} {ALVO_FECHO}", encoding="utf-8")

    cfg_arq = tmp_path / "programas.json"
    dados = {
        "chaves_obrigatorias": ["PROGRAMA", "CLIMA", "HOMEM", "MULHER", "FOCO_E_RITMO", "ASSINATURA", "ALVO_FECHO"],
        "programas": {
            "Gol Contra": {
                "PROGRAMA": "Gol Contra",
                "CLIMA": "mesa de bar",
                "HOMEM": "passional",
                "MULHER": "ácida",
                "FOCO_E_RITMO": "corneta",
                "ASSINATURA": "Troféu Vexame",
                "ALVO_FECHO": "",
            }
        },
    }
    cfg_arq.write_text(json.dumps(dados), encoding="utf-8")

    with caplog.at_level("ERROR", logger="espelho_magico"):
        with pytest.raises(ErroRenderizacaoPrompt, match="vazias: ALVO_FECHO"):
            renderizar_prompt_programa("Gol Contra", caminho_template=tmpl, caminho_programas=cfg_arq)
    assert "ALVO_FECHO" in caplog.text

    dados["programas"]["Gol Contra"]["ALVO_FECHO"] = "CBF"
    tmpl.write_text(tmpl.read_text(encoding="utf-8") + " {CHAVE_DESCONHECIDA}", encoding="utf-8")
    with pytest.raises(ErroRenderizacaoPrompt, match="CHAVE_DESCONHECIDA"):
        renderizar_prompt_programa("Gol Contra", caminho_template=tmpl, caminho_programas=cfg_arq)

    tmpl.write_text("Sem chaves faltando: {PROGRAMA}", encoding="utf-8")
    del dados["programas"]["Gol Contra"]["ALVO_FECHO"]
    cfg_arq.write_text(json.dumps(dados), encoding="utf-8")
    with pytest.raises(ErroRenderizacaoPrompt, match="ausentes: ALVO_FECHO"):
        renderizar_prompt_programa("Gol Contra", caminho_template=tmpl, caminho_programas=cfg_arq)

    with pytest.raises(ErroRenderizacaoPrompt, match="não encontrado"):
        renderizar_prompt_programa("Gol Contra", caminho_template=tmp_path / "nao_existe.txt", caminho_programas=cfg_arq)


def test_pipeline_salva_prompt_renderizado_sem_quebrar_ingles_nem_numeracao_md(tmp_path):
    class ExtratorSimples:
        def __init__(self, idioma="pt"):
            self.idioma = idioma
            self.chamadas = 0

        def extrair(self, _conteudo, _prompt):
            self.chamadas += 1
            if self.idioma == "en":
                return (
                    "# December 3, 2026\n\n"
                    "## Wealthsimple Cuts Rewards\n\n" + ("Detailed financial reporting paragraph. " * 9) + "\n\n"
                    "## Daily Poll\n\nFair change?\n\n- Yes\n- No\n- Maybe\n- Never\n"
                )
            return (
                "# 3 de dezembro de 2026\n\n"
                "## Brasil vence amistoso\n\n" + ("Cobertura completa da partida internacional. " * 8) + "\n\n"
                "## Enquete do Dia\n\nQuem jogou melhor?\n\n- Atacante\n- Goleiro\n- Técnico\n- Ninguém\n"
            )

    # 1) Programa PT dos 9 cadastrados gera .md em pasta_saida e .prompt.txt em pasta_prompts_temp isolada
    pasta_md = tmp_path / "md"
    pasta_temp_prompts = tmp_path / "temp_prompts"
    pipe_pt = Pipeline(Opcoes(dry_run=True, max_workers=1), extrator=ExtratorSimples("pt"), drive_service=None, gmail_service=None)
    pipe_pt.pasta_saida = pasta_md
    pipe_pt.pasta_prompts_temp = pasta_temp_prompts
    cfg_pt = ConfigGrupo(
        chave="tns sports",
        emails=[{
            "id": None,
            "assunto": "tns sports: rodada",
            "remetente": "tns sports",
            "data": "Thu, 03 Dec 2026 09:00:00 +0000",
            "conteudo_html": "<p>Brasil vence amistoso com cobertura completa da partida internacional.</p>",
            "eh_html": True,
        }],
        titulo_base="Gol Contra",
        nome_final="Gol Contra #214.md",
    )
    res_pt = pipe_pt.executar([cfg_pt])
    assert res_pt[0].status == "dry"
    assert Path(res_pt[0].caminho_prompt).exists()
    assert Path(res_pt[0].caminho_prompt).parent == pasta_temp_prompts
    assert not (pasta_md / "Gol Contra #214.prompt.txt").exists()
    assert res_pt[0].caminho_prompt.endswith("Gol Contra #214.prompt.txt")
    assert "Gol Contra, edição" in res_pt[0].prompt_podcast
    assert "{" not in res_pt[0].prompt_podcast
    assert maior_edicao_existente(pasta_md, "Gol Contra") == 214

    # 2) Programa em inglês continua funcionando e carrega seu prompt EN sem erro
    pipe_en = Pipeline(Opcoes(dry_run=True, max_workers=1), extrator=ExtratorSimples("en"), drive_service=None, gmail_service=None)
    pipe_en.pasta_saida = pasta_md
    pipe_en.pasta_prompts_temp = pasta_temp_prompts
    cfg_en = ConfigGrupo(
        chave="peak",
        emails=[{
            "id": None,
            "assunto": "Wealthsimple Cuts Rewards",
            "remetente": "peak",
            "data": "Thu, 03 Dec 2026 09:00:00 +0000",
            "conteudo_html": "<p>Wealthsimple cuts rewards in detailed financial reporting paragraph.</p>",
            "eh_html": True,
        }],
        titulo_base="The Out of Order Dispatch",
        nome_final="The Out of Order Dispatch #86.md",
    )
    res_en = pipe_en.executar([cfg_en])
    assert res_en[0].status == "dry"
    assert Path(res_en[0].caminho_prompt).exists()
    assert Path(res_en[0].caminho_prompt).parent == pasta_temp_prompts
    assert not (pasta_md / "The Out of Order Dispatch #86.prompt.txt").exists()
    assert "The Out of Order Dispatch" in res_en[0].prompt_podcast


def test_cli_renderizar_prompts_retorna_zero():
    assert orquestrador.main(["--renderizar-prompts"]) == 0
    assert orquestrador.main(["--renderizar-prompts", "Gol Contra", "Fechamento de Caixa"]) == 0


def test_consolidacao_agrupa_franquias_jogos_traducoes_e_pessoas_sem_falsos_positivos():
    md_cinema = (
        "# 3 de dezembro de 2026\n\n"
        "## Owen Wilson confirma retorno como Mobius em Vingadores: Doutor Destino\n\n"
        "O ator retorna em Vingadores: Doutor Destino sob direção dos Irmãos Russo no dia 17 de dezembro.\n\n"
        "## Denis Villeneuve exalta atuação de Robert Pattinson em Duna 3\n\n"
        "Denis Villeneuve elogiou Robert Pattinson como Scytale em Duna: Parte 3 nos cinemas em 17 de dezembro.\n\n"
        "## Vingadores 5 terá elementos de terror, revelam Irmãos Russo\n\n"
        "Os Irmãos Russo afirmaram à SFX que Vingadores: Doutor Destino terá tom sombrio com música de Alan Silvestri.\n\n"
        "## Duna: Parte 3 é aclamado pela crítica em primeiras reações\n\n"
        "Com Robert Pattinson no centro da trama de Denis Villeneuve, Duna: Parte 3 estreia no dia 15 de dezembro.\n\n"
        "## Jumanji: Mundo Real não se assusta com Vingadores e Duna\n\n"
        "A comédia de aventura com Dwayne Johnson mira abertura de US$ 47 milhões mesmo enfrentando Vingadores e Duna.\n\n"
        "## Enquete do Dia\n\nQual estreia vence?\n\n- Vingadores\n- Duna\n- Jumanji\n- Nenhum\n"
    )
    cons_c, _ = consolidar_secoes_mesmo_assunto_detalhado(md_cinema)
    assert cons_c.count("\n## ") == 4
    assert "### Vingadores 5 terá elementos de terror, revelam Irmãos Russo" in cons_c
    assert "### Duna: Parte 3 é aclamado pela crítica em primeiras reações" in cons_c
    assert "## Jumanji: Mundo Real não se assusta com Vingadores e Duna" in cons_c

    md_games = (
        "# 3 de dezembro de 2026\n\n"
        "## Rockstar gastou quase US$ 20 milhões na trilha sonora de GTA VI\n\n"
        "Em Leonida, GTA VI soma 800 músicas e ultrapassou 53 milhões de unidades na primeira semana para PS5 e Xbox Series.\n\n"
        "## Marvel’s Iron Man chega em 2027 e ganha trailer de jogabilidade\n\n"
        "A Motive Studios confirmou Marvel’s Iron Man para 2027 com participação da Vespa e Ultron.\n\n"
        "## Mesmo sem disco, GTA VI é o jogo físico mais vendido dos EUA em 2026\n\n"
        "Dados apontam 53 milhões de cópias em dez dias em Leonida para PlayStation 5 e Xbox Series.\n\n"
        "## Marvel: Homem de Ferro recebe detalhes inéditos e sistema de combate\n\n"
        "A Motive e a EA detalharam o sistema de combate de 2027 com Vespa e Pantera Negra.\n\n"
        "## Enquete do Dia\n\nQual você joga?\n\n- GTA\n- Iron Man\n- Ambos\n- Nenhum\n"
    )
    cons_g, _ = consolidar_secoes_mesmo_assunto_detalhado(md_games)
    assert "\n## Mesmo sem disco, GTA VI" not in cons_g
    assert "### Mesmo sem disco, GTA VI é o jogo físico mais vendido dos EUA em 2026" in cons_g
    assert "### Marvel: Homem de Ferro recebe detalhes inéditos e sistema de combate" in cons_g

    md_buffett = (
        "# 3 de dezembro de 2026\n\n"
        "## RIP Warren Buffett, o bilionário sem pressa\n\n"
        "O Oráculo de Omaha morreu aos 96 anos após transformar a Berkshire em gigante de US$ 1,2 trilhão.\n\n"
        "## Impacto Financeiro na Microsoft\n\n"
        "A Microsoft pode perder até US$ 500 milhões após queda no Outlook.\n\n"
        "## O retorno da Berkshire Hathaway\n\n"
        "Warren Buffett transformou a Berkshire Hathaway em referência global nos mercados em Omaha.\n\n"
        "## Curiosidade do Dia\n\n"
        "Warren Buffett bebia cinco latas de Coca-Cola por dia.\n\n"
        "## Como Warren Buffett transformou investidores em uma torcida organizada\n\n"
        "O lendário investidor Warren Buffett faleceu aos 96 anos em Omaha à frente da Berkshire.\n\n"
        "## Confusão ortográfica após morte de Warren Buffett\n\n"
        "Buscas por buffet dispararam após a morte do megainvestidor Warren Buffett.\n\n"
        "## Enquete do Dia\n\nQual lição fica?\n\n- A\n- B\n- C\n- D\n"
    )
    cons_b, _ = consolidar_secoes_mesmo_assunto_detalhado(md_buffett)
    assert "## RIP Warren Buffett, o bilionário sem pressa" in cons_b
    assert "### O retorno da Berkshire Hathaway" in cons_b
    assert "### Como Warren Buffett transformou investidores em uma torcida organizada" in cons_b
    assert "### Confusão ortográfica após morte de Warren Buffett" in cons_b
    assert "## Impacto Financeiro na Microsoft" in cons_b
    assert "## Curiosidade do Dia" in cons_b


def test_reconciliar_conflitos_datas_placares_e_estimativas_preservando_aproximacao():
    md = (
        "# 3 de dezembro de 2026\n\n"
        "## RESULTADOS RECENTES\n\n"
        "- Flamengo 2 x 1 Vasco\n\n"
        "## Duna 3 nos cinemas\n\n"
        "Duna: Parte 3 chega aos cinemas em 17 de dezembro de 2026.\n\n"
        "### Críticas e pré-venda\n\n"
        "Nos cinemas brasileiros, Duna: Parte 3 estreia no dia 15 de dezembro de 2026.\n\n"
        "## Clássico carioca\n\n"
        "Em campo, o confronto terminou com Flamengo 3 x 1 Vasco em noite movimentada.\n\n"
        "## GTA VI bate recordes\n\n"
        "GTA VI vendeu 53 milhões na primeira semana.\n\n"
        "### Ranking físico\n\n"
        "Estima-se que o jogo tenha vendido 53 milhões em dez dias.\n\n"
        "## The Mosquito Bowl na Netflix\n\n"
        "A produção somou 13,7 milhões de visualizações na estreia.\n\n"
        "### Destaque semanal\n\n"
        "O filme registrou quase 15 milhões de visualizações no catálogo.\n\n"
        "## Enquete do Dia\n\nQual tema venceu?\n\n- Duna\n- GTA\n- Clássico\n- Netflix\n"
    )
    reconc, info = reconciliar_conflitos_factuais_detalhado(md, idioma="pt", num_fontes=2)
    tipos = {(c["secao"], c["tipo"]) for c in info["conflitos_detectados"]}
    assert ("Duna 3 nos cinemas", "data_estreia") in tipos
    assert ("Clássico carioca", "placar") in tipos
    assert ("GTA VI bate recordes", "estimativa_numero") in tipos
    # "quase 15 milhões" vs "13,7 milhões" está dentro da tolerância de aproximação (<=15%)
    assert all(c["secao"] != "The Mosquito Bowl na Netflix" for c in info["conflitos_detectados"])
    assert "15 de dezembro" in reconc and "17 de dezembro" in reconc
    assert "Nota editorial sobre datas" in reconc
    assert "Nota editorial sobre placar" in reconc
    assert "Nota editorial sobre estimativas" in reconc

    # Reconciliação via IA rejeita perda de números e aceita versão íntegra
    reconc_ia, info_ia = reconciliar_conflitos_factuais_detalhado(
        "## Duna 3 nos cinemas\n\nEstreia em 17 de dezembro.\n\n### Pré-venda\n\nEstreia no dia 15 de dezembro.",
        idioma="pt",
        reconciliar_ia=lambda _t, _p: "## Duna 3 nos cinemas\n\nSem datas definidas.\n\n### Pré-venda\n\nEm breve.",
        num_fontes=2,
    )
    assert info_ia["reconciliados_ia"] == []
    assert info_ia["reconciliados_deterministico"] == ["Duna 3 nos cinemas"]
    assert "15 de dezembro" in reconc_ia and "17 de dezembro" in reconc_ia

    # Por padrão, conflito não-severo (data_estreia) usa modo determinístico sem gastar IA
    chamadas_ia = []
    reconc_det, info_det = reconciliar_conflitos_factuais_detalhado(
        "## Duna 3 nos cinemas\n\nEstreia em 17 de dezembro.\n\n### Pré-venda\n\nEstreia no dia 15 de dezembro.",
        idioma="pt",
        reconciliar_ia=lambda t, _p: chamadas_ia.append(t) or t,
        num_fontes=2,
    )
    assert chamadas_ia == []
    assert info_det["reconciliados_deterministico"] == ["Duna 3 nos cinemas"]
    assert "Nota editorial sobre datas" in reconc_det


def test_reorganizar_bloco_final_ordem_padrao_com_giros_agenda_voz_e_ingles():
    md_pt = (
        "# 3 de dezembro de 2026\n\n"
        "## Enquete do Dia\n\nQual?\n\n- A\n- B\n- C\n- D\n\n"
        "## Giro de Notícias\n\n- Nota curta 1.\n\n"
        "## Voz dos Ouvintes\n\n- **Elogio:** \"Ótimo\"\n\n"
        "## Agenda do Dia\n\n- 19h: Jogo.\n\n"
        "## Matéria Principal\n\nTexto da matéria principal.\n\n"
        "## Hoje eu aprendi\n\nCuriosidade de abertura.\n"
    )
    out, info = reorganizar_bloco_final(md_pt, idioma="pt")
    assert info["mudou_ordem"] is True
    assert info["enquetes_removidas"] == 1
    assert info["voz_removidas"] == 1
    assert "## Enquete do Dia" not in out
    assert "## Voz dos Ouvintes" not in out
    titulos = [l for l in out.splitlines() if l.startswith("## ")]
    assert titulos == [
        "## Hoje eu aprendi",
        "## Matéria Principal",
        "## Giro de Notícias",
        "## Agenda do Dia",
    ]

    md_sem_voz = (
        "# 3 de dezembro de 2026\n\n"
        "## Tiros Rápidos\n\n- Fato rápido.\n\n"
        "## Matéria Principal\n\nCorpo completo.\n\n"
        "## Enquete do Dia\n\nPergunta?\n\n- X\n- Y\n- Z\n- W\n"
    )
    out_sem_voz, _ = reorganizar_bloco_final(md_sem_voz, idioma="pt")
    assert "## Voz dos Ouvintes" not in out_sem_voz
    assert "## Enquete do Dia" not in out_sem_voz
    assert [l for l in out_sem_voz.splitlines() if l.startswith("## ")] == [
        "## Matéria Principal",
        "## Tiros Rápidos",
    ]

    md_en = (
        "# December 3, 2026\n\n"
        "## Quick Picks\n\n- Brief item.\n\n"
        "## Wealthsimple Story\n\nMain story body.\n\n"
        "## Daily Poll\n\nFair?\n\n- Yes\n- No\n- Maybe\n- Skip\n"
    )
    out_en, info_en = reorganizar_bloco_final(md_en, idioma="en")
    assert info_en["enquetes_removidas"] == 1
    assert "## Daily Poll" not in out_en
    assert [l for l in out_en.splitlines() if l.startswith("## ")] == [
        "## Wealthsimple Story",
        "## Quick Picks",
    ]


def test_auditoria_estrutural_agrupar_mesmo_tema_nao_adjacente():
    md = (
        "# 3 de dezembro de 2026\n\n"
        "## RIP Warren Buffett, o bilionário sem pressa\n\n"
        "Warren Buffett morreu aos 96 anos deixando a Berkshire Hathaway sob comando de Greg Abel.\n\n"
        "## Alerta quântico na NSA\n\n"
        "A NSA publicou cronograma para criptografia pós-quântica até 2035.\n\n"
        "## O legado de Warren Buffett nos investimentos\n\n"
        "O megainvestidor Warren Buffett transformou a Berkshire Hathaway ao longo de seis décadas.\n\n"
        "## Enquete do Dia\n\nQuem merece destaque?\n\n- Buffett\n- NSA\n- Ambos\n- Nenhum\n"
    )
    ajustado, acoes, _ = auditar_estrutura_com_ia_detalhado(
        md,
        idioma="pt",
        revisar=lambda _i, _p: (
            '{"anexar_ao_anterior": [], '
            '"agrupar_mesmo_tema": [{"principal": 1, "subtopicos": [3]}], '
            '"remover_secoes_comerciais": [], "promover_subtitulos": []}'
        ),
    )
    assert any("agrupada como '###'" in a for a in acoes)
    assert "### O legado de Warren Buffett nos investimentos" in ajustado
    assert ajustado.count("\n## ") == 3


def test_consolidacao_nao_funde_premiacao_generica_e_usa_aliases_de_config():
    md_premio = (
        "# 3 de dezembro de 2026\n\n"
        "## Prêmio Anual 2026: Confira a lista completa de vencedores\n\n"
        "### Categoria A\n\n- Título Alpha\n\n"
        "### Categoria B\n\n- Título Beta\n\n"
        "### Categoria C\n\n- Título Gama\n\n"
        "### Categoria D\n\n- Título Delta\n\n"
        "## Jogo Epsilon ganha nova expansão em 2027\n\n"
        "A expansão de Jogo Epsilon trará três capítulos inéditos no próximo ano.\n"
    )
    cons_p, info_p = consolidar_secoes_mesmo_assunto_detalhado(md_premio)
    assert info_p["secoes_concatenadas"] == []
    assert "## Jogo Epsilon ganha nova expansão em 2027" in cons_p

    # Confirma normalização de alias de placar vinda de config.json
    md_placar = (
        "# 3 de dezembro de 2026\n\n"
        "## RESULTADOS RECENTES\n\n"
        "- Galo 2 x 0 Cruzeiro\n\n"
        "## Clássico mineiro\n\n"
        "Fontes citaram vitória de Atlético-MG 1 x 0 Cruzeiro FC no clássico.\n"
    )
    _, info_pl = reconciliar_conflitos_factuais_detalhado(
        md_placar,
        idioma="pt",
        num_fontes=1,
        permitir_placar_resultados_externos=True,
    )
    assert any(c["tipo"] == "placar" for c in info_pl["conflitos_detectados"])


def test_codigos_numericos_0xx_aleatorios_e_ddds_nao_fundem_pautas_distintas():
    from espelho_magico.validacao import _numeros

    md = (
        "# 5 de dezembro de 2026\n\n"
        "## Operadoras mudam tarifas para DDD 011 em chamadas corporativas\n\n"
        "O ajuste nas ligações com código 011 atinge contratos empresariais na capital paulista com reajuste de 4,5%.\n\n"
        "## Novo golpe financeiro usa ligações falsas com prefixo 011 e 041\n\n"
        "Criminosos simulam centrais bancárias com DDD 011 e DDD 041 para capturar senhas de aposentados.\n\n"
        "## Falha crítica exibe erro 042 em terminais portuários\n\n"
        "O código de erro 042 interrompeu o despacho aduaneiro durante três horas na manhã de quinta-feira.\n\n"
        "## Polícia investiga contrabando no voo 008 e no lote 007 da carga\n\n"
        "Agentes federais apreenderam equipamentos eletrônicos declarados no lote 007 vindos no voo 008.\n\n"
        "## 041: Município amplia horário das unidades básicas de saúde\n\n"
        "A região atendida pelo código 041 recebeu reforço de médicos plantonistas e medicamentos.\n\n"
        "## Denis Villeneuve promete honrar tradições de 007 no cinema\n\n"
        "O cineasta assumiu a direção criativa do próximo longa de 007 após elogios da equipe.\n\n"
        "## Lote 007 de medicamentos é recolhido por falha de rotulagem\n\n"
        "A vigilância sanitária determinou o recolhimento preventivo do lote 007 distribuído em farmácias.\n\n"
        "## Enquete do Dia\n\nQual tema preocupa mais?\n\n- A\n- B\n- C\n- D\n"
    )
    cons, info = consolidar_secoes_mesmo_assunto_detalhado(md)
    assert info["secoes_concatenadas"] == []
    assert cons.count("\n## ") == 8
    assert not (set(_numeros(md)) - set(_numeros(cons)))

    # Garante também que Duna 3 vs 007 (codinome externo no config.json) com mesmo diretor não se fundem
    md_obras = (
        "# 5 de dezembro de 2026\n\n"
        "## Denis Villeneuve exalta atuação de Robert Pattinson em Duna 3\n\n"
        "Denis Villeneuve comentou as gravações finais de Duna 3 nos desertos da Hungria.\n\n"
        "## Denis Villeneuve assume direção de 007 em nova fase\n\n"
        "Denis Villeneuve detalhou os planos de filmagem para 007 em estúdios de Londres.\n\n"
        "## Enquete do Dia\n\nQual você prefere?\n\n- A\n- B\n- C\n- D\n"
    )
    cons_o, info_o = consolidar_secoes_mesmo_assunto_detalhado(md_obras)
    assert info_o["secoes_concatenadas"] == []
    assert "## Denis Villeneuve exalta atuação de Robert Pattinson em Duna 3" in cons_o
    assert "## Denis Villeneuve assume direção de 007 em nova fase" in cons_o


def test_consolidacao_em_edicoes_reais_recentes_sem_regressao_nem_perda_numerica():
    from espelho_magico.validacao import _numeros

    pasta = Path(__file__).resolve().parent / "fixtures" / "edicoes_reais"
    assert pasta.exists(), f"Pasta de fixtures ausente: {pasta}"

    arqs_03 = ["Pipoca Vencida #296.md", "Controle Quebrado #295.md"]
    arqs_recentes = [
        "Pipoca Vencida #298.md",
        "Controle Quebrado #297.md",
        "Boletim Fora de Ordem #340.md",
        "The Out of Order Dispatch #88.md",
    ]
    for nome in arqs_03:
        arq = pasta / nome
        assert arq.exists(), f"Fixture ausente: {arq}"
        txt = arq.read_text(encoding="utf-8")
        cons, info = consolidar_secoes_mesmo_assunto_detalhado(txt)
        assert len(info["secoes_concatenadas"]) >= 1
        assert not (set(_numeros(txt)) - set(_numeros(cons)))

    for nome in arqs_recentes:
        arq = pasta / nome
        assert arq.exists(), f"Fixture ausente: {arq}"
        txt = arq.read_text(encoding="utf-8")
        cons, info = consolidar_secoes_mesmo_assunto_detalhado(txt)
        if nome == "Pipoca Vencida #298.md":
            # Caso real da auditoria: o H3 deslocado de Vingadores sob Eu Sou o Rocky é realocado e deduplicado.
            assert "### Diretor de Vingadores: Doutor Destino diz que você só precisa ver 2 produções antes do filme" not in cons
            assert "Autoridade de Variância Temporal" in cons
        else:
            assert info["secoes_concatenadas"] == []
            assert not (set(_numeros(txt)) - set(_numeros(cons)))


def test_nao_aninha_por_mencao_secundaria_no_corpo_e_deduplica_noticia_repetida():
    from espelho_magico.validacao import _anexacao_faz_sentido

    # 1) Seções separadas: Obra A apenas cita Obra B no corpo; nova matéria sobre Obra B vai para Obra B e deduplica.
    md_separado = (
        "# 5 de dezembro de 2026\n\n"
        "## Vingadores: Doutor Destino\n\n"
        "### Joe Russo reduz drasticamente a lista do que assistir antes do filme\n\n"
        "Em entrevista ao Times, o codiretor Joe Russo afirmou que apenas a série Loki e Vingadores: Ultimato (2019) são essenciais para acompanhar Vingadores: Doutor Destino.\n\n"
        "## Eu Sou o Rocky é removido de 120 cinemas nos EUA\n\n"
        "Em sua quinta semana de exibição, Eu Sou o Rocky perdeu salas para abrir espaço às estreias de Vingadores: Doutor Destino e Duna: Parte III.\n\n"
        "## Diretor de Vingadores: Doutor Destino diz que você só precisa ver 2 produções antes do filme\n\n"
        "Em entrevista ao New York Times, o diretor Joe Russo afirmou que o público precisa assistir a apenas duas produções do MCU antes de Vingadores: Doutor Destino:\n\n"
        "- **Vingadores Ultimato:** Mostra os heróis derrotando Thanos.\n"
        "- **Loki:** Acompanha o protagonista na AVT (Autoridade de Variância Temporal).\n\n"
        "## Enquete do Dia\n\nQual você vê?\n\n- A\n- B\n- C\n- D\n"
    )
    cons_sep, info_sep = consolidar_secoes_mesmo_assunto_detalhado(md_separado)
    assert any("Vingadores: Doutor Destino" in x for x in info_sep["secoes_concatenadas"])
    assert not any("Eu Sou o Rocky" in x for x in info_sep["secoes_concatenadas"])
    assert info_sep.get("subsecoes_deduplicadas")
    assert cons_sep.count("### Joe Russo") == 1
    assert "### Diretor de Vingadores" not in cons_sep
    assert "Autoridade de Variância Temporal" in cons_sep

    # 2) H3 já aninhado por engano dentro de Obra A é solto, movido para Obra B e deduplicado contra o H3 quase idêntico.
    md_aninhado = (
        "# 5 de dezembro de 2026\n\n"
        "## Vingadores: Doutor Destino\n\n"
        "### Joe Russo reduz drasticamente a lista do que assistir antes do filme\n\n"
        "Em entrevista ao Times, o codiretor Joe Russo afirmou que apenas a série Loki e Vingadores: Ultimato (2019) são essenciais para acompanhar Vingadores: Doutor Destino.\n\n"
        "## Eu Sou o Rocky é removido de 120 cinemas nos EUA\n\n"
        "Em sua quinta semana de exibição, Eu Sou o Rocky perdeu salas para abrir espaço às estreias de Vingadores: Doutor Destino e Duna: Parte III.\n\n"
        "### Diretor de Vingadores: Doutor Destino diz que você só precisa ver 2 produções antes do filme\n\n"
        "Em entrevista ao New York Times, o diretor Joe Russo afirmou que o público precisa assistir a apenas duas produções do MCU antes de Vingadores: Doutor Destino:\n\n"
        "- **Vingadores Ultimato:** Mostra os heróis derrotando Thanos.\n"
        "- **Loki:** Acompanha o protagonista na AVT (Autoridade de Variância Temporal).\n\n"
        "## Enquete do Dia\n\nQual você vê?\n\n- A\n- B\n- C\n- D\n"
    )
    cons_ani, info_ani = consolidar_secoes_mesmo_assunto_detalhado(md_aninhado)
    assert info_ani.get("subsecoes_deduplicadas")
    assert "### Diretor de Vingadores" not in cons_ani
    assert "Autoridade de Variância Temporal" in cons_ani
    assert "120" in cons_ani and "2019" in cons_ani

    # 3) _anexacao_faz_sentido na revisão estrutural também bloqueia anexação por menção secundária no corpo.
    sec_rocky = {
        "titulo": "Eu Sou o Rocky é removido de 120 cinemas nos EUA",
        "linhas": [
            "## Eu Sou o Rocky é removido de 120 cinemas nos EUA",
            "O filme perdeu salas para abrir espaço a Vingadores: Doutor Destino e Duna: Parte III.",
        ],
    }
    sec_ving = {
        "titulo": "Diretor de Vingadores: Doutor Destino comenta sequência",
        "linhas": [
            "## Diretor de Vingadores: Doutor Destino comenta sequência",
            "Em entrevista, Joe Russo falou sobre a sequência com Loki e Ultimato.",
        ],
    }
    assert _anexacao_faz_sentido(sec_rocky, sec_ving) is False


def test_deduplicacao_subsecao_parafraseada_no_mesmo_h2_preservando_numeros():
    from espelho_magico.validacao import _numeros

    md = (
        "# 4 de dezembro de 2026\n\n"
        "## Big Techs pedem criptografia pós-quântica\n\n"
        "Amazon, Anthropic, Apple, Cloudflare, Google, Microsoft, OpenAI e Oracle assinaram comunicado pedindo migração urgente para criptografia pós-quântica antes de ataques quânticos.\n\n"
        "### Big techs defendem migração urgente para criptografia pós-quântica\n\n"
        "Amazon, Anthropic, Apple, Cloudflare, Google, Microsoft, OpenAI e Oracle publicaram comunicado conjunto defendendo transição urgente da criptografia tradicional até 2035.\n\n"
        "## Enquete do Dia\n\nQuem lidera?\n\n- A\n- B\n- C\n- D\n"
    )
    cons, info = consolidar_secoes_mesmo_assunto_detalhado(md)
    assert info.get("subsecoes_deduplicadas")
    assert "### Big techs defendem migração urgente" not in cons
    assert "2035" in cons
    assert not (set(_numeros(md)) - set(_numeros(cons)))


def test_sanitizar_converte_rankings_h3_em_bullets_e_remove_subtitulo_conversacional():
    from espelho_magico.consolidacao import sanitizar_markdown_final

    md = (
        "# 5 de dezembro de 2026\n\n"
        "## Big Techs pedem criptografia pós-quântica\n\n"
        "Texto principal.\n\n"
        "### Ficou difícil de entender? Vamos por partes…\n\n"
        "A explicação objetiva continua aqui sem perder nenhum dado de 12%.\n\n"
        "## As séries mais assistidas da plataforma\n\n"
        "Ranking de audiência anual:\n\n"
        "### 1º Série Alpha\n\n"
        "Acompanhou investigação policial no sul do país.\n\n"
        "### 2º Série Beta\n\n"
        "Drama histórico ambientado no século XIX.\n\n"
        "### 3º Série Gama\n\n"
        "Comédia de escritório com 10 episódios.\n\n"
        "## Enquete do Dia\n\nQual você assiste?\n\n- Alpha\n- Beta\n- Gama\n- Nenhuma\n"
    )
    limpo = sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    assert "### Ficou difícil de entender" not in limpo
    assert "A explicação objetiva continua aqui sem perder nenhum dado de 12%." in limpo
    assert "### 1º Série Alpha" not in limpo
    assert "- **1º Série Alpha:** Acompanhou investigação policial no sul do país." in limpo
    assert "- **2º Série Beta:** Drama histórico ambientado no século XIX." in limpo
    assert "- **3º Série Gama:** Comédia de escritório com 10 episódios." in limpo


def test_temp_prompts_limpeza_lote_vs_avulso_e_isolamento_markdown(tmp_path):
    import datetime
    import os
    from espelho_magico.prompt_renderer import limpar_pasta_prompts_temporarios

    class ExtratorSimples:
        def extrair(self, _conteudo, _prompt):
            return (
                "# 6 de dezembro de 2026\n\n"
                "## Gol de placa define clássico\n\n" + ("Cobertura completa da partida decisiva do campeonato. " * 7) + "\n\n"
                "## Enquete do Dia\n\nQuem foi o craque?\n\n- A\n- B\n- C\n- D\n"
            )

    pasta_md = tmp_path / "resultados"
    pasta_temp = tmp_path / "temp_prompts"
    pasta_temp.mkdir(parents=True)

    # Cria prompts simulados: um de ontem, um de outro programa hoje e um antigo do próprio programa hoje.
    ontem_ts = (datetime.datetime.now() - datetime.timedelta(days=2)).timestamp()
    arq_ontem = pasta_temp / "Fechamento de Caixa #185.prompt.txt"
    arq_ontem.write_text("ontem", encoding="utf-8")
    os.utime(arq_ontem, (ontem_ts, ontem_ts))

    arq_outro_hoje = pasta_temp / "Pipoca Vencida #298.prompt.txt"
    arq_outro_hoje.write_text("pipoca hoje", encoding="utf-8")

    arq_mesmo_prog_hoje = pasta_temp / "Gol Contra #214.prompt.txt"
    arq_mesmo_prog_hoje.write_text("gol antigo", encoding="utf-8")

    arq_nao_prompt = pasta_temp / "notas.txt"
    arq_nao_prompt.write_text("manter", encoding="utf-8")

    # 1) Modo avulso (1 programa via --grupo): apaga dias anteriores + edição anterior do mesmo programa, preserva outro programa de hoje.
    pipe_avulso = Pipeline(
        Opcoes(dry_run=False, max_workers=1, grupos=["Gol Contra"]),
        extrator=ExtratorSimples(),
        drive_service=None,
        gmail_service=None,
    )
    pipe_avulso.pasta_saida = pasta_md
    pipe_avulso.pasta_prompts_temp = pasta_temp
    cfg_gol = ConfigGrupo(
        chave="tns sports",
        emails=[{
            "id": None,
            "assunto": "tns sports: rodada",
            "remetente": "tns sports",
            "data": "Sun, 06 Dec 2026 09:00:00 +0000",
            "conteudo_html": "<p>Gol de placa define clássico em cobertura completa da partida decisiva.</p>",
            "eh_html": True,
        }],
        titulo_base="Gol Contra",
        nome_final="Gol Contra #215.md",
    )
    pipe_avulso.executar([cfg_gol])

    assert not arq_ontem.exists()
    assert not arq_mesmo_prog_hoje.exists()
    assert arq_outro_hoje.exists()
    assert arq_nao_prompt.exists()
    assert (pasta_temp / "Gol Contra #215.prompt.txt").exists()
    assert (pasta_md / "Gol Contra #215.md").exists()
    assert list(pasta_md.glob("*.prompt.txt")) == []

    # 2) Modo lote (múltiplos programas / execução padrão): limpa TODOS os .prompt.txt antigos antes dos novos.
    limpos = limpar_pasta_prompts_temporarios(pasta_temp, modo_lote=True)
    assert len(limpos) == 2
    assert list(pasta_temp.glob("*.prompt.txt")) == []
    assert arq_nao_prompt.exists()


def test_compactar_numeros_gigantes_sem_afetar_valores_comuns():
    from espelho_magico.consolidacao import compactar_numeros_gigantes, sanitizar_markdown_final
    from espelho_magico.validacao import OK, checar_integridade

    fatorial_52 = (
        "80.658.175.170.943.878.571.660.636.856.403.766.975.289.505.440.883.277.824.000.000.000.000"
    )
    md_pt = (
        "# 6 de dezembro de 2026\n\n"
        "## Curiosidade matemática no baralho\n\n"
        f"Um baralho completo permite {fatorial_52} (ou 8 seguido de 67 zeros) combinações possíveis.\n\n"
        "Outro cálculo exato envolve 100000000000000000000 combinações teóricas.\n\n"
        "Os valores usuais continuam intactos: bilheteria de US$ 1.500.000, receita de R$ 1.200.000.000.000, "
        "placar de 2 x 1 no sábado de 2026, CPF 123.456.789-01, CNPJ 12.345.678/0001-90 e protocolo #99887766554433221100.\n"
    )
    out_pt = sanitizar_markdown_final(md_pt, consolidar=False, idioma="pt")
    assert fatorial_52 not in out_pt
    assert "aproximadamente 8 seguido de 67 zeros" in out_pt
    assert "(ou 8 seguido de 67 zeros)" not in out_pt
    assert "1 seguido de 20 zeros" in out_pt
    assert "US$ 1.500.000" in out_pt
    assert "R$ 1.200.000.000.000" in out_pt
    assert "2 x 1" in out_pt
    assert "2026" in out_pt
    assert "123.456.789-01" in out_pt
    assert "12.345.678/0001-90" in out_pt
    assert "#99887766554433221100" in out_pt

    status_int, _ = checar_integridade(md_pt, out_pt)
    assert status_int == OK

    txt_en = f"A standard deck has {fatorial_52} possible shuffles."
    out_en = compactar_numeros_gigantes(txt_en, idioma="en")
    assert out_en == "A standard deck has roughly 8 followed by 67 zeros possible shuffles."


def test_prompts_possuem_travas_anti_alucinacao_ouvintes_e_morte_real():
    renderizados = renderizar_todos_programas(incluir_externos=True)
    assert len(renderizados) == 10
    for nome, txt in renderizados.items():
        assert len(txt) <= 4500, f"{nome} excedeu 4500 chars ({len(txt)})"
        assert "{" not in txt and "}" not in txt
        if nome == "The Out of Order Dispatch":
            assert "FEMALE HOST" in txt and "MALE HOST" in txt and "VOCAL-GENDER LOCK" in txt
            assert "COLD OPEN (UP TO 15s)" in txt and "lollipops" in txt and "digital hostages" not in txt
            assert "deep dive" in txt and "sources" in txt and "our mission" in txt
            assert "Quick bit (30–40s):" in txt and "unanimity ok" not in txt and "ENERGY:" in txt
            assert "Quizzes:" not in txt
            assert "Wall Street Journal" in txt and "Semafor" in txt and "UBS" in txt and "Circana" in txt
            assert "NEVER invent/quote fake listener messages" in txt
            assert "kicked the bucket" in txt and "croaked" in txt and "bit the dust" in txt
            assert "Zero sexual violence/rape (even metaphors/analogies" in txt
            assert "defamation" in txt and "pedophilia" in txt and "rape" in txt and "Nazism" in txt and "murder" in txt and "sign-off" in txt
            assert "Daily Poll" not in txt
            assert "[MALE HOST]" in txt and "[FEMALE HOST]" in txt and "Spotify" in txt and "Central do Caos" in txt
        else:
            assert "VOZ FEMININA = APRESENTADORA" in txt and "VOZ MASCULINA = APRESENTADOR" in txt
            if nome == "Boletim Fora de Ordem":
                assert "ABERTURA (ATÉ 15s)" in txt and "pirulitinhos" in txt
            else:
                assert "ABERTURA (ATÉ 15s)" in txt and "pirulitinhos" not in txt
            assert "bastidores" in txt and "fontes" in txt and "mergulho profundo" in txt and "nossa missão" in txt
            assert "Quiz:" not in txt
            assert "PROIBIDO inventar mensagens de ouvintes" in txt
            assert "jamais xinguem ouvintes" in txt
            assert "crianças, adolescentes, personagens infantis ou atores mirins" in txt
            assert "zero violência sexual/estupro" in txt.lower()
            assert "empacotou" in txt and "bateu as botas" in txt and "foi de arrasta" in txt
            assert "difamação" in txt and "pedofilia" in txt and "estupro" in txt and "nazismo" in txt and "assassinato" in txt and "Fecho" in txt
            assert "Enquete do Dia" not in txt
            assert "[APRESENTADORA (VOZ FEMININA)]" in txt and "[APRESENTADOR (VOZ MASCULINA)]" in txt and "Spotify" in txt
            assert "Quadro curto (30–40s):" in txt and "unanimidade ok" not in txt and "ENERGIA:" in txt
            if nome == "Hackeando o Problema":
                assert "sem aula de protocolos técnicos, criptografia ou infraestrutura" in txt


def test_resultados_markdown_limpeza_lote_vs_avulso(tmp_path):
    import datetime
    import os
    from espelho_magico.web_sources import limpar_pasta_resultados_markdown

    pasta_md = tmp_path / "resultados_markdown"
    pasta_md.mkdir(parents=True)
    sub_dry = pasta_md / "_dry_run"
    sub_dry.mkdir()
    arq_dry = sub_dry / "Pipoca Vencida #298.md"
    arq_dry.write_text("dry", encoding="utf-8")

    ontem_ts = (datetime.datetime.now() - datetime.timedelta(days=2)).timestamp()
    arq_ontem = pasta_md / "Fechamento de Caixa #186.md"
    arq_ontem.write_text("ontem", encoding="utf-8")
    os.utime(arq_ontem, (ontem_ts, ontem_ts))

    arq_outro_hoje = pasta_md / "Pipoca Vencida #298.md"
    arq_outro_hoje.write_text("pipoca hoje", encoding="utf-8")

    arq_mesmo_hoje = pasta_md / "Gol Contra #214.md"
    arq_mesmo_hoje.write_text("gol antigo hoje", encoding="utf-8")

    # 1) Modo avulso (1 programa): apaga dias anteriores + programa atual, preserva outro programa de hoje e subpasta _dry_run.
    limpos_avulso = limpar_pasta_resultados_markdown(
        pasta_md,
        modo_lote=False,
        programas_atuais=["Gol Contra"],
    )
    assert len(limpos_avulso) == 2
    assert not arq_ontem.exists()
    assert not arq_mesmo_hoje.exists()
    assert arq_outro_hoje.exists()
    assert arq_dry.exists()

    # 2) Modo lote: remove TODOS os .md da raiz de pasta_md, sem tocar na subpasta _dry_run.
    limpos_lote = limpar_pasta_resultados_markdown(pasta_md, modo_lote=True)
    assert len(limpos_lote) == 1
    assert not arq_outro_hoje.exists()
    assert arq_dry.exists()


def test_numeracao_edicoes_persiste_com_resultados_markdown_vazio(tmp_path):
    from espelho_magico.ui import painel_status
    from espelho_magico.web_sources import (
        carregar_controle_edicoes,
        maior_edicao_existente,
        registrar_edicao_processada,
        sincronizar_controle_edicoes,
    )

    pasta_vazia = tmp_path / "resultados_markdown"
    pasta_vazia.mkdir()
    ctrl_edicoes = tmp_path / "controle_edicoes.json"

    # Bootstrap a partir de disco seguido de limpeza total da pasta.
    (pasta_vazia / "Pipoca Vencida #298.md").write_text("# Edição", encoding="utf-8")
    (pasta_vazia / "Boletim Fora de Ordem #341.md").write_text("# Edição", encoding="utf-8")
    sincronizar_controle_edicoes(pasta_vazia, caminho=ctrl_edicoes)
    for arq in pasta_vazia.glob("*.md"):
        arq.unlink()
    assert list(pasta_vazia.iterdir()) == []

    # Com a pasta vazia, maior_edicao_existente e Pipeline._proximo_nome_edicao mantêm a sequência.
    assert maior_edicao_existente(pasta_vazia, "Pipoca Vencida", caminho_controle=ctrl_edicoes) == 298
    assert maior_edicao_existente(pasta_vazia, "Boletim Fora de Ordem", caminho_controle=ctrl_edicoes) == 341

    class ExtratorFake:
        def extrair(self, _c, _p):
            return ""

    pipe = Pipeline(Opcoes(dry_run=False, interativo=False), ExtratorFake(), None, None)
    pipe.pasta_historico = pasta_vazia
    pipe.pasta_saida = pasta_vazia
    pipe.caminho_controle_edicoes = ctrl_edicoes
    # Fixa data pré-virada de 2027 para testar persistência sequencial independentemente do relógio real.
    import datetime as _dt_fix

    pipe._hoje_ref = _dt_fix.date(2026, 12, 31)
    assert pipe._proximo_nome_edicao("Pipoca Vencida", {}) == "Pipoca Vencida #299.md"

    # Persistência não regride se um número menor for informado depois.
    assert registrar_edicao_processada("Pipoca Vencida", 299, caminho=ctrl_edicoes) == 299
    assert registrar_edicao_processada("Pipoca Vencida", 295, caminho=ctrl_edicoes) == 299
    assert carregar_controle_edicoes(ctrl_edicoes)["Pipoca Vencida"] == 299

    # --status continua exibindo a última edição mesmo com resultados_markdown vazio.
    tabela = painel_status(
        pasta_resultados=pasta_vazia,
        caminho_controle_fontes=tmp_path / "controle_fontes.json",
        caminho_controle_noticias=tmp_path / "controle_noticias.json",
        caminho_controle_edicoes=ctrl_edicoes,
        token_path=tmp_path / "token.json",
        cache_partes_dir=tmp_path / "cache",
    )
    assert "#299" in tabela.columns[2]._cells
    assert "#341" in tabela.columns[2]._cells


def test_historico_pautas_ata_preserva_filtro_sexta_com_pasta_vazia_e_poda_14_dias(tmp_path):
    import datetime
    from espelho_magico.web_sources import (
        carregar_historico_pautas,
        montar_contexto_edicao_anterior,
        registrar_historico_pautas,
    )

    pasta_vazia = tmp_path / "resultados_markdown"
    pasta_vazia.mkdir()
    arq_hist = tmp_path / "historico_pautas.json"

    md_antiga = (
        "# Ata de Reunião #120 — quinta-feira, 12 de novembro de 2026\n\n"
        "## Pauta expirada de duas semanas atrás\n\nTexto antigo que deve expirar na retenção de 14 dias.\n"
    )
    md_quinta = (
        "# Ata de Reunião #134 — quinta-feira, 3 de dezembro de 2026\n\n"
        "## Hoje eu aprendi\n\nCuriosidade curta de abertura.\n\n"
        "## IA redefine reuniões corporativas\n\nEmpresas cortam 30% das chamadas semanais após auditoria de produtividade.\n\n"
        "## Enquete do Dia\n\nAprovado?\n\n- Sim\n- Não\n- Talvez\n- Nunca\n"
    )
    registrar_historico_pautas(
        "Ata de Reunião",
        "Ata de Reunião #120.md",
        md_antiga,
        data_edicao=datetime.date(2026, 11, 12),
        caminho=arq_hist,
        retencao_dias=14,
    )
    registrar_historico_pautas(
        "Ata de Reunião",
        "Ata de Reunião #134.md",
        md_quinta,
        data_edicao=datetime.date(2026, 12, 3),
        caminho=arq_hist,
        retencao_dias=14,
    )
    hist = carregar_historico_pautas(arq_hist)
    edicoes_salvas = [r["edicao"] for r in hist.get("Ata de Reunião", [])]
    assert "Ata de Reunião #134" in edicoes_salvas
    assert "Ata de Reunião #120" not in edicoes_salvas

    class ExtratorFake:
        def extrair(self, _c, _p):
            return ""

    pipe = Pipeline(Opcoes(dry_run=False, interativo=False), ExtratorFake(), None, None)
    pipe.pasta_historico = pasta_vazia
    pipe.pasta_saida = pasta_vazia
    pipe.caminho_historico_pautas = arq_hist
    pipe._hoje_ref = datetime.date(2026, 12, 4)

    e_td_sex = {
        "id": None,
        "assunto": "techdrops: sexta",
        "remetente": "techdrops",
        "fonte_chave": "techdrops",
        "data": "Fri, 04 Dec 2026 09:07:00 +0000",
        "conteudo_html": "<p>Edição de sexta</p>",
    }
    cfgs = pipe.preparar_grupos([e_td_sex])
    assert len(cfgs) == 1
    assert "IA redefine reuniões corporativas" in cfgs[0].contexto_edicao_anterior
    assert "Hoje eu aprendi" not in cfgs[0].contexto_edicao_anterior
    # Chamada direta também funciona mesmo sem arquivos em pasta_vazia
    ctx = montar_contexto_edicao_anterior(
        pasta_vazia,
        "Ata de Reunião",
        datetime.date(2026, 12, 4),
        janela_dias=2,
        caminho_historico=arq_hist,
    )
    assert "Ata de Reunião #134" in ctx


def test_ia_por_ai_reorganizado_para_giro_e_sem_alerta_ordem():
    from espelho_magico.validacao import auditar_markdown_qa

    md = (
        "# Alucinação Sintética #92 — sábado, 5 de dezembro de 2026\n\n"
        "## IA por aí\n\n- **OpenAI:** testou agente corporativo em 100 empresas.\n\n"
        "## Google lança modelo com janela ampliada\n\nA novidade reduz latência em 40% na nuvem.\n\n"
        "## Enquete do Dia\n\nQual avanço importa mais?\n\n- A\n- B\n- C\n- D\n"
    )
    qa_antes = auditar_markdown_qa(md, nome="Alucinação Sintética #92")
    assert any(a["codigo"] == "ordem_secoes" for a in qa_antes["alertas"])

    reorg, info = reorganizar_bloco_final(md, idioma="pt")
    assert info["mudou_ordem"] is True
    assert reorg.index("## Google lança modelo") < reorg.index("## IA por aí")
    qa_depois = auditar_markdown_qa(reorg, nome="Alucinação Sintética #92")
    assert not any(a["codigo"] == "ordem_secoes" for a in qa_depois["alertas"])


def test_tickers_b3_expandidos_e_citacoes_parenteticas_sem_falsos_positivos():
    from espelho_magico.consolidacao import sanitizar_markdown_final
    from espelho_magico.validacao import auditar_markdown_qa

    md = (
        "# Fechamento de Caixa #188 — sábado, 6 de dezembro de 2026\n\n"
        "## Giro pelo pregão da B3\n\n"
        "Ações da Vamos (VAMO3), USIM5, GOAU4, MRVE3, ROXO34 e MXRF11 lideraram as buscas na bolsa (InfoMoney).\n\n"
        "O banco central manteve a taxa de juros sem alteração em Brasília (via Bloomberg).\n\n"
        "O conselho aprovou novo aporte no trimestre. (Reuters)\n\n"
        "No Amapá (AP), o mercado de tecnologia ainda utiliza padrões antigos (HTML5), (HTTP3) e (MPEG4) além de metas de (2026), dados nos (EUA), aportes de (US$ 10 bi), variação do (IPCA) e alta de (+2,5%) (Fonte: NeoFeed).\n\n"
        "## Enquete do Dia\n\nO que movimenta o mercado?\n\n- A\n- B\n- C\n- D\n"
    )
    out = sanitizar_markdown_final(md, consolidar=False, idioma="pt")
    assert "VAMO3" not in out and "Vamos" in out
    assert "USIM5" not in out and "Usiminas" in out
    assert "GOAU4" not in out and "Metalúrgica Gerdau" in out
    assert "MRVE3" not in out and "MRV" in out
    assert "ROXO34" not in out and "Nubank" in out
    assert "MXRF11" not in out and "Maxi Renda" in out
    for ruido in ("(InfoMoney)", "(via Bloomberg)", "(Reuters)", "(Fonte: NeoFeed)"):
        assert ruido not in out
    for legitimo in ("(HTML5)", "(HTTP3)", "(MPEG4)", "(2026)", "(EUA)", "(US$ 10 bi)", "(IPCA)", "(+2,5%)", "(AP)"):
        assert legitimo in out

    qa = auditar_markdown_qa(out, nome="Fechamento de Caixa #188")
    assert not any(a["codigo"] == "citacao_veiculo_parentese" for a in qa["alertas"])


def test_pilar1_eliminacao_enquete_e_alerta_residual():
    from espelho_magico.consolidacao import extrair_data_de_texto
    from espelho_magico.validacao import aplicar_dupla_verificacao, auditar_markdown_qa

    chamadas = []

    def fake_gerar(_ctx, _prompt):
        chamadas.append(True)
        return "## Enquete do Dia\n\nPergunta?\n\n- A\n- B\n- C\n- D"

    md_pt = (
        "# 6 de dezembro de 2026\n\n"
        "## Economia fecha em alta\n\nIbovespa avançou 1,5% com fluxo estrangeiro.\n\n"
        "## Enquete do Dia\n\nQual tema venceu?\n\n- Bolsa\n- Dólar\n- Juros\n- Nada\n"
    )
    out_pt, rel_pt = aplicar_dupla_verificacao(md_pt, idioma="pt", gerar=fake_gerar, extrair_data=extrair_data_de_texto)
    assert not chamadas
    assert "Enquete do Dia" not in out_pt
    assert "Economia fecha em alta" in out_pt

    md_en = (
        "# December 6, 2026\n\n"
        "## Markets Rally\n\nStocks climbed 1.5% on Friday.\n\n"
        "## Daily Poll\n\nWho wins?\n\n- Bulls\n- Bears\n"
    )
    out_en, _ = aplicar_dupla_verificacao(md_en, idioma="en", gerar=fake_gerar, extrair_data=extrair_data_de_texto)
    assert not chamadas
    assert "Daily Poll" not in out_en
    assert "Markets Rally" in out_en

    qa_res = auditar_markdown_qa(md_pt, nome="Fechamento de Caixa #190")
    codigos_res = {a["codigo"] for a in qa_res["alertas"]}
    assert "enquete_residual" in codigos_res
    assert "sem_enquete_final" not in codigos_res

    qa_limpo = auditar_markdown_qa(out_pt, nome="Fechamento de Caixa #190")
    assert "sem_enquete_final" not in {a["codigo"] for a in qa_limpo["alertas"]}


def test_pilar2_filtro_quadros_visuais_newsletter_preserva_noticias_ia():
    from espelho_magico.consolidacao import extrair_data_de_texto, remover_quadros_visuais_newsletter
    from espelho_magico.validacao import aplicar_dupla_verificacao

    md = (
        "# 6 de dezembro de 2026\n\n"
        "## OpenAI lança modelo gerador de imagens e vídeo em 4K\n\n"
        "A nova ferramenta permite gerar imagens fotorrealistas e vídeo em 60 quadros por segundo.\n"
        "O acesso começa para assinantes corporativos por US$ 30 mensais.\n\n"
        "## Real ou IA?\n\n"
        "Veja as fotos da semana e tente adivinhar qual imagem foi feita por IA e qual é real.\n"
        "Clique na imagem para votar na sua resposta!\n\n"
        "## Adivinhe qual imagem foi feita por IA\n\n"
        "Compare a foto A com a foto B e clique na foto verdadeira antes de ver o gabarito.\n\n"
        "## Giro de Notícias\n\n"
        "- Startup brasileira levanta R$ 40 milhões para automação industrial.\n"
        "### Spot the AI photo\n"
        "Guess which photo is AI generated and click to vote.\n"
        "Clique aqui para escolher a imagem real.\n"
    )
    sanitizado = remover_quadros_visuais_newsletter(md)
    assert "## OpenAI lança modelo gerador de imagens e vídeo em 4K" in sanitizado
    assert "gerar imagens fotorrealistas" in sanitizado
    assert "Startup brasileira levanta R$ 40 milhões" in sanitizado
    assert "Real ou IA?" not in sanitizado
    assert "Adivinhe qual imagem foi feita por IA" not in sanitizado
    assert "Spot the AI photo" not in sanitizado
    assert "Clique na imagem para votar" not in sanitizado
    assert "Clique aqui para escolher a imagem real" not in sanitizado

    final, rel = aplicar_dupla_verificacao(md, entrada=md, idioma="pt", extrair_data=extrair_data_de_texto)
    assert "## OpenAI lança modelo gerador de imagens e vídeo em 4K" in final
    assert "Real ou IA?" not in final
    assert "Spot the AI photo" not in final
    assert any(c.regra.startswith("Ruído") for c in rel.checagens)


def test_pilar3_roleta_anti_repeticao_mega_edicao_e_nao_mutacao_renderizar_prompts(tmp_path):
    import random

    from espelho_magico import config
    from espelho_magico.prompt_renderer import (
        carregar_historico_dinamicas,
        salvar_prompt_edicao,
        sortear_dinamicas_programa,
        validar_todas_combinacoes_prompts,
    )

    hist_path = tmp_path / "hist_roleta.json"
    rng = random.Random(42)
    anteriores_pt = None
    for n_ed in range(320, 324):
        ids, _ = sortear_dinamicas_programa(
            "Boletim Fora de Ordem",
            idioma="pt",
            caminho_historico=hist_path,
            persistir=True,
            rng=rng,
        )
        if anteriores_pt is not None:
            for slot in ("abertura", "atrito", "conducao", "assinatura", "saideira"):
                assert ids[slot] != anteriores_pt[slot]
        anteriores_pt = ids

    hist_salvo = carregar_historico_dinamicas(hist_path)
    assert "boletim fora de ordem" in hist_salvo

    anteriores_en = None
    for n_ed in range(90, 94):
        arq, prompt_txt = salvar_prompt_edicao(
            "The Out of Order Dispatch",
            tmp_path / "prompts_out",
            f"The Out of Order Dispatch #{n_ed}.md",
            rng=rng,
        )
        assert arq.exists()
        assert len(prompt_txt) <= 4500
        atual = carregar_historico_dinamicas(config.HISTORICO_DINAMICAS_PATH)["the out of order dispatch"]
        if anteriores_en is not None:
            for slot in ("abertura", "atrito", "conducao", "assinatura", "saideira"):
                assert atual[slot] != anteriores_en[slot]
        anteriores_en = atual

    # mega_edicao=True aumenta peso de metralhadora_de_fatos quando elegivel
    hist_mega = tmp_path / "hist_mega.json"
    rng_mega = random.Random(123)
    cont_metralhadora = 0
    for i in range(200):
        # Forca anterior = ritmo_cadenciado antes de cada sorteio para metralhadora_de_fatos ser sempre elegivel
        hist_mega.write_text('{"gol contra": {"abertura": "gancho_choque", "atrito": "choque_de_lentes", "conducao": "ritmo_cadenciado", "assinatura": "hype_ou_golpe", "saideira": "trofeu_cara_de_pau"}}\n', encoding="utf-8")
        ids_m, _ = sortear_dinamicas_programa(
            "Gol Contra",
            idioma="pt",
            caminho_historico=hist_mega,
            persistir=False,
            mega_edicao=True,
            rng=rng_mega,
        )
        if ids_m["conducao"] == "metralhadora_de_fatos":
            cont_metralhadora += 1
    assert cont_metralhadora > 100, f"metralhadora_de_fatos esperado ~67% com peso 2x vs 1x, obteve {cont_metralhadora}/200"

    # validar_todas_combinacoes_prompts nao cria nem altera HISTORICO_DINAMICAS_PATH
    snapshot_antes = (
        Path(config.HISTORICO_DINAMICAS_PATH).read_text(encoding="utf-8")
        if Path(config.HISTORICO_DINAMICAS_PATH).exists()
        else None
    )
    resumo = validar_todas_combinacoes_prompts()
    assert len(resumo) == 10
    snapshot_depois = (
        Path(config.HISTORICO_DINAMICAS_PATH).read_text(encoding="utf-8")
        if Path(config.HISTORICO_DINAMICAS_PATH).exists()
        else None
    )
    assert snapshot_antes == snapshot_depois


def test_pilar3_pior_caso_todas_360_combinacoes_prompts_abaixo_4500():
    from espelho_magico.prompt_renderer import (
        carregar_config_programas,
        listar_combinacoes_dinamicas,
        renderizar_prompt_programa,
        validar_todas_combinacoes_prompts,
    )

    resumo = validar_todas_combinacoes_prompts()
    assert len(resumo) == 10
    for nome, stats in resumo.items():
        assert stats["combos"] >= 1000, f"{nome} combos inesperados: {stats['combos']}"
        assert stats["max"] <= 4500, f"{nome} passou de 4500 chars: {stats['max']}"
        assert stats["max_expandido"] <= 4500, f"{nome} expandido passou de 4500 chars: {stats['max_expandido']}"

    cfg = carregar_config_programas()
    combos_pt = listar_combinacoes_dinamicas("pt")
    combos_en = listar_combinacoes_dinamicas("en")
    assert len(combos_pt) >= 1500 and len(combos_en) >= 1500

    todos_programas = [*cfg["programas"].keys(), *cfg["prompts_externos"].keys()]
    assert len(todos_programas) == 10

    for prog in todos_programas:
        combos = combos_en if prog in cfg["prompts_externos"] else combos_pt
        for _ids, textos in combos[:150]:
            txt = renderizar_prompt_programa(prog, dinamicas_forcadas=textos, persistir_dinamicas=False)
            assert len(txt) <= 4500, f"{prog} excedeu 4500 chars ({len(txt)})"
            assert "{" not in txt and "}" not in txt
            if prog == "The Out of Order Dispatch":
                assert "VOCAL-GENDER LOCK" in txt
                assert "Daily Poll" not in txt
                assert "NEVER invent/quote fake listener messages" in txt
                assert "lollipops" in txt and "bit the dust" in txt
                assert "Wall Street Journal" in txt and "Semafor" in txt and "UBS" in txt and "Circana" in txt
                assert "Zero sexual violence/rape (even metaphors" in txt
                assert "pedophilia" in txt and "defamation" in txt
                assert "Spotify" in txt and "Central do Caos" in txt
                assert "[MALE HOST]" in txt and "[FEMALE HOST]" in txt
            else:
                assert "PERSONAS (TRAVA VOCAL" in txt
                assert "Enquete do Dia" not in txt
                assert "PROIBIDO inventar mensagens de ouvintes" in txt
                assert "foi de arrasta" in txt
                assert "zero violência sexual/estupro" in txt.lower()
                assert "atores mirins" in txt
                assert "difamação" in txt and "pedofilia" in txt
                assert "Spotify" in txt and "Central do Caos" in txt
                assert "[APRESENTADORA (VOZ FEMININA)]" in txt and "[APRESENTADOR (VOZ MASCULINA)]" in txt


def test_v31_bloqueia_enquetes_comentarios_leitores_e_preserva_pesquisas_reais():
    from espelho_magico.consolidacao import (
        extrair_data_de_texto,
        remover_enquetes_e_feedback_newsletter,
    )
    from espelho_magico.validacao import aplicar_dupla_verificacao, auditar_markdown_qa

    md = (
        "# 7 de dezembro de 2026\n\n"
        "## Pesquisa Datafolha aponta empate técnico na eleição presidencial\n\n"
        "Levantamento do Datafolha entrevistou 2.500 eleitores em 140 municípios com margem de erro de 2 pontos.\n\n"
        "## Pew Research survey finds 62% of remote workers resist office mandates\n\n"
        "A Pew Research poll of 4,100 US workers measured workplace flexibility across sectors.\n\n"
        "## Levantamento do IBGE mostra queda no desemprego no terceiro trimestre\n\n"
        "A taxa recuou para 6,4% segundo pesquisa nacional divulgada pelo IBGE.\n\n"
        "## Voz dos Ouvintes\n\n"
        "Pesquisa de imparcialidade com 1.475 votos: Esquerda 8%, Direita 7%, Imparcial 85%.\n"
        "- Comentário de leitor: \"Comprei o livro da newsletter por R$ 80 e gostei muito.\"\n\n"
        "## Pesquisa interna sobre a edição\n\n"
        "Em enquete sobre quem foi o melhor treinador do ano, os leitores votaram assim:\n"
        "- Abel Ferreira (47% dos votos): \"O melhor!\"\n"
        "- Artur Jorge (23% dos votos): \"Craque da distribuição de coletes!\"\n\n"
        "## Giro de Notícias\n\n"
        "- BC manteve taxa básica sem alterações na reunião de ontem.\n"
        "### Avaliação da Edição\n"
        "Os leitores avaliaram a edição anterior e comentaram sobre o livro de R$ 80.\n"
    )

    limpo = remover_enquetes_e_feedback_newsletter(md)
    assert "## Pesquisa Datafolha aponta empate técnico na eleição presidencial" in limpo
    assert "## Pew Research survey finds 62% of remote workers resist office mandates" in limpo
    assert "## Levantamento do IBGE mostra queda no desemprego no terceiro trimestre" in limpo
    assert "BC manteve taxa básica" in limpo
    assert "1.475 votos" not in limpo
    assert "livro da newsletter por R$ 80" not in limpo
    assert "melhor treinador do ano" not in limpo
    assert "Avaliação da Edição" not in limpo

    final, _rel = aplicar_dupla_verificacao(md, entrada=md, idioma="pt", extrair_data=extrair_data_de_texto)
    assert "Datafolha" in final and "Pew Research" in final and "IBGE" in final
    assert "Voz dos Ouvintes" not in final
    assert "1.475" not in final
    assert "R$ 80" not in final
    assert "Abel Ferreira (47% dos votos)" not in final

    qa = auditar_markdown_qa(md, nome="Boletim Fora de Ordem #342")
    assert "audiencia_newsletter_residual" in {a["codigo"] for a in qa["alertas"]}


def test_v31_dispatch_en_trava_genero_vocal_fontes_lollipops_e_regras_roleta():
    from espelho_magico.prompt_renderer import (
        carregar_dinamicas,
        renderizar_prompt_programa,
        validar_todas_combinacoes_prompts,
    )

    din = carregar_dinamicas()
    for slot, mapa in din["en"].items():
        for mod_id, texto in mapa.items():
            assert "FEMALE HOST" in texto and "MALE HOST" in texto, f"en.{slot}.{mod_id} precisa citar ambos por genero"
            assert "[WOMAN]" not in texto and "[MAN]" not in texto and "one host" not in texto.lower()

    assert "NEVER number/ordinals" in din["en"]["saideira"]["salva_ou_queima"]
    assert "PROIBIDO numerar ou usar ordinais" in din["pt"]["saideira"]["salva_ou_queima"]

    txt_en = renderizar_prompt_programa("The Out of Order Dispatch", persistir_dinamicas=False)
    assert "VOCAL-GENDER LOCK" in txt_en
    assert "MALE HOST (man's voice)" in txt_en
    assert "FEMALE HOST (woman's voice)" in txt_en
    assert "lollipops" in txt_en
    for fonte in ("Wall Street Journal", "Bloomberg", "Reuters", "NYT", "Semafor", "UBS", "Circana"):
        assert fonte in txt_en
    assert "Quizzes:" not in txt_en

    resumo = validar_todas_combinacoes_prompts()
    for prog, stats in resumo.items():
        assert stats["max"] <= 4500, f"{prog} acima de 4500: {stats['max']}"

    # Cobertura ortogonal de 100% dos módulos individuais de todos os slots PT (o teto do produto cartesiano
    # completo já é auditado acima por `validar_todas_combinacoes_prompts()`, evitando 38.400 logs redundantes).
    listas_slots_pt = [
        (slot, list(mapa.values()))
        for slot, mapa in din["pt"].items()
        if isinstance(mapa, dict) and mapa
    ]
    n_amostras_ortogonais = max(len(vals) for _, vals in listas_slots_pt)
    mapa_slot_para_chave = {
        "abertura": "DINAMICA_ABERTURA",
        "atrito": "DINAMICA_ATRITO",
        "conducao": "DINAMICA_CONDUCAO",
        "quadro": "QUADRO_ASSINATURA",
        "saideira": "DINAMICA_SAIDEIRA",
        "fecho": "DINAMICA_FECHO",
    }
    for idx_o in range(n_amostras_ortogonais):
        textos_pt = {
            mapa_slot_para_chave[slot]: vals[idx_o % len(vals)]
            for slot, vals in listas_slots_pt
            if slot in mapa_slot_para_chave
        }
        txt_boletim = renderizar_prompt_programa(
            "Boletim Fora de Ordem",
            dinamicas_forcadas=textos_pt,
            persistir_dinamicas=False,
            emitir_log=False,
        )
        assert len(txt_boletim) <= 4500
        assert "PROIBIDO numerar ou usar ordinais" in txt_boletim
        assert "Quiz:" not in txt_boletim
        assert "zero violência sexual/estupro" in txt_boletim.lower()


def test_v32_blindagem_menores_trava_vocal_pt_e_rigor_pautas_curtas():
    from espelho_magico.prompt_renderer import (
        carregar_config_programas,
        carregar_dinamicas,
        renderizar_todos_programas,
    )

    cfg = carregar_config_programas()
    din = carregar_dinamicas()
    for slot, mapa in din["pt"].items():
        for mod_id, texto in mapa.items():
            assert "APRESENTADORA" in texto and "APRESENTADOR" in texto, f"pt.{slot}.{mod_id} precisa citar ambos explicitamente"
            assert "[MULHER]" not in texto and "[HOMEM]" not in texto

    for prog, dados in cfg["programas"].items():
        assert "FOCO_E_RITMO" in dados and "HOMEM" in dados and "MULHER" in dados, f"{prog} incompleto"
    for mod_id, texto in din["pt"]["atrito"].items():
        assert "APRESENTADOR" in texto and "APRESENTADORA" in texto, f"pt.atrito.{mod_id} sem trava"

    assert "The Direct" in cfg["programas"]["Pipoca Vencida"]["PORTAIS_VETADOS"]

    todos = renderizar_todos_programas(incluir_externos=True)
    for nome, txt in todos.items():
        assert len(txt) <= 4500, f"{nome} excedeu 4500 ({len(txt)})"
        if nome == "The Out of Order Dispatch":
            assert "child actors" in txt and "children" in txt
        else:
            assert "APRESENTADORA (VOZ FEMININA)" in txt and "APRESENTADOR (VOZ MASCULINA)" in txt
            assert "crianças, adolescentes, personagens infantis ou atores mirins" in txt
            assert "edições curtas: direto" in txt.lower()
            assert "Não cravem suspeita como fato" in txt


def test_v32_prompts_divulgacao_spotify_e_reels_padrao_anti_ia():
    import re

    pasta = Path(__file__).resolve().parent.parent / "prompts"
    sp_pt = (pasta / "spotify_pt_br_universal.md").read_text(encoding="utf-8")
    sp_en = (pasta / "spotify_en_the_out_of_order_dispatch.md").read_text(encoding="utf-8")
    vid = (pasta / "video_curto_pt_br_universal.md").read_text(encoding="utf-8")
    leg = (pasta / "legenda_instagram_pt_br_universal.md").read_text(encoding="utf-8")

    for nome_arq, raw in (("sp_pt", sp_pt), ("sp_en", sp_en), ("vid", vid), ("leg", leg)):
        sem_trava = (
            raw.replace("nunca R\\$ ou US\\$", "")
            .replace("nunca R\\$/US\\$", "")
            .replace("never \\$ or US\\$", "")
            .replace("never CA\\$/US\\$", "")
        )
        assert "\\$" not in sem_trava, f"{nome_arq} não deve conter escape literal \\$ fora da trava"

    # Prompts copiáveis (Spotify PT/EN em 2 blocos text+html e Legenda IG em texto puro) sem emojis dentro do bloco
    rx_emoji = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
    for nome_arq, raw in (("sp_pt", sp_pt), ("sp_en", sp_en), ("leg", leg)):
        m = re.search(r"````text\s*\n(.*?)\n````" if "````text" in raw else r"```text\s*\n(.*?)\n```", raw, re.S)
        assert m is not None, f"{nome_arq} sem bloco text"
        bloco = m.group(1)
        assert not rx_emoji.search(bloco), f"{nome_arq} contém emoji proibido no bloco"
        assert "centraldocaos" in bloco.lower().replace(" ", "")

    assert "zero enquete/voto" in sp_pt
    assert "`|`" in sp_pt
    assert "zero polls/voting" in sp_en
    assert "`|`" in sp_en
    assert "Central do Caos" in sp_en and "Canadian English" in sp_en

    assert "PROIBIDO usar emojis" in leg
    assert "PROIBIDO citar enquete ou voto" in leg
    assert "#podcastbrasil" in leg

    assert "38s–48s" in vid and "95 a 120 palavras" in vid
    assert "ZERO palavrões pesados" in vid
    assert "piada sexual" in vid


def test_v32_enxugamento_resumo_sinopses_e_premiacoes_sem_falsos_positivos():
    from espelho_magico.consolidacao import (
        condensar_premiacoes_extensas,
        limpar_sinopses_repetidas_subsecoes,
        remover_bullets_resumo_redundantes,
        sanitizar_markdown_final,
    )

    # 1) Hackeando #224: remove bullets duplicados no topo quando corpo abaixo já detalha todos os números e fatos
    md_hack = (
        "# 7 de dezembro de 2026\n\n"
        "## LG retoma produção de baterias após ataque hacker\n\n"
        "- A LG Energy Solution desativou 15 fábricas em 6 de dezembro de 2026. Sete voltaram em 7 de dezembro.\n"
        "- Fornece para General Motors, Hyundai e Tesla no Canadá, Coreia do Sul e China.\n"
        "- Há suspeita de ransomware e receita de R$ 33 bilhões (30% do total em 2025).\n\n"
        "Um ataque hacker forçou a LG Energy Solution a suspender a produção de suas 15 fábricas de baterias após invasão em 6 de dezembro de 2026. "
        "Sete unidades já retomaram a operação e as demais devem voltar ao longo do dia.\n\n"
        "A empresa fornece baterias para General Motors, Hyundai e Tesla, com fábricas no Canadá, Coreia do Sul e China. "
        "Há suspeita de ransomware sem confirmação; as unidades geraram receita de R$ 33 bilhões em 2025, mais de 30% do total.\n"
    )
    sem_resumo = remover_bullets_resumo_redundantes(md_hack)
    assert "- A LG Energy Solution desativou 15 fábricas" not in sem_resumo
    assert "Um ataque hacker forçou a LG Energy Solution" in sem_resumo
    assert "R$ 33 bilhões em 2025" in sem_resumo

    # Bullets únicos (specs/preços ausentes do corpo) NÃO devem ser removidos
    md_specs = (
        "# 7 de dezembro de 2026\n\n"
        "## Novos notebooks chegam ao mercado\n\n"
        "- Modelo Base custa R$ 4.999 com 16 GB de RAM e tela de 14 polegadas.\n"
        "- Versão Pro custa R$ 8.499 com 32 GB de RAM.\n\n"
        "A fabricante apresentou a nova linha corporativa focada em autonomia de bateria e inteligência artificial local para empresas em todo o país.\n\n"
        "As vendas começam ainda neste mês pelo site oficial com entrega para todo o território nacional.\n"
    )
    assert "Modelo Base custa R$ 4.999" in remover_bullets_resumo_redundantes(md_specs)

    # 2) Pipoca #300: limpa repetição de sinopse e lembrete de data nas subseções ### preservando fatos inéditos
    md_ving = (
        "# 7 de dezembro de 2026\n\n"
        "## Vingadores: Doutor Destino ganha detalhes\n\n"
        "Os Vingadores, Thunderbolts, Wakandanos, Quarteto Fantástico e X-Men enfrentam o Doutor Destino (Robert Downey Jr.). "
        "O filme estreia em 16 de dezembro nos cinemas brasileiros e até 18 de dezembro em outros mercados.\n\n"
        "### Novo Teaser Destaca os X-Men\n\n"
        "Ciclope e Magneto ganham novas cenas de ação no teaser divulgado hoje.\n\n"
        "Para tentar conter a destruição e deter os planos de Victor Von Doom / Doutor Destino (Robert Downey Jr.), o grupo precisa unir forças com os Thunderbolts, Quarteto Fantástico, Wakandanos e os X-Men.\n\n"
        "### Kevin Feige nega uso de IA\n\n"
        "Em entrevista na Coreia do Sul, Kevin Feige garantiu que a Marvel não usa inteligência artificial em roteiros.\n\n"
        "Dirigido pelos Irmãos Russo, de Ultimato (2019), a estreia de Vingadores: Doutor Destino está marcada para o próximo dia 16 de dezembro nos cinemas brasileiros e até 18 de dezembro fora.\n"
    )
    sem_sinopse_rep = limpar_sinopses_repetidas_subsecoes(md_ving)
    assert "Ciclope e Magneto ganham novas cenas" in sem_sinopse_rep
    assert "Kevin Feige garantiu que a Marvel não usa inteligência artificial" in sem_sinopse_rep
    assert sem_sinopse_rep.count("Quarteto Fantástico") == 1
    assert sem_sinopse_rep.count("16 de dezembro") == 1

    # 3) Premiação extensa (> 10 categorias) condensa preservando destaques narrativos; <= 8 categorias fica intacta
    cats = [f"### Categoria {i}\n\n- Filme {i}\n- Filme B{i}" for i in range(1, 14)]
    cats[0] = "### Melhor Filme de Drama\n\n- A Odisseia\n- Fjord"
    cats[1] = "### Melhor Série de Drama\n\n- The Pitt\n- Slow Horses"
    md_prem = (
        "# 7 de dezembro de 2026\n\n"
        "## Globo de Ouro 2027: indicados\n\n"
        "A cerimônia acontece em 10 de janeiro de 2027.\n\n"
        + "\n\n".join(cats)
        + "\n\n### Nicolas Cage é indicado\n\nNicolas Cage recebeu sua sexta indicação ao Globo de Ouro por Spider-Noir no Prime Video.\n"
    )
    cond = condensar_premiacoes_extensas(md_prem, max_categorias=8)
    assert cond.count("\n### ") <= 9  # max 8 categorias + 1 subseção narrativa
    assert "### Melhor Filme de Drama" in cond
    assert "### Nicolas Cage é indicado" in cond
    assert "Demais categorias (5):" in cond

    md_prem_curta = (
        "# 7 de dezembro de 2026\n\n"
        "## Globo de Ouro 2027: principais indicados\n\n"
        + "\n\n".join(cats[:6])
    )
    assert condensar_premiacoes_extensas(md_prem_curta, max_categorias=8).count("\n### ") == 6

    # Sanitizar final executa os 3 higienizadores sem quebrar o documento
    tudo_limpo = sanitizar_markdown_final(md_hack + "\n\n" + md_ving.split("\n\n", 1)[1], consolidar=False)
    assert "- A LG Energy Solution desativou 15 fábricas" not in tudo_limpo
    assert tudo_limpo.count("16 de dezembro") == 1


def test_v33_tom_descontraido_blacklist_jargao_cacoetes_e_veiculo_assunto():
    from espelho_magico.prompt_renderer import renderizar_prompt_programa, renderizar_todos_programas

    todos = renderizar_todos_programas(incluir_externos=True)
    for nome, txt in todos.items():
        assert len(txt) <= 4500, f"{nome} excedeu 4500 ({len(txt)})"
        assert "{" not in txt and "}" not in txt

    boletim = todos["Boletim Fora de Ordem"]
    assert "amigos em clima de mesa de bar" in boletim
    assert "Traduzam siglas em 1 frase" in boletim
    for jargao in (
        "obrigação fiduciária",
        "hipocrisia endêmica",
        "risco soberano",
        "pragmatismo calculista",
        "eficiência operacional",
        "alocação de capital",
        "causalidade",
        "ecossistema",
        "relação sobrevivencialista",
        "mitigar",
        "precificar",
    ):
        assert jargao in boletim
    for cacoete in ("Roda vinheta", "Solta a vinheta", "Tá valendo", "Gravando"):
        assert cacoete in boletim
    assert "MAS citem se for assunto da notícia" in boletim
    # Tom duro antigo removido de instrucao ativa
    assert "pragmático implacável" not in boletim
    assert "humor sarcástico cortante e ceticismo" not in boletim

    en = renderizar_prompt_programa("The Out of Order Dispatch", persistir_dinamicas=False)
    assert "agile turns (let a firm argument breathe, zero lectures)" in en
    assert "Explain tech terms in 1 plain line" in en
    for jargao_en in (
        "fiduciary duty",
        "regulatory capture",
        "cost-benefit analysis",
        "return on invested capital",
        "resource allocation",
        "systemic fragility",
        "market efficiency",
        "deploying capital",
    ):
        assert jargao_en in en
    for cacoete_en in ("Roll the intro", "Hit the jingle", "Cue the music", "We're live", "Recording"):
        assert cacoete_en in en
    assert "EXCEPT when the outlet itself IS the protagonist/subject of the story" in en


def test_v33_dispatch_en_alinhamento_male_cinico_e_female_pratica():
    from espelho_magico.prompt_renderer import carregar_dinamicas, renderizar_prompt_programa

    en = renderizar_prompt_programa("The Out of Order Dispatch", persistir_dinamicas=False)
    assert "MALE HOST (man's voice) = cynical friend; FEMALE HOST (woman's voice) = grounded practical friend" in en
    assert "MALE HOST (man's voice): cynical, sarcastic friend" in en
    assert "ALWAYS leads the final Spotify CTA" in en
    assert "FEMALE HOST (woman's voice): grounded, practical friend" in en
    assert "ALWAYS lands the final short sign-off" in en
    assert "alternate freely who drops the fact/number and who lands the jab" in en
    assert "[MALE HOST]" in en and "[FEMALE HOST]" in en and "Spotify" in en

    din = carregar_dinamicas()
    assert "FEMALE HOST drops today's wildest fact" in din["en"]["abertura"]["gancho_choque"]
    assert "MALE HOST fires 1 blunt question" in din["en"]["abertura"]["pergunta_seca_na_lata"]
    assert "FEMALE HOST holds" in din["en"]["atrito"]["advogado_do_diabo_firme"]
    assert "FEMALE HOST snaps save or burn" in din["en"]["saideira"]["salva_ou_queima"]


def test_v33_reconciliacao_nao_gera_falso_positivo_em_detalhamentos_multi_item():
    # Regressao Boletim Fora de Ordem #343: detalhamento fiscal com varios itens na mesma sentenca e contexto tributario
    md_fiscal = (
        "# 8 de dezembro de 2026\n\n"
        "## Haddad anuncia ajuste de R$ 22 bi sem mexer em benefícios\n\n"
        "**Do lado da arrecadação:** A conta fica com as BIG TECHs (R$ 7 bi), com grandes produtores rurais, "
        "que passam a pagar IR mínimo de 10% sobre renda acima de R$ 600 mil por ano (R$ 6 bi), e com os bancos, "
        "que veem a CSLL, imposto sobre o lucro, subir de **20% para 25%** (R$ 5 bi).\n\n"
        "- Já o IOF sobre ativos virtuais e bets deve render R$ 4 bi.\n"
    )
    reconc_fiscal, info_fiscal = reconciliar_conflitos_factuais_detalhado(md_fiscal, idioma="pt", num_fontes=2)
    assert info_fiscal["conflitos_detectados"] == []
    assert "Nota editorial sobre estimativas" not in reconc_fiscal

    # Conflito real em lote multi-fonte sobre o mesmo sujeito/métrica dentro do mesmo bloco continua detectado
    md_conflito_real = (
        "# 8 de dezembro de 2026\n\n"
        "## Superprodução muda de orçamento\n\n"
        "O orçamento do longa ficou em US$ 120 milhões segundo os dados iniciais.\n\n"
        "Após refilmagens, o orçamento do longa subiu para US$ 210 milhões.\n"
    )
    reconc_real, info_real = reconciliar_conflitos_factuais_detalhado(md_conflito_real, idioma="pt", num_fontes=2)
    assert any(c["tipo"] == "estimativa_numero" for c in info_real["conflitos_detectados"])
    assert "Nota editorial sobre estimativas" in reconc_real


def test_prompts_renderizados_sem_duplicacao_cabecalho_e_sem_exemplos_datados():
    import re
    from espelho_magico.prompt_renderer import (
        carregar_config_programas,
        listar_combinacoes_dinamicas,
        renderizar_prompt_programa,
    )

    cfg = carregar_config_programas()
    combos_pt = listar_combinacoes_dinamicas("pt")
    combos_en = listar_combinacoes_dinamicas("en")
    todos_programas = [*cfg["programas"].keys(), *cfg["prompts_externos"].keys()]
    rx_datados = re.compile(r"\b(?:Letterboxd|CSLL|RSA|ransomware|spread)\b", re.I)

    for prog in todos_programas:
        combos = combos_en if prog in cfg["prompts_externos"] else combos_pt
        for _ids, textos in combos[:150]:
            txt = renderizar_prompt_programa(prog, dinamicas_forcadas=textos, persistir_dinamicas=False)
            assert len(txt) <= 4500, f"{prog} excedeu 4500 chars ({len(txt)})"
            assert "{" not in txt and "}" not in txt
            low = txt.lower()
            assert "mesa de bar: mesa de bar" not in low
            assert "mesa de bar: happy hour" not in low
            assert "banco não é ong" not in low
            assert not rx_datados.search(txt), f"{prog} ainda contem exemplo datado: {rx_datados.search(txt).group(0)}"


def test_v331_trava_anti_cifrao_escapado_e_tema_do_corte_divulgacao():
    pasta = Path(__file__).resolve().parent.parent / "prompts"
    sp_pt = (pasta / "spotify_pt_br_universal.md").read_text(encoding="utf-8")
    sp_en = (pasta / "spotify_en_the_out_of_order_dispatch.md").read_text(encoding="utf-8")
    leg = (pasta / "legenda_instagram_pt_br_universal.md").read_text(encoding="utf-8")

    trava_pt = "PROIBIDO escapar cifrão com barra invertida (escreva R$ ou US$, nunca R\\$ ou US\\$)."
    trava_sp_pt = "Zero cifrão escapado (use R$/US$, nunca R\\$/US\\$)."
    trava_sp_en = "Zero escaped currency signs (use CA$/US$, never CA\\$/US\\$)."

    assert trava_sp_pt in sp_pt
    assert trava_pt in leg
    assert trava_sp_en in sp_en
    assert 'Se o campo "TEMA DO CORTE:" ao final estiver preenchido, foque 100% nessa pauta' in leg
    assert "TEMA DO CORTE (opcional — se preenchido, foque 100% nesta pauta e nunca inclua este rótulo na saída):" in leg


def test_v34_frente1_e_frente2_vinculo_soberania_quiz_gravidade_e_sem_quarta_parede():
    from espelho_magico import config
    from espelho_magico.prompt_renderer import renderizar_todos_programas

    extracao_md = (config.PROMPTS_DIR / "espelho_magico.md").read_text(encoding="utf-8")
    unificacao_md = (config.PROMPTS_DIR / "unificacao.md").read_text(encoding="utf-8")

    for doc in (extracao_md, unificacao_md):
        assert "(Time A)" in doc and "(Time B)" in doc
        assert "NUNCA chute" in doc
        assert "citar literalmente" in doc
        assert "PROIBIDO" in doc
        assert "consequência causal ou tática" in doc
        assert "rigor factual absoluto em denúncias" in doc

    todos = renderizar_todos_programas(incluir_externos=True)
    assert len(todos) == 10
    for nome, txt in todos.items():
        assert len(txt) <= 4500, f"{nome} excedeu 4500 chars ({len(txt)})"
        assert "{" not in txt and "}" not in txt
        if nome == "The Out of Order Dispatch":
            assert "Quizzes:" not in txt
            assert "Today's sources override old memory on rosters, clubs, coaches, roles, and owners" in txt
            assert "In complaints/crises, report only written facts" in txt
            assert '"literal answer", "literal question"' in txt
        else:
            assert "Quiz:" not in txt
            assert "Elencos, clubes, técnicos, cargos e donos de hoje prevalecem" in txt
            assert "Em crises/denúncias, só o escrito" in txt
            assert '"resposta literal", "pergunta literal"' in txt


def test_v37_espelho_prompts_enxutos_e_dedup_paragrafos_intra_secao():
    from espelho_magico import config
    from espelho_magico.consolidacao import deduplicar_paragrafos_intra_secao

    pt_txt = (config.PROMPTS_DIR / "espelho_magico.md").read_text(encoding="utf-8")
    en_txt = (config.PROMPTS_DIR / "espelho_magico_en.md").read_text(encoding="utf-8")
    assert len(pt_txt) <= 12000
    assert len(en_txt) <= 8000
    for trava_pt in ("(Time A)", "(Time B)", "NUNCA chute", "citar literalmente", "PROIBIDO", "consequência causal ou tática", "rigor factual absoluto em denúncias"):
        assert trava_pt in pt_txt
    for trava_en in (
        "100% English",
        "literally cites",
        "NEVER guess",
        "NEVER attach generic type/category tags",
        "NEVER invent causal or tactical consequences",
        "strict factual accuracy in complaints",
    ):
        assert trava_en in en_txt
    for vazamento_pt in ("(Time A)", "citar literalmente", "NUNCA chute", "PROIBIDO", "consequência causal ou tática", "rigor factual absoluto"):
        assert vazamento_pt not in en_txt

    md_dup = (
        "# 8 de dezembro de 2026\n\n"
        "## Estreia de Série na HBO\n\n"
        "A plataforma confirmou que a nova série estreia no catálogo internacional com oito episódios gravados em Londres pela equipe principal.\n\n"
        "A plataforma confirmou nesta manhã que a nova série estreia no catálogo internacional com oito episódios gravados em Londres pela equipe principal.\n\n"
        "Além disso, o orçamento total atingiu US$ 140 milhões para a temporada de estreia em 2027.\n"
    )
    limpo = deduplicar_paragrafos_intra_secao(md_dup)
    assert limpo.count("catálogo internacional com oito episódios gravados em Londres") == 1
    assert "US$ 140 milhões" in limpo


def test_v351_remove_enquete_ouvintes_em_aspas_do_dia_e_preserva_institutos():
    from espelho_magico.consolidacao import (
        extrair_data_de_texto,
        remover_enquetes_e_feedback_newsletter,
    )
    from espelho_magico.validacao import aplicar_dupla_verificacao

    md = (
        "# 8 de dezembro de 2026\n\n"
        "## Pesquisa Datafolha aponta vantagem de treinador\n\n"
        "Pesquisa Datafolha entrevistou 2.000 torcedores com margem de erro de 2 pontos.\n\n"
        "## Aspas do Dia\n\n"
        "Na enquete com os ouvintes sobre \"Qual o melhor técnico do futebol brasileiro no Século 21?\", "
        "69% de vocês votaram em Abel Ferreira.\n\n"
        "Em outra consulta ao público, os resultados foram divididos: 55% votaram \"Não\" e 45% votaram \"Sim\" para o questionamento do dia.\n"
    )

    limpo = remover_enquetes_e_feedback_newsletter(md)
    assert "Pesquisa Datafolha" in limpo
    assert "enquete com os ouvintes" not in limpo
    assert "consulta ao público" not in limpo
    assert "Aspas do Dia" not in limpo

    final, _ = aplicar_dupla_verificacao(md, entrada=md, idioma="pt", extrair_data=extrair_data_de_texto)
    assert "Pesquisa Datafolha" in final
    assert "enquete com os ouvintes" not in final
    assert "69% de vocês" not in final
    assert "55% votaram" not in final


def test_v351_deduplica_tour_de_manchetes_contra_h2_preservando_fatos_novos():
    from espelho_magico.consolidacao import deduplicar_giros_contra_manchetes, sanitizar_markdown_final

    md = (
        "# 8 de dezembro de 2026\n\n"
        "## Ricardinho assume diretoria de futebol do Corinthians\n\n"
        "O Corinthians anunciou Ricardinho como seu novo diretor de futebol.\n\n"
        "## Seattle Seahawks atropelam Dallas Cowboys na NFL\n\n"
        "Em confronto da NFL, o Seattle Seahawks venceu o Dallas Cowboys com atuação dominante.\n\n"
        "## Tour de Manchetes\n\n"
        "### Investimento no Liverpool\n\n"
        "Jeff Bezos e Eduardo Saverin receberam aval para comprar 38% do Liverpool.\n\n"
        "### Mudanças no Corinthians\n\n"
        "O comentarista esportivo Ricardinho deixou oficialmente a Globo para assumir o cargo de executivo de futebol do Corinthians. "
        "O ex-jogador substituirá Marcelo Paz apenas em janeiro.\n\n"
        "### NFL: Demissão nos Chargers e Vitória dos Seahawks\n\n"
        "O Los Angeles Chargers anunciou a demissão do coordenador ofensivo Mike McDaniel após campanha 1-11 sem chances de playoffs. "
        "Em outra partida da rodada de segunda-feira, o Seattle Seahawks venceu o Dallas Cowboys por 36 a 10, acumulando 208 jardas terrestres.\n\n"
        "### Giro Rápido\n\n"
        "- A delegação do Palmeiras desembarcou no Catar para o Mundial.\n"
    )

    dedup = deduplicar_giros_contra_manchetes(md)
    assert "## Ricardinho assume diretoria de futebol do Corinthians" in dedup
    assert "### Mudanças no Corinthians" not in dedup
    assert "Marcelo Paz" not in dedup
    assert "Investimento no Liverpool" in dedup
    assert "Mike McDaniel" in dedup
    assert "Seattle Seahawks venceu o Dallas Cowboys por 36 a 10" not in dedup
    assert "delegação do Palmeiras desembarcou no Catar" in dedup

    san = sanitizar_markdown_final(md, consolidar=True, idioma="pt")
    assert "### Mudanças no Corinthians" not in san
    assert "Mike McDaniel" in san
    assert "Seattle Seahawks venceu o Dallas Cowboys por 36 a 10" not in san


def test_v371_reconciliacao_nao_compara_orcamentos_de_obras_distintas_nem_fonte_unica():
    from espelho_magico.consolidacao import (
        identificar_secoes_multifonte,
        reconciliar_conflitos_factuais_detalhado,
    )

    md_a24_subsecoes = (
        "# Ata de Reunião #135 — terça-feira, 8 de dezembro de 2026\n\n"
        "## A24\n\n"
        "### Trajetória e estratégia de mercado\n\n"
        "*Moonlight*, por exemplo, contou com estimativas de orçamento de US$ 1.5 milhão para o estúdio A24.\n\n"
        "### Ambições e novos investimentos\n\n"
        "A adaptação do videogame *Elden Ring*, da A24, tem orçamento próximo de US$ 200 milhões.\n"
    )
    # Em fonte única (default num_fontes=1) e em multi-fonte sem sobreposição de sujeito, retorna 0 conflitos
    res_def, info_def = reconciliar_conflitos_factuais_detalhado(md_a24_subsecoes, idioma="pt")
    res_mf, info_mf = reconciliar_conflitos_factuais_detalhado(md_a24_subsecoes, idioma="pt", num_fontes=2)
    assert info_def["conflitos_detectados"] == []
    assert info_mf["conflitos_detectados"] == []
    assert "Nota editorial" not in res_def and "Nota editorial" not in res_mf

    # Mesmo dentro da mesma subseção (sem ###), obras distintas na janela imediata NÃO viram conflito
    md_a24_mesmo_bloco = (
        "# 8 de dezembro de 2026\n\n"
        "## A24\n\n"
        "*Moonlight*, por exemplo, contou com estimativas de orçamento de US$ 1,5 milhão para o estúdio A24.\n\n"
        "Já a adaptação de *Elden Ring* feita pela A24 tem orçamento próximo de US$ 200 milhões.\n"
    )
    res_blk, info_blk = reconciliar_conflitos_factuais_detalhado(md_a24_mesmo_bloco, idioma="pt", num_fontes=2)
    assert info_blk["conflitos_detectados"] == []
    assert "Nota editorial" not in res_blk

    # Conflito real entre 2 fontes sobre o MESMO sujeito/métrica dispara apenas em num_fontes >= 2
    md_mesmo_sujeito = (
        "# 8 de dezembro de 2026\n\n"
        "## Adaptação nos cinemas\n\n"
        "A adaptação do jogo *Elden Ring* teve orçamento inicial estimado em US$ 120 milhões.\n\n"
        "Segundo relatório paralelo, a produção de *Elden Ring* exige orçamento de US$ 200 milhões.\n"
    )
    _, info_uma_fonte = reconciliar_conflitos_factuais_detalhado(md_mesmo_sujeito, idioma="pt", num_fontes=1)
    assert info_uma_fonte["conflitos_detectados"] == []

    res_duas, info_duas = reconciliar_conflitos_factuais_detalhado(md_mesmo_sujeito, idioma="pt", num_fontes=2)
    assert len(info_duas["conflitos_detectados"]) == 1
    assert info_duas["conflitos_detectados"][0]["tipo"] == "estimativa_numero"
    assert "Nota editorial sobre estimativas" in res_duas

    # identificar_secoes_multifonte restringe reconciliação apenas ao tema que realmente cruza >= 2 fontes
    md_misto = (
        "# 8 de dezembro de 2026\n\n"
        "## A24\n\n"
        "Conteúdo exclusivo da fonte 1 sobre A24.\n\n"
        "## OpenAI\n\n"
        "OpenAI anunciou contrato de US$ 10 bilhões.\n"
    )
    fontes = [
        "Especial A24 com Moonlight e Elden Ring. Parceria da OpenAI com bancos.",
        "OpenAI fecha acordo bilionário e detalha metas corporativas.",
    ]
    secoes_multi = identificar_secoes_multifonte(md_misto, fontes)
    assert "openai" in secoes_multi
    assert "a24" not in secoes_multi


def test_v371_escapar_cifroes_moeda_idempotente_preserva_codigo_e_auditoria_qa():
    from espelho_magico.consolidacao import escapar_cifroes_moeda_markdown
    from espelho_magico.validacao import _analisar_integridade, _numeros, auditar_markdown_qa

    md_original = (
        "# Ata de Reunião #135 — terça-feira, 8 de dezembro de 2026\n\n"
        "## Mercado e Orçamentos\n\n"
        "A empresa enfrenta multa de R$ 1 milhão, podendo subir para R$ 10 milhões. "
        "*Moonlight* custou US$ 1.5 milhão enquanto *Elden Ring* chega a US$ 200 milhões, "
        "com ingresso básico a $100 (ou desconto de ($50)) e taxa canadense de CA$ 20.\n\n"
        "Trecho inline: `R$ 50 e US$ 99` e fórmula $$x + y$$ preservados.\n\n"
        "```python\n"
        "preco = 'US$ 100 e R$ 250'\n"
        "```\n"
    )

    escapado = escapar_cifroes_moeda_markdown(md_original)
    assert r"R\$ 1 milhão" in escapado
    assert r"R\$ 10 milhões" in escapado
    assert r"US\$ 1.5 milhão" in escapado
    assert r"US\$ 200 milhões" in escapado
    assert r"\$100" in escapado
    assert r"(\$50)" in escapado
    assert r"CA\$ 20" in escapado
    assert "`R$ 50 e US$ 99`" in escapado
    assert "preco = 'US$ 100 e R$ 250'" in escapado
    assert "$$x + y$$" in escapado
    assert "\\\\$" not in escapado

    # Idempotência estrita: segunda passada é no-op
    assert escapar_cifroes_moeda_markdown(escapado) == escapado

    # Integridade numérica e QA continuam 100% funcionais sobre o Markdown escapado
    assert _numeros(escapado) == _numeros(md_original)
    pct, _, faltantes, _, _ = _analisar_integridade(md_original, escapado)
    assert pct == 100 and not faltantes

    qa = auditar_markdown_qa(escapado, nome="Ata de Reunião #135")
    assert all(a["nivel"] not in ("erro", "aviso") for a in qa["alertas"])


def test_v372_realinhamento_e_gate_anexacao_gta_onimusha_vingadores_panico_sonic():
    from espelho_magico.consolidacao import (
        consolidar_secoes_mesmo_assunto_detalhado,
        realinhar_subsecoes_desalinhadas_detalhado,
    )
    from espelho_magico.validacao import _anexacao_faz_sentido, dividir_secoes

    # 1) Controle Quebrado #300: subseções de GTA VI presas em ## Onimusha: Way of the Sword
    md_controle = (
        "# Controle Quebrado #300 — terça-feira, 8 de dezembro de 2026\n\n"
        "## GTA VI\n\n"
        "### Decisão de descartar tarefas cotidianas\n\n"
        "A Rockstar Games desistiu de minijogos burocráticos em *GTA VI* antes da estreia.\n\n"
        "## Onimusha: Way of the Sword\n\n"
        "### Marca de 2 milhões de unidades vendidas\n\n"
        "A Capcom anunciou que Onimusha: Way of the Sword superou 2 milhões de unidades acompanhando Musashi em Kyoto.\n\n"
        "### Atualização com correções de missões e gráficos\n\n"
        "A desenvolvedora Rockstar Games lançou a terceira atualização de pós-lançamento para GTA VI com melhorias gráficas.\n\n"
        "### Orçamento e produção\n\n"
        "Rob Nelson, da Rockstar North, contestou a ideia de orçamento de US$ 1 bilhão para GTA VI com apoio da Take-Two Interactive.\n"
    )
    out_ctrl, info_ctrl = realinhar_subsecoes_desalinhadas_detalhado(md_controle)
    assert len(info_ctrl["redirecionadas"]) == 2
    _, secs_ctrl = dividir_secoes(out_ctrl)
    por_tit_ctrl = {s["titulo"]: "\n".join(s["linhas"]) for s in secs_ctrl}
    assert "### Atualização com correções de missões e gráficos" in por_tit_ctrl["GTA VI"]
    assert "### Orçamento e produção" in por_tit_ctrl["GTA VI"]
    assert "### Marca de 2 milhões de unidades vendidas" in por_tit_ctrl["Onimusha: Way of the Sword"]
    assert "GTA VI" not in por_tit_ctrl["Onimusha: Way of the Sword"]

    # 2) Pipoca Vencida #301: subseções de Doutor Destino em X-Men e Pânico 8 + Mockbuster Doomsday Avengers em Sonic 4
    md_pipoca = (
        "# Pipoca Vencida #301 — terça-feira, 8 de dezembro de 2026\n\n"
        "## Vingadores: Doutor Destino\n\n"
        "Em *Vingadores: Doutor Destino*, Victor Von Doom (Robert Downey Jr.) usa a Feiticeira Escarlate contra os heróis.\n\n"
        "### Discurso de Thor foi escrito na véspera da gravação\n\n"
        "Chris Hemsworth contou bastidores de *Vingadores: Doutor Destino*.\n\n"
        "## X-Men\n\n"
        "Inde Navarrette destacou Vampira em *X-Men* (2028), ao lado de Christopher Abbott (Professor X) na fase Krakoa.\n\n"
        "### Roteiro do reboot está concluído\n\n"
        "Lee Sung Jin e Joanna Calo finalizaram o roteiro inspirado em Krakoa.\n\n"
        "### Robert Downey Jr. sobre o papel de vilão\n\n"
        "Robert Downey Jr. comentou interpretar o Doutor Destino com máscara durante todo o filme.\n\n"
        "### Simu Liu rebate rumores sobre filmagens\n\n"
        "O ator Simu Liu negou que o elenco não tenha se reunido no set principal.\n\n"
        "### Trilha sonora e tema principal\n\n"
        "Sienna Spiro lançou releitura como single principal da trilha sonora.\n\n"
        "## Pânico 8\n\n"
        "As filmagens de *Pânico 8* começam em março com Neve Campbell (Sydney Prescott) e Courteney Cox.\n\n"
        "### Bruxas da Latvéria e Haazareth Emerald\n\n"
        "Colecionável da Hot Toys revelou codinome ligado a Victor Von Doom, Doutor Destino e Feiticeira Escarlate.\n\n"
        "### Participações especiais e bastidores\n\n"
        "Winston Duke citou Hugh Jackman (Wolverine) e Paul Rudd indicou Tom Holland.\n\n"
        "## Sonic 4: O Filme\n\n"
        "### Primeiro trailer e teaser oficial anunciados\n\n"
        "Paramount divulgou prévia de *Sonic 4: O Filme* com Dr. Robotnik e Metal Sonic.\n\n"
        "### Mockbuster Doomsday Avengers pega carona no lançamento da Marvel\n\n"
        "O estúdio The Asylum produziu *Doomsday Avengers*, lançado no mesmo dia de *Vingadores: Doutor Destino*.\n"
    )
    out_pip, info_pip = realinhar_subsecoes_desalinhadas_detalhado(md_pipoca)
    assert len(info_pip["redirecionadas"]) == 5
    assert len(info_pip["promovidas"]) == 1
    _, secs_pip = dividir_secoes(out_pip)
    por_tit_pip = {s["titulo"]: "\n".join(s["linhas"]) for s in secs_pip}

    ving_txt = por_tit_pip["Vingadores: Doutor Destino"]
    for sub_ving in (
        "### Robert Downey Jr. sobre o papel de vilão",
        "### Simu Liu rebate rumores sobre filmagens",
        "### Trilha sonora e tema principal",
        "### Bruxas da Latvéria e Haazareth Emerald",
        "### Participações especiais e bastidores",
    ):
        assert sub_ving in ving_txt

    assert "### Roteiro do reboot está concluído" in por_tit_pip["X-Men"]
    assert "Doutor Destino" not in por_tit_pip["X-Men"]
    assert "Bruxas da Latvéria" not in por_tit_pip["Pânico 8"]
    assert "### Primeiro trailer e teaser oficial anunciados" in por_tit_pip["Sonic 4: O Filme"]
    assert "Doomsday Avengers" not in por_tit_pip["Sonic 4: O Filme"]
    assert "Mockbuster Doomsday Avengers pega carona no lançamento da Marvel" in por_tit_pip

    # 3) Gate determinístico _anexacao_faz_sentido bloqueia BAFTA sob GTA VI e anexação quando obra rival existe no doc
    _, secs_gate = dividir_secoes(
        "# 8 de dezembro de 2026\n\n"
        "## GTA VI\n\n"
        "A Rockstar prepara o lançamento de *GTA VI*.\n\n"
        "## Indicados ao BAFTA Games Awards 2027\n\n"
        "Lista de finalistas inclui vários títulos, com *GTA VI* entre os citados.\n\n"
        "## Onimusha: Way of the Sword\n\n"
        "Capcom supera 2 milhões de cópias em *Onimusha*.\n\n"
        "## Orçamento e produção\n\n"
        "Rob Nelson detalhou os custos de *GTA VI* na Rockstar North.\n\n"
        "## Vingadores: Doutor Destino\n\n"
        "Irmãos Russo dirigem o longa com Doutor Destino.\n\n"
        "## Pânico 8\n\n"
        "Neve Campbell retorna em *Pânico 8*.\n\n"
        "## Bruxas da Latvéria e Haazareth Emerald\n\n"
        "Victor Von Doom, o Doutor Destino, fecha pacto místico.\n"
    )
    por_g = {s["titulo"]: s for s in secs_gate}
    assert _anexacao_faz_sentido(por_g["GTA VI"], por_g["Indicados ao BAFTA Games Awards 2027"], todas_secoes=secs_gate) is False
    assert _anexacao_faz_sentido(por_g["Onimusha: Way of the Sword"], por_g["Orçamento e produção"], todas_secoes=secs_gate) is False
    assert _anexacao_faz_sentido(por_g["Pânico 8"], por_g["Bruxas da Latvéria e Haazareth Emerald"], todas_secoes=secs_gate) is False

    # Também não pode fundir na consolidação normal
    cons_out, _ = consolidar_secoes_mesmo_assunto_detalhado(out_ctrl)
    assert "## Onimusha: Way of the Sword" in cons_out
    assert "## GTA VI" in cons_out


def test_v372_remove_descricao_imagem_pre_limpeza_sanitizacao_e_alerta_qa():
    from espelho_magico.consolidacao import sanitizar_markdown_final
    from espelho_magico.html_cleaner import html_para_markdown, limpar_linhas
    from espelho_magico.validacao import auditar_markdown_qa

    vazamento_real = (
        "[Descrição da Imagem: Duas telas de celular lado a lado. À esquerda, notificações da "
        "Central da Família aparecem na tela bloqueada. À direita, o alerta aberto exibe um escudo "
        "e orientações em inglês sobre golpes.]"
    )
    html_hack = f"""
    <html><body>
        <h1>8 de dezembro de 2026</h1>
        <h2>Instagram vai avisar pais quando menores interagirem com possíveis golpistas</h2>
        <p>O recurso exibe alertas automáticos aos responsáveis sempre que detectar contatos suspeitos.</p>
        <p>{vazamento_real}</p>
        <p>[Image description: Mobile alert screen with shield icon.]</p>
        <p>[Foto: Divulgação Meta]</p>
        <img src="https://img.example/tela.png" alt="Tela do celular com alerta" />
    </body></html>
    """
    pre_limpo = html_para_markdown(html_hack)
    assert "Duas telas de celular" not in pre_limpo
    assert "[Descrição da Imagem:" not in pre_limpo
    assert "[Image description:" not in pre_limpo
    assert "[Foto:" not in pre_limpo
    assert "[Imagem:" not in pre_limpo
    assert "alertas automáticos aos responsáveis" in pre_limpo

    assert "Duas telas de celular" not in limpar_linhas(f"Texto.\n\n{vazamento_real}\n")

    md_com_vazamento = (
        "# Hackeando o Problema #225 — terça-feira, 8 de dezembro de 2026\n\n"
        "## Instagram vai avisar pais quando menores interagirem com possíveis golpistas\n\n"
        "O recurso notifica responsáveis sobre perfis suspeitos de fraude.\n\n"
        f"{vazamento_real}\n\n"
        "[Imagem: Captura ilustrativa do alerta]\n"
    )
    qa_com = auditar_markdown_qa(md_com_vazamento, nome="Hackeando o Problema #225")
    assert any(a["codigo"] == "descricao_imagem_residual" for a in qa_com["alertas"])

    sanitizado = sanitizar_markdown_final(md_com_vazamento, consolidar=False, idioma="pt")
    assert "[Descrição da Imagem:" not in sanitizado
    assert "[Imagem:" not in sanitizado
    assert "O recurso notifica responsáveis" in sanitizado

    qa_limpo = auditar_markdown_qa(sanitizado, nome="Hackeando o Problema #225")
    assert not any(a["codigo"] == "descricao_imagem_residual" for a in qa_limpo["alertas"])
