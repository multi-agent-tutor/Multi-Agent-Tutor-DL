# Guide d'utilisation

Ce guide montre comment travailler un cours avec le tuteur : le déposer, se le faire expliquer, poser
des questions, se tester et réviser. Tout se passe **sur ta machine** : ton fichier n'est envoyé à aucun
service en ligne.

> Avant de commencer, l'API et l'interface doivent être lancées (voir le
> [README](../README.md#lancement)). Ouvre ensuite **http://localhost:5173** dans ton navigateur.

## Sommaire

1. [Page d'accueil](#1-page-daccueil)
2. [Déposer un cours](#2-déposer-un-cours)
3. [Parcourir les slides](#3-parcourir-les-slides)
4. [Explication par niveau](#4-explication-par-niveau)
5. [Écouter l'explication](#5-écouter-lexplication)
6. [Poser une question](#6-poser-une-question)
7. [Ressources pour aller plus loin](#7-ressources-pour-aller-plus-loin)
8. [Se tester : quiz](#8-se-tester--quiz)
9. [Réviser : flashcards et export Anki](#9-réviser--flashcards-et-export-anki)
10. [Changer de langue : FR / EN / AR](#10-changer-de-langue--fr--en--ar)
11. [Raccourcis clavier](#11-raccourcis-clavier)
12. [Questions fréquentes](#12-questions-fréquentes)

---

## 1. Page d'accueil

La page d'accueil présente le tuteur et ses agents avec de petites démos jouables.

- **Déposer un cours** : ouvre la page Dépôt.
- **Essayer la démo** : ouvre le cours d'exemple « Régression linéaire » (2 slides), pratique pour
  découvrir l'outil sans fichier.

![Page d'accueil](captures/01_accueil.png)

## 2. Déposer un cours

1. Clique sur **Déposer** dans la barre du haut.
2. Glisse ton fichier dans la zone « Glisse ton fichier ici », ou clique sur « choisis-le sur ton
   ordinateur ». Formats acceptés : **PPTX ou PDF, 50 Mo au plus**, même un PDF scanné.
3. Choisis la **langue du cours** (ou laisse « Détecter automatiquement ») et le **niveau des
   explications** (débutant, intermédiaire ou avancé ; tu pourras le changer ensuite).
4. Clique sur **Analyser le cours**.

![Choix du fichier](captures/02_depot_fichier.png)

Les étapes s'affichent en direct :

| Étape | Ce que fait le tuteur |
|---|---|
| Envoi du fichier au serveur local | le fichier part vers l'API, sur ta machine (pourcentage affiché) |
| Lecture du fichier | texte, notes du présentateur, image de chaque slide, OCR des pages scannées |
| Concepts clés et carte du cours | les notions importantes et leurs prérequis |
| Indexation pour les questions sourcées | prépare la recherche pour le Q&A |

Un PDF de 17 slides est prêt en une trentaine de secondes ; un PDF scanné peut prendre une minute ou plus.
Tu peux **annuler** à tout moment, et **réessayer** en cas d'erreur.

Quand le cours est prêt, clique sur **Ouvrir le cours**, ou sur **Me tester tout de suite** pour aller
directement au quiz.

![Cours prêt](captures_t1/r02_depot_pret.png)

À droite, **Cours déjà déposés** liste les cours que tu as ouverts : un clic suffit pour y revenir.

**Messages possibles**

- « Cours prêt, mais pas indexé » : l'explication, le quiz et les ressources marchent, mais pas encore
  les questions sourcées (le modèle de recherche n'est pas installé sur la machine).
- **Cours scanné** (notes manuscrites, photocopies) : le cours est utilisable tout de suite, et un
  message indique « Enrichissement des figures en cours : page n / total, environ X min restantes ». Le
  modèle de vision décrit alors les figures et formules de chaque page (~2 min par page) ; à la fin, le
  cours se recharge tout seul avec des explications plus précises.

![Enrichissement d'un cours scanné](captures/03_depot_scanne.png)

## 3. Parcourir les slides

La page **Cours** affiche la slide à gauche (image de la slide, ou son texte, ses formules et ses
figures) et le tuteur à droite.

- **Précédente / Suivante**, ou les flèches ← / → du clavier.
- La **bande des slides** sous la slide permet de sauter directement à une slide. Chaque pastille
  montre ta progression :
  - **vue** : tu as affiché la slide ;
  - **comprise** : tu as reçu son explication ;
  - **testée** : tu as répondu à une question de quiz sur cette slide.

![Page Cours](captures/04_cours.png)

## 4. Explication par niveau

Le panneau **Explication** se remplit automatiquement pour la slide affichée. Choisis le niveau :

| Niveau | Pour qui | Style |
|---|---|---|
| **Débutant** | découverte du sujet | mots simples, analogies, peu de formules |
| **Intermédiaire** | cas général | idée clé, détail, exemple |
| **Avancé** | approfondissement | formules complètes, lien avec les slides précédentes |

Chaque explication suit la même structure : **idée clé**, **En détail**, **Exemple**, **Lien avec la
slide précédente**, et un encadré **À retenir**. Les formules sont affichées proprement, et chaque
affirmation renvoie à sa source par une pastille jaune **Slide N** : clique dessus pour aller à la slide.

![Explication de niveau avancé](captures_t1/r07_formules_exemple.png)

**Pendant la génération** : le modèle tourne sur ta machine, ce qui prend de 40 secondes à quelques
minutes. Le tuteur affiche les étapes (« Le modèle local rédige l'explication », « Le Critic vérifie sur
les slides »), le temps écoulé et un bouton **Annuler**.

![Explication en cours de rédaction](captures_t1/r03_cours_attente.png)

Quand l'agent Critic a relu la réponse sur les slides, la mention **Vérifié par le Critic** apparaît.
Une explication déjà reçue s'affiche instantanément si tu reviens sur la slide.

## 5. Écouter l'explication

Sous l'explication, le bouton **Écouter** lit l'explication à voix haute, dans la langue de
l'interface (voix locale, sans connexion).

1. Attends que l'explication soit affichée (le bouton est grisé avant : « Disponible une fois
   l'explication prête »).
2. Clique sur **Écouter** : « Préparation… » s'affiche (quelques secondes ; un clic annule).
3. La lecture démarre ; le bouton permet ensuite de mettre en **Pause** et de **Reprendre**.

Les citations `[Slide N]` ne sont pas lues, et les formules sont lues simplement (« a sur b »,
« x au carré »).

![Bouton Écouter](captures/05_ecouter.png)

## 6. Poser une question

Le panneau **Questions sur le cours** répond **à partir de ton cours**, avec les slides sources.

1. Tape ta question dans « Pose une question sur ce cours… », puis **Envoyer** (ou Entrée).
2. Ou clique sur une suggestion : « Peux-tu résumer cette slide ? », « Donne-moi un exemple concret. »,
   « C'est quoi « … » ? ».
3. La réponse cite ses sources (`Slide 7`…) : clique sur une pastille pour ouvrir la slide.

Le tuteur se souvient de la conversation : tu peux enchaîner (« Et pourquoi ? », « Donne un autre
exemple »).

Si la réponse n'est pas dans le cours, le tuteur le dit honnêtement (« Ce n'est pas dans ce cours. »,
bulle en pointillés) au lieu d'inventer.

![Questions-réponses avec citations](captures/06_questions.png)

## 7. Ressources pour aller plus loin

Le bouton **Ressources** (sous l'explication) ouvre « Pour aller plus loin » : articles, vidéos, cours et
exercices liés à la slide, chacun avec son type et une phrase qui explique **pourquoi** il est utile.
Clique sur **Ouvrir** pour consulter la ressource (c'est le seul moment où ton navigateur va sur internet).

![Ressources](captures/07_ressources.png)

## 8. Se tester : quiz

- Depuis la page Cours : **Me tester sur cette slide** (questions sur la slide affichée).
- Ou l'onglet **Quiz** de la barre du haut, puis **Tout le cours**.

Le quiz pose les questions **une à la fois** (QCM à 4 choix) :

1. Choisis une réponse (clic, ou touches 1–4 / A–D).
2. Le retour est immédiat : **Exact !** ou **Pas tout à fait.**, avec l'explication et la slide source
   (cliquable).
3. **Question suivante**, puis **Voir mon score**.

Chaque question indique son niveau (Mémoriser, Comprendre, Appliquer, Analyser). Les questions sont
vérifiées par le Critic avant de t'être montrées ; leur préparation prend environ une minute
(« L'agent Quiz prépare tes questions… »).

![Question de quiz](captures/08_quiz_question.png)

À la fin, le score indique les notions à revoir. Tu peux **Recommencer**, ou **Réviser en flashcards**.

![Score du quiz](captures/09_quiz_score.png)

## 9. Réviser : flashcards et export Anki

L'onglet **Flashcards** (page Quiz) te propose d'abord les cartes **à réviser aujourd'hui** ; s'il n'y en
a pas, il en prépare de nouvelles à partir du cours et les enregistre.

1. Lis la question, puis retourne la carte (clic ou **Espace**).
2. Note ta réponse de **0 à 5** (touches 0 à 5) : 0 Oubli total, 1 Faux, 2 Presque, 3 Difficile,
   4 Bien, 5 Facile.
3. Le tuteur planifie la prochaine révision selon la méthode **SM-2** (« Prochaine révision de cette
   carte : demain », « dans 6 j »…) : une carte bien connue revient de plus en plus tard, une carte ratée
   revient demain.

![Flashcards](captures/10_flashcards.png)

**Exporter vers Anki** télécharge un fichier `<cours>.apkg` avec tes cartes. Dans Anki :
*Fichier → Importer*, puis choisis le fichier. Si aucune carte n'est encore enregistrée, le tuteur en
génère d'abord.

![Export Anki](captures/11_export_anki.png)

Tes cartes sont liées à ton identifiant local (`etudiant` par défaut) et gardées sur la machine.

## 10. Changer de langue : FR / EN / AR

Les boutons **FR / EN / AR** en haut à droite changent la langue de toute l'interface, **et** la langue
des réponses : explications, questions-réponses, quiz, flashcards, ressources et voix.

- En **arabe**, la page passe de droite à gauche (boutons, navigation et panneaux inversés).
- Tu peux lire un cours anglais et recevoir les explications en français : la langue de l'interface
  l'emporte.

![Interface en anglais](captures/12_langue_en.png)

![Interface en arabe](captures/13_langue_ar.png)

## 11. Raccourcis clavier

| Où | Touche | Action |
|---|---|---|
| Cours | ← / → | slide précédente / suivante |
| Quiz | 1–4 ou A–D | choisir une réponse |
| Flashcards | Espace | retourner la carte |
| Flashcards | 0–5 | noter la carte |

## 12. Questions fréquentes

**L'explication met longtemps.** Le modèle tourne sur ta machine, sans serveur distant : compte de
40 secondes à 2 minutes, plus si le Critic relit (jusqu'à 5 minutes). Une explication déjà reçue
s'affiche ensuite instantanément.

**« Réponse indisponible » ou « Le modèle local est indisponible ».** Le modèle de langage n'est pas
installé ou pas trouvé ; le tuteur affiche alors le texte de la slide. Voir le
[dépannage](../README.md#dépannage).

**« Le Q&A n'est pas disponible ».** Les modèles de recherche ne sont pas installés, ou le cours n'est pas
indexé. L'explication, le quiz et les ressources restent utilisables.

**« Écouter » affiche une erreur.** La voix de la langue choisie n'est pas installée : l'erreur donne la
commande à lancer.

**Mon cours n'apparaît plus.** L'API a peut-être été redémarrée ou le cours supprimé : dépose-le à nouveau.

**Le quiz est vide.** Aucune question n'a passé la vérification du Critic, ou le modèle est indisponible :
réessaie, ou passe aux flashcards.
