"""Testes offline da v5.5: Juiz Semântico em lote, giro_sem_bullets e auto-reparo QA pré-Drive."""
import json

from espelho_magico import config, memoria_editorial, pipeline, validacao


# ---------------------------------------------------------------------------
# Frente 1: Juiz Semântico de Memória em Lote
# ---------------------------------------------------------------------------


def test_v55_juiz_semantico_aprova_legitimos_e_rejeita_falsos_positivos_em_lote(tmp_path):
    db_path = tmp_path / "memoria_v55.db"

    hist_hack = (
        "# Hackeando o Problema #221 — quarta-feira, 02 de dezembro de 2026\n\n"
        "## Malware TZRat rouba telas de usuários\n\n"
        "O TZRat envia imagens da tela em tempo real sem exibir o aviso de compartilhamento.\n\n"
        "# Hackeando o Problema #225 — terça-feira, 08 de dezembro de 2026\n\n"
        "## Meta lança assistente de IA Muse conectado ao WhatsApp\n\n"
        "O Muse é o novo assistente pessoal de inteligência artificial da Meta projetado para atuar conectado ao WhatsApp e Instagram.\n\n"
        "# Hackeando o Problema #227 — quinta-feira, 10 de dezembro de 2026\n\n"
        "## Falha crítica na biblioteca Python orjson preocupa desenvolvedores\n\n"
        "Vulnerabilidades ainda sem correção na biblioteca orjson foram detalhadas por pesquisadores de segurança nesta semana.\n"
    )
    memoria_editorial.indexar_markdown_memoria(
        hist_hack.split("# Hackeando o Problema #225")[0],
        nome_arquivo="Hackeando o Problema #221.md",
        caminho_db=db_path,
    )
    memoria_editorial.indexar_markdown_memoria(
        "# Hackeando o Problema #225" + hist_hack.split("# Hackeando o Problema #225")[1].split("# Hackeando o Problema #227")[0],
        nome_arquivo="Hackeando o Problema #225.md",
        caminho_db=db_path,
    )
    memoria_editorial.indexar_markdown_memoria(
        "# Hackeando o Problema #227" + hist_hack.split("# Hackeando o Problema #227")[1],
        nome_arquivo="Hackeando o Problema #227.md",
        caminho_db=db_path,
    )

    hist_ctrl = (
        "# Controle Quebrado #304 — sexta-feira, 11 de dezembro de 2026\n\n"
        "## Judas de Ken Levine ganha trailer focado em alianças\n\n"
        "Judas, o novo projeto de Ken Levine (criador de BioShock) e do estúdio Ghost Story, recebeu um trailer de gameplay.\n\n"
        "# Boletim Fora de Ordem #305 — sábado, 31 de outubro de 2026\n\n"
        "## De Hollywood à Wall Street\n\n"
        "Lady Gaga participou de uma campanha corporativa em Nova York durante eventos em Hollywood e Wall Street.\n"
    )
    memoria_editorial.indexar_markdown_memoria(
        hist_ctrl.split("# Boletim Fora de Ordem #305")[0],
        nome_arquivo="Controle Quebrado #304.md",
        caminho_db=db_path,
    )
    memoria_editorial.indexar_markdown_memoria(
        "# Boletim Fora de Ordem #305" + hist_ctrl.split("# Boletim Fora de Ordem #305")[1],
        nome_arquivo="Boletim Fora de Ordem #305.md",
        caminho_db=db_path,
    )

    md_hoje = (
        "# Hackeando o Problema #231 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## Malware TZRat reaparece em instaladores falsos do cliente Mailbird\n\n"
        "Instaladores adulterados do cliente de e-mail Mailbird passaram a distribuir o malware TZRat em máquinas Windows.\n\n"
        "## Pacote Python zotero-mcp-server baseado em orjson é sequestrado\n\n"
        "O pacote Python zotero-mcp-server que utiliza a biblioteca orjson foi comprometido para distribuir malware.\n\n"
        "## Riscos de privacidade e segurança no uso do agente de IA Muse da Meta\n\n"
        "O lançamento do agente Muse da Meta no Brasil levanta alertas sobre treinamento de modelos com dados pessoais.\n\n"
        "## Bastidores do remake de BioShock e a consultoria de Ken Levine\n\n"
        "Os desenvolvedores do remake de BioShock confirmaram que consultaram Ken Levine durante o projeto.\n\n"
        "## Lady Gaga em The Witcher 4 e os desafios do mundo aberto\n\n"
        "Sebastian Kalemba comentou a participação de Lady Gaga no jogo The Witcher 4 anunciada no TGA.\n"
    )

    chamadas = []

    def mock_juiz(payload_json, prompt_sys):
        dados = json.loads(payload_json)
        pares = dados["pares"]
        chamadas.append(len(pares))
        assert "aprovado" in prompt_sys and "resumo_limpo" in prompt_sys
        julgamentos = []
        for p in pares:
            tit_at = p["titulo_atual"].lower()
            tit_cand = p["candidato_titulo"].lower()
            if "muse" in tit_at and "muse" in tit_cand:
                julgamentos.append({
                    "indice": p["indice"],
                    "aprovado": True,
                    "resumo_limpo": "A Meta havia apresentado o Muse como assistente pessoal integrado ao WhatsApp e ao Instagram.",
                    "motivo": "Mesmo produto (Muse da Meta).",
                })
            elif "bioshock" in tit_at and "ken levine" in tit_cand:
                julgamentos.append({
                    "indice": p["indice"],
                    "aprovado": True,
                    "resumo_limpo": "Ken Levine já havia revelado trailer de seu novo projeto Judas pelo estúdio Ghost Story.",
                    "motivo": "Mesmo criador em projeto correlato.",
                })
            else:
                julgamentos.append({
                    "indice": p["indice"],
                    "aprovado": False,
                    "resumo_limpo": "",
                    "motivo": "Apenas coincidência superficial de malware/lib/celebridade.",
                })
        return json.dumps({"julgamentos": julgamentos}, ensure_ascii=False), "gemini-3-flash-preview"

    out, info = memoria_editorial.injetar_callbacks_memoria_detalhado(
        md_hoje,
        programa="Hackeando o Problema",
        edicao=231,
        data_iso="2026-12-14",
        caminho_db=db_path,
        idioma="pt",
        chamador_json=mock_juiz,
        max_callbacks=5,
    )

    assert len(chamadas) == 1  # 1 única chamada em lote por episódio
    assert info["juiz_semantico"]["acionado"] is True
    assert info["juiz_semantico"]["modelo"] == "gemini-3-flash-preview"
    assert info["juiz_semantico"]["aprovados"] == 2
    assert info["juiz_semantico"]["rejeitados"] >= 1
    assert "A Meta havia apresentado o Muse como assistente pessoal integrado ao WhatsApp e ao Instagram." in out
    assert "Ken Levine já havia revelado trailer de seu novo projeto Judas pelo estúdio Ghost Story." in out
    assert "Hackeando o Problema #221" not in out
    assert "Hackeando o Problema #227" not in out
    assert "De Hollywood à Wall Street" not in out


def test_v55_juiz_semantico_respeita_idioma_en_e_failsafe_em_erro_json(tmp_path, monkeypatch):
    db_path = tmp_path / "memoria_en_v55.db"
    md_hist = (
        "# The Out of Order Dispatch #90 — Monday, November 30, 2026\n\n"
        "## X-Men 2028 reboot casts Cyclops\n\n"
        "Marvel Studios confirmed early casting plans for Cyclops in the X-Men 2028 film.\n"
    )
    memoria_editorial.indexar_markdown_memoria(
        md_hist, nome_arquivo="The Out of Order Dispatch #90.md", caminho_db=db_path
    )

    md_en = (
        "# The Out of Order Dispatch #95 — Monday, December 14, 2026\n\n"
        "## Cyclops returns in Avengers Secret Wars before X-Men 2028\n\n"
        "Cyclops will feature in Secret Wars ahead of the X-Men 2028 reboot film.\n"
    )

    def mock_juiz_en(payload_json, prompt_sys):
        assert "100% English" in prompt_sys
        pares = json.loads(payload_json)["pares"]
        return json.dumps({
            "julgamentos": [{
                "indice": pares[0]["indice"],
                "aprovado": True,
                "resumo_limpo": "Marvel Studios previously confirmed Cyclops casting plans for the 2028 X-Men reboot.",
                "motivo": "Direct franchise continuity.",
            }]
        }), "gemini-3-flash-preview"

    out_ok, info_ok = memoria_editorial.injetar_callbacks_memoria_detalhado(
        md_en,
        programa="The Out of Order Dispatch",
        edicao=95,
        data_iso="2026-12-14",
        caminho_db=db_path,
        idioma="en",
        chamador_json=mock_juiz_en,
    )
    assert info_ok["juiz_semantico"]["aprovados"] == 1
    assert "> *Previously on edition #" in out_ok
    assert "Marvel Studios previously confirmed Cyclops casting plans" in out_ok

    # Em erro / JSON quebrado, fallback conservador descarta candidato abaixo do limiar alto
    monkeypatch.setattr(config, "MEMORIA_JUIZ_FALLBACK_SCORE_MINIMO", 99.0)

    def mock_juiz_quebrado(_payload, _prompt):
        return "{json invalido...", "gemini-3-flash-preview"

    out_fb, info_fb = memoria_editorial.injetar_callbacks_memoria_detalhado(
        md_en,
        programa="The Out of Order Dispatch",
        edicao=95,
        data_iso="2026-12-14",
        caminho_db=db_path,
        idioma="en",
        chamador_json=mock_juiz_quebrado,
    )
    assert info_fb["juiz_semantico"]["fallback_conservador"] is True
    assert info_fb["injetados"] == []
    assert "> *Previously on edition #" not in out_fb

    # Em dry_run sem chamador_json, não dispara chamada real à API
    chamado = {"count": 0}

    class FakeGemini:
        def gerar_json(self, *args, **kwargs):
            chamado["count"] += 1
            return "{}", "gemini"

    out_dry, info_dry = memoria_editorial.injetar_callbacks_memoria_detalhado(
        md_en,
        programa="The Out of Order Dispatch",
        edicao=95,
        data_iso="2026-12-14",
        caminho_db=db_path,
        idioma="en",
        gerenciador_gemini=FakeGemini(),
        dry_run=True,
    )
    assert chamado["count"] == 0
    assert info_dry["juiz_semantico"]["acionado"] is False


# ---------------------------------------------------------------------------
# Frente 2: giro_sem_bullets + auto-reparo QA cirúrgico pré-Drive
# ---------------------------------------------------------------------------


def test_v55_detectar_giro_sem_bullets_barra_prosa_e_aprova_bullets():
    md_prosa = (
        "# Controle Quebrado #307 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## Banimentos no Xbox\n\n"
        "A Microsoft confirmou que diversos jogadores foram suspensos incorretamente.\n\n"
        "## Giro Rápido\n\n"
        "### O Impacto e os Bastidores de GTA 6\n\n"
        "O lançamento de GTA 6 impulsionou RDR 2 e GTA 4 no Steam. Enquanto isso, documentos revelam GTA: Tokyo. "
        "No entanto, o jogo perdeu a nota 99 no Metacritic.\n\n"
        "### Indústria, Plataformas e Outros Lançamentos\n\n"
        "O Steam enfrenta uma crise de saturação com 5.467 jogos publicados apenas em novembro.\n"
    )
    qa_err = validacao.auditar_markdown_qa(
        md_prosa, nome="Controle Quebrado #307", idioma="pt", programa="Controle Quebrado"
    )
    erros_giro = [a for a in qa_err["alertas"] if a["codigo"] == "giro_sem_bullets"]
    assert len(erros_giro) == 1
    assert erros_giro[0]["nivel"] == "erro"

    md_bullets = (
        "# Controle Quebrado #307 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## Banimentos no Xbox\n\n"
        "A Microsoft confirmou que diversos jogadores foram suspensos incorretamente.\n\n"
        "## Giro Rápido\n\n"
        "### O Impacto e os Bastidores de GTA 6\n\n"
        "- **Red Dead Redemption 2 e GTA 4:** O lançamento de GTA 6 impulsionou RDR 2 e GTA 4 no Steam.\n"
        "- **GTA: Tokyo:** Documentos revelam o projeto cancelado GTA: Tokyo.\n"
        "- **Metacritic de GTA 6:** GTA 6 perdeu a nota 99 no Metacritic após análise mediana.\n\n"
        "### Indústria, Plataformas e Outros Lançamentos\n\n"
        "- **Saturação no Steam:** O Steam enfrenta crise com 5.467 jogos publicados em novembro.\n"
    )
    assert validacao.detectar_giro_sem_bullets(md_bullets) == []
    qa_ok = validacao.auditar_markdown_qa(
        md_bullets, nome="Controle Quebrado #307", idioma="pt", programa="Controle Quebrado"
    )
    assert not any(a["codigo"] == "giro_sem_bullets" for a in qa_ok["alertas"])


def test_v55_auto_reparar_qa_cirurgico_corrige_e_respeita_max_tentativas():
    md_defeituoso = (
        "# Controle Quebrado #307 — segunda-feira, 14 de dezembro de 2026\n\n"
        "## Banimentos no Xbox\n\n"
        "A Microsoft confirmou que jogadores foram suspensos após desbloquear conquista de GTA 6.\n\n"
        "## Giro Rápido\n\n"
        "O lançamento de GTA 6 levou GTA 4 a novos picos no Steam e a plataforma registrou 5.467 jogos em novembro.\n"
    )
    qa_ini = validacao.auditar_markdown_qa(
        md_defeituoso, nome="Controle Quebrado #307", idioma="pt", programa="Controle Quebrado"
    )
    chamadas_ia = {"n": 0}

    def mock_reparar_ok(payload, prompt_sys):
        chamadas_ia["n"] += 1
        assert "giro_sem_bullets" in payload
        assert "bullets atômicos" in prompt_sys
        return (
            "# Controle Quebrado #307 — segunda-feira, 14 de dezembro de 2026\n\n"
            "## Banimentos no Xbox\n\n"
            "A Microsoft confirmou que jogadores foram suspensos após desbloquear conquista de GTA 6.\n\n"
            "## Giro Rápido\n\n"
            "- **GTA 4 no Steam:** O lançamento de GTA 6 levou GTA 4 a novos picos no Steam.\n"
            "- **Saturação no Steam:** A plataforma registrou 5.467 jogos publicados em novembro.\n"
        )

    corrigido, info_rep = validacao.auto_reparar_qa_cirurgico(
        md_defeituoso,
        qa_ini["alertas"],
        idioma="pt",
        nome="Controle Quebrado #307",
        programa="Controle Quebrado",
        reparar_ia=mock_reparar_ok,
        max_tentativas=1,
    )
    assert chamadas_ia["n"] == 1
    assert info_rep["acionado"] is True
    assert info_rep["aceito"] is True
    assert info_rep["zerou_erros"] is True
    assert info_rep["depois_reparaveis"] == 0
    assert "- **GTA 4 no Steam:**" in corrigido

    # Respeita qa_auto_reparo_max_tentativas mesmo quando a IA não resolve
    tentativas_falha = {"n": 0}

    def mock_reparar_ruim(_payload, _prompt_sys):
        tentativas_falha["n"] += 1
        return md_defeituoso

    inalterado, info_fail = validacao.auto_reparar_qa_cirurgico(
        md_defeituoso,
        qa_ini["alertas"],
        idioma="pt",
        nome="Controle Quebrado #307",
        programa="Controle Quebrado",
        reparar_ia=mock_reparar_ruim,
        max_tentativas=1,
    )
    assert tentativas_falha["n"] == 1
    assert info_fail["aceito"] is False
    assert inalterado == md_defeituoso


def test_v55_pipeline_executa_auto_reparo_pre_drive(tmp_path, monkeypatch):
    class ExtratorFake:
        gemini = None

        def resetar_modelos_usados(self):
            pass

        def obter_modelos_usados(self):
            return ["gemini-3-flash-preview"]

        def extrair(self, conteudo, prompt, **_kwargs):
            if "<problemas_qa>" in conteudo:
                return (
                    "# Controle Quebrado #307 — segunda-feira, 14 de dezembro de 2026\n\n"
                    "## Banimentos no Xbox\n\n"
                    "A Microsoft confirmou que jogadores foram suspensos após desbloquear conquista de GTA 6 por US$ 70. "
                    "O sistema automático aplicou penalidades após denúncias em rede.\n\n"
                    "## Giro Rápido\n\n"
                    "- **GTA 4 no Steam:** O lançamento de GTA 6 impulsionou GTA 4 para novos picos no Steam.\n"
                    "- **Saturação no Steam:** O Steam registrou 5.467 jogos publicados em novembro.\n"
                )
            return (
                "# Controle Quebrado #307 — segunda-feira, 14 de dezembro de 2026\n\n"
                "## Banimentos no Xbox\n\n"
                "A Microsoft confirmou que jogadores foram suspensos após desbloquear conquista de GTA 6 por US$ 70. "
                "O sistema automático aplicou penalidades após denúncias em rede.\n\n"
                "## Giro Rápido\n\n"
                "O lançamento de GTA 6 impulsionou GTA 4 no Steam. Além disso, o Steam registrou 5.467 jogos publicados em novembro.\n"
            )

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
        lambda _srv, caminho, nome_final, **_kw: uploads.append((nome_final, caminho.read_text(encoding="utf-8"))) or "fid-123",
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

    html_src = (
        "<h2>Banimentos no Xbox</h2>"
        "<p>A Microsoft confirmou que jogadores foram suspensos após desbloquear conquista de GTA 6 por US$ 70. "
        "O sistema automático aplicou penalidades após denúncias em rede e repercussão no Steam com 5.467 jogos em novembro.</p>"
    )
    cfg = pipeline.ConfigGrupo(
        chave="ctrl",
        emails=[{
            "id": None,
            "data": "Mon, 14 Dec 2026 14:00:00 +0000",
            "assunto": "Controle Quebrado",
            "conteudo_html": html_src,
            "eh_html": True,
            "remetente": "news@controle.com",
        }],
        titulo_base="Controle Quebrado",
        nome_final="Controle Quebrado #307.md",
    )
    res = pipe.executar([cfg])
    assert res[0].status == "ok"

    assert len(uploads) == 1
    nome_up, texto_up = uploads[0]
    assert nome_up == "Controle Quebrado #307.md"
    assert "- **GTA 4 no Steam:**" in texto_up
    assert "US$ 70" in texto_up
    assert r"US\$" not in texto_up
    qa_up = validacao.auditar_markdown_qa(
        texto_up, nome="Controle Quebrado #307", idioma="pt", programa="Controle Quebrado"
    )
    assert not any(a["nivel"] == "erro" for a in qa_up["alertas"])
