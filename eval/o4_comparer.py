"""O4 — Optimisation des prompts : comparer la configuration de B4 et celle d'O4 sur le même échantillon.

Les deux versions passent par le même pipeline « après » de B4 (hybride + reranker + Q&R + Critic) ;
seuls changent les réglages qu'O4 a modifiés après l'analyse de ``eval/results_details.jsonl`` :

- **b4** : prompt du Q&R de B3 (« si les passages ne permettent pas de répondre, refuse »),
  ``max_tokens`` 512, Critic jugé par le LLM à chaque réponse ;
- **o4** : prompt d'``agents/qa.py`` (refus seulement si aucun passage ne parle du sujet,
  descriptions de figures utilisées), ``max_tokens`` 384, Critic rapide (contrôle lexical
  d'abord, LLM seulement si une phrase semble non appuyée).

Métriques et juge identiques à B4 (``eval/metriques.py``). Sorties : ``eval/o4_results.md`` et
``eval/o4_details.jsonl``.

    python -m eval.o4_comparer --cours data/processed --limite 24
    python -m eval.o4_comparer --factice --limite 4      # test sans modèle
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from dataclasses import asdict
from pathlib import Path

from agents.qa import AgentQA
from eval.metriques import juge_critic, juge_lexical, questions_depuis_reponse
from eval.run_eval import (
    DATASET,
    DOSSIER_COURS,
    K_PASSAGES,
    Enregistreur,
    Sortie,
    Synthese,
    _ecart,
    _f,
    executer_benchmark,
    indexer_corpus,
    selectionner,
    synthese,
)
from eval.schema import QuestionEval, charger
from rag.rerank import RechercheReranked, Reranker
from rag.search import RechercheHybride
from rag.store import Embedder, VectorStore

RACINE = Path(__file__).resolve().parent.parent
SORTIE_MD = RACINE / "eval" / "o4_results.md"

# Prompt du Q&R tel que mesuré en B4 (agents/qa.py avant O4).
SYSTEME_B4 = """Tu es le tuteur d'un cours. Tu réponds à la question de l'étudiant UNIQUEMENT à partir des passages du cours fournis.
Règles :
- N'utilise aucune connaissance extérieure aux passages.
- Après chaque phrase ou affirmation, cite la slide d'où elle vient, au format [Slide N].
- Si les passages ne permettent pas de répondre, réponds exactement : « {refus} »
- Réponds en {langue}, de façon claire et concise (5 phrases au maximum)."""

CONFIGURATIONS = {
    "b4": {"systeme": SYSTEME_B4, "max_tokens": 512, "critic_rapide": "0"},
    "o4": {"systeme": None, "max_tokens": None, "critic_rapide": "1"},
}


class SystemeConfigure:
    """Pipeline « après » de B4 avec les réglages d'une configuration (b4 ou o4)."""

    def __init__(self, nom: str, store: VectorStore, reranker: Reranker) -> None:
        from agents.critic import critic_agent
        from agents.graph import construire_graphe

        self.nom = nom
        self.config = CONFIGURATIONS[nom]
        self.recherche = Enregistreur(RechercheReranked(RechercheHybride(store), reranker))
        options = {k: v for k, v in (("systeme", self.config["systeme"]), ("max_tokens", self.config["max_tokens"]))
                   if v is not None}
        agent = AgentQA(self.recherche, k=K_PASSAGES, **options)
        self.graphe = construire_graphe({"question": agent}, critic=critic_agent)

    def repondre(self, q: QuestionEval) -> Sortie:
        from agents.graph import executer
        from schemas.models import TutorState

        os.environ["CRITIC_RAPIDE"] = self.config["critic_rapide"]
        debut = time.perf_counter()
        etat = TutorState(course_id=q.course_id, slide_courante=1, question=q.question,
                          langue_reponse=q.langue, intention="question")
        final = executer(etat, self.graphe)
        return Sortie(final.reponse, [s.numero for s in final.sources], self.recherche.derniers,
                      time.perf_counter() - debut, getattr(final, "score_fidelite", None))


def rapport(b4: Synthese, o4: Synthese, config: dict[str, str]) -> str:
    lignes = [
        "# O4 — Optimisation des prompts : configuration B4 / configuration O4",
        "",
        f"Même échantillon que B4 : **{o4.n} questions** du jeu C2, même pipeline (hybride + reranker + Q&R + Critic), "
        "même juge. " + ", ".join(f"{k} = {v}" for k, v in config.items()) + ".",
        "",
        "| Métrique | B4 | O4 | Écart |",
        "| --- | --- | --- | --- |",
    ]
    for cle, label in (("precision_contexte", "Context precision"), ("fidelite", "Faithfulness"),
                       ("pertinence", "Answer relevancy")):
        lignes.append(f"| {label} | {_f(getattr(b4, cle))} | {_f(getattr(o4, cle))} | "
                      f"{_ecart(getattr(b4, cle), getattr(o4, cle))} |")
    lignes += [
        f"| Refus correct (hors cours) | {_f(b4.refus_correct, True)} | {_f(o4.refus_correct, True)} | "
        f"{_ecart(b4.refus_correct, o4.refus_correct, pct=True)} |",
        f"| Faux refus (réponse dans le cours) | {_f(b4.faux_refus, True)} | {_f(o4.faux_refus, True)} | "
        f"{_ecart(b4.faux_refus, o4.faux_refus, True, True)} |",
        f"| Latence moyenne (s) | {_f(b4.latence_moyenne)} | {_f(o4.latence_moyenne)} | "
        f"{_ecart(b4.latence_moyenne, o4.latence_moyenne, True)} |",
        f"| Latence p95 (s) | {_f(b4.latence_p95)} | {_f(o4.latence_p95)} | "
        f"{_ecart(b4.latence_p95, o4.latence_p95, True)} |",
        "",
        "## Par type de question",
        "",
        "| Type | n | Faux refus / refus B4 | O4 | Faithfulness B4 | O4 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for t, v in o4.par_type.items():
        a = b4.par_type.get(t, {})
        lignes.append(f"| {t} | {v['n']} | {_f(a.get('refus'), True)} | {_f(v['refus'], True)} | "
                      f"{_f(a.get('fidelite'))} | {_f(v['fidelite'])} |")
    if b4.erreurs or o4.erreurs:
        lignes += ["", f"Questions en erreur (exclues) : B4 {b4.erreurs}, O4 {o4.erreurs}."]
    return "\n".join(lignes) + "\n"


def alleger_encodeurs(*encodeurs: object) -> None:
    """Charge bge-m3 et le reranker l'un après l'autre et quantifie leurs couches linéaires en int8.

    En float32, les deux encodeurs (2,2 Go chacun) et le LLM (2,1 Go) dépassent la RAM d'un PC de 6 Go :
    le benchmark du 6 décembre a échoué en « not enough memory ». Le bfloat16 tient en mémoire mais est
    émulé sur un CPU sans instructions bf16 (Ryzen 3 3250U) : l'indexation n'avançait plus. La
    quantification dynamique int8 divise le poids par quatre et reste rapide sur CPU (AVX2). Les deux
    configurations comparées (B4 et O4) utilisent les mêmes encodeurs.
    """
    import gc

    import torch

    for encodeur in encodeurs:
        modele = encodeur._charger()  # type: ignore[attr-defined]
        cible = modele if isinstance(modele, torch.nn.Module) else modele.model
        torch.quantization.quantize_dynamic(cible, {torch.nn.Linear}, dtype=torch.qint8, inplace=True)
        gc.collect()


def main(arguments: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="O4 : configuration B4 contre configuration O4.")
    parser.add_argument("--cours", type=Path, default=DOSSIER_COURS, help="dossier des course.json")
    parser.add_argument("--limite", type=int, default=24)
    parser.add_argument("--juge", choices=["llm", "lexical"], default="llm")
    parser.add_argument("--sans-questions-generees", action="store_true")
    parser.add_argument("--sortie", type=Path, default=SORTIE_MD)
    parser.add_argument("--note", default="", help="précision ajoutée au rapport (ex. ingestion texte seul)")
    parser.add_argument("--factice", action="store_true", help="modèles factices (test sans téléchargement)")
    parser.add_argument("--fp32", action="store_true",
                        help="encodeurs en float32 (6,5 Go avec le LLM) au lieu d'int8 (environ 3,3 Go)")
    args = parser.parse_args(arguments)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    if args.factice:
        from rag.rerank import MotsCommunsReranker
        from rag.store import HashEmbedder

        os.environ["LLM_BACKEND"] = "fake"
        embedder: Embedder = HashEmbedder()
        reranker: Reranker = MotsCommunsReranker()
    else:
        from rag.rerank import BgeReranker
        from rag.store import BgeM3Embedder

        embedder, reranker = BgeM3Embedder(), BgeReranker()
        if not args.fp32:
            alleger_encodeurs(embedder, reranker)

    jeu = charger(DATASET)
    store = VectorStore(embedder, collection="o4_hash" if args.factice else "o4")
    disponibles = indexer_corpus(store, {q.course_id for q in jeu.questions}, args.cours)
    questions = selectionner([q for q in jeu.questions if q.course_id in disponibles], args.limite)
    if not questions:
        print(f"Aucune question évaluable dans {args.cours}.")
        return
    print(f"{len(questions)} questions, {len(disponibles)} cours indexés.")

    systemes = [SystemeConfigure("b4", store, reranker), SystemeConfigure("o4", store, reranker)]
    juge = juge_critic if args.juge == "llm" else juge_lexical
    generer_q = None if (args.sans_questions_generees or args.factice) else questions_depuis_reponse
    resultats = executer_benchmark(questions, systemes, juge, embedder.encoder, generer_q)

    b4, o4 = synthese(resultats, "b4"), synthese(resultats, "o4")
    config = {"juge": args.juge, "modèles": "factices" if args.factice else "bge-m3, bge-reranker-v2-m3, Qwen2.5-3B (local)"}
    if args.note:
        config["note"] = args.note
    args.sortie.write_text(rapport(b4, o4, config), encoding="utf-8")
    details = args.sortie.with_name(args.sortie.stem.replace("_results", "") + "_details.jsonl")
    details.write_text("\n".join(json.dumps(asdict(r), ensure_ascii=False) for r in resultats) + "\n", encoding="utf-8")
    print(f"Résultats : {args.sortie} et {details}")
    for s in (b4, o4):
        print(f"  {s.version}  F={_f(s.fidelite)}  AR={_f(s.pertinence)}  refus OK={_f(s.refus_correct, True)}  "
              f"faux refus={_f(s.faux_refus, True)}  latence={_f(s.latence_moyenne)} s")
    store.fermer()


if __name__ == "__main__":
    main()
