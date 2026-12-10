# Référence de l'API

API FastAPI du tuteur (`api/main.py`). Elle tourne en local et n'appelle aucun service externe.

```powershell
uvicorn api.main:app --reload
```

- URL de base : `http://localhost:8000`
- Documentation interactive (Swagger, générée depuis le code) : **http://localhost:8000/docs**
- Schéma OpenAPI : http://localhost:8000/openapi.json
- Modèles : `schemas/models.py` (contrat commun : `Course`, `Slide`, `Source`, `AgentResponse`…) et
  `api/models.py` (modèles propres à l'API : `QCM`, `Flashcard`, `Ressource`, `TacheDepot`…).

Configuration : variables `.env` décrites dans le [README](../README.md#configuration-env).

## Sommaire

| Méthode | Route | Rôle |
|---|---|---|
| GET | [`/health`](#get-health) | API vivante |
| POST | [`/upload`](#post-upload) | déposer un PDF/PPTX (ingestion en tâche de fond) |
| GET | [`/upload/{tache}/statut`](#get-uploadtachestatut) | suivre un dépôt |
| GET | [`/courses`](#get-courses) | lister les cours disponibles |
| GET | [`/course/{course_id}`](#get-coursecourse_id) | un cours complet |
| GET | [`/course/{course_id}/enrichissement`](#get-coursecourse_idenrichissement) | état de l'enrichissement VLM |
| GET | [`/course/{course_id}/{chemin}`](#get-coursecourse_idchemin) | image d'un cours ingéré |
| GET | [`/slide/{slide_id}/explain`](#get-slideslide_idexplain) | explication d'une slide (JSON ou SSE) |
| GET | [`/slide/{slide_id}/audio`](#get-slideslide_idaudio) | explication lue (WAV) |
| POST | [`/ask`](#post-ask) | question de l'étudiant (JSON ou SSE) |
| GET | [`/quiz`](#get-quiz) | QCM vérifiés |
| GET | [`/flashcards`](#get-flashcards) | générer des flashcards |
| POST | [`/flashcards/save`](#post-flashcardssave) | enregistrer des flashcards pour un utilisateur |
| GET | [`/flashcards/due`](#get-flashcardsdue) | cartes à réviser |
| POST | [`/flashcards/{carte_id}/review`](#post-flashcardscarte_idreview) | noter une révision (SM-2) |
| GET | [`/flashcards/export`](#get-flashcardsexport) | deck Anki `.apkg` |
| GET | [`/resources`](#get-resources) | ressources complémentaires d'une slide |

## Conventions

### Identifiants

| Nom | Format | Exemple |
|---|---|---|
| `course_id` | `^[a-z0-9]+(?:_[a-z0-9]+)*$` (nom du fichier source sans extension) | `ml_regression_lineaire_fr` |
| `slide_id` | `<course_id>__s<NNN>` (numéro sur 3 chiffres au moins) | `ml_regression_lineaire_fr__s002` |

Le cours d'exemple `ml_regression_lineaire_fr` (2 slides, `schemas/exemples/exemple_cours.json`) est
toujours disponible. Un cours est cherché dans l'API, puis dans `data/processed/<id>/course.json`
(cours ingérés), puis parmi les exemples.

### Valeurs énumérées

| Paramètre | Valeurs | Défaut |
|---|---|---|
| `niveau` | `debutant`, `intermediaire`, `avance` | `intermediaire` |
| `langue` | `fr`, `en`, `ar`, `mixte` | selon la route |
| `niveau_bloom` | `memoriser`, `comprendre`, `appliquer`, `analyser` | — |

### En-têtes communs

| En-tête | Sens |
|---|---|
| `X-Temps-Reponse` | durée de traitement en secondes (toutes les routes ; pour un flux SSE, jusqu'à l'envoi des en-têtes) |
| `X-Quiz-Message` | `/quiz` : raison d'une liste vide (texte encodé en URL) |
| `X-Justifications` | `/resources` : origine des justifications (`llm`, `cache`, `simples`, `recherche`) |
| `Content-Disposition` | `/flashcards/export` : nom du fichier `.apkg` |

Ces en-têtes sont exposés au frontend par CORS. Origines autorisées : `localhost` et `127.0.0.1`, ports
3000, 5173, 8501 et 8765.

### Erreurs

Toutes les erreurs ont la forme FastAPI standard :

```json
{"detail": "Cours inconnu : cours_absent"}
```

| Code | Cas général |
|---|---|
| 404 | cours, slide, tâche de dépôt ou carte inconnus |
| 413 | fichier déposé de plus de 50 Mo |
| 415 | fichier déposé qui n'est ni un PDF ni un PPTX |
| 422 | paramètre invalide (niveau, langue, identifiant…) ou fichier vide, corrompu, protégé, sans slide ; `detail` est alors la liste des erreurs de validation |
| 503 | service local indisponible (voix Piper absente, flashcards en échec…) |
| 504 | le LLM local a dépassé `API_TIMEOUT_LLM` (400 s par défaut), ou la synthèse `TTS_TIMEOUT` (120 s) |

Les routes du quiz, des flashcards et de l'audio ne renvoient jamais de 500 brute : une erreur
inattendue devient `[]` + `X-Quiz-Message` (quiz) ou 503 avec `detail`, toujours avec les en-têtes CORS.

---

## GET /health

```powershell
curl.exe http://localhost:8000/health
```

```json
{"status": "ok"}
```

---

## POST /upload

Dépose un cours. Le fichier est contrôlé tout de suite, puis lu, cartographié et indexé **en tâche de
fond** (une ingestion à la fois). Réponse **202** avec une tâche à suivre sur
[`/upload/{tache}/statut`](#get-uploadtachestatut).

Corps `multipart/form-data` :

| Champ | Type | Obligatoire | Rôle |
|---|---|---|---|
| `fichier` | fichier `.pdf` ou `.pptx` | oui | le support de cours (50 Mo au plus) |
| `langue` | `fr`, `en`, `ar` ou `auto` | non | langue du cours ; absente ou `auto` : détectée |

```powershell
curl.exe -X POST http://localhost:8000/upload -F "fichier=@data/corpus/fr/ml/ml_recherche_lineaire_esprit_fr.pdf" -F "langue=fr"
```

Réponse `202` (`TacheDepot`) :

```json
{
  "tache": "3f2a9c1e…",
  "etat": "attente",
  "message": "",
  "nom_fichier": "ml_recherche_lineaire_esprit_fr.pdf",
  "course_id": "ml_recherche_lineaire_esprit_fr",
  "cours": null,
  "indexe": false,
  "avertissement": null,
  "durees": {},
  "enrichissement": null
}
```

Le fichier est enregistré dans `data/corpus/_local/<course_id>.<ext>`. Le mode d'ingestion dépend de
`API_INGESTION` (`rapide` par défaut, `texte` ou `complet`).

| Code | Cas |
|---|---|
| 202 | fichier accepté, tâche créée |
| 413 | plus de 50 Mo |
| 415 | extension autre que `.pdf` / `.pptx` |
| 422 | fichier vide (« est vide (0 octet) »), corrompu (« n'est pas un PDF lisible »), protégé par mot de passe ou sans slide ; champ `fichier` manquant |

## GET /upload/{tache}/statut

État d'un dépôt. Le frontend l'interroge toutes les 0,8 s.

```powershell
curl.exe http://localhost:8000/upload/3f2a9c1e…/statut
```

| `etat` | Étape |
|---|---|
| `attente` | une autre ingestion est en cours |
| `lecture` | H1 : texte, notes, rendu PNG, OCR |
| `carte` | H3 : concepts clés, résumé, carte du cours |
| `indexation` | B2 : indexation dans la base Qdrant de l'API |
| `pret` | terminé : `cours` contient le `Course` complet |
| `erreur` | `message` dit à quelle étape et pourquoi |

Réponse `200` à l'état `pret` (abrégée) :

```json
{
  "tache": "3f2a9c1e…",
  "etat": "pret",
  "message": "17 slides prêtes",
  "nom_fichier": "ml_recherche_lineaire_esprit_fr.pdf",
  "course_id": "ml_recherche_lineaire_esprit_fr",
  "cours": {"id": "ml_recherche_lineaire_esprit_fr", "titre": "…", "nombre_slides": 17, "slides": ["…"]},
  "indexe": true,
  "avertissement": null,
  "durees": {"lecture": 3.1, "carte": 0.4, "indexation": 21.7},
  "enrichissement": null
}
```

- `indexe: false` + `avertissement` : le cours est utilisable (explication, quiz, ressources), mais pas
  le Q&A sourcé (bge-m3 absent, ou `API_QA=bouchon`).
- Cours **scanné** avec `API_VLM=auto` : le cours est `pret` tout de suite (`message` se termine par
  « ; enrichissement des figures en cours ») et `enrichissement` suit le VLM (même format que
  [`/course/{id}/enrichissement`](#get-coursecourse_idenrichissement)).

| Code | Cas |
|---|---|
| 404 | tâche inconnue (l'API garde les dernières tâches en mémoire ; elles disparaissent au redémarrage) |

---

## GET /courses

Cours disponibles : cours d'exemple et cours ingérés dans `data/processed/`.

```powershell
curl.exe http://localhost:8000/courses
```

```json
[
  {"id": "ml_regression_lineaire_fr", "titre": "Régression linéaire", "format": "pdf", "langue": "fr", "nombre_slides": 2},
  {"id": "dl_self_attention_ntu_en", "titre": "…", "format": "pptx", "langue": "en", "nombre_slides": 41}
]
```

## GET /course/{course_id}

Le `Course` complet (schéma T0, voir [`schema.md`](schema.md)).

```powershell
curl.exe http://localhost:8000/course/ml_regression_lineaire_fr
```

```json
{
  "schema_version": "1.0",
  "id": "ml_regression_lineaire_fr",
  "titre": "Régression linéaire",
  "fichier_source": "data/corpus/ml_regression_lineaire_fr.pdf",
  "format": "pdf",
  "langue": "fr",
  "source_url": null,
  "nombre_slides": 2,
  "resume": "",
  "slides": [
    {
      "id": "ml_regression_lineaire_fr__s001",
      "course_id": "ml_regression_lineaire_fr",
      "numero": 1,
      "titre": "Régression linéaire",
      "texte": "Introduction à la régression linéaire simple.",
      "notes": "",
      "image_rendu": "slides/s001.png",
      "images": [],
      "description_figures": [],
      "formules_latex": [],
      "concepts": [],
      "ocr": false
    }
  ]
}
```

| Code | Cas |
|---|---|
| 404 | `Cours inconnu : <id>` |

## GET /course/{course_id}/enrichissement

Enrichissement VLM (H2 → H3 → réindexation) d'un cours **scanné** déposé, lancé en tâche de fond quand
`API_VLM=auto`.

```powershell
curl.exe http://localhost:8000/course/maths_matrices_scan_uiowa_en/enrichissement
```

```json
{"etat": "en_cours", "page": 3, "total": 8, "minutes_restantes": 10, "message": ""}
```

| `etat` | Sens |
|---|---|
| `aucun` | rien de lancé pour ce cours depuis le démarrage de l'API (réponse par défaut) |
| `attente` | dans la file du VLM ; `message` peut valoir « en attente du modèle local (LLM occupé) » |
| `en_cours` | page `page` / `total`, environ `minutes_restantes` (~2 min par page sur CPU) |
| `enrichi` | terminé ; le cours a été réécrit et réindexé, les caches vidés |
| `erreur` | `message` explique ; le cours reste utilisable, non enrichi |

| Code | Cas |
|---|---|
| 422 | `course_id` au mauvais format |

## GET /course/{course_id}/{chemin}

Fichier d'un cours ingéré, lu dans `data/processed/<course_id>/<chemin>` : rendu PNG des slides
(`slides/sNNN.png`, valeur de `Slide.image_rendu`) et images extraites.

```powershell
curl.exe -o s001.png http://localhost:8000/course/ml_recherche_lineaire_esprit_fr/slides/s001.png
```

Réponse : le fichier (`image/png`…).

| Code | Cas |
|---|---|
| 404 | fichier absent, chemin hors du dossier du cours, ou fichier `.json` (non servi) |
| 422 | `course_id` au mauvais format |

---

## GET /slide/{slide_id}/explain

Explication de la slide par l'Explainer (O2), relue par le Critic (O3) si `API_CRITIC=on`. Chaque
explication obtenue est gardée côté serveur (mémoire + `data/cache/explications/`) et réutilisée par
`/slide/{id}/audio`.

| Paramètre | Où | Type | Défaut | Rôle |
|---|---|---|---|---|
| `slide_id` | chemin | `<course_id>__sNNN` | — | slide à expliquer |
| `niveau` | requête | `debutant` / `intermediaire` / `avance` | `intermediaire` | niveau de l'explication |
| `langue` | requête | `fr` / `en` / `ar` / `mixte` | langue du cours | langue de la réponse |
| `stream` | requête | booléen | `false` | `1` / `true` : réponse en SSE |
| `Accept` | en-tête | — | — | contient `text/event-stream` : réponse en SSE |

```powershell
curl.exe "http://localhost:8000/slide/ml_regression_lineaire_fr__s002/explain?niveau=debutant&langue=fr"
```

Réponse JSON `200` (`ReponseTuteur`) :

```json
{
  "agent": "explainer",
  "reponse": "**Idée clé** : la fonction de coût $J(\\theta)$ mesure l'erreur… [Slide 2]\n\n**À retenir** : …",
  "sources": [
    {"course_id": "ml_regression_lineaire_fr", "numero": 2, "extrait": "On minimise l'erreur quadratique moyenne."}
  ],
  "score_fidelite": 0.9,
  "indisponible": false
}
```

- `score_fidelite` : score du Critic entre 0 et 1, `null` si `API_CRITIC=off`.
- `indisponible: true` : ce n'est pas une explication mais un **message de repli** (LLM absent ou trop
  lent) suivi du texte de la slide ; le frontend l'affiche comme un avertissement.

| Code | Cas (JSON) |
|---|---|
| 200 | explication, ou repli `indisponible: true` si le LLM est indisponible |
| 404 | cours ou slide inconnus |
| 422 | `slide_id`, `niveau` ou `langue` invalides |
| 504 | délai `API_TIMEOUT_LLM` dépassé |

En SSE, voir [Format SSE](#format-sse).

## GET /slide/{slide_id}/audio

Explication de la slide lue par **Piper TTS** en local (A7). Mêmes paramètres `niveau` et `langue` que
`/explain` (`mixte` → voix française).

1. La voix de la langue est vérifiée **avant** tout appel au LLM.
2. Texte lu : l'explication déjà obtenue par `/explain`, sinon générée par le graphe puis gardée.
3. Markdown et citations `[Slide N]` retirés, formules LaTeX lues simplement (« a sur b », « x au carré »…).
4. WAV mono 16 bits 22 050 Hz, mis en cache dans `data/audio_cache/`.

```powershell
curl.exe -o explication.wav "http://localhost:8000/slide/ml_regression_lineaire_fr__s001/audio?niveau=debutant&langue=fr"
```

Réponse `200` : `audio/wav` (en-tête `Cache-Control: private, max-age=3600`).

| Code | Cas |
|---|---|
| 404 | cours ou slide inconnus |
| 422 | `niveau` / `langue` invalides |
| 503 | voix absente (le `detail` donne la commande `python -m piper_tts.download_voices …`), `piper-tts` non installé, échec de Piper, explication indisponible (LLM absent), rien à lire |
| 504 | explication au-delà de `API_TIMEOUT_LLM`, synthèse au-delà de `TTS_TIMEOUT` |

Exemple de 503 :

```json
{"detail": "Voix Piper « ar_JO-kareem-medium » absente (ar_JO-kareem-medium.onnx introuvable dans …\\models\\piper). Installe-la avec : python -m piper_tts.download_voices --download-dir models/piper ar_JO-kareem-medium (voir api/README.md, …)."}
```

---

## POST /ask

Question de l'étudiant. Le **router** du graphe choisit l'agent : Q&A (B3, recherche hybride + reranker),
Explainer, Quiz ou Resources ; le champ `agent` de la réponse dit lequel a répondu.

Corps JSON (`AskRequest`, champs inconnus refusés) :

| Champ | Type | Défaut | Rôle |
|---|---|---|---|
| `course_id` | string | — | cours |
| `slide_courante` | entier ≥ 1 | — | slide affichée (contexte) |
| `question` | string non vide | — | la question |
| `niveau` | `debutant` / `intermediaire` / `avance` | `intermediaire` | niveau de la réponse |
| `langue` | `fr` / `en` / `ar` / `mixte` | `fr` | langue de la réponse |
| `historique` | liste de `{"role": "utilisateur" \| "tuteur", "contenu": "…"}` | `[]` | tours précédents, du plus ancien au plus récent (40 au plus) |

Paramètre `stream` et en-tête `Accept` : comme pour `/explain`.

```powershell
curl.exe -X POST http://localhost:8000/ask -H "Content-Type: application/json" `
  -d '{\"course_id\": \"ml_regression_lineaire_fr\", \"slide_courante\": 2, \"question\": \"Pourquoi divise-t-on par 2m ?\", \"niveau\": \"intermediaire\", \"langue\": \"fr\"}'
```

Réponse `200` (`ReponseTuteur`) :

```json
{
  "agent": "qa",
  "reponse": "On divise par 2m pour obtenir une moyenne sur les m exemples ; le 1/2 simplifie la dérivée. [Slide 2]",
  "sources": [{"course_id": "ml_regression_lineaire_fr", "numero": 2, "extrait": "…"}],
  "score_fidelite": null,
  "indisponible": false
}
```

- Hors du cours, le Q&A répond « L'information n'est pas dans le cours. », sans source.
- Q&A indisponible (bge-m3 / reranker absents, cours non indexé) : `200`, `agent: "qa"`,
  `indisponible: true`, réponse « Le Q&A n'est pas disponible : modèles RAG non installés ou cours non
  indexé. ». L'indisponibilité est mémorisée jusqu'au redémarrage de l'API.

| Code | Cas |
|---|---|
| 404 | cours ou slide inconnus |
| 422 | corps invalide (question vide, champ inconnu, historique > 40…) |
| 504 | délai `API_TIMEOUT_LLM` dépassé (JSON) |

## Format SSE

`/slide/{id}/explain` et `/ask` répondent en **Server-Sent Events** avec `?stream=1` ou un en-tête
`Accept` contenant `text/event-stream` (c'est ce qu'envoie le frontend). Sinon, réponse JSON.

```powershell
curl.exe -N -H "Accept: text/event-stream" "http://localhost:8000/slide/ml_regression_lineaire_fr__s002/explain?niveau=avance"
```

```
event: progression
data: {"etape": "debut", "message": "Demande reçue, préparation du contexte…"}

event: progression
data: {"etape": "generation", "message": "Le modèle local rédige la réponse…", "agent": "explainer"}

event: progression
data: {"etape": "verification", "message": "Le Critic vérifie la réponse sur les slides…"}

event: progression
data: {"etape": "correction", "message": "Réponse corrigée selon le Critic…", "iteration": 1, "score_fidelite": 0.4}

: ping

data: {"agent": "explainer", "reponse": "…", "sources": [ … ], "score_fidelite": 0.9, "indisponible": false}

data: [DONE]
```

| Élément | Quand |
|---|---|
| `event: progression` `debut` | toujours, en premier |
| `event: progression` `generation` | l'agent choisi (`agent`) rédige |
| `event: progression` `verification` | seulement avec `API_CRITIC=on` |
| `event: progression` `correction` | le Critic renvoie la réponse à l'agent (2 fois au plus) |
| `: ping` | commentaire SSE toutes les 15 s pendant une longue génération (garde la connexion ouverte) |
| `data: {…}` sans `event` | la réponse finale (`ReponseTuteur`), d'un seul bloc (pas de jeton par jeton) |
| `data: [DONE]` | fin du flux |
| `event: erreur` `{"statut": 504, "detail": "…"}` | délai dépassé : suivi du brouillon non vérifié (avec un avertissement) ou du texte de la slide |
| `event: erreur` `{"statut": 503, "detail": "…"}` | LLM indisponible : suivi de la réponse de secours (`indisponible: true`) |

Un cours ou une slide inconnus donnent 404, et une requête invalide 422, **avant** l'ouverture du flux.
En-têtes du flux : `Content-Type: text/event-stream`, `Cache-Control: no-cache`, `X-Accel-Buffering: no`.

---

## GET /quiz

QCM générés par l'agent Quiz (A2) et filtrés par le Critic (O3), sur une slide ou sur tout le cours.

| Paramètre | Type | Défaut | Rôle |
|---|---|---|---|
| `course_id` | string | — | cours |
| `slide` | entier ≥ 1 | tout le cours | slide visée |
| `n` | 1 à 10 | `3` | nombre de questions demandées |
| `niveau_bloom` | `memoriser` / `comprendre` / `appliquer` / `analyser` | varié | niveau de Bloom |
| `langue` | `fr` / `en` / `ar` / `mixte` | langue du cours | langue des questions |

```powershell
curl.exe "http://localhost:8000/quiz?course_id=ml_regression_lineaire_fr&slide=2&n=3&langue=fr"
```

Réponse `200` (`list[QCM]`) :

```json
[
  {
    "question": "Que mesure la fonction de coût $J(\\theta)$ ?",
    "choix": ["L'erreur quadratique moyenne", "Le nombre d'exemples", "La pente de la droite", "Le biais du modèle"],
    "bonne_reponse": 0,
    "explication": "Elle mesure l'écart moyen au carré entre prédictions et valeurs réelles.",
    "niveau_bloom": "comprendre",
    "source": {"course_id": "ml_regression_lineaire_fr", "numero": 2, "extrait": "On minimise l'erreur quadratique moyenne."}
  }
]
```

`choix` contient exactement 4 propositions ; `bonne_reponse` est l'index (0 à 3) de la bonne.

| Code | Cas |
|---|---|
| 200 + `[]` + `X-Quiz-Message` | LLM indisponible, aucun QCM validé par le Critic, ou erreur interne |
| 404 | cours ou slide inconnus |
| 422 | `n` hors 1..10, `slide` < 1, valeur énumérée invalide |
| 504 | délai `API_TIMEOUT_LLM` dépassé |

---

## GET /flashcards

Flashcards de l'agent Quiz (A2). Sans LLM, une carte « titre → texte » par slide.

| Paramètre | Type | Défaut | Rôle |
|---|---|---|---|
| `course_id` | string | — | cours |
| `slide` | entier ≥ 1 | tout le cours | slide visée |
| `n` | 1 à 10 | `5` | nombre de cartes |
| `langue` | `fr` / `en` / `ar` / `mixte` | langue du cours | langue des cartes |

```powershell
curl.exe "http://localhost:8000/flashcards?course_id=ml_regression_lineaire_fr&n=3"
```

```json
[
  {
    "recto": "Que minimise-t-on en régression linéaire ?",
    "verso": "L'erreur quadratique moyenne $J(\\theta)$.",
    "source": {"course_id": "ml_regression_lineaire_fr", "numero": 2, "extrait": "…"}
  }
]
```

| Code | Cas |
|---|---|
| 404 | cours ou slide inconnus |
| 422 | paramètre invalide |
| 503 | génération en échec (`detail` : « Flashcards indisponibles : erreur interne (…) ») |

## POST /flashcards/save

Enregistre des flashcards pour un utilisateur (base SQLite `SRS_DB_PATH`). Une carte déjà connue n'est
pas dupliquée.

```powershell
curl.exe -X POST http://localhost:8000/flashcards/save -H "Content-Type: application/json" `
  -d '{\"user\": \"etudiant\", \"flashcards\": [{\"recto\": \"Q\", \"verso\": \"R\", \"source\": {\"course_id\": \"ml_regression_lineaire_fr\", \"numero\": 2}}]}'
```

Corps : `user` (1 à 100 caractères, sans espace au début ni à la fin) et `flashcards` (liste non vide de
`Flashcard`). Réponse `200` (`list[CarteSRS]`) :

```json
[
  {
    "id": 1,
    "user": "etudiant",
    "course_id": "ml_regression_lineaire_fr",
    "recto": "Q",
    "verso": "R",
    "source": {"course_id": "ml_regression_lineaire_fr", "numero": 2, "extrait": ""},
    "etat": {"repetitions": 0, "intervalle": 0, "facilite": 2.5, "prochaine_revision": "2026-12-10"}
  }
]
```

| Code | Cas |
|---|---|
| 422 | corps invalide (`user` vide, liste vide…) |

## GET /flashcards/due

Cartes de l'utilisateur à réviser au plus tard à une date.

| Paramètre | Type | Défaut | Rôle |
|---|---|---|---|
| `user` | string (1 à 100) | — | utilisateur |
| `date` | `AAAA-MM-JJ` | aujourd'hui | date limite de révision |
| `course_id` | string | tous les cours | filtre |

```powershell
curl.exe "http://localhost:8000/flashcards/due?user=etudiant&course_id=ml_regression_lineaire_fr"
```

Réponse `200` : `list[CarteSRS]` (même format que ci-dessus), éventuellement vide.

## POST /flashcards/{carte_id}/review

Note une révision de 0 (oubli total) à 5 (parfait) et replanifie la carte selon **SM-2**.

```powershell
curl.exe -X POST http://localhost:8000/flashcards/1/review -H "Content-Type: application/json" `
  -d '{\"user\": \"etudiant\", \"qualite\": 4}'
```

Réponse `200` (`CarteSRS`) avec le nouvel `etat` :

```json
{"id": 1, "user": "etudiant", "course_id": "ml_regression_lineaire_fr", "recto": "Q", "verso": "R",
 "source": {"course_id": "ml_regression_lineaire_fr", "numero": 2, "extrait": ""},
 "etat": {"repetitions": 1, "intervalle": 1, "facilite": 2.5, "prochaine_revision": "2026-12-11"}}
```

| Code | Cas |
|---|---|
| 404 | carte inconnue pour cet utilisateur |
| 422 | `qualite` hors 0..5, `user` invalide |

## GET /flashcards/export

Télécharge le deck **Anki** (`.apkg`) des cartes enregistrées d'un utilisateur pour un cours.

| Paramètre | Type | Rôle |
|---|---|---|
| `course_id` | string | cours |
| `user` | string (1 à 100) | utilisateur |

```powershell
curl.exe -OJ "http://localhost:8000/flashcards/export?course_id=ml_regression_lineaire_fr&user=etudiant"
```

Réponse `200` : `application/apkg`, `Content-Disposition: attachment; filename="<course_id>.apkg"`.
Le fichier s'importe dans Anki par *Fichier → Importer*.

| Code | Cas |
|---|---|
| 404 | aucune carte enregistrée pour cet utilisateur et ce cours |
| 422 | paramètre manquant ou invalide |

---

## GET /resources

Ressources complémentaires d'une slide (A4), tirées du catalogue local `data/ressources/catalogue.json`
et de liens de recherche Wikipédia / YouTube construits localement : aucun appel réseau.

| Paramètre | Type | Défaut | Rôle |
|---|---|---|---|
| `slide_id` | `<course_id>__sNNN` | — | slide |
| `niveau` | `debutant` / `intermediaire` / `avance` | `intermediaire` | niveau visé |
| `langue` | `fr` / `en` / `ar` / `mixte` | `fr` | langue des ressources et justifications |

```powershell
curl.exe "http://localhost:8000/resources?slide_id=ml_regression_lineaire_fr__s002&niveau=intermediaire&langue=fr"
```

```json
[
  {
    "titre": "Algorithme du gradient (Wikipédia)",
    "url": "https://fr.wikipedia.org/wiki/Algorithme_du_gradient",
    "type": "article",
    "langue": "fr",
    "description": "",
    "justification": "Couvre : fonction de coût, optimisation."
  }
]
```

`type` : `video`, `article`, `cours`, `exercice`, `documentation` ou `recherche` (lien de recherche).

Réponse **immédiate** : justifications du LLM si elles sont en cache ou prêtes en
`API_RESSOURCES_ATTENTE` secondes (2 par défaut), sinon justifications simples (« Couvre : … »), et
celles du LLM servent aux appels suivants. L'en-tête `X-Justifications` indique l'origine : `llm`,
`cache`, `simples` ou `recherche`.

| Code | Cas |
|---|---|
| 404 | cours ou slide inconnus |
| 422 | `slide_id` absent ou au mauvais format, valeur énumérée invalide |
