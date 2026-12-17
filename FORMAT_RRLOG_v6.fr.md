# Format `.rrlog` — version 6

*[English version](FORMAT_RRLOG_v6.md)*

*Livré avec l'agent `readyroom_agent.lua` 1.2.0 (la version 6 du format est introduite par l'agent 1.2.0 ; la version 5 l'avait été par l'agent 1.1.0). Il remplace `FORMAT_RRLOG_v5.fr.md`. La première partie est le format ; la deuxième dit ce qui change avec la version 6, puis avec la version 5, puis avec l'agent 0.2.0, puis depuis la version 3, puis depuis la version 2, puis depuis la version 1 ; la troisième fixe les précisions d'implémentation de l'agent 1.2.0 ; la dernière dit où trouver, dans un `.rrlog`, ce que le moteur du Débrief lit dans un `debrief.log`.*

**Un lecteur reconnaît la version au 2ᵉ champ de la ligne `H`** : `1` pour un fichier de la v0.1, `2` pour un fichier de la v0.1.1, `3` pour un fichier de la v0.1.2, `4` pour un fichier de la v0.1.3, de la v0.2.0 ou de la v1.0.0, `5` pour un fichier de la v1.1.0, `6` pour un fichier de la v1.2.0 (l'agent est dit au 3ᵉ champ).

## Le format `.rrlog`, version 6

**Texte UTF-8, une ligne par enregistrement, champs séparés par une tabulation, type en premier champ.** Dans les
noms, toute tabulation ou fin de ligne est remplacée par une espace. `t` est le temps de mission en secondes
(`timer.getTime()`, trois décimales). Les positions sont dans le repère DCS en mètres : `x` vers le nord, `z` vers
l'est, `alt` est le `y` de DCS. **Les champs nouveaux des versions 2, 4, 5 et 6 ont été ajoutés en fin de ligne** (la version 3 n'en ajoute aucun), jamais au milieu : dans
les lignes `H`, `O`, `E`, `P` et `F`, les champs des versions précédentes gardent leur rang.

| type | champs, dans l'ordre | quand |
|---|---|---|
| `H` | `rrlog`, **`6`**, version de l'agent (`1.2.0`), nom de la mission, théâtre (`env.mission.theatre`), date de mission `AAAA-MM-JJ` (`env.mission.date`), heure de départ en s (`env.mission.start_time`), date réelle UTC ISO 8601 du départ, **`enregistrement`** (l'identifiant de l'enregistrement, le même pour toutes ses parties : le nom du fichier de la première partie, sans `.rrlog`), **`partie`** (1, 2, 3...) — 11 champs | une fois, en tête de chaque partie |
| `C` | `x`, `z`, latitude, longitude — par `coord.LOtoLL` | 9 lignes en tête : une grille 3 × 3 de pas 100 km autour de (0, 0) — **ou aucune, si l'agent s'est endormi avant d'avoir rien reçu de la mission (voir `Z`)** |
| `J` | `t`, date réelle UTC, action (`connexion` · `slot` · `deconnexion` · `reprise`), id réseau, nom, ucid, côté, slot (**tel que DCS le donne : `<slot du pilote>_2` est le second siège d'un appareil multiplace**) — **le nom n'est jamais vide** | hook : `onPlayerConnect`, `onPlayerChangeSlot`, `onPlayerDisconnect` |
| `O` | `t`, `id_`, id de mission ou vide, catégorie (`avion` · `helico` · `sol` · `mer` · `statique` · `arme` · **`decor`**), type (`getTypeName`), nom, coalition, pays, groupe, joueur ou vide, **catégorie de l'arme (`desc.category`), catégorie de missile (`desc.missileCategory`), guidage (`desc.guidance`)** | à la première rencontre de l'objet, avant son premier `P` ; **ou, pour un avion ou un hélicoptère qui naît, à l'évènement de naissance** ; **pour un objet `decor` (un objet de la carte : un arbre, un bâtiment, un mur…), au premier évènement de la partie qui le cite, juste avant la ligne `E` de cet évènement, au même `t` — il n'est jamais suivi : ni `P`, ni `D`, ni `A`** ; **un `id_` qui renaît (voir plus bas) reçoit une `O` neuve** |
| `P` | `t`, `id_`, `x`, `z`, `alt`, cap en degrés (0 à 360, entier), vitesse en m/s (une décimale), **`agl` : hauteur au-dessus du sol en m (entier ; avions, hélicoptères et armes suivies (missiles, roquettes, bombes), depuis l'agent 1.6.0 ; vide sinon, et vide pour une arme dans un fichier d'un agent plus ancien)** — 9 champs | relevé ; **pour un avion ou un hélicoptère, pas de relevé tant qu'il est immobile (voir les précisions)** |
| `E` | `t`, code, nom de l'évènement (`world.event`, nom inversé), `id_` de l'initiateur, `id_` de la cible, `id_` de l'arme, type d'arme, lieu (base), `x`, `z`, `alt` de l'initiateur, `x`, `z`, `alt` de la cible, **joueur de l'initiateur, joueur de la cible, obus restants à l'initiateur**, **vie de la cible, vie initiale de la cible (`S_EVENT_HIT` seulement)** — champ vide si absent | chaque évènement de `world.addEventHandler`, **en mode `evenements` comme en mode `complet`** |
| `D` | `t`, `id_` | quand un objet suivi n'existe plus |
| **`M`** | direction et vitesse du vent au sol, à 2 000 m, à 8 000 m ; température au sol ; QNH ; nuages : base, épaisseur, densité, préréglage ; visibilité ; brouillard : actif, visibilité, épaisseur ; poussière : active, densité ; turbulence au sol — **19 champs, valeurs brutes de `env.mission.weather`** | **une seule fois, juste après les lignes `C`** (comme `C`, absente si l'agent s'est endormi avant d'avoir rien reçu de la mission) |
| **`A`** | `t`, `id_`, moment (`debut` · `decollage` · `atterrissage` · `fin`), carburant (`getFuel`, trois décimales), emport (`getAmmo` : `type=nombre` séparés par `;`, ou vide) | **avions et hélicoptères seulement** : à leur annonce, à chaque décollage, à chaque atterrissage, et à leur fin (une fois) ; les deux modes |
| `S` | date réelle UTC, `t`, images/s moyennes, plus long intervalle entre deux images en ms, ms passées dans l'agent côté hook sur la minute, plus longue relève en ms, objets suivis, lignes écrites, octets écrits | chaque minute réelle, **jusqu'à la fin de la mission, y compris après `Z`** |
| **`Z`** | date réelle UTC, `t`, cause | **une seule fois, à la mise en sommeil de l'agent** |
| `F` | date réelle UTC, `t`, raison (**`fin`** ou **`partie`**), totaux par type de ligne, **cause** (`vide` ou `duree` pour la raison `partie`, vide pour `fin`) | **une fois, à la fin de la mission, ou à la fin d'une partie** |

**Règles de cohérence.**
- Un `id_` n'a de `P` qu'après son `O`, et plus aucun `P` après son `D`, **jusqu'à une `O` neuve du même `id_`** : DCS réutilise parfois l'`id_` d'un objet détruit pour un objet neuf, que l'agent suit comme un autre objet (voir « Un `id_` qui renaît »). **Une `O` d'un `id_` déjà annoncé et pas encore mort n'existe pas.**
- **Un `id_` `decor` n'a qu'une `O` par partie et rien d'autre en propre : ni `P`, ni `D`, ni `A`.** Cette `O` précède le premier `E` de la partie qui cite l'`id_` (comme initiateur ou comme cible), au même `t`.
- **Après `Z`, plus aucune ligne `C`, `M`, `O`, `P`, `E`, `D`, `A`.** Seules `S` et `J` continuent, puis `F`.
- **`M` paraît au plus une fois, juste après les `C`.** Une ligne `A` ne concerne qu'un `id_` d'avion ou d'hélicoptère ; un `id_` a au plus un `debut` et une `fin` **par vie**.
- `H` est la première ligne, `F` la dernière ; `Z` paraît au plus une fois.
- **Une partie est valide seule.** Toutes les parties d'un enregistrement ont le même `enregistrement` ; leurs `partie` valent 1, 2, 3... sans trou ; toute partie sauf la dernière se termine par `F` raison `partie`, la dernière par la raison `fin`.

---

## Ce qui change avec la version 6

**Trois choses sont nouvelles, et aucun type de ligne ne s'ajoute.** (1) **La ligne `O` reçoit une catégorie, `decor`** : elle garde ses 14 champs, dans le même ordre. (2) **La ligne `P` reçoit un 9ᵉ champ, `agl`, en fin de ligne.** (3) **Un `id_` peut renaître** : une `O` d'un `id_` déjà annoncé est permise après sa `D`. Un réglage s'ajoute, `DECOR_MAX`.

| | version 5 (agent 1.1.0) | version 6 (agent 1.2.0) |
|---|---|---|
| `H` | 2ᵉ champ `5`, agent `1.1.0` | 2ᵉ champ **`6`**, agent **`1.2.0`** (les 11 champs de la version 5 ne changent pas) |
| `P`, champs | 8 champs, le dernier est la vitesse | **9 champs** : les mêmes 8, puis **`agl`**, la hauteur au-dessus du sol en m (entier) — `alt − land.getHeight` au point du relevé pour un avion, un hélicoptère ou une arme suivie (missile, roquette, bombe), **depuis l'agent 1.6.0** ; **vide** pour une arme dans un fichier d'un agent plus ancien ; **vide** pour tout autre objet |
| `O`, catégorie | `avion` · `helico` · `sol` · `mer` · `statique` · `arme` | les mêmes, plus **`decor`** |
| `O` d'un objet de la carte (le décor) | **aucune** : l'`id_` d'une ligne `E` n'a pas de `O` | **une `O` `decor` par partie** où l'objet est cité, juste avant le premier `E` qui le cite, au même `t` (mode `complet` seulement) |
| `O` d'un `id_` déjà annoncé | refusée : un `id_` n'est annoncé qu'une fois | **permise après la `D` de cet `id_`** : elle ouvre une vie neuve (`P`, `A` `debut` et `fin`, `D`) |
| réglages | — | **`DECOR_MAX`** (2000 par défaut) : le plus d'`O` `decor` **par partie** |
| les autres lignes, les autres champs | | **inchangés** (la décision « immobile » d'un aéronef ne regarde pas `agl`) : un fichier de la version 6 est un fichier de la version 5 plus ses `O` `decor`, le champ `agl` en fin de ses `P`, les `O` des `id_` qui renaissent, et la ligne `H` (le total `O` de `F` et les comptes de lignes et d'octets de `S` incluent les ajouts) |

**La ligne `O` de catégorie `decor`** (un objet de la carte : bâtiment, arbre, mur…). Mode `complet` seulement.
- **Quand** : à chaque évènement, pour l'initiateur puis la cible, si l'objet n'a pas encore de `O` **dans cette partie** et que `getCategory()` (première valeur, sous `pcall`) vaut `Object.Category.SCENERY` : une ligne `O`, **juste avant la ligne `E` de cet évènement, au même `t`**. Un évènement suivant sur le même objet n'en écrit pas d'autre.
- **Champs** : `t`, `id_` (celui de la ligne `E`), `getID()` ou vide, **`decor`**, `getTypeName()`, `getName()`, puis **les champs 7 à 13 vides** (coalition, pays, groupe, joueur, les trois champs d'arme). Rien d'autre n'est lu.
- **Jamais suivi** : ni `P`, ni `D`, ni `A` ; pas compté dans « objets suivis » de `S`.
- **Partie** : un objet de décor n'est **pas repris en tête** d'une partie neuve (il n'est pas suivi). S'il est cité de nouveau dans la partie n, il y reçoit **une nouvelle `O`** avant son premier `E` de cette partie : chaque partie se lit seule. Le même `id_` peut donc avoir une `O` `decor` dans plusieurs parties d'un enregistrement.
- **`DECOR_MAX`** (réglage, 2000 par défaut) : au plus `DECOR_MAX` lignes `O` `decor` **par partie** ; au-delà, plus de nouvelle `O` `decor` dans la partie, un avertissement unique dans `dcs.log` (un par partie qui atteint la borne), les `E` inchangés. Un `id_` cité sans `O` reste ce qu'il était en version 5 : une cible sans `O`.
- *Les valeurs réelles de `getTypeName`, `getName` et `getID` pour le décor ne se sauront qu'à l'essai sur un serveur.*

**`agl`, 9ᵉ champ de `P`** : la hauteur au-dessus du sol en mètres, entier, `alt − land.getHeight({x = x, y = z})` au point du relevé (le `y` de `land` est le `z` de DCS), avec l'arrondi d'`alt`. **Avions, hélicoptères et armes suivies (missiles, roquettes, bombes), depuis l'agent 1.6.0** (vide pour une arme dans un fichier d'un agent plus ancien) ; **vide** pour le sol, la mer, un statique, et vide pour un aéronef ou une arme si `land.getHeight` manque, échoue ou ne rend pas un nombre fini (tout est sous `pcall`). Négatif possible, rien n'est borné. Calculé seulement pour un `P` qui s'écrit : `land.getHeight` n'est jamais appelée pour un relevé qui ne s'écrit pas ; le dernier relevé à l'arrêt, écrit quand l'aéronef repart, garde l'`agl` de son point ; le premier `P` d'un objet repris en tête de partie a le sien. La décision « immobile » ne regarde pas `agl`. En mode `evenements`, il n'y a pas de `P`. La Ready Room s'en sert pour prolonger jusqu'au sol le dernier relevé d'une arme. *Non vérifié en mission : au-dessus de la mer (supposé `agl` = `alt`), en relief raide, pour un hélicoptère posé (voisin de 0 attendu).*

**Un `id_` qui renaît.** DCS réutilise parfois l'`id_` d'un objet détruit pour un objet neuf (un avion `D` à t = 280, un autre appareil né sous le même `id_` à t = 393). L'agent suit alors l'objet neuf **comme un autre objet** : une `O` neuve (pour un avion ou un hélicoptère, juste après la ligne `E` `S_EVENT_BIRTH`, au même `t` ; pour un autre objet, à sa première rencontre), ses `P`, ses `A` (`debut` et `fin` une fois **par vie**), puis sa `D`. La règle « plus aucun `P` après son `D` » devient « plus aucun `P` après son `D`, jusqu'à une `O` neuve du même `id_` ». Un lecteur coupe l'objet en vies à cette `O`. Un statique (lu une fois, jamais suivi) ne change pas. Une partie neuve redit l'objet neuf à sa place, une seule fois, et jamais l'objet mort. Hors de cette règle : une naissance sous l'`id_` d'un objet encore suivi (pas de `D` écrite) n'est pas couverte par cette version.

**Ce qu'un lecteur de la version 5 doit changer** : accepter `6` au 2ᵉ champ de `H` ; lire une ligne `P` de 9 champs ; accepter la catégorie `decor` en `O`, ou la traiter comme une cible sans `O` (ce qu'était déjà cet `id_` en version 5 : l'objet n'est ni une unité, ni un véhicule, ni un navire, ni un statique, ni une arme, et n'entre dans aucune de ces catégories) ; accepter une `O` du même `id_` après sa `D`, et couper l'objet en vies à cette `O`. Un lecteur qui lit `P` par position ignore le dernier champ ; un lecteur qui exige exactement 8 champs doit en accepter 9. Il continue de lire la version 4 et la version 5 (`P` de 8 champs, pas de `decor`).

---

## Ce qui change avec la version 5

Deux champs sont ajoutés en fin de ligne `H`, un en fin de ligne `F`, et `partie` devient une raison de `F` : **un enregistrement trop long est coupé en parties, chaque partie étant un fichier à part.** Aucun autre type de ligne ne change. Un lecteur de la version 4 qui lit un fichier de la version 5 voit une ligne `H` avec deux champs de trop, une ligne `F` avec un champ de trop et une raison `partie` qu'il ne connaît pas : il doit être mis à jour (`H` et `F` sont les seules lignes qui diffèrent).

| | version 4 | version 5 |
|---|---|---|
| `H` | 9 champs, 2ᵉ champ `4`, agent `1.0.0` | **11 champs**, 2ᵉ champ **`5`**, agent **`1.1.0`** ; en fin de ligne : **`enregistrement`** (l'identifiant de l'enregistrement, le même pour toutes ses parties : le nom du fichier de la **première** partie, sans `.rrlog`) et **`partie`** (1, 2, 3...). Une mission jamais coupée a `partie` = 1 |
| `F` | 5 champs, raison `fin` | **6 champs** ; le nouveau dernier champ est la **cause**, vide pour la raison `fin`. Raison nouvelle **`partie`** : la partie se ferme parce qu'on la coupe (l'enregistrement continue dans le fichier suivant) ; causes `vide` et `duree` |

**Quand l'agent coupe.** Au tour de la minute réelle qui écrit la ligne `S` (il tourne aussi quand la mission est en pause), jamais au milieu d'un évènement : tout ce que la mission a rendu est d'abord écrit dans la partie qui se ferme.
- **`vide`** (réglage `VIDE_MIN`, 15 minutes réelles par défaut ; `0` = jamais) : au moins un joueur s'est connecté pendant la partie, **plus aucun joueur n'est connecté**, et cela dure depuis `VIDE_MIN` minutes réelles (horloge UTC, pas le temps de mission `t` : un serveur DCS vide met la mission en pause, `t` reste figé des jours). Un joueur qui revient avant annule le compte. Le serveur lui-même (id réseau 1) n'est pas un joueur. Une partie sans aucune connexion de joueur ne se coupe pas pour cette cause.
- **`duree`** (réglage `DECOUPE_H`, 4 heures de mission par défaut ; `0` = jamais) : la partie a duré `DECOUPE_H` heures de temps de **mission** : un garde-fou pour une très longue séance pleine.

**Par quoi une partie neuve commence** (pour qu'elle se lise seule), au même `t` (le temps de mission à la coupe, souvent figé) : la ligne `H` (`partie` + 1, même `enregistrement`), les 9 lignes `C` et la ligne `M` (reprises telles qu'au départ), puis une ligne `J` d'action **`reprise`** (jamais `connexion`) pour chaque joueur présent à cet instant, puis, en mode `complet`, une ligne `O` et un premier `P` pour **chaque objet suivi encore en vie** (avions, hélicoptères, véhicules, navires, armes en vol, et les objets statiques qui existent encore), dans l'ordre où ils ont été annoncés la première fois. **Un objet `decor` n'est pas repris** (il n'est pas suivi : voir « Ce qui change avec la version 6 »). Un objet annoncé qui n'existe plus à cet instant reçoit son `O` puis, aussitôt, son `D`. **Ce qu'une partie neuve ne reprend pas** : les lignes `A` (elles restent dans la partie où le moment a eu lieu), les `E` passés, la ligne `Z` (un sommeil continue dans la partie où il est écrit ; la partie suivante ne le connaît pas). En mode `evenements`, une partie neuve commence par `H`, `C`, `M` et les lignes `J` (ni `O` ni `P`). La partie neuve s'ouvre aussitôt et ses lignes `S` continuent chaque minute réelle.

**Ce que le lecteur fait d'une partie.** La lire **seule** : elle est valide et complète (`H` en tête, `F` en pied, chaque `P` après son `O`, les totaux de `S` comptent les lignes et les octets de ce fichier). Pour suivre un enregistrement dans le temps, **relier ses parties par `enregistrement`, dans l'ordre de `partie`**. Les lignes `J` `reprise` en tête d'une partie (autre que la première) **redisent** les joueurs déjà connectés : ce ne sont pas des connexions, et un lecteur qui compte les connexions ou les vols ne les compte simplement pas. `reprise` ne paraît que dans une partie de numéro 2 ou plus, avant la première ligne qui n'est pas de tête (`H`, `C`, `M`, `J` `reprise`) ; elle a les mêmes champs que les autres lignes `J`. L'envoi compte une `connexion` **ou** une `reprise` pour dire qu'un fichier a eu des joueurs (une partie coupée par `duree` en pleine séance n'a que des `reprise`, et part). La dernière partie d'un enregistrement se termine par `F` raison `fin`, les autres par la raison `partie`. Si DCS s'arrête sans fermer la mission, la dernière partie n'a pas de `F`, comme avant. **Une partie complète l'enregistrement, elle ne le remplace pas.** Les parties d'un même `enregistrement` se mettent **bout à bout** : la partie n prolonge la partie n − 1.
- En tête d'une partie n ≥ 2, les lignes `C` et `M`, les `O`, les `P` au `t` de la coupe et les `J` `reprise` **reprennent l'état** (qui est là, où, qui joue) : ce ne sont ni des naissances, ni des connexions, ni des mouvements nouveaux. Aucune ligne `E` n'est reprise : un évènement n'est écrit qu'une fois, dans la partie où il a lieu.
- `F` de raison `partie` n'est **pas** la fin de la mission : rien ne s'en déduit (ni retour, ni déconnexion).
- Un vol peut traverser une coupe (cause `duree`) : c'est un seul vol. Après une coupe de cause `vide`, aucun joueur n'était là.

**L'envoi** poste chaque partie dès qu'elle est fermée (elle finit par une ligne `F`, quelle qu'en soit la raison), sans attendre la fin de la mission.

---

## Ce qui change avec l'agent 0.2.0

**Le format ne change pas** : la version reste **4**, aucun type de ligne, aucun champ ne s'ajoute ni ne bouge ; seule la version de l'agent, au 3ᵉ champ de `H`, devient `0.2.0`. Un lecteur de la version 4 lit un fichier de la v0.2.0 sans rien changer. Ce qui change, c'est ce que l'agent écrit dans deux cas :

| | agent 0.1.3 | agent 0.2.0 |
|---|---|---|
| `E` `S_EVENT_HIT`, champ 20 (vie initiale de la cible) | `getLife0()` ; **vide** quand il ne répond pas, ce qui est le cas des véhicules au sol et du décor sur le serveur | `getLife0()` s'il rend un nombre ; **sinon `getDesc().life`** s'il rend un nombre ; sinon vide. Le champ 19 (`getLife()`) ne change pas |
| `J` d'une prise de slot dynamique | DCS appelle deux fois `onPlayerChangeSlot` : la ligne était écrite deux fois, au même `t` | **la seconde n'est pas écrite** (règle ci-dessous) |

Le script d'envoi (`envoi/readyroom_envoi.ps1`) ne lit un `.rrlog` que pour le poster tel quel (il y cherche seulement une ligne `J` de type `connexion` et, pour savoir si le fichier est fini, une dernière ligne `F`) ; il n'écrit jamais dans un `.rrlog`.

---

## Ce qui change depuis la version 3

Deux types de lignes s'ajoutent, deux champs s'ajoutent en fin de ligne `E` ; aucun champ existant ne bouge : un lecteur de la version 3 qui ignore les lignes `M` et `A` et les champs 19 et 20 de `E` lit un fichier de la version 4.

| | version 3 | version 4 |
|---|---|---|
| `H` | 2ᵉ champ `3`, agent `0.1.2` | 2ᵉ champ **`4`**, agent **`0.1.3`** |
| `E` | 18 champs | **20 champs** : vie de la cible et vie initiale de la cible en fin de ligne, sur `S_EVENT_HIT` seulement |
| `M` | n'existe pas | **nouvelle ligne** : la météo de la mission, une fois, juste après les `C` |
| `A` | n'existe pas | **nouvelle ligne** : carburant et emport d'un avion ou d'un hélicoptère, à son annonce, à chaque décollage, à chaque atterrissage et à sa fin |
| `F` | totaux `H=…,C=…,J=…,O=…,P=…,E=…,D=…,S=…,Z=…` | les mêmes, **suivis de `M=…,A=…`** : `H=…,C=…,J=…,O=…,P=…,E=…,D=…,S=…,Z=…,M=…,A=…` |
| après `Z` | plus de `C`, `O`, `P`, `E`, `D` | plus de `C`, `M`, `O`, `P`, `E`, `D`, `A` |
| `J`, `O`, `E` d'un appareil multiplace | (non dit) | **précisé** : le slot d'une `J` est celui que DCS donne (`<slot du pilote>_2` pour le second siège) ; le champ « joueur » de `O` et de `E` nomme le pilote ; l'équipage complet se lit dans les lignes `J` |

---

## Ce qui change depuis la version 2

Aucun champ ne s'ajoute, aucun ne bouge : un lecteur de la version 2 lit un fichier de la version 3. Ce qui change, c'est ce que le fichier contient.

| | version 2 | version 3 |
|---|---|---|
| `H` | 2ᵉ champ `2`, agent `0.1.1` | 2ᵉ champ **`3`**, agent **`0.1.2`** |
| `P` d'un avion ou d'un hélicoptère | un relevé toutes les 2 s, mobile ou non | **un aéronef immobile n'a qu'un relevé par minute** ; quand il repart, son dernier relevé à l'arrêt est écrit avant le premier en mouvement (réglages `SEUIL_AIR_M`, `SEUIL_AIR_CAP`, `GARDE_AIR_S`) |
| `J` | un changement de slot dont la fiche est vide écrivait une ligne vide, et la `deconnexion` n'avait plus rien à reprendre | le changement de slot d'un joueur qui s'en va (fiche vide) **n'écrit rien** ; la `deconnexion` porte nom, ucid, côté et slot ; un passage en spectateur s'écrit avec un slot vide |
| `E` | `t` = `event.time` de DCS, absolu pour les marques de carte | **`t` = temps de mission** pour tous les évènements |

---

## Ce qui change depuis la version 1

| | version 1 | version 2 |
|---|---|---|
| `H` | 2ᵉ champ `1`, agent `0.1` | 2ᵉ champ **`2`**, agent **`0.1.1`** |
| `O` | 11 champs | **14 champs** : catégorie, catégorie de missile, guidage de l'arme en fin |
| `E` | 15 champs | **18 champs** : joueur de l'initiateur, joueur de la cible, obus restants en fin |
| `Z` | n'existe pas | **nouvelle ligne**, à la mise en sommeil |
| `F` | raison `fin` ou `sommeil:<cause>` ; écrite aussi à la mise en sommeil | raison **`fin`** seulement ; **une fois, à la fin de la mission** ; le compte par type inclut `Z` |
| après un sommeil | plus aucune ligne, `F` est la dernière | **`S` et `J` continuent** jusqu'à `F` ; la cause est dans `Z` |
| `C` | toujours 9 lignes | 9 lignes, **ou aucune** si `Z` est là et que l'agent n'a rien reçu de la mission |
| naissance d'un avion | suivi à la prochaine reconstitution des listes (30 s au plus) | **suivi à l'évènement de naissance** |
| noms globaux dans la mission | `RR`, `RR_CFG` | `RRAGENT`, `RRAGENT_CFG` (n'intéresse que l'administrateur qui lit un `dcs.log` ou débogue) |

---

## Précisions d'implémentation (agent v1.2.0)

Ces points complètent la partie « Le format `.rrlog`, version 6 » sans la contredire. Ils décrivent ce que l'agent écrit réellement ; ceux des versions précédentes qui n'ont pas changé sont repris tels quels, pour que ce document se suffise.

**Valeurs numériques**
- `coalition` (champ de `O`) et `côté` (champ de `J`) : l'identifiant numérique DCS — `0` neutre, `1` rouge, `2` bleu. `pays` : l'identifiant numérique DCS du pays.
- `x`, `z`, `alt` (`P`, `E`, `C`) : mètres, arrondis à l'entier ; `agl` (`P`) : mètres, entier, voir « Ce qui change avec la version 6 ». Latitude et longitude (`C`) : six décimales.
- `cap` : entier de 0 à 359 (jamais 360) ; vide si `getPosition()` échoue. `vitesse` : m/s, une décimale ; vide si `getVelocity()` échoue.
- `t` : trois décimales. `S` : images/s et durées en millisecondes avec une décimale, sauf l'intervalle maximal (entier).

**Lignes `O`, `P`, `D`**
- Un objet n'est annoncé (`O`) qu'à sa première lecture réussie, juste avant son premier `P`. Un objet qui n'existe déjà plus à sa première visite n'écrit rien (ni `O`, ni `D`).
- Le champ `joueur` de `O` n'est rempli que pour les avions, hélicoptères et véhicules au sol, et seulement si un joueur occupe l'unité à cet instant ; une prise de slot ultérieure est visible dans les lignes `J` et dans le champ « joueur » des lignes `E`.
- **Naissance.** Sur `S_EVENT_BIRTH` d'un avion ou d'un hélicoptère (catégorie d'unité `desc.category` = 0 ou 1), le collecteur l'ajoute aussitôt à sa liste d'aéronefs et le relève à l'évènement même : son `O` et son premier `P` portent le `t` de l'évènement, et le `P` suivant vient à la cadence normale. La reconstitution suivante des listes ne le double pas (un seul `O`, aucun `P` double au même `t`). Les unités du sol, les navires et les statiques ne sont pas suivis à leur naissance.
- **Armes.** Les champs 12 à 14 de `O` ne sont remplis que pour la catégorie `arme` ; ce sont les nombres DCS `desc.category` (`1` missile, `2` roquette, `3` bombe), `desc.missileCategory` et `desc.guidance`, **vides si DCS ne les donne pas** (une bombe n'a pas de catégorie de missile). Pour tout autre objet, les trois champs sont vides. La correspondance vers la famille d'arme du moteur du Débrief (sous-munitions, armes unitaires…) n'est pas faite par l'agent : elle se fera à l'ingestion.
- Les objets **statiques** sont lus une seule fois (un `O`, un `P`) : leur destruction ultérieure n'écrit pas de `D`. Elle reste visible dans les lignes `E`.
- **Le décor (`decor`).** En mode `complet`, à chaque évènement, l'agent regarde l'initiateur puis la cible ; pour chacun qui n'a pas encore de `O` (ce n'est pas une unité, une arme ou un statique suivi) **dans la partie en cours**, il interroge `getCategory()` (la première valeur rendue : les versions récentes de DCS rendent une catégorie et une sous-catégorie). Un objet est du décor si cette valeur est `Object.Category.SCENERY` ; tout est sous `pcall`, et si `Object.Category`, `SCENERY` ou `getCategory` n'existe pas, ou si l'appel échoue, l'objet n'est pas du décor et rien ne change par rapport à la version 5. Les statiques (`StaticObject`) gardent leur `O` `statique`. Pour un objet du décor, l'agent écrit **une ligne `O`, une seule fois par objet et par partie**, **avant la ligne `E` de l'évènement, au même `t`** (l'initiateur d'abord, puis la cible). Ses champs sont ceux de toute ligne `O` : `t`, `id_` (celui de la ligne `E`), `getID` (vide s'il ne répond pas), **`decor`**, `getTypeName`, `getName`, puis coalition, pays, groupe, joueur et les trois champs d'arme, **tous vides** (jamais lus pour le décor). Les valeurs passent par le même nettoyage que les autres noms. L'agent ne lit rien d'autre de l'objet (sa position est celle que la ligne `E` lit déjà), **ne le suit jamais** (ni `P`, ni liste, ni `D`, ni `A`), et ne le compte pas dans les « objets suivis » des lignes `S`. Un évènement ultérieur sur le même objet dans la même partie (un `S_EVENT_DEAD` dont il est l'initiateur, par exemple) n'écrit pas de seconde `O`. Une partie neuve ne reprend aucun objet du décor : cité de nouveau, il reçoit une `O` neuve dans cette partie. Les lignes `O` du décor comptent dans le total `O` de `F`. **Mode `evenements` : aucune `O` `decor`** (aucun objet n'est lu au-delà de ce que dit la ligne `E`).
- **`DECOR_MAX`** (réglage de `RR_CONFIG`, 2000 par défaut, validé comme les autres : un nombre supérieur à 0). Quand l'agent a écrit `DECOR_MAX` lignes `O` `decor` dans une partie, **il n'en écrit plus de nouvelle pour le reste de cette partie**, écrit **un seul avertissement par partie** dans `dcs.log` (`[READYROOM] DECOR_MAX … atteint`), et continue d'écrire les lignes `E` sans changement. La partie suivante repart de zéro. Un objet sans `O` est alors une cible sans `O`, comme en version 5.
- *Ce que DCS rend comme `getTypeName` et `getName` pour un arbre, un bâtiment ou un mur, et si `getID` leur répond, ne se saura qu'à l'essai sur un vrai serveur : les champs peuvent être vides ou porter un nom interne.*
- **`agl`.** `int(alt − land.getHeight({ x = x, y = z }))`, sous `pcall`, pour un avion, un hélicoptère ou une arme suivie (missile, roquette, bombe ; les armes depuis l'agent 1.6.0), à l'écriture de son `P` seulement ; le relevé immobile mis de côté, écrit quand l'aéronef repart, calcule le sien de ses propres `x`, `z` et `alt`. Vide pour un autre objet, et si `land` ou `land.getHeight` manque, échoue ou ne rend pas un nombre fini. Une valeur négative s'écrit telle quelle.
- **Un `id_` qui renaît (ce que fait l'agent).** À la `D` d'un objet suivi autre qu'un statique, l'agent oublie cet `id_` (comme il le faisait déjà pour une arme) et, pour un aéronef, le fait qu'il a écrit son `A` `debut` et son `A` `fin`. Une naissance sous cet `id_` est donc un objet neuf : un avion ou un hélicoptère à `S_EVENT_BIRTH` (la ligne `E`, puis sa `O`, son `A` `debut` et son premier `P`, au même `t`), un objet au sol ou en mer à la reconstitution des listes suivante. Un objet encore listé qui n'existe plus n'est pas recréé. L'ordre d'annonce de l'objet neuf est neuf : une partie suivante le redit à sa place, une seule fois. En mode `evenements`, aucun objet n'est suivi : rien ne change.
- Les **armes** (missiles, roquettes, bombes) ont leur `O` et un premier `P` à l'évènement de tir, puis un `P` par seconde de mission tant qu'elles existent ; leur `D` est écrit au premier relevé qui constate leur disparition. Les obus n'ont ni `O`, ni `P`, ni `D` (leur tir est une ligne `E`).
- **Avions et hélicoptères** : à chaque relevé (toutes les `CADENCE_AIR` s), l'aéronef est comparé à **son dernier `P` écrit**. Il est **immobile** quand il a bougé d'au plus `SEUIL_AIR_M` m à l'horizontale (2 par défaut), que son altitude a changé d'au plus `SEUIL_AIR_M` m, et que son cap a tourné d'au plus `SEUIL_AIR_CAP` degrés (2 par défaut). Un relevé immobile n'écrit pas de `P`, sauf si le dernier `P` écrit a `GARDE_AIR_S` s de mission ou plus (60 par défaut) : ce relevé de garde s'écrit et devient le dernier `P` écrit. Quand un aéronef repart (un relevé non immobile suit un ou plusieurs relevés immobiles non écrits), le **dernier relevé immobile non écrit** s'écrit d'abord, avec son `t` et sa position, puis le relevé courant : une interpolation entre deux `P` ne fait jamais glisser un avion qui attendait. Un cap illisible compte comme inchangé ; une position illisible suit la règle des autres objets. Le premier `P` d'un aéronef, celui de sa naissance et le mode `evenements` (aucun `P`) ne changent pas. Au parking, un avion n'a donc un `P` que toutes les 60 s.
- Sol et mer : après le premier `P`, un relevé n'est écrit que si l'objet a bougé de plus de `SEUIL_M` mètres ou tourné de plus de `SEUIL_CAP` degrés depuis le dernier `P` écrit. Un véhicule immobile n'a donc qu'un seul `P`.
- Un identifiant de repli de la forme `u<N>` (où `N` est `Unit.getID`) n'est utilisé que si le champ `id_` d'un objet est illisible. L'agent ne prétend pas que `id_` égale l'`object_id` du `debrief.log` : c'est une hypothèse à vérifier.

**Lignes `E`**
- Une ligne par évènement reçu, quel qu'il soit. **Son `t` est le temps de mission** : `event.time` quand il s'écarte d'au plus 1 s de `timer.getTime()`, `timer.getTime()` sinon (DCS date les marques de carte, `S_EVENT_MARK_ADDED`, `MARK_CHANGE` et `MARK_REMOVED`, en temps absolu). Le nom est celui de la constante de `world.event` (par exemple `S_EVENT_SHOT`). Les champs absents sont vides.
- En mode `evenements`, les six champs de position sont vides : aucune position n'est lue. **Les trois champs nouveaux sont lus dans les deux modes.**
- **Vie de la cible, vie initiale de la cible** (champs 19 et 20) : `target:getLife()` et `target:getLife0()`, sous `pcall`, au format `%g` de Lua (`12`, `30`), **seulement sur `S_EVENT_HIT`** et quand la cible est là et répond ; vides sur tout autre évènement, et vides quand la lecture échoue (chacun des deux champs séparément). Les deux modes. **Depuis l'agent 0.2.0**, la vie initiale (champ 20) est `target:getLife0()` s'il rend un nombre, **sinon `target:getDesc().life`** s'il rend un nombre (`getLife0()` ne répond pas pour les véhicules au sol ni pour le décor), sinon vide ; les deux lectures sont sous `pcall`, sur `S_EVENT_HIT` seulement ; le champ 19 (`getLife()`) ne change pas. *On ne sait pas encore si DCS donne la vie d'avant ou d'après le coup, ni si `getDesc().life` existe pour le décor : à vérifier sur le serveur.*
- Pour un évènement de mort, l'initiateur peut être l'objet mort lui-même, et sa position peut être vide (objet déjà détruit).
- **Joueur de l'initiateur, joueur de la cible** (champs 16 et 17) : `getPlayerName()` sous `pcall`, sur l'initiateur et sur la cible quand ce sont des unités ; vide sinon, ou si personne n'occupe l'unité, ou si l'objet n'existe plus. Chaque `E` d'une même unité porte le nom du joueur qui l'occupe à cet instant : les `E` `S_EVENT_BIRTH` et `S_EVENT_PLAYER_ENTER_UNIT` marquent chaque vie d'un joueur, et les lignes `J` donnent son ucid et son slot.
- **Obus restants** (champ 18) : **seulement sur `S_EVENT_SHOOTING_START` et `S_EVENT_SHOOTING_END`**, vide sur tout autre évènement. C'est la somme des `count` des entrées de `initiator:getAmmo()` dont `desc.category` vaut `0` (obus) ; vide si l'appel échoue ou si l'unité n'a pas d'obus. **Le nombre d'obus tirés par une rafale se déduit de la différence entre le `START` et le `END` de cette rafale** (c'est à l'ingestion de le faire). Le type de l'arme de la rafale est le champ « type d'arme » (`weapon_name` de DCS).

**Ligne `M` — la météo**
- **Une seule ligne**, écrite par le collecteur à son démarrage, **juste après les lignes `C`**, dans les modes `complet` et `evenements`. Comme `C`, elle n'existe pas si l'agent s'est endormi avant d'avoir rien reçu de la mission. Si `env.mission.weather` manque entièrement, la ligne s'écrit quand même, ses 19 champs vides.
- **Valeurs brutes, telles que DCS les donne** : aucune conversion (la direction du vent est celle de DCS, les unités aussi ; l'ingestion convertira). Les 19 champs, dans l'ordre :

| rang | champ | source dans `env.mission.weather` |
|---|---|---|
| 1, 2 | vent au sol : direction, vitesse | `wind.atGround.dir`, `wind.atGround.speed` |
| 3, 4 | vent à 2 000 m : direction, vitesse | `wind.at2000.dir`, `wind.at2000.speed` |
| 5, 6 | vent à 8 000 m : direction, vitesse | `wind.at8000.dir`, `wind.at8000.speed` |
| 7 | température au sol | `season.temperature` |
| 8 | QNH | `qnh` |
| 9, 10, 11 | nuages : base, épaisseur, densité | `clouds.base`, `clouds.thickness`, `clouds.density` |
| 12 | nuages : préréglage (texte) | `clouds.preset` |
| 13 | visibilité | `visibility.distance` |
| 14, 15, 16 | brouillard : actif, visibilité, épaisseur | `enable_fog`, `fog.visibility`, `fog.thickness` |
| 17, 18 | poussière : active, densité | `enable_dust`, `dust_density` |
| 19 | turbulence au sol | `groundTurbulence` |

- **Écriture** : un nombre au format `%g` de Lua (`3`, `10.5`, `80000`) ; un booléen `1` ou `0` ; un texte nettoyé comme les noms (tabulation et fins de ligne deviennent des espaces) ; **vide** si la valeur manque ou n'a pas le bon type.

**Ligne `A` — le carburant et l'emport d'un aéronef**
- **Champs** : `A`, `t`, `id_`, moment, carburant, emport. **Carburant** : `getFuel()`, trois décimales (`0.797`). **Emport** : les entrées de `getAmmo()`, dans leur ordre, chacune `<desc.typeName>=<count>`, séparées par `;` (`AIM-9P=2;M61=500`) ; dans un nom de type, tout `;`, `=`, tabulation ou fin de ligne devient `_` ; **vide** si `getAmmo()` ne rend pas de table (un aéronef sans munitions) ; une entrée sans nom ou sans nombre entier est sautée.
- **Un aéronef** : `getDesc().category` vaut `0` (avion) ou `1` (hélicoptère) ; à défaut (objet qui ne répond plus), un objet déjà annoncé comme `avion` ou `helico`. **La ligne `A` ne s'écrit que si `getFuel()` rend un nombre** : un aéronef détruit qui ne répond plus n'en écrit pas.
- **Les moments** :

| moment | quand |
|---|---|
| `debut` | **mode `complet`** : juste après la ligne `O` de l'aéronef, au même `t` (que l'`O` vienne de sa naissance ou de la reconstitution des listes) ; **mode `evenements`** (il n'y a pas d'`O`) : à son `S_EVENT_BIRTH` |
| `decollage` | `S_EVENT_TAKEOFF` dont il est l'initiateur (pas `S_EVENT_RUNWAY_TAKEOFF`, qui le double) |
| `atterrissage` | `S_EVENT_LAND` dont il est l'initiateur |
| `fin` | le **premier** de `S_EVENT_PLAYER_LEAVE_UNIT`, `S_EVENT_EJECTION`, `S_EVENT_PILOT_DEAD`, `S_EVENT_CRASH`, `S_EVENT_DEAD`, `S_EVENT_UNIT_LOST` dont il est l'initiateur ; **une seule `fin` par `id_`** (le premier évènement la consomme, même si la lecture du carburant a échoué) |

- La ligne `A` d'un évènement s'écrit **juste après la ligne `E` de cet évènement**, au même `t`. Les deux modes, comme les joueurs et les obus des lignes `E`. **Après `Z`, aucune `A`.** Les lectures se font sous `pcall`.
- Un aéronef peut avoir plusieurs `decollage` et `atterrissage` : une ligne à chaque évènement.
- `S_EVENT_PLAYER_LEAVE_UNIT` ferme la vie de l'aéronef **du point de vue de l'agent** même si l'appareil continue d'exister : ce `fin` est le seul de l'`id_`.

**Appareil multiplace et équipage**
- DCS donne au second siège d'un appareil un slot de la forme **`<slot du pilote>_2`** (`_3`… pour les suivants) : **le hook écrit le slot d'une ligne `J` tel que DCS le donne**, sans le tronquer ni le convertir (le banc l'éprouve avec `Hind-1-1_2`).
- `getPlayerName()` d'une unité, donc le champ « joueur » de `O` et de `E`, nomme **le pilote** (premier siège). **L'équipage complet d'une unité se lit dans les lignes `J`** : le joueur dont le slot est `<slot du pilote>_2` est au second siège.

**Lignes `J`**
- Écrites par le hook dès l'évènement, sans passer par le tampon de la mission : une ligne `J` peut donc précéder de `RELEVE_S` secondes au plus des lignes de la mission dont le `t` est inférieur. Elle n'est écrite qu'après la ligne `H`.
- **Une fiche lisible** (`net.get_player_info` rend au moins un des quatre champs) **fait foi pour ses quatre champs**, à la connexion comme au changement de slot : un slot vide s'écrit vide (un joueur qui passe en spectateur), et la fiche gardée est la fiche rendue.
- **Un changement de slot dont `net.get_player_info` ne rend rien n'écrit pas de ligne `J`** : DCS l'appelle juste avant la déconnexion, quand la fiche du joueur a déjà disparu. Un vrai changement de slot (fiche lisible) s'écrit.
- `deconnexion` prend, champ par champ, ce que le serveur rend encore, et sinon ce qui est gardé : nom, ucid, côté et slot. **Aucune ligne `J` n'a un nom vide.**
- **Une `J` identique à la dernière `J` écrite pour le même id réseau n'est pas écrite** (agent 0.2.0) : même action, même `t` (tel qu'écrit, au millième), mêmes nom, ucid, côté et slot. DCS appelle deux fois `onPlayerChangeSlot` pour une prise de slot dynamique ; la seconde ligne serait identique à la première. Une `J` qui diffère d'un seul champ s'écrit ; rien d'autre ne change dans les `J`.
- **Écrites aussi après `Z`** : le sommeil n'arrête que la relève de la mission.

**Lignes `S`**
- Écrite à chaque minute réelle depuis le démarrage de la mission (échéances à 60, 120, 180… s), sans dérive, **jusqu'à la fin de la mission, sommeil ou non** : la charge du serveur se mesure sans le pont.
- `lignes écrites` et `octets écrits` sont des **cumuls depuis l'ouverture du fichier** (ils comptent les lignes écrites avant celle-ci, pas celle-ci). `ms passées dans l'agent` et `plus longue relève` portent sur la minute écoulée. **`plus longue relève` est la durée du plus long appel de relève** (un appel rend au plus 1 000 lignes) : c'est elle qui dira le poids d'une grosse chaîne à travers `a_do_script`.
- `objets suivis` : objets annoncés par `O` et pas encore morts, au moment de la dernière relève (figé après `Z`). **Les objets du décor (`decor`) n'y sont pas comptés : ils ne sont pas suivis.** Un `id_` qui renaît compte pour un objet de plus à sa `O` neuve.

**Ligne `Z` — la mise en sommeil**
- `Z` est écrite **une seule fois**, au moment où l'agent renonce à relever la mission pour le reste de cette mission. Ses champs : date réelle UTC, `t`, cause (au plus 120 caractères). Les causes :

| cause | ce qu'elle dit |
|---|---|
| `collecteur:pont muet` | cinq relèves de suite ont rendu une réponse vide : sur cette version de DCS, `a_do_script` ne rend plus rien |
| `collecteur:pont:<message>` | cinq échecs de suite du pont, autre que muet (erreur de `net.dostring_in`, réponse sans marqueur…) |
| `collecteur:tour:<message>` | le minuteur du collecteur, dans la mission, a échoué cinq fois de suite |
| `collecteur:garde-fou:<…>` | le hook n'avait pas parlé à la mission depuis 600 s de mission : le collecteur s'est arrêté de lui-même (le hook ne l'apprend que s'il revient) |
| `hook:<nom>:<message>` | le hook lui-même a échoué cinq fois de suite (écriture disque, par exemple) |

- À la mise en sommeil, le hook **envoie un ordre d'arrêt** au collecteur (l'aller marche même quand le retour est muet) : le collecteur retire son gestionnaire d'évènements, ne reprogramme plus son minuteur et libère son tampon. Si l'ordre n'arrive pas, le collecteur s'arrête de lui-même après 600 s de mission sans relève.
- Avant `Z`, les lignes que la mission avait déjà rendues sont écrites ; **après `Z`, plus aucune ligne `C`, `M`, `O`, `P`, `E`, `D`, `A`**.
- Si le hook lui-même est en panne au point de ne plus pouvoir écrire, `Z` peut manquer, et `S` et `J` s'arrêtent : l'agent le dit dans `dcs.log` (`[READYROOM]`).

**Lignes `F`**
- Écrite **une fois par partie** : raison `fin` à la fin de la mission, raison `partie` (et une cause) quand l'agent coupe l'enregistrement (voir « Ce qui change avec la version 5 »), que l'agent ait dormi ou non. Le champ « totaux par type de ligne » a la forme `H=1,C=9,J=13,O=307,P=24127,E=112,D=56,S=60,Z=0,M=1,A=21` : les lignes écrites avant la ligne `F`, `Z` compris (`Z=0` ou `Z=1`), puis `M` et `A`, **à la fin**.
- Si DCS s'arrête sans fermer la mission (plantage), le fichier n'a pas de `F` ; il reste lisible jusqu'à la dernière relève (au plus `RELEVE_S` secondes perdues).

**Fichier**
- Fins de ligne `\n` (LF), jamais `\r\n`. Nom : `rr_<AAAAMMJJ-HHMMSS UTC>_<nom de mission nettoyé>.rrlog` ; si le nom existe déjà, `_2`, `_3`… est ajouté avant l'extension. Le nom de mission est nettoyé en ne gardant que lettres, chiffres, `-` et `_` (le reste devient `_`), limité à 60 caractères.

---

## Où trouver, dans un `.rrlog`, ce que le moteur du Débrief lit dans un `debrief.log`

Le `.rrlog` remplace le `debrief.log` des pilotes et l'ACMI quand l'escadre vole sur le serveur ; ceux-ci restent le repli. Le tableau dit où chercher, pour **tous** les participants.

| le moteur lit dans le `debrief.log` | pour | dans le `.rrlog` v6 |
|---|---|---|
| `shot` (arme, tireur, `weapon_type`) | tirs, précision | `E` `S_EVENT_SHOT` : `id_` du tireur, `id_` de l'arme, type d'arme |
| `hit`, et son `linked_event_id` vers le tir | coups au but | `E` `S_EVENT_HIT` : l'`id_` de l'arme égale celui du tir |
| `kill` | victoires | `E` `S_EVENT_KILL` |
| `takeoff`, `land`, `engine startup/shutdown`, `crash`, `eject`, `pilot dead` | phases d'un vol | les `E` correspondants, lieu (base) compris |
| coalition et type de l'initiateur et de la cible | camps, types | `O` (par l'`id_`) |
| carburant, emport (munitions, missiles, roquettes) d'un aéronef au départ, au décollage, à l'atterrissage, à la fin | état de l'appareil, consommation | `A` (par l'`id_`) : `getFuel`, `getAmmo` |
| vie restante de la cible d'un coup au but | dégâts | `E` `S_EVENT_HIT` : champs 19 (vie) et 20 (vie initiale) |
| équipage d'un appareil multiplace | qui est au second siège | `J` : le slot `<slot du pilote>_2` ; `O` et `E` nomment le pilote seulement |
| météo | conditions de la mission | `M` (valeurs brutes de `env.mission.weather`) |
| `graveyard` (position de chaque destruction) | carte, cimetière | positions des `E` de mort, de perte, de crash ; à défaut, le dernier `P` de l'objet |
| `start shooting` / `end shooting` et `ammo_consumption` (obus tirés par rafale) | rafales, précision canon | `E` `S_EVENT_SHOOTING_START` et `S_EVENT_SHOOTING_END` : champ « obus restants » ; la rafale a tiré `restants(START) − restants(END)` obus |
| `under control` (chaque vie d'un joueur) et le marqueur `PLAYER` | qui pilote quoi | champs « joueur de l'initiateur / de la cible » de chaque `E` ; `E` `S_EVENT_BIRTH` et `S_EVENT_PLAYER_ENTER_UNIT` pour chaque vie ; `J` pour l'ucid et le slot |
| `weapon_type` (famille d'arme) | familles d'armes | champs 12 à 14 du `O` d'une arme (`desc.category`, `desc.missileCategory`, `desc.guidance`) ; la famille se déduit à l'ingestion |
| **type d'un objet de la carte (bâtiment, arbre…) qu'un tir, un coup ou une mort concerne** | **compter les bâtiments, pas les arbres** | **`O` de catégorie `decor`** (par l'`id_` du `E`) : `type` et `nom` tels que DCS les donne ; pas de coalition |
| **altitude au-dessus du sol d'un aéronef** | **altitude maximale en AGL, et pas seulement en ASL** | **`P` : champ `agl`** (avions, hélicoptères et armes suivies, depuis l'agent 1.6.0) |
