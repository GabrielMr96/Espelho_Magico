"""Testes offline da v5.7: trava de fonte obrigatória do Gol Contra, turnos Ata/Alucinação, tns better work independente, Fechamento e Pipoca RSS."""
import datetime
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from espelho_magico import config
from espelho_magico.pipeline import Opcoes, Pipeline
from espelho_magico.web_sources import (
    buscar_edicoes_faltantes_na_web,
    programa_ja_gerado_hoje,
)


class _ExtratorDummy:
    def extrair(self, conteudo, _prompt, **_kwargs):
        return "# 15 de dezembro de 2026\n\n## Pauta Teste\n\nTexto completo da notícia.\n"

    def obter_modelos_usados(self):
        return ["gemini-3-flash-preview"]


class _Resp:
    def __init__(self, texto="", status_code=200):
        self.text = texto
        self.content = texto.encode("utf-8")
        self.status_code = status_code
        self.headers = {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _email_dummy(assunto, remetente="", data_rfc="Tue, 15 Dec 2026 09:00:00 -0300", msg_id=None, **extras):
    item = {
        "id": msg_id,
        "assunto": assunto,
        "remetente": remetente or assunto,
        "data": data_rfc,
        "conteudo_html": f"<p>Conteúdo completo de {assunto}</p>",
        "eh_html": True,
    }
    item.update(extras)
    return item


# ---------------------------------------------------------------------------
# 1. Gol Contra — trava obrigatória (seg–sex) vs sábado livre + escapes
# ---------------------------------------------------------------------------


def test_v57_gol_contra_seg_sex_aguarda_tns_sports_sem_queimar_rss(tmp_path):
    rss_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><rss><channel>'
        "<item><title>Manchester City encara Bradford na Copa da Liga</title>"
        "<link>https://trivela.test/city-bradford</link>"
        "<pubDate>Tue, 15 Dec 2026 08:00:00 -0300</pubDate>"
        "<description>Detalhes completos do confronto eliminatório em Manchester.</description></item>"
        "</channel></rss>"
    )
    fontes_gol = {
        "tns sports": {
            "tipo": "thenews",
            "arquivo_url": "https://thenews.com.br/newsletter/sports",
            "rss_urls": ["https://trivela.test/feed/"],
            "max_paginas": 1,
            "janela_dias": 2,
        }
    }
    mapa_gol = {"tns sports": "Gol Contra"}
    terca_manha = datetime.datetime(2026, 12, 15, 8, 30)
    sabado_tarde = datetime.datetime(2026, 12, 19, 15, 0)

    # 1) Terça sem Gmail nem site do tns sports -> RSS NÃO é chamado e vai para standby_rss
    chamadas_urls = []
    standby_ter = []
    hist_dir = tmp_path / "hist_ter"
    hist_dir.mkdir()
    cf_path = tmp_path / "cf_ter.json"
    cn_path = tmp_path / "cn_ter.json"

    itens_sem = buscar_edicoes_faltantes_na_web(
        emails_atuais=[],
        pasta_resultados=hist_dir,
        fontes_web=fontes_gol,
        mapeamento=mapa_gol,
        get=lambda url, **_kw: chamadas_urls.append(url) or _Resp("<html></html>"),
        caminho_controle_fontes=cf_path,
        caminho_controle_noticias=cn_path,
        agora=terca_manha,
        standby_rss=standby_ter,
    )
    assert itens_sem == []
    assert not any("trivela.test" in u for u in chamadas_urls)
    assert any(s.get("motivo") == "fonte_obrigatoria" and s.get("titulo") == "Gol Contra" for s in standby_ter)
    assert not cf_path.exists()

    # Defense-in-depth também no Pipeline.preparar_grupos quando recebe só item RSS em dia útil
    pipe = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe.pasta_saida = tmp_path / "out_ter"
    pipe.pasta_historico = hist_dir
    pipe.pasta_saida.mkdir()
    pipe._agora_ref = terca_manha
    pipe._hoje_ref = terca_manha.date()
    item_rss_avulso = {
        "id": None,
        "assunto": "tns sports (15/12/2026)",
        "remetente": "tns sports",
        "data": "Tue, 15 Dec 2026 08:25:00 -0300",
        "conteudo_html": "<p>Somente RSS</p>",
        "eh_html": True,
        "fonte_chave": "tns sports",
        "origem": "rss",
    }
    assert pipe.preparar_grupos([dict(item_rss_avulso)]) == []
    assert len(pipe.em_standby) == 1
    assert pipe.em_standby[0].titulo_base == "Gol Contra"
    assert "tns sports" in pipe.em_standby[0].aguardando

    # Escapes manuais (--forcar-pares, --forcar, --so-rss, --grupo) liberam normalmente
    for kw_escape in (
        {"forcar_pares": True},
        {"forcar": True},
        {"so_rss": True},
        {"grupos": ["Gol Contra"]},
    ):
        pipe_esc = Pipeline(
            Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True, **kw_escape),
            _ExtratorDummy(),
            None,
            None,
        )
        pipe_esc.pasta_saida = pipe.pasta_saida
        pipe_esc.pasta_historico = hist_dir
        pipe_esc._agora_ref = terca_manha
        pipe_esc._hoje_ref = terca_manha.date()
        cfgs_esc = pipe_esc.preparar_grupos([dict(item_rss_avulso)])
        assert len(cfgs_esc) == 1 and cfgs_esc[0].titulo_base == "Gol Contra"

    # 2) Terça COM tns sports no site direto -> coleta RSS + site normalmente (como complemento)
    html_site_sports = (
        "<html><body><h1>the news sports — 15/12/2026</h1>"
        "<p>Edição completa do TNS Sports de 15/12/2026 sobre Brasileirão.</p></body></html>"
    )
    standby_web = []
    itens_com_site = buscar_edicoes_faltantes_na_web(
        emails_atuais=[],
        pasta_resultados=hist_dir,
        fontes_web=fontes_gol,
        mapeamento=mapa_gol,
        get=lambda url, **_kw: _Resp(rss_xml if "trivela" in url else html_site_sports),
        caminho_controle_fontes=cf_path,
        caminho_controle_noticias=cn_path,
        agora=terca_manha,
        standby_rss=standby_web,
    )
    assert standby_web == []
    assert any(it.get("origem") == "rss" for it in itens_com_site)
    assert any(it.get("origem") != "rss" and "thenews.com.br/newsletter/sports" in it.get("url", "") for it in itens_com_site)

    # 3) Terça COM tns sports no Gmail -> libera e complementa com RSS
    email_gmail = _email_dummy("tns sports: 15/12/2026", remetente="sports@thenews.com.br", msg_id="gm-sports")
    itens_com_gmail = buscar_edicoes_faltantes_na_web(
        emails_atuais=[dict(email_gmail)],
        pasta_resultados=hist_dir,
        fontes_web=fontes_gol,
        mapeamento=mapa_gol,
        get=lambda url, **_kw: _Resp(rss_xml if "trivela" in url else "<html></html>"),
        caminho_controle_fontes=cf_path,
        caminho_controle_noticias=tmp_path / "cn_ter_gm.json",
        agora=terca_manha,
    )
    assert len(itens_com_gmail) == 1 and itens_com_gmail[0]["origem"] == "rss"
    cfgs_unif = pipe.preparar_grupos([dict(email_gmail), itens_com_gmail[0]])
    assert len(cfgs_unif) == 1
    assert cfgs_unif[0].origem_montagem == "email + RSS/ESPN"
    assert cfgs_unif[0].unificar is True

    # 4) Sábado à tarde -> roda livremente somente com RSS (sem exigir tns sports)
    rss_xml_sab = rss_xml.replace("Tue, 15 Dec 2026", "Sat, 19 Dec 2026").replace("city-bradford", "city-sabado")
    standby_sab = []
    itens_sab = buscar_edicoes_faltantes_na_web(
        emails_atuais=[],
        pasta_resultados=hist_dir,
        fontes_web=fontes_gol,
        mapeamento=mapa_gol,
        get=lambda url, **_kw: _Resp(rss_xml_sab if "trivela" in url else "<html></html>"),
        caminho_controle_fontes=tmp_path / "cf_sab.json",
        caminho_controle_noticias=tmp_path / "cn_sab.json",
        agora=sabado_tarde,
        standby_rss=standby_sab,
    )
    assert standby_sab == []
    assert len(itens_sab) == 1 and itens_sab[0]["origem"] == "rss"


# ---------------------------------------------------------------------------
# 2. Ata de Reunião & Alucinação à tarde + tns better work livre de turno
# ---------------------------------------------------------------------------


def test_v57_ata_alucinacao_tarde_e_tns_better_work_independente(tmp_path):
    from espelho_magico.web_sources import _inferir_prefixo_de_url

    terca = datetime.date(2026, 12, 15)
    assert config.GRADE_PROGRAMAS["Ata de Reunião"]["turno"] == "tarde"
    assert config.GRADE_PROGRAMAS["Alucinação Sintética"]["turno"] == "tarde"
    assert config.fonte_isenta_de_turno(["tns better work"]) is True
    assert config.fonte_isenta_de_turno(["tns business", "techdrops"]) is False
    assert config.FONTES_WEB["tns better work"]["tipo"] == "thenews"
    assert config.FONTES_WEB["tns better work"]["arquivo_url"] == "https://thenews.com.br/newsletter/jobs"
    assert (
        _inferir_prefixo_de_url(
            "https://thenews.com.br/newsletter/jobs/280-o-que-realmente-e-fluencia-em-ia",
            "<html></html>",
            None,
            config.MAPEAMENTO_PREFIXOS,
        )
        == "tns better work"
    )

    # De manhã na terça: Ata/Alucinação NÃO elegíveis, mas tns better work passa no Pipeline e na busca web
    assert config.programa_elegivel_na_grade("Ata de Reunião", data=terca, turno="manha")[0] is False
    assert config.programa_elegivel_na_grade("Ata de Reunião", data=terca, turno="tarde")[0] is True
    assert config.programa_elegivel_na_grade("Alucinação Sintética", data=terca, turno="tarde")[0] is True

    # Verifica que buscar_edicoes_faltantes_na_web consulta tns better work mesmo no turno manhã
    urls_web_manha = []
    buscar_edicoes_faltantes_na_web(
        emails_atuais=[],
        pasta_resultados=tmp_path / "hist_bw",
        fontes_web={
            "tns better work": {"tipo": "beehiiv", "arquivo_url": "https://thejobs.test/archive", "turno_override": "ambos"},
            "tns business": {"tipo": "thenews", "arquivo_url": "https://thenews.test/newsletter/business"},
        },
        get=lambda url, **_kw: urls_web_manha.append(url) or _Resp("<html></html>"),
        programas_permitidos=config.listar_programas_na_grade(data=terca, turno="manha"),
        agora=datetime.datetime(2026, 12, 15, 9, 0),
    )
    assert any("thejobs.test" in u for u in urls_web_manha)
    assert not any("thenews.test" in u for u in urls_web_manha)

    # tns better work de manhã entra; tns business/techdrops/aidrops ficam bloqueados de manhã
    pipe_manha = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True, turno="manha"),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe_manha.pasta_saida = tmp_path / "out_bw"
    pipe_manha.pasta_historico = tmp_path / "hist_bw"
    pipe_manha.caminho_controle_edicoes = tmp_path / "ce_bw.json"
    pipe_manha.caminho_controle_fontes = tmp_path / "cf_bw.json"
    pipe_manha.pasta_saida.mkdir()
    pipe_manha.pasta_historico.mkdir(exist_ok=True)
    pipe_manha._agora_ref = datetime.datetime(2026, 12, 15, 9, 0)
    pipe_manha._hoje_ref = terca

    e_bw = _email_dummy("tns better work: liderança hoje", remetente="tns better work", data_rfc="Tue, 15 Dec 2026 08:00:00 -0300")
    e_tech = _email_dummy("techdrops: IA corporativa", remetente="techdrops", data_rfc="Mon, 14 Dec 2026 09:00:00 -0300")
    e_bus = _email_dummy("tns business: resultados", remetente="tns business", data_rfc="Tue, 15 Dec 2026 14:30:00 -0300")
    e_ai = _email_dummy("aidrops: agentes", remetente="aidrops", data_rfc="Tue, 15 Dec 2026 14:30:00 -0300")

    cfgs_manha = pipe_manha.preparar_grupos([dict(e_bw), dict(e_tech), dict(e_bus), dict(e_ai)])
    assert [c.chave for c in cfgs_manha] == ["tns better work"]

    # Simula que tns better work rodou de manhã e gravou Ata #137 + controle_fontes["tns better work"]
    (pipe_manha.pasta_historico / "Ata de Reunião #137.md").write_text(
        "# terça-feira, 15 de dezembro de 2026\n\n## Liderança\n\nTexto.\n",
        encoding="utf-8",
    )
    pipe_manha.caminho_controle_edicoes.write_text(
        json.dumps({"Ata de Reunião": {"numero": 137, "ultima_data": "2026-12-15"}}),
        encoding="utf-8",
    )
    pipe_manha.caminho_controle_fontes.write_text(
        json.dumps({"tns better work": {"ultima_data": "2026-12-15", "urls": []}}),
        encoding="utf-8",
    )

    # Mais tarde à tarde: techdrops + tns business NÃO são bloqueados pela edição da manhã,
    # mas tns better work repetido NO MESMO DIA continua bloqueado!
    pipe_tarde = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True, turno="tarde"),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe_tarde.pasta_saida = tmp_path / "out_bw_tarde"
    pipe_tarde.pasta_historico = pipe_manha.pasta_historico
    pipe_tarde.caminho_controle_edicoes = pipe_manha.caminho_controle_edicoes
    pipe_tarde.caminho_controle_fontes = pipe_manha.caminho_controle_fontes
    pipe_tarde.pasta_saida.mkdir()
    pipe_tarde._agora_ref = datetime.datetime(2026, 12, 15, 15, 0)
    pipe_tarde._hoje_ref = terca

    cfgs_tarde = pipe_tarde.preparar_grupos([dict(e_bw), dict(e_tech), dict(e_bus), dict(e_ai)])
    assert {c.titulo_base for c in cfgs_tarde} == {"Ata de Reunião", "Alucinação Sintética"}
    cfg_ata = next(c for c in cfgs_tarde if c.titulo_base == "Ata de Reunião")
    assert set(cfg_ata.chaves_fontes) == {"techdrops", "tns business"}
    assert cfg_ata.nome_final == "Ata de Reunião #138.md"
    assert any(t == "Ata de Reunião" and "controle de fontes" in m for t, m in pipe_tarde.ignorados_grade)

    # Caso inverso: par techdrops + tns business já saiu à tarde -> tns better work que chega depois NÃO é bloqueado
    pipe_tarde.caminho_controle_fontes.write_text(
        json.dumps({
            "techdrops": {"ultima_data": "2026-12-15", "urls": []},
            "tns business": {"ultima_data": "2026-12-15", "urls": []},
        }),
        encoding="utf-8",
    )
    assert programa_ja_gerado_hoje(
        "Ata de Reunião",
        ["tns better work"],
        hoje=terca,
        pasta_historico=pipe_tarde.pasta_historico,
        caminho_controle_edicoes=pipe_tarde.caminho_controle_edicoes,
        caminho_controle_fontes=pipe_tarde.caminho_controle_fontes,
    )[0] is False
    assert programa_ja_gerado_hoje(
        "Ata de Reunião",
        ["techdrops", "tns business"],
        hoje=terca,
        pasta_historico=pipe_tarde.pasta_historico,
        caminho_controle_edicoes=pipe_tarde.caminho_controle_edicoes,
        caminho_controle_fontes=pipe_tarde.caminho_controle_fontes,
    )[0] is True


# ---------------------------------------------------------------------------
# 3. Fechamento de Caixa preservado + 4. Redundância do Pipoca Vencida
# ---------------------------------------------------------------------------


def test_v57_fechamento_preservado_e_pipoca_redundante(tmp_path):
    assert config.GRADE_PROGRAMAS["Fechamento de Caixa"] == {
        "turno": "manha",
        "dias_semana": ["seg", "ter", "qua", "qui", "sex"],
    }

    pipe = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, respeitar_grade=True, turno="manha"),
        _ExtratorDummy(),
        None,
        None,
    )
    pipe.pasta_saida = tmp_path / "out_fech"
    pipe.pasta_historico = tmp_path / "hist_fech"
    pipe.pasta_saida.mkdir()
    pipe.pasta_historico.mkdir()
    pipe._agora_ref = datetime.datetime(2026, 12, 15, 9, 0)
    pipe._hoje_ref = datetime.date(2026, 12, 15)

    e_tns = _email_dummy("tns money: mercados", remetente="tns money", data_rfc="Tue, 15 Dec 2026 07:00:00 -0300")
    e_md = _email_dummy("moneydrops: bolsa", remetente="moneydrops", data_rfc="Tue, 15 Dec 2026 07:30:00 -0300")

    # Terça com apenas tns money -> stand-by aguardando moneydrops
    assert pipe.preparar_grupos([dict(e_tns)]) == []
    assert len(pipe.em_standby) == 1
    assert pipe.em_standby[0].titulo_base == "Fechamento de Caixa"
    assert pipe.em_standby[0].aguardando == "moneydrops"

    # Terça com os 2 -> par completo unificado
    cfgs_par = pipe.preparar_grupos([dict(e_tns), dict(e_md)])
    assert len(cfgs_par) == 1
    assert cfgs_par[0].titulo_base == "Fechamento de Caixa"
    assert cfgs_par[0].unificar is True

    # Redundância do Pipoca Vencida no config.json
    cfg_pipoca = config.FONTES_WEB["notícias de entretenimento"]
    assert cfg_pipoca["hora_minima"] == "16:50"
    assert cfg_pipoca["max_por_dia"] == 1
    assert "https://ovicio.com.br/category/filmes/feed/" in cfg_pipoca["urls"]
    assert "https://ovicio.com.br/category/series/feed/" in cfg_pipoca["urls"]
    assert "https://ovicio.com.br/category/streaming/feed/" in cfg_pipoca["urls"]
    assert "https://variety.com/feed/" in cfg_pipoca["urls"]
    assert "https://www.hollywoodreporter.com/feed/" in cfg_pipoca["urls"]
    tri_pip = config.obter_config_triagem("Pipoca Vencida")
    assert tri_pip["max_destaques"] == 5 and tri_pip["max_giro_items"] == 7
