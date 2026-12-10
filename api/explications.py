"""A7 — Cache serveur des explications de l'Explainer, par (slide, niveau, langue).

``GET /slide/{id}/explain`` y range chaque explication obtenue (pas les messages de repli
``indisponible``) ; ``GET /slide/{id}/audio`` y relit le texte affiché à l'étudiant au lieu de
relancer le LLM (plusieurs minutes sur CPU). En mémoire et sur disque (``data/cache/explications/``,
ignoré par Git) : le cache survit au redémarrage de l'API, comme celui du frontend (sessionStorage).
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

from api.models import ReponseTuteur
from schemas.models import AgentResponse

log = logging.getLogger(__name__)

DOSSIER = Path(__file__).resolve().parent.parent / "data" / "cache" / "explications"

_memoire: dict[tuple[str, str, str], ReponseTuteur] = {}
_verrou = threading.Lock()


def _fichier(slide_id: str, niveau: str, langue: str, dossier: Path | None) -> Path:
    return (dossier or DOSSIER) / f"{slide_id}__{niveau}__{langue}.json"


def lire(slide_id: str, niveau: str, langue: str, dossier: Path | None = None) -> ReponseTuteur | None:
    cle = (slide_id, niveau, langue)
    with _verrou:
        if cle in _memoire:
            return _memoire[cle]
    fichier = _fichier(slide_id, niveau, langue, dossier)
    if not fichier.is_file():
        return None
    try:
        reponse = ReponseTuteur.model_validate_json(fichier.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning("explication en cache illisible (%s) : %s", fichier.name, e)
        return None
    with _verrou:
        _memoire[cle] = reponse
    return reponse


def ecrire(slide_id: str, niveau: str, langue: str, reponse: AgentResponse, dossier: Path | None = None) -> None:
    """Mémoriser une explication ; un message de repli (``indisponible``) n'est jamais gardé."""
    if getattr(reponse, "indisponible", False) or not reponse.reponse.strip():
        return
    reponse = ReponseTuteur.model_validate(reponse.model_dump())
    with _verrou:
        _memoire[(slide_id, niveau, langue)] = reponse
    fichier = _fichier(slide_id, niveau, langue, dossier)
    try:
        fichier.parent.mkdir(parents=True, exist_ok=True)
        temporaire = fichier.with_suffix(f".{threading.get_ident()}.tmp")
        temporaire.write_text(json.dumps(reponse.model_dump(mode="json"), ensure_ascii=False), encoding="utf-8")
        os.replace(temporaire, fichier)
    except OSError as e:  # disque plein, droits : le cache en mémoire suffit
        log.warning("explication non écrite sur disque (%s) : %s", fichier.name, e)


def vider() -> None:
    """Vider le cache en mémoire (tests)."""
    with _verrou:
        _memoire.clear()
