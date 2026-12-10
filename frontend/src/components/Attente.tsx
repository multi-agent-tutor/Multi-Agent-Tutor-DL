// Indicateur de génération : le LLM local est lent (30 à 120 s), on montre le temps écoulé.
import { useEffect, useState, type ReactNode } from "react";
import { useLangue } from "../i18n";

/**
 * `debut` (Date.now() du lancement) : le compteur repart de là, même si l'indicateur est remonté
 * (requête partagée, retour sur une slide en cours de génération). `children` : détail affiché
 * sous le libellé (étapes de la génération).
 */
export function Attente({
  libelle,
  surAnnuler,
  debut,
  children,
}: {
  libelle?: string;
  surAnnuler?: () => void;
  debut?: number;
  children?: ReactNode;
}) {
  const { t } = useLangue();
  const ecoule = (depart: number) => Math.max(0, Math.floor((Date.now() - depart) / 1000));
  const [secondes, setSecondes] = useState(() => (debut ? ecoule(debut) : 0));
  useEffect(() => {
    const depart = debut ?? Date.now();
    setSecondes(ecoule(depart));
    const id = setInterval(() => setSecondes(ecoule(depart)), 1000);
    return () => clearInterval(id);
  }, [debut]);
  return (
    <div className="attente" role="status">
      <span className="attente-points" aria-hidden="true"><i /><i /><i /></span>
      <span>
        {libelle ?? t("reflechit")} <b className="attente-temps">{secondes} s</b>
        {secondes >= 15 && <small>{t("lent")}</small>}
        {children}
      </span>
      {surAnnuler && (
        <button type="button" className="bouton discret attente-annuler" onClick={surAnnuler}>
          {t("annuler")}
        </button>
      )}
    </div>
  );
}

export function Erreur({ message, surReessayer }: { message: string; surReessayer?: () => void }) {
  const { t } = useLangue();
  return (
    <div className="erreur" role="alert">
      <span>{message}</span>
      {surReessayer && (
        <button type="button" className="bouton" onClick={surReessayer}>
          {t("reessayer")}
        </button>
      )}
    </div>
  );
}
