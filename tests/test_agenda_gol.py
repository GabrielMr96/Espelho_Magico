import datetime
import json
from types import SimpleNamespace

from espelho_magico.agenda_gol import (
    carregar_agenda_anterior,
    consultar_resultados_agenda_web,
    cruzar_agenda_com_espn,
    extrair_agenda_do_markdown,
    extrair_data_markdown,
    mesclar_resultados_no_bloco_espn,
    resolver_resultados_agenda_anterior_detalhado,
    salvar_agenda_por_data,
)


def test_extrair_agenda_multiplos_esportes_e_horarios():
    md = (
        "# Gol Contra #217 — terça-feira, 8 de dezembro de 2026\n\n"
        "## Agenda do Dia\n\n"
        "- **17h00 — Champions League:** Barcelona x Manchester City (SBT, TNT e HBO Max)\n"
        "- **17h00 — Champions League:** Aston Villa x PSG (YouTube da TNT Sports e HBO Max)\n"
        "- **17h00 — Mundial de Clubes de Vôlei Feminino:** Sesi Bauru x Al Ahly (SporTV 2 e ge TV)\n"
        "- **20h00 — NBB:** Osasco x União Corinthians (ESPN 2)\n"
        "- **21h00 — Copinha Feminina (semifinal):** Ferroviária x Flamengo (CazéTV e TV Brasil)\n"
        "- **21h00 — NBA Cup (semifinal):** Boston Celtics x Atlanta Hawks (Prime Video)\n\n"
        "### Liga Extra\n\n"
        "- 19:30: Cruzeiro vs Atlético-MG (Premiere)\n"
    )
    assert extrair_data_markdown(md) == datetime.date(2026, 12, 8)
    jogos = extrair_agenda_do_markdown(md)
    assert len(jogos) == 7
    assert jogos[0] == {
        "horario": "17h00",
        "competicao": "Champions League",
        "mandante": "Barcelona",
        "visitante": "Manchester City",
    }
    assert jogos[1]["visitante"] == "PSG"
    assert jogos[2]["competicao"] == "Mundial de Clubes de Vôlei Feminino"
    assert jogos[3] == {
        "horario": "20h00",
        "competicao": "NBB",
        "mandante": "Osasco",
        "visitante": "União Corinthians",
    }
    assert jogos[4]["competicao"] == "Copinha Feminina (semifinal)"
    assert jogos[4]["mandante"] == "Ferroviária" and jogos[4]["visitante"] == "Flamengo"
    assert jogos[5]["competicao"] == "NBA Cup (semifinal)"
    assert jogos[6] == {
        "horario": "19:30",
        "competicao": "Liga Extra",
        "mandante": "Cruzeiro",
        "visitante": "Atlético-MG",
    }


def test_persistencia_agenda_indexada_por_data_retencao_7_dias_e_reexecucao(tmp_path):
    caminho = tmp_path / "controle_agenda_gol_contra.json"
    jogo_antigo = [{"horario": "19h00", "competicao": "Brasileirão", "mandante": "Bahia", "visitante": "Vasco"}]
    jogo_sexta = [{"horario": "20h00", "competicao": "NBB", "mandante": "Franca", "visitante": "Flamengo"}]
    jogo_terca = [{"horario": "17h00", "competicao": "Champions League", "mandante": "Barcelona", "visitante": "Man City"}]

    assert salvar_agenda_por_data(
        datetime.date(2026, 11, 25),
        jogo_antigo,
        caminho=caminho,
        retencao_dias=7,
        hoje_ref=datetime.date(2026, 12, 8),
    ) is True
    assert salvar_agenda_por_data(
        datetime.date(2026, 12, 5),
        jogo_sexta,
        caminho=caminho,
        retencao_dias=7,
        hoje_ref=datetime.date(2026, 12, 8),
    ) is True
    assert salvar_agenda_por_data(
        datetime.date(2026, 12, 8),
        jogo_terca,
        caminho=caminho,
        retencao_dias=7,
        hoje_ref=datetime.date(2026, 12, 8),
    ) is True

    # Reexecução do mesmo dia (08/12) preserva intacta a agenda anterior (05/12) e poda > 7 dias (25/11)
    assert salvar_agenda_por_data(
        datetime.date(2026, 12, 8),
        jogo_terca,
        caminho=caminho,
        retencao_dias=7,
        hoje_ref=datetime.date(2026, 12, 8),
    ) is True
    salvo = json.loads(caminho.read_text(encoding="utf-8"))
    assert "2026-11-25" not in salvo
    assert salvo["2026-12-05"] == jogo_sexta
    assert salvo["2026-12-08"] == jogo_terca

    # Dia 09/12 busca 08/12 (anterior ao dia atual); dia 08/12 busca 05/12 na janela de 3 dias
    dt_09, ag_09 = carregar_agenda_anterior(datetime.date(2026, 12, 9), caminho=caminho, max_dias_atras=3)
    assert dt_09 == datetime.date(2026, 12, 8)
    assert ag_09 == jogo_terca

    dt_08, ag_08 = carregar_agenda_anterior(datetime.date(2026, 12, 8), caminho=caminho, max_dias_atras=3)
    assert dt_08 == datetime.date(2026, 12, 5)
    assert ag_08 == jogo_sexta

    # Fora da janela (14/12 vs 08/12 = 6 dias > 3) retorna vazio
    dt_vazio, ag_vazio = carregar_agenda_anterior(datetime.date(2026, 12, 14), caminho=caminho, max_dias_atras=3)
    assert dt_vazio is None and ag_vazio == []


def test_cruzamento_espn_deduplica_com_aliases():
    agenda = [
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Barcelona", "visitante": "Manchester City"},
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Aston Villa", "visitante": "PSG"},
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Bayern de Munique", "visitante": "Slavia Praga"},
        {"horario": "20h00", "competicao": "NBB", "mandante": "Osasco", "visitante": "União Corinthians"},
    ]
    espn_md = (
        "## RESULTADOS RECENTES (08/12/2026)\n\n"
        "### UEFA Champions League\n"
        "- Barcelona 2 x 1 Man City\n"
        "- Aston Villa 1 x 3 Paris Saint-Germain\n"
        "- Bayern Munich 4 x 0 Slavia Prague\n"
    )
    cobertos, lacunas = cruzar_agenda_com_espn(agenda, espn_md)
    assert len(cobertos) == 3
    assert len(lacunas) == 1
    assert lacunas[0]["mandante"] == "Osasco"

    # Mesclar os 3 já cobertos nunca duplica no Markdown
    mesclado = mesclar_resultados_no_bloco_espn(
        espn_md,
        [{"competicao": "Champions League", "mandante": "Barcelona", "visitante": "Manchester City", "placar": "2 x 1"}],
        datetime.date(2026, 12, 8),
    )
    assert mesclado.count("Barcelona 2 x 1 Man City") == 1
    assert "Manchester City" not in mesclado


def test_busca_web_mockada_aceita_apenas_encerrado_alta_e_respeita_teto_e_prioridade(tmp_path, monkeypatch):
    monkeypatch.delenv("DESATIVAR_RESULTADOS_AGENDA", raising=False)
    caminho = tmp_path / "controle_agenda.json"

    agenda = [
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Napoli", "visitante": "Club Brugge"},
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Barcelona", "visitante": "Man City"},
        {"horario": "18h30", "competicao": "Superliga Feminina", "mandante": "Mackenzie", "visitante": "Pinheiros"},
        {"horario": "20h00", "competicao": "NBB", "mandante": "Osasco", "visitante": "União Corinthians"},
        {"horario": "21h00", "competicao": "NBA Cup (semifinal)", "mandante": "Boston Celtics", "visitante": "Atlanta Hawks"},
        {"horario": "21h30", "competicao": "Torneio Regional", "mandante": "Time A", "visitante": "Time B"},
        {"horario": "22h00", "competicao": "Copinha Feminina (semifinal)", "mandante": "Ferroviária", "visitante": "Flamengo"},
    ]
    salvar_agenda_por_data(datetime.date(2026, 12, 8), agenda, caminho=caminho, hoje_ref=datetime.date(2026, 12, 9))

    espn_md = (
        "## RESULTADOS RECENTES (08/12/2026)\n\n"
        "### UEFA Champions League\n"
        "- Barcelona 2 x 1 Manchester City\n"
    )

    def mock_consultor(lacunas, data_agenda=None, timeout=None):
        assert all(j["mandante"] != "Barcelona" for j in lacunas)  # Já veio da ESPN!
        return [
            {"mandante": "Napoli", "visitante": "Club Brugge", "placar": "3 x 0", "status": "encerrado", "confianca": "alta"},
            {"mandante": "Mackenzie", "visitante": "Pinheiros", "placar": "2 x 1", "status": "em_andamento", "confianca": "alta"},
            {"mandante": "Osasco", "visitante": "União Corinthians", "placar": "88 x 80", "status": "encerrado", "confianca": "media"},
            {"mandante": "Boston Celtics", "visitante": "Atlanta Hawks", "placar": "118-110", "status": "encerrado", "confianca": "alta"},
            {"mandante": "Ferroviária", "visitante": "Flamengo", "placar": "2 x 0", "status": "encerrado", "confianca": "alta"},
            {"mandante": "Time A", "visitante": "Time B", "placar": "1 x 1", "status": "encerrado", "confianca": "alta"},
            {"mandante": "Real Madrid", "visitante": "Getafe", "placar": "5 x 0", "status": "encerrado", "confianca": "alta"},  # nao solicitado!
        ]

    # Teto = 3 -> prioriza Champions League (prio 0), Copinha (semifinal, prio 1), NBA Cup (semifinal, prio 1), deixando Torneio Regional (prio 3) fora
    out_md, info = resolver_resultados_agenda_anterior_detalhado(
        espn_md,
        data_atual=datetime.date(2026, 12, 9),
        caminho_agenda=caminho,
        consultor=mock_consultor,
        max_complementares=3,
    )
    assert info["acionado"] is True
    assert info["cobertos_espn"] == 1
    assert len(info["injetados"]) == 3
    assert "Napoli 3 x 0 Club Brugge" in out_md
    assert "Ferroviária 2 x 0 Flamengo" in out_md
    assert "Boston Celtics 118 x 110 Atlanta Hawks" in out_md
    assert "### NBA Cup (semifinal)" in out_md
    assert "Mackenzie" not in out_md  # em_andamento rejeitado
    assert "Osasco" not in out_md  # confianca media rejeitada
    assert "Time A" not in out_md  # acima do teto
    assert "Real Madrid" not in out_md  # alucinacao nao solicitada rejeitada


def test_agenda_resultados_fail_open_erro_timeout_kill_switch_e_gemini_mock(tmp_path, monkeypatch):
    caminho = tmp_path / "controle_agenda.json"
    agenda = [{"horario": "20h00", "competicao": "NBB", "mandante": "Osasco", "visitante": "União Corinthians"}]
    salvar_agenda_por_data(datetime.date(2026, 12, 8), agenda, caminho=caminho, hoje_ref=datetime.date(2026, 12, 9))
    espn_base = "## RESULTADOS RECENTES (08/12/2026)\n\n### Brasileiro Serie A\n- Flamengo 2 x 0 Vasco\n"

    # 1) Kill-switch DESATIVAR_RESULTADOS_AGENDA=1
    monkeypatch.setenv("DESATIVAR_RESULTADOS_AGENDA", "1")
    out_ks, info_ks = resolver_resultados_agenda_anterior_detalhado(
        espn_base,
        data_atual=datetime.date(2026, 12, 9),
        caminho_agenda=caminho,
        consultor=lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Não deveria consultar")),
    )
    assert out_ks == espn_base
    assert info_ks["motivo_skip"] == "kill_switch_env"

    monkeypatch.delenv("DESATIVAR_RESULTADOS_AGENDA", raising=False)

    # 2) Timeout / Exceção devolve espn_base intacto (fail-open)
    out_err, info_err = resolver_resultados_agenda_anterior_detalhado(
        espn_base,
        data_atual=datetime.date(2026, 12, 9),
        caminho_agenda=caminho,
        consultor=lambda *_a, **_kw: (_ for _ in ()).throw(TimeoutError("Search timeout")),
    )
    assert out_err == espn_base
    assert info_err["motivo_skip"].startswith("erro_fail_open:")

    # 3) Chamada Gemini GoogleSearch mockada + parse JSON com cercas + falha sem API key
    chamadas = []

    class FakeModels:
        def generate_content(self, model, contents, config):
            chamadas.append((model, contents, config))
            payload = {
                "resultados": [
                    {
                        "mandante": "Osasco",
                        "visitante": "União Corinthians",
                        "placar": "84 x 79",
                        "status": "encerrado",
                        "confianca": "alta",
                    }
                ]
            }
            return SimpleNamespace(text="```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```")

    itens = consultar_resultados_agenda_web(
        agenda,
        datetime.date(2026, 12, 8),
        api_keys=["chave-fake"],
        modelos=["gemini-3-flash-preview"],
        client_factory=lambda _k: SimpleNamespace(models=FakeModels()),
        usar_google_search_nativo=True,
    )
    assert len(itens) == 1 and itens[0]["placar"] == "84 x 79"
    assert chamadas[0][2].tools and chamadas[0][2].tools[0].google_search is not None
    assert consultar_resultados_agenda_web(agenda, datetime.date(2026, 12, 8), api_keys=[]) == []


def test_extrair_agenda_formato_subsecoes_h3_e_inline_lado_a_lado():
    md = (
        "# Gol Contra #217 — terça-feira, 8 de dezembro de 2026\n\n"
        "## Agenda do Dia\n\n"
        "### Champions League\n"
        "- **17h00:** Barcelona x Manchester City\n"
        "- **17h00:** Aston Villa x PSG\n\n"
        "### Vôlei\n"
        "- **17h00:** Mundial de Clubes Feminino: Sesi Bauru x Al Ahly\n"
        "- **18h30:** Superliga Feminina: Mackenzie x Pinheiros\n\n"
        "- **20h00 — NBB:** Osasco x União Corinthians (ESPN 2)\n"
        "- **21h00:** NBA Cup (semifinal) — Boston Celtics x Atlanta Hawks\n"
    )
    jogos = extrair_agenda_do_markdown(md)
    assert jogos == [
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Barcelona", "visitante": "Manchester City"},
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Aston Villa", "visitante": "PSG"},
        {"horario": "17h00", "competicao": "Mundial de Clubes Feminino", "mandante": "Sesi Bauru", "visitante": "Al Ahly"},
        {"horario": "18h30", "competicao": "Superliga Feminina", "mandante": "Mackenzie", "visitante": "Pinheiros"},
        {"horario": "20h00 — NBB:", "competicao": "NBB", "mandante": "Osasco", "visitante": "União Corinthians"} if False else {"horario": "20h00", "competicao": "NBB", "mandante": "Osasco", "visitante": "União Corinthians"},
        {"horario": "21h00", "competicao": "NBA Cup (semifinal)", "mandante": "Boston Celtics", "visitante": "Atlanta Hawks"},
    ]


def test_agenda_camada0_espn_multiesporte_e_camada_rss_gemini_sem_google_search(tmp_path, monkeypatch):
    from espelho_magico import config
    from espelho_magico import agenda_gol as ag_mod

    monkeypatch.delenv("DESATIVAR_RESULTADOS_AGENDA", raising=False)
    monkeypatch.setattr(config, "USAR_GOOGLE_SEARCH_NATIVO", False)
    monkeypatch.setattr(config, "GEMINI_API_KEYS", ["k-teste"])
    monkeypatch.setattr(
        config,
        "GEMINI_MODELS",
        ["gemini-3-flash-preview", "gemini-3.5-flash-lite", "gemini-flash-lite-latest"],
    )

    caminho = tmp_path / "controle_agenda.json"
    agenda = [
        {"horario": "21h00", "competicao": "NBA Cup (semifinal)", "mandante": "Boston Celtics", "visitante": "Atlanta Hawks"},
        {"horario": "22h15", "competicao": "NFL", "mandante": "Los Angeles Chargers", "visitante": "Seattle Seahawks"},
        {"horario": "17h00", "competicao": "Mundial de Clubes de Vôlei Feminino", "mandante": "Sesi Bauru", "visitante": "Al Ahly"},
    ]
    salvar_agenda_por_data(datetime.date(2026, 12, 8), agenda, caminho=caminho, hoje_ref=datetime.date(2026, 12, 9))

    espn_base = "## RESULTADOS RECENTES (08/12/2026)\n\n### UEFA Champions League\n- Barcelona 2 x 1 Manchester City\n"
    espn_calls = []

    def fake_espn_multiesporte(slug, dt_c, _url, _timeout):
        espn_calls.append((slug, dt_c.isoformat()))
        if slug == "basketball/nba" and dt_c == datetime.date(2026, 12, 8):
            return {
                "events": [
                    {
                        "competitions": [
                            {
                                "status": {"type": {"completed": True}},
                                "competitors": [
                                    {"homeAway": "home", "score": "118", "team": {"displayName": "Boston Celtics"}},
                                    {"homeAway": "away", "score": "110", "team": {"displayName": "Atlanta Hawks"}},
                                ],
                            }
                        ]
                    }
                ]
            }
        return {"events": []}

    rss_alvos = []

    def fake_rss_fetcher(jogo, _url, _timeout):
        rss_alvos.append(f"{jogo['mandante']} x {jogo['visitante']}")
        if jogo["mandante"] == "Sesi Bauru":
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?><rss><channel>'
                "<item><title>Sesi Bauru vence Al Ahly por 3 a 0 (3 x 0) no Mundial de Clubes de Vôlei</title></item>"
                "</channel></rss>"
            )
            return SimpleNamespace(status_code=200, text=xml)
        return SimpleNamespace(status_code=200, text="<rss><channel></channel></rss>")

    gemini_calls = []

    class FakeModelsLiteFirst:
        def generate_content(self, model, contents, config):
            gemini_calls.append((model, contents[0], config))
            payload = {
                "resultados": [
                    {
                        "mandante": "Sesi Bauru",
                        "visitante": "Al Ahly",
                        "placar": "3 x 0",
                        "status": "encerrado",
                        "confianca": "alta",
                    },
                    {
                        "mandante": "Los Angeles Chargers",
                        "visitante": "Seattle Seahawks",
                        "placar": "",
                        "status": "nao_encontrado",
                        "confianca": "baixa",
                    },
                ]
            }
            return SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))

    monkeypatch.setattr(ag_mod.genai, "Client", lambda **_kw: SimpleNamespace(models=FakeModelsLiteFirst()))

    out_md, info = resolver_resultados_agenda_anterior_detalhado(
        espn_base,
        data_atual=datetime.date(2026, 12, 9),
        caminho_agenda=caminho,
        espn_multiesporte_fetcher=fake_espn_multiesporte,
        rss_fetcher=fake_rss_fetcher,
    )
    # Celtics x Hawks veio da Camada 0 (ESPN NBA, 0 LLM), logo não foi consultado no RSS!
    assert info["cobertos_espn_multiesporte"] == 1
    assert "Boston Celtics x Atlanta Hawks" not in rss_alvos
    assert "Sesi Bauru x Al Ahly" in rss_alvos
    assert "Boston Celtics 118 x 110 Atlanta Hawks" in out_md
    assert "Sesi Bauru 3 x 0 Al Ahly" in out_md
    assert "Chargers" not in out_md
    # Camada A priorizou Flash-Lite e NÃO usou GoogleSearch
    assert len(gemini_calls) == 1
    assert gemini_calls[0][0] == "gemini-3.5-flash-lite"
    assert not getattr(gemini_calls[0][2], "tools", None)
    assert info["provedor_usado"] == "espn_multiesporte+rss_gemini:gemini-3.5-flash-lite"


def test_agenda_padrao_nao_chama_google_search_quando_rss_vazio(monkeypatch):
    from espelho_magico import config
    from espelho_magico import agenda_gol as ag_mod

    monkeypatch.setattr(config, "USAR_GOOGLE_SEARCH_NATIVO", False)
    monkeypatch.setattr(config, "GEMINI_API_KEYS", ["k1"])
    monkeypatch.setattr(ag_mod, "buscar_manchetes_confrontos_rss", lambda *_a, **_kw: {"Time A x Time B": []})

    chamadas_gs = []

    class FailIfCalled:
        def generate_content(self, model, contents, config):
            chamadas_gs.append((model, getattr(config, "tools", None)))
            return SimpleNamespace(text="{}")

    monkeypatch.setattr(ag_mod.genai, "Client", lambda **_kw: SimpleNamespace(models=FailIfCalled()))
    itens, prov = consultar_resultados_agenda_web(
        [{"competicao": "Outros", "mandante": "Time A", "visitante": "Time B"}],
        datetime.date(2026, 12, 8),
        retornar_meta=True,
    )
    assert itens == [] and prov == ""
    assert chamadas_gs == []


def test_consolidacao_competicoes_e_deduplicacao_confrontos_gol_contra_219():
    from espelho_magico.agenda_gol import (
        confrontos_equivalentes,
        consolidar_bloco_resultados_recentes,
        cruzar_agenda_com_espn,
        mesclar_resultados_no_bloco_espn,
        normalizar_competicao_agenda,
    )

    assert normalizar_competicao_agenda("Champions League") == ("uefa champions league", "UEFA Champions League")
    assert normalizar_competicao_agenda("UEFA Champions League") == ("uefa champions league", "UEFA Champions League")
    assert confrontos_equivalentes("PSV", "Atlético", "PSV", "Atlético de Madrid") is True
    # Não deve confundir clubes com nomes distintos
    assert confrontos_equivalentes("Atlético-MG", "Flamengo", "Athletico-PR", "Flamengo") is False
    assert confrontos_equivalentes("Real Madrid", "Inter", "Real Betis", "Inter") is False

    espn_md = (
        "## RESULTADOS RECENTES (09/12/2026)\n\n"
        "### UEFA Champions League\n"
        "- Arsenal 2 x 4 Real Madrid\n"
        "- PSV 1 x 1 Atlético\n"
    )
    complementares = [
        {"competicao": "Champions League", "mandante": "Real Betis", "visitante": "Como", "placar": "0 x 0"},
        {"competicao": "Champions League", "mandante": "PSV", "visitante": "Atlético de Madrid", "placar": "1 x 1"},
    ]

    mesclado = mesclar_resultados_no_bloco_espn(espn_md, complementares, datetime.date(2026, 12, 9))
    assert mesclado.count("### UEFA Champions League") == 1
    assert "### Champions League" not in mesclado
    assert "- Arsenal 2 x 4 Real Madrid" in mesclado
    assert "- Real Betis 0 x 0 Como" in mesclado
    # Deduplica PSV x Atlético preservando a versão mais completa (Atlético de Madrid)
    assert "- PSV 1 x 1 Atlético de Madrid" in mesclado
    assert "- PSV 1 x 1 Atlético\n" not in mesclado

    # Cruzamento da agenda reconhece abreviação da ESPN e evita busca redundante
    cobertos, lacunas = cruzar_agenda_com_espn(
        [{"competicao": "Champions League", "mandante": "PSV", "visitante": "Atlético de Madrid"}],
        espn_md,
    )
    assert len(cobertos) == 1 and lacunas == []

    # Consolidação direta de bloco já montado com duas subseções duplicadas
    bruto = (
        "## RESULTADOS RECENTES (09/12/2026)\n\n"
        "### UEFA Champions League\n\n"
        "- PSV 1 x 1 Atlético\n\n"
        "### Champions League\n\n"
        "- Real Betis 0 x 0 Como\n"
        "- PSV 1 x 1 Atlético de Madrid\n"
    )
    consolidado = consolidar_bloco_resultados_recentes(bruto)
    assert consolidado.count("### UEFA Champions League") == 1
    assert "### Champions League" not in consolidado
    assert "- PSV 1 x 1 Atlético de Madrid" in consolidado
    assert consolidado.count("PSV 1 x 1") == 1
