// État de l'enrichissement VLM d'un cours scanné (api/depot.py) : le cours est utilisable tout de suite,
// le VLM local décrit ensuite figures et formules page par page (~2 min/page sur CPU). Pages Dépôt et Cours.
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { oublierCours } from "../explications";
import { useLangue } from "../i18n";
import type { Course, EnrichissementVLM } from "../types";
import { Icone } from "./Icones";

/** Intervalle d'interrogation de GET /course/{id}/enrichissement pendant l'enrichissement. */
const INTERVALLE_MS = 5000;

/**
 * Rien tant qu'aucun enrichissement n'est connu pour ce cours. Quand il se termine sous nos yeux,
 * les explications en cache du cours sont oubliées et `surEnrichi` reçoit le cours relu (figures).
 */
export function EtatEnrichissement({ courseId, surEnrichi }: { courseId: string; surEnrichi?: (c: Course) => void }) {
  const { t } = useLangue();
  const [etat, setEtat] = useState<EnrichissementVLM | null>(null);
  const suivi = useRef(false); // attente / en cours vu pendant ce montage
  const rappel = useRef(surEnrichi);
  rappel.current = surEnrichi;

  useEffect(() => {
    const ctrl = new AbortController();
    let minuteur = 0;
    suivi.current = false;
    setEtat(null);
    const interroger = async () => {
      try {
        const e = await api.enrichissement(courseId, ctrl.signal);
        if (ctrl.signal.aborted) return;
        setEtat(e);
        if (e.etat === "attente" || e.etat === "en_cours") {
          suivi.current = true;
          minuteur = window.setTimeout(interroger, INTERVALLE_MS);
        } else if (e.etat === "enrichi" && suivi.current) {
          oublierCours(courseId);
          rappel.current?.(await api.cours(courseId));
        }
      } catch {
        if (!ctrl.signal.aborted) minuteur = window.setTimeout(interroger, INTERVALLE_MS * 2); // API redémarrée…
      }
    };
    interroger();
    return () => {
      ctrl.abort();
      clearTimeout(minuteur);
    };
  }, [courseId]);

  if (!etat || etat.etat === "aucun" || (etat.etat === "enrichi" && !suivi.current)) return null;
  const texte =
    etat.etat === "attente"
      ? t("vlm-attente")
      : etat.etat === "en_cours"
        ? t("vlm-en-cours", { n: Math.max(1, etat.page), total: etat.total, min: etat.minutes_restantes ?? "?" })
        : etat.etat === "enrichi"
          ? t("vlm-enrichi")
          : t("vlm-erreur", { m: etat.message });
  return (
    <p className={`etat-vlm ${etat.etat}`} role="status" aria-live="polite">
      {etat.etat === "erreur" ? <Icone nom="alerte" /> : <span className="pastille-vlm" aria-hidden="true" />}
      <span>{texte}</span>
    </p>
  );
}
