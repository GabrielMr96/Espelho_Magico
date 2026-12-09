import io
import json
import sqlite3

import pytest
from rich.console import Console

import orquestrador
from espelho_magico import config
from espelho_magico.gmail_client import ErroEscopoDrive, _token_tem_escopo, autenticar_drive_leitura
from espelho_magico.memoria_editorial import (
    eh_arquivo_episodio_valido,
    indexar_diretorios_memoria,
    indexar_drive_memoria,
    indexar_markdown_memoria,
    injetar_callbacks_memoria_detalhado,
)
from espelho_magico.pipeline import ConfigGrupo, Opcoes, Pipeline, executar_indexar_memoria
from espelho_magico.ui_terminal import UITerminal
from espelho_magico.validacao import (
    _analisar_integridade,
    _numeros,
    aplicar_dupla_verificacao,
    auditar_markdown_qa,
)


def test_memoria_indexacao_idempotente_e_ignora_dry_run_e_estruturais(tmp_path):
    db = tmp_path / "memoria.db"
    pasta_md = tmp_path / "resultados_markdown"
    pasta_dry = pasta_md / "_dry_run"
    pasta_md.mkdir(parents=True)
    pasta_dry.mkdir(parents=True)

    (pasta_md / "Controle Quebrado #280.md").write_text(
        "# Controle Quebrado #280 — quinta-feira, 15 de outubro de 2026\n\n"
        "## GTA VI ganha janela de lançamento na Rockstar Games\n\n"
        "A Rockstar Games confirmou que GTA VI entra na reta final de polimento no PS5 e Xbox Series X em 2026.\n\n"
        "## Agenda do Dia\n\n"
        "- **18h00:** Evento genérico de games sem pauta editorial\n",
        encoding="utf-8",
    )
    (pasta_dry / "Controle Quebrado #281.md").write_text(
        "# Controle Quebrado #281 — sexta-feira, 16 de outubro de 2026\n\n"
        "## Dry-run ignorado de teste\n\nTexto longo suficiente de teste apenas para _dry_run.",
        encoding="utf-8",
    )
    (pasta_md / "notas_soltas.md").write_text("# Documento auxiliar sem numero", encoding="utf-8")

    st1 = indexar_diretorios_memoria([pasta_md], caminho_db=db)
    assert st1["arquivos_lidos"] == 1
    assert st1["secoes_processadas"] == 1
    assert st1["novas"] == 1
    assert st1["total_banco"] == 1

    # Reindexação não duplica registros
    st2 = indexar_diretorios_memoria([pasta_md], caminho_db=db)
    assert st2["arquivos_lidos"] == 1
    assert st2["novas"] == 0
    assert st2["atualizadas"] == 1
    assert st2["total_banco"] == 1

    conn = sqlite3.connect(str(db))
    try:
        titulos = [r[0] for r in conn.execute("SELECT titulo_secao FROM secoes_memoria").fetchall()]
        assert titulos == ["GTA VI ganha janela de lançamento na Rockstar Games"]
    finally:
        conn.close()


def test_memoria_busca_cross_programa_e_bloqueio_termos_genericos(tmp_path):
    db = tmp_path / "memoria_cross.db"

    # Episódios antigos em programas diferentes (outubro/novembro de 2026)
    indexar_markdown_memoria(
        "# Controle Quebrado #280 — quinta-feira, 15 de outubro de 2026\n\n"
        "## GTA VI entra na fase final na Rockstar Games\n\n"
        "A Rockstar Games detalhou orçamento de US$ 2 bilhões e otimizações de GTA VI para consoles.\n\n"
        "## Governo debate imposto sobre jogos no Brasil\n\n"
        "O governo apresentou proposta de tributação no mercado de jogos eletrônicos no Brasil.\n",
        nome_arquivo="Controle Quebrado #280.md",
        caminho_db=db,
    )
    indexar_markdown_memoria(
        "# Alucinação Sintética #195 — segunda-feira, 02 de novembro de 2026\n\n"
        "## OpenAI fecha acordo de US$ 10 bilhões em infraestrutura\n\n"
        "A OpenAI ampliou os servidores dedicados ao ChatGPT para reduzir custos de inferência em 40%.\n",
        nome_arquivo="Alucinação Sintética #195.md",
        caminho_db=db,
    )

    # Nova edição em OUTRO programa semanas depois (dezembro/2026)
    md_novo = (
        "# Ata de Reunião #136 — quarta-feira, 09 de dezembro de 2026\n\n"
        "## Adaptação de GTA VI entra em pauta em Hollywood\n\n"
        "Estúdios sondam a Rockstar Games sobre os direitos de adaptação cinematográfica de GTA VI.\n\n"
        "## OpenAI enfrenta nova disputa de governança corporativa\n\n"
        "Executivos discutem os rumos da OpenAI e o impacto comercial no ChatGPT em 2027.\n\n"
        "## Governo analisa reação do mercado no Brasil sobre IA\n\n"
        "Integrantes do governo comentaram movimentos de mercado sobre uso de IA no Brasil em novo jogo fiscal.\n"
    )
    novo_md, info = injetar_callbacks_memoria_detalhado(md_novo, programa="Ata de Reunião", edicao=136, caminho_db=db)

    assert info["acionado"] is True
    injetados = info["injetados"]
    assert len(injetados) == 2

    assert "> **Memória Central do Caos:** assunto já comentado no Controle Quebrado #280 (15/10/2026) — " in novo_md
    assert "> **Memória Central do Caos:** assunto já comentado no Alucinação Sintética #195 (02/11/2026) — " in novo_md

    # Seção apenas com termos genéricos ("Governo", "mercado", "Brasil", "IA", "jogo") NÃO pode receber callback
    secoes_inj = {item["secao"] for item in injetados}
    assert "Governo analisa reação do mercado no Brasil sobre IA" not in secoes_inj

    # Mesma data (< 1 dia de diferença) NÃO injeta callback
    md_mesmo_dia = (
        "# Pipoca Vencida #302 — quinta-feira, 15 de outubro de 2026\n\n"
        "## GTA VI bate recorde em trailer da Rockstar Games\n\n"
        "O trailer de GTA VI da Rockstar Games superou previsões nas plataformas digitais.\n"
    )
    sem_cb, info_dia = injetar_callbacks_memoria_detalhado(md_mesmo_dia, programa="Pipoca Vencida", edicao=302, caminho_db=db)
    assert info_dia["injetados"] == []
    assert sem_cb == md_mesmo_dia


def test_memoria_limite_maximo_callbacks_e_compatibilidade_validacao(tmp_path):
    db = tmp_path / "memoria_limite.db"

    entidades_teste = [
        ("Nvidia", "Nvidia apresentou arquitetura Blackwell B300 com ganho de 35% de eficiência energética"),
        ("Anthropic", "Anthropic levantou US$ 4 bilhões e expandiu o modelo Claude Enterprise"),
        ("SpaceX", "SpaceX realizou o sexto voo orbital do foguete Starship com pouso recuperado"),
        ("Petrobras", "Petrobras revisou o plano de investimentos para R$ 110 bilhões até 2029"),
        ("Nubank", "Nubank alcançou 105 milhões de clientes após expansão no México"),
    ]
    md_antigo = "# Fechamento de Caixa #150 — terça-feira, 10 de novembro de 2026\n\n" + "\n\n".join(
        f"## Pauta histórica sobre {ent}\n\n{resumo}." for ent, resumo in entidades_teste
    )
    indexar_markdown_memoria(md_antigo, nome_arquivo="Fechamento de Caixa #150.md", caminho_db=db)

    md_hoje = "# Boletim Fora de Ordem #345 — quarta-feira, 09 de dezembro de 2026\n\n" + "\n\n".join(
        f"## Nova movimentação envolvendo {ent}\n\nA {ent} anunciou meta de US$ 15 bilhões em novos contratos globais neste mês."
        for ent, _ in entidades_teste
    )
    md_com_cb, info = injetar_callbacks_memoria_detalhado(md_hoje, programa="Boletim Fora de Ordem", edicao=345, caminho_db=db)

    # Trava global de no máximo 3 callbacks por documento e 1 por seção
    assert len(info["injetados"]) == 3
    assert md_com_cb.count("> **Memória Central do Caos:**") == 3

    # Imunidade numérica em validacao.py (datas 10/11/2026, #150, 35%, 110 bilhões do callback não vazam em _numeros)
    nums_sem = _numeros(md_hoje)
    nums_com = _numeros(md_com_cb)
    assert nums_com == nums_sem

    pct, _, faltantes, _, _ = _analisar_integridade(md_hoje, md_com_cb)
    assert pct == 100
    assert faltantes == {}

    _, rel = aplicar_dupla_verificacao(md_com_cb, entrada=md_hoje, idioma="pt")
    assert not rel.tem_aviso

    qa = auditar_markdown_qa(md_com_cb, nome="Boletim Fora de Ordem #345")
    codigos = {a["codigo"] for a in qa["alertas"]}
    assert "citacao_veiculo_parentese" not in codigos
    assert "grounding_parentese_ou_hifen_quebrado" not in codigos


def test_memoria_integracao_pipeline_sem_memoria_e_cli(tmp_path):
    db = tmp_path / "memoria_pipe.db"

    indexar_markdown_memoria(
        "# Controle Quebrado #280 — quinta-feira, 15 de outubro de 2026\n\n"
        "## Onimusha retorna após hiato de vinte anos na Capcom\n\n"
        "A Capcom revelou o retorno da franquia Onimusha com lançamento previsto para 2026.\n",
        nome_arquivo="Controle Quebrado #280.md",
        caminho_db=db,
    )

    html_src = (
        "<p>A Capcom apresentou novos combates e detalhes inéditos de Onimusha para a imprensa especializada hoje.</p>"
    )
    md_saida_ia = (
        "# 09 de dezembro de 2026\n\n"
        "## Capcom revela novidades sobre Onimusha\n\n"
        + ("A Capcom divulgou mecânicas de combate de Onimusha para os consoles da nova geração em 2026. " * 3)
    )

    class ExtratorFake:
        def extrair(self, _c, _p, **_kw):
            return md_saida_ia

    cfg = ConfigGrupo(
        chave="notícias de games",
        emails=[{
            "id": None,
            "assunto": "notícias de games: quarta",
            "remetente": "x@x.com",
            "data": "Wed, 09 Dec 2026 09:00:00 +0000",
            "conteudo_html": html_src,
            "eh_html": True,
        }],
        titulo_base="Pipoca Vencida",
        nome_final="Pipoca Vencida #305.md",
    )

    # 1) Execução padrão injeta callback da edição antiga e indexa a nova edição #305
    pipe = Pipeline(Opcoes(dry_run=False, interativo=False, sem_ui=True, sem_kit=True), ExtratorFake(), None, None)
    pipe.pasta_saida = tmp_path / "res1"
    pipe.pasta_historico = pipe.pasta_saida
    pipe.caminho_memoria_editorial = db
    pipe.salvar_prompt = False

    res = pipe.executar([cfg])
    assert res[0].status == "ok"
    md_gravado = (pipe.pasta_saida / "Pipoca Vencida #305.md").read_text(encoding="utf-8")
    assert "> **Memória Central do Caos:** assunto já comentado no Controle Quebrado #280 (15/10/2026)" in md_gravado

    conn = sqlite3.connect(str(db))
    try:
        edicoes = {(r[0], r[1]) for r in conn.execute("SELECT programa, edicao FROM secoes_memoria").fetchall()}
        assert ("Pipoca Vencida", 305) in edicoes
    finally:
        conn.close()

    # 2) --sem-memoria desativa a injeção
    pipe_sem = Pipeline(
        Opcoes(dry_run=False, interativo=False, sem_ui=True, sem_kit=True, sem_memoria=True),
        ExtratorFake(),
        None,
        None,
    )
    pipe_sem.pasta_saida = tmp_path / "res2"
    pipe_sem.pasta_historico = pipe_sem.pasta_saida
    pipe_sem.caminho_memoria_editorial = db
    pipe_sem.salvar_prompt = False

    res_sem = pipe_sem.executar([cfg])
    assert res_sem[0].status == "ok"
    md_sem = (pipe_sem.pasta_saida / "Pipoca Vencida #305.md").read_text(encoding="utf-8")
    assert "Memória Central do Caos" not in md_sem

    # 3) CLI --indexar-memoria e --sem-memoria
    args = orquestrador.parse_args(["--indexar-memoria", str(pipe_sem.pasta_saida), "--sem-memoria"])
    assert args.sem_memoria is True
    assert args.indexar_memoria == [str(pipe_sem.pasta_saida)]
    assert executar_indexar_memoria(pastas=[str(pipe_sem.pasta_saida)], caminho_db=db, sem_ui=True) == 0


class _FakeReq:
    def __init__(self, fn):
        self._fn = fn

    def execute(self, num_retries=0):
        return self._fn()


class _FakeFilesResource:
    def __init__(self, paginas, conteudos, falhar_ids=None):
        self.paginas = paginas
        self.conteudos = conteudos
        self.falhar_ids = set(falhar_ids or ())
        self.chamadas_list = []
        self.downloads = []

    def list(self, **kwargs):
        self.chamadas_list.append(kwargs)
        tok = kwargs.get("pageToken") or ""
        return _FakeReq(lambda: self.paginas[tok])

    def get_media(self, fileId):
        self.downloads.append(fileId)
        if fileId in self.falhar_ids:
            def _boom():
                raise RuntimeError(f"429 rate limit simulado em {fileId}")
            return _FakeReq(_boom)
        return _FakeReq(lambda: self.conteudos[fileId])


class _FakeDriveService:
    def __init__(self, paginas, conteudos, falhar_ids=None):
        self._files = _FakeFilesResource(paginas, conteudos, falhar_ids=falhar_ids)

    def files(self):
        return self._files


def test_memoria_drive_paginacao_filtro_skip_forcar_e_resiliencia(tmp_path):
    db = tmp_path / "memoria_drive.db"
    pasta_local_vazia = tmp_path / "pasta_sem_downloads"
    pasta_local_vazia.mkdir()

    # Filtro de nomes de episódio vs ruído
    assert eh_arquivo_episodio_valido("Boletim Fora de Ordem #345")[0] is True
    assert eh_arquivo_episodio_valido("The Out of Order Dispatch #90.md")[0] is True
    assert eh_arquivo_episodio_valido("_dry_run_Boletim #345.md")[0] is False
    assert eh_arquivo_episodio_valido("Boletim Fora de Ordem #345_kit.txt")[0] is False
    assert eh_arquivo_episodio_valido("README.md")[0] is False
    assert eh_arquivo_episodio_valido("Rascunho aleatorio #12.md")[0] is False

    paginas = {
        "": {
            "files": [
                {"id": "f1", "name": "Controle Quebrado #275", "mimeType": "text/markdown", "modifiedTime": "2026-10-10T10:00:00Z"},
                {"id": "f_dry", "name": "_dry_run_Gol Contra #210.md", "mimeType": "text/markdown"},
                {"id": "f_doc", "name": "BASE_CONHECIMENTO_ORQUESTRADOR.md", "mimeType": "text/markdown"},
            ],
            "nextPageToken": "p2",
        },
        "p2": {
            "files": [
                {"id": "f2", "name": "Alucinação Sintética #190.md", "mimeType": "text/markdown", "modifiedTime": "2026-10-18T12:00:00Z"},
                {"id": "f_kit", "name": "Boletim Fora de Ordem #344_kit.txt", "mimeType": "text/plain"},
            ],
        },
    }
    conteudos = {
        "f1": (
            "# Controle Quebrado #275 — sábado, 10 de outubro de 2026\n\n"
            "## Rockstar Games ajusta cronograma de GTA VI\n\n"
            "A Rockstar Games manteve a janela de lançamento de GTA VI com foco no PlayStation 5 Pro.\n"
        ).encode("utf-8"),
        "f2": (
            "# Alucinação Sintética #190 — domingo, 18 de outubro de 2026\n\n"
            "## OpenAI amplia parceria com Microsoft no Azure\n\n"
            "A OpenAI expandiu servidores com chips dedicados para treinar a próxima família de modelos.\n"
        ).encode("utf-8"),
    }
    drive = _FakeDriveService(paginas, conteudos)

    eventos_prog = []
    st1 = indexar_drive_memoria(
        drive,
        pasta_id="pasta_central_caos",
        forcar=False,
        caminho_db=db,
        on_progresso=lambda pos, tot, nome, est: eventos_prog.append((pos, tot, nome, est)),
        sleep_fn=lambda _s: None,
    )

    assert len(drive._files.chamadas_list) == 2
    assert "'pasta_central_caos' in parents" in drive._files.chamadas_list[0]["q"]
    assert st1["encontrados_drive"] == 5
    assert st1["episodios_validos"] == 2
    assert st1["ignorados"] == 3
    assert st1["indexados"] == 2
    assert st1["pulados"] == 0
    assert st1["erros"] == 0
    assert st1["total_banco"] == 2
    assert drive._files.downloads == ["f1", "f2"]
    assert list(pasta_local_vazia.iterdir()) == []  # 100% em memória, nenhum arquivo baixado em disco
    assert eventos_prog == [
        (1, 2, "Controle Quebrado #275", "indexado"),
        (2, 2, "Alucinação Sintética #190.md", "indexado"),
    ]

    # 2ª execução sem --forcar: pula os 2 já indexados sem chamar get_media novamente
    drive._files.downloads.clear()
    st2 = indexar_drive_memoria(drive, pasta_id="pasta_central_caos", forcar=False, caminho_db=db, sleep_fn=lambda _s: None)
    assert st2["pulados"] == 2
    assert st2["indexados"] == 0
    assert st2["total_banco"] == 2
    assert drive._files.downloads == []

    # Com --forcar: rebaixa e reindexa de forma idempotente sem duplicar registros
    st3 = indexar_drive_memoria(drive, pasta_id="pasta_central_caos", forcar=True, caminho_db=db, sleep_fn=lambda _s: None)
    assert st3["pulados"] == 0
    assert st3["indexados"] == 2
    assert st3["atualizadas"] == 2
    assert st3["novas"] == 0
    assert st3["total_banco"] == 2
    assert drive._files.downloads == ["f1", "f2"]

    # Erro persistente em 1 arquivo não aborta o lote restante
    paginas_err = {
        "": {
            "files": [
                {"id": "f_bad", "name": "Boletim Fora de Ordem #340.md", "mimeType": "text/markdown"},
                {"id": "f_ok", "name": "Gol Contra #212.md", "mimeType": "text/markdown"},
            ]
        }
    }
    conteudos_err = {
        "f_ok": (
            "# Gol Contra #212 — quarta-feira, 21 de outubro de 2026\n\n"
            "## Palmeiras avança na Copa Libertadores\n\n"
            "O Palmeiras venceu fora de casa pela Copa Libertadores com atuação segura de Estêvão.\n"
        ).encode("utf-8"),
    }
    drive_err = _FakeDriveService(paginas_err, conteudos_err, falhar_ids={"f_bad"})
    st_err = indexar_drive_memoria(drive_err, forcar=False, caminho_db=db, sleep_fn=lambda _s: None)
    assert st_err["erros"] == 1
    assert st_err["indexados"] == 1
    assert st_err["arquivos_com_erro"] == ["Boletim Fora de Ordem #340.md"]
    assert st_err["total_banco"] == 3


def test_memoria_drive_oauth_escopo_minimo_cli_e_ui(tmp_path, monkeypatch, capsys):
    # 1) Least Privilege no OAuth: token antigo sem drive.readonly levanta ErroEscopoDrive amigável sem traceback
    token_sem_ro = tmp_path / "token.json"
    token_sem_ro.write_text(json.dumps({"scopes": list(config.GOOGLE_SCOPES)}), encoding="utf-8")
    monkeypatch.setattr(config, "TOKEN_PATH", token_sem_ro)

    assert _token_tem_escopo(token_sem_ro, config.GOOGLE_DRIVE_READONLY_SCOPE) is False
    with pytest.raises(ErroEscopoDrive) as exc_info:
        autenticar_drive_leitura(interativo=False)
    assert "drive.readonly" in str(exc_info.value)

    # executar_indexar_memoria com ErroEscopoDrive retorna 1 de forma limpa (sem exceção não tratada)
    rc_err = executar_indexar_memoria(
        caminho_db=tmp_path / "mem_oauth.db",
        sem_ui=True,
        usar_drive=True,
        interativo=False,
    )
    assert rc_err == 1
    out_err = capsys.readouterr().out
    assert "drive.readonly" in out_err
    assert "\x1b[" not in out_err

    # 2) Token com drive.readonly é reconhecido positivamente
    token_com_ro = tmp_path / "token_ro.json"
    token_com_ro.write_text(json.dumps({"scopes": list(config.GOOGLE_SCOPES_DRIVE_LEITURA)}), encoding="utf-8")
    assert _token_tem_escopo(token_com_ro, config.GOOGLE_DRIVE_READONLY_SCOPE) is True

    # 3) CLI --indexar-memoria --drive --pasta-drive --forcar + Rich & Plain UI
    args = orquestrador.parse_args(["--indexar-memoria", "--drive", "--pasta-drive", "folder_123", "--forcar"])
    assert args.indexar_memoria == []
    assert args.drive is True
    assert args.pasta_drive == "folder_123"
    assert args.forcar is True

    drive_mock = _FakeDriveService(
        paginas={
            "": {"files": [{"id": "fx", "name": "Fechamento de Caixa #185.md", "mimeType": "text/markdown"}]}
        },
        conteudos={
            "fx": (
                "# Fechamento de Caixa #185 — segunda-feira, 19 de outubro de 2026\n\n"
                "## Petrobras define dividendos extraordinários de R$ 10 bilhões\n\n"
                "O conselho da Petrobras aprovou distribuição de R$ 10 bilhões em proventos ao mercado.\n"
            ).encode("utf-8")
        },
    )
    rc_ok = executar_indexar_memoria(
        caminho_db=tmp_path / "mem_ui.db",
        sem_ui=True,
        usar_drive=True,
        pasta_drive="folder_123",
        drive_service=drive_mock,
    )
    assert rc_ok == 0
    out_plain = capsys.readouterr().out
    assert "\x1b[" not in out_plain
    assert "Fechamento de Caixa #185.md" in out_plain
    assert "Total final na memória: 1" in out_plain

    # Modo Rich de progresso simples
    cons = Console(file=io.StringIO(), record=True, width=120, force_terminal=True, color_system="truecolor")
    ui_rich = UITerminal(console=cons, modo_rich=True)
    with ui_rich.iniciar_progresso_simples("Indexando Drive") as avancar:
        avancar(atual=1, total_itens=2, detalhe="Fechamento #185 [indexado]")
        avancar(atual=2, total_itens=2, detalhe="Gol Contra #218 [pulado]")
    txt_rich = cons.export_text()
    assert "Indexando Drive" in txt_rich
    assert "Gol Contra #218" in txt_rich
