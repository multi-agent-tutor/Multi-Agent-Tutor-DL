"""B3 — Agent Q&A : répond à une question uniquement à partir des slides, avec citations.

Étapes :
1. Recherche des passages via B2 (hybride + reranker) dans le cours courant.
2. Si aucun passage n'atteint le seuil (minimal) du reranker : refus
   (« L'information n'est pas dans le cours. »), sans appeler le LLM.
3. Sinon, le LLM local (A0, ``agents/llm.py``) rédige la réponse à partir des seuls
   passages, en citant [Slide N] après chaque affirmation.
4. Les citations sont vérifiées : une phrase qui cite plusieurs slides (« (Slide 2) [Slide 1] »)
   n'en garde qu'une, celle dont le passage contient le plus de mots de la phrase ; les numéros
   écrits hors format (« (Slide 2) ») sont retirés, un numéro de slide qui n'était pas dans les passages est retiré ; une réponse
   sans citation reçoit celle du meilleur passage.
5. Si le LLM est indisponible : repli extractif (le passage le plus pertinent, cité).

Brancher l'agent dans le graphe d'Ons (O1) :

    from agents.graph import construire_graphe
    from agents.qa import AgentQA
    agent = AgentQA(recherche)            # recherche = rag.rerank.RechercheReranked(...)
    graphe = construire_graphe({"question": agent})
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from agents import llm
from eval.schema import REPONSE_HORS_COURS
from schemas.models import AgentResponse, Message, SearchHit, Source, TutorState

log = logging.getLogger(__name__)

# Score minimal du reranker (0..1) pour qu'un passage soit envoyé au LLM. bge-reranker note
# surtout « ce passage répond-il à la question ? » : une slide du bon sujet mais sans définition
# peut avoir un score bas (0,03), alors qu'une question hors sujet est à 0,000. Le seuil ne sert
# donc qu'à écarter le hors-sujet évident ; le LLM refuse ensuite si les passages ne suffisent pas.
# Réglable par .env (QA_SEUIL) ; B4 l'ajustera sur le jeu d'évaluation.
SEUIL_PERTINENCE = float(os.getenv("QA_SEUIL", "0.01"))
K_PASSAGES = 5
LONGUEUR_PASSAGE = 1200  # caractères gardés par passage dans le prompt (contexte du LLM limité)
LONGUEUR_EXTRAIT = 200  # caractères gardés dans Source.extrait
# O4 : 4 phrases au plus suffisent ; 512 laissait le modèle s'étendre (latence).
MAX_TOKENS = 384

CITATION = re.compile(r"\[\s*Slides?\s*(\d+(?:\s*[,;]\s*\d+)*)\s*\]", re.IGNORECASE)
# Numéro de slide écrit dans le texte hors du format officiel : « (Slide 2) », « (voir diapositive 3) »,
# « (page 4) ». Le modèle 3B en ajoute malgré le prompt, parfois en contradiction avec [Slide N].
MENTION_HORS_FORMAT = re.compile(
    r"\(\s*(?:cf\.?\s*|voir\s+)?(?:slides?|diapositives?|diapos?|pages?)\s*\d+"
    r"(?:\s*(?:[,;]|et|-)\s*\d+)*\s*\)",
    re.IGNORECASE,
)
MARQUEUR = re.compile(f"{CITATION.pattern}|{MENTION_HORS_FORMAT.pattern}", re.IGNORECASE)
# Fin de phrase : ponctuation suivie d'un blanc (ou de la fin), avec les citations qui la suivent
# (« Phrase. [Slide 2] ») ; ou un saut de ligne. Calculée sur le texte où les marqueurs sont masqués.
FIN_PHRASE = re.compile(r"[.!?]+(?=[\s\x00]|$)(?:[ \t]*\x00+)*|\n")
MOTS_VIDES = frozenset(
    "les des une est sont dans par pour avec sur aux qui que quoi dont ces cet cette ses son sa leur "
    "leurs nous vous ils elles elle mais donc car pas plus tres tout tous toute toutes etre avoir "
    "fait peut entre comme ainsi aussi meme the and for are with from that this which "
    "of to in is on by an be as it or at".split()
)

LANGUES = {"fr": "français", "en": "anglais", "ar": "arabe", "mixte": "la langue de la question"}
# Repli sans LLM : l'introduction suit la langue de réponse (O5 : un cours anglais recevait du français).
INTRO_REPLI = {
    "fr": "Voici le passage du cours le plus pertinent :",
    "en": "Here is the most relevant passage of the course:",
    "ar": "إليك المقطع الأكثر صلة من الدرس:",
}

# O4 : la version B4 (« Si les passages ne permettent pas de répondre… ») faisait refuser le
# modèle dès qu'il manquait un détail : 4 faux refus sur 18 alors que la bonne slide était
# retrouvée. Le refus est maintenant réservé aux questions dont le sujet n'est dans aucun passage.
SYSTEME = """Tu es le tuteur d'un cours. Tu réponds à la question de l'étudiant UNIQUEMENT à partir des passages du cours fournis.
Règles :
- N'utilise aucune connaissance extérieure aux passages.
- Les lignes « Figure : » et « Formule : » décrivent les schémas, tableaux et formules de la slide : sers-t'en comme du texte.
- Si un passage répond à la question, même en partie, réponds avec ce qu'il dit, sans rien ajouter.
- Réponds exactement « {refus} » seulement si aucun passage ne parle du sujet de la question.
- Après chaque phrase, cite la slide d'où elle vient, au format [Slide N], placé à la fin de la phrase.
- N est le numéro d'un des passages ci-dessus : n'invente aucun numéro.
- N'écris jamais de numéro de slide dans le texte de la réponse (pas de « (Slide N) », « slide N », « diapositive N », « page N ») : la seule citation autorisée est [Slide N].
- Réponds en {langue}, de façon claire et concise (4 phrases au maximum)."""


# O5 : un petit modèle (Qwen2.5-1.5B) recopie la phrase de refus qu'on lui propose, même quand le
# passage répond (« Pourquoi un pas qui décroît ? » avec la slide « Choix du pas » sous les yeux).
# Quand la recherche est sûre d'elle (``seuil_sans_refus``), le refus n'est donc plus proposé.
SYSTEME_SANS_REFUS = """Tu es le tuteur d'un cours. Tu réponds à la question de l'étudiant UNIQUEMENT à partir des passages du cours fournis.
Règles :
- N'utilise aucune connaissance extérieure aux passages.
- Les lignes « Figure : » et « Formule : » décrivent les schémas, tableaux et formules de la slide : sers-t'en comme du texte.
- Réponds avec ce que disent les passages, sans rien ajouter.
- Après chaque phrase, cite la slide d'où elle vient, au format [Slide N], placé à la fin de la phrase.
- N est le numéro d'un des passages ci-dessus : n'invente aucun numéro.
- N'écris jamais de numéro de slide dans le texte de la réponse (pas de « (Slide N) », « slide N », « diapositive N », « page N ») : la seule citation autorisée est [Slide N].
- Réponds en {langue}, de façon claire et concise (4 phrases au maximum)."""


def sans_question_recopiee(texte: str) -> str:
    """Retire une première ligne qui recopie la question : elle finit par « ? » et ne cite rien
    (Qwen2.5-1.5B commence parfois sa réponse en reformulant la question)."""
    premiere, _, reste = texte.strip().partition("\n")
    if reste.strip() and premiere.rstrip().endswith("?") and not CITATION.search(premiere):
        return reste.strip()
    return texte.strip()


class Recherche(Protocol):
    """Ce dont l'agent a besoin : la recherche finale de B2 (``RechercheReranked``)."""

    def rechercher(self, requete: str, course_id: str | None = None, k: int | None = None) -> list[SearchHit]:
        ...


def construire_prompt(
    question: str, passages: Sequence[SearchHit], corrections: Sequence[str] = ()
) -> str:
    """Passages numérotés par slide, la question, puis les corrections du Critic (O3) s'il y en a."""
    blocs = []
    for hit in passages:
        c = hit.chunk
        titre = f" — {c.titre}" if c.titre else ""
        blocs.append(f"[Slide {c.numero}]{titre}\n{c.contenu[:LONGUEUR_PASSAGE]}")
    texte = "Passages du cours :\n\n" + "\n\n".join(blocs) + f"\n\nQuestion : {question}\n"
    if corrections:
        texte += (
            "\nTa réponse précédente contenait des affirmations non appuyées par les passages :\n"
            + "\n".join(f"- {c}" for c in corrections)
            + "\nRéécris la réponse en retirant ou en corrigeant ces affirmations.\n"
        )
    return texte + "Réponse :"


def slides_citees(texte: str) -> list[int]:
    """Numéros cités dans un texte (« [Slide 3] », « [Slides 3, 4] »), dans l'ordre, sans doublon."""
    vus: list[int] = []
    for groupe in CITATION.findall(texte):
        for n in re.split(r"[,;]", groupe):
            numero = int(n)
            if numero not in vus:
                vus.append(numero)
    return vus


def _mots_significatifs(texte: str) -> set[str]:
    """Mots sans accents ni mots vides, réduits à 5 lettres (« interconnecté » ≈ « interconnectés »)."""
    sans_accents = "".join(
        c for c in unicodedata.normalize("NFKD", texte.lower()) if not unicodedata.combining(c)
    )
    return {m[:5] for m in re.findall(r"[a-z0-9]+", sans_accents) if len(m) >= 3 and m not in MOTS_VIDES}


def _numeros(marqueur: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", marqueur)]


def _choisir_slide(phrase: str, candidats: list[int], contenus: Mapping[int, str]) -> int:
    """La slide dont le passage partage le plus de mots avec la phrase ; à égalité, la mieux classée
    (``contenus`` est dans l'ordre du reranker)."""
    rang = {n: i for i, n in enumerate(contenus)}
    mots = _mots_significatifs(phrase)
    return max(candidats, key=lambda n: (len(mots & _mots_significatifs(contenus[n])), -rang[n]))


def _verifier_par_le_contenu(texte: str, autorisees: set[int], contenus: Mapping[int, str]) -> str:
    """Une phrase avec 2 citations candidates ou plus ([Slide N] officiels et « (Slide N) » des sources)
    n'en garde qu'une, choisie par le contenu, placée à la fin de la phrase."""
    marqueurs = list(MARQUEUR.finditer(texte))
    if len(marqueurs) < 2:
        return texte
    masque = list(texte)
    for m in marqueurs:
        masque[m.start():m.end()] = "\x00" * (m.end() - m.start())
    bornes, debut = [], 0
    for f in FIN_PHRASE.finditer("".join(masque)):
        bornes.append((debut, f.end()))
        debut = f.end()
    if debut < len(texte):
        bornes.append((debut, len(texte)))

    morceaux = []
    for debut, fin in bornes:
        phrase = texte[debut:fin]
        candidats: list[int] = []
        for m in marqueurs:
            if debut <= m.start() < fin:
                candidats += [n for n in _numeros(m.group()) if n in autorisees and n not in candidats]
        if len(candidats) < 2:  # 0 ou 1 citation valide : phrase inchangée
            morceaux.append(phrase)
            continue
        corps = MARQUEUR.sub("", phrase)
        blanc_final = corps[len(corps.rstrip()):]
        corps = corps.rstrip()
        ponctuation = re.search(r"[.!?]*$", corps).group()
        corps = corps[: len(corps) - len(ponctuation)].rstrip()
        n = _choisir_slide(corps, candidats, contenus)
        morceaux.append(f"{corps} [Slide {n}]{ponctuation}{blanc_final}")
    return "".join(morceaux)


def nettoyer_citations(
    texte: str, autorisees: set[int], contenus: Mapping[int, str] | None = None
) -> str:
    """Retirer les numéros de slide écrits hors format (« (Slide 2) ») et les citations [Slide N]
    de slides absentes des passages (citations inventées).

    ``contenus`` (numéro → texte du passage, dans l'ordre du reranker) : si fourni, une phrase qui
    cite plusieurs slides n'en garde qu'une, celle dont le passage contient le plus de ses mots.
    """
    if contenus:
        texte = _verifier_par_le_contenu(texte, autorisees, contenus)

    def remplacer(m: re.Match[str]) -> str:
        gardes = [n.strip() for n in re.split(r"[,;]", m.group(1)) if int(n) in autorisees]
        if not gardes:
            return ""
        return f"[Slide {gardes[0]}]" if len(gardes) == 1 else f"[Slides {', '.join(gardes)}]"

    texte = MENTION_HORS_FORMAT.sub("", texte)
    texte = CITATION.sub(remplacer, texte)
    texte = re.sub(r"\s+([.,;:!?])", r"\1", texte)  # espace laissé avant la ponctuation
    return re.sub(r"\s{2,}", " ", texte).strip()


def est_refus(texte: str) -> bool:
    """La réponse est-elle le refus « hors cours » ?"""
    return REPONSE_HORS_COURS.lower().rstrip(".") in texte.lower()


class AgentQA:
    """Agent Q&A (B3), utilisable seul (``repondre``) ou comme nœud du graphe (appel direct)."""

    def __init__(
        self,
        recherche: Recherche,
        seuil: float = SEUIL_PERTINENCE,
        k: int = K_PASSAGES,
        max_tokens: int = MAX_TOKENS,
        generer: Callable[..., str] | None = None,
        systeme: str = SYSTEME,
        seuil_sans_refus: float | None = None,
    ) -> None:
        self.recherche = recherche
        self.systeme = systeme  # gabarit avec {refus} et {langue} (O4 compare deux versions)
        # Score du meilleur passage à partir duquel le refus n'est plus proposé au LLM (None : jamais).
        self.seuil_sans_refus = seuil_sans_refus
        self.seuil = seuil
        self.k = k
        self.max_tokens = max_tokens
        self._generer = generer or llm.generer_texte

    def passages(self, question: str, course_id: str) -> list[SearchHit]:
        """Passages du cours assez pertinents (score du reranker ≥ seuil)."""
        hits = self.recherche.rechercher(question, course_id=course_id, k=self.k)
        return [h for h in hits if h.score >= self.seuil]

    def repondre(
        self, question: str, course_id: str, langue: str = "fr", corrections: Sequence[str] = ()
    ) -> AgentResponse:
        """Répondre à une question sur un cours, avec les sources citées.

        ``corrections`` : affirmations rejetées par le Critic (O3) au tour précédent.
        """
        passages = self.passages(question, course_id) if question.strip() else []
        if not passages:
            return AgentResponse(agent="qa", reponse=REPONSE_HORS_COURS, sources=[])

        sur = self.seuil_sans_refus is not None and passages[0].score >= self.seuil_sans_refus
        gabarit = SYSTEME_SANS_REFUS if sur else self.systeme
        systeme = gabarit.format(refus=REPONSE_HORS_COURS, langue=LANGUES.get(langue, "français"))
        try:
            prompt = construire_prompt(question, passages, corrections)
            texte = self._generer(systeme, prompt, max_tokens=self.max_tokens)
        except llm.LLMIndisponible as e:
            log.warning("LLM indisponible, repli extractif : %s", e)
            meilleur = passages[0].chunk
            intro = INTRO_REPLI.get(langue, INTRO_REPLI["fr"])
            texte = f"{intro} {meilleur.contenu[:400]} [Slide {meilleur.numero}]"

        if est_refus(texte):
            return AgentResponse(agent="qa", reponse=REPONSE_HORS_COURS, sources=[])
        texte = sans_question_recopiee(texte)

        par_numero = {h.chunk.numero: h.chunk for h in passages}
        contenus = {n: f"{c.titre} {c.contenu}" for n, c in par_numero.items()}  # ordre du reranker
        texte = nettoyer_citations(texte, set(par_numero), contenus)
        citees = slides_citees(texte)
        if not citees:  # le LLM n'a rien cité : on rattache la réponse au meilleur passage
            citees = [passages[0].chunk.numero]
            texte = f"{texte} [Slide {citees[0]}]"
        sources = [
            Source(course_id=course_id, numero=n, extrait=par_numero[n].contenu[:LONGUEUR_EXTRAIT])
            for n in citees
        ]
        return AgentResponse(agent="qa", reponse=texte, sources=sources)

    def __call__(self, state: TutorState) -> dict[str, Any]:
        """Nœud LangGraph : met à jour la réponse, les sources et l'historique."""
        corrections = getattr(state, "corrections", None) or []  # rempli par le Critic (O3)
        resultat = self.repondre(state.question, state.course_id, state.langue_reponse, corrections)
        historique = list(state.historique)
        if state.question:
            historique.append(Message(role="utilisateur", contenu=state.question))
        historique.append(Message(role="tuteur", contenu=resultat.reponse))
        return {"reponse": resultat.reponse, "sources": resultat.sources, "historique": historique}


def _demo() -> None:
    """python -m agents.qa "question" [--cours course.json] : B1 + B2 + A0 + B3 sur un cours."""
    import argparse

    from rag.index import charger_cours, indexer_cours
    from rag.rerank import BgeReranker, RechercheReranked
    from rag.search import RechercheHybride
    from rag.store import BgeM3Embedder, VectorStore

    parser = argparse.ArgumentParser(description="Démo de l'agent Q&A (B3).")
    parser.add_argument("question")
    parser.add_argument("--cours", default="schemas/exemples/exemple_cours.json", help="course.json à interroger")
    args = parser.parse_args()

    cours = charger_cours(args.cours)
    store = VectorStore(BgeM3Embedder())  # en mémoire : rien n'est écrit sur le disque
    indexer_cours(store, cours)
    agent = AgentQA(RechercheReranked(RechercheHybride(store), BgeReranker()))
    print(f"LLM : {llm.backend()} ({llm.modele()}), configuré : {llm.est_configure()}")
    r = agent.repondre(args.question, cours.id, cours.langue)
    print(f"\n{r.reponse}\n")
    for s in r.sources:
        print(f"  [Slide {s.numero}] {s.extrait[:80]}")


if __name__ == "__main__":
    _demo()


__all__ = [
    "AgentQA",
    "K_PASSAGES",
    "SEUIL_PERTINENCE",
    "construire_prompt",
    "est_refus",
    "nettoyer_citations",
    "slides_citees",
]
