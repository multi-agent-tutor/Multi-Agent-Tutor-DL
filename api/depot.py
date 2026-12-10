"""A3 — Dépôt d'un cours (``POST /upload``) : contrôle du fichier, puis ingestion et indexation
en tâche de fond, suivies par ``GET /upload/{tache}/statut``.

Étapes d'une tâche (champ ``etat``) :

- ``attente``    : une autre ingestion est en cours (elles passent une par une) ;
- ``lecture``    : H1 de Ghayth (``ingestion.parse_course``) : texte, notes, rendu PNG, OCR ;
- ``carte``      : H3 (``ingestion.build_course_map``, heuristique) : concepts clés et résumé ;
- ``indexation`` : B2 de Both (``rag.index.indexer_cours``) dans la base Qdrant **de l'API**
  (``api.graphe.indexer_cours_depose``) : Qdrant local ne s'ouvre que dans un seul processus ;
- ``pret``       : le cours est dans ``data/processed/<id>/`` et utilisable par toutes les routes ;
- ``erreur``     : ``message`` dit pourquoi.

Une indexation impossible (bge-m3 non installé…) ne bloque pas : le cours est ``pret`` avec
``indexe=False`` et un ``avertissement`` (explication, quiz et ressources marchent, pas le Q&A).

``API_INGESTION`` (``.env``) : ``rapide`` (défaut : texte, rendu PNG et OCR, sans VLM),
``texte`` (texte seul, le plus rapide) ou ``complet`` (``ingestion.ingest`` : + VLM H2 et H3 par LLM).
"""

from __future__ import annotations

import io
import logging
import os
import threading
import time
import uuid
import zipfile
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from schemas.models import Course, Langue

log = logging.getLogger("api.depot")

RACINE = Path(__file__).resolve().parent.parent
DOSSIER_DEPOTS = RACINE / "data" / "corpus" / "_local"  # ignoré par git, et par la CLI d'ingestion
TAILLE_MAX = 50 * 1024 * 1024  # 50 Mo, comme la page Dépôt
MAX_TACHES = 50  # tâches gardées en mémoire pour /upload/{tache}/statut

EtatTache = Literal["attente", "lecture", "carte", "indexation", "pret", "erreur"]
MODES_INGESTION = ("rapide", "texte", "complet")


class FichierInvalide(ValueError):
    """Fichier vide, corrompu ou sans slide (422 côté API)."""


# --------------------------------------------------------------------------- contrôle du fichier


def verifier_fichier(nom: str, contenu: bytes) -> None:
    """Lever ``FichierInvalide`` si le PDF/PPTX est vide, illisible ou sans slide (issue #30)."""
    extension = Path(nom).suffix.lower()
    if not contenu:
        raise FichierInvalide(f"{nom} est vide (0 octet).")
    if extension == ".pdf":
        import pymupdf

        try:
            with pymupdf.open(stream=contenu, filetype="pdf") as doc:
                if doc.needs_pass:
                    raise FichierInvalide(f"{nom} est protégé par un mot de passe.")
                pages = doc.page_count
        except FichierInvalide:
            raise
        except Exception as e:  # noqa: BLE001 - toute erreur PyMuPDF = PDF illisible
            raise FichierInvalide(f"{nom} n'est pas un PDF lisible (fichier corrompu ?).") from e
        if pages == 0:
            raise FichierInvalide(f"{nom} ne contient aucune page.")
    elif extension == ".pptx":
        if not zipfile.is_zipfile(io.BytesIO(contenu)):
            raise FichierInvalide(f"{nom} n'est pas un PPTX lisible (fichier corrompu ?).")
        from pptx import Presentation

        try:
            slides = len(Presentation(io.BytesIO(contenu)).slides)
        except Exception as e:  # noqa: BLE001
            raise FichierInvalide(f"{nom} n'est pas un PPTX lisible (fichier corrompu ?).") from e
        if slides == 0:
            raise FichierInvalide(f"{nom} ne contient aucune slide.")


def course_id_pour(nom: str) -> str:
    """``course_id`` dérivé du nom du fichier (règle de H1), ou un id généré s'il n'en reste rien."""
    from ingestion.parse import course_id_depuis_fichier

    try:
        return course_id_depuis_fichier(Path(nom))
    except ValueError:
        return f"cours_{uuid.uuid4().hex[:8]}"


# --------------------------------------------------------------------------- tâches


@dataclass
class Tache:
    id: str
    nom_fichier: str
    course_id: str
    chemin: Path
    langue: Langue | None = None
    etat: EtatTache = "attente"
    message: str = ""
    cours: Course | None = None
    indexe: bool = False
    avertissement: str | None = None
    durees: dict[str, float] = field(default_factory=dict)

    def statut(self) -> dict:
        return {
            "tache": self.id,
            "etat": self.etat,
            "message": self.message,
            "nom_fichier": self.nom_fichier,
            "course_id": self.course_id,
            "cours": self.cours,
            "indexe": self.indexe,
            "avertissement": self.avertissement,
            "durees": dict(self.durees),
        }


_TACHES: OrderedDict[str, Tache] = OrderedDict()
_VERROU_TACHES = threading.Lock()
_VERROU_INGESTION = threading.Lock()  # une ingestion à la fois (CPU, OCR, Qdrant)


def tache(tache_id: str) -> Tache | None:
    with _VERROU_TACHES:
        return _TACHES.get(tache_id)


def _enregistrer(t: Tache) -> None:
    with _VERROU_TACHES:
        _TACHES[t.id] = t
        while len(_TACHES) > MAX_TACHES:
            _TACHES.popitem(last=False)


def mode_ingestion() -> str:
    valeur = os.getenv("API_INGESTION", "rapide").strip().lower()
    if valeur not in MODES_INGESTION:
        log.warning("API_INGESTION=%r inconnu, mode rapide (valeurs : rapide | texte | complet)", valeur)
        return "rapide"
    return valeur


# --------------------------------------------------------------------------- étapes (remplaçables en test)


def lire(chemin: Path, course_id: str) -> Course:
    """H1 (Ghayth) dans le processus de l'API ; en mode ``complet``, H1 → H2 → H3."""
    mode = mode_ingestion()
    if mode == "complet":
        from ingestion import ingest

        return ingest(chemin, course_id)
    from ingestion import parse_course

    rapide = mode == "rapide"
    return parse_course(chemin, course_id, rendu=rapide, ocr=rapide, extraire_images=False)


def carte(course: Course) -> Course:
    """H3 heuristique (concepts, résumé, carte du cours) : rapide, sans LLM. Déjà fait en mode complet."""
    if mode_ingestion() == "complet":
        return course
    from ingestion import build_course_map

    return build_course_map(course, utiliser_llm=False)


def appliquer_langue(course: Course, langue: Langue | None) -> Course:
    """Langue choisie sur la page Dépôt (sinon celle détectée par H1), réécrite dans ``course.json``."""
    if langue is None or langue == course.langue:
        return course
    from ingestion import sauvegarder_course

    course = course.model_copy(update={"langue": langue})
    sauvegarder_course(course)
    return course


def indexer(course: Course) -> tuple[bool, str | None]:
    """B2 (Both) dans la base Qdrant de l'API ; ``(indexe, avertissement)``."""
    from api import graphe

    return graphe.indexer_cours_depose(course)


Etape = Callable[..., object]


def executer(t: Tache) -> None:
    """Dérouler les étapes d'une tâche (thread de travail). Ne lève jamais : l'erreur va dans ``t``."""
    with _VERROU_INGESTION:
        def chrono(nom: EtatTache, fonction: Etape, *args: object) -> object:
            t.etat = nom
            debut = time.perf_counter()
            resultat = fonction(*args)
            t.durees[nom] = round(time.perf_counter() - debut, 2)
            return resultat

        try:
            course = chrono("lecture", lire, t.chemin, t.course_id)
            assert isinstance(course, Course)
            course = appliquer_langue(course, t.langue)
            course = chrono("carte", carte, course)
            assert isinstance(course, Course)
            indexe, avertissement = chrono("indexation", indexer, course)  # type: ignore[misc]
        except Exception as e:  # noqa: BLE001 - affiché sur la page Dépôt
            log.warning("dépôt %s (%s) en échec à l'étape %s : %r", t.id, t.nom_fichier, t.etat, e)
            t.message = _message_erreur(t.etat, e)
            t.etat = "erreur"
            return
        t.cours, t.indexe, t.avertissement = course, bool(indexe), avertissement
        t.etat = "pret"
        t.message = f"{course.nombre_slides} slides prêtes"
        log.info("dépôt %s : %s prêt en %.1f s (indexé : %s)", t.id, course.id,
                 sum(t.durees.values()), "oui" if indexe else "non")


ETAPES_LISIBLES = {"lecture": "la lecture du fichier", "carte": "la carte du cours",
                   "indexation": "l'indexation", "attente": "la préparation"}


def _message_erreur(etape: str, e: Exception) -> str:
    detail = str(e).strip() or e.__class__.__name__
    return f"Échec pendant {ETAPES_LISIBLES.get(etape, etape)} : {detail}"


def demarrer(t: Tache) -> None:
    """Lancer la tâche dans un thread (remplacé par un appel direct dans les tests)."""
    threading.Thread(target=executer, args=(t,), name=f"depot-{t.id}", daemon=True).start()


def lancer(nom: str, contenu: bytes, langue: Langue | None = None) -> Tache:
    """Enregistrer le fichier (déjà contrôlé) dans ``data/corpus/_local/`` et lancer la tâche."""
    course_id = course_id_pour(nom)
    DOSSIER_DEPOTS.mkdir(parents=True, exist_ok=True)
    chemin = DOSSIER_DEPOTS / f"{course_id}{Path(nom).suffix.lower()}"
    chemin.write_bytes(contenu)
    t = Tache(id=uuid.uuid4().hex[:12], nom_fichier=nom, course_id=course_id, chemin=chemin, langue=langue)
    _enregistrer(t)
    demarrer(t)
    return t


__all__ = [
    "DOSSIER_DEPOTS",
    "FichierInvalide",
    "MODES_INGESTION",
    "TAILLE_MAX",
    "Tache",
    "course_id_pour",
    "lancer",
    "mode_ingestion",
    "tache",
    "verifier_fichier",
]
