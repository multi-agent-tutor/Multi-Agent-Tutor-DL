"""T1 #27 — ``GET /resources`` rapide, autour des fonctions de l'agent Resources (A4).

Mesure (CPU, Qwen2.5-3B Q4) : cours + catalogue + sélection ≈ 10 ms ; justification par le LLM
≈ 6 s de chargement du modèle puis 25-30 s de génération, et bien plus quand le LLM est déjà pris
par une explication (``agents.llm`` sérialise les appels). D'où :

- catalogue lu une seule fois (``catalogue()``) ;
- justifications du LLM mises en cache par (slide, niveau, langue, ressources choisies) ;
- LLM occupé (tour du graphe, quiz) ou non configuré : réponse immédiate avec les justifications
  simples (« Couvre : … »), sans file d'attente sur le LLM ;
- LLM libre : justification lancée en tâche de fond, attendue (par l'appel qui la lance) au plus ``API_RESSOURCES_ATTENTE``
  secondes (2 par défaut) ; au-delà, justifications simples tout de suite, et celles du LLM
  remplissent le cache pour l'appel suivant. Une seule justification par LLM à la fois.
"""

from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as AttenteDepassee
from typing import Literal

from agents import llm
from agents.resources import (
    MIN_RESSOURCES,
    ChargerSlide,
    EntreeCatalogue,
    charger_catalogue,
    construire_requete,
    justification_modele,
    justifier,
    liens_recherche,
    selectionner,
)
from api import graphe as tuteur
from api.models import Ressource
from schemas.models import TutorState

log = logging.getLogger(__name__)

ATTENTE_PAR_DEFAUT = 2.0
Origine = Literal["llm", "cache", "simples", "recherche"]
Cle = tuple[str, int, str, str, tuple[str, ...]]

_catalogue: list[EntreeCatalogue] | None = None
_justifications: dict[Cle, list[str]] = {}
_en_cours: dict[Cle, Future[list[str]]] = {}
_verrou = threading.Lock()
_executeur = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ressources-llm")


def attente_llm() -> float:
    valeur = os.getenv("API_RESSOURCES_ATTENTE", "").strip()
    return float(valeur) if valeur else ATTENTE_PAR_DEFAUT


def catalogue() -> list[EntreeCatalogue]:
    """Catalogue local lu au premier appel puis gardé en mémoire (redémarrer l'API après l'avoir modifié)."""
    global _catalogue
    with _verrou:
        if _catalogue is None:
            _catalogue = charger_catalogue()
        return _catalogue


def reinitialiser() -> None:
    """Oublier catalogue et justifications (tests)."""
    global _catalogue
    with _verrou:
        _catalogue = None
        _justifications.clear()
        _en_cours.clear()


def invalider_cours(course_id: str) -> None:
    """Oublier les justifications d'un cours (son contenu a changé, p. ex. après l'enrichissement VLM)."""
    with _verrou:
        for cle in [c for c in _justifications if c[0] == course_id]:
            del _justifications[cle]


def _lancer(cle: Cle, choix: list, slide, requete: str, niveau: str, langue: str) -> Future[list[str]] | None:
    """Justification par le LLM en tâche de fond ; ``None`` si une autre slide occupe déjà le LLM."""
    with _verrou:
        if cle in _en_cours:
            return _en_cours[cle]
        if _en_cours:  # une autre slide occupe déjà le LLM : pas de file d'attente
            return None

        def travail() -> list[str]:
            try:
                justifs = justifier(choix, slide, requete, niveau, langue)  # repli par modèle intégré
                with _verrou:
                    _justifications[cle] = justifs
                return justifs
            finally:
                with _verrou:
                    _en_cours.pop(cle, None)

        futur = _executeur.submit(travail)
        _en_cours[cle] = futur
        return futur


def chercher(state: TutorState, charger: ChargerSlide) -> tuple[list[Ressource], Origine]:
    """Ressources de la slide et origine des justifications (en-tête ``X-Justifications``)."""
    slide = charger(state.course_id, state.slide_courante)
    requete = construire_requete(slide, state.question)
    if not requete:
        return [], "recherche"
    choix = selectionner(slide, state.question, state.course_id, state.langue_reponse, catalogue())
    if not choix:
        return liens_recherche(requete, state.langue_reponse), "recherche"

    cle: Cle = (state.course_id, state.slide_courante, state.niveau, state.langue_reponse,
                tuple(e.url for e, _ in choix))
    with _verrou:
        justifs = _justifications.get(cle)
    origine: Origine = "cache"
    if justifs is None:
        justifs, origine = [justification_modele(communs) for _, communs in choix], "simples"
        with _verrou:
            deja_lancee = cle in _en_cours
        if not llm.est_configure() or deja_lancee:  # en cours : on n'attend qu'une fois
            pass
        elif tuteur.llm_occupe():
            log.info("resources : LLM occupé, justifications simples pour %s__s%03d",
                     state.course_id, state.slide_courante)
        else:
            futur = _lancer(cle, choix, slide, requete, state.niveau, state.langue_reponse)
            if futur is not None:
                try:
                    justifs, origine = futur.result(timeout=attente_llm()), "llm"
                except AttenteDepassee:
                    log.info("resources : justifications du LLM en cours, réponse avec les simples")
                except Exception as e:  # noqa: BLE001 — jamais de 500 pour une justification
                    log.warning("resources : justification par LLM en échec : %r", e)

    ressources = [
        Ressource(titre=e.titre, url=e.url, type=e.type, langue=e.langue,
                  description=", ".join(e.concepts), justification=j)
        for (e, _), j in zip(choix, justifs, strict=True)
    ]
    if len(ressources) < MIN_RESSOURCES:  # compléter avec des liens de recherche (comme l'agent A4)
        ressources += liens_recherche(requete, state.langue_reponse)[: MIN_RESSOURCES - len(ressources)]
    return ressources, origine
