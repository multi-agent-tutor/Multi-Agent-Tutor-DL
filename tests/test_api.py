"""Tests de l'API (A1/A3) branchée sur le tuteur complet (O5) : une assertion par route.

LLM fake (voir aussi test_api_graphe.py) et modèles légers : aucun téléchargement.
"""

from __future__ import annotations

import json
import os

# Modèles légers (embeddings par hachage, reranker par mots-clés) pour le tuteur partagé d'O5.
os.environ.setdefault("TUTEUR_MODELES", "leger")

import pytest
from fastapi.testclient import TestClient

import agents.explainer as ex
from api import graphe as tuteur
from api.main import app
from api.models import QCM, Ressource
from schemas import AgentResponse, Course

client = TestClient(app)

COURSE_ID = "ml_regression_lineaire_fr"
SLIDE_ID = f"{COURSE_ID}__s002"


@pytest.fixture(autouse=True)
def _llm_fake(monkeypatch: pytest.MonkeyPatch) -> None:
    """/explain et /ask passent par le graphe (A3) : jamais le vrai modèle dans ces tests."""
    monkeypatch.setenv("LLM_BACKEND", "fake")
    monkeypatch.delenv("LLM_FAKE_REPONSE", raising=False)
    monkeypatch.setattr(ex, "_prerequis_h3", lambda: None)
    monkeypatch.setenv("API_QA", "bouchon")  # jamais bge-m3 / reranker / index Qdrant ici
    tuteur.graphe.cache_clear()


def _pdf(pages: list[tuple[str, str]]) -> bytes:
    """Un vrai petit PDF (titre en grand, texte dessous) pour l'ingestion H1."""
    import pymupdf

    doc = pymupdf.open()
    for titre, texte in pages:
        page = doc.new_page()
        page.insert_text((72, 90), titre, fontsize=24)
        page.insert_text((72, 150), texte, fontsize=12)
    return doc.tobytes()


@pytest.fixture
def depots_temporaires(tmp_path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """Dépôts et sorties de l'ingestion dans un dossier temporaire, pas dans data/."""
    import api.main as api_main

    monkeypatch.setattr(api_main, "DOSSIER_DEPOTS", tmp_path / "depots")
    monkeypatch.setattr(api_main.tuteur_complet(), "dossier_sortie", tmp_path / "processed")
    return tmp_path


@pytest.mark.usefixtures("depots_temporaires")
def test_upload_ingere_et_indexe_le_cours(monkeypatch: pytest.MonkeyPatch) -> None:
    contenu = _pdf([("Les arbres de decision", "Un arbre de decision partage les donnees selon des seuils."),
                    ("Elagage", "L'elagage retire les branches qui surapprennent.")])
    r = client.post("/upload", files={"fichier": ("Arbres de décision.pdf", contenu, "application/pdf")},
                    params={"rapide": True})
    assert r.status_code == 200, r.text
    cours = Course.model_validate(r.json())
    assert cours.id == "arbres_de_decision" and cours.nombre_slides == 2
    assert cours.slides[0].titre == "Les arbres de decision"
    # Le cours déposé est aussitôt utilisable par les agents.
    assert client.get(f"/course/{cours.id}").status_code == 200
    monkeypatch.setenv("API_QA", "auto")  # le vrai Q&A (B3) sur l'index du tuteur partagé
    tuteur.graphe.cache_clear()
    r = client.post("/ask", json={"course_id": cours.id, "slide_courante": 2,
                                  "question": "Que retire l'elagage ?"})
    assert r.status_code == 200 and AgentResponse.model_validate(r.json()).sources[0].numero == 2


@pytest.mark.usefixtures("depots_temporaires")
def test_upload_fichier_illisible() -> None:
    r = client.post("/upload", files={"fichier": ("cours.pdf", b"%PDF-1.4 factice", "application/pdf")})
    assert r.status_code == 422 and "pas pu être lu" in r.json()["detail"]


def test_upload_mauvais_format() -> None:
    r = client.post("/upload", files={"fichier": ("notes.docx", b"x", "application/octet-stream")})
    assert r.status_code == 415


@pytest.mark.usefixtures("depots_temporaires")
def test_upload_pdf_sans_texte() -> None:
    """#30 : un PDF valide mais vide est refusé au lieu de donner un cours sans contenu."""
    import pymupdf

    doc = pymupdf.open()
    doc.new_page()
    r = client.post("/upload", files={"fichier": ("vide.pdf", doc.tobytes(), "application/pdf")},
                    params={"rapide": True})
    assert r.status_code == 422


def test_get_course() -> None:
    r = client.get(f"/course/{COURSE_ID}")
    assert r.status_code == 200 and Course.model_validate(r.json()).nombre_slides == 2


def test_cours_deja_ingere_visible_par_toutes_les_routes(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """#36 et #31 : un cours de data/processed (ingéré avant le démarrage) est trouvé partout."""
    import agents.quiz as qz
    import agents.resources as res

    exemple = client.get(f"/course/{COURSE_ID}").json()
    ingere = {**exemple, "id": "cours_ingere_test",
              "slides": [{**s, "course_id": "cours_ingere_test", "id": f"cours_ingere_test__s{s['numero']:03d}"}
                         for s in exemple["slides"]]}
    (tmp_path / "cours_ingere_test").mkdir()
    (tmp_path / "cours_ingere_test" / "course.json").write_text(json.dumps(ingere), encoding="utf-8")
    monkeypatch.setattr(qz, "DOSSIER_PROCESSED", tmp_path)
    monkeypatch.setattr(res, "DOSSIER_PROCESSED", tmp_path)
    monkeypatch.setattr(res.charger_slide, "__defaults__", (tmp_path,))

    assert client.get("/course/cours_ingere_test").status_code == 200
    assert client.get("/resources", params={"slide_id": "cours_ingere_test__s002"}).status_code == 200


def test_explain() -> None:
    r = client.get(f"/slide/{SLIDE_ID}/explain", params={"niveau": "debutant"})
    assert r.status_code == 200 and AgentResponse.model_validate(r.json()).agent == "explainer"


def test_ask() -> None:
    r = client.post(
        "/ask",
        json={
            "course_id": COURSE_ID,
            "slide_courante": 2,
            "question": "Que minimise-t-on ?",
            "niveau": "intermediaire",
            "langue": "fr",
        },
    )
    rep = AgentResponse.model_validate(r.json())
    assert r.status_code == 200 and "[Slide 2]" in rep.reponse and rep.sources[0].numero == 2


def test_quiz(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_BACKEND", "fake")
    monkeypatch.setenv("LLM_FAKE_REPONSE", json.dumps({"qcm": [{
        "question": "Que minimise-t-on ?", "choix": ["MSE", "MAE", "R2", "AUC"], "bonne_reponse": 0,
        "explication": "MSE.", "niveau_bloom": "memoriser", "slide": 2}]}))
    r = client.get("/quiz", params={"course_id": COURSE_ID, "slide": 2})
    assert r.status_code == 200 and len([QCM.model_validate(q) for q in r.json()]) > 0


def test_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_BACKEND", "fake")
    monkeypatch.delenv("LLM_FAKE_REPONSE", raising=False)
    r = client.get("/resources", params={"slide_id": SLIDE_ID})
    assert r.status_code == 200 and len([Ressource.model_validate(x) for x in r.json()]) > 0


def test_cors_frontend_vite() -> None:
    """Le frontend Vite (A5, port 5173) peut appeler l'API et lire X-Quiz-Message."""
    origine = "http://localhost:5173"
    pre = client.options(
        "/ask",
        headers={"Origin": origine, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"},
    )
    r = client.get("/health", headers={"Origin": origine})
    assert pre.status_code == 200 and pre.headers["access-control-allow-origin"] == origine
    assert "x-quiz-message" in r.headers["access-control-expose-headers"].lower()
