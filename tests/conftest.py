import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def _isolar_artefatos_locais(tmp_path, monkeypatch):
    """Impede que testes unitários poluam metricas_execucao.jsonl na raiz do projeto."""
    from espelho_magico import config

    monkeypatch.setattr(config, "METRICAS_PATH", tmp_path / "metricas_teste.jsonl")
