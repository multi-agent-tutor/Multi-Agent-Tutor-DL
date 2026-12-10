"""Réglages communs : les tests ne dépendent pas du ``.env`` local et n'écrivent pas dans ``data/cache``."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _env_neutre(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from api import explications

    monkeypatch.delenv("LLM_MLOCK", raising=False)
    monkeypatch.setattr(explications, "DOSSIER", tmp_path / "cache_explications")
    explications.vider()
