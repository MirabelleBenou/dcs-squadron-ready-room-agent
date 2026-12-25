#!/usr/bin/env python3
"""Evalue les portes (versions 0.1.3, 0.2.0, 1.1.0 et 1.2.0) sur les runs du banc et imprime le tableau.

Usage : python3 portes.py <agent.lua> <dossier_des_runs>
Le dossier contient un sous-dossier par profil (ref, pont_direct, pont_muet, evenements, eteint, panne_unite,
panne_collecteur, deux_missions, tampon, paquets, cfg_air_m, cfg_air_cap, cfg_garde, ... et ceux de la 1.2.0 : decor, decor_evenements,
decor_max, decor_sans_object, decor_parties, decor_parties_max, cfg_decor, land_ref, sans_land, land_erreur, renait, renait_parties), produits par run_banc.lua. Ecrit aussi
<dossier_des_runs>/resultats_portes.md.
Code de sortie : 1 s'il reste au moins un ecart, 0 sinon.
"""
import glob
import os
import re
import subprocess
import sys
import tempfile

ici = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ici)
from valider_rrlog import valider, valider_enregistrement  # noqa: E402

agent, racine = sys.argv[1], sys.argv[2]
PROFILS = ["ref", "pont_direct", "pont_muet", "evenements", "eteint", "panne_unite", "panne_collecteur",
           "deux_missions", "tampon", "paquets", "cfg_air_m", "cfg_air_cap", "cfg_garde",
           "decoupe_ref", "decoupe", "decoupe_zero", "decoupe_evenements_ref", "decoupe_evenements", "vide", "vide_retour", "sans_joueur",
           "cfg_decoupe", "cfg_vide", "decor", "decor_evenements", "decor_max", "decor_sans_object", "decor_parties", "decor_parties_max", "cfg_decor",
           "land_ref", "sans_land", "land_erreur", "armes_agl", "armes_agl_erreur", "renait", "renait_parties", "chargeur_noyaux", "chargeur_casse", "chargeur_absent", "chargeur_remplace", "chargeur_reglages", "chargeur_rappel", "etat", "etat_sans_dossier", "etat_eteint", "etat_invalide", "etat_sommeil", "etat_tard", "etat_pause_err", "etat_liste_err", "etat_sans_dossier_err", "etat_debut_err",
           "etat_muet", "etat_pause_absent", "etat_sans_dossier_absent", "etat_ouverture_err", "etat_ecriture_err", "etat_fermeture_err", "etat_modele_err", "etat_dossier_err", "etat_tout_refuse", "etat_persistant", "etat_sim_seul", "etat_sim_dcs", "etat_sim_err", "etat_sim_dcs_err"]
lignes = []  # (porte, attendu, mesure, verdict)
# addendum 1 (A5) : la version du noyau est lue dans le noyau teste (jamais ecrite en dur) ; VER_SUIV est celle que le banc pose pour simuler un noyau remplace
_m_ver = re.search(r'(?m)^local RR_VERSION = "(\d+)\.(\d+)\.(\d+)"', open(os.path.join(os.path.dirname(os.path.abspath(agent)), "readyroom_agent_noyau.lua"), encoding="latin-1").read())
VER = "%s.%s.%s" % _m_ver.groups()
VER_SUIV = "%s.%s.%d" % (_m_ver.group(1), _m_ver.group(2), int(_m_ver.group(3)) + 1)


def ajoute(porte, attendu, mesure, ok):
    lignes.append((porte, attendu, str(mesure), "OK" if ok else "ECART"))


def rrlogs(profil):
    return sorted(glob.glob(os.path.join(racine, profil, "Logs", "ReadyRoom", "*.rrlog")))


def resultats(profil):
    d = {}
    p = os.path.join(racine, profil, "banc_resultats.txt")
    if os.path.exists(p):
        for l in open(p, encoding="utf-8"):
            if "=" in l:
                k, v = l.strip().split("=", 1)
                d[k] = v
    return d


def dcslog(profil):
    p = os.path.join(racine, profil, "dcs.log")
    return open(p, encoding="utf-8").read().splitlines() if os.path.exists(p) else []


def luac(chemin):
    r = subprocess.run(["luac5.1", "-p", chemin], capture_output=True, text=True)
    return r.returncode == 0, (r.stderr or "").strip()


def dans(v, lo, hi):
    return lo <= v <= hi


def un(profil):
    """(resultat du validateur, None) si le profil a exactement un fichier, sinon (None, message)."""
    f = rrlogs(profil)
    if len(f) != 1:
        return None, f"{len(f)} fichier(s)"
    return valider(f[0]), None


def de_type(r, ty):
    return [c for c in r["rows"] if c[0] == ty]


def fin_raison(r):
    der = r["rows"][-1] if r["rows"] else []
    return der[3] if der and der[0] == "F" and len(der) > 3 else ""


def flt(d, k, defaut=-1.0):
    try:
        return float(d.get(k, defaut))
    except ValueError:
        return defaut


OBUS = ["500", "440", "440", "380", "380", "320"]
EV_RAFALE = ("S_EVENT_SHOOTING_START", "S_EVENT_SHOOTING_END")

# ------------------------------------------------------------ syntaxe
noyau = os.path.join(os.path.dirname(os.path.abspath(agent)), "readyroom_agent_noyau.lua")
reglages_f = os.path.join(os.path.dirname(os.path.abspath(agent)), "readyroom_agent_reglages.lua")
src = open(noyau, encoding="utf-8").read()
debut = src.index("local RR_COLLECTOR = [=====[\n") + len("local RR_COLLECTOR = [=====[\n")
fin = src.index("]=====]\n", debut)
collecteur = src[debut:fin]
with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False, encoding="utf-8") as t:
    t.write(collecteur)
ok1, e1 = luac(noyau)
okc, ec = luac(agent)
ok2, e2 = luac(t.name)
os.unlink(t.name)
ok3 = "]====]" not in collecteur and "]=====]" not in collecteur
ajoute("syntaxe", "luac5.1 -p : chargeur, noyau ET collecteur extrait",
       f"chargeur {'ok' if okc else ec} ; noyau {'ok' if ok1 else e1} ; collecteur {'ok' if ok2 else e2} ; enveloppe {'ok' if ok3 else 'terminateur present'}",
       ok1 and ok2 and ok3)

# ------------------------------------------------------------ validateur v6, tous les fichiers de tous les profils
nf, ne, prem = 0, 0, ""
for pr in PROFILS:
    for f in rrlogs(pr):
        nf += 1
        er = valider(f)["erreurs"]
        ne += len(er)
        if er and not prem:
            prem = f" ({pr} : {er[0]})"
ajoute("validateur v6", "aucune erreur, sur tous les fichiers de tous les profils",
       f"{ne} erreur(s) sur {nf} fichier(s){prem}", ne == 0 and nf > 0)

# ------------------------------------------------------------ reconstruction
with tempfile.TemporaryDirectory() as td:
    rc = subprocess.run([sys.executable, "-B", os.path.join(ici, "construire_agent.py"), td], capture_output=True, text=True)
    if rc.returncode == 0:
        identique = (open(os.path.join(td, "readyroom_agent.lua"), "rb").read() == open(agent, "rb").read()
                     and open(os.path.join(td, "readyroom_agent_noyau.lua"), "rb").read() == open(noyau, "rb").read()
                     and open(os.path.join(td, "readyroom_agent_reglages.lua"), "rb").read() == open(reglages_f, "rb").read())
    else:
        identique = False
ajoute("reconstruction", "construire_agent.py redonne readyroom_agent.lua (chargeur), readyroom_agent_noyau.lua et readyroom_agent_reglages.lua a l'octet",
       "identique" if identique else "different", identique)

# ------------------------------------------------------------ reference
r, why = un("ref")
ref_P = None
if r:
    c, p = r["comptes"], r["p_par_categorie"]
    tot = sum(p.values())
    ref_P = tot
    ajoute("O", "307 (306 et le Mi-24P)", c.get("O"), c.get("O") == 307)
    ajoute("P total", "24 110 à 24 150", tot, dans(tot, 24110, 24150))
    ajoute("  P aeronefs", "21740 à 21770", p.get("aeronefs", 0), dans(p.get("aeronefs", 0), 21740, 21770))
    ajoute("  P sol_mobile_vivant", "590 à 600", p.get("sol_mobile_vivant", 0), dans(p.get("sol_mobile_vivant", 0), 590, 600))
    # sol_mobile_tue : 510 en base, 508 ici : les 3 groupes ajoutes decalent d'un tour la premiere liste du sol (voir rapport)
    for nom, att in [("sol_immobile", 200), ("sol_mobile_tue", 508), ("mer", 240), ("arme", 800), ("statique", 30)]:
        v = p.get(nom, 0)
        ajoute(f"  P {nom}", str(att), v, v == att)
    marques = [x for x in de_type(r, "E") if x[3] == "S_EVENT_MARK_ADDED"]
    tm = marques[0][1] if len(marques) == 1 else "?"
    ajoute("E", "112 ; le t de la marque est 1000.000", f"{c.get('E')} ; marque t={tm}", c.get("E") == 112 and tm == "1000.000")
    ajoute("D / J / S", "56 / 13 / 60 ± 1", f"{c.get('D')} / {c.get('J')} / {c.get('S')}",
           c.get("D") == 56 and c.get("J") == 13 and dans(c.get("S", 0), 59, 61))
    hczf = (c.get("H"), c.get("C"), c.get("Z", 0), c.get("F"))
    h = de_type(r, "H")[0]
    ftot = de_type(r, "F")[0][4]
    ajoute("H / C / Z / F", "1 / 9 / 0 / 1, F raison fin et totaux finissant par ,M=1,A=21, H version 6 et agent = la version courante, deux champs de fin (enregistrement = nom du fichier, partie 1), F à 6 champs dont la cause vide",
           f"{hczf[0]} / {hczf[1]} / {hczf[2]} / {hczf[3]}, F raison {fin_raison(r)!r} totaux ...{ftot[-12:]}, H version {h[2]!r} agent {h[3]!r} enregistrement {h[9]!r} partie {h[10]!r}",
           hczf == (1, 9, 0, 1) and fin_raison(r) == "fin" and ftot.endswith(",M=1,A=21") and h[2] == "6" and h[3] == VER
           and len(h) == 11 and h[10] == "1" and h[9] + ".rrlog" == os.path.basename(rrlogs("ref")[0]) and len(de_type(r, "F")[0]) == 6 and de_type(r, "F")[0][5] == "")

    # aeronefs au parking et qui roule
    def p_de(nom):
        o = [x for x in r["rows"] if x[0] == "O" and x[6] == nom]
        if len(o) != 1:
            return None, []
        return o[0][2], [x for x in r["rows"] if x[0] == "P" and x[2] == o[0][2]]
    gaps_tous, nps, vus_p = [], [], True
    for nom in ("MiG-21Bis #12", "MiG-21Bis #13"):
        _, ps = p_de(nom)
        ts = [float(x[1]) for x in ps]
        nps.append(len(ps))
        gaps_tous += [round(b - a, 3) for a, b in zip(ts, ts[1:])]
        if not ps:
            vus_p = False
    ok_park = vus_p and all(dans(n_, 59, 62) for n_ in nps) and gaps_tous and all(dans(g, 60, 61) for g in gaps_tous)
    ajoute("  P aeronef immobile (chacun)", "59 à 62, et deux P successifs à 60 s d'écart",
           f"{nps} P ; ecarts {min(gaps_tous) if gaps_tous else '?':g} à {max(gaps_tous) if gaps_tous else '?':g} s", ok_park)
    _, ps = p_de("F-5E-3 #14")
    mouv = [x for x in ps if float(x[1]) > 1500]
    arret = [x for x in ps if float(x[1]) <= 1500]
    z0 = int(ps[0][4]) if ps else 0
    # premier P en mouvement : premier dont la position s'ecarte du point d'arret
    im = next((i for i, x in enumerate(ps) if abs(int(x[4]) - z0) > 2), None)
    ok_roule = (dans(len(ps), 1070, 1085) and im is not None and im > 0 and float(ps[im - 1][1]) <= 1500
                and all(abs(int(x[4]) - z0) <= 2 and abs(int(x[3]) - int(ps[0][3])) <= 2 for x in ps[:im]))
    ajoute("  P aeronef qui roule", "1070 à 1085 ; un P à t <= 1500 à l'arrêt juste avant le premier P en mouvement ; aucun P entre deux arrêts à plus de 2 m",
           f"{len(ps)} P ; dernier P à l'arrêt t={ps[im - 1][1] if im else '?'}, premier en mouvement t={ps[im][1] if im is not None else '?'}", ok_roule)

    # passage en spectateur de Pilote3
    js3 = [x for x in de_type(r, "J") if x[3] == "slot" and x[5] == "Pilote3"]
    a2000 = [x for x in js3 if abs(float(x[1]) - 2000) < 1]
    a2010 = [x for x in js3 if abs(float(x[1]) - 2010) < 1]
    ok_spec = (len(a2000) == 1 and a2000[0][8] == "" and a2000[0][6] == "ucid-0003"
               and len(a2010) == 1 and a2010[0][8] == "Eagle-3-1")
    ajoute("spectateur", "la J slot de Pilote3 à t = 2000 a le slot vide, le nom Pilote3 et ucid-0003 ; celle de t = 2010 a Eagle-3-1",
           f"t=2000 : {[x[5:9] for x in a2000]} ; t=2010 : {[x[5:9] for x in a2010]}", ok_spec)

    # depart de Pilote2
    js = de_type(r, "J")
    vides = [x for x in js if not x[5]]
    der = js[-1] if js else None
    ok_dep = (not vides and der is not None and der[3] == "deconnexion" and der[5] == "Pilote2" and der[6] == "ucid-0002"
              and der[7] == "2" and der[8] == "Eagle-1-2"
              and not [x for x in js if x[3] == "slot" and abs(float(x[1]) - 3300) < 1])
    ajoute("départ", "aucune ligne J vide ; la dernière J est la deconnexion de Pilote2 (ucid-0002, côté 2, slot Eagle-1-2) ; aucune ligne slot à t = 3300",
           f"{len(vides)} J vide ; dernière J : {der[3:9] if der else None}", ok_dep)

    rows = r["rows"]
    # naissance : le client qui apparait a 900 s est suivi aussitot
    o3 = [x for x in rows if x[0] == "O" and x[10] == "Pilote3"]
    if len(o3) == 1:
        id3 = o3[0][2]
        p3 = [x for x in rows if x[0] == "P" and x[2] == id3]
        t_p3 = [x[1] for x in p3]
        premier = float(t_p3[0]) if t_p3 else 9999.0
        doublons = len(t_p3) - len(set(t_p3))
        ajoute("naissance", "1er P de l'aeronef de Pilote3 a t <= 901 ; son O porte Pilote3, un seul O ; aucun P double au meme t",
               f"1er P a t={premier:g}, {len(o3)} O, {len(p3)} P, {doublons} P double", premier <= 901 and doublons == 0)
    else:
        ajoute("naissance", "un seul O portant Pilote3", f"{len(o3)} O portant Pilote3", False)

    # joueurs
    ev = de_type(r, "E")
    nais = [x for x in ev if x[3] in ("S_EVENT_BIRTH", "S_EVENT_PLAYER_ENTER_UNIT")]
    ok_nais = len(nais) == 2 and all(x[15] == "Pilote3" for x in nais)
    o1 = [x for x in rows if x[0] == "O" and x[10] == "Pilote1"]
    id1 = o1[0][2] if len(o1) == 1 else None
    e1 = [x for x in ev if id1 is not None and x[4] == id1]
    ok_e1 = len(e1) > 0 and all(x[15] == "Pilote1" for x in e1)
    ajoute("joueurs", "les E de naissance et d'entree portent Pilote3 ; tout E d'initiateur n° 1 porte Pilote1",
           f"naissance/entree : {len(nais)} E, Pilote3 {'oui' if ok_nais else 'non'} ; initiateur n° 1 : {len(e1)} E, Pilote1 {'oui' if ok_e1 else 'non'}",
           ok_nais and ok_e1)

    # rafales
    raf = [x for x in ev if x[3] in EV_RAFALE]
    obus = [x[17] for x in raf]
    ajoute("rafales", "6 E de tir au canon ; obus restants 500, 440, 440, 380, 380, 320",
           f"{len(raf)} E ; {', '.join(obus)}", obus == OBUS)

    # armes
    armes = [x for x in rows if x[0] == "O" and x[4] == "arme"]
    hors = [x for x in rows if x[0] == "O" and x[4] != "arme"]
    ok_arm = len(armes) == 40 and all(x[11] == "1" and x[12] == "1" and x[13] == "2" for x in armes)
    ok_hors = len(hors) > 0 and all(x[11:14] == ["", "", ""] for x in hors)
    ajoute("armes", "chaque O de missile porte sa categorie (1) ; un O qui n'est pas une arme a ses 3 champs vides",
           f"{len(armes)} O d'arme (categorie 1, missile 1, guidage 2 : {'oui' if ok_arm else 'non'}) ; {len(hors)} autres O, champs vides : {'oui' if ok_hors else 'non'}",
           ok_arm and ok_hors)

    # ---------------------------------------------------- v0.1.3 : meteo
    METEO = ["M", "270", "3", "280", "10.5", "295", "25", "18", "760", "1500", "800", "6", "Preset4", "80000", "0", "0", "0", "0", "0", "0"]
    ms_ = de_type(r, "M")
    i9 = [i for i, x in enumerate(rows) if x[0] == "C"][-1]
    ok_met = len(ms_) == 1 and ms_[0] == METEO and rows[i9 + 1] == ms_[0]
    ajoute("meteo", "une ligne M, juste après la 9ᵉ C, exactement : " + " ".join(METEO[1:]),
           f"{len(ms_)} M ; " + (" ".join(ms_[0][1:]) if ms_ else "-") + f" ; juste après la dernière C : {'oui' if rows[i9 + 1][0] == 'M' else 'non'}", ok_met)

    # ---------------------------------------------------- v0.1.3 : A, comptes
    al = de_type(r, "A")
    nm = {}
    for x in al:
        nm[x[3]] = nm.get(x[3], 0) + 1
    ids_air = [x[2] for x in rows if x[0] == "O" and x[4] in ("avion", "helico")]
    deb = [x[2] for x in al if x[3] == "debut"]
    ok_a = (len(al) == 21 and nm == {"debut": 15, "decollage": 2, "atterrissage": 2, "fin": 2}
            and sorted(deb) == sorted(ids_air) and len(set(deb)) == 15)
    ajoute("A", "21 : debut 15 (un par aéronef annoncé), decollage 2, atterrissage 2, fin 2",
           f"{len(al)} : " + ", ".join(f"{k} {v}" for k, v in sorted(nm.items())) + f" ; un debut par aéronef annoncé : {'oui' if sorted(deb) == sorted(ids_air) else 'non'}", ok_a)

    # ---------------------------------------------------- v0.1.3 : valeurs de A
    def id_de(nom):
        o = [x for x in rows if x[0] == "O" and x[6] == nom]
        return o[0][2] if len(o) == 1 else None

    def a_de(i, mo):
        return [(x[1], x[4], x[5]) for x in al if x[2] == i and x[3] == mo]
    E1, E15 = "AIM-9P=2;M61=500", "GSh-30-2K=750;S-8KOM=80;9M114 Shturm=8"
    i1, i2, i15, i11 = id_de("F-5E-3 #1"), id_de("F-5E-3 #2"), id_de("Mi-24P #15"), id_de("F-5E-3 #11")
    att = [
        (a_de(i1, "debut") and a_de(i1, "debut")[0][1:], ("0.800", E1)),
        (a_de(i1, "decollage"), [("30.000", "0.797", E1)]),
        (a_de(i1, "atterrissage"), [("3000.000", "0.500", "AIM-9P=2;M61=320")]),
        (a_de(i2, "decollage"), [("40.000", "0.796", "")]),
        (a_de(i2, "atterrissage"), [("3100.000", "0.490", "")]),
        (a_de(i15, "debut") and a_de(i15, "debut")[0][1:], ("0.800", E15)),
        (a_de(i15, "fin"), [("2410.000", "0.559", E15)]),
        (a_de(i11, "debut") and a_de(i11, "debut")[0][:2], ("900.000", "0.800")),
        (a_de(i11, "fin"), [("3500.000", "0.540", "")]),
        ([x[4] for x in al if x[3] == "debut"], ["0.800"] * 15),
    ]
    mauvais = [k for k, (lu, att_) in enumerate(att) if lu != att_]
    ajoute("valeurs de A", "n° 1 : debut 0.800 AIM-9P=2;M61=500, decollage à 30 0.797, atterrissage à 3000 0.500 AIM-9P=2;M61=320 ; n° 2 : decollage à 40 0.796, atterrissage à 3100 0.490, emport vide ; Mi-24P : debut 0.800 et son emport, fin à 2410 0.559 ; n° 11 : debut à 900 0.800, fin à 3500 0.540 ; tout autre debut à 0.800",
           f"n° 1 : {a_de(i1, 'debut')[0][1:] if a_de(i1, 'debut') else '-'} / {a_de(i1, 'decollage')} / {a_de(i1, 'atterrissage')} ; n° 2 : {a_de(i2, 'decollage')} / {a_de(i2, 'atterrissage')} ; Mi-24P : {a_de(i15, 'debut')[0][1:] if a_de(i15, 'debut') else '-'} / {a_de(i15, 'fin')} ; n° 11 : {a_de(i11, 'debut')[0][:2] if a_de(i11, 'debut') else '-'} / {a_de(i11, 'fin')} ; debut à 0.800 : {sum(1 for x in al if x[3] == 'debut' and x[4] == '0.800')}/15",
           not mauvais and None not in (i1, i2, i15, i11))

    # ---------------------------------------------------- v0.1.3 : une seule fin
    ev_m = [x for x in de_type(r, "E") if x[2] in ("9", "5") and x[4] == i15]
    fins15 = a_de(i15, "fin")
    ajoute("une seule fin", "le Mi-24P n'a qu'une A fin (à 2410, celle de S_EVENT_PILOT_DEAD), malgré le crash qui suit",
           f"E du Mi-24P : {[ (x[1], x[3]) for x in ev_m ]} ; A fin : {fins15}",
           [x[3] for x in ev_m] == ["S_EVENT_PILOT_DEAD", "S_EVENT_CRASH"] and len(fins15) == 1 and fins15[0][0] == "2410.000")

    # ---------------------------------------------------- v0.1.3 : placement des lignes A
    pbad = []
    for k, x in enumerate(rows):
        if x[0] != "A":
            continue
        av = rows[k - 1]
        if x[3] == "debut":
            if not (av[0] == "O" and av[2] == x[2] and av[1] == x[1]):
                pbad.append(f"ligne {k + 1}")
        else:
            att_ev = {"decollage": ("S_EVENT_TAKEOFF",), "atterrissage": ("S_EVENT_LAND",),
                      "fin": ("S_EVENT_PLAYER_LEAVE_UNIT", "S_EVENT_EJECTION", "S_EVENT_PILOT_DEAD", "S_EVENT_CRASH", "S_EVENT_DEAD", "S_EVENT_UNIT_LOST")}[x[3]]
            if not (av[0] == "E" and av[3] in att_ev and av[4] == x[2] and av[1] == x[1]):
                pbad.append(f"ligne {k + 1}")
    r_pc, _ = un("panne_collecteur")
    apres = 0
    avant = 0
    if r_pc:
        zi = [i for i, x in enumerate(r_pc["rows"]) if x[0] == "Z"]
        if zi:
            apres = sum(1 for x in r_pc["rows"][zi[0]:] if x[0] in ("M", "A"))
            avant = sum(1 for x in r_pc["rows"][:zi[0]] if x[0] == "A")
    ajoute("placement de A", "chaque debut juste après l'O de son aéronef au même t ; chaque decollage, atterrissage, fin juste après le E de son évènement (initiateur et t identiques) ; panne du collecteur : des A avant Z, aucune M ni A après",
           f"{len(al)} A, {len(pbad)} mal placée(s) {pbad[:3]} ; panne du collecteur : {avant} A avant Z, {apres} M/A après",
           not pbad and avant > 0 and apres == 0)

    # ---------------------------------------------------- v0.1.3 : degats
    hits = [x for x in de_type(r, "E") if x[3] == "S_EVENT_HIT"]
    cats = {x[2]: x[4] for x in rows if x[0] == "O"}
    veh = [x for x in hits if cats.get(x[5]) == "sol"]
    mi = [x for x in hits if x[5] == i15]
    autres = [x for x in de_type(r, "E") if x[3] != "S_EVENT_HIT"]
    ok_deg = (len(hits) == 16 and len(veh) == 15 and all(x[18:20] == ["0", "10"] for x in veh)
              and len(mi) == 1 and mi[0][18:20] == ["12", "30"] and all(x[18:20] == ["", ""] for x in autres))
    ajoute("dégâts", "16 E S_EVENT_HIT portent les champs 19 et 20 : les 15 sur un véhicule 0 et 10, celui sur le Mi-24P 12 et 30 ; toute autre E a ces deux champs vides",
           f"{len(hits)} HIT dont {len(veh)} sur un véhicule ({sorted({tuple(x[18:20]) for x in veh})}) ; Mi-24P {[x[18:20] for x in mi]} ; {len(autres)} autres E, champs vides : {'oui' if all(x[18:20] == ['', ''] for x in autres) else 'non'}",
           ok_deg)

    # ---------------------------------------------------- v0.2.0 : la vie initiale vient de getDesc().life
    rs_ref = resultats("ref")
    n_nil, n_desc = int(rs_ref.get("m1.life0_nil_sol", 0)), int(rs_ref.get("m1.desc_life_sol", 0))
    ok_vie = (n_nil >= 15 and n_desc >= 15 and len(veh) == 15 and all(x[18:20] == ["0", "10"] for x in veh)
              and len(mi) == 1 and mi[0][18:20] == ["12", "30"])
    ajoute("vie initiale", "les 15 E S_EVENT_HIT sur un véhicule portent 0 et 10, alors que getLife0() y rend nil (la valeur vient de getDesc().life) ; le coup au but sur le Mi-24P, 12 et 30",
           f"{len(veh)} HIT sur un véhicule : {sorted({tuple(x[18:20]) for x in veh})} ; getLife0() a rendu nil {n_nil} fois sur un véhicule, getDesc() lu {n_desc} fois sur un véhicule ; Mi-24P {[x[18:20] for x in mi]}",
           ok_vie)

    # ---------------------------------------------------- v0.2.0 : la J en double
    appels = int(rs_ref.get("m1.appels_slot_6_t26", 0))
    paires = []
    for pr in PROFILS:
        for f in rrlogs(pr):
            vus_j = {}
            for x in valider(f)["rows"]:
                if x[0] == "J":
                    cle = (x[4], x[3], x[1], x[5], x[6], x[7], x[8])
                    vus_j[cle] = vus_j.get(cle, 0) + 1
            paires += [f"{pr}:{k}" for k, n_ in vus_j.items() if n_ > 1]
    j26p5 = [x for x in js if x[3] == "slot" and x[5] == "Pilote5" and abs(float(x[1]) - 26) < 0.001]
    ok_dbl = appels == 2 and len(j26p5) == 1 and j26p5[0][8] == "Hind-1-1_2" and not paires
    ajoute("doublon", "une seule J slot de Pilote5 à t = 26, slot Hind-1-1_2 (DCS l'a appelée deux fois) ; aucune paire de J identiques (même id, action, t, nom, ucid, côté, slot) dans aucun fichier d'aucun profil",
           f"onPlayerChangeSlot appelé {appels} fois à t = 26 ; {len(j26p5)} J slot de Pilote5 à t = 26 {[x[8] for x in j26p5]} ; {len(paires)} paire(s) identique(s) {paires[:2]}", ok_dbl)

    # ---------------------------------------------------- v0.1.3 : equipage
    j26 = [x for x in js if x[3] == "slot" and abs(float(x[1]) - 26) < 1]
    o15 = [x for x in rows if x[0] == "O" and x[2] == i15]
    ok_eq = (len(j26) == 1 and j26[0][8] == "Hind-1-1_2" and j26[0][5] == "Pilote5" and j26[0][6] == "ucid-0005"
             and len(o15) == 1 and o15[0][10] == "Pilote4" and len(mi) == 1 and mi[0][16] == "Pilote4")
    ajoute("équipage", "la J slot de Pilote5 à t = 26 a le slot Hind-1-1_2, le nom et ucid-0005 ; le O du Mi-24P porte Pilote4 ; le E du coup au but porte Pilote4 en joueur de la cible",
           f"J t=26 : {[x[5:9] for x in j26]} ; O du Mi-24P : {[x[10] for x in o15]} ; E du coup au but, joueur de la cible : {[x[16] for x in mi]}", ok_eq)
else:
    ajoute("reference", "1 fichier .rrlog", why, False)

# ------------------------------------------------------------ charge (tous les profils)
mt, qui = 0, "ref"
for pr in PROFILS:
    rs = resultats(pr)
    for k, v in rs.items():
        if k.endswith(".max_tick_reads") and int(v) > mt:
            mt, qui = int(v), pr
ajoute("charge", "au plus 20 lectures d'objet par tour de minuteur", f"max {mt} par tour ({qui})", mt <= 20)

# ------------------------------------------------------------ paquets
gros, maxl, calls = 0, 0, 0
for pr in PROFILS:
    rs = resultats(pr)
    for k, v in rs.items():
        if k.endswith(".releve_max_lines"):
            maxl = max(maxl, int(v))
        if k.endswith(".releve_calls"):
            calls += int(v)
ajoute("paquets", "aucun appel de relève ne rend plus de 1 000 lignes",
       f"max {maxl} lignes sur {calls} appels, tous profils", maxl <= 1000 and calls > 0)

# ------------------------------------------------------------ pont direct = ref
def masque(c):
    c = list(c)
    if c[0] == "H":
        c[8] = "*"
        c[9] = "*"
    elif c[0] == "J":
        c[2] = "*"
    elif c[0] in ("S", "F", "Z"):
        c[1] = "*"
    return c


ra, rb = (valider(rrlogs("ref")[0]) if len(rrlogs("ref")) == 1 else None), (valider(rrlogs("pont_direct")[0]) if len(rrlogs("pont_direct")) == 1 else None)
if ra and rb:
    a, b = [masque(c) for c in ra["rows"]], [masque(c) for c in rb["rows"]]
    diff = next((i + 1 for i, (x, y) in enumerate(zip(a, b)) if x != y), None)
    ok = len(a) == len(b) and diff is None and not rb["erreurs"]
    ajoute("pont direct", "pont_direct et ref ecrivent les memes lignes, dates reelles mises a part",
           f"{len(a)} lignes / {len(b)} lignes" + (f", 1re difference ligne {diff}" if diff else ", identiques"), ok)
else:
    ajoute("pont direct", "pont_direct et ref : 1 fichier chacun", "fichier manquant", False)

# ------------------------------------------------------------ pont muet
r, why = un("pont_muet")
if r:
    c = r["comptes"]
    z = de_type(r, "Z")
    cause = z[0][3] if z else ""
    tz = float(z[0][2]) if z else -1.0
    rs = resultats("pont_muet")
    lr, lh = flt(rs, "m1.last_read_t"), flt(rs, "m1.last_handler_t")
    log = dcslog("pont_muet")
    echecs = [l for l in log if "relève en echec" in l]
    somm = [l for l in log if "sommeil" in l and "collecteur:pont muet" in l]
    aucune = not any(c.get(t) for t in ("C", "M", "O", "P", "E", "D", "A"))
    ok = (not r["erreurs"] and c.get("Z") == 1 and cause == "collecteur:pont muet" and len(echecs) == 5 and len(somm) == 1
          and aucune and c.get("J") == 13 and dans(c.get("S", 0), 59, 61) and c.get("F") == 1 and fin_raison(r) == "fin"
          and 0 < lr <= tz and 0 < lh <= tz)
    ajoute("pont muet",
           "sommeil apres 5 echecs ; cause collecteur:pont muet (Z et dcs.log) ; aucune ligne C, M, O, P, E, D, A ; J 13, S 60 ± 1, Z 1, F 1 fin ; apres le sommeil, plus de lecture d'objet ni d'evenement",
           f"{len(echecs)} echecs, Z t={tz:g} cause={cause!r}, dcs.log {len(somm)} ligne(s) ; C/M/O/P/E/D/A absents : {'oui' if aucune else 'non'} ; J={c.get('J')} S={c.get('S')} Z={c.get('Z')} F={c.get('F')} {fin_raison(r)!r} ; derniere lecture t={lr:g}, dernier evenement livre t={lh:g}, {len(r['erreurs'])} erreur(s)",
           ok)
else:
    ajoute("pont muet", "1 fichier", why, False)

# ------------------------------------------------------------ panne du collecteur
r, why = un("panne_collecteur")
if r:
    c = r["comptes"]
    z = de_type(r, "Z")
    cause = z[0][3] if z else ""
    rs = resultats("panne_collecteur")
    lr, lb, lh = flt(rs, "m1.last_read_t"), flt(rs, "m1.last_bridge_ok_t"), flt(rs, "m1.last_handler_t")
    ecart = lr - lb
    ok = (not r["erreurs"] and c.get("Z") == 1 and cause.startswith("collecteur:pont:") and dans(c.get("S", 0), 59, 61)
          and c.get("F") == 1 and fin_raison(r) == "fin" and 0 <= ecart <= 601 and lh - lb <= 601)
    ajoute("panne du collecteur",
           "(net.dostring_in en erreur des 1 000 s) sommeil, un Z, S jusqu'au bout, F fin ; le collecteur s'arrete de lui-meme au plus tard 601 s apres sa derniere relève",
           f"Z={c.get('Z')} cause={cause[:40]!r}, S={c.get('S')}, F {fin_raison(r)!r} ; derniere relève t={lb:g}, derniere lecture t={lr:g} (+{ecart:g} s), dernier evenement livre t={lh:g} (+{lh - lb:g} s), {len(r['erreurs'])} erreur(s)",
           ok)
else:
    ajoute("panne du collecteur", "1 fichier", why, False)

# ------------------------------------------------------------ mode evenements
r, why = un("evenements")
if r:
    c = r["comptes"]
    ev = de_type(r, "E")
    vides = all(x[9:15] == [""] * 6 for x in ev)
    raf = [x for x in ev if x[3] in EV_RAFALE]
    obus = [x[17] for x in raf]
    nais = [x for x in ev if x[3] in ("S_EVENT_BIRTH", "S_EVENT_PLAYER_ENTER_UNIT")]
    joueurs = len(nais) == 2 and all(x[15] == "Pilote3" for x in nais) and len(raf) == 6 and all(x[15] == "Pilote1" for x in raf)
    al_ = de_type(r, "A")
    nma = {}
    for x in al_:
        nma[x[3]] = nma.get(x[3], 0) + 1
    hits_ = [x for x in ev if x[3] == "S_EVENT_HIT"]
    deg = len(hits_) == 16 and all(x[18] != "" and x[19] != "" for x in hits_) and all(x[18:20] == ["", ""] for x in ev if x[3] != "S_EVENT_HIT")
    ok = (c.get("P", 0) == 0 and c.get("E") == 112 and c.get("M") == 1 and c.get("A") == 7
          and nma == {"debut": 1, "decollage": 2, "atterrissage": 2, "fin": 2}
          and vides and obus == OBUS and joueurs and deg and not r["erreurs"])
    ajoute("mode evenements", "P = 0, E = 112, M = 1, A = 7 (debut 1, decollage 2, atterrissage 2, fin 2), les 6 champs de position vides, joueurs, obus restants et dégâts présents",
           f"P={c.get('P', 0)}, E={c.get('E')}, M={c.get('M')}, A={c.get('A')} ({', '.join(f'{k} {v}' for k, v in sorted(nma.items()))}), positions vides : {'oui' if vides else 'non'}, obus {', '.join(obus)}, joueurs {'presents' if joueurs else 'absents'}, dégâts {'presents' if deg else 'absents'}, {len(r['erreurs'])} erreur(s)",
           ok)
else:
    ajoute("mode evenements", "1 fichier", why, False)

# ------------------------------------------------------------ mode eteint (hors §7, promis a l'administrateur)
f = rrlogs("eteint")
rs = resultats("eteint")
msg = [l for l in dcslog("eteint") if "mode eteint" in l]
ajoute("mode eteint (hors §7)", "aucun fichier, collecteur non injecte, 1 ligne dcs.log",
       f"{len(f)} fichier(s), collecteur injecte={rs.get('m1.collecteur_injecte')}, {len(msg)} ligne(s) dcs.log",
       len(f) == 0 and rs.get("m1.collecteur_injecte") == "0" and len(msg) == 1)

# ------------------------------------------------------------ panne d'une unite
r, why = un("panne_unite")
if r:
    c = r["comptes"]
    av = [l for l in dcslog("panne_unite") if "lecture en erreur" in l]
    ok = fin_raison(r) == "fin" and len(av) == 1 and not r["erreurs"] and c.get("O") == 306
    ajoute("panne d'une unite", "va au bout (F fin), unite sautee, 1 seul avertissement dcs.log, O = 306",
           f"F {fin_raison(r)!r}, O={c.get('O')} (307 moins l'unite), {len(av)} avertissement(s), {len(r['erreurs'])} erreur(s)", ok)
else:
    ajoute("panne d'une unite", "1 fichier", why, False)

# ------------------------------------------------------------ deux missions
f = rrlogs("deux_missions")
if len(f) == 2:
    rr = [valider(x) for x in f]
    fins = [fin_raison(x) for x in rr]
    ajoute("deux missions", "2 fichiers complets (H en tete, F fin, valides)",
           f"{len(f)} fichiers ({', '.join(os.path.basename(x) for x in f)}), erreurs {[len(x['erreurs']) for x in rr]}, F {fins}",
           all(not x["erreurs"] for x in rr) and fins == ["fin", "fin"])
else:
    ajoute("deux missions", "2 fichiers", f"{len(f)} fichier(s)", False)

# ------------------------------------------------------------ tampon
r, why = un("tampon")
if r:
    c = r["comptes"]
    rs = resultats("tampon")
    mb, tm = int(rs.get("m1.max_buf", 99999)), int(rs.get("tampon_max", 0))
    dur, lr = flt(rs, "m1.duration"), flt(rs, "m1.last_read_t")
    ok = (mb <= tm and c.get("E") == 112 and c.get("O") == 307 and c.get("D") == 56 and c.get("M") == 1 and c.get("A") == 21
          and not r["erreurs"]
          and c.get("P", 0) < (ref_P or 0) and c.get("Z", 0) == 0 and fin_raison(r) == "fin" and lr == dur)
    ajoute("tampon", "gel du hook 300 s, TAMPON_MAX=300 : jamais depasse, aucun E/O/D/M/A perdu, fichier valide ; le garde-fou des 600 s ne se declenche pas",
           f"tampon max {mb}/{tm}, P {c.get('P')} (ref {ref_P}), E {c.get('E')}, O {c.get('O')}, D {c.get('D')}, M {c.get('M')}, A {c.get('A')}, Z {c.get('Z', 0)}, collecteur actif jusqu'a t={lr:g}/{dur:g}, {len(r['erreurs'])} erreur(s)",
           ok)
else:
    ajoute("tampon", "1 fichier", why, False)

# ------------------------------------------------------------ paquets : un vrai gros tampon (hors §7)
r, why = un("paquets")
if r and ref_P is not None:
    c = r["comptes"]
    rs = resultats("paquets")
    full, mx = int(rs.get("m1.releve_full", 0)), int(rs.get("m1.releve_max_lines", 0))
    ok = (full >= 1 and mx == 1000 and not r["erreurs"] and c.get("E") == 112 and c.get("O") == 307 and c.get("D") == 56
          and c.get("M") == 1 and c.get("A") == 21 and c.get("P", 0) == ref_P and c.get("Z", 0) == 0 and fin_raison(r) == "fin")
    ajoute("paquets, gros tampon (hors §7)", "gel du hook 500 s : la relève suivante se fait en plusieurs paquets de 1 000 lignes, rien de perdu",
           f"{full} appel(s) plein(s), max {mx} lignes, P {c.get('P')} (ref {ref_P}), E {c.get('E')}, O {c.get('O')}, D {c.get('D')}, M {c.get('M')}, A {c.get('A')}, {len(r['erreurs'])} erreur(s)", ok)
else:
    ajoute("paquets, gros tampon (hors §7)", "1 fichier", why or "ref manquant", False)

# ------------------------------------------------------------ configuration invalide
det, ok_cfg = [], True
for pr, cle in (("cfg_air_m", "SEUIL_AIR_M"), ("cfg_air_cap", "SEUIL_AIR_CAP"), ("cfg_garde", "GARDE_AIR_S"), ("cfg_decor", "DECOR_MAX")):
    nf_ = len(rrlogs(pr))
    msg = [l for l in dcslog(pr) if "configuration invalide" in l and cle in l]
    inj = resultats(pr).get("m1.collecteur_injecte")
    det.append(f"{cle} : {nf_} fichier(s), {len(msg)} ligne(s) 'configuration invalide', collecteur injecte={inj}")
    ok_cfg = ok_cfg and nf_ == 0 and len(msg) == 1 and inj == "0"
ajoute("configuration", "une valeur invalide de SEUIL_AIR_M, SEUIL_AIR_CAP, GARDE_AIR_S ou DECOR_MAX : agent inactif, 'configuration invalide' dans dcs.log",
       " ; ".join(det), ok_cfg)

# ------------------------------------------------------------ noms globaux
mauvais, vus = [], 0
for pr in PROFILS:
    rs = resultats(pr)
    for k, v in rs.items():
        if k.endswith(".globals") and rs.get(k.replace(".globals", ".collecteur_injecte")) == "1":
            vus += 1
            if v != "RRAGENT=1,RRAGENT_CFG=1,RR=0,RR_CFG=0":
                mauvais.append(f"{pr}:{v}")
ajoute("noms globaux", "ni RR ni RR_CFG dans l'environnement de la mission ; RRAGENT et RRAGENT_CFG y sont",
       f"{vus} mission(s) avec collecteur : " + ("toutes conformes" if not mauvais else "; ".join(mauvais)), vus > 0 and not mauvais)


# ------------------------------------------------------------ v1.1.0 : la coupe en parties
def parties(profil):
    fs = rrlogs(profil)
    erreurs, ps = valider_enregistrement(fs) if fs else (["aucun fichier"], [])
    return erreurs, ps


def lignes_de(ps, ty):
    return [x for p in ps for x in p[3]["rows"] if x[0] == ty]


def reprise_ok(ps):
    """Chaque objet encore vivant a la fin d'une partie (O sans D) a, dans la suivante, son O et un P au meme t, au debut."""
    mauvais = []
    for a, b in zip(ps, ps[1:]):
        ra, rb = a[3]["rows"], b[3]["rows"]
        vivants = {x[2] for x in ra if x[0] == "O"} - {x[2] for x in ra if x[0] == "D"}
        o_b = {x[2]: x for x in rb if x[0] == "O"}
        premier_p = {}
        for x in rb:
            if x[0] == "P" and x[2] not in premier_p:
                premier_p[x[2]] = x
        t_cut = {o_b[i][1] for i in vivants if i in o_b}
        mauvais += [f"p{b[0]}: {i} sans O" for i in vivants if i not in o_b]
        mauvais += [f"p{b[0]}: {i} sans P" for i in vivants if i in o_b and i not in premier_p and not any(x[0] == "D" and x[2] == i for x in rb)]
        mauvais += [f"p{b[0]}: {i} P a t={premier_p[i][1]} et O a t={o_b[i][1]}" for i in vivants if i in o_b and i in premier_p and premier_p[i][1] != o_b[i][1]]
        if len(t_cut) > 1:
            mauvais.append(f"p{b[0]}: t de reprise differents {sorted(t_cut)[:3]}")
        # la partie commence par H, 9 C, M (les J et la reprise viennent apres)
        if [x[0] for x in rb[:11]] != ["H"] + ["C"] * 9 + ["M"]:
            mauvais.append(f"p{b[0]}: debut {[x[0] for x in rb[:11]]}")
    return mauvais


def chaine_ok(ps, causes):
    """F raison partie (cause dans `causes`) sauf la derniere (fin, cause vide) ; meme identifiant ; parties 1, 2, 3."""
    ok = len(ps) >= 2
    for k, p in enumerate(ps):
        f = p[3]["rows"][-1]
        if k < len(ps) - 1:
            ok = ok and f[3] == "partie" and f[5] in causes
        else:
            ok = ok and f[3] == "fin" and f[5] == ""
    return ok and len({p[1] for p in ps}) == 1 and [p[0] for p in ps] == list(range(1, len(ps) + 1))


from collections import Counter  # noqa: E402

# DECOUPE_H seul, mode complet
e_ref, p_ref = parties("decoupe_ref")
e_d, ps_d = parties("decoupe")
if ps_d and p_ref:
    somme_e = Counter(tuple(x) for x in lignes_de(ps_d, "E")) == Counter(tuple(x) for x in lignes_de(p_ref, "E"))
    somme_a = len(lignes_de(ps_d, "A")) == len(lignes_de(p_ref, "A"))
    mq = reprise_ok(ps_d)
    ok = (not e_ref and not e_d and len(ps_d) >= 3 and chaine_ok(ps_d, ("duree",)) and somme_e and len(lignes_de(ps_d, "E")) == 112
          and not mq and all(not p[3]["erreurs"] for p in ps_d) and len(p_ref) == 1)
    ajoute("découpe : DECOUPE_H (complet)", "DECOUPE_H = 0,5 sur 6 000 s : au moins 3 parties, chacune valide seule ; F raison partie (cause duree) sauf la dernière (fin, cause vide) ; même enregistrement, parties 1, 2, 3… ; chaque objet vivant à la fin d'une partie a, au début de la suivante (H, 9 C, M, puis), son O et un P au même t ; la somme des E (ligne à ligne) égale celle du même scénario sans coupe : 112",
           f"{len(ps_d)} parties ({[p[0] for p in ps_d]}) ; erreurs {len(e_d)} {e_d[:2]} ; chaîne conforme : {chaine_ok(ps_d, ('duree',))} ; E par partie {[len([x for x in p[3]['rows'] if x[0] == 'E']) for p in ps_d]}, somme identique à la référence : {somme_e} ; A {len(lignes_de(ps_d, 'A'))}/{len(lignes_de(p_ref, 'A'))} ; reprise : {mq[:3] or 'conforme'}", ok)
else:
    ajoute("découpe : DECOUPE_H (complet)", "des parties", "aucun fichier", False)

# DECOUPE_H = 0 et VIDE_MIN = 0 : un seul fichier, identique au run ref hors H
rz = un("decoupe_zero")[0]
rr_ = un("ref")[0]
if rz and rr_:
    a = [masque(c) for c in rz["rows"] if c[0] != "H"]
    b = [masque(c) for c in rr_["rows"] if c[0] != "H"]
    diff = next((i + 1 for i, (x, y) in enumerate(zip(a, b)) if x != y), None)
    hz = de_type(rz, "H")[0]
    ok = len(a) == len(b) and diff is None and not rz["erreurs"] and hz[10] == "1" and fin_raison(rz) == "fin"
    ajoute("découpe : DECOUPE_H = 0", "DECOUPE_H = 0 et VIDE_MIN = 0 : un seul fichier, identique ligne à ligne au run ref hors la ligne H",
           f"{len(rrlogs('decoupe_zero'))} fichier ; {len(a)} lignes hors H / {len(b)} ; " + (f"1re différence ligne {diff}" if diff else "identiques"), ok and len(rrlogs("decoupe_zero")) == 1)
else:
    ajoute("découpe : DECOUPE_H = 0", "1 fichier", "fichier manquant", False)

# mode evenements coupé aussi
e_er, p_er = parties("decoupe_evenements_ref")
e_e, ps_e = parties("decoupe_evenements")
if ps_e and p_er:
    somme_e = Counter(tuple(x) for x in lignes_de(ps_e, "E")) == Counter(tuple(x) for x in lignes_de(p_er, "E"))
    ok = (not e_er and not e_e and len(ps_e) >= 3 and chaine_ok(ps_e, ("duree",)) and somme_e and not lignes_de(ps_e, "P") and not lignes_de(ps_e, "O")
          and all([x[0] for x in p[3]["rows"][:11]] == ["H"] + ["C"] * 9 + ["M"] for p in ps_e) and len(lignes_de(ps_e, "E")) == 112)
    ajoute("découpe : mode evenements", "mode evenements, DECOUPE_H = 0,5 : au moins 3 parties valides, H, C, M au début de chacune, ni O ni P ; somme des E égale à celle du même scénario sans coupe (112)",
           f"{len(ps_e)} parties ; erreurs {len(e_e)} {e_e[:2]} ; E {len(lignes_de(ps_e, 'E'))} ; somme identique : {somme_e} ; P/O : {len(lignes_de(ps_e, 'P'))}/{len(lignes_de(ps_e, 'O'))}", ok)
else:
    ajoute("découpe : mode evenements", "des parties", "aucun fichier", False)

# le serveur se vide : coupe à VIDE_MIN
def parties_reel(profil):
    v = resultats(profil).get("m1.parties_reel", "")
    return [float(x) for x in v.split(",") if x]


e_v, ps_v = parties("vide")
pr_v = parties_reel("vide")
if len(ps_v) == 2:
    f1 = ps_v[0][3]["rows"][-1]
    tmax = max(float(x[1]) for x in ps_v[1][3]["rows"] if x[0] in ("O", "P", "E", "J"))
    s2 = len([x for x in ps_v[1][3]["rows"] if x[0] == "S"])
    j2 = [x for x in ps_v[1][3]["rows"] if x[0] == "J"]
    ok = (not e_v and pr_v == [1020.0] and f1[3] == "partie" and f1[5] == "vide" and chaine_ok(ps_v, ("vide",)) and not reprise_ok(ps_v)
          and tmax <= 200.0 and s2 >= 30 and not j2)
    ajoute("découpe : le serveur se vide", "mission en pause (t figé à 200 s), le serveur (id 1) et un joueur connectés, le joueur part à 100 s réel : la coupe tombe au tour de la minute réelle suivant 100 + VIDE_MIN (15 min), soit 1 020 s, ni avant ni après ; F raison partie, cause vide ; le serveur n'est pas compté ; la partie neuve s'ouvre en pause (t ≤ 200), reprend les vivants, aucune J (le serveur n'est pas redit), ses S continuent",
           f"coupes à {pr_v} s réelles ; F {f1[3:6:2]} ; erreurs {len(e_v)} ; t max de la partie 2 {tmax:g} ; S dans la partie 2 : {s2} ; J dans la partie 2 : {len(j2)} ; reprise : {reprise_ok(ps_v)[:2] or 'conforme'}", ok)
else:
    ajoute("découpe : le serveur se vide", "2 parties", f"{len(ps_v)} partie(s), coupes {pr_v}", False)

e_r, ps_r = parties("vide_retour")
pr_r = parties_reel("vide_retour")
ok = len(ps_r) == 2 and not e_r and pr_r == [2400.0] and chaine_ok(ps_r, ("vide",))
ajoute("découpe : un joueur revient", "un joueur revient 14 min après le départ du premier (VIDE_MIN − 1) : pas de coupe à 1 020 s, le compte repart de zéro ; il repart à 1 500 s : une seule coupe, à 2 400 s (1 500 + 15 min) ; la partie close contient les deux connexions et sa J connexion de retour",
       f"coupes à {pr_r} s réelles ; {len(ps_r)} parties ; erreurs {len(e_r)} ; J connexion de la partie 1 : {len([x for p in ps_r[:1] for x in p[3]['rows'] if x[0] == 'J' and x[3] == 'connexion'])}", ok)

n_sj = len(rrlogs("sans_joueur"))
r_sj = valider(rrlogs("sans_joueur")[0]) if n_sj == 1 else None
ok = n_sj == 1 and r_sj and not r_sj["erreurs"] and not parties_reel("sans_joueur") and r_sj["comptes"].get("S", 0) >= 40 and fin_raison(r_sj) == "fin"
ajoute("découpe : sans joueur", "mission en pause, seul le serveur se connecte (aucun joueur, aucune connexion de joueur) : aucune coupe sur VIDE_MIN, un seul fichier, 3 000 s réelles",
       f"{n_sj} fichier ; coupes {parties_reel('sans_joueur')} ; S {r_sj['comptes'].get('S') if r_sj else None}", ok)

# configuration invalide : DECOUPE_H et VIDE_MIN
det, ok_cfg = [], True
for pr, cle in (("cfg_decoupe", "DECOUPE_H"), ("cfg_vide", "VIDE_MIN")):
    nf_ = len(rrlogs(pr))
    msg = [l for l in dcslog(pr) if "configuration invalide" in l and cle in l]
    inj = resultats(pr).get("m1.collecteur_injecte")
    det.append(f"{cle} : {nf_} fichier(s), {len(msg)} ligne(s) 'configuration invalide', collecteur injecte={inj}")
    ok_cfg = ok_cfg and nf_ == 0 and len(msg) == 1 and inj == "0"
ajoute("configuration (v1.1.0)", "DECOUPE_H = 0,1 (sous 0,5) ou VIDE_MIN en texte : agent inactif, 'configuration invalide' dans dcs.log", " ; ".join(det), ok_cfg)

# ------------------------------------------------------------ addendum 3 : J reprise
e_d, ps_d = parties("decoupe")
tetes = []
for pt in ps_d[1:]:
    rws = pt[3]["rows"]
    js = [x for x in rws if x[0] == "J"]
    # les J de tete : celles qui precedent la premiere O ; elles sont toutes "reprise" et il n'y a aucune J connexion avant la premiere O
    prem_o = next((i for i, x in enumerate(rws) if x[0] == "O"), len(rws))
    tete = [x for x in rws[:prem_o] if x[0] == "J"]
    tetes.append((len(tete), {x[3] for x in tete}))
j1 = {x[3] for x in ps_d[0][3]["rows"] if x[0] == "J"} if ps_d else set()
ok = bool(ps_d) and len(ps_d) >= 3 and not e_d and all(n > 0 and a == {"reprise"} for n, a in tetes) and "reprise" not in j1
ajoute("découpe : J reprise", "DECOUPE_H = 0,5, des joueurs présents à chaque coupe : en tête de chaque partie >= 2, les joueurs présents s'écrivent en J d'action reprise (jamais connexion), avant le premier O ; la partie 1 n'a aucune reprise ; le validateur les accepte",
       f"{len(ps_d)} parties ; J de tête des parties >= 2 : {tetes} ; actions de la partie 1 : {sorted(j1)} ; erreurs {len(e_d)}", ok)

with tempfile.TemporaryDirectory() as td_:
    def fichier_v5(nom, partie, corps):
        base = "rr_20261205-000000_T"
        h = ["H", "rrlog", "6", VER, "T", "Caucasus", "1985-06-15", "28800", "2026-12-05T00:00:00Z", base, str(partie)]
        cs = [["C", "0", "0", "41.0", "41.0", "0"][:5] for _ in range(9)]
        f_ = ["F", "2026-12-05T00:01:00Z", "10.000", "fin", "H=1", ""]
        chemin_ = os.path.join(td_, nom + ".rrlog" if partie == 1 else base + "_" + str(partie) + ".rrlog")
        if partie == 1:
            chemin_ = os.path.join(td_, base + ".rrlog")
        lignes_ = [h] + cs + [["M"] + ["0"] * 19] + corps + [f_]
        open(chemin_, "w", encoding="utf-8").write("\n".join("\t".join(x) for x in lignes_) + "\n")
        return chemin_

    jr = ["J", "10.000", "2026-12-05T00:00:30Z", "reprise", "2", "Pilote1", "ucid-1", "2", "Eagle-1-1"]
    oo = ["O", "10.000", "1", "", "avion", "F-5E-3", "F #1", "2", "2", "Eagle-1", "Pilote1", "", "", ""]
    msgs = {}
    for cas, partie, corps in (("tête de partie 2", 2, [jr]), ("partie 1", 1, [jr]), ("après un O", 2, [oo, jr]), ("après une connexion", 2, [["J", "10.000", "2026-12-05T00:00:30Z", "connexion", "2", "Pilote1", "ucid-1", "2", "Eagle-1-1"], jr])):
        r_ = valider(fichier_v5("v_" + cas.replace(" ", "_"), partie, corps))
        msgs[cas] = [e for e in r_["erreurs"] if "reprise" in e]
ok = (not msgs["tête de partie 2"] and msgs["partie 1"] and msgs["après un O"] and msgs["après une connexion"])
ajoute("validateur : J reprise", "le validateur accepte reprise en tête d'une partie >= 2 et la refuse en partie 1, après la première ligne de donnees (O) et après une J connexion",
       " ; ".join(f"{k} : {'refusée' if v else 'acceptée'}" for k, v in msgs.items()), ok)

# ------------------------------------------------------------ chargeur : fichiers
def globaux_ecrits(chemin):
    r = subprocess.run(["luac5.1", "-l", "-p", chemin], capture_output=True, text=True)
    return sorted({l.split(";")[-1].strip() for l in r.stdout.splitlines() if "SETGLOBAL" in l})


gl = {os.path.basename(f): globaux_ecrits(f) for f in (agent, noyau)}
ajoute("chargeur : aucun global", "ni le chargeur ni le noyau n'écrivent de variable globale (rien ne survit à un rechargement : tout l'état est local au morceau)",
       str(gl), all(not v for v in gl.values()))

blk = lambda s, deb: s[s.index(deb) + len(deb):].split("\n}", 1)[0]
same = blk(open(reglages_f, encoding="utf-8").read(), "return {") == blk(src, "local RR_DEFAUTS = {")
rl = subprocess.run(["lua5.1", "-e", "local t = assert(loadfile(%r)); setfenv(t, {}); local r = t(); local n = 0; for _ in pairs(r) do n = n + 1 end; print(n)" % reglages_f], capture_output=True, text=True)
ajoute("chargeur : fichier de réglages", "le fichier de réglages du paquet se charge sans rien appeler (environnement vide), rend 16 réglages, et son bloc est identique, à l'octet, aux défauts du noyau",
       f"réglages rendus {rl.stdout.strip() or rl.stderr.strip()} ; bloc identique {same}", same and rl.stdout.strip() == "16")

# ------------------------------------------------------------ chargeur (addendum 2)
def lignes_fichier(f):
    return [l.split("\t") for l in open(f, encoding="utf-8").read().splitlines()]


def types_de(f):
    return Counter(l[0] for l in lignes_fichier(f))


def entete(f):
    return lignes_fichier(f)[0]


def dernier(f):
    return lignes_fichier(f)[-1]


# le noyau est remplace entre deux missions
fs = rrlogs("chargeur_noyaux")
hs = [entete(f)[3] for f in fs]
lg = dcslog("chargeur_noyaux")
ok = hs == [VER, VER_SUIV] and all(dernier(f)[3] == "fin" for f in fs) and any(("noyau " + VER_SUIV) in l and "chargeur 1" in l for l in lg) and not [l for l in lg if l.startswith("ERROR")]
ajoute("chargeur : noyau remplace", "deux missions de suite, le noyau remplacé entre les deux (version A puis B) : la seconde H porte B, chaque fichier finit par F fin, dcs.log dit « chargeur 1, noyau B » au début de la seconde, aucune erreur",
       f"H agent {hs} ; F {[dernier(f)[3] for f in fs]} ; erreurs dcs.log {len([l for l in lg if l.startswith('ERROR')])}", ok)

# noyau casse : le precedent sert encore
fs = rrlogs("chargeur_casse")
lg = dcslog("chargeur_casse")
err = [l for l in lg if l.startswith("ERROR")]
ok = (len(fs) == 4 and all(entete(f)[3] == VER and dernier(f)[3] == "fin" for f in fs) and len(err) == 3
      and all("sert encore" in l for l in err) and "illisible" in err[0] and "en erreur" in err[1] and "ne rend pas" in err[2])
ajoute("chargeur : noyau cassé", "noyau illisible (syntaxe), en erreur à l'exécution, puis qui ne rend pas la table attendue, aux missions 2, 3 et 4 : les 4 missions sont enregistrées par le noyau chargé à la première (H 1.2.0, F fin), une ligne ERROR par mission fautive qui dit que le noyau précédent sert encore, rien ne remonte à DCS",
       f"{len(fs)} fichiers ; H {[entete(f)[3] for f in fs]} ; {len(err)} ligne(s) ERROR ; " + " / ".join(l.split('] ', 1)[1][:40] for l in err), ok)

# pas de noyau du tout
lg = dcslog("chargeur_absent")
err = [l for l in lg if l.startswith("ERROR")]
rs = resultats("chargeur_absent")
ok = (len(rrlogs("chargeur_absent")) == 0 and len(err) == 3 and all("ne fait rien" in l for l in err) and rs.get("m2.collecteur_injecte") == "0"
      and rs.get("profil") == "chargeur_absent")
ajoute("chargeur : pas de noyau", "aucun noyau (ni au chargement de DCS ni aux deux missions) : aucun fichier, aucun plantage (les deux missions vont au bout), une ligne ERROR au chargement et une par mission, qui dit que l'agent ne fait rien",
       f"{len(rrlogs('chargeur_absent'))} fichier(s) ; {len(err)} ligne(s) ERROR ; collecteur injecté {rs.get('m2.collecteur_injecte')}", ok)

fs = rrlogs("chargeur_remplace")
ok = len(fs) == 1 and dernier(fs[0])[3] == "fin" and len([l for l in dcslog("chargeur_remplace") if l.startswith("ERROR")]) == 2
ajoute("chargeur : noyau remis", "pas de noyau à la première mission, remis avant la seconde : la seconde est enregistrée (un seul fichier), deux lignes ERROR avant",
       f"{len(fs)} fichier(s) ; {len([l for l in dcslog('chargeur_remplace') if l.startswith('ERROR')])} ligne(s) ERROR", ok)

# reglages relus a chaque mission
fs = rrlogs("chargeur_reglages")
lg = dcslog("chargeur_reglages")
if len(fs) == 4:
    ty = [types_de(f) for f in fs]
    modes = ["P" if c.get("P") else "-" for c in ty]
    ok = (modes == ["P", "-", "-", "P"] and not ty[1].get("O") and not ty[2].get("O")
          and len([l for l in lg if "reglages illisibles" in l and "precedents servent encore" in l]) == 1
          and len([l for l in lg if "reglage(s) inconnu(s) ignore(s) : PAS_UN_REGLAGE" in l]) == 1
          and all(dernier(f)[3] == "fin" for f in fs))
    ajoute("chargeur : réglages relus", "réglage changé entre deux missions pris en compte (complet, evenements, puis un fichier illisible : les réglages précédents servent encore, une ligne ERROR ; puis complet avec un réglage inconnu : ignoré, une ligne WARNING)",
           f"positions par fichier {modes} ; illisible {len([l for l in lg if 'reglages illisibles' in l])} ; inconnu {len([l for l in lg if 'PAS_UN_REGLAGE' in l])}", ok)
else:
    ajoute("chargeur : réglages relus", "4 fichiers", f"{len(fs)} fichier(s)", False)

# un rappel du noyau leve
stub_p = os.path.join(racine, "chargeur_rappel", "stub.txt")
stub = open(stub_p, encoding="utf-8").read() if os.path.exists(stub_p) else ""
lg = dcslog("chargeur_rappel")
err = [l for l in lg if "erreur du noyau 9.0.0 (onPlayerConnect)" in l]
d_ = dict(x.split("=") for x in stub.split()) if stub else {}
ok = (len(err) == 1 and d_.get("debut") == "1" and int(d_.get("image", 0)) >= 500 and d_.get("stop") == "1" and int(d_.get("slot", 0)) >= 1)
ajoute("chargeur : un rappel qui lève", "onPlayerConnect du noyau lève une erreur à chaque connexion : une seule ligne ERROR pour la mission, et les autres rappels continuent (début, images, changements de slot, arrêt)",
       f"{len(err)} ligne(s) ; {stub}", ok)

# ================================================================== v1.2.0 : le decor, la hauteur sol, l'id_ qui renait
import hashlib  # noqa: E402


def decor_de(r):
    return [x for x in r["rows"] if x[0] == "O" and x[4] == "decor"]


def idx_e(rows, ident):
    return [i for i, x in enumerate(rows) if x[0] == "E" and ident in (x[4], x[5])]


# ------------------------------------------------------------ le run ref est celui de la base 4e18bf4, hors ce que le lot ajoute
def masque_ref(c, v6):
    c = list(c)
    if c[0] == "H":
        c[2], c[3], c[8], c[9] = "*", "*", "*", "*"          # version du format, version de l'agent, dates reelles, nom de l'enregistrement
    elif c[0] == "J":
        c[2] = "*"
    elif c[0] in ("S", "F", "Z"):
        c[1] = "*"
    if c[0] == "S":
        c[9] = "*"                                            # octets ecrits : les P sont plus longs de leur agl
    if c[0] == "P" and v6:
        c = c[:8]                                             # sans le champ agl
    return c


EMPREINTE_REF_BASE = "b3d859ef46bcde55404edee2532291d447bcf4509090579aad97e03b733d6bbd"   # le run ref de 4e18bf4 (RRA-V1.1.0), meme masque
r, why = un("ref")
if r:
    h_ref = hashlib.sha256("\n".join("\t".join(masque_ref(c, True)) for c in r["rows"]).encode("utf-8")).hexdigest()
    ajoute("ref : identique à la base", "le run ref (24 708 lignes) est, ligne à ligne, celui de l'agent 1.1.0 (4e18bf4), hors H (version du format et de l'agent, dates), les dates réelles de J, S, F, Z, les octets écrits des S et le 9e champ des P : empreinte sha256 des lignes ainsi masquées (à mettre à jour si un lot change le scénario ref)",
           f"{len(r['rows'])} lignes ; empreinte {h_ref[:16]}… attendue {EMPREINTE_REF_BASE[:16]}…", len(r["rows"]) == 24708 and h_ref == EMPREINTE_REF_BASE)
else:
    ajoute("ref : identique à la base", "1 fichier", why, False)

# ------------------------------------------------------------ le decor (une O `decor` par objet du decor rencontre dans un E, et par partie)
r, why = un("decor")
r_sans, why_sans = un("decor_sans_object")
if r and r_sans:
    rows = r["rows"]
    dec = decor_de(r)
    ids = [x[2] for x in dec]
    ev = de_type(r, "E")
    # le batiment (getID 777) : HIT 50, KILL 51, DEAD 52 (initiateur) ; l'arbre (sans getID) : HIT 53, HIT 55 ; la cloture : HIT 54, getCategory en erreur
    bat = [x for x in dec if x[3] == "777"]
    arb = [x for x in dec if x[3] == "" and x[5] == "Tree.Pine"]
    ok_o = (len(dec) == 2 and len(bat) == 1 and len(arb) == 1
            and bat[0][1] == "50.000" and bat[0][5:7] == ["Building House", "Maison 1"]
            and arb[0][1] == "53.000" and arb[0][6] == "Pin 12"
            and all(x[7:14] == [""] * 7 and len(x) == 14 for x in dec))
    mal_place = []
    for x in dec:
        ie = idx_e(rows, x[2])
        io = rows.index(x)
        if not ie or io != ie[0] - 1 or rows[ie[0]][1] != x[1]:
            mal_place.append(x[2])
    n_e = {x[2]: len(idx_e(rows, x[2])) for x in dec}
    ajoute("decor : O", "2 O decor (le batiment, getID 777, a t=50 ; l'arbre sans getID, a t=53, tabulation du nom nettoyee) : 14 champs, coalition, pays, groupe, joueur et armes vides ; chacune juste avant le premier E qui cite son id_, au meme t",
           f"{len(dec)} O decor ; batiment {[x[1:7] for x in bat]} ; arbre {[x[1:7] for x in arb]} ; mal placee(s) : {mal_place or 'aucune'} ; E par objet {list(n_e.values())}",
           ok_o and not mal_place and sorted(n_e.values()) == [2, 3])
    # aucun P, D ni A pour un objet du decor ; absent du compte des objets suivis
    autres = [x for x in rows if x[0] in ("P", "D", "A") and x[2] in ids]

    def tracked(rr):
        return [x[7] for x in rr["rows"] if x[0] == "S"]
    ajoute("decor : jamais suivi", "aucune P, D ni A pour un objet du decor ; le compte des objets suivis de chaque S est celui du meme run sans decor decrit",
           f"{len(autres)} P/D/A ; objets suivis (S) {tracked(r)} contre {tracked(r_sans)} sans decor decrit",
           not autres and tracked(r) == tracked(r_sans) and len(tracked(r)) >= 3)
    # le DEAD dont l'initiateur est le batiment ne redonne pas d'O
    dead = [i for i, x in enumerate(rows) if x[0] == "E" and x[3] == "S_EVENT_DEAD" and x[4] == bat[0][2]] if bat else []
    o_bat = [i for i, x in enumerate(rows) if x[0] == "O" and bat and x[2] == bat[0][2]]
    ok_dead = (len(dead) == 1 and len(o_bat) == 1 and o_bat[0] < dead[0] and not [x for x in rows[dead[0] - 1:dead[0] + 1] if x[0] == "O"])
    ajoute("decor : DEAD", "le S_EVENT_DEAD dont l'initiateur est le batiment (t=52) ne redonne pas d'O : une seule O pour son id_, avant le DEAD, et aucune O juste avant ni juste apres le DEAD",
           f"{len(dead)} DEAD du batiment ; O du batiment : {len(o_bat)} (ligne {o_bat[0] + 1 if o_bat else '-'}, DEAD ligne {dead[0] + 1 if dead else '-'}) ; lignes voisines du DEAD : {[x[0] for x in rows[dead[0] - 1:dead[0] + 2]] if dead else '-'}", ok_dead)
    # l'objet dont getCategory leve une erreur : pas d'O, son E intact
    ee = [x for x in ev if x[1] == "54.000"]
    cat_o = [x for x in rows if x[0] == "O" and ee and x[2] == ee[0][5]]
    ok_err = (len(ee) == 1 and ee[0][5] != "" and not cat_o and ee[0][3] == "S_EVENT_HIT" and ee[0][12:15] == ["3200", "4200", "42"]
              and ee[0][15] == "Pilote2" and len(ee[0]) == 20)
    ajoute("decor : getCategory en erreur", "l'objet dont getCategory leve une erreur n'a pas d'O et son E (t=54) est intact (id_ de la cible, position, joueur de l'initiateur)",
           f"{len(ee)} E a t=54, O de la cible : {len(cat_o)}, position {ee[0][12:15] if ee else '-'}, joueur {ee[0][15] if ee else '-'}", ok_err)

    # le run sans decor decrit (Object absent de l'environnement de la mission) = le run avec decor moins les deux O decor
    def sans_o(rr):
        out = []
        for x in rr["rows"]:
            if x[0] == "O" and x[4] == "decor":
                continue
            x = list(x)
            if x[0] == "H":
                x[8], x[9] = "*", "*"       # l'heure de debut et l'identifiant du fichier (rr_<date>-<heure reelle a la seconde>_...)
            elif x[0] == "J":
                x[2] = "*"
            elif x[0] in ("S", "F", "Z"):
                x[1] = "*"
            if x[0] == "S":
                x[8], x[9] = "*", "*"       # lignes et octets ecrits : les deux O decor en font partie
            if x[0] == "F":
                x[4] = ",".join(y for y in x[4].split(",") if not y.startswith("O="))
            out.append(x)
        return out
    a, b = sans_o(r), sans_o(r_sans)
    diff = next((i + 1 for i, (x, y) in enumerate(zip(a, b)) if x != y), None)
    ajoute("decor : rien d'autre ne change", "sans Object dans l'environnement de la mission (aucune O decor), le fichier est celui du run avec decor, moins ses 2 O decor : memes E, memes P, memes D (S et F hors comptes de lignes, d'octets et d'O)",
           f"{len(a)} / {len(b)} lignes" + (f", 1re difference ligne {diff}" if diff else ", identiques") + f" ; O decor sans Object : {len(decor_de(r_sans))} ; dcs.log sans Object : {len([l for l in dcslog('decor_sans_object') if 'DECOR_MAX' in l or 'decor en erreur' in l])} avertissement(s) du decor",
           len(a) == len(b) and diff is None and not decor_de(r_sans) and not r_sans["erreurs"] and not r["erreurs"]
           and not [l for l in dcslog("decor_sans_object") if "DECOR_MAX" in l or "decor en erreur" in l])
else:
    ajoute("decor : O", "profils decor et decor_sans_object : 1 fichier chacun", f"decor {why} ; decor_sans_object {why_sans}", False)

# mode evenements : aucune O decor (rien n'est lu), les E sont ecrits
r, why = un("decor_evenements")
if r and r_sans:
    c = r["comptes"]
    ok = (not decor_de(r) and c.get("O", 0) == 0 and c.get("P", 0) == 0 and c.get("E") == r_sans["comptes"].get("E") and c.get("E", 0) >= 9
          and not r["erreurs"])
    ajoute("decor : mode evenements", "aucune O decor (ni aucune O, aucune P) ; tous les E ecrits comme sans decor",
           f"O decor {len(decor_de(r))}, O {c.get('O', 0)}, P {c.get('P', 0)}, E {c.get('E')} (sans decor decrit : {r_sans['comptes'].get('E')}), {len(r['erreurs'])} erreur(s)", ok)
else:
    ajoute("decor : mode evenements", "1 fichier", why, False)

# DECOR_MAX = 1 : une seule O decor, un seul avertissement
r, why = un("decor_max")
r_d, _ = un("decor")
if r and r_d:
    dec = decor_de(r)
    av = [l for l in dcslog("decor_max") if "DECOR_MAX" in l]
    ok = (len(dec) == 1 and dec[0][3] == "777" and len(av) == 1 and r["comptes"].get("E") == r_d["comptes"].get("E") and not r["erreurs"]
          and not [x for x in r["rows"] if x[0] == "O" and x[2] in [y[2] for y in decor_de(r_d)] and x not in dec])
    ajoute("decor : DECOR_MAX", "DECOR_MAX = 1 : une seule O decor (le batiment), un seul avertissement dans dcs.log, les E continuent (9, comme avec 2000)",
           f"{len(dec)} O decor, {len(av)} avertissement(s) DECOR_MAX, E {r['comptes'].get('E')}/{r_d['comptes'].get('E')}, {len(r['erreurs'])} erreur(s)", ok)
else:
    ajoute("decor : DECOR_MAX", "1 fichier", why, False)

# deux parties : le meme batiment cite dans chacune a une O decor dans chacune (jamais repris en tete de partie)
e_dp, ps_dp = parties("decor_parties")
if len(ps_dp) == 2 and not e_dp:
    det, ok_dp = [], True
    ouv = []
    for k, pt in enumerate(ps_dp):
        rws = pt[3]["rows"]
        dc = decor_de({"rows": rws})
        ids_k = [x[2] for x in dc]
        # chacune juste avant le premier E qui cite son id_, au meme t
        mal = [x[2] for x in dc if not idx_e(rws, x[2]) or rws.index(x) != idx_e(rws, x[2])[0] - 1 or rws[idx_e(rws, x[2])[0]][1] != x[1]]
        # le decor n'est repris ni en tete de partie ni par un P, D ou A
        tete_ok = all(x[4] != "decor" for x in rws[:next((i for i, y in enumerate(rws) if y[0] in ("E", "P")), len(rws))] if x[0] == "O")
        autres_k = [x for x in rws if x[0] in ("P", "D", "A") and x[2] in ids_k]
        det.append(f"partie {pt[0]} : {len(dc)} O decor {[(x[1], x[5]) for x in dc]}, mal placee(s) {mal or 'aucune'}, P/D/A du decor {len(autres_k)}")
        ok_dp = ok_dp and len(dc) == 2 and not mal and not autres_k and tete_ok
        ouv.append({x[2] for x in dc})
    t_p2 = [float(x[1]) for x in decor_de({"rows": ps_dp[1][3]["rows"]})]
    ok_dp = ok_dp and ouv[0] == ouv[1] and len(ouv[0]) == 2 and t_p2 == [1900.0, 1901.0] and chaine_ok(ps_dp, ("duree",))
    ajoute("decor : une O par partie", "DECOUPE_H = 0,5 sur 2 400 s : le batiment et l'arbre, cites dans la partie 1 (t=50, 53) et de nouveau dans la partie 2 (t=1900, 1901), ont une O decor dans chacune, avant leur premier E de la partie, au meme t ; la cloture (getCategory en erreur) aucune ; le decor n'est pas repris en tete de la partie 2, ni P, ni D, ni A ; chaque partie valide",
           " ; ".join(det) + f" ; memes id_ dans les deux parties : {ouv[0] == ouv[1]}", ok_dp)
else:
    ajoute("decor : une O par partie", "2 parties valides", f"{len(ps_dp)} partie(s), erreurs {e_dp[:2]}", False)

# DECOR_MAX par partie : 1 O decor dans chaque partie, un avertissement par partie
e_dm, ps_dm = parties("decor_parties_max")
if len(ps_dm) == 2 and not e_dm and len(ps_dp) == 2:
    n_dec = [len(decor_de({"rows": pt[3]["rows"]})) for pt in ps_dm]
    av = [l for l in dcslog("decor_parties_max") if "DECOR_MAX" in l]
    e_ref_ = [len([x for x in pt[3]["rows"] if x[0] == "E"]) for pt in ps_dp]
    e_max_ = [len([x for x in pt[3]["rows"] if x[0] == "E"]) for pt in ps_dm]
    premiers = [decor_de({"rows": pt[3]["rows"]})[0][3] if decor_de({"rows": pt[3]["rows"]}) else None for pt in ps_dm]
    ok = n_dec == [1, 1] and len(av) == 2 and e_ref_ == e_max_ and premiers == ["777", "777"]
    ajoute("decor : DECOR_MAX par partie", "DECOR_MAX = 1 sur deux parties : une seule O decor dans chacune (le batiment, getID 777), pas une seule pour la mission ; un avertissement DECOR_MAX par partie ; les E continuent (les memes qu'avec 2000)",
           f"O decor par partie {n_dec} ; {len(av)} avertissement(s) ; E par partie {e_max_} contre {e_ref_} ; premier getID {premiers}", ok)
else:
    ajoute("decor : DECOR_MAX par partie", "2 parties valides", f"{len(ps_dm)} partie(s), erreurs {e_dm[:2]}", False)

# ------------------------------------------------------------ agl, 9e champ de P (aeronefs et armes suivies, depuis 1.6.0)
def h_sim(x, z):
    """Le relief de banc/sim.lua : land.getHeight({ x = x, y = z })."""
    return 100 + 0.002 * x + 0.001 * z


def agl_faux(ps_, avec):
    """Les P de `avec` dont le 9e champ est vide ou s'ecarte de int(alt - h(x, z)) de plus de 1 m (x, z et alt de la ligne sont arrondis)."""
    return [x for x in ps_ if x[8] == "" or abs(int(x[8]) - (int(x[5]) - h_sim(int(x[3]), int(x[4])))) > 1.0]


r, why = un("ref")
if r:
    rows = r["rows"]
    cat = {x[2]: x[4] for x in rows if x[0] == "O"}
    ps = de_type(r, "P")
    air = [x for x in ps if cat.get(x[2]) in ("avion", "helico")]
    arm = [x for x in ps if cat.get(x[2]) == "arme"]
    aut = [x for x in ps if cat.get(x[2]) not in ("avion", "helico", "arme")]
    ecart = agl_faux(air + arm, True)
    vides = [x for x in aut if x[8] != ""]
    arm_diff = [x for x in arm if x[8] != "" and int(x[8]) != int(x[5])]
    n_calls = int(resultats("ref").get("m1.getheight_calls", -1))
    ajoute("agl : P", "chaque P d'aeronef ou d'arme suivie a un 9e champ entier egal a int(alt - h(x, z)) (h : le relief du sim, +-1 m pour l'arrondi de x, z et alt), au moins un P d'arme a agl different de alt ; chaque P d'un autre objet a un 9e champ vide ; land.getHeight appele autant de fois que de P d'aeronef et d'arme ecrits",
           f"{len(air)} P d'aeronef et {len(arm)} P d'arme, {len(ecart)} hors de la valeur attendue, {len(arm_diff)} P d'arme a agl different de alt ; {len(aut)} P d'autres objets, {len(vides)} avec un agl ; {n_calls} appels de land.getHeight pour {len(air) + len(arm)} P d'aeronef et d'arme",
           len(air) > 20000 and len(arm) > 100 and not ecart and bool(arm_diff) and len(aut) > 1000 and not vides and n_calls == len(air) + len(arm))
    # un agl negatif s'ecrit tel quel (aeronef au parking sous le relief) ; le releve a l'arret ecrit au redemarrage porte l'agl de son point
    neg = [x for x in air if int(x[8]) < 0]
    id14 = next((o[2] for o in rows if o[0] == "O" and o[6] == "F-5E-3 #14"), "")
    p14 = [x for x in ps if x[2] == id14]
    arret = [x for x in p14 if float(x[1]) <= 1500]
    mouv = [x for x in p14 if float(x[1]) > 1500]
    ok_pend = bool(arret) and arret[-1][8] == "-70" and bool(mouv) and mouv[0][8] != ""
    ajoute("agl : negatif et releve a l'arret", "un agl negatif s'ecrit tel quel ; le dernier P a l'arret de l'aeronef n° 14 (ecrit au redemarrage, t=1500) porte l'agl de son propre point (-70), le premier en mouvement le sien",
           f"{len(neg)} P d'aeronef a agl negatif ; n° 14 : dernier a l'arret t={arret[-1][1] if arret else '-'} agl {arret[-1][8] if arret else '-'}, premier en mouvement t={mouv[0][1] if mouv else '-'} agl {mouv[0][8] if mouv else '-'}",
           len(neg) > 0 and ok_pend)
    # sans land / getHeight en erreur : 9e champ vide, rien d'autre ne change
    r_ref, _ = un("land_ref")
    det, ok_l = [], bool(r_ref)
    for pr in ("sans_land", "land_erreur"):
        rr_, _ = un(pr)
        if not (rr_ and r_ref):
            ok_l = False
            det.append(f"{pr} : fichier manquant")
            continue

        def norm(rr):
            out = []
            for x in rr["rows"]:
                x = list(x)
                if x[0] == "P" and len(x) > 8:
                    x[8] = ""
                if x[0] == "H":
                    x[8], x[9] = "*", "*"       # l'heure de debut et l'identifiant du fichier (rr_<date>-<heure reelle a la seconde>_...)
                elif x[0] == "J":
                    x[2] = "*"
                elif x[0] in ("S", "F", "Z"):
                    x[1] = "*"
                if x[0] == "S":
                    x[8], x[9] = "*", "*"
                out.append(x)
            return out
        a, b = norm(r_ref), norm(rr_)
        diff = next((i + 1 for i, (u, v) in enumerate(zip(a, b)) if u != v), None)
        cats_p = {x[2]: x[4] for x in rr_["rows"] if x[0] == "O"}
        pl = [x for x in de_type(rr_, "P") if cats_p.get(x[2]) in ("avion", "helico")]
        tous_vides = bool(pl) and all(x[8] == "" for x in pl)
        appels = int(resultats(pr).get("m1.getheight_calls", -1))
        ok_l = ok_l and len(a) == len(b) and diff is None and tous_vides and not rr_["erreurs"]
        det.append(f"{pr} : {len(pl)} P d'aeronef, tous a agl vide : {tous_vides}, {len(a)}/{len(b)} lignes" + (f", 1re difference ligne {diff}" if diff else ", identiques a land_ref hors agl")
                   + f", appels de land.getHeight {appels}")
    ajoute("agl : sans land, en erreur", "sans `land` (ou land.getHeight qui leve une erreur) : le 9e champ des P d'aeronef est vide, le fichier est celui du run avec land (300 s) a l'agl pres",
           " ; ".join(det), ok_l)
    # le premier P d'un objet repris en tete de la partie 2 a son agl (un aeronef), vide (un vehicule)
    e_rp, ps_rp = parties("renait_parties")
    if len(ps_rp) == 2 and not e_rp:
        rws = ps_rp[1][3]["rows"]
        cats2 = {x[2]: x[4] for x in rws if x[0] == "O"}
        prem = {}
        for x in rws:
            if x[0] == "P" and x[2] not in prem:
                prem[x[2]] = x
        reprises = [i for i in prem if cats2.get(i) in ("avion", "helico") and prem[i][1] == "1800.000"]
        ok_rp = bool(reprises) and all(prem[i][8] != "" and abs(int(prem[i][8]) - (int(prem[i][5]) - h_sim(int(prem[i][3]), int(prem[i][4])))) <= 1.0 for i in reprises)
        sols = [i for i in prem if cats2.get(i) == "sol" and prem[i][1] == "1800.000"]
        ok_rp = ok_rp and bool(sols) and all(prem[i][8] == "" for i in sols)
        ajoute("agl : P de reprise", "le premier P d'un aeronef repris en tete de partie (t=1800) a son agl, de son propre point ; celui d'un vehicule repris est vide",
               f"{len(reprises)} aeronef(s) repris avec agl {[prem[i][8] for i in reprises][:4]} ; {len(sols)} vehicule(s) repris, agl vide : {all(prem[i][8] == '' for i in sols)}", ok_rp)
    else:
        ajoute("agl : P de reprise", "2 parties valides", f"{len(ps_rp)} partie(s)", False)
else:
    ajoute("agl : P", "1 fichier", why, False)

# ------------------------------------------------------------ agl des armes suivies (1.6.0) : bombe, roquette, missile tires avant 300 s
def vie_arme(r_, id_):
    return [x for x in r_["rows"] if x[0] in ("O", "P", "D") and x[2] == id_]


r, why = un("armes_agl")
if r:
    cat = {x[2]: x[4] for x in r["rows"] if x[0] == "O"}
    typ = {x[2]: x[5] for x in r["rows"] if x[0] == "O"}
    ps = de_type(r, "P")
    arm_ids = [i for i, c_ in cat.items() if c_ == "arme"]
    arm = [x for x in ps if cat.get(x[2]) == "arme"]
    air = [x for x in ps if cat.get(x[2]) in ("avion", "helico")]
    aut = [x for x in ps if cat.get(x[2]) not in ("avion", "helico", "arme")]
    ecart = agl_faux(arm, True)
    vides = [x for x in aut if x[8] != ""]
    diff = [x for x in arm if x[8] != "" and int(x[8]) != int(x[5])]
    n_calls = int(resultats("armes_agl").get("m1.getheight_calls", -1))
    types = sorted(typ[i] for i in arm_ids)
    ajoute("agl : armes (bombe, roquette, missile)", "la bombe (Mk-82), la roquette (Hydra-70) et les missiles (AIM-9P) du profil armes_agl ont chacun des P a agl = int(alt - h(x, z)) (+-1 m) ; au moins un P d'arme a agl different de alt ; les autres objets gardent un agl vide ; land.getHeight appelee autant de fois que de P d'aeronef et d'arme ecrits",
           f"armes suivies {types} ; {len(arm)} P d'arme, {len(ecart)} hors de la valeur attendue, {len(diff)} a agl different de alt ; {len(vides)} P d'autres objets avec un agl ; {n_calls} appels pour {len(air) + len(arm)} P",
           "Mk-82" in types and "Hydra-70" in types and "AIM-9P" in types and len(arm) > 20 and not ecart and bool(diff) and not vides
           and n_calls == len(air) + len(arm) and not r["erreurs"])
    # le dernier P d'une bombe avant sa D porte l'agl de son propre point
    bombe = next((i for i in arm_ids if typ[i] == "Mk-82"), None)
    vb = vie_arme(r, bombe) if bombe else []
    pb = [x for x in vb if x[0] == "P"]
    db = [x for x in vb if x[0] == "D"]
    ok_b = bool(pb) and len(db) == 1 and vb[-1][0] == "D" and vb[-2][0] == "P" and not agl_faux(pb[-1:], True) and pb[-1][8] != pb[-1][5]
    ajoute("agl : dernier P d'une bombe", "le dernier P de la bombe avant sa D porte son agl (celui de son point, entier, different de son alt) ; la D suit",
           f"{len(pb)} P de la bombe ; dernier P t={pb[-1][1] if pb else '-'} alt {pb[-1][5] if pb else '-'} agl {pb[-1][8] if pb else '-'} ; D {len(db)}",
           ok_b)
else:
    ajoute("agl : armes (bombe, roquette, missile)", "1 fichier", why, False)
    ajoute("agl : dernier P d'une bombe", "1 fichier", why, False)

r, why = un("armes_agl_erreur")
r_ok, _ = un("armes_agl")
if r and r_ok:
    cat = {x[2]: x[4] for x in r["rows"] if x[0] == "O"}
    cat_ok = {x[2]: x[4] for x in r_ok["rows"] if x[0] == "O"}
    arm_ids = [i for i, c_ in cat.items() if c_ == "arme"]
    arm = [x for x in de_type(r, "P") if cat.get(x[2]) == "arme"]
    arm_ok = [x for x in de_type(r_ok, "P") if cat_ok.get(x[2]) == "arme"]
    d_ids = {x[2] for x in de_type(r, "D")}
    sans_d = [i for i in arm_ids if i not in d_ids]
    ok_e = (len(arm_ids) >= 3 and len(arm) == len(arm_ok) and bool(arm) and all(x[8] == "" for x in arm) and not sans_d and not r["erreurs"])
    ajoute("agl : arme, land.getHeight en erreur", "land.getHeight qui echoue pour une arme : son agl est vide, la ligne P s'ecrit quand meme (autant que sans panne), l'arme reste suivie jusqu'a sa D",
           f"{len(arm_ids)} armes suivies, {len(arm)} P d'arme (contre {len(arm_ok)} sans panne), agl vides : {all(x[8] == '' for x in arm)} ; armes sans D : {len(sans_d)} ; erreurs du validateur {len(r['erreurs'])}",
           ok_e)
else:
    ajoute("agl : arme, land.getHeight en erreur", "2 fichiers", f"armes_agl_erreur : {why}", False)

# ------------------------------------------------------------ le validateur : l'agl d'une arme
with tempfile.TemporaryDirectory() as td_:
    def fichier_agl(nom, cat, agl):
        base = nom
        h = ["H", "rrlog", "6", VER, "V", "Caucasus", "1985-06-15", "28800", "2026-12-11T00:00:00Z", base, "1"]
        cs = [["C", "0", "0", "41.0", "41.0"] for _ in range(9)]
        corps = [["O", "1.000", "7", "1", cat, "AIM-9P" if cat == "arme" else "T-72B", "X", "2", "2", "", "", "1", "1", "2"] if cat == "arme"
                 else ["O", "1.000", "7", "1", cat, "T-72B", "X", "2", "2", "G", "", "", "", ""],
                 ["P", "1.000", "7", "1", "1", "100", "90", "1.0", agl]]
        n_ty = Counter(x[0] for x in [h] + cs + [["M"] + ["0"] * 19] + corps)
        tot = ",".join(f"{k}={n_ty.get(k, 0)}" for k in ["H", "C", "J", "O", "P", "E", "D", "S", "Z", "M", "A"])
        chemin_ = os.path.join(td_, nom + ".rrlog")
        lignes_ = [h] + cs + [["M"] + ["0"] * 19] + corps + [["F", "2026-12-11T00:01:00Z", "10.000", "fin", tot, ""]]
        open(chemin_, "w", encoding="utf-8").write("\n".join("\t".join(x) for x in lignes_) + "\n")
        return chemin_

    cas = {
        "un P d'arme a agl entier": (("arme", "1200"), True),
        "un P d'arme a agl vide (agent plus ancien)": (("arme", ""), True),
        "un P d'arme a agl negatif": (("arme", "-5"), True),
        "un P de vehicule au sol a agl rempli": (("sol", "10"), False),
        "un P d'arme a agl non entier": (("arme", "12.5"), False),
    }
    res_ = {}
    for nom_, ((c_, a_), attendu_) in cas.items():
        v_ = valider(fichier_agl("rr_20261211-000000_A%d" % len(res_), c_, a_))
        res_[nom_] = (not v_["erreurs"], attendu_, v_)
    ok_v = all(a == b for a, b, _ in res_.values())
    # l'agl max liste est celui des aeronefs : une arme n'y entre pas
    ok_v = ok_v and res_["un P d'arme a agl entier"][2]["agl_max"] == {}
    refus = res_["un P de vehicule au sol a agl rempli"][2]["erreurs"]
    ok_v = ok_v and bool(refus) and "agl" in refus[0]
ajoute("validateur : agl d'une arme", "l'agl d'un P d'arme est permis (entier, negatif ou vide) et n'entre pas dans l'agl max ; un P de vehicule au sol a agl rempli est refuse (message sur l'agl) ; un agl non entier est refuse",
       " ; ".join(f"{k} : {'acceptee' if a else 'refusee'}" for k, (a, _, _) in res_.items()), ok_v)

# ------------------------------------------------------------ l'id_ qui renait
r, why = un("renait")
if r:
    rows = r["rows"]
    o_a = [i for i, x in enumerate(rows) if x[0] == "O" and x[6] in ("F-5E-3 #16", "F-14B #1")]
    id_a = rows[o_a[0]][2] if o_a else ""
    o_v = [i for i, x in enumerate(rows) if x[0] == "O" and x[6].startswith("Renait Sol")]
    id_v = rows[o_v[0]][2] if o_v else ""
    ligne_de = lambda ident, ty: [i for i, x in enumerate(rows) if x[0] == ty and x[2] == ident]
    # l'avion : deux O sous le meme id_, deux D ; E BIRTH puis O au meme t pour chaque vie ; des P entre chaque O et sa D, aucun entre une D et la O suivante
    oa, da = ligne_de(id_a, "O"), ligne_de(id_a, "D")
    ba = [i for i, x in enumerate(rows) if x[0] == "E" and x[3] == "S_EVENT_BIRTH" and x[4] == id_a]
    pa = [i for i, x in enumerate(rows) if x[0] == "P" and x[2] == id_a]
    nbav = len(oa) == 2 and len(da) == 2 and len(ba) == 2 and ba[0] + 1 == oa[0] and ba[1] + 1 == oa[1] and oa[0] < da[0] < ba[1] < oa[1] < da[1]
    ok_av = (nbav and rows[oa[0]][1] == "100.000" and rows[oa[1]][1] == "300.000" and rows[ba[1]][1] == "300.000"
             and rows[oa[1]][5:7] == ["F-14B", "F-14B #1"] and rows[oa[1]][10] == "Pilote6" and rows[oa[1]][3] != rows[oa[0]][3]
             and rows[da[0]][1] in ("200.000", "202.000") and rows[da[1]][1] in ("2000.000", "2002.000")
             and [i for i in pa if oa[0] < i < da[0]] and [i for i in pa if oa[1] < i < da[1]] and not [i for i in pa if da[0] < i < oa[1]]
             and not [i for i in pa if i > da[1]] and rows[pa[0]][1] == rows[oa[0]][1] and [x for x in rows[oa[1] + 1: oa[1] + 4] if x[0] == "P" and x[2] == id_a])
    aa = [(rows[i][1], rows[i][3], i) for i, x in enumerate(rows) if x[0] == "A" and x[2] == id_a]
    deb = [a for a in aa if a[1] == "debut"]
    fin = [a for a in aa if a[1] == "fin"]
    ok_a = (len(deb) == 2 and len(fin) == 2 and deb[0][2] == oa[0] + 1 and deb[1][2] == oa[1] + 1 and oa[0] < fin[0][2] < da[0] and oa[1] < fin[1][2] < da[1]
            and [a[0] for a in deb] == ["100.000", "300.000"] and [a[0] for a in fin] == ["199.000", "1999.000"])
    ajoute("renait : l'avion", "un F-5E-3 (t=100 a 200) puis, sous le meme id_, un F-14B (t=300 a 2000, joueur Pilote6, autre getID) : pour chaque vie, l'E S_EVENT_BIRTH puis, juste apres et au meme t, une O neuve ; des P apres elle, jamais entre la D de la premiere vie et la seconde O ; une seconde D",
           f"O {len(oa)} (t {[rows[i][1] for i in oa]}), D {len(da)} (t {[rows[i][1] for i in da]}), E BIRTH {len(ba)}, P {len(pa)} ; P entre les deux vies : {len([i for i in pa if da[0] < i < oa[1]]) if len(da) and len(oa) > 1 else '-'}", ok_av)
    ajoute("renait : les A", "un A debut (juste apres la O) et un A fin par vie : debut 100 et 300, fin 199 et 1999 ; aucun doublon",
           f"A debut {[a[0] for a in deb]}, fin {[a[0] for a in fin]}", ok_a)
    # le vehicule : trois O sous le meme id_ (la 2e et la 3e vues a la reconstitution des listes), deux D
    ov, dv = ligne_de(id_v, "O"), ligne_de(id_v, "D")
    pv = [i for i, x in enumerate(rows) if x[0] == "P" and x[2] == id_v]
    tv = lambda i: float(rows[i][1])
    ok_v = (len(ov) == 3 and len(dv) == 2 and ov[0] < dv[0] < ov[1] < dv[1] < ov[2]
            and 500 <= tv(ov[1]) <= 560 and 1200 <= tv(ov[2]) <= 1260 and tv(dv[0]) >= 150 and tv(dv[1]) >= 1000
            and [rows[i][6] for i in ov] == ["Renait Sol 1", "Renait Sol 2", "Renait Sol 3"]
            and [i for i in pv if ov[1] < i < dv[1]] and [i for i in pv if i > ov[2]] and not [i for i in pv if dv[0] < i < ov[1]] and not [i for i in pv if dv[1] < i < ov[2]]
            and not [x for x in rows if x[0] == "A" and x[2] == id_v])
    ajoute("renait : le vehicule", "un vehicule au sol detruit (t=150) puis un autre sous le meme id_ (t=500, detruit a 1000) puis un troisieme (t=1200, vivant a la fin) : chaque vie neuve a sa O (vue a la reconstitution des listes, dans les 60 s), des P apres elle, aucun P entre une D et la O suivante ; une seconde D ; aucune A",
           f"O {len(ov)} (t {[rows[i][1] for i in ov]}), D {len(dv)} (t {[rows[i][1] for i in dv]}), P {len(pv)}", ok_v)
    # le compte « objets suivis » de S reste juste : O (hors decor) moins D, avant chaque S
    nO = nD = 0
    faux = []
    for x in rows:
        if x[0] == "O" and x[4] != "decor":
            nO += 1
        elif x[0] == "D":
            nD += 1
        elif x[0] == "S" and int(x[7]) != nO - nD:
            faux.append((x[2], x[7], nO - nD))
    n_s = len(de_type(r, "S"))
    ajoute("renait : objets suivis", "chaque S dit, comme objets suivis, le nombre de O (hors decor) moins le nombre de D deja ecrites : la vie neuve compte, la morte plus",
           f"{n_s} S ; ecarts : {faux[:3] or 'aucun'}", not faux and n_s >= 30)
else:
    ajoute("renait : l'avion", "1 fichier", why, False)

# deux parties : l'avion neuf et le dernier vehicule traversent la coupe ; la partie suivante les redit une fois, jamais les morts
e_rp, ps_rp = parties("renait_parties")
if len(ps_rp) == 2 and not e_rp:
    p1, p2 = ps_rp[0][3]["rows"], ps_rp[1][3]["rows"]
    id_a = next((x[2] for x in p1 if x[0] == "O" and x[6] == "F-5E-3 #16"), "")
    id_v = next((x[2] for x in p1 if x[0] == "O" and x[6] == "Renait Sol 1"), "")
    o2 = [x for x in p2 if x[0] == "O" and x[2] in (id_a, id_v)]
    morts = [x for x in p2 if x[0] == "O" and x[6] in ("F-5E-3 #16", "Renait Sol 1", "Renait Sol 2")]
    tcut = {x[1] for x in o2}
    p_ap = {}
    for x in p2:
        if x[0] == "P" and x[2] in (id_a, id_v) and x[2] not in p_ap:
            p_ap[x[2]] = x[1]      # le premier P de chacun
    d2 = [x for x in p2 if x[0] == "D" and x[2] == id_a]
    ok = (len(o2) == 2 and sorted(x[6] for x in o2) == ["F-14B #1", "Renait Sol 3"] and not morts and len(tcut) == 1
          and p_ap.get(id_a) in tcut and p_ap.get(id_v) in tcut and len(d2) == 1 and not reprise_ok(ps_rp) and chaine_ok(ps_rp, ("duree",))
          and len([x for x in p1 if x[0] == "O" and x[2] == id_a]) == 2 and len([x for x in p1 if x[0] == "D" and x[2] == id_a]) == 1)
    ajoute("renait : la coupe", "DECOUPE_H = 0,5 : la partie 2 redit l'avion neuf (F-14B) et le troisieme vehicule, une O chacun et un P au meme t, en tete ; jamais l'avion ni les vehicules morts ; l'avion neuf y a sa D ; la partie 1 porte les deux O et la premiere D de l'avion ; les parties se lisent seules",
           f"partie 2 : O {[(x[6], x[1]) for x in o2]} ; O d'objets morts {len(morts)} ; D de l'avion {len(d2)} ; partie 1 : O de l'avion {len([x for x in p1 if x[0] == 'O' and x[2] == id_a])}, D {len([x for x in p1 if x[0] == 'D' and x[2] == id_a])} ; reprise : {reprise_ok(ps_rp)[:2] or 'conforme'}", ok)
else:
    ajoute("renait : la coupe", "2 parties valides", f"{len(ps_rp)} partie(s), erreurs {e_rp[:2]}", False)

# ------------------------------------------------------------ le validateur : un id_ qui renait
with tempfile.TemporaryDirectory() as td_:
    def fichier_vies(nom, corps):
        base = "rr_20261211-000000_V"
        h = ["H", "rrlog", "6", VER, "V", "Caucasus", "1985-06-15", "28800", "2026-12-11T00:00:00Z", base, "1"]
        cs = [["C", "0", "0", "41.0", "41.0"] for _ in range(9)]
        n_ty = Counter(x[0] for x in [h] + cs + [["M"] + ["0"] * 19] + corps)
        tot = ",".join(f"{k}={n_ty.get(k, 0)}" for k in ["H", "C", "J", "O", "P", "E", "D", "S", "Z", "M", "A"])
        chemin_ = os.path.join(td_, base + ".rrlog")
        lignes_ = [h] + cs + [["M"] + ["0"] * 19] + corps + [["F", "2026-12-11T00:01:00Z", "10.000", "fin", tot, ""]]
        open(chemin_, "w", encoding="utf-8").write("\n".join("\t".join(x) for x in lignes_) + "\n")
        return chemin_

    def o_(t, i, cat="avion"):
        return ["O", t, i, "1", cat, "F-5E-3", "F #1", "2", "2", "Eagle-1", "", "", "", ""]

    def p_(t, i):
        return ["P", t, i, "1", "1", "100", "90", "1.0", "10"]

    def d_(t, i):
        return ["D", t, i]

    def a_(t, i, mo):
        return ["A", t, i, mo, "0.800", ""]
    vie1 = [o_("1.000", "7"), a_("1.000", "7", "debut"), p_("1.000", "7"), a_("2.000", "7", "fin"), d_("3.000", "7")]
    vie2 = [o_("4.000", "7"), a_("4.000", "7", "debut"), p_("4.000", "7"), a_("5.000", "7", "fin"), d_("6.000", "7")]
    cas = {
        "deux vies : O, A debut, P, A fin, D deux fois": (vie1 + vie2, True),
        "vie neuve sans D finale (vivante)": (vie1 + vie2[:3], True),
        "une O du meme id_ sans D entre les deux": (vie1[:3] + [o_("4.000", "7")], False),
        "un P apres la D sans O neuve": (vie1 + [p_("5.000", "7")], False),
        "une seconde D sans O neuve": (vie1 + [d_("5.000", "7")], False),
        "deux A debut dans la meme vie": (vie1 + vie2[:2] + [a_("4.500", "7", "debut")], False),
    }
    msgs = {}
    for nom_, (corps_, attendu_ok) in cas.items():
        er_ = valider(fichier_vies(nom_, corps_))["erreurs"]
        msgs[nom_] = (not er_, attendu_ok, er_[:1])
    ok = all(a == b for a, b, _ in msgs.values())
ajoute("validateur : id_ qui renait", "une O du meme id_ apres sa D est acceptee et ouvre une vie neuve (P, A debut, A fin, D de nouveau permis) ; une O en double sans D entre les deux, un P ou une seconde D sans O neuve, deux A debut dans une vie sont refuses",
       " ; ".join(f"{k} : {'acceptee' if a else 'refusee'}" for k, (a, _, _) in msgs.items()), ok)

# ================================================================== v1.8.0 : l'etat du serveur (etat.txt, interrupteur = le dossier etat)
def trace(profil, fichier="etat_trace.txt"):
    r = {}
    f = os.path.join(racine, profil, fichier)
    for l in open(f, encoding="utf-8").read().splitlines():
        q, c = l.split("|", 1)
        r[q] = c[:-2].split("\t") if c.endswith("\\n") else None
    return r


def champs(c):
    """(etat, joueurs, mission) d'une ligne relevee ; None si la ligne est absente ou hors forme."""
    if not c or len(c) != 8 or c[0] != "RRETAT" or c[1] != "1" or c[7] != "fin":
        return None
    if not all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", c[i]) for i in (2, 4)):
        return None
    return (c[3], c[5], c[6])


def ecritures(profil):
    for l in open(os.path.join(racine, profil, "banc_resultats.txt"), encoding="utf-8").read().splitlines():
        if l.startswith("etat_ecritures="):
            return [float(x) for x in l[len("etat_ecritures="):].split(",") if x]
    return []


def lignes_etat_log(profil):
    f = os.path.join(racine, profil, "dcs.log")
    return [l for l in open(f, encoding="utf-8", errors="replace").read().splitlines() if "etat du serveur" in l]


def types_rrlog(profil):
    d = os.path.join(racine, profil, "Logs", "ReadyRoom")
    res = []
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if n.endswith(".rrlog"):
            res.append([l.split("\t")[0] for l in open(os.path.join(d, n), encoding="utf-8", errors="replace").read().splitlines()])
    return res


MISSION = "\u00e9" * 100
ARRET = ("mission-arretee", "", "")
T = trace("etat")
ATT = {"charge": ARRET, "1:1.5": ("en-cours", "0", MISSION), "1:10.5": ("en-cours", "0", MISSION), "1:19.5": ("en-cours", "0", MISSION), "1:21.5": ("en-cours", "1", MISSION),
       "1:60.5": ("en-cours", "1", MISSION), "1:101.5": ("en-cours", "0", MISSION), "1:119.5": ("en-cours", "0", MISSION), "1:121.5": ("en-pause", "0", MISSION),
       "1:149.5": ("en-pause", "0", MISSION), "1:151.5": ("en-cours", "0", MISSION), "1:199.5": ("en-cours", "0", MISSION), "1:fin": ARRET}
mauvais = {k: champs(T.get(k)) for k, v in ATT.items() if champs(T.get(k)) != v}
depuis = {T[k][4] for k in ATT if k.startswith("1:") and k != "1:fin" and champs(T.get(k))}
ajoute("etat : la ligne, pause, reprise, joueurs, arret (C1, C4, C5)", "au chargement mission-arretee ; en cours des le depart avec 0 joueur (le serveur ne compte pas), 1 quand il arrive, 0 quand il part, en pause puis en cours ; mission sans dossier, 100 caracteres ; depuis fixe pendant la mission ; a la fin mission-arretee sans joueurs ni mission",
       f"ecarts {mauvais or 'aucun'} ; depuis distincts pendant la mission : {len(depuis)}", not mauvais and len(depuis) == 1)
E = ecritures("etat")
ec = [round(b - a, 2) for a, b in zip(E, E[1:])]
marche = [x for x in E if 1 <= x <= 200]
trous = [round(b - a, 2) for a, b in zip(marche, marche[1:])]
ajoute("etat : au plus une lecture par seconde reelle, sinon toutes les 10 s (C3)", "pendant la mission (pause comprise), deux ecritures sont espacees de 1 a 10 s (a l'image pres) ; un changement s'ecrit dans la seconde ; sans changement, toutes les 10 s",
       f"{len(E)} ecritures ; espacements de {min(trous)} a {max(trous)} s", min(trous) >= 0.9 and max(trous) <= 10.2 and sum(1 for x in trous if x >= 9.8) >= 10)
d = os.path.join(racine, "etat_sans_dossier", "Logs", "ReadyRoom")
T0 = trace("etat_sans_dossier")
ok = not os.path.exists(os.path.join(d, "etat")) and not ecritures("etat_sans_dossier") and not lignes_etat_log("etat_sans_dossier") and types_rrlog("etat_sans_dossier") == types_rrlog("etat")
ajoute("etat : dossier absent, rien (A1, B3)", "ni dossier, ni fichier, ni ligne a dcs.log ; les .rrlog ont les memes lignes qu'avec le dossier",
       f"ecritures {len(ecritures('etat_sans_dossier'))} ; dcs.log {lignes_etat_log('etat_sans_dossier')} ; memes lignes {types_rrlog('etat_sans_dossier') == types_rrlog('etat')}", ok)
res_ = {p: (champs(trace(p).get("1:21.5")), champs(trace(p).get("1:121.5")), champs(trace(p).get("1:fin")), champs(trace(p).get("charge"))) for p in ("etat_eteint", "etat_invalide", "etat_sommeil")}
att_ = (("en-cours", "1", MISSION), ("en-pause", "0", MISSION), ARRET, ARRET)
dort = [l for l in open(os.path.join(racine, "etat_sommeil", "dcs.log"), encoding="utf-8", errors="replace").read().splitlines() if "sommeil pour le reste" in l]
ajoute("etat : independant de l'enregistreur (C2)", "MODE = eteint, configuration invalide, agent en sommeil : l'etat s'ecrit comme en enregistrant", f"{res_} ; sommeil {len(dort)}",
       all(v == att_ for v in res_.values()) and len(dort) == 1 and not types_rrlog("etat_eteint"))
T1 = trace("etat_tard")
E1 = ecritures("etat_tard")
ajoute("etat : le dossier cree en cours de mission (B3)", "rien avant ; des la seconde suivante apres la creation (a 50,5 s), sans attendre une mission", f"premiere ecriture a {E1[:1]} s ; 49,5 s : {T1.get('1:49.5')} ; 52,5 s : {champs(T1.get('1:52.5'))}",
       T1.get("1:49.5") is None and E1 and 50.5 <= E1[0] <= 51.7 and champs(T1.get("1:52.5")) == ("en-cours", "1", MISSION))
def lectures(profil):
    for l in open(os.path.join(racine, profil, "banc_resultats.txt"), encoding="utf-8").read().splitlines():
        if l.startswith("etat_lectures="):
            return tuple(int(x) for x in l[len("etat_lectures="):].split(","))
    return None


def dcs_sans_heure(profil):
    t = open(os.path.join(racine, profil, "dcs.log"), encoding="utf-8", errors="replace").read()
    return re.sub(r"\d{4}-?\d\d-?\d\d[ T_-]?\d\d:?\d\d:?\d\dZ?", "", t.replace(os.path.join(racine, profil), ""))


L0 = {p: lectures(p) for p in ("etat_sans_dossier", "etat_sans_dossier_err", "etat")}
meme = dcs_sans_heure("etat_sans_dossier_err") == dcs_sans_heure("etat_sans_dossier")
ok = L0["etat_sans_dossier"] == (0, 0) and L0["etat_sans_dossier_err"] == (0, 0) and min(L0["etat"]) > 100 and meme and not lignes_etat_log("etat_sans_dossier_err")
ajoute("etat : dossier absent, DCS n'est pas interroge (X1)", "sans le dossier etat, getPause et get_player_list jamais appeles, meme s'ils levent une erreur : dcs.log identique (heures otees), aucune ligne d'etat",
       f"lectures (pause, liste) {L0} ; dcs.log identique {meme}", ok)
# ------------------------------------------------------------------ v1.10.0 : ecritures muettes, pause sans getPause, erreurs et reprise
def erreur(c):
    """(version, etape, message) d'une ligne de erreur.txt ; None si la ligne est absente ou hors forme."""
    if not c or len(c) != 7 or c[0] != "RRERREUR" or c[1] != "1" or c[6] != "fin":
        return None
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", c[2]):
        return None
    return (c[3], c[4], c[5])


def valeurs(profil, cle):
    return [float(x) for x in resultats(profil).get(cle, "").split(",") if x]


def sans_erreur_txt(profil):
    return all(v is None for v in trace(profil, "erreur_trace.txt").values())


def rappels_en_erreur(profil):
    return [l for l in dcslog(profil) if "erreur du noyau" in l]


ref = types_rrlog("etat")
Tm = trace("etat_muet")
mauvais = {k: champs(Tm.get(k)) for k, v in ATT.items() if champs(Tm.get(k)) != v}
ajoute("etat : write et close qui ne rendent rien (H1)", "l'etat s'ecrit comme avec des ecritures ordinaires ; ni erreur.txt, ni ligne a dcs.log",
       f"ecarts {mauvais or 'aucun'} ; erreur.txt absent {sans_erreur_txt('etat_muet')} ; dcs.log {lignes_etat_log('etat_muet')}",
       not mauvais and sans_erreur_txt("etat_muet") and not lignes_etat_log("etat_muet") and types_rrlog("etat_muet") == ref)
ATT_H2 = {"1:19.5": ("en-cours", "0", MISSION), "1:119.5": ("en-cours", "0", MISSION), "1:121.5": ("en-cours", "0", MISSION), "1:123.5": ("en-pause", "0", MISSION),
          "1:149.5": ("en-pause", "0", MISSION), "1:151.5": ("en-cours", "0", MISSION), "1:199.5": ("en-cours", "0", MISSION), "1:fin": ARRET}
for p_, quoi in (("etat_pause_absent", "absent"), ("etat_pause_err", "en erreur des 30 s"), ("etat_debut_err", "en erreur des le debut")):
    Tp = trace(p_)
    mauvais = {k: champs(Tp.get(k)) for k, v in ATT_H2.items() if champs(Tp.get(k)) != v}
    premiere = champs(Tp.get("1:1.5"))
    ajoute("etat : getPause " + quoi + ", la pause vient de l'horloge de la mission (H2)", "en cours tant que l'horloge avance et avant la seconde lecture (121,5 s), en pause une fois immobile 2 s reelles (123,5 s), en cours des qu'elle repart ; ni erreur.txt, ni ligne a dcs.log",
           f"ecarts {mauvais or 'aucun'} ; 1,5 s : {premiere and premiere[:2]} ; erreur.txt absent {sans_erreur_txt(p_)} ; dcs.log {lignes_etat_log(p_)}",
           not mauvais and premiere == ("en-cours", "0", MISSION) and sans_erreur_txt(p_) and not lignes_etat_log(p_))
ajoute("etat : un erreur.txt d'avant disparait (H4)", "un erreur.txt d'une session precedente est retire des la premiere ecriture reussie ; aucun ensuite",
       f"{set(map(str, trace('etat', 'erreur_trace.txt').values()))}", sans_erreur_txt("etat"))

for p_, etape, texte in (("etat_ouverture_err", "ouverture", "Permission denied sur deux lignes"), ("etat_ecriture_err", "ecriture", "No space left on device (doublure)"),
                         ("etat_fermeture_err", "fermeture", "Input/output error (doublure)"), ("etat_modele_err", "pause", "getModelTime en panne (doublure)"),
                         ("etat_dossier_err", "dossier", "lfs.attributes en panne (doublure)")):
    Te, Tr = trace(p_), trace(p_, "erreur_trace.txt")
    er = erreur(Tr.get("1:45.5"))
    er2 = erreur(Tr.get("1:121.5"))
    W = valeurs(p_, "erreur_ecritures")
    ecarts_s = [round(b_ - a_, 2) for a_, b_ in zip(W, W[1:])]
    L = lignes_etat_log(p_)
    message_ok = er is not None and texte in er[2] and len(er[2]) <= 200
    if p_ == "etat_ouverture_err":
        message_ok = message_ok and len(er[2]) == 200 and "etat.txt: " in er[2]
    retire = all(Te.get(k) is None for k in ("1:45.5", "1:60.5", "1:101.5", "1:121.5"))
    reprise = champs(Te.get("1:165.5")) == ("en-cours", "0", MISSION) and champs(Te.get("1:199.5")) == ("en-cours", "0", MISSION) and Tr.get("1:165.5") is None and Tr.get("1:199.5") is None
    ajoute("etat : erreur a l'etape " + etape + ", retrait, erreur.txt, nouvel essai a 60 s, reprise (H3, H4)",
           "etat.txt retire, erreur.txt d'une ligne (version du noyau, etape, message de 200 car. au plus) reecrit a chaque essai, deux essais en echec espaces de 60 s puis la reprise qui le retire ; une ligne a dcs.log au premier echec, une a la reprise",
           f"erreur {er and (er[0], er[1], len(er[2]), er[2][:40])} ; essais en echec {W} ; etat retire {retire} ; reprise {reprise} ; dcs.log {len(L)}",
           er is not None and er[0] == VER and er[1] == etape and er2 is not None and er2[1] == etape and message_ok and len(W) == 2 and 59.9 <= ecarts_s[0] <= 61.2 and retire and reprise
           and len(L) == 2 and "indisponible (" + etape + ")" in L[0] and "de nouveau ecrit" in L[1] and not rappels_en_erreur(p_))
Lo = lectures("etat_ouverture_err")
T_o = valeurs("etat_ouverture_err", "etat_tentatives")
W = valeurs("etat_ouverture_err", "erreur_ecritures")
entre = [x for x in T_o if W and W[0] < x < W[0] + 119.9 and abs(x - W[1]) > 0.01]
ajoute("etat : entre deux essais, rien (H4)", "aucune ouverture de etat.txt ni lecture de DCS entre un echec et l'essai suivant", f"tentatives entre les deux {entre} ; lectures {Lo} contre {lectures('etat')}",
       not entre and Lo[0] < lectures("etat")[0] - 100 and Lo[1] < lectures("etat")[1] - 100)
ajoute("etat : erreur.txt refuse lui aussi (H4)", "aucune erreur ne remonte du hook ; etat.txt retire, pas de erreur.txt, une ligne a dcs.log puis la reprise, l'enregistrement continue",
       f"etat {trace('etat_tout_refuse').get('1:60.5')} ; reprise {champs(trace('etat_tout_refuse').get('1:199.5'))} ; dcs.log {len(lignes_etat_log('etat_tout_refuse'))} ; rappels en erreur {len(rappels_en_erreur('etat_tout_refuse'))}",
       trace("etat_tout_refuse").get("1:60.5") is None and sans_erreur_txt("etat_tout_refuse") and champs(trace("etat_tout_refuse").get("1:199.5")) == ("en-cours", "0", MISSION)
       and len(lignes_etat_log("etat_tout_refuse")) == 2 and not rappels_en_erreur("etat_tout_refuse") and types_rrlog("etat_tout_refuse") == ref)
W = valeurs("etat_persistant", "erreur_ecritures")
Lp = lignes_etat_log("etat_persistant")
T5 = trace("etat_persistant")
grands = sum(1 for a_, b_ in zip(W, W[1:]) if 59.9 <= b_ - a_ <= 61.2)
premiers = [l for l in Lp if "indisponible (ouverture)" in l]
reprises = [l for l in Lp if "de nouveau ecrit" in l]
ajoute("etat : erreur qui dure, pas une ligne par minute (H4)", "toute la mission 1 : erreur.txt reecrit toutes les 60 s, aucun etat, une seule ligne a dcs.log par noyau charge (le chargeur le relit a chaque mission : ici deux) ; la mission suivante ecrit de nouveau, une ligne de reprise",
       f"essais en echec {W} ; dcs.log {len(premiers)} puis {len(reprises)} reprise ; mission 2 : {champs(T5.get('2:10.5'))}",
       grands >= 3 and len(premiers) == 2 and len(reprises) == 1 and all(T5.get(k) is None for k in T5 if k.startswith("1:"))
       and champs(T5.get("2:10.5")) == ("en-cours", "0", "Suite") and types_rrlog("etat_persistant")[0] == ref[0])
M0 = {p: resultats(p).get("modele_lues") for p in ("etat_sans_dossier", "etat_sans_dossier_absent")}
ajoute("etat : dossier absent sans getPause, l'horloge n'est pas lue pour l'etat (H5)", "autant de lectures de getModelTime que sans la panne ; rien a dcs.log, ni etat.txt ni erreur.txt",
       f"{M0} ; ecritures {ecritures('etat_sans_dossier_absent')} ; dcs.log {lignes_etat_log('etat_sans_dossier_absent')}",
       M0["etat_sans_dossier"] == M0["etat_sans_dossier_absent"] and not ecritures("etat_sans_dossier_absent") and not valeurs("etat_sans_dossier_absent", "erreur_ecritures")
       and not lignes_etat_log("etat_sans_dossier_absent"))
T3 = trace("etat_liste_err")
ajoute("etat : get_player_list en erreur (C4)", "joueurs vide, l'etat continue, aucune ligne a dcs.log", f"{champs(T3.get('1:21.5'))} ; {lignes_etat_log('etat_liste_err')}",
       champs(T3.get("1:21.5")) == ("en-cours", "", MISSION) and not lignes_etat_log("etat_liste_err"))

# v1.10.0, addendum 1 : la table Sim d'abord ; etat\api.txt dit ce que l'API offre
API_NOMS = ["Sim", "DCS"] + [t + "." + n for t in ("Sim", "DCS") for n in ("getPause", "setPause", "exitProcess", "getMissionFilename")] + \
           ["net." + n for n in ("missionlist_get", "missionlist_run", "load_mission", "stop_game", "start_server", "send_chat")]


API_RENDUS = ["io.write", "io.close", "os.rename"]          # 1.11.0 : ce que rend un geste reussi sur un fichier d'essai


def api(profil, quand="1:10.5", rendus="vrai"):
    """La ligne de etat\\api.txt a cet instant -> (version, {nom: "0"|"1"}) ; None si elle manque ou n'a pas la forme, ou si les
    trois rendus ne valent pas celui attendu."""
    c = trace(profil, "api_trace.txt").get(quand) or []
    if len(c) != 5 + len(API_NOMS) + len(API_RENDUS) or c[0] != "RRAPI" or c[1] != "1" or c[-1] != "fin" or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", c[2]):
        return None
    paires = [x.split("=") for x in c[4:-1]]
    if [x[0] for x in paires] != API_NOMS + API_RENDUS or [x[1] for x in paires[len(API_NOMS):]] != [rendus] * len(API_RENDUS):
        return None
    return c[3], dict(paires[:len(API_NOMS)])


ATT_PAUSE = {"1:19.5": ("en-cours", "0", MISSION), "1:121.5": ("en-pause", "0", MISSION), "1:149.5": ("en-pause", "0", MISSION), "1:151.5": ("en-cours", "0", MISSION)}
cas = []
for p_, attendu_t, sim_appele, dcs_appele in (("etat_sim_seul", ATT_PAUSE, True, False), ("etat_sim_dcs", ATT_PAUSE, True, False), ("etat", ATT_PAUSE, False, True)):
    Tp = trace(p_)
    mauvais = {k: champs(Tp.get(k)) for k, v in attendu_t.items() if champs(Tp.get(k)) != v}
    s_, d_ = int(resultats(p_).get("sim_lues")), int(resultats(p_).get("pauses_lues_dcs"))
    cas.append((p_, not mauvais and (s_ > 100) == sim_appele and (d_ > 100) == dcs_appele and sans_erreur_txt(p_) and not lignes_etat_log(p_), f"ecarts {mauvais} ; Sim {s_}, DCS {d_}"))
# addendum 2 : Sim.getPause en erreur, DCS.getPause prend la suite ; les deux en erreur, l'horloge de la mission
for p_, quoi, attendu_t, dcs_repond in (("etat_sim_err", "Sim.getPause en erreur, DCS.getPause bon", ATT_PAUSE, True), ("etat_sim_dcs_err", "les deux en erreur", ATT_H2, False)):
    Tp = trace(p_)
    mauvais = {k: champs(Tp.get(k)) for k, v in attendu_t.items() if champs(Tp.get(k)) != v}
    s_, d_ = int(resultats(p_).get("sim_lues")), int(resultats(p_).get("pauses_lues_dcs"))
    cas.append((quoi, not mauvais and s_ > 100 and d_ > 100 and (dcs_repond or champs(Tp.get("1:121.5"))[0] == "en-cours")
                and sans_erreur_txt(p_) and not lignes_etat_log(p_), f"ecarts {mauvais} ; Sim {s_}, DCS {d_}"))
ajoute("etat : Sim.getPause d'abord, DCS.getPause a defaut (addendum 1)", "Sim seul et les deux : la pause vient de Sim (DCS.getPause pas appele) ; DCS seul : de DCS ; Sim.getPause en erreur et DCS.getPause bon : de DCS ; les deux en erreur : de l'horloge ; aucun des deux : porte « getPause absent »",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} ; ecarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))
BASE_API = {n: "0" for n in API_NOMS}
cas = []
for p_, a_un in (("etat", ["DCS", "DCS.getPause"]), ("etat_pause_absent", ["DCS"]), ("etat_sim_seul", ["Sim", "DCS", "Sim.getPause", "Sim.exitProcess"]),
                 ("etat_sim_dcs", ["Sim", "DCS", "Sim.getPause", "Sim.exitProcess", "DCS.getPause", "DCS.exitProcess", "net.load_mission", "net.send_chat"])):
    lu = api(p_)
    attendu_a = dict(BASE_API, **{n: "1" for n in a_un})
    cas.append((p_, lu is not None and lu == (VER, attendu_a), f"{lu and {k for k, v in lu[1].items() if v == '1'}}"))
for p_ in ("etat_sans_dossier", "etat_sans_dossier_absent"):
    present = os.path.exists(os.path.join(racine, p_, "Logs", "ReadyRoom", "etat", "api.txt"))
    cas.append((p_, not present and not any(trace(p_, "api_trace.txt").values()), f"api.txt present {present}"))
ajoute("etat : api.txt, les fonctions nommees sans etre appelees (addendum 1)", "une ligne RRAPI, 1, instant, version, nom=1 ou nom=0 pour chaque fonction, fin ; sans le dossier etat, pas de fichier ; aucune fonction appelee",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} ; ecarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'} ; appels interdits {resultats('etat_sim_dcs').get('appels_interdits')}",
       all(c[1] for c in cas) and resultats("etat_sim_dcs").get("appels_interdits") == "0")

# v1.11.0 : toute la suite de l'etat rejouee avec write, close, os.rename et os.remove muets
PROFILS_ETAT = [p for p in PROFILS if p == "etat" or p.startswith("etat_")]


def vu(dossier):
    """Ce qu'un run a laisse : lignes d'etat, erreurs, dcs.log de l'etat, ouvertures, restes du dossier etat."""
    d = os.path.join("muet", dossier[5:]) if dossier.startswith("muet:") else dossier
    etat = os.path.join(racine, d, "Logs", "ReadyRoom", "etat")
    return (sorted((k, champs(v)) for k, v in trace(d).items()), sorted((k, erreur(v)) for k, v in trace(d, "erreur_trace.txt").items()),
            lignes_etat_log(d), ecritures(d), sorted(os.listdir(etat)) if os.path.isdir(etat) else None)


ecarts_m, sans = [], []
for p_ in PROFILS_ETAT:
    if not os.path.isdir(os.path.join(racine, "muet", p_)):
        sans.append(p_)
        continue
    if vu(p_) != vu("muet:" + p_):
        ecarts_m.append(p_)
    m_ = os.path.join("muet", p_)
    if any(trace(m_, "api_trace.txt").values()) and api(m_, rendus="rien") is None:
        ecarts_m.append(p_ + " (api.txt)")
ajoute("etat : la suite rejouee, ecritures, fermetures, renommages et retraits muets (N3)", "memes etats, memes erreur.txt, memes lignes a dcs.log, memes ouvertures, memes fichiers ; api.txt dit « rien » aux trois essais, aucun fichier d'essai ne reste",
       f"{len(PROFILS_ETAT) - len(sans)}/{len(PROFILS_ETAT)} profils ; ecarts {ecarts_m or 'aucun'} ; absents {sans or 'aucun'}", not ecarts_m and not sans)

# ------------------------------------------------------------ sortie
sortie = ["| porte | attendu | mesure | verdict |", "|---|---|---|---|"]
for p_, a_, m_, v_ in lignes:
    sortie.append(f"| {p_} | {a_} | {m_} | {v_} |")
texte = "\n".join(sortie)
print(texte)
open(os.path.join(racine, "resultats_portes.md"), "w", encoding="utf-8").write(texte + "\n")
nb = sum(1 for l in lignes if l[3] != "OK")
print(f"\n{len(lignes) - nb} porte(s) OK, {nb} ecart(s).")
sys.exit(1 if nb else 0)
