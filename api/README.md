# api/

Responsable : Ali — tâches A1, A3, A7 (voir la répartition des tâches).

Voir aussi : [A7 — Lecture audio](#a7--lecture-audio-locale-piper-tts-apittspy) et [`GET /resources` rapide](#get-resources-rapide-t1-27-apiressourcespy).

## A1 — API factice

Routes (données factices tirées de `schemas/exemples/exemple_cours.json`) :

| Méthode | Route | Réponse |
|---|---|---|
| POST | `/upload` (champ `fichier`, PDF/PPTX ; champ `langue` optionnel) | 202 `TacheDepot` (voir « Dépôt d'un cours ») |
| GET | `/upload/{tache}/statut` | `TacheDepot` |
| GET | `/courses` | `list[CoursResume]` (exemple + cours ingérés) |
| GET | `/course/{id}` | `Course` (API, `data/processed/<id>/course.json` ou exemple) |
| GET | `/course/{id}/{chemin}` | fichier du cours ingéré (rendu PNG `slides/sNNN.png`) |
| GET | `/slide/{id}/explain?niveau=debutant\|intermediaire\|avance` | `AgentResponse` |
| POST | `/ask` (body : `course_id`, `slide_courante`, `question`, `niveau`, `langue`) | `AgentResponse` avec sources `[Slide N]` |
| GET | `/quiz?course_id=&slide=` | `list[QCM]` |
| GET | `/slide/{id}/audio?niveau=&langue=` | WAV de l'explication lue par Piper (A7) |
| GET | `/resources?slide_id=&niveau=&langue=` | `list[Ressource]` (réponse immédiate, T1 #27) |

Les types viennent de `schemas/models.py` ; `QCM`, `Ressource` et `AskRequest`, absents du
contrat commun, sont définis dans `api/models.py`. CORS est ouvert aux origines locales du
frontend (ports 3000, 5173, 8501, 8765).

### Lancer

```bash
pip install -r requirements.txt
uvicorn api.main:app --reload
```

Puis ouvrir http://localhost:8000/docs.

### Tester

```bash
pytest tests/test_api.py tests/test_api_graphe.py
```

## A3 — Branchement du graphe multi-agent (`api/graphe.py`)

Le graphe O1 est construit une seule fois (`api.graphe.graphe()`, au premier appel) :

```python
construire_graphe({"expliquer": explainer_agent, "quiz": quiz_verifie_agent,
                   "ressources": resources_agent, "question": <qa>}, critic=critic_agent)
```

- `question` : `AgentQA(RechercheReranked(RechercheHybride(store), BgeReranker()))` si `agents/qa.py` (B3)
  existe et `API_QA=auto` (index Qdrant : `QDRANT_PATH`, `qdrant_storage` par défaut), enveloppé dans
  `AgentQAProtege` ; sinon le bouchon d'O1 (voir `API_QA` ci-dessous).
- `GET /slide/{id}/explain?niveau=&langue=` : intention `expliquer` imposée → Explainer (O2) ⇄ Critic (O3).
- `POST /ask` (body : `course_id`, `slide_courante`, `question`, `niveau`, `langue`, `historique` optionnel,
  liste de `{"role": "utilisateur" | "tuteur", "contenu": "…"}`, 40 messages au plus, envoyée par la page Cours) :
  le router du graphe choisit l'agent ; `agent` de la réponse = nœud utilisé (`qa`, `explainer`, `quiz`, `resources`).
- `GET /quiz` : QCM de l'agent Quiz (A2) filtrés par `verifier_qcm` du Critic (O3).
- `/flashcards*` : inchangés ; `/resources` : voir « `GET /resources` rapide » plus bas.

### `API_CRITIC` (`.env`)

| Valeur | Graphe | Usage |
|---|---|---|
| `on` (défaut) | `construire_graphe(..., critic=critic_agent)` : explication et Q&A relues par le Critic (O3), corrigées 2 fois au plus | qualité, machine rapide |
| `off` | `construire_graphe(...)` sans Critic : réponse livrée sans vérification, `score_fidelite` à `null`, pas d'étape SSE `verification` | démo sur CPU lent |

Lue à la construction du graphe (premier appel) : redémarrer l'API après l'avoir changée. Le quiz reste
vérifié par `verifier_qcm` dans les deux modes.

### `API_QA` (`.env`)

| Valeur | Agent `question` | Usage |
|---|---|---|
| `auto` (défaut) | vrai Q&A (B3) si `agents/qa.py` existe, sinon bouchon d'O1 | normal |
| `bouchon` | bouchon d'O1, même si `agents/qa.py` existe | tests, démo sans modèles RAG |

En mode `auto`, le Q&A charge bge-m3, le reranker et l'index Qdrant au premier appel. Si sa construction
ou un appel échoue (`OSError` modèle non téléchargé, `ImportError`, index vide ou absent…), l'erreur est
journalisée et `/ask` répond quand même (200, `agent: "qa"`) : « Le Q&A n'est pas disponible : modèles RAG
non installés ou cours non indexé. », avec la slide courante en source. L'indisponibilité est mémorisée :
les requêtes suivantes ne retentent pas le chargement. Après avoir téléchargé les modèles ou indexé le
cours, redémarrer l'API. Lue à la construction du graphe (premier appel).

### PC de 6 Go de RAM (O5) : `API_RAG`, `LLM_MLOCK`, cache des explications

bge-m3 et le reranker en float32 (environ 4,4 Go) plus le LLM ne tiennent pas dans 6 Go : Windows
pousse alors le modèle sur le disque et une explication dépasse 10 minutes. Réglages pour un tel PC
(`.env`) :

```
LLM_MODEL_PATH=models/qwen2.5-1.5b-instruct-q4_k_m.gguf
LLM_MLOCK=1          # modèle verrouillé en RAM : 1,3 -> 3,4 tokens/s mesurés
API_RAG=leger        # Q&A sans bge-m3 ni reranker : hachage + mots-clés pondérés, index en mémoire
API_TIMEOUT_LLM=900
```

Les explications sont gardées dans `data/cache/explications/` (`api/explications.py`, par slide,
niveau et langue) ; celles vérifiées par le Critic sont resservies aussitôt par `/explain`. Avant une
démo, les pré-générer avec l'API lancée :

```
python -m tools.prechauffer_explications ml_gradient_stochastique_esprit_fr --slides 1-8
```

### Streaming SSE (`/slide/{id}/explain`, `/ask`)

Avec `?stream=1` ou `Accept: text/event-stream` (envoyé par le frontend), format lu par `lireReponseAgent`
(`frontend/src/api.ts`) ; sans, réponse JSON `AgentResponse` comme avant.

```
event: progression
data: {"etape": "debut", "message": "Demande reçue, préparation du contexte…"}

event: progression
data: {"etape": "generation", "message": "…", "agent": "explainer"}

event: progression
data: {"etape": "verification", "message": "Le Critic vérifie la réponse sur les slides…"}   (API_CRITIC=on)

event: progression                          (si le Critic renvoie la réponse à l'agent)
data: {"etape": "correction", "iteration": 1, "score_fidelite": 0.4, "message": "…"}

: ping                                      (toutes les 15 s pendant une longue génération)

data: {"agent": "explainer", "reponse": "…", "sources": […], "score_fidelite": 0.9}

data: [DONE]
```

Les événements `progression` n'ont ni `token` ni `reponse` : le frontend les ignore pour le texte affiché.
Les agents produisent du JSON structuré : il n'y a pas de streaming jeton par jeton.

### Erreurs

| Cas | JSON | SSE |
|---|---|---|
| cours / slide inconnu | 404 | 404 (avant l'ouverture du flux) |
| requête invalide | 422 | 422 |
| LLM au-delà de `API_TIMEOUT_LLM` (`.env`, 400 s par défaut) | 504 | `event: erreur` `{"statut": 504}` puis réponse de secours |
| `LLMIndisponible` remontée jusqu'à l'API | 200, réponse de secours (texte de la slide, cité) | `event: erreur` `{"statut": 503}` puis réponse de secours |

Une génération abandonnée par timeout se termine en arrière-plan (llama.cpp ne s'interrompt pas) ;
`agents/llm.py` sérialise les appels, la requête suivante attend donc la fin de la précédente.
Chaque requête est loguée (logger `api`) avec son temps de réponse, aussi renvoyé dans l'en-tête `X-Temps-Reponse`.
CORS : ports 3000, 5173, 8501 et 8765 (page `depot.html`).

`/quiz` et `/flashcards` ne renvoient jamais de 500 brute (#32) : une dépendance du RAG absente donne la
recherche locale ; une erreur inattendue donne `[]` + `X-Quiz-Message` (quiz) ou 503 avec `detail`
(flashcards), avec les en-têtes CORS, donc lisibles par le frontend.

## Dépôt d'un cours (`POST /upload`, `api/depot.py`)

1. **Contrôle immédiat** : 415 si ce n'est ni un PDF ni un PPTX, 413 au-delà de 50 Mo, 422 si le fichier
   est vide, corrompu, protégé par mot de passe ou sans slide (#30).
2. Le fichier est enregistré dans `data/corpus/_local/<course_id>.<ext>` (ignoré par Git), le `course_id`
   étant dérivé du nom du fichier (règle de H1). L'API répond **202** avec une tâche.
3. **En tâche de fond** (une ingestion à la fois), suivie par `GET /upload/{tache}/statut` :

| `etat` | Étape | Code |
|---|---|---|
| `attente` | une autre ingestion est en cours | — |
| `lecture` | H1 : texte, notes, rendu PNG, OCR → `data/processed/<id>/course.json` | `ingestion.parse_course` |
| `carte` | H3 heuristique : concepts clés, résumé, carte du cours | `ingestion.build_course_map` |
| `indexation` | B2 : chunks dans la base Qdrant **de l'API** | `rag.index.indexer_cours` |
| `pret` | `cours` rempli ; utilisable par toutes les routes, sans redémarrer | — |
| `erreur` | `message` dit à quelle étape et pourquoi | — |

Qdrant local ne s'ouvre que dans un seul processus : l'API indexe donc avec le `VectorStore` de son
agent Q&A (`api.graphe.indexer_cours_depose`), jamais `python -m rag.index` à côté. Après une indexation
réussie, un Q&A marqué indisponible (index vide) est réactivé. Si bge-m3 n'est pas installé (ou
`API_QA=bouchon`), le cours est quand même `pret`, avec `indexe=false` et un `avertissement` :
explication, quiz et ressources marchent, pas le Q&A sourcé.

**L'API ne télécharge jamais bge-m3 ni le reranker**, même avec internet : `agents/llm.py`, importé
par `api/main.py` avant `huggingface_hub`, force `HF_HUB_OFFLINE=1`, et tout chargement absent du cache
échoue (`LocalEntryNotFoundError`, vérifié dans le processus de l'API). Les télécharger **avant** de lancer
l'API (une seule fois, ~2,3 Go chacun, dans le cache Hugging Face ; commande du
[README](../README.md#modèles-locaux)) :

```powershell
python -c "from sentence_transformers import SentenceTransformer, CrossEncoder; SentenceTransformer('BAAI/bge-m3'); CrossEncoder('BAAI/bge-reranker-v2-m3')"
```

Puis redémarrer l'API et redéposer les cours déposés sans index.

`API_INGESTION` (`.env`) : `rapide` (défaut), `texte` (texte seul) ou `complet` (`ingestion.ingest` :
+ VLM H2 et H3 par LLM, plusieurs minutes). Temps mesurés sur CPU en mode `rapide` : PDF texte de
32 slides ≈ 2 s ; PDF scanné de 8 slides (OCR) ≈ 18 s ; indexation : selon bge-m3 (déjà téléchargé).

### Enrichissement VLM des cours scannés (`API_VLM`)

Sur un PDF scanné (manuscrit), l'OCR de H1 est écarté et seul le VLM (H2) peut décrire les slides.
Si `ingestion.vlm.est_scanne(course)` est vrai après l'ingestion rapide, le cours passe **quand même
`pret` tout de suite** (`message` : « … ; enrichissement des figures en cours »), puis en tâche de fond
(consigne de Ghayth et Both) :

```python
course = enrich_with_vlm(course)                       # H2 : figures + formules
course = build_course_map(course, utiliser_llm=False)  # H3 : concepts mis à jour
graphe.indexer_cours_depose(course)                    # B2 : réindexation sans doublon
```

puis `data/processed/<id>/course.json` est réécrit, et les caches du cours vidés (explications de
`/explain` et `/audio`, justifications de `/resources`). Jamais de nouveau `VectorStore` : la
réindexation passe par la base Qdrant de l'API (un seul processus).

- **Un seul enrichissement à la fois** (file d'attente), et **pas en même temps que le LLM local** :
  chaque page attend la fin des tours du graphe / quiz en cours, puis réserve le CPU
  (`api.graphe.exclusivite_llm`). Une explication demandée pendant l'enrichissement attend au plus
  une page (~2 min sur CPU) ; `/resources` répond alors avec les justifications simples.
- **Suivi** : champ `enrichissement` de `GET /upload/{tache}/statut`, et
  `GET /course/{id}/enrichissement` (pour la page Cours) :
  `{"etat": "en_cours", "page": 3, "total": 8, "minutes_restantes": 10, "message": ""}`.
  `etat` : `attente` (file VLM) → `en_cours` (page n / total) → `enrichi` ; `aucun` si rien n'a été
  lancé pour ce cours depuis le démarrage de l'API.
- **Erreur VLM** (modèle GGUF absent, aucune page analysée, exception) : `etat: "erreur"` avec le
  message ; le cours reste `pret`, tel qu'ingéré (non enrichi), et utilisable.
- Les pages Dépôt et Cours affichent cet état (FR/EN/AR) et rechargent le cours une fois enrichi.

`API_VLM` (`.env`) : `auto` (défaut : seulement pour les cours scannés) ou `off`. Rien n'est lancé en
mode `API_INGESTION=complet` (H2 déjà fait) ni `texte` (pas d'OCR, donc jamais « scanné »). Modèle et
backend du VLM : variables `VLM_*` (`ingestion/README.md`).

## A7 — Lecture audio locale (Piper TTS, `api/tts.py`)

Règle d'équipe : aucune API externe. La synthèse vocale tourne en local avec
[Piper](https://github.com/OHF-Voice/piper1-gpl) (paquet `piper-tts`, onnxruntime sur CPU) ;
pas d'edge-tts ni de gTTS.

### Télécharger les voix (une seule fois)

Une voix par langue, deux fichiers chacune (`<voix>.onnx` + `<voix>.onnx.json`) dans `models/piper/`
(dossier `TTS_VOIX_DIR`, ignoré par Git comme tout `models/`) :

| Langue | Voix | Taille |
|---|---|---|
| fr | `fr_FR-siwis-medium` | ~63 Mo |
| en | `en_US-lessac-medium` | ~63 Mo |
| ar | `ar_JO-kareem-medium` | ~63 Mo |

```bash
pip install piper-tts
python -m piper_tts.download_voices --download-dir models/piper fr_FR-siwis-medium en_US-lessac-medium ar_JO-kareem-medium
```

Ou à la main depuis Hugging Face ([rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices),
[écouter les voix](https://rhasspy.github.io/piper-samples/)) : pour chaque voix, le `.onnx` **et** le `.onnx.json` :

- https://huggingface.co/rhasspy/piper-voices/tree/main/fr/fr_FR/siwis/medium
- https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium
- https://huggingface.co/rhasspy/piper-voices/tree/main/ar/ar_JO/kareem/medium

```bash
# exemple (curl), même schéma pour les deux autres voix
curl -L -o models/piper/fr_FR-siwis-medium.onnx      https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx
curl -L -o models/piper/fr_FR-siwis-medium.onnx.json https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx.json
```

Ensuite, plus aucun accès réseau. Variables (`.env`) : `TTS_VOIX_DIR` (défaut `models/piper`),
`TTS_VOIX_FR` / `TTS_VOIX_EN` / `TTS_VOIX_AR` (autre voix Piper, nom sans `.onnx`), `TTS_TIMEOUT`
(120 s par défaut).

### `GET /slide/{id}/audio?niveau=&langue=`

1. Voix de la langue (`langue`, sinon langue du cours ; `mixte` → voix française) vérifiée **d'abord** :
   absente → 503 avec la commande d'installation, sans lancer le LLM.
2. Texte : l'explication déjà obtenue par `/slide/{id}/explain` (cache serveur `api/explications.py`,
   en mémoire et dans `data/cache/explications/`), sinon générée par le graphe puis gardée. Les messages
   de repli (`indisponible`) ne sont jamais gardés ni lus.
3. Nettoyage (`tts.nettoyer_texte`) : Markdown retiré (titres, gras, listes, liens, code), citations
   `[Slide N]` retirées, formules LaTeX lues simplement dans la langue (`\frac{a}{b}` → « a sur b »,
   `x^2` → « x au carré », `\hat{y}_i` → « y chapeau i », `\sum_{i=1}^{m}` → « pour i égal 1 jusqu'à m,
   la somme de », lettres grecques…).
4. WAV (mono 16 bits, 22 050 Hz) en cache dans `data/audio_cache/` (ignoré par Git), nommé
   `<slide>__<niveau>__<langue>__<hash>.wav` (hash du texte lu et de la voix) : une explication
   modifiée donne un nouveau fichier.

| Cas | Réponse |
|---|---|
| cours / slide inconnu | 404 |
| niveau / langue invalide | 422 |
| voix absente, `piper-tts` non installé, échec de Piper, explication indisponible (LLM absent) | 503 + `detail` |
| explication au-delà de `API_TIMEOUT_LLM`, synthèse au-delà de `TTS_TIMEOUT` | 504 |

Mesures (CPU, voix `fr_FR-siwis-medium`) : ~11 s d'audio synthétisées en ~2 s (voix déjà chargée,
~7 s au premier appel avec le chargement) ; depuis le cache, < 10 ms.

Frontend : bouton « Écouter » sous l'explication (`frontend/src/components/LectureAudio.tsx`), actif
quand l'explication est prête : préparation (clic = annuler), lecture, pause / reprise, dans la langue
de l'interface (FR/EN/AR) ; le WAV est gardé en mémoire pour la session.

## `GET /resources` rapide (T1 #27, `api/ressources.py`)

Mesure avant correction (CPU, Qwen2.5-3B Q4) : cours + catalogue + sélection ≈ 10 ms ; justification
par le LLM ≈ 6 s de chargement du modèle + 25-30 s de génération, et plusieurs minutes si une
explication occupait déjà le LLM (`agents/llm.py` sérialise les appels). Désormais :

- catalogue `data/ressources/catalogue.json` lu une seule fois (redémarrer l'API après l'avoir modifié) ;
- justifications du LLM en cache par (slide, niveau, langue, ressources choisies) ;
- LLM occupé (tour du graphe ou quiz en cours) ou non configuré : réponse immédiate avec les
  justifications simples (« Couvre : … »), rien n'est mis en file d'attente sur le LLM ;
- LLM libre : justification lancée en tâche de fond, attendue au plus `API_RESSOURCES_ATTENTE`
  secondes (2 par défaut) par l'appel qui la lance ; sinon justifications simples tout de suite, et
  celles du LLM servent aux appels suivants (une seule justification par LLM à la fois).

En-tête `X-Justifications` : `llm` | `cache` | `simples` | `recherche`. Mesuré : ≈ 2 s au premier
appel (au lieu de ~30 s), puis < 10 ms depuis le cache.
