# Multi-Agent Tutor for Course Material

Tuteur multi-agent à la manière de NotebookLM : on dépose un cours **PPTX ou PDF** (même scanné) et on
obtient, slide par slide :

- une **explication pédagogique à 3 niveaux** (débutant, intermédiaire, avancé), relue par un agent Critic ;
- des **questions-réponses** sur le cours, avec citations cliquables `[Slide N]` ;
- des **QCM** et des **flashcards** à révision espacée (SM-2), exportables vers **Anki** ;
- des **ressources** complémentaires (articles, vidéos, cours) justifiées ;
- la **lecture audio** de l'explication ;
- une interface en **français, anglais et arabe** (mise en page RTL en arabe).

> **Règle d'équipe : aucune API externe, tout tourne en local.** LLM, VLM, embeddings, reranker, OCR et
> synthèse vocale s'exécutent sur la machine, sur CPU. Le réseau ne sert qu'une fois, à l'installation
> (paquets et modèles). À l'exécution, `agents/llm.py` force `HF_HUB_OFFLINE=1`, et le frontend n'appelle
> que l'API du projet (polices, KaTeX et images servies localement).

Guides détaillés : [utilisation (étudiant)](docs/utilisation.md) · [référence de l'API](docs/api.md) ·
[LLM local](docs/llm_local.md) · [schéma de données](docs/schema.md).

---

## Sommaire

1. [Architecture](#architecture)
2. [Équipe et répartition](#équipe-et-répartition)
3. [Installation sous Windows](#installation-sous-windows)
4. [Modèles locaux](#modèles-locaux)
5. [Configuration `.env`](#configuration-env)
6. [Lancement](#lancement)
7. [Temps mesurés sur CPU](#temps-mesurés-sur-cpu)
8. [Tests](#tests)
9. [Dépannage](#dépannage)
10. [Organisation Git](#organisation-git)

---

## Architecture

```
 PDF / PPTX
     │
     ▼
 ┌────────────────────────────────────────────────────────────────────────────┐
 │ ingestion/   H1 parse.py      texte, notes, tableaux, rendu PNG, OCR          │
 │              H2 vlm.py        figures + formules (Qwen2.5-VL local)           │
 │              H3 course_map.py concepts, résumé, graphe des prérequis          │
 └────────────────────────────────────────────────────────────────────────────┘
     │  data/processed/<course_id>/course.json  (schéma T0 : schemas/, docs/schema.md)
     ▼
 ┌────────────────────────────────────────────────────────────────────────────┐
 │ rag/         B1 store.py + search.py  Qdrant local, bge-m3 + BM25, fusion RRF │
 │              B2 index.py + rerank.py  1 slide = 1 chunk, bge-reranker-v2-m3   │
 └────────────────────────────────────────────────────────────────────────────┘
     │
     ▼
 ┌────────────────────────────────────────────────────────────────────────────┐
 │ agents/      O1 graph.py (LangGraph) : router → explainer | qa | quiz |       │
 │              resources, puis boucle Critic (O3, 2 corrections au plus)        │
 │              llm.py (A0) : Qwen2.5-3B GGUF via llama.cpp, sur CPU             │
 │              srs.py (A6) : SM-2 + SQLite + export Anki                        │
 └────────────────────────────────────────────────────────────────────────────┘
     │
     ▼
 ┌────────────────────────────────────────────────────────────────────────────┐
 │ api/         FastAPI : dépôt + ingestion en tâche de fond, SSE, TTS Piper     │
 └────────────────────────────────────────────────────────────────────────────┘
     │  http://localhost:8000
     ▼
 ┌────────────────────────────────────────────────────────────────────────────┐
 │ frontend/    React + Vite + TypeScript : Accueil, Dépôt, Cours, Quiz          │
 └────────────────────────────────────────────────────────────────────────────┘
        http://localhost:5173
```

| Dossier | Contenu |
|---|---|
| `schemas/`, `docs/schema.md` | contrat de données commun (modèles Pydantic `Course`, `Slide`, `Chunk`, `TutorState`…) |
| `ingestion/` | parsers PDF/PPTX, OCR, VLM, carte du cours ([README](ingestion/README.md)) |
| `rag/` | embeddings, Qdrant, recherche hybride, reranker ([README](rag/README.md)) |
| `agents/`, `prompts/` | graphe LangGraph et agents, prompts ([README](agents/README.md)) |
| `api/` | API FastAPI ([README](api/README.md), [référence](docs/api.md)) |
| `frontend/` | interface web ([README](frontend/README.md)) |
| `eval/` | jeu d'évaluation et benchmark avant/après ([résultats](eval/results.md)) |
| `tools/` | outils d'analyse (`slide_stats.py`) |
| `data/corpus/`, `data/corpus_extra/` | corpus de test |
| `docs/` | documentation, maquettes, charte, rapport de tests |

## Équipe et répartition

| Membre | Rôle | Tâches principales |
|---|---|---|
| **Ons** | schéma de données, agents pédagogiques, maquettes | T0 (`schemas/`), O1 graphe, O2 Explainer, O3 Critic, prompts, D2 maquettes, C1/C2 corpus et jeu d'évaluation, relecture des PR |
| **Both** | RAG et évaluation, charte graphique | B1 Qdrant + embeddings, B2 indexation + reranker, B3 agent Q&A, B4 benchmark, D1 charte, C1/C2 |
| **Ghayth** | ingestion et tests | H1 parse + OCR, H2 VLM, H3 carte du cours, T1 campagnes de tests manuels |
| **Ali** | LLM local, API, interface | A0 LLM local, A1/A3 API et branchement du graphe, A2 Quiz, A4 Resources, A5 frontend, A6 SM-2/Anki, A7 synthèse vocale, A8 documentation |
| **Ghofrane** | analyse et corpus complémentaire | G1 `tools/slide_stats.py`, G2 `data/corpus_extra/` |

Détail : [`docs/Repartition_Taches_Multi_Agent_Tutor_v2.pdf`](docs/Repartition_Taches_Multi_Agent_Tutor_v2.pdf).

---

## Installation sous Windows

Prérequis : **Python 3.12** (lanceur `py`), **Node.js 20 ou plus récent** (avec npm), Git, ~10 Go
d'espace disque pour les modèles. Toutes les commandes se lancent dans **PowerShell**, depuis la racine
du dépôt.

### 1. Environnement Python

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
```

### 2. Dépendances Python (CPU)

L'ordre compte : on installe d'abord **PyTorch CPU** (sinon `sentence-transformers` peut tirer une roue
plus lourde) et la **roue CPU précompilée de llama-cpp-python** (sinon pip tente de compiler du C++).

```powershell
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install llama-cpp-python --prefer-binary --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
pip install -r requirements.txt
```

`requirements.txt` installe aussi `piper-tts` (voix), `rapidocr_onnxruntime` (OCR sans logiciel système),
`qdrant-client`, `sentence-transformers`, `langgraph`, `fastapi`, `uvicorn`, `genanki` et `huggingface_hub`
(commande `hf`).

Facultatif :

- **Tesseract** (OCR plus précis sur le texte imprimé) : installeur UB-Mannheim, cocher « French » ;
  sinon RapidOCR est utilisé automatiquement.
- **LibreOffice** (ou PowerPoint) : rendu PNG des slides PPTX. Sans eux, un PPTX garde son texte, ses
  notes et ses images, mais pas l'image de la slide.

### 3. Frontend

```powershell
cd frontend
Copy-Item .env.example .env
npm install
cd ..
```

### 4. Configuration

```powershell
Copy-Item .env.example .env
```

Toutes les variables ont une valeur par défaut : le fichier `.env` est facultatif (voir
[Configuration](#configuration-env)).

---

## Modèles locaux

Tous les fichiers vont dans `models/` (ignoré par Git), sauf bge-m3 et le reranker, rangés dans le cache
Hugging Face de l'utilisateur. Le téléchargement n'a lieu **qu'une fois**.

| Modèle | Rôle | Tâche | Fichier(s) | Taille | Obligatoire |
|---|---|---|---|---|---|
| Qwen2.5-3B-Instruct Q4_K_M | LLM de tous les agents | A0 | `models/qwen2.5-3b-instruct-q4_k_m.gguf` | 2,1 Go | **oui** (sinon réponses de repli) |
| Qwen2.5-VL-3B-Instruct Q4_K_M + mmproj Q8_0 | description des figures et formules, cours scannés | H2 | `models/Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf` + `models/mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf` | 1,9 Go + 0,85 Go | non (`API_VLM=off`) |
| BAAI/bge-m3 | embeddings multilingues (1024 dim.) | B1 | cache Hugging Face | 2,3 Go | pour le Q&A |
| BAAI/bge-reranker-v2-m3 | reranker | B2 | cache Hugging Face | 2,3 Go | pour le Q&A |
| Voix Piper fr / en / ar | lecture audio | A7 | `models/piper/<voix>.onnx` + `.onnx.json` | 3 × 63 Mo | pour « Écouter » |

Dans le `.venv` activé :

```powershell
# LLM (A0)
hf download Qwen/Qwen2.5-3B-Instruct-GGUF qwen2.5-3b-instruct-q4_k_m.gguf --local-dir models

# VLM (H2) : modèle + projecteur d'images
hf download ggml-org/Qwen2.5-VL-3B-Instruct-GGUF Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf --local-dir models

# bge-m3 (B1) et bge-reranker-v2-m3 (B2) : seuls les fichiers utiles, dans le cache Hugging Face
python -c "from sentence_transformers import SentenceTransformer, CrossEncoder; SentenceTransformer('BAAI/bge-m3'); CrossEncoder('BAAI/bge-reranker-v2-m3')"

# Voix Piper (A7)
python -m piper_tts.download_voices --download-dir models/piper fr_FR-siwis-medium en_US-lessac-medium ar_JO-kareem-medium
```

> Pour bge-m3, préférer la commande `python -c …` à `hf download BAAI/bge-m3` : le dépôt Hugging Face
> contient aussi une version ONNX (2,3 Go de plus) que le projet n'utilise pas.

Vérifier le LLM :

```powershell
$env:PYTHONIOENCODING = "utf-8"
python -c "from agents import llm; print(llm.est_configure(), llm.modele()); print(llm.generer_texte('Tu es concis.', 'Dis bonjour.', max_tokens=20))"
```

Arborescence attendue :

```
models/
├── qwen2.5-3b-instruct-q4_k_m.gguf
├── Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf
├── mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf
└── piper/
    ├── fr_FR-siwis-medium.onnx   + fr_FR-siwis-medium.onnx.json
    ├── en_US-lessac-medium.onnx  + en_US-lessac-medium.onnx.json
    └── ar_JO-kareem-medium.onnx  + ar_JO-kareem-medium.onnx.json
```

Backend LLM de secours `transformers` (plus lourd, seulement si llama.cpp pose problème) : voir
[`docs/llm_local.md`](docs/llm_local.md#backend-optionnel-transformers).

---

## Configuration `.env`

Copier `.env.example` en `.env` à la racine. Les variables sont lues au démarrage de l'API : **redémarrer
uvicorn** après un changement. Les chemins relatifs partent de la racine du dépôt.

### LLM local (A0, `agents/llm.py`)

| Variable | Défaut | Rôle |
|---|---|---|
| `LLM_BACKEND` | `llamacpp` | `llamacpp`, `transformers` ou `fake` (réponses déterministes, tests) |
| `LLM_MODEL_PATH` | `models/qwen2.5-3b-instruct-q4_k_m.gguf` | fichier GGUF du backend `llamacpp` |
| `LLM_N_CTX` | `4096` | taille du contexte (prompt + réponse), en tokens |
| `LLM_N_THREADS` | vide = automatique | threads CPU de llama.cpp |
| `LLM_MODEL` | `Qwen/Qwen2.5-1.5B-Instruct` | modèle du backend `transformers` (cache local uniquement) |
| `LLM_TEMPERATURE` | `0.2` | température d'échantillonnage |
| `LLM_FAKE_REPONSE` | vide | backend `fake` : JSON (ou texte) renvoyé tel quel (tests) |

### API (A3, `api/`)

| Variable | Défaut | Rôle |
|---|---|---|
| `API_TIMEOUT_LLM` | `400` | délai max d'un tour du LLM, en secondes ; au-delà : 504 (JSON) ou `event: erreur` (SSE) |
| `API_CRITIC` | `on` | `on` : explication et Q&A relues par le Critic (O3) ; `off` : un seul appel LLM par réponse (démo sur CPU lent) |
| `API_QA` | `auto` | `auto` : vrai Q&A (B3) si possible, sinon message de repli ; `bouchon` : force le bouchon d'O1 |
| `API_INGESTION` | `rapide` | dépôt d'un cours : `rapide` (texte, rendu PNG, OCR, sans VLM), `texte` (texte seul, le plus rapide), `complet` (+ VLM H2 et carte H3 par LLM, lent) |
| `API_VLM` | `auto` | `auto` : enrichissement VLM en tâche de fond des cours **scannés** déposés ; `off` : jamais |
| `QDRANT_PATH` | `qdrant_storage` | base Qdrant locale du Q&A, aussi utilisée par le dépôt pour indexer |
| `API_RESSOURCES_ATTENTE` | `2` | `GET /resources` : attente max des justifications du LLM (s) avant de répondre avec les justifications simples |

### Synthèse vocale (A7, `api/tts.py`)

| Variable | Défaut | Rôle |
|---|---|---|
| `TTS_VOIX_DIR` | `models/piper` | dossier des voix (`<voix>.onnx` + `<voix>.onnx.json`) |
| `TTS_VOIX_FR` | vide = `fr_FR-siwis-medium` | autre voix Piper pour le français (nom sans `.onnx`) |
| `TTS_VOIX_EN` | vide = `en_US-lessac-medium` | idem, anglais |
| `TTS_VOIX_AR` | vide = `ar_JO-kareem-medium` | idem, arabe |
| `TTS_TIMEOUT` | `120` | délai max d'une synthèse, en secondes (504 au-delà) |

### Agents (A6, B3, O3)

| Variable | Défaut | Rôle |
|---|---|---|
| `SRS_DB_PATH` | `data/srs.db` | base SQLite de la révision espacée (flashcards) |
| `QA_SEUIL` | `0.01` | score minimal du reranker pour qu'un passage soit pris en compte par le Q&A |
| `CRITIC_SEUIL` | `0.7` | score de fidélité sous lequel le Critic renvoie la réponse à l'agent pour correction |

### Ingestion (H1/H2, `ingestion/`)

| Variable | Défaut | Rôle |
|---|---|---|
| `OCR_BACKEND` | `auto` | `auto` (Tesseract si installé, sinon RapidOCR), `tesseract`, `rapidocr` ou `aucun` |
| `VLM_BACKEND` | `llamacpp` | `llamacpp`, `transformers`, `fake` (tests) ou `aucun` |
| `VLM_MODEL_PATH` | `models/Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf` | modèle VLM GGUF |
| `VLM_MMPROJ_PATH` | `models/mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf` | projecteur d'images |
| `VLM_MODEL` | `Qwen/Qwen2.5-VL-3B-Instruct` | modèle du backend `transformers` |
| `VLM_N_CTX` | `4096` | contexte du VLM |
| `VLM_N_THREADS` | vide = automatique | threads CPU du VLM |
| `VLM_N_GPU_LAYERS` | `0` | couches sur GPU (`-1` = toutes, avec une roue llama-cpp CUDA) |
| `VLM_MAX_COTE` | `896` | plus grand côté de l'image envoyée au VLM, en px (`768` = plus rapide) |
| `VLM_FAKE_REPONSE` | vide | backend `fake` : réponse imposée (tests) |
| `TESSDATA_PREFIX` | dossier `tessdata` à côté de `tesseract.exe` | langues de Tesseract (variable de Tesseract) |

### Frontend (`frontend/.env`)

| Variable | Défaut | Rôle |
|---|---|---|
| `VITE_API_URL` | `http://localhost:8000` | URL de l'API |
| `VITE_COURS_PAR_DEFAUT` | `ml_regression_lineaire_fr` | cours ouvert par « Essayer la démo » (le cours d'exemple de l'API) |

`.env` recommandé pour une **démo sur un CPU modeste** :

```ini
API_CRITIC=off
API_VLM=off
API_INGESTION=rapide
```

---

## Lancement

### Règle d'or : Qdrant local = un seul processus

La base `qdrant_storage/` ne peut être ouverte que par **un seul processus à la fois**. L'API l'ouvre
pour le Q&A et pour indexer les cours déposés. Donc :

- **cours déposé par l'interface** (cas normal) : l'API ingère **et** indexe elle-même, rien d'autre à lancer ;
- **cours ingéré en ligne de commande** : lancer `python -m rag.index` **avant** l'API, ou après l'avoir
  arrêtée ; jamais pendant qu'elle tourne.

### A. Cas normal : tout passe par l'interface

Terminal 1, l'API (port 8000) :

```powershell
.venv\Scripts\activate
uvicorn api.main:app --reload
```

Terminal 2, le frontend (port 5173) :

```powershell
cd frontend
npm run dev
```

Ouvrir http://localhost:5173, cliquer sur **Déposer**, choisir un PDF/PPTX : l'API lit le fichier, construit
la carte du cours et l'indexe, puis le cours s'ouvre. Swagger de l'API : http://localhost:8000/docs.

### B. Préparer des cours à l'avance (ligne de commande)

API **arrêtée** :

```powershell
# 1. Ingestion H1 → H2 → H3 d'un cours (ou d'un dossier) → data/processed/<course_id>/
python -m ingestion data/corpus/en/dl/dl_self_attention_ntu_en.pptx

#    variantes plus rapides
python -m ingestion data/corpus/en/dl/dl_self_attention_ntu_en.pptx --sans-vlm    # sans H2
python -m ingestion data/corpus/en/dl/dl_self_attention_ntu_en.pptx --sans-llm    # H3 heuristique
python -m ingestion data/corpus/en/dl/dl_self_attention_ntu_en.pptx --texte-brut  # H1 texte seul

# 2. Indexation B2 dans qdrant_storage/ (bge-m3)
python -m rag.index data/processed/dl_self_attention_ntu_en/course.json
python -m rag.index                     # ou tous les cours de data/processed/

# 3. Puis l'API et le frontend (section A)
uvicorn api.main:app --reload
```

Les cours de `data/processed/` sont visibles par l'API sans redémarrage (`GET /courses`).

### Modes rapides pour une démo

| Réglage | Effet | Gain |
|---|---|---|
| `API_CRITIC=off` | explication et Q&A sans relecture par le Critic | ~2 min par explication au lieu de 3 à 5 min |
| `API_VLM=off` | pas d'enrichissement VLM après le dépôt d'un scan | libère le CPU (~2 min par page) |
| `API_INGESTION=texte` | dépôt sans rendu PNG ni OCR | dépôt quasi instantané, mais pas d'image de slide |
| `API_QA=bouchon` | Q&A bouchon, sans bge-m3 ni reranker | démarrage sans les modèles RAG |

Le quiz reste vérifié par le Critic dans tous les modes.

---

## Temps mesurés sur CPU

Machine de l'équipe, CPU seul, Qwen2.5-3B Q4_K_M. Sources : [`api/README.md`](api/README.md),
[`frontend/README.md`](frontend/README.md), [`ingestion/README.md`](ingestion/README.md),
[`eval/results.md`](eval/results.md), [`docs/rapport_t1.md`](docs/rapport_t1.md).

| Opération | Temps |
|---|---|
| Chargement du LLM (premier appel) | 5 à 15 s |
| Explication d'une slide, `API_CRITIC=off` | ~40 s à 2 min |
| Explication d'une slide, `API_CRITIC=on` | 3 à 5 min (~290 s Explainer + Critic) |
| Explication déjà générée (cache serveur ou navigateur) | ~1 s |
| Question-réponse (Q&A réel, `API_CRITIC=off`) | ~30 s |
| Question-réponse, benchmark B4 (hybride + reranker + Critic) | 105 s en moyenne, 200 s au p95 |
| 3 flashcards | ~27 s |
| `GET /resources` | ~2 s au premier appel, < 10 ms ensuite (cache) |
| Dépôt `rapide` : PDF texte de 32 slides | ~2 s (+ indexation bge-m3) |
| Dépôt `rapide` : PDF scanné de 8 slides (OCR) | ~18 s |
| Dépôt complet par l'interface (PDF de 17 slides, indexation comprise) | ~28 s |
| Enrichissement VLM | 60 à 70 s par slide de schéma, ~130 s par page manuscrite |
| Carte du cours H3 par LLM | ~10 s par slide |
| Synthèse vocale (~11 s d'audio) | ~2 s (~7 s au premier appel), < 10 ms depuis le cache |

Qualité du Q&A (B4, 24 questions) : context precision 0,80 → **0,88**, faithfulness 0,94 → **0,95**,
100 % de refus corrects hors cours ; détail dans [`eval/results.md`](eval/results.md).

---

## Tests

```powershell
# Backend : 470 tests, sans aucun modèle (LLM fake, HashEmbedder, Qdrant en mémoire, VLM simulé)
python -m pytest

# Un module
python -m pytest tests/test_api.py tests/test_api_depot.py -q

# Frontend : vérification TypeScript + build de production
cd frontend
npm run build
```

- Campagnes de tests manuels (T1) : [`docs/rapport_t1.md`](docs/rapport_t1.md), checklist
  [`docs/checklist_tests.md`](docs/checklist_tests.md).
- Benchmark du Q&A avant/après (B4) : [`eval/results.md`](eval/results.md) ; relancer avec
  `python -m eval.run_eval --limite 24` (ou `--factice --limite 8` sans modèle).

---

## Dépannage

| Symptôme | Cause | Solution |
|---|---|---|
| `npm run dev` s'arrête : *Port 5173 is already in use* | le port est fixé (`strictPort`), car c'est l'origine autorisée par CORS | fermer l'autre serveur : `Get-NetTCPConnection -LocalPort 5173 \| Select-Object OwningProcess` puis `Stop-Process -Id <pid>` ; ou ajouter l'origine dans `ORIGINES_FRONTEND` (`api/main.py`) |
| Explication = « Le modèle local est indisponible pour le moment. » + texte de la slide | fichier GGUF absent ou mal nommé, ou `llama-cpp-python` non installé | télécharger le LLM ([Modèles locaux](#modèles-locaux)), vérifier `LLM_MODEL_PATH`, redémarrer l'API |
| Q&A : « Le Q&A n'est pas disponible : modèles RAG non installés ou cours non indexé. » | bge-m3 / reranker absents, ou cours non indexé ; l'indisponibilité est mémorisée | télécharger bge-m3 et le reranker, (ré)indexer le cours, **redémarrer l'API** |
| Dépôt : « Cours prêt, mais pas indexé » | bge-m3 absent au moment du dépôt | explication, quiz et ressources marchent ; installer bge-m3, redémarrer l'API et redéposer le cours |
| Indexation en ligne de commande bloquée / erreur de verrou Qdrant | l'API tourne et tient déjà `qdrant_storage/` | arrêter l'API, lancer `python -m rag.index`, relancer l'API |
| « Écouter » : erreur 503 avec une commande `python -m piper_tts.download_voices …` | voix Piper de la langue absente de `models/piper/` | lancer la commande affichée (voir [Modèles locaux](#modèles-locaux)) ; pas besoin de redémarrer |
| « Écouter » : 503 « Explication indisponible » | le LLM n'a pas pu produire l'explication | régler d'abord le LLM (ligne 2) |
| Pas de son alors que la lecture démarre | sortie audio Windows, volume de l'onglet coupé, ou lecture bloquée par le navigateur | vérifier le périphérique de sortie et le mélangeur de volume, cliquer dans la page puis relancer « Écouter » ; tester le WAV seul : http://localhost:8000/slide/ml_regression_lineaire_fr__s001/audio |
| Explication en 504 / « délai dépassé » | CPU lent, LLM occupé par une autre requête (les appels sont sérialisés) | `API_CRITIC=off`, ou augmenter `API_TIMEOUT_LLM` |
| Frontend : « API injoignable (http://localhost:8000) » | API non lancée, ou `VITE_API_URL` différent | lancer `uvicorn api.main:app --reload`, vérifier `frontend/.env` |
| `.venv\Scripts\activate` refusé (exécution de scripts désactivée) | politique d'exécution PowerShell | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `pip install llama-cpp-python` compile et échoue (CMake, MSVC) | pip n'a pas trouvé la roue CPU | relancer avec `--prefer-binary --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu` |
| Vim s'ouvre pendant `git pull` (message de merge) | Git demande un message pour le commit de fusion | dans Vim : `Échap`, puis `:wq` et Entrée ; à l'avenir : `git pull --no-edit` |
| Caractères accentués illisibles dans la console | encodage de la console Windows | `$env:PYTHONIOENCODING = "utf-8"` |

---

## Organisation Git

- `main` : version stable (démos, tag v1.0), aucun push direct.
- `develop` : intégration, reçoit les Pull Requests.
- Une branche par membre : `ons`, `both`, `ghayth`, `ali`, `ghofrane`. Chacun ne modifie que les dossiers de ses tâches.
- Commits préfixés par l'ID de tâche : `[B2] ajout du reranker`.
- PR `<prénom>` → `develop`, relue par Ons (ou par Both pour le code d'Ons).
- Pour récupérer `develop` sans ouvrir d'éditeur : `git pull --no-edit origin develop`.
