#!/usr/bin/env python3
"""Banc de l'envoi (versions 0.2.0 et 1.1.0) : joue chaque scenario contre un faux serveur et imprime le tableau.

Usage : python3 -B portes_envoi.py            (PWSH = chemin de pwsh, par defaut `pwsh`)
Chaque scenario vit dans un dossier temporaire neuf : <monde>/script (une copie du script d'envoi : journal et verrou y
naissent), <monde>/rrlog (les .rrlog fabriques, dates de derniere ecriture posees), <monde>/cwd et <monde>/autre (leurres :
si le script ecrivait ailleurs, le banc le verrait). PowerShell est lance avec un environnement vide (pas de proxy, pas de
secret) et un HOME hors du monde. Code de sortie : 1 s'il reste au moins un ecart.
"""
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse

ici = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ici)
from faux_serveur import FauxServeur  # noqa: E402

RACINE = os.path.dirname(os.path.dirname(ici))
ENVOI = os.environ.get("ENVOI") or os.path.join(RACINE, "envoi")      # ENVOI=<dossier> : jouer une autre copie de envoi/ (mutations)
SCRIPT = os.path.join(ENVOI, "readyroom_envoi.ps1")
INSTALLEUR = os.path.join(ENVOI, "installer_envoi.ps1")
CALQUE = os.path.join(ENVOI, "readyroom_calque.ps1")        # le module du calque Battleground (1.4.0)
ORDRES = os.path.join(ENVOI, "readyroom_ordres.ps1")        # le module du canal des demandes de la Ready Room (1.7.0)
ETAT = os.path.join(ENVOI, "readyroom_etat.ps1")           # le module de l'etat du serveur (1.8.0)
DIAG = os.path.join(ENVOI, "readyroom_diagnostic.ps1")     # le rapport de diagnostic (1.10.0)
EXEMPLE = os.path.join(ENVOI, "readyroom_envoi.exemple.json")
PWSH = os.environ.get("PWSH") or "pwsh"
JETON = "JETON-DU-BANC-0123456789"
ROUTE = "/api/agent/rrlog"
MAINTENANT = time.time()

lignes = []         # (porte, attendu, mesure, verdict)
VIOLATIONS = []     # ce que le script a touche hors de ses droits (porte « ce qu'il touche »)
REQUETES_MAUVAISES = []
NB_PASSES = [0]
TMPS = []


def ajoute(porte, attendu, mesure, ok):
    lignes.append((porte, attendu, str(mesure), "OK" if ok else "ECART"))


# ------------------------------------------------------------------ fabrication
def contenu_rrlog(joueur=True, finir=True, n_p=400, graine=0, deconnexion_seule=False, partie=None, reprise=False):
    """partie : None = enregistrement d'une seule partie ; (n, derniere) = partie n d'un enregistrement coupe (version 1.1.0)."""
    num = partie[0] if partie else 1
    L = ["H\trrlog\t5\t1.1.0\tMission é test\tCaucasus\t1985-06-15\t28800\t2026-11-10T20:00:00Z\trr_20261110-200000_Mission\t%d" % num]
    if joueur:
        L.append("J\t5.000\t2026-11-10T20:00:05Z\t%s\t2\tPilote é\tucid-0001\t2\t" % ("reprise" if reprise else "connexion"))
    L.append("J\t10.000\t2026-11-10T20:00:10Z\tslot\t2\tPilote é\tucid-0001\t2\tEagle-1-1")
    if deconnexion_seule:
        L.append("J\t20.000\t2026-11-10T20:00:20Z\tdeconnexion\t2\tPilote é\tucid-0001\t2\tEagle-1-1")
    for i in range(n_p):
        L.append(f"P\t{i}.000\t{16777472 + i % 50}\t{100 + i}\t{graine}\t5000\t{i % 360}\t150.0")
    if finir:
        coupe = bool(partie) and not partie[1]
        L.append("F\t2026-11-10T21:00:00Z\t3600.000\t%s\tH=1,C=9,J=2,O=0,P=%d,E=0,D=0,S=60,Z=0,M=0,A=0\t%s" % ("partie" if coupe else "fin", n_p, "vide" if coupe else ""))
    return ("\n".join(L) + "\n").encode("utf-8")


def pose_age(chemin, secondes):
    t = MAINTENANT - secondes
    os.utime(chemin, (t, t))


def ecrit(chemin, octets, age_s=None):
    with open(chemin, "wb") as f:
        f.write(octets)
    if age_s is not None:
        pose_age(chemin, age_s)
    return octets


MIN, H, J = 60, 3600, 86400


def instantane(racine):
    d = {}
    for dp, dn, fn in os.walk(racine):
        for n in dn:
            d[os.path.relpath(os.path.join(dp, n), racine)] = ("d",)
        for n in fn:
            p = os.path.join(dp, n)
            st = os.stat(p)
            d[os.path.relpath(p, racine)] = ("f", st.st_size, st.st_mtime_ns, hashlib.sha1(open(p, "rb").read()).hexdigest())
    return d


def audit(avant, apres, purge_jours=30.0):
    """Ce qui a change entre deux instantanes du monde, hors de ce que le cadrage (§3.5) permet au script."""
    viol = []
    limite = MAINTENANT - purge_jours * J
    for rel in sorted(set(avant) | set(apres)):
        a, b = avant.get(rel), apres.get(rel)
        if a == b:
            continue
        dossier, _, nom = rel.partition(os.sep)
        parts_ = rel.split(os.sep)
        if len(parts_) == 5 and parts_[0] == "saved" and parts_[2] == "Logs" and parts_[3] == "ReadyRoom":
            dossier, nom = "rrlog", parts_[4]            # les dossiers des instances : memes droits que le dossier des .rrlog
            avant_k = lambda x: avant.get(os.path.join("saved", parts_[1], "Logs", "ReadyRoom", x))
        else:
            avant_k = lambda x: avant.get(os.path.join("rrlog", x))
        etat = "cree" if a is None else ("supprime" if b is None else "modifie")
        if dossier == "script" and os.sep not in nom:
            if nom in ("readyroom_envoi.log", "readyroom_envoi.log.1", "readyroom_envoi.verrou"):
                continue
        elif dossier == "rrlog" and os.sep not in nom:
            if etat == "cree" and re.fullmatch(r".+\.rrlog\.(envoye|sansjoueur|refuse)", nom):
                continue
            if etat == "supprime":
                m = re.fullmatch(r"(.+\.rrlog)\.(envoye|sansjoueur|refuse)", nom)
                if m and a[2] / 1e9 < limite:
                    continue                                   # un marqueur plus vieux que purge_jours
                if nom.endswith(".rrlog"):
                    vieux = [mk for mk in (avant_k(nom + "." + x) for x in ("envoye", "sansjoueur", "refuse"))
                             if mk and mk[2] / 1e9 < limite]
                    if vieux:
                        continue                               # le .rrlog d'un marqueur plus vieux que purge_jours
        viol.append(f"{rel} {etat}")
    return viol


class Resultat:
    def __init__(self, rc, sortie, duree, err=""):
        self.rc, self.sortie, self.duree, self.err = rc, sortie, duree, err


class Monde:
    def __init__(self, serveur=None, **cfg):
        self.racine = tempfile.mkdtemp(prefix="rrenvoi_")
        TMPS.append(self.racine)
        self.monde = os.path.join(self.racine, "monde")
        self.script_dir = os.path.join(self.monde, "script")
        self.rr = os.path.join(self.monde, "rrlog")
        self.cwd = os.path.join(self.monde, "cwd")
        self.autre = os.path.join(self.monde, "autre")
        self.saved = os.path.join(self.monde, "saved")      # version 1.1.0 : la racine Saved Games, ses instances
        self.home = os.path.join(self.racine, "home")
        for d in (self.script_dir, self.rr, self.cwd, self.autre, self.home, os.path.join(self.home, "tmp")):
            os.makedirs(d)
        shutil.copy(SCRIPT, self.script_dir)
        self.script = os.path.join(self.script_dir, "readyroom_envoi.ps1")
        with open(os.path.join(self.cwd, "leurre.txt"), "w") as f:
            f.write("leurre\n")
        with open(os.path.join(self.autre, "leurre.txt"), "w") as f:
            f.write("leurre\n")
        self.serveur = serveur
        self.config_json = os.path.join(self.script_dir, "readyroom_envoi.json")
        self.ecrire_config(**cfg)
        self.purge_jours = 30.0

    def ecrire_config(self, **kw):
        # depuis la 1.9.0 une clé « ordres » ou « etat » absente vaut true : ce banc les écrit à false (surcharge par kw)
        cfg = {"adresse": self.serveur.adresse if self.serveur else "http://127.0.0.1:9" + ROUTE, "jeton": JETON, "dossier": self.rr, "ordres": False, "etat": False}
        cfg.update(kw)
        cfg = {k: v for k, v in cfg.items() if v is not None}
        with open(self.config_json, "w", encoding="utf-8") as f:
            json.dump(cfg, f)

    def env(self):
        return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.home, "TMPDIR": os.path.join(self.home, "tmp"),
                "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1",
                "LANG": "C.UTF-8"}

    def commande(self, mode):
        c = [PWSH, "-NoProfile", "-NonInteractive", "-File", self.script]
        if mode != "periodique":
            c += ["-Mode", mode]
        return c

    def lancer(self, mode="periodique"):
        avant = instantane(self.monde)
        t0 = time.monotonic()
        p = subprocess.run(self.commande(mode), cwd=self.cwd, env=self.env(), capture_output=True, timeout=300)
        r = Resultat(p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace"), time.monotonic() - t0, p.stderr.decode("utf-8", "replace"))
        self._apres(avant)
        return r

    def lancer_async(self, mode="periodique"):
        self._avant_async = instantane(self.monde)
        return subprocess.Popen(self.commande(mode), cwd=self.cwd, env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def finir_async(self, procs):
        res = []
        for p in procs:
            out, _ = p.communicate(timeout=300)
            res.append(Resultat(p.returncode, out.decode("utf-8", "replace"), 0))
        self._apres(self._avant_async)
        return res

    def _apres(self, avant):
        NB_PASSES[0] += 1
        VIOLATIONS.extend(f"[{NB_PASSES[0]}] {v}" for v in audit(avant, instantane(self.monde), self.purge_jours))
        if self.serveur:
            for rec in self.serveur.recus:
                if rec["methode"] != "POST" or rec["chemin"] != ROUTE:
                    REQUETES_MAUVAISES.append(f"{rec['methode']} {rec['chemin']}")

    def instance(self, nom, rr=True):
        """Une instance <saved>\\<nom>\\Logs[\\ReadyRoom] ; rend le dossier des enregistrements (ou de Logs si rr est faux)."""
        d = os.path.join(self.saved, nom, "Logs", "ReadyRoom") if rr else os.path.join(self.saved, nom, "Logs")
        os.makedirs(d, exist_ok=True)
        return d

    def marqueur_dans(self, dossier, nom, suffixe):
        p = os.path.join(dossier, nom + "." + suffixe)
        return open(p, encoding="utf-8").read() if os.path.exists(p) else None

    def marqueurs_de(self, dossier):
        return sorted(n for n in os.listdir(dossier) if re.search(r"\.rrlog\.(envoye|sansjoueur|refuse)$", n))

    def lignes_journal(self):
        """[(date, mode, fichier, texte)] du journal."""
        res = []
        for l in self.journal().splitlines():
            c = l.split("\t")
            if len(c) >= 4:
                res.append((c[0], c[1], c[2], "\t".join(c[3:])))
        return res

    # ---- aides de lecture
    def marqueur(self, nom, suffixe):
        p = os.path.join(self.rr, nom + "." + suffixe)
        return open(p, encoding="utf-8").read() if os.path.exists(p) else None

    def marqueurs(self):
        return sorted(n for n in os.listdir(self.rr) if re.search(r"\.rrlog\.(envoye|sansjoueur|refuse)$", n))

    def journal(self, suffixe=""):
        p = os.path.join(self.script_dir, "readyroom_envoi.log" + suffixe)
        return open(p, encoding="utf-8", errors="replace").read() if os.path.exists(p) else ""

    def tout_le_texte(self):
        """Tout ce que le script a pu ecrire, hors configuration : journal(s), marqueurs."""
        t = self.journal() + self.journal(".1")
        for n in self.marqueurs():
            t += open(os.path.join(self.rr, n), encoding="utf-8", errors="replace").read()
        return t


def serveur(**kw):
    s = FauxServeur(jeton=JETON)
    s.regler(**kw)
    s.demarrer()
    return s


def sha(b):
    return hashlib.sha256(b).hexdigest()


def pwsh_json(argv, timeout=120):
    p = subprocess.run([PWSH, "-NoProfile", "-NonInteractive"] + argv, capture_output=True, timeout=timeout,
                       env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tempfile.gettempdir(), "DOTNET_NOLOGO": "1",
                            "POWERSHELL_TELEMETRY_OPTOUT": "1"})
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")


# ================================================================== analyse statique
def ast(chemin):
    rc, out = pwsh_json(["-File", os.path.join(ici, "analyse_ast.ps1"), chemin])
    return json.loads(out)


A_MAIN, A_INST = ast(SCRIPT), ast(INSTALLEUR)
T_MAIN, T_INST = open(SCRIPT, "rb").read(), open(INSTALLEUR, "rb").read()
CALQUE_PRESENT = os.path.exists(CALQUE)
A_CAL = ast(CALQUE) if CALQUE_PRESENT else {"erreurs": ["module absent"], "types": [], "params": [], "commandes": [], "fonctions": [], "jetons": [], "clean": False, "textes": {}}
T_CAL = open(CALQUE, "rb").read() if CALQUE_PRESENT else b""
ORDRES_PRESENT = os.path.exists(ORDRES)
A_ORD = ast(ORDRES) if ORDRES_PRESENT else {"erreurs": ["module absent"], "types": [], "params": [], "commandes": [], "fonctions": [], "jetons": [], "clean": False, "textes": {}}
T_ORD = open(ORDRES, "rb").read() if ORDRES_PRESENT else b""
ETAT_PRESENT = os.path.exists(ETAT)
A_ETAT = ast(ETAT) if ETAT_PRESENT else {"erreurs": ["module absent"], "types": [], "params": [], "commandes": [], "fonctions": [], "jetons": [], "clean": False, "textes": {}}
T_ETAT = open(ETAT, "rb").read() if ETAT_PRESENT else b""
DIAG_PRESENT = os.path.exists(DIAG)
A_DIAG = ast(DIAG) if DIAG_PRESENT else {"erreurs": ["module absent"], "types": [], "params": [], "commandes": [], "fonctions": [], "jetons": [], "clean": False, "textes": {}}
T_DIAG = open(DIAG, "rb").read() if DIAG_PRESENT else b""

ajoute("syntaxe", "le parseur de PowerShell lit les deux scripts et les modules du calque, du canal des demandes, de l'état et du diagnostic sans erreur",
       f"readyroom_envoi.ps1 : {len(A_MAIN['erreurs'])} erreur(s) ; installer_envoi.ps1 : {len(A_INST['erreurs'])} erreur(s) ; readyroom_calque.ps1 : {len(A_CAL['erreurs'])} erreur(s) ; readyroom_ordres.ps1 : {len(A_ORD['erreurs'])} erreur(s) ; readyroom_etat.ps1 : {len(A_ETAT['erreurs'])} erreur(s) ; readyroom_diagnostic.ps1 : {len(A_DIAG['erreurs'])} erreur(s)",
       not A_MAIN["erreurs"] and not A_INST["erreurs"] and not A_CAL["erreurs"] and not A_ORD["erreurs"] and not A_ETAT["erreurs"] and not A_DIAG["erreurs"])

PS7_TYPES = {"TernaryExpressionAst", "PipelineChainAst", "NullConditionalMemberAccessAst", "NullConditionalIndexExpressionAst"}
PS7_JETONS = {"QuestionQuestion", "QuestionQuestionEquals", "QuestionDot", "QuestionLBracket", "AndAnd", "OrOr", "Question"}
PS7_PARAMS = {"Parallel", "SkipCertificateCheck", "SkipHttpErrorCheck", "AsHashtable", "AsByteStream", "Depth", "ThrottleLimit",
              "NoProxy", "SslProtocol", "Authentication", "Token", "ResponseHeadersVariable"}
PS7_TEXTE = [r"ToHexString", r"HashData", r"\[(System\.)?IO\.Path\]::Join\(", r"GetRelativePath", r"\$IsWindows", r"\$IsLinux",
             r"\$IsMacOS", r"\$IsCoreCLR", r"\$PSStyle", r"Get-Error", r"Join-String", r"Test-Json", r"utf8NoBOM", r"::Move\([^)]*,[^)]*,"]
mauvais = []
for nom, a, t in (("envoi", A_MAIN, T_MAIN), ("installateur", A_INST, T_INST), ("calque", A_CAL, T_CAL), ("ordres", A_ORD, T_ORD), ("etat", A_ETAT, T_ETAT), ("diagnostic", A_DIAG, T_DIAG)):
    for k in sorted(PS7_TYPES & set(a["types"])):
        mauvais.append(f"{nom} : {k}")
    for k in sorted(PS7_JETONS & set(a["jetons"])):
        mauvais.append(f"{nom} : jeton {k}")
    for k in sorted(PS7_PARAMS & set(a["params"])):
        mauvais.append(f"{nom} : -{k}")
    if a["clean"]:
        mauvais.append(f"{nom} : bloc clean")
    txt = t.decode("utf-8")
    for rx in PS7_TEXTE:
        if re.search(rx, txt):
            mauvais.append(f"{nom} : {rx}")
    if not all(b < 128 for b in t):
        mauvais.append(f"{nom} : octet hors ASCII (PowerShell 5.1 lit un fichier sans BOM dans la page de code du systeme)")
    if t.startswith(b"\xef\xbb\xbf"):
        mauvais.append(f"{nom} : BOM")
ajoute("5.1", "l'arbre syntaxique des deux scripts et des modules du calque, du canal des demandes, de l'état et du diagnostic n'a aucune construction propre à PowerShell 7 (ni ?? ?. ternaire && || -Parallel -SkipCertificateCheck -SkipHttpErrorCheck…), ni API .NET absente de 5.1, et le texte est en ASCII pur",
       "aucune" if not mauvais else "; ".join(mauvais), not mauvais)

# ================================================================== envoyé / déjà reçu
s = serveur()
m = Monde(s)
nom = "rr_20261110-200000_Mission.rrlog"
corps = ecrit(os.path.join(m.rr, nom), contenu_rrlog(graine=1), age_s=2 * MIN)
r = m.lancer()
rec = s.recus[0] if s.recus else None
mk = m.marqueur(nom, "envoye")
champs = mk.split() if mk else []
h = rec["entetes"] if rec else {}
ok = (r.rc == 0 and len(s.recus) == 1 and rec["code"] == 201 and mk is not None and len(champs) == 3
      and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", champs[0]) and champs[1] == "201" and champs[2] == sha(corps)
      and rec["decompresse"] == corps and h.get("X-RR-Sha256") == sha(corps) and h.get("Content-Type") == "application/gzip"
      and h.get("Authorization") == "Bearer " + JETON and rec["methode"] == "POST"
      and urllib.parse.unquote(h.get("X-RR-Fichier", "")) == nom)
ajoute("envoyé", "un fichier fini (F) avec une J connexion : 201, marqueur .envoye (avec le sha256) ; le corps reçu, décompressé, est le fichier à l'octet ; X-RR-Sha256 juste ; Content-Type et Authorization justes",
       f"rc {r.rc} ; {len(s.recus)} requête(s), code {rec['code'] if rec else None} ; marqueur {mk.split()[1:] if mk else None} ; corps identique à l'octet : {bool(rec) and rec['decompresse'] == corps} ; "
       f"sha256 juste : {h.get('X-RR-Sha256') == sha(corps)} ; Content-Type {h.get('Content-Type')} ; Authorization juste : {h.get('Authorization') == 'Bearer ' + JETON}", ok)

# déjà reçu : le même fichier, marqueur retiré
os.remove(os.path.join(m.rr, nom + ".envoye"))
s.vider()
r = m.lancer()
rec = s.recus[0] if s.recus else None
mk = m.marqueur(nom, "envoye")
ok = r.rc == 0 and len(s.recus) == 1 and rec["code"] == 200 and mk is not None and mk.split()[1] == "200" and mk.split()[2] == sha(corps)
ajoute("déjà reçu", "le même fichier, marqueur retiré : 200, marqueur .envoye",
       f"rc {r.rc} ; code {rec['code'] if rec else None} ; marqueur {mk.split()[1:] if mk else None}", ok)
s.arreter()

# ================================================================== en cours
s = serveur()
m = Monde(s)
a = "rr_20261110-200000_EnCours.rrlog"
ecrit(os.path.join(m.rr, a), contenu_rrlog(finir=False, graine=2), age_s=5)
r = m.lancer()
n1, mq1 = len(s.recus), m.marqueurs()
pose_age(os.path.join(m.rr, a), 14 * MIN)
r2 = m.lancer()
n14, mq14 = len(s.recus), m.marqueurs()
pose_age(os.path.join(m.rr, a), 16 * MIN)
r3 = m.lancer()
n16, mq16 = len(s.recus), m.marqueurs()
ok = (r.rc == r2.rc == r3.rc == 0 and n1 == 0 and not mq1 and n14 == 0 and not mq14 and n16 == 1 and mq16 == [a + ".envoye"])
ajoute("en cours", "un fichier sans F, écrit à l'instant : rien d'envoyé, aucun marqueur ; le même, daté de 16 min : envoyé",
       f"à l'instant : {n1} requête, marqueurs {mq1} ; à 14 min : {n14} requête, marqueurs {mq14} ; à 16 min : {n16} requête, marqueurs {mq16}", ok)
s.arreter()

# ================================================================== sans joueur
s = serveur()
m = Monde(s)
a = "rr_20261110-200000_SansJoueur.rrlog"
ecrit(os.path.join(m.rr, a), contenu_rrlog(joueur=False, deconnexion_seule=True, graine=3), age_s=2 * MIN)
r = m.lancer()
mk = m.marqueur(a, "sansjoueur")
champs = mk.split() if mk else []
ok = (r.rc == 0 and not s.recus and m.marqueurs() == [a + ".sansjoueur"] and len(champs) == 2 and champs[1] == "-")
ajoute("sans joueur", "un fichier fini sans J connexion (avec des J slot) : marqueur .sansjoueur, rien d'envoyé",
       f"rc {r.rc} ; {len(s.recus)} requête ; marqueurs {m.marqueurs()} ; contenu {champs[1:] if champs else None}", ok)
s.arreter()

# une partie coupee par duree en pleine seance n'a que des J reprise : elle part (addendum 3)
s = serveur()
m = Monde(s)
a = "rr_20261110-200000_Reprise_2.rrlog"
ecrit(os.path.join(m.rr, a), contenu_rrlog(joueur=True, reprise=True, graine=4, partie=(2, True)), age_s=2 * MIN)
r = m.lancer()
mk = m.marqueur(a, "envoye")
ok = r.rc == 0 and len(s.recus) == 1 and m.marqueurs() == [a + ".envoye"] and not m.marqueur(a, "sansjoueur")
ajoute("sans joueur : reprise", "une partie 2 finie dont les seules J de joueur sont des reprise (aucune connexion) : elle part, marqueur .envoye, pas .sansjoueur",
       f"rc {r.rc} ; {len(s.recus)} requête ; marqueurs {m.marqueurs()}", ok)
s.arreter()

# ================================================================== jeton refusé
FAUX = "FAUX-JETON-SECRET-9876543210"
s = serveur()
m = Monde(s, jeton=FAUX)
ecrit(os.path.join(m.rr, "rr_20261110-200000_A.rrlog"), contenu_rrlog(graine=4), age_s=3 * H)
ecrit(os.path.join(m.rr, "rr_20261110-200000_B.rrlog"), contenu_rrlog(graine=5), age_s=2 * H)
r = m.lancer()
fuite = []
for ou, t in (("sortie", r.sortie), ("journal", m.tout_le_texte())):
    if FAUX in t or JETON in t:
        fuite.append(ou)
for dp, _, fn in os.walk(m.monde):
    for n in fn:
        if n != "readyroom_envoi.json" and not n.endswith(".rrlog"):
            if FAUX.encode() in open(os.path.join(dp, n), "rb").read():
                fuite.append(n)
ok = (r.rc == 0 and len(s.recus) == 1 and s.recus[0]["code"] == 401 and urllib.parse.unquote(s.recus[0]["entetes"]["X-RR-Fichier"]).endswith("_A.rrlog")
      and not m.marqueurs() and not fuite)
ajoute("jeton refusé", "deux fichiers finis, jeton faux : 401 sur le premier, le second n'est pas tenté, aucun marqueur ; le jeton n'est ni au journal ni dans la sortie",
       f"rc {r.rc} ; {len(s.recus)} requête(s), code {s.recus[0]['code'] if s.recus else None} sur {urllib.parse.unquote(s.recus[0]['entetes']['X-RR-Fichier']) if s.recus else None} ; marqueurs {m.marqueurs()} ; jeton retrouvé dans : {fuite or 'nulle part'}", ok)
s.arreter()

# ================================================================== panne
s = serveur(statut=500)
m = Monde(s)
a = "rr_20261110-200000_Panne.rrlog"
corps = ecrit(os.path.join(m.rr, a), contenu_rrlog(graine=6), age_s=2 * MIN)
r1 = m.lancer()
n500, mq500 = len(s.recus), m.marqueurs()
s.regler(statut=None, coupe=True)
r1b = m.lancer()
ncoupe, mqcoupe = len(s.recus) - n500, m.marqueurs()
s.regler(coupe=False)
s.arreter()
r2 = m.lancer()
mq_muet = m.marqueurs()
s.demarrer()
n_avant = len(s.recus)
r3 = m.lancer()
ok = (r1.rc == r1b.rc == r2.rc == r3.rc == 0 and n500 == 1 and not mq500 and ncoupe == 1 and not mqcoupe and not mq_muet
      and len(s.recus) - n_avant == 1 and s.recus[-1]["code"] == 201 and m.marqueurs() == [a + ".envoye"] and s.recus[-1]["decompresse"] == corps)
ajoute("panne", "serveur qui répond 500, puis qui coupe la connexion, puis qui n'écoute pas : aucun marqueur ; à la passe suivante, serveur réparé : envoyé",
       f"500 : {n500} requête, marqueurs {mq500} ; coupé : {ncoupe} requête, marqueurs {mqcoupe} ; muet : marqueurs {mq_muet} ; réparé : {len(s.recus) - n_avant} requête, code {s.recus[-1]['code']}, marqueurs {m.marqueurs()}", ok)
s.arreter()

# ================================================================== refusé
det, ok = [], True
for statut in (422, 413):
    s = serveur(statut=statut)
    m = Monde(s)
    a = f"rr_20261110-200000_Refuse{statut}.rrlog"
    ecrit(os.path.join(m.rr, a), contenu_rrlog(graine=7), age_s=2 * MIN)
    r1 = m.lancer()
    mk = m.marqueur(a, "refuse")
    n1 = len(s.recus)
    r2 = m.lancer()
    n2 = len(s.recus)
    c = mk.split() if mk else []
    ok_ = r1.rc == r2.rc == 0 and n1 == 1 and n2 == 1 and m.marqueurs() == [a + ".refuse"] and len(c) == 2 and c[1] == str(statut)
    ok = ok and ok_
    det.append(f"{statut} : {n1} requête puis {n2} après la passe suivante, marqueur {c[1:] if c else None}")
    s.arreter()
ajoute("refusé", "serveur qui répond 422 (et 413) : marqueur .refuse ; à la passe suivante, rien n'est renvoyé", " ; ".join(det), ok)

# ================================================================== purge
s = serveur()
m = Monde(s)
attendus_supprimes, attendus_gardes = [], []
base_n = 0
for suffixe in ("envoye", "sansjoueur", "refuse"):
    for jours, supprime in ((31, True), (29, False)):
        base_n += 1
        nom_ = f"rr_20261001-0000{base_n:02d}_{suffixe}{jours}.rrlog"
        ecrit(os.path.join(m.rr, nom_), contenu_rrlog(graine=10 + base_n), age_s=2 * H)
        mkp = os.path.join(m.rr, nom_ + "." + suffixe)
        ecrit(mkp, b"2026-10-01T00:00:00Z 201 x\n", age_s=jours * J)
        (attendus_supprimes if supprime else attendus_gardes).append(nom_)
# le .rrlog sans marqueur daté de 40 jours : envoyé, jamais supprimé
sans = "rr_20261001-000099_SansMarqueur40.rrlog"
corps40 = ecrit(os.path.join(m.rr, sans), contenu_rrlog(graine=99), age_s=40 * J)
# leurres : ni sous-dossier, ni autre extension, ni faux marqueur
os.makedirs(os.path.join(m.rr, "sous"))
leurres = [os.path.join("sous", "x.rrlog"), os.path.join("sous", "x.rrlog.envoye"), "notes.txt", "y.rrlog.bak", "autre.envoye", "z.refuse"]
for l in leurres:
    ecrit(os.path.join(m.rr, l), b"leurre\n", age_s=100 * J)
r = m.lancer()
rest = set(os.listdir(m.rr))
supprimes_ok = all(not os.path.exists(os.path.join(m.rr, n)) and not any(os.path.exists(os.path.join(m.rr, n + "." + x)) for x in ("envoye", "sansjoueur", "refuse"))
                   for n in attendus_supprimes)
gardes_ok = all(os.path.exists(os.path.join(m.rr, n)) and any(os.path.exists(os.path.join(m.rr, n + "." + x)) for x in ("envoye", "sansjoueur", "refuse"))
                for n in attendus_gardes)
leurres_ok = all(os.path.exists(os.path.join(m.rr, l)) for l in leurres)
sans_ok = os.path.exists(os.path.join(m.rr, sans)) and os.path.exists(os.path.join(m.rr, sans + ".envoye"))
ok = (r.rc == 0 and supprimes_ok and gardes_ok and leurres_ok and sans_ok and len(s.recus) == 1 and s.recus[0]["decompresse"] == corps40)
ajoute("purge", "marqueurs (.envoye, .sansjoueur, .refuse) datés de 31 et 29 jours, un .rrlog sans marqueur daté de 40 jours : 31 j, .rrlog et marqueur supprimés ; 29 j, gardés ; le .rrlog sans marqueur n'est pas supprimé (il est envoyé) ; leurres (sous-dossier, .txt, .bak, faux marqueurs) intacts",
       f"rc {r.rc} ; 31 j supprimés ({len(attendus_supprimes)} paires) : {supprimes_ok} ; 29 j gardés ({len(attendus_gardes)} paires) : {gardes_ok} ; sans marqueur à 40 j : conservé et envoyé ({len(s.recus)} requête) : {sans_ok} ; leurres intacts : {leurres_ok}", ok)
s.arreter()

# ================================================================== ordre
s = serveur()
m = Monde(s)
ordre_att = ["rr_c.rrlog", "rr_a.rrlog", "rr_b.rrlog"]       # du plus ancien au plus récent ; l'ordre alphabétique est autre
for k, n_ in enumerate(ordre_att):
    ecrit(os.path.join(m.rr, n_), contenu_rrlog(graine=20 + k), age_s=(3 - k) * H)
r = m.lancer()
recus = [urllib.parse.unquote(x["entetes"]["X-RR-Fichier"]) for x in s.recus]
ok = r.rc == 0 and recus == ordre_att and all(x["code"] == 201 for x in s.recus)
ajoute("ordre", "trois fichiers finis : envoyés du plus ancien au plus récent", f"rc {r.rc} ; reçus dans l'ordre {recus} (attendu {ordre_att})", ok)
s.arreter()

# ================================================================== extinction
import fcntl  # noqa: E402

s = serveur()
m = Monde(s)
libre, tenu = "rr_20261110-210000_Libre.rrlog", "rr_20261110-210000_Tenu.rrlog"
ecrit(os.path.join(m.rr, libre), contenu_rrlog(finir=False, graine=30), age_s=5)
ecrit(os.path.join(m.rr, tenu), contenu_rrlog(finir=False, graine=31), age_s=5)
detenteur = open(os.path.join(m.rr, tenu), "ab")
fcntl.flock(detenteur, fcntl.LOCK_EX)     # un autre processus (ce banc) tient le fichier ouvert : le partage .NET est un flock sous Linux
r0 = m.lancer("periodique")
n_per = len(s.recus)
r = m.lancer("extinction")
detenteur.close()
envoyes = [urllib.parse.unquote(x["entetes"]["X-RR-Fichier"]) for x in s.recus]
ok = (r0.rc == 0 and r.rc == 0 and n_per == 0 and envoyes == [libre] and m.marqueurs() == [libre + ".envoye"])
ajoute("extinction", "un fichier sans F écrit à l'instant, personne ne l'ouvre ; un autre tenu ouvert en écriture par un autre processus : le premier est envoyé, le second non (et en mode périodique, ni l'un ni l'autre)",
       f"périodique : {n_per} requête ; extinction : envoyés {envoyes}, marqueurs {m.marqueurs()}", ok)
s.arreter()

# ================================================================== borne
s = serveur(retard=6.0)
m = Monde(s, borne_extinction_s=10)
noms = ["rr_20261110-220001_B1.rrlog", "rr_20261110-220002_B2.rrlog", "rr_20261110-220003_B3.rrlog"]
for k, n_ in enumerate(noms):
    ecrit(os.path.join(m.rr, n_), contenu_rrlog(graine=40 + k), age_s=(3 - k) * H)
t_lancement = time.monotonic()
r = m.lancer("extinction")
envoyes = [urllib.parse.unquote(x["entetes"]["X-RR-Fichier"]) for x in s.recus]
debuts = [round(x["t"] - s.recus[0]["t"], 1) for x in s.recus]
# delai du lancement au premier POST (le second envoi ne part que si ce delai reste sous 4 s : 10 - 6)
t_premier = f"{s.recus[0]['t'] - t_lancement:.1f} s du lancement" if s.recus else "aucune requete recue"
ok = (r.rc == 0 and envoyes == noms[:2] and m.marqueurs() == sorted(n_ + ".envoye" for n_ in noms[:2]))
ajoute("borne", "mode extinction, borne_extinction_s = 10, serveur qui répond en 6 s, trois fichiers : deux envoyés, le troisième non tenté",
       f"rc {r.rc} ; durée {r.duree:.1f} s ; requêtes reçues {len(envoyes)} ({', '.join(e[-6:-6 + 2] for e in envoyes)}) à t+{debuts} s ; premier envoi à t₀ = {t_premier} ; marqueurs {[x[-18:] for x in m.marqueurs()]}", ok)
s.arreter()

# ================================================================== tenu ouvert (addendum 2, point 1)
s = serveur()
m = Monde(s)
avec, sans_j = "rr_20261110-230000_TenuAvec.rrlog", "rr_20261110-230000_TenuSans.rrlog"
corps_t = ecrit(os.path.join(m.rr, avec), contenu_rrlog(finir=False, graine=90), age_s=16 * MIN)
ecrit(os.path.join(m.rr, sans_j), contenu_rrlog(joueur=False, finir=False, graine=91), age_s=16 * MIN)
dets = [open(os.path.join(m.rr, n_), "ab") for n_ in (avec, sans_j)]
for d_ in dets:
    fcntl.flock(d_, fcntl.LOCK_EX)         # un autre processus (ce banc) écrit encore : sous Linux, un flock exclusif
r1 = m.lancer()
n_tenu, mq_tenu = len(s.recus), m.marqueurs()
j_tenu = m.journal()
# sous Linux le flock refuse aussi la lecture : « rien d'envoyé » ne prouve donc rien seul ; le journal dit la décision
# (l'ancienne règle, l'âge seul, aurait voulu lire le fichier et écrit « erreur »)
decision_ok = j_tenu.count("en cours : laisse pour une passe suivante") == 2 and "erreur" not in j_tenu
for d_ in dets:
    d_.close()
r2 = m.lancer()
mk_a, mk_b = m.marqueur(avec, "envoye"), m.marqueur(sans_j, "sansjoueur")
ok = (r1.rc == r2.rc == 0 and decision_ok and n_tenu == 0 and not mq_tenu and len(s.recus) == 1 and s.recus[0]["decompresse"] == corps_t
      and mk_a is not None and mk_b is not None and m.marqueurs() == sorted([avec + ".envoye", sans_j + ".sansjoueur"]))
ajoute("tenu ouvert", "un fichier sans F, daté de 16 min, tenu ouvert en écriture par un autre processus : rien d'envoyé, aucun marqueur (ni .sansjoueur pour celui qui n'a pas de J connexion) ; relâché : envoyé (et écarté)",
       f"tenu : {n_tenu} requête, marqueurs {mq_tenu}, journal « en cours » pour les deux : {decision_ok} ; relâché : {len(s.recus)} requête, marqueurs {m.marqueurs()}", ok)
s.arreter()

# ================================================================== verrou illisible (addendum 2, point 2)
det, ok = [], True
for libelle, obstacle in (("verrou", "readyroom_envoi.verrou"), ("journal", "readyroom_envoi.log")):
    s = serveur()
    m = Monde(s)
    ecrit(os.path.join(m.rr, "rr_20261110-200000_Verrou.rrlog"), contenu_rrlog(graine=92), age_s=2 * MIN)
    os.makedirs(os.path.join(m.script_dir, obstacle))      # un dossier à la place du fichier : ni verrou ni journal ne peuvent s'ouvrir
    r = m.lancer()
    ok_ = r.rc == 1 and r.err.strip() != "" and not s.recus and not m.marqueurs() and "une autre passe" not in r.sortie
    ok = ok and ok_
    det.append(f"{libelle} impossible : rc {r.rc}, stderr « {r.err.strip()[:90]} », {len(s.recus)} requête, marqueurs {m.marqueurs()}")
    s.arreter()
ajoute("verrou illisible", "le verrou (puis le journal) ne peut pas s'ouvrir pour une autre raison qu'une violation de partage : sortie 1, message sur la sortie d'erreur, rien d'envoyé (le banc tourne en root : un dossier à la place du fichier, pas un chmod)",
       f"euid {os.geteuid()} ; " + " ; ".join(det), ok)

# ================================================================== 100-continue (addendum 2, point 3)
s = serveur()
m = Monde(s)
ecrit(os.path.join(m.rr, "rr_20261110-200000_E1.rrlog"), contenu_rrlog(graine=93), age_s=3 * H)
ecrit(os.path.join(m.rr, "rr_20261110-200000_E2.rrlog"), contenu_rrlog(graine=94), age_s=2 * H)
r = m.lancer()
tous_expect = len(s.recus) == 2 and all(x["entetes"].get("Expect", "").lower() == "100-continue" for x in s.recus)
s.vider()
m2 = Monde(s, jeton=FAUX)
ecrit(os.path.join(m2.rr, "rr_20261110-200000_E3.rrlog"), contenu_rrlog(graine=95), age_s=2 * H)
r2 = m2.lancer()
rec401 = s.recus[0] if s.recus else None
ok401 = (r2.rc == 0 and len(s.recus) == 1 and rec401["code"] == 401 and rec401.get("avant_corps") and rec401["brut"] == b""
         and rec401["entetes"].get("Expect", "").lower() == "100-continue" and not m2.marqueurs())
s.vider()
s.regler(max_octets=10)
m3 = Monde(s)
nom3 = "rr_20261110-200000_E4.rrlog"
ecrit(os.path.join(m3.rr, nom3), contenu_rrlog(graine=96), age_s=2 * H)
r3 = m3.lancer()
rec413 = s.recus[0] if s.recus else None
ok413 = (r3.rc == 0 and len(s.recus) == 1 and rec413["code"] == 413 and rec413.get("avant_corps") and rec413["brut"] == b""
         and m3.marqueurs() == [nom3 + ".refuse"])
ajoute("100-continue", "le faux serveur voit Expect: 100-continue sur chaque requête ; un 401 et un 413 lui arrivent avant le corps (le script lit le code sans corps envoyé)",
       f"{len(s.recus) if False else 2} requêtes normales, toutes avec Expect : {tous_expect} ; 401 avant le corps : {ok401} ; 413 avant le corps : {ok413} (marqueur {m3.marqueurs()})",
       r.rc == 0 and tous_expect and ok401 and ok413)
s.arreter()

# ================================================================== verrou
s = serveur(retard=4.0)
m = Monde(s)
a = "rr_20261110-200000_Verrou.rrlog"
ecrit(os.path.join(m.rr, a), contenu_rrlog(graine=50), age_s=2 * MIN)
p1 = m.lancer_async()
# la seconde passe ne part que lorsque la premiere tient le verrou et que sa requete est chez le serveur (signal du banc, pas un delai : la requete dure 4 s)
t_limite = time.monotonic() + 90
while len(s.recus) < 1 and p1.poll() is None and time.monotonic() < t_limite:
    time.sleep(0.05)
p2 = m.lancer_async()
res = m.finir_async([p1, p2])
ok = (len(s.recus) == 1 and all(x.rc == 0 for x in res) and m.marqueurs() == [a + ".envoye"] and "une autre passe est en cours" in m.journal())
ajoute("verrou", "deux passes qui se chevauchent (la seconde part quand la première a sa requête chez le serveur, signal du banc), un fichier : un seul envoi",
       f"{len(s.recus)} requête ; codes de sortie {[x.rc for x in res]} ; journal : « une autre passe est en cours » : {'une autre passe est en cours' in m.journal()}", ok)
s.arreter()

# ================================================================== nom
s = serveur()
m = Monde(s)
a = "rr_20261110-213211_Mission é test.rrlog"
corps = ecrit(os.path.join(m.rr, a), contenu_rrlog(graine=60), age_s=2 * MIN)
r = m.lancer()
brut = s.recus[0]["entetes"].get("X-RR-Fichier") if s.recus else None
ok = (r.rc == 0 and brut == "rr_20261110-213211_Mission%20%C3%A9%20test.rrlog" and re.fullmatch(r"[A-Za-z0-9._~%-]+", brut or "") is not None
      and urllib.parse.unquote(brut or "") == a and m.marqueurs() == [a + ".envoye"])
ajoute("nom", "un fichier dont le nom porte un espace et un é : X-RR-Fichier encodé en pourcent, redécodé à l'identique",
       f"rc {r.rc} ; en-tête {brut} ; redécodé identique : {urllib.parse.unquote(brut or '') == a}", ok)
s.arreter()

# ================================================================== adresse
s = serveur()
cas = [
    ("http://exemple.invalide", {"adresse": "http://exemple.invalid/api/agent/rrlog"}),
    ("sans jeton", {"jeton": None}),
    ("sans adresse", {"adresse": None}),
    ("sans dossier", {"dossier": None}),
    ("adresse ftp", {"adresse": "ftp://exemple.invalid/x"}),
    ("http sur localhost sans port", {"adresse": "http://localhost/api"}),
    ("http://127.0.0.1:80@hote", {"adresse": "http://127.0.0.1:80@exemple.invalid/x"}),
    ("jeton avec espace", {"jeton": "deux mots"}),
    ("dossier relatif", {"dossier": "rrlog"}),
    ("dossier absent", {"dossier": "/chemin/qui/n/existe/pas"}),
    ("purge_jours en texte", {"purge_jours": "30"}),
    ("stable_min nul", {"stable_min": 0}),
    ("borne négative", {"borne_extinction_s": -5}),
]
det, ok = [], True
for libelle, kw in cas:
    m = Monde(s, **kw)
    ecrit(os.path.join(m.rr, "rr_20261110-200000_Fini.rrlog"), contenu_rrlog(graine=70), age_s=2 * MIN)
    ecrit(os.path.join(m.rr, "rr_20261001-000000_Vieux.rrlog"), contenu_rrlog(graine=71), age_s=2 * H)
    ecrit(os.path.join(m.rr, "rr_20261001-000000_Vieux.rrlog.envoye"), b"2026-10-01T00:00:00Z 201 x\n", age_s=60 * J)
    avant = instantane(m.rr)
    n0 = len(s.recus)
    r = m.lancer()
    ok_ = r.rc == 2 and len(s.recus) == n0 and instantane(m.rr) == avant and "configuration refusee" in m.journal()
    ok = ok and ok_
    det.append(f"{libelle} : rc {r.rc}{'' if ok_ else ' ECART'}")
# configuration absente, JSON invalide (le jeton y est : il ne doit pas fuir)
m = Monde(s)
os.remove(m.config_json)
r = m.lancer()
ok_abs = r.rc == 2
with open(m.config_json, "w", encoding="utf-8") as f:
    f.write('{"adresse": "https://x.example/r", "jeton": "' + JETON + '", "dossier": ' + json.dumps(m.rr) + ', oups')
r2 = m.lancer()
ok_json = r2.rc == 2 and JETON not in r2.sortie and JETON not in m.journal()
ok = ok and ok_abs and ok_json and not s.recus
det.append(f"fichier absent : rc {r.rc} ; JSON invalide : rc {r2.rc}, jeton ni en sortie ni au journal : {JETON not in r2.sortie + m.journal()}")
ajoute("adresse", "http://exemple.invalid/… ; configuration sans jeton (et douze autres configurations refusées) : code de sortie 2, rien d'envoyé, rien de purgé",
       f"{len(cas) + 2} cas ; {len(s.recus)} requête reçue ; " + " ; ".join(det), ok)
s.arreter()

# ================================================================== journal
s = serveur()
m = Monde(s)
a = "rr_20261110-200000_Journal.rrlog"
ecrit(os.path.join(m.rr, a), contenu_rrlog(graine=80), age_s=2 * MIN)
gros = ("2026-11-10T00:00:00Z\tperiodique\t-\tremplissage " + "x" * 80 + "\n") * 11000
with open(os.path.join(m.script_dir, "readyroom_envoi.log"), "w") as f:
    f.write(gros)
with open(os.path.join(m.script_dir, "readyroom_envoi.log.1"), "w") as f:
    f.write("ANCIEN\n")
taille_avant = os.path.getsize(os.path.join(m.script_dir, "readyroom_envoi.log"))
r = m.lancer()
p1 = os.path.join(m.script_dir, "readyroom_envoi.log.1")
p0 = os.path.join(m.script_dir, "readyroom_envoi.log")
ok = (r.rc == 0 and os.path.exists(p1) and os.path.getsize(p1) == taille_avant and "ANCIEN" not in open(p1).read()
      and os.path.exists(p0) and 0 < os.path.getsize(p0) < 2048 and "envoye 201" in m.journal())
ajoute("journal", "journal amené au-delà de 1 Mo : readyroom_envoi.log.1 existe (l'ancien .1 est remplacé), le nouveau journal est court",
       f"journal de {taille_avant} octets avant ; .log.1 de {os.path.getsize(p1) if os.path.exists(p1) else None} octets ; nouveau journal de {os.path.getsize(p0) if os.path.exists(p0) else None} octets", ok)
s.arreter()

# ================================================================== config commune (extra) : la fonction est la même dans les deux scripts
NOYAU = os.path.join(RACINE, "assistant", "noyau.ps1")          # version 0.2.1 : la même fonction vit aussi dans le noyau de l'assistant
t_main, t_inst = A_MAIN["textes"].get("Get-ConfigurationEnvoi"), A_INST["textes"].get("Get-ConfigurationEnvoi")
t_noyau = ast(NOYAU)["textes"].get("Get-ConfigurationEnvoi") if os.path.exists(NOYAU) else None
identique = t_main is not None and t_main == t_inst and t_main == t_noyau
td = tempfile.mkdtemp(prefix="rrcfg_")
TMPS.append(td)
os.makedirs(os.path.join(td, "dossier"))
cfgs, attendu_ok = [], []
def cfg_fichier(nom, **kw):
    c = {"adresse": "https://readyroom.exemple.org/api/agent/rrlog", "jeton": "abcDEF123_-.~", "dossier": os.path.join(td, "dossier")}
    c.update(kw)
    p = os.path.join(td, nom + ".json")
    json.dump({k: v for k, v in c.items() if v is not None}, open(p, "w"))
    cfgs.append(p)
    return p
cfg_fichier("ok_https", )
cfg_fichier("ok_banc_ip", adresse="http://127.0.0.1:8080/api/agent/rrlog")
cfg_fichier("ok_banc_localhost", adresse="http://localhost:8080")
cfg_fichier("ok_nombres", purge_jours=7, stable_min=2.5, borne_extinction_s=30)
cfg_fichier("ko_exemple_tel_quel", adresse="https://<adresse de la Ready Room>/api/agent/rrlog")
cfg_fichier("ko_http_distant", adresse="http://readyroom.exemple.org/api")
cfg_fichier("ko_nombre_booleen", purge_jours=True)
cfg_fichier("ok_nombres_absents", purge_jours=None)   # cle absente : valeur par defaut
cfg_fichier("ok_saved_games", saved_games=td)
cfg_fichier("ko_saved_games_relatif", saved_games="saved")
cfg_fichier("ko_saved_games_absent", saved_games=os.path.join(td, "n_existe_pas"))
cfg_fichier("ko_saved_games_nombre", saved_games=12)
cfg_fichier("ok_bg_pose", bg_actif=True, bg_dossier=os.path.join(td, "dossier"), bg_coalition="red", bg_psql=os.path.join(td, "dossier", "psql"))    # 13 : les cles du calque (1.4.0)
cfg_fichier("ok_bg_hors_forme", bg_actif="oui", bg_dossier="relatif", bg_coalition="Blue", bg_psql=5)                                                  # 14 : hors forme = le defaut, jamais un refus
cfg_fichier("ok_bg_absent", bg_actif=None)                                                                                                            # 15 : sans cle = calque eteint
attendu_ok = [True, True, True, True, False, False, False, True, True, False, False, False, True, True, True]
json.dump(["/chemin/absent.json"] + cfgs, open(os.path.join(td, "liste.json"), "w"))
attendu_ok = [False] + attendu_ok
rc, out = pwsh_json(["-File", os.path.join(ici, "essai_config.ps1"), INSTALLEUR, os.path.join(td, "liste.json"), os.path.join(td, "sortie.json")])
res = json.load(open(os.path.join(td, "sortie.json"), encoding="utf-8-sig")) if os.path.exists(os.path.join(td, "sortie.json")) else []
verdicts = [x["ok"] for x in res]
bg_ok = (bool(res) and len(res) == 16 and res[13]["bgActif"] is True and res[13]["bgDossier"] == os.path.join(td, "dossier") and res[13]["bgCoalition"] == "red" and res[13]["bgPsql"] == os.path.join(td, "dossier", "psql")
         and res[14]["bgActif"] is False and res[14]["bgDossier"] == "" and res[14]["bgCoalition"] == "" and res[14]["bgPsql"] == ""
         and res[15]["bgActif"] is False and res[15]["bgDossier"] == "" and res[15]["bgCoalition"] == "" and res[15]["bgPsql"] == ""
         and res[1]["bgActif"] is False)
defauts_ok = bool(res) and len(res) == 16 and res[9]["sg"] == td and res[1]["sg"] == "" and res[4]["purge"] == 7 and res[4]["stable"] == 2.5 and res[4]["borne"] == 30 and res[1]["purge"] == 30 and res[1]["stable"] == 15 and res[1]["borne"] == 90
ajoute("configuration commune (hors cadrage)", "le contrôle de la configuration est le même texte dans les trois scripts (readyroom_envoi.ps1, installer_envoi.ps1, assistant/noyau.ps1) ; il accepte une configuration valide (https, adresse du banc, nombres) et refuse l'exemple tel quel, une adresse http distante, un nombre booléen ; les clés bg_actif, bg_dossier, bg_coalition, bg_psql : lues si elles sont bien formées, sinon le défaut (calque éteint), jamais un refus",
       f"texte identique : {identique} ; verdicts {verdicts} (attendus {attendu_ok}) ; défauts 30/15/90 et valeurs posées lues : {defauts_ok} ; clés bg_* : posées lues, hors forme = défaut sans refus, absentes = calque éteint : {bg_ok}",
       identique and verdicts == attendu_ok and defauts_ok and bg_ok)

# ================================================================== installateur (extra)
def installateur(args, existe=False, echec_sans_duree=False, echec_autre=False, dossier_envoi=None):
    d = tempfile.mkdtemp(prefix="rrinst_")
    TMPS.append(d)
    envoi = os.path.join(d, "envoi dossier")      # un espace dans le chemin : les guillemets de la ligne de commande comptent
    os.makedirs(envoi)
    shutil.copy(SCRIPT, envoi)
    shutil.copy(INSTALLEUR, envoi)
    rr = os.path.join(d, "rr")
    os.makedirs(rr)
    json.dump({"adresse": "https://readyroom.exemple.org/api/agent/rrlog", "jeton": "jeton-banc", "dossier": rr}, open(os.path.join(envoi, "readyroom_envoi.json"), "w"))
    for k, v in list(args.items()):
        if isinstance(v, str):
            args[k] = v.replace("{ENVOI}", envoi)
    json.dump({"args": args, "existe": existe, "echec_sans_duree": echec_sans_duree, "echec_autre": echec_autre}, open(os.path.join(d, "p.json"), "w"))
    avant = instantane(d)
    rc, out = pwsh_json(["-File", os.path.join(ici, "essai_installateur.ps1"), os.path.join(envoi, "installer_envoi.ps1"),
                         os.path.join(d, "p.json"), os.path.join(d, "s.json")])
    apres = instantane(d)
    s_ = json.load(open(os.path.join(d, "s.json"), encoding="utf-8-sig"))
    changes = sorted(k for k in set(avant) | set(apres) if avant.get(k) != apres.get(k) and k not in ("s.json",))
    appels = s_["appels"] if isinstance(s_["appels"], list) else [s_["appels"]]
    return s_["code"], appels, out, envoi, changes


code, appels, out, envoi, chg = installateur({"Compte": "SERVEUR\\dcs"})
reg = [a for a in appels if a["f"] == "Register-ScheduledTask" and "echec" not in a]
if reg:
    reg = reg[0]
    trig = reg["Trigger"]
    demarrage = [t for t in trig if t["AtStartup"]]
    periodique = [t for t in trig if t["Once"]]
    attendu_arg = '-NoProfile -ExecutionPolicy Bypass -File "' + os.path.join(envoi, "readyroom_envoi.ps1") + '"'
    ok_t = (code == 0 and reg["TaskName"] == "ReadyRoom - envoi" and reg["Action"]["Execute"] == "powershell.exe" and reg["Action"]["Argument"] == attendu_arg
            and len(trig) == 2 and len(demarrage) == 1 and len(periodique) == 1 and periodique[0]["Intervalle"] == "00:05:00" and periodique[0]["Duree"] is None
            and reg["Principal"]["UserId"] == "SERVEUR\\dcs" and reg["Principal"]["LogonType"] == "S4U" and reg["Principal"]["RunLevel"] == "Limited"
            and reg["Settings"]["MultipleInstances"] == "IgnoreNew" and reg["Settings"]["ExecutionTimeLimit"] == "00:10:00" and reg["Settings"]["Hidden"]
            and reg["Force"] and not chg and "SERVEUR\\dcs" in out and os.path.join(os.path.dirname(envoi), "rr") in out)
    detail_t = (f"tâche {reg['TaskName']!r} ; action {reg['Action']['Execute']} {reg['Action']['Argument']!r} ; déclencheurs : {len(demarrage)} au démarrage, "
                f"{len(periodique)} toutes les {periodique[0]['Intervalle'] if periodique else None} sans durée ; principal {reg['Principal']['UserId']} {reg['Principal']['LogonType']} ; "
                f"une instance {reg['Settings']['MultipleInstances']}, durée max {reg['Settings']['ExecutionTimeLimit']} ; fichiers touchés : {chg or 'aucun'}")
else:
    ok_t, detail_t = False, f"aucun enregistrement ; code {code} ; sortie {out[:200]!r}"
# repli : un planificateur qui refuse la répétition sans durée
code2, appels2, out2, envoi2, chg2 = installateur({"Compte": "SERVEUR\\dcs"}, echec_sans_duree=True)
reg2 = [a for a in appels2 if a["f"] == "Register-ScheduledTask" and "echec" not in a]
repli = bool(reg2) and code2 == 0 and [t["Duree"] for t in reg2[0]["Trigger"] if t["Once"]] == ["10675199.02:48:05.4775807"]
ajoute("installateur : tâche (hors cadrage)", "l'installateur enregistre « ReadyRoom - envoi » : powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"<chemin absolu>\\readyroom_envoi.ps1\" ; au démarrage et toutes les 5 min sans fin ; compte -Compte en S4U ; une instance à la fois, 10 min au plus ; aucun fichier touché (doublures du planificateur) ; le message de fin redit le compte et le dossier des .rrlog",
       detail_t + f" ; repli si la durée est refusée : {'durée maximale' if repli else 'ECART'}", ok_t and repli)

# addendum 2, points 5 et 6 : compte obligatoire ; le repli ne reprend que sur une erreur de durée
code_c, appels_c, out_c, _, chg_c = installateur({})
ok_c = code_c == 2 and not appels_c and "-Compte" in out_c and "Rien n a ete installe" in out_c and not chg_c
ajoute("compte obligatoire", "l'installateur sans -Compte : refus (code 2, message qui dit quoi donner), rien d'enregistré",
       f"code {code_c} ; appels au planificateur : {len(appels_c)} ; message : {out_c.strip()[:110]!r}", ok_c)
code_o, appels_o, out_o, _, chg_o = installateur({"Compte": "SERVEUR\\dcs"}, echec_autre=True)
tentatives = [a for a in appels_o if a["f"] == "Register-ScheduledTask"]
ok_o = code_o == 1 and len(tentatives) == 1 and "Acces refuse" in out_o
ajoute("installateur : repli (addendum 2, point 6)", "une erreur d'enregistrement qui n'est pas une erreur de durée arrête l'installation après une seule tentative et affiche la première erreur",
       f"code {code_o} ; {len(tentatives)} tentative ; message : {out_o.strip().splitlines()[0][:100] if out_o.strip() else None!r}", ok_o)

d_refus = tempfile.mkdtemp(prefix="rrinst_")
TMPS.append(d_refus)
envoi_r = os.path.join(d_refus, "envoi")
os.makedirs(envoi_r)
shutil.copy(SCRIPT, envoi_r)
shutil.copy(INSTALLEUR, envoi_r)
json.dump({"adresse": "http://exemple.invalid/x", "jeton": "jeton-banc", "dossier": d_refus}, open(os.path.join(envoi_r, "readyroom_envoi.json"), "w"))
json.dump({"args": {"Compte": "x"}, "existe": False, "echec_sans_duree": False}, open(os.path.join(d_refus, "p.json"), "w"))
rc, out = pwsh_json(["-File", os.path.join(ici, "essai_installateur.ps1"), os.path.join(envoi_r, "installer_envoi.ps1"), os.path.join(d_refus, "p.json"), os.path.join(d_refus, "s.json")])
sr = json.load(open(os.path.join(d_refus, "s.json"), encoding="utf-8-sig"))
appels_r = sr["appels"] if isinstance(sr["appels"], list) else [sr["appels"]]
ok_r = sr["code"] == 2 and not appels_r and "configuration refusee" in out and "Rien n a ete installe" in out
ajoute("installateur : configuration refusée (hors cadrage)", "adresse http distante : message clair, code de sortie 2, aucun appel au planificateur",
       f"code {sr['code']} ; appels au planificateur : {len(appels_r)} ; message : {out.strip().splitlines()[0] if out.strip() else None!r}", ok_r)

code, appels, out, envoi, chg = installateur({"Desinstaller": True}, existe=True)
unreg = [a for a in appels if a["f"] == "Unregister-ScheduledTask"]
code_b, appels_b, out_b, _, chg_b = installateur({"Desinstaller": True}, existe=False)
ok_u = (code == 0 and len(unreg) == 1 and unreg[0]["TaskName"] == "ReadyRoom - envoi" and unreg[0]["Confirm"] is False
        and not [a for a in appels if a["f"] == "Register-ScheduledTask"] and not chg
        and code_b == 0 and not [a for a in appels_b if a["f"] == "Unregister-ScheduledTask"] and not chg_b)
ajoute("installateur : -Desinstaller (hors cadrage)", "retire la tâche « ReadyRoom - envoi » (sans confirmation interactive), ne supprime aucun fichier ; sans tâche, ne retire rien",
       f"tâche présente : {len(unreg)} retrait, code {code}, fichiers touchés {chg or 'aucun'} ; tâche absente : code {code_b}, retraits {len([a for a in appels_b if a['f'] == 'Unregister-ScheduledTask'])}", ok_u)

# ================================================================== interdits (extra) : liste blanche des commandes
OK_MAIN = {"Set-StrictMode", "Split-Path", "Join-Path", "Add-Type", "New-Object", "ConvertFrom-Json", "Where-Object", "Sort-Object", "Write-Host",
           "Invoke-MajSurPasse", "Invoke-Calque", "Invoke-Ordres", "<dynamique>",
           "Get-InstancesAvecAgent", "Remove-EtatDossier", "Invoke-EtatDepart", "Invoke-EtatCanal", "Write-EtatBilan",
           "Invoke-PilDepart", "Invoke-PilExtinction", "Invoke-PilSuivi", "Invoke-PilOrdre", "Test-PilConnu", "Stop-DepTransfert",
           "Invoke-ArretDepart", "Invoke-ArretReprise", "Invoke-ArretSuite", "Invoke-ArretTour", "Set-ArretContexte", "Set-ArretCrochets", "Start-ArretRetenue", "Stop-Arret"} | set(A_MAIN["fonctions"])      # ... et l'arret de la machine (1.14.0)   # la mise a jour : le point-source du module commun (porte « maj : l'envoi » de portes_maj.py)
OK_INST = {"Set-StrictMode", "Split-Path", "Join-Path", "New-Object", "ConvertFrom-Json", "Write-Host", "Get-ScheduledTask", "Unregister-ScheduledTask",
           "New-ScheduledTaskAction", "New-ScheduledTaskPrincipal", "New-ScheduledTaskSettingsSet", "New-ScheduledTaskTrigger",
           "Register-ScheduledTask", "New-TimeSpan", "Get-Date"} | set(A_INST["fonctions"])
OK_CAL = {"Add-Type", "New-Object", "ConvertFrom-Json", "ForEach-Object", "Sort-Object", "Get-ErreurInterne", "<dynamique>"} | set(A_CAL["fonctions"])   # le module du calque : ses fonctions, Get-ErreurInterne (celle du script d'envoi) et quatre commandes de base ; ni Set-Content, Out-File, New-Item, Copy-Item, Move-Item, Remove-Item, Start-Process, Invoke-* : ses seules ecritures sont .NET (l'etat, le JSON en memoire)
OK_ORD = {"Add-Type", "New-Object", "ConvertFrom-Json", "ForEach-Object", "Sort-Object", "Get-ErreurInterne", "Invoke-Passe", "Invoke-MajSurPasse", "Get-RacineSavedGames", "Get-DiagRapport", "Join-Path", "<dynamique>"} | set(A_ORD["fonctions"])   # le module du canal : ses fonctions, les fonctions du script d'envoi qu'il appelle par leur nom (l'envoi d'une passe, la mise a jour, le dossier des parties) et quelques commandes de base ; ses seules ecritures sont .NET (aucune ecriture de fichier)
OK_ETAT = {"New-Object", "New-Module", "Export-ModuleMember", "ConvertFrom-Json", "Get-InstancesAvecAgent", "Get-RacineSavedGames", "Get-CalqueNomServeurDcs",
           "Get-ErreurInterne", "Get-MessageCourt", "Test-ViolationPartage", "Test-LienOuJonction", "Test-EtatLien", "Invoke-OrdresRequete", "Get-OrdresAdresse", "Get-OrdresVersion", "Join-Path", "Get-Command", "Add-Member", "Test-PilPilotable", "Get-PilPauseAuto", "Get-AgentInstance", "<dynamique>"} | set(A_ETAT["fonctions"])   # le module de l'etat : ses fonctions, ce qu'il prend au script d'envoi, au module commun et a celui du canal ; aucune commande d'ecriture de fichier, aucun appel reseau a lui
OK_DIAG = {"New-Object", "ConvertFrom-Json", "ConvertTo-Json", "ForEach-Object", "Where-Object", "Sort-Object", "Select-Object", "Get-Command", "Join-Path",
           "Get-ScheduledTask", "Get-ScheduledTaskInfo", "Get-ErreurInterne", "Get-InstancesAvecAgent", "Get-AgentInstance", "Test-EtatLien", "Test-EtatChemin",
           "Read-EtatFichier", "Get-EtatVerrou", "Get-EtatInstance", "Get-EtatCause", "Get-EtatNoyau", "Get-EtatVersions", "Format-EtatDate", "<dynamique>"} | set(A_DIAG["fonctions"])   # le rapport : ses fonctions, les lectures du module de l'etat et de celui de la mise a jour, la tache lue
hors = ([f"envoi : {c}" for c in A_MAIN["commandes"] if c not in OK_MAIN] + [f"installateur : {c}" for c in A_INST["commandes"] if c not in OK_INST]
        + [f"calque : {c}" for c in A_CAL["commandes"] if c not in OK_CAL] + [f"ordres : {c}" for c in A_ORD["commandes"] if c not in OK_ORD]
        + [f"etat : {c}" for c in A_ETAT["commandes"] if c not in OK_ETAT]
        + [f"diagnostic : {c}" for c in A_DIAG["commandes"] if c not in OK_DIAG])
ecrit_diag = re.findall(r"WriteAll|FileMode\]::(?:Create|Append|OpenOrCreate|Truncate)|FileAccess\]::(?:Write|ReadWrite)|CreateDirectory|\.Delete\(|File\]::(?:Move|Replace)|HttpClient|WebRequest|Set-Content|Out-File", T_DIAG.decode("utf-8"))   # ni ecriture ni reseau
interdit_txt = re.compile(r"Invoke-Expression|\biex\b|Invoke-WebRequest|Invoke-RestMethod|Start-BitsTransfer|Start-Process|DownloadString|DownloadFile|WebClient|"
                          r"Set-ExecutionPolicy|RunAs|Remove-Item|Net\.Sockets|TcpClient|Invoke-Command|Enable-PSRemoting|Get-Credential|ConvertTo-SecureString|-Verb")
trouve = [f"{n} : {mm.group(0)}" for n, t in (("envoi", T_MAIN), ("installateur", T_INST), ("calque", T_CAL), ("ordres", T_ORD), ("etat", T_ETAT), ("diagnostic", T_DIAG)) for mm in interdit_txt.finditer(t.decode("utf-8"))]
nb_send = T_MAIN.decode("utf-8").count(".SendAsync(")
nb_send_cal = T_CAL.decode("utf-8").count(".SendAsync(")
nb_send_ord = T_ORD.decode("utf-8").count(".SendAsync(")
nb_send_etat = T_ETAT.decode("utf-8").count(".SendAsync(")
ok_i = not hors and not trouve and nb_send == 1 and nb_send_cal == 1 and nb_send_ord == 1 and nb_send_etat == 0 and T_DIAG.decode("utf-8").count(".SendAsync(") == 0 and not ecrit_diag and CALQUE_PRESENT and ORDRES_PRESENT and ETAT_PRESENT and DIAG_PRESENT
ajoute("interdits (hors cadrage)", "aucune commande hors liste blanche ; ni Invoke-Expression, ni code téléchargé, ni élévation, ni suppression par commande (Remove-Item) ; le script d'envoi efface par File.Delete la purge, le journal précédent à la rotation et le fichier de signal ; un seul appel réseau dans le script d'envoi (le POST des .rrlog) et un seul dans le module du calque (le POST du calque) et un seul dans le module du canal (la requête commune au GET et au POST des demandes), aucun dans le module de l'état ni dans celui du diagnostic, qui passent par elle ; le module du diagnostic n'écrit rien ; les modules n'écrivent que par .NET (aucune commande d'écriture de fichier)",
       f"commandes hors liste : {hors or 'aucune'} ; motifs interdits : {trouve or 'aucun'} ; appels réseau (SendAsync) : envoi {nb_send}, calque {nb_send_cal}, canal {nb_send_ord}, état {nb_send_etat} ; diagnostic, écritures ou réseau : {ecrit_diag or 'aucun'}", ok_i)

# ================================================================== version 1.1.0 : plusieurs instances
import stat as _stat  # noqa: E402


def noms_recus(s):
    return [urllib.parse.unquote(x["entetes"]["X-RR-Fichier"]) for x in s.recus]


# trois instances sous la racine (deux avec fichiers, une sans dossier ReadyRoom), configuration 1.0.0 (seulement « dossier »)
s = serveur()
m = Monde(s)
d1, d2 = m.instance("DCS.serveur1"), m.instance("DCS.serveur2")
m.instance("DCS.vide", rr=False)
os.makedirs(os.path.join(m.saved, "Autre", "Config"))                       # un sous-dossier sans Logs\ReadyRoom : ignoré
ecrit(os.path.join(m.saved, "notes.txt"), b"leurre\n", age_s=3 * H)
a1, a2, a3 = "rr_20261110-200001_A1.rrlog", "rr_20261110-200002_A2.rrlog", "rr_20261110-200003_A3.rrlog"
c1 = ecrit(os.path.join(d1, a1), contenu_rrlog(graine=110), age_s=5 * H)
c2 = ecrit(os.path.join(d2, a2), contenu_rrlog(graine=111), age_s=4 * H)
c3 = ecrit(os.path.join(d1, a3), contenu_rrlog(graine=112), age_s=3 * H)
ecrit(os.path.join(d2, "rr_20261110-200004_A4.rrlog"), contenu_rrlog(joueur=False, graine=113), age_s=2 * H)
m.ecrire_config(dossier=d1)                                                  # 1.0.0 : seulement « dossier »
cfg_avant = open(m.config_json, "rb").read()
r = m.lancer()
jl = m.lignes_journal()
fins = [x for x in jl if x[2] != "-"]
fin_passe = [x for x in jl if x[3].startswith("passe : fin")]
etiq = {x[2]: x[3] for x in fins}
ok = (r.rc == 0 and noms_recus(s) == [a1, a2, a3] and all(x["code"] == 201 for x in s.recus)
      and m.marqueur_dans(d1, a1, "envoye") and m.marqueur_dans(d2, a2, "envoye") and m.marqueur_dans(d1, a3, "envoye")
      and m.marqueur_dans(d2, "rr_20261110-200004_A4.rrlog", "sansjoueur")
      and etiq.get("DCS.serveur1\\" + a1) == "envoye 201" and etiq.get("DCS.serveur2\\" + a2) == "envoye 201"
      and len(fin_passe) == 1 and "envoyes 3, sans joueur 1, refuses 0, echecs 0, en cours 0" in fin_passe[0][3]
      and not os.path.exists(os.path.join(m.saved, "DCS.vide", "Logs", "ReadyRoom")) and not os.path.exists(os.path.join(m.saved, "Autre", "Logs"))
      and not m.marqueurs())
ajoute("instances : racine à trois instances (configuration 1.0.0)", "configuration 1.0.0 (seulement « dossier » = DCS.serveur1) : les fichiers finis de DCS.serveur1 et de DCS.serveur2 partent, du plus ancien au plus récent ; un fichier sans joueur y reçoit .sansjoueur ; chaque marqueur est à côté de son fichier ; DCS.vide (sans ReadyRoom) et Autre ne sont pas touchés ; chaque ligne du journal qui nomme un fichier dit son instance (DCS.serveur1\\rr_….rrlog) ; la fin de passe a la même forme, totaux de tous les dossiers",
       f"rc {r.rc} ; envoyés {noms_recus(s)} ; lignes du journal {[(x[2], x[3]) for x in fins][:5]} ; fin de passe {fin_passe[0][3] if fin_passe else None}", ok)
s.arreter()

# configuration avec saved_games : « dossier » est hors de la forme <instance>\Logs\ReadyRoom
s = serveur()
m = Monde(s)
d1 = m.instance("DCS.serveur1")
d2 = m.instance("DCS.serveur2")
b1, b2, b3 = "rr_20261110-210001_B1.rrlog", "rr_20261110-210002_B2.rrlog", "rr_20261110-210003_B3.rrlog"
ecrit(os.path.join(d1, b1), contenu_rrlog(graine=120), age_s=4 * H)
ecrit(os.path.join(d2, b2), contenu_rrlog(graine=121), age_s=3 * H)
ecrit(os.path.join(m.rr, b3), contenu_rrlog(graine=122), age_s=2 * H)
m.ecrire_config(saved_games=m.saved)
r = m.lancer()
etiq = [x[2] for x in m.lignes_journal() if x[2] != "-" and x[3].startswith("envoye")]
ok = (r.rc == 0 and noms_recus(s) == [b1, b2, b3] and m.marqueur_dans(m.rr, b3, "envoye") and m.marqueur_dans(d1, b1, "envoye") and m.marqueur_dans(d2, b2, "envoye"))
ajoute("instances : saved_games", "« dossier » hors de la forme et « saved_games » = la racine : le dossier de la configuration et les deux instances sont relevés (3 envois, du plus ancien au plus récent) ; chaque marqueur à côté de son fichier",
       f"rc {r.rc} ; envoyés {noms_recus(s)} ; étiquettes {etiq}", ok)
s.arreter()

# « dossier » hors de la forme et sans saved_games : ce dossier seul, et le journal le dit
s = serveur()
m = Monde(s)
d1 = m.instance("DCS.serveur1")
ecrit(os.path.join(d1, "rr_20261110-210001_C1.rrlog"), contenu_rrlog(graine=123), age_s=4 * H)
ecrit(os.path.join(m.rr, "rr_20261110-210002_C2.rrlog"), contenu_rrlog(graine=124), age_s=3 * H)
r = m.lancer()
dit = [x for x in m.lignes_journal() if "ce dossier seul est releve" in x[3]]
ok = r.rc == 0 and noms_recus(s) == ["rr_20261110-210002_C2.rrlog"] and len(dit) == 1 and not m.marqueurs_de(d1)
ajoute("instances : dossier hors de la forme", "« dossier » = <monde>/rrlog (pas …\\<instance>\\Logs\\ReadyRoom), sans saved_games : comme en 1.0.0, ce dossier seul est relevé (l'instance voisine n'est pas touchée) et le journal le dit",
       f"rc {r.rc} ; envoyés {noms_recus(s)} ; ligne au journal : {len(dit)} ; marqueurs chez la voisine : {m.marqueurs_de(d1)}", ok)
s.arreter()

# saved_games refusé
s = serveur()
det, ok = [], True
for libelle, kw in (("relatif", {"saved_games": "saved"}), ("absent", {"saved_games": "/chemin/qui/n/existe/pas"}), ("nombre", {"saved_games": 12}), ("vide", {"saved_games": "  "})):
    m = Monde(s, **kw)
    ecrit(os.path.join(m.rr, "rr_20261110-200000_Fini.rrlog"), contenu_rrlog(graine=125), age_s=2 * MIN)
    n0 = len(s.recus)
    r = m.lancer()
    ok_ = r.rc == 2 and len(s.recus) == n0 and "configuration refusee" in m.journal() and not m.marqueurs()
    ok = ok and ok_
    det.append(f"{libelle} : rc {r.rc}{'' if ok_ else ' ECART'}")
ajoute("instances : saved_games refusé", "saved_games relatif, inexistant, qui n'est pas un texte ou vide : configuration refusée (code 2), rien d'envoyé, aucun marqueur", " ; ".join(det), ok)
s.arreter()

# liens et jonctions : une instance qui est un lien n'est pas suivie
s = serveur()
m = Monde(s)
d1 = m.instance("DCS.serveur1")
ecrit(os.path.join(d1, "rr_20261110-210001_L1.rrlog"), contenu_rrlog(graine=126), age_s=4 * H)
cible = os.path.join(m.autre, "DCS.cible", "Logs", "ReadyRoom")
os.makedirs(cible)
ecrit(os.path.join(cible, "rr_20261110-210002_L2.rrlog"), contenu_rrlog(graine=127), age_s=3 * H)
lien_ok = True
try:
    os.symlink(os.path.join(m.autre, "DCS.cible"), os.path.join(m.saved, "DCS.lien"))
    os.makedirs(os.path.join(m.saved, "DCS.reel", "Logs"))
    os.symlink(cible, os.path.join(m.saved, "DCS.reel", "Logs", "ReadyRoom"))
except OSError:
    lien_ok = False
m.ecrire_config(dossier=d1)
r = m.lancer()
ok = lien_ok and r.rc == 0 and noms_recus(s) == ["rr_20261110-210001_L1.rrlog"] and not os.path.exists(os.path.join(cible, "rr_20261110-210002_L2.rrlog.envoye"))
ajoute("instances : liens et jonctions", "un sous-dossier de la racine qui est un lien, et un Logs\\ReadyRoom qui est un lien : ni l'un ni l'autre n'est suivi (le fichier de la cible n'est ni envoyé ni marqué)",
       f"liens posés : {lien_ok} ; rc {r.rc} ; envoyés {noms_recus(s)} ; marqueur chez la cible : {os.path.exists(os.path.join(cible, 'rr_20261110-210002_L2.rrlog.envoye'))}", ok)
s.arreter()

# un dossier illisible n'arrête pas la passe (sous un compte ordinaire : root ignore les droits)
s = serveur()
m = Monde(s)
dA, dB, dC = m.instance("DCS.a"), m.instance("DCS.b"), m.instance("DCS.c")
ecrit(os.path.join(dA, "rr_20261110-210001_I1.rrlog"), contenu_rrlog(graine=128), age_s=4 * H)
ecrit(os.path.join(dB, "rr_20261110-210002_I2.rrlog"), contenu_rrlog(graine=129), age_s=3 * H)
ecrit(os.path.join(dC, "rr_20261110-210003_I3.rrlog"), contenu_rrlog(graine=130), age_s=2 * H)
m.ecrire_config(dossier=dA)
if os.geteuid() == 0:
    ajoute("instances : dossier illisible", "un Logs\\ReadyRoom de la racine sans droit de lecture : une ligne « dossier illisible » au journal, la passe continue avec les autres instances",
           "root : chmod sans effet, non éprouvé dans ce monde (éprouvé en intégration continue, sous un compte ordinaire)", True)
else:
    os.chmod(dB, 0)
    r = m.lancer()
    os.chmod(dB, _stat.S_IRWXU)
    ill = [x for x in m.lignes_journal() if "dossier illisible" in x[3]]
    ok = (r.rc == 0 and noms_recus(s) == ["rr_20261110-210001_I1.rrlog", "rr_20261110-210003_I3.rrlog"] and len(ill) == 1 and ill[0][2].startswith("DCS.b")
          and any(x[3].startswith("passe : fin") for x in m.lignes_journal()))
    ajoute("instances : dossier illisible", "un Logs\\ReadyRoom de la racine sans droit de lecture : une ligne « dossier illisible » au journal, la passe continue avec les autres instances",
           f"euid {os.geteuid()} ; rc {r.rc} ; envoyés {noms_recus(s)} ; lignes « illisible » : {[(x[2], x[3]) for x in ill]}", ok)
s.arreter()

# plus de 32 instances
s = serveur()
m = Monde(s)
dos35 = []
for i in range(35):
    d = m.instance("DCS.i%02d" % i)
    dos35.append(d)
    ecrit(os.path.join(d, "rr_20261110-2100%02d_P%02d.rrlog" % (i, i)), contenu_rrlog(graine=200 + i, n_p=5), age_s=(40 - i) * MIN)
m.ecrire_config(dossier=dos35[0])
r = m.lancer()
recus = noms_recus(s)
attendus = ["rr_20261110-2100%02d_P%02d.rrlog" % (i, i) for i in range(32)]
dit = [x for x in m.lignes_journal() if x[3].startswith("plus de 32 instances")]
ok = r.rc == 0 and sorted(recus) == sorted(attendus) and len(dit) == 1 and not any(m.marqueurs_de(dos35[i]) for i in (32, 33, 34))
ajoute("instances : plus de 32", "35 instances, un fichier fini chacune : les 32 premières par ordre alphabétique sont relevées et envoyées, les trois dernières ne sont ni lues ni marquées ; une ligne au journal le dit",
       f"rc {r.rc} ; {len(recus)} envoyés ; ligne « plus de 32 » : {len(dit)} ; marqueurs chez les trois dernières : {[m.marqueurs_de(dos35[i]) for i in (32, 33, 34)]}", ok)
s.arreter()

# une partie close part avant la fin de la mission
s = serveur()
m = Monde(s)
d1 = m.instance("DCS.serveur1")
p1, p2 = "rr_20261110-220000_Foothold.rrlog", "rr_20261110-221500_Foothold.rrlog"
c_p1 = ecrit(os.path.join(d1, p1), contenu_rrlog(graine=140, partie=(1, False)), age_s=20)
ecrit(os.path.join(d1, p2), contenu_rrlog(finir=False, graine=141, partie=(2, False)), age_s=5)
m.ecrire_config(dossier=d1)
r = m.lancer()
rec = s.recus[0] if s.recus else None
ok = (r.rc == 0 and noms_recus(s) == [p1] and rec["decompresse"] == c_p1 and m.marqueur_dans(d1, p1, "envoye") is not None
      and not m.marqueur_dans(d1, p2, "envoye") and not m.marqueur_dans(d1, p2, "sansjoueur"))
ajoute("instances : une partie close", "une partie close (dernière ligne F, raison partie, cause vide) part à la passe suivante, écrite il y a 20 s, sans attendre stable_min ; la partie suivante, encore ouverte (sans F, écrite à l'instant), reste pour une passe suivante",
       f"rc {r.rc} ; envoyés {noms_recus(s)} ; la partie close reçue à l'octet : {bool(rec) and rec['decompresse'] == c_p1} ; marqueurs {m.marqueurs_de(d1)}", ok)
s.arreter()

# ================================================================== ce qu'il touche
ajoute("ce qu'il touche", "toutes les passes du banc : aucun fichier créé ou supprimé hors du dossier du script (verrou, journal) et du dossier des .rrlog (marqueurs ; suppressions de la purge seulement), aucune requête autre que le POST de la route",
       f"{NB_PASSES[0]} passes ; écarts au dossier : {VIOLATIONS[:5] or 'aucun'} ; requêtes autres que le POST : {REQUETES_MAUVAISES[:5] or 'aucune'}",
       not VIOLATIONS and not REQUETES_MAUVAISES and NB_PASSES[0] > 20)

# ================================================================== sortie
for d in TMPS:
    shutil.rmtree(d, ignore_errors=True)
ORDRE = ["syntaxe", "5.1", "envoyé", "déjà reçu", "en cours", "sans joueur", "jeton refusé", "panne", "refusé", "purge", "ordre", "extinction",
         "borne", "verrou", "nom", "adresse", "journal", "ce qu'il touche", "tenu ouvert", "verrou illisible", "100-continue", "compte obligatoire"]
ordre_init = [x[0] for x in lignes]
lignes.sort(key=lambda l: (ORDRE.index(l[0]) if l[0] in ORDRE else 100 + ordre_init.index(l[0])))
sortie = ["| porte | attendu | mesure | verdict |", "|---|---|---|---|"]
for p_, a_, m_, v_ in lignes:
    sortie.append(f"| {p_} | {a_} | {m_} | {v_} |")
print("\n".join(sortie))
nb = sum(1 for l in lignes if l[3] != "OK")
print(f"\n{len(lignes) - nb} porte(s) OK, {nb} ecart(s).")
sys.exit(1 if nb else 0)
