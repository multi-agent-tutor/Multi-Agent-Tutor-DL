"""Réglages communs : les tests ne dépendent pas du ``.env`` local et n'écrivent pas dans ``data/cache``."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _env_neutre(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_CACHE_EXPLICATIONS", "0")
    monkeypatch.delenv("LLM_MLOCK", raising=False)
