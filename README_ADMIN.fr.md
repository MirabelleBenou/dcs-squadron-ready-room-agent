# Agent serveur Ready Room — v1.8.0 — notice pour l'administrateur

*[English version](README_ADMIN.md)*

L'agent est **trois petits fichiers** : un chargeur (`readyroom_agent.lua`, qui va dans `Scripts\Hooks\` et ne change presque jamais), l'agent lui-même (`readyroom_agent_noyau.lua`, le « noyau ») et ses réglages (`readyroom_agent_reglages.lua`) ; ces deux derniers vont dans `Scripts\ReadyRoom\`. Le chargeur relit le noyau et les réglages **au début de chaque mission** : mettre l'agent à jour n'exige plus de redémarrer DCS, seule la première pose du chargeur l'exige. Il enregistre, pendant chaque mission, les positions, les évènements (tirs, destructions…), les joueurs connectés et sa propre charge dans un **fichier texte local**. **L'agent (le hook) n'envoie toujours rien** sur le réseau. L'envoi des fichiers à la Ready Room est un **script à part, facultatif** (§7), qui ne fait que lire `Logs\ReadyRoom\` et poster les fichiers finis à la Ready Room, en HTTPS : sans lui, rien ne change pour vous.

**Ce que l'agent ne fait pas**
- il ne modifie **pas** `MissionScripting.lua` et ne désactive aucune protection de DCS ;
- il n'utilise ni socket, ni `require`, ni accès réseau (le script d'envoi du §7 est un autre fichier, que vous installez ou non) ;
- il n'écrit que dans un dossier à lui : `Logs\ReadyRoom\`.

Sur une version de DCS où le pont entre l'agent et la mission ne répond plus, l'agent se met en sommeil, le dit dans `dcs.log` (`[READYROOM] … pont muet`) et continue de mesurer la charge. Aucune dépendance : pas de DCSServerBot, pas de Tacview.

En cas de doute, le mode `eteint` (§4) ou la suppression du fichier le neutralise entièrement.

**L'assistant trouve l'instance DCS même quand le dossier « Parties enregistrées » (`Saved Games`) a été déplacé sur un autre disque** ; il n'utilise pas le presse-papiers. L'installation à la main (§1 et §7) reste possible.

## Installer avec l'assistant (recommandé)

L'assistant est une petite fenêtre Windows. Elle montre l'état de chaque pièce (l'agent, l'envoi, la tâche planifiée, la liaison avec la Ready Room, les derniers envois, l'envoi à l'extinction) par un voyant **vert**, **orange**, **rouge** ou **gris**, et elle fait les gestes à votre place : installer ou mettre à jour, tester la liaison, lancer une passe, désinstaller. Elle trouve seule l'instance DCS, le compte et les dossiers. Le sélecteur **FR / EN** du bandeau change la langue de toute la fenêtre sur-le-champ ; le choix est gardé dans le fichier `ReadyRoom_Assistant.json`, à la racine du paquet, et sert au lancement suivant (sans lui, l'assistant prend la langue de Windows).

1. **Décompressez le paquet dans un dossier à vous**, sous votre profil (par exemple `C:\Users\<compte>\ReadyRoom\`). **Jamais** sous `Program Files`, ni dans `Scripts\Hooks\`, ni sur un chemin réseau. **Ne déplacez plus ce dossier ensuite** : la tâche planifiée y pointe.
2. **Ouvrez une session Windows avec le compte qui fait tourner DCS.** C'est ce compte-là que la tâche utilisera (l'assistant le montre, il ne le demande pas).
3. **Double-cliquez sur `ReadyRoom_Assistant.cmd`.** Si Windows avertit que le fichier vient d'Internet, choisissez « Exécuter ». **Acceptez la demande de droits d'administrateur** : l'assistant en a besoin pour la tâche planifiée. Si vous la refusez, rien n'est fait.
4. Dans la fenêtre, laissez cochés **l'agent (hook)** et **l'envoi et sa tâche**, saisissez **l'adresse de la Ready Room** (la racine suffit) et **le jeton** remis par l'escadre, puis cliquez sur **Installer ou mettre à jour**. L'assistant pose l'agent, écrit la configuration de l'envoi, enregistre la tâche, puis teste la liaison (sans rien envoyer) et vous dit le résultat.
5. **Redémarrez DCS complètement** (les hooks ne sont lus qu'au démarrage). Cliquez sur **Actualiser** : les voyants passent au vert.

**Ce que l'assistant montre des réglages qu'il reprend** (à partir de la 1.3.1). Le champ « Jeton » reste vide exprès : vide veut dire « garder l'actuel ». Dessous, une ligne dit quel jeton est en place, sans survol : *Jeton en place : ••••••••a7Kq — laissez le champ vide pour le garder*. Le jeton est masqué : huit puces, puis ses **4 derniers caractères seulement s'il en compte 12 ou plus** (sinon huit puces seules) ; jamais sa longueur, jamais son début. Le bouton **Afficher**, à droite du champ, montre le jeton en place en clair sur cette ligne, et ce que vous avez saisi dans le champ ; un second clic les masque de nouveau, comme chaque actualisation, un changement de langue et la fermeture de la fenêtre (l'état « affiché » n'est écrit nulle part) ; tant que le jeton est montré, le champ et la petite fenêtre n'offrent ni Ctrl+C ni menu contextuel (un confort, pas une garantie). Le bouton **Réglages en place** (dans la rangée des boutons de mise à jour) ouvre une petite fenêtre en lecture seule : le chemin du fichier de configuration que l'assistant a lu et chaque clé qui s'y trouve (`adresse`, `jeton` masqué, avec son propre bouton **Afficher**, `dossier`, `saved_games`, `purge_jours`, `stable_min`, `borne_extinction_s`, `maj_mode`, `maj_pilotage`, et depuis la 1.4.0 `bg_actif`, `bg_dossier`, `bg_coalition`, `bg_psql`), une clé absente disant sa valeur par défaut ; sans configuration lisible, elle dit pourquoi. Les infobulles de la ligne « Envoi » donnent les mêmes faits, le jeton masqué. Le diagnostic enregistré ne change pas : le jeton n'y figure jamais, même masqué.

En cas de doute : cliquez sur **Enregistrer le diagnostic** et **joignez le fichier** `diagnostic_<date>.txt` écrit à côté du paquet (la fenêtre en donne le chemin) à votre signalement au projet. **Le jeton n'y figure jamais.** Sans fenêtre, la commande `powershell.exe -NoProfile -ExecutionPolicy Bypass -File assistant\assistant.ps1 -Diagnostic` imprime le même texte.

Si l'assistant ne trouve aucune instance, il dit le dossier où il a cherché ; joignez le diagnostic à votre signalement au projet.

Ce que l'assistant ne fait pas : l'envoi à l'extinction de Windows (§7, point 5) reste manuel (`gpedit.msc`), il dit seulement s'il est posé ; il ne modifie ni `MissionScripting.lua`, ni la stratégie de groupe, ni le pare-feu, ni le registre, et il n'appelle le réseau que pour tester la liaison et, quand vous cliquez sur **Mettre à jour**, pour télécharger la version que votre Ready Room désigne (§8). Pour mettre à jour : cliquez sur **Mettre à jour** quand le voyant « Mise à jour » annonce une version disponible (§8), ou décompressez le nouveau paquet **au même endroit** (ou ailleurs, puis relancez l'assistant : la tâche pointe alors vers le nouveau dossier) et cliquez de nouveau sur **Installer ou mettre à jour**.

---

## 1. Installer à la main

1. Repérez le dossier « Saved Games » de l'instance serveur : `C:\Users\<compte>\Saved Games\DCS.openbeta_server`.
2. Dans ce dossier, ouvrez `Scripts\Hooks\`. Si `Scripts` ou `Hooks` n'existe pas, créez-les.
3. Copiez-y `readyroom_agent.lua` (le chargeur).
4. À côté de `Hooks`, créez `Scripts\ReadyRoom\` et copiez-y `readyroom_agent_noyau.lua` et `readyroom_agent_reglages.lua`. **Ne mettez jamais le noyau dans `Scripts\Hooks\`** : DCS le chargerait de lui-même.
5. **Redémarrez DCS complètement** (fermez le serveur, relancez-le). Les hooks ne sont lus qu'au démarrage : un simple changement de mission ne suffit pas. **Ce redémarrage est le dernier** : ensuite, un nouveau noyau (et tout changement de réglage) est pris en compte au début de la mission suivante, sans redémarrer DCS.

## 2. Vérifier que ça tourne

Au lancement d'une mission, `dcs.log` doit contenir une ligne de ce genre :

```
[READYROOM] enregistrement dans C:\Users\...\Saved Games\DCS.openbeta_server\Logs\ReadyRoom\rr_20261022-190000_<mission>.rrlog (mode complet)
```

Pour ne voir que l'agent : cherchez `[READYROOM]` dans `dcs.log` (dossier `Logs` de l'instance).

## 3. Où sont les enregistrements

`<Saved Games>\DCS.openbeta_server\Logs\ReadyRoom\` — un fichier par mission, nommé `rr_<date UTC>_<nom de la mission>.rrlog`. C'est du texte : vous pouvez l'ouvrir dans un éditeur. Ordre de grandeur : **environ 2 Mo par heure de mission pour une soirée d'escadre (une centaine d'aéronefs dont la plupart au parking), 1 Mo compressé**. **Si le script d'envoi du §7 est installé, il supprime les fichiers envoyés 30 jours après leur envoi** (un fichier qui n'est pas parti n'est jamais supprimé) ; sans lui, rien n'est supprimé : c'est à vous de faire le ménage.

Le fichier est complet quand sa dernière ligne commence par `F` : elle est **toujours la dernière**, et n'est écrite qu'à la fin de la mission. Arrêtez la mission proprement (ne tuez pas le processus) pour qu'elle soit écrite. Après un plantage, le fichier reste lisible, amputé des 10 dernières secondes au plus. Une ligne `Z`, si elle est dans le fichier, dit que l'agent s'est mis en sommeil et pourquoi (voir le garde-fou, §4).

## 4. Régler, couper, désinstaller

Les réglages sont dans `Scripts\ReadyRoom\readyroom_agent_reglages.lua` (ouvrez-le avec un éditeur de texte). **Un changement prend effet au début de la mission suivante, sans redémarrer DCS** (le fichier n'est relu qu'au début d'une mission, jamais pendant). Une ligne absente prend sa valeur par défaut ; mettre l'agent à jour ne touche jamais ce fichier. S'il est illisible, les réglages précédents servent encore (et `dcs.log` le dit).

| ligne | effet |
|---|---|
| `MODE = "complet"` | positions + évènements + joueurs + charge (réglage par défaut) |
| `MODE = "evenements"` | évènements, joueurs et charge uniquement : **aucune position n'est lue**, c'est le mode le plus léger |
| `MODE = "eteint"` | l'agent ne fait plus rien (aucun fichier, aucune lecture) |
| `SEUIL_AIR_M = 2` | un aéronef qui n'a pas bougé de plus de 2 m ne se relève plus que toutes les `GARDE_AIR_S` secondes : à laisser tel quel |
| `SEUIL_AIR_CAP = 2` | idem pour son cap, en degrés : à laisser tel quel |
| `GARDE_AIR_S = 60` | secondes entre deux relevés d'un aéronef immobile : à laisser tel quel |
| `DECOUPE_H = 4` | un enregistrement est coupé en parties de 4 heures de mission au plus (`0` = jamais coupé sur la durée) |
| `DECOR_MAX = 2000` | le plus de lignes `O` de catégorie `decor` (bâtiments, arbres et autres objets de la carte qu'un évènement nomme) écrites par partie d'un enregistrement ; au-delà, l'agent n'en écrit plus pour cette partie et le note une fois dans `dcs.log` : à laisser tel quel |
| `VIDE_MIN = 15` | quand des joueurs se sont connectés et qu'il n'en reste aucun depuis 15 minutes réelles, l'enregistrement est coupé là, pour qu'un serveur à l'arrêt ne garde pas un fichier ouvert des jours (`0` = jamais coupé sur le vide) |

Les autres lignes du fichier règlent les cadences de relevé ; laissez-les telles quelles sauf avis contraire du projet.

Une coupure ferme le fichier (dernière ligne `F`, raison `partie`) et ouvre aussitôt le suivant, qui se lit seul ; l'envoi poste une partie fermée à son passage suivant, sans attendre la fin de la mission. Voir `FORMAT_RRLOG_v6.fr.md`.

Si une valeur est invalide, l'agent le note dans `dcs.log` (`configuration invalide`) et reste inactif : il ne perturbe jamais DCS.

**Désinstaller** : avec l'assistant, bouton **Désinstaller** (il demande ce qu'il faut retirer : la tâche, l'agent, et, si vous le cochez, la configuration de l'envoi avec le jeton et les enregistrements) ; l'assistant retire le chargeur, le noyau et les réglages (les réglages sont gardés dans le dossier `corbeille` du paquet) ; ou à la main : supprimez `readyroom_agent.lua` de `Scripts\Hooks\` et le dossier `Scripts\ReadyRoom\`, puis redémarrez DCS. Vous pouvez aussi supprimer le dossier `Logs\ReadyRoom\`. Si vous avez installé l'envoi (§7), retirez-le aussi (§7, dernier point).

**Garde-fou** : si l'agent rencontre 5 échecs de suite d'un même côté, il se met en sommeil jusqu'à la fin de la mission : il écrit une ligne `Z` avec la cause, le note dans `dcs.log` avec le préfixe `[READYROOM]` (par exemple `[READYROOM] sommeil pour le reste de la mission : collecteur:pont muet`), et arrête la part de l'agent qui tourne dans la mission. **Il continue de mesurer la charge** (une ligne `S` par minute) et de noter les joueurs jusqu'à la fin de la mission, où la ligne `F` est écrite. Si le pont ne répond pas, il réessaie quelques fois (5 relèves, une toutes les 10 secondes), puis vous le dit et s'efface. Une erreur de l'agent ne remonte jamais jusqu'à DCS.

## 5. Mesurer l'impact sur votre serveur

Une ligne `S` est écrite dans le fichier **chaque minute**. Elle contient notamment :
- les images par seconde du serveur (moyenne sur la minute) et le plus long intervalle entre deux images, en ms ;
- le temps passé dans le code de l'agent sur la minute, en ms ;
- la durée de la plus longue relève, en ms.

Ces lignes servent à mesurer le coût réel ; **elles continuent d'être écrites même si l'agent s'est mis en sommeil**. Si vous constatez un ralentissement, passez en `MODE = "evenements"` ou `"eteint"` et notez à quelle heure c'était, pour le signaler au projet.

## 6. Ce qu'il faut joindre à un signalement

1. le fichier `.rrlog` de la session, **zippé** (si l'envoi du §7 est installé, le script envoie lui-même le fichier à la Ready Room) ;
2. le fichier `dcs.log` de la même session (l'agent y écrit ses avertissements, préfixés `[READYROOM]`).

Pensez à le récupérer avant le prochain redémarrage de DCS : `dcs.log` est remplacé à chaque lancement (l'ancien devient `dcs.log.old`).

---

## 7. L'envoi à la Ready Room, à la main (facultatif)

L'agent, lui, n'envoie rien. L'envoi est **un script à part**, `envoi\readyroom_envoi.ps1`, lancé par une **tâche planifiée Windows** (au démarrage, puis toutes les 5 minutes) et, si vous le posez, à l'extinction de Windows. Vous pouvez ne pas l'installer : tout le reste de cette notice reste vrai.

**Ce qu'il envoie, et rien d'autre**
- il lit **le dossier `Logs\ReadyRoom\` de chaque instance DCS** du compte (les dossiers placés directement sous `Saved Games` qui ont un dossier `Logs\ReadyRoom`, 32 au plus ; les liens et jonctions sont ignorés ; un dossier illisible n'arrête pas le passage ; la clé `saved_games` de la configuration donne la racine, déduite de `dossier` à défaut), pas leurs sous-dossiers, et poste chaque fichier `.rrlog` **fini** à la Ready Room, compressé, en **HTTPS**, avec un **jeton propre à votre serveur** (remis par l'escadre) ;
- un fichier est fini quand sa dernière ligne commence par `F`, ou qu'il n'a pas été modifié depuis 15 minutes **et que plus personne ne l'écrit** (à l'extinction de Windows, il suffit que plus personne ne l'écrive) ; un fichier encore en cours est laissé pour la passe suivante ;
- **un fichier où aucun joueur ne s'est connecté ne part pas** ;
- à côté de chaque fichier traité, il pose **un petit marqueur** (une ligne de texte) : `.envoye` (reçu), `.sansjoueur` (écarté), `.refuse` (la Ready Room l'a refusé : il ne repart plus) ;
- un envoi qui échoue (réseau, panne de la Ready Room) n'est pas marqué : le fichier repart à la passe suivante ;
- il n'écrit que ces marqueurs (dans `Logs\ReadyRoom\`), son journal et son verrou (à côté de lui). **Aucune élévation de droits, aucun module à installer. Les seuls autres appels réseau sont la vérification de mise à jour du §8, facultative et éteinte par défaut (un `GET` vers votre Ready Room, et un téléchargement depuis les releases GitHub du projet seulement si vous l'autorisez), le calque Battleground du §9, facultatif et éteint par défaut (un `POST` vers votre Ready Room pour le calque, et un par image qu'elle demande) et, seulement si vous cochez la case du §10, un appel d'attente qui va chercher les demandes de la Ready Room (un `GET`, et un `POST` pour le résultat de chaque demande).** Le jeton n'est écrit qu'une fois, dans sa configuration, et jamais dans le journal.

Le journal nomme l'instance sur chaque ligne (`Instance\fichier`). On peut installer ou mettre à jour l'agent pendant que DCS tourne : l'assistant dit alors que le nouvel agent sera chargé au prochain démarrage de DCS et que la mission en cours garde sa version d'agent.

**Installer**
1. Posez le dossier `envoi\` **dans un dossier où le compte qui fait tourner DCS peut écrire** (le journal et le verrou y naissent), par exemple sous son profil : `C:\Users\<compte>\ReadyRoomEnvoi\`. **Jamais sous `Program Files`**, ni dans `Scripts\Hooks\`.
2. Copiez `readyroom_envoi.exemple.json` en `readyroom_envoi.json` et remplissez-le : `adresse` et `jeton` vous sont remis par l'escadre ; `dossier` est le chemin complet de `Logs\ReadyRoom\` (dans ce fichier, doublez les antislashs : `C:\\Users\\<compte>\\Saved Games\\DCS.openbeta_server\\Logs\\ReadyRoom`). Laissez les trois autres réglages (`purge_jours` 30, `stable_min` 15, `borne_extinction_s` 90) tels quels sauf avis contraire du projet. Le script refuse une configuration incomplète ou qui garde les `<…>` de l'exemple, et le dit.
3. Ouvrez **PowerShell en administrateur**, placez-vous dans le dossier où vous avez posé `envoi\`, puis lancez :
   ```
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\installer_envoi.ps1 -Compte <DOMAINE\compte>
   ```
   **`-Compte` est obligatoire** : donnez-lui le compte Windows qui fait tourner DCS, par exemple `-Compte <DOMAINE\compte>` (ou `.\compte` pour un compte local), et non le compte administrateur avec lequel vous êtes peut-être connecté. L'installateur contrôle la configuration (et n'installe rien si elle est refusée, en disant pourquoi), puis enregistre la tâche **« ReadyRoom - envoi »** : au démarrage de Windows, puis toutes les 5 minutes, avec ce compte, **sans session ouverte et sans fenêtre** (rien ne vole le focus à DCS) et sans stocker de mot de passe. Il ne touche à rien d'autre : ni stratégie de groupe, ni pare-feu, ni DCS.
4. **Vérifier.** Après quelques minutes, ouvrez `readyroom_envoi.log` (à côté du script) : une ligne par fait, avec la date UTC, par exemple `… envoye 201`. Dans `Logs\ReadyRoom\`, chaque fichier traité a son marqueur. Vous pouvez aussi lancer une passe à la main : `powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\Users\<compte>\ReadyRoomEnvoi\readyroom_envoi.ps1`. Une ligne `jeton refuse 401` veut dire que le jeton est faux ou périmé : prévenez l'administrateur de votre Ready Room ; une ligne `echec` se rattrape toute seule à la passe suivante. Le journal passe à `readyroom_envoi.log.1` au-delà de 1 Mo.
5. **L'envoi à l'extinction de Windows** (facultatif ; Windows 10 ou 11 **Pro** : l'édition Famille n'a pas `gpedit.msc`). Il ne s'installe pas par script : `gpedit.msc` › Configuration ordinateur › Paramètres Windows › Scripts (démarrage/arrêt) › **Arrêt** › onglet **Scripts PowerShell** › **Ajouter** : le chemin complet de `readyroom_envoi.ps1`, avec le paramètre `-Mode extinction`. Il envoie ce qui est fini au moment de l'arrêt, et ne commence plus d'envoi au-delà de 90 secondes (`borne_extinction_s`). Windows lance ce script avec le compte système ; si vous préférez ne pas le poser, **le démarrage suivant envoie ce qui reste**.
6. **La purge.** Un fichier envoyé (ou écarté) est supprimé, avec son marqueur, **30 jours** après la pose du marqueur (`purge_jours`). Un fichier qui n'est pas parti n'est jamais supprimé.
7. **Arrêter.** `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\installer_envoi.ps1 -Desinstaller` retire la tâche ; il ne supprime aucun fichier. Retirez aussi, s'il est posé, le script d'arrêt de `gpedit.msc`. Vous pouvez ensuite supprimer le dossier `envoi\`.

## 8. Mettre à jour l'agent depuis le script d'envoi (facultatif, éteint par défaut)

À partir de la 1.3.0, le script d'envoi peut aussi tenir l'agent à jour. Il ne le fait jamais de lui-même : il suit seulement ce que **vous** autorisez dans `readyroom_envoi.json`.

**Ce qu'il envoie.** À la fin d'une passe, **au plus une fois par heure** (et après toute passe qui a posté un enregistrement), il fait **un** `GET` sur l'adresse de votre configuration, dont le dernier segment `rrlog` devient `version`, avec le même jeton et ces cinq en-têtes : `X-RR-Agent-Version` (la version installée, lue dans `maj.json`), `X-RR-Agent-Mode` (`prevenir` ou `automatique`, votre réglage), `X-RR-Agent-Pilotage` (`1` ou `0`), `X-RR-Agent-Etat` (`a-jour`, `disponible`, `installee`, `manuelle` ou `echec`) et `X-RR-Agent-Detail` (la raison d'un échec, 200 caractères au plus, jamais un chemin). Il reçoit la version que votre Ready Room désigne et son SHA-256. Une réponse absente, refusée ou mal formée ne fait rien.

**Vos deux réglages** (facultatifs ; sans eux : `prevenir` et pas de pilotage, donc rien n'est jamais installé) :

| clé | valeurs | effet |
|---|---|---|
| `maj_mode` | `"prevenir"` (défaut), `"automatique"` | `prevenir` : le voyant « Mise à jour » de l'assistant passe à l'orange quand une version plus récente est désignée, rien n'est installé (exception : case ci-dessous cochée et Ready Room en mode manuel, le voyant est vert, « Pilotée par la Ready Room : <version> disponible », et il n'y a rien à faire ici). `automatique` : le script l'installe de lui-même. |
| `maj_pilotage` | `false` (défaut), `true` | `true` : vous laissez la Ready Room piloter : son mode (`prevenir` ou `automatique`) remplace le vôtre et son « maintenant » déclenche l'installation. `false` : quoi qu'elle dise, seul votre mode compte. |

L'assistant montre les deux (une liste de mode et une case « Mises à jour décidées par la Ready Room ») et les écrit pour vous. Quand la case est cochée, la liste du mode est grisée (sa valeur est gardée telle quelle) et une courte mention dit « décidé par la Ready Room », suivie de son mode (« : manuel » ou « : automatique ») quand la Ready Room en a désigné un ; décochée, la liste revient avec la valeur gardée.

**Ce qu'il fait et ne fait pas.** L'adresse de l'archive n'est **jamais donnée par la Ready Room** : le script construit lui-même `https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/releases/download/<version>/ReadyRoom-Agent-<version>.zip` (la redirection que GitHub répond n'est suivie que vers ses propres hôtes de stockage, en HTTPS), et le téléchargement ne porte jamais votre jeton. Il vérifie le SHA-256 reçu **avant** d'ouvrir le fichier, accepte 20 Mio au plus, refuse toute entrée qui tomberait hors du paquet ou sur un fichier protégé (votre configuration, `maj\`, le journal), et **n'installe jamais une version plus ancienne** par ce chemin. Le noyau de l'agent est remplacé dans chaque instance où l'agent est en place, les fichiers du paquet aussi, chacun écrit à côté puis renommé ; vos réglages de chaque instance et `readyroom_envoi.json` ne sont **jamais touchés** ; le chargeur n'est réécrit que si sa propre révision change (DCS le lit alors à son prochain démarrage ; le voyant reste orange d'ici là). Le dossier garde son nom et sa place.

**Revenir en arrière.** Avant le premier remplacement, la version en place est copiée dans `maj\precedente\` (avec un manifeste). Si quelque chose échoue en cours de route, tout ce qui a été remplacé est remis depuis là et l'état devient `echec` avec la raison (le voyant « Mise à jour » passe au rouge). Le bouton **Revenir à la version précédente** de l'assistant remet `maj\precedente\` à l'octet, par le même code (vos réglages restent). Le manifeste est d'abord vérifié en entier (chaque fichier sauvegardé, chaque cible dans un dossier Saved Games que l'assistant connaît, seulement le noyau de l'agent ou le chargeur) : une seule entrée mal formée refuse tout le retour, sans rien écrire. Après un retour voulu, la version quittée n'est pas réinstallée d'elle-même.

**Quand il vous demande de le faire à la main.** Si la tâche planifiée elle-même change dans une release (sa révision dans `maj.json`), le script n'installe pas : l'état est `manuelle` (rouge) et **le bouton « Mettre à jour » de l'assistant le fait** (il a les droits pour réenregistrer la tâche). Un verrou (`maj\verrou`, repris au bout de 30 minutes), tenu de l'ouverture de l'archive à la fin de la pose, empêche deux installations de se croiser ; un marqueur `maj\encours` est écrit avant le premier remplacement et retiré après : s'il subsiste à la passe suivante (ou à l'ouverture de l'assistant), la version précédente est rendue et l'état est `echec` (« pose interrompue »). Un échec qui ne peut pas changer de lui-même (SHA-256 faux, archive refusée, tâche changée, .NET trop ancien) n'est pas retenté tant que la version et le SHA-256 désignés par la Ready Room ne changent pas, même avec « maintenant » ; un échec passager est retenté à l'appel suivant (une heure au plus). **.NET Framework 4.7.2 ou plus est requis** pour ouvrir l'archive : sans lui l'état est `echec` et le voyant de l'assistant le dit. L'assistant et le script écrivent `maj\etat.json` sous un court verrou commun ; `maj\etat.json` et le journal disent ce qui s'est passé. **Rien n'est écrit hors du paquet et des dossiers Scripts des instances.**

## 9. Les dessins de Battleground (facultatif, éteint par défaut)

Si votre serveur fait tourner DCSServerBot avec le plugin **Battleground**, le script d'envoi peut aussi envoyer à la Ready Room les dessins que vos pilotes font sur la carte de Battleground (repères, zones, routes, cercles, points de reconnaissance, missions et leurs tâches), en un seul calque de carte. **Il ne fait rien tant que vous ne cochez pas la case de l'assistant** (`bg_actif`, `false` par défaut) ; sans elle, la passe du script est exactement ce qu'elle était.

**Ce qu'il fait, à chaque passe de 5 minutes, après les `.rrlog` et avant la vérification de mise à jour.**
- Il relit le fichier de configuration de Battleground, quel que soit son nom, dans le dossier que vous choisissez (le dossier qui contient ce fichier, souvent `DCSBattleground.json` ou `config.json`) : la clé `database` (le compte de la base de DCSServerBot) et la liste `servers`. Dans ce dossier, il regarde les fichiers `.json` (pas ceux des sous-dossiers) et prend celui qui porte une adresse `database` et une liste `servers` ; le fichier n'est jamais renommé ni modifié. Si plusieurs conviennent, celui dont `servers` nomme ce serveur DCS l'emporte ; des fichiers qui désignent des bases différentes sans moyen de choisir sont refusés, et rien ne part. **Le compte et son mot de passe sont lus à chaque passe et jamais gardés** : ni dans `readyroom_envoi.json`, ni dans le journal, ni dans aucun fichier, ni sur une ligne de commande ; le mot de passe n'arrive à `psql` que par son propre environnement.
- Il trouve le nom du serveur DCS de cette instance dans `<instance>\Config\serverSettings.lua` (tel que DCS l'écrit, ou tel que DCSServerBot le réécrit) et vérifie que Battleground le connaît (`dcsname` dans `servers`).
- Il lance le `psql.exe` du serveur lui-même (celui de l'installation de PostgreSQL : `bg_psql` si vous donnez un chemin, sinon la version la plus haute trouvée au registre), dans une **transaction en lecture seule**, avec **un seul `SELECT`** sur les trois tables de Battleground (dessins, missions, tâches). Rien d'autre n'est lu (aucune table d'utilisateurs), rien n'est jamais écrit dans la base.
- Il ne garde que **la coalition que vous choisissez** (`bg_coalition` : `blue` ou `red` ; pas de défaut, rien ne part sans elle) et envoie le calque, compressé, en HTTPS à la même Ready Room, avec le même jeton (`POST` à l'adresse de votre configuration dont le dernier segment `rrlog` devient `battleground`). Le calque entier part à chaque passe, même vide, pour qu'un calque vidé se voie.

**Les images.** Un dessin de Battleground, de tout type, peut porter des images. Battleground les range dans son propre dossier d'images, la clé `assets_path_external` du fichier de configuration qu'il lit (un chemin complet). L'agent lit ce dossier à chaque passe, pour les seuls dessins qu'il garde : il accepte le PNG, le JPEG, le WebP et le GIF, **reconnus aux premiers octets du fichier, jamais à son nom**, 8 Mio au plus chacune, 10 par dessin, 300 images différentes et 256 Mio lus au plus par passe. Il refuse un nom qui n'est pas un simple nom de fichier de ce dossier (ni sous-dossier, ni `..`, ni lien), un fichier absent, vide ou trop gros, et tout autre type ; une image refusée est comptée, jamais nommée au journal, et **n'arrête jamais le calque**, qui part comme sans elle. Le calque nomme chaque image par son SHA-256 ; **une image ne quitte le serveur que si la Ready Room la demande** (elle répond au calque avec les images qu'elle n'a pas encore) : l'agent les envoie alors une par requête (`POST` à l'adresse du calque suivie de `/images`), 32 Mio et 120 secondes au plus par passe, le reste à la passe suivante. Une Ready Room qui ne demande rien n'en reçoit aucune. Le journal dit, en une ligne, combien d'images ont été lues et ignorées (avec les motifs) et combien ont été envoyées : jamais un chemin ni un nom de fichier. Sans la clé, ou si le dossier n'existe pas, aucune image n'est lue (le journal le dit).

**Ce qui quitte le serveur, et ce qui ne le quitte jamais.** Part : le titre, la forme et la position de chaque dessin, sa couleur, ses notes (20 tâches au plus par mission, 10 liens `https` au plus par dessin), le nom de son auteur tel qu'il est saisi dans Battleground, et l'heure de sa dernière modification, et les images des dessins gardés, quand la Ready Room les demande. **Ne part jamais :** l'adresse, le compte ou le mot de passe de la base ; les dessins masqués ; l'autre coalition ; les adresses des avatars des auteurs ; les liens qui ne sont pas en `https` ; les lignes des autres serveurs ; la table des utilisateurs. Un dessin illisible est écarté et compté. Plus de 2 000 objets, ou plus de 1 Mio de JSON, passe pour une erreur : rien ne part. **Une panne du calque ne retarde ni ne bloque jamais l'envoi des `.rrlog`** : le journal dit pourquoi (une ligne, `calque`), la passe suivante réessaie. Si la Ready Room répond `403` ou `404` (le calque n'est pas activé pour cette instance, ou la Ready Room est plus ancienne), le script attend une heure avant de réessayer (l'heure du dernier refus est la seule chose qu'il écrit, dans `calque\etat.json`, à côté du script).

**Les réglages** (dans `readyroom_envoi.json` ; l'assistant les écrit pour vous ; une valeur absente ou hors forme vaut le défaut et ne fait jamais refuser la configuration par le script) :

| clé | valeurs | effet |
|---|---|---|
| `bg_actif` | `false` (défaut), `true` | `true` : le calque est lu et envoyé à chaque passe. |
| `bg_dossier` | un chemin complet | le dossier qui contient le fichier de configuration de Battleground (souvent `DCSBattleground.json` ou `config.json`). |
| `bg_coalition` | `"blue"`, `"red"` (pas de défaut) | la coalition dont les dessins sont envoyés. |
| `bg_psql` | un chemin complet (facultatif) | le `psql.exe` à utiliser, si le registre ne le trouve pas. |

**Dans l'assistant.** Un cadre « Dessins de Battleground », sous la rangée de la mise à jour : la case « Envoyer les dessins de Battleground à la Ready Room » (décochée), le dossier qui contient le fichier de configuration de Battleground (souvent `DCSBattleground.json` ou `config.json`) avec **Parcourir…**, le choix **Bleue / Rouge** (aucun choisi au départ) et **Essayer la lecture**. Le champ, le choix et le bouton sont grisés tant que la case est décochée. Sous le dossier, une ligne le vérifie, sans se connecter à la base : le nom du fichier de configuration trouvé (par exemple « DCSBattleground.json trouvé »), la base sous la forme `compte@hôte:port/base` (jamais le mot de passe), le serveur DCS de cette instance trouvé ou non dans `servers`, `psql` trouvé ou « psql introuvable ». **Essayer la lecture** fait tout ce que fait une passe jusqu'au JSON, **n'envoie rien et n'écrit rien**, et dit « 12 dessins de la coalition bleue prêts à partir (1 ignoré) » ou pourquoi elle ne peut pas. La ligne dit aussi si le dossier d'images de Battleground est trouvé (« dossier d'images trouvé », « dossier d'images introuvable : <chemin> » ou « pas de dossier d'images dans la configuration (assets_path_external) »), et **Essayer la lecture** ajoute « · 3 images (1 ignorée) » ou « · sans images » à sa réponse (elle lit et hache les images comme une passe, et n'envoie rien). **Réglages en place** et les infobulles de la ligne « Envoi » listent les quatre clés, avec « (défaut : …) » pour une clé absente.

## 10. Les demandes de la Ready Room (facultatif, éteint par défaut)

Depuis la version 1.7.0, le script d'envoi peut laisser votre Ready Room lui **demander** trois choses, au lieu d'attendre le passage suivant. **Il ne fait rien tant que vous ne cochez pas la case dans l'assistant** (`ordres`, `false` par défaut) ; décochée, la passe du script est exactement celle de la 1.6.0 : aucun appel, les mêmes lignes de journal, le même code de sortie.

**La case.** Dans l'assistant, sous la rangée de la mise à jour : « Accepter les commandes de la Ready Room » (décochée). Elle s'écrit comme les réglages de la mise à jour, dans `readyroom_envoi.json`, et le résumé dit « Commandes de la Ready Room : oui » ou « non ».

| clé | valeurs | effet |
|---|---|---|
| `ordres` | `false` (défaut), `true` | `true` : pendant la passe périodique, une fois la vérification de mise à jour faite, le script ouvre un canal vers votre Ready Room et répond à ses demandes. Une valeur absente ou mal formée vaut `false`, et ne fait jamais refuser la configuration par le script. |

**Les trois demandes, et seulement elles.**
- `rrlog` : envoyer tout de suite les enregistrements terminés, par la passe même du script (le même code, les mêmes règles et les mêmes marqueurs que la passe de 5 minutes). La réponse donne les compteurs : envoyés, sans joueur, refusés, échecs, en cours.
- `agent-maj` : jouer tout de suite l'étape de mise à jour du §8, **avec vos réglages** (`maj_mode`, `maj_pilotage`) : la Ready Room ne peut rien installer que vos réglages n'autorisent déjà, et l'adresse d'une archive n'est toujours jamais donnée par elle. La réponse donne l'état de la mise à jour après coup. Si une version a été installée, le canal se ferme après la réponse.
- `agent-version` : donner la version installée et l'état de la mise à jour, rien d'autre n'est fait.

Toute autre demande reçoit la réponse « refusé » (« ordre inconnu de cette version »). Une demande qui échoue reçoit « échec » avec le seul type de l'erreur ; une panne du canal ne change jamais le code de sortie de la passe, ni les marqueurs, ni l'état de la mise à jour.

**Comment ça marche.** C'est un appel d'attente (long polling), seulement dans la passe périodique (jamais à l'arrêt de Windows), après les `.rrlog`, le calque Battleground et la vérification de mise à jour. Le script fait un `GET` sur l'adresse de votre configuration, son dernier segment `rrlog` remplacé par `ordres`, suivi de `?attente=25`, avec le même jeton et les en-têtes `X-RR-Agent-Version`, `X-RR-Agent-Mode`, `X-RR-Agent-Pilotage` et `X-RR-Agent-Ordres` (les types qu'il connaît : `rrlog,agent-maj,agent-version`). La Ready Room garde l'appel 25 secondes au plus ; si elle a des demandes, elle les donne (10 au plus par réponse, 64 Kio au plus ; une demande au-delà de la dixième n'est pas exécutée, elle reçoit la réponse « refusé » : la Ready Room n'en envoie jamais plus de dix), et le script rappelle aussitôt. Les redirections ne sont pas suivies. Le délai d'un appel est de 35 secondes au plus, ramené au temps restant jusqu'à 285 secondes depuis le départ du passage, et aucun appel ne commence si ce délai serait de moins de 20 secondes. Une réponse `204`, ou n'importe quelle panne (`5xx`, pas de réponse, aucune réponse dans le délai), est suivie d'une pause pour que le script n'appelle jamais plus d'une fois toutes les 20 secondes ; un `404`, `401` ou `403` ferme le canal pour cette passe (la Ready Room est plus ancienne, ou refuse le jeton). Chaque demande reçoit sa réponse par un `POST` sur `.../ordres/<identifiant>` avant que la suivante soit prise (15 secondes au plus, jamais après 290 secondes : plus rien ne passe sur le réseau ensuite). Une demande remise mais non exécutée (déjà traitée dans ce passage, au-delà de la dixième, canal fermé, plus de 30 dans le passage) reçoit la réponse « refusé » avec la raison, tant que cette règle le permet.

**Combien de temps.** Le canal n'est ouvert que le temps de la passe : il se ferme à 270 secondes, son dernier appel au plus tard vers 290 secondes (aucun `GET` ne commence après 265 secondes, et une demande qui s'exécute commence au plus tard à 270 secondes), avant la passe de 5 minutes suivante (la tâche ne lance jamais deux passes à la fois). Chaque demande a sa limite, pour qu'une longue ne pousse pas la passe au-delà de 300 secondes : `rrlog` n'est pas lancé après 200 secondes (réponse « refusé », « trop tard dans ce passage : redemander »), aucun enregistrement ne commence à être envoyé après 225 secondes et le délai d'un envoi est ramené au temps restant jusqu'à 285 secondes (le détail dit alors « borne atteinte ») ; `agent-maj` n'est pas lancé après 150 secondes, et son téléchargement garde ses 120 secondes. Au plus 30 demandes sont exécutées dans un passage, et un identifiant déjà traité dans le passage est refusé (« deja traite »), pas rejoué. Si la version installée a changé pendant le passage (l'étape de mise à jour en a installé une), le canal ne s'ouvre pas.

**Ce qui sort du serveur.** Le résultat de chaque demande, rien d'autre : son statut (`fait`, `refuse` ou `echec`), un court détail (200 caractères au plus, **jamais un chemin ni un nom de fichier** : les compteurs, l'état de la mise à jour ou le type d'une erreur) et la version de l'agent. Jamais le jeton, jamais le contenu d'un enregistrement. Les en-têtes ci-dessus portent la version, vos deux réglages de mise à jour et la liste des types que le script connaît.

**Le journal.** Une ligne par événement, dans la colonne fichier `ordres` : « canal ouvert », chaque demande (identifiant, type, statut), chaque refus ou panne (le code, ou « aucune réponse » et le type de l'erreur), et « canal fermé : n appels, m ordres (raison) ». Jamais le jeton, jamais un chemin.

**Ce qui ne change pas.** La tâche planifiée et le chargeur sont ceux de la 1.6.0 (révision 1 et `"1"`) : le nouveau fichier `envoi\readyroom_ordres.ps1` est posé par la mise à jour comme les autres. S'il manque ou s'il est cassé, le journal le dit en une ligne et la passe finit comme en 1.6.0. Le format des enregistrements (v6) ne change pas.

## 11. L'état du serveur (facultatif, éteint par défaut)

À partir de la version 1.8.0, le script d'envoi peut dire à votre Ready Room, pour chaque instance DCS où l'agent est installé, si une mission tourne. Rien ne part tant que vous ne cochez pas la case.

**La case.** Dans l'assistant, sur la ligne de la case des commandes : « Transmettre l'état du serveur à la Ready Room » (décochée). C'est la clé `etat` de `readyroom_envoi.json` (`false` par défaut, `true` ; une valeur absente ou hors forme vaut `false`).

**Ce qui part.** Pour chaque instance : le nom de son dossier, le nom du serveur (lu dans `Config\serverSettings.lua`), l'état (en cours, en pause, sans mission, DCS arrêté ou inconnu), depuis quand, le nom de la mission, le **nombre** de joueurs, avec la version de l'agent et l'heure du relevé. **Ne part jamais :** les noms des joueurs, les UCID, les adresses, les mots de passe, les chemins.

**Quand.** Au départ de chaque passe de 5 minutes, avant les enregistrements. Si la case du §10 est cochée aussi, l'état est relu pendant que le script attend les demandes, et envoyé seulement s'il a changé (sinon l'appel d'attente dit juste qu'il est le même, par l'en-tête `X-RR-Agent-Etat`). Il part par `POST` à l'adresse de votre configuration, son dernier segment `rrlog` remplacé par `etat`, 64 Kio au plus.

**Le dossier `etat`.** Case cochée, le script crée `<instance>\Logs\ReadyRoom\etat\` (jamais à travers un lien ou une jonction) ; le hook, qui n'a aucun accès au réseau, y écrit un petit fichier, `etat.txt`, seulement si le dossier existe. Décocher la case retire le fichier et le dossier à la passe suivante, la désinstallation de l'agent aussi. Le script distingue un DCS arrêté d'un DCS en marche à ce que `Logs\dcs.log` est tenu ou non.

**Après une mise à jour**, une instance dit « inconnu » jusqu'à sa mission suivante.

N'hésitez pas à signaler au projet ce qui vous gêne, par l'un de ces trois canaux (les mêmes liens figurent au pied de la fenêtre de l'assistant) :

- le serveur Discord « L'atelier DCS OS » : https://discord.gg/X4h39UFWSp ;
- le courriel : mirabellebenou@ikmail.com ;
- les *Issues* du dépôt public : https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/issues.
