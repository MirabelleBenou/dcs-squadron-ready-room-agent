#!/usr/bin/env python3
"""Banc du canal d'ordres de la Ready Room (version 1.7.0) : joue chaque scenario contre un faux serveur (la fausse Ready Room, ses ordres, ses resultats, la route
de la version et le faux depot de releases, en local) et imprime le tableau.

Usage : python3 -B portes_ordres.py            (PWSH = chemin de pwsh, par defaut `pwsh`)

Chaque scenario vit dans un dossier temporaire neuf (le « monde ») :
  <monde>/paquet ordres/  le paquet installe : readyroom_agent*.lua, maj.json, envoi\\ (le vrai script d'envoi, le module du canal d'ordres, la copie du banc de
                          readyroom_maj.ps1, le vrai installateur), assistant\\ ; le chemin porte une espace
  <monde>/saved/          la racine Saved Games : DCS.a avec l'agent en place et son dossier Logs\\ReadyRoom (les .rrlog)
  <monde>/home, cwd       un HOME hors du monde et un dossier courant leurre
Le temps du passage se regle par le banc, comme les 120 s de la 1.5.0 : la copie du banc du module du canal ne differe du fichier du depot que par ses constantes
de duree (270 s, 265 s, 35 s, 15 s, 20 s, 5 s ramenees a quelques secondes) ; une seule porte garde les vraies valeurs, par lecture du module. La copie du banc de
readyroom_maj.ps1 ne differe du fichier du depot que par ses constantes d'origine (le faux depot). PowerShell est lance avec un environnement vide. Aucun appel reseau
reel : tout passe par 127.0.0.1. Code de sortie : 1 s'il reste au moins un ecart.
"""
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ici = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ici)
from faux_serveur import FauxServeur  # noqa: E402
from fixtures_maj import (module_banc, fichiers_release, Release, lire, ecrire, sha)  # noqa: E402

RACINE = os.environ.get("AGENT_RACINE") or os.path.dirname(os.path.dirname(ici))
ENVOI = os.environ.get("ENVOI") or os.path.join(RACINE, "envoi")
SCRIPT = os.path.join(ENVOI, "readyroom_envoi.ps1")
MODULE = os.path.join(ENVOI, "readyroom_ordres.ps1")
INSTALLEUR = os.path.join(ENVOI, "installer_envoi.ps1")
NOYAU_ASSISTANT = os.path.join(RACINE, "assistant", "noyau.ps1")
ANALYSE = os.path.join(ici, "analyse_ast.ps1")
PWSH = os.environ.get("PWSH") or "pwsh"
JETON = "JETON-ORDRES-BANC-0123456789"
ROUTE = "/api/agent/rrlog"
ROUTE_ORDRES = "/api/agent/ordres"
MAINTENANT = time.time()
MIN = 60

# les versions : celle du maj.json du depot est la neuve, l'installee est la publiee juste avant (section suivante du CHANGELOG) ; jamais ecrites en dur
MJ_DEPOT = json.loads(lire(os.path.join(RACINE, "maj.json"), "r"))
NOUVELLE = MJ_DEPOT["version"]
_vues = re.findall(r"(?m)^## (RRA-V\d+\.\d+\.\d+)", lire(os.path.join(RACINE, "CHANGELOG.md"), "r"))
INSTALLEE = _vues[_vues.index(NOUVELLE) + 1]
NOYAU_INST = INSTALLEE[len("RRA-V"):]

# le temps du banc : un passage de quelques secondes (les vraies valeurs : 270 s, 265 s, 35 s, 15 s, 20 s, 5 s)
ECHELLE = {"FinS": 8, "ReseauFinS": 9, "GetMinS": 2, "PostFinS": 10, "PostMinS": 1, "RrlogMaxS": 4, "RrlogEnvoiS": 5, "MajMaxS": 3, "DiagnosticMaxS": 6, "DelaiDiagnosticS": 2, "DelaiGetS": 3, "DelaiPostS": 2, "RepliS": 2, "RapideS": 1}
DERNIER = ECHELLE["ReseauFinS"] - ECHELLE["GetMinS"]       # le dernier GET commence au plus tard a cet instant (265 s en vrai : 285 - 20)

lignes = []
TMPS = []
NB_PASSES = [0]
JOURNAUX = []          # tout ce que le banc a lu comme sortie de l'envoi : la porte « secret » y cherche le jeton et les chemins
CHEMINS = []           # les dossiers des mondes : la porte « secret » cherche aussi ces chemins


def ajoute(porte, attendu, mesure, ok):
    lignes.append((porte, attendu, str(mesure), "OK" if ok else "ECART"))


def module_ordres(texte=None, **c):
    """La copie du banc du module : seules les constantes de duree changent (ECHELLE, puis c). `texte` : un autre texte de depart."""
    t = texte if texte is not None else lire(MODULE, "r")
    reg = dict(ECHELLE)
    reg.update(c)
    for nom, val in reg.items():
        t, n = re.subn(r"(?m)^\$script:Ordres" + nom + r" = [0-9.]+", lambda m, nom=nom, val=val: "$script:Ordres%s = %s" % (nom, val), t)
        assert n == 1, nom
    return t.encode("ascii")


# ------------------------------------------------------------------ fabrication
def contenu_rrlog(joueur=True, finir=True, graine=0):
    L = ["H\trrlog\t6\t1.7.0\tMission test\tCaucasus\t1985-06-15\t28800\t2026-12-19T20:00:00Z\trr_20261219-200000_Mission\t1"]
    if joueur:
        L.append("J\t5.000\t2026-12-19T20:00:05Z\tconnexion\t2\tPilote\tucid-0001\t2\t")
    for i in range(20):
        L.append("P\t%d.000\t%d\t%d\t%d\t5000\t%d\t150.0" % (i, 16777472 + i % 50, 100 + i, graine, i % 360))
    if finir:
        L.append("F\t2026-12-19T21:00:00Z\t3600.000\tfin\tH=1,C=9,J=%d,O=0,P=20,E=0,D=0,S=60,Z=0,M=0,A=0\t" % (1 if joueur else 0))
    return ("\n".join(L) + "\n").encode("utf-8")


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


SERVEURS = []          # tous les faux serveurs du banc : la porte « secret » relit ce qu'ils ont recu


def serveur(**kw):
    s = FauxServeur(jeton=JETON)
    s.regler(**kw)
    s.demarrer()
    SERVEURS.append(s)
    return s


def reponse_version(version=None, sha_=None, mode=None, maintenant=False):
    return {"version": version, "sha256": sha_, "mode": mode, "maintenant": maintenant}


class Resultat:
    def __init__(self, rc, sortie, duree, t0):
        self.rc, self.sortie, self.duree, self.t0 = rc, sortie, duree, t0


class Monde:
    """Un monde de banc. cfg : surcharges de la configuration (None : la cle est retiree). ordres : la cle « ordres » (None : absente). module : le texte du module
    du canal (None : la copie du banc ; False : le fichier est absent). script : le texte du script d'envoi (None : le vrai)."""

    # depuis la 1.9.0 une cle « ordres » ou « etat » absente vaut true : ce banc ecrit « etat » a false (surcharge par cfg ; None : la cle est retiree)
    def __init__(self, srv, cfg=None, ordres=True, module=None, script=None, avec_maj=True, constantes=None, avec_calque=False):
        self.srv = srv
        self.racine = tempfile.mkdtemp(prefix="rrordres_")
        TMPS.append(self.racine)
        self.monde = os.path.join(self.racine, "monde")
        self.paquet = os.path.join(self.monde, "paquet ordres")
        self.saved = os.path.join(self.monde, "saved")
        self.home = os.path.join(self.racine, "home")
        self.cwd = os.path.join(self.monde, "cwd")
        CHEMINS.extend([self.racine, self.monde, self.paquet, self.saved])
        for d in (self.paquet, self.saved, self.home, os.path.join(self.home, "tmp"), self.cwd):
            os.makedirs(d, exist_ok=True)
        fichiers = fichiers_release(INSTALLEE, srv.port, marque="installee", noyau_v=NOYAU_INST)
        fichiers["envoi/readyroom_maj.ps1"] = module_banc(srv.port, "https", ("127.0.0.1",), 2, None, "")
        fichiers["envoi/readyroom_envoi.ps1"] = lire(SCRIPT) if script is None else script
        fichiers.pop("envoi/readyroom_calque.ps1", None)
        if not avec_maj:
            fichiers.pop("envoi/readyroom_maj.ps1", None)
        if module is False:
            fichiers.pop("envoi/readyroom_ordres.ps1", None)
        elif module is None:
            fichiers["envoi/readyroom_ordres.ps1"] = module_ordres(**(constantes or {}))
        else:
            fichiers["envoi/readyroom_ordres.ps1"] = module
        for rel, o in fichiers.items():
            ecrire(os.path.join(self.paquet, rel), o)
        self.script = os.path.join(self.paquet, "envoi", "readyroom_envoi.ps1")
        self.dir_envoi = os.path.join(self.paquet, "envoi")
        self.inst = os.path.join(self.saved, "DCS.a")
        self.rr = os.path.join(self.inst, "Logs", "ReadyRoom")
        os.makedirs(self.rr, exist_ok=True)
        ecrire(os.path.join(self.inst, "Scripts", "Hooks", "readyroom_agent.lua"), lire(os.path.join(self.paquet, "readyroom_agent.lua")))
        ecrire(os.path.join(self.inst, "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua"), lire(os.path.join(self.paquet, "readyroom_agent_noyau.lua")))
        ecrire(os.path.join(self.inst, "Scripts", "ReadyRoom", "readyroom_agent_reglages.lua"), lire(os.path.join(self.paquet, "readyroom_agent_reglages.lua")))
        self.config_path = os.path.join(self.dir_envoi, "readyroom_envoi.json")
        self.ecrire_config(ordres=ordres, **(cfg or {}))

    def ecrire_config(self, ordres=True, **kw):
        c = {"adresse": self.srv.adresse, "jeton": JETON, "dossier": self.rr, "saved_games": self.saved, "etat": False}
        if ordres is not None:
            c["ordres"] = ordres
        c.update(kw)
        c = {k: v for k, v in c.items() if v is not None}
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(c, f)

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
        p = subprocess.run(self.commande(mode), cwd=self.cwd, env=self.env(), capture_output=True, timeout=timeout)
        NB_PASSES[0] += 1
        r = Resultat(p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace"), time.monotonic() - t0, t0)
        JOURNAUX.append(self.journal() + "\n" + r.sortie)
        return r

    def lancer_async(self, mode=None):
        self._t0 = time.monotonic()
        return subprocess.Popen(self.commande(mode), cwd=self.cwd, env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def finir_async(self, p, timeout=200):
        out, _ = p.communicate(timeout=timeout)
        NB_PASSES[0] += 1
        r = Resultat(p.returncode, out.decode("utf-8", "replace"), time.monotonic() - self._t0, self._t0)
        JOURNAUX.append(self.journal() + "\n" + r.sortie)
        return r

    # ---- fichiers
    def rrlog(self, nom, joueur=True, finir=True, age_s=2 * MIN, graine=0):
        p = os.path.join(self.rr, nom)
        ecrire(p, contenu_rrlog(joueur=joueur, finir=finir, graine=graine))
        t = time.time() - age_s
        os.utime(p, (t, t))
        return p

    def chemin_gardes(self):
        return os.path.join(self.dir_envoi, "readyroom_envoi.ordres")

    def gardes(self):
        """[(identifiant, type)] du fichier des ordres gardes ; None s'il n'y en a pas."""
        if not os.path.exists(self.chemin_gardes()):
            return None
        return [tuple(l.split("\t")[:2]) for l in lire(self.chemin_gardes(), "r").splitlines() if l]

    def marqueurs(self):
        return sorted(n for n in os.listdir(self.rr) if re.search(r"\.rrlog\.(envoye|sansjoueur|refuse)$", n))

    # ---- lectures
    def journal(self):
        p = os.path.join(self.dir_envoi, "readyroom_envoi.log")
        return open(p, encoding="utf-8", errors="replace").read() if os.path.exists(p) else ""

    def lignes_journal(self):
        res = []
        for l in self.journal().splitlines():
            c = l.split("\t")
            if len(c) >= 4:
                res.append((c[0], c[1], c[2], "\t".join(c[3:])))
        return res

    def lignes_ordres(self):
        return [x[3] for x in self.lignes_journal() if x[2] == "ordres"]

    def sans_ordres(self):
        """Le journal sans date : [(fichier, texte)] hors lignes du canal."""
        return [(x[2], x[3]) for x in self.lignes_journal() if x[2] != "ordres"]

    def etat(self):
        p = os.path.join(self.paquet, "maj", "etat.json")
        return json.loads(lire(p, "r")) if os.path.exists(p) else None

    def ecrire_etat(self, **kw):
        e = self.etat() or {}
        e.update(kw)
        ecrire(os.path.join(self.paquet, "maj", "etat.json"), json.dumps(e).encode())

    def appel_recent(self, etat="a-jour"):
        """Un etat de la mise a jour avec un dernier appel de la version tout recent : la passe elle-meme n'appelle pas la version (une fois par heure)."""
        self.ecrire_etat(etat=etat, code="", detail="", heure=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                         dernier_appel=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 120)), appel="ok", designee_version="", designee_sha256="", designee_mode="",
                         designee_maintenant=False, chargeur_en_attente=False, heure_install="")

    def installee(self):
        return json.loads(lire(os.path.join(self.paquet, "maj.json"), "r"))["version"]

    def instantane_sans_journal(self):
        return instantane(self.monde, sauf=("paquet ordres/envoi/readyroom_envoi.log", "paquet ordres/envoi/readyroom_envoi.log.1", "paquet ordres/envoi/readyroom_envoi.verrou"))


def ordre(i, type_="agent-version", **kw):
    o = {"id": "ordre-%d" % i, "type": type_, "emis": "2026-12-19T12:00:00Z"}
    o.update(kw)
    return o


def gets(srv):
    return srv.requetes("GET", ROUTE_ORDRES)


def posts_ordres(srv):
    return [r for r in srv.recus if r["methode"] == "POST" and r["chemin"].startswith(ROUTE_ORDRES + "/")]


def attendre(cond, delai=30.0):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if cond():
            return True
        time.sleep(0.05)
    return False


def departs(srv):
    """Les departs des appels du GET (l'horloge monotone du banc) : des requetes a moins de 0,4 s l'une de l'autre sont le meme appel (le client de PowerShell 7 retente seul
    une requete dont la connexion est coupee avant toute reponse)."""
    res = []
    for r in gets(srv):
        if not res or r["t"] - res[-1] > 0.4:
            res.append(r["t"])
    return res


def ecarts_gets(srv):
    """Les ecarts, en secondes, entre les departs de deux appels du GET successifs."""
    t = departs(srv)
    return [round(b - a, 2) for a, b in zip(t, t[1:])]


# ================================================================== analyse statique du module
def pwsh_json(argv, timeout=120):
    p = subprocess.run([PWSH, "-NoProfile", "-NonInteractive"] + argv, capture_output=True, timeout=timeout,
                       env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tempfile.gettempdir(), "DOTNET_NOLOGO": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1"})
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")


def ast(chemin):
    return json.loads(pwsh_json(["-File", ANALYSE, chemin])[1])


A_ORD = ast(MODULE)
A_ENV = ast(SCRIPT)
T_ORD = lire(MODULE)
TXT_ORD = T_ORD.decode("utf-8")
TXT_ENV = lire(SCRIPT).decode("utf-8")

PS7_TYPES = {"TernaryExpressionAst", "PipelineChainAst", "NullConditionalMemberAccessAst", "NullConditionalIndexExpressionAst"}
PS7_JETONS = {"QuestionQuestion", "QuestionQuestionEquals", "QuestionDot", "QuestionLBracket", "AndAnd", "OrOr", "Question"}
PS7_PARAMS = {"Parallel", "SkipCertificateCheck", "SkipHttpErrorCheck", "AsHashtable", "AsByteStream", "Depth", "ThrottleLimit",
              "NoProxy", "SslProtocol", "Authentication", "Token", "ResponseHeadersVariable"}
PS7_TEXTE = [r"ToHexString", r"HashData", r"\[(System\.)?IO\.Path\]::Join\(", r"GetRelativePath", r"\$IsWindows", r"\$IsLinux",
             r"\$IsMacOS", r"\$IsCoreCLR", r"\$PSStyle", r"Get-Error", r"Join-String", r"Test-Json", r"utf8NoBOM", r"::Move\([^)]*,[^)]*,"]
mauvais = []
if A_ORD["erreurs"]:
    mauvais.append("erreurs d'analyse : %s" % A_ORD["erreurs"][:2])
for k in sorted(PS7_TYPES & set(A_ORD["types"])):
    mauvais.append(f"type {k}")
for k in sorted(PS7_JETONS & set(A_ORD["jetons"])):
    mauvais.append(f"jeton {k}")
for k in sorted(PS7_PARAMS & set(A_ORD["params"])):
    mauvais.append(f"-{k}")
if A_ORD["clean"]:
    mauvais.append("bloc clean")
for rx in PS7_TEXTE:
    if re.search(rx, TXT_ORD):
        mauvais.append(rx)
if not all(b < 128 for b in T_ORD):
    mauvais.append("octet hors ASCII (PowerShell 5.1 lit un fichier sans BOM dans la page de code du systeme)")
if T_ORD.startswith(b"\xef\xbb\xbf"):
    mauvais.append("BOM")
if b"\r" in T_ORD:
    mauvais.append("fins de ligne CR")
ajoute("ordres : module à part, syntaxe et 5.1", "envoi\\readyroom_ordres.ps1 : le parseur de PowerShell le lit sans erreur ; aucune construction propre à PowerShell 7 (ni ?? ?. ternaire && || -Parallel -SkipCertificateCheck…), ni API .NET absente de 5.1, texte en ASCII pur sans BOM",
       "aucun écart" if not mauvais else "; ".join(mauvais), not mauvais)

OK_ORD = {"<dynamique>", "Add-Type", "New-Object", "ConvertFrom-Json", "Get-ErreurInterne", "Invoke-Passe", "Invoke-MajSurPasse", "Get-RacineSavedGames", "Join-Path", "Get-DiagRapport"} | set(A_ORD["fonctions"])
hors = [c for c in A_ORD["commandes"] if c not in OK_ORD]
interdit_txt = re.compile(r"Invoke-Expression|\biex\b|Invoke-WebRequest|Invoke-RestMethod|Start-BitsTransfer|Start-Process|Start-Sleep|DownloadString|DownloadFile|WebClient|"
                          r"Set-ExecutionPolicy|RunAs|Remove-Item|Net\.Sockets|TcpClient|Invoke-Command|Enable-PSRemoting|Get-Credential|ConvertTo-SecureString|-Verb|"
                          r"Register-ScheduledTask|Unregister-ScheduledTask|ExpandArchive|Expand-Archive|\[Microsoft\.Win32|Set-ItemProperty|New-ItemProperty|"
                          r"\$env:|GetEnvironmentVariable|\[ScriptBlock\]::Create|\.InvokeScript|Add-Type\s+-TypeDefinition|-Credential|ServerCertificateValidationCallback|"
                          r"ServerCertificateCustomValidationCallback|Set-Content|Add-Content|Out-File|New-Item|Copy-Item|Move-Item|\.Delete\(|WriteAll|File\]::(Create|Open|Move|Copy|Replace)|FileStream|"
                          r"Write-Host|Write-Output|Write-Error")
# 1.11.0 : la seule ecriture du module est le fichier des ordres gardes, entre ces deux lignes ; partout ailleurs, aucune
_debut_g, _fin_g = TXT_ORD.index("les ordres gardes : la seule ecriture du module"), TXT_ORD.index("fin de l'ecriture")
BLOC_GARDES, HORS_GARDES = TXT_ORD[_debut_g:_fin_g], TXT_ORD[:_debut_g] + TXT_ORD[_fin_g:]
ECRITURES_GARDES = {"WriteAll", ".Delete(", "File]::Move"}
trouve = [mm.group(0) for mm in interdit_txt.finditer(HORS_GARDES)] + [mm.group(0) for mm in interdit_txt.finditer(BLOC_GARDES) if mm.group(0) not in ECRITURES_GARDES]
if BLOC_GARDES.count("readyroom_envoi.ordres") != 1 or "Combine($PSScriptRoot, 'readyroom_envoi.ordres')" not in BLOC_GARDES:
    trouve.append("chemin des ordres gardes")
nb_send_ord = TXT_ORD.count(".SendAsync(")
nb_send_env = TXT_ENV.count(".SendAsync(")
charge = TXT_ENV.count(". (Join-Path $script:DossierScript 'readyroom_ordres.ps1')")
corps_etape = A_ENV["textes"].get("Invoke-EtapeOrdres", "")
garde_etape = ("-not $Cfg.Ordres" in corps_etape) and ("-ne 'periodique'" in corps_etape) and corps_etape.index("-not $Cfg.Ordres") < corps_etape.index("readyroom_ordres.ps1")
# depuis la 1.14.0, calque et mise a jour sont sautes pendant un arret de la machine, et la suite de l'arret vient apres le canal
appel_apres_maj = re.search(r"Invoke-EtapeMaj -Cfg \$cfg\s+\}\s+Invoke-EtapeOrdres -Cfg \$cfg\s+if \(\$script:ArretDispo\) \{ Invoke-ArretSuite \}\s+\}", TXT_ENV) is not None
ok = not hors and not trouve and nb_send_ord == 1 and nb_send_env == 1 and charge == 1 and garde_etape and appel_apres_maj
ajoute("ordres : interdits et chargement", "aucune commande hors liste blanche (ses fonctions, Get-ErreurInterne, Invoke-Passe, Invoke-MajSurPasse, Get-RacineSavedGames, Get-DiagRapport du module du diagnostic (1.10.0), Join-Path pour le charger, et quatre commandes de base) ; ni Invoke-Expression, ni téléchargement, ni élévation ; aucune écriture de fichier hors du bloc des ordres gardés (1.11.0), qui n'écrit que readyroom_envoi.ordres ; un seul appel réseau (SendAsync) dans le module et un seul dans le script d'envoi ; le script ne charge le module que par un point-source, dans Invoke-EtapeOrdres, après le test de la case et du mode périodique, et l'appelle dans le passage périodique après Invoke-EtapeMaj",
       f"commandes hors liste : {hors or 'aucune'} ; motifs interdits : {trouve or 'aucun'} ; SendAsync : module {nb_send_ord}, envoi {nb_send_env} ; points-sources : {charge} ; chargé après le test de la case et du mode : {garde_etape} ; appelé après la mise à jour : {appel_apres_maj}", ok)

# les vraies valeurs : par lecture du module (le banc ne joue que des temps ramenes a quelques secondes)
valeurs = {n: re.search(r"(?m)^\$script:Ordres" + n + r" = ([0-9.]+)", TXT_ORD) for n in ("FinS", "ReseauFinS", "GetMinS", "PostFinS", "PostMinS", "RrlogMaxS", "RrlogEnvoiS", "MajMaxS", "ParPassage", "AttenteS", "DelaiGetS", "DelaiPostS", "DelaiCedeS", "RepliS", "RapideS", "Max", "ReponseMax", "DetailMax", "DiagnosticMaxS", "DelaiDiagnosticS")}
vals = {n: (m.group(1) if m else None) for n, m in valeurs.items()}
attendu = {"FinS": "270", "ReseauFinS": "285", "GetMinS": "20", "PostFinS": "290", "PostMinS": "3", "RrlogMaxS": "200", "RrlogEnvoiS": "225", "MajMaxS": "150", "ParPassage": "30", "AttenteS": "25", "DelaiGetS": "35", "DelaiPostS": "15", "DelaiCedeS": "3", "RepliS": "20", "RapideS": "5", "Max": "10", "ReponseMax": "65536", "DetailMax": "200", "DiagnosticMaxS": "200", "DelaiDiagnosticS": "30"}
type_ent = re.search(r"(?m)^\$script:OrdresTypes = '([^']*)'", TXT_ORD)
url_get = "'?attente=' + $script:OrdresAttenteS" in TXT_ORD
sans_redir = "$h.AllowAutoRedirect = $false" in TXT_ORD
sans_expect = "$req.Headers.ExpectContinue = $false" in TXT_ORD
version_repli = re.search(r"(?m)^\$script:OrdresVersionRepli = '([^']*)'", TXT_ORD)
ajoute("ordres : les valeurs réelles (C2, C3, C5)", "270 s (le canal s'arrête), 285 s et 20 s (le délai du GET est ramené au temps restant jusqu'à 285 s, aucun GET ne commence si ce délai serait de moins de 20 s : 265 s), 290 s et 3 s (rien de réseau après 290 s, pas de POST de moins de 3 s), 200 s (l'ordre rrlog n'est pas lancé après), 225 s (aucun envoi de .rrlog ne commence après), 150 s (l'ordre agent-maj n'est pas lancé après), 30 ordres par passage, attente=25, 35 s le GET, 15 s le POST (3 s pour un « refuse » quand le signal de cession est là), 20 s de repli, 5 s pour un 204 rapide, 10 ordres par réponse, 64 Kio de corps lu, 200 caractères de détail ; X-RR-Agent-Ordres : rrlog,agent-maj,agent-version,diagnostic (1.10.0) ; aucune redirection suivie ; pas d'Expect: 100-continue ; la version rendue à défaut de maj.json est celle de maj.json du dépôt",
       f"{vals} ; types {type_ent and type_ent.group(1)} ; ?attente= construit de la constante : {url_get} ; sans redirection : {sans_redir} ; sans Expect : {sans_expect} ; version de repli {version_repli and version_repli.group(1)} (maj.json {NOUVELLE})",
       vals == attendu and type_ent and type_ent.group(1) == "rrlog,agent-maj,agent-version,diagnostic" and url_get and sans_redir and sans_expect and version_repli and version_repli.group(1) == NOUVELLE)


# ================================================================== la configuration : la cle « ordres » (B1)
td = tempfile.mkdtemp(prefix="rrordrescfg_")
TMPS.append(td)
os.makedirs(os.path.join(td, "dossier"))
cfgs = []
for nom_c, kw in (("coche", {"ordres": True}), ("decoche", {"ordres": False}), ("absente", {}), ("texte", {"ordres": "oui"}), ("nombre", {"ordres": 1}), ("nul", {"ordres": None}),
                  ("tableau", {"ordres": [True]}), ("texte_true", {"ordres": "true"})):
    c = {"adresse": "https://readyroom.exemple.org/api/agent/rrlog", "jeton": "abcDEF123_-.~", "dossier": os.path.join(td, "dossier")}
    c.update(kw)
    p_ = os.path.join(td, nom_c + ".json")
    json.dump(c, open(p_, "w"))
    cfgs.append(p_)
attendu_ordres = [True, False, True, False, False, False, False, False]
json.dump(cfgs, open(os.path.join(td, "liste.json"), "w"))
verdicts = {}
for nom_s, chemin_s in (("envoi", SCRIPT), ("installateur", INSTALLEUR), ("assistant", NOYAU_ASSISTANT)):
    rc, out = pwsh_json(["-File", os.path.join(ici, "essai_config.ps1"), chemin_s, os.path.join(td, "liste.json"), os.path.join(td, "sortie_%s.json" % nom_s)])
    sp = os.path.join(td, "sortie_%s.json" % nom_s)
    res = json.load(open(sp, encoding="utf-8-sig")) if os.path.exists(sp) else []
    verdicts[nom_s] = [x.get("ordres") if x.get("ok") else "refusee" for x in res]
ajoute("ordres : la clé de la configuration (B1)", "readyroom_envoi.json reçoit la clé facultative « ordres » (booléen) : Get-ConfigurationEnvoi (le même texte dans le script d'envoi, l'installateur et le noyau de l'assistant) rend Ordres vrai pour true ou absente (1.9.0) ; faux pour false et hors forme (texte, nombre, null, tableau), sans jamais refuser la configuration",
       f"Ordres rendu (coché, décoché, absente, texte, nombre, null, tableau, « true » texte) : {verdicts}", all(v == attendu_ordres for v in verdicts.values()))

# ================================================================== case decochee : la 1.6.0, a l'identique (A1)
NOM_A, NOM_B, NOM_C = "rr_20261219-100000_A.rrlog", "rr_20261219-100100_B.rrlog", "rr_20261219-100200_C.rrlog"


def monde_reference(s, **kw):
    """Le monde de reference de la 1.6.0 : un .rrlog fini avec joueur (part), un fini sans joueur, un en cours ; la mise a jour presente (son appel de la version tombe sur un JSON hors forme)."""
    m = Monde(s, **kw)
    m.rrlog(NOM_A, age_s=5 * MIN)
    m.rrlog(NOM_B, joueur=False, age_s=4 * MIN)
    m.rrlog(NOM_C, finir=False, age_s=1 * MIN)
    return m


def journal_1_6_0():
    """Ce que la 1.6.0 ecrit au journal dans le monde de reference (fichier, texte), sans date ni mode."""
    return [("-", "passe : debut"), ("DCS.a\\" + NOM_A, "envoye 201"), ("DCS.a\\" + NOM_B, "sans joueur : ne part pas"),
            ("DCS.a\\" + NOM_C, "en cours : laisse pour une passe suivante"),
            ("-", "passe : fin, envoyes 1, sans joueur 1, refuses 0, echecs 0, en cours 1"),
            ("maj", "appel de la version (installee %s, mode prevenir, pilotage non, etat a-jour)" % INSTALLEE), ("maj", "reponse 200 hors forme : rien, etat inchange")]


cas = []
for nom_c, ordres_v, module_v in (("clé hors forme (tableau)", [True], None), ("clé à false", False, None), ("clé à false, module absent", False, False), ("clé hors forme (texte)", "oui", None),
                                  ("clé hors forme (nombre)", 1, None), ("clé hors forme (texte \"true\")", "true", None)):
    s = serveur()
    s.poser_ordres({"ordres": [ordre(1, "rrlog")]})        # une Ready Room qui aurait un ordre : l'agent n'appelle pas
    m = monde_reference(s, ordres=ordres_v, module=module_v)
    r = m.lancer()
    appels = [(x["methode"], x["chemin"]) for x in s.recus]
    attendu_appels = [("POST", ROUTE), ("GET", "/api/agent/version")]
    ok = (r.rc == 0 and m.sans_ordres() == journal_1_6_0() and not [x for x in m.lignes_journal() if x[2] == "ordres"] and appels == attendu_appels
          and m.marqueurs() == [NOM_A + ".envoye", NOM_B + ".sansjoueur"] and not s.resultats() and r.duree < 30)
    cas.append((nom_c, ok, f"rc {r.rc} ; journal conforme : {m.sans_ordres() == journal_1_6_0()} ; appels {appels}"))
    s.arreter()
ajoute("ordres : clé coupée = la 1.6.0 (A1)", "« ordres » et « etat » à false, ou « ordres » hors forme (tableau, texte « oui », nombre, texte « true »), module présent ou non : aucun appel au canal (ni GET ni POST sur /api/agent/ordres), le journal est ligne pour ligne celui de la 1.6.0 dans le monde de référence (passe, un envoi, un sans joueur, un en cours, l'appel de la version), même code de sortie (0), mêmes marqueurs",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- l'extinction : aucun canal, case cochee
s = serveur()
s.poser_ordres({"ordres": [ordre(1, "rrlog")]})
m = monde_reference(s, ordres=True)
r = m.lancer("extinction")
appels = [(x["methode"], x["chemin"]) for x in s.recus]
ok = (r.rc == 0 and not gets(s) and not s.resultats() and not [x for x in m.lignes_journal() if x[2] == "ordres"] and [a_ for a_ in appels if a_[0] == "GET"] == []
      and m.marqueurs() == [NOM_A + ".envoye", NOM_B + ".sansjoueur", NOM_C + ".envoye"])
ajoute("ordres : l'extinction n'ouvre aucun canal", "clé true, mode extinction : aucun appel au canal, aucune ligne « ordres » au journal, le module n'est même pas lu ; l'extinction fait ce qu'elle faisait",
       f"rc {r.rc} ; appels {appels} ; lignes du canal {[x for x in m.lignes_journal() if x[2] == 'ordres']}", ok)
s.arreter()


# ================================================================== les trois ordres (C4)
def passe_avec_fichiers(m, s, fichiers, avant=None):
    """Lance la passe, attend que le GET du canal soit pose (la premiere reponse est retardee), depose les fichiers pendant l'attente, laisse finir."""
    p = m.lancer_async()
    assert attendre(lambda: gets(s), 40), "le canal ne s'est pas ouvert"
    if avant:
        avant()
    for f in fichiers:
        f()
    return m.finir_async(p)


def un_resultat(s, i):
    return next((j for (idr, j) in s.resultats() if idr == "ordre-%d" % i), None)


# ---- rrlog : un .rrlog pose pendant l'attente part ; le detail compte juste
s = serveur()
s.poser_ordres({"retard": 1.5, "ordres": [ordre(1, "rrlog")]}, {"statut": 404})
m = Monde(s)
m.appel_recent()
r = passe_avec_fichiers(m, s, [lambda: m.rrlog("rr_20261219-110000_A.rrlog", age_s=5 * MIN), lambda: m.rrlog("rr_20261219-110100_B.rrlog", joueur=False, age_s=4 * MIN),
                               lambda: m.rrlog("rr_20261219-110200_C.rrlog", finir=False, age_s=60)])
j1 = un_resultat(s, 1)
envoyes = [x for x in s.recus if x["methode"] == "POST" and x["chemin"] == ROUTE]
detail_attendu = "envoy\u00e9s 1, sans joueur 1, refus\u00e9s 0, \u00e9checs 0, en cours 1"
ok = (r.rc == 0 and len(envoyes) == 1 and j1 == {"statut": "fait", "detail": detail_attendu, "version": INSTALLEE}
      and m.marqueurs() == ["rr_20261219-110000_A.rrlog.envoye", "rr_20261219-110100_B.rrlog.sansjoueur"]
      and [l for l in m.lignes_ordres() if l.startswith("ordre ")] == ["ordre ordre-1 rrlog : fait"])
ajoute("ordres : rrlog, un .rrlog posé pendant l'attente part (C4)", "l'ordre rrlog lance la même passe d'envoi : le .rrlog fini posé pendant l'attente part (un seul envoi), son marqueur est posé, le sans-joueur et l'en-cours ne partent pas ; le POST rend « fait » et le détail « envoyés 1, sans joueur 1, refusés 0, échecs 0, en cours 1 »",
       f"rc {r.rc} ; envois {len(envoyes)} ; résultat {j1} ; marqueurs {m.marqueurs()}", ok)
s.arreter()

# ---- rrlog : le detail des refus et des echecs
cas = []
for nom_c, statut, attendu_d in (("refusés (422)", 422, "envoy\u00e9s 0, sans joueur 0, refus\u00e9s 1, \u00e9checs 0, en cours 0"), ("échecs (500)", 500, "envoy\u00e9s 0, sans joueur 0, refus\u00e9s 0, \u00e9checs 1, en cours 0")):
    s = serveur()
    s.poser_ordres({"retard": 1.0, "ordres": [ordre(1, "rrlog")]}, {"statut": 404})
    m = Monde(s)
    m.appel_recent()
    r = passe_avec_fichiers(m, s, [lambda: m.rrlog("rr_20261219-110000_A.rrlog", age_s=5 * MIN)], avant=lambda: s.regler(statut=statut))
    j1 = un_resultat(s, 1)
    cas.append((nom_c, r.rc == 0 and j1 and j1["statut"] == "fait" and j1["detail"] == attendu_d, f"{j1}"))
    s.arreter()
ajoute("ordres : rrlog, le détail des refus et des échecs", "la Ready Room refuse le fichier (422) : « refusés 1 » ; elle répond 500 : « échecs 1 » ; le statut rendu est « fait » (la passe est faite) dans les deux cas",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- deux rrlog de suite : chacun rendu par son POST avant le suivant ; la seconde passe ne trouve que ce qui est arrive entre-temps
s = serveur()
s.poser_ordres({"retard": 1.0, "ordres": [ordre(1, "rrlog"), ordre(2, "rrlog")]}, {"statut": 404})
s.regler_ordres_post(retard=1.0)
m = Monde(s)
m.appel_recent()


def apres_premier_resultat():
    attendre(lambda: any(r_["chemin"] == ROUTE_ORDRES + "/ordre-1" for r_ in s.recus), 30)
    m.rrlog("rr_20261219-110100_B.rrlog", age_s=4 * MIN)


p = m.lancer_async()
attendre(lambda: gets(s), 40)
m.rrlog("rr_20261219-110000_A.rrlog", age_s=5 * MIN)
attendre(lambda: any(r_["chemin"] == ROUTE_ORDRES + "/ordre-1" for r_ in s.recus), 30)
m.rrlog("rr_20261219-110100_B.rrlog", age_s=4 * MIN)         # arrive PENDANT le POST du premier resultat (retarde d'une seconde)
r = m.finir_async(p)
sequence = [(x["methode"], x["chemin"].split("?")[0]) for x in s.recus]
ok = (r.rc == 0 and sequence == [("GET", ROUTE_ORDRES), ("POST", ROUTE), ("POST", ROUTE_ORDRES + "/ordre-1"), ("POST", ROUTE), ("POST", ROUTE_ORDRES + "/ordre-2"), ("GET", ROUTE_ORDRES)]
      and un_resultat(s, 1)["detail"].startswith("envoy\u00e9s 1,") and un_resultat(s, 2)["detail"].startswith("envoy\u00e9s 1,"))
ajoute("ordres : deux rrlog de suite, chacun rendu avant le suivant", "deux ordres rrlog dans la même réponse : passe, POST du résultat 1, passe, POST du résultat 2, puis le rappel ; la seconde passe ne trouve que le fichier arrivé pendant le POST du premier résultat",
       f"rc {r.rc} ; séquence {sequence} ; détails {un_resultat(s, 1) and un_resultat(s, 1)['detail']} / {un_resultat(s, 2) and un_resultat(s, 2)['detail']}", ok)
s.arreter()

# ---- agent-version : la version et l'etat connu
cas = []
for nom_c, etat_v, attendu_d in (("état connu : disponible", "disponible", "disponible"), ("état connu : échec", "echec", "echec"), ("état inconnu (aucun etat.json)", None, "inconnu")):
    s = serveur()
    s.poser_ordres({"ordres": [ordre(1, "agent-version")]}, {"statut": 404})
    s.regler_version(json=reponse_version(None, None))
    m = Monde(s)
    if etat_v is not None:
        m.appel_recent(etat_v)
    else:
        # sans etat.json : la passe n'appelle pas la version (un etat.json n'est pas cree par la lecture) ; maj.json present
        m.ecrire_config(ordres=True, maj_mode="prevenir")
        shutil.rmtree(os.path.join(m.paquet, "maj"), ignore_errors=True)
        os.makedirs(os.path.join(m.paquet, "maj"), exist_ok=True)
        os.rename(os.path.join(m.dir_envoi, "readyroom_maj.ps1"), os.path.join(m.dir_envoi, "readyroom_maj.ps1.absent"))
    r = m.lancer()
    j1 = un_resultat(s, 1)
    versions_gets = s.requetes("GET", "/api/agent/version")
    cas.append((nom_c, r.rc == 0 and j1 == {"statut": "fait", "detail": attendu_d, "version": INSTALLEE} and not versions_gets, f"{j1} ; appels de la version {len(versions_gets)}"))
    s.arreter()
ajoute("ordres : agent-version (C4)", "l'ordre agent-version ne fait rien d'autre que répondre : « fait », la version installée (maj.json) dans « version », l'état de la mise à jour connu (maj\\etat.json) dans le détail, ou « inconnu » ; aucun appel de la version",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- un type inconnu : refuse
cas = []
s = serveur()
s.poser_ordres({"ordres": [ordre(1, "zzz-inconnu"), {"id": "ordre-2", "emis": "x"}, ordre(3, 5), ordre(4, "RRLOG"), ordre(5, "agent-version ")]}, {"statut": 404})
m = Monde(s)
m.appel_recent()
r = m.lancer()
attendus = {i: {"statut": "refuse", "detail": "ordre inconnu de cette version", "version": INSTALLEE} for i in (1, 2, 3, 4, 5)}
obtenus = {i: un_resultat(s, i) for i in (1, 2, 3, 4, 5)}
ajoute("ordres : un type inconnu est refusé (C4)", "un type inconnu, absent, hors type, de casse différente ou avec une espace : « refuse », détail « ordre inconnu de cette version » ; rien n'est exécuté (aucune passe de plus)",
       f"rc {r.rc} ; résultats {obtenus} ; passes au journal : {sum(1 for x in m.lignes_journal() if x[3] == 'passe : debut')}",
       r.rc == 0 and obtenus == attendus and sum(1 for x in m.lignes_journal() if x[3] == "passe : debut") == 1)
s.arreter()

# ---- agent-maj : l'appel de la version est fait hors de l'heure ; le detail est l'etat apres l'appel ; rien n'est installe sans la designation, le SHA-256 et la case
cas = []
for nom_c, mj, reglage, attendu_d in (("rien désigné : a-jour", reponse_version(None, None), {}, "a-jour"),
                                      ("une version plus récente, en mode prévenir : disponible, rien d'installé", reponse_version(NOUVELLE, "a" * 64, "automatique", True), {}, "disponible")):
    s = serveur()
    s.poser_ordres({"ordres": [ordre(1, "agent-maj")]}, {"statut": 404})
    s.regler_version(json=mj)
    m = Monde(s, cfg=reglage)
    m.appel_recent()
    avant = instantane(m.paquet, sauf=("maj", "envoi/readyroom_envoi.log", "envoi/readyroom_envoi.verrou"))
    r = m.lancer()
    j1 = un_resultat(s, 1)
    apres = instantane(m.paquet, sauf=("maj", "envoi/readyroom_envoi.log", "envoi/readyroom_envoi.verrou"))
    ok = (r.rc == 0 and j1 == {"statut": "fait", "detail": attendu_d, "version": INSTALLEE} and len(s.requetes("GET", "/api/agent/version")) == 1 and avant == apres
          and len(gets(s)) == 2)
    cas.append((nom_c, ok, f"{j1} ; appels de la version {len(s.requetes('GET', '/api/agent/version'))} ; paquet intact : {avant == apres} ; GET du canal {len(gets(s))}"))
    s.arreter()
ajoute("ordres : agent-maj, l'appel tout de suite, hors de l'heure (C4)", "la passe elle-même n'appelle pas la version (un appel date de moins d'une heure) ; l'ordre agent-maj la fait aussitôt (un GET de la version) : « fait », le détail est l'état après l'appel (a-jour, disponible) ; sans pilotage ni mode automatique, rien n'est installé (le paquet est intact) ; le canal reste ouvert",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- agent-maj : installee ferme le canal ; le module neuf arrive en place
s = serveur()
rel = Release(NOUVELLE, s.port)
s.servir(rel.chemin, rel.zip)
s.regler_version(json=reponse_version(NOUVELLE, rel.sha, "automatique"))
s.poser_ordres({"ordres": [ordre(1, "agent-maj"), ordre(2, "agent-version")]}, {"ordres": [ordre(3, "agent-version")]})
m = Monde(s, cfg={"maj_mode": "automatique"})
m.appel_recent()
r = m.lancer()
j1 = un_resultat(s, 1)
e = m.etat()
ordres_apres = lire(os.path.join(m.dir_envoi, "readyroom_ordres.ps1"))
fin = m.lignes_ordres()
ok = (r.rc == 0 and j1 == {"statut": "fait", "detail": "installee", "version": NOUVELLE} and un_resultat(s, 2) == {"statut": "refuse", "detail": "canal ferme", "version": NOUVELLE} and un_resultat(s, 3) is None and len(gets(s)) == 1
      and e and e["etat"] == "installee" and m.installee() == NOUVELLE and ordres_apres == rel.fichiers["envoi/readyroom_ordres.ps1"]
      and any(l.startswith("canal ferme : 3 appels, 1 ordres (mise a jour installee)") for l in fin))
ajoute("ordres : agent-maj, « installee » ferme le canal (C4)", "la Ready Room désigne la version du dépôt (SHA-256 juste, mode automatique) : l'ordre agent-maj installe, rend « fait » avec « installee » et la version neuve ; le canal se ferme après ce POST (pas de nouveau GET, l'ordre suivant de la même réponse n'est pas exécuté : il reçoit son POST « refuse », « canal ferme » ; pas de nouveau GET) ; readyroom_ordres.ps1 du paquet est celui de la release",
       f"rc {r.rc} ; résultat {j1} ; GET du canal {len(gets(s))} ; ordres suivants rendus {[un_resultat(s, 2), un_resultat(s, 3)]} ; état {e and e['etat']} ; installée {m.installee()} ; module de la release en place : {ordres_apres == rel.fichiers['envoi/readyroom_ordres.ps1']} ; lignes {fin[-3:]}", ok)
s.arreter()

# ---- agent-maj : la mise a jour indisponible (module absent) : echec, le type d'erreur ne fuit pas
s = serveur()
s.poser_ordres({"ordres": [ordre(1, "agent-maj")]}, {"statut": 404})
m = Monde(s, avec_maj=False)
r = m.lancer()
j1 = un_resultat(s, 1)
ajoute("ordres : agent-maj sans le module de la mise à jour", "le module de la mise à jour absent : l'ordre agent-maj rend « echec », détail « mise a jour indisponible » ; la passe finit (code 0)",
       f"rc {r.rc} ; résultat {j1}", r.rc == 0 and j1 == {"statut": "echec", "detail": "mise a jour indisponible", "version": INSTALLEE})
s.arreter()


# ================================================================== l'etat du serveur (1.8.0) ne change rien aux ordres (A3, E2)
def monde_etat(etat_v, reponse_etat=None):
    s_ = serveur()
    s_.poser_ordres({"retard": 0.5, "ordres": [ordre(1, "agent-version"), ordre(2, "rrlog")]}, {"statut": 404})
    if reponse_etat:
        s_.regler_etats(**reponse_etat)
    m_ = Monde(s_, cfg={"etat": etat_v})
    m_.appel_recent()
    r_ = m_.lancer()
    return s_, m_, r_


s0, m0, r0 = monde_etat(False)
cas = []
for nom_c, rep_e, entete in (("état accepté", None, "etat-1"), ("route absente (404)", {"statut": 404}, None), ("état refusé (500)", {"statut": 500}, None)):
    s, m, r = monde_etat(True, rep_e)
    ferme = [l for l in m.lignes_ordres() if l.startswith("canal ferme")]
    ferme0 = [l for l in m0.lignes_ordres() if l.startswith("canal ferme")]
    ent = [g["entetes"].get("X-RR-Agent-Etat") for g in gets(s)]
    ok = (r.rc == 0 == r0.rc and s.resultats() == s0.resultats() and m.lignes_ordres() == m0.lignes_ordres() and ferme == ferme0 and ent and set(ent) == {entete}
          and all(g["entetes"].get("X-RR-Agent-Ordres") == "rrlog,agent-maj,agent-version,diagnostic" for g in gets(s)) and not [p_ for p_ in posts_ordres(s) if "X-RR-Agent-Etat" in p_["entetes"]])
    cas.append((nom_c, ok, f"résultats égaux {s.resultats() == s0.resultats()} ; lignes {m.lignes_ordres()} ; en-têtes {ent}"))
    s.arreter()
ajoute("ordres : la case de l'état ne change rien au canal (1.8.0, A3)", "case de l'état cochée (accepté, 404, 500), mêmes résultats et mêmes lignes « ordres » (le compte d'appels ne porte pas les POST d'état) que case décochée ; seul le GET gagne X-RR-Agent-Etat quand l'état est retenu ; les POST de résultats ne changent pas",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas) and not [g for g in gets(s0) if "X-RR-Agent-Etat" in g["entetes"]])
s0.arreter()

# ================================================================== les limites d'une reponse (C3)
# ---- dix ordres dans une reponse, puis un onzieme ignore
s = serveur()
s.poser_ordres({"ordres": [ordre(i) for i in range(1, 12)]}, {"statut": 404})
m = Monde(s)
m.appel_recent()
r = m.lancer()
ids = [idr for (idr, j) in s.resultats()]
j11 = un_resultat(s, 11)
ok = (r.rc == 0 and ids == ["ordre-%d" % i for i in range(1, 12)] and all(un_resultat(s, i)["statut"] == "fait" for i in range(1, 11))
      and j11 == {"statut": "refuse", "detail": "au-dela de dix ordres", "version": INSTALLEE} and sum(1 for l in m.lignes_ordres() if l.startswith("plus de 10 ordres")) == 1
      and any(l.startswith("canal ferme : 13 appels, 10 ordres") for l in m.lignes_ordres()))
ajoute("ordres : dix ordres au plus par réponse (C3)", "une réponse de onze ordres : les dix premiers sont traités, un à un dans l'ordre reçu, chacun rendu par son POST ; le onzième n'est pas exécuté : il reçoit son POST « refuse », « au-dela de dix ordres » (une ligne au journal) ; puis le rappel",
       f"rc {r.rc} ; résultats rendus {ids} ; lignes {[l for l in m.lignes_ordres() if l.startswith('plus de') or l.startswith('canal ferme')]}", ok)
s.arreter()

# ---- un id hors forme est ignore (une ligne), les autres ordres sont traites
cas = []
for nom_c, liste, attendus_ids, nb_ignores in (
        ("des id hors forme", [{"id": "a/b", "type": "agent-version"}, {"id": "x" * 65, "type": "agent-version"}, {"id": "", "type": "agent-version"}, {"id": "caf\u00e9", "type": "agent-version"},
                               {"id": 5, "type": "agent-version"}, {"type": "agent-version"}, {"id": "a b", "type": "agent-version"}, {"id": "a\nb", "type": "agent-version"},
                               {"id": "x" * 64, "type": "agent-version"}, ordre(9)], ["x" * 64, "ordre-9"], 8),
        ("des éléments qui ne sont pas des objets", ["texte", 5, None, [1], ordre(9)], ["ordre-9"], 4)):
    s = serveur()
    s.poser_ordres({"ordres": liste}, {"statut": 404})
    m = Monde(s)
    m.appel_recent()
    r = m.lancer()
    ids = [idr for (idr, j) in s.resultats()]
    ign = [l for l in m.lignes_ordres() if l.startswith("ordre ignore")]
    cas.append((nom_c, r.rc == 0 and ids == attendus_ids and len(ign) == nb_ignores, f"rc {r.rc} ; résultats rendus {[i[:12] for i in ids]} ; lignes « ignoré » {len(ign)}"))
    s.arreter()
ajoute("ordres : un identifiant hors forme est ignoré (C3)", "un id qui n'est pas de la forme \\A[A-Za-z0-9-]{1,64}\\z (barre, espace, saut de ligne, accent, 65 caractères, vide, absent, nombre) ou un élément qui n'est pas un objet : ignoré, une ligne par élément, aucun POST ; les ordres sains de la même réponse sont traités (un id de 64 caractères aussi)",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- un corps de 65 Kio : hors forme (comme un 5xx) ; 64 Kio pile : accepte
def corps_de(n_octets):
    base = json.dumps({"ordres": [ordre(1)], "bourrage": ""}).encode("utf-8")
    pad = n_octets - len(base)
    assert pad >= 0
    return json.dumps({"ordres": [ordre(1)], "bourrage": "x" * pad}).encode("utf-8")


cas = []
for nom_c, rep, attendu_traite in (("65 Kio + 1 octet", {"brut": corps_de(65537)}, False), ("65 Kio annoncés, corps court", {"brut": corps_de(300), "annonce": 70000}, False),
                                   ("64 Kio pile", {"brut": corps_de(65536)}, True)):
    s = serveur()
    s.poser_ordres(rep, {"statut": 404})
    m = Monde(s)
    m.appel_recent()
    r = m.lancer()
    traite = un_resultat(s, 1) is not None
    hors_forme = any("hors forme" in l for l in m.lignes_ordres())
    ecarts = ecarts_gets(s)
    ok = r.rc == 0 and traite == attendu_traite and (hors_forme != attendu_traite) and len(rep["brut"]) == (65536 if "pile" in nom_c else len(rep["brut"]))
    if not attendu_traite:
        ok = ok and ecarts and ecarts[0] >= ECHELLE["RepliS"] - 0.3       # comme un 5xx : 20 s (ici 2 s) depuis le debut de l'appel, puis rappel
    cas.append((nom_c, ok, f"traité {traite} ; hors forme dit {hors_forme} ; écarts entre les GET {ecarts}"))
    s.arreter()
ajoute("ordres : un corps de plus de 64 Kio est hors forme (C3)", "un corps de 65 537 octets, ou annoncé à 70 000 octets : hors forme, rien n'est exécuté, une ligne, rappel après le repli (comme un 5xx) ; un corps de 65 536 octets pile : accepté, son ordre est exécuté",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ================================================================== les reponses (C3)
# ---- 204 rapide : le repli, pas plus d'un appel par 20 s (ici 2 s) ; aucun appel ne commence apres la limite (265 s, ici 7 s) : la meme passe, deux portes
s = serveur()
m = Monde(s)
m.appel_recent()
r = m.lancer()
t_ = departs(s)
ec = ecarts_gets(s)
ok = (r.rc == 0 and len(t_) >= 3 and all(e_ >= ECHELLE["RepliS"] - 0.3 for e_ in ec) and all(e_ <= ECHELLE["RepliS"] + 1.2 for e_ in ec)
      and any(l.startswith("canal ferme") and "(duree)" in l for l in m.lignes_ordres()))
ajoute("ordres : un 204 rapide, le repli (C3)", "le 204 revient en moins de 5 s (ici 1 s) : la Ready Room ne tient pas l'attente, l'agent n'appelle pas avant 20 s (ici 2 s) depuis le début de l'appel précédent ; jamais plus d'un appel par 20 s",
       f"rc {r.rc} ; {len(t_)} GET ; écarts entre les départs {ec} ; lignes {m.lignes_ordres()[-1:]}", ok)
premier = t_[0] if t_ else 0
ok = (r.rc == 0 and t_ and max(t_) - premier <= DERNIER and r.duree <= ECHELLE["FinS"] + 6
      and sum(1 for l in m.lignes_ordres() if l.startswith("canal ferme")) == 1 and m.lignes_ordres()[-1].endswith("(duree)"))
ajoute("ordres : aucun appel ne commence après la limite (C2)", "le canal s'ouvre au premier appel et se ferme quand le prochain appel ne pourrait plus commencer avant 265 s (ici 7 s depuis le départ du passage) : aucun GET plus tard, une seule ligne de fermeture (« duree »), la passe finit (code 0)",
       f"rc {r.rc} ; {len(t_)} GET ; départs depuis le premier {[round(x - premier, 2) for x in t_]} (limite {DERNIER} s depuis le départ) ; durée {r.duree:.1f} s ; dernière ligne {m.lignes_ordres()[-1:]}", ok)
s.arreter()

# ---- 204 lent : rappel aussitot
s = serveur()
s.regler_ordres(statut=204, retard=1.3)
m = Monde(s, constantes={"RepliS": 5, "FinS": 9, "ReseauFinS": 10})
m.appel_recent()
r = m.lancer()
ec = ecarts_gets(s)
ok = r.rc == 0 and len(ec) >= 2 and all(1.2 <= e_ <= 2.4 for e_ in ec)
ajoute("ordres : un 204 lent, rappel aussitôt (C3)", "le 204 vient après l'attente (plus de 5 s, ici 1,3 s pour 1 s) : l'agent rappelle aussitôt, sans attendre le repli (ici 5 s)",
       f"rc {r.rc} ; écarts entre les départs {ec} (attendu environ 1,3 s)", ok)
s.arreter()

# ---- 404, 401, 403 : le canal se ferme, une ligne
cas = []
for code, texte in ((404, "canal absent de cette Ready Room"), (401, "jeton refuse"), (403, "canal refuse")):
    s = serveur()
    s.regler_ordres(statut=code)
    m = Monde(s)
    m.appel_recent()
    r = m.lancer()
    lo = m.lignes_ordres()
    ok = (r.rc == 0 and len(gets(s)) == 1 and any(texte in l and str(code) in l for l in lo) and any(l.startswith("canal ferme : 1 appels, 0 ordres") for l in lo)
          and r.duree < 20 and not [x for x in m.lignes_journal() if x[2] == "-" and "erreur" in x[3]])
    cas.append((str(code), ok, f"{len(gets(s))} GET ; lignes {lo}"))
    s.arreter()
ajoute("ordres : 404, 401, 403 ferment le canal (C3)", "chacune de ces réponses ferme le canal pour ce passage (un seul appel), avec sa ligne (« canal absent de cette Ready Room », « jeton refuse », « canal refuse ») ; la passe finit tout de suite, code 0",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- 500, autre code, redirection, aucune reponse, JSON hors forme : 20 s (ici 2 s) depuis le debut de l'appel, puis rappel
cas = []
for nom_c, reg, pat in (("500", {"statut": 500}, "reponse 500"), ("503", {"statut": 503}, "reponse 503"), ("201 (autre code)", {"statut": 201, "brut": b"{}"}, "reponse 201"),
                        ("redirection 302", {"statut": 302, "location": "http://127.0.0.1:1/ailleurs"}, "reponse 302"), ("connexion coupée", {"coupe": True}, "aucune reponse ("),
                        ("JSON invalide", {"brut": b"pas du json"}, "reponse 200 hors forme"), ("sans la clé ordres", {"brut": b'{"autre": []}'}, "reponse 200 hors forme"),
                        ("ordres n'est pas un tableau", {"brut": b'{"ordres": {"id": "x"}}'}, "reponse 200 hors forme"), ("corps vide", {"brut": b""}, "reponse 200 hors forme"),
                        ("liste au sommet", {"brut": b'[{"id": "ordre-1", "type": "rrlog"}]'}, "reponse 200 hors forme")):
    s = serveur()
    s.regler_ordres(**reg)
    m = Monde(s, constantes={"FinS": 7, "ReseauFinS": 8})
    m.appel_recent()
    r = m.lancer()
    ec = ecarts_gets(s)
    lo = m.lignes_ordres()
    ok = (r.rc == 0 and len(ec) >= 1 and all(ECHELLE["RepliS"] - 0.3 <= e_ <= ECHELLE["RepliS"] + 1.2 for e_ in ec) and any(pat in l for l in lo) and not s.resultats()
          and not [x for x in s.recus if x["chemin"].startswith("/ailleurs")] and any(l.startswith("canal ferme") and "(duree)" in l for l in lo))
    cas.append((nom_c, ok, f"écarts {ec} ; lignes {lo[:3]}"))
    s.arreter()
ajoute("ordres : 5xx, autre code, redirection, aucune réponse, corps hors forme : le repli (C3)", "sur chacune : une ligne, l'agent attend que 20 s (ici 2 s) se soient écoulées depuis le début de l'appel, puis rappelle ; la redirection n'est pas suivie ; aucun ordre n'est exécuté ; le canal se ferme à la durée",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- un delai : le serveur ne repond pas, le delai du GET tient ; un corps lent : le delai tient aussi
cas = []
for nom_c, reg in (("aucune réponse, jamais", {"retard": 6.0}), ("en-têtes tout de suite, corps lent", {"ordres": [ordre(1)], "corps_lent": 6.0})):
    s = serveur()
    s.regler_ordres(**reg)
    m = Monde(s, constantes={"FinS": 10, "ReseauFinS": 11, "DelaiGetS": 2, "RepliS": 1})
    m.appel_recent()
    r = m.lancer()
    ec = ecarts_gets(s)
    lo = m.lignes_ordres()
    ok = (r.rc == 0 and len(ec) >= 2 and all(1.8 <= e_ <= 3.6 for e_ in ec[:2]) and not s.resultats() and (any("aucune reponse (" in l for l in lo) or any("hors forme" in l for l in lo)))
    cas.append((nom_c, ok, f"écarts {ec} (délai 2 s, repli 1 s : un appel de 2 s, puis le rappel tout de suite) ; lignes {lo[:3]}"))
    s.arreter()
ajoute("ordres : le délai du GET tient, corps compris (C3)", "un serveur qui ne répond jamais, ou qui envoie les en-têtes et traîne sur le corps : l'appel se termine au délai (35 s, ici 2 s), jamais plus tard, une ligne, puis le rappel sans autre attente (le repli est déjà écoulé)",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- l'en-tete et l'adresse des deux appels (C3, C5)
s = serveur()
s.poser_ordres({"ordres": [ordre(1)]}, {"statut": 404})
m = Monde(s, cfg={"maj_mode": "automatique", "maj_pilotage": True})
m.appel_recent()
r = m.lancer()
g = gets(s)[0]
h = g["entetes"]
po = posts_ordres(s)[0]
hp = po["entetes"]
corps_po = po["json"]
ok = (r.rc == 0 and g["chemin"] == ROUTE_ORDRES + "?attente=25" and g["methode"] == "GET" and h.get("Authorization") == "Bearer " + JETON and h.get("X-RR-Agent-Version") == INSTALLEE
      and h.get("X-RR-Agent-Mode") == "automatique" and h.get("X-RR-Agent-Pilotage") == "1" and h.get("X-RR-Agent-Ordres") == "rrlog,agent-maj,agent-version,diagnostic"
      and h.get("X-RR-Agent-Pilotage-Serveur") == "0" and not any(k.lower() == "expect" for k in h)
      and po["chemin"] == ROUTE_ORDRES + "/ordre-1" and hp.get("Authorization") == "Bearer " + JETON and hp.get("Content-Type", "").startswith("application/json")
      and not any(k.lower() == "expect" for k in hp) and set(corps_po) == {"statut", "detail", "version"} and corps_po["version"] == INSTALLEE and len(corps_po["detail"]) <= 200)
ajoute("ordres : les deux appels (C3, C5)", "GET <adresse dont rrlog devient ordres>?attente=25 avec Authorization: Bearer, X-RR-Agent-Version (maj.json), X-RR-Agent-Mode, X-RR-Agent-Pilotage (1 ou 0), X-RR-Agent-Pilotage-Serveur (0 : clé absente) et X-RR-Agent-Ordres: rrlog,agent-maj,agent-version,diagnostic, sans Expect ; POST <même adresse>/<id> avec Authorization, JSON de trois clés exactement (statut, detail, version), détail de 200 caractères au plus",
       f"GET {g['chemin']} ; en-têtes {[k + '=' + str(v) for k, v in h.items() if k.startswith('X-RR')]} ; POST {po['chemin']} {corps_po}", ok)
s.arreter()

# ---- le POST : 200, 201 et 404 sont la suite ; autre chose : une ligne, pas de nouvel essai
cas = []
for nom_c, statut_p, ligne in (("200", 200, None), ("201", 201, None), ("404", 404, None), ("500", 500, "reponse 500, pas de nouvel essai"), ("422", 422, "reponse 422, pas de nouvel essai")):
    s = serveur()
    s.regler_ordres_post(statut=statut_p)
    s.poser_ordres({"ordres": [ordre(1), ordre(2)]}, {"statut": 404})
    m = Monde(s)
    m.appel_recent()
    r = m.lancer()
    lo = m.lignes_ordres()
    nb_post = {i: sum(1 for x in posts_ordres(s) if x["chemin"].endswith("/ordre-%d" % i)) for i in (1, 2)}
    ok = (r.rc == 0 and nb_post == {1: 1, 2: 1} and ((ligne is None and not any("pas de nouvel essai" in l for l in lo)) or (ligne is not None and sum(1 for l in lo if ligne in l) == 2)))
    cas.append((nom_c, ok, f"POST par ordre {nb_post} ; lignes {[l for l in lo if 'essai' in l]}"))
    s.arreter()
s = serveur()
s.regler_ordres_post(coupe=True)
s.poser_ordres({"ordres": [ordre(1)]}, {"statut": 404})
m = Monde(s)
m.appel_recent()
r = m.lancer()
lo = m.lignes_ordres()
cas.append(("POST sans réponse", r.rc == 0 and sum(1 for x in posts_ordres(s)) == 1 and any("aucune reponse (" in l and "pas de nouvel essai" in l for l in lo), f"{lo}"))
s.arreter()
ajoute("ordres : le POST du résultat (C5)", "200, 201 et 404 : la suite ; toute autre réponse, ou aucune : une ligne (code, ou « aucune reponse (type) »), un seul essai par ordre, les ordres suivants sont traités quand même",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ================================================================== la duree (C2)
# ---- un passage deja long (la passe depasse la limite) n'ouvre rien
s = serveur()
m = Monde(s, constantes={"FinS": 4, "ReseauFinS": 5})
m.appel_recent()
m.rrlog("rr_20261219-110000_A.rrlog", age_s=5 * MIN)
s.regler(retard=3.6)          # la Ready Room met plus de 3 s a recevoir le .rrlog : la passe depasse la limite (ici 3 s)
r = m.lancer()
lo = m.lignes_ordres()
ok = r.rc == 0 and not gets(s) and not s.resultats() and len(lo) == 1 and lo[0].startswith("canal non ouvert") and r.duree >= 3.0
ajoute("ordres : un passage déjà long n'ouvre rien (C2)", "une passe qui a déjà dépassé 265 s (ici 3 s : l'envoi d'un .rrlog traîne) : aucun appel au canal, une ligne « canal non ouvert », la passe finit comme en 1.6.0 (code 0)",
       f"rc {r.rc} ; durée {r.duree:.1f} s ; GET du canal {len(gets(s))} ; lignes {lo}", ok)
s.arreter()

# ---- une reponse qui arrive apres la fin du canal (270 s, ici 8 s) : ses ordres ne demarrent pas, une ligne
s = serveur()
s.poser_ordres({"retard": ECHELLE["FinS"] + 1.0, "ordres": [ordre(1), ordre(2, "type-inconnu")]})
m = Monde(s, constantes={"DelaiGetS": 14, "ReseauFinS": 20, "PostFinS": 25})
m.appel_recent()
r = m.lancer()
lo = m.lignes_ordres()
res_ = s.resultats()
ok = (r.rc == 0 and [i_ for (i_, j_) in res_] == ["ordre-2"] and res_[0][1]["statut"] == "refuse" and res_[0][1]["detail"] == "canal ferme" and m.gardes() == [("ordre-1", "agent-version")]
      and any(l.startswith("ordres non traites") for l in lo) and len(gets(s)) == 1 and lo[-1].endswith("(duree)"))
ajoute("ordres : le canal se ferme à la limite, même sur une réponse tardive (C2)", "un GET qui n'obtient sa réponse (deux ordres) qu'après 270 s (ici 8 s) : aucun de ces ordres ne démarre (une ligne le dit) : agent-version est gardé sans POST (1.11.0), un type qui ne se garde pas reçoit « refuse », « canal ferme » ; pas de nouvel appel, fermeture « duree »",
       f"rc {r.rc} ; résultats {s.resultats()} ; GET {len(gets(s))} ; lignes {lo}", ok)
s.arreter()

# ================================================================== chaque ordre est borne, rien de reseau apres 290 s (X1, X2)
# les durees sont ramenees a quelques secondes (ECHELLE) ; les vraies valeurs (200, 225, 150, 285, 290, 20, 3) sont lues dans le module par la porte « les valeurs réelles »
# ---- X1 : rrlog et agent-maj ne sont pas lances apres leur limite (200 s et 150 s ; ici 4 s et 3 s)
s = serveur()
s.poser_ordres({"retard": ECHELLE["RrlogMaxS"] + 0.6, "ordres": [ordre(1, "rrlog"), ordre(2, "agent-version"), ordre(3, "agent-maj")]}, {"statut": 404})
s.regler_version(json=reponse_version(None, None))
m = Monde(s, constantes={"DelaiGetS": 7, "ReseauFinS": 12})
m.appel_recent()
r = passe_avec_fichiers(m, s, [lambda: m.rrlog("rr_20261219-110000_A.rrlog", age_s=5 * MIN)])
avant_ = (s.resultats(), m.gardes(), len(s.requetes("GET", "/api/agent/version")), m.marqueurs(), sum(1 for x in m.lignes_journal() if x[3] == "passe : debut"))
lo1 = m.lignes_ordres()
s.poser_ordres({"statut": 404})
r2 = m.lancer()
r3 = m.lancer()
ok = (r.rc == 0 and r2.rc == 0 and r3.rc == 0 and [i_ for i_, j_ in avant_[0]] == ["ordre-2"] and avant_[1] == [("ordre-1", "rrlog"), ("ordre-3", "agent-maj")] and avant_[2] == 0
      and avant_[3] == [] and avant_[4] == 1 and "ordre ordre-1 rrlog : garde pour le passage suivant" in lo1 and "ordre ordre-3 agent-maj : garde pour le passage suivant" in lo1
      and [i_ for i_, j_ in s.resultats()] == ["ordre-2", "ordre-1", "ordre-3"] and un_resultat(s, 1)["statut"] == "fait" and un_resultat(s, 3) == {"statut": "fait", "detail": "a-jour", "version": INSTALLEE}
      and len(s.requetes("GET", "/api/agent/version")) == 2 and m.gardes() is None and "ordre ordre-1 rrlog : fait" in m.lignes_ordres())
ajoute("ordres : rrlog et agent-maj reçus trop tard sont gardés, puis joués une fois (T1, T4, T9)", "rrlog reçu après 200 s (ici 4 s) et agent-maj après 150 s (ici 3 s) : aucun POST, rien n'est exécuté, les deux sont dans readyroom_envoi.ordres ; agent-version est rendu ; au passage suivant chacun est joué et rendu une fois, avant le premier GET ; un passage de plus n'en rejoue aucun",
       f"avant {avant_[1]} ; résultats {s.resultats()} ; appels de la version {len(s.requetes('GET', '/api/agent/version'))} ; fichier {m.gardes()}", ok)
s.arreter()

# ---- X1 : un rrlog lance vers 190 s (ici 3 s) avec un serveur lent : aucun envoi ne commence apres 225 s (ici 5 s), le delai de l'envoi est ramene a 285 s (ici 9 s), le passage rend la main avant 300 s
s = serveur()
s.regler(retard=40)          # la Ready Room met plus d'une minute a recevoir un .rrlog
s.poser_ordres({"retard": 3.0, "ordres": [ordre(1, "rrlog")]}, {"statut": 404})
m = Monde(s, constantes={"DelaiGetS": 5, "RrlogMaxS": 8, "RrlogEnvoiS": 7, "ReseauFinS": 13, "PostFinS": 17})
m.appel_recent()
r = passe_avec_fichiers(m, s, [lambda: m.rrlog("rr_20261219-110000_A.rrlog", age_s=5 * MIN), lambda: m.rrlog("rr_20261219-110100_B.rrlog", age_s=4 * MIN)])
j1 = un_resultat(s, 1)
envois = [x for x in s.recus if x["methode"] == "POST" and x["chemin"] == ROUTE]
lj = [x[3] for x in m.lignes_journal()]
ok = (r.rc == 0 and j1 and j1["statut"] == "fait" and j1["detail"].endswith(", borne atteinte") and "\u00e9checs 1" in j1["detail"] and len(envois) == 1
      and lj.count("borne atteinte : plus aucun envoi ne commence") == 1 and r.duree <= 13 + ECHELLE["DelaiPostS"] + 3.5 and m.marqueurs() == [])
ajoute("ordres : un rrlog tardif sur un serveur lent rend la main à temps (X1)", "un ordre rrlog lancé vers 190 s (ici 3 s après l'ouverture) sur un serveur qui ne répond pas en 60 s : le délai de l'envoi est ramené au temps restant jusqu'à 285 s (ici 13 s), aucun autre envoi ne commence après 225 s (ici 7 s) (la ligne « borne atteinte : plus aucun envoi ne commence »), le détail dit « borne atteinte », le POST du résultat part, et le passage rend la main bien avant 300 s",
       f"rc {r.rc} ; résultat {j1} ; envois commencés {len(envois)} ; durée {r.duree:.1f} s (limite {13 + ECHELLE['DelaiPostS'] + 3.5}) ; marqueurs {m.marqueurs()} ; lignes {[l for l in lj if 'borne' in l]}", ok)
s.arreter()

# ---- X1 : hors du canal, rien ne change dans la passe : la borne n'existe que le temps d'un ordre rrlog (la lecture du texte)
src_ord = lire(MODULE, "r")
src_env = lire(SCRIPT, "r")
pose_env = re.findall(r"\$script:BorneCanal(?:Reseau)?S = ", src_env)
ok = (len(pose_env) == 2 and "$script:BorneCanalS = $null" in src_env and "$script:BorneCanalReseauS = $null" in src_env
      and re.search(r"try \{ Invoke-Passe -Cfg \$Cfg \}\s+finally \{\s+\$script:BorneCanalS = \$null\s+\$script:BorneCanalReseauS = \$null", src_ord) is not None
      and src_ord.count("$script:BorneCanalS = $script:OrdresRrlogEnvoiS") == 1 and src_ord.count("$script:BorneCanalReseauS = $script:OrdresReseauFinS") == 1)
ajoute("ordres : la borne du canal n'existe que le temps d'un ordre rrlog (X1)", "le script d'envoi ne pose les deux bornes du canal qu'à $null (au départ) ; le module les pose (225 s, 285 s) avant Invoke-Passe d'un ordre rrlog et les remet à $null dans un finally ; hors du canal, Invoke-Passe ne change en rien",
       f"poses dans le script d'envoi : {len(pose_env)} ; module conforme : {ok}", ok)

# ---- X2 : le GET est ramene au temps restant jusqu'a 285 s (ici 9 s) ; aucun GET si son delai serait de moins de 20 s (ici 2 s)
s = serveur()
s.regler_ordres(retard=30)       # la Ready Room ne repond jamais
m = Monde(s, constantes={"DelaiGetS": 5, "ReseauFinS": 10})
m.appel_recent()
r = m.lancer()
dp = departs(s)
lo = m.lignes_ordres()
ok = (r.rc == 0 and len(dp) == 2 and 4.0 <= dp[1] - dp[0] <= 6.5 and r.duree <= 10 + 2.5 and lo[-1].endswith("(duree)") and r.duree >= 9.0)
ajoute("ordres : le GET est ramené au temps restant jusqu'à 285 s (X2)", "le délai d'un GET est min(35 s, 285 s - départ de l'appel) : ici deux GET (le premier de 5 s, le second ramené de 5 s au temps restant jusqu'à 10 s) : le passage finit à 10 s, pas à 5 s + 5 s + le départ ; aucun GET ne commence si son délai serait de moins de 20 s (ici 2 s) : fermeture « duree », et le passage rend la main avant 300 s",
       f"rc {r.rc} ; départs {[round(x - dp[0], 2) for x in dp]} ; durée {r.duree:.1f} s (limite {10 + 2.5}) ; dernière ligne {lo[-1:]}", ok)
s.arreter()

# ---- X2 : le POST est ramene au temps restant jusqu'a 290 s (ici 10 s), et pas de POST s'il resterait moins de 3 s (ici 1 s)
s = serveur()
s.regler_ordres_post(retard=6)    # la Ready Room met 6 s a recevoir un resultat
s.poser_ordres({"retard": 7.5, "ordres": [ordre(1)]}, {"statut": 404})
m = Monde(s, constantes={"DelaiGetS": 8, "ReseauFinS": 30, "FinS": 20, "DelaiPostS": 4})
m.appel_recent()
r = m.lancer()
lo = m.lignes_ordres()
ok = (r.rc == 0 and any(l.startswith("resultat de ordre-1 : aucune reponse") for l in lo) and r.duree <= 7.5 + 3.0 + 2.5)
ajoute("ordres : le POST est ramené au temps restant jusqu'à 290 s (X2)", "un résultat à rendre quand il reste 2,5 s (ici) avant 290 s (ici 10 s) : son délai est ramené de 15 s (ici 4 s) à ce temps ; la Ready Room ne répond pas : une ligne, pas de nouvel essai, la passe rend la main à temps",
       f"rc {r.rc} ; durée {r.duree:.1f} s ; lignes {lo}", ok)
s.arreter()
s = serveur()
s.poser_ordres({"retard": 9.4, "ordres": [ordre(1)]}, {"statut": 404})
m = Monde(s, constantes={"DelaiGetS": 12, "ReseauFinS": 30, "FinS": 20})
m.appel_recent()
r = m.lancer()
lo = m.lignes_ordres()
ok = (r.rc == 0 and not s.resultats() and any(l.startswith("resultat de ordre-1 : pas envoye") for l in lo) and any(l.startswith("ordre ordre-1 agent-version : fait") for l in lo))
ajoute("ordres : pas de POST s'il resterait moins de 3 s avant 290 s (X2)", "un ordre exécuté quand il reste moins de 3 s (ici 1 s) avant 290 s (ici 10 s) : aucun POST, une ligne « pas envoye, trop tard dans ce passage »",
       f"rc {r.rc} ; résultats {s.resultats()} ; lignes {lo}", ok)
s.arreter()

# ================================================================== un ordre remis mais ecarte recoit sa reponse (X4), les plafonds (X7), la mise a jour (X5, X6)
# ---- X7 : trente ordres au plus par passage ; au-dela, « refuse »
s = serveur()
s.poser_ordres({"ordres": [ordre(i) for i in range(1, 11)]}, {"ordres": [ordre(i) for i in range(11, 21)]}, {"ordres": [ordre(i) for i in range(21, 31)]}, {"ordres": [ordre(i) for i in range(31, 35)]}, {"statut": 404})
m = Monde(s)
m.appel_recent()
r = m.lancer()
res_ = dict(s.resultats())
ok = (r.rc == 0 and len(res_) == 34 and all(res_["ordre-%d" % i]["statut"] == "fait" for i in range(1, 31))
      and all(res_["ordre-%d" % i] == {"statut": "refuse", "detail": "trop d ordres dans ce passage", "version": INSTALLEE} for i in range(31, 35))
      and any(l.startswith("canal ferme : 9 appels, 30 ordres") or ("30 ordres" in l and l.startswith("canal ferme")) for l in m.lignes_ordres()))
ajoute("ordres : trente ordres au plus par passage (X7)", "quatre réponses (dix, dix, dix, quatre ordres) : les trente premiers sont exécutés ; les suivants reçoivent « refuse », « trop d ordres dans ce passage » ; la fermeture compte trente ordres",
       f"rc {r.rc} ; {len(res_)} résultats ; statuts {[res_.get('ordre-%d' % i, {}).get('statut') for i in (1, 30, 31, 34)]} ; dernière ligne {m.lignes_ordres()[-1:]}", ok)
s.arreter()

# ---- X7 : un identifiant deja traite dans ce passage est refuse, sans etre rejoue
s = serveur()
s.poser_ordres({"ordres": [ordre(1, "rrlog")]}, {"ordres": [ordre(1, "rrlog"), ordre(2)]}, {"statut": 404})
m = Monde(s)
m.appel_recent()
r = m.lancer()
liste_ = s.resultats()
ok = (r.rc == 0 and [i_ for (i_, j_) in liste_] == ["ordre-1", "ordre-1", "ordre-2"] and liste_[0][1]["statut"] == "fait"
      and liste_[1][1] == {"statut": "refuse", "detail": "deja traite", "version": INSTALLEE} and liste_[2][1]["statut"] == "fait"
      and sum(1 for x in m.lignes_journal() if x[3] == "passe : debut") == 2)
ajoute("ordres : un identifiant déjà traité n'est pas rejoué (X7)", "le même identifiant remis dans le même passage : « refuse », « deja traite », l'ordre n'est pas exécuté une seconde fois (une seule passe d'envoi de plus) ; l'ordre suivant est traité",
       f"rc {r.rc} ; résultats {liste_} ; passes {sum(1 for x in m.lignes_journal() if x[3] == 'passe : debut')}", ok)
s.arreter()

# ---- X5 : agent-maj dit ce que l'appel a fait : un appel qui n'a rien ecrit est un echec
s = serveur()
s.poser_ordres({"ordres": [ordre(1, "agent-maj")]}, {"statut": 404})
m = Monde(s)
m.appel_recent(etat="echec")      # un etat « echec » perime : l'ancien detail ne doit pas etre rendu comme celui de l'appel
ecrire(os.path.join(m.paquet, "maj.json"), b"{")           # maj.json illisible : la mise a jour ne fait rien et n'ecrit rien
r = m.lancer()
j1 = un_resultat(s, 1)
ok = r.rc == 0 and j1 == {"statut": "echec", "detail": "appel sans effet", "version": NOUVELLE} and not s.requetes("GET", "/api/agent/version")
ajoute("ordres : agent-maj dit ce que l'appel a fait (X5)", "dernier_appel de maj\\etat.json comparé avant et après : un appel qui n'a rien écrit (ici maj.json illisible) rend « echec », « appel sans effet », jamais l'état d'avant ; sinon l'état écrit (portes agent-maj)",
       f"rc {r.rc} ; résultat {j1}", ok)
s.arreter()

# ---- X6 : une mise a jour installee dans ce passage : le canal ne s'ouvre pas
s = serveur()
rel = Release(NOUVELLE, s.port)
s.servir(rel.chemin, rel.zip)
s.regler_version(json=reponse_version(NOUVELLE, rel.sha, "automatique"))
s.poser_ordres({"ordres": [ordre(1, "agent-version")]})
m = Monde(s, cfg={"maj_mode": "automatique"})
m.rrlog("rr_20261219-110000_A.rrlog", age_s=5 * MIN)       # un .rrlog poste : la passe appelle la version aussitot et installe
r = m.lancer()
e = m.etat()
lo = m.lignes_ordres()
ok = (r.rc == 0 and e and e["etat"] == "installee" and m.installee() == NOUVELLE and not gets(s) and not s.resultats() and lo == ["canal non ouvert : mise a jour installee dans ce passage"])
ajoute("ordres : pas de canal après une mise à jour installée dans ce passage (X6)", "la passe elle-même installe une version neuve (le module du disque serait neuf, le script d'envoi en mémoire l'ancien) : le canal ne s'ouvre pas, une ligne « canal non ouvert : mise a jour installee dans ce passage », aucun appel au canal ; la mise à jour reste « installee »",
       f"rc {r.rc} ; état {e and e['etat']} ; installée {m.installee()} ; GET du canal {len(gets(s))} ; lignes {lo}", ok)
s.arreter()

# ================================================================== l'isolement (C4)
# ---- l'etat d'un monde, hors journal : ce qu'une erreur du canal ne doit jamais changer
def monde_isole(s, **kw):
    m = Monde(s, **kw)
    m.rrlog("rr_20261219-110000_A.rrlog", age_s=5 * MIN)
    m.appel_recent()
    return m


def empreinte(m):
    """Tout le monde, hors journal et verrou : les marqueurs par leur nom seul (leur date change), etat.json sans ses heures (la passe les ecrit toujours)."""
    d = m.instantane_sans_journal()
    for k in ("paquet ordres/envoi/readyroom_envoi.json", "paquet ordres/envoi/readyroom_maj.ps1", "paquet ordres/envoi/readyroom_ordres.ps1"):
        d.pop(k, None)          # la configuration (la case), le port du faux serveur et la variante du module sont ceux du cas, pas un effet de la passe
    for k in list(d):
        if k.endswith(".envoye") or k.endswith(".sansjoueur"):
            d[k] = "marqueur"
        if k.endswith("maj/etat.json"):
            e_ = json.loads(lire(os.path.join(m.monde, k), "r"))
            for h_ in ("dernier_appel", "heure"):
                e_.pop(h_, None)
            d[k] = json.dumps(e_, sort_keys=True)
    return d


s0 = serveur()
m0 = monde_isole(s0, ordres=False)
r0 = m0.lancer()
ref_marqueurs, ref_code, ref_empreinte = m0.marqueurs(), r0.rc, empreinte(m0)
s0.arreter()
cas = []
exc = module_ordres(texte=lire(MODULE, "r") + "\nfunction Invoke-Passe { param($Cfg) throw 'panne du banc' }\n")
exc_maj = module_ordres(texte=lire(MODULE, "r") + "\nfunction Invoke-MajSurPasse { param($Cfg, $Paquet, $ApresEnvoi) throw 'panne du banc' }\n")
exc_canal = module_ordres(texte=lire(MODULE, "r") + "\nfunction Get-OrdresAdresse { param($AdresseRrlog) throw 'panne du banc' }\n")
exc_requete = module_ordres(texte=lire(MODULE, "r") + "\nfunction ConvertFrom-OrdresReponse { param($Octets) throw 'panne du banc' }\n")
for nom_c, kw, ordres_posees, attendu in (
        ("exception dans l'ordre rrlog", {"module": exc}, [ordre(1, "rrlog"), ordre(2, "agent-version")], "ordre"),
        ("exception dans l'ordre agent-maj", {"module": exc_maj}, [ordre(1, "agent-maj"), ordre(2, "agent-version")], "ordre"),
        ("exception dans le canal (avant son ouverture)", {"module": exc_canal}, [], "erreur"),
        ("exception dans le canal (la lecture de la réponse)", {"module": exc_requete}, [ordre(1, "agent-version")], "canal"),
        ("module absent", {"module": False}, [], "indisponible"),
        ("module cassé (syntaxe)", {"module": b"function Invoke-Ordres { \nthis is not powershell ( ( \n"}, [], "indisponible"),
        ("module vide (Invoke-Ordres n'existe pas)", {"module": b"# rien\n"}, [], "erreur")):
    s = serveur()
    if ordres_posees:
        s.poser_ordres({"ordres": ordres_posees}, {"statut": 404})
    else:
        s.regler_ordres(statut=404)
    m = monde_isole(s, **kw)
    inst = m.instantane_sans_journal()
    r = m.lancer()
    apres = empreinte(m)
    fin = m.instantane_sans_journal()
    ecarts = [k for k in ("paquet ordres/envoi/readyroom_envoi.json", "paquet ordres/envoi/readyroom_maj.ps1", "paquet ordres/envoi/readyroom_ordres.ps1") if inst.get(k) != fin.get(k)]
    ecarts += sorted(k for k in set(ref_empreinte) | set(apres) if ref_empreinte.get(k) != apres.get(k))
    ok = r.rc == ref_code and m.marqueurs() == ref_marqueurs and ecarts == [] and m.sans_ordres()[:3] == [("-", "passe : debut"), ("DCS.a\\rr_20261219-110000_A.rrlog", "envoye 201"),
                                                                                                           ("-", "passe : fin, envoyes 1, sans joueur 0, refuses 0, echecs 0, en cours 0")]
    lo = m.lignes_ordres()
    if attendu == "ordre":
        j1 = un_resultat(s, 1)
        ok = ok and j1 and j1["statut"] == "echec" and j1["detail"] == "RuntimeException" and un_resultat(s, 2) is not None and un_resultat(s, 2)["statut"] == "fait"
    elif attendu == "erreur":
        ok = ok and any(l.startswith("erreur : ") and "le canal se ferme" in l for l in lo) and not gets(s)
    elif attendu == "indisponible":
        ok = ok and len(lo) == 1 and lo[0].startswith("canal indisponible : readyroom_ordres.ps1 ne se charge pas (") and not gets(s)
    elif attendu == "canal":
        ok = ok and any(l.startswith("canal ferme") and "(erreur RuntimeException)" in l for l in lo) and not s.resultats()
    cas.append((nom_c, ok, f"rc {r.rc} ; marqueurs {m.marqueurs()} ; fichiers changés {ecarts} ; lignes {lo[:3]}"))
    s.arreter()
ajoute("ordres : une erreur du canal ne change rien au reste (C1, C4)", "une exception dans un ordre (rrlog, agent-maj : « echec », le type de l'exception seul, les ordres suivants sont traités), dans le canal, ou le module absent, cassé ou vide : une ligne au journal, le code de sortie (0), les marqueurs des .rrlog, le journal de la passe, le paquet et l'état de la mise à jour (maj\\etat.json) sont ceux d'un passage sans le canal (comparés, fichier par fichier, à ceux d'un passage case décochée)",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ================================================================== la clé « pilotage_serveur » (1.9.0, A2, A3)
cfgs = []
for k, v in enumerate((True, False, "absente", "oui", 1, None, [True], "true")):
    c = {"adresse": "https://readyroom.exemple.org/api/agent/rrlog", "jeton": "abc", "dossier": os.path.join(td, "dossier")}
    if v != "absente":
        c["pilotage_serveur"] = v
    p_ = os.path.join(td, "ps%d.json" % k)
    json.dump(c, open(p_, "w"))
    cfgs.append(p_)
json.dump(cfgs, open(os.path.join(td, "liste_ps.json"), "w"))
verdicts = {}
for nom_s, chemin_s in (("envoi", SCRIPT), ("installateur", INSTALLEUR), ("assistant", NOYAU_ASSISTANT)):
    sp = os.path.join(td, "sortie_ps_%s.json" % nom_s)
    pwsh_json(["-File", os.path.join(ici, "essai_config.ps1"), chemin_s, os.path.join(td, "liste_ps.json"), sp])
    res = json.load(open(sp, encoding="utf-8-sig")) if os.path.exists(sp) else []
    verdicts[nom_s] = [x.get("pilotage") if x.get("ok") else "refusee" for x in res]
ajoute("pilotage serveur : la clé « pilotage_serveur » (1.9.0, A2)", "dans les trois Get-ConfigurationEnvoi : vrai pour true ; absente ou hors forme : faux, sans refuser la configuration",
       verdicts, all(v == [True] + [False] * 7 for v in verdicts.values()))

vus = []
for valeur in (None, True):
    s = serveur()
    s.poser_ordres({"retard": 0.5, "ordres": [ordre(1, "agent-version"), ordre(2, "rrlog")]}, {"statut": 404})
    m = Monde(s, cfg={"pilotage_serveur": valeur})
    m.appel_recent()
    r = m.lancer()
    entetes = [{k: v for k, v in g["entetes"].items() if k != "Host"} for g in gets(s)]
    types_ = [e.pop("X-RR-Agent-Ordres", None) for e in entetes]
    vus.append({"types": types_, "rc": r.rc, "appels": [(x["methode"], x["chemin"]) for x in s.recus], "resultats": s.resultats(), "journal": [(x[2], x[3]) for x in m.lignes_journal()],
                "annonce": [e.pop("X-RR-Agent-Pilotage-Serveur", None) for e in entetes], "entetes": entetes, "marqueurs": m.marqueurs()})
    s.arreter()
a_, b_ = vus
differences = [k for k in ("rc", "appels", "resultats", "journal", "entetes", "marqueurs") if a_[k] != b_[k]]
ok = a_["rc"] == 0 and not differences and set(a_["annonce"]) == {"0"} and set(b_["annonce"]) == {"1"} and len(a_["annonce"]) >= 2
ok = ok and set(a_["types"]) == {"rrlog,agent-maj,agent-version,diagnostic"} and set(b_["types"]) == {"rrlog,agent-maj,agent-version,diagnostic,mission-charger,mission-relancer,mission-pause,mission-reprendre,mission-arreter,mission-annuler,pause-auto,mission-deposer,mission-supprimer"}
ajoute("pilotage serveur : sans ordre de mission (1.9.0, A3 ; 1.11.0, L1)", "la clé à true ne change que les en-têtes X-RR-Agent-Pilotage-Serveur (0 sans la clé, 1 avec) et X-RR-Agent-Ordres (les huit types de mission et pause-auto en plus ; les deux de dépôt depuis la 1.13.0) du GET : mêmes appels, mêmes résultats, même journal, mêmes autres en-têtes, même code de sortie",
       f"en-têtes {a_['annonce']} puis {b_['annonce']} ; différences {differences or 'aucune'}", ok)

# ================================================================== céder la main (1.9.0, C1 à C4)
LONG = {"FinS": 60, "ReseauFinS": 75, "DelaiGetS": 35, "PostFinS": 80}          # un canal qui, sans signal, attendrait des dizaines de secondes
NOM_R = "rr_20261219-120000_R.rrlog"


def signal_de(m):
    return os.path.join(m.dir_envoi, "readyroom_envoi.ceder")


def verrou_libre(m):
    try:
        with open(os.path.join(m.dir_envoi, "readyroom_envoi.verrou"), "ab") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
        return True
    except OSError:
        return False


def poser_signal(m):
    """Pose le signal et rend le temps (s) jusqu'à ce que le verrou du passage soit libre."""
    t = time.monotonic()
    open(signal_de(m), "w").close()
    attendre(lambda: verrou_libre(m), 40)
    return time.monotonic() - t


def ceder_pendant_get(module=None, constantes=None):
    s = serveur()
    s.regler_ordres(statut=204, retard=25)
    m = Monde(s, module=module, constantes=constantes or LONG)
    m.appel_recent()
    p = m.lancer_async()
    attendre(lambda: gets(s), 40)
    time.sleep(1.5)
    tenu = not verrou_libre(m)
    delai = poser_signal(m)
    r = m.finir_async(p)
    return s, m, r, tenu, delai


s, m, r, tenu, delai = ceder_pendant_get()
ok = r.rc == 0 and tenu and delai <= 2.0 and len(gets(s)) == 1 and m.lignes_ordres() == ["canal ouvert", "canal ferme : 1 appels, 0 ordres (cede)"] and r.duree < 20
ajoute("céder : signal pendant un GET de 25 s (C1)", "le verrou est rendu en 2 s au plus, le GET est abandonné, le canal se ferme (« cede »), le passage finit (code 0)",
       f"rc {r.rc} ; verrou tenu avant {tenu} ; rendu en {delai:.2f} s ; {m.lignes_ordres()}", ok)
s.arreter()

# le GET annulé est sans effet sur le code et la sortie
cas = []
avec_gc = lire(MODULE, "r").replace("    Write-OrdresLog ('canal ferme : ' +", "    [System.GC]::Collect(); [System.GC]::WaitForPendingFinalizers(); [System.GC]::Collect()\n    Write-OrdresLog ('canal ferme : ' +")
sans_lecture = "\n".join(l for l in avec_gc.split("\n") if "try { $null = $tache.Wait(500) }" not in l)
assert avec_gc != lire(MODULE, "r") and sans_lecture != avec_gc
for nom_c, texte in (("tâche annulée lue", avec_gc), ("tâche annulée jamais lue", sans_lecture)):
    s, m, r, tenu, delai = ceder_pendant_get(module=module_ordres(texte=texte, **LONG))
    hors_journal = [l for l in r.sortie.splitlines() if l.strip() and not re.match(r"\d{4}-\d\d-\d\dT[0-9:]{8}Z\t", l)]
    cas.append((nom_c, r.rc == 0 and not hors_journal and m.lignes_ordres()[-1] == "canal ferme : 1 appels, 0 ordres (cede)", f"rc {r.rc} ; sortie hors journal {hors_journal[:3]} ; {m.lignes_ordres()}"))
    s.arreter()
ajoute("céder : le GET abandonné sans effet sur la sortie (C1)", "le GET annulé est sans effet sur le code et la sortie",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# pendant le repli (20 s en vrai)
s = serveur()
s.regler_ordres(statut=500)
m = Monde(s, constantes=dict(LONG, RepliS=25))
m.appel_recent()
p = m.lancer_async()
attendre(lambda: any(l.startswith("reponse 500") for l in m.lignes_ordres()), 40)
time.sleep(1.0)
delai = poser_signal(m)
r = m.finir_async(p)
ok = r.rc == 0 and delai <= 2.0 and len(gets(s)) == 1 and m.lignes_ordres()[-1] == "canal ferme : 1 appels, 0 ordres (cede)"
ajoute("céder : signal pendant le repli (C1)", "le repli (25 s ici) s'arrête : verrou rendu en 2 s au plus, aucun nouveau GET, « cede »", f"rc {r.rc} ; rendu en {delai:.2f} s ; {m.lignes_ordres()}", ok)
s.arreter()

# pendant un ordre : après lui
s = serveur()
s.poser_ordres({"retard": 1.0, "ordres": [ordre(1, "rrlog"), ordre(2, "agent-version")]})
s.regler_ordres(statut=204, retard=25)
m = Monde(s, constantes=dict(LONG, RrlogMaxS=30, RrlogEnvoiS=40, DelaiPostS=5))
m.appel_recent()


def lent_et_fichier():
    s.regler(retard=4.0)
    m.rrlog(NOM_R, age_s=5 * MIN)


p = m.lancer_async()
attendre(lambda: gets(s), 40)
lent_et_fichier()
attendre(lambda: s.requetes("POST", ROUTE), 40)
t_signal = time.monotonic()
open(signal_de(m), "w").close()
r = m.finir_async(p)
j1, j2 = un_resultat(s, 1), un_resultat(s, 2)
ok = (r.rc == 0 and j1 and j1["statut"] == "fait" and j1["detail"].startswith("envoy\u00e9s 1,") and m.marqueurs() == [NOM_R + ".envoye"]
      and j2 == {"statut": "refuse", "detail": "canal ferme", "version": INSTALLEE} and len(gets(s)) == 1 and m.lignes_ordres()[-1] == "canal ferme : 3 appels, 1 ordres (cede)")
ajoute("céder : signal pendant un ordre rrlog (C1)", "l'ordre en cours va à son terme (le .rrlog part, résultat « fait ») ; le suivant est refusé « canal ferme » ; le canal se ferme « cede », aucun nouveau GET",
       f"rc {r.rc} ; résultats {j1} / {j2} ; marqueurs {m.marqueurs()} ; {m.lignes_ordres()}", ok)
s.arreter()

# apres « cede », un serveur devenu muet : les refus ne retiennent pas le verrou (vraies valeurs : 15 s le POST, 3 s apres cede)
s = serveur()
s.poser_ordres({"retard": 1.0, "ordres": [ordre(1, "rrlog"), ordre(2, "agent-version"), ordre(3, "agent-version")]})
s.regler_ordres(statut=204, retard=25)
s.regler_ordres_post(apres=1, retard=40)
m = Monde(s, constantes=dict(LONG, RrlogMaxS=30, RrlogEnvoiS=40, DelaiPostS=15))
m.appel_recent()
p = m.lancer_async()
attendre(lambda: gets(s), 40)
s.regler(retard=4.0)
m.rrlog(NOM_R, age_s=5 * MIN)
attendre(lambda: s.requetes("POST", ROUTE), 40)
open(signal_de(m), "w").close()
attendre(lambda: posts_ordres(s) and "code" in posts_ordres(s)[0], 40)
t0 = time.monotonic()
attendre(lambda: verrou_libre(m), 45)
rendu = time.monotonic() - t0
r = m.finir_async(p)
j1 = un_resultat(s, 1)
coupe = "cede : pas de reponse, les refus suivants ne sont pas envoyes"
ok = (r.rc == 0 and j1 and j1["statut"] == "fait" and rendu <= 5.0 and len(posts_ordres(s)) == 2 and m.lignes_ordres().count(coupe) == 1
      and m.lignes_ordres()[-1] == "canal ferme : 3 appels, 1 ordres (cede)")
ajoute("céder : serveur muet pendant les refus (C1)", "trois ordres, signal pendant le premier, plus aucune réponse ensuite : un seul refus envoyé (3 s au plus), une ligne au journal, le verrou est rendu en 5 s au plus après le premier ordre et son POST",
       f"rc {r.rc} ; verrou rendu en {rendu:.2f} s ; POST de résultat {len(posts_ordres(s))} ; {m.lignes_ordres()}", ok)
s.arreter()

# canal fermé par « duree », puis le signal : les refus suivants ont aussi le délai court (ici 6 s le POST, 3 s avec le signal)
s = serveur()
s.poser_ordres({"retard": 1.0, "ordres": [ordre(1, "rrlog"), ordre(2, "type-inconnu"), ordre(3, "type-inconnu"), ordre(4, "type-inconnu")]})
s.regler_ordres(statut=204, retard=25)
s.regler_ordres_post(apres=1, retard=40)
m = Monde(s, constantes=dict(LONG, FinS=6, ReseauFinS=40, RrlogMaxS=30, RrlogEnvoiS=40, DelaiPostS=6))
m.appel_recent()
p = m.lancer_async()
attendre(lambda: gets(s), 40)
s.regler(retard=7.0)
m.rrlog(NOM_R, age_s=5 * MIN)
attendre(lambda: len(posts_ordres(s)) >= 2, 40)
open(signal_de(m), "w").close()            # pendant le POST du premier refus
attendre(lambda: len(posts_ordres(s)) >= 3, 40)
t0 = time.monotonic()
attendre(lambda: verrou_libre(m), 45)
rendu = time.monotonic() - t0
r = m.finir_async(p)
coupe = "cede : pas de reponse, les refus suivants ne sont pas envoyes"
ok = (r.rc == 0 and rendu <= 5.0 and len(posts_ordres(s)) == 3 and m.lignes_ordres().count(coupe) == 1
      and m.lignes_ordres()[-1] == "canal ferme : 4 appels, 1 ordres (duree)")
ajoute("céder : signal sur un canal déjà fermé (C1)", "canal fermé par « duree », signal posé pendant le premier refus : le refus suivant a le délai court (3 s), sans réponse il arrête les suivants, la raison au journal reste « duree »",
       f"rc {r.rc} ; verrou rendu {rendu:.2f} s après le 2e refus envoyé ; POST de résultat {len(posts_ordres(s))} ; {m.lignes_ordres()}", ok)
s.arreter()

# hors du canal, rien n'est interrompu
s = serveur()
s.regler(retard=2.0)
s.regler_ordres(statut=204, retard=25)
m = Monde(s, constantes=LONG)
m.appel_recent()
m.rrlog("rr_20261219-120000_A.rrlog", age_s=5 * MIN)
m.rrlog("rr_20261219-120100_B.rrlog", age_s=4 * MIN, graine=1)
p = m.lancer_async()
attendre(lambda: s.requetes("POST", ROUTE), 40)
open(signal_de(m), "w").close()
r = m.finir_async(p)
ok = (r.rc == 0 and m.marqueurs() == ["rr_20261219-120000_A.rrlog.envoye", "rr_20261219-120100_B.rrlog.envoye"] and not gets(s)
      and m.lignes_ordres() == ["canal ouvert", "canal ferme : 0 appels, 0 ordres (cede)"])
ajoute("céder : hors du canal, le signal n'interrompt rien (C1)", "signal posé pendant la passe : les deux .rrlog partent ; le canal, ensuite, se ferme « cede » sans un GET",
       f"rc {r.rc} ; marqueurs {m.marqueurs()} ; GET {len(gets(s))} ; {m.lignes_ordres()}", ok)
s.arreter()

# un signal oublié
cas = []
for nom_c, mode in (("passage périodique", None), ("extinction", "extinction")):
    s = serveur()
    s.regler_ordres(statut=204, retard=1.5)
    m = Monde(s)
    m.appel_recent()
    open(signal_de(m), "w").close()
    r = m.lancer(mode)
    ferme = m.lignes_ordres()[-1:]
    ok = r.rc == 0 and not os.path.exists(signal_de(m)) and (mode == "extinction" or (len(gets(s)) >= 2 and ferme[0].endswith("(duree)")))
    cas.append((nom_c, ok, f"rc {r.rc} ; signal resté {os.path.exists(signal_de(m))} ; GET {len(gets(s))} ; {ferme}"))
    s.arreter()
ajoute("céder : un signal oublié ne coupe pas (C4)", "signal présent avant le départ : effacé par qui obtient le verrou (périodique, extinction) ; le passage périodique tient son canal entier",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

cas = []
bloque = lire(SCRIPT, "r").replace("[System.IO.File]::Delete($script:Signal)", "throw (New-Object System.UnauthorizedAccessException)")
assert bloque != lire(SCRIPT, "r")
for nom_c, script_v, poser in (("un dossier à sa place", None, lambda m: os.makedirs(signal_de(m))), ("un fichier qui ne s'efface pas", bloque.encode("ascii"), lambda m: open(signal_de(m), "w").close())):
    s = serveur()
    s.regler_ordres(statut=204, retard=1.5)
    m = Monde(s, script=script_v)
    m.appel_recent()
    poser(m)
    r = m.lancer()
    dites = [x[3] for x in m.lignes_journal() if x[3].startswith("signal de cession non efface : ")]
    ok = r.rc == 0 and len(dites) == 1 and len(gets(s)) >= 2 and m.lignes_ordres()[-1].endswith("(duree)")
    cas.append((nom_c, ok, f"rc {r.rc} ; {dites} ; GET {len(gets(s))} ; {m.lignes_ordres()[-1:]}"))
    s.arreter()
ajoute("céder : un signal qui ne s'efface pas (C4)", "une ligne « signal de cession non efface : <type> », le passage et son canal se déroulent en entier",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# l'extinction pendant le canal
s = serveur()
s.regler_ordres(statut=204, retard=25)
m = Monde(s, constantes=LONG)
m.appel_recent()
p = m.lancer_async()
attendre(lambda: gets(s), 40)
time.sleep(1.0)
m.rrlog(NOM_R, finir=False, age_s=60)
rx = m.lancer("extinction")
parti = m.marqueurs() == [NOM_R + ".envoye"]
r = m.finir_async(p)
textes = [x[3] for x in m.lignes_journal()]
ok = (rx.rc == 0 == r.rc and parti and rx.duree < 10 and not os.path.exists(signal_de(m)) and not any("une autre passe est en cours" in t for t in textes)
      and m.lignes_ordres() == ["canal ouvert", "canal ferme : 1 appels, 0 ordres (cede)"])
ajoute("céder : l'extinction pendant le canal (C2)", "l'extinction pose le signal, obtient le verrou et fait sa passe : le .rrlog de la partie en cours part ; le canal se ferme « cede » ; le signal est effacé",
       f"rc {rx.rc} / {r.rc} ; extinction {rx.duree:.1f} s ; marqueurs {m.marqueurs()} ; {m.lignes_ordres()}", ok)
s.arreter()

# le verrou reste tenu : 15 s au plus, jamais au-delà de borne_extinction_s ; hors extinction, aucune attente ni signal
cas = []
for nom_c, mode, cfg_v, mini, maxi, signal_attendu in (("extinction", "extinction", {}, 15.0, 22.0, True), ("extinction, borne de 3 s", "extinction", {"borne_extinction_s": 3}, 3.0, 9.0, True),
                                                        ("périodique", None, {}, 0.0, 8.0, False)):
    s = serveur()
    m = Monde(s, cfg=cfg_v)
    with open(os.path.join(m.dir_envoi, "readyroom_envoi.verrou"), "ab") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        r = m.lancer(mode)
    textes = [x[3] for x in m.lignes_journal()]
    ok = r.rc == 0 and textes == ["une autre passe est en cours : rien a faire"] and mini <= r.duree <= maxi and os.path.exists(signal_de(m)) == signal_attendu and not s.recus
    cas.append((nom_c, ok, f"rc {r.rc} ; {r.duree:.1f} s ; signal {os.path.exists(signal_de(m))} ; {textes}"))
    s.arreter()
ajoute("céder : le verrou reste tenu (C2)", "à l'extinction : 15 s au plus (moins si borne_extinction_s est plus courte), puis la ligne d'avant ; au passage périodique : la ligne tout de suite, aucun signal ; code 0",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'} ; durées {[c[2].split(' ; ')[1] for c in cas]}", all(c[1] for c in cas))

# ================================================================== l'ordre diagnostic (1.10.0)
ROUTE_DIAG = "/api/agent/diagnostic"
E_ = "é"
SECRETS_DIAG = ["10.1.2.3", "2001:db8::77", "0123456789abcdef0123456789abcdef", "motdepassebanc", JETON, "HORSBALISE"]


def monde_diag(s, constantes=None, **kw):
    """Un monde dont le dcs.log porte des secrets, sur des lignes [READYROOM] et sur une ligne sans la balise."""
    m = Monde(s, constantes=constantes, **kw)
    m.appel_recent()
    ecrire(os.path.join(m.inst, "Logs", "dcs.log"), ("\n".join([
        "2026-12-24 10:00:00.000 INFO    READYROOM (Main): [READYROOM] depuis 10.1.2.3 et 2001:db8::77 ucid 0123456789abcdef0123456789abcdef",
        "HORSBALISE une ligne de DCS qui ne porte pas la balise",
        "2026-12-24 10:00:01.000 INFO    READYROOM (Main): [READYROOM] " + JETON + " password=motdepassebanc",
        "2026-12-24 10:00:02.000 INFO    READYROOM (Main): [READYROOM] ligne-temoin"]) + "\n").encode("utf-8"))
    return m


def passe_diag(m, s, ordres_=None):
    s.poser_ordres({"retard": 1.0, "ordres": ordres_ or [ordre(1, "diagnostic")]}, {"statut": 404})
    return m.lancer()


cas = []
for nom_c, kw in (("état coupé", {}), ("état transmis", {"cfg": {"etat": True}})):
    s = serveur()
    m = monde_diag(s, **kw)
    r = passe_diag(m, s)
    j1, rap = un_resultat(s, 1), s.rapports()
    texte = rap[0]["texte"] if rap else ""
    h = rap[0]["entetes"] if rap else {}
    kio = -(-len(rap[0]["brut"]) // 1024) if rap else 0
    seq = [(x["methode"], x["chemin"].split("?")[0]) for x in s.recus if x["chemin"] != "/api/agent/etat"]
    sections = ["## Ready Room agent diagnostic", "requested by: order", "## Versions", "package: " + INSTALLEE, "## Agent settings", "token set: yes", "## Scheduled task", "## Upload log", "passe : debut",
                "## Instance DCS.a", "state: ", "agent: core " + NOYAU_INST, "### Files in Logs\\ReadyRoom of DCS.a", "### [READYROOM] lines of dcs.log of DCS.a", "ligne-temoin"]
    manque = [x for x in sections if x not in texte]
    fuites = [x for x in SECRETS_DIAG if x in texte]
    ok = (r.rc == 0 and len(rap) == 1 and not manque and not fuites and "[masque]" in texte and len(rap[0]["brut"]) <= 262144
          and h.get("Authorization") == "Bearer " + JETON and h.get("Content-Type", "").replace(" ", "").lower() == "text/plain;charset=utf-8"
          and h.get("X-RR-Agent-Version") == INSTALLEE and h.get("X-RR-Agent-Origine") == "ordre" and h.get("X-RR-Agent-Ordre") == "ordre-1"
          and j1 == {"statut": "fait", "detail": "rapport envoy%s, %d Kio" % (E_, kio), "version": INSTALLEE}
          and seq == [("GET", ROUTE_ORDRES), ("POST", ROUTE_DIAG), ("POST", ROUTE_ORDRES + "/ordre-1"), ("GET", ROUTE_ORDRES)]
          and [l for l in m.lignes_ordres() if l.startswith("ordre ")] == ["ordre ordre-1 diagnostic : fait"])
    cas.append((nom_c, ok, f"rc {r.rc} ; POST {len(rap)} ; manque {manque} ; fuites {fuites} ; {j1} ; séquence {seq}"))
    s.arreter()
ajoute("ordres : diagnostic, le rapport part en texte (1.10.0, O)", "un POST sur /api/agent/diagnostic avec le jeton, text/plain; charset=utf-8, la version, l'origine « ordre » et l'id de l'ordre ; les sections du contrat ; ni IP, ni UCID, ni mot de passe, ni jeton, ni ligne de dcs.log sans la balise ; puis le résultat « fait », « rapport envoyé, <n> Kio » ; l'état transmis ou non",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

cas = []
refus_ = [("réponse %d" % c_, {"statut": c_}, "rapport refus%s (%d)" % (E_, c_)) for c_ in (401, 403, 404, 413, 422, 500)]
muets_ = [("délai dépassé", {"retard": 4.0}, "rapport non envoy" + E_), ("connexion coupée", {"coupe": True}, "rapport non envoy" + E_),
          ("200 sans identifiant conforme", {"brut": b'{"id": "a b"}'}, "rapport non envoy" + E_)]
for nom_c, rep_, attendu_d in refus_ + muets_:
    s = serveur()
    s.regler_diagnostics(**rep_)
    m = monde_diag(s)
    r = passe_diag(m, s)
    j1 = un_resultat(s, 1)
    n_ = len(s.rapports())
    # le client de PowerShell 7 retente seul une requete coupee avant toute reponse
    ok = (r.rc == 0 and j1 == {"statut": "echec", "detail": attendu_d, "version": INSTALLEE} and (n_ == 1 or (rep_.get("coupe") and n_ >= 1)))
    cas.append((nom_c, ok, f"rc {r.rc} ; POST {n_} ; {j1}"))
    s.arreter()
ajoute("ordres : diagnostic, refus et pannes (1.10.0, O)", "401, 403, 404, 413, 422, 500 : « echec », « rapport refusé (<code>) » ; délai dépassé, connexion coupée, 200 sans identifiant : « rapport non envoyé » ; un seul envoi, jamais de nouvel essai ; le passage finit à 0",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

cas = []
for nom_c, casse in (("module absent", "absent"), ("le filtre échoue", "filtre")):
    s = serveur()
    m = monde_diag(s)
    f_diag = os.path.join(m.dir_envoi, "readyroom_diagnostic.ps1")
    if casse == "absent":
        os.remove(f_diag)
    else:
        ecrire(f_diag, lire(f_diag) + b"\nfunction Protect-DiagTexte { throw 'panne du banc' }\n")
    r = passe_diag(m, s, [ordre(1, "diagnostic"), ordre(2)])
    j1, j2 = un_resultat(s, 1), un_resultat(s, 2)
    ok = (r.rc == 0 and not s.rapports() and j1 == {"statut": "echec", "detail": "rapport non envoy" + E_, "version": INSTALLEE} and j2 and j2["statut"] == "fait"
          and any(l.startswith("diagnostic : rapport non fabrique (") for l in m.lignes_ordres()))
    cas.append((nom_c, ok, f"rc {r.rc} ; POST {len(s.rapports())} ; {j1} ; {j2} ; {m.lignes_ordres()}"))
    s.arreter()
ajoute("ordres : diagnostic, rien ne part sans filtre (1.10.0, D2)", "le module absent ou le filtre en erreur : aucun envoi du rapport, « rapport non envoyé », une ligne au journal, l'ordre suivant est exécuté, le passage finit à 0",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

s = serveur()
m = monde_diag(s, constantes={"DiagnosticMaxS": 1})
s.poser_ordres({"retard": 1.5, "ordres": [ordre(1, "diagnostic")]}, {"statut": 404})
r = m.lancer()
avant_ = (len(s.rapports()), s.resultats(), m.gardes())
s.poser_ordres({"statut": 404})
r2 = m.lancer()
r3 = m.lancer()
j1 = un_resultat(s, 1)
ok = (r.rc == 0 and r2.rc == 0 and r3.rc == 0 and avant_ == (0, [], [("ordre-1", "diagnostic")]) and len(s.rapports()) == 1 and j1 and j1["statut"] == "fait" and len(s.resultats()) == 1 and m.gardes() is None)
ajoute("ordres : diagnostic reçu trop tard, gardé puis envoyé (T1)", "reçu après la borne (200 s en vrai, 1 s ici) : aucun envoi, aucun POST, gardé ; au passage suivant le rapport part une fois, « fait »",
       f"avant {avant_} ; rapports {len(s.rapports())} ; {j1} ; fichier {m.gardes()}", ok)
s.arreter()

s = serveur()
m = monde_diag(s, ordres=False)
s.poser_ordres({"ordres": [ordre(1, "diagnostic")]})
r = m.lancer()
ok = r.rc == 0 and not gets(s) and not s.rapports() and not s.resultats()
ajoute("ordres : diagnostic, « ordres » à false (1.10.0)", "aucun GET, aucun rapport, aucun résultat", f"rc {r.rc} ; GET {len(gets(s))} ; rapports {len(s.rapports())}", ok)
s.arreter()

# addendum 2 : un diagnostic en cours cede la main, pendant la fabrication (pieces ralenties a 2 s chacune) ou pendant un POST que le serveur retient
ABANDON = "diagnostic : rapport abandonne, une autre passe demande la main"
lent = b"".join(b"\nfunction " + n_ + b" { Start-Sleep -Seconds 2; if (-not [System.IO.File]::Exists($env:HOME + '/fabrique')) { [System.IO.File]::WriteAllText($env:HOME + '/fabrique', '') } }\n"
                for n_ in (b"Add-DiagVersions", b"Add-DiagReglages", b"Add-DiagTache", b"Add-DiagJournal"))
cas = []
for nom_c in ("fabrication", "POST retenu"):
    s = serveur()
    s.regler_diagnostics(retard=25.0 if nom_c == "POST retenu" else 0.0)
    s.poser_ordres({"retard": 1.0, "ordres": [ordre(1, "diagnostic")]})
    s.regler_ordres(statut=204, retard=25)
    m = monde_diag(s, constantes=dict(LONG, DiagnosticMaxS=40, DelaiDiagnosticS=20))
    if nom_c == "fabrication":
        f_diag = os.path.join(m.dir_envoi, "readyroom_diagnostic.ps1")
        ecrire(f_diag, lire(f_diag) + lent)
    p = m.lancer_async()
    attendre((lambda: os.path.exists(os.path.join(m.home, "fabrique"))) if nom_c == "fabrication" else (lambda: s.rapports()), 40)
    m.rrlog(NOM_R, finir=False, age_s=60)
    t0 = time.monotonic()
    rx = m.lancer("extinction")
    rendu = time.monotonic() - t0
    r = m.finir_async(p)
    j1 = un_resultat(s, 1)
    attendus_l = ["canal ouvert", ABANDON, "ordre ordre-1 diagnostic : echec", "canal ferme : 2 appels, 1 ordres (cede)"]
    ok = (rx.rc == 0 == r.rc and m.marqueurs() == [NOM_R + ".envoye"] and rendu < 5.0 and j1 == {"statut": "echec", "detail": "rapport non envoy" + E_, "version": INSTALLEE}
          and len(s.rapports()) == (0 if nom_c == "fabrication" else 1) and m.lignes_ordres() == attendus_l)
    cas.append((nom_c, ok, f"rc {rx.rc} / {r.rc} ; extinction {rendu:.2f} s ; marqueurs {m.marqueurs()} ; {j1} ; rapports {len(s.rapports())} ; {m.lignes_ordres()}"))
    s.arreter()
ajoute("céder : un diagnostic en cours cède la main (addendum 2)", "signal pendant la fabrication ou pendant un POST retenu : rapport abandonné, « echec », « rapport non envoyé », une ligne au journal ; l'extinction a le verrou en moins de 5 s (sa passe comprise) et envoie son enregistrement",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas conformes ; {[(c[0], c[2]) for c in cas]}", all(c[1] for c in cas))


# ================================================================== les ordres arrives trop tard (1.11.0, T1 a T9)
ESSAI_GARDES = r"""
param([string]$Envoi, [string]$Dossier, [string]$Cas)
$ErrorActionPreference = 'Stop'
# le vrai module, ses vraies constantes (150, 200, 270 s), une horloge doublee et des doublures de ce qu'il appelle
[System.IO.File]::Copy((Join-Path $Envoi 'readyroom_ordres.ps1'), (Join-Path $Dossier 'readyroom_ordres.ps1'), $true)
function Get-ErreurInterne { param($Ex) return $Ex }
function Get-RacineSavedGames { param($Cfg) return 'x' }
function Invoke-Passe { param($Cfg) $script:joues += 'rrlog'; if ($script:coupe) { [Environment]::Exit(9) } }
$script:MajDispo = $true
function Invoke-MajSurPasse {
    param($Cfg, $Paquet, $ApresEnvoi)
    $script:joues += 'agent-maj'; $script:appel++
    if ($script:installe) { [System.IO.File]::WriteAllText((Join-Path $Paquet 'maj.json'), '{"version":"RRA-V9.0.1"}'); $script:etatMaj = 'installee' }
}
. (Join-Path $Dossier 'readyroom_ordres.ps1')
function Get-OrdresDernierAppel { param($Paquet) return [string]$script:appel }
function Get-OrdresEtatMaj { param($Paquet) return $script:etatMaj }
function Invoke-OrdreDiagnostic { param($Cfg, $Paquet, $Id) $script:joues += 'diagnostic'; return [pscustomobject]@{ Statut = 'fait'; Detail = 'r'; Installee = $false } }
function Invoke-OrdresRequete { param($Methode, $Adresse, $Cfg, $Version, $Json, $DelaiS) $script:postes += (($Adresse -replace '.*/', '') + ' ' + $Json); return [pscustomobject]@{ Code = 200; Octets = $null; Erreur = '' } }
$script:OrdresJournal = { param($t) $script:journal += $t }
function Au { param([double]$S) $script:Debut = [pscustomobject]@{ Elapsed = [pscustomobject]@{ TotalSeconds = $S } } }
function Remise { $script:joues = @(); $script:postes = @(); $script:journal = @(); $script:appel = 0; $script:etatMaj = 'a-jour'; $script:installe = $false; $script:coupe = $false
    $script:OrdresIds = @{}; $script:OrdresTraites = 0; Clear-OrdresGardes; [System.IO.File]::WriteAllText((Join-Path $Dossier 'maj.json'), '{"version":"RRA-V9.0.0"}'); [System.IO.File]::WriteAllText((Join-Path $Dossier 'maj.json.marque'), 'x') }
function Fichier { if (-not [System.IO.File]::Exists((Get-OrdresGardeChemin))) { return $null }; return [System.IO.File]::ReadAllText((Get-OrdresGardeChemin)) }
function Gardes { $t = Fichier; if ($null -eq $t) { return @() }; return @($t.Split([char]10) | Where-Object { $_ } | ForEach-Object { $c = $_.Split([char]9); $c[0] + ' ' + $c[1] }) }
$cfg = [pscustomobject]@{ Adresse = 'https://x.exemple/api/agent/rrlog'; Jeton = 'j'; Dossier = 'd'; MajMode = 'prevenir'; MajPilotage = $false }
$base = 'https://x.exemple/api/agent/ordres'
function Recevoir { param([object[]]$Ordres) return Invoke-OrdresListe -Cfg $cfg -Paquet $Dossier -Base $base -Version 'RRA-V9.0.0' -Liste $Ordres }
function Ordre { param($I, $T) return [pscustomobject]@{ id = $I; type = $T } }
function Jouer { return Invoke-OrdresGardes -Cfg $cfg -Paquet $Dossier -Base $base }
function Ligne { param($I, $T, [double]$Age) return ($I + "`t" + $T + "`t" + [DateTime]::UtcNow.AddSeconds(-$Age).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'") + "`n") }
$r = [ordered]@{}
$ErrorActionPreference = 'Stop'

if ($Cas -eq 'coupe') {          # le passage meurt pendant l'ordre : le fichier ne le porte deja plus
    $script:joues = @(); $script:postes = @(); $script:journal = @(); $script:appel = 0; $script:etatMaj = 'a-jour'; $script:installe = $false; $script:coupe = $true
    [System.IO.File]::WriteAllText((Get-OrdresGardeChemin), (Ligne 'c1' 'rrlog' 5) + (Ligne 'c2' 'agent-version' 4))
    Au 1; $null = Jouer
    exit 0
}
if ($Cas -eq 'apres') { Remise 2>$null; exit 0 }
if ($Cas -eq 'reprise') {
    $script:joues = @(); $script:postes = @(); $script:journal = @(); $script:appel = 0; $script:etatMaj = 'a-jour'; $script:coupe = $false
    $r.avant = @(Gardes); Au 1; $null = Jouer; $r.joues = @($script:joues); $r.postes = @($script:postes).Count; $r.apres = @(Gardes)
    $r | ConvertTo-Json -Compress; exit 0
}

# T1 : chaque type a sa borne moins 1 s puis plus 1 s, puis joue une fois et une seule au passage suivant
foreach ($c in @(@('rrlog', 200), @('agent-maj', 150), @('diagnostic', 200), @('agent-version', 270))) {
    $t = $c[0]; $b = [double]$c[1]
    Remise; Au ($b - 1); $null = Recevoir (Ordre 'a1' $t)
    $avant = ('' + @($script:postes).Count + ' ' + @(Gardes).Count)
    Remise; Au ($b + 1); $null = Recevoir (Ordre 'a2' $t)
    $pendant = ('' + @($script:postes).Count + ' ' + ((Gardes) -join ',') + ' ' + @($script:joues).Count)
    $ligne = @($script:journal | Where-Object { $_ -ceq ('ordre a2 ' + $t + ' : garde pour le passage suivant') }).Count
    Au ($b + 1); $null = Jouer; $encore = @(Gardes).Count
    Au 5; $script:OrdresIds = @{}; $null = Jouer; $null = Jouer
    $r['t1 ' + $t] = @($avant, $pendant, $ligne, $encore, @($script:postes).Count, @(Gardes).Count, ((@($script:postes) -join ' ; ') -match '^a2 \{"statut":"fait"'))
}
# T2 : un ordre de mission recu a 205 s n'entre jamais dans le fichier
Remise; Au 205; $null = Recevoir @((Ordre 'm1' 'mission-pause'), (Ordre 'x1' 'rrlog'))
$r.t2 = @(((Gardes) -join ','), ((@($script:postes) -join ' ; ') -match '^m1 \{"statut":"refuse"'))
Remise; Au 280; $null = Recevoir @((Ordre 'm2' 'mission-charger'))
$r.t2b = @(@(Gardes).Count, @($script:postes).Count)
# T3 : trois champs, 30 au plus, ecriture impossible
Remise; Au 271; foreach ($lot in 0..3) { $l = @(1..8 | ForEach-Object { Ordre ('k' + ($lot * 8 + $_)) 'agent-version' }); $null = Recevoir $l }
$r.t3 = @(@(Gardes).Count, ((Fichier).Split([char]10)[0].Split([char]9).Count), ((Fichier).Split([char]10)[0] -cmatch "^k1\tagent-version\t\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"), @($script:postes).Count)
Remise; $null = [System.IO.Directory]::CreateDirectory((Get-OrdresGardeChemin) + '.tmp'); Au 205; $null = Recevoir (Ordre 'w1' 'rrlog'); Au 271; $null = Recevoir (Ordre 'w2' 'agent-version')
$r.t3b = @(@(Gardes).Count, @($script:postes | Where-Object { $_ -match 'trop tard dans ce passage : redemander' }).Count, @($script:joues).Count)
[System.IO.Directory]::Delete((Get-OrdresGardeChemin) + '.tmp')
# T5 : 14 min joue, 16 min et date du futur refuses sans etre joues
Remise; [System.IO.File]::WriteAllText((Get-OrdresGardeChemin), (Ligne 'p14' 'rrlog' 840) + (Ligne 'p16' 'rrlog' 960) + (Ligne 'pf' 'rrlog' -120))
Au 1; $null = Jouer
$r.t5 = @(@($script:joues).Count, @(Gardes).Count, @($script:postes | Where-Object { $_ -match '^p14 \{"statut":"fait"' }).Count, @($script:postes | Where-Object { $_ -match '^(p16|pf) \{"statut":"refuse","detail":"trop tard : redemander"' }).Count)
# T6 : deja garde ou deja traite, pas deux fois ; fichier tronque, vide, trop gros, type ou identifiant hors forme
Remise; Au 205; $null = Recevoir (Ordre 'd1' 'rrlog'); $null = Recevoir (Ordre 'd1' 'rrlog'); Au 5; $null = Recevoir (Ordre 'd1' 'rrlog')
$r.t6 = @(@(Gardes).Count, @($script:postes).Count, @($script:joues).Count)
$bon = Ligne 'b1' 'rrlog' 5
$mauvais = [ordered]@{ tronque = $bon.Substring(0, 20); 'sans fin de ligne' = $bon.TrimEnd("`n"); gros = ($bon * 3000); type = (Ligne 'b1' 'mission-pause' 5); ident = (Ligne 'b 1' 'rrlog' 5); date = "b1`trrlog`thier`n"; champs = "b1`trrlog`n" }
$r.t6b = [ordered]@{}
foreach ($k in $mauvais.Keys) {
    Remise; [System.IO.File]::WriteAllText((Get-OrdresGardeChemin), $mauvais[$k]); Au 1; $null = Jouer
    $r.t6b[$k] = @(@($script:joues).Count, @($script:postes).Count, [bool]($null -eq (Fichier)), @($script:journal).Count)
}
Remise; [System.IO.File]::WriteAllText((Get-OrdresGardeChemin), ''); Au 1; $null = Jouer
$r.vide = @(@($script:joues).Count, @($script:postes).Count, @($script:journal).Count)
# T7 : un agent-maj garde qui installe ferme le canal, le suivant attend
Remise; $script:installe = $true; [System.IO.File]::WriteAllText((Get-OrdresGardeChemin), (Ligne 'i1' 'agent-maj' 30) + (Ligne 'i2' 'rrlog' 20))
Au 1; $raison = Jouer
$r.t7 = @($raison, (@($script:joues) -join ','), ((Gardes) -join ','), @($script:postes).Count)
$r | ConvertTo-Json -Depth 4 -Compress
"""


def essai_gardes(dossier, cas):
    script = os.path.join(dossier, "essai.ps1")
    ecrire(script, ESSAI_GARDES.encode("ascii"))
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", script, ENVOI, dossier, cas], capture_output=True, timeout=120)
    try:
        return r.returncode, json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return r.returncode, {"erreur": (r.stdout + r.stderr).decode("utf-8", "replace")[-900:]}


dg = tempfile.mkdtemp(prefix="rrgardes_")
TMPS.append(dg)
rc_g, G = essai_gardes(dg, "tout")
for nom_t, borne in (("rrlog", 200), ("agent-maj", 150), ("diagnostic", 200), ("agent-version", 270)):
    v = G.get("t1 " + nom_t)
    attendu_v = ["1 0", "0 a2 %s 0" % nom_t, 1, 1, 1, 0, True]
    ajoute("ordres : %s à sa borne moins 1 s et plus 1 s (T1)" % nom_t, "à %d s : joué et rendu tout de suite ; à %d s : gardé, aucun POST, rien d'exécuté, la ligne du journal ; encore trop tard : il reste ; au passage suivant : rendu une fois et une seule" % (borne - 1, borne + 1),
           v if v is not None else G, v == attendu_v)
ok = G.get("t2") == ["x1 rrlog", True] and G.get("t2b") == [0, 1]
ajoute("ordres : un ordre de mission tardif n'est jamais gardé (T2)", "à 205 s et après la fermeture du canal : refusé, jamais dans le fichier", f"{G.get('t2')} ; {G.get('t2b')}", ok)
ok = G.get("t3") == [30, 3, True, 2] and G.get("t3b") == [0, 2, 0]
ajoute("ordres : le fichier des ordres gardés (T3)", "identifiant, type, instant UTC et rien d'autre ; 30 au plus, les deux suivants refusés ; fichier non inscriptible : « trop tard dans ce passage : redemander », rien d'exécuté", f"{G.get('t3')} ; {G.get('t3b')}", ok)
ok = G.get("t5") == [1, 0, 1, 2]
ajoute("ordres : gardé 14 min, 16 min, daté du futur (T5)", "14 min : joué ; 16 min et futur : jamais joués, « refuse », « trop tard : redemander »", G.get("t5"), ok)
ok = G.get("t6") == [1, 0, 0] and bool(G.get("t6b")) and all(v[:3] == [0, 0, True] and v[3] == 1 for v in G["t6b"].values()) and G.get("vide") == [0, 0, 0]
ajoute("ordres : pas deux fois ; fichier tronqué, trop gros ou hors forme ignoré (T6)", "un identifiant gardé ne se garde ni ne se refuse deux fois ; tronqué, sans fin de ligne, plus de 64 Kio, type, identifiant, date ou champs hors forme : rien de joué, fichier effacé, une ligne ; vide : rien", f"{G.get('t6')} ; {G.get('t6b')} ; vide {G.get('vide')}", ok)
ok = G.get("t7") == ["mise a jour installee", "agent-maj", "i2 rrlog", 1]
ajoute("ordres : deux ordres gardés, l'agent-maj installe (T7)", "l'installation ferme le canal : le second reste gardé pour le nouveau code", G.get("t7"), ok)
dg2 = tempfile.mkdtemp(prefix="rrgardes_")
TMPS.append(dg2)
rc_c, _ = essai_gardes(dg2, "coupe")
_, V = essai_gardes(dg2, "reprise")
ok = rc_c == 9 and V.get("avant") == ["c2 agent-version"] and V.get("joues") == [] and V.get("postes") == 1 and V.get("apres") == []
ajoute("ordres : un passage coupé entre le retrait et la fin de l'ordre (T4)", "le passage meurt pendant l'ordre gardé : il n'est plus dans le fichier, il n'est pas rejoué ; le suivant l'est", f"rc {rc_c} ; {V}", ok)

# de bout en bout : « ordres » false efface le fichier sans rien jouer ; une mise a jour installee par un ordre garde
s = serveur()
m = Monde(s, ordres=False)
m.appel_recent()
ecrire(m.chemin_gardes(), ("ordre-1\trrlog\t%s\n" % time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())).encode())
m.rrlog("rr_20261219-110000_A.rrlog", age_s=60, finir=False)
r = m.lancer()
ajoute("ordres : « ordres » à false efface les ordres gardés (T7)", "le fichier est effacé, rien n'est joué, aucun GET ni POST", f"rc {r.rc} ; fichier {m.gardes()} ; GET {len(gets(s))} ; {s.resultats()}",
       r.rc == 0 and m.gardes() is None and not gets(s) and not s.resultats())
s.arreter()

s = serveur()
rel = Release(NOUVELLE, s.port)
s.servir(rel.chemin, rel.zip)
s.regler_version(json=reponse_version(NOUVELLE, rel.sha, "automatique"))
s.poser_ordres({"statut": 404})
m = Monde(s, cfg={"maj_mode": "automatique"})
m.appel_recent()
ecrire(m.chemin_gardes(), "".join("ordre-%d\t%s\t%s\n" % (i, t_, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())) for i, t_ in ((1, "agent-maj"), (2, "agent-version"))).encode())
r = m.lancer()
j1 = un_resultat(s, 1)
ok = (r.rc == 0 and j1 == {"statut": "fait", "detail": "installee", "version": NOUVELLE} and m.installee() == NOUVELLE and m.gardes() == [("ordre-2", "agent-version")] and not gets(s)
      and m.lignes_ordres()[-1] == "canal ferme : 1 appels, 1 ordres (mise a jour installee)")
ajoute("ordres : un agent-maj gardé qui installe, de bout en bout (T7)", "joué avant le premier GET, il installe : « fait », « installee » ; aucun GET ; l'ordre suivant reste gardé ; l'archive n'a pas écrit le fichier",
       f"rc {r.rc} ; {s.resultats()} ; fichier {m.gardes()} ; GET {len(gets(s))} ; {m.lignes_ordres()}", ok)
s.arreter()


# ================================================================== le secret (C6)
corps_vus = [json.dumps(x["json"]) for sv in SERVEURS for x in sv.recus if x.get("json") is not None]
journaux = "\n".join(JOURNAUX)
fuite_jeton = JETON in journaux or any(JETON in c for c in corps_vus)
fuite_chemin = sorted({c for c in CHEMINS if c in journaux or any(c in b for b in corps_vus)})
fuite_barre = [b for b in corps_vus if "\\\\" in b or "/tmp" in b or "/home" in b or ".rrlog" in b]
non_ascii_journal = [l for l in journaux.splitlines() if any(ord(ch) > 126 for ch in l) and "\tordres\t" in l]
details_longs = [b for b in corps_vus if len(json.loads(b).get("detail", "")) > 200]
ajoute("ordres : le jeton et les chemins ne sortent jamais (C6)", "dans tout ce que le banc a lu (journal, sortie de la passe) ni le jeton ni un chemin du monde ; dans tous les POST reçus (détail, version) ni le jeton ni un chemin ni un nom de fichier ; les lignes « ordres » du journal sont en ASCII ; un détail fait 200 caractères au plus",
       f"{len(JOURNAUX)} journaux et {len(corps_vus)} corps relus ; jeton : {fuite_jeton} ; chemins : {fuite_chemin or 'aucun'} ; barres ou noms de fichier dans un détail : {fuite_barre or 'aucun'} ; lignes non ASCII : {len(non_ascii_journal)} ; détails trop longs : {len(details_longs)}",
       not fuite_jeton and not fuite_chemin and not fuite_barre and not non_ascii_journal and not details_longs and len(corps_vus) >= 20)


# ================================================================== sortie
def sortie():
    for d in TMPS:
        shutil.rmtree(d, ignore_errors=True)
    print("| porte | attendu | mesure | verdict |\n|---|---|---|---|")
    for p_, a_, m_, v_ in lignes:
        print(f"| {p_} | {a_} | {m_} | {v_} |")
    nb = sum(1 for l in lignes if l[3] != "OK")
    print(f"\n{len(lignes) - nb} porte(s) OK, {nb} ecart(s) ; {NB_PASSES[0]} passes de l'envoi.")
    sys.exit(1 if nb else 0)


sortie()
