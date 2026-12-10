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

Enrichissement VLM (cours scannés) — si ``ingestion.vlm.est_scanne(course)`` et ``API_VLM`` ≠ ``off``,
le cours est ``pret`` tout de suite, puis en tâche de fond (consigne de Ghayth et Both) :

    course = enrich_with_vlm(course)                       # H2 : figures + formules
    course = build_course_map(course, utiliser_llm=False)  # H3 : concepts mis à jour
    graphe.indexer_cours_depose(course)                    # B2 : réindexation sans doublon

puis ``course.json`` est réécrit et les caches d'explications / de justifications du cours vidés.
Jamais de nouveau ``VectorStore`` : Qdrant local ne s'ouvre que dans un seul processus.
Un seul enrichissement à la fois (file d'attente), et chaque page attend que le LLM local soit libre
(``api.graphe.exclusivite_llm``) : jamais deux modèles sur le CPU. Suivi : champ ``enrichissement``
de ``/upload/{tache}/statut`` et ``GET /course/{id}/enrichissement`` (``attente`` → ``en_cours``,
page n / total → ``enrichi``, ou ``erreur`` : le cours reste ``pret``, non enrichi).

``API_VLM`` (``.env``) : ``auto`` (défaut : seulement pour les cours scannés) ou ``off``.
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
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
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
EtatEnrichissement = Literal["attente", "en_cours", "enrichi", "erreur"]
MODES_INGESTION = ("rapide", "texte", "complet")
MODES_VLM = ("auto", "off")
SECONDES_PAR_PAGE_VLM = 120.0  # estimation sur CPU avant la première page mesurée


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
class Enrichissement:
    """Enrichissement VLM d'un cours scanné (H2 → H3 → B2), après qu'il est ``pret``."""

    course_id: str
    etat: EtatEnrichissement = "attente"
    page: int = 0  # page en cours d'analyse par le VLM (1..total)
    total: int = 0  # pages à analyser (slides visuelles rendues), estimé au lancement
    message: str = ""
    reussies: int = 0
    echecs: int = 0
    derniere_erreur: str = ""
    durees_pages: list[float] = field(default_factory=list)

    def minutes_restantes(self) -> int | None:
        if self.etat not in ("attente", "en_cours"):
            return None
        moyenne = (sum(self.durees_pages) / len(self.durees_pages)) if self.durees_pages else SECONDES_PAR_PAGE_VLM
        reste = max(0, self.total - self.reussies - self.echecs)
        return max(1, round(reste * moyenne / 60)) if reste else 0

    def statut(self) -> dict:
        return {
            "etat": self.etat,
            "page": min(self.page, self.total) if self.total else self.page,
            "total": self.total,
            "minutes_restantes": self.minutes_restantes(),
            "message": self.message,
        }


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
    enrichissement: Enrichissement | None = None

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
            "enrichissement": self.enrichissement.statut() if self.enrichissement else None,
        }


_TACHES: OrderedDict[str, Tache] = OrderedDict()
_VERROU_TACHES = threading.Lock()
_VERROU_INGESTION = threading.Lock()  # une ingestion à la fois (CPU, OCR, Qdrant)
_ENRICHISSEMENTS: OrderedDict[str, Enrichissement] = OrderedDict()  # dernier par course_id
_VERROU_VLM = threading.Lock()  # un enrichissement VLM à la fois
_FILE_VLM = ThreadPoolExecutor(max_workers=1, thread_name_prefix="depot-vlm")  # file d'attente


def tache(tache_id: str) -> Tache | None:
    with _VERROU_TACHES:
        return _TACHES.get(tache_id)


def enrichissement(course_id: str) -> Enrichissement | None:
    """Dernier enrichissement VLM lancé pour ce cours (``None`` : aucun depuis le démarrage de l'API)."""
    with _VERROU_TACHES:
        return _ENRICHISSEMENTS.get(course_id)


def _enregistrer(t: Tache) -> None:
    with _VERROU_TACHES:
        _TACHES[t.id] = t
        while len(_TACHES) > MAX_TACHES:
            _TACHES.popitem(last=False)


def mode_vlm() -> str:
    """``API_VLM`` (``.env``) : ``auto`` (défaut, cours scannés seulement) ou ``off``."""
    valeur = os.getenv("API_VLM", "auto").strip().lower()
    if valeur in ("off", "0", "false", "non", "no"):
        return "off"
    if valeur not in ("auto", ""):
        log.warning("API_VLM=%r inconnu, mode auto (valeurs : auto | off)", valeur)
    return "auto"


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
        enrichir_ensuite = doit_enrichir(course)
        if enrichir_ensuite:
            e = Enrichissement(course_id=course.id, total=pages_vlm(course),
                               message="en attente du VLM local")
            t.enrichissement = e
            with _VERROU_TACHES:
                _ENRICHISSEMENTS[course.id] = e
                _ENRICHISSEMENTS.move_to_end(course.id)
                while len(_ENRICHISSEMENTS) > MAX_TACHES:
                    _ENRICHISSEMENTS.popitem(last=False)
        t.cours, t.indexe, t.avertissement = course, bool(indexe), avertissement
        t.message = f"{course.nombre_slides} slides prêtes"
        if enrichir_ensuite:
            t.message += " ; enrichissement des figures en cours"
        t.etat = "pret"
        log.info("dépôt %s : %s prêt en %.1f s (indexé : %s, VLM : %s)", t.id, course.id,
                 sum(t.durees.values()), "oui" if indexe else "non", "à suivre" if enrichir_ensuite else "non")
    if t.enrichissement is not None:  # hors du verrou d'ingestion : le dépôt suivant n'attend pas le VLM
        demarrer_enrichissement(t)


# --------------------------------------------------------------------------- enrichissement VLM (cours scannés)


def doit_enrichir(course: Course) -> bool:
    """Lancer H2 après l'ingestion rapide ? Cours scanné, ``API_VLM`` ≠ ``off``, VLM pas déjà passé (``complet``)."""
    if mode_vlm() == "off" or mode_ingestion() == "complet":
        return False
    from ingestion import vlm

    try:
        return bool(vlm.est_scanne(course))
    except Exception as e:  # noqa: BLE001 - jamais bloquant pour le dépôt
        log.warning("est_scanne(%s) en échec, pas d'enrichissement VLM : %r", course.id, e)
        return False


def pages_vlm(course: Course) -> int:
    """Pages que ``enrich_with_vlm`` enverra au VLM (slides visuelles avec un rendu PNG), pour la progression."""
    from ingestion import vlm

    try:
        dossier = vlm.DOSSIER_PROCESSED / course.id
        dessins = vlm._dessins_source(course)  # noqa: SLF001 - même sélection que enrich_with_vlm
        return sum(1 for s in course.slides
                   if s.image_rendu and (dossier / s.image_rendu).is_file()
                   and vlm.slide_visuelle(s, dessins.get(s.numero, 0)))
    except Exception as e:  # noqa: BLE001 - estimation seulement
        log.debug("pages VLM de %s non estimées : %r", course.id, e)
        return course.nombre_slides


@contextmanager
def _suivi_pages(e: Enrichissement) -> Iterator[None]:
    """Compter les pages analysées par ``enrich_with_vlm`` et réserver le CPU page par page.

    ``ingestion/`` n'a pas de rappel de progression : ``ingestion.vlm.analyser_image`` est enveloppée
    le temps de l'enrichissement (un seul à la fois, ``_VERROU_VLM``). Chaque page attend que le LLM
    local soit libre (``exclusivite_llm``) ; une explication demandée entre-temps attend une page au plus.
    """
    from api import graphe
    from ingestion import vlm

    originale = vlm.analyser_image

    def analyser(*args: object, **kwargs: object) -> object:
        e.message = "en attente du modèle local (LLM occupé)" if graphe.llm_occupe() else ""
        with graphe.exclusivite_llm():
            e.page = e.reussies + e.echecs + 1
            e.total = max(e.total, e.page)
            e.message = ""
            debut = time.perf_counter()
            try:
                resultat = originale(*args, **kwargs)
            except Exception as erreur:
                e.echecs += 1
                e.derniere_erreur = str(erreur).strip() or erreur.__class__.__name__
                raise
            e.durees_pages.append(time.perf_counter() - debut)
            e.reussies += 1
            return resultat

    vlm.analyser_image = analyser
    try:
        yield
    finally:
        vlm.analyser_image = originale


class EnrichissementImpossible(RuntimeError):
    """Le VLM n'a analysé aucune page (modèle absent…) : ``enrich_with_vlm`` a rendu le cours inchangé."""


def invalider_caches(course_id: str) -> None:
    """Le contenu du cours a changé : explications et justifications de ressources à refaire."""
    from api import explications, ressources

    n = explications.invalider_cours(course_id)
    ressources.invalider_cours(course_id)
    log.info("caches du cours %s invalidés (%d explications sur disque)", course_id, n)


def enrichir(t: Tache) -> None:
    """H2 → H3 → B2 sur un cours déjà ``pret`` (thread de la file VLM). Ne lève jamais.

    En cas d'erreur, le cours reste ``pret`` tel qu'ingéré (non enrichi) et ``enrichissement.message``
    dit pourquoi.
    """
    e, course = t.enrichissement, t.cours
    if e is None or course is None:
        return
    from api import graphe
    from ingestion import build_course_map, sauvegarder_course, vlm

    with _VERROU_VLM:
        e.etat, e.message = "en_cours", ""
        debut = time.perf_counter()
        try:
            with _suivi_pages(e):
                course = vlm.enrich_with_vlm(course)  # H2 : figures + formules
            if e.echecs and not e.reussies:
                raise EnrichissementImpossible(e.derniere_erreur)
            course = build_course_map(course, utiliser_llm=False)  # H3 : concepts mis à jour
            indexe, avertissement = graphe.indexer_cours_depose(course)  # B2 : réindexation sans doublon
            sauvegarder_course(course)
            invalider_caches(course.id)
        except Exception as erreur:  # noqa: BLE001 - le cours reste utilisable, non enrichi
            detail = str(erreur).strip() or erreur.__class__.__name__
            log.warning("enrichissement VLM de %s en échec : %r", t.course_id, erreur)
            e.etat, e.message = "erreur", f"Enrichissement des figures impossible : {detail}"
            t.message = f"{t.cours.nombre_slides} slides prêtes (figures non enrichies)"
            return
        finally:
            t.durees["vlm"] = round(time.perf_counter() - debut, 2)
        t.cours, t.indexe, t.avertissement = course, bool(indexe), avertissement
        e.page = e.total = max(e.total, e.reussies + e.echecs)
        e.etat = "enrichi"
        e.message = f"{e.echecs} page(s) non analysée(s) : {e.derniere_erreur}" if e.echecs else ""
        t.message = f"{course.nombre_slides} slides prêtes, figures enrichies"
        log.info("cours %s enrichi par le VLM en %.0f s (%d pages, %d échecs)",
                 course.id, t.durees["vlm"], e.reussies, e.echecs)


def demarrer_enrichissement(t: Tache) -> None:
    """Mettre l'enrichissement dans la file VLM (un seul à la fois ; appel direct dans les tests)."""
    _FILE_VLM.submit(enrichir, t)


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
    "Enrichissement",
    "FichierInvalide",
    "MODES_INGESTION",
    "TAILLE_MAX",
    "Tache",
    "course_id_pour",
    "doit_enrichir",
    "enrichir",
    "enrichissement",
    "lancer",
    "mode_ingestion",
    "mode_vlm",
    "tache",
    "verifier_fichier",
]
