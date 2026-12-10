"""Tests B3 : agent Q&A avec citations, sans modèle (recherche factice ou HashEmbedder, LLM fake)."""

from __future__ import annotations

from typing import Any

import pytest

from agents import llm
from agents.graph import construire_graphe, executer
from agents.qa import AgentQA, construire_prompt, est_refus, nettoyer_citations, slides_citees
from eval.schema import REPONSE_HORS_COURS
from rag.index import indexer_cours
from rag.rerank import MotsCommunsReranker, RechercheReranked
from rag.search import RechercheHybride
from rag.store import HashEmbedder, VectorStore
from schemas.models import Chunk, Course, SearchHit, Slide, TutorState

COURS = "bd_test_fr"


def _hit(numero: int, contenu: str, score: float, titre: str = "") -> SearchHit:
    chunk = Chunk(id=f"{COURS}__s{numero:03d}", course_id=COURS, numero=numero, titre=titre,
                  contenu=contenu, langue="fr")
    return SearchHit(chunk=chunk, score=score)


class RechercheFixe:
    """Recherche factice : renvoie toujours les mêmes hits."""

    def __init__(self, hits: list[SearchHit]) -> None:
        self.hits = hits
        self.appels: list[tuple[str, str | None]] = []

    def rechercher(self, requete: str, course_id: str | None = None, k: int | None = None) -> list[SearchHit]:
        self.appels.append((requete, course_id))
        return self.hits[: k or 5]


HITS = [
    _hit(2, "La clé primaire identifie de façon unique chaque n-uplet.", 0.92, "Clé primaire"),
    _hit(4, "Un SGBD gère une base de données partagée.", 0.55, "SGBD"),
    _hit(7, "La jointure combine deux relations.", 0.001, "Jointure"),  # sous le seuil
]


def _generer_fixe(texte: str):
    appels: list[dict[str, Any]] = []

    def generer(system: str, prompt: str, *, max_tokens: int) -> str:
        appels.append({"system": system, "prompt": prompt, "max_tokens": max_tokens})
        return texte

    generer.appels = appels  # type: ignore[attr-defined]
    return generer


def test_slides_citees_et_nettoyage():
    assert slides_citees("A [Slide 3]. B [slide 5] et [Slides 3, 8].") == [3, 5, 8]
    assert nettoyer_citations("A [Slide 2]. B [Slide 9]. C [Slides 2, 9].", {2}) == "A [Slide 2]. B. C [Slide 2]."
    assert est_refus("L'information n'est pas dans le cours.")
    assert not est_refus("La clé primaire identifie chaque n-uplet [Slide 2].")


def test_prompt_contient_les_passages_numerotes():
    prompt = construire_prompt("Qu'est-ce qu'une clé primaire ?", HITS[:2])
    assert "[Slide 2] — Clé primaire" in prompt and "[Slide 4] — SGBD" in prompt
    assert prompt.rstrip().endswith("Réponse :")


def test_reponse_citee_et_sources():
    generer = _generer_fixe("La clé primaire identifie chaque n-uplet [Slide 2].")
    agent = AgentQA(RechercheFixe(HITS), generer=generer)
    r = agent.repondre("Qu'est-ce qu'une clé primaire ?", COURS)
    assert r.agent == "qa"
    assert r.reponse == "La clé primaire identifie chaque n-uplet [Slide 2]."
    assert [(s.course_id, s.numero) for s in r.sources] == [(COURS, 2)]
    assert r.sources[0].extrait.startswith("La clé primaire")
    # le passage sous le seuil (slide 7) n'est pas envoyé au LLM
    assert "[Slide 7]" not in generer.appels[0]["prompt"]


def test_citation_inventee_retiree():
    agent = AgentQA(RechercheFixe(HITS), generer=_generer_fixe("Réponse [Slide 2]. Autre chose [Slide 42]."))
    r = agent.repondre("question", COURS)
    assert "[Slide 42]" not in r.reponse
    assert [s.numero for s in r.sources] == [2]


def test_sans_citation_on_rattache_au_meilleur_passage():
    agent = AgentQA(RechercheFixe(HITS), generer=_generer_fixe("Une clé primaire identifie chaque n-uplet."))
    r = agent.repondre("question", COURS)
    assert r.reponse.endswith("[Slide 2]")
    assert [s.numero for s in r.sources] == [2]


def test_refus_si_aucun_passage_pertinent_sans_appeler_le_llm():
    generer = _generer_fixe("ne doit pas être appelé")
    agent = AgentQA(RechercheFixe([HITS[2]]), generer=generer)
    r = agent.repondre("Quelle est la syntaxe SQL d'un index ?", COURS)
    assert r.reponse == REPONSE_HORS_COURS and r.sources == []
    assert generer.appels == []


def test_refus_formule_par_le_llm():
    agent = AgentQA(RechercheFixe(HITS), generer=_generer_fixe(f"« {REPONSE_HORS_COURS} »"))
    r = agent.repondre("question", COURS)
    assert r.reponse == REPONSE_HORS_COURS and r.sources == []


def test_repli_extractif_si_llm_indisponible():
    def en_panne(system: str, prompt: str, *, max_tokens: int) -> str:
        raise llm.LLMIndisponible("modèle absent")

    r = AgentQA(RechercheFixe(HITS), generer=en_panne).repondre("question", COURS)
    assert "[Slide 2]" in r.reponse and "clé primaire" in r.reponse
    assert [s.numero for s in r.sources] == [2]


def test_repli_extractif_dans_la_langue_de_reponse():
    def en_panne(system: str, prompt: str, *, max_tokens: int) -> str:
        raise llm.LLMIndisponible("modèle absent")

    r = AgentQA(RechercheFixe(HITS), generer=en_panne).repondre("question", COURS, langue="en")
    assert r.reponse.startswith("Here is the most relevant passage") and "[Slide 2]" in r.reponse


def test_question_vide():
    r = AgentQA(RechercheFixe(HITS), generer=_generer_fixe("x")).repondre("   ", COURS)
    assert r.reponse == REPONSE_HORS_COURS


def test_branchement_dans_le_graphe():
    agent = AgentQA(RechercheFixe(HITS), generer=_generer_fixe("La clé primaire est unique [Slide 2]."))
    graphe = construire_graphe({"question": agent})
    final = executer(TutorState(course_id=COURS, slide_courante=1, question="Pourquoi une clé primaire ?"), graphe)
    assert final.reponse == "La clé primaire est unique [Slide 2]."
    assert [s.numero for s in final.sources] == [2]
    assert [m.role for m in final.historique] == ["utilisateur", "tuteur"]
    # les autres intentions restent des bouchons
    assert executer(TutorState(course_id=COURS, slide_courante=1, question="Un quiz"), graphe).reponse.startswith("[quiz]")


def test_bout_en_bout_rag_et_llm_fake(monkeypatch: pytest.MonkeyPatch):
    """B1 + B2 + A0 (fake) + B3 : indexation, recherche, reranking, réponse citée."""
    monkeypatch.setenv("LLM_BACKEND", "fake")
    monkeypatch.setenv("LLM_FAKE_REPONSE", "Elle identifie chaque n-uplet [Slide 2].")
    llm.reinitialiser()
    slides = [
        Slide(id=f"{COURS}__s001", course_id=COURS, numero=1, titre="Introduction", texte="Plan du cours."),
        Slide(id=f"{COURS}__s002", course_id=COURS, numero=2, titre="Clé primaire",
              texte="La clé primaire identifie chaque n-uplet d'une relation."),
        Slide(id=f"{COURS}__s003", course_id=COURS, numero=3, titre="SGBD", texte="Un SGBD gère une base."),
    ]
    store = VectorStore(HashEmbedder())
    indexer_cours(store, Course(id=COURS, titre="BD", fichier_source="x.pdf", format="pdf", langue="fr",
                                nombre_slides=3, slides=slides))
    agent = AgentQA(RechercheReranked(RechercheHybride(store), MotsCommunsReranker()))

    r = agent.repondre("Qu'est-ce qu'une clé primaire ?", COURS)
    assert r.reponse == "Elle identifie chaque n-uplet [Slide 2]."
    assert [s.numero for s in r.sources] == [2]
    assert agent.repondre("Quel temps fera-t-il demain ?", COURS).reponse == REPONSE_HORS_COURS
    store.fermer()


def test_refus_non_propose_quand_la_recherche_est_sure():
    """O5 : Qwen2.5-1.5B recopiait le refus même avec la bonne slide ; au-delà du seuil il n'est plus proposé."""
    generer = _generer_fixe("Une clé primaire identifie chaque n-uplet. [Slide 2]")
    AgentQA(RechercheFixe(HITS), generer=generer, seuil_sans_refus=0.8).repondre("Qu'est-ce qu'une clé ?", COURS)
    AgentQA(RechercheFixe(HITS[1:]), generer=generer, seuil_sans_refus=0.8).repondre("Qu'est-ce qu'un SGBD ?", COURS)
    AgentQA(RechercheFixe(HITS), generer=generer).repondre("Qu'est-ce qu'une clé ?", COURS)
    systemes = [a["system"] for a in generer.appels]  # type: ignore[attr-defined]
    assert REPONSE_HORS_COURS not in systemes[0]  # meilleur passage à 0,92
    assert REPONSE_HORS_COURS in systemes[1]  # meilleur passage à 0,55 : le refus reste possible
    assert REPONSE_HORS_COURS in systemes[2]  # sans seuil (modèles complets) : comportement de B3/O4


def test_question_recopiee_retiree():
    generer = _generer_fixe("Qu'est-ce qu'une clé primaire ?\n\nElle identifie chaque n-uplet. [Slide 2]")
    r = AgentQA(RechercheFixe(HITS), generer=generer).repondre("Qu'est-ce qu'une clé primaire ?", COURS)
    assert r.reponse == "Elle identifie chaque n-uplet. [Slide 2]"


# --- B3 : numéro de slide écrit dans le texte en plus de [Slide N] (cours reseaux_introduction_ens_lyon_fr)

SLIDE_1 = "Réseau : introduction"
SLIDE_2 = "Réseau : Ensemble de noeuds Interconnecté"
HITS_RESEAU = [_hit(2, SLIDE_2, 0.90), _hit(1, SLIDE_1, 0.40)]


def _repondre_avec_llm_fake(monkeypatch: pytest.MonkeyPatch, reponse: str, hits: list[SearchHit] | None = None):
    monkeypatch.setenv("LLM_BACKEND", "fake")
    monkeypatch.setenv("LLM_FAKE_REPONSE", reponse)
    llm.reinitialiser()
    return AgentQA(RechercheFixe(hits or HITS_RESEAU)).repondre("Qu est-ce qu un reseau ?", COURS)


def test_cas_du_bug_slide_choisie_par_le_contenu(monkeypatch: pytest.MonkeyPatch):
    """Le texte disait (Slide 2), la citation [Slide 1] : seule la slide 2 contient la définition."""
    r = _repondre_avec_llm_fake(monkeypatch, "Réseau: ensemble de noeuds interconnectés (Slide 2) [Slide 1]")
    assert r.reponse == "Réseau: ensemble de noeuds interconnectés [Slide 2]"
    assert [s.numero for s in r.sources] == [2]


def test_cas_inverse_le_contenu_l_emporte_sur_le_texte_et_le_rang(monkeypatch: pytest.MonkeyPatch):
    hits = [_hit(1, SLIDE_1, 0.90), _hit(2, SLIDE_2, 0.40)]  # slide 1 mieux classée
    r = _repondre_avec_llm_fake(monkeypatch, "Réseau: ensemble de noeuds interconnectés (Slide 1) [Slide 2]", hits)
    assert r.reponse == "Réseau: ensemble de noeuds interconnectés [Slide 2]"
    assert [s.numero for s in r.sources] == [2]


def test_egalite_de_contenu_la_mieux_classee_gagne(monkeypatch: pytest.MonkeyPatch):
    hits = [_hit(3, "Réseau local (LAN)", 0.80), _hit(2, "Réseau étendu (WAN)", 0.50)]
    r = _repondre_avec_llm_fake(monkeypatch, "C'est un réseau (Slide 2) [Slide 3].", hits)
    assert r.reponse == "C'est un réseau [Slide 3]."
    hits = [_hit(2, "Réseau étendu (WAN)", 0.80), _hit(3, "Réseau local (LAN)", 0.50)]
    r = _repondre_avec_llm_fake(monkeypatch, "C'est un réseau (Slide 2) [Slide 3].", hits)
    assert r.reponse == "C'est un réseau [Slide 2]."


def test_mention_hors_sources_ignoree(monkeypatch: pytest.MonkeyPatch):
    r = _repondre_avec_llm_fake(monkeypatch, "Réseau: ensemble de noeuds interconnectés (Slide 9) [Slide 1]")
    assert r.reponse == "Réseau: ensemble de noeuds interconnectés [Slide 1]"
    assert [s.numero for s in r.sources] == [1]


def test_verification_par_phrase():
    """Chaque phrase garde sa citation unique ; seule la phrase à 2 candidats est revérifiée."""
    contenus = {2: SLIDE_2, 1: SLIDE_1}
    texte = "Le cours commence par une introduction [Slide 1]. Un réseau relie des noeuds (Slide 1) [Slide 2]."
    assert nettoyer_citations(texte, {1, 2}, contenus) == (
        "Le cours commence par une introduction [Slide 1]. Un réseau relie des noeuds [Slide 2]."
    )
    # citation placée après la phrase (« Phrase. [Slide N] ») : rattachée à cette phrase
    assert nettoyer_citations("Ensemble de noeuds. [Slide 1] (Slide 2) Suite.", {1, 2}, contenus) == (
        "Ensemble de noeuds [Slide 2]. Suite."
    )


def test_variantes_hors_format_retirees():
    texte = "A (slide 2). B (diapositive 1). C (voir page 2) [Slide 2]."
    assert nettoyer_citations(texte, {1, 2}) == "A. B. C [Slide 2]."


def test_citation_absente_des_sources_retiree(monkeypatch: pytest.MonkeyPatch):
    r = _repondre_avec_llm_fake(monkeypatch, "Un réseau est un ensemble de noeuds [Slide 2]. Autre [Slide 9].")
    assert "[Slide 9]" not in r.reponse
    assert [s.numero for s in r.sources] == [2]


def test_sans_citation_valide_meilleur_passage_ajoute(monkeypatch: pytest.MonkeyPatch):
    r = _repondre_avec_llm_fake(monkeypatch, "Un réseau est un ensemble de noeuds (Slide 2).")
    assert r.reponse == "Un réseau est un ensemble de noeuds. [Slide 2]"
    assert [s.numero for s in r.sources] == [2]


def test_reponse_correcte_inchangee(monkeypatch: pytest.MonkeyPatch):
    correcte = "Un réseau est un ensemble de noeuds interconnectés [Slide 2]."
    r = _repondre_avec_llm_fake(monkeypatch, correcte)
    assert r.reponse == correcte
    assert [s.numero for s in r.sources] == [2]


def test_prompt_interdit_les_numeros_dans_le_texte():
    from agents.qa import SYSTEME, SYSTEME_SANS_REFUS

    for gabarit in (SYSTEME, SYSTEME_SANS_REFUS):
        assert "(Slide N)" in gabarit and "seule citation autorisée est [Slide N]" in gabarit
