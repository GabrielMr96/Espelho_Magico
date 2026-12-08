import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def _isolar_artefatos_locais(tmp_path, monkeypatch):
    """Impede que testes unitários poluam metricas_execucao.jsonl na raiz do projeto."""
    from espelho_magico import config

    monkeypatch.setattr(config, "METRICAS_PATH", tmp_path / "metricas_teste.jsonl")
    monkeypatch.setattr(config, "TEMP_PROMPTS_DIR", tmp_path / "temp_prompts_teste")
    monkeypatch.setattr(config, "CONTROLE_EDICOES_PATH", tmp_path / "controle_edicoes_teste.json")
    monkeypatch.setattr(config, "CONTROLE_AGENDA_GOL_PATH", tmp_path / "controle_agenda_gol_teste.json")
    monkeypatch.setattr(config, "HISTORICO_PAUTAS_PATH", tmp_path / "historico_pautas_teste.json")
    monkeypatch.setattr(config, "HISTORICO_DINAMICAS_PATH", tmp_path / "historico_dinamicas_teste.json")
    monkeypatch.setenv("DESATIVAR_GROUNDING_ENTIDADES", "1")
    monkeypatch.setenv("DESATIVAR_RESULTADOS_AGENDA", "1")
