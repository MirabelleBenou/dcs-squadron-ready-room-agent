#!/usr/bin/env python3
"""Banc du calque Battleground (version 1.4.0, la configuration trouvee par son contenu en 1.4.1) : joue chaque scenario contre une VRAIE base PostgreSQL de banc et un
faux serveur de la Ready Room, et imprime le tableau.

Usage : python3 -B portes_calque.py            (PWSH = chemin de pwsh, par defaut `pwsh`)
Necessite : PowerShell (pwsh), python3 avec la bibliotheque mgrs, les binaires PostgreSQL (PG_BIN, pg_config ou /usr/lib/postgresql/<n>/bin :
initdb, pg_ctl, postgres, psql). Binaires absents : les portes du calque ECHOUENT (jamais sautees).

Chaque scenario vit dans un dossier temporaire neuf (le « monde ») :
  <monde>/paquet/          le paquet : maj.json (selon le scenario), envoi\\ (le vrai script d'envoi, le vrai module du calque, la configuration)
  <monde>/saved/           la racine Saved Games : DCS.inst\\Config\\serverSettings.lua et DCS.inst\\Logs\\ReadyRoom (les .rrlog)
  <monde>/bg/              le dossier de Battleground : config.json (l'adresse de la base du banc, avec le mot de passe repérable), ou les fichiers .json du scénario
  <racine>/ctrl/           l'etat du faux psql (hors du monde : hors de l'audit)
PowerShell est lance avec un environnement vide (TZ=Europe/Paris : l'heure locale des colonnes timestamp) et un HOME hors du monde.
Code de sortie : 1 s'il reste au moins un ecart.
"""
import atexit
import gzip
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

ici = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ici)
from faux_serveur import FauxServeur  # noqa: E402
import fixtures_battleground as fx  # noqa: E402
import pg_banc  # noqa: E402
import reference_bg as ref  # noqa: E402

RACINE = os.environ.get("AGENT_RACINE") or os.path.dirname(os.path.dirname(ici))
ENVOI = os.environ.get("ENVOI") or os.path.join(RACINE, "envoi")
SCRIPT = os.path.join(ENVOI, "readyroom_envoi.ps1")
MODULE = os.path.join(ENVOI, "readyroom_calque.ps1")
MODULE_MAJ = os.path.join(ENVOI, "readyroom_maj.ps1")
PWSH = os.environ.get("PWSH") or "pwsh"
JETON = "JETON-CALQUE-BANC-0123456789"
ROUTE = "/api/agent/rrlog"
ROUTE_BG = "/api/agent/battleground"
ROUTE_IMG = "/api/agent/battleground/images"
FAUX_PSQL = os.path.join(ici, "faux_psql.py")
HARNAIS = os.path.join(ici, "essai_calque.ps1")
ANALYSE = os.path.join(ici, "analyse_ast.ps1")
MAINTENANT = time.time()
MIN, H = 60, 3600

lignes = []
TMPS = []
VIOLATIONS = []
REQUETES_MAUVAISES = []
NB_PASSES = [0]
PROCESSUS_RESTANTS = []


def ajoute(porte, attendu, mesure, ok):
    lignes.append((porte, attendu, str(mesure), "OK" if ok else "ECART"))


def lire(chemin, mode="rb"):
    with open(chemin, mode) as f:
        return f.read()


def ecrire(chemin, octets):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "wb") as f:
        f.write(octets)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def contenu_rrlog(graine=0):
    L = ["H\trrlog\t6\t1.4.0\tMission é test\tCaucasus\t1985-06-15\t28800\t2026-12-15T20:00:00Z\trr_20261215-200000_Mission\t1",
         "J\t5.000\t2026-12-15T20:00:05Z\tconnexion\t2\tPilote é\tucid-0001\t2\t"]
    for i in range(20):
        L.append(f"P\t{i}.000\t{16777472 + i % 50}\t{100 + i}\t{graine}\t5000\t{i % 360}\t150.0")
    L.append("F\t2026-12-15T21:00:00Z\t3600.000\tfin\tH=1,C=9,J=1,O=0,P=20,E=0,D=0,S=60,Z=0,M=0,A=0\t")
    return ("\n".join(L) + "\n").encode("utf-8")


def instantane(racine):
    d = {}
    for dp, dn, fn in os.walk(racine):
        for n in dn:
            d[os.path.relpath(os.path.join(dp, n), racine)] = ("d",)
        for n in fn:
            p = os.path.join(dp, n)
            d[os.path.relpath(p, racine)] = ("f", hashlib.sha1(lire(p)).hexdigest())
    return d


def audit(avant, apres, avec_maj):
    """Ce qui a change dans le monde pendant une passe, hors de ce qui est permis : le journal et le verrou de l'envoi, calque/etat.json, les marqueurs des .rrlog,
    et (si la mise a jour joue) paquet/maj/."""
    viol = []
    for rel in sorted(set(avant) | set(apres)):
        a, b = avant.get(rel), apres.get(rel)
        if a == b:
            continue
        etat = "cree" if a is None else ("supprime" if b is None else "modifie")
        p = rel.split(os.sep)
        if p[:2] == ["paquet", "envoi"] and len(p) == 3 and p[2] in ("readyroom_envoi.log", "readyroom_envoi.log.1", "readyroom_envoi.verrou"):
            continue
        if p[:3] == ["paquet", "envoi", "calque"] and (len(p) == 3 or (len(p) == 4 and p[3] == "etat.json")):
            continue
        if len(p) >= 5 and p[0] == "saved" and p[2] == "Logs" and p[3] == "ReadyRoom" and etat == "cree" and re.fullmatch(r".+\.rrlog\.(envoye|sansjoueur|refuse)", p[4]):
            continue
        if avec_maj and p[:2] == ["paquet", "maj"]:
            continue
        viol.append(f"{rel} {etat}")
    return viol


class Resultat:
    def __init__(self, rc, sortie, duree, err, changes):
        self.rc, self.sortie, self.duree, self.err, self.changes = rc, sortie, duree, err, changes


class Monde:
    """Un monde de banc. cfg : surcharges de la configuration de l'envoi (None : la cle est retiree)."""

    def __init__(self, srv, pg=None, actif=True, coalition="blue", psql="reel", avec_module=True, avec_maj=False, nom_serveur=fx.SERVEUR, lua_nom=None,
                 servers=None, config_bg=None, cfg=None, module_texte=None, rrlog=True, avec_lua=True, fichiers_bg=None, lua_octets=None, dossier_images="oui"):
        self.srv, self.pg = srv, pg
        self.racine = tempfile.mkdtemp(prefix="rrcalque_")
        TMPS.append(self.racine)
        self.monde = os.path.join(self.racine, "monde")
        self.paquet = os.path.join(self.monde, "paquet")
        self.script_dir = os.path.join(self.paquet, "envoi")
        self.saved = os.path.join(self.monde, "saved")
        self.inst = os.path.join(self.saved, "DCS.inst")
        self.rr = os.path.join(self.inst, "Logs", "ReadyRoom")
        self.bg = os.path.join(self.monde, "bg")
        self.images_dir = os.path.join(self.monde, "imgs")        # le dossier des images de Battleground (assets_path_external) : oui | absent | relatif | sans
        self.ctrl = os.path.join(self.racine, "ctrl")
        self.home = os.path.join(self.racine, "home")
        self.avec_maj = avec_maj
        for d in (self.script_dir, self.rr, os.path.join(self.inst, "Config"), self.bg, self.ctrl, os.path.join(self.home, "tmp"), os.path.join(self.monde, "cwd")):
            os.makedirs(d, exist_ok=True)
        shutil.copy(SCRIPT, self.script_dir)
        self.script = os.path.join(self.script_dir, "readyroom_envoi.ps1")
        if avec_module:
            if module_texte is not None:
                ecrire(os.path.join(self.script_dir, "readyroom_calque.ps1"), module_texte)
            else:
                shutil.copy(MODULE, self.script_dir)
        if avec_maj:
            shutil.copy(MODULE_MAJ, self.script_dir)
            shutil.copy(os.path.join(RACINE, "maj.json"), self.paquet)
        # le faux psql : un script executable, qui rend la main au vrai psql (ou joue le mode demande)
        self.faux_psql = os.path.join(self.racine, "bin", "psql")
        os.makedirs(os.path.dirname(self.faux_psql))
        shutil.copy(FAUX_PSQL, self.faux_psql)
        os.chmod(self.faux_psql, os.stat(self.faux_psql).st_mode | stat.S_IXUSR)
        self.mode_psql("reel")
        # serverSettings.lua (le nom du serveur DCS) et la configuration de Battleground
        if avec_lua and lua_octets is not None:      # le serverSettings.lua tel quel (la forme de DCSServerBot, par exemple)
            ecrire(os.path.join(self.inst, "Config", "serverSettings.lua"), lua_octets)
        elif avec_lua:
            nom_lua = lua_nom if lua_nom is not None else nom_serveur
            echappe = nom_lua.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            ecrire(os.path.join(self.inst, "Config", "serverSettings.lua"), ('cfg = \n{\n    ["advanced"] = \n    {\n        ["pause_without_clients"] = false,\n    }, -- end of ["advanced"]\n'
                                                                           '    ["name"] = "%s",\n    ["port"] = 10308,\n}\n' % echappe).encode("utf-8"))
        if fichiers_bg is not None:       # les fichiers du dossier de Battleground : nom (sous-dossier permis) -> objet JSON ou octets ; pas de config.json par defaut
            for nom_f, contenu_f in fichiers_bg.items():
                ecrire(os.path.join(self.bg, nom_f), contenu_f if isinstance(contenu_f, bytes) else json.dumps(contenu_f, ensure_ascii=False).encode("utf-8"))
            config_bg = False
        if config_bg is None:
            config_bg = {"database": pg.url() if pg else "postgres://x:y@127.0.0.1:9/z",
                         "servers": [{"dcsname": "Un autre serveur"}, {"dcsname": nom_serveur}] if servers is None else servers}
            if dossier_images == "oui":
                os.makedirs(self.images_dir, exist_ok=True)
                config_bg["assets_path_external"] = self.images_dir
            elif dossier_images == "absent":
                config_bg["assets_path_external"] = os.path.join(self.monde, "imgs_absent")
            elif dossier_images == "relatif":
                config_bg["assets_path_external"] = "imgs"
            elif dossier_images == "nombre":
                config_bg["assets_path_external"] = 12
        if config_bg is not False:
            ecrire(os.path.join(self.bg, "config.json"), json.dumps(config_bg, ensure_ascii=False).encode("utf-8") if not isinstance(config_bg, bytes) else config_bg)
        self.config_json = os.path.join(self.script_dir, "readyroom_envoi.json")
        c = {"adresse": srv.adresse, "jeton": JETON, "dossier": self.rr, "bg_actif": actif, "bg_dossier": self.bg, "bg_coalition": coalition,
             "bg_psql": self.faux_psql if psql == "faux" or psql == "reel" else psql, "ordres": False, "etat": False}      # depuis la 1.9.0, absentes = true
        c.update(cfg or {})
        c = {k: v for k, v in c.items() if v is not None}
        with open(self.config_json, "w", encoding="utf-8") as f:
            json.dump(c, f)
        if rrlog:
            self.nom_rrlog = "rr_20261215-200000_Mission.rrlog"
            ecrire(os.path.join(self.rr, self.nom_rrlog), contenu_rrlog(1))
            t = MAINTENANT - 2 * MIN
            os.utime(os.path.join(self.rr, self.nom_rrlog), (t, t))

    def mode_psql(self, mode, **kw):
        d = {"mode": mode, "psql": self.pg.psql if self.pg else "/nulle/part/psql"}
        d.update(kw)
        with open(os.path.join(self.ctrl, "mode.json"), "w") as f:
            json.dump(d, f)

    def env(self):
        return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.home, "TMPDIR": os.path.join(self.home, "tmp"), "TZ": "Europe/Paris",
                "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1", "LANG": "C.UTF-8", "RR_FAUX_PSQL": self.ctrl}

    def lancer(self, mode="periodique", timeout=300, tolere=()):
        avant = instantane(self.monde)
        t0 = time.monotonic()
        c = [PWSH, "-NoProfile", "-NonInteractive", "-File", self.script]
        if mode != "periodique":
            c += ["-Mode", mode]
        p = subprocess.run(c, cwd=os.path.join(self.monde, "cwd"), env=self.env(), capture_output=True, timeout=timeout)
        apres = instantane(self.monde)
        NB_PASSES[0] += 1
        v = [x for x in audit(avant, apres, self.avec_maj) if x.rsplit(" ", 1)[0] not in tolere]
        VIOLATIONS.extend(f"[{NB_PASSES[0]}] {x}" for x in v)
        for rec in self.srv.recus:
            if (rec["methode"], rec["chemin"]) not in (("POST", ROUTE), ("POST", ROUTE_BG), ("POST", ROUTE_IMG), ("GET", "/api/agent/version")):
                REQUETES_MAUVAISES.append(f"{rec['methode']} {rec['chemin']}")
        return Resultat(p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace"), time.monotonic() - t0, p.stderr.decode("utf-8", "replace"), v)

    # ---- lectures
    def journal(self):
        p = os.path.join(self.script_dir, "readyroom_envoi.log")
        return open(p, encoding="utf-8", errors="replace").read() if os.path.exists(p) else ""

    def lignes_journal(self):
        res = []
        for l in self.journal().splitlines():
            c = l.split("\t")
            if len(c) >= 4:
                res.append((c[0], c[1], c[2], "\t".join(c[3:])))
        return res

    def lignes_calque(self):
        """Les lignes « calque » du journal, hors celles des images (les lignes « images ... » : lignes_images)."""
        return [x[3] for x in self.lignes_journal() if x[2] == "calque" and not x[3].startswith("images")]

    def lignes_images(self):
        return [x[3] for x in self.lignes_journal() if x[2] == "calque" and x[3].startswith("images")]

    def requetes_images(self):
        return self.srv.requetes("POST", ROUTE_IMG)

    def poser_image(self, nom, octets):
        ecrire(os.path.join(self.images_dir, nom), octets)

    def marqueurs(self):
        return sorted(n for n in os.listdir(self.rr) if re.search(r"\.rrlog\.(envoye|sansjoueur|refuse)$", n))

    def appels_psql(self):
        p = os.path.join(self.ctrl, "appels.jsonl")
        return [json.loads(l) for l in open(p, encoding="utf-8")] if os.path.exists(p) else []

    def etat_calque(self):
        p = os.path.join(self.script_dir, "calque", "etat.json")
        return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None

    def poser_etat(self, minutes):
        t = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - minutes * 60))
        ecrire(os.path.join(self.script_dir, "calque", "etat.json"), ('{"refus":"%s"}\n' % t).encode())

    def requetes_bg(self):
        return self.srv.requetes("POST", ROUTE_BG)


def serveur(**kw):
    s = FauxServeur(jeton=JETON)
    s.regler(**kw)
    s.demarrer()
    return s


def analyse(chemin):
    p = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", ANALYSE, chemin], capture_output=True, timeout=120,
                       env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tempfile.gettempdir(), "DOTNET_NOLOGO": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1"})
    return json.loads(p.stdout.decode("utf-8", "replace"))


def harnais(ops, tz="Europe/Paris", timeout=120, module=None):
    """Joue des operations du module sans l'envoi (essai_calque.ps1) ; rend (sorties, journal)."""
    d = tempfile.mkdtemp(prefix="rrcalqueh_")
    TMPS.append(d)
    json.dump({"module": module or MODULE, "ops": ops}, open(os.path.join(d, "sc.json"), "w", encoding="utf-8"), ensure_ascii=False)
    p = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", HARNAIS, os.path.join(d, "sc.json"), os.path.join(d, "out.json")], capture_output=True, timeout=timeout,
                       env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": d, "TZ": tz, "DOTNET_NOLOGO": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1"})
    out = json.load(open(os.path.join(d, "out.json"), encoding="utf-8"))
    if not out["ok"]:
        raise RuntimeError("harnais : " + out.get("erreur", "") + " " + p.stderr.decode("utf-8", "replace")[:300])
    return [x["r"] for x in out["sorties"]], out["journal"]


def comparer(items, att):
    """Objet par objet : memes cles dans le meme ordre, memes valeurs ; lat et lon a 1e-5 pres (la bibliotheque mgrs). Rend (ok, ecarts, ecart_max)."""
    ecarts, mx = [], 0.0
    if len(items) != len(att):
        return False, [f"{len(items)} objets, {len(att)} attendus"], 0.0
    for a, c in zip(items, att):
        if list(a.keys()) != list(c.keys()):
            ecarts.append(f"{a.get('id')} : cles {list(a.keys())} != {list(c.keys())}")
            continue
        for k in a:
            if k in ("lat", "lon") and isinstance(a[k], (int, float)) and isinstance(c[k], (int, float)):
                mx = max(mx, abs(a[k] - c[k]))
                if abs(a[k] - c[k]) > 1e-5:
                    ecarts.append(f"{a['id']}.{k} {a[k]} != {c[k]}")
            elif a[k] != c[k]:
                ecarts.append(f"{a['id']}.{k} {json.dumps(a[k], ensure_ascii=False)[:80]} != {json.dumps(c[k], ensure_ascii=False)[:80]}")
    return not ecarts, ecarts, mx


# ================================================================== la base de banc et la fixture
ERREUR_PG = None
PG = None
try:
    PG = pg_banc.BasePG()
    atexit.register(PG.arreter)          # meme sur une exception : aucun serveur PostgreSQL ne reste
    PG.demarrer()
except Exception as e:      # noqa: BLE001  binaires absents ou serveur qui ne demarre pas : toutes les portes du calque echouent
    ERREUR_PG = f"{type(e).__name__} : {e}"
    if PG is not None:
        PG.arreter()
        PG = None

FIX = fx.construire()
PROP_SQL = "SELECT string_agg(DISTINCT tableowner, ',') FROM pg_tables WHERE tablename LIKE 'bg_%'"


def charger(f=None):
    PG.vider()
    f = f or FIX
    PG.charger(f["geometrie"], f["missions"], f["taches"], f["user_rltn"])


def decompresse_dernier(s):
    r = s.requetes("POST", ROUTE_BG)
    return json.loads(r[-1]["decompresse"].decode("utf-8")) if r and r[-1].get("decompresse") else None


if PG is None:
    ajoute("calque : base de banc", "la base PostgreSQL du banc démarre (binaires de la machine)", f"ÉCHEC : {ERREUR_PG}", False)
else:
    ajoute("calque : base de banc", "la base PostgreSQL du banc démarre (binaires de la machine ; sous root, un utilisateur sans privilège) ; le compte du banc est propriétaire des tables",
           f"PostgreSQL {PG.sql('SHOW server_version').split()[2]}, port {PG.port}, bin {PG.bin}, utilisateur du serveur {PG.utilisateur.pw_name if PG.utilisateur else 'courant'} ; "
           f"propriétaires des tables : {PG.sql(PROP_SQL).split()[2]}", True)

if PG is not None:
    # ============================================================ la conversion : bleu puis rouge
    det, ok = [], True
    for cote in ("blue", "red"):
        charger()
        s = serveur()
        m = Monde(s, PG, coalition=cote)
        r = m.lancer()
        corps = decompresse_dernier(s)
        att, ign = ref.attendu(FIX, fx.SERVEUR, cote)
        rec = s.requetes("POST", ROUTE_BG)
        items = corps["layers"][0]["items"] if corps else []
        ok_c, ecarts, mx = comparer(items, att)
        texte = json.dumps(corps, ensure_ascii=False) if corps else ""
        autre = [i for i in items if i["id"] in ("bg-201", "bg-202", "bg-203", "bg-204", "bg-205", "bg-303")] if cote == "blue" else [i for i in items if i["id"] in ("bg-101", "bg-102", "bg-301")]
        ok_ = (r.rc == 0 and ok_c and corps is not None and rec and rec[-1]["entetes"].get("X-RR-Calque-Ignores") == str(ign)
               and "icon_url" not in texte and "http://" not in texte and "cdn.exemple.invalid/avatars" not in texte and not autre
               and not any(i["id"] in ("bg-108", "bg-206", "bg-304", "bg-901", "bg-306", "bg-112", "bg-150") for i in items) and '"side"' not in texte)
        ok = ok and ok_
        det.append(f"{cote} : {len(items)} objets (attendus {len(att)}), ignorés {rec[-1]['entetes'].get('X-RR-Calque-Ignores') if rec else None} (attendus {ign}), écarts {ecarts[:2] or 'aucun'}, écart lat/lon max {mx:.1e}")
        s.arreter()
    ajoute("calque : conversion", "en bleu puis en rouge, sur la fixture versée dans les trois tables de la base de banc : les objets envoyés sont égaux, objet par objet (mêmes clés, même ordre, mêmes valeurs), à la conversion de référence (heure en ISO UTC, positions MGRS à 1e-5 degré de la bibliothèque mgrs) ; les ignorés comptés dans X-RR-Calque-Ignores ; aucun icon_url, aucun http://, aucun objet de l'autre camp, aucun hidden, aucune ligne de l'autre serveur, aucun side",
           " ; ".join(det), ok)

    # ============================================================ MGRS : toutes les positions du banc
    charger()
    ref_mgrs = [(r[0], r[2]["fields"]["posMGRS"]) for r in FIX["geometrie"] if r[2]["fields"].get("posMGRS") and not r[2]["fields"].get("posPoint") and r[1] == fx.SERVEUR and r[2]["fields"].get("side") == "blue"]
    sorties, _ = harnais([{"op": "mgrs", "valeurs": [x[1] for x in ref_mgrs] + ["37SBV", "37SBV38", "99XYZ1234", "00SBV12", "37SBV123", "37ABC1234567", "tout autre texte", ""]}])
    res = sorties[0]
    mx, nb, bad = 0.0, 0, []
    for (i, mg_), got in zip(ref_mgrs, res):
        la, lo = ref.ll_mgrs(mg_)
        if got is None:
            bad.append(mg_)
            continue
        nb += 1
        mx = max(mx, abs(got[0] - la), abs(got[1] - lo))
    courts = res[len(ref_mgrs):len(ref_mgrs) + 2]
    for got, mg_ in zip(courts, ("37SBV", "37SBV38")):
        la, lo = ref.ll_mgrs(mg_)
        mx = max(mx, abs(got[0] - la), abs(got[1] - lo)) if got else 9.9
    refuses = res[len(ref_mgrs) + 2:]
    bandes = sorted({re.sub(r"^\d+", "", mg_.upper())[0] for _, mg_ in ref_mgrs})
    ajoute("calque : MGRS", "toutes les positions MGRS du banc (les 20 bandes de latitude, deux hémisphères, des précisions de 1 m à 10 km) : la conversion MGRS → UTM → WGS84 du module est à 1e-5 degré au plus de la bibliothèque mgrs ; une position illisible ou hors grille est refusée",
           f"{nb} positions sur {len(bandes)} bandes ({''.join(bandes)}), refusées à tort : {bad or 'aucune'}, écart le plus grand {mx:.2e} degré ; précisions de 100 km et 10 km : {courts} ; illisibles refusées : {refuses}", nb == len(ref_mgrs) and mx <= 1e-5 and len(bandes) == 20 and all(x is None for x in refuses) and len(refuses) == 6)

    # ============================================================ lecture seule
    charger()
    s = serveur()
    m = Monde(s, PG)
    journal_avant = len(PG.journal())
    r = m.lancer()
    entrees = re.split(r"(?m)^(?=\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+ UTC \[\d+\] )", PG.journal()[journal_avant:])
    stmts = [re.sub(r"^.*?LOG:  statement: ", "", e, flags=re.S).strip() for e in entrees if "LOG:  statement:" in e]
    sorties, _ = harnais([{"op": "json"}])        # (le harnais sert ici a charger le module : la requete est lue dans le texte du module, plus bas)
    t_module = lire(MODULE).decode("utf-8")
    m_sql = re.search(r'function Get-CalqueSql \{.*?@"\r?\n(.*?)\r?\n"@', t_module, re.S)
    sql = m_sql.group(1) if m_sql else ""
    tables = sorted(set(re.findall(r"\bbg_[a-z0-9_]+", sql)))
    # la requete du module, rejouee avec un INSERT ajoute : PostgreSQL le refuse (transaction READ ONLY)
    avant_n = PG.sql("SELECT count(*) FROM bg_geometry2").split()[2]
    hexa = fx.SERVEUR.encode("utf-8").hex()
    sql_ins = sql.replace("COMMIT;", "INSERT INTO bg_geometry2 (server_name, data, time) VALUES ('x', '{}', now());\nCOMMIT;")
    p_ins = subprocess.run([PG.psql, "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-v", "srv=" + hexa, "-h", "127.0.0.1", "-p", str(PG.port), "-U", PG.compte, "-d", PG.base],
                           input=sql_ins.encode("utf-8"), capture_output=True, env={"PGPASSWORD": PG.mdp, "PATH": os.environ.get("PATH", "/usr/bin:/bin")}, timeout=60)
    apres_n = PG.sql("SELECT count(*) FROM bg_geometry2").split()[2]
    refus_ro = "read-only" in p_ins.stderr.decode("utf-8", "replace")
    # et sans la transaction READ ONLY du texte, PGOPTIONS (default_transaction_read_only) refuse encore l'ecriture
    p_ins2 = subprocess.run([PG.psql, "-X", "-q", "-A", "-t", "-h", "127.0.0.1", "-p", str(PG.port), "-U", PG.compte, "-d", PG.base, "-c", "INSERT INTO bg_geometry2 (server_name, data, time) VALUES ('x', '{}', now())"],
                            capture_output=True, env={"PGPASSWORD": PG.mdp, "PGOPTIONS": "-c default_transaction_read_only=on", "PATH": os.environ.get("PATH", "/usr/bin:/bin")}, timeout=60)
    refus_opt = "read-only" in p_ins2.stderr.decode("utf-8", "replace")
    attendu_stmts = ["BEGIN TRANSACTION READ ONLY;", "SELECT json_build_object(", "COMMIT;"]
    ok_stmts = len(stmts) == 3 and stmts[0].rstrip(";") == "BEGIN TRANSACTION READ ONLY" and stmts[1].startswith("SELECT json_build_object(") and stmts[2].rstrip(";") == "COMMIT"
    toute_la_base = PG.journal()[journal_avant:]
    ok = (r.rc == 0 and tables == ["bg_geometry2", "bg_missions", "bg_task"] and "bg_task_user_rltn" not in sql and refus_ro and avant_n == apres_n and refus_opt and ok_stmts
          and "bg_task_user_rltn" not in toute_la_base and fx.MARQUE_USER not in toute_la_base and not re.search(r"(?i)\b(insert|update|delete|create|alter|drop|truncate)\b", " ".join(stmts)))
    ajoute("calque : lecture seule", "la requête du module, rejouée au banc avec un INSERT ajouté, est refusée par PostgreSQL (transaction READ ONLY) ; PGOPTIONS (default_transaction_read_only) refuse aussi l'écriture ; le texte SQL ne nomme que bg_geometry2, bg_missions et bg_task ; le journal de la base (log_statement = all) ne montre, pour la passe, que la transaction READ ONLY, le SELECT et le COMMIT ; bg_task_user_rltn n'est jamais lue",
           f"tables nommées {tables} ; INSERT dans la transaction : {'refusé (read-only)' if refus_ro else 'ACCEPTÉ'}, lignes {avant_n} → {apres_n} ; INSERT sous PGOPTIONS : {'refusé' if refus_opt else 'ACCEPTÉ'} ; "
           f"{len(stmts)} requêtes au journal de la base : {[x.splitlines()[0][:40] for x in stmts]} ; bg_task_user_rltn au journal de la base : {'bg_task_user_rltn' in toute_la_base}", ok)
    s.arreter()

    # ============================================================ le mot de passe
    charger()
    s = serveur()
    m = Monde(s, PG, psql="faux", avec_maj=True)
    m.srv.regler_version(json={"version": None, "sha256": None})
    avant = instantane(m.monde)
    r = m.lancer()
    apres = instantane(m.monde)
    appels = m.appels_psql()
    a0 = appels[0] if appels else {"argv": [], "pg": {}, "parent_a_pgpassword": None}
    mdp_clair, mdp_url = pg_banc.MDP_COMPTE, pg_banc.MDP_COMPTE_URL
    fuites = []
    for ou, texte in (("sortie", r.sortie), ("journal", m.journal()), ("ligne de commande de psql", " ".join(a0["argv"])), ("entrée de psql", a0.get("entree", ""))):
        if "MdpBanc" in texte or mdp_clair in texte or mdp_url in texte:
            fuites.append(ou)
    for rel in sorted(set(avant) | set(apres)):
        if avant.get(rel) != apres.get(rel) and apres.get(rel, ("d",))[0] == "f":
            b = lire(os.path.join(m.monde, rel))
            if b"MdpBanc" in b or mdp_clair.encode() in b or mdp_url.encode() in b:
                fuites.append("fichier " + rel)
    ok = (r.rc == 0 and a0["pg"].get("PGPASSWORD") == mdp_clair and a0["parent_a_pgpassword"] is False and not fuites and a0["pg"].get("PGCLIENTENCODING") == "UTF8"
          and a0["pg"].get("PGCONNECT_TIMEOUT") == "10" and a0["pg"].get("PGOPTIONS") == "-c default_transaction_read_only=on"
          and all(x in a0["argv"] for x in ("-X", "-w", "-q", "-A", "-t")) and "ON_ERROR_STOP=1" in a0["argv"] and "-U" in a0["argv"] and pg_banc.COMPTE in a0["argv"]
          and "-h" in a0["argv"] and "-p" in a0["argv"] and "-d" in a0["argv"] and any(x.startswith("srv=") for x in a0["argv"]) and not any("postgres://" in x for x in a0["argv"]))
    ajoute("calque : mot de passe", "un mot de passe repérable (MdpBanc-…, avec des caractères que l'encodage pourcent décode) : dans l'environnement du seul processus de psql (PGPASSWORD, que la capture du faux psql lit ; l'environnement du processus de l'envoi ne le porte pas), PGCLIENTENCODING=UTF8, PGCONNECT_TIMEOUT=10, PGOPTIONS ; absent du journal, de la sortie de l'envoi, de la ligne de commande et de l'entrée standard de psql, de tout fichier écrit pendant la passe ; options -X -w -q -A -t, ON_ERROR_STOP, -h -p -U -d, le nom du serveur par -v",
           f"rc {r.rc} ; PGPASSWORD dans psql : {a0['pg'].get('PGPASSWORD') == mdp_clair} ; dans l'environnement du parent de psql : {a0['parent_a_pgpassword']} ; arguments {[x for x in a0['argv'] if not x.startswith('srv=')]} ; mot de passe retrouvé dans : {fuites or 'nulle part'}", ok)
    s.arreter()

    # ============================================================ l'envoi : route, en-têtes, gzip, corps
    charger()
    s = serveur()
    m = Monde(s, PG, avec_maj=True)
    m.srv.regler_version(json={"version": None, "sha256": None})
    t_avant = time.time()
    r = m.lancer()
    rec = s.requetes("POST", ROUTE_BG)
    h = rec[0]["entetes"] if rec else {}
    brut = rec[0]["decompresse"] if rec else b""
    corps = json.loads(brut.decode("utf-8")) if brut else {}
    lay = (corps.get("layers") or [{}])[0]
    maj_json = json.loads(lire(os.path.join(RACINE, "maj.json")))
    ver_get = [x for x in s.requetes("GET", "/api/agent/version")]
    ok = (r.rc == 0 and len(rec) == 1 and rec[0]["code"] == 201 and h.get("Authorization") == "Bearer " + JETON and h.get("Content-Type") == "application/json; charset=utf-8"
          and h.get("Content-Encoding") == "gzip" and h.get("X-RR-Sha256") == sha(brut) and re.fullmatch(r"\d+", h.get("X-RR-Calque-Ignores", "")) is not None
          and h.get("X-RR-Agent-Version") == maj_json["version"] and h.get("X-RR-Agent-Mode") == "prevenir" and h.get("X-RR-Agent-Pilotage") == "0" and not brut.startswith(b"\xef\xbb\xbf")
          and corps.get("format") == "dcs-layers-v1" and len(corps.get("layers", [])) == 1 and lay.get("id") == "battleground-" + fx.SERVEUR and lay.get("name") == "Battleground \u00b7 " + fx.SERVEUR
          and lay.get("visible") is True and lay.get("source", {}).get("kind") == "battleground" and lay["source"].get("server") == fx.SERVEUR
          and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", lay["source"].get("updated", "")) is not None
          and abs(time.mktime(time.strptime(lay["source"]["updated"], "%Y-%m-%dT%H:%M:%SZ")) - time.timezone - t_avant) < 120
          and list(corps.keys()) == ["format", "layers"] and list(lay.keys()) == ["id", "name", "visible", "source", "items"]
          and len(ver_get) == 1 and ver_get[0]["entetes"].get("X-RR-Agent-Version") == h.get("X-RR-Agent-Version")
          and h.get("X-RR-Agent-Mode") == ver_get[0]["entetes"].get("X-RR-Agent-Mode") and h.get("X-RR-Agent-Pilotage") == ver_get[0]["entetes"].get("X-RR-Agent-Pilotage"))
    ajoute("calque : l'envoi", "le faux serveur accepte POST /api/agent/battleground : route, Authorization, Content-Type application/json; charset=utf-8, Content-Encoding gzip, X-RR-Sha256 = sha256 du JSON non compressé, X-RR-Calque-Ignores, X-RR-Agent-Version / -Mode / -Pilotage (les mêmes valeurs que le GET de version) ; un seul calque, id battleground-<serveur>, name « Battleground · <serveur> », visible, source {kind, server, updated en UTC}, format dcs-layers-v1 ; corps en UTF-8 sans BOM",
           f"rc {r.rc} ; {len(rec)} requête(s), code {rec[0]['code'] if rec else None} ; en-têtes {[k for k in h if k.startswith('X-RR') or k in ('Content-Type', 'Content-Encoding')]} ; sha256 juste : {h.get('X-RR-Sha256') == sha(brut)} ; version {h.get('X-RR-Agent-Version')} ; source {lay.get('source')}", ok)
    s.arreter()

    # ============================================================ un calque vide part quand même
    charger()
    s = serveur()
    m = Monde(s, PG, coalition="blue")
    PG.sql("DELETE FROM bg_geometry2 WHERE data->'fields'->>'side' = 'blue'; DELETE FROM bg_task WHERE id_mission IN (SELECT id FROM bg_missions WHERE data->'fields'->>'side' = 'blue'); DELETE FROM bg_missions WHERE data->'fields'->>'side' = 'blue'")
    r = m.lancer()
    c = decompresse_dernier(s)
    ok = r.rc == 0 and c is not None and c["layers"][0]["items"] == [] and len(s.requetes("POST", ROUTE_BG)) == 1 and s.requetes("POST", ROUTE_BG)[0]["code"] == 201
    ajoute("calque : calque vide", "plus un seul dessin de la coalition : le calque part quand même (items: []), pour qu'un calque vidé se voie", f"rc {r.rc} ; {len(s.requetes('POST', ROUTE_BG))} requête ; items {c['layers'][0]['items'] if c else None}", ok)
    s.arreter()

    # ============================================================ 403 et 404 : une heure
    det, ok = [], True
    for code in (403, 404):
        charger()
        s = serveur()
        s.regler_calque(statut=code)
        m = Monde(s, PG)
        r1 = m.lancer()
        n1 = len(m.requetes_bg())
        e1 = m.etat_calque()
        r2 = m.lancer()
        n2 = len(m.requetes_bg())
        m.poser_etat(59)
        r3 = m.lancer()
        n3 = len(m.requetes_bg())
        lg3 = m.lignes_calque()
        m.poser_etat(61)
        r4 = m.lancer()
        n4 = len(m.requetes_bg())
        lg = m.lignes_calque()
        ok_ = (r1.rc == r2.rc == r3.rc == r4.rc == 0 and n1 == 1 and e1 is not None and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", e1.get("refus", "")) is not None and n2 == 1 and n3 == 1 and n4 == 2
               and not any("suspendu" in x for x in lg) and sum(1 for x in lg3 if str(code) in x) == 1 and sum(1 for x in lg if str(code) in x) == 2 and not os.path.exists(os.path.join(m.script_dir, "calque", "etat.json.tmp")))
        ok = ok and ok_
        det.append(f"{code} : appels {n1} → {n2} (passage suivant) → {n3} (à 59 min) → {n4} (à 61 min) ; état {e1}")
        s.arreter()
    # etat illisible = pas d'attente ; autres codes : le calque repart a chaque passage
    charger()
    s = serveur()
    m = Monde(s, PG)
    ecrire(os.path.join(m.script_dir, "calque", "etat.json"), b"{pas du json")
    r = m.lancer()
    illisible_ok = r.rc == 0 and len(m.requetes_bg()) == 1
    det.append(f"état illisible : {len(m.requetes_bg())} appel (pas d'attente) : {illisible_ok}")
    ok = ok and illisible_ok
    s.arreter()
    ajoute("calque : 403 et 404", "403 puis 404 : une ligne au journal, l'heure du refus écrite dans calque\\etat.json (écrit à côté puis renommé) ; au passage suivant, dans l'heure : pas d'appel et aucune nouvelle ligne (la suspension est dite une seule fois, à la réponse ; trois passes pendant l'heure : une seule ligne) ; à 59 min : pas d'appel ; à 61 min : un appel ; état illisible : pas d'attente",
           " ; ".join(det), ok)

    # ============================================================ les autres réponses
    det, ok = [], True
    for code in (401, 413, 422, 500, "coupe"):
        charger()
        s = serveur()
        if code == "coupe":
            s.regler_calque(coupe=True)
        else:
            s.regler_calque(statut=code)
        m = Monde(s, PG)
        r1 = m.lancer()
        r2 = m.lancer()
        lg = m.lignes_calque()
        ok_ = (r1.rc == r2.rc == 0 and len(m.requetes_bg()) == 2 and m.etat_calque() is None and len(lg) == 2 and not os.path.exists(os.path.join(m.script_dir, "calque"))
               and m.marqueurs() == [m.nom_rrlog + ".envoye"])
        ok = ok and ok_
        det.append(f"{code} : {len(m.requetes_bg())} appels sur 2 passages, journal « {lg[0][:60] if lg else None} », aucun état sur le disque : {m.etat_calque() is None}")
        s.arreter()
    ajoute("calque : réponses", "401, 413, 422 : une ligne au journal, aucun état ; 500 et connexion coupée : une ligne au journal et nouvel essai au passage suivant ; le .rrlog est parti et marqué dans tous les cas",
           " ; ".join(det), ok)

    # ============================================================ A1 : calque éteint, la passe est celle de la 1.3.2
    def passe_ref(**kw):
        s_ = serveur()
        s_.regler_version(json={"version": None, "sha256": None})
        m_ = Monde(s_, PG, **kw)
        r_ = m_.lancer()
        jl = [re.sub(r"^\S+\t", "", l) for l in m_.journal().splitlines()]
        res_ = (r_.rc, [(x["methode"], x["chemin"]) for x in s_.recus], jl, m_.marqueurs(), sorted(os.listdir(m_.script_dir)), len(m_.appels_psql()), r_.changes)
        s_.arreter()
        return res_

    charger()
    sans_cle = passe_ref(actif=None, cfg={"bg_dossier": None, "bg_coalition": None, "bg_psql": None}, avec_maj=True)
    eteint = passe_ref(actif=False, avec_maj=True)
    hors_forme = passe_ref(actif="oui", avec_maj=True)
    sans_module = passe_ref(actif=False, avec_module=False, avec_maj=True)
    lignes_calque_eteint = [l for l in eteint[2] if "\tcalque\t" in l]
    sans_fichier = lambda t: t[:4] + t[5:]
    ok = (sans_cle[0] == 0 and sans_cle == eteint == hors_forme and sans_fichier(sans_module) == sans_fichier(eteint) and not lignes_calque_eteint and eteint[5] == 0 and "calque" not in eteint[4]
          and [x for x in eteint[1] if x[1] == ROUTE_BG] == [] and eteint[3] == ["rr_20261215-200000_Mission.rrlog.envoye"]
          and any("passe : debut" in l for l in eteint[2]) and any("passe : fin, envoyes 1" in l for l in eteint[2]))
    ajoute("calque : éteint (A1)", "calque éteint (le défaut) : la passe fait exactement ce que fait la 1.3.2, sans une ligne de plus au journal : mêmes requêtes (le .rrlog, la version), même journal (aux dates près), mêmes marqueurs, aucun psql lancé, aucun dossier calque\\ ; identique sans aucune clé bg_*, avec bg_actif faux et les autres clés posées, avec un bg_actif hors forme (« oui »), et module absent",
           f"requêtes {eteint[1]} ; journal {len(eteint[2])} lignes dont « calque » : {len(lignes_calque_eteint)} ; psql lancé : {eteint[5]} fois ; identiques entre les quatre passes : {sans_cle == eteint == hors_forme and sans_fichier(sans_module) == sans_fichier(eteint)} (écarts : {[i for i in range(len(eteint)) if not (sans_cle[i] == eteint[i] == hors_forme[i])]})", ok)

    # extinction : le calque ne joue qu'en periodique
    charger()
    s = serveur()
    m = Monde(s, PG)
    r = m.lancer("extinction")
    ok = r.rc == 0 and not m.requetes_bg() and not m.lignes_calque() and not m.appels_psql() and not os.path.exists(os.path.join(m.script_dir, "calque")) and m.marqueurs() == [m.nom_rrlog + ".envoye"]
    ajoute("calque : extinction", "en mode extinction : le calque ne passe pas (aucun psql, aucune requête battleground, aucune ligne « calque »), les .rrlog partent", f"rc {r.rc} ; requêtes battleground {len(m.requetes_bg())} ; psql {len(m.appels_psql())} ; lignes {m.lignes_calque()}", ok)
    s.arreter()

    # ============================================================ A1 : les pannes du calque ne gênent rien
    def verifie_a1(m_, s_, r_, attendu_ligne):
        jl = m_.lignes_journal()
        idx = lambda pred: next((i for i, x in enumerate(jl) if pred(x)), None)
        i_fin, i_cal, i_maj = idx(lambda x: x[3].startswith("passe : fin")), idx(lambda x: x[2] == "calque"), idx(lambda x: x[2] == "maj")
        lc = m_.lignes_calque()
        return (r_.rc == 0 and m_.marqueurs() == [m_.nom_rrlog + ".envoye"] and len(s_.requetes("POST", ROUTE)) == 1 and len(s_.requetes("GET", "/api/agent/version")) == 1
                and i_fin is not None and i_cal is not None and i_maj is not None and i_fin < i_cal < i_maj and len(lc) == 1 and re.search(attendu_ligne, lc[0]) is not None
                and not m_.requetes_bg() and "MdpBanc" not in m_.journal()), lc

    pannes = []
    # psql introuvable : bg_psql absent et le registre de Linux n'en dit rien
    charger()
    s = serveur(); s.regler_version(json={"version": None, "sha256": None})
    m = Monde(s, PG, avec_maj=True, cfg={"bg_psql": None})
    r = m.lancer(); pannes.append(("psql introuvable",) + verifie_a1(m, s, r, r"psql introuvable : rien ne part")); s.arreter()
    # bg_psql qui ne designe aucun fichier
    s = serveur(); s.regler_version(json={"version": None, "sha256": None})
    m = Monde(s, PG, avec_maj=True, cfg={"bg_psql": os.path.join(tempfile.gettempdir(), "nulle-part", "psql.exe")})
    r = m.lancer(); pannes.append(("bg_psql vers un fichier absent",) + verifie_a1(m, s, r, r"psql introuvable")); s.arreter()
    # base arretee : un port ou personne n'ecoute
    s = serveur(); s.regler_version(json={"version": None, "sha256": None})
    m = Monde(s, PG, avec_maj=True, config_bg={"database": PG.url(port=pg_banc.port_libre()), "servers": [{"dcsname": fx.SERVEUR}]})
    r = m.lancer(); pannes.append(("base arrêtée",) + verifie_a1(m, s, r, r"connexion impossible")); s.arreter()
    # mauvais mot de passe
    s = serveur(); s.regler_version(json={"version": None, "sha256": None})
    m = Monde(s, PG, avec_maj=True, config_bg={"database": PG.url(mdp_url="Mauvais-0000"), "servers": [{"dcsname": fx.SERVEUR}]})
    r = m.lancer(); pannes.append(("mauvais mot de passe",) + verifie_a1(m, s, r, r"connexion impossible")); s.arreter()
    # config.json illisible / absent / sans database
    for lib, cfgbg, motif in (("config.json illisible", b"{pas du json", r"aucune configuration de Battleground"), ("config.json absent", False, r"aucune configuration de Battleground"),
                              ("sans clé database", {"servers": [{"dcsname": fx.SERVEUR}]}, r"aucune configuration de Battleground"),
                              ("database hors forme", {"database": "mysql://x@y/z", "servers": [{"dcsname": fx.SERVEUR}]}, r"aucune configuration de Battleground")):
        s = serveur(); s.regler_version(json={"version": None, "sha256": None})
        m = Monde(s, PG, avec_maj=True, config_bg=cfgbg)
        r = m.lancer(); pannes.append((lib,) + verifie_a1(m, s, r, motif)); s.arreter()
    # coalition absente ou hors forme
    for lib, kw in (("coalition absente", {"coalition": None}), ("coalition « verte »", {"coalition": "green"}), ("coalition « Blue »", {"coalition": "Blue"})):
        s = serveur(); s.regler_version(json={"version": None, "sha256": None})
        m = Monde(s, PG, avec_maj=True, **kw)
        r = m.lancer(); pannes.append((lib,) + verifie_a1(m, s, r, r"bg_coalition absente ou hors forme")); s.arreter()
    # bg_dossier absent
    s = serveur(); s.regler_version(json={"version": None, "sha256": None})
    m = Monde(s, PG, avec_maj=True, cfg={"bg_dossier": os.path.join(tempfile.gettempdir(), "nulle-part-bg")})
    r = m.lancer(); pannes.append(("bg_dossier absent",) + verifie_a1(m, s, r, r"dossier de Battleground illisible")); s.arreter()
    # table absente
    s = serveur(); s.regler_version(json={"version": None, "sha256": None})
    m = Monde(s, PG, avec_maj=True)
    PG.sql("ALTER TABLE bg_task RENAME TO bg_task_absente")
    r = m.lancer()
    PG.sql("ALTER TABLE bg_task_absente RENAME TO bg_task")
    pannes.append(("table absente",) + verifie_a1(m, s, r, r"table absente")); s.arreter()
    # erreur SQL (colonne absente)
    s = serveur(); s.regler_version(json={"version": None, "sha256": None})
    m = Monde(s, PG, avec_maj=True)
    PG.sql("ALTER TABLE bg_missions RENAME COLUMN server_name TO serveur_nom")
    r = m.lancer()
    PG.sql("ALTER TABLE bg_missions RENAME COLUMN serveur_nom TO server_name")
    pannes.append(("erreur SQL",) + verifie_a1(m, s, r, r"erreur de lecture")); s.arreter()
    # reponse 500 : le .rrlog est parti, la version est interrogee
    s = serveur(); s.regler_version(json={"version": None, "sha256": None}); s.regler_calque(statut=500)
    m = Monde(s, PG, avec_maj=True)
    r = m.lancer()
    jl = m.lignes_journal()
    i_fin = next(i for i, x in enumerate(jl) if x[3].startswith("passe : fin"))
    i_cal = next((i for i, x in enumerate(jl) if x[2] == "calque"), None)
    i_maj = next((i for i, x in enumerate(jl) if x[2] == "maj"), None)
    ok500 = (r.rc == 0 and m.marqueurs() == [m.nom_rrlog + ".envoye"] and len(s.requetes("GET", "/api/agent/version")) == 1 and i_cal is not None and i_maj is not None and i_fin < i_cal < i_maj
             and len(m.requetes_bg()) == 1 and re.search(r"echec : reponse 500", m.lignes_calque()[0]) is not None)
    pannes.append(("réponse 500", ok500, m.lignes_calque())); s.arreter()
    ok = all(p[1] for p in pannes)
    ajoute("calque : pannes (A1)", "psql introuvable, bg_psql vers un fichier absent, base arrêtée, mauvais mot de passe, config.json illisible / absent / sans database / hors forme, coalition absente ou hors forme, bg_dossier absent, table absente, erreur SQL, réponse 500 : une seule ligne « calque » au journal (le motif), le .rrlog part et reçoit son marqueur, le code de sortie est 0, l'étape de mise à jour a lieu après la ligne du calque, le mot de passe n'est nulle part",
           " ; ".join(f"{p[0]} : {'OK' if p[1] else 'ECART'} (« {p[2][0][:70] if p[2] else None} »)" for p in pannes), ok)

    # ============================================================ -w : jamais d'attente d'un mot de passe
    rs = []
    for lib, cb in (("mot de passe refusé", {"database": PG.url(mdp_url="Mauvais-0000"), "servers": [{"dcsname": fx.SERVEUR}]}),
                    ("mot de passe vide", {"database": "postgres://%s:@127.0.0.1:%d/%s" % (PG.compte, PG.port, PG.base), "servers": [{"dcsname": fx.SERVEUR}]})):
        s = serveur(); s.regler_version(json={"version": None, "sha256": None})
        m = Monde(s, PG, avec_maj=True, config_bg=cb)
        r = m.lancer()
        ap = m.appels_psql()
        lc = m.lignes_calque()
        rs.append((lib, r.rc == 0 and bool(ap) and "-w" in ap[0]["argv"] and r.duree < 5 and not m.requetes_bg() and len(lc) == 1 and "connexion impossible" in lc[0], r.duree, lc))
        s.arreter()
    ok = all(x[1] for x in rs)
    ajoute("calque : psql avec -w", "psql reçoit -w (--no-password) : un faux psql du banc le voit dans ses arguments ; un mot de passe refusé par la base du banc, ou vide, rend le motif « connexion » en moins de 5 s (la passe entière), rien n'est envoyé",
           " ; ".join(f"{x[0]} : {'OK' if x[1] else 'ECART'} en {x[2]:.1f} s (« {x[3][0][:60] if x[3] else None} »)" for x in rs), ok)

    # ============================================================ B2 : serverSettings.lua, dcsname
    det, ok = [], True
    charger(fx.renommer(FIX, fx.SERVEUR, fx.SERVEUR_ACCENTS))
    s = serveur()
    m = Monde(s, PG, nom_serveur=fx.SERVEUR_ACCENTS)
    r = m.lancer()
    c = decompresse_dernier(s)
    ok_a = r.rc == 0 and c is not None and c["layers"][0]["source"]["server"] == fx.SERVEUR_ACCENTS and c["layers"][0]["id"] == "battleground-" + fx.SERVEUR_ACCENTS and len(c["layers"][0]["items"]) == 66
    det.append(f"échappements Lua (guillemets, barre inverse, accents) : nom lu {c['layers'][0]['source']['server'] if c else None!r}, {len(c['layers'][0]['items']) if c else 0} objets : {ok_a}")
    s.arreter()
    # le nom change sur DCS (une lettre) : l'entree de servers ne correspond plus, rien ne part
    charger()
    s = serveur()
    m = Monde(s, PG, lua_nom=fx.SERVEUR + " ", nom_serveur=fx.SERVEUR)
    r = m.lancer()
    ok_b = r.rc == 0 and not m.requetes_bg() and not m.appels_psql() and len(m.lignes_calque()) == 1 and "serveur DCS" in m.lignes_calque()[0] and "servers" in m.lignes_calque()[0]
    det.append(f"dcsname absent de servers (un espace de plus) : {len(m.requetes_bg())} requête, psql {len(m.appels_psql())}, journal « {m.lignes_calque()[0] if m.lignes_calque() else None} » : {ok_b}")
    s.arreter()
    # la casse compte : a l'octet
    s = serveur()
    m = Monde(s, PG, lua_nom=fx.SERVEUR.upper(), nom_serveur=fx.SERVEUR)
    r = m.lancer()
    ok_c = r.rc == 0 and not m.requetes_bg() and not m.appels_psql()
    det.append(f"la casse compte (à l'octet) : {len(m.requetes_bg())} requête : {ok_c}")
    s.arreter()
    # deux entrees : la premiere ; serverSettings.lua absent : rien ne part
    s = serveur()
    m = Monde(s, PG, servers=[{"dcsname": fx.SERVEUR}, {"dcsname": fx.SERVEUR}, {"dcsname": "Autre"}])
    r = m.lancer()
    ok_d = r.rc == 0 and len(m.requetes_bg()) == 1
    det.append(f"deux entrées au même nom : {len(m.requetes_bg())} envoi : {ok_d}")
    s.arreter()
    s = serveur()
    m = Monde(s, PG, avec_lua=False)
    r = m.lancer()
    ok_e = r.rc == 0 and not m.requetes_bg() and not m.appels_psql() and len(m.lignes_calque()) == 1 and "serveur DCS" in m.lignes_calque()[0]
    det.append(f"serverSettings.lua absent : {len(m.requetes_bg())} requête, journal « {m.lignes_calque()[0] if m.lignes_calque() else None} » : {ok_e}")
    s.arreter()
    ok = ok_a and ok_b and ok_c and ok_d and ok_e
    ajoute("calque : serveur DCS (B2)", "<instance>\\Config\\serverSettings.lua, [\"name\"] = \"…\" avec les échappements Lua (\\\" \\\\ \\n) décodés ; l'entrée de servers dont dcsname est ce nom, à l'octet (la casse, un espace de plus : rien ne part, le journal le dit) ; plusieurs entrées : la première ; serverSettings.lua absent : rien ne part",
           " ; ".join(det), ok)

    # ============================================================ 1.4.2 B1 a B4 : serverSettings.lua sous la forme de DCSServerBot
    # DCSServerBot reecrit serverSettings.lua avec son serialiseur : la cle est un identifiant Lua, sans crochets ni guillemets (name = "..."), des tabulations, une virgule par entree
    FIXTURE_DSB = os.path.join(ici, "serverSettings_dcsserverbot.lua")
    DSB_OCTETS = open(FIXTURE_DSB, "rb").read()
    NOM_DSB = "-- Serveur Exemple --"
    MDP_DSB = "mot-de-passe-exemple"

    def sans_fuite_dsb(m_, s_):
        """Le mot de passe du serveur n'est ni au journal, ni dans l'entree ou la ligne de commande de psql, ni dans son environnement, ni dans ce que le serveur a recu."""
        corps = b"".join((r.get("brut") or b"") + (r.get("decompresse") or b"") for r in s_.recus)
        appels = json.dumps(m_.appels_psql(), ensure_ascii=False)
        return MDP_DSB not in m_.journal() and MDP_DSB not in appels and MDP_DSB.encode() not in corps

    def srv_hex(nom_):
        return nom_.encode("utf-8").hex()

    def passe_dsb(libelle, lua, nom_attendu, servers_=None, **kw):
        charger(fx.renommer(FIX, fx.SERVEUR, nom_attendu))
        s_ = serveur()
        m_ = Monde(s_, PG, nom_serveur=nom_attendu, lua_octets=lua, servers=servers_, **kw)
        r_ = m_.lancer()
        c_ = decompresse_dernier(s_)
        appels = m_.appels_psql()
        srv_ok = len(appels) == 1 and ("srv=" + srv_hex(nom_attendu)) in appels[0]["argv"]
        ok_ = (r_.rc == 0 and c_ is not None and c_["layers"][0]["source"]["server"] == nom_attendu and len(c_["layers"][0]["items"]) == 66 and srv_ok and sans_fuite_dsb(m_, s_))
        txt = f"{libelle} : nom lu {c_['layers'][0]['source']['server'] if c_ else None!r}, srv passé à psql {srv_ok}, {len(c_['layers'][0]['items']) if c_ else 0} objets, secret absent {sans_fuite_dsb(m_, s_)} : {ok_}"
        s_.arreter()
        return ok_, txt

    det, ok = [], True
    for lib, octets in (("fixture à l'octet (LF)", DSB_OCTETS), ("fixture en fins de ligne CRLF", DSB_OCTETS.replace(b"\n", b"\r\n"))):
        o, t = passe_dsb(lib, octets, NOM_DSB)
        ok = ok and o
        det.append(t)
    ajoute("calque : serveur DCS, forme DCSServerBot (1.4.2)", "serverSettings.lua tel que DCSServerBot l'écrit (name = \"-- …\" sans crochets, tabulations ; la fixture du lot, à l'octet) : le calque part, server_name passé à psql est le nom lu ; de même en fins de ligne \\r\\n ; le mot de passe du serveur (password = \"…\") n'est ni au journal, ni dans l'entrée ou la ligne de commande de psql, ni dans ce que reçoit le serveur",
           " ; ".join(det), ok)

    # le piege du premier niveau : une sous-table avant la cle de racine, un commentaire, une chaine (guillemets doubles, simples, longue) qui portent name = "Faux"
    piege = (b'cfg = {\n\tcurrent = 4,\n\tadvanced = {\n\t\tname = "Faux",\n\t\t["name"] = "Faux",\n\t},\n\t-- name = "Faux"\n\t--[[ name = "Faux" ]]\n'
             b'\t--[==[ name = "Faux"\n\t]] name = "Faux" ]==]\n\tdescription = "avant name = \\"Faux\\", apres",\n\tnotes = \'name = "Faux"\',\n\tlongue = [[ name = "Faux" ]],\n'
             b'\tpassword = "mot-de-passe-exemple",\n\tname = "-- Serveur Exemple --",\n}\n')
    det, ok = [], True
    o, t = passe_dsb("sous-table, commentaires et chaînes avec name = \"Faux\" avant la racine", piege, NOM_DSB, servers_=[{"dcsname": "Faux"}, {"dcsname": NOM_DSB}])
    ok = ok and o
    det.append(t)
    o, t = passe_dsb("même piège en CRLF", piege.replace(b"\n", b"\r\n"), NOM_DSB, servers_=[{"dcsname": "Faux"}, {"dcsname": NOM_DSB}])
    ok = ok and o
    det.append(t)
    ajoute("calque : serveur DCS, le premier niveau seul (1.4.2)", "une clé name dans une sous-table (advanced = { name = … }), dans un commentaire (-- … et --[[ … ]], --[==[ … ]==]) ou dans une chaîne (\"…\", '…', [[…]]) placés avant la clé de racine ne compte pas : le nom lu est celui de la racine, même si servers porte aussi « Faux »",
           " ; ".join(det), ok)

    # un nom avec \" \\ des accents et --
    nom_dur = 'Serveur "Été" \\ banc -- fin'
    echappe = nom_dur.replace("\\", "\\\\").replace('"', '\\"')
    lua_dur = ('cfg = {\n\tadvanced = {\n\t},\n\tpassword = "mot-de-passe-exemple",\n\tname = "%s",\n\tport = 10304,\n}\n' % echappe).encode("utf-8")
    o, t = passe_dsb("nom avec guillemets, barre inverse, accents et --", lua_dur, nom_dur)
    det_d = [t]
    ajoute("calque : serveur DCS, un nom dur sous la forme DCSServerBot (1.4.2)", "name = \"…\" avec \\\" \\\\ des accents et -- : décodé à l'identique, passé à psql et à la Ready Room tel quel", " ; ".join(det_d), o)

    # sans nom : la forme DCSServerBot sans cle name a la racine, mais une sous-table qui en a une
    sans_nom = b'cfg = {\n\tcurrent = 4,\n\tadvanced = {\n\t\tname = "Faux",\n\t},\n\tpassword = "mot-de-passe-exemple",\n\tport = 10304,\n}\n'
    det, ok = [], True
    for lib, octets in (("sans clé name à la racine (LF)", sans_nom), ("même fichier en CRLF", sans_nom.replace(b"\n", b"\r\n")), ("fichier vide", b""), ("pas de table cfg", b'name = "Faux"\n')):
        charger()
        s_ = serveur()
        m_ = Monde(s_, PG, lua_octets=octets, servers=[{"dcsname": "Faux"}, {"dcsname": fx.SERVEUR}])
        r_ = m_.lancer()
        lc = m_.lignes_calque()
        ok_ = (r_.rc == 0 and not m_.requetes_bg() and not m_.appels_psql() and len(lc) == 1 and "sans nom" in lc[0] and "serveur DCS" in lc[0] and "Faux" not in lc[0]
               and not any(x in lc[0] for x in ("serverSettings", "Config", m_.inst)) and sans_fuite_dsb(m_, s_))
        det.append(f"{lib} : {len(m_.requetes_bg())} requête, psql {len(m_.appels_psql())}, journal « {lc[0] if lc else None} » : {ok_}")
        ok = ok and ok_
        s_.arreter()
    ajoute("calque : serveur DCS, sans nom (1.4.2)", "aucun name au premier niveau de cfg (même si une sous-table en porte un) : rien ne part, le journal dit « sans nom » sans chemin ni contenu, aucun appel à psql, le mot de passe du serveur nulle part",
           " ; ".join(det), ok)

    # ============================================================ B1, B2 : la configuration de Battleground trouvee par son contenu, quel que soit son nom
    MDP_A, MDP_B = "MdpEcarteA-0001", "MdpEcarteB-0002"          # les mots de passe des fichiers ecartes : nulle part, jamais
    URL_BONNE = PG.url()
    URL_A = PG.url(mdp_url=MDP_A, base="base_a")
    URL_B = PG.url(mdp_url=MDP_B, base="base_b")
    MDP_SEPT = ["MdpEcarteN%d-000%d" % (i, i) for i in range(1, 8)]         # sept fichiers en conflit, chacun sa base et son mot de passe
    SERVEUR_AUTRE = "Autre serveur de banc"

    def conf(url, noms=None, **extra):
        d = {"database": url, "servers": [{"dcsname": n, "port": 10308} for n in (noms if noms is not None else (SERVEUR_AUTRE, fx.SERVEUR))]}
        d.update(extra)
        return d

    def gros(url, noms, octets):
        """une configuration valide, completee d'une cle de bourrage jusqu'a `octets` octets exactement"""
        base = json.dumps(conf(url, noms, bourrage=""), ensure_ascii=False)
        return (base[:-2] + "x" * (octets - len(base.encode("utf-8"))) + base[-2:]).encode("utf-8")

    # ---- la lecture seule (sans psql) : le choix, cas par cas, par le harnais
    cas_h = []          # (libelle, ops, controle) ; les dossiers sont crees d'abord

    def dossier_h(fichiers):
        d = tempfile.mkdtemp(prefix="rrcalqueb_")
        TMPS.append(d)
        for nom_f, contenu_f in fichiers.items():
            ecrire(os.path.join(d, nom_f), contenu_f if isinstance(contenu_f, bytes) else json.dumps(contenu_f, ensure_ascii=False).encode("utf-8"))
        return d

    def cas(libelle, fichiers, controle, avec_mdp=True, nom_serveur="", dossier=None):
        cas_h.append((libelle, {"op": "lecture_config", "bg_dossier": dossier if dossier is not None else dossier_h(fichiers), "avec_mdp": avec_mdp, "nom_serveur": nom_serveur}, controle))

    ordinaire = lambda r: r["ok"] and r["code"] == ""
    cas("DCSBattleground.json seul (clés en plus, sslmode)", {"DCSBattleground.json": conf(URL_BONNE + "?sslmode=disable", extra_cle={"a": [1, {"b": None}]}, port_web=8080)},
        lambda r: ordinaire(r) and r["fichier"] == "DCSBattleground.json" and r["compte"] == pg_banc.COMPTE and r["base"] == pg_banc.BASE and r["mdp"] == pg_banc.MDP_COMPTE and r["serveurs"] == [SERVEUR_AUTRE, fx.SERVEUR])
    cas("config.json seul (compatibilité de la 1.4.0)", {"config.json": conf(URL_BONNE)}, lambda r: ordinaire(r) and r["fichier"] == "config.json" and r["mdp"] == pg_banc.MDP_COMPTE)
    cas("sans mot de passe demandé : Mdp vide", {"c.json": conf(URL_BONNE)}, lambda r: ordinaire(r) and r["mdp"] == "" and r["compte"] == pg_banc.COMPTE, avec_mdp=False)
    cas("BOM UTF-8 toléré", {"bom.json": b"\xef\xbb\xbf" + json.dumps(conf(URL_BONNE)).encode("utf-8")}, lambda r: ordinaire(r) and r["fichier"] == "bom.json")
    cas("extension en capitales (.JSON)", {"Conf.JSON": conf(URL_BONNE)}, lambda r: ordinaire(r) and r["fichier"] == "Conf.JSON")
    cas("un .json valide, des fichiers qui n'en sont pas (.json.bak, .txt, .jsonc)", {"a.json.bak": conf(URL_A), "b.txt": conf(URL_B), "c.jsonc": conf(URL_B), "z.json": conf(URL_BONNE)},
        lambda r: ordinaire(r) and r["fichier"] == "z.json")
    cas("un .json invalide, un sans servers, un servers qui n'est pas une liste, une database d'une autre forme, un JSON qui n'est pas un objet, un fichier binaire, et un valide",
        {"a_invalide.json": b"{pas du json", "b_sans_servers.json": {"database": URL_A}, "c_servers_objet.json": {"database": URL_A, "servers": {"dcsname": fx.SERVEUR}},
         "d_mysql.json": {"database": "mysql://u:%s@h/b" % MDP_B, "servers": []}, "e_liste.json": [conf(URL_B)], "f_nul.json": b"null", "g_binaire.json": b"\xff\xfe\x00\x01\x02" * 40,
         "h_database_nombre.json": {"database": 12, "servers": []}, "z_valide.json": conf(URL_BONNE)},
        lambda r: ordinaire(r) and r["fichier"] == "z_valide.json" and r["mdp"] == pg_banc.MDP_COMPTE)
    cas("servers vide (une liste) : valide", {"a.json": {"database": URL_BONNE, "servers": []}}, lambda r: ordinaire(r) and r["serveurs"] == [])
    cas("un fichier d'exactement 1 Mio est ouvert", {"a.json": gros(URL_BONNE, [fx.SERVEUR], 1048576)}, lambda r: ordinaire(r) and r["fichier"] == "a.json")
    cas("un fichier de 1 Mio + 1 octet n'est pas ouvert", {"a.json": gros(URL_BONNE, [fx.SERVEUR], 1048577)}, lambda r: (not r["ok"]) and r["code"] == "aucun")
    cas("un gros fichier valide d'une autre base, et un valide : le gros n'est pas ouvert (sinon : plusieurs)", {"a_gros.json": gros(URL_A, [fx.SERVEUR], 1300000), "b.json": conf(URL_BONNE, [fx.SERVEUR])},
        lambda r: ordinaire(r) and r["fichier"] == "b.json", nom_serveur=fx.SERVEUR)
    cas("aucun .json (un .txt)", {"config.txt": conf(URL_BONNE)}, lambda r: (not r["ok"]) and r["code"] == "aucun" and r["mdp"] == "")
    cas("dossier vide", {}, lambda r: (not r["ok"]) and r["code"] == "aucun")
    cas("un sous-dossier qui contient un .json valide : on ne descend pas", {"sous/config.json": conf(URL_BONNE), "sous/DCSBattleground.json": conf(URL_BONNE)}, lambda r: (not r["ok"]) and r["code"] == "aucun")
    d_rep = dossier_h({"dossier.json/config.json": conf(URL_BONNE)})
    cas("un dossier nommé x.json n'est pas un fichier", None, lambda r: (not r["ok"]) and r["code"] == "aucun", dossier=d_rep)
    cas("dossier absent", None, lambda r: (not r["ok"]) and r["code"] == "dossier", dossier=os.path.join(tempfile.gettempdir(), "rrcalqueb-nulle-part"))
    f_seul = dossier_h({"fichier.txt": b"x"})
    cas("le chemin désigne un fichier, pas un dossier", None, lambda r: (not r["ok"]) and r["code"] == "dossier", dossier=os.path.join(f_seul, "fichier.txt"))
    cas("chemin vide", None, lambda r: (not r["ok"]) and r["code"] == "dossier", dossier="")
    # l'ordre ordinal, les capitales avant les minuscules
    cas("trois fichiers de la même base : le premier dans l'ordre ordinal (B avant a avant b)", {"b.json": conf(URL_BONNE), "B.json": conf(URL_BONNE), "a.json": conf(URL_BONNE)},
        lambda r: ordinaire(r) and r["fichier"] == "B.json")
    # 100 fichiers au plus
    cent = {"f%03d.json" % i: b"{pas du json" for i in range(100)}
    cent_un = dict(cent, **{"g.json": conf(URL_BONNE)})
    quatre_vingt_dix_neuf = {"f%03d.json" % i: b"{pas du json" for i in range(99)}
    quatre_vingt_dix_neuf["f099.json"] = conf(URL_BONNE)
    quatre_vingt_dix_neuf["f100.json"] = conf(URL_A)
    cas("101e fichier : au-delà des 100 premiers, un valide n'est pas vu", cent_un, lambda r: (not r["ok"]) and r["code"] == "aucun")
    cas("100e fichier : un valide est vu (le 101e, d'une autre base, ne compte pas)", quatre_vingt_dix_neuf, lambda r: ordinaire(r) and r["fichier"] == "f099.json")
    # le choix : le nom du serveur DCS
    cas("deux valides, bases différentes, un seul nomme le serveur : celui-là (même s'il est second)", {"a.json": conf(URL_A, [SERVEUR_AUTRE]), "b.json": conf(URL_BONNE, [fx.SERVEUR])},
        lambda r: ordinaire(r) and r["fichier"] == "b.json" and r["mdp"] == pg_banc.MDP_COMPTE, nom_serveur=fx.SERVEUR)
    cas("deux valides, bases différentes, un seul nomme le serveur : celui-là (premier)", {"a.json": conf(URL_BONNE, [fx.SERVEUR]), "b.json": conf(URL_A, [SERVEUR_AUTRE])},
        lambda r: ordinaire(r) and r["fichier"] == "a.json", nom_serveur=fx.SERVEUR)
    cas("la casse du nom du serveur compte (à l'octet)", {"a.json": conf(URL_A, [fx.SERVEUR.upper()]), "b.json": conf(URL_BONNE, [fx.SERVEUR])}, lambda r: ordinaire(r) and r["fichier"] == "b.json", nom_serveur=fx.SERVEUR)
    cas("deux valides, même base : le premier dans l'ordre", {"b.json": conf(URL_BONNE, [fx.SERVEUR]), "a.json": conf(URL_BONNE, [SERVEUR_AUTRE, fx.SERVEUR])},
        lambda r: ordinaire(r) and r["fichier"] == "a.json", nom_serveur=fx.SERVEUR)
    cas("deux valides, même base, aucun ne nomme le serveur : le premier dans l'ordre", {"b.json": conf(URL_BONNE, ["X"]), "a.json": conf(URL_BONNE + "?sslmode=disable", ["Y"])},
        lambda r: ordinaire(r) and r["fichier"] == "a.json", nom_serveur=fx.SERVEUR)
    cas("deux valides, même base, nom du serveur inconnu : le premier dans l'ordre", {"b.json": conf(URL_BONNE), "a.json": conf(URL_BONNE)}, lambda r: ordinaire(r) and r["fichier"] == "a.json", nom_serveur="")
    cas("deux valides, bases différentes, aucun ne nomme le serveur : plusieurs", {"a.json": conf(URL_A, ["X"]), "b.json": conf(URL_B, ["Y"])},
        lambda r: (not r["ok"]) and r["code"] == "plusieurs" and r["fichiers"] == ["a.json", "b.json"] and r["mdp"] == "" and r["compte"] == "" and r["base"] == "", nom_serveur=fx.SERVEUR)
    cas("deux valides, bases différentes, nom du serveur inconnu : plusieurs", {"a.json": conf(URL_A), "b.json": conf(URL_B)},
        lambda r: (not r["ok"]) and r["code"] == "plusieurs" and r["fichiers"] == ["a.json", "b.json"], nom_serveur="")
    cas("deux valides, bases différentes, les deux nomment le serveur : plusieurs", {"a.json": conf(URL_A, [fx.SERVEUR]), "b.json": conf(URL_B, [fx.SERVEUR])},
        lambda r: (not r["ok"]) and r["code"] == "plusieurs" and r["fichiers"] == ["a.json", "b.json"], nom_serveur=fx.SERVEUR)
    cas("la même base à un mot de passe près : bases différentes", {"a.json": conf(PG.url(mdp_url=MDP_A)), "b.json": conf(PG.url(mdp_url=MDP_B))},
        lambda r: (not r["ok"]) and r["code"] == "plusieurs", nom_serveur=fx.SERVEUR)
    cas("trois valides : seuls les deux qui nomment le serveur restent en cause", {"a.json": conf(URL_A, ["X"]), "b.json": conf(URL_B, [fx.SERVEUR]), "c.json": conf(PG.url(base="base_c"), [fx.SERVEUR])},
        lambda r: (not r["ok"]) and r["code"] == "plusieurs" and r["fichiers"] == ["b.json", "c.json"], nom_serveur=fx.SERVEUR)
    cas("trois valides : les deux qui nomment le serveur ont la même base : le premier des deux", {"a.json": conf(URL_A, ["X"]), "b.json": conf(URL_BONNE, [fx.SERVEUR]), "c.json": conf(URL_BONNE, [fx.SERVEUR])},
        lambda r: ordinaire(r) and r["fichier"] == "b.json", nom_serveur=fx.SERVEUR)
    sept_h = {"f%d.json" % i: conf(PG.url(mdp_url=MDP_SEPT[i - 1], base="base_%d" % i), ["X"]) for i in range(1, 8)}
    cas("sept valides de bases différentes, aucun ne nomme le serveur : plusieurs, et la liste complète des noms reste au résultat", sept_h,
        lambda r: (not r["ok"]) and r["code"] == "plusieurs" and r["fichiers"] == ["f%d.json" % i for i in range(1, 8)] and r["mdp"] == "", nom_serveur=fx.SERVEUR)
    sorties_h, _ = harnais([c[1] for c in cas_h], timeout=300)
    pas_ok = [(c[0], s_) for c, s_ in zip(cas_h, sorties_h) if not c[2](s_)]
    fuite_h = [c[0] for c, s_ in zip(cas_h, sorties_h) if any(m_ in json.dumps(s_) for m_ in [MDP_A, MDP_B] + MDP_SEPT)]
    ajoute("calque : la configuration trouvée par son contenu (B1, B2)", "dans le dossier de Battleground, sans descendre dans les sous-dossiers : les fichiers dont le nom finit par .json (casse ignorée), dans l'ordre ordinal, 100 au plus, un fichier de plus de 1 Mio n'est pas ouvert, un BOM est toléré ; est valide un objet JSON dont database est une adresse postgres lisible et dont servers est une liste, tout le reste est écarté sans bruit ; aucun valide : « aucun » ; dossier absent, vide de chemin ou qui est un fichier : « dossier » ; un seul valide : lui ; plusieurs : ceux dont servers[].dcsname contient le nom du serveur DCS (à l'octet) s'il en reste, sinon tous ; puis le premier dans l'ordre si tous donnent la même base (compte, hôte, port, base, mot de passe), sinon « plusieurs » avec les noms en cause, sans compte ni mot de passe ; DCSBattleground.json seul et config.json seul se lisent",
           f"{len(cas_h)} cas ; écarts : {[x[0] for x in pas_ok] or 'aucun'} ; mot de passe d'un fichier écarté dans un résultat : {fuite_h or 'nulle part'}", not pas_ok and not fuite_h)

    # ---- de bout en bout : une vraie passe de l'envoi, une vraie base, un faux serveur de la Ready Room
    def ou_sont_les_mots_de_passe(m_, r_, mots):
        """les endroits ou l'un des mots de passe `mots` se retrouve : sortie, journal, ligne de commande et entree de psql, tout fichier ecrit pendant la passe"""
        trouves = []
        ap = m_.appels_psql()
        for ou, texte in (("sortie", r_.sortie), ("journal", m_.journal()), ("ligne de commande de psql", " ".join(" ".join(a["argv"]) for a in ap)), ("entrée de psql", " ".join(a.get("entree", "") for a in ap))):
            trouves += [f"{ou}:{mot[:8]}" for mot in mots if mot and mot in texte]
        return trouves

    def passe_bg(fichiers, **kw):
        charger()
        s_ = serveur()
        m_ = Monde(s_, PG, fichiers_bg=fichiers, **kw)
        avant_bg = {n: lire(os.path.join(m_.bg, n)) for n in os.listdir(m_.bg) if os.path.isfile(os.path.join(m_.bg, n))}
        inst_avant = instantane(m_.bg)
        r_ = m_.lancer()
        intacts = instantane(m_.bg) == inst_avant and all(lire(os.path.join(m_.bg, n)) == c for n, c in avant_bg.items())
        mots = MDP_SEPT + [MDP_A, MDP_B, MDP_A.replace("-", "%2D"), pg_banc.MDP_COMPTE, pg_banc.MDP_COMPTE_URL, "MdpBanc"]
        fuite = ou_sont_les_mots_de_passe(m_, r_, mots)
        ap = m_.appels_psql()
        pgpw = [a["pg"].get("PGPASSWORD") for a in ap]
        envoye = len(m_.requetes_bg()) == 1 and m_.requetes_bg()[0]["code"] == 201
        n_items = len(decompresse_dernier(s_)["layers"][0]["items"]) if m_.requetes_bg() else None
        res_ = {"m": m_, "r": r_, "envoye": envoye, "items": n_items, "intacts": intacts, "fuite": fuite, "pgpw": pgpw, "lc": m_.lignes_calque(), "appels": len(ap),
                "marque": m_.marqueurs() == [m_.nom_rrlog + ".envoye"], "bg_reqs": len(m_.requetes_bg())}
        s_.arreter()
        return res_

    det_bg, ok_bg = [], True
    # une porte par cas du cadrage ; chacune joue une vraie passe
    cas_bg = [
        ("DCSBattleground.json seul (sslmode, clés en plus)", {"DCSBattleground.json": conf(URL_BONNE + "?sslmode=disable", servers_en_plus=[1, 2], web={"port": 8080})}, "lu"),
        ("config.json seul", {"config.json": conf(URL_BONNE)}, "lu"),
        ("un .json invalide, un sans servers, un de plus de 1 Mio (valide, autre base, nomme le serveur), un .json.bak, et un valide",
         {"a_invalide.json": b"{pas du json", "b_sans_servers.json": {"database": URL_A}, "c_gros.json": gros(URL_A, [fx.SERVEUR], 1300000), "d.json.bak": conf(URL_B, [fx.SERVEUR]), "e_valide.json": conf(URL_BONNE)}, "lu"),
        ("deux valides, bases différentes, seul le second nomme le serveur DCS", {"a_autre.json": conf(URL_A, [SERVEUR_AUTRE]), "b_ce_serveur.json": conf(URL_BONNE, [fx.SERVEUR])}, "lu"),
        ("deux valides, bases différentes, seul le premier nomme le serveur DCS", {"a_ce_serveur.json": conf(URL_BONNE, [fx.SERVEUR]), "b_autre.json": conf(URL_B, [SERVEUR_AUTRE])}, "lu"),
        ("deux valides, même base", {"a.json": conf(URL_BONNE, [fx.SERVEUR]), "b.json": conf(URL_BONNE + "?sslmode=disable", [SERVEUR_AUTRE, fx.SERVEUR])}, "lu"),
    ]
    for lib, fichiers, attendu in cas_bg:
        x = passe_bg(fichiers)
        ok_ = (x["r"].rc == 0 and x["envoye"] and x["items"] == 66 and x["intacts"] and x["marque"] and x["pgpw"] == [pg_banc.MDP_COMPTE] and not x["fuite"] and x["appels"] == 1
               and len(x["lc"]) == 1 and x["lc"][0].startswith("envoye 201 : 66 objets"))
        ok_bg = ok_bg and ok_
        det_bg.append(f"{lib} : {'OK' if ok_ else 'ECART'} (envoyé {x['envoye']}, {x['items']} objets, dossier intact {x['intacts']}, psql {x['appels']} fois, mots de passe retrouvés dans {x['fuite'] or 'nulle part'}, journal {x['lc']})")
    ajoute("calque : la configuration d'un autre nom, de bout en bout (B1, B2)", "une vraie passe de l'envoi contre la base du banc : DCSBattleground.json seul (avec sslmode et des clés en plus) est lu et le calque part (66 objets, 201) ; config.json seul de même ; au milieu d'un .json invalide, d'un .json sans servers, d'un .json de plus de 1 Mio et d'un .json.bak, le seul valide est lu ; deux valides de bases différentes dont un seul nomme le serveur DCS (second ou premier) : celui-là ; deux valides de même base : le calque part ; le fichier de Battleground n'est ni renommé ni modifié (le dossier est identique avant et après) ; psql n'est lancé qu'une fois, avec dans son environnement le seul mot de passe du fichier choisi",
           " ; ".join(det_bg), ok_bg)

    # plusieurs, aucun, dossier : rien ne part, aucun psql
    det_rien, ok_rien = [], True
    cas_rien = [
        ("deux valides, bases différentes, aucun ne nomme le serveur DCS", {"a_base.json": conf(URL_A, ["X"]), "b_base.json": conf(URL_B, ["Y"])}, r"plusieurs configurations de Battleground pour des bases differentes : a_base\.json, b_base\.json : rien ne part"),
        ("deux valides, bases différentes, les deux nomment le serveur DCS", {"a_base.json": conf(URL_A, [fx.SERVEUR]), "b_base.json": conf(URL_B, [fx.SERVEUR])}, r"a_base\.json, b_base\.json : rien ne part"),
        ("sept valides de bases différentes, aucune ne nomme le serveur DCS : cinq noms puis « et 2 autres »", {"f%d.json" % i: conf(PG.url(mdp_url=MDP_SEPT[i - 1], base="base_%d" % i), ["X"]) for i in range(1, 8)},
         r"bases differentes : f1\.json, f2\.json, f3\.json, f4\.json, f5\.json et 2 autres : rien ne part$"),
        ("aucun .json", {"config.txt": conf(URL_BONNE), "notes.md": b"x"}, r"aucune configuration de Battleground dans ce dossier \(un fichier \.json avec database et servers\) : rien ne part"),
        ("un sous-dossier qui contient un .json valide", {"sous/DCSBattleground.json": conf(URL_BONNE), "sous/config.json": conf(URL_BONNE)}, r"aucune configuration de Battleground"),
        ("que des .json hors forme", {"a.json": b"{pas du json", "b.json": {"servers": []}, "c.json": {"database": URL_BONNE}}, r"aucune configuration de Battleground"),
    ]
    for lib, fichiers, motif in cas_rien:
        x = passe_bg(fichiers)
        ok_ = (x["r"].rc == 0 and not x["envoye"] and x["bg_reqs"] == 0 and x["appels"] == 0 and x["marque"] and x["intacts"] and not x["fuite"] and len(x["lc"]) == 1 and re.search(motif, x["lc"][0]) is not None
               and not ("f6.json" in x["lc"][0] or "f7.json" in x["lc"][0]))
        ok_rien = ok_rien and ok_
        det_rien.append(f"{lib} : {'OK' if ok_ else 'ECART'} (« {x['lc'][0][:110] if x['lc'] else None} », psql {x['appels']} fois, requêtes {x['bg_reqs']}, mots de passe retrouvés dans {x['fuite'] or 'nulle part'})")
    ajoute("calque : plusieurs, aucune, ou un dossier sans configuration (B2, B4)", "deux valides de bases différentes sans moyen de choisir (aucun ne nomme le serveur DCS, ou les deux le nomment) : rien ne part, aucun appel à psql, une ligne « calque » qui dit « plusieurs configurations de Battleground pour des bases differentes » et nomme les deux fichiers (leurs noms seuls) ; aucun .json, un .json qui n'est que dans un sous-dossier, ou que des .json hors forme : « aucune configuration de Battleground dans ce dossier » ; dans chaque cas le .rrlog part, le dossier de Battleground est intact et aucun mot de passe, choisi ou écarté, n'est ni dans la sortie ni dans le journal",
           " ; ".join(det_rien), ok_rien)

    # l'adresse de la base : l'encodage pourcent, le port par défaut
    sorties, _ = harnais([{"op": "adresse_base", "adresse": "postgres://u%40x:p%2Fw%3A%25%21@db.exemple.invalid/ma_base"},
                          {"op": "adresse_base", "adresse": "postgresql://u:p@[::1]:6543/b"},
                          {"op": "adresse_base", "adresse": "postgres://u@h/b"},
                          {"op": "adresse_base", "adresse": "mysql://u:p@h/b"},
                          {"op": "adresse_base", "adresse": "postgres://u:p@h:99999/b"},
                          {"op": "adresse_base", "adresse": "postgres://u:p@h/x=y"},
                          {"op": "adresse_base", "adresse": "postgres://u:p@h/-c"},
                          {"op": "adresse_base", "adresse": "postgres://u:p@h/"},
                          {"op": "adresse_base", "adresse": "postgres://u:p@h/ma%20base"}])
    a1, a2, a3 = sorties[0], sorties[1], sorties[2]
    ok = (a1 == {"compte": "u@x", "mdp": "p/w:%!", "hote": "db.exemple.invalid", "port": 5432, "base": "ma_base"} and a2["hote"] == "::1" and a2["port"] == 6543 and a3 is not None and a3["mdp"] == ""
          and all(x is None for x in sorties[3:]))
    ajoute("calque : adresse de la base (B2)", "postgres://<compte>:<mot de passe>@<hôte>:<port>/<base> : éléments décodés de l'encodage pourcent, port 5432 par défaut, hôte entre crochets (IPv6) ; une adresse d'une autre forme (mysql, port hors limite, base « a=b » qui serait prise pour une chaîne de connexion, base « -c », base vide, base avec une espace) : refusée",
           f"{a1} ; {a2} ; sans mot de passe : {a3} ; refusées : {[x is None for x in sorties[3:]]}", ok)

    # ============================================================ B3 : psql au registre, psql qui ne rend pas la main, sortie de plus de 2 Mio
    sorties, _ = harnais([
        {"op": "registre", "installations": [{"Nom": "postgresql-x64-14", "Base": "/tmp/rrcalque_reg/14", "Version": "14.9"}, {"Nom": "postgresql-x64-16", "Base": "/tmp/rrcalque_reg/16", "Version": "16.4"},
                                             {"Nom": "postgresql-x64-9.6", "Base": "/tmp/rrcalque_reg/9", "Version": ""}]},
        {"op": "registre", "installations": [], "configure": ""},
        {"op": "registre", "installations": [{"Nom": "postgresql-x64-16", "Base": "/tmp/rrcalque_reg/16", "Version": "16.4"}], "configure": "/tmp/rrcalque_reg/perso/psql.exe"}])
    for v in ("14", "16", "9", "perso"):
        pass
    for chemin in ("/tmp/rrcalque_reg/14/bin/psql.exe", "/tmp/rrcalque_reg/16/bin/psql.exe", "/tmp/rrcalque_reg/9/bin/psql.exe", "/tmp/rrcalque_reg/perso/psql.exe"):
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        open(chemin, "w").close()
    sorties, _ = harnais([
        {"op": "registre", "installations": [{"Nom": "postgresql-x64-14", "Base": "/tmp/rrcalque_reg/14", "Version": "14.9"}, {"Nom": "postgresql-x64-16", "Base": "/tmp/rrcalque_reg/16", "Version": "16.4"},
                                             {"Nom": "postgresql-x64-9.6", "Base": "/tmp/rrcalque_reg/9", "Version": ""}]},
        {"op": "registre", "installations": [{"Nom": "postgresql-x64-16", "Base": "/tmp/rrcalque_reg/absent", "Version": "16.4"}]},
        {"op": "registre", "installations": [{"Nom": "postgresql-x64-16", "Base": "/tmp/rrcalque_reg/16", "Version": "16.4"}], "configure": "/tmp/rrcalque_reg/perso/psql.exe"},
        {"op": "registre", "installations": [{"Nom": "postgresql-x64-16", "Base": "/tmp/rrcalque_reg/16", "Version": "16.4"}], "configure": "/tmp/rrcalque_reg/perso/absent.exe"},
        {"op": "registre", "installations": [{"Nom": "postgresql-x64-9", "Base": "/tmp/rrcalque_reg/9", "Version": ""}, {"Nom": "postgresql-x64-14", "Base": "/tmp/rrcalque_reg/14", "Version": ""}]}])
    shutil.rmtree("/tmp/rrcalque_reg", ignore_errors=True)
    ok = (sorties[0] == "/tmp/rrcalque_reg/16/bin/psql.exe" and sorties[1] in ("", None) and sorties[2] == "/tmp/rrcalque_reg/perso/psql.exe" and sorties[3] in ("", None)
          and sorties[4] == "/tmp/rrcalque_reg/14/bin/psql.exe")
    ajoute("calque : psql au registre (B3)", "psql : bg_psql s'il désigne un fichier ; sinon le registre (HKLM\\SOFTWARE\\PostgreSQL\\Installations, « Base Directory », bin\\psql.exe), l'installation de la version la plus haute (la valeur Version, à défaut le nombre du nom) ; introuvable : vide (le registre de Linux n'en dit rien : « psql introuvable »)",
           f"trois installations (14.9, 16.4, 9.6) : {sorties[0]} ; base absente : {sorties[1]!r} ; bg_psql posé : {sorties[2]} ; bg_psql vers un fichier absent : {sorties[3]!r} ; versions par le nom : {sorties[4]}", ok)

    # psql qui ne rend pas la main : arrete a 30 s
    charger()
    s = serveur()
    m = Monde(s, PG, psql="faux", avec_maj=True)
    s.regler_version(json={"version": None, "sha256": None})
    m.mode_psql("muet")
    r = m.lancer()
    pids = [a["pid"] for a in m.appels_psql()]
    vivants = [p for p in pids if os.path.exists("/proc/%d" % p) and open("/proc/%d/stat" % p).read().split()[2] not in ("Z", "X")]
    ok = (r.rc == 0 and 28 <= r.duree <= 75 and not m.requetes_bg() and len(m.lignes_calque()) == 1 and "ne rend pas la main" in m.lignes_calque()[0] and not vivants
          and m.marqueurs() == [m.nom_rrlog + ".envoye"] and len(s.requetes("GET", "/api/agent/version")) == 1)
    ajoute("calque : psql muet (B3)", "un psql qui ne rend pas la main : arrêté à 30 s (le processus n'existe plus), une ligne au journal, rien n'est envoyé, les .rrlog et la mise à jour passent",
           f"durée de la passe {r.duree:.1f} s ; journal « {m.lignes_calque()[0] if m.lignes_calque() else None} » ; processus de psql encore vivants : {vivants or 'aucun'}", ok)
    s.arreter()
    # sortie de plus de 2 Mio
    s = serveur()
    m = Monde(s, PG, psql="faux")
    m.mode_psql("gros")
    r = m.lancer()
    ok = r.rc == 0 and not m.requetes_bg() and len(m.lignes_calque()) == 1 and "2 Mio" in m.lignes_calque()[0] and r.duree < 60
    ajoute("calque : sortie de plus de 2 Mio (B3)", "une sortie de psql de plus de 2 Mio (limite de ConvertFrom-Json sous 5.1) : rien ne part, une ligne au journal, le processus est arrêté", f"durée {r.duree:.1f} s ; journal « {m.lignes_calque()[0] if m.lignes_calque() else None} »", ok)
    s.arreter()
    # psql qui sort en erreur (le texte de l'erreur : une ligne de 200 caracteres au plus, sans le mot de passe)
    s = serveur()
    m = Monde(s, PG, psql="faux")
    m.mode_psql("erreur", texte='psql: error: connection to server at "127.0.0.1", port 5432 failed: FATAL: password authentication failed for user "rrbanc" ' + pg_banc.MDP_COMPTE + " " + "x" * 400)
    r = m.lancer()
    lc = m.lignes_calque()
    ok = r.rc == 0 and len(lc) == 1 and "MdpBanc" not in m.journal() and "MdpBanc" not in r.sortie and len(lc[0]) < 330
    ajoute("calque : erreur de psql (B3)", "la première ligne de l'erreur de psql (200 caractères au plus) au journal ; un mot de passe qui s'y glisserait est masqué", f"journal « {lc[0][:150] if lc else None}… » ({len(lc[0]) if lc else 0} caractères) ; mot de passe au journal : {'MdpBanc' in m.journal()}", ok)
    s.arreter()

    # ============================================================ B4 : trop d'objets, trop de JSON
    def plus_de_dessins(n, note=None):
        desc = ", 'description', jsonb_build_array(repeat('m', %d))" % note if note else ""
        PG.sql("INSERT INTO bg_geometry2 (id, server_name, data, time) SELECT 100000 + g, '%s', jsonb_build_object('title', 't' || g, 'author', jsonb_build_object('name', 'a'), "
               "'fields', jsonb_build_object('side', 'blue', 'type', 'markpoint', 'posPoint', jsonb_build_array(35.0, 36.0), 'hidden', false%s)), '2026-12-15 20:00:00' "
               "FROM generate_series(1, %d) g" % (fx.SERVEUR.replace("'", "''"), desc, n))

    n_base = len(ref.attendu(FIX, fx.SERVEUR, "blue")[0])
    charger()
    plus_de_dessins(2000 - n_base)            # exactement 2 000 objets : le calque part
    s = serveur()
    m = Monde(s, PG)
    r = m.lancer()
    n_part = len(decompresse_dernier(s)["layers"][0]["items"]) if m.requetes_bg() else None
    s.vider()
    PG.sql("INSERT INTO bg_geometry2 (id, server_name, data, time) VALUES (900000, '%s', '{\"title\": \"un de trop\", \"fields\": {\"side\": \"blue\", \"type\": \"markpoint\", \"posPoint\": [35.0, 36.0]}}', '2026-12-15 20:00:00')" % fx.SERVEUR)
    r2 = m.lancer()
    lc2 = m.lignes_calque()
    ok = r.rc == 0 and r2.rc == 0 and n_part == 2000 and not m.requetes_bg() and any("plus de 2000 objets" in x for x in lc2)
    ajoute("calque : 2 001 objets (B4)", "plus de 2 000 objets : rien ne part (c'est un signe d'erreur), une ligne au journal ; à 2 000, le calque part",
           f"à 2 000 objets : {n_part} objets envoyés ; à 2 001 : {len(m.requetes_bg())} requête, journal « {lc2[-1][:70] if lc2 else None} »", ok)
    s.arreter()
    charger()
    plus_de_dessins(1300, 900)
    s = serveur()
    m = Monde(s, PG)
    r = m.lancer()
    lc = m.lignes_calque()
    ok = r.rc == 0 and not m.requetes_bg() and len(lc) == 1 and "1 Mio" in lc[0]
    ajoute("calque : 1 Mio de JSON (B4)", "plus de 1 Mio de JSON (1 300 objets de 900 caractères de note) : rien ne part, une ligne au journal", f"{len(m.requetes_bg())} requête ; journal « {lc[0][:90] if lc else None} »", ok)
    s.arreter()

    # ============================================================ B7 : le journal ne porte ni dessin, ni pseudo, ni adresse de la base
    charger()
    s = serveur()
    m = Monde(s, PG, avec_maj=True)
    s.regler_version(json={"version": None, "sha256": None})
    r = m.lancer()
    s.regler_calque(statut=500)
    r2 = m.lancer()
    s.regler_calque(statut=None)
    PG.sql("ALTER TABLE bg_task RENAME TO bg_task_absente")
    r3 = m.lancer()
    PG.sql("ALTER TABLE bg_task_absente RENAME TO bg_task")
    j = m.journal() + r.sortie + r2.sortie + r3.sortie
    interdits = ["Pilote", "SA-6", "Site SAM", "Zone d'engagement", "postgres://", pg_banc.COMPTE + ":", "@127.0.0.1", "MdpBanc", fx.MARQUE_USER, JETON, "cdn.exemple.invalid"]
    trouves = [x for x in interdits if x in j]
    lc = [x[3] for x in m.lignes_journal() if x[2] == "calque"]
    ok = not trouves and len(lc) >= 3 and all(x[1] == "periodique" for x in m.lignes_journal() if x[2] == "calque")
    ajoute("calque : journal (B7)", "le journal de l'envoi : une ligne par fait, fichier « calque » ; jamais le mot de passe, l'adresse database, le contenu d'un dessin, un pseudo ni le jeton (sur trois passages : réussi, 500, table absente)",
           f"{len(lc)} lignes « calque » : {[x[:50] for x in lc]} ; mots interdits retrouvés : {trouves or 'aucun'}", ok)
    s.arreter()

    # ============================================================ A2 : le module à part
    for etiq, texte_module, avec in (("module absent", None, False), ("module qui ne se charge pas", b"function Casse { ( \n", True)):
        charger()
        s = serveur()
        m = Monde(s, PG, avec_module=avec, module_texte=texte_module)
        r = m.lancer()
        lc = m.lignes_calque()
        det_ = (etiq, r.rc == 0 and m.marqueurs() == [m.nom_rrlog + ".envoye"] and not m.requetes_bg() and len(lc) == 1 and "calque indisponible" in lc[0], lc)
        if etiq == "module absent":
            det1 = det_
        else:
            det2 = det_
        s.arreter()
    # calque eteint et module casse : pas une ligne de plus
    s = serveur()
    m = Monde(s, PG, actif=False, avec_module=True, module_texte=b"function Casse { ( \n")
    r = m.lancer()
    det3 = ("éteint et module cassé", r.rc == 0 and not m.lignes_calque() and m.marqueurs() == [m.nom_rrlog + ".envoye"], m.lignes_calque())
    s.arreter()
    t_envoi = lire(SCRIPT).decode("utf-8")
    t_mod = lire(MODULE).decode("utf-8")
    ok = det1[1] and det2[1] and det3[1] and t_envoi.count(".SendAsync(") == 1 and t_mod.count(".SendAsync(") == 1
    ajoute("calque : module à part (A2)", "le calque vit dans envoi\\readyroom_calque.ps1, chargé par l'envoi comme readyroom_maj.ps1 : son absence ou son échec de chargement = une ligne au journal (calque actif seulement), l'envoi continue ; readyroom_envoi.ps1 garde un seul .SendAsync( ; le module porte le sien",
           f"module absent : {det1[1]} « {det1[2][0][:70] if det1[2] else None} » ; module qui ne se charge pas : {det2[1]} ; éteint et module cassé : {det3[1]} (aucune ligne) ; .SendAsync( : envoi {t_envoi.count('.SendAsync(')}, module {t_mod.count('.SendAsync(')}", ok)

    # ============================================================ la configuration : les valeurs hors forme ne refusent jamais
    det, ok = [], True
    for lib, kw in (("bg_actif en texte", {"bg_actif": "true"}), ("bg_actif nombre", {"bg_actif": 1}), ("bg_dossier nombre", {"bg_dossier": 12}), ("bg_dossier relatif", {"bg_dossier": "bg"}),
                    ("bg_coalition nombre", {"bg_coalition": 3}), ("bg_coalition vide", {"bg_coalition": ""}), ("bg_psql relatif", {"bg_psql": "psql.exe"}), ("bg_psql objet", {"bg_psql": {"a": 1}})):
        s = serveur()
        m = Monde(s, PG, cfg=kw)
        r = m.lancer()
        ok_ = r.rc == 0 and m.marqueurs() == [m.nom_rrlog + ".envoye"] and "configuration refusee" not in m.journal() and len(m.requetes_bg()) == 0
        ok = ok and ok_
        det.append(f"{lib} : rc {r.rc}{'' if ok_ else ' ECART'}")
        s.arreter()
    ajoute("calque : valeurs hors forme (A4)", "une valeur hors forme d'une clé bg_* donne le défaut (calque éteint ou rien qui parte), jamais un refus de la configuration : code de sortie 0, les .rrlog partent, rien n'est envoyé au calque",
           " ; ".join(det), ok)

    # ============================================================ 1.5.0 : les images des dessins (C, D, E)
    CS = "$CURRENT_SERV/files/"
    HTTPS = "https://cdn.exemple.invalid/recon/x.png"
    SECRETS = []                 # (journal + sortie de chaque passe d'images, ce qui n'y doit jamais figurer)
    TYPES = {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
    ENTETES = {"png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "jpeg": b"\xff\xd8\xff\xe0\x00\x10JFIF\x00", "gif": b"GIF89a\x01\x00\x01\x00", "webp": b"RIFF\x24\x00\x00\x00WEBPVP8 "}

    def img(genre, graine, taille=None):
        """Quelques octets d'en-tete valides, puis une graine qui rend l'image unique (jamais une image reelle)."""
        o = ENTETES[genre] + ("graine-%s" % graine).encode()
        return o + b"\x00" * (taille - len(o)) if taille else o

    def ligne_img(i, typ, shots):
        if typ == "quest":
            return ("m", (i, fx.SERVEUR, {"title": "Mission image %d" % i, "author": {"name": "Pilote 10", "icon_url": "https://cdn.exemple.invalid/avatars/%d.png" % i},
                                          "fields": fx._fields("blue", "quest", posPoint=[34.2, 36.2], status="Open", screenshot=shots)}, "2026-12-12 20:31:00+01"))
        kw = {"markpoint": dict(posPoint=[35.41, 36.12]), "recon": dict(posPoint=[35.0, 36.0]), "zone": dict(points=[[35.30, 35.95], [35.36, 36.20], [35.22, 36.28]]),
              "waypoints": dict(points=[[35.05, 35.70], [35.18, 35.84]], pointNames=["A", "B"]), "line": dict(points=[[35.6, 35.9], [35.5, 36.0]]),
              "border": dict(points=[[35.8, 36.5], [35.4, 36.55]]), "circle": dict(center=[35.48, 36.30], radius=35000.0)}[typ]
        return ("g", fx.row(i, "blue", typ, "Dessin image %d" % i, "Pilote 1", "2026-12-12 20:%02d:00" % (i % 60), screenshot=shots, **kw))

    def fixture_avec(lignes):
        f = {"geometrie": list(FIX["geometrie"]), "missions": list(FIX["missions"]), "taches": FIX["taches"], "user_rltn": FIX["user_rltn"]}
        for genre, row in lignes:
            f["geometrie" if genre == "g" else "missions"].append(row)
        return f

    def passe_img(lignes, fichiers, manquantes="toutes", statuts=None, imgs=None, calque=None, nom_serveur=None, **kw):
        """Une passe de l'envoi sur le monde complet (la fixture + ces dessins), les fichiers (nom -> octets) dans le dossier des images ; rend (serveur, monde, resultat, fixture)."""
        f2 = fixture_avec(lignes)
        charger(f2)
        s_ = serveur()
        s_.regler_calque(manquantes=manquantes, **(calque or {}))
        s_.regler_images(**({"statuts": list(statuts)} if statuts else {}), **(imgs or {}))
        m_ = Monde(s_, PG, **kw)
        shutil.copy(os.path.join(RACINE, "maj.json"), m_.paquet)         # la version de l'agent (maj.json) part dans les en-têtes ; sans le module de mise à jour, rien d'autre ne s'en sert
        for nom_f, oct_ in (fichiers or {}).items():
            m_.poser_image(nom_f, oct_)
        r_ = m_.lancer()
        SECRETS.append((m_.journal() + r_.sortie, m_, list((fichiers or {}).keys())))
        return s_, m_, r_, f2

    def carte(fichiers, noms):
        """nom -> (sha256, type) des images valides, comme la reference les attend."""
        return {n: (sha(fichiers[n]), TYPES[g]) for n, g in noms.items()}

    def items_de(s_):
        c = decompresse_dernier(s_)
        return c["layers"][0]["items"] if c else []

    def ign_hdr(s_):
        r_ = s_.requetes("POST", ROUTE_BG)
        return r_[-1]["entetes"].get("X-RR-Calque-Images-Ignorees") if r_ else None

    # ---- C1, C2, C3 : tous les types de dessin, les quatre formats reconnus aux premiers octets, les liens
    F = {"un.png": img("png", "un"), "deux.jpg": img("jpeg", "deux"), "trois.png": img("jpeg", "trois"), "quatre.webp": img("webp", "quatre"), "cinq.gif": img("gif", "cinq"), "six.bin": img("png", "six")}
    GENRES = {"un.png": "png", "deux.jpg": "jpeg", "trois.png": "jpeg", "quatre.webp": "webp", "cinq.gif": "gif", "six.bin": "png"}
    L = [ligne_img(2101, "markpoint", [CS + "un.png"]), ligne_img(2102, "zone", [CS + "trois.png"]), ligne_img(2103, "quest", [CS + "quatre.webp"]),
         ligne_img(2104, "recon", [CS + "cinq.gif", HTTPS, CS + "deux.jpg"]), ligne_img(2105, "circle", [CS + "un.png"]),
         ligne_img(2106, "line", [CS + "deux.jpg", "\x01" + CS + "cinq.gif", "http://cdn.exemple.invalid/h.png"]),
         ligne_img(2107, "border", ["ftp://cdn.exemple.invalid/z", "$CURRENT_SERV/other/un.png", 12, None, HTTPS]), ligne_img(2108, "waypoints", [CS + "six.bin"]),
         ligne_img(2109, "markpoint", "pas un tableau"), ligne_img(2110, "recon", [])]
    s, m, r, f2 = passe_img(L, F)
    att, ign = ref.attendu(f2, fx.SERVEUR, "blue", carte(F, GENRES))
    items = items_de(s)
    ok_c, ecarts, _ = comparer(items, att)
    par_id = {i["id"]: i for i in items}
    nb = lambda i: len(par_id[i].get("images", []))
    tr = {i["id"]: i for i in items}
    ok_ = (r.rc == 0 and ok_c and [nb(f"bg-{k}") for k in (2101, 2102, 2103, 2105, 2108)] == [1] * 5 and nb("bg-2104") == 2 and len(par_id["bg-2104"]["links"]) == 1
           and par_id["bg-2106"]["images"][0]["sha256"] == sha(F["deux.jpg"]) and len(par_id["bg-2106"]["images"]) == 2 and "links" not in par_id["bg-2108"] and par_id["bg-2107"]["links"] == [HTTPS]
           and par_id["bg-2110"]["links"] == [] and "images" not in par_id["bg-2110"] and "images" not in par_id["bg-2109"] and "links" not in par_id["bg-2109"] and ign_hdr(s) == "0"
           and all(set(im.keys()) == {"sha256", "type"} for i in items for im in i.get("images", [])))
    ajoute("calque : images, tous les types de dessin (C1, C2)", "sur le monde complet : un markpoint, un zone, un quest, un circle, un waypoints portent images (empreinte sha256 et type justes) ; un recon avec deux images locales et un lien https porte images (2) et links (1), un line avec une marque U+0001 devant l'entrée la lit, un border ne garde que son lien https (ftp://, http://, une autre racine, un nombre et null sont ignorés, non comptés) ; links sur tout type seulement s'il y en a un, toujours sur un recon (même vide) ; images seulement s'il y en a une, sans autre clé ; les objets sont égaux, clés et ordre compris, à la conversion de référence ; en-tête X-RR-Calque-Images-Ignorees : 0",
           f"{len(items)} objets (attendus {len(att)}), écarts {ecarts[:2] or 'aucun'} ; images : " + str({k: nb(k) for k in par_id if nb(k)}) + f" ; en-tête {ign_hdr(s)}", ok_)
    ok_ = (len({im["type"] for i in items for im in i.get("images", [])}) == 4 and par_id["bg-2102"]["images"][0]["type"] == "image/jpeg"
           and {im["sha256"]: im["type"] for i in items for im in i.get("images", [])} == {sha(F[n]): TYPES[g] for n, g in GENRES.items()})
    ajoute("calque : images, le type se lit aux premiers octets (C3)", "PNG, JPEG, GIF et WebP sont reconnus à leurs premiers octets, jamais à l'extension : un JPEG nommé .png est image/jpeg, un PNG nommé .bin est image/png ; l'empreinte est le sha256 des octets du fichier",
           f"types vus {sorted({im['type'] for i in items for im in i.get('images', [])})} ; trois.png (JPEG) → {par_id['bg-2102']['images'][0]['type']} ; six.bin (PNG) → {par_id['bg-2108']['images'][0]['type']}", ok_)
    ordre_att = []
    for it in att:
        for im in it.get("images", []):
            if im["sha256"] not in ordre_att:
                ordre_att.append(im["sha256"])
    envoyes = [x["entetes"].get("X-RR-Sha256") for x in m.requetes_images()]
    ok_ = (envoyes == ordre_att and len(envoyes) == 6 and all(x["code"] == 201 for x in m.requetes_images()) and ign_hdr(s) == "0")
    ajoute("calque : images, réponse « toutes » (E1, E2)", "la Ready Room demande toutes les images du calque (avec des doublons dans sa liste) : une requête par empreinte distincte, dans l'ordre du calque",
           f"{len(envoyes)} requêtes pour {len(ordre_att)} empreintes, dans l'ordre : {envoyes == ordre_att}", ok_)
    # E2 : octets, en-têtes, jeton
    bons = []
    for x in m.requetes_images():
        nom_f = [n for n in F if sha(F[n]) == x["entetes"].get("X-RR-Sha256")]
        e = x["entetes"]
        bons.append(bool(nom_f) and x["brut"] == F[nom_f[0]] and e.get("Content-Type") == TYPES[GENRES[nom_f[0]]] and e.get("Authorization") == "Bearer " + JETON
                    and e.get("X-RR-Agent-Version") == json.load(open(os.path.join(RACINE, "maj.json")))["version"] and e.get("X-RR-Agent-Mode") is not None and e.get("X-RR-Agent-Pilotage") in ("0", "1")
                    and "Content-Encoding" not in e and "Expect" not in e and x["methode"] == "POST")
    ok_ = len(bons) == 6 and all(bons) and "images envoyees : 6 (" in " ".join(m.lignes_images()) and ", restantes : 0" in " ".join(m.lignes_images())
    ajoute("calque : images, l'envoi d'une image (E2)", "POST sur …/battleground/images, corps = les octets bruts (sans gzip), Content-Type = le type lu aux premiers octets, X-RR-Sha256, jeton, version, mode et pilotage de l'agent, pas d'Expect",
           f"{len(bons)} requêtes, conformes : {sum(bons)} ; journal {m.lignes_images()}", ok_)
    s.arreter()

    # ---- C3 : les refus ; une image refusée ne fait jamais sauter le dessin
    big = img("png", "grosse", 8388609)
    lim = img("png", "limite", 8388608)
    F = {"ok.png": img("png", "ok"), "texte.png": b"ceci n'est pas une image, rien qu'un texte\n", "grosse.png": big, "vide.png": b"", "a..b.png": img("png", "pointpoint"), "lim.png": lim}
    entrees = ["ok.png", "texte.png", "grosse.png", "..\\config.json", "sous\\image.png", "absente.png", "lien.png", "dossier.png", "vide.png", "a b.png", "a..b.png", "lim.png"]
    charger(fixture_avec([ligne_img(2201, "markpoint", [CS + x for x in entrees])]))
    s = serveur()
    s.regler_calque(manquantes="toutes")
    m = Monde(s, PG)
    for n_, o_ in F.items():
        m.poser_image(n_, o_)
    os.makedirs(os.path.join(m.images_dir, "dossier.png"))
    lien_ok = True
    try:
        os.symlink(os.path.join(m.images_dir, "ok.png"), os.path.join(m.images_dir, "lien.png"))
    except (OSError, NotImplementedError):
        lien_ok = False
    r = m.lancer()
    items = items_de(s)
    it = [i for i in items if i["id"] == "bg-2201"]
    # attendus : ok.png et lim.png (8 388 608 octets, la limite) sont portées ; texte (type), grosse (trop), 5 noms (..\, sous\, lien, a b, a..b), 3 absentes (absente, dossier, vide)
    ims = it[0].get("images", []) if it else []
    attendu_nom = 6 if lien_ok else 5          # ..\config.json, sous\image.png, a b.png, a..b.png, le repertoire dossier.png (X5) et le lien
    attendu_abs = 2 if lien_ok else 3          # absente.png, vide.png (et le lien, s'il est impossible au banc)
    total_ign = 1 + 1 + attendu_nom + attendu_abs
    ligne = " ".join(m.lignes_images())
    ok_ = (r.rc == 0 and len(it) == 1 and [im["sha256"] for im in ims] == [sha(F["ok.png"]), sha(lim)] and ign_hdr(s) == str(total_ign) and len(items) == 67 and len(s.requetes("POST", ROUTE_BG)) == 1
           and f"images : 2 images, {total_ign} ignorees (nom refuse : {attendu_nom}, absente : {attendu_abs}, trop grosse : 1, type refuse : 1)" in ligne
           and "ok.png" not in ligne and "texte.png" not in ligne and "config.json" not in ligne and m.images_dir not in m.journal())
    ajoute("calque : images refusées (C3, D2, D3)", "dans un seul dessin : un fichier de 8 388 608 octets est porté, un de 8 388 609 est « trop grosse », un .png qui est du texte est « type refusé », ..\\config.json, sous\\image.png, un nom avec un espace, un nom avec .. et un lien symbolique sont « nom refusé », un répertoire nommé comme une image est « nom refusé » (comme un lien), un fichier absent et un fichier vide sont « absente » ; le dessin part avec les images valides (le calque part comme en 1.4.2) ; l'en-tête X-RR-Calque-Images-Ignorees et la ligne du journal disent le compte par motif, sans chemin ni nom de fichier",
           f"{len(ims)} images portées, ignorées {ign_hdr(s)} ; journal {m.lignes_images()} ; lien symbolique {'testé' if lien_ok else 'IMPOSSIBLE au banc'} ; jonction Windows : non testable sous Linux", ok_)
    s.arreter()

    # ---- B1, B2 : pas de dossier d'images
    det, ok_ = [], True
    for etiq, mode, attendu_j in (("clé absente", "sans", "pas de dossier d images dans la configuration"), ("chemin relatif", "relatif", "pas de dossier d images dans la configuration"),
                                  ("chemin qui n'est pas une chaîne", "nombre", "pas de dossier d images dans la configuration"), ("dossier absent du disque", "absent", "dossier d images introuvable")):
        F = {"ok.png": img("png", "ok")}
        s, m, r, f2 = passe_img([ligne_img(2301, "markpoint", [CS + "ok.png"]), ligne_img(2302, "recon", [CS + "ok.png", HTTPS])], F, dossier_images=mode)
        att, ign = ref.attendu(f2, fx.SERVEUR, "blue", None)
        items = items_de(s)
        ok_c, ecarts, _ = comparer(items, att)
        lj = m.lignes_images()
        ok1 = (r.rc == 0 and ok_c and not any("images" in i for i in items) and ign_hdr(s) == "0" and not m.requetes_images() and lj == ["images : " + attendu_j]
               and m.lignes_calque() == [f"envoye 201 : {len(att)} objets, {ign} ignores"] and m.images_dir not in m.journal())
        ok_ = ok_ and ok1
        det.append(f"{etiq} : {'OK' if ok1 else 'ECART ' + str((ecarts[:1], lj, ign_hdr(s)))}")
        s.arreter()
    ajoute("calque : pas de dossier d'images (B1, B2)", "assets_path_external absent, relatif, pas une chaîne, ou dossier absent du disque : le calque part comme en 1.4.2 (aucune clé images, les liens https gardés), aucune image n'est envoyée même si la Ready Room en demande, une seule ligne au journal par passage (sans chemin) ; l'en-tête dit 0",
           " ; ".join(det), ok_)

    # ---- doublons
    F = {"a.png": img("png", "a"), "copie.png": img("png", "a"), "b.png": img("png", "b")}
    GEN = {"a.png": "png", "copie.png": "png", "b.png": "png"}
    s, m, r, f2 = passe_img([ligne_img(2401, "markpoint", [CS + "a.png", CS + "a.png", CS + "copie.png", CS + "b.png"]), ligne_img(2402, "zone", [CS + "a.png"])], F)
    att, ign = ref.attendu(f2, fx.SERVEUR, "blue", carte(F, GEN))
    items = items_de(s)
    ok_c, ecarts, _ = comparer(items, att)
    p1 = [i for i in items if i["id"] == "bg-2401"][0]
    ok_ = (ok_c and [im["sha256"] for im in p1["images"]] == [sha(F["a.png"]), sha(F["b.png"])] and len(m.requetes_images()) == 2 and
           sorted(x["entetes"]["X-RR-Sha256"] for x in m.requetes_images()) == sorted([sha(F["a.png"]), sha(F["b.png"])]) and ign_hdr(s) == "0")
    ajoute("calque : images, doublons (C2, C4)", "la même image deux fois dans un dessin (même nom, ou deux noms de même contenu) : une seule entrée, la première ; la même image dans deux dessins : un seul envoi",
           f"images du premier dessin {len(p1['images'])}, requêtes d'images {len(m.requetes_images())} (deux empreintes distinctes), écarts {ecarts[:1] or 'aucun'}", ok_)
    s.arreter()

    # ---- C2 : 10 par dessin ; C4 : 300 images distinctes par calque
    F = {"p%02d.png" % k: img("png", "p%d" % k) for k in range(11)}
    s, m, r, f2 = passe_img([ligne_img(2501, "markpoint", [CS + n for n in F])], F, manquantes=None)
    items = items_de(s)
    p1 = [i for i in items if i["id"] == "bg-2501"][0]
    ok_ = [im["sha256"] for im in p1["images"]] == [sha(F["p%02d.png" % k]) for k in range(10)] and ign_hdr(s) == "0"
    ajoute("calque : images, 10 par dessin (C2)", "onze images valides sur un dessin : les dix premières sont portées, dans l'ordre de screenshot",
           f"{len(p1['images'])} images portées, la onzième absente : {sha(F['p10.png']) not in [im['sha256'] for im in p1['images']]}", ok_)
    s.arreter()
    F = {"q%03d.png" % k: img("png", "q%d" % k) for k in range(310)}
    L = [ligne_img(3001 + k, "markpoint", [CS + "q%03d.png" % j for j in range(10 * k, 10 * k + 10)]) for k in range(31)]
    s, m, r, f2 = passe_img(L, F, manquantes=None)
    noms = sorted(F)
    att, ign = ref.attendu(f2, fx.SERVEUR, "blue", carte(F, {n: "png" for n in noms[:300]}))
    items = items_de(s)
    ok_c, ecarts, _ = comparer(items, att)
    nb_img = len({im["sha256"] for i in items for im in i.get("images", [])})
    ok_ = ok_c and nb_img == 300 and ign_hdr(s) == "10" and "images : 300 images, 10 ignorees (au-dela du plafond : 10)" in " ".join(m.lignes_images()) and r.rc == 0
    ajoute("calque : images, 300 par calque (C4)", "310 images distinctes sur 31 dessins : les 300 premières (dans l'ordre du calque) sont portées, les dix suivantes ne sont ni lues ni portées et comptées « au-delà du plafond » (en-tête 10, journal) ; plafond réel de 300, non abaissé",
           f"{nb_img} images portées, ignorées {ign_hdr(s)}, écarts {ecarts[:1] or 'aucun'}, journal {m.lignes_images()}", ok_)
    s.arreter()
    # C4 : 256 Mio lus (33 images de 8 Mio : 32 lues, la 33e au-delà du plafond ; plafond réel)
    F = {"g%02d.png" % k: img("png", "g%d" % k, 8388608) for k in range(33)}
    L = [ligne_img(3101, "markpoint", [CS + "g%02d.png" % j for j in range(0, 10)]), ligne_img(3102, "markpoint", [CS + "g%02d.png" % j for j in range(10, 20)]),
         ligne_img(3103, "markpoint", [CS + "g%02d.png" % j for j in range(20, 30)]), ligne_img(3104, "markpoint", [CS + "g%02d.png" % j for j in range(30, 33)])]
    t0 = time.monotonic()
    s, m, r, f2 = passe_img(L, F, manquantes=None)
    duree_256 = time.monotonic() - t0
    noms = sorted(F)
    att, ign = ref.attendu(f2, fx.SERVEUR, "blue", carte(F, {n: "png" for n in noms[:32]}))
    items = items_de(s)
    ok_c, ecarts, _ = comparer(items, att)
    ok_ = ok_c and ign_hdr(s) == "1" and "images : 32 images, 1 ignorees (au-dela du plafond : 1)" in " ".join(m.lignes_images()) and r.rc == 0
    ajoute("calque : images, 256 Mio lus (C4)", "33 images de 8 Mio (8 388 608 octets, la limite) : les 32 premières (256 Mio) sont lues et portées, la 33e n'est pas lue, comptée « au-delà du plafond » ; plafond réel de 256 Mio, non abaissé",
           f"{len({im['sha256'] for i in items for im in i.get('images', [])})} images portées, ignorées {ign_hdr(s)}, écarts {ecarts[:1] or 'aucun'}, passe de {duree_256:.1f} s", ok_)
    s.arreter()
    shutil.rmtree(m.racine, ignore_errors=True)

    # ---- l'App ancienne, les réponses hors forme
    F = {"a.png": img("png", "ma"), "b.png": img("png", "mb"), "c.png": img("png", "mc")}
    GEN = {n: "png" for n in F}
    L = [ligne_img(2601, "markpoint", [CS + "a.png", CS + "b.png"]), ligne_img(2602, "zone", [CS + "c.png"])]
    s, m, r, f2 = passe_img(L, F, manquantes=None)
    att_, ign_ = ref.attendu(f2, fx.SERVEUR, "blue", None)
    det, ok_ = [], r.rc == 0 and not m.requetes_images() and m.lignes_calque() == [f"envoye 201 : {len(att_)} objets, {ign_} ignores"] and "images : 3 images, 0 ignorees" in " ".join(m.lignes_images())
    det.append(f"corps vide : {len(m.requetes_images())} requête d'image")
    sha_a, sha_b, sha_c = (sha(F[n]) for n in ("a.png", "b.png", "c.png"))
    # une App ancienne : { "statut": "recu" } ; puis des corps hors forme : aucun envoi
    hors_forme = [("{\"statut\": \"recu\"}", b'{"statut": "recu"}'), ("images_manquantes : une chaîne", json.dumps({"images_manquantes": sha_a}).encode()),
                  ("images_manquantes : un objet", json.dumps({"images_manquantes": {"x": sha_a}}).encode()), ("un tableau JSON", json.dumps([sha_a]).encode()),
                  ("pas du JSON", b"images_manquantes " + sha_a.encode()), ("entrées hors forme (nombre, null, majuscules, trop court)", json.dumps({"images_manquantes": [1, None, sha_a.upper(), sha_a[:63], True]}).encode()),
                  ("un corps de plus de 64 Kio", json.dumps({"images_manquantes": [sha_a], "x": "a" * 70000}).encode()), ("liste vide", b'{"images_manquantes": []}'),
                  ("empreinte inconnue du passage", json.dumps({"images_manquantes": ["f" * 64]}).encode())]
    for etiq, corps in hors_forme:
        s.regler_calque(manquantes=corps)
        s.vider()
        r = m.lancer()
        ok1 = r.rc == 0 and not m.requetes_images() and len(s.requetes("POST", ROUTE_BG)) == 1
        ok_ = ok_ and ok1
        det.append(f"{etiq} : {len(m.requetes_images())} requête{'' if ok1 else ' ECART'}")
    ajoute("calque : images, l'App ancienne et les réponses hors forme (E1)", "une réponse sans corps, {\"statut\": \"recu\"}, une chaîne ou un objet à la place de la liste, un tableau JSON, du texte, des entrées hors forme seules, un corps de plus de 64 Kio, une liste vide, une empreinte inconnue du passage : aucune image ne part, le calque est parti normalement (code de sortie 0)",
           " ; ".join(det), ok_)
    # E1 : une liste valide : l'ordre du calque, sans doublon, l'inconnue ignorée, les entrées hors forme ignorées une à une ; un corps de 60 Kio est lu
    s.regler_calque(manquantes=json.dumps({"statut": "recu", "images_manquantes": [sha_c, "f" * 64, sha_b, sha_c, 7, sha_b.upper()], "bourrage": "a" * 60000}).encode())
    s.vider()
    r = m.lancer()
    envoyes = [x["entetes"].get("X-RR-Sha256") for x in m.requetes_images()]
    bons = []
    for x in m.requetes_images():
        e = x["entetes"]
        n_ = [n for n in F if sha(F[n]) == e.get("X-RR-Sha256")]
        bons.append(bool(n_) and x["brut"] == F[n_[0]] and e.get("Content-Type") == "image/png" and e.get("Authorization") == "Bearer " + JETON)
    ok_ = envoyes == [sha_b, sha_c] and all(bons) and r.rc == 0
    ajoute("calque : images, les manquantes (E1, E2)", "la Ready Room en demande deux sur trois (dans le désordre, avec un doublon, une empreinte inconnue du passage, une entrée qui n'est pas une chaîne, une empreinte en majuscules, et un corps de 60 Kio) : deux requêtes seulement, dans l'ordre du calque, avec les octets, le Content-Type, X-RR-Sha256 et le jeton justes",
           f"requêtes : {len(envoyes)}, dans l'ordre du calque : {envoyes == [sha_b, sha_c]}, conformes : {sum(bons)}", ok_)
    s.arreter()

    # ---- E3 : les réponses à l'envoi d'une image
    F = {"a.png": img("png", "ra"), "b.png": img("png", "rb"), "c.png": img("png", "rc")}
    L = [ligne_img(2701, "markpoint", [CS + "a.png", CS + "b.png", CS + "c.png"])]
    s, m, r, f2 = passe_img(L, F, statuts=[413])
    j1 = " ".join(m.lignes_images())
    codes1 = [x["code"] for x in m.requetes_images()]
    ok_ = codes1 == [413, 201, 201] and "images envoyees : 2 (" in j1 and "refusees : 1" in j1 and "restantes : 0" in j1 and r.rc == 0
    det = [f"413 puis 201, 201 : codes {codes1}"]
    s.arreter()
    s, m, r, f2 = passe_img(L, F, statuts=[422, 200])
    codes2 = [x["code"] for x in m.requetes_images()]
    ok_ = ok_ and codes2 == [422, 200, 201] and "deja la : 1" in " ".join(m.lignes_images()) and "refusees : 1" in " ".join(m.lignes_images())
    det.append(f"422, 200, 201 : codes {codes2}")
    s.arreter()
    for etiq, st, imgs_ in (("401", [401], None), ("403", [403], None), ("404", [404], None), ("500", [500], None), ("502", [502], None), ("302", [302], None), ("connexion coupée", None, {"coupe": True})):
        s, m, r, f2 = passe_img(L, F, statuts=st, imgs=imgs_)
        n1 = len(m.requetes_images())
        jj = " ".join(m.lignes_images())
        ok1 = r.rc == 0 and n1 == 1 and m.etat_calque() is None and "restantes : 3" in jj and (("arret : " + etiq) in jj if etiq[0].isdigit() else "arret : aucune reponse (" in jj) and m.marqueurs() == [m.nom_rrlog + ".envoye"]
        # le passage suivant : le calque part normalement, et les trois images partent (aucune suspension d'une heure pour les images)
        s.regler_images(statuts=[], statut=None, coupe=False)
        s.vider()
        r2 = m.lancer()
        ok2 = r2.rc == 0 and len(s.requetes("POST", ROUTE_BG)) == 1 and len(m.requetes_images()) == 3 and m.etat_calque() is None
        ok_ = ok_ and ok1 and ok2
        det.append(f"{etiq} : 1 requête puis arrêt {ok1}, passage suivant : calque + 3 images {ok2}")
        s.arreter()
    ajoute("calque : images, les réponses (E3)", "413 : cette image est sautée, la suivante part ; 422 : de même ; 200 : déjà là, on continue ; 401, 403, 404, 500, 502, 302, aucune réponse : la boucle s'arrête à la première requête (journal : restantes et le code) ; ni suspension d'une heure ni calque\\etat.json ; au passage suivant le calque part normalement et les trois images partent",
           " ; ".join(det), ok_)

    # ---- E4 : 32 Mio envoyés par passage ; 120 s pour toute la boucle (abaissé par le banc)
    F = {"m%d.png" % k: img("png", "m%d" % k, 8388608) for k in range(5)}
    L = [ligne_img(2801, "markpoint", [CS + "m0.png", CS + "m1.png", CS + "m2.png"]), ligne_img(2802, "zone", [CS + "m3.png", CS + "m4.png"])]
    s, m, r, f2 = passe_img(L, F)
    j1 = " ".join(m.lignes_images())
    ok_ = len(m.requetes_images()) == 4 and "images envoyees : 4 (32.0 Mio)" in j1 and "restantes : 1" in j1 and "arret : plafond de 32 Mio" in j1 and r.rc == 0
    s.regler_calque(manquantes=[sha(F["m4.png"])])
    s.vider()
    r2 = m.lancer()
    ok_ = ok_ and len(m.requetes_images()) == 1 and m.requetes_images()[0]["entetes"]["X-RR-Sha256"] == sha(F["m4.png"]) and "restantes : 0" in " ".join(m.lignes_images()[-1:])
    ajoute("calque : images, 32 Mio par passage (E4)", "cinq images de 8 Mio demandées : quatre partent (32 Mio), la cinquième n'est pas envoyée et la boucle s'arrête (journal : restantes 1, plafond de 32 Mio) ; au passage suivant la cinquième part ; plafond réel de 32 Mio, non abaissé",
           f"passe 1 : {len(m.srv.requetes('POST', ROUTE_IMG)) - 1} requêtes ; journal {m.lignes_images()[:3]}", ok_)
    s.arreter()
    shutil.rmtree(m.racine, ignore_errors=True)
    t_mod_b = lire(MODULE).decode("utf-8")
    assert "$script:CalqueImagesDelaiS = 120" in t_mod_b
    F = {"d%d.png" % k: img("png", "d%d" % k) for k in range(3)}
    L = [ligne_img(2901, "markpoint", [CS + n for n in F])]
    s, m, r, f2 = passe_img(L, F, imgs={"retard": 1.5}, module_texte=t_mod_b.replace("$script:CalqueImagesDelaiS = 120", "$script:CalqueImagesDelaiS = 2").encode("utf-8"))
    j1 = " ".join(m.lignes_images())
    ok_ = len(m.requetes_images()) == 2 and "restantes : 1" in j1 and "arret : plafond de 120 s" in j1 and r.rc == 0
    ajoute("calque : images, 120 s pour la boucle (E4)", "chaque requête met 1,5 s à répondre et le plafond est abaissé à 2 s par le banc (le module du banc est le vrai, avec la seule constante CalqueImagesDelaiS changée) : deux images partent, plus de nouvelle requête ensuite (journal : restantes 1, plafond de 120 s)",
           f"{len(m.requetes_images())} requêtes ; journal {m.lignes_images()}", ok_)
    s.arreter()

    # ---- E2 : le fichier change entre la lecture et l'envoi
    F = {"a.png": img("png", "ea"), "b.png": img("png", "eb"), "c.png": img("png", "ec")}
    L = [ligne_img(3201, "markpoint", [CS + n for n in F])]
    f2 = fixture_avec(L)
    charger(f2)
    s = serveur()
    s.regler_calque(manquantes="toutes", retard=2.5)
    m = Monde(s, PG)
    for n_, o_ in F.items():
        m.poser_image(n_, o_)
    nouveau = img("png", "eb-change")

    def modifier():
        t_ = time.monotonic()
        while time.monotonic() - t_ < 30 and not s.requetes("POST", ROUTE_BG):
            time.sleep(0.05)
        m.poser_image("b.png", nouveau)
    fil = threading.Thread(target=modifier)
    fil.start()
    r = m.lancer(tolere=("imgs" + os.sep + "b.png",))
    fil.join()
    SECRETS.append((m.journal() + r.sortie, m, list(F)))
    envoyes = [x["entetes"].get("X-RR-Sha256") for x in m.requetes_images()]
    j1 = " ".join(m.lignes_images())
    ok_ = r.rc == 0 and envoyes == [sha(F["a.png"]), sha(F["c.png"])] and not any(x["brut"] == nouveau for x in m.requetes_images()) and "changees : 1" in j1 and "images envoyees : 2 (" in j1
    ajoute("calque : images, un fichier qui change (E2)", "une image remplacée par une autre entre la lecture du passage et son envoi (la réponse du calque est retardée de 2,5 s, le banc réécrit le fichier pendant ce temps) : elle n'est pas envoyée, comptée « changées » ; les deux autres partent",
           f"{len(envoyes)} requêtes, empreintes {['a' if e == sha(F['a.png']) else 'c' if e == sha(F['c.png']) else '?' for e in envoyes]} ; journal {m.lignes_images()}", ok_)
    s.arreter()

    # ---- addendum : X1 (256 Mio lus, refus compris), X4 (noms de Windows), X5 (répertoire), X6 (chemin absolu), X3 (300 sur les empreintes), X2 (corps lent), X7 (BOM)
    F = {"t%02d.png" % k: (b"ceci est du texte\n" * 524288)[:8388608] for k in range(40)}        # 40 fichiers de 8 Mio de texte nommés .png
    L = [ligne_img(3300 + k, "markpoint", [CS + "t%02d.png" % j for j in range(10 * k, 10 * k + 10)]) for k in range(4)]
    charger(fixture_avec(L))
    s = serveur()
    m = Monde(s, PG)
    for n_, o_ in F.items():
        m.poser_image(n_, o_)
    sorties_, _ = harnais([{"op": "lecture", "bg_dossier": m.bg, "bg_psql": PG.psql, "coalition": "blue", "candidats": [m.inst]}])
    sx = sorties_[0]
    ok_ = sx["ok"] and sx["images_n"] == 0 and sx["images_ignorees"] == 40 and sx["images_motifs"]["type"] == 40 and sx["images_lus"] == 40 * 12 and sx["images_lus"] <= 268435456 + 8388608
    ajoute("calque : images, le plafond compte toute lecture (X1)", "40 fichiers de 8 Mio de texte nommés .png : le type se juge sur les 12 premiers octets et la lecture s'arrête là ; les octets lus, refus compris, sont comptés (480) et restent sous 256 Mio + 8 Mio ; les 40 sont « type refusé »",
           f"ok {sx['ok']}, {sx['images_ignorees']} ignorées (type : {sx['images_motifs']['type']}), octets lus {sx['images_lus']}", ok_)
    shutil.rmtree(m.racine, ignore_errors=True)
    s.arreter()
    F = {"CON": img("png", "x1"), "nul.png": img("png", "x2"), "Com1.jpg": img("png", "x3"), "x.png.": img("png", "x4"), "CON.png": img("png", "x5"), "console.png": img("png", "x6"), "lpt9": img("png", "x7")}
    charger(fixture_avec([ligne_img(3401, "markpoint", [CS + n for n in F]), ligne_img(3402, "zone", [CS + "d.png"])]))
    s = serveur()
    s.regler_calque(manquantes=None)
    m = Monde(s, PG)
    for n_, o_ in F.items():
        m.poser_image(n_, o_)
    os.makedirs(os.path.join(m.images_dir, "d.png"))
    r = m.lancer()
    items = items_de(s)
    p1 = [i for i in items if i["id"] == "bg-3401"][0]
    ok_ = [im["sha256"] for im in p1["images"]] == [sha(F["console.png"])] and ign_hdr(s) == "7" and "(nom refuse : 7)" in " ".join(m.lignes_images())
    ajoute("calque : images, les noms de forme Windows et un répertoire (X4, X5)", "CON, nul.png, Com1.jpg, CON.png, lpt9 (noms réservés, casse ignorée), x.png. (point final) et un répertoire nommé d.png sont « nom refusé » (console.png est portée) ; le répertoire n'est plus « absente »",
           f"{len(p1['images'])} image portée, ignorées {ign_hdr(s)}, journal {m.lignes_images()}", ok_)
    s.arreter()
    cas_ = [("D:\\bg\\files", True, True), ("D:/bg/files", True, True), ("\\\\srv\\partage\\files", True, True), ("\\\\srv-1.exemple\\p", True, True), ("\\\\?\\D:\\x", True, False), ("\\\\.\\D:\\x", True, False),
            ("files", True, False), ("\\x", True, False), ("D:x", True, False), ("\\\\\\x", True, False), ("\\\\srv", True, False), ("/srv/bg", False, True), ("srv/bg", False, False), ("D:\\bg", False, False)]
    sorties_, _ = harnais([{"op": "chemin_images", "cas": [{"chemin": c, "windows": w} for c, w, _a in cas_]}])
    res_ = sorties_[0]
    ok_ = res_ == [a for _c, _w, a in cas_]
    ajoute("calque : images, le chemin absolu (X6)", "mode Windows : D:\\bg\\files, D:/bg/files, \\\\srv\\partage\\files acceptés ; \\\\?\\D:\\x, \\\\.\\D:\\x, files, \\x, D:x, \\\\\\x, \\\\srv refusés ; autre système : /srv/bg accepté, srv/bg refusé",
           f"{sum(1 for g, (_c, _w, a) in zip(res_, cas_) if g == a)}/{len(cas_)} cas ; écarts {[c for g, (c, _w, a) in zip(res_, cas_) if g != a] or 'aucun'}", ok_)
    # X3 : le plafond de 300 porte sur les empreintes
    F = {"q%03d.png" % k: img("png", "x3q%d" % k) for k in range(300)}
    F["copie.png"] = F["q000.png"]
    F["nouvelle.png"] = img("png", "x3nouvelle")
    L = [ligne_img(3501 + k, "markpoint", [CS + "q%03d.png" % j for j in range(10 * k, 10 * k + 10)]) for k in range(30)] + [ligne_img(3531, "markpoint", [CS + "copie.png", CS + "nouvelle.png"])]
    s, m, r, f2 = passe_img(L, F, manquantes=None)
    att, ign = ref.attendu(f2, fx.SERVEUR, "blue", carte(F, {n: "png" for n in F if n != "nouvelle.png"}))
    items = items_de(s)
    ok_c, ecarts, _ = comparer(items, att)
    d31 = [i for i in items if i["id"] == "bg-3531"][0]
    ok_ = ok_c and [im["sha256"] for im in d31["images"]] == [sha(F["q000.png"])] and ign_hdr(s) == "1" and "images : 300 images, 1 ignorees (au-dela du plafond : 1)" in " ".join(m.lignes_images())
    ajoute("calque : images, 300 empreintes distinctes (X3)", "300 images distinctes, puis une 301e de contenu identique à la première sous un autre nom (portée : c'est la même empreinte), puis une 302e nouvelle (au-delà du plafond)",
           f"{len({im['sha256'] for i in items for im in i.get('images', [])})} empreintes portées, dernier dessin {len(d31['images'])} image, ignorées {ign_hdr(s)}, écarts {ecarts[:1] or 'aucun'}", ok_)
    s.arreter()
    # X2 : le corps de la réponse n'arrive qu'après 75 s
    F = {"a.png": img("png", "la"), "b.png": img("png", "lb")}
    s, m, r, f2 = passe_img([ligne_img(3601, "markpoint", [CS + "a.png", CS + "b.png"])], F, manquantes="toutes", calque={"corps_lent": 75})
    att_, ign_ = ref.attendu(f2, fx.SERVEUR, "blue", carte(F, {n: "png" for n in F}))
    ok_ = r.rc == 0 and r.duree < 70 and not m.requetes_images() and m.lignes_calque() == [f"envoye 201 : {len(att_)} objets, {ign_} ignores"]
    ajoute("calque : images, le corps de la réponse sous délai réel (X2)", "la réponse du calque envoie ses en-têtes puis attend 75 s avant le corps : le calque est journalisé « envoye 201 », aucune image ne part, l'étape se termine en moins de 70 s (délai de lecture de 60 s)",
           f"passe de {r.duree:.1f} s, requêtes d'images {len(m.requetes_images())}, journal {m.lignes_calque()}", ok_)
    s.arreter()
    # X7 : un corps avec BOM
    s, m, r, f2 = passe_img([ligne_img(3701, "markpoint", [CS + "a.png", CS + "b.png"])], F, manquantes=b"\xef\xbb\xbf" + json.dumps({"images_manquantes": [sha(F["b.png"])]}).encode())
    ok_ = r.rc == 0 and [x["entetes"]["X-RR-Sha256"] for x in m.requetes_images()] == [sha(F["b.png"])]
    ajoute("calque : images, un corps de réponse avec BOM (X7)", "le corps de la réponse commence par U+FEFF : la liste est lue, l'image demandée part",
           f"{len(m.requetes_images())} requête(s)", ok_)
    s.arreter()

    # ---- le secret : ni le mot de passe, ni le jeton, ni le dossier des images, ni un nom de fichier d'image au journal ni à la sortie, dans aucune des passes d'images
    vus = []
    for texte, mo, noms_f in SECRETS:
        interdits = [JETON, pg_banc.MDP_COMPTE, mo.images_dir, os.path.basename(mo.images_dir) + os.sep] + [n for n in noms_f if len(n) > 5 and n != "ok.png"]
        vus += [x for x in interdits if x and x in texte]
    ajoute("calque : images, le secret (D3, E5)", "dans chacune des passes d'images de ce banc (refus, plafonds, réponses, fichier changé...) : ni le mot de passe de la base, ni le jeton, ni le chemin du dossier des images, ni un nom de fichier d'image au journal ni à la sortie du script",
           f"{len(SECRETS)} passes, interdits retrouvés : {sorted(set(vus)) or 'aucun'}", not vus)

    # ============================================================ ce qu'il touche
    ajoute("calque : ce qu'il touche", "toutes les passes de ce banc : rien n'est créé, modifié ni supprimé hors du journal et du verrou de l'envoi, de calque\\etat.json, des marqueurs des .rrlog et (quand la mise à jour joue) de maj\\ ; ni le dossier de Battleground, ni serverSettings.lua, ni le JSON du calque ni la sortie de psql ne sont écrits ; aucune requête autre que les POST des deux routes et le GET de la version",
           f"{NB_PASSES[0]} passes ; écarts au monde : {VIOLATIONS[:5] or 'aucun'} ; requêtes autres : {REQUETES_MAUVAISES[:5] or 'aucune'}", not VIOLATIONS and not REQUETES_MAUVAISES and NB_PASSES[0] > 30)

    PG.arreter()

# ================================================================== le depot est public : aucun nom de lot, aucun renvoi aux documents du lot
def _noms_de_lot():
    # les motifs sont assembles : ce fichier ne se contient pas lui-meme
    lot = r"(?<![\w.$-])(?:ag|mp|mt|mm|ac|ct|ex|rr)" + "-" + r"[a-z0-9]+(?:-[a-z0-9]+)+"
    docs = "|".join(("ADDEN" + "DUM", "CADR" + "AGE", "PRET_" + "RELECTURE", "RAPPORT_" + "DEV", "ARRET_" + "[0-9]", "DCS-ReadyRoom-" + "Lots", "-" + "Lots"))
    num = r"(?<![\w$])R[0-9]\b"
    return re.compile("(" + lot + "|" + docs + "|" + num + ")")


_motif = _noms_de_lot()
_hits = []
for _rep, _dirs, _fics in os.walk(RACINE):
    _dirs[:] = [d for d in _dirs if d not in (".git", "__pycache__", "sortie", "pwsh")]
    for _f in _fics:
        _ch = os.path.join(_rep, _f)
        if _f == "sha256_base.json" or os.path.getsize(_ch) > 3_000_000:
            continue
        try:
            _t = open(_ch, encoding="utf-8-sig").read()
        except (UnicodeDecodeError, OSError):
            continue
        for _n, _l in enumerate(_t.split("\n"), 1):
            _m = _motif.search(_l)
            if _m:
                _hits.append(f"{os.path.relpath(_ch, RACINE)}:{_n} {_m.group(1)}")
ajoute("calque : aucun nom de lot dans le dépôt (public)", "aucun fichier du dépôt ne porte un nom de lot (ag-…, mp-…), un renvoi aux documents du lot (addendum, cadrage, rapport, arrêt, dépôt des lots) ni un repère R<n> ; le banc se présente comme « banc du calque Battleground »",
       f"{len(_hits)} occurrence(s) : {_hits[:6] or 'aucune'}", not _hits)

# ================================================================== sortie
for d in TMPS:
    shutil.rmtree(d, ignore_errors=True)
print("| porte | attendu | mesure | verdict |\n|---|---|---|---|")
for p_, a_, m_, v_ in lignes:
    print(f"| {p_} | {a_} | {m_} | {v_} |")
nb = sum(1 for l in lignes if l[3] != "OK")
print(f"\n{len(lignes) - nb} porte(s) OK, {nb} ecart(s) ; {NB_PASSES[0]} passes de l'envoi.")
sys.exit(1 if nb else 0)
