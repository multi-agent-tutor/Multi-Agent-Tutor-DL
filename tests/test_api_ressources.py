"""Tests T1 #27 : ``GET /resources`` répond tout de suite (catalogue chargé une fois, justifications
du LLM en cache par slide, justifications simples si le LLM est occupé ou lent)."""

from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from agents.resources import EntreeCatalogue
from api import graphe as tuteur
from api import ressources as rs
from api.main import app

client = TestClient(app)
OCCUPE = threading.Event()

SLIDE_ID = "ml_regression_lineaire_fr__s002"
CATALOGUE = [
    EntreeCatalogue(titre="La fonction de coût", url="https://exemple.org/cout", type="article",
                    concepts=["fonction de coût", "erreur quadratique"]),
    EntreeCatalogue(titre="Régression linéaire en vidéo", url="https://exemple.org/video", type="video",
                    concepts=["régression linéaire", "fonction de coût", "MSE"]),
    EntreeCatalogue(titre="Cuisine provençale", url="https://exemple.org/hors-sujet", type="article",
                    concepts=["ratatouille"]),
]


@pytest.fixture(autouse=True)
def _isolation(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Catalogue factice compté, LLM fake (configuré), état du module remis à zéro."""
    compte = {"catalogue": 0, "justifier": 0}

    def charger() -> list[EntreeCatalogue]:
        compte["catalogue"] += 1
        return list(CATALOGUE)

    def justifier(choix, *_a, **_k) -> list[str]:  # noqa: ANN001, ANN002, ANN003
        compte["justifier"] += 1
        return [f"LLM : aide pour {e.titre}" for e, _ in choix]

    # Des tests précédents (délais du graphe) laissent des threads finir en arrière-plan : l'état
    # « LLM occupé » est piloté ici par OCCUPE (voir test_occupation_llm pour le vrai indicateur).
    OCCUPE.clear()
    monkeypatch.setattr(tuteur, "llm_occupe", OCCUPE.is_set)
    monkeypatch.setattr(rs, "charger_catalogue", charger)
    monkeypatch.setattr(rs, "justifier", justifier)
    monkeypatch.setenv("LLM_BACKEND", "fake")
    monkeypatch.delenv("API_RESSOURCES_ATTENTE", raising=False)
    rs.reinitialiser()
    yield compte
    for futur in list(rs._en_cours.values()):  # ne pas laisser de tâche de fond au test suivant
        futur.result(timeout=5)
    rs.reinitialiser()


def _get(**params: str):  # noqa: ANN202
    return client.get("/resources", params={"slide_id": SLIDE_ID, **params})


def _justifications(r) -> list[str]:  # noqa: ANN001
    return [x["justification"] for x in r.json() if x["type"] != "recherche"]


def test_catalogue_charge_une_seule_fois(_isolation: dict[str, int]) -> None:
    for niveau in ("debutant", "intermediaire", "avance"):
        assert _get(niveau=niveau).status_code == 200
    assert _isolation["catalogue"] == 1


def test_justifications_llm_en_cache_par_slide(_isolation: dict[str, int]) -> None:
    premiere = _get()
    assert premiere.headers["X-Justifications"] == "llm"
    assert _justifications(premiere) == ["LLM : aide pour La fonction de coût",
                                         "LLM : aide pour Régression linéaire en vidéo"]
    deuxieme = _get()
    assert deuxieme.headers["X-Justifications"] == "cache" and deuxieme.json() == premiere.json()
    assert _isolation["justifier"] == 1
    assert _get(niveau="avance").headers["X-Justifications"] == "llm"  # autre clé : nouveau calcul
    assert _isolation["justifier"] == 2


def test_reponse_immediate_si_llm_occupe(_isolation: dict[str, int]) -> None:
    """Pendant une explication (tour du graphe), aucune attente sur le verrou du LLM."""
    OCCUPE.set()
    debut = time.perf_counter()
    r = _get()
    duree = time.perf_counter() - debut
    assert r.status_code == 200 and duree < 1.0
    assert r.headers["X-Justifications"] == "simples"
    justifs = _justifications(r)
    assert len(justifs) == 2 and all(j.startswith("Couvre : fonction de coût") for j in justifs)
    assert _isolation["justifier"] == 0  # rien mis en file d'attente sur le LLM


def test_reponse_immediate_si_llm_lent_puis_cache(monkeypatch: pytest.MonkeyPatch,
                                                   _isolation: dict[str, int]) -> None:
    """LLM libre mais lent : justifications simples tout de suite, celles du LLM à l'appel suivant."""
    libere = threading.Event()

    def justifier_lent(choix, *_a, **_k) -> list[str]:  # noqa: ANN001, ANN002, ANN003
        libere.wait(5)
        return [f"LLM lent : {e.titre}" for e, _ in choix]

    monkeypatch.setattr(rs, "justifier", justifier_lent)
    monkeypatch.setenv("API_RESSOURCES_ATTENTE", "0.05")
    debut = time.perf_counter()
    r = _get()
    assert time.perf_counter() - debut < 1.0 and r.headers["X-Justifications"] == "simples"
    assert _get().headers["X-Justifications"] == "simples"  # calcul en cours, pas relancé
    assert len(rs._en_cours) == 1
    libere.set()
    for futur in list(rs._en_cours.values()):
        futur.result(timeout=5)
    r = _get()
    assert r.headers["X-Justifications"] == "cache"
    assert _justifications(r)[0] == "LLM lent : La fonction de coût"


def test_llm_non_configure_justifications_simples(monkeypatch: pytest.MonkeyPatch,
                                                  _isolation: dict[str, int]) -> None:
    monkeypatch.setattr(rs.llm, "est_configure", lambda: False)
    r = _get()
    assert r.headers["X-Justifications"] == "simples" and _isolation["justifier"] == 0
    assert len(r.json()) == 3 and r.json()[-1]["type"] == "recherche"  # complété à MIN_RESSOURCES


def test_occupation_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    """Un tour du graphe ou un quiz marque le LLM occupé, même entre deux appels au modèle."""
    monkeypatch.undo()  # vrai ``llm_occupe``
    monkeypatch.setattr(tuteur, "_occupations", 0)
    monkeypatch.setattr(tuteur.llm, "_verrou", threading.Lock())
    assert not tuteur.llm_occupe()
    with tuteur.occupation_llm():
        assert tuteur.llm_occupe()
    assert not tuteur.llm_occupe()
    with tuteur.llm._verrou:  # génération en cours (verrou d'agents/llm.py)
        assert tuteur.llm_occupe()
