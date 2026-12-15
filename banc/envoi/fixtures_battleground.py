"""Banc du calque Battleground : la fixture. Des lignes des trois tables de DCS Battleground (bg_geometry2, bg_missions, bg_task) fabriquees a la
main, aux noms neutres (serveur, pseudos, textes : rien de reel), fideles aux structures de Battleground (DataJson, Fields) : coordonnees
[latitude, longitude], rayon en metres, side blue ou red. Elles portent aussi les cas limites du calque : un lien http:// et douze liens, vingt-deux
taches, un type inconnu, une position manquante, un side absent, un posPoint vide sur un markpoint, une ligne d'un autre serveur, une ligne de
bg_task_user_rltn (table creee, jamais lue), des textes qui piegent un serialiseur, une date seule dans une description, et une grille de positions
MGRS (les vingt bandes de latitude) pour eprouver la conversion MGRS -> WGS84 contre la bibliotheque Python mgrs."""
import mgrs

M = mgrs.MGRS()
SERVEUR = "Serveur de banc"
SERVEUR_ACCENTS = "Serveur \"Été\" \\ banc"       # un nom qui porte des guillemets, une barre inverse et des accents (serverSettings.lua les echappe)
AUTRE = "Autre serveur de banc"
MARQUE_USER = "discord-usr-000111222333"          # l'identifiant de bg_task_user_rltn : il ne doit apparaitre nulle part


def mg(lat, lon, precision=5):
    s = M.toMGRS(lat, lon, MGRSPrecision=precision)
    return s[:5] + " " + s[5:]


def _fields(side, typ, **f):
    champs = {"posMGRS": "", "posPoint": [], "position_type": "", "screenshot": [], "description": [], "side": side,
              "status": "", "clickable": True, "hidden": False, "color": "#0068FF" if side == "blue" else "#FF0000",
              "subType": "", "type": typ, "points": None, "pointNames": None, "pointGroundFt": None,
              "pointGroundFtSet": None, "center": None, "radius": 0, "marker": "", "groundFt": 0, "groundFtSet": False}
    champs.update(f)
    return champs


def row(i, side, typ, titre, auteur, t, serveur=SERVEUR, **f):
    champs = _fields(side, typ, **f)
    if side is None:
        del champs["side"]
    return (i, serveur, {"title": titre, "author": {"name": auteur, "icon_url": "https://cdn.exemple.invalid/avatars/%d.png" % i}, "fields": champs}, t)


def construire():
    T = "2026-12-12 20:%02d:00"
    g = [
        row(101, "blue", "markpoint", "Site SAM suspecté", "Pilote 1", T % 5, posPoint=[35.41, 36.12], posMGRS=mg(35.41, 36.12), position_type="MGRS",
            description=["Vu à 3 NM au nord du pont", "Pas de radar actif à 20:04"], color="#FF0000"),
        row(102, "blue", "zone", "Zone d'engagement Alpha", "Pilote 2", T % 8,
            points=[[35.30, 35.95], [35.36, 36.20], [35.22, 36.28], [35.15, 36.02]], description=["Feu libre au-dessus de 5 000 ft"], color="#FBBF24"),
        row(103, "blue", "waypoints", "Route d'infiltration", "Pilote 3", T % 12,
            points=[[35.05, 35.70], [35.18, 35.84], [35.27, 35.99], [35.33, 36.08]], pointNames=["IP", "Vallée", "Crête", "Cible"],
            pointGroundFt=[120.0, 450.0, 1830.0, 960.0], pointGroundFtSet=[True, True, False, True], color="#22C55E"),
        row(104, "blue", "circle", "Couverture sol-air", "Pilote 1", T % 14, center=[35.48, 36.30], radius=35000.0, description=["Rayon estimé"], color="#FF0000"),
        row(105, "blue", "line", "Ligne de front", "Pilote 2", T % 16, points=[[35.60, 35.90], [35.52, 36.05], [35.45, 36.24], [35.40, 36.40]], color="#FFFFFF"),
        row(106, "blue", "border", "Limite de secteur Est", "Pilote 4", T % 18, points=[[35.80, 36.50], [35.40, 36.55], [35.00, 36.60]], color="#A855F7"),
        row(107, "blue", "recon", "Convoi au carrefour", "Pilote 5", T % 20, posMGRS=mg(35.35, 36.15), position_type="MGRS",
            screenshot=["https://cdn.exemple.invalid/recon/107-1.png", "https://cdn.exemple.invalid/recon/107-2.png"],
            description=["6 camions, 2 canons AA", "Cap vers le sud"], status="Active"),
        row(108, "blue", "markpoint", "Point masqué (hidden)", "Pilote 6", T % 22, posPoint=[35.20, 35.88], posMGRS=mg(35.20, 35.88), position_type="MGRS", hidden=True),
        row(201, "red", "markpoint", "Dessin de l'autre camp", "Pilote rouge 1", T % 25, posPoint=[35.10, 36.00], posMGRS=mg(35.10, 36.00), position_type="MGRS"),
        row(202, "red", "zone", "Zone de l'autre camp", "Pilote rouge 1", T % 26, points=[[35.0, 36.1], [35.1, 36.2], [35.0, 36.3]], description=["Zone rouge"]),
        row(203, "red", "circle", "Cercle de l'autre camp", "Pilote rouge 2", T % 27, center=[34.9, 36.4], radius=18520, color="#EF4444"),
        row(204, "red", "waypoints", "Route de l'autre camp", "Pilote rouge 2", T % 28, points=[[34.7, 36.0], [34.8, 36.2]], pointNames=["A", "B"], color="#F97316"),
        row(205, "red", "recon", "Reperage de l'autre camp", "Pilote rouge 3", T % 29, posPoint=[34.6, 36.5], screenshot=["https://cdn.exemple.invalid/recon/205.png"], status="Active"),
        row(206, "red", "markpoint", "Rouge masqué", "Pilote rouge 3", T % 29, posPoint=[34.5, 36.6], hidden=True),
        # ---- les cas limites du calque (bleu)
        row(109, "blue", "recon", "Reperage a douze liens", "Pilote 5", T % 31, posPoint=[35.0, 36.0],
            screenshot=["https://cdn.exemple.invalid/r/1.png", "http://cdn.exemple.invalid/r/http.png"] + ["https://cdn.exemple.invalid/r/%d.png" % k for k in range(2, 13)]),
        row(110, "blue", "sprite", "Type inconnu", "Pilote 6", T % 32, posPoint=[35.0, 36.0]),
        row(111, "blue", "markpoint", "Sans aucune position", "Pilote 6", T % 33),
        row(112, None, "markpoint", "Sans side", "Pilote 6", T % 34, posPoint=[35.0, 36.0]),
        row(113, "blue", "markpoint", "Position en MGRS seulement", "Pilote 7", T % 35, posPoint=[], posMGRS="37sbv 38472 23222", position_type="MGRS"),
        row(114, "blue", "circle", "Rayon illisible", "Pilote 7", T % 36, center=[35.1, 36.1], radius="35 km"),
        row(115, "blue", "zone", "Zone sans sommets", "Pilote 7", T % 37, points=None),
        row(116, "blue", "markpoint", "Cible \"Alpha\" \\ 2 <b>&</b> \U0001F6E9", "Pilote \"Ä\"", T % 38, posPoint=[35.2, 36.2],
            description=["", "Ligne 2 : ça, c'est 100% été", "2026-12-12T20:00:00Z", ""]),
        row(117, "blue", "markpoint", "Centre seul", "Pilote 7", T % 39, posPoint=[], center=[35.3, 36.3]),
        row(118, "blue", "line", "Ligne sans description", "Pilote 7", T % 40, points=[[35.0, 36.0], [35.1, 36.1]], description=None),
        row(119, "blue", "waypoints", "Route sans noms", "Pilote 7", T % 41, points=[[35.0, 36.0], [35.1, 36.1]], pointNames=None),
        row(120, "blue", "circle", "Cercle de rayon entier", "Pilote 7", T % 42, center=[35.5, 36.5], radius=1852),
        row(121, "blue", "zone", "Position hors forme", "Pilote 7", T % 43, points=[[35.0, 36.0], [35.1]]),
        row(150, "green", "markpoint", "Troisieme camp", "Pilote 8", T % 44, posPoint=[35.0, 36.0]),
        # ---- une ligne d'un autre serveur : ne doit jamais sortir
        row(901, "blue", "markpoint", "Dessin d'un autre serveur", "Pilote 9", T % 45, serveur=AUTRE, posPoint=[35.9, 36.9]),
    ]
    # la grille MGRS : une position par bande de latitude (C a X), dans des zones et des hemispheres differents, posPoint vide
    lats = [-78.4, -70.1, -62.7, -55.3, -47.9, -39.2, -31.6, -23.8, -15.5, -7.7, 3.2, 10.9, 19.4, 27.8, 35.6, 43.1, 51.7, 59.3, 66.8, 74.2, 82.5]
    k = 0
    for i, la in enumerate(lats):
        for lo in (-170 + (i * 37.7) % 340, 11.3 + (i * 13.1) % 150):
            k += 1
            g.append(row(1000 + k, "blue", "markpoint", "MGRS %d" % k, "Pilote 7", T % (k % 60), posPoint=[], posMGRS=mg(la, lo), position_type="MGRS"))
    # des precisions plus courtes (4 + 4 chiffres, 3 + 3 chiffres) et des cases du Caucase, de la Syrie, de la Mer Noire
    for j, (la, lo, p) in enumerate(((43.2, 41.7, 4), (35.2, 36.7, 3), (33.5, 36.3, 5), (45.0, 34.0, 5), (25.1, 55.3, 5), (-33.9, 18.4, 5), (36.2, -115.0, 5), (13.5, 144.8, 5))):
        g.append(row(1100 + j, "blue", "markpoint", "MGRS court %d" % j, "Pilote 7", T % 50, posPoint=[], posMGRS=mg(la, lo, p), position_type="MGRS"))
    q = [
        (301, SERVEUR, {"title": "Frappe sur le dépôt de Al Qusayr", "author": {"name": "Pilote 10", "icon_url": "https://cdn.exemple.invalid/avatars/301.png"},
                        "fields": _fields("blue", "quest", posMGRS=mg(34.55, 36.58), position_type="MGRS", description=["Briefing 20:30", "Départ Incirlik"],
                                          status="Open", color="#0068FF", subType="strike", marker="target")}, "2026-12-12 20:30:00+01"),
        (302, SERVEUR, {"title": "Mission à vingt-deux tâches", "author": {"name": "Pilote 10", "icon_url": "https://cdn.exemple.invalid/avatars/302.png"},
                        "fields": _fields("blue", "quest", posPoint=[34.2, 36.2], status="Open")}, "2026-12-12 20:31:00+01"),
        (303, SERVEUR, {"title": "Mission de l'autre camp", "author": {"name": "Pilote rouge 1", "icon_url": "https://cdn.exemple.invalid/avatars/303.png"},
                        "fields": _fields("red", "quest", posPoint=[34.1, 36.1], status="Open")}, "2026-12-12 20:32:00+01"),
        (304, SERVEUR, {"title": "Mission masquée", "author": {"name": "Pilote 10", "icon_url": "https://cdn.exemple.invalid/avatars/304.png"},
                        "fields": _fields("blue", "quest", posPoint=[34.0, 36.0], hidden=True)}, "2026-12-12 20:33:00+01"),
        (305, SERVEUR, {"title": "Mission sans position", "author": {"name": "Pilote 10", "icon_url": "https://cdn.exemple.invalid/avatars/305.png"},
                        "fields": _fields("blue", "quest")}, "2026-12-12 20:34:00+01"),
        (306, AUTRE, {"title": "Mission d'un autre serveur", "author": {"name": "Pilote 9", "icon_url": "https://cdn.exemple.invalid/avatars/306.png"},
                      "fields": _fields("blue", "quest", posPoint=[34.0, 36.0])}, "2026-12-12 20:35:00+01"),
    ]
    tache = lambda t, mx, desc, st: {"title": t, "fields": {"max_flight": mx, "description": desc, "status": st}}
    taches = [(1, 301, tache("SEAD", 2, ["2 × F-16C, HARM"], "Open")), (2, 301, tache("Frappe", 4, ["4 × F-15E"], "Open"))]
    for n in range(22):
        taches.append((3 + n, 302, tache("Tâche %02d" % n, 1 + n % 4, ["ligne a", "", "ligne b"], "Open")))
    taches.append((25, 303, tache("Tâche rouge", 2, ["rouge"], "Open")))
    taches.append((26, 306, tache("Tâche d'un autre serveur", 2, ["autre"], "Open")))
    return {"geometrie": g, "missions": q, "taches": taches, "user_rltn": [(1, MARQUE_USER)]}


def lignes_serveur(f, serveur=SERVEUR):
    """Les lignes de la fixture qui sont a ce serveur (le filtre que la requete fait)."""
    return ([r for r in f["geometrie"] if r[1] == serveur], [r for r in f["missions"] if r[1] == serveur])


def renommer(f, ancien, nouveau):
    """La meme fixture pour un autre nom de serveur."""
    return {"geometrie": [(i, nouveau if s == ancien else s, d, t) for (i, s, d, t) in f["geometrie"]],
            "missions": [(i, nouveau if s == ancien else s, d, t) for (i, s, d, t) in f["missions"]],
            "taches": f["taches"], "user_rltn": f["user_rltn"]}
