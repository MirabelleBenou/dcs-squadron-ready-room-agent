#!/usr/bin/env python3
"""Validateur du format .rrlog v6 (voir FORMAT_RRLOG_v6.fr.md).
Lit aussi la v5 (P a 8 champs, pas de decor).

Usage : python3 valider_rrlog.py fichier.rrlog [autres parties du meme enregistrement...] [--json]

Controle : encodage UTF-8, fins de ligne LF, type de chaque ligne, nombre de champs, formats numeriques,
ordre H puis C en tete (9 lignes, ou aucune si Z), M juste apres les C, F en pied, Z au plus une fois, et les regles de coherence :
un id_ n'a de P qu'apres son O, plus aucun P apres son D (jusqu'a une O neuve du meme id_ : un id_ qui renait ouvre une vie neuve, avec
ses P, son A debut et son A fin, sa D), et, apres Z, plus aucune ligne C, O, P, E, D, M, A. Controle aussi les
lignes M (meteo) et A (carburant et emport), les champs de degats de E, et, en v6, le champ agl de P (entier ou vide, vide hors
avions, helicopteres et armes) et les lignes O de categorie `decor` (champs 8 a 14 vides ; jamais de P, de D ni de A ; leur O avant le
premier E de la partie qui cite l'id_, une seule fois par partie). Verifie aussi que ce que le fichier dit de
lui-meme est vrai : les totaux de F sont les comptes reels, et chaque S compte les lignes et les octets ecrits avant elle.
Compte les lignes par type et les P par categorie ; liste le decor decrit et l'agl max de chaque aeronef.
Code de sortie : 0 si aucune erreur, 1 sinon.
"""
import json
import os
import re
import sys
from collections import Counter, defaultdict

# nombre de colonnes, type compris
NB = {"H": 11, "C": 5, "J": 9, "O": 14, "P": 9, "E": 20, "D": 3, "S": 10, "Z": 4, "F": 6, "M": 20, "A": 6}
TYPES_F = ["H", "C", "J", "O", "P", "E", "D", "S", "Z", "M", "A"]   # ordre des totaux de F
CATS = {"avion", "helico", "sol", "mer", "statique", "arme", "decor"}
ACTIONS = {"connexion", "slot", "deconnexion", "reprise"}
APRES_Z_INTERDIT = {"C", "O", "P", "E", "D", "M", "A"}
MOMENTS = {"debut", "decollage", "atterrissage", "fin"}
EV_OBUS = {"S_EVENT_SHOOTING_START", "S_EVENT_SHOOTING_END"}
RE_NUM = re.compile(r"^-?\d+(\.\d+)?$")
RE_INT = re.compile(r"^-?\d+$")
RE_G = re.compile(r"^-?\d+(\.\d+)?([eE][+-]?\d+)?$")        # nombre au format %g de Lua (exposant possible)
RE_FUEL = re.compile(r"^\d+\.\d{3}$")
RE_EMPORT = re.compile(r"^[^;=\t]+=-?\d+$")
RE_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def valider(chemin):
    erreurs = []

    def err(n, msg):
        if len(erreurs) < 200:
            erreurs.append(f"ligne {n}: {msg}")

    brut = open(chemin, "rb").read()
    try:
        texte = brut.decode("utf-8")
    except UnicodeDecodeError as e:
        return {"erreurs": [f"UTF-8 invalide : {e}"], "comptes": {}, "p_par_categorie": {}, "rows": []}
    if b"\r" in brut:
        err(0, "retour chariot (CR) present : les fins de ligne doivent etre LF")
    if texte and not texte.endswith("\n"):
        err(0, "le fichier ne finit pas par une fin de ligne")
    lignes = texte.split("\n")
    if lignes and lignes[-1] == "":
        lignes.pop()

    comptes = Counter()
    cat_de = {}            # id -> categorie (depuis O)
    mort = set()           # ids ayant un D, et pas (encore) de O neuve depuis
    vies = Counter()       # id -> nombre de O lues : une O du meme id_ apres sa D ouvre une vie neuve (un id_ qui renait)
    cats_vie = defaultdict(list)   # id -> categorie de chaque vie, dans l'ordre
    e_vu = set()           # ids deja cites par un E de cette partie (regle « O decor avant son premier E »)
    agl_max = {}           # id d'aeronef -> agl max lu
    ver = "6"              # version dite par H (v5 : P a 7 champs, pas de decor)
    a_lignes = []          # (n, id_, moment) des lignes A, verifiees en fin de fichier contre les O
    idx_c, idx_m = [], []  # rangs (dans le fichier) des lignes C et M
    nP = Counter()         # id -> nombre de P
    dernier_t = {}         # id -> dernier t de P
    vu_donnee = False      # un O, P, E ou D deja rencontre
    z_vu = False           # la ligne Z est passee
    ordre = []
    rows = []
    octets = 0             # octets ecrits avant la ligne courante

    for n, l in enumerate(lignes, 1):
        c = l.split("\t")
        ty = c[0]
        ordre.append(ty)
        rows.append(c)
        avant_octets = octets
        octets += len(l.encode("utf-8")) + 1
        if ty not in NB:
            err(n, f"type inconnu {ty!r}")
            continue
        if z_vu and ty in APRES_Z_INTERDIT:
            err(n, f"{ty} apres la ligne Z : plus aucune ligne C, O, P, E, D apres la mise en sommeil")
        comptes[ty] += 1
        nb = 8 if (ty == "P" and ver == "5") else NB[ty]
        if len(c) != nb:
            err(n, f"type {ty} : {len(c)} champs au lieu de {nb}")
            continue
        if n == 1 and ty != "H":
            err(n, "la premiere ligne doit etre H")
        if ty == "H":
            if n != 1:
                err(n, "H doit etre unique et en tete")
            ver = c[2]
            if c[1] != "rrlog" or c[2] not in ("5", "6"):
                err(n, "H : les champs 2 et 3 doivent etre 'rrlog' et '6' (ou '5' : P sans agl, pas de decor)")
            if not c[9]:
                err(n, "H : identifiant d'enregistrement vide")
            if not RE_INT.match(c[10]) or int(c[10]) < 1:
                err(n, f"H : numero de partie invalide {c[10]!r}")
            elif c[10] == "1" and c[9] != os.path.basename(chemin)[:-len(".rrlog")]:
                err(n, f"H : la partie 1 doit avoir pour enregistrement le nom de son fichier ({c[9]!r})")
            if not c[3]:
                err(n, "H : version de l'agent vide")
            if not RE_UTC.match(c[8]):
                err(n, f"H : date reelle UTC invalide {c[8]!r}")
        elif ty == "C":
            idx_c.append(n)
            if vu_donnee:
                err(n, "C apres une ligne de donnees : les 9 lignes C sont en tete")
            for v in c[1:3]:
                if not RE_INT.match(v):
                    err(n, f"C : coordonnee non entiere {v!r}")
            for v in c[3:5]:
                if not RE_NUM.match(v):
                    err(n, f"C : latitude/longitude non numerique {v!r}")
        elif ty == "J":
            if not RE_NUM.match(c[1]):
                err(n, "J : t non numerique")
            if not RE_UTC.match(c[2]):
                err(n, "J : date reelle invalide")
            if c[3] not in ACTIONS:
                err(n, f"J : action inconnue {c[3]!r}")
            if c[3] == "reprise":
                # v5 : la reprise de l'etat en tete d'une partie >= 2, avant la premiere ligne qui n'est pas de tete (H, C, M, J reprise)
                partie = rows[0][10] if rows[0][0] == "H" and len(rows[0]) > 10 else ""
                if partie == "1" or not partie.isdigit():
                    err(n, "J reprise : interdite dans la partie 1")
                elif any(x not in ("H", "C", "M", "J") for x in ordre[:-1]) or any(r[0] == "J" and r[3] != "reprise" for r in rows[:-1]):
                    err(n, "J reprise : seulement en tete de partie, avant la premiere ligne qui n'est pas de tete")
            if not c[5]:
                err(n, "J : nom vide")
        elif ty == "O":
            vu_donnee = True
            if not RE_NUM.match(c[1]):
                err(n, "O : t non numerique")
            if not c[2]:
                err(n, "O : id_ vide")
            if c[4] not in CATS:
                err(n, f"O : categorie inconnue {c[4]!r}")
            if c[2] in cat_de:
                if c[2] in mort:
                    # un id_ qui renait : DCS reutilise l'id_ d'un objet detruit ; la O neuve apres la D ouvre une vie neuve
                    mort.discard(c[2])
                    dernier_t.pop(c[2], None)
                else:
                    err(n, f"O : id_ {c[2]} deja annonce (une O neuve du meme id_ n'est permise qu'apres sa D)")
            cat_de[c[2]] = c[4]
            vies[c[2]] += 1
            cats_vie[c[2]].append(c[4])
            # champs 12 a 14 : categorie, categorie de missile, guidage ; vides hors armes, entiers ou vides pour une arme
            for v in c[11:14]:
                if v != "" and not RE_INT.match(v):
                    err(n, f"O : champ d'arme non entier {v!r}")
            if c[4] != "arme" and any(v != "" for v in c[11:14]):
                err(n, f"O : un objet de categorie {c[4]!r} n'est pas une arme, ses 3 champs d'arme doivent etre vides")
            if c[4] == "arme" and c[11] == "":
                err(n, "O : une arme doit porter sa categorie (desc.category)")
            if c[4] == "decor":
                if ver == "5":
                    err(n, "O : la categorie `decor` n'existe qu'a partir de la v6")
                if any(v != "" for v in c[7:14]):
                    err(n, "O : un objet `decor` a ses champs 8 a 14 vides (coalition, pays, groupe, joueur, arme)")
                if c[2] in e_vu:
                    err(n, f"O : l'O `decor` de l'id_ {c[2]} vient apres un E qui le cite (elle precede son premier E de la partie)")
        elif ty == "P":
            vu_donnee = True
            i = c[2]
            if not RE_NUM.match(c[1]):
                err(n, "P : t non numerique")
            if i not in cat_de:
                err(n, f"P : id_ {i} sans O prealable")
            elif cat_de[i] == "decor":
                err(n, f"P : id_ {i} est un objet `decor`, qui n'est jamais suivi")
            if i in mort:
                err(n, f"P : id_ {i} apres son D")
            for v in c[3:6]:
                if not RE_INT.match(v):
                    err(n, f"P : x, z ou alt non entier {v!r}")
            if c[6] != "" and not (RE_INT.match(c[6]) and 0 <= int(c[6]) <= 360):
                err(n, f"P : cap invalide {c[6]!r}")
            if c[7] != "" and not RE_NUM.match(c[7]):
                err(n, f"P : vitesse invalide {c[7]!r}")
            # v6, champ 8 (agl) : entier ou vide ; vide pour tout objet qui n'est ni un avion, ni un helicoptere, ni une arme (arme : depuis l'agent 1.6.0)
            if len(c) > 8 and c[8] != "":
                if not RE_INT.match(c[8]):
                    err(n, f"P : agl non entier {c[8]!r}")
                elif i in cat_de and cat_de[i] not in ("avion", "helico", "arme"):
                    err(n, f"P : agl non vide pour l'id_ {i} de categorie {cat_de[i]!r} (avions, helicopteres et armes seulement)")
                elif cat_de.get(i) != "arme":      # l'agl max listé est celui des aéronefs : les armes n'y entrent pas
                    agl_max[i] = max(agl_max.get(i, int(c[8])), int(c[8]))
            if RE_NUM.match(c[1]):
                t = float(c[1])
                if i in dernier_t and t < dernier_t[i]:
                    err(n, f"P : t decroissant pour id_ {i}")
                dernier_t[i] = t
            nP[i] += 1
        elif ty == "E":
            vu_donnee = True
            if not RE_NUM.match(c[1]):
                err(n, "E : t non numerique")
            if not RE_INT.match(c[2]):
                err(n, "E : code non entier")
            if not c[3]:
                err(n, "E : nom d'evenement vide")
            for v in c[9:15]:
                if v != "" and not RE_INT.match(v):
                    err(n, f"E : position non entiere {v!r}")
            e_vu.update(x for x in (c[4], c[5]) if x)
            # champs 16 et 17 : joueurs (texte libre) ; champ 18 : obus restants, seulement sur les rafales
            if c[17] != "":
                if not RE_INT.match(c[17]) or int(c[17]) < 0:
                    err(n, f"E : obus restants invalide {c[17]!r}")
                if c[3] not in EV_OBUS:
                    err(n, f"E : obus restants sur un evenement {c[3]!r} (rafales seulement)")
            # champs 19 et 20 : vie et vie initiale de la cible, numeriques ou vides, non vides seulement sur S_EVENT_HIT
            for v in c[18:20]:
                if v != "":
                    if not RE_G.match(v):
                        err(n, f"E : vie de la cible non numerique {v!r}")
                    if c[3] != "S_EVENT_HIT":
                        err(n, f"E : vie de la cible sur un evenement {c[3]!r} (S_EVENT_HIT seulement)")
        elif ty == "D":
            vu_donnee = True
            i = c[2]
            if i not in cat_de:
                err(n, f"D : id_ {i} sans O prealable")
            elif cat_de[i] == "decor":
                err(n, f"D : id_ {i} est un objet `decor`, qui n'est jamais suivi")
            if i in mort:
                err(n, f"D : id_ {i} deja mort")
            mort.add(i)
        elif ty == "M":
            idx_m.append(n)
            if len(idx_m) > 1:
                err(n, "M : une seule ligne M attendue")
            for k in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 16, 18, 19):
                if c[k] != "" and not RE_G.match(c[k]):
                    err(n, f"M : champ {k} non numerique {c[k]!r}")
            for k in (14, 17):
                if c[k] not in ("", "0", "1"):
                    err(n, f"M : champ {k} doit valoir 0, 1 ou vide, pas {c[k]!r}")
        elif ty == "A":
            if not RE_NUM.match(c[1]):
                err(n, "A : t non numerique")
            if not c[2]:
                err(n, "A : id_ vide")
            if c[3] not in MOMENTS:
                err(n, f"A : moment inconnu {c[3]!r}")
            if not RE_FUEL.match(c[4]):
                err(n, f"A : carburant invalide {c[4]!r}")
            if c[5] != "" and not all(RE_EMPORT.match(x) for x in c[5].split(";")):
                err(n, f"A : emport invalide {c[5]!r}")
            a_lignes.append((n, c[2], c[3], vies[c[2]]))
        elif ty == "S":
            if not RE_UTC.match(c[1]):
                err(n, "S : date reelle invalide")
            for v in c[2:10]:
                if not RE_NUM.match(v):
                    err(n, f"S : champ non numerique {v!r}")
            # lignes et octets ecrits : cumuls AVANT cette ligne
            if c[8] != str(n - 1):
                err(n, f"S : lignes ecrites {c[8]} au lieu de {n - 1}")
            if c[9] != str(avant_octets):
                err(n, f"S : octets ecrits {c[9]} au lieu de {avant_octets}")
        elif ty == "Z":
            if comptes["Z"] > 1:
                err(n, "Z : une seule ligne Z attendue (mise en sommeil)")
            z_vu = True
            if not RE_UTC.match(c[1]):
                err(n, "Z : date reelle invalide")
            if not RE_NUM.match(c[2]):
                err(n, "Z : t non numerique")
            if not c[3]:
                err(n, "Z : cause vide")
        elif ty == "F":
            if n != len(lignes):
                err(n, "F doit etre la derniere ligne")
            if c[3] not in ("fin", "partie"):
                err(n, f"F : raison inattendue {c[3]!r} ('fin' ou 'partie')")
            if (c[3] == "fin" and c[5] != "") or (c[3] == "partie" and c[5] not in ("vide", "duree")):
                err(n, f"F : cause {c[5]!r} inattendue pour la raison {c[3]!r} (vide pour fin ; vide ou duree pour partie)")
            if not RE_UTC.match(c[1]):
                err(n, "F : date reelle invalide")
            # totaux : les lignes ecrites avant F
            attendu = {t: comptes[t] for t in TYPES_F}
            lus = {}
            for part in c[4].split(","):
                k, _, v = part.partition("=")
                lus[k] = v
            if list(lus.keys()) != TYPES_F:
                err(n, f"F : totaux {c[4]!r} : types attendus {TYPES_F}")
            else:
                for t in TYPES_F:
                    if lus[t] != str(attendu[t]):
                        err(n, f"F : total {t}={lus[t]} au lieu de {attendu[t]}")

    if lignes and ordre[-1] != "F":
        err(len(lignes), "la derniere ligne doit etre F")
    for ty in ("H", "F"):
        if comptes[ty] != 1:
            err(0, f"{ty} : {comptes[ty]} ligne(s), une seule attendue")
    if comptes["Z"] > 1:
        err(0, f"Z : {comptes['Z']} lignes, au plus une attendue")
    # 9 lignes C ; ou aucune, si l'agent s'est endormi (Z) avant d'avoir jamais rien recu de la mission (pont muet)
    if comptes["C"] != 9 and not (comptes["C"] == 0 and comptes["Z"] == 1):
        err(0, f"C : {comptes['C']} ligne(s), 9 attendues (ou 0 si la ligne Z est la)")
    # M : au plus une ; si le fichier a des C, exactement une, qui suit immediatement la derniere C
    if comptes["M"] > 1:
        err(0, f"M : {comptes['M']} lignes, au plus une attendue")
    if comptes["C"] > 0:
        if comptes["M"] != 1:
            err(0, f"M : {comptes['M']} ligne(s), une seule attendue apres les C")
        elif idx_m[0] != idx_c[-1] + 1:
            err(idx_m[0], "M : doit suivre immediatement la derniere ligne C")
    # A : la categorie de l'id_ pour la vie de la ligne (si le fichier a son O) est avion ou helico ; au plus un debut et une fin par vie
    vus_a = Counter()
    for n_a, i_a, mo_a, v_a in a_lignes:
        cats = cats_vie.get(i_a)
        cat_a = cats[max(v_a, 1) - 1] if cats else None
        if cat_a is not None and cat_a not in ("avion", "helico"):
            err(n_a, f"A : id_ {i_a} de categorie {cat_a!r} (avion ou helico seulement)")
        if mo_a in ("debut", "fin"):
            vus_a[(i_a, v_a, mo_a)] += 1
            if vus_a[(i_a, v_a, mo_a)] > 1:
                err(n_a, f"A : plus d'un {mo_a} pour l'id_ {i_a}" + (f" dans sa vie n° {v_a}" if vies[i_a] > 1 else ""))
    if comptes["C"] == 0 and any(comptes[t] for t in ("O", "P", "E", "D")):
        err(0, "C : aucune ligne C mais des lignes O, P, E ou D")

    # P par categorie ; le sol est ventile : immobile (1 seul P), mobile vivant, mobile tue
    pcat = defaultdict(int)
    for i, k in nP.items():
        cat = cat_de.get(i, "?")
        if cat == "sol":
            cle = "sol_mobile_tue" if i in mort and k > 1 else ("sol_mobile_vivant" if k > 1 else "sol_immobile")
        elif cat in ("avion", "helico"):
            cle = "aeronefs"
        else:
            cle = cat
        pcat[cle] += k
    decor = {i: r[5] for r in rows if r[0] == "O" and len(r) > 5 and r[4] == "decor" for i in [r[2]]}
    return {"erreurs": erreurs, "comptes": dict(comptes), "p_par_categorie": dict(pcat), "decor": decor,
            "agl_max": agl_max, "rows": rows}


def valider_enregistrement(chemins):
    """Controle les parties d'un meme enregistrement (une liste de fichiers) : meme identifiant, parties 1, 2, 3... sans trou,
    la partie 1 porte le nom de l'identifiant, F raison 'partie' partout sauf la derniere ('fin'), chaque partie valide seule.
    Rend (erreurs, resultats par partie tries)."""
    erreurs, parts = [], []
    for c in chemins:
        r = valider(c)
        erreurs += [f"{os.path.basename(c)} : {e}" for e in r["erreurs"]]
        h = r["rows"][0] if r["rows"] and r["rows"][0][0] == "H" and len(r["rows"][0]) == 11 else None
        if h is None:
            erreurs.append(f"{os.path.basename(c)} : pas d'en-tete H lisible")
            continue
        parts.append((int(h[10]) if h[10].isdigit() else 0, h[9], c, r))
    parts.sort(key=lambda x: x[0])
    ids = {p[1] for p in parts}
    if len(ids) > 1:
        erreurs.append(f"identifiants d'enregistrement differents : {sorted(ids)}")
    if [p[0] for p in parts] != list(range(1, len(parts) + 1)):
        erreurs.append(f"numeros de partie {[p[0] for p in parts]} : 1, 2, 3... sans trou attendus")
    for k, p in enumerate(parts):
        der = p[3]["rows"][-1] if p[3]["rows"] else []
        attendu = "fin" if k == len(parts) - 1 else "partie"
        if len(der) < 4 or der[0] != "F" or der[3] != attendu:
            erreurs.append(f"partie {p[0]} : F raison {der[3] if len(der) > 3 else None!r} au lieu de {attendu!r}")
    return erreurs, parts


def afficher(nom, r):
    print(f"== {nom}")
    print("Lignes par type :", ", ".join(f"{k}={v}" for k, v in sorted(r["comptes"].items())))
    print("P par categorie :", ", ".join(f"{k}={v}" for k, v in sorted(r["p_par_categorie"].items())))
    print("Decor decrit :", ", ".join(f"{k}={v}" for k, v in sorted(r["decor"].items())) or "aucun")
    print("Agl max par aeronef :", ", ".join(f"{k}={v}" for k, v in sorted(r["agl_max"].items())) or "aucun")
    if r["erreurs"]:
        print(f"{len(r['erreurs'])} erreur(s) :")
        for e in r["erreurs"][:30]:
            print("  -", e)
    else:
        print("Aucune erreur.")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    if len(args) == 1:
        r = valider(args[0])
        if "--json" in sys.argv:
            r.pop("rows", None)
            print(json.dumps(r, ensure_ascii=False, sort_keys=True))
        else:
            afficher(os.path.basename(args[0]), r)
        sys.exit(1 if r["erreurs"] else 0)
    erreurs, parts = valider_enregistrement(args)
    for p in parts:
        afficher(f"partie {p[0]} : {os.path.basename(p[2])}", p[3])
    print(f"== enregistrement {parts[0][1] if parts else '?'} : {len(parts)} partie(s)")
    if erreurs:
        print(f"{len(erreurs)} erreur(s) :")
        for e in erreurs[:30]:
            print("  -", e)
    else:
        print("Aucune erreur.")
    sys.exit(1 if erreurs else 0)


if __name__ == "__main__":
    main()
