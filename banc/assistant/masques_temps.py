# -*- coding: utf-8 -*-
"""Masques des fragments qui dependent de l'instant, pour la porte « diagnostic : identique a la base » (addendum 4, D2).

Pourquoi un masque et pas une horloge figee (D1) : les deux mondes jumeaux font tourner le noyau de la BASE (un arbre fige,
qu'on ne modifie pas) et celui de la tete ; la base lit [DateTime]::UtcNow en dur, hors de la zone PLATEFORME : aucune
doublure ne peut figer son horloge. Les deux passages ne tombent donc jamais au meme instant, et un fichier fait « il y a
3 h 00 » dans un monde et « 3 h 01 » dans l'autre si une minute change entre les deux.

Un seul fragment est masque : l'age du dernier enregistrement (ligne « Dernier enregistrement » / « Latest recording »),
et seulement s'il vaut 3 h 00 a 3 h 05 (le banc cree le .rrlog 3 h dans le passe ; 5 min de marge pour les deux passages).
Un age de 4 h, de 2 h 59 ou de 12 min n'est pas masque : il reste une vraie difference.
"""
import re

ETIQUETTES = ("Dernier enregistrement :", "Latest recording:")
AGE_RRLOG = re.compile(r"\b3 h 0[0-5]\b")
JETON_AGE = "<AGE 3 h 00-05>"


def masquer(lignes):
    """Rend les lignes avec l'age du dernier enregistrement masque (3 h 00 a 3 h 05 seulement)."""
    sortie = []
    for l in lignes:
        if any(e in l for e in ETIQUETTES):
            l = AGE_RRLOG.sub(JETON_AGE, l)
        sortie.append(l)
    return sortie


def essai():
    """Autotest : (nom, vrai/faux). Les deux diagnostics a une minute d'ecart passent ; une vraie difference ne passe jamais."""
    fr = lambda a: ["Date (UTC) : x", "credit", f"Dernier enregistrement : rr_a.rrlog, il y a {a}", "Autre : il y a 3 h 00"]
    en = lambda a: [f"Latest recording: rr_a.rrlog, {a} ago", "Other: 3 h 00 ago"]
    r = []
    r.append(("fr : 3 h 00 / 3 h 01 (minute franchie) egaux", masquer(fr("3 h 00")) == masquer(fr("3 h 01"))))
    r.append(("en : 3 h 00 / 3 h 01 egaux", masquer(en("3 h 00")) == masquer(en("3 h 01"))))
    r.append(("fr : 3 h 00 / 3 h 05 egaux (bord)", masquer(fr("3 h 00")) == masquer(fr("3 h 05"))))
    r.append(("fr : 3 h 00 / 3 h 06 differents", masquer(fr("3 h 00")) != masquer(fr("3 h 06"))))
    r.append(("fr : 3 h 00 / 4 h 00 differents", masquer(fr("3 h 00")) != masquer(fr("4 h 00"))))
    r.append(("fr : 2 h 59 / 3 h 00 differents", masquer(fr("2 h 59")) != masquer(fr("3 h 00"))))
    r.append(("fr : 12 min / 3 h 00 differents", masquer(fr("12 min")) != masquer(fr("3 h 00"))))
    r.append(("en : 3 h 00 / 3 h 10 differents", masquer(en("3 h 00")) != masquer(en("3 h 10"))))
    r.append(("une autre ligne qui dit 3 h 00 n'est pas masquee", masquer(fr("3 h 00"))[3] == "Autre : il y a 3 h 00" and masquer(en("3 h 00"))[1] == "Other: 3 h 00 ago"))
    r.append(("autre ligne qui change = difference", masquer(fr("3 h 00")) != masquer(fr("3 h 00")[:3] + ["Autre : il y a 3 h 01"])))
    return r


if __name__ == "__main__":
    res = essai()
    for n, v in res:
        print(("OK    " if v else "ECART ") + n)
    raise SystemExit(0 if all(v for _, v in res) else 1)
