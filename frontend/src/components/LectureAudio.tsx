// Bouton « Écouter » (A7) : explication lue par Piper TTS côté API (WAV, 100 % local).
// - 1er clic : préparation (GET /slide/{id}/audio, synthèse ou cache serveur), puis lecture ;
//   un clic pendant la préparation l'annule.
// - Ensuite : pause / reprise. Changer de slide, de niveau ou de langue arrête la lecture.
// - Le WAV obtenu est gardé en mémoire pour la session : une 2e écoute ne repasse pas par l'API.
import { useEffect, useRef, useState } from "react";
import { api, ErreurApi, estAnnulation } from "../api";
import { useLangue } from "../i18n";
import type { LangueUI, Niveau } from "../types";
import { Icone } from "./Icones";

type Etat = "repos" | "chargement" | "lecture" | "pause" | "erreur";

/** URL objet du WAV par (cours, slide, niveau, langue) : gardée pour toute la session. */
const audios = new Map<string, string>();

interface Props {
  courseId: string;
  numero: number;
  niveau: Niveau;
  langue: LangueUI;
  /** Explication prête (ni en cours, ni message de repli) : sinon le bouton est désactivé. */
  pret: boolean;
}

export function LectureAudio({ courseId, numero, niveau, langue, pret }: Props) {
  const { t } = useLangue();
  const [etat, setEtat] = useState<Etat>("repos");
  const [erreur, setErreur] = useState("");
  const lecteur = useRef<HTMLAudioElement | null>(null);
  const ctrl = useRef<AbortController | null>(null);
  const cle = `${courseId}|${numero}|${niveau}|${langue}`;

  // Changement de slide / niveau / langue (ou départ de la page) : tout arrêter.
  useEffect(() => {
    setEtat("repos");
    setErreur("");
    return () => {
      ctrl.current?.abort();
      ctrl.current = null;
      lecteur.current?.pause();
      lecteur.current = null;
    };
  }, [cle]);

  const jouer = (url: string) => {
    const audio = new Audio(url);
    audio.onended = () => setEtat("repos");
    audio.onpause = () => !audio.ended && setEtat("pause");
    audio.onplay = () => setEtat("lecture");
    lecteur.current = audio;
    audio.play().catch((e) => {
      setEtat("erreur");
      setErreur(String((e as Error).message || e));
    });
  };

  const surClic = async () => {
    if (etat === "lecture") return lecteur.current?.pause();
    if (etat === "pause" && lecteur.current) {
      void lecteur.current.play();
      return;
    }
    if (etat === "chargement") {
      ctrl.current?.abort();
      ctrl.current = null;
      return setEtat("repos");
    }
    const enMemoire = audios.get(cle);
    if (enMemoire) return jouer(enMemoire);
    const c = new AbortController();
    ctrl.current = c;
    setEtat("chargement");
    setErreur("");
    try {
      const wav = await api.audio(courseId, numero, niveau, langue, c.signal);
      if (c.signal.aborted) return;
      const url = URL.createObjectURL(wav);
      audios.set(cle, url);
      ctrl.current = null;
      jouer(url);
    } catch (e) {
      if (estAnnulation(e) || c.signal.aborted) return;
      setEtat("erreur");
      setErreur(e instanceof ErreurApi ? e.message : String(e));
    }
  };

  const libelle =
    etat === "chargement" ? t("audio-chargement") : etat === "lecture" ? t("audio-pause") : etat === "pause" ? t("audio-reprendre") : t("ecouter");
  const titre = !pret ? t("ecouter-attendre") : etat === "chargement" ? t("audio-annuler") : t("ecouter-titre");

  return (
    <>
      <button
        type="button"
        className="bouton"
        disabled={!pret}
        title={titre}
        aria-pressed={etat === "lecture"}
        aria-busy={etat === "chargement"}
        onClick={surClic}
      >
        {etat === "chargement" ? <span className="rond-attente" aria-hidden="true" /> : <Icone nom={etat === "lecture" ? "pause" : "son"} />}
        <span>{libelle}</span>
      </button>
      {etat === "erreur" && (
        <p className="erreur-audio" role="alert">
          {t("audio-erreur", { msg: erreur })}
        </p>
      )}
    </>
  );
}
