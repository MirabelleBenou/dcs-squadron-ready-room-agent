![Squadron Ready Room Agent](.github/marque/banniere-ready-room-agent.png)

# Squadron Ready Room Agent

**L'agent serveur DCS World de la Squadron Ready Room** — il enregistre chaque mission d'un serveur dédié dans un
fichier `.rrlog` et l'envoie à une Ready Room.

*[English version](README.md)*

![Licence](https://img.shields.io/badge/licence-AGPL--3.0--or--later-blue) ![Plateforme](https://img.shields.io/badge/plateforme-Windows-0078d6)

> ☕ **L'agent est gratuit et libre, et le restera.** S'il rend service à votre escadre, vous pouvez [soutenir le projet sur Ko-fi](https://ko-fi.com/mirabellebenou). Un grand merci pour votre soutien !

## Ce qu'il fait

- **L'enregistrement** — un seul hook Lua, `readyroom_agent.lua`, écrit un fichier texte par mission, un `.rrlog` :
  positions, évènements (tirs, coups au but, destructions, décollages, atterrissages), joueurs connectés, carburant et
  emport, météo, et la charge de l'agent sur le serveur. L'agent n'utilise lui-même aucun réseau, ne modifie pas
  `MissionScripting.lua` et n'écrit que dans son propre dossier, `Logs\ReadyRoom\`.
- **L'envoi à une Ready Room** — un script facultatif, à part, lancé par une tâche planifiée Windows, poste chaque
  `.rrlog` fini à votre [Squadron Ready Room](https://github.com/MirabelleBenou/dcs-squadron-ready-room), compressé, en
  HTTPS, avec un jeton propre à votre serveur. La Ready Room en tire les débriefings de mission. Depuis la 1.3.0, le
  même script peut aussi tenir l'agent à jour, seulement si l'administrateur l'autorise (éteint par défaut : voir
  `README_ADMIN.fr.md`, §8) ; chaque mise à jour est vérifiée (SHA-256) et peut être annulée.
- **L'assistant de l'administrateur** — une petite fenêtre Windows (`ReadyRoom_Assistant.cmd`) qui montre l'état de
  chaque pièce par un voyant vert, orange, rouge ou gris, et fait les gestes à votre place : installer ou mettre à jour,
  tester la liaison avec la Ready Room, lancer une passe d'envoi, enregistrer un diagnostic, désinstaller. Elle parle
  français et anglais : un sélecteur FR / EN dans son bandeau change tous les textes d'un coup.

## Ce qu'il faut

- un serveur dédié DCS World sous **Windows 10 ou 11**, avec **Windows PowerShell 5.1** (fourni avec Windows) et **.NET Framework 4.7.2 ou plus** (fourni avec Windows 10 et 11 à jour ; la mise à jour refuse d'ouvrir une archive sans lui) ;
- une **Ready Room** et le **jeton d'agent** que son administrateur remet pour votre serveur ;
- le compte Windows qui fait tourner DCS, et une fois les droits d'administrateur, pour enregistrer la tâche planifiée.

## Installation

L'archive `ReadyRoom-Agent-RRA-V<x.y.z>.zip` est jointe à chaque
[release](https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/releases), avec son SHA-256 dans les notes.

1. **Décompressez l'archive dans un dossier à vous**, sous votre profil (par exemple `C:\Users\<compte>\ReadyRoom\`),
   jamais sous `Program Files` ni sur un chemin réseau. Ne déplacez plus ce dossier ensuite : la tâche planifiée y
   pointe.
2. **Ouvrez une session Windows avec le compte qui fait tourner DCS.**
3. **Double-cliquez sur `ReadyRoom_Assistant.cmd`** et acceptez la demande de droits d'administrateur (nécessaire pour
   la tâche planifiée). Si Windows avertit que le fichier vient d'Internet, choisissez « Exécuter ».
4. **Saisissez l'adresse de votre Ready Room et le jeton**, laissez cochés l'agent et l'envoi, puis cliquez sur
   **Installer ou mettre à jour**. L'assistant pose le hook, écrit la configuration de l'envoi, enregistre la tâche et
   teste la liaison sans rien envoyer.
5. **Redémarrez DCS complètement** (les hooks ne sont lus qu'au démarrage), puis cliquez sur **Actualiser** : les
   voyants passent au vert.

La fenêtre de l'assistant quand tout est en ordre (un serveur d'exemple, une adresse fictive) :

![L'assistant de l'administrateur : six voyants verts, le résultat du test de liaison](docs/captures/assistant-fr.png)

La notice détaillée — installation à la main, réglages, lecture du journal, mesure de l'impact sur votre serveur — est
[`README_ADMIN.fr.md`](README_ADMIN.fr.md).

## Les données collectées

Un `.rrlog` contient ce qui se passe sur le serveur pendant une mission, **y compris les noms et les identifiants DCS
des joueurs qui s'y connectent**. Le contenu exact, ligne par ligne, est documenté dans
[`FORMAT_RRLOG_v6.fr.md`](FORMAT_RRLOG_v6.fr.md).

Les fichiers ne sont envoyés **qu'**à la Ready Room configurée sur votre serveur, en HTTPS avec votre jeton ; l'agent
n'envoie rien lui-même, et un fichier où aucun joueur ne s'est connecté ne part pas. Rien n'est envoyé ailleurs, aucun
code n'est téléchargé, sauf une mission déposée depuis la Ready Room, si vous avez coché la case qui le permet, et sans
le script d'envoi rien ne quitte le serveur. Un fichier envoyé est supprimé du serveur
30 jours après son envoi ; un fichier qui n'est pas parti n'est jamais supprimé.

**L'état du serveur (de base, à partir de la 1.9.0).** Une fois installé, le script d'envoi dit aussi à la même Ready Room, pour chaque instance DCS où l'agent est installé, si une mission tourne, son nom, le nom du serveur, celui du dossier de l'instance et le **nombre** de joueurs, jamais leurs noms. Il répond aussi à quatre commandes de la Ready Room : envoyer les enregistrements, consulter la mise à jour, donner la version et, à partir de la 1.10.0, envoyer un rapport de diagnostic de l'agent (sans jeton, mot de passe, UCID ni adresse IP). À partir de la 1.11.0, la case « Piloter le serveur depuis la Ready Room » (décochée par défaut) lui permet aussi de charger, relancer, mettre en pause, reprendre ou arrêter une mission de la liste du serveur. Pour couper : `"etat": false` et `"ordres": false` dans `readyroom_envoi.json`. Détails : [`README_ADMIN.fr.md`](README_ADMIN.fr.md), §10.

**Le calque Battleground (facultatif, éteint par défaut, à partir de la 1.4.0).** Si vous cochez la case de l'assistant, le script d'envoi lit aussi les dessins de DCS Battleground de votre serveur dans la base de DCSServerBot, **en lecture seule**, par le `psql.exe` du serveur lui-même, ne garde que la coalition que vous choisissez, et les envoie à la même Ready Room en un calque de carte. Ce qui part : le titre, la forme, la position, la couleur et les notes de chaque dessin, le nom de son auteur tel qu'il est saisi dans Battleground, l'heure de sa dernière modification. Ce qui ne part jamais : l'adresse, le compte et le mot de passe de la base (lus à chaque passe, jamais gardés, jamais sur une ligne de commande, au journal ou dans un fichier), les dessins masqués, l'autre coalition, les adresses des avatars, les liens non HTTPS, les lignes des autres serveurs, la table des utilisateurs. Détails : [`README_ADMIN.fr.md`](README_ADMIN.fr.md), §9.

## Désinstallation

Avec l'assistant : **Désinstaller** (il demande ce qu'il faut retirer : la tâche, l'agent et, si vous le cochez, la
configuration de l'envoi avec son jeton et les enregistrements), puis redémarrez DCS. À la main : supprimez
`readyroom_agent.lua` de `Scripts\Hooks\` et le dossier `Scripts\ReadyRoom\` dans le dossier « Saved Games » du serveur et redémarrez DCS ; si vous avez
installé l'envoi, retirez sa tâche avec `installer_envoi.ps1 -Desinstaller` (voir [`README_ADMIN.fr.md`](README_ADMIN.fr.md),
§7). Vous pouvez ensuite supprimer le dossier `Logs\ReadyRoom\`.

## Licence

[GNU AGPL-3.0-or-later](LICENSE) — libre d'utiliser, de modifier et de partager, usage commercial compris, **à
condition de publier le code source de votre version sous la même licence**. Toute interface doit garder la ligne de
crédit « Based on Squadron Ready Room Agent by MirabelleBenou and the 4th VEAW virtual wing — https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent » (un terme additionnel de
l'article 7(b), voir [`LICENSE`](LICENSE)).

## Crédits

Insigne de la Squadron Ready Room : création originale du projet ; lettrage tiré d'Oswald (SIL Open Font License 1.1), converti en tracés. La licence de la police est dans [`.github/marque/OFL-Oswald.txt`](.github/marque/OFL-Oswald.txt).

Fait pour la communauté de l'aviation virtuelle de DCS World.

## La famille Squadron Ready Room

- **[Squadron Ready Room](https://github.com/MirabelleBenou/dcs-squadron-ready-room)** — le portail web de l'escadre,
  qui reçoit ce que cet agent enregistre ;
- **[DCS Mission Plan](https://github.com/MirabelleBenou/dcs-mission-plan)** — la préparation des missions et des
  briefings ;
- **[DCS Mission Tools](https://github.com/MirabelleBenou/dcs-mission-tools)** — l'édition des fichiers de mission ;
- **[DCS Airfield Charts](https://github.com/MirabelleBenou/dcs-airfield-charts)** — les cartes d'aérodromes.

## Aide

Une question, un problème, une idée ? Les trois mêmes liens figurent au pied de la fenêtre de l'assistant.

- **GitHub** — [ouvrir une *issue*](https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/issues) sur [dcs-squadron-ready-room-agent](https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent) ;
- **Courriel** — [mirabellebenou@ikmail.com](mailto:mirabellebenou@ikmail.com) ;
- **Discord** — [L'atelier DCS OS](https://discord.gg/X4h39UFWSp).

Les changements, version par version : [`CHANGELOG.md`](CHANGELOG.md) (en anglais).

---

*Ce projet n'est ni affilié à Eagle Dynamics, l'éditeur de DCS World, ni approuvé par lui.*
