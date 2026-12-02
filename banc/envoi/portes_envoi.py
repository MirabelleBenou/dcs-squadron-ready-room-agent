#!/usr/bin/env python3
"""Banc de l'envoi (version 0.2.0) : joue chaque scenario contre un faux serveur et imprime le tableau.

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
def contenu_rrlog(joueur=True, finir=True, n_p=400, graine=0, deconnexion_seule=False):
    L = ["H\trrlog\t4\t0.2.0\tMission é test\tCaucasus\t1985-06-15\t28800\t2026-11-10T20:00:00Z"]
    if joueur:
        L.append("J\t5.000\t2026-11-10T20:00:05Z\tconnexion\t2\tPilote é\tucid-0001\t2\t")
    L.append("J\t10.000\t2026-11-10T20:00:10Z\tslot\t2\tPilote é\tucid-0001\t2\tEagle-1-1")
    if deconnexion_seule:
        L.append("J\t20.000\t2026-11-10T20:00:20Z\tdeconnexion\t2\tPilote é\tucid-0001\t2\tEagle-1-1")
    for i in range(n_p):
        L.append(f"P\t{i}.000\t{16777472 + i % 50}\t{100 + i}\t{graine}\t5000\t{i % 360}\t150.0")
    if finir:
        L.append("F\t2026-11-10T21:00:00Z\t3600.000\tfin\tH=1,C=9,J=2,O=0,P=%d,E=0,D=0,S=60,Z=0,M=0,A=0" % n_p)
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
                    vieux = [mk for mk in (avant.get(os.path.join("rrlog", nom + "." + x)) for x in ("envoye", "sansjoueur", "refuse"))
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
        cfg = {"adresse": self.serveur.adresse if self.serveur else "http://127.0.0.1:9" + ROUTE, "jeton": JETON, "dossier": self.rr}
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

ajoute("syntaxe", "le parseur de PowerShell lit les deux scripts sans erreur",
       f"readyroom_envoi.ps1 : {len(A_MAIN['erreurs'])} erreur(s) ; installer_envoi.ps1 : {len(A_INST['erreurs'])} erreur(s)",
       not A_MAIN["erreurs"] and not A_INST["erreurs"])

PS7_TYPES = {"TernaryExpressionAst", "PipelineChainAst", "NullConditionalMemberAccessAst", "NullConditionalIndexExpressionAst"}
PS7_JETONS = {"QuestionQuestion", "QuestionQuestionEquals", "QuestionDot", "QuestionLBracket", "AndAnd", "OrOr", "Question"}
PS7_PARAMS = {"Parallel", "SkipCertificateCheck", "SkipHttpErrorCheck", "AsHashtable", "AsByteStream", "Depth", "ThrottleLimit",
              "NoProxy", "SslProtocol", "Authentication", "Token", "ResponseHeadersVariable"}
PS7_TEXTE = [r"ToHexString", r"HashData", r"\[(System\.)?IO\.Path\]::Join\(", r"GetRelativePath", r"\$IsWindows", r"\$IsLinux",
             r"\$IsMacOS", r"\$IsCoreCLR", r"\$PSStyle", r"Get-Error", r"Join-String", r"Test-Json", r"utf8NoBOM", r"::Move\([^)]*,[^)]*,"]
mauvais = []
for nom, a, t in (("envoi", A_MAIN, T_MAIN), ("installateur", A_INST, T_INST)):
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
ajoute("5.1", "l'arbre syntaxique des deux scripts n'a aucune construction propre à PowerShell 7 (ni ?? ?. ternaire && || -Parallel -SkipCertificateCheck -SkipHttpErrorCheck…), ni API .NET absente de 5.1, et le texte est en ASCII pur",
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
s = serveur(retard=5.0)
m = Monde(s, borne_extinction_s=6)
noms = ["rr_20261110-220001_B1.rrlog", "rr_20261110-220002_B2.rrlog", "rr_20261110-220003_B3.rrlog"]
for k, n_ in enumerate(noms):
    ecrit(os.path.join(m.rr, n_), contenu_rrlog(graine=40 + k), age_s=(3 - k) * H)
r = m.lancer("extinction")
envoyes = [urllib.parse.unquote(x["entetes"]["X-RR-Fichier"]) for x in s.recus]
debuts = [round(x["t"] - s.recus[0]["t"], 1) for x in s.recus]
ok = (r.rc == 0 and envoyes == noms[:2] and m.marqueurs() == sorted(n_ + ".envoye" for n_ in noms[:2]))
ajoute("borne", "mode extinction, borne_extinction_s = 6, serveur qui répond en 5 s, trois fichiers : deux envoyés, le troisième non tenté",
       f"rc {r.rc} ; durée {r.duree:.1f} s ; requêtes reçues {len(envoyes)} ({', '.join(e[-6:-6 + 2] for e in envoyes)}) à t+{debuts} s ; marqueurs {[x[-18:] for x in m.marqueurs()]}", ok)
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
p2 = m.lancer_async()
res = m.finir_async([p1, p2])
ok = (len(s.recus) == 1 and all(x.rc == 0 for x in res) and m.marqueurs() == [a + ".envoye"] and "une autre passe est en cours" in m.journal())
ajoute("verrou", "deux passes lancées ensemble, un fichier : un seul envoi",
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
attendu_ok = [True, True, True, True, False, False, False, True]
json.dump(["/chemin/absent.json"] + cfgs, open(os.path.join(td, "liste.json"), "w"))
attendu_ok = [False] + attendu_ok
rc, out = pwsh_json(["-File", os.path.join(ici, "essai_config.ps1"), INSTALLEUR, os.path.join(td, "liste.json"), os.path.join(td, "sortie.json")])
res = json.load(open(os.path.join(td, "sortie.json"), encoding="utf-8-sig")) if os.path.exists(os.path.join(td, "sortie.json")) else []
verdicts = [x["ok"] for x in res]
defauts_ok = bool(res) and res[4]["purge"] == 7 and res[4]["stable"] == 2.5 and res[4]["borne"] == 30 and res[1]["purge"] == 30 and res[1]["stable"] == 15 and res[1]["borne"] == 90
ajoute("configuration commune (hors cadrage)", "le contrôle de la configuration est le même texte dans les trois scripts (readyroom_envoi.ps1, installer_envoi.ps1, assistant/noyau.ps1) ; il accepte une configuration valide (https, adresse du banc, nombres) et refuse l'exemple tel quel, une adresse http distante, un nombre booléen",
       f"texte identique : {identique} ; verdicts {verdicts} (attendus {attendu_ok}) ; défauts 30/15/90 et valeurs posées lues : {defauts_ok}",
       identique and verdicts == attendu_ok and defauts_ok)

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
OK_MAIN = {"Set-StrictMode", "Split-Path", "Join-Path", "Add-Type", "New-Object", "ConvertFrom-Json", "Where-Object", "Sort-Object", "Write-Host"} | set(A_MAIN["fonctions"])
OK_INST = {"Set-StrictMode", "Split-Path", "Join-Path", "New-Object", "ConvertFrom-Json", "Write-Host", "Get-ScheduledTask", "Unregister-ScheduledTask",
           "New-ScheduledTaskAction", "New-ScheduledTaskPrincipal", "New-ScheduledTaskSettingsSet", "New-ScheduledTaskTrigger",
           "Register-ScheduledTask", "New-TimeSpan", "Get-Date"} | set(A_INST["fonctions"])
hors = [f"envoi : {c}" for c in A_MAIN["commandes"] if c not in OK_MAIN] + [f"installateur : {c}" for c in A_INST["commandes"] if c not in OK_INST]
interdit_txt = re.compile(r"Invoke-Expression|\biex\b|Invoke-WebRequest|Invoke-RestMethod|Start-BitsTransfer|Start-Process|DownloadString|DownloadFile|WebClient|"
                          r"Set-ExecutionPolicy|RunAs|Remove-Item|Net\.Sockets|TcpClient|Invoke-Command|Enable-PSRemoting|Get-Credential|ConvertTo-SecureString|-Verb")
trouve = [f"{n} : {mm.group(0)}" for n, t in (("envoi", T_MAIN), ("installateur", T_INST)) for mm in interdit_txt.finditer(t.decode("utf-8"))]
nb_send = T_MAIN.decode("utf-8").count(".SendAsync(")
ok_i = not hors and not trouve and nb_send == 1
ajoute("interdits (hors cadrage)", "aucune commande hors liste blanche ; ni Invoke-Expression, ni code téléchargé, ni élévation, ni suppression hors de la purge (File.Delete) ; un seul appel réseau dans le script d'envoi (le POST)",
       f"commandes hors liste : {hors or 'aucune'} ; motifs interdits : {trouve or 'aucun'} ; appels réseau (SendAsync) : {nb_send}", ok_i)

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
