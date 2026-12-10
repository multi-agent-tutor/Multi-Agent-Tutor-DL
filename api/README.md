# api/

Responsable : Ali — tâches A1, A3, A7 (voir la répartition des tâches).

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
| GET | `/resources?slide_id=` | `list[Ressource]` |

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
- `/resources`, `/flashcards*` : inchangés.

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

Les explications vérifiées par le Critic sont gardées dans `data/cache/explications/` (par slide,
niveau et langue ; `API_CACHE_EXPLICATIONS=0` pour désactiver) et resservies aussitôt. Avant une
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
explication, quiz et ressources marchent, pas le Q&A sourcé. Le premier dépôt avec bge-m3 absent
mais internet disponible déclenche son téléchargement (~2,3 Go, une seule fois).

`API_INGESTION` (`.env`) : `rapide` (défaut), `texte` (texte seul) ou `complet` (`ingestion.ingest` :
+ VLM H2 et H3 par LLM, plusieurs minutes). Temps mesurés sur CPU en mode `rapide` : PDF texte de
32 slides ≈ 2 s ; PDF scanné de 8 slides (OCR) ≈ 18 s ; indexation : selon bge-m3.
