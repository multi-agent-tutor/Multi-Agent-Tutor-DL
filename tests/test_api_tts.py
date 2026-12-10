"""Tests A7 : synthèse vocale Piper (mockée, aucune vraie voix) et route ``GET /slide/{id}/audio``."""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import agents.explainer as ex
from agents import llm
from api import explications, tts
from api import graphe as tuteur
from api.main import app
from api.models import ReponseTuteur

client = TestClient(app)

COURSE_ID = "ml_regression_lineaire_fr"
SLIDE_ID = f"{COURSE_ID}__s002"
EXPLICATION = (
    "## Idée clé\nLa **fonction de coût** $J(\\theta) = \\frac{1}{2m} \\sum_{i=1}^{m} (\\hat{y}_i - y_i)^2$ "
    "mesure l'erreur [Slide 2].\n- On la *minimise* [Slides 1-2]."
)


class FausseVoix:
    """Remplace ``PiperVoice`` : écrit 0,1 s de silence et note les textes synthétisés."""

    textes: list[str] = []
    chargees: list[str] = []
    echec = False

    @classmethod
    def load(cls, chemin: str) -> FausseVoix:
        cls.chargees.append(chemin)
        return cls()

    def synthesize_wav(self, texte: str, wav: wave.Wave_write) -> None:
        if FausseVoix.echec:
            raise RuntimeError("onnxruntime en panne")
        FausseVoix.textes.append(texte)
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(22050)
        wav.writeframes(b"\x00\x00" * 2205)


def _installer_voix(dossier: Path, *noms: str) -> None:
    for nom in noms:
        (dossier / f"{nom}.onnx").write_bytes(b"onnx factice")
        (dossier / f"{nom}.onnx.json").write_text("{}", encoding="utf-8")


@pytest.fixture(autouse=True)
def _isolation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Voix, caches audio et explications dans tmp_path ; Piper et le LLM toujours factices."""
    voix = tmp_path / "voix"
    voix.mkdir()
    monkeypatch.setenv("TTS_VOIX_DIR", str(voix))
    for code in ("FR", "EN", "AR"):
        monkeypatch.delenv(f"TTS_VOIX_{code}", raising=False)
    monkeypatch.setattr(tts, "DOSSIER_CACHE", tmp_path / "audio_cache")
    monkeypatch.setattr(explications, "DOSSIER", tmp_path / "explications")
    monkeypatch.setattr(tts, "_classe_voix", lambda: FausseVoix)
    tts._charger_voix.cache_clear()
    explications.vider()
    FausseVoix.textes, FausseVoix.chargees, FausseVoix.echec = [], [], False
    monkeypatch.setenv("LLM_BACKEND", "fake")
    monkeypatch.delenv("LLM_FAKE_REPONSE", raising=False)
    monkeypatch.setattr(ex, "_prerequis_h3", lambda: None)
    monkeypatch.setenv("API_QA", "bouchon")
    tuteur.graphe.cache_clear()
    yield voix
    tts._charger_voix.cache_clear()
    explications.vider()


def _interdire_graphe(monkeypatch: pytest.MonkeyPatch) -> None:
    async def interdit(*_a, **_k):  # noqa: ANN002, ANN003
        raise AssertionError("le graphe (LLM) ne doit pas être appelé")

    monkeypatch.setattr(tuteur, "executer_tour", interdit)


# --------------------------------------------------------------------------- nettoyage du texte


def test_nettoyage_retire_markdown_et_citations() -> None:
    texte = tts.nettoyer_texte(
        "# Titre\n**Gras** et *italique* [Slide 2], `code` [slides 1, 3].\n"
        "- puce [Wikipédia](https://fr.wikipedia.org)\n> citation\n```python\nx = 1\n```"
    )
    assert texte == "Titre. Gras et italique, code. puce Wikipédia. citation."
    for interdit in ("[", "]", "*", "#", "`", "http", "Slide", "x = 1"):
        assert interdit not in texte


def test_nettoyage_lit_les_formules_simplement() -> None:
    fr = tts.nettoyer_texte(EXPLICATION, "fr")
    assert "1 sur 2m" in fr and "au carré" in fr and "y chapeau i" in fr and "thêta" in fr
    assert "égal" in fr and "la somme de" in fr and "pour i égal 1 jusqu'à m" in fr
    assert not set("$\\{}^_") & set(fr)
    assert tts.lire_formule(r"\sqrt{x^2 + y^2} \neq e^{-x}", "en") == (
        "square root of x squared plus y squared not equal to e to the power minus x"
    )
    assert tts.lire_formule(r"x \leq 3", "ar") == "x أصغر من أو يساوي 3"
    assert tts.lire_formule("x^2", "mixte") == "x au carré"  # mixte → voix française


# --------------------------------------------------------------------------- synthèse et cache


def test_voix_absente_message_clair(_isolation: Path) -> None:
    with pytest.raises(tts.VoixAbsente, match="fr_FR-siwis-medium.*download_voices"):
        tts.verifier_voix("fr")
    _installer_voix(_isolation, "fr_FR-siwis-medium")
    (_isolation / "fr_FR-siwis-medium.onnx.json").unlink()  # .onnx sans sa config
    assert not tts.voix_disponible("fr")


def test_cache_audio_par_slide_niveau_langue_et_texte(_isolation: Path, tmp_path: Path) -> None:
    _installer_voix(_isolation, "fr_FR-siwis-medium", "en_US-lessac-medium")
    premier = tts.fichier_audio(SLIDE_ID, "debutant", "fr", EXPLICATION)
    assert premier.parent == tmp_path / "audio_cache" and premier.name.startswith(f"{SLIDE_ID}__debutant__fr__")
    with wave.open(str(premier)) as w:
        assert w.getframerate() == 22050 and w.getnframes() == 2205
    assert FausseVoix.textes == [tts.nettoyer_texte(EXPLICATION, "fr")]

    assert tts.fichier_audio(SLIDE_ID, "debutant", "fr", EXPLICATION) == premier  # cache : pas de synthèse
    assert len(FausseVoix.textes) == 1 and len(FausseVoix.chargees) == 1

    autres = {
        tts.fichier_audio(SLIDE_ID, "avance", "fr", EXPLICATION),
        tts.fichier_audio(SLIDE_ID, "debutant", "en", EXPLICATION),
        tts.fichier_audio(SLIDE_ID, "debutant", "fr", EXPLICATION + " Autre phrase."),
        tts.fichier_audio(f"{COURSE_ID}__s001", "debutant", "fr", EXPLICATION),
    }
    assert premier not in autres and len(autres) == 4 and len(FausseVoix.textes) == 5
    assert not list((tmp_path / "audio_cache").glob("*.tmp"))


def test_echec_piper_leve_tts_indisponible(_isolation: Path, tmp_path: Path) -> None:
    _installer_voix(_isolation, "fr_FR-siwis-medium")
    FausseVoix.echec = True
    with pytest.raises(tts.TTSIndisponible, match="onnxruntime"):
        tts.fichier_audio(SLIDE_ID, "debutant", "fr", EXPLICATION)
    assert not list((tmp_path / "audio_cache").glob("*"))  # ni WAV, ni fichier temporaire


# --------------------------------------------------------------------------- route /slide/{id}/audio


def test_audio_503_si_voix_absente_sans_lancer_le_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    _interdire_graphe(monkeypatch)
    r = client.get(f"/slide/{SLIDE_ID}/audio", params={"niveau": "debutant", "langue": "ar"})
    assert r.status_code == 503 and "ar_JO-kareem-medium" in r.json()["detail"]
    assert client.get("/health").status_code == 200  # l'API tourne toujours


def test_audio_lit_l_explication_en_cache(monkeypatch: pytest.MonkeyPatch, _isolation: Path) -> None:
    _installer_voix(_isolation, "fr_FR-siwis-medium")
    _interdire_graphe(monkeypatch)
    explications.ecrire(SLIDE_ID, "debutant", "fr", ReponseTuteur(agent="explainer", reponse=EXPLICATION))

    r = client.get(f"/slide/{SLIDE_ID}/audio", params={"niveau": "debutant", "langue": "fr"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    with wave.open(io.BytesIO(r.content)) as w:
        assert w.getnframes() == 2205
    assert FausseVoix.textes == [tts.nettoyer_texte(EXPLICATION, "fr")]
    assert client.get(f"/slide/{SLIDE_ID}/audio", params={"niveau": "debutant", "langue": "fr"}).content == r.content
    assert len(FausseVoix.textes) == 1  # 2e appel servi par le cache audio


def test_audio_genere_l_explication_absente_puis_la_garde(_isolation: Path) -> None:
    _installer_voix(_isolation, "fr_FR-siwis-medium")
    r = client.get(f"/slide/{SLIDE_ID}/audio", params={"niveau": "avance", "langue": "fr"})
    assert r.status_code == 200 and len(FausseVoix.textes) == 1
    garde = explications.lire(SLIDE_ID, "avance", "fr")
    assert garde is not None and tts.nettoyer_texte(garde.reponse, "fr") == FausseVoix.textes[0]


def test_audio_utilise_l_explication_affichee_par_explain(monkeypatch: pytest.MonkeyPatch, _isolation: Path) -> None:
    """/explain (JSON comme SSE) remplit le cache : /audio lit le même texte, sans relancer le LLM."""
    _installer_voix(_isolation, "en_US-lessac-medium")
    affichee = client.get(f"/slide/{SLIDE_ID}/explain", params={"niveau": "debutant", "langue": "en"}).json()
    flux = client.get(f"/slide/{SLIDE_ID}/explain", params={"niveau": "avance", "langue": "en", "stream": 1})
    finale = [json.loads(ligne[6:]) for ligne in flux.text.splitlines()
              if ligne.startswith("data: {") and '"reponse"' in ligne][-1]
    _interdire_graphe(monkeypatch)
    for niveau, attendue in (("debutant", affichee), ("avance", finale)):
        r = client.get(f"/slide/{SLIDE_ID}/audio", params={"niveau": niveau, "langue": "en"})
        assert r.status_code == 200
        assert FausseVoix.textes[-1] == tts.nettoyer_texte(attendue["reponse"], "en")


def test_audio_repli_indisponible_non_garde(monkeypatch: pytest.MonkeyPatch, _isolation: Path) -> None:
    """Un message de repli (LLM absent) n'est ni gardé par /explain ni lu par /audio (503)."""
    _installer_voix(_isolation, "fr_FR-siwis-medium")

    async def llm_absent(*_a, **_k):  # noqa: ANN002, ANN003
        raise llm.LLMIndisponible("modèle GGUF introuvable")

    monkeypatch.setattr(tuteur, "executer_tour", llm_absent)
    r = client.get(f"/slide/{SLIDE_ID}/explain", params={"niveau": "debutant", "langue": "fr"})
    assert r.status_code == 200 and r.json()["indisponible"] is True
    assert explications.lire(SLIDE_ID, "debutant", "fr") is None
    r = client.get(f"/slide/{SLIDE_ID}/audio", params={"niveau": "debutant", "langue": "fr"})
    assert r.status_code == 503 and "GGUF" in r.json()["detail"] and FausseVoix.textes == []
    explications.ecrire(SLIDE_ID, "avance", "fr", ReponseTuteur(agent="explainer", reponse="x", indisponible=True))
    assert explications.lire(SLIDE_ID, "avance", "fr") is None


def test_audio_503_si_piper_echoue(monkeypatch: pytest.MonkeyPatch, _isolation: Path) -> None:
    _installer_voix(_isolation, "fr_FR-siwis-medium")
    explications.ecrire(SLIDE_ID, "debutant", "fr", ReponseTuteur(agent="explainer", reponse=EXPLICATION))
    FausseVoix.echec = True
    r = client.get(f"/slide/{SLIDE_ID}/audio", params={"niveau": "debutant", "langue": "fr"})
    assert r.status_code == 503 and "onnxruntime" in r.json()["detail"]  # jamais de 500 (#32)


def test_audio_404_et_422() -> None:
    assert client.get(f"/slide/{COURSE_ID}__s099/audio").status_code == 404
    assert client.get("/slide/cours_inconnu__s001/audio").status_code == 404
    assert client.get(f"/slide/{SLIDE_ID}/audio", params={"niveau": "expert"}).status_code == 422


def test_audio_504_si_synthese_trop_longue(monkeypatch: pytest.MonkeyPatch, _isolation: Path) -> None:
    import time

    _installer_voix(_isolation, "fr_FR-siwis-medium")
    explications.ecrire(SLIDE_ID, "debutant", "fr", ReponseTuteur(agent="explainer", reponse=EXPLICATION))
    monkeypatch.setenv("TTS_TIMEOUT", "0.05")
    monkeypatch.setattr(tts, "fichier_audio", lambda *_a, **_k: time.sleep(0.5))
    r = client.get(f"/slide/{SLIDE_ID}/audio", params={"niveau": "debutant", "langue": "fr"})
    assert r.status_code == 504
