"""Pré-générer les explications d'un cours avant une démo (O5).

Sur un PC sans GPU, une explication vérifiée par le Critic prend plusieurs minutes. L'API garde
chaque explication validée dans ``data/cache/explications/`` : ce script les demande une à une à
l'API déjà lancée, pour que la démo les serve ensuite instantanément.

    python -m tools.prechauffer_explications ml_gradient_stochastique_esprit_fr --slides 1-8
    python -m tools.prechauffer_explications dl_cnn_ntu_en --niveaux debutant avance --langue en
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request

NIVEAUX = ("debutant", "intermediaire", "avance")


def plage(texte: str) -> list[int]:
    """``"1-3,7"`` → ``[1, 2, 3, 7]``."""
    numeros: list[int] = []
    for morceau in texte.split(","):
        debut, _, fin = morceau.strip().partition("-")
        numeros.extend(range(int(debut), int(fin or debut) + 1))
    return numeros


def main(arguments: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Pré-générer les explications d'un cours via l'API.")
    parser.add_argument("course_id")
    parser.add_argument("--slides", default="", help="ex. 1-8 ou 2,5,7 (défaut : toutes)")
    parser.add_argument("--niveaux", nargs="+", choices=NIVEAUX, default=["intermediaire"])
    parser.add_argument("--langue", choices=("fr", "en", "ar"), default=None, help="défaut : langue du cours")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--timeout", type=float, default=1800, help="secondes par explication")
    args = parser.parse_args(arguments)

    with urllib.request.urlopen(f"{args.api}/course/{args.course_id}", timeout=30) as r:
        cours = json.load(r)
    numeros = plage(args.slides) if args.slides else [s["numero"] for s in cours["slides"]]
    langue = f"&langue={args.langue}" if args.langue else ""
    for niveau in args.niveaux:
        for n in numeros:
            url = f"{args.api}/slide/{args.course_id}__s{n:03d}/explain?niveau={niveau}{langue}"
            debut = time.perf_counter()
            try:
                with urllib.request.urlopen(url, timeout=args.timeout) as r:
                    rep = json.load(r)
                etat = "vérifiée" if rep.get("score_fidelite") is not None else "NON vérifiée (pas en cache)"
            except urllib.error.HTTPError as e:
                etat = f"erreur {e.code}"
            print(f"slide {n:>3} {niveau:13} {etat:30} {time.perf_counter() - debut:6.0f} s", flush=True)


if __name__ == "__main__":
    main()
