"""Testes offline da v5.6: blindagem de nomes compostos/papel, regras estruturais QA e auditor semântico."""
import json

from espelho_magico import config, consolidacao, grounding, pipeline, validacao


# ---------------------------------------------------------------------------
# Frente 1: Blindagem do vinculador de entidades (nomes compostos + papel)
# ---------------------------------------------------------------------------


def test_v56_grounding_protege_nomes_compostos_e_papel_incompativel(monkeypatch):
    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)
    md = (
        "# Gol Contra #223 — terça-feira, 15 de dezembro de 2026\n\n"
        "## Herói do Palmeiras pede ajuda\n\n"
        "Betinho afirmou que tentou contato com o técnico Luiz Felipe Scolari, mas não obteve resposta.\n\n"
        "## Mercado e Bastidores\n\n"
        "O jovem atacante Sergio Castellón del Campo, o Caste, assinou com o clube espanhol.\n"
    )

    # Extrator não deve fatiar nomes compostos nem truncar partículas 'del'
    cands = grounding.extrair_entidades_ambiguas(md, perfil="esportes")
    nomes_cands = [c["nome"] for c in cands]
    assert "Luiz Felipe Scolari" in nomes_cands
    assert "Sergio Castellón del Campo" in nomes_cands
    assert "Luiz Felipe" not in nomes_cands
    assert "Sergio Castellón" not in nomes_cands

    # Mesmo se vierem subnomes parciais ou papel incompatível no retorno da busca, aplica bloqueios
    confirmadas_ruins = [
        {"nome": "Luiz Felipe", "vinculo": "Monaco", "papel": "atleta", "confianca": "alta"},
        {"nome": "Luiz Felipe Scolari", "vinculo": "Monaco", "papel": "atleta", "confianca": "alta"},
        {"nome": "Sergio Castellón", "vinculo": "Real Madrid", "confianca": "alta"},
        {"nome": "Sergio Castellón del Campo", "vinculo": "Real Madrid", "confianca": "alta"},
    ]
    out, det = grounding.aplicar_vinculos_entidades(md, confirmadas_ruins)
    assert "Luiz Felipe (Monaco) Scolari" not in out
    assert "Luiz Felipe Scolari (Monaco)" not in out
    assert "Sergio Castellón (Real Madrid) del Campo" not in out
    assert "Sergio Castellón del Campo (Real Madrid)" in out
    assert det["ignorados_fronteira_nome_composto"]
    assert det["ignorados_papel_incompativel"]

    # Na âncora de topo, somente o vínculo válido e coerente deve constar
    out_anc, info_anc = grounding.enriquecer_vinculos_entidades_detalhado(
        md,
        programa="Gol Contra",
        idioma="pt",
        ativo=True,
        consultor=lambda *_a, **_kw: confirmadas_ruins,
    )
    assert "Luiz Felipe (Monaco)" not in out_anc
    assert "Sergio Castellón del Campo (Real Madrid)" in out_anc
    assert info_anc["injetados"] == ["Sergio Castellón del Campo -> (Real Madrid)"]


# ---------------------------------------------------------------------------
# Frente 2: Múltiplos Giros, parágrafo órfão em RESULTADOS, eco e ### desconexo
# ---------------------------------------------------------------------------


def test_v56_unifica_multiplos_giros_e_detecta_duplicacao_secoes():
    md_dup = (
        "# Boletim Fora de Ordem #350 — terça-feira, 15 de dezembro de 2026\n\n"
        "## Política\n\n"
        "O Congresso aprovou a pauta econômica desta terça-feira com 310 votos.\n\n"
        "## Giro Rápido\n\n"
        "- **Amazônia:** Morre aos 94 anos o cacique Raoni Metuktire.\n\n"
        "## Giro de Notícias\n\n"
        "### Tecnologia\n\n"
        "- **OpenAI Skydive:** Ferramenta controla Mac por voz a 300 cliques por minuto.\n"
    )
    qa_antes = validacao.auditar_markdown_qa(
        md_dup, nome="Boletim Fora de Ordem #350", idioma="pt", programa="Boletim Fora de Ordem"
    )
    assert any(a["codigo"] == "giro_duplicado_secoes" and a["nivel"] == "erro" for a in qa_antes["alertas"])

    unif, info_unif = consolidacao.unificar_secoes_giro_duplicadas(md_dup)
    assert info_unif["unificadas"] == 1
    assert "## Giro de Notícias" not in unif
    assert "cacique Raoni Metuktire" in unif
    assert "### Tecnologia" in unif
    assert "OpenAI Skydive" in unif
    qa_dep = validacao.auditar_markdown_qa(
        unif, nome="Boletim Fora de Ordem #350", idioma="pt", programa="Boletim Fora de Ordem"
    )
    assert not any(a["codigo"] == "giro_duplicado_secoes" for a in qa_dep["alertas"])


def test_v56_detecta_paragrafo_orfao_resultados_e_giro_requentando_e_promove_h3():
    md_orfao_e_eco = (
        "# Gol Contra #223 — terça-feira, 15 de dezembro de 2026\n\n"
        "## RESULTADOS RECENTES (14/12/2026)\n\n"
        "### NFL\n\n"
        "- Jacksonville Jaguars 27 x 9 Pittsburgh Steelers\n\n"
        "As estatísticas mostram 84,8% nos passes certos e xG de 0,30 sem dono.\n\n"
        "## Leila Pereira alcança 3 milhões de seguidores\n\n"
        "A presidente do Palmeiras ganhou elogios do técnico Rubén Darío Insúa, do San Lorenzo, que "
        "destacou a final da Copa do Brasil e a Copa Intercontinental em menos de 72 horas.\n\n"
        "## Herói do título do Palmeiras em 2012 pede ajuda\n\n"
        "Betinho revelou dificuldades após sair do Altos (PI) em junho de 2026 e sobrevive de jogos de várzea e conta de luz atrasada.\n\n"
        "## Giro Rápido\n\n"
        "- **Betinho (Ex-Palmeiras):** O ex-atacante revelou que sua conta de luz chegou a R$ 660,73 pelo ar-condicionado do filho.\n"
        "- **Altos (PI):** O clube piauiense enfrenta disputa com o atacante Betinho desde junho de 2026.\n"
        "- **Rubén Darío Insúa (San Lorenzo):** O técnico destacou a sequência de Copa do Brasil e Copa Intercontinental em menos de 72 horas.\n"
    )
    qa = validacao.auditar_markdown_qa(md_orfao_e_eco, nome="Gol Contra #223", idioma="pt", programa="Gol Contra")
    cods = {a["codigo"]: a["nivel"] for a in qa["alertas"]}
    assert cods.get("paragrafo_orfao_resultados") == "erro"
    assert cods.get("giro_requenta_pauta_principal") == "erro"

    # Consolidação remove os 3 bullets requentados e limpa o cabeçalho ## Giro Rápido vazio
    limpo_giro = consolidacao.deduplicar_giros_contra_manchetes(md_orfao_e_eco)
    assert "## Giro Rápido" not in limpo_giro

    # Subseção desconexa Apple dentro de Global Security deve ser promovida automaticamente
    md_en = (
        "# The Out of Order Dispatch #96 — Tuesday, December 15, 2026\n\n"
        "## Global Security and Sabotage Concerns\n\n"
        "Investigators are examining Russian sabotage suspicions after an explosion at Serbia's Prva Iskra arms plant killed 14 people.\n\n"
        "### Apple Delays AI Features Over Privacy\n\n"
        "Apple is pausing Siri Recap and Live Rewind on the Apple Watch following customer backlash over continuous listening.\n"
    )
    realinhado, info_r = consolidacao.realinhar_subsecoes_desalinhadas_detalhado(md_en)
    assert info_r["promovidas"]
    assert "\n## Apple Delays AI Features Over Privacy\n" in realinhado

    # Instituições públicas amplas e países em comum (Polícia Federal / STF / Edson Fachin / AI + Canada) não devem gerar falso positivo
    md_inst_ok = (
        "# Boletim Fora de Ordem #350 — terça-feira, 15 de dezembro de 2026\n\n"
        "## Novo protocolo para emissão de passaportes\n\n"
        "A Polícia Federal mudou a regra para emissão emergencial de documentos de viagem em aeroportos.\n\n"
        "## Restrição de delegados e militares nos gabinetes do STF\n\n"
        "O ministro Edson Fachin determinou novas regras de acesso e crachás para visitantes no tribunal.\n\n"
        "## Giro Rápido\n\n"
        "- **Investigação:** Paulo Guedes recusou prestar depoimento à Polícia Federal sobre suposta pirâmide.\n"
        "- **Disputa Jurídica:** A AGU pediu a Edson Fachin no STF para barrar o afastamento do diretor-geral.\n"
    )
    qa_inst = validacao.auditar_markdown_qa(
        md_inst_ok, nome="Boletim Fora de Ordem #350", idioma="pt", programa="Boletim Fora de Ordem"
    )
    assert not any(a["codigo"] == "giro_requenta_pauta_principal" for a in qa_inst["alertas"])
    limpo_inst = consolidacao.deduplicar_giros_contra_manchetes(md_inst_ok)
    assert "Paulo Guedes recusou prestar depoimento" in limpo_inst
    assert "AGU pediu a Edson Fachin" in limpo_inst


# ---------------------------------------------------------------------------
# Frente 3: Auditor Semântico de Consistência Pré-Drive + Auto-Reparo
# ---------------------------------------------------------------------------


def test_v56_auditor_semantico_e_integracao_auto_reparo_pipeline(tmp_path, monkeypatch):
    md_bugado = (
        "# Gol Contra #223 — terça-feira, 15 de dezembro de 2026\n\n"
        "## Copa da Liga Inglesa\n\n"
        "O Manchester City enfrenta o Facebook nesta terça-feira (15). O torneio começou hoje e segue até amanhã, após iniciar ontem e terminar hoje.\n"
    )

    def mock_auditor(payload, prompt_sys):
        dados = json.loads(payload)
        assert "15 de dezembro de 2026" in dados["data_edicao"]
        assert "contradicao_temporal" in prompt_sys and "entidade_corrompida" in prompt_sys
        return json.dumps({
            "erros": [
                {"codigo": "contradicao_temporal", "secao": "## Copa da Liga Inglesa", "msg": "Diz começar hoje e ontem."},
                {"codigo": "contradicao_numerica", "secao": "## Copa da Liga Inglesa", "msg": "Total incompatível."},
                {"codigo": "entidade_corrompida", "secao": "## Copa da Liga Inglesa", "msg": "Manchester City enfrenta o Facebook."},
                {"codigo": "redundancia_interna", "secao": "## Copa da Liga Inglesa", "msg": "Parágrafo repetido."},
            ]
        }), "gemini-3-flash-preview"

    alertas_sem, meta = validacao.auditar_consistencia_semantica_detalhado(
        md_bugado, idioma="pt", chamador_json=mock_auditor
    )
    assert meta["sucesso"] is True and meta["erros_encontrados"] == 4
    assert {a["codigo"] for a in alertas_sem} == validacao.CODIGOS_AUDITOR_SEMANTICO

    # Fail-safe em erro de JSON/API
    alertas_err, meta_err = validacao.auditar_consistencia_semantica_detalhado(
        md_bugado, idioma="pt", chamador_json=lambda *_: ("{quebrado", "gemini")
    )
    assert alertas_err == [] and meta_err["sucesso"] is False

    # Integração completa no Pipeline pré-Drive: Auditor -> auto_reparar_qa_cirurgico -> upload
    class FakeGeminiAuditor:
        def gerar_json(self, _payload, _prompt, **_kw):
            return json.dumps({
                "erros": [{
                    "codigo": "entidade_corrompida",
                    "secao": "## Copa da Liga Inglesa",
                    "msg": "'Manchester City enfrenta o Facebook' é botão social vazado.",
                }]
            }), "gemini-3-flash-preview"

    class ExtratorFake:
        gemini = FakeGeminiAuditor()

        def resetar_modelos_usados(self):
            pass

        def obter_modelos_usados(self):
            return ["gemini-3-flash-preview"]

        def extrair(self, conteudo, _prompt, **_kw):
            if "<problemas_qa>" in conteudo:
                assert "entidade_corrompida" in conteudo
                return (
                    "# Gol Contra #223 — terça-feira, 15 de dezembro de 2026\n\n"
                    "## Copa da Liga Inglesa\n\n"
                    "O Manchester City entra em campo nesta terça-feira (15) pelas quartas de final da Copa da Liga Inglesa com os brasileiros Allan e Vitor Reis.\n\n"
                    "O técnico Pep Guardiola avalia rodar o elenco em partida eliminatória decisiva no Etihad Stadium, buscando manter a sequência invicta na temporada inglesa.\n"
                )
            return (
                "# Gol Contra #223 — terça-feira, 15 de dezembro de 2026\n\n"
                "## Copa da Liga Inglesa\n\n"
                "O Manchester City enfrenta o Facebook nesta terça-feira (15) pelas quartas de final da Copa da Liga Inglesa com os brasileiros Allan e Vitor Reis.\n\n"
                "O técnico Pep Guardiola avalia rodar o elenco em partida eliminatória decisiva no Etihad Stadium, buscando manter a sequência invicta na temporada inglesa.\n"
            )

    monkeypatch.setattr(config, "QA_AUDITOR_SEMANTICO_ATIVO", True)
    monkeypatch.setattr(config, "QA_AUTO_REPARO_ATIVO", True)
    monkeypatch.setattr(config, "QA_AUTO_REPARO_MAX_TENTATIVAS", 1)
    monkeypatch.setattr(config, "DUPLA_PASSAGEM_REVISAO", False)
    monkeypatch.setattr(config, "GROUNDING_ENTIDADES_ATIVO", False)
    monkeypatch.setattr(config, "MEMORIA_EDITORIAL_ATIVO", False)
    monkeypatch.setattr(pipeline, "registrar_metrica", lambda *a, **kw: None)
    monkeypatch.setattr(pipeline, "registrar_qa_programa", lambda *a, **kw: None)
    monkeypatch.setattr(pipeline, "registrar_fontes_processadas", lambda *a, **kw: None)
    monkeypatch.setattr(pipeline, "registrar_edicao_processada", lambda *a, **kw: None)

    uploads = []
    monkeypatch.setattr(
        pipeline,
        "upload_para_drive",
        lambda _srv, caminho, nome_final, **_kw: uploads.append((nome_final, caminho.read_text(encoding="utf-8"))) or "fid-223",
    )

    pipe = pipeline.Pipeline(
        pipeline.Opcoes(
            dry_run=False,
            interativo=False,
            sem_ui=True,
            forcar=True,
            sem_som=True,
            verificar_web=False,
            sem_memoria=True,
        ),
        ExtratorFake(),
        drive_service=object(),
        gmail_service=None,
    )
    pipe.pasta_saida = tmp_path / "out"
    pipe.pasta_historico = tmp_path / "hist"
    pipe.pasta_prompts_temp = tmp_path / "prompts"
    pipe.pasta_cache_partes = tmp_path / "cache"
    pipe.caminho_controle_fontes = tmp_path / "controle_fontes.json"
    pipe.caminho_controle_edicoes = tmp_path / "controle_edicoes.json"
    pipe.caminho_historico_pautas = tmp_path / "historico_pautas.json"
    pipe.caminho_historico_dinamicas = tmp_path / "historico_dinamicas.json"
    pipe.caminho_controle_noticias = tmp_path / "controle_noticias.json"
    pipe.caminho_memoria_editorial = tmp_path / "mem.db"
    pipe.salvar_prompt = False
    pipe.usar_memoria_editorial = False

    cfg = pipeline.ConfigGrupo(
        chave="tns sports",
        emails=[{
            "id": None,
            "data": "Tue, 15 Dec 2026 12:00:00 +0000",
            "assunto": "tns sports",
            "conteudo_html": "<h2>Copa da Liga Inglesa</h2><p>O Manchester City joga nesta terça-feira (15) pelas quartas com Allan e Vitor Reis.</p>",
            "eh_html": True,
            "remetente": "sports@thenews.com.br",
        }],
        titulo_base="Gol Contra",
        nome_final="Gol Contra #223.md",
    )
    # Isola coleta ESPN/agenda para manter o teste 100% offline
    monkeypatch.setattr(pipeline.futebol, "coletar_resultados", lambda: ("", None))
    monkeypatch.setattr(pipeline, "resolver_resultados_agenda_anterior_detalhado", lambda r, **_kw: (r, {}))

    res = pipe.executar([cfg])
    assert res[0].status == "ok"
    assert len(uploads) == 1
    assert "Facebook" not in uploads[0][1]
    assert "quartas de final da Copa da Liga Inglesa" in uploads[0][1]
