"""A3 — Graphe réel du tuteur pour l'API : agents O2 / O3 / A2 / A4 (+ B3 quand il sera mergé).

Le graphe LangGraph (O1) est construit **une seule fois** (``graphe()``), au premier appel :

    construire_graphe({"expliquer": explainer_agent, "quiz": quiz_verifie_agent,
                       "ressources": resources_agent, "question": <qa>}, critic=critic_agent)

``executer_avec_progression`` exécute un tour dans un thread (le LLM local est bloquant) et
produit des ``Evenement`` : progression (début, génération, vérification Critic, correction),
puis la réponse finale. ``/slide/{id}/explain`` et ``/ask`` s'en servent pour le JSON comme
pour le streaming SSE. Au-delà de ``API_TIMEOUT_LLM`` secondes (400 par défaut), ``DelaiDepasse``
est levée (504 côté API).

``API_CRITIC`` (``.env``) : ``on`` (défaut) insère la boucle Critic (O3) ; ``off`` construit le
graphe sans Critic, pour une démo sur CPU lent (une explication = un seul appel au LLM).

``API_QA`` (``.env``) : ``auto`` (défaut) branche le vrai Q&A (B3) si ``agents/qa.py`` existe,
protégé par ``AgentQAProtege`` (toute erreur pendant l'appel — modèles RAG absents, index Qdrant
vide… — donne une réponse de repli au lieu de faire échouer ``/ask``) ; ``bouchon`` force le
bouchon d'O1 (tests, démo sans modèles RAG).
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import logging
import os
import re
import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from agents import llm
from agents import quiz as qz
from agents.critic import critic_agent, quiz_verifie_agent, texte_sources, verifier_qcm
from agents.explainer import explainer_agent
from agents.graph import AGENTS_BOUCHONS, INTENTIONS_CRITIQUEES, NOEUD_PAR_INTENTION, Agent, construire_graphe
from agents.resources import resources_agent
from api.models import NiveauBloom, ReponseTuteur
from schemas.models import AgentResponse, Intention, Langue, Message, TutorState

log = logging.getLogger(__name__)

TIMEOUT_LLM_PAR_DEFAUT = 400.0  # Explainer + Critic sur CPU : ~290 s
INTERVALLE_PING = 15.0  # commentaire SSE ``: ping`` pendant les longues générations

# Valeur du champ ``agent`` d'``AgentResponse`` pour chaque intention (noms des nœuds O1).
AGENT_PAR_INTENTION: dict[Intention, str] = dict(NOEUD_PAR_INTENTION)

MESSAGES_ETAPES: dict[str, str] = {
    "debut": "Demande reçue, préparation du contexte…",
    "generation": "Le modèle local rédige la réponse…",
    "verification": "Le Critic vérifie la réponse sur les slides…",
    "correction": "Réponse corrigée selon le Critic…",
}


# Travaux qui occupent le LLM local (tours du graphe, quiz) : GET /resources ne lance pas de
# justification par LLM pendant ce temps (T1 #27), même entre deux appels d'un même tour.
_occupations = 0
_verrou_occupations = threading.Lock()


@contextmanager
def occupation_llm() -> Iterator[None]:
    global _occupations
    with _verrou_occupations:
        _occupations += 1
    try:
        yield
    finally:
        with _verrou_occupations:
            _occupations -= 1


def llm_occupe() -> bool:
    """Le LLM local est-il pris (tour du graphe, quiz, ou génération en cours) ?"""
    return _occupations > 0 or llm._verrou.locked()  # noqa: SLF001 — lecture seule du verrou d'agents/llm.py


@contextmanager
def exclusivite_llm(intervalle: float = 1.0) -> Iterator[None]:
    """Réserver le CPU pour un autre modèle local (VLM du dépôt, ``api/depot.py``), pas en même temps que le LLM.

    Attend la fin des travaux du LLM en cours (tours du graphe, quiz), puis prend le verrou de
    génération d'``agents/llm.py`` : un tour lancé pendant ce temps attend la fin du bloc (une page
    de VLM, ~2 min sur CPU), et ``llm_occupe()`` est vrai (pas de justification de ressources).
    """
    while _occupations > 0:
        time.sleep(intervalle)
    with llm._verrou:  # noqa: SLF001 — même verrou que les générations d'agents/llm.py
        yield


class DelaiDepasse(TimeoutError):
    """Le LLM local n'a pas répondu dans ``API_TIMEOUT_LLM`` secondes.

    ``brouillon`` : réponse de l'agent déjà produite mais pas encore validée par le Critic
    (le délai est tombé pendant la vérification), sinon ``None``.
    """

    def __init__(self, message: str, brouillon: AgentResponse | None = None) -> None:
        super().__init__(message)
        self.brouillon = brouillon


def critic_actif() -> bool:
    """Boucle Critic activée ? (``.env`` : ``API_CRITIC=on|off``, défaut ``on``)."""
    valeur = os.getenv("API_CRITIC", "on").strip().lower()
    if valeur in ("off", "0", "false", "non", "no"):
        return False
    if valeur not in ("on", "1", "true", "oui", "yes", ""):
        log.warning("API_CRITIC=%r inconnu, Critic activé (valeurs : on | off)", valeur)
    return True


def timeout_llm() -> float:
    """Délai maximal d'un tour (``.env`` : ``API_TIMEOUT_LLM``, défaut 400 s)."""
    try:
        valeur = float(os.getenv("API_TIMEOUT_LLM", TIMEOUT_LLM_PAR_DEFAUT))
    except ValueError:
        return TIMEOUT_LLM_PAR_DEFAUT
    return valeur if valeur > 0 else TIMEOUT_LLM_PAR_DEFAUT


def mode_qa() -> str:
    """Agent Q&A voulu (``.env`` : ``API_QA=auto|bouchon``, défaut ``auto``)."""
    valeur = os.getenv("API_QA", "auto").strip().lower()
    if valeur in ("bouchon", "stub", "off"):
        return "bouchon"
    if valeur not in ("auto", ""):
        log.warning("API_QA=%r inconnu, mode auto (valeurs : auto | bouchon)", valeur)
    return "auto"


def mode_rag() -> str:
    """Modèles du RAG (``.env`` : ``API_RAG=complet|leger``, défaut ``complet``).

    ``complet`` : bge-m3 + bge-reranker-v2-m3 et base Qdrant sur disque (B1-B2), environ 4,4 Go.
    ``leger`` : embeddings par hachage + reranker par mots-clés du tuteur O5, index en mémoire
    reconstruit au démarrage depuis ``data/processed`` ; pour un PC de 6 Go où le LLM doit tenir.
    """
    valeur = os.getenv("API_RAG", "complet").strip().lower()
    if valeur not in ("complet", "leger"):
        log.warning("API_RAG=%r inconnu, mode complet (valeurs : complet | leger)", valeur)
        return "complet"
    return valeur


def _recherche_legere(store_mod: Any, rerank: Any, search: Any) -> tuple[Any, Any]:
    """Base en mémoire, indexée avec les cours déjà ingérés, et sa recherche (mode ``leger``).

    Le cours d'exemple (``qz.EXEMPLE_COURS``) est aussi indexé s'il n'est pas dans
    ``data/processed`` : ``/ask`` doit pouvoir répondre sur lui comme sur un cours ingéré.
    """
    from agents.tuteur import K_CANDIDATS_LEGER, MotsClesReranker

    index = importlib.import_module("rag.index")
    store = store_mod.VectorStore(store_mod.HashEmbedder(), collection="slides_hash")
    dossier = qz.DOSSIER_PROCESSED
    indexes: set[str] = set()
    for fichier in sorted(Path(dossier).glob("*/course.json")):
        try:
            cours = index.charger_cours(fichier)
            index.indexer_cours(store, cours)
            indexes.add(cours.id)
        except Exception as e:  # noqa: BLE001 — un course.json illisible ne bloque pas l'API
            log.warning("cours %s non indexé : %r", fichier.parent.name, e)
    exemple = Path(qz.EXEMPLE_COURS)
    if exemple.is_file():
        try:
            cours = index.charger_cours(exemple)
            if cours.id not in indexes:
                index.indexer_cours(store, cours)
        except Exception as e:  # noqa: BLE001 — même tolérance que pour data/processed
            log.warning("cours d'exemple non indexé : %r", e)
    recherche = rerank.RechercheReranked(search.RechercheHybride(store), MotsClesReranker(),
                                         k_candidats=K_CANDIDATS_LEGER)
    return store, recherche


# --------------------------------------------------------------------------- construction

MESSAGE_QA_INDISPONIBLE = "Le Q&A n'est pas disponible : modèles RAG non installés ou cours non indexé."


def repli_qa(state: TutorState) -> dict[str, Any]:
    """Réponse du bouchon d'O1, avec un message clair à la place du texte provisoire.

    Sans source : ce message ne vient pas du cours (T1 #28) ; ``vers_reponse`` le marque
    ``indisponible``.
    """
    sortie = AGENTS_BOUCHONS["question"](state)
    historique = list(sortie.get("historique", []))
    if historique and historique[-1].role == "tuteur":
        historique[-1] = Message(role="tuteur", contenu=MESSAGE_QA_INDISPONIBLE)
    return {**sortie, "reponse": MESSAGE_QA_INDISPONIBLE, "sources": [], "historique": historique}


class AgentQAProtege:
    """Vrai agent Q&A (B3) qui ne fait jamais échouer ``/ask``.

    Le Q&A charge bge-m3, le reranker et l'index Qdrant au premier appel : si l'appel lève
    (``OSError`` modèle non téléchargé, ``ImportError``, index absent…), l'erreur est journalisée
    et ``repli_qa`` répond. L'indisponibilité est mémorisée : les requêtes suivantes vont
    directement au repli (redémarrer l'API après avoir installé les modèles / indexé le cours).
    """

    def __init__(self, agent: Agent | None, *, raison: str | None = None) -> None:
        self.agent = agent
        self.indisponible: str | None = raison or (None if agent is not None else "agent absent")
        self._verrou = threading.Lock()

    def __getattr__(self, nom: str) -> Any:  # attributs de l'agent réel (ex. ``recherche``)
        agent = self.__dict__.get("agent")
        if agent is None:
            raise AttributeError(nom)
        return getattr(agent, nom)

    def __call__(self, state: TutorState) -> dict[str, Any]:
        if self.indisponible is None and self.agent is not None:
            try:
                return self.agent(state)
            except Exception as e:  # noqa: BLE001 — /ask doit toujours répondre
                with self._verrou:
                    if self.indisponible is None:
                        log.error("agent Q&A indisponible, repli sur le bouchon jusqu'au redémarrage : %r",
                                  e, exc_info=True)
                    self.indisponible = repr(e)
        return repli_qa(state)

    def reactiver(self) -> None:
        """Réessayer le vrai Q&A (après l'indexation d'un cours déposé : l'index n'est plus vide)."""
        with self._verrou:
            if self.agent is not None and self.indisponible is not None:
                log.info("agent Q&A réactivé après indexation (était : %s)", self.indisponible)
                self.indisponible = None



def agent_qa_disponible() -> bool:
    """``agents/qa.py`` (B3, Both) est-il présent ?"""
    return importlib.util.find_spec("agents.qa") is not None


@dataclass
class _Rag:
    """Base Qdrant et agent Q&A du graphe courant : ``/upload`` indexe dans **cette** base
    (Qdrant local ne s'ouvre que dans un seul processus, cf. Both)."""

    store: Any = None
    qa: AgentQAProtege | None = None
    raison: str | None = None


_RAG = _Rag()
_VERROU_INDEX = threading.Lock()


# --------------------------------------------------------------------------- Q&A léger multilingue

_MOTS_FR = {"le", "la", "les", "des", "du", "de", "un", "une", "est", "sont", "quoi", "que", "qu", "quel", "quelle",
            "quels", "quelles", "pourquoi", "comment", "sert", "servent", "dans", "avec", "pour", "sur", "ce", "cette",
            "ça", "c'est", "qu'est", "à", "au", "aux", "et", "ou", "il", "elle", "on", "fait", "faire", "veut", "dire"}
_MOTS_EN = {"the", "a", "an", "what", "why", "how", "which", "who", "does", "do", "is", "are", "of", "in", "to", "for",
            "on", "with", "and", "or", "it", "this", "that", "mean", "means", "used", "use", "can", "between"}
NOMS_LANGUES = {"fr": "French", "en": "English", "ar": "Arabic"}


def langue_question(question: str) -> str | None:
    """Langue probable d'une question courte (``fr`` / ``en``), ``None`` si indécis.

    ``ingestion.parse.detecter_langue`` vise des slides entières et ne conclut pas sur une phrase.
    """
    texte = question.lower().replace("’", "'")
    mots = re.findall(r"[a-zà-öø-ÿ']+", texte)
    fr = sum(m in _MOTS_FR or m.split("'")[0] in ("qu", "c", "l", "d", "s") for m in mots)
    fr += sum(c in "éèêàùçôîâ" for c in texte) and 1
    en = sum(m in _MOTS_EN for m in mots)
    if fr == en:
        return None
    return "fr" if fr > en else "en"


class RechercheMultilingue:
    """Recherche du Q&A léger pour une question posée dans une autre langue que le cours.

    Le reranker léger (``agents.tuteur.MotsClesReranker``) compare des mots-clés : « température »
    ne trouve pas « temperature », et une question en français sur un cours en anglais était
    refusée (« pas dans le cours »). La question est donc traduite par le LLM local dans la langue
    du cours **pour la recherche seulement** ; l'agent Q&A répond toujours à la question d'origine.
    Sans LLM, ou si la langue est la même ou indécise, la recherche reçoit la question telle quelle.
    """

    def __init__(self, recherche: Any, traduire: Any = None) -> None:
        self.recherche = recherche
        self.traduire = traduire or traduire_question
        self._cache: dict[tuple[str, str], str] = {}

    def __getattr__(self, nom: str) -> Any:
        return getattr(self.__dict__["recherche"], nom)

    def requete(self, question: str, course_id: str | None) -> str:
        cours = qz.charger_cours(course_id) if course_id else None
        cible = cours.langue if cours is not None else None
        source = langue_question(question)
        if cible not in NOMS_LANGUES or source is None or source == cible:
            return question
        cle = (question, cible)
        if cle not in self._cache:
            try:
                traduite = self.traduire(question, cible).strip().strip('"«» ')
            except Exception as e:  # noqa: BLE001 — LLM indisponible : recherche sur la question d'origine
                log.info("traduction de la question impossible (%r) : recherche sans traduction", e)
                return question
            self._cache[cle] = traduite or question
            log.info("Q&A : question %s traduite en %s pour la recherche : %r", source, cible, self._cache[cle])
        return self._cache[cle]

    def rechercher(self, requete: str, course_id: str | None = None, k: int | None = None) -> list:
        traduite = self.requete(requete, course_id)
        hits = self.recherche.rechercher(traduite, course_id=course_id, k=k)
        if traduite != requete:  # meilleur score des deux requêtes : une traduction ratée ne coûte rien
            meilleurs = {h.chunk.id: h for h in hits}
            for h in self.recherche.rechercher(requete, course_id=course_id, k=k):
                if h.chunk.id not in meilleurs or h.score > meilleurs[h.chunk.id].score:
                    meilleurs[h.chunk.id] = h
            hits = sorted(meilleurs.values(), key=lambda h: -h.score)[: k or len(meilleurs)]
        return hits


def traduire_question(question: str, langue: str) -> str:
    """Requête de recherche dans la langue du cours, par le LLM local (quelques secondes sur CPU).

    Des mots-clés techniques plutôt qu'une phrase : le reranker léger note la part des mots de la
    requête présents dans une slide, et une traduction mot à mot (« What is the purpose of… »)
    ajoute des mots génériques absents des slides, ce qui fait baisser le score de la bonne slide.
    """
    from agents import llm

    systeme = (f"You turn a student's question into a short {NOMS_LANGUES[langue]} search query for course slides.\n"
               "Rules: translate every technical term of the question and keep acronyms as they are (LLM, CNN, "
               "top-p). Add nothing that is not in the question. No question words, no generic words (purpose, "
               "role, use, metric, meaning, definition). Answer with the query only.\n"
               "Examples:\n"
               "À quoi sert la température dans un LLM ? -> temperature LLM\n"
               "Qu'est-ce que le top-p dans la génération de texte ? -> top-p text generation\n"
               "Pourquoi utiliser le fine-tuning sur un modèle pré-entraîné ? -> fine-tuning pre-trained model")
    sortie = llm.generer_texte(systeme, f"{question} ->", max_tokens=40).strip().splitlines()[0]
    return sortie.split("->")[-1].strip()


def construire_agent_qa() -> tuple[Agent, str]:
    """Agent Q&A (B3) protégé s'il existe et se construit, sinon un bouchon ; renvoie ``(agent, origine)``.

    ``API_QA=bouchon`` ou ``agents/qa.py`` absent : bouchon d'O1. Construction en échec : repli
    avec ``MESSAGE_QA_INDISPONIBLE`` (origine ``bouchon``).
    """
    _RAG.store, _RAG.qa, _RAG.raison = None, None, None
    if mode_qa() == "bouchon" or not agent_qa_disponible():
        _RAG.raison = "Q&A désactivé (API_QA=bouchon)" if mode_qa() == "bouchon" else "agents/qa.py absent"
        return AGENTS_BOUCHONS["question"], "bouchon"
    try:
        qa = importlib.import_module("agents.qa")
        rerank = importlib.import_module("rag.rerank")
        search = importlib.import_module("rag.search")
        store_mod = importlib.import_module("rag.store")
        if mode_rag() == "leger":
            from agents.tuteur import SEUIL_QA_LEGER, SEUIL_SANS_REFUS_LEGER

            store, recherche = _recherche_legere(store_mod, rerank, search)
            recherche = RechercheMultilingue(recherche)
            agent = qa.AgentQA(recherche, seuil=SEUIL_QA_LEGER, seuil_sans_refus=SEUIL_SANS_REFUS_LEGER)
        else:
            store = store_mod.VectorStore(store_mod.BgeM3Embedder(), chemin=os.getenv("QDRANT_PATH", "qdrant_storage"))
            recherche = rerank.RechercheReranked(search.RechercheHybride(store), rerank.BgeReranker())
            agent = qa.AgentQA(recherche)
        _RAG.store = store
        _RAG.qa = AgentQAProtege(agent)
        return _RAG.qa, "qa"
    except Exception as e:  # modèles d'embedding ou index absents : on garde l'API utilisable
        log.warning("agents.qa présent mais non construit (%r) : repli Q&A", e)
        _RAG.raison = repr(e)
        _RAG.qa = AgentQAProtege(None, raison=repr(e))
        return _RAG.qa, "bouchon"


AVERTISSEMENT_NON_INDEXE = ("Cours non indexé ({raison}) : explication, quiz et ressources fonctionnent, "
                            "mais pas le Q&A sourcé.")


def indexer_cours_depose(course: Any) -> tuple[bool, str | None]:
    """Indexer un cours déposé (``/upload``) dans la base Qdrant du graphe ; ``(indexe, avertissement)``.

    Ne lève jamais : sans Q&A, sans base ou sans bge-m3, le cours reste utilisable. Après une
    indexation réussie, un Q&A marqué indisponible (index vide au premier appel) est réactivé.
    """
    graphe()  # construit le Q&A et sa base au besoin
    if _RAG.store is None:
        return False, AVERTISSEMENT_NON_INDEXE.format(raison=_RAG.raison or "base RAG absente")
    try:
        index = importlib.import_module("rag.index")
        with _VERROU_INDEX:
            n = index.indexer_cours(_RAG.store, course)
    except Exception as e:  # noqa: BLE001 — modèle bge-m3 non téléchargé, Qdrant…
        log.warning("indexation de %s impossible : %r", getattr(course, "id", "?"), e)
        return False, AVERTISSEMENT_NON_INDEXE.format(raison="modèle bge-m3 non installé ou base Qdrant indisponible")
    log.info("cours %s indexé : %d chunks", getattr(course, "id", "?"), n)
    if _RAG.qa is not None:
        _RAG.qa.reactiver()
    return True, None


@lru_cache(maxsize=1)
def graphe() -> Any:
    """Graphe compilé, construit au premier appel puis réutilisé (``API_CRITIC`` lu à ce moment)."""
    qa, origine = construire_agent_qa()
    critic = critic_agent if critic_actif() else None
    log.info("graphe du tuteur construit (Q&A : %s, Critic : %s)", origine, "on" if critic else "off")
    return construire_graphe(
        {"expliquer": explainer_agent, "quiz": quiz_verifie_agent,
         "ressources": resources_agent, "question": qa},
        critic=critic,
    )


# --------------------------------------------------------------------------- exécution


@dataclass
class Evenement:
    """Progression (``etape`` ≠ ``"fin"``) ou réponse finale (``etape == "fin"``, ``reponse``).

    ``brouillon`` (étape ``verification``) : réponse de l'agent avant le jugement du Critic.
    """

    etape: str
    donnees: dict[str, Any] = field(default_factory=dict)
    reponse: AgentResponse | None = None
    brouillon: AgentResponse | None = None


# Citations [Slide N] (mêmes formes que frontend/src/components/TexteRiche.tsx), fins de ligne et
# marques de gras : jamais avalées dans une formule par ``delimiter_latex``.
_HORS_FORMULE = re.compile(r"(\[(?:Slides?|Diapo(?:sitive)?s?|شريحة)\s*[\d\s,–-]+\]|\n|\*\*)", re.IGNORECASE)


def delimiter_formules(texte: str) -> str:
    r"""Entourer de ``$…$`` le LaTeX nu d'une réponse (``J(\theta) = \frac{1}{2m}…``) pour KaTeX (T1 #34).

    Réutilise ``agents.quiz.delimiter_latex`` morceau par morceau, entre les citations, les fins de
    ligne et les ``**`` : sinon « … y^{(i)})^2 [Slide 1] » donnerait une formule qui contient la citation.
    """
    morceaux = _HORS_FORMULE.split(texte)
    return "".join(m if i % 2 else qz.delimiter_latex(m) for i, m in enumerate(morceaux))


def vers_reponse(etat: TutorState) -> ReponseTuteur:
    indisponible = etat.reponse.strip() == MESSAGE_QA_INDISPONIBLE
    return ReponseTuteur(
        agent=AGENT_PAR_INTENTION.get(etat.intention or "question", "qa"),  # type: ignore[arg-type]
        reponse=etat.reponse if indisponible else delimiter_formules(etat.reponse),
        sources=[] if indisponible else etat.sources,
        score_fidelite=etat.score_fidelite,
        indisponible=indisponible,
    )


def _progression(noeud: str, mise_a_jour: dict[str, Any], etat: dict[str, Any],
                 avec_critic: bool = True) -> Evenement | None:
    """Événement de progression émis après chaque nœud du graphe."""
    if noeud == "router":
        intention = etat.get("intention") or "question"
        return Evenement("generation", {"agent": AGENT_PAR_INTENTION.get(intention, "qa")})
    if noeud == "critic":
        if mise_a_jour.get("corrections"):
            return Evenement("correction", {"iteration": mise_a_jour.get("iterations_critic", 0),
                                            "score_fidelite": mise_a_jour.get("score_fidelite")})
        return None
    if (avec_critic and noeud in NOEUD_PAR_INTENTION.values()
            and etat.get("intention") in INTENTIONS_CRITIQUEES):
        return Evenement("verification", {}, brouillon=vers_reponse(TutorState.model_validate(etat)))
    return None


def _derouler(state: TutorState, g: Any, emettre: Any) -> None:
    """Exécuter le graphe (thread de travail) en émettant la progression puis la réponse."""
    etat = state.model_dump()
    avec_critic = "critic" in getattr(g, "nodes", {"critic": None})
    emettre(Evenement("debut", {}))
    for morceau in g.stream(state, stream_mode="updates"):
        for noeud, mise_a_jour in morceau.items():
            etat.update(mise_a_jour or {})
            evenement = _progression(noeud, mise_a_jour or {}, etat, avec_critic)
            if evenement is not None:
                emettre(evenement)
    emettre(Evenement("fin", {}, vers_reponse(TutorState.model_validate(etat))))


async def executer_avec_progression(
    state: TutorState, *, timeout: float | None = None, g: Any | None = None
) -> AsyncIterator[Evenement | None]:
    """Événements d'un tour ; ``None`` = rien de neuf depuis ``INTERVALLE_PING`` s (pour le ping SSE).

    Lève ``DelaiDepasse`` au-delà du timeout, ``agents.llm.LLMIndisponible`` (ou toute autre erreur)
    si le graphe échoue. Le thread de travail ne peut pas être interrompu : une génération
    abandonnée se termine en arrière-plan (``agents.llm`` sérialise les appels).
    """
    boucle = asyncio.get_running_loop()
    file: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    g = g if g is not None else graphe()
    limite = time.monotonic() + (timeout if timeout is not None else timeout_llm())

    def poster(genre: str, valeur: Any) -> None:
        try:
            boucle.call_soon_threadsafe(file.put_nowait, (genre, valeur))
        except RuntimeError:  # requête abandonnée (timeout, client parti) : boucle déjà fermée
            pass

    def travail() -> None:
        try:
            with occupation_llm():
                _derouler(state, g, lambda e: poster("ev", e))
        except BaseException as e:  # transmis au client asynchrone
            poster("erreur", e)
        finally:
            poster("fin", None)

    threading.Thread(target=travail, name="tuteur-graphe", daemon=True).start()
    brouillon: AgentResponse | None = None
    while True:
        reste = limite - time.monotonic()
        if reste <= 0:
            delai = timeout_llm() if timeout is None else timeout
            raise DelaiDepasse(f"le modèle local n'a pas répondu en {delai:.0f} s", brouillon)
        try:
            genre, valeur = await asyncio.wait_for(file.get(), min(reste, INTERVALLE_PING))
        except asyncio.TimeoutError:
            yield None
            continue
        if genre == "erreur":
            raise valeur
        if genre == "fin":
            return
        if valeur.brouillon is not None:
            brouillon = valeur.brouillon
        yield valeur


async def executer_tour(state: TutorState, *, timeout: float | None = None, g: Any | None = None) -> AgentResponse:
    """Réponse finale d'un tour (sans streaming)."""
    async for evenement in executer_avec_progression(state, timeout=timeout, g=g):
        if evenement is not None and evenement.reponse is not None:
            return evenement.reponse
    raise RuntimeError("le graphe s'est terminé sans réponse")


# --------------------------------------------------------------------------- quiz vérifié


def quiz_verifie(
    course_id: str,
    slide: int | None,
    n: int,
    niveau_bloom: NiveauBloom | None = None,
    langue: Langue | None = None,
) -> qz.ResultatQuiz:
    """QCM de l'agent Quiz (A2) filtrés par le Critic (O3), comme ``quiz_verifie_agent``.

    ``quiz_verifie_agent`` renvoie un texte formaté et ignore ``n`` / ``niveau_bloom`` / le
    quiz sur tout le cours ; ``GET /quiz`` a besoin de la liste de ``QCM`` : on applique donc
    les mêmes contrôles (``verifier_qcm``) à la sortie de ``generer_quiz_detaille``.
    """
    with occupation_llm():
        resultat = qz.generer_quiz_detaille(course_id, slide, n, niveau_bloom, langue=langue)
    textes = texte_sources([q.source for q in resultat.qcm], qz.charger_cours)
    retenus = []
    for q in resultat.qcm:
        problemes = verifier_qcm(q, textes.get(q.source.numero, ""))
        if problemes:
            log.info("QCM écarté par le Critic (%s) : %s", "; ".join(problemes), q.question[:80])
        else:
            retenus.append(q)
    if retenus:
        return qz.ResultatQuiz(retenus)
    return qz.ResultatQuiz([], resultat.message or "Quiz indisponible : aucun QCM n'a passé la vérification du Critic.")


__all__ = [
    "AgentQAProtege",
    "DelaiDepasse",
    "MESSAGE_QA_INDISPONIBLE",
    "Evenement",
    "MESSAGES_ETAPES",
    "agent_qa_disponible",
    "construire_agent_qa",
    "critic_actif",
    "delimiter_formules",
    "executer_avec_progression",
    "exclusivite_llm",
    "executer_tour",
    "graphe",
    "indexer_cours_depose",
    "llm_occupe",
    "occupation_llm",
    "mode_qa",
    "repli_qa",
    "quiz_verifie",
    "timeout_llm",
    "vers_reponse",
]
