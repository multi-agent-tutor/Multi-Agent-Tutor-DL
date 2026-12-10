// Explications de l'Explainer (T1 #26) : une explication déjà obtenue n'est jamais regénérée.
// - Cache par (cours, slide, niveau, langue) dans sessionStorage : il survit au rechargement de la
//   page (doublé d'un cache en mémoire si le stockage est indisponible : mode privé, quota…).
// - Une requête identique déjà en cours est partagée au lieu d'être relancée : le LLM local
//   sérialise les appels et une génération abandonnée continue côté serveur.
import { api, lireReponseAgent } from "./api";
import type { AgentResponse, LangueUI, Niveau } from "./types";

const PREFIXE = "mat-expl:";
/**
 * Requêtes gardées en vie sans personne pour les afficher (navigation vers une autre slide) : leur
 * réponse remplira le cache. Au-delà, les plus anciennes sont abandonnées pour ne pas occuper les
 * connexions du navigateur (6 par origine en HTTP/1.1).
 */
const MAX_ORPHELINES = 2;

export interface Suivi {
  /** Texte reçu jusqu'ici (vide tant que le modèle n'a rien renvoyé). */
  texte: string;
  /** Étapes SSE reçues, dans l'ordre (debut, generation, verification, correction). */
  etapes: string[];
  /** Début de la requête (Date.now()), pour le compteur de secondes. */
  debut: number;
}

interface Requete {
  promesse: Promise<AgentResponse>;
  ctrl: AbortController;
  suivi: Suivi;
  ecouteurs: Set<(s: Suivi) => void>;
}

const memoire = new Map<string, AgentResponse>();
const enCours = new Map<string, Requete>();

export const cleExplication = (courseId: string, numero: number, niveau: Niveau, langue: LangueUI) =>
  `${courseId}|${numero}|${niveau}|${langue}`;

export function lireCache(cle: string): AgentResponse | null {
  const enMemoire = memoire.get(cle);
  if (enMemoire) return enMemoire;
  try {
    const brut = sessionStorage.getItem(PREFIXE + cle);
    if (!brut) return null;
    const reponse = JSON.parse(brut) as AgentResponse;
    if (typeof reponse?.reponse !== "string") return null;
    memoire.set(cle, reponse);
    return reponse;
  } catch {
    return null; // stockage bloqué ou valeur illisible
  }
}

function ecrireCache(cle: string, reponse: AgentResponse) {
  memoire.set(cle, reponse);
  try {
    sessionStorage.setItem(PREFIXE + cle, JSON.stringify(reponse));
  } catch {
    /* quota dépassé ou stockage bloqué : le cache en mémoire suffit pour la session */
  }
}

/** Oublier les explications d'un cours (son contenu a changé : enrichissement VLM des figures). */
export function oublierCours(courseId: string) {
  const debut = `${courseId}|`;
  for (const cle of [...memoire.keys()]) if (cle.startsWith(debut)) memoire.delete(cle);
  try {
    for (let i = sessionStorage.length - 1; i >= 0; i--) {
      const cle = sessionStorage.key(i);
      if (cle?.startsWith(PREFIXE + debut)) sessionStorage.removeItem(cle);
    }
  } catch {
    /* stockage bloqué : rien à oublier */
  }
}

function abandonnerOrphelines() {
  const orphelines = [...enCours.entries()].filter(([, r]) => r.ecouteurs.size === 0);
  for (const [cle, r] of orphelines.slice(0, Math.max(0, orphelines.length - MAX_ORPHELINES))) {
    r.ctrl.abort();
    enCours.delete(cle);
  }
}

function lancer(cle: string, courseId: string, numero: number, niveau: Niveau, langue: LangueUI): Requete {
  const ctrl = new AbortController();
  const etat: Omit<Requete, "promesse"> = {
    ctrl,
    suivi: { texte: "", etapes: [], debut: Date.now() },
    ecouteurs: new Set(),
  };
  const maj = (partiel: Partial<Suivi>) => {
    etat.suivi = { ...etat.suivi, ...partiel };
    etat.ecouteurs.forEach((e) => e(etat.suivi));
  };
  const requete: Requete = Object.assign(etat, {
    promesse: (async () => {
      const res = await api.expliquer(courseId, numero, niveau, langue, ctrl.signal);
      const reponse = await lireReponseAgent(
        res,
        (texte) => maj({ texte }),
        ctrl.signal,
        (etape) => maj({ etapes: [...etat.suivi.etapes, etape] }),
      );
      // Un message de repli (LLM absent, délai dépassé) n'est pas une explication : pas de cache.
      if (!reponse.indisponible) ecrireCache(cle, reponse);
      return reponse;
    })().finally(() => {
      if (enCours.get(cle) === requete) enCours.delete(cle);
    }),
  });
  requete.promesse.catch(() => {}); // requête orpheline : l'erreur n'a personne à qui être montrée
  enCours.set(cle, requete);
  return requete;
}

/**
 * Suivre l'explication de (cours, slide, niveau, langue) : rejoint la requête identique en cours
 * ou en lance une. `ecouteur` reçoit tout de suite l'état courant, puis chaque changement.
 * - `arreter()` : ne plus suivre (la requête continue et remplira le cache) ;
 * - `annuler()` : abandonner la requête (bouton « Annuler »).
 */
export function suivreExplication(
  { courseId, numero, niveau, langue }: { courseId: string; numero: number; niveau: Niveau; langue: LangueUI },
  ecouteur: (s: Suivi) => void,
) {
  const cle = cleExplication(courseId, numero, niveau, langue);
  const requete = enCours.get(cle) ?? lancer(cle, courseId, numero, niveau, langue);
  requete.ecouteurs.add(ecouteur);
  ecouteur(requete.suivi);
  return {
    promesse: requete.promesse,
    arreter() {
      requete.ecouteurs.delete(ecouteur);
      abandonnerOrphelines();
    },
    annuler() {
      requete.ecouteurs.delete(ecouteur);
      requete.ctrl.abort();
      if (enCours.get(cle) === requete) enCours.delete(cle);
    },
  };
}
