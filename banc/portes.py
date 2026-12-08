#!/usr/bin/env python3
"""Evalue les portes (versions 0.1.3, 0.2.0 et 1.1.0) sur les runs du banc et imprime le tableau.

Usage : python3 portes.py <agent.lua> <dossier_des_runs>
Le dossier contient un sous-dossier par profil (ref, pont_direct, pont_muet, evenements, eteint, panne_unite,
panne_collecteur, deux_missions, tampon, paquets, cfg_air_m, cfg_air_cap, cfg_garde), produits par run_banc.lua. Ecrit aussi
<dossier_des_runs>/resultats_portes.md.
Code de sortie : 1 s'il reste au moins un ecart, 0 sinon.
"""
import glob
import os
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
           "cfg_decoupe", "cfg_vide", "chargeur_noyaux", "chargeur_casse", "chargeur_absent", "chargeur_remplace", "chargeur_reglages", "chargeur_rappel"]
lignes = []  # (porte, attendu, mesure, verdict)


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

# ------------------------------------------------------------ validateur v4, tous les fichiers de tous les profils
nf, ne, prem = 0, 0, ""
for pr in PROFILS:
    for f in rrlogs(pr):
        nf += 1
        er = valider(f)["erreurs"]
        ne += len(er)
        if er and not prem:
            prem = f" ({pr} : {er[0]})"
ajoute("validateur v5", "aucune erreur, sur tous les fichiers de tous les profils",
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
    ajoute("H / C / Z / F", "1 / 9 / 0 / 1, F raison fin et totaux finissant par ,M=1,A=21, H version 5 et agent 1.1.0, deux champs de fin (enregistrement = nom du fichier, partie 1), F à 6 champs dont la cause vide",
           f"{hczf[0]} / {hczf[1]} / {hczf[2]} / {hczf[3]}, F raison {fin_raison(r)!r} totaux ...{ftot[-12:]}, H version {h[2]!r} agent {h[3]!r} enregistrement {h[9]!r} partie {h[10]!r}",
           hczf == (1, 9, 0, 1) and fin_raison(r) == "fin" and ftot.endswith(",M=1,A=21") and h[2] == "5" and h[3] == "1.1.0"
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
for pr, cle in (("cfg_air_m", "SEUIL_AIR_M"), ("cfg_air_cap", "SEUIL_AIR_CAP"), ("cfg_garde", "GARDE_AIR_S")):
    nf_ = len(rrlogs(pr))
    msg = [l for l in dcslog(pr) if "configuration invalide" in l and cle in l]
    inj = resultats(pr).get("m1.collecteur_injecte")
    det.append(f"{cle} : {nf_} fichier(s), {len(msg)} ligne(s) 'configuration invalide', collecteur injecte={inj}")
    ok_cfg = ok_cfg and nf_ == 0 and len(msg) == 1 and inj == "0"
ajoute("configuration", "une valeur invalide de SEUIL_AIR_M, SEUIL_AIR_CAP ou GARDE_AIR_S : agent inactif, 'configuration invalide' dans dcs.log",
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
        h = ["H", "rrlog", "5", "1.1.0", "T", "Caucasus", "1985-06-15", "28800", "2026-12-05T00:00:00Z", base, str(partie)]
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
ajoute("chargeur : fichier de réglages", "le fichier de réglages du paquet se charge sans rien appeler (environnement vide), rend 15 réglages, et son bloc est identique, à l'octet, aux défauts du noyau",
       f"réglages rendus {rl.stdout.strip() or rl.stderr.strip()} ; bloc identique {same}", same and rl.stdout.strip() == "15")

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
ok = hs == ["1.1.0", "1.1.1"] and all(dernier(f)[3] == "fin" for f in fs) and any("noyau 1.1.1" in l and "chargeur 1" in l for l in lg) and not [l for l in lg if l.startswith("ERROR")]
ajoute("chargeur : noyau remplace", "deux missions de suite, le noyau remplacé entre les deux (version A puis B) : la seconde H porte B, chaque fichier finit par F fin, dcs.log dit « chargeur 1, noyau B » au début de la seconde, aucune erreur",
       f"H agent {hs} ; F {[dernier(f)[3] for f in fs]} ; erreurs dcs.log {len([l for l in lg if l.startswith('ERROR')])}", ok)

# noyau casse : le precedent sert encore
fs = rrlogs("chargeur_casse")
lg = dcslog("chargeur_casse")
err = [l for l in lg if l.startswith("ERROR")]
ok = (len(fs) == 4 and all(entete(f)[3] == "1.1.0" and dernier(f)[3] == "fin" for f in fs) and len(err) == 3
      and all("sert encore" in l for l in err) and "illisible" in err[0] and "en erreur" in err[1] and "ne rend pas" in err[2])
ajoute("chargeur : noyau cassé", "noyau illisible (syntaxe), en erreur à l'exécution, puis qui ne rend pas la table attendue, aux missions 2, 3 et 4 : les 4 missions sont enregistrées par le noyau chargé à la première (H 1.1.0, F fin), une ligne ERROR par mission fautive qui dit que le noyau précédent sert encore, rien ne remonte à DCS",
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
