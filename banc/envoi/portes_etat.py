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
import socket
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
                         ("cause", "1.10.0 : chaque cause d'un état inconnu, la priorité entre deux, les âges de erreur.txt (180 s, 181 s, futur de 60 et 61 s), lignes hors forme, noyau comparé en version, dernier .rrlog par date d'écriture, lu une fois par passage ; la clé « cause » seulement pour inconnu"),
                         ("versions", "1.11.0 : les quatre noyaux anciens en service sous un noyau posé plus récent, à jour, DCS arrêté, états inconnus, aucune source, « echec » à 60 et 61 s de la pose (jamais sur une partie coupée ni sur un instant de pose inconnu), la plus récente des deux sources, source illisible ou du futur ignorée, noyau derrière un lien"),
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
      and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", corps.get("releve_le", "")) and list(I) == list(SIX) and all(sorted(i) == ["agent_attend", "agent_pose", "agent_service", "cle", "depuis", "etat", "joueurs", "mission", "nom"] for i in I.values()))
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
ecrire(m.chemin("DCS.a", "Logs", "ReadyRoom", "etat", "erreur.txt"), b"x")
ecrire(m.chemin("DCS.a", "Logs", "ReadyRoom", "etat", "api.txt"), b"x")
m.instance("DCS.b", etat="x")
ecrire(m.chemin("DCS.b", "Logs", "ReadyRoom", "etat", "autre"), b"x")
m.lancer()
ok = (not os.path.exists(m.chemin("DCS.a", "Logs", "ReadyRoom", "etat")) and not os.path.exists(m.etat_txt("DCS.b")) and os.path.exists(m.chemin("DCS.b", "Logs", "ReadyRoom", "etat", "autre"))
      and m.lignes() == REF)
ajoute("etat : clé false, le dossier retiré (B4)", "etat.txt, erreur.txt et api.txt (1.10.0) supprimés, puis le dossier s'il est vide (sinon il reste) ; aucune ligne", f"{m.lignes()} ; {os.path.exists(m.chemin('DCS.a', 'Logs', 'ReadyRoom', 'etat'))}", ok)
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

# ================================================================== la cause d'un état inconnu (1.10.0)


def erreur_hook(age=0, etape="ouverture", message="un message"):
    return "\t".join(["RRERREUR", "1", iso(-age), NOUVELLE[len("RRA-V"):], etape, message, "fin"]) + "\n"


def rrlog_noyau(m, inst, noyau):
    ecrire(m.chemin(inst, "Logs", "ReadyRoom", "rr_20261223-100000_A.rrlog"), ("H\trrlog\t6\t%s\tM\tC\t1\t0\tx\tr\t1\nF\tx\t1\tfin\t\t\n" % noyau).encode())


CAUSES = {"DCS.attend": "attend-mission", "DCS.dossier": "dossier", "DCS.erreur": "erreur-hook", "DCS.fige": "fige", "DCS.illisible": "illisible", "DCS.sans": "sans-fichier"}
s = serveur()
m = Monde(s, {"DCS.attend": dict(verrou="tenu"), "DCS.dossier": dict(verrou="tenu"), "DCS.erreur": dict(verrou="tenu"), "DCS.fige": dict(etat=ligne_etat(age=300), verrou="tenu"),
              "DCS.illisible": dict(verrou="absent"), "DCS.sans": dict(verrou="tenu"), "DCS.cours": dict(etat=ligne_etat(), verrou="tenu"), "DCS.arret": dict(verrou="libre")})
rrlog_noyau(m, "DCS.attend", "1.7.1")
os.makedirs(m.chemin("DCS.dossier", "Logs", "ReadyRoom"), exist_ok=True)
os.symlink(os.path.join(m.racine, "nulle-part"), m.chemin("DCS.dossier", "Logs", "ReadyRoom", "etat"))
ecrire(m.chemin("DCS.erreur", "Logs", "ReadyRoom", "etat", "erreur.txt"), erreur_hook().encode())
os.makedirs(m.chemin("DCS.illisible", "Logs", "dcs.log"))
for k in ("DCS.cours", "DCS.arret"):
    ecrire(m.chemin(k, "Logs", "ReadyRoom", "etat", "erreur.txt"), erreur_hook().encode())
    rrlog_noyau(m, k, "1.7.1")
m.lancer()
I = instances_de(posts(s)[0]["json"]) if posts(s) else {}
ok = (m.rc == 0 and len(I) == 8 and all(I[k]["etat"] == "inconnu" and I[k].get("cause") == v for k, v in CAUSES.items())
      and all("cause" not in I[k] and I[k]["etat"] != "inconnu" for k in ("DCS.cours", "DCS.arret")))
ajoute("etat : la cause d'un état inconnu part avec l'état (1.10.0)", "six instances inconnues, une par cause ; en cours et arrêtée : pas de clé « cause », même avec un erreur.txt frais et un ancien enregistrement",
       {k: (v["etat"], v.get("cause")) for k, v in I.items()}, ok)
s.arreter()

s, m = canal(instances={"DCS.a": dict(etat=None, verrou="tenu")}, pendant=lambda m: ecrire(m.chemin("DCS.a", "Logs", "ReadyRoom", "etat", "erreur.txt"), erreur_hook().encode()))
causes = [p_["json"]["instances"][0].get("cause") for p_ in posts(s)]
ajoute("etat : la cause entre dans la signature (1.10.0)", "seule la cause change (sans-fichier puis erreur-hook) : un POST de plus pendant le canal, puis son id dans l'en-tête",
       f"{causes} ; {entetes_etat(s)}", causes == ["sans-fichier", "erreur-hook"] and entetes_etat(s)[-1] == "etat-2")
s.arreter()

# ================================================================== la version de l'agent, instance par instance (1.11.0)
POSE = NOUVELLE[len("RRA-V"):]


def noyau_pose(m, inst, age_s=0):
    p_ = m.chemin(inst, "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")
    ecrire(p_, lire(os.path.join(RACINE, "readyroom_agent_noyau.lua")))
    t_ = time.time() - age_s
    os.utime(p_, (t_, t_))


def enregistrement(m, inst, noyau, age_s):
    ecrire(m.chemin(inst, "Logs", "ReadyRoom", "rr_20261223-100000_A.rrlog"), ("H\trrlog\t6\t%s\tM\tC\t1985-06-15\t0\t%s\tr\t1\nF\tx\t1\tfin\t\t\n" % (noyau, iso(-age_s))).encode())


def api(m, inst, noyau, age_s=0):
    ecrire(m.chemin(inst, "Logs", "ReadyRoom", "etat", "api.txt"), ("\t".join(["RRAPI", "1", iso(-age_s), noyau, "Sim=1", "fin"]) + "\n").encode())


def versions_de(i):
    return (i.get("agent_service", "absente"), i.get("agent_pose", "absente"), i.get("agent_attend", "absente"))


s = serveur()
m = Monde(s, {"DCS.ancien": dict(etat=ligne_etat(), verrou="tenu"), "DCS.arret": dict(verrou="libre"), "DCS.jour": dict(etat=ligne_etat(), verrou="tenu"),
              "DCS.echec": dict(etat=ligne_etat(), verrou="tenu"), "DCS.rien": dict(etat=ligne_etat(), verrou="tenu")})
for k in ("DCS.ancien", "DCS.arret", "DCS.jour"):
    noyau_pose(m, k)
    enregistrement(m, k, "1.9.0", 3600)
api(m, "DCS.jour", POSE)
noyau_pose(m, "DCS.echec", age_s=600)
enregistrement(m, "DCS.echec", "1.9.0", 300)
m.lancer()
I = instances_de(posts(s)[0]["json"]) if posts(s) else {}
vu = {k: versions_de(v) for k, v in I.items()}
ajoute("etat : la version de l'agent, instance par instance (1.11.0)", "trois clés par instance, case « Piloter le serveur » non cochée : noyau ancien en service (mission), DCS arrêté (demarrage), à jour (null), mission commencée après la pose avec l'ancien noyau (echec), ni noyau posé ni source (null)",
       vu, m.rc == 0 and vu == {"DCS.ancien": ("1.9.0", POSE, "mission"), "DCS.arret": (None, POSE, "demarrage"), "DCS.jour": (POSE, POSE, None), "DCS.echec": ("1.9.0", POSE, "echec"), "DCS.rien": (None, None, None)}
       and all("pilotable" not in i for i in I.values()))
s.arreter()


def nouveau_chargement(m):
    noyau_pose(m, "DCS.a", age_s=600)
    api(m, "DCS.a", POSE)


s, m = canal(instances={"DCS.a": dict(etat=ligne_etat("en-cours", joueurs=1), verrou="tenu")}, pendant=nouveau_chargement)
vu = [versions_de(p_["json"]["instances"][0]) for p_ in posts(s)]
ajoute("etat : les versions entrent dans la signature (1.11.0)", "le noyau posé puis chargé pendant le canal : un POST de plus, puis son id dans l'en-tête",
       f"{vu} ; {entetes_etat(s)}", vu == [(None, None, None), (POSE, POSE, None)] and entetes_etat(s)[-1] == "etat-2")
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

# ================================================================== le rapport de diagnostic (1.10.0) : readyroom_diagnostic.ps1 joue seul (essai_diag.ps1)
DIAG_HOTE = "rr.bench.example"
DIAG_UCID = "0123456789abcdef0123456789abcdef"
DIAG_TETE = "2026-12-24 10:00:00.000 INFO    READYROOM (Main): "          # le debut d'une ligne de dcs.log ecrite par l'agent


class Rapport:
    """Un paquet, une racine Saved Games et un profil ; lancer() joue essai_diag.ps1 avec un environnement qui nomme le compte et la machine."""

    def __init__(self):
        self.racine = tempfile.mkdtemp(prefix="rrdiag_")
        TMPS.append(self.racine)
        self.paquet = os.path.join(self.racine, "paquet diag")
        self.saved = os.path.join(self.racine, "saved")
        self.profil = os.path.join(self.racine, "profil", "Jean Dupont")
        os.makedirs(self.profil)
        os.makedirs(self.saved)
        for rel, o in fichiers_release(NOUVELLE, 1).items():
            ecrire(os.path.join(self.paquet, rel), o)
        self.config = os.path.join(self.paquet, "envoi", "readyroom_envoi.json")
        self.journal = os.path.join(self.paquet, "envoi", "readyroom_envoi.log")
        ecrire(self.config, json.dumps({"adresse": "https://%s:8443/api/agent/rrlog" % DIAG_HOTE, "jeton": JETON, "dossier": self.chemin("DCS.a", "Logs", "ReadyRoom"), "saved_games": self.saved}).encode())

    def chemin(self, inst, *p):
        return os.path.join(self.saved, inst, *p)

    def instance(self, nom):
        ecrire(self.chemin(nom, "Scripts", "Hooks", "readyroom_agent.lua"), lire(os.path.join(RACINE, "readyroom_agent.lua")))
        ecrire(self.chemin(nom, "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua"), lire(os.path.join(RACINE, "readyroom_agent_noyau.lua")))
        os.makedirs(self.chemin(nom, "Logs", "ReadyRoom", "etat"), exist_ok=True)

    def log(self, nom, lignes_):
        ecrire(self.chemin(nom, "Logs", "dcs.log"), ("\n".join(lignes_) + "\n").encode("utf-8"))

    def lancer(self, mode="rapport", module=None, **kw):
        if module is not None:
            ecrire(os.path.join(self.paquet, "envoi", "readyroom_diagnostic.ps1"), module)
        sc = {"mode": mode, "paquet": self.paquet, "racine": RACINE, "config": self.config, "journal": self.journal, "comptes": [], "profils": []}
        sc.update(kw)
        ecrire(os.path.join(self.racine, "scenario.json"), json.dumps(sc).encode())
        sortie_ = os.path.join(self.racine, "sortie.json")
        if os.path.exists(sortie_):
            os.remove(sortie_)
        p_ = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", os.path.join(ici, "essai_diag.ps1"), os.path.join(self.racine, "scenario.json"), sortie_], capture_output=True, timeout=200,
                            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.profil, "USERNAME": "compteenv", "COMPUTERNAME": "MACHINE-ENV", "USERDOMAIN": "DOMAINEENV",
                                 "TMPDIR": tempfile.gettempdir(), "DOTNET_NOLOGO": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "LANG": "C.UTF-8"})
        if not os.path.exists(sortie_):
            return {"erreur": (p_.stdout + p_.stderr).decode("utf-8", "replace")[-1500:], "texte": ""}
        r_ = json.loads(lire(sortie_, "r").lstrip("\ufeff"))
        r_.setdefault("texte", "")
        return r_


def sections(texte):
    """{titre : [lignes]} du rapport."""
    res, titre = {}, ""
    for l in texte.split("\r\n"):
        if l.startswith("## ") or l.startswith("### "):
            titre = l
            res[titre] = []
        elif titre and l:
            res[titre].append(l)
    return res


# ---- le contenu (contrat §1), les secrets (D2), une piece tenue ou absente (D4)
R = Rapport()
for n_ in ("DCS.a", "DCS.b", "DCS.c"):
    R.instance(n_)
hote_machine = socket.gethostname()
SECRETS = {
    "jeton": JETON, "jeton en minuscules": JETON.lower(), "mot de passe =": "Secr3tA", "json": "Secr3tB", "serverSettings": "Secr3tC", "--password": "Secr3tD", "pwd:": "Secr3tE",
    "mot de passe :": "Secr3tF", "PGPASSWORD": "Secr3tG", "adresse avec identifiants": "Secr3tH", "Bearer": "Secr3tI",
    "IPv4": "203.0.113.45", "IPv4 à zéros": "010.001.002.003", "IPv6": "2001:db8:85a3::8a2e:370:7334", "IPv6 locale": "fe80::1ff:fe23:4567:890a", "IPv6 mixte": "192.0.2.1",
    "UCID": DIAG_UCID, "empreinte": "ab" * 32, "profil": R.profil, "profil Windows": "Prenom Nom", "profil Windows /": "autrecompte",
    "compte (environnement)": "compteenv", "compte (tâche)": "comptetache", "compte donné": "comptedonne", "machine (environnement)": "MACHINE-ENV", "domaine": "DOMAINEENV",
    "joueur d'un .rrlog": "PILOTENOM", "ligne sans la balise": "HORSBALISE",
}
if len(hote_machine) >= 5:
    SECRETS["machine (système)"] = hote_machine
charge = ["jeton %s et %s" % (JETON, JETON.lower()), "password=Secr3tA", '{"password": "Secr3tB"}', '["password"] = "Secr3tC",', "outil --password Secr3tD fin", "pwd: Secr3tE", "mot de passe : Secr3tF",
          "PGPASSWORD=Secr3tG", "https://user:Secr3tH@autre.example/x", "Authorization: Bearer Secr3tI", "de 203.0.113.45:10308 et 010.001.002.003",
          "de [2001:db8:85a3::8a2e:370:7334]:80, fe80::1ff:fe23:4567:890a%12 et ::ffff:192.0.2.1.", "ucid " + DIAG_UCID + " sha " + "ab" * 32,
          "fichier " + R.profil + "/Saved Games/x", r"fichier C:\Users\Prenom Nom\Saved Games\x", "fichier C:/Users/autrecompte/x",
          "compte compteenv, COMPTETACHE, comptedonne sur MACHINE-ENV du domaine DOMAINEENV", "machine " + hote_machine]
TEMOINS = ["à 10:11:12, DCS 2.9.12.5736, Windows 10.0.17763, passe : debut, compass. Foo::bar", "core 1.10.0 https://%s:8443/api/agent/rrlog" % DIAG_HOTE]
R.log("DCS.a", ["2026-12-24 10:00:00.000 INFO    READYROOM (Main): [READYROOM] " + c_ for c_ in charge + TEMOINS] + ["HORSBALISE autre ligne de DCS 10.9.8.7"])
R.log("DCS.b", [DIAG_TETE + "[READYROOM] tenu"])
os.remove(R.journal) if os.path.exists(R.journal) else None
ecrire(R.journal, ("\n".join("2026-12-24T10:00:00Z\tperiodique\t-\t" + c_ for c_ in charge) + "\n").encode("utf-8"))
ecrire(R.chemin("DCS.a", "Logs", "ReadyRoom", "etat", "etat.txt"), ligne_etat("en-pause", mission="Mission du banc").encode())
ecrire(R.chemin("DCS.a", "Logs", "ReadyRoom", "etat", "api.txt"), b"RRAPI\t1\t2026-12-01T10:00:00Z\t1.10.0\tSim=1\tDCS=1\tfin\n")
ecrire(R.chemin("DCS.b", "Logs", "ReadyRoom", "etat", "erreur.txt"), erreur_hook(etape="ouverture", message=R.profil + "/x refuse de 203.0.113.45").encode())
ecrire(R.chemin("DCS.a", "Logs", "ReadyRoom", "rr_20261224-090000_M.rrlog"), b"H\trrlog\t6\t1.9.0\tM\nJ\t1\tx\tconnexion\t2\tPILOTENOM\t" + DIAG_UCID.encode() + b"\t2\t\n")
verrou_b = open(R.chemin("DCS.b", "Logs", "dcs.log"), "ab")
fcntl.flock(verrou_b, fcntl.LOCK_EX)
u = R.lancer(comptes=["DOM\\comptedonne"], tache={"compte": "DOMAINEENV\\comptetache", "arguments": '-NoProfile -File "' + R.profil + '/envoi/readyroom_envoi.ps1"'})
fcntl.flock(verrou_b, fcntl.LOCK_UN)
verrou_b.close()
t_ = u["texte"]
S = sections(t_)
fuites = sorted(k for k, v in SECRETS.items() if v.lower() in t_.lower())
ajoute("diagnostic : aucun secret (D2, contrat)", "%d secrets semés dans dcs.log, readyroom_envoi.log, erreur.txt, la tâche, la configuration et un .rrlog : aucun dans le rapport ; « [masque] » à leur place" % len(SECRETS),
       f"erreur {u['erreur'] or 'aucune'} ; fuites {fuites or 'aucune'} ; {t_.count('[masque]')} masques", not u["erreur"] and not fuites and t_.count("[masque]") > 30)
temoins = [x for x in ("à 10:11:12, DCS 2.9.12.5736, Windows 10.0.17763, passe : debut, compass. Foo::bar", "core 1.10.0 https://%s:8443/api/agent/rrlog" % DIAG_HOTE,
                       "adresse: https://%s:8443/api/agent/rrlog" % DIAG_HOTE, "token set: yes", "Mission du banc") if x not in t_]
ajoute("diagnostic : le filtre ne masque pas le reste (D2)", "heures, versions, « passe : debut » et la mission restent ; l'adresse https de la Ready Room garde son hôte", f"manquent {temoins or 'aucun'}", not temoins)
a_, b_, c_ = [S.get("## Instance DCS." + x, []) for x in "abc"]
journal_a = S.get("### [READYROOM] lines of dcs.log of DCS.a", [])
fichiers_a = S.get("### Files in Logs\\ReadyRoom of DCS.a (40 most recent)", [])
tache_ = S.get("## Scheduled task", [])
manque = [x for x, ok_ in (
    ("versions", "package: " + NOUVELLE in S.get("## Versions", []) and any(l.startswith("upload script: v1.11.0") for l in S.get("## Versions", [])) and any(l.startswith("PowerShell: ") for l in S.get("## Versions", []))),
    ("réglages", "token set: yes" in S.get("## Agent settings (readyroom_envoi.json)", []) and not any(l.startswith("jeton") for l in S.get("## Agent settings (readyroom_envoi.json)", []))),
    ("tâche", "state: Ready" in tache_ and "runs as the account that built this report: no" in tache_ and "last result: 267009" in tache_ and "last run (UTC): 2026-12-24T08:00:00Z" in tache_ and "next run (UTC): -" in tache_),
    ("journal", len(S.get("## Upload log (readyroom_envoi.log, last 300 lines)", [])) == len(charge)),
    ("instances", "found: 3" in S.get("## Instances with the agent", [])),
    ("a : état", "state: en-pause" in a_ and "mission: Mission du banc" in a_ and "players: 3" in a_ and any(l.startswith("dcs.log: free, last write ") for l in a_) and "agent: core " + NOUVELLE[5:] + ", loader 1, mode complet" in a_),
    ("a : versions", "agent_pose: " + NOUVELLE[5:] in a_ and "agent_service: 1.10.0" in a_ and "agent_attend: mission" in a_),
    ("a : fichiers d'état", any(l.startswith("etat.txt: RRETAT | 1 | ") for l in a_) and "erreur.txt: absent" in a_ and any(l.startswith("api.txt: RRAPI | 1 | ") for l in a_) and "core version of the last recording: 1.9.0" in a_),
    ("a : fichiers", len(fichiers_a) == 1 and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ  \d+  rr_20261224-090000_M\.rrlog", fichiers_a[0]) is not None),
    ("a : lignes", len(journal_a) == len(charge) + len(TEMOINS)),
) if not ok_]
ajoute("diagnostic : le contenu (D1, contrat §1)", "versions, réglages sans le jeton, tâche, journal d'envoi, et par instance : état, etat.txt, erreur.txt, api.txt, verrou et date de dcs.log, lignes [READYROOM], fichiers (date, taille, nom), noyau du dernier .rrlog",
       f"manquent {manque or 'aucun'} ; {a_[:4]}", not manque)
tenu = S.get("### [READYROOM] lines of dcs.log of DCS.b", [])
ok = (not u["erreur"] and tenu == ["unreadable: IOException"] and "state: inconnu" in b_ and "cause: erreur-hook" in b_ and any(l.startswith("erreur.txt: RRERREUR | 1 | ") for l in b_)
      and S.get("### [READYROOM] lines of dcs.log of DCS.c", []) == ["no dcs.log"] and "state: dcs-arrete" in c_ and "dcs.log: absent" in c_)
ajoute("diagnostic : pièce tenue ou absente (D4)", "dcs.log tenu : sa section dit le type d'erreur, l'état (inconnu, sa cause) et le reste se font ; absent : « no dcs.log »", f"{tenu} ; {b_[:3]} ; {c_[:3]}", ok)

# ---- un dcs.log de 50 Mio (D1, D4)
R = Rapport()
R.instance("DCS.a")
bloc = ("2026-12-24 10:00:00.000 INFO    autre ligne de DCS " + "x" * 200 + "\n").encode() * 4000          # environ 1 Mio
with open(R.chemin("DCS.a", "Logs", "dcs.log"), "wb") as f:
    f.write("".join(DIAG_TETE + "[READYROOM] TETE-%d\n" % i for i in range(1, 31)).encode())
    for i in range(58):
        f.write(bloc)
        if i == 20:
            f.write((DIAG_TETE + "[READYROOM] MILIEU\n").encode())
    f.write("".join(DIAG_TETE + "[READYROOM] FIN-%d\n" % i for i in range(1, 101)).encode())
taille = os.path.getsize(R.chemin("DCS.a", "Logs", "dcs.log"))
u = R.lancer()
j_ = sections(u["texte"]).get("### [READYROOM] lines of dcs.log of DCS.a", [])
attendu_j = [DIAG_TETE + "[READYROOM] TETE-%d" % i for i in range(1, 21)] + ["[30 lines skipped]"] + [DIAG_TETE + "[READYROOM] FIN-%d" % i for i in range(21, 101)]
ok = not u["erreur"] and taille > 50 * 1048576 and j_ == attendu_j and u.get("secondes", 99) < 20 and "incomplete" not in u["texte"]
ajoute("diagnostic : dcs.log de 50 Mio (D1, D4)", "le premier Mio et les 16 derniers : les 20 premières et les 80 dernières lignes [READYROOM], la ligne du milieu hors des deux plages ; moins de 20 s",
       f"{taille // 1048576} Mio ; {u.get('secondes')} s ; {len(j_)} lignes ; {j_[19:22]}", ok)

# ---- 256 Kio (D3), 32 instances au plus
R = Rapport()
for i in range(34):
    n_ = "DCS.i%02d" % i
    R.instance(n_)
    R.log(n_, [DIAG_TETE + "[READYROOM] %s ligne %d " % (n_, k) + "mot " * 700 for k in range(99)] + [DIAG_TETE + "[READYROOM] %s derniere" % n_])
ecrire(R.config, json.dumps({"adresse": "https://%s/api/agent/rrlog" % DIAG_HOTE, "jeton": JETON, "dossier": R.chemin("DCS.i00", "Logs", "ReadyRoom"), "saved_games": R.saved}).encode())
ecrire(R.journal, "".join("2026-12-24T10:00:00Z\tperiodique\t-\tjournal %d\n" % k for k in range(400)).encode())
u = R.lancer()
t_ = u["texte"]
S = sections(t_)
octets = len(t_.encode("utf-8"))
titres = [x for i in range(32) for x in ("## Instance DCS.i%02d" % i, "### Files in Logs\\ReadyRoom of DCS.i%02d (40 most recent)" % i, "### [READYROOM] lines of dcs.log of DCS.i%02d" % i) if x not in S]
dernieres = [i for i in range(32) if "[READYROOM] DCS.i%02d derniere" % i not in t_]
note = [l for l in t_.split("\r\n") if l.startswith("cut to fit 256 KiB: ")]
ok = (not u["erreur"] and octets <= 262144 and octets > 200000 and not titres and not dernieres and len(note) == 1 and "found: 32" in S.get("## Instances with the agent", [])
      and "## Instance DCS.i32" not in S and "DCS.i00 ligne 0 " not in t_ and "journal 399" in t_)
ajoute("diagnostic : 256 Kio au plus (D3), 32 instances (D1)", "34 instances aux longues lignes : 32 reprises, les plus vieilles lignes de journal coupées, aucune section, une ligne le dit, la dernière ligne de chacune reste",
       f"erreur {u['erreur'] or 'aucune'} ; {octets} octets ; sections manquantes {titres[:3]} ; dernières lignes manquantes {dernieres[:3]} ; {note}", ok)

# ---- 20 s au plus, puis incomplet ; le filtre en panne ne rend rien
R = Rapport()
R.instance("DCS.a")
R.log("DCS.a", [DIAG_TETE + "[READYROOM] x"])
texte_module = lire(os.path.join(ENVOI, "readyroom_diagnostic.ps1"))
court, n_ = re.subn(rb"(?m)^\$script:DiagDureeS = 20 ", b"$script:DiagDureeS = 0 ", texte_module)
assert n_ == 1
u = R.lancer(module=court)
ok = not u["erreur"] and "incomplete: the 0 s limit was reached" in u["texte"] and "## Instance DCS.a" not in u["texte"] and "## Versions" in u["texte"]
ajoute("diagnostic : borne de durée (D4)", "borne atteinte (0 s ici, 20 s en vrai) : le rapport part sans les instances restantes et dit qu'il est incomplet", f"{u['erreur'] or u['texte'][:200]!r}", ok)
u = R.lancer(module=texte_module + b"\nfunction Protect-DiagTexte { throw 'panne du banc' }\n")
ajoute("diagnostic : le filtre échoue, rien ne sort (D2)", "une erreur, aucun texte", f"erreur {u['erreur']!r} ; texte {len(u['texte'] or '')}", u["erreur"] == "panne du banc" and not u["texte"])

# ---- jamais a travers un lien
R = Rapport()
ecrire(R.journal, b"x\n")
dehors = os.path.join(R.racine, "dehors")
ecrire(os.path.join(dehors, "Logs", "dcs.log"), b"[READYROOM] AUTRECOTE\n")
ecrire(os.path.join(dehors, "Logs", "ReadyRoom", "AUTRECOTE.rrlog"), b"H\trrlog\t6\t1.7.0\n")
ecrire(os.path.join(dehors, "Logs", "ReadyRoom", "etat", "etat.txt"), b"AUTRECOTE\n")
for n_ in ("DCS.logs", "DCS.etat", "DCS.log"):
    R.instance(n_)
shutil.rmtree(R.chemin("DCS.logs", "Logs"))
os.symlink(os.path.join(dehors, "Logs"), R.chemin("DCS.logs", "Logs"))
os.rmdir(R.chemin("DCS.etat", "Logs", "ReadyRoom", "etat"))
os.symlink(os.path.join(dehors, "Logs", "ReadyRoom", "etat"), R.chemin("DCS.etat", "Logs", "ReadyRoom", "etat"))
os.symlink(os.path.join(dehors, "Logs", "dcs.log"), R.chemin("DCS.log", "Logs", "dcs.log"))
os.symlink(os.path.join(dehors, "Logs", "ReadyRoom", "AUTRECOTE.rrlog"), R.chemin("DCS.log", "Logs", "ReadyRoom", "lien.rrlog"))
ecrire(os.path.join(dehors, "journal"), b"AUTRECOTE\n")
os.remove(R.journal)
os.symlink(os.path.join(dehors, "journal"), R.journal)
u = R.lancer()
S = sections(u["texte"])
ok = (not u["erreur"] and "AUTRECOTE" not in u["texte"] and S.get("## Upload log (readyroom_envoi.log, last 300 lines)") == ["link: not read"]
      and S.get("### [READYROOM] lines of dcs.log of DCS.logs") == ["link: not read"] and S.get("### [READYROOM] lines of dcs.log of DCS.log") == ["link: not read"]
      and S.get("### Files in Logs\\ReadyRoom of DCS.log (40 most recent)") == ["empty"] and any(l.startswith("etat folder: a link") for l in S.get("## Instance DCS.etat", [])))
ajoute("diagnostic : ni lien ni jonction (D1)", "Logs, etat, dcs.log, un fichier de Logs\\ReadyRoom ou le journal d'envoi qui sont des liens : rien n'est lu de l'autre côté", f"{u['erreur'] or 'aucune erreur'} ; AUTRECOTE présent : {'AUTRECOTE' in u['texte']}", ok)

# ---- addendum 2, D2 : les noms du compte et de la machine
R = Rapport()
cas = []
for nom_c in ("dcs", "DCS", "benjamin", "srv"):
    n_ = nom_c
    chemins_ = [r"C:\Users\%s\Saved Games\x" % n_, r'"C:\\Users\\%s\\x"' % n_, "C:/Users/%s/x" % n_, r"\\serveur\Users\%s\x" % n_, r"relatif \Utilisateurs\%s" % n_,
                r"D:\Documents and Settings\%s\x" % n_, "partage \\\\%s\\dossier" % n_, '"\\\\\\\\%s\\\\partage"' % n_]
    produits = r"dcs.log, DCS.server, C:\Jeux\Saved Games\DCS\Logs et " + '"Saved Games\\\\DCS\\\\Logs"'
    mots_ = "DCS.benjamin benjamin_2 benjamin-3 BENJAMIN benjamins"
    u = R.lancer(mode="filtre", textes=chemins_ + [produits, mots_], jetons=[], hote="", comptes=[nom_c], profils=[])
    t_ = u["texte"] if isinstance(u["texte"], list) else []
    if len(t_) != len(chemins_) + 2:
        cas.append((nom_c, False, u.get("erreur")))
        continue
    clairs = [x for x in t_[:len(chemins_)] if re.search(r"(?i)(Users|Utilisateurs|Settings)[\\/]+%s\b" % nom_c, x) or re.search(r"(?i)\\\\%s\\" % nom_c, x)]
    ok = not clairs and all("[masque]" in x for x in t_[:len(chemins_)])
    if nom_c == "benjamin":
        ok = ok and t_[-1] == "DCS.[masque] [masque]_2 [masque]-3 [masque] benjamins" and t_[-2] == produits
    else:
        ok = ok and t_[-2] == produits and t_[-1] == mots_
    cas.append((nom_c, ok, f"en clair {clairs} ; {t_[-2:]} ; {t_[:len(chemins_)]}"))
ajoute("diagnostic : noms du compte et de la machine (addendum 2)", "comptes dcs, DCS, benjamin, srv : aucun \\Users\\<nom> ni \\\\<nom>\\ en clair ; dcs.log, DCS.server et Saved Games\\DCS lisibles ; DCS.benjamin et benjamin_2 masqués (mot entier)",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

R = Rapport()
ecrire(R.config, json.dumps({"adresse": "https://%s/api/agent/rrlog" % DIAG_HOTE, "jeton": JETON, "dossier": r"C:\Users\benjamin\Saved Games\DCS.server\Logs\ReadyRoom",
                             "saved_games": "C:\\Users\\benjamin\\Saved Games"}).encode())
ecrire(R.journal, "2026-12-24T10:00:00Z\tperiodique\t-\tinstance DCS.benjamin de benjamin, puis autrenom et autrenom_2, dcs.log\n".encode())
u = R.lancer(tache={"compte": "SYSTEM", "arguments": r'-NoProfile -File "D:\Profils\Users\autrenom\envoi\readyroom_envoi.ps1"'})
t_ = u["texte"]
ok = not u["erreur"] and "benjamin" not in t_.lower() and "autrenom" not in t_.lower() and "DCS.[masque]" in t_ and "dcs.log" in t_
ajoute("diagnostic : les noms lus dans les chemins (addendum 2)", "tâche sous SYSTEM, saved_games sous C:\\Users\\benjamin : « benjamin » nulle part ; de même le nom qui suit \\Users\\ dans la commande de la tâche",
       f"{u['erreur'] or 'aucune erreur'} ; {[l for l in t_.split(chr(10)) if 'benjamin' in l.lower() or 'autrenom' in l.lower()][:3]}", ok)

# ---- IPv6 collees, mot de passe sans guillemets, reponse inattendue
R = Rapport()
entrees = ["a 2001:db8:1:2:3:4:5:6:10308 b", "a face:2001:db8:1:2:3:4:5:6 b", "a [2001:db8::1]:10308 b", "a ::ffff:10.1.2.3 b", "a 2001:db8::1:10308 b", "a 12:34:56 b 2026-12-24T12:34:56Z",
           "password=ab;cd,ef\tgh} fin", "pont:reponse inattendue : J 5.000 connexion PSEUDOTEMOIN ucid\nligne suivante"]
attendus = ["a [masque] b", "a [masque] b", "a [[masque]]:10308 b", "a [masque] b", "a [masque] b", "a 12:34:56 b 2026-12-24T12:34:56Z", "password=[masque]", "pont:reponse inattendue : [masque]\nligne suivante"]
u = R.lancer(mode="filtre", textes=entrees, jetons=[], hote="", comptes=[], profils=[])
ecarts = [(a, b) for a, b, c in zip(entrees, u["texte"], attendus) if b != c]
ajoute("diagnostic : IPv6 collées, mot de passe, réponse inattendue (addendum 2)", "IPv6 avec port sans crochets ou groupe collé : tout le bloc masqué, une heure intacte ; mot de passe sans guillemets : jusqu'à la fin de la ligne ; rien après « reponse inattendue : »",
       f"{u['erreur'] or 'aucune erreur'} ; écarts {ecarts or 'aucun'}", not u["erreur"] and len(u["texte"]) == len(attendus) and not ecarts)
u = R.lancer(mode="filtre", textes=["x"], jetons=[], hote="", comptes=[], profils=[], module=lire(os.path.join(ENVOI, "readyroom_diagnostic.ps1")).replace(
    b"    $m = $script:DiagMasque\r\n", b"    $m = $script:DiagMasque\r\n    Write-Error 'panne non terminante'\r\n", 1) if b"\r\n" in lire(os.path.join(ENVOI, "readyroom_diagnostic.ps1")) else
    lire(os.path.join(ENVOI, "readyroom_diagnostic.ps1")).replace(b"    $m = $script:DiagMasque\n", b"    $m = $script:DiagMasque\n    Write-Error 'panne non terminante'\n", 1))
ajoute("diagnostic : une erreur non terminante dans le filtre (addendum 2)", "$ErrorActionPreference = 'Stop' dans le filtre : aucun texte ne sort", f"erreur {u['erreur']!r} ; texte {u['texte']!r}",
       u["erreur"] == "panne non terminante" and not u["texte"])

# ---- addendum 2, D1 : seules les lignes de l'agent
R = Rapport()
R.instance("DCS.a")
agent_ = [DIAG_TETE + "[READYROOM] avec fil", "2026-12-24 10:00:01.000 WARNING READYROOM: [READYROOM] sans fil", "2026-12-24 10:00:02.000 ERROR   READYROOM (12345): [READYROOM] autre fil"]
R.log("DCS.a", [agent_[0], "2026-12-24 10:00:00.500 INFO    Scripting (Main): joueur [READYROOM]PseudoSeme connecte", agent_[1],
                "2026-12-24 10:00:01.500 INFO    NET (Main): [READYROOM] PseudoSeme2: bonjour", "[READYROOM] PseudoSeme3 sans date",
                "2026-12-24 10:00:01.700 INFO    NET (Main): PseudoSeme4 READYROOM (Main): [READYROOM] imite", agent_[2]])
u = R.lancer()
j_ = sections(u["texte"]).get("### [READYROOM] lines of dcs.log of DCS.a", [])
ok = not u["erreur"] and j_ == agent_ + ["[4 lines of another form left out]"] and "PseudoSeme" not in u["texte"]
ajoute("diagnostic : seules les lignes de l'agent (addendum 2)", "date, heure, niveau, source READYROOM, [READYROOM : reprises ; un pseudo ou un message qui contient [READYROOM] : jamais repris, compté", f"{j_}", ok)

# ---- addendum 2, D1 : journal sature, borne de temps a presque rien
R = Rapport()
R.instance("DCS.a")
R.log("DCS.a", [DIAG_TETE + "[READYROOM] ANCIENNE-%d" % i for i in range(3000)] + [DIAG_TETE + "[READYROOM] LA-DERNIERE"] + ["2026-12-24 10:00:00.000 INFO    autre ligne"] * 50)
u = R.lancer(mode="lignes", log=R.chemin("DCS.a", "Logs", "dcs.log"), duree_s=0)
t_ = u["texte"] if isinstance(u["texte"], list) else []
ok = not u["erreur"] and DIAG_TETE + "[READYROOM] LA-DERNIERE" in t_ and len(t_) <= 3 and any(l.startswith("[search stopped at the time limit") for l in t_)
ajoute("diagnostic : journal saturé, les plus récentes d'abord (addendum 2)", "borne de temps à 0 s : la dernière ligne de l'agent est dans le rapport, pas les vieilles à sa place, et la coupe est dite", f"{u['erreur'] or t_[:4]}", ok)

# ---- les versions : 1.10.0 est plus neuve que 1.9.0
u = R.lancer(mode="versions")
ajoute("diagnostic : 1.10.0 vue plus neuve que 1.9.0", "mise à jour (System.Version et la décision) : installer, jamais le retour à 1.9.0 ; assistant (Compare-Versions) : 1",
       f"{ {k: v for k, v in u.items() if k != 'texte'} }", u.get("ordre") == 1 and u.get("maj") == "installer" and u.get("retour") == "a-jour" and u.get("assistant") == 1)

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
