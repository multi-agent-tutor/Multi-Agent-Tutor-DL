"""Corrections T1 côté API (A3) : dépôt réel (#37, #30), cours ingérés (#36, #31), images, #32.

Aucun vrai modèle : la lecture (H1), la carte (H3) et l'indexation (B2) sont remplacées par des
fonctions factices, le dépôt s'exécute sans thread, et ``data/processed`` pointe vers ``tmp_path``.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

import agents.explainer as ex
from agents import quiz as qz
from api import depot
from api import graphe as tuteur
from api.main import app
from schemas.models import Course, Slide

client = TestClient(app)
ORIGINE = "http://localhost:5173"


def _pdf(pages: int = 2) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"Slide {i + 1} : la descente de gradient")
    contenu = doc.tobytes()
    doc.close()
    return contenu


def _pptx(slides: int = 1) -> bytes:
    from pptx import Presentation

    prs = Presentation()
    for i in range(slides):
        prs.slides.add_slide(prs.slide_layouts[1]).shapes.title.text = f"Slide {i + 1}"
    tampon = io.BytesIO()
    prs.save(tampon)
    return tampon.getvalue()


def _cours(course_id: str, n: int = 2, *, image: bool = False) -> Course:
    slides = [
        Slide(id=f"{course_id}__s{i:03d}", course_id=course_id, numero=i, titre=f"Gradient {i}",
              texte="La descente de gradient minimise la fonction de coût.", concepts=["descente de gradient"],
              image_rendu=f"slides/s{i:03d}.png" if image else None)
        for i in range(1, n + 1)
    ]
    return Course(id=course_id, titre=f"Cours {course_id}", fichier_source=f"data/corpus/_local/{course_id}.pdf",
                  format="pdf", langue="fr", nombre_slides=n, slides=slides)


def _ecrire(dossier: Path, cours: Course) -> None:
    (dossier / cours.id).mkdir(parents=True, exist_ok=True)
    (dossier / cours.id / "course.json").write_text(cours.model_dump_json(), encoding="utf-8")


@pytest.fixture(autouse=True)
def _isoler(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """data/processed et data/corpus/_local temporaires, LLM fake, Q&A bouchon, dépôt synchrone."""
    monkeypatch.setenv("LLM_BACKEND", "fake")
    monkeypatch.delenv("LLM_FAKE_REPONSE", raising=False)
    monkeypatch.setenv("API_QA", "bouchon")
    monkeypatch.setattr(ex, "_prerequis_h3", lambda: None)
    processed = tmp_path / "processed"
    processed.mkdir()
    monkeypatch.setattr(qz, "DOSSIER_PROCESSED", processed)
    monkeypatch.setattr(depot, "DOSSIER_DEPOTS", tmp_path / "_local")
    monkeypatch.setattr(depot, "demarrer", depot.executer)  # sans thread : le statut est final au retour

    def lire(chemin: Path, course_id: str) -> Course:
        cours = _cours(course_id, n=3)
        _ecrire(processed, cours)
        return cours

    monkeypatch.setattr(depot, "lire", lire)
    monkeypatch.setattr(depot, "carte", lambda c: c)
    monkeypatch.setattr(depot, "indexer", lambda c: (True, None))
    monkeypatch.setattr(depot, "appliquer_langue",
                        lambda c, langue: c if langue is None else c.model_copy(update={"langue": langue}))
    tuteur.graphe.cache_clear()
    return processed


def _deposer(nom: str, contenu: bytes, **donnees: str):
    return client.post("/upload", files={"fichier": (nom, contenu, "application/octet-stream")}, data=donnees)


# --------------------------------------------------------------------------- #37 dépôt réel


def test_upload_lance_l_ingestion_et_le_statut_suit() -> None:
    r = _deposer("Cours Gradient (v2).pdf", _pdf())
    assert r.status_code == 202, r.text
    corps = r.json()
    assert corps["course_id"] == "cours_gradient_v2" and corps["nom_fichier"] == "Cours Gradient (v2).pdf"

    statut = client.get(f"/upload/{corps['tache']}/statut").json()
    assert statut["etat"] == "pret" and statut["indexe"] is True and statut["avertissement"] is None
    assert Course.model_validate(statut["cours"]).id == "cours_gradient_v2"
    assert set(statut["durees"]) == {"lecture", "carte", "indexation"}
    # Le cours déposé est servi par /course (#36) : plus jamais le cours d'exemple.
    cours = client.get("/course/cours_gradient_v2").json()
    assert cours["id"] == "cours_gradient_v2" and cours["nombre_slides"] == 3


def test_upload_enregistre_le_fichier_dans_local(tmp_path: Path) -> None:
    contenu = _pptx()
    _deposer("intro.pptx", contenu)
    assert (tmp_path / "_local" / "intro.pptx").read_bytes() == contenu


def test_upload_langue_choisie() -> None:
    statut = client.get(f"/upload/{_deposer('cours.pdf', _pdf(), langue='ar').json()['tache']}/statut").json()
    assert statut["cours"]["langue"] == "ar"


def test_upload_langue_auto_ignoree() -> None:
    statut = client.get(f"/upload/{_deposer('cours.pdf', _pdf(), langue='auto').json()['tache']}/statut").json()
    assert statut["cours"]["langue"] == "fr"


def test_upload_sans_indexation_reste_utilisable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(depot, "indexer", lambda c: (False, "Cours non indexé (bge-m3 absent)"))
    statut = client.get(f"/upload/{_deposer('cours.pdf', _pdf()).json()['tache']}/statut").json()
    assert statut["etat"] == "pret" and statut["indexe"] is False and "bge-m3" in statut["avertissement"]


def test_upload_erreur_d_ingestion(monkeypatch: pytest.MonkeyPatch) -> None:
    def echec(chemin: Path, course_id: str) -> Course:
        raise ValueError("cours.pdf ne contient aucune slide")

    monkeypatch.setattr(depot, "lire", echec)
    statut = client.get(f"/upload/{_deposer('cours.pdf', _pdf()).json()['tache']}/statut").json()
    assert statut["etat"] == "erreur" and statut["cours"] is None
    assert "lecture du fichier" in statut["message"] and "aucune slide" in statut["message"]


def test_statut_inconnu() -> None:
    assert client.get("/upload/nexistepas/statut").status_code == 404


def test_upload_vrai_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """Avec le vrai ``demarrer`` (thread), le statut finit par passer à ``pret``."""
    import time

    monkeypatch.setattr(depot, "demarrer", lambda t: __import__("threading").Thread(target=depot.executer,
                                                                                   args=(t,)).start())
    tache = _deposer("cours.pdf", _pdf()).json()["tache"]
    for _ in range(100):
        if client.get(f"/upload/{tache}/statut").json()["etat"] in ("pret", "erreur"):
            break
        time.sleep(0.02)
    assert client.get(f"/upload/{tache}/statut").json()["etat"] == "pret"


# --------------------------------------------------------------------------- #30 fichiers invalides


@pytest.mark.parametrize(
    ("nom", "contenu"),
    [
        ("vide.pdf", b""),
        ("aleatoire.pdf", os.urandom(2048)),
        ("faux.pdf", b"%PDF-1.4 factice"),
        ("vide.pptx", b""),
        ("corrompu.pptx", b"PK\x03\x04 pas vraiment un zip"),
        ("zip.pptx", b"PK\x05\x06" + b"\x00" * 18),
    ],
)
def test_upload_fichier_invalide_422(nom: str, contenu: bytes) -> None:
    r = _deposer(nom, contenu)
    assert r.status_code == 422 and r.json()["detail"]


def test_upload_pptx_sans_slide_422() -> None:
    r = _deposer("vide.pptx", _pptx(slides=0))
    assert r.status_code == 422 and "aucune slide" in r.json()["detail"]


def test_upload_format_refuse_415() -> None:
    assert _deposer("notes.docx", b"PK...").status_code == 415


def test_upload_trop_gros_413(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(depot, "TAILLE_MAX", 10)
    assert _deposer("cours.pdf", _pdf()).status_code == 413


def test_upload_erreur_avec_cors() -> None:
    r = client.post("/upload", files={"fichier": ("vide.pdf", b"", "application/pdf")}, headers={"Origin": ORIGINE})
    assert r.status_code == 422 and r.headers["access-control-allow-origin"] == ORIGINE


def test_verifier_fichier_pdf_et_pptx_valides() -> None:
    depot.verifier_fichier("a.pdf", _pdf())
    depot.verifier_fichier("a.pptx", _pptx())


def test_course_id_pour_nom_sans_lettre() -> None:
    assert depot.course_id_pour("###.pdf").startswith("cours_")


# --------------------------------------------------------------------------- #36 / #31 cours ingérés


def test_course_ingere_trouve(_isoler: Path) -> None:
    _ecrire(_isoler, _cours("dl_self_attention_ntu_en", n=4))
    r = client.get("/course/dl_self_attention_ntu_en")
    assert r.status_code == 200 and r.json()["nombre_slides"] == 4


def test_course_inconnu_404() -> None:
    assert client.get("/course/nexiste_pas").status_code == 404


def test_resources_cours_ingere(_isoler: Path) -> None:
    _ecrire(_isoler, _cours("dl_self_attention_ntu_en", n=4))
    r = client.get("/resources", params={"slide_id": "dl_self_attention_ntu_en__s002"})
    assert r.status_code == 200 and len(r.json()) >= 1


def test_courses_liste_exemple_et_ingeres(_isoler: Path) -> None:
    _ecrire(_isoler, _cours("dl_self_attention_ntu_en", n=4))
    ids = {c["id"] for c in client.get("/courses").json()}
    assert {"ml_regression_lineaire_fr", "dl_self_attention_ntu_en"} <= ids


# --------------------------------------------------------------------------- images des slides


def test_image_de_slide_servie(_isoler: Path) -> None:
    _ecrire(_isoler, _cours("cours_img", image=True))
    (_isoler / "cours_img" / "slides").mkdir()
    (_isoler / "cours_img" / "slides" / "s001.png").write_bytes(b"\x89PNG\r\n\x1a\nfactice")
    r = client.get("/course/cours_img/slides/s001.png")
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG") and r.headers["content-type"] == "image/png"


@pytest.mark.parametrize("chemin", ["slides/s009.png", "..%2F..%2Fsecret.txt", "slides/..%2F..%2F..%2Fsecret.txt",
                                    "course.json", "course_map.json"])
def test_image_absente_ou_hors_du_cours_404(_isoler: Path, chemin: str) -> None:
    _ecrire(_isoler, _cours("cours_img"))
    (_isoler / "secret.txt").write_text("ne pas servir")
    (_isoler / "cours_img" / "course_map.json").write_text(json.dumps({}))
    assert client.get(f"/course/cours_img/{chemin}").status_code == 404


def test_image_course_id_invalide_422() -> None:
    assert client.get("/course/..%2Fprocessed/slides/s001.png").status_code in (404, 422)


# --------------------------------------------------------------------------- #32 quiz / flashcards


def test_quiz_rag_import_impossible_repli_local(monkeypatch: pytest.MonkeyPatch) -> None:
    def import_casse() -> None:
        raise ModuleNotFoundError("No module named 'qdrant_client'")

    monkeypatch.setattr(qz, "_recherche_rag", import_casse)
    hits = qz.recherche("ml_regression_lineaire_fr", "fonction de coût", 2)
    assert hits and all(h.chunk.course_id == "ml_regression_lineaire_fr" for h in hits)
    r = client.get("/quiz", params={"course_id": "ml_regression_lineaire_fr", "slide": 2})
    assert r.status_code == 200
    r = client.get("/flashcards", params={"course_id": "ml_regression_lineaire_fr", "slide": 2})
    assert r.status_code == 200 and r.json()


def test_quiz_erreur_inattendue_liste_vide_avec_message(monkeypatch: pytest.MonkeyPatch) -> None:
    def panne(*args: object, **kwargs: object) -> None:
        raise RuntimeError("panne")

    monkeypatch.setattr(tuteur, "quiz_verifie", panne)
    r = client.get("/quiz", params={"course_id": "ml_regression_lineaire_fr", "slide": 2},
                   headers={"Origin": ORIGINE})
    assert r.status_code == 200 and r.json() == []
    assert "erreur interne" in r.headers["x-quiz-message"].replace("%20", " ")
    assert r.headers["access-control-allow-origin"] == ORIGINE


def test_flashcards_erreur_inattendue_503_avec_cors(monkeypatch: pytest.MonkeyPatch) -> None:
    import api.main as principal

    def panne(*args: object, **kwargs: object) -> None:
        raise RuntimeError("panne")

    monkeypatch.setattr(principal, "generer_flashcards", panne)
    r = client.get("/flashcards", params={"course_id": "ml_regression_lineaire_fr", "slide": 2},
                   headers={"Origin": ORIGINE})
    assert r.status_code == 503 and "Flashcards indisponibles" in r.json()["detail"]
    assert r.headers["access-control-allow-origin"] == ORIGINE


# --------------------------------------------------------------------------- indexation dans la base de l'API


class _StoreFactice:
    def __init__(self) -> None:
        self.cours: list[str] = []

    def supprimer_cours(self, course_id: str) -> None:
        self.cours = [c for c in self.cours if c != course_id]

    def ajouter(self, chunks: list) -> int:
        self.cours.append(chunks[0].course_id)
        return len(chunks)


def test_indexer_sans_qa_avertit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_QA", "bouchon")
    tuteur.graphe.cache_clear()
    indexe, avertissement = tuteur.indexer_cours_depose(_cours("cours_x"))
    assert indexe is False and "API_QA=bouchon" in (avertissement or "")


def test_indexer_dans_la_base_du_graphe_et_reactive_le_qa(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _StoreFactice()

    class AgentQAFactice:
        def __call__(self, state):  # noqa: ANN001, ANN204
            raise OSError("index vide")

    protege = tuteur.AgentQAProtege(AgentQAFactice())
    protege.indisponible = "OSError('index vide')"
    monkeypatch.setattr(tuteur, "graphe", lambda: None)
    monkeypatch.setattr(tuteur, "_RAG", tuteur._Rag(store=store, qa=protege))
    indexe, avertissement = tuteur.indexer_cours_depose(_cours("cours_x", n=3))
    assert indexe is True and avertissement is None and store.cours == ["cours_x"]
    assert protege.indisponible is None  # le vrai Q&A sera réessayé


def test_indexer_bge_m3_absent_avertit(monkeypatch: pytest.MonkeyPatch) -> None:
    class StoreSansModele(_StoreFactice):
        def ajouter(self, chunks: list) -> int:
            raise OSError("We couldn't connect to 'https://huggingface.co' (BAAI/bge-m3)")

    monkeypatch.setattr(tuteur, "graphe", lambda: None)
    monkeypatch.setattr(tuteur, "_RAG", tuteur._Rag(store=StoreSansModele()))
    indexe, avertissement = tuteur.indexer_cours_depose(_cours("cours_x"))
    assert indexe is False and "bge-m3" in (avertissement or "")
