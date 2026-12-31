"""Testes automatizados (100% offline) do hotfix v6.12.1."""
import json
from pathlib import Path

from espelho_magico.consolidacao import (
    descolar_e_reorganizar_giro,
    promover_subsecoes_desconexas,
    remover_tags_entidade_vazadas,
    sanitizar_markdown_final,
)
from espelho_magico.memoria_editorial import (
    deduplicar_contra_ultimos_episodios,
    eh_requentamento_memoria_recente,
    indexar_markdown_memoria,
)
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import (
    aplicar_limpeza_estrutural_pos_auditoria,
    auditar_markdown_qa,
    auto_reparar_qa_cirurgico,
)

_BULLETS_DISTINTOS = [
    "- **Endrick:** O atacante permanecerá no Real Madrid após proposta de 80 milhões de euros.",
    "- **Caio Bonfim:** O brasileiro conquistou o bronze no Circuito Mundial de Marcha Atlética.",
    "- **Palmeiras Feminino:** A equipe garantiu o pentacampeonato paulista contra a Ferroviária.",
    "- **Jefté:** O lateral recebeu suspensão de dois anos por uso de substância proibida.",
    "- **Arthur Sales:** O atleta sul-africano segue internado após choque violento de cabeça.",
    "- **Tiago Nunes:** O treinador negocia transferência para assumir o Tigres no México.",
    "- **Fluminense:** O lateral Richard Wendel despertou interesse de clubes da Europa.",
    "- **Cruzeiro:** Luis Sinisterra iniciou transição física na Toca da Raposa após cirurgia.",
    "- **Vasco:** A diretoria aceitou empréstimo do atacante Claudio Spinelli ao Mirassol.",
    "- **Sport:** O clube confirmou Fábio Matias como novo comandante técnico para a temporada.",
    "- **Liverpool:** O atacante Gakpo marcou duas vezes na vitória sobre o Tottenham.",
    "- **Raphinha:** O jogador distribuiu 2.400 cestas básicas em comunidades gaúchas.",
    "- **Inter Miami:** O clube renovou o patrocínio máster por mais três temporadas.",
]


def test_versao_v612_1():
    assert VERSAO_ORQUESTRADOR.startswith(("v6.1", "v7."))


def test_descolar_e_reorganizar_giro_agrupa_e_remove_duplicata_pos_descolamento():
    itens = " ".join(_BULLETS_DISTINTOS)
    md = (
        "# Gol Contra #228 — segunda-feira, 21 de dezembro de 2026\n\n"
        "## Mercado da Bola: Acordos e reforços\n\n"
        "O futebol brasileiro teve movimentações importantes. "
        "O Grêmio oficializou a chegada de Bruno Rodrigues, ex-Palmeiras, com vínculo até 2029.\n\n"
        "## Giro Rápido\n\n"
        f"{itens} - **Grêmio:** O clube oficializou a chegada do atacante Bruno Rodrigues, ex-Palmeiras, com contrato até 2029.\n"
    )
    limpo = descolar_e_reorganizar_giro(md, programa="Gol Contra", idioma="pt", consolidar=True)
    # Grêmio duplicado no Giro deve ser podado; 13 bullets distintos (> 12) são agrupados em ###.
    assert limpo.count("Bruno Rodrigues") == 1
    assert "### " in limpo
    qa = auditar_markdown_qa(limpo, nome="Gol Contra #228", idioma="pt", programa="Gol Contra")
    cods = {a.get("codigo") for a in (qa.get("alertas") or [])}
    assert "lista_longa" not in cods
    assert "giro_requenta_pauta_principal" not in cods


def test_auto_reparo_reorganiza_giro_quando_llm_achata_subsecoes():
    bullets_10 = "\n".join(_BULLETS_DISTINTOS[:10])
    md_orig = (
        "# Gol Contra #228 — segunda-feira, 21 de dezembro de 2026\n\n"
        "## Mercado da Bola\n\n"
        "O Grêmio oficializou a chegada de Bruno Rodrigues, ex-Palmeiras, com contrato até 2029.\n\n"
        "## Giro Rápido\n\n"
        f"{bullets_10}\n"
        "- **Grêmio:** O clube oficializou a chegada do atacante Bruno Rodrigues, ex-Palmeiras, com contrato até 2029.\n"
    )
    qa_ini = auditar_markdown_qa(md_orig, nome="Gol Contra #228", idioma="pt", programa="Gol Contra")

    def _ia_achata_subsecoes(payload, prompt):
        # Simula LLM que remove o bullet errado, mas devolve o Giro sem subtítulos ###.
        return (
            "# Gol Contra #228 — segunda-feira, 21 de dezembro de 2026\n\n"
            "## Mercado da Bola\n\n"
            "O Grêmio oficializou a chegada de Bruno Rodrigues, ex-Palmeiras, com contrato até 2029.\n\n"
            "## Giro Rápido\n\n"
            f"{bullets_10}\n"
        )

    out, info = auto_reparar_qa_cirurgico(
        md_orig,
        qa_ini.get("alertas") or [],
        idioma="pt",
        nome="Gol Contra #228",
        programa="Gol Contra",
        reparar_ia=_ia_achata_subsecoes,
    )
    assert info["aceito"] is True
    # v7.3.1-alpha (BL-017): 10 bullets (<= 12) permanecem em lista plana sem ### e sem lista_longa.
    assert "### " not in out
    qa_fim = auditar_markdown_qa(out, nome="Gol Contra #228", idioma="pt", programa="Gol Contra")
    assert all(a.get("codigo") != "lista_longa" for a in (qa_fim.get("alertas") or []))


def test_dedup_bullet_curto_giro_contra_memoria_recente(tmp_path):
    db = tmp_path / "memoria.db"
    indexar_markdown_memoria(
        "# Gol Contra #227 — sábado, 19 de dezembro de 2026\n\n"
        "## Londrina anuncia contratação do atacante Willian Bigode\n\n"
        "O Londrina oficializou a chegada de Willian Bigode, de 40 anos, como principal reforço para a temporada de 2027.\n",
        nome_arquivo="Gol Contra #227.md",
        programa="Gol Contra",
        caminho_db=db,
    )
    md_atual = (
        "# Gol Contra #228 — segunda-feira, 21 de dezembro de 2026\n\n"
        "## Real Madrid vence com gols de Mbappé\n\n"
        "O Real Madrid venceu fora de casa e segue na disputa pela liderança espanhola.\n\n"
        "## Giro Rápido\n\n"
        "- **Londrina:** O atacante Willian Bigode confirmou que disputará a Série C pelo clube em 2027.\n"
        "- **Caio Bonfim:** O brasileiro conquistou o bronze no Circuito Mundial de Marcha Atlética.\n"
    )
    out, info = deduplicar_contra_ultimos_episodios(
        md_atual, programa="Gol Contra", edicao_atual=228, caminho_db=db
    )
    assert "Willian Bigode" not in out
    assert "Caio Bonfim" in out
    assert info["removidos"]


def test_bullet_curto_com_numero_novo_nao_e_barrado():
    antigos = [
        {
            "origem": "secao",
            "edicao": 227,
            "data_iso": "2026-12-19",
            "titulo_secao": "Londrina anuncia contratação do atacante Willian Bigode",
            "entidades_chave": "Londrina | Willian Bigode",
            "resumo_1_linha": "O Londrina oficializou a chegada de Willian Bigode para 2027.",
        }
    ]
    bullet_novo = "Londrina: O atacante Willian Bigode marcou 2 gols em estreia no amistoso preparatório."
    rep, _ = eh_requentamento_memoria_recente(bullet_novo, bullet_novo, antigos)
    assert rep is False


def test_remove_tags_entidade_vazadas_en():
    texto = (
        "# Diagnóstico Sincero #100 — segunda-feira, 21 de dezembro de 2026\n\n"
        "## Novo protocolo clínico\n\n"
        "A OMS (Organization) e o pesquisador (Role) publicaram alerta com a Anvisa (Government Agency) "
        "sobre a startup MedLab (Company).\n"
    )
    limpo = remover_tags_entidade_vazadas(texto)
    for tag in ("(Organization)", "(Role)", "(Government Agency)", "(Company)"):
        assert tag not in limpo
    assert "OMS" in limpo and "Anvisa" in limpo and "MedLab" in limpo


def test_promover_subsecoes_mpox_mantem_filha_aninhada():
    md = (
        "# Diagnóstico Sincero #100 — segunda-feira, 21 de dezembro de 2026\n\n"
        "## Ministério da Saúde alerta para alta de casos graves de Covid-19\n\n"
        "O órgão divulgou balanço semanal com foco em internações respiratórias por Covid-19 no inverno.\n\n"
        "### Brasil ultrapassa 3 mil casos de Mpox em 2026\n\n"
        "O boletim epidemiológico aponta avanço contínuo da Mpox e reforça alerta sobre oferta de vacinas "
        "e estratégias de imunização nas capitais.\n\n"
        "### Escassez de vacinas e critérios de imunização\n\n"
        "Especialistas relatam falta de doses e discutem critérios prioritários de imunização para grupos de risco.\n"
    )
    out = promover_subsecoes_desconexas(md)
    assert "\n## Brasil ultrapassa 3 mil casos de Mpox em 2026\n" in out
    assert "\n### Escassez de vacinas e critérios de imunização\n" in out
    assert "\n## Escassez de vacinas e critérios de imunização" not in out
    idx_mpox = out.index("\n## Brasil ultrapassa 3 mil casos de Mpox em 2026")
    idx_vac = out.index("\n### Escassez de vacinas e critérios de imunização")
    assert idx_vac > idx_mpox


def test_template_base_e_dinamicas_sem_clausula_duplicada():
    tpl = Path("prompts/template_base.txt").read_text(encoding="utf-8")
    assert "só fecham juntos em {LUTO_ABERTURA} ou crime grave." in tpl
    assert "{LUTO_ABERTURA}, tragédia ou crime grave." not in tpl

    cfg = json.loads(Path("config.json").read_text(encoding="utf-8"))
    dyn = json.loads(Path("prompts/dinamicas.json").read_text(encoding="utf-8"))
    assert cfg["prompts_dinamicas"] == dyn
    pt_cl = dyn["pt"]["atrito"]["choque_de_lentes"]
    en_cl = dyn["en"]["atrito"]["choque_de_lentes"]
    assert "só fecham juntos" not in pt_cl
    assert "unite only" not in en_cl
    assert "APRESENTADOR" in pt_cl and "APRESENTADORA" in pt_cl
    assert "MALE HOST" in en_cl and "FEMALE HOST" in en_cl


def test_aplicar_limpeza_estrutural_pos_auditoria_integra_tags_e_giro():
    bullets = "\n".join(_BULLETS_DISTINTOS[:9])
    md = (
        "# Gol Contra #228 — segunda-feira, 21 de dezembro de 2026\n\n"
        "## Fifa discute calendário internacional\n\n"
        "A Fifa (Organization) debateu mudanças com clubes europeus.\n\n"
        "## Giro Rápido\n\n"
        f"{bullets}\n"
    )
    limpo = aplicar_limpeza_estrutural_pos_auditoria(md, idioma="pt", programa="Gol Contra")
    assert "(Organization)" not in limpo
    # v7.3.1-alpha (BL-017): 9 bullets (<= 12) permanecem em lista plana sem ### genéricos.
    assert "### " not in limpo
    limpo2 = sanitizar_markdown_final(md, consolidar=True, idioma="pt", programa="Gol Contra")
    assert "(Organization)" not in limpo2
    assert "### " not in limpo2
