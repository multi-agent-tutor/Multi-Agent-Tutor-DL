// Texte d'un agent : formules LaTeX (KaTeX, installé en local), **gras** / *italique* Markdown et
// citations [Slide N] cliquables. KaTeX (~270 Ko + sa feuille de style) est chargé à la première
// formule affichée, dans un morceau séparé du bundle (T1 #25).
import { Fragment, useEffect, useState, type ReactNode } from "react";

type Katex = (typeof import("katex"))["default"];

let katexCharge: Katex | null = null;
let chargementKatex: Promise<Katex> | null = null;

/** Charger KaTeX et ses polices (servis par Vite, aucun CDN) ; une seule fois par session. */
export function chargerKatex(): Promise<Katex> {
  chargementKatex ??= Promise.all([import("katex"), import("katex/dist/katex.min.css")])
    .then(([m]) => (katexCharge = m.default))
    .catch((e) => {
      chargementKatex = null; // réessayer à la prochaine formule
      throw e;
    });
  return chargementKatex;
}

function useKatex(): Katex | null {
  const [katex, setKatex] = useState<Katex | null>(katexCharge);
  useEffect(() => {
    if (katex) return;
    let actif = true;
    chargerKatex()
      .then((k) => actif && setKatex(k))
      .catch(() => {});
    return () => {
      actif = false;
    };
  }, [katex]);
  return katex;
}

const CITATION = String.raw`\[(?:Slides?|Diapo(?:sitive)?s?|شريحة)\s*([\d\s,–-]+)\]`;

// $$…$$, \[…\], $…$, \(…\), [Slide N] / [Slides N, M] / [Slide N-M], **gras** / __gras__, *italique*.
// Les formules passent en premier : un « * » ou un « _ » à l'intérieur reste du LaTeX.
const MOTIF = new RegExp(
  [
    String.raw`\$\$([\s\S]+?)\$\$`,
    String.raw`\\\[([\s\S]+?)\\\]`,
    String.raw`\$([^$\n]+?)\$`,
    String.raw`\\\(([\s\S]+?)\\\)`,
    CITATION,
    String.raw`\*\*(?=\S)([^\n]+?)(?<=\S)\*\*`,
    String.raw`(?<![\w_])__(?=\S)([^\n]+?)(?<=\S)__(?![\w_])`,
    String.raw`(?<![\w*\\])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*\\])\*(?![\w*])`,
  ].join("|"),
  "gi",
);

/** Retirer les citations [Slide N] d'un texte (message de repli, qui ne vient pas du cours). */
export const sansCitations = (texte: string) => texte.replace(new RegExp(String.raw`[ \t]*${CITATION}`, "gi"), "");

/** Retirer un titre Markdown en début de ligne (« ### Exemple ») ; renvoie null si ce n'en est pas un. */
const titreMarkdown = (ligne: string) => ligne.match(/^\s*#{1,6}\s+(.+?)\s*#*\s*$/)?.[1] ?? null;

export function Formule({ latex, bloc = false }: { latex: string; bloc?: boolean }) {
  const katex = useKatex();
  if (!katex)
    return (
      <code className={bloc ? "formule-brute katex-bloc" : "formule-brute"} dir="ltr">
        {latex}
      </code>
    );
  const html = katex.renderToString(latex, { displayMode: bloc, throwOnError: false, output: "htmlAndMathml" });
  return <span className={bloc ? "katex-bloc" : undefined} dangerouslySetInnerHTML={{ __html: html }} />;
}

/** Numéros cités dans « 3, 5 » ou « 3-5 ». */
export function numerosCites(liste: string): number[] {
  const numeros: number[] = [];
  for (const morceau of liste.split(",")) {
    const [a, b] = morceau.split(/[–-]/).map((x) => parseInt(x.trim(), 10));
    if (Number.isNaN(a)) continue;
    if (!Number.isNaN(b) && b >= a && b - a < 50) for (let n = a; n <= b; n++) numeros.push(n);
    else numeros.push(a);
  }
  return numeros;
}

export function Citation({ numero, surCitation }: { numero: number; surCitation?: (n: number) => void }) {
  return (
    <button type="button" className="source" onClick={() => surCitation?.(numero)}>
      Slide {numero}
    </button>
  );
}

/** Rendu d'une ligne de texte (sans paragraphes). */
export function TexteEnLigne({ texte, surCitation }: { texte: string; surCitation?: (n: number) => void }) {
  const morceaux: ReactNode[] = [];
  let dernier = 0;
  let cle = 0;
  const ligne = titreMarkdown(texte) ?? texte;
  for (const m of ligne.matchAll(MOTIF)) {
    if (m.index > dernier) morceaux.push(ligne.slice(dernier, m.index));
    const [, bloc1, bloc2, enLigne1, enLigne2, slides, gras1, gras2, italique] = m;
    if (slides !== undefined) {
      morceaux.push(
        <Fragment key={cle++}>
          {numerosCites(slides).map((n) => (
            <Citation key={n} numero={n} surCitation={surCitation} />
          ))}
        </Fragment>,
      );
    } else if (gras1 !== undefined || gras2 !== undefined) {
      morceaux.push(
        <strong key={cle++}>
          <TexteEnLigne texte={gras1 ?? gras2} surCitation={surCitation} />
        </strong>,
      );
    } else if (italique !== undefined) {
      morceaux.push(
        <em key={cle++}>
          <TexteEnLigne texte={italique} surCitation={surCitation} />
        </em>,
      );
    } else {
      const latex = bloc1 ?? bloc2 ?? enLigne1 ?? enLigne2 ?? "";
      morceaux.push(<Formule key={cle++} latex={latex} bloc={bloc1 !== undefined || bloc2 !== undefined} />);
    }
    dernier = m.index + m[0].length;
  }
  if (dernier < ligne.length) morceaux.push(ligne.slice(dernier));
  return <>{morceaux}</>;
}

/**
 * Découper un texte en paragraphes (lignes vides) ; les lignes « - » ou « • » deviennent une liste,
 * un titre Markdown (« ## Exemple ») un intertitre en gras.
 */
export function TexteRiche({
  texte,
  surCitation,
  classeParagraphe,
}: {
  texte: string;
  surCitation?: (n: number) => void;
  classeParagraphe?: string;
}) {
  const paragraphes = texte.split(/\n\s*\n/).filter((p) => p.trim());
  const blocs: ReactNode[] = [];
  paragraphes.forEach((p, i) => {
    const lignes = p.split("\n").filter((l) => l.trim());
    // Un titre en tête de paragraphe devient son propre intertitre.
    const titre = lignes.length > 0 ? titreMarkdown(lignes[0]) : null;
    if (titre !== null) {
      blocs.push(
        <p key={`${i}-t`} className={classeParagraphe} dir="auto">
          <strong>
            <TexteEnLigne texte={titre} surCitation={surCitation} />
          </strong>
        </p>,
      );
      lignes.shift();
      if (!lignes.length) return;
    }
    const puces = lignes.every((l) => /^\s*(?:[-•]|\*(?!\*))\s+/.test(l));
    if (puces)
      blocs.push(
        <ul key={i} dir="auto">
          {lignes.map((l, j) => (
            <li key={j}>
              <TexteEnLigne texte={l.replace(/^\s*(?:[-•]|\*(?!\*))\s+/, "")} surCitation={surCitation} />
            </li>
          ))}
        </ul>,
      );
    else
      blocs.push(
        <p key={i} className={classeParagraphe} dir="auto">
          <TexteEnLigne texte={lignes.join(" ")} surCitation={surCitation} />
        </p>,
      );
  });
  return <>{blocs}</>;
}
