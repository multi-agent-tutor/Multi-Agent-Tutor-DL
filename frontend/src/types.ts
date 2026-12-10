// Miroir TypeScript des modèles Pydantic (schemas/models.py et api/models.py).
// À garder aligné à la main : toute évolution du contrat passe par schemas/.

export type Langue = "fr" | "en" | "ar" | "mixte";
export type LangueUI = "fr" | "en" | "ar";
export type Niveau = "debutant" | "intermediaire" | "avance";
export type NiveauBloom = "memoriser" | "comprendre" | "appliquer" | "analyser";

export interface Slide {
  id: string;
  course_id: string;
  numero: number;
  titre: string;
  texte: string;
  notes: string;
  image_rendu: string | null;
  images: string[];
  description_figures: string[];
  formules_latex: string[];
  concepts: string[];
  ocr: boolean;
}

export interface Course {
  schema_version: string;
  id: string;
  titre: string;
  fichier_source: string;
  format: "pdf" | "pptx";
  langue: Langue;
  source_url: string | null;
  nombre_slides: number;
  resume: string;
  slides: Slide[];
}

export interface Source {
  course_id: string;
  numero: number;
  extrait: string;
}

/** Un tour de conversation (schemas/models.py : Message). */
export interface Message {
  role: "utilisateur" | "tuteur";
  contenu: string;
}

/** Nombre maximal de messages d'historique acceptés par POST /ask (api/models.py : MAX_HISTORIQUE). */
export const MAX_HISTORIQUE = 40;

/** Corps de POST /ask (api/models.py : AskRequest). */
export interface AskRequest {
  course_id: string;
  slide_courante: number;
  question: string;
  niveau?: Niveau;
  langue?: Langue;
  /** Tours précédents, du plus ancien au plus récent (sans la question en cours). */
  historique?: Message[];
}

export interface AgentResponse {
  agent: "explainer" | "qa" | "quiz" | "resources" | "critic";
  reponse: string;
  sources: Source[];
  score_fidelite: number | null;
  /**
   * `/explain` et `/ask` (api/models.py : ReponseTuteur) : message de repli (Q&A non disponible,
   * LLM absent ou trop lent), pas une réponse sourcée. Affiché comme un avertissement, sans
   * citation, et jamais mis en cache (T1 #28).
   */
  indisponible?: boolean;
}

/** Étapes de progression envoyées en SSE (`event: progression`, api/graphe.py : MESSAGES_ETAPES). */
export const ETAPES_GENERATION = ["debut", "generation", "verification", "correction"] as const;
export type EtapeGeneration = (typeof ETAPES_GENERATION)[number];

export interface QCM {
  question: string;
  choix: [string, string, string, string];
  bonne_reponse: number;
  explication: string;
  niveau_bloom: NiveauBloom;
  source: Source;
}

export interface Flashcard {
  recto: string;
  verso: string;
  source: Source;
}

export interface EtatSM2 {
  repetitions: number;
  intervalle: number;
  facilite: number;
  prochaine_revision: string; // date ISO AAAA-MM-JJ
}

export interface CarteSRS {
  id: number;
  user: string;
  course_id: string;
  recto: string;
  verso: string;
  source: Source;
  etat: EtatSM2;
}

export interface Ressource {
  titre: string;
  url: string;
  type: "video" | "article" | "cours" | "exercice" | "documentation" | "recherche";
  langue: Langue;
  description: string;
  justification: string;
}

/** Identifiant de slide : « <course_id>__s<NNN> » (schemas.models.slide_id). */
/** Étapes d'un dépôt côté API (`api/depot.py`). */
export type EtatDepot = "attente" | "lecture" | "carte" | "indexation" | "pret" | "erreur";

/** Réponse de POST /upload (202) et de GET /upload/{tache}/statut. */
export interface TacheDepot {
  tache: string;
  etat: EtatDepot;
  message: string;
  nom_fichier: string;
  course_id: string;
  /** Rempli à l'état « pret ». */
  cours: Course | null;
  /** false + avertissement : cours utilisable, mais sans Q&A sourcé (bge-m3 absent…). */
  indexe: boolean;
  avertissement: string | null;
  durees: Record<string, number>;
  /** Enrichissement VLM en tâche de fond (cours scanné), sinon null. */
  enrichissement: EnrichissementVLM | null;
}

/** Enrichissement VLM d'un cours scanné, après qu'il est prêt (`api/depot.py`). */
export type EtatEnrichissement = "aucun" | "attente" | "en_cours" | "enrichi" | "erreur";

/** GET /course/{id}/enrichissement (et champ `enrichissement` du statut d'un dépôt). */
export interface EnrichissementVLM {
  etat: EtatEnrichissement;
  /** Page en cours d'analyse (1..total), ~2 min par page sur CPU. */
  page: number;
  total: number;
  minutes_restantes: number | null;
  message: string;
}

export const slideId = (courseId: string, numero: number) =>
  `${courseId}__s${String(numero).padStart(3, "0")}`;
