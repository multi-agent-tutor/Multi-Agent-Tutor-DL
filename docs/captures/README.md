# Captures du guide d'utilisation

Images utilisées par [`docs/utilisation.md`](../utilisation.md). Les captures de la campagne T1
([`docs/captures_t1/`](../captures_t1/)) sont réutilisées quand elles montrent l'interface actuelle ;
les autres sont à prendre et à enregistrer **dans ce dossier**, avec exactement le nom indiqué.

## Déjà en place (réutilisées de `captures_t1/`)

| Fichier | Section du guide | Contenu |
|---|---|---|
| `../captures_t1/r02_depot_pret.png` | 2. Déposer un cours | 4 étapes cochées, panneau « Ton cours est prêt : 17 slides » |
| `../captures_t1/r07_formules_exemple.png` | 4. Explication par niveau | niveau Avancé, formules KaTeX, pastilles Slide N, encadré « À retenir » |
| `../captures_t1/r03_cours_attente.png` | 4. Explication par niveau | génération en cours : étapes, compteur, bouton Annuler |

Écartées : `02_explication_intermediaire`, `05_explication_avance`, `07_apres_import_scan`,
`08_cours_ingere` et `09_quiz` montrent des bugs corrigés depuis ; `11_langue_AR` montre l'ancienne barre
du haut (sans onglet Déposer) ; `r05_chat` a un défaut de montage (barre du haut au milieu de l'image).

## À prendre

Conseils : fenêtre de 1366 × 900 environ, thème clair, cours `ml_recherche_lineaire_esprit_fr.pdf`
(`data/corpus/fr/ml/`) déposé par l'interface, sauf mention contraire ; `API_CRITIC=on` pour voir
« Vérifié par le Critic ». Format PNG.

| Fichier | Section | Quoi montrer |
|---|---|---|
| `01_accueil.png` | 1. Page d'accueil | haut de la landing (`#accueil`) avec les boutons « Déposer un cours » et « Essayer la démo » |
| `02_depot_fichier.png` | 2. Déposer un cours | page Dépôt avec un fichier choisi (nom + taille), listes « Langue du cours » et « Niveau des explications », bouton « Analyser le cours » ; idéalement pendant l'envoi (pourcentage) |
| `03_depot_scanne.png` | 2. Déposer un cours | dépôt de `data/corpus/en/maths/maths_matrices_scan_uiowa_en.pdf` avec `API_VLM=auto` : cours prêt + message « Enrichissement des figures en cours : page n / 8, environ X min restantes » |
| `04_cours.png` | 3. Parcourir les slides | page Cours entière : image de la slide, Précédente / Suivante, bande des slides avec des pastilles vue / comprise / testée variées (parcourir quelques slides et faire un quiz avant) |
| `05_ecouter.png` | 5. Écouter l'explication | explication affichée, bouton « Écouter » en lecture (état Pause visible) |
| `06_questions.png` | 6. Poser une question | panneau « Questions sur le cours » : question « Qu'est-ce que la règle d'Armijo ? », réponse citée `Slide 7`, suggestions en dessous ; si possible une 2ᵉ bulle de refus « Ce n'est pas dans ce cours. » (question hors sujet) |
| `07_ressources.png` | 7. Ressources | panneau « Pour aller plus loin » ouvert : 3 ressources ou plus avec type, justification et bouton « Ouvrir » |
| `08_quiz_question.png` | 8. Se tester : quiz | page Quiz, onglet QCM, une question répondue : bonne réponse en vert, retour « Exact ! » ou « Pas tout à fait. », explication, pastille Source, niveau de Bloom |
| `09_quiz_score.png` | 8. Se tester : quiz | écran de fin : score, notions à revoir, boutons « Recommencer », « Réviser en flashcards », « Exporter vers Anki » |
| `10_flashcards.png` | 9. Réviser | onglet Flashcards, carte retournée (Question / Réponse), boutons de note 0 à 5, compteur « n carte(s) à réviser aujourd'hui » |
| `11_export_anki.png` | 9. Réviser | message « Deck Anki téléchargé. » dans l'interface, ou le deck importé ouvert dans Anki (navigateur de cartes) |
| `12_langue_en.png` | 10. Langues | page Cours en EN : barre, explication et questions en anglais |
| `13_langue_ar.png` | 10. Langues | page Cours en AR avec la barre actuelle (onglets Déposer / Cours / Quiz) : mise en page de droite à gauche, explication en arabe |
