# -*- coding: utf-8 -*-
"""Testes offline da release v6.14: prompts, vídeo curto, anti-meta-talk, memória neutra e higiene."""

import json
import re
from pathlib import Path

from espelho_magico.consolidacao import condensar_listas_longas_materia, sanear_mecanismo_prosa
from espelho_magico.memoria_editorial import formatar_callback_memoria
from espelho_magico.prompt_renderer import validar_todas_combinacoes_prompts
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import (
    _numeros,
    auditar_markdown_qa,
    detectar_callbacks_memoria_truncados,
)

ROOT = Path(__file__).resolve().parent.parent


def test_versao_v614_paridade_e_higiene_centralizada():
    assert VERSAO_ORQUESTRADOR.startswith("v6.14")
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    dyn = json.loads((ROOT / "prompts/dinamicas.json").read_text(encoding="utf-8"))
    assert cfg["prompts_dinamicas"] == dyn
    higiene = cfg["prompts_higiene"]
    assert "memória central do caos" in higiene["termos_banidos_pt"]
    assert "listados na fonte" in higiene["termos_banidos_pt"]
    assert "agilidade mecânica" in higiene["termos_banidos_pt"]
    assert "mechanism" in higiene["termos_banidos_en"]
    assert "under the hood" in higiene["termos_banidos_en"]
    assert "bastidores" in higiene["meta_talk_video_pt"]


def test_video_curto_v614_narrador_ressalvas_visual_e_cta():
    raw = (ROOT / "prompts/video_curto_pt_br_universal.md").read_text(encoding="utf-8")
    m = re.search(r"```text\s*\n(.*?)\n```", raw, re.S)
    assert m is not None
    txt = m.group(1)
    assert len(txt) <= 5000
    assert "narrador onisciente desencarnado" in txt.lower()
    assert "zero avatar" in txt.lower()
    assert "erro humano de configuração para a ia" in txt.lower()
    assert "indivíduo isolado" in txt.lower()
    assert "vexame histórico" in txt.lower()
    for termo in ("bastidores", "mecanismo", "mecânica", "fontes", "aspas", "ecossistema", "banho de sangue", "puro suco de"):
        assert f'"{termo}"' in txt.lower(), f"Falta veto a '{termo}' no vídeo curto"
    assert "#357" in txt
    assert "trezentos e cinquenta e sete" in txt
    assert "podcast/microfone/áudio" in txt.lower()
    assert "clave de sol" in txt.lower()
    assert "no spotify, link na bio. fui!" in txt.lower()


def test_podcasts_pt_en_banidos_escala_genero_e_cobertura():
    tpl_pt = (ROOT / "prompts/template_base.txt").read_text(encoding="utf-8")
    for termo in (
        "mecanismos",
        "mecânica",
        "agilidade mecânica",
        "bastidores",
        "entre aspas",
        "enquete",
        "memória central do caos",
        "listados na fonte",
        "concordância de gênero",
        "milhões/bilhões/trilhões",
    ):
        assert termo in tpl_pt.lower(), f"Falta '{termo}' em template_base.txt"

    tpl_en = (ROOT / "prompts/podcast_en_the_out_of_order_dispatch.md").read_text(encoding="utf-8")
    for termo in (
        "mechanism",
        "mechanisms",
        "mechanics",
        "under the hood",
        "behind the scenes",
        "central do caos memory",
        "central chaos",
        "cars.com",
        "grammatical gender",
        "never shortcut market/indicator blocks",
    ):
        assert termo in tpl_en.lower(), f"Falta '{termo}' em podcast_en_the_out_of_order_dispatch.md"

    progs = json.loads((ROOT / "prompts/programas.json").read_text(encoding="utf-8"))["programas"]
    assert "operaram no radar" in progs["Fechamento de Caixa"]["FOCO_E_RITMO"]
    assert "IFIX" in progs["Fechamento de Caixa"]["FOCO_E_RITMO"]
    assert "operaram no radar" in progs["Gol Contra"]["FOCO_E_RITMO"]


def test_dinamicas_protecao_mortes_vitimas_e_cta_bate_bola():
    dyn = json.loads((ROOT / "prompts/dinamicas.json").read_text(encoding="utf-8"))
    for k in ("dilema_impossivel", "pergunta_bomba_spotify"):
        pt_v = dyn["pt"]["saideira"][k].lower()
        en_v = dyn["en"]["saideira"][k].lower()
        assert "morte" in pt_v and "vítima" in pt_v
        assert "death" in en_v and "victim" in en_v

    cta_pt = dyn["pt"]["fecho"]["cta_bate_bola"]
    assert "[APRESENTADORA (VOZ FEMININA)]" in cta_pt
    assert "[APRESENTADOR (VOZ MASCULINA)]" in cta_pt
    assert cta_pt.index("APRESENTADORA") < cta_pt.index("APRESENTADOR (VOZ MASCULINA)")

    cta_en = dyn["en"]["fecho"]["cta_bate_bola"]
    assert "[MALE HOST]" in cta_en and "[FEMALE HOST]" in cta_en
    assert cta_en.index("[MALE HOST]") < cta_en.index("[FEMALE HOST]")


def test_callback_neutro_compatibilidade_legado_e_isolamento_en():
    cb_pt = formatar_callback_memoria(
        {
            "programa": "Boletim Fora de Ordem",
            "edicao": 356,
            "data_iso": "2026-12-21",
            "resumo_1_linha": "Câmara discutiu proposta tributária.",
        },
        idioma="pt",
    )
    assert cb_pt.startswith("> *Contexto anterior (Boletim Fora de Ordem #356, 21/12/2026):")
    assert "memória central do caos" not in cb_pt.lower()
    assert "#356" in cb_pt

    cb_en = formatar_callback_memoria(
        {
            "programa": "The Out of Order Dispatch",
            "edicao": 45,
            "data_iso": "2026-10-16",
            "resumo_1_linha": "Ottawa proposed new housing credits.",
        },
        idioma="en",
    )
    assert cb_en.startswith("> *Previously on edition #45 (Oct 16, 2026):")
    assert "central do caos memory" not in cb_en.lower()
    assert "#45" in cb_en

    # Imunidade numérica e detecção de truncamento no formato novo
    md_base = "# Boletim Fora de Ordem #357 — terça-feira, 22 de dezembro de 2026\n\n## Proposta tributária\n\nTexto atual com R$ 10 milhões.\n"
    md_novo = f"# Boletim Fora de Ordem #357 — terça-feira, 22 de dezembro de 2026\n\n## Proposta tributária\n\n{cb_pt}\n\nTexto atual com R$ 10 milhões.\n"
    assert _numeros(md_novo) == _numeros(md_base)
    assert detectar_callbacks_memoria_truncados(md_novo) == []

    md_trunc = "# Boletim #357\n\n## Teste\n\n> *Contexto anterior (Boletim #356, 21/12/2026): O governo enviou proposta de.*\n\nCorpo.\n"
    assert detectar_callbacks_memoria_truncados(md_trunc)

    # Vazamento do novo formato PT dentro de episódio EN deve continuar acusado
    md_en_vaz = f"# Tuesday, December 22, 2026\n\n## Tax Bill\n\n{cb_pt}\n\nLawmakers voted on the bill.\n"
    qa_vaz = auditar_markdown_qa(md_en_vaz, nome="The Out of Order Dispatch #102", idioma="en")
    assert any(a["codigo"] == "vazamento_portugues_en" and a["nivel"] == "erro" for a in qa_vaz["alertas"])

    # Compatibilidade retroativa com arquivos legados
    md_legado = (
        "# Boletim Fora de Ordem #356 — segunda-feira, 21 de dezembro de 2026\n\n"
        "## Proposta tributária\n\n"
        "> **Memória Central do Caos:** assunto já comentado no Boletim Fora de Ordem #355 (20/12/2026) — Câmara iniciou debate.\n\n"
        "Texto completo sobre o andamento da proposta no Congresso Nacional.\n"
    )
    qa_leg = auditar_markdown_qa(md_legado, nome="Boletim Fora de Ordem #356.md", idioma="pt", programa="Boletim Fora de Ordem")
    assert not any(a["nivel"] == "erro" for a in qa_leg["alertas"])


def test_lista_condensada_sem_metalinguagem_e_sanear_mecanismo_plural():
    itens = [f"- Jogador{i} (Clube{i}): {30 + i} milhões de euros." for i in range(15)]
    md = "# Gol Contra #230\n\n## Mercado\n\n" + "\n".join(itens) + "\n"
    out, info = condensar_listas_longas_materia(md, idioma="pt")
    assert info["listas_condensadas"] == 1
    assert "listados na fonte" not in out.lower()
    assert "outras movimentações menores do período" in out

    frase = (
        'Os mecanismos de rastreamento foram revisados, a mecânica da coisa mudou, '
        'mas o trecho "mecanismos de rastreamento" e “mecanismo” ficam preservados.'
    )
    limpa = sanear_mecanismo_prosa(frase)
    assert limpa.startswith("Os sistemas de rastreamento foram revisados, o funcionamento mudou")
    assert '"mecanismos de rastreamento"' in limpa
    assert "“mecanismo”" in limpa


def test_demais_prompts_alinhados_e_tetos_globais():
    ig = (ROOT / "prompts/legenda_instagram_pt_br_universal.md").read_text(encoding="utf-8")
    sp_pt = (ROOT / "prompts/spotify_pt_br_universal.md").read_text(encoding="utf-8")
    sp_en = (ROOT / "prompts/spotify_en_the_out_of_order_dispatch.md").read_text(encoding="utf-8")
    yt_t = (ROOT / "prompts/template_video_youtube.txt").read_text(encoding="utf-8")
    yt_b = (ROOT / "prompts/video_youtube_boletim_fora_de_ordem.txt").read_text(encoding="utf-8")
    ext_md = (ROOT / "espelho_magico/prompts/espelho_magico.md").read_text(encoding="utf-8")
    uni_md = (ROOT / "espelho_magico/prompts/unificacao.md").read_text(encoding="utf-8")

    for doc in (ig, sp_pt, yt_t, yt_b):
        assert "mecanismos" in doc.lower() and "mecânica" in doc.lower()
        assert "erro humano de configuração" in doc.lower()
    assert "behind the scenes" in sp_en.lower() and "under the hood" in sp_en.lower()
    assert "331 a 0" in uni_md
    assert "erro humano de configuração" in ext_md.lower()
    assert "coletivo" in ext_md.lower()
    assert len(ext_md) <= 12000

    res = validar_todas_combinacoes_prompts()
    assert len(res) == 10
    for prog, info in res.items():
        assert info["max"] <= 4500, f"{prog} max={info['max']}"
        assert info["max_expandido"] <= 4500, f"{prog} max_expandido={info['max_expandido']}"
        assert info["max_expandido_com_quiz"] <= 4500, f"{prog} max_expandido_com_quiz={info['max_expandido_com_quiz']}"
