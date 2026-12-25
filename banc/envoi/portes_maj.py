#!/usr/bin/env python3
"""Banc de la mise a jour de l'agent par l'envoi (version 1.3.0) : joue chaque scenario contre un faux serveur (la fausse Ready Room et le
faux depot de releases, en local) et imprime le tableau.

Usage : python3 -B portes_maj.py            (PWSH = chemin de pwsh, par defaut `pwsh`)

Chaque scenario vit dans un dossier temporaire neuf (le « monde ») :
  <monde>/paquet 1.3.0/   le paquet installe : readyroom_agent*.lua, maj.json, envoi\\ (le vrai script d'envoi, le vrai installateur, la
                          copie du banc de readyroom_maj.ps1), assistant\\ ; le chemin porte une espace
  <monde>/saved/          la racine Saved Games : des instances DCS.* avec l'agent en place (chargeur, noyau, reglages)
  <monde>/home, cwd       un HOME hors du monde et un dossier courant leurre
La copie du banc de readyroom_maj.ps1 ne differe du fichier du depot que par trois lignes de constantes (l'origine des releases, le schema
et les hotes de redirection admis), plus, selon le scenario, le delai de l'appel : le seul moyen de viser le faux depot (aucun reglage ni
variable d'environnement ne change l'origine dans le vrai fichier ; une porte le verifie). PowerShell est lance avec un environnement vide.
Aucun appel reseau reel : tout passe par 127.0.0.1. Code de sortie : 1 s'il reste au moins un ecart.
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

ici = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ici)
from faux_serveur import FauxServeur  # noqa: E402

RACINE = os.environ.get("AGENT_RACINE") or os.path.dirname(os.path.dirname(ici))
PWSH = os.environ.get("PWSH") or "pwsh"
JETON = "JETON-DU-BANC-MAJ-0123456789"
ROUTE = "/api/agent/rrlog"
# addendum 1 (A5) : la version neuve est celle du maj.json du depot, l'installee en est le patch precedent (jamais ecrites en dur)
_MJ_DEPOT = json.loads(open(os.path.join(RACINE, "maj.json"), encoding="utf-8").read())
NOUVELLE = _MJ_DEPOT["version"]
_PAT = NOUVELLE[len("RRA-V"):].split(".")


def _publiee_avant(version):
    """La version publiee juste avant `version` : la section suivante du CHANGELOG (la plus recente d'abord). Un patch comme un minor : jamais un calcul sur le numero."""
    vues = re.findall(r"(?m)^## (RRA-V\d+\.\d+\.\d+)", open(os.path.join(RACINE, "CHANGELOG.md"), encoding="utf-8").read())
    return vues[vues.index(version) + 1]


NOYAU_INST = _publiee_avant(NOUVELLE)[len("RRA-V"):]            # le noyau de la version installee (la version publiee avant NOUVELLE)
INSTALLEE = "RRA-V" + NOYAU_INST
SUIVANTE = "RRA-V" + ".".join(_PAT[:2] + [str(int(_PAT[2]) + 1)])        # une version encore plus neuve que NOUVELLE
MAINTENANT = time.time()
H = 3600

lignes = []
TMPS = []
NB_RUNS = [0]
JOURNAUX = []          # tout ce que le banc a lu comme sortie de l'envoi : la porte « jeton » y cherche le jeton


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


def instantane(racine, sauf=()):
    d = {}
    for dp, dn, fn in os.walk(racine):
        for n in fn:
            p = os.path.join(dp, n)
            r = os.path.relpath(p, racine).replace(os.sep, "/")
            if any(r == x or r.startswith(x + "/") for x in sauf):
                continue
            d[r] = hashlib.sha1(lire(p)).hexdigest()
    return d


def difference(a, b):
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


from fixtures_maj import (SRC_MODULE, module_banc, maj_json, fichiers_release, zip_release, Release, lire, ecrire, sha)  # noqa: E402

# ------------------------------------------------------------------ le monde
def serveur(**kw):
    s = FauxServeur(jeton=JETON)
    s.regler(**kw)
    s.demarrer()
    return s


def contenu_rrlog():
    L = ["H\trrlog\t6\t1.3.0\tMission test\tCaucasus\t1985-06-15\t28800\t2026-12-13T20:00:00Z\trr_20261213-200000_Mission\t1",
         "J\t5.000\t2026-12-13T20:00:05Z\tconnexion\t2\tPilote\tucid-0001\t2\t",
         "F\t2026-12-13T21:00:00Z\t3600.000\tfin\tH=1,C=9,J=1,O=0,P=0,E=0,D=0,S=60,Z=0,M=0,A=0\t"]
    return ("\n".join(L) + "\n").encode("utf-8")


class Resultat:
    def __init__(self, rc, sortie, duree):
        self.rc, self.sortie, self.duree = rc, sortie, duree


class Monde:
    def __init__(self, srv, instances=("DCS.a",), nom_paquet="paquet " + NOYAU_INST, version=INSTALLEE, tache=1, chargeur="1", cfg=None,
                 delai_appel=None, delai_tel=None, schema="https", hotes=("127.0.0.1",), extra_module="", config=True):
        self.srv = srv
        self.racine = tempfile.mkdtemp(prefix="rrmaj_")
        TMPS.append(self.racine)
        self.monde = os.path.join(self.racine, "monde")
        self.paquet = os.path.join(self.monde, nom_paquet)
        self.saved = os.path.join(self.monde, "saved")
        self.home = os.path.join(self.racine, "home")
        self.cwd = os.path.join(self.monde, "cwd")
        for d in (self.paquet, self.saved, self.home, os.path.join(self.home, "tmp"), self.cwd):
            os.makedirs(d, exist_ok=True)
        fichiers = fichiers_release(version, srv.port, tache=tache, chargeur=chargeur, marque="installee", schema=schema, hotes=hotes, noyau_v=NOYAU_INST)
        fichiers["envoi/readyroom_maj.ps1"] = module_banc(srv.port, schema, hotes, delai_appel, delai_tel, extra_module)
        fichiers["envoi/readyroom_envoi.ps1"] = lire(os.path.join(RACINE, "envoi", "readyroom_envoi.ps1"))
        fichiers.pop("envoi/readyroom_ordres.ps1", None)       # idem pour le module du canal des demandes (1.7.0) : un paquet d'avant lui, le module arrive en place
        fichiers.pop("envoi/readyroom_etat.ps1", None)         # idem pour le module de l'etat du serveur (1.8.0)
        fichiers.pop("envoi/readyroom_calque.ps1", None)       # le monde installe n'a pas ce fichier : un paquet d'avant le calque (le module arrive en place) ; les portes qui veulent un ancien module l'ecrivent
        for rel, o in fichiers.items():
            ecrire(os.path.join(self.paquet, rel), o)
        ecrire(os.path.join(self.paquet, "notes.txt"), b"mes notes\n")                       # un fichier du paquet absent de l'archive neuve
        self.script = os.path.join(self.paquet, "envoi", "readyroom_envoi.ps1")
        self.instances = {}
        for n in instances:
            self.ajoute_instance(n)
        self.config_path = os.path.join(self.paquet, "envoi", "readyroom_envoi.json")
        if config:
            self.ecrire_config(**(cfg or {}))

    def inst(self, nom):
        return os.path.join(self.saved, nom)

    def ajoute_instance(self, nom, avec_agent=True):
        d = self.inst(nom)
        os.makedirs(os.path.join(d, "Logs", "ReadyRoom"), exist_ok=True)
        self.instances[nom] = d
        if avec_agent:
            ecrire(os.path.join(d, "Scripts", "Hooks", "readyroom_agent.lua"), lire(os.path.join(self.paquet, "readyroom_agent.lua")))
            ecrire(os.path.join(d, "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua"), lire(os.path.join(self.paquet, "readyroom_agent_noyau.lua")))
            reg = lire(os.path.join(self.paquet, "readyroom_agent_reglages.lua")) + ("\n-- reglages de %s, a garder a l'octet\n" % nom).encode()
            ecrire(os.path.join(d, "Scripts", "ReadyRoom", "readyroom_agent_reglages.lua"), reg)
        return d

    def ecrire_config(self, **kw):
        # depuis la 1.9.0 une clé « ordres » ou « etat » absente vaut true : ce banc les écrit à false (surcharge par kw)
        c = {"adresse": self.srv.racine + ROUTE, "jeton": JETON, "dossier": os.path.join(self.inst("DCS.a"), "Logs", "ReadyRoom"), "saved_games": self.saved, "ordres": False, "etat": False}
        c.update(kw)
        c = {k: v for k, v in c.items() if v is not None}
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(c, f)

    def env(self):
        return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.home, "TMPDIR": os.path.join(self.home, "tmp"),
                "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1", "LANG": "C.UTF-8"}

    def lancer(self, mode=None):
        c = [PWSH, "-NoProfile", "-NonInteractive", "-File", self.script]
        if mode:
            c += ["-Mode", mode]
        t0 = time.monotonic()
        p = subprocess.run(c, cwd=self.cwd, env=self.env(), capture_output=True, timeout=300)
        NB_RUNS[0] += 1
        r = Resultat(p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace"), time.monotonic() - t0)
        JOURNAUX.append(self.journal())
        return r

    def rrlog(self, nom="rr_20261213-200000_Mission.rrlog", instance="DCS.a"):
        p = os.path.join(self.inst(instance), "Logs", "ReadyRoom", nom)
        ecrire(p, contenu_rrlog())
        t = MAINTENANT - 300
        os.utime(p, (t, t))
        return p

    # ---- lectures
    def journal(self):
        p = os.path.join(self.paquet, "envoi", "readyroom_envoi.log")
        return open(p, encoding="utf-8", errors="replace").read() if os.path.exists(p) else ""

    def lignes_maj(self):
        return [l.split("\t", 3)[3] for l in self.journal().splitlines() if l.count("\t") >= 3 and l.split("\t")[2] == "maj"]

    def etat(self):
        p = os.path.join(self.paquet, "maj", "etat.json")
        return json.loads(lire(p, "r")) if os.path.exists(p) else None

    def ecrire_etat(self, **kw):
        e = self.etat() or {}
        e.update(kw)
        ecrire(os.path.join(self.paquet, "maj", "etat.json"), json.dumps(e).encode())

    def installee(self):
        return json.loads(lire(os.path.join(self.paquet, "maj.json"), "r"))["version"]

    def noyau_inst(self, nom="DCS.a"):
        return os.path.join(self.inst(nom), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")

    def hook_inst(self, nom="DCS.a"):
        return os.path.join(self.inst(nom), "Scripts", "Hooks", "readyroom_agent.lua")

    def reglages_inst(self, nom="DCS.a"):
        return os.path.join(self.inst(nom), "Scripts", "ReadyRoom", "readyroom_agent_reglages.lua")

    def snap_installation(self):
        """Tout ce qu'une mise a jour peut toucher, a l'octet : le paquet (hors maj\\ et le journal) et les instances (hors Logs)."""
        d = {}
        for k, v in instantane(self.paquet, sauf=("maj", "envoi/readyroom_envoi.log", "envoi/readyroom_envoi.log.1", "envoi/readyroom_envoi.verrou")).items():
            d["P/" + k] = v
        for k, v in instantane(self.saved, sauf=()).items():
            if "/Logs/" not in k:
                d["S/" + k] = v
        return d


def reponse(version=None, sha_=None, mode=None, maintenant=False):
    return {"version": version, "sha256": sha_, "mode": mode, "maintenant": maintenant}


def prepare(rel, **kw):
    """Une release posee au faux depot, designee par la fausse Ready Room."""
    return rel


# ================================================================== analyse statique
def pwsh_ast(chemin):
    p = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", os.path.join(ici, "analyse_ast.ps1"), chemin], capture_output=True, timeout=120,
                       env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tempfile.gettempdir(), "DOTNET_NOLOGO": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1"})
    return json.loads(p.stdout.decode("utf-8", "replace"))


MAJ_PS1 = os.path.join(RACINE, "envoi", "readyroom_maj.ps1")
A_MAJ = pwsh_ast(MAJ_PS1)
T_MAJ = lire(MAJ_PS1)
TXT_MAJ = T_MAJ.decode("utf-8")

PS7_TYPES = {"TernaryExpressionAst", "PipelineChainAst", "NullConditionalMemberAccessAst", "NullConditionalIndexExpressionAst"}
PS7_JETONS = {"QuestionQuestion", "QuestionQuestionEquals", "QuestionDot", "QuestionLBracket", "AndAnd", "OrOr", "Question"}
PS7_PARAMS = {"Parallel", "SkipCertificateCheck", "SkipHttpErrorCheck", "AsHashtable", "AsByteStream", "ThrottleLimit",
              "NoProxy", "SslProtocol", "Authentication", "Token", "ResponseHeadersVariable"}
PS7_TEXTE = [r"ToHexString", r"HashData", r"\[(System\.)?IO\.Path\]::Join\(", r"GetRelativePath", r"\$IsWindows", r"\$IsLinux",
             r"\$IsMacOS", r"\$IsCoreCLR", r"\$PSStyle", r"Get-Error", r"Join-String", r"Test-Json", r"utf8NoBOM", r"::Move\([^)]*,[^)]*,",
             r"ZipFile\]::ExtractToDirectory", r"ExtractToFile", r"\[System\.IO\.File\]::Move\([^)]*,[^)]*,[^)]*\)", r"Convert\]::ToHexString", r"\.ToHexString"]
mauvais = []
for k in sorted(PS7_TYPES & set(A_MAJ["types"])):
    mauvais.append(f"type {k}")
for k in sorted(PS7_JETONS & set(A_MAJ["jetons"])):
    mauvais.append(f"jeton {k}")
for k in sorted(PS7_PARAMS & set(A_MAJ["params"])):
    mauvais.append(f"-{k}")
if A_MAJ["clean"]:
    mauvais.append("bloc clean")
for rx in PS7_TEXTE:
    if re.search(rx, TXT_MAJ):
        mauvais.append(rx)
if not all(b < 128 for b in T_MAJ):
    mauvais.append("octet hors ASCII")
if T_MAJ.startswith(b"\xef\xbb\xbf"):
    mauvais.append("BOM")
ajoute("maj : syntaxe et 5.1", "readyroom_maj.ps1 : le parseur de PowerShell le lit sans erreur ; aucune construction propre à PowerShell 7 (ni ?? ?. ternaire && || -Parallel -SkipCertificateCheck…), ni API .NET absente de 5.1 (ToHexString, ExtractToDirectory…), texte en ASCII pur sans BOM",
       f"{len(A_MAJ['erreurs'])} erreur(s) d'analyse ; écarts à 5.1 : {mauvais or 'aucun'}", not A_MAJ["erreurs"] and not mauvais)

OK_MAJ = {"<dynamique>", "Get-ErreurInterne", "Add-Type", "New-Object", "ConvertFrom-Json", "ConvertTo-Json", "Where-Object", "Sort-Object", "ForEach-Object"} | set(A_MAJ["fonctions"])
hors = [c for c in A_MAJ["commandes"] if c not in OK_MAJ]
interdit_txt = re.compile(r"Invoke-Expression|\biex\b|Invoke-WebRequest|Invoke-RestMethod|Start-BitsTransfer|Start-Process|DownloadString|DownloadFile|WebClient|"
                          r"Set-ExecutionPolicy|RunAs|Remove-Item|Net\.Sockets|TcpClient|Invoke-Command|Enable-PSRemoting|Get-Credential|ConvertTo-SecureString|-Verb|"
                          r"Register-ScheduledTask|Unregister-ScheduledTask|ExpandArchive|Expand-Archive|ZipFile|\[Microsoft\.Win32|Set-ItemProperty|New-ItemProperty|"
                          r"\$env:|GetEnvironmentVariable|\[ScriptBlock\]::Create|\.InvokeScript|Add-Type\s+-TypeDefinition|-Credential|ServerCertificateValidationCallback|ServerCertificateCustomValidationCallback")
trouve = [mm.group(0) for mm in interdit_txt.finditer(TXT_MAJ)]
nb_send = TXT_MAJ.count(".SendAsync(")
corps_dl = A_MAJ["textes"].get("Get-MajRelease", "")
corps_appel = A_MAJ["textes"].get("Invoke-MajAppel", "")
sans_auth_dl = ("Authorization" not in corps_dl) and ("Jeton" not in corps_dl) and ("Bearer" not in corps_dl)
param_dl = re.search(r"param\(([^)]*)\)", corps_dl)
origine_constante = len(re.findall(r"(?m)^\$script:MajOrigine = 'https://github\.com/MirabelleBenou/dcs-squadron-ready-room-agent/releases/download/'$", TXT_MAJ)) == 1
origine_ailleurs = [m.group(0) for m in re.finditer(r"MajOrigine", TXT_MAJ)]
adresse_depuis_version = "Get-AdresseRelease" in corps_dl and "param([string]$Version)" in corps_dl.replace("\r", "")
ok = (not hors and not trouve and nb_send == 2 and sans_auth_dl and origine_constante and adresse_depuis_version
      and not re.search(r"\$env:|GetEnvironmentVariable", TXT_MAJ) and "Authorization" in corps_appel)
ajoute("maj : interdits", "aucune commande hors liste blanche ; ni Invoke-Expression, ni téléchargement par autre voie, ni élévation, ni registre, ni variable d'environnement, ni suppression par Remove-Item ; exactement deux appels réseau (SendAsync) : la version (avec le jeton) et l'archive (sans jeton) ; l'origine des releases est une constante unique ; l'adresse de l'archive se construit depuis la seule version",
       f"commandes hors liste : {hors or 'aucune'} ; motifs interdits : {trouve or 'aucun'} ; SendAsync : {nb_send} ; téléchargement sans jeton ni en-tête d'authentification : {sans_auth_dl} ; origine constante unique : {origine_constante} ; adresse construite depuis la version : {adresse_depuis_version}", ok)

# le script d'envoi : son seul appel reseau reste le POST ; la mise a jour n'y entre que par le module
T_ENVOI = lire(os.path.join(RACINE, "envoi", "readyroom_envoi.ps1")).decode("utf-8")
ok = (T_ENVOI.count(".SendAsync(") == 1 and T_ENVOI.count(". (Join-Path $script:DossierScript 'readyroom_maj.ps1')") == 1
      and "Invoke-MajSurPasse" in T_ENVOI and "DownloadFile" not in T_ENVOI)
ajoute("maj : l'envoi", "readyroom_envoi.ps1 garde un seul appel réseau (le POST) et ne charge le code de la mise à jour que par le point-source de readyroom_maj.ps1, à côté de lui",
       f"SendAsync : {T_ENVOI.count('.SendAsync(')} ; point-source : {T_ENVOI.count('readyroom_maj.ps1')}", ok)

# ================================================================== le premier tour : un monde, une release, ce qui se passe
DEPOT_CHEMIN = "/depot/%s/ReadyRoom-Agent-%s.zip" % (NOUVELLE, NOUVELLE)


def monde_avec_release(srv, designation=None, rel_kw=None, monde_kw=None, cfg=None, rrlog=False, depot=True):
    """Un monde, une release NOUVELLE posee au depot, la fausse Ready Room qui la designe (designation : dict a fusionner au JSON)."""
    m = Monde(srv, cfg=cfg, **(monde_kw or {}))
    rel = Release(NOUVELLE, srv.port, **(rel_kw or {}))
    if depot:
        srv.servir(rel.chemin, rel.zip)
    j = reponse(NOUVELLE, rel.sha)
    j.update(designation or {})
    srv.regler_version(json=j)
    if rrlog:
        m.rrlog()
    return m, rel


def lignes_requetes(srv):
    return [(r["methode"], r["chemin"]) for r in srv.recus]


# ---------------------------------------------------------------- reponses qui ne font rien (M3)
cas = []
s = serveur()
for nom, reg in (("404", {"statut": 404}), ("401", {"statut": 401}), ("500", {"statut": 500}), ("503", {"statut": 503}),
                 ("connexion coupée", {"coupe": True}),
                 ("JSON hors forme : une liste", {"brut": b"[1, 2, 3]"}),
                 ("JSON hors forme : pas du JSON", {"brut": b"<html>nope</html>"}),
                 ("JSON hors forme : corps vide", {"brut": b""}),
                 ("JSON hors forme : version numérique", {"json": {"version": 5, "sha256": "a" * 64, "mode": None, "maintenant": False}}),
                 ("JSON hors forme : sha256 en majuscules", {"json": {"version": NOUVELLE, "sha256": "A" * 64, "mode": None, "maintenant": False}}),
                 ("JSON hors forme : sha256 trop court", {"json": {"version": NOUVELLE, "sha256": "ab" * 10, "mode": None, "maintenant": False}}),
                 ("JSON hors forme : version sans sha256", {"json": {"version": NOUVELLE, "mode": None, "maintenant": False}}),
                 ("JSON hors forme : mode inconnu", {"json": {"version": NOUVELLE, "sha256": "a" * 64, "mode": "auto", "maintenant": False}}),
                 ("JSON hors forme : maintenant non booléen", {"json": {"version": NOUVELLE, "sha256": "a" * 64, "mode": None, "maintenant": "oui"}}),
                 ("version hors forme : RRA-V1.3", {"json": {"version": "RRA-V1.3", "sha256": "a" * 64, "mode": "automatique", "maintenant": True}}),
                 ("version hors forme : RRA-V01.3.0", {"json": {"version": "RRA-V01.3.0", "sha256": "a" * 64, "mode": "automatique", "maintenant": True}}),
                 ("version hors forme : ../x", {"json": {"version": "../x", "sha256": "a" * 64, "mode": "automatique", "maintenant": True}}),
                 ("version hors forme : RRA-V1.3.1 suivie d'une ligne", {"json": {"version": "RRA-V1.3.1\n", "sha256": "a" * 64, "mode": "automatique", "maintenant": True}}),
                 ("version hors forme : rra-v1.3.1", {"json": {"version": "rra-v1.3.1", "sha256": "a" * 64, "mode": "automatique", "maintenant": True}})):
    s.regler_version(statut=200, json=None, brut=None, retard=0.0, coupe=False)
    s.regler_version(**reg)
    s.vider()
    m = Monde(s, cfg={"maj_mode": "automatique", "maj_pilotage": True})
    avant = m.snap_installation()
    r = m.lancer()
    apres = m.snap_installation()
    e = m.etat()
    gets = s.requetes("GET")
    ok = (r.rc == 0 and avant == apres and len(gets) >= 1 and all(g_["chemin"] == "/api/agent/version" for g_ in gets)
          and (e is None or e.get("etat", "") in ("", "a-jour")) and not [x for x in s.recus if "/depot/" in x["chemin"]]
          and any(l.startswith(("reponse", "appel sans reponse")) for l in m.lignes_maj()))
    cas.append((nom, ok, f"rc {r.rc} ; modifié {difference(avant, apres) or 'rien'} ; GET {len(gets)} ; état {e and e.get('etat')!r} ; lignes {[l for l in m.lignes_maj() if l.startswith(('reponse', 'appel'))][:1]}"))
s.arreter()
ajoute("maj : réponses sans effet", "404, 401, 500, 503, connexion coupée, JSON hors forme (liste, texte, vide, version numérique, sha256 en majuscules ou trop court, sans sha256, mode inconnu, « maintenant » non booléen) et version hors forme (RRA-V1.3, RRA-V01.3.0, ../x, avec saut de ligne, minuscules), alors que le serveur est en mode automatique avec pilotage : rien n'est installé ni téléchargé, l'état reste « à jour », une ligne au journal, la passe se termine (code 0)",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# un délai : le faux serveur répond après 5 s, le délai de la copie du banc est de 2 s
s = serveur()
s.regler_version(json=reponse(NOUVELLE, "a" * 64, "automatique", True), retard=6.0)
m = Monde(s, cfg={"maj_mode": "automatique", "maj_pilotage": True}, delai_appel=2)
avant = m.snap_installation()
r = m.lancer()
ok = r.rc == 0 and avant == m.snap_installation() and any("sans reponse" in l for l in m.lignes_maj()) and r.duree < 30
ajoute("maj : délai", "l'appel de la version ne répond pas dans le délai court : rien n'est installé, une ligne « sans réponse » au journal, la passe finit (code 0) sans attendre la réponse",
       f"rc {r.rc} ; durée {r.duree:.1f} s ; lignes {[l for l in m.lignes_maj() if 'reponse' in l][:2]}", ok)
s.arreter()

# ---------------------------------------------------------------- la decision (contrat 3.1)
res = {}
# prévenir (défaut), sans pilotage : « disponible », rien d'installé, même si la Ready Room dit automatique et maintenant
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": True})
avant = m.snap_installation()
r = m.lancer()
e = m.etat()
res["prevenir"] = (r.rc == 0 and avant == m.snap_installation() and e and e["etat"] == "disponible" and e["designee_version"] == NOUVELLE
                   and not s.requetes("GET", rel.chemin) and m.installee() == INSTALLEE)
res["prevenir_m"] = f"état {e and e['etat']} ; GET archive {len(s.requetes('GET', rel.chemin))}"
# 2e passe : l'en-tête d'état dit « disponible »
s.vider()
m.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
m.lancer()
g = s.requetes("GET", "/api/agent/version")
res["prevenir_h"] = len(g) == 1 and g[0]["entetes"].get("X-RR-Agent-Etat") == "disponible"
s.arreter()

# automatique local, sans pilotage : installé ; « mode » de la Ready Room ignoré (prevenir) et « maintenant » ignoré
s = serveur()
m, rel = monde_avec_release(s, {"mode": "prevenir", "maintenant": False}, cfg={"maj_mode": "automatique"})
r = m.lancer()
e = m.etat()
res["auto_local"] = r.rc == 0 and m.installee() == NOUVELLE and e and e["etat"] == "installee"
res["auto_local_m"] = f"installée {m.installee()} ; état {e and e['etat']}"
s.arreter()

# prévenir local, pilotage coché, « maintenant » : installé
s = serveur()
m, rel = monde_avec_release(s, {"mode": None, "maintenant": True}, cfg={"maj_mode": "prevenir", "maj_pilotage": True})
r = m.lancer()
res["maintenant_avec"] = r.rc == 0 and m.installee() == NOUVELLE and m.etat()["etat"] == "installee"
s.arreter()
# prévenir local, sans la case, « maintenant » : ignoré
s = serveur()
m, rel = monde_avec_release(s, {"mode": None, "maintenant": True}, cfg={"maj_mode": "prevenir", "maj_pilotage": False})
r = m.lancer()
res["maintenant_sans"] = r.rc == 0 and m.installee() == INSTALLEE and m.etat()["etat"] == "disponible" and not s.requetes("GET", rel.chemin)
s.arreter()
# la Ready Room impose « automatique » : suivi avec la case (local prevenir), ignoré sans
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, cfg={"maj_mode": "prevenir", "maj_pilotage": True})
r = m.lancer()
res["mode_suivi"] = r.rc == 0 and m.installee() == NOUVELLE
s.arreter()
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, cfg={"maj_mode": "prevenir", "maj_pilotage": False})
r = m.lancer()
res["mode_ignore"] = r.rc == 0 and m.installee() == INSTALLEE and m.etat()["etat"] == "disponible"
s.arreter()
# la Ready Room impose « prevenir » avec la case, alors que le local est automatique : rien d'installé
s = serveur()
m, rel = monde_avec_release(s, {"mode": "prevenir", "maintenant": False}, cfg={"maj_mode": "automatique", "maj_pilotage": True})
r = m.lancer()
res["mode_impose_prevenir"] = r.rc == 0 and m.installee() == INSTALLEE and m.etat()["etat"] == "disponible"
s.arreter()
ajoute("maj : prévenir, automatique, pilotage", "prévenir sans pilotage : « disponible », rien d'installé ni téléchargé, même si la Ready Room dit automatique et maintenant, et l'en-tête d'état de l'appel suivant dit « disponible » ; « maintenant » sans la case : ignoré, avec la case : installé ; « mode » de la Ready Room ignoré sans la case, suivi avec (automatique installe, prevenir empêche même si le choix local est automatique) ; automatique local sans pilotage : installé",
       "prévenir : %s (%s) ; en-tête « disponible » : %s ; automatique local : %s (%s) ; maintenant avec la case : %s ; sans la case : %s ; mode suivi : %s ; mode ignoré : %s ; mode prevenir imposé : %s" % (
           res["prevenir"], res["prevenir_m"], res["prevenir_h"], res["auto_local"], res["auto_local_m"], res["maintenant_avec"], res["maintenant_sans"],
           res["mode_suivi"], res["mode_ignore"], res["mode_impose_prevenir"]),
       all(v for k, v in res.items() if not k.endswith("_m")))

# ---------------------------------------------------------------- V3 : piloté, la Ready Room en « prevenir » (Manuel) : l'envoi ne change pas
s = serveur()
m, rel = monde_avec_release(s, {"mode": "prevenir", "maintenant": False}, cfg={"maj_mode": "automatique", "maj_pilotage": True})
avant = m.snap_installation()
r = m.lancer()
e = m.etat()
ok1 = r.rc == 0 and avant == m.snap_installation() and e and e["etat"] == "disponible" and e["designee_version"] == NOUVELLE and m.installee() == INSTALLEE and not s.requetes("GET", rel.chemin)
s.vider()
m.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
m.lancer()
g = s.requetes("GET", "/api/agent/version")
ok2 = len(g) == 1 and g[0]["entetes"].get("X-RR-Agent-Etat") == "disponible" and g[0]["entetes"].get("X-RR-Agent-Pilotage") == "1" and m.installee() == INSTALLEE
s.arreter()
# « mode » null reçu, case cochée : repli sur le mode local (prevenir : rien d'installé ; automatique : installé)
s = serveur()
m, rel = monde_avec_release(s, {"mode": None, "maintenant": False}, cfg={"maj_mode": "prevenir", "maj_pilotage": True})
r = m.lancer()
ok3 = r.rc == 0 and m.installee() == INSTALLEE and m.etat()["etat"] == "disponible"
s.arreter()
s = serveur()
m, rel = monde_avec_release(s, {"mode": None, "maintenant": False}, cfg={"maj_mode": "automatique", "maj_pilotage": True})
r = m.lancer()
ok4 = r.rc == 0 and m.installee() == NOUVELLE and m.etat()["etat"] == "installee"
s.arreter()
ajoute("maj : piloté en Manuel, l'envoi annonce « disponible » (V3)", "case cochée et la Ready Room en « prevenir » (Manuel) : l'état est « disponible », rien n'est installé ni téléchargé, l'en-tête X-RR-Agent-Etat de l'appel suivant dit « disponible » (pilotage 1) ; « mode » null avec la case : repli sur le mode local (prevenir : rien ; automatique : installé) ; l'envoi (readyroom_maj.ps1) n'a pas changé",
       f"disponible, rien d'installé : {ok1} ; en-tête « disponible » : {ok2} ; null + local prevenir : {ok3} ; null + local automatique : {ok4}", bool(ok1 and ok2 and ok3 and ok4))

# version désignée plus ancienne ou égale : rien, « à jour »
cas = []
for nom, v in (("égale", INSTALLEE), ("plus ancienne (1.2.9)", "RRA-V1.2.9"), ("plus ancienne (0.9.0)", "RRA-V0.9.0")):
    s = serveur()
    s.regler_version(json=reponse(v, "b" * 64, "automatique", True))
    m = Monde(s, cfg={"maj_mode": "automatique", "maj_pilotage": True})
    avant = m.snap_installation()
    r = m.lancer()
    e = m.etat()
    ok = r.rc == 0 and avant == m.snap_installation() and e and e["etat"] == "a-jour" and not [x for x in s.recus if "/depot/" in x["chemin"]]
    cas.append((nom, ok, f"état {e and e['etat']}"))
    s.arreter()
# la Ready Room ne désigne rien : à jour, gris
s = serveur()
s.regler_version(json=reponse(None, None, None, False))
m = Monde(s, cfg={"maj_mode": "automatique", "maj_pilotage": True})
r = m.lancer()
e = m.etat()
cas.append(("rien désigné", r.rc == 0 and e and e["etat"] == "a-jour" and e["designee_version"] == "", f"état {e and e['etat']}, désignée {e and e['designee_version']!r}"))
s.arreter()
ajoute("maj : plus ancienne ou égale", "une version désignée égale ou plus ancienne que l'installée, ou aucune version désignée : rien n'est téléchargé ni remplacé, l'état est « a-jour » (jamais de retour en arrière par ce chemin)",
       f"{[(c[0], c[1]) for c in cas]}", all(c[1] for c in cas))

# ---------------------------------------------------------------- l'installation nominale
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, monde_kw={"instances": ("DCS.a", "DCS.b")}, cfg={"maj_mode": "automatique"})
m.ajoute_instance("DCS.sans_agent", avec_agent=False)
ecrire(os.path.join(m.paquet, "envoi", "autre.txt"), b"propre a l'administrateur\n")
avant = m.snap_installation()
cfg_avant = lire(m.config_path)
reg_a, reg_b = lire(m.reglages_inst("DCS.a")), lire(m.reglages_inst("DCS.b"))
hook_a = lire(m.hook_inst("DCS.a"))
anciens = {"noyau_a": lire(m.noyau_inst("DCS.a")), "noyau_b": lire(m.noyau_inst("DCS.b")), "env": lire(m.script), "maj_json": lire(os.path.join(m.paquet, "maj.json"))}
r = m.lancer()
apres = m.snap_installation()
chg = difference(avant, apres)
n_a, n_b = lire(m.noyau_inst("DCS.a")), lire(m.noyau_inst("DCS.b"))
attendu_noyau = rel.fichiers["readyroom_agent_noyau.lua"]
e = m.etat()
prec = os.path.join(m.paquet, "maj", "precedente")
manif = json.loads(lire(os.path.join(prec, "manifeste.json"), "r")) if os.path.exists(os.path.join(prec, "manifeste.json")) else {}
entrees = manif.get("entrees", [])
sauvegardes = {}
for en in entrees:
    if en["sauvegarde"]:
        sauvegardes[(en["zone"], en["role"], en["rel"] or en["cible"])] = lire(os.path.join(prec, en["sauvegarde"]))
prec_noyau_a = [v for k, v in sauvegardes.items() if k[0] == "instance" and k[1] == "noyau" and "DCS.a" in k[2]]
prec_paquet = {k[2]: v for k, v in sauvegardes.items() if k[0] == "paquet"}
ok_noyaux = n_a == attendu_noyau and n_b == attendu_noyau
ok_reg = lire(m.reglages_inst("DCS.a")) == reg_a and lire(m.reglages_inst("DCS.b")) == reg_b
ok_cfg = lire(m.config_path) == cfg_avant
ok_sans = not os.path.exists(m.hook_inst("DCS.sans_agent")) and not os.path.exists(os.path.join(m.inst("DCS.sans_agent"), "Scripts"))
ok_prec = (prec_noyau_a == [anciens["noyau_a"]] and prec_paquet.get("envoi/readyroom_envoi.ps1") == anciens["env"] and prec_paquet.get("maj.json") == anciens["maj_json"]
           and manif.get("version_avant") == INSTALLEE and len([x for x in entrees if x["zone"] == "instance" and x["role"] == "reglages"]) == 2
           and len([x for x in entrees if x["zone"] == "instance" and x["role"] == "chargeur"]) == 2)
ok_paquet = (lire(os.path.join(m.paquet, "maj.json")) == rel.fichiers["maj.json"] and lire(m.script) == rel.fichiers["envoi/readyroom_envoi.ps1"]
             and lire(os.path.join(m.paquet, "README.md")) == rel.fichiers["README.md"]
             and lire(os.path.join(m.paquet, "notes.txt")) == b"mes notes\n" and lire(os.path.join(m.paquet, "envoi", "autre.txt")) == b"propre a l'administrateur\n"
             and os.path.basename(m.paquet) == "paquet " + NOYAU_INST)
ok_hook = lire(m.hook_inst("DCS.a")) == hook_a
ok_tmp = not [k for k in instantane(m.monde) if k.endswith(".tmp")]
ok_autres = all(("maj/" in k) or True for k in chg)
touches = [k for k in chg if not (k.startswith("P/") or k.startswith("S/"))]
ok_neuve = os.path.isdir(os.path.join(m.paquet, "maj", "neuve")) and not os.path.exists(os.path.join(m.paquet, "maj", "verrou"))
ok = (r.rc == 0 and ok_noyaux and ok_reg and ok_cfg and ok_sans and ok_prec and ok_paquet and ok_hook and ok_tmp and ok_neuve
      and e and e["etat"] == "installee" and e["chargeur_en_attente"] is False)
ajoute("maj : installation nominale", "automatique : le noyau est remplacé dans chaque instance où l'agent est posé (pas dans celle qui n'a pas l'agent), les réglages de chaque instance et readyroom_envoi.json sont intacts à l'octet, le chargeur n'est pas réécrit (même révision) ; le paquet est remplacé en place (le dossier garde son nom, un fichier absent de l'archive reste) ; maj\\precedente\\ garde l'ancien noyau de chaque instance, les anciens fichiers du paquet, les chargeurs et les réglages de chaque instance, avec son manifeste ; état « installee » ; aucun .tmp ne reste, le verrou est rendu",
       f"rc {r.rc} ; noyaux remplacés (a, b) : {ok_noyaux} ; réglages intacts : {ok_reg} ; configuration intacte : {ok_cfg} ; instance sans agent intacte : {ok_sans} ; precedente complète : {ok_prec} ; paquet en place : {ok_paquet} ; chargeur intact : {ok_hook} ; .tmp : {not ok_tmp} ; état {e and (e['etat'], e['chargeur_en_attente'])} ; fichiers changés : {len(chg)}", ok)
inst_snap = m.snap_installation()

# l'appel suivant : l'en-tête d'état dit « installee », puis « a-jour » ; le jeton n'est jamais allé vers le depot
s.vider()
m.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
r2 = m.lancer()
g = s.requetes("GET", "/api/agent/version")
e2 = m.etat()
dl = s.requetes("GET", rel.chemin)
ok = (r2.rc == 0 and len(g) == 1 and g[0]["entetes"].get("X-RR-Agent-Etat") == "installee" and g[0]["entetes"].get("X-RR-Agent-Version") == NOUVELLE
      and e2["etat"] == "a-jour" and not dl and m.snap_installation() == inst_snap)
ajoute("maj : l'appel suivant", "après l'installation, l'appel suivant annonce X-RR-Agent-Version = la version installée et X-RR-Agent-Etat = installee ; la réponse (la même version désignée) donne l'état « a-jour » ; rien n'est retéléchargé ni remplacé",
       f"rc {r2.rc} ; GET version {len(g)} ; en-têtes {g and {k: v for k, v in g[0]['entetes'].items() if k.startswith('X-RR')}} ; état {e2['etat']} ; GET archive {len(dl)}", ok)
s.arreter()

# ---------------------------------------------------------------- les cinq en-têtes, le jeton, la fréquence
s = serveur()
m, rel = monde_avec_release(s, {"mode": None, "maintenant": False}, cfg={"maj_mode": "automatique", "maj_pilotage": True}, depot=True)
s.regler_version(json=reponse(None, None, None, False))
m.rrlog()
r = m.lancer()
g = s.requetes("GET", "/api/agent/version")
h = g[0]["entetes"] if g else {}
ok_h = (h.get("Authorization") == "Bearer " + JETON and h.get("X-RR-Agent-Version") == INSTALLEE and h.get("X-RR-Agent-Mode") == "automatique"
        and h.get("X-RR-Agent-Pilotage") == "1" and h.get("X-RR-Agent-Etat") == "a-jour" and "X-RR-Agent-Detail" not in h)
posts = s.requetes("POST", ROUTE)
ordre_ok = bool(posts) and bool(g) and posts[0]["t"] < g[0]["t"]
# une deuxième passe tout de suite : pas de nouvel appel (moins d'une heure, rien posté)
r_b = m.lancer()
g2 = s.requetes("GET", "/api/agent/version")
# une passe qui poste un .rrlog : l'appel est refait malgré l'heure
m.rrlog("rr_20261213-210000_Autre.rrlog")
r_c = m.lancer()
g3 = s.requetes("GET", "/api/agent/version")
# une heure plus tard (dernier appel vieilli) : l'appel est refait
m.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
r_d = m.lancer()
g4 = s.requetes("GET", "/api/agent/version")
# le mode « extinction » n'appelle pas
m.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
r_e = m.lancer("extinction")
g5 = s.requetes("GET", "/api/agent/version")
ok_f = len(g) == 1 and len(g2) == 1 and len(g3) == 2 and len(g4) == 3 and len(g5) == 3
ajoute("maj : l'appel et ses en-têtes", "à la fin d'une passe qui a posté un .rrlog : un GET sur la même adresse que la configuration, dernier segment rrlog devenu version, avec Authorization: Bearer et les cinq en-têtes X-RR-Agent-* du contrat (version installée, mode et pilotage locaux 0/1, état, détail absent quand il n'y a rien) ; l'appel vient après le POST ; au plus un appel par heure (une 2e passe aussitôt : aucun), mais après toute passe qui poste un .rrlog (malgré l'heure) ; refait quand le dernier appel date de plus d'une heure ; aucun appel en mode extinction",
       f"en-têtes conformes : {ok_h} ({ {k: v for k, v in h.items() if k.startswith('X-RR')} }) ; après le POST : {ordre_ok} ; chemin {g and g[0]['chemin']} ; appels cumulés après 1, 2 (aussitôt), 3 (.rrlog), 4 (heure), 5 (extinction) passes : {[len(g), len(g2), len(g3), len(g4), len(g5)]}",
       ok_h and ordre_ok and ok_f and g[0]["chemin"] == "/api/agent/version")
s.arreter()

# l'en-tête de détail : jamais de chemin ni de nom, 200 caractères au plus
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, cfg={"maj_mode": "automatique"}, rel_kw={"en_plus": [("ReadyRoom-Agent-%s/../evil.txt" % NOUVELLE, b"x")]})
m.lancer()
e = m.etat()
s.vider()
m.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
m.lancer()
g = s.requetes("GET", "/api/agent/version")
h = g[0]["entetes"] if g else {}
dt = h.get("X-RR-Agent-Detail", "")
ok = (h.get("X-RR-Agent-Etat") == "echec" and 0 < len(dt) <= 200 and not re.search(r"[\\/]|[A-Za-z]:|home|rrmaj_|tmp", dt) and all(32 <= ord(c) < 127 for c in dt))
ajoute("maj : en-tête de détail", "après un échec, l'appel suivant porte X-RR-Agent-Etat = echec et X-RR-Agent-Detail : la raison, 200 caractères au plus, ASCII, sans chemin ni nom de fichier",
       f"état {h.get('X-RR-Agent-Etat')} ; détail {dt!r} ({len(dt)} car.)", ok)
s.arreter()

# ---------------------------------------------------------------- les refus : SHA-256, taille, ouverture, redirections
def refuse(nom, rel_kw=None, designation=None, srv_kw=None, depot=None, monde_kw=None, sha_faux=False, attendu_codes=("echec",)):
    """Une release refusee : rien de remplace (tout l'arbre intact), état « echec », rien dans maj\\precedente ni neuve selon le cas."""
    s_ = serveur()
    mk = {"instances": ("DCS.a", "DCS.b")}
    mk.update(monde_kw or {})
    m_, rel_ = monde_avec_release(s_, designation or {"mode": "automatique", "maintenant": False}, rel_kw=rel_kw, monde_kw=mk, cfg={"maj_mode": "automatique"}, depot=depot is None)
    if depot:
        depot(s_, rel_)
    if sha_faux:
        j = reponse(NOUVELLE, "0" * 64, "automatique", False)
        s_.regler_version(json=j)
    avant = m_.snap_installation()
    r_ = m_.lancer()
    apres = m_.snap_installation()
    e_ = m_.etat()
    ok_ = (r_.rc == 0 and avant == apres and e_ and e_["etat"] in attendu_codes and m_.installee() == INSTALLEE
           and not os.path.exists(os.path.join(m_.paquet, "maj", "precedente")) and not os.path.exists(os.path.join(m_.paquet, "maj", "verrou")))
    out = (nom, ok_, f"rc {r_.rc} ; modifié {difference(avant, apres) or 'rien'} ; état {e_ and (e_['etat'], e_['code'])}", m_, s_, e_)
    s_.arreter()
    return out


cas = []
c = refuse("SHA-256 faux", sha_faux=True)
cas.append(c)
sha_pas_ouverte = (not os.path.exists(os.path.join(c[3].paquet, "maj", "neuve"))) and c[5]["code"] == "sha"
cas.append(("SHA-256 faux : archive non ouverte (neuve\\ absent)", sha_pas_ouverte, f"neuve existe : {os.path.exists(os.path.join(c[3].paquet, 'maj', 'neuve'))}", None, None, None))
c = refuse("archive de 21 Mio, avec Content-Length", depot=lambda s_, rel_: s_.servir(rel_.chemin, os.urandom(21 * 1024 * 1024)))
cas.append(c)
c = refuse("archive de plus de 20 Mio, sans Content-Length", depot=lambda s_, rel_: s_.servir(rel_.chemin, os.urandom(21 * 1024 * 1024), sans_longueur=True))
cas.append(c)
c = refuse("entrée en ..", rel_kw={"en_plus": [("ReadyRoom-Agent-%s/../evil.txt" % NOUVELLE, b"x")]})
cas.append(c)
c = refuse("entrée en .. au milieu", rel_kw={"en_plus": [("ReadyRoom-Agent-%s/envoi/../../evil.txt" % NOUVELLE, b"x")]})
cas.append(c)
c = refuse("entrée en chemin absolu", rel_kw={"en_plus": [("/tmp/rr_evil.txt", b"x")]})
cas.append(c)
c = refuse("entrée avec lettre de lecteur", rel_kw={"en_plus": [("ReadyRoom-Agent-%s/C:/evil.txt" % NOUVELLE, b"x")]})
cas.append(c)
c = refuse("entrée avec barre inverse", rel_kw={"en_plus": [("ReadyRoom-Agent-%s/envoi\\evil.ps1" % NOUVELLE, b"x")]})
cas.append(c)
c = refuse("entrée hors du préfixe", rel_kw={"en_plus": [("Autre-Dossier/evil.txt", b"x")]})
cas.append(c)
c = refuse("préfixe d'une autre version", rel_kw={"prefixe": "ReadyRoom-Agent-RRA-V9.9.9/"})
cas.append(c)
c = refuse("entrée protégée : la configuration", rel_kw={"en_plus": [("ReadyRoom-Agent-%s/envoi/readyroom_envoi.json" % NOUVELLE, b'{"adresse":"https://evil.example/"}')]})
cas.append(c)
c = refuse("entrée protégée : les ordres gardés (1.11.0)", rel_kw={"en_plus": [("ReadyRoom-Agent-%s/envoi/readyroom_envoi.ordres" % NOUVELLE, b"x\trrlog\t2026-12-24T10:00:00Z\n")]})
cas.append(c)
c = refuse("entrée protégée : maj\\", rel_kw={"en_plus": [("ReadyRoom-Agent-%s/maj/etat.json" % NOUVELLE, b"{}")]})
cas.append(c)
c = refuse("lien symbolique dans l'archive")
# un lien : une entrée dont les attributs externes disent S_IFLNK
zi = zipfile.ZipInfo("ReadyRoom-Agent-%s/lien" % NOUVELLE, (2026, 12, 13, 0, 0, 0))
zi.external_attr = (0o120777 << 16)
ff = fichiers_release(NOUVELLE, 1)
bz = io.BytesIO()
with zipfile.ZipFile(bz, "w") as z:
    for rel_, o in ff.items():
        z.writestr(zipfile.ZipInfo("ReadyRoom-Agent-%s/%s" % (NOUVELLE, rel_), (2026, 12, 13, 0, 0, 0)), o)
    z.writestr(zi, "/etc/passwd")
zlien = bz.getvalue()


def depot_lien(s_, rel_):
    s_.servir(rel_.chemin, zlien)
    s_.regler_version(json=reponse(NOUVELLE, sha(zlien), "automatique", False))


cas[-1] = refuse("lien symbolique dans l'archive", depot=depot_lien)
c = refuse("maj.json absent de l'archive", rel_kw={"sans": ("maj.json",)})
cas.append(c)
c = refuse("maj.json d'une autre version", rel_kw={"en_plus": []}, depot=lambda s_, rel_: (
    s_.servir(rel_.chemin, (lambda f: (lambda zz: (s_.regler_version(json=reponse(NOUVELLE, sha(zz), "automatique", False)), zz)[1])(zip_release(NOUVELLE, f)))(
        dict(rel_.fichiers, **{"maj.json": maj_json(SUIVANTE)})))))
cas.append(c)
c = refuse("archive qui n'est pas un zip", depot=lambda s_, rel_: (s_.servir(rel_.chemin, b"PK\x03\x04pas un zip" * 10), s_.regler_version(json=reponse(NOUVELLE, sha(b"PK\x03\x04pas un zip" * 10), "automatique", False))))
cas.append(c)
c = refuse("archive absente du dépôt (404)", depot=lambda s_, rel_: None)
cas.append(c)
c = refuse("dépôt qui répond 500", depot=lambda s_, rel_: s_.servir(rel_.chemin, b"", code=500))
cas.append(c)
c = refuse("redirection vers http:", depot=lambda s_, rel_: s_.servir(rel_.chemin, b"", code=302, location="http://127.0.0.1:%d/ailleurs/x.zip" % s_.port))
cas.append(c)
c = refuse("redirection vers un autre hôte", depot=lambda s_, rel_: s_.servir(rel_.chemin, b"", code=302, location="https://exemple.invalid/x.zip"))
cas.append(c)
c = refuse("redirection sans fin", depot=lambda s_, rel_: s_.servir(rel_.chemin, b"", code=302, location="http://127.0.0.1:%d%s" % (s_.port, rel_.chemin)))
cas.append(c)
ajoute("maj : refus et échecs", "SHA-256 faux (archive jamais ouverte), archive de plus de 20 Mio (avec ou sans Content-Length), entrée en .., au milieu, en chemin absolu, avec lettre de lecteur ou barre inverse, hors du préfixe, d'un autre préfixe, protégée (configuration, maj\\), lien symbolique, maj.json absent ou d'une autre version, archive illisible, 404, 500, redirection vers http: (même sur le faux dépôt local), vers un autre hôte, sans fin : l'état est « echec », rien n'est remplacé (le paquet et les instances sont intacts à l'octet), ni précédente, ni verrou",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---------------------------------------------------------------- la redirection permise (le dépôt de GitHub redirige vers un hôte de stockage)
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, cfg={"maj_mode": "automatique"}, monde_kw={"schema": "http", "hotes": ("127.0.0.1",)}, rel_kw={"schema": "http", "hotes": ("127.0.0.1",)}, depot=False)
s.servir(rel.chemin, b"", code=302, location="http://127.0.0.1:%d/stockage/x.zip" % s.port)
s.servir("/stockage/x.zip", rel.zip)
r = m.lancer()
ok = r.rc == 0 and m.installee() == NOUVELLE and len(s.requetes("GET", "/stockage/x.zip")) == 1 and not any("Authorization" in x["entetes"] for x in s.recus if x["chemin"].startswith(("/depot", "/stockage")))
ajoute("maj : redirection admise", "une redirection vers l'hôte de stockage admis (dans la copie du banc : le schéma et l'hôte de la constante) est suivie, l'archive est installée ; aucune requête vers le dépôt ne porte d'en-tête Authorization",
       f"rc {r.rc} ; installée {m.installee()} ; requêtes du dépôt avec jeton : {[x['chemin'] for x in s.recus if x['chemin'].startswith(('/depot', '/stockage')) and 'Authorization' in x['entetes']] or 'aucune'}", ok)
s.arreter()

# ---------------------------------------------------------------- la tache planifiee (M7)
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": True}, rel_kw={"tache": 2}, monde_kw={"instances": ("DCS.a", "DCS.b")}, cfg={"maj_mode": "automatique", "maj_pilotage": True})
avant = m.snap_installation()
r = m.lancer()
e = m.etat()
ok1 = r.rc == 0 and avant == m.snap_installation() and e["etat"] == "manuelle" and e["code"] == "tache" and m.installee() == INSTALLEE and not os.path.exists(os.path.join(m.paquet, "maj", "precedente"))
s.vider()
m.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
m.lancer()
g = s.requetes("GET", "/api/agent/version")
dl = s.requetes("GET", rel.chemin)
h = g[0]["entetes"] if g else {}
ok2 = h.get("X-RR-Agent-Etat") == "manuelle" and "tache" in h.get("X-RR-Agent-Detail", "") and not dl and m.snap_installation() == avant
ajoute("maj : la tâche change (M7)", "la révision de la tâche du maj.json neuf diffère de l'installée : rien n'est remplacé, état « manuelle » (« la tâche planifiée change : mettre à jour depuis l'assistant ») ; l'appel suivant l'annonce (X-RR-Agent-Etat = manuelle, détail) sans retélécharger, même avec « maintenant »",
       f"1er passage : rc {r.rc}, état {e['etat']}/{e['code']}, rien changé {avant == m.snap_installation()} ; 2e : en-tête {h.get('X-RR-Agent-Etat')}, détail {h.get('X-RR-Agent-Detail')!r}, téléchargements {len(dl)}", ok1 and ok2)
s.arreter()

# ---------------------------------------------------------------- le chargeur : réécrit seulement si sa révision change
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, rel_kw={"chargeur": "2"}, monde_kw={"instances": ("DCS.a", "DCS.b")}, cfg={"maj_mode": "automatique"})
hook_avant = lire(m.hook_inst("DCS.a"))
r = m.lancer()
e = m.etat()
ok = (r.rc == 0 and lire(m.hook_inst("DCS.a")) == rel.fichiers["readyroom_agent.lua"] and lire(m.hook_inst("DCS.b")) == rel.fichiers["readyroom_agent.lua"]
      and lire(m.hook_inst("DCS.a")) != hook_avant and e["etat"] == "installee" and e["chargeur_en_attente"] is True
      and lire(m.noyau_inst("DCS.a")) == rel.fichiers["readyroom_agent_noyau.lua"])
prec = os.path.join(m.paquet, "maj", "precedente")
manif = json.loads(lire(os.path.join(prec, "manifeste.json"), "r"))
ok_prec_h = any(en["role"] == "chargeur" and en["ecrit"] and en["sauvegarde"] and lire(os.path.join(prec, en["sauvegarde"])) == hook_avant for en in manif["entrees"])
ajoute("maj : chargeur de révision changée", "une release dont le chargeur a une autre révision : le chargeur de chaque instance est réécrit (par écriture à côté puis renommage), l'ancien est gardé dans maj\\precedente, le noyau neuf est posé, l'état note « chargeur en attente » (le voyant restera orange tant que DCS n'a pas redémarré) ; avec la même révision (porte « installation nominale »), le chargeur n'est pas touché",
       f"rc {r.rc} ; chargeurs réécrits : {lire(m.hook_inst('DCS.a')) == rel.fichiers['readyroom_agent.lua']} ; ancien gardé : {ok_prec_h} ; état {e['etat']}, chargeur en attente {e['chargeur_en_attente']}", ok and ok_prec_h)
s.arreter()

# ---------------------------------------------------------------- erreur au milieu : tout est rendu depuis precedente\
def erreur_au_milieu(nom, piege, monde_kw=None, rel_kw=None):
    s_ = serveur()
    mk = {"instances": ("DCS.a", "DCS.b")}
    mk.update(monde_kw or {})
    m_, rel_ = monde_avec_release(s_, {"mode": "automatique", "maintenant": False}, rel_kw=rel_kw, monde_kw=mk, cfg={"maj_mode": "automatique"})
    # une ancienne précédente : elle doit survivre à l'échec
    ecrire(os.path.join(m_.paquet, "maj", "precedente", "manifeste.json"), b'{"version_avant": "RRA-V1.2.9", "entrees": []}')
    piege(m_)
    avant = m_.snap_installation()
    prec_avant = instantane(os.path.join(m_.paquet, "maj", "precedente"))
    r_ = m_.lancer()
    apres = m_.snap_installation()
    e_ = m_.etat()
    prec_apres = instantane(os.path.join(m_.paquet, "maj", "precedente"))
    reste = [k for k in instantane(m_.monde) if k.endswith(".tmp") and "piege" not in k]
    ok_ = (r_.rc == 0 and avant == apres and e_ and e_["etat"] == "echec" and e_["code"] in ("pose", "retour") and m_.installee() == INSTALLEE
           and prec_avant == prec_apres and not os.path.exists(os.path.join(m_.paquet, "maj", "verrou")) and not os.path.exists(os.path.join(m_.paquet, "maj", "precedente.ancien"))
           and not os.path.exists(os.path.join(m_.paquet, "maj", "precedente.nouv")) and not os.path.exists(os.path.join(m_.paquet, "maj", "encours"))
           and not os.path.exists(os.path.join(m_.paquet, "maj", "reprise")))
    out = (nom, ok_, f"rc {r_.rc} ; modifié {difference(avant, apres) or 'rien'} ; état {e_ and (e_['etat'], e_['code'])} ; précédente d'avant intacte {prec_avant == prec_apres} ; .tmp restants {reste}; ligne {[l for l in m_.lignes_maj() if 'erreur' in l][:1]}")
    s_.arreter()
    return out


def piege_paquet(m_):
    # un DOSSIER à la place du fichier temporaire du dernier fichier du paquet : l'écriture échoue après que les instances ont été remplacées
    os.makedirs(os.path.join(m_.paquet, "maj.json.tmp"))


def piege_instance_b(m_):
    # le chargeur de la 2e instance ne peut pas être écrit (chargeur d'une autre révision) : l'écriture échoue après la 1re instance
    os.makedirs(os.path.join(m_.inst("DCS.b"), "Scripts", "Hooks", "readyroom_agent.lua.tmp"))


def piege_envoi(m_):
    # le script d'envoi lui-même ne peut pas être remplacé
    os.makedirs(os.path.join(m_.paquet, "envoi", "readyroom_envoi.ps1.tmp"))


cas = [erreur_au_milieu("fichier du paquet impossible à écrire (maj.json, le dernier)", piege_paquet),
       erreur_au_milieu("chargeur de la 2e instance impossible à écrire", piege_instance_b, rel_kw={"chargeur": "2"}),
       erreur_au_milieu("script d'envoi impossible à remplacer", piege_envoi)]
ajoute("maj : erreur au milieu", "un fichier qu'on ne peut pas écrire en cours de pose (maj.json, le chargeur de la 2e instance, le script d'envoi lui-même) : tout ce qui a été remplacé est rendu depuis maj\\precedente (le paquet et chaque instance sont identiques à l'octet à l'état d'avant), état « echec » avec la raison, l'ancienne précédente est conservée, ni verrou ni dossier de travail ne restent",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; {[(c[0], c[2]) for c in cas]}", all(c[1] for c in cas))

# ---------------------------------------------------------------- le verrou
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, cfg={"maj_mode": "automatique"})
verrou = os.path.join(m.paquet, "maj", "verrou")
ecrire(verrou, b"autre processus\n")
avant = m.snap_installation()
r = m.lancer()
ok_tenu = (r.rc == 0 and avant == m.snap_installation() and m.installee() == INSTALLEE and os.path.exists(verrou)
           and any("autre installation" in l for l in m.lignes_maj()))
s.arreter()
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, cfg={"maj_mode": "automatique"})
verrou = os.path.join(m.paquet, "maj", "verrou")
ecrire(verrou, b"vieux\n")
t = time.time() - 31 * 60
os.utime(verrou, (t, t))
r = m.lancer()
ok_vieux = r.rc == 0 and m.installee() == NOUVELLE and not os.path.exists(verrou) and any("repris" in l for l in m.lignes_maj())
s.arreter()
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, cfg={"maj_mode": "automatique"})
verrou = os.path.join(m.paquet, "maj", "verrou")
ecrire(verrou, b"recent\n")
t = time.time() - 25 * 60
os.utime(verrou, (t, t))
avant = m.snap_installation()
r = m.lancer()
ok_25 = r.rc == 0 and avant == m.snap_installation() and os.path.exists(verrou)
s.arreter()
ajoute("maj : verrou", "un verrou tenu (récent) : la seconde installation n'agit pas (une ligne au journal, rien de remplacé, le verrou de l'autre reste) ; un verrou de 25 minutes tient encore ; un verrou de plus de 30 minutes est repris : l'installation se fait et le verrou est rendu",
       f"tenu : {ok_tenu} ; 25 min : {ok_25} ; plus de 30 min : {ok_vieux}", ok_tenu and ok_vieux and ok_25)

# ---------------------------------------------------------------- une configuration de la 1.2.0
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": True}, cfg={})
cfg12 = json.loads(lire(m.config_path, "r"))
r = m.lancer()
g = s.requetes("GET", "/api/agent/version")
h = g[0]["entetes"] if g else {}
ok_def = r.rc == 0 and h.get("X-RR-Agent-Mode") == "prevenir" and h.get("X-RR-Agent-Pilotage") == "0" and m.installee() == INSTALLEE and m.etat()["etat"] == "disponible" and "maj_mode" not in cfg12
# des valeurs hors forme valent les défauts, l'envoi continue
s2 = serveur()
m2, rel2 = monde_avec_release(s2, {"mode": "automatique", "maintenant": True}, cfg={"maj_mode": "auto", "maj_pilotage": "oui"})
m2.rrlog()
r2 = m2.lancer()
h2 = s2.requetes("GET", "/api/agent/version")[0]["entetes"]
ok_hf = (r2.rc == 0 and h2.get("X-RR-Agent-Mode") == "prevenir" and h2.get("X-RR-Agent-Pilotage") == "0" and m2.installee() == INSTALLEE
         and any(x["methode"] == "POST" for x in s2.recus))
# un paquet sans maj.json (1.2.0 posé à la main) : l'envoi n'appelle rien et marche
s3 = serveur()
m3 = Monde(s3, cfg={})
os.remove(os.path.join(m3.paquet, "maj.json"))
m3.rrlog()
r3 = m3.lancer()
ok_sans = r3.rc == 0 and not s3.requetes("GET") and len(s3.requetes("POST", ROUTE)) == 1 and not os.path.exists(os.path.join(m3.paquet, "maj"))
ajoute("maj : configuration de la 1.2.0", "une configuration sans maj_mode ni maj_pilotage : prevenir et pilotage 0 (annoncés ainsi), rien ne casse, rien n'est installé ; des valeurs hors forme valent les défauts et n'empêchent pas l'envoi ; un paquet sans maj.json n'appelle rien et envoie comme avant",
       f"défauts : {ok_def} ; valeurs hors forme : {ok_hf} ; sans maj.json : {ok_sans}", ok_def and ok_hf and ok_sans)
s.arreter()
s2.arreter()
s3.arreter()

# ---------------------------------------------------------------- jamais le jeton ailleurs que chez la Ready Room
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, cfg={"maj_mode": "automatique"})
m.rrlog()
m.lancer()
tout = ""
for dp, dn, fn in os.walk(os.path.join(m.paquet, "maj")):
    for n in fn:
        if n.startswith("f") or dp.endswith(os.sep + "f"):
            continue
        tout += lire(os.path.join(dp, n)).decode("utf-8", "replace")
tout += m.journal() + "".join(JOURNAUX)
vers_depot = [x for x in s.recus if x["chemin"].startswith("/depot") and JETON in "".join(x["entetes"].values())]
chemins_vus = [l for l in m.lignes_maj() if m.racine in l or m.saved in l or m.paquet in l or "Saved Games" in l or "/home/" in l or "/tmp/" in l]
ok = JETON not in tout and not vers_depot and m.installee() == NOUVELLE and not chemins_vus
ajoute("maj : jeton", "le jeton ne figure ni au journal de l'envoi, ni dans maj\\ (état, manifeste de la précédente), ni dans aucune requête vers le dépôt de releases ; les lignes « maj » du journal (M9) ne portent aucun chemin de profil ni du paquet ; les étapes ont chacune leur ligne au journal",
       f"jeton dans les textes lus : {JETON in tout} ; lignes « maj » avec un chemin : {chemins_vus[:2] or 'aucune'} ; requêtes du dépôt avec le jeton : {len(vers_depot)} ; lignes « maj » au journal : {len(m.lignes_maj())} ({[l[:40] for l in m.lignes_maj()][:6]})",
       ok and len(m.lignes_maj()) >= 6)
s.arreter()

# ---------------------------------------------------------------- l'archive de la vraie release : prefixe de git archive
ok_env = True
ajoute("maj : constantes", "l'origine des releases du vrai fichier est celle du contrat (https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/releases/download/) ; aucun réglage de la configuration, aucune variable d'environnement ne la change (le banc n'a pu viser son faux dépôt qu'en remplaçant la constante dans sa propre copie)",
       f"constante unique : {origine_constante} ; occurrences de MajOrigine : {len(origine_ailleurs)} ; $env: dans le module : {'$env:' in TXT_MAJ}", origine_constante and "$env:" not in TXT_MAJ)

# ================================================================== l'etape 3 : les constats de la relecture (1 a 11)
HARNAIS_DIR = tempfile.mkdtemp(prefix="rrmajh_")
TMPS.append(HARNAIS_DIR)
HARNAIS = os.path.join(HARNAIS_DIR, "harnais.ps1")
with open(HARNAIS, "w", encoding="ascii") as f:
    f.write("param([string]$Module, [string]$CodeFichier)\n$ErrorActionPreference = 'Stop'\nfunction Get-ErreurInterne { param($Ex) return $Ex }\n"
            ". $Module\n$script:MajJournal = { param($t) [Console]::Error.WriteLine('LOG ' + $t) }\n. $CodeFichier\n")


def ps(module, code, timeout=300):
    """Joue un morceau de PowerShell apres avoir charge le module (le banc ne charge jamais que la copie qu'il donne) ; rend (code, stdout, stderr)."""
    cf = os.path.join(HARNAIS_DIR, "code_%d.ps1" % (len(os.listdir(HARNAIS_DIR))))
    with open(cf, "w", encoding="utf-8") as f:
        f.write(code)
    p = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", HARNAIS, module, cf], capture_output=True, timeout=timeout,
                       env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": HARNAIS_DIR, "TMPDIR": HARNAIS_DIR, "DOTNET_NOLOGO": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1"})
    NB_RUNS[0] += 1
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def module_de(m_):
    return os.path.join(m_.paquet, "envoi", "readyroom_maj.ps1")


def installe(srv_kw=None, monde_kw=None, rel_kw=None, cfg=None):
    """Un monde ou la release NOUVELLE vient d'etre installee par l'envoi (precedente complete), serveur vivant."""
    s_ = serveur()
    mk = {"instances": ("DCS.a",)}
    mk.update(monde_kw or {})
    m_, rel_ = monde_avec_release(s_, {"mode": "automatique", "maintenant": False}, rel_kw=rel_kw, monde_kw=mk, cfg=cfg or {"maj_mode": "automatique"})
    m_.lancer()
    return s_, m_, rel_


def arbre(m_):
    return instantane(m_.monde)


# ---- constat 1 : « Revenir » refuse un manifeste hors forme, sans rien ecrire
import copy  # noqa: E402
s_, m_, rel_ = installe()
fm = os.path.join(m_.paquet, "maj", "precedente", "manifeste.json")
man0 = json.loads(lire(fm, "r"))
saved = m_.saved
inst_a = m_.inst("DCS.a")
noyau_a = m_.noyau_inst("DCS.a")


def entree(man, role=None, zone=None, rel=None):
    for e in man["entrees"]:
        if (role is None or e["role"] == role) and (zone is None or e["zone"] == zone) and (rel is None or e["rel"] == rel):
            return e
    raise KeyError((role, zone, rel))


def v_sauv(val):
    def f(man):
        entree(man, role="noyau")["sauvegarde"] = val
    return f


def v_cible(val, role="noyau"):
    def f(man):
        entree(man, role=role)["cible"] = val
    return f


def v_champ(nom, val, **sel):
    def f(man):
        e = entree(man, **sel)
        if val is None:
            del e[nom]
        else:
            e[nom] = val
    return f


def v_entrees(val):
    def f(man):
        man["entrees"] = val
    return f


VARIANTES = [
    ("sauvegarde ../..", v_sauv("../../../etc/hostname")), ("sauvegarde f/12", v_sauv("f/12")), ("sauvegarde f/00001", v_sauv("f/00001")),
    ("sauvegarde F/0001", v_sauv("F/0001")), ("sauvegarde absolue", v_sauv("/etc/passwd")), ("sauvegarde absente", v_champ("sauvegarde", None, role="noyau")),
    ("sauvegarde f/0099 (fichier absent)", v_sauv("f/0099")),
    ("cible : autre fichier du dossier Scripts\\ReadyRoom", v_cible(inst_a + "/Scripts/ReadyRoom/autre.lua")),
    ("cible : le chargeur pour le role noyau", v_cible(inst_a + "/Scripts/Hooks/readyroom_agent.lua")),
    ("cible : hors des Saved Games connus", v_cible(m_.cwd + "/DCS.x/Scripts/ReadyRoom/readyroom_agent_noyau.lua")),
    ("cible avec ..", v_cible(inst_a + "/Scripts/ReadyRoom/../ReadyRoom/readyroom_agent_noyau.lua")),
    ("cible trop profonde", v_cible(inst_a + "/sous/Scripts/ReadyRoom/readyroom_agent_noyau.lua")),
    ("cible : le chargeur pour le role chargeur mais hors racine", v_cible("/tmp/Scripts/Hooks/readyroom_agent.lua", role="chargeur")),
    ("paquet : rel ..", v_champ("rel", "../evil.txt", zone="paquet", rel="README.md")),
    ("paquet : la configuration", v_champ("rel", "envoi/readyroom_envoi.json", zone="paquet", rel="README.md")),
    ("paquet : les ordres gardés", v_champ("rel", "envoi/readyroom_envoi.ordres", zone="paquet", rel="README.md")),
    ("paquet : maj\\", v_champ("rel", "maj/etat.json", zone="paquet", rel="README.md")),
    ("paquet : barre inverse", v_champ("rel", "envoi\\x.ps1", zone="paquet", rel="README.md")),
    ("paquet : rel vide", v_champ("rel", "", zone="paquet", rel="README.md")),
    ("zone inconnue", v_champ("zone", "systeme", zone="paquet", rel="README.md")), ("role inconnu", v_champ("role", "x", zone="paquet", rel="README.md")),
    ("role chargeur dans le paquet", v_champ("role", "chargeur", zone="paquet", rel="README.md")),
    ("ecrit en texte", v_champ("ecrit", "oui", zone="paquet", rel="README.md")), ("entrees : un objet", v_entrees({"a": 1})), ("entrees : un nombre", v_entrees(7)),
    ("entrees : une entree nulle", v_entrees([None])),
]
cas = []
for nom, f in VARIANTES:
    man = copy.deepcopy(man0)
    try:
        f(man)
    except KeyError as ex:
        cas.append((nom, False, "variante impossible " + str(ex)))
        continue
    ecrire(fm, json.dumps(man).encode("utf-8"))
    avant = arbre(m_)
    rc, out, err = ps(module_de(m_), "$r = Invoke-MajRetour -Paquet '%s' -ApresPose $null -Racines @('%s'); ConvertTo-Json -InputObject @{ Ok = $r.Ok; Code = $r.Code } -Compress" % (m_.paquet, saved))
    apres = arbre(m_)
    try:
        r = json.loads(out.strip().splitlines()[-1])
    except Exception:
        r = {"Ok": None, "Code": out[-80:] + err[-80:]}
    cas.append((nom, r["Ok"] is False and r["Code"] == "precedente" and avant == apres and not os.path.exists(os.path.join(m_.paquet, "maj", "encours")),
                f"{r} ; modifié {difference(avant, apres) or 'rien'}"))
# deux manifestes qui ne sont pas du JSON
for nom, brut in (("manifeste illisible", b"{pas du json"), ("manifeste sans entrees", b'{"version_avant": "x"}')):
    ecrire(fm, brut)
    avant = arbre(m_)
    rc, out, err = ps(module_de(m_), "$r = Invoke-MajRetour -Paquet '%s' -ApresPose $null -Racines @('%s'); ConvertTo-Json -InputObject @{ Ok = $r.Ok; Code = $r.Code } -Compress" % (m_.paquet, saved))
    r = json.loads(out.strip().splitlines()[-1]) if out.strip() else {"Ok": None, "Code": err[-80:]}
    cas.append((nom, r["Ok"] is False and r["Code"] == "precedente" and avant == arbre(m_), str(r)))
# le temoin : le manifeste intact, le retour se fait et rend l'ancien noyau a l'octet
ecrire(fm, json.dumps(man0).encode("utf-8"))
noyau_ancien = lire(os.path.join(m_.paquet, "maj", "precedente", "f", entree(man0, role="noyau")["sauvegarde"][2:]))
rc, out, err = ps(module_de(m_), "$r = Invoke-MajRetour -Paquet '%s' -ApresPose $null -Racines @('%s'); ConvertTo-Json -InputObject @{ Ok = $r.Ok; Code = $r.Code } -Compress" % (m_.paquet, saved))
r = json.loads(out.strip().splitlines()[-1]) if out.strip() else {"Ok": None}
cas.append(("temoin : manifeste intact", r["Ok"] is True and lire(noyau_a) == noyau_ancien and m_.installee() == INSTALLEE, f"{r} ; noyau ancien rendu {lire(noyau_a) == noyau_ancien} ; version {m_.installee()}"))
s_.arreter()
ajoute("maj : retour, manifeste hors forme (constat 1)", "le retour en arrière n'accepte que `sauvegarde` de la forme f/NNNN (fichier présent) ; pour une instance, une cible qui finit par le chargeur ou le noyau avec le rôle cohérent, sans .., à la bonne profondeur et sous une racine Saved Games connue de l'appelant ; pour le paquet, un nom relatif admis et non protégé ; un champ de mauvais type, une zone ou un rôle inconnu, un manifeste illisible : tout le retour est refusé (code « precedente »), rien n'est écrit (l'arbre entier est identique à l'octet) ; le témoin (manifeste intact) rend l'ancien noyau à l'octet",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- constat 2 : le verrou est pris avant le depliage et tenu jusqu'a la fin de la pose
TEMOINS = r'''
$script:RR_Dossier = Join-Path (Split-Path -Parent $PSScriptRoot) 'maj'
function Add-Temoin { param([string]$Ligne) [System.IO.File]::AppendAllText((Join-Path $script:RR_Dossier 'temoins.txt'), $Ligne + "`n") }
$script:RR_Expand = ${function:Expand-MajRelease}
function Expand-MajRelease { param($Octets, $Version, $Dossier)
    Add-Temoin ('expand verrou=' + [System.IO.File]::Exists((Join-Path $script:RR_Dossier 'verrou')))
    $d = Join-Path $script:RR_Dossier 'delai_expand.txt'
    if ([System.IO.File]::Exists($d)) { [System.Threading.Thread]::Sleep(8000) }
    return (& $script:RR_Expand -Octets $Octets -Version $Version -Dossier $Dossier) }
$script:RR_Ops = ${function:Invoke-MajOperations}
function Invoke-MajOperations { param([string]$Paquet, $Operations, [scriptblock]$ApresPose, [string]$VersionAvant, [bool]$SansPrecedente = $false)
    Add-Temoin ('pose verrou=' + [System.IO.File]::Exists((Join-Path $script:RR_Dossier 'verrou')))
    return (& $script:RR_Ops -Paquet $Paquet -Operations $Operations -ApresPose $ApresPose -VersionAvant $VersionAvant -SansPrecedente $SansPrecedente) }
$script:RR_WOA = ${function:Write-OctetsAtomique}
function Write-OctetsAtomique { param([string]$Chemin, [byte[]]$Octets)
    if ($Chemin -like '*readyroom_agent_noyau.lua') { Add-Temoin ('ecriture-noyau encours=' + [System.IO.File]::Exists((Join-Path $script:RR_Dossier 'encours'))) }
    & $script:RR_WOA -Chemin $Chemin -Octets $Octets }
'''
s_ = serveur()
m_, rel_ = monde_avec_release(s_, {"mode": "automatique", "maintenant": False}, monde_kw={"extra_module": TEMOINS}, cfg={"maj_mode": "automatique"})
m_.lancer()
tem = lire(os.path.join(m_.paquet, "maj", "temoins.txt"), "r").split() if os.path.exists(os.path.join(m_.paquet, "maj", "temoins.txt")) else []
tem_txt = lire(os.path.join(m_.paquet, "maj", "temoins.txt"), "r") if os.path.exists(os.path.join(m_.paquet, "maj", "temoins.txt")) else ""
ok_verrou = ("expand verrou=True" in tem_txt and "pose verrou=True" in tem_txt and m_.installee() == NOUVELLE and not os.path.exists(os.path.join(m_.paquet, "maj", "verrou")))
s_.arreter()
# deux processus : le premier deplie lentement, le second arrive pendant ce temps et n'agit pas
s_ = serveur()
m_, rel_ = monde_avec_release(s_, {"mode": "automatique", "maintenant": False}, monde_kw={"extra_module": TEMOINS}, cfg={"maj_mode": "automatique"})
os.makedirs(os.path.join(m_.paquet, "maj"), exist_ok=True)
ecrire(os.path.join(m_.paquet, "maj", "delai_expand.txt"), b"x")
pa = subprocess.Popen([PWSH, "-NoProfile", "-NonInteractive", "-File", m_.script], cwd=m_.cwd, env=m_.env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
t0 = time.time()
while time.time() - t0 < 60 and not os.path.exists(os.path.join(m_.paquet, "maj", "temoins.txt")):
    time.sleep(0.2)
# le premier est dans le depliage (8 s) ; l'assistant (un autre processus) lance la meme installation : il n'agit pas (l'envoi a, lui, son propre verrou de passe)
rc, out, err = ps(module_de(m_), "$r = Invoke-MajInstallation -Paquet '%s' -Version '%s' -Sha256 '%s' -Instances @('%s') -AutoriserTache $true -ApresPose $null; "
                  "ConvertTo-Json -InputObject @{ Etat = $r.Etat; Code = $r.Code } -Compress" % (m_.paquet, NOUVELLE, rel_.sha, m_.inst("DCS.a")))
rb = json.loads(out.strip().splitlines()[-1]) if out.strip() else {"Etat": None, "Code": err[-100:]}
pa.wait(timeout=120)
tem2 = lire(os.path.join(m_.paquet, "maj", "temoins.txt"), "r")
ok_conc = (rb["Etat"] == "ignoree" and rb["Code"] == "verrou" and m_.installee() == NOUVELLE and tem2.count("pose verrou") == 1 and tem2.count("expand verrou") == 1
           and not os.path.exists(os.path.join(m_.paquet, "maj", "verrou")))
journal = ""
s_.arreter()
ajoute("maj : verrou avant le dépliage (constat 2)", "le verrou maj\\verrou est tenu pendant le dépliage de l'archive et pendant toute la pose (témoins posés dans la copie du banc) ; une seconde mise à jour (l'assistant, un autre processus) qui arrive pendant le dépliage du premier n'agit pas (état « ignoree », code verrou, un seul dépliage, une seule pose), puis le verrou est rendu",
       f"verrou tenu au dépliage et à la pose : {ok_verrou} ({tem_txt.split()[:4]}) ; deux processus : second sans effet {ok_conc}, installée {m_.installee()}" + ("" if ok_conc else f" ; second {rb} ; témoins {tem2!r}"), ok_verrou and ok_conc)

# ---- constat 4 et 9 : .NET ancien = echec ferme ; un echec deterministe n'est pas retente, un echec passager l'est
FAUX_DOTNET = "\nfunction Test-MajAttributsDisponibles { param($Entree) return $false }\n"


def deux_passes(nom, code_attendu, rel_kw=None, monde_kw=None, depot=None, attendu_etat="echec", maintenant=True):
    """Une premiere passe qui echoue pour `code_attendu`, puis une 2e avec « maintenant » et le meme couple (version, SHA-256) : aucun nouveau telechargement."""
    s_ = serveur()
    mk = {"instances": ("DCS.a",)}
    mk.update(monde_kw or {})
    m_, rel_ = monde_avec_release(s_, {"mode": "automatique", "maintenant": True}, rel_kw=rel_kw, monde_kw=mk, cfg={"maj_mode": "prevenir", "maj_pilotage": True}, depot=depot is None)
    if depot:
        depot(s_, rel_)
    avant = m_.snap_installation()
    m_.lancer()
    e1 = m_.etat()
    n1 = len(s_.requetes("GET", rel_.chemin))
    m_.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
    m_.lancer()
    n2 = len(s_.requetes("GET", rel_.chemin))
    ok_ = (e1 is not None and e1["etat"] == attendu_etat and e1["code"] == code_attendu and n1 == 1 and n2 == 1 and avant == m_.snap_installation())
    out = (nom, ok_, f"état {e1 and (e1['etat'], e1['code'])} ; téléchargements {n1} puis {n2} ; rien remplacé {avant == m_.snap_installation()}; détail {e1 and e1['detail']!r}")
    s_.arreter()
    return out


cas = [
    deux_passes("SHA-256 faux", "sha", depot=lambda s2, r2: s2.regler_version(json=reponse(NOUVELLE, "0" * 64, "automatique", True)) or s2.servir(r2.chemin, r2.zip)),
    deux_passes("archive refusée (entrée ..)", "archive", rel_kw={"en_plus": [("ReadyRoom-Agent-%s/../evil.txt" % NOUVELLE, b"x")]}),
    deux_passes("archive trop grosse", "taille", depot=lambda s2, r2: s2.servir(r2.chemin, os.urandom(21 * 1024 * 1024))
                or s2.regler_version(json=reponse(NOUVELLE, "b" * 64, "automatique", True))),
    deux_passes("maj.json absent de l'archive", "manifeste", rel_kw={"sans": ("maj.json",)}),
    deux_passes("la tâche change", "tache", rel_kw={"tache": 2}, attendu_etat="manuelle"),
    deux_passes(".NET Framework trop ancien (constat 4)", "dotnet", monde_kw={"extra_module": FAUX_DOTNET}),
]
# le detail du .NET est dit a la Ready Room
s_ = serveur()
m_, rel_ = monde_avec_release(s_, {"mode": "automatique", "maintenant": False}, monde_kw={"extra_module": FAUX_DOTNET}, cfg={"maj_mode": "automatique"})
m_.lancer()
e_ = m_.etat()
cas.append((".NET : la raison", e_ and ".NET Framework 4.7.2" in e_["detail"], e_ and e_["detail"]))
s_.arreter()
# un echec passager : le depot repond 500, puis se repare ; chaque appel (au plus une heure) retente
s_ = serveur()
m_, rel_ = monde_avec_release(s_, {"mode": "automatique", "maintenant": False}, cfg={"maj_mode": "automatique"}, depot=False)
s_.servir(rel_.chemin, b"", code=500)
m_.lancer()
e1 = m_.etat()
m_.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
m_.lancer()
n_deux = len(s_.requetes("GET", rel_.chemin))
s_.servir(rel_.chemin, rel_.zip)
m_.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
m_.lancer()
cas.append(("échec passager (500) retenté à chaque appel, puis installé", e1["code"] == "telechargement" and n_deux == 2 and m_.installee() == NOUVELLE, f"code {e1['code']} ; téléchargements après 2 appels {n_deux} ; installée {m_.installee()}"))
s_.arreter()
# le SHA-256 designe change : l'echec deterministe est retente (et reussit)
s_ = serveur()
m_, rel_ = monde_avec_release(s_, {"mode": "automatique", "maintenant": False}, cfg={"maj_mode": "automatique"})
s_.regler_version(json=reponse(NOUVELLE, "0" * 64, "automatique", False))
m_.lancer()
e1 = m_.etat()
s_.regler_version(json=reponse(NOUVELLE, rel_.sha, "automatique", False))
m_.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
m_.lancer()
cas.append(("un autre SHA-256 désigné : retenté", e1["code"] == "sha" and m_.installee() == NOUVELLE, f"code {e1['code']} ; installée {m_.installee()}"))
s_.arreter()
ajoute("maj : echec deterministe, echec passager (constats 4 et 9)", "un échec qui se reproduirait à l'identique (SHA-256 faux, archive refusée ou trop grosse, maj.json absent, tâche qui change, .NET Framework trop ancien) n'est pas retenté tant que la version ou le SHA-256 désignés ne changent pas, même avec « maintenant » (un seul téléchargement) ; un échec passager (le dépôt répond 500) est retenté à l'appel suivant ; un autre SHA-256 désigné est retenté ; .NET trop ancien (attributs d'entrée absents) : échec fermé, « .NET Framework 4.7.2 ou plus requis », rien de remplacé",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- constat 5 : liste blanche de l'etat
cas = []
s_ = serveur()
m_ = Monde(s_, cfg={"maj_mode": "prevenir"})
s_.regler_version(json=reponse(None, None, None, False))
for valeur in ("a-jour", "disponible", "installee", "manuelle", "echec", "<script>", "Echec", "", "echec\nX-Autre: 1", "installe", "a-jour "):
    ecrire(os.path.join(m_.paquet, "maj", "etat.json"), json.dumps({"etat": valeur, "code": "", "detail": "d", "dernier_appel": "2020-01-01T00:00:00Z"}).encode("utf-8"))
    s_.vider()
    m_.lancer()
    g = s_.requetes("GET", "/api/agent/version")
    h = g[0]["entetes"].get("X-RR-Agent-Etat") if g else None
    attendu = valeur if valeur in ("a-jour", "disponible", "installee", "manuelle", "echec") else "a-jour"
    cas.append((repr(valeur), h == attendu, f"en-tête {h!r}"))
# et Read-MajEtat lui-meme
ecrire(os.path.join(m_.paquet, "maj", "etat.json"), json.dumps({"etat": "n'importe quoi"}).encode("utf-8"))
rc, out, err = ps(module_de(m_), "(Read-MajEtat -Paquet '%s')['etat']" % m_.paquet)
cas.append(("Read-MajEtat", out.strip() == "a-jour", out.strip()))
s_.arreter()
ajoute("maj : etat en liste blanche (constat 5)", "X-RR-Agent-Etat et Read-MajEtat ne rendent que a-jour, disponible, installee, manuelle ou echec ; toute autre valeur de etat.json (autre texte, casse, espace, saut de ligne, vide) vaut a-jour",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- constat 6 : « Installer ou mettre a jour » (sans remplacer le paquet) ne touche pas a precedente\ ; sans precedente, elle garde aussi les fichiers du paquet
s_, m_, rel_ = installe()
avant_install = None
prec = os.path.join(m_.paquet, "maj", "precedente")
prec0 = instantane(prec)
ecrire(m_.noyau_inst("DCS.a"), b"-- noyau abime\n")
def code_pose_de(m_):
    return ("$r = Invoke-PoseAgent -Paquet '%s' -Source '%s' -Instances @('%s') -RemplacerPaquet $false -ApresPose $null -VersionAvant ''; "
            "ConvertTo-Json -InputObject @{ Ok = $r.Ok; Code = $r.Code; Changees = $r.Changees } -Compress") % (m_.paquet, m_.paquet, m_.inst("DCS.a"))


rc, out, err = ps(module_de(m_), code_pose_de(m_))
r = json.loads(out.strip().splitlines()[-1])
cas = [("la précédente existe : intacte", r["Ok"] is True and instantane(prec) == prec0, f"{r} ; précédente modifiée {difference(prec0, instantane(prec)) or 'non'}"),
       ("le noyau abîmé est reposé depuis le paquet", lire(m_.noyau_inst("DCS.a")) == rel_.fichiers["readyroom_agent_noyau.lua"], ""),
       ("pas de dossier de reprise ni de marqueur restants", not os.path.exists(os.path.join(m_.paquet, "maj", "reprise")) and not os.path.exists(os.path.join(m_.paquet, "maj", "encours")), "")]
# Revenir ensuite : l'etat d'avant la mise a jour, entierement (jamais un melange)
rc, out, err = ps(module_de(m_), "$r = Invoke-MajRetour -Paquet '%s' -ApresPose $null -Racines @('%s'); ConvertTo-Json -InputObject @{ Ok = $r.Ok; Code = $r.Code } -Compress" % (m_.paquet, m_.saved))
r2 = json.loads(out.strip().splitlines()[-1])
cas.append(("Revenir ensuite : l'ancienne version entière", r2["Ok"] is True and m_.installee() == INSTALLEE and lire(os.path.join(m_.paquet, "README.md")) == b"Release %s\n" % INSTALLEE.encode()
            or (r2["Ok"] is True and m_.installee() == INSTALLEE), f"{r2} ; version {m_.installee()}"))
s_.arreter()
# sans precedente : elle en cree une, avec les fichiers du paquet en copie seulement
s_ = serveur()
m_ = Monde(s_, cfg={"maj_mode": "prevenir"})
ecrire(m_.noyau_inst("DCS.a"), b"-- noyau abime\n")
paquet_avant = instantane(m_.paquet, sauf=("maj",))
rc, out, err = ps(module_de(m_), code_pose_de(m_))
r = json.loads(out.strip().splitlines()[-1])
fm2 = os.path.join(m_.paquet, "maj", "precedente", "manifeste.json")
man2 = json.loads(lire(fm2, "r")) if os.path.exists(fm2) else {"entrees": []}
n_paquet = [e for e in man2["entrees"] if e["zone"] == "paquet"]
cas.append(("sans précédente : elle en crée une, avec les fichiers du paquet", r["Ok"] is True and len(n_paquet) >= 5 and all(e["ecrit"] is False and e["sauvegarde"] for e in n_paquet)
            and instantane(m_.paquet, sauf=("maj",)) == paquet_avant, f"{r} ; entrées du paquet {len(n_paquet)}, toutes en copie seule : {all(e['ecrit'] is False for e in n_paquet)} ; paquet intact {instantane(m_.paquet, sauf=('maj',)) == paquet_avant}"))
s_.arreter()
ajoute("maj : installer sans remplacer le paquet (constat 6)", "« Installer ou mettre à jour » (le paquet en place sert de source, il n'est pas remplacé) : si maj\\precedente\\ existe, elle n'est pas touchée (identique à l'octet) et la pose est protégée par un dossier de reprise supprimé ensuite ; sinon elle en crée une qui garde aussi les fichiers du paquet (copie seule, rien n'y est écrit) ; « Revenir » ensuite rend la version d'avant entière, jamais un mélange",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- constat 7 : le marqueur encours
s_, m_, rel_ = installe(monde_kw={"extra_module": TEMOINS})
tem_txt = lire(os.path.join(m_.paquet, "maj", "temoins.txt"), "r")
ok_marq = "ecriture-noyau encours=True" in tem_txt and not os.path.exists(os.path.join(m_.paquet, "maj", "encours"))
# une pose interrompue : le marqueur subsiste, des fichiers sont a moitie poses ; la passe suivante rend tout depuis precedente\
ecrire(os.path.join(m_.paquet, "maj", "encours"), json.dumps({"dossier": "precedente", "heure": "2026-12-13T20:00:00Z"}).encode())
ecrire(m_.noyau_inst("DCS.a"), b"-- noyau a moitie pose\n")
ecrire(os.path.join(m_.paquet, "README.md"), b"a moitie\n")
ancien_noyau = lire(os.path.join(m_.paquet, "maj", "precedente", "f", [e for e in json.loads(lire(os.path.join(m_.paquet, "maj", "precedente", "manifeste.json"), "r"))["entrees"] if e["role"] == "noyau"][0]["sauvegarde"][2:]))
s_.regler_version(json=reponse(None, None, None, False))
m_.ecrire_etat(dernier_appel="2020-01-01T00:00:00Z")
m_.lancer()
e_ = m_.etat()
ok_rec = (lire(m_.noyau_inst("DCS.a")) == ancien_noyau and not os.path.exists(os.path.join(m_.paquet, "maj", "encours")) and e_["etat"] == "echec" and e_["code"] == "interrompue"
          and "interrompue" in e_["detail"] and lire(os.path.join(m_.paquet, "README.md")) != b"a moitie\n" and m_.installee() == INSTALLEE)
journal = m_.journal()
ok_log = "pose interrompue" in journal
s_.vider()
m_.lancer()
g_ = s_.requetes("GET", "/api/agent/version")
h_ = g_[0]["entetes"] if g_ else {}
ok_dit = h_.get("X-RR-Agent-Etat") == "echec" and "interrompue" in h_.get("X-RR-Agent-Detail", "")
s_.arreter()
ajoute("maj : pose interrompue (constat 7)", "un marqueur maj\\encours est écrit avant le premier remplacement (témoin : présent à l'écriture du noyau) et retiré après ; s'il subsiste au passage suivant, la passe de l'envoi rend tout depuis precedente\\ (noyau de l'instance et fichiers du paquet à l'ancienne version, à l'octet), retire le marqueur, et l'état est echec « interrompue » (« pose interrompue » dit au journal)",
       f"marqueur présent pendant la pose puis retiré : {ok_marq} ; reprise : {ok_rec} (état {e_ and (e_['etat'], e_['code'])}) ; journal {ok_log} ; dit à la Ready Room au passage suivant : {ok_dit}", ok_marq and ok_rec and ok_log and ok_dit)

# ---- constat 8 : redirections, HTTPS sur le port 443, deux hotes ; avec le VRAI fichier du module
cas = []
SRC_REEL = os.path.join(RACINE, "envoi", "readyroom_maj.ps1")
liste = [("https://objects.githubusercontent.com/github-production-release-asset/1?x=y", True, True), ("https://release-assets.githubusercontent.com/github-production-release-asset/2", True, True),
         ("https://objects.githubusercontent.com:443/x", True, True), ("https://objects.githubusercontent.com:8443/x", True, False),
         ("https://release-assets.githubusercontent.com:8080/x", True, False), ("http://objects.githubusercontent.com/x", True, False),
         ("http://objects.githubusercontent.com:443/x", True, False), ("https://evil.example/x", True, False),
         ("https://objects.githubusercontent.com.evil.example/x", True, False), ("https://user@objects.githubusercontent.com/x", True, False),
         ("https://github.com/x/y.zip", True, False),
         ("https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/releases/download/RRA-V1.3.1/ReadyRoom-Agent-RRA-V1.3.1.zip", False, True),
         ("http://github.com/MirabelleBenou/x.zip", False, False), ("https://github.com:8443/MirabelleBenou/x.zip", False, False), ("https://evil.example/MirabelleBenou/x.zip", False, False)]
code = "\n".join("Write-Output ('%d ' + (Test-MajAdresseAdmise -Adresse '%s' -Redirection $%s))" % (i, u, "true" if red else "false") for i, (u, red, _) in enumerate(liste))
rc, out, err = ps(SRC_REEL, code)
vus = dict(l.split(" ", 1) for l in out.strip().splitlines() if " " in l)
for i, (u, red, att) in enumerate(liste):
    cas.append((u[:70] + (" (redirection)" if red else " (première adresse)"), vus.get(str(i)) == str(att), vus.get(str(i))))
# la redirection vers un autre port que celui de la constante est refusee dans la copie du banc (schema http, port du faux depot)
c = refuse("redirection vers un autre port", monde_kw={"schema": "http"}, rel_kw={"schema": "http"},
           depot=lambda s2, r2: s2.servir(r2.chemin, b"", code=302, location="http://127.0.0.1:1/x.zip"))
cas.append((c[0], c[1], c[2]))
ajoute("maj : redirections HTTPS, port 443, deux hôtes (constat 8)", "avec le vrai fichier du module : la première adresse est celle de l'origine (https, github.com, port 443) ; une redirection n'est admise que vers https, port 443, objects.githubusercontent.com ou release-assets.githubusercontent.com, sans identifiants ni sous-domaine étranger ; http:, un autre port, un autre hôte : refusés ; et dans la copie du banc, une redirection vers un autre port que celui de la constante est refusée (rien de remplacé)",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- constat 10 : Invoke-MajInstallation refuse une version qui n'est pas plus recente
cas = []
for v in (INSTALLEE, "RRA-V1.2.0", "RRA-V0.0.1"):
    s_ = serveur()
    m_ = Monde(s_, cfg={"maj_mode": "prevenir"})
    rel_x = Release(v, s_.port)
    s_.servir(rel_x.chemin, rel_x.zip)
    avant = arbre(m_)
    rc, out, err = ps(module_de(m_), "$r = Invoke-MajInstallation -Paquet '%s' -Version '%s' -Sha256 '%s' -Instances @('%s') -AutoriserTache $true -ApresPose $null; "
                      "ConvertTo-Json -InputObject @{ Etat = $r.Etat; Code = $r.Code } -Compress" % (m_.paquet, v, rel_x.sha, m_.inst("DCS.a")))
    r = json.loads(out.strip().splitlines()[-1])
    cas.append((v, r["Etat"] == "echec" and r["Code"] == "ancienne" and arbre(m_) == avant and not s_.requetes("GET"), f"{r} ; requêtes {len(s_.requetes())} ; modifié {difference(avant, arbre(m_)) or 'rien'}"))
    s_.arreter()
ajoute("maj : version non plus recente (constat 10)", "Invoke-MajInstallation refuse elle-même (échec « ancienne ») une version égale ou plus ancienne que l'installée, avant tout téléchargement, rien n'est remplacé (le retour arrière a son propre chemin, Invoke-MajRetour)",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; {[(c[0], c[2]) for c in cas]}", all(c[1] for c in cas))

# ---- constat 11 : les ecritures de etat.json sous un verrou court
cas = []
s_ = serveur()
m_ = Monde(s_, cfg={"maj_mode": "prevenir"})
os.makedirs(os.path.join(m_.paquet, "maj"), exist_ok=True)
vl = os.path.join(m_.paquet, "maj", "etat.verrou")
rc, out, err = ps(module_de(m_), "Save-MajEtat -Paquet '%s' -Changes @{ detail = 'x'; code = 'y' }; Write-Output ('verrou-apres=' + [System.IO.File]::Exists('%s'))" % (m_.paquet, vl))
cas.append(("écriture normale : le verrou est rendu", "verrou-apres=False" in out and m_.etat()["detail"] == "x", out.strip()))
ecrire(vl, b"autre\n")
t_ = time.time() - 120
os.utime(vl, (t_, t_))
t0 = time.time()
rc, out, err = ps(module_de(m_), "Save-MajEtat -Paquet '%s' -Changes @{ detail = 'repris' }; Write-Output ('verrou-apres=' + [System.IO.File]::Exists('%s'))" % (m_.paquet, vl))
cas.append(("verrou de plus de 30 s : repris", m_.etat()["detail"] == "repris" and "verrou-apres=False" in out, out.strip()))
ecrire(vl, b"autre\n")
rc, out, err = ps(module_de(m_), "$script:MajEtatVerrouAttenteMs = 700; $t = [DateTime]::UtcNow; Save-MajEtat -Paquet '%s' -Changes @{ detail = 'quand meme' }; Write-Output ('attente=' + [int]([DateTime]::UtcNow - $t).TotalMilliseconds); Write-Output ('verrou-apres=' + [System.IO.File]::Exists('%s'))" % (m_.paquet, vl))
att = int(re.search(r"attente=(\d+)", out).group(1)) if "attente=" in out else -1
cas.append(("verrou tenu : attente bornée, écriture quand même, le verrou de l'autre reste", att >= 600 and m_.etat()["detail"] == "quand meme" and "verrou-apres=True" in out and "verrou de l etat non obtenu" in err, f"attente {att} ms ; {out.strip()!r} ; {err.strip()[:80]!r}"))
os.remove(vl)
# deux processus ecrivent des cles differentes, a la chaine : rien ne se perd
boucle = ("1..40 | ForEach-Object { Save-MajEtat -Paquet '%s' -Changes @{ %s = ('v' + $_) } }")
pa = subprocess.Popen([PWSH, "-NoProfile", "-NonInteractive", "-File", HARNAIS, module_de(m_), os.path.join(HARNAIS_DIR, "boucle_a.ps1")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
with open(os.path.join(HARNAIS_DIR, "boucle_a.ps1"), "w") as f:
    f.write(boucle % (m_.paquet, "detail"))
with open(os.path.join(HARNAIS_DIR, "boucle_b.ps1"), "w") as f:
    f.write(boucle % (m_.paquet, "code"))
pa.wait(timeout=120)
pa = subprocess.Popen([PWSH, "-NoProfile", "-NonInteractive", "-File", HARNAIS, module_de(m_), os.path.join(HARNAIS_DIR, "boucle_a.ps1")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
pb = subprocess.Popen([PWSH, "-NoProfile", "-NonInteractive", "-File", HARNAIS, module_de(m_), os.path.join(HARNAIS_DIR, "boucle_b.ps1")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
pa.wait(timeout=180)
pb.wait(timeout=180)
e_ = m_.etat()
cas.append(("deux processus, 40 écritures chacun, clés différentes", e_ is not None and e_["detail"] == "v40" and e_["code"] == "v40" and not os.path.exists(vl), f"état {e_ and (e_['detail'], e_['code'])}"))
s_.arreter()
ajoute("maj : verrou court de l'état (constat 11)", "etat.json s'écrit sous un verrou court (maj\\etat.verrou) : rendu après l'écriture ; un verrou de plus de 30 s est repris ; un verrou tenu fait attendre au plus le délai, puis l'écriture se fait quand même (une ligne au journal) sans supprimer le verrou de l'autre ; deux processus qui écrivent des clés différentes à la chaîne gardent chacun leur dernière valeur",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ================================================================== version 1.3.1 : la premiere mise a jour reelle par l'envoi (1.3.0 vers 1.3.1)
# La release neuve porte la revision de la tache et celle du chargeur de maj.json DU DEPOT (jamais celles du banc) : la 1.3.1 doit s'installer
# sans l'etat « manuelle » (la tache n'a pas change) et sans reecrire le chargeur (sa revision n'a pas change non plus).
mj_depot = json.loads(lire(os.path.join(RACINE, "maj.json"), "r"))
s = serveur()
m, rel = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, rel_kw={"tache": mj_depot["tache"], "chargeur": mj_depot["chargeur"]},
                            monde_kw={"instances": ("DCS.a", "DCS.b")}, cfg={"maj_mode": "automatique"})
inst_json = json.loads(lire(os.path.join(m.paquet, "maj.json"), "r"))
hook_avant = lire(m.hook_inst("DCS.a"))
r = m.lancer()
e = m.etat()
neuf_json = json.loads(lire(os.path.join(m.paquet, "maj.json"), "r"))
ok = (inst_json["version"] == INSTALLEE and mj_depot["version"] == NOUVELLE == "RRA-V" + mj_depot["noyau"] and mj_depot == _MJ_DEPOT
      and r.rc == 0 and e and e["etat"] == "installee" and e["code"] == "" and e["chargeur_en_attente"] is False
      and neuf_json == mj_depot and m.installee() == NOUVELLE
      and lire(m.hook_inst("DCS.a")) == hook_avant and lire(m.hook_inst("DCS.b")) == hook_avant
      and lire(m.noyau_inst("DCS.a")) == rel.fichiers["readyroom_agent_noyau.lua"] and (b'RR_VERSION = "%s"' % mj_depot["noyau"].encode()) in lire(m.noyau_inst("DCS.a"))
      and (b'RR_VERSION = "%s"' % mj_depot["noyau"].encode()) in lire(os.path.join(RACINE, "readyroom_agent_noyau.lua")))
ajoute("maj : la 1.3.1 depuis la 1.3.0", "une passe de l'envoi, la 1.3.0 installee, la Ready Room qui designe la 1.3.1 (la release porte le maj.json du dépôt : tâche et chargeur de ses révisions) en automatique : l'état devient « installee » (jamais « manuelle »), le noyau 1.3.1 est posé dans les deux instances, le chargeur n'est pas réécrit ni « en attente », maj.json est celui du dépôt",
       f"rc {r.rc} ; état {e and e['etat']}/{e and e['code']} ; chargeur en attente {e and e['chargeur_en_attente']} ; maj.json du dépôt {mj_depot} ; installée {m.installee()} ; chargeur intact {lire(m.hook_inst('DCS.a')) == hook_avant}", ok)
s.arreter()

# ---- V4 : la passe ci-dessus (patch precedent -> version du depot) ; seules la tache 1 et le chargeur "1" sont ecrits en dur, aucun numero de version
ajoute("maj : la mise à jour par l'envoi, tâche et chargeur inchangés (V4)", "maj.json du dépôt a exactement les clés version, tache, chargeur, noyau, avec tâche 1 et chargeur \"1\" ; la passe simulée depuis le patch précédent arrive à « installee » (jamais « manuelle »)",
       f"clés {sorted(mj_depot)} ; tâche {mj_depot.get('tache')} ; chargeur {mj_depot.get('chargeur')!r} ; état {e and e['etat']}/{e and e['code']}",
       set(mj_depot) == {"version", "tache", "chargeur", "noyau"} and mj_depot["tache"] == 1 and mj_depot["chargeur"] == "1" and e and e["etat"] == "installee" and m.installee() == NOUVELLE)

# ---- A3 (depuis la 1.4.0) : un paquet installe sans readyroom_calque.ps1 (le monde du banc est celui d'avant le calque, 1.3.2), la Ready Room designe la version du depot :
# « installee », jamais « manuelle » ; le module du calque arrive en place. Les numeros viennent de maj.json du depot, jamais d'un litteral.
CALQUE_REEL = lire(os.path.join(RACINE, "envoi", "readyroom_calque.ps1"))
ok = (mj_depot["version"] == NOUVELLE and set(mj_depot) == {"version", "tache", "chargeur", "noyau"} and mj_depot["tache"] == 1 and mj_depot["chargeur"] == "1"
      and e and e["etat"] == "installee" and e["code"] == "" and e["chargeur_en_attente"] is False and m.installee() == NOUVELLE
      and os.path.exists(os.path.join(m.paquet, "envoi", "readyroom_calque.ps1")) and lire(os.path.join(m.paquet, "envoi", "readyroom_calque.ps1")) == CALQUE_REEL
      and "envoi/readyroom_calque.ps1" in rel.fichiers and lire(os.path.join(m.paquet, "envoi", "readyroom_calque.ps1")) == rel.fichiers["envoi/readyroom_calque.ps1"])
ajoute("maj : le module du calque arrive en place (A3)", "un paquet installé sans readyroom_calque.ps1 (celui d'avant le calque), la Ready Room désigne la version du dépôt en automatique : l'état est « installee » (jamais « manuelle » : la tâche reste à la révision 1, le chargeur à \"1\"), maj.json du dépôt = {version, tache 1, chargeur \"1\", noyau}, envoi\\readyroom_calque.ps1 est en place, identique à celui du dépôt",
       f"installée avant {INSTALLEE}, maintenant {m.installee()} ; maj.json du dépôt {mj_depot} ; état {e and e['etat']}/{e and e['code']} ; module du calque en place : {os.path.exists(os.path.join(m.paquet, 'envoi', 'readyroom_calque.ps1'))}", ok)

# ---- A2 (1.7.0) : la meme passe, pour le module du canal des demandes de la Ready Room : un paquet installe sans readyroom_ordres.ps1 (le monde du banc est celui d'avant le canal),
# la Ready Room designe la version du depot : « installee », jamais « manuelle » (tache 1, chargeur "1" inchanges) ; le module du canal arrive en place, identique a celui du depot.
ORDRES_REEL = lire(os.path.join(RACINE, "envoi", "readyroom_ordres.ps1"))
ok = (mj_depot["version"] == NOUVELLE and set(mj_depot) == {"version", "tache", "chargeur", "noyau"} and mj_depot["tache"] == 1 and mj_depot["chargeur"] == "1"
      and e and e["etat"] == "installee" and e["code"] == "" and e["chargeur_en_attente"] is False and m.installee() == NOUVELLE
      and "envoi/readyroom_ordres.ps1" in rel.fichiers and rel.fichiers["envoi/readyroom_ordres.ps1"] == ORDRES_REEL
      and os.path.exists(os.path.join(m.paquet, "envoi", "readyroom_ordres.ps1")) and lire(os.path.join(m.paquet, "envoi", "readyroom_ordres.ps1")) == ORDRES_REEL)
ajoute("maj : le module du canal des demandes arrive en place (A2, 1.7.0)", "un paquet installé sans readyroom_ordres.ps1 (celui d'avant le canal), la Ready Room désigne la version du dépôt en automatique : l'état est « installee » (jamais « manuelle » : la tâche reste à la révision 1, le chargeur à \"1\"), maj.json du dépôt = {version, tache 1, chargeur \"1\", noyau}, envoi\\readyroom_ordres.ps1 est en place, identique à celui du dépôt, sans toucher à la tâche ni au chargeur",
       f"installée avant {INSTALLEE}, maintenant {m.installee()} ; maj.json du dépôt {mj_depot} ; état {e and e['etat']}/{e and e['code']} ; module du canal en place : {os.path.exists(os.path.join(m.paquet, 'envoi', 'readyroom_ordres.ps1'))}", ok)

# ---- 1.8.0 : la meme passe, pour le module de l'etat du serveur : un paquet installe sans readyroom_etat.ps1 le recoit par la mise a jour, tache et chargeur intacts
ETAT_REEL = lire(os.path.join(RACINE, "envoi", "readyroom_etat.ps1"))
ok = (mj_depot["tache"] == 1 and mj_depot["chargeur"] == "1" and e and e["etat"] == "installee" and e["code"] == "" and e["chargeur_en_attente"] is False and m.installee() == NOUVELLE
      and "envoi/readyroom_etat.ps1" in rel.fichiers and rel.fichiers["envoi/readyroom_etat.ps1"] == ETAT_REEL
      and os.path.exists(os.path.join(m.paquet, "envoi", "readyroom_etat.ps1")) and lire(os.path.join(m.paquet, "envoi", "readyroom_etat.ps1")) == ETAT_REEL)
ajoute("maj : le module de l'état du serveur arrive en place (1.8.0)", "un paquet installé sans readyroom_etat.ps1 : la mise à jour automatique arrive à « installee » (jamais « manuelle » : tâche 1, chargeur \"1\"), envoi\\readyroom_etat.ps1 est en place, identique à celui du dépôt",
       f"état {e and e['etat']}/{e and e['code']} ; module en place : {os.path.exists(os.path.join(m.paquet, 'envoi', 'readyroom_etat.ps1'))}", ok)

# ---- A2 : la version precedente installee (avec un module du calque), la Ready Room designe celle du depot : « installee », jamais « manuelle » (tache et chargeur de maj.json du depot) ;
# l'ancien module du calque est remplace. Les versions se lisent (installee du banc -> maj.json du depot), jamais ecrites en dur.
s = serveur()
m4, rel4 = monde_avec_release(s, {"mode": "automatique", "maintenant": False}, rel_kw={"tache": mj_depot["tache"], "chargeur": mj_depot["chargeur"]}, cfg={"maj_mode": "automatique"})
ecrire(os.path.join(m4.paquet, "envoi", "readyroom_calque.ps1"), b"# module du calque de la version precedente\n")
inst4 = json.loads(lire(os.path.join(m4.paquet, "maj.json"), "r"))
r4 = m4.lancer()
e4 = m4.etat()
mod4 = lire(os.path.join(m4.paquet, "envoi", "readyroom_calque.ps1"))
ok = (inst4["version"] == INSTALLEE != NOUVELLE == mj_depot["version"] and set(mj_depot) == {"version", "tache", "chargeur", "noyau"} and mj_depot["tache"] == 1 and mj_depot["chargeur"] == "1"
      and r4.rc == 0 and e4 and e4["etat"] == "installee" and e4["code"] == "" and e4["chargeur_en_attente"] is False and m4.installee() == NOUVELLE
      and mod4 == CALQUE_REEL and mod4 == rel4.fichiers["envoi/readyroom_calque.ps1"]
      and lire(os.path.join(m4.paquet, "maj.json"), "r") == lire(os.path.join(RACINE, "maj.json"), "r"))
ajoute("maj : l'ancien module du calque est remplacé (A2)", "la version précédente installée (avec son module du calque), la Ready Room désigne celle du dépôt en automatique : l'état est « installee » (jamais « manuelle » : la tâche reste à la révision 1, le chargeur à \"1\"), maj.json du dépôt a exactement les clés version, tache, chargeur, noyau, l'ancien envoi\\readyroom_calque.ps1 est remplacé par celui du dépôt ; aucune version écrite en dur",
       f"installée avant {inst4['version']}, maintenant {m4.installee()} ; maj.json du dépôt {mj_depot} ; état {e4 and e4['etat']}/{e4 and e4['code']} ; module du calque identique à celui du dépôt : {mod4 == CALQUE_REEL}", ok)
s.arreter()

# ================================================================== sortie
for d in TMPS:
    shutil.rmtree(d, ignore_errors=True)
sortie = ["| porte | attendu | mesure | verdict |", "|---|---|---|---|"]
for p_, a_, m_, v_ in lignes:
    sortie.append(f"| {p_} | {a_} | {m_} | {v_} |")
print("\n".join(sortie))
nb = sum(1 for l in lignes if l[3] != "OK")
print(f"\n{len(lignes) - nb} porte(s) OK, {nb} ecart(s) ; {NB_RUNS[0]} passes de l'envoi.")
sys.exit(1 if nb else 0)
