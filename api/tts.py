"""A7 — Synthèse vocale 100 % locale avec Piper TTS (paquet ``piper-tts``), sans aucun appel réseau.

- Une voix Piper par langue (fichiers ``<voix>.onnx`` + ``<voix>.onnx.json`` dans ``TTS_VOIX_DIR``,
  ``models/piper/`` par défaut, ignoré par Git) : voir « A7 » dans ``api/README.md`` pour les télécharger.
- ``nettoyer_texte`` : retire le Markdown et les citations ``[Slide N]``, lit les formules simplement.
- ``fichier_audio`` : WAV mis en cache dans ``data/audio_cache/`` (clé : slide, niveau, langue,
  hash du texte lu et de la voix).
- Voix ou paquet absent : ``VoixAbsente`` / ``TTSIndisponible`` (l'API répond 503, sans planter).

Variables d'environnement : ``TTS_VOIX_DIR`` ; ``TTS_VOIX_FR`` / ``TTS_VOIX_EN`` / ``TTS_VOIX_AR``
(nom d'une autre voix Piper) ; ``TTS_TIMEOUT`` (secondes, 120 par défaut).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import wave
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger(__name__)

RACINE = Path(__file__).resolve().parent.parent
DOSSIER_VOIX_PAR_DEFAUT = "models/piper"
DOSSIER_CACHE = RACINE / "data" / "audio_cache"
TIMEOUT_PAR_DEFAUT = 120.0
# Au-delà, le texte est tronqué (une explication fait quelques centaines de mots).
MAX_CARACTERES = 6000

VOIX_PAR_DEFAUT: dict[str, str] = {
    "fr": "fr_FR-siwis-medium",
    "en": "en_US-lessac-medium",
    "ar": "ar_JO-kareem-medium",
}
URL_VOIX = "https://huggingface.co/rhasspy/piper-voices"

# Une synthèse à la fois : Piper occupe déjà tous les cœurs du CPU.
_verrou = threading.Lock()


class TTSIndisponible(RuntimeError):
    """La synthèse vocale est impossible (paquet ``piper-tts`` absent, échec de Piper…)."""


class VoixAbsente(TTSIndisponible):
    """Le fichier ``.onnx`` (ou son ``.onnx.json``) de la voix demandée n'est pas installé."""


# --------------------------------------------------------------------------- configuration


def dossier_voix() -> Path:
    chemin = Path(os.getenv("TTS_VOIX_DIR", "").strip() or DOSSIER_VOIX_PAR_DEFAUT)
    return chemin if chemin.is_absolute() else RACINE / chemin


def timeout_tts() -> float:
    valeur = os.getenv("TTS_TIMEOUT", "").strip()
    return float(valeur) if valeur else TIMEOUT_PAR_DEFAUT


def langue_voix(langue: str) -> str:
    """Langue de la voix : ``mixte`` (ou inconnue) → ``fr``."""
    return langue if langue in VOIX_PAR_DEFAUT else "fr"


def nom_voix(langue: str) -> str:
    code = langue_voix(langue)
    return os.getenv(f"TTS_VOIX_{code.upper()}", "").strip() or VOIX_PAR_DEFAUT[code]


def chemin_voix(langue: str) -> Path:
    return dossier_voix() / f"{nom_voix(langue)}.onnx"


def commande_telechargement(langue: str) -> str:
    return f"python -m piper_tts.download_voices --download-dir {DOSSIER_VOIX_PAR_DEFAUT} {nom_voix(langue)}"


def verifier_voix(langue: str) -> Path:
    """Chemin du ``.onnx`` de la voix, ou ``VoixAbsente`` avec la commande pour l'installer."""
    chemin = chemin_voix(langue)
    config = chemin.with_name(chemin.name + ".json")
    if not chemin.is_file() or not config.is_file():
        manquant = chemin if not chemin.is_file() else config
        raise VoixAbsente(
            f"Voix Piper « {nom_voix(langue)} » absente ({manquant.name} introuvable dans {chemin.parent}). "
            f"Installe-la avec : {commande_telechargement(langue)} (voir api/README.md, {URL_VOIX})."
        )
    return chemin


def voix_disponible(langue: str) -> bool:
    try:
        verifier_voix(langue)
    except VoixAbsente:
        return False
    return True


# --------------------------------------------------------------------------- nettoyage du texte

# [Slide 2], [Slides 2-3], [slide 2, 4], [Diapo 1] : citations retirées de la lecture.
_CITATION = re.compile(r"\s*\[(?:slides?|diapos?)\s*[\d\s,;–\-et&]*\]", re.IGNORECASE)
_FORMULE = re.compile(r"\$\$(.+?)\$\$|\$(.+?)\$|\\\[(.+?)\\\]|\\\((.+?)\\\)", re.DOTALL)

MOTS_FORMULES: dict[str, dict[str, str]] = {
    "fr": {
        "frac": "{0} sur {1}", "sqrt": "racine de {0}", "carre": "{0} au carré", "cube": "{0} au cube",
        "puissance": "{0} puissance {1}", "bornes": "pour {0} jusqu'à {1},", "chapeau": "{0} chapeau",
        "barre": "{0} barre", "±": "plus ou moins", "=": "égal", "+": "plus", "-": "moins", "*": "fois", "/": "sur", "<": "inférieur à",
        ">": "supérieur à", "≤": "inférieur ou égal à", "≥": "supérieur ou égal à", "≠": "différent de",
        "≈": "environ égal à", "→": "tend vers", "∈": "appartient à", "∞": "l'infini",
        "sum": "la somme de", "prod": "le produit de", "int": "l'intégrale de", "partial": "d rond",
        "nabla": "gradient de", "log": "log", "ln": "logarithme de", "exp": "exponentielle de",
        "min": "le minimum de", "max": "le maximum de", "argmin": "argument du minimum de",
        "argmax": "argument du maximum de",
    },
    "en": {
        "frac": "{0} over {1}", "sqrt": "square root of {0}", "carre": "{0} squared", "cube": "{0} cubed",
        "puissance": "{0} to the power {1}", "bornes": "for {0} up to {1},", "chapeau": "{0} hat",
        "barre": "{0} bar", "±": "plus or minus", "=": "equals", "+": "plus", "-": "minus", "*": "times", "/": "over", "<": "less than",
        ">": "greater than", "≤": "less than or equal to", "≥": "greater than or equal to",
        "≠": "not equal to", "≈": "approximately", "→": "tends to", "∈": "in", "∞": "infinity",
        "sum": "the sum of", "prod": "the product of", "int": "the integral of", "partial": "partial",
        "nabla": "gradient of", "log": "log", "ln": "natural log of", "exp": "exponential of",
        "min": "the minimum of", "max": "the maximum of", "argmin": "arg min of", "argmax": "arg max of",
    },
    "ar": {
        "frac": "{0} على {1}", "sqrt": "الجذر التربيعي لـ {0}", "carre": "{0} تربيع", "cube": "{0} تكعيب",
        "puissance": "{0} أس {1}", "bornes": "من {0} إلى {1}،", "chapeau": "{0} قبعة", "barre": "{0} بار",
        "±": "زائد أو ناقص", "=": "يساوي", "+": "زائد", "-": "ناقص", "*": "ضرب", "/": "على", "<": "أصغر من", ">": "أكبر من",
        "≤": "أصغر من أو يساوي", "≥": "أكبر من أو يساوي", "≠": "لا يساوي", "≈": "يساوي تقريبا",
        "→": "يؤول إلى", "∈": "ينتمي إلى", "∞": "ما لا نهاية", "sum": "مجموع", "prod": "جداء",
        "int": "تكامل", "partial": "مشتقة جزئية", "nabla": "تدرج", "log": "لوغاريتم", "ln": "اللوغاريتم الطبيعي لـ",
        "exp": "أسي", "min": "أصغر قيمة لـ", "max": "أكبر قيمة لـ", "argmin": "argmin", "argmax": "argmax",
    },
}

GRECQUES: dict[str, dict[str, str]] = {
    "fr": {"alpha": "alpha", "beta": "bêta", "gamma": "gamma", "delta": "delta", "epsilon": "epsilon",
           "varepsilon": "epsilon", "eta": "êta", "theta": "thêta", "lambda": "lambda", "mu": "mu",
           "pi": "pi", "rho": "rho", "sigma": "sigma", "tau": "tau", "phi": "phi", "varphi": "phi",
           "omega": "oméga", "Delta": "delta", "Sigma": "sigma", "Theta": "thêta", "Omega": "oméga"},
    "en": {},
    "ar": {"alpha": "ألفا", "beta": "بيتا", "gamma": "غاما", "delta": "دلتا", "epsilon": "إبسيلون",
           "varepsilon": "إبسيلون", "eta": "إيتا", "theta": "ثيتا", "lambda": "لامدا", "mu": "ميو",
           "pi": "باي", "rho": "رو", "sigma": "سيغما", "tau": "تاو", "phi": "فاي", "varphi": "فاي",
           "omega": "أوميغا", "Delta": "دلتا", "Sigma": "سيغما", "Theta": "ثيتا", "Omega": "أوميغا"},
}

_SYMBOLES_LATEX = {
    r"\leq": "≤", r"\le": "≤", r"\geq": "≥", r"\ge": "≥", r"\neq": "≠", r"\ne": "≠", r"\approx": "≈",
    r"\to": "→", r"\rightarrow": "→", r"\in": "∈", r"\infty": "∞", r"\times": "*", r"\cdot": "*",
    r"\div": "/", r"\pm": "±",
}
_GROUPE = r"\{([^{}]*)\}"
_ARG = r"(?:\{([^{}]*)\}|(\w))"  # argument d'un _ ou d'un ^ : {groupe} ou un seul caractère


def _sans_accolades(t: str) -> str:
    return t.replace("{", " ").replace("}", " ")


def lire_formule(latex: str, langue: str = "fr") -> str:
    """Formule LaTeX lue simplement : ``\\frac{a}{b}`` → « a sur b », ``x^2`` → « x au carré »…"""
    mots = MOTS_FORMULES[langue_voix(langue)]
    grecques = GRECQUES[langue_voix(langue)]
    t = latex.strip()
    t = re.sub(r"\\(?:left|right|big|Big|bigg|Bigg|displaystyle|,|;|!|quad|qquad)\b|\\[,;!]", " ", t)
    t = re.sub(r"\\(?:mathrm|mathbf|mathit|text|operatorname|mathcal|boldsymbol)\s*" + _GROUPE, r"\1", t)
    for _ in range(4):  # fractions et racines imbriquées
        t = re.sub(r"\\[dt]?frac\s*" + _GROUPE + r"\s*" + _GROUPE,
                   lambda m: f" {mots['frac'].format(m.group(1), m.group(2))} ", t)
        t = re.sub(r"\\sqrt\s*" + _GROUPE, lambda m: f" {mots['sqrt'].format(m.group(1))} ", t)
        t = re.sub(r"\\(?:hat|widehat)\s*" + _GROUPE, lambda m: f" {mots['chapeau'].format(m.group(1))} ", t)
        t = re.sub(r"\\(?:bar|overline)\s*" + _GROUPE, lambda m: f" {mots['barre'].format(m.group(1))} ", t)
    t = re.sub(r"\\(?:hat|widehat)\s*(\\?\w)", lambda m: f" {mots['chapeau'].format(m.group(1))} ", t)
    t = re.sub(r"\\(?:bar|overline)\s*(\\?\w)", lambda m: f" {mots['barre'].format(m.group(1))} ", t)
    t = re.sub(r"\\(sum|prod|int)\s*_\s*" + _ARG + r"\s*\^\s*" + _ARG,
               lambda m: f" {mots['bornes'].format(m.group(2) or m.group(3), m.group(4) or m.group(5))} "
                         f"{mots[m.group(1)]} ", t)
    t = re.sub(r"\\(argmin|argmax|sum|prod|int|partial|nabla|log|ln|exp|min|max)(?![A-Za-z])",
               lambda m: f" {mots[m.group(1)]} ", t)
    for commande, symbole in sorted(_SYMBOLES_LATEX.items(), key=lambda kv: -len(kv[0])):
        t = re.sub(re.escape(commande) + r"(?![A-Za-z])", f" {symbole} ", t)
    t = re.sub(r"\\([A-Za-z]+)", lambda m: f" {grecques.get(m.group(1), m.group(1))} ", t)

    def puissance(m: re.Match[str]) -> str:
        base, exposant = m.group(1), _sans_accolades(m.group(2) or m.group(3)).strip()
        if exposant == "2":
            return f" {mots['carre'].format(base)} "
        if exposant == "3":
            return f" {mots['cube'].format(base)} "
        return f" {mots['puissance'].format(base, exposant)} "

    t = re.sub(r"(\w|\))\s*\^\s*(?:\{([^{}]*)\}|(\w))", puissance, t)
    t = re.sub(r"\s*_\s*" + _ARG, lambda m: f" {_sans_accolades(m.group(1) or m.group(2)).strip()} ", t)
    t = _sans_accolades(t)
    for symbole in ("±", "≤", "≥", "≠", "≈", "→", "∈", "∞", "=", "+", "*", "/", "<", ">"):
        t = t.replace(symbole, f" {mots[symbole]} ")
    t = re.sub(r"(?<=[\s\w)])-(?=[\s\w(])|^-|\s-\s", f" {mots['-']} ", t)
    t = re.sub(r"[\\^_&]", " ", t)
    t = re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", t))
    return " ".join(t.split())


def nettoyer_texte(texte: str, langue: str = "fr") -> str:
    """Texte à lire : sans Markdown, sans citations ``[Slide N]``, formules lues simplement."""
    t = texte.replace("\r\n", "\n")
    t = re.sub(r"```.*?```", " ", t, flags=re.DOTALL)  # blocs de code : non lus
    t = _FORMULE.sub(lambda m: " " + lire_formule(next(g for g in m.groups() if g is not None), langue) + " ", t)
    t = _CITATION.sub("", t)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", t)  # images
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)  # liens : texte seul
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.MULTILINE)  # titres
    t = re.sub(r"^\s*>\s?", "", t, flags=re.MULTILINE)  # citations Markdown
    t = re.sub(r"^\s*(?:[-*+•]|\d+[.)])\s+", "", t, flags=re.MULTILINE)  # listes
    t = re.sub(r"^\s*(?:[-*_]\s*){3,}$", " ", t, flags=re.MULTILINE)  # filets
    t = re.sub(r"^\s*\|?\s*:?-{2,}.*$", " ", t, flags=re.MULTILINE)  # séparateurs de tableau
    t = t.replace("|", ", ")
    t = re.sub(r"(\*\*|__)(.+?)\1", r"\2", t)  # gras
    t = re.sub(r"(?<![\w*])[*_](?!\s)(.+?)(?<!\s)[*_](?![\w*])", r"\1", t)  # italique
    t = re.sub(r"[*#~⚠️✅❌⭐→•]", " ", t)
    lignes = [" ".join(ligne.split()) for ligne in t.split("\n")]
    paragraphes: list[str] = []
    for ligne in lignes:
        if ligne:  # une ligne sans ponctuation finale (titre, puce) : pause marquée par un point
            paragraphes.append(ligne if ligne[-1] in ".!?:;،؟…" else f"{ligne}.")
    resultat = " ".join(paragraphes)
    resultat = re.sub(r"\s+([.,;:!?،؟])", r"\1", resultat)
    resultat = re.sub(r"([.!?])\.+", r"\1", resultat)
    return resultat[:MAX_CARACTERES].strip()


# --------------------------------------------------------------------------- synthèse


def _classe_voix() -> Any:
    try:
        from piper_tts import PiperVoice
    except ImportError:
        try:  # piper-tts < 1.4
            from piper import PiperVoice
        except ImportError as e:
            raise TTSIndisponible("le paquet piper-tts n'est pas installé (pip install piper-tts)") from e
    return PiperVoice


@lru_cache(maxsize=3)
def _charger_voix(chemin: str) -> Any:
    log.info("chargement de la voix Piper %s", chemin)
    try:
        return _classe_voix().load(chemin)
    except TTSIndisponible:
        raise
    except Exception as e:  # noqa: BLE001 - onnxruntime / JSON de config invalide
        raise TTSIndisponible(f"échec du chargement de la voix {Path(chemin).name} : {e}") from e


def synthetiser(texte: str, langue: str, destination: Path) -> None:
    """Écrire dans ``destination`` le WAV de ``texte`` (déjà nettoyé) lu par la voix de ``langue``."""
    voix = _charger_voix(str(verifier_voix(langue)))
    erreur: Exception | None = None
    with _verrou:
        wav = wave.open(str(destination), "wb")
        try:
            if hasattr(voix, "synthesize_wav"):
                voix.synthesize_wav(texte, wav)
            else:  # piper-tts < 1.3
                voix.synthesize(texte, wav)
        except Exception as e:  # noqa: BLE001 - onnxruntime, phonémisation…
            erreur = e
        finally:
            try:  # échec avant l'en-tête : close() lève « # channels not specified », sans intérêt
                wav.close()
            except Exception as e:  # noqa: BLE001
                erreur = erreur or e
    if erreur is not None:
        destination.unlink(missing_ok=True)
        raise TTSIndisponible(f"échec de la synthèse Piper : {erreur}") from erreur


def cle_cache(slide_id: str, niveau: str, langue: str, texte: str) -> str:
    """Nom du WAV en cache : slide, niveau, langue et hash du texte lu (et de la voix)."""
    empreinte = hashlib.sha256(f"{nom_voix(langue)}\n{texte}".encode()).hexdigest()[:16]
    return f"{slide_id}__{niveau}__{langue}__{empreinte}.wav"


def fichier_audio(slide_id: str, niveau: str, langue: str, texte: str,
                  dossier: Path | None = None) -> Path:
    """WAV de l'explication ``texte`` (Markdown brut), depuis le cache ou synthétisé puis mis en cache.

    Lève ``VoixAbsente`` / ``TTSIndisponible`` ; ``ValueError`` si rien ne reste à lire.
    """
    a_lire = nettoyer_texte(texte, langue)
    if not a_lire:
        raise ValueError("aucun texte à lire")
    dossier = dossier or DOSSIER_CACHE
    cible = dossier / cle_cache(slide_id, niveau, langue, a_lire)
    if cible.is_file() and cible.stat().st_size > 44:  # 44 octets = en-tête WAV seul
        return cible
    verifier_voix(langue)
    dossier.mkdir(parents=True, exist_ok=True)
    temporaire = cible.with_name(f"{cible.stem}.{threading.get_ident()}.tmp")
    synthetiser(a_lire, langue, temporaire)
    os.replace(temporaire, cible)
    return cible


__all__ = [
    "TTSIndisponible",
    "VoixAbsente",
    "cle_cache",
    "fichier_audio",
    "lire_formule",
    "nettoyer_texte",
    "synthetiser",
    "verifier_voix",
    "voix_disponible",
]
