#!/usr/bin/env python3
"""Banc de l'etat du serveur (version 1.8.0) : la lecture et la table (essai_etat.ps1), puis le vrai script d'envoi contre le faux serveur.

Usage : python3 -B portes_etat.py            (PWSH = chemin de pwsh, par defaut `pwsh`)

Chaque scenario vit dans un dossier temporaire neuf (le « monde ») : un paquet installe et une racine Saved Games de quelques instances (l'agent en place, serverSettings.lua,
Logs\\dcs.log, Logs\\ReadyRoom\\etat\\etat.txt ecrits par le banc). Sous Linux, un dcs.log « tenu » est un flock exclusif pose par le banc.
Les durees du canal sont ramenees a quelques secondes dans la copie du banc du module du canal ; les vraies bornes sont verifiees par essai_etat.ps1 (horloge doublee).
Code de sortie : 1 s'il reste au moins un ecart.
"""
import datetime
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ici = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ici)
from faux_serveur import FauxServeur  # noqa: E402
from fixtures_maj import (module_banc, fichiers_release, Release, lire, ecrire)  # noqa: E402

RACINE = os.environ.get("AGENT_RACINE") or os.path.dirname(os.path.dirname(ici))
ENVOI = os.path.join(RACINE, "envoi")
SCRIPT = os.path.join(ENVOI, "readyroom_envoi.ps1")
MODULE = os.path.join(ENVOI, "readyroom_etat.ps1")
PWSH = os.environ.get("PWSH") or "pwsh"
JETON = "JETON-ETAT-BANC-0123456789"
ROUTE = "/api/agent/rrlog"
ROUTE_ETAT = "/api/agent/etat"
ROUTE_ORDRES = "/api/agent/ordres"
MDP = "motdepasse-tres-secret"

MJ_DEPOT = json.loads(lire(os.path.join(RACINE, "maj.json"), "r"))
NOUVELLE = MJ_DEPOT["version"]
_vues = re.findall(r"(?m)^## (RRA-V\d+\.\d+\.\d+)", lire(os.path.join(RACINE, "CHANGELOG.md"), "r"))
INSTALLEE = _vues[_vues.index(NOUVELLE) + 1]

ECHELLE = {"FinS": 8, "ReseauFinS": 9, "GetMinS": 2, "PostFinS": 10, "PostMinS": 1, "RrlogMaxS": 4, "RrlogEnvoiS": 5, "MajMaxS": 3, "DelaiGetS": 3, "DelaiPostS": 2, "RepliS": 2, "RapideS": 1}

lignes = []
TMPS = []
SERVEURS = []
JOURNAUX = []
CHEMINS = []
INTERDITS = [JETON, MDP]      # ce qu'aucune ligne de journal ne porte
NOMS_JOURNAL = []             # noms de serveur et de mission : jamais au journal


def ajoute(porte, attendu, mesure, ok):
    lignes.append((porte, attendu, str(mesure), "OK" if ok else "ECART"))


def iso(decalage_s=0.0):
    d = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=decalage_s)
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def ligne_etat(etat="en-cours", age=0, depuis="2026-12-23T10:00:00Z", joueurs="3", mission="Operation Test"):
    return "\t".join(["RRETAT", "1", iso(-age), etat, depuis, str(joueurs), mission, "fin"]) + "\n"


def module_ordres(**c):
    t = lire(os.path.join(ENVOI, "readyroom_ordres.ps1"), "r")
    reg = dict(ECHELLE)
    reg.update(c)
    for nom, val in reg.items():
        t, n = re.subn(r"(?m)^\$script:Ordres" + nom + r" = [0-9.]+", lambda m, nom=nom, val=val: "$script:Ordres%s = %s" % (nom, val), t)
        assert n == 1, nom
    return t.encode("ascii")


def serveur(**kw):
    s = FauxServeur(jeton=JETON)
    s.demarrer()
    SERVEURS.append(s)
    return s


class Monde:
    """instances : {nom: dict(etat=ligne ou None, verrou='tenu'|'libre'|'absent', nom=nom du serveur ou None, hook=True)}."""

    def __init__(self, srv, instances=None, etat=True, ordres=False, module=None, constantes=None, cfg=None, dossier_etat=True):
        self.srv = srv
        self.racine = tempfile.mkdtemp(prefix="rretat_")
        TMPS.append(self.racine)
        self.monde = os.path.join(self.racine, "monde")
        self.paquet = os.path.join(self.monde, "paquet etat")
        self.saved = os.path.join(self.monde, "saved")
        self.home = os.path.join(self.racine, "home")
        CHEMINS.extend([self.racine, self.monde, self.paquet, self.saved])
        for d in (self.paquet, self.saved, os.path.join(self.home, "tmp")):
            os.makedirs(d, exist_ok=True)
        fichiers = fichiers_release(INSTALLEE, srv.port, marque="installee", noyau_v=INSTALLEE[len("RRA-V"):])
        fichiers["envoi/readyroom_maj.ps1"] = module_banc(srv.port, "https", ("127.0.0.1",), 2, None, "")
        fichiers["envoi/readyroom_envoi.ps1"] = lire(SCRIPT)
        fichiers["envoi/readyroom_ordres.ps1"] = module_ordres(**(constantes or {}))
        if module is False:
            fichiers.pop("envoi/readyroom_etat.ps1")
        elif module is not None:
            fichiers["envoi/readyroom_etat.ps1"] = module
        for rel, o in fichiers.items():
            ecrire(os.path.join(self.paquet, rel), o)
        self.dir_envoi = os.path.join(self.paquet, "envoi")
        self.script = os.path.join(self.dir_envoi, "readyroom_envoi.ps1")
        self.verrous = {}
        if instances is None:
            instances = {"DCS.a": {}}
        for nom, i in instances.items():
            self.instance(nom, **i)
        premiere = os.path.join(self.saved, sorted(instances, key=str.lower)[0], "Logs", "ReadyRoom")
        os.makedirs(premiere, exist_ok=True)
        self.rr = premiere
        c = {"adresse": srv.adresse, "jeton": JETON, "dossier": premiere, "saved_games": self.saved}
        if ordres is not None:               # None : clé absente (depuis la 1.9.0, c'est true)
            c["ordres"] = ordres
        if etat is not None:
            c["etat"] = etat
        c.update(cfg or {})
        self.config_path = os.path.join(self.dir_envoi, "readyroom_envoi.json")
        ecrire(self.config_path, json.dumps(c).encode())
        # un appel de la version recent : la passe n'en fait pas un de plus
        ecrire(os.path.join(self.paquet, "maj", "etat.json"), json.dumps({"etat": "a-jour", "code": "", "detail": "", "heure": iso(), "dernier_appel": iso(-120), "appel": "ok",
                                                                             "designee_version": "", "designee_sha256": "", "designee_mode": "", "designee_maintenant": False,
                                                                             "chargeur_en_attente": False, "heure_install": ""}).encode())

    def chemin(self, inst, *p):
        return os.path.join(self.saved, inst, *p)

    def instance(self, nom_i, etat=None, verrou="libre", serveur_nom=None, hook=True, reglages=None, age_log=60):
        d = os.path.join(self.saved, nom_i)
        os.makedirs(d, exist_ok=True)
        if hook:
            ecrire(os.path.join(d, "Scripts", "Hooks", "readyroom_agent.lua"), lire(os.path.join(RACINE, "readyroom_agent.lua")))
        if reglages is not None:
            ecrire(os.path.join(d, "Config", "serverSettings.lua"), reglages.encode("utf-8"))
        elif serveur_nom is not None:
            NOMS_JOURNAL.append(serveur_nom)
            ecrire(os.path.join(d, "Config", "serverSettings.lua"), ('cfg = {\n    ["password"] = "%s",\n    ["name"] = "%s",\n}\n' % (MDP, serveur_nom.replace('"', '\\"'))).encode("utf-8"))
        if etat is not None:
            ecrire(os.path.join(d, "Logs", "ReadyRoom", "etat", "etat.txt"), etat.encode("utf-8"))
        if verrou != "absent":
            log = os.path.join(d, "Logs", "dcs.log")
            ecrire(log, b"log\n")
            t = time.time() - age_log
            os.utime(log, (t, t))
            if verrou == "tenu":
                self.tenir(nom_i)

    def tenir(self, nom_i):
        f = open(os.path.join(self.saved, nom_i, "Logs", "dcs.log"), "ab")
        fcntl.flock(f, fcntl.LOCK_EX)
        self.verrous[nom_i] = f

    def etat_txt(self, nom_i):
        return self.chemin(nom_i, "Logs", "ReadyRoom", "etat", "etat.txt")

    def poser_etat(self, nom_i, texte):
        tmp = self.etat_txt(nom_i) + ".tmp"
        ecrire(tmp, texte.encode("utf-8"))
        os.replace(tmp, self.etat_txt(nom_i))

    def env(self):
        return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.home, "TMPDIR": os.path.join(self.home, "tmp"),
                "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1", "LANG": "C.UTF-8"}

    def commande(self, mode=None):
        c = [PWSH, "-NoProfile", "-NonInteractive", "-File", self.script]
        if mode:
            c += ["-Mode", mode]
        return c

    def lancer(self, mode=None, timeout=200):
        t0 = time.monotonic()
        p = subprocess.run(self.commande(mode), cwd=self.monde, env=self.env(), capture_output=True, timeout=timeout)
        self.sortie = (p.stdout + p.stderr).decode("utf-8", "replace")
        self.rc, self.duree = p.returncode, time.monotonic() - t0
        JOURNAUX.append(self.journal() + "\n" + self.sortie)
        return p.returncode

    def lancer_async(self):
        self._t0 = time.monotonic()
        return subprocess.Popen(self.commande(), cwd=self.monde, env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def finir_async(self, p):
        out, _ = p.communicate(timeout=200)
        self.sortie, self.rc = out.decode("utf-8", "replace"), p.returncode
        JOURNAUX.append(self.journal() + "\n" + self.sortie)
        return p.returncode

    def journal(self):
        p = os.path.join(self.dir_envoi, "readyroom_envoi.log")
        return open(p, encoding="utf-8", errors="replace").read() if os.path.exists(p) else ""

    def lignes(self, colonne=None):
        res = []
        for l in self.journal().splitlines():
            c = l.split("\t")
            if len(c) >= 4 and (colonne is None or c[2] == colonne):
                res.append((c[2], "\t".join(c[3:])) if colonne is None else "\t".join(c[3:]))
        return res


def posts(s):
    return s.requetes("POST", ROUTE_ETAT)


def gets(s):
    return s.requetes("GET", ROUTE_ORDRES)


def attendre(cond, delai=30.0):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if cond():
            return True
        time.sleep(0.05)
    return False


def pwsh(argv, timeout=120):
    p = subprocess.run([PWSH, "-NoProfile", "-NonInteractive"] + argv, capture_output=True, timeout=timeout,
                       env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tempfile.gettempdir(), "DOTNET_NOLOGO": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1"})
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")


def instances_de(corps):
    return {i["cle"]: i for i in corps["instances"]}


def resume(i):
    return (i["etat"], i["depuis"], i["mission"], i["joueurs"])


# ================================================================== le module : syntaxe, 5.1, chargement
A = json.loads(pwsh(["-File", os.path.join(ici, "analyse_ast.ps1"), MODULE])[1])
T = lire(MODULE)
TXT = T.decode("utf-8")
TXT_ENV = lire(SCRIPT).decode("utf-8")
PS7 = {"TernaryExpressionAst", "PipelineChainAst", "NullConditionalMemberAccessAst", "NullConditionalIndexExpressionAst", "QuestionQuestion", "QuestionDot", "AndAnd", "OrOr", "Question"}
mauvais = []
if A["erreurs"]:
    mauvais.append("erreurs d'analyse")
mauvais += sorted(PS7 & (set(A["types"]) | set(A["jetons"])))
if not all(b < 128 for b in T) or T.startswith(b"\xef\xbb\xbf") or b"\r" in T:
    mauvais.append("ASCII, BOM ou CR")
for rx in (r"SendAsync", r"HttpClient", r"Invoke-WebRequest", r"Invoke-RestMethod", r"Invoke-Expression", r"Start-Process", r"\$IsLinux", r"\$IsWindows"):
    if re.search(rx, TXT):
        mauvais.append(rx)
pos = TXT_ENV.find(". (Join-Path $script:DossierScript 'readyroom_etat.ps1')")
avant = TXT_ENV[:pos]
garde = pos > 0 and TXT_ENV.count("readyroom_etat.ps1')") == 1 and "if ($script:Mode -eq 'periodique') {" in avant and "if ($cfg.Etat) {" in avant[-700:]
ordre_ = re.search(r"Invoke-EtatDepart -Cfg \$cfg[^\n]*\n.*?Invoke-Passe -Cfg \$cfg", TXT_ENV, re.S) is not None
ajoute("etat : module à part, 5.1, un seul code réseau", "readyroom_etat.ps1 se lit sans erreur, ASCII sans BOM, rien de propre à PowerShell 7, aucun code réseau à lui (ni SendAsync ni HttpClient) ; chargé par le seul script d'envoi, après le test du mode périodique et de la case, avant Invoke-Passe",
       f"écarts {mauvais or 'aucun'} ; gardé {garde} ; avant la passe {ordre_} ; charge le canal {'readyroom_ordres.ps1' in TXT}", not mauvais and garde and ordre_ and ". (Join-Path $PSScriptRoot 'readyroom_ordres.ps1')" in TXT)

# ================================================================== la table D3, la forme D2, les bornes D2, D3, E6 (essai_etat.ps1)
td = tempfile.mkdtemp(prefix="rretatunit_")
TMPS.append(td)
rc, out = pwsh(["-File", os.path.join(ici, "essai_etat.ps1"), RACINE, td])
try:
    U = json.loads(open(os.path.join(td, "resultat.json"), encoding="utf-8-sig").read())
except (OSError, ValueError):
    U = None
    print(out[-3000:])
for nom_c, attendu_c in (("table", "D3, chaque ligne et ses bornes d'âge (30 s, 31 s, 120 s, 121 s, futur de 60 et de 61 s), verrou tenu, libre, absent, illisible"),
                         ("forme", "D2 : en-tête, version, fin, dates, état inconnu, champs en trop ou en moins, joueurs vides, ligne coupée : refusés"),
                         ("relecture", "D2 : ligne tronquée puis complète : relue 100 ms plus tard (ici 3 s), rendue ; tronquée aux deux lectures : absente ; fichier absent : absente sans attente ; au-delà de 4 Kio : absente"),
                         ("bornes", "E6 : POST ramené à ce qui laisse 20 s au GET (265 s), aucun POST de moins de 3 s ni après 265 s ; en-tête seul si rien n'a changé ; 10 s au plus"),
                         ("json", "le JSON des instances : accents tels quels, guillemets et barres échappés, null"),
                         ("noms", "D4 : nom lu par la fonction du calque dans une portée à part : aucune variable ni fonction du calque ne reste")):
    d = (U or {}).get(nom_c)
    ajoute("etat : " + nom_c, attendu_c, "essai en échec" if d is None else (f"{d['total']} cas ; écarts : {d['ecarts'] or 'aucun'}"), d is not None and d["total"] > 0 and not d["ecarts"])

# ================================================================== la clé de la configuration (B1)
os.makedirs(os.path.join(td, "dossier"), exist_ok=True)
cfgs = []
for k, v in enumerate((True, False, None, "oui", 1, [True], "true", "absente")):
    c = {"adresse": "https://readyroom.exemple.org/api/agent/rrlog", "jeton": "abc", "dossier": os.path.join(td, "dossier")}
    if v != "absente":
        c["etat"] = v
    p_ = os.path.join(td, "c%d.json" % k)
    json.dump(c, open(p_, "w"))
    cfgs.append(p_)
json.dump(cfgs, open(os.path.join(td, "liste.json"), "w"))
verdicts = {}
for nom_s, chemin_s in (("envoi", SCRIPT), ("installateur", os.path.join(ENVOI, "installer_envoi.ps1")), ("assistant", os.path.join(RACINE, "assistant", "noyau.ps1"))):
    sp = os.path.join(td, "sortie_%s.json" % nom_s)
    pwsh(["-File", os.path.join(ici, "essai_config.ps1"), chemin_s, os.path.join(td, "liste.json"), sp])
    res = json.load(open(sp, encoding="utf-8-sig")) if os.path.exists(sp) else []
    verdicts[nom_s] = [x.get("etat") if x.get("ok") else "refusee" for x in res]
ajoute("etat : la clé « etat » (B1)", "dans les trois Get-ConfigurationEnvoi : vrai pour true ou absente (1.9.0) ; faux pour false et hors forme, sans refuser la configuration",
       verdicts, all(v == [True] + [False] * 6 + [True] for v in verdicts.values()))

# ================================================================== le passage : six instances
SIX = {
    "DCS.server1": dict(etat=ligne_etat("en-cours", mission="Ope Nord"), verrou="tenu", serveur_nom="Serveur d'été"),
    "DCS.server2": dict(etat=ligne_etat("en-cours", age=90, joueurs=0, mission="Ope Sud"), verrou="tenu"),
    "DCS.server3": dict(etat=ligne_etat("en-cours", joueurs=""), verrou="libre", serveur_nom="Serveur trois"),
    "DCS.server4": dict(etat=ligne_etat("en-pause", joueurs=2, mission="Ope Est"), verrou="tenu"),
    "DCS.server5": dict(etat=None, verrou="libre", reglages='cfg =\n{\n    name = "Serveur DSB",\n    password = "%s"\n}\n' % MDP),
    "DCS.server6": dict(etat=ligne_etat("mission-arretee", age=5000, joueurs="", mission=""), verrou="libre"),
}
NOMS_JOURNAL += ["Ope Nord", "Ope Sud", "Ope Est", "Serveur DSB"]
s = serveur()
m = Monde(s, SIX)
ecrire(os.path.join(m.rr, "rr_20261223-100000_A.rrlog"), b"H\trrlog\t6\t1.8.0\tM\tC\t1\t0\tx\tr\t1\nJ\t1\tx\tconnexion\t2\tP\tu\t2\t\nF\tx\t1\tfin\t\t\n")
m.lancer()
P = posts(s)
corps = P[0]["json"] if P else {"instances": []}
I = instances_de(corps)
ordre_r = [r["chemin"] for r in s.recus if r["methode"] == "POST"]
ok = (m.rc == 0 and len(P) == 1 and ordre_r == [ROUTE_ETAT, ROUTE] and sorted(corps) == ["format", "instances", "releve_le", "version"] and corps["format"] == 1 and corps["version"] == INSTALLEE
      and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", corps.get("releve_le", "")) and list(I) == list(SIX) and all(sorted(i) == ["cle", "depuis", "etat", "joueurs", "mission", "nom"] for i in I.values()))
ajoute("etat : le POST du départ (E1, E3)", "un POST sur /api/agent/etat avant l'envoi des .rrlog ; format 1, version de maj.json, releve_le ISO UTC, les six instances", f"rc {m.rc} ; {ordre_r} ; clés {sorted(corps)} ; {list(I)}", ok)
att = {"DCS.server1": ("en-cours", "2026-12-23T10:00:00Z", "Ope Nord", 3), "DCS.server2": ("en-cours", "2026-12-23T10:00:00Z", "Ope Sud", 0),
       "DCS.server4": ("en-pause", "2026-12-23T10:00:00Z", "Ope Est", 2)}
ok = (all(resume(I[k]) == v for k, v in att.items()) if I else False) and resume(I["DCS.server3"])[0] == "en-cours" and I["DCS.server3"]["joueurs"] is None \
    and all(I[k]["etat"] == "dcs-arrete" and I[k]["mission"] is None and I[k]["joueurs"] is None and I[k]["depuis"] for k in ("DCS.server5", "DCS.server6"))
ajoute("etat : les états des six instances (D)", "F fraîche fait foi (server3, verrou libre) ; tenu et 90 s : celle de F ; en pause ; libre sans fichier ou avec mission-arretee : dcs-arrete, depuis la dernière écriture de dcs.log",
       {k: resume(v) for k, v in I.items()}, ok)
ajoute("etat : le nom du serveur (D4)", "nom de serverSettings.lua (forme DCS et forme DCSServerBot), accents gardés ; sans fichier : null ; le mot de passe ne sort jamais",
       {k: v["nom"] for k, v in I.items()},
       [I[k]["nom"] for k in SIX] == ["Serveur d'été", None, "Serveur trois", None, "Serveur DSB", None] and all(MDP.encode() not in r["brut"] for r in s.recus))
j = m.lignes("etat")
ajoute("etat : le journal (F)", "une ligne : « etat envoye : 6 instances (3 en cours, 1 en pause, 0 sans mission, 2 arretees, 0 inconnues) » (colonne etat)", j,
       j == ["etat envoye : 6 instances (3 en cours, 1 en pause, 0 sans mission, 2 arretees, 0 inconnues)"])
h = P[0]["entetes"] if P else {}
ajoute("etat : les en-têtes du POST (E2)", "jeton en Authorization, application/json, ni Expect ni les en-têtes du canal", h,
       h.get("Authorization") == "Bearer " + JETON and h.get("Content-Type") == "application/json" and "Expect" not in h and not [k for k in h if k.startswith("X-RR")])
ajoute("etat : l'interrupteur créé (B3)", "case cochée : Logs\\ReadyRoom\\etat existe dans chaque instance (parents créés)", [os.path.isdir(m.chemin(k, "Logs", "ReadyRoom", "etat")) for k in SIX],
       all(os.path.isdir(m.chemin(k, "Logs", "ReadyRoom", "etat")) for k in SIX))
s.arreter()

# ---- plus de 32, nom trop long, pire cas de taille, taille depassee
s = serveur()
m = Monde(s, {"DCS.%02d" % k: dict(verrou="absent") for k in range(40)})
m.lancer()
n = len(posts(s)[0]["json"]["instances"]) if posts(s) else 0
ajoute("etat : 32 instances au plus", "40 dossiers : 32 instances envoyées (les premières par ordre alphabétique)", n, n == 32 and posts(s)[0]["json"]["instances"][-1]["cle"] == "DCS.31")
s.arreter()

s = serveur()
long_ = "DCS." + "n" * 61
ok64 = "DCS." + "m" * 60
m = Monde(s, {"DCS.a": {}, long_: {}, ok64: {}})
m.lancer()
cles = [i["cle"] for i in posts(s)[0]["json"]["instances"]] if posts(s) else []
j = m.lignes("etat")
ajoute("etat : dossier de plus de 64 caractères (D4)", "65 caractères : instance sautée, une ligne sans le nom ; 64 : envoyée", f"{len(cles)} clés ; {j}",
       cles == ["DCS.a", ok64] and len([l for l in j if "64 caracteres" in l]) == 1 and long_ not in "".join(j))
s.arreter()

s = serveur()
pire = {}
for k in range(32):
    pire["é" * 60 + "%04d" % k] = dict(etat=ligne_etat("en-cours", mission="é\"" * 80), verrou="tenu", reglages='cfg = {\n ["name"] = "%s",\n}\n' % ("é\\\"" * 80))
m = Monde(s, pire)
m.lancer()
taille = len(posts(s)[0]["brut"]) if posts(s) else 0
i0 = posts(s)[0]["json"]["instances"][0] if posts(s) else {}
ajoute("etat : 64 Kio au pire cas (E1)", "32 instances aux noms accentués et à guillemets, mission et nom de 100 caractères : corps sous 65 536 octets, textes coupés à 100",
       f"{taille} octets ; mission {len(i0.get('mission') or '')} ; nom {len(i0.get('nom') or '')}", 16384 < taille < 65536 and len(i0["mission"]) == 100 and len(i0["nom"]) == 100)
s.arreter()

s = serveur()
m = Monde(s, module=lire(MODULE).replace(b"$script:EtatCorpsMax = 65536", b"$script:EtatCorpsMax = 50"))
m.lancer()
ajoute("etat : au-delà de 64 Kio (E1)", "(limite ramenée à 50 octets) : une ligne, rien ne part", f"{len(posts(s))} POST ; {m.lignes('etat')}", not posts(s) and m.lignes("etat") == ["etat de plus de 64 Kio : non envoye"])
s.arreter()

# ================================================================== les réponses (E4), départ puis canal
CANAL = dict(constantes={"RepliS": 1, "FinS": 7, "ReseauFinS": 8})


def canal(reponses=(), defaut=None, pendant=None, instances=None, **kw):
    s = serveur()
    s.regler_ordres(statut=204, retard=0.3)
    s.poser_etats(*reponses)
    if defaut:
        s.regler_etats(**defaut)
    opts = dict(CANAL)
    opts.update(kw)
    m = Monde(s, instances or {"DCS.a": dict(etat=ligne_etat("en-cours", joueurs=1), verrou="tenu")}, ordres=True, **opts)
    p = m.lancer_async()
    if pendant:
        attendre(lambda: len(gets(s)) >= 1)
        pendant(m)
    m.finir_async(p)
    return s, m


def entetes_etat(s):
    return [g["entetes"].get("X-RR-Agent-Etat") for g in gets(s)]


# E5 : rien ne change
s, m = canal()
ent = entetes_etat(s)
ajoute("etat : rien n'a changé (E5)", "aucun POST de plus que le départ ; chaque GET porte X-RR-Agent-Etat: l'id reçu ; pas de ligne « envois pendant le canal »",
       f"{len(posts(s))} POST ; {len(ent)} GET ; {set(ent)} ; {m.lignes('etat')}", len(posts(s)) == 1 and len(ent) >= 2 and set(ent) == {"etat-1"} and len(m.lignes("etat")) == 1)
s.arreter()

s, m = canal(pendant=lambda m: m.poser_etat("DCS.a", ligne_etat("en-cours", joueurs=2)))
ent = entetes_etat(s)
P = posts(s)
ajoute("etat : un joueur de plus (E5)", "un POST pendant le canal (joueurs 2) ; les GET suivants portent le nouvel id ; « 1 envois pendant le canal » à la fermeture",
       f"{[p['json']['instances'][0]['joueurs'] for p in P]} ; {ent} ; {m.lignes('etat')}",
       [p["json"]["instances"][0]["joueurs"] for p in P] == [1, 2] and ent[0] == "etat-1" and ent[-1] == "etat-2" and m.lignes("etat")[-1] == "1 envois pendant le canal" and len(m.lignes("etat")) == 2)
s.arreter()

for statut in (404, 401, 403):
    s, m = canal([{"statut": statut}], pendant=lambda m: m.poser_etat("DCS.a", ligne_etat("en-cours", joueurs=5)))
    ok = len(posts(s)) == 1 and set(entetes_etat(s)) == {None} and len(gets(s)) >= 2 and m.lignes("etat") == ["reponse %d : plus d envoi de l etat dans ce passage" % statut] and m.rc == 0
    ajoute("etat : réponse %d (E4)" % statut, "une ligne, plus d'état dans ce passage, le canal continue sans en-tête", f"{len(posts(s))} POST ; {len(gets(s))} GET ; {m.lignes('etat')}", ok)
    s.arreter()

for statut in (413, 422):
    s, m = canal([{"statut": statut}])
    ok = len(posts(s)) == 1 and set(entetes_etat(s)) == {None} and m.lignes("etat") == ["reponse %d : cet etat ne repart pas" % statut]
    ajoute("etat : réponse %d, le même corps ne repart pas (E4)" % statut, "une ligne ; rien ne change : aucun nouveau POST", f"{len(posts(s))} POST ; {m.lignes('etat')}", ok)
    s.arreter()
    s, m = canal([{"statut": statut}], pendant=lambda m: m.poser_etat("DCS.a", ligne_etat("en-cours", joueurs=5)))
    ok = len(posts(s)) == 2 and entetes_etat(s)[-1] == "etat-2"
    ajoute("etat : réponse %d, un état différent repart (E4)" % statut, "un joueur de plus : un POST, retenu", f"{len(posts(s))} POST ; {entetes_etat(s)}", ok)
    s.arreter()

for nom_c, rep, txt in (("500", {"statut": 500}, "reponse 500 : au releve suivant"), ("coupée", {"coupe": True}, "aucune reponse ("),
                        ("200 sans id", {"brut": b"{}"}, "reponse 200 sans identifiant"), ("200 id hors forme", {"brut": b'{"id":"a b"}'}, "reponse 200 sans identifiant"),
                        ("200 corps illisible", {"brut": b"pas du json"}, "reponse 200 sans identifiant")):
    s, m = canal([rep])
    j = m.lignes("etat")
    ok = len(posts(s)) >= 2 and entetes_etat(s)[-1] is not None and len([l for l in j if l.startswith(txt)]) == 1 and m.rc == 0
    ajoute("etat : départ %s (E4)" % nom_c, "une ligne, rien de retenu ; au relevé suivant le POST repart, puis l'en-tête", f"{len(posts(s))} POST ; {entetes_etat(s)} ; {j}", ok)
    s.arreter()

s, m = canal(defaut={"statut": 500})
j = m.lignes("etat")
ajoute("etat : une ligne par cause et par passage (F)", "500 à chaque fois : plusieurs POST, une seule ligne ; aucun en-tête ; pas de ligne d'envois", f"{len(posts(s))} POST ; {j}",
       len(posts(s)) >= 2 and j == ["reponse 500 : au releve suivant"] and set(entetes_etat(s)) == {None})
s.arreter()

# X3 : A retenu, B en echec, retour a A : l'id de A est oublie
for nom_c, rep in (("500", {"retard": 2, "statut": 500}), ("sans réponse", {"retard": 2, "coupe": True})):
    def aller_retour(m):
        m.poser_etat("DCS.a", ligne_etat("en-cours", joueurs=2))
        attendre(lambda: len(posts(s_x[0])) >= 2)
        m.poser_etat("DCS.a", ligne_etat("en-cours", joueurs=1))
    s_x = []
    s = serveur()
    s_x.append(s)
    s.regler_ordres(statut=204, retard=0.3)
    s.poser_etats({}, rep)
    m = Monde(s, {"DCS.a": dict(etat=ligne_etat("en-cours", joueurs=1), verrou="tenu")}, ordres=True, constantes={"RepliS": 1, "FinS": 12, "ReseauFinS": 20, "GetMinS": 1, "PostMinS": 1})
    p = m.lancer_async()
    attendre(lambda: len(gets(s)) >= 1)
    aller_retour(m)
    m.finir_async(p)
    ent = entetes_etat(s)
    j_ = [p_["json"]["instances"][0]["joueurs"] for p_ in posts(s)]
    apres = ent[ent.index(None):] if None in ent else []
    ok = m.rc == 0 and j_ == [1, 2, 1] and ent[0] == "etat-1" and bool(apres) and "etat-1" not in apres
    ajoute("etat : un POST en échec (%s) fait oublier l'id (X3)" % nom_c, "A retenu, B en échec, retour à A : un POST de A, plus jamais l'id d'avant dans l'en-tête", f"POST {j_} ; en-têtes {ent}", ok)
    s.arreter()

# X6 : aucune instance trouvee
AUCUNE = "aucune instance trouvee : etat non envoye"
s, m = canal(instances={"DCS.a": dict(hook=False, verrou="tenu")})
ok = m.rc == 0 and not posts(s) and len(gets(s)) >= 2 and set(entetes_etat(s)) == {None} and m.lignes("etat") == [AUCUNE]
ajoute("etat : aucune instance au départ (X6)", "rien ne part (jamais une liste vide), une ligne ; au canal ni POST ni en-tête", f"{len(posts(s))} POST ; {set(entetes_etat(s))} ; {m.lignes('etat')}", ok)
s.arreter()
s, m = canal(pendant=lambda m: os.remove(m.chemin("DCS.a", "Scripts", "Hooks", "readyroom_agent.lua")))
ent = entetes_etat(s)
ok = m.rc == 0 and len(posts(s)) == 1 and ent[-1] is None and m.lignes("etat")[-1] == AUCUNE and len(m.lignes("etat")) == 2
ajoute("etat : plus d'instance pendant le canal (X6)", "ni POST ni en-tête, une ligne", f"{len(posts(s))} POST ; {ent} ; {m.lignes('etat')}", ok)
s.arreter()

# E6 : un POST lent ne retient pas le canal au-delà de son délai, et le GET suit
s, m = canal([{"retard": 6}], module=lire(MODULE).replace(b"$script:EtatDelaiPostS = 10", b"$script:EtatDelaiPostS = 2"))
ajoute("etat : un POST sans réponse (E3, E6)", "(délai ramené à 2 s) le départ attend le délai puis continue : le canal s'ouvre, le passage finit", f"rc {m.rc} ; {len(gets(s))} GET ; {m.lignes('etat')[:2]}",
       m.rc == 0 and len(gets(s)) >= 1 and m.lignes("etat")[0].startswith("aucune reponse"))
s.arreter()

# E7 : mise à jour installée dans ce passage
s = serveur()
rel = Release(NOUVELLE, s.port)
s.servir(rel.chemin, rel.zip)
s.regler_version(json={"version": NOUVELLE, "sha256": rel.sha, "mode": "automatique", "maintenant": False})
m = Monde(s, ordres=True, cfg={"maj_mode": "automatique"}, **CANAL)
os.remove(os.path.join(m.paquet, "maj", "etat.json"))
m.lancer()
ok = m.rc == 0 and len(posts(s)) == 1 and not gets(s) and any("canal non ouvert" in l for l in m.lignes("ordres")) and json.loads(lire(os.path.join(m.paquet, "maj.json"), "r"))["version"] == NOUVELLE
ajoute("etat : mise à jour posée dans ce passage (E7)", "le canal ne s'ouvre pas, l'état non plus : le seul POST est celui du départ", f"rc {m.rc} ; {len(posts(s))} POST ; {len(gets(s))} GET ; {m.lignes('ordres')}", ok)
s.arreter()

# ================================================================== A1, B4, l'extinction
REF = [("-", "passe : debut"), ("-", "passe : fin, envoyes 0, sans joueur 0, refuses 0, echecs 0, en cours 0")]
UNE = {"DCS.a": dict(etat=ligne_etat(), verrou="tenu", serveur_nom="Serveur d'été")}
cas = []
for nom_c, v, mod in (("nombre", 1, None), ("false", False, None), ("texte", "oui", None), ("false, module absent", False, False), ("false, module cassé", False, b"}}}\n")):
    s = serveur()
    m = Monde(s, {"DCS.a": dict(verrou="tenu")}, etat=v, module=mod)
    m.lancer()
    appels = [(r["methode"], r["chemin"]) for r in s.recus]
    ok = m.rc == 0 and m.lignes() == REF and appels == [] and not os.path.exists(m.chemin("DCS.a", "Logs", "ReadyRoom", "etat"))
    cas.append((nom_c, ok, f"rc {m.rc} ; {m.lignes()} ; {appels}"))
    s.arreter()
ajoute("etat : clé coupée = la 1.7.1 (A1)", "clé false ou hors forme, module présent, absent ou cassé : ni appel, ni ligne, ni dossier, code 0",
       [c for c in cas if not c[1]] or f"{len(cas)} cas conformes", all(c[1] for c in cas))

# une configuration d'avant la 1.7.0 (ni « ordres » ni « etat ») : le canal s'ouvre et l'état part
s = serveur()
s.regler_ordres(statut=204, retard=0.3)
m = Monde(s, UNE, etat=None, ordres=None, **CANAL)
m.lancer()
brut = json.loads(lire(m.config_path, "r"))
ok = (m.rc == 0 and "etat" not in brut and "ordres" not in brut and len(posts(s)) == 1 and len(gets(s)) >= 2 and None not in entetes_etat(s)
      and os.path.isdir(m.chemin("DCS.a", "Logs", "ReadyRoom", "etat")) and m.lignes("ordres")[0] == "canal ouvert" and m.lignes("etat")[0].startswith("etat envoye : 1 instances"))
ajoute("etat : sans clé « etat » ni « ordres » (1.9.0, A1)", "configuration de la 1.6.0 : l'état part, le dossier etat est créé, le canal s'ouvre, chaque GET porte X-RR-Agent-Etat", f"rc {m.rc} ; {len(posts(s))} POST ; {len(gets(s))} GET ; {m.lignes('etat')[:1]} ; {m.lignes('ordres')[:1]}", ok)
s.arreter()

s = serveur()
s.regler_ordres(statut=204, retard=0.3)
m = Monde(s, etat=False, ordres=True, **CANAL)
m.lancer()
ajoute("etat : clé false avec le canal (A1)", "aucun POST d'état, aucun en-tête d'état sur les GET", f"{len(posts(s))} POST ; {set(entetes_etat(s))}", not posts(s) and set(entetes_etat(s)) == {None})
s.arreter()

s = serveur()
m = Monde(s, UNE, etat=False)
ecrire(m.chemin("DCS.a", "Logs", "ReadyRoom", "etat", "etat.txt"), b"x")
m.instance("DCS.b", etat="x")
ecrire(m.chemin("DCS.b", "Logs", "ReadyRoom", "etat", "autre"), b"x")
m.lancer()
ok = (not os.path.exists(m.chemin("DCS.a", "Logs", "ReadyRoom", "etat")) and not os.path.exists(m.etat_txt("DCS.b")) and os.path.exists(m.chemin("DCS.b", "Logs", "ReadyRoom", "etat", "autre"))
      and m.lignes() == REF)
ajoute("etat : clé false, le dossier retiré (B4)", "etat.txt supprimé, puis le dossier s'il est vide (sinon il reste) ; aucune ligne", f"{m.lignes()} ; {os.path.exists(m.chemin('DCS.a', 'Logs', 'ReadyRoom', 'etat'))}", ok)
s.arreter()

s = serveur()
m = Monde(s, {"DCS.a": dict(etat=ligne_etat(), verrou="tenu")})
m.lancer("extinction")
ok = m.rc == 0 and not posts(s) and not m.lignes("etat")
ajoute("etat : l'extinction", "clé true, mode extinction : aucun POST, aucune ligne", f"{len(posts(s))} POST ; {m.lignes('etat')}", ok)
s.arreter()

# ---- les liens
s = serveur()
m = Monde(s, {"DCS.a": {}, "DCS.b": {}, "DCS.c": {}, "DCS.d": {}, "DCS.e": dict(hook=False, verrou="absent")})
dehors = os.path.join(m.racine, "dehors")
os.makedirs(os.path.join(dehors, "vide"))
shutil.rmtree(m.chemin("DCS.b", "Logs"))
os.symlink(dehors, m.chemin("DCS.b", "Logs"))
os.makedirs(m.chemin("DCS.c", "Logs", "ReadyRoom"), exist_ok=True)
os.symlink(os.path.join(m.racine, "nulle-part"), m.chemin("DCS.c", "Logs", "ReadyRoom", "etat"))
os.makedirs(m.chemin("DCS.d", "Logs", "ReadyRoom"), exist_ok=True)
os.symlink(os.path.join(dehors, "vide"), m.chemin("DCS.d", "Logs", "ReadyRoom", "etat"))
m.lancer()
ok = (m.rc == 0 and sorted(os.listdir(dehors)) == ["vide"] and not os.listdir(os.path.join(dehors, "vide")) and not os.path.exists(os.path.join(m.racine, "nulle-part"))
      and os.path.isdir(m.chemin("DCS.a", "Logs", "ReadyRoom", "etat")) and not os.path.exists(m.chemin("DCS.e", "Logs"))
      and [l for l in m.lignes("etat") if "lien" in l] == ["dossier etat non cree : lien ou jonction"])
ajoute("etat : ni lien ni jonction (B3)", "Logs ou etat qui est un lien (avec ou sans cible) : rien n'est créé à travers ; une instance sans le hook n'est pas touchée ; une seule ligne « dossier etat non cree : lien ou jonction » (X4)", f"rc {m.rc} ; dehors {os.listdir(dehors)} ; {m.lignes('etat')}", ok)
# case decochee : rien n'est retire a travers un lien
ecrire(os.path.join(dehors, "vide", "etat.txt"), b"x")
c = json.loads(lire(m.config_path, "r"))
c["etat"] = False
ecrire(m.config_path, json.dumps(c).encode())
m.lancer()
ajoute("etat : rien n'est retiré à travers un lien (B4)", "etat est un lien : son etat.txt reste", os.listdir(os.path.join(dehors, "vide")), os.path.exists(os.path.join(dehors, "vide", "etat.txt")))
s.arreter()

# ================================================================== A3 : module absent, cassé, calque absent
for nom_c, mod in (("absent", False), ("cassé à l'analyse", b"}}}\n"), ("en erreur à l'appel", lire(MODULE).replace(b"    $res = New-Object System.Collections.ArrayList\n    foreach ($i in", b"    throw 'x'\n    $res = New-Object System.Collections.ArrayList\n    foreach ($i in"))):
    s = serveur()
    s.regler_ordres(statut=204, retard=0.3)
    m = Monde(s, {"DCS.a": dict(verrou="tenu")}, module=mod, ordres=True, **CANAL)
    ecrire(os.path.join(m.rr, "rr_20261223-100000_A.rrlog"), b"H\trrlog\t6\t1.8.0\tM\tC\t1\t0\tx\tr\t1\nJ\t1\tx\tconnexion\t2\tP\tu\t2\t\nF\tx\t1\tfin\t\t\n")
    m.lancer()
    ok = m.rc == 0 and len(s.requetes("POST", ROUTE)) == 1 and os.path.exists(os.path.join(m.rr, "rr_20261223-100000_A.rrlog.envoye")) and len(gets(s)) >= 1 and len(m.lignes("etat")) == 1
    ajoute("etat : module %s (A3)" % nom_c, "une ligne ; l'envoi, les marqueurs, le canal et le code de sortie inchangés", f"rc {m.rc} ; {m.lignes('etat')} ; {len(gets(s))} GET", ok)
    s.arreter()

s = serveur()
m = Monde(s, UNE)
os.remove(os.path.join(m.dir_envoi, "readyroom_calque.ps1"))
m.lancer()
nom_ = posts(s)[0]["json"]["instances"][0]["nom"] if posts(s) else "x"
ajoute("etat : calque absent (D4)", "nom null, l'état part", f"rc {m.rc} ; nom {nom_!r}", m.rc == 0 and nom_ is None)
s.arreter()

# ================================================================== ni jeton, ni chemin, ni nom, ni mot de passe
NOMS_JOURNAL += ["Serveur d'été", "Operation Test"]
tout = "\n".join(JOURNAUX)
fuites = [x for x in INTERDITS + CHEMINS if x in tout] + [x for x in NOMS_JOURNAL if x in tout]
mauvais_envoi = []
for s in SERVEURS:
    for r in s.recus:
        if r["chemin"] in (ROUTE_ETAT,) or r["chemin"].startswith(ROUTE_ORDRES):
            h_ = {k: v for k, v in r["entetes"].items() if k != "Authorization"}
            t_ = r["brut"].decode("utf-8", "replace") + json.dumps(h_)
            mauvais_envoi += [x for x in [JETON, MDP] + CHEMINS if x in t_]
ajoute("etat : rien de secret (F, contrat)", "le journal et la sortie ne portent ni jeton, ni chemin, ni nom de serveur ou de mission, ni mot de passe ; ni corps ni en-tête (hors Authorization) ne portent jeton, mot de passe ou chemin",
       f"journal : {sorted(set(fuites)) or 'aucune fuite'} ; envois : {sorted(set(mauvais_envoi)) or 'aucune fuite'}", not fuites and not mauvais_envoi)

# ================================================================== le tableau
for s in SERVEURS:
    s.arreter()
for d in TMPS:
    shutil.rmtree(d, ignore_errors=True)
print("| porte | attendu | mesuré | |")
print("|---|---|---|---|")
for l in lignes:
    print("| " + " | ".join(x.replace("|", "/").replace("\n", " ") for x in l) + " |")
n_ec = sum(1 for l in lignes if l[3] != "OK")
print(f"\n{len(lignes) - n_ec} porte(s) OK, {n_ec} ecart(s).")
sys.exit(1 if n_ec else 0)
