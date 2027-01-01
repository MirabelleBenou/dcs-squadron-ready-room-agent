# Agent serveur Ready Room — v1.10.0 — notice pour l'administrateur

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

**Ce que l'assistant montre des réglages qu'il reprend** (à partir de la 1.3.1). Le champ « Jeton » reste vide exprès : vide veut dire « garder l'actuel ». Dessous, une ligne dit quel jeton est en place, sans survol : *Jeton en place : ••••••••a7Kq — laissez le champ vide pour le garder*. Le jeton est masqué : huit puces, puis ses **4 derniers caractères seulement s'il en compte 12 ou plus** (sinon huit puces seules) ; jamais sa longueur, jamais son début. Le bouton **Afficher**, à droite du champ, montre le jeton en place en clair sur cette ligne, et ce que vous avez saisi dans le champ ; un second clic les masque de nouveau, comme chaque actualisation, un changement de langue et la fermeture de la fenêtre (l'état « affiché » n'est écrit nulle part) ; tant que le jeton est montré, le champ et la petite fenêtre n'offrent ni Ctrl+C ni menu contextuel (un confort, pas une garantie). Le bouton **Réglages en place** (dans la rangée des boutons de mise à jour) ouvre une petite fenêtre en lecture seule : le chemin du fichier de configuration que l'assistant a lu et chaque clé qui s'y trouve (`adresse`, `jeton` masqué, avec son propre bouton **Afficher**, `dossier`, `saved_games`, `purge_jours`, `stable_min`, `borne_extinction_s`, `maj_mode`, `maj_pilotage`, depuis la 1.9.0 `ordres`, `etat` et `pilotage_serveur`, depuis la 1.14.0 `arret_machine`, et depuis la 1.4.0 `bg_actif`, `bg_dossier`, `bg_coalition`, `bg_psql`), une clé absente disant sa valeur par défaut ; sans configuration lisible, elle dit pourquoi. Les infobulles de la ligne « Envoi » donnent les mêmes faits, le jeton masqué. Le diagnostic enregistré ne change pas : le jeton n'y figure jamais, même masqué.

En cas de doute : cliquez sur **Enregistrer le diagnostic** et **joignez le fichier** `diagnostic_<date>.txt` écrit à côté du paquet (la fenêtre en donne le chemin) à votre signalement au projet. **Le jeton n'y figure jamais.** À partir de la 1.10.0, le fichier se termine par le rapport de diagnostic de l'agent, et la fenêtre propose ensuite d'envoyer ce rapport à votre Ready Room (§10). Sans fenêtre, la commande `powershell.exe -NoProfile -ExecutionPolicy Bypass -File assistant\assistant.ps1 -Diagnostic` imprime la partie de l'assistant, sans le rapport, et n'envoie rien.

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
- il écrit ces marqueurs (dans `Logs\ReadyRoom\`), son journal, son verrou et le signal `readyroom_envoi.ceder` (à côté de lui), et le dossier `etat` du §10. L'agent tourne avec les droits du compte qui fait tourner DCS. **Si ce compte est administrateur, la tâche a tous ses droits**, même enregistrée en droits limités : préférez un compte ordinaire pour DCS. **Aucun module à installer. Les seuls autres appels réseau sont la vérification de mise à jour du §8, facultative et éteinte par défaut (un `GET` vers votre Ready Room, et un téléchargement depuis les releases GitHub du projet seulement si vous l'autorisez), le calque Battleground du §9, facultatif et éteint par défaut (un `POST` vers votre Ready Room pour le calque, et un par image qu'elle demande) et, sauf si vous les coupez, les échanges du §10 : l'état du serveur (un `POST`) et un appel d'attente qui va chercher les commandes de la Ready Room (un `GET`, et un `POST` pour le résultat de chaque commande), plus un `POST` du rapport de diagnostic quand il est demandé et, case cochée seulement, le `GET` qui va chercher sur votre Ready Room le fichier d'une mission déposée.** Le jeton n'est écrit qu'une fois, dans sa configuration, et jamais dans le journal.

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
7. **Arrêter.** `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\installer_envoi.ps1 -Desinstaller` retire la tâche ; il ne supprime aucun fichier. Une passe en cours finit seule, en quelques minutes : attendez-la avant de supprimer le dossier `envoi\`. Retirez aussi, s'il est posé, le script d'arrêt de `gpedit.msc`. Vous pouvez ensuite supprimer le dossier `envoi\`.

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

## 10. Ce que l'agent échange avec la Ready Room

Ce chapitre vaut dès que le script d'envoi du §7 est installé. **Lire est permis de base, agir tient à une case.**

**Ce qui part de base**
- les **enregistrements** terminés (§7) ;
- l'**état** de chaque instance DCS où l'agent est installé : le nom de son dossier, le nom du serveur (lu dans `Config\serverSettings.lua`), l'état (en cours, en pause, sans mission, DCS arrêté ou inconnu) et, s'il est inconnu, pourquoi, depuis quand, le nom de la mission, le **nombre de joueurs** et l'heure du relevé ; avec lui (à partir de la 1.11.0), pour chaque instance, la version de l'agent qui tourne, celle qui est posée dans l'instance et, si elles diffèrent ou si DCS est arrêté, ce que la version posée attend (la prochaine mission, le prochain démarrage de DCS, ou un chargement qui a échoué) ;
- la **version** de l'agent, avec vos deux réglages de mise à jour (§8) ;
- pour chaque commande de la Ready Room, son résultat : un statut, un court détail et la version ;
- **seulement quand on le demande**, un rapport de diagnostic (ci-dessous) ;
- **case de pilotage du serveur cochée seulement** (ci-dessous), la liste des missions de chaque instance : leurs noms, jamais leurs chemins.

**Les enregistrements contiennent le nom et l'identifiant DCS (UCID) des joueurs.** L'état du serveur et les résultats des commandes, eux, ne portent jamais : noms des joueurs, UCID, adresses, mots de passe, chemins. Le jeton ne sert qu'à l'authentification.

**Quatre commandes, et elles seules, tant que la case de pilotage du serveur est décochée.** La Ready Room peut demander : envoyer les enregistrements maintenant (`rrlog`), consulter la mise à jour (`agent-maj`, avec vos réglages : elle n'installe rien que vous n'autorisiez déjà), donner la version (`agent-version`), envoyer un rapport de diagnostic (`diagnostic`, à partir de la 1.10.0). Toute autre demande est refusée. La case décrite à la fin de ce chapitre ajoute les commandes de mission. À partir de la 1.11.0, une demande d'envoi des enregistrements, de consultation de la mise à jour ou de diagnostic qui arrive trop tard dans un passage est gardée pour le suivant, une à trois minutes plus tard, au lieu d'être refusée ; le script note son identifiant, son type et son heure d'arrivée dans `readyroom_envoi.ordres`, à côté de lui (30 au plus, abandonnées après 15 minutes).

**La tâche reste en marche presque en continu.** Après sa passe, le script attend les commandes (un `GET` d'attente vers votre Ready Room, jamais un port ouvert chez vous) jusqu'à 4 min 30 s après son départ, puis la tâche de 5 minutes reprend. L'envoi à l'arrêt de Windows et « Lancer une passe » de l'assistant reprennent la main en quelques secondes quand le script attend une commande : ils posent à côté du script le petit fichier `readyroom_envoi.ceder`, et le canal se ferme. Pendant une passe ou une commande, l'extinction et l'assistant attendent 15 s au plus, puis renoncent. Pour l'état, le script crée `<instance>\Logs\ReadyRoom\etat\` (jamais à travers un lien ou une jonction) ; le hook, sans accès au réseau, y écrit `etat.txt`. Après une mise à jour, une instance peut dire « inconnu » jusqu'à sa mission suivante.

**Le rapport de diagnostic** (à partir de la 1.10.0). Un texte en lecture seule, en anglais, pour dépanner un serveur d'accès difficile. Il ne quitte le serveur que si on le demande : par la commande `diagnostic` (`"ordres": false` la coupe), ou par **Enregistrer le diagnostic** dans l'assistant, qui ajoute le rapport à son fichier puis demande s'il faut aussi l'envoyer (**Non** est présélectionné ; seul le rapport part, pas le reste du fichier ; `"ordres": false` ne concerne pas l'assistant). Il part avec votre jeton, 256 Kio au plus (les plus vieilles lignes de journal sont coupées d'abord).

- **Ce qu'il contient :** les versions (paquet, script d'envoi, Windows, PowerShell) ; vos réglages d'envoi sans le jeton ; la tâche planifiée ; les 300 dernières lignes de `readyroom_envoi.log` ; et, pour chaque instance où l'agent est installé : son état et sa cause, `etat.txt`, `erreur.txt`, `api.txt`, si DCS tient `dcs.log` et quand il a été écrit, les lignes de `dcs.log` écrites par l'agent (les 20 premières et les 80 dernières), les 40 fichiers les plus récents de `Logs\ReadyRoom` (nom, taille, date), la version de l'agent du dernier enregistrement et, à partir de la 1.11.0, les versions de l'agent (qui tourne, posée, attendue).
- **Ce qu'il ne contient jamais :** le reste de `dcs.log`, le contenu d'un enregistrement (hors cette version de l'agent), le jeton, les mots de passe, les UCID, les adresses IP, les noms de compte ou de machine. Un filtre les remplace par `[masque]` sur le texte fini ; si le filtre échoue, le rapport n'est ni envoyé ni écrit. Les noms de mission et d'instance peuvent y figurer.

**Un état inconnu dit pourquoi** (à partir de la 1.10.0) :

| Cause | Ce que ça veut dire |
|---|---|
| `attend-mission` | l'instance tourne encore avec un agent plus ancien : il attend sa prochaine mission |
| `erreur-hook` | l'agent dans DCS n'arrive pas à écrire l'état (voir `erreur.txt`) |
| `fige` | DCS tourne et n'a pas donné son état depuis plus de 2 minutes |
| `dossier` | le dossier d'état est refusé (lien ou jonction) |
| `illisible` | `dcs.log` ne se lit pas |
| `sans-fichier` | DCS tourne, aucun état n'a été écrit, et il n'y a rien de plus à dire |

**`erreur.txt` et `api.txt`** (à partir de la 1.10.0), dans `Logs\ReadyRoom\etat\`. Quand l'agent dans DCS n'arrive pas à écrire l'état, il écrit pourquoi dans `erreur.txt` (une ligne : heure, version de l'agent, étape, message), réessaie chaque minute, et retire le fichier dès qu'il y arrive. À chaque début de mission, il écrit aussi `api.txt`, une ligne qui dit quelles fonctions serveur de DCS existent chez vous, et ce qu'y rendent une écriture, une fermeture et un renommage réussis (essayés sur un fichier à lui, retiré aussitôt) ; il n'appelle aucune fonction serveur pour cela.

**Couper.** Dans `readyroom_envoi.json` : `"ordres": false` pour les commandes, `"etat": false` pour l'état (le dossier `etat` est alors retiré à la passe suivante). Une clé absente vaut `true` ; une valeur qui n'est ni `true` ni `false` vaut `false`. Un choix déjà écrit est gardé, et l'assistant n'y touche pas. Les enregistrements et la mise à jour gardent leurs propres réglages (§7, §8).

**La case « Piloter le serveur depuis la Ready Room »** (assistant, décochée ; clé `pilotage_serveur`, `false` par défaut). **Cochée, elle laisse la Ready Room agir sur les missions** (à partir de la 1.11.0). Une case déjà cochée depuis la 1.9.0 prend effet avec cette version. Elle permet, et rien d'autre :
- charger une mission de la liste du serveur ;
- relancer la mission en cours ;
- la mettre en pause et la reprendre ;
- l'arrêter ;
- régler la **pause automatique** (à partir de la 1.12.0, ci-dessous) ;
- **déposer une mission** sur le serveur et **en supprimer une** (à partir de la 1.13.0, ci-dessous).

DCS lui-même (démarrer, arrêter) arrivera avec des versions suivantes.

**Déposer et supprimer une mission** (à partir de la 1.13.0). **Une mission porte des scripts : déposer une mission, c'est faire exécuter du code dans DCS. La Ready Room le réserve à ses administrateurs, aux chefs d'escadrille et à leurs adjoints.**

- **Déposer.** Un fichier `.miz` de 100 Mo au plus va dans le dossier `Missions` de l'instance et rejoint la liste du serveur. Il n'est pas chargé. Le script le télécharge depuis votre Ready Room, puis vérifie sa taille, sa somme de contrôle et que c'est bien une mission avant de le mettre en place. Un fichier déjà là n'est remplacé que si vous le demandez.
- **Supprimer.** La mission sort de la liste du serveur et son fichier va dans la corbeille.
- **La corbeille** est `Missions\ReadyRoom-corbeille`, sur le serveur. Un fichier supprimé ou remplacé y reste 30 jours ; l'agent efface ensuite les siens, une fois par jour, case cochée. La désinstallation n'y touche pas. Pour reprendre un fichier, retirez de son nom `.corbeille` et la date.
- **Avec DCSServerBot**, la suppression se fait depuis le bot, parce qu'il suit la liste par place : la Ready Room la refuse. Le dépôt et le remplacement restent possibles, sauf pour une mission que le bot a déjà chargée : elle se remplace depuis le bot, qui garde sa propre copie, et la Ready Room la refuse. La Ready Room est prévenue que le bot est là.
- **Restent à leur place** les fichiers hors du dossier `Missions` de l'instance, utilisés par une autre instance, ou tenus par Windows : la mission sort de la liste, le fichier ne bouge pas.
- **Ce qui est refusé :** supprimer ou remplacer la mission en cours ; supprimer la mission de départ du serveur (celle que `serverSettings.lua` désigne ; la remplacer reste permis quand elle ne tourne pas) ; un nom de plus de 100 caractères, avec un séparateur de dossier ou un caractère interdit par Windows, un nom réservé, ou fini par un point ou un espace ; un fichier de plus de 100 Mo ou qui n'est pas une mission ; un nom déjà pris, sans demande de remplacement ; une place insuffisante sur le disque ; un dossier `Missions` absent, ou qui est un lien ou une jonction ; et tout dépôt ou suppression quand DCS est arrêté.
- **DCS oublie ces changements quand il s'arrête.** L'agent les refait à chaque démarrage de DCS, sans écrire dans `serverSettings.lua`. Case décochée, il cesse, et les fichiers restent où ils sont.

**La pause automatique** (à partir de la 1.12.0). Elle se règle depuis la Ready Room, instance par instance, et dit si la mission se met en pause toute seule. Quatre choix :

| Choix | Ce que fait l'agent |
|---|---|
| **réglage de DCS** (par défaut) | rien : DCS se comporte comme il est réglé |
| **jamais** | la mission est remise en cours |
| **sans joueur** | en pause quand personne n'est connecté, en cours dès qu'un joueur arrive |
| **au chargement** | une mission qui se charge se met en pause ; l'arrivée du premier joueur et le départ du dernier la laissent comme elle était |

L'agent applique le choix dans DCS dès qu'il le reçoit, puis quand une mission se charge, quand le premier joueur arrive et quand le dernier part. À chacun de ces moments il le tient 10 secondes, puis n'y touche plus : une pause ou une reprise demandée depuis la Ready Room l'emporte jusqu'au moment suivant. La règle se pose aussi quand DCS est arrêté, et reste en place d'une mission à l'autre. **L'agent ne modifie pas `serverSettings.lua`**, et le réglage propre de DCS (`resume_mode`) reste celui de DCS.

**Les joueurs sont prévenus.** Quand des joueurs sont connectés, la Ready Room peut demander un préavis de 1 ou 5 minutes : il s'affiche au chat et à l'écran, puis de nouveau 1 minute et 10 secondes avant la fin. La commande peut être annulée jusque-là, et s'exécute tout de suite si le dernier joueur part.

**Garde-fous.** Seule une mission de la liste du serveur peut être chargée. Une commande est refusée si la mission n'est plus celle vue dans la Ready Room. Une commande que DCS ne prend pas en 15 secondes est abandonnée, jamais jouée plus tard. `serverSettings.lua` est lu, jamais écrit.

**Ce qui part en plus, case cochée seulement :** les noms des missions de la liste (100 au plus), jamais leurs chemins, et laquelle tourne ; le résultat de chaque commande de mission ; et, avec l'état, si l'instance peut être pilotée à l'instant et sa règle de pause automatique.

**Comment ça marche.** Le script crée `<instance>\Logs\ReadyRoom\commande\` (jamais à travers un lien ou une jonction). L'agent dans DCS, sans accès au réseau, y lit l'ordre et y écrit le résultat ; sans ce dossier, il ne fait rien de tout cela. Une instance se pilote à partir de sa première mission jouée avec le nouvel agent. Les commandes de mission arrivent par le canal de commandes : avec `"ordres": false`, aucune n'arrive.

**Couper.** Décochez la case (ou mettez `"pilotage_serveur": false`). Tant que le script attend les commandes, cela prend effet en quelques instants ; sinon quand il regarde de nouveau, au plus tard à sa passe suivante (dans les 5 minutes, ou tout de suite avec **Lancer une passe** dans l'assistant). Un ordre pas encore joué, même annoncé aux joueurs, est alors refusé ; d'ici là, il peut encore s'exécuter. Un chargement de mission déjà lancé n'est pas défait. La règle de pause automatique est effacée : case recochée, elle repart du réglage de DCS. Le dossier `commande` est retiré une fois que les résultats de ce qui a été joué sont arrivés à votre Ready Room (15 minutes au plus) ; d'ici là, rien de ce qu'il contient ne peut être joué. Avec `"ordres": false`, il est retiré tout de suite. La désinstallation retire aussi le dossier.

**La case « Arrêter la machine depuis la Ready Room »** (à partir de la 1.14.0 ; assistant, sous la précédente, décochée ; clé `arret_machine`, `false` par défaut). Elle ne vaut qu'avec « Piloter le serveur » : grisée sans elle, et la décocher décoche la seconde. Une mise à jour ne la coche jamais. **Cochée, elle laisse la Ready Room éteindre la machine du serveur** (Windows seulement) ; la Ready Room le réserve à ses administrateurs, aux chefs d'escadrille et à leurs adjoints.

**Une machine éteinte ne se rallume pas depuis la Ready Room.** Il faut y aller, ou avoir prévu un autre moyen de la rallumer.

Le déroulé :

1. **Préavis** (aucun, 1 ou 5 minutes) : les joueurs sont prévenus au chat et à l'écran. La commande peut être annulée jusqu'à la fin du préavis, qui finit aussitôt si le dernier joueur part.
2. **Fermeture de DCS**, sur chaque instance où l'agent est installé, par l'agent dans DCS. Un DCS qui ne répond plus, ou qui n'est pas fermé au bout de 60 secondes, voit son processus terminé : le sien seulement. Si le script ne peut pas le reconnaître à coup sûr, il n'en termine aucun et passe à la suite.
3. **Envoi des enregistrements**, 150 secondes au plus (moins si `borne_extinction_s` est plus petit). Ce qui ne part pas partira au prochain démarrage.
4. **Arrêt complet de Windows**, avec 30 secondes de délai. **Les autres programmes ouverts se ferment sans enregistrer.**

Pendant ce temps, ni envoi ordinaire, ni mise à jour, ni autre commande.

**Ce qui est refusé, sans que rien ne soit touché :** la case décochée ; un compte qui n'a pas le droit d'éteindre Windows ; un arrêt sans préavis demandé alors que des joueurs que la Ready Room ne montrait pas sont connectés ; un préavis demandé quand des joueurs sont sur une instance dont l'agent dans DCS est encore antérieur à la 1.14.0 (il ne saurait pas les prévenir : attendez sa prochaine mission) ; un arrêt déjà en cours, ou une commande arrivée depuis plus de 2 minutes.

**Le droit d'éteindre.** Le compte de la tâche doit avoir le droit « Arrêter le système ». Il est d'ordinaire présent sous Windows 10 et 11 ; sous Windows Server, un compte ordinaire peut ne pas l'avoir. Sans lui, la commande est refusée.

**Dans le doute, la machine reste allumée.** Si le script est interrompu en cours de route, si Windows redémarre, ou si la machine est mise en veille pendant le préavis, l'ordre est abandonné. L'ordre en cours est noté dans `readyroom_envoi.arret`, à côté du script. Pour couper : décochez la case ; tant que le préavis court, l'arrêt est alors abandonné. La fermeture commencée, plus rien ne l'arrête depuis la Ready Room.

N'hésitez pas à signaler au projet ce qui vous gêne, par l'un de ces trois canaux (les mêmes liens figurent au pied de la fenêtre de l'assistant) :

- le serveur Discord « L'atelier DCS OS » : https://discord.gg/X4h39UFWSp ;
- le courriel : mirabellebenou@ikmail.com ;
- les *Issues* du dépôt public : https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/issues.
